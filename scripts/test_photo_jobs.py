#!/usr/bin/env python3
"""Photo Jobs against a throwaway library, with a stand-in exiftool.

The stand-in reads recording months from a JSON map (path -> YYYY-MM), so each test chooses what
every file claims to be, and needs no real photos. Planning, applying, undoing and the HTTP routes
are the real code.
"""
import base64
import datetime
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
import types
import threading
import time
import unittest
from unittest import mock
import uuid
import zipfile
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / 'apps/photo-jobs'
sys.path.insert(0, str(APP))

sys.path.insert(0, str(APP / 'dev'))

from fake_immich import FakeImmich, sha1b64  # noqa: E402
from photo_jobs import browse, core, immich, jobs, metadata, nodate, pairs, places, previews, server, suggest, tidy, unzip  # noqa: E402

FAKE_EXIFTOOL = (APP / 'dev/fake_exiftool.py').read_text()


class Library(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root, self.state, self.bin = self.tmp / 'media', self.tmp / 'state', self.tmp / 'bin'
        for d in (self.root, self.state, self.bin):
            d.mkdir()
        tool = self.bin / 'exiftool'
        tool.write_text(FAKE_EXIFTOOL)
        tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
        self.dates = {}
        self.cfg = core.Config(self.root, self.state)
        self.old_env = dict(os.environ)
        os.environ.update(PATH=f'{self.bin}:{os.environ["PATH"]}', FAKE_DATES=str(self.tmp / 'dates.json'),
                          ROOT=str(self.cfg.root))

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old_env)
        shutil.rmtree(self.tmp)

    def put(self, rel, content, month=None):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content if isinstance(content, bytes) else content.encode())
        if month:
            self.dates[rel] = month
        return p

    def sync_dates(self):
        (self.tmp / 'dates.json').write_text(json.dumps(self.dates))

    def sort(self):
        """Plan the inbox and apply every move, as the page does with nothing unticked."""
        self.sync_dates()
        plan = core.plan_sort(self.cfg)
        plan.update(excluded=[], excluded_kinds=[])
        run = core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        return plan, run

    def tree(self):
        return sorted(str(p.relative_to(self.root)) for p in self.root.rglob('*') if p.is_file())


class LivePhotos(Library):
    def test_a_pair_stays_together_when_its_clip_claims_the_next_month(self):
        self.put('_inbox/loose/IMG_1234.HEIC', 'still', '2025-06')
        self.put('_inbox/loose/IMG_1234.MOV', 'clip', '2025-07')
        self.sort()
        self.assertEqual(self.tree(), ['library/2025/06/IMG_1234.HEIC', 'library/2025/06/IMG_1234.MOV'])

    def test_a_name_clash_renames_both_halves_the_same_way(self):
        self.put('library/2025/06/IMG_1.HEIC', 'an older, different photo', '2025-06')
        self.put('_inbox/loose/IMG_1.HEIC', 'new still', '2025-06')
        self.put('_inbox/loose/IMG_1.MOV', 'new clip', '2025-06')
        self.sort()
        self.assertEqual(self.tree(), ['library/2025/06/IMG_1.HEIC', 'library/2025/06/IMG_1_1.HEIC',
                                       'library/2025/06/IMG_1_1.MOV'])

    def test_a_pair_whose_both_halves_are_already_sorted_goes_to_duplicates_together(self):
        for f, c in (('HEIC', 'same still'), ('MOV', 'same clip')):
            self.put(f'library/2025/06/IMG_7.{f}', c, '2025-06')
            self.put(f'_inbox/loose/IMG_7.{f}', c, '2025-06')
        self.sort()
        self.assertEqual(self.tree(), ['_duplicates/2025/06/IMG_7.HEIC', '_duplicates/2025/06/IMG_7.MOV',
                                       'library/2025/06/IMG_7.HEIC', 'library/2025/06/IMG_7.MOV'])

    def test_a_pair_with_one_new_half_is_kept_whole_not_split(self):
        self.put('library/2025/06/IMG_8.HEIC', 'same still', '2025-06')
        self.put('_inbox/loose/IMG_8.HEIC', 'same still', '2025-06')
        self.put('_inbox/loose/IMG_8.MOV', 'a clip nobody has', '2025-06')
        self.sort()
        self.assertEqual(self.tree(), ['library/2025/06/IMG_8.HEIC', 'library/2025/06/IMG_8_1.HEIC',
                                       'library/2025/06/IMG_8_1.MOV'])

    def test_files_that_only_share_a_stem_in_different_folders_are_not_a_pair(self):
        self.put('_inbox/loose/a/IMG_9.HEIC', 'still', '2025-06')
        self.put('_inbox/loose/b/IMG_9.MOV', 'clip', '2025-08')
        self.sort()
        self.assertEqual(self.tree(), ['library/2025/06/IMG_9.HEIC', 'library/2025/08/IMG_9.MOV'])

    def test_a_pair_merged_into_an_existing_event_keeps_one_name(self):
        self.put('library/2025/06/Trip/IMG_3.HEIC', 'different photo', '2025-06')
        self.put('_inbox/events/Trip/IMG_3.HEIC', 'new still', '2025-06')
        self.put('_inbox/events/Trip/IMG_3.MOV', 'new clip', '2025-06')
        self.sort()
        self.assertEqual(self.tree(), ['library/2025/06/Trip/IMG_3.HEIC', 'library/2025/06/Trip/IMG_3_1.HEIC',
                                       'library/2025/06/Trip/IMG_3_1.MOV'])

    def test_a_sidecar_follows_each_half(self):
        self.put('_inbox/loose/IMG_5.HEIC', 'still', '2025-06')
        self.put('_inbox/loose/IMG_5.MOV', 'clip', '2025-06')
        self.put('_inbox/loose/IMG_5.HEIC.xmp', 'meta')
        self.sort()
        self.assertIn('library/2025/06/IMG_5.HEIC.xmp', self.tree())

    def test_the_two_halves_are_one_group_so_they_are_ticked_together(self):
        self.put('_inbox/loose/IMG_1.HEIC', 'still', '2025-06')
        self.put('_inbox/loose/IMG_1.MOV', 'clip', '2025-06')
        self.sync_dates()
        plan = core.plan_sort(self.cfg)
        self.assertEqual({m['group'] for m in plan['moves']}, {'pair:_inbox/loose/IMG_1.HEIC'})
        plan.update(excluded=['pair:_inbox/loose/IMG_1.HEIC'], excluded_kinds=[])
        self.assertEqual(core.selected_moves(plan, self.cfg), [])

    def test_the_videos_filter_shows_videos_filed_on_their_own_not_a_live_photos_clip(self):
        self.put('_inbox/loose/IMG_1.HEIC', 'still', '2025-06')
        self.put('_inbox/loose/IMG_1.MOV', 'clip', '2025-06')
        self.put('_inbox/loose/holiday.mp4', 'a video', '2025-06')
        self.put('_inbox/loose/IMG_2.JPG', 'a photo', '2025-06')
        self.sync_dates()
        plan = core.plan_sort(self.cfg)
        self.assertEqual([m['src'] for m in server.matching(plan, self.cfg, video=True)], ['_inbox/loose/holiday.mp4'])
        self.assertEqual(len(server.matching(plan, self.cfg)), 4)

    def dated_plan(self):
        self.put('_inbox/loose/june.jpg', 'june', '2025-06')
        self.put('_inbox/loose/IMG_1.HEIC', 'still', '2024-03')
        self.put('_inbox/loose/IMG_1.MOV', 'clip', '2024-03')
        self.put('_inbox/loose/may.jpg', 'may', '2025-05')
        self.sync_dates()
        return core.plan_sort(self.cfg)

    def test_a_span_of_dates_is_a_year_a_month_or_days_and_both_ends_count(self):
        plan = self.dated_plan()
        names = lambda **f: sorted(os.path.basename(m['src']) for m in server.matching(plan, self.cfg, **f))
        self.assertEqual(names(since='2025', until='2025'), ['june.jpg', 'may.jpg'])
        self.assertEqual(names(since='2025-06', until='2025-06'), ['june.jpg'])
        self.assertEqual(names(until='2025-05-31'), ['IMG_1.HEIC', 'IMG_1.MOV', 'may.jpg'])
        self.assertEqual(names(since='2024-04-01', until='2025-05-31'), ['may.jpg'])
        self.assertEqual(names(undated=True), [])
        self.assertEqual(server.matching_filter(plan, self.cfg, {'since': '2025-06', 'until': '2025-06'}), server.matching(plan, self.cfg, since='2025-06', until='2025-06'))

    def test_date_heading_selection_respects_range_and_counts_past_the_first_page(self):
        plan = self.dated_plan()
        plan['id'] = 'date-heading'
        plan['excluded'] = [server.group_key(row) for row in plan['moves']]
        app = server.App(self.cfg)
        app.jobs.save_plan(plan)
        url = '/api/plans/' + plan['id']
        date_range = {'since': '2025-06'}
        app.route('PATCH', url, {}, {'filter': {**date_range, 'date_group': [4, '2025']}, 'selected': True})

        def groups(level, **query):
            _, result = app.route('GET', url + '/moves', {k: [v] for k, v in
                                  {'group_by': level, 'limit': '1', **query}.items()}, {})
            return result['date_groups']

        self.assertEqual(groups('year'), {'2025': [2, 1], '2024': [1, 0]})
        self.assertEqual(groups('month'), {'2025-05': [1, 0], '2025-06': [1, 1], '2024-03': [1, 0]})
        self.assertEqual(groups('year', **date_range), {'2025': [1, 1]})

    def test_moves_come_newest_or_oldest_first_with_a_live_photo_kept_together_and_no_date_last(self):
        plan = self.dated_plan()
        plan['moves'].append({'id': 99, 'src': '_inbox/loose/who.jpg', 'dst': '_no_date/who.jpg', 'why': 'no date', 'kind': 'nodate', 'group': None})
        order = lambda o: [os.path.basename(m['src']) for m in server.in_order(server.matching(plan, self.cfg), o)]
        self.assertEqual(order('new')[0], 'june.jpg')
        self.assertEqual(order('new')[1], 'may.jpg')
        self.assertEqual(sorted(order('new')[2:4]), ['IMG_1.HEIC', 'IMG_1.MOV'])
        self.assertEqual(sorted(order('old')[:2]), ['IMG_1.HEIC', 'IMG_1.MOV'])
        self.assertEqual(order('old')[2:], ['may.jpg', 'june.jpg', 'who.jpg'])
        self.assertEqual(order('new')[-1], 'who.jpg')
        self.assertEqual(order(''), [os.path.basename(m['src']) for m in server.matching(plan, self.cfg)])

    def test_a_move_the_scan_gave_no_time_takes_its_month_from_the_library_folder(self):
        self.assertEqual(server.move_date({'dst': '_duplicates/a.jpg', 'why': 'copy of library/2023/07/a.jpg'}), '2023-07')
        self.assertEqual(server.move_date({'dst': 'library/2022/11/2022_11_Trip/a.jpg', 'why': ''}), '2022-11')
        self.assertEqual(server.move_date({'dst': '_no_date/a.jpg', 'why': 'no date'}), '')
        self.assertTrue(server._dated({'dst': '_duplicates/a.jpg', 'why': 'copy of library/2023/07/a.jpg'}, '2023-07-04', '2023-07-04', False))

    def test_a_sidecar_is_not_listed_with_the_photos_but_still_goes_with_its_photo(self):
        self.put('_inbox/loose/a.jpg', 'a photo', '2025-06')
        self.put('_inbox/loose/a.jpg.xmp', 'meta')
        self.sync_dates()
        plan = core.plan_sort(self.cfg)
        names = lambda **f: sorted(os.path.basename(m['src']) for m in server.matching(plan, self.cfg, **f))
        self.assertEqual(names(), ['a.jpg', 'a.jpg.xmp'])
        self.assertEqual(names(sidecars=False), ['a.jpg'])
        self.assertEqual(names(sidecars=False, kind='sidecar'), ['a.jpg.xmp'])
        self.assertEqual(len({server.group_key(m) for m in plan['moves']}), 1)

    def test_a_live_photo_is_listed_and_counted_once_by_its_still(self):
        self.put('_inbox/loose/IMG_1.HEIC', 'a still', '2025-06')
        self.put('_inbox/loose/IMG_1.MOV', 'its clip', '2025-06')
        self.put('_inbox/loose/IMG_1.HEIC.xmp', 'meta')
        self.sync_dates()
        plan = core.plan_sort(self.cfg)
        self.assertEqual(len(plan['moves']), 3)
        self.assertEqual([os.path.basename(m['src']) for m in server.matching(plan, self.cfg, sidecars=False)], ['IMG_1.HEIC'])
        self.assertEqual([os.path.basename(m['src']) for m in server.matching(plan, self.cfg, sidecars=False, pair=True)], ['IMG_1.HEIC'])
        self.assertEqual(len({server.group_key(m) for m in plan['moves']}), 1)     # ticking the still ticks all three


class OwnFolder(Library):
    """Some Inbox moves sent to a folder of the user's own, in place of where the sorter chose."""

    def plan(self):
        self.put('_inbox/loose/Screenshot 1.png', 'shot one')
        self.put('_inbox/loose/Screenshot 2.PNG', 'shot two', '2025-06')
        self.put('_inbox/loose/Screenshot 2.PNG.xmp', 'meta')
        self.put('_inbox/loose/IMG_1.HEIC', 'still', '2025-06')
        self.put('_inbox/loose/IMG_1.MOV', 'clip', '2025-06')
        self.put('_inbox/loose/IMG_2.JPG', 'a photo', '2025-06')
        self.sync_dates()
        plan = core.plan_sort(self.cfg)
        plan.update(excluded=[], excluded_kinds=[])
        return plan

    def keys(self, plan, **f):
        return [m['id'] for m in server.matching(plan, self.cfg, **f)]

    def apply(self, plan):
        return core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))

    def test_the_type_filter_takes_several_types_whatever_their_case(self):
        plan = self.plan()
        self.assertEqual(sorted(m['src'] for m in server.matching(plan, self.cfg, types=['png', 'MOV'])),
                         ['_inbox/loose/IMG_1.MOV', '_inbox/loose/Screenshot 1.png', '_inbox/loose/Screenshot 2.PNG'])

    def test_png_files_go_to_a_new_folder_with_their_sidecar_and_the_rest_is_sorted_as_before(self):
        plan = self.plan()
        self.assertEqual(core.send_to_folder(self.cfg, plan, self.keys(plan, types=['png']), 'keep/screenshots'), 3)
        self.assertEqual(plan['stats']['kinds'], {'folder': 3, 'sorted': 3})
        self.apply(plan)
        self.assertEqual(self.tree(), ['keep/screenshots/Screenshot 1.png', 'keep/screenshots/Screenshot 2.PNG',
                                       'keep/screenshots/Screenshot 2.PNG.xmp', 'library/2025/06/IMG_1.HEIC',
                                       'library/2025/06/IMG_1.MOV', 'library/2025/06/IMG_2.JPG'])

    def test_undo_puts_them_back_in_the_inbox(self):
        plan = self.plan()
        before = self.tree()
        core.send_to_folder(self.cfg, plan, self.keys(plan, types=['png']), 'screenshots')
        core.undo_run(self.cfg, self.apply(plan))
        self.assertEqual(self.tree(), before)

    def test_a_name_that_is_taken_gets_a_number_and_a_live_photo_keeps_one_name(self):
        self.put('mine/IMG_1.MOV', 'something else')
        self.put('mine/Screenshot 1.png', 'an older shot')
        plan = self.plan()
        core.send_to_folder(self.cfg, plan, self.keys(plan), 'mine')
        self.apply(plan)
        self.assertEqual(self.tree(), ['mine/IMG_1.MOV', 'mine/IMG_1_1.HEIC', 'mine/IMG_1_1.MOV', 'mine/IMG_2.JPG',
                                       'mine/Screenshot 1.png', 'mine/Screenshot 1_1.png', 'mine/Screenshot 2.PNG',
                                       'mine/Screenshot 2.PNG.xmp'])

    def test_one_half_of_a_live_photo_takes_the_other_and_an_event_being_merged_does_not_go_whole(self):
        self.put('library/2025/06/Trip/IMG_9.JPG', 'already there', '2025-06')
        for name, body in (('IMG_3.HEIC', 'still'), ('IMG_3.MOV', 'clip'), ('IMG_4.JPG', 'another'), ('film.MOV', 'a film')):
            self.put(f'_inbox/events/Trip/{name}', body, '2025-06')
        plan = self.plan()
        core.send_to_folder(self.cfg, plan, self.keys(plan, types=['mov']), 'clips')
        self.apply(plan)
        self.assertEqual([p for p in self.tree() if not p.startswith('library/2025/06/IMG') and 'Screenshot' not in p],
                         ['clips/IMG_1.HEIC', 'clips/IMG_1.MOV', 'clips/IMG_3.HEIC', 'clips/IMG_3.MOV', 'clips/film.MOV',
                          'library/2025/06/Trip/IMG_4.JPG', 'library/2025/06/Trip/IMG_9.JPG'])

    def test_the_folder_browser_lists_what_is_inside_a_folder_and_hides_the_inbox_and_system_folders(self):
        for rel in ('keep/receipts/a.jpg', 'keep/Shots/b.jpg', 'keep/.hidden/c.jpg', 'keep/@eaDir/d.jpg', 'library/2025/e.jpg',
                    '_inbox/loose/f.jpg', 'keep/loose.jpg'):
            self.put(rel, rel)
        self.assertEqual(core.subfolders(self.cfg), ['keep', 'library'])
        self.assertEqual(core.subfolders(self.cfg, 'keep'), ['receipts', 'Shots'])
        self.assertEqual(core.subfolders(self.cfg, 'not/there'), [])
        with self.assertRaises(ValueError):
            core.subfolders(self.cfg, '../..')

    def test_back_to_the_sorters_choice_restores_the_plan(self):
        plan = self.plan()
        before = json.dumps(plan, sort_keys=True)
        keys = self.keys(plan, types=['png'])
        core.send_to_folder(self.cfg, plan, keys, 'screenshots')
        self.assertEqual(core.send_to_folder(self.cfg, plan, self.keys(plan, types=['png']), ''), 3)
        self.assertEqual(json.dumps(plan, sort_keys=True), before)

    def test_sending_twice_remembers_the_sorters_first_choice(self):
        plan = self.plan()
        before = json.dumps(plan, sort_keys=True)
        for folder in ('one', 'two'):
            core.send_to_folder(self.cfg, plan, self.keys(plan, types=['png']), folder)
        self.assertEqual({m['dst'].split('/')[0] for m in plan['moves'] if m['kind'] == 'folder'}, {'two'})
        core.send_to_folder(self.cfg, plan, self.keys(plan), '')
        self.assertEqual(json.dumps(plan, sort_keys=True), before)

    def test_the_inbox_a_hidden_folder_and_a_way_out_of_the_media_folder_are_refused(self):
        plan = self.plan()
        for bad in ('', '  ', '_inbox/loose/x', '../elsewhere', 'a/../../b', '.hidden', 'a//b', '/'):
            with self.assertRaises(ValueError, msg=bad):
                core.own_folder(bad)
        self.assertEqual(core.own_folder(' /keep/shots/ '), 'keep/shots')
        with self.assertRaises(ValueError):
            core.send_to_folder(self.cfg, plan, self.keys(plan), '../out')
        self.assertFalse(any('planned' in m for m in plan['moves']))


class FamilyFolder(OwnFolder):
    """The family's shared folder, mounted at _family: a place to send photos, or a copy of them."""

    def setUp(self):
        super().setUp()
        (self.root / core.FAMILY).mkdir()
        real = os.rename

        def across_mount(src, dst):   # like the real mount: no rename into or out of _family
            fam = str(self.root / core.FAMILY)
            if (str(src).startswith(fam)) != (str(dst).startswith(fam)):
                raise OSError(18, 'Invalid cross-device link')
            return real(src, dst)
        patcher = mock.patch('os.rename', across_mount)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_folder_browser_lists_what_is_inside_a_folder_and_hides_the_inbox_and_system_folders(self):
        self.put('_family/2024_04_Pakistan/a.jpg', 'x')
        self.assertEqual(core.subfolders(self.cfg), ['_family'])
        self.assertEqual(core.subfolders(self.cfg, '_family'), ['2024_04_Pakistan'])

    def test_sent_to_the_family_folder_the_file_is_copied_across_the_mount_and_removed_here(self):
        plan = self.plan()
        before = self.tree()
        core.send_to_folder(self.cfg, plan, self.keys(plan, types=['heic']), '_family/2025_06_Trip')
        run = self.apply(plan)
        self.assertEqual([m['status'] for m in run['moves']].count('error'), 0)
        self.assertIn('_family/2025_06_Trip/IMG_1.HEIC', self.tree())
        self.assertIn('_family/2025_06_Trip/IMG_1.MOV', self.tree())
        self.assertNotIn('_inbox/loose/IMG_1.HEIC', self.tree())
        self.assertEqual((self.root / '_family/2025_06_Trip/IMG_1.MOV').read_text(), 'clip')
        core.undo_run(self.cfg, run)
        self.assertEqual(self.tree(), before)
        self.assertTrue((self.root / core.FAMILY).is_dir())

    def test_copy_there_too_keeps_the_sorters_place_and_adds_a_copy_of_both_halves(self):
        plan = self.plan()
        self.assertEqual(core.send_to_folder(self.cfg, plan, self.keys(plan, types=['heic']), '_family/2025_06_Trip', copy=True), 2)
        self.assertEqual(plan['stats']['kinds'].get('folder'), None)
        self.apply(plan)
        tree = self.tree()
        for name, body in (('IMG_1.HEIC', 'still'), ('IMG_1.MOV', 'clip')):
            self.assertIn(f'library/2025/06/{name}', tree)
            self.assertEqual((self.root / f'_family/2025_06_Trip/{name}').read_text(), body)

    def test_a_copy_keeps_its_time_but_takes_the_family_folders_permissions_not_the_originals(self):
        plan = self.plan()
        src = self.root / '_inbox/loose/IMG_2.JPG'
        src.chmod(0o600)
        os.utime(src, (1_600_000_000, 1_600_000_000))
        core.send_to_folder(self.cfg, plan, self.keys(plan, types=['jpg']), '_family/Trip', copy=True)
        self.apply(plan)
        copy = self.root / '_family/Trip/IMG_2.JPG'
        self.assertEqual(int(copy.stat().st_mtime), 1_600_000_000)
        fresh = self.root / '_family/fresh'
        fresh.write_text('')
        self.assertEqual(copy.stat().st_mode & 0o777, fresh.stat().st_mode & 0o777)
        self.assertNotEqual(copy.stat().st_mode & 0o777, 0o600)

    def test_undo_removes_the_copy_and_puts_the_original_back(self):
        plan = self.plan()
        before = self.tree()
        core.send_to_folder(self.cfg, plan, self.keys(plan, types=['jpg']), '_family/Trip', copy=True)
        core.undo_run(self.cfg, self.apply(plan))
        self.assertEqual(self.tree(), before)

    def test_undo_leaves_a_copy_someone_has_changed_since(self):
        plan = self.plan()
        core.send_to_folder(self.cfg, plan, self.keys(plan, types=['jpg']), '_family/Trip', copy=True)
        run = self.apply(plan)
        (self.root / '_family/Trip/IMG_2.JPG').write_text('edited by the family')
        result = core.undo_run(self.cfg, run)
        self.assertEqual((self.root / '_family/Trip/IMG_2.JPG').read_text(), 'edited by the family')
        self.assertIn('_inbox/loose/IMG_2.JPG', self.tree())
        self.assertTrue(any(s['path'] == '_family/Trip/IMG_2.JPG' for s in result['skipped']))

    def test_back_to_the_sorters_choice_drops_the_copy(self):
        plan = self.plan()
        before = json.dumps(plan, sort_keys=True)
        core.send_to_folder(self.cfg, plan, self.keys(plan, types=['jpg']), '_family/Trip', copy=True)
        self.assertEqual(core.send_to_folder(self.cfg, plan, self.keys(plan, types=['jpg']), ''), 1)
        self.assertEqual(json.dumps(plan, sort_keys=True), before)

    def test_a_copy_is_not_made_over_a_file_already_there(self):
        self.put('_family/Trip/IMG_2.JPG', 'the family copy')
        plan = self.plan()
        core.send_to_folder(self.cfg, plan, self.keys(plan, types=['jpg']), '_family/Trip', copy=True)
        self.assertEqual([m['also'] for m in plan['moves'] if m.get('also')], ['_family/Trip/IMG_2_1.JPG'])

    def test_a_photo_in_both_folders_is_on_purpose_not_a_duplicate(self):
        self.put('library/2025/06/IMG_7.JPG', 'same bytes', '2025-06')
        self.put('_family/Trip/IMG_7.JPG', 'same bytes')
        (self.root / '_family/Empty on purpose').mkdir()
        plan = core.plan_duplicates(self.cfg)
        self.assertEqual((plan['groups'], plan['stats']['both']), ([], 1))
        self.sort()
        self.assertTrue((self.root / '_family/Empty on purpose').is_dir())

    def test_extra_family_copies_are_filed_in_the_family_folder_and_undone(self):
        self.put('_family/2024_04_Pakistan/IMG_1.JPG', 'same')
        self.put('_family/2024_05_Party/IMG_1 (1).JPG', 'same')
        before = self.tree()
        plan = core.plan_duplicates(self.cfg)
        plan.update(excluded=[], excluded_kinds=[])
        self.assertEqual(plan['groups'][0]['keep'], '_family/2024_04_Pakistan/IMG_1.JPG')   # the clean name
        moves = core.selected_moves(plan, self.cfg)
        self.assertEqual([m['dst'] for m in moves], ['_family/_duplicates/2024_04_Pakistan/IMG_1 (1).JPG'])
        run = self.apply_dupes(moves)
        self.assertIn('_family/_duplicates/2024_04_Pakistan/IMG_1 (1).JPG', self.tree())
        core.undo_run(self.cfg, run)
        self.assertEqual(self.tree(), before)

    def test_trashing_a_family_copy_crosses_the_mount_and_is_undone(self):
        self.put('_family/Trip/IMG_4.JPG', 'same')
        self.put('_family/Trip/IMG_4_1.JPG', 'same')
        before = self.tree()
        plan = core.plan_duplicates(self.cfg)
        plan.update(excluded=[], excluded_kinds=[], mode='trash')
        run = self.apply_dupes(core.selected_moves(plan, self.cfg))
        self.assertIn('_trash/_family/Trip/IMG_4_1.JPG', self.tree())
        core.undo_run(self.cfg, run)
        self.assertEqual(self.tree(), before)

    def test_a_group_never_mixes_the_two_sides(self):
        self.put('library/2025/06/IMG_2.JPG', 'same', '2025-06')
        self.put('_inbox/loose/IMG_2.JPG', 'same')
        self.put('_family/Trip/IMG_2.JPG', 'same')
        self.put('_family/Trip/again/IMG_2.JPG', 'same')
        plan = core.plan_duplicates(self.cfg)
        plan.update(excluded=[], excluded_kinds=[])
        self.assertEqual(sorted(g['files'] for g in plan['groups']),
                         [['_family/Trip/IMG_2.JPG', '_family/Trip/again/IMG_2.JPG'],
                          ['library/2025/06/IMG_2.JPG', '_inbox/loose/IMG_2.JPG']])
        self.assertEqual(plan['stats']['both'], 1)
        self.apply_dupes(core.selected_moves(plan, self.cfg))
        self.assertEqual(sorted(t for t in self.tree() if 'IMG_2' in t),
                         ['_duplicates/2025/06/IMG_2.JPG', '_family/Trip/IMG_2.JPG',
                          '_family/_duplicates/Trip/IMG_2.JPG', 'library/2025/06/IMG_2.JPG'])

    def test_a_copy_already_in_the_family_duplicates_is_not_the_one_kept(self):
        self.put('_family/_duplicates/Trip/IMG_3.JPG', 'same')
        self.put('_family/Trip/IMG_3.JPG', 'same')
        plan = core.plan_duplicates(self.cfg)
        plan.update(excluded=[], excluded_kinds=[])
        self.assertEqual(plan['groups'][0]['keep'], '_family/Trip/IMG_3.JPG')
        self.assertEqual(core.selected_moves(plan, self.cfg), [])   # already filed beside it

    def test_family_groups_have_their_own_filter(self):
        self.put('_family/A/x.jpg', 'f')
        self.put('_family/B/x.jpg', 'f')
        self.put('old/y.jpg', 'o')
        self.put('backup/y.jpg', 'o')
        plan = core.plan_duplicates(self.cfg)
        self.assertEqual(server.scope_counts(plan, self.cfg), {'all': 2, 'library': 0, 'outside': 1, 'multi': 0, 'family': 1})
        self.assertEqual([g['files'][0] for g in server.matching_groups(plan, '', 'family', self.cfg)], ['_family/A/x.jpg'])

    def apply_dupes(self, moves):
        run = core.apply_moves(self.cfg, moves)
        self.assertEqual([m['status'] for m in run['moves']].count('error'), 0)
        return run


class Unchanged(Library):
    def test_lone_files_are_sorted_each_by_its_own_date(self):
        self.put('_inbox/loose/IMG_1.JPG', 'a', '2025-06')
        self.put('_inbox/loose/IMG_2.MOV', 'b', '2025-07')
        self.put('_inbox/loose/undated.JPG', 'c')
        self.sort()
        self.assertEqual(self.tree(), ['_no_date/_inbox/loose/undated.JPG',
                                       'library/2025/06/IMG_1.JPG', 'library/2025/07/IMG_2.MOV'])

    def test_a_single_name_clash_still_gets_a_suffix(self):
        self.put('library/2025/06/IMG_1.JPG', 'old', '2025-06')
        self.put('_inbox/loose/IMG_1.JPG', 'new', '2025-06')
        self.sort()
        self.assertEqual(self.tree(), ['library/2025/06/IMG_1.JPG', 'library/2025/06/IMG_1_1.JPG'])

    def test_two_copies_in_one_inbox_become_one_photo_and_one_duplicate(self):
        self.put('_inbox/loose/a/IMG_1.JPG', 'same', '2025-06')
        self.put('_inbox/loose/b/IMG_1.JPG', 'same', '2025-06')
        self.sort()
        self.assertEqual(self.tree(), ['_duplicates/2025/06/IMG_1.JPG', 'library/2025/06/IMG_1.JPG'])

    def test_an_event_moves_whole_into_its_main_month(self):
        for i in range(3):
            self.put(f'_inbox/events/Beach/IMG_{i}.JPG', f'p{i}', '2025-07')
        self.put('_inbox/events/Beach/IMG_9.JPG', 'stray', '2025-08')
        self.sort()
        self.assertEqual(len([t for t in self.tree() if t.startswith('library/2025/07/Beach/')]), 4)

    def test_an_event_that_started_the_month_before_goes_there(self):
        for i in range(3):
            self.put(f'_inbox/events/Trip/A{i}.JPG', f'a{i}', '2025-06')
        for i in range(4):
            self.put(f'_inbox/events/Trip/B{i}.JPG', f'b{i}', '2025-07')
        self.sort()
        self.assertTrue(all(t.startswith('library/2025/06/Trip/') for t in self.tree()))

    def test_a_folder_dropped_in_loose_is_flattened_into_the_recording_month(self):
        self.put('_inbox/loose/uploaded-folder/photo.jpg', 'example photo', '2026-09')
        self.sort()
        self.assertEqual(self.tree(), ['library/2026/09/photo.jpg'])

    def test_a_named_event_stays_grouped_and_uses_recording_dates(self):
        self.put('_inbox/events/Trip/a.jpg', 'photo a', '2026-09')
        self.put('_inbox/events/Trip/b.jpg', 'photo b', '2026-09')
        self.sort()
        self.assertEqual(self.tree(), ['library/2026/09/Trip/a.jpg', 'library/2026/09/Trip/b.jpg'])

    def test_planning_changes_nothing(self):
        self.put('_inbox/loose/IMG_1.HEIC', 'a', '2025-06')
        self.put('_inbox/loose/IMG_1.MOV', 'b', '2025-06')
        self.sync_dates()
        before = self.tree()
        plan = core.plan_sort(self.cfg)
        self.assertEqual(self.tree(), before)
        self.assertEqual(plan['stats']['moves'], 2)
        self.assertEqual(plan['stats']['pairs'], 1)


class ApplyAndUndo(Library):
    def test_unticked_moves_are_not_made(self):
        self.put('_inbox/loose/IMG_1.JPG', 'a', '2025-06')
        self.put('_inbox/loose/IMG_2.JPG', 'b', '2025-06')
        self.sync_dates()
        plan = core.plan_sort(self.cfg)
        skip = next(m for m in plan['moves'] if m['src'].endswith('IMG_2.JPG'))
        plan.update(excluded=[f'm{skip["id"]}'], excluded_kinds=[])
        core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        self.assertEqual(self.tree(), ['_inbox/loose/IMG_2.JPG', 'library/2025/06/IMG_1.JPG'])

    def test_a_whole_kind_can_be_unticked(self):
        self.put('_inbox/loose/IMG_1.JPG', 'a', '2025-06')
        self.put('_inbox/loose/undated.JPG', 'b')
        self.sync_dates()
        plan = core.plan_sort(self.cfg)
        plan.update(excluded=[], excluded_kinds=['no date'])
        core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        self.assertEqual(self.tree(), ['_inbox/loose/undated.JPG', 'library/2025/06/IMG_1.JPG'])

    def test_apply_does_what_the_plan_says_and_skips_what_changed_since(self):
        self.put('_inbox/loose/IMG_1.JPG', 'a', '2025-06')
        self.put('_inbox/loose/IMG_2.JPG', 'b', '2025-06')
        self.sync_dates()
        plan = core.plan_sort(self.cfg)
        (self.root / '_inbox/loose/IMG_1.JPG').unlink()                  # gone since the plan
        self.put('library/2025/06/IMG_2.JPG', 'someone else got there')   # destination taken since
        run = core.apply_moves(self.cfg, plan['moves'])
        self.assertEqual(sorted(m['status'] for m in run['moves']), ['skipped', 'skipped'])
        self.assertEqual(self.tree(), ['_inbox/loose/IMG_2.JPG', 'library/2025/06/IMG_2.JPG'])

    def test_nothing_is_ever_overwritten(self):
        self.put('_inbox/loose/IMG_1.JPG', 'new', '2025-06')
        self.sync_dates()
        plan = core.plan_sort(self.cfg)
        victim = self.put(plan['moves'][0]['dst'], 'precious')
        core.apply_moves(self.cfg, plan['moves'])
        self.assertEqual(victim.read_text(), 'precious')

    def test_undo_puts_everything_back_and_removes_the_folders_it_made(self):
        self.put('_inbox/loose/IMG_1.HEIC', 'a', '2025-06')
        self.put('_inbox/loose/IMG_1.MOV', 'b', '2025-06')
        self.put('_inbox/events/Beach/IMG_2.JPG', 'c', '2025-07')
        before = self.tree()
        _, run = self.sort()
        self.assertNotEqual(self.tree(), before)
        result = core.undo_run(self.cfg, run)
        self.assertEqual(self.tree(), before)
        self.assertEqual(result['restored'], 3)
        self.assertFalse((self.root / 'library/2025').exists())

    def test_undo_leaves_alone_what_has_since_changed(self):
        self.put('_inbox/loose/IMG_1.JPG', 'a', '2025-06')
        _, run = self.sort()
        (self.root / 'library/2025/06/IMG_1.JPG').unlink()
        result = core.undo_run(self.cfg, run)
        self.assertEqual(result['restored'], 0)
        self.assertEqual(len(result['skipped']), 1)

    def test_paths_outside_the_media_folder_are_refused(self):
        with self.assertRaises(ValueError):
            self.cfg.abs('../etc/passwd')


class Duplicates(Library):
    def plan(self):
        plan = core.plan_duplicates(self.cfg)
        plan.update(excluded=[], excluded_kinds=[])
        return plan

    def test_the_copy_in_an_event_is_kept_over_a_loose_one(self):
        self.put('library/2025/06/IMG_1.JPG', 'same')
        self.put('library/2025/06/Trip/IMG_1.JPG', 'same')
        plan = self.plan()
        self.assertEqual(plan['groups'][0]['keep'], 'library/2025/06/Trip/IMG_1.JPG')

    def test_the_keeper_can_be_changed_and_the_others_are_filed_beside_it(self):
        self.put('library/2025/06/A/IMG_1.JPG', 'same')
        self.put('library/2025/06/B/IMG_1.JPG', 'same')
        plan = self.plan()
        plan['groups'][0]['keep'] = 'library/2025/06/B/IMG_1.JPG'
        moves = core.selected_moves(plan, self.cfg)
        self.assertEqual([(m['src'], m['dst']) for m in moves],
                         [('library/2025/06/A/IMG_1.JPG', '_duplicates/2025/06/B/IMG_1.JPG')])

    def test_applying_never_removes_a_file_it_only_moves_it(self):
        self.put('library/2025/06/A/IMG_1.JPG', 'same')
        self.put('library/2025/06/B/IMG_1.JPG', 'same')
        plan = self.plan()
        core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        self.assertEqual(len(self.tree()), 2)
        self.assertTrue(any(t.startswith('_duplicates/') for t in self.tree()))

    def test_a_half_is_left_alone_when_its_partner_is_kept(self):
        self.put('library/2025/06/A/IMG_1.HEIC', 'same still')
        self.put('library/2025/06/A/IMG_1.MOV', 'clip A')
        self.put('library/2025/06/B/IMG_1.HEIC', 'same still')
        self.put('library/2025/06/B/IMG_1.MOV', 'a different clip')
        plan = self.plan()
        moves, protected = core.duplicate_moves(self.cfg, plan)
        self.assertEqual(moves, [])
        self.assertEqual(len(protected), 1)

    def test_both_halves_marked_no_are_filed_together(self):
        for d in ('A', 'B'):
            self.put(f'library/2025/06/{d}/IMG_1.HEIC', 'same still')
            self.put(f'library/2025/06/{d}/IMG_1.MOV', 'same clip')
        plan = self.plan()
        self.assertEqual(len(plan['groups']), 2)
        moves = core.selected_moves(plan, self.cfg)
        self.assertEqual(len(moves), 2)
        self.assertEqual({Path(m['dst']).stem for m in moves}, {'IMG_1'})

    def test_a_group_can_be_left_alone(self):
        self.put('library/2025/06/A/IMG_1.JPG', 'same')
        self.put('library/2025/06/B/IMG_1.JPG', 'same')
        plan = self.plan()
        plan['excluded'] = [plan['groups'][0]['id']]
        self.assertEqual(core.selected_moves(plan, self.cfg), [])

    def test_unrelated_sidecars_that_happen_to_match_are_not_duplicates(self):
        self.put('library/2025/06/IMG_1.JPG.xmp', 'same')
        self.put('library/2025/06/IMG_2.JPG.xmp', 'same')
        self.assertEqual(self.plan()['groups'], [])


class TrashingDuplicates(Library):
    """The Duplicates 'Move to _trash' mode: the extra copies are moved to _trash, never deleted."""

    def plan(self, mode='trash'):
        plan = core.plan_duplicates(self.cfg)
        plan.update(excluded=[], excluded_kinds=[], mode=mode)
        return plan

    def test_trashing_moves_only_the_extra_copies_and_keeps_the_best_one(self):
        self.put('library/2025/06/Trip/IMG_1.JPG', 'same')
        self.put('library/2025/06/IMG_1.JPG', 'same')
        self.put('_duplicates/2025/06/IMG_1.JPG', 'same')
        self.put('library/2025/06/other.JPG', 'different')
        run = core.apply_moves(self.cfg, core.selected_moves(self.plan(), self.cfg))
        self.assertEqual(self.tree(), ['_trash/_duplicates/2025/06/IMG_1.JPG', '_trash/library/2025/06/IMG_1.JPG',
                                       'library/2025/06/Trip/IMG_1.JPG', 'library/2025/06/other.JPG'])
        self.assertEqual([m['status'] for m in run['moves']], ['moved', 'moved'])
        self.assertTrue(all(m['keep'] == 'library/2025/06/Trip/IMG_1.JPG' for m in run['moves'] if m.get('keep')))

    def test_an_older_plan_that_said_delete_now_means_trash(self):
        self.put('library/2025/06/A/IMG_1.JPG', 'same')
        self.put('library/2025/06/B/IMG_1.JPG', 'same')
        core.apply_moves(self.cfg, core.selected_moves(self.plan('delete'), self.cfg))
        self.assertEqual(self.tree(), ['_trash/library/2025/06/B/IMG_1.JPG', 'library/2025/06/A/IMG_1.JPG'])

    def test_the_default_mode_still_only_files_them(self):
        self.put('library/2025/06/A/IMG_1.JPG', 'same')
        self.put('library/2025/06/B/IMG_1.JPG', 'same')
        core.apply_moves(self.cfg, core.selected_moves(self.plan('file'), self.cfg))
        self.assertEqual(len(self.tree()), 2)
        self.assertFalse(any(t.startswith('_trash') for t in self.tree()))

    def test_nothing_is_moved_if_the_kept_copy_changed_since_the_scan(self):
        keeper = self.put('library/2025/06/A/IMG_1.JPG', 'same')
        extra = self.put('library/2025/06/B/IMG_1.JPG', 'same')
        plan = self.plan()
        self.assertEqual(plan['groups'][0]['keep'], 'library/2025/06/A/IMG_1.JPG')
        keeper.write_text('edited since the scan')
        run = core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        self.assertEqual(run['moves'][0]['status'], 'skipped')
        self.assertTrue(extra.exists())
        self.assertFalse((self.root / '_trash').exists())

    def test_nothing_is_moved_if_the_kept_copy_is_gone(self):
        keeper = self.put('library/2025/06/A/IMG_1.JPG', 'same')
        extra = self.put('library/2025/06/B/IMG_1.JPG', 'same')
        plan = self.plan()
        keeper.unlink()
        core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        self.assertTrue(extra.exists())

    def test_a_live_photo_half_is_never_moved_while_its_partner_stays(self):
        self.put('library/2025/06/A/IMG_1.HEIC', 'same still')
        self.put('library/2025/06/A/IMG_1.MOV', 'clip A')
        self.put('library/2025/06/B/IMG_1.HEIC', 'same still')
        self.put('library/2025/06/B/IMG_1.MOV', 'a different clip')
        self.assertEqual(core.selected_moves(self.plan(), self.cfg), [])

    def test_undo_puts_trashed_copies_back(self):
        self.put('library/2025/06/A/IMG_1.JPG', 'same')
        self.put('library/2025/06/B/IMG_1.JPG', 'same')
        run = core.apply_moves(self.cfg, core.selected_moves(self.plan(), self.cfg))
        result = core.undo_run(self.cfg, run)
        self.assertEqual((result['restored'], result['not_restorable']), (1, 0))
        self.assertEqual(self.tree(), ['library/2025/06/A/IMG_1.JPG', 'library/2025/06/B/IMG_1.JPG'])

    def test_whatever_is_in_trash_is_not_found_as_a_duplicate_again(self):
        self.put('library/2025/06/A/IMG_1.JPG', 'same')
        self.put('_trash/library/2025/06/B/IMG_1.JPG', 'same')
        self.assertEqual(core.plan_duplicates(self.cfg)['groups'], [])

    def test_the_api_only_offers_file_and_trash_for_duplicates_and_trashing_needs_no_typed_word(self):
        self.put('library/2025/06/A/IMG_1.JPG', 'same')
        self.put('library/2025/06/B/IMG_1.JPG', 'same')
        app = server.App(self.cfg)
        app.route('POST', '/api/plans', {}, {'kind': 'duplicates'})
        for _ in range(200):
            job = app.jobs.status()
            if job['state'] != 'running':
                break
            time.sleep(0.02)
        pid = job['result']['plan']
        self.assertEqual(app.route('PATCH', f'/api/plans/{pid}', {}, {'mode': 'nonsense'})[0], 400)
        self.assertEqual(app.route('PATCH', f'/api/plans/{pid}', {}, {'mode': 'delete'})[0], 400)    # no way to delete from here any more
        app.route('PATCH', f'/api/plans/{pid}', {}, {'mode': 'trash'})
        self.assertEqual(app.route('GET', f'/api/plans/{pid}', {}, {})[1]['mode'], 'trash')
        self.assertEqual(app.route('POST', f'/api/plans/{pid}/apply', {}, {})[0], 202)
        for _ in range(200):
            if app.jobs.status()['state'] != 'running':
                break
            time.sleep(0.02)
        self.assertEqual(self.tree(), ['_trash/library/2025/06/B/IMG_1.JPG', 'library/2025/06/A/IMG_1.JPG'])


class ImmichBase(Library):
    PREFIX = '/mnt/mahir-personal/'

    def asset(self, id_, rel, content='', **extra):
        return {'id': id_, 'originalPath': self.PREFIX + rel, 'originalFileName': os.path.basename(rel), 'isTrashed': True,
                'type': 'IMAGE', 'checksum': sha1b64(content), **extra}

    def connect(self, assets, **kw):
        self.fake = FakeImmich(assets, **kw)
        self.addCleanup(self.fake.stop)
        return immich.Immich(self.fake.url, 'k3y')

    def plan(self, assets, mode='file', **kw):
        plan = core.plan_immich(self.cfg, self.connect(assets, **kw))
        plan.update(excluded=[], excluded_kinds=[], mode=mode)
        return plan


class ImmichTrash(ImmichBase):
    def test_each_trashed_asset_is_found_in_the_library_or_reported_missing_or_outside(self):
        self.put('library/2025/06/a.jpg', 'A')
        plan = self.plan([self.asset('1', 'library/2025/06/a.jpg', 'A'),
                          self.asset('2', 'library/2025/06/gone.jpg', 'x'),
                          {**self.asset('3', 'x'), 'originalPath': '/data/upload/abc/def.jpg'}])
        by = {i['id']: i for i in plan['items']}
        self.assertEqual((by['1']['status'], by['1']['rel'], by['1']['size']), ('file', 'library/2025/06/a.jpg', 1))
        self.assertEqual((by['2']['status'], by['3']['status']), ('missing', 'outside'))
        self.assertEqual(plan['stats']['kinds'], {'file': 1, 'missing': 1, 'outside': 1})

    def test_only_assets_immich_says_are_trashed_are_listed(self):
        self.put('library/2025/06/a.jpg', 'A')
        self.put('library/2025/06/b.jpg', 'B')
        plan = self.plan([self.asset('1', 'library/2025/06/a.jpg', 'A'),
                          self.asset('2', 'library/2025/06/b.jpg', 'B', isTrashed=False)])
        self.assertEqual([i['id'] for i in plan['items']], ['1'])

    def test_an_older_immich_that_rejects_the_current_search_is_still_read(self):
        self.put('library/2025/06/a.jpg', 'A')
        plan = self.plan([self.asset('1', 'library/2025/06/a.jpg', 'A')], legacy=True)
        self.assertEqual(len(plan['items']), 1)
        bodies = [c[2] for c in self.fake.calls if c[1] == '/api/search/metadata']
        self.assertIn('filter', bodies[0])
        self.assertTrue(bodies[1]['withDeleted'])                  # the trash, read the older way
        self.assertIn('filter', bodies[-1])                        # what is staying cannot be asked: pairing is by name

    def test_every_page_of_the_trash_is_read_and_the_key_is_sent(self):
        self.fake = FakeImmich([self.asset(str(i), f'library/2025/06/p{i}.jpg') for i in range(7)])
        self.addCleanup(self.fake.stop)
        client = immich.Immich(self.fake.url, 'k3y')
        old, immich.PAGE = immich.PAGE, 3
        try:
            self.assertEqual(len(client.trashed()), 7)
        finally:
            immich.PAGE = old
        self.assertTrue(all(c[3] == 'k3y' for c in self.fake.calls))

    def test_a_wrong_key_is_a_clear_error_not_an_empty_trash(self):
        self.fake = FakeImmich([], key='right')
        self.addCleanup(self.fake.stop)
        with self.assertRaises(immich.ImmichError) as ctx:
            immich.Immich(self.fake.url, 'wrong').trashed()
        self.assertIn('401', str(ctx.exception))

    def test_a_live_photo_clip_comes_with_its_still_whichever_way_it_is_linked(self):
        self.put('library/2025/06/IMG_1.HEIC', 'still1')
        self.put('library/2025/06/IMG_1.MOV', 'clip1')
        self.put('library/2025/06/IMG_2.HEIC', 'still2')
        self.put('library/2025/06/IMG_2.MOV', 'clip2')
        plan = self.plan([
            self.asset('s1', 'library/2025/06/IMG_1.HEIC', 'still1', livePhotoVideoId='c1'),
            self.asset('c1', 'library/2025/06/IMG_1.MOV', 'clip1', type='VIDEO'),     # linked by Immich
            self.asset('s2', 'library/2025/06/IMG_2.HEIC', 'still2')])                  # found by name
        self.assertEqual([i['id'] for i in plan['items']], ['s1', 's2'])
        self.assertEqual([i['clip']['rel'] for i in plan['items']], ['library/2025/06/IMG_1.MOV', 'library/2025/06/IMG_2.MOV'])
        self.assertEqual(plan['stats']['live'], 2)

    def test_a_clip_immich_hid_behind_its_still_is_not_in_the_trash_but_still_comes_with_it(self):
        self.put('library/2025/06/IMG_6093.JPG', 'still')
        self.put('library/2025/06/IMG_0239.MP4', 'clip')     # another name, another extension: only Immich knows
        plan = self.plan([
            self.asset('s1', 'library/2025/06/IMG_6093.JPG', 'still', livePhotoVideoId='c1'),
            self.asset('c1', 'library/2025/06/IMG_0239.MP4', 'clip', type='VIDEO', isTrashed=False)])
        self.assertEqual(plan['items'][0]['clip']['rel'], 'library/2025/06/IMG_0239.MP4')
        core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        self.assertEqual(self.tree(), ['_trash/library/2025/06/IMG_0239.MP4', '_trash/library/2025/06/IMG_6093.JPG'])

    def test_a_clip_a_kept_photo_plays_in_immich_stays(self):
        self.put('library/2025/06/IMG_1 (1).jpeg', 'copy')
        self.put('library/2025/06/IMG_1 (1)_1.jpeg', 'kept')
        self.put('library/2025/06/IMG_1 (1).MOV', 'clip')
        plan = self.plan([
            self.asset('s1', 'library/2025/06/IMG_1 (1).jpeg', 'copy'),                    # trashed; the clip has its name
            self.asset('s2', 'library/2025/06/IMG_1 (1)_1.jpeg', 'kept', isTrashed=False, livePhotoVideoId='c1'),
            self.asset('c1', 'library/2025/06/IMG_1 (1).MOV', 'clip', type='VIDEO', isTrashed=False)])
        item = plan['items'][0]
        self.assertIsNone(item['clip'])
        self.assertEqual(item['clip_kept'], {'rel': 'library/2025/06/IMG_1 (1).MOV', 'by': 'library/2025/06/IMG_1 (1)_1.jpeg'})
        self.assertEqual(plan['stats']['live'], 0)
        core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        self.assertEqual(self.tree(), ['_trash/library/2025/06/IMG_1 (1).jpeg', 'library/2025/06/IMG_1 (1).MOV', 'library/2025/06/IMG_1 (1)_1.jpeg'])

    def test_a_clip_stays_when_a_kept_photo_has_its_name_even_if_immich_linked_the_trashed_copy(self):
        self.put('library/2025/06/IMG_1.jpeg', 'copy')
        self.put('library/2025/06/IMG_1.HEIC', 'kept')
        self.put('library/2025/06/IMG_1.MOV', 'clip')
        plan = self.plan([
            self.asset('s1', 'library/2025/06/IMG_1.jpeg', 'copy', livePhotoVideoId='c1'),
            self.asset('s2', 'library/2025/06/IMG_1.HEIC', 'kept', isTrashed=False),
            self.asset('c1', 'library/2025/06/IMG_1.MOV', 'clip', type='VIDEO', isTrashed=False)])
        self.assertEqual(plan['items'][0]['clip_kept'], {'rel': 'library/2025/06/IMG_1.MOV', 'by': 'library/2025/06/IMG_1.HEIC'})
        core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        self.assertEqual(self.tree(), ['_trash/library/2025/06/IMG_1.jpeg', 'library/2025/06/IMG_1.HEIC', 'library/2025/06/IMG_1.MOV'])

    def test_both_copies_trashed_takes_the_clip_too(self):
        self.put('library/2025/06/IMG_1.jpeg', 'copy')
        self.put('library/2025/06/IMG_1.HEIC', 'orig')
        self.put('library/2025/06/IMG_1.MOV', 'clip')
        plan = self.plan([
            self.asset('s1', 'library/2025/06/IMG_1.jpeg', 'copy'),
            self.asset('s2', 'library/2025/06/IMG_1.HEIC', 'orig', livePhotoVideoId='c1'),
            self.asset('c1', 'library/2025/06/IMG_1.MOV', 'clip', type='VIDEO', isTrashed=False)])
        core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        self.assertEqual([t for t in self.tree() if not t.startswith('_trash/')], [])

    def test_removing_files_moves_them_aside_and_undo_puts_them_back(self):
        self.put('library/2025/06/IMG_1.HEIC', 'still1')
        self.put('library/2025/06/IMG_1.MOV', 'clip1')
        before = self.tree()
        plan = self.plan([self.asset('s1', 'library/2025/06/IMG_1.HEIC', 'still1', livePhotoVideoId='c1'),
                          self.asset('c1', 'library/2025/06/IMG_1.MOV', 'clip1', type='VIDEO')])
        run = core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        self.assertEqual(self.tree(), ['_trash/library/2025/06/IMG_1.HEIC', '_trash/library/2025/06/IMG_1.MOV'])
        self.assertEqual(core.undo_run(self.cfg, run)['restored'], 2)
        self.assertEqual(self.tree(), before)

    def test_deleting_removes_the_still_and_its_clip_for_good(self):
        self.put('library/2025/06/IMG_1.HEIC', 'still1')
        self.put('library/2025/06/IMG_1.MOV', 'clip1')
        plan = self.plan([self.asset('s1', 'library/2025/06/IMG_1.HEIC', 'still1', livePhotoVideoId='c1'),
                          self.asset('c1', 'library/2025/06/IMG_1.MOV', 'clip1', type='VIDEO')], mode='delete')
        run = core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        self.assertEqual(self.tree(), [])
        self.assertEqual(sorted(m['status'] for m in run['moves']), ['deleted', 'deleted'])
        self.assertEqual(core.undo_run(self.cfg, run)['not_restorable'], 2)

    def test_a_file_that_is_no_longer_the_one_immich_trashed_is_not_deleted(self):
        path = self.put('library/2025/06/a.jpg', 'what immich trashed')
        plan = self.plan([self.asset('1', 'library/2025/06/a.jpg', 'what immich trashed')], mode='delete')
        path.write_text('a different photo now at the same path')
        run = core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        self.assertEqual(run['moves'][0]['status'], 'skipped')
        self.assertTrue(path.exists())

    def test_a_symlink_is_never_followed_or_deleted(self):
        target = self.put('elsewhere/real.jpg', 'precious')
        link = self.root / 'library/2025/06/a.jpg'
        link.parent.mkdir(parents=True)
        link.symlink_to(target)
        plan = self.plan([self.asset('1', 'library/2025/06/a.jpg', 'precious')], mode='delete')
        self.assertEqual(plan['items'][0]['status'], 'symlink')
        self.assertEqual(core.selected_moves(plan, self.cfg), [])
        self.assertTrue(target.exists())

    def test_a_file_swapped_for_a_symlink_after_the_scan_is_not_deleted(self):
        path = self.put('library/2025/06/a.jpg', 'same bytes')
        target = self.put('elsewhere/real.jpg', 'same bytes')       # identical content: only the link check can stop this
        plan = self.plan([self.asset('1', 'library/2025/06/a.jpg', 'same bytes')], mode='delete')
        path.unlink()
        path.symlink_to(target)
        run = core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        self.assertEqual(run['moves'][0]['status'], 'skipped')
        self.assertTrue(path.is_symlink() and target.exists())

    def test_a_path_that_climbs_out_of_the_media_folder_is_refused(self):
        plan = self.plan([self.asset('1', '../../etc/passwd', 'x')])
        self.assertEqual(plan['items'][0]['status'], 'outside')
        self.assertEqual(core.selected_moves(plan, self.cfg), [])

    def test_unticked_items_are_left_alone(self):
        self.put('library/2025/06/a.jpg', 'A')
        self.put('library/2025/06/b.jpg', 'B')
        plan = self.plan([self.asset('1', 'library/2025/06/a.jpg', 'A'), self.asset('2', 'library/2025/06/b.jpg', 'B')])
        plan['excluded'] = ['immich:2']
        core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        self.assertEqual(self.tree(), ['_trash/library/2025/06/a.jpg', 'library/2025/06/b.jpg'])


class ImmichApi(ImmichBase):
    def setUp(self):
        super().setUp()
        self.put('library/2025/06/a.jpg', 'A')
        self.put('library/2025/06/b.jpg', 'B')
        self.client = self.connect([self.asset('1', 'library/2025/06/a.jpg', 'A'), self.asset('2', 'library/2025/06/b.jpg', 'B'),
                                    self.asset('3', 'library/2025/06/gone.jpg', 'x')])
        self.app = server.App(self.cfg, immich=self.client)

    def run_job(self, body):
        self.app.route('POST', '/api/plans', {}, body)
        for _ in range(300):
            job = self.app.jobs.status()
            if job['state'] != 'running':
                return job
            time.sleep(0.02)
        self.fail('job did not finish')

    def test_the_connection_is_reported_and_a_missing_key_is_not_an_error(self):
        self.assertEqual(self.app.route('GET', '/api/immich', {}, {})[1],
                         {'configured': True, 'connected': True, 'user': 'me@example.com', 'version': 'v3.4.1'})
        self.assertEqual(server.App(self.cfg).route('GET', '/api/immich', {}, {})[1], {'configured': False})
        bad = server.App(self.cfg, immich=immich.Immich(self.fake.url, 'wrong'))
        self.assertFalse(bad.route('GET', '/api/immich', {}, {})[1]['connected'])

    def test_a_key_without_user_read_still_connects(self):
        self.fake.forbidden = {'/api/users/me'}
        info = self.app.route('GET', '/api/immich', {}, {})[1]
        self.assertTrue(info['connected'])
        self.assertEqual(info['user'], '')

    def test_without_immich_a_trash_plan_is_refused_clearly(self):
        with self.assertRaises(ValueError):
            server.App(self.cfg).route('POST', '/api/plans', {}, {'kind': 'immich'})

    def test_review_filter_bulk_untick_and_apply(self):
        job = self.run_job({'kind': 'immich'})
        self.assertEqual(job['state'], 'done', job)
        pid = job['result']['plan']
        _, plan = self.app.route('GET', f'/api/plans/{pid}', {}, {})
        self.assertEqual((plan['items'], plan['selected_items']), (3, 2))
        _, page = self.app.route('GET', f'/api/plans/{pid}/items', {'status': ['missing']}, {})
        self.assertEqual([i['id'] for i in page['items']], ['3'])
        _, page = self.app.route('GET', f'/api/plans/{pid}/items', {'q': ['b.jpg']}, {})
        self.assertEqual([i['id'] for i in page['items']], ['2'])
        self.app.route('PATCH', f'/api/plans/{pid}', {}, {'filter': {'q': 'b.jpg'}, 'selected': False})
        self.assertEqual(self.app.route('GET', f'/api/plans/{pid}', {}, {})[1]['selected_items'], 1)
        self.app.route('PATCH', f'/api/plans/{pid}', {}, {'mode': 'delete'})
        self.assertEqual(self.app.route('POST', f'/api/plans/{pid}/apply', {}, {})[0], 400)   # needs DELETE
        self.assertEqual(self.app.route('POST', f'/api/plans/{pid}/apply', {}, {'confirm': 'DELETE'})[0], 202)
        for _ in range(300):
            if self.app.jobs.status()['state'] != 'running':
                break
            time.sleep(0.02)
        self.assertEqual(self.tree(), ['library/2025/06/b.jpg'])


class BulkDuplicateChoices(Library):
    def setUp(self):
        super().setUp()
        for month in ('05', '06', '07'):    # three groups, each a copy in Trip/ and a copy in Backup/
            self.put(f'library/2025/{month}/Trip/IMG_{month}.JPG', f'photo {month}')
            self.put(f'library/2025/{month}/Backup/IMG_{month}.JPG', f'photo {month}')
        self.put('library/2025/08/Solo/IMG_8.JPG', 'eight')
        self.put('library/2025/08/Other/IMG_8.JPG', 'eight')
        self.app = server.App(self.cfg)
        self.app.route('POST', '/api/plans', {}, {'kind': 'duplicates'})
        for _ in range(300):
            job = self.app.jobs.status()
            if job['state'] != 'running':
                break
            time.sleep(0.02)
        self.pid = job['result']['plan']

    def patch(self, body):
        return self.app.route('PATCH', f'/api/plans/{self.pid}', {}, body)

    def plan(self):
        return self.app.jobs.plan(self.pid)

    def keeps(self):
        return sorted(g['keep'] for g in self.plan()['groups'])

    def test_keep_the_copy_in_a_folder_moves_the_keeper_in_every_group_that_has_one(self):
        self.patch({'keep_reset': {}})
        august_before = [k for k in self.keeps() if '/2025/08/' in k]
        status, res = self.patch({'keep_where': {'contains': '/Backup/'}})
        self.assertEqual((status, res['changed']), (200, 3))
        keeps = self.keeps()
        self.assertEqual([k for k in keeps if '/Backup/' in k], [f'library/2025/0{m}/Backup/IMG_0{m}.JPG' for m in (5, 6, 7)])
        # the August group has no Backup copy: left exactly as it was
        self.assertEqual([k for k in keeps if '/2025/08/' in k], august_before)

    def test_it_only_touches_the_groups_the_search_is_showing(self):
        self.patch({'keep_reset': {}})
        self.patch({'keep_where': {'contains': '/Backup/', 'q': '2025/06'}})
        backups = [k for k in self.keeps() if '/Backup/' in k]
        self.assertEqual(backups, ['library/2025/06/Backup/IMG_06.JPG'])

    def test_reset_puts_the_default_best_copy_back(self):
        default = self.keeps()
        self.patch({'keep_where': {'contains': '/Backup/'}})
        self.assertNotEqual(self.keeps(), default)
        self.patch({'keep_reset': {}})
        self.assertEqual(self.keeps(), default)

    def test_a_keep_rule_with_no_folder_is_refused(self):
        self.assertEqual(self.patch({'keep_where': {'contains': '  '}})[0], 400)

    def test_ticking_groups_in_bulk_follows_the_search(self):
        self.patch({'filter': {'q': '2025/0'}, 'selected': False})       # the 05, 06, 07 and 08 groups: all of them
        self.assertEqual(len(self.plan()['excluded']), 4)
        self.patch({'filter': {'q': '2025/06'}, 'selected': True})
        self.assertEqual(len(self.plan()['excluded']), 3)
        _, page = self.app.route('GET', f'/api/plans/{self.pid}/groups', {'q': ['2025/0']}, {})
        self.assertEqual((page['total'], page['selected']), (4, 1))

    def test_the_moves_follow_the_chosen_keepers(self):
        self.patch({'keep_where': {'contains': '/Backup/'}})
        moves = core.selected_moves(self.plan(), self.cfg)
        removed = {m['src'] for m in moves}
        self.assertNotIn('library/2025/06/Backup/IMG_06.JPG', removed)    # the one chosen to keep is not touched
        self.assertIn('library/2025/06/Trip/IMG_06.JPG', removed)         # the other copy is the extra


class Previews(Library):
    """Seeing a photo before anything happens to it."""

    def fake_vips(self):
        """A vipsthumbnail that writes a small JPEG-looking file and records how it was called."""
        tool = self.bin / 'vipsthumbnail'
        tool.write_text('#!/bin/sh\necho "$@" >> "$VIPS_LOG"\n'
                        'for a in "$@"; do case "$a" in *.part.jpg*) out="${a%%[*}";; esac; done\n'
                        'printf "\\377\\330fake-thumb" > "$out"\n')
        tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
        os.environ['VIPS_LOG'] = str(self.tmp / 'vips.log')

    def test_a_heic_is_thumbnailed_once_and_then_served_from_the_cache(self):
        self.fake_vips()
        self.put('library/2025/06/IMG_1[2].HEIC', 'heic bytes')   # a bracket in the name must not reach vips
        first = previews.thumbnail(self.cfg, 'library/2025/06/IMG_1[2].HEIC', 300)
        self.assertTrue(first.startswith(str(self.state / 'thumbs')))
        self.assertEqual(Path(first).read_bytes()[:2], b'\xff\xd8')
        self.assertEqual(previews.thumbnail(self.cfg, 'library/2025/06/IMG_1[2].HEIC', 300), first)
        log = (self.tmp / 'vips.log').read_text().splitlines()
        self.assertEqual(len(log), 1)
        self.assertIn('640x640', log[0])                  # 300 rounds up to a size that is made
        self.assertNotIn('[2]', log[0].split(' -o ')[0])

    def test_a_changed_file_gets_a_fresh_thumbnail(self):
        self.fake_vips()
        p = self.put('a.heic', 'one')
        old = previews.thumbnail(self.cfg, 'a.heic')
        p.write_bytes(b'something else entirely')
        self.assertNotEqual(previews.thumbnail(self.cfg, 'a.heic'), old)

    def test_without_libvips_a_jpeg_is_served_as_it_is_and_a_heic_has_no_preview(self):
        self.put('a.jpg', 'jpeg')
        self.put('b.heic', 'heic')
        self.assertEqual(previews.thumbnail(self.cfg, 'a.jpg'), str(self.root / 'a.jpg'))
        with self.assertRaises(previews.NoPreview):
            previews.thumbnail(self.cfg, 'b.heic')

    def test_videos_and_other_files_and_paths_outside_the_media_folder_are_refused(self):
        self.put('clip.mov', 'v')
        self.put('notes.txt', 't')
        for rel in ('clip.mov', 'notes.txt'):
            with self.assertRaises(previews.NoPreview):
                previews.thumbnail(self.cfg, rel)
        with self.assertRaises(ValueError):
            previews.thumbnail(self.cfg, '../outside.jpg')
        with self.assertRaises(FileNotFoundError):
            previews.thumbnail(self.cfg, 'missing.jpg')

    def test_a_folder_is_shown_by_its_first_photo_not_a_video(self):
        self.put('library/2025/06/Trip/a_clip.mov', 'v')
        self.put('library/2025/06/Trip/b_photo.jpg', 'jpeg')
        self.put('library/2025/06/Only_video/c.mov', 'v')
        self.assertEqual(previews.cover(self.cfg, 'library/2025/06/Trip'), 'library/2025/06/Trip/b_photo.jpg')
        self.assertEqual(previews.thumbnail(self.cfg, 'library/2025/06/Trip'), str(self.root / 'library/2025/06/Trip/b_photo.jpg'))
        with self.assertRaises(previews.NoPreview):
            previews.thumbnail(self.cfg, 'library/2025/06/Only_video')

    def test_identical_and_different_files_are_told_apart_by_content(self):
        self.put('a.jpg', 'same bytes')
        self.put('b.jpg', 'same bytes')
        self.put('c.jpg', 'same size!')
        self.put('d.jpg', 'longer than the others')
        self.assertTrue(previews.same_bytes(self.cfg, 'a.jpg', 'b.jpg'))
        self.assertFalse(previews.same_bytes(self.cfg, 'a.jpg', 'c.jpg'))
        self.assertFalse(previews.same_bytes(self.cfg, 'a.jpg', 'd.jpg'))

    def test_facts_report_size_and_what_exiftool_knows(self):
        self.put('a.jpg', 'twelve bytes', '2025-06')
        self.sync_dates()
        f = previews.facts(self.cfg, 'a.jpg')
        self.assertEqual((f['size'], f['width'], f['camera'], f['taken'], f['video']), (12, 160, 'Demo camera', '2025-06-01 12:00:00', False))


class NoDate(Library):
    def setUp(self):
        super().setUp()
        self.app = server.App(self.cfg)

    def wait(self):
        for _ in range(200):
            job = self.app.jobs.status()
            if job['state'] != 'running':
                return job
            time.sleep(0.02)
        self.fail('the job never finished')

    def test_a_date_in_the_file_name_is_offered_but_a_long_id_is_not(self):
        self.assertEqual(nodate.hint('IMG_20230614_101010.jpg'), '2023-06-14')
        self.assertEqual(nodate.hint('Screenshot 2022-11-03 at 9.41.png'), '2022-11-03')
        self.assertEqual(nodate.hint('176971082174389512.JPG'), '')
        self.assertEqual(nodate.hint('IMG_20231345.jpg'), '')       # month 13
        self.assertEqual(nodate.hint('IMG_20230230.jpg'), '')       # no 30th of February

    def test_the_set_aside_media_is_listed_with_hints_and_other_files_are_not(self):
        self.put('_no_date/_inbox/loose/IMG_20230614.jpg', 'a')
        self.put('_no_date/_inbox/loose/Scans/s1.jpg', 'bb')
        self.put('_no_date/_inbox/loose/notes.txt', 'not media')
        self.put('library/2025/06/dated.jpg', 'c', '2025-06')
        found = {f['name']: f for f in nodate.files(self.cfg)}
        self.assertEqual(sorted(found), ['IMG_20230614.jpg', 's1.jpg'])
        self.assertEqual((found['IMG_20230614.jpg']['hint'], found['s1.jpg']['size']), ('2023-06-14', 2))

    def test_the_date_is_validated_before_anything_is_written(self):
        self.assertEqual(nodate.stamp('2023-06-14', '09:30'), '2023:06:14 09:30:00')
        self.assertEqual(nodate.stamp('2023-06-14', ''), '2023:06:14 12:00:00')
        for bad in (('14/06/2023', '12:00'), ('2023-02-30', '12:00'), ('1950-01-01', '12:00'), ('2023-06-14', '25:00')):
            with self.assertRaises(ValueError):
                nodate.stamp(*bad)

    def test_dating_writes_the_date_then_sends_the_photo_to_the_inbox_where_it_sorts_by_it(self):
        self.put('_no_date/_inbox/loose/a.jpg', 'A')
        self.put('_no_date/_inbox/loose/Scans/b.jpg', 'B')
        self.put('_inbox/loose/b.jpg', 'already here')     # a name clash in the inbox
        self.sync_dates()
        self.app.jobs.start_set_dates(['_no_date/_inbox/loose/a.jpg', '_no_date/_inbox/loose/Scans/b.jpg'], '2023-06-14', '10:00')
        job = self.wait()
        self.assertEqual(job['state'], 'done', job)
        self.assertEqual(job['result']['failed'], [])
        self.assertEqual(self.tree(), ['_inbox/loose/a.jpg', '_inbox/loose/b.jpg', '_inbox/loose/b_1.jpg'])
        written = json.loads((self.tmp / 'dates.json').read_text())
        self.assertEqual(written['_no_date/_inbox/loose/a.jpg'], '2023:06:14 10:00:00')       # the whole moment, as ExifTool stores it
        # the stand-in keeps dates by path, a real file carries its date along: follow the moves
        self.dates.update({'_inbox/loose/a.jpg': written['_no_date/_inbox/loose/a.jpg'],
                           '_inbox/loose/b_1.jpg': written['_no_date/_inbox/loose/Scans/b.jpg']})
        # the next inbox sort files them by the date that was written
        plan, _ = self.sort()
        self.assertEqual(sorted(m['dst'] for m in plan['moves'] if m['src'].endswith(('a.jpg', 'b_1.jpg'))),
                         ['library/2023/06/a.jpg', 'library/2023/06/b_1.jpg'])
        # and the run is in History, with the moves undoable
        run = self.app.jobs.runs()[-1]
        self.assertEqual((run['kind'], run['counts']['moved']), ('set-date', 2))

    def test_a_file_that_cannot_hold_a_date_stays_put_and_is_reported(self):
        self.put('_no_date/_inbox/loose/ok.jpg', 'A')
        self.put('_no_date/_inbox/loose/anim.gif', 'G')
        self.sync_dates()
        os.environ['FAKE_CANNOT_WRITE'] = '.gif'
        self.app.jobs.start_set_dates(['_no_date/_inbox/loose/ok.jpg', '_no_date/_inbox/loose/anim.gif'], '2023-06-14')
        job = self.wait()
        self.assertEqual(job['state'], 'done', job)
        self.assertEqual([f['src'] for f in job['result']['failed']], ['_no_date/_inbox/loose/anim.gif'])
        self.assertIn('cannot hold a date', job['result']['failed'][0]['note'])
        self.assertEqual(self.tree(), ['_inbox/loose/ok.jpg', '_no_date/_inbox/loose/anim.gif'])

    def test_a_time_after_the_date_in_a_name_is_read_but_a_bare_date_has_none(self):
        self.assertEqual(nodate.hint_time('2018-06-03_17-15-00_000.jpeg'), '17:15:00')
        self.assertEqual(nodate.hint_time('IMG_20230614_093015.jpg'), '09:30:15')
        self.assertEqual(nodate.hint_time('Screenshot 2022-11-03 at 9.41.png'), '')
        self.assertEqual(nodate.hint_time('IMG_20230614.jpg'), '')
        self.assertEqual(nodate.hint_time('20230614_2540.jpg'), '')
        self.assertEqual(nodate.stamp('2018-06-03', '17:15:09'), '2018:06:03 17:15:09')

    def test_every_file_can_be_dated_from_its_own_name_in_one_go(self):
        self.put('_no_date/_inbox/loose/2018-06-03_17-15-00_000.jpg', 'A')
        self.put('_no_date/_inbox/loose/Takeout/IMG_20230614.jpg', 'B')
        self.put('_no_date/_inbox/loose/IMG_0001.jpg', 'C')                 # nothing in the name
        self.put('_no_date/_inbox/loose/IMG_19501212.jpg', 'D')              # a year no photo has
        self.sync_dates()
        rels = ['_no_date/_inbox/loose/2018-06-03_17-15-00_000.jpg', '_no_date/_inbox/loose/Takeout/IMG_20230614.jpg',
                '_no_date/_inbox/loose/IMG_0001.jpg', '_no_date/_inbox/loose/IMG_19501212.jpg']
        self.app.jobs.start_set_dates(rels, '', '09:00', by_name=True)
        job = self.wait()
        self.assertEqual(job['state'], 'done', job)
        written = json.loads((self.tmp / 'dates.json').read_text())
        self.assertEqual(written[rels[0]], '2018:06:03 17:15:00')              # the time in the name
        self.assertEqual(written[rels[1]], '2023:06:14 09:00:00')             # none in the name: the time given
        failed = {f['src']: f['note'] for f in job['result']['failed']}
        self.assertEqual(sorted(failed), sorted(rels[2:]))
        self.assertIn('no date in the file name', failed[rels[2]])
        self.assertEqual(self.tree(), ['_inbox/loose/2018-06-03_17-15-00_000.jpg', '_inbox/loose/IMG_20230614.jpg',
                                       '_no_date/_inbox/loose/IMG_0001.jpg', '_no_date/_inbox/loose/IMG_19501212.jpg'])
        run = self.app.jobs.run(self.app.jobs.runs()[-1]['id'])
        self.assertTrue(run['dated_by_name'])
        self.assertEqual(sorted(m['note'] for m in run['moves'] if m['status'] == 'moved'), ['date set to 2018-06-03 17:15:00', 'date set to 2023-06-14 09:00:00'])

    def test_dating_from_names_needs_at_least_one_name_with_a_date(self):
        self.put('_no_date/_inbox/loose/IMG_0001.jpg', 'C')
        with self.assertRaises(ValueError):
            self.app.jobs.start_set_dates(['_no_date/_inbox/loose/IMG_0001.jpg'], '', '', by_name=True)
        self.assertIsNone(self.app.jobs.status())

    def test_a_jpeg_named_cr2_gets_its_real_name_so_it_can_hold_a_date(self):
        self.put('_no_date/_inbox/loose/2021-09-24_14-20-10_000.cr2', 'J')
        self.put('_no_date/_inbox/loose/2021-09-24_14-20-11_000.cr2', 'K')
        self.put('_no_date/_inbox/loose/2021-09-24_14-20-11_000.jpg', 'taken')     # its real name is already used here
        self.sync_dates()
        os.environ['FAKE_REALLY_JPEG'] = '.cr2'
        self.addCleanup(os.environ.pop, 'FAKE_REALLY_JPEG', None)
        rels = ['_no_date/_inbox/loose/2021-09-24_14-20-10_000.cr2', '_no_date/_inbox/loose/2021-09-24_14-20-11_000.cr2']
        self.app.jobs.start_set_dates(rels, '', '', by_name=True)
        job = self.wait()
        self.assertEqual(job['state'], 'done', job)
        self.assertEqual([f['src'] for f in job['result']['failed']], [rels[1]])       # the one that cannot be renamed stays and is reported
        self.assertIn('looks more like', job['result']['failed'][0]['note'])
        self.assertEqual(self.tree(), ['_inbox/loose/2021-09-24_14-20-10_000.jpg', '_no_date/_inbox/loose/2021-09-24_14-20-11_000.cr2',
                                       '_no_date/_inbox/loose/2021-09-24_14-20-11_000.jpg'])
        run = self.app.jobs.run(self.app.jobs.runs()[-1]['id'])
        moved = [m for m in run['moves'] if m['status'] == 'moved'][0]
        self.assertIn('date set to 2021-09-24 14:20:10', moved['note'])
        self.assertIn('named 2021-09-24_14-20-10_000.cr2 but is really a JPG', moved['note'])

    def test_only_files_set_aside_for_having_no_date_can_be_dated(self):
        self.put('library/2025/06/dated.jpg', 'x', '2025-06')
        self.put('_inbox/loose/new.jpg', 'y')
        for rel in ('library/2025/06/dated.jpg', '_inbox/loose/new.jpg', '../etc/passwd'):
            with self.assertRaises(ValueError):
                self.app.jobs.start_set_dates([rel], '2023-06-14')
        with self.assertRaises(ValueError):
            self.app.jobs.start_set_dates([], '2023-06-14')
        self.assertIsNone(self.app.jobs.status())     # nothing was started


class TrashNoDate(Library):
    def setUp(self):
        super().setUp()
        self.app = server.App(self.cfg)

    def wait(self):
        for _ in range(200):
            job = self.app.jobs.status()
            if job['state'] != 'running':
                return job
            time.sleep(0.02)
        self.fail('the job never finished')

    def test_undated_photos_can_be_moved_to_trash_and_put_back(self):
        self.put('_no_date/_inbox/loose/Takeout/a.jpg', 'A')
        self.put('_no_date/_inbox/loose/b.jpg', 'B')
        self.put('_no_date/_inbox/loose/keep.jpg', 'K')
        self.app.jobs.start_trash_nodate(['_no_date/_inbox/loose/Takeout/a.jpg', '_no_date/_inbox/loose/b.jpg'])
        job = self.wait()
        self.assertEqual((job['state'], job['result']['failed']), ('done', []), job)
        self.assertEqual(self.tree(), ['_no_date/_inbox/loose/keep.jpg', '_trash/_no_date/_inbox/loose/Takeout/a.jpg', '_trash/_no_date/_inbox/loose/b.jpg'])
        run = self.app.jobs.run(self.app.jobs.runs()[-1]['id'])
        self.assertEqual(run['kind'], 'trash')
        core.undo_run(self.cfg, run)
        self.assertEqual(self.tree(), ['_no_date/_inbox/loose/Takeout/a.jpg', '_no_date/_inbox/loose/b.jpg', '_no_date/_inbox/loose/keep.jpg'])

    def test_only_files_set_aside_for_having_no_date_can_be_trashed_this_way(self):
        self.put('library/2025/06/dated.jpg', 'x', '2025-06')
        for rel in ('library/2025/06/dated.jpg', '../etc/passwd'):
            with self.assertRaises(ValueError):
                self.app.jobs.start_trash_nodate([rel])
        with self.assertRaises(ValueError):
            self.app.jobs.start_trash_nodate([])
        self.assertIsNone(self.app.jobs.status())

    def test_a_second_photo_with_the_same_path_in_trash_is_not_overwritten(self):
        self.put('_no_date/_inbox/loose/a.jpg', 'new one')
        self.put('_trash/_no_date/_inbox/loose/a.jpg', 'an older one')
        self.app.jobs.start_trash_nodate(['_no_date/_inbox/loose/a.jpg'])
        self.wait()
        self.assertEqual(self.tree(), ['_trash/_no_date/_inbox/loose/a.jpg', '_trash/_no_date/_inbox/loose/a_1.jpg'])


class UnzipInbox(Library):
    """Zips dropped in the inbox are unpacked beside themselves, checked, moved to _trash, then scanned as usual."""

    def setUp(self):
        super().setUp()
        self.app = server.App(self.cfg)

    def zip(self, rel, members, age=3600):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(p, 'w') as z:
            for name, data in members.items():
                z.writestr(name, data)
        old = time.time() - age
        os.utime(p, (old, old))
        return p

    def scan(self):
        self.sync_dates()
        self.app.jobs.start_plan('sort')
        for _ in range(300):
            job = self.app.jobs.status()
            if job['state'] != 'running':
                break
            time.sleep(0.02)
        self.assertEqual(job['state'], 'done', job)
        return self.app.jobs.plan(job['result']['plan'])

    def test_a_zip_is_unpacked_beside_itself_checked_put_in_trash_and_its_photos_are_in_the_scan(self):
        self.zip('_inbox/loose/takeout.zip', {'Takeout/Google Photos/Photos from 2022/a.jpg': 'A', 'Takeout/b.json': '{}'})
        self.dates['_inbox/loose/Takeout/Google Photos/Photos from 2022/a.jpg'] = '2022-05'
        plan = self.scan()
        self.assertEqual(self.tree(), ['_inbox/loose/Takeout/Google Photos/Photos from 2022/a.jpg', '_inbox/loose/Takeout/b.json', '_trash/_inbox/loose/takeout.zip'])
        self.assertEqual([m['dst'] for m in plan['moves']], ['library/2022/05/a.jpg'])         # and the scan went on as usual
        self.assertTrue(plan['unzipped'][0]['trashed'])
        self.assertIn('Unpacked 1 zip file (2 files)', plan['notes'][0])

    def test_what_a_zip_unpacks_can_be_opened_even_when_the_share_makes_new_files_mode_000(self):
        # The NAS share's ACLs give anything root creates mode 000, which Finder could not open.
        self.zip('_inbox/loose/takeout.zip', {'Takeout/Photos/a.jpg': 'A', 'Takeout/Photos/a.jpg.json': '{}'})
        real = unzip.unpack
        def born_000(*a, **k):
            old = os.umask(0o777)
            try:
                return real(*a, **k)
            finally:
                os.umask(old)
        unzip.unpack = born_000
        try:
            self.scan()
        finally:
            unzip.unpack = real
        for rel in ('_inbox/loose/Takeout/Photos/a.jpg', '_inbox/loose/Takeout/Photos/a.jpg.json'):
            self.assertEqual(stat.S_IMODE((self.root / rel).stat().st_mode), 0o666, rel)
        for rel in ('_inbox/loose/Takeout', '_inbox/loose/Takeout/Photos', '_trash/_inbox/loose'):
            self.assertEqual(stat.S_IMODE((self.root / rel).stat().st_mode), 0o700, rel)

    def test_a_zip_in_an_event_folder_opens_inside_that_event(self):
        self.zip('_inbox/events/2022_10_Trip/pics.zip', {'one.jpg': 'A', 'sub/two.jpg': 'B'})
        self.scan()
        self.assertEqual(self.tree(), ['_inbox/events/2022_10_Trip/one.jpg', '_inbox/events/2022_10_Trip/sub/two.jpg', '_trash/_inbox/events/2022_10_Trip/pics.zip'])

    def test_a_different_file_already_there_is_never_overwritten(self):
        self.put('_inbox/loose/memories/memories.html', 'the old one')
        self.put('_inbox/loose/memories/same.jpg', 'same bytes')
        self.zip('_inbox/loose/mydata.zip', {'memories/memories.html': 'the new one', 'memories/same.jpg': 'same bytes'})
        plan = self.scan()
        self.assertEqual((self.root / '_inbox/loose/memories/memories.html').read_text(), 'the old one')
        self.assertEqual((self.root / '_inbox/loose/memories/memories (1).html').read_text(), 'the new one')
        self.assertFalse((self.root / '_inbox/loose/memories/same (1).jpg').exists())          # identical: counted as unpacked
        self.assertTrue(plan['unzipped'][0]['trashed'])
        self.assertFalse((self.root / '_inbox/loose/mydata.zip').exists())
        self.assertTrue((self.root / '_trash/_inbox/loose/mydata.zip').exists())      # moved, not deleted

    def test_a_zip_that_cannot_be_read_is_kept_and_reported(self):
        bad = self.put('_inbox/loose/broken.zip', b'PK\x03\x04 this is not a zip')
        old = time.time() - 3600
        os.utime(bad, (old, old))
        plan = self.scan()
        self.assertTrue(bad.exists())
        self.assertFalse(plan['unzipped'][0]['trashed'])
        self.assertTrue(any(n.startswith('Kept broken.zip:') for n in plan['notes']))

    def test_a_zip_still_being_copied_in_is_left_for_a_later_scan(self):
        zp = self.zip('_inbox/loose/fresh.zip', {'a.jpg': 'A'}, age=5)
        plan = self.scan()
        self.assertTrue(zp.exists())
        self.assertEqual(self.tree(), ['_inbox/loose/fresh.zip'])
        self.assertIn('still be copying', plan['unzipped'][0]['note'])

    def test_a_zip_with_a_path_that_leaves_its_folder_is_not_unpacked(self):
        zp = self.zip('_inbox/loose/evil.zip', {'../escaped.jpg': 'X', 'ok.jpg': 'A'})
        self.scan()
        self.assertTrue(zp.exists())
        self.assertEqual(self.tree(), ['_inbox/loose/evil.zip'])

    def test_a_zip_whose_files_do_not_check_out_is_kept_and_what_it_wrote_is_removed(self):
        zp = self.zip('_inbox/loose/pics.zip', {'a.jpg': 'A', 'b.jpg': 'B'})
        real = unzip._same
        unzip._same = lambda path, info: False if path.endswith('b.jpg') else real(path, info)
        self.addCleanup(setattr, unzip, '_same', real)
        plan = self.scan()
        self.assertTrue(zp.exists())
        self.assertEqual(self.tree(), ['_inbox/loose/a.jpg', '_inbox/loose/pics.zip'])
        self.assertIn('did not match', plan['unzipped'][0]['note'])

    def test_a_scan_with_no_zips_has_nothing_to_report(self):
        self.put('_inbox/loose/a.jpg', 'A', '2025-06')
        plan = self.scan()
        self.assertNotIn('unzipped', plan)

    def test_macos_litter_in_a_zip_is_not_unpacked_and_does_not_stop_the_zip_being_trashed(self):
        self.zip('_inbox/loose/mac.zip', {'a.jpg': 'A', '__MACOSX/._a.jpg': 'x', 'sub/.DS_Store': 'y'})
        self.scan()
        self.assertEqual(self.tree(), ['_inbox/loose/a.jpg', '_trash/_inbox/loose/mac.zip'])


class PreviewRoutes(Library):
    """The picture routes, over real HTTP: they return bytes, honour Range, and stay in the media folder."""

    def setUp(self):
        super().setUp()
        import http.client
        from http.server import ThreadingHTTPServer
        self.put('a.jpg', 'JPEGBYTES')
        self.put('clip.mov', '0123456789')
        self.put('notes.txt', 'secret')
        self.srv = ThreadingHTTPServer(('127.0.0.1', 0), server.handler(server.App(self.cfg)))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.http = http.client

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def request(self, method, path, body=None, headers=None):
        c = self.http.HTTPConnection('127.0.0.1', self.srv.server_port)
        try:
            c.request(method, path, body=body, headers=headers or {})
            r = c.getresponse()
            return r.status, dict(r.getheaders()), r.read()
        finally:
            c.close()

    def get(self, path, headers=None):
        return self.request('GET', path, headers=headers)

    def test_browse_inbox_refreshes_nested_files_and_filters_before_paginating(self):
        self.put('_inbox/phone/A.JPG', 'A')
        self.put('_inbox/phone/a.MOV', 'video')
        self.put('_inbox/.photo-jobs-uploads/private.jpg', 'part')
        url = '/api/browse?path=_inbox&q=a&type=jpg&limit=1'
        page = json.loads(self.get(url)[2])
        self.assertEqual([row['name'] for row in page['folders']], [])
        self.assertEqual([row['path'] for row in page['files']], ['_inbox/phone/A.JPG'])
        self.put('_inbox/phone/Another.jpg', 'image')
        page = json.loads(self.get(url + '&refresh=1&offset=1')[2])
        self.assertEqual((page['total'], len(page['files'])), (2, 1))

    def test_upload_stages_chunks_then_publishes_without_overwriting(self):
        batch = uuid.uuid4().hex
        url = f'/api/upload?batch={batch}&name=phone.jpg'
        folder = f'_inbox/loose/Upload {batch}'
        self.assertEqual(self.request('PUT', url + '&size=4&offset=0', b'ab')[0], 200)
        self.assertFalse((self.root / folder).exists())
        self.assertEqual(core.loose_files(self.cfg), [])
        self.assertEqual(self.request('PUT', url + '&size=4&offset=3', b'd')[0], 400)
        status, _, body = self.request('PUT', url + '&size=4&offset=2', b'cd')
        self.assertEqual((status, json.loads(body)['path']), (201, folder + '/phone.jpg'))
        self.assertEqual(self.request('PUT', url + '&size=2&offset=0', b'xx')[0], 409)
        self.assertEqual((self.root / folder / 'phone.jpg').read_bytes(), b'abcd')

    def test_cancelled_upload_is_hidden_and_never_published(self):
        url = f'/api/upload?batch={uuid.uuid4().hex}&name=phone.jpg'
        self.assertEqual(self.request('PUT', url + '&size=4&offset=0', b'ab')[0], 200)
        self.assertEqual(self.request('DELETE', url)[0], 200)
        self.assertEqual(self.get('/api/browse?path=_inbox/.photo-jobs-uploads')[0], 400)
        self.assertEqual(list((self.root / '_inbox/.photo-jobs-uploads').iterdir()), [])
        self.assertEqual(core.loose_files(self.cfg), [])

    def test_a_preview_is_an_image_that_the_browser_may_cache(self):
        status, headers, body = self.get('/api/preview?path=a.jpg&w=240')
        self.assertEqual((status, body), (200, b'JPEGBYTES'))
        self.assertTrue(headers['Content-Type'].startswith('image/jpeg'))
        self.assertIn('max-age', headers['Cache-Control'])

    def test_a_video_can_be_read_in_ranges_so_it_can_seek(self):
        status, headers, body = self.get('/api/file?path=clip.mov', {'Range': 'bytes=2-5'})
        self.assertEqual((status, body, headers['Content-Range']), (206, b'2345', 'bytes 2-5/10'))
        self.assertEqual(self.get('/api/file?path=clip.mov', {'Range': 'bytes=-3'})[2], b'789')
        self.assertEqual(self.get('/api/file?path=clip.mov', {'Range': 'bytes=4-'})[2], b'456789')
        self.assertEqual(self.get('/api/file?path=clip.mov', {'Range': 'bytes=50-'})[0], 416)
        self.assertEqual(self.get('/api/file?path=clip.mov')[2], b'0123456789')

    def test_a_folder_can_be_previewed_but_never_downloaded(self):
        self.put('Trip/b.jpg', 'FOLDERCOVER')
        self.assertEqual(self.get('/api/preview?path=Trip&w=240')[2], b'FOLDERCOVER')
        self.assertEqual(self.get('/api/file?path=Trip')[0], 400)
        self.assertEqual(self.get('/api/preview?path=..')[0], 400)       # not out of the media folder either

    def test_nothing_outside_the_media_or_that_is_not_a_photo_is_served(self):
        self.assertEqual(self.get('/api/file?path=notes.txt')[0], 400)
        self.assertEqual(self.get('/api/file?path=../state/plans')[0], 400)
        self.assertEqual(self.get('/api/file?path=..%2f..%2fetc%2fpasswd.jpg')[0], 400)
        self.assertEqual(self.get('/api/preview?path=missing.jpg')[0], 404)
        self.assertEqual(self.get('/api/preview?path=clip.mov')[0], 404)      # the fake clip can't be decoded
        self.assertEqual(self.get('/api/info?path=notes.txt')[0], 400)
        self.assertEqual(self.get('/api/same?a=a.jpg&b=notes.txt')[0], 400)


class ActivityLog(Library):
    """What the service did, kept on disk: so a restart, a stop or a failure leaves a trace."""

    def setUp(self):
        super().setUp()
        self.app = server.App(self.cfg)

    def wait(self, app=None):
        app = app or self.app
        for _ in range(300):
            job = app.jobs.status()
            if job['state'] != 'running':
                return job
            time.sleep(0.02)
        self.fail('the job never finished')

    def test_a_finished_scan_is_logged_with_what_it_found_and_that_it_is_not_applied(self):
        self.put('_inbox/loose/a.jpg', 'A', '2025-06')
        self.sync_dates()
        self.app.jobs.start_plan('sort')
        self.wait()
        row = self.app.jobs.activity()[0]
        self.assertEqual((row['kind'], row['state'], row['stats']['moves'], row['applied']), ('plan-sort', 'done', 1, None))
        self.assertTrue(row['finished'] >= row['started'])
        # it survives a restart: a new service reads the same log
        again = server.App(self.cfg)
        self.assertEqual(again.jobs.activity()[0]['id'], row['id'])

    def test_a_job_that_a_restart_cut_short_is_logged_as_interrupted(self):
        gate = threading.Event()
        self.app.jobs.start('plan-duplicates', lambda progress: gate.wait(5))
        restarted = server.App(self.cfg)       # the old service is gone, the new one starts up
        row = restarted.jobs.activity()[0]
        self.assertEqual(row['state'], 'interrupted')
        self.assertIn('restarted', row['error'])
        gate.set()
        self.wait()           # the old service's thread ends before the folder is removed

    def test_a_failing_job_is_logged_with_its_error(self):
        def boom(progress):
            raise RuntimeError('disk on fire')
        self.app.jobs.start('plan-sort', boom)
        self.wait()
        row = self.app.jobs.activity()[0]
        self.assertEqual(row['state'], 'error')
        self.assertIn('disk on fire', row['error'])

    def test_a_scan_can_be_stopped_but_an_apply_cannot(self):
        gate = threading.Event()

        def scan(progress):
            gate.wait(5)
            progress(1, 2, 'next')          # the stop is noticed the next time it reports
        self.app.jobs.start('plan-duplicates', scan)
        self.assertEqual(self.app.route('POST', '/api/job/cancel', {}, {})[0], 200)
        gate.set()
        self.assertEqual(self.wait()['state'], 'cancelled')
        self.app.jobs.start('apply', lambda progress: gate.wait(0.3))
        with self.assertRaises(ValueError):
            self.app.jobs.cancel()
        self.wait()
        with self.assertRaises(ValueError):
            self.app.jobs.cancel()          # nothing is running now

    def test_the_duplicates_found_so_far_are_saved_while_the_scan_runs(self):
        for i in range(3):
            self.put(f'library/2025/06/a{i}.jpg', f'identical-{i}')
            self.put(f'library/2025/07/b{i}.jpg', f'identical-{i}')
        seen = []
        real = core.plan_duplicates

        def spy(cfg, progress=core._noop, checkpoint=None, full=False):
            # ask for a checkpoint after every size bucket, and look at the plan the page would load
            def look(plan):
                job = self.app.jobs.status()
                checkpoint(plan)
                seen.append((self.app.jobs.plan(job['plan'])['partial'], self.app.jobs.plan(job['plan'])['stats']['groups']))
            return real(cfg, progress, look)
        orig_time = time.time
        try:
            core.plan_duplicates = spy
            core.time = type('T', (), {'time': staticmethod(lambda c=iter(range(0, 10000, 10)): next(c))})
            self.app.jobs.start_plan('duplicates')
            job = self.wait()
        finally:
            core.plan_duplicates = real
            core.time = time
        self.assertEqual(job['state'], 'done', job)
        self.assertTrue(seen and all(partial for partial, _ in seen))
        final = self.app.jobs.plan(job['result']['plan'])
        self.assertFalse(final['partial'])
        self.assertEqual(final['stats']['groups'], 3)
        self.assertEqual(self.app.jobs.activity()[0]['stats']['groups'], 3)

    def test_a_new_scan_replaces_the_earlier_unapplied_one_of_its_kind_only(self):
        self.put('_inbox/loose/a.jpg', 'A', '2025-06')
        self.sync_dates()
        ids = []
        for kind in ('sort', 'sort', 'duplicates'):
            self.app.jobs.start_plan(kind)
            ids.append(self.wait()['result']['plan'])
        kept = {p['id'] for p in self.app.jobs.plans()}
        self.assertEqual(kept, {ids[1], ids[2]})               # the first sort scan was replaced, the duplicates scan is its own kind
        applied = self.app.jobs.plan(ids[1])
        applied['applied'] = 'run1'
        self.app.jobs.save_plan(applied)
        self.app.jobs.start_plan('sort')
        newest = self.wait()['result']['plan']
        self.assertEqual({p['id'] for p in self.app.jobs.plans()}, {ids[1], ids[2], newest})   # an applied plan is history, kept

    def test_choices_are_refused_while_their_scan_is_still_running(self):
        gate = threading.Event()
        plan = {'id': 'p1', 'kind': 'duplicates', 'groups': [], 'moves': [], 'excluded': [], 'excluded_kinds': [], 'applied': None}
        self.app.jobs.save_plan(plan)
        self.app.jobs.start('plan-duplicates', lambda progress: gate.wait(5), plan='p1')
        self.assertEqual(self.app.route('PATCH', '/api/plans/p1', {}, {'all': True})[0], 409)
        gate.set()
        self.wait()
        self.assertEqual(self.app.route('PATCH', '/api/plans/p1', {}, {'all': True})[0], 200)


class Restarts(Library):
    """A deploy replaces the service. Scans must come through it: nothing is read twice, and the cut-short scan runs again by itself."""

    def counting_digest(self):
        calls = []
        real = core._digest
        core._digest = lambda path, limit=None: (calls.append((os.path.basename(path), limit)), real(path, limit))[1]
        self.addCleanup(setattr, core, '_digest', real)
        return calls

    def library(self):
        for i in range(4):
            self.put(f'library/2025/06/a{i}.jpg', f'identical-{i}')
            self.put(f'library/2025/07/b{i}.jpg', f'identical-{i}')
        self.put('library/2025/08/lone.jpg', 'x' * 11)

    def test_a_second_scan_reads_no_file_again(self):
        self.library()
        calls = self.counting_digest()
        first = core.plan_duplicates(self.cfg)
        read = len(calls)
        self.assertTrue(read >= 16)       # every candidate was read the first time
        again = core.plan_duplicates(self.cfg)
        self.assertEqual(len(calls), read)   # and not once more
        self.assertEqual(again['groups'], first['groups'])

    def test_a_changed_file_is_read_again_and_judged_by_what_it_is_now(self):
        self.library()
        core.plan_duplicates(self.cfg)
        calls = self.counting_digest()
        p = self.root / 'library/2025/07/b0.jpg'
        p.write_bytes(b'something-else')       # no longer a copy of a0
        os.utime(p, (1, 1))
        plan = core.plan_duplicates(self.cfg)
        self.assertEqual(sorted(n for n, _ in calls), [])            # a different size: not even a candidate
        self.assertEqual(plan['stats']['groups'], 3)
        p.write_bytes(b'identical-0')          # a copy again, same size as before
        os.utime(p, (2, 2))
        calls.clear()
        self.assertEqual(core.plan_duplicates(self.cfg)['stats']['groups'], 4)
        self.assertIn('b0.jpg', [n for n, _ in calls])           # re-read, because its time changed

    def test_moving_a_copy_to_trash_always_reads_the_bytes_and_ignores_the_cache(self):
        self.put('library/2025/06/keep.jpg', 'same bytes')
        self.put('library/2025/07/extra.jpg', 'same bytes')
        core.plan_duplicates(self.cfg)                            # both are now cached as identical
        extra = self.root / 'library/2025/07/extra.jpg'
        st = extra.stat()
        extra.write_bytes(b'DIFFERENT!!')                          # same size, mtime put back: a cache would be fooled
        os.utime(extra, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertIn('no longer identical', core._unlike_keeper(self.cfg, {'src': 'library/2025/07/extra.jpg', 'keep': 'library/2025/06/keep.jpg'}))
        self.assertTrue(extra.exists())

    def test_a_scan_cut_short_by_a_restart_runs_again_on_its_own_and_reuses_what_it_read(self):
        self.library()
        old = server.App(self.cfg)
        calls = self.counting_digest()
        core.plan_duplicates(self.cfg)                            # the work the dead service had done
        read = len(calls)
        gate = threading.Event()
        old.jobs.start('plan-duplicates', lambda progress: gate.wait(5))      # ...and it was still running
        new = server.App(self.cfg)                                # the deploy: a new service, same state folder
        new.jobs.resume_interrupted()
        for _ in range(300):
            if new.jobs.status()['state'] != 'running':
                break
            time.sleep(0.02)
        job = new.jobs.status()
        self.assertEqual((job['kind'], job['state']), ('plan-duplicates', 'done'))
        self.assertEqual(len(calls), read)                        # the resumed scan read nothing again
        self.assertEqual(new.jobs.plan(job['result']['plan'])['stats']['groups'], 4)
        log = {a['id']: a for a in new.jobs.activity()}
        cut = next(a for a in log.values() if a['state'] == 'interrupted')
        self.assertEqual(cut['resumed_by'], job['id'])
        self.assertEqual(log[job['id']]['resumed'], cut['id'])
        gate.set()
        old.jobs.job and time.sleep(0.05)

    def leave_running(self, **job):
        """A job record as a killed service leaves it: still 'running', with no thread behind it."""
        record = {'id': uuid.uuid4().hex[:12], 'state': 'running', 'started': time.time(), 'done': 0, 'total': 0,
                  'message': 'x', 'result': None, 'error': None, **job}
        (self.state / 'jobs').mkdir(exist_ok=True)
        (self.state / 'jobs' / f'{record["id"]}.json').write_text(json.dumps(record))

    def test_an_apply_is_never_restarted_by_itself(self):
        self.leave_running(kind='apply', plan='p1')
        service = server.App(self.cfg)
        service.jobs.resume_interrupted()
        self.assertIsNone(service.jobs.status())
        self.assertEqual(service.jobs.activity()[0]['state'], 'interrupted')

    def test_a_scan_that_was_already_a_resume_is_not_resumed_again_so_a_crash_cannot_loop(self):
        self.leave_running(kind='plan-sort', resumed='earlier')
        service = server.App(self.cfg)
        service.jobs.resume_interrupted()
        self.assertIsNone(service.jobs.status())


class KeepScanAfterApply(Library):
    """Applying part of a scan must not throw the scan away: what is left stays open."""

    def _scan(self, app):
        app.jobs.start_plan('duplicates')
        for _ in range(300):
            if app.jobs.status()['state'] != 'running':
                break
            time.sleep(0.02)
        return app.jobs.status()['result']['plan']

    def _apply(self, app, plan_id):
        app.jobs.start_apply(plan_id)
        for _ in range(300):
            if app.jobs.status()['state'] != 'running':
                break
            time.sleep(0.02)
        self.assertEqual(app.jobs.status()['state'], 'done')

    def test_the_groups_left_unticked_stay_open_after_an_apply(self):
        for i in range(3):
            self.put(f'library/2025/06/a{i}.jpg', f'same-{i}')
            self.put(f'library/2025/07/b{i}.jpg', f'same-{i}')
        app = server.App(self.cfg)
        pid = self._scan(app)
        left = next(g['id'] for g in app.jobs.plan(pid)['groups'])
        app.route('PATCH', f'/api/plans/{pid}', {}, {'groups': [left], 'selected': False})
        self._apply(app, pid)
        plan = app.route('GET', f'/api/plans/{pid}', {}, {})[1]
        self.assertFalse(plan.get('applied'))
        self.assertEqual((plan['stats']['groups'], plan['stats']['extra'], len(plan['runs'])), (1, 1, 1))
        self.assertEqual(plan['preview']['moves'], 0)                    # still unticked
        self.assertEqual(app.route('GET', '/api/plans', {}, {})[1]['plans'][0]['applied'], None)
        app.route('PATCH', f'/api/plans/{pid}', {}, {'groups': [left], 'selected': True})
        self.assertEqual(app.route('GET', f'/api/plans/{pid}', {}, {})[1]['preview']['moves'], 1)
        self._apply(app, pid)                                            # the rest, later, from the same scan
        self.assertTrue(app.jobs.plan(pid)['applied'])

    def test_an_immich_plan_keeps_the_files_not_yet_dealt_with(self):
        item = lambda i, status='file': {'id': str(i), 'status': status, 'rel': f'x/{i}.jpg', 'size': 5, 'clip': None, 'sha1': ''}
        plan = {'kind': 'immich', 'items': [item(1), item(2), item(3, 'missing')], 'excluded': ['immich:1', 'immich:2'],
                'stats': {'assets': 3, 'kinds': {}, 'live': 0, 'bytes': 10}}
        left = core.carry_forward(plan, {'moves': [{'src': 'x/1.jpg', 'status': 'moved'}, {'src': 'x/9.jpg', 'status': 'error'}]})
        self.assertEqual((left, [i['id'] for i in plan['items']], plan['excluded'], plan['stats']['bytes']), (1, ['2', '3'], ['immich:2'], 5))
        self.assertEqual(core.carry_forward(plan, {'moves': [{'src': 'x/2.jpg', 'status': 'deleted'}]}), 0)    # only the missing one is left: nothing to do

    def test_an_apply_takes_its_files_out_of_the_other_open_scans(self):
        """The real bug: the Inbox scan was saved, then a Duplicates apply filed some of the same files
        away, and applying the Inbox scan later skipped them as 'no longer there'."""
        for i in range(3):
            self.put(f'library/2025/06/a{i}.jpg', f'same-{i}')
            self.put(f'_inbox/loose/a{i}.jpg', f'same-{i}')
        app = server.App(self.cfg)
        app.jobs.start_plan('sort')
        for _ in range(300):
            if app.jobs.status()['state'] != 'running':
                break
            time.sleep(0.02)
        sort_id = app.jobs.status()['result']['plan']
        before = len(app.jobs.plan(sort_id)['moves'])
        self.assertEqual(before, 3)
        dup_id = self._scan(app)
        self._apply(app, dup_id)                                     # files the extra copies, some of them from the inbox
        gone = {m['src'] for m in app.jobs.run(app.jobs.status()['result']['run'])['moves'] if m['status'] == 'moved'}
        left = app.jobs.plan(sort_id)
        self.assertTrue(gone, 'the duplicates run moved something')
        self.assertLess(len(left['moves']), before)
        self.assertFalse(any(m['src'] in gone for m in left['moves']))
        self.assertEqual(left['stats']['moves'], len(left['moves']))

    def test_a_full_rescan_reads_every_file_again_and_the_default_does_not(self):
        self.put('library/a.jpg', 'same'); self.put('library/b.jpg', 'same')
        reads = []
        real = core._digest
        core._digest = lambda path, limit=None: (reads.append(path), real(path, limit))[1]
        self.addCleanup(setattr, core, '_digest', real)
        core.plan_duplicates(self.cfg)
        first = len(reads)
        core.plan_duplicates(self.cfg)
        self.assertEqual(len(reads), first)                              # nothing changed: nothing read
        core.plan_duplicates(self.cfg, full=True)
        self.assertGreater(len(reads), first)


class LookInsideEvents(Library):
    """An event can be opened before it is filed: each photo with its date, and a summary by month."""

    def test_an_event_shows_every_photo_its_date_and_what_the_name_says(self):
        for i in range(3):
            self.put(f'_inbox/events/2022_10_Oct_Big_Bend/IMG_{i}.jpg', f'a{i}', '2016-01')
        self.put('_inbox/events/2022_10_Oct_Big_Bend/IMG_9.jpg', 'a9', '2022-10')
        self.put('_inbox/events/2022_10_Oct_Big_Bend/clip.jpg', 'nodate')           # carries no date
        self.sync_dates()
        app = server.App(self.cfg)
        _, page = app.route('GET', '/api/event', {'path': ['_inbox/events/2022_10_Oct_Big_Bend']}, {})
        self.assertEqual((page['total'], page['months'], page['name_says']), (5, {'2016-01': 3, '2022-10': 1, 'none': 1}, '2022-10'))
        self.assertEqual([f['name'] for f in page['files']][-1], 'clip.jpg')          # undated last
        self.assertEqual(page['files'][0]['source'], 'DateTimeOriginal')
        _, only = app.route('GET', '/api/event', {'path': ['_inbox/events/2022_10_Oct_Big_Bend'], 'month': ['2016-01']}, {})
        self.assertEqual((only['matching'], len(only['files'])), (3, 3))
        _, none = app.route('GET', '/api/event', {'path': ['_inbox/events/2022_10_Oct_Big_Bend'], 'month': ['none']}, {})
        self.assertEqual([f['name'] for f in none['files']], ['clip.jpg'])

    def test_only_folders_inside_the_media_folder(self):
        self.put('a.jpg', 'x')
        app = server.App(self.cfg)
        with self.assertRaises(ValueError):
            app.route('GET', '/api/event', {'path': ['a.jpg']}, {})
        with self.assertRaises(ValueError):
            app.route('GET', '/api/event', {'path': ['../..']}, {})


class RunDetails(Library):
    """A run can be opened to see, file by file, what it did."""

    def test_a_run_pages_and_filters_by_what_became_of_each_file(self):
        app = server.App(self.cfg)
        moves = ([{'src': f'a/{i}.jpg', 'dst': f'b/{i}.jpg', 'kind': 'file', 'status': 'moved', 'note': ''} for i in range(250)]
                 + [{'src': 'a/x.jpg', 'dst': '', 'kind': 'delete', 'status': 'deleted', 'note': '', 'keep': 'k.jpg'},
                    {'src': 'a/y.jpg', 'dst': '', 'kind': 'file', 'status': 'skipped', 'note': 'the file is no longer there'}])
        app.jobs._save('runs', {'id': 'r1', 'kind': 'duplicates', 'started': 1.0, 'finished': 2.0, 'moves': moves, 'undone': None})
        _, first = app.route('GET', '/api/runs/r1', {}, {})
        self.assertEqual((len(first['moves']), first['total_moves'], first['counts']), (252, 252, {'moved': 250, 'deleted': 1, 'skipped': 1}))
        _, page = app.route('GET', '/api/runs/r1', {'status': ['moved'], 'offset': ['200'], 'limit': ['100']}, {})
        self.assertEqual((page['matching'], len(page['moves']), page['moves'][0]['src']), (250, 50, 'a/200.jpg'))
        _, one = app.route('GET', '/api/runs/r1', {'status': ['skipped']}, {})
        self.assertEqual([m['note'] for m in one['moves']], ['the file is no longer there'])


class BigPlansOnEveryTab(Library):
    """Ticking a box on any tab must cost about the same with 20,000 rows as with 20: no step may
    redo work per row, and the Immich count must not walk the disk."""

    N = 20000

    def _app(self, plan):
        app = server.App(self.cfg)
        app.jobs.save_plan(plan)
        return app

    def _tick(self, app, plan_id, tick, listing):
        t = time.perf_counter()
        app.route('PATCH', f'/api/plans/{plan_id}', {}, {**tick, 'selected': False})
        app.route('GET', f'/api/plans/{plan_id}', {}, {})
        page = app.route('GET', listing, {'limit': ['1']}, {})[1]
        return time.perf_counter() - t, page

    def test_immich_tick_is_quick_and_does_not_touch_the_disk(self):
        items = [{'id': str(i), 'status': 'file', 'name': f'n{i}', 'immich_path': 'p', 'rel': f'x/{i}.jpg', 'sha1': 'a',
                  'size': 1, 'clip': {'rel': f'x/{i}.mov', 'sha1': 'b', 'size': 1} if i % 2 else None} for i in range(self.N)]
        app = self._app({'id': 'im1', 'kind': 'immich', 'mode': 'file', 'excluded': [], 'excluded_kinds': [], 'notes': [],
                         'moves': [], 'stats': {}, 'items': items})
        real = os.path.isfile
        os.path.isfile = lambda p: self.fail('the count walked the disk')
        self.addCleanup(setattr, os.path, 'isfile', real)
        took, page = self._tick(app, 'im1', {'groups': ['immich:0']}, '/api/plans/im1/items')
        os.path.isfile = real
        self.assertEqual((page['selected'], page['selectable']), (self.N - 1, self.N))
        plan = app.route('GET', '/api/plans/im1', {}, {})[1]
        self.assertEqual((plan['selected_items'], plan['selected']), (self.N - 1, self.N - 1 + self.N // 2))
        self.assertLess(took, 2.0)

    def test_inbox_and_duplicate_ticks_are_quick(self):
        sort = {'id': 's1', 'kind': 'sort', 'excluded': [], 'excluded_kinds': [], 'notes': [], 'left': [],
                'moves': [{'id': i, 'src': f'_inbox/{i}.jpg', 'dst': f'2020/{i}.jpg', 'kind': 'file', 'why': 'w', 'group': f'm{i}'} for i in range(self.N)]}
        took, page = self._tick(self._app(sort), 's1', {'groups': ['m0']}, '/api/plans/s1/moves')
        self.assertEqual(page['selected'], self.N - 1)
        self.assertLess(took, 2.0)
        lib = self.cfg.library
        dup = {'id': 'd1', 'kind': 'duplicates', 'mode': 'file', 'excluded': [], 'excluded_kinds': [], 'moves': [],
               'groups': [{'id': str(i), 'files': [f'{lib}/a/{i}.jpg', f'in/b/{i}.jpg'], 'keep': f'{lib}/a/{i}.jpg'} for i in range(self.N)]}
        took, page = self._tick(self._app(dup), 'd1', {'groups': ['0']}, '/api/plans/d1/groups')
        self.assertEqual(page['selected'], self.N - 1)
        self.assertLess(took, 2.0)


class BigDuplicatePlans(Library):
    """A library's worth of duplicates must load in seconds, and ticking one group must not re-read the disk."""

    def test_bulk_partners_agree_with_looking_one_up_at_a_time(self):
        for name in ('IMG_1.HEIC', 'IMG_1.MOV', 'IMG_2.jpg', 'IMG_3.HEIC', 'IMG_3.JPG', 'IMG_3.MOV', 'img_4.heic', 'IMG_4.MOV', 'lone.jpg'):
            self.put(f'a/{name}', name)
            self.put(f'b/{name}', name)
        paths = [str(p) for p in self.root.rglob('*') if p.is_file()]
        bulk = pairs.partners(paths)
        for p in paths:
            self.assertEqual(bulk.get(p), pairs.partner(p), p)
        self.assertIn(str(self.root / 'a/IMG_4.MOV'), bulk)          # case does not matter
        self.assertNotIn(str(self.root / 'a/IMG_3.MOV'), bulk)       # two stills: ambiguous, so none

    def test_showing_a_plan_reads_the_disk_once_and_a_tick_does_not_read_it_again(self):
        for i in range(3):
            self.put(f'library/2025/06/a{i}.jpg', f'same-{i}')
            self.put(f'library/2025/07/b{i}.jpg', f'same-{i}')
        app = server.App(self.cfg)
        app.jobs.start_plan('duplicates')
        for _ in range(300):
            if app.jobs.status()['state'] != 'running':
                break
            time.sleep(0.02)
        plan_id = app.jobs.status()['result']['plan']
        reads, real = [], core.live_mates
        core.live_mates = lambda cfg, plan: (reads.append(1), real(cfg, plan))[1]
        self.addCleanup(setattr, core, 'live_mates', real)
        before = app.route('GET', f'/api/plans/{plan_id}', {}, {})[1]
        self.assertEqual((before['preview']['moves'], before['selected']), (3, 3))
        app.route('PATCH', f'/api/plans/{plan_id}', {}, {'groups': ['d1'], 'selected': False})
        after = app.route('GET', f'/api/plans/{plan_id}', {}, {})[1]
        self.assertEqual((after['preview']['moves'], after['selected']), (2, 2))    # the tick took effect...
        self.assertEqual(len(reads), 1)                                              # ...without reading the disk again
        # but applying works from the folder as it is then, never from the remembered answer
        reads.clear()
        fresh = core.selected_moves(app.jobs.plan(plan_id), self.cfg)
        self.assertEqual((len(fresh), len(reads)), (2, 1))


class LibraryFirst(Library):
    """A copy in the library is the one kept, and the page can narrow to where the copies are."""

    def setUp(self):
        super().setUp()
        self.app = server.App(self.cfg)
        # one group per case: (files in it)
        self.put('library/2025/06/Trip/in_event.jpg', 'g1')
        self.put('old_upload/2025/06/in_event.jpg', 'g1')                 # outside, a name like a library one
        self.put('library/Unsorted/odd.jpg', 'g2')                        # in the library, but not in YYYY/MM
        self.put('2025/06/odd.jpg', 'g2')                                 # a stray year folder beside the library
        self.put('library/2025/06/a.jpg', 'g3')
        self.put('library/2025/07/a.jpg', 'g3')                           # two in the library
        self.put('old_upload/x.jpg', 'g4')
        self.put('backup/x.jpg', 'g4')                                    # none in the library
        self.plan = core.plan_duplicates(self.cfg)
        self.plan.update(id='p1', excluded=[], excluded_kinds=[], applied=None)
        self.app.jobs.save_plan(self.plan)

    def group(self, member):
        return next(g for g in self.plan['groups'] if member in g['files'])

    def test_the_library_copy_is_the_one_kept_whatever_the_folders_are_called(self):
        self.assertEqual(self.group('library/2025/06/Trip/in_event.jpg')['keep'], 'library/2025/06/Trip/in_event.jpg')
        self.assertEqual(self.group('library/Unsorted/odd.jpg')['keep'], 'library/Unsorted/odd.jpg')   # not beaten by 2025/06/ outside
        self.assertEqual(core.duplicate_scope(self.cfg, ['library/a.jpg', 'x/a.jpg']), 'one')

    def test_groups_can_be_narrowed_to_where_their_copies_are(self):
        def ids(scope):
            return {g['files'][0] for g in server.matching_groups(self.plan, '', scope, self.cfg)}
        self.assertEqual(len(ids('')), 4)
        self.assertEqual(len(ids('library')), 3)                     # at least one copy in the library
        self.assertEqual(ids('outside'), {self.group('old_upload/x.jpg')['files'][0]})
        self.assertEqual(len(ids('multi')), 1)
        counts = server.scope_counts(self.plan, self.cfg)
        self.assertEqual(counts, {'all': 4, 'library': 3, 'outside': 1, 'multi': 1, 'family': 0})

    def test_the_routes_filter_count_and_bulk_edit_by_scope(self):
        got = self.app.route('GET', '/api/plans/p1/groups', {'scope': ['outside']}, {})[1]
        self.assertEqual((got['total'], got['groups'][0]['files'][0] in ('backup/x.jpg', 'old_upload/x.jpg')), (1, True))
        self.assertEqual(self.app.route('GET', '/api/plans/p1', {}, {})[1]['scopes']['library'], 3)
        # un-tick only the groups with a copy in the library
        self.app.route('PATCH', '/api/plans/p1', {}, {'filter': {'scope': 'library'}, 'selected': False})
        self.assertEqual(self.app.route('GET', '/api/plans/p1', {}, {})[1]['selected'], 1)       # only the outside group is still ticked

    def test_reset_keepers_applies_todays_rule_to_a_plan_made_by_an_older_one(self):
        g = self.group('library/2025/06/Trip/in_event.jpg')
        plan = self.app.jobs.plan('p1')
        next(x for x in plan['groups'] if x['id'] == g['id'])['keep'] = 'old_upload/2025/06/in_event.jpg'   # the old rule picked an outside copy
        self.app.jobs.save_plan(plan)
        self.app.route('PATCH', '/api/plans/p1', {}, {'keep_reset': {}})
        again = self.app.jobs.plan('p1')
        self.assertEqual(next(x for x in again['groups'] if x['id'] == g['id'])['keep'], 'library/2025/06/Trip/in_event.jpg')


class FindAndEdit(Library):
    """Search the whole media folder, edit what is inside a photo, copy it from a reference, and undo it."""

    def setUp(self):
        super().setUp()
        self.app = server.App(self.cfg)
        metadata.forget_listing()
        self.put('library/2025/06/Lake/IMG_1.jpg', 'one', '2025:06:14 10:00:00')
        self.put('library/2025/06/Lake/IMG_2.jpg', 'two')
        self.put('library/2025/07/Beach/IMG_3.jpg', 'three')
        self.put('_no_date/_inbox/loose/scan.jpg', 'scan')
        self.put('old_upload/clip.mov', 'video')
        self.put('notes.txt', 'not media')
        self.sync_dates()

    def wait(self):
        for _ in range(300):
            job = self.app.jobs.status()
            if job['state'] != 'running':
                return job
            time.sleep(0.02)
        self.fail('the job never finished')

    def meta(self, rel):
        return metadata.read(self.cfg, [rel])[0]

    def edit(self, rels, **body):
        self.app.jobs.start_meta_edit(rels, body)
        job = self.wait()
        self.assertEqual(job['state'], 'done', job)
        return job

    # -- finding
    def test_search_matches_every_word_in_any_folder_and_pages(self):
        self.assertEqual(metadata.find(self.cfg)['total'], 5)                           # media only, not notes.txt
        self.assertEqual([f['name'] for f in metadata.find(self.cfg, 'lake img')['files']], ['IMG_1.jpg', 'IMG_2.jpg'])
        self.assertEqual(metadata.find(self.cfg, '', 'old_upload')['total'], 1)
        self.assertEqual(metadata.find(self.cfg, '', '', 'video')['total'], 1)
        self.assertEqual(metadata.find(self.cfg, '', '', 'photo')['total'], 4)
        page = metadata.find(self.cfg, '', '', '', 2, 2)
        self.assertEqual((page['total'], len(page['files'])), (5, 2))
        self.assertEqual(metadata.find(self.cfg, 'nothing like this')['total'], 0)

    def test_locations_are_read_from_the_forms_people_copy(self):
        for text in ('30.6280, -96.3344', '30.6280 -96.3344', ' 30.628,-96.3344 '):
            self.assertEqual(metadata.parse_location(text), (30.628, -96.3344))
        for bad in ('nowhere', '30.6', '91, 10', '10, 181'):
            with self.assertRaises(ValueError):
                metadata.parse_location(bad)

    # -- editing
    def test_a_date_a_location_and_a_description_are_written_into_the_file_and_read_back(self):
        self.edit(['library/2025/06/Lake/IMG_2.jpg'], date='2023-06-14', time='09:30', location='30.628, -96.3344', description='At the lake')
        got = self.meta('library/2025/06/Lake/IMG_2.jpg')
        self.assertEqual((got['taken'], got['lat'], got['lon'], got['description']), ('2023-06-14 09:30:00', 30.628, -96.3344, 'At the lake'))

    def test_a_day_only_edit_keeps_each_files_own_time_of_day(self):
        self.edit(['library/2025/06/Lake/IMG_1.jpg'], date='2024-01-02', time='08:15')       # IMG_1 gets a full moment first
        self.edit(['library/2025/06/Lake/IMG_1.jpg', 'library/2025/06/Lake/IMG_2.jpg'], date='2023-06-14', time='17:45', day_only=True)
        self.assertEqual(self.meta('library/2025/06/Lake/IMG_1.jpg')['taken'], '2023-06-14 08:15:00')   # its own time kept
        self.assertEqual(self.meta('library/2025/06/Lake/IMG_2.jpg')['taken'], '2023-06-14 17:45:00')   # had none: the given time

    def test_the_sidecar_is_edited_too_because_immich_trusts_it_over_the_photo(self):
        photo = self.put('library/2025/06/Lake/IMG_5.jpg', 'five')
        self.put('library/2025/06/Lake/IMG_5.jpg.xmp', '<xmp/>')
        self.edit(['library/2025/06/Lake/IMG_5.jpg'], location='10, 20')
        meta = json.loads((self.tmp / 'dates.json.meta').read_text())
        self.assertEqual((meta['library/2025/06/Lake/IMG_5.jpg']['lat'], meta['library/2025/06/Lake/IMG_5.jpg.xmp']['lat']), (10.0, 10.0))

    def test_a_southern_and_western_location_keeps_its_signs(self):
        self.edit(['library/2025/06/Lake/IMG_2.jpg'], location='-33.8688, 151.2093')
        got = self.meta('library/2025/06/Lake/IMG_2.jpg')
        self.assertEqual((got['lat'], got['lon']), (-33.8688, 151.2093))

    def test_a_file_that_cannot_hold_the_change_is_reported_and_left_as_it_was(self):
        self.put('library/2025/06/Lake/anim.gif', 'gif')
        os.environ['FAKE_CANNOT_WRITE'] = '.gif'
        job = self.edit(['library/2025/06/Lake/IMG_2.jpg', 'library/2025/06/Lake/anim.gif'], location='10, 20')
        self.assertEqual([f['src'] for f in job['result']['failed']], ['library/2025/06/Lake/anim.gif'])
        self.assertIsNone(self.meta('library/2025/06/Lake/anim.gif')['lat'])
        self.assertEqual(self.meta('library/2025/06/Lake/IMG_2.jpg')['lat'], 10.0)

    # -- copying from a reference
    def test_location_and_day_can_be_copied_from_a_reference_photo_to_many(self):
        self.edit(['library/2025/06/Lake/IMG_1.jpg'], date='2023-08-09', time='13:20', location='45.5, -122.6')      # the reference
        targets = ['library/2025/06/Lake/IMG_2.jpg', 'library/2025/07/Beach/IMG_3.jpg']
        self.edit(targets, copy_from='library/2025/06/Lake/IMG_1.jpg', copy=['location', 'date'], day_only=True)
        for t in targets:
            got = self.meta(t)
            self.assertEqual((got['lat'], got['lon'], got['taken'][:10]), (45.5, -122.6, '2023-08-09'))
        self.assertEqual(self.meta('library/2025/06/Lake/IMG_1.jpg')['taken'], '2023-08-09 13:20:00')    # the reference is untouched

    def test_copying_something_the_reference_does_not_have_is_refused_before_anything_changes(self):
        with self.assertRaises(ValueError):
            self.app.jobs.start_meta_edit(['library/2025/06/Lake/IMG_2.jpg'], {'copy_from': 'library/2025/07/Beach/IMG_3.jpg', 'copy': ['location']})
        with self.assertRaises(ValueError):
            self.app.jobs.start_meta_edit(['library/2025/06/Lake/IMG_2.jpg'], {})            # nothing to change
        self.assertIsNone(self.app.jobs.status())

    def test_only_photos_and_videos_in_the_media_folder_can_be_edited(self):
        for rels in (['notes.txt'], ['../outside.jpg'], ['missing.jpg'], []):
            with self.assertRaises(ValueError):
                self.app.jobs.start_meta_edit(rels, {'location': '1, 2'})
        with self.assertRaises(ValueError):
            self.app.jobs.start_meta_edit(['library/2025/06/Lake/IMG_2.jpg'], {'location': '1, 2'} | {'date': '2023-02-30'})

    # -- undo
    def test_undo_puts_back_what_the_edit_replaced_including_removing_what_was_not_there(self):
        rel = 'library/2025/06/Lake/IMG_1.jpg'                          # had a date, no location
        before = self.meta(rel)
        job = self.edit([rel], date='2020-01-01', location='1, 2', description='changed')
        self.assertEqual(self.meta(rel)['lat'], 1.0)
        self.app.jobs.start_undo(job['result']['run'])
        self.assertEqual(self.wait()['state'], 'done')
        after = self.meta(rel)
        self.assertEqual((after['taken'][:7], after['lat'], after['description']), (before['taken'][:7], None, ''))
        self.assertTrue(self.app.jobs.run(job['result']['run'])['undone'])

    def test_the_run_is_in_history_as_an_edit_with_its_count(self):
        job = self.edit(['library/2025/06/Lake/IMG_2.jpg', 'library/2025/07/Beach/IMG_3.jpg'], location='1, 2')
        run = next(r for r in self.app.jobs.runs() if r['id'] == job['result']['run'])
        self.assertEqual((run['kind'], run['counts']['edited']), ('metadata', 2))

    def test_undoing_a_video_puts_back_its_location_in_the_video_tag_too(self):
        before = {'DateTimeOriginal': '2022:02:20 05:52:40', 'lat': 46.7562, 'lon': -122.0799, 'description': ''}
        photo, video, none = (metadata._restore_args(before, False), metadata._restore_args(before, False, True),
                              metadata._restore_args({**before, 'lat': None, 'lon': None}, False, True))
        self.assertNotIn('-GPSCoordinates=46.7562, -122.0799', photo)
        self.assertIn('-GPSCoordinates=46.7562, -122.0799', video)       # real exiftool: a MOV keeps it there, found when undoing
        self.assertIn('-GPSCoordinates=', none)                          # no location before: the tag is cleared

    # -- the routes
    def test_the_routes_find_read_and_edit(self):
        got = self.app.route('GET', '/api/find', {'q': ['beach']}, {})[1]
        self.assertEqual((got['total'], 'library' in got['folders']), (1, True))
        rows = self.app.route('POST', '/api/meta/read', {}, {'paths': ['library/2025/06/Lake/IMG_1.jpg']})[1]['files']
        self.assertEqual((rows[0]['taken'][:7], rows[0]['lat']), ('2025-06', None))
        self.assertNotIn('raw', rows[0])
        status, doc = self.app.route('POST', '/api/meta/edit', {}, {'paths': ['library/2025/06/Lake/IMG_2.jpg'], 'location': '5, 6'})
        self.assertEqual(status, 202)
        self.assertEqual(self.wait()['state'], 'done')
        with self.assertRaises(ValueError):
            self.app.route('POST', '/api/meta/read', {}, {'paths': ['notes.txt']})


class RescanAfterChanges(Library):
    """Whatever changes the library, Immich is asked to look again: new files, files that left, files that came back."""

    def setUp(self):
        super().setUp()
        self.fake = FakeImmich([], libraries=[{'id': 'lib1', 'name': 'Personal library', 'importPaths': ['/mnt/mahir-personal/library']}])
        self.addCleanup(self.fake.stop) if hasattr(self.fake, 'stop') else None
        self.app = server.App(self.cfg, immich=immich.Immich(self.fake.url, 'k3y'))

    def scans(self):
        return [c for c in self.fake.calls if c[0] == 'POST' and c[1].endswith('/scan')]

    def wait(self):
        for _ in range(300):
            job = self.app.jobs.status()
            if job['state'] != 'running':
                return job
            time.sleep(0.02)
        self.fail('the job never finished')

    def plan_and_apply(self, kind):
        self.app.jobs.start_plan(kind)
        plan_id = self.wait()['result']['plan']
        if kind == 'sort':      # an Inbox scan starts with nothing ticked
            self.app.route('PATCH', f'/api/plans/{plan_id}', {}, {'all': True})
        self.app.jobs.start_apply(plan_id)
        return self.wait()

    def test_filing_duplicates_out_of_the_library_asks_immich_to_rescan(self):
        self.put('library/2025/06/a.jpg', 'same bytes')
        self.put('library/2025/07/b.jpg', 'same bytes')
        job = self.plan_and_apply('duplicates')
        self.assertEqual(job['state'], 'done', job)
        self.assertEqual(len(self.scans()), 1)
        self.assertEqual(job['result']['immich_scan']['status'], 'queued')
        self.assertEqual(self.app.jobs.run(job['result']['run'])['immich_scan']['library'], 'Personal library')

    def test_deleting_from_the_library_or_removing_trashed_photos_asks_for_a_rescan_too(self):
        run = {'moves': [{'src': 'library/2025/03/IMG_1.JPG', 'dst': '', 'status': 'deleted'}]}
        self.assertTrue(self.app.jobs._touched_library(run))
        self.assertEqual(self.app.jobs._rescan(run)['status'], 'queued')
        self.assertEqual(len(self.scans()), 1)

    def test_a_run_that_never_touched_the_library_does_not(self):
        self.put('_inbox/loose/new.jpg', 'x')                          # no date: goes to _no_date, nowhere near the library
        job = self.plan_and_apply('sort')
        self.assertEqual(job['state'], 'done', job)
        self.assertEqual(self.scans(), [])
        self.assertNotIn('immich_scan', self.app.jobs.run(job['result']['run']))

    def test_undoing_a_run_that_changed_the_library_asks_again(self):
        self.put('library/2025/06/a.jpg', 'same bytes')
        self.put('library/2025/07/b.jpg', 'same bytes')
        job = self.plan_and_apply('duplicates')
        self.app.jobs.start_undo(job['result']['run'])
        undone = self.wait()
        self.assertEqual(undone['state'], 'done', undone)
        self.assertEqual(len(self.scans()), 2)                         # once to see them go, once to see them return
        self.assertEqual(undone['result']['immich_scan']['status'], 'queued')

    def test_editing_metadata_in_the_library_and_undoing_it_both_ask_for_a_rescan_but_edits_elsewhere_do_not(self):
        self.put('library/2025/06/a.jpg', 'photo bytes')
        self.put('old_upload/b.jpg', 'other photo')
        self.sync_dates()
        self.app.jobs.start_meta_edit(['library/2025/06/a.jpg'], {'location': '10, 20'})
        job = self.wait()
        self.assertEqual((job['state'], len(self.scans())), ('done', 1))
        self.app.jobs.start_undo(job['result']['run'])
        undone = self.wait()
        self.assertEqual((undone['state'], len(self.scans())), ('done', 2))          # the old values must reach Immich too
        self.assertEqual(undone['result']['immich_scan']['status'], 'queued')
        self.app.jobs.start_meta_edit(['old_upload/b.jpg'], {'location': '10, 20'})  # not in the library: Immich does not read it
        self.wait()
        self.assertEqual(len(self.scans()), 2)

    def test_without_immich_nothing_is_attempted_and_the_page_knows_not_to_promise_it(self):
        plain = server.App(self.cfg)
        self.assertIs(plain.route('GET', '/api/status', {}, {})[1]['immich'], False)
        self.assertIsNone(plain.jobs._rescan({'moves': [{'src': 'library/a.jpg', 'dst': '', 'status': 'deleted'}]}))
        self.assertIs(self.app.route('GET', '/api/status', {}, {})[1]['immich'], True)


class DatesWithoutExif(Library):
    """A loose photo with no date inside it is dated by its Google Takeout .json, else by its name."""

    def setUp(self):
        super().setUp()
        self.old_tz = os.environ.get('TZ')
        os.environ['TZ'] = 'UTC'
        time.tzset()
        self.addCleanup(time.tzset)
        self.takeout = '_inbox/loose/Takeout/Google Photos/Photos from 2026'

    def json(self, rel, ts, **extra):
        self.put(rel, json.dumps({'title': 'x', 'photoTakenTime': {'timestamp': str(ts)}, **extra}))

    def move(self, plan, src):
        return next(m for m in plan['moves'] if m['src'] == src)

    def test_the_takeout_json_dates_the_photo_moves_with_it_and_the_date_is_written_on_apply(self):
        t = self.takeout
        self.put(f'{t}/IMG_0895.HEIC', 'still')
        self.json(f'{t}/IMG_0895.HEIC.supplemental-metadata.json', 1771203522)     # 2026-02-16 00:58:42 UTC
        plan, run = self.sort()
        m = self.move(plan, f'{t}/IMG_0895.HEIC')
        self.assertEqual((m['dst'], m['set_date'], m['t']), ('library/2026/02/IMG_0895.HEIC', '2026:02:16 00:58:42', '2026-02-16 00:58:42'))
        self.assertIn('Google Takeout', m['why'])
        self.assertIn('library/2026/02/IMG_0895.HEIC.json', self.tree())
        side = self.move(plan, f'{t}/IMG_0895.HEIC.supplemental-metadata.json')
        self.assertEqual(side['group'], m['group'])                                  # ticked and applied with its photo
        self.assertEqual(next(r['note'] for r in run['moves'] if r['src'] == m['src']), 'date 2026-02-16 written')
        self.assertEqual(core.recording_months([str(self.root / 'library/2026/02/IMG_0895.HEIC')]),
                         {str(self.root / 'library/2026/02/IMG_0895.HEIC'): '2026-02'})   # the file itself now says so

    def test_takeout_names_for_a_second_copy_an_edited_copy_and_older_exports(self):
        t = self.takeout
        self.put(f'{t}/IMG_1(1).JPG', 'second')
        self.json(f'{t}/IMG_1.JPG.supplemental-metadata(1).json', 1600000000)      # 2020-09
        self.put(f'{t}/IMG_2.JPG', 'original')
        self.put(f'{t}/IMG_2-edited.JPG', 'edited')
        self.json(f'{t}/IMG_2.JPG.supplemental-metadata.json', 1500000000)          # 2017-07
        self.put(f'{t}/IMG_3.JPG', 'old export')
        self.json(f'{t}/IMG_3.JPG.json', 1400000000)                                # 2014-05
        self.json(f'{t}/metadata.json', 1)                                           # an album's, not a photo's
        plan, _ = self.sort()
        self.assertEqual(self.move(plan, f'{t}/IMG_1(1).JPG')['dst'], 'library/2020/09/IMG_1(1).JPG')
        self.assertEqual(self.move(plan, f'{t}/IMG_2-edited.JPG')['dst'], 'library/2017/07/IMG_2-edited.JPG')
        self.assertEqual(self.move(plan, f'{t}/IMG_3.JPG')['dst'], 'library/2014/05/IMG_3.JPG')
        jsons = [m for m in plan['moves'] if m['src'].endswith('IMG_2.JPG.supplemental-metadata.json')]
        self.assertEqual(len(jsons), 1)                                              # the shared one moves once
        self.assertIn(f'{t}/metadata.json', plan['left'])

    def test_a_date_inside_the_photo_wins_over_the_json(self):
        t = self.takeout
        self.put(f'{t}/IMG_4.JPG', 'dated', '2020-01')
        self.json(f'{t}/IMG_4.JPG.supplemental-metadata.json', 1771203522)
        plan, _ = self.sort()
        m = self.move(plan, f'{t}/IMG_4.JPG')
        self.assertEqual(m['dst'], 'library/2020/01/IMG_4.JPG')
        self.assertNotIn('set_date', m)
        self.assertIn('library/2020/01/IMG_4.JPG.json', self.tree())

    def test_a_date_in_the_file_name_is_used_last(self):
        self.put('_inbox/loose/IMG_20230614_171500.jpg', 'a')
        self.put('_inbox/loose/Screenshot 2022-11-03 at 9.41.02.png', 'b')
        self.put('_inbox/loose/176971082174389512.JPG', 'c')                        # a long id is not a date
        plan, _ = self.sort()
        self.assertEqual(self.move(plan, '_inbox/loose/IMG_20230614_171500.jpg')['set_date'], '2023:06:14 17:15:00')
        self.assertEqual(self.move(plan, '_inbox/loose/Screenshot 2022-11-03 at 9.41.02.png')['dst'], '_other/screenshots/2022/Screenshot 2022-11-03 at 9.41.02.png')   # dated by its name, and not a photo
        self.assertIn('the file name', self.move(plan, '_inbox/loose/IMG_20230614_171500.jpg')['why'])
        self.assertEqual(self.move(plan, '_inbox/loose/176971082174389512.JPG')['kind'], 'no date')

    def test_undo_puts_the_photo_and_its_json_back(self):
        t = self.takeout
        self.put(f'{t}/IMG_5.JPG', 'x')
        self.json(f'{t}/IMG_5.JPG.supplemental-metadata.json', 1600000000)
        before = self.tree()
        _, run = self.sort()
        core.undo_run(self.cfg, run)
        self.assertEqual(self.tree(), before)


class Moments(Library):
    """Loose photos grouped by when they were taken, so a whole outing is decided at once."""

    def setUp(self):
        super().setUp()
        self.app = server.App(self.cfg)
        self.put('_inbox/GoPro/GX01.MP4', 'ride', '2025:06:14 10:02:00')          # a camera folder copied in as it is
        self.put('_inbox/loose/IMG_1.HEIC', 'still', '2025:06:14 13:30:00')
        self.put('_inbox/loose/IMG_1.MOV', 'clip', '2025:06:14 13:30:00')
        self.put('_inbox/loose/IMG_1.HEIC.xmp', 'meta')
        self.put('_inbox/loose/IMG_2.JPG', 'dinner', '2025:06:14 17:00:00')      # 3.5 hours later: the same day out
        self.put('_inbox/loose/IMG_3.JPG', 'next day', '2025:06:15 09:00:00')    # after a night: a new moment
        self.put('_inbox/loose/IMG_4.JPG', 'no date')
        self.put('_inbox/events/Party/a.jpg', 'party', '2025-07')
        self.sync_dates()
        self.plan = core.plan_sort(self.cfg)
        self.plan.update(id='p1', excluded=[], excluded_kinds=[], applied=None)
        self.app.jobs.save_plan(self.plan)

    def call(self, method, path, body=None, query=None):
        return self.app.route(method, path, query or {}, body or {})[1]

    def cards(self):
        return self.call('GET', '/api/plans/p1/moments')['moments']

    def test_a_folder_sitting_directly_in_the_inbox_is_sorted_like_loose_photos(self):
        move = next(m for m in self.plan['moves'] if m['src'] == '_inbox/GoPro/GX01.MP4')
        self.assertEqual(move['dst'], 'library/2025/06/GX01.MP4')
        self.assertEqual(next(m for m in self.plan['moves'] if m['src'].startswith('_inbox/events'))['kind'], 'event')   # events still move whole
        self.assertEqual(server.inbox_counts(self.cfg)['loose'], 6)

    def test_a_photos_library_package_in_the_inbox_is_left_alone_and_named(self):
        self.put('_inbox/MAC/Photos Library.photoslibrary/resources/derivatives/thumb.jpg', 'thumb', '2025-06')
        self.sync_dates()
        plan = core.plan_sort(self.cfg)
        self.assertFalse(any('photoslibrary' in m['src'] for m in plan['moves']))
        self.assertTrue(any('_inbox/MAC/Photos Library.photoslibrary' in n for n in plan['notes']))

    def test_photos_without_a_long_gap_are_one_moment_and_a_night_starts_the_next(self):
        cards = self.cards()
        self.assertEqual([(c['start'], c['end'], c['photos']) for c in cards],
                         [('2025-06-14 10:02:00', '2025-06-14 17:00:00', 3),        # the Live Photo counts once
                          ('2025-06-15 09:00:00', '2025-06-15 09:00:00', 1)])
        self.assertEqual(cards[0]['from'], ['loose', 'GoPro'])
        self.assertEqual(cards[0]['to'], [['library/2025/06', 3]])
        self.assertEqual(cards[0]['event_in'], 'library/2025/06')
        self.assertEqual(self.plan['stats']['moments'], 2)
        by_src = {m['src']: m.get('moment') for m in self.plan['moves']}
        self.assertEqual(by_src['_inbox/loose/IMG_1.HEIC.xmp'], by_src['_inbox/loose/IMG_1.HEIC'])   # the sidecar goes with its photo
        self.assertIsNone(by_src['_inbox/loose/IMG_4.JPG'])            # no date, no moment: it goes to _no_date
        self.assertIsNone(by_src['_inbox/events/Party'])

    def test_a_moment_is_sent_to_an_event_and_copied_to_the_family_folder_in_two_clicks(self):
        k = self.cards()[0]['id']
        f = {'moment': k}
        self.call('PATCH', '/api/plans/p1', {'filter': f, 'folder': 'library/2025/06/Japan Trip'})
        self.call('PATCH', '/api/plans/p1', {'filter': f, 'folder': '_family/2025_06_Japan', 'copy': True})
        card = self.call('GET', '/api/plans/p1/moments', query={'id': [k]})['moments']
        self.assertEqual(len(card), 1)
        self.assertEqual((card[0]['to'], card[0]['also'], card[0]['custom']),
                         ([['library/2025/06/Japan Trip', 3]], [['_family/2025_06_Japan', 3]], True))
        plan = self.app.jobs.plan('p1')
        self.assertEqual(next(m for m in plan['moves'] if m['src'] == '_inbox/loose/IMG_3.JPG')['dst'], 'library/2025/06/IMG_3.JPG')   # the next day is untouched
        self.assertEqual(next(m for m in plan['moves'] if m['src'] == '_inbox/loose/IMG_1.HEIC.xmp')['dst'], 'library/2025/06/Japan Trip/IMG_1.HEIC.xmp')
        run = core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        self.assertEqual([m['status'] for m in run['moves']].count('error'), 0)
        self.assertIn('library/2025/06/Japan Trip/GX01.MP4', self.tree())
        self.assertIn('_family/2025_06_Japan/IMG_1.MOV', self.tree())
        self.call('PATCH', '/api/plans/p1', {'filter': f, 'folder': ''})       # back to the sorter's choice, on a fresh plan the same way
        self.assertFalse(self.call('GET', '/api/plans/p1/moments', query={'id': [k]})['moments'][0]['custom'])

    def test_a_moment_is_ticked_and_listed_as_a_whole(self):
        k = self.cards()[0]['id']
        self.call('PATCH', '/api/plans/p1', {'filter': {'moment': k}, 'selected': False})
        self.assertEqual([c['selected'] for c in self.cards()], [0, 1])
        rows = self.call('GET', '/api/plans/p1/moves', query={'moment': [k]})
        self.assertEqual((rows['total'], rows['selected']), (3, 0))     # 3 photos; the clip and the sidecar go with theirs

    def test_an_old_plan_without_times_has_no_moments(self):
        for m in self.plan['moves']:
            m.pop('moment', None)
        self.app.jobs.save_plan(self.plan)
        self.assertEqual(self.cards(), [])


class NotPhotos(Library):
    """Screenshots and saved pictures are not photos you took: they go to _other/, which Immich does not scan."""

    def looks(self, **files):
        (self.tmp / 'dates.json.meta').write_text(json.dumps(files))

    def plan(self, **kw):
        self.sync_dates()
        return core.plan_sort(self.cfg, **kw)

    def dst(self, plan, src):
        return next(m for m in plan['moves'] if m['src'] == src)['dst']

    def test_what_a_file_is_comes_from_its_name_its_camera_and_its_size(self):
        cam, none = {'cam': 'Apple iPhone 15', 'w': 4032, 'h': 3024}, {'cam': '', 'w': 800, 'h': 600}
        self.assertEqual(suggest.kind_of('IMG_1.HEIC', cam), 'photo')
        self.assertEqual(suggest.kind_of('IMG_1.PNG', {'cam': '', 'w': 1179, 'h': 2556}), 'screenshot')           # a phone's screen
        self.assertEqual(suggest.kind_of('poster.png', none), 'screenshot')                                       # a graphic: no camera made a PNG
        self.assertEqual(suggest.kind_of('IMG_2.JPG', {**cam, 'note': 'Screenshot'}), 'screenshot')               # the phone says so
        self.assertEqual(suggest.kind_of('Screen Recording 2025-01-02.mov', cam), 'screenshot')
        self.assertEqual(suggest.kind_of('RPReplay_Final1700000000.MP4', none), 'screenshot')
        self.assertEqual(suggest.kind_of('IMG-20240102-WA0007.jpg', none), 'saved')                               # sent to you
        self.assertEqual(suggest.kind_of('IMG_3.JPG', {'cam': '', 'w': 1170, 'h': 2532}), 'screenshot')           # a screen saved as a JPEG
        self.assertEqual(suggest.kind_of('IMG_4.JPG', {**none, 'gps': [29.7, -95.3]}), 'photo')                   # it knows where it was taken
        self.assertEqual(suggest.kind_of('clip.MOV', none), 'photo')                                              # a video with no camera is still a video
        self.assertEqual(suggest.kind_of('IMG_5.JPG', {'cam': '', 'w': 1536, 'h': 2048}), 'saved')                # 4:3 is a photo's shape too: sent, not a screen
        self.assertEqual(suggest.kind_of('IMG_6.PNG', {'cam': '', 'w': 1536, 'h': 2048}), 'screenshot')           # an iPad's screen is a PNG

    def test_inbox_screenshots_and_saved_pictures_go_to_other_by_year(self):
        self.put('_inbox/loose/IMG_1.PNG', 'shot', '2024-03')
        self.put('_inbox/loose/IMG_1.PNG.xmp', 'meta')
        self.put('_inbox/loose/WA0007.jpg', 'sent', '2024-05')
        self.put('_inbox/loose/nodate.png', 'meme')
        self.put('_inbox/loose/IMG_2.JPG', 'photo', '2024-03')
        self.looks(**{'_inbox/loose/IMG_1.PNG': {'model': '', 'w': 1179, 'h': 2556}, '_inbox/loose/WA0007.jpg': {'model': ''},
                      '_inbox/loose/nodate.png': {'model': ''}})
        plan = self.plan()
        self.assertEqual(self.dst(plan, '_inbox/loose/IMG_1.PNG'), '_other/screenshots/2024/IMG_1.PNG')
        self.assertEqual(self.dst(plan, '_inbox/loose/IMG_1.PNG.xmp'), '_other/screenshots/2024/IMG_1.PNG.xmp')
        self.assertEqual(self.dst(plan, '_inbox/loose/WA0007.jpg'), '_other/saved/2024/WA0007.jpg')
        self.assertEqual(self.dst(plan, '_inbox/loose/nodate.png'), '_other/screenshots/undated/nodate.png')
        self.assertEqual(self.dst(plan, '_inbox/loose/IMG_2.JPG'), 'library/2024/03/IMG_2.JPG')
        self.assertEqual(plan['stats']['kinds'], {'screenshot': 2, 'sidecar': 1, 'saved': 1, 'sorted': 1})
        self.assertEqual(plan['stats']['moments'], 1)                       # only the photo is a moment
        plan.update(excluded=[], excluded_kinds=[])
        core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        self.assertIn('_other/screenshots/2024/IMG_1.PNG', self.tree())

    def test_the_inbox_scan_leaves_the_library_alone_and_the_library_scan_does_not(self):
        self.put('library/2024/03/shot.png', 'shot', '2024-03')
        self.put('library/2024/03/shot.png.xmp', 'meta')
        self.put('library/2024/03/IMG_9.JPG', 'photo', '2024-03')
        self.put('library/2024/03/2024_03_Trip/poster.png', 'in an event', '2024-03')
        self.put('_no_date/_inbox/loose/meme.jpg', 'meme')
        self.put('_no_date/_inbox/loose/real.jpg', 'a photo with no date')
        self.looks(**{'library/2024/03/shot.png': {'model': ''}, 'library/2024/03/2024_03_Trip/poster.png': {'model': ''},
                      '_no_date/_inbox/loose/meme.jpg': {'model': ''}})
        self.assertEqual(self.plan()['moves'], [])
        plan = self.plan(library=True)
        self.assertEqual({m['src']: m['dst'] for m in plan['moves']},
                         {'library/2024/03/shot.png': '_other/screenshots/2024/shot.png',
                          'library/2024/03/shot.png.xmp': '_other/screenshots/2024/shot.png.xmp',
                          '_no_date/_inbox/loose/meme.jpg': '_other/saved/undated/meme.jpg'})     # the event's poster and the real photos stay
        self.assertEqual(plan['scope'], 'library')

    def test_what_exiftool_said_is_remembered_and_follows_a_file_that_moves(self):
        self.put('_inbox/loose/IMG_2.JPG', 'photo', '2024-03')
        self.plan()
        os.rename(self.root / '_inbox/loose/IMG_2.JPG', self.root / '_inbox/loose' / 'elsewhere.JPG')
        os.rename(self.root / '_inbox/loose/elsewhere.JPG', self.root / '_inbox/IMG_2.JPG')
        self.dates.clear()                                   # exiftool would now say it has no date
        self.assertEqual(self.dst(self.plan(), '_inbox/IMG_2.JPG'), 'library/2024/03/IMG_2.JPG')


class TripsAndDays(Library):
    """Photos taken far from the usual places are a trip, offered as one event named for where it was."""
    HOME, TOKYO = {'lat': 29.76, 'lon': -95.37}, {'lat': 35.68, 'lon': 139.76}

    def setUp(self):
        super().setUp()
        self.app, self.where = server.App(self.cfg), {}
        for day in range(1, 13):                             # at home on twelve days: that is the usual place
            self.photo(f'library/2025/05/H{day}.JPG', f'2025:05:{day:02d} 10:00:00', self.HOME)
        for n in range(26):                                  # a trip already filed by month, with one more day in the inbox
            self.photo(f'library/2025/09/T{n}.JPG', f'2025:09:{27 + n % 3} 09:{n:02d}:00', self.TOKYO)
        self.photo('_inbox/phone/N1.HEIC', '2025:09:28 20:00:00', self.TOKYO)
        self.put('_inbox/phone/N1.MOV', 'clip', '2025:09:28 20:00:00')
        self.put('_inbox/phone/N1.HEIC.xmp', 'meta')
        self.put('_inbox/phone/sent.jpg', 'from a friend', '2025:09:28 21:00:00')
        self.put('_inbox/phone/shot.png', 'a screenshot', '2025:09:28 22:00:00')
        self.where.update({'_inbox/phone/sent.jpg': {'model': ''}, '_inbox/phone/shot.png': {'model': ''}})

    def photo(self, rel, when, at):
        self.put(rel, rel, when)
        self.where[rel] = dict(at)

    def scan(self, library=True):
        (self.tmp / 'dates.json.meta').write_text(json.dumps(self.where))
        self.sync_dates()
        self.plan = core.plan_sort(self.cfg, library=library)
        self.plan.update(id='p1', applied=None)
        core.nothing_ticked(self.plan)
        self.app.jobs.save_plan(self.plan)
        return self.plan

    def call(self, method, path, body=None, query=None):
        return self.app.route(method, path, query or {}, body or {})[1]

    def dst(self, src):
        return next(m for m in self.app.jobs.plan('p1')['moves'] if m['src'] == src)['dst']

    def test_the_nearest_town_names_a_place_offline(self):
        self.assertEqual((places.nearest(35.68, 139.76)['country'], places.nearest(29.76, -95.37)['name']), ('Japan', 'Houston'))
        self.assertIsNone(places.nearest(0.0, -30.0))        # the middle of the Atlantic
        self.assertEqual(places.folder_word('São Paulo'), 'Sao_Paulo')

    def test_a_trip_is_one_event_named_for_the_country_and_takes_what_arrived_on_it(self):
        plan = self.scan()
        (s,) = plan['suggestions'].values()
        self.assertEqual((s['kind'], s['name'], s['start'], s['end']), ('trip', '2025_09_Japan', '2025-09-27', '2025-09-29'))
        self.assertEqual(self.dst('library/2025/09/T0.JPG'), 'library/2025/09/2025_09_Japan/T0.JPG')
        self.assertEqual(self.dst('_inbox/phone/N1.HEIC'), 'library/2025/09/2025_09_Japan/N1.HEIC')
        self.assertEqual(self.dst('_inbox/phone/N1.MOV'), 'library/2025/09/2025_09_Japan/N1.MOV')
        self.assertEqual(self.dst('_inbox/phone/N1.HEIC.xmp'), 'library/2025/09/2025_09_Japan/N1.HEIC.xmp')
        self.assertEqual(self.dst('_inbox/phone/sent.jpg'), 'library/2025/09/2025_09_Japan/sent.jpg')      # sent to you on the trip: part of it
        self.assertEqual(self.dst('_inbox/phone/shot.png'), '_other/screenshots/2025/shot.png')           # a screenshot never is
        self.assertFalse(any(m['src'].startswith('library/2025/05') for m in plan['moves']))              # days at home are not mentioned
        (card,) = self.call('GET', '/api/plans/p1/moments')['moments']
        self.assertEqual((card['suggest']['name'], card['event'], card['photos'], card['selected']), ('2025_09_Japan', True, 28, 0))
        self.assertEqual(card['to'], [['library/2025/09/2025_09_Japan', 28]])

    def test_an_inbox_scan_still_knows_the_trip_but_moves_nothing_in_the_library(self):
        plan = self.scan(library=False)
        self.assertEqual({m['src'].split('/')[0] for m in plan['moves']}, {'_inbox'})
        self.assertEqual(self.dst('_inbox/phone/N1.HEIC'), 'library/2025/09/2025_09_Japan/N1.HEIC')

    def test_a_trip_is_renamed_and_the_name_is_offered_again_next_time(self):
        self.scan()
        k = next(iter(self.plan['suggestions']))
        self.call('PATCH', '/api/plans/p1', {'event': {'moment': k, 'name': 'Tokyo with Sam'}})
        self.assertEqual(self.dst('library/2025/09/T0.JPG'), 'library/2025/09/2025_09_Tokyo_with_Sam/T0.JPG')
        self.assertEqual(self.dst('_inbox/phone/N1.MOV'), 'library/2025/09/2025_09_Tokyo_with_Sam/N1.MOV')
        self.assertEqual(self.dst('_inbox/phone/N1.HEIC.xmp'), 'library/2025/09/2025_09_Tokyo_with_Sam/N1.HEIC.xmp')
        self.assertFalse(any('planned' in m for m in self.app.jobs.plan('p1')['moves']))
        self.assertEqual(next(iter(self.scan()['suggestions'].values()))['name'], '2025_09_Tokyo_with_Sam')
        self.assertEqual(core.event_name('2025_10_Peru Hike', '2025-09'), '2025_10_Peru_Hike')            # its own year and month are kept

    def test_every_word_of_an_event_name_has_a_capital_but_a_band_keeps_its_own(self):
        self.assertEqual(core.event_name('night out', '2026-09'), '2026_09_Night_Out')
        self.assertEqual(core.event_name('2026_09_26_Night_out', '2026-09'), '2026_09_26_Night_Out')
        self.assertEqual(core.event_name('Empire of the Sun with Polo and Pan Concert', '2026-09'),
                         '2026_09_Empire_of_the_Sun_with_Polo_and_Pan_Concert')
        self.assertEqual(core.event_name('Mo Lowda and The Humble', '2023-09'), '2023_09_Mo_Lowda_and_The_Humble')
        self.assertEqual(core.event_name('FKJ on birthday', '2023-10'), '2023_10_FKJ_on_Birthday')
        self.assertEqual(core.event_name('the iPhone dump', '2023-10'), '2023_10_the_iPhone_Dump')
        fix = tidy._rename(types.SimpleNamespace(library='library'), 'library/2026/09/2026_09_Night_out', 'Night_out',
                           datetime.date(2026, 9, 26), 'one day', 'day', 42)
        self.assertEqual(fix['to'], {'event': '2026_09_26_Night_Out', 'month': '2026-09'})   # a suggestion capitalises too

    def test_a_trip_filed_loose_leaves_the_library_alone_and_files_the_inbox_by_month(self):
        self.scan()
        k = next(iter(self.plan['suggestions']))
        self.call('PATCH', '/api/plans/p1', {'event': {'moment': k, 'loose': True}})
        self.assertEqual(self.dst('_inbox/phone/N1.HEIC'), 'library/2025/09/N1.HEIC')
        self.assertEqual(self.dst('_inbox/phone/N1.HEIC.xmp'), 'library/2025/09/N1.HEIC.xmp')
        self.assertEqual(self.dst('library/2025/09/T0.JPG'), 'library/2025/09/T0.JPG')
        self.call('PATCH', '/api/plans/p1', {'all': True})
        plan = self.app.jobs.plan('p1')
        moves = core.selected_moves(plan, self.cfg)
        self.assertFalse(any(m['src'].startswith('library/') for m in moves))                           # what stays is never a move
        self.assertEqual(self.call('GET', '/api/plans/p1')['moves'], len(moves))
        self.assertFalse(self.call('GET', '/api/plans/p1/moments')['moments'][0]['event'])
        self.call('PATCH', '/api/plans/p1', {'event': {'moment': k, 'name': 'Japan'}})                   # and an event again
        self.assertEqual(self.dst('library/2025/09/T0.JPG'), 'library/2025/09/2025_09_Japan/T0.JPG')

    def test_applying_a_trip_gathers_it_and_undo_puts_it_back(self):
        self.scan()
        before = self.tree()
        self.call('PATCH', '/api/plans/p1', {'moments': list(self.plan['suggestions']), 'selected': True})
        plan = self.app.jobs.plan('p1')
        run = core.apply_moves(self.cfg, core.selected_moves(plan, self.cfg))
        self.assertEqual({m['status'] for m in run['moves']}, {'moved'})
        self.assertEqual(len([p for p in self.tree() if p.startswith('library/2025/09/2025_09_Japan/')]), 30)   # 26 filed, the pair, its sidecar, the sent one
        self.assertIn('_inbox/phone/shot.png', self.tree())                                                      # not ticked: not part of the trip
        core.undo_run(self.cfg, run)
        self.assertEqual(self.tree(), before)

    def test_a_trip_that_already_has_its_event_folder_goes_into_it(self):
        self.photo('library/2025/09/2025_09_Tokyo/E1.JPG', '2025:09:27 08:00:00', self.TOKYO)
        self.scan()
        self.assertEqual(next(iter(self.plan['suggestions'].values()))['name'], '2025_09_Tokyo')
        self.assertEqual(self.dst('library/2025/09/T0.JPG'), 'library/2025/09/2025_09_Tokyo/T0.JPG')
        self.assertFalse(any(m['src'].endswith('E1.JPG') for m in self.plan['moves']))                           # already there

    def test_a_picture_sent_during_an_event_you_have_goes_into_it(self):
        for n in range(3):
            self.photo(f'library/2024/03/2024_03_Wedding/W{n}.JPG', f'2024:03:09 1{n}:00:00', self.HOME)
        self.put('_inbox/phone/fwd.jpg', 'forwarded', '2024:03:09 20:00:00')
        self.put('_inbox/phone/other.jpg', 'another day', '2024:03:20 20:00:00')
        self.where.update({'_inbox/phone/fwd.jpg': {'model': ''}, '_inbox/phone/other.jpg': {'model': ''}})
        self.scan()
        self.assertEqual(self.dst('_inbox/phone/fwd.jpg'), 'library/2024/03/2024_03_Wedding/fwd.jpg')
        self.assertEqual(self.dst('_inbox/phone/other.jpg'), '_other/saved/2024/other.jpg')

    def test_a_busy_day_at_home_is_grouped_and_only_becomes_an_event_when_named(self):
        for n in range(41):
            self.photo(f'library/2025/05/B{n}.JPG' if n % 2 else f'_inbox/phone/B{n}.JPG', f'2025:05:20 1{n % 10}:{n:02d}:00', self.HOME)
        self.scan()
        day = next(s for s in self.plan['suggestions'].values() if s['kind'] == 'day')
        self.assertEqual((day['name'], day['start']), ('2025_05_20_Houston', '2025-05-20'))
        self.assertEqual(self.dst('_inbox/phone/B0.JPG'), 'library/2025/05/B0.JPG')                           # loose until you say so
        self.assertEqual(self.dst('library/2025/05/B1.JPG'), 'library/2025/05/B1.JPG')
        card = next(c for c in self.call('GET', '/api/plans/p1/moments')['moments'] if c['id'] == day['id'])
        self.assertEqual((card['photos'], card['event'], card['suggest']['kind']), (41, False, 'day'))
        whole = self.call('GET', '/api/plans/p1')                                 # what stays is not a row, nor is a sidecar
        self.assertEqual(self.call('GET', '/api/plans/p1/moves')['total'], whole['photos'])
        self.call('PATCH', '/api/plans/p1', {'event': {'moment': day['id'], 'name': 'Eid at home'}})
        self.assertEqual(self.dst('library/2025/05/B1.JPG'), 'library/2025/05/2025_05_Eid_at_Home/B1.JPG')
        self.assertEqual(self.dst('_inbox/phone/B0.JPG'), 'library/2025/05/2025_05_Eid_at_Home/B0.JPG')

    def test_a_late_evening_at_home_is_a_night_out_to_five_the_next_morning_with_the_evenings_beside_it(self):
        for n in range(6):                                                         # Friday: a few, beside the night out
            self.photo(f'_inbox/phone/F{n}.JPG', f'2026:10:30 20:{n:02d}:00', self.HOME)
        for n in range(10):                                                        # Saturday evening, in the inbox and filed
            self.photo(f'library/2026/10/S{n}.JPG' if n % 2 else f'_inbox/phone/S{n}.JPG', f'2026:10:31 21:{n:02d}:00', self.HOME)
        for n in range(8):                                                         # and on past midnight
            self.photo(f'_inbox/phone/M{n}.JPG', f'2026:11:01 02:{n:02d}:00', self.HOME)
        self.photo('_inbox/phone/lunch.JPG', '2026:10:31 12:00:00', self.HOME)     # the same day, not the night
        for n in range(16):                                                        # many photos over dinner: no night out
            self.photo(f'_inbox/phone/D{n}.JPG', f'2026:03:03 18:{n:02d}:00', self.HOME)
        self.scan()
        nights = [s for s in self.plan['suggestions'].values() if s['kind'] == 'night']
        self.assertEqual([(s['name'], s['start'], s['end'], s['photos']) for s in nights], [('2026_10_30_Halloween_Weekend', '2026-10-30', '2026-10-31', 24)])
        event = 'library/2026/10/2026_10_30_Halloween_Weekend/'
        self.assertEqual([self.dst(f'_inbox/phone/{f}.JPG') for f in ('F0', 'S0', 'M7')], [event + f'{f}.JPG' for f in ('F0', 'S0', 'M7')])
        self.assertEqual(self.dst('library/2026/10/S1.JPG'), event + 'S1.JPG')
        self.assertEqual(self.dst('_inbox/phone/lunch.JPG'), 'library/2026/10/lunch.JPG')
        self.assertEqual(self.dst('_inbox/phone/D0.JPG'), 'library/2026/03/D0.JPG')
        self.assertEqual(suggest.night_of('2026-11-01 04:59:00'), suggest._day('2026-10-31'))
        self.assertIsNone(suggest.night_of('2026-11-01 05:00:00'))
        self.call('PATCH', '/api/plans/p1', {'event': {'moment': nights[0]['id'], 'loose': True}})      # by month again, one click away
        self.assertEqual(self.dst('_inbox/phone/M7.JPG'), 'library/2026/11/M7.JPG')


class AmazonClips(Library):
    """Amazon Photos downloads a Live Photo's clip as IMG.mov.qt: the same pair, filed as .mov."""

    def test_a_mov_qt_clip_pairs_with_its_still_and_is_filed_as_mov(self):
        self.put('_inbox/amazon/2026-10-04_07-25-36_255.heic', 'still', '2026-10')
        self.put('_inbox/amazon/2026-10-04_07-25-36_255.mov.qt', 'clip')            # the clip has no date of its own
        self.put('_inbox/amazon/holiday.mov.qt', 'a video on its own', '2026-10')
        plan, run = self.sort()
        self.assertEqual({m['src']: m['dst'] for m in plan['moves']},
                         {'_inbox/amazon/2026-10-04_07-25-36_255.heic': 'library/2026/10/2026-10-04_07-25-36_255.heic',
                          '_inbox/amazon/2026-10-04_07-25-36_255.mov.qt': 'library/2026/10/2026-10-04_07-25-36_255.mov',
                          '_inbox/amazon/holiday.mov.qt': 'library/2026/10/holiday.mov'})
        self.assertEqual(plan['stats']['pairs'], 1)
        self.assertEqual(len({m['group'] for m in plan['moves'] if 'heic' in m['src'] or '255.mov' in m['src']}), 1)
        core.undo_run(self.cfg, run)
        self.assertIn('_inbox/amazon/2026-10-04_07-25-36_255.mov.qt', self.tree())  # undo gives it its own name back

    def test_split_and_partner_know_the_double_extension(self):
        self.assertEqual(pairs.split('/a/IMG_1.mov.qt'), ('/a/IMG_1', '.mov.qt'))
        self.assertEqual(pairs.split('/a/IMG_1.HEIC'), ('/a/IMG_1', '.HEIC'))
        self.assertEqual(pairs.filed('clip.qt'), ('clip', '.mov'))
        self.put('x/IMG_1.heic', 'a')
        self.put('x/IMG_1.mov.qt', 'b')
        self.assertEqual(pairs.partner(str(self.root / 'x/IMG_1.heic')), str(self.root / 'x/IMG_1.mov.qt'))
        self.assertEqual(pairs.partners([str(self.root / 'x/IMG_1.mov.qt')]), {str(self.root / 'x/IMG_1.mov.qt'): str(self.root / 'x/IMG_1.heic')})


class FiledPhotos(Library):
    """The second look: what is in each event and in _other, and moving photos between them."""

    def setUp(self):
        super().setUp()
        self.app = server.App(self.cfg)
        self.put('library/2025/09/2025_09_Japan/IMG_1.HEIC', 'still', '2025-09')
        self.put('library/2025/09/2025_09_Japan/IMG_1.MOV', 'clip', '2025-09')
        self.put('library/2025/09/2025_09_Japan/IMG_1.HEIC.xmp', 'meta')
        self.put('library/2025/09/2025_09_Japan/IMG_2.JPG', 'two', '2025-09')
        self.put('library/2025/09/2025_09_Japan/IMG_3.JPG', 'three', '2025-10')
        self.put('library/2025/10/2025_10_Peru/IMG_2.JPG', 'another two', '2025-10')
        self.put('library/2025/09/loose.jpg', 'loose', '2025-09')
        self.put('_other/saved/2024/sent.jpg', 'sent', '2024-05')
        self.put('_other/saved/undated/meme.jpg', 'meme')
        self.sync_dates()

    def move(self, rels, to):
        self.app.jobs.start_refile(rels, to)
        for _ in range(200):
            job = self.app.jobs.status()
            if job['state'] != 'running':
                self.assertEqual(job['state'], 'done', job)
                return job['result']
            time.sleep(0.02)
        self.fail('the job never finished')

    def test_events_and_other_folders_are_listed_with_their_counts(self):
        found = browse.folders(self.cfg)
        self.assertEqual([(e['path'], e['photos']) for e in found['events']],
                         [('library/2025/10/2025_10_Peru', 1), ('library/2025/09/2025_09_Japan', 4)])
        self.assertEqual([(o['path'], o['photos']) for o in found['other']], [('_other/saved', 2)])

    def test_a_folder_lists_a_live_photo_once_and_counts_each_day(self):
        page = browse.files(self.cfg, 'library/2025/09/2025_09_Japan')
        self.assertEqual([(f['name'], f['live']) for f in page['files']], [('IMG_1.HEIC', True), ('IMG_2.JPG', False), ('IMG_3.JPG', False)])
        self.assertEqual((page['total'], page['by'], sum(page['groups'].values())), (3, 'day', 3))
        other = browse.files(self.cfg, '_other/saved')
        self.assertEqual((other['by'], other['groups']), ('year', {'2024': 1, 'none': 1}))
        self.assertEqual([f['name'] for f in browse.files(self.cfg, '_other/saved', group='none')['files']], ['meme.jpg'])
        for rel in ('library/2025/09', '_inbox', '../x', 'library'):
            with self.assertRaises(ValueError):
                browse.files(self.cfg, rel)

    def test_a_photo_moves_to_another_event_with_its_clip_and_sidecar_and_undo_puts_it_back(self):
        before = self.tree()
        result = self.move(['library/2025/09/2025_09_Japan/IMG_1.HEIC', 'library/2025/09/2025_09_Japan/IMG_2.JPG'], {'folder': 'library/2025/10/2025_10_Peru'})
        self.assertEqual(result['failed'], [])
        self.assertEqual([t for t in self.tree() if 'Peru' in t],
                         ['library/2025/10/2025_10_Peru/IMG_1.HEIC', 'library/2025/10/2025_10_Peru/IMG_1.HEIC.xmp', 'library/2025/10/2025_10_Peru/IMG_1.MOV',
                          'library/2025/10/2025_10_Peru/IMG_2.JPG', 'library/2025/10/2025_10_Peru/IMG_2_1.JPG'])    # the name there is not overwritten
        run = self.app.jobs.run(result['run'])
        self.assertEqual(run['kind'], 'refile')
        core.undo_run(self.cfg, run)
        self.assertEqual(self.tree(), before)

    def test_photos_become_an_event_of_their_own_named_like_the_others(self):
        self.move(['library/2025/09/2025_09_Japan/IMG_3.JPG'], {'event': 'Mt Fuji'})                   # its own month
        self.assertIn('library/2025/10/2025_10_Mt_Fuji/IMG_3.JPG', self.tree())
        self.move(['_other/saved/undated/meme.jpg'], {'event': 'Party', 'month': '2024-12'})           # no date: the month is given
        self.assertIn('library/2024/12/2024_12_Party/meme.jpg', self.tree())
        with self.assertRaises(ValueError):
            self.app.jobs.start_refile(['_other/saved/2024/sent.jpg'], {'event': 'X', 'month': '24-1'})

    def test_loose_files_by_each_photos_own_month_and_leaves_what_has_no_date(self):
        result = self.move(['library/2025/09/2025_09_Japan/IMG_3.JPG', '_other/saved/2024/sent.jpg', '_other/saved/undated/meme.jpg'], {'loose': True})
        self.assertEqual([f['src'] for f in result['failed']], ['_other/saved/undated/meme.jpg'])
        tree = self.tree()
        self.assertIn('library/2025/10/IMG_3.JPG', tree)
        self.assertIn('library/2024/05/sent.jpg', tree)
        self.assertIn('_other/saved/undated/meme.jpg', tree)

    def test_photos_go_to_other_by_year_and_to_trash_under_where_they_were(self):
        self.move(['library/2025/09/2025_09_Japan/IMG_2.JPG'], {'other': 'screenshots'})
        self.move(['library/2025/09/2025_09_Japan/IMG_3.JPG'], {'trash': True})
        tree = self.tree()
        self.assertIn('_other/screenshots/2025/IMG_2.JPG', tree)
        self.assertIn('_trash/library/2025/09/2025_09_Japan/IMG_3.JPG', tree)

    def test_only_filed_photos_move_and_only_to_a_real_place(self):
        self.put('_trash/old.jpg', 'old', '2025-09')
        japan = 'library/2025/09/2025_09_Japan/IMG_2.JPG'
        for rels, to in (([japan], {}), ([japan], {'folder': 'library/2025/09/Nowhere'}), ([japan], {'folder': '_inbox/loose'}),
                         ([japan], {'other': 'memes'}), (['_trash/old.jpg'], {'loose': True}), (['../x.jpg'], {'trash': True}),
                         ([], {'trash': True}), ([japan], {'folder': 'library/2025/09/2025_09_Japan'})):
            with self.assertRaises(ValueError, msg=(rels, to)):
                self.app.jobs.start_refile(rels, to)
        self.assertIsNone(self.app.jobs.status())

    def test_one_event_splits_photo_by_photo_into_mine_family_only_and_both(self):
        self.put('_family/2025_09_Japan_Trip/old.jpg', 'theirs', '2025-09')
        japan = 'library/2025/09/2025_09_Japan'
        before = self.tree()
        both = self.move([f'{japan}/IMG_1.HEIC'], {'family': '2025_09_Japan_Trip', 'copy': True})         # in both
        only = self.move([f'{japan}/IMG_2.JPG'], {'family': '_family/2025_09_Japan_Trip'})                # family only
        tree = self.tree()
        self.assertEqual((both['failed'], only['failed']), ([], []))
        for kept in ('IMG_1.HEIC', 'IMG_1.MOV', 'IMG_1.HEIC.xmp', 'IMG_3.JPG'):                         # IMG_3 is mine only: untouched
            self.assertIn(f'{japan}/{kept}', tree)
        self.assertNotIn(f'{japan}/IMG_2.JPG', tree)
        self.assertEqual([t for t in tree if t.startswith('_family/2025_09_Japan_Trip/')],
                         ['_family/2025_09_Japan_Trip/IMG_1.HEIC', '_family/2025_09_Japan_Trip/IMG_1.HEIC.xmp', '_family/2025_09_Japan_Trip/IMG_1.MOV',
                          '_family/2025_09_Japan_Trip/IMG_2.JPG', '_family/2025_09_Japan_Trip/old.jpg'])
        self.assertEqual((self.root / '_family/2025_09_Japan_Trip/IMG_1.HEIC').read_text(), 'still')
        run = self.app.jobs.run(both['run'])
        self.assertEqual({m['status'] for m in run['moves']}, {'copied'})
        self.assertEqual(self.app.jobs.runs()[0]['counts']['copied'], 0)       # newest first: the family-only move
        self.assertEqual(next(r for r in self.app.jobs.runs() if r['id'] == both['run'])['counts']['copied'], 3)
        with self.assertRaises(ValueError):                                     # already in both: nothing to copy
            self.app.jobs.start_refile([f'{japan}/IMG_1.HEIC'], {'family': '2025_09_Japan_Trip', 'copy': True})
        core.undo_run(self.cfg, self.app.jobs.run(only['run']))
        core.undo_run(self.cfg, run)
        self.assertEqual(self.tree(), before)

    def test_a_new_family_folder_keeps_the_family_shares_own_permissions(self):
        os.makedirs(self.root / '_family', exist_ok=True)
        os.chmod(self.root / '_family', 0o755)
        self.move(['library/2025/09/2025_09_Japan/IMG_2.JPG'], {'family': 'New_Folder', 'copy': True})
        mode = stat.S_IMODE(os.stat(self.root / '_family/New_Folder').st_mode)
        self.assertNotEqual(mode, 0o700)          # the owner's private mode is for the personal folder only

    def test_undo_takes_away_a_family_folder_the_run_made_and_leaves_the_familys_own(self):
        os.makedirs(self.root / '_family/Their_Empty_Folder')                  # the family's own, empty on purpose
        os.makedirs(self.root / '_family/2025_09_Japan_Trip')
        japan = 'library/2025/09/2025_09_Japan'
        both = self.move([f'{japan}/IMG_1.HEIC'], {'family': '2025_Trips/Japan', 'copy': True})     # two new folders
        only = self.move([f'{japan}/IMG_2.JPG'], {'family': '2025_09_Japan_Trip'})                # one that exists
        core.undo_run(self.cfg, self.app.jobs.run(only['run']))
        core.undo_run(self.cfg, self.app.jobs.run(both['run']))
        left = sorted(p.name for p in (self.root / '_family').iterdir())
        self.assertEqual(left, ['2025_09_Japan_Trip', 'Their_Empty_Folder'])
        self.assertIn(f'{japan}/IMG_2.JPG', self.tree())

    def test_family_folder_names_stay_inside_the_family_share(self):
        japan = 'library/2025/09/2025_09_Japan/IMG_2.JPG'
        for name in ('', '_family', '../x', '_duplicates', '_family/_trash', '.hidden', '#recycle', 'a//b'):
            with self.assertRaises(ValueError, msg=name):
                self.app.jobs.start_refile([japan], {'family': name})

    def test_an_inbox_photo_can_be_placed_by_hand_with_its_clip(self):
        self.put('_inbox/phone/IMG_9.HEIC', 'still', '2025-09')
        self.put('_inbox/phone/IMG_9.MOV', 'clip', '2025-09')
        self.sync_dates()
        self.move(['_inbox/phone/IMG_9.HEIC'], {'folder': 'library/2025/09/2025_09_Japan'})
        self.assertIn('library/2025/09/2025_09_Japan/IMG_9.HEIC', self.tree())
        self.assertIn('library/2025/09/2025_09_Japan/IMG_9.MOV', self.tree())

    def test_the_routes_list_and_move(self):
        call = lambda m, p, body=None, query=None: self.app.route(m, p, query or {}, body or {})
        self.assertEqual(len(call('GET', '/api/filed')[1]['events']), 2)
        self.assertEqual(call('GET', '/api/filed/files', query={'path': ['_other/saved']})[1]['total'], 2)
        self.assertEqual(call('POST', '/api/filed/move', {'paths': ['_other/saved/2024/sent.jpg'], 'to': {'loose': True}})[0], 202)
        for _ in range(200):                     # let the move finish before the folder is cleaned away
            if self.app.jobs.status()['state'] != 'running':
                break
            time.sleep(0.02)

    def test_google_and_iphone_sidecars_go_with_their_photo_and_may_be_listed(self):
        japan = 'library/2025/09/2025_09_Japan/'
        for name in ('IMG_2.JPG.json', 'IMG_2.JPG.supplemental-metadata.json', 'IMG_1.AAE', 'IMG_1.json'):
            self.put(japan + name, 'data')
        self.put(japan + 'IMG_20.JPG.json', 'not IMG_2')
        result = self.move([japan + 'IMG_2.JPG', japan + 'IMG_2.JPG.json', japan + 'IMG_1.HEIC'], {'event': 'Kyoto', 'month': '2025-09'})
        self.assertEqual(result['failed'], [])
        self.assertEqual([t for t in self.tree() if 'Kyoto' in t], [f'library/2025/09/2025_09_Kyoto/{n}' for n in (
            'IMG_1.AAE', 'IMG_1.HEIC', 'IMG_1.HEIC.xmp', 'IMG_1.MOV', 'IMG_1.json', 'IMG_2.JPG', 'IMG_2.JPG.json', 'IMG_2.JPG.supplemental-metadata.json')])
        self.assertIn(japan + 'IMG_20.JPG.json', self.tree())


class TidyEvents(Library):
    """Renames and merges offered for the event folders there are, applied only when asked."""

    def setUp(self):
        super().setUp()
        self.app = server.App(self.cfg)
        lib = 'library/2025/05/2025_05_Houston/'                       # one day, named for its month
        for n in range(3):
            self.put(f'{lib}D{n}.JPG', f'day {n}', f'2025:05:20 1{n}:00:00')
        self.put(lib + 'D0.MOV', 'its clip', '2025:05:20 10:00:00')
        hal = 'library/2026/11/2026_11_01_Houston/'                     # named for the morning after
        self.put(hal + 'H0.JPG', 'fri', '2026:10:30 21:00:00')
        self.put(hal + 'H1.JPG', 'sat late', '2026:11:01 02:00:00')
        self.put('library/2026/10/2026_10_31_Halloween/C0.JPG', 'costume', '2026:10:31 20:00:00')
        trip = 'library/2026/10/2026_10_Peru/'                          # a trip, with a concert day inside it
        for n, d in enumerate((5, 9, 12)):
            self.put(f'{trip}P{n}.JPG', f'peru {n}', f'2026:10:{d:02d} 12:00:00')
        self.put('library/2026/10/2026_10_10_BTS_Concert/B0.JPG', 'bts', '2026:10:10 21:00:00')
        self.sync_dates()

    def wait(self):
        for _ in range(200):
            job = self.app.jobs.status()
            if job['state'] != 'running':
                self.assertEqual(job['state'], 'done', job)
                return job['result']
            time.sleep(0.02)
        self.fail('the job never finished')

    def test_renames_and_merges_are_offered_and_a_day_inside_a_trip_is_left_alone(self):
        found = {s['id']: s for s in tidy.suggestions(self.cfg, fresh=True)}
        day = found['day:library/2025/05/2025_05_Houston']
        self.assertEqual((day['to'], day['photos']), ({'event': '2025_05_20_Houston', 'month': '2025-05'}, 3))
        date = found['date:library/2026/11/2026_11_01_Houston']
        self.assertEqual(date['to'], {'event': '2026_10_30_Houston', 'month': '2026-10'})
        merges = [s for s in found.values() if s['kind'] == 'merge']
        self.assertEqual([(s['paths'], s['target']) for s in merges],
                         [(['library/2026/10/2026_10_31_Halloween'], 'library/2026/11/2026_11_01_Houston')])
        self.assertFalse(any('BTS' in i for i in found))                # inside Peru: kept apart on purpose

    def test_applying_one_is_an_undoable_run_and_a_dismissed_one_stays_gone(self):
        call = lambda m, p, body=None, query=None: self.app.route(m, p, query or {}, body or {})
        before = self.tree()
        self.assertEqual(call('POST', '/api/events/tidy', {'id': 'day:library/2025/05/2025_05_Houston'})[0], 202)
        result = self.wait()
        self.assertEqual([t for t in self.tree() if '2025/05' in t],
                         [f'library/2025/05/2025_05_20_Houston/{n}' for n in ('D0.JPG', 'D0.MOV', 'D1.JPG', 'D2.JPG')])
        core.undo_run(self.cfg, self.app.jobs.run(result['run']))
        self.assertEqual(self.tree(), before)
        call('POST', '/api/events/tidy', {'id': 'merge:library/2026/10/2026_10_31_Halloween>library/2026/11/2026_11_01_Houston', 'action': 'dismiss'})
        ids = [s['id'] for s in call('GET', '/api/events/tidy', query={'fresh': ['1']})[1]['suggestions']]
        self.assertNotIn('merge:library/2026/10/2026_10_31_Halloween>library/2026/11/2026_11_01_Houston', ids)
        with self.assertRaises(ValueError):
            call('POST', '/api/events/tidy', {'id': 'merge:nothing'})

    def test_a_card_shows_its_cover_file_with_a_version_and_a_video_only_event_shows_its_video(self):
        self.put('library/2024/01/2024_01_Clips/V0.MOV', 'only a video', '2024:01:02 10:00:00')
        found = {e['path']: e for e in browse.folders(self.cfg)['events']}
        self.assertEqual(found['library/2024/01/2024_01_Clips']['cover'], 'library/2024/01/2024_01_Clips/V0.MOV')
        houston = found['library/2025/05/2025_05_Houston']
        self.assertTrue(houston['cover'].endswith('.JPG') and houston['version'])


class PlaceFolders(Library):
    """A trip to more than one place: a folder for each inside the event."""

    PERU, CUSCO, LIMA = 'library/2026/10/2026_10_Peru/', (-13.518, -71.978), (-12.056, -77.05)

    def setUp(self):
        super().setUp()
        self.app = server.App(self.cfg)
        self.facts = {}
        for n in range(20):
            self.shot(f'{self.PERU}C{n:02d}.JPG', f'2026-10-03 10:{n:02d}:00', self.CUSCO)
            self.shot(f'{self.PERU}L{n:02d}.JPG', f'2026-10-11 10:{n:02d}:00', self.LIMA)
        self.put(self.PERU + 'C00.MOV', 'its clip', '2026:10:03 10:00:00')
        self.put(self.PERU + 'C00.JPG.xmp', 'sidecar')
        self.shot(self.PERU + 'N1.JPG', '2026-10-03 12:00:00', None)       # two hours after Cusco
        self.shot(self.PERU + 'N2.JPG', '2026-10-07 12:00:00', None)       # days from anything
        real = core.read_facts
        blank = {'t': '', 'gps': None, 'cam': '', 'w': 0, 'h': 0, 'note': ''}

        def read(paths, *a, **k):
            return {q: self.facts.get(os.path.basename(q)) or blank for q in paths}
        core.read_facts = read
        self.addCleanup(setattr, core, 'read_facts', real)

    def shot(self, rel, t, gps):
        self.put(rel, rel)
        self.facts[os.path.basename(rel)] = {'t': t, 'gps': gps, 'cam': 'iPhone', 'w': 4, 'h': 3, 'note': ''}

    wait = TidyEvents.wait

    def call(self, method, path, body=None, query=None):
        return self.app.route(method, path, query or {}, body or {})

    def split(self):
        return next((s for s in tidy.suggestions(self.cfg, fresh=True) if s['kind'] == 'places'), None)

    def test_a_trip_to_two_places_is_split_with_your_names_and_undone(self):
        before, s = self.tree(), self.split()
        self.assertEqual([p['photos'] for p in s['places']], [21, 20])       # the one with no position went with Cusco
        self.assertNotIn('of', self.call('GET', '/api/events/tidy')[1]['suggestions'][0])
        cusco, lima = (p['name'] for p in s['places'])
        self.call('POST', '/api/events/tidy', {'id': s['id'], 'names': {cusco: 'cusco', lima: 'Lima'}})
        result, tree = self.wait(), self.tree()
        self.assertEqual(result['failed'], [])
        for name in ('Cusco/C00.JPG', 'Cusco/C00.MOV', 'Cusco/C00.JPG.xmp', 'Cusco/N1.JPG', 'Lima/L19.JPG', 'N2.JPG'):
            self.assertIn(self.PERU + name, tree)
        event = next(e for e in browse.folders(self.cfg)['events'] if 'Peru' in e['path'])
        self.assertEqual([(p['name'], p['photos']) for p in event['places']], [('Cusco', 22), ('Lima', 20)])
        self.assertEqual(browse.files(self.cfg, self.PERU + 'Lima')['total'], 20)
        self.assertIsNone(self.split())                                     # nothing more to offer
        core.undo_run(self.cfg, self.app.jobs.run(result['run']))
        self.assertEqual(self.tree(), before)

    def test_an_empty_name_leaves_those_photos_in_the_trip(self):
        s = self.split()
        rels, to = tidy.files_of(self.cfg, s['id'], {s['places'][1]['name']: ' '})
        self.assertEqual((len(rels), {os.path.basename(r)[0] for r in rels}), (21, {'C', 'N'}))
        with self.assertRaises(ValueError):
            tidy.files_of(self.cfg, self.split()['id'], {p['name']: '' for p in s['places']})

    def test_one_place_or_one_day_is_not_split(self):
        for name in list(self.facts):
            if name[0] == 'L':
                self.facts[name]['gps'] = (self.CUSCO[0] + 0.05, self.CUSCO[1])
        self.assertIsNone(self.split())

    def test_photos_that_come_later_join_the_places_there_are(self):
        s = self.split()
        self.app.jobs.start_refile(*tidy.files_of(self.cfg, s['id'], {s['places'][0]['name']: 'Cusco', s['places'][1]['name']: 'Lima'}))
        self.wait()
        for n in range(5):
            self.shot(f'{self.PERU}X{n}.JPG', f'2026-10-11 15:0{n}:00', self.LIMA)
        self.assertEqual(self.split()['places'], [{'name': 'Lima', 'photos': 5, 'new': False}])

    def test_moving_by_hand_into_a_place_and_a_whole_event_keeps_its_places(self):
        event = self.PERU.rstrip('/')
        media = lambda rel: [self.cfg.rel(p) for p in core.files_under(self.cfg.abs(rel)) if core.is_media(p)]
        moves, _ = browse.moves(self.cfg, [self.PERU + 'L00.JPG'], {'folder': event, 'place': 'machu picchu'})
        self.assertEqual([m['dst'] for m in moves], [self.PERU + 'Machu_Picchu/L00.JPG'])
        self.app.jobs.start_refile([self.PERU + 'L00.JPG'], {'folder': event, 'place': 'Lima'})
        self.wait()
        renamed, _ = browse.moves(self.cfg, media(event), {'event': '2026_10_Peru_Trek'})
        self.assertIn('library/2026/10/2026_10_Peru_Trek/Lima/L00.JPG', [m['dst'] for m in renamed])
        family, _ = browse.moves(self.cfg, media(event), {'family': '2026_10_Peru', 'copy': True})
        self.assertIn('_family/2026_10_Peru/Lima/L00.JPG', [m['dst'] for m in family])
        part, _ = browse.moves(self.cfg, [self.PERU + 'Lima/L00.JPG'], {'event': '2026_10_Food'})
        self.assertEqual([m['dst'] for m in part], ['library/2026/10/2026_10_Food/L00.JPG'])
        out, _ = browse.moves(self.cfg, [self.PERU + 'Lima/L00.JPG'], {'folder': event})
        self.assertEqual([m['dst'] for m in out], [self.PERU + 'L00.JPG'])
        for bad in ({'folder': event, 'place': '../trek/..'}, {'folder': event + '/Lima', 'place': 'Inner'}, {'folder': event, 'place': '05'}):
            if bad['place'] == '../trek/..':
                self.assertEqual(browse.moves(self.cfg, [self.PERU + 'L01.JPG'], bad)[0][0]['dst'], self.PERU + 'Trek/L01.JPG')
                continue
            with self.assertRaises(ValueError):
                browse.moves(self.cfg, [self.PERU + 'L01.JPG'], bad)


class Pairs(unittest.TestCase):
    def test_pairing_is_by_folder_and_name(self):
        self.assertEqual(pairs.pairs(['/a/IMG_1.HEIC', '/a/IMG_1.MOV', '/b/IMG_1.MOV', '/a/IMG_2.MOV']),
                         {'/a/IMG_1.MOV': '/a/IMG_1.HEIC'})

    def test_a_google_takeout_mp4_is_the_clip_of_its_still(self):
        self.assertEqual(pairs.pairs(['/a/IMG_1.JPG', '/a/IMG_1.MP4', '/a/VID_2.MP4']), {'/a/IMG_1.MP4': '/a/IMG_1.JPG'})
        self.assertEqual(pairs.filed('/a/IMG_1.MP4'), ('/a/IMG_1', '.MP4'))

    def test_two_stills_with_one_name_pair_with_neither(self):
        self.assertEqual(pairs.pairs(['/a/IMG_1.HEIC', '/a/IMG_1.JPG', '/a/IMG_1.MOV']), {})


class Api(Library):
    def setUp(self):
        super().setUp()
        self.app = server.App(self.cfg)

    def call(self, method, path, body=None, query=None):
        return self.app.route(method, path, query or {}, body or {})

    def wait(self):
        for _ in range(200):
            job = self.app.jobs.status()
            if job['state'] != 'running':
                return job
            time.sleep(0.02)
        self.fail('the job never finished')

    def test_plan_review_apply_undo_over_the_routes(self):
        self.put('_inbox/loose/IMG_1.HEIC', 'a', '2025-06')
        self.put('_inbox/loose/IMG_1.MOV', 'b', '2025-06')
        self.put('_inbox/loose/IMG_2.JPG', 'c', '2025-07')
        self.sync_dates()
        status, doc = self.call('POST', '/api/plans', {'kind': 'sort'})
        self.assertEqual(status, 202)
        job = self.wait()
        self.assertEqual(job['state'], 'done', job)
        plan_id = job['result']['plan']
        status, plan = self.call('GET', f'/api/plans/{plan_id}')
        self.assertEqual((plan['moves'], plan['selected']), (3, 0))                 # nothing ticked to start with
        with self.assertRaises(ValueError):
            self.call('POST', f'/api/plans/{plan_id}/apply')
        _, listing = self.call('GET', f'/api/plans/{plan_id}/moves', query={'limit': ['2']})
        self.assertEqual((listing['total'], len(listing['moves'])), (2, 2))      # a Live Photo is one row
        self.assertEqual((plan['photos'], plan['selected_photos']), (2, 0))
        # tick everything, untick IMG_2, then apply
        self.call('PATCH', f'/api/plans/{plan_id}', {'all': True})
        self.call('PATCH', f'/api/plans/{plan_id}', {'groups': ['m2'], 'selected': False})
        self.assertEqual(self.call('GET', f'/api/plans/{plan_id}')[1]['selected'], 2)
        self.call('POST', f'/api/plans/{plan_id}/apply')
        job = self.wait()
        self.assertEqual(job['state'], 'done', job)
        self.assertEqual(self.tree(), ['_inbox/loose/IMG_2.JPG', 'library/2025/06/IMG_1.HEIC',
                                       'library/2025/06/IMG_1.MOV'])
        status, plan = self.call('GET', f'/api/plans/{plan_id}')        # the rest of the scan stays open
        self.assertEqual((plan['applied'], plan['moves'], plan['selected']), (None, 1, 0))
        run_id = job['result']['run']
        self.assertEqual(self.call('GET', '/api/runs')[1]['runs'][0]['counts']['moved'], 2)
        self.call('POST', f'/api/runs/{run_id}/undo')
        self.assertEqual(self.wait()['state'], 'done')
        self.assertEqual(len(self.tree()), 3)
        self.assertTrue(all(t.startswith('_inbox/') for t in self.tree()))

    def test_apply_takes_only_what_the_filter_shows_and_the_scan_carries_on(self):
        self.put('_inbox/loose/IMG_1.HEIC', 'a', '2025-06')
        self.put('_inbox/loose/IMG_1.MOV', 'b', '2025-06')
        self.put('_inbox/loose/Screenshot.PNG', 'c', '2025-07')
        self.put('_inbox/loose/IMG_3.JPG', 'd', '2025-07')
        self.sync_dates()
        self.call('POST', '/api/plans', {'kind': 'sort'})
        plan_id = self.wait()['result']['plan']
        self.call('PATCH', f'/api/plans/{plan_id}', {'all': True})               # ticked everywhere
        self.call('POST', f'/api/plans/{plan_id}/apply', {'filter': {'types': ['mov']}})
        self.assertEqual(self.wait()['state'], 'done')
        # the clip was shown, so its still went with it; the PNG and JPG were not shown and stay
        self.assertEqual(self.tree(), ['_inbox/loose/IMG_3.JPG', '_inbox/loose/Screenshot.PNG',
                                       'library/2025/06/IMG_1.HEIC', 'library/2025/06/IMG_1.MOV'])
        _, plan = self.call('GET', f'/api/plans/{plan_id}')
        self.assertEqual((plan['applied'], plan['moves'], plan['selected']), (None, 2, 2))
        self.call('POST', f'/api/plans/{plan_id}/apply', {'filter': {'types': ['png']}})
        self.assertEqual(self.wait()['state'], 'done')
        self.assertIn('_other/screenshots/2025/Screenshot.PNG', self.tree())
        self.assertIn('_inbox/loose/IMG_3.JPG', self.tree())

    def test_what_is_shown_and_ticked_can_go_straight_to_trash_and_come_back(self):
        self.put('_inbox/loose/IMG_1.HEIC', 'a', '2025-06')
        self.put('_inbox/loose/IMG_1.MOV', 'b', '2025-06')
        self.put('_inbox/loose/blurry.JPG', 'c', '2025-07')
        self.sync_dates()
        self.call('POST', '/api/plans', {'kind': 'sort'})
        plan_id = self.wait()['result']['plan']
        self.call('PATCH', f'/api/plans/{plan_id}', {'all': True})
        self.call('POST', f'/api/plans/{plan_id}/apply', {'filter': {'q': 'blurry'}, 'trash': True})
        job = self.wait()
        self.assertEqual(job['state'], 'done', job)
        self.assertEqual(self.tree(), ['_inbox/loose/IMG_1.HEIC', '_inbox/loose/IMG_1.MOV', '_trash/_inbox/loose/blurry.JPG'])
        _, plan = self.call('GET', f'/api/plans/{plan_id}')
        self.assertEqual((plan['applied'], plan['moves']), (None, 2))
        self.call('POST', f'/api/runs/{job["result"]["run"]}/undo')
        self.assertEqual(self.wait()['state'], 'done')
        self.assertIn('_inbox/loose/blurry.JPG', self.tree())

    def test_applies_queue_while_one_runs_and_what_is_queued_leaves_the_list_at_once(self):
        for n, month in ((1, '2025-06'), (2, '2025-07'), (3, '2025-08')):
            self.put(f'_inbox/loose/IMG_{n}.JPG', str(n), month)
        self.sync_dates()
        self.call('POST', '/api/plans', {'kind': 'sort'})
        plan_id = self.wait()['result']['plan']
        self.call('PATCH', f'/api/plans/{plan_id}', {'all': True})
        gate, real = threading.Event(), core.apply_moves
        def slow(*a, **k):
            gate.wait(5)
            return real(*a, **k)
        with mock.patch.object(core, 'apply_moves', slow):
            self.call('POST', f'/api/plans/{plan_id}/apply', {'filter': {'q': 'IMG_1'}})
            _, page = self.call('GET', f'/api/plans/{plan_id}/moves')
            self.assertEqual(page['total'], 2)                               # IMG_1 is gone from the list already
            status, doc = self.call('POST', f'/api/plans/{plan_id}/apply', {'filter': {'q': 'IMG_2'}, 'trash': True})
            self.assertEqual((status, doc['job']['queued']), (202, 1))
            status, _ = self.call('PATCH', f'/api/plans/{plan_id}', {'groups': ['m2'], 'selected': False})
            self.assertEqual(status, 200)                                    # still choosing while it runs
            gate.set()
            job = self.wait()
        self.assertEqual((job['state'], len(job['result']['runs'])), ('done', 2), job)
        self.assertEqual(self.tree(), ['_inbox/loose/IMG_3.JPG', '_trash/_inbox/loose/IMG_2.JPG', 'library/2025/06/IMG_1.JPG'])
        _, plan = self.call('GET', f'/api/plans/{plan_id}')
        self.assertEqual((plan['applied'], plan['moves'], plan['pending']), (None, 1, 0))

    def test_a_range_of_moments_is_ticked_in_one_go(self):
        self.put('_inbox/loose/IMG_1.JPG', 'a', '2025-06')
        self.put('_inbox/loose/IMG_2.JPG', 'b', '2025-07')
        self.put('_inbox/loose/IMG_3.JPG', 'c', '2025-08')
        self.sync_dates()
        self.call('POST', '/api/plans', {'kind': 'sort'})
        plan_id = self.wait()['result']['plan']
        _, cards = self.call('GET', f'/api/plans/{plan_id}/moments')
        ids = [c['id'] for c in cards['moments']]
        self.call('PATCH', f'/api/plans/{plan_id}', {'moments': ids[:2], 'selected': True})
        _, cards = self.call('GET', f'/api/plans/{plan_id}/moments')
        self.assertEqual([c['selected'] for c in cards['moments']], [1, 1, 0])

    def test_the_ticked_filter_shows_only_what_is_ticked_and_unticking_it_clears_them(self):
        self.put('_inbox/loose/IMG_1.JPG', 'a', '2025-06')
        self.put('_inbox/loose/IMG_2.JPG', 'b', '2025-07')
        self.sync_dates()
        self.call('POST', '/api/plans', {'kind': 'sort'})
        plan_id = self.wait()['result']['plan']
        self.call('PATCH', f'/api/plans/{plan_id}', {'groups': ['m1'], 'selected': True})
        _, page = self.call('GET', f'/api/plans/{plan_id}/moves', query={'ticked': ['1']})
        self.assertEqual([m['src'] for m in page['moves']], ['_inbox/loose/IMG_2.JPG'])
        self.call('PATCH', f'/api/plans/{plan_id}', {'filter': {'ticked': True}, 'selected': False})
        self.assertEqual(self.call('GET', f'/api/plans/{plan_id}')[1]['selected'], 0)

    def test_a_move_that_fails_comes_back_unticked(self):
        self.put('_inbox/loose/IMG_1.JPG', 'a', '2025-06')
        self.put('_inbox/loose/IMG_2.JPG', 'b', '2025-07')
        self.sync_dates()
        self.call('POST', '/api/plans', {'kind': 'sort'})
        plan_id = self.wait()['result']['plan']
        self.call('PATCH', f'/api/plans/{plan_id}', {'all': True})
        self.put('library/2025/07/IMG_2.JPG', 'something else got there first')
        self.call('POST', f'/api/plans/{plan_id}/apply')
        job = self.wait()
        self.assertEqual(job['result']['failed'], 1, job)
        _, page = self.call('GET', f'/api/plans/{plan_id}/moves')
        self.assertEqual([(m['src'], m['selected']) for m in page['moves']], [('_inbox/loose/IMG_2.JPG', False)])

    def test_only_one_job_runs_at_a_time(self):
        gate = threading.Event()
        self.app.jobs.start('slow', lambda progress: gate.wait(5))
        with self.assertRaises(jobs.Busy):
            self.call('POST', '/api/plans', {'kind': 'sort'})
        gate.set()
        self.wait()

    def test_an_unknown_plan_is_a_404_not_a_path_walk(self):
        self.assertEqual(self.call('GET', '/api/plans/..%2f..%2fetc')[0], 404)
        with self.assertRaises(jobs.Missing):
            self.call('GET', '/api/plans/nosuchplan')
        self.assertEqual(self.call('GET', '/api/nope')[0], 404)

    def test_the_token_is_required_when_one_is_set(self):
        import http.client
        from http.server import ThreadingHTTPServer
        secured = server.App(self.cfg, token='s3cret')
        srv = ThreadingHTTPServer(('127.0.0.1', 0), server.handler(secured))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            def get(path, headers=None):
                c = http.client.HTTPConnection('127.0.0.1', srv.server_port)
                c.request('GET', path, headers=headers or {})
                r = c.getresponse()
                r.read()
                return r.status
            self.assertEqual(get('/api/status'), 401)
            self.assertEqual(get('/api/status', {'X-Autolab-Photos-Token': 'wrong'}), 401)
            self.assertEqual(get('/api/status', {'X-Autolab-Photos-Token': 's3cret'}), 200)
            self.assertEqual(get('/../../etc/passwd'), 404)
        finally:
            srv.shutdown()


if __name__ == '__main__':
    unittest.main()
