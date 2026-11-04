"""Local evidence stays source-bound, compact, and identical across processing paths."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from sam3d_funscript.category_audit_store import AuditStore
from sam3d_funscript.category_corrections import review_provenance
from sam3d_funscript.category_manager import rule_chain, shared_rule, validate_rule
from sam3d_funscript.civitai_metadata import CivitaiMetadata, source_tags
from sam3d_funscript.image_scene import analyze_scene, locate_scene
from sam3d_funscript.image_target import library_context, locate
from sam3d_funscript.queue_vision import prefetch_scenes
from sam3d_funscript.speech_translation import translation_key
from sam3d_funscript.tracking_context import TrackingContext, shot_context, review_cache_path
from sam3d_funscript.reference import atomic_json, digest
from test_foley_speech import timing
from test_processing_timeline import info


class TrackingContextTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.info = info(str(self.root/'source.mp4'))
        self.stamp = dict(size=1, mtime_ns=1)
        self.parent = dict(id='parent', path='Nature', enabled=True, rule=validate_rule({'tags_any':['outdoors']}))
        self.category = dict(id='walk', path='Nature/Walking', enabled=True, rule=validate_rule({'tags_any':['walking']}))
        self.state = dict(root=str(self.root), decisions={'clip':dict(category_paths=['Nature/Walking'],
            tag_sources={'local':['walking','old label']},tag_excluded=['old label'])},
            category_manager=dict(categories=[self.parent,self.category],speech_translation=dict(enabled=True,language='en')),
            civitai_series={'123':dict(name='Park walk',number=2),'456':dict(name='Park walk',number=1)})
        self.entry = dict(id='clip', name='Neutral_civitai_123_original.mp4', timeline='timeline',status='pending',
            tags=['stale listing tag'], category_paths=['Stale folder'])
        self.provenance = review_provenance(self.stamp,self.category['path'],rule_chain(self.category,[self.parent,self.category],shared_rule(self.state)))
        self.state['decisions']['clip']['category_evidence'] = {'walk':dict(review_context=self.provenance,
            visual_review=dict(clear=True,confidence=.95,observation='Walking through a park.',reason='The path and motion are visible.',supported_tags=['walking']))}
        self.metadata = CivitaiMetadata(self.root)
        self.metadata.save_tags('123','civitai.red',[
            dict(id=1,name='walking',score=2,upVotes=4,downVotes=-1),
            dict(id=2,name='tree',score=10,automated=True),dict(id=3,name='old label',score=100)])

    def context(self, state=None, source=None):
        return TrackingContext(self.root,'folder',state or self.state).for_clip(self.entry,source or self.info['source'])

    def save_pending(self, *, review=None, timing=None):
        details = {t['name']:t for t in source_tags(self.metadata.read()['123']['tags'])}
        AuditStore(self.root).put_observation('folder','clip',self.stamp,['walking','tree'],details,timing,
            review or dict(clear=True,confidence=.92,observation='Walking past a tree.',supported_tags=['walking'],
                           category=None,validation_error='No suitable destination.'))

    def test_pending_observation_survives_reload_without_assigning_categories_or_tags(self):
        self.state['decisions']['clip'].update(category_paths=[],category_evidence={})
        self.save_pending()
        before=deepcopy(self.state)
        context=self.context()
        self.assertEqual(context['provisional_scene']['observation'],'Walking past a tree.')
        self.assertNotIn('reviewed_scene',context)
        self.assertEqual(context['categories'],[])
        self.assertEqual(context['tags'],['tree','walking'])
        self.assertNotIn('category',context['provisional_scene'])
        self.assertEqual(self.context(),context)
        self.assertEqual(self.state,before)

    def test_pending_observation_survives_category_edits_and_moves_but_not_changed_source_or_tags(self):
        self.state['decisions']['clip']['category_evidence']={}
        self.save_pending()
        self.state['decisions']['clip']['category_paths']=['New destination']
        self.state['category_manager']['categories'][1]['rule']['tags_any']=['different rule']
        self.assertIn('provisional_scene',self.context(source={**self.info['source'],'path':'moved.mp4'}))
        for key in ('size','mtime_ns'):
            self.assertNotIn('provisional_scene',self.context(source={**self.info['source'],key:2}))
        changed=deepcopy(self.state);changed['decisions']['clip']['tag_sources']['local'].append('running')
        self.assertNotIn('provisional_scene',self.context(changed))
        changed=deepcopy(self.state);changed['decisions']['clip']['tag_excluded'].append('tree')
        self.assertNotIn('provisional_scene',self.context(changed))
        self.metadata.save_tags('123','civitai.red',[dict(name='walking',score=100),dict(name='tree',score=10)])
        self.assertNotIn('provisional_scene',self.context())

    def test_pending_observation_requires_matching_speech_and_translation(self):
        self.state['decisions']['clip']['category_evidence']={}
        loader=TrackingContext(self.root,'folder',self.state)
        transcript=timing(self.stamp);transcript['language']='fr'
        loader.speech.put('folder','clip',transcript)
        translated=dict(id=translation_key(transcript,'en'),source=self.stamp,language='en',
            lines=[{**line,'text':'Translated '+line['text']} for line in transcript['lines']])
        loader.speech.put_translation('folder','clip',transcript,translated)
        self.save_pending(timing={**transcript,'translation':translated})
        self.assertIn('provisional_scene',self.context())
        disabled=deepcopy(self.state);disabled['category_manager']['speech_translation']['enabled']=False
        self.assertNotIn('provisional_scene',self.context(disabled))
        translated['lines'][0]['text']='Revised translation'
        loader.speech.put_translation('folder','clip',transcript,translated)
        self.assertNotIn('provisional_scene',self.context())
        self.save_pending(timing={**transcript,'translation':translated})
        transcript['lines'][0]['text']='Revised speech'
        loader.speech.put('folder','clip',transcript)
        self.assertNotIn('provisional_scene',self.context())

    def test_applied_evidence_takes_priority_and_uncertain_recheck_replaces_pending_observation(self):
        self.save_pending()
        self.assertIn('reviewed_scene',self.context())
        self.assertNotIn('provisional_scene',self.context())
        self.state['decisions']['clip']['category_evidence']={}
        for changes in ({'clear':False},{'confidence':.5},{'observation':''}):
            self.save_pending(review=dict(clear=True,confidence=.9,observation='Walking.',supported_tags=['walking'])|changes)
            self.assertNotIn('provisional_scene',self.context())

    def test_applied_review_tags_votes_and_series_are_bounded_and_current(self):
        context = self.context()
        self.assertEqual(context['categories'],['Nature','Nature/Walking'])
        self.assertEqual(context['tags'],['walking','tree'])
        self.assertEqual(context['reviewed_scene'][0]['observation'],'Walking through a park.')
        self.assertEqual(context['tag_scores']['walking']['upVotes'],4)
        self.assertNotIn('old label',context['tag_scores'])
        self.assertEqual(context['series'],dict(name='Park walk',position=2,count=2))
        self.assertNotIn('original_speech',context)
        self.assertFalse((self.root/'folder_recovery').exists(),'Reading missing caches must not create a database')
        self.assertNotIn(str(self.root),json.dumps(context))

    def test_stale_review_is_omitted_after_source_assignment_or_rule_changes(self):
        self.assertNotIn('reviewed_scene',self.context(source={**self.info['source'],'size':2}))
        # A move with the same content stamp keeps the evidence.
        self.assertIn('reviewed_scene',self.context(source={**self.info['source'],'path':'moved.mp4'}))
        for edit in ('assignment','leaf rule','parent rule','disabled','legacy','uncertain','invalid'):
            state = deepcopy(self.state); decision = state['decisions']['clip']
            review = decision['category_evidence']['walk']['visual_review']
            if edit == 'assignment': decision['category_paths'] = ['Elsewhere']
            if edit == 'leaf rule': state['category_manager']['categories'][1]['rule']['tags_any'] = ['running']
            if edit == 'parent rule': state['category_manager']['categories'][0]['rule']['max_duration'] = 60
            if edit == 'disabled': state['category_manager']['categories'][1]['enabled'] = False
            if edit == 'legacy': decision['category_evidence']['walk'].pop('review_context')
            if edit == 'uncertain': review['clear'] = False
            if edit == 'invalid': review['validation_error'] = 'Unresolved'
            with self.subTest(edit=edit): self.assertNotIn('reviewed_scene',self.context(state))

    def test_speech_uses_matching_source_and_only_shot_overlap_with_cached_translation(self):
        loader = TrackingContext(self.root,'folder',self.state)
        transcript = timing(self.stamp); transcript['language'] = 'fr'
        loader.speech.put('folder','clip',transcript)
        translated = dict(id=translation_key(transcript,'en'),source=self.stamp,language='en',lines=[
            {**line,'text':'Translated '+line['text']} for line in transcript['lines']])
        loader.speech.put_translation('folder','clip',transcript,translated)
        context = loader.for_clip(self.entry,self.info['source']); original = deepcopy(context)
        scoped = shot_context(context,dict(start_ms=400,end_ms=1000))
        self.assertEqual([l['text'] for l in scoped['original_speech']['lines']],['Goodbye.'])
        self.assertEqual([l['text'] for l in scoped['translated_speech']['lines']],['Translated Goodbye.'])
        self.assertEqual(context,original)
        self.assertNotIn('original_speech',self.context(source={**self.info['source'],'mtime_ns':2}))
        state=deepcopy(self.state);state['category_manager']['speech_translation']['enabled']=False
        self.assertNotIn('translated_speech',self.context(state))

    def test_verified_legacy_review_cache_requires_the_same_current_applied_review(self):
        state=deepcopy(self.state);evidence=state['decisions']['clip']['category_evidence']['walk']
        provenance=evidence.pop('review_context')
        self.assertNotIn('reviewed_scene',self.context(state))
        path=review_cache_path(self.root,'folder');path.parent.mkdir()
        atomic_json(path,{'clip':{'walk':dict(provenance=provenance,review=digest(evidence['visual_review']))}})
        self.assertIn('reviewed_scene',self.context(state))
        self.assertNotIn('reviewed_scene',self.context(state,source={**self.stamp,'size':2}))
        evidence['visual_review']['observation']='A newer review.'
        self.assertNotIn('reviewed_scene',self.context(state))
        evidence['visual_review']['observation']='Walking through a park.'
        state['decisions']['clip']['category_paths']=[]
        self.assertNotIn('reviewed_scene',self.context(state))

    def test_large_transcript_and_tag_catalogue_have_fixed_prompt_limits(self):
        state=deepcopy(self.state);state['decisions']['clip']['tag_sources']['local'] += [f'tag {i}' for i in range(300)]
        loader=TrackingContext(self.root,'folder',state);transcript=timing(self.stamp)
        transcript['lines']=[dict(start_ms=i*100,end_ms=(i+1)*100,text='word '*1000) for i in range(1000)]
        loader.speech.put('folder','clip',transcript)
        context=shot_context(loader.for_clip(self.entry,self.info['source']),dict(start_ms=0,end_ms=100000))
        self.assertEqual(len(context['tags']),60)
        self.assertEqual(context['tags'][0],'walking')
        self.assertEqual(len(context['original_speech']['lines']),6)
        self.assertTrue(context['original_speech']['excerpt_only'])
        self.assertLess(len(json.dumps(context)),4000)

    def test_sentence_across_cut_uses_only_original_words_in_the_shot(self):
        transcript=timing(self.stamp)
        transcript['lines']=[dict(start_ms=100,end_ms=1000,text='Hello. Goodbye.',words=transcript['words'])]
        context=dict(original_speech=dict(language='en',lines=transcript['lines']))
        scoped=shot_context(context,dict(start_ms=400,end_ms=1100))
        self.assertEqual(scoped['original_speech']['lines'],[dict(start_ms=700,end_ms=1000,text='Goodbye.')])

    def test_prefetch_and_timeline_share_context_without_library_scans(self):
        self.state['decisions']['clip']['category_evidence']={}
        self.save_pending()
        folders=Mock(root=self.root)
        folders.read.return_value=self.state
        folders.entry.return_value=(self.entry,Path(self.info['source']['path']))
        folders.clip_preset.return_value={}
        folders.plans=SimpleNamespace(read=lambda _:None,directory=lambda _:self.root/'timeline')
        seen=[]
        with patch('sam3d_funscript.folder_store.FolderStore',return_value=folders), \
             patch('sam3d_funscript.image_target.fingerprint',return_value=self.info['source']):
            manual,_=library_context(self.info,self.root,dict(folder='folder',clip='clip'))
        with patch('sam3d_funscript.queue_vision.source_info',return_value=self.info), \
             patch('sam3d_funscript.queue_vision.detect_cuts',return_value=dict(source_id='fixture',times_ms=[])), \
             patch('sam3d_funscript.queue_vision.CompletionSession'), \
             patch.object(CivitaiMetadata,'read',wraps=self.metadata.read) as metadata_read, \
             patch('sam3d_funscript.queue_vision.analyze_scene',side_effect=lambda i,r,p,c,*a,**kw:seen.append(c) or dict(cached=False)):
            prefetch_scenes(folders,'folder',[self.entry,self.entry],'normal',lambda:None,lambda _:None)
            metadata_read.assert_called_once()
        self.assertEqual(seen,[manual,manual]);folders.scan.assert_not_called()
        self.assertIn('provisional_scene',manual)

    def test_shot_cache_reuses_summary_and_invalidates_changed_evidence(self):
        context=self.context();samples=[dict(frame=0,at_ms=0,image=b'fixture')]
        region=dict(start_ms=0,end_ms=1000)
        raw=dict(scene='static',motion='static',single_shot=True,sample=0,signal='auto',target=None,reference=None,reason='No relative motion.')
        with patch('sam3d_funscript.image_scene.fingerprint',return_value=self.info['source']), \
             patch('sam3d_funscript.image_scene.sample_frames',return_value=samples), \
             patch('sam3d_funscript.image_scene.locate_scene',return_value=raw) as locate_mock:
            def run(c): return analyze_scene(self.info,region,self.root,c,{},check=lambda:None,progress=lambda _:None)
            self.assertFalse(run(context)['cached'])
            self.assertTrue(run(self.context())['cached'])
            changed=deepcopy(context);changed['reviewed_scene'][0]['observation']='Running through a park.'
            self.assertFalse(run(changed)['cached']);self.assertEqual(locate_mock.call_count,2)

    def test_prompts_treat_summary_as_hints_and_keep_explicit_target(self):
        self.state['decisions']['clip']['category_evidence']={}
        self.save_pending()
        context=shot_context(self.context(),dict(start_ms=0,end_ms=1000));samples=[dict(at_ms=0,image=b'fixture')]
        request=Mock(return_value=dict(choices=[dict(message=dict(content='{}'))]))
        locate(samples,context,'hand',{},lambda:None,lambda _:None,completion_request=request)
        payload=request.call_args.args[0]
        self.assertIn('explicit requested_target overrides',payload['messages'][0]['content'])
        data=json.loads(payload['messages'][1]['content'][0]['text'])
        self.assertEqual(data['requested_target'],'hand');self.assertIn('provisional_scene',data['context'])
        locate_scene(samples,context,{},lambda:None,lambda _:None,request=request)
        self.assertIn('visible evidence takes priority',request.call_args.args[0]['messages'][0]['content'])
        self.assertIn('not necessarily this shot',request.call_args.args[0]['messages'][0]['content'])
        self.assertIn('not a confirmed assignment',request.call_args.args[0]['messages'][0]['content'])


if __name__ == '__main__': unittest.main()
