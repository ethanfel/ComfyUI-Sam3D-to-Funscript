import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np

from motion_app.server import create_app
from motion_app.plugin import module


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        videos = self.root/'videos'; videos.mkdir()
        for name in ('one', 'two'):
            with av.open(str(videos/(name+'.mp4')), 'w') as out:
                stream = out.add_stream('libx264', rate=10)
                stream.width=64; stream.height=64; stream.pix_fmt='yuv420p'
                for i in range(10):
                    for packet in stream.encode(av.VideoFrame.from_ndarray(np.full((64,64,3), i*20, dtype=np.uint8), format='rgb24')):
                        out.mux(packet)
                for packet in stream.encode(): out.mux(packet)
        self.host=create_app({'output':str(self.root/'output'), 'data':str(self.root/'data'), 'workers':[]})['host']
        self.store=self.host.folders
        listing=self.store.prepare(str(videos)); self.folder=listing['folder']; self.entries=listing['entries']
        for entry in self.entries:
            self.store.open(self.folder,entry['id'])
            state=self.store.editors.read(entry['editor_session'])
            state['project']['scripts']['L0']['actions']=[{'at':0,'pos':10},{'at':900,'pos':90}]
            self.store.editors.save(entry['editor_session'],state['project'],state['revision'])

    def tearDown(self):
        self.temp.cleanup()

    def test_prepare_does_not_claim_review_and_fast_open_reuses_valid_snapshot(self):
        clip=self.entries[1]['id']; client='a'*32
        result=self.host.review.open(self.folder,clip,client,prefetch=True)
        leases=module('sam3d_funscript.folder_store').REVIEW_LEASES
        self.assertNotIn((self.folder,client),leases)
        self.assertIn('foley',result['review_bundle'])
        with patch.object(self.store,'open',side_effect=AssertionError('Unnecessary preparation')):
            opened=self.host.review.open(self.folder,clip,client)
        self.assertEqual(opened['snapshot_tags'],result['snapshot_tags'])
        self.assertEqual(leases[(self.folder,client)][0],clip)

    def test_changed_editor_and_review_settings_are_not_served_stale(self):
        entry=self.entries[1]
        before=self.host.review.open(self.folder,entry['id'],prefetch=True)
        state=self.store.editors.read(entry['editor_session'])
        state['project']['scripts']['L0']['actions'][0]['pos']=42
        self.store.editors.save(entry['editor_session'],state['project'],state['revision'])
        self.store.review(self.folder,entry['id'],5,'new note',compact=True)
        after=self.host.review.open(self.folder,entry['id'])
        self.assertNotEqual(before['snapshot_tags']['motion'],after['snapshot_tags']['motion'])
        self.assertEqual(after['quality'],5)
        self.assertEqual(after['note'],'new note')

    def test_queue_blocks_speculative_preparation(self):
        entry=self.entries[1]
        self.host.timeline_job({'folder':self.folder,'clip':entry['id']})
        with self.assertRaisesRegex(ValueError,'queued or processing'):
            self.host.review.open(self.folder,entry['id'],prefetch=True)

    def test_approval_conflict_never_advances_and_success_returns_prepared_next(self):
        first,second=self.entries
        revision=self.store.editors.read(first['editor_session'])['revision']
        body={'clip':first['id'],'revision':revision-1,'expected':{},'advance_to':second['id']}
        with patch.object(self.host.review,'open',side_effect=AssertionError('Must not advance')):
            with self.assertRaisesRegex(ValueError,'changed'):
                self.host.review.approve(self.folder,body)
        self.assertFalse((self.root/'videos/one.funscript').exists())
        self.host.review.open(self.folder,second['id'],prefetch=True)
        body['revision']=revision
        result=self.host.review.approve(self.folder,body)
        self.assertEqual(result['opened']['id'],second['id'])
        self.assertTrue((self.root/'videos/one.funscript').exists())
        self.assertIn('save_ms',result['timings'])

    def test_missing_next_clip_does_not_turn_successful_approval_into_failure(self):
        entry=self.entries[0]
        result=self.host.review.approve(self.folder,{'clip':entry['id'],
            'revision':self.store.editors.read(entry['editor_session'])['revision'],
            'expected':{},'advance_to':'0'*32})
        self.assertIn('advance_error',result)
        self.assertTrue((self.root/'videos/one.funscript').exists())
        self.assertEqual(result['listing']['entries'][0]['status'],'approved')


if __name__=='__main__': unittest.main()
