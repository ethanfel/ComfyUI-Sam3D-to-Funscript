"""Folder node dispatch with real video/store setup and inference replaced by a stub."""
import json
import importlib
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch
import test_folder_store
from test_processing_session import load_node_module
from sam3d_funscript.folder_store import FolderStore


class FolderNodeTests(unittest.TestCase):
    video = test_folder_store.FolderStoreTests.video

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name);self.videos=self.base/'videos';self.videos.mkdir()
        self.video('a.mp4');self.video('sub/b.mp4')
        self.node=load_node_module();self.calls=[];self.events=[]
        review=importlib.import_module(self.node.__package__+'.sam3d_funscript.folder_review')
        self.preflight=patch.object(review,'preflight',return_value={'ok':True,'checks':[],'errors':[]}).start()
        self.store=FolderStore(self.base/'output'/'sam3d_funscript')
        tag_jobs=importlib.import_module(self.node.__package__+'.sam3d_funscript.tag_jobs')
        self.tag_enqueue=patch.object(tag_jobs.TagJobs,'enqueue').start()
        self.listing=self.store.prepare(str(self.videos));self.folder=self.listing['folder']
        self.addCleanup(patch.stopall)
        patch.object(self.node.folder_paths,'get_output_directory',return_value=str(self.base/'output'),create=True).start()
        graph=types.ModuleType('comfy_execution.graph');graph.ExecutionBlocker=lambda reason:None
        video=types.ModuleType('comfy_api.latest._input_impl.video_types');video.VideoFromFile=lambda path:path
        management=types.ModuleType('comfy.model_management')
        class Interrupted(Exception):pass
        management.InterruptProcessingException=Interrupted;management.throw_exception_if_processing_interrupted=lambda:None
        server=types.ModuleType('server');server.PromptServer=types.SimpleNamespace(instance=types.SimpleNamespace(send_sync=lambda name,event:self.events.append((name,event))))
        patch.dict('sys.modules',{'comfy_execution.graph':graph,'comfy_api.latest._input_impl.video_types':video,'comfy.model_management':management,'server':server}).start()

    def run_node(self, **kwargs):
        return self.node.S3F_FolderTimeline().run(str(self.videos),'test-model',unique_id='9',**kwargs)

    def test_h3_node_keeps_folder_editor_and_applies_project_confidence(self):
        from test_h3_project import project_fixture
        from sam3d_funscript.h3_project import set_confidence
        project = self.base / 'H3'; project_fixture(project, self.videos / 'a.mp4')
        listing = self.store.prepare(str(project), kind='h3'); entry = listing['entries'][0]
        set_confidence(project, .25)
        with patch.object(self.node.S3F_ProcessingTimeline, 'run', side_effect=self.parent):
            prepared = self.node.S3F_H3ProjectTimeline().run(str(project), 'test-model', unique_id='9')
            workflow = {'workflow': {'nodes': [{'id':9, 'type':'S3F_H3ProjectTimeline', 'properties':{'s3f_timeline_session':entry['timeline']}}]}}
            self.node.S3F_H3ProjectTimeline().run(str(project), 'test-model', video_name=entry['name'], operation='automatic', unique_id='9', extra_pnginfo=workflow)
        self.assertEqual(prepared['ui']['s3f_folder'][0], listing['folder'])
        self.assertEqual(self.calls[-1][0], str(project / entry['name']))
        self.assertEqual(json.loads(self.calls[-1][2]['plan_json'])['automatic_options']['confidence'], .25)
        self.assertEqual(json.loads(self.calls[-1][2]['plan_json'])['automatic_options']['min_track_confidence'], .25)
        self.assertEqual(self.node.motion_editor_session(workflow['workflow'], '9', entry['timeline']), entry['editor_session'])

    def test_h3_prepare_keeps_selected_main_when_no_main_needs_processing(self):
        from test_h3_project import project_fixture, write
        project = self.base / 'H3'; project_fixture(project, self.videos / 'a.mp4')
        listing = self.store.prepare(str(project), kind='h3')
        for entry in listing['entries']:
            video = project / entry['name']
            write(video.parents[2] / 'main_take.json', {'take_id':'take_0001'})
            if entry['h3']['take'] == 'take_0001':
                write(video.with_suffix('.funscript'), {'actions':[{'at':0,'pos':50},{'at':1000,'pos':50}]})
        self.store.scan(listing['folder'], refresh=True)
        with patch.object(self.node.S3F_ProcessingTimeline, 'run', side_effect=self.parent):
            prepared = self.node.S3F_H3ProjectTimeline().run(str(project), 'test-model', unique_id='9')
        self.assertTrue(prepared['ui']['s3f_folder_entry'][0]['h3']['main'])
        self.assertEqual(prepared['ui']['s3f_folder_entry'][0]['h3']['take'], 'take_0001')

    def parent(self, video, model, **kwargs):
        self.calls.append((video,model,kwargs))
        session=next(n for n in kwargs['extra_pnginfo']['workflow']['nodes'] if str(n['id'])=='9')['properties']['s3f_timeline_session']
        state=self.store.plans.read(session)
        if kwargs['operation']=='automatic':
            state.update(editor_only=False,report={'jobs':[{'state':'complete'}]})
            self.store.plans.write(state)
        return {'ui':{'s3f_timeline':[session]},'result':({},state['project_path'])}

    def test_prepare_imports_and_returns_existing_main_without_inference(self):
        (self.videos/'a.funscript').write_text('{"actions":[{"at":0,"pos":17}]}')
        with patch.object(self.node.S3F_ProcessingTimeline,'run',side_effect=self.parent):
            result=self.run_node(video_name='a.mp4')
        self.assertEqual(result['result'][0]['scripts']['L0']['actions'][0]['pos'],17)
        self.assertEqual(self.calls[0][2]['operation'],'prepare')
        self.assertTrue(result['ui']['s3f_folder_entry'][0]['script_versions'])

    def test_bulk_reprocess_preserves_plan_and_skips_inference_cache(self):
        entry=self.listing['entries'][0];self.store.open(self.folder,entry['id'])
        state=self.store.plans.read(entry['timeline']);state['report']={'jobs':[]};state['editor_only']=False
        state['plan']['tracking'][0]['name']='Keep my region';self.store.plans.write(state)
        (self.videos/'a.funscript').write_text('{"actions":[{"at":0,"pos":17}]}')
        with patch.object(self.node.S3F_ProcessingTimeline,'run',side_effect=self.parent):
            result=self.run_node(operation='automatic',plan_json=json.dumps({'folder_batch':{'clip_ids':[entry['id']],'reprocess':True}}))
        options=self.calls[-1][2]
        self.assertEqual(options['operation'],'all');self.assertFalse(options['use_cache'])
        submitted=json.loads(options['plan_json'])
        self.assertEqual({k:v for k,v in submitted.items() if k!='vision_context'},{'plan':{},'preserve_main':True})
        self.assertEqual(submitted['vision_context'],{'folder':self.folder,'clip':entry['id']})
        self.assertEqual(self.store.plans.read(entry['timeline'])['plan']['tracking'][0]['name'],'Keep my region')
        self.assertEqual(result['ui']['s3f_folder_batch'][0]['failed'],[])
        self.assertTrue(any(v['name']=='Before bulk reprocess' for v in self.store.versions(self.folder,entry['id'])))

    def test_selected_browser_batch_passes_only_requested_clip_to_inference(self):
        chosen=self.listing['entries'][1]
        with patch.object(self.node.S3F_ProcessingTimeline,'run',side_effect=self.parent):
            result=self.run_node(operation='automatic',plan_json=json.dumps({'folder_batch':{'clip_ids':[chosen['id']]}}))
        self.assertEqual([Path(call[0]).name for call in self.calls],['b.mp4'])
        self.assertEqual(result['ui']['s3f_folder_batch'][0]['completed'],['sub/b.mp4'])

    def test_queue_cotracker_mode_reaches_each_clip_and_prepares_lookahead(self):
        queue_module=importlib.import_module(self.node.__package__+'.sam3d_funscript.folder_queue')
        vision_module=importlib.import_module(self.node.__package__+'.sam3d_funscript.queue_vision')
        (self.videos/'a.mp4').rename(self.videos/'Neutral_civitai_123_original.mp4')
        queue=queue_module.FolderQueue(self.store.root)
        queue.change(self.folder,'add',{'items':[{'id':'123'}]})
        queue.change(self.folder,'method',{'method':'cotracker'})
        ticket=queue.start(self.folder)['ticket']
        with patch.object(vision_module,'prefetch_scenes') as prepare,patch.object(self.node.S3F_ProcessingTimeline,'run',side_effect=self.parent):
            self.run_node(operation='automatic',plan_json=json.dumps({'folder_queue':{'ticket':ticket}}))
        prepare.assert_called_once()
        self.assertEqual(len(self.calls),1)
        self.assertEqual(json.loads(self.calls[0][2]['plan_json'])['automatic_options']['method'],'cotracker')
        self.assertTrue(all(call.kwargs['automatic_method']=='cotracker' for call in self.preflight.call_args_list))
        self.assertEqual(queue.read(self.folder)['items'][0]['state'],'ready')

    def test_queue_existing_draft_adds_cotracker_with_recovery_and_best_selection(self):
        queue_module=importlib.import_module(self.node.__package__+'.sam3d_funscript.folder_queue')
        vision_module=importlib.import_module(self.node.__package__+'.sam3d_funscript.queue_vision')
        (self.videos/'a.mp4').rename(self.videos/'Neutral_civitai_123_original.mp4')
        queue=queue_module.FolderQueue(self.store.root)
        queue.change(self.folder,'add',{'items':[{'id':'123'}]})
        entry=self.store.entry(self.folder,queue.read(self.folder)['items'][0]['clip'])[0]
        self.store.open(self.folder,entry['id'])
        plan=self.store.plans.read(entry['timeline']);plan['editor_only']=False
        plan['plan']['tracking'][0]['automatic']=dict(version=1,suggest=True,people=[],review=[])
        self.store.plans.write(plan)
        queue.change(self.folder,'method',{'method':'cotracker'})
        queue.change(self.folder,'include_drafts',{})
        ticket=queue.start(self.folder)['ticket']
        with patch.object(vision_module,'prefetch_scenes'),patch.object(self.node.S3F_ProcessingTimeline,'run',side_effect=self.parent):
            self.run_node(operation='automatic',plan_json=json.dumps({'folder_queue':{'ticket':ticket}}),use_cache=False)
        options=self.calls[0][2];submitted=json.loads(options['plan_json'])
        self.assertEqual(submitted['automatic_options']['method'],'cotracker')
        self.assertEqual(submitted['plan'],{},'Queue options must reuse the saved shot IDs and candidate cache')
        self.assertTrue(submitted['select_best']);self.assertFalse(submitted['preserve_main'])
        self.assertTrue(options['use_cache'])
        names={v['name'] for v in self.store.versions(self.folder,entry['id'])}
        self.assertIn('Before CoTracker comparison',names);self.assertIn('CoTracker comparison',names)
        self.assertEqual(queue.read(self.folder)['items'][0]['state'],'ready')

    def test_persistent_queue_generates_a_draft_for_only_the_selected_clip(self):
        from test_draft_quality import automatic_draft
        queue_module=importlib.import_module(self.node.__package__+'.sam3d_funscript.folder_queue')
        (self.videos/'a.mp4').rename(self.videos/'Neutral_civitai_123_original.mp4')
        queue=queue_module.FolderQueue(self.store.root)
        queue.change(self.folder,'add',{'items':[{'id':'123'}]})
        ticket=queue.start(self.folder)['ticket']
        def generated(video,model,**kwargs):
            result=self.parent(video,model,**kwargs)
            result['result']=(automatic_draft(),result['result'][1])
            return result
        with patch.object(self.node.S3F_ProcessingTimeline,'run',side_effect=generated):
            result=self.run_node(operation='automatic',plan_json=json.dumps({'folder_queue':{'ticket':ticket}}))
        self.assertEqual(len(self.calls),1)
        self.assertEqual(queue.read(self.folder)['items'][0]['state'],'ready')
        entry=self.store.scan(self.folder)['entries'][0]
        self.assertEqual(entry['auto_quality']['level'],5)
        self.assertIn('clean auto draft',entry['tags'],'The tag is ready before the first human review')
        self.assertEqual(entry['review_pool'],'candidate')
        self.tag_enqueue.assert_called_once_with(self.folder,entry['id'])
        self.assertNotIn('s3f_folder_entry',result['ui'])
        self.assertEqual(list(self.videos.rglob('*.funscript')),[])

    def test_explicit_reprocessing_allowed_for_scripted_clip_but_stale_selection_rejected(self):
        entry=self.listing['entries'][0]
        (self.videos/'a.funscript').write_text('{"actions":[{"at":0,"pos":17}]}')
        extra={'workflow':{'nodes':[{'id':9,'type':'S3F_FolderTimeline','properties':{'s3f_timeline_session':entry['timeline']}}]}}
        with patch.object(self.node.S3F_ProcessingTimeline,'run',side_effect=self.parent):
            result=self.run_node(video_name='a.mp4',operation='automatic',extra_pnginfo=extra)
            with self.assertRaises(self.node.PlanConflict):self.run_node(video_name='sub/b.mp4',operation='automatic',extra_pnginfo=extra)
        self.assertEqual(len(self.calls),1)
        self.assertEqual((self.videos/'a.funscript').read_text(),'{"actions":[{"at":0,"pos":17}]}')
        opened=result['ui']['s3f_folder_entry'][0]
        self.assertEqual(opened['script_versions'],self.store.script_versions(self.videos/'a.mp4'))
        editor=self.store.editors.read(entry['editor_session'])
        editor['project']['scripts']['L0']['actions']=[{'at':0,'pos':63}]
        saved=self.store.editors.save(entry['editor_session'],editor['project'],editor['revision'])
        approved=self.store.approve(self.folder,entry['id'],saved['revision'],True,opened['script_versions'])
        self.assertEqual(json.loads((self.videos/'a.funscript').read_text())['actions'][0]['pos'],63)
        self.assertEqual(Path(approved['backups'][0]).read_text(),'{"actions":[{"at":0,"pos":17}]}')

    def test_reprocessing_keeps_original_snapshot_when_sidecar_changes_during_run(self):
        from sam3d_funscript.processing_store import PlanConflict
        entry=self.listing['entries'][0];sidecar=self.videos/'a.funscript'
        sidecar.write_text('{"actions":[{"at":0,"pos":17}]}')
        expected=self.store.script_versions(self.videos/'a.mp4')
        extra={'workflow':{'nodes':[{'id':9,'type':'S3F_FolderTimeline','properties':{'s3f_timeline_session':entry['timeline']}}]}}
        def processing(*args,**kwargs):
            sidecar.write_text('{"actions":[{"at":0,"pos":42}]}')
            return self.parent(*args,**kwargs)
        with patch.object(self.node.S3F_ProcessingTimeline,'run',side_effect=processing):
            result=self.run_node(video_name='a.mp4',operation='automatic',extra_pnginfo=extra)
        opened=result['ui']['s3f_folder_entry'][0]
        self.assertEqual(opened['script_versions'],expected,'Processing must not silently accept a changed sidecar')
        editor=self.store.editors.read(entry['editor_session'])
        with self.assertRaises(PlanConflict):
            self.store.approve(self.folder,entry['id'],editor['revision'],True,opened['script_versions'])
        self.assertEqual(sidecar.read_text(),'{"actions":[{"at":0,"pos":42}]}')

    def test_bulk_runs_one_node_per_video_without_navigating_review(self):
        self.video('sub/c.mp4')
        (self.videos/'a.funscript').write_text('{"actions":[{"at":0,"pos":17}]}')
        def worker(video,model,**kwargs):
            if video.endswith('c.mp4') and kwargs['operation']=='automatic':raise ValueError('No person')
            return self.parent(video,model,**kwargs)
        with patch.object(self.node.S3F_ProcessingTimeline,'run',side_effect=worker):
            result=self.run_node(video_name='a.mp4',operation='automatic',plan_json=json.dumps({'folder_batch':{'subfolder':'sub'}}),batch_size=64)
        batch=result['ui']['s3f_folder_batch'][0]
        self.assertEqual(batch['completed'],['sub/b.mp4']);self.assertEqual(batch['failed'][0]['name'],'sub/c.mp4')
        self.assertNotIn('s3f_folder_entry',result['ui'],'Background completion must not navigate the review workspace')
        self.assertEqual(self.calls[0][2]['batch_size'],64)
        submitted=json.loads(self.calls[0][2]['plan_json'])
        self.assertEqual(submitted['automatic_options'],{'method':'sam3d'})
        self.assertEqual(submitted['vision_context']['folder'],self.folder)
        self.assertEqual(len(list(self.videos.rglob('*.funscript'))),1)
        self.assertTrue(self.events)

    def test_missing_model_preflight_prevents_any_inference(self):
        self.preflight.return_value={'ok':False,'checks':[],'errors':['SAM3D model missing']}
        with patch.object(self.node.S3F_ProcessingTimeline,'run',side_effect=self.parent),self.assertRaisesRegex(ValueError,'preflight'):
            self.run_node(operation='automatic',plan_json='{"folder_batch":{}}')
        self.assertEqual(self.calls,[])
        self.assertIsNone(self.store.scan(self.folder)['batch'])

    def test_subfolder_preset_reaches_automatic_plan_and_sampling(self):
        entry=self.listing['entries'][1]
        self.store.preset(self.folder,'sub',{'preferred_anchor':'mouth','smoothing_ms':60,'sample_fps':12,'batch_size':32})
        extra={'workflow':{'nodes':[{'id':9,'properties':{'s3f_timeline_session':entry['timeline']}}]}}
        with patch.object(self.node.S3F_ProcessingTimeline,'run',side_effect=self.parent):
            self.run_node(video_name=entry['name'],operation='automatic',extra_pnginfo=extra)
        options=self.calls[0][2]
        self.assertEqual((options['sample_fps'],options['batch_size']),(12,32))
        self.assertEqual(json.loads(options['plan_json'])['automatic_options']['folder_preset']['preferred_anchor'],'mouth')

if __name__=='__main__':unittest.main()
