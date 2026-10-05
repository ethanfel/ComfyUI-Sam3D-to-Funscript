"""Automatic Foley uses the native queue and checkpoints each expensive stage."""
import copy
import sys
import types
import unittest
from unittest.mock import Mock, patch

import test_foley as fixtures
import test_foley_speech as speech_fixtures
import test_frame_routes as route_fixtures
from sam3d_funscript.foley import FoleyStore, DEFAULTS
from sam3d_funscript.foley_speech import automatic_dialogue, dialogue, timed_context


class AutoFoleyTests(unittest.TestCase):
    setUp=fixtures.FoleyTests.setUp
    generate=fixtures.FoleyTests.generate

    def start(self, **kwargs):
        return self.store.prepare(self.folder,self.clip,'auto','a'*32,**kwargs)

    def extract(self, source, cache, job, check, progress):
        return speech_fixtures.timing(job['source'])

    def run_job(self, job, **kwargs):
        return self.store.run(self.folder,self.clip,job['id'],transcriber=kwargs.get('transcriber',self.extract),
            prompt_writer=kwargs.get('prompt_writer',lambda *args:'Fresh sound prompt.'),generator=kwargs.get('generator',self.generate))

    def test_profile_mode_timings_and_settings_are_pinned_and_result_is_only_a_take(self):
        profiles=self.store.profiles('profile_save',dict(name='Gentle',instruction='Gentle delivery.',speech='',rewrite='Make it welcoming.'))
        profile=profiles['items'][0]
        self.store.save(self.folder,self.clip,dict(mode='inner_voice',dialogue={'wording':'replace'},prompt='',settings={**DEFAULTS,'voice_reference':'none'}))
        original=self.video.read_bytes();before=copy.deepcopy(self.folders.read(self.folder).get('decisions'))
        job=self.start(profile_id=profile['id']);self.assertEqual(job['mode'],'inner_voice')
        self.store.profiles('profile_save',dict(id=profile['id'],name='Gentle',instruction='Changed after queueing.',speech='Changed words.'))
        seen=[]
        def transcribe(*args):seen.append('transcribe');return self.extract(*args)
        def describe(source,cache,queued,*args):
            seen.append('prompt');self.assertEqual(queued['instruction'],'Gentle delivery.')
            self.assertTrue(queued['dialogue']['enabled']);self.assertEqual(queued['dialogue']['wording'],'replace')
            self.assertIn('Make it welcoming.',timed_context(queued,writer=True))
            return 'New inner voice prompt.'
        def generate(*args):
            seen.append('generate');self.assertEqual(args[3]['prompt'],'New inner voice prompt.')
            self.assertEqual(args[3]['mode'],'inner_voice');return self.generate(*args)
        value=self.run_job(job,transcriber=transcribe,prompt_writer=describe,generator=generate)
        self.assertEqual(seen,['transcribe','prompt','generate']);self.assertEqual(value['job']['state'],'complete')
        self.assertTrue(value['prompt_current']);self.assertEqual(value['takes'][0]['mode'],'inner_voice')
        self.assertIsNone(value['selected']);self.assertEqual(self.video.read_bytes(),original)
        self.assertEqual(self.folders.read(self.folder).get('decisions'),before)
        self.assertEqual(self.start(profile_id=profile['id'])['state'],'complete')
        self.run_job(job,generator=lambda *args:self.fail('Completed jobs cannot create a second take'))
        self.assertEqual(len(self.store.read(self.folder,self.clip)['takes']),1)

    def test_default_profile_and_plain_foley_do_not_turn_into_voice(self):
        profile=self.store.profiles('profile_save',dict(name='Room',instruction='Quiet room.',speech='Unspoken words.'))['items'][0]
        self.store.profiles('profile_default',dict(id=profile['id'],mode='foley'))
        job=self.start();self.assertEqual(job['profile']['id'],profile['id'])
        def describe(source,cache,queued,*args):
            self.assertEqual(queued['mode'],'foley');self.assertFalse(queued['dialogue']['enabled'])
            self.assertEqual(timed_context(queued,writer=True),'');return 'Quiet room.'
        value=self.run_job(job,prompt_writer=describe)
        self.assertEqual(value['takes'][0]['mode'],'foley');self.voice_library.choose.assert_not_called()

    def test_retry_after_each_failure_resumes_with_a_new_store(self):
        for index,stage in enumerate(('transcribe','prompt','generate')):
            with self.subTest(stage=stage):
                request_id=str(index+1)*32
                job=self.store.prepare(self.folder,self.clip,'auto',request_id)
                def fail(*args):raise RuntimeError('temporary failure')
                callbacks=dict(transcriber=self.extract,prompt_writer=lambda *args:'Prepared prompt.',generator=self.generate)
                key={'transcribe':'transcriber','prompt':'prompt_writer','generate':'generator'}[stage]
                callbacks[key]=fail
                with self.assertRaisesRegex(RuntimeError,'temporary failure'):self.run_job(job,**callbacks)
                failed=self.store.read(self.folder,self.clip)['job']
                self.assertEqual(failed['auto_stage'],stage);self.assertEqual(failed['state'],'error')
                self.store=FoleyStore(self.folders.root)
                retry=self.store.retry(self.folder,self.clip)
                def unexpected(*args):self.fail('A completed stage was rerun')
                result=self.run_job(retry,transcriber=self.extract if stage=='transcribe' else unexpected,
                    prompt_writer=unexpected if stage=='generate' else lambda *args:'Prepared prompt.')
                self.assertEqual(result['job']['state'],'complete');self.assertEqual(len(result['takes']),index+1)

    def test_stop_during_transcription_does_not_start_prompt_or_audio(self):
        job=self.start()
        def extract(*args):self.store.stop(self.folder,self.clip);return self.extract(*args)
        def unexpected(*args):self.fail('Cancelled job continued')
        with self.assertRaises(InterruptedError):self.run_job(job,transcriber=extract,prompt_writer=unexpected,generator=unexpected)
        value=self.store.read(self.folder,self.clip)
        self.assertEqual(value['job']['state'],'stopped');self.assertEqual(value['job']['auto_stage'],'transcribe')
        self.assertEqual(value['takes'],[])

    def test_automatic_dialogue_keeps_exact_words_edits_and_silent_mode(self):
        timing=speech_fixtures.timing({'size':1});job=dict(source=timing['source'],mode='voice',speech='Please come inside.',dialogue=dialogue({'wording':'replace'}))
        plan=automatic_dialogue(job,timing)
        self.assertEqual(plan['wording'],'replace');self.assertEqual(plan['lines'][0]['text'],job['speech'])
        self.assertEqual((plan['lines'][0]['start_ms'],plan['lines'][0]['end_ms']),(100,1000))
        edited={**plan,'lines':[{**plan['lines'][0],'text':'My edited line.'}]}
        self.assertEqual(automatic_dialogue({**job,'dialogue':edited},timing),edited)
        self.assertFalse(automatic_dialogue(job,{**timing,'words':[],'lines':[]})['enabled'])
        self.assertFalse(automatic_dialogue({**job,'mode':'foley'},timing)['enabled'])
        kept=automatic_dialogue({**job,'dialogue':dialogue({'wording':'original','rewrite':'Unused rewrite.'})},timing)
        self.assertEqual(kept['wording'],'original');self.assertEqual(len(kept['lines']),2)
        self.assertTrue(all(not row['text'] for row in kept['lines']),'Keep original never switches to replacement words')

    def test_new_clips_reuse_preferences_without_transcripts_and_existing_edits_win(self):
        profile=self.store.profiles('profile_save',dict(name='Voice',instruction='Warm voice.',speech='',rewrite='Say the opposite.'))['items'][0]
        old_timing=speech_fixtures.timing({})
        plan=speech_fixtures.plan(old_timing);plan.update(wording='replace',match_delivery=False,rewrite='Say the opposite.')
        plan['lines'][0]['text']='A clip-specific line.'
        self.store.save(self.folder,self.clip,dict(mode='inner_voice',profile_id=profile['id'],instruction='Warm voice.',speech='',dialogue=plan,settings={**DEFAULTS,'steps':37}))
        second=self.video.with_name('new.mp4');second.write_bytes(self.video.read_bytes())
        listing=self.folders.prepare(str(self.video.parent));clip=next(e['id'] for e in listing['entries'] if e['name']=='new.mp4')
        value=self.store.read(self.folder,clip)
        self.assertTrue(value['last_used_settings']);self.assertEqual(value['mode'],'inner_voice')
        self.assertEqual(value['profile_id'],profile['id']);self.assertEqual(value['settings']['steps'],37)
        self.assertEqual(value['dialogue']['wording'],'replace');self.assertFalse(value['dialogue']['match_delivery'])
        self.assertEqual(value['dialogue']['lines'],[]);self.assertEqual(value['dialogue']['timing_id'],'');self.assertFalse(value['dialogue']['enabled'])
        self.assertIsNone(value['speech_timing'])
        self.store.save(self.folder,clip,dict(mode='voice',instruction='Own direction.',profile_id=None))
        self.assertEqual(self.store.read(self.folder,self.clip)['dialogue'],plan)
        self.assertEqual(self.store.read(self.folder,self.clip)['mode'],'inner_voice')

    def test_missing_profile_does_not_mutate_saved_state(self):
        before=self.folders.read(self.folder)
        with self.assertRaisesRegex(ValueError,'profile'):self.start(profile_id='f'*32)
        self.assertEqual(self.folders.read(self.folder),before)


class AutoFoleyRouteTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=route_fixtures.FrameRouteTests.asyncSetUp

    async def test_auto_validates_models_and_enqueues_one_durable_job(self):
        from frame_route_fixture.sam3d_funscript.foley import FoleyStore as Store
        store=Store(self.root/'sam3d_funscript');listing=store.folders.prepare(str(self.root),False)
        folder,clip=listing['folder'],listing['entries'][0]['id'];base=f'/sam3d_funscript/foley/{folder}/{clip}'
        profile=store.profiles('profile_save',dict(name='Test',instruction='Soft room tone.',speech=''))['items'][0]
        server=sys.modules['server'].PromptServer.instance;queued=[]
        server.prompt_queue=types.SimpleNamespace(get_current_queue=lambda:([],queued),delete_queue_item=lambda predicate:queued.__setitem__(slice(None),[i for i in queued if not predicate(i)]))
        async def submit(owner,folder_id,clip_id,job):queued.append((0,job['prompt_id']))
        with patch('frame_route_fixture.sam3d_funscript.foley_routes.submit',side_effect=submit) as enqueue,patch('frame_route_fixture.sam3d_funscript.foley_media.validate_models') as validate:
            body={'request_id':'a'*32,'profile_id':profile['id']}
            response=await self.client.post(base+'/auto',json=body);self.assertEqual(response.status,200,await response.text())
            first=await response.json();self.assertTrue(first['auto_supported'])
            self.assertEqual(first['job']['profile']['id'],profile['id']);self.assertEqual(first['job']['kind'],'auto')
            self.assertEqual(first['job']['auto_stage'],'transcribe');validate.assert_called_once()
            await self.client.post(base+'/auto',json=body);self.assertEqual(enqueue.call_count,1)
            stopped=await (await self.client.post(base+'/stop',json={})).json()
            self.assertEqual(stopped['job']['state'],'stopped');self.assertEqual(queued,[])
            validate.reset_mock();await self.client.post(base+'/retry',json={})
            validate.assert_called_once_with(first['job']['settings']);self.assertEqual(enqueue.call_count,2)


if __name__=='__main__':unittest.main()
