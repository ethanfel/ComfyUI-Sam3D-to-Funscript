"""Suggested stars for automatic drafts, separate from the user's review."""
from types import SimpleNamespace
from copy import deepcopy
import hashlib
import json

import numpy as np

from .automatic import candidate_review
from .candidate_quality import VERSION as SCORE_VERSION

VERSION = 5
CLEAN_TAG = 'clean auto draft'
OVERLAP_NOTES = {'Overlapping people may switch identity', 'Person crops overlap; inspect subject assignment'}


def review_pool(decision, status, processing=False, set_aside=False):
    if status!='pending' or processing or set_aside:return None
    suggestion=decision.get('auto_quality') or {}
    if decision.get('curation',{}).get('state')=='manual':return 'manual'
    if (not decision.get('audio_sync') and suggestion.get('version')==VERSION and suggestion.get('selection_best')
            and suggestion.get('level',0)>=4 and suggestion.get('main_ready') and decision.get('auto_tags') not in ('pending','error')):
        return 'candidate'
    return 'manual' if suggestion.get('scenes') or decision.get('batch_result')=='ready' else None


def main_uses_selection(project, selected):
    """A source score alone must not qualify a preserved or edited Main."""
    main=project['timeline'].get('main',{})
    if not main or not project.get('scripts'):return False
    expected=sorted((a,b,s['id']) for s in selected for a,b in s['data']['metadata'].get('processing_coverage',[]))
    if not expected:return False
    for axis in project['scripts']:
        lane=main.get(axis,{})
        if not lane.get('processing_generated') or lane.get('edited') or lane.get('locked'):return False
        actual=sorted((r['start'],r['end'],r['source']) for r in lane.get('regions',[]) if r.get('axis',axis)==axis)
        if actual!=expected:return False
    return True


def scene_rating(candidate, clipped=0):
    f=candidate['curve_features'];score=candidate['score']
    coverage=candidate['inside_fraction'];jumps=candidate['jump_fraction']
    if coverage<.5 or jumps>.08:return 1
    if (score>=.82 and coverage>=.98 and jumps<=.005 and clipped<=.02 and not candidate['review'] and
            f['stroke_strength']>=.75 and f['rhythm']>=.55 and f['regularity']>=.8 and f['smoothness']>=.55):return 5
    if score>=.65 and coverage>=.95 and jumps<=.02 and clipped<=.05 and not set(candidate['review'])-OVERLAP_NOTES and f['stroke_strength']>=.45:return 4
    return 3 if score>=.5 and coverage>=.8 and jumps<=.03 else 2


def candidate_evidence(project):
    """Score current saved sources once, sharing their cached pose arrays."""
    tl=project['timeline'];latest=set(tl.get('latest',{}).values());geometry={};scores={};groups={}
    for source in tl.get('sources',[]):
        if latest and source['id'] not in latest:continue
        data=source['data'];meta=data.get('metadata',{});region=meta.get('processing_region',{})
        if not region.get('automatic'):continue
        # Compare alternatives from the same scene and processed span only.
        key=(region.get('id'),json.dumps(meta.get('processing_coverage',[])))
        groups.setdefault(key,[]).append(source)
        candidate=meta.get('automatic_candidate',{})
        if candidate.get('score_version')!=SCORE_VERSION or 'curve_features' not in candidate:
            if meta.get('vision_fallback'):
                from .automatic_fallback import image_candidate_review
                g=project if source['geometry']=='base' else tl['geometries'][source['geometry']]
                scores[source['id']]=image_candidate_review({**g, **data})
                continue
            key=source['geometry']
            if key not in geometry:
                g=project if key=='base' else tl['geometries'][key]
                geometry[key]=dict(times_ms=np.asarray(g['times_ms']),segments=np.asarray(g['segments']),pixels=np.asarray(g['pixels']))
            g=geometry[key]
            sequence=SimpleNamespace(**g,valid=np.tile(np.asarray(data['valid'])[:,None],(1,g['pixels'].shape[1])),metadata=meta)
            candidate=candidate_review(sequence,region,data['config']['target_person'],data['config']['target_anchor'],data)
        scores[source['id']]=candidate
    return groups,scores


def similar_curves(a,b):
    """Near-identical timing and positions are not competing motion choices."""
    arrays=[]
    coverage=a['data']['metadata']['processing_coverage']
    duration=sum(end-start for start,end in coverage)
    grid=np.concatenate([np.arange(start,end,max(40.,duration/50000)) for start,end in coverage])
    if len(grid)<3:return False
    for source in (a,b):
        actions=source['data']['scripts']['L0']['actions']
        arrays.append(np.interp(grid,[v['at'] for v in actions],[v['pos'] for v in actions]))
    return bool(min(np.std(v) for v in arrays)>2 and np.mean(np.abs(arrays[0]-arrays[1]))<=10
                and np.corrcoef(*arrays)[0,1]>=.95)


def reselect_main(project):
    """Return a revised automatic draft, or None when Main must be preserved.

    Sources/geometry and manual tracks are retained. Regeneration uses the same
    assembly and joins as processing, and never decodes or detects video.
    """
    from .processing_timeline import _assembled_actions
    if not project or not project.get('timeline'):return None
    groups,scores=candidate_evidence(project);selected=[];mapping={}
    tl=project['timeline'];by_id={s['id']:s for s in tl['sources']}
    for sources in groups.values():
        primary=[s for s in sources if s['data']['metadata'].get('processing_anchor',{}).get('primary')]
        if len(primary)!=1:return None
        old=primary[0];selected.append(old)
        region=old['data']['metadata']['processing_region'];auto=region['automatic']
        if region.get('locked') or not auto.get('suggest',True):continue
        preferred=auto.get('preferred_anchor','auto')
        eligible=[s for s in sources if scores[s['id']].get('eligible',True)]
        reviewed={s['data']['metadata'].get('motion_review',{}).get('key') for s in eligible
                  if s['data']['metadata'].get('motion_review',{}).get('accepted')}
        eligible=[s for s in eligible if s['data']['metadata'].get('motion_review',{}).get('superseded_by') not in reviewed]
        if not eligible:continue
        best=min(eligible,key=lambda s:(preferred!='auto' and s['data']['config']['target_anchor']!=preferred,
            s['data']['metadata'].get('motion_validation',{}).get('status')=='review',
            -scores[s['id']]['score'],bool(scores[s['id']]['review']),s['data']['config']['target_person'],s['data']['config']['target_anchor']))
        if best['id']!=old['id']:mapping[old['id']]=best['id']
    if not mapping or not main_uses_selection(project,selected):return None
    if any(s['data']['metadata']['processing_region'].get('locked') for s in selected):return None
    if any(t.get('locked') and t['source'] in {*(s['id'] for s in selected),*mapping.values()} for t in tl.get('tracks',[])):return None
    plan=project['metadata'].get('processing_timeline',{}).get('plan')
    if not plan:return None
    duration=round(project['metadata']['duration_ms'])
    def parts(sources):return sorted([(a,b,s['data']) for s in sources for a,b in s['data']['metadata']['processing_coverage']],key=lambda p:p[0])
    original=parts(selected)
    if any(a[1]>b[0] for a,b in zip(original,original[1:])):return None
    # Protect edits in older sessions even if their generated flag was retained.
    for axis,lane in tl['main'].items():
        if axis not in project['scripts']:continue
        if any(r.get('settings')!=by_id[r['source']]['data']['config']['axis_settings'][axis] for r in lane['regions']):return None
        if project['scripts'][axis]['actions']!=_assembled_actions(original,axis,duration,plan['join_ms'],plan['gap_policy']):return None
    chosen=[by_id[mapping.get(s['id'],s['id'])] for s in selected];selected_ids={s['id'] for s in chosen}
    revised={**project,'scripts':dict(project['scripts']),'metrics':dict(project.get('metrics',{})),
        'timeline':{**tl,'main':deepcopy(tl['main']),'sources':[]}}
    for s in tl['sources']:
        if s['id'] in scores:
            meta=s['data']['metadata'];primary=s['id'] in selected_ids
            s={**s,'data':{**s['data'],'metadata':{**meta,'processing_anchor':{**meta['processing_anchor'],'primary':primary},
                'automatic_candidate':{**scores[s['id']],'suggested':primary}}}}
        revised['timeline']['sources'].append(s)
    for axis in project['scripts']:
        lane=revised['timeline']['main'][axis]
        for r in lane['regions']:
            r['source']=mapping.get(r['source'],r['source'])
            r['settings']=deepcopy(by_id[r['source']]['data']['config']['axis_settings'][axis])
        lane['source']=mapping.get(lane.get('source'),lane.get('source'))
        actions=_assembled_actions(parts(chosen),axis,duration,plan['join_ms'],plan['gap_policy'])
        revised['scripts'][axis]={**project['scripts'][axis],'actions':actions}
        revised['metrics'][axis]={'actions':len(actions),'assembled':True}
    return revised


def suggest_quality(project):
    """Assess the selected sources and their alternatives without editing Main."""
    empty=dict(version=VERSION,level=0,clean=False,main_ready=False,selection_clear=False,selection_best=False,signature=None,anchors=[],scenes=0,reasons=['No automatic draft to assess.'],review_notes=[])
    if not project or not project.get('timeline'):return empty
    groups,scores=candidate_evidence(project);ratings=[];covered=[];reasons=[]
    selected=[s for sources in groups.values() for s in sources if s['data']['metadata'].get('processing_anchor',{}).get('primary')]

    selection_clear=True;selection_best=True
    for source in selected:
        data=source['data'];meta=data['metadata'];region=meta['processing_region'];candidate=scores[source['id']]
        ratings.append(scene_rating(candidate,data.get('metrics',{}).get('L0',{}).get('clipped_fraction',0)))
        reasons.extend(candidate['review'])
        validation=meta.get('motion_validation',{})
        if validation.get('status')=='review':
            ratings[-1]=min(ratings[-1],2)
            reasons.append('Visual timing unconfirmed: '+validation.get('reason','Review the sampled movement against the curve.'))
        if data.get('metrics',{}).get('L0',{}).get('clipped_fraction',0)>.05:reasons.append('Clipped movement needs review.')
        covered.extend(meta.get('processing_coverage',[]))
        if not region['automatic'].get('suggest',True):continue
        preferred=region['automatic'].get('preferred_anchor','auto')
        rivals=[]
        for other in groups[(region.get('id'),json.dumps(meta.get('processing_coverage',[])))]:
            if other['id']==source['id']:continue
            alternate=other['data']
            if preferred!='auto' and alternate['config']['target_anchor']!=preferred:continue
            assessment=scores[other['id']]
            if scene_rating(assessment,alternate.get('metrics',{}).get('L0',{}).get('clipped_fraction',0))>=4:
                if assessment['score']<=candidate['score'] and similar_curves(source,other):continue
                rivals.append((assessment['score'],other))
        if not rivals:continue
        rival_score,rival=max(rivals,key=lambda pair:pair[0])
        # A near tie is a preview note, not a reason to reject a strong winner.
        # A stale primary with a better alternative still needs source selection.
        if rival_score>candidate['score']:selection_best=False
        if rival_score>=candidate['score']-.05:
            selection_clear=False
            def label(item):
                config=item['data']['config'];name=config['target_anchor'].replace('_',' ')
                if config['target_person']!=data['config']['target_person']:name+=f" (person {config['target_person']+1})"
                return name
            chosen,alternative=label(source),label(rival)
            reasons.append(f'{alternative.capitalize()} scores higher than the saved {chosen} choice. Select the best saved curves or compare these sources in Motion Studio.' if rival_score>candidate['score'] else
                           f'{chosen.capitalize()} and {alternative} score similarly. Confirm the selected subject and timing in preview.')
    if not ratings:return empty
    # A strong scene cannot hide a weak scene or an unprocessed portion.
    end=float(project['metadata']['duration_ms']);cursor=0.;missing=0.
    for a,b in sorted(covered):
        a=max(0.,a);b=min(end,b)
        if a>cursor:missing+=a-cursor
        cursor=max(cursor,b)
    missing+=max(0.,end-cursor)
    level=min(ratings)
    if missing>max(1.,end*.01):
        level=min(level,2);reasons.append('Automatic tracking does not cover the whole clip.')
    review_notes=list(dict.fromkeys(reasons))[:8]
    if not reasons:
        reasons=['Clear repeated strokes across all scenes; check timing against the video.' if level==5 else
                 'Usable automatic motion; check the source choice and timing.' if level==4 else
                 'The automatic curve needs a closer review.']
    signature=hashlib.sha256(json.dumps(sorted(s['id'] for s in selected)).encode()).hexdigest()[:24]
    anchors=sorted({s['data']['config']['target_anchor'].replace('_',' ') for s in selected})
    return dict(version=VERSION,level=level,clean=level==5 and selection_clear,selection_clear=selection_clear,selection_best=selection_best,scenes=len(ratings),reasons=list(dict.fromkeys(reasons))[:8],review_notes=review_notes,
        main_ready=main_uses_selection(project,selected),signature=signature,anchors=anchors)
