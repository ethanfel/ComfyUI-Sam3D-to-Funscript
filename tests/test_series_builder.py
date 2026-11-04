"""Series matching uses neutral fixtures; no model/server or remote media needed."""
import copy
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from PIL import Image
import test_civitai_library as fixtures
from sam3d_funscript.series_builder import SeriesBuilder, groups_from_pairs, settings
from sam3d_funscript.series_vision import frame_sheet, validate_comparison
from sam3d_funscript.processing_store import PlanConflict


MATCH=dict(same_person=True,same_setting=True,score=.95,reason='Consistent jacket and the same distinctive window.')


class SeriesTests(unittest.TestCase):
    setUp=fixtures.CivitaiLibraryTests.setUp
    local=fixtures.CivitaiLibraryTests.local

    def clip(self, identifier, category, author='Creator'):
        path=self.local(f'{category}/clip_civitai_{identifier}_original.mp4')
        if author:self.library.metadata.save([dict(id=identifier,metadata=dict(id=identifier,creator_username=author,fetched_at='2026-10-05',site='civitai.red'))])
        return path

    def options(self, auto=True):
        return dict(stages=[dict(category='Start',position=1),dict(category='Other start',position=1),dict(category='Finish',position=3)],threshold=.85,auto_create=auto)

    def prepare(self, auto=True, **body):
        return SeriesBuilder(self.library.root).prepare(self.folder,dict(settings=self.options(auto),**body))

    def test_same_author_order_shared_stages_and_existing_labels_are_preserved(self):
        for identifier,category,author in [('101','Finish','Creator'),('102','Other start','Creator'),('103','Start','Creator'),('201','Start','Other'),('202','Finish','Other'),('301','Start',None),('99','Start','Creator')]:
            self.clip(identifier,category,author)
        self.library.save_series(self.folder,dict(id='99',enabled=True,name='Manual',number=8))
        builder=SeriesBuilder(self.library.root);job=self.prepare();calls=[]
        def compare(a,b,*args):
            self.assertEqual(a['author'],b['author']);calls.append((a['id'],b['id']));return MATCH
        self.assertEqual(job['total'],4)
        result=builder.run(self.folder,job['id'],comparer=compare)
        self.assertEqual(result['stage'],'complete');self.assertEqual(len(calls),4)
        labels=builder.status(self.folder)['series']
        self.assertEqual(labels['99'],dict(name='Manual',number=8));self.assertNotIn('301',labels)
        self.assertEqual([labels[key]['number'] for key in ('102','103','101')],[1,2,3])
        self.assertNotEqual(labels['101']['name'],labels['201']['name'])
        self.assertEqual(self.prepare()['total'],0,'Assigned clips are not overwritten by future searches')
        self.folders.path(self.folder).unlink()
        self.assertEqual(builder.status(self.folder)['series'],labels,'Series survive recovery from the database')

    def test_preview_cache_threshold_change_and_author_filter(self):
        self.clip('101','Start');self.clip('102','Finish');self.clip('201','Start','Other');self.clip('202','Finish','Other')
        builder=SeriesBuilder(self.library.root);job=self.prepare(False,author='Creator');self.assertEqual(job['total'],1)
        result=builder.run(self.folder,job['id'],comparer=lambda *args:MATCH)
        self.assertEqual(len(result['groups']),1);self.assertEqual(builder.status(self.folder)['series'],{})
        job=self.prepare(False,author='Creator')
        def unexpected(*args):raise AssertionError('Saved comparison must be reused')
        result=builder.run(self.folder,job['id'],comparer=unexpected)
        self.assertEqual(result['cached'],1);self.assertEqual(result['errors'],[])
        response=builder.create(self.folder,job['id'],[result['groups'][0]['id']]);self.assertEqual(len(response['created']),1)
        self.assertEqual(builder.create(self.folder,job['id'],[result['groups'][0]['id']]),{'created':[]},'Creating twice is idempotent')

    def test_ignored_id_stays_excluded_when_another_local_copy_appears(self):
        self.clip('101','Start');self.clip('102','Finish')
        self.library.ignore(self.folder,'101',True)
        self.clip('101','Other start')
        job=self.prepare();self.assertEqual(job['total'],0)
        row=next(row for row in SeriesBuilder(self.library.root).status(self.folder)['entries'] if row['id']=='101')
        self.assertTrue(row['ignored'])

    def test_missing_authors_are_refetched_without_refreshing_known_authors(self):
        self.clip('101','Start');self.clip('102','Finish',None)
        builder=SeriesBuilder(self.library.root)
        with patch.object(builder.library.metadata,'start',return_value={'stage':'running'}) as start:
            builder.fetch_authors(self.folder)
        self.assertEqual(start.call_args.args[1],['102'])
        self.assertTrue(start.call_args.args[-1],'Refetch partial metadata even when fetched_at was already set')

    def test_bridge_cannot_merge_distinct_groups_and_both_visual_conditions_required(self):
        rows=[dict(id=str(i),author='Author',stage=dict(position=i,category='Example')) for i in range(1,5)]
        pairs={('1','2'):MATCH,('2','3'):MATCH,('1','3'):{**MATCH,'same_setting':False},('3','4'):{**MATCH,'same_person':False}}
        groups=groups_from_pairs(rows,pairs,.85)
        self.assertEqual([[item['id'] for item in group['items']] for group in groups],[['1','2']])

    def test_changed_source_during_request_is_not_cached_or_assigned(self):
        source=self.clip('101','Start');self.clip('102','Finish');builder=SeriesBuilder(self.library.root);job=self.prepare()
        def compare(*args):source.write_bytes(source.read_bytes()+b'changed');return MATCH
        result=builder.run(self.folder,job['id'],comparer=compare)
        self.assertEqual(result['stage'],'complete_with_errors');self.assertFalse(result['groups'])
        self.assertEqual(builder.status(self.folder)['series'],{})
        self.assertIsNone(builder.visual.get(*job['items'],job['vllm']))

    def test_category_or_manual_assignment_changes_reject_preview_atomically(self):
        self.clip('101','Start');self.clip('102','Finish');builder=SeriesBuilder(self.library.root);job=self.prepare(False)
        result=builder.run(self.folder,job['id'],comparer=lambda *args:MATCH)
        group=result['groups'][0]['id']
        builder.save(self.folder,{**self.options(False),'threshold':.9})
        with self.assertRaises(PlanConflict):builder.create(self.folder,job['id'],[group])
        builder.save(self.folder,self.options(False))
        self.library.save_series(self.folder,dict(id='101',enabled=True,name='Manual',number=4))
        with self.assertRaises(PlanConflict):builder.create(self.folder,job['id'],[group])
        self.assertEqual(builder.status(self.folder)['series'],{'101':dict(name='Manual',number=4)})

    def test_stop_resume_preserves_successful_comparisons(self):
        for identifier,category in [('101','Start'),('102','Finish'),('103','Other start')]:self.clip(identifier,category)
        builder=SeriesBuilder(self.library.root);job=self.prepare();calls=[]
        def compare(a,b,paths,options,check,progress):
            calls.append((a['id'],b['id']))
            if len(calls)==2:builder.stop(self.folder);check()
            return MATCH
        result=builder.run(self.folder,job['id'],comparer=compare)
        self.assertEqual(result['stage'],'stopped');self.assertEqual(builder.status(self.folder)['series'],{})
        builder.retry(self.folder)
        result=builder.run(self.folder,job['id'],comparer=lambda *args:MATCH)
        self.assertEqual(result['cached'],1);self.assertEqual(result['stage'],'complete')

    def test_failed_model_output_can_be_retried_without_redoing_success(self):
        for identifier,category in [('101','Start'),('102','Finish'),('103','Other start')]:self.clip(identifier,category)
        builder=SeriesBuilder(self.library.root);job=self.prepare(False);calls=[]
        def compare(a,b,*args):
            calls.append((a['id'],b['id']))
            return {**MATCH,'same_person':'yes'} if len(calls)==2 else MATCH
        result=builder.run(self.folder,job['id'],comparer=compare)
        self.assertEqual(result['stage'],'complete_with_errors');builder.retry(self.folder)
        result=builder.run(self.folder,job['id'],comparer=lambda *args:MATCH)
        self.assertEqual(result['cached'],2);self.assertEqual(len(result['groups'][0]['items']),3)

    def test_frame_sampling_and_model_payload_use_two_sheets_of_three_frames(self):
        source=self.clip('101','Start');self.clip('102','Finish');builder=SeriesBuilder(self.library.root);job=self.prepare(False)
        image=frame_sheet(source,self.root/'sheets',lambda:None)
        self.assertEqual(Image.open(io.BytesIO(image)).size,(384,936))
        with patch('sam3d_funscript.series_vision.command',side_effect=AssertionError('Use saved sheet')):
            self.assertEqual(frame_sheet(source,self.root/'sheets',lambda:None),image)
        def complete(options,payload,*args):
            pictures=[part for part in payload['messages'][1]['content'] if part['type']=='image_url']
            self.assertEqual(len(pictures),2);self.assertLessEqual(payload['max_tokens'],1000)
            self.assertTrue(all(part['image_url']['url'].startswith('data:image/jpeg;base64,') for part in pictures))
            return {'choices':[{'message':{'content':json.dumps(MATCH)}}]}
        with patch('sam3d_funscript.series_vision.completion',side_effect=complete):
            result=builder.run(self.folder,job['id'])
        self.assertEqual(result['stage'],'complete');self.assertEqual(len(result['groups']),1)

    def test_settings_validation_and_no_native_job_for_no_pairs(self):
        builder=SeriesBuilder(self.library.root)
        for value in ({'stages':[{'category':'../bad','position':1}]},{'stages':[{'category':'Start','position':True}]},{'threshold':float('nan')},{'auto_create':'yes'}):
            with self.subTest(value=value),self.assertRaises(ValueError):settings(value)
        self.clip('101','Start');self.assertEqual(self.prepare()['stage'],'complete')
        self.clip('102','Finish');job=self.prepare()
        with self.assertRaises(PlanConflict):builder.save(self.folder,self.options())
        with self.assertRaises(PlanConflict):self.prepare()


if __name__=='__main__':unittest.main()
