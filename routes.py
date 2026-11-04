"""Preview assets, generated projects and revision-checked local editor drafts."""

from pathlib import Path
import asyncio
from fractions import Fraction
import json
import math
import re
import time
import uuid
from urllib.parse import quote

from aiohttp import web

from .sam3d_funscript.core import load_project
from .sam3d_funscript.standalone import standalone_html
from .sam3d_funscript.editor import EditorStore, Conflict
from .sam3d_funscript.reference_preview import reference_preview
from .sam3d_funscript.processing_store import ProcessingStore, PlanConflict
from .sam3d_funscript.video_audio import extract_video_audio


def register_routes(server=None, paths=None):
    if server is None:
        from server import PromptServer
        server = PromptServer.instance
    if paths is None:
        import folder_paths as paths
    folder_paths = paths
    from .sam3d_funscript.folder_recovery import configure_recovery
    configure_recovery(Path(folder_paths.get_output_directory()) / 'sam3d_funscript',
                       Path(folder_paths.get_user_directory()) / 'sam3d_funscript_recovery')
    routes = server.routes
    assets = Path(__file__).parent / "assets"
    thumbnail_slots = asyncio.Semaphore(2)
    frame_index_slots = asyncio.Semaphore(1)
    audio_slots = asyncio.Semaphore(1)

    def editor_store():
        return EditorStore(Path(folder_paths.get_output_directory()) / "sam3d_funscript")

    def processing_store():
        return ProcessingStore(Path(folder_paths.get_output_directory()) / "sam3d_funscript" / "processing")

    def folder_store():
        from .sam3d_funscript.folder_store import FolderStore
        return FolderStore(Path(folder_paths.get_output_directory()) / "sam3d_funscript")

    from .sam3d_funscript.foley_routes import register as register_foley
    register_foley(server, folder_store)
    from .sam3d_funscript.category_routes import register as register_categories
    register_categories(server, folder_store)
    from .sam3d_funscript.series_routes import register as register_series
    register_series(server, folder_store)
    from .sam3d_funscript.variant_routes import register as register_variants
    register_variants(server, folder_store)

    from .sam3d_funscript.companion_routes import register as register_companion
    register_companion(server)

    civitai_download_slots = asyncio.Semaphore(2)
    civitai_node_contexts = {}

    @routes.post('/sam3d_funscript/civitai-node')
    async def civitai_node_publish(request):
        try:
            body=await request.json()
            if not isinstance(body,dict) or not isinstance(body.get('client'),str) or not re.fullmatch(r'[a-f0-9]{32}',body['client']):
                raise ValueError('Invalid ComfyUI tab identity.')
            nodes=body.get('nodes')
            if not isinstance(nodes,list):raise ValueError('Send the current workflow folder nodes.')
            cleaned=[]
            for node in nodes:
                if not isinstance(node,dict) or not isinstance(node.get('node'),str) or not 1<=len(node['node'])<=100:
                    raise ValueError('Invalid folder node identity.')
                folder=node.get('folder')
                if folder is not None and not re.fullmatch(r'[a-f0-9]{32}',str(folder)):raise ValueError('Invalid prepared folder.')
                if node.get('path') is not None and not isinstance(node['path'],str):raise ValueError('Invalid folder path.')
                if type(node.get('recursive')) is not bool:raise ValueError('Invalid folder scope.')
                cleaned.append(dict(node=node['node'],folder=folder,path=node.get('path'),recursive=node['recursive'],title=str(node.get('title','Folder Processing Timeline'))[:200]))
            now=time.monotonic();client=body['client'];previous=civitai_node_contexts.get(client)
            civitai_node_contexts[client]=dict(nodes=cleaned,preferred=body.get('preferred'),seen=now,
                active=now if body.get('activate') else previous['active'] if previous else 0)
            for key in list(civitai_node_contexts):
                if now-civitai_node_contexts[key]['seen']>120:del civitai_node_contexts[key]
            if len(civitai_node_contexts)>32:
                oldest=min(civitai_node_contexts,key=lambda key:civitai_node_contexts[key]['seen']);del civitai_node_contexts[oldest]
            return web.json_response({'published':True},headers={'Cache-Control':'no-store'})
        except (ValueError,TypeError,KeyError) as error:raise web.HTTPBadRequest(text=str(error))

    @routes.get('/sam3d_funscript/civitai-node')
    async def civitai_node_get(request):
        now=time.monotonic()
        contexts=[value for value in civitai_node_contexts.values() if now-value['seen']<=120]
        if not contexts:return web.json_response(dict(host_connected=False,nodes=[],preferred=None),headers={'Cache-Control':'no-store'})
        context=max(contexts,key=lambda value:value['active']);store=folder_store()
        def resolve():
            nodes=[]
            for node in context['nodes']:
                row=dict(node=node['node'],title=node['title'],folder=None,root=node['path'] or '',ready=False)
                try:
                    if not node['folder']:raise ValueError('Run Prepare on this Folder Processing Timeline node.')
                    state=store.read(node['folder'])
                    if state.get('kind')=='h3':raise ValueError('Choose a video Folder Processing Timeline node.')
                    if node['path'] is not None and Path(node['path']).expanduser().resolve()!=Path(state['root']) or node['recursive']!=state['recursive']:
                        raise ValueError('The node folder or include_subfolders changed. Run Prepare again.')
                    if not Path(state['root']).is_dir():raise ValueError('The node folder is unavailable. Reconnect its drive.')
                    row.update(folder=state['folder'],root=state['root'],ready=True)
                except (ValueError,OSError) as error:row['error']=str(error)
                nodes.append(row)
            return dict(host_connected=True,nodes=nodes,preferred=context['preferred'])
        return web.json_response(await asyncio.to_thread(resolve),headers={'Cache-Control':'no-store'})

    @routes.get('/sam3d_funscript/civitai-companion.user.js')
    async def civitai_userscript(request):
        return web.FileResponse(Path(__file__).parent/'tampermonkey'/'civitai-companion.user.js',
                                headers={'Content-Type':'application/javascript; charset=utf-8','Cache-Control':'no-cache'})

    @routes.get('/sam3d_funscript/civitai')
    async def civitai_libraries(request):
        from .sam3d_funscript.civitai_library import CivitaiLibrary
        try:
            result=await asyncio.to_thread(CivitaiLibrary(folder_store().root).libraries)
            return web.json_response(result,headers={'Cache-Control':'no-store'})
        except (ValueError,OSError) as error:raise web.HTTPBadRequest(text=str(error))

    @routes.get('/sam3d_funscript/civitai/{folder}/thumbnail/{clip}')
    async def civitai_local_thumbnail(request):
        from .sam3d_funscript.civitai_library import CivitaiLibrary
        try:
            async with thumbnail_slots:
                path=await asyncio.to_thread(CivitaiLibrary(folder_store().root).thumbnail,
                    request.match_info['folder'],request.match_info['clip'])
            return web.FileResponse(path,headers={'Cache-Control':'private, max-age=86400'})
        except (ValueError,OSError) as error:raise web.HTTPNotFound(text=str(error))

    @routes.get('/sam3d_funscript/civitai/{folder}/local/{clip}')
    async def civitai_local_video(request):
        try:
            _,path=await asyncio.to_thread(folder_store().entry,request.match_info['folder'],request.match_info['clip'])
            return web.FileResponse(path,headers={'Cache-Control':'private, no-cache'})
        except (ValueError,OSError) as error:raise web.HTTPNotFound(text=str(error))

    @routes.get('/sam3d_funscript/civitai/{folder}')
    async def civitai_library(request):
        from .sam3d_funscript.civitai_library import CivitaiLibrary
        try:
            library=CivitaiLibrary(folder_store().root)
            identifiers=request.query['ids'].split(',') if request.query.get('ids') else [] if 'ids' in request.query else None
            result=await asyncio.to_thread(library.catalogue,request.match_info['folder'],identifiers)
            if hasattr(server,'decorate_listing'):
                server.decorate_listing({'folder':result['folder'],'entries':[entry for copies in result['items'].values() for entry in copies]})
            return web.json_response(result,headers={'Cache-Control':'no-store'})
        except (ValueError,OSError) as error:raise web.HTTPBadRequest(text=str(error))

    @routes.post('/sam3d_funscript/civitai/{folder}/{action}')
    async def civitai_action(request):
        from .sam3d_funscript.civitai_library import CivitaiLibrary
        try:
            body=await request.json();library=CivitaiLibrary(folder_store().root)
            if not isinstance(body,dict):raise ValueError('Send a JSON object for the Civitai action.')
            folder=request.match_info['folder'];action=request.match_info['action']
            identifiers=None
            if 'ids' in request.query:
                from .sam3d_funscript.civitai_library import video_id
                identifiers=list(dict.fromkeys(video_id(value) for value in request.query['ids'].split(',') if value))
                if len(identifiers)>200:raise ValueError('Request at most 200 clip statuses at once.')
            library.folders.read(folder)
            if action=='browse':result=await asyncio.to_thread(library.browse,folder,body)
            elif action=='gallery':result=await asyncio.to_thread(library.gallery,folder,body)
            elif action=='tags':result=await asyncio.to_thread(library.tags,folder,body)
            elif action=='tag_search':result=await asyncio.to_thread(library.search_tags,folder,body)
            elif action=='metadata_start':
                catalogue=await asyncio.to_thread(library.catalogue,folder)
                result=await asyncio.to_thread(library.metadata.start,folder,list(catalogue['items']),body.get('site','civitai.red'),library.token(),body.get('force',False))
            elif action=='metadata_stop':result=await asyncio.to_thread(library.metadata.stop,folder)
            elif action=='category':result=await asyncio.to_thread(library.add_category,folder,body['name'],identifiers)
            elif action=='series':result=await asyncio.to_thread(library.save_series,folder,body)
            elif action=='ignore':result=await asyncio.to_thread(library.ignore,folder,body['id'],body.get('ignored',True),identifiers)
            elif action=='key':result=await asyncio.to_thread(library.set_token,body.get('token',''))
            elif action=='queue':
                from .sam3d_funscript.folder_queue import FolderQueue
                queue=FolderQueue(library.root)
                if body.get('action')=='download':result=await asyncio.to_thread(queue.start_downloads,folder)
                else:result=await asyncio.to_thread(queue.change,folder,body.get('action'),body)
            elif action=='download':
                async with civitai_download_slots:
                    result=await asyncio.to_thread(library.download,folder,body['id'],body['category'],body.get('site','civitai.red'))
            else:raise ValueError('Unknown Civitai action.')
            return web.json_response(result,headers={'Cache-Control':'no-store'})
        except PlanConflict as error:raise web.HTTPConflict(text=str(error))
        except (ValueError,TypeError,KeyError,OSError) as error:raise web.HTTPBadRequest(text=str(error))

    @routes.get("/sam3d_funscript/folders/{folder}")
    async def folder_get(request):
        try:
            store, folder = folder_store(), request.match_info['folder']
            clip = request.query.get('clip')
            poll_token = request.query.get('poll')
            job_token = None
            if hasattr(server, 'folder_jobs'):
                from .sam3d_funscript.reference import digest
                job_token = digest([(job['id'], job['status']) for job in server.folder_jobs(folder)])
            result = await asyncio.to_thread(store.clip_listing, folder, clip) if clip is not None else await asyncio.to_thread(store.poll, folder, poll_token.split(':')[0] if poll_token and job_token is not None else poll_token, refresh=request.query.get('refresh') == '1')
            if result is None and job_token is not None and poll_token.split(':')[-1] != job_token:
                result = await asyncio.to_thread(store.poll, folder, None)
            if result is None:
                return web.Response(status=304, headers={'Cache-Control': 'no-store'})
            if job_token is not None:
                server.decorate_listing(result)
                if 'poll_token' in result: result['poll_token'] += ':' + job_token
            return web.json_response(result, headers={'Cache-Control': 'no-store'})
        except (ValueError, OSError) as error:
            raise web.HTTPBadRequest(text=str(error))

    h3_probe_slots = asyncio.Semaphore(1)
    h3_probe_requests = {}

    @routes.post('/sam3d_funscript/h3/{folder}/cancel_probe')
    async def h3_cancel_probe(request):
        body = await request.json()
        event = h3_probe_requests.get((request.match_info['folder'], str(body.get('request_id', ''))))
        if event is not None: event.set()
        return web.json_response({'cancelled': event is not None})

    @routes.get('/sam3d_funscript/h3/{folder}/image')
    async def h3_image(request):
        from .sam3d_funscript.h3_project import image_path
        try:
            state = folder_store().read(request.match_info['folder'])
            if state.get('kind') != 'h3': raise ValueError('Open an H3 Animator project first.')
            path = await asyncio.to_thread(image_path, state['root'], page=request.query.get('page'), panel=request.query.get('panel'))
            return web.FileResponse(path, headers={'Cache-Control': 'no-cache'})
        except (ValueError, OSError) as error: raise web.HTTPBadRequest(text=str(error))

    @routes.post('/sam3d_funscript/h3/{folder}/probe')
    async def h3_probe(request):
        from .sam3d_funscript.h3_project import image_path, probe, preset
        import threading
        request_key = None
        try:
            body = await request.json()
            store, folder = folder_store(), request.match_info['folder']
            state = store.read(folder)
            if state.get('kind') != 'h3': raise ValueError('Open an H3 Animator project first.')
            request_id = body.get('request_id')
            if request_id is not None and (not isinstance(request_id, str) or not 1 <= len(request_id) <= 64):
                raise ValueError('Invalid detector check ID.')
            key = (folder, request_id)
            if key in h3_probe_requests: raise ValueError('This detector check is already running.')
            if len(h3_probe_requests) >= 8: raise ValueError('Detector checks are busy. Try again shortly.')
            request_key = key
            cancelled = threading.Event(); h3_probe_requests[request_key] = cancelled
            if body.get('clip'):
                entry, path = await asyncio.to_thread(store.entry, folder, body['clip'])
                scope = {'panel': entry['h3']['panel_id']}
            else:
                path = await asyncio.to_thread(image_path, state['root'], page=body.get('page'), panel=body.get('panel'))
                scope = {'page':body.get('page'), 'panel':body.get('panel')}
            async with h3_probe_slots:
                settings = await asyncio.to_thread(preset, state['root'], **scope)
                result = await asyncio.to_thread(probe, path, settings['settings']['confidence'], cancelled=cancelled)
            return web.json_response(result, headers={'Cache-Control': 'no-store'})
        except (ValueError, OSError, RuntimeError, ImportError) as error: raise web.HTTPBadRequest(text=str(error))
        finally:
            if request_key is not None:
                event = h3_probe_requests.pop(request_key, None)
                if event is not None: event.set()

    @routes.post("/sam3d_funscript/folders/{folder}/{action}")
    async def folder_action(request):
        try:
            body = await request.json()
            store, folder, action = folder_store(), request.match_info['folder'], request.match_info['action']
            if action == 'open':
                result = await asyncio.to_thread(store.open, folder, body['clip'], body.get('client'))
            elif action == 'h3_exclude_page':
                result = await asyncio.to_thread(store.exclude_h3_page, folder, body['page'], body['excluded'])
            elif action == 'h3_exclude_panel':
                result = await asyncio.to_thread(store.exclude_h3_page, folder, None, body['excluded'], panel=body['panel'])
            elif action == 'h3_confidence':
                result = await asyncio.to_thread(store.h3_confidence, folder, body['confidence'])
            elif action == 'h3_preset':
                result = await asyncio.to_thread(store.h3_preset, folder, page=body.get('page'), panel=body.get('panel'), settings=body.get('settings'))
            elif action in ('h3_save_draft', 'h3_restore_draft'):
                result = await asyncio.to_thread(store.h3_portable_draft, folder, body['clip'], body['revision'], restore=action=='h3_restore_draft')
            elif action == 'h3_skip_waiting':
                result = await asyncio.to_thread(store.h3_skip_waiting, folder, body['clip'])
            elif action in ('queue_start','queue_failed'):
                from .sam3d_funscript.folder_queue import FolderQueue
                queue=FolderQueue(store.root)
                if action=='queue_start':result=await asyncio.to_thread(queue.start,folder)
                else:result=await asyncio.to_thread(queue.failed_start,folder,body['ticket'],str(body.get('error','Queue submission failed.')))
            elif action in ('civitai_approve','civitai_reject','civitai_category'):
                from .sam3d_funscript.civitai_library import CivitaiLibrary
                from .sam3d_funscript.civitai_review import CivitaiReview
                review=CivitaiReview(CivitaiLibrary(store.root))
                if action=='civitai_approve':
                    result=await asyncio.to_thread(review.approve,folder,body['clip'],body.get('category',''),body['revision'],body.get('replace',False),body.get('expected'),compact=body.get('compact') is True)
                elif action=='civitai_category':
                    result=await asyncio.to_thread(review.categorize,folder,body['id'],body.get('clip'),body.get('category',''),body.get('client'))
                else:result=await asyncio.to_thread(review.reject,folder,body['clip'])
            elif action == 'ignore':
                result = await asyncio.to_thread(store.ignore, folder, body['clip'], body.get('ignored', True), body.get('note', ''), compact=body.get('compact') is True)
            elif action == 'approve':
                entry,_=await asyncio.to_thread(store.entry,folder,body['clip'])
                if entry.get('civitai_temporary'):raise ValueError('Review this temporary clip in the Civitai tab and choose its approval category.')
                result = await asyncio.to_thread(store.approve, folder, body['clip'], body['revision'], body.get('replace', False), body.get('expected'), compact=body.get('compact') is True)
            elif action == 'review':
                result = await asyncio.to_thread(store.review, folder, body['clip'], body.get('quality', 0), body.get('note', ''), body.get('audio_sync'), body.get('intensity'), compact=body.get('compact') is True, intensity_mode=body.get('intensity_mode'), tags=body.get('tags'))
            elif action in ('tags_start', 'tags_stop', 'tags_status'):
                from .sam3d_funscript.tag_jobs import TagJobs
                jobs = TagJobs(store.root)
                if action == 'tags_start':
                    result = await asyncio.to_thread(jobs.start, folder, body.get('clip_ids'), body.get('source', 'both'), body.get('frames', 1), body.get('threshold', .35), body.get('site', 'civitai.red'), force=body.get('force', False))
                else: result = await asyncio.to_thread(jobs.stop if action == 'tags_stop' else jobs.read, folder)
            elif action == 'review_audio_sync':
                result = await asyncio.to_thread(store.review_audio_sync, folder, body.get('clip_ids'), body.get('audio_sync'))
            elif action in ('dataset_status', 'dataset_upload'):
                from .sam3d_funscript.dataset_upload import DatasetUpload
                uploader = DatasetUpload(store.root)
                if action == 'dataset_status':
                    result = await asyncio.to_thread(uploader.read, folder)
                else:
                    options = {key: body[key] for key in ('encrypted', 'category', 'encryption_key', 'simulate', 'videos', 'include_videos', 'cleanup', 'cleanup_token') if key in body}
                    result = await asyncio.to_thread(uploader.start, folder, body.get('repo'), **options)
            elif action == 'intensity':
                result = await asyncio.to_thread(store.intensity_estimate, folder, body['clip'])
            elif action == 'auto_quality':
                # Older workspaces performed a read-only rating pass and cannot
                # refresh Main after a change. Only the updated client opts in.
                result = await asyncio.to_thread(store.assess_saved_draft, folder, body['clip'], select_sources=body.get('select_sources') is True)
                if result['auto_quality'].get('scenes') and not store.read(folder).get('kind')=='h3':
                    from .sam3d_funscript.tag_jobs import TagJobs
                    await asyncio.to_thread(TagJobs(store.root).enqueue,folder,body['clip'])
                result['entry'] = (await asyncio.to_thread(store.entry, folder, body['clip']))[0]
            elif action == 'manual_review':
                result = await asyncio.to_thread(store.defer_candidate, folder, body['clip'], body.get('signature'))
            elif action == 'lease':
                result = await asyncio.to_thread(store.hold_review, folder, body.get('clip'), body['client'])
            elif action == 'preset':
                result = await asyncio.to_thread(store.preset, folder, body.get('subfolder',''), body.get('settings'))
            elif action == 'versions':
                result = await asyncio.to_thread(store.versions, folder, body['clip'])
            elif action == 'version':
                result = await asyncio.to_thread(store.version, folder, body['clip'], body['version'])
            elif action == 'save_version':
                result = await asyncio.to_thread(store.save_version, folder, body['clip'], body['name'], body['revision'], body.get('quality',0), body.get('note',''))
            elif action == 'restore_version':
                result = await asyncio.to_thread(store.restore_version, folder, body['clip'], body['version'], body['revision'])
            elif action == 'rate_version':
                result = await asyncio.to_thread(store.rate_version, folder, body['clip'], body['version'],body['name'],body['quality'],body.get('note',''))
            elif action == 'issues':
                result = await asyncio.to_thread(store.issues, folder, body['clip'])
            elif action == 'pause':
                result = await asyncio.to_thread(store.pause_batch, folder)
            elif action == 'preflight':
                from .sam3d_funscript.folder_review import preflight
                needs_tracker=False if body.get('queue') is True else await asyncio.to_thread(store.needs_tracker,folder,body.get('subfolder',''),body.get('retry_failed') is True,body.get('clip_ids'),reprocess=body.get('reprocess') is True)
                method = 'sam3d'
                if body.get('queue') is True:
                    from .sam3d_funscript.folder_queue import FolderQueue
                    queued = await asyncio.to_thread(FolderQueue(store.root).read, folder)
                    method = queued.get('automatic_method', 'sam3d')
                result = {'ok': any(state.get('online') for state in server.scheduler.status.values()), 'errors': [] if any(state.get('online') for state in server.scheduler.status.values()) else ['Both workers are offline.'], 'warnings': [], 'checks': ['Main-first routing with secondary fallback']} if hasattr(server, 'scheduler') else await asyncio.to_thread(preflight, body.get('settings',{}), needs_tracker=needs_tracker, automatic_method=method)
            else:
                raise ValueError('Unknown folder action')
            return web.json_response(result)
        except PlanConflict as error:
            raise web.HTTPConflict(text=str(error))
        except (ValueError, TypeError, KeyError, OSError) as error:
            raise web.HTTPBadRequest(text=str(error))

    async def processing_state(request):
        try:
            state = await asyncio.to_thread(processing_store().read, request.match_info["session"])
        except ValueError as error:
            raise web.HTTPBadRequest(text=str(error))
        if state is None:
            raise web.HTTPNotFound(text="Queue the timeline node once to load its video.")
        return state

    @routes.get("/sam3d_funscript/timelines/{session}")
    async def processing_get(request):
        try:
            path = processing_store().directory(request.match_info['session']) / 'timeline.json'
        except ValueError as error:
            raise web.HTTPBadRequest(text=str(error))
        if not await asyncio.to_thread(path.is_file):
            raise web.HTTPNotFound(text="Queue the timeline node once to load its video.")
        # Stores replace their files atomically. Serve the saved snapshot directly:
        # FileResponse supplies an ETag and handles conditional reads off the loop.
        return web.FileResponse(path, headers={'Cache-Control': 'private, no-cache'})

    @routes.post("/sam3d_funscript/timelines/{session}")
    async def processing_save(request):
        request = request.clone(client_max_size=16 * 1024 * 1024)
        try:
            body = await request.json()
            from .sam3d_funscript.folder_store import editing_session
            def persist():
                with editing_session(request.match_info['session']):
                    return processing_store().save(request.match_info["session"], body["revision"], body["plan"])
            state = await asyncio.to_thread(persist)
            return web.json_response(state)
        except PlanConflict as error:
            raise web.HTTPConflict(text=str(error))
        except (ValueError, TypeError, KeyError) as error:
            raise web.HTTPBadRequest(text=str(error))

    @routes.get("/sam3d_funscript/timelines/{session}/video")
    async def processing_video(request):
        path = Path((await processing_state(request))["info"]["source"]["path"])
        if not path.is_file():
            raise web.HTTPNotFound(text="Source video moved; choose its new location in the workflow.")
        return web.FileResponse(path)

    @routes.post("/sam3d_funscript/timelines/{session}/cuts/edit")
    async def processing_edit_cut(request):
        from .sam3d_funscript.frame_index import frame_index
        from .sam3d_funscript.scene_cuts import edit_cut
        from .sam3d_funscript.reference import digest
        request = request.clone(client_max_size=4 * 1024 * 1024)
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError('Cut edit must be a JSON object.')
            state = await processing_state(request)
            if body['source_id'] != state['info']['source_id']:
                raise PlanConflict('The source video changed. Reload the timeline before editing cuts.')
            expected = digest(body['expected_cuts'])
            if expected != digest(state.get('scene_cuts')):
                raise PlanConflict('Cut markers changed in another tab or scan. Reload the markers and try again.')
            frame = body['frame']
            if type(frame) is not int or body['action'] not in ('add', 'remove'):
                raise ValueError('Choose a source frame and an add or remove action.')
            async with frame_index_slots:
                index = await asyncio.to_thread(frame_index, state['info'], processing_store().root / 'frame-index')
            if not index['first_frame'] < frame < index['end_frame']:
                raise ValueError('A cut must be inside the video, on the first frame of the new shot.')
            at = index['times_ms'][frame - index['first_frame']]
            result = edit_cut(state.get('scene_cuts'), body['source_id'], at, body['action'])
            from .sam3d_funscript.folder_store import editing_session
            with editing_session(state['session']):
                updated = processing_store().update_cuts(state['session'], body['source_id'], result,
                    {'stage': 'complete'}, expected=expected)
            return web.json_response(updated)
        except PlanConflict as error:
            raise web.HTTPConflict(text=str(error))
        except (ValueError, TypeError, KeyError, OSError) as error:
            raise web.HTTPBadRequest(text=str(error))

    @routes.post("/sam3d_funscript/timelines/{session}/cuts/import")
    async def processing_import_cuts(request):
        from .sam3d_funscript.edl import import_edl
        from .sam3d_funscript.frame_index import frame_index
        from .sam3d_funscript.reference import digest
        request = request.clone(client_max_size=4 * 1024 * 1024)
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError('EDL import must be a JSON object.')
            state = await processing_state(request)
            if body['source_id'] != state['info']['source_id']:
                raise PlanConflict('The source video changed. Reload the timeline before importing cuts.')
            preview = body.get('preview', True)
            if not isinstance(preview, bool):
                raise ValueError('Invalid import preview option.')
            if not preview and not isinstance(body.get('expected_cuts'), str):
                raise ValueError('Preview the EDL before importing its cuts.')
            async with frame_index_slots:
                index = await asyncio.to_thread(frame_index, state['info'], processing_store().root / 'frame-index')
            result = await asyncio.to_thread(import_edl, body['text'], state['info'], index,
                fps=body['fps'], start_timecode=body.get('start_timecode', ''), filename=body.get('filename', ''))
            if (await processing_state(request))['info']['source_id'] != result['source_id']:
                raise PlanConflict('The source video changed while reading the EDL. Reload the timeline.')
            if preview:
                return web.json_response({'cuts': result, 'expected_cuts': digest(state.get('scene_cuts'))})
            from .sam3d_funscript.folder_store import editing_session
            with editing_session(state['session']):
                updated = processing_store().update_cuts(state['session'], result['source_id'], result,
                    {'stage': 'complete'}, expected=body['expected_cuts'])
            return web.json_response(updated)
        except PlanConflict as error:
            raise web.HTTPConflict(text=str(error))
        except (ValueError, TypeError, KeyError, OSError) as error:
            raise web.HTTPBadRequest(text=str(error))

    @routes.get("/sam3d_funscript/timelines/{session}/thumbnail")
    async def processing_thumbnail(request):
        state = await processing_state(request)
        try:
            at = float(request.query.get("at_ms", "0"))
            if not math.isfinite(at):
                raise ValueError("Thumbnail time must be finite")
            at = max(float(Fraction(state["info"]["start"]) * 1000), min(at, state["info"]["end_ms"] - .001))
        except (ValueError, TypeError) as error:
            raise web.HTTPBadRequest(text=str(error))
        directory = processing_store().directory(state["session"]) / "thumbnails" / state["info"]["source_id"]
        # Versioned key avoids previously cached, millisecond-rounded thumbnails
        # that could show the frame after a fractional-rate boundary.
        path = directory / f"frame-{round(at * 1_000_000)}.jpg"

        def generate():
            from contextlib import closing
            import cv2
            from .sam3d_funscript.reference import decode
            info = {**state["info"], "start": str(Fraction(str(at)) / 1000), "duration": "0"}
            with closing(decode(info)) as frames:
                frame = next(frames, None)
            if frame is None:
                return False
            pixels = frame[0]
            small = cv2.resize(pixels, (192, max(1, round(pixels.shape[0] * 192 / pixels.shape[1]))), interpolation=cv2.INTER_AREA)
            okay, encoded = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 75])
            if not okay:
                return False
            directory.mkdir(parents=True, exist_ok=True)
            temporary = directory / f".{path.name}.{uuid.uuid4().hex}.tmp"
            temporary.write_bytes(encoded.tobytes())
            temporary.replace(path)
            return True

        if not path.is_file():
            async with thumbnail_slots:
                if not path.is_file() and not await asyncio.to_thread(generate):
                    raise web.HTTPNotFound(text="No source frame at this time")
        return web.FileResponse(path)

    @routes.get("/sam3d_funscript/timelines/{session}/frames")
    async def processing_frames(request):
        from .sam3d_funscript.frame_index import frame_index
        state = await processing_state(request)
        if request.query.get("source_id") != state["info"]["source_id"]:
            raise web.HTTPConflict(text="The source changed. Reload the timeline.")
        try:
            async with frame_index_slots:
                result = await asyncio.to_thread(frame_index, state["info"], processing_store().root / "frame-index")
            if (await processing_state(request))["info"]["source_id"] != result["source_id"]:
                raise web.HTTPConflict(text="The source changed while indexing frames. Reload the timeline.")
            return web.json_response(result)
        except (ValueError, OSError) as error:
            raise web.HTTPBadRequest(text=str(error))

    @routes.get("/sam3d_funscript/timelines/{session}/masks/{mask}/{frame}")
    async def processing_mask_frame(request):
        from contextlib import closing
        from .sam3d_funscript.reference_mask import MaskReader
        state = await processing_state(request)
        identifier = request.match_info["mask"]
        if not re.fullmatch(r"[a-f0-9]{24}", identifier): raise web.HTTPNotFound()
        root = processing_store().directory(state["session"]).resolve()
        path = (root / "masks" / identifier / "mask.json").resolve()
        if not path.is_relative_to(root) or not path.is_file(): raise web.HTTPNotFound()
        try:
            index = int(request.match_info["frame"])
            with closing(MaskReader(path)) as reader:
                if reader.manifest["info"]["source"] != state["info"]["source"]: raise web.HTTPNotFound()
                if not 0 <= index < len(reader.manifest["frames"]): raise web.HTTPNotFound()
                png = reader.png(index)
            return web.Response(body=png, content_type="image/png", headers={"Cache-Control": "no-cache"})
        except (ValueError, OSError, KeyError):
            raise web.HTTPNotFound()

    @routes.get("/sam3d_funscript/editors/{session}")
    async def editor_get(request):
        try:
            path = await asyncio.to_thread(editor_store().readable_path, request.match_info["session"])
        except ValueError as error:
            raise web.HTTPBadRequest(text=str(error))
        except OSError as error:
            raise web.HTTPServiceUnavailable(text='The saved draft is temporarily unavailable. Keep Motion Studio open and retry.') from error
        if path is None:
            return web.json_response(None, headers={'Cache-Control': 'no-store'})
        return web.FileResponse(path, headers={'Cache-Control': 'private, no-cache'})

    @routes.post("/sam3d_funscript/editors/{session}")
    async def editor_save(request):
        # Pose projects can exceed aiohttp's default 1 MB request limit.
        request = request.clone(client_max_size=512 * 1024 * 1024)
        try:
            text = await request.text()
            from .sam3d_funscript.folder_store import editing_session
            def persist():
                body = json.loads(text)
                with editing_session(request.match_info['session']):
                    state = editor_store().save(request.match_info["session"], body["project"], body["revision"])
                    return state['revision']
            revision = await asyncio.to_thread(persist)
            return web.json_response({"revision": revision})
        except (Conflict, PlanConflict) as error:
            raise web.HTTPConflict(text=str(error))
        except (ValueError, KeyError, TypeError) as error:
            raise web.HTTPBadRequest(text=str(error))
        except OSError as error:
            raise web.HTTPServiceUnavailable(text='Could not finish saving to the output drive. Your edits are kept in this tab; retry saving.') from error

    def project_path(request):
        name = request.match_info["project"]
        if not re.fullmatch(r"[\w.-]+_[0-9a-f]{12}", name):
            raise web.HTTPNotFound()
        root = (Path(folder_paths.get_output_directory()) / "sam3d_funscript").resolve()
        path = (root / name / "project.json").resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise web.HTTPNotFound()
        return path

    @routes.get("/sam3d_funscript/assets/{name}")
    async def asset(request):
        name = request.match_info["name"]
        if name == 'workspace-companion.mjs':
            return web.FileResponse(assets / name, headers={'Cache-Control': 'no-cache'})
        if name == "viewer-standalone.html":
            return web.Response(text=standalone_html(), content_type="text/html", headers={"Cache-Control": "no-cache"})
        if name not in ("llm-profiles.mjs", "category-audit.mjs", "series-builder.mjs", "series-builder.css", "category-manager.mjs", "category-manager.css", "folder-categories.mjs", "variant-mask.mjs", "folder-variants.mjs", "folder-variants.css", "folder-foley.mjs", "folder-upload.mjs", "folder-tags.mjs", "h3-project.mjs", "h3-project.css", "civitai-browser.mjs", "civitai-queue.mjs", "civitai-browser.css", "folder.html", "folder.js", "folder.css", "viewer.html", "viewer.js", "viewer.css", "curve.mjs", "curve-edit.mjs", "patterns.mjs", "audio-analysis.mjs", "audio-patterns.mjs", "audio-lane.mjs", "timeline.mjs", "editor-session.mjs", "viewport.mjs", "device-output.mjs", "reference.html", "reference.js", "reference.css", "reference-edit.mjs", "reference-mask.mjs", "stabilization-steps.mjs", "mesh-anchor.mjs", "video-preview.mjs", "processing-timeline.html", "processing-timeline.css", "processing-timeline.js", "processing-timeline-edit.mjs", "workspace.html", "workspace.css", "workspace.js", "workflow-host.mjs", "cut-markers.mjs", "cut-import.mjs", "timeline-layout.mjs", "frame-clock.mjs", "processing-state.mjs", "timeline-restore.mjs", "timeline-subject.mjs"):
            raise web.HTTPNotFound()
        # Module entry points and imported helpers must revalidate together after
        # an update. Heuristic caching can otherwise mix incompatible exports.
        return web.FileResponse(assets / name, headers={"Cache-Control": "no-cache"})

    @routes.get("/sam3d_funscript/reference-capabilities")
    async def reference_capabilities(request):
        return web.json_response({"keyframes": 1, "tracking_modes": ["online", "offline"], "timeline_stabilize": 1, "reference_masks": 1, "mask_anchors": 1, "image_motion": 1, "anchor_preview": 1, "timeline_scope": 1, "tracking_splits": 1, "subject_crop": 1, "automatic_scenes": 1, "automatic_point_tracking": 1, "automatic_stabilization": 1, "similarity_stabilization": 1, "orientation_stabilization": 1, "sam3_mask_seed": 1, "image_target": 1, "image_target_processing": 1}, headers={"Cache-Control": "no-store"})

    @routes.get('/sam3d_funscript/mask-seed-models')
    async def mask_seed_models(request):
        from .sam3d_funscript.mask_seed import core_models
        return web.json_response((await server.capabilities())['mask'] if hasattr(server, 'capabilities') else await asyncio.to_thread(core_models), headers={'Cache-Control': 'no-store'})

    def reference_path(request):
        identifier = request.match_info["reference"]
        if not re.fullmatch(r"[0-9a-f]{24}", identifier):
            raise web.HTTPNotFound()
        root = (Path(folder_paths.get_output_directory()) / "sam3d_funscript" / "reference").resolve()
        path = (root / identifier / "reference.json").resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise web.HTTPNotFound()
        return path

    @routes.get("/sam3d_funscript/reference/{reference}")
    async def reference_project(request):
        return web.FileResponse(reference_path(request), headers={"Cache-Control": "no-store"})

    @routes.get("/sam3d_funscript/reference/{reference}/frames")
    async def reference_frames(request):
        from .sam3d_funscript.frame_index import frame_index
        path = reference_path(request)
        info = json.loads(path.read_text())["info"]
        async with frame_index_slots:
            result = await asyncio.to_thread(frame_index, info, path.parent.parent / "frame-index")
        return web.json_response(result)

    @routes.get("/sam3d_funscript/reference/{reference}/video/{kind}")
    async def reference_video(request):
        manifest = reference_path(request)
        kind = request.match_info["kind"]
        if kind == "source":
            path = Path(json.loads(manifest.read_text())["info"]["source"]["path"])
        elif kind == "stabilized":
            path = manifest.with_name("stabilized.mp4")
        else:
            raise web.HTTPNotFound()
        if not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path)

    @routes.get("/sam3d_funscript/assets/device-previews/{name}")
    async def device_asset(request):
        name = request.match_info["name"]
        if name not in ("device-wireframes.mjs", "preview.html", "handy2.svg", "sr6.svg", "preview.svg"):
            raise web.HTTPNotFound()
        return web.FileResponse(assets / "device-previews" / name, headers={"Cache-Control": "no-cache"})

    @routes.get("/sam3d_funscript/projects/{project}")
    async def project(request):
        return web.FileResponse(project_path(request))

    def video_source(project_file):
        manifest = project_file.with_name("source.json")
        return json.loads(manifest.read_text()) if manifest.is_file() else load_project(project_file)["metadata"]["source"]

    @routes.get("/sam3d_funscript/video/{project}/reference")
    async def video_reference(request):
        project_file = project_path(request)
        preview = project_file.with_name("reference-preview.json")
        if preview.is_file():
            return web.FileResponse(preview)
        return web.json_response(reference_preview(video_source(project_file)))

    def preview_video_path(request):
        project_file = project_path(request)
        source = video_source(project_file)
        variant = request.query.get("variant", "stabilized")
        if variant == "original":
            original = project_file.with_name("original-source.json")
            if original.is_file():
                source = json.loads(original.read_text())
            else:
                comparison = reference_preview(source)
                if not comparison:
                    raise web.HTTPNotFound(text="This project has no reference stabilization source.")
                source = comparison["source"]
        elif variant != "stabilized":
            raise web.HTTPBadRequest(text="Unknown video variant")
        path = Path(source["path"])
        if path.suffix.lower() not in (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v") or not path.is_file():
            raise web.HTTPNotFound(text="Source video moved or unsupported; select a local file in the preview.")
        return path

    @routes.get("/sam3d_funscript/video/{project}/audio")
    async def video_audio(request):
        source = preview_video_path(request)
        directory = Path(folder_paths.get_output_directory()) / 'sam3d_funscript' / 'audio-previews'
        try:
            async with audio_slots:
                path, start_ms = await asyncio.to_thread(extract_video_audio, source, directory)
            return web.FileResponse(path, headers={'Content-Type': 'audio/wav', 'Cache-Control': 'no-cache',
                'X-S3F-Audio-Start-Ms': str(start_ms), 'X-S3F-Audio-Name': quote(source.name)})
        except (ValueError, OSError) as error:
            raise web.HTTPBadRequest(text=str(error))

    @routes.get("/sam3d_funscript/video/{project}")
    async def video(request):
        return web.FileResponse(preview_video_path(request))
