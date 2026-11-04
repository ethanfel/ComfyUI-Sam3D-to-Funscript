// Real category UI with neutral library/transcript fixtures.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import http from 'node:http';
import {spawn,spawnSync} from 'node:child_process';

const root=path.resolve('.'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'s3f-category-browser-')),folder='f'.repeat(32),calls=[];
const entries=[{clip:'a'.repeat(32),name:'Walk/scene_with_a_long_filename_civitai_123456789_original_hello.mp4',tags:['walking','outdoors'],categories:[],folder_category:'Walk',ignored:false,speech_state:'speech',transcript:'Hello there.',word_count:2},
    {clip:'b'.repeat(32),name:'quiet.mp4',tags:['indoors'],categories:[],folder_category:'',ignored:false,speech_state:'no_audio',transcript:'',word_count:0},
    {clip:'c'.repeat(32),name:'Walk/new.mp4',tags:['walking','outdoors'],categories:[],folder_category:'Walk',ignored:false,speech_state:'missing',transcript:'',word_count:0}];
entries[0].duration_seconds=75;entries[1].duration_seconds=20;entries[2].duration_seconds=null;
for(const entry of entries)entry.memberships=entry.folder_category?[entry.folder_category]:[];
const data={categories:[],entries,existing_paths:['Walk','Empty'],speech_settings:{speech_model:'large-v3',speech_language:'',speech_detection:'detailed'},translation_supported:true,speech_translation:{enabled:false,language:'en'},job:{stage:'idle',items:[]}};
data.inheritance_supported=true;data.shared_rule={id:'library',scope:'library',path:'',revision:0,enabled:true,rule:{tags_any:[],tags_all:[],tags_none:[],speech_any:[],speech_all:[],speech_none:[],combine:'all',speech_state:'any',min_probability:0}};
data.tag_profiles={Walk:{clips:2,tagged:2,outside_tagged:1,total_tags:2,recommended:['outdoors','walking'],tags:['outdoors','walking'].map(name=>({name,count:2,share:1,outside_share:0,outside_count:0,recommended:true}))}};
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let holdStatus=false,holdTag=null,failTags=false,translatedFixture=false,ambiguousFixture=false,specificityFixture=false;const held=[];
const mediaPath=path.join(temp,'neutral.mp4');
const encoded=spawnSync('ffmpeg',['-v','error','-f','lavfi','-i','color=c=0x35675c:size=480x270:rate=10','-t','8','-c:v','libx264','-pix_fmt','yuv420p','-movflags','+faststart',mediaPath]);
assert.equal(encoded.status,0,encoded.stderr.toString());const media=fs.readFileSync(mediaPath);let mediaRequests=0;

const server=http.createServer(async(req,res)=>{
    const url=new URL(req.url,'http://localhost'),send=(body,type='application/json')=>{res.setHeader('Content-Type',type);res.end(typeof body==='string'?body:JSON.stringify(body));};
    if(url.pathname.endsWith('/review.html'))return send(`<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/assets/folder.css"><link rel="stylesheet" href="/assets/category-manager.css"></head><body><section id="categories-panel"></section><script type="module">import {categoryManager} from '/assets/category-manager.mjs';window.changed=0;window.api=categoryManager(document.getElementById('categories-panel'),{folder:'${folder}',changed:async()=>window.changed++,openClip:async clip=>window.opened=clip});await api.activate();window.ready=true;</script></body></html>`,'text/html');
    if(url.pathname.startsWith('/assets/'))return send(fs.readFileSync(path.join(root,'assets',path.basename(url.pathname)),'utf8'),url.pathname.endsWith('.css')?'text/css':'text/javascript');
    if(url.pathname.includes('/thumbnail/'))return send('<svg xmlns="http://www.w3.org/2000/svg" width="480" height="270"><rect width="480" height="270" fill="#35675c"/><text x="140" y="140" fill="white" font-size="24">Preview fixture</text></svg>','image/svg+xml');
    if(url.pathname.includes('/local/')){
        mediaRequests++;const range=/bytes=(\d+)-(\d*)/.exec(req.headers.range||''),start=range?Number(range[1]):0,end=range&&range[2]?Math.min(Number(range[2]),media.length-1):media.length-1;
        res.writeHead(range?206:200,{'Content-Type':'video/mp4','Accept-Ranges':'bytes','Content-Length':end-start+1,...(range?{'Content-Range':`bytes ${start}-${end}/${media.length}`}:{})});return res.end(media.subarray(start,end+1));
    }
    let body='';for await(const chunk of req)body+=chunk;body=JSON.parse(body||'{}');const action=url.pathname.split('/').at(-1);calls.push({action,body});
    if(action==='status')return send(structuredClone(data));
    if(action==='rules'){const snapshot=structuredClone({categories:data.categories,shared_rule:data.shared_rule,inheritance_supported:true,job:data.job,tag_job:data.tag_job});if(holdStatus)await new Promise(resolve=>held.push(resolve));return send(snapshot);}
    if(action==='speech_status')return send({job:data.job});
    if(action==='tag_scores'){data.tag_job={kind:'tags',stage:'running',completed:0,total:1,skipped:0,errors:[]};return send({tag_job:data.tag_job});}
    if(action==='tag_search'){
        if(body.query==='delayed')await new Promise(resolve=>holdTag=resolve);
        if(failTags){res.statusCode=503;return send('Temporary offline');}
        return send({tags:body.query==='empty'?[]:[{id:'44',name:body.query==='delayed'?'stale tag':'Wood_floor'},{id:'45',name:'<b>literal tag</b>'}]});
    }
    if(action==='learn'){
        const existing=data.categories.find(c=>c.path==='Walk');
        const excluded=body.exclude_path==='Walk'||body.exclude_paths?.includes('Walk')||existing&&body.exclude_id===existing.id;
        if(!existing&&!excluded)data.categories.push({id:'walk',path:'Walk',revision:2,enabled:true,rule:{tags_any:['outdoors','walking'],tags_all:[],tags_none:[],speech_any:[],speech_all:[],speech_none:[],combine:'all',speech_state:'any',min_probability:0}});
        return send({created:existing||excluded?0:1,learned:existing||excluded?0:1});
    }
    if(action==='save'&&body.scope==='library'){data.shared_rule={...data.shared_rule,...body,revision:data.shared_rule.revision+1};return send(data.shared_rule);}
    if(action==='save'){const category={...body,id:body.id||String(data.categories.length+1),revision:(body.revision||0)+1};const existing=data.categories.find(c=>c.id===category.id);existing?Object.assign(existing,category):data.categories.push(category);return send(category);}
    if(action==='duplicate'){
        const known=new Map((body.category_paths||[]).map(path=>[path,{path,rule:structuredClone(data.shared_rule.rule),enabled:false,inherit:true}]));for(const category of data.categories)known.set(category.path,category);
        const source=data.categories.find(c=>c.path===body.source_path),children=[...known.values()].filter(c=>c.path.startsWith(body.source_path+'/'));
        const originals=[...(body.mode==='children'?[]:[{...source,path:body.source_path,rule:body.rule,enabled:body.enabled,inherit:body.inherit}]),...(body.mode==='category'?[]:children)];
        const base=body.mode==='children'?body.target_parent:body.target_parent+'/'+body.source_path.split('/').at(-1);
        const candidates=originals.map((c,index)=>({...structuredClone(c),path:base+c.path.slice(body.source_path.length),id:'copy-'+data.categories.length+'-'+index,revision:1}));
        const created=candidates.filter(c=>!known.has(c.path)),skipped=candidates.filter(c=>known.has(c.path)).map(c=>c.path);
        data.categories.push(...created);return send({created,skipped});
    }
    if(action==='preview')return send({items:entries.filter(e=>body.clip_ids.includes(e.clip)).map(e=>({clip:e.clip,token:'current',ambiguous:ambiguousFixture,speech_state:e.speech_state,matches:e===entries[0]?data.categories.map((c,index)=>({recommended:!ambiguousFixture&&index===0,id:c.id,path:c.path,assigned:e.categories.includes(c.path),rank_score:1.25,evidence:{tags:['walking'],phrases:['hello'],speech_state:null,ranking:{tags:.5,words:.75,speech_state:0,...(specificityFixture?{tiebreak:'rarer_tags'}:{})},...(specificityFixture?{tag_support:[{name:'walking',score:5,library_count:2,library_total:30}]}:{}),...(translatedFixture?{translated_phrases:['hello'],translation_language:'en'}:{})}})):[]}))});
    if(action==='apply'){for(const item of body.items)entries.find(e=>e.clip===item.clip).categories=body.items[0].categories.map(id=>data.categories.find(c=>c.id===id).path);return send({applied:body.items.map(i=>i.clip),conflicts:[]});}
    if(action==='transcribe'){data.speech_settings={...body.settings};data.speech_translation={...body.translation};data.job={stage:'queued',progress:'Waiting in ComfyUI queue.',items:entries.filter(e=>body.clip_ids.includes(e.clip)).map(e=>({clip:e.clip,name:e.name,state:e.speech_state==='missing'?'waiting':'skipped'}))};return send({job:data.job});}
    if(action==='stop'){data.job.stage='stopped';return send({job:data.job});}
    if(action==='retry'){data.job.stage='queued';return send({job:data.job});}
    if(action==='transcript')return send({timing:{lines:[{id:'line1',text:translatedFixture?'Bonjour.':'Hello there.',start_ms:100,end_ms:900,words:[{text:translatedFixture?'Bonjour':'Hello',start_ms:100,probability:.95}]}],...(translatedFixture?{translation:{language:'en',lines:[{id:'line1',text:'Hello there.'}]}}:{})}});
    res.statusCode=404;send('Unknown test route');
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const base=`http://127.0.0.1:${server.address().port}`;
const profile=path.join(temp,'chrome'),chrome=spawn('/opt/google/chrome/chrome',['--headless','--no-sandbox','--disable-gpu','--disable-dev-shm-usage','--no-first-run','--remote-debugging-port=0',`--user-data-dir=${profile}`,'about:blank'],{stdio:'ignore'});
async function until(fn,label){for(let n=0;n<200;n++){if(await fn())return;await pause(50);}throw Error('Timeout: '+label);}
let ws,port;const errors=[];
try{
    await until(()=>{try{port=fs.readFileSync(path.join(profile,'DevToolsActivePort'),'utf8').split('\n')[0];return port;}catch{return false;}},'Chrome');
    const target=(await(await fetch(`http://127.0.0.1:${port}/json`)).json()).find(t=>t.type==='page');
    ws=new WebSocket(target.webSocketDebuggerUrl);await new Promise(resolve=>ws.addEventListener('open',resolve,{once:true}));let sequence=0;const pending=new Map();
    ws.addEventListener('message',event=>{const value=JSON.parse(event.data);if(value.id){pending.get(value.id)(value);pending.delete(value.id);}else if(value.method==='Runtime.exceptionThrown')errors.push(value.params.exceptionDetails);});
    const call=(method,params={})=>new Promise((resolve,reject)=>{const id=++sequence;pending.set(id,m=>m.error?reject(Error(JSON.stringify(m.error))):resolve(m.result));ws.send(JSON.stringify({id,method,params}));});
    const inspect=async expression=>{const result=await call('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true,userGesture:true});if(result.exceptionDetails)throw Error(JSON.stringify(result.exceptionDetails));return result.result.value;};
    const click=id=>inspect(`document.getElementById('cm-${id}').click()`),input=(id,value)=>inspect(`document.getElementById('cm-${id}').value=${JSON.stringify(value)};document.getElementById('cm-${id}').dispatchEvent(new Event('input'))`);
    const idle=()=>until(()=>inspect(`!document.getElementById('cm-refresh').disabled`),'UI ready');
    await call('Runtime.enable');await call('Page.enable');await call('Emulation.setDeviceMetricsOverride',{width:1600,height:1100,deviceScaleFactor:1,mobile:false});
    await call('Page.navigate',{url:base+'/sam3d_funscript/assets/review.html'});await until(()=>inspect('window.ready'),'UI');
    assert.equal(await inspect(`document.querySelectorAll('#cm-clips tr').length`),3);
    assert.equal(await inspect(`document.getElementById('cm-speech-counts').textContent`),'2 / 3 saved');
    assert.deepEqual(await inspect(`[...document.querySelectorAll('#cm-categories button')].map(b=>b.firstChild.textContent)`),['Whole library · shared rules','Empty','Walk'],'Physical categories appear before any rules are saved or learned');
    const choose=path=>inspect(`[...document.querySelectorAll('#cm-categories button')].find(b=>b.firstChild.textContent===${JSON.stringify(path)}).click()`);
    await choose('Walk');assert.equal(await inspect(`document.getElementById('cm-tags_any').value`),'','Opening an unmanaged category starts its own empty rule');
    assert.match(await inspect(`document.getElementById('cm-unsaved').textContent`),/No rules yet/);
    assert.equal(calls.some(c=>c.action==='save'||c.action==='learn'),false,'Browsing categories does not create or change rules');
    await click('new');await input('path','Dialogue/Greetings');await input('tags_any','walking');await input('speech_any','hello');await input('min_duration','60');await input('max_duration','120');
    await click('save');await idle();assert.equal(data.categories[0].path,'Dialogue/Greetings');
    assert.equal(data.categories[0].rule.min_duration,60);assert.equal(data.categories[0].rule.max_duration,120);
    assert.equal(data.categories[0].rule.speech_any[0],'hello');assert.equal(await inspect('window.changed'),0,'Saving rules does not refresh the outer workspace');
    await click('preview');await idle();assert.match(await inspect(`document.getElementById('cm-clips').textContent`),/Words: hello/);
    specificityFixture=true;await click('preview');await idle();
    assert.match(await inspect(`document.getElementById('cm-clips').textContent`),/rarer tags break the tie/);
    assert.match(await inspect(`document.getElementById('cm-clips').textContent`),/2\/30 tagged clips/);specificityFixture=false;
    assert.match(await inspect(`document.querySelector('.cm-rank').textContent`),/^Word match · priority · Support/);
    assert.equal(entries[0].categories.length,0,'Preview is read only');
    assert.equal(await inspect(`document.getElementById('cm-combine')===null`),true,'No option can bypass requested words');
    assert.equal(data.categories[0].rule.combine,'all');
    assert.equal(mediaRequests,0,'Inline videos do not download before Watch');
    await inspect(`document.querySelector('#cm-clips .cm-watch').click()`);
    await until(()=>inspect(`document.querySelector('#cm-clips video')?.readyState>=2`),'inline video ready');
    assert.equal(await inspect(`window.opened===undefined`),true,'Watching stays on the Categories tab');
    await inspect(`window.previewPlayer=document.querySelector('#cm-clips video');document.querySelector('.cm-match details').open=true;previewPlayer.pause();previewPlayer.currentTime=2;document.querySelector('#cm-clips td:last-child input').click()`);
    assert.equal(await inspect(`document.querySelector('#cm-clips video')===previewPlayer`),true,'Choosing keeps the same media node');
    assert.equal(await inspect('previewPlayer.currentTime'),2,'Choosing keeps the playhead');
    assert.equal(await inspect(`document.querySelector('.cm-match details').open`),true,'Choosing keeps evidence expanded');
    assert.match(await inspect(`document.querySelector('.cm-rank').textContent`),/tags 0.50 \+ words 0.75/);
    await inspect(`document.querySelector('#cm-clips td:last-child input').click();previewPlayer.play()`);
    await inspect(`document.querySelectorAll('#cm-clips .cm-watch')[1].click()`);
    await until(()=>inspect(`document.querySelectorAll('#cm-clips video').length===2&&!document.querySelectorAll('#cm-clips video')[1].paused`),'second video playing');
    assert.equal(await inspect('previewPlayer.paused'),true,'Playing another clip pauses the first');
    await inspect(`window.filteredPlayer=document.querySelectorAll('#cm-clips video')[1]`);
    await input('clip-search','hello');
    assert.equal(await inspect(`filteredPlayer.paused&&!filteredPlayer.hasAttribute('src')`),true,'Filtering a playing row out unloads it');
    await input('clip-search','');
    await inspect(`document.querySelector('#cm-clips .cm-stop-preview').click()`);
    assert.equal(await inspect(`previewPlayer.paused&&!previewPlayer.hasAttribute('src')`),true,'Close preview releases media');

    await inspect(`document.querySelector('#cm-clips td:last-child input').click()`);
    assert.equal(await inspect(`document.getElementById('cm-apply').disabled`),true,'Unchecked suggestions are not applied');
    await inspect(`document.querySelector('#cm-clips td:last-child input').click()`);await click('apply');await idle();
    assert.deepEqual(entries[0].categories,['Dialogue/Greetings']);
    await input('speech_all','good morning');
    await inspect(`window.savedRow=document.querySelector('#cm-clips tr');savedRow.querySelector('details').open=true;savedRow.querySelector('input').click()`);
    const before=calls.filter(c=>c.action==='rules').length;
    await until(()=>calls.filter(c=>c.action==='rules').length>before,'background refresh');await pause(150);
    assert.equal(await inspect(`document.getElementById('cm-speech_all').value`),'good morning','Polling preserves dirty rules');
    assert.equal(await inspect(`document.querySelector('#cm-clips tr')===savedRow`),true,'Polling preserves row identity');
    assert.equal(await inspect(`savedRow.querySelector('details').open`),true);
    assert.equal(await inspect(`savedRow.querySelector('input').checked`),true);
    await click('reset');await idle();await input('scope','filtered');
    assert.equal(await inspect(`document.getElementById('cm-speech-device').value`),'cuda');
    assert.equal(await inspect(`document.getElementById('cm-speech-batch').value`),'4');
    await input('speech-batch','8');await input('speech-device','cpu');await click('refresh');await idle();
    assert.equal(await inspect(`document.getElementById('cm-speech-device').value`),'cpu','Refresh keeps the unsaved device choice');
    assert.equal(await inspect(`document.getElementById('cm-translation-language').disabled`),true);
    await click('auto-translate');await input('translation-language','fr');await click('refresh');await idle();
    assert.equal(await inspect(`document.getElementById('cm-auto-translate').checked`),true,'Refresh keeps the unsaved translation choice');
    assert.equal(await inspect(`document.getElementById('cm-translation-language').value`),'fr');
    await input('translation-language','en');
    assert.equal(await inspect(`document.getElementById('cm-extract').textContent`),'Prepare speech + translations');
    await click('extract');await idle();assert.equal(calls.findLast(c=>c.action==='transcribe').body.settings.speech_device,'cpu');assert.deepEqual(data.job.items.map(i=>i.state),['skipped','skipped','waiting']);
    assert.deepEqual(calls.findLast(c=>c.action==='transcribe').body.translation,{enabled:true,language:'en'});
    assert.equal(await inspect(`document.getElementById('cm-auto-translate').disabled`),true,'Translation settings cannot change during preparation');
    assert.equal(calls.findLast(c=>c.action==='transcribe').body.settings.speech_batch_size,8);
    assert.equal(calls.findLast(c=>c.action==='transcribe').body.refresh_settings,false);
    assert.equal(await inspect(`document.getElementById('cm-extract').disabled`),true);
    const fullBefore=calls.filter(c=>c.action==='status').length;
    const rulePolls=calls.filter(c=>c.action==='rules').length;await until(()=>calls.filter(c=>c.action==='rules').length>rulePolls,'lightweight speech progress');
    assert.equal(calls.filter(c=>c.action==='status').length,fullBefore,'Active speech polling does not rescan the library');
    await click('stop');await idle();assert.equal(await inspect(`document.getElementById('cm-resume').hidden`),false);
    await click('resume');await idle();assert.equal(data.job.stage,'queued');await click('stop');await idle();
    // Saving must finish without waiting for an older lightweight poll, whose stale result is ignored.
    holdStatus=true;await until(()=>held.length>0,'held background status');
    await input('speech_any','welcome');await click('save');await until(()=>calls.findLast(c=>c.action==='save').body.rule.speech_any[0]==='welcome','save while polling');
    await idle();const scansAfterSave=calls.filter(c=>c.action==='status').length;holdStatus=false;held.splice(0).forEach(resolve=>resolve());await pause(100);assert.equal(calls.filter(c=>c.action==='status').length,scansAfterSave,'Save does not rescan after a stale poll');
    assert.equal(data.categories[0].rule.speech_any[0],'welcome');
    assert.equal(await inspect(`document.getElementById('cm-speech_any').value`),'welcome');
    await inspect(`document.querySelector('#cm-clips .cm-open-editor').click()`);await idle();assert.equal(await inspect('window.opened'),entries[0].clip);
    await inspect(`document.querySelector('#cm-clips td:nth-child(4) button').click()`);await idle();assert.equal(await inspect(`document.getElementById('cm-transcript').open`),true);
    assert.match(await inspect(`document.getElementById('cm-transcript-lines').textContent`),/Hello there/);await click('transcript-close');
    await input('speech_any','my unsaved greeting');
    await choose('Walk');assert.equal(await inspect(`document.getElementById('cm-speech_any').value`),'','Another category never inherits the previous category’s words');
    await input('tags_any','a separate draft');await choose('Dialogue/Greetings');
    assert.equal(await inspect(`document.getElementById('cm-speech_any').value`),'my unsaved greeting');
    await choose('Walk');assert.equal(await inspect(`document.getElementById('cm-tags_any').value`),'a separate draft','Switching back restores the matching draft');
    await click('reset');assert.equal(await inspect(`document.getElementById('cm-path').value`),'Walk','Reset keeps the selected physical category');
    await choose('Dialogue/Greetings');assert.equal(await inspect(`document.getElementById('cm-speech_any').value`),'my unsaved greeting','Reset affects only the open category');
    await click('import');await idle();assert.equal(data.categories[0].rule.speech_any[0],'welcome','Learning preserves saved rules');
    assert.equal(await inspect(`document.getElementById('cm-speech_any').value`),'my unsaved greeting','Learning keeps unsaved text');
    assert.match(await inspect(`document.getElementById('cm-unsaved').textContent`),/Unsaved/);
    assert.match(await inspect(`document.getElementById('cm-message').textContent`),/unsaved changes are kept/);
    assert.deepEqual(calls.findLast(c=>c.action==='learn').body,{exclude_id:data.categories[0].id,exclude_path:'Dialogue/Greetings',exclude_paths:['Dialogue/Greetings']});
    await click('save');await idle();assert.equal(data.categories[0].rule.speech_any[0],'my unsaved greeting','Draft can still be saved after learning');
    await inspect(`[...document.querySelectorAll('#cm-categories button')].find(b=>b.textContent.startsWith('Walk')).click()`);
    assert.equal(await inspect(`document.getElementById('cm-tags_any').value`),'outdoors, walking','Several dominant tags are associated');
    await inspect(`document.getElementById('cm-dominant').open=true`);
    assert.match(await inspect(`document.getElementById('cm-dominant-tags').textContent`),/2\/2 · 100% here/);
    await inspect(`document.getElementById('cm-tag-target').value='tags_all';document.getElementById('cm-tag-target').dispatchEvent(new Event('change'))`);
    await click('dominant-add');assert.equal(await inspect(`document.getElementById('cm-tags_all').value`),'outdoors, walking');await click('reset');
    const typeTag=async query=>{await inspect(`document.getElementById('cm-tag-query').focus()`);await input('tag-query',query);};
    const keyTag=key=>inspect(`document.getElementById('cm-tag-query').dispatchEvent(new KeyboardEvent('keydown',{key:${JSON.stringify(key)},bubbles:true,cancelable:true}))`);
    await typeTag('wood');await until(()=>inspect(`!document.getElementById('cm-tag-results').hidden`),'Civitai suggestions');
    assert.equal(calls.filter(c=>c.action==='tag_search').length,1,'Tag lookup is debounced');
    assert.equal(await inspect(`document.querySelector('#cm-tag-results b')===null`),true,'Tag names are rendered as text');
    await keyTag('ArrowDown');await keyTag('Enter');
    assert.equal(await inspect(`document.getElementById('cm-tags_all').value`),'wood floor','Search adds a normalized tag to the chosen field');
    await typeTag('wood');await until(()=>inspect(`!document.getElementById('cm-tag-results').hidden`),'cached tags');
    assert.equal(calls.filter(c=>c.action==='tag_search').length,1,'Same query reuses its results');
    assert.equal(await inspect(`document.getElementById('cm-tag-results').textContent.includes('Wood_floor')`),false,'No duplicate tag suggestions');await keyTag('Escape');
    await typeTag('delayed');await until(()=>holdTag,'delayed tag request');await typeTag('new query');
    await until(()=>calls.some(c=>c.action==='tag_search'&&c.body.query==='new query'),'replacement tag query');
    holdTag();holdTag=null;await pause(350);
    assert.equal(await inspect(`document.getElementById('cm-tag-results').textContent.includes('stale tag')`),false,'Late response cannot replace new query');
    failTags=true;await typeTag('retry');await until(()=>inspect(`document.getElementById('cm-tag-search-status').textContent.includes('unavailable')`),'search failure');
    failTags=false;await keyTag('Enter');await until(()=>inspect(`!document.getElementById('cm-tag-results').hidden`),'search retry');await keyTag('Escape');
    await typeTag('empty');await until(()=>inspect(`document.getElementById('cm-tag-search-status').textContent.includes('No new matching')`),'no tag results');
    await input('tag-query','');await click('save');await idle();assert.deepEqual(data.categories.find(c=>c.id==='walk').rule.tags_all,['wood floor']);
    // Navigating, learning and reloading preserve independent drafts without renaming rules.
    const savedWalk=structuredClone(data.categories.find(c=>c.id==='walk'));
    await input('tags_any','walk draft');await choose('Dialogue/Greetings');await input('speech_any','greeting draft');
    await choose('Empty');await input('tags_any','empty folder draft');await choose('Walk');
    await click('import');await idle();
    assert.deepEqual(new Set(calls.findLast(c=>c.action==='learn').body.exclude_paths),new Set(['Walk','Dialogue/Greetings','Empty']),'Learning protects every draft, including another unmanaged folder');
    assert.equal(await inspect(`document.getElementById('cm-tags_any').value`),'walk draft');
    await click('new');await input('path','New draft');await input('speech_any','new words');await choose('Dialogue/Greetings');
    assert.equal(await inspect(`document.getElementById('cm-speech_any').value`),'greeting draft');
    await inspect('api.deactivate()');await call('Page.reload');await until(()=>inspect('window.ready'),'reload with drafts');
    assert.equal(await inspect(`document.getElementById('cm-speech_any').value`),'greeting draft','Active draft survives a page refresh');
    await choose('Empty');assert.equal(await inspect(`document.getElementById('cm-tags_any').value`),'empty folder draft');
    await click('reset');await choose('Walk');assert.equal(await inspect(`document.getElementById('cm-tags_any').value`),'walk draft');
    await click('reset');assert.deepEqual(data.categories.find(c=>c.id==='walk'),savedWalk,'Switching and resetting never changes the saved identity or rules');
    assert.equal(await inspect(`document.getElementById('cm-path-field').hidden`),true,'Existing paths change only through explicit rename');
    await click('rename');assert.equal(await inspect(`document.getElementById('cm-path').readOnly`),false);
    await input('path','Trail');await click('save');await idle();assert.equal(data.categories.find(c=>c.id==='walk').path,'Trail');
    assert.equal(await inspect(`document.getElementById('cm-title').textContent`),'Trail');
    await choose('Walk');assert.equal(await inspect(`document.getElementById('cm-tags_any').value`),'','Renaming a rule leaves the physical folder available with its own empty rules');
    await choose('New draft');assert.equal(await inspect(`document.getElementById('cm-speech_any').value`),'new words');
    await click('save');await idle();assert.equal(data.categories.find(c=>c.path==='New draft').rule.speech_any[0],'new words','An independent new draft can be saved later');
    await choose('Dialogue/Greetings');assert.equal(await inspect(`document.getElementById('cm-speech_any').value`),'greeting draft');await click('save');await idle();
    await input('category-search','trail');assert.deepEqual(await inspect(`[...document.querySelectorAll('#cm-categories button')].map(b=>b.firstChild.textContent)`),['Trail']);
    await input('category-search','');await choose('Walk');
    translatedFixture=true;
    Object.assign(entries[0],{language:'fr',transcript:'Bonjour.',translation:'Hello there.',translation_language:'en',translation_state:'ready'});
    await click('refresh');await idle();
    assert.equal(await inspect(`document.getElementById('cm-auto-translate').checked`),true,'Saved translation choice survives refresh');
    assert.match(await inspect(`document.getElementById('cm-translation-counts').textContent`),/1 translations saved/);
    await input('clip-search','hello there');
    assert.equal(await inspect(`document.querySelectorAll('#cm-clips tr').length`),1,'Clip search includes translated words');
    await click('preview');await idle();assert.match(await inspect(`document.getElementById('cm-clips').textContent`),/Translated words \(en\): hello/);
    assert.match(await inspect(`document.querySelector('.cm-rank').textContent`),/^Word match · priority/);
    await inspect(`document.querySelector('#cm-clips td:nth-child(4) button').click()`);await idle();
    assert.match(await inspect(`document.getElementById('cm-transcript-lines').textContent`),/Bonjour.*en translation: Hello there/);
    assert.match(await inspect(`document.querySelector('#cm-transcript-lines button').textContent`),/0.10–0.90s/,'Translated line retains original timestamp');
    await click('transcript-close');await input('clip-search','');
    // First preview fills the old names-only cache, then automatically previews.
    entries[0].civitai_tag_id='123';entries[0].tag_scores_cached=false;
    await click('refresh');await idle();const previewsBefore=calls.filter(call=>call.action==='preview').length;
    await click('preview');await idle();
    assert.equal(calls.filter(call=>call.action==='tag_scores').length,1);
    assert.equal(calls.filter(call=>call.action==='preview').length,previewsBefore,'Preview waits for tag scores');
    entries[0].tag_scores_cached=true;data.tag_job={...data.tag_job,stage:'complete',completed:1};
    await until(()=>calls.filter(call=>call.action==='preview').length>previewsBefore,'automatic preview after score cache');await pause(100);
    await click('preview');await idle();assert.equal(calls.filter(call=>call.action==='tag_scores').length,1,'Next preview reuses the persisted scores');
    // Optional length filtering keeps unknown lengths out and does not change rules.
    await input('length-min','60');assert.equal(await inspect(`document.querySelectorAll('#cm-clips tr').length`),1);
    assert.match(await inspect(`document.getElementById('cm-tools-status').textContent`),/length/);
    await input('length-max','70');assert.equal(await inspect(`document.querySelectorAll('#cm-clips tr').length`),0);
    await click('length-clear');assert.equal(await inspect(`document.querySelectorAll('#cm-clips tr').length`),3);
    // Copy includes the current category's edits and keeps them separate from the original.
    await choose('Dialogue/Greetings');await input('tags_any','copy this edit');await click('copy');
    assert.equal(await inspect(`document.getElementById('cm-copy-dialog').open`),true);
    await input('copy-parent','Long');assert.match(await inspect(`document.getElementById('cm-copy-preview').textContent`),/Long\/Greetings/);
    fs.writeFileSync(path.join(temp,'copy-dialog.png'),Buffer.from((await call('Page.captureScreenshot',{format:'png'})).data,'base64'));
    const scansBeforeCopy=calls.filter(call=>call.action==='status').length;
    await click('copy-confirm');await idle();
    assert.equal(calls.filter(call=>call.action==='status').length,scansBeforeCopy,'Copy does not scan the library');
    const copied=data.categories.find(c=>c.path==='Long/Greetings');assert.deepEqual(copied.rule.tags_any,['copy this edit']);assert.equal(copied.rule.min_duration,60);
    assert.notDeepEqual(data.categories.find(c=>c.path==='Dialogue/Greetings').rule.tags_any,['copy this edit'],'Original saved rules stay unchanged');
    assert.equal(await inspect(`document.getElementById('cm-tags_any').value`),'copy this edit','Original draft remains in the editor');
    await click('copy');await input('copy-parent','Long');await click('copy-confirm');await idle();
    assert.match(await inspect(`document.getElementById('cm-message').textContent`),/Created 0 categories · skipped 1 existing/);
    assert.equal(await inspect(`document.getElementById('cm-copy-dialog').open`),false);await click('reset');
    data.existing_paths.push('Dialogue/Unruled/Nested');data.categories.push({...structuredClone(copied),id:'existing-archive',path:'Archive/Greetings'});await click('refresh');await idle();
    await choose('Dialogue');await click('copy');assert.equal(await inspect(`document.getElementById('cm-copy-mode').value`),'children','Parent copy defaults to recreating all subcategories');await input('copy-mode','children');await inspect(`document.getElementById('cm-copy-mode').dispatchEvent(new Event('change'))`);await input('copy-parent','Archive');
    await click('copy-confirm');await idle();assert.ok(data.categories.some(c=>c.path==='Archive/Unruled/Nested'),'Unconfigured subcategories are recreated too');
    assert.match(await inspect(`document.getElementById('cm-message').textContent`),/Created 2 categories · skipped 1 existing/);
    assert.equal(data.categories.filter(c=>c.path==='Archive/Greetings').length,1,'Existing destination is retained while the rest are copied');
    // Root and parent conditions are visible without copying them into local fields.
    await choose('Whole library · shared rules');await input('tags_all','outdoors');assert.equal(await inspect(`document.querySelectorAll('#cm-categories button[data-key="id:library"]').length`),1,'Shared-rule draft does not duplicate the library entry');await click('save');await idle();
    assert.equal(data.shared_rule.rule.tags_all[0],'outdoors');
    assert.equal(await inspect(`document.getElementById('cm-delete').disabled`),true);
    await choose('Dialogue');await input('speech_any','hello');await click('save');await idle();
    await choose('Dialogue/Greetings');
    assert.match(await inspect(`document.getElementById('cm-inherited').textContent`),/Whole library.*outdoors.*Dialogue.*hello/);
    assert.equal(await inspect(`document.getElementById('cm-tags_all').value`),'','Shared rules are displayed separately from refinements');
    await click('inherit');await click('save');await idle();
    assert.equal(data.categories.find(c=>c.path==='Dialogue/Greetings').inherit,false);
    assert.match(await inspect(`document.getElementById('cm-inherited').textContent`),/Only this category/);
    // Ties start unselected; choosing another destination replaces the previous choice.
    ambiguousFixture=true;await click('preview');await idle();
    assert.equal(await inspect(`document.querySelectorAll('#cm-clips td:last-child input:checked').length`),0);
    await inspect(`document.querySelectorAll('#cm-clips td:last-child input')[1].click()`);
    assert.equal(await inspect(`document.querySelectorAll('#cm-clips td:last-child input:checked').length`),1);
    await inspect(`document.querySelectorAll('#cm-clips td:last-child input')[2].click()`);
    assert.equal(await inspect(`document.querySelectorAll('#cm-clips td:last-child input:checked').length`),1);
    await click('apply');await idle();assert.equal(calls.findLast(c=>c.action==='apply').body.items[0].categories.length,1);
    ambiguousFixture=false;await choose('Walk');
    // Folding changes navigation only; parent editing, search and drafts stay available.
    await input('tags_any','kept while collapsing');const savesBeforeFolding=calls.filter(call=>call.action==='save').length;
    const fold=path=>inspect(`[...document.querySelectorAll('.cm-category-toggle')].find(button=>button.dataset.path===${JSON.stringify(path)}).click()`);
    const categoryVisible=path=>inspect(`[...document.querySelectorAll('.cm-category-select')].some(button=>button.firstChild.textContent===${JSON.stringify(path)})`);
    await fold('Dialogue');assert.equal(await categoryVisible('Dialogue/Greetings'),false);
    assert.equal(await inspect(`document.getElementById('cm-tags_any').value`),'kept while collapsing','Collapsing preserves the active draft');
    await choose('Dialogue');assert.equal(await inspect(`document.getElementById('cm-title').textContent`),'Dialogue','A collapsed parent can still be edited');
    assert.equal(await categoryVisible('Dialogue/Greetings'),false,'Selecting a parent does not expand it');
    await input('category-search','greetings');assert.equal(await categoryVisible('Dialogue/Greetings'),true,'Search finds collapsed descendants');
    await input('category-search','');assert.equal(await categoryVisible('Dialogue/Greetings'),false,'Clearing search restores the collapsed view');
    await inspect('api.deactivate()');await call('Page.reload');await until(()=>inspect('window.ready'),'reload with collapsed categories');
    assert.equal(await categoryVisible('Dialogue/Greetings'),false,'Collapsed state survives reload');
    await fold('Dialogue');assert.equal(await categoryVisible('Dialogue/Greetings'),true);
    await choose('Walk');assert.equal(await inspect(`document.getElementById('cm-tags_any').value`),'kept while collapsing','Draft survives folding and reload');
    assert.equal(calls.filter(call=>call.action==='save').length,savesBeforeFolding,'Folding never saves or changes rules');await click('reset');

    data.tag_profiles.Walk.tags.push(...Array.from({length:28},(_,index)=>({name:'scene detail '+String(index+1).padStart(2,'0'),count:1,share:.5,outside_share:1,outside_count:1,recommended:false})));
    await click('refresh');await idle();
    await inspect(`document.getElementById('cm-dominant').open=true`);
    const layout=await inspect(`(()=>{const rect=selector=>document.querySelector(selector).getBoundingClientRect(),tools=rect('.cm-tag-tools'),tags=rect('.cm-tag-rules'),speech=rect('.cm-speech-rules'),save=rect('#cm-save');return {tools:tools.x,tags:tags.x,speech:speech.x,topDifference:Math.max(tools.top,tags.top,speech.top)-Math.min(tools.top,tags.top,speech.top),saveAbove:save.bottom<tags.top}})()`);
    assert.ok(layout.tools<layout.tags&&layout.tags<layout.speech&&layout.topDifference<2,'Wide layout uses three parallel columns');
    assert.equal(layout.saveAbove,true,'Save stays above the rules and suggestions');
    await input('clip-search','hello');await click('preview');await idle();
    const fits=()=>inspect(`(()=>{const table=document.querySelector('.cm-table'),row=document.querySelector('#cm-clips tr'),clip=row.cells[1].getBoundingClientRect(),choices=row.cells[4].getBoundingClientRect();return {fits:table.scrollWidth<=table.clientWidth+1,beside:choices.left>=clip.right-1};})()`);
    assert.deepEqual(await fits(),{fits:true,beside:true},'Desktop shows video and choices without horizontal scrolling');
    await inspect(`document.querySelector('.cm-review').scrollIntoView()`);
    fs.writeFileSync(path.join(temp,'conflicts.png'),Buffer.from((await call('Page.captureScreenshot',{format:'png'})).data,'base64'));
    await inspect('window.scrollTo(0,0)');
    fs.writeFileSync(path.join(temp,'desktop.png'),Buffer.from((await call('Page.captureScreenshot',{format:'png',captureBeyondViewport:true})).data,'base64'));
    await call('Emulation.setDeviceMetricsOverride',{width:700,height:1000,deviceScaleFactor:1,mobile:false});
    assert.equal(await inspect('document.documentElement.scrollWidth<=innerWidth'),true,'Narrow layout contains table scrolling');
    assert.deepEqual(await fits(),{fits:true,beside:true},'Narrow layout keeps choices beside video');
    fs.writeFileSync(path.join(temp,'narrow.png'),Buffer.from((await call('Page.captureScreenshot',{format:'png',captureBeyondViewport:true})).data,'base64'));
    // Sorting filters use actual memberships, not a temporary download's proposal.
    await input('clip-search','');
    entries[2].memberships=[];entries[2].folder_category='Proposed destination';
    await click('refresh');await idle();
    await inspect(`document.getElementById('cm-select-visible').checked=true;document.getElementById('cm-select-visible').dispatchEvent(new Event('change'))`);
    const scansBeforeFilter=calls.filter(c=>c.action==='status').length;
    await click('hide-sorted');
    assert.equal(await inspect(`document.querySelectorAll('#cm-clips tr').length`),2,'Physical categories are hidden; a proposed destination stays unsorted');
    assert.equal(calls.filter(c=>c.action==='status').length,scansBeforeFilter,'Filtering uses the loaded inventory without rescanning');
    await click('preview');await idle();
    assert.deepEqual(calls.findLast(c=>c.action==='preview').body.clip_ids,[entries[1].clip,entries[2].clip],'Previously selected sorted clips are excluded from batch scope');
    entries[1].categories=['Dialogue/Greetings'];
    await click('refresh');await idle();
    assert.equal(await inspect(`document.querySelectorAll('#cm-clips tr').length`),1,'A newly assigned label removes the clip from the list');
    entries[1].categories=[];entries[1].memberships=['Voice/Dub'];
    await click('refresh');await idle();
    assert.equal(await inspect(`document.querySelectorAll('#cm-clips tr').length`),1,'Foley category memberships also count as sorted');
    const filterReload=await inspect('performance.timeOrigin');
    await inspect('api.deactivate()');await call('Page.reload');
    await until(()=>inspect(`performance.timeOrigin!==${filterReload}&&window.ready`),'reload with sorting filter');
    assert.equal(await inspect(`document.getElementById('cm-hide-sorted').checked`),true,'Sorting filter survives reload');
    assert.equal(await inspect(`document.querySelectorAll('#cm-clips tr').length`),1);
    await click('hide-sorted');
    assert.equal(await inspect(`document.querySelectorAll('#cm-clips tr').length`),3,'Disabling the filter restores sorted clips');
    await inspect(`document.querySelector('#cm-clips .cm-watch').click()`);await until(()=>inspect(`document.querySelector('#cm-clips video')?.readyState>=2`),'preview before leaving');
    await inspect(`window.leavingPlayer=document.querySelector('#cm-clips video');api.deactivate()`);
    assert.equal(await inspect(`leavingPlayer.paused&&!leavingPlayer.hasAttribute('src')`),true,'Leaving the tab unloads its players');
    const stopped=calls.length;await pause(4200);assert.equal(calls.length,stopped,'Hidden tab stops polling');
    assert.deepEqual(errors,[]);console.log('Category browser tests passed. Screenshots: '+temp);
}finally{holdTag?.();held.splice(0).forEach(resolve=>resolve());ws?.close();chrome.kill();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}
