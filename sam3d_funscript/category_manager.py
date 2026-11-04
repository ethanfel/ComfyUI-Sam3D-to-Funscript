"""Explainable category rules and additive classifications; no media moves."""
import copy
from collections import Counter
import hashlib
import json
import math
import re
import time
import unicodedata
import uuid
from pathlib import Path

from .clip_tags import normalize_tags
from .folder_store import FolderStore, LOCK
from .foley import DEFAULTS, source_stamp
from .processing_store import PlanConflict
from .speech_store import SpeechStore
from .speech_translation import translation_settings, needs_translation
from .category_ranking import rank_matches
from .category_media import clip_durations


def words(text):
    return ' '.join(re.findall(r'\w+', unicodedata.normalize('NFKC', text).casefold().replace('_', ' ')))


def speech_status(timing):
    if not timing: return 'missing'
    if timing.get('audio_status') == 'no_audio' or timing.get('note') == 'This video has no original audio track.': return 'no_audio'
    return 'speech' if timing.get('words') else 'no_speech'


def validate_rule(value):
    if not isinstance(value, dict): raise ValueError('Category rules must be an object.')
    rule = {}
    for key in ('tags_any', 'tags_all', 'tags_none', 'speech_any', 'speech_all', 'speech_none'):
        terms = value.get(key, [])
        if not isinstance(terms, list) or len(terms) > 100 or any(not isinstance(t, str) or len(t) > 120 for t in terms):
            raise ValueError('Use up to 100 short tags or phrases per rule field.')
        rule[key] = normalize_tags(terms) if key.startswith('tags_') else sorted({words(t) for t in terms if words(t)})
    rule['combine'] = value.get('combine', 'all')
    rule['speech_state'] = value.get('speech_state', 'any')
    rule['min_probability'] = value.get('min_probability', 0)
    if rule['combine'] not in ('all', 'any'): raise ValueError('Choose all or any rule groups.')
    # Accept old clients/drafts, but words and tags are always requirements now.
    rule['combine'] = 'all'
    if rule['speech_state'] not in ('any', 'speech', 'no_speech', 'no_audio'): raise ValueError('Choose a speech condition.')
    if type(rule['min_probability']) not in (int, float) or not math.isfinite(rule['min_probability']) or not 0 <= rule['min_probability'] <= 1:
        raise ValueError('Word confidence must be between 0 and 1.')
    for key in ('min_duration', 'max_duration'):
        bound = value.get(key)
        if bound is not None and (type(bound) not in (int, float) or not math.isfinite(bound) or bound < 0):
            raise ValueError('Clip length must be a nonnegative number of seconds, or blank.')
        rule[key] = bound
    if rule['min_duration'] is not None and rule['max_duration'] is not None and rule['min_duration'] > rule['max_duration']:
        raise ValueError('Minimum clip length cannot exceed maximum length.')
    return rule


def length_rule(rule):
    return rule.get('min_duration') is not None or rule.get('max_duration') is not None


def evaluate_rule(rule, tags, timing, *, allow_empty=False, duration=None):
    if length_rule(rule):
        if duration is None or not math.isfinite(duration) or duration <= 0: return None
        if rule.get('min_duration') is not None and duration < rule['min_duration']: return None
        if rule.get('max_duration') is not None and duration > rule['max_duration']: return None
    tags = set(normalize_tags(tags))
    if tags.intersection(rule['tags_none']): return None
    needs_speech = bool(rule['speech_none']) or rule['speech_state'] != 'any'
    if needs_speech and timing is None: return None
    if rule['speech_state'] != 'any' and speech_status(timing) != rule['speech_state']: return None
    source_words = (timing or {}).get('words', [])
    text = ' '+ ' '.join(words(w['text']) if w.get('probability', 0) >= rule['min_probability'] else '�' for w in source_words)+' '
    translated=(timing or {}).get('translation',{})
    translated_text=[' '+words(line['text'])+' ' for line in translated.get('lines',[]) if line.get('probability',0)>=rule['min_probability']]
    original_contains = lambda phrase: ' '+phrase+' ' in text
    translated_contains = lambda phrase: any(' '+phrase+' ' in line for line in translated_text)
    contains = lambda phrase: original_contains(phrase) or translated_contains(phrase)
    if any(contains(phrase) for phrase in rule['speech_none']): return None
    tests = []
    if rule['tags_any'] or rule['tags_all']:
        tests.append((not rule['tags_any'] or bool(tags.intersection(rule['tags_any']))) and tags.issuperset(rule['tags_all']))
    if rule['speech_any'] or rule['speech_all']:
        tests.append((not rule['speech_any'] or any(map(contains, rule['speech_any']))) and all(map(contains, rule['speech_all'])))
    if not allow_empty and not tests and rule['speech_state'] == 'any' and not length_rule(rule): return None
    # Also enforce this for already saved rules with legacy combine='any'.
    if tests and not all(tests): return None
    evidence=dict(tags=sorted(tags.intersection(rule['tags_any']+rule['tags_all'])),
                phrases=sorted({p for p in rule['speech_any']+rule['speech_all'] if contains(p)}),
                speech_state=speech_status(timing) if rule['speech_state'] != 'any' else None)
    from_translation=[phrase for phrase in evidence['phrases'] if not original_contains(phrase) and translated_contains(phrase)]
    if from_translation:evidence.update(translated_phrases=from_translation,translation_language=translated['language'])
    if length_rule(rule): evidence['duration'] = dict(seconds=duration, min=rule.get('min_duration'), max=rule.get('max_duration'))
    return evidence


def shared_rule(state):
    return copy.deepcopy(state.get('category_manager',{}).get('shared_rule',
        dict(id='library',path='',scope='library',enabled=True,revision=0,rule=validate_rule({}))))


def rule_chain(category, categories, shared):
    """Ancestor groups remain separate: parent ANY and child ANY must both pass."""
    chain=[category];current=category
    parents={item['path'].casefold():item for item in categories}
    for parent in Path(category['path']).parents:
        if not current.get('inherit',True):break
        current=parents.get(parent.as_posix().casefold())
        if current is None:current={'inherit':True};continue
        chain.append(current)
    if current.get('inherit',True):chain.append(shared)
    return [item for item in reversed(chain) if item['enabled']]


def evaluate_chain(chain, tags, timing, *, duration=None, ignore_tags=False):
    if not any(any(item['rule'][key] for key in ('tags_any','tags_all','speech_any','speech_all')) or item['rule']['speech_state']!='any' or length_rule(item['rule']) for item in chain):return None
    sources=[]
    for item in chain:
        rule=item['rule']
        if ignore_tags: rule=dict(rule,tags_any=[],tags_all=[],tags_none=[])
        result=evaluate_rule(rule,tags,timing,allow_empty=True,duration=duration)
        if result is None:return None
        if ignore_tags: result['tags']=sorted(set(tags).intersection(item['rule']['tags_any']+item['rule']['tags_all']))
        if any(item['rule'][key] for key in ('tags_any','tags_all','tags_none','speech_any','speech_all','speech_none')) or item['rule']['speech_state']!='any' or length_rule(item['rule']):
            sources.append(dict(path=item['path'],scope=item.get('scope','category'),**result))
    evidence=dict(tags=sorted({tag for item in sources for tag in item['tags']}),
                  phrases=sorted({phrase for item in sources for phrase in item['phrases']}),
                  speech_state=next((item['speech_state'] for item in sources if item['speech_state']),None),rule_sources=sources)
    translated=sorted({phrase for item in sources for phrase in item.get('translated_phrases',[])})
    if translated:evidence.update(translated_phrases=translated,translation_language=timing['translation']['language'])
    lengths = [item['duration'] for item in sources if 'duration' in item]
    if lengths:
        evidence['duration'] = dict(seconds=duration, min=max((item['min'] for item in lengths if item['min'] is not None),default=None),
                                    max=min((item['max'] for item in lengths if item['max'] is not None),default=None))
    return evidence


def category_memberships(entry):
    paths = set(entry.get('category_paths', []))
    paths.update(p for take in entry.get('foley_categories', []) for p in take['category_paths'])
    # A temporary download's destination is only a proposal, not a classified example.
    physical = Path(entry['name']).parent.as_posix()
    if not entry.get('civitai_temporary') and physical != '.' and not physical.startswith('.'):
        paths.add(physical)
    return sorted({str(parent) for path in paths for parent in [Path(path), *Path(path).parents] if str(parent) != '.'})


def dominant_tags(entries, paths):
    """Count a tag once per clip; compare category support with the rest of the library."""
    counts = {path:Counter() for path in paths}; totals = Counter(); tagged = Counter()
    global_counts = Counter(); global_tagged = 0
    for entry in entries:
        tags = set(entry['tags']); global_counts.update(tags); global_tagged += bool(tags)
        for path in category_memberships(entry):
            if path not in counts: continue
            totals[path] += 1; tagged[path] += bool(tags); counts[path].update(tags)
    profiles = {}
    for path, tags in counts.items():
        outside = global_tagged-tagged[path]; ranked = []
        for name, count in tags.items():
            share = count/tagged[path]; outside_count = global_counts[name]-count
            outside_share = outside_count/outside if outside else 0
            ranked.append(dict(name=name,count=count,share=round(share,4),outside_count=outside_count,
                               outside_share=round(outside_share,4),
                               recommended=count>=2 and share>=.5 and (not outside or share-outside_share>=.1)))
        ranked.sort(key=lambda row:(-row['count'],row['outside_share'],row['name']))
        recommended = [row['name'] for row in ranked if row['recommended']][:8]
        profiles[path] = dict(clips=totals[path],tagged=tagged[path],outside_tagged=outside,
                              tags=[row for i,row in enumerate(ranked) if i<30 or row['name'] in recommended],
                              total_tags=len(ranked),recommended=recommended)
    return profiles


class CategoryManager:
    def __init__(self, root):
        self.folders = FolderStore(root)
        self.speech = SpeechStore(root)

    def categories(self, state):
        return copy.deepcopy(state.get('category_manager', {}).get('categories', []))

    def rules(self, folder):
        state=self.folders.read(folder)
        return dict(categories=self.categories(state),shared_rule=shared_rule(state),inheritance_supported=True)

    def sorting_transcripts(self, folder, state, transcripts):
        options=translation_settings(state.get('category_manager',{}).get('speech_translation'))
        saved=self.speech.translations(folder,transcripts,options['language']) if options['enabled'] else {}
        return {clip:{**timing,'translation':saved[clip]} if clip in saved else timing for clip,timing in transcripts.items()}

    def save(self, folder, body):
        from .civitai_library import category_name
        if body.get('scope')=='library':
            rule=validate_rule(body.get('rule',{}));enabled=body.get('enabled',True)
            if type(enabled) is not bool:raise ValueError('Enabled must be true or false.')
            with LOCK:
                state=self.folders.read(folder);previous=shared_rule(state)
                if body.get('revision')!=previous['revision']:raise PlanConflict('Library rules changed. Refresh before saving.')
                item=dict(previous,enabled=enabled,rule=rule,revision=previous['revision']+1)
                state.setdefault('category_manager',{})['shared_rule']=item;self.folders.write(state)
            return item
        raw_path = body.get('path')
        path = category_name(raw_path.strip() if isinstance(raw_path,str) else raw_path)
        rule = validate_rule(body.get('rule', {}))
        enabled = body.get('enabled', True)
        if type(enabled) is not bool: raise ValueError('Enabled must be true or false.')
        inherit=body.get('inherit',True)
        if type(inherit) is not bool:raise ValueError('Inherit parent rules must be true or false.')
        with LOCK:
            state = self.folders.read(folder)
            manager = state.setdefault('category_manager', {})
            categories = manager.setdefault('categories', [])
            existing = next((c for c in categories if c['id'] == body.get('id')), None)
            if body.get('id') and existing is None: raise PlanConflict('This category was removed. Refresh the category list.')
            if existing and existing['revision'] != body.get('revision'): raise PlanConflict('This category changed. Reload it before saving.')
            if any(c is not existing and c['path'].casefold() == path.casefold() for c in categories):
                raise ValueError('That category already exists. Select it to edit its rules.')
            item = dict(id=existing['id'] if existing else uuid.uuid4().hex, path=path, enabled=enabled,inherit=inherit,
                        rule=rule, revision=(existing or {}).get('revision', 0)+1)
            if existing:
                old = existing['path']; existing.update(item)
                if old != path:
                    for decision in state['decisions'].values():
                        if old in decision.get('category_paths', []):
                            decision['category_paths'] = sorted({path if p == old else p for p in decision['category_paths']})
                            decision['categories_updated_at'] = time.time()
            else: categories.append(item)
            categories.sort(key=lambda c: c['path'].casefold())
            self.folders.write(state)
        return item

    def delete(self, folder, body):
        with LOCK:
            state = self.folders.read(folder); categories = state.get('category_manager', {}).get('categories', [])
            item = next((c for c in categories if c['id'] == body.get('id')), None)
            if item is None or item['revision'] != body.get('revision'): raise PlanConflict('This category changed. Reload it before deleting.')
            categories.remove(item)
            for decision in state['decisions'].values():
                if item['path'] in decision.get('category_paths', []):
                    decision['categories_updated_at'] = time.time()
                    decision['category_paths'] = [p for p in decision['category_paths'] if p != item['path']]
                decision.get('category_evidence', {}).pop(item['id'], None)
            self.folders.write(state)
        return dict(deleted=item['id'])

    def duplicate(self, folder, body):
        from .civitai_library import category_name
        source = category_name(body.get('source_path'))
        parent = category_name(body.get('target_parent'))
        mode = body.get('mode', 'category')
        if mode not in ('category', 'branch', 'children'): raise ValueError('Choose a category, its branch, or its subcategories.')
        # Include the category inventory already displayed by the UI, without a
        # fresh media scan. Saved rules are always read again under the lock.
        paths = body.get('category_paths', [])
        if not isinstance(paths,list) or len(paths)>10000: raise ValueError('Invalid category inventory.')
        paths = {category_name(path) for path in paths}
        paths.update(parent.as_posix() for path in list(paths) for parent in Path(path).parents if parent.as_posix()!='.')
        with LOCK:
            state = self.folders.read(folder)
            categories = state.setdefault('category_manager', {}).setdefault('categories', [])
            selected = next((item for item in categories if item['path'].casefold() == source.casefold()), None)
            known = {path.casefold():dict(path=path,enabled=False,inherit=True,rule=validate_rule({})) for path in paths}
            known.update({item['path'].casefold():item for item in categories})
            children = sorted((item for item in known.values() if item['path'].casefold().startswith(source.casefold()+'/')),key=lambda item:item['path'].casefold())
            # The open category's edits are included, without altering its saved rule.
            current = dict(path=source,rule=validate_rule(body.get('rule', (selected or {}).get('rule', {}))),
                           enabled=body.get('enabled', (selected or {}).get('enabled', True)),
                           inherit=body.get('inherit', (selected or {}).get('inherit', True)))
            if type(current['enabled']) is not bool or type(current['inherit']) is not bool: raise ValueError('Invalid category options.')
            originals = ([] if mode == 'children' else [current]) + (children if mode != 'category' else [])
            if not originals: raise ValueError('This category has no subcategories to copy.')
            base = parent if mode == 'children' else parent+'/'+source.split('/')[-1]
            copies = []
            for item in originals:
                path = category_name(base + item['path'][len(source):])
                copies.append(dict(id=uuid.uuid4().hex,path=path,revision=1,enabled=item['enabled'],inherit=item.get('inherit',True),rule=copy.deepcopy(item['rule'])))
            existing = set(known)
            collisions = [item['path'] for item in copies if item['path'].casefold() in existing]
            copies = [item for item in copies if item['path'].casefold() not in existing]
            if copies:
                categories.extend(copies);categories.sort(key=lambda item:item['path'].casefold())
                self.folders.write(state)
        return dict(created=copies,skipped=collisions)

    def material(self, folder):
        listing = self.folders.scan(folder); state = self.folders.read(folder)
        if state.get('kind') == 'h3': raise ValueError('Choose a local video library for category rules.')
        from .civitai_library import ID_PATTERN
        from .civitai_metadata import CivitaiMetadata, source_tags, TAG_VERSION
        metadata = CivitaiMetadata(self.folders.root).read()
        for entry in listing['entries']:
            match = ID_PATTERN.search(Path(entry['name']).name)
            identifier = entry.get('civitai_id') or (match.group(1) if match else None)
            remote = source_tags(metadata.get(str(identifier), {}).get('tags'))
            excluded = set(state['decisions'].get(entry['id'], {}).get('tag_excluded', []))
            entry['tags'] = sorted((set(entry['tags']) | set(normalize_tags([t['name'] for t in remote]))) - excluded)
            entry['tag_details'] = {normalize_tags([tag['name']])[0]:tag for tag in remote if normalize_tags([tag['name']]) and normalize_tags([tag['name']])[0] not in excluded}
            entry['civitai_tag_id'] = str(identifier) if identifier else None
            entry['tag_scores_cached'] = bool(identifier and metadata.get(str(identifier), {}).get('tags_version') == TAG_VERSION)
        saved = self.speech.catalogue(folder)
        for clip, record in state.get('foley', {}).get('clips', {}).items():
            legacy = record.get('speech_timing')
            if legacy and clip not in saved:
                saved[clip] = self.speech.put(folder, clip, legacy, replace=False)
        return listing, state, saved

    def status(self, folder):
        with LOCK:
            listing, state, transcripts = self.material(folder)
            translation=translation_settings(state.get('category_manager',{}).get('speech_translation'))
            transcripts=self.sorting_transcripts(folder,state,transcripts)
            durations=clip_durations(self.folders.root,folder,listing['root'],listing['entries'],transcripts)
            rows = []; paths = set()
            for entry in listing['entries']:
                path = Path(listing['root']) / entry['name']
                timing = transcripts.get(entry['id'])
                current = timing is not None and timing.get('source') == source_stamp(path)
                translation_state = 'disabled'
                if translation['enabled']:
                    translation_state = 'missing' if not current else 'ready' if timing.get('translation') else 'missing' if needs_translation(timing,translation) else 'not_needed'
                physical = entry.get('category_hint') if entry.get('civitai_temporary') else str(Path(entry['name']).parent)
                memberships = category_memberships(entry)
                paths.update(memberships)
                labels = state['decisions'].get(entry['id'], {}).get('category_paths', [])
                paths.update(labels)
                paths.update(p for take in entry.get('foley_categories', []) for p in take['category_paths'])
                rows.append(dict(clip=entry['id'],name=entry['name'],tags=entry['tags'],categories=labels,memberships=memberships,
                    duration_seconds=durations[entry['id']],
                    civitai_tag_id=entry['civitai_tag_id'],tag_scores_cached=entry['tag_scores_cached'],
                    folder_category=physical if physical != '.' else '', ignored=entry['status']=='ignored' or entry.get('civitai_set_aside', False),
                    speech_state=speech_status(timing) if current else 'stale' if timing else 'missing',
                    transcript=' '.join(w['text'].strip() for w in (timing or {}).get('words', []))[:800] if current else '',
                    word_count=len((timing or {}).get('words', [])) if current else 0,
                    speech_model=(timing or {}).get('model'), language=(timing or {}).get('language'),
                    translation=' '.join(line['text'] for line in (timing or {}).get('translation',{}).get('lines',[]))[:800] if current else '',
                    translation_language=translation['language'],
                    translation_state=translation_state))
            options = {key:state.get('foley', {}).get('settings', {}).get(key, DEFAULTS[key]) for key in
                       ('speech_model','speech_language','speech_detection','speech_device','speech_batch_size')}
            categories = self.categories(state)
            for path in list(paths)+[category['path'] for category in categories]:
                paths.update(parent.as_posix() for parent in Path(path).parents if parent.as_posix()!='.')
            profiles = dominant_tags(listing['entries'], paths | {c['path'] for c in categories})
            return dict(categories=categories,shared_rule=shared_rule(state),inheritance_supported=True,entries=rows,existing_paths=sorted(paths),tag_profiles=profiles,speech_settings=options,speech_translation=translation,translation_supported=True,
                        database=str(self.speech.path),job=copy.deepcopy(state.get('speech_batch', {'stage':'idle','items':[]})))

    def learn(self, folder, *, exclude_id=None, exclude_path=None, exclude_paths=None):
        """Initialize missing categories and empty rules from classified examples."""
        from .civitai_library import category_name
        if exclude_id is not None and (not isinstance(exclude_id,str) or len(exclude_id)>100):
            raise ValueError('Invalid category to preserve.')
        if exclude_path is not None and (not isinstance(exclude_path,str) or len(exclude_path)>500):
            raise ValueError('Invalid category path to preserve.')
        if exclude_paths is not None and (not isinstance(exclude_paths,list) or any(not isinstance(path,str) or len(path)>500 for path in exclude_paths)):
            raise ValueError('Invalid category paths to preserve.')
        excluded_paths = {path.strip().casefold() for path in exclude_paths or []}
        excluded_paths.add((exclude_path or '').strip().casefold())
        with LOCK:
            listing, state, _ = self.material(folder)
            paths = {p for entry in listing['entries'] for p in category_memberships(entry)}
            categories = state.setdefault('category_manager', {}).setdefault('categories', [])
            paths.update(c['path'] for c in categories)
            profiles = dominant_tags(listing['entries'], paths)
            created = learned = 0
            for path in sorted(paths, key=str.casefold):
                try: category_name(path)
                except ValueError: continue
                category = next((c for c in categories if c['path'].casefold()==path.casefold()), None)
                # Leave both an edited category and a proposed rename/new path alone.
                # The draft can then be saved without conflicting with this operation.
                if path.casefold() in excluded_paths or category and category['id']==exclude_id:
                    continue
                if category is None:
                    category = dict(id=uuid.uuid4().hex,path=path,enabled=True,rule=validate_rule({}),revision=1)
                    categories.append(category); created += 1
                rule = category['rule']
                if any(rule[key] for key in ('tags_any','tags_all','tags_none','speech_any','speech_all','speech_none')) or rule['speech_state']!='any' or length_rule(rule):
                    continue
                tags = profiles[path]['recommended']
                if tags:
                    category['rule'] = validate_rule({**rule,'tags_any':tags})
                    category['revision'] += 1; learned += 1
            categories.sort(key=lambda c:c['path'].casefold())
            self.folders.write(state)
        return dict(created=created,learned=learned)

    def preview(self, folder, clip_ids=None):
        with LOCK:
            listing, state, transcripts = self.material(folder)
            transcripts=self.sorting_transcripts(folder,state,transcripts)
            if clip_ids is not None and (not isinstance(clip_ids, list) or any(not isinstance(c, str) for c in clip_ids)):
                raise ValueError('Choose clips to evaluate.')
            selected = set(clip_ids) if clip_ids is not None else {e['id'] for e in listing['entries'] if e['status']!='ignored' and not e.get('civitai_set_aside')}
            if selected - {e['id'] for e in listing['entries']}: raise PlanConflict('Some selected clips moved or changed. Refresh the library.')
            categories = self.categories(state);shared=shared_rule(state);rows = []
            tag_counts = Counter(tag for entry in listing['entries'] for tag in set(entry['tags']))
            tagged_clips = sum(bool(entry['tags']) for entry in listing['entries'])
            tag_profile = hashlib.sha256(json.dumps([tagged_clips,tag_counts],sort_keys=True).encode()).hexdigest()
            needs_duration=any(length_rule(item['rule']) for item in [shared,*categories])
            durations=clip_durations(self.folders.root,folder,listing['root'],[entry for entry in listing['entries'] if entry['id'] in selected],transcripts) if needs_duration else {}
            chains={category['id']:rule_chain(category,categories,shared) for category in categories if category['enabled']}
            for entry in listing['entries']:
                if entry['id'] not in selected: continue
                stamp = source_stamp(Path(listing['root']) / entry['name'])
                timing = transcripts.get(entry['id'])
                if timing and timing.get('source') != stamp: timing = None
                assigned = state['decisions'].get(entry['id'], {}).get('category_paths', [])
                matches = []
                for category in categories:
                    evidence = evaluate_chain(chains[category['id']], entry['tags'], timing,duration=durations.get(entry['id'])) if category['enabled'] else None
                    if evidence is not None: matches.append(dict(id=category['id'],path=category['path'],evidence=evidence,assigned=category['path'] in assigned))
                matches,ambiguous=rank_matches(matches,entry['tag_details'],tag_counts=tag_counts,tagged_clips=tagged_clips)
                previous=state['decisions'].get(entry['id'],{}).get('category_evidence',{})
                for match in matches:match['needs_update']=bool(previous and set(previous)!={match['id']})
                token = hashlib.sha256(json.dumps(['tag-specificity-5', tag_profile, stamp, durations.get(entry['id']), entry['tags'], entry['tag_details'], timing, categories, shared, assigned], sort_keys=True).encode()).hexdigest()
                rows.append(dict(clip=entry['id'],name=entry['name'],matches=matches,ambiguous=ambiguous,token=token,speech_state=speech_status(timing)))
            return rows

    def apply(self, folder, items):
        if not isinstance(items, list) or not items: raise ValueError('Select suggested matches to apply.')
        if any(not isinstance(i, dict) or not isinstance(i.get('clip'), str) or not isinstance(i.get('categories'), list) for i in items):
            raise ValueError('Invalid category selection.')
        if len({i['clip'] for i in items})!=len(items) or any(len(i['categories'])!=1 or not isinstance(i['categories'][0],str) for i in items):
            raise ValueError('Choose one destination per clip. Use manual assignment for extra labels.')
        with LOCK:
            fresh = {row['clip']:row for row in self.preview(folder, [i['clip'] for i in items])}
            state = self.folders.read(folder); applied = []; conflicts = []
            for item in items:
                row = fresh[item['clip']]; matches = {m['id']:m for m in row['matches']}
                if item.get('token') != row['token'] or any(c not in matches for c in item['categories']):
                    conflicts.append(item['clip']); continue
                decision = state['decisions'].setdefault(item['clip'], {})
                labels = set(decision.get('category_paths', []))
                # Replace only previous rule assignments. Manual and Foley labels
                # have separate ownership and are never removed by auto sorting.
                previous = decision.get('category_evidence', {})
                owned = {category['id']:category['path'] for category in self.categories(state)}
                for category in previous: labels.discard(owned.get(category))
                decision['category_evidence'] = {}
                for category in item['categories']:
                    labels.add(matches[category]['path'])
                    if not matches[category]['assigned'] or category in previous:
                        decision['category_evidence'][category] = dict(**matches[category]['evidence'], updated=time.time())
                decision['category_paths'] = sorted(labels); decision['categories_updated_at'] = time.time(); applied.append(item['clip'])
            self.folders.write(state)
        return dict(applied=applied,conflicts=conflicts)

    def assign(self, folder, clip_ids, category_id, *, remove=False):
        if type(remove) is not bool: raise ValueError('Remove must be true or false.')
        if not isinstance(clip_ids, list) or not clip_ids or any(not isinstance(c, str) for c in clip_ids):
            raise ValueError('Select clips to classify.')
        with LOCK:
            entries = {e['id']:e for e in self.folders.scan(folder)['entries']}
            if set(clip_ids)-entries.keys(): raise PlanConflict('A selected video changed. Refresh the library.')
            state = self.folders.read(folder)
            category = next((c for c in self.categories(state) if c['id'] == category_id), None)
            if category is None: raise ValueError('Choose a category.')
            for clip in set(clip_ids):
                decision = state['decisions'].setdefault(clip, {}); paths = set(decision.get('category_paths', []))
                paths.discard(category['path']) if remove else paths.add(category['path'])
                decision['category_paths'] = sorted(paths); decision['categories_updated_at'] = time.time(); decision.get('category_evidence', {}).pop(category_id, None)
            self.folders.write(state)
        return dict(updated=len(set(clip_ids)))
