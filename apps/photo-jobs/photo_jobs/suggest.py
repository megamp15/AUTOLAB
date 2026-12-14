"""What a photo is, and which photos belong together, worked out from what the files say.

Two questions, both answered from facts ExifTool already read (date, GPS, camera, size):

  kind_of      a screenshot or a saved image is not a photo you took. The library Immich shows is
               for trips, people and events, so those go to _other/ beside it.
  suggestions  trips, nights out and busy days. A trip is a run of days with photos taken far from
               the places you are usually at; a night out is an evening at home that runs late, counted
               to five the next morning, with the evenings beside it; a busy day is a day at home with
               many photos. Each is offered as one event folder: YYYY_MM_Place, named after where most
               of its photos were taken (YYYY_MM_DD_Place when it is one day), or YYYY_MM_DD_Night_Out for the
               evening it began.

Nothing here touches the disk or moves a file: the sorter turns the answers into moves that are
reviewed and ticked like any other.
"""
import collections
import datetime
import re

from . import places

OTHER, SHOTS, SAVED = '_other', 'screenshots', 'saved'
SHOT_NAME = re.compile(r'screen[ _-]?shot|screen[ _-]?recording|rpreplay|simulator screen|^cleanshot', re.I)
# Screens in pixels (short side, long side): phones and tablets. A PNG of exactly this size with no
# camera is a capture of the screen.
SCREENS = {(640, 1136), (750, 1334), (828, 1792), (1080, 1920), (1125, 2436), (1242, 2208), (1242, 2688), (1170, 2532),
           (1179, 2556), (1284, 2778), (1290, 2796), (1206, 2622), (1320, 2868), (1080, 2340), (1080, 2400), (1440, 3040),
           (1440, 2960), (1440, 3200), (1536, 2048), (1620, 2160), (1668, 2224), (1668, 2388), (2048, 2732), (1640, 2360)}
GRAPHICS = ('.png', '.gif', '.webp', '.bmp')
CAMERA_STILLS = ('.jpg', '.jpeg', '.heic', '.heif')

USUAL_DAYS = 10      # a place seen on this many days of a year is one you are usually at
USUAL_CELL = 0.25    # degrees: how coarsely "a place" is drawn for that
AWAY_KM = 80         # further than this from every usual place is away
TRIP_GAP = 2         # days without an away photo that end a trip
TRIP_MIN = 25        # photos, to be worth an event
DAY_MIN = 40         # photos on a day at home, to be worth a look
NIGHT_FROM, NIGHT_END = 18, 5    # an evening out: from six until five the next morning, one night
NIGHT_LATE = 22      # and it has a photo this late, or it is only dinner
NIGHT_MIN = 6        # photos in one evening, to be worth an event
NIGHT_JOIN = 4       # an evening beside a night out with this many joins it: a weekend
OCCASIONS = {(10, 31): 'Halloween', (12, 31): 'New_Years_Eve', (7, 4): 'July_4th'}


def kind_of(name, f):
    """'screenshot' (a capture of a screen, or a graphic: a sticker, a meme, an export), 'saved'
    (a picture with no camera and no place: received or downloaded) or 'photo'."""
    ext = name[name.rfind('.'):].lower() if '.' in name else ''
    cam, gps = bool(f.get('cam')), f.get('gps')
    dims = (min(f.get('w') or 0, f.get('h') or 0), max(f.get('w') or 0, f.get('h') or 0))
    if SHOT_NAME.search(name) or str(f.get('note') or '').strip().lower() == 'screenshot':
        return 'screenshot'
    if ext in GRAPHICS and not cam:
        return 'screenshot'
    if ext in CAMERA_STILLS and not cam and not gps:
        # 1536x2048 is an iPad's screen and also a photo's 4:3 shape: a JPEG that size is a picture
        # sent to you (its camera data stripped), not a screen. An iPad screenshot is a PNG.
        return 'screenshot' if dims in SCREENS and dims[0] * 4 != dims[1] * 3 else 'saved'
    return 'photo'


def other_folder(kind, t):
    """_other/screenshots/2024 for a screenshot taken in 2024; .../undated when it does not say."""
    return f'{OTHER}/{SHOTS if kind == "screenshot" else SAVED}/{t[:4] if t else "undated"}'


def _day(t):
    return datetime.date(int(t[:4]), int(t[5:7]), int(t[8:10]))


def night_of(t):
    """The evening a photo belongs to, as the day it began: 01:30 on Sunday is Saturday's night.
    None for a photo taken in the daytime, or with no clock time."""
    if len(t) < 13:
        return None
    hour = int(t[11:13])
    if hour >= NIGHT_FROM:
        return _day(t)
    return _day(t) - datetime.timedelta(1) if hour < NIGHT_END else None


def night_key(t):
    """What the second answer of suggestions() calls the evening this photo was taken in, or None."""
    night = night_of(t or '')
    return f'night:{night}' if night else None


def _night_name(nights):
    """YYYY_MM_DD_Words for one night or a run of them, named for the occasion when a night is one."""
    word = next((OCCASIONS[(d.month, d.day)] for d in nights if (d.month, d.day) in OCCASIONS), None)
    if len(nights) > 1:
        word = f'{word}_Weekend' if word else 'Nights_Out'
    return f'{nights[0]:%Y_%m_%d}_{word or "Night_Out"}'


def _cell(gps):
    return (round(gps[0] / USUAL_CELL) * USUAL_CELL, round(gps[1] / USUAL_CELL) * USUAL_CELL)


def _usual(items):
    """{year: the places seen on USUAL_DAYS or more days of it}"""
    days = collections.defaultdict(set)
    for x in items:
        if x.get('gps'):
            d = _day(x['t'])
            days[(d.year, _cell(x['gps']))].add(d)
    usual = collections.defaultdict(list)
    for (year, cell), seen in days.items():
        if len(seen) >= USUAL_DAYS:
            usual[year].append(cell)
    return usual


def _name(points, home_cc, month):
    """YYYY_MM_Place and a line saying where, from the positions of a group's photos: the country
    when it is abroad, else the town most of them were taken in."""
    spots = [p for p in (places.nearest(*g) for g in points) if p]
    if not spots:
        return '', ''
    towns = collections.Counter((s['name'], s['admin'], s['cc']) for s in spots).most_common(3)
    lands = collections.Counter(s['country'] for s in spots if s['cc'] != home_cc)
    where = ', '.join(dict.fromkeys(t[0] for t, _ in towns))
    if lands and sum(lands.values()) * 2 >= len(spots):
        top = [c for c, n in lands.most_common(2) if n * 4 >= len(spots)]
        word, where = '_'.join(places.folder_word(c) for c in top), where + ' · ' + ', '.join(top)
    else:
        word, where = places.folder_word(towns[0][0][0]), where + ' · ' + towns[0][0][1]
    return f'{month[:4]}_{month[5:7]}_{word}', where


def suggestions(items, events=(), names=None):
    """The trips and busy days among `items` (each {'t': 'YYYY-MM-DD HH:MM:SS', 'gps': (lat, lon) or
    None}, photos only). `events` are the event folders that already exist, as (folder relative
    to the media folder, the days its photos were taken): a suggestion that overlaps one named for
    the same month goes into it instead of beside it. `names` are the names given to earlier
    suggestions, by the day they started.

    Returns (list of suggestions, {day: suggestion id}); a night out is in the second under
    night_key() of its photos, since it takes the evening and not the whole day. A suggestion is
    {'id', 'kind': 'trip', 'night' or 'day', 'start', 'end' (days, as text), 'name', 'where', 'folder' (an existing event's folder, or
    None for a new one in the month it started), 'month': 'YYYY-MM', 'photos'}."""
    items = [x for x in items if x.get('t')]
    by_day = collections.Counter(_day(x['t']) for x in items)
    usual = _usual(items)
    home = collections.Counter(p['cc'] for cells in usual.values() for c in cells if (p := places.nearest(*c)))
    home_cc = home.most_common(1)[0][0] if home else ''
    away = collections.defaultdict(list)                 # day -> positions of photos taken away
    near = collections.defaultdict(list)                 # day -> every position, for naming a day at home
    for x in items:
        if not x.get('gps'):
            continue
        d = _day(x['t'])
        near[d].append(x['gps'])
        homes = usual.get(d.year) or usual.get(d.year - 1) or usual.get(d.year + 1) or []
        if homes and all(places.km(x['gps'], h) > AWAY_KM for h in homes):
            away[d].append(x['gps'])
    runs, run = [], []
    for d in sorted(away):
        if run and (d - run[-1]).days > TRIP_GAP:
            runs.append(run)
            run = []
        run.append(d)
    if run:
        runs.append(run)

    def existing(first, last):
        best = None
        for folder, days in events:
            named = re.match(r'^((?:19|20)\d\d)[_-](0[1-9]|1[0-2])[_-]', folder.rsplit('/', 1)[-1])
            if not named:
                continue
            at = datetime.date(int(named.group(1)), int(named.group(2)), 15)
            if not (first - datetime.timedelta(31) <= at <= last + datetime.timedelta(31)):
                continue                                  # a folder named for another time: its dates are wrong, not ours
            n = sum(1 for d in days if first <= d <= last)
            if n and (best is None or n > best[0]):
                best = (n, folder)
        return best[1] if best else None

    out, of_day = [], {}

    def add(kind, first, last, points, nights=None):
        if nights:
            photos = sum(evening[d] for d in nights)
        else:
            photos = sum(n for d, n in by_day.items() if first <= d <= last)
            if photos < (TRIP_MIN if kind == 'trip' else DAY_MIN):
                return
        month = f'{first.year}-{first.month:02d}'
        name, where = _name(points, home_cc, month)
        if nights:
            name, where = _night_name(nights), where or f'{first:%a %b} {first.day}'
        elif name and first == last:                    # one day: the folder says which, as a night out does
            name = f'{first:%Y_%m_%d}{name[7:]}'
        folder = existing(first, last + datetime.timedelta(1 if nights else 0))
        mine = next((n for day, n in sorted((names or {}).items()) if str(first) <= day <= str(last)), None)
        if folder:
            name = folder.rsplit('/', 1)[-1]
        elif mine:                                     # the name you gave it last time
            name = mine
        if not name:
            return
        s = {'id': f'{kind[0]}{len(out) + 1}', 'kind': kind, 'start': str(first), 'end': str(last), 'name': name,
             'where': where, 'folder': folder, 'month': month, 'photos': photos}
        out.append(s)
        for d in nights or ():
            of_day[f'night:{d}'] = s['id']
        d = first
        while d <= last and not nights:
            of_day[d] = s['id']
            d += datetime.timedelta(1)

    for run in runs:
        add('trip', run[0], run[-1], [g for d in run for g in away[d]])
    evening, late, spots = collections.Counter(), set(), collections.defaultdict(list)
    for x in items:                                      # the evenings at home, each counted to five the next morning
        night = night_of(x['t'])
        if night is None or _day(x['t']) in of_day:
            continue
        evening[night] += 1
        if not NIGHT_END <= int(x['t'][11:13]) < NIGHT_LATE:
            late.add(night)
        if x.get('gps'):
            spots[night].append(x['gps'])
    out_on = {d for d, n in evening.items() if n >= NIGHT_MIN and d in late}
    for d in sorted(out_on):                             # the evenings beside a night out are the same weekend
        for step in (-1, 1):
            side = d + datetime.timedelta(step)
            while side not in out_on and evening[side] >= NIGHT_JOIN:
                out_on.add(side)
                side += datetime.timedelta(step)
    group = []
    for d in sorted(out_on) + [None]:
        if group and (d is None or (d - group[-1]).days > 1):
            add('night', group[0], group[-1], [g for x in group for g in spots[x]], group)
            group = []
        if d is not None:
            group.append(d)
    for x in items:                                      # a night out's photos are not a busy day's too
        if f'night:{night_of(x["t"])}' in of_day and _day(x['t']) not in of_day:
            by_day[_day(x['t'])] -= 1
    busy = sorted(d for d, n in by_day.items() if n >= DAY_MIN and d not in of_day and near.get(d))
    group = []
    for d in busy + [None]:
        if group and (d is None or (d - group[-1]).days > 1):
            add('day', group[0], group[-1], [g for x in group for g in near[x]])
            group = []
        if d is not None:
            group.append(d)
    return out, {str(d): k for d, k in of_day.items()}
