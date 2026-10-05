// Neutral Civitai page and Tampermonkey bridge; no Civitai traffic or media downloads.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';
import {createRequire} from 'node:module';

const require=createRequire(import.meta.url),scriptPath=path.resolve('tampermonkey/civitai-companion.user.js');
const {connection,mediaId,statusOf}=require(scriptPath),source=fs.readFileSync(scriptPath,'utf8');
const folder='f'.repeat(32),second='e'.repeat(32),clip='a'.repeat(32),copy='b'.repeat(32);
assert.deepEqual(connection('http://localhost:8188/'),{server:'http://localhost:8188/',folder:''});
assert.deepEqual(connection(`https://example.test/comfy/api/sam3d_funscript/assets/folder.html?folder=${folder}&node=7`),{server:'https://example.test/comfy/api/',folder});
assert.deepEqual(connection('http://localhost:8188/sam3d_funscript/assets/workspace.html?workspace=123'),{server:'http://localhost:8188/',folder:''});
for(const raw of ['file:///tmp','javascript:alert(1)','https://secret@example.test','http://localhost:8188/?folder=invalid'])assert.throws(()=>connection(raw));
assert.equal(mediaId('/images/123?post=8','https://civitai.com'),'123');
assert.equal(mediaId('https://example.test/images/123','https://civitai.com'),null);
const empty={items:{},queue:{items:[]},ignored:[]};
assert.equal(statusOf(null,'123').state,'unknown');assert.equal(statusOf(empty,'123').state,'new');
assert.equal(statusOf({...empty,items:{123:[{processed:true,status:'pending'}]}},'123').state,'draft');
assert.equal(statusOf({...empty,items:{123:[{status:'existing',existing:['video.funscript']}]}},'123').state,'done');
assert.equal(statusOf({...empty,items:{123:[{status:'pending',script_warning:'Invalid script',processed:false}]}},'123').done,false);
assert.equal(statusOf({...empty,items:{123:[{status:'existing'}]},queue:{items:[{id:'123',state:'processing'}]}},'123').state,'processing');
assert.equal(statusOf({...empty,queue:{items:[{id:'123',state:'ready'}]}},'123').done,false);
assert.doesNotMatch(source,/GM_download|showDirectoryPicker|createObjectURL|\/queue_start|startDownloads/);

const fixture=`
window.fixture=JSON.parse(localStorage.getItem('neutral-backend')||'null')||{
  libraries:[{folder:'${folder}',root:'/neutral/library',recursive:true,available:true},{folder:'${second}',root:'/neutral/second',recursive:true,available:true}],
  data:{
    '${folder}':{folder:'${folder}',root:'/neutral/library',categories:['Example','Other'],ignored:[],set_aside:{},downloads:{},
      items:{103:[{id:'${clip}',name:'Example/Neutral_civitai_103_original.mp4',status:'existing',existing:['Neutral.funscript'],processed:true,category:'Example'},
                   {id:'${copy}',name:'Other/Neutral_civitai_103_original.mp4',status:'pending',existing:[],processed:false,category:'Other'}],
             104:[{id:'c'.repeat(32),name:'Neutral_civitai_104_original.mp4',status:'pending',processed:true,category:'Example',civitai_temporary:true}]},
      queue:{stage:'idle',items:[]}},
    '${second}':{folder:'${second}',root:'/neutral/second',categories:['Second'],items:{},ignored:[],set_aside:{},downloads:{},queue:{stage:'idle',items:[]}}
  }
};
window.calls=[];window.failQueue=false;window.failCategory=false;window.failGet=false;window.failDiscovery=sessionStorage.getItem('fail-discovery')==='true';window.holdQueue=false;window.held=[];
window.GM_getValue=(key,fallback)=>JSON.parse(localStorage.getItem('gm:'+key)||'null')??fallback;
window.GM_setValue=(key,value)=>localStorage.setItem('gm:'+key,JSON.stringify(value));
window.GM_registerMenuCommand=()=>{};
window.GM_xmlhttpRequest=details=>{
  const url=new URL(details.url),body=details.data?JSON.parse(details.data):undefined;
  calls.push({url:url.href,method:details.method,body});
  const respond=()=>{
    let status=200,result;const parts=url.pathname.split('/'),id=parts[3],action=parts[4],library=fixture.data[id];
    if(url.pathname==='/sam3d_funscript/civitai'){if(failDiscovery){status=503;result='Server offline';}else result={libraries:fixture.libraries,errors:[]};}
    else if(parts[2]==='civitai'&&library){
      if(details.method==='GET'){if(failGet){status=503;result='Server offline';}else result=library;}
      else if(action==='category'){if(!library.categories.includes(body.name))library.categories.push(body.name);result=library;}
      else if(action==='ignore'){library.ignored=library.ignored.filter(id=>id!==body.id);if(body.ignored)library.ignored.push(body.id);result=library;}
      else if(action==='queue'){
        if(failQueue){status=409;result='Queue save failed';}
        else{
          if(body.action==='add')for(const row of body.items)if(!library.queue.items.some(item=>item.id===row.id))library.queue.items.push({...row,key:'key-'+row.id,state:'waiting'});
          if(body.action==='remove')library.queue.items=library.queue.items.filter(row=>row.key!==body.key);
          if(body.action==='retry')library.queue.items.find(row=>row.key===body.key).state='waiting';
          if(body.action==='first'){const at=library.queue.items.findIndex(row=>row.key===body.key);library.queue.items.unshift(...library.queue.items.splice(at,1));}
          if(body.action==='set_aside')for(const row of body.items){library.set_aside[row.id]=row;library.queue.items=library.queue.items.filter(item=>item.id!==row.id);}
          if(body.action==='restore_review')for(const row of body.items)delete library.set_aside[row.id];
          result=library.queue;
        }
      }else{status=400;result='Unexpected Civitai action';}
    }else if(parts[2]==='folders'&&library&&action==='civitai_category'){
      if(failCategory){status=409;result='Matching video exists';}
      else{const row=library.queue.items.find(item=>item.id===body.id);if(row)row.category=body.category;
        const local=library.items[body.id]?.find(item=>item.id===body.clip);if(local)local.category=body.category;result={relocated:!!local};}
    }else{status=400;result='Unexpected endpoint';}
    localStorage.setItem('neutral-backend',JSON.stringify(fixture));
    details.onload({status,finalUrl:url.href,responseText:status===200?JSON.stringify(result):result});
  };
  if(holdQueue&&details.method==='POST'&&url.pathname.endsWith('/queue'))held.push(respond);else setTimeout(respond,20);
};`;
const html=`<!doctype html><html><head><meta charset="utf-8"><title>Neutral Civitai fixture</title><style>
a.card{display:inline-block;width:250px;height:180px;position:relative;background:#ccc;margin:10px}video{width:250px;height:180px}
</style></head><body><main>
${[101,102,103,104].map(id=>`<a class="card" id="card-${id}" href="/images/${id}"><video muted></video></a>`).join('')}
<a id="still" href="/images/999"><img alt="Still image"></a></main>
<script>${fixture}</script><script>${source.replace(/<\/script/gi,'<\\/script')}</script></body></html>`;
const temp=fs.mkdtempSync(path.join(os.tmpdir(),'s3f-userscript-')),profile=path.join(temp,'chrome');
const chrome=spawn('/opt/google/chrome/chrome',['--headless','--no-sandbox','--disable-gpu','--disable-dev-shm-usage','--no-first-run','--remote-debugging-port=0',`--user-data-dir=${profile}`,'about:blank'],{stdio:'ignore'});
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function until(fn,label){for(let n=0;n<160;n++){if(await fn())return;await pause(50);}throw Error('Timeout: '+label);}
let ws,port;const errors=[];
try{
  await until(()=>{try{port=fs.readFileSync(path.join(profile,'DevToolsActivePort'),'utf8').split('\n')[0];return port;}catch{return false;}},'Chrome');
  const target=(await(await fetch(`http://127.0.0.1:${port}/json`)).json()).find(row=>row.type==='page');
  ws=new WebSocket(target.webSocketDebuggerUrl);await new Promise(resolve=>ws.addEventListener('open',resolve,{once:true}));
  let sequence=0;const pending=new Map();
  const call=(method,params={})=>new Promise((resolve,reject)=>{const id=++sequence;pending.set(id,message=>message.error?reject(Error(JSON.stringify(message.error))):resolve(message.result));ws.send(JSON.stringify({id,method,params}));});
  ws.addEventListener('message',event=>{
    const message=JSON.parse(event.data);
    if(message.id){pending.get(message.id)(message);pending.delete(message.id);}
    else if(message.method==='Runtime.exceptionThrown')errors.push(message.params.exceptionDetails);
    else if(message.method==='Fetch.requestPaused')void call('Fetch.fulfillRequest',{requestId:message.params.requestId,responseCode:200,responseHeaders:[{name:'Content-Type',value:'text/html'}],body:Buffer.from(html).toString('base64')});
  });
  const inspect=async expression=>{const result=await call('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true,userGesture:true});if(result.exceptionDetails)throw Error(JSON.stringify(result.exceptionDetails));return result.result.value;};
  await call('Runtime.enable');await call('Page.enable');await call('Fetch.enable',{patterns:[{urlPattern:'https://civitai.com/*'}]});
  await call('Emulation.setDeviceMetricsOverride',{width:1400,height:1000,deviceScaleFactor:1,mobile:false});
  const panel=`document.querySelector('#s3f-civitai-companion').shadowRoot`;
  const get=id=>`${panel}.getElementById('${id}')`;
  const click=id=>inspect(`${get(id)}.click()`);
  const select=(id,value)=>inspect(`${get(id)}.value=${JSON.stringify(value)};${get(id)}.dispatchEvent(new Event('change'))`);
  const text=id=>inspect(`${get(id)}.textContent`);
  const idle=()=>until(()=>inspect(`!${get('connect')}.disabled`),'action finished');
  const badge=(id,which=1)=>`document.querySelector('#card-${id} .s3f-civitai-badge').shadowRoot.querySelectorAll('button')[${which}]`;
  async function navigate(){await call('Page.navigate',{url:'https://civitai.com/videos'});await until(()=>inspect(`!!document.querySelector('#s3f-civitai-companion')`),'userscript');await idle();}
  await navigate();
  // Still images only receive badges on a video-only gallery. Mixed galleries exclude them.
  await inspect(`history.pushState({},'', '/posts/77');window.dispatchEvent(new PopStateEvent('popstate'))`);
  await until(()=>inspect(`!document.querySelector('#still .s3f-civitai-badge')`),'mixed gallery excludes images');
  await click('connect');await idle();assert.equal(await inspect(`${get('library')}.value`),'','Do not silently select among multiple libraries');
  await select('library',folder);await idle();
  assert.match(await text('connection-status'),/Connected/);
  assert.equal(await inspect(`${badge(103)}.dataset.state`),'done');assert.equal(await inspect(`${badge(104)}.dataset.state`),'draft');
  await inspect(`${get('new-category')}.value='Dance/October'`);await click('add-category');await idle();
  assert.equal(await inspect(`${get('category')}.value`),'Dance/October');
  await inspect(`${badge(101,0)}.click();${badge(102,0)}.click()`);assert.equal(await text('selected-count'),'2');
  await inspect(`window.beforeSelection=${get('selection-list')}.querySelector('select')`);await click('refresh');await idle();
  assert.equal(await inspect(`beforeSelection===${get('selection-list')}.querySelector('select')`),true,'Unchanged status polls preserve category controls');
  await inspect('failQueue=true');await click('enqueue');await idle();
  assert.equal(await text('selected-count'),'2');assert.match(await text('status'),/Queue save failed/);
  await inspect('failQueue=false;holdQueue=true');await click('enqueue');
  await until(()=>inspect('held.length===1'),'queue held');assert.equal(await inspect(`${get('library')}.disabled`),true);
  await click('enqueue');await inspect('holdQueue=false;held.splice(0).forEach(fn=>fn())');await idle();
  assert.equal(await text('selected-count'),'0');assert.equal(await text('queue-count'),'2');
  assert.equal(await inspect(`${badge(101)}.dataset.state`),'waiting');
  assert.deepEqual(await inspect(`fixture.data['${folder}'].queue.items.map(row=>row.category)`),['Dance/October','Dance/October']);
  await inspect(`${badge(101)}.click()`);assert.equal(await inspect(`${get('clip-enqueue')}.disabled`),true);
  await select('clip-category','Other');await click('clip-apply');await idle();
  assert.equal(await inspect(`fixture.data['${folder}'].queue.items.find(row=>row.id==='101').category`),'Other');
  await click('clear');await idle();
  // Move one explicit local copy, retain selection and category after a conflict.
  await inspect(`${badge(103)}.click()`);await select('copy',copy);await select('clip-category','Dance/October');
  await inspect('failCategory=true');await click('clip-apply');await idle();assert.match(await text('status'),/Matching video exists/);
  assert.equal(await text('selected-count'),'1');await inspect('failCategory=false');await click('clip-apply');await idle();
  const change=await inspect(`calls.filter(row=>row.url.endsWith('/civitai_category')).at(-1).body`);
  assert.equal(change.clip,copy);assert.equal(change.category,'Dance/October');
  assert.equal(await inspect(`fixture.data['${folder}'].items['103'][0].category`),'Example');
  await click('clear');await idle();await click('hide-done');
  assert.equal(await inspect(`document.querySelector('#card-103').getAttribute('data-s3f-hide-done')`),'true');
  assert.equal(await inspect(`document.querySelector('#card-104').getAttribute('data-s3f-hide-done')`),null,'Drafts stay visible');
  // Set aside, restore and retry go through existing node-pack actions.
  await inspect(`${badge(101)}.click()`);await click('clip-aside');await idle();assert.equal(await inspect(`${badge(101)}.dataset.state`),'aside');
  await click('clip-aside');await idle();assert.equal(await inspect(`${badge(101)}.dataset.state`),'new');
  await click('clip-enqueue');await idle();
  await inspect(`fixture.data['${folder}'].queue.items.find(row=>row.id==='101').state='error'`);await click('refresh');await idle();
  await click('clip-retry');await idle();assert.equal(await inspect(`${badge(101)}.dataset.state`),'waiting');
  await click('clip-remove');await idle();assert.equal(await inspect(`${badge(101)}.dataset.state`),'new');
  await click('clip-ignore');await idle();assert.equal(await inspect(`${badge(101)}.dataset.state`),'ignored');
  await click('clip-ignore');await idle();assert.equal(await inspect(`${badge(101)}.dataset.state`),'new');
  // A recycled gallery anchor must act on its current ID, even before the observer fires.
  await inspect(`document.querySelector('#card-102').href='/images/202';${badge(102,0)}.click()`);
  assert.match(await inspect(`${get('selection-list')}.textContent`),/202/);
  await select('library',second);await idle();assert.equal(await text('selected-count'),'0');assert.equal(await text('queue-count'),'0');
  assert.equal(await inspect(`${get('category')}.value`),'','Category destination must not leak across libraries');
  await select('library',folder);await idle();assert.equal(await text('selected-count'),'1');assert.equal(await text('queue-count'),'1');
  await inspect('failGet=true');await click('refresh');await idle();
  assert.match(await text('connection-status'),/unavailable/);assert.equal(await inspect(`${get('enqueue')}.disabled`),true);assert.equal(await text('selected-count'),'1');
  await inspect('failGet=false');await click('refresh');await idle();
  const beforeReload=await inspect('calls');
  assert(beforeReload.every(row=>new URL(row.url).hostname==='127.0.0.1'));
  assert(beforeReload.every(row=>!/(download|queue_start|prompt)$/.test(row.url)));
  await navigate();assert.equal(await text('selected-count'),'1');assert.equal(await text('queue-count'),'1');
  assert.equal(await inspect(`${get('hide-done')}.checked`),true);
  await inspect(`sessionStorage.setItem('fail-discovery','true')`);await navigate();
  assert.equal(await text('selected-count'),'1','An offline reload keeps saved selections');
  assert.match(await text('status'),/Server offline/);assert.equal(await inspect(`${get('enqueue')}.disabled`),true);
  await inspect(`failDiscovery=false;sessionStorage.removeItem('fail-discovery')`);await click('connect');await idle();
  assert.equal(await text('selected-count'),'1');assert.deepEqual(errors,[]);
  await call('Emulation.setDeviceMetricsOverride',{width:360,height:700,deviceScaleFactor:1,mobile:false});
  assert.equal(await inspect(`document.querySelector('#s3f-civitai-companion').getBoundingClientRect().left>=0&&document.querySelector('#s3f-civitai-companion').getBoundingClientRect().right<=innerWidth`),true);
  await call('Emulation.setDeviceMetricsOverride',{width:1400,height:1000,deviceScaleFactor:1,mobile:false});
  if(process.env.S3F_TEST_SCREENSHOTS){fs.mkdirSync(process.env.S3F_TEST_SCREENSHOTS,{recursive:true});fs.writeFileSync(path.join(process.env.S3F_TEST_SCREENSHOTS,'userscript.png'),Buffer.from((await call('Page.captureScreenshot')).data,'base64'));}
  console.log('PASS: library discovery, real-status badges, categories, queue actions, bulk selections, conflicts, copy targeting, tab persistence, offline behavior and no download/processing requests.');
}finally{
  ws?.close();
  if(chrome.exitCode===null&&chrome.signalCode===null){const exited=new Promise(resolve=>chrome.once('exit',resolve));chrome.kill('SIGTERM');await exited;}
  fs.rmSync(temp,{recursive:true,force:true});
}
