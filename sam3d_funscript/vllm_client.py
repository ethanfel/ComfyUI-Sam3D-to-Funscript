"""Prompt requests with an on-demand local fallback, inside ComfyUI's queue."""
import gc
from contextlib import contextmanager
import ipaddress
import json
import logging
from pathlib import Path
import queue
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import ProxyHandler, Request, build_opener
from .llm_profiles import FABLE, PROFILES, QWEN4, TURBO, profile_for, request_body

FALLBACK_URL = 'http://127.0.0.1:8002/v1'
TRANSIENT = {408, 429, 500, 502, 503, 504}
WORKER_CONFIG = Path(__file__).resolve().parent.parent/'motion-worker.json'
BACKEND_LOCK = threading.RLock()
WARM_PROFILES = set()


@contextmanager
def backend_guard(url, check):
    locked = profile_for(url) is not None
    if locked:
        while not BACKEND_LOCK.acquire(timeout=.1): check()
    try:
        check()
        yield
    finally:
        if locked: BACKEND_LOCK.release()


def worker_config():
    try: config = json.loads(WORKER_CONFIG.read_text())
    except FileNotFoundError: return {}
    except (OSError, ValueError) as error:
        raise ValueError('Could not read GPU sharing settings in motion-worker.json.') from error
    if not isinstance(config, dict): raise ValueError('motion-worker.json must contain an object.')
    return config


def tracking_options(options):
    profile_id = worker_config().get('tracking_vision_profile')
    if not profile_id: return options
    profile = next((p for p in PROFILES if p['id'] == profile_id), None)
    if profile is None: raise ValueError('Unknown tracking_vision_profile in motion-worker.json.')
    return {**options, 'base_url': profile['base_url'], 'llm_model': profile['llm_model'],
            'enable_thinking': False, 'force_local': False}


def shared_gpu_urls():
    values = worker_config().get('shared_gpu_vllm_urls', [])
    if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
        raise ValueError('shared_gpu_vllm_urls must be a list of API base URLs.')
    urls = {normalize_url(v) for v in values}
    # These two profiles share the main GPU, including through Docker's LAN URL.
    existing = {FABLE['base_url'], TURBO['base_url']}
    if urls.intersection(existing):
        urls.update(existing)
    return urls


class Unavailable(RuntimeError):
    pass


class HandoffError(RuntimeError):
    pass


def released(state):
    return (state['state'] in {'offloaded','unloaded'} and not state.get('model_loaded') and
            (state['idle_offload_mode'] != 'stop' or not state.get('process_running')))


def normalize_url(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 500:
        raise ValueError('Use a vLLM API base URL.')
    url = urlsplit(value.strip().rstrip('/'))
    if url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError('Use a vLLM API base URL without credentials or query parameters.')
    path = url.path.removesuffix('/chat/completions') or '/v1'
    return urlunsplit((url.scheme, url.netloc, path, '', ''))


def is_local(url):
    host = urlsplit(url).hostname
    if host == 'localhost': return True
    try:
        if ipaddress.ip_address(host).is_loopback: return True
    except ValueError: pass
    url = normalize_url(url)
    shared = shared_gpu_urls()
    return url in shared or (QWEN4['base_url'] in shared and profile_for(url) is not None)


def release_comfy():
    # /free is deferred until the queued node finishes, too late for this handoff.
    management = sys.modules.get('comfy.model_management')
    if management is not None:
        management.unload_all_models()
        gc.collect()
        management.soft_empty_cache(force=True)


def request_json(url, payload=None, timeout=5):
    request = Request(url, data=None if payload is None else json.dumps(payload).encode(),
                      headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=timeout) as response:
            if payload and payload.get('stream'):
                return read_stream(response)
            return json.load(response)
    except HTTPError as error:
        detail = error.read(1500).decode('utf-8', errors='replace').strip()
        if detail: error.msg = f'{error.reason}: {detail}'
        raise


def read_stream(response):
    """Collect OpenAI SSE chunks for callers using the existing completion API."""
    result, choices = {}, {}
    for line in response:
        line = line.decode('utf-8').strip()
        if not line.startswith('data:'): continue
        data = line[5:].strip()
        if data == '[DONE]': break
        event = json.loads(data)
        if 'error' in event: raise Unavailable(str(event['error']))
        result.update({k:v for k,v in event.items() if k not in {'choices','object'}})
        for chunk in event.get('choices', []):
            entry = choices.setdefault(chunk['index'], dict(index=chunk['index'], message={}, finish_reason=None))
            message = entry['message']
            for key, value in chunk.get('delta', {}).items():
                if key == 'tool_calls':
                    calls = message.setdefault('tool_calls', [])
                    for part in value:
                        index = part['index']
                        while len(calls) <= index: calls.append({'function':{}})
                        call = calls[index]
                        call.update({k:v for k,v in part.items() if k not in {'index','function'}})
                        for field, text in part.get('function', {}).items():
                            call['function'][field] = call['function'].get(field, '') + text
                elif isinstance(value, str): message[key] = message.get(key, '') + value
                elif value is not None: message[key] = value
            if chunk.get('finish_reason') is not None: entry['finish_reason'] = chunk['finish_reason']
    if not choices or any(c['finish_reason'] is None for c in choices.values()):
        raise Unavailable('Inference stream ended before a complete response arrived.')
    return {**result, 'object':'chat.completion', 'choices':[choices[i] for i in sorted(choices)]}


def wait_request(operation, check):
    # A cancelled load/request must finish before offload; never let a late wake
    # race the next ComfyUI job. The network operation has its own bounded timeout.
    result = queue.Queue(maxsize=1)
    def run():
        try: result.put((True, operation()))
        except BaseException as error: result.put((False, error))
    check()
    threading.Thread(target=run, daemon=True, name='s3f-vllm').start()
    interrupted = None
    while True:
        if interrupted is None:
            try: check()
            except BaseException as error: interrupted = error
        try:
            ok, value = result.get(timeout=.1)
            break
        except queue.Empty: pass
    if interrupted is not None: raise interrupted
    if not ok: raise value
    check()
    return value


class OnDemand:
    def __init__(self, url, check, progress):
        self.base_url = url
        self.profile = profile_for(url)
        self.url = url.removesuffix('/v1') + '/on-demand'
        self.local = is_local(url)
        self.check, self.progress = check, progress
        self.supported = False
        self.owned = False

    def status(self):
        try: state = request_json(self.url + '/status', timeout=5)
        except HTTPError as error:
            if error.code == 404 and not self.supported: return None
            raise
        if not isinstance(state, dict) or state.get('idle_offload_mode') not in {'level2', 'stop'} or 'state' not in state:
            raise ValueError('vLLM must use level2 offload or full-process stop for GPU sharing.')
        self.supported = True
        return state

    def acquire(self):
        self.check()
        if self.profile:
            for peer in PROFILES:
                if peer is self.profile: continue
                other = OnDemand(peer['base_url'], self.check, self.progress)
                try: state = other.status()
                except URLError as error:
                    if isinstance(error.reason, ConnectionRefusedError): continue
                    raise
                if state is None: raise HandoffError('The previous backend needs its on-demand controller before switching.')
                if released(state): continue
                self.progress('Waiting for '+peer['label']+' to release GPU memory…')
                other.owned = True
                wait_request(other.release, self.check)
        state = self.status()
        if state is None:
            if self.local: raise ValueError('Local vLLM needs its on-demand controller for GPU handoff.')
            return
        deadline = time.monotonic() + 600
        while state.get('inflight_requests') or state['state'] in {'loading', 'unloading', 'offloading', 'stopping', 'sleeping', 'waking'}:
            if not self.profile or time.monotonic() >= deadline:
                raise Unavailable('Inference backend is busy with another request or model transition.')
            self.check(); time.sleep(.25); state = self.status()
        if state['state'] == 'ready' and state.get('model_loaded'):
            self.owned = self.local and not self.profile
            if self.profile: WARM_PROFILES.add(self.base_url)
            return
        if self.local:
            self.progress('Releasing ComfyUI models for local vLLM…')
            release_comfy()
        self.check()
        # Named profiles stay warm until a backend switch or a generation
        # handoff. Existing custom/local fallback lease behavior is preserved.
        self.owned = self.local and not self.profile
        action = 'Waking' if state['state'] == 'offloaded' else 'Loading'
        label = self.profile['label'] if self.profile else 'local vLLM' if self.local else 'main vLLM'
        self.progress(f'{action} {label}…')
        deadline = time.monotonic() + 30
        while True:
            try:
                wait_request(lambda: request_json(self.url + '/load', {}, timeout=600), self.check)
                break
            except HTTPError as error:
                if error.code != 503 or not self.local: raise
                state = self.status()
                message = str(state.get('last_error') or '')
                if state['state'] not in {'offloaded', 'unloaded'} or 'MiB free but requires at least' not in message or time.monotonic() >= deadline:
                    raise
                self.progress('Waiting for ComfyUI GPU memory to finish releasing…')
                for _ in range(5): self.check(); time.sleep(.1)
        self.check()
        state = self.status()
        if state['state'] != 'ready' or not state.get('model_loaded'):
            raise Unavailable('vLLM did not become ready after loading.')
        if self.profile: WARM_PROFILES.add(self.base_url)

    def release(self):
        if not self.owned: return
        deadline = time.monotonic() + 600
        try:
            while time.monotonic() < deadline:
                state = self.status()
                if released(state):
                    WARM_PROFILES.discard(self.base_url)
                    return
                if not state.get('inflight_requests') and state['state'] in {'ready', 'error'}:
                    # /unload refuses active requests; /stop also cleans a failed engine.
                    path = '/stop' if state['state'] == 'error' and state.get('backend') != 'ninfer' else '/unload'
                    try: request_json(self.url + path, {}, timeout=max(1, deadline-time.monotonic()))
                    except HTTPError as error:
                        if error.code != 409: raise
                    continue
                time.sleep(.25)
            raise TimeoutError('vLLM did not finish offloading.')
        except Exception as error:
            raise HandoffError('vLLM GPU release could not be confirmed. Retry after the server finishes offloading.') from error


def _completion(url, payload, model, check, progress, timeout, research=None, options=None):
    with backend_guard(url, check):
        return _managed_completion(url, payload, model, check, progress, timeout, research, options or {})


def _managed_completion(url, payload, model, check, progress, timeout, research, options):
    controller = OnDemand(url, check, progress)
    context_window=(profile_for(url, model) or {}).get('context_limit')
    try:
        controller.acquire()
        if not model:
            data = wait_request(lambda: request_json(url + '/models', timeout=15), check)
            models = [item['id'] for item in data.get('data', []) if isinstance(item.get('id'), str)]
            if len(models) != 1: raise ValueError('Choose the local fallback model name; the server did not advertise exactly one model.')
            model = models[0]
            context_window=next((item.get('max_model_len') for item in data['data'] if item.get('id')==model),None)
        progress((controller.profile['label'] if controller.profile else 'Local fallback' if controller.local else 'Main vLLM') + ' is writing the prompt…')
        def send(body):
            request = request_body(url, model, body, options)
            return wait_request(lambda: request_json(url + '/chat/completions', request, timeout), check)
        if type(context_window) is int and context_window>0: send.context_window=context_window
        result = research.run(send, payload, check, progress) if research is not None else send(payload)
        if controller.owned: progress('Offloading vLLM before returning GPU memory…')
        return result
    finally:
        controller.release()


def wait_for_tracking_idle(controller, state, check, progress):
    """Another Qwen client can wake the model after the annotation lease ends."""
    deadline = time.monotonic() + 600
    announced = False
    while state.get('inflight_requests') or state['state'] in {
            'loading', 'unloading', 'offloading', 'stopping', 'sleeping', 'waking'}:
        check()
        if time.monotonic() >= deadline:
            raise Unavailable('Qwen4 is still busy after waiting for GPU handoff.')
        if not announced:
            progress('Waiting for active Qwen4 requests before GPU tracking…')
            announced = True
        time.sleep(.25)
        state = controller.status()
        if state is None:
            raise HandoffError('Qwen4 stopped reporting its GPU state.')
    return state


def offload_local(options, check, progress):
    """Return idle local vLLM memory before another queued GPU operation."""
    urls = dict.fromkeys([options.get('base_url', ''), options.get('fallback_base_url', FALLBACK_URL), *shared_gpu_urls()])
    if QWEN4['base_url'] in urls:
        urls.update(dict.fromkeys(p['base_url'] for p in PROFILES))
    for url in urls:
        if not url or not is_local(url): continue
        check()
        controller = OnDemand(normalize_url(url), check, progress)
        try: state = controller.status()
        except URLError as error:
            if isinstance(error.reason, ConnectionRefusedError): continue
            raise
        if state is None: continue
        if controller.profile is QWEN4:
            state = wait_for_tracking_idle(controller, state, check, progress)
        if state.get('inflight_requests') or state['state'] not in {'ready','error','offloaded','unloaded'}:
            raise Unavailable('Local vLLM is busy. Retry speech extraction when it finishes, or choose CPU.')
        if released(state): continue
        progress('Offloading local vLLM for speech extraction…')
        controller.owned = True
        wait_request(controller.release, check)


def offload_for_generation(options, check, progress):
    """End the warm prompt phase before loading image/video generation models."""
    # Includes the previously selected profile, even if the UI has since changed.
    with backend_guard(TURBO['base_url'], check):
        urls = [options.get('base_url',''), *shared_gpu_urls()]
        use_profiles = WARM_PROFILES or any(profile_for(url) for url in urls)
        for profile in PROFILES if use_profiles else ():
            controller = OnDemand(profile['base_url'], check, progress)
            try: state = controller.status()
            except URLError as error:
                if isinstance(error.reason, ConnectionRefusedError): continue
                raise
            if state is None: raise HandoffError('Cannot confirm inference backend release before generation.')
            controller.owned = True
            progress('Releasing '+profile['label']+' before generation…')
            wait_request(controller.release, check)
        offload_local(options, check, progress)


def completion(options, payload, check, progress, timeout=300, *, research=None):
    fallback = normalize_url(options.get('fallback_base_url', FALLBACK_URL))
    if options.get('force_local', False):
        check()
        progress('Always use local is enabled; using local vLLM…')
        return _completion(fallback, payload, options.get('fallback_model', ''), check, progress, timeout, research, options)
    primary = normalize_url(options['base_url'])
    try:
        return _completion(primary, payload, options['llm_model'], check, progress, timeout, research, options)
    except (HTTPError, URLError, TimeoutError, ConnectionError, Unavailable) as error:
        if isinstance(error, HTTPError) and error.code not in TRANSIENT: raise
        if options.get('fallback_enabled', True) is False or primary == fallback: raise
        check()
        reason = f'HTTP {error.code}' if isinstance(error, HTTPError) else 'busy' if isinstance(error, Unavailable) else 'unreachable or timed out'
        progress(f'Main vLLM unavailable ({reason}); switching to local fallback…')
        logging.info('[Sam3D-to-Funscript] Main vLLM unavailable (%s); using %s', reason, fallback)
    return _completion(fallback, payload, options.get('fallback_model', ''), check, progress, timeout, research, options)


class CompletionSession:
    """Several independent prompts during one GPU lease; close before inference.

    Acquisition is lazy: an entirely cached batch never wakes a model. Prompts
    remain separate, so more shots do not consume a shared context window.
    """
    def __init__(self, options, check, progress, timeout=300):
        self.options, self.check, self.progress, self.timeout = options, check, progress, timeout
        self.fallback = normalize_url(options.get('fallback_base_url', FALLBACK_URL))
        self.using_fallback = bool(options.get('force_local'))
        self.url = self.fallback if self.using_fallback else normalize_url(options['base_url'])
        self.controller = None
        self.model = None

    def __enter__(self):
        return self

    def __exit__(self, *error):
        self.close()

    def close(self):
        controller, self.controller = self.controller, None
        self.model = None
        if controller is not None:
            if controller.profile is QWEN4 and controller.supported:
                # Tracking sessions end at the boundary before the GPU tracker runs.
                with backend_guard(self.url, lambda: None):
                    controller.owned = True
                    controller.release()
                return
            if controller.owned: self.progress('Offloading vLLM after scene analysis…')
            controller.release()

    def send(self, payload):
        with backend_guard(self.url, self.check):
            return self._send(payload)

    def _send(self, payload):
        self.check()
        if self.controller is not None and profile_for(self.url):
            # Another session may have switched backends between these prompts.
            self.controller.acquire()
        if self.controller is None:
            self.controller = OnDemand(self.url, self.check, self.progress)
            self.controller.acquire()
            self.model = self.options.get('fallback_model', '') if self.using_fallback else self.options['llm_model']
            if not self.model:
                data = wait_request(lambda: request_json(self.url+'/models', timeout=15), self.check)
                models = [item['id'] for item in data.get('data', []) if isinstance(item.get('id'), str)]
                if len(models) != 1: raise ValueError('Choose the vision model name; the server did not advertise exactly one model.')
                self.model = models[0]
        body = request_body(self.url, self.model, payload, self.options)
        return wait_request(lambda: request_json(self.url+'/chat/completions', body, self.timeout), self.check)

    def __call__(self, payload):
        try:
            return self.send(payload)
        except (HTTPError, URLError, TimeoutError, ConnectionError, Unavailable) as error:
            self.close()
            if (self.url == self.fallback or not self.options.get('fallback_enabled', True) or
                    isinstance(error, HTTPError) and error.code not in TRANSIENT):
                raise
            self.check()
            self.progress('Main vLLM unavailable; using local vLLM for the remaining scenes…')
            self.url = self.fallback
            self.using_fallback = True
            try: return self.send(payload)
            except BaseException:
                self.close()
                raise
        except BaseException:
            self.close()
            raise
