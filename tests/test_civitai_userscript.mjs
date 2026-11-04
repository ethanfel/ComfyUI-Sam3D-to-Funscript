// Neutral Civitai page and Tampermonkey bridge; no Civitai traffic or media downloads.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {spawn,spawnSync} from 'node:child_process';
import {createRequire} from 'node:module';

const require=createRequire(import.meta.url),scriptPath=path.resolve('tampermonkey/civitai-companion.user.js');
const {connection,mediaId,statusOf,galleryDetails,galleryURL,nodeFromContext,seriesTitle}=require(scriptPath),source=fs.readFileSync(scriptPath,'utf8');
const folder='f'.repeat(32),second='e'.repeat(32),clip='a'.repeat(32),copy='b'.repeat(32);
assert.deepEqual(connection('http://localhost:8188/'),{server:'http://localhost:8188/',folder:''});
assert.deepEqual(connection('http://0.0.0.0:8189/'),{server:'http://127.0.0.1:8189/',folder:''});
assert.deepEqual(connection(`https://example.test/comfy/api/sam3d_funscript/assets/folder.html?folder=${folder}&node=7`),{server:'https://example.test/comfy/api/',folder});
assert.deepEqual(connection('http://localhost:8188/sam3d_funscript/assets/workspace.html?workspace=123'),{server:'http://localhost:8188/',folder:''});
for(const raw of ['file:///tmp','javascript:alert(1)','https://secret@example.test','http://localhost:8188/?folder=invalid'])assert.throws(()=>connection(raw));
assert.equal(mediaId('/images/123?post=8','https://civitai.com'),'123');
assert.equal(mediaId('https://example.test/images/123','https://civitai.com'),null);
assert.equal(galleryURL('creator',{username:'Neutral creator'},'https://civitai.com'),'https://civitai.com/user/Neutral%20creator/videos');
assert.equal(galleryURL('post',{post:'77'},'https://civitai.red'),'https://civitai.red/posts/77');
assert.deepEqual(galleryDetails({result:{data:{json:{id:123,type:'video',user:{username:'Neutral'},postId:77}}}},'123'),{username:'Neutral',post:'77'});
assert.throws(()=>galleryDetails({result:{data:{json:{id:124,type:'video'}}}},'123'));
assert.equal(nodeFromContext({host_connected:false,nodes:[{node:'9'}],preferred:'9'}),null);
assert.equal(nodeFromContext({host_connected:true,nodes:[{node:'9'},{node:'10'}],preferred:null}),null);
assert.equal(nodeFromContext({host_connected:true,nodes:[{node:'9'},{node:'10'}],preferred:'10'}).node,'10');
const empty={items:{},queue:{items:[]},ignored:[]};
assert.equal(statusOf(null,'123').state,'unknown');assert.equal(statusOf(empty,'123').state,'new');
assert.equal(statusOf({...empty,items:{123:[{processed:true,status:'pending'}]}},'123').state,'draft');
assert.equal(statusOf({...empty,items:{123:[{status:'existing',existing:['video.funscript']}]}},'123').state,'done');
assert.equal(statusOf({...empty,items:{123:[{status:'pending',script_warning:'Invalid script',processed:false}]}},'123').done,false);
assert.equal(statusOf({...empty,items:{123:[{status:'existing'}]},queue:{items:[{id:'123',state:'processing'}]}},'123').state,'processing');
assert.equal(statusOf({...empty,queue:{items:[{id:'123',state:'ready'}]}},'123').done,false);
assert.equal(statusOf({...empty,items:{123:[{queue_state:'waiting'}]}},'123').state,'waiting');
assert.equal(statusOf({...empty,items:{123:[{processing:true}]},queue:{items:[{id:'123',state:'waiting'}]}},'123').state,'processing');
assert.equal(statusOf({...empty,status_ids:['123'],unindexed_ids:['123']},'123').label,'Status pending');
assert.equal(statusOf({...empty,status_ids:['123']},'124').state,'unknown');
assert.equal(seriesTitle('  A quiet\nevening  '),'A quiet evening');
assert.equal(seriesTitle('Example/A_quiet_evening_civitai_123_original.mp4',true),'A quiet evening');
assert.equal(seriesTitle('Civitai 123'),'');assert.equal(seriesTitle('Video'),'');
assert.doesNotMatch(source,/GM_download|showDirectoryPicker|createObjectURL|\/queue_start|startDownloads/);

const fixture=`
window.fixture=JSON.parse(localStorage.getItem('neutral-backend')||'null')||{
  libraries:[{folder:'${folder}',root:'/neutral/library',recursive:true,available:true},{folder:'${second}',root:'/neutral/second',recursive:true,available:true}],
  data:{
    '${folder}':{folder:'${folder}',root:'/neutral/library',categories:['Example','Other'],ignored:[],set_aside:{},series:{},series_labels:true,series_insert:true,series_append:true,downloads:{},
      items:{103:[{id:'${clip}',name:'Example/Neutral_civitai_103_original.mp4',status:'existing',existing:['Neutral.funscript'],processed:true,category:'Example'},
                   {id:'${copy}',name:'Other/Neutral_civitai_103_original.mp4',status:'pending',existing:[],processed:false,category:'Other'}],
             104:[{id:'c'.repeat(32),name:'Neutral_civitai_104_original.mp4',status:'pending',processed:true,category:'Example',civitai_temporary:true}]},
      queue:{stage:'idle',items:[]}},
    '${second}':{folder:'${second}',root:'/neutral/second',categories:['Second'],items:{},ignored:[],set_aside:{},series:{},series_labels:true,series_insert:true,series_append:true,downloads:{},queue:{stage:'idle',items:[]}}
  }
};
window.calls=[];window.failQueue=false;window.dropQueueReply=false;window.failCategory=false;window.failGet=false;window.failDiscovery=sessionStorage.getItem('fail-discovery')==='true';window.holdQueue=false;window.held=[];
window.followFolder='${folder}';window.ambiguousNode=false;window.holdContext=false;window.heldContext=[];
window.holdLibrary=false;window.heldLibrary=[];
window.snapshotHeldLibrary=false;window.pollTick=null;window.clockOffset=0;
const nativeInterval=window.setInterval,nativeNow=Date.now;
window.setInterval=(callback,delay,...args)=>{if(delay===15000)pollTick=callback;return nativeInterval(callback,delay,...args);};
Date.now=()=>nativeNow()+clockOffset;
window.workspaceMode=sessionStorage.getItem('workspace-mode')==='true';window.unavailableLibrary=false;
window.missingCompanion=sessionStorage.getItem('missing-companion')==='true';window.legacyOffline=sessionStorage.getItem('legacy-offline')==='true';
window.failSeries=false;window.failGallery=false;window.siteCalls=[];window.opened=[];window.nativeMenuClicks=0;
window.holdSeries=false;window.heldSeries=[];window.dropSeriesReply=false;
window.failSeriesId='';window.dropSeriesId='';window.dropSeriesNumber=null;window.omitFastIds=[];
window.renderProfileNav=username=>{
  document.getElementById('profile-nav')?.remove();
  const nav=document.createElement('nav');nav.id='profile-nav';nav.setAttribute('role','tablist');
  for(const [view,label] of [['','Overview'],['images','Images']]){
    const link=document.createElement('a');link.href='/user/'+encodeURIComponent(username)+(view?'/'+view:'')+(view==='images'?'?sort=Newest':'');
    link.textContent=label;link.className='profile-tab';link.setAttribute('role','tab');link.setAttribute('aria-selected',String(view==='images'));
    if(view==='images')link.id='profile-images';nav.append(link);
  }
  document.body.prepend(nav);
};
const profile=location.pathname.match(/^\\/user\\/([^/]+)/);if(profile)renderProfileNav(decodeURIComponent(profile[1]));
window.open=url=>{const tab={opener:window,location:{href:url},closed:false,close(){this.closed=true;}};opened.push(tab);return tab;};
const nativeFetch=window.fetch;
window.fetch=async(input,options)=>{
  const url=new URL(input,location.href);
  if(url.pathname!=='/api/trpc/image.get')return nativeFetch(input,options);
  siteCalls.push({url:url.href,credentials:options?.credentials});
  if(failGallery)return new Response('Not available',{status:403});
  const id=JSON.parse(url.searchParams.get('input')).json.id;
  return new Response(JSON.stringify({result:{data:{json:{id,type:'video',user:{username:'Neutral creator'},postId:77}}}}),{status:200});
};
window.GM_getValue=(key,fallback)=>JSON.parse(localStorage.getItem('gm:'+key)||'null')??fallback;
window.GM_setValue=(key,value)=>localStorage.setItem('gm:'+key,JSON.stringify(value));
window.GM_registerMenuCommand=()=>{};
window.GM_xmlhttpRequest=details=>{
  const url=new URL(details.url),body=details.data?JSON.parse(details.data):undefined;
  const call={url:url.href,method:details.method,body,headers:details.headers,done:false};calls.push(call);
  const statusResponse=value=>{
    if(!value?.items||!url.searchParams.has('ids'))return value;
    const ids=url.searchParams.get('ids').split(',').filter(Boolean);
    return {...value,items:Object.fromEntries(Object.entries(value.items).filter(([id])=>ids.includes(id)&&!omitFastIds.includes(id))),status_ids:ids,unindexed_ids:ids.filter(id=>omitFastIds.includes(id))};
  };
  const respond=()=>{
    let status=200,result;const parts=url.pathname.split('/'),id=parts[3],action=parts[4],library=fixture.data[id];
    if(url.pathname==='/sam3d_funscript/companion'){
      if(!workspaceMode||missingCompanion){status=404;result='No standalone app';}
      else if(failDiscovery){status=503;result='Server offline';}
      else result={app:'motion-workspace',url:'http://192.168.1.51:8090/',capabilities:{clip_status:true},library:unavailableLibrary?null:{folder:followFolder,root:fixture.data[followFolder].root,ready:true},error:unavailableLibrary?'Choose a library in Motion Workspace.':null};
    }
    else if(url.pathname==='/sam3d_funscript/civitai-node'){
      if(failDiscovery){status=503;result='Server offline';}
      else result={host_connected:!legacyOffline,preferred:ambiguousNode?null:'9',nodes:ambiguousNode?[{node:'9',ready:true,folder:'${folder}'},{node:'10',ready:true,folder:'${second}'}]:
        [{node:'9',title:'Folder Processing Timeline',folder:followFolder,root:fixture.data[followFolder].root,ready:true}]};
    }
    else if(url.pathname==='/sam3d_funscript/civitai'){result={libraries:fixture.libraries,errors:[]};}
    else if(parts[2]==='civitai'&&library){
      if(details.method==='GET'){if(failGet){status=503;result='Server offline';}else result=library;}
      else if(action==='category'){if(!library.categories.includes(body.name))library.categories.push(body.name);result=library;}
      else if(action==='ignore'){library.ignored=library.ignored.filter(id=>id!==body.id);if(body.ignored)library.ignored.push(body.id);result=library;}
      else if(action==='series'){
        if(failSeries||failSeriesId===body.id){status=409;result='Series save failed';}
        else{
          const shifted={},previous=library.series[body.id];
          const number=body.append?(previous?.name===body.name?previous.number:Math.max(0,...Object.values(library.series).filter(label=>label.name===body.name).map(label=>label.number))+1):body.number;
          if(!body.append&&body.enabled&&Object.entries(library.series).some(([id,label])=>id!==body.id&&label.name===body.name&&label.number===number))
            for(const [id,label] of Object.entries(library.series))if(id!==body.id&&label.name===body.name&&label.number>=number){library.series[id]={...label,number:label.number+1};shifted[id]=library.series[id];}
          if(body.enabled)library.series[body.id]={name:body.name,number};else delete library.series[body.id];
          result={id:body.id,series:library.series[body.id]||null};if(Object.keys(shifted).length)result.shifted=shifted;
        }
      }
      else if(action==='queue'){
        if(failQueue){status=409;result='Queue save failed';}
        else{
          const rejected=body.action==='add'&&body.items.some(row=>{
            const copies=library.items[row.id]||[],entry=row.clip?copies.find(item=>item.id===row.clip):copies[0];
            return library.ignored.includes(row.id)||entry?.status==='ignored';
          });
          if(rejected){status=400;result='Restore ignored clips before adding them to the queue.';}
          if(!rejected&&body.action==='add')for(const row of body.items)if(!library.queue.items.some(item=>item.id===row.id)){
            const copies=library.items[row.id]||[],entry=row.clip?copies.find(item=>item.id===row.clip):copies[0];
            library.queue.items.push({...row,clip:entry?.id||null,key:'key-'+row.id,state:entry?.status==='approved'?'approved':entry?.processed?'ready':'waiting'});
          }
          if(body.action==='remove')library.queue.items=library.queue.items.filter(row=>row.key!==body.key);
          if(body.action==='retry')library.queue.items.find(row=>row.key===body.key).state='waiting';
          if(body.action==='first'){const at=library.queue.items.findIndex(row=>row.key===body.key);library.queue.items.unshift(...library.queue.items.splice(at,1));}
          if(body.action==='set_aside')for(const row of body.items){library.set_aside[row.id]=row;library.queue.items=library.queue.items.filter(item=>item.id!==row.id);}
          if(body.action==='restore_review')for(const row of body.items)delete library.set_aside[row.id];
          if(!rejected)result=library.queue;
        }
      }else{status=400;result='Unexpected Civitai action';}
    }else if(parts[2]==='folders'&&library&&action==='civitai_category'){
      if(failCategory){status=409;result='Matching video exists';}
      else{const row=library.queue.items.find(item=>item.id===body.id);if(row)row.category=body.category;
        const local=library.items[body.id]?.find(item=>item.id===body.clip);if(local)local.category=body.category;result={relocated:!!local};}
    }else{status=400;result='Unexpected endpoint';}
    localStorage.setItem('neutral-backend',JSON.stringify(fixture));
    call.done=true;
    if((dropSeriesReply||dropSeriesId===body?.id&&(dropSeriesNumber===null||dropSeriesNumber===body?.number))&&details.method==='POST'&&url.pathname.endsWith('/series')&&status===200){dropSeriesReply=false;dropSeriesId='';dropSeriesNumber=null;details.ontimeout();return;}
    if(dropQueueReply&&details.method==='POST'&&url.pathname.endsWith('/queue')&&status===200){dropQueueReply=false;details.ontimeout();return;}
    details.onload({status,finalUrl:url.href,responseText:status===200?JSON.stringify(statusResponse(result)):result});
  };
  if(holdContext&&['/sam3d_funscript/civitai-node','/sam3d_funscript/companion'].includes(url.pathname)&&
      (url.pathname.endsWith('civitai-node')||workspaceMode))heldContext.push(respond);
  else if(holdLibrary&&details.method==='GET'&&fixture.data[url.pathname.split('/')[3]]){
    const snapshot=snapshotHeldLibrary?JSON.stringify(statusResponse(fixture.data[url.pathname.split('/')[3]])):null;
    heldLibrary.push(snapshot===null?respond:()=>{call.done=true;details.onload({status:200,finalUrl:url.href,responseText:snapshot});});
  }
  else if(holdSeries&&details.method==='POST'&&url.pathname.endsWith('/series'))heldSeries.push(respond);
  else if(holdQueue&&details.method==='POST'&&url.pathname.endsWith('/queue'))held.push(respond);else setTimeout(respond,20);
};`;
const html=`<!doctype html><html><head><meta charset="utf-8"><title>Neutral Civitai fixture</title><style>
article{display:inline-block;vertical-align:top}a.card{display:inline-block;width:250px;height:180px;position:relative;background:#ccc;margin:10px}video{width:250px;height:180px}
.native-menu{position:absolute;top:8px;right:8px;width:26px;height:26px;text-align:center;background:white;color:black;z-index:1;cursor:pointer}
.native-link{position:absolute;top:42px;right:8px;width:28px;height:28px;background:white;border-radius:50%}
.profile-tab{display:inline-flex;padding:8px 14px;gap:6px;border:1px solid #52616c;border-radius:6px;margin:4px;color:inherit;text-decoration:none}
</style></head><body><main>
${[101,102,103,104].map(id=>`<article><a class="card" id="card-${id}" href="/images/${id}"><video muted loop playsinline preload="none" src="/neutral-preview.mp4"></video><span class="native-menu" role="button" onclick="event.preventDefault();event.stopPropagation();nativeMenuClicks++">⋮</span><span class="native-link"></span></a>${id===102?'<a href="/user/VisibleCreator/videos">Visible creator</a>':''}</article>`).join('')}
<a id="still" href="/images/999"><img alt="Still image"></a></main>
<script>${fixture}</script><script>${source.replace(/<\/script/gi,'<\\/script')}</script></body></html>`;
const temp=fs.mkdtempSync(path.join(os.tmpdir(),'s3f-userscript-')),profile=path.join(temp,'chrome');
const movie=path.join(temp,'neutral.mp4');
const encode=spawnSync('ffmpeg',['-hide_banner','-loglevel','error','-f','lavfi','-i','color=c=gray:s=64x48:r=10:d=2','-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=2','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac','-shortest','-movflags','+faststart',movie]);
assert.equal(encode.status,0,encode.stderr?.toString());const media=fs.readFileSync(movie);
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
    else if(message.method==='Fetch.requestPaused'){
      const preview=message.params.request.url.endsWith('/neutral-preview.mp4');
      void call('Fetch.fulfillRequest',{requestId:message.params.requestId,responseCode:200,responseHeaders:[{name:'Content-Type',value:preview?'video/mp4':'text/html'},{name:'Content-Length',value:String(preview?media.length:Buffer.byteLength(html))}],body:(preview?media:Buffer.from(html)).toString('base64')});
    }
  });
  const inspect=async expression=>{const result=await call('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true,userGesture:true});if(result.exceptionDetails)throw Error(JSON.stringify(result.exceptionDetails));return result.result.value;};
  await call('Runtime.enable');await call('Page.enable');await call('Fetch.enable',{patterns:[{urlPattern:'https://civitai.com/*'},{urlPattern:'https://civitai.red/*'}]});
  await call('Emulation.setDeviceMetricsOverride',{width:1400,height:1000,deviceScaleFactor:1,mobile:false});
  const panel=`document.querySelector('#s3f-civitai-companion').shadowRoot`;
  const get=id=>`${panel}.getElementById('${id}')`;
  const click=id=>inspect(`${get(id)}.click()`);
  const select=(id,value)=>inspect(`${get(id)}.value=${JSON.stringify(value)};${get(id)}.dispatchEvent(new Event('change'))`);
  const text=id=>inspect(`${get(id)}.textContent`);
  const idle=()=>until(()=>inspect(`!${get('connect')}.disabled`),'action finished');
  const settled=()=>until(()=>inspect('calls.every(row=>row.done)'),'background requests finished');
  const switchFolder=async value=>{await inspect(`followFolder=${JSON.stringify(value)}`);await click('refresh');await idle();};
  const badge=(id,which=1)=>`document.querySelector('#card-${id} .s3f-civitai-badge').shadowRoot.querySelectorAll('button')[${which}]`;
  const removeCreator=id=>inspect(`${get('creator-list')}.querySelector('[data-clip="${id}"] .creator-remove').click()`);
  const creatorArrow=(id,direction)=>`${get('creator-list')}.querySelector('[data-clip="${id}"] .creator-${direction}')`;
  const moveCreator=(id,direction)=>inspect(`${creatorArrow(id,direction)}.click()`);
  const creatorFinished=()=>until(()=>inspect(`${get('launcher-label')}.textContent==='Funscript'&&!${get('connect')}.disabled`),'series queued and creator reset');
  const video=id=>`document.querySelector('#card-${id} video')`;
  const hover=id=>inspect(`document.querySelector('#card-${id}').dispatchEvent(new PointerEvent('pointerenter',{pointerType:'mouse'}))`);
  const leave=id=>inspect(`document.querySelector('#card-${id}').dispatchEvent(new PointerEvent('pointerleave',{pointerType:'mouse'}))`);
  const gallery=async(id,kind)=>{await inspect(`${badge(id)}.click()`);await click(kind==='creator'?'clip-author-open':'clip-post-open');};
  const screenshot=async name=>{if(process.env.S3F_TEST_SCREENSHOTS){fs.mkdirSync(process.env.S3F_TEST_SCREENSHOTS,{recursive:true});fs.writeFileSync(path.join(process.env.S3F_TEST_SCREENSHOTS,name+'.png'),Buffer.from((await call('Page.captureScreenshot')).data,'base64'));}};
  async function navigate(url='https://civitai.com/videos'){await call('Page.navigate',{url});await until(()=>inspect(`location.href===${JSON.stringify(new URL(url).href)}&&!!document.querySelector('#s3f-civitai-companion')`),'userscript');await idle();}
  await navigate();
  assert.equal(await inspect(`${get('panel')}.hidden`),true,'The companion starts as a small launcher');
  assert(await inspect(`document.querySelector('#s3f-civitai-companion').getBoundingClientRect().width<150`));
  assert.equal(await inspect(`getComputedStyle(${badge(101)}).pointerEvents`),'none','Idle overlays do not intercept the gallery');
  await screenshot('collapsed');await click('launcher');await click('tab-settings');
  // Real native video playback with a generated audio track, before any ComfyUI connection.
  assert.equal(await inspect(`${get('play-hover')}.checked`),true);await click('hover-sound');await hover(101);
  await until(()=>inspect(`!${video(101)}.paused&&!${video(101)}.muted&&${video(101)}.readyState>=2`),'hover audio playback');
  await until(()=>inspect(`getComputedStyle(${badge(101)}).opacity==='1'`),'hover reveals compact controls');
  assert(await inspect(`document.querySelector('#card-101 .s3f-civitai-badge').getBoundingClientRect().width<125`));
  await until(()=>inspect(`typeof ${video(101)}.webkitAudioDecodedByteCount==='undefined'||${video(101)}.webkitAudioDecodedByteCount>0`),'audio track decoded');
  assert.equal(await inspect(`(()=>{const controls=document.querySelector('#card-101 .s3f-civitai-badge').getBoundingClientRect();return [...document.querySelectorAll('#card-101 .native-menu,#card-101 .native-link')].every(el=>{const r=el.getBoundingClientRect();return controls.right<=r.left||controls.left>=r.right||controls.bottom<=r.top||controls.top>=r.bottom})})()`),true,'Companion controls leave native menu and permalink clear');
  const nativePoint=await inspect(`(()=>{const r=document.querySelector('#card-101 .native-menu').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()`);
  await call('Input.dispatchMouseEvent',{type:'mouseMoved',...nativePoint});
  await call('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...nativePoint});
  await call('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...nativePoint});
  assert.equal(await inspect('nativeMenuClicks'),1,'The gallery menu remains clickable while companion controls are visible');
  await screenshot('gallery-controls');await call('Input.dispatchMouseEvent',{type:'mouseMoved',x:0,y:0});
  await hover(102);await until(()=>inspect(`!${video(102)}.paused&&!${video(102)}.muted`),'next hover audio');
  assert.equal(await inspect(`${video(101)}.muted&&${video(101)}.paused`),true,'Switching cards silences the previous preview');
  await inspect(`${video(102)}.muted=true`);await until(()=>inspect(`!${video(102)}.muted`),'Civitai mute reset handled');
  await inspect(`${get('volume')}.value='35';${get('volume')}.dispatchEvent(new Event('input'))`);
  assert.equal(await inspect(`${video(102)}.volume`),.35);await leave(102);
  assert.equal(await inspect(`${video(102)}.muted&&${video(102)}.paused`),true,'Leaving the card stops sound');
  await until(()=>inspect(`getComputedStyle(${badge(102)}).opacity==='0'`),'leaving hides card controls');
  await inspect(`${badge(102)}.focus()`);assert.equal(await inspect(`getComputedStyle(${badge(102)}).pointerEvents`),'auto','Keyboard focus reveals controls');await inspect(`${badge(102)}.blur()`);
  await inspect(`window.nativePlay=${video(101)}.play;${video(101)}.play=function(){return this.muted?nativePlay.call(this):Promise.reject(new DOMException('Fixture blocked audio','NotAllowedError'));}`);
  await hover(101);await until(()=>inspect(`${get('playback-status')}.textContent.includes('Click Sound')&&${video(101)}.muted`),'blocked audio fallback');
  await inspect(`${video(101)}.play=nativePlay;${badge(101,2)}.click()`);await until(()=>inspect(`!${video(101)}.muted&&!${video(101)}.paused`),'click enables audio');
  await inspect(`window.dispatchEvent(new Event('blur'))`);assert.equal(await inspect(`${video(101)}.muted&&${video(101)}.paused`),true);
  // A lazy hover player added after pointer entry becomes audible too.
  await call('Input.dispatchMouseEvent',{type:'mouseMoved',x:130,y:300});
  await inspect(`const card=document.createElement('a');card.id='card-105';card.className='card';card.href='/images/105';card.style.cssText='position:fixed;left:20px;top:220px';card.innerHTML='<img alt="Neutral poster">';document.querySelector('main').append(card)`);
  await until(()=>inspect(`!!document.querySelector('#card-105 .s3f-civitai-badge')`),'lazy card mounted');
  assert.equal(await inspect(`document.querySelector('#card-105 .s3f-civitai-badge').dataset.active`),'true','Cards mounted under the pointer reveal controls without leaving and re-entering');await hover(105);
  await inspect(`const player=document.createElement('video');player.muted=true;player.loop=true;player.src='/neutral-preview.mp4';document.querySelector('#card-105').append(player)`);
  await until(()=>inspect(`!${video(105)}.paused&&!${video(105)}.muted`),'lazy player audio');await leave(105);
  await inspect(`document.querySelector('#card-105').remove()`);
  await call('Input.dispatchMouseEvent',{type:'mouseMoved',x:0,y:0});
  // Author and post navigation use same-site metadata only on demand.
  assert.equal(await inspect('siteCalls.length'),0);await gallery(101,'creator');
  await until(()=>inspect(`opened.at(-1).location.href.endsWith('/user/Neutral%20creator/videos')`),'author gallery');
  assert.equal(await inspect('opened.at(-1).opener'),null);assert.equal(await inspect('siteCalls.length'),1);
  await gallery(101,'post');await until(()=>inspect(`opened.at(-1).location.href.endsWith('/posts/77')`),'post gallery');
  assert.equal(await inspect('siteCalls.length'),1,'Post reuses the metadata lookup');
  await gallery(102,'creator');await until(()=>inspect(`opened.at(-1).location.href.endsWith('/user/VisibleCreator/videos')`),'visible author link');
  assert.equal(await inspect('siteCalls.length'),1,'Visible author links do not need a request');
  await inspect('failGallery=true');await gallery(104,'creator');await until(()=>inspect(`${get('gallery-status')}.textContent.includes('403')`),'gallery access error');
  assert.equal(await inspect('opened.at(-1).closed'),true);await inspect('failGallery=false');
  // Still images only receive badges on a video-only gallery. Mixed galleries exclude them.
  await inspect(`history.pushState({},'', '/posts/77');window.dispatchEvent(new PopStateEvent('popstate'))`);
  await until(()=>inspect(`!document.querySelector('#still .s3f-civitai-badge')`),'mixed gallery excludes images');
  await inspect(`${get('server')}.value='http://127.0.0.1:8189/';ambiguousNode=true`);await click('connect');await idle();
  assert.match(await text('connect-result'),/Select your Folder Processing Timeline node in ComfyUI/);
  assert.equal(await inspect(`${get('enqueue')}.disabled`),true);
  await inspect('ambiguousNode=false;holdContext=true;holdLibrary=true');await click('connect');
  await until(()=>inspect('heldContext.length===1'),'node connection held');
  assert.match(await text('connect-result'),/Connecting/);assert.equal(await text('connect'),'Connecting…');
  await inspect('holdContext=false;heldContext.splice(0).forEach(fn=>fn())');
  await until(()=>inspect('heldLibrary.length===1'),'initial library scan held');
  assert.equal(await inspect(`${get('enqueue')}.disabled`),true,'Queue saving waits for the library');
  assert.equal(await inspect(`${badge(101,0)}.disabled`),false,'Selection is enabled as soon as the folder is known');
  const postsDuringScan=await inspect('calls.filter(row=>row.method==="POST").length');
  await inspect(`${badge(101,0)}.click()`);assert.equal(await text('selected-count'),'1','Select during the initial scan');
  await inspect(`${badge(101,0)}.click()`);assert.equal(await text('selected-count'),'0','Deselect during the initial scan');
  assert.equal(await inspect('calls.filter(row=>row.method==="POST").length'),postsDuringScan,'Selection stays local');
  await inspect('holdLibrary=false;heldLibrary.splice(0).forEach(fn=>fn())');await idle();
  assert.equal(await inspect(`${get('library')}`),null,'No independent saved-folder picker');
  assert.match(await text('node-folder'),/\/neutral\/library · node 9/);
  assert.equal(await inspect('calls.some(row=>new URL(row.url).pathname==="/sam3d_funscript/civitai")'),false,'Registered test libraries are not used');
  assert.match(await text('connection-status'),/Connected/);
  assert.equal(await inspect(`${badge(103)}.dataset.state`),'done');assert.equal(await inspect(`${badge(104)}.dataset.state`),'draft');
  await inspect('holdLibrary=true');await click('refresh');await until(()=>inspect('heldLibrary.length===1'),'status scan held');
  await inspect(`${badge(101)}.click()`);assert.equal(await inspect(`${get('clip-select')}.disabled`),false);
  await click('clip-select');assert.equal(await text('selected-count'),'1','Clip selection works during refresh');
  await inspect('holdLibrary=false;heldLibrary.splice(0).forEach(fn=>fn())');await idle();
  assert.equal(await text('selected-count'),'1','Refresh retains selections made while waiting');
  await inspect(`${badge(101,0)}.click()`);assert.equal(await text('selected-count'),'0');
  // Series marks apply even before a clip is downloaded or queued.
  await inspect(`${badge(101)}.click()`);await click('series-enabled');
  await click('series-builder');
  assert.equal(await inspect(`new URL(opened.at(-1).location.href).searchParams.get('folder')`),folder);
  assert.equal(await inspect(`new URL(opened.at(-1).location.href).searchParams.get('view')`),'series','Builder shortcut opens this library directly');
  await inspect(`${get('series-name')}.value='Night walk';${get('series-name')}.dispatchEvent(new Event('input'));${get('series-number')}.value='3';${get('series-number')}.dispatchEvent(new Event('input'))`);
  await inspect('failSeries=true');await click('series-save');await idle();assert.match(await text('status'),/Series save failed/);
  assert.equal(await inspect(`${get('series-name')}.value`),'Night walk');assert.equal(await inspect(`${get('series-number')}.value`),'3');
  await click('refresh');await idle();assert.equal(await inspect(`${get('series-number')}.value`),'3','Polling preserves unsaved series edits');
  await inspect('failSeries=false');await click('series-save');await idle();
  assert.deepEqual(await inspect(`fixture.data['${folder}'].series['101']`),{name:'Night walk',number:3});
  assert.equal(await inspect(`document.querySelector('#card-101 .s3f-civitai-badge').shadowRoot.querySelector('.series').textContent`),'#3');
  await inspect(`${badge(102)}.click()`);await click('series-enabled');await select('series-pick','Night walk');
  assert.equal(await inspect(`${get('series-name-label')}.hidden`),true,'Existing series are selected without retyping a name');
  assert.equal(await inspect(`${get('series-number')}.value`),'4','Suggest the next clip number');
  await inspect(`${get('series-number')}.value='3';${get('series-number')}.dispatchEvent(new Event('input'))`);
  assert.match(await text('series-insert-hint'),/1 clip.*move up/);assert.equal(await text('series-save'),'Insert clip');
  await screenshot('series-insertion');await click('series-save');await idle();
  assert.equal(await inspect(`fixture.data['${folder}'].series['101'].number`),4);
  assert.equal(await inspect(`document.querySelector('#card-101 .s3f-civitai-badge').shadowRoot.querySelector('.series').textContent`),'#4','Shifted labels update immediately');
  assert.equal(await inspect(`fixture.data['${folder}'].series['102'].number`),3);
  await click('tab-browse');await screenshot('browse');
  await inspect(`${get('new-category')}.value='Dance/October'`);await click('add-category');await idle();
  assert.equal(await inspect(`${get('category')}.value`),'Dance/October');
  await inspect(`${badge(101,0)}.click();${badge(102,0)}.click()`);assert.equal(await text('selected-count'),'2');
  await inspect(`window.beforeSelection=${get('selection-list')}.querySelector('select')`);await click('refresh');await idle();
  assert.equal(await inspect(`beforeSelection===${get('selection-list')}.querySelector('select')`),true,'Unchanged status polls preserve category controls');
  await inspect('failQueue=true');await click('enqueue');await idle();
  assert.equal(await text('selected-count'),'2');assert.match(await text('status'),/Queue save failed/);
  await inspect('failQueue=false;holdQueue=true');await click('enqueue');
  await until(()=>inspect('held.length===1'),'queue held');assert.equal(await inspect(`${get('connect')}.disabled`),true);
  await inspect(`${badge(104,0)}.click()`);assert.equal(await text('selected-count'),'3','Select the next clip while the queue is saving');
  await click('enqueue');await inspect('holdQueue=false;held.splice(0).forEach(fn=>fn())');await idle();
  assert.equal(await text('selected-count'),'1','Queue completion retains new selections');assert.equal(await text('queue-count'),'2');
  await click('clear');await idle();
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
  await inspect(`followFolder='${second}'`);const postsBeforeChange=await inspect('calls.filter(row=>row.method==="POST").length');
  await click('enqueue');await idle();assert.match(await text('connect-result'),/Folder node changed/);
  assert.equal(await inspect('calls.filter(row=>row.method==="POST").length'),postsBeforeChange,'A node change blocks writes to the previous folder');
  await switchFolder(second);assert.equal(await text('selected-count'),'0');assert.equal(await text('queue-count'),'0');
  assert.equal(await inspect(`${get('category')}.value`),'','Category destination must not leak across libraries');
  await inspect(`${badge(101)}.click()`);assert.equal(await inspect(`${get('series-enabled')}.checked`),false,'Series labels stay scoped to their library');
  await switchFolder(folder);assert.equal(await text('selected-count'),'1');assert.equal(await text('queue-count'),'1');
  await inspect('failGet=true');await click('refresh');await idle();
  assert.match(await text('connection-status'),/unavailable/);assert.equal(await inspect(`${get('enqueue')}.disabled`),true);assert.equal(await text('selected-count'),'1');
  await inspect('failGet=false');await click('refresh');await idle();
  const beforeReload=await inspect('calls');
  assert(beforeReload.every(row=>new URL(row.url).hostname==='127.0.0.1'));
  assert(beforeReload.every(row=>!/(download|queue_start|prompt)$/.test(row.url)));
  await navigate();assert.equal(await text('selected-count'),'1');assert.equal(await text('queue-count'),'1');
  assert.equal(await inspect(`${get('hide-done')}.checked`),true);
  assert.equal(await inspect(`${get('hover-sound')}.checked`),true);assert.equal(await inspect(`${get('volume')}.value`),'35');
  await inspect(`${badge(101)}.click()`);assert.equal(await inspect(`${get('series-number')}.value`),'4');
  await click('series-enabled');await click('series-save');await idle();assert.equal(await inspect(`fixture.data['${folder}'].series['101']`),undefined);
  await inspect(`sessionStorage.setItem('fail-discovery','true')`);await navigate();
  assert.equal(await text('selected-count'),'1','An offline reload keeps saved selections');
  assert.match(await text('status'),/Server offline/);assert.equal(await inspect(`${get('enqueue')}.disabled`),true);
  await inspect(`failDiscovery=false;sessionStorage.removeItem('fail-discovery')`);await click('connect');await idle();
  assert.equal(await text('selected-count'),'1');assert.deepEqual(errors,[]);
  await click('collapse');await click('refresh');await idle();assert.equal(await inspect(`${get('panel')}.hidden`),true,'Status polling does not reopen the panel');
  await navigate();assert.equal(await inspect(`${get('panel')}.hidden`),true,'Remember a manually closed panel');
  await click('launcher');await click('tab-browse');
  await call('Emulation.setDeviceMetricsOverride',{width:360,height:700,deviceScaleFactor:1,mobile:false});
  await inspect('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))');
  const bounds=await inspect(`(()=>{const rect=document.querySelector('#s3f-civitai-companion').getBoundingClientRect();return {left:rect.left,right:rect.right,width:innerWidth}})()`);
  assert(bounds.left>=0&&bounds.right<=bounds.width,JSON.stringify(bounds));
  await call('Emulation.setDeviceMetricsOverride',{width:1400,height:1000,deviceScaleFactor:1,mobile:false});
  await screenshot('userscript');
  // Migrated workers advertise the controller. Selections move with the same library.
  await inspect('workspaceMode=true;sessionStorage.setItem("workspace-mode","true")');await click('refresh');await idle();
  assert.equal(await inspect(`${get('server')}.value`),'http://192.168.1.51:8090/');
  assert.equal(await text('selected-count'),'1','Keep existing selections when the worker moves to Docker');
  assert.match(await text('connection-status'),/Motion Workspace/);assert.doesNotMatch(await text('connection-status'),/node /);
  const statusRequest=new URL(await inspect('calls.filter(row=>row.method==="GET"&&/\\/civitai\\/[a-f0-9]{32}$/.test(new URL(row.url).pathname)).at(-1).url'));
  assert(statusRequest.searchParams.get('ids').includes('103'));assert(statusRequest.searchParams.get('ids').includes('202'),'Selected clips outside the gallery retain status');
  const appLink=new URL(await inspect(`${get('open-library')}.href`));assert.equal(appLink.origin,'http://192.168.1.51:8090');assert.equal(appLink.searchParams.get('folder'),folder);
  await inspect(`${badge(102)}.click()`);await click('series-builder');const builder=new URL(await inspect('opened.at(-1).location.href'));
  assert.equal(builder.pathname,'/');assert.equal(builder.searchParams.get('folder'),folder);assert.equal(builder.searchParams.get('view'),'series');
  await inspect(`${get('new-category')}.value='From app'`);await click('add-category');await idle();
  const appPost=await inspect('calls.filter(row=>row.method==="POST").at(-1)');assert.equal(new URL(appPost.url).origin,'http://192.168.1.51:8090');assert.equal(appPost.headers.Origin,'http://192.168.1.51:8090');
  // Gallery clicks build a series directly, serially and independently of queue selection.
  await click('tab-creator');await click('creator-start');
  const selectionBeforeCreator=await text('selected-count'),queueBeforeCreator=await inspect(`fixture.data['${folder}'].queue.items`);
  await inspect(`holdSeries=true;document.querySelector('#card-101').title='A quiet evening';${badge(101,0)}.click();${badge(102,0)}.click();${badge(104,0)}.click();${badge(101,0)}.click()`);
  await until(()=>inspect('heldSeries.length===1'),'first creator append held');
  assert.equal(await text('selected-count'),selectionBeforeCreator);
  assert.equal(await inspect(`${get('creator-finish')}.disabled`),true);assert.equal(await inspect(`${badge(101,0)}.textContent`),'…');
  assert.match(await text('creator-status'),/3 pending/);assert.equal(await inspect(`${get('creator-name')}.value`),'A quiet evening');
  await inspect('holdSeries=false;heldSeries.splice(0).forEach(fn=>fn())');await idle();
  for(const [id,number] of [[101,1],[102,2],[104,3]])assert.deepEqual(await inspect(`fixture.data['${folder}'].series['${id}']`),{name:'A quiet evening',number});
  assert.deepEqual(await inspect(`fixture.data['${folder}'].queue.items`),queueBeforeCreator,'Series clicks do not enqueue or download');
  assert.equal(await inspect(`document.querySelector('#card-103').getAttribute('data-s3f-hide-done')`),null,'Creator mode includes completed videos');
  const appendPosts=await inspect('calls.filter(row=>row.body?.append).length');await inspect(`${badge(102,0)}.click()`);
  assert.equal(await inspect('calls.filter(row=>row.body?.append).length'),appendPosts,'An added clip cannot be accidentally renumbered');
  // Arrows swap adjacent clips without shifting the rest of the series.
  assert.equal(await inspect(`${creatorArrow(101,'up')}.disabled`),true);
  assert.equal(await inspect(`${creatorArrow(104,'down')}.disabled`),true);
  await inspect('holdSeries=true');await moveCreator(102,'up');
  await until(()=>inspect('heldSeries.length===1'),'first reorder write held');
  assert.equal(await inspect(`${get('creator-finish')}.disabled`),true);
  assert.equal(await inspect(`${get('creator-discard')}.disabled`),true);
  assert.equal(await inspect(`${creatorArrow(104,'up')}.disabled`),true);
  assert.equal(await inspect(`${get('creator-list')}.querySelector('[data-clip="101"] .creator-remove').disabled`),true);
  assert.deepEqual(await inspect(`Array.from(${get('creator-list')}.children,li=>li.dataset.clip)`),['102','101','104']);
  await inspect('holdSeries=false;heldSeries.splice(0).forEach(fn=>fn())');await idle();
  for(const [id,number] of [[102,1],[101,2],[104,3]])assert.equal(await inspect(`fixture.data['${folder}'].series['${id}'].number`),number);
  assert.equal(await inspect(`${badge(101)}.closest('div').querySelector('.series').textContent`),'#2','Gallery numbers follow the saved order');
  await moveCreator(102,'down');await idle();
  for(const [id,number] of [[101,1],[102,2],[104,3]])assert.equal(await inspect(`fixture.data['${folder}'].series['${id}'].number`),number);
  // A failed write and a lost response at each step can be retried after reload.
  await inspect("failSeriesId='102'");await moveCreator(102,'up');await idle();
  assert.match(await text('creator-status'),/Series save failed/);
  await inspect("failSeriesId=''");await click('creator-retry');await idle();
  assert.equal(await inspect(`fixture.data['${folder}'].series['102'].number`),1);
  await moveCreator(102,'down');await idle();
  for(const [lostId,lostNumber] of [['102',4],['101',2],['102',1]]){
    await inspect(`dropSeriesId='${lostId}';dropSeriesNumber=${lostNumber}`);await moveCreator(102,'up');
    await until(()=>inspect(`${get('creator-status')}.textContent.includes('timed out')`),'reorder response lost');await idle();
    assert.equal(await inspect(`${get('creator-finish')}.disabled`),true);
    await navigate();await click('creator-retry');await idle();
    for(const [id,number] of [[102,1],[101,2],[104,3]])assert.equal(await inspect(`fixture.data['${folder}'].series['${id}'].number`),number,'Retry finishes the intended swap');
    assert.equal(await inspect(`calls.some(row=>row.method==='POST'&&row.body?.id==='${lostId}'&&row.body?.number===${lostNumber})`),false,'An already committed reorder step is not repeated');
    await moveCreator(102,'down');await idle();
  }
  assert.deepEqual(await inspect(`fixture.data['${folder}'].queue.items`),queueBeforeCreator,'Reordering leaves the download and processing queue unchanged');
  if(await inspect(`${get('panel')}.hidden`))await click('launcher');await click('tab-creator');
  await screenshot('series-creator');
  await navigate('https://civitai.com/user/Neutral/videos?sort=Newest');
  assert.equal(await text('launcher-label'),'Series creator','Creator mode follows full gallery navigation in this tab');
  assert.match(await text('creator-summary'),/A quiet evening.*#4/);
  await inspect(`failSeries=true;document.querySelector('#card-102').href='/images/202';${badge(102,0)}.click()`);await idle();
  assert.match(await text('creator-status'),/Series save failed/);
  await inspect(`${badge(103,0)}.click()`);assert.equal(await inspect(`${get('creator-list')}.querySelectorAll('li').length`),5);
  assert.equal(await inspect(`fixture.data['${folder}'].series['103']`),undefined,'A failed append keeps later clicks pending');
  await inspect('failSeries=false;dropSeriesReply=true');await click('creator-retry');
  await until(()=>inspect(`${get('creator-status')}.textContent.includes('timed out')`),'reply lost after server committed');await idle();
  assert.equal(await inspect(`fixture.data['${folder}'].series['202'].number`),4);
  await click('creator-retry');await idle();
  assert.equal(await inspect(`fixture.data['${folder}'].series['202'].number`),4,'Retrying an uncertain response keeps its original number');
  assert.equal(await inspect(`fixture.data['${folder}'].series['103'].number`),5);
  // Navigating while a save is pending retains the click and safely replays it.
  await inspect(`holdSeries=true;document.querySelector('#card-101').href='/images/207';${badge(101,0)}.click()`);
  await until(()=>inspect('heldSeries.length===1'),'pending creator click before navigation');
  await navigate();await until(()=>inspect(`fixture.data['${folder}'].series['207']?.number===6`),'pending click restored');await idle();
  const seriesBeforeFinish=await inspect(`fixture.data['${folder}'].series`);
  const expectedFinishIds=Object.entries(seriesBeforeFinish).filter(([,label])=>label.name==='A quiet evening').sort((a,b)=>a[1].number-b[1].number).map(([id])=>id).filter(id=>id!=='103'&&!queueBeforeCreator.some(row=>row.id===id));
  await select('category','From app');
  await inspect('failQueue=true');await click('creator-finish');
  await until(()=>inspect(`${get('creator-status')}.textContent.includes('Queue save failed')`),'finished series queue failure');await idle();
  assert.match(await text('creator-status'),/Queue save failed/);
  assert.equal(await text('launcher-label'),'Series creator','A failed queue save keeps the series open');
  assert.equal(await inspect(`${get('creator-pick')}.value`),'A quiet evening');
  assert.equal(await inspect(`${get('creator-finish')}.disabled`),true);
  assert.deepEqual(await inspect(`fixture.data['${folder}'].queue.items`),queueBeforeCreator);
  await inspect('failQueue=false;holdQueue=true');await click('creator-retry');
  await until(()=>inspect('held.length===1'),'finished series queue write held');
  assert.equal(await inspect(`${get('creator-discard')}.disabled`),true);
  assert.equal(await inspect(`${get('creator-list')}.querySelector('.creator-remove').disabled`),true);
  assert.equal(await inspect(`${badge(101,0)}.disabled`),true);
  const finishedQueuePost=await inspect('calls.filter(row=>row.method==="POST"&&row.body?.action==="add").at(-1)');
  assert.deepEqual(finishedQueuePost.body.items.map(row=>row.id),expectedFinishIds,'Finish queues only eligible clips in series order');
  assert(finishedQueuePost.body.items.every(row=>row.category==='From app'));
  await inspect('dropQueueReply=true;holdQueue=false;held.splice(0).forEach(fn=>fn())');
  await until(()=>inspect(`${get('creator-status')}.textContent.includes('timed out')`),'finished series queue response lost');await idle();
  assert.deepEqual(await inspect(`fixture.data['${folder}'].queue.items.slice(0,${queueBeforeCreator.length})`),queueBeforeCreator,'Existing queue states are kept');
  assert.equal(await inspect(`fixture.data['${folder}'].queue.items.find(row=>row.id==='104').state`),'ready','An existing draft stays ready without being reprocessed');
  assert.equal(await inspect(`fixture.data['${folder}'].queue.items.some(row=>row.id==='103')`),false,'Completed clips are not queued again');
  await navigate();assert.match(await text('creator-status'),/timed out/,'An unfinished queue addition survives reload');
  await click('creator-retry');await creatorFinished();
  assert.equal(await text('launcher-label'),'Funscript');
  assert.equal(await inspect(`${get('creator-pick')}.value`),'','Finish switches to Create a new series');
  assert.equal(await inspect(`${get('creator-name')}.value`),'');
  assert.equal(await inspect(`${get('creator-name-label')}.hidden`),false);
  assert.equal(await inspect(`${get('creator-list')}.children.length`),0);
  assert.equal(await inspect(`${get('creator-start')}.hidden`),false);
  assert.equal(await inspect(`${get('creator-finish')}.hidden`),true);
  assert.equal(await inspect(`Array.from(${get('creator-pick')}.options).some(option=>option.value==='A quiet evening')`),true,'The completed series can still be selected');
  assert.deepEqual(await inspect(`fixture.data['${folder}'].series`),seriesBeforeFinish,'Finish keeps the saved series unchanged');
  assert.equal(await inspect('calls.filter(row=>row.method==="POST").length'),0,'Retry recognizes queue additions whose reply was lost');
  assert.deepEqual(await inspect(`fixture.data['${folder}'].queue.items.map(row=>row.id)`),[...queueBeforeCreator.map(row=>row.id),...expectedFinishIds]);
  await navigate();
  assert.equal(await text('launcher-label'),'Funscript');
  assert.equal(await inspect(`${get('creator-pick')}.value`),'','The new-series form stays reset after reload');
  assert.equal(await inspect(`${get('creator-name')}.value`),'');
  assert.equal(await inspect(`${get('creator-list')}.children.length`),0);
  // Saved series created with earlier scripts can be queued from the dropdown.
  await inspect(`fixture.data['${folder}'].series['901']={name:'Previously saved',number:2};fixture.data['${folder}'].series['902']={name:'Previously saved',number:1};fixture.data['${folder}'].series['903']={name:'Previously saved',number:3};fixture.data['${folder}'].ignored.push('903');fixture.data['${folder}'].series['904']={name:'Previously saved',number:4};fixture.data['${folder}'].set_aside['904']={id:'904'};fixture.data['${folder}'].series['905']={name:'Previously saved',number:5};fixture.data['${folder}'].items['905']=[{id:'d'.repeat(32),name:'Neutral_civitai_905.mp4',status:'pending',processing:true}]`);
  await click('refresh');await idle();await select('creator-pick','Previously saved');
  assert.equal(await inspect(`${get('creator-queue')}.hidden`),false);
  await inspect(`fixture.data['${folder}'].series['906']={name:'Previously saved',number:6};fixture.data['${folder}'].items['906']=[{id:'ignored-906',status:'ignored'}];omitFastIds=['906'];fixture.data['${folder}'].series['907']={name:'Previously saved',number:7};fixture.data['${folder}'].items['907']=[{id:'ignored-907',status:'ignored'},{id:'eligible-907',status:'pending',processed:false,name:'Neutral_civitai_907.mp4'}];fixture.data['${folder}'].series['908']={name:'Previously saved',number:8};fixture.data['${folder}'].items['908']=[{id:'ignored-908',status:'ignored'}]`);
  const beforeRejectedSeries=await inspect('calls.length');
  await click('creator-queue');await creatorFinished();
  const previousSeriesQueue=await inspect('calls.filter(row=>row.method==="POST"&&row.body?.action==="add").at(-1).body.items');
  assert.deepEqual(previousSeriesQueue.map(row=>row.id),['902','901','907'],'An ignored copy cannot block eligible series clips');
  assert.equal(previousSeriesQueue.find(row=>row.id==='907').clip,'eligible-907','Use an eligible duplicate instead of an ignored default');
  assert.equal(await inspect(`fixture.data['${folder}'].queue.items.some(row=>['906','908'].includes(row.id))`),false,'Review rejections stay outside the queue');
  assert.equal(await inspect(`calls.slice(${beforeRejectedSeries}).filter(row=>row.method==='GET'&&/\\/civitai\\/[a-f0-9]{32}$/.test(new URL(row.url).pathname)&&!new URL(row.url).searchParams.has('ids')).length`),1,'A missed ignored copy triggers one full status refresh');
  assert.equal(await inspect(`fixture.data['${folder}'].items['906'][0].status`),'ignored');
  assert.equal(await inspect(`fixture.data['${folder}'].items['907'][0].status`),'ignored');
  await inspect('omitFastIds=[]');
  assert.equal(await inspect(`fixture.data['${folder}'].queue.items.some(row=>row.id==='903')`),false,'Ignored series clips stay ignored');
  assert.equal(await inspect(`fixture.data['${folder}'].queue.items.some(row=>['904','905'].includes(row.id))`),false,'Set-aside and actively processing clips are kept');
  const beforeDuplicateQueue=await inspect('calls.filter(row=>row.method==="POST").length');
  await select('creator-pick','Previously saved');await click('creator-queue');await creatorFinished();
  assert.equal(await inspect('calls.filter(row=>row.method==="POST").length'),beforeDuplicateQueue,'Queueing the same saved series twice creates no duplicates');
  await inspect(`${badge(104,0)}.click()`);assert.equal(await text('selected-count'),String(Number(selectionBeforeCreator)+1),'Finish restores normal + selection');
  await inspect(`${badge(104,0)}.click()`);
  await select('creator-pick','A quiet evening');await click('creator-start');
  await inspect(`document.querySelector('#card-104').href='/images/208';${badge(104,0)}.click()`);await idle();
  assert.equal(await inspect(`fixture.data['${folder}'].series['208'].number`),7,'Continue an existing series after its last number');
  const beforeCreatorScopeChange=await inspect('calls.filter(row=>row.method==="POST").length');
  await inspect(`followFolder='${second}';document.querySelector('#card-104').href='/images/209';${badge(104,0)}.click()`);await idle();
  assert.match(await text('creator-status'),/active library changed/);
  assert.equal(await inspect('calls.filter(row=>row.method==="POST").length'),beforeCreatorScopeChange,'Creator checks the active library before every append');
  await switchFolder(second);assert.equal(await text('launcher-label'),'Funscript','Creator mode stays scoped to its original library');
  await switchFolder(folder);assert.equal(await text('launcher-label'),'Series creator');
  await click('creator-retry');await idle();assert.equal(await inspect(`fixture.data['${folder}'].series['209'].number`),8);
  await click('creator-finish');await creatorFinished();
  await inspect(`document.querySelector('#card-101').title='A quiet evening';document.querySelector('#card-104').href='/images/104'`);
  await click('creator-start');await inspect(`${badge(101,0)}.click()`);await idle();
  assert.deepEqual(await inspect(`fixture.data['${folder}'].series['101']`),{name:'A quiet evening (2)',number:1},'A new series with the same first title gets a distinct name');
  await click('creator-finish');await creatorFinished();
  // Existing deployments can use creator mode before the app can be restarted.
  await inspect(`delete fixture.data['${folder}'].series_append;document.querySelector('#card-101').href='/images/301';document.querySelector('#card-104').href='/images/302'`);
  await click('refresh');await idle();await select('creator-pick','');
  await inspect(`${get('creator-name')}.value='Compatible creator'`);await click('creator-start');
  await inspect(`dropSeriesReply=true;${badge(101,0)}.click();${badge(104,0)}.click()`);
  await until(()=>inspect(`${get('creator-status')}.textContent.includes('timed out')`),'legacy save response lost');await idle();
  assert.equal(await inspect(`fixture.data['${folder}'].series['301'].number`),1);
  await click('creator-retry');await idle();
  assert.equal(await inspect(`fixture.data['${folder}'].series['301'].number`),1);
  assert.equal(await inspect(`fixture.data['${folder}'].series['302'].number`),2,'Existing series-label APIs append in click order too');
  assert.equal(await inspect(`calls.filter(row=>row.method==='POST'&&row.body?.id==='301').length`),1,'Legacy retry recognizes a previously committed addition');
  // Undo queued clicks and a click whose save is already in flight.
  const seriesQueueBeforeRemoval=await inspect(`fixture.data['${folder}'].queue.items`);
  await inspect(`holdSeries=true;document.querySelector('#card-102').href='/images/303';document.querySelector('#card-103').href='/images/304';${badge(102,0)}.click();${badge(103,0)}.click()`);
  await until(()=>inspect('heldSeries.length===1'),'creator addition held for undo');
  await removeCreator(304);await removeCreator(303);
  await inspect('holdSeries=false;heldSeries.splice(0).forEach(fn=>fn())');await idle();
  assert.equal(await inspect(`fixture.data['${folder}'].series['303']`),undefined,'Undo an in-flight addition after it completes');
  assert.equal(await inspect(`fixture.data['${folder}'].series['304']`),undefined,'Cancel a waiting addition');
  assert.equal(await inspect(`calls.filter(row=>row.method==='POST'&&row.body?.id==='304').length`),0,'A cancelled waiting clip never reaches the app');
  assert.equal(await inspect(`${get('creator-finish')}.disabled`),false);
  await inspect(`${badge(102,0)}.click();${badge(103,0)}.click()`);await idle();
  assert.equal(await inspect(`fixture.data['${folder}'].series['303'].number`),3);assert.equal(await inspect(`fixture.data['${folder}'].series['304'].number`),4);
  await moveCreator(303,'up');await idle();
  assert.equal(await inspect(`fixture.data['${folder}'].series['303'].number`),2);
  assert.equal(await inspect(`fixture.data['${folder}'].series['302'].number`),3);
  assert.equal(await inspect(`fixture.data['${folder}'].series['304'].number`),4,'Legacy APIs leave clips after the swap in place');
  await moveCreator(303,'down');await idle();
  // A failed removal stays retryable; a lost renumber reply cannot shift twice.
  await inspect(`failSeriesId='303'`);await removeCreator(303);await idle();
  assert.match(await text('creator-status'),/Series save failed/);assert.equal(await inspect(`${get('creator-finish')}.disabled`),true);
  assert.equal(await inspect(`fixture.data['${folder}'].series['303'].number`),3);
  await inspect(`failSeriesId='';dropSeriesId='304'`);await click('creator-retry');
  await until(()=>inspect(`${get('creator-status')}.textContent.includes('timed out')`),'renumber response lost');await idle();
  assert.equal(await inspect(`fixture.data['${folder}'].series['303']`),undefined);
  assert.equal(await inspect(`fixture.data['${folder}'].series['304'].number`),3);
  await navigate();assert.match(await text('creator-status'),/timed out/,'The removal plan survives a reload');
  await click('creator-retry');await idle();
  assert.equal(await inspect(`fixture.data['${folder}'].series['304'].number`),3,'Retry preserves the completed renumber');
  assert.equal(await inspect(`calls.filter(row=>row.method==='POST'&&row.body?.id==='304').length`),0,'Completed renumber needs no replay after reload');
  await removeCreator(301);await idle();
  assert.equal(await inspect(`fixture.data['${folder}'].series['302'].number`),1,'Removing the first clip closes the gap');
  assert.equal(await inspect(`fixture.data['${folder}'].series['304'].number`),2);
  await removeCreator(304);await idle();assert.match(await text('creator-summary'),/next clip #2/);
  await removeCreator(302);await idle();assert.match(await text('creator-summary'),/next clip #1/);
  assert.deepEqual(await inspect(`fixture.data['${folder}'].queue.items`),seriesQueueBeforeRemoval,'Series removal leaves the download/processing queue unchanged');
  assert.equal(await inspect(`${get('creator-list')}.querySelectorAll('li').length`),0);
  await click('creator-finish');await creatorFinished();
  await inspect(`fixture.data['${folder}'].series_append=true;document.querySelector('#card-101').href='/images/101';document.querySelector('#card-104').href='/images/104'`);
  await click('refresh');await idle();await click('tab-clip');
  // The original selection was queued by Finish; use an eligible clip for polling checks.
  await click('clear');await idle();
  await inspect(`document.querySelector('#card-104').href='/images/601';${badge(104,0)}.click();document.querySelector('#card-104').href='/images/104'`);
  // Polling and tab focus do not reconnect visibly or block connected controls.
  await inspect('clockOffset+=6000;holdContext=true;pollTick()');await until(()=>inspect('heldContext.length===1'),'background context held');
  assert.equal(await text('connect'),'Connect');assert.equal(await inspect(`${get('connect')}.disabled`),false);
  for(const id of ['enqueue','category','new-category','add-category','series-enabled'])assert.equal(await inspect(`${get(id)}.disabled`),false,'Background discovery keeps '+id+' usable');
  const callsDuringPoll=await inspect('calls.length');await inspect('window.dispatchEvent(new Event("focus"));pollTick()');
  assert.equal(await inspect('calls.length'),callsDuringPoll,'Duplicate refresh triggers share the active poll');
  await inspect('holdContext=false;heldContext.splice(0).forEach(fn=>fn())');await settled();
  const callsAfterPoll=await inspect('calls.length');await inspect('window.dispatchEvent(new Event("focus"));window.dispatchEvent(new Event("focus"))');
  assert.equal(await inspect('calls.length'),callsAfterPoll,'Repeated focus events within five seconds are throttled');
  await inspect('clockOffset+=6000;holdLibrary=true;snapshotHeldLibrary=true;pollTick()');await until(()=>inspect('heldLibrary.length===1'),'background catalogue held');
  assert.equal(await text('connect'),'Connect');assert.equal(await inspect(`${get('enqueue')}.disabled`),false);
  await inspect(`${get('new-category')}.value='Saved during poll'`);await click('add-category');await idle();
  assert(await inspect(`[...${get('category')}.options].some(option=>option.value==='Saved during poll')`),'A save can complete during a background scan');
  await inspect('holdLibrary=false;snapshotHeldLibrary=false;heldLibrary.splice(0).forEach(fn=>fn())');await settled();
  assert(await inspect(`[...${get('category')}.options].some(option=>option.value==='Saved during poll')`),'An older background response cannot undo the saved category');
  await inspect('clockOffset+=6000;holdContext=true;pollTick()');await until(()=>inspect('heldContext.length===1'),'obsolete background context held');
  await click('clear');await idle();
  await inspect(`{const card=document.querySelector('#card-102'),href=card.href;card.href='/images/601';${badge(102,0)}.click();card.href=href;}`);
  await inspect(`holdContext=false;followFolder='${second}';heldContext.splice(0).forEach(fn=>fn())`);await settled();
  assert.equal(new URL(await inspect(`${get('open-library')}.href`)).searchParams.get('folder'),folder,'An action invalidates the earlier background context');
  assert.equal(await text('selected-count'),'1');await inspect(`followFolder='${folder}'`);
  await inspect('holdLibrary=true');await click('refresh');await until(()=>inspect('heldLibrary.length===1'),'Docker catalogue held');
  await inspect(`${badge(101,0)}.click()`);assert.equal(await text('selected-count'),'2','Docker refresh does not block +');
  await inspect('holdLibrary=false;heldLibrary.splice(0).forEach(fn=>fn())');await idle();await inspect(`${badge(101,0)}.click()`);
  const postsBeforeAppChange=await inspect('calls.filter(row=>row.method==="POST").length');await inspect(`followFolder='${second}'`);await click('enqueue');await idle();
  assert.match(await text('connect-result'),/active library changed/);assert.equal(await inspect('calls.filter(row=>row.method==="POST").length'),postsBeforeAppChange);
  await switchFolder(second);assert.equal(await text('selected-count'),'0');await switchFolder(folder);assert.equal(await text('selected-count'),'1');
  await inspect('unavailableLibrary=true');await click('refresh');await idle();assert.match(await text('connect-result'),/Choose a library in Motion Workspace/);assert.equal(await inspect(`${get('enqueue')}.disabled`),true);
  await inspect('unavailableLibrary=false');await click('refresh');await idle();assert.equal(await text('selected-count'),'1');
  await click('collapse');await navigate();assert.equal(await text('selected-count'),'1');assert.equal(await inspect(`${get('panel')}.hidden`),true);
  assert.equal(await inspect('calls.some(row=>row.url.endsWith("/civitai-node"))'),false,'Docker connection works without a ComfyUI tab');assert.deepEqual(errors,[]);
  await inspect('missingCompanion=true;sessionStorage.setItem("missing-companion","true")');await click('refresh');await idle();
  assert.match(await text('connection-status'),/Docker app address/);assert.doesNotMatch(await text('connection-status'),/ComfyUI/);
  assert.equal(await inspect('calls.some(row=>row.url.endsWith("/civitai-node"))'),false,'A known Docker app cannot fall back to a ComfyUI node');
  assert.equal(await inspect(`${get('enqueue')}.disabled`),true);assert.equal(await text('selected-count'),'1');
  await navigate();assert.match(await text('connection-status'),/Docker app address/);
  assert.equal(await inspect('calls.some(row=>row.url.endsWith("/civitai-node"))'),false,'Docker identity survives reloading');
  await inspect('missingCompanion=false;sessionStorage.removeItem("missing-companion")');await click('refresh');await idle();
  assert.match(await text('connection-status'),/Motion Workspace/);assert.equal(await text('selected-count'),'1');
  // Bulk selections skip known and previously unindexed review rejections.
  await inspect(`fixture.data['${folder}'].items['909']=[{id:'ignored-909',status:'ignored'}];fixture.data['${folder}'].queue.items.push({id:'909',clip:'ignored-909',key:'key-909',state:'skipped',category:'',name:'Neutral_civitai_909.mp4'});fixture.data['${folder}'].items['911']=[{id:'ignored-911',status:'ignored'}];omitFastIds=['911']`);
  await click('clear');await idle();
  await inspect(`{const card=document.querySelector('#card-104');for(const id of ['909','910','911']){card.href='/images/'+id;${badge(104,0)}.click();}card.href='/images/104';}`);
  await click('refresh');await idle();
  const beforeBulkIgnored=await inspect('calls.length');
  await click('enqueue');await idle();
  assert.match(await text('status'),/1 clip\(s\).*Skipped 2 ignored or set-aside/);
  assert.equal(await text('selected-count'),'2','Skipped review choices remain selected');
  assert.equal(await inspect(`fixture.data['${folder}'].queue.items.some(row=>row.id==='910')`),true);
  assert.equal(await inspect(`fixture.data['${folder}'].queue.items.some(row=>row.id==='911')`),false);
  assert.equal(await inspect(`fixture.data['${folder}'].queue.items.find(row=>row.id==='909').state`),'skipped','An ignored queue entry keeps its review state');
  const bulkQueueWrites=await inspect(`calls.slice(${beforeBulkIgnored}).filter(row=>row.method==='POST'&&row.body?.action==='add').map(row=>row.body.items.map(item=>item.id))`);
  assert.deepEqual(bulkQueueWrites,[['910','911'],['910']],'An unindexed rejection causes one filtered retry, not a failed whole selection');
  assert.equal(await inspect(`fixture.data['${folder}'].items['909'][0].status`),'ignored');
  assert.equal(await inspect(`fixture.data['${folder}'].items['911'][0].status`),'ignored');
  assert.equal(await inspect(`calls.slice(${beforeBulkIgnored}).some(row=>row.method==='POST'&&row.body?.action!=='add')`),false,'Never restore ignored decisions while queueing');
  // Older settings have no saved connection kind. An empty legacy bridge is not a ComfyUI setup.
  await inspect(`{const key='gm:s3f-companion:settings:v2',settings=JSON.parse(localStorage.getItem(key));delete settings.kind;localStorage.setItem(key,JSON.stringify(settings));sessionStorage.setItem('missing-companion','true');sessionStorage.setItem('legacy-offline','true');}`);
  await navigate();
  assert.match(await text('connection-status'),/Docker app address/);assert.doesNotMatch(await text('connection-status'),/Refresh the ComfyUI/);
  assert.equal(await inspect(`${get('enqueue')}.disabled`),true);
  assert.deepEqual(errors,[]);
  // Profile navigation works without a clip selection or an app connection.
  const shortcut='document.querySelector("[data-s3f-profile-videos]")';
  await navigate('https://civitai.red/user/test4fun321');
  assert.equal(await inspect(`${shortcut}.href`),'https://civitai.red/user/test4fun321/videos?sort=Newest');
  assert.equal(await inspect(`${shortcut}.previousElementSibling.id`),'profile-images');
  assert.equal(await inspect(`${shortcut}.textContent`),'Videos');assert.equal(await inspect(`${shortcut}.getAttribute('aria-selected')`),'false');
  assert.equal(await inspect('calls.length'),0,'Profile links do not need the app');
  await navigate('https://civitai.red/user/test4fun321/images?sort=Newest');
  assert.equal(await inspect(`${shortcut}.href`),'https://civitai.red/user/test4fun321/videos?sort=Newest');
  assert.equal(await inspect(`document.getElementById('profile-images').href`),'https://civitai.red/user/test4fun321/images?sort=Newest');
  await screenshot('profile-videos');
  await inspect(`{const link=document.createElement('a');link.id='native-videos';link.href='/user/test4fun321/videos';link.textContent='Native videos';document.getElementById('profile-nav').append(link);}`);
  await until(()=>inspect(`!${shortcut}`),'keep native Videos navigation');assert.equal(await inspect('document.getElementById("native-videos").textContent'),'Native videos');
  await inspect(`document.getElementById('profile-nav').replaceChildren();setTimeout(()=>renderProfileNav('test4fun321'),100)`);
  await until(()=>inspect(`!!${shortcut}`),'profile links loaded later');
  await inspect(`window.dispatchEvent(new PopStateEvent('popstate'));window.dispatchEvent(new PopStateEvent('popstate'))`);await pause(250);
  assert.equal(await inspect('document.querySelectorAll("[data-s3f-profile-videos]").length'),1,'Repeated scans do not duplicate the link');
  await inspect(`history.pushState({},'', '/user/Another%20Creator/images?sort=Oldest');renderProfileNav('Another Creator')`);
  await until(()=>inspect(`${shortcut}?.href==='https://civitai.red/user/Another%20Creator/videos?sort=Oldest'`),'profile changes without reloading');
  await inspect(`history.pushState({},'', '/user/Another%20Creator/videos');window.dispatchEvent(new PopStateEvent('popstate'))`);
  await until(()=>inspect(`${shortcut}?.getAttribute('aria-current')==='page'`),'active video gallery');
  await inspect(`history.pushState({},'', '/videos');window.dispatchEvent(new PopStateEvent('popstate'))`);
  await until(()=>inspect(`!${shortcut}`),'remove shortcut outside user profiles');
  assert.equal(await inspect('calls.length'),0);assert.deepEqual(errors,[]);
  console.log('PASS: gallery series creator, click order, retries and navigation, profile Videos shortcuts, quiet polling, Docker discovery, guarded writes, selections, audio and series.');
}finally{
  ws?.close();
  if(chrome.exitCode===null&&chrome.signalCode===null){const exited=new Promise(resolve=>chrome.once('exit',resolve));chrome.kill('SIGTERM');await exited;}
  fs.rmSync(temp,{recursive:true,force:true});
}
