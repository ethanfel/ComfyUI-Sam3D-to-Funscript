"""Bounded fallback, retained alternatives, cache reuse and selection protection."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

from sam3d_funscript.automatic_fallback import image_candidate_review
from sam3d_funscript.processing_timeline import normalize_plan,run_timeline,assemble_projects
from sam3d_funscript.sam3d_recovery import recover
from test_motion_review import fixture
from test_processing_timeline import fake_extract


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.info,_,self.image,_=fixture()
        self.plan=normalize_plan({'tracking':[dict(id='shot',name='Shot',start_ms=0,end_ms=8000,
            automatic=dict(version=1,method='cotracker',suggest=True,people=[],review=[]))]},self.info)
        self.image['metadata']['processing_region']=deepcopy(self.plan['tracking'][0])
        self.image['metadata']['automatic_candidate']=image_candidate_review(self.image)
        self.image['metadata']['motion_validation']=dict(status='review',sync='misaligned',reason='Wrong timing.')
        prepared=deepcopy(self.plan);r=prepared['tracking'][0]
        r['automatic'].update(method='sam3d',people=[dict(coverage=1.)]);r['additional_anchors']=['mouth','chest']
        self.patches=[patch('sam3d_funscript.sam3d_recovery.prepare_automatic',return_value=(prepared,{})),
            patch('sam3d_funscript.processing_timeline._model_identity',return_value='model'),
            patch('sam3d_funscript.processing_timeline.extract_video',side_effect=fake_extract)]
        self.prepare,self.model,self.extract=[p.start() for p in self.patches]
        self.addCleanup(lambda:[p.stop() for p in reversed(self.patches)])
        self.run_pose=Mock(side_effect=lambda plan,root:run_timeline(self.info,plan,root,'model'))

    def run_recovery(self,operation='all'):
        projects=[deepcopy(self.image)];report=dict(regions=[dict(id='shot',state='complete')])
        recover(self.info,self.plan,self.root,projects,report,'model',operation,True,self.run_pose,lambda *a,**k:None,None)
        return projects,report

    def test_one_pose_pass_keeps_all_anchors_and_original_then_uses_cache(self):
        original=deepcopy(self.image)
        projects,report=self.run_recovery()
        self.assertEqual(len(projects),4);self.run_pose.assert_called_once();self.extract.assert_called_once()
        self.assertEqual(projects[0]['scripts'],original['scripts'])
        self.assertEqual({p['config']['target_anchor'] for p in projects},{'image_motion','pelvis','mouth','chest'})
        self.assertEqual(report['regions'][0]['sam3d_recovery']['candidates'],3)
        self.assertTrue(all(p['metadata']['motion_validation']['status']=='review' for p in projects))
        combined=assemble_projects(projects,self.plan,self.info)
        self.assertEqual(len(combined['timeline']['sources']),4)
        again,_=self.run_recovery();self.run_pose.assert_called_once();self.assertEqual(len(again),4)

    def test_successful_cotracker_does_not_start_sam3d(self):
        self.image['metadata']['motion_validation'].update(status='kept',sync='aligned')
        self.run_recovery();self.run_pose.assert_not_called();self.prepare.assert_not_called()

    def test_failed_cotracker_without_any_curve_can_still_run_pose_recovery(self):
        projects=[];report=dict(regions=[dict(id='shot',state='error',vision_fallback=dict(status='error',reason='Invalid tracking point'))])
        recover(self.info,self.plan,self.root,projects,report,'model','all',True,self.run_pose,lambda *a,**k:None,None)
        self.run_pose.assert_called_once();self.assertEqual(len(projects),3)
        self.assertTrue(all(p['metadata'].get('method_recovery') for p in projects))

    def test_locks_manual_choices_and_partial_ranges_do_not_start_fallback(self):
        for protection in ('locked','suggest','partial','preference'):
            before=deepcopy(self.plan)
            if protection=='locked':self.plan['tracking'][0]['locked']=True
            elif protection=='suggest':self.plan['tracking'][0]['automatic']['suggest']=False
            elif protection=='preference':self.plan['tracking'][0]['automatic']['preferred_anchor']='pelvis'
            else:self.plan['selection']=[0,3000]
            self.run_recovery('selected' if protection=='partial' else 'all')
            self.plan=before
        self.run_pose.assert_not_called()

    def test_pose_failure_preserves_cotracker_and_is_not_retried_forever(self):
        self.run_pose.side_effect=ValueError('No reliable body')
        projects,report=self.run_recovery()
        self.assertEqual(projects[0]['scripts'],self.image['scripts'])
        self.assertIn('No reliable body',report['regions'][0]['sam3d_recovery']['reason'])
        self.run_recovery();self.run_pose.assert_called_once()

    def test_existing_sam_candidates_are_compared_without_repeating_inference(self):
        projects,report=self.run_recovery();self.run_pose.reset_mock();self.prepare.reset_mock()
        recover(self.info,self.plan,self.root,projects,report,'model','all',True,self.run_pose,lambda *a,**k:None,None)
        self.run_pose.assert_not_called();self.assertEqual(len(projects),4)

    def test_legacy_sam_scores_are_recomputed_from_saved_tracking(self):
        projects,report=self.run_recovery();self.run_pose.reset_mock();self.extract.reset_mock()
        scripts=[deepcopy(p['scripts']) for p in projects]
        expected=[deepcopy(p['metadata']['automatic_candidate']) for p in projects[1:]]
        legacy_fields={'score','review','inside_fraction','person','anchor','suggested'}
        for pose in projects[1:]:
            pose['metadata']['automatic_candidate']={k:v for k,v in pose['metadata']['automatic_candidate'].items() if k in legacy_fields}
        for path in (self.root/'sam3d-recovery').glob('*.project.json'):
            pose=json.loads(path.read_text())
            pose['metadata']['automatic_candidate']={k:v for k,v in pose['metadata']['automatic_candidate'].items() if k in legacy_fields}
            path.write_text(json.dumps(pose))
        for label,inputs in [('existing',projects),('cached',[deepcopy(self.image)])]:
            with self.subTest(label=label):
                recover(self.info,self.plan,self.root,inputs,report,'model','all',True,self.run_pose,lambda *a,**k:None,None)
                self.assertEqual([p['scripts'] for p in inputs],scripts)
                json.dumps(inputs)
                for pose,score in zip(inputs[1:],expected):
                    actual=pose['metadata']['automatic_candidate']
                    for field in ('score','score_version','jump_fraction','curve_features','inside_fraction','eligible'):
                        self.assertEqual(actual[field],score[field])
        self.run_pose.assert_not_called();self.extract.assert_not_called()

    def test_legacy_score_does_not_assume_missing_jump_evidence_is_clean(self):
        projects,report=self.run_recovery();self.run_pose.reset_mock()
        pose=projects[1];original=deepcopy(pose['scripts'])
        pose['metadata']['automatic_candidate']=dict(score=1.,inside_fraction=1.,review=[])
        for i in range(0,len(pose['processed']),10):pose['processed'][i][0]+=10
        recover(self.info,self.plan,self.root,projects,report,'model','all',True,self.run_pose,lambda *a,**k:None,None)
        score=pose['metadata']['automatic_candidate']
        self.assertGreater(score['jump_fraction'],.03)
        self.assertFalse(score['eligible']);self.assertEqual(pose['scripts'],original)
        self.run_pose.assert_not_called()

    def test_cancellation_is_not_swallowed(self):
        def cancelled():raise InterruptedError('Stop')
        with self.assertRaises(InterruptedError):
            recover(self.info,self.plan,self.root,[self.image],{'regions':[]},'model','all',True,self.run_pose,lambda *a,**k:None,cancelled)
        self.run_pose.assert_not_called()


if __name__=='__main__':unittest.main()
