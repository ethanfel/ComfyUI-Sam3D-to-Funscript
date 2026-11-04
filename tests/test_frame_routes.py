"""Real HTTP frame/thumbnail handlers with neutral media; no ComfyUI or GPU job."""
import importlib
import asyncio
import sys
import types
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import av
import cv2
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import numpy as np
import torch  # Keep native modules outside the temporary sys.modules fixture.

from sam3d_funscript.processing_store import ProcessingStore
from sam3d_funscript.reference import source_info, atomic_json


class FrameRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.video = self.root / 'source.mp4'
        with av.open(str(self.video), 'w') as out:
            stream = out.add_stream('libx264', rate=30)
            stream.width, stream.height, stream.pix_fmt = 64, 48, 'yuv420p'
            for i in range(6):
                # Solid colors let us verify which exact frame thumbnail decoding chose.
                image = np.zeros((48, 64, 3), np.uint8)
                image[:, :, i % 3] = 240
                for packet in stream.encode(av.VideoFrame.from_ndarray(image, format='rgb24')):
                    out.mux(packet)
            for packet in stream.encode():
                out.mux(packet)
        self.session = 'a' * 32
        self.info = source_info(self.video)
        self.store = ProcessingStore(self.root / 'sam3d_funscript' / 'processing')
        self.store.prepare(self.session, self.info)
        self.base = '/sam3d_funscript/timelines/' + self.session
        package = types.ModuleType('frame_route_fixture')
        package.__path__ = [str(Path(__file__).resolve().parents[1])]
        folders = types.ModuleType('folder_paths')
        folders.get_output_directory = lambda: str(self.root)
        folders.get_user_directory = lambda: str(self.root / 'user')
        server = types.ModuleType('server')
        server.PromptServer = types.SimpleNamespace(instance=types.SimpleNamespace(routes=web.RouteTableDef()))
        modules = patch.dict(sys.modules, {'frame_route_fixture': package, 'folder_paths': folders, 'server': server})
        modules.start()
        self.addCleanup(modules.stop)
        module = importlib.import_module('frame_route_fixture.routes')
        module.register_routes()
        self.addCleanup(lambda: [sys.modules.pop(k, None) for k in list(sys.modules) if k.startswith('frame_route_fixture')])
        app = web.Application()
        app.add_routes(server.PromptServer.instance.routes)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_foley_module_is_served_with_revalidation(self):
        for name in ('folder-foley.mjs','folder-categories.mjs'):
            response = await self.client.get('/sam3d_funscript/assets/'+name)
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers['Cache-Control'], 'no-cache')
            self.assertIn('export function ', await response.text())

    async def test_foley_queue_is_idempotent_cancellable_and_separate_from_review(self):
        from frame_route_fixture.sam3d_funscript.folder_store import FolderStore
        from frame_route_fixture.sam3d_funscript.foley import DEFAULTS
        store=FolderStore(self.root/'sam3d_funscript'); listing=store.prepare(str(self.root),False)
        folder,clip=listing['folder'],listing['entries'][0]['id']; queued=[]
        server=sys.modules['server'].PromptServer.instance
        server.prompt_queue=types.SimpleNamespace(get_current_queue=lambda:([],queued),delete_queue_item=lambda predicate:queued.__setitem__(slice(None),[item for item in queued if not predicate(item)]))
        async def submit(owner,folder_id,clip_id,job): queued.append((0,job['prompt_id']))
        base=f'/sam3d_funscript/foley/{folder}/{clip}'
        with patch('frame_route_fixture.sam3d_funscript.foley_routes.submit',side_effect=submit) as enqueue, patch('frame_route_fixture.sam3d_funscript.foley_media.capabilities',return_value={'available':True,'models':{}}) as models:
            response=await self.client.post(base+'/save',json={'settings':DEFAULTS,'mode':'inner_voice','speech':'A quiet thought.','instruction':'Room ambience','prompt':'Soft room sounds.'})
            self.assertEqual(response.status,200)
            first=await (await self.client.post(base+'/prompt',json={'request_id':'a'*32})).json()
            second=await (await self.client.post(base+'/prompt',json={'request_id':'a'*32})).json()
            self.assertEqual(first['job']['id'],second['job']['id']); self.assertEqual(enqueue.call_count,1)
            self.assertEqual(first['job']['mode'],'inner_voice');self.assertEqual(first['job']['speech'],'A quiet thought.')
            response=await self.client.post(base+'/prompt',json={'request_id':'b'*32}); self.assertEqual(response.status,409)
            status=await (await self.client.post(base+'/status',json={})).json(); self.assertEqual(status['job']['state'],'queued')
            self.assertIn('capabilities',status);models.reset_mock()
            status=await (await self.client.post(base+'/status',json={'models':False})).json()
            self.assertNotIn('capabilities',status);models.assert_not_called()
            status=await (await self.client.post(base+'/status',json={'models':True})).json()
            self.assertIn('capabilities',status);models.assert_called_once()
            stopped=await (await self.client.post(base+'/stop',json={})).json(); self.assertEqual(stopped['job']['state'],'stopped'); self.assertEqual(queued,[])
            retried=await (await self.client.post(base+'/retry',json={})).json(); self.assertEqual(retried['job']['id'],'a'*32); self.assertEqual(enqueue.call_count,2)
            self.assertEqual(retried['job']['mode'],'inner_voice');self.assertEqual(retried['job']['speech'],'A quiet thought.')
            await self.client.post(base+'/stop',json={})
            with patch('frame_route_fixture.sam3d_funscript.foley_media.validate_models') as validate_models:
                speech=await (await self.client.post(base+'/transcribe',json={'request_id':'c'*32})).json()
                self.assertEqual(speech['job']['kind'],'transcribe');self.assertEqual(speech['job']['state'],'queued')
                self.assertTrue(speech['speech_timing_supported']);validate_models.assert_not_called()
                repeated=await (await self.client.post(base+'/transcribe',json={'request_id':'c'*32})).json()
                self.assertEqual(repeated['job']['id'],speech['job']['id']);self.assertEqual(enqueue.call_count,3)
                await self.client.post(base+'/stop',json={});self.assertFalse(queued)
            self.assertEqual(store.read(folder)['decisions'],{})

    async def test_foley_category_route_keeps_source_and_default(self):
        import hashlib
        from frame_route_fixture.sam3d_funscript.folder_store import FolderStore
        from frame_route_fixture.sam3d_funscript.foley import source_stamp
        store=FolderStore(self.root/'sam3d_funscript');listing=store.prepare(str(self.root),False)
        folder,clip=listing['folder'],listing['entries'][0]['id']
        _,video=store.entry(folder,clip);take='c'*32
        audio=store.root/'foley'/folder/clip/take/'audio.flac';audio.parent.mkdir(parents=True);audio.write_bytes(b'fixture')
        state=store.read(folder);state['foley']={'clips':{clip:{'selected':take,'takes':[dict(id=take,source=source_stamp(video),sha256=hashlib.sha256(b'fixture').hexdigest())]}}};store.write(state)
        url=f'/sam3d_funscript/foley/{folder}/{clip}/category'
        response=await self.client.post(url,json={'take':take,'category':'Sound/Rain'})
        self.assertEqual(response.status,200);body=await response.json()
        self.assertEqual(body['takes'][0]['category_paths'],['Sound/Rain']);self.assertEqual(body['selected'],take)
        response=await self.client.post(url,json={'take':take,'category':'../escape'})
        self.assertEqual(response.status,400)
        response=await self.client.post(url,json={'take':take,'category':'Sound/Rain','remove':True})
        self.assertEqual(response.status,200);body=await response.json()
        self.assertEqual(body['takes'][0]['category_paths'],[]);self.assertEqual(body['selected'],take)
        self.assertTrue(video.is_file());self.assertFalse((self.root/'Sound').exists())
        response=await self.client.post(url.replace('/category','/delete'),json={'take':'../escape'})
        self.assertEqual(response.status,400);self.assertTrue(audio.exists())
        response=await self.client.post(url.replace('/category','/delete'),json={'take':take})
        self.assertEqual(response.status,200);body=await response.json()
        self.assertTrue(body['delete_supported']);self.assertEqual(body['takes'],[]);self.assertIsNone(body['selected'])
        self.assertFalse(audio.parent.exists());self.assertTrue(video.is_file())

    async def test_saved_editor_and_timeline_are_conditional_file_snapshots(self):
        from frame_route_fixture.sam3d_funscript.editor import EditorStore
        from frame_route_fixture.sam3d_funscript.processing_store import ProcessingStore as RouteStore
        editors=EditorStore(self.root/'sam3d_funscript');session='b'*32
        state={'revision':1,'project':{'neutral':'x'*100000}}
        editors.write(session,state)
        url='/sam3d_funscript/editors/'+session
        with patch.object(EditorStore,'read',side_effect=AssertionError('GET must not parse the project')):
            response=await self.client.get(url);self.assertEqual(response.status,200)
            tag=response.headers['ETag'];self.assertEqual(await response.json(),state)
            response=await self.client.get(url,headers={'If-None-Match':tag})
            self.assertEqual(response.status,304);self.assertEqual(await response.read(),b'')
            state['revision']=2;editors.write(session,state)
            response=await self.client.get(url,headers={'If-None-Match':tag})
            self.assertEqual(response.status,200);self.assertEqual((await response.json())['revision'],2)
            self.assertNotEqual(response.headers['ETag'],tag)
        with patch.object(RouteStore,'read',side_effect=AssertionError('GET must not parse the plan')):
            response=await self.client.get(self.base);tag=response.headers['ETag'];await response.read()
            response=await self.client.get(self.base,headers={'If-None-Match':tag});self.assertEqual(response.status,304)
            state=self.store.read(self.session);state['revision']+=1;self.store.write(state)
            response=await self.client.get(self.base,headers={'If-None-Match':tag});self.assertEqual(response.status,200)
            self.assertEqual((await response.json())['revision'],state['revision'])
        response=await self.client.get('/sam3d_funscript/editors/'+'c'*32)
        self.assertIsNone(await response.json())

    async def test_editor_save_does_not_block_other_requests(self):
        from frame_route_fixture.sam3d_funscript.editor import EditorStore
        entered=threading.Event();release=threading.Event();threads=[]
        def save(*args):
            threads.append(threading.get_ident());entered.set()
            if not release.wait(5):raise RuntimeError('Save did not run in a worker')
            return {'revision':2}
        with patch.object(EditorStore,'save',side_effect=save):
            pending=asyncio.create_task(self.client.post('/sam3d_funscript/editors/'+'b'*32,json={'project':{},'revision':1}))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait,2))
                response=await asyncio.wait_for(self.client.get('/sam3d_funscript/reference-capabilities'),1)
                self.assertEqual(response.status,200);await response.read()
                self.assertNotEqual(threads[0],threading.get_ident())
            finally:release.set()
            response=await pending;self.assertEqual(await response.json(),{'revision':2})

    async def test_editor_storage_failures_preserve_edits_and_return_retryable_status(self):
        from frame_route_fixture.sam3d_funscript.editor import EditorStore
        url='/sam3d_funscript/editors/'+'b'*32
        with patch.object(EditorStore,'save',side_effect=PermissionError('Network rename denied')):
            response=await self.client.post(url,json={'project':{},'revision':1})
            self.assertEqual(response.status,503)
            self.assertIn('edits are kept',await response.text())
        with patch.object(EditorStore,'readable_path',side_effect=OSError('Snapshot needs recovery')):
            response=await self.client.get(url)
            self.assertEqual(response.status,503)
            self.assertIn('Keep Motion Studio open',await response.text())

    async def test_editor_get_recovers_completed_network_save_before_serving_snapshot(self):
        from frame_route_fixture.sam3d_funscript.editor import EditorStore,blank_project
        store=EditorStore(self.root/'sam3d_funscript');session='b'*32
        state=store.save(session,blank_project({'source':{'path':'neutral.mp4'},'duration_ms':2000}),0)
        path=store.path(session);path.replace(path.with_suffix('.tmp'))
        response=await self.client.get('/sam3d_funscript/editors/'+session)
        self.assertEqual(response.status,200)
        self.assertEqual(await response.json(),state)

    async def test_dataset_upload_routes_and_asset(self):
        from frame_route_fixture.sam3d_funscript.folder_store import FolderStore
        from frame_route_fixture.sam3d_funscript.dataset_upload import DatasetUpload
        store = FolderStore(self.root / 'sam3d_funscript')
        listing = store.prepare(str(self.root), False)
        self.assertTrue(listing['dataset_upload'])
        url = '/sam3d_funscript/folders/' + listing['folder']
        with patch('frame_route_fixture.sam3d_funscript.dataset_upload.credentials', return_value=dict(available=True, authenticated=True)):
            response = await self.client.post(url + '/dataset_status', json={})
            self.assertEqual(response.status, 200, await response.text())
            state = await response.json()
            self.assertEqual((state['job']['stage'], state['use_folder_approval']), ('idle', True))
            self.assertNotIn('token', state)
        with patch.object(DatasetUpload, 'start', return_value={'job': {'stage': 'building'}}) as start:
            for body in ({'repo': 'tester/example'}, {'repo': 'tester/example', 'use_folder_approval': False}):
                start.reset_mock()
                response = await self.client.post(url + '/dataset_upload', json=body)
                self.assertEqual(response.status, 200, await response.text())
                start.assert_called_once_with(listing['folder'], 'tester/example')
            options = dict(encrypted=True, category='Example month', encryption_key='synthetic-route-test-key', simulate=True)
            start.reset_mock()
            response = await self.client.post(url + '/dataset_upload', json={'repo': '', **options})
            self.assertEqual(response.status, 200, await response.text())
            start.assert_called_once_with(listing['folder'], '', **options)
            options = dict(videos=True, encrypted=True, encryption_key='synthetic-video-route-key', simulate=True)
            start.reset_mock()
            response = await self.client.post(url + '/dataset_upload', json={'repo': '', **options})
            self.assertEqual(response.status, 200, await response.text())
            start.assert_called_once_with(listing['folder'], '', **options)
        response = await self.client.get('/sam3d_funscript/assets/folder-upload.mjs')
        self.assertEqual(response.status, 200, await response.text())

    async def test_h3_routes_cover_unrendered_images_exclusions_and_confidence(self):
        from test_h3_project import project_fixture
        from frame_route_fixture.sam3d_funscript.folder_store import FolderStore
        project = self.root / 'H3'; project_fixture(project, self.video)
        store = FolderStore(self.root / 'sam3d_funscript')
        listing = store.prepare(str(project), kind='h3'); folder = listing['folder']
        url = '/sam3d_funscript/folders/' + folder
        response = await self.client.post(url + '/h3_exclude_page', json={'page':'page_0003','excluded':True})
        self.assertEqual(response.status,200,await response.text())
        self.assertEqual((await response.json())['h3']['excluded_pages'],['page_0003'])
        from frame_route_fixture.sam3d_funscript.h3_project import set_confidence
        worker_threads = []
        def save_confidence(*args):
            worker_threads.append(threading.get_ident())
            return set_confidence(*args)
        with patch('frame_route_fixture.sam3d_funscript.h3_project.set_confidence',side_effect=save_confidence):
            response = await self.client.post(url + '/h3_confidence', json={'confidence':.25})
        self.assertEqual(response.status,200,await response.text())
        self.assertEqual((await response.json())['h3']['confidence'],.25)
        self.assertEqual(len(worker_threads),1)
        self.assertNotEqual(worker_threads[0],threading.get_ident(),'Project writes must not block the event loop')
        response = await self.client.post(url + '/h3_confidence', json={'confidence':False})
        self.assertEqual(response.status,400)
        base = '/sam3d_funscript/h3/' + folder
        response = await self.client.get(base + '/image?page=page_0003')
        self.assertEqual(response.status,200,await response.text() if response.status!=200 else '')
        self.assertEqual(response.content_type,'image/png')
        response = await self.client.get(base + '/image?page=../../project.json')
        self.assertEqual(response.status,400)
        with patch('frame_route_fixture.sam3d_funscript.h3_project.probe',return_value={'samples':[]}) as probe:
            response = await self.client.post(base + '/probe',json={'panel':'page_0001_panel_001'})
            self.assertEqual(response.status,200,await response.text())
            self.assertEqual(probe.call_args.args[0].name,'clean_reference.png')
            self.assertEqual(probe.call_args.args[1],.25)
        for name in ('h3-project.mjs','h3-project.css'):
            response = await self.client.get('/sam3d_funscript/assets/'+name)
            self.assertEqual(response.status,200,await response.text())

    async def test_h3_refresh_bypasses_cached_takes(self):
        from test_h3_project import project_fixture
        from frame_route_fixture.sam3d_funscript.folder_store import FolderStore
        project = self.root / 'H3'; project_fixture(project, self.video)
        store = FolderStore(self.root / 'sam3d_funscript')
        listing = store.prepare(str(project), kind='h3')
        (project / listing['entries'][0]['name']).with_name('render.json').unlink()
        response = await self.client.get('/sam3d_funscript/folders/' + listing['folder'] + '?refresh=1')
        self.assertEqual(response.status,200,await response.text())
        self.assertEqual(len((await response.json())['entries']),3)

    async def test_temporary_approval_and_next_open_use_compact_routes(self):
        from frame_route_fixture.sam3d_funscript.folder_store import FolderStore
        from frame_route_fixture.sam3d_funscript.video import fingerprint
        library=self.root/'library';staging=library/'.s3f-civitai-review/123';staging.mkdir(parents=True)
        video=staging/'Creator_civitai_123_original.mp4';video.write_bytes(self.video.read_bytes())
        store=FolderStore(self.root/'sam3d_funscript');listing=store.prepare(str(library))
        folder=listing['folder'];entry=listing['entries'][0];clip=entry['id']
        state=store.read(folder);state['civitai']={clip:dict(id='123',name=entry['name'],source=fingerprint(video),temporary=True,state='local')};store.write(state)
        store.open(folder,clip);editor=store.editors.read(entry['editor_session'])
        with patch.object(FolderStore,'scan',side_effect=AssertionError('Approval must not scan the library')):
            response=await self.client.post(f'/sam3d_funscript/folders/{folder}/civitai_approve',
                json=dict(clip=clip,category='Final',revision=editor['revision'],compact=True))
            self.assertEqual(response.status,200,await response.text());result=await response.json()
            self.assertTrue(result['listing']['partial']);self.assertEqual(len(result['listing']['entries']),1)
            self.assertEqual(result['listing']['entries'][0]['status'],'approved')
            response=await self.client.post(f'/sam3d_funscript/folders/{folder}/open',json={'clip':clip})
            self.assertEqual(response.status,200,await response.text())
            self.assertEqual((await response.json())['name'],'Final/'+video.name)

    async def test_folder_poll_returns_unchanged_without_scanning(self):
        from frame_route_fixture.sam3d_funscript.folder_store import FolderStore
        store = FolderStore(self.root / 'sam3d_funscript')
        listing = store.prepare(str(self.root), False)
        url = '/sam3d_funscript/folders/' + listing['folder']
        with patch('frame_route_fixture.sam3d_funscript.folder_store.time.monotonic', return_value=120):
            first = await self.client.get(url)
            self.assertEqual(first.status, 200)
            token = (await first.json())['poll_token']
            with patch.object(FolderStore, 'scan', side_effect=AssertionError('Idle polling must not scan')):
                response = await self.client.get(url, params={'poll': token})
                self.assertEqual(response.status, 304)
                self.assertEqual(await response.read(), b'')
            response = await self.client.get(url, params={'poll': token, 'refresh': '1'})
            self.assertEqual(response.status, 200, await response.text())

    async def test_folder_compact_routes_do_not_scan_known_clips(self):
        from frame_route_fixture.sam3d_funscript.folder_store import FolderStore, ACTIVE
        store = FolderStore(self.root / 'sam3d_funscript')
        listing = store.prepare(str(self.root), False)
        entry = listing['entries'][0]; clip = entry['id']
        url = '/sam3d_funscript/folders/' + listing['folder']
        store.open(listing['folder'], clip)
        editor = store.editors.read(entry['editor_session'])
        with patch.object(FolderStore, 'scan', side_effect=AssertionError('Unnecessary library scan')):
            response = await self.client.post(url + '/auto_quality', json={'clip': clip})
            self.assertEqual(response.status, 200, await response.text())
            suggestion = await response.json()
            self.assertEqual((suggestion['clip'], suggestion['auto_quality']['level']), (clip, 0))
            self.assertNotIn('entries', suggestion, 'Analysis returns only derived metadata for this clip')
            with patch.dict(ACTIVE, {entry['timeline']: -1}):
                response = await self.client.post(url + '/auto_quality', json={'clip': clip})
                self.assertEqual(response.status, 409, await response.text())
            state=store.read(listing['folder']);state['decisions'][clip]['batch_result']='ready';store.write(state)
            response=await self.client.post(url+'/manual_review',json={'clip':clip,'signature':'stale'})
            self.assertEqual(response.status,409,await response.text())
            response=await self.client.post(url+'/manual_review',json={'clip':clip,'signature':None})
            self.assertEqual(response.status,200,await response.text())
            returned=(await response.json())['entries'][0]
            self.assertEqual((returned['review_pool'],returned['status']),('manual','pending'))
            response = await self.client.post(url + '/intensity', json={'clip': clip})
            self.assertEqual(response.status, 200, await response.text())
            estimate = await response.json()
            self.assertEqual((estimate['clip'], estimate['revision']), (clip, editor['revision']))
            response = await self.client.post(url + '/review', json={'clip': clip, 'intensity_mode': 'auto', 'compact': True})
            self.assertEqual(response.status, 200, await response.text())
            saved = (await response.json())['entries'][0]
            self.assertEqual((saved['intensity'], saved['intensity_mode']), (estimate['level'], 'auto'))
            with patch.dict(ACTIVE, {entry['timeline']: -1}):
                response = await self.client.get(url, params={'clip': clip})
                self.assertEqual(response.status, 200, await response.text())
                value = await response.json()
                self.assertTrue(value['partial']); self.assertTrue(value['entries'][0]['processing'])
            for action, fields in [('review', {'quality': 4}), ('ignore', {'ignored': True}),
                                   ('ignore', {'ignored': False}), ('approve', {'revision': editor['revision']})]:
                response = await self.client.post(url + '/' + action, json={'clip': clip, 'compact': True, **fields})
                self.assertEqual(response.status, 200, await response.text())
                result = await response.json(); value = result.get('listing', result)
                self.assertTrue(value['partial']); self.assertEqual(len(value['entries']), 1)
                self.assertEqual(value['entries'][0]['quality'], 4)

    async def test_folder_review_intensity_roundtrip_and_validation(self):
        from sam3d_funscript.folder_store import FolderStore
        store = FolderStore(self.root / 'sam3d_funscript')
        listing = store.prepare(str(self.root), False)
        clip = listing['entries'][0]['id']
        url = '/sam3d_funscript/folders/' + listing['folder']
        self.assertEqual(listing['entries'][0]['intensity'], 0)
        for fields, expected in [({'intensity': 3}, 3), ({'quality': 5, 'audio_sync': True}, 3), ({'intensity': 0}, 0)]:
            response = await self.client.post(url + '/review', json={'clip': clip, **fields})
            self.assertEqual(response.status, 200, await response.text())
            self.assertEqual((await response.json())['entries'][0]['intensity'], expected)
        for invalid in (-1, 6, True, 1.5, '3'):
            response = await self.client.post(url + '/review', json={'clip': clip, 'intensity': invalid})
            self.assertEqual(response.status, 400)
        response = await self.client.get(url)
        self.assertEqual((await response.json())['entries'][0]['intensity'], 0)

    async def test_folder_tags_roundtrip_job_controls_and_validation(self):
        from frame_route_fixture.sam3d_funscript.folder_store import FolderStore
        from frame_route_fixture.sam3d_funscript.tag_jobs import TagJobs, RUNNING
        store=FolderStore(self.root/'sam3d_funscript')
        listing=store.prepare(str(self.root),False);clip=listing['entries'][0]['id'];folder=listing['folder']
        url='/sam3d_funscript/folders/'+folder
        self.assertTrue(listing['tagging']);self.assertTrue(listing['bulk_reprocess'])
        asset=await self.client.get('/sam3d_funscript/assets/folder-tags.mjs')
        self.assertEqual(asset.status,200)
        self.assertIn('export function folderTags',await asset.text())
        response=await self.client.post(url+'/review',json={'clip':clip,'quality':4,'tags':['Woman','long_hair','woman']})
        self.assertEqual(response.status,200,await response.text())
        self.assertEqual((await response.json())['entries'][0]['tags'],['long hair','woman'])
        response=await self.client.post(url+'/review',json={'clip':clip,'tags':'not a list'})
        self.assertEqual(response.status,400)
        self.assertEqual(store.entry(folder,clip)[0]['quality'],4)
        with patch('frame_route_fixture.sam3d_funscript.tag_jobs.threading.Thread'):
            response=await self.client.post(url+'/tags_start',json={'clip_ids':[clip],'source':'civitai'})
        self.assertEqual(response.status,200,await response.text());job=await response.json()
        self.assertTrue(job['incremental'])
        self.assertFalse(job['force'])
        try:
            response=await self.client.post(url+'/tags_status',json={})
            self.assertEqual((await response.json())['stage'],'running')
            response=await self.client.post(url+'/tags_stop',json={})
            self.assertEqual((await response.json())['stage'],'stopping')
            TagJobs(store.root).run(folder,listing['entries'],job)
            response=await self.client.post(url+'/tags_status',json={})
            self.assertEqual((await response.json())['stage'],'stopped')
        finally: RUNNING.discard((str(store.root),folder))
        with patch.object(TagJobs, 'start', return_value={'stage':'complete'}) as start:
            response=await self.client.post(url+'/tags_start',json={'clip_ids':[clip],'force':True})
            self.assertEqual(response.status,200,await response.text())
            self.assertEqual(start.call_args.kwargs, {'force':True})

    async def test_folder_bulk_audio_sync_preserves_other_review_fields(self):
        from frame_route_fixture.sam3d_funscript.folder_store import FolderStore
        store = FolderStore(self.root / 'sam3d_funscript')
        listing = store.prepare(str(self.root), False); clip = listing['entries'][0]['id']
        store.review(listing['folder'],clip,quality=4,note='Keep this note',intensity=3)
        url = '/sam3d_funscript/folders/' + listing['folder']
        response = await self.client.post(url + '/review_audio_sync',json={'clip_ids':[clip,clip],'audio_sync':True})
        self.assertEqual(response.status,200,await response.text())
        result = await response.json(); entry = result['listing']['entries'][0]
        self.assertEqual((result['matched'],result['updated']),(1,1))
        self.assertEqual((entry['audio_sync'],entry['quality'],entry['note'],entry['intensity']),(True,4,'Keep this note',3))
        response = await self.client.post(url + '/review_audio_sync',json={'clip_ids':[clip,'0'*32],'audio_sync':False})
        self.assertEqual(response.status,409)
        self.assertTrue(store.entry(listing['folder'],clip)[0]['audio_sync'])
        response = await self.client.post(url + '/review_audio_sync',json={'clip_ids':[],'audio_sync':True})
        self.assertEqual(response.status,400)

    async def test_folder_review_audio_sync_roundtrip_and_validation(self):
        from sam3d_funscript.folder_store import FolderStore
        store = FolderStore(self.root / 'sam3d_funscript')
        listing = store.prepare(str(self.root), False)
        clip = listing['entries'][0]['id']
        url = '/sam3d_funscript/folders/' + listing['folder']
        for fields, expected in [({'audio_sync': True}, True), ({'quality': 4}, True), ({'audio_sync': False}, False)]:
            response = await self.client.post(url + '/review', json={'clip': clip, **fields})
            self.assertEqual(response.status, 200, await response.text())
            self.assertIs((await response.json())['entries'][0]['audio_sync'], expected)
        response = await self.client.post(url + '/review', json={'clip': clip, 'audio_sync': 'false'})
        self.assertEqual(response.status, 400)
        response = await self.client.get(url)
        self.assertIs((await response.json())['entries'][0]['audio_sync'], False)

    async def test_folder_routes_open_ignore_restore_and_approve_saved_main(self):
        from sam3d_funscript.folder_store import FolderStore
        store = FolderStore(self.root / 'sam3d_funscript')
        listing = store.prepare(str(self.root), False)
        entry = listing['entries'][0]
        url = '/sam3d_funscript/folders/' + listing['folder']
        response = await self.client.get(url)
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())['counts']['pending'], 1)
        response = await self.client.post(url + '/ignore', json={'clip': entry['id'], 'note': 'Unusable tracking'})
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())['counts']['ignored'], 1)
        response = await self.client.post(url + '/ignore', json={'clip': entry['id'], 'ignored': False})
        self.assertEqual(response.status, 200)
        response = await self.client.post(url + '/open', json={'clip': entry['id']})
        self.assertEqual(response.status, 200, await response.text())
        editor = store.editors.read(entry['editor_session'])
        response = await self.client.post(url + '/approve', json={'clip': entry['id'], 'revision': editor['revision'] - 1})
        self.assertEqual(response.status, 409)
        response = await self.client.post(url + '/approve', json={'clip': entry['id'], 'revision': editor['revision']})
        self.assertEqual(response.status, 200, await response.text())
        self.assertEqual((await response.json())['listing']['counts']['approved'], 1)
        self.assertTrue(self.video.with_suffix('.funscript').exists())
        for name in ('folder.html', 'folder.js', 'folder.css'):
            response = await self.client.get('/sam3d_funscript/assets/' + name)
            self.assertEqual(response.status, 200)

    async def test_civitai_catalogue_browse_local_ranges_and_validation(self):
        import shutil
        module=importlib.import_module('frame_route_fixture.sam3d_funscript.civitai_library')
        library=module.CivitaiLibrary(self.root/'sam3d_funscript')
        shutil.copy2(self.video,self.root/'Neutral_civitai_123_original.mp4')
        folder=library.folders.prepare(str(self.root))['folder'];base='/sam3d_funscript/civitai/'+folder
        response=await self.client.get(base);self.assertEqual(response.status,200)
        data=await response.json();entry=data['items']['123'][0]
        self.assertTrue(data['video_galleries']);self.assertTrue(data['tag_browsing'])
        self.assertTrue(data['card_categories'])
        self.assertTrue(data['tag_search'])
        self.assertEqual((data['metadata']['known'],data['metadata']['total']),(0,1))
        response=await self.client.get(base+'/local/'+entry['id'],headers={'Range':'bytes=0-31'})
        self.assertEqual(response.status,206);self.assertEqual(len(await response.read()),32)
        self.assertFalse((library.folders.plans.directory(entry['timeline'])/'timeline.json').exists())
        with patch.object(module,'fetch_json',return_value={'items':[],'metadata':{'nextCursor':'test'}}):
            response=await self.client.post(base+'/browse',json={'sort':'Newest','site':'civitai.com'})
            self.assertEqual((await response.json())['next_cursor'],'test')
        with patch.object(module,'fetch_json',return_value={'items':[{'id':123,'postId':77,'username':'Creator','type':'video','url':'https://image.civitai.com/key/uuid/width=450/123.mp4'}]}):
            response=await self.client.post(base+'/gallery',json={'kind':'post','id':'123','postId':'77'})
            self.assertEqual(response.status,200,await response.text());self.assertEqual((await response.json())['gallery']['post_id'],'77')
        with patch.object(module,'fetch_json',return_value={'result':{'data':{'json':[{'id':44,'name':'realistic'}]}}}) as fetch:
            response=await self.client.post(base+'/tags',json={'id':'123','site':'civitai.red'})
            self.assertEqual(response.status,200,await response.text());self.assertEqual((await response.json())['tags'],[{'id':'44','name':'realistic'}])
            fetch.assert_called_once()
        with patch.object(module,'fetch_json') as fetch:
            response=await self.client.post(base+'/tags',json={'id':'123','site':'civitai.red'})
            self.assertEqual(response.status,200);fetch.assert_not_called()
        response=await self.client.post(base+'/tags',json={'id':'../123'});self.assertEqual(response.status,400)
        with patch.object(module,'fetch_json',return_value={'result':{'data':{'json':{'items':[{'id':44,'name':'realistic'}]}}}}):
            response=await self.client.post(base+'/tag_search',json={'query':'realistic','site':'civitai.red'})
            self.assertEqual(response.status,200,await response.text());self.assertEqual((await response.json())['tags'],[{'id':'44','name':'realistic'}])
        response=await self.client.post(base+'/tag_search',json={'query':[]});self.assertEqual(response.status,400)
        response=await self.client.post(base+'/gallery',json={'kind':'post','id':'../123'})
        self.assertEqual(response.status,400)
        with patch.object(module,'fetch_json') as fetch:
            response=await self.client.post(base+'/metadata_start',json={})
            self.assertEqual(response.status,200,await response.text())
            job=await response.json();self.assertEqual((job['stage'],job['skipped']),('complete',1))
            fetch.assert_not_called()
        with patch.object(module.CivitaiLibrary,'token',return_value='private-key'),patch.object(module.CivitaiMetadata,'start',return_value={'stage':'running'}) as start:
            response=await self.client.post(base+'/metadata_start',json={'site':'civitai.com','force':True,'ids':['999']})
            self.assertEqual(response.status,200)
            start.assert_called_once_with(folder,['123'],'civitai.com','private-key',True)
        response=await self.client.post(base+'/metadata_stop',json={})
        self.assertEqual(response.status,200)
        response=await self.client.post(base+'/metadata_start',json={'force':'yes'})
        self.assertEqual(response.status,400)
        for action,body in [('browse',[]),('category',{'name':'../outside'}),('download',{'id':'../123','category':'Dance'})]:
            response=await self.client.post(base+'/'+action,json=body);self.assertEqual(response.status,400)
        destination='/sam3d_funscript/folders/'+folder+'/civitai_category'
        response=await self.client.post(destination,json={'id':'123','clip':entry['id'],'category':'Library/Example'})
        self.assertEqual(response.status,200,await response.text())
        moved=await response.json();self.assertTrue(moved['relocated'])
        self.assertEqual(next(e for e in moved['listing']['entries'] if e['id']==entry['id'])['name'],'Library/Example/Neutral_civitai_123_original.mp4')
        response=await self.client.get(base+'/local/'+entry['id'],headers={'Range':'bytes=0-31'})
        self.assertEqual(response.status,206);self.assertEqual(len(await response.read()),32)
        response=await self.client.post(destination,json={'id':'123','clip':entry['id'],'category':'../escape'})
        self.assertEqual(response.status,400)
        for name in ('civitai-browser.mjs','civitai-queue.mjs','civitai-browser.css'):
            self.assertEqual((await self.client.get('/sam3d_funscript/assets/'+name)).status,200)

    async def test_civitai_userscript_discovers_registered_libraries_without_media_requests(self):
        from sam3d_funscript.folder_store import FolderStore
        store=FolderStore(self.root/'sam3d_funscript');listing=store.prepare(str(self.root))
        module=importlib.import_module('frame_route_fixture.sam3d_funscript.civitai_library')
        with patch.object(module.FolderStore,'scan') as scan,patch.object(module,'fetch_json') as fetch:
            response=await self.client.get('/sam3d_funscript/civitai')
            self.assertEqual(response.status,200);self.assertEqual(response.headers['Cache-Control'],'no-store')
            body=await response.json()
        self.assertEqual(body,dict(libraries=[dict(folder=listing['folder'],root=str(self.root),recursive=True,available=True)],errors=[]))
        scan.assert_not_called();fetch.assert_not_called()
        response=await self.client.get('/sam3d_funscript/civitai-companion.user.js')
        self.assertEqual(response.status,200);self.assertEqual(response.headers['Cache-Control'],'no-cache')
        source=await response.text();self.assertIn('// ==UserScript==',source);self.assertNotIn('GM_download',source)


    async def test_civitai_node_context_follows_workflow_not_registered_test_folders(self):
        from frame_route_fixture.sam3d_funscript.folder_store import FolderStore
        store=FolderStore(self.root/'sam3d_funscript');folder=store.prepare(str(self.root))['folder']
        other=self.root/'unrelated-test';other.mkdir();unrelated=store.prepare(str(other))['folder']
        url='/sam3d_funscript/civitai-node'
        self.assertEqual(await (await self.client.get(url)).json(),dict(host_connected=False,nodes=[],preferred=None))
        context=dict(client='c'*32,preferred='9',activate=True,nodes=[dict(node='9',folder=folder,path=str(self.root),recursive=True,title='My folder')])
        with patch.object(FolderStore,'scan',side_effect=AssertionError('Do not scan the whole library for node discovery')):
            self.assertEqual((await self.client.post(url,json=context)).status,200)
            data=await (await self.client.get(url)).json()
            self.assertEqual(data['preferred'],'9');self.assertTrue(data['nodes'][0]['ready'])
            self.assertEqual(data['nodes'][0]['folder'],folder);self.assertNotIn(unrelated,str(data))
            # A background tab's heartbeat must not replace the focused workflow.
            background=dict(client='d'*32,preferred='10',activate=True,nodes=[dict(node='10',folder=unrelated,path=str(other),recursive=True)])
            await self.client.post(url,json=background);await self.client.post(url,json=context)
            background['activate']=False;await self.client.post(url,json=background)
            self.assertEqual((await (await self.client.get(url)).json())['preferred'],'9')
            background['client']='e'*32;await self.client.post(url,json=background)
            self.assertEqual((await (await self.client.get(url)).json())['preferred'],'9','A new background tab does not take control')
            # Changing a widget without Prepare cannot keep using the old folder.
            context['nodes'][0]['path']=str(other);await self.client.post(url,json=context)
            row=(await (await self.client.get(url)).json())['nodes'][0]
            self.assertFalse(row['ready']);self.assertIsNone(row['folder']);self.assertIn('Prepare',row['error'])
            context['nodes']=[];context['preferred']=None;await self.client.post(url,json=context)
            self.assertEqual((await (await self.client.get(url)).json())['nodes'],[])
            with patch('frame_route_fixture.routes.time',types.SimpleNamespace(monotonic=lambda:10**12)):
                self.assertFalse((await (await self.client.get(url)).json())['host_connected'])
        self.assertEqual((await self.client.post(url,json=dict(client='bad',nodes=[]))).status,400)

    async def test_civitai_series_routes_save_without_downloading_and_recover_after_restart(self):
        from sam3d_funscript.folder_store import FolderStore
        store=FolderStore(self.root/'sam3d_funscript');folder=store.prepare(str(self.root))['folder']
        base='/sam3d_funscript/civitai/'+folder
        module=importlib.import_module('frame_route_fixture.sam3d_funscript.civitai_library')
        with patch.object(module,'fetch_json') as fetch:
            response=await self.client.post(base+'/series',json=dict(id='456',enabled=True,name='Example series',number=2))
            self.assertEqual(response.status,200);self.assertEqual(await response.json(),dict(id='456',series=dict(name='Example series',number=2)))
            store.path(folder).unlink()
            catalogue=await (await self.client.get(base)).json()
            self.assertEqual(catalogue['series'],{'456':dict(name='Example series',number=2)})
            self.assertEqual(catalogue['items'],{});self.assertEqual(catalogue['queue']['items'],[])
            response=await self.client.post(base+'/series',json=dict(id='456',enabled=True,name='Example series',number=False))
            self.assertEqual(response.status,400)
            response=await self.client.post(base+'/series',json=dict(id='456',enabled=False))
            self.assertEqual(response.status,200);self.assertIsNone((await response.json())['series'])
            fetch.assert_not_called()

    async def test_civitai_series_insert_shifts_and_recovers_through_http(self):
        from sam3d_funscript.folder_store import FolderStore
        store=FolderStore(self.root/'sam3d_funscript');folder=store.prepare(str(self.root))['folder']
        base='/sam3d_funscript/civitai/'+folder
        module=importlib.import_module('frame_route_fixture.sam3d_funscript.civitai_library')
        with patch.object(module,'fetch_json') as fetch:
            for identifier,number in [('456',2),('457',3)]:
                response=await self.client.post(base+'/series',json=dict(id=identifier,enabled=True,name='Example series',number=number))
                self.assertEqual(response.status,200)
            response=await self.client.post(base+'/series',json=dict(id='458',enabled=True,name='Example series',number=2))
            self.assertEqual(response.status,200)
            self.assertEqual(await response.json(),dict(id='458',series=dict(name='Example series',number=2),shifted={
                '456':dict(name='Example series',number=3),'457':dict(name='Example series',number=4)}))
            store.path(folder).unlink()
            catalogue=await (await self.client.get(base)).json()
            self.assertTrue(catalogue['series_insert'])
            self.assertEqual(catalogue['series'],{'456':dict(name='Example series',number=3),
                '457':dict(name='Example series',number=4),'458':dict(name='Example series',number=2)})
            self.assertEqual(catalogue['items'],{});self.assertEqual(catalogue['queue']['items'],[])
            response=await self.client.post(base+'/series',json=dict(id='458',enabled=True,name='Example series',number=2))
            self.assertEqual(await response.json(),dict(id='458',series=dict(name='Example series',number=2)))
            fetch.assert_not_called()

    async def test_civitai_queue_actions_persist_without_starting_downloads(self):
        from sam3d_funscript.folder_store import FolderStore
        store=FolderStore(self.root/'sam3d_funscript');folder=store.prepare(str(self.root))['folder']
        url='/sam3d_funscript/civitai/'+folder+'/queue'
        module=importlib.import_module('frame_route_fixture.sam3d_funscript.civitai_library')
        with patch.object(module,'fetch_json') as fetch:
            response=await self.client.post(url,json={'action':'add','items':[{'id':'123','name':'Neutral clip'}]})
            self.assertEqual(response.status,200);queue=await response.json()
            self.assertEqual(queue['items'][0]['state'],'waiting')
            self.assertTrue(list((self.root/'user'/'sam3d_funscript_recovery').glob('*/folders.sqlite3')))
            store.path(folder).unlink()
            response=await self.client.get('/sam3d_funscript/civitai/'+folder)
            self.assertEqual((await response.json())['queue']['items'],queue['items'])
            self.assertTrue(store.path(folder).is_file(),'The live API restores its independently stored queue')
            start='/sam3d_funscript/folders/'+folder+'/queue_start'
            response=await self.client.post(start,json={});self.assertEqual(response.status,200)
            self.assertEqual((await response.json())['stage'],'queued')
            self.assertEqual((await self.client.post(start,json={})).status,409)
            response=await self.client.post(url,json={'action':'pause'})
            self.assertEqual((await response.json())['stage'],'paused')
            response=await self.client.post(url,json={'action':'remove','key':queue['items'][0]['key']})
            self.assertEqual((await response.json())['items'],[])
            fetch.assert_not_called()
        self.assertEqual((await self.client.post(url,json={'action':'add','items':[{'id':'../bad'}]})).status,400)

    async def test_civitai_queue_download_starts_background_pass_without_a_comfy_prompt(self):
        from sam3d_funscript.folder_store import FolderStore
        store=FolderStore(self.root/'sam3d_funscript');folder=store.prepare(str(self.root))['folder']
        url='/sam3d_funscript/civitai/'+folder+'/queue'
        response=await self.client.post(url,json={'action':'add','items':[{'id':'123'}]})
        self.assertEqual(response.status,200)
        module=importlib.import_module('frame_route_fixture.sam3d_funscript.folder_queue')
        submitted=[]
        sys.modules['server'].PromptServer.instance.prompt_queue=types.SimpleNamespace(put=submitted.append)
        with patch.object(module.threading,'Thread') as worker:
            response=await self.client.post(url,json={'action':'download'})
            self.assertEqual(response.status,200);queued=await response.json()
            self.assertEqual(queued['stage'],'queued');self.assertTrue(queued['download_only'])
            worker.return_value.start.assert_called_once()
            self.assertEqual((await self.client.post(url,json={'action':'download'})).status,409)
            self.assertEqual((await self.client.post('/sam3d_funscript/folders/'+folder+'/queue_start',json={})).status,409)
        self.assertEqual(submitted,[])

    async def test_civitai_local_and_temporary_thumbnails_are_lazy_cached_images(self):
        import shutil
        module=importlib.import_module('frame_route_fixture.sam3d_funscript.civitai_library')
        library=module.CivitaiLibrary(self.root/'sam3d_funscript')
        videos=self.root/'library';videos.mkdir()
        shutil.copy2(self.video,videos/'Neutral_civitai_123_original.mp4')
        folder=library.folders.prepare(str(videos))['folder']
        remote={'id':456,'type':'video','url':'https://image.civitai.com/key/uuid/width=450/456.mp4'}
        with patch.object(module,'fetch_json',return_value={'items':[remote]}),patch.object(module,'transfer_video',side_effect=lambda url,path,progress:shutil.copy2(self.video,path)):
            staged=library.download(folder,'456','Neutral')['entry']
        self.assertTrue(staged['civitai_temporary'])
        base='/sam3d_funscript/civitai/'+folder
        with patch.object(av,'open',side_effect=AssertionError('Listing must not decode videos')):
            response=await self.client.get(base)
            entries=[group[0] for group in (await response.json())['items'].values()]
        self.assertFalse((library.root/'civitai'/'thumbnails').exists())
        for entry in entries:
            url=base+'/thumbnail/'+entry['id']
            response=await self.client.get(url)
            self.assertEqual(response.status,200,await response.text() if response.status!=200 else '')
            self.assertEqual(response.content_type,'image/jpeg')
            pixels=cv2.imdecode(np.frombuffer(await response.read(),np.uint8),cv2.IMREAD_COLOR)
            self.assertEqual(pixels.shape,(48,64,3))
            self.assertGreater(pixels[:,:,2].mean(),220)  # The first frame is red.
            self.assertLess(pixels[:,:,:2].mean(),15)
            with patch.object(av,'open',side_effect=AssertionError('Cached preview must not decode again')):
                cached=await self.client.get(url,headers={'If-None-Match':response.headers['ETag']})
                self.assertEqual(cached.status,304)
            self.assertFalse((library.folders.plans.directory(entry['timeline'])/'timeline.json').exists())
        self.assertEqual((await self.client.get(base+'/thumbnail/not-a-clip')).status,404)
        self.assertEqual((await self.client.get(base+'/thumbnail/'+'0'*32)).status,404)

    async def test_civitai_thumbnail_resizes_and_refreshes_when_local_video_changes(self):
        module=importlib.import_module('frame_route_fixture.sam3d_funscript.civitai_library')
        library=module.CivitaiLibrary(self.root/'sam3d_funscript')
        videos=self.root/'library';videos.mkdir()
        video=videos/'Neutral_civitai_123_original.mp4'
        folder=library.folders.prepare(str(videos))['folder']
        ids=[]
        for channel in (0,2):
            with av.open(str(video),'w') as out:
                stream=out.add_stream('libx264',rate=30)
                stream.width,stream.height,stream.pix_fmt=640,480,'yuv420p'
                image=np.zeros((480,640,3),np.uint8);image[:,:,channel]=240
                for packet in stream.encode(av.VideoFrame.from_ndarray(image,format='bgr24')):out.mux(packet)
                for packet in stream.encode():out.mux(packet)
            entry=library.catalogue(folder)['items']['123'][0];ids.append(entry['id'])
            response=await self.client.get('/sam3d_funscript/civitai/'+folder+'/thumbnail/'+entry['id'])
            self.assertEqual(response.status,200)
            pixels=cv2.imdecode(np.frombuffer(await response.read(),np.uint8),cv2.IMREAD_COLOR)
            self.assertEqual(pixels.shape,(270,360,3))
            self.assertGreater(pixels[:,:,channel].mean(),220)
        self.assertNotEqual(*ids)

    async def test_folder_versions_presets_and_active_clip_save_guard(self):
        module=importlib.import_module('frame_route_fixture.sam3d_funscript.folder_store')
        store=module.FolderStore(self.root/'sam3d_funscript')
        listing=store.prepare(str(self.root),False);entry=listing['entries'][0];folder=listing['folder']
        url='/sam3d_funscript/folders/'+folder
        response=await self.client.post(url+'/open',json={'clip':entry['id'],'client':'b'*32})
        self.assertEqual(response.status,200,await response.text())
        editor=store.editors.read(entry['editor_session'])
        version=await self.client.post(url+'/save_version',json={'clip':entry['id'],'name':'Original','revision':editor['revision'],'quality':4})
        self.assertEqual(version.status,200,await version.text());version=await version.json()
        response=await self.client.post(url+'/versions',json={'clip':entry['id']})
        self.assertEqual((await response.json())[0]['name'],'Original')
        response=await self.client.post(url+'/preset',json={'subfolder':'nested','settings':{'preferred_anchor':'mouth'}})
        self.assertEqual(response.status,200,await response.text())
        response=await self.client.post(url+'/preset',json={'subfolder':'nested/deeper'})
        self.assertEqual((await response.json())['settings']['preferred_anchor'],'mouth')
        response=await self.client.post(url+'/issues',json={'clip':entry['id']})
        self.assertEqual(response.status,200)
        module.ACTIVE[entry['timeline']]=module.ACTIVE[entry['editor_session']]=-1
        try:
            response=await self.client.post('/sam3d_funscript/editors/'+entry['editor_session'],json={'revision':editor['revision'],'project':editor['project']})
            self.assertEqual(response.status,409,await response.text())
            state=store.plans.read(entry['timeline'])
            response=await self.client.post('/sam3d_funscript/timelines/'+entry['timeline'],json={'revision':state['revision'],'plan':state['plan']})
            self.assertEqual(response.status,409,await response.text())
            response=await self.client.post(url+'/restore_version',json={'clip':entry['id'],'version':version['id'],'revision':editor['revision']})
            self.assertEqual(response.status,409,await response.text())
        finally:
            module.ACTIVE.pop(entry['timeline']);module.ACTIVE.pop(entry['editor_session'])
        response=await self.client.post(url+'/restore_version',json={'clip':entry['id'],'version':version['id'],'revision':editor['revision']})
        self.assertEqual(response.status,200,await response.text())
        self.assertFalse(self.video.with_suffix('.funscript').exists())

    async def test_index_and_fractional_thumbnail_match_exact_frame_without_plan_edits(self):
        before = self.store.read(self.session)
        response = await self.client.get(self.base + '/frames', params={'source_id': self.info['source_id']})
        self.assertEqual(response.status, 200, await response.text())
        data = await response.json()
        self.assertEqual(data['end_frame'], 6)
        at = data['times_ms'][1]  # 33.333333 ms: rounding this to 33 or 34 is wrong.
        response = await self.client.get(self.base + '/thumbnail', params={'at_ms': str(at)})
        self.assertEqual(response.status, 200)
        import cv2
        pixels = cv2.imdecode(np.frombuffer(await response.read(), np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(int(pixels.mean(axis=(0, 1)).argmax()), 1, 'second frame is green')
        self.assertEqual(self.store.read(self.session), before)
        response = await self.client.get('/sam3d_funscript/assets/frame-clock.mjs')
        self.assertEqual(response.status, 200)

    async def test_timeline_import_graph_is_served(self):
        import re
        from urllib.parse import urljoin, urlsplit
        pending = ['/sam3d_funscript/assets/processing-timeline.js', '/sam3d_funscript/assets/viewer.js']
        visited = set()
        while pending:
            url = pending.pop()
            if url in visited:
                continue
            visited.add(url)
            response = await self.client.get(url)
            self.assertEqual(response.status, 200, url)
            source = await response.text()
            for relative in re.findall(r'''(?:from\s*|import\s*\()\s*["'](\./[^"']+)["']''', source):
                pending.append(urlsplit(urljoin(url, relative)).path)
        self.assertIn('/sam3d_funscript/assets/timeline-restore.mjs', visited)
        self.assertIn('/sam3d_funscript/assets/audio-lane.mjs', visited)
        self.assertIn('/sam3d_funscript/assets/audio-analysis.mjs', visited)
        self.assertIn('/sam3d_funscript/assets/audio-patterns.mjs', visited)
        # EDL is deliberately optional at startup, including across a live
        # file update before the server reloads its asset allowlist.
        self.assertNotIn('/sam3d_funscript/assets/cut-import.mjs', visited)
        response = await self.client.get('/sam3d_funscript/assets/cut-import.mjs')
        self.assertEqual(response.status, 200)

    async def test_video_soundtrack_uses_project_source_and_original_variant(self):
        from test_video_audio import audio_video
        import io
        import wave
        from urllib.parse import quote
        source = self.root / 'music with spaces.mkv'
        audio_video(source)
        directory = self.root / 'sam3d_funscript' / 'neutral_aaaaaaaaaaaa'
        directory.mkdir()
        atomic_json(directory / 'project.json', {})
        atomic_json(directory / 'source.json', {'path': str(self.video)})
        atomic_json(directory / 'original-source.json', {'path': str(source)})
        url = '/sam3d_funscript/video/neutral_aaaaaaaaaaaa/audio'
        before = self.store.read(self.session)
        response = await self.client.get(url)
        self.assertEqual(response.status, 400)
        self.assertIn('no audio track', await response.text())
        response = await self.client.get(url, params={'variant': 'original'})
        self.assertEqual(response.status, 200)
        self.assertEqual(response.content_type, 'audio/wav')
        self.assertEqual(float(response.headers['X-S3F-Audio-Start-Ms']), 2000)
        self.assertEqual(response.headers['X-S3F-Audio-Name'], quote(source.name))
        data = await response.read()
        with wave.open(io.BytesIO(data)) as audio:
            self.assertEqual(audio.getframerate(), 11025)
            self.assertGreater(audio.getnframes(), 4000)
        response = await self.client.get(url, params={'variant': 'original'})
        self.assertEqual(await response.read(), data)
        for suffix, status in [('?variant=arbitrary', 400), ('?variant=../../source', 400)]:
            response = await self.client.get(url + suffix)
            self.assertEqual(response.status, status)
        response = await self.client.get('/sam3d_funscript/video/missing_aaaaaaaaaaaa/audio')
        self.assertEqual(response.status, 404)
        self.assertEqual(self.store.read(self.session), before)

    async def test_initial_mask_capability_and_installed_core_model_list(self):
        folders = sys.modules['folder_paths']
        folders.folder_names_and_paths = {'checkpoints': [], 'diffusion_models': [], 'sam3': []}
        folders.get_filename_list = lambda group: {
            'checkpoints':['sam3.pt','sam_3d_body.safetensors','other-model.safetensors'],
            'diffusion_models':['SAM3/full.safetensors','SAM3/sam3.1.safetensors'],
            'sam3':['sam3.1_multiplex.pt','SAM2Matting-SAM3.pt','sam3.json','sam3d_body.pt']}[group]
        before = self.store.read(self.session)
        response = await self.client.get('/sam3d_funscript/reference-capabilities')
        self.assertEqual((await response.json())['sam3_mask_seed'],1)
        response = await self.client.get('/sam3d_funscript/mask-seed-models')
        self.assertEqual(response.status,200)
        self.assertEqual(response.headers['Cache-Control'],'no-store')
        self.assertEqual(await response.json(),[
            {'value':'checkpoints:sam3.pt','label':'SAM3 · sam3.pt (checkpoints)'},
            {'value':'diffusion_models:SAM3/full.safetensors','label':'SAM3 · SAM3/full.safetensors (diffusion_models)'},
            {'value':'diffusion_models:SAM3/sam3.1.safetensors','label':'SAM3.1 · SAM3/sam3.1.safetensors (diffusion_models)'},
            {'value':'sam3:sam3.1_multiplex.pt','label':'SAM3.1 · sam3.1_multiplex.pt (sam3)'}])
        self.assertEqual(self.store.read(self.session),before)

    def edl_request(self):
        return {'source_id': self.info['source_id'], 'fps': '30', 'filename': 'montage.edl',
                'text': 'TITLE: Test\nFCM: NON-DROP FRAME\n'
                        '001 AX V C 08:00:00:00 08:00:00:03 01:00:00:00 01:00:00:03\n* FROM CLIP NAME: Opening\n'
                        '002 AX V C 09:00:00:00 09:00:00:03 01:00:00:03 01:00:00:06\n* FROM CLIP NAME: Closing\n'}

    async def test_edl_preview_import_and_restart_preserve_plan_and_motion(self):
        state = self.store.read(self.session)
        state['plan']['tracking'][0]['locked'] = True
        state = self.store.save(self.session, state['revision'], state['plan'])
        self.store.finish(self.session, state['revision'], {'regions': []}, self.root/'saved'/'project.json')
        before = self.store.read(self.session)
        self.assertTrue(before['result_current'])
        body = self.edl_request()
        response = await self.client.post(self.base+'/cuts/import', json=body)
        self.assertEqual(response.status, 200, await response.text())
        preview = await response.json()
        self.assertEqual(preview['cuts']['times_ms'], [100])
        self.assertEqual(preview['cuts']['segments'][1]['name'], 'Closing')
        self.assertEqual(self.store.read(self.session), before)
        response = await self.client.post(self.base+'/cuts/import', json={**body, 'preview': False, 'expected_cuts': preview['expected_cuts']})
        self.assertEqual(response.status, 200, await response.text())
        after = await response.json()
        for key in ('plan', 'revision', 'project', 'report', 'result_current'):
            self.assertEqual(after[key], before[key], key)
        reopened = ProcessingStore(self.store.root).prepare(self.session, self.info)
        self.assertEqual(reopened['scene_cuts'], preview['cuts'])

    async def test_edl_invalid_or_stale_import_never_overwrites_saved_markers(self):
        body = self.edl_request()
        response = await self.client.post(self.base+'/cuts/import', json=body)
        preview = await response.json()
        self.store.update_cuts(self.session, self.info['source_id'], {'source_id':self.info['source_id'], 'times_ms':[50]})
        before = self.store.read(self.session)
        response = await self.client.post(self.base+'/cuts/import', json={**body, 'preview':False, 'expected_cuts':preview['expected_cuts']})
        self.assertEqual(response.status, 409)
        for update, status in [({'source_id':'other'},409), ({'text':'garbage'},400), ({'fps':25},400), ({'preview':False},400)]:
            response = await self.client.post(self.base+'/cuts/import', json={**body, **update})
            self.assertEqual(response.status, status, await response.text())
        self.assertEqual(self.store.read(self.session), before)

    async def test_manual_cut_exact_frame_persists_without_changing_locked_motion(self):
        state = self.store.read(self.session)
        state['plan']['tracking'][0]['locked'] = True
        state = self.store.save(self.session, state['revision'], state['plan'])
        self.store.finish(self.session, state['revision'], {'regions': []}, self.root/'saved'/'project.json')
        before = self.store.read(self.session)
        index = await (await self.client.get(self.base + '/frames', params={'source_id': self.info['source_id']})).json()
        at = index['times_ms'][1]
        body = {'source_id': self.info['source_id'], 'action': 'add', 'frame': 1, 'expected_cuts': None}
        response = await self.client.post(self.base + '/cuts/edit', json=body)
        self.assertEqual(response.status, 200, await response.text())
        added = await response.json()
        self.assertEqual(added['scene_cuts']['times_ms'], [at])
        self.assertEqual(added['scene_cuts']['manual_times_ms'], [at])
        for key in ('plan', 'revision', 'project', 'report', 'result_current'):
            self.assertEqual(added[key], before[key], key)
        reopened = ProcessingStore(self.store.root).prepare(self.session, self.info)
        self.assertEqual(reopened, added)
        body['expected_cuts'] = added['scene_cuts']
        duplicate = await self.client.post(self.base + '/cuts/edit', json=body)
        self.assertEqual(await duplicate.json(), added)
        response = await self.client.post(self.base + '/cuts/edit', json={**body, 'action': 'remove'})
        removed = await response.json()
        self.assertEqual(response.status, 200)
        self.assertEqual(removed['scene_cuts']['times_ms'], [])
        self.assertEqual(removed['scene_cuts']['manual_times_ms'], [])
        for key in ('plan', 'revision', 'project', 'report', 'result_current'):
            self.assertEqual(removed[key], before[key], key)

    async def test_manual_cut_rejects_invalid_and_stale_edits(self):
        body = {'source_id': self.info['source_id'], 'action': 'add', 'frame': 1, 'expected_cuts': None}
        before = self.store.read(self.session)
        for change in ({'frame': True}, {'frame': 1.5}, {'frame': -1}, {'frame': 0}, {'frame': 6}, {'action': 'clear'}):
            response = await self.client.post(self.base + '/cuts/edit', json={**body, **change})
            self.assertEqual(response.status, 400, await response.text())
        response = await self.client.post(self.base + '/cuts/edit', json={k:v for k,v in body.items() if k!='expected_cuts'})
        self.assertEqual(response.status, 400)
        response = await self.client.post(self.base + '/cuts/edit', json={**body, 'source_id': 'old'})
        self.assertEqual(response.status, 409)
        self.assertEqual(self.store.read(self.session), before)
        await self.client.post(self.base + '/cuts/edit', json=body)
        before = self.store.read(self.session)
        response = await self.client.post(self.base + '/cuts/edit', json={**body, 'frame': 2})
        self.assertEqual(response.status, 409)
        self.assertEqual(self.store.read(self.session), before)

    async def test_editor_assets_revalidate_after_updates(self):
        for name in ('processing-timeline.html', 'processing-timeline.js',
                     'processing-timeline-edit.mjs', 'cut-markers.mjs', 'reference-mask.mjs', 'stabilization-steps.mjs',
                     'processing-state.mjs', 'timeline-restore.mjs', 'timeline-subject.mjs',
                     'processing-timeline.css', 'workspace.js',
                     'device-previews/device-wireframes.mjs'):
            url = '/sam3d_funscript/assets/' + name
            response = await self.client.get(url)
            self.assertEqual(response.status, 200, name)
            self.assertEqual(response.headers.get('Cache-Control'), 'no-cache', name)
            etag = response.headers['ETag']
            await response.read()
            response = await self.client.get(url, headers={'If-None-Match': etag})
            self.assertEqual(response.status, 304, name)
            self.assertEqual(response.headers.get('Cache-Control'), 'no-cache', name)

    async def test_wrong_source_and_changed_file_are_rejected(self):
        response = await self.client.get(self.base + '/frames', params={'source_id': 'old-source'})
        self.assertEqual(response.status, 409)
        self.video.touch()
        response = await self.client.get(self.base + '/frames', params={'source_id': self.info['source_id']})
        self.assertEqual(response.status, 400)
        self.assertIn('changed', await response.text())

    async def test_reference_capabilities_and_frame_navigation_before_tracking(self):
        response = await self.client.get('/sam3d_funscript/reference-capabilities')
        self.assertEqual(response.status, 200)
        capabilities = await response.json()
        self.assertEqual(capabilities['keyframes'], 1)
        self.assertEqual(capabilities['timeline_stabilize'], 1)
        self.assertEqual(capabilities['reference_masks'], 1)
        self.assertEqual(capabilities['mask_anchors'], 1)
        self.assertEqual(capabilities['anchor_preview'], 1)
        self.assertEqual(capabilities['timeline_scope'], 1)
        asset = await self.client.get('/sam3d_funscript/assets/mesh-anchor.mjs')
        self.assertEqual(asset.status, 200)
        self.assertIn('meshAnchorEditor', await asset.text())
        self.assertEqual(response.headers.get('Cache-Control'), 'no-store')
        identifier = 'b'*24
        manifest = self.root/'sam3d_funscript'/'reference'/identifier/'reference.json'
        manifest.parent.mkdir(parents=True)
        atomic_json(manifest, {'id': identifier, 'info': self.info, 'state': 'select_points'})
        before = manifest.read_bytes()
        response = await self.client.get(f'/sam3d_funscript/reference/{identifier}/frames')
        self.assertEqual(response.status, 200, await response.text())
        index = await response.json()
        self.assertEqual(len(index['times_ms']), 6)
        self.assertEqual(index['source_id'], self.info['source_id'])
        self.assertEqual(manifest.read_bytes(), before)

    async def test_packed_mask_preview_is_scoped_to_source_session_and_frame(self):
        import cv2
        identifier='e'*24
        directory=self.store.directory(self.session)/'masks'/identifier
        directory.mkdir(parents=True)
        _,png=cv2.imencode('.png', np.full((48,64),255,np.uint8))
        (directory/'packed.bin').write_bytes(png.tobytes())
        manifest={'info':self.info,'frames':[[0,len(png)]],'data_file':'packed.bin'}
        atomic_json(directory/'mask.json',manifest)
        before=self.store.read(self.session)
        response=await self.client.get(self.base+'/masks/'+identifier+'/0')
        self.assertEqual(response.status,200,await response.text() if response.status!=200 else '')
        self.assertEqual(await response.read(),png.tobytes());self.assertEqual(response.content_type,'image/png')
        for suffix in ('-1','1','nan'):
            response=await self.client.get(self.base+'/masks/'+identifier+'/'+suffix)
            self.assertEqual(response.status,404)
        response=await self.client.get(self.base+'/masks/'+'f'*24+'/0');self.assertEqual(response.status,404)
        manifest['info']={**self.info,'source':{'path':'another.mp4'}};atomic_json(directory/'mask.json',manifest)
        response=await self.client.get(self.base+'/masks/'+identifier+'/0');self.assertEqual(response.status,404)
        self.assertEqual(self.store.read(self.session),before)


if __name__ == '__main__':
    unittest.main()
