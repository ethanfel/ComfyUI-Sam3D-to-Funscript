import {installLibrarySharing} from '/sam3d_funscript/assets/workspace-companion.mjs';
const $=id=>document.getElementById(id), frame=$('workspace');
let folder=null,current=null,paused=false,statusBusy=false,actionBusy=false;
const shareLibrary=installLibrarySharing(()=>folder);
const running=new Map();
const observedJobs=new Map(),changedClips=new Set();
const origin=location.origin;
const guid=()=>crypto.randomUUID?.()||'10000000-1000-4000-8000-100000000000'.replace(/[018]/g,c=>(+c^crypto.getRandomValues(new Uint8Array(1))[0]&15>>+c/4).toString(16));
async function api(path,body){const r=await fetch(path,{...(body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}),cache:'no-store'});if(!r.ok){const text=await r.text();let message=text;try{message=JSON.parse(text).error||text}catch{}throw new Error(message||`HTTP ${r.status}`)}return r.json()}
function fail(error){$('error').textContent=error.message||String(error);$('error').hidden=false;}
window.s3fWorkflowHost=()=>window;
window.s3fStandaloneWorkspace=true;
window.s3fPrepareReview=(id)=>api(`/api/review/${folder}/prepare`,{clip:id});
function pages(entry){return entry?[
 {key:`timeline:${entry.timeline}`,kind:'timeline',embedded:true,label:'Timeline',url:`/sam3d_funscript/assets/processing-timeline.html?${new URLSearchParams({session:entry.timeline,node:'workspace'})}`},
 {key:`motion:${entry.editor_session}`,kind:'motion',embedded:true,label:'Motion Studio',url:`/sam3d_funscript/assets/viewer.html?${new URLSearchParams({session:entry.editor_session,timeline:entry.timeline})}`}]:[];}
window.s3fWorkspaceFrames=()=>frame.contentWindow.s3fFolderFrames?.()||[];
window.s3fOpenWorkspacePage=(...args)=>frame.contentWindow.s3fOpenWorkspacePage?.(...args);
window.s3fWorkspaceFramesChanged=()=>{for(const page of window.s3fWorkspaceFrames()){const button=page.window.document.getElementById('apply');if(button)button.textContent='Save timeline';}};
async function flush(){for(const page of window.s3fWorkspaceFrames()){const win=page.window;if(win.s3fTimelineApply)await win.s3fTimelineApply();else await win.s3fFlush?.();}}
function attach(entry){current=entry;frame.contentWindow.s3fFolderCurrent?.(entry,pages(entry));if(entry)localStorage.setItem('motion-current:'+folder,entry.id);}
async function openLibrary(id){if(folder&&folder!==id)await flush();folder=id;void shareLibrary(id);current=null;changedClips.clear();localStorage.setItem('motion-library',id);const query=new URLSearchParams({folder:id,node:'workspace'});if(new URLSearchParams(location.search).get('view')==='series')query.set('view','series');frame.src=`/sam3d_funscript/assets/folder.html?${query}`;}
frame.onload=async()=>{try{const id=localStorage.getItem('motion-current:'+folder);if(id)attach(await api(`/api/review/${folder}/open`,{clip:id}));}catch(error){fail(error)}};
$('library').onchange=()=>openLibrary($('library').value).catch(fail);
$('queueToggle').onclick=()=>{$('queuePanel').hidden=!$('queuePanel').hidden;};
$('pause').onclick=()=>api('/api/queue',{paused:!paused}).then(refresh).catch(fail);
function renderJobs(jobs){$('jobs').replaceChildren(...jobs.map(job=>{const row=document.createElement('div');row.className='job';for(const text of [job.label,job.worker||'Waiting',job.error||job.progress||job.status]){const s=document.createElement('span');s.textContent=text;row.append(s)}if(!['complete','failed','cancelled','conflict','unknown'].includes(job.status)){const b=document.createElement('button');b.textContent='Cancel';b.onclick=()=>api(`/api/jobs/${job.id}/cancel`,{}).then(refresh).catch(fail);row.append(b)}else{const s=document.createElement('span');s.className='muted';s.textContent=job.status;row.append(s)}return row}));}
async function refreshChangedClips(jobs){
 for(const job of jobs){
  if(observedJobs.get(job.id)!==job.status&&job.resource?.startsWith(`clip:${folder}:`))changedClips.add(job.resource.split(':')[2]);
  observedJobs.set(job.id,job.status);
 }
 for(const id of observedJobs.keys())if(!jobs.some(job=>job.id===id))observedJobs.delete(id);
 if(!folder||!changedClips.size||!frame.contentWindow.s3fApplyClipUpdates)return;
 const target=folder,clips=[...changedClips].slice(0,100);
 const result=await api(`/api/review/${target}/changes`,{clips});
 if(folder===target&&frame.contentWindow.s3fApplyClipUpdates(result))for(const clip of clips)changedClips.delete(clip);
}
async function refresh(){if(statusBusy)return;statusBusy=true;try{const state=await api('/api/status');paused=state.paused;$('pause').textContent=paused?'Resume queue':'Pause queue';$('workers').textContent=state.workers.map(w=>`${w.name}: ${w.online?(w.busy?'busy':'available'):'offline'}`).join(' · ');renderJobs(state.jobs);await refreshChangedClips(state.jobs);if(!$('library').options.length){for(const f of state.folders)$('library').add(new Option(f.root.split('/').pop(),f.folder));const requested=new URLSearchParams(location.search).get('folder'),remembered=localStorage.getItem('motion-library');const id=state.folders.find(f=>f.folder===requested)?.folder||state.folders.find(f=>f.folder===remembered)?.folder||state.folders[0]?.folder;if(id){$('library').value=id;await openLibrary(id)}}}catch(error){fail(error)}finally{statusBusy=false}}
async function watch(job,win,request,type){running.set(request,job.id);const send=data=>win.postMessage({type,request,...data},origin);try{for(;;){const value=await api(`/api/jobs/${job.id}`);send({text:value.progress||value.status});if(['complete','conflict','failed','cancelled','unknown'].includes(value.status)){if(value.status!=='complete')throw new Error(value.error||(value.status==='conflict'?'Results saved; newer edits were preserved. Check the job for conflicts.':value.status));const ui=value.result?.ui||{};for(const page of window.s3fWorkspaceFrames())await page.window.s3fUpdate?.();send({state:'complete',text:'Processing complete',project:ui.s3f_timeline_project?.[0],image_target:ui.s3f_image_target?.[0],anchor_preview:ui.s3f_anchor_preview?.[0],mask_seed:ui.s3f_mask_seed?.[0]});break}await new Promise(resolve=>setTimeout(resolve,1500));}}catch(error){send({state:'error',error:error.message})}finally{running.delete(request);refresh();}}
async function watchBatch(ids,win){
 for(;;){try{const result=await Promise.all(ids.map(id=>api(`/api/jobs/${id}`)));const terminal=result.every(job=>['complete','conflict','failed','cancelled','unknown'].includes(job.status));if(terminal){win.postMessage({type:'s3f-folder-finished'},origin);return;}}catch(error){fail(error)}await new Promise(resolve=>setTimeout(resolve,5000));}
}
window.addEventListener('message',async event=>{if(event.origin!==origin)return;const data=event.data;if(!data?.type)return;const fromFolder=event.source===frame.contentWindow;const editor=window.s3fWorkspaceFrames().some(page=>page.window===event.source);if(!fromFolder&&!editor)return;
 if(data.type==='s3f-timeline-applied')return;
 if(data.type==='s3f-timeline-apply'){event.source.postMessage({type:'s3f-timeline-applied',request:data.request},origin);return;}
 if(data.type==='s3f-timeline-cancel'){const id=running.get(data.request);if(id)api(`/api/jobs/${id}/cancel`,{}).catch(fail);return;}
 if(data.type==='s3f-timeline-process'){try{if(!current||data.session!==current.timeline)throw new Error('Open the matching clip before processing.');const submitted={plan:data.plan,revision:data.revision,automatic_options:data.automatic_options};for(const key of ['processing_scope','anchor_preview','mask_seed','image_target'])if(data[key])submitted[key]=data[key];if(data.stabilization_id)submitted.stabilization_ids=[data.stabilization_id];const job=await api('/api/timeline',{folder,clip:current.id,operation:data.operation==='scoped_selected'?'selected':data.operation,submitted,settings:{cut_sensitivity:data.cut_sensitivity},request_id:guid()});watch(job,event.source,data.request,'s3f-timeline-progress');}catch(error){event.source.postMessage({type:'s3f-timeline-progress',request:data.request,state:'error',error:error.message},origin)}return;}
 if(data.type!=='s3f-folder-action'||!fromFolder||data.folder!==folder)return;
 const reply=value=>event.source.postMessage({type:'s3f-folder-result',request:data.request,...value},origin);
 const readOnly=['lease','issues','versions','version','preflight','intensity'].includes(data.action)||(data.action==='preset'&&!data.settings);
 let owned=false;
 try{if(!readOnly&&!['review','review_audio_sync','rate_version'].includes(data.action)){if(actionBusy)throw new Error('Waiting for the previous action to finish.');actionBusy=owned=true;await flush();}
  if(['bulk','queue_start'].includes(data.action)){const result=await api('/api/batch',{...data,method:'cotracker'});reply({result});$('queuePanel').hidden=false;refresh();void watchBatch(result.jobs,event.source);return;}
  if(data.action==='pause'){await api('/api/queue',{paused:true});reply({result:{paused:true}});refresh();return;}
  const body={...data};
  if(['approve','civitai_approve','civitai_reject','save_version','restore_version','h3_save_draft','h3_restore_draft'].includes(data.action)){
   if(current?.id!==data.clip)throw new Error('Open and review this clip first.');
   const editor=window.s3fWorkspaceFrames().find(page=>page.key===`motion:${current.editor_session}`)?.window;
   if(!editor?.s3fEditorRevision)throw new Error('Wait for Motion Studio to load.');
   body.revision=editor.s3fEditorRevision();body.expected=data.expected??current.script_versions;
  }
  const approving=['approve','civitai_approve'].includes(data.action);
  const result=await api(data.action==='open'?`/api/review/${folder}/open`:approving?`/api/review/${folder}/approve`:`/sam3d_funscript/folders/${folder}/${data.action}`,body);
  if(data.action==='open')attach(result);
  else if(approving&&data.advance_to){if(result.opened)attach(result.opened);}
  else if(['approve','civitai_approve','civitai_category'].includes(data.action)&&current?.id===data.clip){const entry=result.listing?.entries.find(e=>e.id===data.clip);if(entry)attach({...entry,script_versions:result.script_versions||current.script_versions});}
  else if(data.action==='civitai_reject'&&result.deleted)attach(null);
  else if(data.action==='restore_version'&&current){for(const page of window.s3fWorkspaceFrames())await page.window.s3fUpdate?.();}
  reply({result});
 }catch(error){reply({error:error.message})}finally{if(owned)actionBusy=false}
});
refresh();setInterval(refresh,4000);
