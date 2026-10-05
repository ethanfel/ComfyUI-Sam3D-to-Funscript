"""Offline encryption demonstration using invented scripts and a temporary store."""
import secrets
import tempfile
from pathlib import Path

from .encrypted_dataset import encrypt_snapshot, decrypt_snapshot, validate_encrypted_snapshot, MANIFEST
from .folder_store import FolderStore, identity, motion_session
from .public_dataset import build_dataset
from .video import fingerprint


def run_demo():
    with tempfile.TemporaryDirectory(prefix='s3f-synthetic-encryption-') as temporary:
        root = Path(temporary)
        library = root / 'synthetic-library'
        library.mkdir()
        store = FolderStore(root / 'synthetic-store')
        folder = store.prepare(str(library))['folder']
        for category, identifier in [('Example month/demo', '123456789'), ('Other month', '987654321')]:
            video = library / category / f'Synthetic_civitai_{identifier}_original.mp4'
            video.parent.mkdir(parents=True)
            video.write_bytes(b'Synthetic placeholder; never opened as a video.')
            source = fingerprint(video)
            timeline = identity([folder, identity(source)])
            session = motion_session(timeline)
            store.editors.write(session, dict(revision=1, project=dict(
                metadata=dict(source=source, duration_ms=1000),
                scripts={'L0': dict(version='1.0', inverted=False, range=100,
                                    actions=[dict(at=0, pos=20), dict(at=500, pos=80)])},
                timeline={'main': {}})))
            store.plans.write(dict(session=timeline, editor_session=session, project_path='synthetic.json',
                                   result_current=True, info={'end_ms': 1000}, progress={'stage': 'complete'}))
        source = root / 'snapshot'
        summary = build_dataset(store.root, source, folders=[folder], category='Example month')
        original = {path: path.read_bytes() for path in root.rglob('*') if path.is_file()}
        key = secrets.token_urlsafe(32)
        encrypted = root / 'encrypted'
        result = encrypt_snapshot(source, encrypted, key)
        manifest = validate_encrypted_snapshot(encrypted)
        restored = root / 'restored'
        decrypt_snapshot(encrypted / result['bundle'], restored, key)
        if summary['videos'] != 1 or b'987654321' in (restored / 'data/videos.jsonl').read_bytes():
            raise AssertionError('Category isolation failed.')
        if any((restored / path.relative_to(source)).read_bytes() != content
               for path, content in original.items() if path.is_relative_to(source)):
            raise AssertionError('Round-trip verification failed.')
        if any(path.read_bytes() != content for path, content in original.items()):
            raise AssertionError('Source data changed.')
        for path in encrypted.rglob('*'):
            if path.is_file() and any(secret in path.read_bytes() for secret in
                                     (b'Example month', b'123456789', key.encode())):
                raise AssertionError('Plaintext leaked into encrypted export.')
        result = dict(synthetic_only=True, network_used=False, uploaded=False,
                      category_isolation_verified=True, decryption_verified=True, source_files_unchanged=True,
                      would_upload=sorted([*manifest['files'], MANIFEST]), encrypted_bytes=result['encrypted_bytes'])
    return {**result, 'temporary_files_removed': not root.exists()}
