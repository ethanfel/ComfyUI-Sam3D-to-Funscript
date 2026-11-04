import json
import threading
import unittest
from unittest.mock import patch

import test_public_dataset as fixtures
from sam3d_funscript.dataset_upload import DatasetUpload, RUNNING
from sam3d_funscript.processing_store import PlanConflict
from sam3d_funscript.public_dataset import validate_snapshot


class DatasetUploadTests(unittest.TestCase):
    clip = fixtures.PublicDatasetTests.clip

    def setUp(self):
        fixtures.PublicDatasetTests.setUp(self)
        self.upload = DatasetUpload(self.store.root)
        auth = patch('sam3d_funscript.dataset_upload.credentials', return_value=dict(available=True, authenticated=True))
        auth.start(); self.addCleanup(auth.stop)
        self.addCleanup(lambda: RUNNING.discard((str(self.store.root), self.folder)))

    def start(self):
        with patch('sam3d_funscript.dataset_upload.threading.Thread'):
            return self.upload.start(self.folder, 'tester/example')

    def test_upload_preserves_review_status_tags_and_source_files(self):
        clip, _, _ = self.clip(approved=True, quality=4, audio_sync=True, intensity=3)
        self.store.review(self.folder, clip, 4, audio_sync=True, intensity=3, tags=['woman', 'dancing'])
        self.clip('124', quality=5)
        original = {path: path.read_bytes() for path in self.root.rglob('*') if path.is_file()}
        started = self.start()
        self.assertEqual(started['job']['stage'], 'building')
        self.assertTrue(started['use_folder_approval'])
        self.assertTrue(started['busy'])
        paths = []
        def publish(directory, repo):
            paths.append(directory)
            self.assertEqual(repo, 'tester/example')
            self.assertEqual(self.upload.read(self.folder)['job']['stage'], 'uploading')
            manifest = validate_snapshot(directory)
            self.assertEqual(manifest['review_policy'], 'folder-approval')
            self.assertEqual(manifest['review_counts'], {'approved': 1, 'draft': 1})
            rows = {row['civitai_id']: row for row in map(json.loads, (directory / 'data/catalog.jsonl').read_text().splitlines())}
            row = rows['123']
            self.assertEqual(rows['124']['review_status'], 'draft')
            self.assertEqual(row['tags'], ['dancing', 'woman'])
            self.assertEqual(row['review_status'], 'approved')
            self.assertEqual((row['quality'], row['audio_sync'], row['intensity']), (4, True, 3))
            return dict(url='https://huggingface.co/datasets/tester/example', commit='abc', videos=2, variants=2, scripts=4)
        with patch('sam3d_funscript.dataset_upload.publish_dataset', side_effect=publish) as published:
            self.upload.run(self.folder, 'tester/example')
        published.assert_called_once()
        done = DatasetUpload(self.store.root).read(self.folder)
        self.assertEqual(done['job']['stage'], 'complete')
        self.assertEqual(done['last_upload'], done['job'])
        self.assertFalse(done['busy'])
        self.assertFalse(paths[0].exists(), 'Temporary export is cleaned up')
        for path, data in original.items():
            self.assertEqual(path.read_bytes(), data, str(path))

    def test_background_worker_does_not_block_and_rejects_duplicate(self):
        self.clip()
        entered, finish = threading.Event(), threading.Event()
        def publish(*args):
            entered.set()
            if not finish.wait(5):
                raise RuntimeError('Test timed out')
            raise RuntimeError('Simulated upload failure')
        with patch('sam3d_funscript.dataset_upload.publish_dataset', side_effect=publish):
            state = self.upload.start(self.folder, 'tester/example')
            try:
                self.assertTrue(state['busy'])
                self.assertTrue(entered.wait(5))
                with self.assertRaises(PlanConflict):
                    self.upload.start(self.folder, 'tester/example')
            finally:
                finish.set()
                for worker in threading.enumerate():
                    if worker.name == 's3f-dataset-upload':
                        worker.join(5)
        self.assertEqual(self.upload.read(self.folder)['job']['stage'], 'error')
        self.assertFalse(self.upload.read(self.folder)['busy'])

    def test_empty_snapshot_does_not_publish(self):
        self.start()
        with patch('sam3d_funscript.dataset_upload.publish_dataset') as publish:
            self.upload.run(self.folder, 'tester/example')
        publish.assert_not_called()
        self.assertEqual(self.upload.read(self.folder)['job']['stage'], 'empty')
        self.assertFalse(self.upload.read(self.folder)['busy'])

    def test_video_action_is_always_encrypted_independent_of_category_and_scripts(self):
        self.clip(folder='One');self.clip('124',folder='Two')
        key='synthetic-video-upload-key'
        with patch('sam3d_funscript.dataset_upload.threading.Thread') as worker:
            for options in (dict(videos=True),dict(videos='true',encrypted=True,encryption_key=key),
                            dict(videos=True,encrypted=True,category='One',encryption_key=key)):
                with self.assertRaises(ValueError):self.upload.start(self.folder,'tester/example',**options)
            worker.assert_not_called()
            options=dict(videos=True,encrypted=True,encryption_key=key,simulate=True)
            started=self.upload.start(self.folder,None,**options)
        self.assertTrue(started['encrypted_video_uploads']);self.assertTrue(started['job']['videos'])
        with patch('sam3d_funscript.dataset_upload.build_dataset') as scripts, \
             patch('sam3d_funscript.encrypted_videos.remote_files') as remote, \
             patch('sam3d_funscript.encrypted_videos.publish_encrypted_dataset') as publish:
            self.upload.run(self.folder,None,**options)
        scripts.assert_not_called();remote.assert_not_called();publish.assert_not_called()
        result=self.upload.read(self.folder)
        self.assertEqual(result['job']['stage'],'simulated')
        self.assertEqual(result['job']['result']['video_files'],2)
        self.assertNotIn(key,self.upload.path(self.folder).read_text())
        self.assertEqual(list(self.upload.directory.glob('snapshot-*')),[])

    def test_metadata_only_workspace_still_uploads(self):
        _, _, session = self.clip(audio_sync=True)
        self.store.editors.path(session).unlink()
        self.start()
        def publish(directory, repo):
            manifest = validate_snapshot(directory)
            self.assertEqual((manifest['videos'], manifest['variants'], manifest['scripts']), (1, 0, 0))
            self.assertTrue(json.loads((directory / 'data/videos.jsonl').read_text())['audio_sync'])
            return dict(commit='metadata', videos=1, variants=0, scripts=0)
        with patch('sam3d_funscript.dataset_upload.publish_dataset', side_effect=publish) as published:
            self.upload.run(self.folder, 'tester/example')
        published.assert_called_once()
        self.assertEqual(self.upload.read(self.folder)['job']['stage'], 'complete')

    def test_failure_preserves_last_success_and_settings(self):
        self.clip(approved=True)
        self.start()
        def publish(directory, repo):
            self.assertEqual(validate_snapshot(directory)['review_counts'], {'approved': 1})
            return dict(commit='abc')
        with patch('sam3d_funscript.dataset_upload.publish_dataset', side_effect=publish):
            self.upload.run(self.folder, 'tester/example')
        previous = self.upload.read(self.folder)['last_upload']
        self.assertIsNotNone(previous)
        self.start()
        with patch('sam3d_funscript.dataset_upload.build_dataset', side_effect=OSError('Disk full')):
            self.upload.run(self.folder, 'tester/example')
        state = self.upload.read(self.folder)
        self.assertEqual(state['last_upload'], previous)
        self.assertEqual(state['job']['error'], 'Disk full')
        self.assertTrue(state['use_folder_approval'])
        self.assertFalse(state['busy'])
        self.assertEqual(list(self.upload.directory.glob('snapshot-*')), [])

    def test_restart_reports_interrupted_and_allows_retry(self):
        self.start()
        RUNNING.discard((str(self.store.root), self.folder))
        self.assertEqual(DatasetUpload(self.store.root).read(self.folder)['job']['stage'], 'interrupted')
        self.assertEqual(self.start()['job']['stage'], 'building')

    def test_legacy_setting_cannot_force_approved_scripts_to_draft(self):
        self.clip(approved=True)
        self.upload.directory.mkdir()
        self.upload.path(self.folder).write_text(json.dumps(dict(
            repo='tester/example', use_folder_approval=False, job={'stage': 'idle'}, last_upload=None)))
        self.assertTrue(self.upload.read(self.folder)['use_folder_approval'])
        self.start()
        def publish(directory, repo):
            self.assertEqual(validate_snapshot(directory)['review_counts'], {'approved': 1})
            return dict(commit='abc')
        with patch('sam3d_funscript.dataset_upload.publish_dataset', side_effect=publish):
            self.upload.run(self.folder, 'tester/example')
        self.assertEqual(self.upload.read(self.folder)['job']['stage'], 'complete')

    def test_invalid_settings_or_missing_login_do_not_start_worker(self):
        with patch('sam3d_funscript.dataset_upload.threading.Thread') as worker:
            for repo in (None, '', 'dataset', '../somewhere', 'https://huggingface.co/datasets/tester/test'):
                with self.assertRaises(ValueError):
                    self.upload.start(self.folder, repo)
            with patch('sam3d_funscript.dataset_upload.credentials', return_value=dict(available=True, authenticated=False)):
                with self.assertRaisesRegex(ValueError, 'hf auth login'):
                    self.upload.start(self.folder, 'tester/example')
            worker.assert_not_called()
        self.assertFalse(self.upload.path(self.folder).exists())

    def test_encrypted_simulation_never_uploads_or_persists_key(self):
        self.clip(folder='Example month/dance')
        self.clip('124', folder='Other month')
        original = {path: path.read_bytes() for path in self.root.rglob('*') if path.is_file()}
        key = 'simulation-key-never-saved-1234'
        options = dict(encrypted=True, category='Example month', encryption_key=key, simulate=True)
        with patch('sam3d_funscript.dataset_upload.credentials', return_value=dict(available=False, authenticated=False)), \
             patch('sam3d_funscript.dataset_upload.threading.Thread') as worker, \
             patch('sam3d_funscript.dataset_upload.publish_dataset') as plain, \
             patch('sam3d_funscript.dataset_upload.publish_encrypted_dataset') as encrypted:
            started = self.upload.start(self.folder, None, **options)
            self.assertNotIn(key, json.dumps(started))
            self.assertEqual(worker.call_args.kwargs['kwargs'], options)
            self.upload.run(self.folder, None, **options)
        plain.assert_not_called(); encrypted.assert_not_called()
        state = self.upload.read(self.folder)
        self.assertEqual(state['job']['stage'], 'simulated')
        self.assertEqual(state['job']['result']['videos'], 1)
        self.assertIsNone(state['last_upload'])
        self.assertEqual(state['repo'], '')
        self.assertFalse(state['busy'])
        self.assertEqual(list(self.upload.directory.glob('snapshot-*')), [])
        self.assertNotIn(key, self.upload.path(self.folder).read_text())
        for path, content in original.items():
            self.assertEqual(path.read_bytes(), content)

    def test_encrypted_worker_passes_only_encrypted_directory_to_mock_publisher(self):
        from sam3d_funscript.encrypted_dataset import validate_encrypted_snapshot, decrypt_snapshot
        from pathlib import Path
        self.clip(folder='Example month/dance')
        key = 'synthetic-encryption-test-key'
        options = dict(encrypted=True, category='Example month', encryption_key=key)
        with patch('sam3d_funscript.dataset_upload.threading.Thread'):
            self.upload.start(self.folder, 'tester/encrypted', **options)
        def publish(directory, repo):
            manifest = validate_encrypted_snapshot(directory)
            bundle = next(name for name in manifest['files'] if name.endswith('.s3fenc'))
            recovered = decrypt_snapshot(directory / bundle, Path(directory).parent / 'test-recovered', key)
            self.assertEqual(recovered['videos'], 1)
            return dict(commit='simulated-commit', bundles=[bundle])
        with patch('sam3d_funscript.encrypted_sync.publish_encrypted_dataset', side_effect=publish) as encrypted, \
             patch('sam3d_funscript.encrypted_sync.remote_files', return_value={}), \
             patch('sam3d_funscript.dataset_upload.publish_dataset') as plain:
            self.upload.run(self.folder, 'tester/encrypted', **options)
        plain.assert_not_called(); encrypted.assert_called_once()
        state = self.upload.read(self.folder)
        self.assertEqual(state['last_upload']['result']['commit'], 'simulated-commit')
        self.assertTrue(state['last_upload']['encrypted'])
        self.assertNotIn(key, self.upload.path(self.folder).read_text())

    def test_combined_sync_keeps_scripts_mode_and_always_encrypts_media(self):
        self.clip(folder='Example')
        key='synthetic-combined-sync-key'
        for encrypted in (False, True):
            options=dict(encrypted=encrypted, encryption_key=key, include_videos=True,
                         **({'category':'Example'} if encrypted else {}))
            with patch('sam3d_funscript.dataset_upload.threading.Thread'):
                self.upload.start(self.folder,'tester/combined',**options)
            scripts=dict(videos=1, uploaded_files=2, unchanged_files=3, commit='scripts-commit')
            def media(store, folder, repo, received_key, temporary, receipts, update, **kwargs):
                state=self.upload.read(folder)
                self.assertTrue(state['busy']);self.assertEqual(state['job']['phase'],'videos')
                self.assertEqual(state['job']['script_result']['uploaded_files'],2)
                self.assertEqual(received_key,key);self.assertNotIn('category',kwargs)
                update(videos=True,stage='scanning')
                return dict(video_files=1, uploaded=0, unchanged=1, checked=1, commit='media-commit')
            with patch('sam3d_funscript.dataset_upload.publish_dataset',return_value=scripts) as public, \
                 patch('sam3d_funscript.dataset_upload.sync_snapshot',return_value=scripts) as secret, \
                 patch('sam3d_funscript.encrypted_videos.upload_videos',side_effect=media):
                self.upload.run(self.folder,'tester/combined',**options)
            self.assertEqual(public.call_count,not encrypted);self.assertEqual(secret.call_count,encrypted)
            state=self.upload.read(self.folder)
            self.assertEqual(state['job']['stage'],'complete');self.assertTrue(state['last_upload']['combined'])
            self.assertEqual(state['last_upload']['result']['script_result']['uploaded_files'],2)
            self.assertNotIn(key,self.upload.path(self.folder).read_text())

    def test_combined_video_failure_preserves_finished_script_phase(self):
        self.clip()
        options=dict(include_videos=True,encryption_key='synthetic-combined-sync-key')
        with patch('sam3d_funscript.dataset_upload.threading.Thread'):
            self.upload.start(self.folder,'tester/combined',**options)
        with patch('sam3d_funscript.dataset_upload.publish_dataset',return_value=dict(videos=1,commit='scripts-commit')), \
             patch('sam3d_funscript.encrypted_videos.upload_videos',side_effect=OSError('Network interrupted')):
            self.upload.run(self.folder,'tester/combined',**options)
        state=self.upload.read(self.folder)
        self.assertEqual(state['job']['stage'],'error');self.assertEqual(state['job']['script_result']['commit'],'scripts-commit')
        self.assertIsNone(state['last_upload']);self.assertFalse(state['busy'])

    def test_combined_key_validation_precedes_any_public_upload(self):
        with patch('sam3d_funscript.dataset_upload.threading.Thread') as worker:
            for options in (dict(include_videos=True),dict(include_videos='true'),
                            dict(include_videos=True,encryption_key='short'),dict(include_videos=True,videos=True,encrypted=True)):
                with self.assertRaises(ValueError):self.upload.start(self.folder,'tester/combined',**options)
            worker.assert_not_called()

    def test_cleanup_is_separate_previewed_and_preserves_upload_preferences(self):
        key='synthetic-cleanup-test-key'
        with patch('sam3d_funscript.dataset_upload.threading.Thread') as worker:
            for options in (dict(cleanup='apply'),dict(cleanup='apply',encryption_key=key),
                            dict(cleanup='preview',simulate=True,encryption_key=key),
                            dict(cleanup='preview',include_videos=True,encryption_key=key)):
                with self.assertRaises(ValueError):self.upload.start(self.folder,'tester/mixed',**options)
            worker.assert_not_called()
            result=self.upload.start(self.folder,'tester/mixed',cleanup='preview',encryption_key=key)
        self.assertTrue(result['dataset_cleanup']);self.assertTrue(result['busy'])
        plan=dict(token='a'*64,files=['index/aa/example.json'],missing=[],public_clips=1,media_files=0,protected_media=0)
        with patch('sam3d_funscript.dataset_cleanup.cleanup_dataset',return_value=plan) as cleanup:
            self.upload.run(self.folder,'tester/mixed',cleanup='preview',encryption_key=key)
        self.assertIsNone(cleanup.call_args.kwargs['token'])
        state=self.upload.read(self.folder);self.assertEqual(state['job']['stage'],'cleanup_ready');self.assertFalse(state['busy'])
        self.assertIsNone(state['last_upload']);self.assertNotIn(key,self.upload.path(self.folder).read_text())
        with patch('sam3d_funscript.dataset_upload.threading.Thread'):
            self.upload.start(self.folder,'tester/mixed',cleanup='apply',cleanup_token=plan['token'],encryption_key=key)
        with patch('sam3d_funscript.dataset_cleanup.cleanup_dataset',return_value={**plan,'deleted_files':1}) as cleanup:
            self.upload.run(self.folder,'tester/mixed',cleanup='apply',cleanup_token=plan['token'],encryption_key=key)
        self.assertEqual(cleanup.call_args.kwargs['token'],plan['token'])
        self.assertEqual(self.upload.read(self.folder)['job']['stage'],'cleaned')

    def test_encryption_options_fail_closed_and_errors_redact_key(self):
        key = 'synthetic-test-secret-key'
        self.clip(folder='Example month')
        with patch('sam3d_funscript.dataset_upload.threading.Thread') as worker:
            for options in (dict(encrypted=True), dict(encrypted='true'), dict(simulate=True),
                            dict(encryption_key=key), dict(encrypted=True, category='Missing', encryption_key=key)):
                with self.assertRaises(ValueError):
                    self.upload.start(self.folder, 'tester/encrypted', **options)
            worker.assert_not_called()
        options = dict(encrypted=True, category='Example month', encryption_key=key, simulate=True)
        with patch('sam3d_funscript.dataset_upload.threading.Thread'):
            self.upload.start(self.folder, None, **options)
        with patch('sam3d_funscript.dataset_upload.encrypt_snapshot', side_effect=RuntimeError('Error ' + key)):
            self.upload.run(self.folder, None, **options)
        self.assertEqual(self.upload.read(self.folder)['job']['error'], 'Error [redacted]')
        self.assertNotIn(key, self.upload.path(self.folder).read_text())

    def test_interrupted_encryption_keeps_mode_without_saving_key(self):
        self.clip(folder='Example month')
        with patch('sam3d_funscript.dataset_upload.threading.Thread'):
            self.upload.start(self.folder, None, encrypted=True, category='Example month',
                              encryption_key='synthetic-test-secret-key', simulate=True)
        RUNNING.discard((str(self.store.root), self.folder))
        job = self.upload.read(self.folder)['job']
        self.assertEqual(job['stage'], 'interrupted')
        self.assertTrue(job['encrypted'])
        self.assertIn('simulation', job['error'])
        self.assertNotIn('encryption_key', job)


if __name__ == '__main__':
    unittest.main()
