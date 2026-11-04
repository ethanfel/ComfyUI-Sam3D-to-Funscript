"""Category management and native-queue speech preparation."""
import asyncio
import time
from aiohttp import web

from .category_manager import CategoryManager
from .foley import source_stamp
from .processing_store import PlanConflict
from .speech_batch import SpeechBatch


async def submit(server, folder, job, node='S3F_SpeechBatch'):
    graph = {'speech':{'class_type':node,'inputs':{'folder':folder,'request_id':job['id']}}}
    if hasattr(server, "submit_graph"):
        return await server.submit_graph(graph, job["prompt_id"])
    import execution
    data = server.trigger_on_prompt({'prompt':graph,'prompt_id':job['prompt_id']})
    graph = data['prompt']; server.node_replace_manager.apply_replacements(graph)
    valid = await execution.validate_prompt(job['prompt_id'], graph, None)
    if not valid[0] or valid[3]: raise ValueError('Library workflow validation failed: '+str(valid[1] or valid[3]))
    extra = data.get('extra_data', {}); extra['create_time'] = int(time.time()*1000)
    sensitive = {key:extra.pop(key) for key in execution.SENSITIVE_EXTRA_DATA_KEYS if key in extra}
    number = server.number; server.number += 1
    server.prompt_queue.put((number,job['prompt_id'],graph,extra,valid[2],sensitive))


def register(server, store_factory):
    slots = asyncio.Lock()
    def active(): return {item[1] for group in server.prompt_queue.get_current_queue() for item in group}

    @server.routes.post('/sam3d_funscript/categories/{folder}/{action}')
    async def action(request):
        folder, operation = request.match_info['folder'], request.match_info['action']
        manager = CategoryManager(store_factory().root); batch = SpeechBatch(manager.folders.root)
        from .civitai_metadata import CivitaiMetadata
        metadata = CivitaiMetadata(manager.folders.root)
        try:
            body = await request.json()
            if not isinstance(body, dict): raise ValueError('Send a JSON object.')
            await asyncio.to_thread(manager.folders.read, folder)
            async with slots:
                if operation.startswith('audit_'):
                    from .category_audit import CategoryAudit
                    audit=CategoryAudit(manager.folders.root)
                    if operation=='audit_status': result=await asyncio.to_thread(audit.status,folder,active())
                    elif operation in ('audit_start','audit_retry','audit_refine'):
                        await asyncio.to_thread(audit.read,folder,active())
                        if operation=='audit_start': job=await asyncio.to_thread(audit.prepare,folder,body)
                        elif operation=='audit_refine': job=await asyncio.to_thread(audit.refine,folder,body)
                        else: job=await asyncio.to_thread(audit.retry,folder)
                        if job['stage']=='queued':
                            try: await submit(server,folder,job,'S3F_CategoryAudit')
                            except Exception as error:
                                await asyncio.to_thread(audit.update,folder,job['id'],stage='error',progress=str(error)[:700]);raise
                        result=dict(job=job)
                    elif operation=='audit_stop':
                        job=await asyncio.to_thread(audit.stop,folder)
                        server.prompt_queue.delete_queue_item(lambda item:item[1]==job.get('prompt_id'))
                        if job.get('prompt_id') not in active() and job['stage']=='stopping':
                            job=await asyncio.to_thread(audit.update,folder,job['id'],stage='stopped',progress='Stopped. Finished reviews are saved.')
                        result=dict(job=job)
                    elif operation=='audit_apply': result=await asyncio.to_thread(audit.apply,folder,body.get('job'),body.get('clips'))
                    elif operation=='audit_assign': result=await asyncio.to_thread(audit.assign,folder,body.get('job'),body.get('clip'),body.get('path'))
                    elif operation=='audit_create': result=await asyncio.to_thread(audit.create,folder,body.get('job'),body.get('proposal'))
                    elif operation=='audit_undo': result=await asyncio.to_thread(audit.undo,folder,body.get('history'))
                    else: raise ValueError('Unknown visual review operation.')
                elif operation == 'status':
                    job = await asyncio.to_thread(batch.read, folder, active())
                    result = await asyncio.to_thread(manager.status, folder); result['job'] = job
                elif operation == 'speech_status':
                    result = dict(job=await asyncio.to_thread(batch.read, folder, active()))
                elif operation == 'rules':
                    result = await asyncio.to_thread(manager.rules,folder)
                    result['job'] = await asyncio.to_thread(batch.read,folder,active())
                elif operation == 'tag_scores':
                    from .civitai_library import CivitaiLibrary
                    listing, _, _ = await asyncio.to_thread(manager.material,folder)
                    clips=body.get('clip_ids')
                    if not isinstance(clips,list) or any(not isinstance(clip,str) for clip in clips):raise ValueError('Choose clips to cache.')
                    if set(clips)-{entry['id'] for entry in listing['entries']}:raise PlanConflict('Some selected clips changed. Refresh the library.')
                    identifiers={entry['civitai_tag_id'] for entry in listing['entries'] if entry['id'] in clips and entry['civitai_tag_id']}
                    result=dict(tag_job=await asyncio.to_thread(metadata.start,folder,identifiers,body.get('site','civitai.red'),CivitaiLibrary(manager.folders.root).token(),tags_only=True))
                elif operation == 'tag_stop':
                    job=await asyncio.to_thread(metadata.status,folder)
                    if job.get('kind')!='tags':raise ValueError('No tag-score batch to stop.')
                    result=dict(tag_job=await asyncio.to_thread(metadata.stop,folder))
                elif operation == 'save': result = await asyncio.to_thread(manager.save, folder, body)
                elif operation == 'duplicate': result = await asyncio.to_thread(manager.duplicate, folder, body)
                elif operation == 'learn': result = await asyncio.to_thread(manager.learn, folder, exclude_id=body.get('exclude_id'), exclude_path=body.get('exclude_path'), exclude_paths=body.get('exclude_paths'))
                elif operation == 'delete': result = await asyncio.to_thread(manager.delete, folder, body)
                elif operation == 'preview': result = dict(items=await asyncio.to_thread(manager.preview, folder, body.get('clip_ids')))
                elif operation == 'apply': result = await asyncio.to_thread(manager.apply, folder, body.get('items'))
                elif operation == 'assign': result = await asyncio.to_thread(manager.assign, folder, body.get('clip_ids'), body.get('category'), remove=body.get('remove',False))
                elif operation == 'transcript':
                    _, path = await asyncio.to_thread(manager.folders.entry, folder, body.get('clip'))
                    timing=await asyncio.to_thread(manager.speech.latest, folder, body['clip'], source_stamp(path))
                    state=await asyncio.to_thread(manager.folders.read,folder)
                    translated=await asyncio.to_thread(manager.sorting_transcripts,folder,state,{body['clip']:timing}) if timing else {}
                    result = dict(timing=translated.get(body['clip']))
                elif operation in ('transcribe','retry'):
                    await asyncio.to_thread(batch.read, folder, active())
                    job = await asyncio.to_thread(batch.retry, folder) if operation == 'retry' else await asyncio.to_thread(batch.prepare, folder, body)
                    if job['stage'] == 'queued':
                        try: await submit(server, folder, job)
                        except Exception as error:
                            await asyncio.to_thread(batch.update, folder, job['id'], stage='error', progress=str(error)[:700]); raise
                    result = dict(job=job)
                elif operation == 'stop':
                    job = await asyncio.to_thread(batch.stop, folder)
                    server.prompt_queue.delete_queue_item(lambda item:item[1]==job.get('prompt_id'))
                    if job.get('prompt_id') not in active() and job.get('stage')=='stopping':
                        await asyncio.to_thread(batch.update, folder, job['id'], stage='stopped', progress='Stopped. Completed transcripts are saved.')
                    result = dict(job=await asyncio.to_thread(batch.read, folder))
                else: raise ValueError('Unknown category operation.')
            if operation in ('status','rules','speech_status'):
                result['tag_job']=await asyncio.to_thread(metadata.status,folder)
            return web.json_response(result, headers={'Cache-Control':'no-store'})
        except PlanConflict as error: raise web.HTTPConflict(text=str(error))
        except (ValueError, OSError, KeyError, TypeError, RuntimeError) as error: raise web.HTTPBadRequest(text=str(error))
