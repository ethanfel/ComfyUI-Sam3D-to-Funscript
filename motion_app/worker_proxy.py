"""Once migrated, legacy workspace tabs use the same controller-owned state."""
import json
from pathlib import Path


def controller_url():
    path = Path(__file__).resolve().parent.parent/'motion-worker.json'
    if not path.is_file():
        return None
    return json.loads(path.read_text()).get('controller_url', '').rstrip('/') or None


def require_controller():
    from .runtime import TASK_ROOT
    url = controller_url()
    if url and TASK_ROOT.get() is None:
        raise ValueError('This library is managed by Motion Workspace. Process clips at '+url+'; existing drafts are kept.')


def register_proxy(server):
    from aiohttp import web, ClientSession, ClientTimeout, ClientError
    url = controller_url()
    if not url:
        return

    @web.middleware
    async def workspace_proxy(request, handler):
        if not request.path.startswith('/sam3d_funscript/') or request.path.startswith('/sam3d_funscript/h3/'):
            return await handler(request)
        headers = {key:value for key,value in request.headers.items() if key.lower() not in ('host','connection','content-length','origin','referer','transfer-encoding')}
        headers['Origin'] = url
        try:
            async with ClientSession(auto_decompress=False, timeout=ClientTimeout(total=None, sock_connect=5, sock_read=300)) as client:
                async with client.request(request.method, url+request.rel_url.path_qs, headers=headers,
                                          data=request.content if request.can_read_body else None, allow_redirects=False) as upstream:
                    response = web.StreamResponse(status=upstream.status, headers={key:value for key,value in upstream.headers.items() if key.lower() not in ('transfer-encoding','connection')})
                    await response.prepare(request)
                    async for chunk in upstream.content.iter_chunked(256*1024):
                        await response.write(chunk)
                    await response.write_eof()
                    return response
        except ClientError as error:
            raise web.HTTPServiceUnavailable(text='Motion Workspace is unavailable at '+url+'. Your saved state is kept.') from error

    server.app.middlewares.append(workspace_proxy)
