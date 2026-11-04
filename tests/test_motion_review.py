"""Video/curve review is bounded, reversible, cached, and preserves observed timing."""
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from sam3d_funscript.curve_refinement import quality, refine, remove_drift, retry_improves
from sam3d_funscript.curve_review_evidence import observe_motion, alignment, expected_pairs
from sam3d_funscript.curve_review_vision import inversion_supported, request_review, sample_indices
from sam3d_funscript.curve_review_vision import review_frames, curve_image
from sam3d_funscript.image_motion import motion_project, normalize_motion
from sam3d_funscript.image_target import prepare_targets
from sam3d_funscript.motion_review import review_projects
from sam3d_funscript.processing_timeline import assemble_projects, normalize_plan, run_timeline
from sam3d_funscript.vllm_client import HandoffError, Unavailable
from sam3d_funscript import vllm_client
from test_processing_timeline import info
from test_vllm_client import Server, MAIN, LOCAL


def fixture(gap=False, cycles=True):
    current=info(end=8000);times=np.arange(0,8000,40.)
    seeds=np.array([[160.,120.],[250.,120.]])
    tracks=np.tile(seeds,(len(times),1,1));tracks[:,0,1]-=18*np.sin(2*np.pi*times/1000) if cycles else times/1000
    visible=np.ones((len(times),2),bool)
    if gap:visible[(times>=2000)&(times<2720),0]=False
    data=dict(times_ms=times,tracks=tracks,visible=visible,seeds=seeds,target_count=1,seconds=0.)
    settings=normalize_motion(dict(target=seeds[0].tolist(),reference=seeds[1].tolist(),signal='vertical',auto_target=True),current)
    plan=normalize_plan({'tracking':[dict(id='shot',name='Object motion',start_ms=0,end_ms=8000,method='image_motion',image_motion=settings,smoothing_ms=0)]},current)
    project=motion_project(data,plan['tracking'][0],current,[[0,8000]])
    return current,plan,project,data


def proposal(**values):
    return dict(confidence=.96,reason='Relative approach has increasing curve values.',sync='inverted',invert=True,gain=1.,remove_drift=False,retry=None,
        pairs=[dict(first=i,second=i+1,movement='separate' if i<4 else 'approach',confidence=.98) for i in (0,1,2,4,5,6)],
        observations=dict(reason='Independent fixture movement',pairs=[dict(first=i,second=i+1,movement='separate' if i<4 else 'approach',confidence=.98) for i in (0,1,2,4,5,6)]),**values)


class CurveRefinementTests(unittest.TestCase):
    def test_inversion_preserves_reversals_holds_and_original_arrays(self):
        _,_,original,_=fixture(gap=True);before=deepcopy(original)
        revised=refine(original,invert=True)
        self.assertEqual(original,before)
        self.assertEqual(revised['raw'],original['raw']);self.assertEqual(revised['processed'],original['processed'])
        self.assertEqual(revised['valid'],original['valid'])
        self.assertEqual(revised['scripts']['L0']['actions'],[dict(at=p['at'],pos=100-p['pos']) for p in original['scripts']['L0']['actions']])
        self.assertTrue(revised['config']['axis_settings']['L0']['invert'])

    def test_drift_preserves_reversal_times_and_keeps_monotone_motion(self):
        times=np.arange(0,12000,40.)
        values=25+times*.003+12*np.sin(2*np.pi*times/1000)
        result,changed=remove_drift(times,values)
        self.assertTrue(changed)
        peaks=np.flatnonzero((np.diff(values)[:-1]>0)&(np.diff(values)[1:]<0))+1
        actual=np.flatnonzero((np.diff(result)[:-1]>0)&(np.diff(result)[1:]<0))+1
        np.testing.assert_array_equal(peaks,actual)
        self.assertLess(np.ptp(result[peaks[2:-2]]),np.ptp(values[peaks[2:-2]])*.2)
        self.assertEqual(result[0],values[0]);self.assertEqual(result[-1],values[-1])
        slow=25+times*.003
        output,changed=remove_drift(times,slow);self.assertFalse(changed);np.testing.assert_array_equal(output,slow)

    def test_gain_is_bounded_and_clipping_is_rejected(self):
        _,_,original,_=fixture()
        for gain in (float('nan'),1.26,.9):
            with self.assertRaises(ValueError):refine(original,gain=gain)
        revised=refine(original,gain=1.1)
        self.assertAlmostEqual(revised['config']['axis_settings']['L0']['range'],original['config']['axis_settings']['L0']['range']/1.1)
        original['scripts']['L0']['actions'][1]['pos']=100
        original['scripts']['L0']['actions'][2]['pos']=100
        original['scripts']['L0']['actions'][3]['pos']=100
        with self.assertRaisesRegex(ValueError,'clip'):refine(original,gain=1.25)

    def test_inferred_gaps_do_not_count_as_measured_improvement(self):
        _,_,bad,_=fixture(gap=True);_,_,good,_=fixture()
        self.assertTrue(retry_improves(bad,good));self.assertFalse(retry_improves(good,bad))
        fake=deepcopy(bad);fake['valid']=[True]*len(fake['valid'])
        self.assertEqual(quality(fake)['tracked_fraction'],quality(bad)['tracked_fraction'])
        self.assertFalse(retry_improves(bad,fake))


class ReviewTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup);self.root=Path(temporary.name)
        self.info,self.plan,self.original,self.data=fixture()
        picture=io.BytesIO();Image.new('RGB',(320,240)).save(picture,format='JPEG')
        self.samples=[dict(at_ms=t,frame=int(t/40),window=i//4,image=picture.getvalue()) for i,t in enumerate((280,440,600,760,780,940,1100,1260))]
        self.events=[];owner=self
        class Session:
            def __init__(self,*args):pass
            def __enter__(self):owner.events.append('open');return Mock()
            def __exit__(self,*args):owner.events.append('release')
        self.patches=[patch('sam3d_funscript.motion_review.CompletionSession',Session),
            patch('sam3d_funscript.motion_review.fingerprint',return_value=self.info['source']),
            patch('sam3d_funscript.motion_review.review_frames',return_value=self.samples),
            patch('sam3d_funscript.motion_review.request_review',side_effect=[proposal(),dict(winner='candidate',confidence=.95,sync='aligned',reason='Correct phase; same reversal times.')])]
        self.session,self.stamp,self.frames,self.request=[p.start() for p in self.patches]
        self.patches.append(patch('sam3d_funscript.motion_review.observe_motion',return_value=proposal()['observations']))
        self.observe=self.patches[-1].start()
        self.addCleanup(lambda:[p.stop() for p in reversed(self.patches)])

    def run_review(self, original=None, operation='all', use_cache=True):
        projects=[deepcopy(original or self.original)];report=dict(regions=[dict(id='shot',state='complete')])
        review_projects(self.info,self.plan,self.root,projects,report,None,operation,use_cache,
            lambda:({'categories':[],'tags':[]},{'base_url':'fixture','llm_model':'fixture'}),lambda *a,**k:None,lambda:None)
        return projects,report

    def test_one_proposal_and_final_comparison_then_cache_without_new_calls(self):
        projects,report=self.run_review()
        self.assertEqual(len(projects),2);self.assertFalse(projects[0]['metadata']['processing_anchor']['primary'])
        self.assertTrue(projects[1]['metadata']['processing_anchor']['primary']);self.assertEqual(self.request.call_count,2)
        self.assertEqual(report['regions'][0]['curve_review']['status'],'improved')
        self.assertEqual(self.events,['open','release'],'CPU correction and final comparison share one vision lease')
        again,_=self.run_review();self.assertEqual(self.request.call_count,2);self.assertEqual(again,projects)
        assembled=assemble_projects(projects,self.plan,self.info)
        self.assertEqual(len(assembled['timeline']['latest']),2)
        self.assertTrue(any(s['input'].endswith(':reviewed') for s in assembled['timeline']['sources']))

    def test_direction_requires_multiple_visual_comparisons_not_screen_up(self):
        self.assertTrue(inversion_supported(self.original,proposal(),self.samples))
        wrong=proposal();wrong['sync']='misaligned'
        self.assertFalse(inversion_supported(self.original,wrong,self.samples))
        wrong=proposal();wrong['observations']['pairs']=[wrong['pairs'][0]]*4
        self.assertFalse(inversion_supported(self.original,wrong,self.samples))
        self.request.side_effect=[wrong]
        projects,report=self.run_review();self.assertEqual(len(projects),1);self.assertEqual(self.request.call_count,1)
        self.assertEqual(report['regions'][0]['curve_review']['status'],'review')

    def test_comparison_cannot_recurse_or_accept_uncertain_sync(self):
        self.request.side_effect=[proposal(),dict(winner='candidate',confidence=.99,sync='unclear',reason='Need another retry',retry=proposal())]
        projects,_=self.run_review();self.assertEqual(len(projects),2);self.assertEqual(self.request.call_count,2)
        self.assertFalse(projects[1]['metadata']['processing_anchor']['primary'])
        self.assertFalse(projects[1]['metadata']['motion_review']['accepted'])
        again,_=self.run_review();self.assertEqual(len(again),2);self.assertEqual(self.request.call_count,2)

    def test_manual_marks_partial_selection_and_locks_do_not_start_review(self):
        self.original['metadata']['image_motion']['auto_target']=False
        self.run_review();self.request.assert_not_called()
        self.original['metadata']['image_motion']['auto_target']=True
        self.plan['selection']=[1000,2000];self.run_review(operation='selected');self.request.assert_not_called()
        self.plan['tracking'][0]['locked']=True;self.run_review();self.request.assert_not_called()

    def test_locked_region_restores_accepted_review_without_inference(self):
        first,_=self.run_review();self.plan['tracking'][0]['locked']=True
        projects,_=self.run_review();self.assertEqual(self.request.call_count,2)
        self.assertEqual(projects[1]['scripts'],first[1]['scripts']);self.assertTrue(projects[1]['metadata']['processing_region']['locked'])

    def test_retry_once_only_after_gpu_release_and_requires_measured_improvement(self):
        _,_,bad,_=fixture(gap=True)
        retry=dict(signal='vertical',at_ms=240,target=dict(point=[160,102]),reference=dict(point=[250,120]))
        first=proposal();first.update(invert=False,sync='misaligned',retry=retry)
        self.request.side_effect=[first,dict(winner='candidate',confidence=.95,sync='aligned',reason='Gap recovered.')]
        def track(*a,**k):
            self.assertEqual(self.events[-1],'release');self.events.append('track');return self.data
        with patch('sam3d_funscript.motion_review.track_motion',side_effect=track) as tracker:
            projects,_=self.run_review(bad);self.assertEqual(len(projects),2);tracker.assert_called_once()
            self.assertEqual(self.events,['open','release','track','open','release'])
            self.run_review(bad);tracker.assert_called_once();self.assertEqual(self.request.call_count,2)

    def test_cpu_edit_failure_releases_the_shared_vision_lease(self):
        with patch('sam3d_funscript.motion_review.refine',side_effect=InterruptedError('Cancelled')):
            with self.assertRaises(InterruptedError):self.run_review()
        self.assertEqual(self.events,['open','release'])

    def test_failed_retry_is_not_repeated_and_original_survives(self):
        first=proposal();first['retry']=dict(signal='vertical',at_ms=240,target=dict(point=[160,102]),reference=dict(point=[250,120]))
        self.request.side_effect=[first]
        with patch('sam3d_funscript.motion_review.track_motion',return_value=self.data) as tracker:
            projects,report=self.run_review();self.assertEqual(len(projects),2);self.assertIn('did not improve',report['regions'][0]['curve_review']['reason'])
            self.assertFalse(projects[1]['metadata']['processing_anchor']['primary'])
            self.assertEqual(projects[0]['scripts'],self.original['scripts'])
            self.run_review();tracker.assert_called_once();self.request.assert_called_once()

    def test_service_failure_keeps_original_but_handoff_and_interrupt_stop(self):
        self.request.side_effect=Unavailable('Busy')
        projects,_=self.run_review();self.assertEqual(projects[0]['scripts'],self.original['scripts'])
        self.run_review();self.request.assert_called_once()
        self.request.side_effect=HandoffError('Could not release GPU')
        with self.assertRaises(HandoffError):self.run_review(use_cache=False)
        self.request.side_effect=InterruptedError('cancel')
        with self.assertRaises(InterruptedError):self.run_review(use_cache=False)

    def test_full_timeline_path_uses_review_after_tracking(self):
        with patch('sam3d_funscript.image_motion.track_motion',return_value=self.data):
            project,report=run_timeline(self.info,self.plan,self.root/'timeline','unused',
                vision_context=lambda:({'categories':[],'tags':[]},{'base_url':'fixture','llm_model':'fixture'}))
        self.assertEqual(len(project['timeline']['sources']),2)
        self.assertEqual(report['regions'][0]['curve_review']['status'],'improved')

    def test_target_tracking_review_flow_keeps_remote_warm_and_only_hands_off_local(self):
        for local in (False,True):
            with self.subTest(local=local):
                server=Server();server.states[LOCAL]=server.state('offloaded','level2')
                options=dict(base_url=MAIN,llm_model='fixture',force_local=local)
                loader=lambda:({},options);payload=dict(messages=[dict(role='user',content='Neutral test')])
                def target(*args,**kwargs):
                    kwargs['completion_request'](payload)
                    return dict(at_ms=0,target=dict(point=[160,120]),reference=dict(point=[250,120]))
                def track(*args,**kwargs):
                    self.assertEqual(server.states[LOCAL]['state'],'offloaded')
                    self.assertEqual(server.states[MAIN]['state'],'offloaded' if local else 'ready')
                    return self.data
                def review(project,samples,context,request,candidate=None,**kwargs):
                    request(payload)
                    return proposal() if candidate is None else dict(winner='candidate',confidence=.95,sync='aligned',reason='Fixture comparison')
                self.request.side_effect=review
                with patch.object(vllm_client,'request_json',side_effect=server.request), \
                     patch.object(vllm_client,'release_comfy') as release, \
                     patch('sam3d_funscript.motion_review.CompletionSession',vllm_client.CompletionSession), \
                     patch('sam3d_funscript.image_target.suggest_target',side_effect=target), \
                     patch('sam3d_funscript.image_motion.track_motion',side_effect=track):
                    directory=self.root/str(local)
                    plan=prepare_targets(self.info,self.plan,directory,'all',loader)
                    result,report=run_timeline(self.info,plan,directory,'unused',vision_context=loader)
                    paths=[url for url,_ in server.calls]
                    self.assertEqual(report['regions'][0]['curve_review']['status'],'improved')
                    self.assertEqual(sum(p.endswith('/chat/completions') for p in paths),3)
                    self.assertEqual(sum(p.endswith('/load') for p in paths),2 if local else 1)
                    self.assertEqual(sum(p.endswith('/unload') for p in paths),2 if local else 0)
                    self.assertEqual(release.call_count,2 if local else 0)
                    self.assertFalse(any(p.endswith('/stop') for p in paths))
                    self.assertEqual(server.states[LOCAL]['state'],'offloaded')
                    self.assertEqual(server.states[MAIN]['state'],'offloaded' if local else 'ready')
                    server.calls.clear()
                    cached,_=run_timeline(self.info,plan,directory,'unused',vision_context=loader)
                    self.assertEqual(server.calls,[],'Saved tracking and review must not touch either model')
                    self.assertEqual(cached['scripts'],result['scripts'])

    def test_model_contract_rejects_excessive_gain_and_explains_good_curve(self):
        invalid=proposal();invalid['gain']=10
        request=Mock(return_value=dict(choices=[dict(message=dict(content=json.dumps(invalid)))]))
        with self.assertRaisesRegex(ValueError,'Invalid curve correction'):
            request_review(self.original,self.samples,dict(tags=[]),request,observations=proposal()['observations'])
        system=request.call_args.args[0]['messages'][0]['content']
        self.assertIn('timing error cannot be fixed by inversion',system)
        self.assertIn('Irregular real motion is valid',system)
        self.assertLessEqual(len(sample_indices(self.original)),12)

    def test_retry_panel_coordinates_map_to_selected_frame_and_reject_other_frame(self):
        raw=proposal();raw['retry']=dict(scene='hand_motion',motion='repeated',single_shot=True,
            sample=3,signal='distance',reason='Clear landmarks',
            target=dict(kind='hand',point=[480/639*1000,420/539*1000],confidence=.98),
            reference=dict(kind='pelvis',point=[550/639*1000,450/539*1000],confidence=.98))
        request=Mock(side_effect=lambda payload:dict(choices=[dict(message=dict(content=json.dumps(raw)))]))
        result=request_review(self.original,self.samples,{},request,observations=proposal()['observations'])
        height,width=self.original['metadata']['image_size']
        np.testing.assert_allclose(result['retry']['target']['point'],[160*(width-1)/319,120*(height-1)/239])
        self.assertEqual(result['retry']['at_ms'],760)
        images=[c for c in request.call_args.args[0]['messages'][1]['content'] if c['type']=='image_url']
        self.assertLessEqual(len(images),4)
        raw['retry']['target']['point'][0]=100
        with self.assertRaisesRegex(ValueError,'outside the selected frame'):
            request_review(self.original,self.samples,{},request,observations=proposal()['observations'])


class ReviewMediaTests(unittest.TestCase):
    def test_real_frames_and_curve_share_timestamps_and_candidate_marks(self):
        from test_image_motion import fixture as write_video, region
        from sam3d_funscript.image_motion import track_motion
        from sam3d_funscript.reference import source_info
        from sam3d_funscript.editor import initialize, validate
        from PIL import Image
        import io
        import base64
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);video=root/'motion.mkv';write_video(video)
            current=source_info(video);selected=region(current)
            data=track_motion(current,selected,root/'tracking')
            project=motion_project(data,selected,current,[[0,3000]])
            samples=review_frames(current,project,root,lambda:None)
            self.assertLessEqual(len(samples),12)
            for sample in samples:
                self.assertIn(sample['at_ms'],project['times_ms'])
                with Image.open(io.BytesIO(sample['image'])) as image:self.assertEqual(image.size,(320,240))
            candidate=refine(project,invert=True)
            response=dict(winner='candidate',confidence=.96,sync='aligned',reason='The relative movement matches.')
            request=Mock(return_value={'choices':[{'message':{'content':json.dumps(response)}}]})
            observations=dict(reason='Not visually established',pairs=[dict(first=a,second=b,movement='unclear',confidence=0.) for a,b in expected_pairs(samples)])
            verdict=request_review(project,samples,{},request,candidate,observations=observations)
            self.assertEqual(verdict['winner'],'original','An unsupported model verdict cannot bypass the evidence check')
            images=[c['image_url']['url'] for c in request.call_args.args[0]['messages'][1]['content'] if c['type']=='image_url']
            self.assertEqual(len(images),len({s['window'] for s in samples})+1)
            self.assertLessEqual(len(images),4,'Local vLLM allows at most four images, including the plot')
            with Image.open(io.BytesIO(base64.b64decode(images[0].split(',',1)[1]))) as panel:
                self.assertEqual(panel.size,(640,540))
            system=request.call_args.args[0]['messages'][0]['content']
            self.assertIn('Sample numbers identify individual frames',system)
            for value in images:
                with Image.open(io.BytesIO(base64.b64decode(value.split(',',1)[1]))) as image:image.verify()
            with Image.open(io.BytesIO(curve_image(project,samples,candidate))) as chart:self.assertEqual(chart.size,(800,230))
            candidate['metadata']['motion_review']={'accepted':True,'key':'comparison'}
            project['metadata']['processing_anchor']['primary']=False
            plan=normalize_plan({'tracking':[selected]},current)
            validate(initialize(assemble_projects([project,candidate],plan,current)))


if __name__=='__main__':unittest.main()
