from contextlib import ExitStack
from pathlib import Path
import shutil
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

import test_foley as fixtures
from sam3d_funscript.foley import DEFAULTS, settings
from sam3d_funscript.foley_speech import transcribe, SpeechRuntimeError
from sam3d_funscript.speech_batch import SpeechBatch
from sam3d_funscript.speech_store import SpeechStore
from sam3d_funscript.category_manager import CategoryManager


def speech_backend(stack):
    word=types.SimpleNamespace(word=' Hello.',start=.1,end=.7,probability=.95)
    segment=types.SimpleNamespace(end=1.,words=[word])
    model=MagicMock()
    model.transcribe.side_effect=lambda *a,**k:(iter([segment]),types.SimpleNamespace(language='en'))
    factory=MagicMock(return_value=model)
    cuda=types.SimpleNamespace(get_cuda_device_count=MagicMock(return_value=1))
    stack.enter_context(patch.dict('sys.modules',{'faster_whisper':types.SimpleNamespace(WhisperModel=factory,BatchedInferencePipeline=lambda m:m),'ctranslate2':cuda}))
    stack.enter_context(patch('sam3d_funscript.foley_media.probe',return_value={'has_audio':True,'duration':1.}))
    stack.enter_context(patch('sam3d_funscript.foley_media.command',return_value=np.ones(16000,dtype='<f4').tobytes()))
    stack.enter_context(patch('sam3d_funscript.foley_speech.load_cuda_libraries'))
    offload=stack.enter_context(patch('sam3d_funscript.foley_speech.offload_local'))
    release=stack.enter_context(patch('sam3d_funscript.foley_speech.release_comfy'))
    return model,factory,cuda,offload,release


class SpeechGPUTests(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.root=Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.source=self.root/'video.mp4';self.source.write_bytes(b'neutral')
        self.model,self.factory,self.cuda,self.offload,self.release=speech_backend(self.stack)
        self.options={**DEFAULTS,'speech_detection':'standard'}

    def run_speech(self, progress=lambda _:None):
        return transcribe(self.source,self.root/'cache',{'settings':self.options},lambda:None,progress)

    def test_gpu_default_handoff_order_unload_and_device_independent_cache(self):
        order=[]
        self.offload.side_effect=lambda *a:order.append('vllm')
        self.release.side_effect=lambda:order.append('comfy')
        self.factory.side_effect=lambda *a,**k:order.append('whisper') or self.model
        result=self.run_speech()
        self.assertEqual(order,['vllm','comfy','whisper'])
        self.assertEqual((result['device'],result['compute_type']),('cuda','float16'))
        self.assertEqual(self.factory.call_args.kwargs['device'],'cuda')
        self.assertEqual(self.factory.call_args.kwargs['compute_type'],'float16')
        self.model.model.unload_model.assert_called_once_with()
        self.options['speech_device']='cpu'
        self.assertEqual(self.run_speech(),result)
        self.factory.assert_called_once();self.offload.assert_called_once()

    def test_cpu_choice_never_touches_gpu_or_vllm(self):
        self.options['speech_device']='cpu'
        result=self.run_speech()
        self.assertEqual(result['device'],'cpu')
        self.assertEqual(self.factory.call_args.kwargs['compute_type'],'int8')
        self.offload.assert_not_called();self.release.assert_not_called();self.cuda.get_cuda_device_count.assert_not_called()
        self.model.model.unload_model.assert_called_once()

    def test_inference_failure_and_cancel_unload_without_saving(self):
        for error in [RuntimeError('CUDA out of memory'),InterruptedError('Stopped')]:
            with self.subTest(error=error):
                self.model.reset_mock()
                self.model.transcribe.side_effect=error
                with self.assertRaises(type(error) if isinstance(error,InterruptedError) else SpeechRuntimeError):self.run_speech()
                self.model.model.unload_model.assert_called_once()
                self.assertEqual(list((self.root/'cache').glob('speech-*.json')),[])

    def test_missing_gpu_does_not_silently_start_cpu(self):
        self.cuda.get_cuda_device_count.return_value=0
        with self.assertRaisesRegex(SpeechRuntimeError,'Choose CPU'):self.run_speech()
        self.factory.assert_not_called();self.offload.assert_not_called();self.release.assert_not_called()
        with self.assertRaises(ValueError):settings({'speech_device':'invalid'})


class SpeechBatchGPUTests(unittest.TestCase):
    setUp=fixtures.FoleyTests.setUp

    def test_one_model_per_batch_and_saved_results_survive_device_change(self):
        shutil.copy2(self.video,self.video.with_name('second.mp4'))
        batch=SpeechBatch(self.folders.root)
        job=batch.prepare(self.folder,{'settings':{'speech_detection':'standard'}})
        with ExitStack() as stack:
            model,factory,_,offload,release=speech_backend(stack)
            decoded=[];next_ready=threading.Event()
            from sam3d_funscript.foley_speech import prepare_audio
            def preload(source,check):
                result=prepare_audio(source,check);decoded.append(source)
                if len(decoded)==2:next_ready.set()
                return result
            stack.enter_context(patch('sam3d_funscript.speech_batch.prepare_audio',side_effect=preload))
            original=model.transcribe.side_effect
            def infer(*args,**kwargs):
                self.assertTrue(next_ready.wait(3),'Next audio should decode while current inference runs')
                return original(*args,**kwargs)
            model.transcribe.side_effect=infer
            result=batch.run(self.folder,job['id'])
            self.assertEqual(result['stage'],'complete')
            self.assertEqual(len(result['items']),2);self.assertEqual(len(decoded),2);factory.assert_called_once()
            model.model.unload_model.assert_called_once();offload.assert_called_once();release.assert_called_once()
        job=batch.prepare(self.folder,{'settings':{'speech_device':'cpu'},'refresh_settings':True})
        self.assertEqual(job['stage'],'complete')
        self.assertTrue(all(i['state']=='skipped' for i in job['items']))
        self.assertEqual(CategoryManager(self.folders.root).status(self.folder)['speech_settings']['speech_device'],'cpu')

    def test_gpu_failure_stops_batch_and_leaves_completed_work_saved(self):
        shutil.copy2(self.video,self.video.with_name('second.mp4'))
        batch=SpeechBatch(self.folders.root)
        job=batch.prepare(self.folder,{'settings':{'speech_detection':'standard'}})
        with ExitStack() as stack:
            model,factory,*_=speech_backend(stack)
            result=model.transcribe.side_effect()
            model.transcribe.side_effect=[result,RuntimeError('CUDA failure')]
            with self.assertRaisesRegex(SpeechRuntimeError,'CUDA failure'):batch.run(self.folder,job['id'])
            model.model.unload_model.assert_called_once();factory.assert_called_once()
        saved=batch.read(self.folder)
        self.assertEqual(saved['stage'],'error')
        self.assertEqual([i['state'] for i in saved['items']],['done','waiting'])
        self.assertEqual(len(SpeechStore(self.folders.root).catalogue(self.folder)),1)
        resumed=batch.retry(self.folder)
        self.assertEqual([i['state'] for i in resumed['items']],['done','waiting'])

    def test_stop_unloads_model_and_resume_preserves_finished_transcript(self):
        shutil.copy2(self.video,self.video.with_name('second.mp4'))
        batch=SpeechBatch(self.folders.root)
        job=batch.prepare(self.folder,{'settings':{'speech_detection':'standard'}})
        def interrupt():
            if any(i['state']=='done' for i in batch.read(self.folder)['items']):batch.stop(self.folder)
        with ExitStack() as stack:
            model,factory,*_=speech_backend(stack)
            reading_next=threading.Event();finished=threading.Event();decoded=[]
            from sam3d_funscript.foley_speech import prepare_audio
            def preload(source,check):
                decoded.append(source)
                if len(decoded)==1:return prepare_audio(source,check)
                reading_next.set()
                try:
                    while True:check();time.sleep(.01)
                finally:finished.set()
            stack.enter_context(patch('sam3d_funscript.speech_batch.prepare_audio',side_effect=preload))
            original=model.transcribe.side_effect
            def infer(*args,**kwargs):
                self.assertTrue(reading_next.wait(3));return original(*args,**kwargs)
            model.transcribe.side_effect=infer
            result=batch.run(self.folder,job['id'],interrupt=interrupt)
            model.model.unload_model.assert_called_once();factory.assert_called_once()
            self.assertTrue(finished.is_set(),'Stop must finish cancelling the lookahead worker')
        self.assertEqual(result['stage'],'stopped')
        self.assertEqual(len(SpeechStore(self.folders.root).catalogue(self.folder)),1)


if __name__=='__main__': unittest.main()
