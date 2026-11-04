import json
import shutil
import unittest
from unittest.mock import patch

import test_foley as fixtures
from test_foley_speech import timing
from sam3d_funscript.category_manager import CategoryManager, evaluate_rule, validate_rule, dominant_tags
from sam3d_funscript.civitai_metadata import CivitaiMetadata
from sam3d_funscript.foley import FoleyStore, source_stamp
from sam3d_funscript.foley_speech import speech_key
from sam3d_funscript.folder_recovery import configure_recovery
from sam3d_funscript.processing_store import PlanConflict
from sam3d_funscript.public_dataset import build_dataset, merge_video_metadata
from sam3d_funscript.speech_batch import SpeechBatch
from sam3d_funscript.speech_store import SpeechStore


class RuleTests(unittest.TestCase):
    def test_length_bounds_are_inclusive_required_and_allow_length_only_rules(self):
        rule=validate_rule(dict(min_duration=60,max_duration=120))
        for length in (60,90,120):self.assertIsNotNone(evaluate_rule(rule,[],None,duration=length))
        for length in (None,0,59.99,120.01,float('nan')):self.assertIsNone(evaluate_rule(rule,[],None,duration=length))
        for values in ({'min_duration':-1},{'max_duration':'60'},{'min_duration':True},{'max_duration':float('inf')},{'min_duration':61,'max_duration':60}):
            with self.assertRaises(ValueError):validate_rule(values)
        combined=validate_rule(dict(min_duration=60,tags_any=['walking'],speech_any=['hello']))
        self.assertIsNone(evaluate_rule(combined,['walking'],None,duration=90))
        self.assertIsNone(evaluate_rule(combined,['walking'],timing({}),duration=30))
        self.assertIsNotNone(evaluate_rule(combined,['walking'],timing({}),duration=90))

    def test_vote_support_handles_signed_downvotes_and_missing_scores(self):
        from sam3d_funscript.category_ranking import tag_support
        self.assertEqual(tag_support({'upVotes':4,'downVotes':2}),tag_support({'upVotes':4,'downVotes':-2}))
        self.assertGreater(tag_support({'score':10})[0],tag_support({'score':1})[0])
        self.assertEqual(tag_support({})[0],.5)

    def test_dominant_tags_count_clips_once_and_distinguish_common_tags(self):
        entries=[dict(name='Month/Walking/one.mp4',tags=['generic','walking','outdoors','walking'],category_paths=['Month/Walking'],foley_categories=[{'category_paths':['Month/Walking']}]),
                 dict(name='Month/Walking/two.mp4',tags=['generic','walking','outdoors']),
                 dict(name='Month/Walking/untagged.mp4',tags=[]),
                 dict(name='Month/Indoors/three.mp4',tags=['generic','indoors']),
                 dict(name='.s3f-civitai-review/new.mp4',tags=['generic','walking'],civitai_temporary=True,category_hint='Month/Walking')]
        profiles=dominant_tags(entries,['Month','Month/Walking','Empty'])
        result=profiles['Month/Walking'];self.assertEqual((result['clips'],result['tagged']),(3,2))
        self.assertEqual(set(result['recommended']),{'walking','outdoors'})
        tags={tag['name']:tag for tag in result['tags']}
        self.assertEqual(tags['walking']['count'],2);self.assertEqual(tags['walking']['outside_share'],.5)
        self.assertEqual(tags['generic']['share'],1);self.assertFalse(tags['generic']['recommended'])
        self.assertEqual(profiles['Month']['clips'],4)
        self.assertEqual(profiles['Empty']['recommended'],[])

    def test_exact_tags_whole_words_exclusions_and_missing_speech(self):
        sound=timing({});sound['words'][0]['text']=' Yesterday.'
        rule=validate_rule({'tags_any':['wood_floor'],'speech_any':['yes'],'combine':'all'})
        self.assertIsNone(evaluate_rule(rule,['wood floor'],sound))
        sound['words'][0]['text']=' YES!'
        self.assertEqual(evaluate_rule(rule,['wood floor'],sound)['phrases'],['yes'])
        self.assertIsNone(evaluate_rule(rule,['wood floor'],None))
        either=validate_rule({**rule,'combine':'any'})
        self.assertEqual(either['combine'],'all')
        self.assertIsNone(evaluate_rule(either,['wood floor'],None))
        # Rules already on disk must obey the same requirement before resaving.
        either['combine']='any'
        self.assertIsNone(evaluate_rule(either,['wood floor'],None))
        self.assertIsNone(evaluate_rule(either,[],sound))
        self.assertIsNotNone(evaluate_rule(either,['wood floor'],sound))
        rule=validate_rule({'tags_any':['walking'],'speech_none':['yes']})
        self.assertIsNone(evaluate_rule(rule,['walking'],None))
        self.assertIsNone(evaluate_rule(rule,['walking'],sound))
        self.assertIsNone(evaluate_rule(validate_rule({}),['walking'],sound))

    def test_phrase_confidence_and_audio_states(self):
        sound=timing({});sound['words'][0]['text']='Good';sound['words'][1]['text']=' morning!'
        rule=validate_rule({'speech_any':['GOOD, morning'],'min_probability':.8})
        self.assertIsNotNone(evaluate_rule(rule,[],sound))
        sound['words'][0]['probability']=.3
        self.assertIsNone(evaluate_rule(rule,[],sound))
        silent={**sound,'words':[],'lines':[],'audio_status':'no_audio'}
        self.assertIsNotNone(evaluate_rule(validate_rule({'speech_state':'no_audio'}),[],silent))
        self.assertIsNone(evaluate_rule(validate_rule({'speech_state':'no_speech'}),[],silent))

    def test_each_populated_group_is_required_including_all_words(self):
        sound=timing({});sound['words'][0]['text']='hello';sound['words'][1]['text']='there'
        rule={**validate_rule({'tags_any':['walking','running'],'tags_all':['outdoors'],
                             'speech_any':['hello','welcome'],'speech_all':['there','friend']}),'combine':'any'}
        self.assertIsNone(evaluate_rule(rule,['walking','outdoors'],sound))
        sound['words'].append(dict(text='friend',probability=1))
        self.assertIsNotNone(evaluate_rule(rule,['walking','outdoors'],sound))
        self.assertIsNone(evaluate_rule(rule,['walking'],sound))
        self.assertIsNone(evaluate_rule(rule,['outdoors'],sound))

    def test_ranking_uses_tags_and_words_across_the_chain_without_duplicates(self):
        from sam3d_funscript.category_manager import evaluate_chain
        from sam3d_funscript.category_ranking import rank_matches
        sound=timing({});sound['words'][0]['text']='hello';sound['words'][1]['text']='hello'
        def match(path,rules):
            chain=[dict(path=str(i),scope='category',rule=validate_rule(rule)) for i,rule in enumerate(rules)]
            return dict(path=path,evidence=evaluate_chain(chain,['walking','outdoors','generic'],sound))
        rich=match('Dialogue/Walk',[{'speech_any':['hello']},{'tags_any':['walking','outdoors'],'speech_all':['hello']}])
        generic=match('Generic',[{'tags_any':['generic']}])
        ranked,ambiguous=rank_matches([generic,rich],{'generic':{'score':100}})
        self.assertIs(ranked[0],rich);self.assertTrue(rich['recommended']);self.assertFalse(ambiguous)
        self.assertEqual(rich['evidence']['ranking']['words'],.75,'Same phrase counts once across levels and repeated speech')
        baseline=rich['rank_score']
        rich['evidence']['tags']+=['walking'];rich['evidence']['phrases']+=['hello']
        rank_matches([rich],{})
        self.assertEqual(rich['rank_score'],baseline)

    def test_more_matching_tags_help_but_unused_alternatives_do_not(self):
        from sam3d_funscript.category_ranking import rank_matches
        def match(path,tags):return dict(path=path,evidence=dict(tags=tags,phrases=[],speech_state=None))
        one=match('One',['walking']);two=match('Two',['walking','outdoors'])
        rows,tied=rank_matches([one,two],{})
        self.assertIs(rows[0],two);self.assertFalse(tied)
        alternatives=dict(path='Alternatives',evidence=evaluate_rule(validate_rule({'tags_any':['walking','running','swimming']}),['walking'],None))
        rows,tied=rank_matches([one,alternatives],{})
        self.assertTrue(tied)

    def test_narrow_tag_breaks_equal_support_tie_with_broad_appearance(self):
        from sam3d_funscript.category_ranking import rank_matches
        def match(path,tags):return dict(path=path,evidence=dict(tags=tags,phrases=[],speech_state=None))
        broad=match('General/Walking',['realistic','walking'])
        narrow=match('Theme/Walking',['age difference','walking'])
        votes={tag:{'score':5} for tag in ('realistic','age difference','walking')}
        counts={'realistic':528,'age difference':99,'walking':300}
        rows,tied=rank_matches([broad,narrow],votes,tag_counts=counts,tagged_clips=663)
        self.assertEqual(broad['rank_score'],narrow['rank_score'])
        self.assertIs(rows[0],narrow);self.assertFalse(tied);self.assertTrue(narrow['recommended'])
        self.assertEqual(narrow['evidence']['ranking']['tiebreak'],'rarer_tags')
        detail=next(t for t in narrow['evidence']['tag_support'] if t['name']=='age difference')
        self.assertEqual((detail['library_count'],detail['library_total']),(99,663))
        counts['realistic']=99
        rows,tied=rank_matches([broad,narrow],votes,tag_counts=counts,tagged_clips=663)
        self.assertTrue(tied);self.assertFalse(any(row['recommended'] for row in rows))

    def test_tag_specificity_does_not_override_words_or_stronger_votes(self):
        from sam3d_funscript.category_ranking import rank_matches
        broad=dict(path='Broad',evidence=dict(tags=['common'],phrases=[],speech_state=None))
        rare=dict(path='Rare',evidence=dict(tags=['rare'],phrases=[],speech_state=None))
        counts={'common':99,'rare':1}
        rows,tied=rank_matches([broad,rare],{'common':{'score':50},'rare':{'score':1}},tag_counts=counts,tagged_clips=100)
        self.assertIs(rows[0],broad);self.assertFalse(tied)
        spoken=dict(path='Words',evidence=dict(tags=[],phrases=['hello'],speech_state=None))
        rows,tied=rank_matches([broad,rare,spoken],{},tag_counts=counts,tagged_clips=100)
        self.assertIs(rows[0],spoken);self.assertFalse(tied)

    def test_word_match_priority_cannot_be_outweighed_or_tied_by_tags(self):
        from sam3d_funscript.category_ranking import rank_matches
        for tags,details,state in [(['walking'],{'walking':{'score':5}},None),
                                   (['tag '+str(i) for i in range(100)],{},'speech')]:
            with self.subTest(tags=len(tags)):
                spoken=dict(path='Words',evidence=dict(tags=[],phrases=['hello'],speech_state=None))
                generic=dict(path='Tags',evidence=dict(tags=tags,phrases=[],speech_state=state))
                rows,tied=rank_matches([generic,spoken],details)
                self.assertGreaterEqual(generic['rank_score'],spoken['rank_score'])
                self.assertEqual(rows,[spoken,generic]);self.assertTrue(spoken['recommended'])
                self.assertFalse(generic['recommended']);self.assertFalse(tied)
                other=dict(path='Other words',evidence=dict(tags=[],phrases=['goodbye'],speech_state=None))
                rows,tied=rank_matches([generic,spoken,other],details)
                self.assertTrue(tied,'Equal word matches still need a manual choice')
                self.assertFalse(any(row['recommended'] for row in rows))
                self.assertIs(rows[-1],generic)

    def test_translated_word_match_has_priority_over_high_civitai_scores(self):
        from sam3d_funscript.category_ranking import rank_matches
        sound=timing({});sound['words']=[dict(text='Bonjour',probability=1)]
        sound['translation']=dict(language='en',lines=[dict(text='Hello',probability=1)])
        spoken=dict(path='Words',evidence=evaluate_rule(validate_rule({'speech_any':['hello']}),[],sound))
        generic=dict(path='Tags',evidence=dict(tags=['walking','outdoors'],phrases=[],speech_state=None))
        rows,tied=rank_matches([generic,spoken],{name:{'score':1000} for name in generic['evidence']['tags']})
        self.assertEqual(spoken['evidence']['translated_phrases'],['hello'])
        self.assertGreater(generic['rank_score'],spoken['rank_score'])
        self.assertIs(rows[0],spoken);self.assertTrue(spoken['recommended']);self.assertFalse(tied)


class ManagerTests(unittest.TestCase):
    setUp=fixtures.FoleyTests.setUp

    def manager(self): return CategoryManager(self.folders.root)

    def category(self, **rule):
        return self.manager().save(self.folder,dict(path='Dialogue/Greetings',rule=rule))

    def transcript(self):
        result=timing(source_stamp(self.video))
        return SpeechStore(self.folders.root).put(self.folder,self.clip,result)

    def test_duration_cache_reuses_headers_and_invalidates_when_source_changes(self):
        from sam3d_funscript.category_media import clip_durations
        manager=self.manager()
        first=manager.status(self.folder)['entries'][0]
        self.assertAlmostEqual(first['duration_seconds'],1.1,places=2)
        with patch('sam3d_funscript.category_media.probe_duration',side_effect=AssertionError('Must reuse duration')):
            self.assertEqual(manager.status(self.folder)['entries'][0]['duration_seconds'],first['duration_seconds'])
        self.video.touch()
        with patch('sam3d_funscript.category_media.probe_duration',return_value=2.5) as probe:
            result=clip_durations(self.folders.root,self.folder,self.video.parent,[dict(id=self.clip,name=self.video.name)],{})
            self.assertEqual(result[self.clip],2.5);probe.assert_called_once()

    def test_saved_transcript_supplies_length_without_probing(self):
        self.transcript()
        with patch('sam3d_funscript.category_media.probe_duration',side_effect=AssertionError('Use saved transcript length')):
            self.assertEqual(self.manager().status(self.folder)['entries'][0]['duration_seconds'],1.1)

    def test_parent_length_refines_cloned_category_and_stale_preview_cannot_apply(self):
        manager=self.manager()
        original=manager.save(self.folder,dict(path='Regular/Walk',rule={'tags_any':['walking']}))
        parent=manager.save(self.folder,dict(path='Long',rule={'min_duration':1}))
        clone=manager.duplicate(self.folder,dict(source_path=original['path'],target_parent='Long'))['created'][0]
        state=self.folders.read(self.folder);state['decisions'][self.clip]={'tags_manual':['walking']};self.folders.write(state)
        row=manager.preview(self.folder,[self.clip])[0]
        self.assertEqual([m['id'] for m in row['matches'] if m['recommended']],[clone['id']])
        self.assertEqual(row['matches'][0]['evidence']['duration']['min'],1)
        manager.save(self.folder,{**parent,'rule':{'min_duration':2}})
        self.assertEqual([m['id'] for m in manager.preview(self.folder,[self.clip])[0]['matches']],[original['id']])
        self.assertEqual(manager.apply(self.folder,[dict(clip=self.clip,token=row['token'],categories=[clone['id']])])['conflicts'],[self.clip])

    def test_copy_subcategories_preserves_rules_and_originals_without_scanning(self):
        manager=self.manager()
        root=manager.save(self.folder,dict(path='Nature',rule={'tags_all':['outdoors']}))
        child=manager.save(self.folder,dict(path='Nature/Walk',rule={'tags_any':['walking'],'speech_any':['hello'],'max_duration':30}))
        grandchild=manager.save(self.folder,dict(path='Nature/Walk/Quiet',inherit=False,enabled=False,rule={'speech_state':'no_speech'}))
        before=self.folders.read(self.folder)
        with patch.object(manager.folders,'scan',side_effect=AssertionError('Copy rules must not scan videos')):
            copies=manager.duplicate(self.folder,dict(source_path='Nature',target_parent='Long',mode='children'))['created']
        self.assertEqual([item['path'] for item in copies],['Long/Walk','Long/Walk/Quiet'])
        self.assertEqual(copies[0]['rule'],child['rule']);self.assertFalse(copies[1]['inherit']);self.assertFalse(copies[1]['enabled'])
        self.assertTrue({item['id'] for item in copies}.isdisjoint({root['id'],child['id'],grandchild['id']}))
        after=self.folders.read(self.folder);self.assertEqual(after['decisions'],before['decisions']);self.assertEqual(after['foley'],before['foley'])
        self.assertEqual(next(item for item in manager.categories(after) if item['id']==child['id']),child)
        skipped=manager.duplicate(self.folder,dict(source_path='Nature',target_parent='Long',mode='children'))
        self.assertFalse(skipped['created']);self.assertEqual(skipped['skipped'],['Long/Walk','Long/Walk/Quiet'])
        self.assertEqual(self.folders.read(self.folder),after,'Existing destinations stay unchanged')
        branch=manager.duplicate(self.folder,dict(source_path='Nature/Walk',target_parent='Short',mode='branch',rule={'tags_any':['edited'],'min_duration':2}))['created']
        self.assertEqual([item['path'] for item in branch],['Short/Walk','Short/Walk/Quiet'])
        self.assertEqual(branch[0]['rule']['tags_any'],['edited'])
        for parent in ('../outside','/absolute',''):
            with self.assertRaises(ValueError):manager.duplicate(self.folder,dict(source_path='Nature',target_parent=parent))

    def test_copy_skips_collisions_but_creates_remaining_categories_and_empty_hierarchy(self):
        manager=self.manager()
        walk=manager.save(self.folder,dict(path='Original/Walk',rule={'tags_any':['walking']}))
        run=manager.save(self.folder,dict(path='Original/Run',rule={'tags_any':['running']}))
        keep=manager.save(self.folder,dict(path='Long/walk',rule={'speech_any':['keep these rules']}))
        inventory=['Original/Walk','Original/Run','Original/No rules/Nested','Long/walk','Long/No rules']
        before=self.folders.read(self.folder)
        with patch.object(manager.folders,'scan',side_effect=AssertionError('Reuse displayed category paths')):
            result=manager.duplicate(self.folder,dict(source_path='Original',target_parent='Long',mode='children',category_paths=inventory))
        self.assertEqual({item['path'] for item in result['created']},{'Long/Run','Long/No rules/Nested'})
        self.assertEqual(set(result['skipped']),{'Long/No rules','Long/Walk'})
        empty=next(item for item in result['created'] if item['path']=='Long/No rules/Nested')
        self.assertFalse(empty['enabled']);self.assertEqual(empty['rule'],validate_rule({}))
        self.assertEqual(next(item['rule'] for item in result['created'] if item['path']=='Long/Run'),run['rule'])
        saved={item['id']:item for item in manager.categories(self.folders.read(self.folder))}
        for item in (walk,run,keep):self.assertEqual(saved[item['id']],item)
        self.assertEqual(self.folders.read(self.folder)['decisions'],before['decisions'])
        # A saved source rule is copied when its destination does not exist.
        result=manager.duplicate(self.folder,dict(source_path='Original',target_parent='More',mode='children',category_paths=inventory))
        self.assertEqual(next(item['rule'] for item in result['created'] if item['path']=='More/Run'),run['rule'])
        for inventory in ('not a list',['../escape'],[None]):
            with self.assertRaises(ValueError):manager.duplicate(self.folder,dict(source_path='Original',target_parent='Other',category_paths=inventory))

    def test_auto_chooses_one_manual_allows_extra_labels_and_media_unchanged(self):
        self.transcript();one=self.category(speech_any=['hello'])
        two=self.manager().save(self.folder,dict(path='Spoken',rule={'speech_state':'speech'}))
        before=self.video.read_bytes();manager=self.manager()
        preview=manager.preview(self.folder,[self.clip])[0]
        self.assertEqual({m['id'] for m in preview['matches']},{one['id'],two['id']})
        self.assertNotIn('category_paths',self.folders.read(self.folder)['decisions'].get(self.clip,{}))
        self.assertEqual([m['id'] for m in preview['matches'] if m['recommended']],[one['id']])
        with self.assertRaisesRegex(ValueError,'one destination'):
            manager.apply(self.folder,[dict(clip=self.clip,token=preview['token'],categories=[one['id'],two['id']])])
        result=manager.apply(self.folder,[dict(clip=self.clip,token=preview['token'],categories=[one['id']])])
        self.assertEqual(result,dict(applied=[self.clip],conflicts=[]))
        self.assertEqual(self.folders.scan(self.folder)['entries'][0]['category_paths'],['Dialogue/Greetings'])
        manager.assign(self.folder,[self.clip],two['id'])
        self.assertEqual(self.folders.scan(self.folder)['entries'][0]['category_paths'],['Dialogue/Greetings','Spoken'])
        updated=manager.save(self.folder,{**one,'path':'Dialogue/Welcome'})
        self.assertIn('Dialogue/Welcome',self.folders.scan(self.folder)['entries'][0]['category_paths'])
        manager.delete(self.folder,updated)
        self.assertEqual(self.folders.scan(self.folder)['entries'][0]['category_paths'],['Spoken'])
        self.assertEqual(self.video.read_bytes(),before)
        self.assertEqual(self.store.read(self.folder,self.clip)['takes'],[])

    def test_shared_and_parent_any_groups_are_required_separately(self):
        manager=self.manager();self.transcript()
        root=manager.save(self.folder,dict(scope='library',revision=0,rule={'speech_any':['hello']}))
        parent=manager.save(self.folder,dict(path='Nature',rule={'tags_any':['outdoors','forest']}))
        child=manager.save(self.folder,dict(path='Nature/Walking',rule={'tags_any':['walking','running']}))
        state=self.folders.read(self.folder);state['decisions'][self.clip]={'tags_manual':['walking']};self.folders.write(state)
        self.assertFalse(manager.preview(self.folder,[self.clip])[0]['matches'])
        state['decisions'][self.clip]['tags_manual'].append('outdoors');self.folders.write(state)
        row=manager.preview(self.folder,[self.clip])[0]
        self.assertEqual([m['id'] for m in row['matches']],[child['id']])
        self.assertTrue(row['matches'][0]['recommended'])
        self.assertEqual([s['path'] for s in row['matches'][0]['evidence']['rule_sources']],['','Nature','Nature/Walking'])
        manager.save(self.folder,{**parent,'rule':{'tags_any':['forest']}})
        self.assertFalse(manager.preview(self.folder,[self.clip])[0]['matches'])
        manager.save(self.folder,{**child,'inherit':False})
        self.assertEqual(manager.preview(self.folder,[self.clip])[0]['matches'][0]['id'],child['id'])
        with self.assertRaises(PlanConflict):manager.save(self.folder,{**root,'revision':0})

    def test_exclusion_only_parent_gates_and_empty_roots_do_not_match_everything(self):
        manager=self.manager()
        parent=manager.save(self.folder,dict(path='Nature',rule={'tags_none':['indoors']}))
        manager.save(self.folder,dict(path='Nature/Empty',rule={}))
        self.assertFalse(manager.preview(self.folder,[self.clip])[0]['matches'])
        child=manager.save(self.folder,dict(path='Nature/Walk',rule={'tags_any':['walking']}))
        state=self.folders.read(self.folder);state['decisions'][self.clip]={'tags_manual':['walking','indoors']};self.folders.write(state)
        self.assertFalse(manager.preview(self.folder,[self.clip])[0]['matches'])
        manager.save(self.folder,{**parent,'enabled':False})
        self.assertEqual(manager.preview(self.folder,[self.clip])[0]['matches'][0]['id'],child['id'])

    def test_legacy_parent_words_cannot_be_bypassed_by_child_tag_support(self):
        manager=self.manager();self.transcript()
        parent=manager.save(self.folder,dict(path='Dialogue',rule={'tags_any':['walking'],'speech_all':['welcome home']}))
        child=manager.save(self.folder,dict(path='Dialogue/Outside',rule={'tags_any':['outdoors']}))
        state=self.folders.read(self.folder)
        state['category_manager']['categories'][0]['rule']['combine']='any'
        state['decisions'][self.clip]={'tags_manual':['walking','outdoors']};self.folders.write(state)
        row=manager.preview(self.folder,[self.clip])[0]
        self.assertFalse(row['matches'])
        self.assertEqual(manager.apply(self.folder,[dict(clip=self.clip,token=row['token'],categories=[child['id']])])['conflicts'],[self.clip])
        manager.save(self.folder,{**parent,'rule':{'tags_any':['walking'],'speech_all':['hello']}})
        row=manager.preview(self.folder,[self.clip])[0]
        self.assertEqual([m['id'] for m in row['matches']],[child['id']])

    def test_preview_and_apply_prioritize_inherited_words_over_tag_only_categories(self):
        manager=self.manager();self.transcript()
        tags=[dict(id=str(i+1),name='scene '+str(i),score=100,upVotes=100) for i in range(20)]
        CivitaiMetadata(self.folders.root).save_tags('123','civitai.red',tags)
        generic=manager.save(self.folder,dict(path='General',rule={'tags_any':[t['name'] for t in tags]}))
        parent=manager.save(self.folder,dict(path='Dialogue',rule={'speech_any':['hello']}))
        child=manager.save(self.folder,dict(path='Dialogue/Scene',rule={'tags_any':['scene 0']}))
        absent=manager.save(self.folder,dict(path='Missing words',rule={'tags_any':[t['name'] for t in tags],'speech_all':['welcome home']}))
        row=manager.preview(self.folder,[self.clip])[0]
        self.assertEqual([m['id'] for m in row['matches']],[child['id'],generic['id']])
        self.assertGreater(row['matches'][1]['rank_score'],row['matches'][0]['rank_score'])
        self.assertFalse(row['ambiguous']);self.assertTrue(row['matches'][0]['recommended'])
        self.assertNotIn(absent['id'],[m['id'] for m in row['matches']])
        result=manager.apply(self.folder,[dict(clip=self.clip,token=row['token'],categories=[row['matches'][0]['id']])])
        self.assertEqual(result,dict(applied=[self.clip],conflicts=[]))
        self.assertEqual(self.folders.read(self.folder)['decisions'][self.clip]['category_paths'],[child['path']])
        # A child opting out of inherited words cannot hide its matching parent.
        manager.save(self.folder,{**child,'inherit':False})
        row=manager.preview(self.folder,[self.clip])[0]
        self.assertEqual(row['matches'][0]['id'],parent['id']);self.assertTrue(row['matches'][0]['recommended'])
        self.assertEqual({m['id'] for m in row['matches']},{parent['id'],child['id'],generic['id']})

    def test_tag_votes_choose_one_and_changed_votes_invalidate_preview(self):
        manager=self.manager();metadata=CivitaiMetadata(self.folders.root)
        walk=manager.save(self.folder,dict(path='Motion/Walk',rule={'tags_any':['walking']}))
        run=manager.save(self.folder,dict(path='Motion/Run',rule={'tags_any':['running']}))
        tags=[dict(id='1',name='walking',score=10,upVotes=7,downVotes=0),dict(id='2',name='running',score=1,upVotes=1,downVotes=1)]
        metadata.save_tags('123','civitai.red',tags)
        row=manager.preview(self.folder,[self.clip])[0]
        self.assertEqual([m['id'] for m in row['matches'] if m['recommended']],[walk['id']])
        self.assertEqual(row['matches'][0]['evidence']['tag_support'][0]['upVotes'],7)
        manager.apply(self.folder,[dict(clip=self.clip,token=row['token'],categories=[walk['id']])])
        # Keep a deliberately added label while replacing an old automatic choice.
        manual=manager.save(self.folder,dict(path='Favorites',rule={}))
        manager.assign(self.folder,[self.clip],manual['id'])
        tags[1]['score']=30;metadata.save_tags('123','civitai.red',tags)
        self.assertEqual(manager.apply(self.folder,[dict(clip=self.clip,token=row['token'],categories=[walk['id']])])['conflicts'],[self.clip])
        row=manager.preview(self.folder,[self.clip])[0]
        self.assertEqual([m['id'] for m in row['matches'] if m['recommended']],[run['id']])
        manager.apply(self.folder,[dict(clip=self.clip,token=row['token'],categories=[run['id']])])
        self.assertEqual(self.folders.read(self.folder)['decisions'][self.clip]['category_paths'],['Favorites','Motion/Run'])

    def test_preview_uses_library_frequencies_and_invalidates_changed_profile(self):
        manager=self.manager()
        CivitaiMetadata(self.folders.root).save_tags('123','civitai.red',[
            dict(id='1',name='realistic',score=5),dict(id='2',name='age difference',score=5)])
        broad=manager.save(self.folder,dict(path='General',rule={'tags_any':['realistic']}))
        narrow=manager.save(self.folder,dict(path='Theme',rule={'tags_any':['age difference','fat man']}))
        original=manager.preview(self.folder,[self.clip])[0];self.assertTrue(original['ambiguous'])
        listing,state,speech=manager.material(self.folder)
        listing={**listing,'entries':[*listing['entries'],dict(id='other',tags=['realistic'])]}
        with patch.object(manager,'material',return_value=(listing,state,speech)):
            row=manager.preview(self.folder,[self.clip])[0]
            self.assertEqual([m['id'] for m in row['matches'] if m['recommended']],[narrow['id']])
            self.assertNotEqual(original['token'],row['token'])
            result=manager.apply(self.folder,[dict(clip=self.clip,token=original['token'],categories=[broad['id']])])
            self.assertEqual(result['conflicts'],[self.clip])

    def test_ties_are_not_selected_and_can_be_resolved_manually(self):
        manager=self.manager()
        one=manager.save(self.folder,dict(path='One',rule={'tags_any':['walking']}))
        manager.save(self.folder,dict(path='Two',rule={'tags_any':['walking']}))
        state=self.folders.read(self.folder);state['decisions'][self.clip]={'tags_manual':['walking']};self.folders.write(state)
        row=manager.preview(self.folder,[self.clip])[0]
        self.assertTrue(row['ambiguous']);self.assertFalse(any(m['recommended'] for m in row['matches']))
        manager.apply(self.folder,[dict(clip=self.clip,token=row['token'],categories=[one['id']])])
        self.assertEqual(self.folders.read(self.folder)['decisions'][self.clip]['category_paths'],['One'])
        with self.assertRaises(ValueError):manager.apply(self.folder,[dict(clip=self.clip,categories=[one['id']])]*2)

    def test_save_and_rule_poll_never_scan_or_read_speech(self):
        manager=self.manager()
        with patch.object(manager.folders,'scan',side_effect=AssertionError('No inventory scan')),patch.object(manager.speech,'catalogue',side_effect=AssertionError('No speech scan')):
            item=manager.save(self.folder,dict(path='Parent/Child',rule={'tags_any':['walking']}))
            rules=manager.rules(self.folder)
            self.assertEqual(rules['categories'],[item]);self.assertTrue(rules['inheritance_supported'])
        self.assertIn('Parent',manager.status(self.folder)['existing_paths'])

    def test_stale_preview_cannot_apply_after_rules_tags_or_transcript_change(self):
        self.transcript();category=self.category(speech_any=['hello']);manager=self.manager()
        preview=manager.preview(self.folder,[self.clip])[0]
        manager.save(self.folder,{**category,'rule':{'speech_any':['goodbye']}})
        result=manager.apply(self.folder,[dict(clip=self.clip,token=preview['token'],categories=[category['id']])])
        self.assertEqual(result['conflicts'],[self.clip]);self.assertFalse(result['applied'])
        with self.assertRaises(PlanConflict): manager.save(self.folder,{**category,'path':'Old stale edit'})

    def test_database_survives_cache_deletion_and_foley_reads_batch_result(self):
        configure_recovery(self.folders.root,self.root/'persistent-user')
        speech=SpeechStore(self.folders.root);result=self.transcript()
        cache=self.store.directory(self.folder,self.clip)/'cache';cache.mkdir(parents=True);(cache/'unused').write_text('cache')
        shutil.rmtree(cache)
        reopened=FoleyStore(self.folders.root).read(self.folder,self.clip)
        self.assertEqual(reopened['speech_timing'],result)
        self.assertTrue(speech.path.is_relative_to(self.root/'persistent-user'))
        self.assertTrue(speech.path.is_file())
        self.assertEqual(self.manager().status(self.folder)['entries'][0]['speech_state'],'speech')

    def test_import_old_timings_without_new_extraction(self):
        result=timing(source_stamp(self.video));state=self.folders.read(self.folder)
        state['foley']['clips'][self.clip]['speech_timing']=result;self.folders.write(state)
        self.assertEqual(self.manager().status(self.folder)['entries'][0]['word_count'],2)
        state=self.folders.read(self.folder);del state['foley']['clips'][self.clip]['speech_timing'];self.folders.write(state)
        self.assertEqual(SpeechStore(self.folders.root).latest(self.folder,self.clip),result)

    def test_civitai_tags_are_counted_and_matched_without_restoring_excluded_tags(self):
        metadata=CivitaiMetadata(self.folders.root)
        metadata.save_tags('123','civitai.red',[{'id':'11','name':'Wood_floor'},{'id':'12','name':'outdoors'}])
        state=self.folders.read(self.folder)
        state['decisions'][self.clip]={'tag_excluded':['outdoors'],'tags_manual':['walking']}
        self.folders.write(state)
        category=self.category(tags_any=['wood floor'])
        manager=self.manager();row=manager.status(self.folder)['entries'][0]
        self.assertEqual(row['tags'],['walking','wood floor'])
        self.assertEqual(manager.preview(self.folder,[self.clip])[0]['matches'][0]['id'],category['id'])

    def test_learn_populates_multiple_dominant_tags_only_in_empty_rules(self):
        for name in ('Walk/a.mp4','Walk/b.mp4','Inside/c.mp4','Inside/d.mp4'):
            target=self.video.parent/name;target.parent.mkdir(exist_ok=True);shutil.copy2(self.video,target)
        entries=self.folders.scan(self.folder)['entries'];state=self.folders.read(self.folder)
        for entry in entries:
            if entry['name'].startswith('Walk/'):
                state['decisions'][entry['id']]={'tags_manual':['generic','walking','outdoors']}
            elif entry['name'].startswith('Inside/'):
                state['decisions'][entry['id']]={'tags_manual':['generic','indoors','sitting']}
        self.folders.write(state)
        manager=self.manager();manual=manager.save(self.folder,dict(path='Inside',rule={'speech_any':['hello']}))
        result=manager.learn(self.folder);self.assertEqual(result,dict(created=1,learned=1))
        categories={c['path']:c for c in manager.status(self.folder)['categories']}
        self.assertEqual(set(categories['Walk']['rule']['tags_any']),{'walking','outdoors'})
        self.assertEqual(categories['Inside'],manual)
        self.assertEqual(manager.learn(self.folder),dict(created=0,learned=0))
        self.assertTrue(all('category_paths' not in d for d in self.folders.read(self.folder)['decisions'].values()))

    def test_learn_skips_edited_category_and_draft_path_without_changing_revision(self):
        for name in ('Walk/a.mp4','Walk/b.mp4','Inside/c.mp4','Inside/d.mp4','New/a.mp4','New/b.mp4'):
            target=self.video.parent/name;target.parent.mkdir(exist_ok=True);shutil.copy2(self.video,target)
        entries=self.folders.scan(self.folder)['entries'];state=self.folders.read(self.folder)
        for entry in entries:
            category=entry['name'].split('/')[0]
            if category in ('Walk','Inside','New'):
                state['decisions'][entry['id']]={'tags_manual':[category.lower()]}
        self.folders.write(state)
        manager=self.manager();edited=manager.save(self.folder,dict(path='Walk',rule={}))
        result=manager.learn(self.folder,exclude_id=edited['id'],exclude_path=' New ')
        self.assertEqual(result,dict(created=1,learned=1))
        categories={c['path']:c for c in manager.status(self.folder)['categories']}
        self.assertEqual(categories['Walk'],edited)
        self.assertNotIn('New',categories)
        self.assertEqual(categories['Inside']['rule']['tags_any'],['inside'])
        # Saving the unsaved rename still uses the revision from before learning.
        saved=manager.save(self.folder,{**edited,'path':'New','rule':{'tags_any':['my choice']}})
        self.assertEqual(saved['rule']['tags_any'],['my choice'])

    def test_learn_preserves_separate_drafts_for_saved_and_unmanaged_categories(self):
        for name in ('Walk/a.mp4','Walk/b.mp4','Inside/c.mp4','Inside/d.mp4','New/a.mp4','New/b.mp4'):
            target=self.video.parent/name;target.parent.mkdir(exist_ok=True);shutil.copy2(self.video,target)
        entries=self.folders.scan(self.folder)['entries'];state=self.folders.read(self.folder)
        for entry in entries:
            category=entry['name'].split('/')[0]
            if category in ('Walk','Inside','New'):
                state['decisions'][entry['id']]={'tags_manual':[category.lower()]}
        self.folders.write(state)
        manager=self.manager();walk=manager.save(self.folder,dict(path='Walk',rule={}))
        result=manager.learn(self.folder,exclude_paths=[' walk ','New'])
        self.assertEqual(result,dict(created=1,learned=1))
        categories={c['path']:c for c in manager.status(self.folder)['categories']}
        self.assertEqual(categories['Walk'],walk)
        self.assertNotIn('New',categories)
        self.assertEqual(categories['Inside']['rule']['tags_any'],['inside'])
        self.assertEqual(manager.save(self.folder,{**walk,'rule':{'tags_any':['chosen']}})['rule']['tags_any'],['chosen'])
        self.assertEqual(manager.save(self.folder,dict(path='New',rule={'speech_any':['hello']}))['rule']['speech_any'],['hello'])

    def test_labels_are_exported_without_transcript_and_removed_labels_merge_correctly(self):
        category=self.category(speech_any=['hello']);self.transcript();manager=self.manager()
        manager.assign(self.folder,[self.clip],category['id'])
        destination=self.root/'dataset';build_dataset(self.folders.root,destination,category='Dialogue')
        catalog=[json.loads(line) for line in (destination/'data/videos.jsonl').read_text().splitlines()]
        text=json.dumps(catalog)
        self.assertIn('Dialogue/Greetings',text);self.assertNotIn('Hello.',text)
        old=dict(original_category_paths=['Original','Dialogue/Greetings'],label_category_paths=['Dialogue/Greetings'],labels_updated_at=1)
        new=dict(original_category_paths=['Original'],label_category_paths=[],labels_updated_at=2)
        self.assertEqual(merge_video_metadata(old,new)['category_paths'],['Original'])


class BatchTests(unittest.TestCase):
    setUp=fixtures.FoleyTests.setUp

    def test_missing_only_saves_no_audio_once_and_is_foley_ready(self):
        batch=SpeechBatch(self.folders.root);job=batch.prepare(self.folder,{})
        seen=[]
        def extract(source,cache,job,check,progress):
            seen.append(source);return {**timing(job['source']),'id':speech_key(job['source'],job['settings']),'words':[],'lines':[],'audio_status':'no_audio'}
        finished=batch.run(self.folder,job['id'],transcriber=extract)
        self.assertEqual(finished['stage'],'complete');self.assertEqual(len(seen),1)
        fresh=SpeechBatch(self.folders.root).prepare(self.folder,{})
        self.assertEqual(fresh['stage'],'complete');self.assertEqual(fresh['items'][0]['state'],'skipped')
        self.assertTrue(FoleyStore(self.folders.root).read(self.folder,self.clip)['speech_timing_current'])
        self.assertEqual(CategoryManager(self.folders.root).status(self.folder)['entries'][0]['speech_state'],'no_audio')

    def test_retry_reuses_committed_clips_and_only_retries_errors(self):
        second=self.video.with_name('Neutral_civitai_456_original.mp4');shutil.copy2(self.video,second)
        batch=SpeechBatch(self.folders.root);job=batch.prepare(self.folder,{});seen=[]
        def extract(source,cache,job,check,progress):
            seen.append(source.name)
            if source==second:raise RuntimeError('temporary read failure')
            return timing(job['source'])
        result=batch.run(self.folder,job['id'],transcriber=extract)
        self.assertEqual(result['stage'],'complete_with_errors')
        retry=SpeechBatch(self.folders.root).retry(self.folder);seen.clear()
        result=batch.run(self.folder,retry['id'],transcriber=lambda source,cache,job,*args:seen.append(source.name) or timing(job['source']))
        self.assertEqual(seen,[second.name]);self.assertEqual(result['stage'],'complete')

    def test_reconcile_stop_resume_and_settings_refresh_are_explicit(self):
        batch=SpeechBatch(self.folders.root);job=batch.prepare(self.folder,{})
        batch.update(self.folder,job['id'],submitted=0)
        self.assertEqual(batch.read(self.folder,set())['stage'],'interrupted')
        retry=batch.retry(self.folder);batch.stop(self.folder)
        self.assertEqual(batch.run(self.folder,retry['id'])['stage'],'stopped')
        retry=batch.retry(self.folder)
        batch.run(self.folder,retry['id'],transcriber=lambda source,cache,job,*args:timing(job['source']))
        self.assertEqual(batch.prepare(self.folder,{'settings':{'speech_model':'large-v3'}})['stage'],'complete')
        refreshed=batch.prepare(self.folder,{'settings':{'speech_model':'large-v3'},'refresh_settings':True})
        self.assertEqual(refreshed['stage'],'queued')

    def test_errors_are_not_marked_done_or_exported_as_empty_speech(self):
        batch=SpeechBatch(self.folders.root);job=batch.prepare(self.folder,{})
        def fail(*args): raise RuntimeError('No model installed')
        result=batch.run(self.folder,job['id'],transcriber=fail)
        self.assertEqual(result['items'][0]['state'],'error')
        self.assertIsNone(SpeechStore(self.folders.root).latest(self.folder,self.clip))

    def test_source_changed_during_extraction_is_not_committed(self):
        batch=SpeechBatch(self.folders.root);job=batch.prepare(self.folder,{})
        def changed_source(source,cache,job,*args):
            with source.open('ab') as stream:stream.write(b'changed')
            return timing(job['source'])
        result=batch.run(self.folder,job['id'],transcriber=changed_source)
        self.assertEqual(result['items'][0]['state'],'error')
        self.assertIn('changed',result['items'][0]['error'])
        self.assertIsNone(SpeechStore(self.folders.root).latest(self.folder,self.clip))


if __name__=='__main__': unittest.main()
