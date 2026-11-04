"""Controller-owned library context for the Civitai companion."""
import asyncio
import json
from pathlib import Path

from aiohttp import web


class CompanionLibraries:
    def __init__(self, host):
        self.host = host

    def available(self):
        result = []
        for path in (self.host.root/'folders').glob('*.json'):
            value = json.loads(path.read_text())
            if value.get('kind') != 'h3' and Path(value['root']).is_dir():
                result.append(dict(folder=path.stem, root=value['root']))
        return result

    def select(self, folder):
        value = self.host.folders.read(folder)
        if value.get('kind') == 'h3' or not Path(value['root']).is_dir():
            raise ValueError('Choose an available video library.')
        self.host.jobs.save_setting('companion_folder', folder)

    def current(self):
        folder = self.host.jobs.setting('companion_folder')
        if folder:
            try:
                value = self.host.folders.read(folder)
                if value.get('kind') == 'h3' or not Path(value['root']).is_dir():
                    raise ValueError('Unavailable library.')
            except (ValueError, OSError) as error:
                raise ValueError('The selected library is unavailable. Choose a library in Motion Workspace.') from error
            return dict(folder=folder, root=value['root'], ready=True)
        available = self.available()
        return dict(**available[0], ready=True) if len(available) == 1 else None


def register(host):
    # ComfyUI's PromptServer does not own controller library preferences.
    if not all(hasattr(host, name) for name in ('config', 'jobs', 'folders', 'root')):
        return
    libraries = CompanionLibraries(host)

    @host.routes.get('/sam3d_funscript/companion')
    async def context(request):
        error = None
        try:
            library = await asyncio.to_thread(libraries.current)
        except (ValueError, OSError) as failure:
            library, error = None, str(failure)
        return web.json_response({'app':'motion-workspace', 'url':f'{request.scheme}://{request.host}/', 'capabilities':{'clip_status':True},
            'library':library, 'error':error or (None if library else 'Choose a library in Motion Workspace.')},
            headers={'Cache-Control':'no-store'})

    @host.routes.post('/sam3d_funscript/companion')
    async def select(request):
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError('Choose a library in Motion Workspace.')
        await asyncio.to_thread(libraries.select, body.get('folder'))
        return web.json_response({'selected':body['folder']}, headers={'Cache-Control':'no-store'})
