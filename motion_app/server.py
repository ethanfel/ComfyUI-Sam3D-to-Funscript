"""CPU-only web host for Motion Workspace's existing editors and library."""
import asyncio
import json
import logging
import os
from pathlib import Path
from types import SimpleNamespace
import uuid

from aiohttp import web

from .jobs import Jobs, TERMINAL
from .plugin import module
from .scheduler import Scheduler
from .snapshots import Snapshots
from .review import Review

STATIC = Path(__file__).parent/'static'


class QueueView:
    def __init__(self, jobs):
        self.jobs = jobs

    def get_current_queue(self):
        rows = self.jobs.list(active=True)
        return ([self.item(row) for row in rows if row['status'] != 'queued'],
                [self.item(row) for row in rows if row['status'] == 'queued'])

    @staticmethod
    def item(row):
        return [0, row['prompt_id'], row['payload'].get('graph', {}), {}, []]

    def delete_queue_item(self, predicate):
        for row in self.jobs.list(active=True):
            if predicate(self.item(row)):
                self.jobs.cancel(row['id'])


class Host:
    def __init__(self, config):
        self.config = config
        self.root = Path(config['output'])/'sam3d_funscript'
        self.routes = web.RouteTableDef()
        self.jobs = Jobs(Path(config['data'])/'jobs.sqlite3')
        self.prompt_queue = QueueView(self.jobs)
        self.snapshots = Snapshots(self.root, self.root/'workspace_tasks')
        self.scheduler = Scheduler(self.jobs, config['workers'], self.snapshots.prepare, self.snapshots.collect, self.snapshots.tasks)
        self.folders = self.snapshots.folders
        self.scheduler.progress = self.snapshots.progress
        self.review = Review(self)

    async def submit_graph(self, graph, prompt_id):
        node = next(iter(graph.values()))
        inputs = node['inputs']
        folder, clip = inputs['folder'], inputs.get('clip')
        return self.jobs.add('graph', 'folder:'+folder if not clip else 'clip:'+folder+':'+clip, node['class_type'],
            {'folder': folder, 'clip': clip, 'graph': graph}, identifier=prompt_id, prompt_id=prompt_id)

    def cancel_prompt(self, prompt_id):
        for job in self.jobs.list(active=True):
            if job['prompt_id'] == prompt_id:
                self.jobs.cancel(job['id'])

    def libraries(self):
        return module('sam3d_funscript.companion_routes').CompanionLibraries(self).available()

    def select_library(self, folder):
        return module('sam3d_funscript.companion_routes').CompanionLibraries(self).select(folder)

    def companion_library(self):
        return module('sam3d_funscript.companion_routes').CompanionLibraries(self).current()

    def folder_jobs(self, folder):
        return [job for job in self.jobs.list(active=True) if job['kind'] == 'timeline' and job['payload'].get('folder') == folder]

    def decorate_listing(self, listing):
        jobs = self.folder_jobs(listing['folder'])
        by_clip = {job['payload']['clip']: job for job in jobs}
        for entry in listing['entries']:
            job = by_clip.get(entry['id'])
            if job:
                entry['processing'] = job['status'] != 'queued'
                entry['queue_state'] = 'processing' if entry['processing'] else 'waiting'
        if jobs:
            running = next((job for job in jobs if job['status'] != 'queued'), None)
            listing['batch'] = dict(stage='running' if running else 'paused' if self.jobs.setting('paused', False) else 'queued',
                total=len(jobs), current=running['label'] if running else None,
                current_id=running['payload']['clip'] if running else None,
                completed=[], failed=[], skipped=[], deferred=[])
        return listing

    def timeline_job(self, body):
        folder, clip = body['folder'], body['clip']
        entry, _ = self.folders.entry(folder, clip)
        operation = body.get('operation', 'automatic')
        if operation not in ('automatic','all','selected','unfinished','detect_cuts','stabilize','propagate_mask','extract_anchors','preview_anchor','seed_mask','auto_target'):
            raise ValueError('Unknown timeline operation.')
        payload = {key: body[key] for key in ('settings','submitted') if key in body}
        payload.update(folder=folder, clip=clip, operation=operation)
        return self.jobs.add('timeline', 'clip:'+folder+':'+clip, entry['name'], payload, identifier=body.get('request_id'), priority=10 if body.get('interactive', True) else 0)


def create_app(config):
    os.environ.setdefault('HF_HOME', str(Path(config['data'])/'huggingface'))
    os.environ.setdefault('XDG_CONFIG_HOME', str(Path(config['data'])/'.config'))
    os.environ.setdefault('S3F_TAGGER_MODEL_DIR', str(Path(config['data'])/'models'/'wd-swinv2-tagger-v3'))
    if config.get('source_timestamp_ns') is not None:
        os.environ['S3F_SOURCE_TIMESTAMP_NS'] = str(config['source_timestamp_ns'])
    host = Host(config)

    @web.middleware
    async def errors(request, handler):
        origin = request.headers.get('Origin')
        if request.method not in ('GET', 'HEAD', 'OPTIONS') and origin and origin.rstrip('/') != f'{request.scheme}://{request.host}':
            raise web.HTTPForbidden(text='Use this workspace from its own tab.')
        try:
            return await handler(request)
        except (ValueError, KeyError, TypeError) as error:
            return web.json_response({'error': str(error)}, status=400)

    app = web.Application(middlewares=[errors], client_max_size=128*1024**2)
    app['host'] = host
    routes = host.routes

    @routes.get('/')
    async def index(request):
        return web.FileResponse(STATIC/'index.html', headers={'Cache-Control': 'no-cache'})

    @routes.get('/app/{name}')
    async def asset(request):
        name = request.match_info['name']
        if name not in ('app.js','app.css'):
            raise web.HTTPNotFound()
        return web.FileResponse(STATIC/name, headers={'Cache-Control': 'no-cache'})

    @routes.get('/api/status')
    async def status(request):
        folders = await asyncio.to_thread(host.libraries)
        jobs = host.jobs.list(limit=100)
        # Settings can contain API keys; the browser only needs progress here.
        public = [{k: v for k, v in job.items() if k != 'payload'} for job in jobs]
        return web.json_response({'workers': [{**worker, **host.scheduler.status.get(worker['id'], {})} for worker in config['workers']],
            'jobs': public, 'paused': host.jobs.setting('paused', False), 'folders': folders})

    @routes.post('/api/review/{folder}/{action}')
    async def review(request):
        body = await request.json()
        folder, action = request.match_info['folder'], request.match_info['action']
        if action == 'changes':
            clips=body.get('clips')
            if not isinstance(clips,list) or len(clips)>100:
                raise ValueError('Choose up to 100 changed clips.')
            def changed():
                entries=[host.folders.entry(folder,clip)[0] for clip in dict.fromkeys(clips)]
                return host.decorate_listing({'folder':folder,'partial':True,'entries':entries,'batch':None})
            result=await asyncio.to_thread(changed)
        elif action == 'approve':
            result = await asyncio.to_thread(host.review.approve, folder, body)
        elif action in ('prepare', 'open'):
            result = await asyncio.to_thread(host.review.open, folder, body['clip'], body.get('client'), prefetch=action=='prepare')
        else:
            raise ValueError('Unknown review action.')
        return web.json_response(result, headers={'Cache-Control': 'no-store'})

    @routes.get('/api/jobs/{id}')
    async def get_job(request):
        job = host.jobs.get(request.match_info['id'])
        if not job:
            raise web.HTTPNotFound()
        return web.json_response({k: v for k, v in job.items() if k != 'payload'})

    @routes.post('/api/jobs/{id}/cancel')
    async def cancel(request):
        return web.json_response(host.jobs.cancel(request.match_info['id']))

    @routes.post('/api/queue')
    async def pause(request):
        body = await request.json()
        if type(body.get('paused')) is not bool:
            raise ValueError('Choose pause or resume.')
        host.jobs.save_setting('paused', body['paused'])
        return web.json_response({'paused': body['paused']})

    @routes.post('/api/diagnostic')
    async def diagnostic(request):
        body = await request.json()
        worker = body.get('worker')
        if worker and worker not in [w['id'] for w in config['workers']]:
            raise ValueError('Unknown worker.')
        return web.json_response(host.jobs.add('diagnostic', 'test:'+uuid.uuid4().hex, 'Worker connection test',
            {'seconds': min(60, max(0, int(body.get('seconds', 1)))), **({'worker': worker} if worker else {})}))

    @routes.post('/api/timeline')
    async def timeline(request):
        body = await request.json()
        job = await asyncio.to_thread(host.timeline_job, body)
        return web.json_response({k:v for k,v in job.items() if k != 'payload'})

    @routes.post('/api/batch')
    async def batch(request):
        body = await request.json()
        folder = body['folder']
        if body.get('action') == 'queue_start':
            saved = await asyncio.to_thread(module('sam3d_funscript.folder_queue').FolderQueue(host.root).read, folder)
            waiting = [item for item in saved['items'] if item['state'] == 'waiting']
            if any(not item.get('clip') for item in waiting):
                raise ValueError('Download the waiting queue first, then start processing.')
            entries = [(await asyncio.to_thread(host.folders.entry, folder, item['clip']))[0] for item in waiting]
            body['method'] = saved.get('automatic_method', 'cotracker')
        else:
            entries = await asyncio.to_thread(host.folders.batch_entries, folder, body.get('subfolder', ''), body.get('retry_failed', False), body.get('clip_ids'), reprocess=body.get('reprocess', False))
        active = {job['resource'] for job in host.jobs.list(active=True)}
        jobs = []
        for entry in entries:
            if 'clip:'+folder+':'+entry['id'] in active:
                continue
            job = await asyncio.to_thread(host.timeline_job, {'folder':folder, 'clip':entry['id'], 'interactive':False,
                'submitted':{'automatic_options': {'method':body.get('method', 'cotracker')}, 'preserve_main':True, 'select_best':True}})
            jobs.append(job['id'])
        if not jobs:
            raise ValueError('No eligible clips are waiting; existing active jobs were kept.')
        return web.json_response({'started': True, 'jobs': jobs})

    @routes.get('/queue')
    async def queue(request):
        running, pending = host.prompt_queue.get_current_queue()
        return web.json_response({'queue_running': running, 'queue_pending': pending})

    @routes.get('/view')
    async def view(request):
        root = Path(config['output']).resolve()
        if request.query.get('type', 'output') != 'output':
            raise web.HTTPNotFound()
        path = (root/request.query.get('subfolder', '')/request.query.get('filename', '')).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path)

    async def capabilities(kind=None):
        for worker in config['workers']:
            if kind == 'variants' and 'S3F_VideoVariant' in worker.get('exclude_nodes', []):
                continue
            if host.scheduler.status.get(worker['id'], {}).get('online'):
                try:
                    value = await host.scheduler.request(worker, '/s3f-worker/capabilities')
                    if kind == 'variants' and 'variants' not in value:
                        models = dict(value['foley']['models'])
                        models['body_lora'] = models.pop('lora')
                        engines = module('sam3d_funscript.variants').ENGINES
                        required = ('BFSShotH3Conditioning','LoadSAM2MattingVideoModel','SAM2MattingVideoBackground','SAM3TextPromptSeedMask')
                        present = await asyncio.gather(*(host.scheduler.request(worker, '/object_info/'+name) for name in required))
                        missing = [name for name, result in zip(required, present) if not result]
                        value['variants'] = dict(models=models, engines={key:next((name for name in models['body_lora'] if Path(name).name==profile['lora']),None) for key,profile in engines.items()},available=not missing,missing=missing)
                    return value
                except Exception:
                    logging.exception('Could not load capabilities from %s', worker['name'])
        raise ValueError('Both ComfyUI workers are unavailable. Editing and saving remain available.')

    host.capabilities = capabilities
    # The routes keep GPU-specific model discovery behind the worker boundary.
    paths = SimpleNamespace(get_output_directory=lambda:config['output'], get_user_directory=lambda:config['data'])
    module('routes').register_routes(host, paths)
    app.add_routes(routes)

    async def lifecycle(app):
        await host.scheduler.start()
        yield
        await host.scheduler.close()
    app.cleanup_ctx.append(lifecycle)
    return app


def main():
    os.umask(0o002)
    logging.basicConfig(level=logging.INFO)
    config = json.loads(Path(os.environ.get('MOTION_CONFIG', '/data/config.json')).read_text())
    web.run_app(create_app(config), host='0.0.0.0', port=int(os.environ.get('PORT', '8090')))


if __name__ == '__main__':
    main()
