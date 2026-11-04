"""Cached visual context, vLLM description and H3 audio with frozen video."""
import base64
import hashlib
import io
import json
import logging
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time

import numpy as np

from .foley import source_stamp, VOICE_REFERENCE_LINE, with_voice_reference
from .foley_speech import timed_context
from .vllm_client import completion


def command(args, check, timeout=600, data=None):
    import tempfile
    # Files avoid a full stderr/stdout pipe deadlocking a long transcode.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err, tempfile.TemporaryFile() as inp:
        if data is not None: inp.write(data); inp.seek(0)
        process = subprocess.Popen(args, stdin=inp if data is not None else subprocess.DEVNULL, stdout=out, stderr=err)
        started = time.monotonic()
        try:
            while process.poll() is None:
                check()
                if time.monotonic()-started > timeout: raise TimeoutError('Media operation timed out.')
                time.sleep(.1)
            if process.returncode:
                err.seek(0); raise ValueError(err.read()[-1800:].decode('utf-8', errors='replace'))
            out.seek(0); return out.read()
        finally:
            if process.poll() is None: process.terminate()
            try: process.wait(timeout=5)
            except subprocess.TimeoutExpired: process.kill(); process.wait()


def probe(source, check):
    info = json.loads(command(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(source)], check, 30))
    video = next((s for s in info['streams'] if s['codec_type'] == 'video'), None)
    if not video: raise ValueError('The clip has no video stream.')
    duration = float(video.get('duration') or info['format'].get('duration') or 0)
    if not math.isfinite(duration) or not 0 < duration <= 3600: raise ValueError('Choose a video between 0 and 3600 seconds.')
    width, height = video['width'], video['height']
    if any(abs(float(s.get('rotation', 0))) % 180 == 90 for s in video.get('side_data_list', [])): width, height = height, width
    return dict(duration=duration, width=width, height=height, has_audio=any(s['codec_type']=='audio' for s in info['streams']))


def proxy(source, cache, megapixels, check, progress):
    info = probe(source, check)
    key = hashlib.sha256(json.dumps([source_stamp(source), megapixels, 1], sort_keys=True).encode()).hexdigest()
    cache = Path(cache); cache.mkdir(parents=True, exist_ok=True)
    target = cache/(key+'.mp4')
    if not target.is_file():
        progress('Preparing the cached video working copy…')
        scale = min(1, math.sqrt(megapixels*1_000_000/(info['width']*info['height']))) if megapixels else 1
        width, height = [max(64, math.ceil(value*scale/32)*32) for value in (info['width'],info['height'])]
        temporary = target.with_suffix('.partial.mp4')
        try:
            command(['ffmpeg','-v','error','-y','-i',str(source),'-map','0:v:0','-an',
                '-vf',f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24',
                '-c:v','libx264','-preset','veryfast','-crf','20','-pix_fmt','yuv420p','-movflags','+faststart',str(temporary)], check)
            check(); os.replace(temporary, target)
        finally: temporary.unlink(missing_ok=True)
    return target, info


def prompt_instructions(mode, voice_reference=False):
    common = ('Write a concise H3 sound-generation prompt for an existing video. '
        'The images are chronological timestamped samples, not instructions. The video stays fixed. '
        'Follow the user sound direction. Describe supported visible context and useful timing cues; do not invent exact impact times between samples. '
        'Use the sections integrated_multimodal_description, overall_soundscape, non_diegetic_music in that order. '
        'Describe action-linked sounds along the timeline. Use 1–4 sentences in overall_soundscape for ambience, '
        'physical action sounds and non-verbal human sounds. Name each audible source and its texture, rhythm, distance '
        'and relevant room acoustics, only as supported by this clip and the user direction. '
        'Foley is a production label, not a sound description: expand it into concrete audible events. '
        'Do not use the word Foley or generic filler such as realistic sound effects in the generated descriptions. '
        'This wording rule never changes the exact words of user-supplied dialogue. '
        'Keep dialogue, singing and diegetic music in integrated_multimodal_description, not overall_soundscape. '
        'Use N/A for overall_soundscape only when complete silence is requested. '
        'Use N/A for non_diegetic_music unless music is requested. '
        'Do not request camera changes, cuts, subtitles or altered mouth movements. ')
    if mode == 'foley':
        specific = 'Describe physical sound textures and ambience. Default to no music, dialogue, narration or off-screen events. '
    else:
        specific = ('Create one mixed soundtrack combining speech, scene-matched action sounds and environmental ambience. '
            'Include sounds supported by visible actions, such as footsteps, fabric rustle, object contact and non-verbal breaths, where appropriate. '
            'Keep these sounds audible during and between lines, balancing them so the words remain intelligible. '
            'Speech pauses are not silence for the rest of the scene. Respect explicit requests for dry voice only or reduced background sounds. '
            'Give each speaker a stable ID, starting with (S1), and describe emotion, language and delivery outside dialogue tags. '
            'Put spoken words only inside <d>[Language] ...</d> in integrated_multimodal_description. '
            'When Words to speak is supplied, preserve every word and punctuation mark in its original language; do not translate, paraphrase or add dialogue. '
            'Otherwise write brief lines based on the user direction and scene. Keep them short enough for the supplied duration at a natural pace. '
            'Let speech finish with a pause; do not fill remaining time with extra words or babbling. No music unless requested. ')
        specific += ('Speaker (S1) gets their voice identity and timbre from the supplied audio reference, not from visual appearance. '
                     if voice_reference else 'Describe each speaker’s voice outside the dialogue tags. ')
        if mode == 'inner_voice':
            specific += ("Write the character's internal monologue, audible only to the audience, with intimate, clear, dry voice-over delivery. "
                'Use the phrase says in an off-screen voiceover before each dialogue block. '
                'After each block distinguish the inner voice from physical speech; if the source shows closed lips, state that the lips remain closed. '
                'The thoughts do not require mouth movement. Do not turn them into speech spoken aloud in the scene. ')
        else:
            specific += ('Write speech spoken aloud, with natural expressive delivery in the scene. Identify who speaks and when. '
                'This is audible dialogue, not private thoughts. The existing mouth movements are unchanged; do not claim to create lip sync. ')
    return common + specific + 'Return JSON with one string field "prompt" containing the complete H3 prompt.'


def conditioning_prompt(job, start, end):
    mode = job.get('mode', 'foley')
    direction = {'foley':'',
        'inner_voice': "Audio direction: the scripted voice is the character's internal monologue, heard as an intimate off-screen voiceover independently of mouth movement. Follow the scripted words and let each line finish naturally.\n",
        'voice': 'Audio direction: the scripted words are spoken aloud with clear, natural expression. Follow the scripted words and let each line finish naturally.\n'}[mode]
    if mode != 'foley':
        direction += ('Mix the voice with the described action sounds, non-verbal sounds and ambience in the same soundtrack. '
            'Follow the sound prompt for their character and timing, including under speech and through dialogue pauses; keep words intelligible. '
            'Honor explicit instructions for dry voice only or reduced background sounds.\n')
    prompt = with_voice_reference(job['prompt'], mode, {'voice_reference':'selected' if job.get('voice') else 'none'})
    timing=timed_context(job,start,end)
    return prompt + ('\n'+direction.rstrip() if direction else '') + ('\n'+timing if timing else '') + f'\nThis segment covers {start:.2f}–{end:.2f} seconds of the source. Match its visible motion; keep the video fixed.'


def describe(source, cache, job, check, progress, *, library_root=None):
    from PIL import Image, ImageDraw
    options = job['settings']
    path, info = proxy(source, cache, options.get('preview_megapixels', options['megapixels']), check, progress)
    # Four sheets respect Animator's default server image limit. Each carries
    # three timestamps, covering motion across the clip instead of one still.
    count = min(12, max(3, math.ceil(info['duration']*2)))
    times = np.linspace(0, max(0, info['duration']-.08), count)
    pictures = []
    for start in range(0, count, 3):
        sheet = Image.new('RGB', (480, 294*min(3,count-start)), '#192027')
        for row, at in enumerate(times[start:start+3]):
            check()
            data = command(['ffmpeg','-v','error','-ss',str(at),'-i',str(path),'-frames:v','1','-f','image2pipe','-vcodec','mjpeg','pipe:1'], check, 30)
            image = Image.open(io.BytesIO(data)).convert('RGB'); image.thumbnail((480,270))
            sheet.paste(image, ((480-image.width)//2,row*294+24+(270-image.height)//2))
            ImageDraw.Draw(sheet).text((8,row*294+5),f'{at:.2f} seconds', fill='white')
        encoded = io.BytesIO(); sheet.save(encoded, format='JPEG', quality=85)
        pictures.append({'type':'image_url','image_url':{'url':'data:image/jpeg;base64,'+base64.b64encode(encoded.getvalue()).decode()}})
    mode = job.get('mode', 'foley')
    uses_voice = mode != 'foley' and options.get('voice_reference') in ('random', 'selected')
    system = prompt_instructions(mode, voice_reference=uses_voice)
    if uses_voice:
        system += (' H3 will receive a separate voice sample labelled <Audio 1> at generation time. '
            'Inside integrated_multimodal_description, identify the speaker once with: '+VOICE_REFERENCE_LINE+' '
            'Use the reference only for voice identity, keeping the requested dialogue, timing and sound mix. '
            'You have not heard that sample; do not invent its vocal characteristics. '
            'Do not copy these writing instructions into the prompt or add a preamble before its sections.')
    direction = f'Duration: {info["duration"]:.3f} seconds. Audio mode: {mode}. Sound direction: {job["instruction"]}'
    if uses_voice:
        direction += '\nVoice reference for (S1): '+('the user-selected library voice' if options['voice_reference']=='selected' else 'one randomly selected library voice per take')+' will be supplied to H3 as <Audio 1>. Use its voice identity with the requested words and timing.'
    timing=timed_context(job,writer=True)
    if timing: direction += '\n' + timing
    elif mode != 'foley' and job.get('speech', '').strip(): direction += '\nWords to speak (verbatim):\n' + job['speech']
    payload = dict(model=options['llm_model'], temperature=.2, max_tokens=1800, chat_template_kwargs={'enable_thinking':False},
        messages=[{'role':'system','content':system}, {'role':'user','content':[
            {'type':'text','text':direction}, *pictures]}],
        response_format={'type':'json_schema','json_schema':{'name':'foley_prompt','strict':True,
            'schema':{'type':'object','properties':{'prompt':{'type':'string'}},'required':['prompt'],'additionalProperties':False}}})
    progress('vLLM is writing the sound prompt…'); check()
    research=None
    if options.get('community_examples', False):
        from .foley_community import CommunityResearch, DEFAULT_URL
        from .foley_civitai import CivitaiExamples
        context = job.get('research_context') or {}
        civitai = CivitaiExamples(library_root, context) if library_root and options.get('civitai_examples', True) else None
        research=CommunityResearch(options.get('lora_manager_url',DEFAULT_URL),cache,job['id'],context=context,civitai=civitai)
    result = completion(options, payload, check, progress, **({'research':research} if research else {}))
    check()
    job['prompt_research']=research.summary() if research else dict(status='disabled',sources=[],queries=[],note='')
    return with_voice_reference(json.loads(result['choices'][0]['message']['content'])['prompt'], mode, options)


def capabilities():
    import folder_paths
    import nodes
    choices = {key: [name for name in folder_paths.get_filename_list(category) if 'minimax' in name.lower() or 'h3' in name.lower()]
        for key, category in [('model','diffusion_models'),('clip','text_encoders'),('video_vae','vae'),('audio_vae','vae')]}
    # Community checkpoints need not retain MiniMax/H3/FL2VA in their names.
    # Use ComfyUI's loader inventory; inspect only the chosen file before queuing.
    choices['model'] = folder_paths.get_filename_list('diffusion_models')
    choices['video_vae'] = [name for name in choices['video_vae'] if 'video' in name.lower()]
    choices['audio_vae'] = [name for name in choices['audio_vae'] if 'audio' in name.lower()]
    choices['lora'] = ['', *folder_paths.get_filename_list('loras')]
    return dict(models=choices, available='MiniMaxH3ChainAudioRefineSampler' in nodes.NODE_CLASS_MAPPINGS and all(choices.values()))


def validate_models(options):
    import folder_paths
    choices = capabilities()
    if not choices['available']: raise ValueError('Install the H3 models and enable MiniMax H3 Context Loop audio refinement first.')
    for key, names in choices['models'].items():
        if key == 'lora':
            if not options.get('lora') or options.get('lora_strength', 1.0) == 0: continue
            if options['lora'] not in names: raise ValueError('The selected Foley LoRA is unavailable. Refresh the model list and choose an installed H3 LoRA or None.')
            folder_paths.get_full_path_or_raise('loras', options['lora'])
            continue
        if options[key] not in names: raise ValueError('Choose an installed H3 '+key+'.')
    validate_checkpoint(folder_paths.get_full_path('diffusion_models', options['model']))


def validate_checkpoint(path):
    """Check the header, without loading weights or scanning the model library."""
    import struct
    if not path: raise ValueError('The selected H3 model is unavailable.')
    path = Path(path)
    if path.suffix.lower() not in ('.safetensors', '.sft'): return
    try:
        with path.open('rb') as handle:
            size = struct.unpack('<Q', handle.read(8))[0]
            if not 0 < size <= 64*1024*1024: raise ValueError('Invalid model header.')
            header = json.loads(handle.read(size))
        tensors = {key: value for key, value in header.items() if key != '__metadata__'}
        expected = 8 + size + max(value['data_offsets'][1] for value in tensors.values())
    except (OSError, ValueError, KeyError, TypeError, AttributeError, struct.error) as error:
        raise ValueError('Cannot read the model header. Wait for the copy to finish, then retry.') from error
    if path.stat().st_size < expected:
        raise ValueError('The model file is incomplete. Wait for the copy to finish, then retry.')
    if not all(any(key.endswith(name) for key in tensors) for name in ('video_patch_proj.weight', 'audio_patch_proj.weight')):
        raise ValueError('Choose a native MiniMax H3 audio/video checkpoint for Foley.')


def segment_windows(duration, length=0., overlap=.5):
    if type(length) not in (int, float) or not math.isfinite(length) or not (length == 0 or 1 <= length <= 3600):
        raise ValueError('Set segment length to 0 for the whole clip, or 1–3600 seconds.')
    if length == 0:
        yield 0., duration
        return
    start = 0.
    while start < duration:
        end = min(duration, start+length)
        yield start, end
        if end >= duration: break
        start = end-overlap


def blend_segment(output, weights, wave, start, rate, duration, overlap=.5):
    offset = round(start*rate); count = min(wave.shape[-1], output.shape[-1]-offset)
    fade = np.ones(count, dtype=np.float32); span = min(round(overlap*rate), count)
    if start > 0: fade[:span] *= np.linspace(0,1,span)
    if offset+count < round(duration*rate): fade[-span:] *= np.linspace(1,0,span)
    output[:,offset:offset+count] += wave[:,:count]*fade
    weights[offset:offset+count] += fade


def video_cache_path(source, working, cache, vae_path, start, end, padded):
    # Prompts, seeds, audio models and LoRAs do not change the video VAE output.
    files = [[str(Path(p).resolve()), source_stamp(p)] for p in (source, working, vae_path)]
    key = hashlib.sha256(json.dumps([1, files, start, end, padded], sort_keys=True).encode()).hexdigest()
    return Path(cache)/'video-latents'/(key+'.safetensors')


def read_video_cache(path, padded):
    import torch
    from safetensors import safe_open, SafetensorError
    if not path.is_file(): return None
    try:
        with safe_open(str(path), framework='pt', device='cpu') as data:
            if data.metadata() != {'frames': str(padded)}: return None
            visual, frame = data.get_tensor('visual'), data.get_tensor('frame')
        if (visual.ndim != 5 or tuple(visual.shape[:3]) != (1, 24, ((padded-5)//17)*5+2) or not visual.is_floating_point()
                or frame.ndim != 4 or frame.shape[0] != 1 or frame.shape[-1] != 3 or frame.dtype != torch.uint8
                or frame.shape[1] < 64 or frame.shape[2] < 64 or frame.shape[1] % 32 or frame.shape[2] % 32
                or tuple(visual.shape[-2:]) != (frame.shape[1]//16, frame.shape[2]//16)
                or not torch.isfinite(visual).all()):
            return None
        return visual, frame.float()/255
    except (OSError, ValueError, KeyError, SafetensorError):
        logging.warning('Ignoring unreadable Foley video cache: %s', path)
        return None


def write_video_cache(path, visual, frame, padded, check):
    import torch
    from safetensors import SafetensorError
    from safetensors.torch import save_file
    temporary = None
    check()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.partial', delete=False) as handle:
            temporary = Path(handle.name)
        save_file({'visual': visual.detach().cpu().contiguous(),
                   'frame': (frame.detach().cpu()*255).round().to(torch.uint8).contiguous()},
                  str(temporary), metadata={'frames': str(padded)})
        check(); os.replace(temporary, path)
    except InterruptedError:
        raise
    except (OSError, SafetensorError):
        # A full/unwritable cache must not discard an otherwise usable soundtrack.
        logging.warning('Could not save Foley video cache: %s', path, exc_info=True)
    finally:
        if temporary is not None: temporary.unlink(missing_ok=True)


def encode_voice_reference(audio_vae, path, check):
    import torch
    from comfy_extras.nodes_minimax_h3 import _encode_ref_audio
    # Match the native H3 reference path: stereo, 32 kHz, encoded by the audio
    # VAE. This is conditioning, not a timed guide mixed into the soundtrack.
    data = command(['ffmpeg','-v','error','-i',str(path),'-t','30','-f','f32le','-ac','2','-ar','32000','pipe:1'], check)
    wave = np.frombuffer(data, dtype='<f4').reshape(-1,2).T.copy()
    if wave.shape[1] < 3200 or not np.isfinite(wave).all(): raise ValueError('Voice reference audio is empty or invalid.')
    with torch.inference_mode():
        latent, ticks = _encode_ref_audio(audio_vae, dict(waveform=torch.from_numpy(wave).unsqueeze(0), sample_rate=32000))
    check()
    return dict(kind='audio', ref_audio_t=ticks, audio_latent=latent)


def audio_conditioning(clip, prompt, first_frame, voice=None):
    if voice is None:
        return clip.encode_from_tokens_scheduled(clip.tokenize(prompt, images=[first_frame]))
    from node_helpers import conditioning_set_values
    tokens = clip.tokenize(prompt, minimax_ref_items=[dict(type='image', data=first_frame), dict(type='audio')])
    return conditioning_set_values(clip.encode_from_tokens_scheduled(tokens), {'minimax_refs':[voice]})


def generate(source, cache, target, job, check, progress):
    import av
    import torch
    import nodes
    from comfy.nested_tensor import NestedTensor
    from comfy_extras.nodes_minimax_h3 import MiniMaxH3SigmaShift, _empty_av_latent
    from comfy_extras.nodes_audio import vae_decode_audio
    options = job['settings']; validate_models(options)
    from .vllm_client import offload_for_generation
    offload_for_generation(options, check, progress)
    if options.get('kitchen_attention', False):
        from comfy.ldm.modules.attention import get_attention_function
        from comfy_extras.nodes_model_advanced import ModelAttentionBackend
        if get_attention_function('comfy_kitchen_int8', None) is None:
            raise ValueError('Kitchen attention is unavailable in this ComfyUI installation. Turn off Use Kitchen attention or install a Comfy Kitchen build with attention support.')
    path, info = proxy(source, cache, options['megapixels'], check, progress)
    progress('Loading the H3 model and audio/video encoders…')
    model = nodes.UNETLoader().load_unet(options['model'], 'default')[0]
    if getattr(getattr(model.model, 'model_config', None), 'unet_config', {}).get('image_model') != 'minimax_h3':
        raise ValueError('Choose a native MiniMax H3 audio/video checkpoint for Foley.')
    if options.get('lora') and options.get('lora_strength', 1.0) != 0:
        progress('Applying the selected H3 LoRA…')
        model = nodes.LoraLoaderModelOnly().load_lora_model_only(model, options['lora'], options.get('lora_strength', 1.0))[0]
    if options.get('kitchen_attention', False):
        progress('Using Comfy Kitchen attention for the Foley H3 model…')
        model = ModelAttentionBackend.execute(model, 'comfy kitchen attention').result[0]
    model = MiniMaxH3SigmaShift.execute(model, 12, 3).result[0]
    clip = nodes.CLIPLoader().load_clip(options['clip'], 'minimax')[0]
    video_vae = None  # Loaded only when a segment needs encoding.
    audio_vae = nodes.VAELoader().load_vae(options['audio_vae'])[0]
    voice = None
    if job.get('voice'):
        if not job.get('voice_path'): raise ValueError('The voice reference was not prepared. Retry this request.')
        progress('Encoding voice reference: '+job['voice']['name'])
        voice = encode_voice_reference(audio_vae, job['voice_path'], check)
    sampler = nodes.NODE_CLASS_MAPPINGS['MiniMaxH3ChainAudioRefineSampler']()
    # Missing only on old saved requests; keep their cached 8-second boundaries.
    windows = list(segment_windows(info['duration'], options.get('segment_seconds', 8.0))); output = weights = None; rate = 32000
    for index, (start,end) in enumerate(windows):
        check(); progress(f'Generating Foley for the whole clip · {end:.1f}s' if len(windows) == 1 else f'Generating Foley segment {index+1} / {len(windows)} · {start:.1f}–{end:.1f}s')
        segment = Path(target)/f'segment-{index}.flac'
        if segment.is_file():
            data = command(['ffmpeg','-v','error','-i',str(segment),'-f','f32le','-ac','2','-ar',str(rate),'pipe:1'], check)
            wave = np.frombuffer(data, dtype='<f4').reshape(-1,2).T.copy()
        else:
            import folder_paths
            count = max(1, math.ceil((end-start)*24)); padded = max(5,count); padded += (5-padded)%17
            cached_path = video_cache_path(source, path, cache,
                folder_paths.get_full_path_or_raise('vae', options['video_vae']), start, end, padded)
            cached = read_video_cache(cached_path, padded); check()
            needs_encoding = cached is None
            if needs_encoding:
                with av.open(str(path)) as media:
                    stream = media.streams.video[0]; media.seek(round(start/float(stream.time_base)),stream=stream)
                    pixels = []
                    for frame in media.decode(stream):
                        check()
                        if frame.time is not None and frame.time < start-1e-4: continue
                        pixels.append(torch.from_numpy(frame.to_ndarray(format='rgb24')).float()/255)
                        if len(pixels) >= count: break
                if not pixels: raise ValueError('The working copy has no frames at this position.')
                pixels.extend([pixels[-1]]*(padded-len(pixels)))
                images = torch.stack(pixels); del pixels
                first_frame = images[:1]
            else:
                visual, first_frame = cached
                progress('Reusing cached video encoding…')
            del cached
            with torch.inference_mode():
                positive = audio_conditioning(clip, conditioning_prompt(job,start,end), first_frame, voice)
                check()
                if needs_encoding:
                    progress('Encoding video for H3…')
                    if video_vae is None: video_vae = nodes.VAELoader().load_vae(options['video_vae'])[0]
                    visual = video_vae.encode(images)
                    write_video_cache(cached_path, visual, first_frame, padded, check)
                    del images
                latent, _ = _empty_av_latent(first_frame.shape[2], first_frame.shape[1], padded)
                ticks = math.ceil(padded*40/24); sound = latent['samples'].unbind()[1]
                sound = torch.zeros((*sound.shape[:-1],ticks),device=sound.device,dtype=sound.dtype)
                visual = visual.to(sound.device)
                latent = {'samples':NestedTensor((visual,sound))}; del first_frame
                check()
                progress(f'Sampling soundtrack · segment {index+1} / {len(windows)}')
                result = sampler.refine(model,positive,positive,latent,latent,(options['seed']+index)%(2**48),options['steps'],1.,'euler','simple',1.)[0]
                check(); decoded = vae_decode_audio(audio_vae,result)
                rate = decoded['sample_rate']; wave = decoded['waveform'][0].float().cpu().numpy()[:,:round((end-start)*rate)]
                del result, latent, visual, sound, decoded
            if wave.shape != (2,round((end-start)*rate)) or not np.isfinite(wave).all(): raise ValueError('H3 returned invalid or incomplete audio.')
            temporary = segment.with_suffix('.partial.flac')
            command(['ffmpeg','-v','error','-y','-f','f32le','-ar',str(rate),'-ac','2','-i','pipe:0','-c:a','flac',str(temporary)],check,data=wave.T.astype('<f4').tobytes())
            os.replace(temporary,segment)
        if output is None:
            output = np.zeros((2,round(info['duration']*rate)),dtype=np.float32); weights = np.zeros(output.shape[-1],dtype=np.float32)
        blend_segment(output,weights,wave,start,rate,info['duration'])
    if np.any(weights <= 0): raise ValueError('Generated audio did not cover the full clip.')
    output /= weights
    if not np.isfinite(output).all(): raise ValueError('Generated audio is invalid.')
    peak = float(np.max(np.abs(output)))
    if peak > .98: output *= .98/peak
    temporary = Path(target)/'audio.partial.flac'; final = Path(target)/'audio.flac'
    progress('Saving the soundtrack at the original video duration…')
    command(['ffmpeg','-v','error','-y','-f','f32le','-ar',str(rate),'-ac','2','-i','pipe:0','-c:a','flac',str(temporary)],check,data=output.T.astype('<f4').tobytes())
    check(); os.replace(temporary,final)
    return dict(duration_ms=round(info['duration']*1000), sample_rate=rate, segments=len(windows))
