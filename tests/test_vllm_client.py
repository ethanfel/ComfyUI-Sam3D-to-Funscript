import copy
import io
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from sam3d_funscript import vllm_client as client
from sam3d_funscript.foley import settings
from sam3d_funscript.variants import settings as variant_settings

MAIN = 'http://main.test/v1'
LOCAL = client.FALLBACK_URL


class Server:
    def __init__(self):
        self.states = {MAIN: self.state('offloaded', 'level2'), LOCAL: self.state('unloaded', 'stop')}
        self.calls = []
        self.failures = {}

    @staticmethod
    def state(state, mode):
        return dict(state=state, idle_offload_mode=mode, model_loaded=state == 'ready',
                    process_running=state != 'unloaded', inflight_requests=0)

    def request(self, url, payload=None, timeout=5):
        self.calls.append((url, copy.deepcopy(payload)))
        if url in self.failures: raise self.failures[url]
        base = LOCAL if url.startswith(LOCAL.removesuffix('/v1')) else MAIN
        state = self.states[base]
        if url.endswith('/status'): return copy.deepcopy(state)
        if url.endswith('/load'):
            state.update(state='ready', model_loaded=True, process_running=True)
            return dict(state)
        if url.endswith('/unload') or url.endswith('/stop'):
            state.update(state='unloaded' if state['idle_offload_mode'] == 'stop' else 'offloaded',
                         model_loaded=False, process_running=state['idle_offload_mode'] != 'stop')
            return dict(state)
        if url.endswith('/models'): return {'data': [{'id': 'local-vision'}]}
        if url.endswith('/chat/completions'): return {'choices': [{'message': {'content': 'neutral response'}}]}
        raise AssertionError(url)


class VLLMTests(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.options = settings({'base_url': MAIN})
        self.payload = {'model': 'main-vision', 'messages': [{'role': 'user', 'content': 'Neutral test'}]}
        self.progress = []
        self.addCleanup(patch.stopall)
        patch.object(client, 'request_json', side_effect=self.server.request).start()
        self.unload = patch.object(client, 'release_comfy').start()

    def call(self, check=lambda: None):
        return client.completion(self.options, self.payload, check, self.progress.append)

    def paths(self): return [url for url, _ in self.server.calls]

    def test_scene_batch_wakes_once_preserves_level2_and_releases_after_all_requests(self):
        self.options['force_local']=True
        self.server.states[LOCAL]=self.server.state('offloaded','level2')
        with client.CompletionSession(self.options,lambda:None,self.progress.append) as send:
            for _ in range(3):send(self.payload)
            self.assertEqual(self.server.states[LOCAL]['state'],'ready')
            self.assertFalse(any(p.endswith('/unload') for p in self.paths()))
        self.assertEqual(sum(p.endswith('/load') for p in self.paths()),1)
        self.assertEqual(sum(p.endswith('/unload') for p in self.paths()),1)
        self.assertEqual(self.paths().count(LOCAL+'/chat/completions'),3)
        self.assertEqual(self.paths().count(LOCAL+'/models'),1)
        self.assertEqual(self.server.states[LOCAL]['state'],'offloaded')
        self.assertFalse(any(p.endswith('/stop') for p in self.paths()))
        self.unload.assert_called_once()

    def test_scene_batch_cached_empty_and_cancellation_release(self):
        with client.CompletionSession(self.options,lambda:None,self.progress.append): pass
        self.assertEqual(self.server.calls,[])
        class Cancelled(Exception): pass
        def check():
            if any(p.endswith('/chat/completions') for p in self.paths()):raise Cancelled()
        with self.assertRaises(Cancelled),client.CompletionSession(self.options,check,self.progress.append) as send:
            send(self.payload)
        self.assertEqual(self.server.states[MAIN]['state'],'ready')
        self.assertFalse(any(p.endswith(('/unload','/stop')) for p in self.paths()))

    def test_scene_batch_busy_primary_switches_once_and_keeps_local_for_batch(self):
        self.server.states[MAIN]['inflight_requests']=1
        with client.CompletionSession(self.options,lambda:None,self.progress.append) as send:
            send(self.payload);send(self.payload)
        self.assertEqual(sum(p==MAIN.removesuffix('/v1')+'/on-demand/status' for p in self.paths()),1)
        self.assertEqual(self.paths().count(LOCAL+'/chat/completions'),2)
        self.assertFalse(any(p==MAIN.removesuffix('/v1')+'/on-demand/unload' for p in self.paths()))

    def test_main_success_never_touches_local_gpu(self):
        self.call()
        self.assertFalse(any(url.startswith('http://127.') for url in self.paths()))
        self.unload.assert_not_called()
        self.assertEqual(self.server.states[MAIN]['state'], 'ready')
        self.assertFalse(any(p.endswith(('/unload','/stop')) for p in self.paths()))

    def test_main_stays_warm_across_scene_tracking_and_review_batches(self):
        for _ in range(3):
            with client.CompletionSession(self.options,lambda:None,self.progress.append) as send:
                send(self.payload)
            self.assertEqual(self.server.states[MAIN]['state'],'ready')
        self.assertEqual(sum(p.endswith('/load') for p in self.paths()),1)
        self.assertFalse(any(p.endswith(('/unload','/stop')) for p in self.paths()))
        self.unload.assert_not_called()
        self.assertFalse(any('Offloading' in message for message in self.progress))

    def test_ready_main_stays_loaded_on_request_failure(self):
        self.server.states[MAIN]=self.server.state('ready','level2')
        self.server.failures[MAIN+'/chat/completions']=HTTPError('',500,'busy',{},None)
        self.call()
        self.assertEqual(self.server.states[MAIN]['state'],'ready')
        self.assertEqual(self.server.states[LOCAL]['state'],'unloaded')
        self.assertFalse(any(p.startswith('http://main.') and p.endswith(('/load','/unload','/stop')) for p in self.paths()))

    def test_speech_handoff_offloads_idle_local_without_stopping_level2(self):
        self.server.states[LOCAL]=self.server.state('ready','level2')
        client.offload_local(self.options,lambda:None,self.progress.append)
        self.assertEqual(self.server.states[LOCAL]['state'],'offloaded')
        self.assertTrue(self.server.states[LOCAL]['process_running'])
        self.assertTrue(all(url.startswith('http://127.') for url in self.paths()))
        self.assertEqual(self.paths().count('http://127.0.0.1:8002/on-demand/unload'),1)
        self.assertFalse(any(url.endswith('/load') or url.endswith('/stop') for url in self.paths()))

    def test_speech_handoff_refuses_busy_local_and_ignores_absent_controller(self):
        self.server.states[LOCAL]=self.server.state('ready','level2')
        self.server.states[LOCAL]['inflight_requests']=1
        with self.assertRaises(client.Unavailable):client.offload_local(self.options,lambda:None,self.progress.append)
        self.assertFalse(any(url.endswith('/unload') for url in self.paths()))
        url='http://127.0.0.1:8002/on-demand/status'
        for error in [URLError(ConnectionRefusedError()),HTTPError(url,404,'No controller',{},None)]:
            self.server.failures[url]=error
            client.offload_local(self.options,lambda:None,self.progress.append)
        self.assertFalse(any(url.endswith('/unload') for url in self.paths()))

    def test_research_conversation_uses_one_load_offload_cycle(self):
        owner=self
        class Research:
            def run(self,send,payload,check,progress):
                first=send({**payload,'tools':[]})
                owner.assertEqual(owner.server.states[LOCAL]['state'],'ready')
                owner.assertFalse(any(url.endswith('/unload') for url in owner.paths()))
                return send(payload)
        self.options['force_local']=True
        client.completion(self.options,self.payload,lambda:None,self.progress.append,research=Research())
        self.assertEqual(self.paths().count('http://127.0.0.1:8002/on-demand/load'),1)
        self.assertEqual(self.paths().count('http://127.0.0.1:8002/on-demand/unload'),1)
        self.assertEqual(self.paths().count(LOCAL+'/chat/completions'),2)
        self.assertEqual(self.server.states[LOCAL]['state'],'unloaded')

    def test_cancelled_research_still_releases_gpu(self):
        class Research:
            def run(self,send,payload,check,progress):
                send(payload)
                raise InterruptedError('Research stopped')
        self.options['force_local']=True
        with self.assertRaises(InterruptedError):
            client.completion(self.options,self.payload,lambda:None,self.progress.append,research=Research())
        self.assertEqual(self.server.states[LOCAL]['state'],'unloaded')

    def test_discovered_context_limit_and_retry_share_level2_load_offload_cycle(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from sam3d_funscript.foley_community import CommunityResearch
        self.options['force_local']=True
        self.server.states[LOCAL]=self.server.state('offloaded','level2')
        requests=[]
        def request(url,*args,**kwargs):
            result=self.server.request(url,*args,**kwargs)
            if url.endswith('/models'): result['data'][0]['max_model_len']=32768
            if url.endswith('/chat/completions'):
                requests.append(args[0])
                if len(requests)==2:
                    raise HTTPError('',400,"This model's maximum context length is 32768 tokens. "
                        'Your prompt contains at least 30969 input tokens.',{},None)
            return result
        client.request_json.side_effect=request
        with TemporaryDirectory() as directory:
            research=CommunityResearch('http://unused.test',Path(directory),'a'*32)
            original=research.run
            def run(send,*args):
                self.assertEqual(send.context_window,32768)
                return original(send,*args)
            research.run=run
            client.completion(self.options,{**self.payload,'max_tokens':1800},lambda:None,
                self.progress.append,research=research)
        self.assertEqual(len(requests),3)
        self.assertEqual(requests[-1]['max_tokens'],1543)
        self.assertEqual(self.paths().count('http://127.0.0.1:8002/on-demand/load'),1)
        self.assertEqual(self.paths().count('http://127.0.0.1:8002/on-demand/unload'),1)
        self.assertEqual(self.server.states[LOCAL]['state'],'offloaded')
        self.assertTrue(self.server.states[LOCAL]['process_running'])
        self.assertFalse(any(url.endswith('/stop') for url in self.paths()))

    def test_research_is_restarted_on_fallback_with_original_payload(self):
        owner=self;seen=[]
        class Research:
            def run(self,send,payload,check,progress):
                seen.append(copy.deepcopy(payload))
                return send(payload)
        self.server.failures[MAIN+'/chat/completions']=HTTPError('',503,'busy',{},None)
        client.completion(self.options,self.payload,lambda:None,self.progress.append,research=Research())
        self.assertEqual(seen,[self.payload,self.payload])
        self.assertEqual(self.server.states[MAIN]['state'],'ready')
        self.assertEqual(self.server.states[LOCAL]['state'],'unloaded')

    def test_force_local_skips_healthy_main_even_when_automatic_fallback_is_off(self):
        self.options.update(force_local=True, fallback_enabled=False)
        self.server.states[MAIN] = self.server.state('ready', 'level2')
        self.call()
        self.assertTrue(all(url.startswith('http://127.') for url in self.paths()))
        self.assertIn(LOCAL + '/models', self.paths())
        self.assertIn(LOCAL + '/chat/completions', self.paths())
        self.unload.assert_called_once()
        self.assertEqual(self.server.states[MAIN]['state'], 'ready')
        self.assertEqual(self.server.states[LOCAL]['state'], 'unloaded')
        self.assertTrue(any('Always use local' in message for message in self.progress))

    def test_forced_local_failure_does_not_contact_main(self):
        self.options['force_local'] = True
        self.server.failures[LOCAL + '/chat/completions'] = HTTPError('', 503, 'local failure', {}, None)
        with self.assertRaises(HTTPError): self.call()
        self.assertTrue(all(url.startswith('http://127.') for url in self.paths()))
        self.assertEqual(self.server.states[LOCAL]['state'], 'unloaded')

    def test_local_level2_transitions_are_not_claimed_or_interrupted(self):
        self.options['force_local'] = True
        for transition in ('sleeping', 'waking'):
            with self.subTest(state=transition):
                self.server.calls.clear()
                self.server.states[LOCAL] = self.server.state(transition, 'level2')
                with self.assertRaises(client.Unavailable):
                    self.call()
                self.assertEqual(self.paths(), ['http://127.0.0.1:8002/on-demand/status'])
                self.assertEqual(self.server.states[LOCAL]['state'], transition)
        self.unload.assert_not_called()

    def test_local_level2_requests_preserve_sleep_mode_including_completion_failure(self):
        self.options['force_local'] = True
        self.server.states[LOCAL] = self.server.state('offloaded', 'level2')
        self.call()
        self.server.failures[LOCAL + '/chat/completions'] = HTTPError('', 500, 'failure', {}, None)
        with self.assertRaises(HTTPError):
            self.call()
        self.assertEqual(self.server.states[LOCAL]['state'], 'offloaded')
        self.assertTrue(self.server.states[LOCAL]['process_running'])
        self.assertEqual(self.paths().count('http://127.0.0.1:8002/on-demand/unload'), 2)
        self.assertFalse(any(url.endswith('/stop') for url in self.paths()))
        self.assertEqual(self.progress.count('Waking local vLLM…'), 2)

    def test_busy_main_is_not_loaded_or_offloaded_and_local_model_is_discovered(self):
        self.server.states[MAIN].update(state='ready', model_loaded=True, inflight_requests=1)
        original = copy.deepcopy(self.payload)
        self.call()
        self.assertEqual([url for url in self.paths() if url.startswith('http://main.')], ['http://main.test/on-demand/status'])
        self.unload.assert_called_once()
        sent = next(data for url, data in self.server.calls if url == LOCAL + '/chat/completions')
        self.assertEqual(sent['model'], 'local-vision')
        self.assertEqual(sent['messages'], self.payload['messages'])
        self.assertEqual(self.payload, original)
        self.assertEqual(self.server.states[LOCAL]['state'], 'unloaded')
        self.assertFalse(self.server.states[LOCAL]['process_running'])
        self.assertTrue(any('switching to local' in message for message in self.progress))

    def test_main_vram_refusal_falls_back_without_releasing_comfy_on_remote(self):
        self.server.failures['http://main.test/on-demand/load'] = HTTPError('', 503, 'GPU busy', {}, None)
        order = []
        self.unload.side_effect = lambda: order.append(len(self.server.calls))
        self.call()
        self.assertLess(self.paths().index('http://main.test/on-demand/load'), order[0])
        self.assertLess(order[0], self.paths().index('http://127.0.0.1:8002/on-demand/load') + 1)

    def test_unreachable_main_and_explicit_fallback_model(self):
        self.server.failures['http://main.test/on-demand/status'] = URLError('connection refused')
        self.options['fallback_model'] = 'chosen-local'
        self.call()
        self.assertNotIn(LOCAL + '/models', self.paths())
        self.assertEqual(next(data['model'] for url, data in self.server.calls if url == LOCAL + '/chat/completions'), 'chosen-local')

    def test_disabled_fallback_and_authentication_errors_do_not_switch(self):
        self.options['fallback_enabled'] = False
        self.server.failures['http://main.test/on-demand/status'] = URLError('down')
        with self.assertRaises(URLError): self.call()
        self.options['fallback_enabled'] = True
        self.server.failures['http://main.test/on-demand/status'] = HTTPError('', 401, 'unauthorized', {}, None)
        with self.assertRaises(HTTPError): self.call()
        self.assertFalse(any(url.startswith('http://127.') for url in self.paths()))
        self.unload.assert_not_called()

    def test_ordinary_remote_endpoint_still_works(self):
        self.server.failures['http://main.test/on-demand/status'] = HTTPError('', 404, 'not found', {}, None)
        self.call()
        self.assertIn(MAIN + '/chat/completions', self.paths())
        self.assertNotIn('http://main.test/on-demand/unload', self.paths())

    def test_request_error_still_releases_local_gpu(self):
        self.server.states[MAIN]['inflight_requests'] = 1
        self.server.failures[LOCAL + '/chat/completions'] = HTTPError('', 400, 'bad request', {}, None)
        with self.assertRaises(HTTPError): self.call()
        self.assertEqual(self.server.states[LOCAL]['state'], 'unloaded')

    def test_failed_handoff_is_not_hidden_by_fallback(self):
        self.options['force_local']=True
        self.server.failures['http://127.0.0.1:8002/on-demand/unload'] = HTTPError('', 500, 'cannot offload', {}, None)
        with self.assertRaises(client.HandoffError): self.call()
        self.assertFalse(any(url.startswith('http://main.') for url in self.paths()))

    def test_cancelled_load_finishes_then_releases_before_returning(self):
        self.server.states[MAIN]['inflight_requests'] = 1
        started, cancelled = threading.Event(), threading.Event()
        original = self.server.request
        def request(url, *args, **kwargs):
            if url.endswith('/load'):
                started.set()
                self.assertTrue(cancelled.wait(3))
            return original(url, *args, **kwargs)
        client.request_json.side_effect = request
        def check():
            if started.is_set():
                cancelled.set()
                raise InterruptedError('Cancelled')
        with self.assertRaises(InterruptedError): self.call(check)
        self.assertEqual(self.server.states[LOCAL]['state'], 'unloaded')
        self.assertNotIn(LOCAL + '/chat/completions', self.paths())

    def test_already_loaded_local_server_is_reused_then_stopped(self):
        self.options['base_url'] = LOCAL
        self.server.states[LOCAL] = self.server.state('ready', 'stop')
        self.call()
        self.unload.assert_not_called()
        self.assertFalse(any(url.endswith('/load') for url in self.paths()))
        self.assertEqual(self.server.states[LOCAL]['state'], 'unloaded')

    def test_settings_are_shared_by_foley_and_variants(self):
        for validate in [settings, variant_settings]:
            value = validate({'fallback_base_url': 'http://127.0.0.1:8002/'})
            self.assertTrue(value['fallback_enabled'])
            self.assertFalse(value['force_local'])
            self.assertTrue(validate({'force_local': True})['force_local'])
            self.assertEqual(value['fallback_base_url'], LOCAL)
            self.assertEqual(value['fallback_model'], '')
            self.assertFalse(validate({'fallback_enabled': False})['fallback_enabled'])
            for invalid in ['false', 1, None]:
                with self.assertRaises(ValueError): validate({'fallback_enabled': invalid})
                with self.assertRaises(ValueError): validate({'force_local': invalid})
            with self.assertRaises(ValueError): validate({'fallback_base_url': 'http://user:secret@localhost/'})

    def test_error_details_are_preserved_without_changing_http_status(self):
        patch.stopall()
        error = HTTPError(MAIN, 400, 'Bad Request', {}, io.BytesIO(b'{"error":"Image inputs are disabled"}'))
        with patch.object(client, 'build_opener') as opener:
            opener.return_value.open.side_effect = error
            with self.assertRaises(HTTPError) as caught: client.request_json(MAIN)
        self.assertEqual(caught.exception.code, 400)
        self.assertIn('Image inputs are disabled', str(caught.exception))


if __name__ == '__main__': unittest.main()
