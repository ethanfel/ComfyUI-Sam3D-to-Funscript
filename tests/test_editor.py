import copy
import errno
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_core import fixture
from sam3d_funscript.core import build_project, default_config, export_project
from sam3d_funscript.timeline import combine_projects
from sam3d_funscript.editor import initialize, merge_projects, EditorStore, Conflict, blank_project, validate


class EditorTests(unittest.TestCase):
    def test_busy_network_rename_retries_without_losing_the_draft(self):
        with tempfile.TemporaryDirectory() as directory:
            store = EditorStore(directory); session = 'a' * 32
            store.save(session, self.initial, 0)
            project = copy.deepcopy(self.initial)
            project['scripts']['L0']['actions'][0]['pos'] = 17
            replace = Path.replace; attempts = []
            def busy_once(source, target):
                attempts.append(target)
                if len(attempts) == 1:
                    target.unlink()  # Observed SMB failure: old name disappears.
                    raise PermissionError(errno.EACCES, 'File is still open')
                return replace(source, target)
            with patch.object(Path, 'replace', busy_once), patch('sam3d_funscript.editor.time.sleep') as sleep:
                saved = store.save(session, project, 1)
            self.assertEqual(len(attempts), 2)
            sleep.assert_called_once_with(.1)
            self.assertEqual(saved['revision'], 2)
            self.assertEqual(store.read(session)['project'], project)
            self.assertFalse(store.path(session).with_suffix('.tmp').exists())

    def test_failed_rename_recovers_on_read_and_accepts_only_identical_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            store = EditorStore(directory); session = 'a' * 32
            store.save(session, self.initial, 0)
            project = copy.deepcopy(self.initial)
            project['scripts']['L0']['actions'][0]['pos'] = 17
            def blocked(source, target):
                target.unlink(missing_ok=True)
                raise PermissionError(errno.EACCES, 'File is still open')
            with patch.object(Path, 'replace', blocked), patch('sam3d_funscript.editor.time.sleep') as sleep:
                with self.assertRaises(PermissionError): store.save(session, project, 1)
                self.assertEqual(sleep.call_count, 5, 'Retries are bounded')
            pending = store.path(session).with_suffix('.tmp')
            self.assertEqual(json.loads(pending.read_text())['project'], project)
            # A cached stat can still say the missing JSON exists. Open it instead.
            with patch.object(Path, 'is_file', return_value=True):
                self.assertEqual(store.readable_path(session), store.path(session))
            saved = store.read(session)
            self.assertEqual(saved['revision'], 2)
            self.assertEqual(saved['project'], project)
            self.assertEqual(store.save(session, project, 1), saved)
            changed = copy.deepcopy(project)
            changed['scripts']['L0']['actions'][0]['pos'] = 29
            with self.assertRaises(Conflict): store.save(session, changed, 1)
            with self.assertRaises(Conflict): store.save(session, project, 0)
            self.assertEqual(store.read(session), saved)

    def test_missing_session_recovers_complete_temp_but_keeps_incomplete_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            store = EditorStore(directory); session = 'a' * 32
            state = store.save(session, self.initial, 0)
            path = store.path(session); temporary = path.with_suffix('.tmp')
            path.replace(temporary)
            self.assertEqual(EditorStore(directory).read(session), state)
            path.unlink(); temporary.write_text('{"revision":2,"project":')
            with self.assertRaisesRegex(OSError, 'unfinished editor save'): store.read(session)
            self.assertEqual(temporary.read_text(), '{"revision":2,"project":')
            self.assertFalse(path.exists())
            temporary.unlink()
            self.assertIsNone(store.read(session))

    def test_existing_snapshot_wins_over_uncommitted_temporary_file(self):
        with tempfile.TemporaryDirectory() as directory:
            store = EditorStore(directory); session = 'a' * 32
            state = store.save(session, self.initial, 0)
            temporary = store.path(session).with_suffix('.tmp')
            temporary.write_text('{"revision":2')
            self.assertEqual(store.read(session), state)
            self.assertEqual(store.readable_path(session), store.path(session))

    def test_unbounded_source_survives_saving_and_reprocessing_with_bounded_exports(self):
        project = copy.deepcopy(self.initial)
        track = project['timeline']['tracks'][0]
        track['curve_actions'] = [{'at': 0, 'pos': -70}, {'at': 300, 'pos': 170}, {'at': 900, 'pos': -20}]
        track['edited'] = True
        validate(project)
        with tempfile.TemporaryDirectory() as directory:
            store = EditorStore(directory)
            _, revision = store.export('a'*32, self.initial, lambda data: export_project(data, directory))
            store.save('a'*32, project, revision)
            saved = store.read('a'*32)['project']
            self.assertEqual(saved, project)
            path = export_project(saved, directory)
            self.assertEqual(json.loads(path.read_text())['timeline']['tracks'][0]['curve_actions'], track['curve_actions'])
            for script in Path(directory).rglob('*.funscript'):
                self.assertTrue(all(0 <= p['pos'] <= 100 for p in json.loads(script.read_text())['actions']))
        incoming = copy.deepcopy(self.mouth)
        incoming['raw'][0][0] += 1
        merged = merge_projects(project, initialize(incoming), preserve_main=True)
        self.assertEqual(merged['timeline']['tracks'][0], track)
        track.pop('edited')
        merged = merge_projects(project, initialize(incoming), preserve_main=True)
        self.assertNotIn('curve_actions', merged['timeline']['tracks'][0], 'new detection cannot retain an old editable curve')

    def test_source_curve_validation_does_not_relax_funscript_limits(self):
        for curve in ([], None, [{'at': -1, 'pos': 0}], [{'at': 0, 'pos': True}],
                      [{'at': 0, 'pos': float('inf')}], [{'at': 0, 'pos': .5}],
                      [{'at': 0, 'pos': 2**53}], [{'at': 0, 'pos': 50}, {'at': 0, 'pos': 51}]):
            project = copy.deepcopy(self.initial)
            project['timeline']['tracks'][0]['curve_actions'] = curve
            with self.subTest(curve=curve), self.assertRaises(ValueError):
                validate(project)
        for source in (True, False):
            project = copy.deepcopy(self.initial)
            script = project['timeline']['tracks'][0]['script'] if source else project['scripts']['L0']
            script['actions'][0]['pos'] = 150
            with self.subTest(source=source), self.assertRaises(ValueError):
                validate(project)

    def test_splitting_preserves_unbounded_source_detail_inside_each_new_section(self):
        from sam3d_funscript.processing_split import split_editor
        project = copy.deepcopy(self.initial)
        project['timeline']['sources'][0]['data']['metadata']['processing_region'] = {'id': 'region'}
        track = project['timeline']['tracks'][0]
        track['edited'] = True
        track['curve_actions'] = [{'at': 0, 'pos': -50}, {'at': 500, 'pos': 150},
                                  {'at': 1000, 'pos': -50}, {'at': 1500, 'pos': 150}, {'at': 2000, 'pos': -50}]
        groups = {'region': [{'id': 'region', 'name': 'first', 'start_ms': 0, 'end_ms': 1000},
                             {'id': 'second', 'name': 'second', 'start_ms': 1000, 'end_ms': 2000}]}
        split = split_editor(project, groups, {})
        self.assertEqual(len(split['timeline']['tracks']), 2)
        for child, points in zip(split['timeline']['tracks'], [track['curve_actions'][:3], track['curve_actions'][2:]]):
            self.assertEqual(child['curve_actions'], points)
            self.assertTrue(all(0 <= p['pos'] <= 100 for p in child['script']['actions']))
        self.assertEqual(split['scripts'], project['scripts'])
    def setUp(self):
        sequence = fixture(72)
        self.mouth = build_project(sequence, {'target_anchor': 'mouth'})
        self.hand = build_project(sequence, {'target_anchor': 'right_hand'})
        self.initial = initialize(copy.deepcopy(self.mouth))

    def test_reprocess_fills_blank_main_but_retains_authored_audio_axis(self):
        old=blank_project(self.mouth['metadata'])
        old['timeline']['main']['R1']['edited']=True
        old['scripts']['R1']['actions']=[{'at':0,'pos':13},{'at':500,'pos':83}]
        new=initialize(copy.deepcopy(self.mouth))
        for main in new['timeline']['main'].values(): main['processing_generated']=True
        merged=merge_projects(old,new,preserve_main=True)
        self.assertEqual(merged['scripts']['L0'],new['scripts']['L0'])
        self.assertEqual(merged['scripts']['R1'],old['scripts']['R1'])

    def test_reprocess_preserves_main_and_edited_source_tracks(self):
        old=copy.deepcopy(self.initial)
        old['timeline']['main']['L0']['processing_generated']=True
        old['timeline']['tracks'][0]['edited']=True
        old['timeline']['tracks'][0]['script']['actions'][0]['pos']=13
        new=initialize(copy.deepcopy(self.hand))
        new['timeline']['main']['L0']['processing_generated']=True
        merged=merge_projects(old,new,preserve_main=True)
        self.assertEqual(merged['scripts'],old['scripts'])
        self.assertEqual(merged['timeline']['main'],old['timeline']['main'])
        self.assertEqual(merged['timeline']['tracks'][0],old['timeline']['tracks'][0])
        self.assertNotEqual(merged['timeline']['latest'],old['timeline']['latest'])

    def test_audio_only_canvas_can_export_save_and_gain_detected_sources(self):
        canvas = blank_project(self.mouth['metadata'])
        canvas['metadata']['processing_timeline'] = {'session': 'c'*32, 'coverage': []}
        validate(canvas)
        self.assertFalse(any(canvas['valid']))
        self.assertEqual(canvas['timeline']['tracks'], [])
        self.assertEqual(canvas['timeline']['latest'], {})
        self.assertEqual(canvas['scripts']['L0']['actions'][0]['pos'], 50)
        with tempfile.TemporaryDirectory() as directory:
            store = EditorStore(directory); session = 'a'*32
            path, revision = store.export(session, canvas, lambda data: export_project(data, directory))
            self.assertEqual(json.loads(path.read_text()), canvas)
            draft = copy.deepcopy(canvas)
            draft['audio_patterns'] = {'sections': [{'id': 'beat_0', 'start_ms': 200, 'end_ms': 1000}]}
            draft['scripts']['L0']['actions'] = [{'at': 0, 'pos': 50}, {'at': 250, 'pos': 90}, {'at': 750, 'pos': 10}, {'at': 2000, 'pos': 50}]
            draft['timeline']['main']['L0']['edited'] = True
            store.save(session, draft, revision)
            store.export(session, canvas, lambda data: export_project(data, directory))
            self.assertEqual(store.read(session)['project'], draft, 'Prepare preserves audio and manual edits')
            incoming = copy.deepcopy(self.initial)
            incoming['metadata']['processing_timeline'] = {'session': 'c'*32, 'coverage': [[0, 2000]]}
            for main in incoming['timeline']['main'].values(): main['processing_generated'] = True
            store.export(session, incoming, lambda data: export_project(data, directory))
            merged = store.read(session)['project']
            self.assertNotIn('manual_only', merged['metadata'])
            self.assertEqual(len(merged['timeline']['tracks']), 1)
            self.assertEqual(merged['audio_patterns'], draft['audio_patterns'])
            self.assertEqual(merged['scripts']['L0'], draft['scripts']['L0'])
            self.assertEqual(merged['scripts']['L1'], incoming['scripts']['L1'])
            store.export(session, canvas, lambda data: export_project(data, directory))
            self.assertEqual(store.read(session)['project'], merged, 'Prepare retains actual detection coverage too')

    def test_linked_view_reads_the_latest_export_without_creating_another_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = EditorStore(root)
            session = 'a' * 32
            with self.assertRaisesRegex(ValueError, 'upstream'):
                store.export_path(session)
            path, _ = store.export(session, self.mouth, lambda data: export_project(data, root))
            before = store.read(session)
            self.assertEqual(store.export_path(session), path)
            self.assertEqual(store.read(session), before)
            newer, _ = store.export(session, self.mouth, lambda data: export_project(data, root))
            self.assertNotEqual(newer, path)
            self.assertEqual(store.export_path(session), newer)

    def test_auto_default_and_explicit_manual_calibration(self):
        self.assertEqual(default_config()['axis_settings']['L0']['component'], 'auto')
        self.assertTrue(self.mouth['config']['axis_settings']['L0']['auto_fit'])
        for i, axis in enumerate(('L1', 'L2', 'R0', 'R1', 'R2'), 1):
            self.assertEqual(self.mouth['config']['axis_settings'][axis], default_config()['axis_settings'][axis])
            self.assertEqual(default_config()['axis_settings'][axis]['component'], i % 3)
        for override in ({'range': .3}, {'component': 1}, {'center': 60}):
            config = build_project(fixture(), {'axis_settings': {'L0': override}})['config']['axis_settings']['L0']
            self.assertFalse(config['auto_fit'])
            for key, value in override.items(): self.assertEqual(config[key], value)

    def test_locked_main_and_source_survive_changed_geometry_and_new_input(self):
        previous = self.initial
        track = previous['timeline']['tracks'][0]
        track.update(locked=True, window=[200, 1800])
        track['script']['actions'] = [{'at': 220, 'pos': 17}, {'at': 1780, 'pos': 89}]
        track['patterns'] = [dict(id='pattern_0', name='Heartbeat', start=300, end=1000, before=[dict(at=400, pos=50)])]
        track['settings'].update(invert=True, center=37, range=.053)
        previous['timeline']['main']['L0'].update(locked=True, assembled=True, regions=[
            dict(source='project_0', axis='L0', start=200, end=1800, window=[200, 1800], settings=copy.deepcopy(track['settings']))])
        previous['scripts']['L0']['actions'] = [{'at': 0, 'pos': 28}, {'at': 2000, 'pos': 66}]
        previous['timeline']['main']['L0']['patterns'] = copy.deepcopy(track['patterns'])
        before = json.dumps(previous)
        changed = copy.deepcopy(self.mouth)
        changed['points'][0][0][0][0] += 42
        changed['scripts']['L0']['actions'][0]['pos'] = 1
        incoming = combine_projects({'project_0': changed, 'project_1': self.hand})
        merged = merge_projects(previous, incoming)
        self.assertEqual(json.dumps(previous), before, 'Do not mutate the saved draft while preparing a rerun')
        self.assertEqual(merged['timeline']['tracks'][0], track)
        self.assertEqual(merged['timeline']['main']['L0'], previous['timeline']['main']['L0'])
        self.assertEqual(merged['scripts']['L0'], previous['scripts']['L0'])
        self.assertEqual(merged['config']['axis_settings']['L0'], previous['config']['axis_settings']['L0'])
        self.assertEqual(merged['points'], previous['points'])
        self.assertEqual(len(merged['timeline']['tracks']), 2)
        self.assertEqual(merged['timeline']['tracks'][1]['source'], 'project_1')
        self.assertEqual(len(merged['timeline']['sources']), 3)
        self.assertEqual(merge_projects(merged, incoming), merged, 'Identical reruns must not add tracks or source revisions')
        disconnected = merge_projects(merged, self.hand)
        self.assertEqual(disconnected['timeline']['tracks'][0], track)
        self.assertEqual(disconnected['scripts']['L0'], previous['scripts']['L0'])

    def test_changed_inputs_refresh_unlocked_edited_lanes_but_do_not_recreate_deleted_rows(self):
        incoming = copy.deepcopy(self.mouth)
        incoming['scripts']['L0']['actions'][0]['pos'] = 3
        merged = merge_projects(self.initial, incoming)
        self.assertEqual(merged['scripts']['L0'], incoming['scripts']['L0'])
        self.assertEqual(merged['timeline']['tracks'][0]['script'], incoming['scripts']['L0'])
        self.initial['timeline']['tracks'][0]['edited'] = True
        self.initial['timeline']['main']['L0']['edited'] = True
        self.initial['timeline']['tracks'][0]['patterns'] = [dict(id='pattern_0', name='Heartbeat', start=300, end=1000, before=[])]
        self.initial['timeline']['main']['L0']['patterns'] = copy.deepcopy(self.initial['timeline']['tracks'][0]['patterns'])
        merged = merge_projects(self.initial, incoming)
        self.assertEqual(merged['timeline']['tracks'][0]['script'], incoming['scripts']['L0'])
        self.assertEqual(merged['scripts']['L0'], incoming['scripts']['L0'])
        self.assertFalse(merged['timeline']['tracks'][0].get('edited'))
        self.assertNotIn('patterns', merged['timeline']['tracks'][0])
        self.assertNotIn('patterns', merged['timeline']['main']['L0'])
        self.assertEqual(len(merged['timeline']['sources']), 1)
        self.initial['timeline']['tracks'] = []
        self.assertEqual(merge_projects(self.initial, incoming)['timeline']['tracks'], [])

    def test_processing_generated_main_refreshes_but_user_edits_and_locks_survive(self):
        previous = copy.deepcopy(self.initial)
        for main in previous['timeline']['main'].values():
            main.update(assembled=True, processing_generated=True)
        incoming = copy.deepcopy(previous)
        for axis in incoming['scripts']:
            incoming['scripts'][axis]['actions'] = [{'at': 0, 'pos': 12}, {'at': 2000, 'pos': 84}]
        # Join settings can change the generated main while all source poses and
        # calibrated source scripts remain identical.
        refreshed = merge_projects(previous, incoming)
        self.assertEqual(refreshed['scripts'], incoming['scripts'])
        for protection in ('edited', 'locked'):
            protected = copy.deepcopy(previous)
            protected['timeline']['main']['L0'][protection] = True
            protected['scripts']['L0']['actions'] = [{'at': 0, 'pos': 19}, {'at': 2000, 'pos': 67}]
            merged = merge_projects(protected, incoming)
            self.assertEqual(merged['scripts']['L0'], protected['scripts']['L0'])
            self.assertEqual(merged['scripts']['L1'], incoming['scripts']['L1'])

    def test_shortened_processing_trim_shrinks_only_unprotected_generated_extent(self):
        previous = copy.deepcopy(self.initial)
        previous['metadata']['processing_timeline'] = {'version': 1}
        for main in previous['timeline']['main'].values():
            main.update(assembled=True, processing_generated=True)
        incoming = copy.deepcopy(previous)
        incoming['metadata']['duration_ms'] = 1000
        for script in incoming['scripts'].values():
            script['actions'] = [{'at': 0, 'pos': 20}, {'at': 1000, 'pos': 80}]
        merged = merge_projects(previous, incoming)
        self.assertEqual(merged['metadata']['duration_ms'], 1000)
        for protection in ('edited', 'locked'):
            protected = copy.deepcopy(previous)
            protected['timeline']['main']['L0'][protection] = True
            self.assertEqual(merge_projects(protected, incoming)['metadata']['duration_ms'], previous['metadata']['duration_ms'])
        for protection, value in (('edited', True), ('locked', True), ('window', [1200,2000])):
            protected = copy.deepcopy(previous)
            protected['timeline']['tracks'][0][protection] = value
            self.assertEqual(merge_projects(protected, incoming)['metadata']['duration_ms'], previous['metadata']['duration_ms'])
        # Existing ordinary Motion Studio inputs still retain the longest ruler.
        normal = copy.deepcopy(previous)
        normal['metadata'].pop('processing_timeline')
        shorter = copy.deepcopy(incoming); shorter['metadata'].pop('processing_timeline')
        self.assertEqual(merge_projects(normal, shorter)['metadata']['duration_ms'], previous['metadata']['duration_ms'])

    def test_audio_blocks_survive_rerun_and_preserve_authored_extent(self):
        previous = copy.deepcopy(self.initial)
        previous['metadata']['processing_timeline'] = {'version': 1}
        for main in previous['timeline']['main'].values():
            main.update(assembled=True, processing_generated=True)
        incoming = copy.deepcopy(previous)
        incoming['metadata']['duration_ms'] = 1000
        for script in incoming['scripts'].values():
            script['actions'] = [{'at': 0, 'pos': 20}, {'at': 1000, 'pos': 80}]
        previous['audio_patterns'] = {'version': 1, 'name': 'drums.flac', 'offset_ms': -100,
            'analysis': {'duration_ms': 3000, 'bpm': 120, 'waveform': [0, 1],
                         'beats': [{'at': 500, 'strength': 1}], 'onsets': []},
            'sections': [{'id': 'beat_0', 'start': 1500, 'end': 2000,
                          'actions': [{'at': 1500, 'pos': 10}, {'at': 2000, 'pos': 90}]}]}
        before = copy.deepcopy(previous)
        merged = merge_projects(previous, incoming)
        self.assertEqual(merged['audio_patterns'], previous['audio_patterns'])
        self.assertEqual(merged['metadata']['duration_ms'], previous['metadata']['duration_ms'])
        self.assertEqual(previous, before)

    def processing_project(self, spans):
        from sam3d_funscript.processing_timeline import assemble_projects
        projects = []
        for identifier, start, end in spans:
            sequence = fixture(72)
            sequence.times_ms = sequence.times_ms / 2000 * (end-start) + start
            sequence.metadata.update(duration_ms=end, processing_coverage=[[start, end]],
                processing_region={'id': identifier, 'name': identifier})
            projects.append(build_project(sequence, {'target_anchor': 'mouth'}))
        result = assemble_projects(projects, {'join_ms': 100, 'gap_policy': 'hold'},
            {'end_ms': 10000, 'height': 200, 'width': 300, 'source': self.initial['metadata']['source']})
        for main in result['timeline']['main'].values():
            main['processing_generated'] = True
        return result

    def test_recreated_region_with_same_name_adds_a_distinct_current_detection(self):
        previous = self.processing_project([('old-zone', 1000, 3000)])
        incoming = self.processing_project([('new-zone', 1000, 3000)])
        for project in (previous, incoming):
            for source in project['timeline']['sources']:
                source['data']['metadata']['processing_region']['name'] = 'Tracking 31'
            for track in project['timeline']['tracks']:
                track['name'] = 'Tracking 31 · mouth'
        for main in previous['timeline']['main'].values():
            main['edited'] = True
        before = copy.deepcopy(previous)
        merged = merge_projects(previous, incoming)
        self.assertEqual(len(merged['timeline']['tracks']), 2)
        old, new = merged['timeline']['tracks']
        self.assertEqual(old, before['timeline']['tracks'][0])
        self.assertEqual(old['name'], new['name'])
        self.assertNotEqual(old['source'], new['source'])
        self.assertEqual(list(merged['timeline']['latest'].values()), [new['source']])
        self.assertEqual(merged['scripts'], before['scripts'])
        self.assertEqual(previous, before)
        self.assertEqual(merge_projects(merged, incoming), merged)

    def test_edited_processing_main_adds_missing_sections_and_preserves_existing_curves(self):
        previous = self.processing_project([('first', 1000, 3000)])
        for axis, main in previous['timeline']['main'].items():
            main['edited'] = True
            for action in previous['scripts'][axis]['actions']:
                if 1200 <= action['at'] < 2800:
                    action['pos'] = 100-action['pos']
        incoming = self.processing_project([('first', 1000, 3000), ('new', 6000, 8000)])
        before = copy.deepcopy(previous)
        merged = merge_projects(previous, incoming)
        for axis in merged['scripts']:
            self.assertEqual([r['name'] for r in merged['timeline']['main'][axis]['regions']], ['first', 'new'])
            old_points = {a['at']: a['pos'] for a in previous['scripts'][axis]['actions']}
            points = {a['at']: a['pos'] for a in merged['scripts'][axis]['actions']}
            self.assertTrue(all(points[at] == pos for at, pos in old_points.items()))
            self.assertGreaterEqual(len([a for a in merged['scripts'][axis]['actions'] if 6000 < a['at'] < 8000]), 2)
            self.assertTrue(merged['timeline']['main'][axis]['edited'])
        self.assertEqual(previous, before)
        self.assertGreater(len([a for a in merged['scripts']['L0']['actions'] if 6000 < a['at'] < 8000]), 2)
        # Repeated exports do not duplicate sections or regenerate authored main.
        repeated = merge_projects(merged, incoming)
        self.assertEqual(repeated['scripts'], merged['scripts'])
        self.assertEqual(repeated['timeline']['main'], merged['timeline']['main'])

    def test_previously_skipped_source_row_can_fill_main_and_fill_between_existing_sections(self):
        previous = self.processing_project([('first', 1000, 3000), ('last', 8000, 9000)])
        incoming = self.processing_project([('first', 1000, 3000), ('missing', 5000, 6000), ('last', 8000, 9000)])
        # Reproduce the old bug: the source row exists but its main copy is absent.
        already_published = merge_projects(previous, incoming)
        already_published['scripts'] = copy.deepcopy(previous['scripts'])
        for axis, main in already_published['timeline']['main'].items():
            main.update(edited=True, regions=[r for r in main['regions'] if r['name'] != 'missing'])
        merged = merge_projects(already_published, incoming)
        for axis, main in merged['timeline']['main'].items():
            self.assertEqual([r['name'] for r in main['regions']], ['first', 'missing', 'last'])
            for action in previous['scripts'][axis]['actions']:
                if action['at'] < 5000 or action['at'] > 6000:
                    self.assertIn(action, merged['scripts'][axis]['actions'])

    def test_auto_insert_respects_locked_axes_patterns_and_authored_gap_motion(self):
        previous = self.processing_project([('first', 1000, 3000)])
        incoming = self.processing_project([('first', 1000, 3000), ('new', 6000, 8000)])
        for main in previous['timeline']['main'].values():
            main['edited'] = True
        previous['timeline']['main']['L0']['locked'] = True
        previous['timeline']['main']['L1']['patterns'] = [{'start': 6100, 'end': 7000}]
        previous['scripts']['L2']['actions'].insert(-1, {'at': 5000, 'pos': 27})
        merged = merge_projects(previous, incoming)
        for axis in ('L0', 'L1', 'L2'):
            self.assertEqual(merged['scripts'][axis], previous['scripts'][axis])
            self.assertEqual(merged['timeline']['main'][axis], previous['timeline']['main'][axis])
        self.assertEqual(len(merged['timeline']['main']['R0']['regions']), 2)

    def test_auto_insert_never_replaces_overlapping_sections_or_manual_whole_main(self):
        previous = self.processing_project([('first', 1000, 3000)])
        incoming = self.processing_project([('overlap', 2000, 4000), ('new', 6000, 8000)])
        for main in previous['timeline']['main'].values():
            main['edited'] = True
        previous['timeline']['main']['L1']['regions'][0].update(start=0, end=10000, join='whole')
        previous['timeline']['main']['L2']['regions'] = []
        merged = merge_projects(previous, incoming)
        self.assertEqual([r['name'] for r in merged['timeline']['main']['L0']['regions']], ['first', 'new'])
        for axis in ('L1', 'L2'):
            self.assertEqual(merged['scripts'][axis], previous['scripts'][axis])
        self.assertEqual([r['name'] for r in merged['timeline']['main']['L0']['regions']].count('first'), 1)

    def test_automatic_insert_cut_guards_stay_inside_the_new_section(self):
        from sam3d_funscript.editor import _insert_actions
        old = [{'at': 0, 'pos': 20}, {'at': 1000, 'pos': 20}]
        source = [{'at': 100, 'pos': 90}, {'at': 500, 'pos': 70}]
        points = {a['at']: a['pos'] for a in _insert_actions(old, source, 100, 500, 0)}
        self.assertEqual({at: points[at] for at in (0, 100, 500, 1000)}, {0: 20, 100: 20, 500: 20, 1000: 20})
        self.assertEqual(points[101], 90)
        self.assertEqual(points[499], 70)

    def test_unchanged_input_and_appended_anchor_preserve_unlocked_edits(self):
        previous = self.initial
        track = previous['timeline']['tracks'][0]
        track['edited'] = True
        track['script']['actions'][0]['pos'] = 13
        previous['timeline']['main']['L0']['edited'] = True
        previous['scripts']['L0']['actions'][0]['pos'] = 17
        merged = merge_projects(previous, combine_projects({'project_0': self.mouth, 'project_1': self.hand}))
        self.assertEqual(merged['timeline']['tracks'][0], track)
        self.assertEqual(merged['scripts']['L0'], previous['scripts']['L0'])
        self.assertEqual(len(merged['timeline']['tracks']), 2)
        self.assertEqual(merged['timeline']['latest'], {'project_0': 'project_0', 'project_1': 'project_1'})

    def test_cache_hit_and_browser_zero_roundtrip_do_not_replace_edits(self):
        self.initial['timeline']['sources'][0]['data']['raw'][0][0] = -0.0
        self.initial['timeline']['sources'][0]['data']['metadata'].update(cache_hit=False, cache_path='/old.npz', inference_seconds=15)
        self.initial['timeline']['tracks'][0]['script']['actions'][0]['pos'] = 14
        self.initial['timeline']['tracks'][0]['edited'] = True
        incoming = copy.deepcopy(self.mouth)
        incoming['raw'][0][0] = 0
        incoming['metadata'].update(cache_hit=True, cache_path='/new.npz', inference_seconds=0, performance={'time': 9})
        merged = merge_projects(self.initial, incoming)
        self.assertEqual(merged['timeline']['tracks'], self.initial['timeline']['tracks'])
        self.assertEqual(len(merged['timeline']['sources']), 1)

    def test_latest_identity_survives_reverting_input_and_restart_with_saved_versions(self):
        previous = self.initial
        previous['timeline']['tracks'][0]['locked'] = True
        changed = copy.deepcopy(self.mouth)
        changed['scripts']['L0']['actions'][0]['pos'] = 4
        merged = merge_projects(previous, changed)
        second = merged['timeline']['latest']['project_0']
        self.assertNotEqual(second, 'project_0')
        # Preserve the newer source on a second locked lane, then revert the input.
        track = copy.deepcopy(merged['timeline']['tracks'][0])
        track.update(id='track_1', source=second)
        merged['timeline']['tracks'].append(track)
        reverted = merge_projects(merged, self.mouth)
        restarted = initialize(json.loads(json.dumps(reverted)))
        self.assertEqual(restarted['timeline']['latest']['project_0'], 'project_0')
        self.assertEqual(len(restarted['timeline']['sources']), 2)
        self.assertEqual(merge_projects(restarted, self.mouth), restarted)

    def test_updated_anchor_names_preserve_custom_titles_and_composed_sections(self):
        for custom in (False, True):
            previous = copy.deepcopy(self.initial)
            track = previous['timeline']['tracks'][0]
            track.update(edited=True, custom_name=custom)
            main = previous['timeline']['main']['L0']
            main.update(assembled=True, regions=[dict(source='project_0', start=0, end=2000, axis='L0')])
            merged = merge_projects(previous, self.hand)
            self.assertEqual(merged['timeline']['main']['L0'], main)
            self.assertEqual(merged['scripts']['L0'], previous['scripts']['L0'])
            self.assertEqual(merged['timeline']['tracks'][0]['name'], track['name'] if custom else 'project_0 · right hand · person 0')

    def test_other_video_cannot_replace_any_locked_lane(self):
        incoming = copy.deepcopy(self.mouth)
        incoming['metadata']['source']['path'] = 'different.mp4'
        for target in (self.initial['timeline']['tracks'][0], self.initial['timeline']['main']['R2']):
            target['locked'] = True
            with self.assertRaisesRegex(ValueError, 'locked tracks from another video'):
                merge_projects(self.initial, incoming)
            target['locked'] = False
        self.assertEqual(merge_projects(self.initial, incoming)['metadata'], incoming['metadata'])

    def test_browser_roundtrip_does_not_change_video_or_create_source_versions(self):
        self.initial['metadata']['source']['mtime_ns'] = 1780595540152825100
        self.initial['timeline']['sources'][0]['data']['metadata']['source']['mtime_ns'] = 1780595540152825100
        self.initial['timeline']['tracks'][0]['locked'] = True
        browser = copy.deepcopy(self.initial)
        browser['metadata']['source']['mtime_ns'] = int(float(1780595540152825100))
        data = browser['timeline']['sources'][0]['data']
        data['metadata']['source']['mtime_ns'] = int(float(1780595540152825100))
        data['config']['smoothing_ms'] = int(data['config']['smoothing_ms'])
        merged = merge_projects(browser, self.initial)
        self.assertEqual(len(merged['timeline']['sources']), 1)
        self.assertEqual(merged['timeline']['tracks'], browser['timeline']['tracks'])

    def test_store_restart_conflicts_and_actual_export(self):
        session = 'a' * 32
        with tempfile.TemporaryDirectory() as root:
            store = EditorStore(root)
            self.initial['timeline']['main']['L0']['locked'] = True
            self.initial['scripts']['L0']['actions'] = [{'at': 0, 'pos': 12}, {'at': 1900, 'pos': 88}]
            store.save(session, self.initial, 0)
            with self.assertRaises(Conflict): store.save(session, self.mouth, 0)
            restarted = EditorStore(root)
            path, revision = restarted.export(session, self.hand, lambda p: export_project(p, root, 'locked'))
            self.assertEqual(revision, 2)
            self.assertEqual(json.loads((path.parent / 'locked.funscript').read_text()), self.initial['scripts']['L0'])
            self.assertTrue(json.loads(path.read_text())['timeline']['main']['L0']['locked'])
            self.assertIn('id="lockMain"', (path.parent / 'viewer.html').read_text())
            with self.assertRaises(ValueError): store.read('../elsewhere')
            with self.assertRaises(Conflict): store.save(session, self.initial, 1)

    def test_switch_video_archives_locked_edits_and_restores_them_after_restart(self):
        session = 'a' * 32
        with tempfile.TemporaryDirectory() as root:
            store = EditorStore(root)
            original = copy.deepcopy(self.initial)
            original['timeline']['tracks'][0].update(locked=True, name='Finished track')
            original['timeline']['main']['L0']['locked'] = True
            original['scripts']['L0']['actions'] = [{'at': 0, 'pos': 17}, {'at': 1900, 'pos': 73}]
            saved = store.save(session, original, 0)
            incoming = copy.deepcopy(self.hand)
            incoming['metadata']['source']['path'] = 'second-video.mp4'
            exporter = lambda data: export_project(data, root, 'switch')
            path, revision = store.export(session, incoming, exporter)
            self.assertEqual(revision, 2)
            self.assertEqual(json.loads(path.read_text())['metadata']['source'], incoming['metadata']['source'])
            self.assertEqual(store.read_video(session, original), saved)
            self.assertFalse(any(t.get('locked') for t in store.read(session)['project']['timeline']['tracks']))
            with self.assertRaises(Conflict):
                store.save(session, original, saved['revision'])

            second = store.read(session)
            second['project']['timeline']['main']['L1']['locked'] = True
            second['project']['scripts']['L1']['actions'] = [{'at': 0, 'pos': 30}, {'at': 1900, 'pos': 60}]
            saved_second = store.save(session, second['project'], revision)
            store = EditorStore(root)
            _, restored_revision = store.export(session, self.mouth, exporter)
            restored = store.read(session)
            self.assertGreater(restored_revision, saved_second['revision'])
            self.assertEqual(restored['project']['scripts']['L0'], original['scripts']['L0'])
            self.assertEqual(restored['project']['timeline']['tracks'][0], original['timeline']['tracks'][0])
            self.assertTrue(restored['project']['timeline']['main']['L0']['locked'])
            self.assertEqual(store.read_video(session, incoming), saved_second)

            store.export(session, incoming, exporter)
            self.assertEqual(store.read(session)['project']['scripts']['L1'], saved_second['project']['scripts']['L1'])
            self.assertTrue(store.read(session)['project']['timeline']['main']['L1']['locked'])
            self.assertIsNone(store.read_video('b' * 32, original), 'separate nodes retain separate edit histories')

    def test_failed_source_switch_preserves_active_session_and_revision(self):
        with tempfile.TemporaryDirectory() as root:
            store = EditorStore(root); session = 'a' * 32
            self.initial['timeline']['tracks'][0]['locked'] = True
            before = store.save(session, self.initial, 0)
            incoming = copy.deepcopy(self.hand)
            incoming['metadata']['source']['path'] = 'second-video.mp4'
            def fail_export(project):
                raise OSError('export unavailable')
            with self.assertRaisesRegex(OSError, 'export unavailable'):
                store.export(session, incoming, fail_export)
            self.assertEqual(store.read(session), before)
            self.assertIsNone(store.read_video(session, self.initial))

    def test_video_archives_distinguish_replaced_files_and_normalize_browser_numbers(self):
        with tempfile.TemporaryDirectory() as root:
            store = EditorStore(root); session = 'a' * 32
            original = copy.deepcopy(self.initial)
            original['metadata']['source'].update(size=1000, mtime_ns=1780595540152825100)
            original['timeline']['main']['L0']['locked'] = True
            store.save(session, original, 0)
            replaced = copy.deepcopy(original)
            replaced['metadata']['source']['size'] = 2000
            replaced['timeline']['main']['L0']['locked'] = False
            store.export(session, replaced, lambda p: export_project(p, root))
            self.assertFalse(store.read(session)['project']['timeline']['main']['L0']['locked'])
            browser = copy.deepcopy(original)
            browser['metadata']['source']['mtime_ns'] = int(float(browser['metadata']['source']['mtime_ns']))
            self.assertEqual(store.read_video(session, browser)['project'], original)
            self.assertNotEqual(store.video_path(session, original), store.video_path(session, replaced))
