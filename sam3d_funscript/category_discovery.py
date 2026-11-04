"""Conservative discovery: explicit rules, library-wide tests, visual verification."""
import hashlib
import io
from pathlib import Path

from PIL import Image

from .category_manager import evaluate_chain, evaluate_rule, rule_chain, validate_rule
from .category_corrections import validation_failure
from .category_vision import propose_categories, verify_member, MIN_CONFIDENCE, VERSION
from .civitai_library import category_name
from .series_vision import digest, frame_sheet


def discovery_parent(snap, value):
    """A category folder is a destination even without its own saved rule."""
    if not isinstance(value,str) or not value.strip():
        raise ValueError('Choose where new subcategories should go: Options → Under category.')
    path=category_name(value.strip())
    saved=next((c for c in snap['categories'] if c['path'].casefold()==path.casefold()),None)
    if saved is not None: return saved
    paths={c['path'] for c in snap['categories']}
    paths.update(p for row in snap['rows'].values() for p in row['current'])
    for existing in list(paths):
        paths.update(p.as_posix() for p in Path(existing).parents if p.as_posix()!='.')
    existing=next((p for p in sorted(paths) if p.casefold()==path.casefold()),None)
    if existing is None: raise ValueError('Choose an existing parent in Options → Under category. New parent folders can be added in the category list.')
    return dict(path=existing,rule=validate_rule({}),enabled=True,inherit=True)


def validate_proposal(proposal, snap, settings):
    result = dict(proposal,ready=False,issues=[],matches=[],overlaps=[])
    issues=result['issues']
    try:
        path=category_name(proposal.get('path'))
        parent=discovery_parent(snap,settings['parent'])['path']
        if Path(path).parent.as_posix()!=parent: raise ValueError('New categories must be direct children of the chosen parent.')
        if any(c['path'].casefold()==path.casefold() for c in snap['categories']) or any(path.casefold() in {p.casefold() for p in r['current']} for r in snap['rows'].values()):
            raise ValueError('That category already exists.')
        rule=validate_rule(proposal.get('rule',{}))
        if not any(rule[k] for k in ('tags_any','tags_all','speech_any','speech_all')): raise ValueError('A new category needs a positive tag or word distinction.')
        vocabulary={t for r in snap['rows'].values() for t in r['tags']}
        if any(t not in vocabulary for k in ('tags_any','tags_all','tags_none') for t in rule[k]): raise ValueError('The proposed rule contains tags absent from this library.')
        candidate=dict(id='proposed',path=path,rule=rule,enabled=True,inherit=True)
        chain=rule_chain(candidate,snap['categories']+[candidate],snap['shared'])
        matches={r['clip'] for r in snap['rows'].values() if not r['ignored'] and
            evaluate_chain(chain,r['tags'],r['timing'],duration=r['duration']) is not None}
        result.update(path=path,rule=rule,matches=sorted(matches))
        if len(matches)<settings['minimum']: issues.append('Too few clips satisfy the full inherited rule.')
        if any(snap['rows'][clip]['speech_state']=='missing' for clip in matches):
            issues.append('Prepare original speech for every matching clip before creating a category.')
        if len(matches)>100: issues.append('The rule matches more than 100 clips. Narrow the distinction before creating a category.')
        examples=proposal.get('examples')
        if not isinstance(examples,list) or any(not isinstance(i,str) for i in examples) or len(set(examples)&matches)<settings['minimum']:
            issues.append('At least the minimum number of example clips must satisfy the rule.')
        for category in snap['categories']:
            if not category['enabled'] or path.startswith(category['path']+'/'): continue
            other_chain=rule_chain(category,snap['categories'],snap['shared'])
            other={r['clip'] for r in snap['rows'].values() if not r['ignored'] and
                evaluate_chain(other_chain,r['tags'],r['timing'],duration=r['duration']) is not None}
            overlap=len(matches&other)
            if overlap: result['overlaps'].append(dict(path=category['path'],clips=overlap,total=len(other)))
            if matches and (len(matches&other)/len(matches|other)>=.8 or category['rule']==rule):
                issues.append('An existing category already covers this rule: '+category['path'])
        # Discovery is not an escape hatch from required spoken words.
        for clip in matches:
            row=snap['rows'][clip]
            evidence=evaluate_chain(chain,row['tags'],row['timing'],duration=row['duration'])
            if not evidence['phrases'] and any(m['evidence']['phrases'] for m in row['matches']):
                issues.append('This proposal would displace a category with matching required words.');break
        result['ready']=not issues
    except (ValueError,TypeError,KeyError) as error: issues.append(str(error))
    return result


def media_identity(audit, row, check):
    key=digest([row['path'],row['source']])
    saved=audit.db.get('identity',key)
    if saved: return saved
    sha=hashlib.sha256()
    with open(row['path'],'rb') as source:
        while chunk:=source.read(1024*1024): check();sha.update(chunk)
    sheet=frame_sheet(row['path'],audit.cache/row['clip'],check)
    with Image.open(io.BytesIO(sheet)) as image:
        hashes=[]
        for index in range(3):
            pixels=list(image.crop((0,index*312+24,384,(index+1)*312)).convert('L').resize((8,8)).getdata())
            mean=sum(pixels)/len(pixels)
            hashes.append(sum((p>=mean)<<bit for bit,p in enumerate(pixels)))
    from .foley import source_stamp
    if source_stamp(row['path'])!=row['source']: raise ValueError('Video changed while checking duplicates.')
    return audit.db.put('identity',key,dict(sha=sha.hexdigest(),visual=hashes))


def distinct_clips(audit, rows, check):
    unique=[]
    for row in rows:
        check();identity=media_identity(audit,row,check)
        if any(identity['sha']==old['identity']['sha'] or row['civitai_id'] and row['civitai_id']==old['civitai_id'] or
               all((a^b).bit_count()<=4 for a,b in zip(identity['visual'],old['identity']['visual'])) for old in unique): continue
        unique.append(dict(clip=row['clip'],civitai_id=row['civitai_id'],identity=identity))
    return [r['clip'] for r in unique]


def discover(audit, snap, results, settings, request, check, progress, *, force=False):
    parent=discovery_parent(snap,settings['parent'])
    parent_chain=rule_chain(parent,snap['categories'],snap['shared'])
    candidates=[r for r in results if r['review']['category'] is None and not validation_failure(r['review']) and r['review']['clear'] and
        r['review']['confidence']>=MIN_CONFIDENCE and r['speech_state']!='missing' and
        all(evaluate_rule(c['rule'],r['tags'],r['timing'],duration=r['duration'],allow_empty=True) is not None for c in parent_chain)]
    if len(candidates)<settings['minimum']: return []
    # Sorting by supported tags keeps similar observations together without quadratic visual comparisons.
    candidates.sort(key=lambda r:(r['review']['supported_tags'],r['clip']))
    proposals=[];seen=set()
    catalogue=[dict(path=c['path'],rule=c['rule'],inherit=c.get('inherit',True),enabled=c['enabled']) for c in snap['categories']]
    for start in range(0,len(candidates),20):
        check();batch=candidates[start:start+20]
        if len(batch)<settings['minimum']: continue
        progress(f'Looking for repeated distinctions · {start+1}–{start+len(batch)} / {len(candidates)} clips…')
        key=digest([VERSION,settings,snap['rules_key'],[(r['key'],r['review']) for r in batch]])
        raw=None if force else audit.db.get('discovery',key)
        if raw is None:
            raw=propose_categories(batch,settings['parent'],catalogue,request)
            audit.db.put('discovery',key,raw)
        for proposed in raw:
            check();signature=digest([proposed.get('path'),proposed.get('rule')])
            if signature in seen: continue
            seen.add(signature)
            proposal=validate_proposal(proposed,snap,settings)
            proposal.update(id=signature,snapshot=snap['token'],verified={},distinct=[],reason=str(proposed.get('reason',''))[:900],
                evidence_snapshot=digest([(clip,r['evidence_key']) for clip,r in sorted(snap['rows'].items())]),
                assignments={clip:snap['rows'][clip]['assignment'] for clip in proposal['matches']})
            if proposal['ready']:
                rows=[snap['rows'][clip] for clip in proposal['matches']]
                proposal['distinct']=distinct_clips(audit,rows,check)
                if len(proposal['distinct'])<settings['minimum']:
                    proposal['issues'].append('Too few distinct videos after identical files, Civitai IDs and near-identical frame samples are grouped.')
                else:
                    for index,row in enumerate(rows):
                        check();progress(f'Verifying {proposal["path"]} · {index+1} / {len(rows)}…')
                        proof_key=digest([VERSION,row['key'],proposal['path'],proposal['rule'],snap['options']])
                        proof=None if force else audit.db.get('verification',proof_key)
                        if proof is None:
                            proof=verify_member(row,dict(path=proposal['path'],reason=proposal['reason'],
                                rules=rule_chain(dict(path=proposal['path'],enabled=True,inherit=True,rule=proposal['rule']),snap['categories'],snap['shared'])),
                                audit.cache,check,request)
                            from .foley import source_stamp
                            if source_stamp(row['path'])!=row['source']: raise ValueError('Clip changed during category verification.')
                            audit.db.put('verification',proof_key,proof)
                        proposal['verified'][row['clip']]=dict(proof,key=row['key'],evidence_key=row['evidence_key'])
                    good={clip for clip,p in proposal['verified'].items() if p['matches'] and p['confidence']>=MIN_CONFIDENCE}
                    if len(good)<.9*len(rows) or len(good&set(proposal['distinct']))<settings['minimum']:
                        proposal['issues'].append('The rule needs at least 90% clear visual agreement and enough distinct verified clips.')
            proposal['ready']=not proposal['issues']
            proposals.append(proposal)
    return proposals
