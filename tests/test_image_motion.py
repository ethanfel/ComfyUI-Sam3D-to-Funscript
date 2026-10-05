"""Known image displacement, loss of visibility, and the actual timeline path."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import av
import cv2
import numpy as np

from sam3d_funscript.image_motion import normalize_motion, track_motion, measured_signal, motion_project
from sam3d_funscript.processing_timeline import normalize_plan, run_timeline
from sam3d_funscript.reference import source_info
from sam3d_funscript.editor import initialize, validate


def fixture(path, occlusion=False, camera=True, drawing=False, still=False):
    rng = np.random.default_rng(91)
    patch_image = rng.integers(25, 230, (48, 48, 3), dtype=np.uint8)
    patch_image = cv2.GaussianBlur(patch_image, (3, 3), 0)
    if drawing:
        patch_image[:] = 240
        cv2.rectangle(patch_image,(3,3),(44,44),(20,20,20),2)
        cv2.circle(patch_image,(24,18),9,(30,30,30),2)
        cv2.line(patch_image,(10,38),(24,25),(10,10,10),2)
        cv2.line(patch_image,(24,25),(38,38),(10,10,10),2)
    background = rng.integers(25, 160, (240, 320, 3), dtype=np.uint8)
    background = cv2.GaussianBlur(background, (5, 5), 0)
    truth = []
    with av.open(str(path), 'w') as output:
        stream = output.add_stream('ffv1', rate=25); stream.width=320; stream.height=240; stream.pix_fmt='bgr0'
        for i in range(75):
            dy = 0 if still else round(15*np.sin(i*2*np.pi/25)); dx = round(7*np.sin(i/13)) if camera else 0
            cy = round(5*np.sin(i/18)) if camera else 0
            image = background.copy()
            image[90+dy:138+dy, 110:158] = patch_image
            if occlusion and 28 <= i < 40:
                image[65:160, 95:175] = 16
            image = cv2.warpAffine(image, np.array([[1.,0,dx],[0,1.,cy]]), (320,240), borderMode=cv2.BORDER_REFLECT)
            frame = av.VideoFrame.from_ndarray(image, format='bgr24'); frame.pts=i
            for packet in stream.encode(frame): output.mux(packet)
            truth.append(-dy/240)
        for packet in stream.encode(): output.mux(packet)
    return np.asarray(truth)


def region(info, backend='flow'):
    return normalize_plan({'tracking':[dict(id='image', name='Object motion', start_ms=0, end_ms=3000,
        method='image_motion', smoothing_ms=0, image_motion=dict(backend=backend, seed_ms=0,
            target=[110,90,48,48], reference=[220,90,48,48], signal='vertical'))]}, info)['tracking'][0]


class ImageMotionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.video = self.root/'motion.mkv'; self.truth = fixture(self.video)
        self.info = source_info(self.video); self.region = region(self.info)

    def tearDown(self):
        self.tmp.cleanup()

    def test_relative_flow_removes_camera_motion_and_caches(self):
        data = track_motion(self.info, self.region, self.root/'cache')
        values, _ = measured_signal(data, self.region['image_motion'], (320,240))
        self.assertGreater(np.isfinite(values).mean(), .95)
        self.assertLess(np.nanmedian(abs(values-self.truth))*240, .7)
        self.region['image_motion']['signal'] = 'horizontal'
        self.region['image_motion'].update(gap_mode='repeat', max_gap_ms=800)
        with patch('sam3d_funscript.image_motion.decode', side_effect=AssertionError('must reuse trajectories')):
            cached = track_motion(self.info, self.region, self.root/'cache')
        horizontal, _ = measured_signal(cached, self.region['image_motion'], (320,240))
        self.assertLess(np.nanmedian(abs(horizontal))*320, .7)

    def test_middle_seed_tracks_both_directions(self):
        self.region['image_motion']['seed_ms'] = 1000
        data = track_motion(self.info, self.region, self.root/'cache')
        self.assertEqual(len(data['times_ms']), 75)
        self.assertGreater(data['visible'][:25].mean(), .9)
        self.assertGreater(data['visible'][25:].mean(), .9)

    def test_image_curve_center_is_fifty_independent_of_seed_offset(self):
        times=np.arange(0,3000,40.)
        motion=.02*np.sin(2*np.pi*times/1000)
        seeds=np.array([[160.,120.]])
        for offset in (-.12,.12):
            for inverted in (False,True):
                with self.subTest(offset=offset,inverted=inverted):
                    values=offset+motion;tracks=np.tile(seeds,(len(times),1,1));tracks[:,0,1]-=240*values
                    data=dict(times_ms=times,tracks=tracks,visible=np.ones((len(times),1),bool),seeds=seeds,target_count=np.array(1),seconds=np.array(1.))
                    selected=deepcopy(self.region);selected['image_motion']['invert']=inverted
                    result=motion_project(data,selected,self.info,[[0,3000]])
                    setting=result['config']['axis_settings']['L0'];origin=result['metadata']['image_motion']['signal_origin']
                    self.assertEqual(setting['center'],50)
                    self.assertAlmostEqual(origin,offset,delta=.001)
                    self.assertLess(setting['range'],.06,'Range measures motion, not distance from the seed')
                    self.assertEqual(result['metrics']['L0']['clipped_fraction'],0)
                    self.assertGreater(np.ptp([a['pos'] for a in result['scripts']['L0']['actions']]),75)
                    np.testing.assert_allclose(np.array(result['raw'])[:,0],values,atol=1e-8)

    def test_reprocessed_split_sources_end_at_their_own_region(self):
        plan=normalize_plan({'tracking':[self.region]},self.info)
        r=plan['tracking'][0];plan['tracking']=[{**r,'end_ms':1480},{**r,'id':'right','start_ms':1480}]
        result,_=run_timeline(self.info,plan,self.root/'split','no-model')
        self.assertEqual(result['metadata']['duration_ms'],3000)
        for source,region in zip(result['timeline']['sources'],plan['tracking']):
            data=source['data'];self.assertEqual(data['metadata']['duration_ms'],region['end_ms'])
            self.assertEqual(data['metadata']['processing_coverage'],[[region['start_ms'],region['end_ms']]])
            self.assertTrue(all(a['at']<=region['end_ms'] for a in data['scripts']['L0']['actions']))
            self.assertEqual(data['config']['axis_settings']['L0']['center'],50)
        self.assertEqual(result['scripts']['L0']['actions'][-1]['at'],3000,'Main retains the full clip clock')

    def test_hidden_target_does_not_invent_motion(self):
        fixture(self.video, occlusion=True)
        self.info=source_info(self.video)
        data=track_motion(self.info, self.region, self.root/'cache')
        values, _=measured_signal(data,self.region['image_motion'],(320,240))
        self.assertTrue(np.isnan(values[30:39]).all())
        project=motion_project(data,self.region,self.info,[[0,3000]])
        actions=project['scripts']['L0']['actions']
        for at in (1200,1400,1800,2400):
            self.assertEqual(np.interp(at,[a['at'] for a in actions],[a['pos'] for a in actions]),actions[-1]['pos'])
        self.assertTrue(any('lost tracking' in w for w in project['warnings']))

    def test_periodic_gap_is_editable_and_flagged_without_faking_pixel_tracking(self):
        from sam3d_funscript.processing_timeline import assemble_projects
        from sam3d_funscript.folder_review import review_issues
        times=np.arange(0,9000,40.)
        truth=.08*np.sin(2*np.pi*times/1000)
        hidden=(times>=3960)&(times<4440)
        info={**self.info,'end_ms':9000}
        selected=deepcopy(self.region);selected['end_ms']=9000
        selected['image_motion']=dict(signal='vertical',invert=False,gap_mode='repeat',max_gap_ms=1500)
        seeds=np.array([[160.,120.]])
        tracks=np.tile(seeds,(len(times),1,1));tracks[:,0,1]-=240*truth
        tracks[hidden,0,1]=999 # Off-screen positions even if the tracker says visible.
        data=dict(times_ms=times,tracks=tracks,visible=np.ones((len(times),1),bool),seeds=seeds,target_count=np.array(1),seconds=np.array(1.))
        project=motion_project(data,selected,info,[[0,9000]])
        meta=project['metadata']['image_motion']
        self.assertAlmostEqual(meta['tracked_fraction'],1-hidden.mean())
        self.assertAlmostEqual(meta['inferred_fraction'],hidden.mean())
        self.assertTrue(all(project['valid']))
        self.assertTrue(all(project['pixels'][i][0][0]==[None,None] for i in np.flatnonzero(hidden)))
        restored=np.asarray(project['raw'])[:,0]
        np.testing.assert_allclose(restored[~hidden],truth[~hidden],atol=1e-7)
        self.assertLess(np.max(abs(restored[hidden]-truth[hidden])),.001)
        assembled=assemble_projects([project],dict(join_ms=0,gap_policy='hold'),info)
        validate(initialize(assembled))
        issues=review_issues(assembled)
        self.assertTrue(any(i['start_ms']==3960 and i['end_ms']==4440 and 'Estimated repeating motion' in i['reason'] for i in issues))
        selected['image_motion']['gap_mode']='hold'
        held=motion_project(data,selected,info,[[0,9000]])
        self.assertEqual(held['metadata']['image_motion']['inferred_ranges'],[])
        self.assertFalse(any(held['valid'][i] for i in np.flatnonzero(hidden)))

    def test_gap_settings_default_and_validation(self):
        self.assertEqual(normalize_motion({},self.info)['gap_mode'],'hold')
        for extra in ({'gap_mode':'invent'},{'max_gap_ms':-1},{'max_gap_ms':float('nan')},{'max_gap_ms':True}):
            with self.subTest(extra=extra),self.assertRaises(ValueError):normalize_motion(extra,self.info)

    def test_short_local_bridges_are_reviewable_and_not_measured_pixel_tracks(self):
        from sam3d_funscript.processing_timeline import assemble_projects
        from sam3d_funscript.folder_review import review_issues
        times=np.arange(0,10000,1000/60)
        phase=2*np.pi*(times/2000+.000000025*times**2)
        truth=.1*(1-.35*times/10000)*(1-np.cos(phase));fraction=(phase/(2*np.pi))%1
        hidden=((fraction>.44)&(fraction<.56))|(fraction<.1)|(fraction>.9)
        info={**self.info,'end_ms':10000};selected=deepcopy(self.region);selected['end_ms']=10000
        selected['image_motion']=dict(signal='vertical',invert=False,gap_mode='repeat',max_gap_ms=1500)
        seeds=np.array([[160.,120.]]);tracks=np.tile(seeds,(len(times),1,1));tracks[:,0,1]-=240*truth
        data=dict(times_ms=times,tracks=tracks,visible=(~hidden)[:,None],seeds=seeds,target_count=np.array(1),seconds=np.array(1.))
        project=motion_project(data,selected,info,[[0,10000]])
        inferred=np.array(project['valid'])&hidden
        self.assertGreater(inferred.sum(),50)
        self.assertTrue(all(project['pixels'][i][0][0]==[None,None] for i in np.flatnonzero(inferred)))
        raw=np.array(project['raw'],float)[:,0]
        np.testing.assert_allclose(raw[~hidden],truth[~hidden],atol=1e-7)
        self.assertLess(np.max(abs(raw[inferred]-truth[inferred])),.006)
        assembled=assemble_projects([project],dict(join_ms=0,gap_policy='hold'),info);validate(initialize(assembled))
        self.assertTrue(any('Estimated local motion' in i['reason'] for i in review_issues(assembled)))

    def test_timeline_needs_no_pose_model_and_preserves_motion_studio_contract(self):
        plan=normalize_plan({'tracking':[self.region]},self.info)
        with patch('sam3d_funscript.processing_timeline._model_identity', side_effect=AssertionError('no pose model')):
            project, report=run_timeline(self.info,plan,self.root/'timeline','missing.safetensors')
        self.assertEqual(report['regions'][0]['state'],'complete')
        self.assertEqual(project['config']['enabled_axes'],['L0'])
        self.assertGreater(np.ptp([a['pos'] for a in project['scripts']['L0']['actions']]),70)
        for axis in ('L1','L2','R0','R1','R2'):
            self.assertEqual({a['pos'] for a in project['scripts'][axis]['actions']},{50})
        validate(initialize(project))
        with patch('sam3d_funscript.image_motion.track_motion', side_effect=AssertionError('cached')):
            again,_=run_timeline(self.info,plan,self.root/'timeline','missing.safetensors',operation='unfinished')
        self.assertEqual(project['scripts'],again['scripts'])
        plan['tracking'][0]['image_motion'].update(gap_mode='repeat',max_gap_ms=800)
        with patch('sam3d_funscript.image_motion.decode',side_effect=AssertionError('Changing gap policy must reuse trajectories')):
            changed,_=run_timeline(self.info,plan,self.root/'timeline','missing.safetensors',operation='all')
        self.assertEqual(changed['timeline']['sources'][0]['data']['metadata']['image_motion']['gap_mode'],'repeat')

    def test_reference_visibility_and_changing_point_count_do_not_move_origin(self):
        seeds=np.array([[10,10],[20,10],[10,20],[20,20],[100,100]],np.float32)
        tracks=np.stack([seeds,seeds+[3,8],seeds+[6,16]])
        visible=np.ones((3,5),bool); visible[1,0]=False; visible[2,-1]=False
        data=dict(tracks=tracks,visible=visible,seeds=seeds,target_count=np.array(4),times_ms=np.arange(3)*40)
        values,_=measured_signal(data,dict(signal='vertical'),(320,240))
        np.testing.assert_allclose(values[:2],0)
        self.assertTrue(np.isnan(values[-1]))

    def test_curve_upgrade_reuses_trajectories_but_rebuilds_the_curve(self):
        from sam3d_funscript.image_motion import CURVE_VERSION
        plan=normalize_plan({'tracking':[self.region]},self.info)
        plan['tracking'][0]['image_motion'].update(gap_mode='repeat')
        with patch('sam3d_funscript.image_motion.CURVE_VERSION',CURVE_VERSION-1):
            old,_=run_timeline(self.info,plan,self.root/'timeline','missing.safetensors')
        self.assertEqual(old['timeline']['sources'][0]['data']['metadata']['image_motion']['curve_version'],CURVE_VERSION-1)
        with patch('sam3d_funscript.image_motion.decode',side_effect=AssertionError('Curve upgrade must reuse tracked points')):
            current,_=run_timeline(self.info,plan,self.root/'timeline','missing.safetensors',operation='all',use_cache=True)
        self.assertEqual(current['timeline']['sources'][0]['data']['metadata']['image_motion']['curve_version'],CURVE_VERSION)
        validate(initialize(current))

    def test_distance_rotation_and_scale_on_known_trajectories(self):
        seeds=np.array([[30,30],[60,30],[30,60],[60,60]],np.float32)
        angles=np.linspace(0,.3,10); scales=np.linspace(1,1.2,10)
        tracks=np.array([((seeds-45)@np.array([[np.cos(a),np.sin(a)],[-np.sin(a),np.cos(a)]]))*s+45 for a,s in zip(angles,scales)])
        data=dict(tracks=tracks,visible=np.ones((10,4),bool),seeds=seeds,target_count=np.array(4),times_ms=np.arange(10)*40)
        values,_=measured_signal(data,dict(signal='rotation'),(320,240))
        np.testing.assert_allclose(values,angles/(2*np.pi),atol=1e-6)
        values,_=measured_signal(data,dict(signal='scale'),(320,240))
        np.testing.assert_allclose(values,np.log(scales),atol=1e-6)

    def test_invalid_coordinates_and_untextured_regions_fail_actionably(self):
        for target in ([float('nan'),0],[10,10,-1,50],[320,0],[0,0,400,50]):
            with self.subTest(target=target),self.assertRaises(ValueError): normalize_motion(dict(target=target),self.info)
        from sam3d_funscript.image_motion import seed_points
        with self.assertRaisesRegex(ValueError,'Too little texture'):
            seed_points(np.zeros((100,100,3),np.uint8),[10,10,40,40],'flow')

    def test_partial_processing_extends_coverage_and_locks_keep_completed_result(self):
        plan=normalize_plan({'tracking':[self.region], 'selection':[400,1200]},self.info)
        first,_=run_timeline(self.info,plan,self.root/'timeline','missing',operation='selected')
        self.assertEqual(first['metadata']['processing_timeline']['coverage'],[[400,1200]])
        self.assertEqual(first['times_ms'],list(range(400,1200,40)))
        second,_=run_timeline(self.info,plan,self.root/'timeline','missing',operation='unfinished')
        self.assertEqual(second['metadata']['processing_timeline']['coverage'],[[0,3000]])
        plan['tracking'][0]['locked']=True
        plan['tracking'][0]['image_motion']['signal']='horizontal'
        with patch('sam3d_funscript.image_motion.track_motion',side_effect=AssertionError('locked')):
            locked,_=run_timeline(self.info,plan,self.root/'timeline','missing',use_cache=False)
        self.assertEqual(second['scripts'],locked['scripts'])
        self.assertTrue(locked['timeline']['tracks'][0]['locked'])

    def test_frame_timing_and_cancellation_leave_no_finished_cache(self):
        calls=[]
        def cancel():
            calls.append(1)
            if len(calls)>10: raise KeyboardInterrupt('cancelled')
        with self.assertRaises(KeyboardInterrupt):track_motion(self.info,self.region,self.root/'cache',interrupt=cancel)
        self.assertEqual(list((self.root/'cache').iterdir()),[])
        data=track_motion(self.info,self.region,self.root/'cache')
        np.testing.assert_array_equal(data['times_ms'],np.arange(75)*40)

    def test_image_regions_ignore_pose_stabilization_and_do_not_overlap(self):
        from sam3d_funscript.processing_timeline import compile_jobs
        plan=normalize_plan({'tracking':[self.region], 'stabilization':[dict(id='camera',start_ms=500,end_ms=2000)]},self.info)
        self.assertEqual(len(compile_jobs(plan,self.info)),1)
        self.assertIsNone(compile_jobs(plan,self.info)[0]['stabilization_id'])
        other=deepcopy(self.region);other['id']='overlap'
        with self.assertRaisesRegex(ValueError,'overlap'):normalize_plan({'tracking':[self.region,other]},self.info)

    def test_line_drawing_and_static_subject_during_camera_movement(self):
        for still in (False,True):
            truth=fixture(self.video,drawing=True,still=still)
            self.info=source_info(self.video)
            data=track_motion(self.info,self.region,self.root/'cache')
            values,_=measured_signal(data,self.region['image_motion'],(320,240))
            self.assertGreater(np.isfinite(values).mean(),.9)
            self.assertLess(np.nanmedian(abs(values-truth))*240,.7)
            if still:
                project=motion_project(data,self.region,self.info,[[0,3000]])
                self.assertLess(np.ptp([a['pos'] for a in project['scripts']['L0']['actions']]),5)

    def test_splitting_reuses_image_curves_even_with_independent_stabilization(self):
        from sam3d_funscript.processing_store import ProcessingStore
        from sam3d_funscript.editor import EditorStore
        store=ProcessingStore(self.root/'processing');session='a'*32;editor='b'*32
        state=store.prepare(session,self.info,dict(tracking=[self.region],stabilization=[dict(id='unused',start_ms=0,end_ms=3000)]))
        project,report=run_timeline(self.info,state['plan'],store.directory(session),'missing')
        editors=EditorStore(self.root);editors.write(editor,dict(revision=1,project=initialize(project)))
        store.bind_editor(session,editor,report['result_path']);store.finish(session,1,report,report['result_path'])
        plan=deepcopy(state['plan']);r=plan['tracking'][0]
        plan['tracking']=[{**r,'end_ms':1480},{**r,'id':'right','start_ms':1480}]
        state=store.save(session,1,plan)
        self.assertTrue(state['result_current'])
        self.assertEqual(editors.read(editor)['project']['scripts'],project['scripts'])
        with patch('sam3d_funscript.image_motion.track_motion',side_effect=AssertionError('split must reuse')):
            result,_=run_timeline(self.info,state['plan'],store.directory(session),'missing')
        self.assertEqual(len(result['timeline']['tracks']),2)
        self.assertEqual(result['config']['enabled_axes'],['L0'])


if __name__ == '__main__': unittest.main()
