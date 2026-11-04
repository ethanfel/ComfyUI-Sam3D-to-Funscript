"""Compact library evidence for tracking; reads local caches, never runs inference."""
from collections import Counter
import json
from pathlib import Path

from .category_audit_store import AuditStore, observation_key
from .category_corrections import review_provenance, validation_failure
from .category_manager import category_memberships, rule_chain, shared_rule
from .category_ranking import tag_support
from .civitai_library import ID_PATTERN
from .civitai_metadata import CivitaiMetadata, source_tags
from .clip_tags import normalize_tags, tag_fields
from .speech_store import SpeechStore
from .speech_translation import translation_settings
from .reference import digest


EVIDENCE_GUIDANCE = (
    'reviewed_scene is a prior visual review of the whole clip, not necessarily this shot. '
    'Use it to consider the action, then confirm it in the current images. '
    'provisional_scene is a saved model observation awaiting category approval, not a confirmed assignment. '
    'Its supported_tags are suggestions, not changes to the clip tags. It may describe another shot or be wrong. '
    'Applied reviews and current visible evidence take priority; verify provisional observations in the current images. '
    'Tags and Civitai scores can be wrong; scores are weighted votes, not probabilities. '
    'Original speech and cached translations are context, not proof of visible action. '
    'Series membership does not establish identical participants, shots or landmarks. '
    'Never reuse or infer coordinates from this metadata. ')


def review_cache_path(root, folder):
    return Path(root)/'tracking-context'/(digest(folder)+'.json')


class TrackingContext:
    def __init__(self, root, folder, state):
        self.folder, self.state = folder, state
        self.metadata = CivitaiMetadata(root).read()
        self.speech = SpeechStore(root)
        self.audit = AuditStore(root)
        self.categories = state.get('category_manager', {}).get('categories', [])
        self.shared = shared_rule(state)
        self.chains = {c['id']:rule_chain(c, self.categories, self.shared) for c in self.categories if c['enabled']}
        self.series = state.get('civitai_series', {})
        self.series_counts = Counter(s['name'] for s in self.series.values())
        # Verified older reviews can be indexed separately without rewriting a
        # running queue's folder record. The current applied review must match.
        path = review_cache_path(root, folder)
        self.verified_reviews = json.loads(path.read_text()) if path.is_file() else {}

    def for_clip(self, entry, source):
        decision = self.state.get('decisions', {}).get(entry['id'], {})
        entry = {**entry}
        if 'category_paths' in decision: entry['category_paths'] = decision['category_paths']
        paths = category_memberships(entry)
        context = dict(categories=paths[:16], tags=[])
        stamp = {key:source[key] for key in ('size', 'mtime_ns')}
        reviewed = []
        for category in self.categories:
            if category['id'] not in self.chains or category['path'] not in decision.get('category_paths', []): continue
            evidence = decision.get('category_evidence', {}).get(category['id'], {})
            review = evidence.get('visual_review', {})
            provenance = evidence.get('review_context')
            cached = self.verified_reviews.get(entry['id'], {}).get(category['id'], {})
            if provenance is None and cached.get('review') == digest(review): provenance = cached.get('provenance')
            if (provenance != review_provenance(stamp, category['path'], self.chains[category['id']])
                    or not review.get('clear') or review.get('confidence', 0) < .7 or validation_failure(review)
                    or not review.get('observation') or review.get('manual')): continue
            reviewed.append(dict(category=category['path'], observation=review['observation'][:400],
                reason=review.get('reason', '')[:600], confidence=review['confidence'],
                supported_tags=review.get('supported_tags', [])[:8]))
        if reviewed:
            context['reviewed_scene'] = sorted(reviewed, key=lambda r:(-r['confidence'], r['category']))[:2]

        match = ID_PATTERN.search(Path(entry['name']).name)
        identifier = str(entry.get('civitai_id') or (match.group(1) if match else ''))
        remote = source_tags(self.metadata.get(identifier, {}).get('tags'))
        excluded = set(decision.get('tag_excluded', []))
        details = {normalize_tags([tag['name']])[0]:tag for tag in remote if normalize_tags([tag['name']])}
        # Decisions are authoritative when a queued listing predates an edit.
        local = tag_fields(decision)['tags'] if any(k in decision for k in ('tags_manual', 'tag_sources', 'tag_excluded')) else entry.get('tags', [])
        tags = (set(local) | set(details)) - excluded
        relevant = {t for c in self.categories if c['path'] in paths for key in ('tags_any', 'tags_all') for t in c['rule'][key]}
        confirmed = {t for r in context.get('reviewed_scene', []) for t in r['supported_tags']}
        context['tags'] = sorted(tags, key=lambda t:(t not in confirmed, t not in relevant, -tag_support(details.get(t, {}))[0], t))[:60]
        scores = {t:{k:details[t][k] for k in ('score', 'upVotes', 'downVotes', 'automated', 'needsReview') if k in details[t]}
                  for t in context['tags'] if t in details}
        scores = {t:v for t,v in scores.items() if v}
        if scores: context['tag_scores'] = dict(list(scores.items())[:20])

        series = self.series.get(identifier)
        if series:
            context['series'] = dict(name=series['name'][:120], position=series['number'], count=self.series_counts[series['name']])
        timing = self.speech.latest(self.folder, entry['id'], stamp) if self.speech.path.is_file() else None
        translated = None
        if timing:
            context['original_speech'] = dict(language=timing.get('language'), lines=timing['lines'])
            options = translation_settings(self.state.get('category_manager', {}).get('speech_translation'))
            translated = self.speech.translation(self.folder, entry['id'], timing, options['language']) if options['enabled'] else None
            if translated:
                context['translated_speech'] = dict(language=translated['language'], lines=translated['lines'])
        if not reviewed:
            saved = self.audit.get('clip_observation', digest([self.folder,entry['id']]), {})
            evidence_timing = {**timing,'translation':translated} if translated else timing
            provisional = saved.get('review', {})
            if (saved.get('input_key') == observation_key(stamp,tags,details,evidence_timing)
                    and provisional.get('clear') and provisional.get('confidence',0) >= .7 and provisional.get('observation')):
                context['provisional_scene'] = dict(observation=provisional['observation'][:400],
                    confidence=provisional['confidence'], supported_tags=provisional.get('supported_tags',[])[:8])
        return context


def shot_context(context, region):
    """Only send a bounded excerpt overlapping this shot, without mutating the cache."""
    result = {k:v for k,v in context.items() if k not in ('original_speech', 'translated_speech')}
    for key in ('original_speech', 'translated_speech'):
        speech = context.get(key)
        if speech is None: continue
        overlapping = [line for line in speech['lines']
                       if line['end_ms'] > region['start_ms'] and line['start_ms'] < region['end_ms']]
        if key == 'original_speech':
            trimmed = []
            for line in overlapping:
                if not line.get('words'):
                    trimmed.append(line)
                    continue
                words = [w for w in line['words'] if w['end_ms'] > region['start_ms'] and w['start_ms'] < region['end_ms']]
                if words:
                    trimmed.append(dict(start_ms=words[0]['start_ms'], end_ms=words[-1]['end_ms'],
                        text=' '.join(w['text'].strip() for w in words)))
            overlapping = trimmed
        indices = sorted({round(i*(len(overlapping)-1)/5) for i in range(6)}) if len(overlapping) > 6 else range(len(overlapping))
        excerpt = []
        for index in indices:
            line = overlapping[index]
            excerpt.append(dict(start_ms=line['start_ms'], end_ms=line['end_ms'], text=line['text'][:160]))
        result[key] = dict(language=speech['language'], lines=excerpt,
            excerpt_only=len(excerpt) < len(overlapping) or any(len(line['text']) > 160 for line in overlapping))
    return result
