"""Prompt requests with an on-demand local fallback, inside ComfyUI's queue."""
import gc
import ipaddress
import json
import logging
import queue
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import ProxyHandler, Request, build_opener

FALLBACK_URL = 'http://127.0.0.1:8002/v1'
TRANSIENT = {408, 429, 500, 502, 503, 504}


class Unavailable(RuntimeError):
    pass


class HandoffError(RuntimeError):
    pass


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
    try: return ipaddress.ip_address(host).is_loopback
    except ValueError: return False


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
            return json.load(response)
    except HTTPError as error:
        detail = error.read(1500).decode('utf-8', errors='replace').strip()
        if detail: error.msg = f'{error.reason}: {detail}'
        raise


def wait_request(operation, check):
    # A cancelled load/request must finish before offload; never let a late wake
    # race the next ComfyUI job. The network operation has its own bounded timeout.
    result = queue.Queue(maxsize=1)
    def run():
        try: result.put((True, operation()))
        except Exception as error: result.put((False, error))
    check()
    threading.Thread(target=run, daemon=True, name='s3f-vllm').start()
    interrupted = None
    while True:
        if interrupted is None:
            try: check()
            except Exception as error: interrupted = error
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
        state = self.status()
        if state is None:
            if self.local: raise ValueError('Local vLLM needs its on-demand controller for GPU handoff.')
            return
        if state.get('inflight_requests') or state['state'] in {'loading', 'unloading', 'offloading', 'stopping', 'sleeping', 'waking'}:
            raise Unavailable('vLLM is busy with another request or model transition.')
        if state['state'] == 'ready' and state.get('model_loaded'):
            self.owned = True
            return
        if self.local:
            self.progress('Releasing ComfyUI models for local vLLM…')
            release_comfy()
        self.check()
        self.owned = True
        action = 'Waking' if state['state'] == 'offloaded' else 'Loading'
        self.progress(f'{action} local vLLM…' if self.local else 'Waking the main vLLM…')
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

    def release(self):
        if not self.owned: return
        deadline = time.monotonic() + 600
        try:
            while time.monotonic() < deadline:
                state = self.status()
                if state['state'] in {'offloaded', 'unloaded'} and not state.get('model_loaded'):
                    if state['idle_offload_mode'] != 'stop' or not state.get('process_running'):
                        return
                if not state.get('inflight_requests') and state['state'] in {'ready', 'error'}:
                    # /unload refuses active requests; /stop also cleans a failed engine.
                    path = '/stop' if state['state'] == 'error' else '/unload'
                    try: request_json(self.url + path, {}, timeout=max(1, deadline-time.monotonic()))
                    except HTTPError as error:
                        if error.code != 409: raise
                    continue
                time.sleep(.25)
            raise TimeoutError('vLLM did not finish offloading.')
        except Exception as error:
            raise HandoffError('vLLM GPU release could not be confirmed. Retry after the server finishes offloading.') from error


def _completion(url, payload, model, check, progress, timeout, research=None):
    controller = OnDemand(url, check, progress)
    context_window=None
    try:
        controller.acquire()
        if not model:
            data = wait_request(lambda: request_json(url + '/models', timeout=15), check)
            models = [item['id'] for item in data.get('data', []) if isinstance(item.get('id'), str)]
            if len(models) != 1: raise ValueError('Choose the local fallback model name; the server did not advertise exactly one model.')
            model = models[0]
            context_window=next((item.get('max_model_len') for item in data['data'] if item.get('id')==model),None)
        progress(('Local fallback' if controller.local else 'Main vLLM') + ' is writing the prompt…')
        def send(body):
            return wait_request(lambda: request_json(url + '/chat/completions', {**body, 'model': model}, timeout), check)
        if type(context_window) is int and context_window>0: send.context_window=context_window
        result = research.run(send, payload, check, progress) if research is not None else send(payload)
        if controller.owned: progress('Offloading vLLM before returning GPU memory…')
        return result
    finally:
        controller.release()


def completion(options, payload, check, progress, timeout=300, *, research=None):
    fallback = normalize_url(options.get('fallback_base_url', FALLBACK_URL))
    if options.get('force_local', False):
        check()
        progress('Always use local is enabled; using local vLLM…')
        return _completion(fallback, payload, options.get('fallback_model', ''), check, progress, timeout, research)
    primary = normalize_url(options['base_url'])
    try:
        return _completion(primary, payload, options['llm_model'], check, progress, timeout, research)
    except (HTTPError, URLError, TimeoutError, ConnectionError, Unavailable) as error:
        if isinstance(error, HTTPError) and error.code not in TRANSIENT: raise
        if options.get('fallback_enabled', True) is False or primary == fallback: raise
        check()
        reason = f'HTTP {error.code}' if isinstance(error, HTTPError) else 'busy' if isinstance(error, Unavailable) else 'unreachable or timed out'
        progress(f'Main vLLM unavailable ({reason}); switching to local fallback…')
        logging.info('[Sam3D-to-Funscript] Main vLLM unavailable (%s); using %s', reason, fallback)
    return _completion(fallback, payload, options.get('fallback_model', ''), check, progress, timeout, research)
