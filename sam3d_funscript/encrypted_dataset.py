"""Encrypt complete snapshots; only opaque bundles and generic format info leave the server."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid
import zipfile

from .public_dataset import json_bytes, managed_files, validate_snapshot

SCHEMA = 's3f-encrypted-funscripts/1'
MANIFEST = 'encrypted-manifest.json'
CARD_PATH = 'bundles/README.md'
MAGIC = b'S3FENC1\n'
HEADER_SIZE = len(MAGIC) + 16 + 12
MAX_BYTES = 512 * 1024 * 1024
BUNDLE_PATH = re.compile(r'bundles/[a-f0-9]{32}\.s3fenc')
CARD = b'''---
license: gpl-3.0
tags:
- encrypted
- funscript
---

# Encrypted funscript snapshots

Each opaque bundle contains one complete snapshot, including all metadata.
Category names, Civitai IDs, catalogs and scripts are inside the encryption.
Obtain the key and bundle path from the publisher separately.
Download the bundle at a fixed repository revision, then run:

    python scripts/funscript_dataset.py decrypt BUNDLE.s3fenc --output NEW_DIRECTORY

The command prompts for the key without echoing it. It authenticates the entire
bundle and validates the snapshot before writing decrypted files.

Format v1: S3FENC1 followed by a newline, 16-byte salt, 12-byte nonce, then
AES-256-GCM ciphertext with a 16-byte authentication tag. The complete header
is authenticated as associated data. The key is derived from the exact UTF-8
passphrase with scrypt (N=131072, r=8, p=1, length=32). The plaintext is a ZIP
of manifest-listed snapshot files, including its manifest and GPL-3.0 license.
Bundle names, encrypted sizes, repository identity and commit times are public
in a public repository. Each upload adds a separate snapshot; earlier bundles
remain available. No decryption key is included here.
'''
LEGACY_CARD = CARD
CARD = CARD.replace(b'# Encrypted funscript snapshots', b'# Encrypted scripts and videos').replace(
    b'Each opaque bundle contains one complete snapshot, including all metadata.',
    b'Each opaque bundle contains a script snapshot or a video with its private metadata.') + b'''

Video format v1: S3FVID1 followed by a newline, 16-byte salt, 12-byte nonce,
AES-256-GCM ciphertext and a 16-byte authentication tag. It uses the same scrypt
parameters and authenticated header as script snapshots. Plaintext is a four-byte
big-endian metadata length, UTF-8 JSON metadata, then the original video bytes.
Videos are streamed with bounded memory. The decrypt command recognizes both
formats and verifies authentication and checksums before exposing restored files.
Restored videos use a safe video.extension filename; metadata.json records their
original filename, category, Civitai ID when known, and original/Foley/alternate kind.
Video encryption covers the embedded audio too. Keys are never uploaded.
The manifest's video_indexes field identifies small encrypted lookup bundles.
They use S3FIDX1 followed by a newline, the same salt/nonce/encryption, and JSON
plaintext mapping private video details to opaque bundles. Decrypt an index first
to find a video; the command saves its authenticated lookup as videos.json.
'''
PREVIOUS_VIDEO_CARD = CARD
CARD += b'\nFoley bundles may contain audio.flac instead of a video. Their video_owner and\nscript_owner link to the original clip; category_paths classify that soundtrack.\n'
PREVIOUS_COMPLETE_CARD = CARD
CARD += b'''

Incremental script snapshots contain only new or changed files and an encrypted
reference to an earlier bundle. Unchanged uploads create no new bundle. Keep
earlier bundles: the latest snapshot reuses them. To restore, download the bundles
together and run the current decrypt command, or provide --repo ACCOUNT/DATASET
and --revision COMMIT so it fetches the required encrypted bases. No key is sent
to Hugging Face. Restored files are authenticated and checksum-verified first.
'''


def file_digest(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''): result.update(block)
    return result.hexdigest()


def crypto_available():
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: F401
        from cryptography.hazmat.primitives.kdf.scrypt import Scrypt  # noqa: F401
        return True
    except ImportError:
        return False


def validate_key(key):
    if not isinstance(key, str) or not key.strip() or not 16 <= len(key.encode('utf-8')) <= 1024:
        raise ValueError('Enter an encryption key of 16–1024 UTF-8 bytes; a long random key is recommended.')
    if not crypto_available():
        raise ValueError('Install requirements-dataset.txt in the ComfyUI Python environment, then retry.')


def cipher(key, salt):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return AESGCM(Scrypt(salt=salt, length=32, n=2**17, r=8, p=1).derive(key.encode('utf-8')))


def encrypt_snapshot(source, destination, key, *, base=None, previous=None):
    """Create a separate encrypted export; never replace or modify source files."""
    validate_key(key)
    source, destination = Path(source), Path(destination)
    if destination.exists():
        raise ValueError('Choose a new encrypted snapshot directory.')
    manifest = validate_snapshot(source)
    if (base is None) != (previous is None): raise ValueError('An incremental snapshot needs its previous manifest and bundle.')
    if base is not None:
        if not isinstance(base, dict) or not BUNDLE_PATH.fullmatch(base.get('bundle', '')) or not re.fullmatch(r'[a-f0-9]{64}', base.get('sha256', '')):
            raise ValueError('Invalid encrypted snapshot base.')
        managed_files(previous)
    names = [name for name, checksum in manifest['files'].items()
             if previous is None or previous['files'].get(name) != checksum] + ['manifest.json']
    archive_manifest = {**manifest, **({'encrypted_base':base} if base is not None else {})}
    if sum((source / name).stat().st_size for name in [*manifest['files'], 'manifest.json']) > MAX_BYTES:
        raise ValueError('Snapshot exceeds the 512 MiB encryption limit. Use a smaller category.')
    archive = io.BytesIO()
    total_bytes = 0
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as out:
        for name in names:
            content = (source / name).read_bytes()
            total_bytes += len(content)
            if total_bytes > MAX_BYTES:
                raise ValueError('Snapshot exceeds the 512 MiB encryption limit. Use a smaller category.')
            if name != 'manifest.json' and hashlib.sha256(content).hexdigest() != manifest['files'][name]:
                raise ValueError('Snapshot changed during encryption. Build a new snapshot.')
            out.writestr(name, json_bytes(archive_manifest) if name == 'manifest.json' else content)
    if archive.tell() + HEADER_SIZE + 16 > MAX_BYTES + 1024 * 1024:
        raise ValueError('Archive exceeds the supported encryption size limit.')
    salt, nonce = os.urandom(16), os.urandom(12)
    header = MAGIC + salt + nonce
    ciphertext = header + cipher(key, salt).encrypt(nonce, archive.getvalue(), header)
    bundle = f'bundles/{uuid.uuid4().hex}.s3fenc'
    contents = {CARD_PATH: CARD, bundle: ciphertext}
    destination.mkdir(parents=True, mode=0o700)
    for name, content in contents.items():
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    (destination / MANIFEST).write_bytes(json_bytes(dict(schema=SCHEMA,
        files={name: hashlib.sha256(content).hexdigest() for name, content in contents.items()})))
    return dict(bundle=bundle, encrypted_bytes=len(ciphertext))


def encrypted_files(manifest):
    if not isinstance(manifest, dict) or manifest.get('schema') != SCHEMA:
        raise ValueError('Not a supported encrypted funscript dataset manifest.')
    files = manifest.get('files')
    if not isinstance(files, dict) or not {'README.md', CARD_PATH}.intersection(files) or len(files) < 2:
        raise ValueError('Incomplete encrypted dataset manifest.')
    for name, checksum in files.items():
        if ((name not in ('README.md', CARD_PATH) and not BUNDLE_PATH.fullmatch(name))
                or not isinstance(checksum, str) or not re.fullmatch(r'[a-f0-9]{64}', checksum)):
            raise ValueError('Invalid encrypted dataset file list.')
    if not any(BUNDLE_PATH.fullmatch(name) for name in files):
        raise ValueError('Incomplete encrypted dataset manifest.')
    indexes = manifest.get('video_indexes', [])
    if not isinstance(indexes, list) or any(not isinstance(name, str) or not BUNDLE_PATH.fullmatch(name) or name not in files for name in indexes):
        raise ValueError('Invalid encrypted video index list.')
    return files


def validate_encrypted_snapshot(directory):
    from .encrypted_videos import MAGIC as VIDEO_MAGIC, INDEX_MAGIC
    root = Path(directory).resolve(strict=True)
    manifest_path = root / MANIFEST
    if manifest_path.is_symlink():
        raise ValueError('Encrypted files must not be symlinks.')
    manifest = json.loads(manifest_path.read_text())
    for name, checksum in encrypted_files(manifest).items():
        path = root / name
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError('Encrypted files must stay inside the snapshot directory.')
        if file_digest(path) != checksum:
            raise ValueError('Encrypted snapshot checksum mismatch.')
        if BUNDLE_PATH.fullmatch(name):
            with path.open('rb') as source: header = source.read(HEADER_SIZE)
            if not header.startswith((MAGIC, VIDEO_MAGIC, INDEX_MAGIC)) or path.stat().st_size < HEADER_SIZE + 16:
                raise ValueError('Not a supported encrypted funscript bundle.')
        if name in ('README.md', CARD_PATH) and path.read_bytes() not in (CARD, LEGACY_CARD, PREVIOUS_VIDEO_CARD, PREVIOUS_COMPLETE_CARD):
            raise ValueError('Encrypted uploads require the generic dataset card.')
    return manifest


def decrypt_snapshot(bundle, destination, key, *, read_base=None):
    """Authenticate before writing; allow only the exact validated snapshot paths."""
    from .encrypted_videos import MAGIC as VIDEO_MAGIC, INDEX_MAGIC, decrypt_video, decrypt_index
    with Path(bundle).open('rb') as source: magic = source.read(len(VIDEO_MAGIC))
    if magic == VIDEO_MAGIC: return decrypt_video(bundle, destination, key)
    if magic == INDEX_MAGIC: return decrypt_index(bundle, destination, key)
    validate_key(key)
    destination = Path(destination)
    if destination.exists():
        raise ValueError('Choose a new decrypted snapshot directory.')
    manifest, contents = snapshot_contents(bundle, key, read_base=read_base)
    contents['manifest.json'] = json_bytes(manifest)
    destination.mkdir(parents=True, mode=0o700)
    for name, content in contents.items():
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return validate_snapshot(destination)


def snapshot_contents(bundle, key, *, read_base=None):
    """Resolve authenticated update bundles without exposing a partial restore."""
    origin = Path(bundle).resolve(strict=True).parent
    if read_base is None:
        def read_base(name):
            path = origin / Path(name).name
            if not path.is_file() or path.is_symlink():
                raise ValueError('This update needs earlier bundles. Download the repository bundles together, or use decrypt --repo and --revision.')
            return path
    contents, seen, manifest = {}, set(), None
    while True:
        current, values = read_snapshot_archive(bundle, key)
        base = current.pop('encrypted_base', None)
        if manifest is None: manifest = current
        for name, content in values.items():
            if name in manifest['files'] and name not in contents:
                if hashlib.sha256(content).hexdigest() != manifest['files'][name]:
                    raise ValueError('Incremental snapshot checksum mismatch.')
                contents[name] = content
        if sum(map(len, contents.values())) > MAX_BYTES: raise ValueError('Restored snapshot exceeds the supported size limit.')
        if set(contents) == set(manifest['files']): return manifest, contents
        if base is None: raise ValueError('Incremental snapshot is missing files.')
        name = base['bundle']
        if name in seen: raise ValueError('Encrypted snapshot contains a circular base reference.')
        seen.add(name)
        bundle = Path(read_base(name))
        if file_digest(bundle) != base['sha256']: raise ValueError('Encrypted snapshot base checksum mismatch.')


def read_snapshot_archive(bundle, key):
    from cryptography.exceptions import InvalidTag
    with Path(bundle).open('rb') as file:
        data = file.read(MAX_BYTES + 1024 * 1024 + 1)
    if len(data) > MAX_BYTES + 1024 * 1024:
        raise ValueError('Encrypted bundle exceeds the supported size limit.')
    if not data.startswith(MAGIC) or len(data) < HEADER_SIZE + 16:
        raise ValueError('Not a supported encrypted funscript bundle.')
    header = data[:HEADER_SIZE]
    salt, nonce = header[len(MAGIC):len(MAGIC) + 16], header[-12:]
    try:
        plaintext = cipher(key, salt).decrypt(nonce, data[HEADER_SIZE:], header)
    except InvalidTag:
        raise ValueError('Wrong encryption key or damaged bundle.') from None
    with zipfile.ZipFile(io.BytesIO(plaintext)) as archive:
        entries = archive.infolist()
        names = [entry.filename for entry in entries]
        if len(names) != len(set(names)) or sum(entry.file_size for entry in entries) > MAX_BYTES:
            raise ValueError('Invalid or oversized encrypted archive.')
        manifest = json.loads(archive.read('manifest.json'))
        files = managed_files(manifest)
        base = manifest.get('encrypted_base')
        if base is not None and (not isinstance(base, dict) or not BUNDLE_PATH.fullmatch(base.get('bundle', ''))
                                 or not re.fullmatch(r'[a-f0-9]{64}', base.get('sha256', ''))):
            raise ValueError('Invalid encrypted snapshot base.')
        if (not set(names) <= set(files) | {'manifest.json'}
                or base is None and set(names) != set(files) | {'manifest.json'}):
            raise ValueError('Encrypted archive contains unexpected files.')
        # Read and verify everything before creating the output directory.
        contents = {name: archive.read(name) for name in names if name != 'manifest.json'}
    for name, content in contents.items():
        checksum = files[name]
        if hashlib.sha256(content).hexdigest() != checksum:
            raise ValueError('Decrypted snapshot checksum mismatch.')
    return manifest, contents


def publish_encrypted_dataset(directory, repo_id):
    """Append encrypted bundles only, with an explicit allowlist and pinned commit."""
    from huggingface_hub import HfApi, hf_hub_download
    directory = Path(directory)
    manifest = validate_encrypted_snapshot(directory)
    api = HfApi(endpoint='https://huggingface.co')
    api.create_repo(repo_id, repo_type='dataset', private=False, exist_ok=True)
    info = api.repo_info(repo_id, repo_type='dataset')
    remote = {entry.rfilename for entry in info.siblings}
    def read_previous(name):
        return json.loads(Path(hf_hub_download(repo_id, name, repo_type='dataset', revision=info.sha,
                                              endpoint='https://huggingface.co')).read_text())
    previous = {}; indexes = []
    if MANIFEST in remote:
        previous_manifest = read_previous(MANIFEST)
        previous = encrypted_files(previous_manifest)
        indexes = previous_manifest.get('video_indexes', [])
        if not set(previous) <= remote:
            raise ValueError('Encrypted repository is missing previously published files.')
    if 'manifest.json' in remote:
        managed_files(read_previous('manifest.json'))
    elif not previous and remote - {'.gitattributes'}:
        raise ValueError('Choose an empty repository or a public or encrypted funscript dataset repository.')
    if any(BUNDLE_PATH.fullmatch(name) and name in remote for name in manifest['files']):
        raise ValueError('Encrypted bundle already exists. Build a new snapshot.')
    # Keep the encrypted card independent of the public dataset's root README.
    previous = {name: checksum for name, checksum in previous.items() if name != 'README.md'}
    current = {name: checksum for name, checksum in manifest['files'].items() if name != 'README.md'}
    current[CARD_PATH] = hashlib.sha256(CARD).hexdigest()
    with tempfile.TemporaryDirectory(prefix='s3f-encrypted-upload-') as temporary:
        stage = Path(temporary)
        for name, checksum in current.items():
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if name == CARD_PATH:
                path.write_bytes(CARD)
            else:
                try: os.link(directory / name, path)
                except OSError: shutil.copyfile(directory / name, path)
            if file_digest(path) != checksum:
                raise ValueError('Encrypted snapshot changed before upload. Build a new snapshot.')
        # Retain previous bundles remotely; only new files enter the staging area.
        indexes = list(dict.fromkeys([*indexes, *manifest.get('video_indexes', [])]))
        (stage / MANIFEST).write_bytes(json_bytes(dict(schema=SCHEMA, files={**previous, **current},
            **({'video_indexes': indexes} if indexes else {}))))
        result = api.upload_folder(repo_id=repo_id, repo_type='dataset', folder_path=str(stage),
            allow_patterns=[*current, MANIFEST], parent_commit=info.sha,
            commit_message='Add encrypted bundles')
    return dict(url=f'https://huggingface.co/datasets/{repo_id}', commit=result.oid,
                bundles=[name for name in manifest['files'] if BUNDLE_PATH.fullmatch(name)])
