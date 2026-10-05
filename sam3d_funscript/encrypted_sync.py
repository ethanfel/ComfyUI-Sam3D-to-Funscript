"""Incremental encrypted script snapshots with key-scoped local receipts."""
import hashlib
from pathlib import Path

from .encrypted_dataset import encrypt_snapshot, read_snapshot_archive, file_digest, publish_encrypted_dataset
from .encrypted_videos import receipt_vault, remote_files
from .public_dataset import json_bytes, validate_snapshot
from .reference import atomic_json


def sync_snapshot(source, repo, key, temporary, receipts, update):
    manifest = validate_snapshot(source)
    signature = hashlib.sha256(json_bytes({k:v for k,v in manifest.items() if k != 'created_at'})).hexdigest()
    state, vault = receipt_vault(receipts, key)
    remote = remote_files(repo)
    previous = vault.get('snapshot')
    if previous and any(remote.get(name) != checksum for name, checksum in previous['dependencies'].items()):
        previous = None
    if previous and previous['signature'] == signature:
        return dict(bundle=previous['bundle'], commit=previous['commit'], url=f'https://huggingface.co/datasets/{repo}',
                    uploaded_files=0, unchanged_files=len(manifest['files']), encrypted_bytes=0)
    base = dict(bundle=previous['bundle'], sha256=previous['dependencies'][previous['bundle']]) if previous else None
    old_files = previous['manifest']['files'] if previous else {}
    changed = sum(old_files.get(name) != checksum for name, checksum in manifest['files'].items())
    update(stage='encrypting')
    encrypted = Path(temporary)/'encrypted'
    result = encrypt_snapshot(source, encrypted, key, base=base, previous=previous['manifest'] if previous else None)
    update(stage='verifying')
    # Verify the new ciphertext; prior bundles were verified before their
    # receipts were saved and must still match the remote manifest above.
    restored, contents = read_snapshot_archive(encrypted/result['bundle'], key)
    expected = {**manifest, **({'encrypted_base':base} if base else {})}
    changed_names = {name for name, checksum in manifest['files'].items() if old_files.get(name) != checksum}
    if restored != expected or set(contents) != changed_names:
        raise ValueError('Encryption verification failed.')
    update(stage='uploading')
    published = publish_encrypted_dataset(encrypted, repo)
    dependencies = {**(previous['dependencies'] if previous else {}), result['bundle']:file_digest(encrypted/result['bundle'])}
    vault['snapshot'] = dict(signature=signature, manifest=manifest, bundle=result['bundle'],
                            commit=published['commit'], dependencies=dependencies)
    atomic_json(receipts, state)
    return {**published, **result, 'uploaded_files':changed, 'unchanged_files':len(manifest['files'])-changed,
            'incremental':previous is not None}
