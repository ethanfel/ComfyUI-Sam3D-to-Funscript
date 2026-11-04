import copy
import io
from unittest.mock import patch, MagicMock
import json
from pathlib import Path
import subprocess
import tempfile
import struct
import types
import unittest

import numpy as np

from sam3d_funscript.foley import FoleyStore, DEFAULTS, MODES, settings, source_stamp, VOICE_REFERENCE_LINE, with_voice_reference
from sam3d_funscript.foley_media import proxy, segment_windows, blend_segment, probe, capabilities, validate_models, validate_checkpoint, generate
from sam3d_funscript.folder_store import FolderStore
from sam3d_funscript.processing_store import PlanConflict
from sam3d_funscript.public_dataset import build_dataset, validate_snapshot, preserve_published_videos


class FoleyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); library = self.root/'videos'; library.mkdir()
        self.video = library/'Neutral_civitai_123_original.mp4'
        subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','testsrc2=size=128x96:rate=30','-t','1.1','-c:v','libx264','-pix_fmt','yuv420p',str(self.video)],check=True)
        self.folders = FolderStore(self.root/'output'); listing = self.folders.prepare(str(library))
        self.folder = listing['folder']; self.clip = listing['entries'][0]['id']
        self.store = FoleyStore(self.folders.root)
        # All media/network work in these store tests is synthetic.
        handoff = patch('sam3d_funscript.vllm_client.offload_for_generation')
        self.handoff = handoff.start(); self.addCleanup(handoff.stop)
        self.voice_library = MagicMock()
        self.voice_library.choose.return_value = dict(id='sample', name='Test voice', duration_seconds=2.5,
            repo='ethanfel/private-voice-library', revision='a'*40, path='curated/previews/test.mp3', sha256='b'*64)
        self.voice_library.audio.return_value = self.root/'voice.mp3'
        self.store.voice_library = lambda: self.voice_library
        self.store.save(self.folder,self.clip,dict(instruction='Soft room sounds',prompt='Gentle room ambience.',settings=DEFAULTS))

    def job(self, kind='generate', request_id='a'*32): return self.store.prepare(self.folder,self.clip,kind,request_id)

    def test_research_scene_tags_are_snapshotted_for_prompt_and_retry(self):
        state=self.folders.read(self.folder)
        state['decisions'][self.clip]={'tag_sources':{'local':['walking','wood floor']}}
        self.folders.write(state)
        job=self.job('prompt')
        self.assertEqual(job['research_context']['tags'],['walking','wood floor'])
        self.assertEqual(job['research_context']['civitai_id'],'123')
        state=self.folders.read(self.folder)
        state['decisions'][self.clip]['tag_sources']['local']=['outdoors']
        self.folders.write(state)
        def fail(source,cache,queued,*args):
            self.assertEqual(queued['research_context']['tags'],['walking','wood floor'])
            raise RuntimeError('offline')
        with self.assertRaises(RuntimeError):self.store.run(self.folder,self.clip,job['id'],prompt_writer=fail)
        retry=self.store.retry(self.folder,self.clip)
        self.assertEqual(retry['research_context'],job['research_context'])
        self.assertNotIn('token',json.dumps(retry['research_context']))

    def test_prompt_writer_receives_scene_context_and_server_side_civitai_client(self):
        state=self.folders.read(self.folder)
        state['decisions'][self.clip]={'tag_sources':{'local':['walking']}}
        self.folders.write(state)
        job=self.job('prompt')
        def complete(options,payload,check,progress,*,research):
            self.assertEqual(research.context['tags'],['walking'])
            self.assertEqual(research.civitai.library.root,self.folders.root)
            self.assertNotIn('api-key',json.dumps(payload))
            return {'choices':[{'message':{'content':json.dumps({'prompt':'Soft footsteps.'})}}]}
        with patch('sam3d_funscript.foley_media.completion',side_effect=complete):
            result=self.store.run(self.folder,self.clip,job['id'])
        self.assertEqual(result['prompt'],'Soft footsteps.')

    def test_random_voice_survives_failed_download_and_retry_without_leaking_paths(self):
        self.store.save(self.folder,self.clip,dict(mode='voice', speech='Hello.', prompt='A friendly hello.'))
        job = self.job()
        self.voice_library.audio.side_effect = [ValueError('Temporary download failure'), self.root/'voice.mp3']
        with self.assertRaisesRegex(ValueError, 'Temporary download'):
            self.store.run(self.folder,self.clip,job['id'],generator=self.generate)
        chosen = self.store.read(self.folder,self.clip)['job']['voice']
        self.store.retry(self.folder,self.clip)
        seen = []
        def render(*args): seen.append(args[3]); return self.generate(*args)
        self.store.run(self.folder,self.clip,job['id'],generator=render)
        self.voice_library.choose.assert_called_once_with(job['id'])
        self.assertEqual(seen[0]['voice'], chosen)
        self.assertEqual(seen[0]['voice_path'], str(self.root/'voice.mp3'))
        record = self.store.read(self.folder,self.clip)
        self.assertEqual(record['takes'][0]['voice'], chosen)
        self.assertNotIn('voice_path', json.dumps(record))
        self.store.select(self.folder,self.clip,job['id'])
        from sam3d_funscript.foley import export_audio
        exported, files = export_audio(self.folders.root, self.folders.read(self.folder), self.clip, 'd'*64, job['source'])
        self.assertNotIn('private-voice-library', json.dumps(exported))
        self.assertNotIn('Test voice', json.dumps(exported))
        self.assertEqual(len(files), 1)

    def test_voice_library_is_not_used_for_foley_or_legacy_requests(self):
        for index, mode in enumerate(('foley', 'voice', 'inner_voice')):
            self.store.save(self.folder,self.clip,dict(mode=mode, prompt='A quiet room.'))
            job = self.job(request_id=str(index)*32)
            if mode != 'foley':
                state = self.folders.read(self.folder)
                del state['foley']['clips'][self.clip]['job']['settings']['voice_reference']
                self.folders.write(state)
            self.store.run(self.folder,self.clip,job['id'],generator=self.generate)
        self.voice_library.choose.assert_not_called(); self.voice_library.audio.assert_not_called()

    def test_disabling_reference_requires_removing_it_from_a_saved_prompt(self):
        self.store.save(self.folder,self.clip,dict(mode='voice', prompt='Use <Audio 1> for the greeting.', settings={**DEFAULTS, 'voice_reference':'none'}))
        with self.assertRaisesRegex(ValueError, 'mentions a voice reference'): self.job()
        self.store.save(self.folder,self.clip,dict(mode='voice', prompt='A friendly greeting.', settings={**DEFAULTS, 'voice_reference':'none'}))
        job = self.job(); self.store.run(self.folder,self.clip,job['id'],generator=self.generate)
        self.voice_library.choose.assert_not_called()

    def test_chosen_voice_is_pinned_at_queue_time_and_retained_on_retry(self):
        selected = copy.deepcopy(self.voice_library.choose.return_value)
        self.voice_library.selected.return_value = selected
        self.store.save(self.folder,self.clip,dict(mode='voice', prompt='A friendly greeting.',
            settings={**DEFAULTS, 'voice_reference':'selected', 'voice_id':'c'*32}))
        job = self.job()
        self.voice_library.selected.assert_called_once_with('c'*32)
        self.assertEqual(job['voice'], selected)
        self.voice_library.selected.return_value = {**selected, 'revision':'b'*40, 'name':'Updated catalogue'}
        self.voice_library.audio.side_effect = [ValueError('Temporary failure'), self.root/'sample.mp3']
        with self.assertRaisesRegex(ValueError, 'Temporary failure'):
            self.store.run(self.folder,self.clip,job['id'],generator=self.generate)
        self.store.retry(self.folder,self.clip)
        self.store.run(self.folder,self.clip,job['id'],generator=self.generate)
        self.voice_library.selected.assert_called_once()
        self.voice_library.choose.assert_not_called()
        self.assertEqual(self.store.read(self.folder,self.clip)['takes'][0]['voice'], selected)
        self.assertEqual(self.voice_library.audio.call_args.args[0], selected)

    def test_missing_selected_voice_cannot_queue_a_random_substitute(self):
        self.store.save(self.folder,self.clip,dict(mode='voice', prompt='A greeting.',
            settings={**DEFAULTS, 'voice_reference':'selected', 'voice_id':'c'*32}))
        self.voice_library.selected.side_effect = ValueError('Selected voice unavailable')
        before = self.folders.read(self.folder)
        with self.assertRaisesRegex(ValueError, 'unavailable'): self.job()
        self.assertEqual(self.folders.read(self.folder), before)
        self.voice_library.choose.assert_not_called()

    def test_saved_and_generated_prompts_show_voice_reference_without_altering_words(self):
        script = '(S1) says: <d>[French]Bonjour, ça va ?</d>'
        options = {**DEFAULTS, 'voice_reference':'selected', 'voice_id':'c'*32}
        value = self.store.save(self.folder,self.clip,dict(mode='voice', prompt=script, settings=options))
        self.assertEqual(value['prompt'], VOICE_REFERENCE_LINE+'\n\n'+script)
        value = self.store.save(self.folder,self.clip,dict(mode='voice', prompt=value['prompt'], settings=options))
        self.assertEqual(value['prompt'].count(VOICE_REFERENCE_LINE), 1)
        job = self.job('prompt')
        # A writer that omits the requested mapping cannot leave it invisible.
        value = self.store.run(self.folder,self.clip,job['id'],prompt_writer=lambda *args:script)
        self.assertEqual(value['prompt'], VOICE_REFERENCE_LINE+'\n\n'+script)
        self.assertNotIn('private-voice-library', value['prompt'])
        self.assertEqual(with_voice_reference(script, 'foley', options), script)
        self.assertEqual(with_voice_reference(script, 'voice', {'voice_reference':'none'}), script)
        self.assertEqual(with_voice_reference('', 'voice', options), '')
        with self.assertRaises(ValueError): with_voice_reference('x'*16000, 'voice', options)
        from sam3d_funscript.foley_media import conditioning_prompt
        runtime = conditioning_prompt({**job, 'prompt':value['prompt'], 'voice':{'name':'Test voice'}},0,1)
        self.assertEqual(runtime.count(VOICE_REFERENCE_LINE), 1)
        self.assertIn(script, runtime)
        self.assertNotIn('Do not repeat the sample words', runtime)

    def test_voice_prompt_removes_leaked_preamble_and_preserves_dialogue(self):
        from sam3d_funscript.foley_media import conditioning_prompt
        old = ('Use <Audio 1> as the voice identity and timbre reference for speaker (S1). ' * 2
            + 'Speak the requested dialogue in its requested language, using the scripted timing and expression. '
            'Do not repeat the sample words or copy its background sounds. '
            'Keep the same voice throughout, following the requested sound mix. '
            'You have not heard that sample; do not invent its accent, age, gender or other vocal characteristics. '
            'Keep this reference instruction separate from the spoken words, and retain it in your final prompt.\n\n')
        words = '<d>[French]Bonjour, ça va ?</d>'
        body = '[Shot 1] At 00:01.200, (S1) says: '+words+'\n\noverall_soundscape: Room tone.\nnon_diegetic_music: N/A'
        options = {'voice_reference':'selected'}
        for heading in ('integrated_multimodal_description:', '**integrated_multimodal_description:**', 'subject_definitions:', 'detailed_description:'):
            original = heading+'\n'+body
            expected = heading+'\n'+VOICE_REFERENCE_LINE+'\n'+body
            with self.subTest(heading=heading):
                cleaned = with_voice_reference(old+original, 'voice', options)
                self.assertEqual(cleaned, expected)
                self.assertEqual(with_voice_reference(cleaned, 'voice', options), expected)
                self.assertEqual(with_voice_reference(cleaned, 'voice', {'voice_reference':'none'}), original)
                runtime = conditioning_prompt(dict(mode='voice', prompt=old+original, voice={'name':'Test'}), 0, 3)
                self.assertTrue(runtime.startswith(expected)); self.assertNotIn('You have not heard', runtime)
                self.assertEqual(runtime.count('<Audio 1>'), 1)
        manual = 'integrated_multimodal_description: (S1), voice matching <Audio 1>, says '+words
        self.assertEqual(with_voice_reference(manual, 'voice', options), manual)
        spoken = 'integrated_multimodal_description: (S1) says <d>[English]'+old+'</d>'
        self.assertIn('<d>[English]'+old+'</d>', with_voice_reference(spoken, 'voice', options))
        self.store.save(self.folder, self.clip, dict(mode='voice', prompt=original, settings=DEFAULTS))
        state = self.folders.read(self.folder)
        state['foley']['clips'][self.clip]['prompt'] = old+original
        self.folders.write(state)
        self.assertEqual(self.store.read(self.folder, self.clip)['prompt'], expected)
        self.assertEqual(self.folders.read(self.folder)['foley']['clips'][self.clip]['prompt'], old+original)
        state['foley']['clips'][self.clip]['prompt'] = 'Manually edited prompt.'
        self.folders.write(state)
        self.assertEqual(self.store.read(self.folder, self.clip)['prompt'], 'Manually edited prompt.')

    def test_text_profiles_persist_reusable_text_and_keep_clips_untouched(self):
        before = self.folders.read(self.folder)
        data = self.store.profiles('profile_save', dict(name='Warm voice', instruction='Speak softly.', speech='Welcome back.', rewrite='Make the lines a friendly invitation.',
            prompt='Not reusable', settings={'steps':80}, dialogue={'enabled':True}, mode='voice'))
        profile = data['items'][0]
        self.assertEqual(set(profile), {'id','name','instruction','speech','rewrite'})
        profile_id = profile['id']
        self.store.profiles('profile_default', dict(mode='voice', id=profile_id))
        self.assertEqual(FoleyStore(self.folders.root).profiles()['defaults'], {'voice':profile_id})
        self.assertEqual(self.folders.read(self.folder), before)
        self.assertTrue(self.store.read(self.folder,self.clip)['direction_saved'])
        self.store.profiles('profile_save', dict(id=profile_id, name='Warm voice', instruction='Quiet room.', speech='Hello.'))
        self.assertEqual(self.store.profiles()['defaults']['voice'], profile_id)
        self.assertEqual(self.store.profiles()['items'][0]['speech'], 'Hello.')
        self.assertEqual(self.store.profiles()['items'][0]['rewrite'], 'Make the lines a friendly invitation.', 'Older clients must not erase saved rewrite text on update')
        self.store.profiles('profile_save', dict(id=profile_id, name='Warm voice', instruction='Quiet room.', speech='Hello.', rewrite=''))
        self.assertEqual(FoleyStore(self.folders.root).profiles()['items'][0]['rewrite'], '', 'An explicitly saved empty field clears rewrite text')
        self.store.profiles('profile_default', dict(mode='inner_voice', id=profile_id))
        self.store.profiles('profile_default', dict(mode='voice', id=None))
        self.assertEqual(self.store.profiles()['defaults'], {'inner_voice':profile_id})
        self.store.profiles('profile_delete', dict(id=profile_id))
        self.assertEqual(self.store.profiles(), dict(items=[], defaults={}))
        self.assertEqual(self.folders.read(self.folder), before)

    def test_profile_validation_cannot_overwrite_saved_profiles(self):
        self.store.profiles('profile_save', dict(name='Quiet', instruction='', speech=''))
        before = self.store.profiles()
        invalid = [('profile_save', dict(name='QUIET')),
                   ('profile_save', dict(name=' ')), ('profile_save', dict(name='x', speech=['bad'])),
                   ('profile_save', dict(name='x', instruction='x'*4001)),
                   ('profile_save', dict(name='x', rewrite='x'*4001)), ('profile_save', dict(name='x', rewrite=None)),
                   ('profile_delete', dict(id='../file')), ('profile_delete', dict(id='a'*32)),
                   ('profile_delete', {}), ('profile_default', dict(mode='bad', id=None))]
        for operation, body in invalid:
            with self.subTest(operation=operation), self.assertRaises(ValueError): self.store.profiles(operation, body)
            self.assertEqual(self.store.profiles(), before)

    def test_applied_profile_requires_prompt_review_until_rewritten(self):
        previous = self.store.read(self.folder,self.clip)
        body = dict(instruction='Different sound texture.', prompt=previous['prompt'], prompt_context=previous['prompt_context'], prompt_needs_review=True)
        saved = self.store.save(self.folder,self.clip,body)
        self.assertFalse(saved['prompt_current'])
        with self.assertRaisesRegex(ValueError, 'new prompt'): self.job()
        request = self.job('prompt')
        self.store.run(self.folder,self.clip,request['id'],prompt_writer=lambda *args:'Updated sound prompt.')
        current = self.store.read(self.folder,self.clip)
        self.assertTrue(current['prompt_current']); self.assertFalse(current['prompt_needs_review'])

    def test_modes_validate_without_changing_saved_work(self):
        before=self.store.read(self.folder,self.clip)
        self.assertEqual(before['mode'],'foley')
        self.assertEqual(set(before['modes']),{'foley','inner_voice','voice'})
        for invalid in ({'mode':'unknown'},{'mode':None},{'speech':['bad']},{'speech':'x'*4001},
                        {'prompt_context':None},{'prompt_context':{'mode':'voice'}}):
            with self.subTest(invalid=str(invalid)[:80]),self.assertRaises(ValueError):
                self.store.save(self.folder,self.clip,dict(prompt='Changed',**invalid))
            self.assertEqual(self.store.read(self.folder,self.clip),before)

    def test_mode_or_words_change_requires_a_matching_prompt(self):
        previous=self.store.read(self.folder,self.clip)
        body=dict(mode='inner_voice',speech='Je peux y arriver.',prompt=previous['prompt'],prompt_context=previous['prompt_context'])
        saved=self.store.save(self.folder,self.clip,body)
        self.assertEqual(saved['instruction'],MODES['inner_voice']['instruction'])
        self.assertFalse(saved['prompt_current'])
        with self.assertRaisesRegex(ValueError,'mode and words'):self.job()
        prompt_job=self.job('prompt'); seen=[]
        self.store.run(self.folder,self.clip,prompt_job['id'],prompt_writer=lambda *args:seen.append(args[2]) or '(S1) says in an off-screen voiceover: <d>[French]Je peux y arriver.</d>')
        current=self.store.read(self.folder,self.clip)
        self.assertTrue(current['prompt_current']);self.assertEqual(seen[0]['speech'],body['speech'])
        body.update(prompt=current['prompt'],prompt_context=current['prompt_context'],speech='Je suis prête.')
        self.store.save(self.folder,self.clip,body)
        with self.assertRaisesRegex(ValueError,'mode and words'):self.job(request_id='b'*32)
        body.update(prompt='(S1) says in an off-screen voiceover: <d>[French]Je suis prête.</d>',
                    prompt_context=dict(mode='inner_voice',speech=body['speech']))
        self.store.save(self.folder,self.clip,body)
        self.assertEqual(self.job(request_id='b'*32)['mode'],'inner_voice')

    def test_voice_retry_and_export_keep_original_mode(self):
        self.store.save(self.folder,self.clip,dict(mode='inner_voice',speech='A quiet thought.',prompt='(S1) says in an off-screen voiceover: <d>[English]A quiet thought.</d>'))
        job=self.job();self.store.stop(self.folder,self.clip)
        with self.assertRaises(InterruptedError):self.store.run(self.folder,self.clip,job['id'],generator=self.generate)
        self.store.save(self.folder,self.clip,dict(mode='voice',speech='Hello.',prompt='(S1) says: <d>[English]Hello.</d>'))
        retry=self.store.retry(self.folder,self.clip)
        self.assertEqual(retry['mode'],'inner_voice');self.assertEqual(retry['speech'],'A quiet thought.')
        seen=[]
        def generate(*args):
            seen.append(args[3]);return self.generate(*args)
        self.store.run(self.folder,self.clip,job['id'],generator=generate)
        self.assertEqual(seen[0]['prompt'],job['prompt'])
        value=self.store.read(self.folder,self.clip)
        self.assertEqual(value['mode'],'voice');self.assertEqual(value['takes'][0]['mode'],'inner_voice')
        self.store.select(self.folder,self.clip,job['id'])
        destination=self.root/'voice-export';build_dataset(self.folders.root,destination,folders=[self.folder])
        exported=json.loads((destination/'data/videos.jsonl').read_text())
        self.assertEqual(exported['foley']['mode'],'inner_voice')

    def test_custom_checkpoints_use_loader_inventory_without_opening_weights(self):
        custom='10Eros_Max_h3_hybrid_beta5_int8.safetensors'
        names={'diffusion_models':[DEFAULTS['model'],custom,'renamed-checkpoint.safetensors'],
               'text_encoders':[DEFAULTS['clip']], 'vae':[DEFAULTS['video_vae'],DEFAULTS['audio_vae']], 'loras':[]}
        paths=types.SimpleNamespace(get_filename_list=lambda category:names[category])
        nodes=types.SimpleNamespace(NODE_CLASS_MAPPINGS={'MiniMaxH3ChainAudioRefineSampler':object()})
        with patch.dict('sys.modules',{'folder_paths':paths,'nodes':nodes}), patch.object(Path,'open',side_effect=AssertionError('Do not scan weights to list models')):
            result=capabilities()
        self.assertTrue(result['available'])
        self.assertEqual(result['models']['model'],names['diffusion_models'])
        self.assertEqual(result['models']['lora'],[''], 'Foley remains available without any LoRAs')

    def test_optional_lora_validation_and_saved_request_settings(self):
        self.assertEqual(settings({})['lora'],'')
        for invalid in (None, '1.0', True, float('nan'), float('inf')):
            with self.subTest(strength=invalid), self.assertRaises(ValueError):
                settings({'lora_strength':invalid})
        for invalid in (None, ['first','second']):
            with self.assertRaises(ValueError):settings({'lora':invalid})
        options={**DEFAULTS,'lora':'H3/example.safetensors','lora_strength':-.35}
        self.store.save(self.folder,self.clip,dict(instruction='Quiet room',prompt='Soft fan.',settings=options))
        job=self.ready()
        self.assertEqual(job['settings'],options)
        self.assertEqual(self.store.read(self.folder,self.clip)['takes'][0]['settings']['lora'],options['lora'])
        self.assertEqual(self.store.read(self.folder,self.clip)['takes'][0]['settings']['lora_strength'],-.35)
        choices={'available':True,'models':{'model':[options['model']],'lora':['',options['lora']]}}
        paths=MagicMock()
        with patch.dict('sys.modules',{'folder_paths':paths}), patch('sam3d_funscript.foley_media.capabilities',return_value=choices), patch('sam3d_funscript.foley_media.validate_checkpoint'):
            validate_models(options)
            paths.get_full_path_or_raise.assert_called_once_with('loras',options['lora'])
            for name in ('../unlisted.safetensors','missing.safetensors'):
                with self.assertRaisesRegex(ValueError,'LoRA is unavailable'):validate_models({**options,'lora':name})
            validate_models({**options,'lora':'missing.safetensors','lora_strength':0})

    def test_generator_applies_native_model_only_lora_before_audio_sampling(self):
        class BeforeEncoding(Exception): pass
        base=types.SimpleNamespace(model=types.SimpleNamespace(model_config=types.SimpleNamespace(unet_config={'image_model':'minimax_h3'})))
        patched=object(); nodes=MagicMock(); shift=MagicMock()
        nodes.UNETLoader.return_value.load_unet.return_value=(base,)
        nodes.LoraLoaderModelOnly.return_value.load_lora_model_only.return_value=(patched,)
        shift.execute.side_effect=BeforeEncoding
        modules={'nodes':nodes,'comfy.nested_tensor':types.SimpleNamespace(NestedTensor=object),
                 'comfy_extras.nodes_minimax_h3':types.SimpleNamespace(MiniMaxH3SigmaShift=shift,_empty_av_latent=object),
                 'comfy_extras.nodes_audio':types.SimpleNamespace(vae_decode_audio=object)}
        for lora,strength,wanted in [('H3/example.safetensors',.7,patched),('H3/example.safetensors',0,base),('',1,base)]:
            with self.subTest(lora=lora,strength=strength):
                nodes.LoraLoaderModelOnly.reset_mock();shift.reset_mock()
                with patch.dict('sys.modules',modules), patch('sam3d_funscript.foley_media.validate_models'), patch('sam3d_funscript.foley_media.proxy',return_value=(self.video,{})):
                    with self.assertRaises(BeforeEncoding):
                        generate(self.video,self.root/'cache',self.root/'out',{'settings':{**DEFAULTS,'lora':lora,'lora_strength':strength}},lambda:None,lambda _:None)
                self.assertIs(shift.execute.call_args.args[0],wanted)
                if wanted is patched:nodes.LoraLoaderModelOnly.return_value.load_lora_model_only.assert_called_once_with(base,lora,strength)
                else:nodes.LoraLoaderModelOnly.assert_not_called()

    def test_kitchen_attention_preference_is_saved_and_retries_keep_it(self):
        self.assertFalse(settings({})['kitchen_attention'])
        for invalid in (None, 'true', 1, []):
            with self.subTest(value=invalid), self.assertRaises(ValueError):settings({'kitchen_attention':invalid})
        self.store.save(self.folder,self.clip,dict(prompt='Room ambience.',settings={**DEFAULTS,'kitchen_attention':True}))
        self.assertTrue(FoleyStore(self.root/'output').read(self.folder,self.clip)['settings']['kitchen_attention'])
        job=self.job();self.store.stop(self.folder,self.clip)
        with self.assertRaises(InterruptedError):self.store.run(self.folder,self.clip,job['id'],generator=self.generate)
        self.store.save(self.folder,self.clip,dict(prompt='Room ambience.',settings=DEFAULTS))
        retry=self.store.retry(self.folder,self.clip)
        self.assertTrue(retry['settings']['kitchen_attention'])
        self.store.run(self.folder,self.clip,retry['id'],generator=self.generate)
        self.assertTrue(self.store.read(self.folder,self.clip)['takes'][0]['settings']['kitchen_attention'])

    def test_kitchen_attention_uses_native_model_selector_only_when_requested(self):
        class BeforeEncoding(Exception): pass
        base=types.SimpleNamespace(model=types.SimpleNamespace(model_config=types.SimpleNamespace(unet_config={'image_model':'minimax_h3'})))
        lora=object();kitchen=object();nodes=MagicMock();shift=MagicMock();backend=MagicMock();attention=MagicMock()
        nodes.UNETLoader.return_value.load_unet.return_value=(base,)
        nodes.LoraLoaderModelOnly.return_value.load_lora_model_only.return_value=(lora,)
        backend.execute.return_value.result=(kitchen,);shift.execute.side_effect=BeforeEncoding
        modules={'nodes':nodes,'comfy.nested_tensor':types.SimpleNamespace(NestedTensor=object),
                 'comfy_extras.nodes_minimax_h3':types.SimpleNamespace(MiniMaxH3SigmaShift=shift,_empty_av_latent=object),
                 'comfy_extras.nodes_audio':types.SimpleNamespace(vae_decode_audio=object),
                 'comfy_extras.nodes_model_advanced':types.SimpleNamespace(ModelAttentionBackend=backend),
                 'comfy.ldm.modules.attention':attention}
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                backend.reset_mock();attention.reset_mock();shift.reset_mock()
                options={**DEFAULTS,'kitchen_attention':enabled,'lora':'example.safetensors'}
                with patch.dict('sys.modules',modules), patch('sam3d_funscript.foley_media.validate_models'), patch('sam3d_funscript.foley_media.proxy',return_value=(self.video,{})):
                    with self.assertRaises(BeforeEncoding):generate(self.video,self.root/'cache',self.root/'out',{'settings':options},lambda:None,lambda _:None)
                self.assertIs(shift.execute.call_args.args[0],kitchen if enabled else lora)
                if enabled:backend.execute.assert_called_once_with(lora,'comfy kitchen attention')
                else:backend.execute.assert_not_called();attention.get_attention_function.assert_not_called()
        attention.get_attention_function.return_value=None;backend.reset_mock();nodes.reset_mock()
        with patch.dict('sys.modules',modules), patch('sam3d_funscript.foley_media.validate_models'):
            with self.assertRaisesRegex(ValueError,'Kitchen attention is unavailable'):
                generate(self.video,self.root/'cache',self.root/'out',{'settings':{**DEFAULTS,'kitchen_attention':True}},lambda:None,lambda _:None)
        backend.execute.assert_not_called();nodes.UNETLoader.assert_not_called()

    def test_selected_checkpoint_checks_architecture_and_copy_completion(self):
        path=self.root/'renamed-checkpoint.safetensors'
        def write(keys):
            header=json.dumps({key:dict(dtype='F32',shape=[1],data_offsets=[i*4,(i+1)*4]) for i,key in enumerate(keys)}).encode()
            path.write_bytes(struct.pack('<Q',len(header))+header+b'\0'*4*len(keys))
        write(['video_patch_proj.weight','audio_patch_proj.weight'])
        validate_checkpoint(path)
        paths=types.SimpleNamespace(get_full_path=lambda category,name:str(path))
        choices={'available':True,'models':{'model':[path.name]}}
        with patch.dict('sys.modules',{'folder_paths':paths}), patch('sam3d_funscript.foley_media.capabilities',return_value=choices):
            validate_models({**DEFAULTS,'model':path.name})
        path.write_bytes(path.read_bytes()[:-1])
        with self.assertRaisesRegex(ValueError,'incomplete'):validate_checkpoint(path)
        write(['unrelated.weight'])
        with self.assertRaisesRegex(ValueError,'H3 audio/video'):validate_checkpoint(path)
        path.write_bytes(b'copy started')
        with self.assertRaisesRegex(ValueError,'copy to finish'):validate_checkpoint(path)

    def generate(self, source, cache, target, job, check, progress):
        subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','sine=frequency=300:sample_rate=32000','-t','1.1','-ac','2',str(target/'audio.flac')],check=True)
        return dict(duration_ms=1100,sample_rate=32000,segments=1)

    def ready(self):
        job = self.job(); self.store.run(self.folder,self.clip,job['id'],generator=self.generate); return job

    def test_generation_selection_and_original_do_not_change_review_or_source(self):
        original = self.video.read_bytes()
        self.folders.review(self.folder,self.clip,4,audio_sync=True,intensity=3,tags=['example'])
        decisions = copy.deepcopy(self.folders.read(self.folder)['decisions'])
        job = self.ready(); value = self.store.read(self.folder,self.clip)
        self.assertIsNone(value['selected']); self.assertEqual(len(value['takes']),1)
        self.store.select(self.folder,self.clip,job['id'])
        self.assertEqual(self.folders.entry(self.folder,self.clip)[0]['foley'],job['id'])
        self.store.select(self.folder,self.clip,None)
        self.assertIsNone(self.folders.entry(self.folder,self.clip)[0]['foley'])
        self.assertEqual(self.folders.read(self.folder)['decisions'],decisions)
        self.assertEqual(self.video.read_bytes(),original)

    def test_duplicate_queue_and_save_cannot_replace_active_request(self):
        job = self.job()
        self.assertEqual(self.job(),job)
        with self.assertRaises(PlanConflict): self.job(request_id='b'*32)
        with self.assertRaises(PlanConflict): self.store.save(self.folder,self.clip,dict(settings=DEFAULTS))
        with self.assertRaises(ValueError): self.store.select(self.folder,self.clip,job['id'])

    def test_extra_categories_share_video_scripts_and_keep_default_soundtrack(self):
        job = self.ready()
        self.video.with_suffix('.funscript').write_text('{"actions":[{"at":0,"pos":0},{"at":1000,"pos":100}]}')
        original = self.video.read_bytes()
        before = copy.deepcopy(self.folders.read(self.folder)['decisions'])
        value = self.store.categorize(self.folder,self.clip,job['id'],'Sounds/Quiet')
        self.store.categorize(self.folder,self.clip,job['id'],'Sounds/Rain')
        self.store.categorize(self.folder,self.clip,job['id'],'Sounds/Quiet')
        self.assertIsNone(value['selected'])
        entry = self.folders.scan(self.folder)['entries'][0]
        self.assertEqual(entry['foley_categories'],[dict(take=job['id'],category_paths=['Sounds/Quiet','Sounds/Rain'])])
        self.assertEqual(len(self.folders.scan(self.folder)['entries']),1)
        self.assertFalse((self.video.parent/'Sounds').exists())
        self.assertEqual(list(self.video.parent.rglob('*.mp4')),[self.video])
        self.assertEqual(self.video.read_bytes(),original)
        self.assertEqual(self.folders.read(self.folder)['decisions'],before)
        # Existing default replacement remains independent of classification.
        self.store.select(self.folder,self.clip,job['id'])
        value = self.store.categorize(self.folder,self.clip,job['id'],'Sounds/Quiet',remove=True)
        self.assertEqual(value['selected'],job['id'])
        self.assertEqual(value['takes'][0]['category_paths'],['Sounds/Rain'])
        reopened = FoleyStore(self.folders.root).read(self.folder,self.clip)
        self.assertEqual(reopened['takes'],value['takes'])
        for invalid in ('../escape','/absolute','hidden/.folder','a//b','a\\b','',None):
            with self.subTest(category=invalid), self.assertRaises(ValueError):
                self.store.categorize(self.folder,self.clip,job['id'],invalid)

    def test_category_processing_scope_and_stale_audio(self):
        job = self.ready();self.store.categorize(self.folder,self.clip,job['id'],'Sounds/Quiet')
        self.assertEqual([e['id'] for e in self.folders.batch_entries(self.folder,'Sounds')],[self.clip])
        self.assertEqual(self.folders.batch_entries(self.folder,'Other'),[])
        path,_ = self.store.media(self.folder,self.clip,job['id']);path.unlink()
        self.assertEqual(self.folders.entry(self.folder,self.clip)[0]['foley_categories'],[])
        with self.assertRaises(ValueError): self.store.categorize(self.folder,self.clip,job['id'],'Sounds/Other')

    def test_classified_audio_exports_once_and_category_snapshot_uses_matching_take(self):
        first = self.ready()
        self.store.categorize(self.folder,self.clip,first['id'],'Quiet/Rain')
        second = self.job(request_id='b'*32)
        self.store.run(self.folder,self.clip,second['id'],generator=self.generate)
        self.store.categorize(self.folder,self.clip,second['id'],'Other/Room')
        destination = self.root/'classified';build_dataset(self.folders.root,destination,folders=[self.folder])
        row = json.loads((destination/'data/videos.jsonl').read_text())
        self.assertIsNone(row['foley'])
        self.assertEqual(row['category_paths'],['Other/Room','Quiet/Rain'])
        self.assertEqual(row['original_category_paths'],[])
        self.assertEqual({t['id'] for t in row['foley_variants']},{first['id'],second['id']})
        self.assertEqual(len([p for p in validate_snapshot(destination)['files'] if p.startswith('audio/')]),1,'Identical audio is content-addressed once')
        chosen = self.root/'quiet';build_dataset(self.folders.root,chosen,folders=[self.folder],category='Quiet')
        scoped = json.loads((chosen/'data/videos.jsonl').read_text())
        self.assertEqual(scoped['category_paths'],['Quiet/Rain'])
        self.assertEqual(scoped['foley']['id'],first['id'])
        self.assertEqual([t['id'] for t in scoped['foley_variants']],[first['id']])
        self.assertNotIn('Other/Room',(chosen/'data/videos.jsonl').read_text())
        self.assertIsNone(self.store.read(self.folder,self.clip)['selected'])
        self.store.categorize(self.folder,self.clip,first['id'],'Quiet/Rain',remove=True)
        removed = self.root/'removed';build_dataset(self.folders.root,removed,folders=[self.folder])
        latest = json.loads((removed/'data/videos.jsonl').read_text())
        from sam3d_funscript.public_dataset import merge_video_metadata
        self.assertEqual(merge_video_metadata(row,latest)['category_paths'],['Other/Room'])

    def test_delete_take_restores_original_and_exports_category_removals(self):
        first=self.ready();self.store.select(self.folder,self.clip,first['id'])
        self.store.categorize(self.folder,self.clip,first['id'],'Sound/Rain')
        before=self.root/'before-delete';build_dataset(self.folders.root,before,folders=[self.folder])
        old=json.loads((before/'data/videos.jsonl').read_text())
        second=self.job(request_id='b'*32);self.store.run(self.folder,self.clip,second['id'],generator=self.generate)
        directory=self.store.directory(self.folder,self.clip)
        (directory/first['id']/'playback.mp4').write_bytes(b'preview')
        cache=directory/'cache';cache.mkdir(exist_ok=True);(cache/'timing.json').write_text('{}')
        script=self.video.with_suffix('.funscript');script.write_text('{"actions":[]}')
        original=self.video.read_bytes();decisions=copy.deepcopy(self.folders.read(self.folder)['decisions'])
        result=self.store.delete_take(self.folder,self.clip,first['id'])
        self.assertIsNone(result['selected']);self.assertEqual([t['id'] for t in result['takes']],[second['id']])
        self.assertFalse((directory/first['id']).exists());self.assertTrue((directory/second['id']/'audio.flac').is_file())
        self.assertTrue((cache/'timing.json').is_file());self.assertEqual(self.video.read_bytes(),original)
        self.assertEqual(script.read_text(),'{"actions":[]}');self.assertEqual(self.folders.read(self.folder)['decisions'],decisions)
        latest=self.root/'after-delete';build_dataset(self.folders.root,latest,folders=[self.folder])
        new=json.loads((latest/'data/videos.jsonl').read_text())
        from sam3d_funscript.public_dataset import merge_video_metadata
        merged=merge_video_metadata(old,new)
        self.assertIsNone(merged['foley']);self.assertNotIn('Sound/Rain',merged['category_paths'])
        self.assertEqual(merged['foley_variants'][0]['category_paths'],[])
        self.assertFalse(any(name.startswith('audio/') for name in validate_snapshot(latest)['files']))
        self.store.delete_take(self.folder,self.clip,first['id'])
        self.assertEqual(len(self.folders.read(self.folder)['foley']['clips'][self.clip]['deleted_takes']),1,'Retries are idempotent')

    def test_delete_take_rejects_active_jobs_unknown_ids_and_symlinks(self):
        first=self.ready();self.store.select(self.folder,self.clip,first['id'])
        second=self.job(request_id='b'*32)
        with self.assertRaises(PlanConflict):self.store.delete_take(self.folder,self.clip,first['id'])
        self.store.run(self.folder,self.clip,second['id'],generator=self.generate)
        target=self.store.directory(self.folder,self.clip)/second['id']
        kept=self.root/'external-audio';target.rename(kept);target.symlink_to(kept,target_is_directory=True)
        with self.assertRaisesRegex(ValueError,'symlink'):self.store.delete_take(self.folder,self.clip,second['id'])
        self.assertTrue((kept/'audio.flac').is_file());self.assertEqual(len(self.store.read(self.folder,self.clip)['takes']),2)
        target.unlink();kept.rename(target)
        for invalid in (None,'../escape','c'*32):
            with self.subTest(take=invalid),self.assertRaises(ValueError):self.store.delete_take(self.folder,self.clip,invalid)
        result=self.store.delete_take(self.folder,self.clip,second['id'])
        self.assertEqual(result['selected'],first['id']);self.assertEqual(result['job'],{})
        self.assertTrue((self.store.directory(self.folder,self.clip)/first['id']/'audio.flac').is_file())

    def test_stop_keeps_previous_take_and_retry_reuses_request_directory(self):
        first = self.ready(); self.store.select(self.folder,self.clip,first['id'])
        job = self.job(request_id='b'*32); self.store.stop(self.folder,self.clip)
        with self.assertRaises(InterruptedError): self.store.run(self.folder,self.clip,job['id'],generator=self.generate)
        stopped = self.store.read(self.folder,self.clip)
        self.assertEqual(stopped['job']['state'],'stopped'); self.assertEqual(stopped['selected'],first['id'])
        retry = self.store.retry(self.folder,self.clip)
        self.assertEqual(retry['id'],job['id']); self.assertNotEqual(retry['prompt_id'],job['prompt_id'])
        self.store.run(self.folder,self.clip,retry['id'],generator=self.generate)
        self.assertEqual(len(self.store.read(self.folder,self.clip)['takes']),2)

    def test_durable_request_recovers_when_primary_folder_record_disappears(self):
        job = self.job(); self.folders.path(self.folder).unlink()
        reopened = FoleyStore(self.folders.root)
        self.assertEqual(reopened.read(self.folder,self.clip)['job'],job)
        reopened.update(self.folder,self.clip,job['id'],created=0)
        self.assertEqual(reopened.reconcile(self.folder,self.clip,{job['prompt_id']})['job']['state'],'queued')
        self.assertEqual(reopened.reconcile(self.folder,self.clip,set())['job']['state'],'interrupted')

    def test_prompt_generation_and_retry_preserve_manual_review(self):
        job = self.job('prompt')
        self.store.run(self.folder,self.clip,job['id'],prompt_writer=lambda *args:'Subtle rustling with quiet room ambience.')
        value = self.store.read(self.folder,self.clip)
        self.assertTrue(value['prompt_current']); self.assertIn('rustling',value['prompt'])
        self.assertFalse(value['takes']); self.assertIsNone(value['selected'])

    def test_vision_request_covers_clip_and_keeps_private_direction_in_request(self):
        from sam3d_funscript.foley_media import describe
        requests=[]
        def respond(options, payload, *args, **kwargs):
            requests.append(payload)
            return {'choices':[{'message':{'content':json.dumps({'prompt':'A quiet room.'})}}]}
        job=self.job('prompt')
        values = []
        for mode,reference in [('foley','random'),('inner_voice','random'),('voice','selected'),('voice','none')]:
            with patch('sam3d_funscript.foley_media.completion',side_effect=respond):
                values.append(describe(self.video,self.root/'proxy',{**job,'mode':mode,'speech':'Bonjour, ça va ?', 'settings':{**job['settings'],'voice_reference':reference}},lambda:None,lambda _:None))
        self.assertEqual(values[0],'A quiet room.'); self.assertEqual(values[3],'A quiet room.')
        self.assertEqual(values[1:3],[VOICE_REFERENCE_LINE+'\n\nA quiet room.']*2)
        self.assertNotIn('<Audio 1>', requests[3]['messages'][0]['content'])
        content=requests[0]['messages'][1]['content']
        self.assertIn('Soft room sounds',content[0]['text'])
        images=[part for part in content if part['type']=='image_url']
        self.assertGreaterEqual(len(images),1);self.assertLessEqual(len(images),4)
        self.assertTrue(images[0]['image_url']['url'].startswith('data:image/jpeg;base64,'))
        self.assertEqual(requests[0]['response_format']['json_schema']['schema']['required'],['prompt'])
        self.assertNotIn('Bonjour',content[0]['text'],'Foley ignores retained dialogue')
        for payload,mode in zip(requests[1:],('inner_voice','voice')):
            self.assertIn('Bonjour, ça va ?',payload['messages'][1]['content'][0]['text'])
            system=payload['messages'][0]['content']
            self.assertIn('<d>[Language]',system);self.assertIn('do not translate',system)
            self.assertNotIn('Default to no music, dialogue',system)
            self.assertIn('off-screen voiceover' if mode=='inner_voice' else 'spoken aloud',system)
            self.assertIn('mixed soundtrack combining speech',system)
            self.assertIn('scene-matched action sounds',system);self.assertIn('during and between lines',system)
            self.assertIn('explicit requests for dry voice only',system)
            self.assertIn('Inside integrated_multimodal_description', system)
            self.assertIn('Do not copy these writing instructions', system)
            self.assertNotIn('Start the returned prompt', system)
            self.assertIn(VOICE_REFERENCE_LINE, system)
            self.assertIn('not from visual appearance', system)
            self.assertIn('You have not heard that sample', system)
        self.assertIn('user-selected library voice', requests[2]['messages'][1]['content'][0]['text'])
        self.assertIn('randomly selected library voice', requests[1]['messages'][1]['content'][0]['text'])

    def test_prompt_research_summary_is_saved_with_generated_prompt(self):
        report={'status':'examples','queries':[],'sources':[{'source_url':'https://civitai.com/images/1','audio_verified':False}]}
        def writer(source,cache,job,check,progress):
            job['prompt_research']=copy.deepcopy(report)
            return 'integrated_multimodal_description: A quiet room.\noverall_soundscape: A clock ticks.\nnon_diegetic_music: N/A'
        job=self.job('prompt')
        self.store.run(self.folder,self.clip,job['id'],prompt_writer=writer)
        self.assertEqual(self.store.read(self.folder,self.clip)['prompt_research'],report)

    def test_audio_conditioning_retains_legacy_foley_and_distinguishes_voice_modes(self):
        from sam3d_funscript.foley_media import conditioning_prompt
        prompt='(S1) says: <d>[French]Bonjour.</d>'
        legacy=prompt+'\nThis segment covers 0.00–1.10 seconds of the source. Match its visible motion; keep the video fixed.'
        self.assertEqual(conditioning_prompt({'prompt':prompt},0,1.1),legacy)
        for mode,description in [('inner_voice','internal monologue'),('voice','spoken aloud')]:
            value=conditioning_prompt({'prompt':prompt,'mode':mode},0,1.1)
            self.assertIn(description,value);self.assertIn(prompt,value)
            self.assertIn('0.00–1.10 seconds',value);self.assertIn('keep the video fixed',value)
            self.assertIn('Mix the voice with the described action sounds',value)
            self.assertIn('through dialogue pauses',value);self.assertIn('dry voice only',value)

    def test_changed_audio_and_path_traversal_cannot_be_selected(self):
        job = self.ready(); path,_ = self.store.media(self.folder,self.clip,job['id']); path.write_bytes(b'changed')
        with self.assertRaises(ValueError): self.store.select(self.folder,self.clip,job['id'])
        with self.assertRaises(ValueError): self.store.media(self.folder,self.clip,'../video')
        with self.assertRaises(ValueError): settings({**DEFAULTS,'base_url':'http://user:secret@localhost/v1'})

    def test_cached_proxy_and_playback_preserve_original_video_packets(self):
        cache = self.root/'cache'; messages=[]
        path,info = proxy(self.video,cache,.3,lambda:None,messages.append)
        before=path.stat().st_mtime_ns
        self.assertEqual(proxy(self.video,cache,.3,lambda:None,messages.append)[0],path)
        self.assertEqual(path.stat().st_mtime_ns,before); self.assertEqual(len(messages),1)
        self.assertAlmostEqual(info['duration'],1.1,places=2)
        job = self.ready(); playback = self.store.playback(self.folder,self.clip,job['id'])
        def video_hash(file): return subprocess.check_output(['ffmpeg','-v','error','-i',str(file),'-map','0:v:0','-c','copy','-f','hash','-hash','sha256','-'])
        self.assertEqual(video_hash(playback),video_hash(self.video))
        self.assertTrue(probe(playback,lambda:None)['has_audio'])
        self.assertFalse(probe(self.video,lambda:None)['has_audio'])

    def test_segment_blending_covers_original_clock_without_gaps(self):
        duration=23.17; rate=1000
        for length in (0,1,8,12.5,30):
            with self.subTest(length=length):
                output=np.zeros((2,round(duration*rate)),np.float32); weights=np.zeros(output.shape[-1],np.float32)
                windows=list(segment_windows(duration,length)); self.assertEqual(windows[-1][1],duration)
                for start,end in windows: blend_segment(output,weights,np.ones((2,round((end-start)*rate)),np.float32),start,rate,duration)
                self.assertTrue(np.all(weights>0)); self.assertTrue(np.allclose(output/weights,1))

    def test_segment_length_controls_whole_clip_and_custom_windows(self):
        self.assertEqual(settings({})['segment_seconds'],0)
        self.assertEqual(list(segment_windows(10.125)),[(0,10.125)])
        self.assertEqual(list(segment_windows(10.125,8)),[(0,8),(7.5,10.125)])
        self.assertEqual(list(segment_windows(26,12.5)),[(0,12.5),(12,24.5),(24,26)])
        for invalid in (None,True,'8',-1,.5,float('inf'),float('nan'),3601):
            with self.subTest(value=invalid), self.assertRaises(ValueError): settings({'segment_seconds':invalid})
            with self.subTest(value=invalid), self.assertRaises(ValueError): list(segment_windows(10,invalid))

    def test_segment_choice_is_saved_with_request_take_and_retry(self):
        options={**DEFAULTS,'segment_seconds':12.5,'megapixels':1.5,'preview_megapixels':.3}
        self.store.save(self.folder,self.clip,dict(prompt='Room ambience.',settings=options))
        job=self.job();self.store.stop(self.folder,self.clip)
        with self.assertRaises(InterruptedError):self.store.run(self.folder,self.clip,job['id'],generator=self.generate)
        # A later workspace preference must not change this request's cache layout.
        self.store.save(self.folder,self.clip,dict(prompt='Room ambience.',settings=DEFAULTS))
        retry=self.store.retry(self.folder,self.clip)
        self.assertEqual(retry['settings']['segment_seconds'],12.5)
        self.assertEqual(retry['settings']['megapixels'],1.5)
        self.assertEqual(retry['settings']['preview_megapixels'],.3)
        self.store.run(self.folder,self.clip,retry['id'],generator=self.generate)
        self.assertEqual(self.store.read(self.folder,self.clip)['takes'][0]['settings']['segment_seconds'],12.5)
        self.assertEqual(self.store.read(self.folder,self.clip)['takes'][0]['settings']['megapixels'],1.5)

    def test_legacy_request_retains_eight_second_cache_timing(self):
        job=self.job();state=self.folders.read(self.folder)
        del state['foley']['clips'][self.clip]['job']['settings']['segment_seconds'];self.folders.write(state)
        state=self.folders.read(self.folder);record=state['foley']['clips'][self.clip]
        for key in ('mode','speech','prompt_context'):record.pop(key,None)
        for key in ('mode','speech'):record['job'].pop(key,None)
        self.folders.write(state)
        self.assertEqual(self.store.read(self.folder,self.clip)['mode'],'foley')
        self.store.run(self.folder,self.clip,job['id'],generator=self.generate)
        self.assertEqual(self.store.read(self.folder,self.clip)['takes'][0]['settings']['segment_seconds'],8)
        self.assertEqual(self.store.read(self.folder,self.clip)['takes'][0]['mode'],'foley')

    def test_generator_uses_requested_span_and_legacy_retry_boundaries(self):
        class BeforeSampling(Exception): pass
        base=types.SimpleNamespace(model=types.SimpleNamespace(model_config=types.SimpleNamespace(unet_config={'image_model':'minimax_h3'})))
        nodes=MagicMock();shift=MagicMock();nodes.UNETLoader.return_value.load_unet.return_value=(base,)
        modules={'nodes':nodes,'comfy.nested_tensor':types.SimpleNamespace(NestedTensor=object),
                 'comfy_extras.nodes_minimax_h3':types.SimpleNamespace(MiniMaxH3SigmaShift=shift,_empty_av_latent=object),
                 'comfy_extras.nodes_audio':types.SimpleNamespace(vae_decode_audio=object)}
        legacy={k:v for k,v in DEFAULTS.items() if k!='segment_seconds'}
        for options,wanted in [(DEFAULTS,0),({**DEFAULTS,'segment_seconds':12.5},12.5),(legacy,8)]:
            with self.subTest(span=wanted),patch.dict('sys.modules',modules), \
                 patch('sam3d_funscript.foley_media.validate_models'), \
                 patch('sam3d_funscript.foley_media.proxy',return_value=(self.video,{'duration':23.17})), \
                 patch('sam3d_funscript.foley_media.segment_windows',side_effect=BeforeSampling) as windows:
                with self.assertRaises(BeforeSampling):generate(self.video,self.root/'cache',self.root/'out',{'settings':options},lambda:None,lambda _:None)
                windows.assert_called_once_with(23.17,wanted)

    def test_latest_original_choice_across_duplicate_videos_omits_obsolete_audio(self):
        job=self.ready();self.store.select(self.folder,self.clip,job['id'])
        duplicate=self.video.with_name('Copy_civitai_123_original.mp4');duplicate.write_bytes(self.video.read_bytes())
        listing=self.folders.scan(self.folder,refresh=True)
        other=next(entry['id'] for entry in listing['entries'] if entry['id']!=self.clip)
        first=self.root/'selected-copy';build_dataset(self.folders.root,first,folders=[self.folder])
        self.assertIsNotNone(json.loads((first/'data/videos.jsonl').read_text())['foley'])
        self.store.select(self.folder,other,None)
        second=self.root/'original-copy';build_dataset(self.folders.root,second,folders=[self.folder])
        self.assertIsNone(json.loads((second/'data/videos.jsonl').read_text())['foley'])
        self.assertFalse(any(name.startswith('audio/') for name in validate_snapshot(second)['files']))

    def test_selected_audio_exports_without_scripts_and_survives_missing_video_refresh(self):
        self.folders.review(self.folder,self.clip,0,audio_sync=True)
        job=self.ready(); self.store.select(self.folder,self.clip,job['id'])
        destination=self.root/'snapshot'; build_dataset(self.folders.root,destination,folders=[self.folder])
        manifest=validate_snapshot(destination)
        row=json.loads((destination/'data/videos.jsonl').read_text()); self.assertFalse(row['has_script'])
        self.assertTrue(row['audio_sync']); self.assertEqual(row['foley']['duration_ms'],1100)
        self.assertIn(row['foley']['path'],manifest['files']); self.assertNotIn('base_url',json.dumps(row['foley']))
        self.assertNotIn(str(self.root),json.dumps(row))
        self.store.select(self.folder,self.clip,None)
        current=self.root/'original'; build_dataset(self.folders.root,current,folders=[self.folder])
        self.assertIsNone(json.loads((current/'data/videos.jsonl').read_text())['foley'])
        self.assertFalse(any(name.startswith('audio/') for name in validate_snapshot(current)['files']))
        # A metadata-only current upload of another ID retains this published ID.
        other=self.video.with_name('Neutral_civitai_456_original.mp4'); other.write_bytes(self.video.read_bytes()); self.video.unlink()
        newer=self.root/'newer'; build_dataset(self.folders.root,newer,folders=[self.folder])
        combined,_,_=preserve_published_videos(newer,manifest,lambda name:(destination/name).read_bytes(),self.root/'combined')
        self.assertIn(row['foley']['path'],validate_snapshot(combined)['files'])

    def test_encrypted_snapshot_contains_only_selected_foley_audio_and_its_settings(self):
        from sam3d_funscript.encrypted_dataset import encrypt_snapshot, decrypt_snapshot, validate_encrypted_snapshot
        options={**DEFAULTS,'lora':'H3/example.safetensors','lora_strength':.65}
        self.store.save(self.folder,self.clip,dict(prompt='Soft room ambience.',settings=options))
        job=self.ready();self.store.select(self.folder,self.clip,job['id'])
        selected_audio=self.store.media(self.folder,self.clip,job['id'])[0].read_bytes()
        unused=self.job(request_id='b'*32)
        self.store.run(self.folder,self.clip,unused['id'],generator=self.generate)
        snapshot=self.root/'plain';build_dataset(self.folders.root,snapshot,folders=[self.folder])
        row=json.loads((snapshot/'data/videos.jsonl').read_text());audio=row['foley']['path']
        encrypted=self.root/'encrypted';key='synthetic-foley-encryption-test-key'
        result=encrypt_snapshot(snapshot,encrypted,key)
        manifest=validate_encrypted_snapshot(encrypted)
        self.assertFalse(any(name.startswith('audio/') for name in manifest['files']))
        self.assertNotIn(selected_audio,(encrypted/result['bundle']).read_bytes())
        restored=self.root/'restored';decrypt_snapshot(encrypted/result['bundle'],restored,key)
        self.assertEqual((restored/audio).read_bytes(),selected_audio)
        self.assertEqual([name for name in validate_snapshot(restored)['files'] if name.startswith('audio/')],[audio])
        restored_row=json.loads((restored/'data/videos.jsonl').read_text())
        self.assertEqual(restored_row['foley']['settings']['lora'],options['lora'])
        self.assertEqual(restored_row['foley']['settings']['lora_strength'],.65)
        self.assertFalse(restored_row['has_script'])
        self.assertNotIn('base_url',restored_row['foley']['settings'])


if __name__ == '__main__': unittest.main()
