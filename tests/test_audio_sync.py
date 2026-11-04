from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from sam3d_funscript.audio_sync import apply_regions
from sam3d_funscript.editor import EditorStore, initialize, merge_projects, validate
from sam3d_funscript.processing_store import ProcessingStore
from sam3d_funscript.processing_timeline import normalize_plan, compile_jobs, run_timeline
from test_processing_timeline import fake_extract, info, region


class AudioSyncTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name); self.model = self.root/'model.bin'; self.model.write_bytes(b'model')
        self.info = info(); self.session = 'a'*32; self.editor = 'b'*32
        self.store = ProcessingStore(self.root/'processing'); self.editors = EditorStore(self.root)
        self.state = self.store.prepare(self.session, self.info, {'tracking': [
            region('first', 0, 1000), region('audio', 1000, 3000), region('last', 3000, 4000)]})
        self.extract = patch('sam3d_funscript.processing_timeline.extract_video', side_effect=fake_extract).start()
        self.addCleanup(patch.stopall)
        project, report = self.run_plan(self.state['plan'])
        self.project = initialize(project)
        for script in self.project['scripts'].values():
            script['actions'] = [dict(at=at, pos=pos) for at, pos in [(0,10),(1000,90),(2000,10),(3000,90),(4000,10)]]
        self.editors.write(self.editor, dict(revision=1, project=self.project))
        self.store.bind_editor(self.session, self.editor, report['result_path'])
        self.state = self.store.finish(self.session, 1, report, report['result_path'])
        self.plan = deepcopy(self.state['plan']); self.plan['tracking'][1]['audio_sync'] = True
        self.extract.reset_mock()

    def run_plan(self, plan, **kwargs):
        return run_timeline(self.info, plan, self.store.directory(self.session), str(self.model), **kwargs)

    def test_apply_clears_only_main_interval_and_retains_all_sources(self):
        saved = self.store.save(self.session, 1, self.plan)
        editor = self.editors.read(self.editor); project = editor['project']; validate(project)
        self.assertEqual(project['timeline']['sources'], self.project['timeline']['sources'])
        self.assertEqual(project['timeline']['tracks'], self.project['timeline']['tracks'])
        for axis, script in project['scripts'].items():
            inside = [p['pos'] for p in script['actions'] if 1000 <= p['at'] < 3000]
            self.assertTrue(inside); self.assertEqual(len(set(inside)), 1)
            self.assertEqual([p for p in script['actions'] if p['at'] < 999 or p['at'] >= 3000],
                             [p for p in self.project['scripts'][axis]['actions'] if p['at'] < 999 or p['at'] >= 3000])
            self.assertFalse(any(r['start'] < 3000 and r['end'] > 1000 for r in project['timeline']['main'][axis]['regions']))
        self.assertEqual(saved['audio_sync_updated']['editor_revision'], editor['revision'])
        self.assertTrue(saved['result_current'])
        self.assertEqual(project['metadata']['processing_timeline']['audio_sync_regions'][0]['id'], 'audio')
        # Reapplying a saved flag must not erase motion filled in later.
        project['scripts']['L0']['actions'].insert(3, dict(at=2000, pos=25))
        self.editors.save(self.editor, project, editor['revision'])
        before = self.editors.read(self.editor)
        self.store.save(self.session, saved['revision'], saved['plan'])
        self.assertEqual(self.editors.read(self.editor), before)

    def test_all_audio_sync_skips_models_and_builds_blank_main(self):
        plan = normalize_plan({'tracking': [region(audio_sync=True, method='image_motion',
            image_motion={'auto_target': True})]}, self.info)
        self.assertEqual(compile_jobs(plan, self.info), [])
        from sam3d_funscript.image_target import prepare_targets
        context = Mock(side_effect=AssertionError('Vision must not load'))
        self.assertEqual(prepare_targets(self.info, plan, self.root, 'all', context), plan)
        with patch('sam3d_funscript.image_motion.run_region', side_effect=AssertionError('Tracking must not run')), \
                patch('sam3d_funscript.processing_timeline._model_identity', side_effect=AssertionError('Pose model must not load')):
            for operation in ('all', 'unfinished', 'selected'):
                plan['selected_ids'] = ['r0']
                project, report = self.run_plan(plan, operation=operation, vision_context=context)
                validate(project)
                self.assertEqual(report['regions'][0]['state'], 'audio_sync')
                self.assertEqual(report['jobs'], [])
                self.assertEqual(len(set(p['pos'] for p in project['scripts']['L0']['actions'])), 1)
            automatic = normalize_plan({'tracking': [region(audio_sync=True, automatic={
                'version': 1, 'suggest': True, 'method': 'cotracker', 'vision_fallback': True,
                'people': [], 'review': []})]}, self.info)
            self.run_plan(automatic, vision_context=context)
        self.extract.assert_not_called(); context.assert_not_called()
        combined = merge_projects(self.project, project)
        self.assertEqual(combined['timeline']['sources'], self.project['timeline']['sources'])
        for script in combined['scripts'].values():
            self.assertEqual(len(set(p['pos'] for p in script['actions'])), 1)

    def test_rerun_keeps_reserved_gap_and_restores_tracking_after_unmark(self):
        saved = self.store.save(self.session, 1, self.plan)
        project = self.editors.read(self.editor)['project']
        incoming, report = self.run_plan(saved['plan'])
        self.assertEqual(next(r for r in report['regions'] if r['id']=='audio')['state'], 'audio_sync')
        combined = merge_projects(project, incoming); validate(combined)
        self.assertEqual(combined['scripts'], project['scripts'])
        self.assertEqual(combined['metadata']['processing_timeline']['audio_sync_regions'][0]['id'], 'audio')
        plan = deepcopy(saved['plan']); plan['tracking'][1]['audio_sync'] = False
        restored = self.store.save(self.session, saved['revision'], plan)
        self.assertEqual(self.editors.read(self.editor)['project']['metadata']['processing_timeline']['audio_sync_regions'], [])
        _, report = self.run_plan(restored['plan'], operation='unfinished')
        self.assertEqual(next(r for r in report['regions'] if r['id']=='audio')['state'], 'complete')
        self.extract.assert_not_called()

    def test_locked_main_rejects_clear_without_saving_half_the_change(self):
        editor = self.editors.read(self.editor)
        editor['project']['timeline']['main']['L0']['locked'] = True
        self.editors.write(self.editor, editor)
        before = self.store.read(self.session)
        with self.assertRaisesRegex(ValueError, 'Unlock Main'):
            self.store.save(self.session, 1, self.plan)
        self.assertEqual(self.store.read(self.session), before)
        self.assertEqual(self.editors.read(self.editor), editor)

    def test_legacy_saved_flag_clears_on_reapply_without_a_plan_edit(self):
        state = self.store.read(self.session); state['plan'] = self.plan; self.store.write(state)
        saved = self.store.save(self.session, state['revision'], self.plan)
        self.assertIn('audio_sync_updated', saved)
        project = self.editors.read(self.editor)['project']
        self.assertTrue(project['metadata']['processing_timeline']['audio_sync_regions'])
        self.assertFalse(apply_regions(project, self.plan))
