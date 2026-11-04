"""Folder Foley controls and validated native queue submission."""
import asyncio
import time
from aiohttp import web

from .processing_store import PlanConflict


async def submit(server, folder, clip, job):
    graph = {'foley':{'class_type':'S3F_FoleyGenerate','inputs':{'folder':folder,'clip':clip,'request_id':job['id']}}}
    if hasattr(server, "submit_graph"):
        return await server.submit_graph(graph, job["prompt_id"])
    import execution
    data = server.trigger_on_prompt({'prompt':graph,'prompt_id':job['prompt_id']})
    graph = data['prompt']; server.node_replace_manager.apply_replacements(graph)
    valid = await execution.validate_prompt(job['prompt_id'],graph,None)
    if not valid[0] or valid[3]: raise ValueError('Foley workflow validation failed: '+str(valid[1] or valid[3]))
    extra = data.get('extra_data',{}); extra['create_time'] = int(time.time()*1000)
    sensitive = {key:extra.pop(key) for key in execution.SENSITIVE_EXTRA_DATA_KEYS if key in extra}
    number = server.number; server.number += 1
    server.prompt_queue.put((number,job['prompt_id'],graph,extra,valid[2],sensitive))


def register(server, store_factory):
    slots = asyncio.Lock()
    previews = asyncio.Semaphore(1)
    def store():
        from .foley import FoleyStore
        return FoleyStore(store_factory().root)
    def active(): return {item[1] for group in server.prompt_queue.get_current_queue() for item in group}

    @server.routes.get('/sam3d_funscript/foley/{folder}/{clip}/voice-preview/{voice}')
    async def voice_preview(request):
        try:
            foley = store()
            await asyncio.to_thread(foley.folders.entry, request.match_info['folder'], request.match_info['clip'])
            library = foley.voice_library()
            voice = await asyncio.to_thread(library.selected, request.match_info['voice'])
            path = await asyncio.to_thread(library.audio, voice)
            return web.FileResponse(path, headers={'Cache-Control':'private, no-cache'})
        except (ValueError, OSError, KeyError) as error: raise web.HTTPBadRequest(text=str(error))

    @server.routes.get('/sam3d_funscript/foley/{folder}/{clip}/audio/{take}')
    async def media(request):
        try:
            path,_ = await asyncio.to_thread(store().media,request.match_info['folder'],request.match_info['clip'],request.match_info['take'])
            return web.FileResponse(path,headers={'Cache-Control':'private, no-cache'})
        except (ValueError,OSError,KeyError) as error: raise web.HTTPNotFound(text=str(error))

    @server.routes.get('/sam3d_funscript/foley/{folder}/{clip}/video/{take}')
    async def video(request):
        try:
            async with previews:
                path = await asyncio.to_thread(store().playback,request.match_info['folder'],request.match_info['clip'],request.match_info['take'])
            return web.FileResponse(path,headers={'Cache-Control':'private, no-cache'})
        except (ValueError,OSError,KeyError) as error: raise web.HTTPNotFound(text=str(error))

    @server.routes.post('/sam3d_funscript/foley/{folder}/{clip}/{action}')
    async def action(request):
        from .foley_media import capabilities, validate_models
        foley = store()
        folder,clip,operation = (request.match_info[key] for key in ('folder','clip','action'))
        try:
            body = await request.json()
            if not isinstance(body,dict): raise ValueError('Send a JSON object.')
            if operation in ('voice_refresh', 'voice_token', 'voice_forget'):
                await asyncio.to_thread(foley.folders.entry, folder, clip)
                library = foley.voice_library()
                if operation == 'voice_token': result = await asyncio.to_thread(library.save_token, body.get('token'))
                elif operation == 'voice_forget': result = await asyncio.to_thread(library.forget_token)
                else: result = await asyncio.to_thread(library.refresh)
                return web.json_response(dict(voice_library=result), headers={'Cache-Control':'no-store'})
            async with slots:
                if operation == 'status':
                    result = await asyncio.to_thread(foley.reconcile,folder,clip,active())
                    if body.get('models', True):
                        result['capabilities'] = (await server.capabilities())['foley'] if hasattr(server, 'capabilities') else capabilities()
                        result['voice_library'] = await asyncio.to_thread(foley.voice_library().status)
                elif operation == 'save': result = await asyncio.to_thread(foley.save,folder,clip,body)
                elif operation in ('profile_save','profile_default','profile_delete'):
                    result = dict(profiles=await asyncio.to_thread(foley.profiles,operation,body))
                elif operation == 'select': result = await asyncio.to_thread(foley.select,folder,clip,body.get('take'))
                elif operation == 'delete': result = await asyncio.to_thread(foley.delete_take,folder,clip,body.get('take'))
                elif operation == 'category': result = await asyncio.to_thread(foley.categorize,folder,clip,body.get('take'),body.get('category'),remove=body.get('remove',False))
                elif operation == 'stop':
                    result = await asyncio.to_thread(foley.stop,folder,clip)
                    job = result['job']
                    if hasattr(server, 'cancel_prompt'): server.cancel_prompt(job.get('prompt_id'))
                    if job.get('state') == 'queued':
                        server.prompt_queue.delete_queue_item(lambda item:item[1]==job['prompt_id'])
                        await asyncio.to_thread(foley.update,folder,clip,job['id'],state='stopped',progress='Stopped. Your prompt and takes are kept.')
                        result = await asyncio.to_thread(foley.read,folder,clip)
                elif operation in ('prompt','generate','transcribe','auto','retry'):
                    value = await asyncio.to_thread(foley.reconcile,folder,clip,active())
                    if not hasattr(server, 'submit_graph') and (operation in ('generate','auto') or operation=='retry' and value['job'].get('kind') in ('generate','auto')): validate_models(value['settings'] if operation!='retry' else value['job']['settings'])
                    job = await asyncio.to_thread(foley.retry,folder,clip) if operation=='retry' else await asyncio.to_thread(foley.prepare,folder,clip,operation,body.get('request_id'),**({'profile_id':body.get('profile_id')} if operation=='auto' else {}))
                    if job['state']=='queued' and job['prompt_id'] not in active():
                        try: await submit(server,folder,clip,job)
                        except Exception as error:
                            await asyncio.to_thread(foley.update,folder,clip,job['id'],state='error',progress=str(error)[:700]); raise
                    result = await asyncio.to_thread(foley.read,folder,clip)
                else: raise ValueError('Unknown Foley action.')
            return web.json_response(result,headers={'Cache-Control':'no-store'})
        except PlanConflict as error: raise web.HTTPConflict(text=str(error))
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as error: raise web.HTTPBadRequest(text=str(error))
