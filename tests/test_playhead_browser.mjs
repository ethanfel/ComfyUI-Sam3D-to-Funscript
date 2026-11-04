// Real workspace, Timeline and Motion Studio with neutral video; no GPU or live library.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import http from 'node:http';
import {spawn,spawnSync} from 'node:child_process';
const root=path.resolve('.'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'s3f-playhead-'));
const timeline='a'.repeat(32),editor='b'.repeat(32),api=`/sam3d_funscript/timelines/${timeline}`;
const generated=spawnSync(process.env.S3F_TEST_PYTHON||'/media/p5/miniforge3/envs/13_env_py313/bin/python',['-c',`
import json,sys
sys.path.insert(0,'tests')
from test_core import fixture
from sam3d_funscript.core import build_project
sequence=fixture();sequence.times_ms*=2.5
sequence.metadata.update(duration_ms=5100,source_origin_ms=250,
 processing_region=dict(id='t0',name='Full video',start_ms=0,end_ms=5100))
print(json.dumps(build_project(sequence,{})))
`],{cwd:root,encoding:'utf8'});
assert.equal(generated.status,0,generated.stderr);
let saved={revision:1,output:'neutral',project:JSON.parse(generated.stdout)};
const source=saved.project.metadata.source;
let state={session:timeline,editor_session:editor,revision:1,project:'neutral',report:null,result_current:false,
 info:{source_id:'neutral',source,start:'0',duration:'5.1',source_origin:'0.25',rate:'10',width:160,height:120,end_ms:5100},
 plan:{version:1,source_id:'neutral',tracking:[{id:'t0',name:'Full video',start_ms:0,end_ms:5100,enabled:true,locked:false,anchor:'pelvis',person:0,rois:[[0,0,1,1]],smoothing_ms:80,settings:{}}],stabilization:[],selection:[0,0],selected_ids:['t0'],join_ms:200,gap_policy:'hold',chunk_seconds:30}};
const clip=path.join(temp,'neutral.mp4');
const encode=spawnSync('ffmpeg',['-v','error','-f','lavfi','-i','testsrc2=size=160x120:rate=10','-t','6','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p',clip]);
assert.equal(encode.status,0,encode.stderr.toString());
let holdTimeline=true,releaseTimeline,savedSplitProject=null;
const server=http.createServer(async(req,res)=>{
 const url=new URL(req.url,'http://localhost');res.setHeader('Cache-Control','no-store');
 const send=(data,type='application/json')=>{res.setHeader('Content-Type',type);res.end(type==='application/json'?JSON.stringify(data):data)};
 if(url.pathname===api){
  if(req.method==='POST'){
   let body='';for await(const part of req)body+=part;state={...state,plan:JSON.parse(body).plan,revision:state.revision+1};
   if(savedSplitProject){saved={...saved,revision:saved.revision+1,project:savedSplitProject};savedSplitProject=null;state.retained_splits={revision:state.revision,regions:state.plan.tracking.map(r=>r.id)};}
   if(state.plan.tracking.some(r=>r.audio_sync)||saved.project.metadata.processing_timeline?.audio_sync_regions?.length){
    const applied=spawnSync(process.env.S3F_TEST_PYTHON||'/media/p5/miniforge3/envs/13_env_py313/bin/python',['-c',`
import json,sys
from sam3d_funscript.audio_sync import apply_regions
v=json.load(sys.stdin);changed=apply_regions(v['project'],v['plan'])
print(json.dumps(dict(changed=changed,project=v['project'])))
`],{cwd:root,input:JSON.stringify({project:saved.project,plan:state.plan}),encoding:'utf8'});
    assert.equal(applied.status,0,applied.stderr);
    const result=JSON.parse(applied.stdout);
    if(result.changed){saved={...saved,revision:saved.revision+1,project:result.project};state.audio_sync_updated={revision:state.revision,editor_revision:saved.revision};}
   }
  }
  return send(state);
 }
 if(url.pathname===api+'/frames'){
  if(holdTimeline){holdTimeline=false;await new Promise(r=>releaseTimeline=r);}
  return send({source_id:'neutral',first_frame:0,end_frame:51,times_ms:Array.from({length:51},(_,i)=>i*100),end_ms:5100});
 }
 if(url.pathname===`/sam3d_funscript/editors/${editor}`){
  if(req.method==='POST'){let body='';for await(const part of req)body+=part;saved={...saved,project:JSON.parse(body).project,revision:saved.revision+1};}
  return send(saved);
 }
 if(url.pathname==='/sam3d_funscript/reference-capabilities')return send({tracking_splits:1,timeline_scope:1});
 if(url.pathname===api+'/video'||url.pathname==='/sam3d_funscript/video/neutral'){
  const bytes=fs.readFileSync(clip),range=/^bytes=(\d+)-(\d*)$/.exec(req.headers.range||'');
  res.setHeader('Content-Type','video/mp4');res.setHeader('Accept-Ranges','bytes');
  if(range){const start=Number(range[1]),end=Math.min(bytes.length-1,range[2]?Number(range[2]):bytes.length-1);res.writeHead(206,{'Content-Range':`bytes ${start}-${end}/${bytes.length}`,'Content-Length':end-start+1});res.end(bytes.subarray(start,end+1));}
  else{res.setHeader('Content-Length',bytes.length);res.end(bytes);}return;
 }
 if(url.pathname===api+'/rendered')return send({source_id:'neutral',tracking:{},stabilization:{}});
 const file=url.pathname.startsWith('/sam3d_funscript/assets/')?path.join(root,'assets',url.pathname.split('/assets/')[1]):null;
 if(!file||!fs.existsSync(file)){res.writeHead(404);res.end();return;}
 return send(fs.readFileSync(file),({'.html':'text/html','.js':'text/javascript','.mjs':'text/javascript','.css':'text/css'})[path.extname(file)]||'application/octet-stream');
});
await new Promise(r=>server.listen(0,'127.0.0.1',r));
const base=`http://127.0.0.1:${server.address().port}`,profile=path.join(temp,'chrome');
const chrome=spawn('/opt/google/chrome/chrome',['--headless','--no-sandbox','--disable-dev-shm-usage','--disable-gpu','--no-first-run','--no-default-browser-check','--remote-debugging-port=0',`--user-data-dir=${profile}`,'about:blank'],{stdio:'ignore'});
const pause=ms=>new Promise(r=>setTimeout(r,ms));
async function until(fn,label){for(let i=0;i<200;i++){if(await fn())return;await pause(50);}throw Error('Timed out: '+label);}
let ws;const errors=[];
try{
 let port;await until(()=>{try{port=fs.readFileSync(profile+'/DevToolsActivePort','utf8').split('\n')[0];return port;}catch{return false;}},'Chrome');
 const target=(await(await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(t=>t.type==='page');
 ws=new WebSocket(target.webSocketDebuggerUrl);await new Promise(r=>ws.addEventListener('open',r,{once:true}));
 let next=0;const pending=new Map();
 ws.addEventListener('message',e=>{const m=JSON.parse(e.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);if(p)m.error?p.reject(m.error):p.resolve(m.result);}else if(m.method==='Runtime.exceptionThrown')errors.push(m.params.exceptionDetails);});
 const call=(method,params={})=>new Promise((resolve,reject)=>{const id=++next;pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}));});
 const evaluate=async expression=>{const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true,userGesture:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 await call('Runtime.enable');await call('Page.enable');await call('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await call('Page.navigate',{url:base+'/sam3d_funscript/assets/workspace.html?workspace=test'});
 await until(()=>evaluate('!!window.s3fConfigureWorkspace'),'workspace');
 await evaluate(`window.s3fWorkflowHost=()=>window;
 window.addEventListener('message',e=>{const d=e.data;if(d.type==='s3f-timeline-apply')e.source.postMessage({type:'s3f-timeline-applied',request:d.request},location.origin);if(d.type==='s3f-timeline-process'){window.lastProcess=d;e.source.postMessage({type:'s3f-timeline-progress',request:d.request,state:'queued'},location.origin)}});
 window.s3fConfigureWorkspace({host:'test',pages:[
 {key:'timeline:${timeline}',label:'Timeline',url:'processing-timeline.html?session=${timeline}&node=1'},
 {key:'motion:${editor}',label:'Motion Studio',url:'viewer.html?session=${editor}&timeline=${timeline}'}]});
 window.t=document.querySelectorAll('iframe')[0].contentWindow;window.m=document.querySelectorAll('iframe')[1].contentWindow;void 0;`);
 try{await until(()=>evaluate('!!m.s3fGetPlayhead?.()'),'Motion Studio ready while Timeline is delayed');}
 catch(error){console.error(JSON.stringify({errors,status:await evaluate('({motion:m.document.querySelector("#status")?.textContent,timeline:t.document.querySelector("#status")?.textContent,waiting:m.document.querySelector("#workflowWaiting")?.textContent})')}));throw error;}
 // Click the real curve at 2.36 s, then switch before the frame index is ready.
 await evaluate(`s3fSelectWorkspacePage('motion:${editor}');m.document.querySelector('#zoom').value='0';m.document.querySelector('#zoom').dispatchEvent(new Event('change'));m.document.querySelector('#editPoints').checked=false;`);
 const curveClick=async time=>evaluate(`(()=>{const c=m.document.querySelector('#curve');c.scrollIntoView({block:'center'});const r=c.getBoundingClientRect();for(const type of ['pointerdown','pointerup'])c.dispatchEvent(new m.PointerEvent(type,{bubbles:true,button:0,clientX:r.left+42+${time}/5100*(r.width-54),clientY:r.top+50}));})()`);
 await curveClick(2360);
 assert.ok(Math.abs(await evaluate('m.s3fGetPlayhead().time_ms')-2360)<2);
 await evaluate(`s3fSelectWorkspacePage('timeline:${timeline}')`);
 const pendingHandoff=await evaluate('({motion:m.s3fGetPlayhead(),timeline:t.s3fGetPlayhead?.()})');
 await until(()=>!!releaseTimeline,'held Timeline read');releaseTimeline();
 await until(()=>evaluate('t.s3fEditorReady&&t.document.querySelector("#source").readyState>=2&&!t.document.querySelector("#source").seeking'),'Timeline ready');
 assert.equal(await evaluate('t.s3fGetPlayhead().time_ms'),2400,'Curve click snaps to closest source frame: '+JSON.stringify({pendingHandoff,current:await evaluate('t.s3fGetPlayhead()')}));
 assert.equal(await evaluate('t.document.querySelector("#goTime").value'),'24');
 await until(()=>evaluate('Math.abs(t.document.querySelector("#source").currentTime-2.65001)<.002&&!t.document.querySelector("#source").seeking'),'source origin media seek');
 // Split and submit a selected region at precisely the shared frame.
 await evaluate('t.document.querySelector("#timelineSplit").click();t.document.querySelector("#processRegions").click()');
 await until(()=>evaluate('!!window.lastProcess'),'process request');
 assert.deepEqual(state.plan.tracking.map(r=>[r.start_ms,r.end_ms]),[[0,2400],[2400,5100]]);
 assert.equal(await evaluate('window.lastProcess.processing_scope.kind'),'regions');
 await evaluate(`s3fSelectWorkspacePage('motion:${editor}')`);
 await until(()=>evaluate('!m.document.querySelector("#video").seeking'),'Motion Studio seek');
 assert.ok(Math.abs(await evaluate('m.s3fGetPlayhead().time_ms')-2400)<1,'Return uses the snapped frame');
 assert.ok(Math.abs(await evaluate('m.document.querySelector("#video").currentTime')-2.65)<.002);
 // Playback handoff is paused; repeated tab switching never restarts media.
 await evaluate('m.document.querySelector("#video").play()');
 await until(()=>evaluate('m.s3fGetPlayhead().time_ms>2600'),'playback advanced');
 await evaluate(`window.departing=m.s3fGetPlayhead().time_ms;s3fSelectWorkspacePage('timeline:${timeline}')`);
 assert.ok(Math.abs(await evaluate('t.s3fGetPlayhead().time_ms-window.departing'))<=55);
 assert.equal(await evaluate('m.document.querySelector("#video").paused&&t.document.querySelector("#source").paused'),true);
 // Same session with changed file metadata must not inherit a stale position.
 const previous=await evaluate('t.s3fGetPlayhead().time_ms');
 assert.equal(await evaluate('t.s3fSetPlayhead({...m.s3fGetPlayhead(),source:{path:"different.mp4"},time_ms:400})'),false);
 assert.equal(await evaluate('t.s3fGetPlayhead().time_ms'),previous);
 // A saved split must appear when returning to the embedded editor, even if
 // its completion notification was missed while another refresh was pending.
 await evaluate('m.s3fFlush()');
 const split=spawnSync(process.env.S3F_TEST_PYTHON||'/media/p5/miniforge3/envs/13_env_py313/bin/python',['-c',`
import json,sys
from sam3d_funscript.processing_split import split_editor
v=json.load(sys.stdin)
print(json.dumps(split_editor(v['project'],{'t0':v['plan']['tracking']},v['plan'])))
`],{cwd:root,input:JSON.stringify({project:saved.project,plan:state.plan}),encoding:'utf8'});
 assert.equal(split.status,0,split.stderr);savedSplitProject=JSON.parse(split.stdout);
 // Apply an unchanged plan: the server can now repair its previously missed
 // split, and the actual completion broadcast must refresh Motion Studio.
 const beforeReapply=state.revision;
 await evaluate(`t.eval("const normalFetch=window.fetch;window.fetch=async(url,options={})=>{if(options.method==='POST'&&String(url).endsWith('/${timeline}')){window.fetch=normalFetch;const response=await normalFetch(url,options);await response.text();throw new DOMException('signal timed out','TimeoutError');}return normalFetch(url,options)};")`);
 await evaluate('t.s3fTimelineApply()');
 assert.equal(state.revision,beforeReapply+1,'Reapply reaches the server even without new plan edits');
 await until(()=>evaluate('m.document.querySelectorAll("#sectionTrack option").length===2'),'applied split visible in Motion Studio');
 assert.deepEqual(await evaluate('[...m.document.querySelectorAll("#sectionTrack option")].map(o=>o.textContent.split(" · ")[0])'),['0:00.00–0:02.40','0:02.40–0:05.10']);
 assert.equal(await evaluate('t.document.querySelector("#error").textContent'),'','A lost save reply is reconciled with the committed split');
 // A timeout before the server receives the change must keep the draft and
 // report uncertainty, without claiming it was saved or sending it twice.
 await evaluate(`t.postMessage({type:'s3f-timeline-progress',request:window.lastProcess.request,state:'complete'},location.origin)`);
 await until(()=>evaluate('!t.document.querySelector("#regionName").disabled'),'fixture processing completed');
 const beforeFailure=state.revision;
 await evaluate(`t.document.querySelector('#regionName').value='Retained draft';t.document.querySelector('#regionName').dispatchEvent(new Event('change'));t.eval("const savedFetch=window.fetch;window.fetch=async(url,options={})=>{if(options.method==='POST'&&String(url).endsWith('/${timeline}')){window.fetch=savedFetch;throw new DOMException('signal timed out','TimeoutError');}return savedFetch(url,options)};")`);
 const failure=await evaluate('t.s3fTimelineApply().then(()=>null,e=>e.message)');
 assert.match(failure,/not been confirmed/);
 assert.equal(state.revision,beforeFailure);
 assert.equal(await evaluate('t.document.querySelector("#regionName").value'),'Retained draft');
 await evaluate('t.s3fTimelineApply()');
 assert.equal(state.revision,beforeFailure+1,'Retry saves the retained draft once');
 // The same Apply clears only Main and broadcasts an Audio sync marker to
 // the already-open Motion Studio, with no processing or manual reload.
 const sourceCurves=structuredClone(saved.project.timeline.sources);
 await evaluate('t.document.querySelector("#regionAudioSync").click();t.s3fTimelineApply()');
 await until(()=>evaluate('m.document.querySelector("#mainAudioSync")?.hidden===false'),'Audio sync visible in Motion Studio');
 const reserved=state.plan.tracking.find(r=>r.audio_sync);
 assert.ok(reserved);
 assert.deepEqual(saved.project.timeline.sources,sourceCurves,'Audio sync does not erase source results');
 for(const script of Object.values(saved.project.scripts)){
  const positions=script.actions.filter(p=>p.at>=Math.round(reserved.start_ms)&&p.at<Math.round(reserved.end_ms)).map(p=>p.pos);
  assert.equal(new Set(positions).size,1,'Main holds still in the reserved interval');
 }
 await evaluate(`s3fSelectWorkspacePage('motion:${editor}')`);
 await until(()=>evaluate('m.document.querySelectorAll("#sectionLabels .audio-sync-zone").length===1'),'Audio sync interval shown above the source timeline');
 assert.match(await evaluate('m.document.querySelector("#curve").getAttribute("aria-label")'),/Audio sync/);
 await evaluate('t.document.querySelector("#regionAudioSync").click();t.s3fTimelineApply()');
 await until(()=>evaluate('m.document.querySelector("#mainAudioSync")?.hidden===true'),'Audio sync cleared in both timelines');
 assert.deepEqual(errors,[]);
 console.log('Playhead browser: curve → delayed Timeline → exact-frame split/process, reverse sync, offset clocks, paused playback, clip isolation and saved split refresh passed');
}finally{releaseTimeline?.();ws?.close();chrome.kill('SIGTERM');server.close();server.closeAllConnections?.();}
