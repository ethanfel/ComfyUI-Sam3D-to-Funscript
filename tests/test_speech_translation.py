"""Translated sorting keeps original transcripts, timings and Foley intact."""
import copy
import json
import shutil
import unittest
from unittest.mock import patch

import test_foley as fixtures
from test_foley_speech import timing
from sam3d_funscript.category_manager import CategoryManager, evaluate_rule, validate_rule
from sam3d_funscript.foley import DEFAULTS, FoleyStore, source_stamp
from sam3d_funscript.speech_batch import SpeechBatch
from sam3d_funscript.speech_store import SpeechStore
from sam3d_funscript.speech_translation import translation_key, translation_settings, needs_translation, translate_batch


def french(stamp):
    result=timing(stamp);result['language']='fr'
    for word,line,text in zip(result['words'],result['lines'],['Bonjour.','Au revoir.']):
        word['text']=text;line['text']=text
    return result


def translated(timings, language, options, check, progress):
    def complete(options,payload,check,progress):
        source=json.loads(payload['messages'][1]['content'])['lines']
        lines=[dict(id=line['id'],text='Hello.' if line['text']=='Bonjour.' else 'Goodbye.') for line in source]
        return dict(choices=[dict(finish_reason='stop',message={'content':json.dumps({'lines':lines[::-1]})})])
    with patch('sam3d_funscript.speech_translation.completion',side_effect=complete):
        return translate_batch(timings,language,options,check,progress)


class TranslationTextTests(unittest.TestCase):
    def test_identity_confidence_and_timing_come_from_originals(self):
        original=french({'size':10,'mtime_ns':100});before=copy.deepcopy(original)
        result=translated({'clip':original},'en',DEFAULTS,lambda:None,lambda _:None)['clip']
        self.assertEqual(original,before)
        self.assertEqual([line['text'] for line in result['lines']],['Hello.','Goodbye.'])
        self.assertEqual([(line['start_ms'],line['end_ms'],line['probability']) for line in result['lines']],[(100,400,.95),(700,1000,.9)])
        self.assertEqual(result['source_language'],'fr');self.assertEqual(result['language'],'en')
        self.assertNotEqual(translation_key(original,'en'),translation_key(original,'de'))
        original['words'][0]['text']='Salut'
        self.assertNotEqual(translation_key(original,'en'),result['id'])

    def test_matching_originals_translations_exclusions_and_confidence(self):
        original=french({'size':10,'mtime_ns':100})
        original['translation']=translated({'clip':original},'en',DEFAULTS,lambda:None,lambda _:None)['clip']
        evidence=evaluate_rule(validate_rule({'speech_any':['hello']}),[],original)
        self.assertEqual(evidence['translated_phrases'],['hello']);self.assertEqual(evidence['translation_language'],'en')
        self.assertNotIn('translated_phrases',evaluate_rule(validate_rule({'speech_any':['bonjour']}),[],original))
        self.assertIsNotNone(evaluate_rule(validate_rule({'speech_all':['bonjour','goodbye']}),[],original))
        self.assertIsNone(evaluate_rule(validate_rule({'speech_any':['hell']}),[],original))
        self.assertIsNone(evaluate_rule(validate_rule({'speech_any':['hello'],'speech_none':['goodbye']}),[],original))
        self.assertIsNone(evaluate_rule(validate_rule({'speech_any':['goodbye'],'min_probability':.92}),[],original))
        self.assertTrue(needs_translation(original,{'enabled':True,'language':'en'}))
        self.assertFalse(needs_translation(original,{'enabled':True,'language':'fr'}))
        self.assertFalse(needs_translation(original,{'enabled':False,'language':'en'}))

    def test_invalid_or_cut_off_responses_are_not_accepted(self):
        original=french({'size':10,'mtime_ns':100})
        variants=[{'lines':[]},{'lines':[{'id':'clip:0','text':'Hello'},{'id':'clip:0','text':'Repeated'}]},
                  {'lines':[{'id':'clip:0','text':'Hello'},{'id':'unexpected','text':'Goodbye'}]},
                  {'lines':[{'id':'clip:0','text':''},{'id':'clip:1','text':'Goodbye'}]}]
        for data in variants:
            with self.subTest(data=data),patch('sam3d_funscript.speech_translation.completion',return_value={'choices':[{'message':{'content':json.dumps(data)}}]}):
                with self.assertRaises(ValueError):translate_batch({'clip':original},'en',DEFAULTS,lambda:None,lambda _:None)
        with patch('sam3d_funscript.speech_translation.completion',return_value={'choices':[{'finish_reason':'length'}]}):
            with self.assertRaisesRegex(ValueError,'cut short'):translate_batch({'clip':original},'en',DEFAULTS,lambda:None,lambda _:None)

    def test_translation_settings_validate_without_changing_speech_settings(self):
        self.assertEqual(translation_settings(),{'enabled':False,'language':'en'})
        for value in ({'enabled':'yes'},{'language':''},{'language':'../fr'},{'unrelated':True}):
            with self.subTest(value=value),self.assertRaises(ValueError):translation_settings(value)


class TranslationBatchTests(unittest.TestCase):
    setUp=fixtures.FoleyTests.setUp

    def saved(self):
        result=french(source_stamp(self.video));SpeechStore(self.folders.root).put(self.folder,self.clip,result)
        return result

    def prepare(self,language='en'):
        return SpeechBatch(self.folders.root).prepare(self.folder,{'translation':{'enabled':True,'language':language}})

    def no_transcription(self,*args):raise AssertionError('Existing speech must not be extracted again')

    def test_existing_speech_gets_translation_once_and_foley_stays_original(self):
        original=self.saved();batch=SpeechBatch(self.folders.root);job=self.prepare()
        self.assertEqual(job['items'][0]['state'],'waiting')
        events=[]
        def translate(*args):
            self.assertEqual(events,['released']);return translated(*args)
        with patch('sam3d_funscript.speech_batch.release_speech_models',side_effect=lambda models:events.append('released')):
            result=batch.run(self.folder,job['id'],transcriber=self.no_transcription,translator=translate)
        self.assertEqual(result['stage'],'complete')
        speech=SpeechStore(self.folders.root)
        self.assertEqual(speech.latest(self.folder,self.clip),original)
        self.assertEqual(FoleyStore(self.folders.root).read(self.folder,self.clip)['speech_timing'],original)
        cache=self.store.directory(self.folder,self.clip)/'cache';cache.mkdir(parents=True,exist_ok=True);shutil.rmtree(cache)
        self.assertIsNotNone(SpeechStore(self.folders.root).translation(self.folder,self.clip,original,'en'))
        self.assertEqual(self.prepare()['stage'],'complete','Saved translations are reused')
        manager=CategoryManager(self.folders.root);status=manager.status(self.folder)
        self.assertTrue(status['speech_translation']['enabled']);self.assertEqual(status['entries'][0]['translation'],'Hello. Goodbye.')
        manager.save(self.folder,dict(path='Greetings',rule={'speech_any':['hello']}))
        evidence=manager.preview(self.folder,[self.clip])[0]['matches'][0]['evidence']
        self.assertEqual(evidence['translated_phrases'],['hello'])
        self.assertEqual(self.prepare('de')['stage'],'queued','A target change only queues missing translations')

    def test_failure_then_retry_uses_saved_transcript_and_remembered_vllm(self):
        original=self.saved();state=self.folders.read(self.folder)
        state['foley']['settings'].update(force_local=True,fallback_model='local-translation')
        self.folders.write(state);batch=SpeechBatch(self.folders.root);job=self.prepare()
        def fail(*args):raise RuntimeError('vLLM busy')
        result=batch.run(self.folder,job['id'],transcriber=self.no_transcription,translator=fail)
        self.assertEqual(result['stage'],'complete_with_errors')
        self.assertIn('original speech is saved',result['items'][0]['error'])
        self.assertEqual(SpeechStore(self.folders.root).latest(self.folder,self.clip),original)
        def translate(timings,language,options,*args):
            self.assertTrue(options['force_local']);self.assertEqual(options['fallback_model'],'local-translation')
            return translated(timings,language,options,*args)
        retry=batch.retry(self.folder)
        self.assertEqual(batch.run(self.folder,retry['id'],transcriber=self.no_transcription,translator=translate)['stage'],'complete')

    def test_same_language_silence_and_disabled_mode_need_no_translation(self):
        speech=SpeechStore(self.folders.root)
        for original in (timing(source_stamp(self.video)),{**french(source_stamp(self.video)),'words':[],'lines':[],'audio_status':'no_audio'}):
            speech.put(self.folder,self.clip,original)
            self.assertEqual(self.prepare()['stage'],'complete')
        self.saved()
        job=SpeechBatch(self.folders.root).prepare(self.folder,{'translation':{'enabled':False,'language':'en'}})
        self.assertEqual(job['stage'],'complete')

    def test_original_change_invalidates_translation_and_old_preview(self):
        original=self.saved();batch=SpeechBatch(self.folders.root);job=self.prepare()
        batch.run(self.folder,job['id'],transcriber=self.no_transcription,translator=translated)
        manager=CategoryManager(self.folders.root);category=manager.save(self.folder,dict(path='Hello',rule={'speech_any':['hello']}))
        preview=manager.preview(self.folder,[self.clip])[0]
        original['words'][0]['text']='Merci';original['lines'][0]['text']='Merci'
        SpeechStore(self.folders.root).put(self.folder,self.clip,original)
        self.assertEqual(manager.status(self.folder)['entries'][0]['translation_state'],'missing')
        self.assertEqual(manager.apply(self.folder,[dict(clip=self.clip,token=preview['token'],categories=[category['id']])])['conflicts'],[self.clip])
        self.assertEqual(self.prepare()['stage'],'queued')

    def test_source_change_during_translation_does_not_save_stale_text(self):
        original=self.saved();batch=SpeechBatch(self.folders.root);job=self.prepare()
        def changed(*args):
            result=translated(*args)
            with self.video.open('ab') as stream:stream.write(b'changed')
            return result
        result=batch.run(self.folder,job['id'],transcriber=self.no_transcription,translator=changed)
        self.assertEqual(result['items'][0]['state'],'error')
        self.assertIsNone(SpeechStore(self.folders.root).translation(self.folder,self.clip,original,'en'))


if __name__=='__main__':unittest.main()
