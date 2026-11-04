"""Image trajectories to a single motion channel, without inferred body geometry."""
from contextlib import closing
from copy import deepcopy
from fractions import Fraction
import json
import math
from pathlib import Path
import tempfile
import time

import cv2
import numpy as np

from .core import AXES, SCHEMA, default_config, nullable, simplify, smooth_span, spans, validate_actions
from .reference import atomic_json, decode, digest, source_info
from .reference_tracker import resolve_checkpoint, track_keyframes
from .motion_gaps import repeat_gaps
from .video import fingerprint

VERSION = 1
CURVE_VERSION = 7


def normalize_motion(raw, info):
    if not isinstance(raw, dict):
        raise ValueError('Image motion settings must be an object')
    backend, signal = raw.get('backend', 'cotracker'), raw.get('signal', 'vertical')
    if backend not in ('cotracker', 'flow'):
        raise ValueError('Choose CoTracker or optical flow for image motion')
    if signal not in ('vertical', 'horizontal', 'auto', 'distance', 'rotation', 'scale'):
        raise ValueError('Unknown image motion measurement')
    seed = raw.get('seed_ms', 0)
    if type(seed) not in (float, int) or not math.isfinite(seed) or not 0 <= seed < info['end_ms']:
        raise ValueError('Image motion reference frame must be inside the video')
    result = dict(backend=backend, signal=signal, seed_ms=float(seed))
    for key in ('target', 'reference'):
        box = raw.get(key)
        if box is None:
            continue
        if not isinstance(box, list) or len(box) not in (2, 4) or any(type(v) not in (int, float) or not math.isfinite(v) for v in box):
            raise ValueError('Mark a point or draw an image region')
        x, y = box[:2]
        w, h = box[2:] if len(box) == 4 else (0, 0)
        if x < 0 or y < 0 or x >= info['width'] or y >= info['height'] or (len(box) == 4 and min(w, h) < 8) or x+w > info['width'] or y+h > info['height']:
            raise ValueError('Image regions must be inside the video and at least 8 pixels wide and high')
        result[key] = list(map(float, box))
    if type(raw.get('invert', False)) is not bool:
        raise ValueError('Image motion invert must be a boolean')
    result['invert'] = raw.get('invert', False)
    # Existing saved regions retain their hold policy until explicitly changed.
    result['gap_mode'] = raw.get('gap_mode', 'hold')
    if result['gap_mode'] not in ('hold', 'repeat'):
        raise ValueError('Choose Hold or Repeat motion for lost tracking')
    limit = raw.get('max_gap_ms', 1500)
    if type(limit) not in (int, float) or not math.isfinite(limit) or limit < 0:
        raise ValueError('Maximum image-motion gap must be a nonnegative number of milliseconds')
    result['max_gap_ms'] = float(limit)
    if 'auto_target' in raw:
        if type(raw['auto_target']) is not bool:raise ValueError('Auto target must be enabled or disabled')
        result['auto_target'] = raw['auto_target']
    if 'target_kind' in raw:
        if raw['target_kind'] not in ('auto', 'hand', 'penis_base'):raise ValueError('Unknown automatic target')
        result['target_kind'] = raw['target_kind']
    return result


def seed_points(image, box, backend):
    if len(box) == 2:
        return np.asarray([box], np.float32)
    x, y, w, h = box
    mask = np.zeros(image.shape[:2], np.uint8)
    mask[math.ceil(y):math.floor(y+h), math.ceil(x):math.floor(x+w)] = 255
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    corners = cv2.goodFeaturesToTrack(gray, maxCorners=32, qualityLevel=.02,
        minDistance=max(3, min(w, h)/10), mask=mask, blockSize=5)
    points = corners.reshape(-1, 2) if corners is not None else np.empty((0, 2), np.float32)
    if backend == 'cotracker' and len(points) < 9:
        # Learned matching can follow less textured areas where LK has no corners.
        points = np.asarray([[x+w*a, y+h*b] for a in (.2, .5, .8) for b in (.2, .5, .8)], np.float32)
    if len(points) < 3:
        raise ValueError('Too little texture in this region for optical flow. Enlarge it or choose CoTracker.')
    return points


def flow_pass(images, seed, points, indices, interrupt=None):
    """Forward/backward and appearance checks; rejected identities stay rejected."""
    indices = list(indices)
    result = np.full((len(indices), len(points), 2), np.nan, np.float32)
    visible = np.zeros(result.shape[:2], bool)
    result[0], visible[0] = points, True
    current, good = points.reshape(-1, 1, 2).copy(), np.ones(len(points), bool)
    template = images[seed]
    for row, frame in enumerate(indices[1:], 1):
        if interrupt:
            interrupt()
        previous, image = images[indices[row-1]], images[frame]
        forward, status, _ = cv2.calcOpticalFlowPyrLK(previous, image, current, None,
            winSize=(21, 21), maxLevel=3, minEigThreshold=1e-4)
        backward, reverse, _ = cv2.calcOpticalFlowPyrLK(image, previous, forward, None,
            winSize=(21, 21), maxLevel=3, minEigThreshold=1e-4)
        xy = forward[:, 0]
        good &= status[:, 0].astype(bool) & reverse[:, 0].astype(bool)
        good &= np.linalg.norm(backward[:, 0]-current[:, 0], axis=1) <= 1.5
        good &= np.isfinite(xy).all(axis=1) & (xy >= 4).all(axis=1) & (xy < [image.shape[1]-4, image.shape[0]-4]).all(axis=1)
        for i in np.flatnonzero(good):
            a = cv2.getRectSubPix(template, (11, 11), tuple(map(float, points[i]))).astype(float)
            b = cv2.getRectSubPix(image, (11, 11), tuple(map(float, xy[i]))).astype(float)
            a -= a.mean(); b -= b.mean()
            denom = np.linalg.norm(a)*np.linalg.norm(b)
            good[i] = denom > 1e-6 and np.sum(a*b)/denom >= .65
        result[row, good], visible[row] = xy[good], good
        current = np.where(good[:, None, None], forward, current)
    return result, visible


def track_motion(info, region, root, checkpoint=None, use_cache=True, progress=None, interrupt=None):
    settings = region['image_motion']
    if 'target' not in settings:
        raise ValueError('Mark a target point or region on the original preview first')
    if settings['signal'] == 'distance' and 'reference' not in settings:
        raise ValueError('Mark a reference region to measure the distance between two regions')
    if settings['signal'] in ('rotation', 'scale') and any(len(settings[key]) != 4 for key in ('target', 'reference') if key in settings):
        raise ValueError('Draw regions for the target and reference to measure rotation or size')
    seed_ms = settings['seed_ms']
    # A split may keep a reference just outside its range. Track through it,
    # then clip the output; never interpret the same coordinates on a new frame.
    start = min(region['start_ms'], seed_ms)
    end = max(region['end_ms'], seed_ms+1000/float(Fraction(info['rate'])))
    end = min(end, info['end_ms'])
    clip = source_info(info['source']['path'], Fraction(str(start))/1000, Fraction(str(end-start))/1000)
    model = resolve_checkpoint(checkpoint, 'online') if settings['backend'] == 'cotracker' else None
    if settings['backend'] == 'cotracker' and model is None:
        raise ValueError('CoTracker online weights are missing. Install the reference tracker or choose Optical flow · CPU.')
    identity = digest([VERSION, clip['source_id'], {k:v for k,v in settings.items() if k not in ('signal', 'invert', 'gap_mode', 'max_gap_ms')}, fingerprint(model) if model else None])
    root = Path(root); root.mkdir(parents=True, exist_ok=True)
    cache = root / (identity+'.npz')
    if use_cache and cache.is_file():
        with np.load(cache, allow_pickle=False) as data:
            return {key: data[key].copy() for key in data.files}
    started = time.perf_counter()
    times, seed, points, target_count, factor = [], None, None, None, min(1., 640/max(info['width'], info['height']))
    # Disk spool allows either direction from a chosen frame with bounded RAM.
    with tempfile.TemporaryDirectory(prefix='image-motion-', dir=root) as temporary:
        path = Path(temporary)/'frames.gray'
        with path.open('wb') as output, closing(decode(clip)) as frames:
            for i, (image, _, at, _) in enumerate(frames):
                if interrupt:
                    interrupt()
                times.append(float(at*1000))
                if seed is None and times[-1] >= seed_ms-.002:
                    seed = i
                    target = seed_points(image, settings['target'], settings['backend'])
                    reference = seed_points(image, settings['reference'], settings['backend']) if 'reference' in settings else np.empty((0, 2))
                    target_count, points = len(target), np.concatenate((target, reference)).astype(np.float32)
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
                if factor < 1:
                    gray = cv2.resize(gray, (round(info['width']*factor), round(info['height']*factor)), interpolation=cv2.INTER_AREA)
                shape = gray.shape
                if settings['backend'] == 'flow':
                    output.write(gray.tobytes())
                if progress and i % 30 == 0:
                    progress(i)
        if len(times) < 2 or seed is None:
            raise ValueError('Choose a reference frame inside a section with at least two video frames')
        if settings['backend'] == 'flow':
            images = np.memmap(path, mode='r', dtype=np.uint8, shape=(len(times), *shape))
            try:
                tracks = np.full((len(times), len(points), 2), np.nan, np.float32)
                visible = np.zeros(tracks.shape[:2], bool)
                scale = np.asarray([shape[1]/info['width'], shape[0]/info['height']])
                for indices in (list(range(seed, len(times))), list(range(seed, -1, -1))):
                    tracked, good = flow_pass(images, seed, (points*scale).astype(np.float32), indices, interrupt)
                    tracks[indices], visible[indices] = tracked/scale, good
            finally:
                images._mmap.close()
        else:
            result = Path(temporary)/'cotracker.npz'
            config = dict(crop_xywh=[0, 0, info['width'], info['height']], tracking_mode='online',
                          keyframes=[dict(frame=seed, points=points.tolist())])
            track_keyframes(clip, config, model, result, progress, interrupt, minimum_points=1)
            with np.load(result, allow_pickle=False) as data:
                tracks, visible = data['passes'][0].copy(), data['pass_visible'][0].copy()
                if not np.allclose(times, data['source_times_ms'], rtol=0, atol=.002):
                    raise ValueError('Video timestamps changed during image tracking')
        visible &= np.isfinite(tracks).all(axis=-1) & (tracks >= 0).all(axis=-1) & (tracks < [info['width'], info['height']]).all(axis=-1)
        result = dict(times_ms=np.asarray(times), tracks=tracks, visible=visible, seeds=points,
                      target_count=np.asarray(target_count), seconds=np.asarray(time.perf_counter()-started))
        staged = Path(temporary)/'result.npz'
        np.savez_compressed(staged, **result); staged.replace(cache)
    return result


def group_motion(points, visible, seeds):
    """Median displacement keeps the same origin as point visibility changes."""
    count = len(seeds)
    good = visible & np.isfinite(points).all(axis=1)
    if good.sum() < (1 if count == 1 else max(3, math.ceil(count*.5))):
        return None
    delta = points[good]-seeds[good]
    median = np.median(delta, axis=0)
    residual = np.linalg.norm(delta-median, axis=1)
    use = residual <= max(3., float(np.median(residual))*3)
    if use.sum() < (1 if count == 1 else 3):
        return None
    center = seeds.mean(axis=0)+np.median(delta[use], axis=0)
    angle, scale = np.nan, np.nan
    if good.sum() >= 3 and min(np.ptp(seeds[good], axis=0)) >= 3:
        matrix, inliers = cv2.estimateAffinePartial2D(seeds[good], points[good], method=cv2.RANSAC,
            ransacReprojThreshold=3, maxIters=1000, confidence=.99)
        if matrix is not None and inliers.sum() >= max(3, math.ceil(good.sum()*.6)):
            scale = np.hypot(matrix[0, 0], matrix[1, 0])
            angle = np.arctan2(matrix[1, 0], matrix[0, 0])
    return center, angle, scale


def measured_signal(data, settings, size):
    count = int(data['target_count']); points, visible, seeds = data['tracks'], data['visible'], data['seeds']
    # Apply bounds even to cached trajectories; off-screen predictions are not observations.
    visible = visible & np.isfinite(points).all(axis=-1) & (points >= 0).all(axis=-1) & (points < size).all(axis=-1)
    centers = np.full((len(points), 2), np.nan)
    delta = np.full_like(centers, np.nan); values = np.full(len(points), np.nan)
    target_origin = seeds[:count].mean(axis=0)
    reference_origin = seeds[count:].mean(axis=0) if len(seeds) > count else None
    signal = settings['signal']; diagonal = math.hypot(*size)
    for i, frame in enumerate(points):
        target = group_motion(frame[:count], visible[i, :count], seeds[:count])
        reference = group_motion(frame[count:], visible[i, count:], seeds[count:]) if reference_origin is not None else None
        if target is None or (reference_origin is not None and reference is None):
            continue
        center, angle, scale = target
        centers[i] = center
        offset = center-target_origin
        if reference is not None:
            offset -= reference[0]-reference_origin
        delta[i] = offset
        if signal == 'vertical': values[i] = -offset[1]/size[1]
        elif signal == 'horizontal': values[i] = offset[0]/size[0]
        elif signal == 'distance': values[i] = (np.linalg.norm(center-reference[0])-np.linalg.norm(target_origin-reference_origin))/diagonal
        elif signal == 'scale':
            baseline = reference[2] if reference is not None else 1.
            if np.isfinite(scale) and np.isfinite(baseline) and min(scale, baseline) > 0:
                values[i] = math.log(scale/baseline)
        elif signal == 'rotation': values[i] = (angle-reference[1] if reference is not None else angle)/(2*np.pi)
    if signal == 'auto':
        good = np.isfinite(delta).all(axis=1)
        if good.sum() >= 2:
            centered = delta[good]-np.median(delta[good], axis=0)
            _, _, vectors = np.linalg.svd(centered, full_matrices=False)
            direction = vectors[0]
            # Fixed sign: up for mostly vertical motion, right otherwise.
            main = int(np.argmax(np.abs(direction)))
            direction *= (1 if main == 0 else -1) * (1 if direction[main] >= 0 else -1)
            values[good] = delta[good] @ direction / diagonal
    if signal == 'rotation':
        good = np.isfinite(values)
        for a, b in spans(good, np.zeros(len(values), int), data['times_ms'], 250):
            values[a:b] = np.unwrap(values[a:b]*2*np.pi)/(2*np.pi)
    return values, centers


def motion_project(data, region, info, coverage, interrupt=None):
    times = data['times_ms']; settings = region['image_motion']
    values, centers = measured_signal(data, settings, (info['width'], info['height']))
    keep = np.zeros(len(times), bool)
    for a, b in coverage:
        keep |= (times >= a) & (times < b)
    times, values, centers = times[keep], values[keep], centers[keep]
    observed = np.isfinite(values)
    if len(times) < 2 or observed.sum() < 2:
        raise ValueError('No usable image motion. Change the target, use CoTracker, or shorten the section.')
    centers[~observed] = np.nan
    segments = np.searchsorted([a for a, _ in coverage], times, side='right')-1
    inferred = np.zeros(len(times), bool); gap_reports = []
    if settings.get('gap_mode', 'hold') == 'repeat':
        values, inferred, gap_reports = repeat_gaps(times, values, segments, settings.get('max_gap_ms', 1500), interrupt)
    valid = observed | inferred
    runs = list(spans(valid, segments, times, 250))
    processed = np.full(len(times), np.nan)
    for a, b in runs:
        processed[a:b] = smooth_span(times[a:b], values[a:b, None], region['smoothing_ms'])[:, 0]
    low, high = np.percentile(processed[valid], [5, 95])
    # A 1% image range floor prevents tiny tracking jitter becoming full strokes.
    extent = max(.01, float(high-low)/.8)
    origin = float((low+high)/2)
    sign = -1 if settings['invert'] else 1
    center = 50
    # Tracking coordinates are relative to the seed, which may be far from the
    # useful motion's midpoint. Keep that origin separate from output Center so
    # changing gain cannot turn its compensation into clipping.
    positions = center+(processed-origin)/extent*100*sign
    pos = np.rint(np.clip(positions, 0, 100))
    actions = []
    ticks = np.rint(times).astype(int)
    if np.any(np.diff(ticks) <= 0):
        raise ValueError('Image tracking timestamps exceed integer-millisecond funscript resolution')
    for a, b in runs:
        if actions and ticks[a] > actions[-1]['at']+1:
            actions.append(dict(at=int(ticks[a])-1, pos=actions[-1]['pos']))
        actions.extend(dict(at=int(ticks[i]), pos=int(pos[i])) for i in simplify(ticks[a:b], pos[a:b], .75)+a)
    if actions[0]['at'] > 0:
        actions.insert(0, dict(at=0, pos=50))
        if ticks[runs[0][0]] > 1:
            actions.insert(1, dict(at=int(ticks[runs[0][0]])-1, pos=50))
    end_ms = coverage[-1][1]
    if actions[-1]['at'] < round(end_ms):
        actions.append(dict(at=round(end_ms), pos=actions[-1]['pos']))
    validate_actions(actions)
    config = default_config(); config.update(target_anchor='image_motion', enabled_axes=['L0'], smoothing_ms=region['smoothing_ms'])
    config['axis_settings']['L0'].update(component=0, auto_fit=False, calibration='clip', range=extent, center=center, invert=settings['invert'])
    raw, filtered = np.zeros((len(times), 6)), np.zeros((len(times), 6))
    raw[:, 0], filtered[:, 0] = values, processed
    raw[~valid], filtered[~valid] = np.nan, np.nan
    neutral = dict(version='1.0', inverted=False, range=100, actions=[dict(at=0, pos=50), dict(at=round(end_ms), pos=50)])
    scripts = {axis: deepcopy(neutral) for axis in AXES}
    scripts['L0']['actions'] = actions
    warnings = ['Image motion measures a 2D signal; depth and body pose are not estimated.']
    if 'reference' not in settings:
        warnings.append('Camera movement is included. Mark a reference region to measure relative movement.')
    if inferred.any():
        warnings.append(f'{int(inferred.sum())} frames estimated across {len(gap_reports)} tracking gaps. Review estimated intervals before approval.')
    if not valid.all():
        warnings.append(f'{int((~valid).sum())} frames lost tracking without a reliable bridge; those gaps hold their previous value. Review reacquisition boundaries.')
    metadata = dict(source=deepcopy(info['source']), image_size=[info['height'], info['width']], duration_ms=end_ms,
        analysed_start_ms=float(times[0]), analysed_end_ms=float(times[-1]),
        source_origin_ms=float(Fraction(info['source_origin'])*1000), processing_region=deepcopy(region), processing_coverage=coverage,
        processing_anchor=dict(anchor='image_motion', primary=True), image_motion=dict(version=VERSION, **settings,
            curve_version=CURVE_VERSION, signal_origin=origin, tracked_fraction=float(observed.mean()), inferred_fraction=float(inferred.mean()),
            inferred_ranges=gap_reports, tracked_points=int(data['target_count']), tracking_seconds=float(data['seconds'])))
    return dict(schema=SCHEMA, metadata=metadata, config=config, scripts=scripts, warnings=warnings,
        times_ms=times.tolist(), valid=valid.tolist(), segments=segments.tolist(), raw=nullable(raw), processed=nullable(filtered),
        points=[[[]] for _ in times], pixels=nullable(centers[:, None, None, :]), anchor_indices=dict(target=[0], reference=None),
        orientation_hints=[], metrics={axis:dict(actions=len(script['actions']), units='image fraction' if axis=='L0' else 'unmeasured',
            clipped_fraction=float(np.mean((positions[valid]<0)|(positions[valid]>100))) if axis=='L0' else 0) for axis, script in scripts.items()})


def run_region(info, region, root, entry, operation, plan, checkpoint, use_cache, emit, interrupt):
    """Timeline persistence for image tracking; trajectories are cached separately."""
    from .processing_split import configuration
    from .processing_timeline import _coverage, _uncovered
    prior = entry and entry.get('project_path') and Path(entry['project_path']).is_file()
    model = resolve_checkpoint(checkpoint, 'online') if region['image_motion']['backend'] == 'cotracker' else None
    tracker = fingerprint(model) if model else None
    unchanged = prior and entry.get('image_version') == CURVE_VERSION and entry.get('image_checkpoint') == tracker and configuration(entry['region']) == configuration(region)
    selected = operation != 'selected' or region['id'] in plan['selected_ids'] or (
        plan['selection'][1] > plan['selection'][0] and region['start_ms'] < plan['selection'][1] and region['end_ms'] > plan['selection'][0])
    coverage = [[region['start_ms'], region['end_ms']]]
    if operation == 'selected' and plan['selection'][1] > plan['selection'][0]:
        a, b = plan['selection']; coverage = [[max(a, region['start_ms']), min(b, region['end_ms'])]]
    previous = json.loads(Path(entry['project_path']).read_text()) if prior else None
    covered = previous['metadata']['processing_coverage'] if unchanged else []
    complete = selected and all(not _uncovered(a, b, covered) for a, b in coverage)
    if prior and (region['locked'] or (unchanged and (not selected or complete and (use_cache or operation == 'unfinished')))):
        previous['metadata']['processing_region']['locked'] = region['locked']
        return previous, entry, 'locked' if region['locked'] else 'cached'
    if not selected:
        return None, entry, 'pending'
    if unchanged:
        coverage = _coverage([dict(start_ms=a, end_ms=b) for a, b in [*covered, *coverage]])
    emit('image_tracking', region['id'], frames=0)
    analysis_region = {**region, 'start_ms': coverage[0][0], 'end_ms': coverage[-1][1]}
    data = track_motion(info, analysis_region, Path(root)/'image_motion', checkpoint, use_cache,
                        lambda frames: emit('image_tracking', region['id'], frames=frames), interrupt)
    project = motion_project(data, region, info, coverage, interrupt)
    signature = digest([CURVE_VERSION, region, coverage])
    directory = Path(root)/'results'/info['source_id']
    path = directory/(signature+'.image.project.json')
    atomic_json(path, project)
    entry = dict(region=deepcopy(region), signature=signature, image_version=CURVE_VERSION, image_checkpoint=tracker, jobs=[dict(start_ms=a, end_ms=b, path=str(path),
        id=digest([region['id'], a, b, None]), region_id=region['id'], stabilization_id=None) for a, b in coverage],
        stabilization_regions=[], project_path=str(path), additional_project_paths=[])
    return project, entry, 'complete' if coverage == [[region['start_ms'], region['end_ms']]] else 'partial'
