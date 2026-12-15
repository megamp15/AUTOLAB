"""Suggestions for event folders that already exist: a better name, or two folders that are one event.

The sorter names an event when it makes it. Folders made by hand, renamed, or filled later drift:
a one-day event named only for its month, a night out named for the morning after, or the same
weekend in two folders. This looks at the dates inside each event folder and offers

  day    an event whose photos are all from one day gets that day in its name (2025_05_Houston
         -> 2025_05_20_Houston);
  date   a name with a day its photos do not have takes the day they start (2026_11_01_Houston,
         photos of Oct 30-31 -> 2026_10_30_Houston, in October);
  places a trip to more than one place gets a folder for each (2026_10_Peru/Cusco), and photos
         that came later go into the place folders it has. A city is one place. The name is the
         nearest town's, to correct before you apply it;
  merge  two folders whose days overlap or touch become the bigger one. An event inside a trip
         (four days or more: a concert day inside it) is kept apart on purpose.

Nothing is applied here. Each suggestion is a move the page offers; Apply makes it one undoable run,
and Dismiss keeps it out of the list for good (state/tidy-dismissed.json). A photo taken before five
in the morning counts to the day before, as a night out does.
"""
import collections
import datetime
import json
import os
import re
import threading
import time

from . import albums, core, pairs, places

DAY = re.compile(r'^((?:19|20)\d\d)_(0[1-9]|1[0-2])_(0[1-9]|[12]\d|3[01])_(.+)$')
MONTH_ONLY = re.compile(r'^((?:19|20)\d\d)_(0[1-9]|1[0-2])_(?!(?:0[1-9]|[12]\d|3[01])_)(.+)$')
MORNING = 5           # before this hour a photo belongs to the evening before
TOUCH = 1             # days apart that still make two folders one event
TRIP = 4              # days an event spans to be a trip, whose concert or wedding day inside stays its own
PLACE_KM = 25         # how far a place reaches from its middle: a city and its edges
NEAR_KM = 10          # this close to a photo in a place folder is that place
PLACE_MIN = 20        # photos that make a place worth a folder of its own
LATE_MIN = 5          # loose photos worth filing into the place folders a trip already has
SAME_OUTING = 4 * 3600    # a photo with no position is where the nearest one in time was, within this
_TTL = 120
_cache, _lock = {}, threading.Lock()


def _day(t):
    d = datetime.date(int(t[:4]), int(t[5:7]), int(t[8:10]))
    return d - datetime.timedelta(1) if len(t) >= 13 and int(t[11:13]) < MORNING else d


def _dismissed_file(cfg):
    return os.path.join(cfg.state, 'tidy-dismissed.json')


def dismissed(cfg):
    try:
        with open(_dismissed_file(cfg)) as f:
            return set(json.load(f))
    except (OSError, ValueError):
        return set()


def dismiss(cfg, sid):
    """Never offer this suggestion again."""
    gone = dismissed(cfg) | {str(sid)}
    tmp = _dismissed_file(cfg) + '.part'
    with open(tmp, 'w') as f:
        json.dump(sorted(gone), f)
    os.replace(tmp, _dismissed_file(cfg))
    _cache.clear()


def _events(cfg):
    """[(folder relative to the media folder, its name, the photos in it, {the days they are from}, the facts of every photo)]."""
    found = []
    for e in albums._events(cfg):
        rel = f'{cfg.library}/{e["path"]}'
        media = [p for p in core.files_under(cfg.abs(rel)) if core.is_media(p)]
        clips = pairs.pairs(media)
        found.append((rel, e['folder'], [p for p in media if p not in clips]))
    every = [p for _, _, media in found for p in media]
    cache = core.FactCache(cfg)
    try:
        facts = core.read_facts(every, cache=cache)
    finally:
        cache.close()
    return [(rel, name, media, {_day(facts[p]['t']) for p in media if facts.get(p, {}).get('t')}, facts)
            for rel, name, media in found]


def _rename(cfg, rel, name, day, why, kind, photos):
    new = f'{day:%Y_%m_%d}_{core.capitalised(name)}'
    return {'id': f'{kind}:{rel}', 'kind': kind, 'paths': [rel], 'photos': photos, 'why': why,
            'to': {'event': new, 'month': f'{day:%Y-%m}'},
            'target': f'{cfg.library}/{day:%Y}/{day:%m}/{new}'}


def _seconds(t):
    return datetime.datetime.strptime(t[:19], '%Y-%m-%d %H:%M:%S').timestamp() if len(t) >= 19 else None


def _split(cfg, rel, media, days, facts):
    """The suggestion that puts this event's loose photos into a folder per place, or None. Photos
    already in a place folder stay: they say where those places are."""
    if len(days) < 2:
        return None
    base = cfg.abs(rel)
    inside = {p: os.path.relpath(p, base).split(os.sep)[0] for p in media if os.path.dirname(p) != base}
    loose = sorted((p for p in media if p not in inside), key=lambda p: facts[p]['t'] or '~')
    known = {(n, round(g[0], 2), round(g[1], 2)) for p, n in inside.items() if (g := facts[p].get('gps'))}
    spots, at = [], {}                                 # new places as [middle, [photos]]; photo -> its place
    for p in loose:
        g = facts[p].get('gps')
        if not g:
            continue
        close = min(((places.km(g, (la, lo)), n) for n, la, lo in known), default=None)
        if close and close[0] <= NEAR_KM:
            at[p] = close[1]
            continue
        spot = min(spots, key=lambda s: places.km(g, s[0]), default=None)
        if spot is None or places.km(g, spot[0]) > PLACE_KM:
            spots.append([tuple(g), [p]])
            continue
        n = len(spot[1])
        spot[0] = tuple((spot[0][i] * n + g[i]) / (n + 1) for i in (0, 1))
        spot[1].append(p)
    new = collections.defaultdict(list)
    for middle, photos in spots:
        town = places.nearest(*middle)
        new[(places.folder_word(town['name']) if town else '') or 'At_Sea'].extend(photos)
    for name, photos in new.items():
        at.update({p: name if len(photos) >= PLACE_MIN else None for p in photos})
    timed = sorted((s, place) for p, place in [*at.items(), *((p, n) for p, n in inside.items() if facts[p].get('gps'))]
                   if (s := _seconds(facts[p]['t'] or '')) is not None)
    for p in loose:                                    # no position: with whatever was taken closest in time
        s = _seconds(facts[p]['t'] or '') if p not in at else None
        if s is not None and timed:
            when, place = min(timed, key=lambda x: abs(x[0] - s))
            at[p] = place if abs(when - s) <= SAME_OUTING else None
    found = collections.defaultdict(list)
    for p in loose:
        if at.get(p):
            found[at[p]].append(p)
    have = set(inside.values())
    if len(have | set(found)) < 2 or not (set(found) - have or sum(map(len, found.values())) >= LATE_MIN):
        return None
    total = sum(map(len, found.values()))
    return {'id': f'places:{rel}', 'kind': 'places', 'paths': [rel], 'photos': total, 'target': rel,
            'why': 'photos from ' + ', '.join(n.replace('_', ' ') for n in found),
            'places': [{'name': n, 'photos': len(ps), 'new': n not in have} for n, ps in found.items()],
            'of': {cfg.rel(p): n for n, ps in found.items() for p in ps}}


def suggestions(cfg, fresh=False):
    """The renames, splits and merges to offer, newest first. Kept two minutes: reading the dates of
    every event photo is quick from the fact cache, but not free."""
    with _lock:
        hit = _cache.get(cfg.root)
        if hit and not fresh and time.time() - hit[0] < _TTL:
            return hit[1]
        events = _events(cfg)
        out = []
        for rel, name, media, days, facts in events:
            if not days:
                continue
            split = _split(cfg, rel, media, days, facts)
            if split:
                out.append(split)
            first, last = min(days), max(days)
            plain = MONTH_ONLY.match(name)
            dated = DAY.match(name)
            if plain and first == last:
                out.append(_rename(cfg, rel, plain.group(3), first,
                                   f'all {len(media)} photos are from {first:%b} {first.day}', 'day', len(media)))
            elif dated:
                said = datetime.date(int(dated.group(1)), int(dated.group(2)), int(dated.group(3)))
                if said not in days:
                    span = f'{first:%b} {first.day}' + (f' to {last:%b} {last.day}' if last != first else '')
                    out.append(_rename(cfg, rel, dated.group(4), first,
                                       f'the name says {said:%b} {said.day}, the photos are from {span}', 'date', len(media)))
        spans = sorted(((min(d), max(d), rel, name, len(m)) for rel, name, m, d, _ in events if d), key=lambda x: x[0])
        for i, (a0, a1, ar, an, ac) in enumerate(spans):
            for b0, b1, br, bn, bc in spans[i + 1:]:
                if b0 > a1 + datetime.timedelta(TOUCH):
                    break
                outer = (a0, a1) if a0 <= b0 and b1 <= a1 else (b0, b1) if b0 <= a0 and a1 <= b1 else None
                if outer and (a0, a1) != (b0, b1) and (outer[1] - outer[0]).days + 1 >= TRIP:
                    continue                              # a day inside a trip stays its own event
                (keep, kn, kc), (go, gn, gc) = sorted([(ar, an, ac), (br, bn, bc)], key=lambda x: (-x[2], x[0]))
                lo, hi = min(a0, b0), max(a1, b1)
                out.append({'id': f'merge:{go}>{keep}', 'kind': 'merge', 'paths': [go], 'photos': gc, 'target': keep,
                            'to': {'folder': keep},
                            'why': f'{gn} and {kn} are both from {lo:%b} {lo.day}' + (f' to {hi:%b} {hi.day}' if hi != lo else '')})
        gone = dismissed(cfg)
        out = [s for s in out if s['id'] not in gone]
        out.sort(key=lambda s: s['target'].split('/')[1:3], reverse=True)
        _cache[cfg.root] = (time.time(), out)
        return out


def files_of(cfg, sid, names=None):
    """(the files a suggestion moves, where they go): every photo and video in its folder, or for a
    split those that have a place. `names` are your names for its places, by the name offered; an
    empty one leaves those photos where they are. The clips and sidecars come along with them in
    the move itself."""
    s = next((s for s in suggestions(cfg) if s['id'] == sid), None)
    if not s:
        raise ValueError('that suggestion is gone: the events changed since the page was drawn')
    if s['kind'] == 'places':
        names = {p['name']: core.place_name(n) if (n := str((names or {}).get(p['name'], p['name'])).strip()) else '' for p in s['places']}
        of = {rel: names[n] for rel, n in s['of'].items() if names[n] and os.path.isfile(cfg.abs(rel))}
        if not of:
            raise ValueError('name at least one place')
        _cache.clear()
        return list(of), {'places': {'in': s['target'], 'of': of}}
    rels = [cfg.rel(p) for rel in s['paths'] for p in core.files_under(cfg.abs(rel)) if core.is_media(p)]
    if not rels:
        raise ValueError('that folder has no photos left')
    _cache.clear()
    return rels, s['to']
