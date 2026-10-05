// Civitai tag browsing with neutral fixtures: filter preservation, paging and downloads.
import assert from 'node:assert/strict';
import fs from 'node:fs';import path from 'node:path';import os from 'node:os';import http from 'node:http';
import {spawn} from 'node:child_process';
const root=path.resolve('.'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'s3f-civitai-tags-')),folder='f'.repeat(32);
const calls=[],tag={id:'44',name:'realistic'},outdoors={id:'88',name:'outdoors'};
let hold=false,release,failTags=false,tagSupport=true,tagSearchSupport=true,failSearch=false,releaseSearch,multiTagSupport=true,failBrowse=false;
let queue={stage:'idle',items:[]},localCopies={},categories=['Example'],categorySupport=true,failCategory=false,failQueue=false,holdQueue=false,releaseQueue;
const library=()=>({folder,root:'/neutral',items:localCopies,set_aside:{},categories,ignored:[],downloads:{},token_configured:true,video_galleries:true,tag_browsing:tagSupport,tag_search:tagSearchSupport,multi_tag_browsing:multiTagSupport,card_categories:categorySupport,queue});
const record=(id,tags)=>({id:String(id),username:'Neutral creator',url:'/neutral.mp4',page:'https://civitai.com/images/'+id,tags});
const manyTags=[tag,outdoors,...Array.from({length:15},(_,i)=>({id:String(100+i),name:i?'Neutral tag '+i:'<b>literal tag</b>'}))];
const server=http.createServer(async(req,res)=>{
 const url=new URL(req.url,'http://localhost');const send=(body,type='application/json')=>{res.setHeader('Content-Type',type);res.end(typeof body==='string'||Buffer.isBuffer(body)?body:JSON.stringify(body));};
 if(url.pathname.endsWith('/review.html'))return send(`<link rel="stylesheet" href="/assets/folder.css"><link rel="stylesheet" href="/assets/civitai-browser.css"><main id="root"></main><script type="module">import {civitaiBrowser} from '/assets/civitai-browser.mjs';localStorage.setItem('s3f-civitai:${folder}',JSON.stringify({'cv-view':'remote','cv-navigation':'pages'}));window.browser=civitaiBrowser(document.querySelector('main'),{folder:'${folder}',reviewMode(){},reviewState(){return {ready:true}},refreshFolder(){},openClip(){},processClips(){},async categorize(id,clip,category){const response=await fetch('/civitai_category',{method:'POST',body:JSON.stringify({id,clip,category})});if(!response.ok)throw Error(await response.text());return response.json();}});await browser.activate();window.ready=true;</script>`,'text/html');
 if(url.pathname.startsWith('/assets/'))return send(fs.readFileSync(path.join(root,'assets',path.basename(url.pathname))),url.pathname.endsWith('.css')?'text/css':'text/javascript');
 if(req.method==='GET'&&url.pathname.endsWith('/'+folder))return send(library());
 let body='';for await(const part of req)body+=part;body=body?JSON.parse(body):{};const action=url.pathname.split('/').at(-1);calls.push({...body,action});
 if(action==='browse'){
  if(failBrowse){res.statusCode=502;return send('Browse unavailable','text/plain');}
  if(hold&&(body.tagIds?.length||body.tagId))await new Promise(resolve=>release=resolve);
  const rows=(body.tagIds?.length||body.tagId)?(body.cursor?[record(203,[tag,outdoors])]:[record(201,[tag,outdoors]),record(202,[tag,outdoors])]):[record(101,manyTags),record(102,null)];
  return send({items:rows,next_cursor:(body.tagIds?.length||body.tagId)&&!body.cursor?'next-tag':null,library:library()});
 }
 if(action==='tag_search'){
  if(body.query==='delayed')await new Promise(resolve=>releaseSearch=resolve);
  if(failSearch){res.statusCode=502;return send('Tag search unavailable','text/plain');}
  return send({query:body.query,site:body.site,tags:body.query==='no match'?[]:[tag,{id:'45',name:'realistic style'},{id:'46',name:'<b>literal suggestion</b>'}]});
 }
 if(action==='tags'){
  if(failTags){res.statusCode=502;return send('Tag service unavailable','text/plain');}
  return send({id:body.id,site:body.site,tags:[tag,outdoors]});
 }
 if(action==='queue'){
  if(holdQueue)await new Promise(resolve=>releaseQueue=resolve);
  if(failQueue){res.statusCode=409;return send('Queue save failed','text/plain');}
  queue.items.push(...body.items.map(item=>({...item,key:item.id,state:'waiting'})));return send(queue);
 }
 if(action==='category'){if(!categories.includes(body.name))categories.push(body.name);return send(library());}
 if(action==='civitai_category'){
  if(failCategory===true||failCategory===body.id){res.statusCode=409;return send('Matching video exists','text/plain');}
  const entry=localCopies[body.id]?.find(e=>e.id===body.clip);if(entry){entry.category=body.category;entry.name=body.category+'/Neutral.mp4';}
  const row=queue.items.find(e=>e.id===body.id);if(row)row.category=body.category;
  return send({relocated:!!entry});
 }
 if(action==='download')return send({entry:{id:'a'.repeat(32),name:'Neutral.mp4'},reused:false});
 res.statusCode=404;send('Missing fixture','text/plain');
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
 await call('Page.navigate',{url:base+'/sam3d_funscript/assets/review.html'});await until(()=>inspect('window.ready'),'browser');
 const click=id=>inspect(`document.getElementById('${id}').click()`);
 const select=(id,value)=>inspect(`document.getElementById('${id}').value='${value}';document.getElementById('${id}').dispatchEvent(new Event('change'))`);
 const ids=()=>inspect(`[...document.querySelectorAll('.civitai-card')].map(card=>card.dataset.id)`);
 const bottom=()=>inspect(`document.querySelector('#cv-more').scrollIntoView({block:'end'})`);
 const idle=()=>until(()=>inspect(`!document.querySelector('#cv-navigation').disabled`),'request finished');
 const refreshView=async()=>{await inspect(`window.beforeRefresh=document.querySelector('.civitai-card')`);await click('cv-refresh');await until(()=>inspect(`document.querySelector('.civitai-card')!==window.beforeRefresh`),'cards refreshed');await idle();};
 await select('cv-site','civitai.com');await select('cv-sort','Most Collected');await select('cv-period','Week');await select('cv-ratings','1');
 await inspect("document.querySelector('#cv-creator').value='Chosen creator';document.querySelector('#cv-id').value='101'");
 // Search can start from an empty browser, with no seed video/card.
 const typeTag=value=>inspect(`document.querySelector('#cv-tag-query').value=${JSON.stringify(value)};document.querySelector('#cv-tag-query').dispatchEvent(new Event('input'))`);
 const keyTag=key=>inspect(`document.querySelector('#cv-tag-query').dispatchEvent(new KeyboardEvent('keydown',{key:'${key}',bubbles:true}))`);
 assert.deepEqual(await ids(),[]);assert.equal(calls.filter(c=>c.action==='tag_search').length,0);
 await typeTag('rea');await typeTag('realis');await typeTag('realistic');
 await until(()=>inspect(`!document.querySelector('#cv-tag-suggestions').hidden`),'tag suggestions');
 assert.equal(calls.filter(c=>c.action==='tag_search').length,1,'Typing is debounced');
 assert.deepEqual(calls.filter(c=>c.action==='tag_search')[0],{action:'tag_search',query:'realistic',site:'civitai.com',browsingLevel:1});
 assert.equal(await inspect(`document.querySelector('#cv-tag-suggestions b')`),null,'Suggestion names are text');
 const beforeUnchosen=calls.filter(c=>c.action==='browse').length;await click('cv-browse');
 await until(()=>inspect(`document.querySelector('#cv-status').textContent.includes('Choose a tag suggestion')`),'unselected query hint');
 assert.equal(calls.filter(c=>c.action==='browse').length,beforeUnchosen,'A typed tag cannot silently run an unfiltered browse');
 if(process.env.S3F_TEST_SCREENSHOTS){fs.mkdirSync(process.env.S3F_TEST_SCREENSHOTS,{recursive:true});await inspect(`document.querySelector('#cv-tag-query').scrollIntoView({block:'center'})`);fs.writeFileSync(path.join(process.env.S3F_TEST_SCREENSHOTS,'civitai-tag-search.png'),Buffer.from((await call('Page.captureScreenshot')).data,'base64'));}
 await keyTag('ArrowDown');assert.equal(await inspect(`document.querySelector('#cv-tag-query').getAttribute('aria-activedescendant')`),'cv-tag-option-0');
 await keyTag('Enter');await idle();
 const direct=calls.filter(c=>c.action==='browse').at(-1);
 assert.deepEqual(direct.tagIds,['44']);assert.equal(direct.period,'Week');assert.equal(direct.sort,'Most Collected');assert.equal(direct.browsingLevel,1);assert.equal(direct.username,'Chosen creator');assert.equal(direct.imageId,'');
 assert.equal(await inspect(`document.querySelector('#cv-tag-selected').textContent`),'realistic ×');
 // Adding suggestions accumulates tags. Selected tags are omitted from suggestions.
 await typeTag('realistic');await until(()=>inspect(`!document.querySelector('#cv-tag-suggestions').hidden`),'more tag suggestions');
 assert.equal(await inspect(`document.querySelector('[data-suggested-tag="44"]')`),null);
 await keyTag('ArrowDown');await keyTag('Enter');await idle();
 assert.deepEqual(calls.filter(c=>c.action==='browse').at(-1).tagIds,['44','45']);
 assert.equal(await inspect(`document.querySelector('#cv-tag-selected').children.length`),2);
 await click('cv-gallery-back');
 assert.equal(await inspect(`document.querySelector('#cv-tag-selected').children.length`),1);
 await click('cv-gallery-back');assert.deepEqual(await ids(),[]);
 await typeTag('realistic');await until(()=>inspect(`!document.querySelector('#cv-tag-suggestions').hidden`),'cached suggestions');
 assert.equal(calls.filter(c=>c.action==='tag_search').length,1);await keyTag('Escape');
 assert.equal(await inspect(`document.querySelector('#cv-tag-query').value`),'');
 failSearch=true;await typeTag('retry');await until(()=>inspect(`document.querySelector('#cv-tag-search-status').textContent.includes('Tag search unavailable')`),'lookup error');
 failSearch=false;await keyTag('Enter');await until(()=>inspect(`!document.querySelector('#cv-tag-suggestions').hidden`),'lookup retry');await keyTag('Escape');
 await typeTag('no match');await until(()=>inspect(`document.querySelector('#cv-tag-search-status').textContent.includes('No matching tags')`),'no matches');
 assert.equal(await inspect(`document.querySelector('#cv-tag-suggestions').hidden`),true);
 await typeTag('delayed');await until(()=>releaseSearch,'held lookup');await typeTag('realistic');await until(()=>inspect(`!document.querySelector('#cv-tag-suggestions').hidden`),'new lookup');
 releaseSearch();await pause(50);assert.equal(await inspect(`document.querySelector('#cv-tag-query').value`),'realistic');await keyTag('Escape');
 // Site and rating changes invalidate pending lookups and partition the cache.
 await select('cv-site','civitai.red');await typeTag('realistic');await until(()=>inspect(`!document.querySelector('#cv-tag-suggestions').hidden`),'other site');
 assert.equal(calls.filter(c=>c.action==='tag_search').at(-1).site,'civitai.red');
 await select('cv-ratings','31');assert.equal(await inspect(`document.querySelector('#cv-tag-query').value`),'');
 await typeTag('realistic');await until(()=>inspect(`!document.querySelector('#cv-tag-suggestions').hidden`),'other ratings');
 assert.equal(calls.filter(c=>c.action==='tag_search').at(-1).browsingLevel,31);
 await select('cv-site','civitai.com');await select('cv-ratings','1');
 await click('cv-browse');await until(async()=>JSON.stringify(await ids())==='["101","102"]','base results');await idle();
 assert.equal(calls.filter(c=>c.action==='tags').length,0,'Tags included with the page need no per-card fetch');
 assert.equal(await inspect("document.querySelector('[data-id=\"101\"] .cv-tag-chips').children.length"),6);
 await inspect("document.querySelector('[data-id=\"101\"] .cv-tags-more').click()");
 assert.equal(await inspect("document.querySelector('[data-id=\"101\"] .cv-tag-chips').children.length"),manyTags.length);
 assert.equal(await inspect("document.querySelector('[data-id=\"101\"] .cv-tag-chips b')"),null,'Tag names cannot inject HTML');
 failTags=true;await inspect("document.querySelector('[data-id=\"102\"] [data-load-tags]').click()");
 await until(()=>inspect("document.querySelector('[data-id=\"102\"] .cv-card-tags').textContent.includes('Tag service unavailable')"),'tag failure shown');
 failTags=false;await inspect("document.querySelector('[data-id=\"102\"] [data-load-tags]').click();document.querySelector('[data-id=\"102\"] [data-load-tags]').click()");
 await until(()=>inspect("!!document.querySelector('[data-id=\"102\"] [data-tag-id=\"44\"]')"),'tag retry');
 assert.equal(calls.filter(c=>c.action==='tags').length,2,'Repeated clicks do not duplicate a pending request');
 await inspect("document.querySelector('[data-id=\"101\"] [data-tag-id=\"44\"]').click()");
 await until(async()=>JSON.stringify(await ids())==='["201","202"]','tag results');await idle();
 const filtered=calls.filter(c=>c.action==='browse').at(-1);
 assert.deepEqual(filtered.tagIds,['44']);assert.equal(filtered.period,'Week');assert.equal(filtered.sort,'Most Collected');assert.equal(filtered.browsingLevel,1);assert.equal(filtered.site,'civitai.com');assert.equal(filtered.username,'Chosen creator');assert.equal(filtered.imageId,'');
 assert.equal(await inspect("document.querySelector('#cv-period').disabled"),false,'Period stays editable in a tag gallery');
 assert.equal(await inspect("document.querySelector('#cv-gallery-title').textContent"),'Tags · realistic');
 await click('cv-next-page');await until(async()=>JSON.stringify(await ids())==='["203"]','tag second page');await idle();
 const next=calls.filter(c=>c.action==='browse').at(-1);assert.deepEqual(next.tagIds,['44']);assert.equal(next.period,'Week');assert.equal(next.cursor,'next-tag');
 await click('cv-prev-page');await until(async()=>JSON.stringify(await ids())==='["201","202"]','cached tag page');
 assert.equal(calls.filter(c=>c.action==='browse').at(-1),next,'Previous page reuses the stored result');
 await select('cv-period','Day');await click('cv-browse');await idle();
 assert.equal(calls.filter(c=>c.action==='browse').at(-1).period,'Day');assert.deepEqual(calls.filter(c=>c.action==='browse').at(-1).tagIds,['44']);
 await select('cv-period','Month');await click('cv-browse');await idle();
 const month=calls.filter(c=>c.action==='browse').at(-1);
 assert.equal(month.period,'Month');assert.deepEqual(month.tagIds,['44']);assert.equal(month.cursor,undefined,'Changing period starts a fresh tag page');
 assert.equal(month.sort,'Most Collected');assert.equal(month.browsingLevel,1);
 await click('cv-next-page');await idle();
 const monthNext=calls.filter(c=>c.action==='browse').at(-1);
 assert.equal(monthNext.period,'Month');assert.deepEqual(monthNext.tagIds,['44']);assert.equal(monthNext.cursor,'next-tag');
 await select('cv-period','Day');await click('cv-browse');await idle();
 await select('cv-category','Example');await inspect("document.querySelector('[data-id=\"201\"] .cv-check').click()");await click('cv-process');
 await until(()=>queue.items.length===1,'tag result queued');await idle();assert.equal(queue.items[0].id,'201');assert.equal(queue.items[0].category,'Example');
 await inspect("document.querySelector('[data-id=\"202\"] .cv-check').click()");await click('cv-download');await until(()=>calls.some(c=>c.action==='download'),'tag result download');await idle();
 assert.deepEqual(calls.filter(c=>c.action==='download').map(c=>[c.id,c.category]),[['202','Example']]);
 await inspect("document.querySelector('[data-id=\"201\"] [data-tag-id=\"88\"]').click()");await idle();
 assert.deepEqual(calls.filter(c=>c.action==='browse').at(-1).tagIds,['44','88']);assert.equal(calls.filter(c=>c.action==='browse').at(-1).period,'Day');
 assert.equal(await inspect(`document.querySelector('#cv-gallery-title').textContent`),'Tags · realistic OR outdoors');
 const beforeDuplicate=calls.filter(c=>c.action==='browse').length;
 await inspect(`document.querySelector('[data-id="201"] [data-tag-id="44"]').click()`);await pause(50);
 assert.equal(calls.filter(c=>c.action==='browse').length,beforeDuplicate,'Selected card tag cannot issue another request');
 // Both tags survive Month, the cursor, and cached page navigation.
 await select('cv-period','Month');await click('cv-browse');await idle();
 await click('cv-next-page');await idle();
 const multiNext=calls.filter(c=>c.action==='browse').at(-1);
 assert.deepEqual(multiNext.tagIds,['44','88']);assert.equal(multiNext.period,'Month');assert.equal(multiNext.cursor,'next-tag');
 await click('cv-prev-page');assert.equal(calls.filter(c=>c.action==='browse').at(-1),multiNext);
 // Removing a single tag keeps the other filters; Back restores both tags.
 await inspect(`document.querySelector('[data-remove-tag="44"]').click()`);await idle();
 const removed=calls.filter(c=>c.action==='browse').at(-1);
 assert.deepEqual(removed.tagIds,['88']);assert.equal(removed.period,'Month');assert.equal(removed.cursor,undefined);
 await click('cv-gallery-back');
 assert.equal(await inspect(`document.querySelector('#cv-tag-selected').children.length`),2);
 // Failed edits restore the existing selection and results, without partial filtering.
 failBrowse=true;await inspect(`document.querySelector('[data-remove-tag="88"]').click()`);await idle();
 await until(()=>inspect(`document.querySelector('#cv-status').textContent.includes('Browse unavailable')`),'failed tag removal');failBrowse=false;
 assert.equal(await inspect(`document.querySelector('#cv-tag-selected').children.length`),2);
 if(process.env.S3F_TEST_SCREENSHOTS){await inspect(`document.querySelector('#cv-tag-query').scrollIntoView({block:'center'})`);fs.writeFileSync(path.join(process.env.S3F_TEST_SCREENSHOTS,'civitai-multi-tags.png'),Buffer.from((await call('Page.captureScreenshot')).data,'base64'));}
 await click('cv-gallery-back');assert.equal(await inspect("document.querySelector('#cv-gallery-title').textContent"),'Tags · realistic');
 await click('cv-gallery-back');assert.deepEqual(await ids(),['101','102']);assert.equal(await inspect("document.querySelector('#cv-period').value"),'Week');
 assert.equal(await inspect("document.querySelector('[data-id=\"102\"] .cv-tag-chips').children.length"),2,'Loaded tags survive returning to earlier results');
 assert.equal(calls.filter(c=>c.action==='tags').length,2);
 // Late tag results cannot replace the gallery restored by Back.
 hold=true;await inspect("document.querySelector('[data-id=\"101\"] [data-tag-id=\"44\"]').click()");await until(()=>release,'held tag search');await click('cv-gallery-back');hold=false;release();await pause(100);
 assert.deepEqual(await ids(),['101','102']);
 await inspect("document.querySelector('[data-id=\"101\"] [data-tag-id=\"44\"]').click()");await idle();
 await select('cv-period','Day');await click('cv-browse');await idle();await click('cv-tag-clear');await idle();
 const cleared=calls.filter(c=>c.action==='browse').at(-1);assert.equal(cleared.tagIds,undefined);assert.equal(cleared.tagId,undefined);assert.equal(cleared.period,'Day');
 await inspect(`document.querySelector('[data-id="101"] [data-tag-id="44"]').click()`);await idle();
 await inspect(`document.querySelector('[data-remove-tag="44"]').click()`);await idle();
 assert.deepEqual(await ids(),['101','102']);assert.equal(calls.filter(c=>c.action==='browse').at(-1).tagIds,undefined,'Removing the last chip clears the filter');
 // A not-yet-restarted backend still handles one tag, but never silently drops the second.
 multiTagSupport=false;await refreshView();
 await inspect(`document.querySelector('[data-id="101"] [data-tag-id="44"]').click()`);await idle();
 assert.equal(calls.filter(c=>c.action==='browse').at(-1).tagId,'44');
 const beforeUnsupported=calls.filter(c=>c.action==='browse').length;
 await inspect(`document.querySelector('[data-id="201"] [data-tag-id="88"]').click()`);
 await until(()=>inspect(`document.querySelector('#cv-status').textContent.includes('enable multiple tag filters')`),'restart hint');
 assert.equal(calls.filter(c=>c.action==='browse').length,beforeUnsupported);
 assert.equal(await inspect(`document.querySelector('#cv-tag-selected').children.length`),1);
 multiTagSupport=true;await click('cv-tag-clear');await idle();
 if(process.env.S3F_TEST_SCREENSHOTS){
  fs.mkdirSync(process.env.S3F_TEST_SCREENSHOTS,{recursive:true});
  await inspect("document.querySelector('[data-id=\"101\"] .cv-tags-more').click();document.querySelector('#cv-grid').scrollIntoView()");
  fs.writeFileSync(path.join(process.env.S3F_TEST_SCREENSHOTS,'civitai-tags.png'),Buffer.from((await call('Page.captureScreenshot')).data,'base64'));
 }
 // Per-card categories work without selecting the card and keep its DOM/video.
 const card="document.querySelector('[data-id=\"101\"]')";
 await inspect(`${card}.querySelector('.cv-card-category details').open=true;${card}.querySelector('.cv-card-category input:not([type=checkbox])').value='Created here';window.savedPlayer=${card}.querySelector('video');${card}.querySelector('.cv-card-category form').requestSubmit()`);await idle();
 assert.equal(await inspect(`${card}.querySelector('.cv-card-category select').value`),'Created here');
 assert.equal(await inspect(`document.querySelector('#cv-category').value`),'Example','A card category does not change the global destination');
 assert.equal(await inspect(`${card}.querySelector('video')===window.savedPlayer`),true);
 assert.equal(calls.filter(c=>c.action==='civitai_category').length,0,'Creating a destination for a remote clip does not download it');
 const first={id:'a'.repeat(32),name:'Example/Neutral.mp4',category:'Example',status:'approved',processed:true,existing:['Neutral.funscript']};
 const second={...first,id:'b'.repeat(32),name:'Other/Neutral.mp4',category:'Other'};
 localCopies={'101':[first,second]};categories.push('Other');await refreshView();
 await inspect(`${card}.querySelector('select[aria-label="Local copy"]').value='${second.id}';${card}.querySelector('select[aria-label="Local copy"]').dispatchEvent(new Event('change'))`);
 assert.equal(await inspect(`${card}.querySelector('.cv-card-category select').value`),'Other');
 await inspect(`${card}.querySelector('.cv-card-category select').value='Created here';${card}.querySelector('.cv-card-category select').dispatchEvent(new Event('change'));${card}.querySelector('[data-apply-category]').click()`);await idle();
 assert.deepEqual(calls.filter(c=>c.action==='civitai_category').at(-1),{action:'civitai_category',id:'101',clip:second.id,category:'Created here'});
 assert.equal(first.category,'Example');assert.equal(second.category,'Created here');assert.equal(second.status,'approved');
 assert.match(await inspect(`${card}.querySelector('.cv-paths').textContent`),/Created here/);
 failCategory=true;await inspect(`${card}.querySelector('.cv-card-category select').value='Other';${card}.querySelector('.cv-card-category select').dispatchEvent(new Event('change'));${card}.querySelector('[data-apply-category]').click()`);await idle();
 assert.match(await inspect(`${card}.querySelector('.cv-card-category [role=status]').textContent`),/Matching video exists/);
 assert.equal(second.category,'Created here');assert.equal(await inspect(`${card}.querySelector('[data-apply-category]').disabled`),false,'A failed move can be retried');
 failCategory=false;
 await inspect(`${card}.querySelector('.cv-card-category details').open=true;${card}.querySelector('.cv-card-category input:not([type=checkbox])').value='New nested/Category';${card}.querySelector('.cv-card-category form').requestSubmit()`);await idle();
 assert.equal(second.category,'New nested/Category');assert.equal(first.category,'Example');
 queue.items.push({id:'102',clip:null,key:'102',name:'Neutral queued clip',category:'Example',state:'waiting'});await refreshView();
 await inspect(`const p=document.querySelector('[data-id="102"] .cv-card-category');p.querySelector('select').value='Other';p.querySelector('select').dispatchEvent(new Event('change'));p.querySelector('[data-apply-category]').click()`);await idle();
 assert.equal(queue.items.find(e=>e.id==='102').category,'Other');
 assert.equal(queue.items.filter(e=>e.id==='102').length,1,'Category changes update the existing queue row');
 if(process.env.S3F_TEST_SCREENSHOTS){await inspect(`${card}.scrollIntoView({block:'center'})`);fs.writeFileSync(path.join(process.env.S3F_TEST_SCREENSHOTS,'civitai-card-category.png'),Buffer.from((await call('Page.captureScreenshot')).data,'base64'));}
 // Card bulk actions are opt-in; the local-copy choice survives page/gallery changes.
 await click('cv-clear');queue.items=[];await refreshView();
 const setCardCategory=(id,value)=>inspect(`{const p=document.querySelector('[data-id="${id}"] .cv-card-category select');p.value=${JSON.stringify(value)};p.dispatchEvent(new Event('change'));}`);
 const cardField=(id,selector)=>`document.querySelector('[data-id="${id}"]').querySelector('${selector}')`;
 await inspect(`${card}.querySelector('select[aria-label="Local copy"]').value='${second.id}';${card}.querySelector('select[aria-label="Local copy"]').dispatchEvent(new Event('change'))`);
 await click('cv-select-page');
 assert.equal(await inspect(`${card}.querySelector('[data-apply-selected]').checked`),false);
 await setCardCategory('101','Other');
 assert.equal(await inspect(cardField('102','.cv-card-category select')+'.value'),'Example','Single-card category changes do not affect selected neighbours by default');
 await inspect(`${card}.querySelector('[data-tag-id="44"]').click()`);await idle();await click('cv-gallery-back');
 assert.equal(await inspect(`${card}.querySelector('select[aria-label="Local copy"]').value`),second.id,'Selected copy survives returning to the page');
 await inspect(`${card}.querySelector('[data-apply-selected]').click()`);
 await setCardCategory('101','Created here');
 assert.equal(await inspect(cardField('102','.cv-card-category select')+'.value'),'Created here');
 assert.equal(await inspect(`${card}.querySelector('[data-apply-category]').textContent`),'Apply category to 2 clips');
 const beforeCreate=calls.filter(c=>c.action==='category').length;
 await inspect(`window.savedPlayer=${card}.querySelector('video');${card}.querySelector('.cv-card-category details').open=true;${card}.querySelector('.cv-card-category input:not([type=checkbox])').value='Shared batch';${card}.querySelector('.cv-card-category form').requestSubmit();${card}.querySelector('.cv-card-category form').requestSubmit()`);await idle();
 assert.equal(calls.filter(c=>c.action==='category').length,beforeCreate+1,'Shared category is created once despite a repeated submit');
 assert.equal(first.category,'Example');assert.equal(second.category,'Shared batch','Only the selected local copy moves');
 assert.equal(await inspect(cardField('102','.cv-card-category select')+'.value'),'Shared batch');
 assert.equal(await inspect(`${card}.querySelector('video')===window.savedPlayer`),true,'Bulk categories preserve the player');
 assert.equal(calls.filter(c=>c.action==='download').length,1,'Category creation does not download remote clips');
 if(process.env.S3F_TEST_SCREENSHOTS){await inspect(cardField('102','.cv-card-category')+`.scrollIntoView({block:'center'})`);fs.writeFileSync(path.join(process.env.S3F_TEST_SCREENSHOTS,'civitai-shared-category.png'),Buffer.from((await call('Page.captureScreenshot')).data,'base64'));}
 await inspect(cardField('102','[data-enqueue]')+'.click()');await idle();
 assert.deepEqual(calls.filter(c=>c.action==='queue').at(-1).items.map(r=>[r.id,r.clip||null,r.category]),[['101',second.id,'Shared batch'],['102',null,'Shared batch']]);
 assert.equal(await inspect(`document.querySelector('#cv-selected').textContent`),'0 selected');
 assert.equal(await inspect(`${card}.querySelector('[data-apply-selected]').checked`),false,'The bulk option resets after the selection is queued');
 // Hidden selections on another result page are included once, with the clicked card.
 await inspect(`${card}.querySelector('[data-tag-id="44"]').click()`);await idle();
 await inspect(cardField('201','.cv-check')+'.click()');await click('cv-next-page');await idle();
 await inspect(cardField('203','[data-apply-selected]')+'.click()');
 assert.equal(await inspect(cardField('203','[data-enqueue]')+'.textContent'),'Add 2 clips to queue');
 await setCardCategory('203','Other');await inspect(cardField('203','[data-enqueue]')+'.click()');await idle();
 assert.deepEqual(calls.filter(c=>c.action==='queue').at(-1).items.map(r=>[r.id,r.category]),[['201','Other'],['203','Other']],'Off-page selection and unselected clicked card are both queued');
 assert.equal(await inspect(`document.querySelector('#cv-selected').textContent`),'0 selected');
 await click('cv-gallery-back');
 // Existing queue rows update in place. One failed move does not stop other categories.
 await inspect(`${card}.querySelector('select[aria-label="Local copy"]').value='${second.id}';${card}.querySelector('select[aria-label="Local copy"]').dispatchEvent(new Event('change'))`);
 await click('cv-select-page');await inspect(`${card}.querySelector('[data-apply-selected]').click()`);
 failCategory='101';await setCardCategory('101','Other');
 await inspect(`${card}.querySelector('[data-apply-category]').click()`);await idle();
 assert.match(await inspect(`${card}.querySelector('.cv-card-category [role=status]').textContent`),/Category set for 1 \/ 2 clips.*101: Matching video exists/);
 assert.equal(second.category,'Shared batch');assert.equal(queue.items.find(r=>r.id==='102').category,'Other');
 assert.equal(queue.items.filter(r=>r.id==='102').length,1);
 assert.equal(await inspect(`document.querySelector('#cv-selected').textContent`),'2 selected','Category failures keep selection for retry');
 failCategory=false;await inspect(`${card}.querySelector('[data-apply-category]').click()`);await idle();assert.equal(second.category,'Other');
 // A mixed existing/new queue applies the shared destination; failed additions keep selection.
 queue.items=queue.items.filter(r=>r.id!=='102');await refreshView();
 await setCardCategory('102','Created here');failQueue=true;
 await inspect(cardField('102','[data-enqueue]')+'.click()');await idle();
 assert.match(await inspect(`document.querySelector('#cv-status').textContent`),/Queue save failed/);
 assert.equal(await inspect(`document.querySelector('#cv-selected').textContent`),'2 selected');
 assert.equal(second.category,'Created here');assert.equal(queue.items.find(r=>r.id==='101').category,'Created here');
 assert.match(await inspect(`${card}.querySelector('.cv-paths').textContent`),/Created here/,'Queued local moves refresh their displayed paths');
 failQueue=false;holdQueue=true;
 const beforeRetry=calls.filter(c=>c.action==='queue').length;
 await inspect(cardField('102','[data-enqueue]')+'.click();'+cardField('102','[data-enqueue]')+'.click()');
 await until(()=>releaseQueue,'held bulk queue');assert.equal(calls.filter(c=>c.action==='queue').length,beforeRetry+1,'No duplicate queue request while busy');
 assert.equal(await inspect(`${card}.querySelector('[data-apply-selected]').disabled`),true);
 holdQueue=false;releaseQueue();await idle();
 assert.deepEqual(calls.filter(c=>c.action==='queue').at(-1).items.map(r=>r.id),['102'],'Already queued clips are not added again');
 assert.equal(queue.items.filter(r=>r.id==='101').length,1);assert.equal(await inspect(`document.querySelector('#cv-selected').textContent`),'0 selected');
 // A different queued local copy is protected; new additions succeed and the failed row stays selected.
 queue.items=queue.items.filter(r=>r.id!=='102');await refreshView();await click('cv-select-page');
 await inspect(`${card}.querySelector('[data-apply-selected]').click()`);await setCardCategory('102','Other');
 await inspect(cardField('102','[data-enqueue]')+'.click()');await idle();
 assert.equal(queue.items.find(r=>r.id==='102').category,'Other');assert.equal(second.category,'Created here');
 assert.equal(await inspect(`document.querySelector('#cv-selected').textContent`),'1 selected');
 assert.equal(await inspect(`${card}.querySelector('.cv-check').checked`),true);
 assert.match(await inspect(`document.querySelector('#cv-status').textContent`),/Category changes failed.*101: Another local copy is queued/);
 await click('cv-clear');
 // A card queue button remains a single-card action when the option is off.
 queue.items=queue.items.filter(r=>r.id!=='102');await refreshView();await click('cv-select-page');
 await inspect(cardField('102','[data-enqueue]')+'.click()');await idle();
 assert.deepEqual(calls.filter(c=>c.action==='queue').at(-1).items.map(r=>r.id),['102']);
 assert.equal(await inspect(`document.querySelector('#cv-selected').textContent`),'1 selected');await click('cv-clear');
 categorySupport=false;await refreshView();
 assert.equal(await inspect(`${card}.querySelector('[data-apply-category]').disabled`),true,'Old backend cannot move local clips');
 tagSearchSupport=false;tagSupport=false;await click('cv-refresh');await until(()=>inspect("document.querySelector('[data-tag-id=\"44\"]')?.disabled"),'old backend capability');
 assert.equal(await inspect("document.querySelector('[data-tag-id=\"44\"]').disabled"),true,'An old backend cannot silently run an unfiltered tag search');
 assert.equal(await inspect(`document.querySelector('#cv-tag-query').disabled`),true,'Old backend cannot search tags');
 assert.deepEqual(errors,[]);console.log('PASS: tags, filters, paging, cached Back, queue/download, retry, capabilities, shared categories/queue across pages, copy identity, partial failures and preserved previews.');
}finally{ws?.close();chrome.kill('SIGTERM');server.closeAllConnections();await new Promise(resolve=>server.close(resolve));fs.rmSync(temp,{recursive:true,force:true});}
