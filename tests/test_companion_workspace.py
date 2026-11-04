"""The userscript follows controller-owned libraries without a ComfyUI tab."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np
from aiohttp.test_utils import TestClient, TestServer

from motion_app.server import create_app, Host
from motion_app.plugin import module


class CompanionWorkspaceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.videos = self.root/'videos'; self.videos.mkdir()
        other = self.root/'other'; other.mkdir()
        with av.open(str(self.videos/'Neutral_civitai_123_original.mp4'), 'w') as out:
            stream = out.add_stream('libx264', rate=10)
            stream.width=64; stream.height=64; stream.pix_fmt='yuv420p'
            for packet in stream.encode(av.VideoFrame.from_ndarray(np.zeros((64,64,3), dtype=np.uint8), format='rgb24')):
                out.mux(packet)
            for packet in stream.encode(): out.mux(packet)
        self.config = {'output':str(self.root/'output'), 'data':str(self.root/'data'), 'workers':[]}
        app = create_app(self.config); self.host = app['host']
        listing = self.host.folders.prepare(str(self.videos))
        self.folder = listing['folder']; self.entry = listing['entries'][0]
        self.other = self.host.folders.prepare(str(other))['folder']
        self.client = TestClient(TestServer(app)); await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_active_library_survives_restart_and_missing_library_is_not_replaced(self):
        url = '/sam3d_funscript/companion'
        self.assertIsNone((await (await self.client.get(url)).json())['library'])
        self.assertEqual((await self.client.post(url,json={'folder':'../invalid'})).status,400)
        self.assertEqual((await self.client.post(url,json={'folder':self.folder})).status,200)
        with patch.object(self.host.folders,'scan',side_effect=AssertionError('Discovery must not scan clips')):
            response = await self.client.get(url); context = await response.json()
        self.assertEqual(context['app'],'motion-workspace')
        self.assertEqual(context['library']['folder'],self.folder)
        self.assertEqual(context['url'],str(self.client.make_url('/')))
        self.assertEqual(response.headers['Cache-Control'],'no-store')
        libraries = module('sam3d_funscript.companion_routes').CompanionLibraries
        self.assertEqual(libraries(Host(self.config)).current()['folder'],self.folder)
        self.videos.rename(self.root/'disconnected')
        context = await (await self.client.get(url)).json()
        self.assertIsNone(context['library']); self.assertIn('unavailable',context['error'])

    async def test_sole_library_needs_no_open_tab(self):
        self.host.folders.path(self.other).unlink()
        context = await (await self.client.get('/sam3d_funscript/companion')).json()
        self.assertEqual(context['library']['folder'],self.folder)
        self.assertTrue(context['library']['ready'])

    async def test_shared_routes_do_not_depend_on_old_host_companion_helpers(self):
        # The newer Docker Host no longer includes the old companion methods.
        with patch.object(self.host, 'companion_library', side_effect=AssertionError('Old host API used'), create=True):
            response = await self.client.post('/sam3d_funscript/companion', json={'folder':self.folder})
            self.assertEqual(response.status, 200)
            context = await (await self.client.get('/sam3d_funscript/companion')).json()
        self.assertEqual(context['library']['folder'], self.folder)

    async def test_origin_checks_and_controller_queue_categories_series(self):
        url = '/sam3d_funscript/companion'
        forbidden = await self.client.post(url,json={'folder':self.folder},headers={'Origin':'https://civitai.com'})
        self.assertEqual(forbidden.status,403)
        headers = {'Origin':str(self.client.make_url('/')).rstrip('/')}
        self.assertEqual((await self.client.post(url,json={'folder':self.folder},headers=headers)).status,200)
        base = '/sam3d_funscript/civitai/'+self.folder
        with patch.object(module('sam3d_funscript.civitai_library'),'fetch_json') as fetch:
            response = await self.client.post(base+'/category',json={'name':'Example'},headers=headers)
            self.assertEqual(response.status,200)
            response = await self.client.post(base+'/queue',json={'action':'add','items':[{'id':'124','category':'Example'}]},headers=headers)
            self.assertEqual(response.status,200)
            for identifier in ('123','124'):
                response = await self.client.post(base+'/series',json={'id':identifier,'enabled':True,'name':'Example series','number':2},headers=headers)
                self.assertEqual(response.status,200)
            self.assertEqual((await response.json())['shifted']['123']['number'],3)
            catalogue = await (await self.client.get(base)).json()
            self.assertIn('Example',catalogue['categories'])
            self.assertEqual(catalogue['queue']['items'][0]['id'],'124')
            self.assertEqual(catalogue['series']['124']['number'],2)
            fetch.assert_not_called()
        self.assertEqual(self.host.jobs.list(),[])

    async def test_controller_job_states_decorate_civitai_copies(self):
        job = self.host.timeline_job({'folder':self.folder,'clip':self.entry['id']})
        base = '/sam3d_funscript/civitai/'+self.folder
        catalogue = await (await self.client.get(base)).json()
        self.assertEqual(catalogue['items']['123'][0]['queue_state'],'waiting')
        self.host.jobs.update(job['id'],status='running',worker='main')
        catalogue = await (await self.client.get(base)).json()
        self.assertTrue(catalogue['items']['123'][0]['processing'])
        self.assertEqual(catalogue['items']['123'][0]['queue_state'],'processing')

    async def test_gallery_status_and_category_response_do_not_scan_the_library(self):
        context=await (await self.client.get('/sam3d_funscript/companion')).json()
        self.assertTrue(context['capabilities']['clip_status'])
        base='/sam3d_funscript/civitai/'+self.folder
        from urllib.parse import urlencode
        with patch.object(module('sam3d_funscript.folder_store').FolderStore,'scan',side_effect=AssertionError('Full library scan')):
            response=await self.client.get(base+'?ids=123,124');self.assertEqual(response.status,200)
            value=await response.json();self.assertEqual(value['status_ids'],['123','124']);self.assertEqual(set(value['items']),{'123'})
            response=await self.client.post(base+'/category?ids=123',json={'name':'Fast category'})
            self.assertEqual(response.status,200);self.assertIn('Fast category',(await response.json())['categories'])
            response=await self.client.post(base+'/category?ids=invalid',json={'name':'Do not save'})
            self.assertEqual(response.status,400)
            response=await self.client.get(base+'?'+urlencode({'ids':','.join(str(i+1) for i in range(201))}))
            self.assertEqual(response.status,400)

    async def test_series_creator_appends_through_the_controller_without_queueing(self):
        base='/sam3d_funscript/civitai/'+self.folder
        value=await (await self.client.get(base+'?ids=123')).json()
        self.assertTrue(value['series_append'])
        for identifier,number in [('124',1),('125',2),('124',1)]:
            response=await self.client.post(base+'/series',json={'id':identifier,'enabled':True,'append':True,'name':'Gallery sequence'})
            self.assertEqual(response.status,200)
            self.assertEqual((await response.json())['series'],{'name':'Gallery sequence','number':number})
        self.assertEqual(self.host.jobs.list(),[])
