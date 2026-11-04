"""Shot-local recovery, confidence gates, cache reuse and authored-curve protection."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

from sam3d_funscript.automatic import prepare_automatic
from sam3d_funscript.automatic_fallback import NO_PERSON, clean_candidate
from sam3d_funscript.image_scene import validate_scene, analyze_scene
from sam3d_funscript.image_motion import measured_signal
from sam3d_funscript.processing_timeline import normalize_plan, run_timeline
from sam3d_funscript.draft_quality import candidate_evidence, reselect_main
from sam3d_funscript.vllm_client import HandoffError, Unavailable
from test_processing_timeline import info, region, fake_extract


def auto(**kwargs):
    return dict(version=1, suggest=True, people=[], review=[], vision_fallback=True, **kwargs)


def scene():
    return dict(scene='hand_motion', motion='repeated', single_shot=True, signal='distance', at_ms=800,
        target=dict(kind='hand', point=[100, 100], confidence=.9),
        reference=dict(kind='penis_base', point=[220, 180], confidence=.9), reason='Visible relative motion.')


def trajectories(info, region, *args):
    times = np.arange(region['start_ms'], region['end_ms'], 40.)
    seeds = np.array([region['image_motion']['target'], region['image_motion']['reference']])
    tracks = np.tile(seeds, (len(times), 1, 1))
    tracks[:, 0, 0] += 40*np.sin(2*np.pi*times/600)
    return dict(times_ms=times, target_count=1, tracks=tracks, seeds=seeds, visible=np.ones(tracks.shape[:2], bool), seconds=.01)


def assessment(sequence, region, person, anchor, project):
    clean = region['id'] == 'clean'
    return dict(score=.95 if clean else .1, score_version=1, curve_features=dict(stroke_strength=.9 if clean else .05,
        rhythm=.8, regularity=.8, smoothness=.9), inside_fraction=1., jump_fraction=0., tracking_score=1.,
        review=[] if clean else ['Weak movement'], person=person, anchor=anchor, suggested=False)


class FallbackTests(unittest.TestCase):
    def test_numpy_candidate_decisions_can_be_saved_as_json(self):
        for score,strength in ((.4,.8),(.8,.1),(.8,.8)):
            with self.subTest(score=score,strength=strength):
                candidate=dict(inside_fraction=np.float64(1.),jump_fraction=np.float64(0.),
                    score=np.float64(score),curve_features=dict(stroke_strength=np.float64(strength)))
                eligible=clean_candidate(candidate)
                self.assertIs(type(eligible),bool)
                self.assertEqual(json.loads(json.dumps({'eligible':eligible}))['eligible'],score>=.55 and strength>=.2)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); self.info = info()
        self.plan = normalize_plan({'tracking': [region(automatic=auto())]}, self.info)
        self.context = Mock(return_value=({'categories': [], 'tags': []}, {'base_url': 'http://vision.test/v1', 'llm_model': 'fixture'}))
        self.patches = [patch('sam3d_funscript.processing_timeline._model_identity', return_value='model'),
            patch('sam3d_funscript.processing_timeline.extract_video', side_effect=fake_extract),
            patch('sam3d_funscript.automatic.candidate_review', side_effect=assessment),
            patch('sam3d_funscript.automatic_fallback.resolve_checkpoint', return_value=None),
            patch('sam3d_funscript.automatic_fallback.analyze_scene', return_value=scene()),
            patch('sam3d_funscript.automatic_fallback.track_motion', side_effect=trajectories)]
        self.model, self.extract, self.score, _, self.vision, self.track = [p.start() for p in self.patches]
        self.patches.append(patch('sam3d_funscript.motion_review.review_projects'))
        self.patches[-1].start()
        self.addCleanup(lambda: [p.stop() for p in reversed(self.patches)])

    def run_plan(self, **kwargs):
        return run_timeline(self.info, self.plan, self.root, 'model', vision_context=self.context, **kwargs)

    def test_cotracker_only_never_resolves_or_runs_sam3d(self):
        self.plan['tracking'][0]['automatic']['method'] = 'cotracker'
        project, report = self.run_plan()
        self.model.assert_not_called(); self.extract.assert_not_called()
        self.vision.assert_called_once(); self.track.assert_called_once()
        self.assertEqual(project['config']['enabled_axes'], ['L0'])
        self.assertEqual(report['regions'][0]['vision_fallback']['status'], 'selected')

    def test_direct_pass_adds_to_saved_sam_pool_and_keeps_the_stronger_curve(self):
        for clean in (True, False):
            with self.subTest(clean=clean):
                self.root = self.root / str(clean)
                self.plan['tracking'][0]['automatic']['method']='sam3d'
                self.plan['tracking'][0]['automatic']['vision_fallback']=False
                self.score.side_effect=lambda sequence, region, person, anchor, project: assessment(
                    sequence, {**region, 'id':'clean' if clean else 'weak'}, person, anchor, project)
                sam, _ = self.run_plan()
                self.extract.reset_mock();self.model.reset_mock();self.vision.reset_mock();self.track.reset_mock()
                self.plan['tracking'][0]['automatic']['method']='cotracker'
                result, report = self.run_plan()
                self.extract.assert_not_called();self.model.assert_not_called()
                self.track.assert_called_once()

                sources=result['timeline']['sources']
                self.assertEqual(len(sources), 2)
                primary=[s for s in sources if s['data']['metadata']['processing_anchor']['primary']]
                self.assertEqual(len(primary),1)
                self.assertEqual(primary[0]['data']['config']['target_anchor'],'pelvis' if clean else 'image_motion')
                self.assertEqual(report['regions'][0]['state'],'complete')
                original=next(s for s in sources if s['data']['config']['target_anchor']=='pelvis')
                self.assertEqual(original['data']['scripts'],sam['timeline']['sources'][0]['data']['scripts'])
                again,_=self.run_plan()
                self.assertEqual(again['scripts'],result['scripts'])
                self.track.assert_called_once()


    def test_published_comparison_preserves_manual_main_and_both_source_sets(self):
        from test_processing_session import load_node_module
        node=load_node_module()
        self.plan['tracking'][0]['automatic']['vision_fallback']=False
        sam,_=self.run_plan()
        session='e'*32
        node.publish_motion(sam,session,self.root)
        store=node.EditorStore(self.root);editor=store.read(session)
        editor['project']['timeline']['main']['L0']['edited']=True
        editor['project']['scripts']['L0']['actions']=[{'at':0,'pos':23},{'at':4000,'pos':77}]
        saved=store.save(session,editor['project'],editor['revision'])
        self.plan['tracking'][0]['automatic']['method']='cotracker'
        result,_=self.run_plan()
        node.publish_motion(result,session,self.root,preserve_main=True,select_best=True)
        final=store.read(session)['project']
        self.assertEqual(final['scripts'],saved['project']['scripts'])
        self.assertEqual(final['timeline']['main'],saved['project']['timeline']['main'])
        latest=set(final['timeline']['latest'].values())
        self.assertEqual({s['data']['config']['target_anchor'] for s in final['timeline']['sources'] if s['id'] in latest}, {'pelvis','image_motion'})

    def test_direct_mode_keeps_reliable_nonperiodic_motion_as_reviewable_draft(self):
        self.plan['tracking'][0]['automatic']['method']='cotracker'
        def slow(*args):
            data=trajectories(*args)
            data['tracks'][:,0,0]=np.linspace(100,150,len(data['times_ms']))
            return data
        self.track.side_effect=slow
        project,report=self.run_plan()
        self.assertIsNotNone(project)
        self.assertEqual(report['regions'][0]['vision_fallback']['status'],'selected')
        self.assertIn('Little repeated movement',project['metadata']['automatic_candidate']['review'][-1])

    def test_all_visual_analysis_finishes_and_releases_before_tracking(self):
        self.info = info(end=8000)
        self.plan = normalize_plan({'tracking': [region('a', 0, 4000, automatic={**auto(), 'method':'cotracker'}),
            region('b', 4000, 8000, automatic={**auto(), 'method':'cotracker'})]}, self.info)
        events = []
        class Session:
            def __init__(self, *args): pass
            def __enter__(self): return self
            def __exit__(self, *args): events.append('released')
        def analyze(info, region, *args, **kwargs):
            events.append('vision:'+region['id'])
            return {**scene(), 'at_ms':region['start_ms']+800}
        def track(info, region, *args):
            events.append('track:'+region['id']); return trajectories(info,region,*args)
        self.vision.side_effect=analyze; self.track.side_effect=track
        with patch('sam3d_funscript.automatic_fallback.CompletionSession',Session): self.run_plan()
        self.assertEqual(events,['vision:a','vision:b','released','track:a','track:b'])

    def test_weak_curve_gets_relative_fallback_and_keeps_sam_candidates(self):
        before = deepcopy(self.plan)
        project, report = self.run_plan()
        sources = project['timeline']['sources']
        self.assertEqual(len(sources), 2)
        primary = [s for s in sources if s['data']['metadata']['processing_anchor']['primary']]
        self.assertEqual(primary[0]['data']['config']['target_anchor'], 'image_motion')
        self.assertEqual(len(primary), 1); self.assertEqual(self.plan, before)
        self.assertEqual(report['regions'][0]['vision_fallback']['status'], 'selected')
        self.assertEqual(self.track.call_args.args[1]['image_motion']['gap_mode'], 'hold')
        self.assertEqual(self.track.call_args.args[1]['start_ms'], 0)
        self.assertEqual(self.track.call_args.args[1]['end_ms'], 4000)
        state = json.loads(Path(report['state_path']).read_text())
        self.assertEqual(json.loads(Path(state['regions']['r0']['project_path']).read_text())['config']['target_anchor'], 'pelvis')
        for s in sources: s['data']['metadata']['automatic_candidate']['score_version'] = -1
        with patch('sam3d_funscript.draft_quality.candidate_review', side_effect=assessment):
            _, scores = candidate_evidence(project)
        self.assertTrue(scores[primary[0]['id']]['eligible'], 'rescoring uses image geometry rather than pose anchor indices')

    def test_multicut_good_scene_skips_vision_and_weak_scene_tracks_only_its_shot(self):
        self.info = info(end=8000)
        self.plan = normalize_plan({'tracking': [region('clean', 0, 4000, automatic=auto()), region('weak', 4000, 8000, automatic=auto())]}, self.info)
        self.vision.return_value = {**scene(), 'at_ms': 4800}
        project, report = self.run_plan()
        self.vision.assert_called_once(); self.context.assert_called_once()
        tracked = self.track.call_args.args[1]
        self.assertEqual((tracked['start_ms'], tracked['end_ms']), (4000, 8000))
        self.assertNotIn('vision_fallback', report['regions'][0])
        primary = [s for s in project['timeline']['sources'] if s['data']['metadata']['processing_anchor']['primary']]
        self.assertEqual([s['data']['config']['target_anchor'] for s in primary], ['pelvis', 'image_motion'])

    def test_cache_reuses_pose_vision_and_tracking_but_new_context_invalidates(self):
        self.run_plan(); self.run_plan()
        self.vision.assert_called_once(); self.track.assert_called_once(); self.extract.assert_called_once()
        self.context.return_value[0]['tags'].append('different')
        self.run_plan(); self.assertEqual(self.vision.call_count, 2)

    def test_locked_result_retains_selected_fallback_even_with_cache_disabled(self):
        first, _ = self.run_plan()
        self.plan['tracking'][0]['locked'] = True
        project, report = self.run_plan(use_cache=False)
        self.assertEqual(project['scripts'], first['scripts'])
        self.vision.assert_called_once(); self.track.assert_called_once()
        self.assertEqual(report['regions'][0]['state'], 'locked')

    def test_no_person_goes_directly_to_vision_instead_of_full_frame_pose_guess(self):
        self.plan['tracking'][0]['automatic']['review'] = [NO_PERSON]
        project, _ = self.run_plan()
        self.model.assert_not_called(); self.extract.assert_not_called(); self.vision.assert_called_once()
        self.assertEqual(project['config']['target_anchor'], 'image_motion')
        self.plan['tracking'][0]['locked'] = True
        locked, _ = self.run_plan(use_cache=False)
        self.assertEqual(project['scripts'], locked['scripts']); self.vision.assert_called_once()

    def test_static_or_unavailable_vision_keeps_completed_sam(self):
        self.vision.return_value = {**scene(), 'target': None, 'reference': None, 'scene': 'static', 'motion': 'static'}
        project, report = self.run_plan()
        self.track.assert_not_called(); self.assertEqual(len(project['timeline']['sources']), 1)
        self.assertEqual(report['regions'][0]['vision_fallback']['status'], 'review')
        self.vision.side_effect = Unavailable('Server busy')
        project, report = self.run_plan()
        self.assertEqual(report['regions'][0]['vision_fallback']['status'], 'error')
        self.assertEqual(len(project['timeline']['sources']), 1)

    def test_lost_tracking_is_retained_for_review_but_not_selected(self):
        def bad(*args):
            data = trajectories(*args); data['visible'][len(data['visible'])//3:] = False
            return data
        self.track.side_effect = bad
        project, report = self.run_plan()
        self.assertEqual(report['regions'][0]['vision_fallback']['status'], 'retained')
        image = next(s for s in project['timeline']['sources'] if s['data']['config']['target_anchor'] == 'image_motion')
        self.assertFalse(image['data']['metadata']['automatic_candidate']['eligible'])
        self.assertFalse(image['data']['metadata']['processing_anchor']['primary'])
        self.assertIsNone(reselect_main(project))

    def test_manual_disabled_locked_preferred_or_partial_region_never_calls_vision(self):
        for change in ({'locked': True}, {'enabled': False}, {'automatic': {**auto(), 'suggest': False}},
                       {'automatic': {**auto(), 'vision_fallback': False}}, {'automatic': {**auto(), 'preferred_anchor': 'pelvis'}}):
            with self.subTest(change=change):
                self.plan = normalize_plan({'tracking': [region(**{**dict(automatic=auto()), **change})]}, self.info)
                self.run_plan()
        self.plan = normalize_plan({'tracking': [region(automatic=auto())], 'selection': [0, 2000]}, self.info)
        self.run_plan(operation='selected')
        self.vision.assert_not_called()

    def test_cancel_and_gpu_handoff_errors_propagate(self):
        class Cancelled(Exception): pass
        def cancel():
            if self.vision.called: raise Cancelled()
        self.vision.side_effect = lambda *args, **kw: kw['check']()
        with self.assertRaises(Cancelled): self.run_plan(interrupt=cancel)
        self.vision.side_effect = HandoffError('Cannot release GPU')
        with self.assertRaises(HandoffError): self.run_plan()
        self.track.assert_not_called()


class SceneTests(unittest.TestCase):
    def test_pelvic_target_order_keeps_relative_vertical_direction(self):
        raw = {**scene(), 'sample': 0, 'scene': 'pelvic_motion', 'signal': 'auto',
            'target': dict(kind='penis_base', point=[500, 750], confidence=.9),
            'reference': dict(kind='pelvis', point=[500, 250], confidence=.85)}
        moving_reference = np.array([0., 10., 0., -10., 0.])
        camera = np.array([0., 4., 8., 4., 0.])
        for reversed_pair in (False, True):
            proposed = deepcopy(raw)
            if reversed_pair: proposed['target'], proposed['reference'] = proposed['reference'], proposed['target']
            before = deepcopy(proposed)
            result = validate_scene(proposed, [{}], (400, 400))
            self.assertEqual(proposed, before)
            self.assertEqual(result['target']['kind'], 'penis_base')
            self.assertEqual(result['reference']['kind'], 'pelvis')
            seeds = np.array([result['target']['point'], result['reference']['point']])
            tracks = np.tile(seeds, (len(camera), 1, 1))
            tracks[:, :, 1] += camera[:, None]
            tracks[:, 1, 1] += moving_reference
            data = dict(target_count=1, seeds=seeds, tracks=tracks, visible=np.ones(tracks.shape[:2], bool))
            values, _ = measured_signal(data, {'signal': 'vertical'}, (400, 400))
            np.testing.assert_allclose(values, moving_reference/400, atol=1e-12)
        for kind in ('vulva', 'anus'):
            swapped = {**raw, 'target': {**raw['reference'], 'kind': kind}, 'reference': raw['target']}
            result = validate_scene(swapped, [{}], (400, 400))
            self.assertEqual(result['target']['point'], [199.5, 299.25])
            self.assertEqual(result['reference']['kind'], kind)
        for target, reference in ((raw['target'], {**raw['reference'], 'kind': 'penis_base'}),
                (raw['reference'], {**raw['target'], 'confidence': .5})):
            self.assertIsNone(validate_scene({**raw, 'target': target, 'reference': reference}, [{}], (400, 400))['target'])

    def test_scene_schema_rejects_hidden_ambiguous_and_cross_cut_targets(self):
        raw = {**scene(), 'sample': 0}
        valid = validate_scene(raw, [{}], (320, 240))
        self.assertIsNone(validate_scene({**raw,'scene':'pelvic_motion','target':{'kind':'hand','point':[200,300],'confidence':.99}},[{}],(320,240))['target'], 'A gripping hand cannot stand in for the body landmark in pelvic motion')
        self.assertEqual(valid['target']['kind'], 'hand')
        for change in ({'single_shot': False}, {'motion': 'static'}, {'reference': None},
                       {'target': {**raw['target'], 'confidence': .1}}):
            self.assertIsNone(validate_scene({**raw, **change}, [{}], (320, 240))['target'])
        for change in ({'sample': 9}, {'signal': 'invalid'}, {'scene': 'unknown'}, {'single_shot': 'true'},
                       {'reference': {**raw['reference'], 'point': [-1, 2]}}):
            with self.assertRaises(ValueError): validate_scene({**raw, **change}, [{}], (320, 240))

    def test_analysis_caches_static_results_and_source_or_range_changes_invalidate(self):
        current = info(); shot = region(); samples = [dict(at_ms=800, frame=20, image=b'fixture')]
        with tempfile.TemporaryDirectory() as root, patch('sam3d_funscript.image_scene.sample_frames', return_value=samples), \
             patch('sam3d_funscript.image_scene.fingerprint', return_value=current['source']) as stamp, \
             patch('sam3d_funscript.image_scene.locate_scene', return_value={**scene(), 'sample': 0, 'target': None}) as locate:
            def run(): return analyze_scene(current, shot, root, {}, {}, check=lambda: None, progress=lambda text: None)
            with patch('sam3d_funscript.image_scene.VERSION', 3):
                self.assertFalse(run()['cached']); self.assertTrue(run()['cached']); locate.assert_called_once()
            self.assertFalse(run()['cached']); self.assertEqual(locate.call_count, 2)
            shot['end_ms'] = 2000; run(); self.assertEqual(locate.call_count, 3)
            stamp.return_value = {}
            with self.assertRaises(ValueError): run()

    def test_scene_preview_is_pinned_but_unattended_processing_can_choose_later(self):
        current=info(); shot=region()
        samples=[dict(at_ms=0,frame=0,image=b'first'),dict(at_ms=800,frame=20,image=b'later')]
        with tempfile.TemporaryDirectory() as root, patch('sam3d_funscript.image_scene.sample_frames',return_value=samples) as sample, \
             patch('sam3d_funscript.image_scene.fingerprint',return_value=current['source']), \
             patch('sam3d_funscript.image_scene.locate_scene',return_value={**scene(),'sample':1}) as locate:
            args=dict(check=lambda:None,progress=lambda text:None)
            preview=analyze_scene(current,shot,root,{}, {},at_ms=0,fixed_frame=True,**args)
            self.assertIsNone(preview['target']);self.assertEqual(preview['at_ms'],0)
            self.assertTrue(locate.call_args.kwargs['fixed_frame'])
            automatic=analyze_scene(current,shot,root,{}, {},**args)
            self.assertIsNotNone(automatic['target']);self.assertEqual(automatic['at_ms'],800)
            self.assertEqual(sample.call_args.args[2],shot['start_ms'])
            self.assertFalse(locate.call_args.kwargs['fixed_frame'])
            self.assertEqual(locate.call_count,2,'Pinned preview does not populate the best-frame cache')

    def test_direct_preparation_uses_cuts_without_detector_or_video_decode(self):
        current=info(); plan=normalize_plan({}, current)
        with tempfile.TemporaryDirectory() as root, patch('sam3d_funscript.automatic.detector_path',side_effect=AssertionError('No detector')), \
             patch('sam3d_funscript.automatic.video_frames',side_effect=AssertionError('No person decoding')):
            prepared,_=prepare_automatic(current,plan,{'source_id':current['source_id'],'times_ms':[2000]},root,
                replace_default=True,method='cotracker')
        self.assertEqual([(r['start_ms'],r['end_ms']) for r in prepared['tracking']],[(0,2000),(2000,4000)])
        self.assertTrue(all(r['automatic']['method']=='cotracker' and r['enabled'] for r in prepared['tracking']))

    def test_new_unseen_person_shots_are_enabled_only_for_requested_recovery(self):
        current = info(); plan = normalize_plan({}, current)
        with tempfile.TemporaryDirectory() as root, patch('sam3d_funscript.automatic.video_frames', return_value=(x for x in [])):
            prepared, _ = prepare_automatic(current, plan, {'source_id': current['source_id'], 'times_ms': []}, root,
                replace_default=True, detector=lambda _: [], vision_fallback=True)
        self.assertTrue(prepared['tracking'][0]['enabled'])
        self.assertIn(NO_PERSON, prepared['tracking'][0]['automatic']['review'])


if __name__ == '__main__': unittest.main()
