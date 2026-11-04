import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_public_dataset as fixtures
import test_encrypted_dataset as encrypted_fixtures
from sam3d_funscript.encrypted_dataset import decrypt_snapshot, validate_encrypted_snapshot, MANIFEST
from sam3d_funscript.encrypted_videos import (MAGIC, INDEX_MAGIC, CHUNK, encrypt_video, read_video, decrypt_video, read_index,
    upload_videos, video_sources, digest_file)
from sam3d_funscript.video import fingerprint

KEY = 'synthetic-video-key-not-for-real-data'


class EncryptedVideoTests(unittest.TestCase):
    setUp = fixtures.PublicDatasetTests.setUp
    clip = fixtures.PublicDatasetTests.clip
    memory_hub = encrypted_fixtures.EncryptedDatasetTests.memory_hub

    def video(self, name='Secret category/private-name.mp4', content=b'private embedded video and audio'*2000):
        path = self.videos/name;path.parent.mkdir(parents=True, exist_ok=True);path.write_bytes(content)
        return path

    def test_stream_roundtrip_keeps_metadata_and_embedded_audio_private(self):
        source = self.video();bundle = self.root/'video.s3fenc'
        metadata = {'source_name':'Secret category/private-name.mp4','civitai_id':'123','kind':'original'}
        with patch('sam3d_funscript.encrypted_videos.CHUNK', 1024):
            result = encrypt_video(source, bundle, KEY, metadata)
            verified = read_video(bundle, KEY)
            output = self.root/'restored'
            self.assertEqual(decrypt_snapshot(bundle, output, KEY), result)
        self.assertEqual(verified, result)
        self.assertEqual((output/'video.mp4').read_bytes(), source.read_bytes())
        self.assertEqual(json.loads((output/'metadata.json').read_text()), result)
        raw = bundle.read_bytes()
        for value in ('private embedded video and audio', 'Secret category', 'private-name', KEY):
            self.assertNotIn(value.encode(), raw)
        self.assertTrue(raw.startswith(MAGIC))
        self.assertEqual(os.stat(bundle).st_mode & 0o777, 0o600)

    def test_wrong_key_tampering_and_truncation_expose_no_decrypted_files(self):
        bundle = self.root/'video.s3fenc';encrypt_video(self.video(), bundle, KEY, {})
        original = bundle.read_bytes()
        for case, data, key in [('key',original,KEY+'wrong'),('header',original[:10]+bytes([original[10]^1])+original[11:],KEY),
                                ('body',original[:500]+bytes([original[500]^1])+original[501:],KEY),
                                ('tag',original[:-1]+bytes([original[-1]^1]),KEY),('truncated',original[:-25],KEY)]:
            bundle.write_bytes(data)
            with self.subTest(case=case), self.assertRaises(ValueError):
                decrypt_video(bundle, self.root/case, key)
            self.assertFalse((self.root/case).exists())
            self.assertEqual(list(self.root.glob('.s3f-decrypt-*')), [])

    def test_source_change_removes_incomplete_ciphertext_and_preserves_existing_output(self):
        source = self.video(content=b'x'*(CHUNK*2));bundle = self.root/'video.s3fenc'
        def changed(count):
            if count == CHUNK: source.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'changed'):
            encrypt_video(source, bundle, KEY, {}, changed)
        self.assertFalse(bundle.exists())
        bundle.write_bytes(b'existing')
        with self.assertRaises(FileExistsError): encrypt_video(source, bundle, KEY, {})
        self.assertEqual(bundle.read_bytes(), b'existing')
        link = self.root/'link.mp4';link.symlink_to(source)
        with self.assertRaisesRegex(ValueError, 'symlink'): encrypt_video(link, self.root/'out', KEY, {})

    def run_upload(self, repo='tester/mixed', key=KEY, simulate=False):
        updates=[]
        with tempfile.TemporaryDirectory(dir=self.root) as temporary:
            result = upload_videos(self.store, self.folder, repo, key, temporary,
                                  self.root/'receipts.json', lambda **kw:updates.append(kw), simulate=simulate)
        return result, updates

    def test_all_categories_without_scripts_and_temporary_skipped_clips_are_included(self):
        self.video('one/plain.mp4');self.video('two/nested/other.webm')
        self.video('.s3f-civitai-review/789/Creator_civitai_789_original.mp4')
        state=self.store.read(self.folder);state['recursive']=False;self.store.write(state)
        entries=self.store.scan(self.folder)['entries'];self.assertEqual(entries,[])
        with patch('sam3d_funscript.encrypted_videos.remote_files') as remote, \
             patch('sam3d_funscript.encrypted_videos.publish_encrypted_dataset') as publish:
            result, _ = self.run_upload(simulate=True)
        self.assertEqual((result['video_files'],result['checked'],result['originals']), (3,3,3))
        self.assertEqual(result['uploaded'],0);remote.assert_not_called();publish.assert_not_called()
        self.assertFalse((self.root/'receipts.json').exists())

    def test_alternates_and_selected_foley_share_original_identity(self):
        clip, _, _ = self.clip(folder='Category')
        original=self.videos/'Category/PrivateCreator_civitai_123_original.mp4'
        source={k:fingerprint(original)[k] for k in ('size','mtime_ns')}
        variant='a'*32;foley='b'*32
        alt=self.store.root/'variants'/self.folder/clip/variant/'video.mp4';alt.parent.mkdir(parents=True);alt.write_bytes(b'alt')
        audio=self.store.root/'foley'/self.folder/clip/foley/'audio.flac';audio.parent.mkdir(parents=True);audio.write_bytes(b'audio')
        playback=audio.with_name('playback.mp4');playback.write_bytes(b'original plus generated audio')
        state=self.store.read(self.folder)
        state['variants']={'clips':{clip:{'takes':[{'id':variant,'source':source,'sha256':digest_file(alt),'name':'My alt'}]}}}
        state['foley']={'clips':{clip:{'selected':foley,'takes':[{'id':foley,'mode':'inner_voice','source':source,'sha256':digest_file(audio),'duration_ms':1000,'sample_rate':32000,'category_paths':['Sound/Rain','Sound/Room']}]}}}
        self.store.write(state)
        with patch('sam3d_funscript.foley.FoleyStore.playback', side_effect=AssertionError('Backup must share the original video')):
            rows, skipped=video_sources(self.store,self.folder)
        self.assertEqual(skipped,[]);self.assertEqual([row['metadata']['kind'] for row in rows],['original','alternate','foley'])
        self.assertEqual({row['metadata']['clip'] for row in rows},{clip})
        self.assertEqual(rows[-1]['path'],audio)
        self.assertEqual(rows[-1]['metadata']['video_owner'],clip)
        self.assertEqual(rows[-1]['metadata']['mode'],'inner_voice')
        self.assertEqual(rows[-1]['metadata']['category_paths'],['Sound/Rain','Sound/Room'])
        bundle=self.root/'audio.s3fenc';encrypt_video(audio,bundle,KEY,rows[-1]['metadata'])
        restored=self.root/'restored-audio';details=decrypt_snapshot(bundle,restored,KEY)
        self.assertEqual(details['file'],'audio.flac')
        self.assertEqual(details['mode'],'inner_voice')
        self.assertEqual((restored/'audio.flac').read_bytes(),b'audio')
        state['foley']['clips'][clip]['selected']=None;self.store.write(state)
        rows, skipped=video_sources(self.store,self.folder)
        self.assertEqual(skipped,[])
        self.assertEqual(rows[-1]['metadata']['kind'],'foley','Category take exports even without replacing the default')
        self.assertFalse(rows[-1]['metadata']['selected'])
        api,remote,download=self.memory_hub()
        with patch('huggingface_hub.HfApi',return_value=api), patch('huggingface_hub.hf_hub_download',side_effect=download):
            result,_=self.run_upload();self.assertEqual(result['uploaded'],3)
            state['foley']['clips'][clip]['takes'][0]['category_paths']=['Sound/New label'];self.store.write(state)
            with patch('sam3d_funscript.encrypted_videos.encrypt_video',side_effect=AssertionError('Only the index should change')):
                relabeled,_=self.run_upload()
            self.assertEqual(relabeled['uploaded'],0)
            latest=self.root/'relabeled-index';latest.write_bytes(remote[relabeled['video_index']])
            self.assertEqual(next(row for row in read_index(latest,KEY)['files'] if row['metadata']['kind']=='foley')['metadata']['category_paths'],['Sound/New label'])
            state['foley']['clips'][clip]['takes'][0]['category_paths']=[];self.store.write(state)
            removed,_=self.run_upload();self.assertEqual((removed['uploaded'],removed['unchanged']),(0,2))
            self.assertNotEqual(removed['video_index'],result['video_index'])
            latest=self.root/'latest-index';latest.write_bytes(remote[removed['video_index']])
            index=read_index(latest,KEY)
            self.assertEqual(index['video_files'],2)
            self.assertTrue(all(row['metadata']['kind']!='foley' for row in index['files']))
            unchanged,_=self.run_upload();self.assertEqual(unchanged['commit'],removed['commit'])

    def test_mock_hf_only_gets_ciphertext_retry_skips_and_new_key_uploads_again(self):
        self.video();self.video('Other/unapproved.mov',b'other bytes')
        api, remote, download = self.memory_hub()
        with patch('huggingface_hub.HfApi',return_value=api), patch('huggingface_hub.hf_hub_download',side_effect=download):
            first,_=self.run_upload();self.assertEqual(first['uploaded'],2)
            second,_=self.run_upload();self.assertEqual((second['uploaded'],second['unchanged']),(0,2))
            self.assertEqual(api.upload_folder.call_count,1)
            changed,_=self.run_upload(key=KEY+'different');self.assertEqual(changed['uploaded'],2)
        self.assertEqual(len([n for n,v in remote.items() if v.startswith(MAGIC)]),4)
        indexes=json.loads(remote[MANIFEST])['video_indexes'];self.assertEqual(len(indexes),2)
        downloaded=self.root/'index.s3fenc';downloaded.write_bytes(remote[indexes[-1]])
        restored=decrypt_snapshot(downloaded,self.root/'restored-index',KEY+'different')
        self.assertEqual(restored['video_files'],2)
        self.assertEqual({row['metadata']['source_name'] for row in restored['files']},{'Secret category/private-name.mp4','Other/unapproved.mov'})
        self.assertEqual({row['bundle'] for row in restored['files']},set(remote)-set(indexes)-{'bundles/README.md',MANIFEST}-{row['bundle'] for row in json.loads((self.root/'receipts.json').read_text())['keys'][0]['files'].values()})
        with self.assertRaises(ValueError):read_index(downloaded,KEY)
        for name, data in remote.items():
            self.assertNotIn('private-name',name);self.assertNotIn(KEY.encode(),data)
            if name.endswith('.s3fenc'):
                self.assertTrue(data.startswith((MAGIC,INDEX_MAGIC)));self.assertNotIn(b'private embedded',data)
        self.assertNotIn(KEY,(self.root/'receipts.json').read_text())

    def test_committed_batch_survives_failure_and_retry_uploads_only_remaining(self):
        self.video('one/a.mp4',b'a');self.video('two/b.mp4',b'b')
        api, remote, download = self.memory_hub();real_upload=api.upload_folder.side_effect
        calls=[0]
        def interrupted(**kw):
            calls[0]+=1
            if calls[0]==2:raise ConnectionError('Network interruption')
            return real_upload(**kw)
        api.upload_folder.side_effect=interrupted
        with patch('huggingface_hub.HfApi',return_value=api), patch('huggingface_hub.hf_hub_download',side_effect=download), \
             patch('sam3d_funscript.encrypted_videos.BATCH_FILES',1):
            with self.assertRaises(ConnectionError):self.run_upload()
            self.assertEqual(len(json.loads((self.root/'receipts.json').read_text())['keys'][0]['files']),1)
            result,_=self.run_upload()
        self.assertEqual((result['uploaded'],result['unchanged']),(1,1))
        self.assertEqual(len([n for n,v in remote.items() if v.startswith(MAGIC)]),2)
        index=self.root/'last-index.s3fenc';index.write_bytes(remote[result['video_index']])
        self.assertEqual(read_index(index,KEY)['video_files'],2,'Retry index includes prior committed videos')

    def test_legacy_receipts_reuse_content_after_move_and_restore_latest_metadata(self):
        source=self.video();api,remote,download=self.memory_hub()
        with patch('huggingface_hub.HfApi',return_value=api),patch('huggingface_hub.hf_hub_download',side_effect=download):
            self.run_upload()
            receipts=self.root/'receipts.json';saved=json.loads(receipts.read_text())
            saved['keys'][0].pop('hashes');saved['keys'][0].pop('indexes');receipts.write_text(json.dumps(saved))
            moved=self.videos/'Classic/new-name.mp4';moved.parent.mkdir();source.rename(moved)
            with patch('sam3d_funscript.encrypted_videos.encrypt_video',side_effect=AssertionError('Must reuse ciphertext')):
                result,_=self.run_upload()
            self.assertEqual((result['uploaded'],result['unchanged']),(0,1))
            index=self.root/'latest-index';index.write_bytes(remote[result['video_index']]);entry=read_index(index,KEY)['files'][0]
            self.assertEqual(entry['metadata']['source_name'],'Classic/new-name.mp4')
            self.assertEqual(entry['metadata']['category'],'Classic')
            bundle=self.root/Path(entry['bundle']).name;bundle.write_bytes(remote[entry['bundle']])
            restored=decrypt_video(bundle,self.root/'restored-latest',KEY,index_entry=entry)
            self.assertEqual(restored['source_name'],'Classic/new-name.mp4')
            self.assertEqual((self.root/'restored-latest/video.mp4').read_bytes(),moved.read_bytes())
            with patch('sam3d_funscript.encrypted_videos.digest_file',side_effect=AssertionError('Unchanged files use cached hashes')):
                self.run_upload()
        self.assertEqual(len([data for data in remote.values() if data.startswith(MAGIC)]),1)

    def test_identical_copies_share_blob_and_keep_both_locations(self):
        self.video('A/a.mp4',b'same');self.video('B/b.mp4',b'same')
        api,remote,download=self.memory_hub()
        with patch('huggingface_hub.HfApi',return_value=api),patch('huggingface_hub.hf_hub_download',side_effect=download):
            result,_=self.run_upload()
        self.assertEqual((result['uploaded'],result['unchanged']),(1,1))
        path=self.root/'index';path.write_bytes(remote[result['video_index']]);rows=read_index(path,KEY)['files']
        self.assertEqual(len(rows),2);self.assertEqual(len({row['bundle'] for row in rows}),1)
        self.assertEqual({row['metadata']['source_name'] for row in rows},{'A/a.mp4','B/b.mp4'})

    def test_changed_bytes_with_same_size_and_mtime_upload_new_content(self):
        source=self.video(content=b'old');api,remote,download=self.memory_hub()
        with patch('huggingface_hub.HfApi',return_value=api),patch('huggingface_hub.hf_hub_download',side_effect=download):
            self.run_upload();before=source.stat();source.write_bytes(b'new');os.utime(source,ns=(before.st_atime_ns,before.st_mtime_ns))
            result,_=self.run_upload()
        self.assertEqual(result['uploaded'],1)
        self.assertEqual(len([data for data in remote.values() if data.startswith(MAGIC)]),2)

    def test_publisher_never_reads_whole_video_bundle_into_memory(self):
        self.video(content=b'x'*(CHUNK*2))
        api, remote, download=self.memory_hub();read_bytes=Path.read_bytes
        def bounded(path):
            if str(path).endswith('.s3fenc') and 's3f-encrypted-upload-' not in str(path):
                raise AssertionError('Whole encrypted video read into memory')
            return read_bytes(path)
        with patch('huggingface_hub.HfApi',return_value=api),patch('huggingface_hub.hf_hub_download',side_effect=download),patch.object(Path,'read_bytes',bounded):
            result,_=self.run_upload()
        self.assertEqual(result['uploaded'],1)

    def test_public_and_encrypted_scripts_preserve_video_bundles_and_index(self):
        from sam3d_funscript.public_dataset import build_dataset, publish_dataset
        from sam3d_funscript.encrypted_dataset import encrypt_snapshot, publish_encrypted_dataset
        self.clip(folder='Category')
        api, remote, download=self.memory_hub()
        with patch('huggingface_hub.HfApi',return_value=api),patch('huggingface_hub.hf_hub_download',side_effect=download):
            self.run_upload();before=dict(remote);indexes=json.loads(remote[MANIFEST])['video_indexes']
            build_dataset(self.store.root,self.destination,folders=[self.folder])
            publish_dataset(self.destination,'tester/mixed')
            self.assertEqual({k:remote[k] for k in before},before)
            encrypted=self.root/'encrypted-scripts';encrypt_snapshot(self.destination,encrypted,KEY)
            publish_encrypted_dataset(encrypted,'tester/mixed')
            self.assertEqual(json.loads(remote[MANIFEST])['video_indexes'],indexes)
            for name,value in before.items():
                if name!=MANIFEST:self.assertEqual(remote[name],value)


if __name__ == '__main__': unittest.main()
