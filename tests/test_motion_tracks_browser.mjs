// Offset source edges, shared cut guides and collapsible tracks: neutral data,
// a disposable server/browser, and real offline export/reopen.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import http from 'node:http';
import {spawn,spawnSync} from 'node:child_process';
import {copyTrackToMain,trackProject,initializeTimeline} from '../assets/timeline.mjs';
import {evaluate as curveValue,fitComponentAxis,rebuildAxis,clampActions} from '../assets/curve.mjs';
import {normalizeStrokes} from '../assets/curve-edit.mjs';

const root=path.resolve('.'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'s3f-motion-tracks-'));
const output=path.resolve(process.argv[2]||'development/motion-tracks-browser');fs.mkdirSync(output,{recursive:true});
const python=process.env.S3F_TEST_PYTHON||'/media/p5/miniforge3/envs/13_env_py313/bin/python';
const generated=spawnSync(python,['-c',String.raw`
import json, sys
from copy import deepcopy
from pathlib import Path
sys.path.insert(0, 'tests')
from test_core import fixture
from sam3d_funscript.core import build_project
from sam3d_funscript.timeline import combine_projects
from sam3d_funscript.standalone import standalone_html
projects={}
for i,(start,end,anchor) in enumerate([(36145.833333,46125,'mouth'),(19041.666666,24729.166666,'left_wrist')]):
    sequence=fixture(72)
    sequence.times_ms=sequence.times_ms/2000*(end-start)+start
    sequence.metadata['duration_ms']=end+1000/48
    sequence.metadata['source']['path']='neutral-fixture.mp4'
    projects[f'project_{i}']=build_project(sequence,{'target_anchor':anchor})
project=combine_projects(projects)
track=project['timeline']['tracks'][0]
track['script']['actions']=[{'at':0,'pos':10}]+[{'at':36146+i*100,'pos':10+i*2} for i in range(11)]+[{'at':t,'pos':p} for t,p in [(38146,40),(38244,50),(38348,60),(38446,70),(38544,80),(38646,90),(38746,90),(38846,90),(39046,70),(39900,60),(40000,50),(40001,40),(42000,20),(46146,10)]]
track['edited']=True
project['metadata']['duration_ms']=60000
for script in project['scripts'].values(): script['actions'].append({'at':60000,'pos':50})
project['timeline'].update(active='track_0',selection_track='track_0',selection_lane='track_0',selection=[36411,46165])
target=Path(sys.argv[1]);(target/'project.json').write_text(json.dumps(project))
(target/'standalone.html').write_text(standalone_html())
from test_image_motion import fixture as image_fixture, region as image_region
from sam3d_funscript.reference import source_info
from sam3d_funscript.processing_timeline import run_timeline
video=target/'image.mkv';image_fixture(video);info=source_info(video)
image,_=run_timeline(info,{'tracking':[image_region(info)]},target/'image-cache','no-model')
(target/'image-project.json').write_text(json.dumps(image))
r=image_region(info)
split,_=run_timeline(info,{'tracking':[{**r,'end_ms':1480},{**r,'id':'right','start_ms':1480}]},target/'split-image-cache','no-model')
for source in split['timeline']['sources']:source['data']['metadata']['duration_ms']=3000  # Older extraction metadata.
(target/'split-image-project.json').write_text(json.dumps(split))
import numpy as np
from sam3d_funscript.image_motion import motion_project
times=np.arange(0,12000,10.)
seeds=np.array([[120.,120.],[220.,90.]])
tracks=np.tile(seeds,(len(times),1,1));tracks[:,0,1]-=35*np.sin(times/900*2*np.pi)
visible=np.ones(tracks.shape[:2],bool);visible[(times>=10800)&(times<11600),0]=False
gap_region=image_region(info);gap_region.update(end_ms=12000,smoothing_ms=0)
gap_region['image_motion'].update(signal='vertical',gap_mode='hold')
gap=motion_project(dict(times_ms=times,seeds=seeds,tracks=tracks,target_count=1,visible=visible,seconds=0),gap_region,info,[[0,12000]])
(target/'gap-project.json').write_text(json.dumps(combine_projects({'project_0':gap})))

`,temp],{cwd:root,encoding:'utf8'});assert.equal(generated.status,0,generated.stderr);
const editorId='a'.repeat(32),timelineId='b'.repeat(32);
let draft={revision:1,output:'fixture',project:JSON.parse(fs.readFileSync(temp+'/project.json'))};
let timeline={session:timelineId,editor_session:editorId,project:'fixture',info:{source_id:'neutral',source:draft.project.metadata.source},
    scene_cuts:{source_id:'neutral',times_ms:[5000,35000,40000.25,45000,50000]}};
let cutRequests=0;
let beforeSave;
const neutralVideo=temp+'/neutral.mp4';const encoded=spawnSync('ffmpeg',['-v','error','-f','lavfi','-i','testsrc2=size=160x120:rate=24','-t','60','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p','-movflags','+faststart',neutralVideo]);assert.equal(encoded.status,0,encoded.stderr.toString());
const mime={'.html':'text/html','.js':'text/javascript','.mjs':'text/javascript','.css':'text/css'};
const server=http.createServer(async(req,res)=>{
    const url=new URL(req.url,'http://localhost');res.setHeader('Cache-Control','no-store');
    if(url.pathname===`/sam3d_funscript/editors/${editorId}`){
        if(req.method==='POST'){
            let body='';for await(const chunk of req)body+=chunk;const data=JSON.parse(body);
            beforeSave?.(data);
            if(data.revision!==draft.revision){res.statusCode=409;res.end('Another editor or rerun updated this session.');return;}
            draft={...draft,revision:draft.revision+1,project:data.project};
        }
        res.setHeader('Content-Type','application/json');res.end(JSON.stringify(draft));return;
    }
    if(url.pathname===`/sam3d_funscript/timelines/${timelineId}`){cutRequests++;res.setHeader('Content-Type','application/json');res.end(JSON.stringify(timeline));return;}
    // A stale unversioned helper cannot supply the new exports. The import map
    // must select the matching version, including after an ordinary reload.
    if(url.pathname.endsWith('/timeline.mjs')&&!url.searchParams.has('v')){res.setHeader('Content-Type','text/javascript');res.end('export const obsoleteTimeline = true;');return;}
    if(url.pathname==='/neutral.mp4'){res.setHeader('Content-Type','video/mp4');res.end(fs.readFileSync(neutralVideo));return;}
    let file;
    if(url.pathname.endsWith('/viewer-standalone.html'))file=temp+'/standalone.html';
    else if(url.pathname==='/offline.html')file=temp+'/offline.html';
    else if(url.pathname.startsWith('/sam3d_funscript/assets/'))file=path.join(root,'assets',url.pathname.split('/assets/')[1]);
    if(!file||!fs.existsSync(file)){res.statusCode=404;res.end();return;}
    res.setHeader('Content-Type',mime[path.extname(file)]||'text/plain');res.end(fs.readFileSync(file));
});
await new Promise(r=>server.listen(0,'127.0.0.1',r));const base=`http://127.0.0.1:${server.address().port}`;
const profile=temp+'/chrome',chrome=spawn('/opt/google/chrome/chrome',['--headless','--no-sandbox','--disable-dev-shm-usage','--disable-gpu','--no-first-run','--no-default-browser-check','--remote-debugging-port=0',`--user-data-dir=${profile}`,'about:blank'],{stdio:'ignore'});
const pause=ms=>new Promise(r=>setTimeout(r,ms));
async function until(fn,label){for(let i=0;i<200;i++){if(await fn())return;await pause(50);}throw new Error('Timed out: '+label);}
function unzip(file){
    const buffer=fs.readFileSync(file),files={};let offset=0;
    while(buffer.readUInt32LE(offset)===0x04034b50){
        assert.equal(buffer.readUInt16LE(offset+8),0);const size=buffer.readUInt32LE(offset+18),n=buffer.readUInt16LE(offset+26),extra=buffer.readUInt16LE(offset+28);
        const name=buffer.toString('utf8',offset+30,offset+30+n),start=offset+30+n+extra;
        files[name]=buffer.toString('utf8',start,start+size);offset=start+size;
    }return files;
}
let ws;const errors=[],checks=[];
try{
    let port;await until(()=>{try{port=fs.readFileSync(profile+'/DevToolsActivePort','utf8').split('\n')[0];return port;}catch{return false;}},'Chrome startup');
    const target=(await(await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(t=>t.type==='page');
    ws=new WebSocket(target.webSocketDebuggerUrl);await new Promise(r=>ws.addEventListener('open',r,{once:true}));
    let next=0;const pending=new Map();
    ws.addEventListener('message',e=>{const m=JSON.parse(e.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);m.error?p.reject(m.error):p.resolve(m.result);}else if(m.method==='Runtime.exceptionThrown')errors.push(m.params.exceptionDetails);else if(m.method==='Page.javascriptDialogOpening')call('Page.handleJavaScriptDialog',{accept:true});});
    const call=(method,params={})=>new Promise((resolve,reject)=>{const id=++next;pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}));});
    const evaluate=async expression=>{const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true,userGesture:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
    const click=selector=>evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`);
    const select=(selector,value)=>evaluate(`document.querySelector(${JSON.stringify(selector)}).value=${JSON.stringify(value)};document.querySelector(${JSON.stringify(selector)}).dispatchEvent(new Event('change'))`);
    const flush=()=>evaluate('window.s3fFlush()');
    const lane='#tracks .track:first-child';
    const range=()=>evaluate('[...document.querySelectorAll("#selectionStart,#selectionEnd")].map(el=>Number(el.value)*1000)');
    const pageURL=`${base}/sam3d_funscript/assets/viewer.html?session=${editorId}&timeline=${timelineId}`;
    await call('Runtime.enable');await call('Page.enable');await call('Emulation.setDeviceMetricsOverride',{width:1500,height:1250,deviceScaleFactor:1,mobile:false});
    await call('Page.navigate',{url:pageURL});
    await until(()=>evaluate('document.querySelectorAll("#tracks .track").length===2'),'project');
    assert.equal(await evaluate('document.querySelector("#sourceLayout").value'),'sections');
    await select('#zoom','0');
    await evaluate('document.querySelector("#sectionCurve").scrollIntoView({block:"center"})');
    await until(()=>evaluate('document.querySelector("#sceneCutCount").textContent==="5 cuts"'),'compact saved cuts');
    await evaluate(`(()=>{const c=document.querySelector('#sectionCurve'),r=c.getBoundingClientRect();c.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,button:0,clientX:r.left+42+40000.25/60000*(r.width-54),clientY:r.top+5}));})()`);
    assert.equal(await evaluate('document.querySelector("#sceneCutActions").hidden'),false);
    await click('#sceneCutAfter');assert.deepEqual(await range(),[40000,45000]);await click('#sceneCutClose');
    assert.equal(await evaluate('[...document.querySelectorAll("#tracks canvas")].filter(e=>e.getBoundingClientRect().height>0).length'),0);
    assert.equal(await evaluate('document.querySelectorAll(".section-block").length'),2);
    await until(()=>evaluate('document.querySelector("#sceneCutCount").textContent==="5 cuts"'),'section cut guides');await flush();
    const compactBefore=structuredClone(draft.project);
    await click('.section-block[data-track="track_1"]');assert.deepEqual(await range(),[19042,24750]);
    const fitBefore=structuredClone(draft.project);
    const fitTrack=fitBefore.timeline.tracks.find(t=>t.id==='track_1'),fitData=trackProject(fitBefore,fitTrack);
    fitData.config.axis_settings.L0=fitComponentAxis(fitData,'L0',2);
    const expectedFit=rebuildAxis(fitData,'L0');
    await select('#component','2');
    assert.equal(await evaluate('document.querySelector("#autoFit").textContent'),'Fit selected component');
    assert.equal(await evaluate('document.querySelector("#calibration").disabled'),true);
    await click('#autoFit');await flush();
    const fittedTrack=draft.project.timeline.tracks.find(t=>t.id==='track_1');
    assert.deepEqual(fittedTrack.settings,fitData.config.axis_settings.L0);
    assert.deepEqual(fittedTrack.script,expectedFit);
    assert.equal(await evaluate('document.querySelector("#component").value'),'2');
    assert.deepEqual(draft.project.scripts,fitBefore.scripts,'component fit leaves Main unchanged');
    assert.deepEqual(draft.project.timeline.tracks[0],fitBefore.timeline.tracks[0]);
    await click('#undo');await flush();
    assert.deepEqual(draft.project.timeline.tracks,fitBefore.timeline.tracks,'Undo restores the source curve and calibration');
    checks.push('Explicit component fitting preserves direction, updates only the chosen source, saves and undoes correctly');
    assert.equal(await evaluate('document.querySelector("#tracks .section-current").dataset.track'),'track_1');
    await click('#nextSection');assert.deepEqual(await range(),[36146,46146]);
    await click('#addTrack');await flush();
    const alternate=draft.project.timeline.active;
    await select('#tracks .section-current .track-axis','L1');await flush();
    assert.equal(await evaluate('document.querySelectorAll(".section-block").length'),2,'overlapping sources share a block');
    assert.equal(await evaluate('document.querySelector("#sectionAlternatives").hidden'),false);
    assert.equal(await evaluate('document.querySelectorAll("#sectionAnchor option").length'),2);
    await select('#sectionAnchor','track_0');await flush();
    assert.deepEqual(draft.project.timeline.tracks[0],compactBefore.timeline.tracks[0],'anchor switching is presentation only');
    assert.deepEqual(draft.project.scripts,compactBefore.scripts,'anchor switching cannot change the main output');
    await click('#tracks .section-current .copy-selection');await flush();
    const compactExpected=structuredClone(compactBefore);
    copyTrackToMain(compactExpected,compactExpected.timeline.tracks[0],{start:36146,end:46146,blendMs:200});
    assert.deepEqual(draft.project.scripts,compactExpected.scripts,'compact controls retain all-axis copying');
    await click('#undo');await flush();assert.deepEqual(draft.project.scripts,compactBefore.scripts);
    await click('#collapseSections');assert.equal(await evaluate('document.querySelector("#sectionCurve").getBoundingClientRect().height'),0);
    assert.ok(await evaluate('[...document.querySelectorAll(".section-block")].every(b=>b.getBoundingClientRect().width>1)'),'collapsed blocks remain selectable');
    await click('#collapseSections');
    await select('#sectionAnchor',alternate);await click('#tracks .section-current .remove-track');
    await select('#sectionTrack','track_0');await flush();
    assert.deepEqual(draft.project.timeline.tracks,compactBefore.timeline.tracks);
    const sectionEvent=(type,at,pos=50,extra={})=>evaluate(`(()=>{const c=document.querySelector('#sectionCurve'),r=c.getBoundingClientRect(),v=document.querySelector('#viewRange').dataset;const x=r.left+42+(${at}-Number(v.start))/(Number(v.end)-Number(v.start))*(r.width-54),y=r.top+r.height-25-${pos}/100*(r.height-40);c.dispatchEvent(new ${type==='dblclick'?'MouseEvent':'PointerEvent'}(${JSON.stringify(type)},{bubbles:true,clientX:x,clientY:y,button:0,...${JSON.stringify(extra)}}));})()`);
    await sectionEvent('pointerdown',20000);await sectionEvent('pointerup',20000);await flush();
    assert.equal(draft.project.timeline.active,'track_1','click resolves the block under the pointer');
    await sectionEvent('pointerdown',21000,50,{shiftKey:true});await sectionEvent('pointermove',33000,50,{shiftKey:true});await sectionEvent('pointerup',33000);
    assert.deepEqual(await range(),[21000,24750],'selection stops at the source boundary across a gap');
    await click('#editPoints');await click('#tracks .section-current .track-lock');await flush();
    const compactLocked=structuredClone(draft.project.timeline.tracks);
    await sectionEvent('dblclick',22555,67);await flush();assert.deepEqual(draft.project.timeline.tracks,compactLocked);
    await click('#tracks .section-current .track-lock');
    await sectionEvent('dblclick',38055,67);await flush();
    assert.equal(draft.project.timeline.active,'track_0');
    const newPoints=draft.project.timeline.tracks[0].script.actions.filter(p=>!compactBefore.timeline.tracks[0].script.actions.some(q=>q.at===p.at));
    assert.equal(newPoints.length,1);
    const pixelMs=await evaluate('60000/(document.querySelector("#sectionCurve").getBoundingClientRect().width-54)');
    assert.ok(Math.abs(newPoints[0].at-38055)<=pixelMs&&newPoints[0].pos===67,'mouse coordinates insert within one screen pixel of the requested time');
    assert.deepEqual(draft.project.timeline.tracks[1].script,compactBefore.timeline.tracks[1].script,'point edits affect only the clicked block');
    await click('#undo');await click('#editPoints');await flush();
    assert.deepEqual(draft.project.timeline.tracks[0],compactBefore.timeline.tracks[0]);
    await select('#sectionTrack','track_0');await select('#zoom','4000');await click('#previousSection');
    assert.ok(await evaluate('document.querySelector("#viewRange").dataset.start<=19042'),'offscreen selection pans into view');
    await select('#zoom','0');await select('#sectionTrack','track_0');
    assert.equal(await evaluate('document.querySelector("#curve").getBoundingClientRect().width===document.querySelector("#sectionCurve").getBoundingClientRect().width'),true,'main and source share the same horizontal scale');
    await flush();await call('Page.navigate',{url:pageURL});await until(()=>evaluate('document.querySelectorAll(".section-block").length===2'),'compact reopen');
    assert.equal(await evaluate('document.querySelector("#sourceLayout").value'),'sections');
    await evaluate('document.querySelector(".source-head").scrollIntoView({block:"start"})');
    fs.writeFileSync(output+'/section-blocks.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await call('Emulation.setDeviceMetricsOverride',{width:560,height:1100,deviceScaleFactor:1,mobile:false});await pause(100);
    assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'),true,'section controls fit narrow layouts');
    await evaluate('document.querySelector(".source-head").scrollIntoView({block:"start"})');
    fs.writeFileSync(output+'/section-blocks-narrow.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await call('Emulation.setDeviceMetricsOverride',{width:1500,height:1250,deviceScaleFactor:1,mobile:false});
    await select('#sourceLayout','rows');
    // Reset the initial out-of-source range used by the existing row regression.
    await click('#selectMain');await select('#selectionStart','36.411');await select('#selectionEnd','46.165');await click(lane+' .track-select');
    checks.push('Compact sections: one curve row, exact ranges, alternate anchors, six-axis copy, click/Shift-drag/point editing, locks and Undo, aligned rulers, offscreen navigation, collapse, reopen and narrow layout');
    assert.equal(await evaluate(`document.querySelector('${lane} .copy-selection').disabled`),true);
    await click(lane+' .select-track-range');assert.deepEqual(await range(),[36146,46146]);
    await select('#selectionStart','36.411');await select('#selectionEnd','46.165');
    assert.deepEqual(await range(),[36411,46146]);assert.equal(await evaluate(`document.querySelector('${lane} .copy-selection').disabled`),false);
    await until(()=>evaluate('document.querySelector("#sceneCutCount").textContent==="5 cuts"'),'linked cut scan');await flush();
    const dense=structuredClone(draft.project),denseActions=dense.timeline.tracks[0].script.actions;
    await evaluate('document.querySelector("#reductionPanel").open=true');await select('#reductionScope','whole');
    await click('#previewReduction');await flush();assert.deepEqual(draft.project,dense,'preview is non-destructive');
    assert.match(await evaluate('document.querySelector("#reductionStatus").textContent'),/exactly the same linear curve/);
    assert.equal(await evaluate('document.querySelector("#applyReduction").disabled'),false);
    await click('#cancelReduction');await flush();assert.deepEqual(draft.project,dense);
    await click('#previewReduction');await select('#reductionScope','selection');
    assert.equal(await evaluate('document.querySelector("#applyReduction").disabled'),true,'scope changes invalidate preview');
    await select('#reductionScope','whole');await click('#previewReduction');await click(lane+' .track-lock');
    assert.equal(await evaluate('document.querySelector("#applyReduction").disabled'),true,'lock blocks applying a preview');
    await click(lane+' .track-lock');await click('#previewReduction');await click('#applyReduction');await flush();
    const exact=draft.project.timeline.tracks[0].script.actions;
    assert.ok(exact.length<denseActions.length);
    for(const p of denseActions)assert.ok(Math.abs(curveValue(exact,p.at)-p.pos)<1e-9);
    assert.deepEqual(draft.project.scripts,dense.scripts,'source reduction does not change main axes');
    assert.deepEqual(draft.project.timeline.tracks[1],dense.timeline.tracks[1],'other sources are untouched');
    await click('#undo');await flush();assert.deepEqual(draft.project.timeline.tracks[0].script.actions,denseActions);
    await select('#reductionMode','tolerance');await select('#reductionTolerance','0.5');await click('#previewReduction');
    await evaluate('document.querySelector("#reductionPanel").scrollIntoView({block:"center"})');
    fs.writeFileSync(output+'/reduce-points-preview.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await click('#applyReduction');await flush();const approximate=draft.project.timeline.tracks[0].script.actions;
    const error=Math.max(...denseActions.map(p=>Math.abs(curveValue(approximate,p.at)-p.pos)));
    assert.ok(error>0&&error<=.5,`tolerance error ${error}`);assert.ok(approximate.length<exact.length);
    for(const at of [38646,38846,40000,40001])assert.ok(approximate.some(p=>p.at===at),'holds and cuts preserved');
    await click('#undo');await flush();assert.deepEqual(draft.project.timeline.tracks[0].script.actions,denseActions);
    await select('#reductionMode','exact');await select('#reductionScope','selection');await click('#previewReduction');await click('#applyReduction');await flush();
    assert.deepEqual(draft.project.timeline.tracks[0].script.actions.filter(p=>p.at<36411),denseActions.filter(p=>p.at<36411),'selection preserves outside commands');
    await click('#undo');await flush();assert.deepEqual(draft.project.timeline.tracks[0].script.actions,denseActions);
    await evaluate('document.querySelector("#reductionPanel").open=false');
    checks.push('Reduction: exact and 0.5 tolerance, preview/cancel, selection boundaries, locks, invalidation, counts and full Undo; other axes remain untouched');
    const before=structuredClone(draft.project),expected=structuredClone(before);
    copyTrackToMain(expected,expected.timeline.tracks[0],{start:36411,end:46146,blendMs:200});
    await click(lane+' .copy-selection');await flush();assert.deepEqual(draft.project.scripts,expected.scripts);
    await click('#undo');await flush();assert.deepEqual(draft.project.scripts,before.scripts);
    checks.push('19 ms overshoot clamps to the source edge; exact row range, six-axis copy, outside motion and Undo');

    await click('#selectMain');await select('#selectionStart','35');await select('#selectionEnd','50');
    assert.deepEqual(await range(),[35000,50000]);assert.equal(await evaluate(`document.querySelector('${lane} .copy-selection').disabled`),true);
    await select('#zoom','0');
    await evaluate(`document.querySelector('${lane} canvas').scrollIntoView({block:'center'})`);
    const rect=await evaluate(`(()=>{const r=document.querySelector('${lane} canvas').getBoundingClientRect();return {x:r.left,y:r.top,w:r.width,h:r.height};})()`);
    const x=t=>rect.x+42+t/60000*(rect.w-54),y=rect.y+rect.h/2;
    for(const event of [{type:'mousePressed',x:x(36411),buttons:1},{type:'mouseMoved',x:x(46165),buttons:1},{type:'mouseReleased',x:x(46165),buttons:0}])
        await call('Input.dispatchMouseEvent',{...event,y,button:'left',clickCount:1,modifiers:8});
    assert.ok(Math.abs((await range())[0]-36411)<2);assert.equal((await range())[1],46146);
    checks.push('Main selection remains independent and strict; actual Shift-drag stops at offset source end');

    // The same diamond is painted at the same time on main and every source.
    const markerPixels=()=>evaluate(`['#curve','#tracks .track:first-child canvas','#tracks .track:last-child canvas'].map(s=>{const c=document.querySelector(s),r=c.getBoundingClientRect(),x=42+40000.25/60000*(r.width-54);return [...c.getContext('2d').getImageData(Math.round(x),5,1,1).data]})`);
    assert.deepEqual(await markerPixels(),Array(3).fill([217,197,126,255]));
    await click('#showSceneCuts');assert.ok((await markerPixels()).every(p=>p[0]!==217));await click('#showSceneCuts');
    await call('Input.dispatchMouseEvent',{type:'mousePressed',x:x(40000.25),y:rect.y+5,button:'left',buttons:1,clickCount:1});
    await call('Input.dispatchMouseEvent',{type:'mouseReleased',x:x(40000.25),y:rect.y+5,button:'left',buttons:0,clickCount:1});
    assert.equal(await evaluate('Number(document.querySelector("#time").dataset.ms)'),40000.25);
    checks.push('Detected gold markers align on all curves, toggle visibility and seek at their exact timestamp');
    const cutMenu=()=>evaluate('!document.querySelector("#sceneCutActions").hidden');
    async function marker(selector,time,modifiers=0,count=1){
        await evaluate(`(async()=>{document.querySelector(${JSON.stringify(selector)}).scrollIntoView({block:'center'});await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));})()`);
        const point=await evaluate(`(()=>{const c=document.querySelector(${JSON.stringify(selector)}),r=c.getBoundingClientRect();return {x:r.x+42+${time}/60000*(r.width-54),y:r.y+5}})()`);
        for(const [type,buttons]of [['mousePressed',1],['mouseReleased',0]])await call('Input.dispatchMouseEvent',{type,...point,button:'left',buttons,clickCount:count,modifiers});
    }
    assert.equal(await cutMenu(),true);
    assert.match(await evaluate('document.querySelector("#selectedSceneCutLabel").textContent'),/Cut 3/);
    await click('#sceneCutIn');await click('#sceneCutNext');await click('#sceneCutOut');assert.deepEqual(await range(),[40000,45000]);
    await click('#sceneCutAfter');assert.deepEqual(await range(),[45000,46146],'following shot clips at source end');
    await click('#sceneCutBefore');assert.deepEqual(await range(),[40000,45000]);
    await click('#lockMain');await marker(lane+' canvas',40000.25);await click('#sceneCutAfter');await flush();
    const lockedBefore=structuredClone(draft.project),menuExpected=structuredClone(lockedBefore);
    copyTrackToMain(menuExpected,menuExpected.timeline.tracks[0],{start:40000,end:45000,blendMs:200});
    await click('#sceneCutCopy');await flush();assert.deepEqual(draft.project.scripts,menuExpected.scripts);
    assert.deepEqual(draft.project.scripts.L0,lockedBefore.scripts.L0,'popup copy preserves locked main axis');
    await click('#undo');await click('#lockMain');
    await marker(lane+' canvas',45000);await marker(lane+' canvas',40000.25,8);assert.deepEqual(await range(),[40000,45000]);
    await click('#editPoints');await flush();const pointScripts=structuredClone(draft.project.scripts),sourceScripts=draft.project.timeline.tracks.map(t=>structuredClone(t.script));
    await marker(lane+' canvas',40000.25,0,2);assert.deepEqual(await range(),[40000,45000]);await flush();
    assert.deepEqual(draft.project.scripts,pointScripts);assert.deepEqual(draft.project.timeline.tracks.map(t=>t.script),sourceScripts,'double-click cut never adds a curve point');
    await click('#editPoints');
    await marker('#curve',40000.25);assert.match(await evaluate('document.querySelector("#sceneCutTrack").textContent'),/^Main/);await click('#sceneCutBefore');assert.deepEqual(await range(),[35000,40000]);
    assert.equal(await evaluate('document.querySelector("#sceneCutCopy").hidden'),true,'main menu does not copy a remembered source');
    await marker('#curve',45000);await marker('#curve',35000,8);assert.deepEqual(await range(),[35000,45000]);
    await evaluate('document.querySelector("#sceneCutActions").dispatchEvent(new KeyboardEvent("keydown",{key:"i",bubbles:true}))');assert.equal((await range())[0],35000);
    await select('#zoom','10000');
    await click('#sceneCutNext');await click('#sceneCutNext');assert.equal(await cutMenu(),true,'next cut remains reachable beyond previous zoom');
    assert.match(await evaluate('document.querySelector("#selectedSceneCutLabel").textContent'),/Cut 4/);
    await evaluate('document.querySelector("#sceneCutNext").dispatchEvent(new KeyboardEvent("keydown",{key:"o",bubbles:true}))');assert.equal((await range())[1],45000);
    await evaluate('document.querySelector("#sceneCutActions").dispatchEvent(new KeyboardEvent("keydown",{key:"Escape",bubbles:true}))');assert.equal(await cutMenu(),false);
    assert.equal(await evaluate('document.activeElement.id'),'curve');
    await select('#zoom','0');await marker(lane+' canvas',35000);assert.equal(await evaluate('document.querySelector("#sceneCutIn").disabled'),true,'cut outside source cannot mark In');
    await click('#showSceneCuts');assert.equal(await cutMenu(),false);await click('#showSceneCuts');
    await marker(lane+' canvas',40000.25);
    const menuRect=await evaluate('(()=>{const r=document.querySelector("#sceneCutActions").getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom}})()');
    assert.ok(menuRect.left>=0&&menuRect.right<=1500&&menuRect.top>=0&&menuRect.bottom<=1250);
    fs.writeFileSync(output+'/cut-menu.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await evaluate('document.body.dispatchEvent(new PointerEvent("pointerdown",{bubbles:true}))');assert.equal(await cutMenu(),false);
    checks.push('Cut popup: In/Out, clipped shots, main/source ownership, Shift-click, keyboard navigation, locked-axis copying, zoom, dismissal and point-edit protection');


    await click(lane+' .track-lock');await click(lane+' .collapse-track');await click('#collapseMain');await flush();
    assert.equal(draft.project.timeline.tracks[0].collapsed,true);assert.equal(draft.project.timeline.tracks[0].locked,true);
    assert.equal(draft.project.preview.main_collapsed,true);
    assert.equal(await evaluate(`document.querySelector('${lane} canvas').getBoundingClientRect().height`),0);
    assert.equal(await evaluate(`document.querySelector('${lane} .collapse-track').getAttribute('aria-expanded')`),'false');
    await call('Page.navigate',{url:pageURL});await until(()=>evaluate('document.querySelector("#tracks .track.collapsed")!==null'),'collapsed reopen');
    assert.equal(await evaluate('document.querySelector("#curve").getBoundingClientRect().height'),0);
    await click(lane+' .select-track-range');assert.equal(await evaluate(`document.querySelector('${lane} .copy-selection').disabled`),false);
    checks.push('Locked tracks can collapse and select ranges; collapsed source and main persist through server save/reopen');

    // Wrong owner/source scans must never replace this video's saved markers.
    await flush();const savedCuts=structuredClone(draft.project.metadata.scene_cuts),oldRequest=cutRequests;
    timeline.editor_session='c'.repeat(32);timeline.scene_cuts.times_ms=[7000];
    await evaluate('window.dispatchEvent(new Event("focus"))');await until(()=>cutRequests>oldRequest,'wrong owner read');await pause(100);await flush();
    assert.deepEqual(draft.project.metadata.scene_cuts,savedCuts);
    timeline.editor_session=editorId;timeline.info.source={path:'other.mp4'};
    await evaluate('window.dispatchEvent(new Event("focus"))');await pause(150);await flush();assert.deepEqual(draft.project.metadata.scene_cuts,savedCuts);
    timeline.info.source=before.metadata.source;timeline.scene_cuts.times_ms=[40000.25,45000];
    await evaluate('window.dispatchEvent(new Event("focus"))');await until(()=>evaluate('document.querySelector("#sceneCutCount").textContent==="2 cuts"'),'updated scan');await flush();
    checks.push('Fresh scans update without pose rerun; unrelated editor/video scans cannot replace saved guides');

    const downloads=temp+'/downloads';fs.mkdirSync(downloads);await call('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:downloads});
    await click('#save');let zip;await until(()=>{zip=fs.readdirSync(downloads).find(n=>n.endsWith('.zip'));return zip;},'offline ZIP');
    const files=unzip(downloads+'/'+zip);fs.writeFileSync(temp+'/offline.html',files['viewer.html']);
    const exported=JSON.parse(files['project.json']);assert.equal(exported.timeline.tracks[0].collapsed,true);
    assert.deepEqual(exported.metadata.scene_cuts.times_ms,[40000.25,45000]);
    await call('Page.navigate',{url:base+'/offline.html'});await until(()=>evaluate('document.querySelectorAll("#tracks .track").length===2'),'offline project');
    assert.equal(await evaluate('document.querySelector("#sceneCutCount").textContent'),'2 cuts');
    assert.equal(await evaluate(`document.querySelector('${lane} canvas').getBoundingClientRect().height`),0);
    await click(lane+' .collapse-track');await click('#collapseMain');
    assert.ok(await evaluate(`document.querySelector('${lane} canvas').getBoundingClientRect().height>0`));
    await click(lane+' .track-lock');await click(lane+' .select-track-range');
    await evaluate('document.querySelector("#reductionPanel").open=true');await select('#reductionScope','whole');await click('#previewReduction');
    assert.equal(await evaluate('document.querySelector("#applyReduction").disabled'),false,'reduction works in bundled offline viewer');
    const reducedDownloads=temp+'/reduced-downloads';fs.mkdirSync(reducedDownloads);
    await call('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:reducedDownloads});
    await click('#applyReduction');await click('#save');
    await until(()=>fs.readdirSync(reducedDownloads).some(n=>n.endsWith('.zip')),'reduced offline ZIP');
    const reducedZip=fs.readdirSync(reducedDownloads).find(n=>n.endsWith('.zip')),reducedFiles=unzip(reducedDownloads+'/'+reducedZip);
    const reducedProject=JSON.parse(reducedFiles['project.json']),reducedActions=reducedProject.timeline.tracks[0].script.actions;
    assert.ok(reducedActions.length<exported.timeline.tracks[0].script.actions.length);
    for(const p of exported.timeline.tracks[0].script.actions)assert.ok(Math.abs(curveValue(reducedActions,p.at)-p.pos)<1e-9);
    assert.deepEqual(reducedProject.scripts,exported.scripts);
    await call('Emulation.setDeviceMetricsOverride',{width:560,height:1100,deviceScaleFactor:1,mobile:false});
    await evaluate('document.querySelector("#reductionPanel").scrollIntoView({block:"center"})');await pause(100);
    assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'),true,'reduction controls wrap on narrow screens');
    fs.writeFileSync(output+'/reduce-points-narrow.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await click('#undo');await click(lane+' .track-lock');await evaluate('document.querySelector("#reductionPanel").open=false');
    await call('Emulation.setDeviceMetricsOverride',{width:1500,height:1250,deviceScaleFactor:1,mobile:false});
    checks.push('Offline reduction preview, apply, export, restored main scripts, Undo and narrow layout');
    await evaluate('document.querySelector(".curves").scrollIntoView({block:"start"})');
    fs.writeFileSync(output+'/tracks.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await call('Emulation.setDeviceMetricsOverride',{width:560,height:1100,deviceScaleFactor:1,mobile:false});await pause(100);
    assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'),true);
    fs.writeFileSync(output+'/narrow.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    checks.push('Offline ZIP reopens with saved guides and collapsed state; expand works and narrow layout fits');
    await select('#zoom','0');await marker(lane+' canvas',40000.25);assert.equal(await cutMenu(),true);
    const narrowMenu=await evaluate('(()=>{const r=document.querySelector("#sceneCutActions").getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom}})()');
    assert.ok(narrowMenu.left>=0&&narrowMenu.right<=await evaluate('document.documentElement.clientWidth')&&narrowMenu.top>=0&&narrowMenu.bottom<=1100);
    await click('#sceneCutAfter');assert.deepEqual(await range(),[40000,45000]);
    fs.writeFileSync(output+'/cut-menu-narrow.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await evaluate('(()=>{const tracks=document.querySelector("#tracks");tracks.style.maxHeight="250px";tracks.scrollTop=tracks.scrollHeight;tracks.dispatchEvent(new Event("scroll"));})()');assert.equal(await cutMenu(),false,'popup closes when its source marker scrolls out of view');
    await evaluate('document.querySelector("#tracks").style.maxHeight=""');
    checks.push('Cut popup works in offline exports, stays inside narrow viewports and closes when the source marker scrolls away');

    // Video stays in the same DOM node while floating, dragging and resizing.
    await call('Emulation.setDeviceMetricsOverride',{width:1500,height:1000,deviceScaleFactor:1,mobile:false});
    assert.deepEqual(await evaluate('[...document.querySelector(".stage").children].map(e=>e.querySelector("video,#robot,#skeleton")?.id)'),['video','robot','skeleton']);
    await evaluate(`(async()=>{const file=new File([await(await fetch('/neutral.mp4')).blob()],'neutral.mp4',{type:'video/mp4'}),dt=new DataTransfer();dt.items.add(file);document.querySelector('#videoFile').files=dt.files;document.querySelector('#videoFile').dispatchEvent(new Event('change'));})()`);
    await until(()=>evaluate('document.querySelector("#video").readyState>=2&&!document.querySelector("#video").seeking'),'neutral playback video');
    await evaluate('window.originalVideo=document.querySelector("#video");window.mediaReloads=0;originalVideo.addEventListener("loadstart",()=>window.mediaReloads++);window.scrollTo(0,0)');
    const controlsBelowImage=()=>evaluate('(()=>{const v=document.querySelector("#video").getBoundingClientRect(),c=document.querySelector("#videoControls").getBoundingClientRect();return c.top>=v.bottom&&c.height>0&&c.right<=document.querySelector("#videoPanel").getBoundingClientRect().right;})()');
    assert.equal(await evaluate('originalVideo.controls'),false,'Native playback overlay cannot cover the image');
    assert.ok(await controlsBelowImage(),'Playback strip sits below the complete video image');
    await click('#videoPlay');await until(()=>evaluate('!originalVideo.paused'),'play button');
    await click('#videoPlay');await until(()=>evaluate('originalVideo.paused'),'pause button');
    await evaluate('document.querySelector("#videoSeek").value=1500;document.querySelector("#videoSeek").dispatchEvent(new Event("input"))');
    await until(()=>evaluate('!originalVideo.seeking&&Math.abs(originalVideo.currentTime-1.5)<.01'),'seek strip');
    assert.equal(await evaluate('Number(document.querySelector("#time").dataset.ms)'),1500,'Transport seeking updates the shared motion clock');
    await evaluate('originalVideo.dispatchEvent(new KeyboardEvent("keydown",{key:" ",code:"Space",bubbles:true}))');
    await until(()=>evaluate('!originalVideo.paused'),'Space on video');await click('#video');
    assert.equal(await evaluate('originalVideo.paused'),true,'Clicking video pauses without showing a control overlay');
    await click('#videoMute');await until(()=>evaluate('originalVideo.muted&&document.querySelector("#videoMute").textContent==="Unmute"'),'mute');
    await evaluate('document.querySelector("#videoVolume").value=.35;document.querySelector("#videoVolume").dispatchEvent(new Event("input"))');
    assert.ok(await evaluate('!originalVideo.muted&&Math.abs(originalVideo.volume-.35)<.001'),'Volume slider controls the same media element');
    await click('#videoFullscreen');await until(()=>evaluate('document.fullscreenElement?.id==="videoPanel"'),'video fullscreen');
    assert.ok(await controlsBelowImage(),'Fullscreen keeps controls below the image');
    fs.writeFileSync(output+'/video-fullscreen.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await click('#videoFullscreen');await until(()=>evaluate('!document.fullscreenElement'),'exit video fullscreen');
    const pixels=()=>evaluate(`(()=>{const c=document.querySelector('#robot'),d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;let left=c.width,right=0,top=c.height,bottom=0;for(let y=0;y<c.height;y++)for(let x=0;x<c.width;x++)if(d[(y*c.width+x)*4+3]>64){left=Math.min(left,x);right=Math.max(right,x);top=Math.min(top,y);bottom=Math.max(bottom,y);}return {width:right-left,height:bottom-top,canvasWidth:c.width,canvasHeight:c.height};})()`);
    const fitted=await pixels();assert.ok(Math.max(fitted.width/fitted.canvasWidth,fitted.height/fitted.canvasHeight)>.6,'Default device framing fills its canvas');
    for(let i=0;i<4;i++)await click('#deviceZoomOut');const distant=await pixels();
    await click('#deviceFit');const refitted=await pixels();assert.ok(refitted.height>distant.height*1.7,'Fit recovers from an excessively distant view');
    await evaluate('originalVideo.currentTime=3;originalVideo.play()');await until(()=>evaluate('!originalVideo.paused&&!originalVideo.seeking'),'layout playback');
    await select('#deviceLayout','beside');await pause(100);
    assert.equal(await evaluate('document.querySelector("#devicePanel").parentElement.id'),'videoDeviceStage');
    assert.ok(await evaluate(`(()=>{const v=document.querySelector('.video-wrap').getBoundingClientRect(),d=document.querySelector('#devicePanel').getBoundingClientRect();return d.left>=v.right&&d.left-v.right<=10;})()`),'Compact device is immediately beside the video');
    fs.writeFileSync(output+'/device-beside.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await select('#deviceLayout','overlay');await select('#deviceCorner','bottom-left');await pause(100);
    assert.ok(await evaluate(`(()=>{const v=document.querySelector('#videoDeviceStage').getBoundingClientRect(),d=document.querySelector('#devicePanel').getBoundingClientRect();return d.left>=v.left&&d.left<v.left+12&&d.right<=v.right&&d.bottom<=v.bottom-7;})()`),'Overlay stays within the video area');
    assert.equal(await evaluate('document.querySelector("#deviceOptions").hidden'),true);
    await click('#deviceSettings');assert.equal(await evaluate('document.querySelector("#deviceOptions").hidden'),false);
    await select('#device','handy2');assert.equal(await evaluate('document.querySelectorAll("#readouts span").length'),1);
    await select('#device','sr6');await click('#deviceSettings');
    assert.equal(await evaluate('!originalVideo.paused&&document.querySelector("#video")===originalVideo&&mediaReloads===0'),true,'Changing device layout and controls keeps the same video playing');
    assert.equal(await evaluate('(()=>{const p=document.querySelector("#devicePanel");return p.scrollHeight<=p.clientHeight+1;})()'),true,'Compact preview fits its canvas and readouts without scrolling');
    const deviceBounds=()=>evaluate('(()=>{const r=document.querySelector("#devicePanel").getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height}})()');
    const anchoredDevice=await deviceBounds();
    const deviceGrip=await evaluate('(()=>{const r=document.querySelector("#deviceGrip h2").getBoundingClientRect();return {x:r.left+15,y:r.top+8}})()');
    for(const [type,x,y,buttons]of [['mousePressed',deviceGrip.x,deviceGrip.y,1],['mouseMoved',deviceGrip.x+230,deviceGrip.y-40,1],['mouseReleased',deviceGrip.x+230,deviceGrip.y-40,0]])await call('Input.dispatchMouseEvent',{type,x,y,button:'left',buttons,clickCount:1});
    const draggedDevice=await deviceBounds();
    assert.ok(Math.abs(draggedDevice.x-anchoredDevice.x-230)<2&&Math.abs(draggedDevice.y-anchoredDevice.y+40)<2,'Heading drag freely moves the overlay beside the subject');
    assert.equal(await evaluate('document.querySelector("#deviceCorner").value'),'custom');
    await select('#deviceLayout','panels');await select('#deviceLayout','overlay');
    assert.deepEqual(await deviceBounds(),draggedDevice,'Switching layouts keeps the free overlay position');
    await evaluate('document.querySelector("#deviceGrip h2").dispatchEvent(new KeyboardEvent("keydown",{key:"ArrowRight",shiftKey:true,bubbles:true}))');
    assert.ok(Math.abs((await deviceBounds()).x-draggedDevice.x-40)<2,'Keyboard moves the device window');
    const beforeOrbit=await deviceBounds(),robotGrip=await evaluate('(()=>{const r=document.querySelector("#robot").getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2}})()');
    for(const [type,x,y,buttons]of [['mousePressed',robotGrip.x,robotGrip.y,1],['mouseMoved',robotGrip.x+30,robotGrip.y+20,1],['mouseReleased',robotGrip.x+30,robotGrip.y+20,0]])await call('Input.dispatchMouseEvent',{type,x,y,button:'left',buttons,clickCount:1});
    assert.deepEqual(await deviceBounds(),beforeOrbit,'Dragging the model orbits without moving its window');
    assert.ok(await evaluate('JSON.parse(localStorage.getItem("s3f-device-layout:1")).position.x>0'),'Custom position is remembered in the browser');
    assert.equal(await evaluate('!originalVideo.paused&&document.querySelector("#video")===originalVideo&&mediaReloads===0'),true,'Moving the device preserves video playback');
    fs.writeFileSync(output+'/device-overlay.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await select('#deviceLayout','panels');
    assert.deepEqual(await evaluate('[...document.querySelector(".stage").children].map(e=>e.querySelector("video,#robot,#skeleton")?.id)'),['video','robot','skeleton'],'Panels mode restores the original layout');
    await select('#deviceLayout','overlay');await select('#deviceCorner','bottom-right');
    assert.equal(await evaluate('JSON.parse(localStorage.getItem("s3f-device-layout:1")).position'),null,'Choosing a corner resets the custom position');
    await click('#floatVideo');
    assert.equal(await evaluate('document.querySelector("#videoPanel").contains(document.querySelector("#robot"))'),true,'The compact device floats with the video');
    const floatingBounds=()=>evaluate('(()=>{const r=document.querySelector("#videoPanel").getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height}})()');
    const startRect=await floatingBounds();
    await evaluate('window.scrollTo(0,700)');assert.deepEqual(await floatingBounds(),startRect,'floating panel stays next to visible tracks');
    const grip=await evaluate('(()=>{const r=document.querySelector("#videoGrip h2").getBoundingClientRect();return {x:r.left+10,y:r.top+5}})()');
    for(const [type,x,y,buttons]of [['mousePressed',grip.x,grip.y,1],['mouseMoved',grip.x+260,grip.y-120,1],['mouseReleased',grip.x+260,grip.y-120,0]])await call('Input.dispatchMouseEvent',{type,x,y,button:'left',buttons,clickCount:1});
    assert.ok((await floatingBounds()).x>startRect.x+200,'drag moves the preview');
    await evaluate('document.querySelector("#videoResize").dispatchEvent(new KeyboardEvent("keydown",{key:"ArrowRight",shiftKey:true,bubbles:true}))');
    assert.equal((await floatingBounds()).width,startRect.width+40);
    const beforeDeviceMove=await floatingBounds();
    await evaluate('document.querySelector("#deviceGrip h2").dispatchEvent(new KeyboardEvent("keydown",{key:"ArrowLeft",shiftKey:true,bubbles:true}))');
    assert.deepEqual(await floatingBounds(),beforeDeviceMove,'Moving the device does not move the floating video');
    const freeDevicePosition=await evaluate('JSON.parse(localStorage.getItem("s3f-device-layout:1")).position');
    assert.equal(await evaluate('document.querySelector("#video")===window.originalVideo&&window.mediaReloads===0'),true,'floating never reloads media');
    await call('Emulation.setDeviceMetricsOverride',{width:360,height:600,deviceScaleFactor:1,mobile:false});await pause(100);
    const small=await floatingBounds();assert.ok(small.x>=0&&small.x+small.width<=360&&small.y>=0&&small.y+small.height<=600,'floating window is kept reachable on small screens');
    assert.ok(await evaluate('(()=>{const s=document.querySelector("#videoDeviceStage").getBoundingClientRect(),p=document.querySelector("#devicePanel").getBoundingClientRect();return p.left>=s.left&&p.top>=s.top&&p.right<=s.right&&p.bottom<=s.bottom-7;})()'),'Free overlay stays inside the resized video');
    assert.ok(await controlsBelowImage(),'Narrow floating video keeps playback controls below the image');
    assert.deepEqual(await evaluate('JSON.parse(localStorage.getItem("s3f-device-layout:1")).position'),freeDevicePosition,'Resizing preserves the preferred position');
    await call('Emulation.setDeviceMetricsOverride',{width:1500,height:1000,deviceScaleFactor:1,mobile:false});
    // Looping uses the shared selection and the video clock; it never changes curves.
    await click('#selectMain');await select('#selectionStart','2');await select('#selectionEnd','2.6');
    await click('#loopSelection');await click('#playSelection');
    await until(()=>evaluate('!document.querySelector("#video").paused&&!document.querySelector("#video").seeking'),'selection playing');
    await pause(1450);
    const loop=await evaluate('({time:document.querySelector("#video").currentTime,paused:document.querySelector("#video").paused,curveTime:Number(document.querySelector("#time").dataset.ms)})');
    assert.ok(!loop.paused&&loop.time>=2&&loop.time<2.65,JSON.stringify(loop));assert.ok(loop.curveTime>=2000&&loop.curveTime<2650);
    await evaluate('document.querySelector("#video").pause()');await pause(100);assert.equal(await evaluate('document.querySelector("#video").paused'),true);
    await click('#loopSelection');await click('#playSelection');
    await until(()=>evaluate('document.querySelector("#video").paused&&document.querySelector("#video").currentTime>=2.59'),'play selection once stops at Out');
    await select('#selectionStart','59.5');await select('#selectionEnd','60');await click('#loopSelection');await click('#playSelection');await pause(1300);
    assert.ok(await evaluate('!document.querySelector("#video").paused&&document.querySelector("#video").currentTime>=59.5&&document.querySelector("#video").currentTime<=60'),'selection ending at EOF keeps looping');
    await evaluate('document.querySelector("#video").pause()');
    await select('#selectionStart','60');assert.equal(await evaluate('document.querySelector("#loopSelection").disabled'),true,'empty selection does not loop');
    await select('#selectionStart','36.5');await select('#selectionEnd','39');
    await evaluate('document.querySelector("#tracks").scrollIntoView({block:"start"})');
    assert.equal(await evaluate('(()=>{const p=document.querySelector("#devicePanel");return p.scrollHeight<=p.clientHeight+1;})()'),true,'Floating overlay remains usable after narrowing the window');
    fs.writeFileSync(output+'/floating-video.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await click('#floatVideo');assert.equal(await evaluate('document.querySelector("#videoPanel").classList.contains("floating")'),false);
    assert.equal(await evaluate('window.mediaReloads'),0,'docking preserves media as well');
    checks.push('Device before body; floating video drag/resize/dock preserves playback; selection loop and one-pass playback, including EOF and empty ranges');
    checks.push('Fitted device camera, visible zoom/reset controls, beside/overlay/panels layouts, corner selection, compact device settings and uninterrupted playback');
    checks.push('Device header drag and keyboard positioning, separate model orbit, remembered placement, corner reset and clamping inside resized/floating video');
    checks.push('Playback strip below image in docked, narrow floating and fullscreen views; play/pause, video click/Space, seek clock sync and mute/volume work without native overlays');
    await select('#sourceLayout','sections');await select('#zoom','0');await select('#sectionTrack','track_0');
    await click('#addTrack');await select('#tracks .section-current .track-axis','L1');
    const chosenAnchor=await evaluate('document.querySelector("#sectionAnchor").value');
    const compactDownloads=temp+'/compact-downloads';fs.mkdirSync(compactDownloads);
    await call('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:compactDownloads});await click('#save');
    await until(()=>fs.readdirSync(compactDownloads).some(n=>n.endsWith('.zip')),'compact offline ZIP');
    const compactFiles=unzip(compactDownloads+'/'+fs.readdirSync(compactDownloads).find(n=>n.endsWith('.zip')));
    const compactProject=JSON.parse(compactFiles['project.json']);
    assert.equal(compactProject.preview.device_layout,'overlay');assert.equal(compactProject.preview.device_corner,'bottom-right');
    assert.deepEqual(compactProject.preview.device_position,freeDevicePosition);
    assert.equal(compactProject.preview.source_layout,'sections');assert.equal(compactProject.preview.section_choices[0],chosenAnchor);
    assert.equal(compactProject.timeline.tracks.length,3);assert.deepEqual(compactProject.scripts,exported.scripts);
    fs.writeFileSync(temp+'/offline.html',compactFiles['viewer.html']);
    await call('Page.navigate',{url:base+'/offline.html'});await until(()=>evaluate('document.querySelectorAll(".section-block").length===2'),'compact offline reopen');
    assert.equal(await evaluate('document.querySelector("#sectionAnchor").value'),chosenAnchor);
    assert.equal(await evaluate('document.querySelector("#deviceLayout").value'),'overlay','Offline export restores device layout');
    assert.equal(await evaluate('document.querySelector("#deviceCorner").value'),'custom','Offline export restores free device placement');
    assert.equal(await evaluate('document.querySelector("#sourceLayout").value'),'sections');
    assert.ok(await evaluate('document.querySelector("#sectionCurve").getBoundingClientRect().height>0'));
    await select('#sectionAnchor','track_0');assert.equal(await evaluate('document.querySelector("#tracks .section-current").dataset.track'),'track_0');
    checks.push('Compact offline export/reopen retains every anchor, chosen display, original main scripts and working anchor selector');
    // Exercise the real viewer's conflict controls against a revision-checked
    // disposable server. No live user session or media is used.
    await call('Page.navigate',{url:base+`/sam3d_funscript/assets/viewer.html?session=${editorId}&project=fixture&timeline=${timelineId}`});
    await until(()=>evaluate('!!window.s3fFlush&&document.querySelectorAll("#tracks .track").length===2'),'online recovery fixture');await flush();
    beforeSave=()=>{beforeSave=null;draft.project.timeline.tracks[0].name='Newer saved track';draft.revision++;};
    await select('#sourceLayout','sections');await flush();
    assert.equal(await evaluate('document.querySelector("#saveRecovery").hidden'),true,'layout changes recover without blocking');
    assert.equal(await evaluate('document.querySelector("#tracks .track-head input").value'),'Newer saved track');
    await select('#sectionTrack','track_0');
    if(draft.project.timeline.tracks[0].locked){await click('#tracks .section-current .track-lock');await flush();}
    const rename=label=>evaluate(`(()=>{const input=document.querySelector('#tracks .section-current .track-head input');input.value=${JSON.stringify(label)};input.dispatchEvent(new Event('change'));})()`);
    beforeSave=()=>{beforeSave=null;draft.project.preview.wide_layout=!draft.project.preview.wide_layout;draft.revision++;};
    await rename('Local authored name');await flush();assert.equal(draft.project.timeline.tracks[0].name,'Local authored name');
    beforeSave=()=>{beforeSave=null;draft.project.timeline.tracks[0].name='Other editor name';draft.revision++;};
    await rename('Unsaved draft name');
    assert.match(await evaluate('window.s3fFlush().then(()=>"saved",e=>e.message)'),/Another editor/);
    assert.equal(await evaluate('document.querySelector("#saveRecovery").hidden'),false);
    assert.equal(draft.project.timeline.tracks[0].name,'Other editor name');
    assert.equal(await evaluate('document.querySelector("#tracks .section-current .track-head input").value'),'Unsaved draft name');
    const recoveryDownloads=temp+'/recovery-downloads';fs.mkdirSync(recoveryDownloads);
    await call('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:recoveryDownloads});
    await evaluate('window.scrollTo(0,0)');
    fs.writeFileSync(output+'/save-recovery.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await click('#recoverSave');await until(()=>evaluate('document.querySelector("#saveRecovery").hidden'),'conflict recovery');
    await until(()=>fs.readdirSync(recoveryDownloads).some(n=>n.endsWith('.json')),'draft download');
    const recovered=JSON.parse(fs.readFileSync(path.join(recoveryDownloads,fs.readdirSync(recoveryDownloads).find(n=>n.endsWith('.json')))));
    assert.equal(recovered.timeline.tracks[0].name,'Unsaved draft name');assert.equal(draft.project.timeline.tracks[0].name,'Other editor name');
    assert.equal(await evaluate('document.querySelector("#tracks .section-current .track-head input").value'),'Other editor name');
    await rename('Recovered and editable');await flush();assert.equal(draft.project.timeline.tracks[0].name,'Recovered and editable');
    checks.push('Revision conflicts recover layout-only changes; competing edits stay intact; draft download and latest-state recovery restore saving');
    // A processing rerun updates the source while legacy sessions retain the
    // old automatic row title. All displayed selectors must use the new name.
    const cropTrack=draft.project.timeline.tracks[0],cropSource=draft.project.timeline.sources.find(s=>s.id===cropTrack.source);
    cropTrack.custom_name=false;cropTrack.locked=false;delete cropTrack.window;cropTrack.name='Tracking 33 crop · mouth';
    cropSource.data.metadata.processing_region={id:'crop31',name:'Tracking 31 cropnn',isolate_subject:true};
    const actualAnchor=cropSource.data.config.target_anchor.replaceAll('_',' '),cropLabel=`Tracking 31 cropnn · ${actualAnchor}`;
    const mainBeforeRename=structuredClone(draft.project.scripts),rowBeforeRename=structuredClone(cropTrack.script);
    draft.revision++;await evaluate('window.s3fUpdate()');
    assert.equal(await evaluate('document.querySelector("#tracks .track-head input").value'),cropLabel);
    assert.ok((await evaluate('[...document.querySelector("#sectionTrack").options].map(o=>o.textContent)')).some(s=>s.includes('Tracking 31 cropnn')));
    assert.ok((await evaluate('[...document.querySelector("#sectionAnchor").options].map(o=>o.textContent)')).some(s=>s.includes(`Person ${cropSource.data.config.target_person} · ${actualAnchor}`)));
    assert.ok((await evaluate('[...document.querySelector("#tracks .track-source").options].map(o=>o.textContent)')).some(s=>s.includes('Tracking 31 cropnn')));
    await click('#tracks .section-current .track-lock');await flush();
    assert.equal(await evaluate('document.querySelector("#tracks .section-current .track-name").value'),cropLabel,'locking keeps the corrected name');
    await click('#tracks .section-current .track-lock');await flush();
    await rename('My finished crop');await flush();
    assert.equal(draft.project.timeline.tracks[0].name,'My finished crop');
    assert.deepEqual(draft.project.scripts,mainBeforeRename);assert.deepEqual(draft.project.timeline.tracks[0].script,rowBeforeRename);
    draft.project.timeline.sources.find(s=>s.id===cropTrack.source).data.metadata.processing_region.name='Another processing rename';draft.revision++;
    await evaluate('window.s3fUpdate()');assert.equal(await evaluate('document.querySelector("#tracks .track-head input").value'),'My finished crop');
    checks.push('Processed crop names follow the actual source across live updates and selectors; custom names, main curves and source curves are preserved');
    // Rebuilding the same interval creates a different region ID. Its identical
    // name must not leave the old curve selected in the one-row view.
    let oldTrack=draft.project.timeline.tracks[0],oldSource=draft.project.timeline.sources.find(s=>s.id===oldTrack.source);
    oldTrack.custom_name=false;oldTrack.name='Tracking 31 · mouth';
    oldSource.data.metadata.processing_region={id:'old-zone',name:'Tracking 31',start_ms:36145.833333,end_ms:46145.833333};
    draft.revision++;await evaluate('window.s3fUpdate()');
    await select('#sectionTrack',oldTrack.id);await flush();
    const originalCurves=structuredClone(draft.project.scripts),oldRow=structuredClone(draft.project.timeline.tracks[0]);
    const replacementSource=structuredClone(draft.project.timeline.sources.find(s=>s.id===oldRow.source));
    replacementSource.id='recreated-source';replacementSource.input='region:new-zone:mouth';replacementSource.data.metadata.processing_region.id='new-zone';
    const replacementTrack={...structuredClone(oldRow),id:'track_recreated',source:replacementSource.id};
    replacementTrack.script.actions[0].pos=(replacementTrack.script.actions[0].pos+1)%101;
    draft.project.timeline.sources.push(replacementSource);draft.project.timeline.tracks.push(replacementTrack);
    draft.project.timeline.latest=Object.fromEntries(Object.entries(draft.project.timeline.latest).filter(([,id])=>id!==oldRow.source));
    draft.project.timeline.latest[replacementSource.input]=replacementSource.id;draft.revision++;
    await evaluate('window.s3fUpdate()');
    assert.equal(await evaluate('document.querySelector("#sectionTrack").value'),replacementTrack.id);
    assert.equal(await evaluate('document.querySelector("#sectionAnchor").value'),replacementTrack.id);
    assert.equal(await evaluate('document.querySelector("#tracks .section-current .track-result").textContent'),'Latest detection');
    assert.ok((await evaluate('[...document.querySelectorAll("#sectionLabels button")].map(b=>b.dataset.track)')).includes(replacementTrack.id));
    const options=await evaluate('[...document.querySelector("#sectionAnchor").options].map(o=>({value:o.value,text:o.textContent}))');
    assert.equal(options.some(o=>o.value===oldRow.id),false,'old detections stay out of the latest anchor list');
    assert.ok(options.some(o=>o.value===replacementTrack.id));
    assert.equal(await evaluate('document.querySelector("#sectionAnchor optgroup").label'),'Latest detections');
    const zoneTimes=await evaluate('[...document.querySelector("#sectionTrack").options].map(o=>o.textContent.split(" · ")[0])');
    assert.equal(zoneTimes.length,new Set(zoneTimes).size,'one zone entry covers all its detections');
    assert.equal(await evaluate('document.querySelector("#tracks .section-current .track-source-settings").open'),false);
    await click('#sectionHistory summary');await select('#sectionPrevious',oldRow.id);await flush();draft.revision++;await evaluate('window.s3fUpdate()');
    assert.equal(await evaluate('document.querySelector("#sectionPrevious").value'),oldRow.id,'explicitly selected previous detection stays selected');
    assert.equal(await evaluate('document.querySelector("#tracks .section-current .track-result").textContent'),'Previous detection');
    assert.equal(await evaluate('document.querySelector("#latestDetection").hidden'),false);
    await click('#latestDetection');await flush();
    assert.equal(await evaluate('document.querySelector("#sectionAnchor").value'),replacementTrack.id);
    assert.deepEqual(draft.project.scripts,originalCurves);assert.deepEqual(draft.project.timeline.tracks[0].script,oldRow.script);
    checks.push('Recreated same-name zones reveal their new detection; saved versions remain selectable and main/source curves are preserved');
    // Merge several old shots into one new detection, then recover its deleted row.
    const beforeRecovery=structuredClone(draft.project);
    const expandedSource=draft.project.timeline.sources.find(s=>s.id===replacementSource.id);
    expandedSource.data.metadata.processing_region.start_ms=0;
    expandedSource.geometry='replacement-full';
    const oldGeometry=replacementSource.geometry==='base'?draft.project:draft.project.timeline.geometries[replacementSource.geometry];
    draft.project.timeline.geometries['replacement-full']=structuredClone(oldGeometry);
    draft.project.timeline.geometries['replacement-full'].times_ms[0]=0;
    draft.revision++;await evaluate('window.s3fUpdate()');await select('#sectionTrack',replacementTrack.id);await flush();
    const visibleMerged=await evaluate('[...document.querySelectorAll("#sectionLabels button")].map(b=>b.dataset.track)');
    assert.equal(visibleMerged.includes(oldRow.id),false,'Shorter obsolete scenes do not cover the full-length replacement');
    await click('#tracks .section-current .remove-track');await flush();
    assert.equal(draft.project.timeline.tracks.some(t=>t.source===replacementSource.id),false);
    assert.equal(await evaluate('document.querySelector("#restoreLatest").hidden'),false);
    await evaluate('document.querySelector("#restoreLatest").scrollIntoView({block:"center"})');
    fs.writeFileSync(output+'/restore-latest.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    const mainBeforeRestore=structuredClone(draft.project.scripts),rowsBeforeRestore=structuredClone(draft.project.timeline.tracks);
    await click('#restoreLatest');await flush();
    const recoveredRow=draft.project.timeline.tracks.find(t=>t.source===replacementSource.id);
    assert.ok(recoveredRow);assert.equal(await evaluate('document.querySelector("#sectionAnchor").value'),recoveredRow.id);
    assert.equal(await evaluate('document.querySelector("#restoreLatest").hidden'),true);
    assert.deepEqual(draft.project.scripts,mainBeforeRestore);assert.deepEqual(draft.project.timeline.tracks.slice(0,-1),rowsBeforeRestore);
    await click('#tracks .section-current .remove-track');await flush();await click('#addTrack');await flush();
    assert.equal(draft.project.timeline.tracks.at(-1).source,replacementSource.id,'Add track chooses missing latest input rather than first saved scene');
    draft.project.timeline.tracks=[];draft.project.timeline.active='main';draft.revision++;await evaluate('window.s3fUpdate()');
    await click('#addTrack');await flush();assert.ok(Object.values(draft.project.timeline.latest).includes(draft.project.timeline.tracks[0].source),'Add track picks a latest detection with all rows removed');
    await click('#restoreLatest');await flush();assert.ok(draft.project.timeline.tracks.some(t=>t.source===replacementSource.id),'Restore brings back the remaining latest detections');
    draft.project=beforeRecovery;draft.revision++;await evaluate('window.s3fUpdate()');
    checks.push('Full-length replacement hides obsolete scene boundaries; Restore latest and Add track recover deleted detections without changing Main or existing rows');
    // Candidates from different people share the section, while the active
    // curve and authored Main remain independent of display selection.
    const autoSource=draft.project.timeline.sources.find(s=>s.id===replacementSource.id);
    autoSource.data.metadata.processing_region.candidate_people=[0,1];
    autoSource.data.metadata.automatic_candidate={suggested:true,review:['Large framing change; review crop']};
    autoSource.data.config.target_person=0;
    const otherPerson=structuredClone(autoSource);otherPerson.id='auto-person-1';otherPerson.input='region:new-zone:mouth:person1';
    otherPerson.data.config.target_person=1;otherPerson.data.metadata.automatic_candidate={suggested:false,review:[]};
    draft.project.timeline.sources.push(otherPerson);draft.project.timeline.latest[otherPerson.input]=otherPerson.id;
    draft.project.timeline.tracks.push({...structuredClone(replacementTrack),id:'auto-track-person-1',source:otherPerson.id});
    draft.revision++;await evaluate('window.s3fUpdate()');await select('#sectionTrack',replacementTrack.id);await flush();
    const autoOptions=await evaluate('[...document.querySelector("#sectionAnchor").options].map(o=>o.textContent)');
    assert.ok(autoOptions.some(t=>/Person 0.*suggested/.test(t)));assert.ok(autoOptions.some(t=>/Person 1/.test(t)));
    assert.equal(await evaluate('document.querySelector("#tracks .section-current .automatic-review").textContent'),'Needs review');
    await select('#sectionAnchor','auto-track-person-1');await flush();
    assert.equal(await evaluate('document.querySelector("#tracks .section-current .automatic-review").textContent'),'Auto candidate');
    assert.deepEqual(draft.project.scripts,originalCurves);
    for(const person of [0,1])for(const anchor of ['pelvis','left_hand','right_hand']){
        const source=structuredClone(otherPerson);source.id=`auto-person-${person}-${anchor}`;source.input=source.id;
        source.data.config.target_person=person;source.data.config.target_anchor=anchor;
        draft.project.timeline.sources.push(source);draft.project.timeline.latest[source.input]=source.id;
        draft.project.timeline.tracks.push({...structuredClone(replacementTrack),id:`track-${source.id}`,source:source.id});
    }
    draft.revision++;await evaluate('window.s3fUpdate()');
    assert.equal(await evaluate('document.querySelectorAll("#sectionAnchor option").length'),8,'all four anchors for both people stay together');
    assert.equal(await evaluate('document.querySelector("#sectionLabels [aria-pressed=true]")?.dataset.track'),'auto-track-person-1','the block curve must match the chosen anchor');
    await evaluate('document.querySelector("#sectionHistory").open=false;document.querySelector("#sectionControls").scrollIntoView({block:"start"})');
    fs.writeFileSync(output+'/latest-anchors.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await call('Emulation.setDeviceMetricsOverride',{width:560,height:1100,deviceScaleFactor:1,mobile:false});await pause(100);
    await evaluate('document.querySelector("#sectionControls").scrollIntoView({block:"start"})');
    assert.ok(await evaluate('document.documentElement.scrollWidth<=innerWidth+1'),'latest/history controls fit a narrow viewport');
    fs.writeFileSync(output+'/latest-anchors-narrow.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    checks.push('Automatic people share one scene selector; suggestion and review labels follow the candidate; choosing a candidate preserves Main');
    // A replacement reaching a fractional video endpoint must keep the source
    // tail, rather than blending back to an obsolete high Main endpoint.
    draft.project=JSON.parse(fs.readFileSync(temp+'/project.json'));draft.revision++;
    const edgeTrack=draft.project.timeline.tracks[0],edgeSource=draft.project.timeline.sources.find(s=>s.id===edgeTrack.source);
    const exactEnd=edgeSource.data.metadata.duration_ms,edgeEnd=Math.round(exactEnd);
    draft.project.metadata.duration_ms=exactEnd;
    for(const script of Object.values(draft.project.scripts))script.actions=[{at:0,pos:85},{at:edgeEnd,pos:85}];
    edgeTrack.script.actions=[{at:36146,pos:30},{at:edgeEnd-500,pos:25},{at:edgeEnd-200,pos:12},{at:edgeEnd,pos:12}];
    draft.project.timeline.main.L0.regions=[{start:0,end:exactEnd,source:edgeTrack.source,axis:'L0',settings:structuredClone(edgeTrack.settings),join:'blend',blend_ms:200}];
    await call('Emulation.setDeviceMetricsOverride',{width:1500,height:1250,deviceScaleFactor:1,mobile:false});
    await call('Page.navigate',{url:pageURL});
    await until(()=>evaluate('document.querySelectorAll("#tracks .track").length===2'),'clip edge fixture');
    await select('#sectionTrack',edgeTrack.id);await click('#tracks .section-current .select-track-range');await flush();
    const edgeBefore=structuredClone(draft.project);
    await click('#tracks .section-current .copy-selection');await flush();
    const edgeAfter=structuredClone(draft.project);
    assert.equal(curveValue(edgeAfter.scripts.L0.actions,edgeEnd),12,'copy retains the source endpoint');
    assert.equal(curveValue(edgeAfter.scripts.L0.actions,edgeEnd-100),12,'no exit blend back to obsolete Main');
    assert.deepEqual(edgeAfter.timeline.main.L0.regions.map(r=>[r.start,r.end]),[[0,36146],[36146,edgeEnd]]);
    assert.equal(curveValue(edgeAfter.scripts.L0.actions,36000),85,'earlier Main stays unchanged');
    assert.deepEqual(edgeAfter.timeline.tracks,edgeBefore.timeline.tracks);
    await click('#undo');await flush();assert.deepEqual(draft.project.scripts,edgeBefore.scripts);
    assert.deepEqual(draft.project.timeline.main,edgeBefore.timeline.main);
    checks.push('Copying through fractional video end keeps source tail, preserves earlier Main and source tracks, and undoes completely');
    const deviceScripts=structuredClone(draft.project.scripts),deviceTracks=structuredClone(draft.project.timeline.tracks);
    await select('#device','handy2');await flush();
    assert.equal(draft.project.preview.device,'handy2','changing only the device saves its preview setting');
    assert.deepEqual(draft.project.scripts,deviceScripts);assert.deepEqual(draft.project.timeline.tracks,deviceTracks);
    draft.project.preview.device='sr6';draft.project.metadata.source.path='another-neutral-clip.mp4';draft.revision++;
    timeline.info.source=structuredClone(draft.project.metadata.source);
    await evaluate('window.s3fUpdate()');
    assert.equal(await evaluate('document.querySelector("#device").value'),'handy2','next clip cannot replace the user preference with its saved SR6');
    await call('Page.navigate',{url:pageURL});
    await until(()=>evaluate('document.querySelectorAll("#tracks .track").length===2'),'device preference reload');
    assert.equal(await evaluate('document.querySelector("#device").value'),'handy2');
    await evaluate(`(()=>{const frame=document.createElement('iframe');frame.id='device-prefetch-test';frame.dataset.prefetch='true';frame.src=${JSON.stringify(pageURL)};document.body.append(frame);})()`);
    await until(()=>evaluate('document.querySelector("#device-prefetch-test").contentDocument?.querySelectorAll("#tracks .track").length===2'),'second device preview');
    await select('#device','sr6');await flush();
    await until(()=>evaluate('document.querySelector("#device-prefetch-test").contentDocument.querySelector("#device").value==="sr6"'),'preloaded preview follows device change');
    await select('#device','handy2');await flush();
    await until(()=>evaluate('document.querySelector("#device-prefetch-test").contentDocument.querySelector("#device").value==="handy2"'),'preloaded preview follows latest device');
    await evaluate('document.querySelector("#device-prefetch-test").remove()');
    checks.push('Device choice saves without curve edits and survives next clip, reload, and already-loaded previews');
    draft={revision:draft.revision+1,output:'fixture',project:JSON.parse(fs.readFileSync(temp+'/image-project.json'))};
    timeline.info.source=structuredClone(draft.project.metadata.source);
    timeline.info.source_id=draft.project.metadata.processing_timeline.plan.source_id;
    await call('Page.navigate',{url:pageURL});
    await until(()=>evaluate('document.querySelectorAll("#tracks .track").length===1'),'image motion project opens').catch(async error=>{console.error(JSON.stringify({errors,status:await evaluate('document.body.innerText.slice(-3000)')}));throw error;});
    await click('#tracks .track .track-select');
    assert.equal(await evaluate('document.querySelector("#unit").textContent'),'image fraction');
    assert.equal(await evaluate('document.querySelector("#component").selectedOptions[0].textContent'),'Image measurement');
    assert.equal(await evaluate('document.querySelector("#autoFit").hidden'),true);
    assert.equal(await evaluate('document.querySelector("#fitSelection").hidden'),true);
    assert.equal(await evaluate('Number(document.querySelector("#center").value)'),50,'Image extraction starts at Center 50');
    const imageScripts=structuredClone(draft.project.scripts);
    await click('#invert');await flush();
    assert.deepEqual(draft.project.scripts,imageScripts,'source calibration keeps authored Main');
    checks.push('Image-motion source opens, has correct units, hides 3D fitting, and can be edited independently of Main');
    draft={revision:draft.revision+1,output:'fixture',project:JSON.parse(fs.readFileSync(temp+'/split-image-project.json'))};
    const splitMain=structuredClone(draft.project.scripts);
    await call('Page.navigate',{url:pageURL});
    await until(()=>evaluate('document.querySelectorAll("#tracks .track").length===2'),'split image motion opens');
    await select('#sectionTrack','track_0');await click('#tracks .section-current .select-track-range');await flush();
    assert.deepEqual(await range(),[0,1480],'First split stops at its region boundary despite old full-duration metadata');
    assert.equal(await evaluate('Number(document.querySelector("#center").value)'),50);
    await evaluate('document.querySelector("#range").value="0.1"');await click('#rebuild');await flush();
    assert.equal(draft.project.timeline.tracks[0].settings.center,50);
    assert.ok(draft.project.timeline.tracks[0].script.actions.every(a=>a.at<=1480),'Regeneration stays inside the source region');
    await select('#sectionTrack','track_1');await click('#tracks .section-current .select-track-range');await flush();
    assert.deepEqual(await range(),[1480,3000],'Next split is a separate source section');
    assert.deepEqual(draft.project.scripts,splitMain,'Editing a split source preserves Main');
    checks.push('Image Center starts at 50; split boundaries survive legacy metadata, gain edits and regeneration without changing Main');
    // Uneven, drifting strokes on the second image-motion section. Exercise
    // the same saved-draft path as a tracked source, without inference or media.
    const drifting=draft.project.timeline.tracks[1];drifting.edited=true;
    drifting.script.actions=Array.from({length:153},(_,i)=>({at:1480+i*10,pos:Math.round(70-i*.3+(20-i*.08)*Math.sin(i*Math.PI/10))}));
    drifting.curve_actions=structuredClone(drifting.script.actions);
    draft.revision++;await evaluate('window.s3fUpdate()');await select('#sectionTrack',drifting.id);
    await click('#tracks .section-current .select-track-range');await flush();
    const normalizationBefore=structuredClone(draft.project);
    await evaluate('document.querySelector("#normalizationSettings").open=true');await select('#normalizationScope','whole');
    await click('#previewNormalization');await flush();assert.deepEqual(draft.project,normalizationBefore,'normalization preview never saves edits');
    assert.equal(await evaluate('document.querySelector("#applyNormalization").disabled'),false);
    await click('#cancelNormalization');await flush();assert.deepEqual(draft.project,normalizationBefore);
    await click('#previewNormalization');await select('#normalizationStrength','50');
    assert.equal(await evaluate('document.querySelector("#applyNormalization").disabled'),true,'strength changes discard stale preview');
    await select('#normalizationStrength','100');await click('#previewNormalization');await click('#tracks .section-current .track-lock');
    assert.equal(await evaluate('document.querySelector("#applyNormalization").disabled'),true,'normalization respects source locks');
    await click('#tracks .section-current .track-lock');await click('#previewNormalization');await click('#applyNormalization');await flush();
    const normalized=draft.project.timeline.tracks[1].script.actions;
    assert.deepEqual(normalized.map(p=>p.at),drifting.script.actions.map(p=>p.at),'stroke timing is unchanged');
    assert.ok(normalized.filter(p=>p.pos===100).length>=6&&normalized.filter(p=>p.pos===0).length>=6,'drifting highs and lows are leveled');
    assert.deepEqual(draft.project.scripts,normalizationBefore.scripts,'source normalization keeps Main untouched');
    assert.deepEqual(draft.project.timeline.tracks[0],normalizationBefore.timeline.tracks[0]);
    await click('#undo');await flush();assert.deepEqual(draft.project.timeline.tracks[1].script,normalizationBefore.timeline.tracks[1].script);
    await select('#normalizationScope','selection');await select('#selectionStart','1.735');await select('#selectionEnd','2.745');
    await click('#previewNormalization');await click('#applyNormalization');await flush();
    assert.deepEqual(draft.project.timeline.tracks[1].script.actions.filter(p=>p.at<=1740||p.at>=2740),drifting.script.actions.filter(p=>p.at<=1740||p.at>=2740));
    await click('#undo');await flush();
    checks.push('Stroke normalization preview/cancel, strength invalidation, locks, range boundaries and exact Undo; timing, Main and other sources preserved');
    await select('#normalizationScope','whole');await click('#previewNormalization');await click('#previewDrift');
    assert.equal(await evaluate('document.querySelector("#applyNormalization").disabled'),false,'the direct drift button replaces the normalization preview');
    assert.equal(await evaluate('document.querySelector("#normalizationLow").parentElement.hidden||document.querySelector("#normalizationHigh").parentElement.hidden'),false);
    assert.equal(await evaluate('document.querySelector("#previewDrift").textContent'),'Preview drift removal');
    await click('#previewDrift');await flush();const driftBefore=structuredClone(draft.project);
    assert.deepEqual(driftBefore.timeline.tracks[1].script,normalizationBefore.timeline.tracks[1].script);
    await click('#cancelNormalization');await flush();assert.deepEqual(draft.project,driftBefore);
    await click('#previewDrift');await click('#tracks .section-current .track-lock');
    assert.equal(await evaluate('document.querySelector("#applyNormalization").disabled'),true,'drift removal respects locks');
    await click('#tracks .section-current .track-lock');await click('#previewDrift');await click('#applyNormalization');await flush();
    const driftRemoved=structuredClone(draft.project.timeline.tracks[1].script.actions);
    assert.deepEqual(driftRemoved.map(p=>p.at),drifting.script.actions.map(p=>p.at));
    assert.ok(driftRemoved.some((p,i)=>p.pos!==drifting.script.actions[i].pos));
    assert.ok(driftRemoved.every(p=>p.pos>0&&p.pos<100),'drift removal keeps local stroke sizes instead of filling 0–100');
    assert.deepEqual(draft.project.scripts,driftBefore.scripts);
    assert.deepEqual(draft.project.timeline.tracks[0],driftBefore.timeline.tracks[0]);
    await click('#undo');await flush();assert.deepEqual(draft.project.timeline.tracks[1].script,driftBefore.timeline.tracks[1].script);
    await click('#previewNormalization');await click('#cancelNormalization');
    assert.equal(await evaluate('document.querySelector("#normalizationLow").parentElement.hidden'),false);
    checks.push('Remove slow drift: direct action switching, amplitude-preserving preview/apply, shared settings, cancel, locks and Undo; Main and other sources preserved');
    // The bundled offline editor must include the helper and save its result.
    const normalizationDownloads=temp+'/normalization-downloads';fs.mkdirSync(normalizationDownloads);
    await call('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:normalizationDownloads});await click('#save');
    await until(()=>fs.readdirSync(normalizationDownloads).some(n=>n.endsWith('.zip')),'normalization offline ZIP');
    const normalizationFiles=unzip(normalizationDownloads+'/'+fs.readdirSync(normalizationDownloads).find(n=>n.endsWith('.zip')));
    fs.writeFileSync(temp+'/offline.html',normalizationFiles['viewer.html']);
    await call('Page.navigate',{url:base+'/offline.html'});await until(()=>evaluate('document.querySelectorAll("#tracks .track").length===2'),'normalization offline editor');
    await select('#sectionTrack',drifting.id);await click('#tracks .section-current .select-track-range');
    await evaluate('document.querySelector("#normalizationSettings").open=true');await select('#normalizationScope','whole');await click('#previewNormalization');
    assert.equal(await evaluate('document.querySelector("#applyNormalization").disabled'),false,'normalization works offline');
    await evaluate('document.querySelector("#normalizationPanel").scrollIntoView({block:"start"})');
    fs.writeFileSync(output+'/normalize-strokes-preview.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await call('Emulation.setDeviceMetricsOverride',{width:560,height:1100,deviceScaleFactor:1,mobile:false});
    assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'),true,'normalization controls fit narrow screens');
    fs.writeFileSync(output+'/normalize-strokes-narrow.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await click('#applyNormalization');
    const normalizedDownloads=temp+'/normalized-downloads';fs.mkdirSync(normalizedDownloads);
    await call('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:normalizedDownloads});await click('#save');
    await until(()=>fs.readdirSync(normalizedDownloads).some(n=>n.endsWith('.zip')),'normalized offline export');
    const normalizedFiles=unzip(normalizedDownloads+'/'+fs.readdirSync(normalizedDownloads).find(n=>n.endsWith('.zip')));
    const normalizedProject=JSON.parse(normalizedFiles['project.json']);
    assert.deepEqual(normalizedProject.timeline.tracks[1].script.actions,normalized);
    assert.deepEqual(normalizedProject.scripts,normalizationBefore.scripts);
    await click('#undo');await click('#tracks .section-current .copy-selection');await click('#selectMain');await click('#previewNormalization');
    assert.equal(await evaluate('document.querySelector("#applyNormalization").disabled'),false,'Main can also be normalized');
    await click('#applyNormalization');await click('#undo');
    checks.push('Offline normalization preview, apply and export; compact source row, Main, Undo and narrow layout');
    await select('#sectionTrack',drifting.id);await click('#previewDrift');
    assert.equal(await evaluate('document.querySelector("#applyNormalization").disabled'),false,'drift removal works offline');
    await evaluate('document.querySelector("#normalizationPanel").scrollIntoView({block:"center"})');
    assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'),true);
    fs.writeFileSync(output+'/remove-drift-narrow.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await call('Emulation.setDeviceMetricsOverride',{width:1500,height:1000,deviceScaleFactor:1,mobile:false});
    await evaluate('document.querySelector("#sectionControls").scrollIntoView({block:"start"})');
    fs.writeFileSync(output+'/remove-drift-preview.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await click('#applyNormalization');
    const driftDownloads=temp+'/drift-downloads';fs.mkdirSync(driftDownloads);
    await call('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:driftDownloads});await click('#save');
    await until(()=>fs.readdirSync(driftDownloads).some(n=>n.endsWith('.zip')),'drift removal offline export');
    const driftFiles=unzip(driftDownloads+'/'+fs.readdirSync(driftDownloads).find(n=>n.endsWith('.zip')));
    assert.deepEqual(JSON.parse(driftFiles['project.json']).timeline.tracks[1].script.actions,driftRemoved);
    await click('#undo');
    checks.push('Offline drift removal preview, Apply, Undo and exported curve match the online editor; source controls fit desktop and narrow layouts');
    // UI preferences survive navigation without modifying the saved curves.
    await click('#collapseBeats');
    assert.equal(await evaluate('document.querySelector("#beatBody").hidden'),true);
    await select('#normalizationStrength','75');
    const uiBefore=structuredClone(draft);
    // Gain must retain editable detail even when the output is flat at a rail.
    await call('Page.navigate',{url:pageURL});
    await until(()=>evaluate('document.querySelectorAll("#tracks .track").length===2'),'overflow online editor');
    assert.equal(await evaluate('document.querySelector("#beatBody").hidden'),true,'Beats collapse is remembered');
    assert.equal(await evaluate('document.querySelector("#normalizationStrength").value'),'75','shared cleanup strength is remembered');
    assert.equal(await evaluate('document.querySelector("#normalizationSettings").open'),true,'shared settings disclosure is remembered');
    assert.deepEqual(draft,uiBefore,'UI preferences do not create saved edits');
    await click('#collapseBeats');await select('#normalizationStrength','100');

    await select('#sectionTrack','track_1');await click('#tracks .section-current .select-track-range');
    await evaluate('document.querySelector("#range").value="0.02"');await click('#rebuild');await flush();
    const gained=structuredClone(draft.project.timeline.tracks[1]);
    assert.ok(gained.curve_actions.some(p=>p.pos<0||p.pos>100),'gain preserves out-of-bounds measurements');
    assert.ok(gained.script.actions.every(p=>p.pos>=0&&p.pos<=100));
    assert.deepEqual(gained.script.actions,clampActions(gained.curve_actions));
    assert.equal(await evaluate('document.querySelector("#sourceOverflowHint").hidden'),false);
    await call('Page.navigate',{url:pageURL});
    await until(()=>evaluate('document.querySelectorAll("#tracks .track").length===2'),'overflow saved reload');
    await select('#sectionTrack','track_1');await click('#tracks .section-current .select-track-range');await flush();
    assert.deepEqual(draft.project.timeline.tracks[1].curve_actions,gained.curve_actions);
    const overflowTrack=draft.project.timeline.tracks[1];
    overflowTrack.curve_actions=Array.from({length:153},(_,i)=>({at:1480+i*10,pos:Math.round(110+30*Math.sin(i*Math.PI/10))}));
    overflowTrack.script.actions=clampActions(overflowTrack.curve_actions);overflowTrack.edited=true;
    draft.revision++;await evaluate('window.s3fUpdate()');await select('#sectionTrack','track_1');
    await click('#tracks .section-current .select-track-range');await flush();
    const overflowBefore=structuredClone(draft.project),fullCurve=overflowBefore.timeline.tracks[1].curve_actions;
    await evaluate('document.querySelector("#normalizationSettings").open=true');
    await select('#normalizationScope','whole');await click('#previewDrift');await flush();
    assert.deepEqual(draft.project,overflowBefore,'overflow preview is non-destructive');
    await evaluate('document.querySelector("#sectionControls").scrollIntoView({block:"start"})');
    fs.writeFileSync(output+'/source-overflow-preview.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    await click('#applyNormalization');await flush();
    const recentered=draft.project.timeline.tracks[1].curve_actions;
    assert.ok(curveValue(recentered,1930)>curveValue(recentered,1900),'the peak above 100 is still rounded after drift removal');
    assert.equal(curveValue(overflowBefore.timeline.tracks[1].script.actions,1930),100);
    assert.deepEqual(draft.project.scripts,overflowBefore.scripts);
    await click('#undo');await flush();assert.deepEqual(draft.project.timeline.tracks[1],overflowBefore.timeline.tracks[1]);
    await click('#tracks .section-current .copy-selection');await flush();
    assert.deepEqual(draft.project.timeline.tracks[1].curve_actions,fullCurve,'copying cannot truncate the source');
    assert.ok(draft.project.scripts.L0.actions.every(p=>p.pos>=0&&p.pos<=100));
    assert.equal(curveValue(draft.project.scripts.L0.actions,1930),100,'Main holds flat on the rail');
    await click('#undo');await flush();
    // Both visible sections share the expanded -50–150 ruler (first source dips to -10).
    await click('#editPoints');await select('#zoom','0');
    await evaluate(`(()=>{const c=document.querySelector('#sectionCurve'),r=c.getBoundingClientRect(),v=document.querySelector('#viewRange').dataset;
        c.dispatchEvent(new MouseEvent('dblclick',{bubbles:true,button:0,clientX:r.left+42+(2215-Number(v.start))/(Number(v.end)-Number(v.start))*(r.width-54),clientY:r.top+r.height-25-180/200*(r.height-40)}));})()`);
    await flush();
    const addedOverflow=draft.project.timeline.tracks[1].curve_actions.filter(p=>!fullCurve.some(q=>p.at===q.at));
    assert.ok(addedOverflow.some(p=>Math.abs(p.at-2215)<=3&&Math.abs(p.pos-130)<=1),`source points remain editable above 100: ${JSON.stringify({addedOverflow,active:draft.project.timeline.active,edit:await evaluate('document.querySelector("#editPoints").checked'),status:await evaluate('document.querySelector("#status").textContent')})}`);
    await click('#undo');await flush();assert.deepEqual(draft.project.timeline.tracks[1].curve_actions,fullCurve);
    await click('#editPoints');
    const overflowDownloads=temp+'/overflow-downloads';fs.mkdirSync(overflowDownloads);
    await call('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:overflowDownloads});await click('#save');
    await until(()=>fs.readdirSync(overflowDownloads).some(n=>n.endsWith('.zip')),'overflow ZIP');
    const overflowFiles=unzip(overflowDownloads+'/'+fs.readdirSync(overflowDownloads).find(n=>n.endsWith('.zip')));
    assert.deepEqual(JSON.parse(overflowFiles['project.json']).timeline.tracks[1].curve_actions,fullCurve);
    for(const [name,file] of Object.entries(overflowFiles))if(name.endsWith('.funscript'))assert.ok(JSON.parse(file).actions.every(p=>p.pos>=0&&p.pos<=100));
    fs.writeFileSync(temp+'/offline.html',overflowFiles['viewer.html']);await call('Page.navigate',{url:base+'/offline.html'});
    await until(()=>evaluate('document.querySelectorAll("#tracks .track").length===2'),'overflow offline editor');
    await select('#sectionTrack','track_1');await click('#tracks .section-current .select-track-range');
    assert.equal(await evaluate('document.querySelector("#sourceOverflowHint").hidden'),false);
    await evaluate('document.querySelector("#normalizationSettings").open=true');await select('#normalizationScope','whole');await click('#previewDrift');
    assert.equal(await evaluate('document.querySelector("#applyNormalization").disabled'),false);
    await click('#applyNormalization');await click('#undo');
    await call('Emulation.setDeviceMetricsOverride',{width:560,height:1100,deviceScaleFactor:1,mobile:false});
    await evaluate('document.querySelector("#sectionControls").scrollIntoView({block:"start"})');
    assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'),true);
    fs.writeFileSync(output+'/source-overflow-narrow.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    checks.push('Unclipped gain, saved reload, expanded source ruler and point edits, rounded drift removal, exact Undo, bounded Main copying and funscripts, offline preservation and narrow layout');
    // One-click repair edits the source only, persists estimates, and is undoable.
    draft={...draft,revision:draft.revision+1,project:JSON.parse(fs.readFileSync(temp+'/gap-project.json'))};
    draft.project.metadata.scene_cuts={times_ms:[5000]};
    timeline.info.source=structuredClone(draft.project.metadata.source);
    timeline.scene_cuts={source_id:timeline.info.source_id,times_ms:[5000]};
    initializeTimeline(draft.project);
    const offsetTrack=draft.project.timeline.tracks[0];
    offsetTrack.curve_actions=offsetTrack.curve_actions.map(p=>({...p,pos:p.pos-20}));
    offsetTrack.script.actions=clampActions(offsetTrack.curve_actions);offsetTrack.edited=true;
    await call('Page.navigate',{url:pageURL});
    await until(()=>evaluate('document.querySelectorAll("#tracks .track").length===1'),'gap fixture');
    await click('#tracks .track .select-track-range');await flush();
    const gapBefore=structuredClone(draft.project),gapTrack=gapBefore.timeline.tracks[0];
    assert.equal(await evaluate('document.querySelector(".repair-gaps").disabled'),false);
    await click('.track-lock');assert.equal(await evaluate('document.querySelector(".repair-gaps").disabled'),true);
    await click('.track-lock');await click('.repair-gaps');await flush();
    const fixed=structuredClone(draft.project),fixedTrack=fixed.timeline.tracks[0];
    assert.deepEqual(fixed.scripts,gapBefore.scripts,'Repair does not replace Main before review');
    assert.deepEqual(fixed.timeline.sources,gapBefore.timeline.sources,'Observed source data remains unchanged');
    assert.equal(fixedTrack.patterns.length,1);assert.equal(fixedTrack.patterns[0].name,'Repaired tracking gap');
    assert.ok(fixedTrack.curve_actions.filter(p=>p.at>10900&&p.at<11500).length>10);
    assert.deepEqual(fixedTrack.curve_actions.filter(p=>p.at<=10790||p.at>=11600),gapTrack.curve_actions.filter(p=>p.at<=10790||p.at>=11600));
    assert.equal(await evaluate('document.querySelector(".repair-gaps").disabled'),true,'A repair is not repeatedly applied');
    assert.equal(await evaluate('[...document.querySelectorAll(".curve-correction")].some(e=>e.textContent==="Gaps repaired · Review")'),true);
    await select('#normalizationScope','whole');await select('#normalizationStrength','100');await select('#normalizationMinSwing','5');
    for(const [mode,button] of [['drift','#previewDrift'],['level','#previewNormalization']]){
        await click(button);await flush();assert.deepEqual(draft.project.timeline.tracks[0].curve_actions,fixedTrack.curve_actions,'preview does not edit');
        await click('#applyNormalization');await flush();
        const cleaned=draft.project.timeline.tracks[0].curve_actions;
        const expected=normalizeStrokes(fixedTrack.curve_actions,{start:0,end:12000,mode,unbounded:true,protectedTimes:[5000]}).actions;
        assert.deepEqual(cleaned.filter(p=>p.at>=10400&&p.at<=11800),expected.filter(p=>p.at>=10400&&p.at<=11800),`${mode} follows the repaired curve without pinning its old baseline`);
        assert.deepEqual(draft.project.scripts,fixed.scripts);assert.deepEqual(draft.project.timeline.sources,fixed.timeline.sources);
        await click('#undo');await flush();assert.deepEqual(draft.project.timeline.tracks[0].curve_actions,fixedTrack.curve_actions);
    }
    await click('#undo');await flush();assert.deepEqual(draft.project.timeline.tracks[0].curve_actions,gapTrack.curve_actions);
    await click('.repair-gaps');await flush();
    await call('Page.navigate',{url:pageURL});await until(()=>evaluate('document.querySelector(".repair-gaps")?.disabled===true'),'saved repair reopened');
    assert.deepEqual(draft.project.timeline.tracks[0].curve_actions,fixedTrack.curve_actions);
    // The same nearby controls edit Main or the chosen source, without opening
    // the advanced pattern menu. Keyboard deletion belongs to the focused curve.
    for(const target of [null,'track_0']){
        await evaluate(`window.s3fFolderSelectRange(5100,5300,{track:${JSON.stringify(target)}})`);await flush();
        const canvas=target?'#sectionCurve':'#curve';
        await evaluate(`(async()=>{document.querySelector(${JSON.stringify(canvas)}).scrollIntoView({block:'center'});await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));})()`);
        const before=structuredClone(draft.project),get=p=>target?p.timeline.tracks[0].curve_actions:p.scripts.L0.actions;
        assert.equal(await evaluate('document.querySelector("#selectionTools").hidden'),false);
        fs.writeFileSync(output+`/selected-curve-tools-${target||'main'}.png`,Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
        await evaluate('document.querySelector("#selectionStart").dispatchEvent(new KeyboardEvent("keydown",{key:"Delete",bubbles:true,cancelable:true}))');
        await flush();assert.deepEqual(get(draft.project),get(before),'Delete in an input never deletes curve points');
        await evaluate(`document.querySelector(${JSON.stringify(canvas)}).focus()`);
        const key=target?'Backspace':'Delete';await call('Input.dispatchKeyEvent',{type:'keyDown',key,code:key,windowsVirtualKeyCode:target?8:46});
        await call('Input.dispatchKeyEvent',{type:'keyUp',key,code:key,windowsVirtualKeyCode:target?8:46});await flush();
        const expected=get(before).filter((p,i,a)=>!i||i===a.length-1||p.at<5100||p.at>5300);
        assert.deepEqual(get(draft.project),expected,'Delete reconnects retained points without changing their timing');
        if(target)assert.deepEqual(draft.project.scripts,before.scripts);else assert.deepEqual(draft.project.timeline.tracks,before.timeline.tracks);
        await click('#undoSelectionEdit');await flush();assert.deepEqual(get(draft.project),get(before));
        if(target){
            await select('#sourceLayout','rows');await click('#deleteSelectedPoints');await flush();assert.deepEqual(get(draft.project),expected);
            await click('#undoSelectionEdit');await select('#sourceLayout','sections');await flush();assert.deepEqual(get(draft.project),get(before));
        }
        await click(target?'.track-lock':'#lockMain');await flush();
        assert.equal(await evaluate('document.querySelector("#deleteSelectedPoints").disabled&&document.querySelector("#repairSelection").disabled'),true);
        await click(target?'.track-lock':'#lockMain');await flush();
        await click('#repairSelection');assert.equal(await evaluate('document.querySelector("#applySelectionRepair").hidden'),false);
        await flush();assert.deepEqual(get(draft.project),get(before),'pink repair preview leaves the curve unchanged');
        await click('#cancelSelectionRepair');await flush();assert.deepEqual(get(draft.project),get(before));
        await click('#repairSelection');await click('#applySelectionRepair');await flush();
        const repaired=get(draft.project);
        assert.deepEqual(repaired.filter(p=>p.at<5100||p.at>5300),get(before).filter(p=>p.at<5100||p.at>5300));
        for(const at of [5100,5300])assert.ok(Math.abs(curveValue(repaired,at)-curveValue(get(before),at))<=.5);
        assert.equal((target?draft.project.timeline.tracks[0]:draft.project.timeline.main.L0).patterns.at(-1).name,'Repaired selection');
        await click('#undoSelectionEdit');await flush();assert.deepEqual(get(draft.project),get(before));
        await evaluate(`window.s3fFolderSelectRange(4900,5100,{track:${JSON.stringify(target)}})`);await click('#repairSelection');await flush();
        assert.equal(await evaluate('document.querySelector("#applySelectionRepair").hidden'),true,JSON.stringify({target,cuts:draft.project.metadata.scene_cuts,selection:draft.project.timeline.selection,status:await evaluate('document.querySelector("#selectionToolStatus").textContent')}));
        assert.equal(await evaluate('document.querySelector("#selectionToolStatus").textContent.includes("scene cut")'),true);
        assert.deepEqual(get(draft.project),get(before));
    }
    await evaluate('window.s3fFolderSelectRange(0,0)');await select('#zoom','0');await click('#editPoints');await flush();
    const pointBefore=structuredClone(draft.project.scripts.L0.actions),point=pointBefore.find(p=>p.at>=6000);
    assert.ok(point,'dense fixture has the chosen point');
    await evaluate(`(()=>{const c=document.querySelector('#curve'),r=c.getBoundingClientRect(),v=document.querySelector('#viewRange').dataset;
        c.dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,button:2,clientX:r.left+42+(${point.at}-Number(v.start))/(Number(v.end)-Number(v.start))*(r.width-54),clientY:r.top+r.height-25-${point.pos}/100*(r.height-40)}));})()`);
    await flush();assert.deepEqual(draft.project.scripts.L0.actions,pointBefore.filter(p=>p.at!==point.at),'right-click deletes the nearest individual point even on a dense curve');
    await click('#undo');await click('#editPoints');await flush();assert.deepEqual(draft.project.scripts.L0.actions,pointBefore);
    await evaluate('window.s3fFolderSelectRange(10790,11600,{track:"track_0"})');await flush();
    checks.push('Nearby selection tools on Main and source rows: Delete/Backspace, input guard, exact Undo, locks, pink repair preview/cancel/apply and scene-cut guard');
    const gapDownloads=temp+'/gap-downloads';fs.mkdirSync(gapDownloads);
    await call('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:gapDownloads});await click('#save');
    await until(()=>fs.readdirSync(gapDownloads).some(n=>n.endsWith('.zip')),'repair ZIP');
    const gapFiles=unzip(gapDownloads+'/'+fs.readdirSync(gapDownloads).find(n=>n.endsWith('.zip')));
    fs.writeFileSync(temp+'/offline.html',gapFiles['viewer.html']);await call('Page.navigate',{url:base+'/offline.html'});
    await until(()=>evaluate('document.querySelectorAll("#tracks .track").length===1'),'offline repaired curve');
    await click('#deleteSelectedPoints');assert.equal(await evaluate('document.querySelector("#selectionToolStatus").textContent.startsWith("Deleted")'),true);
    await click('#undoSelectionEdit');
    await click('#previewDrift');assert.equal(await evaluate('document.querySelector("#applyNormalization").disabled'),false);
    await click('#applyNormalization');await click('#undo');
    await evaluate('document.querySelector("#patternPanel").open=true');await click('#removePattern');
    assert.equal(await evaluate('document.querySelector(".repair-gaps").disabled'),false,'Removing the saved repair restores the held gap offline');
    await click('.repair-gaps');
    assert.equal(await evaluate('document.querySelector("#status").textContent.includes("Repaired 1 tracking gap")'),true);
    await evaluate('document.querySelector(".repair-gaps").scrollIntoView({block:"center"})');
    fs.writeFileSync(output+'/repair-gaps.png',Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
    checks.push('Tracking gap repair, drift/normalization across repaired joins, locked-track guard, untouched Main and observations, exact Undo, saved reload, offline export and removable repair');
    assert.deepEqual(errors,[]);fs.writeFileSync(output+'/report.json',JSON.stringify({checks,errors},null,2));console.log(JSON.stringify({checks,errors},null,2));
}finally{ws?.close();chrome.kill('SIGTERM');await new Promise(r=>server.close(r));}
