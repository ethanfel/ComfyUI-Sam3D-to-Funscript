import assert from 'node:assert/strict';
import fs from 'node:fs';import path from 'node:path';import os from 'node:os';import http from 'node:http';import {spawn} from 'node:child_process';
const root=path.resolve('.'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'s3f-upload-key-')),folder='f'.repeat(32),other='a'.repeat(32),key='synthetic-session-encryption-key',calls=[];
let failUpload=false;
let state={repo:'tester/Example',video_metadata:true,encryption_supported:true,encryption_available:true,encrypted_video_uploads:true,categories:['Example'],available:true,authenticated:true,busy:false,job:{stage:'idle'},last_upload:null};
const server=http.createServer(async(req,res)=>{
 const url=new URL(req.url,'http://localhost'),send=(body,type='application/json')=>{res.setHeader('Content-Type',type);res.end(typeof body==='string'||Buffer.isBuffer(body)?body:JSON.stringify(body));};
 if(url.pathname.endsWith('/review.html')){
  let html=fs.readFileSync(path.join(root,'assets/folder.html'),'utf8').match(/<details id="dataset-panel"[\s\S]*?<\/details>/)[0];
  if(url.searchParams.has('legacy'))html=html.replace(/<button id="dataset-forget-key"[^>]*>[^<]*<\/button>/,'').replace('id="dataset-key-memory"','');
  return send(`${html}<script type="module">import {folderUpload} from '/assets/folder-upload.mjs';${url.searchParams.has('blocked')?`Object.defineProperty(window,'sessionStorage',{get(){throw new DOMException('Blocked','SecurityError')}});`:''}document.getElementById('dataset-panel').hidden=false;window.saves=0;window.upload=folderUpload({folder:'${url.searchParams.get('folder')||folder}',async saveEdits(){window.saves++;}});upload.render(true,false);window.ready=true;</script>`,'text/html');
 }
 if(url.pathname.startsWith('/assets/'))return send(fs.readFileSync(path.join(root,'assets',path.basename(url.pathname))),'text/javascript');
 if(req.method!=='POST'){res.statusCode=404;return send('Not found','text/plain');}
 let body='';for await(const part of req)body+=part;body=JSON.parse(body);const action=url.pathname.split('/').at(-1);calls.push({action,body});
 if(action==='dataset_upload'){
  if(failUpload){res.statusCode=409;return send('Simulated upload failure','text/plain');}
  if(body.cleanup){
   state={...state,job:{stage:body.cleanup==='apply'?'cleaned':'cleanup_ready',cleanup:body.cleanup,repo:body.repo,
    result:{token:'c'.repeat(64),files:['missing-index.json'],missing:[{kind:'public',name:'Civitai 123'}],public_clips:1,media_files:0,protected_media:0,deleted_files:1,
     ...(body.cleanup==='apply'?{commit:'cleanup-commit',video_index:'bundles/'+'d'.repeat(32)+'.s3fenc'}:{})}}};
   return send(state);
  }
  const job={stage:body.simulate?'simulated':'complete',repo:body.repo,started_at:new Date().toISOString(),finished_at:new Date().toISOString(),encrypted:body.encrypted===true,videos:body.videos===true,result:body.videos?{video_files:3,checked:3,uploaded:body.simulate?0:2,unchanged:body.simulate?0:1,commit:'test-commit',video_index:'bundles/'+'a'.repeat(32)+'.s3fenc'}:{videos:1,variants:1,scripts:1}};
  if(body.include_videos)Object.assign(job,{combined:true,videos:true,phase:'videos',script_result:{videos:1,uploaded_files:1,unchanged_files:5},result:{video_files:3,checked:3,uploaded:0,unchanged:3,commit:'combined-commit'}});
  state={...state,job,last_upload:body.simulate?state.last_upload:job};
 }
 send(state);
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const base=`http://127.0.0.1:${server.address().port}`;
const profile=path.join(temp,'chrome'),chrome=spawn('/opt/google/chrome/chrome',['--headless','--no-sandbox','--disable-gpu','--disable-dev-shm-usage','--no-first-run','--remote-debugging-port=0',`--user-data-dir=${profile}`,'about:blank'],{stdio:'ignore'});
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function until(fn,label){for(let n=0;n<160;n++){if(await fn())return;await pause(50);}throw Error('Timeout: '+label);}
let ws,port;const errors=[];
try{
 await until(()=>{try{port=fs.readFileSync(path.join(profile,'DevToolsActivePort'),'utf8').split('\n')[0];return port;}catch{return false;}},'Chrome');
 const target=(await(await fetch(`http://127.0.0.1:${port}/json`)).json()).find(value=>value.type==='page');
 ws=new WebSocket(target.webSocketDebuggerUrl);await new Promise(resolve=>ws.addEventListener('open',resolve,{once:true}));let sequence=0;const pending=new Map();
 ws.addEventListener('message',event=>{const message=JSON.parse(event.data);if(message.id){pending.get(message.id)(message);pending.delete(message.id);}else if(message.method==='Runtime.exceptionThrown')errors.push(message.params.exceptionDetails);});
 const call=(method,params={})=>new Promise((resolve,reject)=>{const id=++sequence;pending.set(id,message=>message.error?reject(Error(JSON.stringify(message.error))):resolve(message.result));ws.send(JSON.stringify({id,method,params}));});
 const inspect=async expression=>{const result=await call('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true,userGesture:true});if(result.exceptionDetails)throw Error(JSON.stringify(result.exceptionDetails));return result.result.value;};
 await call('Runtime.enable');await call('Page.enable');await call('Emulation.setDeviceMetricsOverride',{width:1200,height:800,deviceScaleFactor:1,mobile:false});
 const page=base+'/sam3d_funscript/assets/review.html';
 const go=async suffix=>{await call('Page.navigate',{url:page+(suffix||'')});await until(()=>inspect('window.ready'),'upload page');await until(()=>inspect(`document.getElementById('dataset-auth').textContent.startsWith('Using')`),'upload status');};
 const click=id=>inspect(`document.getElementById('dataset-${id}').click()`);
 const choose=(id,value)=>inspect(`document.getElementById('dataset-${id}').value=${JSON.stringify(value)};document.getElementById('dataset-${id}').dispatchEvent(new Event('change'))`);
 const type=(id,value)=>inspect(`document.getElementById('dataset-${id}').value=${JSON.stringify(value)};document.getElementById('dataset-${id}').dispatchEvent(new Event('input'))`);
 const value=id=>inspect(`document.getElementById('dataset-${id}').value`);
 const configure=async()=>{await choose('mode','encrypted');await choose('category','Example');};
 const submit=async simulate=>{const before=calls.filter(c=>c.action==='dataset_upload').length;await click(simulate?'simulate':'upload');await until(()=>calls.filter(c=>c.action==='dataset_upload').length>before,'upload request');await until(()=>inspect(`!document.getElementById('dataset-upload').disabled`),'upload finished');};
 await go();await configure();assert.equal(await value('key'),'');
 await type('key',key);await type('key-confirm',key);
 assert.equal(await inspect(`sessionStorage.getItem('s3f-dataset-key:${folder}')`),key);
 assert.equal(await inspect(`Object.values(localStorage).includes(${JSON.stringify(key)})`),false,'Key must never be written to persistent localStorage');
 await submit(true);await submit(true);
 assert.equal(await value('key'),key);assert.equal(await value('key-confirm'),key);assert.equal(await inspect('window.saves'),0,'Simulations do not save editor state');
 failUpload=true;await submit(false);assert.equal(await value('key'),key);assert.equal(await inspect(`document.getElementById('dataset-progress').textContent`),'Simulated upload failure');
 failUpload=false;await submit(false);assert.equal(await value('key'),key);
 assert.match(await inspect(`document.getElementById('dataset-progress').textContent`),/^Encrypted upload complete/);
 assert.match(await inspect(`document.getElementById('dataset-result').textContent`),/^Open uploaded dataset · encrypted/);
 state={...state,job:{stage:'error',encrypted:true,started_at:'later-attempt',error:'Synthetic rejected upload'}};
 await click('refresh');await until(()=>inspect(`document.getElementById('dataset-progress').textContent.includes('Synthetic rejected upload')`),'failed job status');
 assert.equal(await inspect(`document.getElementById('dataset-progress').textContent`),'Encrypted upload failed · Synthetic rejected upload');
 assert.match(await inspect(`document.getElementById('dataset-result').textContent`),/^Previous successful upload · encrypted/);
 assert.equal(await value('key'),key,'Polling an upload failure keeps the key for retry');
 assert.ok(calls.filter(c=>c.action==='dataset_upload').every(c=>c.body.encryption_key===key));
 await choose('mode','public');await submit(false);
 const publicRequest=calls.filter(c=>c.action==='dataset_upload').at(-1).body;
 assert.equal(Object.hasOwn(publicRequest,'encryption_key'),false);assert.equal(Object.hasOwn(publicRequest,'category'),false);
 // Every video upload uses encryption, even with public scripts/metadata selected.
 assert.equal(await inspect(`document.getElementById('dataset-encryption').hidden`),false,'Video key is accessible while scripts and metadata are public');
 assert.equal(await inspect(`document.getElementById('dataset-category').closest('label').hidden`),true);
 const videoSaves=await inspect('window.saves');
 await click('video-upload');await until(()=>inspect(`document.getElementById('dataset-progress').textContent.startsWith('Encrypted video upload complete')`),'encrypted video upload');
 let videoRequest=calls.filter(c=>c.action==='dataset_upload').at(-1).body;
 assert.equal(videoRequest.videos,true);assert.equal(videoRequest.encrypted,true);assert.equal(videoRequest.encryption_key,key);
 assert.equal(Object.hasOwn(videoRequest,'category'),false,'Category selection must never restrict videos');
 assert.equal(await inspect('window.saves'),videoSaves,'Video backup does not save or approve script edits');
 assert.match(await inspect(`document.getElementById('dataset-progress').textContent`),/3 \/ 3 files checked · 2 uploaded · 1 already on HF/);
 assert.match(await inspect(`document.getElementById('dataset-result').textContent`),/encrypted videos/);
 assert.equal(await inspect(`document.getElementById('dataset-video-index').hidden`),false);
 assert.match(await inspect(`document.getElementById('dataset-video-index').href`),/\/resolve\/test-commit\/bundles\/a{32}\.s3fenc\?download=true$/);
 await choose('mode','encrypted');await choose('category','Example');
 await click('video-simulate');await until(()=>inspect(`document.getElementById('dataset-progress').textContent.startsWith('Simulation complete')`),'video simulation');
 videoRequest=calls.filter(c=>c.action==='dataset_upload').at(-1).body;
 assert.equal(videoRequest.simulate,true);assert.equal(videoRequest.videos,true);assert.equal(Object.hasOwn(videoRequest,'category'),false);
 state={...state,job:{stage:'encrypting',videos:true,encrypted:true,current:2,file_bytes:50,file_total:100,summary:{video_files:3,checked:1,uploaded:0,unchanged:0}}};
 await click('refresh');await until(()=>inspect(`!document.getElementById('dataset-video-progress').hidden`),'video progress');
 assert.equal(await inspect(`document.getElementById('dataset-video-progress').value`),50);
 assert.equal(await inspect(`document.getElementById('dataset-video-upload').disabled&&document.getElementById('dataset-upload').disabled`),true,'No simultaneous metadata and video uploads');
 state={...state,job:{stage:'error',videos:true,encrypted:true,error:'Network interruption'}};
 await click('refresh');await until(()=>inspect(`!document.getElementById('dataset-video-upload').disabled`),'video retry unlocked');
 assert.match(await inspect(`document.getElementById('dataset-progress').textContent`),/Completed batches are kept/);
 state={...state,combined_uploads:true};await choose('mode','public');await click('refresh');
 await until(()=>inspect(`document.getElementById('dataset-upload').textContent==='Sync to Hugging Face'`),'combined sync supported');
 await submit(false);
 const combined=calls.filter(c=>c.action==='dataset_upload').at(-1).body;
 assert.equal(combined.include_videos,true);assert.equal(combined.encryption_key,key);
 assert.equal(Object.hasOwn(combined,'encrypted'),false,'Public scripts remain public while video encryption is mandatory');
 assert.equal(Object.hasOwn(combined,'category'),false);
 assert.match(await inspect(`document.getElementById('dataset-progress').textContent`),/^Sync complete.*1 script\/metadata files uploaded · 5 unchanged.*3 already on HF/);
 assert.match(await inspect(`document.getElementById('dataset-result').textContent`),/public scripts \+ encrypted videos/);
 await type('key-confirm','');assert.equal(await inspect(`document.getElementById('dataset-upload').disabled`),true,'No partial public upload can start before its video key is ready');
 await type('key-confirm',key);
 await choose('mode','encrypted');await choose('category','Example');await submit(false);
 const secretSync=calls.filter(c=>c.action==='dataset_upload').at(-1).body;
 assert.equal(secretSync.encrypted,true);assert.equal(secretSync.include_videos,true);assert.equal(secretSync.category,'Example');
 state={...state,dataset_cleanup:true};await click('refresh');await until(()=>inspect(`!document.getElementById('dataset-cleanup').hidden`),'cleanup supported');
 await click('more');const savesBeforeCleanup=await inspect('window.saves');
 assert.equal(await inspect(`document.getElementById('dataset-cleanup-apply').hidden`),true,'Removal requires a preview');
 await click('cleanup-preview');await until(()=>inspect(`!document.getElementById('dataset-cleanup-apply').disabled`),'cleanup preview');
 assert.equal(calls.filter(c=>c.action==='dataset_upload').at(-1).body.cleanup,'preview');
 assert.match(await inspect(`document.getElementById('dataset-cleanup-summary').textContent`),/1 public clip records/);
 assert.equal(await inspect(`document.getElementById('dataset-cleanup-list').textContent`),'Civitai 123 · public');
 await type('repo','tester/another');assert.equal(await inspect(`document.getElementById('dataset-cleanup-apply').hidden`),true,'Preview is scoped to its repository');
 await type('repo','tester/Example');await click('cleanup-apply');
 await until(()=>inspect(`document.getElementById('dataset-progress').textContent.startsWith('Cleanup complete')`),'cleanup applied');
 const cleanupRequest=calls.filter(c=>c.action==='dataset_upload').at(-1).body;
 assert.equal(cleanupRequest.cleanup,'apply');assert.equal(cleanupRequest.cleanup_token,'c'.repeat(64));
 assert.equal(cleanupRequest.encryption_key,key);assert.equal(Object.hasOwn(cleanupRequest,'include_videos'),false);
 assert.equal(Object.hasOwn(cleanupRequest,'category'),false,'Cleanup scans the whole library');
 assert.equal(await inspect('window.saves'),savesBeforeCleanup,'Cleanup does not save or alter local edits');
 assert.match(await inspect(`document.getElementById('dataset-video-index').href`),/\/resolve\/cleanup-commit\/bundles\/d{32}\.s3fenc\?download=true$/,'Index download follows the cleaned catalog');
 await choose('mode','encrypted');assert.equal(await value('key'),key,'Public mode does not discard the session key');
 await go();await configure();assert.equal(await value('key'),key,'Workspace refresh restores the confirmed key');assert.equal(await value('key-confirm'),key);
 await go('?folder='+other);await configure();assert.equal(await value('key'),'','Key is scoped to its workspace');
 await go('?legacy=1');await configure();assert.equal(await value('key'),key);assert.equal(await inspect(`!!document.getElementById('dataset-forget-key')`),true,'Already-open HTML supports the new module');
 await type('key',key+'-changed');assert.equal(await inspect(`sessionStorage.getItem('s3f-dataset-key:${folder}')`),null,'An edited, unconfirmed replacement must not leave the previous key saved');
 await type('key-confirm',key+'-changed');assert.equal(await inspect(`sessionStorage.getItem('s3f-dataset-key:${folder}')`),key+'-changed');
 await click('forget-key');assert.equal(await value('key'),'');assert.equal(await value('key-confirm'),'');assert.equal(await inspect(`sessionStorage.getItem('s3f-dataset-key:${folder}')`),null);
 await go();await configure();assert.equal(await value('key'),'','Forgotten key stays absent after refresh');
 await go('?blocked=1');await configure();await type('key',key);await type('key-confirm',key);await submit(true);await submit(true);
 assert.equal(await value('key'),key,'Storage denial keeps repeat uploads working in memory');assert.equal(await inspect(`document.getElementById('dataset-key-memory').textContent.includes('unavailable')`),true);
 await click('forget-key');assert.equal(await value('key'),'');
 assert.equal(errors.length,0,JSON.stringify(errors));
 console.log('PASS upload status and session-only key: explicit encrypted success/failure, previous success, repeat operations, retry, refresh, workspace scope, public-payload exclusion, forget and unavailable storage');
}finally{ws?.close();chrome.kill();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));await pause(100);fs.rmSync(temp,{recursive:true,force:true});}
