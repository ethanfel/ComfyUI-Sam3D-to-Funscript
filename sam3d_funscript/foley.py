"""Durable Foley requests and selected soundtracks, independent of review labels."""
import copy
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import time
import uuid

from .source_identity import source_mtime_ns
from .folder_store import FolderStore, LOCK
from .processing_store import PlanConflict
from .reference import atomic_json
from .foley_speech import dialogue, validate_plan, MODELS
from .vllm_client import FALLBACK_URL, normalize_url

ACTIVE = {'queued', 'running'}
VOICE_REFERENCE_LINE = '(S1) uses the voice from <Audio 1>.'
DEFAULTS = dict(base_url='http://192.168.1.12:8000/v1', llm_model='qwen3.8-27b-twin-turbo-ultra',
    enable_thinking=False,
    fallback_enabled=True, force_local=False, fallback_base_url=FALLBACK_URL, fallback_model='',
    megapixels=.3, preview_megapixels=.3, steps=20, seed=1, model='minimax_h3_fl2va_pruned_int8_convrot.safetensors',
    clip='qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors', video_vae='minimax_h3_video_vae_fp16.safetensors',
    audio_vae='minimax_h3_audio_vae_fp32.safetensors', lora='', lora_strength=1.0, segment_seconds=0.0,
    speech_model='small', speech_language='', speech_detection='detailed', speech_device='cuda', speech_batch_size=4, kitchen_attention=False, voice_reference='random', voice_id='',
    community_examples=True, civitai_examples=True, lora_manager_url='http://127.0.0.1:8189')
INSTRUCTION = 'Natural Foley matching the visible actions and setting. No music, speech or added off-screen events.'
MODES = {
    'foley': dict(label='Foley', instruction=INSTRUCTION),
    'inner_voice': dict(label='Inner voice + Foley', instruction="The character's private thoughts, heard as an intimate off-screen voice-over, mixed with Foley matching visible actions and scene ambience. Keep words clear and scene sounds audible through pauses. No music."),
    'voice': dict(label='Voice + Foley', instruction='Natural speech spoken aloud by the character, mixed with Foley matching visible actions and scene ambience. Clear words, expressive delivery and audible scene sounds through pauses. No music.'),
}


def audio_mode(value):
    if not isinstance(value, str) or value not in MODES: raise ValueError('Choose Foley, Inner voice or Voice.')
    return value


def with_voice_reference(prompt, mode, options):
    """Keep one brief reference cue in the description, outside spoken words."""
    if not isinstance(prompt, str): raise ValueError('Sound prompt must be text.')
    old = ('Use <Audio 1> as the voice identity and timbre reference for speaker (S1).',
        'Speak the requested dialogue in its requested language, using the scripted timing and expression.',
        'Do not repeat the sample words or copy its background sounds.',
        'Keep the same voice throughout, following the requested sound mix.',
        'You have not heard that sample; do not invent its accent, age, gender or other vocal characteristics.',
        'Keep this reference instruction separate from the spoken words, and retain it in your final prompt.')
    if prompt.lstrip().startswith(old[0]):
        prompt = prompt.lstrip()
        while line := next((line for line in old if prompt.startswith(line)), None):
            prompt = prompt[len(line):].lstrip()
    parts = re.split(r'(<d>[\s\S]*?(?:</d>|$))', prompt, flags=re.I)
    enabled = mode != 'foley' and options.get('voice_reference') in ('random', 'selected')
    if not enabled:
        for i in range(0, len(parts), 2):
            parts[i] = re.sub(r'(?m)^[ \t]*'+re.escape(VOICE_REFERENCE_LINE)+r'[ \t]*(?:\r?\n|$)', '', parts[i])
        prompt = ''.join(parts)
    elif prompt.strip() and not re.search(r'<Audio\s+1>', ''.join(parts[::2]), re.I):
        for i in range(0, len(parts), 2):
            heading = re.search(r'(?im)^[ \t#*`]*(?:integrated_multimodal_description|subject_definitions|detailed_description)[ \t*`]*:[ \t*`]*', parts[i])
            if heading:
                at = heading.end()
                parts[i] = parts[i][:at]+'\n'+VOICE_REFERENCE_LINE+'\n'+parts[i][at:].lstrip('\r\n')
                prompt = ''.join(parts)
                break
        else:
            prompt = VOICE_REFERENCE_LINE+'\n\n'+prompt
    if len(prompt) > 16000: raise ValueError('Sound prompt, including its voice reference, is too long.')
    return prompt


def prompt_context(mode, speech, plan=None):
    audio_mode(mode)
    if not isinstance(speech, str) or len(speech) > 4000: raise ValueError('Words to speak must be text of at most 4000 characters.')
    plan=dialogue(plan)
    context=dict(mode=mode, speech=speech if mode != 'foley' and not plan['enabled'] else '')
    if mode != 'foley' and plan['enabled']: context['dialogue']=plan
    return context


def source_stamp(path):
    stat = Path(path).stat()
    return dict(size=stat.st_size, mtime_ns=source_mtime_ns(stat))


def checksum(path):
    with Path(path).open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{32}', value):
        raise ValueError('Invalid Foley identifier.')
    return value


def settings(value):
    if not isinstance(value, dict): raise ValueError('Send Foley settings as an object.')
    result = {key: value.get(key, default) for key, default in DEFAULTS.items()}
    if type(result['enable_thinking']) is not bool: raise ValueError('Thinking must be on or off.')
    if result['voice_reference'] not in ('none', 'random', 'selected'): raise ValueError('Choose no reference, a random voice or a specific library voice.')
    if not isinstance(result['voice_id'], str) or not re.fullmatch(r'[a-f0-9]{32}|', result['voice_id']):
        raise ValueError('Choose a voice from the catalogue.')
    if type(result['fallback_enabled']) is not bool: raise ValueError('Local vLLM fallback must be on or off.')
    if type(result['force_local']) is not bool: raise ValueError('Always use local vLLM must be on or off.')
    if not isinstance(result['fallback_model'], str) or len(result['fallback_model']) > 500:
        raise ValueError('Choose a local fallback model, or leave empty for automatic discovery.')
    result['fallback_model'] = result['fallback_model'].strip()
    result['fallback_base_url'] = normalize_url(result['fallback_base_url'])
    if type(result['kitchen_attention']) is not bool: raise ValueError('Kitchen attention must be on or off.')
    from .foley_community import manager_url
    if type(result['community_examples']) is not bool: raise ValueError('Community prompt examples must be on or off.')
    if type(result['civitai_examples']) is not bool: raise ValueError('Civitai prompt examples must be on or off.')
    result['lora_manager_url']=manager_url(result['lora_manager_url'])
    if result['speech_model'] not in MODELS: raise ValueError('Choose an original speech model.')
    if result['speech_device'] not in ('cuda','cpu'): raise ValueError('Choose GPU or CPU for speech extraction.')
    if type(result['speech_batch_size']) is not int or not 1<=result['speech_batch_size']<=32: raise ValueError('Choose a speech GPU batch size from 1 to 32.')
    if result['speech_detection'] not in ('standard','detailed'): raise ValueError('Choose standard or detailed speech detection.')
    if not isinstance(result['speech_language'], str) or not re.fullmatch(r'[a-z]{2,3}|', result['speech_language']):
        raise ValueError('Use a speech language code such as en, fr or ja, or leave empty for auto detection.')
    for key in ('megapixels', 'preview_megapixels'):
        size = result[key]
        if type(size) not in (int, float) or not math.isfinite(size) or size < 0:
            raise ValueError('Choose a positive video size, or 0 for source resolution.')
    for key, low, high in [('steps', 1, 100), ('seed', 0, 2**48-1)]:
        if type(result[key]) is not int or not low <= result[key] <= high: raise ValueError('Invalid Foley '+key+'.')
    span = result['segment_seconds']
    if type(span) not in (int, float) or not math.isfinite(span) or not (span == 0 or 1 <= span <= 3600):
        raise ValueError('Set segment length to 0 for the whole clip, or 1–3600 seconds.')
    for key in ('base_url', 'llm_model', 'model', 'clip', 'video_vae', 'audio_vae'):
        if not isinstance(result[key], str) or not 1 <= len(result[key].strip()) <= 500: raise ValueError('Choose '+key+'.')
        result[key] = result[key].strip()
    if not isinstance(result['lora'], str) or len(result['lora']) > 500:
        raise ValueError('Choose one installed H3 LoRA, or None.')
    result['lora'] = result['lora'].strip()
    if type(result['lora_strength']) not in (int, float) or not math.isfinite(result['lora_strength']):
        raise ValueError('Enter a finite LoRA strength.')
    result['base_url'] = normalize_url(result['base_url'])
    return result


def reusable_preferences(record):
    plan=dialogue(record.get('dialogue'))
    return {**{key:record[key] for key in ('mode','instruction','speech','profile_id') if key in record},
            'dialogue':{key:plan[key] for key in ('wording','match_delivery','rewrite')}}


class FoleyStore:
    def __init__(self, root):
        self.folders = FolderStore(root)
        self.root = self.folders.root / 'foley'

    def directory(self, folder, clip):
        return self.root / identifier(folder) / identifier(clip)

    def voice_library(self):
        from .voice_library import VoiceLibrary
        return VoiceLibrary(self.root/'voice-library')

    def profiles(self, operation=None, body=None):
        """Reusable wording shared by this workspace's folders; never clip timings."""
        path = self.root/'profiles.json'
        with LOCK:
            data = json.loads(path.read_text()) if path.is_file() else dict(items=[], defaults={})
            if operation is None: return data
            body = body or {}
            profile_id = body.get('id')
            if profile_id is not None: identifier(profile_id)
            current = next((item for item in data['items'] if item['id'] == profile_id), None)
            if profile_id is not None and current is None: raise ValueError('This saved profile no longer exists.')
            if operation == 'profile_save':
                name = body.get('name')
                if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100: raise ValueError('Name the profile (1–100 characters).')
                if any(item['id'] != profile_id and item['name'].casefold() == name.strip().casefold() for item in data['items']):
                    raise ValueError('That profile name exists. Select it and use Update profile, or choose another name.')
                wording = {key: body.get(key, '') for key in ('instruction', 'speech')}
                wording['rewrite'] = body.get('rewrite', (current or {}).get('rewrite', ''))
                if any(not isinstance(text, str) or len(text) > 4000 for text in wording.values()):
                    raise ValueError('Sound direction, words and rewrite direction must each be at most 4000 characters.')
                item = dict(id=profile_id or uuid.uuid4().hex, name=name.strip(), **wording)
                if current is None: data['items'].append(item)
                else: current.update(item)
            elif operation == 'profile_default':
                mode = audio_mode(body.get('mode'))
                if profile_id is None: data['defaults'].pop(mode, None)
                else: data['defaults'][mode] = profile_id
            elif operation == 'profile_delete':
                if current is None: raise ValueError('Choose a saved profile to delete.')
                data['items'].remove(current)
                data['defaults'] = {mode: value for mode, value in data['defaults'].items() if value != profile_id}
            else: raise ValueError('Unknown profile operation.')
            data['items'].sort(key=lambda item: item['name'].casefold())
            path.parent.mkdir(parents=True, exist_ok=True); atomic_json(path, data)
            return data

    def read(self, folder, clip):
        with LOCK:
            entry, path = self.folders.entry(folder, clip)
            state = self.folders.read(folder)
            record = copy.deepcopy(state.get('foley', {}).get('clips', {}).get(clip, {}))
            direction_saved=any(key in record for key in ('instruction','speech','prompt','dialogue','job','takes'))
            preferences=state.get('foley',{}).get('last_used',{}) if not direction_saved else {}
            if preferences:record={**copy.deepcopy(preferences),**record}
            stamp = source_stamp(path)
            for take in record.get('takes', []):
                take['compatible'] = take['source'] == stamp and (self.directory(folder, clip)/take['id']/'audio.flac').is_file()
            selected = next((take for take in record.get('takes', []) if take['id'] == record.get('selected') and take['compatible']), None)
            mode = record.get('mode', 'foley'); speech = record.get('speech', '')
            context = record.get('prompt_context', prompt_context('foley', ''))
            from .speech_store import SpeechStore
            speech_store=SpeechStore(self.folders.root)
            plan=dialogue(record.get('dialogue')); timing=speech_store.latest(folder,clip,stamp)
            if timing is None:
                timing=record.get('speech_timing')
                if timing and timing.get('source')==stamp:speech_store.put(folder,clip,timing,replace=False)
            prompt = record.get('prompt', '')
            if prompt.lstrip().startswith('Use <Audio 1> as the voice identity and timbre reference for speaker (S1).'):
                prompt = with_voice_reference(prompt, mode, {**DEFAULTS, **state.get('foley', {}).get('settings', {})})
            profiles=self.profiles()
            return dict(clip=clip, name=entry['name'], settings={**DEFAULTS, **state.get('foley', {}).get('settings', {})},
                profiles=profiles, direction_saved=direction_saved, last_used_settings=bool(preferences),profile_id=record.get('profile_id',profiles['defaults'].get(mode)),
                prompt_needs_review=record.get('prompt_needs_review', False),
                dialogue=plan, speech_timing=timing, speech_timing_current=bool(timing and timing.get('source') == stamp), speech_timing_supported=True,
                mode=mode, speech=speech, modes=MODES, prompt_context=context,
                instruction=record.get('instruction', MODES[mode]['instruction']), prompt=prompt,
                prompt_research=record.get('prompt_research'),
                prompt_current=not record.get('prompt_needs_review', False) and record.get('prompt_source') == stamp and context == prompt_context(mode, speech, plan), takes=record.get('takes', []),
                selected=selected['id'] if selected else None, job=record.get('job', {}), categories_supported=True, delete_supported=True, auto_supported=True)

    def save(self, folder, clip, body):
        if body.get('profile_id') is not None:identifier(body['profile_id'])
        prompt = body.get('prompt', '')
        if not isinstance(prompt, str) or len(prompt) > 16000: raise ValueError('Prompt is too long.')
        needs_review = body.get('prompt_needs_review', False)
        if type(needs_review) is not bool: raise ValueError('Invalid prompt review status.')
        options = settings(body.get('settings', {}))
        with LOCK:
            _, path = self.folders.entry(folder, clip)
            state = self.folders.read(folder)
            data = state.setdefault('foley', {})
            record = data.setdefault('clips', {}).setdefault(clip, {})
            if record.get('job', {}).get('state') in ACTIVE: raise PlanConflict('This clip already has a queued Foley request.')
            mode = audio_mode(body.get('mode', record.get('mode', 'foley')))
            prompt = with_voice_reference(prompt, mode, options)
            speech = body.get('speech', record.get('speech', ''))
            plan=dialogue(body.get('dialogue',record.get('dialogue')))
            expected = prompt_context(mode, speech, plan)
            context = body.get('prompt_context', expected)
            if not isinstance(context, dict): raise ValueError('Invalid sound prompt context.')
            context = prompt_context(context.get('mode'), context.get('speech'), context.get('dialogue'))
            instruction = body.get('instruction', MODES[mode]['instruction'])
            if not isinstance(instruction, str) or len(instruction) > 4000: raise ValueError('Instruction is too long.')
            data['settings'] = options
            record.update(mode=mode, speech=speech, dialogue=plan, instruction=instruction, prompt=prompt,
                          prompt_needs_review=needs_review,
                          prompt_context=context, prompt_source=source_stamp(path))
            if 'profile_id' in body:record['profile_id']=body['profile_id']
            data['last_used']=reusable_preferences(record)
            self.folders.write(state)
        return self.read(folder, clip)

    def prepare(self, folder, clip, kind, request_id, *, profile_id=None):
        identifier(request_id)
        if kind not in ('prompt', 'generate', 'transcribe', 'auto'): raise ValueError('Unknown Foley operation.')
        with LOCK:
            entry, path = self.folders.entry(folder, clip)
            state = self.folders.read(folder)
            data = state.setdefault('foley', {})
            record = data.setdefault('clips', {}).setdefault(clip, {})
            if kind=='auto' and not record:record.update(copy.deepcopy(data.get('last_used',{})))
            old = record.get('job', {})
            if old.get('id') == request_id: return copy.deepcopy(old)
            if old.get('state') in ACTIVE: raise PlanConflict('This clip already has a queued Foley request.')
            options = settings(data.get('settings', {}))
            mode = record.get('mode', 'foley'); speech = record.get('speech', '')
            from .speech_store import SpeechStore
            plan=dialogue(record.get('dialogue')); timing=SpeechStore(self.folders.root).latest(folder,clip,source_stamp(path)) or record.get('speech_timing')
            profile=None;instruction=record.get('instruction',MODES[mode]['instruction'])
            if kind=='auto':
                profiles=self.profiles()
                if profile_id is None:profile_id=record.get('profile_id',profiles['defaults'].get(mode))
                if profile_id:
                    identifier(profile_id)
                    profile=next((item for item in profiles['items'] if item['id']==profile_id),None)
                    if profile is None:raise ValueError('This saved profile no longer exists. Choose another profile.')
                    instruction=profile['instruction'];speech=profile['speech']
                    if 'rewrite' in profile:
                        plan['rewrite']=profile['rewrite']
            if kind not in ('transcribe','auto') and mode != 'foley' and plan['enabled']: validate_plan(plan,timing,source_stamp(path))
            if kind == 'generate' and (not record.get('prompt', '').strip() or record.get('prompt_source') != source_stamp(path)):
                raise ValueError('Generate or save a prompt for this video first.')
            if kind == 'generate' and (record.get('prompt_needs_review', False) or record.get('prompt_context', prompt_context('foley', '')) != prompt_context(mode, speech, plan)):
                raise ValueError('Generate a new prompt or edit the sound prompt for the chosen mode and words first.')
            if kind == 'generate' and (mode == 'foley' or options['voice_reference'] == 'none') and re.search(r'<Audio\s+1>', record.get('prompt', ''), re.I):
                raise ValueError('This prompt mentions a voice reference. Enable a library voice or regenerate/edit the prompt without <Audio 1>.')
            job = dict(id=request_id, prompt_id=str(uuid.uuid4()), kind=kind, state='queued', created=time.time(),
                mode=mode, speech=speech, dialogue=plan, speech_timing=copy.deepcopy(timing),
                source=source_stamp(path), settings=options, instruction=instruction,
                prompt=record.get('prompt', ''), progress='Waiting in ComfyUI queue.', cancel=False)
            if kind in ('prompt','auto'):
                from .foley_examples import clip_context
                job['research_context'] = clip_context(self.folders.root, state, entry, path)
            if kind=='auto':
                job.update(auto_stage='transcribe',profile=copy.deepcopy(profile),prompt='')
            if kind in ('generate','auto') and mode != 'foley' and options['voice_reference'] == 'selected':
                # Capture the exact approved sample before queuing. Later
                # catalogue refreshes cannot change a queued take or its retry.
                job['voice'] = self.voice_library().selected(options['voice_id'])
            if kind=='auto':
                record.update(mode=mode,instruction=instruction,speech=speech,dialogue=plan,profile_id=profile['id'] if profile else None,prompt_needs_review=True)
                data['last_used']=reusable_preferences(record)
            record['job'] = job
            self.folders.write(state)
            return copy.deepcopy(job)

    def update(self, folder, clip, job_id, **fields):
        with LOCK:
            state = self.folders.read(folder)
            record = state.get('foley', {}).get('clips', {}).get(clip, {})
            if record.get('job', {}).get('id') != job_id: raise PlanConflict('This Foley request has been replaced.')
            record['job'].update(fields)
            self.folders.write(state)

    def reconcile(self, folder, clip, active_ids):
        value = self.read(folder, clip); job = value['job']
        if job.get('state') in ACTIVE and job.get('prompt_id') not in active_ids and time.time()-job.get('submitted',job['created']) > 5:
            self.update(folder, clip, job['id'], state='interrupted', progress='Request interrupted or removed from ComfyUI. Your prompt and finished takes are kept; retry when ready.')
        return self.read(folder, clip)

    def retry(self, folder, clip):
        with LOCK:
            value = self.read(folder, clip); job = value['job']
            if job.get('state') not in ('error','stopped','interrupted'): raise ValueError('There is no interrupted Foley request to retry.')
            self.update(folder, clip, job['id'], prompt_id=str(uuid.uuid4()), state='queued', cancel=False,
                        submitted=time.time(), progress='Retry queued; completed audio segments will be reused.')
            return copy.deepcopy(self.folders.read(folder)['foley']['clips'][clip]['job'])

    def stop(self, folder, clip):
        value = self.read(folder, clip); job = value['job']
        if job.get('state') in ACTIVE:
            self.update(folder, clip, job['id'], cancel=True, progress='Stopping after the current step or audio segment…')
        return self.read(folder, clip)

    def media(self, folder, clip, take_id):
        take_id = identifier(take_id)
        record = self.read(folder, clip)
        take = next((t for t in record['takes'] if t['id'] == take_id and t['compatible']), None)
        if take is None: raise ValueError('This soundtrack is missing or belongs to an older source video.')
        return self.directory(folder, clip)/take_id/'audio.flac', take

    def select(self, folder, clip, take_id):
        with LOCK:
            if take_id is not None:
                path, take = self.media(folder, clip, take_id)
                if checksum(path) != take['sha256']: raise ValueError('The soundtrack changed. Generate a new take.')
            state = self.folders.read(folder)
            record = state.setdefault('foley', {}).setdefault('clips', {}).setdefault(clip, {})
            record.update(selected=take_id, selected_at=time.time())
            self.folders.write(state)
        return self.read(folder, clip)

    def delete_take(self, folder, clip, take_id):
        take_id = identifier(take_id)
        directory = self.directory(folder, clip); target = directory/take_id
        if any(path.is_symlink() for path in (directory.parent, directory, target)) or not target.resolve().is_relative_to(self.root.resolve()):
            raise ValueError('Cannot delete a take through a symlink or outside Foley storage.')
        with LOCK:
            state = self.folders.read(folder)
            record = state.get('foley', {}).get('clips', {}).get(clip, {})
            if record.get('job', {}).get('state') in ACTIVE:
                raise PlanConflict('Wait for this clip’s Foley request to finish before deleting a take.')
            take = next((t for t in record.get('takes', []) if t['id'] == take_id), None)
            deleted = record.get('deleted_takes', [])
            if take is None and not any(t['id'] == take_id for t in deleted): raise ValueError('This take does not exist.')
            if take is not None:
                at = time.time()
                record['takes'] = [t for t in record['takes'] if t['id'] != take_id]
                # Keep a removal marker so the next catalog merge cannot restore
                # an older category assignment from a previously uploaded copy.
                record.setdefault('deleted_takes', []).append(dict(id=take_id, source=take['source'], category_paths=[], categories_updated_at=at))
                if record.get('selected') == take_id: record.update(selected=None, selected_at=at)
                if record.get('job', {}).get('id') == take_id: record['job'] = {}
                self.folders.write(state)
            if target.exists(): shutil.rmtree(target)
        return self.read(folder, clip)

    def playback(self, folder, clip, take_id):
        from .foley_media import command
        audio, take = self.media(folder, clip, take_id)
        _, source = self.folders.entry(folder, clip)
        target = audio.with_name('playback.mp4')
        if not target.is_file():
            temporary = audio.with_name(uuid.uuid4().hex+'.mp4')
            try:
                command(['ffmpeg','-v','error','-y','-i',str(source),'-i',str(audio),'-map','0:v:0','-map','1:a:0',
                    '-c:v','copy','-c:a','aac','-b:a','192k','-t',str(take['duration_ms']/1000),'-movflags','+faststart',str(temporary)],lambda:None)
                if source_stamp(source)!=take['source']: raise ValueError('The video changed during preview preparation.')
                temporary.replace(target)
            finally: temporary.unlink(missing_ok=True)
        return target

    def categorize(self, folder, clip, take_id, category, *, remove=False):
        """Add/remove an audio classification without moving media or changing Main."""
        from .civitai_library import category_name
        category = category_name(category)
        if type(remove) is not bool: raise ValueError('Remove must be true or false.')
        with LOCK:
            path, checked = self.media(folder, clip, take_id)
            if checksum(path) != checked['sha256']: raise ValueError('The soundtrack changed. Generate a new take.')
            state = self.folders.read(folder)
            take = next(t for t in state['foley']['clips'][clip]['takes'] if t['id'] == take_id)
            paths = set(take.get('category_paths', []))
            paths.discard(category) if remove else paths.add(category)
            if len(paths) > 100: raise ValueError('A soundtrack can have at most 100 categories.')
            take.update(category_paths=sorted(paths), categories_updated_at=time.time())
            self.folders.write(state)
        return self.read(folder, clip)

    def run(self, folder, clip, job_id, *, prompt_writer=None, generator=None, transcriber=None, interrupt=lambda: None):
        from .foley_media import describe, generate
        with LOCK:
            state = self.folders.read(folder)
            job = copy.deepcopy(state['foley']['clips'][clip]['job'])
        if job['id'] != job_id: raise PlanConflict('This Foley request has been replaced.')
        if job['state'] == 'complete': return self.read(folder, clip)
        def check():
            interrupt()
            state = self.folders.read(folder)
            live = state['foley']['clips'][clip]['job']
            if live['id'] != job_id or live.get('cancel'): raise InterruptedError('Foley request stopped. Previous takes are kept.')
        def progress(message):
            if job['kind']=='auto':
                step={'transcribe':'1/3 · Speech','prompt':'2/3 · Prompt','generate':'3/3 · Audio'}[job['auto_stage']]
                message=f'Auto Foley · {step} · {message}'
            check(); self.update(folder, clip, job_id, progress=message)
        try:
            check()
            _, source = self.folders.entry(folder, clip)
            if source_stamp(source) != job['source']: raise ValueError('The video changed after this request was queued.')
            self.update(folder, clip, job_id, state='running')
            directory = self.directory(folder, clip); directory.mkdir(parents=True, exist_ok=True)
            automatic=job['kind']=='auto'
            if job['kind'] == 'transcribe' or automatic and job['auto_stage']=='transcribe':
                from .foley_speech import automatic_dialogue
                from .speech_store import SpeechStore
                timing=SpeechStore(self.folders.root).extract(folder,clip,source,job,check,progress,transcriber=transcriber)
                if automatic:
                    plan=automatic_dialogue(job,timing)
                    if plan['enabled']:validate_plan(plan,timing,job['source'])
                    job.update(speech_timing=timing,dialogue=plan,auto_stage='prompt')
                with LOCK:
                    check()
                    if source_stamp(source) != job['source']: raise ValueError('The video changed during speech extraction.')
                    state=self.folders.read(folder); record=state['foley']['clips'][clip]
                    record['speech_timing']=timing
                    if automatic:
                        record['dialogue']=job['dialogue']
                        record['job'].update(speech_timing=timing,dialogue=job['dialogue'],auto_stage='prompt',progress='Auto Foley · 2/3 · Generating prompt…')
                    else:
                        record['job'].update(state='complete',progress=f'Original speech ready · {len(timing["words"])} words · {len(timing["lines"])} lines. '+timing.get('note',''))
                    self.folders.write(state)
            if job['kind'] == 'prompt' or automatic and job['auto_stage']=='prompt':
                check()
                prompt = (prompt_writer(source, directory/'cache', job, check, progress) if prompt_writer else
                          describe(source, directory/'cache', job, check, progress, library_root=self.folders.root))
                if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 16000: raise ValueError('vLLM returned an empty or oversized prompt.')
                prompt = with_voice_reference(prompt.strip(), job.get('mode', 'foley'), job['settings'])
                with LOCK:
                    check()
                    if source_stamp(source) != job['source']: raise ValueError('The source video changed while generating the prompt.')
                    state = self.folders.read(folder); record = state['foley']['clips'][clip]
                    record.update(prompt=prompt.strip(), prompt_source=job['source'], prompt_needs_review=False,
                                  prompt_research=job.get('prompt_research'),
                                  prompt_context=prompt_context(job.get('mode', 'foley'), job.get('speech', ''), job.get('dialogue')))
                    if automatic:
                        job.update(prompt=prompt.strip(),auto_stage='generate')
                        record['job'].update(prompt=job['prompt'],auto_stage='generate',progress='Auto Foley · 3/3 · Generating audio…')
                    else:record['job'].update(state='complete', progress='Prompt ready. Edit it or generate audio.')
                    self.folders.write(state)
            if job['kind']=='generate' or automatic and job['auto_stage']=='generate':
                check()
                target = directory/job_id; target.mkdir(exist_ok=True)
                manifest = target/'take.json'
                if manifest.is_file():
                    take = json.loads(manifest.read_text())
                    if checksum(target/'audio.flac') != take['sha256']: raise ValueError('Saved audio is damaged. Start a new request.')
                else:
                    if job.get('mode', 'foley') != 'foley' and job['settings'].get('voice_reference') in ('random', 'selected'):
                        library = self.voice_library()
                        if not job.get('voice'):
                            progress('Choosing a voice from the private library…')
                            job['voice'] = library.selected(job['settings'].get('voice_id')) if job['settings']['voice_reference'] == 'selected' else library.choose(job_id)
                            check(); self.update(folder, clip, job_id, voice=job['voice'])
                        progress('Preparing voice reference: '+job['voice']['name'])
                        # Only the descriptor is durable. The local path and HF
                        # credential never enter saved settings, takes or exports.
                        job['voice_path'] = str(library.audio(job['voice'], check))
                    details = (generator or generate)(source, directory/'cache', target, job, check, progress)
                    check()
                    take_settings = {k: job['settings'].get(k, DEFAULTS[k]) for k in ('model','clip','video_vae','audio_vae','steps','seed','megapixels','lora','lora_strength','kitchen_attention')}
                    # Requests queued before this control existed used 8-second
                    # windows; retries must retain their cached segment timing.
                    take_settings['segment_seconds'] = job['settings'].get('segment_seconds', 8.0)
                    take_settings['voice_reference'] = job['settings'].get('voice_reference', 'none')
                    take = dict(id=job_id, source=job['source'], created=time.time(), prompt=job['prompt'], mode=job.get('mode', 'foley'),
                        settings=take_settings,
                        sha256=checksum(target/'audio.flac'), **details)
                    if job.get('voice'): take['voice'] = job['voice']
                    atomic_json(manifest, take)
                with LOCK:
                    check()
                    if source_stamp(source) != job['source']: raise ValueError('The video changed during audio generation.')
                    state = self.folders.read(folder); record = state['foley']['clips'][clip]
                    takes = record.setdefault('takes', [])
                    if not any(t['id'] == job_id for t in takes): takes.append(take)
                    record['job'].update(state='complete', progress=MODES[job.get('mode', 'foley')]['label']+' ready to preview. Select this take to use it.')
                    self.folders.write(state)
        except BaseException as error:
            self.update(folder, clip, job_id, state='stopped' if isinstance(error, InterruptedError) or job.get('cancel') else 'error', progress=str(error)[:700] or 'Generation interrupted.')
            raise
        return self.read(folder, clip)


def export_audio(store_root, state, clip, video_key, source, *, take_id=None):
    """Publish only explicitly selected, verified audio, never a local source path."""
    record = state.get('foley', {}).get('clips', {}).get(clip, {})
    take = next((t for t in record.get('takes', []) if t['id'] == (take_id or record.get('selected'))), None)
    if not take or take['source'] != {k: source[k] for k in ('size','mtime_ns')}: return None, {}
    path = FoleyStore(store_root).directory(state['folder'], clip)/identifier(take['id'])/'audio.flac'
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != take['sha256']: raise ValueError('Selected Foley audio changed.')
    name = f'audio/{video_key[:2]}/{video_key}/{take["sha256"]}.flac'
    return dict(path=name, sha256=take['sha256'], duration_ms=take['duration_ms'], sample_rate=take['sample_rate'], mode=take.get('mode', 'foley'),
                channels=2, selected_at=record.get('selected_at', 0), source='h3_generated', prompt=take['prompt'],
                settings=take['settings']), {name: content}


def export_classifications(store_root, state, clip, video_key, source, *, category=None):
    """Each soundtrack references the same video key and script variants."""
    variants, files, errors = [], {}, []
    stamp = {k: source[k] for k in ('size', 'mtime_ns')}
    record = state.get('foley', {}).get('clips', {}).get(clip, {})
    for take in [*record.get('takes', []), *record.get('deleted_takes', [])]:
        if take.get('source') != stamp or 'categories_updated_at' not in take: continue
        paths = [p for p in take.get('category_paths', []) if category is None or p.split('/')[0] == category]
        if category is not None and not paths: continue
        descriptor = dict(id=take['id'], category_paths=paths, categories_updated_at=take['categories_updated_at'])
        # Keep a removal marker when the last classification was removed, so
        # another linked copy cannot resurrect an older association.
        if paths:
            try:
                audio, contents = export_audio(store_root, state, clip, video_key, source, take_id=take['id'])
                descriptor.update(audio); files.update(contents)
            except (ValueError, OSError, KeyError):
                errors.append('classified Foley unavailable'); continue
        variants.append(descriptor)
    return variants, files, errors
