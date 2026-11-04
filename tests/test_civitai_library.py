"""Neutral video fixtures: discovery, existing downloads, staging and review."""
import json
import errno
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import av
import numpy as np

from sam3d_funscript.civitai_library import CivitaiLibrary, download_urls, video_extension, media_url, DOWNLOADS, CheckedRedirects
from sam3d_funscript.civitai_review import CivitaiReview, STAGING, replace_source
from sam3d_funscript.folder_store import FolderStore, ENTRY_NAMES
from sam3d_funscript.processing_store import PlanConflict

REMOTE='https://image.civitai.com/key/uuid/width=450/123.mp4'


class CivitaiLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.videos=self.root/'videos';self.videos.mkdir()
        self.fixture=self.root/'neutral.mp4'
        with av.open(str(self.fixture),'w') as out:
            stream=out.add_stream('libx264',rate=10);stream.width=64;stream.height=48;stream.pix_fmt='yuv420p'
            for i in range(10):
                for packet in stream.encode(av.VideoFrame.from_ndarray(np.full((48,64,3),i*20,np.uint8),format='rgb24')):out.mux(packet)
            for packet in stream.encode():out.mux(packet)
        self.library=CivitaiLibrary(self.root/'output');self.folders=self.library.folders
        self.folder=self.folders.prepare(str(self.videos))['folder'];self.review=CivitaiReview(self.library)
        self.env=patch.dict(os.environ,{'CIVITAI_API_TOKEN':''});self.env.start();self.addCleanup(self.env.stop)
        DOWNLOADS.clear();self.addCleanup(DOWNLOADS.clear)

    def local(self,name):
        path=self.videos/name;path.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(self.fixture,path);return path

    def download(self,identifier='123',category='Dance'):
        record={'id':int(identifier),'type':'video','username':'Creator','url':REMOTE}
        def transfer(url,path,progress):shutil.copy2(self.fixture,path);progress(path.stat().st_size,path.stat().st_size)
        with patch('sam3d_funscript.civitai_library.fetch_json',return_value={'items':[record]}),patch('sam3d_funscript.civitai_library.transfer_video',side_effect=transfer):
            return self.library.download(self.folder,identifier,category)

    def edit(self,entry):
        self.folders.open(self.folder,entry['id']);editor=self.folders.editors.read(entry['editor_session'])
        project=editor['project'];project['scripts']['L0']['actions']=[{'at':0,'pos':10},{'at':500,'pos':90}]
        project['timeline']['main']['L0']['edited']=True
        return self.folders.editors.save(entry['editor_session'],project,editor['revision'])

    def test_existing_userscript_downloads_and_duplicates_are_indexed_without_changes(self):
        originals=[self.local('September/Dance/A_civitai_123_original.mp4'),self.local('Other/B_civitai_123_fullsize.mp4'),self.local('C_civitai_456_playback (1).mp4')]
        scripts=originals[0].with_suffix('.funscript');scripts.write_text('{"actions":[]}')
        before={p:p.read_bytes() for p in originals+[scripts]}
        result=self.library.catalogue(self.folder)
        self.assertEqual(set(result['items']),{'123','456'});self.assertEqual(len(result['items']['123']),2)
        self.assertEqual(result['categories'],['Other','September/Dance'])
        self.assertTrue(any(e['processed'] for e in result['items']['123']))
        self.assertEqual(before,{p:p.read_bytes() for p in before})

    def test_userscript_library_discovery_is_local_and_does_not_scan_media(self):
        other=self.root/'other';other.mkdir()
        missing=self.folders.prepare(str(other),False)['folder'];other.rmdir()
        damaged=self.folders.path('a'*32);damaged.write_text('{broken')
        (damaged.parent/'not-a-library.json').write_text('{broken')
        with patch.object(self.folders,'scan') as scan,patch('sam3d_funscript.civitai_library.fetch_json') as fetch:
            result=self.library.libraries()
        by_id={row['folder']:row for row in result['libraries']}
        self.assertEqual(set(by_id),{self.folder,missing})
        self.assertEqual(by_id[self.folder],dict(folder=self.folder,root=str(self.videos),recursive=True,available=True))
        self.assertFalse(by_id[missing]['available']);self.assertFalse(by_id[missing]['recursive'])
        self.assertEqual(result['errors'][0]['folder'],'a'*32)
        scan.assert_not_called();fetch.assert_not_called()

    def test_gallery_status_checks_only_requested_copies_and_fresh_sidecars(self):
        original=self.local('One/Neutral_civitai_123_original.mp4')
        self.local('Two/Neutral_civitai_123_original.mp4');self.local('Other/Neutral_civitai_456_original.mp4')
        original.with_suffix('.funscript').write_text('{"actions":[]}')
        self.library.catalogue(self.folder)  # The app indexes legacy downloads.
        with patch.object(self.folders,'scan',side_effect=AssertionError('Full library scan')),patch.object(self.folders,'_entry',wraps=self.folders._entry) as entry:
            result=self.library.catalogue(self.folder,['123','999'])
            self.assertEqual(set(result['items']),{'123'});self.assertEqual(len(result['items']['123']),2)
            self.assertEqual(entry.call_count,2);self.assertEqual(result['unindexed_ids'],[])
            self.assertIn('Other',result['categories'])
            self.assertTrue(any(row['processed'] for row in result['items']['123']))
            original.with_suffix('.funscript').unlink()
            result=self.library.catalogue(self.folder,['123'])
            self.assertFalse(any(row['processed'] for row in result['items']['123']))

    def test_managed_gallery_status_works_without_a_full_index_and_keeps_unindexed_ids_explicit(self):
        self.download('123');self.download('456','Other')
        state=self.folders.read(self.folder);key=self.folders._entry_key(state)
        ENTRY_NAMES.pop(key,None)
        with patch.object(self.folders,'scan',side_effect=AssertionError('Full library scan')),patch.object(self.folders,'_entry',wraps=self.folders._entry) as entry:
            result=self.library.catalogue(self.folder,['123','999'])
            self.assertEqual(set(result['items']),{'123'});self.assertEqual(entry.call_count,1)
            self.assertEqual(result['unindexed_ids'],['999'])
            self.assertIn('Other',result['categories'])
            self.assertIn('Example',self.library.add_category(self.folder,'Example',['123'])['categories'])
            self.assertIn('123',self.library.ignore(self.folder,'123',True,['123'])['ignored'])
            self.assertEqual(self.library.catalogue(self.folder,[])['items'],{})
            with self.assertRaises(ValueError):self.library.catalogue(self.folder,['invalid'])
            with self.assertRaises(ValueError):self.library.catalogue(self.folder,[str(i+1) for i in range(201)])

    def test_existing_id_is_reused_without_request_or_move(self):
        path=self.local('Old/Creator_civitai_123_original.mp4')
        with patch('sam3d_funscript.civitai_library.fetch_json') as fetch:
            result=self.library.download(self.folder,'123','New')
        fetch.assert_not_called();self.assertTrue(result['reused']);self.assertEqual(result['entry']['category'],'Old');self.assertTrue(path.exists())

    def test_series_labels_are_local_persistent_and_independent_of_queue_and_copies(self):
        from sam3d_funscript.folder_queue import FolderQueue
        with patch('sam3d_funscript.civitai_library.fetch_json') as fetch,patch.object(self.folders,'scan') as scan:
            result=self.library.save_series(self.folder,dict(id='123',enabled=True,name='  Night walk  ',number=3))
        self.assertEqual(result,dict(id='123',series=dict(name='Night walk',number=3)))
        scan.assert_not_called();fetch.assert_not_called()
        self.assertEqual(self.folders.read(self.folder)['civitai_series'],{'123':result['series']})
        self.assertNotIn('processing_queue',self.folders.read(self.folder))
        first=self.local('Old/Creator_civitai_123_original.mp4');second=self.local('Other/Creator_civitai_123_original.mp4')
        queue=FolderQueue(self.library.root);queue.change(self.folder,'add',{'items':[{'id':'123','category':'Old'}]})
        catalogue=CivitaiLibrary(self.library.root).catalogue(self.folder)
        self.assertTrue(catalogue['series_labels']);self.assertEqual(catalogue['series'],{'123':result['series']})
        self.assertEqual([entry['series'] for entry in catalogue['items']['123']],[result['series']]*2)
        chosen=next(entry for entry in catalogue['items']['123'] if entry['category']=='Other')
        self.review.categorize(self.folder,'123',chosen['id'],'New')
        queue.change(self.folder,'remove',{'key':queue.read(self.folder)['items'][0]['key']})
        self.assertEqual(self.library.catalogue(self.folder)['series'],{'123':result['series']})
        self.folders.path(self.folder).unlink()
        self.assertEqual(CivitaiLibrary(self.library.root).catalogue(self.folder)['series'],{'123':result['series']})
        self.assertEqual(self.library.save_series(self.folder,dict(id='123',enabled=False)),dict(id='123',series=None))
        self.assertEqual(self.library.catalogue(self.folder)['series'],{})
        self.assertTrue(first.is_file());self.assertFalse(second.exists());self.assertTrue((self.videos/'New'/second.name).is_file())

    def test_series_labels_reject_invalid_values_without_replacing_saved_labels(self):
        self.library.save_series(self.folder,dict(id='123',enabled=True,name='Example',number=1))
        invalid=[dict(id='../123',enabled=False),dict(id='123',enabled='yes'),dict(id='123',enabled=True,name='',number=1),
                 dict(id='123',enabled=True,name='bad\nname',number=1),dict(id='123',enabled=True,name='Example',number=True),
                 dict(id='123',enabled=True,name='Example',number=0),dict(id='123',enabled=True,name='Example',number=1.5)]
        for options in invalid:
            with self.assertRaises(ValueError):self.library.save_series(self.folder,options)
        self.assertEqual(self.folders.read(self.folder)['civitai_series'],{'123':dict(name='Example',number=1)})

    def test_series_insertion_moves_following_labels_atomically_and_recovers_them(self):
        for identifier,name,number in [('101','Night walk',1),('102','Night walk',2),('103','Night walk',3),('104','Other series',2)]:
            self.library.save_series(self.folder,dict(id=identifier,enabled=True,name=name,number=number))
        with patch('sam3d_funscript.civitai_library.fetch_json') as fetch,patch.object(self.folders,'scan') as scan:
            result=self.library.save_series(self.folder,dict(id='105',enabled=True,name='Night walk',number=2))
        self.assertEqual(result['shifted'],{'102':dict(name='Night walk',number=3),'103':dict(name='Night walk',number=4)})
        expected={'101':dict(name='Night walk',number=1),'102':dict(name='Night walk',number=3),'103':dict(name='Night walk',number=4),
                  '104':dict(name='Other series',number=2),'105':dict(name='Night walk',number=2)}
        self.assertEqual(self.folders.read(self.folder)['civitai_series'],expected)
        self.assertNotIn('processing_queue',self.folders.read(self.folder));scan.assert_not_called();fetch.assert_not_called()
        # Saving the inserted clip again is idempotent; a free slot changes nobody else.
        self.assertNotIn('shifted',self.library.save_series(self.folder,dict(id='105',enabled=True,name='Night walk',number=2)))
        self.folders.path(self.folder).unlink()
        self.assertEqual(self.folders.read(self.folder)['civitai_series'],expected)
        self.library.save_series(self.folder,dict(id='105',enabled=False))
        self.assertNotIn('shifted',self.library.save_series(self.folder,dict(id='106',enabled=True,name='Night walk',number=2)))
        self.assertEqual(self.folders.read(self.folder)['civitai_series']['103']['number'],4)

    def test_series_insertion_overflow_leaves_every_label_unchanged(self):
        self.library.save_series(self.folder,dict(id='101',enabled=True,name='Example',number=1))
        self.library.save_series(self.folder,dict(id='102',enabled=True,name='Example',number=2**53-1))
        before=self.folders.read(self.folder)['civitai_series']
        with self.assertRaises(ValueError):self.library.save_series(self.folder,dict(id='103',enabled=True,name='Example',number=1))
        self.assertEqual(self.folders.read(self.folder)['civitai_series'],before)

    def test_series_creator_appends_once_and_continues_after_the_largest_number(self):
        with patch.object(self.folders,'scan',side_effect=AssertionError('Series creation must not scan media')):
            first=self.library.save_series(self.folder,dict(id='101',enabled=True,name='Example',append=True))
            second=self.library.save_series(self.folder,dict(id='102',enabled=True,name='Example',append=True))
            self.assertEqual(first['series']['number'],1);self.assertEqual(second['series']['number'],2)
            self.assertEqual(self.library.save_series(self.folder,dict(id='101',enabled=True,name='Example',append=True)),first)
            self.library.save_series(self.folder,dict(id='103',enabled=True,name='Example',number=10))
            result=self.library.save_series(self.folder,dict(id='104',enabled=True,name='Example',append=True))
        self.assertEqual(result['series']['number'],11);self.assertNotIn('shifted',result)
        self.assertNotIn('processing_queue',self.folders.read(self.folder))
        self.assertEqual(self.library.catalogue(self.folder,[])['series']['101'],first['series'])

    def test_series_creator_assigns_unique_numbers_to_concurrent_appends(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda identifier:CivitaiLibrary(self.library.root).save_series(self.folder,dict(id=str(identifier),enabled=True,name='Example',append=True)),range(101,105)))
        self.assertEqual(sorted(row['series']['number'] for row in results),[1,2,3,4])
        self.assertEqual(len(self.folders.read(self.folder)['civitai_series']),4)

    def test_series_creator_rejects_invalid_append_and_overflow_without_changing_labels(self):
        self.library.save_series(self.folder,dict(id='101',enabled=True,name='Example',number=2**53-1))
        before=self.folders.read(self.folder)['civitai_series']
        for options in [dict(id='102',enabled=True,name='Example',append=True),dict(id='102',enabled=True,name='Example',number=1,append='yes'),dict(id='101',enabled=False,append=True)]:
            with self.assertRaises(ValueError):self.library.save_series(self.folder,options)
            self.assertEqual(self.folders.read(self.folder)['civitai_series'],before)

    def test_browsing_saves_metadata_for_every_local_copy_and_gallery_reuses_it(self):
        first=self.local('Old/Unknown_civitai_123_original.mp4')
        second=self.local('Other/Unknown_civitai_123_original.mp4')
        before={path:path.read_bytes() for path in (first,second)}
        record={'id':123,'type':'video','url':REMOTE,'username':'ActualCreator','postId':77,'width':640,'height':960}
        with patch('sam3d_funscript.civitai_library.fetch_json',return_value={'items':[record]}):
            self.library.browse(self.folder,{})
        library=CivitaiLibrary(self.library.root)
        catalogue=library.catalogue(self.folder)
        self.assertEqual((catalogue['metadata']['known'],catalogue['metadata']['total']),(1,1))
        self.assertEqual([entry['creator_username'] for entry in catalogue['items']['123']],['ActualCreator']*2)
        self.assertEqual(before,{path:path.read_bytes() for path in before})
        with patch('sam3d_funscript.civitai_library.fetch_json',return_value={'items':[record]}) as fetch:
            library.gallery(self.folder,{'id':'123','kind':'post'})
        fetch.assert_called_once()
        self.assertEqual(parse_qs(urlsplit(fetch.call_args.args[0]).query)['postId'],['77'])

    def test_api_preserves_sort_and_cursor_order_and_filters_invalid_items(self):
        data={'items':[{'id':9,'type':'video','url':REMOTE,'stats':[]},{'id':3,'type':'video','url':REMOTE},
                       {'id':1,'type':'image','url':REMOTE},{'id':2,'type':'video','url':'http://localhost/private'}],
              'metadata':{'nextCursor':'next:9'}}
        with patch('sam3d_funscript.civitai_library.fetch_json',return_value=data) as fetch:
            result=self.library.browse(self.folder,{'site':'civitai.com','sort':'Most Collected','period':'Week','cursor':'prior:4'})
        query=parse_qs(urlsplit(fetch.call_args.args[0]).query)
        self.assertEqual(query['sort'],['Most Collected']);self.assertEqual(query['cursor'],['prior:4']);self.assertEqual(query['type'],['video'])
        self.assertEqual(query['browsingLevel'],['31'])
        self.assertEqual([i['id'] for i in result['items']],['9','3']);self.assertEqual(result['next_cursor'],'next:9')

    def test_tag_search_preserves_period_ratings_sort_and_cursor(self):
        self.library.set_token('fixture-secret')
        record={'id':9,'type':'video','url':REMOTE,'tags':[{'id':44,'name':'realistic'}]}
        for period in ('Day','Week','Month'):
            for cursor in (None,'next:9'):
                with self.subTest(period=period,cursor=cursor),patch('sam3d_funscript.civitai_library.fetch_json',return_value={'items':[record]}) as fetch:
                    result=self.library.browse(self.folder,{'tagId':'44','site':'civitai.com','sort':'Most Collected','period':period,'browsingLevel':1,'cursor':cursor})
                query=parse_qs(urlsplit(fetch.call_args.args[0]).query)
                self.assertEqual(query['tags'],['44']);self.assertEqual(query['withTags'],['true'])
                self.assertEqual(query['type'],['video']);self.assertEqual(query['period'],[period])
                self.assertEqual(query['sort'],['Most Collected']);self.assertEqual(query['browsingLevel'],['1'])
                self.assertEqual(query.get('cursor'),[cursor] if cursor else None)
                self.assertNotIn('imageId',query);self.assertEqual(fetch.call_args.args[1],'fixture-secret')
                self.assertEqual(result['items'][0]['tags'],[{'id':'44','name':'realistic'}])
        for bad in (True,0,-1,'1,2','../3',[],2**53):
            with self.subTest(bad=bad),self.assertRaises(ValueError):self.library.query({'tagId':bad})

    def test_multiple_tags_are_forwarded_together_without_extra_fetches(self):
        rows=[{'id':9,'type':'video','url':REMOTE,'tags':[{'id':44,'name':'realistic'}]},
              {'id':3,'type':'video','url':REMOTE,'tags':[]}]
        for cursor in (None,'month:next'):
            with self.subTest(cursor=cursor),patch('sam3d_funscript.civitai_library.fetch_json',return_value={'items':rows,'metadata':{'nextCursor':'next:2'}}) as fetch:
                result=self.library.browse(self.folder,{'tagIds':['44',88,'44'],'period':'Month','sort':'Most Collected','browsingLevel':1,'cursor':cursor,'username':'Creator'})
            fetch.assert_called_once()
            query=parse_qs(urlsplit(fetch.call_args.args[0]).query)
            self.assertEqual(query['tags'],['44,88']);self.assertEqual(query['period'],['Month'])
            self.assertEqual(query['sort'],['Most Collected']);self.assertEqual(query['browsingLevel'],['1'])
            self.assertEqual(query['username'],['Creator']);self.assertEqual(query.get('cursor'),[cursor] if cursor else None)
            self.assertEqual([item['id'] for item in result['items']],['9','3']);self.assertEqual(result['next_cursor'],'next:2')
            self.assertTrue(result['library']['multi_tag_browsing'])
        self.assertNotIn('tags',self.library.query({'tagIds':[]})[1])
        self.assertEqual(self.library.query({'tagIds':['44','88'],'tagId':44})[1]['tags'],'44,88')
        self.assertEqual(self.library.query({'tagIds':['44'],'tagId':88})[1]['tags'],'44,88')
        for bad in (None,True,'44,88',44,{},[0],[True],['44,88'],['../3'],[2**53],[[]],list(range(1,102))):
            with self.subTest(bad=bad),self.assertRaises(ValueError):self.library.query({'tagIds':bad})

    def test_month_tag_results_keep_order_and_cursor_when_display_tags_are_incomplete(self):
        # The search index and withTags metadata are separate upstream sources.
        # Missing display tags must not reject the page or trigger N extra lookups.
        rows=[{'id':9,'tags':[{'id':44,'name':'realistic'}]},
              {'id':3,'tags':[{'id':88,'name':'outdoors'}]},
              {'id':7,'tags':[]},{'id':2}]
        rows=[dict(type='video',url=REMOTE,**row) for row in rows]
        with patch('sam3d_funscript.civitai_library.fetch_json',return_value={'items':rows,'metadata':{'nextCursor':'month:2'}}) as fetch:
            result=self.library.browse(self.folder,{'tagId':'44','period':'Month','sort':'Most Collected','browsingLevel':1,'cursor':'month:previous'})
        fetch.assert_called_once()
        query=parse_qs(urlsplit(fetch.call_args.args[0]).query)
        self.assertEqual(query['tags'],['44']);self.assertEqual(query['period'],['Month'])
        self.assertEqual(query['sort'],['Most Collected']);self.assertEqual(query['browsingLevel'],['1'])
        self.assertEqual(query['cursor'],['month:previous']);self.assertEqual(query['withTags'],['true'])
        self.assertEqual([item['id'] for item in result['items']],['9','3','7','2'])
        self.assertEqual(result['next_cursor'],'month:2')
        self.assertEqual(result['items'][1]['tags'],[{'id':'88','name':'outdoors'}])
        self.assertEqual(result['items'][2]['tags'],[]);self.assertIsNone(result['items'][3]['tags'])

    def test_clip_tags_cache_reuses_browse_results_and_refreshes_explicitly(self):
        self.local('Example_civitai_123_original.mp4');self.library.set_token('fixture-secret')
        record={'id':123,'type':'video','url':REMOTE,'tags':[{'id':44,'name':'realistic'}]}
        with patch('sam3d_funscript.civitai_library.fetch_json',return_value={'items':[record]}):self.library.browse(self.folder,{})
        with patch('sam3d_funscript.civitai_library.fetch_json') as fetch:
            self.assertEqual(self.library.tags(self.folder,{'id':'123'})['tags'],[{'id':'44','name':'realistic'}])
            fetch.assert_not_called()
        payload={'result':{'data':{'json':[{'id':45,'name':'outdoors'},{'id':45,'name':'outdoors'},{'id':'bad','name':'invalid'},{'name':'no id'}]}}}
        with patch('sam3d_funscript.civitai_library.fetch_json',return_value=payload) as fetch:
            result=self.library.tags(self.folder,{'id':'123','force':True})
            self.assertEqual(result['tags'],[{'id':'45','name':'outdoors'}]);self.assertEqual(fetch.call_args.args[1],'fixture-secret')
        with patch('sam3d_funscript.civitai_library.fetch_json') as fetch:
            cached=CivitaiLibrary(self.library.root).tags(self.folder,{'id':'123'})
            self.assertEqual(result,cached);fetch.assert_not_called()
        self.assertEqual(self.library.catalogue(self.folder)['items']['123'][0]['civitai_metadata']['tags'],result['tags'])
        with patch('sam3d_funscript.civitai_library.fetch_json',return_value={'result':{'data':{'json':[]}}}) as fetch:
            self.assertEqual(self.library.tags(self.folder,{'id':'123','site':'civitai.com'})['tags'],[]);fetch.assert_called_once()
        with patch('sam3d_funscript.civitai_library.fetch_json') as fetch:
            self.assertEqual(self.library.tags(self.folder,{'id':'123','site':'civitai.com'})['tags'],[]);fetch.assert_not_called()
        for options in ({'id':'123','site':'example.com'},{'id':'bad'},{'id':'123','force':'yes'}):
            with self.assertRaises(ValueError):self.library.tags(self.folder,options)

    def test_tag_name_search_uses_media_tags_and_saved_key_without_scanning_clips(self):
        self.library.set_token('fixture-secret')
        rows=[{'id':44,'name':'realistic'},{'id':45,'name':'realistic style'},{'id':44,'name':'realistic'},
              {'id':'bad','name':'invalid'},{'id':46,'name':'bad\nname'}]
        for wrapper in ({'json':{'items':rows}},{'items':rows}):
            with patch('sam3d_funscript.civitai_library.fetch_json',return_value={'result':{'data':wrapper}}) as fetch,patch.object(self.folders,'scan') as scan:
                result=self.library.search_tags(self.folder,{'query':'  ReAlIsTiC  ','site':'civitai.com','browsingLevel':1,'force':True})
            self.assertEqual(result,{'query':'realistic','site':'civitai.com','tags':[{'id':'44','name':'realistic'},{'id':'45','name':'realistic style'}]})
            url,token=fetch.call_args.args;self.assertEqual(token,'fixture-secret')
            self.assertEqual(urlsplit(url).hostname,'civitai.com');self.assertEqual(urlsplit(url).path,'/api/trpc/tag.getAll')
            params=json.loads(parse_qs(urlsplit(url).query)['input'][0])['json']
            self.assertEqual(params,{'query':'realistic','entityType':['Image'],'limit':20,'page':1,'nsfwLevel':1})
            scan.assert_not_called()

    def test_tag_search_cache_persists_with_site_rating_and_account_boundaries(self):
        payload={'result':{'data':{'json':{'items':[dict(id=1,name='walking')]}}}}
        options=dict(query='walking',site='civitai.red',browsingLevel=1)
        with patch('sam3d_funscript.civitai_library.fetch_json',return_value=payload) as fetch:
            expected=self.library.search_tags(self.folder,options)
            self.assertEqual(CivitaiLibrary(self.library.root).search_tags(self.folder,options),expected)
            self.assertEqual(fetch.call_count,1)
            self.library.search_tags(self.folder,{**options,'site':'civitai.com'})
            self.library.search_tags(self.folder,{**options,'browsingLevel':31})
            self.library.set_token('different-secret')
            self.library.search_tags(self.folder,options)
            self.library.search_tags(self.folder,{**options,'force':True})
            self.assertEqual(fetch.call_count,5)
        from sam3d_funscript.civitai_tag_cache import TagSearchCache
        cache=TagSearchCache(self.library.root)
        self.assertNotIn(b'different-secret',cache.path.read_bytes())
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(cache.path)) as db,db:db.execute('UPDATE searches SET updated=0')
        with patch('sam3d_funscript.civitai_library.fetch_json',return_value=payload) as fetch:
            self.library.search_tags(self.folder,options);fetch.assert_called_once()

    def test_tag_name_search_empty_errors_and_validation(self):
        with patch('sam3d_funscript.civitai_library.fetch_json',return_value={'result':{'data':{'json':{'items':[]}}}}):
            self.assertEqual(self.library.search_tags(self.folder,{'query':'no match'})['tags'],[])
        for payload in ({'error':{}},{'result':{'data':None}},{'result':{'data':{'json':{'items':'bad'}}}}):
            with patch('sam3d_funscript.civitai_library.fetch_json',return_value=payload),self.assertRaisesRegex(ValueError,'suggestions'):
                self.library.search_tags(self.folder,{'query':'realistic'})
        for options in ({'query':[]},{'query':''},{'query':'   '},{'query':'x'*121},{'query':'bad\ntag'},
                        {'query':'realistic','site':'example.com'},{'query':'realistic','browsingLevel':True},{'query':'realistic','browsingLevel':32}):
            with patch('sam3d_funscript.civitai_library.fetch_json') as fetch,self.assertRaises(ValueError):
                self.library.search_tags(self.folder,options)
            fetch.assert_not_called()

    def test_selected_ratings_and_saved_key_are_sent_on_every_page(self):
        self.library.set_token('fixture-secret')
        for level in (1,2,4,8,16,31):
            for cursor in (None,'next:9'):
                with self.subTest(level=level,cursor=cursor),patch('sam3d_funscript.civitai_library.fetch_json',return_value={'items':[]}) as fetch:
                    self.library.browse(self.folder,{'browsingLevel':level,'cursor':cursor})
                    query=parse_qs(urlsplit(fetch.call_args.args[0]).query)
                    self.assertEqual(query['browsingLevel'],[str(level)])
                    self.assertEqual(query.get('cursor'),[cursor] if cursor else None)
                    self.assertEqual(fetch.call_args.args[1],'fixture-secret')

    def test_post_gallery_resolves_local_video_and_preserves_post_on_next_page(self):
        self.library.set_token('fixture-secret')
        record={'id':123,'type':'video','url':REMOTE,'postId':77,'username':'Creator'}
        with patch('sam3d_funscript.civitai_library.fetch_json',side_effect=[{'items':[record]}, {'items':[record,{**record,'id':124}],'metadata':{'nextCursor':'next'}}]) as fetch:
            result=self.library.gallery(self.folder,{'id':'123','kind':'post','site':'civitai.com','browsingLevel':16,'sort':'Oldest','period':'Week'})
        queries=[parse_qs(urlsplit(call.args[0]).query) for call in fetch.call_args_list]
        self.assertEqual(queries[0]['imageId'],['123']);self.assertEqual(queries[1]['postId'],['77'])
        self.assertNotIn('imageId',queries[1]);self.assertEqual(queries[1]['period'],['AllTime'])
        self.assertTrue(all(q['browsingLevel']==['16'] for q in queries))
        self.assertTrue(all(call.args[1]=='fixture-secret' for call in fetch.call_args_list))
        self.assertEqual([r['id'] for r in result['items']],['123','124'])
        self.assertEqual(result['gallery']['post_id'],'77');self.assertEqual(result['next_cursor'],'next')
        with patch('sam3d_funscript.civitai_library.fetch_json',return_value={'items':[record]}) as fetch:
            self.library.gallery(self.folder,{'id':'123','kind':'post','postId':'77','cursor':'next'})
        fetch.assert_called_once();query=parse_qs(urlsplit(fetch.call_args.args[0]).query)
        self.assertEqual(query['postId'],['77']);self.assertEqual(query['cursor'],['next'])

    def test_creator_gallery_resolves_author_without_guessing_from_filename(self):
        record={'id':123,'type':'video','url':REMOTE,'postId':77,'username':'Real_Creator'}
        with patch('sam3d_funscript.civitai_library.fetch_json',side_effect=[{'items':[record]}, {'items':[{**record,'id':125,'postId':88}]}]) as fetch:
            result=self.library.gallery(self.folder,{'id':'123','kind':'creator'})
        query=parse_qs(urlsplit(fetch.call_args.args[0]).query)
        self.assertEqual(query['username'],['Real_Creator']);self.assertNotIn('postId',query)
        self.assertEqual(query['period'],['AllTime']);self.assertEqual(result['gallery']['username'],'Real_Creator')
        with patch('sam3d_funscript.civitai_library.fetch_json',return_value={'items':[]}) as fetch:
            self.library.gallery(self.folder,{'id':'123','kind':'creator','username':'Real_Creator','cursor':'next'})
        fetch.assert_called_once()

    def test_galleries_do_not_fall_back_to_unrelated_videos(self):
        record={'id':123,'type':'video','url':REMOTE}
        for data in ({'items':[]},{'items':[record]},{'items':[{**record,'id':999,'postId':77,'username':'Other'}]}):
            for kind in ('post','creator'):
                with self.subTest(data=data,kind=kind),patch('sam3d_funscript.civitai_library.fetch_json',return_value=data) as fetch,self.assertRaises(ValueError):
                    self.library.gallery(self.folder,{'id':'123','kind':kind})
                fetch.assert_called_once()
        with patch('sam3d_funscript.civitai_library.fetch_json',return_value={'items':[{**record,'postId':88}]}),self.assertRaisesRegex(ValueError,'outside the requested post'):
            self.library.gallery(self.folder,{'id':'123','kind':'post','postId':'77'})
        for options in ({'id':'123','kind':'unknown'},{'id':'../123','kind':'post'},{'id':'123','kind':'post','postId':'bad'}):
            with patch('sam3d_funscript.civitai_library.fetch_json') as fetch,self.assertRaises(ValueError):self.library.gallery(self.folder,options)
            fetch.assert_not_called()

    def test_download_lookup_does_not_fall_back_to_public_ratings(self):
        self.library.set_token('fixture-secret')
        def fetch(url,token):
            query=parse_qs(urlsplit(url).query)
            self.assertEqual(query['imageId'],['123']);self.assertEqual(token,'fixture-secret')
            return {'items':[{'id':123,'type':'video','username':'Creator','url':REMOTE}] if query.get('browsingLevel')==['31'] else []}
        def transfer(url,path,progress):shutil.copy2(self.fixture,path)
        with patch('sam3d_funscript.civitai_library.fetch_json',side_effect=fetch),patch('sam3d_funscript.civitai_library.transfer_video',side_effect=transfer):
            result=self.library.download(self.folder,'123','Dance')
        self.assertTrue(result['entry']['civitai_temporary'])

    def test_download_does_not_require_hard_links(self):
        with patch('sam3d_funscript.civitai_library.os.link',side_effect=PermissionError(errno.EACCES,'CIFS denies hard links')) as link:
            entry=self.download()['entry']
        link.assert_not_called()
        self.assertEqual((self.videos/entry['name']).read_bytes(),self.fixture.read_bytes())
        self.assertTrue(entry['civitai_temporary'])
        self.assertEqual(list(self.videos.rglob('*.part')),[])

    def test_download_preserves_a_destination_created_during_transfer(self):
        target=self.videos/STAGING/'123'/'Creator_civitai_123_original.mp4'
        record={'id':123,'type':'video','username':'Creator','url':REMOTE}
        def transfer(url,path,progress):
            shutil.copy2(self.fixture,path);target.write_bytes(b'existing file')
        with patch('sam3d_funscript.civitai_library.fetch_json',return_value={'items':[record]}),patch('sam3d_funscript.civitai_library.transfer_video',side_effect=transfer):
            with self.assertRaises(FileExistsError):self.library.download(self.folder,'123','Dance')
        self.assertEqual(target.read_bytes(),b'existing file')
        self.assertEqual(list(self.videos.rglob('*.part')),[])

    def test_failed_download_rename_removes_reservation_and_allows_retry(self):
        replace=os.replace
        def fail_publish(source,target):
            if Path(source).name.startswith('.s3f-download-'):raise PermissionError(errno.EACCES,'Rename denied')
            return replace(source,target)
        with patch('sam3d_funscript.civitai_library.os.replace',side_effect=fail_publish):
            with self.assertRaises(PermissionError):self.download()
        self.assertEqual(list((self.videos/STAGING/'123').iterdir()),[])
        self.assertEqual(DOWNLOADS[(self.folder,'123')]['state'],'error')
        entry=self.download()['entry']
        self.assertEqual((self.videos/entry['name']).read_bytes(),self.fixture.read_bytes())

    def test_bad_api_data_and_sites_fail_cleanly(self):
        for options in ({'site':'localhost'},{'sort':'garbage'},{'imageId':'../1'}):
            with self.assertRaises(ValueError):self.library.query(options)
        for level in (None,True,0,-1,32,63,1.5,'16',[]):
            with self.subTest(level=level),self.assertRaises(ValueError):self.library.query({'browsingLevel':level})
        for data in ([],{'items':None},{'items':[],'metadata':{'nextCursor':[]}}):
            with patch('sam3d_funscript.civitai_library.fetch_json',return_value=data),self.assertRaises(ValueError):self.library.browse(self.folder,{})

    def test_original_downloads_never_keep_thumbnail_transforms(self):
        urls=download_urls(REMOTE+'?width=300&token=example')
        self.assertEqual(len(urls),3);self.assertTrue(all('width=' not in u and 'token=example' in u for u,k in urls))
        self.assertTrue(urls[-1][0].endswith('transcode=true,original=true,quality=100/123.mp4?token=example'))
        for url in ('http://image.civitai.com/x','https://image.civitai.com.evil/x','https://user@image.civitai.com/x','https://localhost/x'):
            with self.assertRaises(ValueError):media_url(url)

    def test_staging_survives_restart_without_scripts_or_category_move(self):
        entry=self.download(category='')['entry'];editor=self.edit(entry)
        self.assertTrue(entry['civitai_temporary']);self.assertTrue(entry['name'].startswith(STAGING+'/123/'))
        self.assertFalse(list(self.videos.rglob('*.funscript')))
        reopened=CivitaiLibrary(self.library.root);item=reopened.catalogue(self.folder)['items']['123'][0]
        self.assertEqual(item['id'],entry['id']);self.assertTrue(item['civitai_temporary'])
        self.assertEqual(reopened.folders.editors.read(entry['editor_session']),editor)

    def test_compact_approval_moves_without_library_scans_or_video_copy(self):
        entry=self.download()['entry'];editor=self.edit(entry)
        old_path=self.videos/entry['name'];inode=old_path.stat().st_ino
        with patch.object(self.folders,'scan',side_effect=AssertionError('No library scan')),\
             patch('sam3d_funscript.civitai_review.shutil.copyfileobj',side_effect=AssertionError('No byte copy')):
            result=self.review.approve(self.folder,entry['id'],'Final',editor['revision'],compact=True)
            current,path=self.folders.entry(self.folder,entry['id'])
            self.assertEqual(result['listing']['entries'],[current])
            self.assertTrue(result['listing']['partial']);self.assertEqual(current['status'],'approved')
            self.assertEqual(path.stat().st_ino,inode);self.assertFalse(old_path.exists())
            self.assertEqual(path.read_bytes(),self.fixture.read_bytes())
            # Next open resolves the relocated stable ID without rebuilding names.
            self.assertEqual(self.folders.open(self.folder,entry['id'])['name'],current['name'])

    def test_compact_approval_falls_back_to_copy_when_links_are_unavailable(self):
        entry=self.download()['entry'];editor=self.edit(entry)
        with patch('sam3d_funscript.civitai_review.os.link',side_effect=OSError(errno.EXDEV,'Different disks')):
            result=self.review.approve(self.folder,entry['id'],'Final',editor['revision'],compact=True)
        current=result['listing']['entries'][0];self.assertEqual(current['status'],'approved')
        self.assertEqual((self.videos/current['name']).read_bytes(),self.fixture.read_bytes())
        self.assertFalse((self.videos/entry['name']).exists())

    def test_relocation_updates_nested_references_without_visiting_pose_arrays(self):
        class PoseArray(list):
            def __iter__(self):raise AssertionError('Pose samples do not contain paths')
        samples=PoseArray([[[1.,2.,3.]]]);actions=PoseArray([{'at':0,'pos':50}])
        source={'points':samples,'scripts':{'L0':{'actions':actions}},'metadata':{'source':{'path':'old'},'source_id':'old-id'},
                'timeline':{'geometries':{'other':{'pixels':samples}},'sources':[{'data':{'metadata':{'source':{'path':'old'}}}}]},
                'references':[{'path':'old'}]}
        moved=replace_source(source,'old','new','old-id','new-id')
        self.assertIs(moved['points'],samples);self.assertIs(moved['timeline']['geometries']['other']['pixels'],samples)
        self.assertIs(moved['scripts']['L0']['actions'],actions)
        self.assertEqual(moved['metadata'],{'source':{'path':'new'},'source_id':'new-id'})
        self.assertEqual(moved['timeline']['sources'][0]['data']['metadata']['source']['path'],'new')
        self.assertEqual(moved['references'],[{'path':'new'}]);self.assertEqual(source['metadata']['source']['path'],'old')

    def test_approval_moves_video_and_exact_scripts_keeps_edits_locks_notes_and_identity(self):
        entry=self.download()['entry'];editor=self.edit(entry)
        self.folders.review(self.folder,entry['id'],4,'Keep this version')
        plan=self.folders.plans.read(entry['timeline']);plan['plan']['tracking'][0]['locked']=True;self.folders.plans.write(plan)
        old_path=self.videos/entry['name'];result=self.review.approve(self.folder,entry['id'],'Final/Dance',editor['revision'])
        self.assertFalse(old_path.exists());self.assertEqual(len(result['files']),6)
        current=result['listing']['entries'][0];self.assertEqual(current['id'],entry['id']);self.assertFalse(current['civitai_temporary']);self.assertEqual(current['quality'],4)
        self.assertEqual(current['note'],'Keep this version');self.assertEqual(current['status'],'approved')
        final=self.videos/current['name'];self.assertEqual(final.read_bytes(),self.fixture.read_bytes())
        project_path=Path(self.folders.plans.read(entry['timeline'])['project_path'])
        self.assertEqual(json.loads(project_path.with_name('source.json').read_text())['path'],str(final))
        self.assertEqual(json.loads(final.with_suffix('.funscript').read_text()),editor['project']['scripts']['L0'])
        reopened=FolderStore(self.library.root);reopened.open(self.folder,entry['id'])
        saved=reopened.editors.read(entry['editor_session'])
        self.assertEqual(saved['project']['scripts'],editor['project']['scripts']);self.assertEqual(saved['project']['metadata']['source']['path'],str(final))
        self.assertTrue(reopened.plans.read(entry['timeline'])['plan']['tracking'][0]['locked'])

    def test_approval_collision_keeps_staging_and_draft(self):
        entry=self.download()['entry'];editor=self.edit(entry)
        target=self.local('Dance/'+Path(entry['name']).name);before=target.read_bytes()
        with self.assertRaises(PlanConflict):self.review.approve(self.folder,entry['id'],'Dance',editor['revision'])
        self.assertEqual(target.read_bytes(),before);self.assertTrue((self.videos/entry['name']).exists())
        self.assertEqual(self.folders.editors.read(entry['editor_session']),editor)

    def test_card_category_moves_only_chosen_copy_with_scripts_draft_and_review(self):
        from sam3d_funscript.folder_queue import FolderQueue
        first=self.local('Old/Creator_civitai_123_original.mp4')
        second=self.local('Other/Creator_civitai_123_original.mp4')
        entry=next(row for row in self.library.catalogue(self.folder)['items']['123'] if row['category']=='Old')
        editor=self.edit(entry)
        self.folders.review(self.folder,entry['id'],5,'Keep review',True,4,tags=['example'])
        self.folders.approve(self.folder,entry['id'],editor['revision'])
        # Keep a newer draft distinct from the exported scripts.
        editor=self.folders.editors.read(entry['editor_session'])
        editor['project']['scripts']['L0']['actions'][0]['pos']=23
        editor=self.folders.editors.save(entry['editor_session'],editor['project'],editor['revision'])
        original={p.name:p.read_bytes() for p in [first,*first.parent.glob('*.funscript')]}
        queue=FolderQueue(self.library.root)
        queue.change(self.folder,'add',{'items':[{'id':'123','clip':entry['id'],'category':'Old'}]})
        with patch('sam3d_funscript.civitai_review.shutil.copyfileobj') as copy:
            result=self.review.categorize(self.folder,'123',entry['id'],'New/Nested')
            copy.assert_not_called()  # Same-filesystem category changes do not recopy video bytes.
        current=next(row for row in result['listing']['entries'] if row['id']==entry['id'])
        self.assertEqual((current['status'],current['quality'],current['note'],current['audio_sync'],current['tags']),('approved',5,'Keep review',True,['example']))
        self.assertEqual(current['name'],'New/Nested/'+first.name)
        self.assertFalse(first.exists());self.assertTrue(second.exists())
        for name,data in original.items():self.assertEqual((self.videos/'New/Nested'/name).read_bytes(),data)
        self.assertEqual(queue.read(self.folder)['items'][0]['category'],'New/Nested')
        self.folders.open(self.folder,entry['id'])
        saved=self.folders.editors.read(entry['editor_session'])
        self.assertEqual(saved['project']['scripts'],editor['project']['scripts'])
        self.assertEqual(saved['project']['metadata']['source']['path'],str(self.videos/current['name']))
        self.assertGreater(len(self.folders.versions(self.folder,entry['id'])),0)

    def test_card_category_sets_waiting_destination_and_temporary_hint_without_approval(self):
        from sam3d_funscript.folder_queue import FolderQueue
        queue=FolderQueue(self.library.root)
        queue.change(self.folder,'add',{'items':[{'id':'123','category':'Old'}]})
        self.review.categorize(self.folder,'123',None,'New')
        self.assertEqual(queue.read(self.folder)['items'][0]['category'],'New')
        entry=self.download(category='New')['entry'];editor=self.edit(entry)
        before=(self.videos/entry['name']).read_bytes()
        result=self.review.categorize(self.folder,'123',entry['id'],'Final')
        current=result['listing']['entries'][0]
        self.assertFalse(result['relocated']);self.assertTrue(current['civitai_temporary'])
        self.assertEqual((current['name'],current['category_hint'],current['status']),(entry['name'],'Final','pending'))
        self.assertEqual((self.videos/entry['name']).read_bytes(),before)
        self.assertEqual(self.folders.editors.read(entry['editor_session']),editor)
        self.assertEqual(queue.read(self.folder)['items'][0]['category'],'Final')
        state=self.folders.read(self.folder);state['processing_queue']['items'][0]['state']='processing';self.folders.write(state)
        with self.assertRaisesRegex(PlanConflict,'processing'):
            self.review.categorize(self.folder,'123',entry['id'],'Blocked')
        self.assertEqual(self.folders.read(self.folder)['civitai'][entry['id']]['category'],'Final')

    def test_card_category_unopened_clip_and_cross_device_fallback(self):
        path=self.local('Old/Creator_civitai_123_original.mp4')
        entry=self.library.catalogue(self.folder)['items']['123'][0]
        with patch('sam3d_funscript.civitai_review.os.link',side_effect=OSError(errno.EXDEV,'Other device')):
            result=self.review.categorize(self.folder,'123',entry['id'],'New')
        self.assertTrue(result['relocated']);self.assertFalse(path.exists())
        self.assertEqual((self.videos/'New'/path.name).read_bytes(),self.fixture.read_bytes())
        self.assertIsNone(self.folders.editors.read(entry['editor_session']))
        self.folders.open(self.folder,entry['id'])

    def test_card_category_conflicts_and_failed_commit_keep_original(self):
        from sam3d_funscript.folder_store import ACTIVE, REVIEW_LEASES
        import time
        path=self.local('Old/Creator_civitai_123_original.mp4')
        entry=self.library.catalogue(self.folder)['items']['123'][0];editor=self.edit(entry)
        for invalid in ('../escape','/absolute',''):
            with self.assertRaises(ValueError):self.review.categorize(self.folder,'123',entry['id'],invalid)
        with self.assertRaises(PlanConflict):self.review.categorize(self.folder,'456',entry['id'],'New')
        collision=self.local('New/'+path.name)
        with self.assertRaises(PlanConflict):self.review.categorize(self.folder,'123',entry['id'],'New')
        collision.unlink()
        collision.with_suffix('.roll.funscript').write_text('Existing destination script')
        with self.assertRaises(PlanConflict):self.review.categorize(self.folder,'123',entry['id'],'New')
        collision.with_suffix('.roll.funscript').unlink()
        with patch.dict(ACTIVE,{entry['timeline']:-1}),self.assertRaisesRegex(PlanConflict,'processing'):
            self.review.categorize(self.folder,'123',entry['id'],'New')
        with patch.dict(REVIEW_LEASES,{(self.folder,'other-client'):(entry['id'],time.monotonic()+30)}),self.assertRaisesRegex(PlanConflict,'another review'):
            self.review.categorize(self.folder,'123',entry['id'],'New')
        original=self.folders.path(self.folder).read_bytes()
        with patch.object(self.folders,'write',side_effect=OSError('Commit failed')),self.assertRaisesRegex(OSError,'Commit failed'):
            self.review.categorize(self.folder,'123',entry['id'],'New')
        self.assertEqual(self.folders.path(self.folder).read_bytes(),original)
        self.assertEqual(self.folders.editors.read(entry['editor_session']),editor)
        self.assertTrue(path.exists());self.assertEqual(list((self.videos/'New').iterdir()),[])
        self.folders.path(self.folder).unlink()
        self.assertEqual(self.folders.read(self.folder),json.loads(original),'Recovery cannot resurrect an abandoned category move')

    def test_approval_journal_stays_small_for_large_drafts_and_backups_are_removed(self):
        entry=self.download()['entry'];editor=self.edit(entry)
        editor['project']['metadata']['neutral_padding']='x'*(2*1024*1024)
        editor=self.folders.editors.save(entry['editor_session'],editor['project'],editor['revision'])
        from sam3d_funscript.reference import atomic_json
        sizes=[];backup_bytes=[]
        def observe(path,value):
            atomic_json(path,value)
            if path==self.review.journal_path(self.folder):
                sizes.append(path.stat().st_size)
                backup_bytes.append(sum(Path(p).stat().st_size for p in value['state_backups'].values()))
                self.assertNotIn('states',value)
        with patch('sam3d_funscript.civitai_review.atomic_json',side_effect=observe):
            self.review.approve(self.folder,entry['id'],'Final',editor['revision'])
        self.assertGreater(len(sizes),6)
        self.assertLess(max(sizes),16*1024)
        self.assertGreater(min(backup_bytes),2*1024*1024)
        self.assertEqual(list(self.review.journal_path(self.folder).parent.glob('*.backup')),[])

    def test_legacy_embedded_state_journal_still_recovers(self):
        entry=self.download()['entry'];editor=self.edit(entry)
        path=self.review.journal_path(self.folder);path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps({'committed':False,'old_files':[],'new_files':[],
                                  'states':{str(self.folders.editors.path(entry['editor_session'])):editor}}))
        self.review.recover(self.folder)
        self.assertEqual(self.folders.editors.read(entry['editor_session']),editor)
        self.assertFalse(path.exists())

    def test_category_failure_after_folder_save_rolls_back_recovery_copy_too(self):
        path=self.local('Old/Creator_civitai_123_original.mp4')
        entry=self.library.catalogue(self.folder)['items']['123'][0];self.edit(entry)
        before=self.folders.read(self.folder);write=self.folders.write
        def fail_after_write(state):
            write(state)
            if state.get('civitai',{}).get(entry['id'],{}).get('category')=='New':
                raise OSError('Simulated failure after folder commit')
        with patch.object(self.folders,'write',side_effect=fail_after_write),self.assertRaisesRegex(OSError,'after folder commit'):
            self.review.categorize(self.folder,'123',entry['id'],'New')
        self.assertTrue(path.exists())
        self.folders.path(self.folder).unlink()
        self.assertEqual(self.folders.read(self.folder),before)

    def test_relocation_failure_after_rewriting_editor_restores_original_bytes(self):
        entry=self.download()['entry'];editor=self.edit(entry)
        original=self.folders.editors.path(entry['editor_session']).read_bytes()
        write=self.folders.write
        def fail_commit(state):
            if state.get('civitai',{}).get(entry['id'],{}).get('temporary') is False:
                raise OSError('Interrupted folder commit')
            return write(state)
        with patch.object(self.folders,'write',side_effect=fail_commit),self.assertRaisesRegex(OSError,'Interrupted'):
            self.review.approve(self.folder,entry['id'],'Final',editor['revision'])
        self.assertEqual(self.folders.editors.path(entry['editor_session']).read_bytes(),original)
        self.assertTrue((self.videos/entry['name']).is_file())
        self.assertEqual(list((self.videos/'Final').iterdir()),[])
        self.assertFalse(self.review.journal_path(self.folder).exists())

    def test_approval_failure_recovers_staged_clip_and_leaves_no_partial_library_files(self):
        entry=self.download()['entry'];editor=self.edit(entry)
        with patch('sam3d_funscript.civitai_review.os.link',side_effect=OSError(errno.EXDEV,'Different disks')),\
             patch('sam3d_funscript.civitai_review.shutil.copyfileobj',side_effect=OSError('Disk full')),self.assertRaises(OSError):
            self.review.approve(self.folder,entry['id'],'Dance',editor['revision'])
        self.assertTrue((self.videos/entry['name']).exists());self.assertEqual(list((self.videos/'Dance').iterdir()),[])
        self.assertEqual(self.folders.editors.read(entry['editor_session'])['project']['scripts'],editor['project']['scripts'])
        result=self.review.approve(self.folder,entry['id'],'Dance',editor['revision'],True,self.folders.script_versions(self.videos/entry['name']))
        self.assertTrue(result['relocated'])

    def test_restart_rolls_back_an_uncommitted_category_transfer(self):
        entry=self.download()['entry'];editor=self.edit(entry)
        with patch('sam3d_funscript.civitai_review.os.link',side_effect=OSError(errno.EXDEV,'Different disks')),\
             patch('sam3d_funscript.civitai_review.shutil.copyfileobj',side_effect=KeyboardInterrupt),self.assertRaises(KeyboardInterrupt):
            self.review.approve(self.folder,entry['id'],'Dance',editor['revision'])
        self.assertTrue(self.review.journal_path(self.folder).exists())
        reopened=CivitaiLibrary(self.library.root);item=reopened.catalogue(self.folder)['items']['123'][0]
        self.assertTrue(item['civitai_temporary']);self.assertTrue((self.videos/entry['name']).exists())
        self.assertEqual(list((self.videos/'Dance').iterdir()),[])
        self.assertEqual(self.folders.editors.read(entry['editor_session'])['project']['scripts'],editor['project']['scripts'])

    def test_restart_finishes_a_committed_transfer_and_keeps_new_source(self):
        entry=self.download()['entry'];editor=self.edit(entry);recover=self.review.recover
        def interrupted_cleanup(folder):
            path=self.review.journal_path(folder)
            if path.exists() and json.loads(path.read_text())['committed']:raise KeyboardInterrupt()
            return recover(folder)
        with patch.object(self.review,'recover',side_effect=interrupted_cleanup),self.assertRaises(KeyboardInterrupt):
            self.review.approve(self.folder,entry['id'],'Dance',editor['revision'])
        reopened=CivitaiLibrary(self.library.root);item=reopened.catalogue(self.folder)['items']['123'][0]
        self.assertFalse(item['civitai_temporary']);self.assertFalse((self.videos/entry['name']).exists())
        self.assertTrue((self.videos/item['name']).exists());self.assertEqual(item['id'],entry['id'])
        reopened.folders.open(self.folder,entry['id'])
        self.assertEqual(reopened.folders.editors.read(entry['editor_session'])['project']['scripts'],editor['project']['scripts'])

    def test_reject_deletes_owned_temporary_video_but_preserves_existing_library(self):
        staged=self.download()['entry'];self.edit(staged)
        existing=self.local('Old/Creator_civitai_456_original.mp4');script=existing.with_suffix('.funscript');script.write_text('{}')
        local=self.library.catalogue(self.folder)['items']['456'][0]
        self.assertTrue(self.review.reject(self.folder,staged['id'])['deleted']);self.assertFalse((self.videos/staged['name']).exists())
        self.assertFalse(self.review.reject(self.folder,local['id'])['deleted']);self.assertTrue(existing.exists());self.assertEqual(script.read_text(),'{}')
        self.assertIn('123',self.library.catalogue(self.folder)['ignored'])

    def test_manual_file_inside_staging_is_not_owned_and_is_not_deleted(self):
        path=self.local(STAGING+'/777/X_civitai_777_original.mp4');entry=self.library.catalogue(self.folder)['items']['777'][0]
        self.assertFalse(self.review.reject(self.folder,entry['id'])['deleted']);self.assertTrue(path.exists())

    def test_ignore_restore_existing_copies_is_shared_with_folder_and_keeps_notes(self):
        self.local('Old/C_civitai_123_original.mp4');entry=self.library.catalogue(self.folder)['items']['123'][0]
        self.folders.review(self.folder,entry['id'],3,'Keep note')
        self.library.ignore(self.folder,'123',True);self.assertEqual(self.folders.scan(self.folder)['counts']['ignored'],1)
        self.library.ignore(self.folder,'123',False);self.assertEqual(self.folders.scan(self.folder)['counts']['pending'],1)
        self.assertEqual(self.folders.scan(self.folder)['entries'][0]['note'],'Keep note')

    def test_selected_bulk_only_processes_selected_unscripted_nonignored_clips(self):
        for id in ('1','2','3','4'):self.local('X_civitai_'+id+'_original.mp4')
        index=self.library.catalogue(self.folder)['items'];ids={k:v[0]['id'] for k,v in index.items()}
        (self.videos/'X_civitai_2_original.funscript').write_text(json.dumps({'actions':[{'at':0,'pos':20},{'at':1000,'pos':80}]}));self.library.ignore(self.folder,'3',True)
        visited=[];result=self.folders.process_batch(self.folder,'',lambda e:visited.append(e['id']),clip_ids=[ids['1'],ids['2'],ids['3']])
        self.assertEqual(visited,[ids['1']]);self.assertEqual(result['total'],1)
        self.assertFalse((self.videos/'X_civitai_1_original.funscript').exists())
        with self.assertRaises(PlanConflict):self.folders.batch_entries(self.folder,clip_ids=['a'*32])
        with self.assertRaises(ValueError):self.folders.batch_entries(self.folder,clip_ids=[])

    def test_failed_download_cleans_parts_and_rejects_html_and_avif(self):
        for content in (b'<html>Not a video</html>',b'\x00\x00\x00\x20ftypavif'+b'0'*40):
            file=self.root/'bad.part';file.write_bytes(content)
            with self.assertRaises(ValueError):video_extension(file)
        with patch('sam3d_funscript.civitai_library.fetch_json',return_value={'items':[{'id':123,'type':'video','url':REMOTE}]}),patch('sam3d_funscript.civitai_library.transfer_video',side_effect=lambda u,p,f:p.write_text('<html>access denied</html>')),self.assertRaises(ValueError):
            self.library.download(self.folder,'123','Dance')
        self.assertFalse(list(self.videos.rglob('*.part')));self.assertFalse(list(self.videos.rglob('*.mp4')))

    def test_category_traversal_and_symlink_escape_are_refused(self):
        for category in ('../outside','/tmp','a/../../b','.hidden','a\\b'):
            with self.assertRaises(ValueError):self.library.add_category(self.folder,category)
        (self.videos/STAGING).symlink_to(self.root,target_is_directory=True)
        with self.assertRaises(ValueError):self.download()
        self.assertFalse((self.root/'123').exists())

    def test_api_key_is_private_not_in_catalogue_and_redirects_are_restricted(self):
        self.library.set_token('fixture-secret');path=self.library.root/'civitai/api-key'
        self.assertEqual(path.stat().st_mode&0o777,0o600)
        result=self.library.catalogue(self.folder);self.assertTrue(result['token_configured']);self.assertNotIn('fixture-secret',json.dumps(result))
        with self.assertRaises(ValueError):CheckedRedirects(False).redirect_request(None,None,302,'',{},'https://elsewhere.test')
        with self.assertRaises(ValueError):CheckedRedirects(True).redirect_request(None,None,302,'',{},'http://127.0.0.1/private')
        self.assertEqual(self.library.set_token(''),{'configured':False})


if __name__=='__main__':unittest.main()
