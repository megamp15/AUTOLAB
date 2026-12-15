"""Looking through what is already filed, and moving photos between those folders.

The sorter decides where a photo goes once. This is the second look: every event folder in the
library and every folder under _other, the photos inside, and a move for the ones that belong in
another event, in an event of their own, loose in their month, in _other or in _trash; or a photo
that belongs to the family too, moved to the family share or copied there. A move here is a run like
any other: it is in History and Undo puts everything back.
"""
import collections
import os
import re

from . import albums, core, pairs, previews, suggest

MONTH = re.compile(r'^(19[7-9]\d|20\d\d)-(0[1-9]|1[0-2])$')
OTHERS = (suggest.SHOTS, suggest.SAVED)


SIDECAR = re.compile(r'\.(xmp|json|aae)$', re.I)


def _sidecars(p):
    """The files that describe `p` and go where it goes: IMG_1.HEIC.xmp or IMG_1.xmp, the
    Google Takeout data (IMG_1.HEIC.json, IMG_1.HEIC.supplemental-metadata.json, IMG_1.json) and
    the edits an iPhone saves (IMG_1.AAE)."""
    folder, name = os.path.split(p)
    stem = pairs.split(name)[0]
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    out = []
    for n in sorted(names):
        if not SIDECAR.search(n) or n == name:
            continue
        low, ext = n.lower(), os.path.splitext(n)[1].lower()
        if (low.startswith(name.lower() + '.') and ext in ('.xmp', '.json')) \
                or low in (stem.lower() + '.xmp', stem.lower() + '.json', stem.lower() + '.aae'):
            out.append(os.path.join(folder, n))
    return out


def _media(folder):
    return [p for p in core.files_under(folder) if core.is_media(p)]


def _cover(cfg, rel):
    """The file a folder's card shows and a version for its address: the address changes when the
    cover does, so the browser can keep a cover for a day and still never show a stale one."""
    inside = previews.cover(cfg, rel)
    if not inside:
        return {'cover': None, 'version': ''}
    try:
        st = os.stat(cfg.abs(inside))
    except OSError:
        return {'cover': None, 'version': ''}
    return {'cover': inside, 'version': f'{st.st_size:x}-{st.st_mtime_ns:x}'}


def places_in(cfg, rel):
    """The place folders inside an event, each with how many photos and videos it holds."""
    return [{'name': n, 'photos': k} for n in core.subfolders(cfg, rel) if (k := len(_media(cfg.abs(f'{rel}/{n}'))))]


def event_of(cfg, path):
    """The event folder a filed file is in, at any depth ('library/2026/10/2026_10_Peru'), or ''."""
    parts = cfg.rel(path).split(os.sep)
    inside = len(parts) > 4 and parts[0] == cfg.library and core.YEAR.match(parts[1]) and core.MONTH.match(parts[2])
    return '/'.join(parts[:4]) if inside else ''


def folders(cfg):
    """Every folder there is to look through: the library's events, newest first, and the folders
    under _other, each with how many photos and videos it holds and the file its card shows."""
    events = []
    for e in albums._events(cfg):
        rel = f'{cfg.library}/{e["path"]}'
        events.append({'path': rel, 'folder': e['folder'], 'title': e['title'], 'month': f'{e["year"]}-{e["month"]}',
                       'photos': len(_media(cfg.abs(rel))), 'places': places_in(cfg, rel), **_cover(cfg, rel)})
    events.sort(key=lambda e: (e['month'], e['folder']), reverse=True)
    other = [{'path': f'{suggest.OTHER}/{n}', 'folder': n, 'photos': len(_media(cfg.abs(f'{suggest.OTHER}/{n}'))),
              **_cover(cfg, f'{suggest.OTHER}/{n}')} for n in core.subfolders(cfg, suggest.OTHER)]
    return {'events': events, 'other': other}


def _browsable(cfg, rel):
    """The folder as a clean relative path when it is an event folder, a place inside one, or inside _other."""
    parts = os.path.relpath(cfg.abs(rel), cfg.root).split(os.sep)
    event = len(parts) in (4, 5) and parts[0] == cfg.library and core.YEAR.match(parts[1]) and core.MONTH.match(parts[2])
    if not (event or (len(parts) >= 2 and parts[0] == suggest.OTHER)) or any(p.startswith('.') for p in parts):
        raise ValueError(f'not an event folder or a folder in {suggest.OTHER}: {rel}')
    return '/'.join(parts)


def files(cfg, rel, group='', offset=0, limit=200, q='', ext=''):
    """A page of the photos in a folder, oldest first, and how many each day holds (each year, for
    a folder in _other, which spans many). A Live Photo is one entry: its clip travels with it.
    `group` is a day or a year to show alone, or 'none' for photos with no date."""
    rel = _browsable(cfg, rel)
    if not os.path.isdir(cfg.abs(rel)):
        raise ValueError('not a folder')
    paths = _media(cfg.abs(rel))
    clips = pairs.pairs(paths)
    live = set(clips.values())
    cache = core.FactCache(cfg)
    try:
        facts = core.read_facts([p for p in paths if p not in clips], cache=cache)
    finally:
        cache.close()
    width = 4 if rel.split('/')[0] == suggest.OTHER else 10
    rows = []
    for p, f in facts.items():
        try:
            size = os.stat(p).st_size
        except OSError:
            continue
        rows.append({'path': cfg.rel(p), 'name': os.path.basename(p), 'taken': f['t'], 'group': f['t'][:width] or 'none',
                     'size': size, 'video': previews.is_video(p), 'live': p in live})
    rows.sort(key=lambda r: (not r['taken'], r['taken'], r['path']))
    groups = collections.Counter(r['group'] for r in rows)
    types = sorted({previews.ext(r['path']).lstrip('.') for r in rows})
    q = q.casefold().strip()
    shown = [r for r in rows if (not group or r['group'] == group)
             and q in r['name'].casefold() and (not ext or previews.ext(r['path']) == '.' + ext)]
    return {'folder': rel, 'total': len(rows), 'groups': dict(sorted(groups.items())), 'by': 'year' if width == 4 else 'day',
            'matching': len(shown), 'types': types, 'offset': offset, 'files': shown[offset:offset + limit]}


def _family_folder(name):
    """A folder in the family share, named as it is there (`2021_12_Dec_Tamu_Graduation`, or a
    folder inside one), as a path under _family. A new name makes a new folder."""
    parts = name.replace('\\', '/').strip().strip('/').split('/')
    if parts and parts[0] == core.FAMILY:
        parts = parts[1:]
    if not parts or any(not p.strip() or p != p.strip() or p.startswith(('.', '#', '@')) for p in parts) \
            or parts[0] in (core.DUPS, core.TRASH):
        raise ValueError('name a folder in the family share, like 2021_12_Dec_Tamu_Graduation')
    return '/'.join([core.FAMILY, *parts])


def _target(cfg, to):
    """What `to` asks for, checked: (how, value). Raises for anything else."""
    if to.get('trash'):
        return 'trash', None
    if to.get('loose'):
        return 'loose', None
    if to.get('other'):
        if to['other'] not in OTHERS:
            raise ValueError(f'{suggest.OTHER} has {" and ".join(OTHERS)}')
        return 'other', to['other']
    if to.get('event'):
        return 'event', str(to['event'])
    if to.get('family'):
        return ('copy' if to.get('copy') else 'family'), _family_folder(str(to['family']))
    if to.get('folder'):
        folder = _browsable(cfg, str(to['folder']))
        if not os.path.isdir(cfg.abs(folder)):
            raise ValueError(f'no such folder: {folder}')
        if to.get('place'):
            if folder.split('/')[0] != cfg.library or folder.count('/') != 3:
                raise ValueError('a place goes inside an event folder')
            folder = f'{folder}/{core.place_name(str(to["place"]))}'
        return 'folder', folder
    if to.get('places'):
        event = _browsable(cfg, str(to['places']['in']))
        if event.split('/')[0] != cfg.library or event.count('/') != 3:
            raise ValueError('places go inside an event folder')
        return 'places', {rel: f'{event}/{core.place_name(n)}' for rel, n in to['places']['of'].items()}
    raise ValueError('choose where the photos go')


def moves(cfg, rels, to):
    """(moves, left) to take these photos out of the folders they are in: an event, _other, or any
    other folder of the media folder but _trash (the inbox too, for a photo you place by hand). `to` is one of
    {'folder': an existing event or _other folder}, the same with 'place': a name for a place folder
    inside that event, {'places': {'in': an event, 'of': {file: place}}} to split an event into its
    places, {'event': a name, 'month': 'YYYY-MM'} for an
    event of their own (the month defaults to the earliest photo's), {'loose': True} for the
    library by month with no event, {'other': 'screenshots' or 'saved'}, {'trash': True},
    {'family': a folder in the family share} to move them there (family only), and the same with
    'copy': True to leave them here and put a copy there (in both). A photo already in that family
    folder, the same bytes under the same name, is left out.

    An event that goes whole (a rename, a merge, a copy for the family) keeps its place folders.

    A Live Photo's clip and a photo's sidecars (.xmp, Google's .json, an iPhone's .AAE) go with it
    and keep the same name; a sidecar listed among `rels` is not refused, it simply goes with its photo. A name already at
    the destination gets _1, _2. `left` lists what cannot go, with why: nothing there is touched."""
    how, value = _target(cfg, to)
    mains = []
    for rel in dict.fromkeys(rels):
        p = cfg.abs(rel)
        if SIDECAR.search(p) and os.path.isfile(p):
            continue                           # a sidecar listed with its photo: it goes with the photo
        parts = cfg.rel(p).split(os.sep)
        if len(parts) < 2 or parts[0] == core.TRASH or any(n.startswith('.') for n in parts) \
                or not core.is_media(p) or not os.path.isfile(p):
            raise ValueError(f'not a photo that can be moved from here: {rel}')
        mains.append(p)
    if not mains:
        raise ValueError('choose at least one photo')
    mate = pairs.partners(mains)
    for p in list(mains):                      # a clip ticked on its own still brings its photo
        if p in mate and mate[p] not in mains:
            mains.append(mate[p])
    cache = core.FactCache(cfg)
    try:
        facts = core.read_facts(mains, cache=cache)
    finally:
        cache.close()
    clip_of = pairs.pairs(mains)               # clip -> still, among what is going
    units = collections.defaultdict(list)
    for p in mains:
        units[clip_of.get(p, p)].append(p)
    if how == 'event':
        month = str(to.get('month') or '') or min((facts[p]['t'][:7] for p in units if facts[p]['t']), default='')
        if not MONTH.match(month):
            raise ValueError('none of these photos has a date: say which month the event was in')
        value = f'{cfg.library}/{month[:4]}/{month[5:7]}/{core.event_name(value, month)}'
    going = set(mains)
    flat = how == 'folder' and value.split('/')[0] == cfg.library and value.count('/') > 3      # into a place: no places inside a place
    whole = {e for e in {event_of(cfg, p) for p in mains} if e and e != value and not flat and going.issuperset(_media(cfg.abs(e)))}
    out, left, taken = [], [], set()
    free = lambda rel: rel.lower() not in taken and not os.path.lexists(cfg.abs(rel))
    for head, members in units.items():
        t = facts[head]['t'] or next((facts[p]['t'] for p in members if facts[p]['t']), '')
        if how == 'trash':
            folder = None
        elif how == 'loose':
            if not t:
                left.append({'src': cfg.rel(head), 'note': 'no date inside it, so no month to file it under'})
                continue
            folder = f'{cfg.library}/{t[:4]}/{t[5:7]}'
        elif how == 'other':
            folder = suggest.other_folder('screenshot' if value == suggest.SHOTS else 'saved', t)
        elif how == 'places':
            folder = value[cfg.rel(head)]
        else:
            event = event_of(cfg, head)
            folder = '/'.join([value, *cfg.rel(head).split(os.sep)[4:-1]]) if event in whole else value
        if folder is not None and os.path.dirname(cfg.rel(head)) == folder:
            left.append({'src': cfg.rel(head), 'note': 'already there'})
            continue
        if how in ('family', 'copy') and all(
                core._same_copy(p, cfg.abs(f'{folder}/{"".join(pairs.filed(os.path.basename(p)))}'))
                if os.path.isfile(cfg.abs(f'{folder}/{"".join(pairs.filed(os.path.basename(p)))}')) else False
                for p in members):
            left.append({'src': cfg.rel(head), 'note': f'already in {folder}'})
            continue
        sidecars = {}                          # sidecar -> the file it describes
        for p in members:
            for side in _sidecars(p):
                sidecars.setdefault(side, p)
        n = 0
        while True:
            names = {}
            for p in members:
                if folder is None:
                    names[p] = core.trash_dst(cfg, cfg.rel(p), taken) if not n else None
                else:
                    stem, ext = pairs.filed(os.path.basename(p))
                    names[p] = f'{folder}/{stem}{"_%d" % n if n else ""}{ext}'
            for side, p in sidecars.items():
                names[side] = core.trash_dst(cfg, cfg.rel(side), taken) if folder is None else \
                    names[p] + side[len(p):] if side.startswith(p) else pairs.split(names[p])[0] + side[len(pairs.split(p)[0]):]
            if folder is None or (len({v.lower() for v in names.values()}) == len(names) and all(free(v) for v in names.values())):
                break
            n += 1
        for src, dst in names.items():
            taken.add(dst.lower())
            out.append({'src': cfg.rel(src), 'dst': dst, 'kind': 'trash' if folder is None else 'copy' if how == 'copy' else 'refile'})
    return out, left
