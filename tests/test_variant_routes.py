import io
import json
import sys
import types
import unittest
from unittest.mock import patch

from aiohttp import FormData
from PIL import Image
import test_frame_routes as fixture


class VariantRouteTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.FrameRouteTests.asyncSetUp

    def setup_folder(self):
        from frame_route_fixture.sam3d_funscript.variants import VariantStore
        self.video.with_suffix('.funscript').write_text(json.dumps({'actions':[{'at':0,'pos':20},{'at':100,'pos':80}]}))
        store=VariantStore(self.root/'sam3d_funscript');listing=store.folders.prepare(str(self.root),False)
        folder,clip=listing['folder'],listing['entries'][0]['id'];queued=[];running=[]
        server=sys.modules['server'].PromptServer.instance
        server.prompt_queue=types.SimpleNamespace(get_current_queue=lambda:(running,queued),delete_queue_item=lambda predicate:queued.__setitem__(slice(None),[item for item in queued if not predicate(item)]))
        return store,folder,clip,queued,running

    async def test_assets_and_current_scripts_and_queue_controls(self):
        store,folder,clip,queued,running=self.setup_folder();base=f'/sam3d_funscript/variants/{folder}/{clip}'
        for name in ('folder-variants.mjs','folder-variants.css','variant-mask.mjs'):
            response=await self.client.get('/sam3d_funscript/assets/'+name)
            self.assertEqual(response.status,200);self.assertEqual(response.headers['Cache-Control'],'no-cache')
        content=io.BytesIO();Image.new('RGB',(16,16),'teal').save(content,format='PNG')
        form=FormData();form.add_field('image',content.getvalue(),filename='ref.png',content_type='image/png')
        response=await self.client.post(base+'/upload/body',data=form);self.assertEqual(response.status,200,await response.text())
        value=await response.json();asset=value['assets']['body']
        self.assertEqual((await self.client.get(base+'/asset/'+asset)).status,200)
        seed=io.BytesIO();Image.new('L',(128,96),255).save(seed,format='PNG')
        form=FormData();form.add_field('image',seed.getvalue(),filename='seed.png',content_type='image/png');form.add_field('seed_time','0.375')
        response=await self.client.post(base+'/upload/seed',data=form);self.assertEqual(response.status,200,await response.text())
        value=await response.json();self.assertEqual(value['settings']['mask_time'],.375)
        self.assertEqual(await (await self.client.get(base+'/asset/'+value['assets']['seed'])).read(),seed.getvalue())
        script=self.video.with_suffix('.funscript')
        response=await self.client.get(base+'/script/L0?download=1');self.assertEqual(await response.read(),script.read_bytes())
        script.write_text(json.dumps({'actions':[{'at':0,'pos':40},{'at':100,'pos':60}]}))
        self.assertEqual(await (await self.client.get(base+'/script/L0')).read(),script.read_bytes(),'Script requests follow updates to the original')
        self.assertEqual((await self.client.get(base+'/script/UNKNOWN')).status,404)
        async def submit(owner,folder_id,clip_id,job):queued.append((0,job['prompt_id']))
        with patch('frame_route_fixture.sam3d_funscript.variant_routes.submit',side_effect=submit) as enqueue,patch('frame_route_fixture.sam3d_funscript.variant_media.capabilities',return_value={'available':True}) as models:
            first=await (await self.client.post(base+'/prompt',json={'request_id':'a'*32})).json()
            await self.client.post(base+'/prompt',json={'request_id':'a'*32});self.assertEqual(enqueue.call_count,1)
            status=await (await self.client.post(base+'/status',json={})).json();self.assertNotIn('capabilities',status);models.assert_not_called()
            status=await (await self.client.post(base+'/status',json={'models':True})).json();self.assertIn('capabilities',status)
            self.assertEqual((await self.client.post(base+'/save',json={'prompt':'racing edits'})).status,409)
            stopped=await (await self.client.post(base+'/stop',json={})).json();self.assertEqual(stopped['job']['state'],'stopped');self.assertEqual(queued,[])
            await self.client.post(base+'/retry',json={});self.assertEqual(enqueue.call_count,2)
            running.append(queued.pop())
            fake=types.SimpleNamespace(interrupt_processing=unittest.mock.Mock())
            with patch.dict('sys.modules',{'nodes':fake}):
                await self.client.post(base+'/stop',json={});fake.interrupt_processing.assert_called_once()
            self.assertEqual(store.folders.read(folder)['decisions'],{})


if __name__=='__main__':unittest.main()
