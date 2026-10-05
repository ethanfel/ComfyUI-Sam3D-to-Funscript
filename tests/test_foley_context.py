import copy
import io
import json
import unittest
from urllib.error import HTTPError

from sam3d_funscript.foley_context import (ResearchBudget, context_error, encoded, final_messages,
                                         fit_history, size)


class ContextTests(unittest.TestCase):
    def test_long_unicode_examples_keep_soundscape_and_full_originals_stay_unchanged(self):
        prompt='integrated_multimodal_description: '+('風の強い海岸。'*2000)+'\noverall_soundscape: Waves break against rocks.\nnon_diegetic_music: N/A'
        example={'id':'1','prompt':prompt,'tags':['coast'],'ranking':{'score':10}}
        examples=[{**example,'id':str(i)} for i in range(8)]
        payload={'messages':[{'role':'system','content':'Write audio.'},{'role':'user','content':[
            {'type':'text','text':'Keep my words: Bonjour. At 1.5 s.'},
            {'type':'image_url','image_url':{'url':'data:image/jpeg;base64,'+'a'*100000}}]}]}
        original=copy.deepcopy(payload)
        messages=final_messages(payload,examples,12000)
        self.assertEqual(messages[:2],payload['messages']);self.assertEqual(payload,original)
        self.assertLessEqual(size(messages[2:]),13000)
        self.assertIn('Waves break against rocks',encoded(messages[2:]))
        self.assertIn('prompt_truncated',encoded(messages[2:]))
        self.assertEqual(examples[0]['prompt'],prompt)

    def test_history_discards_whole_old_tool_batches_and_keeps_latest_ids(self):
        prefix=[{'role':'system','content':'Fixed instructions.'},{'role':'user','content':'Fixed clip.'}]
        messages=copy.deepcopy(prefix)
        for index in range(6):
            messages.append({'role':'assistant','content':'Repeated reasoning. '*100,
                'tool_calls':[{'id':str(index),'type':'function','function':{'name':'community_search','arguments':'{}'}}]})
            messages.append({'role':'tool','tool_call_id':str(index),'content':encoded({'items':[
                {'id':str(i),'prompt_excerpt':'Visual detail. '*200,'tags':['walking'],'ranking':{'score':3}}
                for i in range(12)]})})
        result=fit_history(messages,2,12000)
        self.assertEqual(result[:2],prefix);self.assertLessEqual(size(result[2:]),12000)
        self.assertEqual(result[2]['tool_calls'][0]['id'],'5')
        self.assertEqual(result[3]['tool_call_id'],'5')
        self.assertEqual(len(json.loads(result[3]['content'])['items']),12)
        self.assertEqual(len(messages),14)  # Input history is not modified.

    def test_too_large_parallel_batch_finishes_instead_of_orphaning_tool_messages(self):
        messages=[{'role':'system','content':'Fixed.'},{'role':'assistant','content':None,'tool_calls':[
            {'id':'1','type':'function','function':{'name':'community_get','arguments':'x'*5000}}]},
            {'role':'tool','tool_call_id':'1','content':'{}'}]
        self.assertIsNone(fit_history(messages,1,1000))

    def test_error_details_and_server_limit_are_used_without_swallowing_other_errors(self):
        body=b'{"error":{"message":"The maximum context length is 32768 tokens. Your prompt contains at least 30969 input tokens."}}'
        error=HTTPError('',400,'Bad Request',{},io.BytesIO(body))
        self.assertEqual(context_error(error),{'limit':32768,'input_tokens':30969})
        error=HTTPError('',400,'Bad Request',{},io.BytesIO(b'{"error":"Unsupported image type"}'))
        self.assertIsNone(context_error(error));self.assertIn('Unsupported image type',str(error))
        self.assertIsNone(context_error(HTTPError('',503,'busy',{},None)))

    def test_advertised_model_window_and_measured_image_usage_reserve_output(self):
        def send(body):pass
        send.context_window=16384
        budget=ResearchBudget(send,{'max_tokens':1800})
        budget.observe_base({'usage':{'prompt_tokens':12000}})
        self.assertEqual(budget.history_bytes,1560)
        self.assertEqual(budget.evidence_bytes,1560)


if __name__=='__main__':unittest.main()
