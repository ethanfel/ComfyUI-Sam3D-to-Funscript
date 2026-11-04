import sys
sys.path.insert(0,str(__import__('pathlib').Path(__file__).resolve().parents[1]))
from pathlib import Path
import json
import av,numpy as np
from aiohttp import web
from motion_app.server import create_app
root=Path(sys.argv[1]);videos=root/'videos';videos.mkdir(parents=True,exist_ok=True)
for name in ('one','two'):
 path=videos/(name+'.mp4')
 if not path.exists():
  with av.open(str(path),'w') as out:
   stream=out.add_stream('libx264',rate=10);stream.width=320;stream.height=180;stream.pix_fmt='yuv420p'
   for i in range(20):
    rgb=np.full((180,320,3),(30,70,90),dtype=np.uint8);rgb[40:100,20+i*8:80+i*8]=[190,230,200]
    for packet in stream.encode(av.VideoFrame.from_ndarray(rgb,format='rgb24')):out.mux(packet)
   for packet in stream.encode():out.mux(packet)
app=create_app({'output':str(root/'output'),'data':str(root/'data'),'workers':[]})
folders=app['host'].folders;listing=folders.prepare(str(videos))
for entry in listing['entries']:
 folders.open(listing['folder'],entry['id']);saved=folders.editors.read(entry['editor_session']);project=saved['project']
 project['scripts']['L0']['actions']=[{'at':0,'pos':10},{'at':950,'pos':90},{'at':1900,'pos':10}]
 folders.editors.save(entry['editor_session'],project,saved['revision'])
(root/'listing.json').write_text(json.dumps(listing))
web.run_app(app,host='127.0.0.1',port=int(sys.argv[2]))
