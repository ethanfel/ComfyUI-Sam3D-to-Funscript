"""Small ComfyUI execution boundary for the standalone CPU application."""
import json
import os
import shutil
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
import time
import uuid

from .motion_app.runtime import TASK_ROOT
from .sam3d_funscript.reference import atomic_json


class S3F_WorkspaceTask:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {'task_directory': ('STRING', {'default': ''}), 'task_id': ('STRING', {'default': ''})}}

    RETURN_TYPES = ('STRING',)
    FUNCTION = 'run'
    CATEGORY = 'motion/Workspace worker'
    OUTPUT_NODE = True

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return float('nan')

    def run(self, task_directory, task_id):
        import folder_paths
        task_id = str(uuid.UUID(task_id))
        directory = Path(task_directory).resolve()
        allowed = (Path(folder_paths.get_output_directory())/'sam3d_funscript'/'workspace_tasks').resolve()
        if directory.parent != allowed or directory.name != task_id:
            raise ValueError('Worker tasks must live in the configured shared workspace task directory.')
        receipt = directory/'receipt.json'
        if receipt.exists():
            return (str(receipt),)
        request = json.loads((directory/'request.json').read_text())
        if request.get('task_id') != task_id or request.get('protocol') != 1:
            raise ValueError('Invalid workspace task manifest.')
        token = TASK_ROOT.set(directory/'data')
        from .sam3d_funscript.folder_recovery import configure_recovery, recovery_directory
        configure_recovery(directory/'data', Path(folder_paths.get_user_directory())/'motion-worker-tasks'/task_id)
        recovery = recovery_directory(directory/'data')
        recovery.mkdir(parents=True, exist_ok=True)
        shared = directory/'data'/'folder_recovery'
        shared.mkdir(exist_ok=True)
        for database in shared.glob('*.sqlite3'):
            # Input snapshots are closed standalone files. SQLite stays on the
            # worker's local disk; SMB advisory locks are not SQLite locks.
            if database.name != 'folders.sqlite3':
                shutil.copy2(database, recovery/database.name)
        stop = threading.Event()
        def publish_databases():
            for database in recovery.glob('*.sqlite3'):
                if database.name == 'folders.sqlite3':
                    continue
                snapshot = recovery/(database.name+'.publish')
                with closing(sqlite3.connect(database, timeout=10)) as src, closing(sqlite3.connect(snapshot)) as dst:
                    src.backup(dst)
                temporary = shared/(database.name+'.publish')
                shutil.copyfile(snapshot, temporary)
                temporary.replace(shared/database.name)
        def progress():
            while not stop.wait(10):
                try: publish_databases()
                except Exception: pass  # Final publication surfaces any error.
        publisher = threading.Thread(target=progress, daemon=True)
        publisher.start()
        try:
            output = self.execute(request)
            stop.set(); publisher.join(); publish_databases()
            atomic_json(receipt, {'task_id': task_id, 'ui': output.get('ui', {}), 'result': output.get('summary'), 'finished': time.time()})
        except BaseException as error:
            stop.set(); publisher.join()
            try: publish_databases()
            except Exception: pass
            atomic_json(receipt, {'task_id': task_id, 'error': str(error) or type(error).__name__, 'finished': time.time()})
            raise
        finally:
            stop.set(); publisher.join()
            TASK_ROOT.reset(token)
        return {'ui': {'text': ['Workspace task finished']}, 'result': (str(receipt),)}

    def execute(self, request):
        import folder_paths
        import comfy.model_management
        check = comfy.model_management.throw_exception_if_processing_interrupted
        payload = request['payload']
        if request['kind'] == 'diagnostic':
            import torch
            device = comfy.model_management.get_torch_device()
            value = torch.arange(256, device=device, dtype=torch.float32).sum().item()
            for _ in range(min(60, max(0, int(payload.get('seconds', 1))))*10):
                check(); time.sleep(.1)
            return {'summary': {'device': str(device), 'sum': value, 'host': os.uname().nodename}}
        if request['kind'] == 'timeline':
            from comfy_api.latest._input_impl.video_types import VideoFromFile
            from .processing_nodes import S3F_ProcessingTimeline
            from .sam3d_funscript.folder_store import FolderStore
            folders = FolderStore(TASK_ROOT.get())
            entry = payload['entry']
            submitted = payload.get('submitted', {})
            submitted['vision_context'] = {'folder': payload['folder'], 'clip': payload['clip']}
            if submitted.get('image_target'):
                submitted['image_target'].update(folder=payload['folder'], clip=payload['clip'])
            preset = folders.clip_preset(payload['folder'], entry)
            if preset:
                submitted.setdefault('automatic_options', {})['folder_preset'] = preset
            options = payload.get('settings', {})
            detectors = folder_paths.get_filename_list('detection')
            trackers = folder_paths.get_filename_list('cotracker')
            model = options.get('model_file') or next((v for v in detectors if 'sam' in v.lower()), next(iter(detectors), ''))
            tracker = options.get('tracker_model') or next((name for name in trackers if 'online' in name), next(iter(trackers), 'cotracker3_scaled_online.pth'))
            return S3F_ProcessingTimeline().run(VideoFromFile(payload['source']), model,
                operation=payload.get('operation', 'automatic'), plan_json=json.dumps(submitted),
                sample_fps=options.get('sample_fps', 0), batch_size=options.get('batch_size', 8),
                tracker_model=tracker, use_cache=options.get('use_cache', True), cut_sensitivity=options.get('cut_sensitivity', 'normal'),
                unique_id='workspace', extra_pnginfo={'workflow': {'nodes': [{'id': 'workspace', 'type': 'S3F_FolderTimeline',
                    'properties': {'s3f_timeline_session': entry['timeline']}}]}})
        if request['kind'] == 'graph':
            from .foley_nodes import S3F_FoleyGenerate, S3F_SpeechBatch
            from .category_nodes import S3F_CategoryAudit
            from .series_nodes import S3F_SeriesBuilder
            from .variants_nodes import S3F_VideoVariant
            allowed = {cls.__name__: cls for cls in (S3F_FoleyGenerate, S3F_SpeechBatch, S3F_CategoryAudit, S3F_SeriesBuilder, S3F_VideoVariant)}
            graph = payload['graph']
            if len(graph) != 1:
                raise ValueError('A workspace library job must contain one operation.')
            node = next(iter(graph.values()))
            return allowed[node['class_type']]().run(**node['inputs'])
        raise ValueError('Unknown workspace task kind.')


def register_worker_routes(server):
    from .motion_app.worker_proxy import register_proxy
    register_proxy(server)
    from aiohttp import web
    import folder_paths

    @server.routes.get('/s3f-worker/info')
    async def info(request):
        import torch
        return web.json_response({'protocol': 1, 'gpu': torch.cuda.get_device_name() if torch.cuda.is_available() else 'CPU',
            'models': {'detection': folder_paths.get_filename_list('detection'), 'cotracker': folder_paths.get_filename_list('cotracker')},
            'shared_output': str(Path(folder_paths.get_output_directory())/'sam3d_funscript')})

    @server.routes.get('/s3f-worker/capabilities')
    async def capabilities(request):
        from .sam3d_funscript.foley_media import capabilities
        from .sam3d_funscript.mask_seed import core_models
        return web.json_response({'foley': capabilities(), 'mask': core_models()})
