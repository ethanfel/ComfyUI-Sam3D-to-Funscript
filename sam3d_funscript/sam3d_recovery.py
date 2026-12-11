"""One cached SAM3D recovery pass after unsuccessful automatic CoTracker review."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from .automatic import candidate_review, prepare_automatic
from .automatic_fallback import clean_candidate, direct_tracking
from .candidate_quality import VERSION as SCORE_VERSION
from .curve_review_evidence import alignment
from .reference import atomic_json, digest
from .timeline import GEOMETRY

VERSION=1


def needs_recovery(region, candidates, row, plan, operation):
    auto=region.get('automatic',{})
    if not (direct_tracking(region) and region['enabled'] and not region.get('audio_sync') and not region['locked'] and auto.get('suggest')
            and auto.get('sam3d_recovery',True) and auto.get('preferred_anchor','auto')=='auto'):return False
    if operation=='selected':
        a,b=plan['selection']
        if b>a:
            if a>region['start_ms'] or b<region['end_ms']:return False
        elif region['id'] not in plan['selected_ids']:return False
    images=[p for p in candidates if p['metadata'].get('image_motion')]
    if any(p['metadata']['processing_coverage']!=[[region['start_ms'],region['end_ms']]] for p in candidates):return False
    if not images:
        scene=row.get('vision_fallback',{})
        single_shot = scene.get('single_shot', 'Different shots' not in scene.get('reason', ''))
        verified_movement = (scene.get('shot_check', {}).get('status') == 'continuous'
                             and scene.get('motion') in ('repeated', 'nonperiodic'))
        return (scene.get('status') in ('review','retained','error') and single_shot
                and scene.get('scene') != 'static' and (scene.get('scene') != 'other' or verified_movement))
    return not any(p['metadata'].get('automatic_candidate',{}).get('eligible',True)
        and p['metadata'].get('motion_validation',{}).get('status')!='review' for p in images)


def recover(info, plan, root, projects, report, model_file, operation, use_cache, run_pose, emit, interrupt):
    root=Path(root);directory=root/'sam3d-recovery';index_path=directory/'index.json'
    index=json.loads(index_path.read_text()) if index_path.is_file() else {}
    rows={r['id']:r for r in report['regions']};work=[];cancelled=False

    def check():
        nonlocal cancelled
        if interrupt:
            try:interrupt()
            except BaseException:cancelled=True;raise

    for region in plan['tracking']:
        candidates=[p for p in projects if p['metadata']['processing_region']['id']==region['id']]
        row=rows.get(region['id'],{})
        if not needs_recovery(region,candidates,row,plan,operation):continue
        check()
        poses=[p for p in candidates if not p['metadata'].get('image_motion')]
        key=digest([VERSION,info['source'],region,model_file])
        item=dict(region=region,candidates=candidates,poses=poses,key=key,row=row)
        previous=index.get(region['id'],{})
        if poses:item['cached']=True
        elif use_cache and previous.get('key')==key and all(Path(p).is_file() for p in previous.get('paths',[])):
            item.update(poses=[json.loads(Path(p).read_text()) for p in previous.get('paths',[])],cached=True,
                        reason=previous.get('reason','Saved recovery reused.'))
            projects.extend(item['poses'])
        work.append(item)
    pending=[item for item in work if not item.get('cached')]
    if pending:
        check();ids={item['region']['id'] for item in pending}
        # Existing regions reserve every interval except the failing shots.
        base={**deepcopy(plan),'tracking':[deepcopy(r) for r in plan['tracking'] if r['id'] not in ids]}
        cuts=dict(source_id=info['source_id'],times_ms=sorted({r[k] for r in plan['tracking'] for k in ('start_ms','end_ms')}),
                  segments=[dict(start_ms=r['start_ms'],end_ms=r['end_ms'],name=r['name']) for r in plan['tracking']])
        try:
            emit('sam3d_recovery','',text=f'CoTracker needs review: trying SAM3D for {len(pending)} shot(s)…')
            prepared,_=prepare_automatic(info,base,cuts,directory,method='sam3d',vision_fallback=False,
                use_cache=use_cache,interrupt=check)
            spans={(i['region']['start_ms'],i['region']['end_ms']):i for i in pending}
            tracking=[]
            for region in prepared['tracking']:
                item=spans.get((region['start_ms'],region['end_ms']))
                if item is None:continue
                region['id']=item['region']['id'];region['name']=item['region']['name']
                # Reuse the author's curve settings, without overwriting detected crops.
                region['settings']=deepcopy(item['region'].get('settings',{}))
                tracking.append(region)
            prepared.update(tracking=tracking,selected_ids=[],selection=[0,0])
            # No vision callback in this nested pose-only pass: recovery cannot recurse.
            result,_=run_pose(prepared,directory/'processing')
            if result:
                for source in result['timeline']['sources']:
                    geometry=result if source['geometry']=='base' else result['timeline']['geometries'][source['geometry']]
                    pose={'schema':result['schema'],**{k:geometry[k] for k in GEOMETRY},**deepcopy(source['data'])}
                    item=next(i for i in pending if i['region']['id']==pose['metadata']['processing_region']['id'])
                    pose['metadata']['processing_anchor']['primary']=False
                    pose['metadata']['method_recovery']=dict(method='sam3d',after='cotracker',key=item['key'])
                    item['poses'].append(pose);projects.append(pose)
        except (OSError,ValueError,RuntimeError,ImportError) as error:
            if cancelled or isinstance(error,InterruptedError):raise
            check()
            for item in pending:item['reason']='SAM3D recovery unavailable: '+str(error)
        for item in pending:
            paths=[]
            for i,pose in enumerate(item['poses']):
                path=directory/(item['key']+f'.{i}.project.json');directory.mkdir(parents=True,exist_ok=True);atomic_json(path,pose);paths.append(str(path))
            index[item['region']['id']]=dict(key=item['key'],paths=paths,reason=item.get('reason','SAM3D recovery saved.'))
        directory.mkdir(parents=True,exist_ok=True);atomic_json(index_path,index)

    review_index=root/'curve-review/index.json'
    reviews=json.loads(review_index.read_text()) if review_index.is_file() else {}
    for item in work:
        region=item['region'];row=item['row'];reason=item.get('reason','All generated curves are kept for comparison.')
        saved=reviews.get(region['id'],{});evidence={}
        if Path(saved.get('path','')).is_file():evidence=json.loads(Path(saved['path']).read_text())
        observations=evidence.get('observations') or evidence.get('proposal',{}).get('observations')
        candidates=[*item['candidates'],*(p for p in item['poses'] if all(p is not old for old in item['candidates']))]
        for pose in item['poses']:
            check_result=alignment(pose,evidence['samples'],observations) if observations and evidence.get('samples') else {'sync':'unclear'}
            pose['metadata']['motion_validation']=dict(version=VERSION,status='kept' if check_result['sync']=='aligned' else 'review',
                sync=check_result['sync'],scope='sampled intervals',reason='SAM3D recovery: '+check_result['sync']+'. '+reason)
            score=pose['metadata']['automatic_candidate']
            if score.get('score_version')!=SCORE_VERSION or not {'jump_fraction','curve_features','inside_fraction'}<=score.keys():
                pixels=np.asarray(pose['pixels'])
                sequence=SimpleNamespace(times_ms=np.asarray(pose['times_ms']),pixels=pixels,
                    segments=np.asarray(pose['segments']),metadata=pose['metadata'],
                    valid=np.tile(np.asarray(pose['valid'],bool)[:,None],(1,pixels.shape[1])))
                refreshed=candidate_review(sequence,pose['metadata']['processing_region'],
                    pose['config']['target_person'],pose['config']['target_anchor'],pose)
                refreshed['suggested']=score.get('suggested',False)
                score.update(refreshed)
            score['eligible']=clean_candidate(score) and check_result['sync'] not in ('inverted','misaligned')
        eligible=[p for p in candidates if p['metadata'].get('automatic_candidate',{}).get('eligible',True)
                  and p['metadata'].get('motion_validation',{}).get('sync') not in ('inverted','misaligned')]
        best=max(eligible,key=lambda p:(p['metadata'].get('motion_validation',{}).get('status') in ('kept','improved'),
                    p['metadata']['automatic_candidate']['score']),default=None)
        if best is not None:
            for p in candidates:
                p['metadata']['processing_anchor']['primary']=p is best
                p['metadata']['automatic_candidate']['suggested']=p is best
            row.update(state='complete',coverage=best['metadata']['processing_coverage']);row.pop('error',None)
        row['sam3d_recovery']=dict(status='selected' if best is not None and any(best is p for p in item['poses']) else 'review',
            candidates=len(item['poses']),cached=bool(item.get('cached')),reason=reason)
        row.setdefault('review',[]).append(f'SAM3D recovery: {len(item["poses"])} candidates kept. '+reason)
