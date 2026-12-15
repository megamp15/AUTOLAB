"""The HTTP side: a small JSON API and the page. Standard library only.

Who may use it is decided in front of it (Traefik and Pocket ID). As a second lock, when
PHOTO_JOBS_TOKEN is set every API call must carry it in X-Autolab-Photos-Token, so reaching the
container's port directly gets nothing.
"""
import collections
import hmac
import json
import mimetypes
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import albums, browse, core, events, media_browser, metadata, nodate, previews, tidy
from .immich import Immich, ImmichError
from .jobs import Busy, Jobs, Missing

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'web')
MAX_BODY = 1 << 20


def inbox_counts(cfg):
    def count(*parts):
        base = os.path.join(cfg.root, *parts)
        return sum(1 for p in core.files_under(base) if core.is_media(p)) if os.path.isdir(base) else 0
    return {'loose': sum(1 for p in core.loose_files(cfg) if core.is_media(p)), 'events': count(*core.EVENTS), 'no_date': count(core.NODATE),
            'duplicates': count(core.DUPS), 'trash': count(core.TRASH)}


def group_key(move):
    return move.get('group') or f'm{move["id"]}'


def is_video_move(move):
    """A video filed on its own. A Live Photo's clip is half of a photo, so it is not one."""
    return previews.is_video(move['src']) and not (move.get('group') or '').startswith('pair:')


def is_extra(move):
    """A file that belongs to a photo and is not one itself: its sidecar, or the clip of a Live Photo.
    It is ticked, moved and counted with its photo."""
    group = move.get('group') or ''
    return move['kind'] == 'sidecar' or (group.startswith('pair:') and group[5:] != move['src'])


_MONTH_IN_PATH = re.compile(r'(?:^|/)((?:19|20)\d\d)/(0[1-9]|1[0-2])/')


def move_date(m):
    """When a move's photo was taken, as far as the plan knows: 'YYYY-MM-DD HH:MM:SS' as the scan
    read it, else 'YYYY-MM' from the library folder it goes to or its kept copy is in, else ''."""
    if m.get('t'):
        return m['t']
    hit = _MONTH_IN_PATH.search(m['dst']) or _MONTH_IN_PATH.search(m.get('why', ''))
    return f'{hit.group(1)}-{hit.group(2)}' if hit else ''


def _dated(m, since, until, undated):
    """Whether a move passes the date filter. `since` and `until` are a year, a month or a day
    ('2023', '2023-07', '2023-07-04'), both inclusive, compared as far as both sides are known."""
    d = move_date(m)[:10]
    if undated:
        return not d
    if not (since or until):
        return True
    return bool(d) and (not since or d[:len(since)] >= since[:len(d)]) and (not until or d[:len(until)] <= until[:len(d)])


def in_order(rows, order):
    """Moves by when they were taken, 'new' or 'old' first, a Live Photo's halves kept together and
    what has no date last; anything else leaves the scan's order."""
    if order not in ('new', 'old'):
        return rows
    first = {}
    for m in rows:
        k, d = group_key(m), move_date(m)
        if d and (k not in first or d < first[k]):
            first[k] = d
    dated = sorted((m for m in rows if group_key(m) in first), key=lambda m: (first[group_key(m)], group_key(m)), reverse=order == 'new')
    return dated + [m for m in rows if group_key(m) not in first]


def matching_filter(plan, cfg, f, dup=None):
    """`matching` for a filter as the page sends it."""
    group = f.get('date_group')
    if group is not None and (not isinstance(group, list) or len(group) != 2 or group[0] not in (4, 7, 10)
                              or not isinstance(group[1], str)):
        raise ValueError('invalid date group')
    return matching(plan, cfg, f.get('kind', ''), bool(f.get('pair')), f.get('q', ''), dup, bool(f.get('video')), f.get('types') or (),
                    f.get('moment', ''), bool(f.get('ticked')), str(f.get('since') or ''), str(f.get('until') or ''), bool(f.get('undated')), sidecars=group is None, date_group=group)


def matching(plan, cfg, kind='', pair=False, text='', dup=None, video=False, types=(), moment='', ticked=False, since='', until='', undated=False, sidecars=True, date_group=None):
    """The plan's moves that pass a filter: a kind, Live Photos only, videos only, some file types,
    one moment, only what is ticked, a span of dates or no date at all, and/or text in a path or reason.
    Without `sidecars`, what only belongs to a photo is left out (its metadata file, a Live Photo's clip), unless
    sidecars are the kind asked for: it is ticked and moved with its photo, so the page lists and counts photos."""
    pending = set(plan.get('pending', ()))       # queued to apply: gone from the list already
    moves = (dup or (lambda p: core.duplicate_moves(cfg, p)))(plan)[0] if plan['kind'] == 'duplicates' else [m for m in plan['moves'] if m['id'] not in pending]
    text, types = text.lower(), {t.lower() for t in types if t}
    off_groups, off_kinds = set(plan.get('excluded', [])), set(plan.get('excluded_kinds', []))
    return [m for m in moves if (not kind or m['kind'] == kind)
            and (m['kind'] != 'stay' or moment)            # a photo that stays is only listed with its moment
            and (not types or core.file_type(m['src']) in types)
            and (not pair or (m.get('group') or '').startswith('pair:'))
            and (not video or is_video_move(m))
            and (not moment or m.get('moment') == moment)
            and (not ticked or (group_key(m) not in off_groups and m['kind'] not in off_kinds))
            and _dated(m, since, until, undated)
            and (date_group is None or move_date(m)[:date_group[0]] == date_group[1])
            and (sidecars or (kind == 'sidecar' and m['kind'] == kind) or not is_extra(m))
            and (not text or text in m['src'].lower() or text in m['dst'].lower() or text in m['why'].lower())]


def matching_groups(plan, text='', scope='', cfg=None):
    """The duplicate groups with a file whose path contains the text (all of them for no text), and,
    for a scope, only those whose copies are where it says: 'library' (at least one copy in the
    library), 'outside' (none in it, and not the family's), 'multi' (more than one in it) or
    'family' (in the family folder)."""
    text, lib = text.lower(), (cfg.library if cfg else 'library') + '/'
    def where(g):
        return _scopes(g, lib)[scope] if scope else True
    return [g for g in plan['groups'] if where(g) and (not text or any(text in f.lower() for f in g['files']))]


def scope_counts(plan, cfg):
    """How many groups each scope holds, for the filter chips."""
    c = {'all': len(plan['groups']), 'library': 0, 'outside': 0, 'multi': 0, 'family': 0}
    for g in plan['groups']:
        for k, v in _scopes(g, cfg.library + '/').items():
            c[k] += v
    return c


def _scopes(g, lib):
    n, family = sum(1 for f in g['files'] if f.startswith(lib)), bool(core.side(g['files'][0]))   # a group is one side only
    return {'library': n >= 1, 'outside': n == 0 and not family, 'multi': n >= 2, 'family': family}


def item_on(plan, item, off=None):
    """Is this trash item ticked? Pass `off` (the plan's excluded set) when asking about many items:
    building it per item makes a ten-thousand-item plan quadratic."""
    off = set(plan.get('excluded', [])) if off is None else off
    return f'immich:{item["id"]}' not in off


def matching_items(plan, status='', live=False, text=''):
    text = text.lower()
    return [i for i in plan['items'] if (not status or i['status'] == status) and (not live or i['clip'])
            and (not text or text in (i['name'] or '').lower() or text in (i['immich_path'] or '').lower())]


class App:
    def __init__(self, cfg, token='', immich=None):
        self.cfg, self.token, self.immich = cfg, token, immich
        self.directories = media_browser.DirectoryCache()
        self.jobs = Jobs(cfg, immich)
        self.started = time.time()
        self.dup_view = self.dup_mates = None

    def duplicate_view(self, plan):
        """What a duplicates plan would do, for showing. Working it out looks at the disk for every
        file in the plan, so the answer is kept for a minute for the same choices; an apply never
        uses it, it works from the folder as it is at that moment."""
        sig = (plan['id'], plan.get('rev', 0), plan.get('mode'), tuple(plan.get('excluded', [])), tuple(plan.get('excluded_kinds', [])),
               hash(tuple(g['keep'] for g in plan['groups'])))
        hit = self.dup_view
        if hit and hit[0] == sig and time.time() - hit[1] < 60:
            return hit[2]
        mates = self.dup_mates
        if not (mates and mates[0] == (plan['id'], plan.get('rev', 0)) and time.time() - mates[1] < 120):
            mates = self.dup_mates = ((plan['id'], plan.get('rev', 0)), time.time(), core.live_mates(self.cfg, plan))   # the part that reads the disk
        result = core.duplicate_moves(self.cfg, plan, mates[2])
        self.dup_view = (sig, time.time(), result)
        return result

    def media(self, rel):
        """A photo or video inside the media folder, or an error: the page may ask about nothing else."""
        if not core.is_media(rel):
            raise ValueError(f'not a photo or video: {rel}')
        self.cfg.abs(rel)

    # Each route returns (status, document).
    def route(self, method, path, query, body):
        if method == 'PATCH':          # a change to a plan waits for an apply that is just finishing with it
            with self.jobs.edit:
                return self._route(method, path, query, body)
        return self._route(method, path, query, body)

    def _route(self, method, path, query, body):
        j, cfg = self.jobs, self.cfg
        if method == 'GET' and path == '/api/status':
            return 200, {'root': cfg.root, 'library': cfg.library, 'inbox': inbox_counts(cfg), 'job': j.status(),
                         'immich': bool(self.immich and self.immich.configured)}
        if method == 'GET' and path == '/api/immich':
            if not (self.immich and self.immich.configured):
                return 200, {'configured': False}
            try:
                return 200, {'configured': True, 'connected': True, **self.immich.check()}
            except ImmichError as e:
                return 200, {'configured': True, 'connected': False, 'error': str(e)}
        if method == 'GET' and path == '/api/albums':
            if not (self.immich and self.immich.configured):
                return 200, {'configured': False, 'events': []}
            return 200, {'configured': True, 'events': albums.review(cfg, self.immich)}
        if method == 'POST' and path == '/api/albums/scan':
            if not (self.immich and self.immich.configured):
                return 400, {'error': 'Immich is not connected'}
            return 202, {'scan': albums.scan_external_library(cfg, self.immich)}
        if method == 'POST' and path == '/api/albums':
            if not (self.immich and self.immich.configured):
                return 400, {'error': 'Immich is not connected'}
            selected = body.get('events', [])
            if not isinstance(selected, list) or not selected or len(selected) > 100:
                return 400, {'error': 'select between 1 and 100 event folders'}
            return 200, albums.create(cfg, self.immich, selected)
        one = lambda k: query.get(k, [''])[0]
        if method == 'GET' and path == '/api/info':
            self.media(one('path'))
            return 200, previews.facts(cfg, one('path'))
        if method == 'GET' and path == '/api/same':
            self.media(one('a')), self.media(one('b'))
            return 200, {'same': previews.same_bytes(cfg, one('a'), one('b'))}
        if method == 'GET' and path == '/api/event':
            return 200, events.inspect(cfg, one('path'), one('month'), max(0, int(one('offset') or 0)), min(int(one('limit') or 100), 200))
        if method == 'GET' and path == '/api/folders':
            return 200, {'folders': core.subfolders(cfg, one('path'))}
        if method == 'GET' and path == '/api/browse':
            return 200, self.directories.read(cfg, one('path'), max(0, int(one('offset') or 0)),
                                              max(1, min(200, int(one('limit') or 120))), one('q'), one('type'),
                                              fresh=one('refresh') == '1')
        if method == 'GET' and path == '/api/find':
            found = metadata.find(cfg, one('q'), one('folder'), one('kind'), max(0, int(one('offset') or 0)), min(int(one('limit') or 60), metadata.MAX_FILES))
            return 200, {**found, 'folders': metadata.top_folders(cfg)}
        if method == 'POST' and path == '/api/meta/read':
            paths = body.get('paths', [])
            if not isinstance(paths, list) or len(paths) > 200:
                raise ValueError('paths must be a list of up to 200 files')
            for rel in paths:
                self.media(rel)
            return 200, {'files': [{k: v for k, v in r.items() if k != 'raw'} for r in metadata.read(cfg, paths)]}
        if method == 'POST' and path == '/api/meta/edit':
            return 202, {'job': j.start_meta_edit(body.get('paths', []), body)}
        if method == 'GET' and path == '/api/nodate':
            found = nodate.files(cfg)
            return 200, {'total': len(found), 'files': found}
        if method == 'POST' and path == '/api/nodate/date':
            paths = body.get('paths', [])
            if not isinstance(paths, list) or len(paths) > 2000:
                raise ValueError('paths must be a list of up to 2000 files')
            return 202, {'job': j.start_set_dates(paths, str(body.get('date', '')), str(body.get('time', '')), by_name=bool(body.get('by_name')))}
        if method == 'POST' and path == '/api/nodate/trash':
            paths = body.get('paths', [])
            if not isinstance(paths, list) or len(paths) > 5000:
                raise ValueError('paths must be a list of up to 5000 files')
            return 202, {'job': j.start_trash_nodate(paths)}
        if method == 'GET' and path == '/api/filed':
            return 200, browse.folders(cfg)
        if method == 'GET' and path == '/api/filed/files':
            return 200, browse.files(cfg, one('path'), one('group'), max(0, int(one('offset') or 0)),
                                     max(1, min(int(one('limit') or 200), 2000)), one('q'), one('type'))
        if method == 'GET' and path == '/api/events/tidy':
            return 200, {'suggestions': [{k: v for k, v in s.items() if k != 'of'} for s in tidy.suggestions(cfg, fresh=one('fresh') == '1')]}
        if method == 'POST' and path == '/api/events/tidy':
            sid = str(body.get('id') or '')
            if body.get('action') == 'dismiss':
                tidy.dismiss(cfg, sid)
                return 200, {'dismissed': sid}
            names = body.get('names') or {}
            if not isinstance(names, dict):
                raise ValueError('names must say what to call each place')
            rels, to = tidy.files_of(cfg, sid, names)
            return 202, {'job': j.start_refile(rels, to)}
        if method == 'POST' and path == '/api/filed/move':
            paths, to = body.get('paths', []), body.get('to')
            if not isinstance(paths, list) or len(paths) > 5000 or not isinstance(to, dict):
                raise ValueError('paths must be a list of up to 5000 files, and to says where they go')
            return 202, {'job': j.start_refile(paths, to)}
        if method == 'GET' and path == '/api/job':
            return 200, {'job': j.status()}
        if method == 'GET' and path == '/api/activity':
            return 200, {'activity': j.activity()}
        if method == 'POST' and path == '/api/job/cancel':
            return 200, {'job': j.cancel()}
        if method == 'GET' and path == '/api/plans':
            return 200, {'plans': j.plans()}
        if method == 'POST' and path == '/api/plans':
            return 202, {'job': j.start_plan(body.get('kind', ''), full=bool(body.get('full')), library=bool(body.get('library')))}
        m = re.fullmatch(r'/api/plans/([\w-]+)', path)
        if m and method == 'GET':
            plan = j.plan(m.group(1))
            out = j.summary(plan)
            if plan['kind'] == 'immich':
                off = set(plan.get('excluded', []))
                ticked = [i for i in plan['items'] if i['status'] == 'file' and item_on(plan, i, off)]
                out['selected_items'] = len(ticked)
                out['selected'] = len(ticked) + sum(1 for i in ticked if i['clip'])   # what the scan found; an apply looks at the disk
            if plan['kind'] == 'duplicates':
                moves, protected = self.duplicate_view(plan)
                out['preview'] = {'moves': len(moves), 'protected': protected[:50], 'protected_count': len(protected)}
                out['scopes'] = scope_counts(plan, cfg)
            elif plan['kind'] == 'sort':
                out['notes'] = plan['notes']
                out['left'] = plan['left'][:200]
                out['videos'] = sum(1 for x in plan['moves'] if is_video_move(x))
                out['suggested'] = len({x['moment'] for x in plan['moves'] if x.get('moment') in (plan.get('suggestions') or {})})
                out['types'] = dict(collections.Counter(t for x in plan['moves'] if x['kind'] != 'event' and not is_extra(x) and (t := core.file_type(x['src']))))
                pending = set(plan.get('pending', ()))
                photos = [x for x in plan['moves'] if x['kind'] != 'stay' and x['id'] not in pending and not is_extra(x)]
                out['photos'] = len(photos)                # what the page counts: a Live Photo once, a sidecar never
                out['photo_kinds'] = dict(collections.Counter(x['kind'] for x in photos))
                out['selected_photos'] = sum(1 for x in core.selected_moves(plan, cfg) if not is_extra(x))
            else:
                out['notes'] = plan['notes']
            if plan['kind'] != 'immich':
                out['selected'] = len(core.selected_moves(plan, cfg, moves if plan['kind'] == 'duplicates' else None))
            return 200, out
        m = re.fullmatch(r'/api/plans/([\w-]+)/moves', path)
        if m and method == 'GET':
            plan = j.plan(m.group(1))
            one = lambda k: query.get(k, [''])[0]
            rows = in_order(matching(plan, cfg, one('kind'), one('pair') == '1', one('q'), self.duplicate_view, one('video') == '1', one('types').split(','), one('moment'), one('ticked') == '1',
                                     one('since'), one('until'), one('undated') == '1', sidecars=False), one('order'))
            off, lim = int(one('offset') or 0), min(int(one('limit') or 100), 500)
            excluded, kinds = set(plan.get('excluded', [])), set(plan.get('excluded_kinds', []))
            on = lambda x: group_key(x) not in excluded and x['kind'] not in kinds
            date_groups = {}
            length = {'year': 4, 'month': 7, 'day': 10}.get(one('group_by'))
            if length:
                for row in rows:
                    count = date_groups.setdefault(move_date(row)[:length], [0, 0])
                    count[0] += 1
                    count[1] += on(row)
            return 200, {'total': len(rows), 'selected': sum(1 for x in rows if on(x)), 'offset': off, 'date_groups': date_groups,
                         'moves': [{**x, 'selected': on(x), 'date': move_date(x)} for x in rows[off:off + lim]]}
        m = re.fullmatch(r'/api/plans/([\w-]+)/dates', path)
        if m and method == 'GET':      # how many moves each day holds, under the other filters, for the year, month and day chips
            plan = j.plan(m.group(1))
            one = lambda k: query.get(k, [''])[0]
            days = collections.Counter(move_date(x)[:10] for x in matching(plan, cfg, one('kind'), one('pair') == '1', one('q'), self.duplicate_view, one('video') == '1', one('types').split(','), one('moment'), one('ticked') == '1', sidecars=False))
            return 200, {'undated': days.pop('', 0), 'days': dict(sorted(days.items()))}
        m = re.fullmatch(r'/api/plans/([\w-]+)/moments', path)
        if m and method == 'GET':
            plan = j.plan(m.group(1))
            if plan['kind'] != 'sort':
                return 404, {'error': 'only Inbox plans have moments'}
            cards = core.moment_cards(plan, cfg.library)
            if query.get('suggested', [''])[0]:   # only the trips and busy days
                cards = [c for c in cards if c['suggest']]
            if query.get('id'):            # one card, to redraw it after a choice
                cards = [c for c in cards if c['id'] == query['id'][0]]
            off, lim = max(0, int(query.get('offset', ['0'])[0] or 0)), min(int(query.get('limit', ['30'])[0] or 30), 100)
            return 200, {'total': len(cards), 'offset': off, 'moments': cards[off:off + lim]}
        m = re.fullmatch(r'/api/plans/([\w-]+)/items', path)
        if m and method == 'GET':
            plan = j.plan(m.group(1))
            if plan['kind'] != 'immich':
                return 404, {'error': 'only Immich plans have items'}
            one = lambda k: query.get(k, [''])[0]
            rows = matching_items(plan, one('status'), one('live') == '1', one('q'))
            off, lim = int(one('offset') or 0), min(int(one('limit') or 100), 500)
            offs = set(plan.get('excluded', []))
            return 200, {'total': len(rows), 'offset': off,
                         'selected': sum(1 for i in rows if i['status'] == 'file' and item_on(plan, i, offs)),
                         'selectable': sum(1 for i in rows if i['status'] == 'file'),
                         'items': [{**i, 'selected': item_on(plan, i, offs)} for i in rows[off:off + lim]]}
        m = re.fullmatch(r'/api/plans/([\w-]+)/groups', path)
        if m and method == 'GET':
            plan = j.plan(m.group(1))
            if plan['kind'] != 'duplicates':
                return 404, {'error': 'only duplicate plans have groups'}
            rows = matching_groups(plan, query.get('q', [''])[0], query.get('scope', [''])[0], cfg)
            off, lim = int(query.get('offset', ['0'])[0]), min(int(query.get('limit', ['50'])[0]), 200)
            excluded = set(plan.get('excluded', []))
            return 200, {'total': len(rows), 'offset': off,
                         'selected': sum(1 for g in rows if g['id'] not in excluded),
                         'groups': [{**g, 'selected': g['id'] not in excluded} for g in rows[off:off + lim]]}
        m = re.fullmatch(r'/api/plans/([\w-]+)', path)
        if m and method == 'PATCH':
            plan = j.plan(m.group(1))
            if plan.get('applied'):
                return 409, {'error': 'already applied'}
            if j.job and j.job['state'] == 'running' and j.job.get('plan') == plan['id'] and j.job['kind'].startswith('plan-'):
                return 409, {'error': 'this scan is still running; choices open when it finishes'}
            excluded = set(plan.get('excluded', []))
            kinds = set(plan.get('excluded_kinds', []))
            for key in body.get('groups', []):
                (excluded.discard if body.get('selected') else excluded.add)(key)
            if body.get('moments') and plan['kind'] == 'sort':    # whole moments, a shift-click range of them
                want = set(body['moments'])
                for key in {group_key(x) for x in plan['moves'] if x.get('moment') in want}:
                    (excluded.discard if body.get('selected') else excluded.add)(key)
            if 'event' in body:    # a trip or a busy day: make it an event with this name, or file it loose again
                if plan['kind'] != 'sort':
                    return 400, {'error': 'only Inbox plans have events'}
                folder = core.set_event(cfg, plan, body['event'].get('moment', ''), None if body['event'].get('loose') else body['event'].get('name', ''))
                j.save_plan(plan)
                return 200, {'ok': True, 'folder': folder}
            if 'filter' in body:   # everything that passes the filter, not only what the page has loaded
                f = body['filter']
                if 'folder' in body:   # what is shown and ticked goes to a folder of the user's own, or back
                    if plan['kind'] != 'sort':
                        return 400, {'error': 'only Inbox moves can be sent to a folder'}
                    ticked = {x['id'] for x in core.selected_moves(plan, cfg)}
                    shown = matching_filter(plan, cfg, f)
                    changed = core.send_to_folder(cfg, plan, [x['id'] for x in shown if x['id'] in ticked], body['folder'], bool(body.get('copy')))
                    j.save_plan(plan)
                    return 200, {'ok': True, 'changed': changed}
                keys = ([f'immich:{i["id"]}' for i in matching_items(plan, f.get('status', ''), bool(f.get('live')), f.get('q', ''))]
                        if plan['kind'] == 'immich' else
                        [g['id'] for g in matching_groups(plan, f.get('q', ''), f.get('scope', ''), cfg)] if plan['kind'] == 'duplicates' else
                        [group_key(x) for x in matching_filter(plan, cfg, f, self.duplicate_view)])
                for key in keys:
                    (excluded.discard if body.get('selected') else excluded.add)(key)
            if 'kind' in body:
                (kinds.discard if body.get('selected') else kinds.add)(body['kind'])
            if body.get('all') is not None:
                excluded.clear(); kinds.clear()
                if not body['all']:
                    if plan['kind'] == 'immich':
                        excluded.update(f'immich:{i["id"]}' for i in plan['items'])
                    elif plan['kind'] == 'sort':   # unticked one by one, so a move can be ticked again on its own
                        excluded.update(group_key(x) for x in plan['moves'])
                    else:
                        kinds.update({x['kind'] for x in plan['moves']} if plan['kind'] == 'sort' else {'duplicate'})
            if 'mode' in body:
                ok = {'duplicates': ('file', 'trash'), 'immich': ('file', 'delete')}.get(plan['kind'], ())
                if body['mode'] not in ok:
                    return 400, {'error': 'mode is "file" or "trash" for duplicates, "file" or "delete" for Immich plans'}
                plan['mode'] = body['mode']
            if 'keep' in body and plan['kind'] == 'duplicates':
                for gid, rel in body['keep'].items():
                    g = next((x for x in plan['groups'] if x['id'] == gid), None)
                    if g and rel in g['files']:
                        g['keep'] = rel
            changed = 0
            if plan['kind'] == 'duplicates' and ('keep_where' in body or 'keep_reset' in body):
                # Bulk keepers, over the groups the search box is showing. Files in a group are
                # listed best copy first, so "the best copy in this folder" is the first that matches.
                rule = body.get('keep_where') or body.get('keep_reset') or {}
                frag = (body.get('keep_where') or {}).get('contains', '').strip().lower()
                if 'keep_where' in body and not frag:
                    return 400, {'error': 'say which folder or path to keep copies in'}
                for g in matching_groups(plan, rule.get('q', ''), rule.get('scope', ''), cfg):
                    ranked = sorted(g['files'], key=lambda f: core._rank(cfg, f))      # by today's rule, not the one the scan used
                    pick = next((f for f in ranked if frag in f.lower()), None) if frag else ranked[0]
                    if pick and pick != g['keep']:
                        g['keep'] = pick
                        changed += 1
            plan['excluded'], plan['excluded_kinds'] = sorted(excluded), sorted(kinds)
            j.save_plan(plan)
            return 200, {'ok': True, 'changed': changed}
        m = re.fullmatch(r'/api/plans/([\w-]+)/apply', path)
        if m and method == 'POST':
            plan = j.plan(m.group(1))
            if plan['kind'] == 'immich' and plan.get('mode') == 'delete' and body.get('confirm') != 'DELETE':
                return 400, {'error': 'deleting needs confirm: "DELETE"; it cannot be undone'}
            only = None
            if plan['kind'] == 'sort' and isinstance(body.get('filter'), dict):    # only what the page is showing
                f = body['filter']
                keys = {group_key(x) for x in matching_filter(plan, cfg, f)}
                only = {x['id'] for x in plan['moves'] if group_key(x) in keys}      # a Live Photo or a sidecar goes with its photo
            return 202, {'job': j.start_apply(m.group(1), only, trash=bool(body.get('trash')))}
        if method == 'GET' and path == '/api/runs':
            return 200, {'runs': j.runs()}
        m = re.fullmatch(r'/api/runs/([\w-]+)', path)
        if m and method == 'GET':
            run = j.run(m.group(1))
            one = lambda k: query.get(k, [''])[0]
            rows = [x for x in run['moves'] if not one('status') or x['status'] == one('status')]
            off, lim = max(0, int(one('offset') or 0)), min(int(one('limit') or 300), 300)
            counts = {}
            for x in run['moves']:
                counts[x['status']] = counts.get(x['status'], 0) + 1
            return 200, {**{k: v for k, v in run.items() if k != 'moves'}, 'moves': rows[off:off + lim],
                         'total_moves': len(run['moves']), 'matching': len(rows), 'counts': counts, 'offset': off}
        m = re.fullmatch(r'/api/runs/([\w-]+)/undo', path)
        if m and method == 'POST':
            return 202, {'job': j.start_undo(m.group(1))}
        return 404, {'error': 'not found'}


def handler(app):
    class H(BaseHTTPRequestHandler):
        server_version = 'photo-jobs'

        def log_message(self, fmt, *args):
            sys.stderr.write('%s %s\n' % (self.address_string(), fmt % args))

        def send(self, status, doc, ctype='application/json'):
            data = json.dumps(doc).encode() if ctype == 'application/json' else doc
            self.send_response(status)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(data)

        def stream(self, file, ctype, cache):
            """Send a file, honouring a Range header so a video can seek."""
            size = os.path.getsize(file)
            start, end, status = 0, size - 1, 200
            m = re.fullmatch(r'bytes=(\d*)-(\d*)', (self.headers.get('Range') or '').strip())
            if m and (m.group(1) or m.group(2)):
                a, b = m.groups()
                start, end = (max(0, size - int(b)), size - 1) if not a else (int(a), min(int(b), size - 1) if b else size - 1)
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header('Content-Range', f'bytes */{size}')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                status = 206
            self.send_response(status)
            self.send_header('Content-Type', ctype)
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Content-Length', str(end - start + 1))
            if status == 206:
                self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            self.send_header('Cache-Control', cache)
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            try:
                with open(file, 'rb') as f:
                    f.seek(start)
                    left = end - start + 1
                    while left > 0:
                        chunk = f.read(min(1 << 16, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass   # the viewer closed the picture or seeked elsewhere

        def binary(self, path, query):
            rel = query.get('path', [''])[0]
            try:
                media_browser.media_path(app.cfg, rel)
                if not (path == '/api/preview' and os.path.isdir(app.cfg.abs(rel))):   # a preview may be of a folder
                    app.media(rel)
                if path == '/api/preview':
                    file = previews.thumbnail(app.cfg, rel, int(query.get('w', ['240'])[0] or 240))
                    # A folder's picture is its first photo, which a move can change: kept briefly. A file's is
                    # kept a day, and a page that knows the file changed asks with a new version (v=).
                    keep = 'private, max-age=300' if os.path.isdir(app.cfg.abs(rel)) else 'private, max-age=86400'
                    return self.stream(file, mimetypes.guess_type(file)[0] or 'image/jpeg', keep)
                return self.stream(app.cfg.abs(rel), mimetypes.guess_type(rel)[0] or 'application/octet-stream', 'private, max-age=300')
            except previews.NoPreview:
                return self.send(404, {'error': 'no preview'})
            except FileNotFoundError:
                return self.send(404, {'error': 'not found'})
            except ValueError as e:
                return self.send(400, {'error': str(e)})

        def upload(self, method, query):
            def one(key):
                return query.get(key, [''])[0]
            try:
                if method == 'DELETE':
                    media_browser.cancel_upload(app.cfg, one('batch'), one('name'))
                    return self.send(200, {'cancelled': True})
                length = int(self.headers.get('Content-Length') or 0)
                if not 0 < length <= media_browser.CHUNK_SIZE:
                    return self.send(413, {'error': 'invalid upload chunk length'})
                self.connection.settimeout(60)
                chunk = self.rfile.read(length)
                if len(chunk) != length:
                    return self.send(400, {'error': 'upload chunk was interrupted'})
                doc = media_browser.upload_chunk(app.cfg, one('batch'), one('name'),
                                                 int(one('offset')), int(one('size')), chunk)
                return self.send(201 if 'path' in doc else 200, doc)
            except FileExistsError as e:
                return self.send(409, {'error': str(e)})
            except ValueError as e:
                return self.send(400, {'error': str(e)})
            except OSError as e:
                return self.send(503, {'error': f'could not write to the inbox: {e.strerror or e}'})

        def dispatch(self, method):
            url = urlparse(self.path)
            if url.path.startswith('/api/'):
                if app.token and not hmac.compare_digest(self.headers.get('X-Autolab-Photos-Token', ''), app.token):
                    return self.send(401, {'error': 'unauthorised'})
                if url.path == '/api/upload' and method in ('PUT', 'DELETE'):
                    return self.upload(method, parse_qs(url.query))
                if method == 'GET' and url.path in ('/api/preview', '/api/file'):
                    return self.binary(url.path, parse_qs(url.query))
                body = {}
                if method in ('POST', 'PATCH'):
                    n = int(self.headers.get('Content-Length') or 0)
                    if n > MAX_BODY:
                        return self.send(413, {'error': 'body too large'})
                    try:
                        body = json.loads(self.rfile.read(n) or b'{}')
                    except ValueError:
                        return self.send(400, {'error': 'invalid JSON'})
                try:
                    status, doc = app.route(method, url.path, parse_qs(url.query), body)
                except (Missing, FileNotFoundError):
                    status, doc = 404, {'error': 'not found'}
                except Busy as e:
                    status, doc = 409, {'error': f'a {e} job is already running'}
                except (ValueError, KeyError, NotADirectoryError) as e:
                    status, doc = 400, {'error': str(e)}
                except ImmichError as e:
                    status, doc = 502, {'error': str(e)}
                return self.send(status, doc)
            if method != 'GET':
                return self.send(405, {'error': 'method not allowed'})
            name = 'index.html' if url.path in ('/', '') else url.path.lstrip('/')
            path = os.path.normpath(os.path.join(WEB, name))
            if not path.startswith(os.path.normpath(WEB) + os.sep) or not os.path.isfile(path):
                return self.send(404, {'error': 'not found'})
            with open(path, 'rb') as f:
                self.send(200, f.read(), mimetypes.guess_type(path)[0] or 'application/octet-stream')

        def do_GET(self): self.dispatch('GET')
        def do_POST(self): self.dispatch('POST')
        def do_PATCH(self): self.dispatch('PATCH')
        def do_PUT(self): self.dispatch('PUT')
        def do_DELETE(self): self.dispatch('DELETE')
    return H


def main():
    cfg = core.Config(os.environ.get('MEDIA_ROOT', '/media'), os.environ.get('STATE_DIR', '/state'),
                      os.environ.get('LIBRARY', 'library'), os.environ.get('IMMICH_MEDIA_PREFIX', '/mnt/mahir-personal'))
    immich = Immich(os.environ.get('IMMICH_URL', ''), os.environ.get('IMMICH_API_KEY', ''))
    app = App(cfg, os.environ.get('PHOTO_JOBS_TOKEN', ''), immich)
    app.jobs.resume_interrupted()
    host, port = os.environ.get('BIND', '0.0.0.0'), int(os.environ.get('PORT', '8099'))
    srv = ThreadingHTTPServer((host, port), handler(app))
    print(f'photo-jobs on {host}:{port}, media {cfg.root}, state {cfg.state}', flush=True)
    srv.serve_forever()


if __name__ == '__main__':
    main()
