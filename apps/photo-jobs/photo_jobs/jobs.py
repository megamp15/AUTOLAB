"""One background job at a time, with plans and runs kept as files.

State lives in <state>/plans/<id>.json and <state>/runs/<id>.json, so a restart loses nothing.
A job is something slow (scanning, applying, undoing); it reports progress the page polls for.
"""
import collections
import json
import os
import threading
import time
import uuid

from . import albums, browse, core, metadata, nodate, unzip
from .immich import ImmichError


class Busy(Exception):
    pass


class Missing(Exception):
    pass


class Cancelled(Exception):
    pass


class Jobs:
    def __init__(self, cfg, immich=None):
        self.cfg, self.immich = cfg, immich
        self.lock = threading.Lock()
        self.edit = threading.RLock()  # one change to a plan at a time: the page's, or an apply finishing
        self.queue = collections.deque()   # Inbox applies waiting their turn, run by one apply job
        self.draining = False
        self.job = None            # the current or most recent job
        self.cache = {}            # plan id -> plan
        for d in ('plans', 'runs', 'jobs'):
            os.makedirs(os.path.join(cfg.state, d), exist_ok=True)
        # A job lives in a thread, so a restart ends it without a word. Say so in the log.
        self.interrupted = []
        for old in self._list('jobs'):
            if old.get('state') == 'running':
                old.update(state='interrupted', finished=time.time(),
                           error='the service restarted while this was running')
                self._save('jobs', old)
                self.interrupted.append(old)

    # -- files
    def _path(self, kind, id_):
        if not id_.replace('-', '').isalnum():
            raise Missing(id_)
        return os.path.join(self.cfg.state, kind, f'{id_}.json')

    def _save(self, kind, doc):
        path = self._path(kind, doc['id'])
        with open(path + '.tmp', 'w') as f:
            json.dump(doc, f)
        os.replace(path + '.tmp', path)

    def _load(self, kind, id_):
        try:
            with open(self._path(kind, id_)) as f:
                return json.load(f)
        except FileNotFoundError:
            raise Missing(id_)

    def _list(self, kind):
        out = []
        d = os.path.join(self.cfg.state, kind)
        for name in os.listdir(d):
            if name.endswith('.json'):
                try:
                    out.append(self._load(kind, name[:-5]))
                except (Missing, ValueError):
                    pass
        return sorted(out, key=lambda x: -x.get('created', x.get('started', 0)))

    KEEP_JOBS = 200

    def _prune_jobs(self):
        try:
            for old in self._list('jobs')[self.KEEP_JOBS:]:
                os.remove(self._path('jobs', old['id']))
        except OSError:
            pass   # tidying the log is never worth failing a job over

    # -- plans
    def plan(self, id_):
        if id_ not in self.cache:
            plan = self._load('plans', id_)
            plan.pop('pending', None)      # a queue does not outlive the service: those moves are open again
            self.cache[id_] = plan
        return self.cache[id_]

    def save_plan(self, plan):
        self.cache[plan['id']] = plan
        self._save('plans', plan)

    def _supersede(self, kind, keep_id):
        """A new scan replaces the earlier, unapplied scan of its kind: the page only ever reopens the
        latest one, and a duplicates plan for a whole library is megabytes."""
        for old in self._list('plans'):
            if old['kind'] == kind and old['id'] != keep_id and not old.get('applied'):
                try:
                    os.remove(self._path('plans', old['id']))
                except OSError:
                    continue
                self.cache.pop(old['id'], None)

    def plans(self):
        return [self.summary(p) for p in self._list('plans')]

    def summary(self, plan):
        out = {k: v for k, v in plan.items() if k not in ('moves', 'groups', 'left', 'items')}
        out['moves'] = sum(1 for m in plan['moves'] if m['kind'] != 'stay') - len(plan.get('pending', ())) if plan['kind'] == 'sort' else None
        out['pending'] = len(plan.get('pending', ()))
        out['copies'] = sum(1 for m in plan['moves'] if m.get('also')) if plan['kind'] == 'sort' else None
        out['groups'] = len(plan['groups']) if plan['kind'] == 'duplicates' else None
        out['items'] = len(plan['items']) if plan['kind'] == 'immich' else None
        return out

    def runs(self):
        return [{k: v for k, v in r.items() if k != 'moves'} | {
            'counts': {s: sum(1 for m in r['moves'] if m['status'] == s) for s in ('moved', 'copied', 'deleted', 'skipped', 'error', 'edited')}}
            for r in self._list('runs')]

    def run(self, id_):
        return self._load('runs', id_)

    # -- jobs
    def status(self):
        return dict(self.job) if self.job else None

    def cancel(self):
        """Ask the running scan to stop. Only scans can be stopped: an apply that stops half way
        leaves a half-done run, which is worse than waiting."""
        job = self.job
        if not job or job['state'] != 'running':
            raise ValueError('nothing is running')
        if not job['kind'].startswith('plan-'):
            raise ValueError(f'a {job["kind"]} job cannot be stopped; wait for it to finish')
        job['cancel'] = True
        job['message'] = 'stopping'
        return dict(job)

    def activity(self, limit=60):
        """What the service has done lately, newest first: scans, applies, undos, and what became of each."""
        out = []
        for j in self._list('jobs')[:limit]:
            row = {k: j.get(k) for k in ('id', 'kind', 'state', 'started', 'finished', 'message', 'error', 'done', 'total', 'resumed', 'resumed_by')}
            res = j.get('result') or {}
            pid = res.get('plan') or j.get('plan')
            if j['kind'].startswith('plan-') and pid:
                try:
                    plan = self.plan(pid)
                    row.update(plan=pid, stats=plan.get('stats', {}), applied=plan.get('applied'), partial=bool(plan.get('partial')), runs=len(plan.get('runs', [])))
                except Missing:
                    row['plan_gone'] = True
            if res.get('run'):
                row['run'] = res['run']
            out.append(row)
        return out

    def start(self, kind, work, **info):
        """Run work(job) in a thread. Only one job runs at a time."""
        with self.lock:
            if self.job and self.job['state'] == 'running':
                raise Busy(self.job['kind'])
            job = {'id': uuid.uuid4().hex[:12], 'kind': kind, 'state': 'running', 'started': time.time(),
                   'done': 0, 'total': 0, 'message': 'starting', 'result': None, 'error': None, **info}
            self.job = job
        self._save('jobs', job)

        def progress(done=None, total=None, message=None):
            if job.get('cancel'):
                raise Cancelled()
            if done is not None:
                job['done'] = done
            if total is not None:
                job['total'] = total
            if message:
                job['message'] = message

        def target():
            try:
                outcome = {'result': work(progress), 'state': 'done', 'message': 'done'}
            except Cancelled:
                outcome = {'state': 'cancelled', 'message': 'stopped'}
            except Exception as e:   # noqa: BLE001 — a job's failure is data for the page, not a crash
                outcome = {'state': 'error', 'error': f'{type(e).__name__}: {e}'}
            outcome = {'finished': time.time(), **outcome}
            self._save('jobs', {**job, **outcome})    # on disk before anyone can see it finished
            job.update(outcome)
            self._prune_jobs()

        threading.Thread(target=target, daemon=True).start()
        return dict(job)

    def resume_interrupted(self):
        """After a restart, run again the scan it cut short. The hash cache makes that quick, so a
        deploy costs a scan seconds, not the work already done. An apply is never restarted by
        itself, and a scan that was already a resume is not resumed a second time, so a scan that
        crashes the service cannot restart it forever."""
        for old in self.interrupted:
            kind = old['kind'].removeprefix('plan-')
            if not old['kind'].startswith('plan-') or old.get('resumed') or kind not in ('sort', 'duplicates', 'immich'):
                continue
            try:
                job = self.start_plan(kind, resumed=old['id'], library=bool(old.get('library')))
            except (ValueError, Busy):
                continue      # Immich is not connected any more, say
            old['resumed_by'] = job['id']
            self._save('jobs', old)
        self.interrupted = []

    # -- the three things a person does
    def start_plan(self, kind, resumed=None, full=False, library=False):
        if kind not in ('sort', 'duplicates', 'immich'):
            raise ValueError(f'unknown plan kind {kind}')
        if kind == 'immich' and not (self.immich and self.immich.configured):
            raise ValueError('Immich is not connected: set IMMICH_URL and IMMICH_API_KEY')

        plan_id, created = uuid.uuid4().hex[:12], time.time()

        def keep(plan, partial):
            plan.update(id=plan_id, created=created, excluded=[], excluded_kinds=[], applied=None, partial=partial)
            if kind == 'sort':
                core.nothing_ticked(plan)
            self.save_plan(plan)

        def work(progress):
            if kind == 'duplicates':   # saved as it goes, so what is found can be looked at while it runs
                plan = core.plan_duplicates(self.cfg, progress, checkpoint=lambda p: keep(p, True), full=full)
            else:
                unzipped = unzip.unpack_all(self.cfg, progress) if kind == 'sort' else []     # zips dropped in the inbox open first
                plan = (core.plan_sort(self.cfg, progress, library=library) if kind == 'sort' else core.plan_immich(self.cfg, self.immich, progress))
                if unzipped:
                    plan['unzipped'] = unzipped
                    plan['notes'] = [*unzip.notes(unzipped), *plan.get('notes', [])]
            keep(plan, False)
            self._supersede(kind, plan_id)
            return {'plan': plan_id}

        return self.start('plan-' + kind, work, plan=plan_id, **({'resumed': resumed} if resumed else {}), **({'library': True} if library else {}))

    def _in_library(self, rel):
        lib = self.cfg.library
        return bool(rel) and (rel == lib or rel.startswith(lib + os.sep))

    def _touched_library(self, run):
        """True when a run moved, filed, deleted or rewrote something in, into or out of the library:
        Immich should look again, to see new and changed files and to notice that others are gone."""
        return any(m.get('status') in ('moved', 'deleted', 'edited') and (self._in_library(m.get('src')) or self._in_library(m.get('dst')))
                   for m in run['moves'])

    def _rescan(self, run):
        """Ask Immich to rescan its library after a run that touched it. None when there is no need or no Immich."""
        if not (self.immich and self.immich.configured and self._touched_library(run)):
            return None
        try:
            return {'status': 'queued', 'library': albums.scan_external_library(self.cfg, self.immich)['name']}
        except (ImmichError, ValueError) as e:
            return {'status': 'failed', 'error': str(e)}

    def _forget(self, gone, except_plan=None):
        """After files moved or were deleted, take them out of every other open scan, so applying one
        later does not try to move a file that is already somewhere else."""
        if not gone:
            return
        for p in self._list('plans'):
            if p['id'] == except_plan or p.get('applied') or p.get('partial'):
                continue
            plan = self.plan(p['id'])
            if core.drop_handled(plan, gone):
                self.save_plan(plan)

    def start_apply(self, plan_id, only=None, trash=False):
        """Apply what is ticked; with `only` (ids of the moves shown), what is ticked and shown.
        With trash, those files go to _trash (under the path they had) instead of where the plan says.
        Inbox applies queue: while one runs you keep choosing, and the next waits its turn."""
        plan = self.plan(plan_id)
        if plan.get('applied'):
            raise ValueError('this plan was already applied; make a new one')
        if plan['kind'] != 'sort':
            if trash:
                raise ValueError('only Inbox moves can be sent to _trash this way')
            return self._start_apply_once(plan)
        with self.edit:
            pending = set(plan.get('pending', []))
            moves = [m for m in core.selected_moves(plan, self.cfg) if m['id'] not in pending and (only is None or m['id'] in only)]
            if not moves:
                raise ValueError('nothing ticked to apply')
            if trash:
                taken, binned = set(), []
                for m in moves:
                    dst = core.trash_dst(self.cfg, m['src'], taken)
                    taken.add(self.cfg.abs(dst).lower())
                    binned.append({'id': m['id'], 'src': m['src'], 'dst': dst, 'kind': 'trash', 'why': 'sent to _trash', 'group': m.get('group')})
                moves = binned
            plan['pending'] = sorted(pending | {m['id'] for m in moves})     # out of the list now, back if they fail
            self.save_plan(plan)
        batch = {'plan': plan_id, 'moves': moves, 'kind': 'trash' if trash else 'sort'}
        for _ in range(100):
            with self.lock:
                if self.draining:              # the running apply picks it up
                    self.queue.append(batch)
                    return {**dict(self.job), 'queued': len(self.queue)}
                running = self.job and self.job['state'] == 'running'
                if not running:
                    self.queue.append(batch)
                    self.draining = True
                    break
            if self.job.get('kind') != 'apply':
                self._unpend(plan, moves)
                raise Busy(self.job['kind'])
            time.sleep(0.05)                   # an apply that just emptied its queue is finishing
        else:
            self._unpend(plan, moves)
            raise Busy('apply')
        try:
            return self.start('apply', self._drain, plan=plan_id)
        except Busy:
            with self.lock:
                self.draining = False
                self.queue.clear()
            self._unpend(plan, moves)
            raise

    def _unpend(self, plan, moves):
        with self.edit:
            ids = {m['id'] for m in moves}
            plan['pending'] = [i for i in plan.get('pending', []) if i not in ids]
            self.save_plan(plan)

    def _drain(self, progress):
        """Run the queued Inbox applies one after another, each its own run in History."""
        done, runs, failed, touched = 0, [], 0, False
        while True:
            with self.lock:
                if not self.queue:
                    self.draining = False
                    break
                batch = self.queue.popleft()
                waiting = sum(len(b['moves']) for b in self.queue)
            plan, run_id = self.plan(batch['plan']), uuid.uuid4().hex[:12]
            base = done
            step = lambda i, total, msg=None: progress(base + i, base + total + sum(len(b['moves']) for b in list(self.queue)), msg)
            progress(done, done + len(batch['moves']) + waiting, 'moving')
            record = lambda run: self._save('runs', {'id': run_id, 'plan': plan['id'], 'kind': batch['kind'], **run})
            try:
                run = core.apply_moves(self.cfg, batch['moves'], step, record)
            except Exception:
                self._unpend(plan, batch['moves'])
                raise
            done += len(batch['moves'])
            touched = touched or self._touched_library(run)
            self._forget(core.handled_by(run), except_plan=plan['id'])
            with self.edit:
                ids = {m['id'] for m in batch['moves']}
                plan['pending'] = [i for i in plan.get('pending', []) if i not in ids]
                left = core.carry_forward(plan, run)
                back = {m.get('group') or f'm{m["id"]}' for m in plan['moves'] if m['id'] in ids}
                plan['excluded'] = sorted(set(plan.get('excluded', [])) | back)   # what failed comes back unticked
                failed += sum(1 for m in plan['moves'] if m['id'] in ids)
                if left or plan.get('pending'):
                    plan['runs'] = [*plan.get('runs', []), run_id]
                else:
                    plan['applied'] = run_id
                self.save_plan(plan)
            runs.append(run_id)
        result = {'run': runs[-1] if runs else None, 'runs': runs, 'failed': failed}
        if runs and touched:
            last = self.run(runs[-1])
            scan = self._rescan({'moves': [{'status': 'moved', 'src': self.cfg.library, 'dst': self.cfg.library}]})
            if scan:
                last['immich_scan'] = result['immich_scan'] = scan
                self._save('runs', last)
        return result

    def _start_apply_once(self, plan):
        plan_id = plan['id']
        moves = core.selected_moves(plan, self.cfg)
        if not moves:
            raise ValueError('nothing ticked to apply')

        def work(progress):
            run_id = uuid.uuid4().hex[:12]

            def record(run):
                self._save('runs', {'id': run_id, 'plan': plan_id, 'kind': plan['kind'], **run})

            run = core.apply_moves(self.cfg, moves, progress, record)
            scan = self._rescan(run)
            if scan:
                run['immich_scan'] = scan
                self._save('runs', {'id': run_id, 'plan': plan_id, 'kind': plan['kind'], **run})
            self._forget(core.handled_by(run), except_plan=plan_id)     # the other scans see the folder as it was
            if core.carry_forward(plan, run):
                plan['runs'] = [*plan.get('runs', []), run_id]     # still open: what was left is there to carry on with
            else:
                plan['applied'] = run_id
            self.save_plan(plan)
            return {'run': run_id, 'immich_scan': run.get('immich_scan')}

        return self.start('apply', work, plan=plan_id)

    def start_undo(self, run_id):
        run = self.run(run_id)
        if run.get('undone'):
            raise ValueError('this run was already undone')

        def work(progress):
            result = (metadata.undo if run.get('kind') == 'metadata' else core.undo_run)(self.cfg, run, progress)
            scan = self._rescan(run)          # putting files back, or old values back, changes what Immich should see too
            if scan:
                result['immich_scan'] = scan
            run['undone'] = {'at': time.time(), **result}
            self._save('runs', run)
            return result

        return self.start('undo', work, run=run_id)

    def start_set_dates(self, rels, date, time='', by_name=False):
        """Write a date into each of these _no_date files and send them to the inbox. With by_name,
        each file gets the date (and time, when it has one) written in its own name; files whose
        name has none stay put and are reported."""
        if not rels:
            raise ValueError('choose at least one photo')
        base = os.path.join(self.cfg.root, core.NODATE)
        for rel in rels:
            if not self.cfg.abs(rel).startswith(base + os.sep) or not core.is_media(rel):
                raise ValueError(f'not a photo set aside for having no date: {rel}')
        rejected = []
        if by_name:
            when, rejected = nodate.name_dates(rels, time or '12:00')
            rels = list(when)
            if not rels:
                raise ValueError('none of these file names holds a date')
        else:
            when = nodate.stamp(date, time)

        def work(progress):
            run_id = uuid.uuid4().hex[:12]

            def record(run):
                self._save('runs', {'id': run_id, 'plan': None, 'kind': 'set-date', **run})

            run = nodate.set_dates(self.cfg, rels, when, progress, record, rejected)
            return {'run': run_id, 'failed': [{'src': m['src'], 'note': m['note']} for m in run['moves'] if m['status'] == 'error'][:50]}

        return self.start('set-date', work)

    def start_trash_nodate(self, rels):
        """Move these _no_date files to _trash, to look over and empty yourself. Undo puts them back."""
        if not rels:
            raise ValueError('choose at least one photo')
        base = os.path.join(self.cfg.root, core.NODATE)
        for rel in rels:
            if not self.cfg.abs(rel).startswith(base + os.sep) or not core.is_media(rel):
                raise ValueError(f'not a photo set aside for having no date: {rel}')

        def work(progress):
            run_id = uuid.uuid4().hex[:12]
            taken, moves = set(), []
            for rel in rels:
                dst = core.trash_dst(self.cfg, rel, taken)
                taken.add(self.cfg.abs(dst).lower())
                moves.append({'src': rel, 'dst': dst, 'kind': 'trash'})
            run = core.apply_moves(self.cfg, moves, progress, lambda r: self._save('runs', {'id': run_id, 'plan': None, 'kind': 'trash', **r}))
            self._forget(core.handled_by(run))
            return {'run': run_id, 'failed': [{'src': m['src'], 'note': m['note']} for m in run['moves'] if m['status'] != 'moved'][:50]}

        return self.start('trash', work)

    def start_refile(self, rels, to):
        """Move filed photos to another event, an event of their own, loose in their month, _other,
        _trash or a family folder, or copy them into a family folder too. One run in History; Undo puts them back."""
        moves, left = browse.moves(self.cfg, rels, to)
        if not moves:
            raise ValueError(left[0]['note'] if left else 'nothing to move')

        def work(progress):
            run_id = uuid.uuid4().hex[:12]
            record = lambda r: self._save('runs', {'id': run_id, 'plan': None, 'kind': 'refile', **r})
            run = core.apply_moves(self.cfg, moves, progress, record)
            scan = self._rescan(run)
            if scan:
                run['immich_scan'] = scan
                record(run)
            self._forget(core.handled_by(run))
            failed = [{'src': m['src'], 'note': m['note']} for m in run['moves'] if m['status'] not in ('moved', 'copied')]
            return {'run': run_id, 'failed': (left + failed)[:50], 'immich_scan': run.get('immich_scan')}

        return self.start('refile', work)

    def start_meta_edit(self, rels, body):
        """Write a date, a location and/or a description into these files, or copy them from a reference photo."""
        if not isinstance(rels, list) or not rels or len(rels) > metadata.MAX_FILES:
            raise ValueError(f'choose between 1 and {metadata.MAX_FILES} photos')
        for rel in rels:
            if not core.is_media(rel) or not os.path.isfile(self.cfg.abs(rel)):
                raise ValueError(f'not a photo or video here: {rel}')
        spec = {}
        if body.get('date'):
            nodate.stamp(str(body['date']), str(body.get('time') or ''))        # validates both
            spec.update(day=str(body['date']), time=str(body.get('time') or ''), day_only=bool(body.get('day_only')))
        if str(body.get('location') or '').strip():
            spec['lat'], spec['lon'] = metadata.parse_location(body['location'])
        if body.get('description') is not None and str(body['description']).strip():
            spec['description'] = str(body['description']).strip()[:2000]
        ref = str(body.get('copy_from') or '')
        if ref:
            copy = set(body.get('copy') or [])
            if not core.is_media(ref) or not os.path.isfile(self.cfg.abs(ref)):
                raise ValueError('the reference photo is not there')
            source = metadata.read(self.cfg, [ref])[0]
            if 'location' in copy:
                if source['lat'] is None:
                    raise ValueError('the reference photo has no location to copy')
                spec['lat'], spec['lon'] = source['lat'], source['lon']
            if 'date' in copy:
                if not source['taken']:
                    raise ValueError('the reference photo has no date to copy')
                spec.update(day=source['taken'][:10], time=source['taken'][11:16], day_only=bool(body.get('day_only')))
            if 'description' in copy and source['description']:
                spec['description'] = source['description']
        if not spec:
            raise ValueError('say what to change: a date, a location or a description')

        def work(progress):
            run_id = uuid.uuid4().hex[:12]

            def record(run):
                self._save('runs', {'id': run_id, 'plan': None, 'kind': 'metadata', **run})

            run = metadata.edit(self.cfg, rels, spec, progress, record)
            scan = self._rescan(run)
            if scan:
                run['immich_scan'] = scan
                record(run)
            return {'run': run_id, 'immich_scan': run.get('immich_scan'),
                    'failed': [{'src': m['src'], 'note': m['note']} for m in run['moves'] if m['status'] == 'error'][:50]}

        return self.start('meta-edit', work)
