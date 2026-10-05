import hashlib
import io
import json
from pathlib import Path
import types
import unittest
import zipfile
from unittest.mock import MagicMock, patch

import test_public_dataset as fixtures
from sam3d_funscript.encrypted_dataset import (
    MANIFEST, MAGIC, HEADER_SIZE, CARD, CARD_PATH, cipher, encrypt_snapshot, decrypt_snapshot,
    publish_encrypted_dataset, validate_encrypted_snapshot, validate_key,
)
from sam3d_funscript.encryption_demo import run_demo
from sam3d_funscript.public_dataset import build_dataset, validate_snapshot, publish_dataset

KEY = 'synthetic-only-key-for-testing-1234'


class EncryptedDatasetTests(unittest.TestCase):
    clip = fixtures.PublicDatasetTests.clip
    setUp = fixtures.PublicDatasetTests.setUp

    def encrypt(self):
        self.clip(folder='Example month/dance', approved=True)
        build_dataset(self.store.root, self.destination, folders=[self.folder], category='Example month')
        encrypted = self.root / 'encrypted'
        result = encrypt_snapshot(self.destination, encrypted, KEY)
        return encrypted, encrypted / result['bundle']

    def memory_hub(self, files=None):
        remote = dict(files or {})
        revision = 0
        api = MagicMock()
        api.repo_info.side_effect = lambda *args, **kw: types.SimpleNamespace(sha=f'head-{revision}', private=False,
            siblings=[types.SimpleNamespace(rfilename=name) for name in remote])
        def download(repo, name, **kwargs):
            self.assertEqual(kwargs['revision'], f'head-{revision}')
            target = self.root / 'downloads' / kwargs['revision'] / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(remote[name])
            return str(target)
        def upload(**kwargs):
            nonlocal revision
            self.assertEqual(kwargs['parent_commit'], f'head-{revision}')
            incoming = {name: (Path(kwargs['folder_path']) / name).read_bytes() for name in kwargs['allow_patterns']}
            for name in kwargs.get('delete_patterns') or []:
                self.assertNotIn('*', name)
                remote.pop(name, None)
            remote.update(incoming)
            revision += 1
            return types.SimpleNamespace(oid=f'head-{revision}')
        api.upload_folder.side_effect = upload
        return api, remote, download

    def files(self, directory):
        return {p.relative_to(directory).as_posix(): p.read_bytes() for p in directory.rglob('*') if p.is_file()}

    def test_category_matches_only_selected_main_and_all_descendants(self):
        self.clip('123', folder='Example month/dance')
        self.clip('124', folder='Example month/deep/nested')
        self.clip('123', folder='Other month/dance')  # Same video must not leak the other category.
        self.clip('125', folder='Example month extra')
        self.clip('126')
        clip, _, _ = self.clip('127', folder='.s3f-civitai-review/127')
        state = self.store.read(self.folder)
        state['recursive'] = False
        video = next((self.videos / '.s3f-civitai-review/127').iterdir())
        from sam3d_funscript.video import fingerprint
        state['civitai'] = {clip: dict(name=video.relative_to(self.videos).as_posix(), id='127',
                                     source=fingerprint(video), temporary=True, category='Example month/dance')}
        self.store.write(state)
        result = build_dataset(self.store.root, self.destination, folders=[self.folder], category='Example month')
        self.assertEqual(result['videos'], 3)
        rows = [json.loads(line) for line in (self.destination / 'data/videos.jsonl').read_text().splitlines()]
        self.assertEqual({row['civitai_id'] for row in rows}, {'123', '124', '127'})
        self.assertTrue(all(path.startswith('Example month/') for row in rows for path in row['category_paths']))
        self.assertFalse(self.store.read(self.folder)['recursive'])

    def test_invalid_category_or_key_fails_without_creating_export(self):
        for category in ('', '.', '..', '../month', '/month', 'month/sub', 'month\\sub', '.hidden', 'a\nb', False):
            with self.subTest(category=category), self.assertRaises(ValueError):
                build_dataset(self.store.root, self.destination, category=category)
        self.assertFalse(self.destination.exists())
        for key in ('', 'short', ' '*20, None, False, 'a'*1025):
            with self.assertRaises(ValueError):
                validate_key(key)

    def test_full_roundtrip_hides_metadata_and_does_not_modify_sources(self):
        encrypted, bundle = self.encrypt()
        before = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        (self.destination / 'PRIVATE_NOTES.txt').write_text('DO NOT INCLUDE')
        another = self.root / 'another'
        result = encrypt_snapshot(self.destination, another, KEY)
        self.assertNotEqual(bundle.read_bytes(), (another / result['bundle']).read_bytes())
        restored = self.root / 'restored'
        self.assertEqual(decrypt_snapshot(bundle, restored, KEY), validate_snapshot(self.destination))
        for name in [*validate_snapshot(self.destination)['files'], 'manifest.json']:
            self.assertEqual((restored / name).read_bytes(), (self.destination / name).read_bytes())
        self.assertFalse((restored / 'PRIVATE_NOTES.txt').exists())
        for path in encrypted.rglob('*'):
            if path.is_file():
                for secret in (KEY.encode(), b'Example month', b'"civitai_id"', b'"actions"', b'PrivateCreator'):
                    self.assertNotIn(secret, path.read_bytes())
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)

    def test_wrong_key_tampered_header_ciphertext_and_tag_leave_no_output(self):
        _, bundle = self.encrypt()
        output = self.root / 'restored'
        with self.assertRaisesRegex(ValueError, 'Wrong encryption key'):
            decrypt_snapshot(bundle, output, 'another-synthetic-key-1234')
        original = bundle.read_bytes()
        for offset in (len(MAGIC), HEADER_SIZE-1, HEADER_SIZE+5, len(original)-1):
            damaged = bytearray(original); damaged[offset] ^= 1
            bundle.write_bytes(damaged)
            with self.assertRaisesRegex(ValueError, 'Wrong encryption key'):
                decrypt_snapshot(bundle, output, KEY)
            self.assertFalse(output.exists())

    def test_authenticated_archive_cannot_write_unlisted_paths(self):
        _, bundle = self.encrypt()
        data = bundle.read_bytes(); header = data[:HEADER_SIZE]
        salt, nonce = header[len(MAGIC):len(MAGIC)+16], header[-12:]
        plaintext = cipher(KEY, salt).decrypt(nonce, data[HEADER_SIZE:], header)
        archive = io.BytesIO(plaintext)
        with zipfile.ZipFile(archive, 'a') as out:
            out.writestr('../outside.txt', 'should never be written')
        # Fresh salt/nonce for this deliberately malformed authenticated fixture.
        import os
        salt, nonce = os.urandom(16), os.urandom(12)
        header = MAGIC + salt + nonce
        bundle.write_bytes(header + cipher(KEY, salt).encrypt(nonce, archive.getvalue(), header))
        output = self.root / 'restored'
        with self.assertRaisesRegex(ValueError, 'unexpected files'):
            decrypt_snapshot(bundle, output, KEY)
        self.assertFalse(output.exists())
        self.assertFalse((self.root / 'outside.txt').exists())

    def test_mock_publication_uploads_only_opaque_files_and_keeps_previous_bundles(self):
        encrypted, bundle = self.encrypt()
        (encrypted / 'SECRET.txt').write_text(KEY)
        previous = {'README.md': hashlib.sha256(CARD).hexdigest(),
                    'bundles/' + 'a'*32 + '.s3fenc': 'b'*64}
        old = self.root / 'old.json'
        old.write_text(json.dumps(dict(schema='s3f-encrypted-funscripts/1', files=previous)))
        api = MagicMock()
        api.repo_info.return_value = types.SimpleNamespace(sha='pinned-head', private=False,
            siblings=[types.SimpleNamespace(rfilename=name) for name in [*previous, MANIFEST, '.gitattributes']])
        def upload(**kwargs):
            stage = Path(kwargs['folder_path'])
            self.assertEqual(kwargs['parent_commit'], 'pinned-head')
            self.assertNotIn('delete_patterns', kwargs)
            self.assertEqual(set(kwargs['allow_patterns']), {CARD_PATH, MANIFEST, bundle.relative_to(encrypted).as_posix()})
            self.assertEqual({p.relative_to(stage).as_posix() for p in stage.rglob('*') if p.is_file()}, set(kwargs['allow_patterns']))
            manifest = json.loads((stage / MANIFEST).read_text())
            self.assertEqual(manifest['files']['bundles/' + 'a'*32 + '.s3fenc'], 'b'*64)
            self.assertNotIn('README.md', manifest['files'])
            self.assertEqual(manifest['files'][CARD_PATH], hashlib.sha256(CARD).hexdigest())
            return types.SimpleNamespace(oid='new-head')
        api.upload_folder.side_effect = upload
        with patch('huggingface_hub.HfApi', return_value=api), patch('huggingface_hub.hf_hub_download', return_value=str(old)) as download:
            result = publish_encrypted_dataset(encrypted, 'tester/encrypted-fixture')
        self.assertEqual(result['commit'], 'new-head')
        self.assertEqual(download.call_args.kwargs['revision'], 'pinned-head')
        api.upload_folder.assert_called_once()

    def test_unrelated_repo_and_corrupted_export_cannot_upload(self):
        encrypted, bundle = self.encrypt()
        api = MagicMock()
        for remote in (['notes.txt'], ['README.md']):
            api.repo_info.return_value = types.SimpleNamespace(sha='head', siblings=[types.SimpleNamespace(rfilename=n) for n in remote])
            with patch('huggingface_hub.HfApi', return_value=api), self.assertRaisesRegex(ValueError, 'empty repository'):
                publish_encrypted_dataset(encrypted, 'tester/dataset')
        api.upload_folder.assert_not_called()
        bundle.write_bytes(b'corrupted')
        with patch('huggingface_hub.HfApi') as api, self.assertRaisesRegex(ValueError, 'checksum mismatch'):
            publish_encrypted_dataset(encrypted, 'tester/dataset')
        api.assert_not_called()

    def test_alternating_public_and_encrypted_uploads_preserve_each_other(self):
        encrypted, bundle = self.encrypt()
        api, remote, download = self.memory_hub()
        with patch('huggingface_hub.HfApi', return_value=api), patch('huggingface_hub.hf_hub_download', side_effect=download):
            publish_dataset(self.destination, 'tester/mixed')
            remote['user-notes.txt'] = b'Unrelated file to preserve.'
            public_before = dict(remote)
            publish_encrypted_dataset(encrypted, 'tester/mixed')
            self.assertEqual({name: remote[name] for name in public_before}, public_before)
            encrypted_before = {name: remote[name] for name in set(remote) - public_before.keys()}
            self.assertEqual(set(encrypted_before), {CARD_PATH, MANIFEST, bundle.relative_to(encrypted).as_posix()})
            old_scripts = {name for name in remote if name.startswith('scripts/')}
            self.clip(folder='Example month/dance', approved=True, pos=55)
            self.destination = self.root / 'fresh-public'
            build_dataset(self.store.root, self.destination, folders=[self.folder])
            publish_dataset(self.destination, 'tester/mixed')
            self.assertEqual({name: remote[name] for name in encrypted_before}, encrypted_before)
            self.assertFalse(old_scripts.intersection(remote), 'Only superseded public scripts should be removed')
            public_after = {name: value for name, value in remote.items() if name not in encrypted_before}
            second = self.root / 'second-encrypted'
            encrypt_snapshot(self.destination, second, KEY)
            publish_encrypted_dataset(second, 'tester/mixed')
            self.assertEqual({name: remote[name] for name in public_after}, public_after)
            self.assertEqual(remote[bundle.relative_to(encrypted).as_posix()], bundle.read_bytes())
            self.assertEqual(len([name for name in remote if name.endswith('.s3fenc')]), 2)
            self.assertEqual(len([name for name in json.loads(remote[MANIFEST])['files'] if name.endswith('.s3fenc')]), 2)
        local = self.root / 'remote-copy'
        for name, content in remote.items():
            path = local / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(content)
        validate_snapshot(local)
        validate_encrypted_snapshot(local)
        decrypt_snapshot(local / bundle.relative_to(encrypted), self.root / 'decrypted', KEY)
        self.assertEqual((self.root / 'decrypted/data/catalog.jsonl').read_bytes(),
                         (self.root / 'dataset/data/catalog.jsonl').read_bytes())

    def test_public_upload_into_encrypted_only_repo_handles_new_and_legacy_cards(self):
        encrypted, bundle = self.encrypt()
        original = self.files(self.destination)
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                initial = self.files(encrypted)
                if legacy:
                    manifest = json.loads(initial[MANIFEST])
                    manifest['files']['README.md'] = manifest['files'].pop(CARD_PATH)
                    initial['README.md'] = initial.pop(CARD_PATH)
                    initial[MANIFEST] = json.dumps(manifest).encode()
                api, remote, download = self.memory_hub(initial)
                with patch('huggingface_hub.HfApi', return_value=api), patch('huggingface_hub.hf_hub_download', side_effect=download):
                    publish_dataset(self.destination, 'tester/mixed')
                self.assertEqual({name: remote[name] for name in original}, original)
                self.assertEqual(remote[bundle.relative_to(encrypted).as_posix()], bundle.read_bytes())
                self.assertEqual(remote[CARD_PATH], CARD)
                self.assertNotIn('README.md', json.loads(remote[MANIFEST])['files'])
                self.assertEqual(self.files(self.destination), original, 'Publication must not change the local snapshot')

    def test_legacy_local_encrypted_snapshot_can_be_published_alongside_public_data(self):
        encrypted, _ = self.encrypt()
        manifest = json.loads((encrypted / MANIFEST).read_text())
        manifest['files']['README.md'] = manifest['files'].pop(CARD_PATH)
        (encrypted / CARD_PATH).rename(encrypted / 'README.md')
        (encrypted / MANIFEST).write_text(json.dumps(manifest))
        initial = self.files(self.destination)
        api, remote, download = self.memory_hub(initial)
        with patch('huggingface_hub.HfApi', return_value=api), patch('huggingface_hub.hf_hub_download', side_effect=download):
            publish_encrypted_dataset(encrypted, 'tester/mixed')
        self.assertEqual({name: remote[name] for name in initial}, initial)
        self.assertEqual(remote[CARD_PATH], CARD)
        self.assertNotIn('README.md', json.loads(remote[MANIFEST])['files'])

    def test_missing_encrypted_bundle_blocks_either_upload_without_changes(self):
        encrypted, bundle = self.encrypt()
        initial = self.files(encrypted)
        initial.pop(bundle.relative_to(encrypted).as_posix())
        api, remote, download = self.memory_hub(initial)
        with patch('huggingface_hub.HfApi', return_value=api), patch('huggingface_hub.hf_hub_download', side_effect=download):
            for publisher, source in ((publish_dataset, self.destination), (publish_encrypted_dataset, encrypted)):
                with self.assertRaisesRegex(ValueError, 'missing previously published files'):
                    publisher(source, 'tester/mixed')
        api.upload_folder.assert_not_called()
        self.assertEqual(remote, initial)

    def test_encrypted_upload_rejects_unmanaged_bundle_collision(self):
        encrypted, bundle = self.encrypt()
        initial = self.files(self.destination)
        initial[bundle.relative_to(encrypted).as_posix()] = b'An existing unindexed bundle must survive'
        api, remote, download = self.memory_hub(initial)
        with patch('huggingface_hub.HfApi', return_value=api), patch('huggingface_hub.hf_hub_download', side_effect=download):
            with self.assertRaisesRegex(ValueError, 'already exists'):
                publish_encrypted_dataset(encrypted, 'tester/mixed')
        api.upload_folder.assert_not_called()
        self.assertEqual(remote, initial)

    def test_changed_bundle_during_staging_never_uploads(self):
        encrypted, bundle = self.encrypt()
        api = MagicMock()
        def inspect_repo(*args, **kwargs):
            bundle.write_bytes(b'changed after validation')
            return types.SimpleNamespace(sha='head', siblings=[])
        api.repo_info.side_effect = inspect_repo
        with patch('huggingface_hub.HfApi', return_value=api), self.assertRaisesRegex(ValueError, 'changed before upload'):
            publish_encrypted_dataset(encrypted, 'tester/dataset')
        api.upload_folder.assert_not_called()

    def test_synthetic_demo_has_no_network_or_user_data(self):
        with patch('huggingface_hub.HfApi') as api, patch('huggingface_hub.hf_hub_download') as download:
            report = run_demo()
        self.assertTrue(report['synthetic_only'])
        self.assertTrue(report['temporary_files_removed'])
        self.assertTrue(report['decryption_verified'])
        self.assertTrue(report['source_files_unchanged'])
        self.assertFalse(report['uploaded'])
        api.assert_not_called(); download.assert_not_called()


if __name__ == '__main__':
    unittest.main()
