#!/usr/bin/env python3
"""Read approved editor snapshots and compare automatic scene suggestions.

No video decoding, inference, store recovery, or live-state writes. Output
contains aggregate numbers only; media names, notes, and curves stay local.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sam3d_funscript.automatic import candidate_review
from sam3d_funscript.candidate_quality import VERSION


def audit(root, folder):
    state=json.loads((root/'folders'/f'{folder}.json').read_text())
    counts=Counter();seen=set();results=[]
    for clip,decision in sorted(state['decisions'].items()):
        if decision.get('status')!='approved':continue
        counts['approved']+=1
        if decision.get('audio_sync'):counts['audio_sync']+=1;continue
        if decision.get('quality',0)<4:counts['below_four_stars']+=1;continue
        timeline=hashlib.sha256(json.dumps([folder,clip],sort_keys=True).encode()).hexdigest()[:32]
        session=hashlib.sha256(f'{timeline}:motion'.encode()).hexdigest()[:32]
        path=root/'editor_sessions'/f'{session}.json'
        if not path.exists():counts['missing_editor']+=1;continue
        saved=json.loads(path.read_text())
        if saved['revision']!=decision.get('editor_revision'):counts['changed_since_approval']+=1;continue
        project=saved['project'];tl=project.get('timeline',{})
        match=re.search(r'civitai_(\d+)',project['metadata']['source']['path'])
        video=match.group(1) if match else project['metadata']['source']['path']
        if video in seen:counts['duplicate_video']+=1;continue
        seen.add(video);counts['eligible_videos']+=1
        latest=set(tl.get('latest',{}).values());groups={};geometry={}
        for source in tl.get('sources',[]):
            if latest and source['id'] not in latest:continue
            data=source['data'];meta=data.get('metadata',{});region=meta.get('processing_region');old=meta.get('automatic_candidate')
            if not region or not old:continue
            preferred=region['automatic'].get('preferred_anchor','auto')
            if preferred!='auto':counts['sources_with_anchor_override']+=1;continue
            key=source['geometry']
            if key not in geometry:
                g=project if key=='base' else tl['geometries'][key]
                geometry[key]=dict(times_ms=np.asarray(g['times_ms']),segments=np.asarray(g['segments']),pixels=np.asarray(g['pixels']))
            g=geometry[key]
            sequence=SimpleNamespace(**g,valid=np.tile(np.asarray(data['valid'])[:,None],(1,g['pixels'].shape[1])),
                                     metadata=data['metadata'])
            person=data['config']['target_person'];anchor=data['config']['target_anchor']
            current=candidate_review(sequence,region,person,anchor,data)
            groups.setdefault(region['id'],[]).append(dict(id=source['id'],anchor=anchor,person=person,
                region=region,old=old.get('tracking_score',old['score']),new=current['score'],
                old_review=bool(old['review']),new_review=bool(current['review'])))
        for candidates in groups.values():
            if len(candidates)<2:continue
            region=candidates[0]['region'];ids={c['id'] for c in candidates}
            # Only a clear majority from one source is a scene-choice label.
            parts=[r for r in tl.get('main',{}).get('L0',{}).get('regions',[]) if r.get('source') in ids and
                   min(r['end'],region['end_ms'])-max(r['start'],region['start_ms'])>.5*(region['end_ms']-region['start_ms'])]
            if len(parts)!=1:counts['mixed_or_missing_choice']+=1;continue
            chosen=parts[0]['source']
            pick=lambda score: min(candidates,key=lambda c:(-c[score],c[score+'_review'],c['person'],c['anchor']))['id']
            results.append(dict(clip=clip,validation=int(clip[:8],16)%4==0,old=pick('old')==chosen,new=pick('new')==chosen))
    output={'score_version':VERSION,'counts':dict(counts),'splits':{}}
    for name,holdout in [('development',False),('validation',True),('all',None)]:
        rows=[r for r in results if holdout is None or r['validation']==holdout]
        output['splits'][name]=dict(videos=len({r['clip'] for r in rows}),scenes=len(rows),
            old_matches=sum(r['old'] for r in rows),new_matches=sum(r['new'] for r in rows),
            improved=sum(not r['old'] and r['new'] for r in rows),regressed=sum(r['old'] and not r['new'] for r in rows))
    return output


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True,help='Existing sam3d_funscript output directory')
    parser.add_argument('--folder',required=True,help='Registered folder ID')
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    if not re.fullmatch(r'[a-f0-9]{32}',args.folder):parser.error('Invalid folder ID')
    report=json.dumps(audit(args.root,args.folder),indent=2)+'\n'
    if args.output:args.output.write_text(report)
    print(report,end='')


if __name__=='__main__':main()
