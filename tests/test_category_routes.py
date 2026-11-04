"""Category HTTP actions and speech queue submission, using neutral media."""
import sys
import types
import unittest
from unittest.mock import AsyncMock, patch

import test_frame_routes as fixtures


class CategoryRouteTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.FrameRouteTests.asyncSetUp

    def library(self):
        from frame_route_fixture.sam3d_funscript.folder_store import FolderStore
        store = FolderStore(self.root/'sam3d_funscript')
        listing = store.prepare(str(self.root), False)
        self.folder, self.clip = listing['folder'], listing['entries'][0]['id']
        self.base = f'/sam3d_funscript/categories/{self.folder}'
        server = sys.modules['server'].PromptServer.instance
        self.queued = []
        server.prompt_queue = types.SimpleNamespace(
            get_current_queue=lambda: ([], self.queued), put=self.queued.append,
            delete_queue_item=lambda predicate: self.queued.__setitem__(slice(None), [i for i in self.queued if not predicate(i)]))
        server.trigger_on_prompt = lambda body: body
        server.node_replace_manager = types.SimpleNamespace(apply_replacements=lambda graph: None)
        server.number = 0
        return store

    async def post(self, action, body=None, expected=200):
        response = await self.client.post(self.base+'/'+action, json=body or {})
        self.assertEqual(response.status, expected, await response.text())
        return await response.json() if expected==200 else await response.text()

    async def test_lightweight_rule_saves_polling_and_shared_rules(self):
        self.library()
        with patch('frame_route_fixture.sam3d_funscript.folder_store.FolderStore.scan',side_effect=AssertionError('No library scan')):
            shared=await self.post('save',dict(scope='library',revision=0,rule={'tags_all':['outdoors']}))
            category=await self.post('save',dict(path='Nature/Walk',inherit=True,rule={'tags_any':['walking']}))
            result=await self.post('rules')
        self.assertEqual(result['shared_rule'],shared);self.assertEqual(result['categories'],[category]);self.assertIn('tag_job',result)
        await self.post('save',dict(scope='library',revision=0,rule={}),expected=409)
        await self.post('apply',dict(items=[dict(clip=self.clip,categories=['a','b'])]),expected=400)

    async def test_visual_refine_queue_and_manual_assignment(self):
        store=self.library()
        category=await self.post('save',dict(path='Nature/Walking',rule={'tags_all':['walking']}))
        execution=types.SimpleNamespace(validate_prompt=AsyncMock(return_value=(True,None,['speech'],{})),SENSITIVE_EXTRA_DATA_KEYS=[])
        with patch.dict(sys.modules,execution=execution):
            job=(await self.post('audit_start',dict(settings={'mode':'audit'})))['job']
            await self.post('audit_stop')
            refined=(await self.post('audit_refine',dict(clip_ids=[self.clip],settings={'tag_corrections':True,'confidence':.8})))['job']
            self.assertEqual(refined['recheck_ids'],[self.clip]);self.assertTrue(refined['refine_clips_only'])
            self.assertEqual(self.queued[0][2]['speech']['class_type'],'S3F_CategoryAudit')
            await self.post('audit_assign',dict(job=job['id'],clip=self.clip,path=category['path']),expected=409)
            await self.post('audit_stop')
            assigned=await self.post('audit_assign',dict(job=job['id'],clip=self.clip,path=category['path']))
            self.assertEqual(assigned['assigned'],category['path'])
            self.assertEqual(store.read(self.folder)['decisions'][self.clip]['category_paths'],[category['path']])
            await self.post('audit_undo',dict(history=assigned['history_id']))
            self.assertEqual(store.read(self.folder)['decisions'][self.clip]['category_paths'],[])

    async def test_visual_review_queue_status_stop_resume_and_validation(self):
        self.library()
        execution=types.SimpleNamespace(validate_prompt=AsyncMock(return_value=(True,None,['speech'],{})),SENSITIVE_EXTRA_DATA_KEYS=[])
        with patch.dict(sys.modules,execution=execution):
            job=(await self.post('audit_start',dict(settings={'mode':'audit'})))['job']
            self.assertEqual(self.queued[0][2]['speech']['class_type'],'S3F_CategoryAudit')
            await self.post('audit_start',dict(settings={'mode':'audit'}),expected=409)
            with patch('frame_route_fixture.sam3d_funscript.folder_store.FolderStore.scan',side_effect=AssertionError('No status scan')):
                self.assertEqual((await self.post('audit_status'))['job']['id'],job['id'])
            await self.post('audit_apply',dict(job=job['id'],clips=[self.clip]),expected=409)
            self.assertEqual((await self.post('audit_stop'))['job']['stage'],'stopped')
            self.assertFalse(self.queued)
            resumed=(await self.post('audit_retry'))['job']
            self.assertEqual(resumed['id'],job['id']);self.assertNotEqual(resumed['prompt_id'],job['prompt_id'])
            await self.post('audit_stop')
            await self.post('audit_start',dict(settings={'discover':True,'parent':'missing'}),expected=400)

    async def test_score_cache_batch_is_scoped_and_reuses_completed_tags(self):
        store=self.library()
        from frame_route_fixture.sam3d_funscript.civitai_metadata import CivitaiMetadata, RUNNING
        metadata=CivitaiMetadata(store.root);self.addCleanup(RUNNING.clear)
        listing={'entries':[{'id':self.clip,'civitai_tag_id':'123'},{'id':'other','civitai_tag_id':'456'}]}
        with patch('frame_route_fixture.sam3d_funscript.category_manager.CategoryManager.material',return_value=(listing,{},{})),patch('frame_route_fixture.sam3d_funscript.civitai_metadata.threading') as thread:
            first=await self.post('tag_scores',dict(clip_ids=[self.clip]))
            self.assertEqual(first['tag_job']['total'],1)
            args=thread.Thread.call_args.kwargs['args'];self.assertEqual(args[1],['123'])
            await self.post('tag_scores',dict(clip_ids=['missing']),expected=409)
        with patch('frame_route_fixture.sam3d_funscript.clip_tags.civitai_tag_data',return_value=[dict(id=1,name='walking',score=5,upVotes=2,downVotes=0)]):metadata.run(*args)
        self.assertEqual((await self.post('rules'))['tag_job']['stage'],'complete')
        with patch('frame_route_fixture.sam3d_funscript.category_manager.CategoryManager.material',return_value=(listing,{},{})),patch('frame_route_fixture.sam3d_funscript.civitai_metadata.threading') as thread:
            cached=await self.post('tag_scores',dict(clip_ids=[self.clip]))
            self.assertEqual(cached['tag_job']['skipped'],1);thread.Thread.assert_not_called()

    async def test_length_rules_and_copy_route(self):
        self.library()
        category=await self.post('save',dict(path='Nature/Walk',rule={'min_duration':.1,'max_duration':600,'tags_any':['walking']}))
        copies=await self.post('duplicate',dict(source_path='Nature/Walk',target_parent='Long'))
        self.assertEqual(copies['created'][0]['path'],'Long/Walk')
        self.assertEqual(copies['created'][0]['rule'],category['rule'])
        skipped=await self.post('duplicate',dict(source_path='Nature/Walk',target_parent='Long'))
        self.assertEqual(skipped,dict(created=[],skipped=['Long/Walk']))
        await self.post('save',dict(path='Invalid',rule={'min_duration':20,'max_duration':10}),expected=400)
        status=await self.post('status')
        self.assertGreater(status['entries'][0]['duration_seconds'],0)

    async def test_native_queue_stop_resume_and_missing_only(self):
        store = self.library()
        execution = types.SimpleNamespace(validate_prompt=AsyncMock(return_value=(True, None, ['speech'], {})), SENSITIVE_EXTRA_DATA_KEYS=[])
        with patch.dict(sys.modules, execution=execution):
            first = (await self.post('transcribe'))['job']
            self.assertEqual(len(self.queued), 1)
            self.assertEqual(self.queued[0][2]['speech']['class_type'], 'S3F_SpeechBatch')
            self.assertEqual(self.queued[0][2]['speech']['inputs']['request_id'], first['id'])
            await self.post('transcribe', expected=409)
            self.assertEqual(len(self.queued), 1)
            with patch('frame_route_fixture.sam3d_funscript.category_manager.CategoryManager.status',side_effect=AssertionError('Must not scan the library for progress')):
                progress=await self.post('speech_status')
                self.assertEqual(progress['job']['id'],first['id'])
            stopped = (await self.post('stop'))['job']
            self.assertEqual(stopped['stage'], 'stopped'); self.assertEqual(self.queued, [])
            resumed = (await self.post('retry'))['job']
            self.assertEqual(resumed['id'], first['id'])
            self.assertNotEqual(resumed['prompt_id'], first['prompt_id'])
            # The actual CPU/media path detects this neutral clip's absent audio.
            from frame_route_fixture.sam3d_funscript.speech_batch import SpeechBatch
            result = SpeechBatch(store.root).run(self.folder, first['id'])
            self.assertEqual(result['items'][0]['result'], 'no_audio')
            self.queued.clear()
            ready = await self.post('status')
            self.assertEqual(ready['entries'][0]['speech_state'], 'no_audio')
            self.assertIn('/user/', ready['database'])
            second = (await self.post('transcribe'))['job']
            self.assertEqual(second['stage'], 'complete'); self.assertEqual(self.queued, [])
            transcript = (await self.post('transcript', {'clip': self.clip}))['timing']
            self.assertEqual(transcript['audio_status'], 'no_audio')

    async def test_rules_preview_stale_apply_and_validation_failure(self):
        store = self.library()
        category = await self.post('save', {'path':'Silent','rule':{'speech_state':'no_audio'}})
        self.assertEqual(await self.post('learn'),dict(created=0,learned=0))
        await self.post('learn',{'exclude_path':[]},expected=400)
        await self.post('learn',{'exclude_paths':'Silent'},expected=400)
        await self.post('learn',{'exclude_paths':[{}]},expected=400)
        self.assertEqual(await self.post('learn',{'exclude_paths':['Silent','New draft']}),dict(created=0,learned=0))
        self.assertEqual(await self.post('learn',{'exclude_id':category['id'],'exclude_path':'New draft'}),dict(created=0,learned=0))
        self.assertIn('Silent',(await self.post('status'))['tag_profiles'])
        await self.post('save', {**category, 'revision':0}, expected=409)
        await self.post('save', {'path':'../outside'}, expected=400)
        execution = types.SimpleNamespace(validate_prompt=AsyncMock(return_value=(False, 'Node unavailable', [], {})), SENSITIVE_EXTRA_DATA_KEYS=[])
        with patch.dict(sys.modules, execution=execution):
            await self.post('transcribe', expected=400)
        self.assertEqual((await self.post('status'))['job']['stage'], 'error')
        self.assertFalse(self.queued)
        await self.post('assign', {'clip_ids':[self.clip],'category':category['id']})
        self.assertEqual((await self.post('status'))['entries'][0]['categories'], ['Silent'])
        await self.post('delete', category)
        self.assertEqual((await self.post('status'))['entries'][0]['categories'], [])
        self.assertTrue(self.video.is_file())
        for asset in ('category-manager.mjs', 'category-manager.css'):
            response = await self.client.get('/sam3d_funscript/assets/'+asset)
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers['Cache-Control'], 'no-cache')

    async def test_translation_settings_and_original_transcript_response(self):
        from test_speech_translation import french, translated
        from frame_route_fixture.sam3d_funscript.foley import DEFAULTS, source_stamp
        from frame_route_fixture.sam3d_funscript.speech_store import SpeechStore
        store=self.library();speech=SpeechStore(store.root)
        original=french(source_stamp(self.video));speech.put(self.folder,self.clip,original)
        translation=translated({self.clip:original},'en',DEFAULTS,lambda:None,lambda _:None)[self.clip]
        speech.put_translation(self.folder,self.clip,original,translation)
        await self.post('transcribe',{'translation':{'enabled':'yes','language':'en'}},expected=400)
        await self.post('transcribe',{'translation':{'enabled':True,'language':'../fr'}},expected=400)
        result=await self.post('transcribe',{'translation':{'enabled':True,'language':'en'}})
        self.assertEqual(result['job']['stage'],'complete');self.assertFalse(self.queued)
        status=await self.post('status')
        self.assertTrue(status['translation_supported'])
        self.assertEqual(status['speech_translation'],{'enabled':True,'language':'en'})
        timing=(await self.post('transcript',{'clip':self.clip}))['timing']
        self.assertEqual(timing['translation'],translation)
        self.assertEqual(timing['words'],original['words'])
        self.assertEqual(speech.latest(self.folder,self.clip),original)
        await self.post('transcribe',{'translation':{'enabled':False,'language':'en'}})
        self.assertEqual((await self.post('transcript',{'clip':self.clip}))['timing'],original)


if __name__=='__main__': unittest.main()
