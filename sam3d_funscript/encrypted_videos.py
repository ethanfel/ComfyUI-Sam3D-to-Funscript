"""Stream encrypted video backups, with per-file commits and local retry receipts."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import tempfile
import time
import uuid

from .encrypted_dataset import (CARD, CARD_PATH, MANIFEST, SCHEMA, cipher, encrypted_files,
                                publish_encrypted_dataset, validate_key)
from .public_dataset import candidates, json_bytes
from .reference import atomic_json

MAGIC = b'S3FVID1\n'
INDEX_MAGIC = b'S3FIDX1\n'
INDEX_SCHEMA = 's3f-encrypted-video-index/1'
MAX_INDEX = 32 * 1024**2
HEADER_SIZE = len(MAGIC) + 16 + 12
CHUNK = 1024 * 1024
MAX_VIDEO_BYTES = 63 * 1024**3  # Below AES-GCM's per-message limit, including metadata.
MAX_METADATA = 1024 * 1024
BATCH_BYTES = 512 * 1024**2
BATCH_FILES = 10
VIDEO_SCHEMA = 's3f-encrypted-video/1'


def digest_file(path):
    with Path(path).open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def stamp(path):
    stat = Path(path).stat()
    return dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns, ctime_ns=stat.st_ctime_ns,
                device=stat.st_dev, inode=stat.st_ino)


def context(key, salt, nonce, *, tag=None):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    secret = Scrypt(salt=salt, length=32, n=2**17, r=8, p=1).derive(key.encode('utf-8'))
    value = Cipher(algorithms.AES(secret), modes.GCM(nonce, tag))
    return value.decryptor() if tag is not None else value.encryptor()


def encrypt_video(source, bundle, key, metadata, progress=lambda n: None, *, checksum=None):
    """Bounded RAM; the only on-disk output is authenticated ciphertext."""
    validate_key(key)
    source, bundle = Path(source), Path(bundle)
    if source.is_symlink() or not source.is_file():
        raise ValueError('Video is unavailable or is a symlink.')
    before = stamp(source)
    if not 0 < before['size'] <= MAX_VIDEO_BYTES:
        raise ValueError('Videos must be nonempty and at most 63 GiB each.')
    checksum = checksum or digest_file(source)
    audio_only = metadata.get('kind') == 'foley' and source.suffix.lower() == '.flac'
    details = dict(metadata, schema=VIDEO_SCHEMA, file='audio.flac' if audio_only else 'video'+source.suffix.lower(),
                   bytes=before['size'], sha256=checksum)
    encoded = json_bytes(details)
    if len(encoded) > MAX_METADATA:
        raise ValueError('Video metadata exceeds the supported size.')
    salt, nonce = os.urandom(16), os.urandom(12)
    header = MAGIC + salt + nonce
    encryptor = context(key, salt, nonce)
    encryptor.authenticate_additional_data(header)
    created = False
    try:
        with bundle.open('xb') as out:
            created = True
            os.chmod(bundle, 0o600)
            out.write(header)
            out.write(encryptor.update(struct.pack('>I', len(encoded)) + encoded))
            count = 0
            actual = hashlib.sha256()
            with source.open('rb') as inp:
                for block in iter(lambda: inp.read(CHUNK), b''):
                    count += len(block)
                    if count > before['size']: raise ValueError('Video changed during encryption.')
                    actual.update(block); out.write(encryptor.update(block)); progress(count)
            if count != before['size'] or actual.hexdigest() != checksum or stamp(source) != before:
                raise ValueError('Video changed during encryption. Retry when it is no longer being edited.')
            out.write(encryptor.finalize()); out.write(encryptor.tag)
            out.flush(); os.fsync(out.fileno())
    except BaseException:
        if created: bundle.unlink(missing_ok=True)
        raise
    return details


def read_video(bundle, key, *, output=None, progress=lambda n: None):
    """Verify in bounded memory; output, when used, must be private temporary storage."""
    from cryptography.exceptions import InvalidTag
    validate_key(key)
    with Path(bundle).open('rb') as inp:
        size = os.fstat(inp.fileno()).st_size
        if not HEADER_SIZE+20 < size <= MAX_VIDEO_BYTES+MAX_METADATA+HEADER_SIZE+20:
            raise ValueError('Invalid encrypted video size.')
        header = inp.read(HEADER_SIZE)
        if not header.startswith(MAGIC): raise ValueError('Not an encrypted video bundle.')
        inp.seek(-16, 2); tag = inp.read(16); inp.seek(HEADER_SIZE)
        decryptor = context(key, header[len(MAGIC):len(MAGIC)+16], header[-12:], tag=tag)
        decryptor.authenticate_additional_data(header)
        remaining = size - HEADER_SIZE - 16
        # Parse only bounded metadata before authentication. Never use its paths.
        prefix = bytearray(); metadata = None; metadata_length = None
        checksum = hashlib.sha256(); count = 0
        def consume(block):
            nonlocal metadata, metadata_length, count
            if metadata is None:
                prefix.extend(block)
                if metadata_length is None and len(prefix) >= 4:
                    metadata_length = struct.unpack('>I', prefix[:4])[0]
                    if not 0 < metadata_length <= MAX_METADATA: raise ValueError('Invalid encrypted video metadata.')
                if metadata_length is None or len(prefix) < 4+metadata_length: return
                metadata = json.loads(prefix[4:4+metadata_length])
                block = bytes(prefix[4+metadata_length:]); prefix.clear()
                if (not isinstance(metadata, dict) or metadata.get('schema') != VIDEO_SCHEMA
                        or type(metadata.get('bytes')) is not int or not 0 < metadata['bytes'] <= MAX_VIDEO_BYTES
                        or not isinstance(metadata.get('sha256'), str) or not re.fullmatch('[a-f0-9]{64}', metadata['sha256'])
                        or not isinstance(metadata.get('file'), str) or not (re.fullmatch(r'video\.(mp4|mkv|mov|webm|avi|m4v|mpg|mpeg|ts|mts)', metadata['file'])
                            or metadata['file'] == 'audio.flac' and metadata.get('kind') == 'foley')):
                    raise ValueError('Invalid encrypted video metadata.')
            count += len(block)
            if count > metadata['bytes']: raise ValueError('Invalid encrypted video length.')
            checksum.update(block)
            if output is not None: output.write(block)
            progress(count)
        try:
            while remaining:
                block = inp.read(min(CHUNK, remaining))
                if not block: raise ValueError('Truncated encrypted video.')
                remaining -= len(block); consume(decryptor.update(block))
            consume(decryptor.finalize())
        except (InvalidTag, ValueError, UnicodeError, struct.error):
            raise ValueError('Wrong encryption key or damaged video bundle.') from None
        if metadata is None or count != metadata['bytes'] or checksum.hexdigest() != metadata['sha256']:
            raise ValueError('Decrypted video checksum mismatch.')
        return metadata


def decrypt_video(bundle, destination, key, *, index_entry=None):
    """Expose restored files only after successful authentication and checksums."""
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise ValueError('Choose a new decrypted video directory.')
    if index_entry is not None and digest_file(bundle) != index_entry['sha256']:
        raise ValueError('Video bundle does not match its encrypted index.')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.s3f-decrypt-', dir=destination.parent) as temporary:
        stage = Path(temporary)
        with (stage/'video').open('xb') as out:
            os.chmod(stage/'video', 0o600)
            details = read_video(bundle, key, output=out)
        if index_entry is not None:
            latest = index_entry['metadata']
            if any(latest.get(field) != details[field] for field in ('schema','file','bytes','sha256')):
                raise ValueError('Video content does not match its encrypted index.')
            details = latest
        (stage/'video').rename(stage/details['file'])
        (stage/'metadata.json').write_bytes(json_bytes(details))
        # mkdir is exclusive: never replace an existing user's destination.
        destination.mkdir(mode=0o700)
        try:
            for path in stage.iterdir(): path.rename(destination/path.name)
        except BaseException:
            shutil.rmtree(destination)
            raise
    return details


def encrypt_index(files, bundle, key):
    data = json_bytes(dict(schema=INDEX_SCHEMA, video_files=len(files), files=files))
    if len(data) > MAX_INDEX: raise ValueError('Video index exceeds the supported size.')
    salt, nonce = os.urandom(16), os.urandom(12)
    header = INDEX_MAGIC+salt+nonce
    Path(bundle).write_bytes(header+cipher(key, salt).encrypt(nonce, data, header))
    os.chmod(bundle, 0o600)


def read_index(bundle, key):
    from cryptography.exceptions import InvalidTag
    from .encrypted_dataset import BUNDLE_PATH
    validate_key(key)
    with Path(bundle).open('rb') as source: data = source.read(MAX_INDEX+HEADER_SIZE+17)
    if not data.startswith(INDEX_MAGIC) or not HEADER_SIZE+16 < len(data) <= MAX_INDEX+HEADER_SIZE+16:
        raise ValueError('Invalid encrypted video index.')
    header = data[:HEADER_SIZE]
    try:
        value = json.loads(cipher(key, header[len(INDEX_MAGIC):len(INDEX_MAGIC)+16]).decrypt(header[-12:], data[HEADER_SIZE:], header))
    except (InvalidTag, ValueError, UnicodeError):
        raise ValueError('Wrong encryption key or damaged video index.') from None
    if (not isinstance(value, dict) or value.get('schema') != INDEX_SCHEMA or not isinstance(value.get('files'), list)
            or value.get('video_files') != len(value['files'])):
        raise ValueError('Invalid encrypted video index.')
    for row in value['files']:
        if (not isinstance(row, dict) or not isinstance(row.get('bundle'), str) or not BUNDLE_PATH.fullmatch(row['bundle'])
                or not isinstance(row.get('sha256'), str) or not re.fullmatch('[a-f0-9]{64}', row['sha256'])
                or not isinstance(row.get('metadata'), dict)):
            raise ValueError('Invalid video index entry.')
    return value


def decrypt_index(bundle, destination, key):
    value = read_index(bundle, key)
    destination = Path(destination)
    if destination.exists() or destination.is_symlink(): raise ValueError('Choose a new decrypted index directory.')
    destination.mkdir(parents=True, mode=0o700)
    (destination/'videos.json').write_bytes(json_bytes(value))
    return value


def video_sources(store, folder):
    """All folders and review states, including videos without Civitai IDs/scripts."""
    state = store.read(folder)
    if state.get('kind') == 'h3': raise ValueError('Video backup is available in Folder workspaces.')
    rows, skipped = [], []
    for entry in candidates({**state, 'recursive': True}):
        clip = entry['clip']; original = Path(entry['source']['path'])
        if any(row.get('clip') == clip and row.get('state') == 'downloading'
               for row in state.get('processing_queue', {}).get('items', [])):
            skipped.append(dict(name=entry['name'], reason='Download is still running. Retry after it finishes.')); continue
        metadata = dict(clip=clip, civitai_id=entry['identifier'], source_name=entry['name'],
                        category=entry.get('category_path'), kind='original')
        rows.append(dict(path=original, metadata=metadata))
        source = {k: entry['source'][k] for k in ('size','mtime_ns')}
        for take in state.get('variants', {}).get('clips', {}).get(clip, {}).get('takes', []):
            if take.get('source') != source: continue
            if not re.fullmatch('[a-f0-9]{32}', take['id']): raise ValueError('Invalid alternate video ID.')
            path = store.root/'variants'/folder/clip/take['id']/'video.mp4'
            if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(store.root.resolve()):
                skipped.append(dict(name=entry['name'], reason='Alternate video is missing.')); continue
            rows.append(dict(path=path, expected_sha256=take['sha256'], metadata={**metadata,
                'kind':'alternate', 'take':take['id'], 'name':take.get('name','Alternate'), 'script_owner':clip}))
        sound = state.get('foley', {}).get('clips', {}).get(clip, {})
        for take in sound.get('takes', []):
            if take.get('source') != source or not (take['id'] == sound.get('selected') or take.get('category_paths')): continue
            from .foley import FoleyStore
            foley = FoleyStore(store.root)
            try:
                audio, _ = foley.media(folder, clip, take['id'])
                if audio.is_symlink() or digest_file(audio) != take['sha256']: raise ValueError('Selected Foley audio changed.')
                rows.append(dict(path=audio, expected_sha256=take['sha256'], metadata={**metadata,
                    'kind':'foley', 'media_type':'audio', 'take':take['id'], 'script_owner':clip, 'video_owner':clip,
                    'mode':take.get('mode', 'foley'),
                    'selected':take['id'] == sound.get('selected'), 'category_paths':take.get('category_paths', []),
                    'selected_at':sound.get('selected_at', 0),
                    'categories_updated_at':take.get('categories_updated_at', 0),
                    'duration_ms':take['duration_ms'], 'sample_rate':take['sample_rate']}))
            except (OSError, ValueError) as error:
                skipped.append(dict(name=entry['name'], reason=str(error)))
    return rows, skipped


def receipt_vault(path, key):
    """Receipts contain no passphrase or fast passphrase hash; key checks use scrypt."""
    state = json.loads(path.read_text()) if path.is_file() else {'keys': []}
    from cryptography.exceptions import InvalidTag
    for vault in state['keys']:
        try:
            value = cipher(key, bytes.fromhex(vault['salt'])).decrypt(bytes.fromhex(vault['nonce']), bytes.fromhex(vault['check']), b's3f-video-receipts')
            if value == b'video upload receipts': return state, vault
        except InvalidTag: pass
    salt, nonce = os.urandom(16), os.urandom(12)
    check = cipher(key, salt).encrypt(nonce, b'video upload receipts', b's3f-video-receipts')
    vault = dict(salt=salt.hex(), nonce=nonce.hex(), check=check.hex(), files={})
    state['keys'].append(vault)
    return state, vault


def remote_files(repo):
    from huggingface_hub import HfApi, hf_hub_download
    api = HfApi(endpoint='https://huggingface.co')
    api.create_repo(repo, repo_type='dataset', private=False, exist_ok=True)
    info = api.repo_info(repo, repo_type='dataset')
    names = {row.rfilename for row in info.siblings}
    if MANIFEST not in names: return {}
    manifest = json.loads(Path(hf_hub_download(repo, MANIFEST, repo_type='dataset', revision=info.sha,
                                             endpoint='https://huggingface.co')).read_text())
    files = encrypted_files(manifest)
    if not set(files) <= names: raise ValueError('Encrypted repository is missing previously published files.')
    return files


def media_content(row, before, vault):
    """Cache hashes by file identity, independently of names and classifications."""
    signature = hashlib.sha256(json_bytes(dict(source=before, metadata=row['metadata']))).hexdigest()
    stamp_key = hashlib.sha256(json_bytes(before)).hexdigest()
    cached = vault.get('hashes', {}).get(stamp_key)
    legacy = vault['files'].get(signature)
    checksum = cached or (legacy['metadata']['sha256'] if legacy else digest_file(row['path']))
    if stamp(row['path']) != before or row.get('expected_sha256', checksum) != checksum:
        raise ValueError('Media changed while checking its content. Retry after editing finishes.')
    vault.setdefault('hashes', {})[stamp_key] = checksum
    return signature, checksum


def upload_videos(store, folder, repo, key, temporary, receipts, update, *, simulate=False):
    validate_key(key)
    update(stage='scanning', videos=True)
    rows, skipped = video_sources(store, folder)
    counts = dict(video_files=len(rows), uploaded=0, unchanged=0, checked=0, encrypted_bytes=0,
                  originals=sum(row['metadata']['kind']=='original' for row in rows),
                  alternates=sum(row['metadata']['kind']=='alternate' for row in rows),
                  foley=sum(row['metadata']['kind']=='foley' for row in rows), skipped=skipped)
    update(summary=counts)
    if not rows and not receipts.is_file(): return counts
    state, vault = receipt_vault(receipts, key)
    remote = {} if simulate else remote_files(repo)
    sources = []
    by_content = {(item['metadata']['sha256'], item['metadata']['file']):item for item in vault['files'].values()
                  if remote.get(item['bundle']) == item['sha256']}
    for number, row in enumerate(rows, 1):
        before = stamp(row['path'])
        update(stage='scanning', current=number, summary=counts)
        signature, checksum = media_content(row, before, vault)
        sources.append((row, before, signature, checksum))
    current_signatures = {signature for _,_,signature,_ in sources}
    batch = Path(temporary)/'encrypted-videos';batch.mkdir(mode=0o700)
    (batch/'bundles').mkdir();(batch/CARD_PATH).write_bytes(CARD)
    pending = []; published = {}; size = 0; catalog = {}
    def commit():
        nonlocal size, published
        index = f'bundles/{uuid.uuid4().hex}.s3fenc'
        # Include only this scan's locations, with their current metadata.
        rows = list(catalog.values())
        encrypt_index(rows, batch/index, key)
        if read_index(batch/index, key)['files'] != rows: raise ValueError('Video index verification failed.')
        files = {CARD_PATH:hashlib.sha256(CARD).hexdigest(), **{row['bundle']:row['sha256'] for _,row in pending}}
        files[index] = digest_file(batch/index)
        (batch/MANIFEST).write_bytes(json_bytes(dict(schema=SCHEMA, files=files, video_indexes=[index])))
        if not simulate:
            update(stage='uploading', summary=counts, file_bytes=0, file_total=0)
            published = publish_encrypted_dataset(batch, repo)
            published['video_index'] = index
            vault['files'].update(catalog)
            remote.update(files)
            vault['video_index'] = index; vault['commit'] = published['commit']
            vault.setdefault('indexes', []).append(index)
            vault['catalog_signatures'] = sorted(catalog)
            atomic_json(receipts, state)  # Each successful batch survives later failures/restarts.
            counts['uploaded'] += len(pending)
            update(summary=counts, commit=published['commit'])
        for _, row in pending: (batch/row['bundle']).unlink()
        (batch/index).unlink()
        pending.clear(); size = 0
    for index, (row, before, signature, checksum) in enumerate(sources):
        path = row['path']
        if stamp(path) != before: raise ValueError('Video changed before upload. Retry when it is no longer being edited.')
        filename = 'audio.flac' if row['metadata'].get('kind') == 'foley' and path.suffix.lower() == '.flac' else 'video'+path.suffix.lower()
        prior = by_content.get((checksum, filename))
        if not simulate and prior:
            details = dict(row['metadata'], schema=VIDEO_SCHEMA, file=filename, bytes=before['size'], sha256=checksum)
            catalog[signature] = dict(bundle=prior['bundle'], sha256=prior['sha256'], metadata=details)
            counts['unchanged'] += 1; counts['checked'] += 1; update(summary=counts); continue
        if pending and size+before['size'] > BATCH_BYTES: commit()
        bundle = f'bundles/{uuid.uuid4().hex}.s3fenc'
        last = [0.0]
        def progress(count):
            now = time.monotonic()
            if now-last[0] >= 1:
                update(file_bytes=count, file_total=before['size']);last[0]=now
        update(stage='encrypting', summary=counts, current=index+1, file_bytes=0, file_total=before['size'])
        details = encrypt_video(path, batch/bundle, key, row['metadata'], progress, checksum=checksum)
        if stamp(path) != before or checksum != details['sha256']:
            raise ValueError('Video changed before upload. Retry when it is no longer being edited.')
        update(stage='verifying', file_bytes=0);last[0]=0
        if read_video(batch/bundle, key, progress=progress) != details:
            raise ValueError('Video encryption verification failed.')
        encrypted_size = (batch/bundle).stat().st_size
        item = dict(bundle=bundle, sha256=digest_file(batch/bundle), metadata=details)
        catalog[signature] = item
        by_content[(checksum, filename)] = item
        pending.append((signature, item))
        counts['checked'] += 1;counts['encrypted_bytes'] += encrypted_size;size += encrypted_size
        if size >= BATCH_BYTES or len(pending) >= BATCH_FILES: commit()
    # Removing an audio classification can change the index without changing
    # any remaining media. Publish that metadata without re-uploading videos.
    if pending or not simulate and (vault.get('catalog_signatures') != sorted(current_signatures)
                                   or vault.get('video_index') not in remote): commit()
    if not simulate: atomic_json(receipts, state)
    return {**counts, **({k:v for k,v in published.items() if k != 'bundles'} if published else {}),
            **({'video_index':vault['video_index'], 'commit':vault['commit']} if not simulate and vault.get('video_index') in remote else {})}
