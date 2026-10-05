"""Recover queue order and review metadata without inventing an empty library."""
import copy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from sam3d_funscript.folder_recovery import RECOVERY_ROOTS, configure_recovery, recovery_directory, saved
from sam3d_funscript.folder_store import FolderStore, identity


class FolderRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name); self.output = self.base/'network-output'; self.videos = self.base/'videos'; self.videos.mkdir()
        self.folder = identity(str(self.videos))
        configure_recovery(self.output, self.base/'local-recovery')
        self.addCleanup(RECOVERY_ROOTS.pop, str(self.output.absolute()))
        self.recovery = recovery_directory(self.output)
        self.store = FolderStore(self.output); self.path = self.store.path(self.folder)
        self.state = {'folder':self.folder,'root':str(self.videos),'recursive':True,
            'decisions':{'clip':{'quality':4,'audio_sync':True,'tags':['test'],'note':'Keep my note'}},
            'civitai':{'clip':{'name':'staged.mp4','id':'17','category':'Dance','source':{}}},
            'civitai_set_aside':{'18':{'category':'Later'}},'presets':{'Dance':{'smoothing_ms':30}},
            'processing_queue':{'stage':'idle','items':[
                {'key':'b','id':'29','state':'waiting','category':'Category two','clip':None,'name':'Second choice'},
                {'key':'a','id':'17','state':'ready','category':'Dance','clip':'clip','name':'staged.mp4'}]}}
        self.store.write(self.state)

    def test_missing_record_recovers_exact_order_categories_reviews_and_set_aside_after_reopen(self):
        self.path.unlink()
        self.assertEqual(FolderStore(self.output).read(self.folder),self.state)
        self.assertEqual(json.loads(self.path.read_text()),self.state)

    def test_prepare_restores_record_instead_of_resetting_the_queue(self):
        self.path.unlink()
        with patch.object(self.store,'scan',return_value={'ok':True}):
            self.assertEqual(self.store.prepare(str(self.videos)),{'ok':True})
        self.assertEqual(self.store.read(self.folder),self.state)

    def test_corrupt_and_wrong_library_records_are_preserved_then_recovered(self):
        for damaged in (b'{"processing_queue":', b'\xff\xfe', b'{}', json.dumps({**self.state,'root':'/wrong'}).encode()):
            self.path.write_bytes(damaged)
            self.assertEqual(self.store.read(self.folder),self.state)
            self.assertIn(damaged,[p.read_bytes() for p in self.recovery.glob('*.damaged-*.json')])

    def test_confirmed_queue_edit_and_previous_snapshot_survive_reopen(self):
        changed=copy.deepcopy(self.state);changed['processing_queue']['items'].reverse()
        changed['processing_queue']['items'][0]['category']='Updated'
        self.store.write(changed)
        with closing(sqlite3.connect(self.recovery/'folders.sqlite3')) as db:
            previous=db.execute('SELECT previous FROM snapshots WHERE folder=?',(self.folder,)).fetchone()[0]
        self.assertEqual(json.loads(previous),self.state)
        self.path.unlink();self.assertEqual(FolderStore(self.output).read(self.folder),changed)

    def test_interrupted_replace_retains_previous_record_and_recovery(self):
        before=self.path.read_bytes();backup=saved(self.recovery,self.folder)
        changed=copy.deepcopy(self.state);changed['processing_queue']['items'].clear()
        with patch('sam3d_funscript.folder_recovery.os.replace',side_effect=OSError('Simulated failed rename')):
            with self.assertRaisesRegex(OSError,'failed rename'):self.store.write(changed)
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(saved(self.recovery,self.folder),backup)
        self.assertEqual(list(self.path.parent.glob('*.tmp')),[])

    def test_backup_failure_is_not_reported_as_a_successful_save(self):
        changed=copy.deepcopy(self.state);changed['processing_queue']['items'].clear()
        with patch('sam3d_funscript.folder_recovery.sqlite3.connect',side_effect=sqlite3.OperationalError('disk full')):
            with self.assertRaisesRegex(OSError,'recovery copy'):self.store.write(changed)
        # The primary committed first; the next healthy read protects it too.
        self.assertEqual(self.store.read(self.folder),changed)
        self.path.unlink();self.assertEqual(self.store.read(self.folder),changed)

    def test_normal_reads_do_not_rewrite_the_database_or_rotate_previous(self):
        database=self.recovery/'folders.sqlite3';before=database.read_bytes();mtime=database.stat().st_mtime_ns
        for _ in range(5):self.assertEqual(self.store.read(self.folder),self.state)
        self.assertEqual(database.read_bytes(),before);self.assertEqual(database.stat().st_mtime_ns,mtime)

    def test_legacy_read_seeds_recovery_without_resetting_any_fields(self):
        (self.recovery/'folders.sqlite3').unlink()
        self.assertEqual(self.store.read(self.folder),self.state)
        self.path.unlink();self.assertEqual(self.store.read(self.folder),self.state)

    def test_unknown_missing_record_cannot_reset_a_library_with_saved_versions(self):
        self.path.unlink();(self.recovery/'folders.sqlite3').unlink()
        (self.output/'folder_versions'/self.folder).mkdir(parents=True)
        with self.assertRaisesRegex(ValueError,'Prepare cannot reset'):self.store.prepare(str(self.videos))
        self.assertFalse(self.path.exists())

    def test_missing_output_drive_keeps_the_local_copy_and_blocks_empty_recreation(self):
        self.path.unlink();self.path.parent.rmdir();self.output.rmdir()
        with self.assertRaisesRegex(OSError,'output drive is unavailable'):self.store.read(self.folder)
        self.assertFalse(self.output.exists());self.assertEqual(json.loads(saved(self.recovery,self.folder)),self.state)

    def test_bad_backup_checksum_never_silently_empties_the_queue(self):
        self.path.unlink()
        with closing(sqlite3.connect(self.recovery/'folders.sqlite3')) as db, db:
            db.execute('UPDATE snapshots SET payload=? WHERE folder=?',(b'{}',self.folder))
        with self.assertRaisesRegex(ValueError,'integrity check'):self.store.read(self.folder)
        self.assertFalse(self.path.exists())

    def test_two_outputs_with_the_same_video_folder_have_separate_recovery_copies(self):
        other=self.base/'other-output';configure_recovery(other,self.base/'local-recovery')
        self.addCleanup(RECOVERY_ROOTS.pop,str(other.absolute()))
        changed=copy.deepcopy(self.state);changed['processing_queue']['items'].clear()
        other_store=FolderStore(other);other_store.write(changed)
        self.path.unlink();other_store.path(self.folder).unlink()
        self.assertEqual(self.store.read(self.folder),self.state)
        self.assertEqual(other_store.read(self.folder),changed)


if __name__=='__main__':unittest.main()
