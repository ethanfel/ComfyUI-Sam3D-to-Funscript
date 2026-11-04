"""Persistent editor sessions and immutable source revisions for preview reruns."""
import copy
import errno
import hashlib
import json
import logging
import os
import re
import threading
import time
from pathlib import Path

import numpy as np

from .core import SCHEMA, AXES, default_config, validate_actions
from .timeline import GEOMETRY, SOURCE_FIELDS

LOCK = threading.RLock()


def blank_project(metadata, start_ms=0):
    """An authoring canvas with no inferred people or motion samples."""
    end = max(1, round(metadata['duration_ms']))
    config = default_config()
    project = dict(schema=SCHEMA, metadata={**copy.deepcopy(metadata), 'manual_only': True}, config=config,
        scripts={axis: dict(version='1.0', inverted=False, range=100,
            actions=[{'at': 0, 'pos': 50}, {'at': end, 'pos': 50}]) for axis in AXES},
        times_ms=[start_ms, metadata['duration_ms']], valid=[False, False], segments=[0, 0],
        points=[[], []], pixels=[[], []], raw=[[None]*6, [None]*6], processed=[[None]*6, [None]*6],
        anchor_indices={'target': [], 'reference': None}, orientation_hints={}, metrics={}, warnings=[])
    data = {key: copy.deepcopy(project[key]) for key in SOURCE_FIELDS if key in project}
    project['timeline'] = dict(version=1, sources=[dict(id='blank', input='blank', label='Blank canvas', geometry='base', data=data)],
        latest={}, geometries={}, tracks=[], main={axis: dict(assembled=True, source='blank', regions=[], processing_generated=True)
        for axis in AXES}, active='main', selection=[0, 0])
    return project


def same_video(a, b):
    a, b = a['metadata']['source'], b['metadata']['source']
    # JSON passes through JavaScript numbers. Nanosecond mtimes exceed its exact
    # integer range; compare their representable values, not lost low bits.
    return a.get('path') == b.get('path') and all(float(a[k]) == float(b[k]) for k in ('size', 'mtime_ns') if k in a and k in b)


def initialize(project):
    if project.get('timeline'):
        timeline = project['timeline']
        timeline.setdefault('latest', {s.get('input', s['id'].split('@')[0]): s['id'] for s in timeline['sources']})
        # Processing inputs are identified by region and anchor, not their current
        # row number. Adding another anchor must not redirect another region's row.
        names = {}
        for source in timeline['sources']:
            region = source['data'].get('metadata', {}).get('processing_region', {})
            if region.get('id'):
                name = f"region:{region['id']}:{source['data']['config']['target_anchor']}"
                if region.get('candidate_people'):
                    name += f":person{source['data']['config']['target_person']}"
                names[source['id']] = name
                source['input'] = name
        timeline['latest'] = {names.get(source, name): source for name, source in timeline['latest'].items()}
        return project
    data = {k: copy.deepcopy(project[k]) for k in SOURCE_FIELDS if k in project}
    label = f"project_0 · {data['config']['target_anchor'].replace('_', ' ')} · person {data['config']['target_person']}"
    axis = 'L0' if 'L0' in data['scripts'] else next(iter(data['scripts']))
    project['timeline'] = dict(version=1, sources=[dict(id='project_0', label=label, geometry='base', data=data)], latest={'project_0': 'project_0'},
        geometries={}, tracks=[dict(id='track_0', name=label, source='project_0', axis=axis,
        settings=copy.deepcopy(data['config']['axis_settings'][axis]), script=copy.deepcopy(data['scripts'][axis]))],
        main={a: dict(assembled=False, source='project_0', regions=[]) for a in data['scripts']}, active='main', selection=[0, 0])
    return project


def validate(project):
    if project.get('schema') != SCHEMA or not project.get('times_ms') or not project.get('scripts'):
        raise ValueError('Invalid editor project')
    initialize(project)
    timeline = project['timeline']
    if timeline.get('version') != 1:
        raise ValueError('Unsupported editor timeline')
    sources = {s['id'] for s in timeline['sources']}
    if len(sources) != len(timeline['sources']) or len({t['id'] for t in timeline['tracks']}) != len(timeline['tracks']):
        raise ValueError('Duplicate editor source or track IDs')
    if any(source not in sources for source in timeline['latest'].values()):
        raise ValueError('Missing latest input source')
    for axis, script in project['scripts'].items():
        if axis not in AXES or timeline['main'][axis]['source'] not in sources:
            raise ValueError('Invalid main axis or source')
        validate_actions(script['actions'])
        for region in timeline['main'][axis]['regions']:
            if region['source'] not in sources:
                raise ValueError('Missing section source')
    for track in timeline['tracks']:
        if track['source'] not in sources or track['axis'] not in AXES:
            raise ValueError('Invalid track source or axis')
        validate_actions(track['script']['actions'])
        if 'curve_actions' in track:
            # Editable source positions may exceed the output rails. Playback
            # and exports continue to use the validated bounded script above.
            curve = track['curve_actions']
            if not isinstance(curve, list) or not curve:
                raise ValueError('Source curve needs actions')
            last = -1
            for point in curve:
                if (not isinstance(point, dict) or set(point) != {'at', 'pos'}
                        or type(point['at']) is not int or type(point['pos']) is not int
                        or not last < point['at'] <= 9007199254740991
                        or abs(point['pos']) > 9007199254740991):
                    raise ValueError('Source curve needs increasing integer times and finite integer positions')
                last = point['at']
    return project


def digest(value):
    def browser_numbers(item):
        if type(item) in (int, float):
            return 0.0 if item == 0 else float(item)  # JS serializes -0 as 0.
        if isinstance(item, list):
            return [browser_numbers(v) for v in item]
        if isinstance(item, dict):
            return {k: browser_numbers(v) for k, v in item.items()}
        return item
    return hashlib.sha256(json.dumps(browser_numbers(value), sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def geometry(project, source):
    return {k: project.get(k) for k in GEOMETRY} if source['geometry'] == 'base' else project['timeline']['geometries'][source['geometry']]


def source_digest(data):
    # A cache hit or another export path is not a changed motion input.
    metadata = {k: v for k, v in data['metadata'].items() if k not in ('cache_hit', 'cache_path', 'inference_seconds', 'performance')}
    return digest({**data, 'metadata': metadata})


def _insert_actions(actions, incoming, start, end, blend_ms):
    """Insert inside a gap, blending at both edges without changing its outside."""
    width = min(round(blend_ms), (end - start) // 2)
    old_times, old_values = [a['at'] for a in actions], [a['pos'] for a in actions]
    new_times, new_values = [a['at'] for a in incoming], [a['pos'] for a in incoming]

    def value(at):
        weight = max(0, min(1, (at-start)/width, (end-at)/width)) if width else int(start < at < end)
        return float(np.interp(at, old_times, old_values) * (1-weight) + np.interp(at, new_times, new_values) * weight)

    knots = {start, end, *(a['at'] for a in actions + incoming if start < a['at'] < end)}
    if width:
        knots.update((start+width, end-width))
    elif end-start > 1:
        # Cut guards belong inside the new section too. A shared boundary
        # sample must not bend the preceding/following authored section.
        knots.update((start+1, end-1))
    values = {a['at']: a['pos'] for a in actions if a['at'] < start or a['at'] > end}

    def segment(a, b):
        mid = (a+b)//2
        va, vb = value(a), value(b)
        if a < mid < b and abs(value(mid) - (va+(vb-va)*(mid-a)/(b-a))) > .25:
            segment(a, mid)
            segment(mid, b)
        else:
            values[a] = round(va)

    times = sorted(knots)
    for a, b in zip(times, times[1:]):
        segment(a, b)
    values[end] = round(value(end))
    return [{'at': at, 'pos': pos} for at, pos in sorted(values.items())]


def _fill_processing_gaps(project, incoming, axis, mapping):
    """Edited processing mains still accept completed sections in untouched gaps."""
    main = project['timeline']['main'][axis]
    regions = main['regions']
    if not regions:  # An authored replacement of the entire main stays manual.
        return
    sources = {s['id']: s for s in incoming['timeline']['sources']}
    duration = round(max(project['metadata']['duration_ms'], incoming['metadata']['duration_ms']))
    for region in sorted(incoming['timeline']['main'][axis]['regions'], key=lambda r: r['start']):
        start, end = round(region['start']), round(region['end'])
        source = sources[region['source']]
        if end <= start or not source['data']['metadata'].get('processing_region'):
            continue
        # Existing copies, changed anchors and user patterns own their ranges.
        # Previously published source rows alone do not claim main: this also
        # repairs a completed section skipped by older versions of this merge.
        if any(round(r['start']) < end and round(r['end']) > start for r in regions):
            continue
        if any(p['start']-1 < end and p['end']+1 > start for p in main.get('patterns', [])):
            continue
        actions = project['scripts'][axis]['actions']
        left = max((round(r['end']) for r in regions if round(r['end']) <= start), default=0)
        right = min((round(r['start'])-1 for r in regions if round(r['start']) >= end), default=duration)
        # A free range with hand-authored points/ramping is not an empty gap.
        # Inspect the entire gap so a flat portion of a custom curve is protected.
        positions = np.interp([left, right], [a['at'] for a in actions], [a['pos'] for a in actions])
        if positions[0] != positions[1] or any(a['pos'] != positions[0] for a in actions if left < a['at'] < right):
            continue
        blend = region.get('blend_ms', 0) if region.get('join') == 'blend' else 0
        script = source['data']['scripts'][axis]
        project['scripts'][axis]['actions'] = [a for a in _insert_actions(actions, script['actions'], start, end, blend) if a['at'] <= duration]
        regions.append({**copy.deepcopy(region), 'source': mapping[region['source']], 'start': start, 'end': end,
                        'blend_ms': min(round(blend), (end-start)//2)})
        regions.sort(key=lambda r: r['start'])
        project.setdefault('metrics', {}).pop(axis, None)


def merge_projects(previous, incoming, *, preserve_main=False):
    """Follow changed inputs on unlocked lanes; retain locks and composed sections."""
    old, new = initialize(copy.deepcopy(previous)), initialize(copy.deepcopy(incoming))
    old_audio_sync = old['metadata'].get('processing_timeline', {}).get('audio_sync_regions', [])
    was_processing_generated = 'processing_timeline' in old['metadata'] and all(
        main.get('processing_generated') for main in old['timeline']['main'].values())
    locked = any(t.get('locked') for t in old['timeline']['tracks']) or any(m.get('locked') for m in old['timeline']['main'].values())
    if not same_video(old, new):
        if locked:
            raise ValueError('This editor has locked tracks from another video. Use a new Preview node for the new video, or explicitly unlock those tracks first.')
        return new
    if new['metadata'].get('manual_only'):
        # Preparing a canvas must never replace saved curves or detections.
        context = new['metadata'].get('processing_timeline')
        if context:
            old['metadata'].setdefault('processing_timeline', {}).update(
                {key: copy.deepcopy(context[key]) for key in ('session', 'plan') if key in context})
            if context.get('plan') is not None:
                from .audio_sync import apply_regions
                apply_regions(old, context['plan'])
        return old
    out, timeline = old, old['timeline']
    sources = {s['id']: s for s in timeline['sources']}
    geometries = {digest(geometry(out, s)): s['geometry'] for s in timeline['sources']}
    mapping = {}
    old_inputs = {s.get('input', s['id']) for s in timeline['sources']}
    for source in new['timeline']['sources']:
        original = source.get('input', source['id'])
        data_hash = source_digest(source['data'])
        geo = geometry(new, source)
        geo_hash = digest(geo)
        match = next((s for s in sources.values() if s.get('input', s['id']) == original
            and source_digest(s['data']) == data_hash and digest(geometry(out, s)) == geo_hash), None)
        if match:
            mapping[source['id']] = match['id']
            continue
        key = source['id']
        if key in sources:
            key = f"{original}@{digest([data_hash, geo_hash])[:16]}"
        geo_key = geometries.get(geo_hash)
        if geo_key is None:
            geo_key = f"geometry_{geo_hash[:16]}"
            timeline['geometries'][geo_key] = geo
            geometries[geo_hash] = geo_key
        snapshot = {**source, 'id': key, 'input': original, 'geometry': geo_key}
        if key != original:
            snapshot['label'] = source['label'] + ' · updated'
        timeline['sources'].append(snapshot); sources[key] = snapshot
        mapping[source['id']] = key
    latest = {name: mapping[source] for name, source in new['timeline']['latest'].items()}
    timeline['latest'] = latest
    for track in timeline['tracks']:
        if track.get('locked') or track.get('window') or (preserve_main and track.get('edited')):
            continue
        source = sources[track['source']]
        new_id = latest.get(source.get('input', source['id']))
        if new_id and track['axis'] in sources[new_id]['data']['scripts']:
            data = sources[new_id]['data']; axis = track['axis']
            if not track.get('custom_name') and re.fullmatch(r'project_\d+ · .+ · person \d+(?: · updated)?', track['name']):
                track['name'] = f"{source.get('input', source['id'])} · {data['config']['target_anchor'].replace('_', ' ')} · person {data['config']['target_person']}"
            if new_id == track['source']:
                continue
            track.update(source=new_id, settings=copy.deepcopy(data['config']['axis_settings'][axis]), script=copy.deepcopy(data['scripts'][axis]))
            track.pop('metrics', None)
            track.pop('edited', None)
            track.pop('patterns', None)
            track.pop('curve_actions', None)
    for track in new['timeline']['tracks']:
        source = next(s for s in new['timeline']['sources'] if s['id'] == track['source'])
        if source.get('input', source['id']) in old_inputs:
            continue
        n = 0
        while any(t['id'] == f'track_{n}' for t in timeline['tracks']): n += 1
        timeline['tracks'].append({**track, 'id': f'track_{n}', 'source': mapping[track['source']]})
    for axis, main in new['timeline']['main'].items():
        prior = timeline['main'].get(axis, {})
        empty_main = prior.get('source') == 'blank' and not (prior.get('edited') or prior.get('locked') or prior.get('regions'))
        if preserve_main and prior and not empty_main: continue
        generated = prior.get('processing_generated') and main.get('processing_generated') and not prior.get('edited')
        if (prior.get('processing_generated') and main.get('processing_generated') and prior.get('edited')
                and not prior.get('locked') and 'processing_timeline' in new['metadata']):
            _fill_processing_gaps(out, new, axis, mapping)
            continue
        if prior.get('locked') or (prior.get('assembled') and not generated) or (prior.get('source') == mapping[main['source']] and not generated):
            continue
        main = copy.deepcopy(main); main['source'] = mapping[main['source']]
        for region in main['regions']: region['source'] = mapping[region['source']]
        timeline['main'][axis] = main
        out['scripts'][axis] = new['scripts'][axis]
        out['config']['axis_settings'][axis] = new['config']['axis_settings'][axis]
        out.setdefault('metrics', {})[axis] = new.get('metrics', {}).get(axis, {})
    out['config']['enabled_axes'] = list(out['scripts'])
    generated_main = bool(timeline['main']) and all(main.get('processing_generated') and not main.get('edited')
        and not main.get('locked') for main in timeline['main'].values())
    retained_tracks = any(track.get('edited') or track.get('locked') or track.get('window') for track in timeline['tracks']) or bool(out.get('audio_patterns', {}).get('sections'))
    if was_processing_generated and 'processing_timeline' in new['metadata'] and generated_main and not retained_tracks:
        # A shorter processing trim replaces the generated result's extent.
        # Authored/locked lanes retain the historical ruler they may still use;
        # ordinary multi-project Motion Studio merging keeps its existing rule.
        out['metadata']['duration_ms'] = new['metadata']['duration_ms']
    else:
        out['metadata']['duration_ms'] = max(out['metadata']['duration_ms'], new['metadata']['duration_ms'])
    out['metadata'].pop('manual_only', None)
    if 'processing_timeline' in new['metadata']:
        out['metadata']['processing_timeline'] = copy.deepcopy(new['metadata']['processing_timeline'])
        if 'plan' in new['metadata']['processing_timeline'] and (old_audio_sync or
                any(r.get('audio_sync') for r in new['metadata']['processing_timeline']['plan'].get('tracking', []))):
            from .audio_sync import apply_regions
            out['metadata']['processing_timeline']['audio_sync_regions'] = old_audio_sync
            apply_regions(out, new['metadata']['processing_timeline']['plan'])
        if 'scene_cuts' in new['metadata']:
            out['metadata']['scene_cuts'] = copy.deepcopy(new['metadata']['scene_cuts'])
        else:
            out['metadata'].pop('scene_cuts', None)
    # Keep historical poses only while a track or a copied main section uses them.
    used = set(latest.values()) | {t['source'] for t in timeline['tracks']}
    for main in timeline['main'].values():
        used.add(main['source'])
        used.update(r['source'] for r in main['regions'])
    timeline['sources'] = [s for s in timeline['sources'] if s['id'] in used]
    used_geometry = {s['geometry'] for s in timeline['sources']}
    timeline['geometries'] = {k: v for k, v in timeline['geometries'].items() if k in used_geometry}
    return validate(out)


class Conflict(ValueError):
    pass


class EditorStore:
    def __init__(self, root):
        self.root = Path(root) / 'editor_sessions'

    def path(self, session):
        if not isinstance(session, str) or not re.fullmatch(r'[a-f0-9-]{32,36}', session):
            raise ValueError('Invalid editor session ID')
        return self.root / f'{session}.json'

    def read(self, session):
        with LOCK:
            return self._read(self.path(session))

    def _read(self, path):
        try:
            return json.loads(path.read_text())
        except FileNotFoundError:
            return self._recover(path)

    def _recover(self, path):
        # SMB can remove the destination and then reject the rename while a
        # reader still holds it. The fully written temporary draft is kept.
        temporary = path.with_suffix('.tmp')
        try:
            payload = temporary.read_bytes()
        except FileNotFoundError:
            return None
        try:
            state = json.loads(payload)
            if not isinstance(state, dict) or type(state.get('revision')) is not int or state['revision'] < 1:
                raise ValueError('Invalid editor revision')
            validate(state['project'])
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise OSError('An unfinished editor save needs recovery. Keep this tab open; its edits have not been replaced.') from error
        self._replace(temporary, path)
        logging.warning('Recovered editor draft %s from its unfinished save', path.stem)
        return state

    def readable_path(self, session):
        """Keep conditional GETs cheap, but repair a missing snapshot first."""
        with LOCK:
            path = self.path(session)
            try:
                # A CIFS stat cache may report a file that no longer opens.
                with path.open('rb'):
                    pass
            except FileNotFoundError:
                if self._recover(path) is None:
                    return None
            return path

    def video_path(self, session, project):
        source = project['metadata']['source']
        # Match the identity fields and browser-number rounding used by same_video.
        identity = {k: source[k] for k in ('path', 'size', 'mtime_ns') if k in source}
        return self.path(session).with_suffix('') / 'videos' / f'{digest(identity)}.json'

    def read_video(self, session, project):
        """Read a previous video's edits without changing the active session."""
        with LOCK:
            path = self.video_path(session, project)
            state = self._read(path)
            if state and not same_video(state['project'], project):
                raise ValueError('Saved editor history does not match this video.')
            return state

    def export_path(self, session):
        state = self.read(session)
        if not state or not state.get('output'):
            raise ValueError('Run the upstream Motion Studio node before opening its shared session.')
        return self.root.parent / state['output'] / 'project.json'

    def write(self, session, state):
        with LOCK:
            self._write(self.path(session), state)
        return state

    @staticmethod
    def _write(path, state):
        payload = json.dumps(state, separators=(',', ':'), allow_nan=False)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix('.tmp')
        with temporary.open('w') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        EditorStore._replace(temporary, path)

    @staticmethod
    def _replace(temporary, path):
        delays = (0.1, 0.25, 0.5, 1, 2)
        for attempt in range(len(delays) + 1):
            try:
                temporary.replace(path)
                return
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EPERM, errno.EBUSY) or attempt == len(delays):
                    raise
                time.sleep(delays[attempt])

    def save(self, session, project, revision):
        validate(project)
        with LOCK:
            old = self.read(session)
            if revision != (old['revision'] if old else 0):
                if old and old['revision'] == revision + 1 and old['project'] == project:
                    return old  # The previous save committed but its reply was lost.
                raise Conflict('Another editor or rerun updated this session. Download your edits before reloading; they have not overwritten the saved tracks.')
            return self.write(session, dict(revision=revision + 1, project=project, output=old.get('output') if old else None))

    def export(self, session, incoming, exporter, *, preserve_main=False):
        with LOCK:
            old = self.read(session)
            switching = old is not None and not same_video(old['project'], incoming)
            previous = self.read_video(session, incoming) if switching else old
            project = merge_projects(previous['project'], incoming, preserve_main=preserve_main) if previous else initialize(copy.deepcopy(incoming))
            path = exporter(project)
            if switching:
                # Archive only after a successful export, before replacing active
                # state. Locks protect the old video rather than blocking a new one.
                self._write(self.video_path(session, old['project']), old)
            # Revisions belong to the active session, never to an older archive:
            # a still-open tab for another video must fail its stale save.
            state = self.write(session, dict(revision=(old['revision'] if old else 0) + 1, project=project, output=path.parent.name))
            return path, state['revision']
