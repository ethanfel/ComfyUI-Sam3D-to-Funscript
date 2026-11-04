// Exercise the real workflow bridge with a synthetic graph, without ComfyUI.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {errorMessage,queueReferenceTracking} from '../web/reference-queue.mjs';
const origin='http://localhost',session='a'.repeat(32),handlers=new Map(),replies=[];
const win={closed:false,location:{origin,pathname:'/sam3d_funscript/assets/processing-timeline.html'},postMessage:data=>replies.push(data)};
const node={id:1,type:'S3F_ProcessingTimeline',properties:{s3f_timeline_session:session},widgets:[{name:'plan_json',value:'{}'}],s3fTimelineStatus:{},setDirtyCanvas(){}};
const app={graph:{_nodes:[node],getNodeById:()=>node,change(){}},queuePrompt(){},registerExtension(extension){this.extension=extension},
 graphToPrompt:async()=>({output:{1:{class_type:'S3F_ProcessingTimeline',inputs:{operation:'prepare',plan_json:node.widgets[0].value}},2:{class_type:'S3F_StandaloneExport',inputs:{project_0:['1',0]}}},workflow:{nodes:[]}})};
let attached,prepared=0,notified=0,queued,activeJobs;
class API extends EventTarget{
 fetchApi=async()=>({ok:true,json:async()=>({editor_session:'b'.repeat(32),project:'authored'})});
 async queuePrompt(number,prompt,options){
  if(prompt.output[1].inputs.operation==='seed_mask')this.dispatchEvent(new CustomEvent('s3f_timeline_progress',{detail:{session,stage:'mask_model_download',model_file:'SAM2Matting-SAM3.pt',downloaded_bytes:25,total_bytes:100}}));
  queued={prompt,options};const detail={prompt_id:'synthetic',node:'1',output:{s3f_timeline:[session],s3f_timeline_status:['Tracking complete'],s3f_anchor_preview:[{frame:3,anchors:[{name:'pelvis'}]}]}};
  this.dispatchEvent(new CustomEvent('executed',{detail}));this.dispatchEvent(new CustomEvent('execution_success',{detail}));
  return {prompt_id:'synthetic'};
 }
}
const api=new API();
const deps={app,api,queueReferenceTracking,errorMessage,prepareEditorSessions:async()=>prepared++,notifyEditorRun:()=>notified++,
 setupFolder:jobs=>{activeJobs=jobs},isFolder:()=>false,AbortSignal:{timeout:()=>AbortSignal.timeout(50)},
 prepareNodeSessions:()=>new Set(),migrateCutSensitivity(){},openWorkspace(){},refreshWorkspaces(){},
 registerWorkspaceTool:(name,tool)=>attached=tool,
 window:{addEventListener:(name,fn)=>handlers.set(name,fn)},location:{origin}};
const source=fs.readFileSync(new URL('../web/processing-timeline.js',import.meta.url),'utf8').replace(/^import .*;\n/gm,'');
new Function(...Object.keys(deps),source)(...Object.values(deps));
app.extension.setup();attached.attach(node,win);
const plan={tracking:[],stabilization:[{id:'s1',enabled:true},{id:'s2',enabled:true}],selected_ids:['s2'],selection:[9000,10000]};
await handlers.get('message')({origin,source:win,data:{type:'s3f-timeline-process',node:1,session,request:'request',operation:'stabilize',stabilization_id:'s1',revision:4,plan}});
assert.equal(replies.at(-1).state,'complete',JSON.stringify(replies));
assert.deepEqual(queued.options.partialExecutionTargets,['1']);
assert.equal(queued.prompt.output[1].inputs.operation,'stabilize');
assert.deepEqual(JSON.parse(queued.prompt.output[1].inputs.plan_json),{revision:4,plan,stabilization_ids:['s1']});
assert.deepEqual(JSON.parse(node.widgets[0].value),{revision:4,plan},'workflow keeps original selection and no one-shot operation');
assert.equal(prepared,0,'reference tracking must not flush motion editor sessions');assert.equal(notified,0,'reference tracking must not reload motion editors');
queued=null;
await handlers.get('message')({origin,source:win,data:{type:'s3f-timeline-process',node:1,session,request:'bad',operation:'stabilize',stabilization_id:'missing',plan}});
assert.equal(queued,null);assert.match(replies.at(-1).error,/enabled stabilization/);
console.log('Timeline bridge: reference-only target, partial execution, preserved selection and motion editors passed');

for(const operation of ['propagate_mask','extract_anchors']){
 await handlers.get('message')({origin,source:win,data:{type:'s3f-timeline-process',node:1,session,request:operation,operation,stabilization_id:'s1',revision:4,plan}});
 assert.equal(replies.at(-1).state,'complete',JSON.stringify(replies));
 assert.equal(queued.prompt.output[1].inputs.operation,operation);
 assert.deepEqual(JSON.parse(queued.prompt.output[1].inputs.plan_json).stabilization_ids,['s1']);
 assert.deepEqual(JSON.parse(node.widgets[0].value),{revision:4,plan});
 if(operation==='propagate_mask'){assert.equal(prepared,0);assert.equal(notified,0);}
 else {assert.equal(prepared,1);assert.equal(notified,1);}
}
console.log('Mask propagation bypasses motion editors; anchor extraction targets the same region and updates motion');

const previewPlan={...plan,tracking:[{id:'t',start_ms:0,end_ms:2000,locked:true}]},request={region_id:'t',at_ms:100};
const preparedBefore=prepared,notifiedBefore=notified;
await handlers.get('message')({origin,source:win,data:{type:'s3f-timeline-process',node:1,session,request:'preview',operation:'preview_anchor',anchor_preview:request,revision:4,plan:previewPlan}});
assert.equal(replies.at(-1).state,'complete');assert.equal(replies.at(-1).anchor_preview.frame,3);
assert.deepEqual(queued.options.partialExecutionTargets,['1']);
assert.equal(queued.prompt.output[1].inputs.operation,'preview_anchor');
assert.deepEqual(JSON.parse(queued.prompt.output[1].inputs.plan_json),{revision:4,plan:previewPlan,anchor_preview:request});
assert.deepEqual(JSON.parse(node.widgets[0].value),{revision:4,plan:previewPlan},'frame request does not get saved as a workflow operation');
assert.equal(prepared,preparedBefore);assert.equal(notified,notifiedBefore);
for(const bad of [{region_id:'missing',at_ms:100},{region_id:'t',at_ms:2000},{region_id:'t',at_ms:NaN}]){
 queued=null;await handlers.get('message')({origin,source:win,data:{type:'s3f-timeline-process',node:1,session,request:'bad-preview',operation:'preview_anchor',anchor_preview:bad,plan:previewPlan}});
 assert.equal(queued,null);assert.match(replies.at(-1).error,/enabled tracking region/);
}
console.log('Anchor preview: locked-region inspection, exact one-shot frame, no motion editor refresh, and invalid-frame rejection passed');
for(const processing_scope of [{kind:'range',range:[1000,2000]},{kind:'regions',ids:['s1']}]){
 await handlers.get('message')({origin,source:win,data:{type:'s3f-timeline-process',node:1,session,request:'scope',operation:'scoped_selected',processing_scope,revision:4,plan}});
 assert.equal(replies.at(-1).state,'complete');
 assert.equal(queued.prompt.output[1].inputs.operation,'selected');
 assert.deepEqual(JSON.parse(queued.prompt.output[1].inputs.plan_json),{revision:4,plan,processing_scope});
 assert.deepEqual(JSON.parse(node.widgets[0].value),{revision:4,plan},'one-shot scope does not alter the saved marks');
}
console.log('Explicit range/region scopes reach execution without changing workflow selection');
queued=null;
await handlers.get('message')({origin,source:win,data:{type:'s3f-timeline-process',node:1,session,request:'missing-scope',operation:'scoped_selected',revision:4,plan}});
assert.equal(queued,null);assert.match(replies.at(-1).error,/marked range or selected regions/);

const beforeAutomatic={prepared,notified};
await handlers.get('message')({origin,source:win,data:{type:'s3f-timeline-process',node:1,session,request:'auto',operation:'automatic',revision:4,plan,automatic_options:{people:'all'},cut_sensitivity:'high'}});
assert.equal(replies.at(-1).state,'complete',JSON.stringify(replies.at(-1)));
assert.equal(queued.prompt.output[1].inputs.operation,'automatic');
assert.equal(queued.prompt.output[1].inputs.cut_sensitivity,'high');
assert.deepEqual(JSON.parse(queued.prompt.output[1].inputs.plan_json),{revision:4,plan,automatic_options:{people:'all'}});
assert.deepEqual(JSON.parse(node.widgets[0].value),{revision:4,plan});
assert.equal(prepared,beforeAutomatic.prepared+1);assert.equal(notified,beforeAutomatic.notified+1);
console.log('Automatic pass forwards people and cut settings, flushes edits, and preserves the saved selection');

const seedPlan={...plan,stabilization:[{id:'s1',start_ms:1000,end_ms:3000,enabled:true,locked:false,reference:{points:[[1,1],[2,2],[3,3]]}}]};
const seedRequest={region_id:'s1',frame:2,at_ms:2000,settings:{text:'man',confidence:.15,backend:'sam3matting',checkpoint:''}};
const seedCounts={prepared,notified};
await handlers.get('message')({origin,source:win,data:{type:'s3f-timeline-process',node:1,session,request:'seed',operation:'seed_mask',mask_seed:seedRequest,revision:4,plan:seedPlan}});
assert.equal(replies.at(-1).state,'complete');
assert.deepEqual(queued.options.partialExecutionTargets,['1']);
assert.deepEqual(JSON.parse(queued.prompt.output[1].inputs.plan_json),{revision:4,plan:seedPlan,mask_seed:seedRequest});
assert.equal(queued.prompt.output[1].inputs.operation,'seed_mask');
assert.deepEqual({prepared,notified},seedCounts,'initial-mask preview does not run or reload Motion Studio');
assert.deepEqual(JSON.parse(node.widgets[0].value),{revision:4,plan:seedPlan},'one-frame generation remains a one-shot request');
for(const at_ms of [0,3000]){
 queued=null;await handlers.get('message')({origin,source:win,data:{type:'s3f-timeline-process',node:1,session,request:'bad-seed',operation:'seed_mask',mask_seed:{...seedRequest,at_ms},plan:seedPlan}});
 assert.equal(queued,null);assert.match(replies.at(-1).error,/stabilization region and frame/);
}
console.log('SAM3 seed mask: targeted single-frame job, preserved reference points, and no Motion Studio side effects');
assert.ok(replies.some(r=>r.text==='Downloading SAM2Matting-SAM3.pt · 25%'&&r.value===25&&r.max===100),'download progress reaches the mask job');

// Neither a stalled preflight read nor a delayed completion lookup may leave
// the folder's shared processing guard stuck after the request finishes.
const fetchNormally=api.fetchApi,keepAlive=setInterval(()=>{},1000);
try{
 for(const stallAt of [1,2]){
  let reads=0;
  api.fetchApi=async(path,options)=>{
   assert.ok(options.signal,'Timeline status reads need a deadline');
   if(++reads===stallAt)await new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>reject(options.signal.reason),{once:true}));
   return fetchNormally(path,options);
  };
  await handlers.get('message')({origin,source:win,data:{type:'s3f-timeline-process',node:1,session,request:'timeout',operation:'all',revision:4,plan}});
  assert.equal(activeJobs.size,0,'Timed out status reads release the node');
  assert.equal(replies.at(-1).state,stallAt===1?'error':'complete','A completed detection stays successful when its optional status refresh times out');
  api.fetchApi=fetchNormally;
  await handlers.get('message')({origin,source:win,data:{type:'s3f-timeline-process',node:1,session,request:'after-timeout',operation:'all',revision:4,plan}});
  assert.equal(replies.at(-1).state,'complete');assert.equal(activeJobs.size,0);
 }
}finally{api.fetchApi=fetchNormally;clearInterval(keepAlive)}
console.log('Timeline status timeouts release the shared processing guard; completed jobs and later runs remain usable');

{
 const targetPlan={...plan,tracking:[{id:'t',start_ms:0,end_ms:2000,method:'image_motion',enabled:true,locked:false}]};
 const image_target={region_id:'t',at_ms:100,target:'hand'},before={prepared,notified};
 await handlers.get('message')({origin,source:win,data:{type:'s3f-timeline-process',node:1,session,request:'target',operation:'auto_target',image_target,revision:4,plan:targetPlan}});
 assert.equal(replies.at(-1).state,'complete');
 assert.equal(queued.prompt.output[1].inputs.operation,'auto_target');
 assert.deepEqual(JSON.parse(queued.prompt.output[1].inputs.plan_json),{revision:4,plan:targetPlan,image_target});
 assert.equal(prepared,before.prepared);assert.equal(notified,before.notified,'Point proposals do not reload motion editors');
 targetPlan.tracking[0].locked=true;queued=null;
 await handlers.get('message')({origin,source:win,data:{type:'s3f-timeline-process',node:1,session,request:'locked-target',operation:'auto_target',image_target,revision:4,plan:targetPlan}});
 assert.equal(queued,null);assert.match(replies.at(-1).error,/unlocked image-motion/);
 console.log('Auto target uses the native queue, preserves motion editors and rejects locked regions');
}
