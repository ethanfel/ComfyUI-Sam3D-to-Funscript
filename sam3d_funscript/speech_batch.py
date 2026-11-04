"""Checkpointed original-speech batches executed in ComfyUI's native queue."""
from .llm_profiles import CONNECTION_KEYS
import copy
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
import threading
import time
import uuid
from pathlib import Path

from .category_manager import CategoryManager, speech_status
from .folder_store import FolderStore, LOCK
from .foley import ACTIVE, settings, source_stamp
from .foley_speech import speech_key, release_speech_models, SpeechRuntimeError, prepare_audio
from .processing_store import PlanConflict
from .speech_store import SpeechStore
from .speech_translation import translation_settings, needs_translation, translate_batch


class SpeechBatch:
    def __init__(self, root):
        self.folders = FolderStore(root)
        self.speech = SpeechStore(root)

    def read(self, folder, active_ids=None):
        with LOCK:
            state = self.folders.read(folder)
            job = state.get('speech_batch', dict(stage='idle',items=[]))
            if active_ids is not None and job['stage'] in ('queued','running','stopping') and job.get('prompt_id') not in active_ids and time.time()-job.get('submitted',0)>5:
                job.update(stage='interrupted',progress='Batch interrupted. Resume to continue unfinished clips.')
                self.folders.write(state)
            return copy.deepcopy(job)

    def update(self, folder, job_id, **values):
        with LOCK:
            state = self.folders.read(folder); job = state.get('speech_batch', {})
            if job.get('id') != job_id: raise PlanConflict('This speech batch has been replaced.')
            job.update(copy.deepcopy(values)); self.folders.write(state)

    def prepare(self, folder, body):
        options = body.get('settings', {})
        keys = ('speech_model','speech_language','speech_detection','speech_device','speech_batch_size')
        if not isinstance(options, dict) or set(options)-set(keys): raise ValueError('Send only speech extraction settings.')
        refresh = body.get('refresh_settings', False)
        if type(refresh) is not bool: raise ValueError('Recheck settings must be true or false.')
        with LOCK:
            listing, state, transcripts = CategoryManager(self.folders.root).material(folder)
            if state.get('speech_batch', {}).get('stage') in ('queued','running','stopping'):
                raise PlanConflict('A speech batch is already queued or running. Stop it before starting another.')
            selected = body.get('clip_ids')
            if selected is not None and (not isinstance(selected, list) or not selected or any(not isinstance(c,str) for c in selected)):
                raise ValueError('Choose at least one clip.')
            selected = set(selected) if selected is not None else {e['id'] for e in listing['entries'] if e['status']!='ignored' and not e.get('civitai_set_aside')}
            if selected-{e['id'] for e in listing['entries']}: raise PlanConflict('A selected clip changed. Refresh the library.')
            full = settings({**state.get('foley', {}).get('settings', {}), **options})
            translation=translation_settings(body.get('translation',state.get('category_manager',{}).get('speech_translation')))
            translated=self.speech.translations(folder,transcripts,translation['language']) if translation['enabled'] else {}
            options = {k:full[k] for k in keys}; items = []
            for entry in listing['entries']:
                if entry['id'] not in selected: continue
                stamp = source_stamp(Path(listing['root']) / entry['name']); timing = transcripts.get(entry['id'])
                current = timing is not None and timing.get('source') == stamp
                if current and refresh: current = timing.get('id') == speech_key(stamp, options)
                complete=current and (not needs_translation(timing,translation) or entry['id'] in translated)
                items.append(dict(clip=entry['id'],name=entry['name'],source=stamp,state='skipped' if complete else 'waiting',
                                  result=speech_status(timing) if current else None))
            job = dict(id=uuid.uuid4().hex,prompt_id=str(uuid.uuid4()),stage='queued',submitted=time.time(),
                settings=options,translation=translation,vllm={k:full[k] for k in CONNECTION_KEYS},
                refresh_settings=refresh,items=items,cancel=False,current=None,progress='Waiting in ComfyUI queue.')
            if all(i['state']=='skipped' for i in items): job.update(stage='complete',progress='All selected clips already have saved speech results'+(' and translations.' if translation['enabled'] else '.'))
            state['speech_batch'] = job
            state.setdefault('foley', {}).setdefault('settings', {}).update(options)
            state.setdefault('category_manager', {})['speech_translation']=translation
            self.folders.write(state)
        return copy.deepcopy(job)

    def stop(self, folder):
        job = self.read(folder)
        if job['stage'] in ('queued','running','stopping'):
            self.update(folder,job['id'],cancel=True,stage='stopping',progress='Stopping speech extraction; completed results are saved.')
        return self.read(folder)

    def retry(self, folder):
        job = self.read(folder)
        if job['stage'] not in ('error','interrupted','stopped','complete_with_errors'): raise ValueError('There is no unfinished speech batch to resume.')
        for item in job['items']:
            if item['state'] not in ('done','skipped'): item.update(state='waiting',error=None)
        job.update(stage='queued',cancel=False,prompt_id=str(uuid.uuid4()),submitted=time.time(),current=None,progress='Resuming unfinished speech extraction.')
        self.update(folder,job['id'],**{k:v for k,v in job.items() if k!='id'})
        return job

    def run(self, folder, job_id, *, interrupt=lambda:None, transcriber=None, translator=None):
        job = self.read(folder)
        if job.get('id') != job_id: raise PlanConflict('This speech batch was replaced.')
        if job['stage'] in ('complete','complete_with_errors'): return job
        models = {}; last_progress = 0; last_check = 0
        stopped = threading.Event(); executor = None; future = None
        translation=translation_settings(job.get('translation'))
        def check(force=False):
            nonlocal last_check
            interrupt()
            if not force and time.monotonic()-last_check<.5:return
            current = self.folders.read(folder).get('speech_batch', {})
            last_check=time.monotonic()
            if current.get('id') != job_id or current.get('cancel'): raise InterruptedError('Speech batch stopped. Finished transcripts are saved.')
        def progress(message):
            nonlocal last_progress
            check()
            if time.monotonic()-last_progress>=2:
                self.update(folder,job_id,progress=message); last_progress=time.monotonic()
        def check_audio():
            if stopped.is_set():raise InterruptedError('Speech audio preparation stopped.')
        def preload(item):
            check_audio()
            source=(video_root/item['name']).resolve(strict=True)
            if not source.is_relative_to(video_root) or source_stamp(source)!=item['source']:
                raise ValueError('The source video changed after this batch was queued.')
            saved=self.speech.latest(folder,item['clip'],item['source'])
            if saved and (not job['refresh_settings'] or saved['id']==speech_key(item['source'],job['settings'])):return None
            audio=prepare_audio(source,check_audio)
            if source_stamp(source)!=item['source']:raise ValueError('The source video changed during audio preparation.')
            return audio
        try:
            check(True); self.update(folder,job_id,stage='running')
            pending=[item for item in job['items'] if item['state'] not in ('done','skipped')]
            if pending and transcriber is None:
                video_root=Path(self.folders.read(folder)['root']).resolve(strict=True)
                executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='s3f-speech-audio')
                future=executor.submit(preload,pending[0])
            for index,item in enumerate(pending):
                check(True)
                self.update(folder,job_id,current=item['clip'],progress='Reading original speech · '+item['name'])
                prepared=None
                try:
                    if future is not None:
                        try:
                            while True:
                                check()
                                try:prepared=future.result(timeout=.1);break
                                except FutureTimeout:
                                    if future.done():prepared=future.result();break
                        finally:
                            future=executor.submit(preload,pending[index+1]) if index+1<len(pending) else None
                    _, source = self.folders.entry(folder,item['clip'])
                    if source_stamp(source) != item['source']: raise ValueError('The source video changed after this batch was queued.')
                    record = self.folders.read(folder).get('foley', {}).get('clips', {}).get(item['clip'], {})
                    if record.get('job', {}).get('state') in ACTIVE:
                        raise PlanConflict('This clip has a Foley job waiting. Resume this batch after it finishes.')
                    saved = self.speech.latest(folder,item['clip'],item['source'])
                    if saved and job['refresh_settings'] and saved.get('id')!=speech_key(item['source'],job['settings']): saved=None
                    options = {**job.get('vllm', {}), **job['settings']}
                    timing = saved or self.speech.extract(folder,item['clip'],source,dict(settings=options,source=item['source']),check,progress,transcriber=transcriber,models=models,prepared=prepared)
                    missing_translation=needs_translation(timing,translation) and self.speech.translation(folder,item['clip'],timing,translation['language']) is None
                    item.update(state='translation_pending' if missing_translation else 'done',result=speech_status(timing),error=None)
                except (InterruptedError, SpeechRuntimeError): raise
                except Exception as error: item.update(state='error',error=str(error)[:700])
                finally: prepared=None
                self.update(folder,job_id,items=job['items'])
            # Finish Whisper first so local vLLM never competes with its GPU allocation.
            release_speech_models(models)
            translations=[item for item in job['items'] if item['state']=='translation_pending']
            for offset in range(0,len(translations),8):
                check(True);group=translations[offset:offset+8];timings={};sources={}
                self.update(folder,job_id,current=group[0]['clip'],progress=f'Translating saved speech to {translation["language"]} · {offset+1}–{min(offset+8,len(translations))}/{len(translations)}')
                for item in group:
                    try:
                        _,source=self.folders.entry(folder,item['clip'])
                        if source_stamp(source)!=item['source']:raise ValueError('The video changed before translation.')
                        timing=self.speech.latest(folder,item['clip'],item['source'])
                        if timing is None:raise ValueError('The original transcript is unavailable. Extract speech again.')
                        timings[item['clip']]=timing;sources[item['clip']]=source
                    except Exception as error:item.update(state='error',error=str(error)[:700])
                if timings:
                    try:
                        translated=(translator or translate_batch)(timings,translation['language'],job['vllm'],check,progress)
                        check(True)
                    except InterruptedError:raise
                    except Exception as error:
                        for item in group:
                            if item['clip'] in timings:item.update(state='error',error='Translation failed; original speech is saved. '+str(error)[:550])
                    else:
                        for item in group:
                            if item['clip'] not in timings:continue
                            try:
                                check(True)
                                if source_stamp(sources[item['clip']])!=item['source']:raise ValueError('The video changed during translation; the translation was not saved.')
                                latest=self.speech.latest(folder,item['clip'],item['source'])
                                if latest!=timings[item['clip']]:raise ValueError('The original transcript changed during translation. Retry with the saved transcript.')
                                self.speech.put_translation(folder,item['clip'],latest,translated[item['clip']])
                                item.update(state='done',error=None)
                            except InterruptedError:raise
                            except Exception as error:item.update(state='error',error=str(error)[:700])
                self.update(folder,job_id,items=job['items'])
            check(True)
            self.update(folder,job_id,stage='complete_with_errors' if any(i['state']=='error' for i in job['items']) else 'complete',
                        current=None,progress='Speech preparation finished. Original words and timings are saved for Foley; '+('translations are available for category matching.' if translation['enabled'] else 'words are available for category matching.'))
        except BaseException as error:
            self.update(folder,job_id,stage='stopped' if isinstance(error,InterruptedError) else 'error' if isinstance(error,SpeechRuntimeError) else 'interrupted',current=None,progress=str(error)[:700])
            if not isinstance(error,InterruptedError): raise
        finally:
            stopped.set()
            try:release_speech_models(models)
            finally:
                if executor is not None:executor.shutdown(wait=True,cancel_futures=True)
        return self.read(folder)
