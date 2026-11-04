"""Explicit, previewed removal from the current Hub revision, never local files."""
import hashlib
import json
from collections import Counter
from pathlib import Path
import re
import uuid

from .encrypted_dataset import MANIFEST, encrypted_files
from .encrypted_videos import (digest_file, encrypt_index, media_content, read_index,
                               receipt_vault, stamp, video_sources, VIDEO_SCHEMA)
from .public_dataset import json_bytes, managed_files
from .reference import atomic_json


def media_owner(metadata):
    return (str(metadata.get('civitai_id') or metadata.get('source_name')),
            metadata.get('kind'), metadata.get('take'))


def cleanup_dataset(store, folder, repo, key, temporary, receipts, update, *, token=None):
    from huggingface_hub import HfApi, hf_hub_download
    api = HfApi(endpoint='https://huggingface.co')
    info = api.repo_info(repo, repo_type='dataset')
    names = {item.rfilename for item in info.siblings}
    stage = Path(temporary)/'cleanup'; stage.mkdir()
    update(stage='scanning')
    sources, skipped = video_sources(store, folder)
    if skipped:
        raise ValueError('Some local media are unavailable or still downloading. Finish or fix them before previewing cleanup.')
    state, vault = receipt_vault(receipts, key)
    source_stamps = []
    current = []
    for number, row in enumerate(sources, 1):
        before = stamp(row['path'])
        signature, checksum = media_content(row, before, vault)
        filename = 'audio.flac' if row['metadata'].get('kind') == 'foley' and row['path'].suffix.lower() == '.flac' else 'video'+row['path'].suffix.lower()
        current.append((signature, dict(row['metadata'], schema=VIDEO_SCHEMA, file=filename, bytes=before['size'], sha256=checksum)))
        source_stamps.append((str(row['path']), before))
        update(current=number)
    local_ids = {str(row['metadata']['civitai_id']) for row in sources if row['metadata'].get('civitai_id')}
    updates, deleted, missing = {}, set(), []

    def download(name, checksum=None):
        path = Path(hf_hub_download(repo, name, repo_type='dataset', revision=info.sha, endpoint='https://huggingface.co'))
        if checksum and digest_file(path) != checksum:
            raise ValueError('Published dataset checksum mismatch: '+name)
        return path

    if 'manifest.json' in names:
        manifest = json.loads(download('manifest.json').read_text())
        files = managed_files(manifest)
        if not set(files) <= names: raise ValueError('Public dataset is missing files. Repair it before cleanup.')
        catalog = [json.loads(line) for line in download('data/catalog.jsonl', files['data/catalog.jsonl']).read_text().splitlines()]
        videos = ([json.loads(line) for line in download('data/videos.jsonl', files['data/videos.jsonl']).read_text().splitlines()]
                  if 'data/videos.jsonl' in files else list({row['video_key']:row for row in catalog}.values()))
        removed = {row['video_key'] for row in videos if str(row['civitai_id']) not in local_ids}
        missing += [dict(kind='public', name='Civitai '+str(row['civitai_id']), categories=row.get('category_paths', []))
                    for row in videos if row['video_key'] in removed]
        if removed:
            videos = [row for row in videos if row['video_key'] not in removed]
            catalog = [row for row in catalog if row['video_key'] not in removed]
            for name in files:
                parts = name.split('/')
                if (parts[0] == 'index' and Path(name).stem in removed or
                        parts[0] in ('scripts','audio') and parts[2] in removed): deleted.add(name)
            updates['data/catalog.jsonl'] = b''.join(json_bytes(row) for row in catalog)
            if 'data/videos.jsonl' in files: updates['data/videos.jsonl'] = b''.join(json_bytes(row) for row in videos)
            with_scripts = len({row['video_key'] for row in catalog})
            manifest.update(videos=len(videos), variants=len(catalog), scripts=sum(len(row['scripts']) for row in catalog),
                            review_counts=dict(Counter(row['review_status'] for row in catalog)))
            if 'videos_with_scripts' in manifest:
                manifest.update(videos_with_scripts=with_scripts, metadata_only_videos=len(videos)-with_scripts)
            card = download('README.md', files['README.md']).read_text()
            updates['README.md'] = re.sub(r'\d+ Civitai video IDs and \d+ saved Main variants',
                f'{len(videos)} Civitai video IDs and {len(catalog)} saved Main variants', card).encode('utf-8')
            manifest['files'] = {name:checksum for name,checksum in files.items() if name not in deleted}
            manifest['files'].update({name:hashlib.sha256(data).hexdigest() for name,data in updates.items()})
            updates['manifest.json'] = json_bytes(manifest)

    remote, owned_indexes, media_deleted, protected = {}, set(), set(), set()
    encrypted_manifest = None
    catalog = {}
    if MANIFEST in names:
        encrypted_manifest = json.loads(download(MANIFEST).read_text())
        remote = encrypted_files(encrypted_manifest)
        if not set(remote) <= names: raise ValueError('Encrypted dataset is missing files. Repair it before cleanup.')
        known = {row['bundle']:row for row in vault['files'].values() if remote.get(row['bundle']) == row['sha256']}
        owners = {}
        for row in vault['files'].values(): owners.setdefault(row['bundle'], set()).add(media_owner(row['metadata']))
        by_content = {(row['metadata']['sha256'], row['metadata']['file']):row for row in known.values()}
        for signature, metadata in current:
            prior = by_content.get((metadata['sha256'], metadata['file']))
            if prior: catalog[signature] = dict(bundle=prior['bundle'], sha256=prior['sha256'], metadata=metadata)
        # Preserve every old copy of content still present, including renamed clips.
        present_content = {(metadata['sha256'], metadata['file']) for _,metadata in current}
        present_owners = {media_owner(metadata) for _,metadata in current}
        media_deleted = {name for name,row in known.items()
                         if (row['metadata']['sha256'], row['metadata']['file']) not in present_content
                         and not owners[name].intersection(present_owners)}
        if media_deleted:
            if len(catalog) != len(current):
                raise ValueError('Sync videos before cleanup: some current media are not backed up with this key yet.')
            for name in encrypted_manifest.get('video_indexes', []):
                path = download(name, remote[name])
                try: index = read_index(path, key)
                except ValueError:
                    # A different key or unknown index cannot establish safe ownership.
                    protected.update(media_deleted); continue
                referenced = {row['bundle'] for row in index['files']}
                if (referenced and referenced <= known.keys()) or name in vault.get('indexes', []) or name == vault.get('video_index'):
                    owned_indexes.add(name)
                else: protected.update(referenced)
            protected &= media_deleted
            media_deleted -= protected
            missing += [dict(kind='encrypted media', name=known[name]['metadata'].get('source_name', name),
                             media_kind=known[name]['metadata'].get('kind'), bytes=known[name]['metadata']['bytes']) for name in sorted(media_deleted)]
            if media_deleted: deleted.update(media_deleted | owned_indexes)

    plan = dict(repo=repo, revision=info.sha, files=sorted(deleted), missing=missing,
                protected_media=len(protected & set(known)) if encrypted_manifest else 0,
                public_clips=sum(row['kind']=='public' for row in missing), media_files=len(media_deleted))
    signature = dict(plan=plan, local=source_stamps, metadata=current,
                     updates={name:hashlib.sha256(data).hexdigest() for name,data in updates.items()}, key_check=vault['check'])
    # The key check is random for an unseen key; a preview alone must not persist credentials.
    # Use the existing receipt vault identity only when this key owns uploaded media.
    if not vault['files']: signature.pop('key_check')
    plan['token'] = hashlib.sha256(json_bytes(signature)).hexdigest()
    if token is None: return plan
    if token != plan['token']:
        raise ValueError('The library or Hugging Face dataset changed since the preview. Preview cleanup again.')
    if not deleted: return {**plan, 'commit':info.sha, 'deleted_files':0}
    latest, skipped = video_sources(store, folder)
    if (skipped or [(str(row['path']), stamp(row['path']), row['metadata']) for row in latest] !=
            [(str(row['path']), before, row['metadata']) for row,(_,before) in zip(sources,source_stamps)]):
        raise ValueError('Local media changed since the preview. Preview cleanup again.')
    new_index = None
    if media_deleted:
        new_index = f'bundles/{uuid.uuid4().hex}.s3fenc'
        (stage/'bundles').mkdir()
        encrypt_index(list(catalog.values()), stage/new_index, key)
        if read_index(stage/new_index, key)['files'] != list(catalog.values()): raise ValueError('Video index verification failed.')
        encrypted_manifest['files'] = {name:checksum for name,checksum in remote.items() if name not in deleted}
        encrypted_manifest['files'][new_index] = digest_file(stage/new_index)
        encrypted_manifest['video_indexes'] = [name for name in encrypted_manifest.get('video_indexes', []) if name not in deleted]+[new_index]
        updates[MANIFEST] = json_bytes(encrypted_manifest)
    for name,data in updates.items():
        target = stage/name; target.parent.mkdir(parents=True,exist_ok=True); target.write_bytes(data)
    update(stage='uploading')
    result = api.upload_folder(repo_id=repo, repo_type='dataset', folder_path=str(stage),
        allow_patterns=[*updates, *([new_index] if new_index else [])], delete_patterns=sorted(deleted),
        parent_commit=info.sha, commit_message='Remove reviewed clips missing from the local library')
    if new_index:
        vault['files'] = {sig:row for sig,row in vault['files'].items() if row['bundle'] not in deleted}
        vault['files'].update(catalog)
        vault['indexes'] = [new_index]; vault['video_index'] = new_index; vault['commit'] = result.oid
        vault['catalog_signatures'] = sorted(catalog)
        atomic_json(receipts, state)
    return {**plan, 'commit':result.oid, 'deleted_files':len(deleted), **({'video_index':new_index} if new_index else {})}
