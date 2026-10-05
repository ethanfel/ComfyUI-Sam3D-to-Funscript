import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from urllib.error import HTTPError, URLError

from sam3d_funscript.foley import settings
from sam3d_funscript.foley_community import CommunityResearch, manager_url
from sam3d_funscript.foley_media import prompt_instructions, conditioning_prompt


def call(name, args, key='call_1'):
    return {'id':key,'type':'function','function':{'name':name,'arguments':json.dumps(args)}}


def answer(calls=None):
    return {'choices':[{'message':{'role':'assistant','content':None if calls else json.dumps({'prompt':'A quiet room.'}),
                                 **({'tool_calls':calls} if calls else {})}}]}


class CommunityTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.research=CommunityResearch('http://manager.test:8189',self.root,'a'*32)
        self.payload={'messages':[{'role':'system','content':prompt_instructions('voice')},
                                  {'role':'user','content':'A person walks on a wooden floor. Say Hello at 1.2 seconds.'}],
                      'response_format':{'type':'json_object'},'max_tokens':1800}
        self.original=copy.deepcopy(self.payload);self.sent=[];self.progress=[];self.requests=[]
        self.example={'id':'community:floor:1','source':'community',
            'model':{'name':'H3 movement','base_model':'MiniMax H3','sha256':'b'*64},
            'media':{'type':'video'},'provenance':{'creator':'Example author','source_url':'https://civitai.com/images/1'},
            'prompt':('integrated_multimodal_description: A person crosses the room. '+('Visual detail. '*70)
                      +'\noverall_soundscape: Shoes tap against wood with a short room echo.\nnon_diegetic_music: N/A')}
        self.addCleanup(patch.stopall)
        self.http=patch('sam3d_funscript.foley_community.request_json',side_effect=self.manager).start()

    def manager(self, base, operation, body):
        self.requests.append((base,operation,copy.deepcopy(body)))
        if operation=='search':
            return {'success':True,'items':[{**self.example,'prompt_excerpt':self.example['prompt'][:800]}], 'next_offset':None}
        if operation=='get': return {'success':True,'example':copy.deepcopy(self.example)}
        raise AssertionError(operation)

    def run_research(self, responses, check=lambda:None):
        responses=iter(responses)
        def send(payload):
            self.sent.append(copy.deepcopy(payload))
            result=next(responses)
            if isinstance(result,Exception):raise result
            return result
        return self.research.run(send,self.payload,check,self.progress.append)

    def tool_results(self):
        request=next(request for request in reversed(self.sent) if 'tools' in request)
        return [json.loads(m['content']) for m in request['messages'] if m['role']=='tool']

    def test_full_prompts_are_retrieved_after_search_and_final_schema_has_no_tools(self):
        self.run_research([answer([call('community_search',{'query':'footsteps wood'})]),
            answer([call('community_get',{'id':self.example['id']})]),answer(),answer()])
        self.assertEqual(self.payload,self.original)
        self.assertNotIn('response_format',self.sent[0]);self.assertEqual(self.sent[0]['tool_choice']['function']['name'],'community_search')
        final=self.sent[-1];self.assertNotIn('tools',final);self.assertEqual(final['response_format'],self.payload['response_format'])
        evidence=self.tool_results()
        self.assertFalse(any(m['role'] in ('tool','assistant') for m in final['messages']))
        self.assertIn('Shoes tap',json.dumps(final['messages']))
        self.assertNotIn('Shoes tap',evidence[0]['items'][0]['prompt_excerpt'])
        self.assertEqual(evidence[1]['prompt'],self.example['prompt']);self.assertFalse(evidence[1]['audio_verified'])
        body=self.requests[0][2]
        self.assertEqual(body['base_model'],'MiniMax H3');self.assertEqual(body['media_type'],'video')
        self.assertFalse(body['include_hidden']);self.assertTrue(body['has_prompt'])
        report=json.loads(self.research.path.read_text())
        self.assertEqual(report['sources'][0]['prompt'],self.example['prompt'])
        self.assertEqual(report['status'],'examples');self.assertNotIn('prompt',self.research.summary()['sources'][0])

    def test_untrusted_tool_arguments_cannot_expand_access_or_fetch_unknown_examples(self):
        bad=[call('community_get',{'id':'not-searched'}),call('community_search',{'query':'wood','include_hidden':True}),
             call('community_inspect',{'id':'anything','allow_remote':True}),call('community_search',{'query':'wood','url':'http://elsewhere'})]
        self.run_research([answer(bad),answer(),answer()])
        self.http.assert_not_called();self.assertEqual(self.research.report['status'],'no_examples')
        self.assertTrue(all('error' in result for result in self.tool_results()))

    def test_duplicate_posts_under_multiple_loras_do_not_fill_search_results(self):
        self.http.side_effect=None
        self.http.return_value={'items':[self.example,{**self.example,'id':'community:other-lora:1'}]}
        self.run_research([answer([call('community_search',{'query':'wood'})]),answer(),answer()])
        response=self.tool_results()[0]
        self.assertEqual(len(response['items']),1)

    def test_manager_offline_continues_with_final_prompt_without_claiming_evidence(self):
        self.http.side_effect=URLError('offline')
        self.run_research([answer([call('community_search',{'query':'footsteps'})]),answer()])
        self.assertEqual(len(self.sent),2);self.assertNotIn('tools',self.sent[-1])
        self.assertEqual(self.research.report['status'],'unavailable');self.assertEqual(self.research.report['sources'],[])

    def test_no_matching_examples_and_unsupported_tools_still_produce_a_prompt(self):
        self.http.return_value={'success':True,'items':[]};self.http.side_effect=None
        self.run_research([answer([call('community_search',{'query':'wood'})]),answer(),answer()])
        self.assertEqual(self.research.report['status'],'no_examples')
        self.sent.clear()
        self.run_research([HTTPError('',400,'tool parser missing',{},io.BytesIO()),answer()])
        self.assertEqual(self.research.report['status'],'unavailable')
        self.assertIn('does not support',self.research.report['note']);self.assertNotIn('tools',self.sent[-1])

    def test_cancel_during_research_prevents_final_prompt_and_audit_write(self):
        stopped=False
        def manager(*args):
            nonlocal stopped
            stopped=True
            return {'items':[]}
        def check():
            if stopped:raise InterruptedError('stopped')
        self.http.side_effect=manager
        with self.assertRaises(InterruptedError):self.run_research([answer([call('community_search',{'query':'wood'})])],check)
        self.assertEqual(len(self.sent),1);self.assertFalse(self.research.path.exists())

    def test_research_budget_and_duplicate_gets_are_bounded(self):
        self.run_research([answer([call('community_search',{'query':'wood'})]),
            answer([call('community_get',{'id':self.example['id']},'get1'),call('community_get',{'id':self.example['id']},'get2')]),
            answer([call('community_search',{'query':'wood'},str(i)) for i in range(17)]),answer()])
        self.assertEqual(sum(op=='get' for _,op,_ in self.requests),1)
        self.assertEqual(len(self.sent),4);self.assertNotIn('tools',self.sent[-1])
        self.assertEqual(sum(op=='search' for _,op,_ in self.requests),6)

    def test_tag_search_spans_loras_keeps_ranking_and_prefers_relevant_scene(self):
        self.research.context={'tags':['walking','wood floor','blue eyes']}
        quiet={**self.example,'tags':[{'name':'walking'},{'name':'wood_floor'}],
               'ranking':{'score':2,'method':'likes_plus_hearts'}}
        unrelated={**self.example,'id':'community:other:2','tags':['blue eyes'],'ranking':{'score':10000},
                   'provenance':{'source_url':'https://civitai.com/images/2'}}
        self.http.side_effect=None;self.http.return_value={'items':[unrelated,quiet],'next_offset':60}
        self.run_research([answer([call('community_search',{'tags':['walking','wood floor']})]),answer(),answer()])
        evidence=self.tool_results()[0]
        self.assertEqual(evidence['items'][0]['id'],quiet['id'])
        self.assertEqual(evidence['items'][0]['ranking']['score'],2)
        self.assertEqual(evidence['items'][0]['relevance']['focus_matches'],['walking','wood floor'])
        self.assertEqual([args[0][2]['tags'] for args in self.http.call_args_list],[['walking'],['wood floor']])
        for args in self.http.call_args_list:
            self.assertNotIn('model_query',args[0][2]);self.assertEqual(args[0][2]['limit'],60)
        self.assertIn('blue eyes',self.sent[0]['messages'][-1]['content'])

    def test_civitai_can_supply_full_prompt_when_manager_is_offline(self):
        self.http.side_effect=URLError('offline')
        provider=MagicMock();self.research.civitai=provider
        example={**self.example,'id':'civitai:1','source':'civitai','tags':['walking'],'ranking':{'score':10}}
        provider.search.return_value={'items':[example],'next_cursor':None}
        provider.get.return_value=example
        self.run_research([answer([call('community_search',{'tags':['walking']})]),
            answer([call('civitai_search',{'tags':['walking']})]),answer([call('civitai_get',{'id':'civitai:1'})]),answer(),answer()])
        self.assertEqual(self.research.report['status'],'examples')
        self.assertEqual(self.research.report['sources'][0]['prompt'],example['prompt'])
        self.assertIn('civitai_search',[t['function']['name'] for t in self.sent[0]['tools']])
        self.assertEqual(self.http.call_count,1)

    def test_same_post_from_civitai_and_manager_only_counts_once(self):
        provider=MagicMock();self.research.civitai=provider
        example={**self.example,'id':'civitai:1','source':'civitai'}
        provider.search.return_value={'items':[example],'next_cursor':None};provider.get.return_value=example
        self.run_research([answer([call('community_search',{'query':'wood'})]),
            answer([call('community_get',{'id':self.example['id']})]),
            answer([call('civitai_search',{'tags':['wood floor']})]),
            answer([call('civitai_get',{'id':'civitai:1'})]),answer(),answer()])
        self.assertEqual(len(self.research.report['sources']),1)
        evidence=self.tool_results()
        self.assertEqual(evidence[-1]['already_read'],self.example['id'])

    def test_up_to_eight_distinct_full_prompts_and_failed_civitai_keeps_local_research(self):
        examples=[{**self.example,'id':f'community:model{i}:{i}',
                   'model':{**self.example['model'],'sha256':str(i)*64},
                   'provenance':{'image_id':str(i)}} for i in range(1,10)]
        self.http.side_effect=lambda base,op,body: ({'items':examples} if op=='search' else
            {'example':next(e for e in examples if e['id']==body['id'])})
        self.research.civitai=MagicMock();self.research.civitai.search.side_effect=URLError('busy')
        self.run_research([answer([call('civitai_search',{'tags':['walking']})]),
            answer([call('community_search',{'query':'wood'})]),
            answer([call('community_get',{'id':e['id']},str(i)) for i,e in enumerate(examples)]),answer(),answer()])
        self.assertEqual(self.research.report['status'],'examples')
        self.assertEqual(len(self.research.report['sources']),8)

    @staticmethod
    def overflow(inputs=30969,limit=32768):
        message=(f'This model\'s maximum context length is {limit} tokens. However, you requested 1800 output tokens '
                 f'and your prompt contains at least {inputs} input tokens, for a total of at least {inputs+1800} tokens.')
        return HTTPError('',400,'Bad Request: '+json.dumps({'error':{'message':message,'param':'input_tokens'}}),{},None)

    def test_reported_overflow_during_research_builds_a_fresh_final_request(self):
        self.run_research([answer([call('community_search',{'tags':['walking']})]),
            answer([call('community_get',{'id':self.example['id']})]),self.overflow(),answer()])
        final=self.sent[-1]
        self.assertEqual(final['messages'][:len(self.payload['messages'])],self.payload['messages'])
        self.assertFalse(any(m['role']=='tool' for m in final['messages']))
        self.assertNotIn('prompt_excerpt',json.dumps(final))  # This short example fits in full.
        self.assertIn('Shoes tap',json.dumps(final))
        self.assertEqual(final['max_tokens'],1800)
        self.assertEqual(self.research.report['status'],'examples')
        self.assertTrue(self.research.report['context_compacted'])
        self.assertNotIn('does not support',self.research.report['note'])

    def test_final_overflow_retries_with_smaller_evidence_and_keeps_source_images_and_words(self):
        self.payload['messages'][1]['content']=[{'type':'text','text':'Exact words: Yes. At 1.23 seconds.'},
            {'type':'image_url','image_url':{'url':'data:image/jpeg;base64,UNCHANGED'}}]
        self.example['prompt']='integrated_multimodal_description: '+('A room. '*2200)+'\noverall_soundscape: Shoes tap on wood.'
        self.run_research([answer([call('community_search',{'query':'wood'})]),
            answer([call('community_get',{'id':self.example['id']})]),answer(),self.overflow(),answer()])
        rejected,retry=self.sent[-2:]
        self.assertLess(len(json.dumps(retry)),len(json.dumps(rejected)))
        self.assertIn('Shoes tap on wood',json.dumps(retry))
        for request in (rejected,retry):
            self.assertEqual(request['messages'][:2],self.payload['messages'])
            self.assertEqual(request['max_tokens'],1800)
            self.assertNotIn('tools',request)
        self.assertEqual(self.research.report['sources'][0]['prompt'],self.example['prompt'])

    def test_input_usage_reserves_output_and_prevents_more_research_near_limit(self):
        first=answer([call('community_search',{'query':'wood'})]);first['usage']={'prompt_tokens':30000}
        self.run_research([first,answer()])
        self.assertEqual(len(self.sent),2)
        self.assertNotIn('tools',self.sent[-1]);self.assertEqual(self.sent[-1]['max_tokens'],1800)

    def test_source_alone_near_limit_uses_measured_output_room_without_truncating_source(self):
        self.run_research([answer(),self.overflow(),answer()])
        self.assertEqual(len(self.sent),3)
        self.assertEqual(self.sent[-1]['max_tokens'],1543)
        self.assertEqual(self.sent[-1]['messages'][:2],self.payload['messages'])
        self.assertEqual(self.sent[-1]['messages'],self.sent[-2]['messages'])

    def test_source_alone_over_limit_fails_clearly_without_truncating_or_looping(self):
        with self.assertRaisesRegex(ValueError,'instructions alone exceed'):
            self.run_research([answer(),self.overflow(inputs=32400)])
        self.assertEqual(len(self.sent),2)
        self.assertEqual(self.payload,self.original)
        self.assertFalse(self.research.path.exists())

    def test_unrelated_400_is_not_relabelled_or_retried(self):
        error=HTTPError('',400,'Bad Request: image inputs are disabled',{},io.BytesIO())
        with self.assertRaises(HTTPError) as caught:self.run_research([error])
        self.assertIs(caught.exception,error)
        self.assertEqual(len(self.sent),1);self.assertFalse(self.research.path.exists())

    def test_overflow_retry_obeys_cancellation(self):
        count=0
        def send(payload):
            nonlocal count
            count+=1
            if count==1:return answer()
            raise self.overflow()
        def check():
            if count>=2:raise InterruptedError('cancelled')
        with self.assertRaises(InterruptedError):self.research.run(send,self.payload,check,self.progress.append)
        self.assertEqual(count,2);self.assertFalse(self.research.path.exists())

    def test_urls_and_remembered_settings_are_validated(self):
        self.assertTrue(settings({})['community_examples'])
        value=settings({'community_examples':False,'lora_manager_url':'http://manager:8189/'})
        self.assertFalse(value['community_examples']);self.assertEqual(value['lora_manager_url'],'http://manager:8189')
        for url in ['file:///tmp','http://user:password@manager','http://manager?key=value','http://manager\n/x']:
            with self.assertRaises(ValueError):manager_url(url)
        with self.assertRaises(ValueError):settings({'community_examples':'yes'})

    def test_soundscape_guidance_uses_concrete_sounds_and_preserves_exact_dialogue(self):
        for mode in ('foley','voice','inner_voice'):
            system=prompt_instructions(mode)
            self.assertIn('Do not use the word Foley',system)
            self.assertIn('never changes the exact words',system)
            self.assertIn('not overall_soundscape',system)
            self.assertIn('texture, rhythm, distance',system)
        prompt='integrated_multimodal_description: (S1) says: <d>[English]Mr. Foley is here.</d>\noverall_soundscape: A door creaks.'
        self.assertIn(prompt,conditioning_prompt({'prompt':prompt,'mode':'voice'},0,2))


if __name__=='__main__':unittest.main()
