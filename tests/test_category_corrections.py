"""Visual corrections may repair tags, never automatic speech/duration gates."""
import copy
import io
import json
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from PIL import Image
import test_category_audit as fixtures
from test_category_audit import accepted, response
from test_foley_speech import timing
from sam3d_funscript.category_audit import CategoryAudit, settings
from sam3d_funscript.category_corrections import candidates_for, corrected_selection, tag_state
from sam3d_funscript.category_vision import review_clip, propose_categories, MIN_CONFIDENCE
from sam3d_funscript.category_manager import validate_rule, rule_chain
from sam3d_funscript.clip_tags import tag_fields
from sam3d_funscript.foley import source_stamp
from sam3d_funscript.processing_store import PlanConflict
from sam3d_funscript.series_vision import frame_sheet


class CorrectionTests(unittest.TestCase):
    setUp=fixtures.AuditTests.setUp
    audit=fixtures.AuditTests.audit
    complete=fixtures.AuditTests.complete

    def example(self):
        audit=self.audit()
        parent=audit.manager.save(self.folder,dict(path='Nature',rule={'tags_all':['outdoors']}))
        child=audit.manager.save(self.folder,dict(path='Nature/Swimming',rule={'tags_all':['swimming'],'tags_none':['walking']}))
        snap=audit.snapshot(self.folder)
        edits=[dict(tag='swimming',action='add',reason='Visible swimming.'),dict(tag='walking',action='remove',reason='The person is swimming, not walking.')]
        return audit,parent,child,snap,edits

    def test_corrections_unlock_child_and_validate_explicit_edits(self):
        audit,parent,child,snap,edits=self.example();row=snap['rows'][self.clip];categories=snap['vision_categories']
        self.assertEqual([m['id'] for m in candidates_for(row,categories)],[parent['id']])
        self.assertEqual({m['id'] for m in candidates_for(row,categories,True)},{parent['id'],child['id']})
        match,changes=corrected_selection(row,categories,child['id'],edits,corrections=True)
        self.assertEqual(match['path'],child['path']);self.assertEqual(changes,edits)
        for invalid in [[dict(edits[0],tag='imaginary')],[dict(edits[0],reason='')],edits+[edits[0]]]:
            with self.subTest(invalid=invalid),self.assertRaises(ValueError): corrected_selection(row,categories,child['id'],invalid,corrections=True)
        for partial in ([],edits[:1]):
            match,changes=corrected_selection(row,categories,child['id'],partial,corrections=True)
            self.assertTrue(match['evidence']['visual_override']);self.assertEqual(changes,partial)
        with self.assertRaises(ValueError): corrected_selection(row,categories,child['id'],edits)

    def test_large_tree_shares_rules_and_keeps_votes_and_parent_constraints(self):
        audit,parent,child,snap,_=self.example();row=snap['rows'][self.clip]
        rule=validate_rule(dict(tags_all=['swimming'],tags_none=['unrelated label '+str(n) for n in range(40)]))
        categories=[]
        for n in range(80):
            definition=dict(child,id='child-'+str(n),path='Nature/Activity '+str(n),rule=rule)
            categories.append(dict(definition,chain=[parent,definition]))
        row['scores']={tag:dict(id=str(n),name=tag,score=9,upVotes=2,downVotes=1,automated=True,concrete=True,needsReview=False)
                       for n,tag in enumerate(row['tags'])}
        request=Mock(return_value=response(accepted(categories[0]['id'])))
        with patch('sam3d_funscript.category_vision.frame_sheet',return_value=b'image'):
            result=review_clip(row,categories,audit.cache,lambda:None,request,corrections=True)
        self.assertTrue(result['actionable']);request.assert_called_once()
        text=request.call_args.args[0]['messages'][1]['content'][0]['text'];data=json.loads(text)
        self.assertLess(len(text),42000);self.assertEqual(len(data['eligible_categories']),80)
        self.assertEqual(len(data['rule_definitions']),2)
        for candidate in data['eligible_categories']:
            inherited=candidate['rules'][0]
            self.assertEqual(inherited['path'],'Nature')
            self.assertEqual(data['rule_definitions'][inherited['rule']]['tags_all'],['outdoors'])
        self.assertEqual(data['tag_scores']['walking']['score'],9)
        self.assertEqual(data['tag_scores']['walking']['upVotes'],2)
        self.assertEqual(data['tag_scores']['walking']['downVotes'],1)
        self.assertNotIn('name',data['tag_scores']['walking'])

    def test_visual_corrections_cannot_bypass_speech_length_or_disabled_rules(self):
        audit,parent,child,snap,edits=self.example()
        for rule in [{'tags_all':['swimming'],'speech_all':['hello']},{'tags_all':['swimming'],'min_duration':60}]:
            child=audit.manager.save(self.folder,dict(child,rule=rule));snap=audit.snapshot(self.folder)
            self.assertNotIn(child['id'],[m['id'] for m in candidates_for(snap['rows'][self.clip],snap['vision_categories'],True)])
        audit.manager.speech.put(self.folder,self.clip,timing(source_stamp(self.video)))
        child=audit.manager.save(self.folder,dict(child,rule={'tags_all':['swimming'],'speech_all':['hello']}));snap=audit.snapshot(self.folder)
        self.assertEqual([m['id'] for m in candidates_for(snap['rows'][self.clip],snap['vision_categories'],True)],[child['id']])
        child=audit.manager.save(self.folder,dict(child,rule={'tags_all':['swimming'],'speech_none':['hello']}));snap=audit.snapshot(self.folder)
        self.assertNotIn(child['id'],[m['id'] for m in candidates_for(snap['rows'][self.clip],snap['vision_categories'],True)])
        child=audit.manager.save(self.folder,dict(child,enabled=False,rule={'tags_all':['swimming']}));snap=audit.snapshot(self.folder)
        self.assertNotIn(child['id'],[m['id'] for m in candidates_for(snap['rows'][self.clip],snap['vision_categories'],True)])

    def test_invalid_optional_tag_edit_keeps_valid_visual_choice_but_not_bad_category(self):
        audit,parent,child,snap,_=self.example();row=snap['rows'][self.clip]
        bad_edits=[dict(tag='invented tag',action='add',reason='Unsupported annotation.')]
        request=Mock(return_value=response(dict(accepted(child['id']),tag_changes=bad_edits)))
        with patch('sam3d_funscript.category_vision.frame_sheet',return_value=b'image'):
            result=review_clip(row,snap['vision_categories'],audit.cache,lambda:None,request,corrections=True)
        request.assert_called_once();self.assertEqual(result['category'],child['id']);self.assertTrue(result['actionable'])
        self.assertEqual(result['tag_changes'],[]);self.assertTrue(result['tag_warning']);self.assertFalse(result['validation_error'])
        child=audit.manager.save(self.folder,dict(child,rule={'tags_all':['swimming'],'speech_all':['hello']}));snap=audit.snapshot(self.folder)
        request=Mock(return_value=response(dict(accepted(child['id']),tag_changes=bad_edits)))
        with patch('sam3d_funscript.category_vision.frame_sheet',return_value=b'image'):
            result=review_clip(snap['rows'][self.clip],snap['vision_categories'],audit.cache,lambda:None,request,corrections=True)
        self.assertEqual(request.call_count,2);self.assertIsNone(result['category']);self.assertFalse(result['actionable'])

    def test_truncated_review_retries_once_with_same_bounded_output(self):
        audit,parent,child,snap,_=self.example()
        truncated=response(accepted(child['id']));truncated['choices'][0]['finish_reason']='length'
        request=Mock(side_effect=[truncated,response(accepted(child['id']))])
        with patch('sam3d_funscript.category_vision.frame_sheet',return_value=b'image'):
            result=review_clip(snap['rows'][self.clip],snap['vision_categories'],audit.cache,lambda:None,request,corrections=True)
        self.assertEqual(result['category'],child['id']);self.assertTrue(result['actionable'])
        self.assertEqual(request.call_count,2)
        self.assertEqual([call.args[0]['max_tokens'] for call in request.call_args_list],[1800,1800])
        data=json.loads(request.call_args_list[1].args[0]['messages'][1]['content'][0]['text'])
        self.assertIn('output limit',data['previous_selection_error'])

    def test_parent_speech_and_duration_remain_hard_gates_with_tag_override(self):
        audit,parent,child,snap,edits=self.example()
        for rule in [{'tags_all':['outdoors'],'speech_all':['hello']},{'tags_all':['outdoors'],'min_duration':60}]:
            parent=audit.manager.save(self.folder,dict(parent,rule=rule));snap=audit.snapshot(self.folder)
            self.assertNotIn(child['id'],[m['id'] for m in candidates_for(snap['rows'][self.clip],snap['vision_categories'],True)])
        audit.manager.speech.put(self.folder,self.clip,timing(source_stamp(self.video)))
        parent=audit.manager.save(self.folder,dict(parent,rule={'tags_all':['outdoors'],'speech_all':['hello']}));snap=audit.snapshot(self.folder)
        row=snap['rows'][self.clip];row['tags'].remove('outdoors')
        match,_=corrected_selection(row,snap['vision_categories'],child['id'],[],corrections=True)
        self.assertIn('hello',match['evidence']['phrases']);self.assertTrue(match['evidence']['visual_override'])
        parent=audit.manager.save(self.folder,dict(parent,rule={'tags_all':['outdoors'],'speech_none':['hello']}));snap=audit.snapshot(self.folder)
        with self.assertRaises(ValueError): corrected_selection(snap['rows'][self.clip],snap['vision_categories'],child['id'],[],corrections=True)

    def test_matching_tags_cannot_force_visual_parent_choice_into_child(self):
        audit,parent,child,snap,edits=self.example()
        request=Mock(return_value=response(dict(accepted(parent['id']),tag_changes=edits)))
        with patch('sam3d_funscript.category_vision.frame_sheet',return_value=b'image') as sheet:
            result=review_clip(snap['rows'][self.clip],snap['vision_categories'],audit.cache,lambda:None,request,corrections=True)
        self.assertEqual(result['category'],parent['id']);self.assertTrue(result['actionable'])
        request.assert_called_once();self.assertTrue(sheet.call_args.kwargs['detailed'])

    def test_exact_category_path_is_resolved_without_weakening_rules(self):
        audit,parent,child,snap,edits=self.example();row=snap['rows'][self.clip]
        request=Mock(return_value=response(dict(accepted('  NATURE/SWIMMING  '),tag_changes=edits)))
        with patch('sam3d_funscript.category_vision.frame_sheet',return_value=b'image'):
            result=review_clip(row,snap['vision_categories'],audit.cache,lambda:None,request,corrections=True)
        request.assert_called_once();self.assertEqual(result['category'],child['id']);self.assertFalse(result['validation_error'])
        self.assertEqual(corrected_selection(row,snap['vision_categories'],child['path'],edits,corrections=True)[0]['id'],child['id'])
        with self.assertRaises(ValueError): corrected_selection(row,snap['vision_categories'],'Swimming',edits,corrections=True)
        self.assertTrue(corrected_selection(row,snap['vision_categories'],child['path'],[],corrections=True)[0]['evidence']['visual_override'])

    def test_visual_choice_overrides_missing_parent_and_conflicting_tags_without_edits(self):
        audit,parent,child,snap,edits=self.example()
        audit.manager.save(self.folder,dict(parent,rule={'tags_any':['outdoors','park']}))
        snap=audit.snapshot(self.folder);row=snap['rows'][self.clip];row['tags'].remove('outdoors')
        request=Mock(return_value=response(accepted(child['path'])))
        with patch('sam3d_funscript.category_vision.frame_sheet',return_value=b'image'):
            result=review_clip(row,snap['vision_categories'],audit.cache,lambda:None,request,corrections=True)
        request.assert_called_once();self.assertEqual(result['category'],child['id']);self.assertTrue(result['actionable'])
        self.assertEqual(result['tag_changes'],[]);self.assertTrue(result['visual_override'])
        self.assertEqual(result['confidence'],.97);self.assertTrue(result['clear']);self.assertFalse(result['validation_error'])
        self.assertIn('Nature requires at least one tag: outdoors, park',result['overridden_tag_rules'])
        self.assertIn('Nature/Swimming excludes tags still present: walking',result['overridden_tag_rules'])
        self.assertIn('Nature/Swimming requires all tags: swimming',result['overridden_tag_rules'])

    def test_override_applies_and_undoes_without_fabricating_tags(self):
        audit,parent,child,snap,edits=self.example()
        state=self.folders.read(self.folder);state['decisions'][self.clip]['tag_sources']['local'].remove('outdoors');self.folders.write(state)
        before=copy.deepcopy(state['decisions'][self.clip]);job=audit.prepare(self.folder,dict(settings={'mode':'audit'}))
        with patch('sam3d_funscript.category_audit.review_clip',return_value=dict(accepted(child['id']),tag_corrections=True,tag_changes=[],visual_override=True)):
            result=audit.run(self.folder,job['id'],session_factory=lambda *a:nullcontext(None))
        applied=audit.apply(self.folder,job['id'],[self.clip]);self.assertEqual(applied['applied'],[self.clip])
        saved=self.folders.read(self.folder)['decisions'][self.clip]
        self.assertEqual(saved['category_paths'],[child['path']]);self.assertEqual(tag_fields(saved),tag_fields(before))
        self.assertTrue(saved['category_evidence'][child['id']]['visual_override'])
        self.assertTrue(saved['category_evidence'][child['id']]['visual_review']['visual_override'])
        audit.undo(self.folder,applied['history_id']);saved=self.folders.read(self.folder)['decisions'][self.clip]
        self.assertEqual(saved['category_paths'],[]);self.assertEqual(tag_fields(saved),tag_fields(before))

    def test_uncertain_visual_override_cannot_apply(self):
        audit,parent,child,snap,edits=self.example()
        for change in [dict(clear=False),dict(confidence=.6)]:
            job=audit.prepare(self.folder,dict(settings={'mode':'audit'},force=True))
            value=dict(accepted(child['id']),tag_corrections=True,tag_changes=[],**change)
            with patch('sam3d_funscript.category_audit.review_clip',return_value=value):
                audit.run(self.folder,job['id'],session_factory=lambda *a:nullcontext(None))
            self.assertEqual(audit.apply(self.folder,job['id'],[self.clip])['conflicts'],[self.clip])

    def test_retry_migrates_only_legacy_rejected_cache(self):
        audit,parent,child,snap,edits=self.example();row=snap['rows'][self.clip]
        from sam3d_funscript.series_vision import digest
        legacy=dict(accepted(),confidence=0,clear=False,reason='The model did not choose an eligible category after retry. '+accepted()['reason'])
        audit.db.put('review',digest(['tag-corrections-v1',row['key']]),legacy)
        job=audit.prepare(self.folder,dict(settings={'mode':'audit'}))
        fixed=dict(accepted(child['id']),tag_changes=edits,tag_corrections=True,validation_version=3)
        with patch('sam3d_funscript.category_audit.review_clip',return_value=fixed) as model:
            result=audit.run(self.folder,job['id'],session_factory=lambda *a:nullcontext(None))
        model.assert_called_once();self.assertEqual(result['cached'],0);self.assertEqual(result['items'][0]['proposed'],child['path'])

    def test_single_clip_retry_preserves_other_reviews_and_does_not_run_discovery(self):
        audit,parent,child,snap,edits=self.example();job,_=self.complete(audit,parent['id'])
        audit.update(self.folder,job['id'],settings=settings({'mode':'audit','discover':True,'parent':'Nature'}),proposals=[dict(id='kept',ready=False)])
        queued=audit.refine(self.folder,{'clip_ids':[self.clip]})
        self.assertEqual(queued['recheck_ids'],[self.clip]);self.assertTrue(queued['refine_clips_only'])
        self.assertEqual(queued['proposals'],[dict(id='kept',ready=False)])
        with patch('sam3d_funscript.category_discovery.discover',side_effect=AssertionError('This is a single clip retry')), patch('sam3d_funscript.category_audit.review_clip',return_value=accepted(parent['id'])):
            result=audit.run(self.folder,job['id'],session_factory=lambda *a:nullcontext(None))
        self.assertEqual(result['stage'],'complete',result['progress'])
        with self.assertRaises(ValueError): audit.refine(self.folder,{'clip_ids':['not-in-job']})

    def test_apply_and_undo_tags_and_assignment_together(self):
        audit,parent,child,snap,edits=self.example()
        state=self.folders.read(self.folder);decision=state['decisions'][self.clip]
        decision.update(tags_manual=['walking','tree'],tag_excluded=['swimming'],category_paths=['Nature'],category_evidence={parent['id']:{}})
        self.folders.write(state);before=copy.deepcopy(decision)
        job=audit.prepare(self.folder,dict(settings={'mode':'audit'}))
        result=dict(accepted(child['id']),tag_changes=edits,tag_corrections=True)
        with patch('sam3d_funscript.category_audit.review_clip',return_value=result): audit.run(self.folder,job['id'],session_factory=lambda *a:nullcontext(None))
        applied=audit.apply(self.folder,job['id'],[self.clip]);self.assertEqual(applied['applied'],[self.clip])
        state=self.folders.read(self.folder);decision=state['decisions'][self.clip]
        self.assertEqual(decision['category_paths'],[child['path']]);self.assertEqual(tag_fields(decision)['tags'],['outdoors','swimming','tree'])
        self.assertEqual(decision['tag_sources']['local'],before['tag_sources']['local'])
        self.assertEqual(decision['tag_sources']['visual_review'],['swimming'])
        decision['tags_manual'].append('later');self.folders.write(state)
        with self.assertRaisesRegex(PlanConflict,'tags were edited'): audit.undo(self.folder,applied['history_id'])
        decision['tags_manual'].remove('later');self.folders.write(state)
        audit.undo(self.folder,applied['history_id']);restored=self.folders.read(self.folder)['decisions'][self.clip]
        self.assertEqual(tag_state(restored),tag_state(before));self.assertEqual(restored['category_paths'],['Nature'])
        self.assertNotIn('tags_before',audit.status(self.folder)['history'][0])

    def test_legacy_confidence_is_reused_and_discovery_threshold_stays_strict(self):
        audit=self.audit();category=audit.manager.save(self.folder,dict(path='Walk',rule={'tags_all':['walking']}))
        row=audit.snapshot(self.folder)['rows'][self.clip]
        audit.db.put('review',row['key'],dict(accepted(category['id']),confidence=.85,actionable=False))
        job=audit.prepare(self.folder,dict(settings={'mode':'audit'}))
        with patch('sam3d_funscript.category_audit.review_clip',side_effect=AssertionError('Use cached review')):
            result=audit.run(self.folder,job['id'],session_factory=lambda *a:nullcontext(None))
        self.assertEqual(result['cached'],1);self.assertTrue(audit.status(self.folder)['job']['items'][0]['review']['actionable'])
        self.assertEqual(audit.apply(self.folder,job['id'],[self.clip])['applied'],[self.clip]);self.assertEqual(MIN_CONFIDENCE,.9)
        for value in [float('nan'),True,.4,1.1]:
            with self.assertRaises(ValueError): settings({'confidence':value})

    def test_refine_keeps_good_leaf_and_only_rechecks_parent(self):
        audit,parent,child,snap,edits=self.example()
        # Synthetic jobs use real snapshot rows but avoid creating extra source files.
        original=snap['rows'][self.clip];other=copy.deepcopy(original);other.update(clip='good',key='good-key')
        snap['rows']['good']=other
        job=dict(id='job',stage='complete',force=False,settings=settings({'mode':'audit'}),rules_key=snap['rules_key'],proposals=[],items=[
            dict(clip=self.clip,name=original['name'],key=original['key'],state='done',review=accepted(parent['id']),proposed=parent['path']),
            dict(clip='good',name='good.mp4',key='good-key',state='done',review=accepted(child['id']),proposed=child['path'])])
        audit.db.put('job',self.folder,job)
        queued=audit.refine(self.folder,{})
        self.assertEqual(queued['recheck_ids'],[self.clip])
        with patch.object(audit,'snapshot',return_value=snap),patch('sam3d_funscript.category_audit.review_clip',return_value=dict(accepted(child['id']),tag_changes=edits,tag_corrections=True)) as review:
            result=audit.run(self.folder,'job',session_factory=lambda *a:nullcontext(None))
        review.assert_called_once();self.assertEqual(result['cached'],1);self.assertEqual(result['done'],2)
        self.assertEqual(result['items'][1],job['items'][1]);self.assertEqual(result['items'][0]['proposed'],child['path'])

    def test_manual_dropdown_overrides_rules_without_applying_proposed_tags_and_can_undo(self):
        audit,parent,child,snap,edits=self.example();job,_=self.complete(audit,parent['id'])
        before=self.folders.read(self.folder)['decisions'][self.clip]
        with patch.object(audit,'snapshot',side_effect=AssertionError('Manual choice must not reevaluate the library')):
            assigned=audit.assign(self.folder,job['id'],self.clip,child['path'])
        saved=self.folders.read(self.folder)['decisions'][self.clip]
        self.assertEqual(saved['category_paths'],[child['path']]);self.assertEqual(tag_state(saved),tag_state(before))
        again=audit.assign(self.folder,job['id'],self.clip,parent['path'])
        self.assertEqual(self.folders.read(self.folder)['decisions'][self.clip]['category_paths'],[parent['path']])
        audit.undo(self.folder,again['history_id']);self.assertEqual(self.folders.read(self.folder)['decisions'][self.clip]['category_paths'],[child['path']])
        audit.undo(self.folder,assigned['history_id']);self.assertEqual(self.folders.read(self.folder)['decisions'][self.clip]['category_paths'],[])
        with self.assertRaises(ValueError): audit.assign(self.folder,job['id'],self.clip,'Unknown')

    def test_detailed_frame_cache_is_separate_from_three_frame_cache(self):
        cache=self.folders.root/'sample-frames'
        first=frame_sheet(self.video,cache,lambda:None)
        detailed=frame_sheet(self.video,cache,lambda:None,detailed=True)
        self.assertEqual(Image.open(io.BytesIO(first)).size,(384,936))
        self.assertEqual(Image.open(io.BytesIO(detailed)).size,(768,936))
        with patch('sam3d_funscript.series_vision.command',side_effect=AssertionError('Reuse cached frames')):
            self.assertEqual(frame_sheet(self.video,cache,lambda:None,detailed=True),detailed)


class PayloadTests(unittest.TestCase):
    def test_shared_vocabulary_keeps_large_discovery_group_bounded(self):
        tags=['descriptive tag '+str(i) for i in range(100)]
        categories=[dict(path='Nature/'+str(i),rule=validate_rule({'tags_any':tags[i%90:i%90+10]})) for i in range(97)]
        rows=[dict(clip=str(i),tags=tags,review=dict(accepted(),supported_tags=tags,observation='Visible evidence. '*60),speech={'original':'word '*800,'translation':'words '*800}) for i in range(20)]
        request=Mock(return_value=response({'proposals':[]}))
        self.assertEqual(propose_categories(rows,'Nature',categories,request),[])
        text=request.call_args.args[0]['messages'][1]['content'][0]['text'];self.assertLess(len(text),42000)
        data=json.loads(text);self.assertEqual([data['tag_names'][i] for i in data['clips'][0]['tags']],tags)


if __name__=='__main__': unittest.main()
