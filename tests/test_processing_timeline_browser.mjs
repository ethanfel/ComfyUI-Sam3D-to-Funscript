// UI contract/gesture test: neutral video, isolated HTTP server and disposable browser.
// The GPU/backend integration is tested separately against ComfyUI.
import assert from 'node:assert/strict';
import {isDeepStrictEqual} from 'node:util';
import {maskContains} from '../assets/reference-mask.mjs';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import http from 'node:http';
import {spawn,spawnSync} from 'node:child_process';
const root=path.resolve('.'),temporary=fs.mkdtempSync(path.join(os.tmpdir(),'s3f-timeline-browser-'));
const clip=path.join(temporary,'neutral.mp4');
const ffmpeg=spawnSync('ffmpeg',['-v','error','-f','lavfi','-i','testsrc2=size=160x120:rate=2','-t','60','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p','-movflags','+faststart',clip]);
assert.equal(ffmpeg.status,0,ffmpeg.stderr.toString());
const portraitClip=path.join(temporary,'portrait.mp4'),portraitThumb=path.join(temporary,'portrait.jpg');
for(const args of [
 ['-v','error','-f','lavfi','-i','testsrc2=size=180x320:rate=2','-t','10','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p','-movflags','+faststart',portraitClip],
 ['-v','error','-i',portraitClip,'-frames:v','1',portraitThumb]
]){const result=spawnSync('ffmpeg',args);assert.equal(result.status,0,result.stderr.toString());}

const stabilizedClip=path.join(temporary,'stabilized.mp4');
const stableEncode=spawnSync('ffmpeg',['-v','error','-i',portraitClip,'-t','2.5','-vf','pad=220:360:20:20:color=black','-an','-c:v','libx264','-preset','ultrafast','-movflags','+faststart',stabilizedClip]);assert.equal(stableEncode.status,0,stableEncode.stderr.toString());
const session='1234567890abcdef1234567890abcdef';
let orientationCapabilities=true;
let state={session,revision:1,info:{source_id:'neutral',source:{path:'neutral-test.mp4'},start:'0',duration:'3600',source_origin:'0',rate:'30',width:160,height:120,end_ms:3600000},plan:{version:1,source_id:'neutral',tracking:[{id:'t0',name:'Full video',start_ms:0,end_ms:3600000,enabled:true,locked:false,anchor:'pelvis',person:0,rois:[[0,0,1,1]],smoothing_ms:80,settings:{}}],stabilization:[],selection:[0,0],selected_ids:[],join_ms:200,gap_policy:'hold',chunk_seconds:30},report:null,project:null,editor_session:'shared-motion-session'};
let seenProcess=null,apiRequests=0,renderedState=null,referenceSaved=null,referenceCapabilities=true,trackCapabilities=true,maskCapabilities=true,meshCapabilities=true,automaticCapabilities=true;
let importRequest=null,seedCapabilities=true,retainSplitFixture=false,splitCapabilities=true;
let cutEditRequests=[],planPosts=0,capabilityReads=0;
let imageTargetMode='valid',imageTargetCapabilities=true;
let seedModels=[{value:'checkpoints:sam3.pt',label:'SAM3 · sam3.pt (checkpoints)'},{value:'sam3:sam3.1_multiplex.pt',label:'SAM3.1 · sam3.1_multiplex.pt (sam3)'}];
const referenceState={id:'neutral-reference',info:{source_id:'neutral-reference-source',width:160,height:120,source_origin:'0',rate:'2'},config:{crop_xywh:[0,0,160,120],points:[],sections:[]},frame_index:{times_ms:Array.from({length:120},(_,i)=>i*500)}};
const parentHtml=`<!doctype html><button id="open" onclick="window.editor=window.open('/sam3d_funscript/assets/processing-timeline.html?session=${session}&node=1')">Open editor</button><script>
window.events=[];window.addEventListener('message',async e=>{const d=e.data;window.events.push(d);if(d.type==='s3f-reference-apply'){await fetch('/test/reference-save',{method:'POST',body:JSON.stringify(d.config)});e.source.postMessage({type:'s3f-reference-applied',request:d.request},location.origin);return;}if(d.type==='s3f-timeline-apply'){setTimeout(()=>e.source.postMessage({type:'s3f-timeline-applied',request:d.request},location.origin),150)}if(d.type==='s3f-timeline-process'){if(window.rejectCuts&&d.operation==='detect_cuts'){e.source.postMessage({type:'s3f-timeline-progress',request:d.request,state:'error',error:'Unknown timeline operation'},location.origin);return;}window.lastProcess=d;const result=await(await fetch('/test/process',{method:'POST',body:JSON.stringify(d)})).json();e.source.postMessage({type:'s3f-timeline-progress',request:d.request,state:'queued',text:'Queued neutral test'},location.origin);setTimeout(()=>e.source.postMessage({type:'s3f-timeline-progress',request:d.request,state:'complete',text:'Complete',...result},location.origin),500)}if(d.type==='s3f-timeline-cancel')e.source.postMessage({type:'s3f-timeline-progress',request:d.request,state:'error',error:'Cancelled'},location.origin)});
</script>`;
const mime={'.html':'text/html','.js':'text/javascript','.mjs':'text/javascript','.css':'text/css','.mp4':'video/mp4'};
const server=http.createServer(async(req,res)=>{
 const url=new URL(req.url,'http://localhost');
 if(url.pathname==='/sam3d_funscript/reference-capabilities')capabilityReads++;
 if(url.pathname===`/sam3d_funscript/timelines/${session}`&&req.method==='POST')planPosts++;
 if(url.pathname==='/'){res.setHeader('Content-Type','text/html');res.end(parentHtml);return;}
 if(url.pathname==='/sam3d_funscript/reference-capabilities'){res.setHeader('Content-Type','application/json');res.end(JSON.stringify({sam3_mask_seed:seedCapabilities?1:0,automatic_scenes:automaticCapabilities?1:0,automatic_point_tracking:1,automatic_stabilization:1,similarity_stabilization:1,orientation_stabilization:orientationCapabilities?1:0,timeline_scope:1,tracking_splits:splitCapabilities?1:0,keyframes:referenceCapabilities?1:0,timeline_stabilize:trackCapabilities?1:0,reference_masks:maskCapabilities?1:0,mask_anchors:meshCapabilities?1:0,image_motion:1,image_target:imageTargetCapabilities?1:0,image_target_processing:1}));return;}
 if(url.pathname==='/sam3d_funscript/mask-seed-models'){res.setHeader('Content-Type','application/json');res.end(JSON.stringify(seedModels));return;}
 if(url.pathname==='/test/reference-save'){let body='';for await(const part of req)body+=part;referenceSaved=JSON.parse(body);res.end('{}');return;}
 if(url.pathname==='/sam3d_funscript/reference/neutral-reference'){res.setHeader('Content-Type','application/json');res.end(JSON.stringify(referenceState));return;}
 if(url.pathname==='/test/process'){let body='';for await(const part of req)body+=part;seenProcess=JSON.parse(body);if(seenProcess.operation==='auto_target'){
  const r=seenProcess.image_target;
  res.end(JSON.stringify({image_target:{source_id:state.info.source_id,region_id:r.region_id,requested_target:r.target,at_ms:r.at_ms,width:state.info.width,height:state.info.height,
    target:imageTargetMode==='missing'?null:{kind:'hand',point:imageTargetMode==='invalid'?[99999,10]:[50,60],confidence:.8},reference:null,reason:'Fixture hand',cached:false}}));return;
 }if(seenProcess.operation==='seed_mask'){res.end(JSON.stringify({mask_seed:{...seenProcess.mask_seed,source_id:state.info.source_id,score:.37,strokes:[{shape:'polygon',erase:false,radius:1,points:[[40,100],[120,100],[120,220],[40,220]],holes:[[[70,140],[90,140],[90,160],[70,160]]]}]}}));return;}if(seenProcess.operation==='propagate_mask'){const region=state.plan.stabilization.find(r=>r.id===seenProcess.stabilization_id),mask=region.reference.point_mask;renderedState={...renderedState,source_id:state.info.source_id,masks:{[region.id]:{id:'b'.repeat(24),region:structuredClone(region),mask:{frame:mask.frame,strokes:mask.strokes,model:mask.model},frames:5}}};res.end('{}');return;}if(seenProcess.operation==='stabilize'){const region=state.plan.stabilization.find(r=>r.id===seenProcess.stabilization_id);renderedState={...renderedState,source_id:state.info.source_id,stabilization:{[region.id]:{region:structuredClone(region),video_path:`/output/sam3d_funscript/processing/${session}/reference/${'a'.repeat(24)}/stabilized.mp4`}}};res.end('{}');return;}if(seenProcess.operation==='detect_cuts'){state.scene_cuts={source_id:state.info.source_id,times_ms:[5000.125,17000,40000],settings:{sensitivity:seenProcess.cut_sensitivity}};res.end('{}');return;}state.report={regions:state.plan.tracking.map(r=>({...r,state:'complete'})),warnings:[],completed_jobs:1,total_jobs:1};state.project='neutral_test';res.end('{}');return;}
 if(url.pathname===`/sam3d_funscript/timelines/${session}/cuts/edit`){
  let body='';for await(const part of req)body+=part;const edit=JSON.parse(body);cutEditRequests.push(edit);
  if(edit.source_id!==state.info.source_id||JSON.stringify(edit.expected_cuts)!==JSON.stringify(state.scene_cuts??null)){res.statusCode=409;res.end('Cut markers changed. Try again.');return;}
  const at=edit.frame*500,cuts=structuredClone(state.scene_cuts||{source_id:state.info.source_id,times_ms:[]});
  cuts.times_ms=cuts.times_ms.filter(t=>t!==at);cuts.manual_times_ms=(cuts.manual_times_ms||[]).filter(t=>t!==at);
  if(edit.action==='add'){cuts.times_ms.push(at);cuts.manual_times_ms.push(at);}
  cuts.times_ms.sort((a,b)=>a-b);state.scene_cuts=cuts;
  res.setHeader('Content-Type','application/json');res.end(JSON.stringify(state));return;
 }
 if(url.pathname===`/sam3d_funscript/timelines/${session}/cuts/import`){
  let body='';for await(const part of req)body+=part;importRequest=JSON.parse(body);
  const token=JSON.stringify(state.scene_cuts||null);
  if(!importRequest.preview&&importRequest.expected_cuts!==token){res.statusCode=409;res.end('Cut markers changed. Preview the import again.');return;}
  const cuts={source_id:state.info.source_id,format:'edl',times_ms:[1000,2000],settings:{start_timecode:'01:00:00:00',drop_frame:false},warnings:[],segments:[{start_ms:0,end_ms:1000,name:'First clip'},{start_ms:1000,end_ms:2000,name:'<img src=x onerror=alert(1)>'},{start_ms:2000,end_ms:state.info.end_ms,name:'Final clip'}]};
  res.setHeader('Content-Type','application/json');
  if(importRequest.preview)res.end(JSON.stringify({cuts,expected_cuts:token}));
  else{state.scene_cuts=cuts;res.end(JSON.stringify(state));}return;
 }
 if(url.pathname===`/sam3d_funscript/timelines/${session}`){apiRequests++;res.setHeader('Content-Type','application/json');if(req.method==='POST'){let body='';for await(const part of req)body+=part;const sent=JSON.parse(body);if(sent.revision!==state.revision){res.statusCode=409;res.setHeader('Content-Type','text/plain');res.end('stale revision');return;}
  const same=isDeepStrictEqual(sent.plan,state.plan);state={...state,revision:state.revision+(same?0:1),plan:sent.plan};
  for(const region of state.plan.tracking)if(region.image_motion)region.image_motion=Object.fromEntries(Object.entries(region.image_motion).reverse());
  if(retainSplitFixture){
   state.report={regions:state.plan.tracking.map(region=>({id:region.id,region,stabilization_regions:[],state:'complete',coverage:[[region.start_ms,region.end_ms]]}))};
   state.retained_splits={revision:state.revision,regions:state.plan.tracking.map(r=>r.id)};
   renderedState={source_id:state.info.source_id,regions:Object.fromEntries(state.report.regions.map(r=>[r.id,r]))};
  }
 }res.end(JSON.stringify(state));return;}
 if(url.pathname==='/view'&&url.searchParams.get('filename')==='state.json'){res.setHeader('Content-Type','application/json');if(!renderedState){res.statusCode=404;res.end('{}');}else res.end(JSON.stringify(renderedState));return;}
 if(url.pathname==='/view'&&url.searchParams.get('filename')==='reference.json'){
  res.setHeader('Content-Type','application/json');res.end(JSON.stringify({id:'a'.repeat(24),state:'ready',info:{source:state.info.source},video:{padding_xy:[20,20]},data:{source_times_ms:[2000,2500,3000,3500,4000],quality:['tracked','tracked','held','held','tracked'],shift_xy:[[0,0],[10,0],[10,0],[10,0],[40,0]],points:Array.from({length:5},(_,i)=>[[40+i*10,60],[70+i*10,70],[100+i*10,60]]),visible:[[true,true,true],[true,true,true],[true,true,false],[true,true,false],[true,true,true]],reasons:['consensus','consensus','insufficient_visible_points','insufficient_visible_points','consensus']}}));return;
 }
 if(url.pathname.endsWith('/frames')){const rate=state.info.source_id==='fractional'?24:state.info.source_id==='portrait'?2:30,first=Math.ceil(Number(state.info.start)*rate),end=Math.ceil(state.info.end_ms/1000*rate);res.setHeader('Content-Type','application/json');res.end(JSON.stringify({source_id:state.info.source_id,first_frame:first,end_frame:end,times_ms:Array.from({length:end-first},(_,i)=>state.info.source_id==='fractional'?Math.round((i+first)*1000000000/rate)/1000000:(i+first)*1000/rate),end_ms:state.info.end_ms}));return;}
 if(url.pathname.includes('/masks/')){res.setHeader('Content-Type','image/jpeg');res.end(fs.readFileSync(portraitThumb));return;}
 if(url.pathname.endsWith('/thumbnail')){if(state.info.source_id==='portrait'){res.setHeader('Content-Type','image/jpeg');res.end(fs.readFileSync(portraitThumb));}else{res.statusCode=404;res.end();}return;}
 let file;if(url.pathname.endsWith('/video/source'))file=clip;else if(url.pathname==='/view'&&url.searchParams.get('filename')==='stabilized.mp4')file=stabilizedClip;else if(url.pathname.endsWith('/video'))file=state.info.source_id==='portrait'?portraitClip:clip;else if(url.pathname.startsWith('/sam3d_funscript/assets/'))file=path.join(root,'assets',path.basename(url.pathname));
 if(!file||!fs.existsSync(file)){res.statusCode=404;res.end();return;}
 const buffer=fs.readFileSync(file);res.setHeader('Content-Type',mime[path.extname(file)]||'application/octet-stream');
 const range=req.headers.range?.match(/bytes=(\d+)-(\d*)/);if(range){const start=Number(range[1]),end=range[2]?Math.min(Number(range[2]),buffer.length-1):buffer.length-1;res.writeHead(206,{'Content-Range':`bytes ${start}-${end}/${buffer.length}`,'Accept-Ranges':'bytes','Content-Length':end-start+1});res.end(buffer.subarray(start,end+1));}else res.end(buffer);
});
await new Promise(r=>server.listen(0,'127.0.0.1',r));const base=`http://127.0.0.1:${server.address().port}`;
const profile=path.join(temporary,'chrome'),chrome=spawn('/opt/google/chrome/chrome',['--headless','--no-sandbox','--disable-dev-shm-usage','--disable-gpu','--disable-popup-blocking','--no-first-run','--no-default-browser-check','--remote-debugging-port=0',`--user-data-dir=${profile}`,'about:blank'],{stdio:'ignore'});
const wait=ms=>new Promise(r=>setTimeout(r,ms));async function until(fn,label){for(let i=0;i<200;i++){try{if(await fn())return;}catch(error){if(!/Inspected target navigated|Execution context was destroyed|Cannot find context/.test(error.message||''))throw error;}await wait(50);}throw new Error('Timed out: '+label);}
const sockets=[],errors=[];let browserPort;
async function connect(target){const ws=new WebSocket(target.webSocketDebuggerUrl);await new Promise(r=>ws.addEventListener('open',r,{once:true}));sockets.push(ws);let id=0;const pending=new Map();ws.addEventListener('message',event=>{const m=JSON.parse(event.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);if(p)m.error?p.reject(m.error):p.resolve(m.result);}else if(m.method==='Runtime.exceptionThrown')errors.push(m.params.exceptionDetails);else if(m.method==='Page.javascriptDialogOpening')call('Page.handleJavaScriptDialog',{accept:true});});const call=(method,params={})=>new Promise((resolve,reject)=>{const key=++id;const timer=setTimeout(()=>{pending.delete(key);reject(new Error('Browser command timed out: '+method+' '+JSON.stringify(params).slice(0,250)))},15000);pending.set(key,{resolve:value=>{clearTimeout(timer);resolve(value)},reject:error=>{clearTimeout(timer);reject(error)}});ws.send(JSON.stringify({id:key,method,params}));});const evaluate=async expression=>{const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true,userGesture:true});if(r.exceptionDetails)throw new Error(JSON.stringify(r.exceptionDetails));return r.result.value;};await call('Runtime.enable');await call('Page.enable');return{call,evaluate};}
try{
 await until(()=>{try{browserPort=fs.readFileSync(path.join(profile,'DevToolsActivePort'),'utf8').split('\n')[0];return browserPort;}catch(_){return false;}},'Chrome start');
 const targets=()=>fetch(`http://127.0.0.1:${browserPort}/json/list`).then(r=>r.json());
 const parent=await connect((await targets()).find(t=>t.type==='page'));await parent.call('Page.navigate',{url:base});await until(()=>parent.evaluate('!!document.querySelector("#open")'),'parent ready').catch(async error=>{console.error(await parent.evaluate('({href:location.href,html:document.documentElement.outerHTML.slice(0,1800)})'));throw error;});await parent.evaluate('document.querySelector("#open").click()');
 let target;await until(async()=>{target=(await targets()).find(t=>t.url.includes('processing-timeline.html'));return target;},'editor popup');
 const page=await connect(target);await page.call('Emulation.setDeviceMetricsOverride',{width:1450,height:1180,deviceScaleFactor:1,mobile:false});
 await until(()=>page.evaluate('document.querySelector("#source")?.readyState>=2&&!document.querySelector("#apply").disabled'),'editor loaded');
 await page.evaluate('Object.defineProperty(crypto,"randomUUID",{value:undefined,configurable:true})');
 assert.equal(await page.evaluate('document.querySelectorAll("#trackingLane .region-bar").length'),1);
 // Segment review flags are visible, undoable and saved with the plan.
 await page.evaluate('document.querySelector("#trackingLane .region-bar").dispatchEvent(new KeyboardEvent("keydown",{key:"Enter",bubbles:true}));document.querySelector("#regionAudioSync").click()');
 assert.equal(await page.evaluate('document.querySelector("#trackingLane .region-audio-sync").hidden'),false);
 assert.match(await page.evaluate('document.querySelector("#trackingLane .region-bar").getAttribute("aria-label")'),/Audio sync/);
 await page.evaluate('document.querySelector("#undo").click()');
 assert.equal(await page.evaluate('document.querySelector("#regionAudioSync").checked'),false);
 assert.equal(await page.evaluate('document.querySelector("#trackingLane .region-audio-sync").hidden'),true);
 await page.evaluate('document.querySelector("#regionAudioSync").click();document.querySelector("#apply").click()');
 await until(()=>state.plan.tracking[0].audio_sync===true&&page.evaluate('!document.querySelector("#apply").disabled'),'audio sync saved');
 await page.call('Page.reload');
 await until(()=>page.evaluate('document.querySelector("#source")?.readyState>=2&&!document.querySelector("#apply").disabled'),'audio sync reopened');
 assert.equal(await page.evaluate('document.querySelector("#regionAudioSync").checked'),true);
 const unchangedPosts=planPosts,unchangedChecks=capabilityReads;
 await page.evaluate('window.s3fTimelineApply()');
 await page.evaluate('window.s3fTimelineApply()');
 assert.equal(planPosts,unchangedPosts,'Navigation must not resave an unchanged Audio sync plan');
 assert.equal(capabilityReads,unchangedChecks,'An unchanged plan needs no backend feature checks');
 await page.evaluate('window.s3fTimelineApply({retryRepairs:true})');
 assert.equal(planPosts,unchangedPosts+1,'Explicit Apply can still retry legacy Audio sync repair');
 await page.evaluate('document.querySelector("#regionLock").click()');
 assert.equal(await page.evaluate('document.querySelector("#regionAudioSync").disabled'),true);
 await page.evaluate('document.querySelector("#undo").click();document.querySelector("#regionAudioSync").click();document.querySelector("#apply").click()');
 await until(()=>state.plan.tracking[0].audio_sync===false&&page.evaluate('!document.querySelector("#apply").disabled'),'audio sync cleared');
 assert.equal(await page.evaluate('document.querySelector("#timelineUnit").value'),'frames');
 assert.match(await page.evaluate('document.querySelector("#viewLabel").textContent'),/108000 frames/);
 await page.evaluate('document.querySelector("#timelineUnit").value="time";document.querySelector("#timelineUnit").dispatchEvent(new Event("change"))');
 assert.match(await page.evaluate('document.querySelector("#viewLabel").textContent'),/1:00:00/);
 // Replacing the only region covers the whole clip, regardless of a stale
 // marked range, zoom or playhead. Explicit new marks still take precedence.
 const regionBounds=()=>page.evaluate('[Number(document.querySelector("#regionIn").value),Number(document.querySelector("#regionOut").value)]');
 await page.evaluate('document.querySelector("#goTime").value=5;document.querySelector("#seekTime").click();document.querySelector("#zoomIn").click();document.querySelector("#selectionIn").value=2;document.querySelector("#selectionOut").value=4;document.querySelector("#selectionOut").dispatchEvent(new Event("change"));document.querySelector("#remove").click();document.querySelector("#addTracking").click()');
 assert.deepEqual(await regionBounds(),[0,3600],'Replacing the last region discards the old marked range');
 await page.evaluate('document.querySelector("#undo").click();document.querySelector("#undo").click();document.querySelector("#clearSelection").click();document.querySelector("#remove").click();document.querySelector("#clearSelection").click();document.querySelector("#addTracking").click()');
 assert.deepEqual(await regionBounds(),[0,3600],'An empty lane defaults to the full clip, not ten seconds at the playhead');
 await page.evaluate('document.querySelector("#undo").click();document.querySelector("#undo").click();document.querySelector("#remove").click();document.querySelector("#selectionIn").value=10;document.querySelector("#selectionOut").value=12;document.querySelector("#selectionOut").dispatchEvent(new Event("change"));document.querySelector("#addTracking").click()');
 assert.deepEqual(await regionBounds(),[10,12],'A range explicitly marked after deletion is honored');
 await page.evaluate('document.querySelector("#undo").click();document.querySelector("#undo").click();document.querySelector("#clearSelection").click();document.querySelector("#addStabilization").click()');
 assert.deepEqual(await regionBounds(),[0,3600],'Empty stabilization also defaults to the full clip');
 assert.equal(await page.evaluate('document.querySelectorAll("#trackingLane .region-bar").length'),1,'Stabilization does not alter tracking coverage');
 assert.equal(await page.evaluate('document.querySelector("#regionAudioSyncLabel").hidden'),true,'The review flag belongs to tracking segments');
 await page.evaluate('document.querySelector("#undo").click();document.querySelector("#clearSelection").click();document.querySelector("#fitAll").click()');

 await page.evaluate('document.querySelector("#regionOut").value=30;document.querySelector("#regionOut").dispatchEvent(new Event("change"));document.querySelector("#anchor").value="mouth";document.querySelector("#anchor").dispatchEvent(new Event("change"))');
 await page.evaluate('document.querySelector("#apply").click()');
 assert.match(await page.evaluate('document.querySelector("#apply").textContent'),/Applying/);
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'apply ack');
 assert.equal(state.plan.tracking[0].end_ms,30000);assert.equal(state.plan.tracking[0].anchor,'mouth');
 await page.evaluate('document.querySelector("#regionLock").click()');assert.equal(await page.evaluate('document.querySelector("#regionOut").disabled'),true);
 await page.evaluate('document.querySelector("#regionLock").click();document.querySelector("#selectionIn").value=30;document.querySelector("#selectionOut").value=60;document.querySelector("#selectionOut").dispatchEvent(new Event("change"));document.querySelector("#addTracking").click()');
 assert.equal(await page.evaluate('document.querySelectorAll("#trackingLane .region-bar").length'),2);
 await page.evaluate('document.querySelector("#selectionIn").value=10;document.querySelector("#selectionOut").value=12;document.querySelector("#selectionOut").dispatchEvent(new Event("change"));document.querySelector("#remove").click();document.querySelector("#addTracking").click()');
 assert.deepEqual(await regionBounds(),[30,60],'Replacing one of several regions fills its former interval');
 assert.equal(await page.evaluate('document.querySelectorAll("#trackingLane .region-bar").length'),2,'Neighboring regions are kept');
 await page.evaluate('document.querySelector("#undo").click();document.querySelector("#undo").click()');

 // Switching blocks after editing an anchor must refresh the inspector even
 // though the lane prevents pointerdown's normal focus change.
 await page.evaluate('document.querySelector("#selectionIn").value=0;document.querySelector("#selectionOut").value=60;document.querySelector("#selectionOut").dispatchEvent(new Event("change"));document.querySelector("#fitSelection").click()');
 const secondTrackingId=await page.evaluate('document.querySelectorAll("#trackingLane .region-bar")[1].dataset.id');
 async function clickRegion(id){
  const point=await page.evaluate(`(()=>{const b=document.querySelector('#trackingLane [data-id="${id}"]');b.scrollIntoView({block:'center'});const r=b.getBoundingClientRect();return{x:r.x+r.width/2,y:r.y+20}})()`);
  await click(point.x,point.y);
 }
 await clickRegion('t0');
 await page.evaluate('document.querySelector("#anchor").focus({preventScroll:true})');
 assert.equal(await page.evaluate('document.querySelector("#anchor").value'),'mouth');
 await clickRegion(secondTrackingId);
 assert.equal(await page.evaluate('document.querySelector("#anchor").value'),'pelvis','new block must show its own anchor, not the previously focused value');
 await page.evaluate('document.querySelector("#anchor").focus({preventScroll:true})');
 await page.call('Input.dispatchKeyEvent',{type:'keyDown',key:'End',code:'End'});
 await page.call('Input.dispatchKeyEvent',{type:'keyUp',key:'End',code:'End'});
 assert.equal(await page.evaluate('document.querySelector("#anchor").value'),'mouth');
 assert.match(await page.evaluate(`document.querySelector('#trackingLane [data-id="${secondTrackingId}"]').textContent`),/mouth/,'the new block accepts the same anchor as its neighbor');
 // A pending text change belongs to the old block and must commit before the
 // active region changes. Ordinary redraws must still preserve text in progress.
 await clickRegion('t0');
 await page.evaluate('const input=document.querySelector("#regionName");input.focus({preventScroll:true});input.select()');
 await page.call('Input.insertText',{text:'Rename original only'});
 await page.evaluate('document.querySelector("#goTime").value=5;document.querySelector("#seekTime").click()');
 assert.equal(await page.evaluate('document.querySelector("#regionName").value'),'Rename original only');
 await clickRegion(secondTrackingId);
 assert.equal(await page.evaluate('document.querySelector("#regionName").value'),'Tracking 2');
 await page.evaluate('document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'switched anchors saved');
 assert.deepEqual(state.plan.tracking.map(r=>[r.name,r.anchor]),[['Rename original only','mouth'],['Tracking 2','mouth']]);
 await clickRegion('t0');
 await page.evaluate('document.querySelector("#regionName").value="Full video";document.querySelector("#regionName").dispatchEvent(new Event("change"))');
 await clickRegion(secondTrackingId);
 await page.evaluate('document.querySelector("#anchor").value="pelvis";document.querySelector("#anchor").dispatchEvent(new Event("change"))');
 await page.evaluate('document.querySelector("#regionIn").value=20;document.querySelector("#regionIn").dispatchEvent(new Event("change"))');assert.match(await page.evaluate('document.querySelector("#error").textContent'),/overlap/);
 await page.evaluate('document.querySelector("#selectionIn").value=0;document.querySelector("#selectionOut").value=15;document.querySelector("#selectionOut").dispatchEvent(new Event("change"));document.querySelector("#addStabilization").click();document.querySelector("#fitSelection").click();document.querySelector("#referenceMode").value="points";document.querySelector("#referenceMode").dispatchEvent(new Event("change"))');
 await until(()=>page.evaluate('document.querySelector("#source").readyState>=2&&!document.querySelector("#source").seeking&&document.querySelector("#source").currentTime<.05'),'point frame');
 await page.evaluate('document.querySelector("#sourceCanvas").scrollIntoView({block:"center"})');await wait(150);
 const map=await page.evaluate('(()=>{const r=document.querySelector("#sourceCanvas").getBoundingClientRect(),s=Math.min(r.width/160,r.height/120);return{x:r.x+(r.width-160*s)/2,y:r.y+(r.height-120*s)/2,s}})()');
 async function click(x,y){for(const type of ['mousePressed','mouseReleased'])await page.call('Input.dispatchMouseEvent',{type,x,y,button:'left',clickCount:1});}
 for(const[x,y]of[[40,40],[60,40],[80,40]])await click(map.x+x*map.s,map.y+y*map.s);
 assert.match(await page.evaluate('document.querySelector("#pointCount").textContent'),/3 points/);
 referenceCapabilities=false;
 await page.evaluate('document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#error").textContent.includes("Restart ComfyUI")'),'older backend rejects keyframe save');
 assert.equal(await page.evaluate(`localStorage.getItem('s3f-processing-timeline:${session}').includes('keyframes')`),true,'draft survives unsupported backend');
 referenceCapabilities=true;
 await page.evaluate('document.querySelector("#apply").click()');await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'point apply');assert.equal(state.plan.stabilization[0].reference.points.length,3);
 // Multiple reference frames preserve point identities and a per-region mode.
 await page.evaluate('document.querySelector("#goTime").value=10;document.querySelector("#seekTime").click()');
 await until(()=>page.evaluate('!document.querySelector("#source").seeking'),'later reference frame');
 await page.evaluate('document.querySelector("#markReference").click()');
 await until(()=>page.evaluate('!document.querySelector("#source").seeking'),'marked reference frame');
 for(const[x,y]of[[44,40],[64,40],[84,40]])await click(map.x+x*map.s,map.y+y*map.s);
 assert.match(await page.evaluate('document.querySelector("#pointCount").textContent'),/3 points.*2 marked frames/);
 await page.evaluate('document.querySelector("#trackingMode").value="offline";document.querySelector("#trackingMode").dispatchEvent(new Event("change"));document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'reference keyframes saved');
 assert.deepEqual(state.plan.stabilization[0].reference.keyframes.map(k=>k.frame),[0,300]);
 assert.equal(state.plan.stabilization[0].reference.tracking_mode,'offline');
 assert.equal(state.plan.stabilization[0].reference.keyframes[0].points.length,3);
 await page.evaluate('document.querySelector("#referenceKeyframes").value="0";document.querySelector("#referenceKeyframes").dispatchEvent(new Event("change"))');
 await until(()=>page.evaluate('!document.querySelector("#source").seeking'),'first marked frame');
 await page.evaluate('document.querySelector("#regionIn").value=1;document.querySelector("#regionIn").dispatchEvent(new Event("change"))');assert.match(await page.evaluate('document.querySelector("#pointCount").textContent'),/0 points/);
 await page.evaluate('document.querySelector("#undo").click()');assert.match(await page.evaluate('document.querySelector("#pointCount").textContent'),/3 points/);
 // Seek mode never moves a region; editable resize requires the explicit toggle.
 const lane=await page.evaluate('(()=>{document.querySelector("#trackingLane").scrollIntoView({block:"center"});const r=document.querySelector("#trackingLane").getBoundingClientRect();return{x:r.x,y:r.y,w:r.width,h:r.height}})()');
 await page.call('Input.dispatchMouseEvent',{type:'mousePressed',x:lane.x+lane.w*.3,y:lane.y+40,button:'left',clickCount:1});await page.call('Input.dispatchMouseEvent',{type:'mouseMoved',x:lane.x+lane.w*.5,y:lane.y+40,buttons:1});await page.call('Input.dispatchMouseEvent',{type:'mouseReleased',x:lane.x+lane.w*.5,y:lane.y+40,button:'left',clickCount:1});
 assert.equal(Number(await page.evaluate('document.querySelector("#regionIn").value')),0,'seek must not move tracking region');
 // Explicit edit mode permits resize; splitting retains neighboring coverage.
 await page.evaluate('document.querySelector("#selectionIn").value=0;document.querySelector("#selectionOut").value=60;document.querySelector("#selectionOut").dispatchEvent(new Event("change"));document.querySelector("#fitSelection").click();document.querySelector("#editRegions").click()');
 const resize=await page.evaluate('(()=>{const bar=document.querySelector("#trackingLane [data-id=t0]"),r=bar.getBoundingClientRect(),lane=document.querySelector("#trackingLane").getBoundingClientRect();return{x:r.right-2,y:r.top+25,target:r.left+r.width*2/3,lane:{x:lane.x,y:lane.y,w:lane.width,h:lane.height}}})()');
 await page.call('Input.dispatchMouseEvent',{type:'mousePressed',x:resize.x,y:resize.y,button:'left',clickCount:1});await page.call('Input.dispatchMouseEvent',{type:'mouseMoved',x:resize.target,y:resize.y,buttons:1});await page.call('Input.dispatchMouseEvent',{type:'mouseReleased',x:resize.target,y:resize.y,button:'left',clickCount:1});
 assert.ok(Number(await page.evaluate('document.querySelector("#regionOut").value'))<21,'edit mode resizes end');
 await page.evaluate('document.querySelector("#goTime").value=5;document.querySelector("#seekTime").click();document.querySelector("#split").click();document.querySelector("#editRegions").click()');
 assert.equal(await page.evaluate('document.querySelectorAll("#trackingLane .region-bar").length'),3);
 await page.evaluate('document.querySelector("#selectionIn").value=8;document.querySelector("#selectionOut").value=12;document.querySelector("#selectionOut").dispatchEvent(new Event("change"));document.querySelector("#isolateSelection").click()');
 assert.equal(await page.evaluate('document.querySelectorAll("#trackingLane .region-bar").length'),5);
 assert.equal(Number(await page.evaluate('document.querySelector("#regionIn").value')),8);assert.equal(Number(await page.evaluate('document.querySelector("#regionOut").value')),12);
 Object.assign(lane,resize.lane);
 // Real shift-drag establishes range with the same clock in both lanes.
 await page.call('Input.dispatchMouseEvent',{type:'mousePressed',x:lane.x+lane.w*.25,y:lane.y+70,button:'left',modifiers:8,clickCount:1});await page.call('Input.dispatchMouseEvent',{type:'mouseMoved',x:lane.x+lane.w*.6,y:lane.y+70,buttons:1,modifiers:8});await page.call('Input.dispatchMouseEvent',{type:'mouseReleased',x:lane.x+lane.w*.6,y:lane.y+70,button:'left',modifiers:8,clickCount:1});
 const range=await page.evaluate('[Number(document.querySelector("#selectionIn").value),Number(document.querySelector("#selectionOut").value)]');assert.ok(range[1]>range[0]);
 await page.evaluate('document.querySelector("#processSelected").click()');await until(()=>page.evaluate('document.querySelector("#progressText").textContent==="Processing complete"'),'process complete');assert.equal(seenProcess.operation,'scoped_selected');assert.ok(seenProcess.plan.selection[1]>seenProcess.plan.selection[0]);assert.match(await page.evaluate('document.querySelector("#openStudio").href'),/neutral_test/);assert.match(await page.evaluate('document.querySelector("#openStudio").href'),/session=shared-motion-session/);assert.equal(seenProcess.editor_session,'shared-motion-session');
 // Scene guides annotate the original clock without changing motion regions/results.
 // EDL import previews without saving, preserves unsaved plan edits, and never
 // queues inference. A competing cut update requires another preview.
 const beforeImport=JSON.stringify(state),beforeQueue=await parent.evaluate('window.events.filter(e=>e.type==="s3f-timeline-process").length');
 await page.evaluate('document.querySelector("#sceneTools").open=true;document.querySelector("#importCuts").click()');
 await until(()=>page.evaluate('document.querySelector("#cutImportDialog").open'),'EDL tools loaded');
 assert.equal(await page.evaluate('document.querySelector("#cutImportRate").value'),'30');
 await page.evaluate('(()=>{const f=document.querySelector("#cutImportFile"),d=new DataTransfer();d.items.add(new File(["TITLE: Montage\\n"],"montage.edl",{type:"text/plain"}));f.files=d.files;f.dispatchEvent(new Event("change"))})()');
 await until(()=>page.evaluate('!document.querySelector("#confirmCutImport").disabled'),'EDL preview');
 assert.equal(JSON.stringify(state),beforeImport,'preview is read only');
 assert.match(await page.evaluate('document.querySelector("#cutImportSummary").textContent'),/2 cut markers/);
 assert.equal(await page.evaluate('document.querySelectorAll("#cutImportEdits img").length'),0,'clip names are text');
 assert.equal(await page.evaluate('document.querySelector("#cutImportStart").value'),'01:00:00:00');
 await page.evaluate('document.querySelector("#cutImportRate").dispatchEvent(new Event("input"))');
 assert.equal(await page.evaluate('document.querySelector("#confirmCutImport").disabled'),true,'timing changes invalidate preview');
 await page.evaluate('document.querySelector("#previewCutImport").click()');
 await until(()=>page.evaluate('!document.querySelector("#confirmCutImport").disabled'),'revised EDL preview');
 state.scene_cuts={source_id:state.info.source_id,times_ms:[3000]};
 await page.evaluate('document.querySelector("#confirmCutImport").click()');
 await until(()=>page.evaluate('document.querySelector("#cutImportError").textContent.includes("changed")'),'EDL conflict');
 assert.deepEqual(state.scene_cuts.times_ms,[3000]);
 await page.evaluate('document.querySelector("#previewCutImport").click()');
 await until(()=>page.evaluate('!document.querySelector("#confirmCutImport").disabled'),'fresh EDL preview');
 await page.evaluate('document.querySelector("#confirmCutImport").click()');
 await until(()=>page.evaluate('!document.querySelector("#cutImportDialog").open'),'EDL imported');
 assert.match(await page.evaluate('document.querySelector("#cutStatus").textContent'),/2 cut markers · imported EDL/);
 assert.equal(state.revision,JSON.parse(beforeImport).revision);assert.deepEqual(state.plan,JSON.parse(beforeImport).plan);
 assert.equal(await parent.evaluate('window.events.filter(e=>e.type==="s3f-timeline-process").length'),beforeQueue);
 assert.equal(importRequest.fps,'30');assert.equal(importRequest.filename,'montage.edl');
 const beforeCuts=JSON.stringify({plan:state.plan,report:state.report,project:state.project,revision:state.revision});
 await parent.evaluate('window.rejectCuts=true');await page.evaluate('document.querySelector("#detectCuts").click()');
 await until(()=>page.evaluate('document.querySelector("#error").textContent.includes("main ComfyUI tab")'),'old bridge recovery message');
 await parent.evaluate('window.rejectCuts=false');

 await page.evaluate('document.querySelector("#detectCuts").click()');
 await until(()=>page.evaluate('document.querySelector("#progressText").textContent.includes("Cut scan complete")'),'hard-cut scan');
 assert.equal(seenProcess.operation,'detect_cuts');assert.equal(seenProcess.cut_sensitivity,'normal');
 assert.equal(JSON.stringify({plan:state.plan,report:state.report,project:state.project,revision:state.revision}),beforeCuts);
 assert.match(await page.evaluate('document.querySelector("#cutStatus").textContent'),/3 cut markers/);
 await page.evaluate('document.querySelector("#goTime").value=0;document.querySelector("#seekTime").click();document.querySelector("#nextCut").click()');
 assert.equal(await page.evaluate('document.querySelector("#goTime").value'),'5.000');
 await page.evaluate('document.querySelector("#selectShot").click()');
 assert.deepEqual(await page.evaluate('[document.querySelector("#selectionIn").value,document.querySelector("#selectionOut").value]'),['5.000','17.000']);
 await page.evaluate('document.querySelector("#nextCut").click();document.querySelector("#previousCut").click();document.querySelector("#fitSelection").click()');
 const mark=await page.evaluate('(()=>{document.querySelector("#ruler").scrollIntoView({block:"center"});const r=document.querySelector("#ruler").getBoundingClientRect();return{x:r.x+r.width*(840/(12000+1680)),y:r.y+r.height-7}})()');
 await click(mark.x+2,mark.y);
 assert.equal(await page.evaluate('document.querySelector("#goTime").value'),'5.000','click near a guide snaps to its cut');
 const guideInk=await page.evaluate('(()=>{const c=document.querySelector("#trackingLane .cut-guides"),p=c.getContext("2d").getImageData(0,0,c.width,c.height).data;return p.some((v,i)=>i%4===3&&v>0)})()');assert.ok(guideInk);
 await page.evaluate('document.querySelector("#showCuts").click()');
 assert.equal(await page.evaluate('(()=>{const c=document.querySelector("#trackingLane .cut-guides"),p=c.getContext("2d").getImageData(0,0,c.width,c.height).data;return p.some((v,i)=>i%4===3&&v>0)})()'),false);
 await page.evaluate('document.querySelector("#showCuts").click()');
 // A competing plan edit cannot be rebased like a harmless revision bump.
 state.plan.tracking[0].name="Other editor rename";state.revision++;
 await page.evaluate('document.querySelector("#regionName").value="Unsaved local edit";document.querySelector("#regionName").dispatchEvent(new Event("change"));document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#error").textContent.includes("another tab")'),'revision conflict');assert.equal(await page.evaluate('document.querySelector("#regionName").value'),'Unsaved local edit');
 // Reload recovers even an older draft without permitting a stale overwrite.
 await page.call('Page.reload',{ignoreCache:true});
 await until(()=>page.evaluate('document.querySelector("#error")?.textContent.includes("earlier revision")'),'conflicting draft recovery');
 assert.equal(await page.evaluate('document.querySelector("#regionName").value'),'Unsaved local edit');
 await page.evaluate('document.querySelector("#reload").click()');await until(()=>page.evaluate('document.querySelector("#reload").hidden'),'load saved revision');
 await page.evaluate('document.querySelector("#timelineUnit").value="time";document.querySelector("#timelineUnit").dispatchEvent(new Event("change"))');
 // Upstream trims display original timestamps without an unprocessable leading range.
 state={...state,revision:state.revision+1,info:{...state.info,source_id:'trimmed',start:'30',end_ms:3630000},plan:{...state.plan,source_id:'trimmed',tracking:[{...state.plan.tracking[0],id:'trimmed0',start_ms:30000,end_ms:3630000}],stabilization:[],selection:[30000,30000],selected_ids:[]}};
 await page.evaluate('window.s3fTimelineLoad()');
 assert.equal(await page.evaluate('document.querySelector("#nextCut").disabled'),true,'old source markers must not appear on a new source');assert.match(await page.evaluate('document.querySelector("#viewLabel").textContent'),/^0:30/);assert.equal(Number(await page.evaluate('document.querySelector("#pan").min')),30000);
 await page.evaluate('document.querySelector("#zoomIn").click();document.querySelector("#pan").value=0;document.querySelector("#pan").dispatchEvent(new Event("input"));document.querySelector("#fitAll").click()');
 assert.match(await page.evaluate('document.querySelector("#viewLabel").textContent'),/^0:30/);

 await page.evaluate('document.querySelector("#remove").click();document.querySelector("#addTracking").click()');
 assert.deepEqual(await regionBounds(),[30,3630],'Whole-clip replacement respects source trims');
 await page.evaluate('document.querySelector("#undo").click();document.querySelector("#undo").click()');

 // Layout edits never alter analysis regions; portrait media and full frames fit.
 state={...state,revision:state.revision+1,info:{...state.info,source_id:'portrait',start:'0',end_ms:10000,width:180,height:320},plan:{...state.plan,source_id:'portrait',tracking:[{...state.plan.tracking[0],id:'portrait0',start_ms:0,end_ms:10000}],stabilization:[],selection:[0,0],selected_ids:[]}};
 await page.evaluate('window.s3fTimelineLoad()');
 await page.call('Emulation.setDeviceMetricsOverride',{width:2300,height:1300,deviceScaleFactor:1,mobile:false});
 await until(()=>page.evaluate('document.querySelector("#source").videoHeight===320'),'portrait video');
 const originalPlan=JSON.stringify(state.plan),originalRevision=state.revision;
 assert.ok(await page.evaluate('document.querySelector("main").getBoundingClientRect().width>2200'),'wide mode uses the available window');
 await page.evaluate('document.querySelector("#wideLayout").click()');await wait(80);
 assert.ok(await page.evaluate('document.querySelector("main").getBoundingClientRect().width<=1900'),'centered mode remains available');
 await page.evaluate('document.querySelector("#wideLayout").click()');await wait(80);
 assert.ok(await page.evaluate('document.querySelector(".inspector").getBoundingClientRect().width<=480'),'default inspector stays bounded on a wide screen');
 await until(()=>page.evaluate('document.querySelector("#thumbnails img")?.naturalHeight===320'),'uncropped portrait thumbnails');
 assert.equal(await page.evaluate('getComputedStyle(document.querySelector("#thumbnails img")).objectFit'),'contain');
 const rect=selector=>page.evaluate(`(()=>{document.querySelector(${JSON.stringify(selector)}).scrollIntoView({block:'center'});const r=document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect();return{x:r.x,y:r.y,w:r.width,h:r.height}})()`);
 async function resizePanel(key,dx,dy){const r=await rect(`[data-resize="${key}"]`);await page.call('Input.dispatchMouseEvent',{type:'mousePressed',x:r.x+r.w/2,y:r.y+r.h/2,button:'left',clickCount:1});await page.call('Input.dispatchMouseEvent',{type:'mouseMoved',x:r.x+r.w/2+dx,y:r.y+r.h/2+dy,buttons:1});await page.call('Input.dispatchMouseEvent',{type:'mouseReleased',x:r.x+r.w/2+dx,y:r.y+r.h/2+dy,button:'left',clickCount:1});await wait(80);}
 const left=await rect('#sourcePreview');await resizePanel('split',-220,0);assert.ok((await rect('#sourcePreview')).w<left.w-180);
 const stage=await rect('#previewWorkspace'),canvas=await rect('#sourceCanvas');await resizePanel('stage',0,120);assert.ok((await rect('#previewWorkspace')).h>stage.h+100);assert.ok((await rect('#sourceCanvas')).h>canvas.h+100);
 const thumbs=await rect('#thumbnails');await resizePanel('thumbnails',0,70);assert.ok((await rect('#thumbnails')).h>thumbs.h+60);
 await resizePanel('tracking',0,90);assert.ok((await rect('#trackingLane')).h>=150);
 await resizePanel('overview',0,40);assert.ok((await rect('#overview')).h>=73);
 await page.evaluate('document.querySelector("[data-resize=stabilization]").dispatchEvent(new KeyboardEvent("keydown",{key:"ArrowDown",bubbles:true}))');await wait(80);
 assert.ok((await rect('#stabilizationLane')).h>=74);
 assert.equal(JSON.stringify(state.plan),originalPlan);assert.equal(state.revision,originalRevision);
 const preferences=await page.evaluate('localStorage.getItem("s3f-processing-layout:2")');
 const oldPage=await page.evaluate('performance.timeOrigin');await page.call('Page.reload',{ignoreCache:true});await until(()=>page.evaluate(`performance.timeOrigin!==${oldPage}&&document.querySelector('#source')?.readyState>=2&&!!document.querySelector('#trackingLane').style.height`),'restored layout');
 assert.equal(await page.evaluate('localStorage.getItem("s3f-processing-layout:2")'),preferences);
 assert.ok((await rect('#trackingLane')).h>=150);assert.ok((await rect('#thumbnails')).h>=158);
 await page.evaluate('document.querySelector("#fullscreenLayout").click()');await until(()=>page.evaluate('!!document.fullscreenElement'),'full-screen entry');
 await page.evaluate('document.querySelector("#fullscreenLayout").click()');await until(()=>page.evaluate('!document.fullscreenElement'),'full-screen exit');
 await page.evaluate('document.querySelector("#fitVideoLayout").click()');await wait(80);assert.ok((await rect('#sourcePreview')).w<600);
 await until(()=>page.evaluate('!!document.querySelector("#thumbnails .thumbnail")'),'resized filmstrip');
 const thumbnailTime=await page.evaluate('(()=>{const b=document.querySelector("#thumbnails .thumbnail");b.click();return b.getAttribute("aria-label")})()');assert.match(thumbnailTime,/Seek to/);
 await page.evaluate('document.querySelector("#resetLayout").click()');await wait(80);assert.equal((await rect('#trackingLane')).h,64);
 fs.mkdirSync('development/timeline-layout-browser',{recursive:true});await page.evaluate('window.scrollTo(0,0)');await wait(100);
 fs.writeFileSync('development/timeline-layout-browser/portrait.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 await page.call('Emulation.setDeviceMetricsOverride',{width:720,height:1120,deviceScaleFactor:1,mobile:false});await wait(100);
 assert.ok(await page.evaluate('document.documentElement.scrollWidth<=innerWidth+1'),'narrow layout horizontal overflow');
 // Frame workflow on a real 2 fps clip: keyboard marks include the displayed frame.
 await page.evaluate('document.querySelector("#timelineUnit").value="frames";document.querySelector("#timelineUnit").dispatchEvent(new Event("change"));document.querySelector("#goTime").value=3;document.querySelector("#goTime").focus()');
 async function key(key,code=key,modifiers=0){await page.call('Input.dispatchKeyEvent',{type:'keyDown',key,code,modifiers});await page.call('Input.dispatchKeyEvent',{type:'keyUp',key,code,modifiers});}
 await key('Enter');await until(()=>page.evaluate('!document.querySelector("#source").seeking'),'frame 3 seek');
 assert.equal(await page.evaluate('document.querySelector("#goTime").value'),'3');
 assert.ok(Math.abs((await page.evaluate('document.querySelector("#source").currentTime'))-1.5)<.001);
 await key('i','KeyI');await key('ArrowRight');await key('ArrowRight');await key('o','KeyO');
 assert.deepEqual(await page.evaluate('[document.querySelector("#selectionIn").value,document.querySelector("#selectionOut").value]'),['3','6']);
 assert.match(await page.evaluate('document.querySelector("#selectionLabel").textContent'),/3 frames/);
 await page.evaluate('document.querySelector("#apply").click()');await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'frame selection apply');
 assert.deepEqual(state.plan.selection,[1500,3000],'save original timestamps, not frame indices');
 await key('End');await key('i','KeyI');await key('o','KeyO');
 assert.deepEqual(await page.evaluate('[document.querySelector("#selectionIn").value,document.querySelector("#selectionOut").value]'),['19','20']);
 assert.equal(await page.evaluate('document.querySelector("#next").disabled'),true);
 await key('Home');assert.equal(await page.evaluate('document.querySelector("#previous").disabled'),true);
 await key('ArrowRight','ArrowRight',8);assert.equal(await page.evaluate('document.querySelector("#goTime").value'),'10');
 // Editable text fields keep their normal typing/arrow behavior.
 await page.evaluate('document.querySelector("#regionSettingsTab").click();document.querySelector("#regionName").focus()');await key('ArrowRight');
 assert.equal(await page.evaluate('document.querySelector("#goTime").value'),'10');
 await page.evaluate('document.querySelector("#frameDetail").click();document.querySelector("#selectFrame").click()');
 assert.match(await page.evaluate('document.querySelector("#selectionLabel").textContent'),/1 frame/);
 assert.match(await page.evaluate('document.querySelector("#ruler").getAttribute("aria-label")'),/current frame 10/);
 // Every live ruler drag lands on a source frame rather than fractional seconds.
 await page.evaluate('document.querySelector("#ruler").scrollIntoView({block:"center"})');
 const rulerRect=await rect('#ruler');await page.call('Input.dispatchMouseEvent',{type:'mousePressed',x:rulerRect.x+rulerRect.w*.2,y:rulerRect.y+25,button:'left',clickCount:1});
 await page.call('Input.dispatchMouseEvent',{type:'mouseMoved',x:rulerRect.x+rulerRect.w*.7,y:rulerRect.y+25,buttons:1});
 const dragged=await page.evaluate('Number(document.querySelector("#goTime").value)');assert.ok(Number.isInteger(dragged));assert.notEqual(dragged,10);
 await page.call('Input.dispatchMouseEvent',{type:'mouseReleased',x:rulerRect.x+rulerRect.w*.7,y:rulerRect.y+25,button:'left',clickCount:1});
 assert.equal(await page.evaluate('document.querySelector("#goTime").value'),String(dragged));
 // Select actual cut markers and turn their exact boundaries into zones.
 await page.call('Emulation.setDeviceMetricsOverride',{width:1450,height:1180,deviceScaleFactor:1,mobile:false});
 await page.evaluate('document.querySelector("#fitAll").click();document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'save before cut gestures');
 state.scene_cuts={source_id:'portrait',times_ms:[2000,4500,7500],settings:{sensitivity:'normal'}};
 await page.evaluate('window.s3fTimelineLoad()');
 assert.equal(await page.evaluate('document.querySelectorAll("#cutMarkers button").length'),3);
 async function marker(at,modifiers=0,count=1){const r=await rect(`#cutMarkers [data-at="${at}"]`);for(const type of ['mousePressed','mouseReleased'])await page.call('Input.dispatchMouseEvent',{type,x:r.x+r.w/2,y:r.y+r.h/2,button:'left',modifiers,clickCount:count});}
 await marker(2000);assert.equal(await page.evaluate('document.querySelector("#cutActions").hidden'),false);
 assert.match(await page.evaluate('document.querySelector("#selectedCutLabel").textContent'),/Cut 1.*Frame 4/);
 await key('i','KeyI');await marker(4500);await key('o','KeyO');
 assert.deepEqual(await page.evaluate('[document.querySelector("#selectionIn").value,document.querySelector("#selectionOut").value]'),['4','9'],'cut Out excludes the first incoming-shot frame');
 assert.match(await page.evaluate('document.querySelector("#selectionHint").textContent'),/before this frame/);
 await key('ArrowRight');await key('o','KeyO');
 assert.equal(await page.evaluate('document.querySelector("#selectionOut").value'),'11','after frame stepping, normal Out includes the displayed frame');
 assert.equal(await page.evaluate('document.querySelector("#cutActions").hidden'),true);
 await marker(2000);await marker(7500,8);
 assert.deepEqual(await page.evaluate('[document.querySelector("#selectionIn").value,document.querySelector("#selectionOut").value]'),['4','15']);
 await marker(2000,8);assert.deepEqual(await page.evaluate('[document.querySelector("#selectionIn").value,document.querySelector("#selectionOut").value]'),['4','15'],'reverse cut selection is ordered');
 await page.evaluate('document.querySelector("#cutBefore").click()');
 assert.deepEqual(await page.evaluate('[document.querySelector("#selectionIn").value,document.querySelector("#selectionOut").value]'),['0','4']);
 await marker(7500);await page.evaluate('document.querySelector("#cutAfter").click()');
 assert.deepEqual(await page.evaluate('[document.querySelector("#selectionIn").value,document.querySelector("#selectionOut").value]'),['15','20']);
 await marker(2000);await marker(2000,0,2);
 assert.deepEqual(await page.evaluate('[document.querySelector("#selectionIn").value,document.querySelector("#selectionOut").value]'),['4','9']);
 // The popup sits above the ruler without shifting the clicked marker.
 assert.ok(await page.evaluate('(()=>{const p=document.querySelector("#cutActions").getBoundingClientRect();return p.left>=0&&p.right<=innerWidth&&p.top>=0})()'));
 await page.evaluate('document.querySelector("#cutRegion").click();document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'cut zone apply');
 assert.deepEqual(state.plan.tracking.map(r=>[r.start_ms,r.end_ms]),[[0,2000],[2000,4500],[4500,10000]]);
 assert.ok(state.plan.tracking.every(r=>r.anchor==='mouth'),'split zone keeps anchor settings');
 await page.evaluate('document.querySelector("#undo").click();document.querySelector("#regionLock").click()');
 await marker(2000);await page.evaluate('document.querySelector("#cutAfter").click();document.querySelector("#cutRegion").click()');
 assert.match(await page.evaluate('document.querySelector("#error").textContent'),/Unlock/);
 assert.equal(await page.evaluate('document.querySelectorAll("#trackingLane .region-bar").length'),1);
 await page.evaluate('document.querySelector("#regionLock").click()');await marker(2000);
 await page.evaluate('document.querySelector("#cutAfter").click();document.querySelector("#cutRegionLane").value="stabilization";document.querySelector("#cutRegion").click()');
 assert.equal(await page.evaluate('document.querySelectorAll("#stabilizationLane .region-bar").length'),1);
 assert.equal(await page.evaluate('document.querySelectorAll("#trackingLane .region-bar").length'),1);
 assert.equal(await page.evaluate('document.querySelector("#regionIn").value'),'4');assert.equal(await page.evaluate('document.querySelector("#regionOut").value'),'9');
 assert.match(await page.evaluate('document.querySelector("#pointCount").textContent'),/0 points/);
 // Show cuts and Escape dismiss the boundary mode without changing the range.
 await marker(4500);await key('Escape');assert.equal(await page.evaluate('document.querySelector("#cutActions").hidden'),true);
 await marker(4500);await page.evaluate('document.querySelector("#showCuts").click()');
 assert.equal(await page.evaluate('document.querySelectorAll("#cutMarkers button").length'),0);assert.equal(await page.evaluate('document.querySelector("#cutActions").hidden'),true);
 await page.evaluate('document.querySelector("#showCuts").click()');
 await page.call('Emulation.setDeviceMetricsOverride',{width:720,height:1180,deviceScaleFactor:1,mobile:false});await marker(4500);
 assert.ok(await page.evaluate('document.documentElement.scrollWidth<=innerWidth+1'));
 assert.ok(await page.evaluate('(()=>{const r=document.querySelector("#cutActions").getBoundingClientRect();return r.left>=0&&r.right<=innerWidth})()'));
 fs.mkdirSync('development/cut-selection-browser',{recursive:true});
 fs.writeFileSync('development/cut-selection-browser/selected-cut.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 // A refreshed scan cannot leave a removed boundary selected.
 state.scene_cuts.times_ms=[2000,7500];await page.evaluate('window.s3fTimelineLoad()');
 assert.equal(await page.evaluate('document.querySelector("#cutActions").hidden'),true);
 // Tools are beside the preview, never between the preview and the filmstrip.
 await page.call('Emulation.setDeviceMetricsOverride',{width:1600,height:1180,deviceScaleFactor:1,mobile:false});
 await page.evaluate('document.querySelector("#showTimelineTools").click();window.scrollTo(0,0)');await wait(100);
 const geometry=()=>page.evaluate('(()=>{const r=s=>{const b=document.querySelector(s).getBoundingClientRect();return {top:b.top,bottom:b.bottom,left:b.left,right:b.right,height:b.height}};return {preview:r("#previewWorkspace"),video:r("#sourceCanvas"),thumbs:r("#thumbnails"),tools:r("#timelineToolsPane"),inspector:r(".inspector"),timeline:r(".timeline-panel")}})()');
 const expanded=await geometry();
 await page.evaluate('document.querySelector("#collapseTimeline").click()');await wait(100);
 const collapsed=await geometry();
 assert.equal(await page.evaluate('document.querySelector("#timelineBody").hidden'),true);
 assert.ok(collapsed.preview.height>expanded.preview.height+150,'hidden timeline gives its height to the preview');
 assert.ok(collapsed.inspector.height>expanded.inspector.height+150,'region inspector grows with preview');
 assert.equal(await page.evaluate('JSON.parse(localStorage.getItem("s3f-processing-layout:2")).timelineCollapsed'),true);
 fs.mkdirSync('/tmp/s3f-compact-timeline',{recursive:true});
 fs.writeFileSync('/tmp/s3f-compact-timeline/collapsed.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 const collapseReload=await page.evaluate('performance.timeOrigin');await page.call('Page.reload');
 await until(()=>page.evaluate(`performance.timeOrigin!==${collapseReload}&&window.s3fEditorReady&&!document.querySelector('main').inert`),'collapsed timeline reload');
 assert.equal(await page.evaluate('document.querySelector("#timelineBody").hidden'),true,'timeline collapse survives reload');
 await page.evaluate('document.querySelector("#collapseTimeline").click();document.querySelector("#showTimelineTools").click()');await wait(100);
 const toolsBefore=await geometry();assert.ok(toolsBefore.thumbs.top-toolsBefore.preview.bottom<90,'no rows of controls between video and filmstrip');
 assert.ok(toolsBefore.tools.left>=toolsBefore.video.right,'tools sit beside video');
 await page.evaluate('document.querySelector("#sceneTools").open=true');await wait(80);
 assert.equal((await geometry()).thumbs.top,toolsBefore.thumbs.top,'opening cuts does not push down the timeline');
 assert.equal((await geometry()).thumbs.height,toolsBefore.thumbs.height,'thumbnail sizing is unchanged');
 // Selecting a region reveals settings; detailed choices do not crowd the short list.
 await page.evaluate('document.querySelector("#trackingLane .region-bar").dispatchEvent(new KeyboardEvent("keydown",{key:"Enter",bubbles:true}))');
 assert.equal(await page.evaluate('document.querySelector("#regionSettingsPane").hidden'),false);
 await page.evaluate('document.querySelector("#browseAnchors").click();document.querySelector("#anchorSearch").value="left index";document.querySelector("#anchorSearch").dispatchEvent(new Event("input"))');
 assert.equal(await page.evaluate('document.querySelectorAll(".detailed-anchor-row:not([hidden])").length'),4);
 await page.evaluate('document.querySelector("[data-anchor=left_index_tip] button").click();document.querySelector("#anchorSearch").value="right thumb";document.querySelector("#anchorSearch").dispatchEvent(new Event("input"));document.querySelector("[data-anchor=right_thumb_tip] input").click();document.querySelector("#additionalAnchors input[value=left_hand]").click()');
 assert.equal(await page.evaluate('document.querySelector("#anchor").value'),'left_index_tip');
 assert.equal(await page.evaluate('document.querySelectorAll("#anchor option").length'),11,'only current detailed choice joins the general list');
 assert.equal(await page.evaluate('document.querySelector("[data-anchor=right_thumb_tip] input").checked'),true,'general toggles retain detailed extra tracks');
 await page.evaluate('document.querySelector("#regionLock").click()');
 assert.ok(await page.evaluate('[...document.querySelectorAll("#detailedAnchorResults input,#detailedAnchorResults button,#detailedAnchorTracks button")].every(e=>e.disabled)'));
 await page.evaluate('document.querySelector("#regionLock").click();document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'detailed anchors saved');
 assert.equal(state.plan.tracking[0].anchor,'left_index_tip');
 assert.ok(state.plan.tracking[0].additional_anchors.includes('right_thumb_tip'));
 assert.ok(state.plan.tracking[0].additional_anchors.includes('left_hand'));
 const savedAt=await page.evaluate('performance.timeOrigin');await page.call('Page.reload');
 await until(()=>page.evaluate(`performance.timeOrigin!==${savedAt}&&document.querySelector('#source')?.readyState>=2&&!document.querySelector('main').inert`),'detailed anchors reopened');
 await page.evaluate('document.querySelector("#regionSettingsTab").click()');
 assert.equal(await page.evaluate('document.querySelector("#anchor").value'),'left_index_tip');
 assert.match(await page.evaluate('document.querySelector("#detailedAnchorTracks").textContent'),/right thumb tip/);
 fs.mkdirSync('development/timeline-tools-browser',{recursive:true});
 await page.evaluate('document.querySelector("#browseAnchors").click();document.querySelector("#anchorSearch").value="left index";document.querySelector("#anchorSearch").dispatchEvent(new Event("input"));window.scrollTo(0,0)');await wait(100);
 fs.writeFileSync('development/timeline-tools-browser/detailed-anchors.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 await page.evaluate('document.querySelector("#showPersonRegions").checked=false;document.querySelector("#showPersonRegions").dispatchEvent(new Event("change"))');
 // Frame stepping retains the last painted image while seeking, then paints
 // exactly the latest decoded frame even when several steps arrive together.
 await page.evaluate('document.querySelector("#timelineUnit").value="frames";document.querySelector("#timelineUnit").dispatchEvent(new Event("change"));document.querySelector("#goTime").value=3;document.querySelector("#seekTime").click()');
 await until(()=>page.evaluate('!document.querySelector("#source").seeking'),'frame preview baseline');
 await page.evaluate('(()=>{const c=document.querySelector("#sourceCanvas"),ctx=c.getContext("2d"),v=document.querySelector("#source"),clear=ctx.clearRect.bind(ctx);window.earlyClears=0;ctx.clearRect=(...args)=>{if(v.seeking||v.readyState<2)window.earlyClears++;return clear(...args)};window.beforeStep=c.toDataURL();document.querySelector("#next").click();window.heldDuringStep=c.toDataURL()===window.beforeStep;document.querySelector("#previous").click();document.querySelector("#next").click()})()');
 assert.equal(await page.evaluate('window.heldDuringStep'),true,'preview is retained synchronously when stepping');
 await until(()=>page.evaluate('!document.querySelector("#source").seeking'),'rapid step completion');
 assert.equal(await page.evaluate('window.earlyClears'),0,'no blank or stale intermediate redraw while seeking');
 assert.equal(await page.evaluate('document.querySelector("#goTime").value'),'4');
 assert.ok(await page.evaluate('(()=>{const c=document.querySelector("#sourceCanvas"),r=c.getBoundingClientRect(),v=document.querySelector("#source"),expected=document.createElement("canvas");expected.width=c.width;expected.height=c.height;const ctx=expected.getContext("2d"),s=Math.min(r.width/v.videoWidth,r.height/v.videoHeight);ctx.setTransform(devicePixelRatio,0,0,devicePixelRatio,0,0);ctx.drawImage(v,0,0,v.videoWidth,v.videoHeight,(r.width-v.videoWidth*s)/2,(r.height-v.videoHeight*s)/2,v.videoWidth*s,v.videoHeight*s);return expected.toDataURL()===c.toDataURL()})()'),'preview matches latest decoded video frame');
 await page.evaluate('document.querySelector("#showTimelineTools").click();document.querySelector("#sceneTools").open=true;window.scrollTo(0,0)');await wait(100);
 fs.mkdirSync('development/timeline-tools-browser',{recursive:true});
 await until(()=>page.evaluate('document.querySelector("#thumbnails img")?.naturalHeight===320'),'filmstrip ready for wide screenshot');
 fs.writeFileSync('development/timeline-tools-browser/wide.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 await page.call('Emulation.setDeviceMetricsOverride',{width:720,height:1180,deviceScaleFactor:1,mobile:false});await wait(100);
 const mobile=await geometry();assert.ok(mobile.inspector.top>=mobile.timeline.bottom,'small screens put tools after the timeline');
 assert.ok(await page.evaluate('document.documentElement.scrollWidth<=innerWidth+1'));
 await until(()=>page.evaluate('document.querySelector("#thumbnails img")?.naturalHeight===320'),'filmstrip ready for narrow screenshot');
 fs.writeFileSync('development/timeline-tools-browser/narrow.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));

 assert.equal(errors.length,0,JSON.stringify(errors));
 // Rendered regions can be reviewed after reload without processing again.
 const stable={id:'preview-stable',name:'Rendered section',start_ms:2000,end_ms:4500,enabled:true,locked:false,reference:{crop_xywh:[0,0,180,320],points:[[20,20],[30,30],[40,40]],sections:[]},agreement_pixels:12,max_step_pixels:48};
 state.plan.stabilization=[stable];state.plan.selection=[2000,4500];state.plan.selected_ids=[stable.id];state.revision++;
 renderedState={source_id:state.info.source_id,stabilization:{[stable.id]:{region:structuredClone(stable),video_path:`/output/sam3d_funscript/processing/${session}/reference/${'a'.repeat(24)}/stabilized.mp4`}}};
 await page.evaluate('localStorage.removeItem("s3f-processing-timeline:'+session+'");');
 await page.call('Page.reload');
 await until(()=>page.evaluate('document.querySelector("#previewStabilized")&&!document.querySelector("#previewStabilized").disabled'),'saved stabilized clip discovered');
 await page.evaluate('document.querySelector("#regionSettingsTab").click();document.querySelector("#previewStabilized").click()');
 await until(()=>page.evaluate('document.querySelector("#source").readyState>=2&&!document.querySelector("#source").seeking&&document.querySelector("#previewTitle").textContent==="Stabilized source"'),'stabilized preview loaded');
 assert.equal(await page.evaluate('document.querySelector("#goTime").value'),'4','source frame clock stays at 2 seconds');
 assert.ok(await page.evaluate('document.querySelector("#source").currentTime<.01'),'render starts at zero');
 await until(()=>page.evaluate('document.querySelector("#trackingHealth").textContent.includes("2 held / 5")'),'tracking quality loaded');
 assert.match(await page.evaluate('document.querySelector("#stabilizationLane .region-state").textContent'),/40% held/);
 await page.evaluate('document.querySelector("#nextHeld").click()');
 await until(()=>page.evaluate('document.querySelector("#previewStatus").textContent.includes("HELD: fewer than 3")'),'gap shows actual failure reason');
 assert.equal(await page.evaluate('document.querySelector("#goTime").value'),'6','gap navigation uses source frames');
 assert.equal(await page.evaluate('document.querySelector("#previewStatus").dataset.held'),'true');
 const pointsVisible=await page.evaluate('document.querySelector("#sourceCanvas").toDataURL()');
 await page.evaluate('document.querySelector("#showTrackedPoints").click()');
 assert.notEqual(await page.evaluate('document.querySelector("#sourceCanvas").toDataURL()'),pointsVisible,'tracked point overlay toggles independently of held warning');
 assert.equal(await page.evaluate('document.querySelector("#previewStatus").dataset.held'),'true');
 await page.evaluate('document.querySelector("#showTrackedPoints").click();document.querySelector("#goTime").value=4;document.querySelector("#seekTime").click()');
 await until(()=>page.evaluate('!document.querySelector("#source").seeking'),'return to first preview frame');

 await page.evaluate('document.querySelector("#next").click()');await until(()=>page.evaluate('!document.querySelector("#source").seeking'),'stabilized next frame');
 assert.equal(await page.evaluate('document.querySelector("#goTime").value'),'5');assert.ok(await page.evaluate('Math.abs(document.querySelector("#source").currentTime-.5)<.01'));
 await page.evaluate('document.querySelector("#previewVariant").value="original";document.querySelector("#previewVariant").dispatchEvent(new Event("change"))');
 await until(()=>page.evaluate('document.querySelector("#source").readyState>=2&&!document.querySelector("#source").seeking&&Math.abs(document.querySelector("#source").currentTime-2.5)<.01'),'same original frame');
 await page.evaluate('document.querySelector("#previewVariant").value="stabilized";document.querySelector("#previewVariant").dispatchEvent(new Event("change"))');
 await until(()=>page.evaluate('document.querySelector("#source").readyState>=2&&!document.querySelector("#source").seeking&&Math.abs(document.querySelector("#source").currentTime-.5)<.01'),'same stabilized frame');
 // Editing points always returns to the original coordinate system.
 await page.evaluate('document.querySelector("#referenceMode").value="points";document.querySelector("#referenceMode").dispatchEvent(new Event("change"))');
 assert.equal(await page.evaluate('document.querySelector("#previewVariant").value'),'original');
 await until(()=>page.evaluate('document.querySelector("#source").readyState>=2&&!document.querySelector("#source").seeking'),'reference first frame');
 await page.evaluate('document.querySelector("#crop").value="[0,0,170,300]";document.querySelector("#crop").dispatchEvent(new Event("change"));document.querySelector("#previewStabilized").click()');
 await until(()=>page.evaluate('document.querySelector("#previewStatus").textContent.includes("previous render")'),'stale render clearly labeled');
 // Crossing the output boundary returns to the original clip without changing clocks.
 await page.evaluate('document.querySelector("#goTime").value=8;document.querySelector("#seekTime").click()');
 await until(()=>page.evaluate('!document.querySelector("#source").seeking'),'last stabilized frame');
 await page.evaluate('document.querySelector("#play").click()');
 await until(()=>page.evaluate('document.querySelector("#previewTitle").textContent==="Original source"&&!document.querySelector("#source").paused'),'playback crosses stabilization end');
 await page.evaluate('document.querySelector("#play").click()');
 assert.match(await page.evaluate('document.querySelector("#previewStatus").textContent'),/no rendered stabilization/);
 fs.mkdirSync('development/stabilized-preview-browser',{recursive:true});
 await page.evaluate('document.querySelector("#previewStabilized").click();window.scrollTo(0,0)');
 await until(()=>page.evaluate('!document.querySelector("#source").seeking&&document.querySelector("#source").readyState>=2'),'review screenshot');
 fs.writeFileSync('development/stabilized-preview-browser/preview.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 // Quick reference iterations need no SAM3D region and preserve existing motion.
 state.plan.tracking=[];state.plan.selection=[7000,8000];state.revision++;
 await page.evaluate('document.querySelector("#apply").click()');
 await until(()=>page.evaluate('!document.querySelector("#reload").hidden'),'conflicting old browser plan');
 await page.evaluate('document.querySelector("#reload").click()');
 await until(()=>page.evaluate('document.querySelectorAll("#trackingLane .region-bar").length===0'),'no pose regions');
 const motionBefore=structuredClone({project:state.project,report:state.report,editor_session:state.editor_session});
 trackCapabilities=false;
 await page.evaluate('document.querySelector("#trackStabilization").click()');
 await until(()=>page.evaluate('document.querySelector("#error").textContent.includes("Restart ComfyUI")'),'old tracking backend rejected');
 trackCapabilities=true;
 await page.evaluate('document.querySelector("#trackStabilization").click()');
 await until(()=>page.evaluate('document.querySelector("#trackStabilization").textContent==="Tracking…"'),'track button feedback');
 assert.equal(await page.evaluate('document.querySelector("#cancelStabilization").hidden'),false);
 assert.equal(await page.evaluate('document.querySelector("#stabilizationProgress").hidden'),false);
 await until(()=>page.evaluate('document.querySelector("#progressText").textContent.includes("Tracking complete")'),'tracking-only complete');
 await until(()=>page.evaluate('document.querySelector("#previewTitle").textContent==="Stabilized source"&&!document.querySelector("#source").seeking'),'automatic stabilized preview');
 assert.equal(seenProcess.operation,'stabilize');assert.equal(seenProcess.stabilization_id,stable.id);
 assert.deepEqual(seenProcess.plan.selection,[7000,8000],'unrelated marked range stays unchanged');
 assert.deepEqual({project:state.project,report:state.report,editor_session:state.editor_session},motionBefore);
 assert.equal(await page.evaluate('document.querySelector("#referenceAdvanced").open'),false);
 assert.equal(await page.evaluate('document.querySelector("#referenceHelp").open'),false);
 await page.evaluate('document.querySelector("#regionLock").click()');
 assert.equal(await page.evaluate('document.querySelector("#trackStabilization").disabled'),true);
 await page.evaluate('document.querySelector("#regionLock").click();document.querySelector("#trackStabilization").click()');
 await until(()=>page.evaluate('!document.querySelector("#cancelStabilization").hidden'),'cancel available');
 await page.evaluate('document.querySelector("#cancelStabilization").click()');
 await until(()=>page.evaluate('!document.querySelector("#trackStabilization").disabled'),'cancel restores controls');
 assert.deepEqual({project:state.project,report:state.report,editor_session:state.editor_session},motionBefore);
 // Inspect the compact panel at desktop and narrow sizes with neutral imagery.
 await page.call('Emulation.setDeviceMetricsOverride',{width:1450,height:1180,deviceScaleFactor:1,mobile:false});
 await page.evaluate('document.querySelector("#regionSettingsTab").click();document.querySelector(".inspector").scrollTop=0;window.scrollTo(0,0)');await wait(120);
 fs.mkdirSync('development/track-only-browser',{recursive:true});
 fs.writeFileSync('development/track-only-browser/desktop.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 assert.equal(await page.evaluate('document.querySelector("#stabilizationSettings").scrollWidth>document.querySelector("#stabilizationSettings").clientWidth'),false,'setup fits inspector');
 await page.call('Emulation.setDeviceMetricsOverride',{width:680,height:1180,deviceScaleFactor:1,mobile:false});
 await page.evaluate('document.querySelector("#stabilizationSettings").scrollIntoView({block:"start"})');await wait(120);
 fs.writeFileSync('development/track-only-browser/narrow.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 assert.equal(await page.evaluate('document.querySelector("#stabilizationSettings").scrollWidth>document.querySelector("#stabilizationSettings").clientWidth'),false,'narrow setup fits');
 // Optional masks leave the manual point workflow intact and keep each stage independent.
 await page.call('Emulation.setDeviceMetricsOverride',{width:1450,height:1180,deviceScaleFactor:1,mobile:false});
 await page.evaluate('document.querySelector("#maskStepTab").click();document.querySelector("#goTime").value=5;document.querySelector("#seekTime").click();window.scrollTo(0,0)');
 await until(()=>page.evaluate('!document.querySelector("#source").seeking&&document.querySelector("#source").readyState>=2'),'mask seed frame');
 await page.evaluate('document.querySelector("#maskSeed").click()');
 const paintMap=await page.evaluate('(()=>{const r=document.querySelector("#sourceCanvas").getBoundingClientRect(),s=Math.min(r.width/180,r.height/320);return{x:r.x+(r.width-180*s)/2,y:r.y+(r.height-320*s)/2,s}})()');
 await click(paintMap.x+80*paintMap.s,paintMap.y+150*paintMap.s);
 await page.evaluate('document.querySelector("#maskTool").value="erase";document.querySelector("#maskRadius").value=3');
 await click(paintMap.x+80*paintMap.s,paintMap.y+150*paintMap.s);
 await page.evaluate('document.querySelector("#undoMaskStroke").click();document.querySelector("#maskSpacing").value=6;document.querySelector("#maskSpacing").dispatchEvent(new Event("change"));document.querySelector("#maskLimit").value=24;document.querySelector("#maskLimit").dispatchEvent(new Event("change"));document.querySelector("#generateMaskPoints").click()');
 assert.match(await page.evaluate('document.querySelector("#error").textContent'),/Replace existing points/);
 await page.evaluate('document.querySelector("#replaceMaskPoints").checked=true;document.querySelector("#generateMaskPoints").click()');
 assert.match(await page.evaluate('document.querySelector("#maskPointStatus").textContent'),/24 points/);
 maskCapabilities=false;
 await page.evaluate('document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#error").textContent.includes("enable reference masks")'),'mask capability protects unsaved mask');
 maskCapabilities=true,meshCapabilities=true,automaticCapabilities=true;
 await page.evaluate('document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'mask saved');
 const painted=state.plan.stabilization.find(r=>r.id===stable.id);
 assert.equal(painted.reference.point_mask.strokes.length,1);assert.equal(painted.reference.point_mask.frame,1);assert.equal(painted.reference.points.length,24);assert.deepEqual(painted.reference.keyframes.map(k=>k.frame),[1]);
 // SAM3 generates on the requested frame, keeps manual points, and supports editing/undo.
 assert.equal(await page.evaluate('document.querySelector("#maskSeedText").value'),'man');
 assert.equal(await page.evaluate('document.querySelector("#maskSeedConfidence").value'),'0.15');
 await until(()=>page.evaluate('document.querySelector("#maskSeedModel").options.length===3'),'installed SAM3 and SAM3.1 model choices');
 assert.deepEqual(await page.evaluate('Array.from(document.querySelector("#maskSeedModel").options,o=>o.textContent)'),['SAM3Matting',...seedModels.map(m=>m.label)]);
 await page.evaluate('document.querySelector("#maskSeedModel").value="core:sam3:sam3.1_multiplex.pt";document.querySelector("#maskSeedModel").dispatchEvent(new Event("change"));document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'SAM3.1 choice saved');
 assert.equal(state.plan.stabilization.find(r=>r.id===stable.id).reference.mask_prompt.checkpoint,'sam3:sam3.1_multiplex.pt');
 seedModels=seedModels.slice(0,1);
 await page.evaluate('document.querySelector("#refreshMaskSeedModels").click()');
 await until(()=>page.evaluate('!document.querySelector("#refreshMaskSeedModels").disabled'),'models refreshed after removal');
 assert.equal(await page.evaluate('document.querySelector("#maskSeedModel").value'),'core:sam3:sam3.1_multiplex.pt','missing model keeps its saved choice');
 assert.equal(await page.evaluate('document.querySelector("#generateSeedMask").disabled'),true);
 seedModels.push({value:'sam3:sam3.1_multiplex.pt',label:'SAM3.1 · sam3.1_multiplex.pt (sam3)'});
 await page.evaluate('document.querySelector("#refreshMaskSeedModels").click()');
 await until(()=>page.evaluate('!document.querySelector("#refreshMaskSeedModels").disabled'),'SAM3.1 rediscovered');
 assert.equal(await page.evaluate('document.querySelector("#generateSeedMask").disabled'),false);
 for(const model of ['core:checkpoints:sam3.pt','core:sam3:sam3.1_multiplex.pt']){
  await page.evaluate(`document.querySelector('#maskSeedModel').value=${JSON.stringify(model)};document.querySelector('#maskSeedModel').dispatchEvent(new Event('change'));document.querySelector('#generateSeedMask').click()`);
  await until(()=>seenProcess.operation==='seed_mask'&&seenProcess.mask_seed.settings.checkpoint===model.slice(5),'selected core checkpoint queued');
  await until(()=>page.evaluate('document.querySelector("#progressText").textContent.includes("Initial mask ready")'),'core seed generated');
  assert.equal(seenProcess.mask_seed.settings.backend,'core');
  await page.evaluate('document.querySelector("#undo").click()');
 }
 await page.evaluate('document.querySelector("#maskSeedModel").value="sam3matting";document.querySelector("#maskSeedModel").dispatchEvent(new Event("change"));document.querySelector("#goTime").value=6;document.querySelector("#seekTime").click()');
 await until(()=>page.evaluate('!document.querySelector("#source").seeking'),'SAM3 frame');
 seedCapabilities=false;
 await page.evaluate('document.querySelector("#generateSeedMask").click()');
 await until(()=>page.evaluate('document.querySelector("#error").textContent.includes("enable SAM3 initial masks")'),'SAM3 capability guard');
 seedCapabilities=true;
 await page.evaluate('document.querySelector("#generateSeedMask").click()');
 await until(()=>seenProcess.operation==='seed_mask'&&seenProcess.mask_seed.settings.backend==='sam3matting','SAM3Matting queued');
 assert.deepEqual(seenProcess.mask_seed,{region_id:stable.id,frame:2,at_ms:3000,settings:{text:'man',confidence:.15,backend:'sam3matting',checkpoint:''}});
 await until(()=>page.evaluate('document.querySelector("#progressText").textContent.includes("Initial mask ready")'),'SAM3 mask returned');
 assert.equal(await page.evaluate('document.querySelector("#maskFrameLabel").textContent'),'F 6');
 fs.mkdirSync('development/mask-seed-browser',{recursive:true});
 await page.evaluate('document.querySelector(".inspector").scrollTop=0;window.scrollTo(0,0)');await wait(120);
 fs.writeFileSync('development/mask-seed-browser/desktop.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 await page.evaluate('document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'SAM3 mask saved');
 const generated=state.plan.stabilization.find(r=>r.id===stable.id).reference;
 assert.equal(generated.point_mask.frame,2);assert.equal(generated.point_mask.strokes[0].shape,'polygon');
 assert.equal(generated.point_mask.strokes[0].holes.length,1);
 assert.deepEqual(generated.points,painted.reference.points);assert.deepEqual(generated.keyframes,painted.reference.keyframes);
 assert.deepEqual({project:state.project,report:state.report,editor_session:state.editor_session},motionBefore);
 await page.evaluate('document.querySelector("#maskTool").value="erase";document.querySelector("#maskTool").dispatchEvent(new Event("change"));window.scrollTo(0,0)');
 await until(()=>page.evaluate('!document.querySelector("#source").seeking'),'editable SAM3 seed');
 const generatedMap=await page.evaluate('(()=>{const r=document.querySelector("#sourceCanvas").getBoundingClientRect(),s=Math.min(r.width/180,r.height/320);return{x:r.x+(r.width-180*s)/2,y:r.y+(r.height-320*s)/2,s}})()');
 await click(generatedMap.x+60*generatedMap.s,generatedMap.y+120*generatedMap.s);
 await page.evaluate('document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'generated mask erased');
 assert.equal(state.plan.stabilization.find(r=>r.id===stable.id).reference.point_mask.strokes.at(-1).erase,true);
 assert.equal(state.plan.stabilization.find(r=>r.id===stable.id).reference.point_mask.strokes.length,2);
 const erased=state.plan.stabilization.find(r=>r.id===stable.id).reference.point_mask;
 assert.equal(maskContains(erased,60,120),false,'Erase removes only the painted part of the generated mask');
 assert.equal(maskContains(erased,100,200),true,'the rest of the generated mask remains');
 await page.evaluate('document.querySelector("#undo").click();document.querySelector("#undo").click();document.querySelector("#maskGoSeed").click();document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'prior mask restored');
 assert.deepEqual(state.plan.stabilization.find(r=>r.id===stable.id).reference.point_mask,painted.reference.point_mask);
 await page.evaluate('document.querySelector("#trackStepTab").click();document.querySelector("#trackStabilization").click()');
 assert.equal(await page.evaluate('document.querySelector("#trackStabilization").disabled'),true);assert.match(await page.evaluate('document.querySelector("#trackRequirement").textContent'),/Propagate the updated/);
 await page.evaluate('document.querySelector("#maskStepTab").click();document.querySelector("#propagateMask").click()');
 await until(()=>page.evaluate('!document.querySelector("#cancelMask").hidden'),'mask progress feedback');
 await until(()=>page.evaluate('document.querySelector("#progressText").textContent.includes("Mask propagation complete")'),'mask complete');
 assert.equal(seenProcess.operation,'propagate_mask');assert.equal(seenProcess.stabilization_id,stable.id);assert.deepEqual(seenProcess.plan.selection,[7000,8000]);
 assert.equal(await page.evaluate('document.querySelector("#trackStep").hidden'),false);
 assert.deepEqual({project:state.project,report:state.report,editor_session:state.editor_session},motionBefore);
 await page.evaluate('document.querySelector("#maskStepTab").click();document.querySelector("#maskSpacing").value=8;document.querySelector("#maskSpacing").dispatchEvent(new Event("change"))');
 assert.match(await page.evaluate('document.querySelector("#maskStatus").textContent'),/5 masks ready/,'density does not invalidate mask propagation');
 fs.mkdirSync('development/mask-browser',{recursive:true});
 await page.evaluate('document.querySelector(".inspector").scrollTop=0;window.scrollTo(0,0)');await wait(120);
 fs.writeFileSync('development/mask-browser/desktop.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 assert.equal(await page.evaluate('document.querySelector("#stabilizationSettings").scrollWidth>document.querySelector("#stabilizationSettings").clientWidth'),false);
 await page.call('Emulation.setDeviceMetricsOverride',{width:680,height:1180,deviceScaleFactor:1,mobile:false});
 await page.evaluate('document.querySelector("#maskStep").scrollIntoView({block:"start"})');await wait(120);
 fs.writeFileSync('development/mask-browser/narrow.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 assert.equal(await page.evaluate('document.querySelector("#stabilizationSettings").scrollWidth>document.querySelector("#stabilizationSettings").clientWidth'),false);
 await page.evaluate('document.querySelector("#anchorsStepTab").click();document.querySelector("#addStabilizedAnchors").click();document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'section anchors configured');
 assert.equal(state.plan.tracking.length,1);assert.equal(state.plan.tracking[0].start_ms,stable.start_ms);assert.equal(state.plan.tracking[0].end_ms,stable.end_ms);assert.deepEqual(state.plan.selection,[7000,8000]);
 await page.evaluate(`document.querySelector('#stabilizationLane [data-id="${stable.id}"]').dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,button:0,clientX:200,pointerId:1}));document.querySelector('#anchorsStepTab').click()`);
 assert.equal(await page.evaluate('document.querySelector("#extractStabilizedAnchors").disabled'),true,'track current references before extracting anchors');
 await page.evaluate('document.querySelector("#trackStepTab").click();document.querySelector("#trackStabilization").click()');
 await until(()=>page.evaluate('document.querySelector("#progressText").textContent.includes("Tracking complete")'),'current references tracked');
 await page.evaluate(`document.querySelector('#stabilizationLane [data-id="${stable.id}"]').dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,button:0,clientX:200,pointerId:1}));document.querySelector('#anchorsStepTab').click();document.querySelector('#extractStabilizedAnchors').click()`);
 await until(()=>seenProcess.operation==='extract_anchors','anchor operation targeted');
 await until(()=>page.evaluate('!document.querySelector("#apply").disabled'),'anchor processing finished');
 assert.equal(seenProcess.stabilization_id,stable.id);assert.deepEqual(seenProcess.plan.selection,[7000,8000]);
 await page.evaluate('document.querySelector("#maskStepTab").click();document.querySelector("#clearMask").click();document.querySelector("#manualPoints").click();document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'manual points kept after clearing mask');
 assert.equal(state.plan.stabilization[0].reference.point_mask,undefined);assert.equal(state.plan.stabilization[0].reference.points.length,24);
 // The separate reference editor can choose its first seed in the middle,
 // add an earlier seed, reposition numbered points, save, and undo removal.
 await parent.evaluate("window.referenceEditor=window.open('/sam3d_funscript/assets/reference.html?reference=neutral-reference&node=2');void 0");
 let refTarget;await until(async()=>{refTarget=(await targets()).find(t=>t.url.includes('/reference.html'));return refTarget;},'reference popup');
 const ref=await connect(refTarget);await ref.call('Emulation.setDeviceMetricsOverride',{width:1450,height:1180,deviceScaleFactor:1,mobile:false});
 await until(()=>ref.evaluate('document.querySelector("#source")?.readyState>=2&&!document.querySelector("#source").seeking'),'reference source');
 assert.equal(await ref.evaluate('document.querySelector("#seek").max'),'119','navigation is available before tracking');
 async function markRef(frame,coords){
  await ref.evaluate(`document.querySelector('#seek').value=${frame};document.querySelector('#seek').dispatchEvent(new Event('input'))`);
  await until(()=>ref.evaluate('!document.querySelector("#source").seeking'),'reference frame decoded');
  await ref.evaluate('document.querySelector("#markReference").click()');
  const m=await ref.evaluate('(()=>{const r=document.querySelector("#sourceCanvas").getBoundingClientRect(),s=Math.min(r.width/160,r.height/120);return{x:r.x+(r.width-160*s)/2,y:r.y+(r.height-120*s)/2,s}})()');
  for(const [x,y]of coords)for(const type of ['mousePressed','mouseReleased'])await ref.call('Input.dispatchMouseEvent',{type,x:m.x+x*m.s,y:m.y+y*m.s,button:'left',clickCount:1});
 }
 await markRef(12,[[40,40],[60,40],[80,40]]);
 await markRef(4,[[36,40],[56,40],[76,40]]);
 assert.match(await ref.evaluate('document.querySelector("#pointCount").textContent'),/3 points.*2 marked frames/);
 await ref.evaluate('document.querySelector("#trackingMode").value="offline";document.querySelector("#trackingMode").dispatchEvent(new Event("change"));document.querySelector("#apply").click()');
 await until(()=>ref.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'reference apply');
 assert.deepEqual(referenceSaved.keyframes.map(k=>k.frame),[4,12]);assert.equal(referenceSaved.tracking_mode,'offline');
 assert.deepEqual(referenceSaved.points,referenceSaved.keyframes[0].points);
 await ref.evaluate('document.querySelector("#removeReferenceKey").click()');
 assert.match(await ref.evaluate('document.querySelector("#pointCount").textContent'),/1 marked frames/);
 await ref.evaluate('document.querySelector("#undo").click()');
 assert.match(await ref.evaluate('document.querySelector("#pointCount").textContent'),/2 marked frames/);
 await ref.evaluate('document.querySelector("#referenceKeyframes").value="12";document.querySelector("#referenceKeyframes").dispatchEvent(new Event("change"))');
 await until(()=>ref.evaluate('!document.querySelector("#source").seeking'),'reference keyframe navigation');
 assert.equal(await ref.evaluate('document.querySelector("#source").currentTime'),6);
 fs.mkdirSync('development/reference-keyframes-browser',{recursive:true});
 fs.writeFileSync('development/reference-keyframes-browser/reference.png',Buffer.from((await ref.call('Page.captureScreenshot')).data,'base64'));
 assert.deepEqual(errors,[]);
 // Split good/bad stabilization directly at a scene boundary without losing marks.
 const splitOriginal={id:'split-stable',name:'Reference to split',start_ms:0,end_ms:10000,enabled:true,locked:false,
  reference:{crop_xywh:[0,0,180,320],tracking_mode:'offline',points:[[20,20],[30,30],[40,40]],
   keyframes:[1,12,17].map(frame=>({frame,points:[[20,20],[30,30],[40,40]]})),sections:[],
   point_mask:{frame:1,spacing:12,limit:100,model:'sam2.1_base_plus',strokes:[{radius:10,erase:false,points:[[20,20],[40,40]]}]}},agreement_pixels:12,max_step_pixels:48};
 state.plan.tracking=[{...structuredClone(state.plan.tracking[0]),id:'split-tracking',start_ms:0,end_ms:10000,locked:false}];
 state.plan.stabilization=[structuredClone(splitOriginal)];state.plan.selection=[0,10000];state.plan.selected_ids=[splitOriginal.id];
 state.scene_cuts={source_id:state.info.source_id,times_ms:[2000,4500,7500]};state.report={regions:[{id:'split-tracking',start_ms:0,end_ms:10000,state:'complete'}]};state.revision++;renderedState=null;
 await page.evaluate('localStorage.removeItem("s3f-processing-timeline:'+session+'");');
 await page.call('Emulation.setDeviceMetricsOverride',{width:1450,height:1180,deviceScaleFactor:1,mobile:false});
 await page.call('Page.reload');
 await until(()=>page.evaluate('document.querySelector("#regionName")?.value==="Reference to split"&&document.querySelector("#source")?.readyState>=2&&!document.querySelector("#apply").disabled'),'split fixture reopened');
 await page.evaluate('document.querySelector("#fitAll").click();document.querySelector(".timeline-panel").scrollIntoView({block:"center"})');await wait(100);
 await marker(4500);
 assert.equal(await page.evaluate('document.querySelector("#cutSplit").disabled'),false);
 fs.mkdirSync('development/region-split-browser',{recursive:true});
 fs.writeFileSync('development/region-split-browser/menu.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 await page.evaluate('document.querySelector("#cutSplit").click();document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'both lane split saved');
 assert.deepEqual(state.plan.tracking.map(r=>[r.start_ms,r.end_ms]),[[0,4500],[4500,10000]]);
 assert.deepEqual(state.plan.stabilization.map(r=>[r.start_ms,r.end_ms]),[[0,4500],[4500,10000]]);
 assert.deepEqual(state.plan.stabilization.map(r=>r.reference.keyframes.map(k=>k.frame)),[[1],[3,8]]);
 assert.deepEqual(state.plan.stabilization[0].reference.point_mask,splitOriginal.reference.point_mask);
 assert.equal(state.plan.stabilization[1].reference.point_mask,undefined);
 assert.equal(state.plan.selected_ids.length,2);
 assert.equal(await page.evaluate('document.querySelector("#trackingLane [data-id=split-tracking] .region-state").textContent'),'needs processing');
 assert.match(await page.evaluate('document.querySelector("#regionName").value'),/part 2/);
 const goodSide=structuredClone(state.plan.stabilization[0]);
 await page.evaluate('document.querySelector("#crop").value="[5,0,175,320]";document.querySelector("#crop").dispatchEvent(new Event("change"));document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'independent right crop saved');
 assert.deepEqual(state.plan.stabilization[0],goodSide,'right reference changes leave good side untouched');
 await page.evaluate('document.querySelector("#undo").click();document.querySelector("#undo").click();document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'undo split saved');
 assert.equal(state.plan.tracking.length,1);assert.deepEqual(state.plan.stabilization,[splitOriginal]);
 await page.evaluate('document.querySelector("#regionLock").click()');await marker(4500);
 assert.equal(await page.evaluate('document.querySelector("#cutSplit").disabled'),true,'one locked lane blocks the whole two-lane split');
 assert.match(await page.evaluate('document.querySelector("#cutSplit").title'),/Unlock/);
 await page.evaluate('document.querySelector("#cutSplitLane").value="tracking";document.querySelector("#cutSplitLane").dispatchEvent(new Event("change"))');
 assert.equal(await page.evaluate('document.querySelector("#cutSplit").disabled'),false,'other lane can still be split alone');
 await page.evaluate('document.querySelector("#clearCut").click();document.querySelector("#regionLock").click();document.querySelector("#goTime").value=12;document.querySelector("#seekTime").click();document.querySelector("#ruler").focus()');
 await key('s','KeyS');await page.evaluate('document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'keyboard split saved');
 assert.equal(state.plan.tracking.length,1);assert.deepEqual(state.plan.stabilization.map(r=>[r.start_ms,r.end_ms]),[[0,6000],[6000,10000]]);
 assert.deepEqual(state.plan.stabilization[1].reference.keyframes.map(k=>k.frame),[0,5]);
 const splitSaved=structuredClone(state.plan.stabilization);
 const beforeSplitReload=await page.evaluate('performance.timeOrigin');
 await page.call('Page.reload');await until(()=>page.evaluate(`performance.timeOrigin!==${beforeSplitReload}&&document.querySelectorAll("#stabilizationLane .region-bar").length===2&&!document.querySelector("#apply").disabled`),'split survives reload');
 assert.deepEqual(state.plan.stabilization,splitSaved);
 await page.evaluate('document.querySelector("#stabilizationLane").scrollIntoView({block:"center"})');await wait(100);
 fs.writeFileSync('development/region-split-browser/independent-regions.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 // Pure detection splits retain both results on Apply and never queue inference.
 state.plan.tracking=[{...structuredClone(state.plan.tracking[0]),id:'retained-parent',name:'Saved detection',start_ms:0,end_ms:10000}];
 state.plan.stabilization=[];state.plan.selected_ids=['retained-parent'];state.plan.selection=[0,0];state.revision++;
 state.report={regions:[{id:'retained-parent',state:'complete',region:structuredClone(state.plan.tracking[0]),stabilization_regions:[]}]};
 renderedState={source_id:state.info.source_id,regions:{'retained-parent':state.report.regions[0]}};
 await page.evaluate('localStorage.clear()');await page.call('Page.reload');
 await until(()=>page.evaluate('document.querySelector("#regionName")?.value==="Saved detection"&&!document.querySelector("#apply").disabled'),'saved detection reopened');
 await page.evaluate('document.querySelector("#fitAll").click();document.querySelector(".timeline-panel").scrollIntoView({block:"center"})');await wait(100);
 await marker(4500);
 await page.evaluate('document.querySelector("#cutSplitLane").value="tracking";document.querySelector("#cutSplitLane").dispatchEvent(new Event("change"));document.querySelector("#cutSplit").click()');
 assert.deepEqual(await page.evaluate('[...document.querySelectorAll("#trackingLane .region-state")].map(e=>e.textContent)'),['split · apply to retain','split · apply to retain']);
 splitCapabilities=false;seenProcess=null;
 await page.evaluate('document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#error").textContent.includes("Restart ComfyUI")'),'old backend protects saved detection');
 assert.equal(state.plan.tracking.length,1,'unsupported backend must not save the split');
 splitCapabilities=true;retainSplitFixture=true;
 const splitChecks=capabilityReads;
 await page.evaluate('document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'retained split applied');
 assert.equal(capabilityReads,splitChecks+1,'Split and tracking feature checks share one response per save');
 assert.deepEqual(state.plan.tracking.map(r=>[r.start_ms,r.end_ms]),[[0,4500],[4500,10000]]);
 assert.deepEqual(await page.evaluate('[...document.querySelectorAll("#trackingLane .region-state")].map(e=>e.textContent)'),['complete','complete']);
 assert.equal(seenProcess,null,'a retained split does not queue a process job');
 fs.writeFileSync('development/region-split-browser/retained-detection.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 retainSplitFixture=false;delete state.retained_splits;renderedState=null;
 // Automatic proposals remain ordinary editable regions; the bridge gets a
 // one-shot option and review navigation includes failed inference as well.
 const automaticRegion={...structuredClone(state.plan.tracking[0]),id:'auto-test',name:'Scene 1',start_ms:0,end_ms:5000,enabled:true,locked:false,
  anchor:'pelvis',person:0,rois:[[0,0,.45,1],[.55,0,.45,1]],candidate_people:[0,1],additional_anchors:['mouth','left_hand','right_hand'],
  automatic:{version:1,suggest:true,people:[],review:[]}};
 const autoMask={id:'auto-mask',name:'Painted reference',start_ms:0,end_ms:5000,enabled:true,locked:false,agreement_pixels:12,max_step_pixels:48,
  reference:{crop_xywh:[0,0,state.info.width,state.info.height],points:[],keyframes:[],sections:[],transform_mode:'similarity',
   point_mask:{frame:0,spacing:8,limit:20,margin:6,model:'sam2.1_base_plus',strokes:[{erase:false,radius:20,points:[[50,50],[90,50]]}]}}};
 state.plan={...state.plan,tracking:[automaticRegion,{...structuredClone(automaticRegion),id:'auto-failed',name:'Scene 2',start_ms:5000,end_ms:10000}],stabilization:[autoMask],selected_ids:['auto-test'],selection:[0,0]};state.revision++;
 state.report={regions:[{id:'auto-failed',state:'error',error:'No usable anchor candidates'}]};
 await page.evaluate('localStorage.clear()');await page.call('Page.reload');
 await until(()=>page.evaluate('document.querySelector("#automaticSummary")?.textContent==="2 automatic scenes · 1 need review"'),'automatic review count');
 await page.evaluate('document.querySelector("#automaticTools").open=true;document.querySelector("#nextAutoReview").click()');
 assert.equal(await page.evaluate('document.querySelector("#regionName").value'),'Scene 2');
 assert.match(await page.evaluate('document.querySelector("#automaticRegionReview").textContent'),/No usable anchor/);
 await page.evaluate('document.querySelector("#anchor").value="mouth";document.querySelector("#anchor").dispatchEvent(new Event("change"))');
 assert.equal(await page.evaluate('document.querySelector("#automaticSuggestion").checked'),false,'manual anchor choice disables suggestion');
 await page.evaluate('document.querySelector("#processAutomatic").click()');
 await until(()=>seenProcess?.operation==='automatic','automatic request');
 assert.deepEqual(seenProcess.automatic_options,{method:'sam3d',people:'all',stabilization:'prepared_masks',vision_fallback:true});
 assert.equal(seenProcess.plan.stabilization[0].reference.transform_mode,'similarity');
 assert.deepEqual(seenProcess.plan.stabilization[0].reference.points,[],'painted-only setup can queue before points or propagation exist');
 assert.equal(seenProcess.plan.stabilization[0].reference.point_mask.strokes.length,1);
 assert.equal(seenProcess.plan.tracking[1].automatic.suggest,false);
 assert.deepEqual(new Set([seenProcess.plan.tracking[1].anchor,...seenProcess.plan.tracking[1].additional_anchors]),new Set(['mouth','pelvis','left_hand','right_hand']));
 await until(()=>page.evaluate('!document.querySelector("#processAutomatic").disabled'),'automatic completion');
 seenProcess=null;
 await page.evaluate('document.querySelector("#automaticVisionFallback").click();document.querySelector("#automaticStabilization").value="existing";document.querySelector("#processAutomatic").click()');
 await until(()=>seenProcess?.operation==='automatic','existing setup automatic request');
 assert.equal(seenProcess.automatic_options.stabilization,'existing');
 assert.equal(seenProcess.automatic_options.vision_fallback,false);
 assert.equal(await page.evaluate('localStorage.getItem("s3f-automatic-vision-fallback")'),'false');
 await until(()=>page.evaluate('!document.querySelector("#processAutomatic").disabled'),'existing setup completion');
 seenProcess=null;
 await page.evaluate('document.querySelector("#automaticMethod").value="cotracker";document.querySelector("#automaticMethod").dispatchEvent(new Event("change"));document.querySelector("#processAutomatic").click()');
 await until(()=>seenProcess?.operation==='automatic','CoTracker automatic request');
 assert.equal(seenProcess.automatic_options.method,'cotracker');
 assert.equal(await page.evaluate('document.querySelector("#automaticPeople").disabled'),true);
 await until(()=>page.evaluate('!document.querySelector("#processAutomatic").disabled'),'CoTracker automatic completion');
 automaticCapabilities=false;seenProcess=null;
 await page.evaluate('document.querySelector("#processAutomatic").click()');
 await until(()=>page.evaluate('document.querySelector("#error").textContent.includes("Restart")'),'automatic backend restart message');
 assert.equal(seenProcess,null,'old backend cannot queue an unsupported automatic pass');automaticCapabilities=true;
 console.log('Automatic UI: all people, manual anchor override, failed-scene navigation, saved region metadata and backend capability check passed');
 // A saved fractional boundary must not offer the previous scene's anchors.
 const fractionalCut=5000.333333333333;
 const previousScene={...structuredClone(automaticRegion),id:'scene27',name:'Scene 27',start_ms:0,end_ms:fractionalCut};
 const currentScene={...structuredClone(previousScene),id:'scene28',name:'Scene 28',start_ms:fractionalCut,end_ms:10000,additional_anchors:[]};
 const fractionalStable={...structuredClone(autoMask),id:'fractional-stable',start_ms:5000.333333,end_ms:10000,
  reference:{crop_xywh:[0,0,state.info.width,state.info.height],points:[[20,20],[30,20],[40,30]],sections:[]}};
 state.plan={...state.plan,tracking:[previousScene,currentScene],stabilization:[fractionalStable],selected_ids:[fractionalStable.id],selection:[6000,7000]};state.revision++;
 renderedState={source_id:state.info.source_id,stabilization:{[fractionalStable.id]:{region:structuredClone(fractionalStable),video_path:`/output/sam3d_funscript/processing/${session}/reference/${'a'.repeat(24)}/stabilized.mp4`}}};
 await page.evaluate('localStorage.clear()');await page.call('Page.reload');
 await until(()=>page.evaluate('document.querySelector("#regionName")?.value==="Painted reference"'),'fractional stabilization opened');
 await page.evaluate('document.querySelector("#anchorsStepTab").click()');
 assert.deepEqual(await page.evaluate('[...document.querySelectorAll("#stabilizedAnchorRegions button")].map(b=>b.textContent)'),['Scene 28 · pelvis']);
 await page.evaluate('document.querySelector("#addStabilizedAnchors").click()');
 assert.equal(await page.evaluate('document.querySelector("#regionName").value'),'Scene 28','configure selects this section instead of inheriting the previous anchors');
 assert.equal(await page.evaluate('document.querySelector("#error").textContent'),'');
 await page.evaluate('document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'fractional anchor configuration saved');
 assert.deepEqual(state.plan.tracking,[previousScene,currentScene],'neighbouring anchors and times remain unchanged');
 console.log('Fractional stabilization boundary: only Scene 28 is offered; configuration preserves both scenes and their anchors');

 // Missing scene cuts can be placed before making either adjacent region.
 state.plan={...state.plan,tracking:[{...structuredClone(previousScene),id:'manual-scene',name:'Unsplit shot',start_ms:0,end_ms:10000,locked:false}],stabilization:[],selected_ids:['manual-scene'],selection:[0,0]};
 state.scene_cuts=null;state.revision++;renderedState=null;
 await page.evaluate('localStorage.clear()');await page.call('Page.reload');
 await until(()=>page.evaluate('document.querySelector("#regionName")?.value==="Unsplit shot"&&!document.querySelector("#apply").disabled'),'manual cut fixture');
 await page.evaluate('document.querySelector("#regionName").value="Pending region name";document.querySelector("#regionName").dispatchEvent(new Event("change"));document.querySelector("#goTime").value=5;document.querySelector("#goTime").focus()');
 await key('Enter');await key('c','KeyC');
 await until(()=>state.scene_cuts?.times_ms?.includes(2500),'manual cut saved');
 await until(()=>page.evaluate('!document.querySelector("#addCut").disabled&&!document.querySelector("#cutActions").hidden'),'manual cut menu');
 assert.equal(cutEditRequests.at(-1).frame,5,'cut goes BEFORE displayed frame, without adding a frame');
 assert.equal(state.plan.tracking[0].name,'Unsplit shot','marker save does not apply the region draft');
 assert.equal(await page.evaluate('document.querySelector("#regionName").value'),'Pending region name','local draft survives marker response');
 assert.match(await page.evaluate('document.querySelector("#selectedCutLabel").textContent'),/Manual cut.*Frame 5/);
 const duplicateRequestCount=cutEditRequests.length;
 await key('c','KeyC');assert.equal(cutEditRequests.length,duplicateRequestCount,'adding an existing marker selects it');
 await page.evaluate('document.querySelector("#cutBefore").click();document.querySelector("#cutRegionLane").value="tracking";document.querySelector("#cutRegion").click()');
 await marker(2500);await page.evaluate('document.querySelector("#cutAfter").click();document.querySelector("#cutRegion").click();document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'adjacent sections saved');
 assert.deepEqual(state.plan.tracking.map(r=>[r.start_ms,r.end_ms]),[[0,2500],[2500,10000]],'both sections meet exactly at manual cut');
 const manualReload=await page.evaluate('performance.timeOrigin');await page.call('Page.reload');
 await until(()=>page.evaluate(`performance.timeOrigin!==${manualReload}&&document.querySelectorAll("#cutMarkers button").length===1&&!document.querySelector("#apply").disabled`),'manual cut survives reload');
 await marker(2500);await key('o','KeyO');
 assert.equal(await page.evaluate('document.querySelector("#selectionOut").value'),'5','cut Out excludes incoming frame');
 await key('ArrowRight');await key('o','KeyO');
 assert.equal(await page.evaluate('document.querySelector("#selectionOut").value'),'7','ordinary O includes displayed frame');
 await key('O','KeyO',8);
 assert.equal(await page.evaluate('document.querySelector("#selectionOut").value'),'6','Shift+O excludes displayed frame without a marker');
 // Another tab adding a cut refreshes markers without discarding our draft.
 await page.evaluate('document.querySelector("#regionName").value="Still editing";document.querySelector("#regionName").dispatchEvent(new Event("change"));document.querySelector("#goTime").value=10;document.querySelector("#goTime").focus()');
 await key('Enter');state.scene_cuts.times_ms.push(7500);await key('c','KeyC');
 await until(()=>page.evaluate('document.querySelector("#error").textContent.includes("Cut markers changed")'),'concurrent cut conflict');
 assert.equal(await page.evaluate('document.querySelector("#regionName").value'),'Still editing');
 assert.equal(await page.evaluate('document.querySelectorAll("#cutMarkers button").length'),2);
 await key('c','KeyC');await until(()=>state.scene_cuts.times_ms.includes(5000),'retry after refreshed markers');
 await until(()=>page.evaluate('!document.querySelector("#addCut").disabled'),'retry completed');
 const beforeRemoval=JSON.stringify(state.plan),beforeRemovalRevision=state.revision;
 await marker(2500);await page.evaluate('document.querySelector("#removeCut").click()');
 await until(()=>!state.scene_cuts.times_ms.includes(2500),'manual cut removed');
 assert.equal(JSON.stringify(state.plan),beforeRemoval);assert.equal(state.revision,beforeRemovalRevision);
 const editsBeforeTyping=cutEditRequests.length;
 await page.evaluate('document.querySelector("#regionName").focus()');await key('c','KeyC');
 assert.equal(cutEditRequests.length,editsBeforeTyping,'typing c does not add a marker');
 await page.call('Emulation.setDeviceMetricsOverride',{width:720,height:1120,deviceScaleFactor:1,mobile:false});await wait(100);
 await marker(5000);
 assert.ok(await page.evaluate('document.documentElement.scrollWidth<=innerWidth+1'),'manual cut controls fit narrow timeline');
 fs.mkdirSync('development/manual-cuts-browser',{recursive:true});
 fs.writeFileSync('development/manual-cuts-browser/cut-menu.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 console.log('Manual cuts: exact first frame, adjacent sections, independent draft save, persistence, duplicate handling, stale-marker retry, removal, typing, Shift+O and narrow layout passed');


 // Finish the prior draft before replacing this fixture's saved plan.
 await page.evaluate('document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'previous fixture saved');
 // Head orientation uses an independent area and angle workflow, without points or masks.
 state.plan={...state.plan,tracking:[{id:'tracking10',name:'Tracking 10',start_ms:4500,end_ms:6000,enabled:true,locked:false,anchor:'mouth',person:0,rois:[[0,0,1,1]],smoothing_ms:30,settings:{}}],stabilization:[{...structuredClone(stable),id:'head',name:'Rotating head',start_ms:2000,end_ms:4500,locked:false,reference:{crop_xywh:[0,0,180,320],points:[],sections:[],transform_mode:'similarity'}}],selected_ids:['head'],selection:[2000,4500]};
 state.revision++;renderedState=null;
 await page.call('Emulation.setDeviceMetricsOverride',{width:1450,height:1180,deviceScaleFactor:1,mobile:false});
 await page.evaluate('localStorage.clear()');await page.call('Page.reload');
 await until(()=>page.evaluate('document.querySelector("#regionName")?.value==="Rotating head"&&!document.querySelector("#apply").disabled'),'orientation fixture').catch(async error=>{console.error(await page.evaluate('({name:document.querySelector("#regionName")?.value,error:document.querySelector("#error")?.textContent,status:document.querySelector("#status")?.textContent,html:document.querySelector("#stabilizationLane")?.innerHTML})'),errors);throw error;});
 await page.evaluate('document.querySelector("#transformMode").value="orientation";document.querySelector("#transformMode").dispatchEvent(new Event("change"));document.querySelector("#orientationStart").click()');
 await until(()=>page.evaluate('document.querySelector("#source").readyState>=2&&!document.querySelector("#source").seeking&&document.querySelector("#goTime").value==="4"'),'head reference frame');
 assert.equal(await page.evaluate('document.querySelector("#orientationSetup").hidden'),false);
 assert.equal(await page.evaluate('document.querySelector("#maskStepTab").hidden'),true);
 assert.equal(await page.evaluate('document.querySelector("#trackStabilization").disabled'),true);
 async function headDrag(a,b){
  const r=await rect('#sourceCanvas'),s=Math.min(r.w/180,r.h/320),origin=[r.x+(r.w-180*s)/2,r.y+(r.h-320*s)/2];
  const xy=p=>({x:origin[0]+p[0]*s,y:origin[1]+p[1]*s});
  await page.call('Input.dispatchMouseEvent',{type:'mousePressed',...xy(a),button:'left',clickCount:1});
  await page.call('Input.dispatchMouseEvent',{type:'mouseMoved',...xy(b),buttons:1});
  await page.call('Input.dispatchMouseEvent',{type:'mouseReleased',...xy(b),button:'left',clickCount:1});
 }
 await page.evaluate('document.querySelector("#orientationTool").value="box";document.querySelector("#orientationTool").dispatchEvent(new Event("change"))');await wait(180);
 await headDrag([40,90],[140,220]);
 assert.equal(await page.evaluate('document.querySelector("#orientationTool").value'),'up');
 const expectedHeadAngle=Math.atan2(49,50)*180/Math.PI;
 await headDrag([70,190],[119,140]);
 assert.equal(await page.evaluate('document.querySelector("#orientationTool").value'),'review');
 assert.ok(Math.abs(Number(await page.evaluate('document.querySelector("#orientationAngle").value'))-expectedHeadAngle)<.1);
 assert.equal(await page.evaluate('document.querySelector("#trackStabilization").disabled'),false);
 await page.evaluate('document.querySelector("#orientationKeep").click();document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'head angle saved');
 const savedHead=structuredClone(state.plan.stabilization[0].reference.orientation);
 assert.equal(savedHead.keys.length,1);assert.equal(savedHead.keys[0].frame,0);assert.ok(Math.abs(savedHead.target_degrees-expectedHeadAngle)<.1);
 assert.deepEqual(state.plan.stabilization[0].reference.points,[]);
 const headReload=await page.evaluate('performance.timeOrigin');await page.call('Page.reload');
 await until(()=>page.evaluate(`performance.timeOrigin!==${headReload}&&document.querySelector('#orientationSetup')&&!document.querySelector('#orientationSetup').hidden&&!document.querySelector('#apply').disabled`),'head setup reload');
 await page.evaluate('document.querySelector("#orientationStart").click()');await wait(150);
 assert.equal(await page.evaluate('document.querySelectorAll("#orientationKeys option").length'),2);
 assert.equal(await page.evaluate('document.querySelector("#orientationAngle").validity.valid&&document.querySelector("#orientationTarget").validity.valid'),true,'Drawn fractional angles remain valid after reload');
 await clickRegion('tracking10');
 assert.equal(await page.evaluate('document.querySelector("#regionName").value'),'Tracking 10');
 assert.equal(await page.evaluate('document.querySelector("#orientationAngle").disabled&&document.querySelector("#orientationTarget").disabled'),true,'Previous stabilization fields do not validate on a tracking region');
 await page.evaluate('document.querySelector("#orientationAngle").setCustomValidity("Stale stabilization field");document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'tracking applies after orientation');
 assert.deepEqual(state.plan.stabilization[0].reference.orientation,savedHead,'Switching regions preserves exact drawn angles');
 const validRevision=state.revision;
 await page.evaluate('document.querySelector("#smoothing").value=10001;document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#error").textContent.includes("Tracking 10 · Smoothing")'),'invalid tracking setting names its field');
 assert.equal(state.revision,validRevision,'Invalid active input is not saved');
 assert.equal(await page.evaluate('document.activeElement.id'),'smoothing');
 await page.evaluate('document.querySelector("#smoothing").value=30;document.querySelector("#smoothing").dispatchEvent(new Event("change"));document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'corrected tracking input applies');
 await page.evaluate('document.querySelector("#stabilizationLane [data-id=head]").dispatchEvent(new KeyboardEvent("keydown",{key:"Enter",bubbles:true}))');
 assert.equal(await page.evaluate('document.querySelector("#smoothing").disabled'),true,'Hidden tracking settings are disabled on stabilization');
 assert.equal(await page.evaluate('document.querySelector("#orientationTarget").disabled'),false);
 // Capability failure keeps the editable plan in this tab until the backend restarts.
 orientationCapabilities=false;
 await page.evaluate('document.querySelector("#orientationTarget").value=0;document.querySelector("#orientationTarget").dispatchEvent(new Event("change"));document.querySelector("#trackStabilization").click()');
 await until(()=>page.evaluate('document.querySelector("#error").textContent.includes("Restart ComfyUI to enable head")'),'orientation backend guard');
 assert.ok(Math.abs(state.plan.stabilization[0].reference.orientation.target_degrees-expectedHeadAngle)<.1,'failed save preserves stored settings');
 orientationCapabilities=true;
 await page.evaluate('document.querySelector("#trackStabilization").click()');
 await until(()=>page.evaluate('document.querySelector("#progressText").textContent.includes("Tracking complete")'),'head tracking complete');
 assert.equal(seenProcess.operation,'stabilize');assert.equal(seenProcess.plan.stabilization[0].reference.transform_mode,'orientation');
 assert.equal(seenProcess.plan.stabilization[0].reference.orientation.target_degrees,0);
 await until(()=>page.evaluate('document.querySelector("#previewTitle").textContent==="Stabilized source"&&!document.querySelector("#source").seeking'),'head result preview');
 await page.evaluate('document.querySelector("#regionLock").click()');
 assert.equal(await page.evaluate('document.querySelector("#orientationAngle").disabled'),true);
 assert.equal(await page.evaluate('document.querySelector("#orientationTool").disabled'),true);
 await page.evaluate('document.querySelector("#regionLock").click();document.querySelector("#orientationStart").click()');await wait(180);
 await page.evaluate('document.querySelector("#orientationSetup").scrollIntoView({block:"center"})');
 fs.mkdirSync('development/orientation-browser',{recursive:true});
 fs.writeFileSync('development/orientation-browser/editor.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 await page.call('Emulation.setDeviceMetricsOverride',{width:720,height:1120,deviceScaleFactor:1,mobile:false});await wait(100);
 assert.ok(await page.evaluate('document.documentElement.scrollWidth<=innerWidth+1'),'orientation controls fit narrow timeline');
 console.log('Head orientation: fractional angles, save/reload, switching to Tracking 10, inactive validation, actionable invalid-field errors, backend guard, tracking, preview, lock and narrow layout passed');

 // Fractional cut replacement: a rounded frame edge must share the visual
 // row and exact saved boundary with its unchanged completed neighbours.
 {
 const leftEdge=19041.666666666668,rightEdge=23500;
 const makeRegion=(id,start,end)=>({id,name:id,start_ms:start,end_ms:end,enabled:true,locked:false,anchor:'pelvis',person:0,rois:[[0,0,1,1]],settings:{},smoothing_ms:30});
 const neighbours=[makeRegion('previous-scene',0,leftEdge),makeRegion('next-scene',rightEdge,29916.666666666668)];
 state={session,revision:state.revision+1,info:{source_id:'fractional',source:{path:'neutral-test.mp4'},start:'0',duration:'29.916666666666668',source_origin:'0',rate:'24',width:160,height:120,end_ms:29916.666666666668},
   plan:{version:1,source_id:'fractional',tracking:structuredClone(neighbours),stabilization:[],selection:[19041.666666,rightEdge],selected_ids:[],join_ms:200,gap_policy:'hold',chunk_seconds:30},
   report:{regions:neighbours.map(r=>({...r,state:'complete'})),warnings:[]},project:null};
 renderedState=null;
 await page.evaluate(`localStorage.removeItem('s3f-processing-timeline:${session}');location.reload()`);
 await until(()=>page.evaluate('document.querySelectorAll("#trackingLane .region-bar").length===2'),'fractional neighbours loaded');
 await page.evaluate('document.querySelector("#addTracking").click()');
 await until(()=>page.evaluate('document.querySelectorAll("#trackingLane .region-bar").length===3'),'replacement added');
 assert.equal(await page.evaluate('new Set([...document.querySelectorAll("#trackingLane .region-bar")].map(b=>b.style.top)).size'),1,'Replacement stays on the same row as both neighbouring scenes');
 await page.evaluate('document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'fractional replacement saved');
 assert.deepEqual(state.plan.tracking.slice(0,2),neighbours,'Completed neighbours remain unchanged');
 assert.deepEqual([state.plan.tracking.at(-1).start_ms,state.plan.tracking.at(-1).end_ms],[leftEdge,rightEdge]);
 // Reopening a draft made by the old UI also repairs just its new edge at Apply.
 const savedFractional=structuredClone(state.plan);state.plan={...savedFractional,tracking:structuredClone(neighbours)};state.revision++;
 const recovered=structuredClone(savedFractional);recovered.tracking.at(-1).start_ms=19041.666666;
 await page.evaluate('window.s3fEditorReady=false');
 const recoveredDraftScript=await page.call('Page.addScriptToEvaluateOnNewDocument',{source:`localStorage.setItem('s3f-processing-timeline:${session}',JSON.stringify(${JSON.stringify({revision:state.revision,base:state.plan,plan:recovered})}));`});
 await page.call('Page.reload');
 await until(()=>page.evaluate('window.s3fEditorReady&&document.querySelectorAll("#trackingLane .region-bar").length===3'),'rounded draft recovered');
 await page.call('Page.removeScriptToEvaluateOnNewDocument',{identifier:recoveredDraftScript.identifier});
 assert.equal(await page.evaluate('new Set([...document.querySelectorAll("#trackingLane .region-bar")].map(b=>b.style.top)).size'),1);
 await page.evaluate('document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'recovered replacement saves');
 assert.deepEqual(state.plan.tracking,savedFractional.tracking);
 await page.call('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await page.evaluate('document.querySelector("#trackingLane").scrollIntoView({block:"center"})');await wait(100);
 fs.mkdirSync('development/timeline-adjacent-regions',{recursive:true});
 fs.writeFileSync('development/timeline-adjacent-regions/adjacent.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 console.log('Fractional scene replacement and recovered draft: same display row, exact shared edges, existing completed regions unchanged');
 }

 {
 // Image tracking can be authored in the same region and survives Apply/reload.
 await clickRegion('previous-scene');
 await page.evaluate(`document.querySelector('#timelineUnit').value='frames';document.querySelector('#timelineUnit').dispatchEvent(new Event('change'));document.querySelector('#goTime').value=0;document.querySelector('#seekTime').click()`);
 await until(()=>page.evaluate('!document.querySelector("#source").seeking&&document.querySelector("#source").readyState>=2'),'image seed frame');
 await page.evaluate(`document.querySelector('#trackingMethod').value='image_motion';document.querySelector('#trackingMethod').dispatchEvent(new Event('change'))`);
 assert.equal(await page.evaluate('document.querySelector("#trackingSettings").hidden'),true);
 assert.equal(await page.evaluate('document.querySelector("#imageMotionSettings").hidden'),false);
 assert.equal(await page.evaluate('document.querySelector("#imageMotionGap").value'),'repeat');
 await page.evaluate(`document.querySelector('#imageMotionBackend').value='flow';document.querySelector('#imageMotionBackend').dispatchEvent(new Event('change'));document.querySelector('#imageMotionTool').value='target_region';document.querySelector('#imageMotionTool').dispatchEvent(new Event('change'));document.querySelector('#sourceCanvas').scrollIntoView({block:'center'})`);
 await wait(300);
 const mark=await page.evaluate(`(()=>{const r=document.querySelector('#sourceCanvas').getBoundingClientRect(),scale=Math.min(r.width/160,r.height/120),x=r.x+(r.width-160*scale)/2,y=r.y+(r.height-120*scale)/2;return {x:x+40*scale,y:y+30*scale,x2:x+85*scale,y2:y+80*scale}})()`);
 await page.call('Input.dispatchMouseEvent',{type:'mousePressed',x:mark.x,y:mark.y,button:'left',clickCount:1});
 await page.call('Input.dispatchMouseEvent',{type:'mouseMoved',x:mark.x2,y:mark.y2,button:'left',buttons:1});
 await page.call('Input.dispatchMouseEvent',{type:'mouseReleased',x:mark.x2,y:mark.y2,button:'left',clickCount:1});
 assert.match(await page.evaluate('document.querySelector("#imageMotionStatus").textContent'),/Marks at 0.000/);
 await page.evaluate('document.querySelector("#apply").click()');
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'image motion saved');
 const imageRegion=state.plan.tracking.find(r=>r.id==='previous-scene');
 assert.equal(imageRegion.method,'image_motion');assert.equal(imageRegion.image_motion.backend,'flow');
 imageRegion.image_motion.target.forEach((v,i)=>assert.ok(Math.abs(v-[40,30,45,50][i])<1));
 assert.equal(imageRegion.image_motion.seed_ms,0);
 assert.equal(imageRegion.image_motion.gap_mode,'repeat');
 assert.equal(imageRegion.image_motion.max_gap_ms,1500);
 await page.evaluate(`document.querySelector('#imageMotionGap').value='hold';document.querySelector('#imageMotionGap').dispatchEvent(new Event('change'))`);
 assert.equal(await page.evaluate('document.querySelector("#imageMotionMaxGap").disabled'),true);
 await page.evaluate(`document.querySelector('#imageMotionGap').value='repeat';document.querySelector('#imageMotionGap').dispatchEvent(new Event('change'));document.querySelector('#imageMotionMaxGap').value=900;document.querySelector('#imageMotionMaxGap').dispatchEvent(new Event('change'))`);
 // One-point direction and two-point distance share a direct marking flow.
 await page.evaluate(`document.querySelector('#imageMotionSignal').value='horizontal';document.querySelector('#imageMotionSignal').dispatchEvent(new Event('change'));document.querySelector('#imageMotionTarget').click()`);await wait(200);
 const point=await page.evaluate(`(()=>{const r=document.querySelector('#sourceCanvas').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()`);
 const markPoint=async(x,y)=>{await page.call('Input.dispatchMouseEvent',{type:'mousePressed',x,y,button:'left',clickCount:1});await page.call('Input.dispatchMouseEvent',{type:'mouseReleased',x,y,button:'left',clickCount:1});};
 await markPoint(point.x,point.y);
 assert.equal(await page.evaluate(`document.querySelector('#imageMotionTool').value`),'reference_point','target advances to reference placement');
 assert.equal(await page.evaluate(`document.querySelector('#imageMotionSignal').value`),'horizontal','one point keeps the chosen direction');
 await markPoint(point.x+20,point.y+20);
 assert.equal(await page.evaluate(`document.querySelector('#imageMotionTool').value`),'reference_point','reference placement stays ready for adjustment');
 assert.equal(await page.evaluate(`document.querySelector('#imageMotionSignal').value`),'distance','two points select distance');
 assert.equal(await page.evaluate(`document.querySelector('#imageMotionAutoEnabled').checked`),false,'manual points are preserved during processing');
 await page.evaluate(`document.querySelector('#imageMotionClearReference').click()`);
 assert.equal(await page.evaluate(`document.querySelector('#imageMotionSignal').value`),'horizontal','removing reference restores one-point direction');
 await page.evaluate(`document.querySelector('#undo').click();document.querySelector('#undo').click();document.querySelector('#undo').click();document.querySelector('#undo').click()`);
 // Changing measurements must keep the marks and original reference time.
 await page.evaluate(`document.querySelector('#imageMotionSignal').value='rotation';document.querySelector('#imageMotionSignal').dispatchEvent(new Event('change'));document.querySelector('#apply').click()`);
 await until(()=>page.evaluate('document.querySelector("#apply").textContent.includes("Applied")'),'image measurement saved');
 assert.deepEqual(state.plan.tracking.find(r=>r.id==='previous-scene').image_motion.target,imageRegion.image_motion.target);
 assert.equal(state.plan.tracking.find(r=>r.id==='previous-scene').image_motion.max_gap_ms,900);
 // Automatic placement is a queued, undoable proposal, with no motion processing.
 const reportBefore=structuredClone(state.report),marksBefore=structuredClone(state.plan.tracking.find(r=>r.id==='previous-scene').image_motion);
 imageTargetCapabilities=false;
 await page.evaluate(`document.querySelector('#imageMotionAuto').click()`);
 await until(()=>page.evaluate(`document.querySelector('#error').textContent.includes('Restart ComfyUI')`),'target capability guard');
 imageTargetCapabilities=true;
 await page.evaluate(`document.querySelector('#imageMotionAutoKind').value='hand';document.querySelector('#imageMotionAuto').click()`);
 await until(()=>page.evaluate(`document.querySelector('#imageMotionAutoStatus').textContent.includes('Suggested hand')`),'target suggestion');
 assert.equal(seenProcess.operation,'auto_target');assert.equal(seenProcess.image_target.target,'hand');
 assert.deepEqual(state.report,reportBefore,'Point placement does not replace motion results');
 await page.evaluate(`document.querySelector('#apply').click()`);
 await until(()=>page.evaluate(`document.querySelector('#apply').textContent.includes('Applied')`),'suggested points saved');
 assert.deepEqual(state.plan.tracking.find(r=>r.id==='previous-scene').image_motion.target,[50,60]);
 assert.equal(state.plan.tracking.find(r=>r.id==='previous-scene').image_motion.signal,'auto');
 await page.evaluate(`document.querySelector('#undo').click();document.querySelector('#apply').click()`);
 await until(()=>page.evaluate(`document.querySelector('#apply').textContent.includes('Applied')`),'target undo');
 assert.deepEqual(state.plan.tracking.find(r=>r.id==='previous-scene').image_motion,marksBefore);
 imageTargetMode='missing';
 await page.evaluate(`document.querySelector('#imageMotionAuto').click()`);
 await until(()=>page.evaluate(`document.querySelector('#imageMotionAutoStatus').textContent.includes('No reliable target')`),'hidden target preserves marks');
 assert.deepEqual(state.plan.tracking.find(r=>r.id==='previous-scene').image_motion,marksBefore);
 imageTargetMode='invalid';
 await page.evaluate(`document.querySelector('#imageMotionAuto').click()`);
 await until(()=>page.evaluate(`document.querySelector('#error').textContent.includes('outside the source image')`),'invalid coordinates rejected');
 assert.deepEqual(state.plan.tracking.find(r=>r.id==='previous-scene').image_motion,marksBefore);
 console.log('Image motion: authoring, queued target proposals, undo, uncertain detections, and invalid coordinates');
 }
 // Saved defaults, target override and one-click processing.
 imageTargetMode='valid';
 await page.evaluate(`document.querySelector('#imageMotionAutoEnabled').checked=true;document.querySelector('#imageMotionAutoEnabled').dispatchEvent(new Event('change'));document.querySelector('#imageMotionAutoKind').value='penis_base';document.querySelector('#imageMotionAutoKind').dispatchEvent(new Event('change'));document.querySelector('#trackingDefault').click();document.querySelector('#processAll').click()`);
 await until(()=>seenProcess?.operation==='all','one-click processing with automatic placement');
 assert.equal(seenProcess.plan.tracking.find(r=>r.id==='previous-scene').image_motion.auto_target,true);
 assert.equal(seenProcess.plan.tracking.find(r=>r.id==='previous-scene').image_motion.target_kind,'penis_base');
 assert.equal(await page.evaluate(`localStorage.getItem('s3f-tracking-default')`),'cotracker');
 await until(()=>page.evaluate(`!document.querySelector('#processAll').disabled`),'processing complete');
 const beforeDefaultReload=await page.evaluate('performance.timeOrigin');
 await page.call('Page.reload');await until(()=>page.evaluate(`performance.timeOrigin!==${beforeDefaultReload}&&window.s3fEditorReady&&!document.querySelector('main').inert`),'remembered settings reload');
 await clickRegion('previous-scene');
 assert.equal(await page.evaluate(`document.querySelector('#imageMotionAutoKind').value`),'penis_base');
 assert.equal(await page.evaluate(`document.querySelector('#imageMotionAutoEnabled').checked`),true);
 assert.equal(await page.evaluate(`document.querySelector('#trackingDefault').getAttribute('aria-pressed')`),'true',JSON.stringify(await page.evaluate(`({method:document.querySelector('#trackingMethod').value,name:document.querySelector('#regionName').value,stored:localStorage.getItem('s3f-tracking-default')})`)));
 assert.equal(await page.evaluate(`document.querySelector('#automaticMethod').value`),'cotracker');
 // A fresh untouched full-video region adopts the default; saved clips did not.
 state.revision=1;state.report=null;state.project=null;state.project_path=null;state.editor_only=true;
 state.plan.tracking=[{id:'tracking_0',name:'Full video',start_ms:Number(state.info.start)*1000,end_ms:state.info.end_ms,enabled:true,locked:false,method:'sam3d',anchor:'pelvis',person:0,rois:[[0,0,1,1]],smoothing_ms:30,settings:{}}];
 state.plan.stabilization=[];state.plan.selected_ids=[];state.plan.selection=[state.plan.tracking[0].start_ms,state.plan.tracking[0].start_ms];
 const beforeFreshReload=await page.evaluate('performance.timeOrigin');
 await page.evaluate(`localStorage.removeItem('s3f-processing-timeline:${session}')`);await page.call('Page.reload');
 await until(()=>page.evaluate(`performance.timeOrigin!==${beforeFreshReload}&&window.s3fEditorReady&&!document.querySelector('main').inert`),'fresh clip default');await clickRegion('tracking_0');
 assert.equal(await page.evaluate(`document.querySelector('#trackingMethod').value`),'image_motion');
 assert.equal(await page.evaluate(`document.querySelector('#imageMotionAutoEnabled').checked`),true);
 await page.call('Emulation.setDeviceMetricsOverride',{width:1100,height:1000,deviceScaleFactor:1,mobile:false});
 await page.evaluate(`document.querySelector('#imageMotionManual').open=false;document.querySelector('#regionSettingsPane').scrollTop=0;document.querySelector('.inspector').scrollIntoView({block:'start'})`);await wait(100);
 fs.mkdirSync('/tmp/s3f-compact-timeline',{recursive:true});
 fs.writeFileSync('/tmp/s3f-compact-timeline/manual-final.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 console.log('Inspector geometry',await page.evaluate(`(()=>{const p=document.querySelector('#regionSettingsPane'),r=p.getBoundingClientRect();return {pane:[p.clientWidth,p.scrollWidth],overflow:[...p.querySelectorAll('*')].filter(e=>e.getBoundingClientRect().width&&e.getBoundingClientRect().right>r.left+p.clientWidth).map(e=>[e.id,e.className,e.getBoundingClientRect().right-r.left])}})()`));
 assert.equal(await page.evaluate(`document.querySelector('#regionSettingsPane').scrollWidth<=document.querySelector('#regionSettingsPane').clientWidth`),true,'Region controls fit the panel');
 fs.mkdirSync('/tmp/s3f-region-settings-browser',{recursive:true});
 fs.writeFileSync('/tmp/s3f-region-settings-browser/menu.png',Buffer.from((await page.call('Page.captureScreenshot')).data,'base64'));
 await page.call('Emulation.setDeviceMetricsOverride',{width:390,height:950,deviceScaleFactor:1,mobile:false});await wait(100);
 assert.equal(await page.evaluate(`document.documentElement.scrollWidth<=innerWidth`),true,'Narrow view has no horizontal overflow');
 await page.evaluate(`document.querySelector('#trackingMethod').value='sam3d';document.querySelector('#trackingMethod').dispatchEvent(new Event('change'));document.querySelector('#trackingDefault').click();document.querySelector('#remove').click();document.querySelector('#addTracking').click()`);
 assert.equal(await page.evaluate(`document.querySelector('#trackingMethod').value`),'sam3d');
 assert.equal(await page.evaluate(`localStorage.getItem('s3f-tracking-default')`),'sam3d');
 console.log('Region settings: remembered SAM3D/CoTracker defaults, fresh clips, saved overrides, automatic processing and responsive layout');
 assert.equal(errors.length,0,JSON.stringify(errors));
 console.log(JSON.stringify({checks:['cut-menu split of both lanes, reference and mask preservation, independent right-side edits, atomic Undo, lock protection, S shortcut and reload','tracking-only action without pose regions','progress and cancel beside Track region','automatic stabilized preview','reference-only processing preserves motion and selection','tracking action lock protection and backend capability check','compact desktop and narrow stabilization controls','multiple reference keyframes in both editors','offline mode saved per region','reference navigation before first tracking','numbered point identities and keyframe removal/undo','neutral source playback','hour timeline zoom','apply feedback and parent ack','tracking regions and anchors','locks','overlap rejection','first-frame point picking','start edits clear stale points','undo','seek without accidental move','explicit resize and split','isolate selection into independent region','shift-drag selection','selected processing and result link','stale edit rejection','older draft recovered after reload','trimmed original-clock navigation','narrow layout','hard-cut scan preserves regions','cut navigation and shot selection','snapped guide seeking','subtle guides can be hidden','portrait aspect and full-frame filmstrip','wide and centered layouts','draggable preview columns and heights','thumbnail/lane/overview sizing','keyboard divider resize','layout persistence without plan edits','full-screen entry and exit','fit video/reset layout','old workflow bridge recovery message','source frame ruler default','exact frame go-to and stepping','keyboard In/Out without dragging','last frame selection with exclusive Out','frame snapping during ruler scrubbing','frame selections saved as original timestamps','typing does not trigger transport','clickable cut markers and keyboard boundary marks','Shift-click cut range in both directions','before/after and double-click shot selection','make tracking zone preserves anchors','locked region rejects cut split','make independent stabilization zone','Escape, hidden guides and refreshed scan clear cut selection','cut action panel fits narrow views','tools beside preview without pushing filmstrip','narrow tools below timeline','detailed anchor search and short main list','detailed extra tracks survive general toggles','detailed anchors save reload and lock','frame steps hold image until latest decoded frame','saved stabilized clip discovery without rerun','original/stabilized frame-aligned switching and stepping','point edits use original frame','stale render labeling','playback leaves stabilization at its end','held-frame counts and warnings','gap navigation and tracked-point overlay'],apiRequests,errors},null,2));
}finally{for(const socket of sockets)socket.close();chrome.kill('SIGTERM');server.closeAllConnections();await new Promise(r=>server.close(r));fs.rmSync(temporary,{recursive:true,force:true});}
