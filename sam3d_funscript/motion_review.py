"""One proposal, at most one retrack, and one final comparison per measured shot."""
from contextlib import ExitStack
from copy import deepcopy
import json
from pathlib import Path

from .automatic_fallback import image_candidate_review
from .curve_refinement import quality, refine, retry_improves, retry_preserves_tracking
from .curve_review_evidence import observe_motion, alignment
from .curve_review_vision import VERSION, review_frames, request_review, inversion_supported
from .image_motion import normalize_motion, track_motion, motion_project
from .reference import atomic_json, digest
from .video import fingerprint
from .vllm_client import CompletionSession, Unavailable


def original_key(project):
    meta=project['metadata']
    return digest([meta['source'],meta['processing_region']['id'],meta['processing_coverage'],project['config'],
        {k:v for k,v in meta['image_motion'].items() if k!='tracking_seconds'},project['scripts'],project['valid'],project['processed'],project['pixels']])


def eligible(region, project, plan, operation):
    settings=project['metadata']['image_motion'];auto=region.get('automatic',{})
    if settings['backend']!='cotracker' or region['locked'] or not region['enabled'] or region.get('audio_sync'):return False
    if not (settings.get('auto_target') or project['metadata'].get('vision_fallback') and auto.get('suggest')):return False
    if project['metadata']['processing_coverage']!=[[region['start_ms'],region['end_ms']]]:return False
    if operation=='selected':
        a,b=plan['selection']
        if b>a:return a<=region['start_ms'] and b>=region['end_ms']
        return region['id'] in plan['selected_ids']
    return True


def review_projects(info, plan, root, projects, report, checkpoint, operation, use_cache, context_loader, emit, interrupt):
    root=Path(root);directory=root/'curve-review';index_path=directory/'index.json'
    index=json.loads(index_path.read_text()) if index_path.is_file() else {}
    regions={r['id']:r for r in plan['tracking']};rows={r['id']:r for r in report['regions']}
    work=[];context_options=None;request=None;cancelled=False

    def check():
        nonlocal cancelled
        if interrupt:
            try:interrupt()
            except BaseException:cancelled=True;raise

    def note(item, status, reason):
        row=rows.get(item['region']['id'])
        if row is not None:
            row['curve_review']=dict(status=status,reason=reason)
            row.setdefault('review',[]).append('Curve review: '+reason)

    def fail(item, error):
        if cancelled or isinstance(error,InterruptedError):raise error
        check();item['record']=dict(status='review',reason=str(error),accepted=False,observations=item.get('observations'))

    # Keep vision warm across CPU-only edits. Actual retracking needs a local
    # GPU handoff, so all retries still run between the two vision batches.
    with ExitStack() as leases:
        for original in list(projects):
            meta=original['metadata']
            if not meta.get('image_motion') or meta.get('motion_review'):continue
            region=regions[meta['processing_region']['id']];base=original_key(original)
            item=dict(original=original,region=region,base=base,candidate=None,record=None)
            previous=index.get(region['id'],{})
            if not eligible(region,original,plan,operation):
                if previous.get('base')==base and Path(previous.get('path','')).is_file():
                    record=json.loads(Path(previous['path']).read_text())
                    if not record.get('accepted') or Path(record['project_path']).is_file():
                        item['record']=record;item['cached']=True;work.append(item)
                continue
            try:
                check()
                if context_options is None:
                    context_options=context_loader();context,options=context_options
                    request=leases.enter_context(CompletionSession(options,check,lambda text:emit('curve_review','',text=text)))
                context,options=context_options
                key=digest([VERSION,base,context,options]);item.update(key=key,path=directory/(key+'.json'))
                if use_cache and item['path'].is_file():
                    record=json.loads(item['path'].read_text())
                    if not record.get('accepted') or Path(record['project_path']).is_file():
                        item['record']=record;item['cached']=True
                if not item.get('cached'):
                    if fingerprint(info['source']['path'])!=info['source']:raise ValueError('Video changed before curve review.')
                    emit('curve_review',region['id'],text=f'{region["name"]}: observing motion before checking the curve…')
                    item['samples']=review_frames(info,original,root,check)
                    item['observations']=observe_motion(item['samples'],request)
                    proposal=request_review(original,item['samples'],context,request,observations=item['observations'])
                    item['proposal']=proposal
                    confirmed=proposal['confidence']>=.85 and proposal['sync']=='aligned'
                    item['record']=dict(status='kept' if confirmed else 'review',reason=proposal['reason'],proposal=proposal,accepted=False)
                    item['record']['samples']=[{k:s[k] for k in ('at_ms','window') if k in s} for s in item['samples']]
                    if not confirmed:item['record']['reason']='Visual timing unconfirmed. '+proposal['reason']
                    if proposal['confidence']>=.85 and proposal['sync']!='unclear':item['pending']=True
            except (OSError,ValueError,Unavailable) as error:fail(item,error)
            work.append(item)

        if any(item.get('pending') and item['proposal'].get('retry') for item in work):
            leases.close();request=None

        for item in work:
            if not item.get('pending'):continue
            original=item['original'];proposal=item['proposal'];region=item['region']
            try:
                check();candidate=original
                retry=proposal.get('retry')
                if retry:
                    settings=normalize_motion({**original['metadata']['image_motion'],'signal':retry['signal'],'seed_ms':retry['at_ms'],
                        'target':retry['target']['point'],'reference':retry['reference']['point']},info)
                    tracking={**deepcopy(region),'method':'image_motion','image_motion':settings}
                    emit('curve_review',region['id'],text=f'{region["name"]}: one CoTracker retry with clearer landmarks…')
                    data=track_motion(info,tracking,root/'image_motion',checkpoint,use_cache,
                        lambda frames:emit('image_tracking',region['id'],frames=frames),check)
                    candidate=motion_project(data,tracking,info,original['metadata']['processing_coverage'],check)
                    candidate['metadata']['processing_region']=deepcopy(region)
                    if original['metadata'].get('vision_fallback'):candidate['metadata']['vision_fallback']=deepcopy(original['metadata']['vision_fallback'])
                    item['attempt']=candidate
                    timing_retry=(proposal['sync']=='misaligned' and retry_preserves_tracking(original,candidate)
                        and alignment(candidate,item['samples'],item['observations'])['sync']=='aligned')
                    if not (retry_improves(original,candidate) or timing_retry):
                        raise ValueError('Retry did not improve measured gaps, jumps or independently checked timing; original kept.')
                    # A different measurement has a new polarity. Verify it as-is;
                    # never transfer an inversion decision made on the old curve.
                else:
                    invert=proposal['invert'] and inversion_supported(original,proposal,item['samples'])
                    if proposal['invert'] and not invert:raise ValueError('Insufficient visual evidence for inversion; original kept.')
                    if proposal['sync']=='misaligned':raise ValueError('Timing needs new tracking; inversion or gain cannot repair it.')
                    if not (invert or proposal['remove_drift'] or proposal['gain']>1):continue
                    candidate=refine(original,invert=invert,gain=proposal['gain'],drift=proposal['remove_drift'])
                if candidate['scripts']==original['scripts']:continue
                item['attempt']=candidate
                item['candidate']=candidate
            except (OSError,ValueError) as error:fail(item,error)

        # A comparison only accepts/rejects; it cannot start another round.
        for item in work:
            if item['candidate'] is None:continue
            try:
                check()
                if request is None:request=leases.enter_context(CompletionSession(context_options[1],check,lambda text:emit('curve_review','',text=text)))
                emit('curve_review',item['region']['id'],text=f'{item["region"]["name"]}: comparing original and corrected curves…')
                verdict=request_review(item['original'],item['samples'],context_options[0],request,candidate=item['candidate'],observations=item['observations'])
                accepted=verdict['winner']=='candidate' and verdict['confidence']>=.85 and verdict['sync']=='aligned'
                original_confirmed=item['proposal']['sync']=='aligned' and item['proposal']['confidence']>=.85
                item['record'].update(verdict=verdict,accepted=accepted,status='improved' if accepted else 'kept' if original_confirmed else 'review',reason=verdict['reason'])
                if accepted:
                    image=item['candidate'];meta=image['metadata']
                    meta['motion_review']=dict(key=item['key'],base=item['base'],accepted=True,proposal=item['proposal'],verdict=verdict)
                    meta['motion_validation']=dict(version=VERSION,status='improved',sync='aligned',scope='sampled intervals',reason=verdict['reason'])
                    if meta.get('automatic_candidate') or meta.get('vision_fallback'):meta['automatic_candidate']=image_candidate_review(image)
                    path=directory/(item['key']+'.project.json');check();directory.mkdir(parents=True,exist_ok=True);atomic_json(path,image)
                    item['record']['project_path']=str(path)
            except (OSError,ValueError,Unavailable) as error:fail(item,error)

    for item in work:
        check();record=item['record']
        if record is None:continue
        if item.get('samples'):
            record['samples']=[{k:s[k] for k in ('at_ms','window') if k in s} for s in item['samples']]
            record['observations']=item.get('observations')
        if not item.get('cached') and item.get('attempt') is not None and not record.get('accepted'):
            attempt=item['attempt'];meta=attempt['metadata']
            meta['processing_anchor']['primary']=False
            meta['motion_review']=dict(key=item['key'],base=item['base'],accepted=False,
                proposal=item.get('proposal'),verdict=record.get('verdict'))
            meta['motion_validation']=dict(version=VERSION,status='review',sync='unclear',scope='sampled intervals',reason=record['reason'])
            if meta.get('automatic_candidate') or meta.get('vision_fallback'):
                meta['automatic_candidate']=image_candidate_review(attempt)
                meta['automatic_candidate'].update(eligible=False,suggested=False)
            path=directory/(item['key']+'.attempt.project.json');directory.mkdir(parents=True,exist_ok=True);atomic_json(path,attempt)
            record['attempt_path']=str(path)
        if not item.get('cached') and 'path' in item:
            if fingerprint(info['source']['path'])!=info['source']:raise ValueError('Video changed during curve review.')
            directory.mkdir(parents=True,exist_ok=True);atomic_json(item['path'],record)
            index[item['region']['id']]=dict(base=item['base'],path=str(item['path']))
            atomic_json(index_path,index)
        note(item,record['status'],record['reason'])
        item['original']['metadata']['motion_validation']=dict(version=VERSION,status='review' if record.get('accepted') else record['status'],
            sync=record.get('proposal',{}).get('sync','unclear'),scope='sampled intervals',reason=record['reason'])
        if record.get('proposal',{}).get('sync') in ('inverted','misaligned') and item['original']['metadata'].get('automatic_candidate'):
            item['original']['metadata']['automatic_candidate']['eligible']=False
        if not record.get('accepted'):
            if record.get('attempt_path') and Path(record['attempt_path']).is_file():
                attempt=json.loads(Path(record['attempt_path']).read_text())
                attempt['metadata']['processing_region']['locked']=item['region']['locked']
                projects.append(attempt)
            continue
        original=item['original'];candidate=json.loads(Path(record['project_path']).read_text())
        candidate['metadata']['processing_region']['locked']=item['region']['locked']
        others=[p for p in projects if p is not original and p['metadata']['processing_region']['id']==item['region']['id']]
        assessment=candidate['metadata'].get('automatic_candidate')
        chosen=original['metadata']['processing_anchor']['primary']
        if assessment:
            chosen=assessment['eligible'] and (chosen or assessment['score']>max((p['metadata']['automatic_candidate']['score'] for p in others),default=-1.))
        if chosen:
            for p in [original,*others]:
                p['metadata']['processing_anchor']['primary']=False
                if 'automatic_candidate' in p['metadata']:p['metadata']['automatic_candidate']['suggested']=False
            original['metadata']['motion_review']=dict(superseded_by=candidate['metadata']['motion_review']['key'])
        candidate['metadata']['processing_anchor']['primary']=chosen
        if assessment:assessment['suggested']=chosen
        projects.append(candidate)
        if chosen and item['region']['id'] in rows:
            row=rows[item['region']['id']];row.update(state='locked' if item['region']['locked'] else 'complete',coverage=candidate['metadata']['processing_coverage'])
            row.pop('error',None)
    # Even rejected measured curves remain source tracks for manual comparison.
    # Only primary candidates contribute to Main; recovery can add another method.
