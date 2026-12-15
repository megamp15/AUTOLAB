"""Planning, applying and undoing photo-library moves.

Three steps, kept apart on purpose:

  plan   reads the library and returns the exact moves it would make. Changes nothing.
  apply  makes the moves in a plan that were not unticked, and writes a run record.
  undo   puts a run's moves back.

Apply never re-plans: it does what the reviewed plan says, and skips any move whose source is
gone or whose destination now exists. Nothing here deletes a photo; "duplicates" are filed under
_duplicates/ beside the copy that is kept.

Where things are put decides what happens to them; names do not matter:
  _inbox/loose/          every photo and video is sorted on its own into library/YYYY/MM/; so is
                         everything else in _inbox that is not under events/ (a phone or camera
                         dump copied in as it is, like _inbox/GoPro/)
  _inbox/events/         each folder is one event and moves whole into library/YYYY/MM/<folder>:
                         the month most of its photos are from, or the month before that if it has
                         at least half as many (the event started there)
  library/YYYY/<folder>  a folder directly in a year folder (not a month) is an event too
A Live Photo's still and clip (see pairs.py) are dated, named and filed as one.

What a file is decides too (suggest.py). A screenshot, a graphic or a screen recording is not a
photo: it is offered for _other/screenshots/YYYY/, and a picture no camera made and with no place
(received, downloaded) for _other/saved/YYYY/. Immich scans only the library, so _other is out of
its sight. Photos taken on a run of days far from the usual places are a trip: they are offered
as one event, library/YYYY/MM/YYYY_MM_Place, or the event folder that already holds part of it.
An evening at home that runs late is a night out, counted to five the next morning and joined with
the evenings beside it: one event, library/YYYY/MM/YYYY_MM_DD_Night_Out (or _Halloween_Weekend).
A busy day at home is only grouped (one moment), and becomes an event when it is given a name.
A scan of the library as well (plan_sort(library=True)) asks the same of photos already filed
loose in a month folder and of _no_date; event folders are left as they are. Every such move
keeps the plain choice beside it (`plain`): filed by month, or left where it is ('stay').

A loose photo with no date inside it is dated, in this order, by the Google Takeout .json beside
it (photoTakenTime) or by a date in its own name (IMG_20190603_123456, Screenshot 2022-11-03 at
9.41.02). Applying writes that date into the file, so Immich shows it too. A Takeout .json moves
with its photo, like an .xmp.

Loose photos are also grouped into moments for the review: runs of photos with no gap longer
than MOMENT_GAP between them, roughly one outing or one day of a trip. A moment is only a way to
decide for many photos at once ("these are the Japan Trip"); it changes nothing on the disk.

_family/ is the family's shared folder, mounted inside the media folder (Immich never sees it). Files
get there by "Send to a folder", and the clean-up of empty folders leaves it alone. The duplicate
scan looks at both sides but never across them: one copy in your folder and one in the family's is
a photo kept in both on purpose, and only extra copies on the same side are duplicates. A family
duplicate is filed under _family/_duplicates/, so it stays in the family's share. A move into it crosses a mount, so the file is copied (a reflink:
the same blocks, no extra space) and then removed from where it was. "Copy there too" leaves the
file where the sorter put it and makes a reflink copy in the folder as well.
"""
import collections
import errno
import fcntl
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import time

from . import immich as immich_api
from . import pairs as live_photos
from . import suggest

MEDIA = {'.jpg', '.jpeg', '.heic', '.heif', '.png', '.gif', '.webp', '.tif', '.tiff', '.dng',
         '.raw', '.cr2', '.cr3', '.nef', '.arw', '.orf', '.rw2', '.mov', '.qt', '.mp4', '.m4v',
         '.avi', '.mkv', '.3gp', '.mts', '.m2ts'}
DATE_TAGS = ['DateTimeOriginal', 'SubSecDateTimeOriginal', 'CreationDate', 'CreateDate',
             'MediaCreateDate', 'TrackCreateDate', 'ContentCreateDate']
SKIP = {'@eaDir', '#recycle', '#snapshot', '.DS_Store', 'Thumbs.db', '.stversions', '.stfolder', '.photo-jobs-uploads'}
JUNK = {'.DS_Store', 'Thumbs.db', 'desktop.ini'}
YEAR = re.compile(r'^\d{4}$')
MONTH = re.compile(r'^(0[1-9]|1[0-2])$')
NAMED = re.compile(r'^((?:19|20)\d\d)[_-](0[1-9]|1[0-2])[_-]')
NODATE, DUPS, TRASH, FAMILY = '_no_date', '_duplicates', '_trash', '_family'
REMOVED = TRASH      # what Immich's trash plan moves aside: the same one folder to look through and empty yourself
LOOSE, EVENTS = ('_inbox', 'loose'), ('_inbox', 'events')
MOMENT_GAP = 4 * 3600   # seconds without a photo that end a moment: a night always does, lunch does not


class Config:
    def __init__(self, root, state, library='library', immich_prefix='/mnt/mahir-personal'):
        self.root = os.path.abspath(root)
        self.state = os.path.abspath(state)
        self.library = library
        # Where the media folder appears inside Immich's container: an asset's originalPath
        # starts with this when its file is in this library.
        self.immich_prefix = immich_prefix.rstrip('/')

    @property
    def lib(self):
        return os.path.join(self.root, self.library)

    def rel(self, path):
        return os.path.relpath(path, self.root)

    def abs(self, rel):
        path = os.path.normpath(os.path.join(self.root, rel))
        if path != self.root and not path.startswith(self.root + os.sep):
            raise ValueError(f'outside the media folder: {rel}')
        return path


def _noop(done=None, total=None, message=None):
    pass


def files_under(base):
    for d, ds, fs in os.walk(base):
        ds[:] = sorted(x for x in ds if x not in SKIP)
        for f in sorted(fs):
            if f not in SKIP and not f.startswith('._'):
                yield os.path.join(d, f)


def is_media(path):
    return os.path.splitext(path)[1].lower() in MEDIA


def recording_times(paths, progress=_noop):
    """{path: 'YYYY-MM-DD HH:MM:SS'} for the files ExifTool can date."""
    out = {}
    for i in range(0, len(paths), 500):
        res = subprocess.run(['exiftool', '-json', '-api', 'QuickTimeUTC', '-api', 'LargeFileSupport=1', '-d', '%Y-%m-%d %H:%M:%S',
                              *[f'-{t}' for t in DATE_TAGS], *paths[i:i + 500]],
                             capture_output=True, text=True).stdout
        for r in json.loads(res or '[]'):
            for t in DATE_TAGS:
                v = str(r.get(t, ''))
                if re.match(r'^(19[7-9]\d|20\d\d)-(0[1-9]|1[0-2])-\d\d \d\d:\d\d:\d\d$', v):
                    out[r['SourceFile']] = v
                    break
        progress(min(i + 500, len(paths)), len(paths), 'reading recording dates')
    return out


def recording_months(paths, progress=_noop):
    """{path: 'YYYY-MM'} for the files ExifTool can date."""
    return {p: t[:7] for p, t in recording_times(paths, progress).items()}


FACT_TAGS = [*DATE_TAGS, 'GPSLatitude#', 'GPSLongitude#', 'Make', 'Model', 'ImageWidth', 'ImageHeight', 'UserComment']


class FactCache:
    """What ExifTool said about a file, remembered in <state>/facts.db by (name, size, modified
    time): a file that is moved keeps all three, so filing a photo does not mean reading it again.
    Two files with the same name, size and time to the nanosecond are the same photo."""

    def __init__(self, cfg):
        try:
            self.db = sqlite3.connect(os.path.join(cfg.state, 'facts.db'), timeout=30)
            self.db.execute('PRAGMA journal_mode=WAL')
            self.db.execute('CREATE TABLE IF NOT EXISTS facts (name TEXT, size INT, mtime INT, facts TEXT, PRIMARY KEY (name, size, mtime))')
        except sqlite3.Error:
            self.db = None    # no cache is slower, never wrong

    @staticmethod
    def key(path):
        st = os.stat(path)
        return (os.path.basename(path), st.st_size, st.st_mtime_ns)

    def get(self, path):
        if not self.db:
            return None
        try:
            row = self.db.execute('SELECT facts FROM facts WHERE name=? AND size=? AND mtime=?', self.key(path)).fetchone()
        except (OSError, sqlite3.Error):
            return None
        return json.loads(row[0]) if row else None

    def put(self, path, facts):
        if self.db:
            try:
                self.db.execute('INSERT OR REPLACE INTO facts VALUES (?,?,?,?)', (*self.key(path), json.dumps(facts)))
            except (OSError, sqlite3.Error):
                pass

    def close(self):
        if self.db:
            self.db.commit()
            self.db.close()


def read_facts(paths, progress=_noop, cache=None):
    """{path: {'t': 'YYYY-MM-DD HH:MM:SS' or '', 'gps': [lat, lon] or None, 'cam': the camera or '',
    'w', 'h', 'note'}} for every path: when and where a file was recorded and what made it."""
    out, todo = {}, []
    for p in paths:
        hit = cache.get(p) if cache else None
        if hit is None:
            todo.append(p)
        else:
            out[p] = hit
    for i in range(0, len(todo), 500):
        res = subprocess.run(['exiftool', '-json', '-api', 'QuickTimeUTC', '-api', 'LargeFileSupport=1', '-d', '%Y-%m-%d %H:%M:%S',
                              *[f'-{t}' for t in FACT_TAGS], *todo[i:i + 500]],
                             capture_output=True, text=True).stdout
        try:
            rows = json.loads(res or '[]')
        except ValueError:
            rows = []
        for r in rows:
            t = next((v for tag in DATE_TAGS if re.match(r'^(19[7-9]\d|20\d\d)-(0[1-9]|1[0-2])-\d\d \d\d:\d\d:\d\d$', v := str(r.get(tag, '')))), '')
            lat, lon = r.get('GPSLatitude'), r.get('GPSLongitude')
            gps = [lat, lon] if all(isinstance(v, (int, float)) for v in (lat, lon)) and (abs(lat) > .01 or abs(lon) > .01) else None
            num = lambda v: v if isinstance(v, int) else 0
            f = {'t': t, 'gps': gps, 'cam': ' '.join(str(r[k]).strip() for k in ('Make', 'Model') if r.get(k)),
                 'w': num(r.get('ImageWidth')), 'h': num(r.get('ImageHeight')), 'note': str(r.get('UserComment') or '')[:40]}
            out[r['SourceFile']] = f
            if cache:
                cache.put(r['SourceFile'], f)
        if cache and cache.db:
            cache.db.commit()
        progress(len(out), len(paths), 'reading dates, places and cameras')
    for p in paths:
        out.setdefault(p, {'t': '', 'gps': None, 'cam': '', 'w': 0, 'h': 0, 'note': ''})
    return out


PACKAGES = ('.photoslibrary', '.aplibrary', '.migratedphotolibrary')   # an app's library: its thumbnails are not photos to file


TAKEOUT_JSON = re.compile(r'^(.+?)(?:\.supplemental-metadata)?(\(\d+\))?\.json$')
EDITED = re.compile(r'-(edited|bearbeitet|modifié|editado|modificato)$', re.I)


def takeout_sidecars(files):
    """{photo: its Google Takeout .json} for the files given. Takeout names the .json after the
    photo: IMG_1.HEIC.supplemental-metadata.json (older exports: IMG_1.HEIC.json), a second
    IMG_1(1).HEIC gets IMG_1.HEIC.supplemental-metadata(1).json, and IMG_1-edited.HEIC has none of
    its own (it shares the original's). A name too long for Takeout is cut short in the .json."""
    jsons = collections.defaultdict(dict)            # folder -> {(photo name it describes, '(n)'): json}
    for f in files:
        if f.lower().endswith('.json'):
            m = TAKEOUT_JSON.match(os.path.basename(f))
            if m:
                jsons[os.path.dirname(f)][(m.group(1), m.group(2) or '')] = f
    out = {}
    for f in files:
        here = jsons.get(os.path.dirname(f))
        if not here or not is_media(f):
            continue
        name = os.path.basename(f)
        stem, ext = os.path.splitext(name)
        dup = re.search(r'\(\d+\)$', stem)
        n = dup.group(0) if dup else ''
        base = (stem[:-len(n)] if n else stem)
        for want in (base + ext, EDITED.sub('', base) + ext):
            hit = here.get((want, n))
            if not hit:                              # cut short: the one .json whose name the photo's name starts with
                cut = [j for (k, kn), j in here.items() if kn == n and len(k) >= 30 and want.startswith(k)]
                hit = cut[0] if len(cut) == 1 else None
            if hit:
                out[f] = hit
                break
    return out


def takeout_time(path):
    """When the photo was taken, as 'YYYY-MM-DD HH:MM:SS' in this machine's time zone, from a
    Takeout .json; '' when it does not say."""
    try:
        with open(path, encoding='utf-8') as f:
            ts = int(json.load(f).get('photoTakenTime', {}).get('timestamp', 0))
    except (OSError, ValueError, TypeError, AttributeError):
        return ''
    if ts <= 0:
        return ''
    t = time.localtime(ts)
    return time.strftime('%Y-%m-%d %H:%M:%S', t) if 1970 < t.tm_year <= time.localtime().tm_year + 1 else ''


def name_time(path):
    """A date (and time, if there is one) in the file's own name, as 'YYYY-MM-DD HH:MM:SS'; noon
    when the name has no time. '' when the name has no plausible date."""
    from . import nodate                             # nodate imports this module
    name = os.path.basename(path)
    day = nodate.hint(name)
    if not day:
        return ''
    try:
        return nodate.stamp(day, nodate.hint_time(name) or '12:00').replace(':', '-', 2)
    except ValueError:
        return ''


def loose_files(cfg, skipped=None):
    """Everything in the inbox that is sorted file by file: all of _inbox except events/. A photo
    library package (Apple Photos, Aperture) is left alone and added to `skipped`."""
    inbox, events = os.path.join(cfg.root, LOOSE[0]), os.path.join(cfg.root, *EVENTS)
    out = []
    for d, ds, fs in os.walk(inbox):
        keep = []
        for x in sorted(ds):
            p = os.path.join(d, x)
            if x in SKIP or p == events:
                continue
            if x.lower().endswith(PACKAGES):
                if skipped is not None:
                    skipped.append(p)
                continue
            keep.append(x)
        ds[:] = keep
        out += [os.path.join(d, f) for f in sorted(fs) if f not in SKIP and not f.startswith('._')]
    return out


def prune_empty(cfg, remove):
    """Folders left with nothing in them (or only .DS_Store, ._*, Thumbs.db). remove=False only
    counts them. Never media itself, the library root or the inbox."""
    keep = {cfg.root, cfg.lib, os.path.join(cfg.root, '_inbox'),
            os.path.join(cfg.root, *LOOSE), os.path.join(cfg.root, *EVENTS)}
    gone, family = [], os.path.join(cfg.root, FAMILY)
    for d, _, _ in os.walk(cfg.root, topdown=False):
        if d in keep or os.path.basename(d) in SKIP or d == family or d.startswith(family + os.sep):
            continue
        names = [n for n in os.listdir(d) if os.path.join(d, n) not in gone]
        if all(n in JUNK or n.startswith('._') for n in names):
            if remove:
                for n in names:
                    os.remove(os.path.join(d, n))
                os.rmdir(d)
            gone.append(d)
    return gone


# ----------------------------------------------------------------------------------------------
# Sorting the inbox
# ----------------------------------------------------------------------------------------------
class SortPlanner:
    def __init__(self, cfg, progress=_noop, cache=None, library=False, facts=None):
        self.cfg, self.progress, self.cache = cfg, progress, cache
        self.library, self.fact_cache = library, facts       # library: suggest moves for what is already filed too
        self.facts, self.times, self.guessed, self.kinds = {}, {}, {}, {}
        self.suggestions, self.of_day, self.event_on = {}, {}, {}
        self.moves, self.notes, self.taken, self.hashes = [], [], set(), {}
        self.alias = {}   # a planned destination -> the file that will be moved there
        self.sizes = collections.defaultdict(list)   # every sorted file, by size, for duplicates
        self.pairs = 0
        years = [os.path.join(cfg.lib, y) for y in (os.listdir(cfg.lib) if os.path.isdir(cfg.lib) else [])
                 if YEAR.match(y)]
        for base in years + [os.path.join(cfg.root, NODATE)]:
            if os.path.isdir(base):
                for p in files_under(base):
                    self.sizes[os.path.getsize(p)].append(p)

    # -- helpers
    def sha1(self, p):
        if p in self.alias:   # planned, not there yet: it is a copy of the file that will be moved there
            return self.sha1(self.alias[p])
        if p not in self.hashes and self.cache:
            self.hashes[p] = self.cache.digest(p)
        if p not in self.hashes:
            h = hashlib.sha1()
            with open(p, 'rb') as f:
                for b in iter(lambda: f.read(1 << 20), b''):
                    h.update(b)
            self.hashes[p] = h.hexdigest()
        return self.hashes[p]

    def duplicate_of(self, p, ignore=''):
        return next((q for q in self.sizes[os.path.getsize(p)]
                     if q != p and not q.startswith(ignore or '\0') and self.sha1(q) == self.sha1(p)), None)

    def free(self, path):
        b, e = os.path.splitext(path)
        n, c = 1, path
        while c.lower() in self.taken or os.path.lexists(c):
            c = f'{b}_{n}{e}'
            n += 1
        self.taken.add(c.lower())
        return c

    def free_set(self, folder, stem, exts):
        """Names for a still and its clip that are free for every one of them, with the same _N
        suffix: IMG_1.HEIC clashing must send IMG_1.MOV to IMG_1_1.MOV too, not leave it behind."""
        n = 0
        while True:
            names = [os.path.join(folder, f'{stem}{"_%d" % n if n else ""}{e}') for e in exts]
            if not any(c.lower() in self.taken or os.path.lexists(c) for c in names):
                self.taken.update(c.lower() for c in names)
                return names
            n += 1

    def move(self, src, dst, why, kind, group=None):
        self.moves.append({'id': len(self.moves), 'src': self.cfg.rel(src), 'dst': self.cfg.rel(dst),
                           'why': why, 'kind': kind, 'group': group})

    def remember(self, planned, source):
        """Later files in this run count `source` as sorted, at the path it will have."""
        self.alias[planned] = source
        self.sizes[os.path.getsize(source)].append(planned)

    def drop_duplicate(self, p, dup, group=None):
        """A copy of dup, which is already sorted: file it under _duplicates/, beside its copy."""
        home = self.cfg.lib if dup.startswith(self.cfg.lib + '/') else self.cfg.root
        dest = self.free(os.path.join(self.cfg.root, DUPS, os.path.relpath(os.path.dirname(dup), home),
                                      os.path.basename(p)))
        self.move(p, dest, f'copy of {self.cfg.rel(dup)}', 'duplicate', group)
        return dest

    # -- what each file is, and which belong together
    def filed(self):
        """Every photo and video already in the library's year folders."""
        cfg = self.cfg
        years = [os.path.join(cfg.lib, y) for y in sorted(os.listdir(cfg.lib) if os.path.isdir(cfg.lib) else []) if YEAR.match(y)]
        return [p for y in years if os.path.isdir(y) for p in files_under(y) if is_media(p)]

    def prepare(self, loose):
        """Read every file's facts once (the inbox, and the library for what is usual), say what
        each file is, and find the trips and busy days among them."""
        cfg = self.cfg
        media, filed = [p for p in loose if is_media(p)], self.filed()
        aside = [p for p in files_under(os.path.join(cfg.root, NODATE)) if is_media(p)] if self.library and os.path.isdir(os.path.join(cfg.root, NODATE)) else []
        self.facts = read_facts(media + filed + aside, self.progress, self.fact_cache)
        self.times = {p: f['t'] for p, f in self.facts.items() if f['t']}
        takeout = takeout_sidecars(loose)
        for p in media:                                  # no date inside it: the Takeout .json beside it, then its name
            if p not in self.times:
                for source, t in (('Google Takeout .json', takeout_time(takeout[p]) if p in takeout else ''), ('the file name', name_time(p))):
                    if t:
                        self.times[p], self.guessed[p] = t, source
                        break
        self.kinds = {p: suggest.kind_of(os.path.basename(p), f) for p, f in self.facts.items()}
        clips = live_photos.pairs(media + filed)          # a Live Photo counts once, and is what its still is
        for clip, still in clips.items():
            self.kinds[clip] = self.kinds[still]
        photos = [{'t': self.times[p], 'gps': self.facts[p]['gps']} for p in media + filed
                  if p in self.times and self.kinds[p] == 'photo' and p not in clips]
        events = collections.defaultdict(set)             # event folders in the library -> the days of their photos
        for p in filed:
            parts = os.path.relpath(p, cfg.lib).split(os.sep)
            if len(parts) > 3 and MONTH.match(parts[1]) and p in self.times:
                events['/'.join([cfg.library, *parts[:3]])].add(suggest._day(self.times[p]))
        found, self.of_day = suggest.suggestions(photos, list(events.items()), remembered_names(cfg))
        on = collections.defaultdict(set)                  # a day -> the event folders with photos from it
        for folder, days in events.items():
            for d in days:
                on[str(d)].add(folder)
        self.event_on = {d: next(iter(f)) for d, f in on.items() if len(f) == 1}
        self.suggestions = {x['id']: x for x in found}
        self.filed_media = filed
        return aside

    def event_folder(self, s):
        return os.path.join(self.cfg.root, s['folder'] or os.path.join(self.cfg.library, s['month'][:4], s['month'][5:], s['name']))

    def choice(self, p, t, year=''):
        """Where a file goes when it is not simply filed by month: (kind, folder, why, the trip or
        day it belongs to). A screenshot is never a photo; a photo taken on a trip goes into the
        trip's event; a picture you were sent goes aside unless it arrived on a trip. A busy day
        only groups its photos: it is offered as an event, not made one."""
        kind = self.kinds.get(p, 'photo')
        if kind == 'screenshot':
            return 'screenshot', os.path.join(self.cfg.root, suggest.other_folder(kind, t or year)), 'a screenshot or a graphic, not a photo', None
        s = self.suggestions.get(self.of_day.get(t[:10])) if t else None
        if t and not (s and s['kind'] == 'trip'):           # an evening at home belongs to its night out before its day
            s = self.suggestions.get(self.of_day.get(suggest.night_key(t))) or s
        if s and (s['kind'] in ('trip', 'night') or s['folder']):      # a trip, a night out, or a day that already has its event folder
            return 'trip', self.event_folder(s), f'{"night out" if s["kind"] == "night" else "trip"}: {s["where"]}', s
        if kind == 'saved' and t and t[:10] in self.event_on:      # sent to you during an event you have: it goes with it
            folder = self.event_on[t[:10]]
            return 'trip', os.path.join(self.cfg.root, folder), f'sent or saved during {folder.rsplit("/", 1)[-1]}', None
        if kind == 'saved':
            return 'saved', os.path.join(self.cfg.root, suggest.other_folder(kind, t or year)), 'no camera and no place: received or downloaded', None
        return (None, None, None, s) if s else None

    # -- the loose inbox
    def sort_loose(self, files):
        media = [p for p in files if is_media(p)]
        side = {p for p in files if p.lower().endswith('.xmp')}
        takeout = takeout_sidecars(files)
        used = set(takeout.values())
        times, guessed = self.times, self.guessed       # guessed: photo -> where its date came from, when not from inside it
        months = {p: times[p][:7] for p in media if p in times}
        clip_of = live_photos.pairs(media)                 # clip -> still
        clips = {still: clip for clip, still in clip_of.items()}
        for p in media:
            if p in clip_of:
                continue   # sorted together with its still
            members = [p] + ([clips[p]] if p in clips else [])
            group = f'pair:{self.cfg.rel(p)}' if len(members) > 1 else None
            self.pairs += len(members) > 1
            first, plain = len(self.moves), None
            dups = [self.duplicate_of(m) for m in members]
            if all(dups):   # every half is already sorted: each is filed beside its copy
                dests = [self.drop_duplicate(m, d, group) for m, d in zip(members, dups)]
            else:   # new, or a pair with a half that is new: the pair is never split
                month = months.get(p) or next((months[m] for m in members if m in months), None)
                stem = live_photos.filed(os.path.basename(p))[0]
                exts = [live_photos.filed(m)[1] for m in members]     # Amazon's IMG_1.mov.qt is filed as IMG_1.mov
                if month:
                    y, mo = month.split('-')
                    folder, why, kind = os.path.join(self.cfg.lib, y, mo), f'recorded {month}', 'sorted'
                else:
                    folder = os.path.join(self.cfg.root, NODATE, self.cfg.rel(os.path.dirname(p)))
                    why, kind = 'no recording time', 'no date'
                live = f'; Live Photo with {os.path.basename(members[1])}' if len(members) > 1 else ''
                pick = self.choice(p, times.get(p) or next((times[m] for m in members if m in times), ''))
                if pick and pick[3]:      # part of a trip or a busy day: filing it by month stays one click away
                    plain = [{'dst': self.cfg.rel(os.path.join(folder, stem + e)), 'why': why + live, 'kind': kind} for e in exts]
                if pick and pick[0]:
                    kind, folder, why = pick[:3]
                dests = self.free_set(folder, stem, exts)
                for i, (m, dest) in enumerate(zip(members, dests)):
                    self.move(m, dest, why + live, kind, group)
                    if plain:
                        self.moves[-1].update(plain=plain[i], moment=pick[3]['id'])
                for m, dest in zip(members, dests):
                    self.remember(dest, m)
            with_photo = group or f'with:{self.cfg.rel(p)}'      # a sidecar is ticked and applied with its photo
            for m, dest in zip(members, dests):
                for sc in (m + '.xmp', os.path.splitext(m)[0] + '.xmp'):
                    if sc in side:
                        side.discard(sc)
                        self.move(sc, self.free(dest + '.xmp'), 'sidecar of ' + os.path.basename(m), 'sidecar', with_photo)
                if m in takeout and takeout[m] in used:     # an edited copy shares the original's: it goes once
                    used.discard(takeout[m])
                    self.move(takeout[m], self.free(dest + '.json'), 'Google Takeout data of ' + os.path.basename(m), 'sidecar', with_photo)
            if len(self.moves) > first + len(members):
                for mv in self.moves[first:]:
                    mv['group'] = with_photo
            if plain:                 # a sidecar goes loose with its photo
                for mv in self.moves[first:]:
                    mv.setdefault('plain', {'dst': os.path.join(os.path.dirname(plain[0]['dst']), os.path.basename(mv['dst'])), 'why': mv['why'], 'kind': mv['kind']})
            taken = times.get(p) or next((times[m] for m in members if m in times), None)
            preset = next((mv['moment'] for mv in self.moves[first:] if mv.get('moment')), None)
            for mv in self.moves[first:]:
                if taken and mv['kind'] != 'duplicate':
                    mv['t'] = taken          # when it was taken, for grouping into moments
                if preset and mv['kind'] != 'duplicate':
                    mv['moment'] = preset    # a sidecar belongs to its photo's trip
                src = self.cfg.abs(mv['src'])
                if src in guessed and mv['kind'] in ('sorted', 'trip'):
                    mv['set_date'] = times[src].replace('-', ':', 2)   # written into the file when applied
                    mv['why'] += f'; date from {guessed[src]}'
        return [p for p in files if not is_media(p) and (not p.lower().endswith('.xmp') or p in side)
                and (p not in takeout.values() or p in used)]

    # -- events
    def place_event(self, folder):
        files = list(files_under(folder))
        media = [p for p in files if is_media(p)]
        months = recording_months(media, self.progress)
        if not months:
            self.notes.append(f'event has no dated photos, left where it is: {self.cfg.rel(folder)}')
            return files
        spread = collections.Counter(months.values())
        # The month most of its photos are from, so a few strays cannot carry the event off.
        # If the month just before has at least half as many, the event started there: a trip
        # from the 28th to the 5th belongs to the first month.
        top, count = spread.most_common(1)[0]
        ty, tm = map(int, top.split('-'))
        before = f'{ty - (tm == 1)}-{12 if tm == 1 else tm - 1:02d}'
        chosen = before if spread.get(before, 0) * 2 >= count else top
        y, m = chosen.split('-')
        by = 'started the month before' if chosen == before else 'most photos'
        named = NAMED.match(os.path.basename(folder))
        if named and '-'.join(named.groups()) != chosen:
            by += f'; CHECK: name says {"-".join(named.groups())}'
        mix = ', '.join(f'{k}:{v}' for k, v in sorted(spread.items()))
        dest = os.path.join(self.cfg.lib, y, m, os.path.basename(folder))
        if os.path.abspath(folder) == os.path.abspath(dest):
            return []
        group = f'event:{self.cfg.rel(folder)}'
        if not os.path.lexists(dest) and dest.lower() not in self.taken:
            self.taken.add(dest.lower())
            self.move(folder, dest, f'event {y}-{m} by {by} ({len(media)} photos; {mix})', 'event', group)
            return []
        # same event already in its month: merge file by file
        clip_of = live_photos.pairs(media)
        clips = {still: clip for clip, still in clip_of.items()}
        for p in files:
            if p in clip_of:
                continue   # merged together with its still
            members = [p] + ([clips[p]] if p in clips else [])
            dups = [self.duplicate_of(m, ignore=folder + '/') if is_media(m) else None for m in members]
            if all(dups):
                for m, d in zip(members, dups):
                    self.drop_duplicate(m, d, group)
                continue
            why = f'merged into {self.cfg.rel(dest)}'
            target = os.path.join(dest, os.path.relpath(p, folder))
            if len(members) == 1:
                self.move(p, self.free(target), why, 'merged', group)
            else:
                stem = os.path.splitext(os.path.basename(target))[0]
                names = self.free_set(os.path.dirname(target), stem, [os.path.splitext(m)[1] for m in members])
                for m, name in zip(members, names):
                    self.move(m, name, why + '; Live Photo', 'merged', group)
        return []

    # -- what is already filed
    def sort_filed(self, aside):
        """The same questions for photos already filed by month, and for those set aside with no
        date: screenshots and saved pictures leave for _other/, a trip's photos are gathered into
        its event, a busy day's photos are grouped so they can be made one. A photo that is not
        any of those is not mentioned. Event folders are left as they are."""
        cfg = self.cfg
        loose = [p for p in self.filed_media if MONTH.match(os.path.basename(os.path.dirname(p)))
                 and YEAR.match(os.path.basename(os.path.dirname(os.path.dirname(p))))]
        clip_of = live_photos.pairs(loose + aside)
        clips = {still: clip for clip, still in clip_of.items()}
        for p in loose + aside:
            if p in clip_of:
                continue
            members = [p] + ([clips[p]] if p in clips else [])
            t = self.times.get(p) or next((self.times[m] for m in members if m in self.times), '')
            if p in aside and not t:
                t = name_time(p)
            filed_in = os.path.basename(os.path.dirname(os.path.dirname(p))) if p not in aside else ''    # the year folder says when, if the file does not
            pick = self.choice(p, t, filed_in)
            if not pick:
                continue
            kind, folder, why, s = pick
            group = f'pair:{cfg.rel(p)}' if len(members) > 1 else None
            first = len(self.moves)
            if kind:
                stem = live_photos.filed(os.path.basename(p))[0]
                dests = self.free_set(folder, stem, [live_photos.filed(m)[1] for m in members])
                for m, dest in zip(members, dests):
                    self.move(m, dest, why, kind, group)
                    for sc in (m + '.xmp', os.path.splitext(m)[0] + '.xmp'):
                        if os.path.isfile(sc):
                            self.move(sc, self.free(dest + '.xmp'), 'sidecar of ' + os.path.basename(m), 'sidecar', group or f'with:{cfg.rel(p)}')
            else:                 # a busy day: nothing moves unless it is made an event
                for m in members:
                    self.move(m, m, 'stays where it is', 'stay', group)
            if len(self.moves) > first + len(members):
                for mv in self.moves[first:]:
                    mv['group'] = group or f'with:{cfg.rel(p)}'
            for mv in self.moves[first:]:
                if t:
                    mv['t'] = t
                if s:                 # part of a trip or a busy day: staying where it is stays one click away
                    mv.update(moment=s['id'], plain={'dst': mv['src'], 'why': 'stays where it is', 'kind': 'stay'})

    def run(self):
        cfg = self.cfg
        stray = sorted(y for y in os.listdir(cfg.root) if YEAR.match(y) and os.path.isdir(os.path.join(cfg.root, y)))
        if stray:
            self.notes.append(f'year folders outside {cfg.library}/: {", ".join(stray)}; move them into it')
        events_dir = os.path.join(cfg.root, *EVENTS)
        packages = []
        loose = loose_files(cfg, packages)
        aside = self.prepare(loose)
        left = self.sort_loose(loose)
        if self.library:
            self.sort_filed(aside)
        for p in packages:
            self.notes.append(f'a photo library package, left where it is (export its photos into the inbox instead): {cfg.rel(p)}')
        if os.path.isdir(events_dir):
            for name in sorted(os.listdir(events_dir)):
                p = os.path.join(events_dir, name)
                if os.path.isdir(p) and name not in SKIP:
                    left += self.place_event(p)
                elif os.path.isfile(p) and not name.startswith('.'):
                    left.append(p)
        for y in sorted(os.listdir(cfg.lib) if os.path.isdir(cfg.lib) else []):
            yp = os.path.join(cfg.lib, y)
            if YEAR.match(y) and os.path.isdir(yp):
                for name in sorted(os.listdir(yp)):
                    p = os.path.join(yp, name)
                    if os.path.isdir(p) and not MONTH.match(name) and name not in SKIP:
                        left += self.place_event(p)
        return left


def remembered_names(cfg):
    """{the day a trip or busy day started: the event name you gave it}, so the next scan offers
    your name again and not its own guess."""
    try:
        with open(os.path.join(cfg.state, 'event_names.json'), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def remember_name(cfg, start, name):
    names = {**remembered_names(cfg), start: name}
    with open(os.path.join(cfg.state, 'event_names.json'), 'w', encoding='utf-8') as f:
        json.dump(names, f, indent=1, sort_keys=True)


def plan_sort(cfg, progress=_noop, library=False):
    """What sorting the inbox (and year-level event folders) would do. With library, also what the
    same rules would do to photos already filed: screenshots out, trips gathered into events."""
    cache, facts = HashCache(cfg), FactCache(cfg)
    planner = SortPlanner(cfg, progress, cache, library, facts)
    progress(0, 0, 'looking through the inbox')
    try:
        left = planner.run()
    finally:
        cache.close()
        facts.close()
    moments = assign_moments(planner.moves)
    kinds = collections.Counter(m['kind'] for m in planner.moves)
    used = {m['moment'] for m in planner.moves if m.get('moment')}
    return {'kind': 'sort', 'moves': planner.moves, 'left': [cfg.rel(p) for p in left],
            'notes': planner.notes, 'scope': 'library' if library else 'inbox',
            'suggestions': {k: v for k, v in planner.suggestions.items() if k in used},
            'stats': {'moves': sum(1 for m in planner.moves if m['kind'] != 'stay'), 'kinds': dict(kinds), 'pairs': planner.pairs,
                      'left': len(left), 'empty_folders': len(prune_empty(cfg, False)), 'moments': moments}}


def _unit(m):
    """What is decided as one: a Live Photo pair, or a file. A sidecar goes with its photo."""
    return m.get('group') or f'm{m["id"]}'


def assign_moments(moves):
    """Give each dated loose move a moment ('k1', 'k2', … in time order): photos with no gap of
    more than MOMENT_GAP between them. A sidecar follows the photo it describes. Returns how many."""
    ts, preset = {}, {_unit(m) for m in moves if m.get('moment')}      # a trip or a busy day is one moment already
    for m in moves:
        if m.get('t') and m['kind'] not in ('sidecar', 'screenshot', 'saved') and _unit(m) not in preset:
            ts.setdefault(_unit(m), m['t'])
    order = sorted(ts, key=lambda k: ts[k])
    which, n, last = {}, 0, None
    for k in order:
        t = time.mktime(time.strptime(ts[k], '%Y-%m-%d %H:%M:%S'))
        if last is None or t - last > MOMENT_GAP:
            n += 1
        which[k], last = f'k{n}', t
    by_name = {}                       # IMG_1.HEIC and IMG_1 -> its moment, for sidecars named either way
    for m in moves:
        if m.get('t') and m['kind'] != 'sidecar' and _unit(m) in which:
            by_name[m['src']] = by_name[os.path.splitext(m['src'])[0]] = which[_unit(m)]
    for m in moves:
        if m.get('t') and not m.get('moment'):
            k = which.get(_unit(m)) or (by_name.get(m['src'][:-4]) if m['kind'] == 'sidecar' else None)
            if k:
                m['moment'] = k
    return len({m['moment'] for m in moves if m.get('moment')})


def moment_cards(plan, library='library'):
    """One card per moment, in time order: when, how many photos, where they came from, where they
    are going now (choices already made included) and a few to look at."""
    off_groups, off_kinds = set(plan.get('excluded', [])), set(plan.get('excluded_kinds', []))
    cards, pending = {}, set(plan.get('pending', ()))
    for m in plan['moves']:
        k = m.get('moment')
        if not k or m['id'] in pending:
            continue
        c = cards.setdefault(k, {'id': k, 'start': m['t'], 'end': m['t'], 'units': set(), 'on': set(),
                                 'files': 0, 'from': collections.Counter(), 'to': collections.Counter(),
                                 'also': collections.Counter(), 'months': collections.Counter(), 'sample': [], 'custom': False})
        c['files'] += 1
        c['custom'] |= m['kind'] == 'folder' or bool(m.get('also'))
        c['event'] = c.get('event', False) or m['kind'] == 'trip'
        if m['kind'] == 'sidecar':
            continue
        unit = _unit(m)
        c['start'], c['end'] = min(c['start'], m['t']), max(c['end'], m['t'])
        if unit not in c['units']:     # a Live Photo counts once, by its still
            c['units'].add(unit)
            if unit not in off_groups and m['kind'] not in off_kinds:
                c['on'].add(unit)
            c['months'][m['t'][:7]] += 1
            parts = m['src'].split('/')
            c['from'][library if parts[0] == library else parts[1] if len(parts) > 2 else LOOSE[0]] += 1
            c['to'][os.path.dirname(m['dst'])] += 1
            if m.get('also'):
                c['also'][os.path.dirname(m['also'])] += 1
            if len(c['sample']) < 8:
                c['sample'].append(m['src'])
    out = []
    for c in sorted(cards.values(), key=lambda c: c['start']):
        month = c['months'].most_common(1)[0][0]
        hint = (plan.get('suggestions') or {}).get(c['id'])
        out.append({'suggest': hint and {k: hint[k] for k in ('kind', 'name', 'where')}, 'event': c.get('event', False),
                    'id': c['id'], 'start': c['start'], 'end': c['end'], 'photos': len(c['units']), 'selected': len(c['on']),
                    'files': c['files'], 'month': month, 'event_in': f'{library}/{month[:4]}/{month[5:]}',   # where a new event for it goes
                    'from': [k for k, _ in c['from'].most_common()], 'to': [list(x) for x in c['to'].most_common()], 'also': [list(x) for x in c['also'].most_common()],
                    'sample': c['sample'], 'custom': c['custom']})
    return out


# ----------------------------------------------------------------------------------------------
# Byte-identical duplicates
# ----------------------------------------------------------------------------------------------
def _in_library(cfg, rel):
    """library/2025/06/x -> 2025/06/x; anything else unchanged"""
    return rel.split('/', 1)[1] if rel.startswith(cfg.library + '/') else rel


def in_library(cfg, rel):
    return rel.startswith(cfg.library + '/')


def duplicate_scope(cfg, files):
    """Where a group's copies are: 'outside' (none in the library), 'one' (one in it: the keeper, as
    a rule) or 'multi' (several in it, so it needs a look)."""
    n = sum(1 for f in files if in_library(cfg, f))
    return 'outside' if n == 0 else 'multi' if n > 1 else 'one'


def _rank(cfg, rel):
    """Lower is a better copy to keep. A copy in the library always beats one outside it, whatever
    the folders are called; after that, where it sits in the library and how its name looks decide."""
    parts = _in_library(cfg, rel).split('/')
    if parts[0] == FAMILY:              # ranked against the other family copies only, by the same rules
        parts = parts[1:]
    top = parts[0]
    if YEAR.match(top) and len(parts) >= 4 and MONTH.match(parts[1]):
        place = 0                       # inside an event folder in a month
    elif YEAR.match(top) and len(parts) == 3 and MONTH.match(parts[1]):
        place = 1                       # loose in a month folder
    elif top == NODATE:
        place = 3
    elif top == '_inbox':
        place = 4
    elif top == DUPS:
        place = 5
    else:
        place = 2
    name = parts[-1]
    # an ID name from the old Immich (2ae8dca5-6443-...) loses to the real one (IMG_8005.MOV)
    id_name = bool(re.match(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-', name, re.I))
    # a clash suffix is _1, _2 added after a name that already ends in a number (IMG_8005_1)
    suffixed = bool(re.search(r'\d_\d{1,2}\.[^.]+$', name)) or bool(re.search(r' copy|\(\d+\)', name, re.I))
    return (not in_library(cfg, rel), place, id_name, suffixed, len(rel), rel)


def side(rel):
    """Whose a file is: FAMILY for the family's shared folder, '' for the owner's own."""
    return FAMILY if rel.split('/', 1)[0] == FAMILY else ''


def _digest(path, limit=None):
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        if limit:
            h.update(f.read(limit))
        else:
            for b in iter(lambda: f.read(1 << 20), b''):
                h.update(b)
    return h.hexdigest()


class HashCache:
    """SHA-1s remembered on disk by (path, size, modified time), in <state>/hashes.db.

    Reading 30,000 photos off the NAS takes a long time and is what makes a scan slow. A file
    that has not changed does not need reading again, so a scan that was cut short (a restart, a
    stop) picks up where it was, in seconds. Committed every couple of seconds, so a kill loses
    almost nothing. Only for scanning: a deletion always re-reads the bytes (delete_copy).
    """

    def __init__(self, cfg, fresh=False):
        self.fresh = fresh    # a full rescan: read every file again, and remember what it says
        try:
            self.db = sqlite3.connect(os.path.join(cfg.state, 'hashes.db'), timeout=30)
            self.db.execute('PRAGMA journal_mode=WAL')
            self.db.execute('CREATE TABLE IF NOT EXISTS hashes (path TEXT, part INT, size INT, mtime INT, digest TEXT, PRIMARY KEY (path, part))')
        except sqlite3.Error:
            self.db = None    # no cache is slower, never wrong
        self.last = time.time()

    def digest(self, path, limit=None):
        if not self.db:
            return _digest(path, limit)
        st, part = os.stat(path), limit or 0
        row = None if self.fresh else self.db.execute('SELECT size, mtime, digest FROM hashes WHERE path=? AND part=?', (path, part)).fetchone()
        if row and row[0] == st.st_size and row[1] == st.st_mtime_ns:
            return row[2]
        got = _digest(path, limit)
        self.db.execute('INSERT OR REPLACE INTO hashes VALUES (?,?,?,?,?)', (path, part, st.st_size, st.st_mtime_ns, got))
        if time.time() - self.last > 2:
            self.flush()
        return got

    def flush(self):
        if self.db:
            self.db.commit()
        self.last = time.time()

    def close(self):
        if self.db:
            self.flush()
            self.db.close()


def plan_duplicates(cfg, progress=_noop, checkpoint=None, full=False):
    """By default a file already read (same path, size and time) is not read again, so a rescan only
    reads what is new or changed. `full` reads every file again."""
    cache = HashCache(cfg, fresh=full)
    try:
        return _plan_duplicates(cfg, progress, checkpoint, cache)
    finally:
        cache.close()


def _plan_duplicates(cfg, progress, checkpoint, cache):
    """Groups of byte-identical photos and videos across the whole media folder, best copy first.
    Sidecars are left out: those of different photos are often identical, each belongs to its own.
    The family folder is compared too, but a group never mixes the two sides (see side())."""
    by_size, n, both = collections.defaultdict(list), 0, set()
    for d, ds, fs in os.walk(cfg.root):
        ds[:] = sorted(x for x in ds if x not in SKIP and not (d == cfg.root and x == TRASH))     # _trash is dealt with
        for f in fs:
            if f in SKIP or f.startswith('._') or not is_media(f):
                continue
            p = os.path.join(d, f)
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            if size:
                by_size[size].append(p)
                n += 1
    candidates = [ps for ps in by_size.values() if len(ps) > 1]
    total, done, found, last = sum(map(len, candidates)), 0, [], time.time()
    progress(0, total, f'{n} files; comparing the {total} that share a size with another')
    for ps in candidates:
        heads = collections.defaultdict(list)
        for p in ps:                     # the first 64 KiB rules most out cheaply
            heads[cache.digest(p, 65536)].append(p)
        for same_head in heads.values():
            if len(same_head) < 2:
                continue
            full = collections.defaultdict(list)
            for p in same_head:
                full[cache.digest(p)].append(p)
            for h, g in full.items():
                sides = collections.defaultdict(list)
                for p in g:
                    sides[side(cfg.rel(p))].append(p)
                if len(sides) > 1:
                    both.add(h)
                found += [(h, ps) for ps in sides.values() if len(ps) > 1]
        done += len(ps)
        progress(done, total, f'comparing files · {len(found)} groups of copies found so far')
        # Every few seconds, hand over what has been found: a group is complete the moment it is
        # found (all files of its size were compared), so it can be looked at before the scan ends.
        if checkpoint and found and time.time() - last > 5:
            checkpoint(_duplicate_plan(cfg, found, n, len(both)))
            last = time.time()
    return _duplicate_plan(cfg, found, n, len(both))


def _duplicate_plan(cfg, found, scanned, both=0):
    groups, extra, extra_bytes = [], 0, 0
    for i, (h, g) in enumerate(sorted(found, key=lambda x: -os.path.getsize(x[1][0])), 1):
        rels = sorted((cfg.rel(p) for p in g), key=lambda r: _rank(cfg, r))
        size = os.path.getsize(g[0])
        groups.append({'id': f'd{i}', 'sha1': h[:12], 'size': size, 'files': rels, 'keep': rels[0]})
        extra += len(rels) - 1
        extra_bytes += size * (len(rels) - 1)
    return {'kind': 'duplicates', 'mode': 'file', 'groups': groups, 'moves': [], 'notes': [],
            'stats': {'scanned': scanned, 'groups': len(groups), 'extra': extra, 'extra_bytes': extra_bytes,
                      'both': both}}


def handled_by(run):
    """The paths a run moved away or deleted: they are no longer where any plan saw them."""
    return {m['src'] for m in run['moves'] if m['status'] in ('moved', 'deleted')}


def drop_handled(plan, gone):
    """Forget in a plan the files in `gone`, whoever dealt with them: a scan is a picture of the
    folder, and an apply (this plan's or another's) changes the folder. Returns True if anything
    in the plan changed. Choices already made for what is left stay."""
    if plan['kind'] == 'sort':
        moves = [m for m in plan['moves'] if m['src'] not in gone]
        if len(moves) == len(plan['moves']):
            return False
        plan['moves'] = moves
        plan['left'] = [f for f in plan.get('left', []) if f not in gone]
        kinds = collections.Counter(m['kind'] for m in moves)
        keys = {m.get('group') or f'm{m["id"]}' for m in moves}
        plan['excluded'] = [k for k in plan.get('excluded', []) if k in keys]
        plan['stats'] = {**plan['stats'], 'moves': sum(1 for m in moves if m['kind'] != 'stay'), 'kinds': dict(kinds),
                         'pairs': len({m['group'] for m in moves if (m.get('group') or '').startswith('pair:')}),
                         'left': len(plan['left'])}
        if 'moments' in plan['stats']:
            plan['stats']['moments'] = len({m['moment'] for m in moves if m.get('moment')})
        return True
    if not any(f in gone for f in ([f for g in plan['groups'] for f in g['files']] if plan['kind'] == 'duplicates'
                                   else [i['rel'] for i in plan['items']])):
        return False
    plan['rev'] = plan.get('rev', 0) + 1
    carry_forward(plan, {'moves': [{'src': f, 'status': 'moved'} for f in gone]})
    return True


def carry_forward(plan, run):
    """After an apply, drop from a plan what the run dealt with and keep the rest, so the scan is
    still there to carry on with instead of being thrown away. Returns how many moves (groups for
    duplicates, files for Immich) are still open."""
    gone = handled_by(run)
    plan['rev'] = plan.get('rev', 0) + 1
    if plan['kind'] == 'sort':
        drop_handled(plan, gone)
        return sum(1 for m in plan['moves'] if m['kind'] != 'stay')    # a photo that stays is nothing left to do
    if plan['kind'] == 'duplicates':
        groups = []
        for g in plan['groups']:
            files = [f for f in g['files'] if f not in gone]
            if len(files) > 1:
                groups.append({**g, 'files': files, 'keep': g['keep'] if g['keep'] in files else files[0]})
        plan['groups'] = groups
        left = sum(len(g['files']) - 1 for g in groups)
        plan['excluded'] = [i for i in plan.get('excluded', []) if i in {g['id'] for g in groups}]
        plan['stats'] = {**plan['stats'], 'groups': len(groups), 'extra': left,
                         'extra_bytes': sum(g['size'] * (len(g['files']) - 1) for g in groups)}
        return len(groups)
    if plan['kind'] == 'immich':
        items = [i for i in plan['items'] if i['rel'] not in gone]
        plan['items'] = items
        on_disk = [i for i in items if i['status'] == 'file']
        plan['excluded'] = [k for k in plan.get('excluded', []) if k in {f'immich:{i["id"]}' for i in on_disk}]
        plan['stats'] = {**plan['stats'], 'assets': len(items), 'kinds': dict(collections.Counter(i['status'] for i in items)),
                         'live': sum(1 for i in on_disk if i['clip']),
                         'bytes': sum(i['size'] + (i['clip'] or {}).get('size', 0) for i in on_disk)}
        return len(on_disk)
    return 0


def live_mates(cfg, plan):
    """{file: its Live Photo half} for the files in a duplicates plan: the part of working out the
    moves that has to look at the disk."""
    files = [cfg.abs(rel) for g in plan['groups'] for rel in g['files']]
    return {cfg.rel(path): cfg.rel(half) for path, half in live_photos.partners(files).items()}


def trash_dst(cfg, rel, taken=()):
    """Where a file goes in _trash: the same path under it, so you can see where it came from, with
    _1, _2 added if something is already there."""
    c = os.path.join(cfg.root, TRASH, rel)
    b, e = os.path.splitext(c)
    n = 1
    while c.lower() in taken or os.path.lexists(c):
        c = f'{b}_{n}{e}'
        n += 1
    return cfg.rel(c)


def duplicate_moves(cfg, plan, mate=None):
    """The moves a duplicates plan makes with its current keep choices, and the copies left alone
    because their Live Photo half is staying. Computed from the folder as it is now."""
    trashing = plan.get('mode') in ('trash', 'delete')   # put the extra copies in _trash instead of filing them beside the kept one ('delete' is how an older plan said it)
    excluded = set(plan.get('excluded', []))
    groups = [g for g in plan['groups'] if g['id'] not in excluded]
    marked = {rel: rel == g['keep'] for g in plan['groups'] for rel in g['files']}
    if mate is None:
        mate = live_mates(cfg, plan)
    taken, moves, protected = set(), [], []
    for g in groups:
        keep = g['keep']
        if keep not in g['files'] or not os.path.exists(cfg.abs(keep)):
            protected.append({'path': keep, 'why': 'the copy to keep is missing; group left alone'})
            continue
        kept_dir, base = os.path.dirname(_in_library(cfg, keep)), cfg.root
        if side(keep):   # a family copy is filed in the family's own _duplicates
            base, kept_dir = os.path.join(cfg.root, FAMILY), kept_dir.partition('/')[2]
        if kept_dir.split('/')[0] == DUPS:
            kept_dir = kept_dir.split('/', 1)[1] if '/' in kept_dir else ''
        for rel in g['files']:
            if rel == keep or not os.path.exists(cfg.abs(rel)):
                continue
            if rel in mate and marked.get(mate[rel], True):   # kept, or not a duplicate at all
                protected.append({'path': rel, 'why': f'its Live Photo half {mate[rel]} is staying'})
                continue
            if trashing:   # the copy to keep is named, and checked again at the moment it is moved
                dst = trash_dst(cfg, rel, taken)
                taken.add(cfg.abs(dst).lower())
                moves.append({'id': len(moves), 'src': rel, 'dst': dst, 'kind': 'trash',
                              'why': f'identical to {keep}', 'group': g['id'], 'keep': keep})
                continue
            target = os.path.join(base, DUPS, kept_dir)
            if os.path.dirname(cfg.abs(rel)) == target.rstrip('/'):
                continue   # already filed beside its kept copy
            dst = os.path.join(target, os.path.basename(rel))
            b, e = os.path.splitext(dst)
            n, c = 1, dst
            while c.lower() in taken or os.path.lexists(c):
                c = f'{b}_{n}{e}'
                n += 1
            taken.add(c.lower())
            moves.append({'id': len(moves), 'src': rel, 'dst': cfg.rel(c), 'kind': 'duplicate',
                          'why': f'copy of {keep}', 'group': g['id']})
    return moves, protected


# ----------------------------------------------------------------------------------------------
# Applying and undoing
# ----------------------------------------------------------------------------------------------
# ----------------------------------------------------------------------------------------------
# Immich's trash
# ----------------------------------------------------------------------------------------------
def _immich_file(cfg, immich_path):
    """Where an Immich asset's file is in this library: (status, relative path or None)."""
    prefix = cfg.immich_prefix + '/'
    if not immich_path or not immich_path.startswith(prefix):
        return 'outside', None   # in Immich's own storage, not in this folder
    rel = immich_path[len(prefix):]
    try:
        path = cfg.abs(rel)
    except ValueError:
        return 'outside', None
    if os.path.islink(path):
        return 'symlink', rel
    return ('file' if os.path.isfile(path) else 'missing'), rel


def _kept_still(cfg, clip_rel, trashed):
    """A photo that is staying and has this clip's name (IMG_1.HEIC kept, IMG_1.jpeg trashed):
    the clip is its motion too, so it stays. Returns that photo's path, or None."""
    folder, name = os.path.split(cfg.abs(clip_rel))
    stem = os.path.splitext(name)[0].lower()
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return None
    for n in names:
        s, ext = os.path.splitext(n)
        rel = cfg.rel(os.path.join(folder, n))
        if s.lower() == stem and ext.lower() in live_photos.STILLS and rel not in trashed:
            return rel
    return None


def plan_immich(cfg, client, progress=_noop):
    """Every asset in Immich's trash, and where its file is in this library. A Live Photo's clip
    is shown with its still: the clip Immich linked (whatever it is called, IMG_6093.JPG with
    IMG_0239.MP4), or failing that the .MOV of the same name. A clip a photo that is staying
    also uses is left where it is. Changes nothing here or in Immich."""
    assets = client.trashed(progress)
    by_id = {a['id']: a for a in assets}
    clip_ids = {a['livePhotoVideoId'] for a in assets if a.get('livePhotoVideoId') in by_id}
    # What is staying: it names the clips that are not in the trash themselves (Immich hides a
    # clip behind its still, so trashing the still leaves the clip untrashed) and which clips a
    # kept photo still plays.
    try:
        staying = client.search_assets({'originalPath': {'startsWith': cfg.immich_prefix + '/'}}) if assets else []
    except immich_api.ImmichError as e:
        if ' 400 ' not in str(e):
            raise
        staying = []   # an older Immich without this search: clips are paired by name alone
    staying_by_id = {a['id']: a for a in staying}
    staying_by_path = {a.get('originalPath'): a for a in staying}
    used = {a['livePhotoVideoId']: a for a in staying if a.get('livePhotoVideoId')}   # clip id -> a kept photo playing it
    trashed_rels = {rel for rel in (_immich_file(cfg, a.get('originalPath'))[1] for a in assets) if rel}
    items, seen = [], set()
    for a in assets:
        if a['id'] in clip_ids:
            continue
        status, rel = _immich_file(cfg, a.get('originalPath'))
        if rel in seen:
            continue
        seen.add(rel)
        item = {'id': a['id'], 'name': a.get('originalFileName') or os.path.basename(a.get('originalPath') or ''),
                'immich_path': a.get('originalPath'), 'type': a.get('type'), 'status': status, 'rel': rel,
                'size': 0, 'sha1': immich_api.checksum_hex(a.get('checksum')), 'clip': None, 'clip_kept': None}
        if status == 'file':
            item['size'] = os.path.getsize(cfg.abs(rel))
            vid = a.get('livePhotoVideoId')
            clip, found = by_id.get(vid) or staying_by_id.get(vid), None
            if clip:
                cstatus, crel = _immich_file(cfg, clip.get('originalPath'))
                if cstatus == 'file':
                    found = {'rel': crel, 'size': os.path.getsize(cfg.abs(crel)),
                             'sha1': immich_api.checksum_hex(clip.get('checksum')), 'id': clip['id']}
            if not found and a.get('type') == 'IMAGE':
                half = live_photos.partner(cfg.abs(rel))   # its clip, found by name
                if half and os.path.isfile(half) and half.lower().endswith('.mov'):
                    known = staying_by_path.get(cfg.immich_prefix + '/' + cfg.rel(half))
                    found = {'rel': cfg.rel(half), 'size': os.path.getsize(half), 'sha1': '', 'id': known and known['id']}
            if found:
                keeper = used.get(found.pop('id'))
                kept = (_immich_file(cfg, keeper.get('originalPath'))[1] if keeper else None) or _kept_still(cfg, found['rel'], trashed_rels)
                if kept:
                    item['clip_kept'] = {'rel': found['rel'], 'by': kept}
                else:
                    item['clip'] = found
        items.append(item)
    kinds = collections.Counter(i['status'] for i in items)
    on_disk = [i for i in items if i['status'] == 'file']
    return {'kind': 'immich', 'mode': 'file', 'items': items, 'moves': [], 'notes': [],
            'stats': {'assets': len(items), 'kinds': dict(kinds), 'live': sum(1 for i in on_disk if i['clip']),
                      'bytes': sum(i['size'] + (i['clip'] or {}).get('size', 0) for i in on_disk)}}


def immich_moves(cfg, plan):
    """The removals a trash plan makes with its current ticks: each file that is on disk, with its
    Live Photo clip. By default a file is moved under _trash/ (undo puts it back); in delete mode
    it is removed for good, but only if it is still the file Immich trashed (same SHA-1)."""
    delete = plan.get('mode') == 'delete'
    taken, moves = set(), []
    for item in plan['items']:
        if item['status'] != 'file' or not os.path.isfile(cfg.abs(item['rel'])):
            continue
        for rel, sha1 in ((item['rel'], item['sha1']), *(((item['clip']['rel'], item['clip']['sha1']),) if item['clip'] else ())):
            m = {'id': len(moves), 'src': rel, 'dst': '', 'kind': 'purge' if delete else 'remove',
                 'why': 'in Immich\u2019s trash' + (' (its Live Photo clip)' if rel != item['rel'] else ''),
                 'group': f'immich:{item["id"]}', 'sha1': sha1}
            if not delete:
                m['dst'] = trash_dst(cfg, rel, taken)
                taken.add(cfg.abs(m['dst']).lower())
            moves.append(m)
    return moves


def purge_file(cfg, m):
    """Delete one file Immich trashed, but only if it is still that file: a regular file (never a
    link) whose SHA-1 is the one Immich recorded. Recorded, and cannot be undone."""
    src = cfg.abs(m['src'])
    entry = {'src': m['src'], 'dst': '', 'kind': 'purge', 'status': 'deleted', 'note': ''}
    if os.path.islink(src) or not os.path.isfile(src):
        entry.update(status='skipped', note='the file is no longer there')
    elif m.get('sha1') and _digest(src) != m['sha1']:
        entry.update(status='skipped', note='it is not the file Immich trashed any more (different content)')
    else:
        entry['sha1'] = _digest(src)
        try:
            os.remove(src)
        except OSError as e:
            entry.update(status='error', note=str(e))
    return entry


def nothing_ticked(plan):
    """An Inbox plan starts with nothing ticked: you tick what you have looked at, and apply that."""
    plan['excluded'] = sorted({m.get('group') or f'm{m["id"]}' for m in plan['moves']})
    plan['excluded_kinds'] = []


def selected_moves(plan, cfg=None, moves=None):
    """The moves of a plan that are ticked. A pair, an event or a duplicate group is ticked or
    unticked as a whole. `moves` is for a caller that has just worked them out."""
    if moves is None:
        moves = (duplicate_moves(cfg, plan)[0] if plan['kind'] == 'duplicates'
                 else immich_moves(cfg, plan) if plan['kind'] == 'immich' else plan['moves'])
    off_groups, off_kinds = set(plan.get('excluded', [])), set(plan.get('excluded_kinds', []))
    pending = set(plan.get('pending', ()))       # already queued to apply
    return [m for m in moves if (m.get('group') or f'm{m["id"]}') not in off_groups and m['kind'] not in off_kinds and m.get('id') not in pending
            and m['kind'] != 'stay']


def file_type(rel):
    """A file's type as its name says it: 'png' for Screenshot.PNG, '' for a folder or a bare name."""
    return os.path.splitext(rel)[1].lower().lstrip('.')


def own_folder(name):
    """A folder of your own inside the media folder, as a clean relative path, or an error. The
    inbox is refused: the next scan would only find the files there again."""
    parts = (name or '').replace('\\', '/').strip().strip('/').split('/')
    if not parts or any(not p.strip() or p != p.strip() or p.startswith('.') for p in parts):
        raise ValueError('name a folder inside the media folder, like screenshots or keep/receipts')
    if parts[0] == LOOSE[0]:
        raise ValueError(f'not inside {LOOSE[0]}: the next scan would sort the files again')
    return '/'.join(parts)


def subfolders(cfg, rel=''):
    """The folders directly inside a folder of the media folder, for picking a place to send files.
    Hidden and system folders are left out, and so is the inbox."""
    base = cfg.abs(rel) if rel else cfg.root
    try:
        names = os.listdir(base)
    except OSError:
        return []
    return sorted((n for n in names if not n.startswith('.') and n not in SKIP and os.path.isdir(os.path.join(base, n))
                   and not (base == cfg.root and n == LOOSE[0])), key=str.lower)


def send_to_folder(cfg, plan, ids, folder, copy=False):
    """Point the moves with these ids at a folder of your own, in place of where the sorter chose,
    or back at the sorter's choice for folder ''. Nothing is moved until the plan is applied.
    With copy, the move keeps its destination and a copy is also made in the folder (`also`); the
    family folder's "both". Back to the sorter's choice drops the copy too.

    A Live Photo's other half and a file's sidecar come along and are named alike. Nothing else
    does: one photo of an event being merged goes alone. A name already there, or already planned,
    gets _1, _2. Returns how many moves changed."""
    moves, ids = plan['moves'], set(ids)
    clip_of = live_photos.pairs([m['src'] for m in moves])            # clip -> still
    mate = {**clip_of, **{still: clip for clip, still in clip_of.items()}}
    srcs = {m['src'] for m in moves if m['id'] in ids}
    srcs |= {mate[s] for s in srcs if s in mate}
    of = {}                                    # a sidecar's path -> the path of the file it describes
    for s in srcs:
        if not s.lower().endswith('.xmp'):
            of[s + '.xmp'] = of[os.path.splitext(s)[0] + '.xmp'] = s
    chosen = [m for m in moves if m['src'] in srcs or m['src'] in of]
    if not folder:
        chosen = [m for m in chosen if 'planned' in m or 'also' in m]
        for m in chosen:
            m.update(m.pop('planned', {}))
            m.pop('also', None)
    else:
        folder = own_folder(folder)
        picked = {m['id'] for m in chosen}
        taken = {m['dst'].lower() for m in moves if m['id'] not in picked} | \
                {m['also'].lower() for m in moves if m.get('also') and m['id'] not in picked}
        if copy:
            taken |= {m['dst'].lower() for m in chosen}
        free = lambda rel: rel.lower() not in taken and not os.path.lexists(cfg.abs(rel))
        units = collections.defaultdict(list)   # what must be named alike: a pair, and a file with its sidecar
        for m in chosen:
            main = of.get(m['src'], m['src'])
            units[clip_of.get(main, main)].append(m)
        for unit in units.values():
            n = 0
            while True:
                names = {}
                for m in unit:
                    if m['src'] not in of:
                        stem, ext = live_photos.filed(os.path.basename(m['src']))
                        names[m['src']] = f'{folder}/{stem}{"_%d" % n if n else ""}{ext}'
                for m in unit:
                    if m['src'] in of:
                        main = names[of[m['src']]]
                        names[m['src']] = (main if m['src'] == of[m['src']] + '.xmp' else os.path.splitext(main)[0]) + '.xmp'
                if len({v.lower() for v in names.values()}) == len(names) and all(free(v) for v in names.values()):
                    break
                n += 1
            for m in unit:
                if copy:
                    m['also'] = names[m['src']]
                    taken.add(m['also'].lower())
                    continue
                m.pop('also', None)
                m.setdefault('planned', {k: m[k] for k in ('dst', 'why', 'kind')})
                m.update(dst=names[m['src']], why=f'your folder; the sorter chose {m["planned"]["dst"]}', kind='folder')
                taken.add(m['dst'].lower())
    plan['stats'] = {**plan['stats'], 'kinds': dict(collections.Counter(m['kind'] for m in moves))}
    return len(chosen)


SMALL_WORDS = {'a', 'an', 'and', 'at', 'by', 'feat', 'for', 'in', 'of', 'on', 'the', 'to', 'vs', 'with', 'x'}


def capitalised(words):
    """Every word of an event name with a capital: night_out is Night_Out. A small word (and, of,
    the, with) is left as written, so a band keeps its own styling (Empire_of_the_Sun,
    Mo_Lowda_and_The_Humble), and so is a word with a capital in it already (FKJ, iPhone)."""
    return '_'.join(w[:1].upper() + w[1:] if w.islower() and w not in SMALL_WORDS else w for w in words.split('_'))


def event_name(name, month):
    """A name for an event folder, in the one form they all have: YYYY_MM_Words, every word with a
    capital (see capitalised). 'tame impala' for September 2026 is 2026_09_Tame_Impala; a name that
    already starts with a year and month keeps them."""
    words = capitalised(re.sub(r'[^\w]+', '_', (name or '').strip(), flags=re.UNICODE).strip('_'))
    if not words:
        raise ValueError('give the event a name')
    return words if NAMED.match(words) else f'{month[:4]}_{month[5:7]}_{words}'


def place_name(name):
    """A name for a place folder inside an event (2026_10_Peru/Cusco): words like an event's, no date."""
    words = capitalised(re.sub(r'[^\w]+', '_', (name or '').strip(), flags=re.UNICODE).strip('_'))
    if not words or words.isdigit():
        raise ValueError('give the place a name, like Cusco')
    return words


def set_event(cfg, plan, moment, name=None):
    """Make a trip or a busy day an event with this name (or rename it), or with no name file its
    photos loose again: those from the inbox by month, those already filed where they are. Only the
    plan changes. Returns the folder, '' for loose."""
    s = (plan.get('suggestions') or {}).get(moment)
    if not s:
        raise ValueError('that is not a trip or a busy day of this scan')
    mine = [m for m in plan['moves'] if m.get('moment') == moment and m['kind'] != 'duplicate']
    if name is None:
        folder = ''
        for m in mine:
            m.pop('planned', None), m.pop('also', None)
            m.update(m.get('plain', {}))
    else:
        name = event_name(name, s['month'])
        folder = s['folder'] if s['folder'] and s['folder'].rsplit('/', 1)[-1] == name else f'{cfg.library}/{s["month"][:4]}/{s["month"][5:7]}/{name}'
        send_to_folder(cfg, plan, [m['id'] for m in mine], folder)
        for m in mine:
            m.pop('planned', None)                       # the event is the sorter's choice now, not a folder of your own
            if m['kind'] == 'folder':
                m.update(kind='trip', why=f'event: {s["where"]}')
        s['name'] = name
        remember_name(cfg, s['start'], name)
    plan['stats'] = {**plan['stats'], 'kinds': dict(collections.Counter(m['kind'] for m in plan['moves']))}
    return folder


def _make_dirs(cfg, folder):
    """Make a folder and the ones above it. Returns the folders it made, top first."""
    new, d = [], folder
    while d.startswith(cfg.root + os.sep) and not os.path.isdir(d):
        new.append(d)
        d = os.path.dirname(d)
    st = os.stat(cfg.root)
    os.makedirs(d, exist_ok=True)
    family = side(cfg.rel(folder)) == FAMILY
    for d in reversed(new):   # the NAS share's ACLs give a new folder mode 000; give it the owner and rwx like library/
        os.makedirs(d, exist_ok=True)
        if family:            # the family share's own ACLs decide who reads it: the owner's 700 would lock the family out
            continue
        try:
            os.chmod(d, 0o700)
            os.chown(d, st.st_uid, st.st_gid)
        except PermissionError:
            pass
    return list(reversed(new))


def _made_in_family(cfg, made):
    """The family folders a run made, as relative paths: Undo takes them away again once empty, as the
    family share is otherwise never pruned (the family's own empty folders stay)."""
    return [cfg.rel(d) for d in made if side(cfg.rel(d)) == FAMILY]


def _unmake(cfg, rels):
    """Remove these folders, deepest first, each only when nothing (but junk) is left in it."""
    for rel in sorted(rels, key=lambda r: r.count('/'), reverse=True):
        d = cfg.abs(rel)
        try:
            names = os.listdir(d)
        except OSError:
            continue
        if all(n in JUNK or n.startswith('._') for n in names):
            for n in names:
                os.remove(os.path.join(d, n))
            os.rmdir(d)


FICLONE = 0x40049409


def _clone_file(src, dst):
    """dst becomes a copy of src, never overwriting: a reflink (shared blocks, no extra space) where
    the filesystem allows it, else a plain copy. Only the times come along: the mode and the
    permissions (ACLs) are the destination folder's, so a copy in the family folder is readable
    by the family, not private like the original in the personal folder."""
    with open(src, 'rb') as fs, open(dst, 'xb') as fd:
        try:
            fcntl.ioctl(fd.fileno(), FICLONE, fs.fileno())
        except OSError:
            shutil.copyfileobj(fs, fd, 1 << 22)
    st = os.stat(src)
    os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
    if os.path.getsize(dst) != st.st_size:
        os.remove(dst)
        raise OSError(f'the copy of {src} came out a different size')


def _clone(src, dst):
    """A file, or a folder with everything in it."""
    if not os.path.isdir(src) or os.path.islink(src):
        return _clone_file(src, dst)
    for d, ds, fs in os.walk(src):
        out = os.path.join(dst, os.path.relpath(d, src))
        os.makedirs(out, exist_ok=d != src)
        for f in fs:
            _clone_file(os.path.join(d, f), os.path.join(out, f))
    for d, _, _ in os.walk(src):           # folder times last: filling a folder changes its time
        st = os.stat(d)
        os.utime(os.path.join(dst, os.path.relpath(d, src)), ns=(st.st_atime_ns, st.st_mtime_ns))


def _same_copy(a, b):
    """True when b is still a copy of a: same files, same sizes, same bytes."""
    if os.path.isdir(a) != os.path.isdir(b):
        return False
    if not os.path.isdir(a):
        return os.path.getsize(a) == os.path.getsize(b) and _digest(a) == _digest(b)
    for d, _, fs in os.walk(a):
        for f in fs:
            p = os.path.join(d, f)
            q = os.path.join(b, os.path.relpath(p, a))
            if not os.path.isfile(q) or not _same_copy(p, q):
                return False
    return sum(len(fs) for _, _, fs in os.walk(a)) == sum(len(fs) for _, _, fs in os.walk(b))


def _remove(path):
    shutil.rmtree(path) if os.path.isdir(path) and not os.path.islink(path) else os.remove(path)


def _move(src, dst):
    """Rename, or across a mount (the family folder) copy then remove the original."""
    try:
        os.rename(src, dst)
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
        _clone(src, dst)
        _remove(src)


def apply_moves(cfg, moves, progress=_noop, record=None):
    """Make the moves, never overwriting anything. `record` is called with the run so far every
    few moves, so a crash still leaves a record to undo from. Returns the run."""
    run = {'started': time.time(), 'finished': None, 'moves': [], 'undone': None}
    total = len(moves)
    for i, m in enumerate(moves, 1):
        if m['kind'] == 'purge':
            run['moves'].append(purge_file(cfg, m))
            progress(i, total, 'deleting')
            continue
        src, dst = cfg.abs(m['src']), cfg.abs(m['dst'])
        entry = {'src': m['src'], 'dst': m['dst'], 'kind': m['kind'], 'status': 'moved', 'note': ''}
        if m['kind'] == 'copy':                # the file stays; a copy goes to dst (a photo kept in both folders)
            if not os.path.lexists(src):
                entry.update(status='skipped', note='the file is no longer there')
            elif os.path.lexists(dst):
                entry.update(status='skipped', note='something is already at the destination')
            else:
                try:
                    made = _make_dirs(cfg, os.path.dirname(dst))
                    _clone(src, dst)
                except OSError as e:
                    entry.update(status='error', note=str(e))
                else:
                    entry['status'] = 'copied'
                    if made := _made_in_family(cfg, made):
                        entry['made'] = made
            run['moves'].append(entry)
            progress(i, total, 'copying')
            if record and i % 200 == 0:
                record(run)
            continue
        if not os.path.lexists(src):
            entry.update(status='skipped', note='the file is no longer there')
        elif os.path.lexists(dst):
            entry.update(status='skipped', note='something is already at the destination')
        elif m.get('keep') and (why := _unlike_keeper(cfg, m)):
            entry.update(status='skipped', note=why, keep=m['keep'])
        elif m.get('also') and os.path.lexists(cfg.abs(m['also'])):
            entry.update(status='skipped', note='something is already where the copy goes')
        else:
            try:
                made = _make_dirs(cfg, os.path.dirname(dst))
                _move(src, dst)
            except OSError as e:
                entry.update(status='error', note=str(e))
            else:
                if made := _made_in_family(cfg, made):
                    entry['made'] = made
                if m.get('set_date'):          # before any copy, so the copy has the date too
                    from . import nodate
                    why = nodate.write_date(dst, m['set_date'])
                    entry['note'] = f'date not written: {why}' if why else f'date {m["set_date"][:10].replace(":", "-")} written'
                if m.get('also'):
                    entry['also'] = m['also']
                    try:
                        if made := _made_in_family(cfg, _make_dirs(cfg, os.path.dirname(cfg.abs(m['also'])))):
                            entry['made'] = entry.get('made', []) + made
                        _clone(dst, cfg.abs(m['also']))
                    except OSError as e:
                        entry.update(also_error=str(e))
                        del entry['also']
        run['moves'].append(entry)
        progress(i, total, 'moving')
        if record and i % 200 == 0:
            record(run)
    empty = prune_empty(cfg, True)
    run['pruned'] = [cfg.rel(d) for d in empty]
    run['finished'] = time.time()
    if record:
        record(run)
    return run


def _unlike_keeper(cfg, m):
    """Why an extra copy must not be moved away, or '' when it is still byte-for-byte the copy being
    kept. Always read from the disk, never from the cache: a missing or changed keeper means the
    copy stays."""
    src, keep = cfg.abs(m['src']), cfg.abs(m['keep'])
    if src == keep or not os.path.isfile(keep):
        return 'the copy being kept is missing'
    if os.path.getsize(src) != os.path.getsize(keep) or _digest(src) != _digest(keep):
        return 'no longer identical to the copy being kept'
    return ''


def undo_run(cfg, run, progress=_noop):
    """Put back every move of the run that was made, newest first. Never overwrites."""
    done = [m for m in run['moves'] if m['status'] in ('moved', 'copied')]
    result = {'restored': 0, 'skipped': [], 'not_restorable': sum(1 for m in run['moves'] if m['status'] == 'deleted')}
    for i, m in enumerate(reversed(done), 1):
        src, dst = cfg.abs(m['src']), cfg.abs(m['dst'])
        if m['status'] == 'copied':            # undoing a copy takes the copy away, if it is still the same
            if not os.path.lexists(dst):
                result['skipped'].append({'path': m['dst'], 'note': 'no longer there'})
            elif os.path.lexists(src) and not _same_copy(src, dst):
                result['skipped'].append({'path': m['dst'], 'note': 'the copy has changed since; left there'})
            else:
                _remove(dst)
                result['restored'] += 1
            progress(i, len(done), 'putting back')
            continue
        if not os.path.lexists(dst):
            result['skipped'].append({'path': m['dst'], 'note': 'no longer there'})
        elif os.path.lexists(src):
            result['skipped'].append({'path': m['src'], 'note': 'the original place is taken'})
        else:
            if m.get('also') and os.path.lexists(also := cfg.abs(m['also'])):
                if _same_copy(dst, also):
                    _remove(also)
                else:
                    result['skipped'].append({'path': m['also'], 'note': 'the copy has changed since; left there'})
            _make_dirs(cfg, os.path.dirname(src))
            _move(dst, src)
            result['restored'] += 1
        progress(i, len(done), 'putting back')
    prune_empty(cfg, True)
    _unmake(cfg, {d for m in done for d in m.get('made', ())})
    return result
