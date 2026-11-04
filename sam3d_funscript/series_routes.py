"""Series settings, results and native-queue visual analysis."""
import asyncio
import time
from aiohttp import web

from .processing_store import PlanConflict
from .series_builder import SeriesBuilder


async def submit(server, folder, job):
    graph={'series':{'class_type':'S3F_SeriesBuilder','inputs':{'folder':folder,'request_id':job['id']}}}
    if hasattr(server, "submit_graph"):
        return await server.submit_graph(graph, job["prompt_id"])
    import execution
    data=server.trigger_on_prompt({'prompt':graph,'prompt_id':job['prompt_id']});graph=data['prompt']
    server.node_replace_manager.apply_replacements(graph)
    valid=await execution.validate_prompt(job['prompt_id'],graph,None)
    if not valid[0] or valid[3]:raise ValueError('Series workflow validation failed: '+str(valid[1] or valid[3]))
    extra=data.get('extra_data',{});extra['create_time']=int(time.time()*1000)
    sensitive={key:extra.pop(key) for key in execution.SENSITIVE_EXTRA_DATA_KEYS if key in extra}
    number=server.number;server.number+=1
    server.prompt_queue.put((number,job['prompt_id'],graph,extra,valid[2],sensitive))


def register(server, store_factory):
    slots=asyncio.Lock()
    def active():return {item[1] for group in server.prompt_queue.get_current_queue() for item in group}

    @server.routes.post('/sam3d_funscript/series/{folder}/{action}')
    async def action(request):
        folder,operation=request.match_info['folder'],request.match_info['action']
        builder=SeriesBuilder(store_factory().root)
        try:
            body=await request.json()
            if not isinstance(body,dict):raise ValueError('Send a JSON object.')
            await asyncio.to_thread(builder.folders.read,folder)
            async with slots:
                job=await asyncio.to_thread(builder.read,folder,active())
                if operation=='status':result=await asyncio.to_thread(builder.status,folder)
                elif operation=='progress':result=dict(job=job)
                elif operation=='settings':result=dict(settings=await asyncio.to_thread(builder.save,folder,body))
                elif operation=='authors':result=await asyncio.to_thread(builder.fetch_authors,folder)
                elif operation in ('start','retry'):
                    job=await asyncio.to_thread(builder.prepare,folder,body) if operation=='start' else await asyncio.to_thread(builder.retry,folder)
                    if job['stage']=='queued':
                        try:await submit(server,folder,job)
                        except Exception as error:
                            await asyncio.to_thread(builder.update,folder,job['id'],stage='error',progress=str(error)[:600]);raise
                    result=dict(job=job)
                elif operation=='stop':
                    job=await asyncio.to_thread(builder.stop,folder)
                    server.prompt_queue.delete_queue_item(lambda item:item[1]==job.get('prompt_id'))
                    if job.get('prompt_id') not in active() and job['stage']=='stopping':
                        await asyncio.to_thread(builder.update,folder,job['id'],stage='stopped')
                    result=dict(job=await asyncio.to_thread(builder.read,folder))
                elif operation=='create':result=await asyncio.to_thread(builder.create,folder,body.get('job'),body.get('groups'))
                else:raise ValueError('Unknown series action.')
                if operation in ('status','progress'):
                    result['metadata_job']=await asyncio.to_thread(builder.library.metadata.status,folder)
            return web.json_response(result,headers={'Cache-Control':'no-store'})
        except PlanConflict as error:raise web.HTTPConflict(text=str(error))
        except (ValueError,TypeError,KeyError,OSError,RuntimeError) as error:raise web.HTTPBadRequest(text=str(error))
