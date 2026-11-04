from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch
import sys

from sam3d_funscript.queue_vision import prefetch_scenes
from sam3d_funscript.folder_review import preflight
from sam3d_funscript.processing_timeline import normalize_plan
from test_processing_timeline import info, region


class QueueVisionTests(unittest.TestCase):
    def test_lookahead_is_consumed_in_groups_instead_of_waking_for_one_new_clip(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            folders=SimpleNamespace(root=root,read=Mock(return_value={'root':str(root)}),clip_preset=Mock(return_value=None),
                plans=SimpleNamespace(read=Mock(return_value=None),directory=lambda session:root/session))
            entries=[dict(id=str(i),timeline=str(i),name=f'{i}.mp4',status='pending',tags=[]) for i in range(7)]
            cached=set();requests=[];leases=[]
            class Session:
                def __init__(self,*args):pass
                def __enter__(self):return self
                def __exit__(self,*args):leases.append('released')
            def analyze(info,region,root,*args,**kwargs):
                key=root.name;hit=key in cached
                if not hit:requests.append(key)
                cached.add(key)
                return {'cached':hit}
            with patch('sam3d_funscript.queue_vision.source_info',side_effect=lambda path:info(str(path))), \
                 patch('sam3d_funscript.queue_vision.detect_cuts',return_value={'source_id':'fixture','times_ms':[]}), \
                 patch('sam3d_funscript.queue_vision.CompletionSession',Session), \
                 patch('sam3d_funscript.queue_vision.analyze_scene',side_effect=analyze):
                for index in range(5):prefetch_scenes(folders,'folder',entries[index:index+4],'normal',lambda:None,lambda text:None)
                self.assertEqual(requests,['0','1','2','3','4','5','6'])
                self.assertEqual(len(leases),5)
                # Reading the next already-prepared clip did not slide ahead.
                self.assertEqual(folders.plans.read.call_count,10)

    def test_existing_manual_shots_are_not_prepared_and_plans_are_never_saved(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);current=info()
            folders=SimpleNamespace(root=root,read=lambda _:dict(root=str(root)),clip_preset=lambda *args:None,
                plans=SimpleNamespace(read=lambda _:dict(plan=normalize_plan({'tracking':[region()]},current),report={}),directory=lambda _:root))
            entry=dict(id='a',timeline='a',name='clip.mp4',status='pending',tags=[])
            with patch('sam3d_funscript.queue_vision.source_info',return_value=current), \
                 patch('sam3d_funscript.queue_vision.detect_cuts',return_value={'source_id':'fixture','times_ms':[]}), \
                 patch('sam3d_funscript.queue_vision.analyze_scene') as analyze:
                self.assertEqual(prefetch_scenes(folders,'folder',[entry],'normal',lambda:None,lambda text:None),0)
                analyze.assert_not_called()

    def test_cotracker_preflight_does_not_require_sam_or_person_detector(self):
        with tempfile.TemporaryDirectory() as directory:
            checkpoint=Path(directory)/'tracker.pth';checkpoint.write_bytes(b'test')
            paths=SimpleNamespace(get_full_path=lambda category,name:str(checkpoint) if category=='cotracker' else None)
            with patch.dict(sys.modules,{'folder_paths':paths}),patch('sam3d_funscript.automatic.detector_path',side_effect=AssertionError('No detector')):
                result=preflight({'tracker_model':'tracker.pth'},automatic_method='cotracker')
                self.assertTrue(result['ok']);self.assertEqual(len(result['checks']),1)


if __name__=='__main__':unittest.main()
