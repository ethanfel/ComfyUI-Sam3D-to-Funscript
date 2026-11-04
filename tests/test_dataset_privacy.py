"""Private categories must never enter or be resurrected by a public refresh."""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import test_public_dataset as fixtures
from sam3d_funscript.dataset_privacy import protect_category, protected_categories, policy_path, SIDECAR
from sam3d_funscript.dataset_upload import DatasetUpload, RUNNING
from sam3d_funscript.public_dataset import build_dataset, encoded_video_id, publish_dataset, validate_snapshot, preserve_published_videos


class PrivacyTests(unittest.TestCase):
    setUp = fixtures.PublicDatasetTests.setUp
    clip = fixtures.PublicDatasetTests.clip

    def rows(self, root):
        return [json.loads(s) for s in (root/'data/videos.jsonl').read_text().splitlines()]

    def protect(self, category='Private'):
        protect_category(self.store.root, self.folder, category)

    def test_physical_labels_and_foley_exclude_whole_clip_and_descendants(self):
        self.clip('123', folder='PRIVATE/Nested/Deep')
        labeled, _, _ = self.clip('124', folder='Public')
        sound, _, _ = self.clip('125', folder='Public')
        self.clip('126', folder='Private extra')
        state=self.store.read(self.folder)
        state['decisions'][labeled]['category_paths']=['Public/Also', 'Private/Secret']
        state['foley']={'clips':{sound:{'takes':[{'category_paths':['Private/Audio']}]}}}
        self.store.write(state);self.protect()
        result=build_dataset(self.store.root,self.destination,folders=[self.folder])
        self.assertEqual(result['videos'],1)
        self.assertEqual(str(self.rows(self.destination)[0]['civitai_id']),'126')
        manifest=validate_snapshot(self.destination)
        self.assertNotIn(SIDECAR,manifest['files'])
        for name in manifest['files']:
            for value in ('123','124','125'):
                self.assertNotIn(encoded_video_id(value),(self.destination/name).read_text())
        # The local publication policy itself must also be excluded by the upload allowlist.
        api=MagicMock();api.repo_info.return_value=SimpleNamespace(private=False,sha='head',siblings=[])
        api.upload_folder.return_value=SimpleNamespace(oid='next')
        with patch('huggingface_hub.HfApi',return_value=api): publish_dataset(self.destination,'owner/dataset')
        self.assertNotIn(SIDECAR,api.upload_folder.call_args.kwargs['allow_patterns'])

    def test_encrypted_category_build_still_contains_private_records(self):
        self.clip(folder='Private/Nested');self.protect()
        result=build_dataset(self.store.root,self.destination,folders=[self.folder],category='Private')
        self.assertEqual(result['videos'],1)
        self.assertFalse((self.destination/SIDECAR).exists())

    def test_refresh_removes_private_records_instead_of_retaining_them(self):
        self.clip('123',folder='Private/Nested');self.clip('124',folder='Public')
        build_dataset(self.store.root,self.destination,folders=[self.folder])
        old=self.destination;previous=validate_snapshot(old)
        # Remove the private source locally: remote category metadata must still block retention.
        for p in (self.videos/'Private').rglob('*.mp4'): p.unlink()
        self.protect();fresh=self.root/'fresh'
        build_dataset(self.store.root,fresh,folders=[self.folder])
        merged,manifest,retained=preserve_published_videos(fresh,previous,lambda name:(old/name).read_bytes(),self.root/'merged')
        self.assertEqual(retained,0);self.assertEqual(manifest['videos'],1)
        self.assertEqual(str(self.rows(merged)[0]['civitai_id']),'124')
        api=MagicMock();api.repo_info.return_value=SimpleNamespace(private=False,sha='head',siblings=[SimpleNamespace(rfilename=n) for n in [*previous['files'],'manifest.json']])
        api.upload_folder.return_value=SimpleNamespace(oid='next')
        with patch('huggingface_hub.HfApi',return_value=api),patch('huggingface_hub.hf_hub_download',side_effect=lambda repo,name,**kwargs:str(old/name)):
            publish_dataset(fresh,'owner/data')
        deleted=api.upload_folder.call_args.kwargs['delete_patterns']
        self.assertTrue(any(encoded_video_id('123') in name for name in deleted))
        self.assertFalse(any(encoded_video_id('124') in name for name in deleted))

    def test_new_private_label_removes_old_public_identity(self):
        clip,_,_=self.clip();build_dataset(self.store.root,self.destination,folders=[self.folder])
        old=self.destination;previous=validate_snapshot(old)
        state=self.store.read(self.folder);state['decisions'][clip]['category_paths']=['Private/New'];self.store.write(state)
        self.protect();fresh=self.root/'fresh';result=build_dataset(self.store.root,fresh,folders=[self.folder])
        self.assertEqual(result['videos'],0);validate_snapshot(fresh)
        merged,manifest,retained=preserve_published_videos(fresh,previous,lambda name:(old/name).read_bytes(),self.root/'merged')
        self.assertEqual(manifest['videos'],0);self.assertEqual(retained,0);self.assertEqual(self.rows(merged),[])

    def test_empty_public_snapshot_is_published_to_remove_all_private_records(self):
        self.clip(folder='Private');self.protect();u=DatasetUpload(self.store.root)
        u.directory.mkdir();u.path(self.folder).write_text(json.dumps({'job':{},'repo':'owner/data'}))
        with patch('sam3d_funscript.dataset_upload.publish_dataset',return_value={'commit':'clean'}) as publish:
            u.run(self.folder,'owner/data')
        publish.assert_called_once();self.assertEqual(u._read(self.folder)['job']['stage'],'complete')

    def test_protection_survives_switching_back_to_public_upload(self):
        self.clip(folder='Private');u=DatasetUpload(self.store.root)
        self.addCleanup(lambda:RUNNING.discard((str(self.store.root),self.folder)))
        with patch('sam3d_funscript.dataset_upload.credentials',return_value={'available':True,'authenticated':True}),patch('sam3d_funscript.dataset_upload.threading.Thread'):
            u.start(self.folder,'owner/data',encrypted=True,category='Private',encryption_key='synthetic-test-key-only')
            RUNNING.discard((str(self.store.root),self.folder))
            state=u.start(self.folder,'owner/data')
        self.assertFalse(state['metadata_encrypted']);self.assertEqual(state['protected_categories'],['Private'])

    def test_corrupt_privacy_policy_fails_closed(self):
        self.clip();self.protect();policy_path(self.store.root,self.folder).write_text('{broken')
        with self.assertRaises(ValueError):build_dataset(self.store.root,self.destination,folders=[self.folder])
        self.assertFalse(self.destination.exists())

    def test_combined_sync_encrypts_each_protected_category_separately(self):
        self.clip('123',folder='Private/Nested');self.clip('124',folder='OtherPrivate');self.clip('125',folder='Public')
        self.protect();self.protect('OtherPrivate');u=DatasetUpload(self.store.root)
        u.directory.mkdir();u.path(self.folder).write_text(json.dumps({'job':{},'repo':'owner/data'}))
        encrypted=[]
        def public(snapshot, repo):
            self.assertEqual([str(r['civitai_id']) for r in self.rows(snapshot)],['125'])
            return {'commit':'public','videos':1}
        def secret(snapshot,repo,key,temporary,receipts,update):
            encrypted.extend(str(r['civitai_id']) for r in self.rows(snapshot))
            self.assertEqual(key,'synthetic-secret')
            return {'commit':'encrypted'}
        with patch('sam3d_funscript.dataset_upload.publish_dataset',side_effect=public),patch('sam3d_funscript.dataset_upload.sync_snapshot',side_effect=secret),patch('sam3d_funscript.encrypted_videos.upload_videos',return_value={'video_files':3,'commit':'media'}):
            u.run(self.folder,'owner/data',include_videos=True,encryption_key='synthetic-secret')
        self.assertEqual(sorted(encrypted),['123','124'])
        self.assertEqual(u._read(self.folder)['job']['stage'],'complete')


if __name__=='__main__':unittest.main()
