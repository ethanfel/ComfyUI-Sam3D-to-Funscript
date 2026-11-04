"""Automatic point proposals preserve authored motion and reject unusable landmarks."""
from copy import deepcopy
import importlib
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from sam3d_funscript.image_target import suggest_target, validate_result, sample_frames, library_context, prepare_targets
from sam3d_funscript.processing_timeline import normalize_plan
from sam3d_funscript.reference import source_info
from test_masks import write_video
from test_processing_session import load_node_module
from test_processing_timeline import info, region


def detection(**values):
    return dict(sample=0, target=dict(kind='hand',point=[250,750],confidence=.9),
                reference=dict(kind='pelvis',point=[500,900],confidence=.8),reason='Visible hand and fixed reference.',**values)


class TargetTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.video=self.root/'source.mp4';write_video(self.video)
        self.info=source_info(self.video)
        self.plan=normalize_plan({'tracking':[region('t',0,self.info['end_ms'],method='image_motion',image_motion={'target':[12,18]})]},self.info)
        self.request=dict(region_id='t',at_ms=0,target='hand')
        self.context=patch('sam3d_funscript.image_target.library_context',return_value=({'categories':['Activity'],'tags':['hand']},{'base_url':'fixture'})).start()
        self.locate=patch('sam3d_funscript.image_target.locate',return_value=detection()).start()
        self.addCleanup(patch.stopall)

    def suggest(self, **kwargs):
        return suggest_target(self.info,self.plan,self.request,self.root/'processing'/'session',**kwargs)

    def test_exact_original_frames_and_normalized_coordinates(self):
        frames=sample_frames(self.info,self.plan['tracking'][0],0,self.root,lambda:None)
        self.assertEqual(frames[0]['frame'],0);self.assertEqual(frames[0]['at_ms'],0)
        self.assertTrue(1<=len(frames)<=3)
        result=self.suggest()
        self.assertEqual(result['target']['point'],[(self.info['width']-1)*.25,(self.info['height']-1)*.75])
        self.assertEqual(result['categories'],['Activity']);self.assertEqual(result['source_id'],self.info['source_id'])
        self.assertEqual(self.locate.call_args.args[2],'hand')

    def test_cache_keeps_plan_and_reuses_detection_until_context_changes(self):
        before=deepcopy(self.plan);first=self.suggest();second=self.suggest()
        self.assertFalse(first['cached']);self.assertTrue(second['cached']);self.locate.assert_called_once()
        self.assertEqual(self.plan,before)
        self.context.return_value[0]['tags'].append('different action');self.suggest()
        self.assertEqual(self.locate.call_count,2)
        self.suggest(use_cache=False);self.assertEqual(self.locate.call_count,3)

    def test_low_confidence_hidden_and_wrong_landmark(self):
        raw=detection();raw['target']['confidence']=.69
        self.assertIsNone(validate_result(raw,[{}],'hand',(640,480))['target'])
        raw['target']=None
        self.assertIsNone(validate_result(raw,[{}],'hand',(640,480))['reference'])
        raw=detection();raw['target']['kind']='penis_base'
        with self.assertRaisesRegex(ValueError,'different target'):validate_result(raw,[{}],'hand',(640,480))
        raw['target']['kind']='pelvis'
        with self.assertRaises(ValueError):validate_result(raw,[{}],'auto',(640,480))

    def test_malformed_and_outside_points_rejected_instead_of_clamped(self):
        for xy in [[1001,20],[-1,20],[float('nan'),2],[True,3],[40],None]:
            raw=detection();raw['target']['point']=xy
            with self.subTest(xy=xy),self.assertRaises(ValueError):validate_result(raw,[{}],'hand',(640,480))
        for sample in [-1,1,True]:
            raw=detection();raw['sample']=sample
            with self.assertRaises(ValueError):validate_result(raw,[{}],'hand',(640,480))

    def test_locked_disabled_out_of_range_and_changed_sources_do_not_infer(self):
        for change in [{'locked':True},{'enabled':False},{'method':'sam3d'}]:
            plan=deepcopy(self.plan);plan['tracking'][0].update(change)
            with self.assertRaises(ValueError):suggest_target(self.info,plan,self.request,self.root)
        for at in [-1,self.info['end_ms'],True,float('nan')]:
            with self.assertRaises(ValueError):suggest_target(self.info,self.plan,{**self.request,'at_ms':at},self.root)
        self.video.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'source video changed'):self.suggest()
        self.locate.assert_not_called()

    def test_cancelled_result_is_not_cached(self):
        checks=0
        def check():
            nonlocal checks
            checks+=1
            if self.locate.called:raise RuntimeError('Cancelled')
        with self.assertRaisesRegex(RuntimeError,'Cancelled'):self.suggest(interrupt=check)
        self.assertFalse(list(self.root.rglob('image-targets/*.json')))

    def test_preview_keeps_requested_frame_and_rejects_a_different_sample(self):
        raw=detection();raw['sample']=1;self.locate.return_value=raw
        result=self.suggest()
        self.assertIsNone(result['target']);self.assertEqual(result['at_ms'],0)
        self.assertTrue(self.locate.call_args.kwargs['fixed_frame'])
        self.request['frame_mode']='best'
        result=self.suggest()
        self.assertIsNotNone(result['target']);self.assertGreater(result['at_ms'],0)
        self.assertFalse(self.locate.call_args.kwargs['fixed_frame'])

    def test_auto_uses_scene_selector_and_explicit_target_keeps_override(self):
        self.request['target']='auto'
        with patch('sam3d_funscript.image_scene.analyze_scene',return_value={'target':None,'reference':None,'reason':'Unclear'}) as scene:
            self.suggest()
            self.assertTrue(scene.call_args.kwargs['fixed_frame']);self.assertEqual(scene.call_args.kwargs['at_ms'],0)
            self.locate.assert_not_called()
            self.request['target']='hand';self.suggest()
            scene.assert_called_once();self.locate.assert_called_once()

    def test_processing_groups_targets_honors_override_and_releases_before_return(self):
        self.plan['tracking'][0]['image_motion'].update(auto_target=True,target_kind='penis_base')
        second=deepcopy(self.plan['tracking'][0]);second['id']='second';second['locked']=True
        third=deepcopy(second);third.update(id='third',locked=False)
        self.plan['tracking'].extend([second,third]);before=deepcopy(self.plan)
        events=[]
        class Session:
            def __init__(self,*args):events.append('lease')
            def __enter__(self):return self
            def __exit__(self,*args):events.append('released')
        def propose(info,plan,request,*args,**kwargs):
            events.append(request['region_id']);self.assertEqual(request['target'],'penis_base')
            self.assertEqual(request['frame_mode'],'best');self.assertEqual(request['at_ms'],0)
            return {'target':{'point':[20,25]},'reference':None,'at_ms':0}
        with patch('sam3d_funscript.image_target.CompletionSession',Session),patch('sam3d_funscript.image_target.suggest_target',side_effect=propose):
            result=prepare_targets(self.info,self.plan,self.root,'all',lambda:({},{}))
        self.assertEqual(events,['lease','t','third','released']);self.assertEqual(self.plan,before)
        self.assertEqual(result['tracking'][0]['image_motion']['target'],[20,25])
        self.assertEqual(result['tracking'][1],before['tracking'][1])

    def test_uncertain_processing_preserves_authored_plan_and_releases_lease(self):
        self.plan['tracking'][0]['image_motion']['auto_target']=True;before=deepcopy(self.plan)
        with patch('sam3d_funscript.image_target.CompletionSession') as session,patch('sam3d_funscript.image_target.suggest_target',return_value={'target':None,'reason':'Hidden'}):
            with self.assertRaisesRegex(ValueError,'no reliable automatic target'):
                prepare_targets(self.info,self.plan,self.root,'all',lambda:({},{}))
            session.return_value.__exit__.assert_called_once()
        self.assertEqual(self.plan,before)


class TargetNodeTests(unittest.TestCase):
    def test_process_all_saves_resolved_marks_before_tracking(self):
        node=load_node_module();module=importlib.import_module(node.__package__+'.sam3d_funscript.image_target')
        timeline=importlib.import_module(node.__package__+'.sam3d_funscript.processing_timeline')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);current=info();session='c'*32
            store=node.ProcessingStore(root/'sam3d_funscript'/'processing')
            state=store.prepare(session,current,{'tracking':[region('t',method='image_motion',image_motion={'auto_target':True,'target_kind':'penis_base'})]})
            graph=types.ModuleType('comfy_execution.graph');graph.ExecutionBlocker=type('Blocker',(),{'__init__':lambda self,value:None})
            management=types.ModuleType('comfy.model_management');management.throw_exception_if_processing_interrupted=lambda:None
            management.InterruptProcessingException=type('Interrupted',(Exception,),{})
            server=types.ModuleType('server');server.PromptServer=types.SimpleNamespace(instance=types.SimpleNamespace(send_sync=lambda *args:None))
            node.folder_paths.get_output_directory=lambda:str(root);node.folder_paths.get_full_path=lambda *args:None
            def prepared(info,plan,*args,**kwargs):
                result=deepcopy(plan);result['tracking'][0]['image_motion'].update(target=[20,25],seed_ms=100)
                return result
            def tracked(info,plan,*args,**kwargs):
                self.assertEqual(plan['tracking'][0]['image_motion']['target'],[20,25])
                self.assertEqual(store.read(session)['plan']['tracking'][0]['image_motion']['target'],[20,25])
                return None,{'regions':[]}
            with patch.dict(sys.modules,{'comfy_execution.graph':graph,'comfy.model_management':management,'server':server}),patch.object(node,'video_input_range',return_value=('source',0,0)),patch.object(node,'source_info',return_value=current),patch.object(module,'prepare_targets',side_effect=prepared) as target,patch.object(timeline,'run_timeline',side_effect=tracked) as worker:
                node.S3F_ProcessingTimeline().run(object(),'unused',operation='all',unique_id='1',plan_json={'plan':{}},extra_pnginfo={'workflow':{'nodes':[{'id':1,'properties':{'s3f_timeline_session':session}}]}})
                target.assert_called_once();worker.assert_called_once()
                self.assertEqual(store.read(session)['plan']['tracking'][0]['image_motion']['target_kind'],'penis_base')

    def test_category_context_uses_current_clip_and_saved_vision_preferences(self):
        entry=dict(id='c'*32,name='Nature/Walking/source.mp4',category_paths=['Outdoors'],tags=['walking'],foley_categories=[])
        stamp=dict(path='/clip.mp4',size=42,mtime_ns=8)
        with patch('sam3d_funscript.folder_store.FolderStore') as store,patch('sam3d_funscript.image_target.fingerprint',return_value=stamp):
            store.return_value.entry.return_value=(entry,Path('/clip.mp4'))
            store.return_value.read.return_value={'foley':{'settings':{'force_local':True,'fallback_model':'vision-model','steps':40}}}
            context,options=library_context({'source':stamp},Path('/output'),{'folder':'f'*32,'clip':'c'*32})
            self.assertEqual(context['categories'],['Nature','Nature/Walking','Outdoors']);self.assertEqual(context['tags'],['walking'])
            self.assertTrue(options['force_local']);self.assertEqual(options['fallback_model'],'vision-model');self.assertNotIn('steps',options)
            with self.assertRaisesRegex(ValueError,'folder clip changed'):
                library_context({'source':{**stamp,'size':43}},Path('/output'),{'folder':'f'*32,'clip':'c'*32})

    def test_preview_blocks_downstream_and_never_publishes_motion(self):
        node=load_node_module()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);current=info();session='c'*32
            store=node.ProcessingStore(root/'sam3d_funscript'/'processing')
            state=store.prepare(session,current,{'tracking':[region('t',method='image_motion',image_motion={'target':[12,18]})]})
            state.update(project='authored',project_path='do-not-load.json',result_current=True,report={'authored':True},editor_session='d'*32);store.write(state)
            graph=types.ModuleType('comfy_execution.graph')
            class Blocker:
                def __init__(self,value):self.value=value
            graph.ExecutionBlocker=Blocker
            management=types.ModuleType('comfy.model_management');management.throw_exception_if_processing_interrupted=lambda:None
            management.InterruptProcessingException=type('Interrupted',(Exception,),{})
            server=types.ModuleType('server');server.PromptServer=types.SimpleNamespace(instance=types.SimpleNamespace(send_sync=lambda *args:None))
            node.folder_paths.get_output_directory=lambda:str(root)
            request={'region_id':'t','at_ms':100,'target':'hand'}
            kwargs=dict(video=object(),model_file='unused',operation='auto_target',unique_id='1',
                plan_json={'revision':state['revision'],'plan':state['plan'],'image_target':request},
                extra_pnginfo={'workflow':{'nodes':[{'id':1,'properties':{'s3f_timeline_session':session}}]}})
            module=importlib.import_module(node.__package__+'.sam3d_funscript.image_target')
            with patch.dict(sys.modules,{'comfy_execution.graph':graph,'comfy.model_management':management,'server':server}), \
                 patch.object(node,'video_input_range',return_value=('source',0,0)),patch.object(node,'source_info',return_value=current), \
                 patch.object(node,'bind_motion_editor',side_effect=AssertionError('No editor change')), \
                 patch.object(node,'publish_motion',side_effect=AssertionError('No motion export')), \
                 patch.object(module,'suggest_target',return_value={'target':None,'reason':'Hidden'}) as worker:
                result=node.S3F_ProcessingTimeline().run(**kwargs)
                self.assertIsInstance(result['result'][0],Blocker);self.assertEqual(result['ui']['s3f_image_target'][0]['reason'],'Hidden')
                self.assertEqual(worker.call_args.args[2],request);self.assertEqual(store.read(session),state)
                worker.side_effect=RuntimeError('Vision unavailable')
                with self.assertRaisesRegex(RuntimeError,'Vision unavailable'):node.S3F_ProcessingTimeline().run(**kwargs)
                self.assertEqual(store.read(session),state)


if __name__=='__main__':unittest.main()
