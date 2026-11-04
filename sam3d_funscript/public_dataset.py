"""Read-only snapshots of video metadata and saved Main scripts, addressed by Civitai ID."""
import hashlib
import json
import math
import re
import shutil
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from .clip_tags import tag_fields
from .core import SUFFIXES, validate_actions
from .editor import same_video
from .folder_store import FolderStore, VIDEO_EXTENSIONS, identity, motion_session
from .video import fingerprint
from .civitai_metadata import CivitaiMetadata, PUBLIC_FIELDS as CIVITAI_FIELDS, public_fields, merge_fields

SCHEMA = 's3f-public-funscripts/1'
ID_PATTERN = re.compile(r'(?:^|_)civitai_([1-9]\d*)(?:_|\.)', re.I)
PUBLIC_PATH = re.compile(r'(?:README\.md|LICENSE|data/(?:catalog|videos)\.jsonl|index/[a-f0-9]{2}/[a-f0-9]{64}\.json|scripts/[a-f0-9]{2}/[a-f0-9]{64}/[a-f0-9]{64}(?:\.(?:surge|sway|twist|roll|pitch))?\.funscript|audio/[a-f0-9]{2}/[a-f0-9]{64}/[a-f0-9]{64}\.flac)')
VIDEO_FIELDS = ('tags', 'tag_sources', 'audio_sync', 'foley', 'foley_selected_at', 'foley_variants', 'original_category_paths', 'label_category_paths', 'labels_updated_at', 'categories', 'category_paths', *CIVITAI_FIELDS)


def encoded_video_id(identifier):
    identifier = str(identifier)
    if not re.fullmatch(r'[1-9]\d{0,15}', identifier) or int(identifier) > 2**53-1:
        raise ValueError('Use a numeric Civitai video ID.')
    return hashlib.sha256(f'civitai:{identifier}'.encode('utf-8')).hexdigest()


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode('utf-8')


def clean_script(script):
    validate_actions(script['actions'])
    inverted = script.get('inverted', False)
    span = script.get('range', 100)
    if type(inverted) is not bool or type(span) not in (int, float) or not math.isfinite(span) or not 0 <= span <= 100:
        raise ValueError('Invalid funscript range or inversion.')
    return dict(version='1.0', inverted=inverted, range=span,
                actions=[{'at': action['at'], 'pos': action['pos']} for action in script['actions']])


def processing(state, clip, plan):
    batch = state.get('batch') or {}
    if batch.get('stage') in ('queued', 'running') and batch.get('current_id') == clip:
        return True
    if any(item.get('clip') == clip and item.get('state') in ('downloading', 'processing')
           for item in state.get('processing_queue', {}).get('items', [])):
        return True
    return (plan.get('progress') or {}).get('stage') not in (None, 'complete', 'error')


def public_category_path(name, record):
    # A temporary download's directory is bookkeeping, not a category. Only
    # publish its chosen destination; ordinary files use their actual folder.
    value = record.get('category', '') if record.get('temporary') else str(PurePosixPath(name).parent)
    if not isinstance(value, str) or value.startswith(('/', '~')) or '\\' in value:
        return None
    parts = value.split('/')
    if any(not part or part.startswith('.') or ':' in part or any(ord(c) < 32 or ord(c) == 127 for c in part) for part in parts):
        return None
    return '/'.join(parts)


def candidates(state):
    root = Path(state['root']).resolve(strict=True)
    if not root.is_dir():
        raise ValueError('A registered library folder is unavailable.')
    managed = {record['name']: (clip, record) for clip, record in state.get('civitai', {}).items()
               if record.get('state') != 'rejected'}
    paths = root.rglob('*') if state.get('recursive', True) else root.iterdir()
    for path in sorted(paths):
        if path.suffix.lower() not in VIDEO_EXTENSIONS or path.is_symlink() or not path.is_file():
            continue
        if not path.resolve().is_relative_to(root):
            continue
        name = path.relative_to(root).as_posix()
        source = fingerprint(path)
        clip, record = managed.get(name, (identity(source), {}))
        if record and record.get('source') != source:
            clip, record = identity(source), {}
        timeline = identity([state['folder'], clip])
        match = ID_PATTERN.search(path.name)
        identifier = record.get('id') or (match.group(1) if match else None)
        yield dict(clip=clip, source=source, timeline=timeline, name=name, identifier=identifier,
                   category_path=public_category_path(name, record))


def matches_approved_export(decision, video, contents):
    if decision.get('status') != 'approved':
        return False
    video = Path(video)
    paths = {axis: video.with_name(video.stem + SUFFIXES[axis] + '.funscript') for axis in contents}
    if set(decision.get('files', [])) != {path.name for path in paths.values()}:
        return False
    for axis, path in paths.items():
        if path.is_symlink() or not path.is_file():
            return False
        if json_bytes(clean_script(json.loads(path.read_text()))) != contents[axis]:
            return False
    return True


def snapshot_clip(store, state, entry, approved_only=False, min_quality=0, use_folder_approval=True):
    """Never call scan/open/queue recovery: this process must not mutate a live job."""
    clip, timeline = entry['clip'], entry['timeline']
    decision = state.get('decisions', {}).get(clip, {})
    # "ignored" is the persisted Skip for now flag for local review and queues.
    # It does not withdraw an otherwise eligible saved script from publication.
    quality = decision.get('quality', 0)
    if type(quality) is not int or not 0 <= quality <= 5:
        quality = 0
    if quality < min_quality:
        return None, 'quality filter'
    intensity = decision.get('intensity', 0)
    if type(intensity) is not int or not 0 <= intensity <= 5:
        intensity = 0
    session = motion_session(timeline)
    editor_path = store.editors.path(session)
    if not editor_path.is_file():
        return None, 'no generated Main'
    if not entry['identifier']:
        return None, 'missing Civitai ID'
    key = encoded_video_id(entry['identifier'])
    plan = store.plans.read(timeline) or {}
    if processing(state, clip, plan):
        return None, 'processing'
    if (plan.get('progress') or {}).get('stage') == 'error':
        return None, 'failed processing'
    before = editor_path.stat()
    editor = store.editors.read(session)
    project = editor['project']
    intensity_mode = 'auto' if decision.get('intensity_mode') == 'auto' else 'manual'
    if intensity_mode == 'auto':
        from .intensity import estimate_intensity
        intensity = estimate_intensity(project, (plan.get('scene_cuts') or {}).get('times_ms'))['level']
    if not same_video(project, {'metadata': {'source': entry['source']}}):
        return None, 'changed source'
    scripts = project['scripts']
    if not scripts or set(scripts) - set(SUFFIXES):
        raise ValueError('Unknown or missing Main axes.')
    contents = {axis: json_bytes(clean_script(script)) for axis, script in scripts.items()}
    approved = matches_approved_export(decision, entry['source']['path'], contents)
    if approved_only and not approved:
        return None, 'not approved'
    authored = not project['metadata'].get('imported_scripts') and (
        any(main.get('edited') for main in project.get('timeline', {}).get('main', {}).values())
        or bool(project.get('audio_patterns', {}).get('sections')))
    generated = bool(plan.get('project_path')) and not plan.get('editor_only', False)
    if not (approved or generated or authored):
        return None, 'no generated Main'
    if generated and plan.get('result_current') is False:
        return None, 'outdated processing result'
    checksums = {axis: hashlib.sha256(content).hexdigest() for axis, content in contents.items()}
    info = plan.get('info') or {}
    duration = info.get('end_ms', project['metadata'].get('duration_ms'))
    if type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
        raise ValueError('Missing video duration.')
    variant_id = hashlib.sha256(json_bytes({'scripts': checksums, 'duration_ms': duration})).hexdigest()
    files, axes = {}, {}
    for axis, content in contents.items():
        name = f'scripts/{key[:2]}/{key}/{variant_id}{SUFFIXES[axis]}.funscript'
        files[name] = content
        actions = scripts[axis]['actions']
        axes[axis] = dict(path=name, sha256=checksums[axis], action_count=len(actions),
                          start_ms=actions[0]['at'], end_ms=actions[-1]['at'])
    after = editor_path.stat()
    latest = store.read(state['folder'])
    latest_plan = store.plans.read(timeline) or {}
    if ((before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size)
            or latest.get('decisions', {}).get(clip, {}) != decision or latest_plan != plan
            or latest.get('civitai', {}).get(clip, {}) != state.get('civitai', {}).get(clip, {})
            or processing(latest, clip, latest_plan)
            or approved != matches_approved_export(latest.get('decisions', {}).get(clip, {}), entry['source']['path'], contents)
            or fingerprint(entry['source']['path']) != entry['source']):
        return None, 'changed during snapshot'
    variant = dict(**tag_fields(decision), variant_id=variant_id, review_status='approved' if approved and use_folder_approval else 'draft', quality=quality,
                   audio_sync=decision.get('audio_sync') is True, intensity=intensity, intensity_mode=intensity_mode,
                   duration_ms=duration, timing='video-relative-ms', scripts=axes,
                   category_paths=[entry['category_path']] if entry.get('category_path') else [])
    return (key, str(entry['identifier']), variant, files), None


def dataset_card(video_count, variant_count, use_folder_approval=True):
    review_note = ('Review labels follow matching approved folder exports. The publisher must have reviewed those scripts.'
                   if use_folder_approval else
                   '**All variants are unvalidated drafts.** Local “Approve & save” actions and quality ratings do not mark them as validated in this dataset.')
    return f'''---
license: gpl-3.0
pretty_name: Civitai motion scripts
tags:
- funscript
- motion
- civitai
configs:
- config_name: default
  data_files:
  - split: train
    path: data/catalog.jsonl
- config_name: videos
  data_files:
  - split: train
    path: data/videos.jsonl
---

# Civitai motion scripts

{video_count} Civitai video IDs and {variant_count} saved Main variants. All available
axes are exported. The funscripts and dataset metadata are licensed under
GNU GPL version 3 (see LICENSE). This license does not cover the linked videos.

{review_note}

## Look up a video

Compute the lowercase hexadecimal SHA-256 of UTF-8 `civitai:<decimal video ID>`,
without whitespace or leading zeroes. Request `index/<first two hash characters>/<hash>.json`.
The index lists script variants and a preferred variant (approved first, then
highest quality; ties use the variant hash). Check `review_status` before using a
draft. Quality is the author's 0–5 rating; 0 means unrated. Hashes provide stable
names, not anonymity: numeric Civitai IDs are present in the index and catalog.

Each variant and catalog row includes `tags` (normalized lowercase labels) and
`tag_sources` (civitai, local, manual, curve). The curve source can label a clean
automatic draft; it does not approve a script. Automatic tags are suggestions, not verified
identities or motion descriptions. User removals are excluded from export. The
per-video index also includes tags from local copies without a usable script.

`data/videos.jsonl` is a separate video catalog: one row per Civitai ID, including
clips with no funscript. Rows contain `video_key`, `civitai_id`, `index_path`,
`tags`, `tag_sources`, `categories`, `category_paths`, `audio_sync` and `has_script`.
Tags and Audio sync do not require a script or imply approval. Join this catalog
to script rows by `video_key` or `civitai_id`. Folder categories remain separate
from tags. Metadata is combined across local copies of the same Civitai ID.
The video catalog is also available as the Hugging Face `videos` configuration.

Video rows, indexes and script variants also include `creator_username`, `post_id`
and `civitai_metadata`. Unknown creator/post values are null. Source details can
include `created_at`, `width`, `height`, `base_model`, `model_version_ids`,
`content_rating`, `stats`, `site`, `fetched_at`, `video_url`, `post_url` and
`creator_url`. These are cached public API observations, not inferred identities;
counts and links may change. Missing metadata can be recovered for old downloads
through the Civitai browser's Library metadata controls before the next upload.

When `has_script` is false, the index has `variants: []` and
`preferred_variant: null`. There are no synthetic script rows or approval labels.
`data/catalog.jsonl` remains one row per actual script variant for compatibility.
New video labels also refresh retained older script records, without changing
their curves, hashes, quality ratings or approval status.

Each variant and catalog row includes `audio_sync`, the author's checkbox label
for audio synchronization. The video catalog exports this label even without a
script. It is independent of quality and review status;
`false` (or a missing field in older exports) means unmarked, not a failed sync test.
Identical script copies combine this label: it is `true` if any copy is marked.

`intensity` is a 1–5 motion intensity rating: 1 very gentle, 2 gentle,
3 moderate, 4 strong, 5 very strong. Zero (or a missing field in older exports)
means unrated. It is independent of quality, audio synchronization and validation;
it is not a device speed or physical measurement. Identical script copies use the
highest assigned intensity; unrated copies do not erase a rating. Changing
intensity does not change the script or variant hash. `intensity_mode` is `manual`
for an author's rating or `auto` for a curve estimate from Main L0. Automatic
values are recalculated from the exported curve; they are not a human review.
Older exports without this field contain manual ratings. Ties between identical
copies prefer the manual rating's mode.

Download the chosen axis at `variant.scripts.L0.path` (or another axis), and verify
its `sha256`. Pin all downloads to the same Hugging Face commit to keep a consistent
snapshot. The catalog is JSON Lines, one row per variant. `manifest.json` documents
the schema, counts and SHA-256 of every managed file.

## Categories

Each catalog row and variant includes `categories` (final folder names, such as
`dance`) and `category_paths` (folders relative to the library, such as
`September_2026/dance`). Each video's index includes the union across its variants.
Identical scripts found in several folders retain all their categories without
duplicating the scripts or changing their hashes. These are the publisher's folder
labels, not Civitai tags or validation status.

Files directly in the library root have empty lists. Temporary downloads use their
chosen destination category, if any; internal review directories are never labels.
Older snapshots without these fields can be treated as having empty lists.

## Download a script

```python
import hashlib, json
from huggingface_hub import HfApi, hf_hub_download

repo = "YOUR_ACCOUNT/YOUR_DATASET"
video_id = "142699180"
revision = HfApi().repo_info(repo, repo_type="dataset").sha
key = hashlib.sha256(f"civitai:{{video_id}}".encode()).hexdigest()
def get(path):
    return hf_hub_download(repo, path, repo_type="dataset", revision=revision)
with open(get(f"index/{{key[:2]}}/{{key}}.json")) as file:
    index = json.load(file)
if not index["variants"]:
    raise SystemExit("Video metadata is available; no funscript has been published.")
variant = next(v for v in index["variants"] if v["variant_id"] == index["preferred_variant"])
axis = variant["scripts"]["L0"]
with open(get(axis["path"]), "rb") as file:
    data = file.read()
assert hashlib.sha256(data).hexdigest() == axis["sha256"]
script = json.loads(data)
```

## Timing and review

Actions use integer milliseconds from the local source video's beginning and
positions 0–100. Use the same untrimmed clip and check `duration_ms` before playback.
The Civitai ID identifies an individual media item, not the bytes of a particular
download or edit. `post_id` groups media items uploaded together in a gallery.
Transcodes, cuts and speed changes can affect synchronization. Multiple script
variants for the same video stay separate; axes are never combined across variants.

Only completed saved Main results produce script rows. Identified clips still
contribute video metadata while processing, without Main, or with outdated results.
Clips without a Civitai ID cannot be addressed in this dataset. Skip for now (formerly
Ignore) is a local review choice and does not withdraw saved scripts. Uploads
keep the last published result for a video until a fresh replacement is ready.
Unsaved browser edits and historical source tracks are not included.
Drafts can contain tracking errors or incomplete
coverage and are not automatically approved. An approved result edited afterward
is labelled as a draft until approved again when folder approval labels are enabled.

`foley` is null for original sound, or describes an explicitly selected generated
soundtrack: its dataset-relative `path`, SHA-256, duration, sample rate, prompt
and generation settings. Download that FLAC and play it against the original
Civitai video at the same timestamps; fall back to the original if unavailable.
It does not modify `audio_sync`, script approval, identity or timing.
`foley_variants` lists separately classified takes with audio descriptors, IDs,
`category_paths` and `categories_updated_at`. They share the same video and scripts.
`original_category_paths` keeps physical folders and default-soundtrack labels;
`label_category_paths` identifies Category manager labels, with `labels_updated_at`
so removed labels stay removed on updates. `category_paths` includes all
classifications. Players can select a matching Foley by category,
while `foley` remains the independent default. Empty variant category lists mark
removed assignments and contain no audio path. Unclassified, unselected takes
and short instructions stay local.

Category names and relative category paths are public. No source videos/audio,
thumbnails, original filenames, absolute local paths, private notes,
model caches or API keys are included. Obtain videos separately through Civitai
with the access required by that service. `start_ms` and `end_ms` describe each
axis's action extent, not a claim that every scene has been reviewed.
'''


def merge_video_metadata(left, right):
    selected_at = lambda value: value.get('foley_selected_at', (value.get('foley') or {}).get('selected_at', 0))
    sound = max((left, right), key=selected_at)
    variants = {}
    for variant in [*left.get('foley_variants', []), *right.get('foley_variants', [])]:
        old = variants.get(variant['id'])
        if old is None or variant.get('categories_updated_at', 0) >= old.get('categories_updated_at', 0):
            variants[variant['id']] = variant
    labels = max((left,right), key=lambda value:value.get('labels_updated_at',0))
    label_paths = set(labels.get('label_category_paths', []))
    original_paths = label_paths.copy()
    for value in (left,right):
        original_paths |= set(value.get('original_category_paths', value.get('category_paths', []))) - set(value.get('label_category_paths', []))
    paths = original_paths | {p for take in variants.values() for p in take['category_paths']}
    categories = {PurePosixPath(path).name for path in paths}
    for value in (left, right):
        if 'original_category_paths' not in value: categories.update(value.get('categories', []))
    sources = {source: sorted(set(left.get('tag_sources', {}).get(source, [])) | set(right.get('tag_sources', {}).get(source, [])))
               for source in set(left.get('tag_sources', {})) | set(right.get('tag_sources', {}))}
    return dict(tags=sorted(set(left.get('tags', [])) | set(right.get('tags', []))), tag_sources=sources,
                audio_sync=left.get('audio_sync', False) or right.get('audio_sync', False),
                foley=sound.get('foley'), foley_selected_at=selected_at(sound), foley_variants=list(variants.values()),
                original_category_paths=sorted(original_paths), label_category_paths=sorted(label_paths), labels_updated_at=labels.get('labels_updated_at',0),
                categories=sorted(categories), category_paths=sorted(paths),
                **merge_fields(left,right))


def index_metadata(index):
    if 'tag_sources' in index and 'audio_sync' in index:
        return merge_video_metadata({},index)
    # Old datasets only stored these fields on script variants.
    metadata = merge_video_metadata({}, index)
    for variant in index['variants']:
        metadata = merge_video_metadata(metadata, variant)
    return metadata


def catalog_files(indexes, files):
    """Keep script rows compatible; video rows also cover clips with no script."""
    catalog, videos = [], []
    for key, index in sorted(indexes.items()):
        index.update(index_metadata(index))
        index['variants'].sort(key=lambda v: (v['review_status'] != 'approved', -v['quality'], v['variant_id']))
        index['has_script'] = bool(index['variants'])
        index['preferred_variant'] = index['variants'][0]['variant_id'] if index['variants'] else None
        index_path = f'index/{key[:2]}/{key}.json'
        for variant in index['variants']:
            variant['foley'] = index.get('foley')
            variant['foley_selected_at'] = index.get('foley_selected_at', 0)
            variant['foley_variants'] = index.get('foley_variants', [])
            variant['original_category_paths'] = index.get('original_category_paths', [])
            variant.update({field:index[field] for field in CIVITAI_FIELDS})
            variant.setdefault('categories', sorted({PurePosixPath(path).name for path in variant.get('category_paths', [])}))
            catalog.append(dict(video_key=key, civitai_id=index['civitai_id'], index_path=index_path,
                                preferred=variant['variant_id'] == index['preferred_variant'], **variant))
        files[index_path] = json_bytes(index)
        videos.append(dict(video_key=key, civitai_id=index['civitai_id'], index_path=index_path,
                           has_script=index['has_script'], **{field: index[field] for field in VIDEO_FIELDS}))
    selected_audio = {row['foley']['path'] for row in videos if row.get('foley')}
    selected_audio.update(take['path'] for row in videos for take in row.get('foley_variants', []) if take.get('path'))
    for name in list(files):
        if name.startswith('audio/') and name not in selected_audio: del files[name]
    files['data/catalog.jsonl'] = b''.join(json_bytes(row) for row in catalog)
    files['data/videos.jsonl'] = b''.join(json_bytes(row) for row in videos)
    with_scripts = sum(row['has_script'] for row in videos)
    return dict(videos=len(videos), videos_with_scripts=with_scripts, metadata_only_videos=len(videos) - with_scripts,
                variants=len(catalog), scripts=sum(len(row['scripts']) for row in catalog),
                video_catalog='data/videos.jsonl', review_counts=dict(Counter(row['review_status'] for row in catalog)))


def validate_category(category):
    if (not isinstance(category, str) or not category or category.startswith(('.', '~'))
            or any(c in category for c in '/\\:')
            or any(ord(c) < 32 or ord(c) == 127 for c in category)):
        raise ValueError('Choose one main category, without a path or subfolder.')
    return category


def build_dataset(store_root, destination, *, folders=None, approved_only=False, min_quality=0, use_folder_approval=True, category=None):
    from .dataset_privacy import protected_categories, private_category, private_metadata, SIDECAR
    store = FolderStore(store_root)
    destination = Path(destination)
    if destination.exists():
        raise ValueError('Choose a new snapshot directory; existing exports are kept.')
    if type(min_quality) is not int or not 0 <= min_quality <= 5:
        raise ValueError('Quality must be between 0 and 5.')
    if category is not None:
        validate_category(category)
    folder_ids = folders if folders is not None else [p.stem for p in sorted((store.root / 'folders').glob('*.json'))]
    if not folder_ids:
        raise ValueError('No registered Folder workspaces found in this store.')
    indexes, files, skipped = {}, {}, []
    protected_names, protected_keys = set(), set()
    civitai_metadata=CivitaiMetadata(store_root).read()
    for folder in dict.fromkeys(folder_ids):
        state = store.read(folder)
        privacy = protected_categories(store_root, folder) if category is None else []
        protected_names.update(privacy)
        if category is not None:
            state = {**state, 'recursive': True}
        for entry in candidates(state):
            decision = state.get('decisions', {}).get(entry['clip'], {})
            sound = state.get('foley', {}).get('clips', {}).get(entry['clip'], {})
            if privacy and (private_category(entry.get('category_path'), privacy) or
                            private_metadata(decision, privacy) or private_metadata(sound, privacy)):
                if entry.get('identifier'): protected_keys.add(encoded_video_id(entry['identifier']))
                skipped.append(dict(folder=folder, name=entry['name'], reason='encrypted category'))
                continue
            label_paths = [p for p in decision.get('category_paths', []) if category is None or p.split('/')[0] == category]
            original_in_scope = category is None or (entry.get('category_path') or '').split('/')[0] == category or bool(label_paths)
            sound = state.get('foley', {}).get('clips', {}).get(entry['clip'], {})
            stamp = {k: entry['source'][k] for k in ('size', 'mtime_ns')}
            if not original_in_scope and not any(t.get('source') == stamp and any(p.split('/')[0] == category for p in t.get('category_paths', [])) for t in sound.get('takes', [])):
                continue
            try:
                item, reason = snapshot_clip(store, state, entry, approved_only, min_quality, use_folder_approval)
            except (ValueError, KeyError, TypeError, OSError) as error:
                item, reason = None, f'invalid or unavailable result: {type(error).__name__}'
            if item is None:
                skipped.append(dict(folder=folder, name=entry['name'], reason=reason))
            if reason in ('changed during snapshot', 'changed source', 'quality filter') or approved_only and item is None:
                continue
            try:
                key = encoded_video_id(entry['identifier'])
                decision = state.get('decisions', {}).get(entry['clip'], {})
                original_paths = sorted(set(label_paths) | ({entry['category_path']} if entry.get('category_path') and (category is None or entry['category_path'].split('/')[0]==category) else set()))
                metadata = dict(**tag_fields(decision), audio_sync=decision.get('audio_sync') is True,
                                original_category_paths=original_paths, category_paths=original_paths,
                                label_category_paths=label_paths, labels_updated_at=decision.get('categories_updated_at',0))
                metadata.update(public_fields(civitai_metadata.get(str(entry['identifier']))))
                metadata['foley_selected_at'] = state.get('foley', {}).get('clips', {}).get(entry['clip'], {}).get('selected_at', 0)
                from .foley import export_audio, export_classifications
                metadata['foley_variants'], audio_files, errors = export_classifications(store_root,state,entry['clip'],key,entry['source'],category=category)
                files.update(audio_files)
                skipped.extend(dict(folder=folder,name=entry['name'],reason=error) for error in errors)
                metadata['category_paths'] = sorted(set(original_paths) | {p for take in metadata['foley_variants'] for p in take['category_paths']})
                metadata['categories'] = sorted({PurePosixPath(path).name for path in metadata['category_paths']})
                if not original_in_scope and not metadata['category_paths']: continue
                try:
                    # A category-only export gets its matching soundtrack. This
                    # also lets older players use the correct Foley for that export.
                    matching = next((t for t in metadata['foley_variants'] if t['id'] == sound.get('selected') and t.get('path')), None)
                    if not original_in_scope:
                        matching = matching or next(t for t in metadata['foley_variants'] if t.get('path'))
                        metadata['foley'], audio_files = matching, {}
                        metadata['foley_selected_at'] = matching['categories_updated_at']
                    else:
                        metadata['foley'], audio_files = export_audio(store_root,state,entry['clip'],key,entry['source'])
                    files.update(audio_files)
                except (ValueError,OSError,KeyError):
                    metadata['foley'] = None
                    skipped.append(dict(folder=folder,name=entry['name'],reason='selected Foley unavailable; original retained'))
            except (ValueError, TypeError):
                continue
            index = indexes.setdefault(key, dict(schema=SCHEMA, video_key=key, civitai_id=str(entry['identifier']), variants={}))
            index.update(merge_video_metadata(index, metadata))
            if item is None:
                continue
            key, identifier, variant, contents = item
            variant['category_paths'] = metadata['category_paths']
            prior = index['variants'].get(variant['variant_id'])
            category_paths = set(variant['category_paths']) | set(prior['category_paths'] if prior else [])
            tag_sources = {source: sorted(set(variant['tag_sources'].get(source, [])) | set((prior or {}).get('tag_sources', {}).get(source, []))) for source in set(variant['tag_sources']) | set((prior or {}).get('tag_sources', {}))}
            audio_sync = variant['audio_sync'] or bool(prior and prior['audio_sync'])
            rank = lambda value: (value['review_status'] == 'approved', value['quality'])
            intensity = max(variant['intensity'], prior['intensity'] if prior else 0)
            intensity_mode = variant['intensity_mode']
            if prior and (prior['intensity'] > variant['intensity'] or
                          prior['intensity'] == variant['intensity'] and prior.get('intensity_mode', 'manual') == 'manual'):
                intensity_mode = prior.get('intensity_mode', 'manual')
            if prior is None or rank(variant) > rank(prior):
                index['variants'][variant['variant_id']] = variant
            index['variants'][variant['variant_id']]['category_paths'] = sorted(category_paths)
            index['variants'][variant['variant_id']]['audio_sync'] = audio_sync
            index['variants'][variant['variant_id']]['tag_sources'] = tag_sources
            index['variants'][variant['variant_id']]['tags'] = sorted({tag for tags in tag_sources.values() for tag in tags})
            index['variants'][variant['variant_id']]['intensity'] = intensity
            index['variants'][variant['variant_id']]['intensity_mode'] = intensity_mode
            files.update(contents)
    # A private assignment wins even when the same video also occurs in another workspace.
    for key in protected_keys: indexes.pop(key, None)
    for name in list(files):
        parts = name.split('/')
        if parts[0] in ('scripts', 'audio') and len(parts) > 2 and parts[2] in protected_keys: files.pop(name)
    if not indexes and not protected_names:
        return dict(videos=0, variants=0, scripts=0, skipped=skipped, skip_counts=dict(Counter(s['reason'] for s in skipped)))
    for index in indexes.values():
        index['variants'] = list(index['variants'].values())
    counts = catalog_files(indexes, files)
    files['README.md'] = dataset_card(counts['videos'], counts['variants'], use_folder_approval).encode('utf-8')
    files['LICENSE'] = (Path(__file__).resolve().parents[1] / 'LICENSE').read_bytes()
    manifest = dict(schema=SCHEMA, license='gpl-3.0', created_at=datetime.now(timezone.utc).isoformat(),
                    review_policy='folder-approval' if use_folder_approval else 'all-drafts',
                    **counts, naming='sha256(utf8("civitai:" + decimal_video_id))', catalog='data/catalog.jsonl',
                    files={name: hashlib.sha256(content).hexdigest() for name, content in sorted(files.items())})
    # Write the manifest last: a half-written snapshot cannot pass publication validation.
    destination.mkdir(parents=True)
    for name, content in files.items():
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    if protected_names:
        # Local only: never put protected category names or clip IDs in the public manifest.
        (destination / SIDECAR).write_bytes(json_bytes(dict(categories=sorted(protected_names), video_keys=sorted(protected_keys))))
    (destination / 'manifest.json').write_bytes(json_bytes(manifest))
    return {key: manifest[key] for key in ('videos', 'videos_with_scripts', 'metadata_only_videos', 'variants', 'scripts')} | dict(
        skipped=skipped, skip_counts=dict(Counter(s['reason'] for s in skipped)))


def managed_files(manifest):
    if manifest.get('schema') != SCHEMA or manifest.get('license') != 'gpl-3.0':
        raise ValueError('Not a GPL-3.0 public funscript dataset snapshot.')
    files = manifest.get('files')
    if not isinstance(files, dict) or not {'README.md', 'LICENSE', 'data/catalog.jsonl'} <= files.keys():
        raise ValueError('Incomplete dataset manifest.')
    if any(not PUBLIC_PATH.fullmatch(name) or not isinstance(checksum, str) or not re.fullmatch(r'[a-f0-9]{64}', checksum)
           for name, checksum in files.items()):
        raise ValueError('Invalid public dataset file list.')
    return files


def validate_snapshot(directory):
    root = Path(directory).resolve(strict=True)
    manifest_path = root / 'manifest.json'
    if manifest_path.is_symlink():
        raise ValueError('Dataset files must not be symlinks.')
    manifest = json.loads(manifest_path.read_text())
    for name, checksum in managed_files(manifest).items():
        path = root / name
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError('Dataset files must stay inside the snapshot directory.')
        if hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
            raise ValueError(f'Dataset file changed: {name}. Build a new snapshot.')
    return manifest


def preserve_published_videos(directory, previous, read_previous, destination):
    """Keep published IDs absent from a refresh; replace IDs with a fresh result."""
    root = Path(directory)
    manifest = validate_snapshot(root)
    previous_files = managed_files(previous)
    from .dataset_privacy import read_export_policy, private_metadata
    privacy = read_export_policy(root)

    def old_file(name):
        checksum = previous_files.get(name)
        if checksum is None:
            raise ValueError('Published index references an unmanaged file.')
        content = read_previous(name)
        if hashlib.sha256(content).hexdigest() != checksum:
            raise ValueError(f'Published dataset checksum mismatch: {name}')
        return content

    catalog = [json.loads(line) for line in (root / 'data/catalog.jsonl').read_text().splitlines()]
    current_keys = {row['video_key'] for row in catalog}
    old_catalog = [json.loads(line) for line in old_file('data/catalog.jsonl').splitlines()]
    retained_keys = {row['video_key'] for row in old_catalog} - current_keys
    current_videos = ([json.loads(line) for line in (root / 'data/videos.jsonl').read_text().splitlines()]
                      if 'data/videos.jsonl' in manifest['files'] else catalog)
    previous_videos = ([json.loads(line) for line in old_file('data/videos.jsonl').splitlines()]
                       if 'data/videos.jsonl' in previous_files else old_catalog)
    excluded = set(privacy['video_keys']) | {r['video_key'] for r in old_catalog + previous_videos if private_metadata(r, privacy['categories'])}
    if current_keys & excluded or any(r['video_key'] in excluded for r in current_videos):
        raise ValueError('Public snapshot contains a protected clip. Rebuild the snapshot with current privacy settings.')
    old_catalog = [r for r in old_catalog if r['video_key'] not in excluded]
    previous_videos = [r for r in previous_videos if r['video_key'] not in excluded]
    retained_keys -= excluded
    missing_videos = {row['video_key'] for row in previous_videos} - {row['video_key'] for row in current_videos}
    contents = {name: (root / name).read_bytes() for name in manifest['files']}
    indexes = {row['video_key']: json.loads(contents[f'index/{row["video_key"][:2]}/{row["video_key"]}.json']) for row in current_videos}
    metadata_changed=False
    for old in previous_videos:
        if old['video_key'] not in indexes:continue
        index=indexes[old['video_key']];merged=merge_fields(old,index)
        if any(index.get(field)!=merged[field] for field in CIVITAI_FIELDS):
            index.update(merged);metadata_changed=True
    if not retained_keys and not missing_videos and not metadata_changed:
        return root, manifest, 0
    for key in sorted(retained_keys | missing_videos):
        if not isinstance(key, str) or not re.fullmatch(r'[a-f0-9]{64}', key):
            raise ValueError('Invalid published video key.')
        index_path = f'index/{key[:2]}/{key}.json'
        index = json.loads(old_file(index_path))
        if index['video_key'] != key or encoded_video_id(index['civitai_id']) != key:
            raise ValueError('Published index does not match its video key.')
        metadata = index_metadata(indexes[key]) if key in indexes else index_metadata(index)
        metadata.update(merge_fields(index,metadata))
        index.update(metadata)
        for variant in index['variants']:
            if key in indexes:
                # Refresh video labels even when the curve cannot be re-exported.
                variant.update(metadata)
            variant.setdefault('tags', [])
            variant.setdefault('tag_sources', {})
            variant.setdefault('intensity', 0)
            variant.setdefault('intensity_mode', 'manual')
        if manifest['review_policy'] == 'all-drafts':
            for variant in index['variants']:
                variant['review_status'] = 'draft'
        for variant in index['variants']:
            for script in variant['scripts'].values():
                content = old_file(script['path'])
                if hashlib.sha256(content).hexdigest() != script['sha256']:
                    raise ValueError('Published script does not match its index.')
                contents[script['path']] = content
        for audio in [*([index['foley']] if index.get('foley') else []), *index.get('foley_variants', [])]:
            if not audio.get('path'): continue
            content = contents.get(audio['path'])
            if content is None: content = old_file(audio['path'])
            if hashlib.sha256(content).hexdigest() != audio['sha256']: raise ValueError('Published Foley does not match its index.')
            contents[audio['path']] = content
        indexes[key] = index
    counts = catalog_files(indexes, contents)
    card = contents['README.md'].decode('utf-8')
    contents['README.md'] = re.sub(r'\d+ Civitai video IDs and \d+ saved Main variants',
                                  f'{counts["videos"]} Civitai video IDs and {counts["variants"]} saved Main variants', card).encode('utf-8')
    manifest.update(**counts,
                    files={name: hashlib.sha256(content).hexdigest() for name, content in sorted(contents.items())})
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    for name, content in contents.items():
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    (destination / 'manifest.json').write_bytes(json_bytes(manifest))
    validate_snapshot(destination)
    return destination, manifest, len(retained_keys)


def publish_dataset(directory, repo_id):
    """Only this explicitly called function loads the optional Hub upload client."""
    from huggingface_hub import HfApi, hf_hub_download
    from .encrypted_dataset import CARD, CARD_PATH, MANIFEST, encrypted_files

    manifest = validate_snapshot(directory)
    api = HfApi(endpoint='https://huggingface.co')
    api.create_repo(repo_id, repo_type='dataset', private=False, exist_ok=True)
    info = api.repo_info(repo_id, repo_type='dataset')
    if info.private:
        raise ValueError('Choose a public dataset repository; this repository is private.')
    remote_files = {entry.rfilename for entry in info.siblings}
    def read_previous(name):
        return Path(hf_hub_download(repo_id, name, repo_type='dataset', revision=info.sha,
                                   endpoint='https://huggingface.co')).read_bytes()
    encrypted = None
    if MANIFEST in remote_files:
        encrypted = json.loads(read_previous(MANIFEST))
        if not set(encrypted_files(encrypted)) <= remote_files:
            raise ValueError('Encrypted repository is missing previously published files.')
    with tempfile.TemporaryDirectory(prefix='s3f-public-upload-') as temporary:
        obsolete, retained, previous = [], 0, None
        if 'manifest.json' in remote_files:
            previous = json.loads(read_previous('manifest.json'))
            directory, manifest, retained = preserve_published_videos(directory, previous, read_previous, Path(temporary) / 'dataset')
            obsolete = sorted(managed_files(previous).keys() - manifest['files'].keys())
        elif encrypted is None and remote_files - {'.gitattributes'}:
            raise ValueError('Choose an empty dataset or an earlier public funscript dataset export.')
        old_files = managed_files(previous) if previous else {}
        allowed = [name for name, checksum in manifest['files'].items()
                   if old_files.get(name) != checksum or name not in remote_files]
        uploaded_files = len(allowed)
        unchanged_files = len(manifest['files']) - uploaded_files
        if allowed or obsolete or previous is None or (
                {k:v for k,v in manifest.items() if k != 'created_at'} !=
                {k:v for k,v in previous.items() if k != 'created_at'}):
            allowed.append('manifest.json')
        if encrypted is not None and 'README.md' in encrypted['files']:
            # Migrate legacy encrypted cards in the same commit that adds the public README.
            stage = Path(temporary) / 'mixed'
            for name in allowed:
                target = stage / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(Path(directory) / name, target)
            encrypted['files'].pop('README.md')
            encrypted['files'][CARD_PATH] = hashlib.sha256(CARD).hexdigest()
            (stage / CARD_PATH).parent.mkdir(parents=True, exist_ok=True)
            (stage / CARD_PATH).write_bytes(CARD)
            (stage / MANIFEST).write_bytes(json_bytes(encrypted))
            allowed += [CARD_PATH, MANIFEST]
            directory = stage
        commit = info.sha
        if allowed or obsolete:
            result = api.upload_folder(repo_id=repo_id, repo_type='dataset', folder_path=str(directory),
                allow_patterns=allowed, delete_patterns=obsolete or None,
                parent_commit=info.sha, commit_message=f'Update funscripts: {manifest["videos"]} videos, {manifest["scripts"]} scripts')
            commit = result.oid
    return dict(url=f'https://huggingface.co/datasets/{repo_id}', commit=commit, retained_videos=retained,
                uploaded_files=uploaded_files, unchanged_files=unchanged_files,
                **{key: manifest[key] for key in ('videos', 'variants', 'scripts', 'review_counts')},
                **{key: manifest[key] for key in ('videos_with_scripts', 'metadata_only_videos') if key in manifest})
