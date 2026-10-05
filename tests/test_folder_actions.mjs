// The real bridge must release its action lock after failed/aborted requests.
import assert from 'node:assert/strict';
import fs from 'node:fs';
const origin='http://localhost',folder='f'.repeat(32),replies=[],handlers=new Map(),jobs=new Map();
const node={id:9,type:'S3F_FolderTimeline',properties:{s3f_folder:folder,s3f_folder_entry:{id:'old'}},widgets:[{name:'folder_path',value:'/neutral'}],s3fTimelineStatus:{},setDirtyCanvas(){}};
const win={postMessage:value=>replies.push(value),s3fFolderCurrent(){}};
const app={graph:{getNodeById:()=>node,change(){}}};
let stalled=null,stallFlush=false,entered,posts=0,flushes=0,categoryResult=null,approvalResult=null;const calls=[];
const api={apiURL:path=>path,addEventListener(){},fetchApi:async(path,options)=>{
    calls.push({path,body:options.body&&JSON.parse(options.body)});
    assert.ok(options.signal,'Every bridge HTTP request needs a deadline');
    if(path.endsWith(stalled)){
        entered?.();
        await new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>reject(options.signal.reason),{once:true}));
    }
    const value=path.endsWith('/approve')||path.endsWith('/civitai_approve')?approvalResult:path.endsWith('/civitai_category')?categoryResult:path==='/queue'?{queue_running:[],queue_pending:[]}:
        path.includes('?clip=')?{entries:[{id:'old',processing:false}]}:{id:'new',name:'next.mp4'};
    if(options.method==='POST')posts++;
    return {ok:true,json:async()=>value};
}};
const deps={app,api,queueReferenceTracking(){},flushWorkspaceNode:async(owner,{signal})=>{flushes++;assert.ok(signal);if(stallFlush){entered?.();await new Promise((resolve,reject)=>signal.addEventListener('abort',()=>reject(signal.reason),{once:true}));}},workspaceEditor(){return {s3fEditorRevision:()=>7}},releaseWorkspaceNode(){},refreshWorkspaces:async()=>{},
    window:{addEventListener:(name,handler)=>handlers.set(name,handler)},location:{origin},AbortSignal:{timeout:()=>AbortSignal.timeout(50),any:signals=>AbortSignal.any(signals)}};
const source=fs.readFileSync(new URL('../web/folder.mjs',import.meta.url),'utf8').replace(/^import .*;\n/gm,'').replace(/^export /gm,'');
const {attachFolder,setupFolder,updateFolderNode}=new Function(...Object.keys(deps),source+'\nreturn {attachFolder,setupFolder,updateFolderNode};')(...Object.values(deps));
setupFolder(jobs);attachFolder(node,win);
let sequence=0;
const send=(action,extra={})=>handlers.get('message')({origin,source:win,data:{type:'s3f-folder-action',folder,node:9,request:String(++sequence),action,clip:'new',...extra}});
// Native timeout timers are unref'd; keep this isolated test alive until abort.
const keepAlive=setInterval(()=>{},1000);
try{
    for(const path of ['/queue','?clip=old','/open']){
        node.properties.s3f_folder_entry={id:'old'};stalled=path;
        const ready=new Promise(resolve=>{entered=resolve}),pending=send('open');await ready;
        await send('open');assert.match(replies.at(-1).error,/Waiting for open/);
        const before=posts;await pending;assert.match(replies.at(-1).error,/timed out.*navigation is unlocked/);
        assert.equal(posts,before,'An uncertain request is never retried automatically');
        stalled=null;await send('open');assert.equal(replies.at(-1).result.id,'new','The next action can acquire the released lock');
    }
    jobs.set(node,{});const before=posts;await send('open');
    assert.match(replies.at(-1).error,/Timeline processing/);assert.equal(posts,before);
    jobs.delete(node);await send('open');assert.equal(replies.at(-1).result.id,'new');
    assert.ok(flushes>0,'Navigation still saves the current editors');
    jobs.set(node,{});const start=calls.length,saves=flushes,ids=['a'.repeat(32),'b'.repeat(32)];
    await send('review_audio_sync',{clip_ids:ids,audio_sync:true});
    assert.equal(replies.at(-1).error,undefined,'Metadata labels can change while processing');
    assert.equal(calls.length-start,1,'Bulk labels require one request');
    assert.equal(flushes,saves,'Metadata updates do not save or alter curves');
    assert.deepEqual(calls.at(-1).body.clip_ids,ids);assert.equal(calls.at(-1).body.audio_sync,true);
    jobs.delete(node);
    // Per-clip labels are independent of editor saves and cannot own the action lock.
    stallFlush=true;const metadataStart=calls.length,metadataFlushes=flushes;
    await send('review',{quality:4,note:'Review later',tags:['example'],intensity:3,intensity_mode:'manual'});
    assert.equal(replies.at(-1).error,undefined);assert.equal(flushes,metadataFlushes);
    assert.equal(calls.length-metadataStart,1);assert.equal(calls.at(-1).body.quality,4);
    assert.deepEqual(calls.at(-1).body.tags,['example']);assert.equal(calls.at(-1).body.note,'Review later');
    // Actual navigation still saves, but a stalled save has a deadline and unlocks.
    const flushReady=new Promise(resolve=>{entered=resolve}),waiting=send('open');await flushReady;
    const beforeTimeoutPosts=posts;await waiting;assert.match(replies.at(-1).error,/timed out/);
    assert.equal(posts,beforeTimeoutPosts,'A failed save must not open or approve a clip');
    stallFlush=false;await send('open');assert.equal(replies.at(-1).result.id,'new');
    // Card category moves flush the open editors, retain stable clip identity,
    // and update the workflow's source name without requiring approval.
    node.properties.s3f_folder_entry={id:'new',name:'Old/neutral.mp4',script_versions:{'neutral.funscript':'saved'}};
    categoryResult={listing:{entries:[{id:'new',name:'Example/neutral.mp4',timeline:'plan',editor_session:'editor'}]},script_versions:{'neutral.funscript':'saved'},relocated:true};
    const beforeCategoryFlush=flushes;
    await send('civitai_category',{id:'123',category:'Example'});
    assert.equal(replies.at(-1).error,undefined);assert.ok(flushes>beforeCategoryFlush);
    assert.equal(calls.at(-1).body.id,'123');assert.equal(calls.at(-1).body.category,'Example');
    assert.equal(node.properties.s3f_folder_entry.name,'Example/neutral.mp4');
    await send('civitai_category',{id:'456',clip:'different',category:'Elsewhere'});
    assert.equal(replies.at(-1).error,undefined);
    assert.equal(node.properties.s3f_folder_entry.id,'new','Changing another card never opens it in the editor');
    // A slow metadata write cannot block a separately requested navigation.
    stalled='/review';const reviewReady=new Promise(resolve=>{entered=resolve}),reviewing=send('review',{quality:2});await reviewReady;
    await send('open');assert.equal(replies.at(-1).result.id,'new');
    await reviewing;assert.match(replies.at(-1).error,/timed out/);stalled=null;
    // Lightweight same-clip processing updates keep the reviewed disk snapshot.
    const entry={id:'new',name:'Example/neutral.mp4',timeline:'plan',editor_session:'editor'},expected={'neutral.funscript':'reviewed'};
    updateFolderNode(node,folder,{...entry,script_versions:expected});
    updateFolderNode(node,folder,{...entry,status:'approved'});
    assert.deepEqual(node.properties.s3f_folder_entry.script_versions,expected);
    approvalResult={listing:{entries:[entry]},script_versions:{'neutral.funscript':'replacement'}};
    await send('approve',{replace:true});
    assert.equal(replies.at(-1).error,undefined);
    assert.deepEqual(calls.at(-1).body.expected,expected);
    assert.equal(calls.at(-1).body.replace,true);assert.equal(calls.at(-1).body.revision,7);
    assert.deepEqual(node.properties.s3f_folder_entry.script_versions,approvalResult.script_versions);
    // The reviewing workspace can supply its retained snapshot after host drift.
    node.properties.s3f_folder_entry={...entry};
    await send('civitai_approve',{replace:true,expected,category:'Example'});
    assert.equal(replies.at(-1).error,undefined);assert.deepEqual(calls.at(-1).body.expected,expected);
    // A fresh open with no sidecars or another editor must not inherit old hashes.
    updateFolderNode(node,folder,{...entry,script_versions:{}});
    assert.deepEqual(node.properties.s3f_folder_entry.script_versions,{});
    for(const [target,changed] of [[folder,{...entry,id:'other'}],[folder,{...entry,editor_session:'other'}],['another-folder',entry]]){
        updateFolderNode(node,folder,{...entry,script_versions:expected});
        updateFolderNode(node,target,changed);
        assert.equal(node.properties.s3f_folder_entry.script_versions,undefined);
    }
}finally{clearInterval(keepAlive)}
console.log('Folder bridge: stalled queue/status/save requests unlock, concurrent actions and real processing stay guarded, retry saves edits, and review labels bypass editor/queue waits');
