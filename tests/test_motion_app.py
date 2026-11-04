import asyncio
import json
from pathlib import Path
import tempfile
import unittest
import uuid

from aiohttp import web
from aiohttp.test_utils import TestServer

from motion_app.jobs import Jobs
from motion_app.scheduler import Scheduler
from motion_app.snapshots import merge


class StorageTests(unittest.TestCase):
    def test_jobs_survive_reopen_and_same_resource_cannot_run_on_two_workers(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'jobs.db'; jobs=Jobs(path)
            a=jobs.add('timeline','clip:one','One',{})
            b=jobs.add('timeline','clip:one','One again',{})
            c=jobs.add('timeline','clip:two','Two',{})
            self.assertIsNotNone(jobs.claim(a['id'],'main'))
            self.assertIsNone(jobs.claim(b['id'],'secondary'))
            self.assertIsNotNone(jobs.claim(c['id'],'secondary'))
            self.assertEqual(Jobs(path).get(a['id'])['worker'],'main')
            self.assertEqual(jobs.add('timeline','clip:one','One',{},identifier=a['id'])['id'],a['id'])
            with self.assertRaises(ValueError):jobs.add('timeline','clip:one','One',{'different':True},identifier=a['id'])

    def test_three_way_merge_preserves_unrelated_edits_and_reports_conflicts(self):
        before={'review':{'rating':2,'notes':'old'},'job':{'state':'queued'}}
        current={'review':{'rating':5,'notes':'my edit'},'job':{'state':'queued'}}
        incoming={'review':{'rating':3,'notes':'old'},'job':{'state':'complete'}}
        conflicts=[];result=merge(before,current,incoming,conflicts=conflicts)
        self.assertEqual(result,{'review':{'rating':5,'notes':'my edit'},'job':{'state':'complete'}})
        self.assertEqual(conflicts,['/review/rating'])

    def test_completed_review_rows_merge_with_user_choice_during_batch(self):
        before=[{'clip':'one','review':None,'applied':False},{'clip':'two','review':None,'applied':False}]
        current=[{'clip':'one','review':'manual','applied':True},{'clip':'two','review':None,'applied':False}]
        incoming=[{'clip':'one','review':None,'applied':False},{'clip':'two','review':'worker','applied':False}]
        conflicts=[]
        result=merge(before,current,incoming,conflicts=conflicts)
        self.assertEqual(result[0],current[0])
        self.assertEqual(result[1],incoming[1])
        self.assertFalse(conflicts)


class SnapshotTests(unittest.TestCase):
    def test_database_snapshot_and_newer_editor_edits_are_preserved(self):
        import copy
        import sqlite3
        import av
        import numpy as np
        from motion_app.snapshots import Snapshots
        from motion_app.plugin import module
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);videos=root/'videos';videos.mkdir()
            with av.open(str(videos/'neutral.mp4'),'w') as out:
                stream=out.add_stream('libx264',rate=10);stream.width=64;stream.height=64;stream.pix_fmt='yuv420p'
                for i in range(10):
                    for packet in stream.encode(av.VideoFrame.from_ndarray(np.full((64,64,3),i*20,dtype=np.uint8),format='rgb24')):out.mux(packet)
                for packet in stream.encode():out.mux(packet)
            snapshots=Snapshots(root/'output',root/'tasks')
            listing=snapshots.folders.prepare(str(videos));entry=listing['entries'][0]
            audit=module('sam3d_funscript.category_audit_store').AuditStore(root/'output')
            audit.put('test','one',{'state':'before'})
            job={'id':str(uuid.uuid4()),'kind':'timeline','worker':'test','payload':{'folder':listing['folder'],'clip':entry['id'],'operation':'detect_cuts'}}
            snapshots.prepare(job,{})
            private=root/'tasks'/job['id']/'data'
            module('sam3d_funscript.category_audit_store').AuditStore(private).put('test','two',{'state':'worker result'})
            editor=snapshots.folders.editors.read(entry['editor_session']);project=copy.deepcopy(editor['project'])
            project['scripts']['L0']['actions']=[{'at':0,'pos':42},{'at':900,'pos':72}]
            snapshots.folders.editors.save(entry['editor_session'],project,editor['revision'])
            isolated=module('sam3d_funscript.folder_store').FolderStore(private)
            isolated.review(listing['folder'],entry['id'],4,'worker note',compact=True)
            snapshots.folders.review(listing['folder'],entry['id'],5,'manual note',compact=True)
            result=snapshots.collect(job,{'ui':{}})
            self.assertTrue(result['conflicts'])
            self.assertEqual(snapshots.folders.entry(listing['folder'],entry['id'])[0]['quality'],5)
            self.assertEqual(snapshots.folders.editors.read(entry['editor_session'])['project']['scripts']['L0']['actions'],project['scripts']['L0']['actions'])
            self.assertEqual(audit.get('test','two'),{'state':'worker result'})

    def test_smb_precision_is_opt_in_and_preserves_existing_identity(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from sam3d_funscript.source_identity import source_mtime_ns
        value=SimpleNamespace(st_mtime_ns=1791400000000000087)
        with patch.dict('os.environ',{'S3F_SOURCE_TIMESTAMP_NS':'1'}):
            self.assertEqual(source_mtime_ns(value),1791400000000000087)
        with patch.dict('os.environ',{'S3F_SOURCE_TIMESTAMP_NS':'100'}):
            self.assertEqual(source_mtime_ns(value),1791400000000000000)


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.jobs=Jobs(self.root/'jobs.db');self.servers=[];self.states=[]
        workers=[]
        for name in ('main','secondary'):
            state={'running':[], 'submissions':[], 'interrupts':[]};self.states.append(state)
            app=web.Application()
            async def queue(request,s=state):return web.json_response({'queue_running':s['running'],'queue_pending':[]})
            async def info(request):return web.json_response({'protocol':1})
            async def history(request):return web.json_response({})
            async def prompt(request,s=state):
                value=await request.json();s['submissions'].append(value);s['running']=[[0,value['prompt_id']]]
                return web.json_response({'prompt_id':value['prompt_id']})
            async def interrupt(request,s=state):s['interrupts'].append(await request.json());s['running']=[];return web.Response()
            app.router.add_get('/queue',queue);app.router.add_get('/s3f-worker/info',info);app.router.add_get('/history/{id}',history)
            app.router.add_post('/prompt',prompt);app.router.add_post('/interrupt',interrupt)
            server=TestServer(app);await server.start_server();self.servers.append(server)
            workers.append({'id':name,'name':name,'url':str(server.make_url('')).rstrip('/')})
        def prepare(job,info):(self.root/job['id']).mkdir(exist_ok=True)
        def collect(job,value):return {'collected':True}
        self.scheduler=Scheduler(self.jobs,workers,prepare,collect,self.root)

    async def asyncTearDown(self):
        await self.scheduler.close()
        for server in self.servers:await server.close()
        self.temp.cleanup()

    async def until(self,predicate):
        for _ in range(150):
            if predicate():return
            await asyncio.sleep(.05)
        self.fail('Condition did not become true')

    async def test_main_first_and_secondary_concurrently_when_main_busy(self):
        a=self.jobs.add('diagnostic','a','A',{});b=self.jobs.add('diagnostic','b','B',{})
        await self.scheduler.start()
        await self.until(lambda:all(s['submissions'] for s in self.states))
        self.assertEqual(self.jobs.get(a['id'])['worker'],'main')
        self.assertEqual(self.jobs.get(b['id'])['worker'],'secondary')
        for job in (a,b):(self.root/job['id']/'receipt.json').write_text(json.dumps({'task_id':job['id']}))
        await self.until(lambda:all(self.jobs.get(j['id'])['status']=='complete' for j in (a,b)))

    async def test_busy_external_main_is_untouched_and_cancel_is_exact(self):
        external=str(uuid.uuid4());self.states[0]['running']=[[0,external]]
        a=self.jobs.add('diagnostic','a','A',{})
        await self.scheduler.start();await self.until(lambda:bool(self.states[1]['submissions']))
        self.jobs.cancel(a['id']);await self.until(lambda:bool(self.states[1]['interrupts']))
        self.assertEqual(self.states[1]['interrupts'][0],{'prompt_id':a['prompt_id']})
        self.assertEqual(self.states[0]['running'],[[0,external]])
        self.assertEqual(self.states[0]['interrupts'],[])

    async def test_restart_reconnects_without_submitting_another_prompt(self):
        a=self.jobs.add('diagnostic','a','A',{});self.jobs.claim(a['id'],'main')
        self.jobs.update(a['id'],status='submitting');self.states[0]['running']=[[0,a['prompt_id']]]
        (self.root/a['id']).mkdir()
        await self.scheduler.start();await self.until(lambda:self.jobs.get(a['id'])['status']=='running')
        (self.root/a['id']/'receipt.json').write_text(json.dumps({'task_id':a['id']}))
        await self.until(lambda:self.jobs.get(a['id'])['status']=='complete')
        self.assertFalse(self.states[0]['submissions']);self.assertFalse(self.states[1]['submissions'])

if __name__=='__main__':unittest.main()
