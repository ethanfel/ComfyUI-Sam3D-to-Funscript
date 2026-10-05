import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from sam3d_funscript.foley_examples import clip_context, rank_examples
from sam3d_funscript.foley_civitai import CivitaiExamples


def example(index, tags, score=0, model='model'):
    return dict(id=f'community:{model}:{index}',tags=tags,ranking={'score':score},
                model={'name':model,'base_model':'MiniMax H3','sha256':model},media={'type':'video'},
                provenance={'image_id':str(index)},prompt_excerpt='A person walks on wood.')


class RankingTests(unittest.TestCase):
    def test_scene_match_beats_popularity_and_duplicates_and_source_are_excluded(self):
        items=[example(1,['wood floor','walking']),example(2,['blue eyes'],9999),
               example(1,['walking'],model='second'),example(3,['walking','wood floor'],9000)]
        ranked=rank_examples(items,['walking','wood floor','blue eyes'],['walking'],exclude_id='3')
        self.assertEqual([i['provenance']['image_id'] for i in ranked],['1','2'])
        self.assertEqual(ranked[0]['relevance']['matched_tags'],['walking','wood floor'])

    def test_model_diversity_missing_tags_and_family_filter(self):
        items=[example(i,['walking'],100-i) for i in range(10)]
        items += [example(11,['walking'],1,'other'),example(12,[],0,'third')]
        items += [{**example(13,['walking']), 'model':{'base_model':'Wan'}}]
        ranked=rank_examples(items,['walking'],limit=12)
        self.assertEqual(ranked[2]['model']['name'],'other')
        missing=next(i for i in ranked if i['id'].endswith(':12'))
        self.assertFalse(missing['relevance']['tags_available'])
        self.assertFalse(any(i['id'].endswith(':13') for i in ranked))

    def test_snapshot_keeps_user_exclusions_and_known_civitai_ids(self):
        state={'decisions':{'clip':{'tag_sources':{'local':['walking','blue eyes']},'tag_excluded':['blue eyes']}}}
        with patch('sam3d_funscript.civitai_metadata.CivitaiMetadata.read',return_value={
                '123':{'site':'civitai.red','tags':[{'id':5,'name':'walking'},{'id':6,'name':'blue eyes'}]}}):
            context=clip_context(Path('/tmp'),state,{'id':'clip'},Path('sample_civitai_123_original.mp4'))
        self.assertEqual(context['tags'],['walking']);self.assertEqual(context['civitai_tags'],[{'id':'5','name':'walking'}])
        self.assertEqual(context['civitai_id'],'123');self.assertEqual(context['site'],'civitai.red')


class CivitaiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.provider=CivitaiExamples(Path(self.temp.name),{'civitai_tags':[{'id':5,'name':'walking'}]})
        self.provider.library.token=lambda:'test-secret-never-in-results'
        self.raw=dict(id=42,type='video',baseModel='MiniMax H3',tags=[{'id':5,'name':'walking'}],
                      stats={'likeCount':4,'heartCount':2},meta={'prompt':'A person walks. overall_soundscape: Soft footfalls.'})

    def test_search_requests_original_metadata_h3_tags_and_get_uses_returned_id_only(self):
        with patch('sam3d_funscript.foley_civitai.fetch_json',return_value={'items':[self.raw],'metadata':{'nextCursor':'next'}}) as http:
            result=self.provider.search(['walking'],'',lambda:None)
        args=http.call_args.args;query=parse_qs(urlsplit(args[0]).query)
        self.assertEqual(args[1],'test-secret-never-in-results')
        self.assertEqual(query['tags'],['5']);self.assertEqual(query['baseModels'],['MiniMax H3'])
        self.assertEqual(query['withMeta'],['true']);self.assertEqual(query['flatMeta'],['true'])
        self.assertEqual(result['items'][0]['ranking']['score'],6)
        self.assertNotIn('test-secret',json.dumps(result))
        self.assertEqual(self.provider.get('civitai:42')['prompt'],self.raw['meta']['prompt'])
        with self.assertRaises(ValueError):self.provider.get('civitai:999')
        with self.assertRaises(ValueError):self.provider.search(['walking'],'https://evil.test',lambda:None)

    def test_name_resolution_and_missing_tags_never_become_an_unfiltered_feed(self):
        responses=[{'result':{'data':{'json':{'items':[{'id':9,'name':'wood floor'}]}}}},
                   {'items':[self.raw],'metadata':{}}]
        with patch('sam3d_funscript.foley_civitai.fetch_json',side_effect=responses) as http:
            self.provider.search(['wood floor'],'',lambda:None)
        self.assertIn('tags=9',http.call_args.args[0])
        with patch('sam3d_funscript.foley_civitai.fetch_json',return_value={'result':{'data':{'json':{'items':[]}}}}) as http:
            value=self.provider.search(['unknown tag'],'',lambda:None)
        self.assertEqual(value['items'],[]);self.assertEqual(value['unresolved_tags'],['unknown tag'])
        self.assertEqual(http.call_count,1)

    def test_non_h3_and_missing_prompts_are_not_fabricated_as_examples(self):
        with patch('sam3d_funscript.foley_civitai.fetch_json',return_value={'items':[
                {**self.raw,'baseModel':'Wan'},{**self.raw,'meta':{}},self.raw]}):
            result=self.provider.search(['walking'],'',lambda:None)
        self.assertEqual(len(result['items']),1)

    def test_temporary_failure_retries_once_and_cancellation_interrupts_retry(self):
        error=ValueError('Service busy');error.__cause__=HTTPError('',503,'busy',{'Retry-After':'0'},None)
        with patch('sam3d_funscript.foley_civitai.fetch_json',side_effect=[error,{'items':[self.raw]}]) as http:
            result=self.provider.search(['walking'],'',lambda:None)
        self.assertEqual(len(result['items']),1);self.assertEqual(http.call_count,2)
        def cancelled():raise InterruptedError('cancelled')
        with patch('sam3d_funscript.foley_civitai.fetch_json') as http:
            with self.assertRaises(InterruptedError):self.provider.search(['walking'],'',cancelled)
        http.assert_not_called()


if __name__=='__main__':unittest.main()
