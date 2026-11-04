"""Audio-sync intervals reserve Main for authoring outside motion tracking."""
from copy import deepcopy

import numpy as np


def regions(plan):
    return [dict(id=r['id'], name=r['name'], start_ms=r['start_ms'], end_ms=r['end_ms'], audio_sync=True)
            for r in plan.get('tracking', []) if r.get('enabled', True) and r.get('audio_sync')]


def subtract(start, end, intervals):
    parts = [(start, end)]
    for a, b in intervals:
        parts = [(x, y) for left, right in parts for x, y in
                 ([(left, right)] if b <= left or a >= right else [(left, min(a, right)), (max(b, left), right)]) if x < y]
    return parts


def apply_regions(project, plan):
    """Clear newly marked intervals once; keep every source curve untouched."""
    marked = regions(plan)
    context = project['metadata'].get('processing_timeline', {})
    previous = context.get('audio_sync_regions', [])
    if marked == previous and (not marked or 'audio_sync_regions' in context):
        return False
    old = [(r['start_ms'], r['end_ms']) for r in previous]
    added = [part for r in marked for part in subtract(r['start_ms'], r['end_ms'], old)]
    if added and any(m.get('locked') for m in project['timeline']['main'].values()):
        raise ValueError('Unlock Main before marking a segment Audio sync; its curve must be cleared there.')
    for axis, main in project['timeline']['main'].items():
        script = project['scripts'][axis]
        actions = script['actions']
        for start, end in added:
            a, b = round(start), min(round(end), round(project['metadata']['duration_ms']))
            if a >= b:
                continue
            value = lambda at: round(float(np.interp(at, [p['at'] for p in actions], [p['pos'] for p in actions])))
            held, resumed = value(max(0, a-1)), value(b)
            points = {p['at']: p['pos'] for p in actions if p['at'] < a or p['at'] >= b}
            if a:
                points[a-1] = held
            points[a] = held
            points[b-1] = held
            points[b] = resumed if b < round(project['metadata']['duration_ms']) else held
            actions = [dict(at=at, pos=pos) for at, pos in sorted(points.items())]
        if added:
            script['actions'] = actions
            for key in ('regions', 'patterns'):
                if key not in main:
                    continue
                main[key] = [{**deepcopy(r), 'start': a, 'end': b}
                             for r in main[key] for a, b in subtract(r['start'], r['end'], added)]
            main.update(assembled=True, edited=True, processing_generated=False)
            project.get('metrics', {}).pop(axis, None)
    project['metadata'] = {**project['metadata'], 'processing_timeline': {
        **context, 'plan': deepcopy(plan), 'audio_sync_regions': marked}}
    return True


def sync_editor(store, state, previous=None):
    """Persist alongside the plan, using the same editor lock as other saves."""
    from .editor import EditorStore, LOCK, same_video, validate
    if not (regions(state['plan']) or regions(previous or {}) or state.get('audio_sync_updated')):
        return False
    session = state.get('editor_session')
    if not session:
        return False
    editors = EditorStore(store.root.parent)
    with LOCK:
        editor = editors.read(session)
        if not editor or not same_video(editor['project'], {'metadata': {'source': state['info']['source']}}):
            return False
        if not apply_regions(editor['project'], state['plan']):
            return False
        validate(editor['project'])
        editor['revision'] += 1
        state['audio_sync_updated'] = dict(revision=state['revision'], editor_revision=editor['revision'])
        before = editors.read(session)
        try:
            editors.write(session, editor)
            store.write(state)
        except Exception:
            editors.write(session, before)
            raise
    return True
