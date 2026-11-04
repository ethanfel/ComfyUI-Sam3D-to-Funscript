// Series menu, shared stages, preview/automatic modes and existing-label controls.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import http from 'node:http';
import {spawn} from 'node:child_process';
const root=path.resolve('.'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'s3f-series-browser-')),folder='f'.repeat(32),calls=[];
const entries=[{id:'101',clip:'a'.repeat(32),name:'Start/one.mp4',author:'Creator',categories:['Start'],series:null,ignored:false,stage:{category:'Start',position:1}},
{id:'102',clip:'b'.repeat(32),name:'Finish/two.mp4',author:'',categories:['Finish'],series:null,ignored:false,stage:{category:'Finish',position:1}}];
const data={settings:{stages:[],threshold:.85,auto_create:true},authors:['Creator'],categories:['Start','Finish','Other start'],entries,series:{},job:{stage:'idle',groups:[],done:0,total:0,errors:[]}};
let authorReply={kind:'metadata',stage:'running',completed:0,total:1,errors:[]};
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const server=http.createServer(async(req,res)=>{
 const url=new URL(req.url,'http://localhost'),send=(body,type='application/json')=>{res.setHeader('Content-Type',type);res.end(typeof body==='string'?body:JSON.stringify(body));};
 if(url.pathname.endsWith('/review.html'))return send(`<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/assets/folder.css"><link rel="stylesheet" href="/assets/series-builder.css"></head><body><section id="series-panel"></section><script type="module">import {seriesBuilder} from '/assets/series-builder.mjs';window.api=seriesBuilder(document.getElementById('series-panel'),{folder:'${folder}',openClip:async id=>window.opened=id,openBrowser:()=>window.browserOpened=true});await api.activate();window.ready=true;</script></body></html>`,'text/html');
 if(url.pathname.startsWith('/assets/'))return send(fs.readFileSync(path.join(root,'assets',path.basename(url.pathname)),'utf8'),url.pathname.endsWith('.css')?'text/css':'text/javascript');
 if(url.pathname.includes('/thumbnail/'))return send('<svg xmlns="http://www.w3.org/2000/svg" width="72" height="64"><rect width="72" height="64" fill="#326f7d"/></svg>','image/svg+xml');
 let body='';for await(const chunk of req)body+=chunk;body=JSON.parse(body||'{}');const action=url.pathname.split('/').at(-1);calls.push({action,body});
 if(action==='status')return send(data);
 if(action==='progress')return send({job:data.job,metadata_job:data.metadata_job});
 if(action==='settings'){data.settings=body;return send({settings:body});}
 if(action==='start'){data.settings=body.settings;data.job={id:'job',stage:'queued',groups:[],done:0,total:1,cached:0,errors:[],progress:'Waiting in ComfyUI queue.'};return send({job:data.job});}
 if(action==='stop'){data.job.stage='stopped';return send({job:data.job});}
 if(action==='retry'){data.job.stage='queued';return send({job:data.job});}
 if(action==='create'){const group=data.job.groups.find(g=>g.id===body.groups[0]);group.saved_name='Creator · Series 1';for(const [index,e] of entries.entries())data.series[e.id]=e.series={name:group.saved_name,number:index+1};return send({created:[group.saved_name]});}
 if(action==='series'){if(body.enabled)data.series[body.id]={name:body.name,number:body.number};else delete data.series[body.id];return send({series:data.series[body.id]||null});}
 if(action==='authors'){data.metadata_job=authorReply;return send(data.metadata_job);}
 res.statusCode=404;send('Unknown fixture route');
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const base=`http://127.0.0.1:${server.address().port}`;
const profile=path.join(temp,'chrome'),chrome=spawn('/opt/google/chrome/chrome',['--headless','--no-sandbox','--disable-gpu','--disable-dev-shm-usage','--no-first-run','--remote-debugging-port=0',`--user-data-dir=${profile}`,'about:blank'],{stdio:'ignore'});
async function until(fn,label){for(let n=0;n<200;n++){if(await fn())return;await pause(50);}throw Error('Timeout: '+label);}
let ws,port;const errors=[];
try{
 await until(()=>{try{port=fs.readFileSync(path.join(profile,'DevToolsActivePort'),'utf8').split('\n')[0];return port;}catch{return false;}},'Chrome');
 const target=(await(await fetch(`http://127.0.0.1:${port}/json`)).json()).find(t=>t.type==='page');ws=new WebSocket(target.webSocketDebuggerUrl);await new Promise(resolve=>ws.addEventListener('open',resolve,{once:true}));let sequence=0;const pending=new Map();
 ws.addEventListener('message',event=>{const value=JSON.parse(event.data);if(value.id){pending.get(value.id)(value);pending.delete(value.id);}else if(value.method==='Runtime.exceptionThrown')errors.push(value.params.exceptionDetails);});
 const call=(method,params={})=>new Promise((resolve,reject)=>{const id=++sequence;pending.set(id,m=>m.error?reject(Error(JSON.stringify(m.error))):resolve(m.result));ws.send(JSON.stringify({id,method,params}));});
 const inspect=async expression=>{const result=await call('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true,userGesture:true});if(result.exceptionDetails)throw Error(JSON.stringify(result.exceptionDetails));return result.result.value;};
 const click=id=>inspect(`document.getElementById('sb-${id}').click()`),input=(id,value)=>inspect(`document.getElementById('sb-${id}').value=${JSON.stringify(value)};document.getElementById('sb-${id}').dispatchEvent(new Event('input'))`);
 const idle=()=>until(()=>inspect(`!document.getElementById('sb-refresh').disabled`),'UI idle');
 const stage=(name,value)=>inspect(`(()=>{const input=document.querySelector('[aria-label="Order for ${name}"]');input.value=${JSON.stringify(value)};input.dispatchEvent(new Event('input'));})()`);
 await call('Runtime.enable');await call('Page.enable');await call('Emulation.setDeviceMetricsOverride',{width:1600,height:1000,deviceScaleFactor:1,mobile:false});
 await call('Page.navigate',{url:base+'/sam3d_funscript/assets/review.html'});await until(()=>inspect('window.ready'),'UI');
 assert.equal(await inspect(`document.querySelectorAll('#sb-stages input').length`),3);
 assert.equal(await inspect(`document.getElementById('sb-start').disabled`),true);
 assert.match(await inspect(`document.getElementById('sb-counts').textContent`),/Choose category order numbers/);
 await stage('Start','1');await stage('Finish','1');await click('auto');
 assert.equal(await inspect(`document.getElementById('sb-start').textContent`),'Find matching series');
 assert.equal(await inspect(`document.getElementById('sb-start').disabled`),true,'One known author clip cannot form a pair');
 const statusCount=calls.filter(c=>c.action==='status').length;
 await click('authors');await idle();
 assert.equal(await inspect(`document.getElementById('sb-authors').disabled`),true);
 assert.match(await inspect(`document.getElementById('sb-message').textContent`),/Refreshing author metadata · 0\/1 checked/);
 await until(()=>calls.some(c=>c.action==='progress'),'Author progress polling without a series job');
 assert.equal(calls.filter(c=>c.action==='status').length,statusCount,'Running author polls do not rescan the library');
 entries[1].author='Creator';data.metadata_job={...data.metadata_job,stage:'complete',completed:1};
 await until(()=>inspect(`!document.getElementById('sb-start').disabled`),'Author completion updates eligible clips automatically');
 assert.equal(calls.filter(c=>c.action==='status').length,statusCount+1,'Completion refreshes the library once');
 assert.match(await inspect(`document.getElementById('sb-message').textContent`),/Author metadata refresh finished · 1\/1 checked/);
 assert.equal(await inspect(`document.getElementById('sb-auto').checked`),false,'Author completion keeps unsaved options');
 assert.equal(await inspect(`document.querySelector('[aria-label="Order for Finish"]').value`),'1','Author completion keeps unsaved category order');
 assert.match(await inspect(`document.getElementById('sb-counts').textContent`),/2 eligible clips · 1 same-author comparisons/);
 await input('category-search','Start');assert.equal(await inspect(`document.querySelectorAll('#sb-stages input').length`),2);
 await click('refresh');await idle();assert.equal(await inspect(`document.querySelector('[aria-label="Order for Start"]').value`),'1');
 await call('Page.reload');await until(()=>inspect('window.ready'),'Reloaded UI');
 assert.equal(await inspect(`document.querySelector('[aria-label="Order for Finish"]').value`),'1','Unsaved shared stages survive a page refresh');
 await click('start');await idle();assert.deepEqual(calls.findLast(c=>c.action==='start').body.settings.stages.map(s=>s.position),[1,1]);
 assert.equal(calls.findLast(c=>c.action==='start').body.settings.auto_create,false);
 assert.equal(await inspect(`document.getElementById('sb-threshold').disabled`),true);
 await click('stop');await idle();assert.equal(await inspect(`document.getElementById('sb-retry').hidden`),false);
 await click('retry');await idle();assert.equal(data.job.stage,'queued');
 data.job={...data.job,stage:'complete',done:1,progress:'1 group found.',groups:[{id:'group',author:'Creator',score:.95,reason:'Same jacket and window.',items:entries}]};
 await until(()=>inspect(`!!document.querySelector('#sb-results [data-create]')`),'Finished match results');
 assert.match(await inspect(`document.getElementById('sb-results').textContent`),/Order 1 · Finish/);
 await inspect(`document.querySelector('#sb-results .sb-clip-link').click()`);assert.equal(await inspect('window.opened'),entries[0].clip);
 await inspect(`document.querySelector('#sb-results [data-create]').click()`);await idle();assert.equal(Object.keys(data.series).length,2);
 assert.match(await inspect(`document.getElementById('sb-saved').textContent`),/Creator · Series 1/);
 await inspect(`document.querySelector('#sb-saved details').open=true;document.querySelector('#sb-saved input').value=4;document.querySelector('#sb-saved .sb-clip-actions button').click()`);await idle();
 assert.equal(calls.findLast(c=>c.action==='series').body.number,4);
 await inspect(`document.querySelector('#sb-saved details').open=true;document.querySelectorAll('#sb-saved .sb-clip-actions button')[1].click()`);await idle();assert.equal(Object.keys(data.series).length,1);
 await click('auto');await click('save');await idle();assert.equal(data.settings.auto_create,true);
 authorReply={kind:'metadata',stage:'complete',completed:1,total:1,errors:[{id:'103',error:'Unavailable or not accessible on this site.'}]};
 await click('authors');await idle();
 assert.equal(await inspect(`document.getElementById('sb-authors').disabled`),false,'An immediately finished refresh leaves retry enabled');
 assert.match(await inspect(`document.getElementById('sb-message').textContent`),/refresh finished.*1 need attention/);
 assert.equal(await inspect(`document.getElementById('sb-errors').hidden`),false);
 assert.match(await inspect(`document.getElementById('sb-errors').textContent`),/Civitai 103: Unavailable or not accessible/);
 await call('Page.reload');await until(()=>inspect('window.ready'),'Reloaded completed author result');
 assert.match(await inspect(`document.getElementById('sb-message').textContent`),/refresh finished.*1 need attention/);
 await click('download');assert.equal(await inspect('window.browserOpened'),true);
 fs.writeFileSync(path.join(temp,'desktop.png'),Buffer.from((await call('Page.captureScreenshot',{format:'png',captureBeyondViewport:true})).data,'base64'));
 await call('Emulation.setDeviceMetricsOverride',{width:700,height:1000,deviceScaleFactor:1,mobile:false});assert.equal(await inspect('document.documentElement.scrollWidth<=innerWidth'),true);
 fs.writeFileSync(path.join(temp,'narrow.png'),Buffer.from((await call('Page.captureScreenshot',{format:'png',captureBeyondViewport:true})).data,'base64'));
 authorReply={kind:'metadata',stage:'running',completed:0,total:1,errors:[]};
 await click('authors');await idle();
 await inspect('api.deactivate()');const count=calls.length;await pause(3200);assert.equal(calls.length,count,'Hidden tab stops author polling');
 assert.deepEqual(errors,[]);console.log('Series browser tests passed. Screenshots: '+temp);
}finally{ws?.close();chrome.kill();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}
