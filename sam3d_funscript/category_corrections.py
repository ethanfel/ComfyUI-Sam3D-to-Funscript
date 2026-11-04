"""Visual assignments override tag metadata; speech and duration stay mandatory."""
import copy

from .category_manager import evaluate_chain
from .clip_tags import normalize_tags
from .reference import digest


def review_provenance(source, category, chain):
    """Keep applied visual evidence tied to the video and effective category rules."""
    return dict(source={key:source[key] for key in ('size', 'mtime_ns')}, category=category,
                rules=digest([(item['path'], item['rule']) for item in chain]))


def validation_failure(review):
    if review.get('validation_error'): return review['validation_error']
    if review.get('reason','').startswith('The model did not choose an eligible category after retry.'):
        return 'The previous review failed validation. Recheck it to see the specific rule conflict; its original confidence was not saved.'
    return ''


def resolve_category(value, categories):
    """Accept an ID or an unambiguous exact path, never a fuzzy category guess."""
    if not isinstance(value,str): raise ValueError('Return a category ID or exact category path, or null.')
    value=value.strip()
    exact=next((c for c in categories if c['id']==value),None)
    if exact: return exact['id']
    matches=[c for c in categories if c['path'].casefold()==value.casefold()]
    if len(matches)==1: return matches[0]['id']
    raise ValueError('Unknown category selection. Return an ID or exact path from eligible_categories, or null.')


def unmet_tag_rules(chain, tags):
    tags=set(tags);issues=[]
    for source in chain:
        rule=source['rule'];name=source['path'] or 'Library rule'
        missing=sorted(set(rule['tags_all'])-tags)
        if missing: issues.append(name+' requires all tags: '+', '.join(missing))
        if rule['tags_any'] and not tags.intersection(rule['tags_any']):
            issues.append(name+' requires at least one tag: '+', '.join(rule['tags_any']))
        excluded=sorted(tags.intersection(rule['tags_none']))
        if excluded: issues.append(name+' excludes tags still present: '+', '.join(excluded))
    return issues


def prioritized_matches(matches):
    return [m for m in matches if m['evidence']['phrases']] or matches


def tag_state(decision):
    return copy.deepcopy(dict(tags_manual=decision.get('tags_manual'),tag_excluded=decision.get('tag_excluded'),
        visual_review=decision.get('tag_sources',{}).get('visual_review')))


def restore_tags(decision, saved):
    for key in ('tags_manual','tag_excluded'):
        if saved[key] is None: decision.pop(key,None)
        else: decision[key]=copy.deepcopy(saved[key])
    if saved['visual_review'] is None: decision.get('tag_sources',{}).pop('visual_review',None)
    else: decision.setdefault('tag_sources',{})['visual_review']=copy.deepcopy(saved['visual_review'])


def apply_tags(decision, changes):
    added={c['tag'] for c in changes if c['action']=='add'}
    removed={c['tag'] for c in changes if c['action']=='remove'}
    sources=decision.setdefault('tag_sources',{})
    sources['visual_review']=sorted((set(sources.get('visual_review',[]))|added)-removed)
    decision['tags_manual']=sorted(set(decision.get('tags_manual',[]))-removed)
    decision['tag_excluded']=sorted((set(decision.get('tag_excluded',[]))|removed)-added)


def candidates_for(row, categories, corrections=False):
    if not corrections: return prioritized_matches(row['matches'])
    actual=set(row['tags']);matches=[]
    for category in categories:
        if not category.get('enabled',True): continue
        chain=category['chain']
        required={t for c in chain for t in c['rule']['tags_all']}
        excluded={t for c in chain for t in c['rule']['tags_none']}
        any_groups=[set(c['rule']['tags_any']) for c in chain if c['rule']['tags_any']]
        evidence=evaluate_chain(chain,row['tags'],row['timing'],duration=row['duration'],ignore_tags=True)
        if evidence is None: continue
        matches.append(dict(id=category['id'],path=category['path'],evidence=evidence,
            tag_gaps=dict(add_all=sorted(required-actual),add_any=[sorted(g-excluded) for g in any_groups if not (g-excluded)&actual],
                          remove=sorted(actual&excluded))))
    return prioritized_matches(matches)


def corrected_selection(row, categories, category_id, changes, *, corrections=False):
    """Validate the exact proposed changes again both after inference and on apply."""
    candidates=candidates_for(row,categories,corrections)
    category_id=resolve_category(category_id,categories)
    candidate=next((c for c in candidates if c['id']==category_id),None)
    if candidate is None: raise ValueError('Choose an eligible category; required words and duration cannot be overridden.')
    if not isinstance(changes,list) or len(changes)>30: raise ValueError('Return a list of at most 30 explicit tag corrections.')
    if changes and not corrections: raise ValueError('Tag corrections are not enabled for this review.')
    vocabulary=set(row['tags'])|{t for c in categories for source in c['chain'] for key in ('tags_any','tags_all','tags_none') for t in source['rule'][key]}
    tags=set(row['tags']);edits=[];seen=set()
    for change in changes:
        if not isinstance(change,dict): raise ValueError('Each tag correction needs a tag, action and visual reason.')
        names=normalize_tags([change.get('tag')]);action=change.get('action');reason=change.get('reason')
        if len(names)!=1 or names[0] not in vocabulary or action not in ('add','remove') or not isinstance(reason,str) or not reason.strip():
            raise ValueError('Use an existing rule/clip tag and explain the visual evidence for each correction.')
        tag=names[0]
        if tag in seen: raise ValueError('Return each corrected tag once.')
        seen.add(tag)
        if (action=='add')==(tag in tags): continue
        tags.add(tag) if action=='add' else tags.discard(tag)
        edits.append(dict(tag=tag,action=action,reason=reason.strip()[:600]))
    definition=next(c for c in categories if c['id']==category_id)
    evidence=evaluate_chain(definition['chain'],sorted(tags),row['timing'],duration=row['duration'])
    if evidence is None and corrections:
        evidence=evaluate_chain(definition['chain'],sorted(tags),row['timing'],duration=row['duration'],ignore_tags=True)
        if evidence is not None:
            evidence.update(visual_override=True,overridden_tag_rules=unmet_tag_rules(definition['chain'],tags))
    if evidence is None:
        issues=unmet_tag_rules(definition['chain'],tags)
        raise ValueError('Unmet rules after proposed corrections: '+('; '.join(issues) if issues else 'Required speech or duration does not match.'))
    if not corrections:
        eligible_ids={m['id'] for m in candidates}
        children=[c['path'] for c in categories if c['path'].casefold().startswith(definition['path'].casefold()+'/') and
                  c['id'] in eligible_ids and evaluate_chain(c['chain'],sorted(tags),row['timing'],duration=row['duration']) is not None]
        if children: raise ValueError('Choose a matching subcategory instead of its general parent: '+', '.join(children))
    return dict(id=definition['id'],path=definition['path'],evidence=evidence),edits


def parent_only(path, categories):
    return bool(path and any(c.get('enabled',True) and c['path'].casefold().startswith(path.casefold()+'/') for c in categories))


def compact_rule(rule):
    return {k:v for k,v in rule.items() if v and k not in ('combine',) and not (k=='speech_state' and v=='any')}
