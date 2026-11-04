"""Video-variant API; GPU work always runs through the native ComfyUI queue."""
import asyncio
import time
from urllib.parse import quote

from aiohttp import web

from .processing_store import PlanConflict
from .variants import VariantStore, identifier


async def submit(server, folder, clip, job):
    graph = {'variant': {'class_type': 'S3F_VideoVariant', 'inputs': {
        'folder': folder, 'clip': clip, 'request_id': job['id']}}}
    if hasattr(server, "submit_graph"):
        return await server.submit_graph(graph, job["prompt_id"])
    import execution
    data = server.trigger_on_prompt({'prompt': graph, 'prompt_id': job['prompt_id']})
    graph = data['prompt']; server.node_replace_manager.apply_replacements(graph)
    valid = await execution.validate_prompt(job['prompt_id'], graph, None)
    if not valid[0] or valid[3]:
        raise ValueError('Video variant validation failed: ' + str(valid[1] or valid[3]))
    extra = data.get('extra_data', {}); extra['create_time'] = int(time.time()*1000)
    sensitive = {key: extra.pop(key) for key in execution.SENSITIVE_EXTRA_DATA_KEYS if key in extra}
    number = server.number; server.number += 1
    server.prompt_queue.put((number, job['prompt_id'], graph, extra, valid[2], sensitive))


def register(server, store_factory):
    slots = asyncio.Lock()
    def store(): return VariantStore(store_factory().root)
    def active(): return {item[1] for group in server.prompt_queue.get_current_queue() for item in group}

    @server.routes.get('/sam3d_funscript/variants/{folder}/{clip}/{kind}/{id}')
    async def media(request):
        from .core import SUFFIXES
        folder, clip, kind, key = (request.match_info[k] for k in ('folder', 'clip', 'kind', 'id'))
        try:
            variants = store()
            if kind == 'scripts':
                content, name = await asyncio.to_thread(variants.script_bundle, folder, clip, key)
                return web.Response(body=content, content_type='application/zip', headers={
                    'Cache-Control': 'no-store', 'Content-Disposition': "attachment; filename*=UTF-8''"+quote(name, safe='')})
            def resolve():
                _, source = variants.folders.entry(folder, clip)
                if kind == 'asset': return variants.asset(folder, clip, key), None
                if kind in ('mask', 'seed'):
                    return variants.directory(folder, clip)/'masks'/identifier(key)/('preview.mp4' if kind == 'mask' else 'seed.png'), None
                if kind == 'video':
                    path, _ = variants.media(folder, clip, key)
                    return path, source.stem+'-alt-'+key[:8]+'.mp4'
                if kind == 'script':
                    # Read the original's current sidecar: alternatives never fork its scripts.
                    if key not in SUFFIXES: raise ValueError('Unknown script axis.')
                    path = source.with_name(source.stem+SUFFIXES[key]+'.funscript')
                    if path.is_symlink(): raise ValueError('Symlinked scripts are unavailable.')
                    take = request.query.get('take')
                    if take: variants.media(folder, clip, take)
                    return path, source.stem+('-alt-'+take[:8] if take else '')+SUFFIXES[key]+'.funscript'
                raise ValueError('Unknown variant media.')
            path, name = await asyncio.to_thread(resolve)
            if not path.is_file(): raise ValueError('This media is unavailable.')
            headers = {'Cache-Control': 'private, no-cache'}
            if name and 'download' in request.query:
                headers['Content-Disposition'] = "attachment; filename*=UTF-8''"+quote(name, safe='')
            return web.FileResponse(path, headers=headers)
        except (ValueError, OSError, KeyError) as error: raise web.HTTPNotFound(text=str(error))

    @server.routes.post('/sam3d_funscript/variants/{folder}/{clip}/upload/{role}')
    async def upload(request):
        try:
            reader = await request.multipart(); part = await reader.next()
            if part is None or part.name != 'image': raise ValueError('Choose a reference image.')
            content = bytearray()
            while chunk := await part.read_chunk():
                content.extend(chunk)
                if len(content) > 20*1024*1024: raise ValueError('Choose an image smaller than 20 MB.')
            seed_time = None
            part = await reader.next()
            if part is not None:
                if part.name != 'seed_time': raise ValueError('Unknown image upload field.')
                raw = await part.read_chunk()
                if len(raw) > 64 or not part.at_eof(): raise ValueError('Invalid seed frame time.')
                seed_time = float(raw)
                if await reader.next() is not None: raise ValueError('Unexpected image upload fields.')
            async with slots:
                result = await asyncio.to_thread(store().upload, request.match_info['folder'],
                    request.match_info['clip'], request.match_info['role'], bytes(content), seed_time=seed_time)
            return web.json_response(result, headers={'Cache-Control': 'no-store'})
        except PlanConflict as error: raise web.HTTPConflict(text=str(error))
        except (ValueError, OSError, KeyError, TypeError) as error: raise web.HTTPBadRequest(text=str(error))

    @server.routes.post('/sam3d_funscript/variants/{folder}/{clip}/{action}')
    async def action(request):
        from .variant_media import capabilities, validate_models
        variants = store()
        folder, clip, operation = (request.match_info[k] for k in ('folder', 'clip', 'action'))
        try:
            body = await request.json()
            if not isinstance(body, dict): raise ValueError('Send a JSON object.')
            async with slots:
                if operation == 'status':
                    result = await asyncio.to_thread(variants.reconcile, folder, clip, active())
                    if body.get('models', False): result['capabilities'] = (await server.capabilities('variants'))['variants'] if hasattr(server, 'capabilities') else await asyncio.to_thread(capabilities)
                elif operation == 'save': result = await asyncio.to_thread(variants.save, folder, clip, body)
                elif operation == 'remove_asset': result = await asyncio.to_thread(variants.remove_asset, folder, clip, body.get('role'))
                elif operation == 'rename': result = await asyncio.to_thread(variants.rename, folder, clip, body.get('take'), body.get('name'))
                elif operation == 'stop':
                    result = await asyncio.to_thread(variants.stop, folder, clip); job = result['job']
                    if job.get('state') in ('running', 'queued'):
                        server.prompt_queue.delete_queue_item(lambda item: item[1] == job['prompt_id'])
                        running, _ = server.prompt_queue.get_current_queue()
                        if hasattr(server, 'cancel_prompt'):
                            server.cancel_prompt(job['prompt_id'])
                        elif any(item[1] == job['prompt_id'] for item in running):
                            import nodes
                            nodes.interrupt_processing()
                        else:
                            await asyncio.to_thread(variants.update, folder, clip, job['id'], state='stopped', progress='Stopped. References and completed segments are kept.')
                        result = await asyncio.to_thread(variants.read, folder, clip)
                elif operation in ('prompt', 'mask', 'generate', 'retry'):
                    value = await asyncio.to_thread(variants.reconcile, folder, clip, active())
                    kind = value['job'].get('kind') if operation == 'retry' else operation
                    if kind != 'prompt' and not hasattr(server, 'submit_graph'):
                        await asyncio.to_thread(validate_models, value['job']['settings'] if operation == 'retry' else value['settings'], kind)
                    job = await asyncio.to_thread(variants.retry, folder, clip) if operation == 'retry' else await asyncio.to_thread(variants.prepare, folder, clip, operation, body.get('request_id'))
                    if job['state'] == 'queued' and job['prompt_id'] not in active():
                        try:
                            await submit(server, folder, clip, job)
                            await asyncio.to_thread(variants.update, folder, clip, job['id'], submitted=time.time())
                        except Exception as error:
                            await asyncio.to_thread(variants.update, folder, clip, job['id'], state='error', progress=str(error)[:700])
                            raise
                    result = await asyncio.to_thread(variants.read, folder, clip)
                else: raise ValueError('Unknown video variant action.')
            return web.json_response(result, headers={'Cache-Control': 'no-store'})
        except PlanConflict as error: raise web.HTTPConflict(text=str(error))
        except (ValueError, OSError, KeyError, TypeError, RuntimeError) as error: raise web.HTTPBadRequest(text=str(error))
