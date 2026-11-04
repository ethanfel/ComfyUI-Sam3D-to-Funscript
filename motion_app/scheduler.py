"""Main-first dispatch to independent ComfyUI queues, with restart recovery."""
import asyncio
import json
import logging
import time
from pathlib import Path

import aiohttp

from .jobs import ACTIVE, TERMINAL

log = logging.getLogger(__name__)


class WorkerHTTPError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Scheduler:
    def __init__(self, jobs, workers, prepare, collect, task_directory):
        self.jobs, self.workers = jobs, workers
        self.prepare, self.collect, self.task_directory = prepare, collect, Path(task_directory)
        self.status = {}
        self.tasks = {}
        self.http = None
        self.loop = None
        self.closed = False
        self.progress = None

    async def request(self, worker, path, payload=None, timeout=15):
        async with self.http.request('POST' if payload is not None else 'GET', worker['url'].rstrip('/')+path,
                                     json=payload, timeout=aiohttp.ClientTimeout(total=timeout)) as response:
            if response.status >= 400:
                message = (await response.text())[:2000]
                raise WorkerHTTPError(response.status, f"{worker['name']}: HTTP {response.status}: {message}")
            return json.loads(await response.text()) if response.content_type == 'application/json' else {}

    async def health(self, worker):
        try:
            queue, info = await asyncio.gather(self.request(worker, '/queue', timeout=5),
                                               self.request(worker, '/s3f-worker/info', timeout=5))
            if info.get('protocol') != 1:
                raise ValueError('Update the Motion Workspace worker node pack.')
            busy = bool(queue['queue_running'] or queue['queue_pending'])
            return {'online': True, 'busy': busy, 'queue': queue, 'info': info, 'checked': time.time()}
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError) as error:
            return {'online': False, 'busy': False, 'error': str(error), 'checked': time.time()}

    async def start(self):
        self.http = aiohttp.ClientSession()
        # Preparation has not submitted anything. Safe to rebuild its snapshot.
        for job in self.jobs.list(active=True):
            if job['status'] == 'preparing':
                self.jobs.update(job['id'], status='queued', worker=None, progress='Resuming preparation.')
        self.loop = asyncio.create_task(self.run())

    async def close(self):
        self.closed = True
        if self.loop:
            self.loop.cancel()
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*([self.loop] if self.loop else []), *tasks, return_exceptions=True)
        if self.http:
            await self.http.close()

    async def run(self):
        while not self.closed:
            try:
                states = await asyncio.gather(*(self.health(worker) for worker in self.workers))
                self.status = {worker['id']: state for worker, state in zip(self.workers, states)}
                active = self.jobs.list(active=True)
                for job in active:
                    if job['status'] in ACTIVE and job['id'] not in self.tasks:
                        worker = next((w for w in self.workers if w['id'] == job['worker']), None)
                        if worker:
                            self.launch(self.monitor(worker, job), job['id'])
                if not self.jobs.setting('paused', False):
                    for job in active:
                        if job['status'] != 'queued':
                            continue
                        for worker in self.workers:
                            state = self.status[worker['id']]
                            if not state['online'] or state['busy']:
                                continue
                            if job['payload'].get('worker') and job['payload']['worker'] != worker['id']:
                                continue
                            graph = job['payload'].get('graph', {})
                            if any(node.get('class_type') in worker.get('exclude_nodes', []) for node in graph.values()):
                                continue
                            claimed = self.jobs.claim(job['id'], worker['id'])
                            if claimed:
                                state['busy'] = True
                                self.launch(self.dispatch(worker, claimed), job['id'])
                                break
                await asyncio.sleep(2)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception('Scheduler cycle failed')
                await asyncio.sleep(3)

    def launch(self, operation, identifier):
        task = asyncio.create_task(operation)
        self.tasks[identifier] = task
        def finished(done):
            self.tasks.pop(identifier, None)
            if not done.cancelled() and done.exception():
                log.error('Job %s: %s', identifier, done.exception())
        task.add_done_callback(finished)

    async def dispatch(self, worker, job):
        try:
            await asyncio.to_thread(self.prepare, job, self.status[worker['id']]['info'])
            if self.jobs.get(job['id'])['cancel_requested']:
                self.jobs.update(job['id'], status='cancelled', progress='Cancelled before submission.')
                return
            # Recheck after snapshot preparation. External ComfyUI users may
            # have queued work in the meantime; leave this job waiting.
            queue = await self.request(worker, '/queue')
            if queue['queue_running'] or queue['queue_pending']:
                self.jobs.update(job['id'], status='queued', worker=None, progress='Worker became busy; waiting for another slot.')
                return
            graph = {'1': {'class_type': 'S3F_WorkspaceTask', 'inputs': {
                'task_directory': str(self.task_directory / job['id']), 'task_id': job['id']}}}
            self.jobs.update(job['id'], status='submitting', progress=f"Submitting to {worker['name']}…")
            try:
                reply = await self.request(worker, '/prompt', {'prompt': graph, 'prompt_id': job['prompt_id'],
                    'client_id': 'motion-workspace', 'extra_data': {'motion_workspace_job': job['id']}}, timeout=30)
            except (aiohttp.ClientError, asyncio.TimeoutError, json.JSONDecodeError, WorkerHTTPError) as error:
                if isinstance(error, WorkerHTTPError) and error.status < 500:
                    raise
                # The server may already own the prompt. Its ID was persisted
                # before sending, so reconnect instead of submitting a duplicate.
                self.jobs.update(job['id'], progress='Submission reply lost; checking the existing prompt.')
                await self.monitor(worker, self.jobs.get(job['id']))
                return
            if reply.get('prompt_id') != job['prompt_id']:
                self.jobs.update(job['id'], status='unknown', error='The worker did not confirm the assigned prompt ID. Check its queue before retrying.')
                return
            self.jobs.update(job['id'], status='running', progress=f"Processing on {worker['name']}…")
            await self.monitor(worker, self.jobs.get(job['id']))
        except asyncio.CancelledError:
            raise
        except Exception as error:
            log.exception('Could not start workspace task %s', job['id'])
            self.jobs.update(job['id'], status='failed', error=str(error), progress='Processing could not start.')

    async def monitor(self, worker, job):
        missing = 0
        last_progress = 0
        while not self.closed:
            current = self.jobs.get(job['id'])
            if current['status'] in TERMINAL:
                return
            receipt = self.task_directory / job['id'] / 'receipt.json'
            if receipt.is_file():
                value = await asyncio.to_thread(lambda: json.loads(receipt.read_text()))
                if value.get('task_id') != job['id']:
                    self.jobs.update(job['id'], status='failed', error='Worker receipt belongs to a different job.')
                    return
                self.jobs.update(job['id'], status='collecting', progress='Saving worker results…')
                try:
                    result = await asyncio.to_thread(self.collect, job, value)
                    error = value.get('error') or result.get('error')
                    self.jobs.update(job['id'], status=('cancelled' if current['cancel_requested'] else 'failed') if error else 'conflict' if result.get('conflicts') else 'complete', error=error, result=result,
                                     progress='Results ready for review.' if not result.get('conflicts') else 'Results kept; newer edits require review.')
                except Exception as error:
                    self.jobs.update(job['id'], status='conflict', error=str(error), progress='Worker results kept; could not apply them safely.')
                return
            try:
                history, queue = await asyncio.gather(self.request(worker, '/history/'+job['prompt_id']), self.request(worker, '/queue'))
                record = history.get(job['prompt_id'])
                running = any(item[1] == job['prompt_id'] for item in queue['queue_running'])
                pending = any(item[1] == job['prompt_id'] for item in queue['queue_pending'])
                if current['cancel_requested']:
                    if pending:
                        await self.request(worker, '/queue', {'delete': [job['prompt_id']]})
                    if running:
                        await self.request(worker, '/interrupt', {'prompt_id': job['prompt_id']})
                    if not running and not receipt.is_file():
                        self.jobs.update(job['id'], status='cancelled', progress='Cancelled.')
                        return
                if record:
                    errors = [message for kind, message in record.get('status', {}).get('messages', []) if kind in ('execution_error', 'execution_interrupted')]
                    if errors:
                        self.jobs.update(job['id'], status='failed', error=str(errors[-1].get('exception_message', errors[-1])))
                        return
                if running and self.progress and time.monotonic()-last_progress > 15:
                    last_progress = time.monotonic()
                    try:
                        detail = await asyncio.to_thread(self.progress, job)
                        if detail:
                            self.jobs.update(job['id'], progress=detail)
                    except Exception:
                        log.exception('Progress snapshot delayed for %s', job['id'])
                if running or pending:
                    missing = 0
                    if job['kind'] != 'graph' or current['status'] != 'running' or not running:
                        self.jobs.update(job['id'], status='running', progress=f"{'Processing' if running else 'Queued'} on {worker['name']}…", error=None)
                else:
                    missing += 1
                    if missing >= 5:
                        self.jobs.update(job['id'], status='unknown', error='The prompt is absent from the worker queue and has no result receipt. It was not resubmitted automatically.')
                        return
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as error:
                self.jobs.update(job['id'], progress=f"Waiting to reconnect to {worker['name']}…", error=str(error))
            await asyncio.sleep(2)
