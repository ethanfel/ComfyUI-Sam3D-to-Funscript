"""Scene proposals and reviewable anchor suggestions; no identity guarantees."""
from contextlib import closing
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import json
import math
import tempfile

import numpy as np

from .reference import atomic_json, digest
from .video import fingerprint, video_frames
from .candidate_quality import curve_features, motion_quality, candidate_score, VERSION as CANDIDATE_VERSION

VERSION = 1
AUTO_ANCHORS = ('mouth', 'pelvis', 'chest', 'left_hand', 'right_hand')


def prepare_mask_references(info, plan):
    """Prepare painted references before saving the automatic plan.

    Only untouched, automatically generated points may be regenerated. Manual
    points and extra keyframes retain their identities and ordering.
    """
    from .reference_keyframes import reference_keys, validate_keys
    from .reference_mask import seed_points, mask_geometry
    from .processing_timeline import overlaps_range
    output = deepcopy(plan)
    report = {'regions': [], 'errors': {}}
    tracking = [r for r in plan['tracking'] if r['enabled'] and r.get('automatic') and not r['locked']]
    for region in output['stabilization']:
        reference = region['reference']; mask = reference.get('point_mask')
        orientation = reference.get('transform_mode') == 'orientation'
        if not region['enabled'] or (not orientation and (not mask or not mask.get('strokes'))) or not any(
            overlaps_range(r, region['start_ms'], region['end_ms']) for r in tracking):
            continue
        report['regions'].append(region['id'])
        if region['locked']: continue
        try:
            if orientation:
                if not reference.get('orientation', {}).get('keys'):
                    raise ValueError('Draw the head area and set its tilt before automatic stabilization')
                continue
            keys = reference_keys(reference)
            stamp = reference.get('auto_points', {})
            geometry = digest([mask_geometry(mask), reference['crop_xywh'], mask['spacing'], mask['limit']])
            if not any(k['points'] for k in keys) or (stamp.get('keys') == digest(keys) and stamp.get('mask') != geometry):
                points = seed_points(mask, reference['crop_xywh'], info['width'], info['height'])
                keys = [{'frame': mask['frame'], 'points': points}]
                reference.update(points=points, keyframes=keys, auto_points={'mask': geometry, 'keys': digest(keys)})
            validate_keys(keys)
        except (ValueError, TypeError) as error:
            report['errors'][region['id']] = str(error)
    return output, report


def run_prepared_stabilization(info, plan, root, checkpoint, prepared, *, use_cache=True, progress=None, interrupt=None):
    """Complete painted sections independently; cancellation still propagates."""
    from .processing_timeline import run_mask_propagation, run_stabilization
    report = {'regions': [], 'errors': dict(prepared['errors']), 'review': {}}
    regions = {r['id']: r for r in plan['stabilization']}
    for sid in prepared['regions']:
        if interrupt: interrupt()
        if sid in report['errors']: continue
        try:
            # Locked results reuse saved masks, points, and rendered transforms.
            if not regions[sid]['locked'] and regions[sid]['reference'].get('transform_mode') != 'orientation':
                run_mask_propagation(info, plan, root, region_ids=[sid], use_cache=use_cache,
                                     progress=progress, interrupt=interrupt)
            tracked = run_stabilization(info, plan, root, checkpoint, region_ids=[sid], use_cache=use_cache,
                                        progress=progress, interrupt=interrupt)
            report['regions'].extend(tracked['regions'])
            for result in tracked['regions']:
                total, held = result.get('frames', 0), result.get('held_frames', 0)
                if total and held == total:
                    report['errors'][sid] = 'No reliable stabilization frames; correct the reference mask or points'
                elif held:
                    report['review'][sid] = f'Stabilization held {held} / {total} frames; review the highlighted intervals'
        except (ValueError, RuntimeError, OSError, ImportError) as error:
            report['errors'][sid] = str(error)
            if progress: progress({'stage':'stabilization_review', 'region_id':sid, 'error':str(error)})
    return report


def detector_path():
    import folder_paths
    roots = [Path(folder_paths.models_dir) / 'ultralytics']
    for key in ('ultralytics', 'ultralytics_bbox', 'ultralytics_segm'):
        if key in folder_paths.folder_names_and_paths:
            roots.extend(Path(p) for p in folder_paths.get_folder_paths(key))
    for name in ('YOLO11/yolo11m.pt', 'YOLO11/yolo11s.pt', 'yolo11m.pt', 'yolo11s.pt', 'person_yolov8m-seg.pt'):
        for root in roots:
            for prefix in ('', 'bbox/', 'segm/'):
                path = root / (prefix + name)
                if path.is_file():
                    return path
    raise ValueError('Automatic mode needs a local person detector: install yolo11m.pt under models/ultralytics/bbox/YOLO11, then retry.')


class PersonDetector:
    def __init__(self, path, confidence=.4):
        try:
            from ultralytics import YOLO
        except ImportError as error:
            raise ValueError('Automatic mode needs ultralytics in the ComfyUI Python environment.') from error
        self.model = YOLO(str(path))
        self.confidence = confidence
        self.workspace = tempfile.TemporaryDirectory(prefix='s3f-person-detection-')
        self.classes = [i for i, name in self.model.names.items() if name.lower() == 'person']
        if not self.classes:
            raise ValueError('The automatic detector has no person class.')

    def __call__(self, rgb):
        import torch
        # A device object avoids Ultralytics hiding all GPUs in the process environment.
        result = self.model.predict(rgb[..., ::-1].copy(), classes=self.classes, conf=self.confidence,
                                    imgsz=640, device=torch.device('cpu'), verbose=False, save=False,
                                    save_txt=False, project=self.workspace.name, name='people', exist_ok=True)[0]
        height, width = rgb.shape[:2]
        return [{'box': (box / [width, height, width, height]).tolist(), 'confidence': float(conf)}
                for box, conf in zip(result.boxes.xyxy.cpu().numpy(), result.boxes.conf.cpu().numpy())]


def iou(a, b):
    overlap = np.maximum(0, np.minimum(a[2:], b[2:]) - np.maximum(a[:2], b[:2])).prod()
    area = np.maximum(0, np.asarray(a)[2:] - a[:2]).prod() + np.maximum(0, np.asarray(b)[2:] - b[:2]).prod() - overlap
    return float(overlap / area) if area > 0 else 0.


def association(a, b):
    a, b = np.asarray(a), np.asarray(b)
    areas = [np.prod(a[2:]-a[:2]), np.prod(b[2:]-b[:2])]
    if max(areas)/max(min(areas), 1e-6) > 2.75:
        return 0.
    overlap = iou(a, b)
    if overlap < .15: return 0.
    distance = np.linalg.norm((a[:2]+a[2:]-b[:2]-b[2:])/2)
    return overlap - .3*distance/max(np.linalg.norm(a[2:]-a[:2]), .05)


def person_envelopes(samples, max_people=None, *, confidence=.45):
    """Associate sampled boxes inside one scene and retain their movement envelope."""
    tracks = []
    for frame, sample in enumerate(samples):
        boxes = [d for d in sample['people'] if np.isfinite(d['box']).all()
                 and np.prod(np.asarray(d['box'])[2:] - d['box'][:2]) >= .003]
        pairs = sorted([(association(track['boxes'][-1], detection['box']), ti, di)
                        for ti, track in enumerate(tracks) if frame-track['last'] <= 2
                        for di, detection in enumerate(boxes)], reverse=True)
        used_tracks, used_boxes = set(), set()
        for score, ti, di in pairs:
            if score < .15 or ti in used_tracks or di in used_boxes:
                continue
            track = tracks[ti]
            if any(other != ti and abs(score - association(t['boxes'][-1], boxes[di]['box'])) < .08
                   for other, t in enumerate(tracks) if frame-t['last'] <= 2):
                track['ambiguous'] = True
            track['boxes'].append(boxes[di]['box']); track['confidence'].append(boxes[di]['confidence'])
            track['last'] = frame; used_tracks.add(ti); used_boxes.add(di)
        for di, detection in enumerate(boxes):
            if di not in used_boxes:
                tracks.append({'boxes': [detection['box']], 'confidence': [detection['confidence']],
                               'last': frame, 'first': frame, 'ambiguous': False})
    tracks = [t for t in tracks if len(t['boxes']) >= min(max(2, math.ceil(len(samples)*.35)), len(samples))
              and np.mean(t['confidence']) >= confidence]
    tracks.sort(key=lambda t: (len(t['boxes']), np.mean(t['confidence']), np.median(
        np.prod(np.array(t['boxes'])[:, 2:]-np.array(t['boxes'])[:, :2], axis=1))), reverse=True)
    omitted = max(0, len(tracks)-max_people) if max_people is not None else 0
    tracks = tracks[:max_people]
    tracks.sort(key=lambda t: (t['first'], t['boxes'][0][0]))
    people = []
    for track in tracks:
        boxes = np.asarray(track['boxes']); low = boxes[:, :2].min(axis=0); high = boxes[:, 2:].max(axis=0)
        margin = np.maximum(.01, (high-low)*.06)
        low = np.maximum(0, low-margin); high = np.minimum(1, high+margin)
        areas = np.prod(boxes[:, 2:]-boxes[:, :2], axis=1)
        coverage = len(boxes)/max(1, len(samples)); review = []
        if np.mean(track['confidence']) < .45: review.append('Low-confidence person on drawing; inspect pose and anchor')
        if coverage < .8: review.append('Person missing in sampled frames')
        if track['ambiguous']: review.append('Overlapping people may switch identity')
        if areas.max()/max(areas.min(), 1e-6) > 2: review.append('Large framing change; review crop')
        people.append({'roi': np.r_[low, high-low].round(7).tolist(), 'coverage': coverage,
                       'confidence': float(np.mean(track['confidence'])), 'review': review})
    for i, person in enumerate(people):
        a = person['roi']; a = [*a[:2], a[0]+a[2], a[1]+a[3]]
        if any(i != j and iou(a, [*p['roi'][:2], p['roi'][0]+p['roi'][2], p['roi'][1]+p['roi'][3]]) > .35 for j, p in enumerate(people)):
            person['review'].append('Person crops overlap; inspect subject assignment')
    return people, omitted


def available_scenes(info, cuts, plan, replace_default=False):
    start, end = float(Fraction(info['start'])*1000), float(info['end_ms'])
    boundaries = sorted({start, end, *(float(t) for t in cuts['times_ms'] if start < t < end)})
    existing = deepcopy(plan['tracking'])
    if replace_default and len(existing) == 1:
        from .processing_timeline import normalize_plan
        if existing == normalize_plan({}, info)['tracking']:
            existing = []
    ranges = []
    for shot, (a, b) in enumerate(zip(boundaries, boundaries[1:]), 1):
        parts = [(a, b)]
        # Disabled and locked manual regions also reserve their original interval.
        for r in existing:
            next_parts = []
            for left, right in parts:
                if r['end_ms'] <= left or r['start_ms'] >= right: next_parts.append((left, right)); continue
                if left < r['start_ms']: next_parts.append((left, r['start_ms']))
                if r['end_ms'] < right: next_parts.append((r['end_ms'], right))
            parts = next_parts
        ranges.extend((shot, left, right) for left, right in parts)
    return existing, ranges


def prepare_automatic(info, plan, cuts, root, *, replace_default=False, people_mode='all', use_cache=True, confidence=.4,
                      progress=None, interrupt=None, detector=None, min_track_confidence=.45, vision_fallback=False, method='sam3d'):
    from .processing_timeline import normalize_plan
    if people_mode not in ('all', 'prominent'):
        raise ValueError('Automatic people mode must be all or prominent')
    if cuts.get('source_id') != info['source_id']:
        raise ValueError('Automatic scene cuts belong to another video')
    if type(vision_fallback) is not bool:
        raise ValueError('Vision fallback must be a boolean')
    if method not in ('sam3d', 'cotracker'):
        raise ValueError('Choose SAM3D or CoTracker automatic processing')
    existing, scenes = available_scenes(info, cuts, plan, replace_default)
    output = deepcopy(plan); output['tracking'] = existing
    for region in existing:
        if region.get('automatic') and not region['locked'] and (vision_fallback or 'vision_fallback' in region['automatic']):
            region['automatic']['vision_fallback'] = vision_fallback
        if region.get('automatic') and not region['locked'] and (method != 'sam3d' or 'method' in region['automatic']):
            region['automatic']['method'] = method
    if not scenes:
        return output, {'scenes_added': 0, 'review': [], 'message': 'Existing regions cover this video. Automatic mode only fills gaps.'}
    if type(confidence) not in (int, float) or not math.isfinite(confidence) or not .05 <= confidence <= 1:
        raise ValueError('Person confidence must be between 0.05 and 1.')
    if type(min_track_confidence) not in (int, float) or not math.isfinite(min_track_confidence) or not .05 <= min_track_confidence <= 1:
        raise ValueError('Track confidence must be between 0.05 and 1.')
    path = detector_path() if detector is None and method == 'sam3d' else None
    detector_key = fingerprint(path) if path else {'test_detector': True}
    detector_instance = detector
    reviews = []
    for index, (shot, start, end) in enumerate(scenes):
        if interrupt: interrupt()
        if progress: progress({'stage': 'auto_people', 'completed_jobs': index, 'total_jobs': len(scenes), 'scene': shot})
        if method == 'cotracker':
            if end-start < 100:
                review = ['Scene too short for motion extraction']
            else:
                review = []
            clip_name = next((s.get('name') for s in cuts.get('segments', []) if s['start_ms'] <= start < s['end_ms']), None)
            output['tracking'].append(dict(id='auto_'+digest([info['source_id'], start, end]), name=clip_name or f'Scene {shot}',
                start_ms=start, end_ms=end, enabled=not review, anchor='pelvis', person=0, rois=[[0,0,1,1]], smoothing_ms=30,
                automatic=dict(version=VERSION, suggest=True, people=[], review=review, samples=0, method='cotracker', vision_fallback=True)))
            if review: reviews.append(dict(id=output['tracking'][-1]['id'], name=output['tracking'][-1]['name'], reasons=review))
            continue
        key = digest([VERSION, info['source'], start, end, detector_key, {'fps':2, 'confidence':confidence, 'size':640}])
        cache = Path(root) / 'people' / (key+'.json')
        cache.parent.mkdir(parents=True, exist_ok=True)
        if use_cache and cache.is_file():
            samples = json.loads(cache.read_text())
        else:
            if detector_instance is None: detector_instance = PersonDetector(path, confidence=confidence)
            samples = []
            with closing(video_frames(info['source']['path'], sample_fps=2, start_seconds=start/1000,
                                      duration_seconds=(end-start)/1000, max_frames=2**31-1)) as frames:
                for rgb, timing in frames:
                    if interrupt: interrupt()
                    samples.append({'at_ms': timing['time_ms'], 'people': detector_instance(rgb)})
            atomic_json(cache, samples)
        people, omitted = person_envelopes(samples, confidence=min_track_confidence)
        if people_mode == 'prominent' and people:
            people = [max(people, key=lambda p: p['coverage']*p['confidence']*math.sqrt(p['roi'][2]*p['roi'][3]))]
        review = list(dict.fromkeys(reason for p in people for reason in p['review']))
        if omitted: review.append(f'{omitted} additional person detections omitted')
        if not people: review.append('No reliable person box; draw a crop and enable this scene')
        if end-start < 100: review.append('Scene too short for motion extraction')
        enabled = (bool(people) or vision_fallback) and end-start >= 100
        clip_name = next((s.get('name') for s in cuts.get('segments', [])
                          if s['start_ms'] <= start < s['end_ms']), None)
        region = {'id': 'auto_'+digest([info['source_id'], start, end]), 'name': clip_name or f'Scene {shot}',
                  'start_ms': start, 'end_ms': end, 'enabled': enabled, 'anchor': 'pelvis', 'person': 0,
                  'rois': [p['roi'] for p in people] or [[0, 0, 1, 1]], 'isolate_subject': True, 'smoothing_ms': 30,
                  'additional_anchors': [anchor for anchor in AUTO_ANCHORS if anchor!='pelvis'],
                  'candidate_people': list(range(len(people))) or [0],
                  'automatic': {'version': VERSION, 'suggest': True, 'people': people, 'review': review, 'samples': len(samples)}}
        if vision_fallback: region['automatic']['vision_fallback'] = True
        output['tracking'].append(region)
        if review: reviews.append({'id': region['id'], 'name': region['name'], 'reasons': review})
    return normalize_plan(output, info), {'scenes_added': len(scenes), 'review': reviews}


def candidate_review(sequence, region, person, anchor, project):
    from .core import anchor_indices
    pixels = sequence.pixels[:, person, anchor_indices(anchor)].mean(axis=1)
    height, width = sequence.metadata['image_size']
    x, y, w, h = region['rois'][person]
    valid = sequence.valid[:, person] & np.asarray(project['valid'], bool) & np.isfinite(pixels).all(axis=1)
    inside = valid & (pixels[:, 0] >= x*width) & (pixels[:, 0] <= (x+w)*width) & (pixels[:, 1] >= y*height) & (pixels[:, 1] <= (y+h)*height)
    coverage = float(inside.mean()); reasons = list(region['automatic']['review'])
    if coverage < .8: reasons.append('Anchor leaves the crop or has missing samples')
    max_gap = project['config']['max_gap_ms']
    jumps, variation = motion_quality(project['processed'], sequence.times_ms, valid, sequence.segments, max_gap)
    if jumps > .03: reasons.append('Abrupt pose changes')
    actions = project['scripts']['L0']['actions']; movement = np.ptp([a['pos'] for a in actions])
    if movement < 8: reasons.append('Very little usable movement')
    detector = region['automatic']['people']
    confidence = detector[person]['coverage'] if person < len(detector) else 1.
    reliability = max(0., coverage*.55 + confidence*.2 + min(1., variation/.04)*.15 + min(1., movement/40)*.1 - jumps*2)
    features = curve_features(actions, sequence.times_ms, valid, sequence.segments, max_gap)
    score = candidate_score(reliability, features, coverage, jumps)
    return {'score': score, 'score_version': CANDIDATE_VERSION, 'curve_features': features,
            'tracking_score': round(reliability, 4), 'jump_fraction': jumps,
            'review': list(dict.fromkeys(reasons)), 'inside_fraction': coverage,
            'person': person, 'anchor': anchor, 'suggested': False}
