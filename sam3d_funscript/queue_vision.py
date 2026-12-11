"""Bounded vision lookahead for downloaded clips in the native processing queue."""
from pathlib import Path

from .automatic import prepare_automatic
from .image_scene import analyze_scene
from .image_target import vision_options
from .processing_timeline import normalize_plan
from .reference import source_info
from .scene_cuts import detect_cuts
from .vllm_client import CompletionSession, Unavailable, tracking_options
from .tracking_context import TrackingContext


def prefetch_scenes(folders, folder, entries, sensitivity, interrupt, progress, max_scenes=8):
    """Cache up to eight shots from four local clips, without editing their plans."""
    state = folders.read(folder)
    options = tracking_options(vision_options(state.get('foley', {}).get('settings', {})))
    contexts = TrackingContext(folders.root, folder, state)
    count = 0
    cancelled = False

    def check():
        nonlocal cancelled
        try: interrupt()
        except BaseException:
            cancelled = True
            raise

    with CompletionSession(options, check, progress) as request:
        for index, entry in enumerate(entries[:4]):
            if entry['status'] in ('approved', 'ignored') or count >= max_scenes: continue
            check()
            try:
                info = source_info(Path(state['root'])/entry['name'])
                saved = folders.plans.read(entry['timeline']) or {}
                cuts = saved.get('scene_cuts')
                if not cuts or cuts.get('source_id') != info['source_id']:
                    preset = folders.clip_preset(folder, entry) or {}
                    cuts = detect_cuts(info, folders.root/'cut_cache', preset.get('cut_sensitivity', sensitivity), True, interrupt=check)
                plan = normalize_plan(saved.get('plan', {}), info)
                plan, _ = prepare_automatic(info, plan, cuts, folders.plans.directory(entry['timeline']),
                    replace_default=not saved.get('report') and (saved.get('editor_only') or not saved.get('project_path')),
                    method='cotracker', vision_fallback=True, interrupt=check)
                context = contexts.for_clip(entry, info['source'])
                fresh = False
                for region in plan['tracking']:
                    auto = region.get('automatic', {})
                    if not region['enabled'] or region['locked'] or auto.get('method') != 'cotracker' or not auto.get('suggest'): continue
                    if count >= max_scenes: break
                    check(); progress(f'Preparing CoTracker scenes · clip {index+1}/{min(4,len(entries))} · {region["name"]}')
                    result = analyze_scene(info, region, folders.plans.directory(entry['timeline']), context, options,
                        check=check, progress=progress, request=request)
                    fresh |= not result['cached']
                    count += 1
                # Consume a prepared group before extending lookahead. Sliding
                # forward one clip each time would wake vLLM for just one new clip.
                if index == 0 and not fresh: break
            except (OSError, ValueError, Unavailable) as error:
                if cancelled: raise
                check(); progress('Scene preparation deferred: '+str(error))
                if index == 0: break
    return count
