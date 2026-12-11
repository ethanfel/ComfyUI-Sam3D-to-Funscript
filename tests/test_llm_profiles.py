import copy
import io
import json
import threading
import unittest
from unittest.mock import patch

from sam3d_funscript import vllm_client as client
from sam3d_funscript.foley import settings
from sam3d_funscript.llm_profiles import FABLE, QWEN4, TURBO, SAMPLING, request_body


class Backends:
    def __init__(self):
        self.calls = []
        self.states = {p['base_url']: dict(state='unloaded', model_loaded=False,
            process_running=False, inflight_requests=0, idle_offload_mode=mode,
            backend=backend, offload_releases_model_memory=True)
            for p, mode, backend in [(FABLE,'level2','vllm'),(TURBO,'stop','ninfer'),(QWEN4,'stop','vllm')]}
        self.started, self.finish = threading.Event(), threading.Event()
        self.block = False

    def request(self, url, payload=None, timeout=5):
        base = next(base for base in self.states if url.startswith(base.removesuffix('/v1')+'/'))
        state = self.states[base]
        self.calls.append((url, copy.deepcopy(payload)))
        if url.endswith('/load'):
            assert not any(s['model_loaded'] for key,s in self.states.items() if key != base)
            state.update(state='ready', model_loaded=True, process_running=True)
        if url.endswith('/unload'):
            assert not state['inflight_requests']
            stop = state['idle_offload_mode']=='stop'
            state.update(state='unloaded' if stop else 'offloaded', model_loaded=False, process_running=not stop)
        if url.endswith('/chat/completions'):
            assert state['model_loaded']
            if self.block:
                self.started.set()
                assert self.finish.wait(3)
            return dict(choices=[dict(message=dict(content='{"ok":true}'))])
        if url.endswith('/stop'): raise AssertionError('No NInfer-specific stop or vLLM sleep calls')
        return dict(state)


class ProfilesTests(unittest.TestCase):
    def setUp(self):
        self.server = Backends()
        self.addCleanup(patch.stopall)
        patch.object(client, 'request_json', self.server.request).start()
        patch.object(client, 'is_local', return_value=False).start()
        patch.object(client, 'shared_gpu_urls', return_value=()).start()
        patch.object(client, 'WARM_PROFILES', set()).start()
        self.payload = dict(messages=[dict(role='user', content='Describe a red circle.')],
            temperature=0, max_tokens=250, response_format={'type':'json_schema','json_schema':{
                'name':'shape','strict':True,'schema':{'type':'object','properties':{'ok':{'type':'boolean'}},'required':['ok'],'additionalProperties':False}}})

    def options(self, profile, **extra):
        return dict(base_url=profile['base_url'], llm_model=profile['llm_model'], fallback_enabled=False, **extra)

    def run_prompt(self, profile, **extra):
        return client.completion(self.options(profile, **extra), self.payload, lambda:None, lambda s:None)

    def test_defaults_still_fable_and_thinking_off(self):
        options = settings({})
        self.assertEqual((options['base_url'],options['llm_model']), (FABLE['base_url'],FABLE['llm_model']))
        self.assertFalse(options['enable_thinking'])

    def test_qwen4_tracking_uses_native_reasoning_and_releases_gpu(self):
        opts = self.options(TURBO, enable_thinking=True)
        with patch.object(client, 'worker_config', return_value={'tracking_vision_profile': QWEN4['id']}):
            options = client.tracking_options(opts)
        payload = {**self.payload, 'chat_template_kwargs': {'enable_thinking': False, 'other': 1}}
        with client.CompletionSession(options, lambda: None, lambda _: None) as send:
            send(payload)
            send(payload)
        calls = self.server.calls
        self.assertEqual(sum(u.endswith('/load') for u, _ in calls), 1)
        self.assertEqual(sum(u.endswith('/unload') for u, _ in calls), 1)
        body = next(b for u, b in calls if u.endswith('/chat/completions'))
        self.assertEqual(body['chat_template_kwargs'], {'reasoning_effort': 'off', 'other': 1})
        self.assertEqual(body['model'], QWEN4['llm_model'])
        self.assertEqual(body['max_tokens'], payload['max_tokens'])
        self.assertEqual(body['response_format'], payload['response_format'])
        self.assertFalse(self.server.states[QWEN4['base_url']]['process_running'])
        self.assertEqual(request_body(QWEN4['base_url'], QWEN4['llm_model'], payload,
                                      {'enable_thinking': True})['chat_template_kwargs']['reasoning_effort'], 'low')
        self.assertEqual(opts, self.options(TURBO, enable_thinking=True))

    def test_tracking_waits_for_a_concurrent_qwen_request_before_offload(self):
        state = self.server.states[QWEN4['base_url']]
        state.update(state='loading', process_running=True, inflight_requests=1)
        steps = iter([dict(state='ready', model_loaded=True), dict(inflight_requests=0)])
        def finish(_):
            self.assertFalse(any(u.endswith('/unload') for u, _ in self.server.calls))
            state.update(next(steps))
        with patch.object(client, 'is_local', side_effect=lambda url: url == QWEN4['base_url']), \
                patch.object(client.time, 'sleep', side_effect=finish):
            client.offload_local(self.options(QWEN4), lambda: None, lambda _: None)
        self.assertTrue(client.released(state))
        self.assertEqual(sum(u.endswith('/unload') for u, _ in self.server.calls), 1)

    def test_tracking_wait_can_be_cancelled_without_unloading_a_busy_model(self):
        state = self.server.states[QWEN4['base_url']]
        state.update(state='ready', model_loaded=True, process_running=True, inflight_requests=1)
        def stop():
            raise InterruptedError
        with self.assertRaises(InterruptedError):
            client.wait_for_tracking_idle(client.OnDemand(QWEN4['base_url'], stop, str), state, stop, str)
        self.assertTrue(state['model_loaded'])
        self.assertFalse(self.server.calls)

    def test_turbo_exact_identity_sampling_and_output_controls(self):
        original=copy.deepcopy(self.payload)
        self.run_prompt(TURBO)
        url, body = next((u,b) for u,b in self.server.calls if u.endswith('/chat/completions'))
        self.assertEqual(url, TURBO['base_url']+'/chat/completions')
        self.assertEqual(body['model'], TURBO['llm_model'])
        self.assertEqual({k:body[k] for k in SAMPLING}, SAMPLING)
        self.assertEqual(body['max_tokens'],250)
        self.assertEqual(body['response_format'],original['response_format'])
        self.assertEqual(body['messages'],original['messages'])
        self.assertEqual(body['chat_template_kwargs'], {'enable_thinking':False})
        self.assertEqual(self.payload,original)

    def test_fable_sampling_and_custom_settings_unchanged(self):
        self.run_prompt(FABLE)
        body = next(b for u,b in self.server.calls if u.endswith('/chat/completions'))
        self.assertEqual(body,{**self.payload,'model':FABLE['llm_model']})
        custom=settings({'base_url':'http://custom.test/v1','llm_model':'kept'})
        self.assertEqual(custom['llm_model'],'kept')
        self.assertEqual(request_body(TURBO['base_url'],'another-model',self.payload,{}),{**self.payload,'model':'another-model'})

    def test_thinking_toggle_applies_to_each_request_and_preserves_template_fields(self):
        self.payload['chat_template_kwargs']={'enable_thinking':False,'other':'keep'}
        for enabled in [True,False]:self.run_prompt(TURBO,enable_thinking=enabled)
        bodies=[b for u,b in self.server.calls if u.endswith('/chat/completions')]
        self.assertEqual([b['chat_template_kwargs'] for b in bodies],
            [{'enable_thinking':True,'other':'keep'},{'enable_thinking':False,'other':'keep'}])

    def test_sessions_keep_model_warm_and_switch_in_order(self):
        for _ in range(2):
            with client.CompletionSession(self.options(TURBO),lambda:None,lambda s:None) as send:
                send(self.payload);send(self.payload)
        self.assertEqual(sum(u.endswith('/load') for u,b in self.server.calls),1)
        self.assertFalse(any(u.endswith('/unload') for u,b in self.server.calls))
        self.run_prompt(FABLE)
        paths=[u for u,b in self.server.calls]
        self.assertLess(paths.index(TURBO['base_url'].removesuffix('/v1')+'/on-demand/unload'),
                        paths.index(FABLE['base_url'].removesuffix('/v1')+'/on-demand/load'))
        self.assertFalse(self.server.states[TURBO['base_url']]['process_running'])
        self.run_prompt(TURBO)
        self.assertFalse(self.server.states[FABLE['base_url']]['model_loaded'])

    def test_same_gpu_releases_comfy_before_load_and_keeps_prompt_backend_warm(self):
        with patch.object(client,'is_local',return_value=True), patch.object(client,'release_comfy') as release:
            self.run_prompt(TURBO);self.run_prompt(TURBO)
        release.assert_called_once()
        self.assertTrue(self.server.states[TURBO['base_url']]['model_loaded'])
        self.assertFalse(any(u.endswith('/unload') for u,b in self.server.calls))

    def test_outstanding_request_drains_before_other_profile_loads(self):
        self.server.block=True
        errors=[]
        def call(profile):
            try:self.run_prompt(profile)
            except BaseException as error:errors.append(error)
        first=threading.Thread(target=call,args=(TURBO,));first.start()
        self.assertTrue(self.server.started.wait(2))
        second=threading.Thread(target=call,args=(FABLE,));second.start()
        self.assertFalse(self.server.states[FABLE['base_url']]['model_loaded'])
        self.server.block=False;self.server.finish.set()
        first.join(3);second.join(3)
        self.assertFalse(first.is_alive() or second.is_alive());self.assertEqual(errors,[])

    def test_external_inflight_finishes_before_unload(self):
        self.run_prompt(TURBO)
        self.server.states[TURBO['base_url']]['inflight_requests']=1
        def finish(_):self.server.states[TURBO['base_url']]['inflight_requests']=0
        with patch.object(client.time,'sleep',finish):self.run_prompt(FABLE)
        self.assertFalse(self.server.states[TURBO['base_url']]['model_loaded'])

    def test_generation_releases_whichever_profile_is_warm(self):
        self.run_prompt(TURBO)
        client.offload_for_generation(self.options(FABLE),lambda:None,lambda s:None)
        self.assertFalse(any(s['model_loaded'] for s in self.server.states.values()))
        self.assertFalse(self.server.states[TURBO['base_url']]['process_running'])

    def test_unrelated_custom_workflow_does_not_require_main_profile_servers(self):
        client.offload_for_generation({'base_url':'http://custom.test/v1'},lambda:None,lambda s:None)
        self.assertEqual(self.server.calls,[])

    def test_generation_after_changing_to_custom_still_releases_previous_profile(self):
        self.run_prompt(TURBO)
        client.offload_for_generation({'base_url':'http://custom.test/v1'},lambda:None,lambda s:None)
        self.assertFalse(self.server.states[TURBO['base_url']]['model_loaded'])

    def test_research_receives_total_context_limit(self):
        owner=self
        class Research:
            def run(self,send,payload,check,progress):
                owner.assertEqual(send.context_window,262144)
                return send(payload)
        client.completion(self.options(TURBO),self.payload,lambda:None,lambda s:None,research=Research())

    def test_session_reacquires_after_another_session_switches(self):
        with client.CompletionSession(self.options(TURBO),lambda:None,lambda s:None) as send:
            send(self.payload);self.run_prompt(FABLE);send(self.payload)
        self.assertTrue(self.server.states[TURBO['base_url']]['model_loaded'])

    def test_images_tools_and_schema_pass_through(self):
        self.payload['messages'][0]['content']=[{'type':'text','text':'Describe this shape'},
            {'type':'image_url','image_url':{'url':'data:image/png;base64,neutral'}}]
        self.payload['tools']=[{'type':'function','function':{'name':'describe','parameters':{'type':'object'}}}]
        self.run_prompt(TURBO)
        body=next(b for u,b in self.server.calls if u.endswith('/chat/completions'))
        self.assertEqual(body['messages'],self.payload['messages'])
        self.assertEqual(body['tools'],self.payload['tools'])

    def test_stop_backend_error_uses_managed_unload(self):
        self.server.states[TURBO['base_url']].update(state='error',process_running=True)
        self.run_prompt(FABLE)
        self.assertTrue(any(u.endswith(':18000/on-demand/unload') for u,b in self.server.calls))


class StreamTests(unittest.TestCase):
    def test_comfy_base_exception_cancellation_waits_for_pending_request(self):
        class Interrupt(BaseException): pass
        started, finished = threading.Event(), threading.Event()
        def operation():
            started.set()
            finished.wait(2)
            return 'finished'
        def check():
            if started.is_set():
                finished.set()
                raise Interrupt()
        with self.assertRaises(Interrupt):client.wait_request(operation,check)
        self.assertTrue(finished.is_set())

    def test_text_reasoning_tools_usage_are_collected(self):
        chunks=[{'choices':[{'index':0,'delta':{'role':'assistant','reasoning_content':'A thought'}}]},
            {'choices':[{'index':0,'delta':{'content':'OK','tool_calls':[{'index':0,'id':'call1','type':'function','function':{'name':'shape','arguments':'{"'}}]}}]},
            {'choices':[{'index':0,'delta':{'tool_calls':[{'index':0,'function':{'arguments':'ok":true}'}}]},'finish_reason':'tool_calls'}]},
            {'choices':[],'usage':{'total_tokens':30}}]
        raw=''.join('data: '+json.dumps(c)+'\n\n' for c in chunks)+'data: [DONE]\n'
        result=client.read_stream(io.BytesIO(raw.encode()))
        message=result['choices'][0]['message']
        self.assertEqual(message['content'],'OK')
        self.assertEqual(message['reasoning_content'],'A thought')
        self.assertEqual(json.loads(message['tool_calls'][0]['function']['arguments']),{'ok':True})
        self.assertEqual(result['usage']['total_tokens'],30)

    def test_truncated_stream_fails_instead_of_saving_partial_output(self):
        with self.assertRaises(client.Unavailable):
            client.read_stream(io.BytesIO(b'data: {"choices":[{"index":0,"delta":{"content":"part"}}]}\n'))
