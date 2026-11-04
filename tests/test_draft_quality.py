"""Draft suggestions use saved evidence, never inference or the human rating."""
from copy import deepcopy
from types import SimpleNamespace
import unittest

import numpy as np

from sam3d_funscript.automatic import candidate_review
from sam3d_funscript.draft_quality import VERSION, suggest_quality, review_pool, reselect_main
from sam3d_funscript.core import SCHEMA, default_config
from sam3d_funscript.processing_timeline import _assembled_actions


def automatic_draft():
    times=np.arange(0,12000,40.)
    pixels=np.full((len(times),1,72,2),100.)
    valid=np.ones(len(times),bool);segments=np.zeros(len(times),int)
    region=dict(id='scene1',name='Scene 1',start_ms=0,end_ms=12000,automatic={'review':[],'people':[{'coverage':1}]},rois=[[0,0,1,1]])
    meta=dict(image_size=[240,320],processing_region=region,processing_anchor={'primary':True},processing_coverage=[[0,12000]])
    processed=np.zeros((len(times),6));processed[:,0]=.1*np.sin(times/1000*2*np.pi)
    config={**default_config(),'max_gap_ms':250,'target_person':0,'target_anchor':'pelvis','enabled_axes':['L0']}
    data=dict(metadata=meta,config=config,valid=valid.tolist(),processed=processed.tolist(),
        scripts={'L0':{'actions':[{'at':float(t),'pos':float(p)} for t,p in zip(times,50+40*np.sin(times/1000*2*np.pi))]}},metrics={'L0':{'clipped_fraction':0}})
    seq=SimpleNamespace(times_ms=times,pixels=pixels,valid=valid[:,None],segments=segments,metadata=meta)
    meta['automatic_candidate']=candidate_review(seq,region,0,'pelvis',data)
    script={**data['scripts']['L0'],'actions':_assembled_actions([(0,12000,data)],'L0',12000,200,'hold')}
    return dict(schema=SCHEMA,times_ms=times.tolist(),config=deepcopy(config),metadata={'duration_ms':12000,'source':{'path':'neutral.mp4'},'processing_timeline':{'plan':{'join_ms':200,'gap_policy':'hold'}}},scripts={'L0':script},timeline=dict(version=1,tracks=[],main={'L0':dict(source='new',processing_generated=True,regions=[dict(start=0,end=12000,source='new',axis='L0',settings=deepcopy(config['axis_settings']['L0']))])},latest={'region:one':'new'},sources=[dict(id='new',geometry='g',data=data)],
        geometries={'g':dict(times_ms=times.tolist(),pixels=pixels.tolist(),segments=segments.tolist())}))


def add_alternative(project, anchor='right_hand', score=.78):
    source=deepcopy(project['timeline']['sources'][0]);source['id']='alternative'
    source['data']['config']['target_anchor']=anchor
    meta=source['data']['metadata'];meta['processing_anchor']['primary']=False
    meta['automatic_candidate']['score']=score
    project['timeline']['sources'].append(source)
    project['timeline']['latest']['region:alternative']='alternative'
    return source


class DraftQualityTests(unittest.TestCase):
    def test_unconfirmed_visual_timing_cannot_be_a_high_star_draft(self):
        project=automatic_draft()
        project['timeline']['sources'][0]['data']['metadata']['motion_validation']=dict(status='review',reason='Movement is unclear.')
        result=suggest_quality(project)
        self.assertLessEqual(result['level'],2)
        self.assertTrue(any('Visual timing unconfirmed' in r for r in result['reasons']))
        self.assertEqual(review_pool({'auto_quality':result},'pending'),'manual')

    def test_accepted_visual_correction_supersedes_its_original_curve(self):
        project=automatic_draft();original=project['timeline']['sources'][0]
        revised=add_alternative(project,'pelvis',original['data']['metadata']['automatic_candidate']['score']-.01)
        original['data']['metadata']['motion_review']={'superseded_by':'verified'}
        revised['data']['metadata']['motion_review']={'key':'verified','accepted':True}
        result=reselect_main(project)
        self.assertEqual(result['timeline']['main']['L0']['regions'][0]['source'],'alternative')
        revised['data']['metadata']['motion_review']['accepted']=False
        self.assertIsNone(reselect_main(project),'An unaccepted proposal cannot displace the better original')

    def test_cotracker_generation_mode_allows_stronger_sam_candidate_to_win(self):
        project=automatic_draft();source=project['timeline']['sources'][0]['data']
        source['metadata']['processing_region']['automatic']['method']='cotracker'
        source['metadata']['vision_fallback']={'version':1}
        source['config']['target_anchor']='image_motion'
        source['metadata']['automatic_candidate']['score']=.6
        alternative=add_alternative(project,'pelvis',.9)
        alternative['data']['metadata'].pop('vision_fallback')
        revised=reselect_main(project)
        self.assertIsNotNone(revised)
        self.assertEqual(revised['timeline']['main']['L0']['regions'][0]['source'],'alternative')
        for protection in ('edited','locked'):
            project['timeline']['main']['L0'][protection]=True
            self.assertIsNone(reselect_main(project))
            project['timeline']['main']['L0'].pop(protection)

    def test_shortlist_requires_strong_main_ready_draft_and_finished_tags(self):
        decision={'auto_quality':{'version':VERSION,'selection_best':True,'selection_clear':True,'level':4,'main_ready':True,'scenes':1},'auto_tags':'complete'}
        self.assertEqual(review_pool(decision,'pending'),'candidate')
        for value in ('pending','error'):
            self.assertEqual(review_pool({**decision,'auto_tags':value},'pending'),'manual')
        for status in ('approved','existing','ignored'):
            self.assertIsNone(review_pool(decision,status))
        self.assertIsNone(review_pool(decision,'pending',processing=True))
        self.assertIsNone(review_pool(decision,'pending',set_aside=True))
        self.assertEqual(review_pool({**decision,'audio_sync':True},'pending'),'manual')
        decision['auto_quality']['main_ready']=False
        self.assertEqual(review_pool(decision,'pending'),'manual')

    def test_old_or_inferior_selections_need_source_review(self):
        for suggestion in ({'version':4,'selection_clear':True,'selection_best':True}, {'version':VERSION,'selection_clear':False,'selection_best':False}):
            decision={'auto_quality':dict(level=5,main_ready=True,scenes=1,**suggestion),'auto_tags':'complete'}
            self.assertEqual(review_pool(decision,'pending'),'manual')

    def test_strong_winner_with_near_tie_enters_shortlist_with_preview_warning(self):
        project=automatic_draft();chosen=project['timeline']['sources'][0]['data']
        chosen['config']['target_anchor']='right_hand'
        chosen['metadata']['automatic_candidate']['score']=.8158
        rival=add_alternative(project,'pelvis',.7841)
        for a in rival['data']['scripts']['L0']['actions']:a['pos']=100-a['pos']
        before=deepcopy(project);suggestion=suggest_quality(project)
        self.assertEqual(suggestion['level'],4,'Stars still describe curve quality')
        self.assertTrue(suggestion['main_ready'])
        self.assertFalse(suggestion['selection_clear'])
        self.assertTrue(suggestion['selection_best'])
        self.assertFalse(suggestion['clean'])
        self.assertIn('Right hand and pelvis score similarly.',suggestion['reasons'][0])
        self.assertIn('Confirm the selected subject and timing in preview.',suggestion['reasons'][0])
        self.assertEqual(review_pool({'auto_quality':suggestion},'pending'),'candidate')
        self.assertEqual(project,before,'Comparing alternatives must not reselect or edit Main')

    def test_better_alternative_is_reported_for_an_old_primary(self):
        project=automatic_draft()
        project['timeline']['sources'][0]['data']['metadata']['automatic_candidate']['score']=.7
        add_alternative(project,score=.9)
        suggestion=suggest_quality(project)
        self.assertFalse(suggestion['selection_clear'])
        self.assertFalse(suggestion['selection_best'])
        self.assertEqual(review_pool({'auto_quality':suggestion},'pending'),'manual')
        self.assertIn('Right hand scores higher than the saved pelvis choice.',suggestion['reasons'][0])

    def test_reported_two_person_pelvis_tie_is_a_preview_candidate(self):
        project=automatic_draft();chosen=project['timeline']['sources'][0]['data']
        chosen['metadata']['automatic_candidate']['score']=.9221
        chosen['metadata']['automatic_candidate']['review']=['Person crops overlap; inspect subject assignment']
        rival=add_alternative(project,'pelvis',.9095);rival['data']['config']['target_person']=1
        for action in rival['data']['scripts']['L0']['actions']:action['pos']=100-action['pos']
        before=deepcopy(project);result=suggest_quality(project)
        self.assertEqual(result['level'],4)
        self.assertTrue(result['selection_best']);self.assertFalse(result['selection_clear'])
        self.assertFalse(result['clean'],'A preview candidate is not a certified clean draft')
        self.assertEqual(review_pool({'auto_quality':result,'auto_tags':'complete'},'pending'),'candidate')
        self.assertTrue(any('person 2' in note for note in result['review_notes']))
        self.assertEqual(project,before,'Eligibility must never edit the curve')
        project['timeline']['main']['L0']['edited']=True
        self.assertEqual(review_pool({'auto_quality':suggest_quality(project)},'pending'),'manual')

    def test_clear_winner_or_ineligible_alternative_does_not_block_shortlist(self):
        for kind in ('weak','stale','different_span','warning','preferred_anchor','manual_anchor'):
            project=automatic_draft();source=project['timeline']['sources'][0]
            rival=add_alternative(project,score=source['data']['metadata']['automatic_candidate']['score']-.01)
            meta=rival['data']['metadata']
            if kind=='weak':meta['automatic_candidate']['score']=.6
            if kind=='stale':del project['timeline']['latest']['region:alternative']
            if kind=='different_span':meta['processing_coverage']=[[0,6000]]
            if kind=='warning':meta['automatic_candidate']['review']=['Unreliable crop']
            if kind=='preferred_anchor':source['data']['metadata']['processing_region']['automatic']['preferred_anchor']='pelvis'
            if kind=='manual_anchor':source['data']['metadata']['processing_region']['automatic']['suggest']=False
            with self.subTest(kind=kind):
                suggestion=suggest_quality(project)
                self.assertTrue(suggestion['selection_clear'])
                self.assertTrue(suggestion['clean'])
                self.assertEqual(review_pool({'auto_quality':suggestion},'pending'),'candidate')

    def test_old_alternatives_are_rescored_without_changing_saved_metadata(self):
        project=automatic_draft();rival=add_alternative(project)
        # Inverted motion has the same shape score, but is a different choice.
        for a in rival['data']['scripts']['L0']['actions']:a['pos']=100-a['pos']
        rival['data']['metadata']['automatic_candidate']={'score':.1}
        before=deepcopy(project);suggestion=suggest_quality(project)
        self.assertFalse(suggestion['selection_clear'])
        self.assertFalse(suggestion['clean'])
        self.assertEqual(project,before)

    def test_equivalent_motion_does_not_exclude_a_strong_draft(self):
        project=automatic_draft();rival=add_alternative(project)
        rival['data']['metadata']['automatic_candidate']['score']=project['timeline']['sources'][0]['data']['metadata']['automatic_candidate']['score']-.01
        result=suggest_quality(project)
        self.assertTrue(result['selection_clear'])
        self.assertEqual(review_pool({'auto_quality':result},'pending'),'candidate')

    def test_overlap_note_allows_preview_candidate_but_not_clean_tag(self):
        project=automatic_draft();meta=project['timeline']['sources'][0]['data']['metadata']
        meta['automatic_candidate']['review']=['Overlapping people may switch identity']
        result=suggest_quality(project)
        self.assertEqual(result['level'],4)
        self.assertFalse(result['clean'])
        self.assertEqual(result['review_notes'],meta['automatic_candidate']['review'])
        self.assertEqual(review_pool({'auto_quality':result},'pending'),'candidate')
        meta['automatic_candidate']['jump_fraction']=.06
        self.assertEqual(review_pool({'auto_quality':suggest_quality(project)},'pending'),'manual')

    def test_reselects_best_retained_source_and_rebuilds_main_idempotently(self):
        project=automatic_draft();old=project['timeline']['sources'][0]
        old['data']['metadata']['automatic_candidate']['score']=.7
        rival=add_alternative(project,score=.9)
        for a in rival['data']['scripts']['L0']['actions']:a['pos']=100-a['pos']
        before=deepcopy(project);new=reselect_main(project)
        self.assertIsNotNone(new)
        self.assertEqual(new['timeline']['main']['L0']['regions'][0]['source'],'alternative')
        self.assertEqual(new['scripts']['L0']['actions'],_assembled_actions([(0,12000,rival['data'])],'L0',12000,200,'hold'))
        self.assertNotEqual(new['scripts'],project['scripts'])
        self.assertTrue(new['timeline']['sources'][1]['data']['metadata']['processing_anchor']['primary'])
        self.assertFalse(new['timeline']['sources'][0]['data']['metadata']['processing_anchor']['primary'])
        self.assertEqual(project,before)
        self.assertEqual(suggest_quality(new)['anchors'],['right hand'])
        self.assertTrue(suggest_quality(new)['main_ready'])
        self.assertIsNone(reselect_main(new),'Repeated checks cannot create new revisions')

    def test_reselection_preserves_manual_edits_locks_preferences_and_old_main(self):
        for kind in ('edited','locked','old_main','settings','actions','region_lock','track_lock','preferred','manual_region'):
            project=automatic_draft();data=project['timeline']['sources'][0]['data'];meta=data['metadata']
            meta['automatic_candidate']['score']=.7;add_alternative(project,score=.95)
            lane=project['timeline']['main']['L0']
            if kind in ('edited','locked'):lane[kind]=True
            if kind=='old_main':lane['regions'][0]['source']='old'
            if kind=='settings':lane['regions'][0]['settings']['center']=42
            if kind=='actions':project['scripts']['L0']['actions'][0]['pos']=42
            if kind=='region_lock':meta['processing_region']['locked']=True
            if kind=='track_lock':project['timeline']['tracks']=[{'source':'alternative','locked':True}]
            if kind=='preferred':meta['processing_region']['automatic']['preferred_anchor']='pelvis'
            if kind=='manual_region':meta['processing_region']['automatic']['suggest']=False
            before=deepcopy(project)
            with self.subTest(kind=kind):
                self.assertIsNone(reselect_main(project))
                self.assertEqual(project,before)

    def test_reselection_keeps_scene_coverage_gaps_joins_and_output_axes(self):
        project=automatic_draft();tl=project['timeline'];first=tl['sources'][0]
        first['data']['metadata']['processing_coverage']=[[0,5000]]
        first['data']['metadata']['automatic_candidate']['score']=.7
        rival=add_alternative(project,score=.95)
        for a in rival['data']['scripts']['L0']['actions']:a['pos']=100-a['pos']
        second=deepcopy(first);second['id']='second'
        second['data']['metadata']['processing_region']['id']='scene2'
        second['data']['metadata']['processing_coverage']=[[6000,12000]]
        tl['sources'].append(second);tl['latest']['region:two']='second'
        for source in tl['sources']:
            source['data']['scripts']['L1']=deepcopy(source['data']['scripts']['L0'])
        old_parts=[(0,5000,first['data']),(6000,12000,second['data'])]
        tl['main']['L0']['regions'][0]['end']=5000
        region=deepcopy(tl['main']['L0']['regions'][0]);region.update(start=6000,end=12000,source='second')
        tl['main']['L0']['regions'].append(region)
        tl['main']['L1']=deepcopy(tl['main']['L0'])
        for region in tl['main']['L1']['regions']:
            region['axis']='L1';region['settings']=deepcopy(first['data']['config']['axis_settings']['L1'])
        for axis in ('L0','L1'):
            project['scripts'][axis]={'actions':_assembled_actions(old_parts,axis,12000,200,'hold')}
        new=reselect_main(project)
        self.assertEqual(set(new['scripts']),{'L0','L1'})
        for axis in new['scripts']:
            self.assertEqual(new['scripts'][axis]['actions'],_assembled_actions([(0,5000,rival['data']),(6000,12000,second['data'])],axis,12000,200,'hold'))
            self.assertEqual([(r['start'],r['end']) for r in new['timeline']['main'][axis]['regions']],[(0,5000),(6000,12000)])
        self.assertEqual(suggest_quality(new)['level'],2,'Reselection cannot hide an unprocessed gap')
        second['data']['metadata']['processing_region']['locked']=True
        self.assertIsNone(reselect_main(project),'Blending cannot change the edge of a locked scene')

    def test_clean_automatic_draft_and_old_cached_draft_get_same_suggestion(self):
        project=automatic_draft();before=deepcopy(project)
        result=suggest_quality(project)
        self.assertEqual((result['level'],result['clean'],result['scenes']),(5,True,1))
        self.assertTrue(result['main_ready'])
        self.assertEqual(project,before)
        candidate=project['timeline']['sources'][0]['data']['metadata']['automatic_candidate']
        candidate.pop('curve_features');candidate.pop('score_version')
        before=deepcopy(project)
        self.assertEqual(suggest_quality(project),result)
        self.assertEqual(project,before,'Assessing old data must not rewrite sources or Main')

    def test_weak_scene_and_unprocessed_portion_cannot_be_hidden(self):
        project=automatic_draft();source=project['timeline']['sources'][0]
        source['data']['metadata']['processing_coverage']=[[0,5000],[6000,12000]]
        self.assertEqual(suggest_quality(project)['level'],2)
        source['data']['metadata']['processing_coverage']=[[0,6000]]
        bad=deepcopy(source);bad['id']='bad';bad['data']['metadata']['processing_coverage']=[[6000,12000]]
        bad['data']['metadata']['automatic_candidate']['inside_fraction']=.3
        project['timeline']['sources'].append(bad);project['timeline']['latest']['region:two']='bad'
        self.assertEqual(suggest_quality(project)['level'],1)

    def test_stale_sources_and_authored_main_do_not_change_first_draft_assessment(self):
        project=automatic_draft();old=deepcopy(project['timeline']['sources'][0]);old['id']='old'
        old['data']['metadata']['automatic_candidate']['jump_fraction']=.9
        project['timeline']['sources'].insert(0,old)
        project['scripts']={'L0':{'actions':[{'at':0,'pos':50}]}}
        project['timeline']['main']['L0']['edited']=True
        self.assertTrue(suggest_quality(project)['clean'])
        self.assertFalse(suggest_quality(project)['main_ready'])

    def test_preserved_main_using_old_source_cannot_be_a_ready_candidate(self):
        project=automatic_draft()
        project['timeline']['main']['L0']['regions'][0]['source']='old'
        self.assertFalse(suggest_quality(project)['main_ready'])

    def test_warnings_clipping_jumps_and_weak_shapes_do_not_get_clean_tag(self):
        for kind in ('warning','clipping','jump','weak'):
            project=automatic_draft();data=project['timeline']['sources'][0]['data'];candidate=data['metadata']['automatic_candidate']
            if kind=='warning':candidate['review']=['People overlap']
            if kind=='clipping':data['metrics']['L0']['clipped_fraction']=.1
            if kind=='jump':candidate['jump_fraction']=.1
            if kind=='weak':candidate['curve_features']['rhythm']=.1
            with self.subTest(kind=kind):self.assertFalse(suggest_quality(project)['clean'])

    def test_missing_geometry_is_an_error_not_a_five_star_assessment(self):
        project=automatic_draft();project['timeline']['geometries']={}
        project['timeline']['sources'][0]['data']['metadata']['automatic_candidate']={}
        with self.assertRaises(KeyError):suggest_quality(project)

    def test_no_automatic_draft_remains_unrated(self):
        for project in (None,{},dict(timeline={'sources':[]})):
            self.assertEqual(suggest_quality(project)['level'],0)
        project=automatic_draft();project['timeline']['sources'][0]['data']['metadata']['processing_region']={}
        self.assertEqual(suggest_quality(project)['level'],0)


if __name__=='__main__':unittest.main()
