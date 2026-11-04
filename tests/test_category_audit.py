"""Visual review contracts, persistence, hard gates and reversible application."""
import copy
import json
import shutil
import unittest
from contextlib import closing, nullcontext
from unittest.mock import Mock, patch

import test_foley as fixtures
from test_foley_speech import timing
from sam3d_funscript.category_audit import CategoryAudit, settings, labels
from sam3d_funscript.category_discovery import validate_proposal, distinct_clips, discover, discovery_parent
from sam3d_funscript.category_manager import validate_rule, shared_rule
from sam3d_funscript.category_vision import review_clip, response_json
from sam3d_funscript.foley import source_stamp
from sam3d_funscript.processing_store import PlanConflict
from sam3d_funscript.series_vision import digest


def response(value): return {'choices':[{'message':{'content':json.dumps(value)},'finish_reason':'stop'}]}

def accepted(category=None):
    return dict(category=category,confidence=.97,clear=True,reason='Visible walking outdoors.',
        observation='Walking in a park.',supported_tags=['walking'],actionable=category is not None)


class AuditTests(unittest.TestCase):
    setUp=fixtures.FoleyTests.setUp

    def audit(self):
        state=self.folders.read(self.folder)
        state['decisions'][self.clip]=dict(tag_sources={'local':['walking','outdoors']})
        self.folders.write(state)
        return CategoryAudit(self.folders.root)

    def complete(self, audit, category):
        job=audit.prepare(self.folder,dict(settings={'mode':'audit','only_unreviewed':False}))
        with patch('sam3d_funscript.category_audit.review_clip',return_value=accepted(category)) as review:
            result=audit.run(self.folder,job['id'],session_factory=lambda *args:nullcontext(None))
        self.assertEqual(result['stage'],'complete',result['progress'])
        return result,review

    def test_run_reuses_sqlite_without_model_requests_and_invalidates_changed_tags(self):
        audit=self.audit();category=audit.manager.save(self.folder,dict(path='Nature/Walk',rule={'tags_any':['walking']}))
        first,review=self.complete(audit,category['id']);self.assertEqual(review.call_count,1)
        second,review=self.complete(CategoryAudit(self.folders.root),category['id'])
        self.assertEqual(second['cached'],1);review.assert_not_called()
        state=self.folders.read(self.folder);state['decisions'][self.clip]['tag_sources']['local'].append('tree');self.folders.write(state)
        third,review=self.complete(audit,category['id']);self.assertEqual(review.call_count,1);self.assertNotEqual(first['items'][0]['key'],third['items'][0]['key'])
        self.assertTrue(audit.db.path.is_file())

    def test_unreviewed_default_skips_applied_clips_after_rule_tag_and_server_changes(self):
        audit=self.audit();category=audit.manager.save(self.folder,dict(path='Nature/Walk',rule={'tags_any':['walking']}))
        first,_=self.complete(audit,category['id']);audit.apply(self.folder,first['id'],[self.clip])
        audit.manager.save(self.folder,dict(category,rule={'tags_any':['walking','tree']}))
        state=self.folders.read(self.folder)
        state['decisions'][self.clip]['tag_sources']['local'].append('tree')
        state['foley']['settings'].update(force_local=True,llm_model='another-model')
        self.folders.write(state)
        shutil.copy2(self.video,self.video.with_name('new.mp4'))
        new=next(e for e in self.folders.scan(self.folder)['entries'] if e['id']!=self.clip)
        # A rule/manual assignment alone must not count as a visual review.
        audit.manager.assign(self.folder,[new['id']],category['id'])
        audit=CategoryAudit(self.folders.root)
        job=audit.prepare(self.folder,dict(settings={'mode':'audit'}))
        self.assertTrue(job['settings']['only_unreviewed'])
        self.assertEqual(job['skipped_reviewed'],1)
        self.assertEqual([i['clip'] for i in job['items']],[new['id']])
        with patch('sam3d_funscript.category_audit.review_clip',return_value=accepted(category['id'])) as review:
            audit.run(self.folder,job['id'],session_factory=lambda *a:nullcontext(None))
        review.assert_called_once();self.assertEqual(review.call_args.args[0]['clip'],new['id'])
        empty=audit.prepare(self.folder,dict(settings={'mode':'audit'}))
        self.assertEqual(empty['stage'],'complete');self.assertEqual(empty['total'],0)
        self.assertEqual(empty['skipped_reviewed'],2)
        session=Mock(side_effect=AssertionError('No GPU session for an empty batch'))
        audit.run(self.folder,empty['id'],session_factory=session);session.assert_not_called()

    def test_existing_visual_assignments_import_once_and_source_replacement_is_not_skipped(self):
        audit=self.audit();category=audit.manager.save(self.folder,dict(path='Walk',rule={'tags_any':['walking']}))
        job,_=self.complete(audit,category['id']);audit.apply(self.folder,job['id'],[self.clip])
        with closing(audit.db.connection()) as db,db:
            db.execute("DELETE FROM records WHERE kind IN ('clip_reviewed','clip_observation','job')")
        # Legacy applied reviews did not include review_context.
        state=self.folders.read(self.folder)
        state['decisions'][self.clip]['category_evidence'][category['id']].pop('review_context')
        state['category_review_history']=[];self.folders.write(state)
        imported=audit.prepare(self.folder,dict(settings={'mode':'audit'}))
        self.assertEqual(imported['skipped_reviewed'],1);self.assertEqual(imported['items'],[])
        snap=audit.snapshot(self.folder)
        snap['rows'][self.clip]['source']['mtime_ns']+=1000
        # A known changed source cannot be revived by old, unstamped assignment evidence.
        with patch.object(audit,'snapshot',return_value=snap):
            new=audit.prepare(self.folder,dict(settings={'mode':'audit'}))
        self.assertEqual(new['total'],1);self.assertEqual(new['skipped_reviewed'],0)

    def test_pending_visual_reviews_survive_replaced_batch_and_explicit_rechecks_work(self):
        audit=self.audit();job,_=self.complete(audit,None)
        with closing(audit.db.connection()) as db,db:
            db.execute("DELETE FROM records WHERE kind IN ('clip_reviewed','clip_observation')")
        # Import the preceding batch before replacing its display; no assignment was applied.
        audit.prepare(self.folder,dict(settings={'mode':'audit'},clip_ids=[]))
        state=self.folders.read(self.folder);state['decisions'][self.clip]['tag_sources']['local'].append('tree');self.folders.write(state)
        job=audit.prepare(self.folder,dict(settings={'mode':'audit'}))
        self.assertEqual(job['skipped_reviewed'],1);self.assertFalse(job['items'])
        force=audit.prepare(self.folder,dict(settings={'mode':'audit'},force=True))
        self.assertEqual(force['total'],1)
        with patch('sam3d_funscript.category_audit.review_clip',return_value=accepted()) as review:
            audit.run(self.folder,force['id'],session_factory=lambda *a:nullcontext(None))
        review.assert_called_once()
        audit.refine(self.folder,dict(clip_ids=[self.clip]))
        with patch('sam3d_funscript.category_audit.review_clip',return_value=accepted()) as review:
            audit.run(self.folder,force['id'],session_factory=lambda *a:nullcontext(None))
        review.assert_called_once()

    def test_failed_inference_is_not_marked_visually_reviewed(self):
        audit=self.audit();job=audit.prepare(self.folder,dict(settings={'mode':'audit'}))
        with patch('sam3d_funscript.category_audit.review_clip',side_effect=ValueError('server unavailable')):
            audit.run(self.folder,job['id'],session_factory=lambda *a:nullcontext(None))
        next_job=audit.prepare(self.folder,dict(settings={'mode':'audit'}))
        self.assertEqual(next_job['total'],1);self.assertEqual(next_job['skipped_reviewed'],0)

    def test_unapplied_observation_reaches_tracking_after_restart_and_new_batch(self):
        from sam3d_funscript.tracking_context import TrackingContext
        audit=self.audit();category=audit.manager.save(self.folder,dict(path='Nature/Walk',rule={'tags_any':['walking']}))
        job,_=self.complete(audit,category['id'])
        self.assertFalse(job['items'][0].get('applied'))
        entry,source=self.folders.entry(self.folder,self.clip)
        saved=self.folders.read(self.folder)
        def context():
            return TrackingContext(self.folders.root,self.folder,self.folders.read(self.folder)).for_clip(entry,source_stamp(source))
        self.assertEqual(context()['provisional_scene']['observation'],'Walking in a park.')
        self.assertNotIn('Nature/Walk',context()['categories'])
        # A later batch's displayed job must not erase earlier clip evidence.
        newer=CategoryAudit(self.folders.root)
        newer.prepare(self.folder,dict(settings={'mode':'audit'},clip_ids=[]))
        self.assertEqual(newer.read(self.folder)['items'],[])
        self.assertIn('provisional_scene',context())
        self.assertEqual(self.folders.read(self.folder)['decisions'],saved['decisions'])
        self.assertEqual(self.folders.read(self.folder).get('category_review_history'),saved.get('category_review_history'))

    def test_cached_category_review_indexes_observations_without_new_inference(self):
        from sam3d_funscript.tracking_context import TrackingContext
        audit=self.audit();category=audit.manager.save(self.folder,dict(path='Nature/Walk',rule={'tags_any':['walking']}))
        self.complete(audit,category['id'])
        # Simulate an older database with reviews but no per-clip observations.
        with closing(audit.db.connection()) as db, db:
            db.execute("DELETE FROM records WHERE kind='clip_observation'")
        result,review=self.complete(CategoryAudit(self.folders.root),category['id'])
        self.assertEqual(result['cached'],1);review.assert_not_called()
        entry,source=self.folders.entry(self.folder,self.clip)
        context=TrackingContext(self.folders.root,self.folder,self.folders.read(self.folder)).for_clip(entry,source_stamp(source))
        self.assertIn('provisional_scene',context)

    def test_batch_has_one_model_session_and_one_inventory_scan(self):
        audit=self.audit();shutil.copy2(self.video,self.video.with_name('second.mp4'))
        job=audit.prepare(self.folder,dict(settings={'mode':'audit'}));opened=[]
        def session(*args): opened.append(True);return nullcontext(None)
        with patch.object(audit.manager,'material',wraps=audit.manager.material) as material,\
             patch('sam3d_funscript.category_audit.review_clip',return_value=accepted()):
            result=audit.run(self.folder,job['id'],session_factory=session)
        self.assertEqual(result['done'],2);self.assertEqual(len(opened),1);self.assertEqual(material.call_count,1)

    def test_hard_word_requirements_exclude_category_before_model_and_after_apply(self):
        audit=self.audit()
        greeting=audit.manager.save(self.folder,dict(path='Greeting',rule={'tags_any':['walking'],'speech_any':['hello']}))
        plain=audit.manager.save(self.folder,dict(path='Walking',rule={'tags_any':['walking']}))
        row=audit.snapshot(self.folder)['rows'][self.clip]
        self.assertEqual([m['id'] for m in row['matches']],[plain['id']])
        audit.manager.speech.put(self.folder,self.clip,timing(source_stamp(self.video)))
        snap=audit.snapshot(self.folder);row=snap['rows'][self.clip]
        self.assertTrue(any(m['evidence']['phrases'] for m in row['matches']))
        with patch('sam3d_funscript.category_vision.frame_sheet',return_value=b'image'):
            request=Mock(side_effect=[response(accepted(plain['id'])),response(accepted(greeting['id']))])
            result=review_clip(row,snap['vision_categories'],audit.cache,lambda:None,request)
            self.assertEqual(result['category'],greeting['id']);self.assertTrue(result['actionable'])
            self.assertEqual(request.call_count,2)
            for call in request.call_args_list:
                data=json.loads(call.args[0]['messages'][1]['content'][0]['text'])
                self.assertEqual([c['id'] for c in data['eligible_categories']],[greeting['id']])
        # A saved/model result cannot bypass the same priority at apply time.
        job,_=self.complete(audit,plain['id'])
        self.assertEqual(audit.apply(self.folder,job['id'],[self.clip])['conflicts'],[self.clip])

    def test_apply_replaces_owned_only_and_undo_checks_later_edits(self):
        audit=self.audit();old=audit.manager.save(self.folder,dict(path='Old',rule={'tags_any':['outdoors']}));new=audit.manager.save(self.folder,dict(path='New',rule={'tags_any':['walking']}))
        state=self.folders.read(self.folder);state['decisions'][self.clip].update(category_paths=['Old','Manual'],category_evidence={old['id']:{'saved':True}});self.folders.write(state)
        job,_=self.complete(audit,new['id']);result=audit.apply(self.folder,job['id'],[self.clip])
        self.assertEqual(result['applied'],[self.clip]);saved=self.folders.read(self.folder)
        self.assertEqual(saved['decisions'][self.clip]['category_paths'],['Manual','New'])
        from sam3d_funscript.tracking_context import TrackingContext
        entry,source=self.folders.entry(self.folder,self.clip)
        context=TrackingContext(self.folders.root,self.folder,saved).for_clip(entry,source_stamp(source))
        self.assertEqual(context['reviewed_scene'][0]['category'],'New')
        self.assertTrue(audit.read(self.folder)['items'][0]['applied'])
        saved['decisions'][self.clip]['category_paths'].append('Later');self.folders.write(saved)
        with self.assertRaises(PlanConflict): audit.undo(self.folder,result['history_id'])
        saved['decisions'][self.clip]['category_paths'].remove('Later');self.folders.write(saved)
        audit.undo(self.folder,result['history_id'])
        self.assertEqual(self.folders.read(self.folder)['decisions'][self.clip]['category_paths'],['Old','Manual'])
        entry,source=self.folders.entry(self.folder,self.clip)
        context=TrackingContext(self.folders.root,self.folder,self.folders.read(self.folder)).for_clip(entry,source_stamp(source))
        self.assertNotIn('reviewed_scene',context)

    def test_stale_rules_and_manual_assignment_never_apply_old_review(self):
        audit=self.audit();category=audit.manager.save(self.folder,dict(path='Walking',rule={'tags_any':['walking']}))
        job,_=self.complete(audit,category['id'])
        audit.manager.save(self.folder,dict(category,rule={'tags_any':['swimming']}))
        self.assertEqual(audit.apply(self.folder,job['id'],[self.clip])['conflicts'],[self.clip])
        audit.manager.save(self.folder,dict(category,revision=2,rule={'tags_any':['walking']}))
        job,_=self.complete(audit,category['id'])
        audit.manager.assign(self.folder,[self.clip],category['id'])
        self.assertEqual(audit.apply(self.folder,job['id'],[self.clip])['conflicts'],[self.clip])

    def test_progress_does_not_scan_and_stopped_work_can_resume(self):
        audit=self.audit();job=audit.prepare(self.folder,dict(settings={'mode':'audit'}));audit.stop(self.folder)
        audit.update(self.folder,job['id'],stage='stopped');resumed=audit.retry(self.folder)
        self.assertEqual(resumed['id'],job['id']);self.assertNotEqual(resumed['prompt_id'],job['prompt_id'])
        with patch.object(audit.manager,'material',side_effect=AssertionError('No scans')):
            self.assertEqual(audit.status(self.folder)['job']['stage'],'queued')
        result=audit.run(self.folder,job['id'],interrupt=lambda:(_ for _ in ()).throw(InterruptedError('stop')))
        self.assertEqual(result['stage'],'stopped')

    def test_existing_parent_needs_no_saved_or_enabled_rule(self):
        audit=self.audit();state=self.folders.read(self.folder)
        state['decisions'][self.clip]['category_paths']=['Nature/Walk'];self.folders.write(state)
        job=audit.prepare(self.folder,dict(settings={'discover':True,'parent':' nature '}))
        self.assertEqual(job['settings']['parent'],'Nature')
        self.assertEqual(audit.manager.categories(self.folders.read(self.folder)),[],'Starting discovery must not create or enable parent rules')
        audit.update(self.folder,job['id'],stage='complete')
        parent=audit.manager.save(self.folder,dict(path='Nature',enabled=False,rule={'tags_all':['swimming']}))
        job=audit.prepare(self.folder,dict(settings={'discover':True,'parent':'Nature'}))
        self.assertEqual(job['stage'],'queued')
        self.assertEqual(audit.manager.categories(self.folders.read(self.folder)),[parent])
        audit.update(self.folder,job['id'],stage='complete')
        with self.assertRaisesRegex(ValueError,'Under category'):
            audit.prepare(self.folder,dict(settings={'discover':True,'parent':''}))

    def test_low_confidence_and_invalid_model_category_not_actionable(self):
        audit=self.audit();category=audit.manager.save(self.folder,dict(path='Walking',rule={'tags_any':['walking']}));snap=audit.snapshot(self.folder);row=snap['rows'][self.clip]
        with patch('sam3d_funscript.category_vision.frame_sheet',return_value=b'image'):
            value=dict(accepted(category['id']),confidence=.7)
            self.assertFalse(review_clip(row,snap['vision_categories'],audit.cache,lambda:None,lambda _:response(value))['actionable'])
            request=Mock(return_value=response(accepted('invented')))
            result=review_clip(row,snap['vision_categories'],audit.cache,lambda:None,request)
            self.assertEqual(request.call_count,2);self.assertIsNone(result['category'])
            self.assertFalse(result['actionable']);self.assertTrue(result['clear']);self.assertEqual(result['confidence'],.97)
            self.assertIn('Unknown category',result['validation_error']);self.assertEqual(result['reason'],accepted()['reason'])
        with self.assertRaisesRegex(ValueError,'Too many'):
            response_json(lambda _:self.fail('must not request'),'test',{'text':'a'*50000})

    def test_supporting_tag_variants_do_not_fail_review_or_add_clip_tags(self):
        audit=self.audit();category=audit.manager.save(self.folder,dict(path='Walking',rule={'tags_any':['walking']}))
        snap=audit.snapshot(self.folder);row=snap['rows'][self.clip];row['tags'].append('wood floor')
        cases=[([' WALKING ','Ｗａｌｋｉｎｇ','WOOD_FLOOR','wood  floor','outdoors','swimming',3,{},'bad\x00tag'],['outdoors','walking','wood floor']),
               ('WALKING',['walking']),(None,[]),({'name':'walking'},[]),(['swimming'],[])]
        with patch('sam3d_funscript.category_vision.frame_sheet',return_value=b'image'):
            for tags,expected in cases:
                with self.subTest(tags=tags):
                    request=Mock(return_value=response(dict(accepted(category['id']),supported_tags=tags)))
                    result=review_clip(row,snap['vision_categories'],audit.cache,lambda:None,request)
                    self.assertEqual(result['supported_tags'],expected);self.assertTrue(result['actionable'])
                    request.assert_called_once()
        self.assertEqual(self.folders.read(self.folder)['decisions'][self.clip]['tag_sources']['local'],['walking','outdoors'])

    def test_retry_clears_old_errors_and_reuses_successful_reviews(self):
        audit=self.audit();shutil.copy2(self.video,self.video.with_name('second.mp4'))
        job=audit.prepare(self.folder,dict(settings={'mode':'audit'}))
        session=lambda *args:nullcontext(None)
        with patch('sam3d_funscript.category_audit.review_clip',side_effect=[ValueError('The model returned unsupported tag names.'),accepted()]):
            first=audit.run(self.folder,job['id'],session_factory=session)
        self.assertEqual(first['items'][0]['state'],'error');self.assertEqual(first['items'][1]['state'],'done')
        audit.retry(self.folder)
        with patch('sam3d_funscript.category_audit.review_clip',return_value=accepted()) as review:
            retried=audit.run(self.folder,job['id'],session_factory=session)
        review.assert_called_once();self.assertEqual(retried['cached'],1)
        self.assertTrue(all(i['state']=='done' and 'error' not in i for i in retried['items']))

    def test_create_and_undo_are_atomic_and_reject_stale_evidence(self):
        audit=self.audit();snap,raw,options=discovery_fixture()
        state=self.folders.read(self.folder);state['category_manager']={'categories':copy.deepcopy(snap['categories'])};self.folders.write(state)
        snap['state']=state
        proposal=validate_proposal(raw,snap,options)
        proposal.update(id='proposal',distinct=list(snap['rows']),verified={clip:dict(matches=True,confidence=.99,
            evidence_key=row['evidence_key']) for clip,row in snap['rows'].items()},assignments={clip:labels({}) for clip in snap['rows']},
            evidence_snapshot=digest([(clip,row['evidence_key']) for clip,row in sorted(snap['rows'].items())]))
        job=dict(id='job',stage='complete',settings=options,rules_key=snap['rules_key'],items=[],proposals=[proposal])
        audit.db.put('job',self.folder,job)
        with patch.object(audit,'snapshot',return_value=snap):
            result=audit.create(self.folder,'job','proposal')
        self.assertEqual(result['assigned'],6)
        saved=self.folders.read(self.folder)
        self.assertEqual(saved['decisions']['0']['category_paths'],['Nature/Walk'])
        self.assertEqual(saved['category_review_history'][0]['created']['id'],result['created']['id'])
        audit.undo(self.folder,result['history_id'])
        saved=self.folders.read(self.folder)
        self.assertEqual(saved['category_manager']['categories'],snap['categories'])
        self.assertFalse(saved['decisions']['0']['category_paths'])
        snap['state']=saved;snap['rows']['0']['evidence_key']='changed'
        with patch.object(audit,'snapshot',return_value=snap),self.assertRaisesRegex(PlanConflict,'evidence changed'):
            audit.create(self.folder,'job','proposal')


def discovery_fixture(count=6):
    parent=dict(id='parent',path='Nature',enabled=True,inherit=True,revision=1,rule=validate_rule({}))
    rows={str(i):dict(clip=str(i),name=str(i),path=str(i),tags=['walking','outdoors'],scores={},source=dict(size=1,mtime_ns=1),timing=None,duration=20,
        matches=[],current=[],assignment=labels({}),ignored=False,key=str(i),evidence_key=str(i),civitai_id=None,
        speech_state='no_audio',speech={},review=accepted()) for i in range(count)}
    snap=dict(rows=rows,categories=[parent],shared=shared_rule({}),options={},token='token',rules_key=digest([[parent],shared_rule({})]))
    proposal=dict(path='Nature/Walk',rule={'tags_all':['walking'],'tags_none':['indoors']},reason='Walking scenes.',examples=list(rows))
    for row in rows.values(): row['tags'].append('indoors') if row['clip']=='never' else None
    # Exclusion vocabulary exists in the library but not in the candidates.
    proposal['rule']['tags_none']=[]
    return snap,proposal,settings(dict(discover=True,parent='Nature'))


class DiscoveryTests(unittest.TestCase):
    def test_ruleless_parent_and_missing_ancestor_keep_shared_requirements(self):
        snap,proposal,options=discovery_fixture()
        snap['categories']=[]
        for row in snap['rows'].values(): row['current']=['Nature/Existing']
        self.assertEqual(discovery_parent(snap,'nature')['path'],'Nature')
        self.assertTrue(validate_proposal(proposal,snap,options)['ready'])
        snap['shared']['rule']=validate_rule({'tags_all':['swimming']})
        self.assertFalse(validate_proposal(proposal,snap,options)['ready'])
        snap['shared']['rule']=validate_rule({})
        snap['categories']=[dict(id='child',path='Nature/Existing',enabled=False,rule=validate_rule({}),inherit=True)]
        for row in snap['rows'].values(): row['current']=[]
        self.assertEqual(discovery_parent(snap,'Nature')['path'],'Nature','Parent can be implied by a saved child')
        with self.assertRaisesRegex(ValueError,'existing parent'): discovery_parent(snap,'Missing')

    def test_minimum_overlap_inheritance_and_positive_rules(self):
        snap,proposal,options=discovery_fixture()
        self.assertTrue(validate_proposal(proposal,snap,options)['ready'])
        snap['categories'][0]['rule']=validate_rule({'tags_all':['missing']})
        self.assertFalse(validate_proposal(proposal,snap,options)['ready'])
        snap,proposal,options=discovery_fixture(4)
        self.assertFalse(validate_proposal(proposal,snap,options)['ready'])
        snap,proposal,options=discovery_fixture()
        duplicate=dict(id='other',path='Other/Walk',rule=validate_rule(proposal['rule']),inherit=True,enabled=True)
        snap['categories'].append(duplicate)
        self.assertTrue(any('already covers' in e for e in validate_proposal(proposal,snap,options)['issues']))
        for field in ('speech_any','tags_all'):
            snap,proposal,options=discovery_fixture();proposal['rule']={field:['unknown']}
            self.assertFalse(validate_proposal(proposal,snap,options)['ready'])

    def test_word_priority_cannot_be_displaced_by_new_tag_only_category(self):
        snap,proposal,options=discovery_fixture()
        snap['rows']['0']['matches']=[dict(evidence={'phrases':['hello']})]
        self.assertTrue(any('required words' in e for e in validate_proposal(proposal,snap,options)['issues']))

    def test_distinct_copies_and_visual_duplicates_count_once(self):
        snap,_,_=discovery_fixture()
        identities=[dict(sha='same',visual=[0,0,0]),dict(sha='same',visual=[123,123,123]),
            dict(sha='alt',visual=[1,1,1]),dict(sha='different',visual=[2**64-1]*3),
            dict(sha='id1',visual=[0xaaaaaaaaaaaaaaaa]*3),dict(sha='id2',visual=[0x5555555555555555]*3)]
        snap['rows']['4']['civitai_id']=snap['rows']['5']['civitai_id']='same-id'
        with patch('sam3d_funscript.category_discovery.media_identity',side_effect=identities):
            self.assertEqual(distinct_clips(None,list(snap['rows'].values()),lambda:None),['0','3','4'])

    def test_discovery_requires_visual_agreement_and_complete_speech(self):
        from types import SimpleNamespace
        snap,proposal,options=discovery_fixture()
        audit=SimpleNamespace(db=SimpleNamespace(get=lambda *a:None,put=lambda *a:None),cache=None)
        with patch('sam3d_funscript.category_discovery.propose_categories',return_value=[proposal]),\
             patch('sam3d_funscript.category_discovery.distinct_clips',return_value=list(snap['rows'])),\
             patch('sam3d_funscript.foley.source_stamp',return_value=dict(size=1,mtime_ns=1)),\
             patch('sam3d_funscript.category_discovery.verify_member',return_value={'matches':True,'confidence':.99,'reason':'visible'}):
            result=discover(audit,snap,list(snap['rows'].values()),options,None,lambda:None,lambda _:None)
            self.assertTrue(result[0]['ready']);self.assertEqual(len(result[0]['verified']),6)
            snap['rows']['0']['speech_state']='missing';snap['rows']['1']['speech_state']='missing'
            self.assertEqual(discover(audit,snap,list(snap['rows'].values()),options,None,lambda:None,lambda _:None),[])

    def test_validation_failures_are_not_discovery_candidates(self):
        from types import SimpleNamespace
        snap,proposal,options=discovery_fixture()
        audit=SimpleNamespace(db=SimpleNamespace(get=lambda *a:None,put=lambda *a:None),cache=None)
        for row in snap['rows'].values(): row['review']['validation_error']='A parent tag requirement is missing.'
        with patch('sam3d_funscript.category_discovery.propose_categories',side_effect=AssertionError('Rejected selections are not evidence for a new category')):
            self.assertEqual(discover(audit,snap,list(snap['rows'].values()),options,None,lambda:None,lambda _:None),[])

    def test_options_reject_invalid_thresholds_and_implicit_auto_create(self):
        self.assertFalse(settings({})['auto_create'])
        for value in ({'minimum':4},{'minimum':True},{'minimum':float('nan')},{'auto_create':True},[]):
            with self.assertRaises(ValueError): settings(value)


if __name__=='__main__': unittest.main()
