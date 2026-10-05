"""Repeatable neutral tracking trial; never opens or changes a user project."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tests'))
from test_image_motion import fixture, region
from sam3d_funscript.reference import source_info
from sam3d_funscript.image_motion import track_motion, measured_signal


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint',type=Path)
    parser.add_argument('--comfy-root',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.comfy_root: sys.path.insert(0,str(args.comfy_root))
    reports=[]
    with tempfile.TemporaryDirectory(prefix='s3f-image-trial-') as temporary:
        root=Path(temporary)
        for scenario,hidden,camera in [('moving_object',False,False),('camera_and_subject',False,True),('occluded_object',True,True),('line_drawing',False,True),('camera_only',False,True)]:
            video=root/(scenario+'.mkv');truth=fixture(video,occlusion=hidden,camera=camera,drawing=scenario in ('line_drawing','camera_only'),still=scenario=='camera_only')
            info=source_info(video)
            for backend in (['flow','cotracker'] if args.checkpoint else ['flow']):
                selected=region(info,backend)
                started=time.perf_counter()
                data=track_motion(info,selected,root/'cache',checkpoint=args.checkpoint)
                values,_=measured_signal(data,selected['image_motion'],(320,240))
                good=np.isfinite(values);expected=np.ones(len(values),bool)
                if hidden: expected[28:40]=False
                scored=good&expected
                reports.append(dict(scenario=scenario,backend=backend,frames=len(values),seconds=round(time.perf_counter()-started,3),
                    visible_frame_coverage=round(float(good[expected].mean()),4),
                    median_error_pixels=round(float(np.median(abs(values[scored]-truth[scored]))*240),4),
                    p95_error_pixels=round(float(np.percentile(abs(values[scored]-truth[scored]),95))*240,4),
                    hidden_frames_accepted=int(good[~expected].sum()),
                    recovered_after_occlusion=int(good[40:].sum()) if hidden else None))
                print(json.dumps(reports[-1]),flush=True)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(reports,indent=2)+'\n')


if __name__=='__main__': main()
