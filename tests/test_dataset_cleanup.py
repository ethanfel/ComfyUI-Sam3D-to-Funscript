import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_encrypted_videos import EncryptedVideoTests, KEY
from sam3d_funscript.dataset_cleanup import cleanup_dataset
from sam3d_funscript.public_dataset import build_dataset, publish_dataset, validate_snapshot
from sam3d_funscript.encrypted_dataset import MANIFEST, encrypt_snapshot, publish_encrypted_dataset
from sam3d_funscript.encrypted_videos import read_index


class DatasetCleanupTests(unittest.TestCase):
    setUp=EncryptedVideoTests.setUp
    clip=EncryptedVideoTests.clip
    video=EncryptedVideoTests.video
    run_upload=EncryptedVideoTests.run_upload
    memory_hub=EncryptedVideoTests.memory_hub

    def cleanup(self,token=None,key=KEY):
        with tempfile.TemporaryDirectory(dir=self.root) as temporary:
            return cleanup_dataset(self.store,self.folder,'tester/mixed',key,temporary,self.root/'receipts.json',lambda **kw:None,token=token)

    def test_preview_then_cleanup_keeps_local_files_scripts_history_and_unrelated_files(self):
        self.clip('123');self.clip('124')
        # A unique extra video lets the fixture's identical script sources share one blob.
        removed=self.video('Gone/extra.mp4',b'removed video')
        api,remote,download=self.memory_hub()
        with patch('huggingface_hub.HfApi',return_value=api),patch('huggingface_hub.hf_hub_download',side_effect=download):
            first,_=self.run_upload()
            build_dataset(self.store.root,self.destination,folders=[self.folder]);publish_dataset(self.destination,'tester/mixed')
            encrypted=self.root/'scripts';scripts=encrypt_snapshot(self.destination,encrypted,KEY)
            publish_encrypted_dataset(encrypted,'tester/mixed');remote['user-notes.md']=b'keep me'
            removed.unlink();(self.videos/'PrivateCreator_civitai_124_original.mp4').unlink()
            before=dict(remote);local={p:p.read_bytes() for p in self.videos.rglob('*') if p.is_file()}
            preview=self.cleanup();self.assertEqual(remote,before,'Preview makes no remote mutation')
            self.assertEqual((preview['public_clips'],preview['media_files']),(1,1))
            result=self.cleanup(preview['token']);self.assertGreater(result['deleted_files'],0)
            self.assertEqual(remote['user-notes.md'],b'keep me');self.assertEqual(remote[scripts['bundle']],before[scripts['bundle']])
            self.assertNotIn(first['video_index'],remote)
            snapshot=self.root/'remote';snapshot.mkdir()
            for name,checksum in json.loads(remote['manifest.json'])['files'].items():
                target=snapshot/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(remote[name])
            (snapshot/'manifest.json').write_bytes(remote['manifest.json'])
            self.assertEqual(validate_snapshot(snapshot)['videos'],1)
            index=self.root/'latest';index.write_bytes(remote[result['video_index']]);self.assertEqual(read_index(index,KEY)['video_files'],1)
            self.assertEqual(local,{p:p.read_bytes() for p in self.videos.rglob('*') if p.is_file()})
            calls=api.upload_folder.call_count;again=self.cleanup();self.assertEqual(again['files'],[])
            self.cleanup(again['token']);self.assertEqual(api.upload_folder.call_count,calls)

    def test_changed_remote_or_local_library_invalidates_preview(self):
        source=self.video();api,remote,download=self.memory_hub()
        with patch('huggingface_hub.HfApi',return_value=api),patch('huggingface_hub.hf_hub_download',side_effect=download):
            self.run_upload();source.unlink();preview=self.cleanup();calls=api.upload_folder.call_count
            self.video('New/new.mp4')
            with self.assertRaisesRegex(ValueError,'changed since'):self.cleanup(preview['token'])
            self.assertEqual(api.upload_folder.call_count,calls)
            preview=self.cleanup();self.run_upload();calls=api.upload_folder.call_count
            with self.assertRaisesRegex(ValueError,'changed since'):self.cleanup(preview['token'])
            self.assertEqual(api.upload_folder.call_count,calls)

    def test_unsynced_current_media_blocks_removal_of_backups(self):
        source=self.video();api,remote,download=self.memory_hub()
        with patch('huggingface_hub.HfApi',return_value=api),patch('huggingface_hub.hf_hub_download',side_effect=download):
            self.run_upload();source.unlink();self.video('new.mp4',b'not uploaded yet');before=dict(remote)
            with self.assertRaisesRegex(ValueError,'Sync videos before'):self.cleanup()
            self.assertEqual(remote,before)

    def test_moves_and_shared_content_are_not_missing_media(self):
        first=self.video('A/first.mp4');second=self.video('B/second.mp4')
        api,remote,download=self.memory_hub()
        with patch('huggingface_hub.HfApi',return_value=api),patch('huggingface_hub.hf_hub_download',side_effect=download):
            self.run_upload();first.unlink();second.rename(self.videos/'renamed.mp4')
            self.assertEqual(self.cleanup()['files'],[])

    def test_public_only_cleanup_preserves_clips_whose_scripts_need_reprocessing(self):
        _,plan,_=self.clip('123');self.clip('124')
        api,remote,download=self.memory_hub()
        with patch('huggingface_hub.HfApi',return_value=api),patch('huggingface_hub.hf_hub_download',side_effect=download):
            build_dataset(self.store.root,self.destination,folders=[self.folder]);publish_dataset(self.destination,'tester/mixed')
            value=self.store.plans.read(plan);value['result_current']=False;self.store.plans.write(value)
            (self.videos/'PrivateCreator_civitai_124_original.mp4').unlink()
            preview=self.cleanup();self.assertEqual(preview['public_clips'],1)
            self.assertEqual(preview['missing'][0]['name'],'Civitai 124')
            self.cleanup(preview['token']);self.assertEqual(json.loads(remote['manifest.json'])['scripts'],2)

    def test_other_key_history_protects_unverified_media_references(self):
        source=self.video();api,remote,download=self.memory_hub()
        with patch('huggingface_hub.HfApi',return_value=api),patch('huggingface_hub.hf_hub_download',side_effect=download):
            self.run_upload();self.run_upload(key=KEY+'other');source.unlink();before=dict(remote)
            preview=self.cleanup();self.assertEqual(preview['media_files'],0);self.assertEqual(preview['protected_media'],1)
            self.cleanup(preview['token']);self.assertEqual(remote,before)

    def test_empty_library_gets_an_empty_index_and_subsequent_sync_is_noop(self):
        source=self.video();api,remote,download=self.memory_hub()
        with patch('huggingface_hub.HfApi',return_value=api),patch('huggingface_hub.hf_hub_download',side_effect=download):
            self.run_upload();source.unlink();preview=self.cleanup();result=self.cleanup(preview['token'])
            path=self.root/'empty';path.write_bytes(remote[result['video_index']]);self.assertEqual(read_index(path,KEY)['files'],[])
            calls=api.upload_folder.call_count;self.run_upload();self.assertEqual(api.upload_folder.call_count,calls)

    def test_unavailable_media_blocks_cleanup(self):
        with patch('sam3d_funscript.dataset_cleanup.video_sources',return_value=([],[dict(name='missing',reason='unavailable')])),patch('huggingface_hub.HfApi') as api:
            api.return_value.repo_info.return_value.sha='head';api.return_value.repo_info.return_value.siblings=[]
            with self.assertRaisesRegex(ValueError,'unavailable'):self.cleanup()
            api.return_value.upload_folder.assert_not_called()


if __name__=='__main__':unittest.main()
