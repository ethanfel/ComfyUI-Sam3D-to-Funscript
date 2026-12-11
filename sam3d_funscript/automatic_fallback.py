"""Recover weak automatic shots without replacing their saved SAM3D candidates."""
from contextlib import ExitStack
from copy import deepcopy
import json
from pathlib import Path

import numpy as np

from .candidate_quality import VERSION as SCORE_VERSION, candidate_score, curve_features, motion_quality
from .image_motion import normalize_motion, track_motion, motion_project, CURVE_VERSION
from .image_scene import analyze_scene, VERSION as SCENE_VERSION
from .reference import atomic_json, digest
from .reference_tracker import resolve_checkpoint
from .video import fingerprint
from .vllm_client import CompletionSession, Unavailable

VERSION = 1
NO_PERSON = 'No reliable person box; draw a crop and enable this scene'


def pose_unavailable(region):
    auto = region.get('automatic', {})
    return not auto.get('people') and NO_PERSON in auto.get('review', [])


def direct_tracking(region):
    return region.get('automatic', {}).get('method') == 'cotracker'


def needs_pose(region):
    return not direct_tracking(region) and not (region.get('automatic', {}).get('vision_fallback') and pose_unavailable(region))


def clean_candidate(candidate):
    return bool(candidate['inside_fraction'] >= .8 and candidate['jump_fraction'] <= .03 and
                candidate['score'] >= .55 and candidate['curve_features']['stroke_strength'] >= .2)


def image_candidate_review(project):
    times = np.asarray(project['times_ms']); valid = np.asarray(project['valid'], bool)
    segments = np.asarray(project['segments']); processed = np.asarray(project['processed'], float)
    coverage = project['metadata']['image_motion']['tracked_fraction']
    jumps, variation = motion_quality(processed, times, valid, segments)
    features = curve_features(project['scripts']['L0']['actions'], times, valid, segments)
    values = processed[valid, 0]
    movement = float(np.ptp(values)) if len(values) else 0.
    reliability = max(0., coverage*.75+min(1., variation/.04)*.15+min(1., movement/.04)*.1-jumps*2)
    score = float(candidate_score(reliability, features, coverage, jumps))
    tracked = bool(coverage >= .85 and jumps <= .03 and movement >= .005)
    repeated = bool(features['stroke_strength'] >= .2 and score >= .5)
    usable = tracked and (direct_tracking(project['metadata']['processing_region']) or repeated)
    review = ['Vision-guided relative image motion; confirm landmarks and timing.']
    if not usable:
        review.append('Fallback tracking lacks enough reliable, repeated movement to replace SAM3D.')
    elif not repeated:
        review.append('Little repeated movement; the measured curve is retained for review.')
    return dict(score=score if usable else 0., measured_score=score, eligible=usable, score_version=SCORE_VERSION,
        curve_features=features, tracking_score=round(reliability, 4), jump_fraction=jumps, inside_fraction=coverage,
        review=review, person=0, anchor='image_motion', suggested=False)


def apply_fallbacks(info, plan, root, projects, report, state, checkpoint, operation, use_cache,
                    context_loader, emit, interrupt):
    """Analyze eligible shots together, release vLLM, then run their trackers."""
    root = Path(root); saved = state.setdefault('vision_fallbacks', {})
    rows = {row['id']: row for row in report['regions']}
    pending = []; context_options = None; request = None
    cancelled = False

    def check():
        nonlocal cancelled
        if interrupt:
            try: interrupt()
            except BaseException:
                cancelled = True
                raise

    def failure(row, error):
        if cancelled: raise error
        check()
        row['vision_fallback'] = dict(status='error', reason=str(error))
        row.setdefault('review', []).append('Automatic point tracking unavailable: '+str(error))

    # This lease covers visual annotation only. Even a failed/cancelled request
    # must finish its release before any CoTracker operation can start.
    with ExitStack() as leases:
        for region in plan['tracking']:
            auto = region.get('automatic', {})
            if not auto or not region['enabled'] or region.get('audio_sync') or region.get('method') == 'image_motion': continue
            row = rows.get(region['id'])
            if row is None: continue
            direct = direct_tracking(region)
            originals = [p for p in projects if p['metadata']['processing_region']['id'] == region['id']]
            entry = state['regions'].get(region['id'], {})
            signature = (entry.get('signature') if not direct else None) or digest([info['source_id'],
                {k: v for k, v in region.items() if k not in ('locked', 'name', 'enabled')}])
            stored = saved.get(region['id'], {})
            available = Path(stored.get('project_path', '')).is_file()
            same = stored.get('sam_signature') == signature and available
            selected = operation != 'selected' or region['id'] in plan['selected_ids'] or any(
                r['id'] in plan['selected_ids'] and r['start_ms'] < region['end_ms'] and r['end_ms'] > region['start_ms']
                for r in plan['stabilization'])
            partial = False
            if operation == 'selected' and plan['selection'][1] > plan['selection'][0]:
                a, b = plan['selection']
                selected = a < region['end_ms'] and b > region['start_ms']
                partial = a > region['start_ms'] or b < region['end_ms']
            restore = (region['locked'] and available or same and auto['suggest'] and
                (not selected or partial or not (direct or auto.get('vision_fallback'))))
            work = dict(region=region, row=row, originals=originals, signature=signature, restore=restore, stored=stored)
            if restore:
                work.update(image=json.loads(Path(stored['project_path']).read_text()), scene=stored['scene'])
                pending.append(work)
                continue
            if (region['locked'] or not selected or partial or not (direct or auto.get('vision_fallback')) or not auto['suggest'] or
                    not direct and (auto.get('preferred_anchor', 'auto') != 'auto' or any(clean_candidate(p['metadata']['automatic_candidate']) for p in originals))):
                continue
            coverage = [[region['start_ms'], region['end_ms']]]
            if originals and any(p['metadata']['processing_coverage'] != coverage for p in originals): continue
            check()
            emit('vision_fallback', region['id'], text=f'{region["name"]}: choosing CoTracker landmarks…')
            try:
                if context_options is None:
                    context_options = context_loader()
                    request = leases.enter_context(CompletionSession(context_options[1], check,
                        lambda text: emit('vision_fallback', '', text=text)))
                context, options = context_options
                tracker = resolve_checkpoint(checkpoint, 'online')
                key = digest([VERSION, SCENE_VERSION, CURVE_VERSION, SCORE_VERSION, signature, context, options,
                              fingerprint(tracker) if tracker else None])
                image = None
                if same and use_cache and stored.get('key') == key:
                    image = json.loads(Path(stored['project_path']).read_text()); scene = stored['scene']
                else:
                    scene = analyze_scene(info, region, root, context, options, use_cache=use_cache, check=check,
                        progress=lambda text: emit('vision_fallback', region['id'], text=text), request=request)
                    if not scene['target']:
                        reason = scene['reason'] if scene['single_shot'] else 'Different shots detected; refine scene cuts before tracking.'
                        row['vision_fallback'] = dict(status='review', scene=scene['scene'], motion=scene.get('motion'),
                                                      single_shot=scene['single_shot'], reason=reason)
                        if scene.get('shot_check'):
                            row['vision_fallback']['shot_check'] = scene['shot_check']
                            if not scene['single_shot']:
                                reason = 'Shot continuity unconfirmed: ' + scene['shot_check']['reason']
                                row['vision_fallback']['reason'] = reason
                        row.setdefault('review', []).append('Automatic point tracking: '+reason)
                        continue
                work.update(key=key, image=image, scene=scene)
                pending.append(work)
            except (OSError, ValueError, Unavailable) as error:
                failure(row, error)

    for work in pending:
        check()
        region, row, originals = (work[key] for key in ('region', 'row', 'originals'))
        direct = direct_tracking(region)
        image, scene = work['image'], work['scene']
        if work['restore']:
            chosen = work['stored']['selected']
        else:
            try:
                if image is None:
                    settings = normalize_motion(dict(backend='cotracker', signal=scene['signal'], seed_ms=scene['at_ms'],
                        target=scene['target']['point'], reference=scene['reference']['point'], gap_mode='hold'), info)
                    tracking_region = {**deepcopy(region), 'method': 'image_motion', 'image_motion': settings}
                    emit('image_tracking', region['id'], frames=0)
                    data = track_motion(info, tracking_region, root/'image_motion', checkpoint, use_cache,
                        lambda frames: emit('image_tracking', region['id'], frames=frames), check)
                    image = motion_project(data, tracking_region, info, [[region['start_ms'], region['end_ms']]], check)
                    image['metadata']['processing_region'] = deepcopy(region)
                    image['metadata']['vision_fallback'] = dict(version=VERSION, scene=scene)
                assessment = image_candidate_review(image)
                image['metadata']['automatic_candidate'] = assessment
                chosen = assessment['eligible'] and assessment['score'] > max(
                    (p['metadata']['automatic_candidate']['score'] for p in originals), default=-1.)
                path = root/'results'/info['source_id']/(work['key']+'.fallback.project.json')
                check(); atomic_json(path, image)
                saved[region['id']] = dict(key=work['key'], sam_signature=work['signature'], project_path=str(path), selected=chosen, scene=scene)
                atomic_json(report['state_path'], state)
            except (OSError, ValueError) as error:
                failure(row, error)
                continue
        for p in originals:
            if chosen:
                p['metadata']['processing_anchor']['primary'] = False
                p['metadata']['automatic_candidate']['suggested'] = False
        image['metadata']['processing_anchor']['primary'] = chosen
        image['metadata']['automatic_candidate']['suggested'] = chosen
        image['metadata']['processing_region']['locked'] = region['locked']
        projects.append(image)  # Keep weak tracking available for the bounded review/retry pass.
        description = scene['scene'].replace('_', ' ')
        message = f'{"Auto CoTracker" if direct else "Vision fallback"}: {description} · '+('CoTracker selected; review landmarks and timing.' if chosen else
            'SAM3D kept; CoTracker candidate available for comparison.' if originals else 'No reliable CoTracker curve; review this shot.')
        row['vision_fallback'] = dict(status='selected' if chosen else 'retained', scene=scene['scene'], reason=scene['reason'],
            target=scene['target'], reference=scene['reference'], signal=scene['signal'])
        row.setdefault('review', []).append(message)
        row['candidates'] = [p['metadata']['automatic_candidate'] for p in [*originals, image]]
        if chosen:
            row.update(state='locked' if region['locked'] else 'complete', coverage=image['metadata']['processing_coverage'])
            row.pop('error', None)
        atomic_json(Path(report['state_path']).parent/'report.json', report)
