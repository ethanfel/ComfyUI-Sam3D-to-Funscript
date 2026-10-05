"""Scene-tag relevance shared by cached and Civitai prompt research."""
from collections import Counter
import math
import re
import unicodedata


def tag_names(values):
    if not isinstance(values, list): return []
    names = set()
    for value in values[:500]:
        name = value.get('name') if isinstance(value, dict) else value
        if not isinstance(name, str) or len(name) > 120 or any(ord(c) < 32 for c in name): continue
        name = ' '.join(unicodedata.normalize('NFKC', name).casefold().replace('_', ' ').split())
        if name: names.add(name)
    return sorted(names)


def clip_context(root, state, entry, path):
    """Snapshot public scene metadata, respecting the user's excluded tags."""
    from .clip_tags import tag_fields
    from .civitai_library import ID_PATTERN
    from .civitai_metadata import CivitaiMetadata, source_tags
    decision = state.get('decisions', {}).get(entry['id'], {})
    tags = set(tag_names(tag_fields(decision)['tags']))
    match = ID_PATTERN.search(path.name)
    identifier = entry.get('civitai_id') or (match.group(1) if match else None)
    try: metadata = CivitaiMetadata(root).read().get(str(identifier), {}) if identifier else {}
    except (OSError, ValueError): metadata = {}
    excluded = set(tag_names(decision.get('tag_excluded', [])))
    remote = [tag for tag in source_tags(metadata.get('tags')) if tag_names([tag]) and tag_names([tag])[0] not in excluded]
    tags.update(tag_names(remote))
    return dict(tags=sorted(tags-excluded), civitai_tags=remote, civitai_id=identifier,
                site=metadata.get('tags_site') or metadata.get('site') or 'civitai.com')


def is_h3(value):
    return isinstance(value, str) and bool(re.search(r'(?i)\b(?:minimax[ _-]*)?h3\b', value))


def identity(item):
    provenance = item.get('provenance') if isinstance(item.get('provenance'),dict) else {}
    key = provenance.get('image_id')
    if key is None:
        match = re.search(r'https://(?:civitai\.com|civitai\.red|civitaired\.com)/images/(\d+)',
                          provenance.get('source_url') or '')
        if match: key = match.group(1)
    return 'civitai:'+str(key) if key is not None else item['id']


def rank_examples(items, scene_tags, focus_tags=(), query='', exclude_id=None, limit=12):
    """Tag overlap first; popularity only breaks equal relevance scores.

    Focus tags are chosen from the video by the vision model. Inverse document
    frequency reduces generic tags' influence; scores are retrieval relevance,
    not an assessment of a video's sound. Missing tags remain explicitly unknown.
    """
    unique = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get('id'), str): continue
        model = item.get('model'); media = item.get('media')
        if not isinstance(model,dict) or model.get('hidden') or not is_h3(model.get('base_model')): continue
        if not isinstance(media,dict) or media.get('type') != 'video': continue
        key = identity(item)
        if exclude_id is not None and key == 'civitai:'+str(exclude_id): continue
        if key not in unique: unique[key] = item
        else:
            # One post may be indexed against multiple LoRAs. Retain its tags.
            unique[key] = {**unique[key], 'tags':tag_names(tag_names(unique[key].get('tags'))+tag_names(item.get('tags')))}
    pool = list(unique.values())
    focus = set(tag_names(list(focus_tags)))
    wanted = set(tag_names(list(scene_tags))) | focus
    frequency = Counter(tag for item in pool for tag in tag_names(item.get('tags')))
    weights = {tag:(1+math.log((len(pool)+1)/(frequency[tag]+1)))*(3 if tag in focus else 1) for tag in wanted}
    total = sum(weights.values()) or 1
    terms = tag_names(query.split())
    ranked = []
    for item in pool:
        tags = tag_names(item.get('tags')); matched = sorted(wanted.intersection(tags))
        text = str(item.get('prompt_excerpt') or item.get('prompt') or '').casefold()
        keyword_matches = [term for term in terms if term in text]
        relevance = dict(score=round(sum(weights[t] for t in matched)/total, 5), matched_tags=matched,
                         focus_matches=sorted(focus.intersection(tags)), tags_available=bool(tags),
                         keyword_matches=keyword_matches, method='weighted_tag_overlap')
        ranked.append({**item, 'tags':tags, 'relevance':relevance})
    def order(item):
        score = (item.get('ranking') or {}).get('score', 0)
        if type(score) not in (int, float) or not math.isfinite(score): score = 0
        return (-item['relevance']['score'], -len(item['relevance']['keyword_matches']), -score, item['id'])
    ranked.sort(key=order)
    # Give the LLM a broad first page while keeping overflow available on
    # subsequent searches. Do not manufacture distinct LoRAs for unknown models.
    output = []
    # Diversity must not promote a zero-overlap post above actual tag matches.
    for matches in (True, False):
        groups = Counter(); selected = []; overflow = []
        for item in ranked:
            if bool(item['relevance']['matched_tags']) != matches: continue
            model = item.get('model') or {}
            group = model.get('sha256') or model.get('civitai_version_id')
            if not group and model.get('name') != model.get('base_model'): group = model.get('name')
            if group and groups[group] >= 2: overflow.append(item)
            else:
                selected.append(item)
                if group: groups[group] += 1
        output.extend(selected+overflow)
    return output[:limit]
