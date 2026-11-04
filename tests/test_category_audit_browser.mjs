// Headless browser coverage with neutral media and a mocked category API.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import http from 'node:http';
import {spawn,spawnSync} from 'node:child_process';

const temp=fs.mkdtempSync(path.join(os.tmpdir(),'s3f-audit-browser-')),folder='f'.repeat(32),calls=[],root=path.resolve('.');
const mediaPath=path.join(temp,'neutral.mp4');
assert.equal(spawnSync('ffmpeg',['-v','error','-f','lavfi','-i','color=c=0x35675c:size=480x270:rate=10','-t','8','-c:v','libx264','-pix_fmt','yuv420p','-movflags','+faststart',mediaPath]).status,0);
const media=fs.readFileSync(mediaPath);let supportsUnreviewed=true,mediaRequests=0,job={stage:'idle',items:[],proposals:[]},history=[],options={mode:'audit',discover:false,parent:'Nature',minimum:5,auto_create:false};
const sample={clip:'a'.repeat(32),name:'walk.mp4',state:'done',current:['Nature/Other'],proposed:'Nature/Walk',change:true,review:{actionable:true,category:'walk',clear:true,confidence:.98,reason:'The visible action matches walking.',observation:'Walking outdoors.',supported_tags:['walking'],tag_changes:[{tag:'indoors',action:'remove',reason:'The scene is outside.'}]}};
const server=http.createServer(async(req,res)=>{
    const url=new URL(req.url,'http://localhost'),send=(value,type='application/json')=>{res.setHeader('Content-Type',type);res.end(typeof value==='string'?value:JSON.stringify(value));};
    if(url.pathname==='/favicon.ico'){res.statusCode=204;return res.end();}
    if(url.pathname.endsWith('/test.html'))return send(`<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/assets/folder.css"><link rel="stylesheet" href="/assets/category-manager.css"></head><body><section id="audit"></section><script type="module">import {categoryAudit} from '/assets/category-audit.mjs';window.changed=0;window.api=categoryAudit(document.getElementById('audit'),{folder:'${folder}',scope:()=>[{clip:'selected'}],categories:()=>[{path:'Nature'},{path:'Disabled',enabled:false},{path:'Unsaved',draftKey:'new'}],changed:async()=>window.changed++});api.activate();window.ready=true;</script></body></html>`,'text/html');
    if(url.pathname.startsWith('/assets/'))return send(fs.readFileSync(path.join(root,'assets',path.basename(url.pathname)),'utf8'),url.pathname.endsWith('.css')?'text/css':'text/javascript');
    if(url.pathname.includes('/thumbnail/'))return send('<svg xmlns="http://www.w3.org/2000/svg" width="480" height="270"><rect width="480" height="270" fill="#35675c"/></svg>','image/svg+xml');
    if(url.pathname.includes('/local/')){mediaRequests++;const range=/bytes=(\d+)-(\d*)/.exec(req.headers.range||''),start=range?Number(range[1]):0,end=range&&range[2]?Math.min(Number(range[2]),media.length-1):media.length-1;
        res.writeHead(range?206:200,{'Content-Type':'video/mp4','Accept-Ranges':'bytes','Content-Length':end-start+1,...(range?{'Content-Range':`bytes ${start}-${end}/${media.length}`}:{})});return res.end(media.subarray(start,end+1));}
    let data='';for await(const chunk of req)data+=chunk;
    const action=url.pathname.split('/').at(-1),body=JSON.parse(data||'{}');calls.push({action,body});
    if(action==='audit_status')return send({job,history,settings:options,capabilities:{unreviewed_filter:supportsUnreviewed}});
    if(action==='audit_start'){options=body.settings;job={id:'job',stage:'queued',settings:options,progress:'Waiting',items:[],proposals:[],total:2,done:0,cached:0};return send({job});}
    if(action==='audit_stop'){job.stage='stopped';return send({job});}
    if(action==='audit_refine'){job.stage='queued';return send({job});}
    if(action==='audit_assign'){const item=job.items.find(i=>i.clip===body.clip);item.applied=true;item.manual_path=body.path;return send({assigned:body.path,history_id:'manual'});}
    if(action==='audit_retry'){job.stage='queued';return send({job});}
    if(action==='audit_apply'){for(const item of job.items)if(body.clips.includes(item.clip))item.applied=true;history=[{id:'history',kind:'assignments',count:body.clips.length,created_at:1,undone:false}];return send({applied:body.clips,conflicts:[]});}
    if(action==='audit_undo'){history[0].undone=true;for(const item of job.items)item.applied=false;return send({undone:body.history});}
    if(action==='audit_create'){job.proposals[0].created='created';return send({created:{path:job.proposals[0].path},assigned:5});}
    res.statusCode=404;send('unknown');
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
const profile=path.join(temp,'chrome'),chrome=spawn('/opt/google/chrome/chrome',['--headless','--no-sandbox','--disable-gpu','--disable-dev-shm-usage','--no-first-run','--remote-debugging-port=0',`--user-data-dir=${profile}`,'about:blank'],{stdio:'ignore'});
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function until(fn,label){for(let i=0;i<200;i++){if(await fn())return;await pause(50);}throw Error('Timeout: '+label);}
let ws,port;const errors=[];
try{
    await until(()=>{try{port=fs.readFileSync(path.join(profile,'DevToolsActivePort'),'utf8').split('\n')[0];return port;}catch{return false;}},'Chrome');
    const target=(await(await fetch(`http://127.0.0.1:${port}/json`)).json()).find(t=>t.type==='page');
    ws=new WebSocket(target.webSocketDebuggerUrl);await new Promise(resolve=>ws.addEventListener('open',resolve,{once:true}));let sequence=0;const pending=new Map();
    ws.addEventListener('message',event=>{const value=JSON.parse(event.data);if(value.id){pending.get(value.id)(value);pending.delete(value.id);}else if(value.method==='Runtime.exceptionThrown')errors.push(value.params.exceptionDetails);});
    const call=(method,params={})=>new Promise((resolve,reject)=>{const id=++sequence;pending.set(id,m=>m.error?reject(Error(JSON.stringify(m.error))):resolve(m.result));ws.send(JSON.stringify({id,method,params}));});
    const inspect=async expression=>{const result=await call('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true,userGesture:true});if(result.exceptionDetails)throw Error(JSON.stringify(result.exceptionDetails));return result.result.value;};
    const click=name=>inspect(`document.querySelector('[data-ca="${name}"]').click()`),input=(name,value)=>inspect(`document.querySelector('[data-ca="${name}"]').value=${JSON.stringify(value)}`);
    const sync=async()=>{await inspect(`document.querySelector('.ca-panel').open=false`);await pause(70);await inspect(`document.querySelector('.ca-panel').open=true`);await pause(150);};
    await call('Runtime.enable');await call('Page.enable');await call('Emulation.setDeviceMetricsOverride',{width:1450,height:1100,deviceScaleFactor:1,mobile:false});
    await call('Page.navigate',{url:`http://127.0.0.1:${server.address().port}/sam3d_funscript/assets/test.html`});await until(()=>inspect('window.ready'),'UI');
    assert.equal(calls.length,0,'Closed panel does not poll');await sync();
    assert.equal(await inspect(`document.querySelector('[data-ca="mode"]').value`),'audit','Saved review mode restored');
    assert.equal(await inspect(`document.querySelector('[data-ca="auto"]').checked`),false);
    assert.equal(await inspect(`document.querySelector('[data-ca=unreviewed]').checked`),true,'New arrivals only is the default for older saved settings');
    assert.equal(await inspect(`document.querySelector('[data-ca=force]').disabled`),true,'Force recheck cannot silently override new arrivals only');
    supportsUnreviewed=false;await sync();
    assert.equal(await inspect(`document.querySelector('[data-ca=start]').disabled&&!document.querySelector('[data-ca=unreviewed-status]').hidden`),true,'Old servers cannot silently review everything');
    supportsUnreviewed=true;await sync();
    await click('discover');await input('parent','');await click('start');
    await until(()=>inspect(`document.querySelector('[data-ca=message]').textContent.includes('Under category')`),'missing parent guidance');
    assert.equal(calls.some(c=>c.action==='audit_start'),false,'Missing parent is caught before submitting');
    assert.equal(await inspect(`document.querySelector('.ca-options').open&&document.activeElement===document.querySelector('[data-ca=parent]')`),true,'Open and focus the destination picker');
    await inspect(`document.querySelector('[data-ca=parent]').click()`);
    assert.deepEqual(await inspect(`[...document.querySelectorAll('.category-picker-menu [role=option] strong')].map(e=>e.textContent)`),['Disabled','Nature'],'Existing folders and disabled rules are available; unsaved drafts are excluded');
    await input('parent','New folder');await inspect(`document.querySelector('[data-ca=parent]').dispatchEvent(new Event('input',{bubbles:true}))`);
    assert.equal(await inspect(`document.querySelectorAll('.category-picker-new').length`),0,'Destination picker does not offer to create an unsaved parent');
    await input('parent','Nature');await inspect(`document.querySelector('[data-ca=parent]').dispatchEvent(new Event('input',{bubbles:true}));document.querySelector('.category-picker-menu [role=option]').click()`);
    await until(()=>inspect(`!document.querySelector('[data-ca=start]').disabled`),'parent selection');
    await click('start');await until(()=>calls.some(c=>c.action==='audit_start'),'start');
    assert.equal(calls.find(c=>c.action==='audit_start').body.settings.parent,'Nature');
    assert.equal(calls.find(c=>c.action==='audit_start').body.settings.only_unreviewed,true);
    assert.equal(calls.find(c=>c.action==='audit_start').body.force,false);
    assert.equal(calls.find(c=>c.action==='audit_start').body.clip_ids,undefined,'Whole library includes already sorted clips');
    await until(()=>inspect(`!document.querySelector('[data-ca="stop"]').disabled`),'start completed');
    assert.equal(await inspect(`document.querySelector('[data-ca=message]').textContent`),'','Batch progress is shown only once');
    await click('stop');await until(()=>inspect(`!document.querySelector('[data-ca="resume"]').hidden`),'stopped');
    await until(()=>inspect(`!document.querySelector('[data-ca="resume"]').disabled`),'stop completed');
    await click('resume');await until(()=>calls.some(c=>c.action==='audit_retry'),'resume');await pause(150);
    job.stage='complete';job.done=2;job.progress='Finished';job.items=[structuredClone(sample),{...structuredClone(sample),clip:'b'.repeat(32),name:'unclear.mp4',review:{...sample.review,actionable:false,clear:false,confidence:.6}}];
    await sync();assert.equal(await inspect(`document.querySelectorAll('.ca-result').length`),2);assert.equal(mediaRequests,0);
    await inspect(`document.querySelector('.ca-media button').click()`);await until(()=>inspect(`document.querySelector('.ca-media video')?.readyState>=2`),'inline playback');
    await inspect(`window.player=document.querySelector('.ca-media video');player.pause();player.currentTime=2`);await sync();
    assert.deepEqual(await inspect(`({same:document.querySelector('.ca-media video')===player,time:player.currentTime})`),{same:true,time:2},'Polling preserves video and playhead');
    await click('select');assert.equal(await inspect(`document.querySelectorAll('.ca-result input:checked').length`),1,'Uncertain review cannot be auto-applied');
    await click('apply');await until(()=>calls.some(c=>c.action==='audit_apply'),'apply');await pause(100);
    assert.deepEqual(calls.find(c=>c.action==='audit_apply').body.clips,[sample.clip]);
    await inspect(`document.querySelector('[data-ca="history"]').parentElement.open=true;document.querySelector('[data-ca="history"] button').click()`);await until(()=>calls.some(c=>c.action==='audit_undo'),'undo');
    await until(()=>inspect(`!document.querySelector('[data-ca=refine]').disabled`),'refine enabled');
    assert.equal(await inspect(`document.querySelector('.ca-tag-changes').textContent.includes('indoors')`),true,'Tag changes are visible before apply');
    await click('refine');await until(()=>calls.some(c=>c.action==='audit_refine'),'refine');
    assert.deepEqual(calls.find(c=>c.action==='audit_refine').body.settings,{tag_corrections:true,confidence:.8});
    await until(()=>inspect(`!document.querySelector('[data-ca=stop]').disabled`),'refine queued');
    await click('stop');await until(()=>inspect(`!document.querySelectorAll('.ca-result .category-picker input')[1].disabled`),'manual assignment enabled');
    await inspect(`document.querySelectorAll('.ca-result .category-picker input')[1].scrollIntoView({block:'center'});document.querySelectorAll('.ca-result .category-picker input')[1].focus();document.querySelectorAll('.ca-result .category-picker input')[1].click()`);
    assert.equal(await inspect(`[...document.querySelectorAll('.ca-result .category-picker-menu [role=option] strong')].some(e=>e.textContent==='Disabled')`),true,'Manual correction offers all existing categories');
    await inspect(`const menu=document.querySelectorAll('.ca-result .category-picker-menu')[1];[...menu.querySelectorAll('[role=option]')].find(e=>e.querySelector('strong').textContent==='Disabled').click();document.querySelectorAll('.ca-result .ca-toolbar button:last-child')[1].click()`);
    await until(()=>calls.some(c=>c.action==='audit_assign'),'manual correction');
    assert.deepEqual(calls.find(c=>c.action==='audit_assign').body,{job:'job',clip:'b'.repeat(32),path:'Disabled'});
    await until(()=>inspect(`document.querySelectorAll('.ca-result')[1].textContent.includes('Assigned manually → Disabled')`),'manual assignment label');
    job.stage='complete';
    job.settings.discover=true;job.proposals=[{id:'p',path:'Nature/Walk',reason:'Repeated walking scenes.',ready:true,issues:[],matches:[sample.clip],distinct:[sample.clip],verified:{[sample.clip]:{matches:true,confidence:.98}},overlaps:[],rule:{tags_all:['walking']}}];
    await sync();assert.equal(await inspect(`document.querySelector('[data-create]').textContent`),'Create category & assign verified clips');
    await inspect(`document.querySelector('[data-create]').click()`);await until(()=>calls.some(c=>c.action==='audit_create'),'create');
    await pause(150);assert.equal(await inspect(`document.querySelector('[data-create]').disabled`),true);
    job.items=[{...structuredClone(sample),proposed:null,change:false,review:{...sample.review,category:null,actionable:false,confidence:.96,clear:true,validation_version:2,validation_error:'Nature requires at least one tag: outdoors',suggested_category:'Nature',tag_changes:[]}}];
    job.proposals=[];await sync();
    let text=await inspect(`document.querySelector('.ca-result').textContent`);
    assert.ok(text.includes('Needs correction')&&text.includes('96% model confidence')&&text.includes('Nature requires at least one tag: outdoors'));
    assert.ok(!text.includes('unclear frames')&&!text.includes('0% model confidence'),'Validation rejection preserves model assessment');
    assert.equal(await inspect(`document.querySelector('.ca-result .category-picker input').value`),'Nature','Proposed category remains available for manual correction');
    await inspect(`[...document.querySelectorAll('.ca-result button')].find(b=>b.textContent==='Retry correction').click()`);
    await until(()=>calls.some(c=>c.action==='audit_refine'&&c.body.clip_ids),'single clip retry');
    assert.deepEqual(calls.find(c=>c.action==='audit_refine'&&c.body.clip_ids).body.clip_ids,[sample.clip]);
    await until(()=>inspect(`!document.querySelector('[data-ca=stop]').disabled`),'retry queued');
    await click('stop');await until(()=>inspect(`document.querySelector('[data-ca=stop]').hidden`),'retry stopped');
    job.items[0].review={...sample.review,category:null,actionable:false,confidence:0,clear:false,reason:'The model did not choose an eligible category after retry. Visible walking.'};
    await sync();text=await inspect(`document.querySelector('.ca-result').textContent`);
    assert.ok(text.includes('Original confidence unavailable')&&!text.includes('0% model confidence')&&!text.includes('unclear frames'),'Legacy rejected results do not claim fabricated uncertainty');
    job.stage='complete';job.items=[{...structuredClone(sample),review:{...sample.review,tag_changes:[],visual_override:true,overridden_tag_rules:['Nature requires at least one tag: outdoors']}}];
    await sync();text=await inspect(`document.querySelector('.ca-result').textContent`);
    assert.ok(text.includes('Visual match overrides tag metadata'),'Visual override is distinguished from a failed correction');
    assert.equal(await inspect(`document.querySelector('.ca-result input[type=checkbox]').disabled`),false,'Clear visual override is selectable despite tag mismatch');
    job.skipped_reviewed=35;await sync();
    assert.ok(await inspect(`document.querySelector('[data-ca=progress]').textContent.includes('35 already visually reviewed')`),'Skipped reviews are counted separately');
    await click('unreviewed');await click('force');await input('scope','scope');await click('discover');
    await click('start');await until(()=>calls.filter(c=>c.action==='audit_start').length===2,'explicit recheck');
    const rerun=calls.filter(c=>c.action==='audit_start').at(-1).body;
    assert.equal(rerun.settings.only_unreviewed,false);assert.equal(rerun.force,true);assert.deepEqual(rerun.clip_ids,['selected']);
    await until(()=>inspect(`!document.querySelector('[data-ca=stop]').disabled`),'recheck queued');await click('stop');
    await until(()=>inspect(`document.querySelector('[data-ca=stop]').hidden`),'recheck stopped');
    await click('unreviewed');assert.equal(await inspect(`document.querySelector('[data-ca=force]').checked`),false,'Re-enabling new arrivals clears force');
    const shot=await call('Page.captureScreenshot',{format:'png'});fs.writeFileSync(path.join(temp,'review.png'),Buffer.from(shot.data,'base64'));
    await call('Emulation.setDeviceMetricsOverride',{width:470,height:950,deviceScaleFactor:1,mobile:false});
    assert.equal(await inspect(`document.documentElement.scrollWidth<=innerWidth+2`),true,'Narrow layout fits viewport');
    await inspect('api.deactivate()');const count=calls.length;await pause(4200);assert.equal(calls.length,count,'Inactive tab stops polling');
    assert.deepEqual(errors,[]);console.log('Visual category review browser tests passed. Screenshots: '+temp);
}finally{ws?.close();chrome.kill();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}
