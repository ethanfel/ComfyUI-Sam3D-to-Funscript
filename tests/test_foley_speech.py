from pathlib import Path
import io
import json
import tempfile
import types
import unittest
from unittest.mock import patch, MagicMock

import numpy as np

import test_foley as fixtures
from sam3d_funscript.foley import DEFAULTS, prompt_context, source_stamp, settings
from sam3d_funscript.foley_speech import dialogue, timed_context, transcribe, validate_plan, recover_short_speech
from sam3d_funscript.foley_media import conditioning_prompt


def timing(source):
    words=[dict(text=' Hello.',start_ms=100,end_ms=400,probability=.95),dict(text=' Goodbye.',start_ms=700,end_ms=1000,probability=.9)]
    return dict(id='d'*64,source=source,model='small',language='en',duration_ms=1100,words=words,
                lines=[dict(id=f'line_{i}',text=w['text'].strip(),start_ms=w['start_ms'],end_ms=w['end_ms'],words=[w]) for i,w in enumerate(words)])


def plan(t):
    return dialogue(dict(enabled=True,timing_id=t['id'],lines=[{**{k:row[k] for k in ('id','start_ms','end_ms')},'text':''} for row in t['lines']]))


class SpeechStoreTests(unittest.TestCase):
    setUp=fixtures.FoleyTests.setUp
    job=fixtures.FoleyTests.job

    def extract(self):
        job=self.job('transcribe')
        self.store.run(self.folder,self.clip,job['id'],transcriber=lambda *args:timing(job['source']))
        return self.store.read(self.folder,self.clip)

    def test_prompt_request_includes_word_times_and_editable_line_windows(self):
        from sam3d_funscript.foley_media import describe
        value=self.extract();p=plan(value['speech_timing']);p.update(wording='replace',rewrite='A friendly invitation.')
        p['lines'][0].update(start_ms=120,text='Come in!')
        self.store.save(self.folder,self.clip,dict(mode='voice',speech='Unused untimed words',dialogue=p))
        job=self.job('prompt','b'*32);requests=[]
        def respond(options, payload, *args, **kwargs):
            requests.append(payload)
            return {'choices':[{'message':{'content':json.dumps({'prompt':'At 0.12–0.40s (S1) says: <d>[English]Come in!</d>'})}}]}
        with patch('sam3d_funscript.foley_media.completion',side_effect=respond):
            describe(self.video,self.root/'proxy',job,lambda:None,lambda _:None)
        text=requests[0]['messages'][1]['content'][0]['text']
        cues=json.loads(text.split('\n')[-1])
        self.assertEqual(cues[0]['start_seconds'],.12);self.assertEqual(cues[0]['end_seconds'],.4)
        self.assertEqual(cues[0]['exact_words'],'Come in!')
        self.assertEqual(cues[0]['original_word_timings'][0]['start_ms'],100)
        self.assertEqual(cues[1]['rewrite_direction'],'A friendly invitation.')
        self.assertIn('preserve pauses',text);self.assertIn('time window outside <d>',text)
        self.assertNotIn('Unused untimed words',text)

    def test_extraction_is_separate_from_prompts_and_replacement_edits(self):
        before=self.store.read(self.folder,self.clip); value=self.extract()
        self.assertEqual(value['prompt'],before['prompt']);self.assertFalse(value['dialogue']['enabled'])
        self.assertTrue(value['speech_timing_current']);self.assertFalse(value['takes'])
        p=plan(value['speech_timing']);p.update(wording='replace',rewrite='Say the opposite meaning.')
        p['lines'][0]['text']='Come here.'
        self.store.save(self.folder,self.clip,dict(mode='voice',dialogue=p,prompt=value['prompt'],prompt_context=value['prompt_context']))
        with self.assertRaisesRegex(ValueError,'mode and words'):self.job('generate','b'*32)
        queued=self.job('prompt','b'*32);seen=[]
        self.assertEqual(queued['dialogue'],p)
        self.store.run(self.folder,self.clip,queued['id'],prompt_writer=lambda *args:seen.append(args[2]) or 'At 0.1s <d>[English]Come here.</d>')
        current=self.store.read(self.folder,self.clip)
        self.assertTrue(current['prompt_current']);self.assertEqual(current['speech_timing'],value['speech_timing'])
        self.assertEqual(current['dialogue'],p)
        self.assertEqual(seen[0]['speech_timing'],value['speech_timing'])
        p['match_delivery']=False
        self.store.save(self.folder,self.clip,dict(mode='voice',dialogue=p,prompt=current['prompt'],prompt_context=current['prompt_context']))
        self.assertFalse(self.store.read(self.folder,self.clip)['prompt_current'])
        with self.assertRaisesRegex(ValueError,'mode and words'):self.job('generate','c'*32)

    def test_retry_uses_queued_timing_snapshot_and_no_speech_is_usable_as_empty_result(self):
        self.extract();value=self.store.read(self.folder,self.clip);p=plan(value['speech_timing'])
        self.store.save(self.folder,self.clip,dict(mode='inner_voice',dialogue=p,prompt='Timed speech'))
        job=self.job('prompt','b'*32)
        with self.assertRaisesRegex(RuntimeError,'temporary'):
            self.store.run(self.folder,self.clip,job['id'],prompt_writer=lambda *args:(_ for _ in ()).throw(RuntimeError('temporary')))
        retry=self.store.retry(self.folder,self.clip)
        self.assertEqual(retry['speech_timing'],job['speech_timing']);self.assertEqual(retry['dialogue'],p)
        self.store.run(self.folder,self.clip,job['id'],prompt_writer=lambda *args:'Recovered prompt')
        self.assertEqual(self.store.read(self.folder,self.clip)['dialogue'],p)
        # A new extraction must never reset edited replacement lines.
        job=self.job('transcribe','c'*32)
        empty={**timing(job['source']),'words':[],'lines':[],'id':'e'*64}
        self.store.run(self.folder,self.clip,job['id'],transcriber=lambda *args:empty)
        self.assertEqual(self.store.read(self.folder,self.clip)['dialogue'],p)
        with self.assertRaisesRegex(ValueError,'Use these timings'):self.job('prompt','f'*32)

    def test_bad_times_and_changed_sources_cannot_generate(self):
        value=self.extract();p=plan(value['speech_timing'])
        validate_plan(p,value['speech_timing'],source_stamp(self.video))
        p['lines'][0]['end_ms']=701
        with self.assertRaisesRegex(ValueError,'non-overlapping'):dialogue(p)
        for update in [dict(start_ms=-1),dict(end_ms=None),dict(start_ms=True),dict(end_ms=3600001)]:
            broken=plan(value['speech_timing']);broken['lines'][0].update(update)
            with self.assertRaises(ValueError):dialogue(broken)
        p=plan(value['speech_timing'])
        p.update(wording='replace')
        with self.assertRaisesRegex(ValueError,'replacement words'):validate_plan(p,value['speech_timing'],source_stamp(self.video))
        with self.assertRaisesRegex(ValueError,'Extract original'):validate_plan(p,value['speech_timing'],{'size':1})
        with self.assertRaises(ValueError):settings({**DEFAULTS,'speech_model':'../../unknown'})
        with self.assertRaises(ValueError):settings({**DEFAULTS,'speech_language':'english'})


class SpeechPromptTests(unittest.TestCase):
    def test_rewrite_matches_pronunciation_without_overriding_exact_text_or_reciting_source(self):
        t=timing({});p=plan(t);p.update(wording='replace',rewrite='A friendly invitation.');p['lines'][0]['text']='Come in!'
        job=dict(mode='voice',speech='Ignored untimed text',speech_timing=t,dialogue=p,prompt='Generated new lines')
        text=timed_context(job,writer=True)
        self.assertIn('syllable count',text);self.assertIn('vowel shapes',text);self.assertIn('consonant closures',text)
        self.assertIn('exact_words verbatim',text);self.assertIn('not additional dialogue',text)
        self.assertIn('"exact_words": "Come in!"',text);self.assertIn('A friendly invitation.',text)
        self.assertIn('original_word_timings',text)
        self.assertIn('windows constrain spoken words only',text)
        self.assertIn('action sounds, non-verbal sounds and ambience under and between lines',text)
        context=prompt_context('voice',job['speech'],p);self.assertEqual(context['speech'],'')
        self.assertEqual(prompt_context('foley','words',p),dict(mode='foley',speech=''))
        p['match_delivery']=False;self.assertNotIn('syllable count',timed_context(job,writer=True))

    def test_segment_guidance_rebases_cues_and_suppresses_outside_dialogue(self):
        t=timing({});job=dict(mode='voice',speech_timing=t,dialogue=plan(t),prompt='Full clip prompt')
        prompt=conditioning_prompt(job,.6,1.1)
        self.assertIn('"start_seconds": 0.1',prompt);self.assertIn('"end_seconds": 0.4',prompt)
        self.assertIn('Goodbye.',prompt);self.assertNotIn('Hello.',prompt)
        self.assertNotIn('original_word_timings',prompt);self.assertIn('Ignore all other dialogue',prompt)
        self.assertIn('no dialogue in this segment',conditioning_prompt(job,.4,.7))
        self.assertIn('Continue the described action sounds',conditioning_prompt(job,.4,.7))
        self.assertIn('continues_across_segment',conditioning_prompt(job,.2,.3))
        job['mode']='foley';self.assertNotIn('Timed dialogue',conditioning_prompt(job,0,1.1))

    def test_transcription_caches_words_and_pauses_and_does_not_load_for_silent_video(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'source.mp4';source.write_bytes(b'fixture')
            word=lambda text,start,end:types.SimpleNamespace(word=text,start=start,end=end,probability=.9)
            segment=types.SimpleNamespace(end=2.,words=[word(' Hello',.1,.4),word(' there.',.4,.8),word(' Welcome!',1.5,1.9)])
            model=MagicMock();model.transcribe.return_value=(iter([segment]),types.SimpleNamespace(language='en'))
            factory=MagicMock(return_value=model);backend=types.SimpleNamespace(WhisperModel=factory)
            job={'settings':{**DEFAULTS,'speech_device':'cpu'}};progress=[]
            with patch.dict('sys.modules',{'faster_whisper':backend}),patch('sam3d_funscript.foley_media.probe',return_value={'has_audio':True,'duration':2.}),patch('sam3d_funscript.foley_media.command',return_value=np.ones(32000,dtype='<f4').tobytes()):
                result=transcribe(source,root/'cache',job,lambda:None,progress.append)
                self.assertEqual(len(result['words']),3);self.assertEqual(len(result['lines']),2)
                self.assertEqual(result['lines'][1]['start_ms'],1500)
                self.assertEqual(model.transcribe.call_args.kwargs['word_timestamps'],True)
                self.assertEqual(factory.call_args.kwargs['device'],'cpu')
                self.assertEqual(transcribe(source,root/'cache',job,lambda:None,progress.append),result)
                factory.assert_called_once()
            with patch('sam3d_funscript.foley_media.probe',return_value={'has_audio':False,'duration':2.}),patch.dict('sys.modules',{'faster_whisper':backend}):
                empty=transcribe(source,root/'silent-cache',job,lambda:None,progress.append)
                self.assertEqual(empty['words'],[]);factory.assert_called_once()

    def test_short_speech_recovery_preserves_words_clock_and_real_repetitions(self):
        word=lambda text,start,end,p=.95:types.SimpleNamespace(word=text,start=start,end=end,probability=p)
        segment=lambda words,**kw:types.SimpleNamespace(words=words,avg_logprob=kw.get('logprob',-.3),no_speech_prob=kw.get('silence',.01))
        model=MagicMock()
        model.transcribe.side_effect=[
            (iter([segment([word(' Wrong.',.1,.5,.99),word(' Yes!',3.3,3.55),word(' noise',1.,1.3,.2),word(' edge',3.9,4.)])]),None),
            (iter([segment([word(' Yes!',.32,.56,.9),word(' Yes!',.8,1.),word(' partial',0,.1)])]),None),
            (iter([segment([word(' invented',1.,1.5)],silence=.99),segment([word(' uncertain',2.,2.4)],logprob=-2)]),None)]
        original=[dict(text=' Hello.',start_ms=100,end_ms=500,probability=.8)]
        result=recover_short_speech(model,np.ones(9*16000,dtype=np.float32),original,'en',9000,lambda:None,lambda _:None)
        self.assertEqual(result[0],original[0],'Initial transcript takes priority over recovery guesses')
        self.assertEqual([(w['text'],w['start_ms'],w['end_ms']) for w in result[1:]], [(' Yes!',3300,3550),(' Yes!',3800,4000)])
        self.assertEqual(len(original),1,'Do not mutate the initial transcript')
        self.assertTrue(all(w['recovered'] for w in result[1:]))
        self.assertTrue(all(not call.kwargs['vad_filter'] for call in model.transcribe.call_args_list))
        model.reset_mock()
        self.assertEqual(recover_short_speech(model,np.zeros(32000),[],'en',2000,lambda:None,lambda _:None),[])
        model.transcribe.assert_not_called()
        with self.assertRaisesRegex(RuntimeError,'cancelled'):
            recover_short_speech(model,np.ones(32000),[],'en',2000,lambda:(_ for _ in ()).throw(RuntimeError('cancelled')),lambda _:None)

    def test_detection_mode_and_extractor_version_do_not_reuse_old_cache(self):
        import hashlib
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'source.mp4';source.write_bytes(b'fixture');cache=root/'cache';cache.mkdir()
            options={**DEFAULTS,'speech_detection':'standard','speech_device':'cpu'}
            old_id=hashlib.sha256(json.dumps([source_stamp(source),options['speech_model'],'',1],sort_keys=True).encode()).hexdigest()
            (cache/('speech-'+old_id+'.json')).write_text(json.dumps({'id':old_id}))
            model=MagicMock();model.transcribe.side_effect=lambda *a,**kw:(iter([]),types.SimpleNamespace(language='en'))
            backend=types.SimpleNamespace(WhisperModel=MagicMock(return_value=model))
            with patch.dict('sys.modules',{'faster_whisper':backend}),patch('sam3d_funscript.foley_media.probe',return_value={'has_audio':True,'duration':2.}),patch('sam3d_funscript.foley_media.command',return_value=np.ones(32000,dtype='<f4').tobytes()),patch('sam3d_funscript.foley_speech.recover_short_speech',return_value=[]) as recovery:
                standard=transcribe(source,cache,{'settings':options},lambda:None,lambda _:None)
                self.assertNotEqual(standard['id'],old_id);recovery.assert_not_called()
                detailed=transcribe(source,cache,{'settings':{**options,'speech_detection':'detailed'}},lambda:None,lambda _:None)
                self.assertNotEqual(detailed['id'],standard['id']);recovery.assert_called_once()
                self.assertEqual(transcribe(source,cache,{'settings':{**options,'speech_detection':'detailed'}},lambda:None,lambda _:None),detailed)
                recovery.assert_called_once()
            with self.assertRaisesRegex(ValueError,'detection'):settings({**DEFAULTS,'speech_detection':'unknown'})

    def test_batched_recovery_restores_window_clocks_and_deduplicates_overlap(self):
        word=lambda text,start,end,p=.95:types.SimpleNamespace(word=text,start=start,end=end,probability=p)
        segment=lambda seek,words,noise=.01:types.SimpleNamespace(seek=seek,words=words,avg_logprob=-.3,no_speech_prob=noise)
        model=MagicMock();model.frames_per_second=50
        segments=[segment(0,[word(' Wrong.',.1,.5),word(' Yes!',3.3,3.55)]),
                  segment(200,[word(' Yes!',4.32,4.56,.9),word(' Yes!',4.8,5.),word(' edge',4.,4.1)]),
                  segment(400,[word(' invented',9.,9.5)],noise=.99)]
        original=[dict(text=' Hello.',start_ms=100,end_ms=500,probability=.8)]
        with patch('sam3d_funscript.foley_speech.batched_segments',return_value=(iter(segments),None)) as batched:
            result=recover_short_speech(model,np.ones(9*16000),original,'en',9000,lambda:None,lambda _:None,batch_size=8)
        self.assertEqual(result[0],original[0])
        self.assertEqual([(w['text'],w['start_ms'],w['end_ms']) for w in result[1:]], [(' Yes!',3300,3550),(' Yes!',3800,4000)])
        self.assertEqual(batched.call_args.kwargs['clip_timestamps'],[{'start':0.,'end':4.},{'start':4.,'end':8.},{'start':8.,'end':11.}])
        self.assertEqual(batched.call_args.kwargs['batch_size'],3)
        model.transcribe.assert_not_called()


if __name__=='__main__': unittest.main()
