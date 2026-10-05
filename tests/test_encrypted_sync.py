import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_public_dataset as fixtures
import test_encrypted_dataset as encryption_fixtures
from sam3d_funscript.encrypted_sync import sync_snapshot
from sam3d_funscript.encrypted_dataset import decrypt_snapshot, read_snapshot_archive, encrypt_snapshot
from sam3d_funscript.public_dataset import build_dataset, validate_snapshot, publish_dataset


KEY=encryption_fixtures.KEY

class IncrementalSyncTests(unittest.TestCase):
    setUp=fixtures.PublicDatasetTests.setUp
    clip=fixtures.PublicDatasetTests.clip
    memory_hub=encryption_fixtures.EncryptedDatasetTests.memory_hub

    def build(self, name):
        path=self.root/name
        build_dataset(self.store.root,path,folders=[self.folder])
        return path

    def sync(self, path, key=KEY):
        with tempfile.TemporaryDirectory(dir=self.root) as work:
            return sync_snapshot(path,'tester/sync',key,work,self.root/'receipts.json',lambda **kw:None)

    def test_public_repeat_is_noop_and_edit_sends_only_changed_files(self):
        self.clip();first=self.build('first')
        api,remote,download=self.memory_hub()
        with patch('huggingface_hub.HfApi',return_value=api),patch('huggingface_hub.hf_hub_download',side_effect=download):
            publish_dataset(first,'tester/sync')
            second=self.build('second');before=dict(remote);count=api.upload_folder.call_count
            result=publish_dataset(second,'tester/sync')
            self.assertEqual(api.upload_folder.call_count,count);self.assertEqual(remote,before)
            self.assertEqual(result['uploaded_files'],0);self.assertGreater(result['unchanged_files'],0)
            self.clip(pos=55);third=self.build('third')
            result=publish_dataset(third,'tester/sync')
            sent=api.upload_folder.call_args.kwargs['allow_patterns']
            self.assertNotIn('LICENSE',sent);self.assertNotIn('README.md',sent)
            self.assertIn('manifest.json',sent);self.assertGreater(result['uploaded_files'],0)
            self.assertEqual(remote['LICENSE'],before['LICENSE'])

    def test_encrypted_repeat_edit_restore_and_key_change(self):
        self.clip();first=self.build('first')
        api,remote,download=self.memory_hub()
        with patch('huggingface_hub.HfApi',return_value=api),patch('huggingface_hub.hf_hub_download',side_effect=download):
            initial=self.sync(first);original=dict(remote)
            count=api.upload_folder.call_count
            second=self.build('second')
            with patch('sam3d_funscript.encrypted_sync.encrypt_snapshot',side_effect=AssertionError('Unchanged data must not be encrypted again')):
                noop=self.sync(second)
            self.assertEqual(noop['uploaded_files'],0);self.assertEqual(api.upload_folder.call_count,count)
            self.assertEqual(remote,original)
            size=sum((first/name).stat().st_size for name in [*validate_snapshot(first)['files'],'manifest.json'])
            with patch('sam3d_funscript.encrypted_dataset.MAX_BYTES',size-1),self.assertRaisesRegex(ValueError,'512 MiB'):
                encrypt_snapshot(first,self.root/'oversized',KEY,base={'bundle':initial['bundle'],'sha256':'a'*64},previous=validate_snapshot(first))
            self.assertFalse((self.root/'oversized').exists(),'A small delta must not bypass the full restore size limit')
            self.clip(pos=55);third=self.build('third');updated=self.sync(third)
            self.assertTrue(updated['incremental']);self.assertGreater(updated['unchanged_files'],0)
            local=self.root/'downloaded';local.mkdir()
            for name,data in remote.items():
                if name.endswith('.s3fenc'):(local/Path(name).name).write_bytes(data)
            delta=local/Path(updated['bundle']).name
            manifest,files=read_snapshot_archive(delta,KEY)
            self.assertEqual(manifest['encrypted_base']['bundle'],initial['bundle'])
            self.assertNotIn('LICENSE',files);self.assertNotIn('README.md',files)
            self.assertEqual(len(files),updated['uploaded_files'])
            restored=self.root/'restored';decrypt_snapshot(delta,restored,KEY)
            self.assertEqual(validate_snapshot(restored),validate_snapshot(third))
            base=local/Path(initial['bundle']).name;base.write_bytes(b'damaged')
            with self.assertRaisesRegex(ValueError,'base checksum'):
                decrypt_snapshot(delta,self.root/'bad-restore',KEY)
            self.assertFalse((self.root/'bad-restore').exists())
            rotated=self.sync(third,'another-synthetic-key-1234')
            self.assertFalse(rotated['incremental']);self.assertEqual(rotated['unchanged_files'],0)
            self.assertNotIn(KEY,(self.root/'receipts.json').read_text())
            self.assertNotIn('another-synthetic-key-1234',(self.root/'receipts.json').read_text())

    def test_failed_upload_does_not_advance_receipt_and_retry_skips_completed_snapshot(self):
        self.clip();first=self.build('first')
        api,remote,download=self.memory_hub()
        with patch('huggingface_hub.HfApi',return_value=api),patch('huggingface_hub.hf_hub_download',side_effect=download):
            self.sync(first);receipt=(self.root/'receipts.json').read_bytes()
            self.clip(pos=45);second=self.build('second')
            with patch('sam3d_funscript.encrypted_sync.publish_encrypted_dataset',side_effect=OSError('Connection lost')):
                with self.assertRaises(OSError):self.sync(second)
            self.assertEqual((self.root/'receipts.json').read_bytes(),receipt)
            result=self.sync(second);self.assertTrue(result['incremental'])
            count=api.upload_folder.call_count
            self.assertEqual(self.sync(second)['uploaded_files'],0)
            self.assertEqual(api.upload_folder.call_count,count)


if __name__=='__main__':unittest.main()
