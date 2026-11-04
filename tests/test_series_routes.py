"""Series queue and transactional label actions, with temporary neutral files."""
import shutil
import sys
import types
import unittest
from unittest.mock import AsyncMock, patch

import test_category_routes as fixtures


class SeriesRouteTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=fixtures.CategoryRouteTests.asyncSetUp
    post=fixtures.CategoryRouteTests.post

    def library(self):
        store=fixtures.CategoryRouteTests.library(self);self.base=f'/sam3d_funscript/series/{self.folder}'
        for identifier in ('101','102'):
            path=self.root/'Walk'/f'clip_civitai_{identifier}_original.mp4';path.parent.mkdir(exist_ok=True);shutil.copy2(self.video,path)
        state=store.read(self.folder);state['recursive']=True;store.write(state)
        from frame_route_fixture.sam3d_funscript.civitai_metadata import CivitaiMetadata
        CivitaiMetadata(store.root).save([dict(id=identifier,metadata=dict(id=identifier,creator_username='Author',fetched_at='2026-10-05',site='civitai.red')) for identifier in ('101','102')])
        return store

    async def test_queue_stop_retry_comparison_and_saved_series(self):
        store=self.library();options=dict(stages=[dict(category='Walk',position=1)],threshold=.85,auto_create=False)
        self.assertIn('Walk',(await self.post('status'))['categories'])
        execution=types.SimpleNamespace(validate_prompt=AsyncMock(return_value=(True,None,['series'],{})),SENSITIVE_EXTRA_DATA_KEYS=[])
        with patch.dict(sys.modules,execution=execution):
            job=(await self.post('start',{'settings':options}))['job']
            self.assertEqual(job['total'],1);self.assertEqual(self.queued[0][2]['series']['class_type'],'S3F_SeriesBuilder')
            await self.post('start',{'settings':options},expected=409)
            self.assertEqual((await self.post('stop'))['job']['stage'],'stopped');self.assertEqual(self.queued,[])
            retry=(await self.post('retry'))['job'];self.assertNotEqual(retry['prompt_id'],job['prompt_id'])
            from frame_route_fixture.sam3d_funscript.series_builder import SeriesBuilder
            result=SeriesBuilder(store.root).run(self.folder,job['id'],comparer=lambda *args:dict(same_person=True,same_setting=True,score=.95,reason='Same jacket and room.'))
            self.queued.clear();self.assertEqual(result['stage'],'complete')
            await self.post('create',{'job':'stale','groups':[result['groups'][0]['id']]},expected=409)
            created=await self.post('create',{'job':job['id'],'groups':[result['groups'][0]['id']]})
            self.assertEqual(len(created['created']),1);status=await self.post('status');self.assertEqual(len(status['series']),2)
        for name in ('series-builder.mjs','series-builder.css'):
            response=await self.client.get('/sam3d_funscript/assets/'+name);self.assertEqual(response.status,200)

    async def test_validation_and_progress_avoid_library_scan(self):
        self.library()
        with patch('frame_route_fixture.sam3d_funscript.series_builder.SeriesBuilder.fetch_authors',return_value={'stage':'complete'}) as authors:
            self.assertEqual(await self.post('authors'),{'stage':'complete'});authors.assert_called_once_with(self.folder)
        await self.post('settings',{'stages':[{'category':'Walk','position':False}]},expected=400)
        await self.post('start',{'settings':{'stages':[]}},expected=400)
        with patch('frame_route_fixture.sam3d_funscript.series_builder.SeriesBuilder.inventory',side_effect=AssertionError('Progress must not scan clips')):
            self.assertEqual((await self.post('progress'))['job']['stage'],'idle')

    async def test_author_progress_and_errors_without_rescanning(self):
        store=self.library()
        from frame_route_fixture.sam3d_funscript.civitai_metadata import CivitaiMetadata, RUNNING
        metadata=CivitaiMetadata(store.root);self.addCleanup(RUNNING.clear)
        job=dict(kind='metadata',stage='running',completed=0,total=2,errors=[])
        RUNNING.add((str(store.root),self.folder));metadata.publish(self.folder,job)
        self.assertEqual((await self.post('status'))['metadata_job'],job)
        with patch('frame_route_fixture.sam3d_funscript.folder_store.FolderStore.scan',side_effect=AssertionError('Author progress must not scan clips')):
            self.assertEqual((await self.post('progress'))['metadata_job'],job)
            job.update(stage='complete',completed=2,errors=[dict(id='103',error='Unavailable or not accessible on this site.')])
            metadata.publish(self.folder,job);RUNNING.clear()
            self.assertEqual((await self.post('progress'))['metadata_job'],job)
        self.assertEqual((await self.post('status'))['metadata_job'],job)


if __name__=='__main__':unittest.main()
