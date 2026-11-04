"""Persistent queue behavior using neutral videos and a stub inference callback."""
import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import shutil

import test_civitai_library as fixtures
from sam3d_funscript.folder_queue import FolderQueue
from sam3d_funscript.folder_store import ACTIVE, BATCH_RUNNING
from sam3d_funscript.processing_store import PlanConflict


class FolderQueueTests(unittest.TestCase):
    setUp=fixtures.CivitaiLibraryTests.setUp
    local=fixtures.CivitaiLibraryTests.local
    edit=fixtures.CivitaiLibraryTests.edit

    def queue(self, ids):
        queue=FolderQueue(self.library.root)
        queue.change(self.folder,'add',{'items':[{'id':str(i),'category':'Dance'} for i in ids]})
        return queue

    def test_processing_method_is_remembered_and_can_change_between_active_clips(self):
        queue=self.queue([1001,1002]);before=queue.read(self.folder)
        result=queue.change(self.folder,'method',{'method':'cotracker'})
        self.assertEqual(result['items'],before['items']);self.assertEqual(result['automatic_method'],'cotracker')
        started=queue.start(self.folder)
        result=FolderQueue(self.library.root).change(self.folder,'method',{'method':'sam3d'})
        self.assertEqual(result['ticket'],started['ticket']);self.assertEqual(result['stage'],'queued')
        self.assertEqual(result['automatic_method'],'sam3d')
        with self.assertRaises(ValueError):queue.change(self.folder,'method',{'method':'unknown'})

    def network(self):
        def fetch(url,token):
            identifier=int(parse_qs(urlsplit(url).query)['imageId'][0])
            return {'items':[{'id':identifier,'type':'video','username':'Neutral','url':f'https://image.civitai.com/key/uuid/width=450/{identifier}.mp4'}]}
        mocks=[patch('sam3d_funscript.civitai_library.fetch_json',side_effect=fetch),
               patch('sam3d_funscript.civitai_library.transfer_video',side_effect=lambda url,path,progress:shutil.copy2(self.fixture,path))]
        result=[mock.start() for mock in mocks]
        for mock in mocks:self.addCleanup(mock.stop)
        return result

    def draft(self, identifier):
        self.local(f'Neutral_civitai_{identifier}_original.mp4')
        entry = self.library.catalogue(self.folder)['items'][str(identifier)][0]
        self.folders.open(self.folder, entry['id'])
        plan = self.folders.plans.read(entry['timeline'])
        plan['editor_only'] = False
        plan['plan']['tracking'][0]['automatic'] = dict(version=1, suggest=True, people=[], review=[])
        self.folders.plans.write(plan)
        state = self.folders.read(self.folder)
        state['decisions'].setdefault(entry['id'], {})['batch_result'] = 'ready'
        self.folders.write(state)
        return entry

    def test_include_drafts_and_pending_share_one_resumable_queue(self):
        first = self.draft(1); second = self.draft(2)
        self.network(); queue = self.queue([1, 3])
        queue.change(self.folder, 'method', {'method':'cotracker'})
        included = queue.change(self.folder, 'include_drafts', {})
        self.assertEqual(included['drafts_added'], 2)
        self.assertEqual({i['id'] for i in included['items']}, {'1','2','3'})
        self.assertTrue(all(i['state']=='waiting' for i in included['items']))
        self.assertEqual(queue.change(self.folder, 'include_drafts', {})['drafts_added'], 0)
        calls = []
        def process(entry):
            calls.append((entry['id'], entry.get('_queue_task')))
            if len(calls)==1: queue.change(self.folder,'pause',{})
        queue.run(self.folder, queue.start(self.folder)['ticket'], process)
        self.assertEqual(calls, [(first['id'], 'add_cotracker')])
        restarted = FolderQueue(self.library.root)
        restarted.run(self.folder, restarted.start(self.folder)['ticket'], process)
        self.assertEqual(len(calls), 3)
        self.assertIn((second['id'], 'add_cotracker'), calls)
        self.assertEqual(sum(task is None for _, task in calls), 1)
        self.assertTrue(all(i['state']=='ready' for i in restarted.read(self.folder)['items']))
        restarted.change(self.folder,'clear_finished',{})
        self.assertEqual(restarted.change(self.folder,'include_drafts',{})['drafts_added'], 0)
        before=self.folders.editors.path(first['editor_session']).read_bytes()
        refreshed=restarted.change(self.folder,'include_drafts',{'recheck':True})
        self.assertGreaterEqual(refreshed['drafts_added'],2)
        self.assertTrue(all(i['state']=='waiting' for i in refreshed['items']))
        self.assertEqual(self.folders.editors.path(first['editor_session']).read_bytes(),before)

    def test_draft_comparison_failure_keeps_ready_draft_and_retries(self):
        entry = self.draft(1); queue = self.queue([1])
        queue.change(self.folder,'method',{'method':'cotracker'})
        queue.change(self.folder,'include_drafts',{})
        before = self.folders.editors.path(entry['editor_session']).read_bytes()
        def fail(entry): raise OSError('Vision unavailable')
        queue.run(self.folder, queue.start(self.folder)['ticket'], fail)
        row = queue.read(self.folder)['items'][0]
        self.assertEqual(row['state'],'error'); self.assertEqual(row['task'],'add_cotracker')
        decision = self.folders.read(self.folder)['decisions'][entry['id']]
        self.assertEqual(decision['batch_result'],'ready')
        self.assertNotIn('cotracker_pass_source', decision)
        self.assertEqual(before,self.folders.editors.path(entry['editor_session']).read_bytes())
        queue.change(self.folder,'retry',{'key':row['key']})
        calls=[]
        queue.run(self.folder,queue.start(self.folder)['ticket'],lambda entry:calls.append(entry['_queue_task']))
        self.assertEqual(calls,['add_cotracker'])

    def test_draft_inclusion_skips_approved_ignored_manual_and_set_aside(self):
        entries = [self.draft(i) for i in range(1,6)]
        state = self.folders.read(self.folder)
        state['decisions'][entries[0]['id']]['status']='approved'
        state['decisions'][entries[1]['id']]['status']='ignored'
        state['civitai_set_aside']={'3':dict(id='3',clip=entries[2]['id'],name=entries[2]['name'],category='')}
        self.folders.write(state)
        plan=self.folders.plans.read(entries[3]['timeline'])
        plan['plan']['tracking'][0].pop('automatic');self.folders.plans.write(plan)
        queue=FolderQueue(self.library.root)
        with self.assertRaisesRegex(ValueError,'CoTracker'):queue.change(self.folder,'include_drafts',{})
        queue.change(self.folder,'method',{'method':'cotracker'})
        self.assertEqual([i['id'] for i in queue.change(self.folder,'include_drafts',{})['items']],['5'])
        self.assertEqual([i['id'] for i in queue.change(self.folder,'include_drafts',{'recheck':True})['items']],['5'])
        # A review decision made after inclusion also protects the script.
        state=self.folders.read(self.folder);state['decisions'][entries[4]['id']]['status']='approved';self.folders.write(state)
        calls=[]
        queue.run(self.folder,queue.start(self.folder)['ticket'],lambda entry:calls.append(entry))
        self.assertEqual(calls,[])
        self.assertEqual(queue.read(self.folder)['items'][0]['state'],'approved')

    def test_selection_is_persistent_deduplicated_and_does_not_download(self):
        with patch('sam3d_funscript.civitai_library.fetch_json') as fetch:
            queue=self.queue([1,2]);self.queue([2,3])
        fetch.assert_not_called()
        saved=FolderQueue(self.library.root).read(self.folder)
        self.assertEqual([i['id'] for i in saved['items']],['1','2','3'])
        self.assertTrue(all(i['state']=='waiting' for i in saved['items']))
        with self.assertRaises(ValueError):queue.change(self.folder,'add',{'items':[{'id':'4'},{'id':'invalid'}]})
        self.assertEqual(len(queue.read(self.folder)['items']),3)

    def test_download_pass_reuses_local_clips_and_leaves_inference_for_later(self):
        self.local('Neutral_civitai_2.mp4');_,transfer=self.network();queue=self.queue([1,2,3]);processed=[]
        result=queue.run(self.folder,queue.start(self.folder,download_only=True)['ticket'],lambda entry:processed.append(entry['id']))
        self.assertEqual(processed,[])
        self.assertEqual(transfer.call_count,2)
        self.assertEqual(result['stage'],'paused');self.assertTrue(result['download_only'])
        saved=queue.read(self.folder)
        self.assertEqual([item['id'] for item in saved['items']],['1','2','3'])
        self.assertTrue(all(item['state']=='waiting' and item['clip'] for item in saved['items']))
        self.assertTrue(all(not entry['draft'] and not entry['processed'] for entries in self.library.catalogue(self.folder)['items'].values() for entry in entries))
        transitions=[];write=queue.folders.write
        def record_write(state):
            transitions.extend(i['state'] for i in state['processing_queue']['items'])
            return write(state)
        with patch.object(queue.folders,'entry',wraps=queue.folders.entry) as lookup, \
             patch.object(queue.folders,'write',side_effect=record_write), \
             patch('sam3d_funscript.civitai_library.CivitaiLibrary.download') as download:
            queue.run(self.folder,queue.start(self.folder,download_only=True)['ticket'],None)
        lookup.assert_not_called();download.assert_not_called()
        self.assertNotIn('downloading',transitions,'Local files must not masquerade as new downloads')
        self.assertEqual(transfer.call_count,2,'A repeated download pass skips existing videos')
        queue.run(self.folder,queue.start(self.folder)['ticket'],lambda entry:processed.append(entry['id']))
        self.assertEqual(len(processed),3);self.assertEqual(transfer.call_count,2)
        self.assertTrue(all(item['state']=='ready' for item in queue.read(self.folder)['items']))

    def test_download_pass_restores_missing_file_even_with_a_saved_local_clip_id(self):
        _,transfer=self.network();queue=self.queue([1,2])
        queue.run(self.folder,queue.start(self.folder,download_only=True)['ticket'],None)
        old=queue.read(self.folder)['items'][0]
        entry,path=self.folders.entry(self.folder,old['clip']);path.unlink()
        queue.run(self.folder,queue.start(self.folder,download_only=True)['ticket'],None)
        self.assertEqual(transfer.call_count,3,'Only the missing file should be downloaded again')
        self.assertTrue(path.is_file())
        self.assertTrue(all(i['state']=='waiting' and i['clip'] for i in queue.read(self.folder)['items']))

    def test_download_pass_pause_resume_and_background_start(self):
        _,transfer=self.network();queue=self.queue([1,2,3])
        def transfer_and_pause(url,path,progress):
            shutil.copy2(self.fixture,path)
            queue.change(self.folder,'pause',{})
        transfer.side_effect=transfer_and_pause
        with patch('sam3d_funscript.folder_queue.threading.Thread') as worker:
            started=queue.start_downloads(self.folder)
            self.assertTrue(started['download_only']);worker.return_value.start.assert_called_once()
            self.assertEqual(transfer.call_count,0)
            with self.assertRaises(PlanConflict):queue.start(self.folder)
            worker.call_args.kwargs['target']()
        saved=queue.read(self.folder);self.assertEqual(saved['stage'],'paused')
        self.assertEqual([bool(item['clip']) for item in saved['items']],[True,False,False])
        transfer.side_effect=lambda url,path,progress:shutil.copy2(self.fixture,path)
        queue.run(self.folder,queue.start(self.folder,download_only=True)['ticket'],None)
        self.assertEqual(transfer.call_count,3)
        self.assertTrue(all(item['state']=='waiting' and item['clip'] for item in queue.read(self.folder)['items']))

    def test_download_pass_continues_after_failure_and_retry_keeps_finished_files(self):
        fetch,transfer=self.network();queue=self.queue([1,2,3]);normal=fetch.side_effect
        def fail_second(url,token):
            if parse_qs(urlsplit(url).query)['imageId']==['2']:raise OSError('Temporary download failure')
            return normal(url,token)
        fetch.side_effect=fail_second
        queue.run(self.folder,queue.start(self.folder,download_only=True)['ticket'],None)
        saved=queue.read(self.folder)
        self.assertEqual([item['state'] for item in saved['items']],['waiting','error','waiting'])
        self.assertEqual(transfer.call_count,2)
        fetch.side_effect=normal;queue.change(self.folder,'retry',{'key':saved['items'][1]['key']})
        queue.run(self.folder,queue.start(self.folder,download_only=True)['ticket'],None)
        self.assertEqual(transfer.call_count,3)
        self.assertTrue(all(item['state']=='waiting' for item in queue.read(self.folder)['items']))

    def test_set_aside_during_download_cannot_queue_later_processing(self):
        _,transfer=self.network();queue=self.queue([1,2]);normal=transfer.side_effect
        def transfer_and_set_aside(url,path,progress):
            normal(url,path,progress)
            queue.change(self.folder,'set_aside',{'items':[{'id':'1'},{'id':'2'}]})
        transfer.side_effect=transfer_and_set_aside
        queue.run(self.folder,queue.start(self.folder,download_only=True)['ticket'],None)
        self.assertEqual(transfer.call_count,1)
        saved=queue.read(self.folder)
        self.assertEqual([(item['id'],item['state']) for item in saved['items']],[('1','skipped')])
        with self.assertRaises(ValueError):queue.start(self.folder)

    def test_missing_queue_record_recovers_order_and_pending_destinations(self):
        queue=self.queue([1,2,3]);queue.change(self.folder,'first',{'key':queue.read(self.folder)['items'][2]['key']})
        expected=queue.read(self.folder)
        self.folders.path(self.folder).unlink()
        self.assertEqual(FolderQueue(self.library.root).read(self.folder),expected)
        self.assertEqual([r['id'] for r in expected['items']],['3','1','2'])
        self.assertTrue(all(r['category']=='Dance' for r in expected['items']))

    def test_record_loss_between_clips_does_not_rerun_completed_work(self):
        self.network();queue=self.queue([1,2]);calls=[]
        def process(entry):
            calls.append(entry['civitai_id'])
            self.folders.path(self.folder).unlink()
        result=queue.run(self.folder,queue.start(self.folder)['ticket'],process)
        self.assertEqual(calls,['1','2'])
        self.assertEqual(result['stage'],'complete')
        self.assertTrue(all(row['state']=='ready' for row in queue.read(self.folder)['items']))

    def test_recovered_old_runtime_keeps_queue_and_marks_active_work_interrupted(self):
        queue=self.queue([1,2]);queue.start(self.folder)
        state=self.folders.read(self.folder);state['processing_queue']['items'][0]['state']='processing';self.folders.write(state)
        self.folders.path(self.folder).unlink()
        with patch('sam3d_funscript.folder_queue.RUNTIME','another-process'):
            recovered=FolderQueue(self.library.root).read(self.folder)
        self.assertEqual(recovered['stage'],'interrupted')
        self.assertEqual([r['state'] for r in recovered['items']],['interrupted','waiting'])
        self.assertEqual([r['id'] for r in recovered['items']],['1','2'])

    def test_set_aside_preserves_draft_files_and_category_across_reloads(self):
        self.network();queue=self.queue([1,2,3])
        queue.run(self.folder,queue.start(self.folder)['ticket'],lambda entry:None)
        entries=self.library.catalogue(self.folder)['items']
        first=entries['1'][0];self.edit(first)
        before={p:p.read_bytes() for p in self.videos.rglob('*') if p.is_file()}
        editor_before=self.folders.editors.path(first['editor_session']).read_bytes()
        queue.change(self.folder,'set_aside',{'items':[{'id':'1','clip':first['id'],'category':'Separate/Long'},{'id':'2'}]})
        library=fixtures.CivitaiLibrary(self.library.root).catalogue(self.folder)
        self.assertEqual(set(library['set_aside']),{'1','2'})
        self.assertEqual(library['set_aside']['1']['category'],'Separate/Long')
        self.assertEqual(library['set_aside']['2']['category'],'Dance')
        self.assertEqual([r['id'] for r in library['queue']['items']],['3'])
        self.assertEqual(before,{p:p.read_bytes() for p in before})
        self.assertEqual(editor_before,self.folders.editors.path(first['editor_session']).read_bytes())
        self.assertEqual(library['items']['1'][0]['status'],'pending')
        with self.assertRaisesRegex(ValueError,'set-aside'):
            queue.change(self.folder,'add',{'items':[{'id':'1'}]})
        queue.change(self.folder,'restore_review',{'items':[{'id':'1'}]})
        self.assertNotIn('1',self.library.catalogue(self.folder)['set_aside'])
        self.assertEqual(self.library.catalogue(self.folder)['items']['1'][0]['category'],'Separate/Long')
        self.assertEqual([r['id'] for r in queue.read(self.folder)['items']],['3'],'Restoring must not auto-queue')

    def test_set_aside_during_processing_finishes_active_and_skips_waiting(self):
        self.network();queue=self.queue([1,2,3]);calls=[]
        def process(entry):
            calls.append(entry['civitai_id'])
            if len(calls)==1:
                queue.change(self.folder,'set_aside',{'items':[{'id':'1'},{'id':'2'}]})
        queue.run(self.folder,queue.start(self.folder)['ticket'],process)
        self.assertEqual(calls,['1','3'])
        library=self.library.catalogue(self.folder)
        self.assertEqual(set(library['set_aside']),{'1','2'})
        self.assertEqual(next(r for r in library['queue']['items'] if r['id']=='1')['state'],'ready')
        self.assertNotIn('2',library['items'],'Waiting clip was never downloaded')

    def test_folder_batches_also_skip_set_aside_clips_and_keep_manual_review(self):
        for id in (1,2,3):self.local(f'Neutral_civitai_{id}.mp4')
        entries=self.library.catalogue(self.folder)['items'];queue=FolderQueue(self.library.root)
        queue.change(self.folder,'set_aside',{'items':[{'id':'1','clip':entries['1'][0]['id']}]})
        self.assertEqual(len(self.folders.batch_entries(self.folder)),2)
        self.assertEqual(self.folders.batch_entries(self.folder,clip_ids=[entries['1'][0]['id']],reprocess=True),[])
        opened=self.folders.open(self.folder,entries['1'][0]['id'])
        self.assertTrue(opened['civitai_set_aside'],'The video can still open for manual editing')
        calls=[]
        def process(entry):
            calls.append(entry['id'])
            queue.change(self.folder,'set_aside',{'items':[{'id':'3','clip':entries['3'][0]['id']}]})
        self.folders.process_batch(self.folder,'',process)
        self.assertEqual(calls,[entries['2'][0]['id']],'An already running folder batch checks new exclusions')

    def test_set_aside_validates_whole_selection_before_mutating(self):
        self.local('Neutral_civitai_9.mp4');entry=self.library.catalogue(self.folder)['items']['9'][0]
        queue=self.queue([1,2]);before=self.folders.read(self.folder)
        for bad in ({'id':'invalid'},{'id':'2','category':'../escape'},{'id':'2','clip':entry['id']},{'id':'2','site':'localhost'}):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                queue.change(self.folder,'set_aside',{'items':[{'id':'1'},bad]})
            self.assertEqual(self.folders.read(self.folder),before)

    def test_background_worker_downloads_generates_and_keeps_temporary_drafts(self):
        fetch,transfer=self.network();queue=self.queue([1,2]);ticket=queue.start(self.folder)['ticket'];calls=[]
        result=queue.run(self.folder,ticket,lambda entry:calls.append(entry['id']))
        self.assertEqual(len(calls),2);self.assertEqual(transfer.call_count,2)
        self.assertEqual(result['stage'],'complete');self.assertEqual(len(result['completed']),2)
        rows=self.folders.scan(self.folder)['entries']
        self.assertTrue(all(e['civitai_temporary'] and e['status']=='pending' and e['batch_result']=='ready' for e in rows))
        self.assertEqual(list(self.videos.rglob('*.funscript')),[],'Draft generation never approves next to a video')
        self.assertFalse(ACTIVE);self.assertNotIn(self.folder,BATCH_RUNNING)

    def test_add_remove_and_prioritize_while_processing(self):
        self.network();queue=self.queue([1,2,3]);calls=[]
        def process(entry):
            identifier=entry['civitai_id'];calls.append(identifier)
            if identifier=='1':
                items=queue.read(self.folder)['items']
                with self.assertRaises(PlanConflict):queue.change(self.folder,'remove',{'key':items[0]['key']})
                queue.change(self.folder,'remove',{'key':items[1]['key']})
                queue.change(self.folder,'add',{'items':[{'id':'4'}]})
                last=queue.read(self.folder)['items'][-1]
                queue.change(self.folder,'first',{'key':last['key']})
        queue.run(self.folder,queue.start(self.folder)['ticket'],process)
        self.assertEqual(calls,['1','4','3'])

    def test_new_selection_after_completed_queue_replaces_stale_queued_report(self):
        self.network();queue=self.queue([1])
        queue.run(self.folder,queue.start(self.folder)['ticket'],lambda entry:None)
        queue.change(self.folder,'clear_finished',{})
        queue.change(self.folder,'add',{'items':[{'id':'2'}]})
        self.assertEqual(queue.read(self.folder)['stage'],'idle')
        listing=self.folders.scan(self.folder)
        self.assertEqual((listing['batch']['stage'],listing['batch']['total']),('idle',1))
        self.assertEqual(queue.start(self.folder)['stage'],'queued')

    def test_idle_queue_does_not_hide_a_real_local_batch_or_block_additions(self):
        queue=self.queue([1]);state=self.folders.read(self.folder)
        state['batch']=dict(stage='running',total=7,current='Local fixture',current_id=None,completed=[],failed=[],skipped=[],deferred=[])
        self.folders.write(state);BATCH_RUNNING.add(self.folder);self.addCleanup(BATCH_RUNNING.discard,self.folder)
        queue.change(self.folder,'add',{'items':[{'id':'2'}]})
        self.assertEqual([item['id'] for item in queue.read(self.folder)['items']],['1','2'])
        listing=self.folders.scan(self.folder)
        self.assertEqual((listing['batch']['stage'],listing['batch']['total']),('running',7))
        with self.assertRaises(PlanConflict):queue.start(self.folder)

    def test_pause_resume_and_retry_keep_completed_work(self):
        _,transfer=self.network();queue=self.queue([1,2,3]);calls=[]
        def process(entry):
            calls.append(entry['civitai_id'])
            if len(calls)==1:queue.change(self.folder,'pause',{})
            if entry['civitai_id']=='2':raise ValueError('Fixture tracking failure')
        queue.run(self.folder,queue.start(self.folder)['ticket'],process)
        self.assertEqual(queue.read(self.folder)['stage'],'paused');self.assertEqual(calls,['1'])
        queue.run(self.folder,queue.start(self.folder)['ticket'],process)
        items=queue.read(self.folder)['items'];self.assertEqual([i['state'] for i in items],['ready','error','ready'])
        queue.change(self.folder,'retry',{'key':items[1]['key']})
        queue.run(self.folder,queue.start(self.folder)['ticket'],lambda entry:calls.append(entry['civitai_id']))
        self.assertEqual(calls,['1','2','3','2']);self.assertEqual(transfer.call_count,3,'Retry reuses downloaded video')
        queue.change(self.folder,'clear_finished',{})
        self.assertEqual(queue.read(self.folder)['items'],[])
        self.assertEqual(len(self.folders.scan(self.folder)['entries']),3,'Clearing the queue does not delete videos')

    def test_existing_scripts_are_ready_and_never_overwritten(self):
        video=self.local('Neutral_civitai_1_original.mp4');script=video.with_suffix('.funscript');script.write_text('{"actions":[]}')
        queue=self.queue([1,2]);self.network();calls=[]
        self.assertEqual(queue.read(self.folder)['items'][0]['state'],'ready')
        queue.run(self.folder,queue.start(self.folder)['ticket'],lambda entry:calls.append(entry['civitai_id']))
        self.assertEqual(calls,['2']);self.assertEqual(script.read_text(),'{"actions":[]}')

    def test_review_decisions_update_queue_and_rejected_clips_are_not_ready(self):
        self.network();queue=self.queue([1,2])
        queue.run(self.folder,queue.start(self.folder)['ticket'],lambda entry:None)
        entries=self.folders.scan(self.folder)['entries'];first,second=entries
        saved=self.edit(first)
        self.review.approve(self.folder,first['id'],'Approved',saved['revision'])
        self.review.reject(self.folder,second['id'])
        items=queue.read(self.folder)['items']
        self.assertEqual([i['state'] for i in items],['approved','skipped'])
        self.assertTrue(items[0]['name'].startswith('Approved/'))
        self.assertTrue((self.videos/items[0]['name']).with_suffix('.funscript').exists())

    def test_restart_recovers_waiting_items_and_reserves_only_one_run(self):
        queue=self.queue([1,2]);saved=queue.start(self.folder)
        with self.assertRaises(PlanConflict):queue.start(self.folder)
        state=self.folders.read(self.folder);state['processing_queue']['stage']='running';state['processing_queue']['items'][0]['state']='downloading';self.folders.write(state)
        with patch('sam3d_funscript.folder_queue.RUNTIME','new-process'):
            restored=FolderQueue(self.library.root).read(self.folder)
            self.assertEqual(restored['stage'],'interrupted')
            self.assertEqual([i['state'] for i in restored['items']],['interrupted','waiting'])
        self.assertEqual(len(queue.read(self.folder)['items']),2)

    def test_failed_submission_and_pause_before_execution_do_not_lose_items(self):
        queue=self.queue([1]);saved=queue.start(self.folder)
        queue.failed_start(self.folder,saved['ticket'],'Missing model')
        self.assertEqual(queue.read(self.folder)['stage'],'interrupted')
        saved=queue.start(self.folder);queue.change(self.folder,'pause',{})
        with patch('sam3d_funscript.civitai_library.fetch_json') as fetch:
            result=queue.run(self.folder,saved['ticket'],lambda entry:self.fail('Paused queue ran'))
        fetch.assert_not_called();self.assertEqual(result['stage'],'paused')
        self.assertEqual(queue.read(self.folder)['items'][0]['state'],'waiting')

    def test_interrupt_releases_clip_and_preserves_queue(self):
        self.network();queue=self.queue([1,2])
        class Interrupted(Exception):pass
        def process(entry):raise Interrupted()
        with self.assertRaises(Interrupted):queue.run(self.folder,queue.start(self.folder)['ticket'],process,interrupt_errors=(Interrupted,))
        self.assertEqual([i['state'] for i in queue.read(self.folder)['items']],['interrupted','waiting'])
        self.assertFalse(ACTIVE);self.assertNotIn(self.folder,BATCH_RUNNING)


if __name__=='__main__':unittest.main()
