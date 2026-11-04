import {AXES, SUFFIX, evaluate, rebuildAxis, roundEven, makeZip, validateReference, referenceAgreement, motionForAxis, autoFitAxis, fitComponentAxis, bodyFrame, invertAxis, axisValue, reduceActions, clampActions} from "./curve.mjs";
import {initializeTimeline, trackLabel, processingTrackState, latestTrack, recreatedTrackChoices, missingLatestSources, defaultTrackSource, restoreLatestTracks, visibleTrackRanges, sourceChoices, sourceProject, newTrack, assignTrack, trackProject, editProject, mainPoseProject, timelineState, restoreTimeline, trackCoverage, boundedSelection, sceneCutTimes, fitSelectionTrack, copyTrackToMain, trackCopyAxes, selectionTrack, selectionProblem, reductionBoundaries, normalizationBoundaries, motionSections, sectionAt, audioSyncRegions} from "./timeline.mjs";
import {timelineView, zoomView, panView, followView, sliderSpan, spanSlider, formatTime, rulerTicks, visibleRange, displayIndices} from "./viewport.mjs";
import {cutIndex, neighboringCut, cutSideRange} from "./cut-markers.mjs";
import {smoothActions, normalizeStrokes, deleteSelectedPoints} from "./curve-edit.mjs";
import {PATTERNS, RHYTHM_PATTERNS, rhythmValue, generatePattern, continuePattern, rememberPattern, patternRemovalProblem, removePattern, trackingGaps, heldTrackingGaps, repairTrackingGaps, repairSelectedMotion} from "./patterns.mjs";
import {editorSession, sameVideoSource} from "./editor-session.mjs";
import {DEVICE_INFO, buildDeviceWireframe, projectWireframe, drawDeviceWireframe} from "./device-previews/device-wireframes.mjs";
import {DEVICE_PROFILES, deviceSettings, buildDeviceOutput, deviceOutputFiles} from "./device-output.mjs";
import {originalPixel, previewMediaTime, previewTimelineTime, linkedPlayhead} from "./video-preview.mjs";
import {decodeBeatAudio, analyzeBeatAudio} from "./audio-analysis.mjs";
import {BEAT_SHAPES, BEAT_CATALOG, BEAT_SOUNDS, assignBeatSounds, beatShapeValue, beatGrid, beatClicksWav, generateBeatSection, insertBeatSection, beatSectionBlocks, savedBeatSelection, editBeatSections} from "./audio-patterns.mjs";
import {audioLane} from "./audio-lane.mjs";

const $ = id => document.getElementById(id), video = $("video");
const selectionTools=$("selectionTools");
document.body.append(selectionTools);
const trackName = track => trackLabel(project,track);
const trackDescription = track => [trackName(track),processingTrackState(project,track)].filter(Boolean).join(" · ");
function correctionDetails(review) {
    if(review?.accepted!==true)return '';
    const proposal=review.proposal??{};
    if(proposal.retry)return 'Tracking retried';
    return [proposal.invert?'Inverted':'',proposal.remove_drift?'Drift removed':'',
        proposal.gain>1?`Range +${Math.round((proposal.gain-1)*100)}%`:''].filter(Boolean).join(' · ')||'Automatic correction applied';
}
const COLORS = ["#75e2ba", "#dcadfa", "#78baf7", "#ffc07d"];
const EDGES = [[5,6],[5,7],[7,62],[6,8],[8,41],[5,9],[6,10],[9,10],[9,11],[11,13],[10,12],[12,14],[0,5],[0,6]];
const ANCHORS = {pelvis:[9,10],chest:[5,6],nose:[0],left_wrist:[62],right_wrist:[41]};
let project, history = [], currentMs = 0, dragging = null, bounds = [0, 1], videoURL;
let videoVariant="stabilized",videoMapping=null,videoOutput=null,mediaLoading=false,mediaRevision=0;
const localVideos={stabilized:null,original:null};
const localVideoFiles={stabilized:null,original:null};
let comparisonRevision=0, comparisonCache=null;
let deviceOutputCache=null;
let patternDraft=null, patternTimer=null;
let reductionDraft=null, normalizationDraft=null;
let normalizationMode='drift';
let sceneCuts=[],cutLoading=false,selectedCut=null;
let view = timelineView(1), scrollPosition = 0;
const curveLayers = new WeakMap();
const curveScales = new WeakMap(), sourceExtents = new WeakMap();
function sourceExtent(actions) {
    let saved=sourceExtents.get(actions);
    if(saved?.revision!==comparisonRevision){
        let low=0,high=100;for(const p of actions){low=Math.min(low,p.pos);high=Math.max(high,p.pos);}
        saved={revision:comparisonRevision,range:[low,high]};sourceExtents.set(actions,saved);
    }
    return saved.range;
}
function sourceScale(ranges) {
    let low=0,high=100;for(const range of ranges){low=Math.min(low,range[0]);high=Math.max(high,range[1]);}
    const step=Math.max(25,Math.ceil((high-low)/100)*25);
    return [Math.floor(low/step)*step,Math.ceil(high/step)*step];
}
function curveTicks([low,high]) {
    return [...new Set([0,100,...Array.from({length:5},(_,i)=>low+i*(high-low)/4)])].sort((a,b)=>a-b);
}
let sectionPreferences=[],sectionBlocks=[],sectionRanges=[],audioSourceSections=[];
let folderComparison=null,folderIssues=[];
const sectionSurfaces=new Map();
const viewKey = (()=>{const params=new URLSearchParams(location.search);return 's3f-timeline-view:'+(params.get('session')||params.get('project')||location.pathname);})();
function previewState() {return {...project.preview,beat_sound:$("beatSound").value,source_layout:$("sourceLayout").value,section_choices:sectionPreferences,sections_collapsed:$("sectionLane").classList.contains("collapsed"),device:$("device").value,device_layout:$("deviceLayout").value,device_corner:$("devicePanel").dataset.corner,device_position:devicePosition&&{...devicePosition},timeline_view:{...view},show_cuts:$("showSceneCuts").checked,main_collapsed:$("mainLane").classList.contains("collapsed"),wide_layout:$("wideLayout").checked,loop_selection:$("loopSelection").checked};}
$("outputProfile").replaceChildren(new Option("Off · authored only","none"),...DEVICE_PROFILES.map(p=>new Option(p.label,p.id)));
function deviceOutputControls() {
    const settings=project.device_output??deviceSettings();
    $("outputProfile").value=settings.profile;
    $("zoneMin").value=settings.zone_min_mm??"";$("zoneMax").value=settings.zone_max_mm??"";
    $("outputSpeed").value=settings.speed_mm_s??"";$("outputSetup").value=settings.setup??"";
    $("outputOverlay").checked=settings.show_curve!==false;
    $("deviceMotion").value=settings.preview==="adjusted"?"adjusted":"authored";
    const profile=DEVICE_PROFILES.find(p=>p.id===settings.profile);
    for(const id of ["zoneMin","zoneMax","outputSpeed","outputSetup","outputOverlay"])$(id).disabled=!profile;
    $("publishedSpeed").disabled=!profile?.speed.value;
    $("publishedSpeed").textContent=profile?.speed.value?`Use published ${profile.speed.value} mm/s`:"No published speed";
    $("outputEvidence").replaceChildren();
    if(profile){
        $("outputEvidence").append(`Travel: ${profile.travel.value??"unknown"}${profile.travel.value?" mm (published)":""}. User-entered limits and zones are unverified. `);
        if(profile.speed.source){const link=document.createElement("a");link.href=profile.speed.source;link.textContent="Profile source";link.target="_blank";link.rel="noopener noreferrer";$("outputEvidence").append(link,` · checked ${profile.speed.checked}.`);}
    }
}
function deviceOutputResult() {
    const settings=JSON.stringify(project.device_output);
    if(deviceOutputCache?.revision===comparisonRevision&&deviceOutputCache.settings===settings&&deviceOutputCache.script===project.scripts.L0)return deviceOutputCache.result;
    let result=null,error="";
    try{result=buildDeviceOutput(project);}catch(reason){error=reason.message;}
    deviceOutputCache={revision:comparisonRevision,settings,script:project.scripts.L0,result};
    $("downloadDevice").disabled=!result?.script;
    $("deviceMotion").querySelector('[value="adjusted"]').disabled=!result?.script;
    if(!result?.script)$("deviceMotion").value="authored";
    const peak=result?.before.peak_speed_mm_s.toFixed(1);
    $("outputStatus").textContent=error||(!result?"Choose a profile to compare stroke demands in physical units.":
        !result.script?`Main L0 peak demand: ${peak} mm/s. Enter a speed limit or explicitly use the published speed to generate a comparison.`:
        `L0 peak demand: ${peak} → ${result.after.peak_speed_mm_s.toFixed(1)} mm/s · limit ${result.limit.value} mm/s (${result.limit.status}) · over-limit segments ${result.before.over_limit_segments} → ${result.after.over_limit_segments} · ${result.changed_points} changed points · largest change ${result.max_change_mm.toFixed(2)} mm. Timestamps and holds retained; positions may change.`);
    return result;
}
function changeDeviceOutput(update) {
    if(!project)return;record();project.device_output=update({...deviceSettings(),...project.device_output});
    deviceOutputControls();dirty(false);render();
}
$("outputProfile").onchange=()=>changeDeviceOutput(()=>deviceSettings($("outputProfile").value));
for(const [id,key] of [["zoneMin","zone_min_mm"],["zoneMax","zone_max_mm"],["outputSpeed","speed_mm_s"]])$(id).onchange=()=>{
    const value=$(id).valueAsNumber;
    changeDeviceOutput(s=>({...s,[key]:Number.isFinite(value)?value:null,...(key==="speed_mm_s"?{speed_evidence:"assumed"}:{})}));
};
$("publishedSpeed").onclick=()=>changeDeviceOutput(s=>({...s,speed_mm_s:DEVICE_PROFILES.find(p=>p.id===s.profile)?.speed.value??null,speed_evidence:"published"}));
$("outputSetup").onchange=()=>changeDeviceOutput(s=>({...s,setup:$("outputSetup").value}));
$("outputOverlay").onchange=()=>changeDeviceOutput(s=>({...s,show_curve:$("outputOverlay").checked}));
$("deviceMotion").onchange=()=>changeDeviceOutput(s=>({...s,preview:$("deviceMotion").value}));
function saveView() {try{localStorage.setItem(viewKey+':'+project.metadata.source.path,JSON.stringify(view));}catch{/* Storage is optional in offline/private browsers. */}}
function restoreView(data, keep) {
    let saved=data.preview?.timeline_view;
    if(!document.getElementById('s3f-project')){try{saved=JSON.parse(localStorage.getItem(viewKey+':'+data.metadata.source.path))||saved;}catch{/* Use the default view. */}}
    view=timelineView(data.metadata.duration_ms,keep?view:saved||{start_ms:data.times_ms[0]});
}
function navigationControls() {
    const duration=project.metadata.duration_ms,span=view.span_ms;
    bounds=[view.start_ms,view.start_ms+span];
    $("zoomLevel").value=spanSlider(duration,span);
    const preset=[...$("zoom").options].find(o=>o.value!=="custom"&&Math.abs((Number(o.value)||duration)-span)<.01);
    $("zoom").value=preset?.value||"custom";
    $("zoomOut").disabled=span>=duration;$("zoomIn").disabled=span<=Math.min(250,duration);
    $("zoomSelection").disabled=project.timeline.selection[1]<=project.timeline.selection[0];
    $("followPlayhead").checked=view.follow;
    $("viewRange").textContent=`${formatTime(bounds[0],span<10000?3:0,duration>=3600000)} – ${formatTime(bounds[1],span<10000?3:0,duration>=3600000)}`;
    $("viewRange").dataset.start=String(bounds[0]);$("viewRange").dataset.end=String(bounds[1]);
    const scroll=$("timelineScroll"),width=scroll.clientWidth;
    // A virtual spacer keeps a native scrollbar without allocating a giant canvas.
    $("timelineScrollSpace").style.width=Math.min(4000000,Math.max(width,width*duration/span))+'px';
    const travel=scroll.scrollWidth-width;
    const target=duration>span?view.start_ms/(duration-span)*travel:0;
    if(Math.abs(scroll.scrollLeft-target)>.5)scroll.scrollLeft=target;
    scrollPosition=scroll.scrollLeft;
}
function changeView(next) {if(!project)return;view=timelineView(project.metadata.duration_ms,next);saveView();render();}
function zoomTimeline(span, anchor) {
    if(!project||dragging)return;
    const pointed=anchor!==undefined;
    anchor??=(currentMs>=bounds[0]&&currentMs<=bounds[1]?currentMs:(bounds[0]+bounds[1])/2);
    changeView(zoomView(project.metadata.duration_ms,{...view,follow:pointed?false:view.follow},span,anchor));
}
function scrollTimeline(start) {if(project&&!dragging)changeView(panView(project.metadata.duration_ms,view,start));}
function timelineWheel(event, canvas) {
    if(!project||dragging)return;
    const rect=canvas.getBoundingClientRect(),scale=event.deltaMode===1?16:event.deltaMode===2?rect.width:1;
    if(event.ctrlKey||event.metaKey){
        event.preventDefault();const fraction=Math.max(0,Math.min(1,(event.clientX-rect.left-42)/(rect.width-54)));
        zoomTimeline(view.span_ms*Math.exp(Math.max(-1,Math.min(1,event.deltaY*scale*.003))),view.start_ms+fraction*view.span_ms);
    }else if(event.shiftKey||Math.abs(event.deltaX)>Math.abs(event.deltaY)){
        event.preventDefault();scrollTimeline(view.start_ms+(event.deltaX||event.deltaY)*scale/Math.max(1,rect.width-54)*view.span_ms);
    }
}
let orbit = {yaw: .2, pitch: -.1, zoom: 1};
const deviceOrbit = {yaw: .62, pitch: .27, zoom: 1};
let deviceFitCache=null;
// Capture the untouched offline document before project installation updates its UI.
let standaloneTemplate = document.getElementById("s3f-project") ? document.documentElement.outerHTML : null;
const status = message => { $("status").textContent = message; };
async function motionAvailability(incoming) {
    const params=new URLSearchParams(location.search),owner=params.get('session');
    let connected=[];
    try{connected=(window.parent.s3fWorkspaceFrames?.()||[]).filter(page=>page.key.startsWith('timeline:')).map(page=>page.key.slice(9));}catch{}
    // The current workspace owns this choice. An old project's saved Timeline
    // link must not override a new Timeline node in the same workspace.
    const ids=connected.length?connected:[params.get('timeline')||incoming?.metadata?.processing_timeline?.session];
    for(const id of new Set(ids.filter(id=>/^[a-f0-9]{32}$/.test(id||'')))){
        const response=await fetch(`../timelines/${id}`,{cache:'no-store',signal:AbortSignal.timeout(8000)});
        if(response.status===404)continue;
        if(!response.ok)throw new Error('Could not check the current Timeline video. Reconnect ComfyUI and reopen this tab.');
        const state=await response.json();
        if(state.editor_session!==owner)continue;
        const name=state.info?.source?.path?.split('/').at(-1)||'this video';
        if(!state.project)return `Prepare ${name} in Timeline to open an audio and manual-pattern project. Tracking is optional. Your previous project's saved edits are kept.`;
        const sourceId=incoming?.metadata?.processing_timeline?.plan?.source_id;
        if(!sameVideoSource(incoming?.metadata?.source,state.info?.source)||(sourceId&&sourceId!==state.info.source_id))
            return `Waiting for the Motion Studio result for ${name}. Your previous project's saved edits are kept.`;
    }
    return null;
}
function waitForMotion(message) {
    video.pause();playingSelection=false;video.onloadedmetadata=null;video.removeAttribute('src');video.load();++mediaRevision;
    closeSceneCut();project=null;history=[];videoOutput=null;
    document.body.classList.add('waiting-for-workflow');$('workflowWaiting').hidden=false;
    $('workflowWaiting').querySelector('h2').textContent='Prepare this video for editing';
    $('workflowWaiting').querySelector('p').textContent=message;
    $('name').textContent='';$('undo').disabled=true;$('save').disabled=true;
}
function record() { history.push(JSON.stringify({scripts:project.scripts, config:project.config,references:project.references,metrics:project.metrics,timeline:timelineState(project),device_output:project.device_output,audio_patterns:project.audio_patterns})); if(history.length>40)history.shift(); $("undo").disabled=false; }
const session = editorSession({install, snapshot:()=>project?({...project,preview:previewState()}):null, status,
    validate:motionAvailability,waiting:waitForMotion,
    recovery:message=>{$('saveRecovery').hidden=!message;$('saveRecoveryMessage').textContent=message||'';},
    downloadDraft:json=>{
        const url=URL.createObjectURL(new Blob([json],{type:'application/json'})),a=document.createElement('a');
        a.href=url;a.download=`motion-draft-${new Date().toISOString().replaceAll(':','-')}.json`;a.click();
        setTimeout(()=>URL.revokeObjectURL(url),30000);
    },
});
for(const [id,action] of [['retrySave',()=>session?.flush()],['recoverSave',()=>session?.recover()]])$(id).onclick=async()=>{
    $('retrySave').disabled=$('recoverSave').disabled=true;
    try{await action();}catch(error){status(error.message);}
    finally{$('retrySave').disabled=$('recoverSave').disabled=false;}
};
const layoutKey="s3f-motion-wide-layout:1";
function restoreWideLayout(data) {
    let wide=data?.preview?.wide_layout;
    // Online layout follows this browser's preference; offline exports retain
    // the layout saved in that project without needing browser storage.
    if(!document.getElementById("s3f-project")||typeof wide!=="boolean"){
        try{const saved=JSON.parse(localStorage.getItem(layoutKey));if(typeof saved==="boolean")wide=saved;}catch{/* Storage is optional. */}
    }
    applyWideLayout(wide!==false);
}
function applyWideLayout(wide) {
    document.body.classList.toggle("wide-layout",wide);$("wideLayout").checked=wide;render();
}
$("wideLayout").onchange=()=>{
    const wide=$("wideLayout").checked;applyWideLayout(wide);
    try{localStorage.setItem(layoutKey,JSON.stringify(wide));}catch{/* Keep the working layout without storage. */}
    if(project)session?.changed();
};
restoreWideLayout();
const deviceLayoutKey="s3f-device-layout:1";
const deviceChoiceKey="s3f-preview-device:1";
let preferredDevice=null;
function restoreDeviceChoice(data) {
    try{const saved=localStorage.getItem(deviceChoiceKey);if(Object.hasOwn(DEVICE_INFO,saved))preferredDevice=saved;}catch{/* Keep this tab's choice when storage is unavailable. */}
    $("device").value=preferredDevice||(Object.hasOwn(DEVICE_INFO,data.preview?.device)?data.preview.device:"sr6");
}
let devicePosition=null,deviceDrag=null;
function deviceOverlayBounds() {
    const stage=$('videoDeviceStage').getBoundingClientRect(),panel=$('devicePanel').getBoundingClientRect();
    // Keep the overlay inside the image; playback controls sit below this stage.
    const maxX=Math.max(0,stage.width-panel.width-8),maxY=Math.max(0,stage.height-panel.height-8);
    return {stage,panel,minX:Math.min(8,maxX),minY:Math.min(8,maxY),maxX,maxY};
}
function placeDeviceOverlay() {
    const panel=$('devicePanel'),custom=!!devicePosition;
    $('deviceCustomPosition').hidden=!custom;$('deviceCorner').value=custom?'custom':panel.dataset.corner;
    if($('deviceLayout').value!=='overlay'||!custom){
        for(const key of ['left','top','right','bottom'])panel.style.removeProperty(key);
        return;
    }
    const {stage,minX,minY,maxX,maxY}=deviceOverlayBounds();
    if(!stage.width||!stage.height)return;
    Object.assign(panel.style,{left:`${minX+devicePosition.x*(maxX-minX)}px`,top:`${minY+devicePosition.y*(maxY-minY)}px`,right:'auto',bottom:'auto'});
}
function moveDeviceOverlay(left,top) {
    const {minX,minY,maxX,maxY}=deviceOverlayBounds();
    devicePosition={x:maxX>minX?Math.max(0,Math.min(1,(left-minX)/(maxX-minX))):0,
        y:maxY>minY?Math.max(0,Math.min(1,(top-minY)/(maxY-minY))):0};
    placeDeviceOverlay();
}
function saveDeviceLayout() {
    const layout=$('deviceLayout').value,corner=$('devicePanel').dataset.corner;
    try{localStorage.setItem(deviceLayoutKey,JSON.stringify({layout,corner,position:devicePosition}));}catch{/* Keep this tab's preference. */}
    if(project)session?.changed();
}
function applyDeviceLayout(layout,corner) {
    layout=['panels','beside','overlay'].includes(layout)?layout:'panels';
    corner=['bottom-right','bottom-left','top-right','top-left'].includes(corner)?corner:'bottom-right';
    const compact=layout!=='panels',panel=$('devicePanel');
    document.body.dataset.deviceLayout=layout;document.body.classList.toggle('device-compact',compact);
    panel.dataset.corner=corner;$('deviceLayout').value=layout;$('deviceCorner').value=corner;
    const parent=compact?$('videoDeviceStage'):document.querySelector('.stage');
    if(panel.parentElement!==parent){if(compact)parent.append(panel);else parent.insertBefore(panel,$('posePanel'));}
    $('deviceSettings').hidden=!compact;$('deviceSettings').setAttribute('aria-expanded','false');
    $('deviceOptions').hidden=compact;$('deviceCornerLabel').hidden=layout!=='overlay';
    $('deviceGrip').querySelector('h2').tabIndex=layout==='overlay'?0:-1;
    panel.classList.remove('show-settings');placeDeviceOverlay();render();
}
function restoreDeviceLayout(data) {
    let layout=data?.preview?.device_layout,corner=data?.preview?.device_corner,position=data?.preview?.device_position;
    if(!document.getElementById('s3f-project')||!layout){
        try{const saved=JSON.parse(localStorage.getItem(deviceLayoutKey));if(saved){layout=saved.layout||layout;corner=saved.corner||corner;position=saved.position;}}catch{/* Browser storage is optional. */}
    }
    devicePosition=position&&Number.isFinite(position.x)&&Number.isFinite(position.y)?{x:Math.max(0,Math.min(1,position.x)),y:Math.max(0,Math.min(1,position.y))}:null;
    applyDeviceLayout(layout,corner);
}
for(const id of ['deviceLayout','deviceCorner'])$(id).onchange=()=>{
    const corner=id==='deviceCorner'?$('deviceCorner').value:$('devicePanel').dataset.corner;
    if(id==='deviceCorner')devicePosition=null;
    applyDeviceLayout($('deviceLayout').value,corner);saveDeviceLayout();
};
$('deviceGrip').addEventListener('pointerdown',event=>{
    if(event.button!==0||deviceDrag||$('deviceLayout').value!=='overlay'||event.target.closest('button,input,select,label'))return;
    event.preventDefault();event.stopPropagation();
    const {panel,stage}=deviceOverlayBounds();
    deviceDrag={id:event.pointerId,x:event.clientX,y:event.clientY,left:panel.left-stage.left,top:panel.top-stage.top,moved:false};
    $('deviceGrip').querySelector('h2').focus({preventScroll:true});
    $('deviceGrip').setPointerCapture(event.pointerId);$('devicePanel').classList.add('dragging-device');
});
$('deviceGrip').addEventListener('pointermove',event=>{
    if(deviceDrag?.id!==event.pointerId)return;
    const dx=event.clientX-deviceDrag.x,dy=event.clientY-deviceDrag.y;
    if(!dx&&!dy)return;
    deviceDrag.moved=true;moveDeviceOverlay(deviceDrag.left+dx,deviceDrag.top+dy);
});
for(const type of ['pointerup','pointercancel','lostpointercapture'])$('deviceGrip').addEventListener(type,event=>{
    if(deviceDrag?.id!==event.pointerId)return;
    const moved=deviceDrag.moved;deviceDrag=null;$('devicePanel').classList.remove('dragging-device');
    if($('deviceGrip').hasPointerCapture(event.pointerId))$('deviceGrip').releasePointerCapture(event.pointerId);
    if(moved)saveDeviceLayout();
});
$('deviceGrip').addEventListener('keydown',event=>{
    if($('deviceLayout').value!=='overlay'||event.target.tagName!=='H2'||!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(event.key))return;
    event.preventDefault();event.stopPropagation();
    const {panel,stage}=deviceOverlayBounds(),step=event.shiftKey?40:10;
    moveDeviceOverlay(panel.left-stage.left+(event.key==='ArrowRight'?step:event.key==='ArrowLeft'?-step:0),
        panel.top-stage.top+(event.key==='ArrowDown'?step:event.key==='ArrowUp'?-step:0));saveDeviceLayout();
});
$('deviceSettings').onclick=()=>{
    const open=$('deviceOptions').hidden;$('deviceOptions').hidden=!open;
    $('deviceSettings').setAttribute('aria-expanded',String(open));$('devicePanel').classList.toggle('show-settings',open);render();
};
restoreDeviceLayout();
const deviceLayoutObserver=new ResizeObserver(()=>{placeDeviceOverlay();render();});
deviceLayoutObserver.observe($('videoDeviceStage'));deviceLayoutObserver.observe($('devicePanel'));
let fullscreenDocument=document;
try{if(window.parent!==window&&window.parent.location.origin===location.origin&&window.parent.location.pathname.endsWith("/workspace.html"))fullscreenDocument=window.parent.document;}catch{/* Other frames use their own document. */}
const fullscreenLabel=()=>{const active=!!fullscreenDocument.fullscreenElement;$("fullscreenLayout").textContent=active?"Exit full screen":"Full screen";$("fullscreenLayout").setAttribute("aria-pressed",String(active));render();};
$("fullscreenLayout").disabled=!fullscreenDocument.fullscreenEnabled;
$("fullscreenLayout").onclick=async()=>{
    try{if(fullscreenDocument.fullscreenElement)await fullscreenDocument.exitFullscreen();else await fullscreenDocument.documentElement.requestFullscreen();}
    catch{status("The browser declined full screen. Wide layout is still available.");}
};
fullscreenDocument.addEventListener("fullscreenchange",fullscreenLabel);

const floatingPanel=$("videoPanel");
let floatingRect=null, floatingDrag=null;
function placeFloatingVideo() {
    if(!floatingRect)return;
    const clamp=(value,low,high)=>Math.max(low,Math.min(high,value));
    const r=floatingRect;
    r.width=clamp(r.width,Math.min(260,innerWidth-16),innerWidth-16);
    r.height=clamp(r.height,Math.min(200,innerHeight-16),innerHeight-16);
    r.left=clamp(r.left,8,Math.max(8,innerWidth-r.width-8));r.top=clamp(r.top,8,Math.max(8,innerHeight-r.height-8));
    Object.assign(floatingPanel.style,Object.fromEntries(Object.entries(r).map(([key,value])=>[key,`${value}px`])));render();
}
$("floatVideo").onclick=()=>{
    const floating=!floatingPanel.classList.contains('floating');
    document.body.classList.toggle('video-floating',floating);floatingPanel.classList.toggle('floating',floating);
    $("floatVideo").textContent=floating?'Dock video':'Float video';$("floatVideo").setAttribute('aria-pressed',String(floating));$("videoResize").hidden=!floating;
    if(floating){const compact=$('deviceLayout').value!=='panels';floatingRect||={left:18,top:innerHeight-(compact?470:360),width:compact?640:420,height:compact?440:330};placeFloatingVideo();}
    else{floatingPanel.removeAttribute('style');render();}
};
for(const [id,resizePanel] of [['videoGrip',false],['videoResize',true]]){
    const handle=$(id);
    handle.addEventListener('pointerdown',event=>{
        if(event.button!==0||!floatingPanel.classList.contains('floating')||(!resizePanel&&event.target.closest('button,input,select,label')))return;
        event.preventDefault();floatingDrag={x:event.clientX,y:event.clientY,rect:{...floatingRect}};handle.setPointerCapture(event.pointerId);
    });
    handle.addEventListener('pointermove',event=>{
        if(!floatingDrag)return;const {rect,x,y}=floatingDrag;
        floatingRect=resizePanel?{...rect,width:rect.width+event.clientX-x,height:rect.height+event.clientY-y}:{...rect,left:rect.left+event.clientX-x,top:rect.top+event.clientY-y};placeFloatingVideo();
    });
    for(const type of ['pointerup','pointercancel','lostpointercapture'])handle.addEventListener(type,()=>{floatingDrag=null;});
    handle.addEventListener('keydown',event=>{
        if(!floatingPanel.classList.contains('floating')||!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(event.key)||(!resizePanel&&event.target.tagName!=='H2'))return;
        event.preventDefault();event.stopPropagation();
        const horizontal=event.key==='ArrowLeft'||event.key==='ArrowRight',key=resizePanel?(horizontal?'width':'height'):(horizontal?'left':'top');
        floatingRect[key]+=(event.key==='ArrowLeft'||event.key==='ArrowUp'?-1:1)*(event.shiftKey?40:10);placeFloatingVideo();
    });
}
window.addEventListener('resize',()=>{if(floatingPanel.classList.contains('floating'))placeFloatingVideo();});

let playingSelection=false;
function videoControls() {
    const duration=project?.metadata.duration_ms||0,ready=!!project&&!!video.getAttribute('src')&&video.readyState>0&&!mediaLoading;
    $('videoPlay').disabled=!ready;$('videoSeek').disabled=!ready||duration<=0;
    $('videoPlay').textContent=video.paused?'▶':'Ⅱ';$('videoPlay').setAttribute('aria-label',video.paused?'Play video':'Pause video');
    $('videoSeek').max=Math.max(1,duration);$('videoSeek').value=Math.max(0,Math.min(duration,currentMs));
    const time=formatTime(Math.max(0,currentMs)),total=formatTime(duration);
    $('videoTime').textContent=`${time} / ${total}`;$('videoSeek').setAttribute('aria-valuetext',`${time} of ${total}`);
    const silent=video.muted||video.volume===0;
    $('videoMute').textContent=silent?'Unmute':'Mute';$('videoMute').setAttribute('aria-label',silent?'Unmute video':'Mute video');
    $('videoMute').setAttribute('aria-pressed',String(silent));$('videoVolume').value=video.muted?0:video.volume;
    const fullscreen=document.fullscreenElement===$('videoPanel');
    $('videoFullscreen').disabled=!document.fullscreenEnabled;
    $('videoFullscreen').setAttribute('aria-label',fullscreen?'Exit video full screen':'Full screen video');
    $('videoFullscreen').title=fullscreen?'Exit video full screen':'Full screen video';
}
function toggleVideoPlayback() {
    if(!project||mediaLoading||!video.getAttribute('src')||!video.readyState)return;
    if(video.paused)video.play().catch(error=>status(error.message));else video.pause();
}
$('videoPlay').onclick=toggleVideoPlayback;video.addEventListener('click',toggleVideoPlayback);
$('videoSeek').oninput=()=>{if(!project||mediaLoading||!video.readyState)return;seek(Number($('videoSeek').value));};
$('videoMute').onclick=()=>{if(video.volume===0){video.volume=1;video.muted=false;}else video.muted=!video.muted;};
$('videoVolume').oninput=()=>{video.volume=Number($('videoVolume').value);video.muted=false;};
$('videoFullscreen').onclick=async()=>{
    try{if(document.fullscreenElement===$('videoPanel'))await document.exitFullscreen();else await $('videoPanel').requestFullscreen();}
    catch{status('The browser declined full screen. Float video is still available.');}
};
for(const event of ['play','pause','ended','volumechange','loadedmetadata','emptied','error'])video.addEventListener(event,videoControls);
document.addEventListener('fullscreenchange',()=>{videoControls();placeDeviceOverlay();render();});
videoControls();
function playbackRange() {
    if(!project)return null;
    const [a,b]=project.timeline.selection||[],start=Math.max(0,a),end=Math.min(project.metadata.duration_ms,b);
    return Number.isFinite(start)&&Number.isFinite(end)&&end-start>=1?[start,end]:null;
}
function playbackControls() {
    const range=playbackRange();$("playSelection").disabled=!range||!video.getAttribute('src')||mediaLoading;
    $("loopSelection").disabled=!range;
    $("loopSelection").parentElement.title=range?`Repeat ${formatTime(range[0],3)} – ${formatTime(range[1],3)}`:'Mark In and Out to loop a selection';
}
function enforcePlaybackRange(seconds, ended=false) {
    const range=playbackRange();
    if(!range||mediaLoading||video.seeking||(!$("loopSelection").checked&&!playingSelection)||(!ended&&video.paused))return false;
    const t=previewTimelineTime(seconds,videoVariant,videoMapping,project.metadata.source_origin_ms||0),[a,b]=range;
    if(!ended&&t>=a-.5&&t<b-.5)return false;
    const repeat=$("loopSelection").checked||t<a;
    if(!repeat){video.pause();playingSelection=false;}
    currentMs=repeat?a:b;video.currentTime=previewMediaTime(currentMs,videoVariant,videoMapping,project.metadata.source_origin_ms||0);
    if(repeat&&ended)video.play().catch(error=>status(error.message));
    render();return true;
}
$("playSelection").onclick=()=>{
    const range=playbackRange();if(!range)return;
    playingSelection=true;seek(range[0]);video.play().catch(error=>{playingSelection=false;status(error.message);});
};
$("loopSelection").onchange=()=>{if(project)session?.changed();enforcePlaybackRange(video.currentTime);};
// Frame callbacks drive the curves; a lightweight animation clock also checks
// the exact selection edge between video frames and at reduced playback rates.
let loopFrame=null;
function watchPlayback(){loopFrame=null;if(video.paused)return;enforcePlaybackRange(video.currentTime);loopFrame=requestAnimationFrame(watchPlayback);}
video.addEventListener('play',()=>{if(loopFrame===null)loopFrame=requestAnimationFrame(watchPlayback);});
video.addEventListener('pause',()=>{if(loopFrame!==null)cancelAnimationFrame(loopFrame);loopFrame=null;if(!video.ended)playingSelection=false;});
video.addEventListener('ended',()=>enforcePlaybackRange(video.currentTime,true));
fullscreenLabel();
function dirty(authored=true) { if(authored&&!locked()){const {track}=selected();if(track?.curve_actions)track.script={...track.script,actions:clampActions(track.curve_actions)};(track||project.timeline.main[$("axis").value]).edited=true;} project.manual_edits = true; session?.changed(); ++comparisonRevision; delete project.reference_comparison; status("Unsaved edits · download the project to keep them"); }
function videoAudioSource(){
    if(!project)return null;
    // Reference renders omit audio; their original source has the soundtrack.
    const variant=videoMapping?'original':videoVariant,file=localVideoFiles[variant];
    if(!file&&!videoOutput)return null;
    const offset=-previewMediaTime(0,variant,videoMapping,project.metadata.source_origin_ms||0)*1000;
    return {file,offset,variant,key:JSON.stringify([videoOutput,variant,offset,localVideos[variant]]),
        url:videoOutput?`../video/${encodeURIComponent(videoOutput)}/audio?variant=${variant}`:null};
}
async function readVideoAudio(signal){
    const source=videoAudioSource();if(!source)throw new Error('Open the source video in the preview first.');
    if(source.file)return {file:source.file,offset_ms:source.offset};
    const response=await fetch(source.url,{signal});
    if(!response.ok){
        const detail=await response.text();
        throw new Error(response.status===404?'Video audio is unavailable. Restart ComfyUI after updating, or choose a full-mix file.':detail||`Could not read video audio (${response.status}).`);
    }
    const start=Number(response.headers.get('X-S3F-Audio-Start-Ms')||0);
    if(!Number.isFinite(start))throw new Error('The video audio has invalid timing. Choose a full-mix file instead.');
    const name=decodeURIComponent(response.headers.get('X-S3F-Audio-Name')||'Video');
    return {file:new File([await response.blob()],`${name} · audio.wav`,{type:'audio/wav'}),offset_ms:source.offset+start};
}
const beats=audioLane({$,context:()=>({project,audio:project?.audio_patterns,revision:comparisonRevision,selection:project?.timeline.selection||[0,0],
    active:project?.timeline.active,selectionLane:project?.timeline.selection_lane,
    sources:audioSourceSections,cuts:sceneCuts,showCuts:$('showSceneCuts').checked,
    duration:roundEven(project?.metadata.duration_ms||1),bounds,now:currentMs,axis:$('axis').value,mainLocked:project?.timeline.main[$('axis').value]?.locked,videoAudioKey:videoAudioSource()?.key}),
    readVideoAudio,rulerTicks,formatTime,preferencesChanged:()=>{if(project)session?.changed();},
    change:audio=>{record();project.audio_patterns=audio;dirty(false);render();},
    selectRange:(start,end)=>{
        discardPattern();discardReduction();discardNormalization();closeSceneCut();project.timeline.active='main';project.timeline.selection_lane='audio';delete project.timeline.selection_track;
        project.timeline.selection=boundedSelection(project,start,end,'main');controls();render();
    },seek,render,wheel:timelineWheel,
    copyToMain:sections=>{
        const axis=$('axis').value,main=project.timeline.main[axis];
        if(main.locked)throw new Error(`Unlock Main ${axis} before copying an audio block.`);
        if(!sections.length)return;
        if(sections.some(s=>s.end>roundEven(project.metadata.duration_ms)))throw new Error('A selected block extends past the current video. Shorten its range first.');
        const blend=$('join').value==='blend'?$('blendMs').valueAsNumber:0;
        let result=project.scripts[axis].actions,patterns=main.patterns||[];
        // Build the whole transfer before recording one undo step or mutating Main.
        for(const section of sections){
            const actions=insertBeatSection(result,section,blend);
            patterns=rememberPattern(patterns,result,section.start,section.end,'Audio · '+section.summary);result=actions;
        }
        record();main.patterns=patterns;
        project.scripts[axis]={...project.scripts[axis],actions:result};main.edited=true;main.assembled=true;delete project.metrics?.[axis];
        project.timeline.active='main';discardPattern();discardReduction();discardNormalization();dirty(false);controls();render();
    }});
function videoChoices(){
    $("videoVariantLabel").hidden=!videoMapping;$("videoVariant").value=videoVariant;
    $("videoFile").parentElement.title=videoMapping?`Choose the ${videoVariant} video for this view`:"Choose the source video";
}
function loadPreviewVideo(resume=false){
    const url=localVideos[videoVariant]||(videoOutput?`../video/${encodeURIComponent(videoOutput)}?variant=${videoVariant}`:null);
    const revision=++mediaRevision;video.pause();mediaLoading=true;
    video.onloadedmetadata=()=>{
        if(revision!==mediaRevision)return;
        video.currentTime=previewMediaTime(currentMs,videoVariant,videoMapping,project.metadata.source_origin_ms||0);mediaLoading=false;
        if(resume)video.play().catch(error=>status(error.message));render();
    };
    if(url)video.src=url;
    else{video.removeAttribute("src");video.load();status(`Choose the ${videoVariant} video locally for this view`)}
}
async function loadVideoComparison(data,output){
    // Old cached projects can obtain their mapping without another pose extraction.
    if(videoMapping||!output||!data.metadata.source.path.endsWith("/stabilized.mp4"))return;
    try{
        const response=await fetch(`../video/${encodeURIComponent(output)}/reference`);
        if(!response.ok)return;
        const mapping=await response.json();if(project!==data||!mapping)return;
        videoMapping=mapping;data.metadata.reference_stabilization=mapping;videoChoices();render();
    }catch{/* Local file selection and stabilized playback remain available. */}
}
function install(data, keepPlayback=false, output=null) {
    const oldAxis=$("axis").value, previousMs=currentMs, hadVideo=!!video.getAttribute("src");
    if (data.schema !== "sam3d-funscript/1" || !data.scripts || !data.times_ms?.length) throw new Error("Unsupported project file");
    document.body.classList.remove("waiting-for-workflow");$("workflowWaiting").hidden=true;$("save").disabled=false;
    keepPlayback=!!(keepPlayback&&sameVideoSource(project?.metadata?.source,data.metadata.source));
    dragging=null;discardPattern();discardReduction();discardNormalization();
    if(!keepPlayback){video.pause();video.onloadedmetadata=null;video.removeAttribute("src");video.load();++mediaRevision;mediaLoading=false;
    for(const key of Object.keys(localVideos)){if(localVideos[key])URL.revokeObjectURL(localVideos[key]);localVideos[key]=null;localVideoFiles[key]=null;}
    videoURL=null;videoVariant="stabilized";videoMapping=null;}
    closeSceneCut();
    initializeTimeline(data);
    if(keepPlayback){
        const replacements=recreatedTrackChoices(data,project),follow=id=>replacements.get(id)||id;
        for(const key of ['active','selection_track','selection_lane'])if(data.timeline[key])data.timeline[key]=follow(data.timeline[key]);
        if(data.preview?.section_choices)data.preview={...data.preview,section_choices:[...new Set(data.preview.section_choices.map(follow))]};
    }
    restoreView(data,keepPlayback); project = data; history=[]; ++comparisonRevision; $("undo").disabled=true;
    document.body.classList.toggle('manual-project',!!data.metadata.manual_only);
    $('videoGrip').querySelector('h2').textContent=data.metadata.manual_only?'Source video':'Source & projected pose';
    sectionPreferences=Array.isArray(data.preview?.section_choices)?data.preview.section_choices:[];
    $("sourceLayout").value=data.preview?.source_layout==='rows'?'rows':'sections';
    $("sectionLane").classList.toggle('collapsed',!!data.preview?.sections_collapsed);
    restoreDeviceChoice(data);
    $("axis").replaceChildren(...Object.keys(data.scripts).map(axis => new Option(axis + " · " + ({L0:"stroke",L1:"surge",L2:"sway",R0:"twist",R1:"roll",R2:"pitch"}[axis]), axis)));
    $("name").textContent = data.metadata.source.path.split("/").at(-1);
    $("warnings").replaceChildren(...(data.warnings||[]).map(text=>{const li=document.createElement("li");li.textContent=text;return li;}));
    $("provenance").textContent = JSON.stringify({source:data.metadata.source,model:data.metadata.model,samples:data.times_ms.length,basis:data.metadata.basis,config:data.config},null,2);
    if(keepPlayback&&data.scripts[oldAxis])$("axis").value=oldAxis;
    videoOutput=output;videoMapping=data.metadata.reference_stabilization||videoMapping;
    if(videoMapping)data.metadata.reference_stabilization=videoMapping;videoChoices();
    sceneCuts=sceneCutTimes(data);$("showSceneCuts").checked=data.preview?.show_cuts!==false;
    $("loopSelection").checked=data.preview?.loop_selection===true;if(!keepPlayback)playingSelection=false;
    collapseLane($("mainLane"),!!data.preview?.main_collapsed);
    currentMs=keepPlayback?previousMs:data.times_ms[0]; buildTracks(); selectionControls(); controls(); deviceOutputControls(); render(); status("Project loaded · choose the matching source video");
    restoreWideLayout(data);restoreDeviceLayout(data);
    if(output&&(!keepPlayback||!hadVideo))loadPreviewVideo();
    restoreLinkedPlayhead();
    loadVideoComparison(data,output);
    refreshSceneCuts();
    try{window.parent.s3fFolderViewerReady?.(window);}catch{/* Standalone viewer. */}
}
function cutTimelineSessions() {
    const candidates=[new URLSearchParams(location.search).get("timeline"),project?.metadata.processing_timeline?.session];
    // Existing workspace tabs predate the explicit timeline link. Read only
    // same-origin connected pages; verify the source and editor owner below.
    try {
        for(const page of window.parent.s3fWorkspaceFrames?.()||[])
            if(page.key.startsWith("timeline:"))candidates.push(new URL(page.window.location.href).searchParams.get("session"));
        if(window.opener?.location.pathname.endsWith("/processing-timeline.html"))
            candidates.push(new URL(window.opener.location.href).searchParams.get("session"));
    }catch{/* Separate or closed workflow windows have no timeline link. */}
    return [...new Set(candidates.filter(id=>typeof id==="string"&&/^[a-f0-9]{32}$/.test(id)))];
}
async function refreshSceneCuts() {
    if(!project||cutLoading||document.getElementById("s3f-project"))return;
    const data=project,owner=new URLSearchParams(location.search).get("session");cutLoading=true;
    try {
        for(const id of cutTimelineSessions()){
            const response=await fetch(`../timelines/${encodeURIComponent(id)}`,{cache:"no-store",signal:AbortSignal.timeout(8000)});
            if(!response.ok)continue;
            const state=await response.json();
            if(project!==data)return;
            if(!sameVideoSource(data.metadata.source,state.info?.source))continue;
            if(owner?state.editor_session!==owner:state.project!==videoOutput)continue;
            const scan=state.scene_cuts?.source_id===state.info.source_id?state.scene_cuts:null;
            const changed=JSON.stringify(data.metadata.scene_cuts??null)!==JSON.stringify(scan);
            // A source snapshot may share this metadata object. The workspace
            // link belongs to the editor, not to its saved detection sources.
            data.metadata={...data.metadata,processing_timeline:{...data.metadata.processing_timeline,session:id}};
            if(changed){
                if(scan)data.metadata.scene_cuts=scan;else delete data.metadata.scene_cuts;
                sceneCuts=sceneCutTimes(data);session?.changed();render();
            }
            break;
        }
    }catch{/* Keep the saved markers available while ComfyUI is disconnected. */}
    finally{cutLoading=false;}
}
const editorVisible=()=>!document.hidden&&(window.parent.s3fFolderEditorVisible?.(window)??(!window.frameElement||!!window.frameElement.getClientRects().length));
setInterval(()=>{if(editorVisible()&&window.frameElement?.dataset.prefetch!=='true')refreshSceneCuts();},4000);
window.addEventListener('s3f-editor-visible',refreshSceneCuts);
window.addEventListener("focus",refreshSceneCuts);
$("showSceneCuts").onchange=()=>{if(project){session?.changed();render();}};
$("collapseMain").onclick=()=>{if(project){collapseLane($("mainLane"),!$("mainLane").classList.contains("collapsed"));session?.changed();render();}};
function visibleSceneCuts(start,end,width) {
    const [first,stop]=visibleRange(sceneCuts.length,i=>sceneCuts[i],start,end),result=[];
    let lastPixel=-Infinity;
    for(let i=first;i<stop;i++){
        const at=sceneCuts[i];if(at<start||at>end)continue;
        const pixel=Math.round((at-start)/Math.max(1,end-start)*width);
        if(pixel!==lastPixel){result.push(at);lastPixel=pixel;}
    }
    return result;
}
// The popup lives outside the scrolling tracks so its actions stay visible.
function closeSceneCut(focus=false) {
    const canvas=selectedCut?.canvas;selectedCut=null;$('sceneCutActions').hidden=true;
    if(focus&&canvas?.isConnected)canvas.focus({preventScroll:true});
}
function sceneCutScope(){
    const track=project.timeline.tracks.find(t=>t.id===selectedCut?.id);
    return track?trackCoverage(project,track):[0,roundEven(project.metadata.duration_ms)];
}
function sceneCutRange(direction){
    if(!selectedCut)return null;
    const shot=cutSideRange(sceneCuts,selectedCut.at,direction,0,project.metadata.duration_ms),scope=sceneCutScope();
    if(!shot)return null;
    const range=[Math.max(scope[0],roundEven(shot[0])),Math.min(scope[1],roundEven(shot[1]))];
    return range[1]>range[0]?range:null;
}
function renderSceneCutActions(){
    const menu=$('sceneCutActions');if(!selectedCut){menu.hidden=true;return;}
    const {at,canvas,id}=selectedCut,rect=canvas.getBoundingClientRect();
    const width=document.documentElement.clientWidth,heightLimit=document.documentElement.clientHeight;
    const list=id==='main'||canvas===$('sectionCurve')?null:$('tracks').getBoundingClientRect();
    if(!$('showSceneCuts').checked||!sceneCuts.includes(at)||!canvas.isConnected||rect.height===0||id!==project.timeline.active||at<bounds[0]||at>bounds[1]||
        rect.top+5<Math.max(0,list?.top||0)||rect.top+5>Math.min(heightLimit,list?.bottom??heightLimit)){
        closeSceneCut();return;
    }
    menu.hidden=false;
    const track=project.timeline.tracks.find(t=>t.id===id),[a,b]=project.timeline.selection,[low,high]=sceneCutScope();
    $('selectedSceneCutLabel').textContent=`Cut ${cutIndex(sceneCuts,at)+1} · ${formatTime(at,3)}`;
    $('sceneCutTrack').textContent=trackName(track)||`Main · ${$('axis').value}`;
    const outside=roundEven(at)<low||roundEven(at)>high;
    for(const name of ['sceneCutIn','sceneCutOut']){$(name).disabled=outside;$(name).title=outside?'This cut is outside the source track range.':'Use this cut boundary for the selection.';}
    for(const [name,direction]of [['sceneCutBefore',-1],['sceneCutAfter',1]])$(name).disabled=!sceneCutRange(direction);
    $('sceneCutPrevious').disabled=neighboringCut(sceneCuts,at,-1)===null;
    $('sceneCutNext').disabled=neighboringCut(sceneCuts,at,1)===null;
    $('sceneCutSelection').textContent=b>a?`Selection: ${formatTime(a,3)} – ${formatTime(b,3)}`:'Set In / Out, select a shot, or Shift-click another cut.';
    $('sceneCutScope').textContent=track?`Selection stays within this source: ${formatTime(low,3)} – ${formatTime(high,3)}.`:'Select between scene boundaries on the main timeline.';
    $('sceneCutFit').disabled=b<=a;$('sceneCutCopy').hidden=!track;
    const problem=track?selectionProblem(project,track):'';
    $('sceneCutCopy').disabled=!!problem;$('sceneCutCopy').title=problem||'Copy this source selection into all unlocked matching main axes.';
    const x=rect.left+42+(at-bounds[0])/Math.max(1,bounds[1]-bounds[0])*(rect.width-54),height=menu.offsetHeight;
    menu.style.left=`${Math.max(8,Math.min(width-menu.offsetWidth-8,x-menu.offsetWidth/2))}px`;
    const top=rect.top-8-height;
    menu.style.top=`${Math.max(8,Math.min(heightLimit-height-8,top>=8?top:rect.top+16))}px`;
}
function selectSceneCut(at,canvas,id,extend=false){
    if(!sceneCuts.includes(at))return;
    const anchor=selectedCut?.at;
    dragging=null;selectLane(id);selectedCut={at,canvas,id};
    seek(at);
    if(extend&&anchor!==undefined)setSelection(anchor,at);
    render();$('sceneCutActions').focus({preventScroll:true});
}
function navigateSceneCut(direction){
    if(!selectedCut)return;
    const {at,canvas,id}=selectedCut,next=neighboringCut(sceneCuts,at,direction);
    if(next===null)return;
    view=followView(project.metadata.duration_ms,view,next,true);
    selectSceneCut(next,canvas,id);
}
for(const [id,direction]of [['sceneCutPrevious',-1],['sceneCutNext',1]])$(id).onclick=()=>navigateSceneCut(direction);
for(const [id,direction]of [['sceneCutBefore',-1],['sceneCutAfter',1]])$(id).onclick=()=>{const range=sceneCutRange(direction);if(range)setSelection(...range);};
$('sceneCutIn').onclick=()=>$('markIn').click();$('sceneCutOut').onclick=()=>$('markOut').click();
$('sceneCutClose').onclick=()=>{closeSceneCut(true);render();};
$('sceneCutFit').onclick=()=>$('zoomSelection').click();
$('sceneCutCopy').onclick=()=>{if(selectedCut?.id!=='main')applySelection(false);};
document.addEventListener('pointerdown',event=>{
    if(selectedCut&&!event.target.closest('#sceneCutActions,#markIn,#markOut')&&event.target!==selectedCut.canvas){closeSceneCut();render();}
});
function selected() { return editProject(project,$("axis").value); }
function commitSelected(data,axis,track) {
    if(track){track.settings=data.config.axis_settings[axis];track.curve_actions=data.scripts[axis].actions;track.script={...data.scripts[axis],actions:clampActions(track.curve_actions)};track.metrics=data.metrics?.[axis];}
}
function locked(id=project.timeline.active) {return !!(id==="main"?project.timeline.main[$("axis").value]:project.timeline.tracks.find(t=>t.id===id))?.locked;}
function assembled() {return project.timeline.active==="main"&&project.timeline.main[$("axis").value].assembled;}
function controls() {
    const {data,axis,track}=selected(), s=data.config.axis_settings[axis];
    const manual=!!data.metadata.manual_only;
    const imageMotion=!!data.metadata.image_motion;
    for(const id of ['component','calibration','range','center'])$(id).parentElement.hidden=manual;
    for(const id of ['rebuild','autoFit','fitSelection'])$(id).hidden=manual;
    if(imageMotion){$('autoFit').hidden=true;$('fitSelection').hidden=true;$('calibration').parentElement.hidden=true;}
    for(const option of $('component').options){
        option.disabled=imageMotion&&option.value!=='0';
        option.textContent=imageMotion?(option.value==='0'?'Image measurement':'Unmeasured'):({'0':'Up','1':'Forward','2':'Left / right',auto:'Auto · 3D direction'}[option.value]);
    }
    const missing=missingLatestSources(project),addSource=defaultTrackSource(project,track);
    $('addTrack').disabled=!addSource;
    $('addTrack').title=addSource?'Add '+sourceChoices(project).find(s=>s.id===addSource)?.label:'No saved detection is available.';
    $('restoreLatest').hidden=!missing.length;
    $('restoreLatest').textContent=`Restore latest detections (${missing.length})`;
    if(track)project.timeline.selection_track=track.id;
    $("component").value=s.component; $("range").value=s.range; $("center").value=s.center; $("invert").checked=s.invert;
    $("unit").textContent=imageMotion?({rotation:'turns',scale:'log size ratio'}[data.metadata.image_motion.signal]||'image fraction'):axis.startsWith("R")?"degrees":"metres";
    $("calibration").value=s.calibration??"clip";
    for(const id of ["component","calibration","range","center","rebuild","autoFit"])$(id).disabled=assembled()||locked();
    calibrationControls();
    $("invert").disabled=locked();
    $("editing").textContent=track?`Editing ${trackName(track)} · ${axis}. Source edits are independent; apply a selection to update main.`:
        assembled()?"Editing main · assembled sections. Drag points to adjust joins, or calibrate a source track and apply it again.":`Editing main · ${axis}`;
    $("fitSelection").disabled=!track;
    if(track?.window)$("editing").textContent=`Editing ${trackName(track)} · ${axis} · local origin within ${track.window.map(t=>(t/1000).toFixed(3)).join("–")} s. Apply a selection to update main.`;
    if(locked())$("editing").textContent="Locked · curve, calibration and source are protected across reruns. Unlock this track to edit it.";
    else if(manual)$("editing").textContent=`Editing Main ${axis} · add audio or manual patterns, or edit points. Tracking is optional.`;
    $("lockMain").textContent=locked("main")?"Unlock":"Lock";$("lockMain").setAttribute("aria-pressed",String(locked("main")));
    const ref=project.references?.[$("axis").value];$("referenceOffset").disabled=!ref;$("referenceOffset").value=ref?.offset_ms||0;
    document.querySelectorAll(".track").forEach(row=>row.classList.toggle("selected",row.dataset.track===project.timeline.active));
    $("selectMain").textContent=`Main · ${$("axis").value} · export`;
    const main=project.timeline.main[$("axis").value];
    $("mainDescription").textContent=main.assembled?`${main.regions.length} source sections · device preview and exports follow main`:"Device preview and exported scripts follow this track";
    if(project.metadata.manual_only)$("mainDescription").textContent='Audio and manual patterns · device preview and exports follow Main';
    const sourceIds=new Set(main.assembled?main.regions.filter(r=>r.axis==='L0'&&r.end>r.start).map(r=>r.source):$('axis').value==='L0'?[main.source]:[]);
    const corrections=project.timeline.sources.filter(s=>sourceIds.has(s.id)).flatMap(s=>{
        const details=correctionDetails(s.data.metadata.motion_review);
        return details?[`${s.data.metadata.processing_region?.name||s.label}: ${details}`]:[];
    });
    $('mainCorrection').hidden=!corrections.length;
    $('mainCorrection').title=[...corrections,'Review the corrected sections against the video.'].join('\n');
    selectionControls();
    sectionControls();
}
function calibrationControls() {
    const {data,axis}=selected();
    const automatic=$("component").value==="auto";
    const adaptive=automatic&&$("calibration").value==="adaptive"&&data.config.axis_settings[axis].auto_fit;
    $("calibration").disabled=assembled()||locked()||!automatic;
    $("autoFit").textContent=automatic?"Auto fit selected axis":"Fit selected component";
    $("autoFit").title=automatic?"Fit direction, origin and range using the selected mode. Keeps Invert and other axes.":"Keep the chosen direction and fit its range and center across this source track. Uses cached motion; replaces edits on this curve. Keeps Invert and other axes.";
    $("rangeLabel").textContent=adaptive?"Local full-scale range":"Full-scale range";
    for(const id of ["range","center"])$(id).disabled=assembled()||locked()||adaptive;
}
function selectLane(id) {
    if(!project)return;
    if(id!==project.timeline.active)discardPattern("Track changed. Preview on this curve before applying.");
    if(selectedCut&&selectedCut.id!==id)closeSceneCut();
    if(id!=='main')sectionPreferences=[id,...sectionPreferences.filter(choice=>choice!==id)];
    project.timeline.active=id;controls();render();session?.changed();
}
function repairableGaps(track) {
    if(!track||track.locked||track.axis!=='L0')return [];
    const data=trackProject(project,track);
    if(!data.metadata.image_motion)return [];
    const bounds=trackCoverage(project,track),selection=project.timeline.selection;
    const scope=project.timeline.selection_lane===track.id&&selection[1]>selection[0]?selection:bounds;
    const gaps=trackingGaps(data.times_ms,data.valid,data.segments,{bounds,
        cuts:[...sceneCutTimes(project),...sceneCuts],inferred:data.metadata.image_motion.inferred_ranges||[]})
        .filter(g=>g.start>=scope[0]&&g.end<=scope[1]);
    return heldTrackingGaps(data.scripts[track.axis].actions,gaps,track.patterns);
}
function repairTrack(track) {
    const gaps=repairableGaps(track);if(!gaps.length)return;
    try{
        const data=trackProject(project,track),axis=track.axis;
        const result=repairTrackingGaps(data.scripts[axis].actions,gaps);
        if(!result.repaired.length){status('No gaps repaired: '+result.skipped.map(g=>g.reason).join(' '));return;}
        selectLane(track.id);record();
        for(const gap of result.repaired)track.patterns=rememberPattern(track.patterns||[],data.scripts[axis].actions,gap.start,gap.end,'Repaired tracking gap');
        data.scripts[axis]={...data.scripts[axis],actions:result.actions};delete data.metrics?.[axis];
        commitSelected(data,axis,track);discardPattern();discardReduction();discardNormalization();
        buildTracks();dirty();controls();render();
        status(`Repaired ${result.repaired.length} tracking gap${result.repaired.length===1?'':'s'}${result.skipped.length?` · ${result.skipped.length} left unchanged`:''}. Estimated motion: review, then copy to Main. Undo restores the curve.`);
    }catch(error){status(error.message);}
}
function collapseLane(row, collapsed) {
    row.classList.toggle("collapsed",collapsed);
    const button=row.querySelector(".collapse-track");
    button.textContent=collapsed?"▸":"▾";button.setAttribute("aria-expanded",String(!collapsed));
    button.title=collapsed?"Expand track":"Collapse track";
    button.setAttribute("aria-label",button.title);
    if(project){
        const track=project.timeline.tracks.find(t=>t.id===row.dataset.track);
        if(track)track.collapsed=collapsed;
        else project.preview={...project.preview,main_collapsed:collapsed};
    }
}
function selectionControls() {
    [$("selectionStart").value,$("selectionEnd").value]=project.timeline.selection.map(t=>(t/1000).toFixed(3));
    const track=selectionTrack(project),problem=selectionProblem(project,track);
    const describe=source=>{
        const axes=trackCopyAxes(project,source);
        return `${axes.updated.join(", ")} → matching main axes${axes.locked.length?` · Locked: ${axes.locked.join(", ")} (kept)`:""}`;
    };
    $("applySection").disabled=!!problem;$("applySection").title=problem||describe(track);
    $("promoteTrack").disabled=!!selectionProblem(project,track,true);
    $("promoteTrack").title=selectionProblem(project,track,true)||describe(track);
    $("selectTrack").disabled=!track;
    $("selectionStatus").textContent=problem||(track?`Copy source: ${trackName(track)} · ${describe(track)}`:"");
    const selectedCurve=selected(),range=project.timeline.selection;
    const scope=selectedCurve.track?trackCoverage(project,selectedCurve.track):[0,roundEven(project.metadata.duration_ms)];
    $("smoothSelection").disabled=locked()||range[1]<=range[0]||range[0]<scope[0]||range[1]>scope[1];
    $("smoothTarget").textContent=`${trackName(selectedCurve.track)||"Main"} · ${selectedCurve.axis}${locked()?" · locked":" · selected range only"}`;
    patternControls();reductionControls();normalizationControls();
    const tracks=new Map(project.timeline.tracks.map(t=>[t.id,t]));
    for(const row of $("tracks").children){
        row.classList.toggle("copy-source",row.dataset.track===track?.id);
        const source=tracks.get(row.dataset.track),button=row.querySelector(".copy-selection");
        const reason=selectionProblem(project,source);button.disabled=!!reason;button.title=reason||describe(source);
        const label="Copy selection · all axes";if(button.textContent!==label)button.textContent=label;
        const repair=row.querySelector('.repair-gaps'),gaps=repairableGaps(source);
        repair.disabled=!gaps.length;repair.hidden=!sourceProject(project,source.source).metadata.image_motion||source.axis!=='L0';
        repair.title=source.locked?'Unlock this curve before repairing gaps.':gaps.length?
            `Repair ${gaps.length} recorded tracking loss${gaps.length===1?'':'es'} using nearby rhythm or a short local motion bridge. Complete gaps inside the selected range, or the whole track if no range is selected. Undo restores the curve.`:
            'No unrepaired held tracking gaps in this range. Select the whole gap, including its observed endpoints.';
    }
}
function setSelection(start,end) {
    $("selectionToolStatus").textContent="Delete connects the remaining points; Repair previews nearby motion.";
    discardPattern("Range changed. Preview before applying.");
    project.timeline.selection_lane=project.timeline.active;
    project.timeline.selection=boundedSelection(project,start,end);
    selectionControls();render();
}
function buildTracks() {
    closeSceneCut();
    sectionSurfaces.clear();
    $("tracks").replaceChildren();
    for(const track of project.timeline.tracks){
        const row=document.createElement("div");row.className="track";row.dataset.track=track.id;
        const head=document.createElement("div");head.className="track-head";
        const collapse=document.createElement("button");collapse.className="collapse-track";
        collapse.onclick=()=>{collapseLane(row,!track.collapsed);session?.changed();render();};
        const select=document.createElement("button");select.className="track-select";select.textContent="Edit";select.onclick=()=>selectLane(track.id);
        const name=document.createElement("input");name.type="text";name.className="track-name";name.value=trackName(track);name.setAttribute("aria-label","Track name");
        name.onchange=()=>{if(track.locked)return;record();track.custom_name=true;track.name=name.value.trim()||"Source track";dirty(false);controls();render();};
        const source=document.createElement("select");source.className="track-source";source.setAttribute("aria-label","Anchor project");
        const choices=sourceChoices(project);
        for(const current of [true,false]){
            const entries=choices.filter(s=>s.current===current);if(!entries.length)continue;
            const group=document.createElement("optgroup");group.label=current?"Latest inputs":"Saved versions used in this timeline";
            group.append(...entries.map(s=>new Option(s.label,s.id)));source.append(group);
        }
        source.value=track.source;
        const axis=document.createElement("select");axis.className="track-axis";axis.setAttribute("aria-label","Source axis");
        const axes=()=>{axis.replaceChildren(...Object.keys(sourceProject(project,source.value).scripts).map(a=>new Option(a,a)));axis.value=track.axis;};axes();
        source.onchange=()=>{if(track.locked)return;record();assignTrack(project,track,source.value,axis.value);project.timeline.active=track.id;buildTracks();dirty();controls();render();};
        axis.onchange=()=>{if(track.locked)return;record();assignTrack(project,track,source.value,axis.value);project.timeline.active=track.id;buildTracks();dirty();controls();render();};
        const remove=document.createElement("button");remove.className="remove-track";remove.textContent="Remove";
        remove.onclick=()=>{if(track.locked)return;record();project.timeline.tracks=project.timeline.tracks.filter(t=>t!==track);if(project.timeline.active===track.id)project.timeline.active="main";buildTracks();dirty(false);controls();render();};
        const sourceLabel=document.createElement("label");sourceLabel.append("Source project ",source);
        const sourceSettings=document.createElement("details");sourceSettings.className="track-source-settings";
        const sourceSummary=document.createElement("summary");sourceSummary.textContent="Change source…";sourceSettings.append(sourceSummary,sourceLabel);
        const axisLabel=document.createElement("label");axisLabel.append("Axis ",axis);
        const lock=document.createElement("button");lock.className="track-lock";lock.title="Protect this curve and calibration across edits and reruns. Unlock explicitly to edit.";lock.textContent=track.locked?"Unlock":"Lock";lock.setAttribute("aria-pressed",String(!!track.locked));lock.onclick=()=>toggleLock(track);
        const copy=document.createElement("button");copy.className="copy-selection";copy.onclick=()=>{selectLane(track.id);applySelection(false);};
        const range=document.createElement("button");range.className="select-track-range";range.textContent="Select range";
        range.title="Select exactly this source's available range";
        range.onclick=()=>{selectLane(track.id);setSelection(...trackCoverage(project,track));};
        const badge=document.createElement("span");badge.className="copy-source-badge";badge.textContent="Copy source";
        const repair=document.createElement('button');repair.className='repair-gaps';repair.textContent='Repair gaps';repair.onclick=()=>repairTrack(track);
        for(const input of [name,source,axis,remove])input.disabled=!!track.locked;
        const result=document.createElement("span");result.className="track-result";result.textContent=processingTrackState(project,track);result.hidden=!result.textContent;result.dataset.current=String(result.textContent==='Latest detection');
        result.title=result.textContent==='Previous detection'?'An older result kept for your edits. Use Show latest detection to review the rebuilt zone.':'The latest result from the current processing plan.';
        head.append(collapse,select,lock,name,result,sourceSettings,axisLabel,range,repair,copy,badge,remove);
        if(track.patterns?.some(p=>p.name==='Repaired tracking gap')){const flag=document.createElement('span');flag.className='curve-correction';flag.textContent='Gaps repaired · Review';flag.title='Estimated from surrounding motion. Original tracking-loss shading is retained.';repair.after(flag);}
        const correction=track.axis==='L0'?correctionDetails(sourceProject(project,track.source).metadata.motion_review):'';
        if(correction){const flag=document.createElement('span');flag.className='curve-correction';flag.textContent='Auto-corrected · Review';flag.title=`${correction}\nReview this curve against the video.`;result.after(flag);}
        const candidate=sourceProject(project,track.source).metadata.automatic_candidate;
        if(candidate){const review=document.createElement('span');review.className='automatic-review';review.textContent=candidate.review.length?'Needs review':'Auto candidate';review.title=candidate.review.join(' · ')||'Suggested from crop coverage and usable movement. Review the pose and curve before keeping it.';head.append(review);}
        if(track.window){const scope=document.createElement("span");scope.className="track-scope";scope.textContent=`${track.window.map(t=>(t/1000).toFixed(3)).join("–")} s · local fit`;head.append(scope);}
        const canvas=document.createElement("canvas");canvas.tabIndex=0;canvas.dataset.track=track.id;canvas.setAttribute("aria-label",`${trackName(track)} motion timeline`);
        row.append(head,canvas);$("tracks").append(row);collapseLane(row,!!track.collapsed);bindCurve(canvas,track.id);
    }
}
function sectionControls() {
    const compact=$('sourceLayout').value==='sections',tracks=project.timeline.tracks;
    const current=tracks.find(t=>t.id===project.timeline.active)||selectionTrack(project)||tracks.find(t=>processingTrackState(project,t)==='Latest detection')||tracks[0];
    const byId=new Map(tracks.map(t=>[t.id,t])),sources=new Map(project.timeline.sources.map(s=>[s.id,s]));
    const isPrevious=t=>processingTrackState(project,t)==='Previous detection';
    const allRanges=tracks.map(t=>{const [start,end]=trackCoverage(project,t);return {id:t.id,start,end};}).sort((a,b)=>a.start-b.start||a.end-b.end);
    const available=allRanges.filter(r=>!isPrevious(byId.get(r.id)));
    const visibleRanges=visibleTrackRanges(project,current?.id);
    if(current)sectionPreferences=[current.id,...sectionPreferences.filter(id=>id!==current.id&&tracks.some(t=>t.id===id))];
    const preferred=[...sectionPreferences.filter(id=>!isPrevious(byId.get(id))||id===current?.id),...available.map(r=>r.id)];
    sectionBlocks=motionSections(visibleRanges,preferred);
    $('tracks').classList.toggle('sections-view',compact);
    document.body.classList.toggle('source-sections',compact);
    $('sectionControls').hidden=!compact;$('sectionLane').hidden=!compact||(!tracks.length&&!audioSyncRegions(project).length);
    for(const row of $('tracks').children)row.classList.toggle('section-current',row.dataset.track===current?.id);
    const grouped=new Map();
    for(const r of visibleRanges){const key=`${r.start}:${r.end}`,old=grouped.get(key);
        if(!old||r.id===current?.id||old.id!==current?.id&&preferred.indexOf(r.id)>=0&&(preferred.indexOf(old.id)<0||preferred.indexOf(r.id)<preferred.indexOf(old.id)))grouped.set(key,r);
    }
    sectionRanges=[...grouped.values()];
    const zoneLabel=t=>sources.get(t.source)?.data?.metadata?.processing_region?.name||trackName(t);
    audioSourceSections=sectionBlocks.map(b=>({...b,label:zoneLabel(byId.get(b.id))}));
    $('sectionTrack').replaceChildren(...sectionRanges.map(r=>new Option(`${formatTime(r.start,2)}–${formatTime(r.end,2)} · ${zoneLabel(byId.get(r.id))}`,r.id)));
    $('sectionTrack').value=current?.id||'';
    $('sectionTrack').disabled=!tracks.length;
    const range=allRanges.find(r=>r.id===current?.id);
    const alternatives=range?allRanges.filter(r=>r.start<range.end&&r.end>range.start):[];
    const latest=alternatives.filter(r=>!isPrevious(byId.get(r.id))),previous=alternatives.filter(r=>isPrevious(byId.get(r.id)));
    const anchorLabel=r=>{const t=byId.get(r.id),source=sources.get(t.source),config=source?.data?.config,region=source?.data?.metadata?.processing_region;
        return region?`Person ${config.target_person} · ${config.target_anchor.replaceAll('_',' ')} · ${t.axis}${source.data.metadata.automatic_candidate?.suggested?' · suggested':''}${t.window?' · local fit':''}`:trackDescription(t);};
    const groups=[];
    for(const [label,entries] of [['Latest detections',latest]])if(entries.length){const group=document.createElement('optgroup');group.label=label;group.append(...entries.map(r=>new Option(anchorLabel(r),r.id)));groups.push(group);}
    $('sectionAnchor').replaceChildren(...groups);
    if(current&&isPrevious(current))$('sectionAnchor').prepend(new Option('Viewing a previous detection',''));
    $('sectionAnchor').value=current&&!isPrevious(current)?current.id:'';
    $('sectionAlternatives').hidden=!range;
    $('sectionPrevious').replaceChildren(new Option('Choose a previous detection…',''),...previous.map(r=>new Option(`${anchorLabel(r)} · previous${byId.get(r.id).locked?' · locked':''}`,r.id)));
    $('sectionPrevious').value=current&&isPrevious(current)?current.id:'';
    $('sectionHistory').hidden=!previous.length;
    $('sectionHistory').querySelector('summary').textContent=`Previous detections (${previous.length})`;
    const newest=latestTrack(project,current);
    $('latestDetection').hidden=!current||!isPrevious(current)||newest.id===current.id;
    $('latestDetection').dataset.track=newest?.id||'';
    $('previousSection').disabled=!range||!sectionRanges.some(r=>r.start<range.start);
    $('nextSection').disabled=!range||!sectionRanges.some(r=>r.start>range.start);
    const collapsed=$('sectionLane').classList.contains('collapsed');
    $('collapseSections').textContent=collapsed?'Expand sections':'Collapse sections';
    $('collapseSections').setAttribute('aria-expanded',String(!collapsed));
}
function chooseSection(id, whole=true) {
    const track=project?.timeline.tracks.find(t=>t.id===id);if(!track)return;
    selectLane(id);
    const [start,end]=trackCoverage(project,track);
    if(whole)setSelection(start,end);else setSelection(...project.timeline.selection);
    if(end<=bounds[0]||start>=bounds[1])changeView(panView(project.metadata.duration_ms,view,start));
    if(currentMs<start||currentMs>=end)seek(start);
    session?.changed();
}
$('sourceLayout').onchange=()=>{if(!project)return;closeSceneCut();dragging=null;sectionControls();session?.changed();render();};
$('sectionTrack').onchange=()=>chooseSection($('sectionTrack').value);
$('sectionAnchor').onchange=()=>chooseSection($('sectionAnchor').value,false);
$('sectionPrevious').onchange=()=>chooseSection($('sectionPrevious').value,false);
$('latestDetection').onclick=()=>chooseSection($('latestDetection').dataset.track,false);
for(const [name,direction] of [['previousSection',-1],['nextSection',1]])$(name).onclick=()=>{
    const current=sectionRanges.find(r=>r.id===$('sectionTrack').value);if(!current)return;
    const candidates=sectionBlocks.filter(r=>direction<0?r.start<current.start:r.start>current.start);
    const next=direction<0?candidates.at(-1):candidates[0];if(next)chooseSection(next.id);
};
$('collapseSections').onclick=()=>{if(!project)return;closeSceneCut();$('sectionLane').classList.toggle('collapsed');sectionControls();session?.changed();render();};
let sectionLabelKey='';
function drawSections() {
    if($('sectionLane').hidden)return;
    const canvas=$('sectionCurve'),collapsed=$('sectionLane').classList.contains('collapsed');
    const [ctx,w,h]=resize(canvas,collapsed?[$('sectionLabels').clientWidth,190]:undefined),dpr=devicePixelRatio||1;
    const visible=sectionBlocks.filter(b=>b.end>bounds[0]&&b.start<bounds[1]);
    const tracks=new Map(project.timeline.tracks.map(t=>[t.id,t]));
    const scale=sourceScale(visible.map(b=>{const t=tracks.get(b.id);return sourceExtent(t.curve_actions??t.script.actions);}));
    curveScales.set(canvas,scale);
    const x=t=>42+(t-bounds[0])/(bounds[1]-bounds[0])*(w-54),y=p=>h-25-(p-scale[0])/(scale[1]-scale[0])*(h-40);
    const audioZones=audioSyncRegions(project).filter(r=>r.end_ms>bounds[0]&&r.start_ms<bounds[1]);
    const labelKey=JSON.stringify([bounds,w,visible,audioZones,project.timeline.active,visible.map(b=>[trackDescription(tracks.get(b.id)),tracks.get(b.id).axis,tracks.get(b.id).locked])]);
    if(labelKey!==sectionLabelKey){
        sectionLabelKey=labelKey;$('sectionLabels').replaceChildren();
        for(const block of visible){
            const track=tracks.get(block.id),button=document.createElement('button');
            const left=Math.max(42,x(block.start)),right=Math.min(w-12,x(block.end));
            button.className='section-block';button.dataset.track=track.id;
            button.textContent=`${track.locked?'🔒 ':''}${trackDescription(track)} · ${track.axis}${block.choices.length>1?` · ${block.choices.length} choices`:''}`;
            button.title=`${button.textContent} · ${formatTime(block.start,3)}–${formatTime(block.end,3)} · Click to select this section`;
            button.style.left=`${left}px`;button.style.width=`${Math.max(1,right-left)}px`;
            button.setAttribute('aria-pressed',String(project.timeline.active===track.id));
            button.onclick=()=>chooseSection(track.id);$('sectionLabels').append(button);
        }
        for(const region of audioZones){
            const label=document.createElement('span'),left=Math.max(42,x(region.start_ms)),right=Math.min(w-12,x(region.end_ms));
            label.className='section-block audio-sync-zone';label.textContent='Audio sync';
            label.title=`Audio sync · ${formatTime(region.start_ms,3)}–${formatTime(region.end_ms,3)} · No tracking; fill later`;
            label.style.left=`${left}px`;label.style.width=`${Math.max(1,right-left)}px`;
            $('sectionLabels').append(label);
        }
    }
    if(collapsed)return;
    ctx.fillStyle='#111e28';ctx.fillRect(42,10,w-54,h-35);
    const painted=new Set();
    for(const block of visible){
        const track=tracks.get(block.id);let surface=sectionSurfaces.get(track.id);
        if(!surface){surface=document.createElement('canvas');surface.dataset.track=track.id;sectionSurfaces.set(track.id,surface);}
        if(!painted.has(track.id)){
            drawCurve(surface,trackProject(project,track),track.axis,false,track.id===project.timeline.active,trackCoverage(project,track),[w,h],scale);
            painted.add(track.id);
        }
        const left=Math.max(42,x(block.start)),right=Math.min(w-12,x(block.end));
        ctx.fillStyle=track.id===project.timeline.active?'#203e4b':'#192d39';ctx.fillRect(left,10,right-left,h-35);
        ctx.drawImage(surface,left*dpr,10*dpr,(right-left)*dpr,(h-35)*dpr,left,10,right-left,h-35);
        ctx.strokeStyle=track.id===project.timeline.active?'#75e2ba':'#4b677d';ctx.lineWidth=1;
        ctx.strokeRect(left+.5,10.5,Math.max(0,right-left-1),h-36);
    }
    drawAudioSync(ctx,w,h);
    // One shared ruler and cut guide, including unprocessed gaps.
    ctx.font='11px system-ui';ctx.fillStyle='#8197ab';
    for(const p of curveTicks(scale))ctx.fillText(p,9,y(p)+4);
    for(const tick of rulerTicks(...bounds,w-54,project.metadata.duration_ms)){
        ctx.fillText(tick.label,Math.max(42,Math.min(w-12-ctx.measureText(tick.label).width,x(tick.time)-ctx.measureText(tick.label).width/2)),h-6);
    }
    ctx.save();ctx.beginPath();ctx.rect(42,0,w-54,h-25);ctx.clip();
    if($('showSceneCuts').checked)for(const t of visibleSceneCuts(...bounds,(w-54)/8)){
        const px=x(t);ctx.setLineDash([2,5]);line(ctx,[px,10],[px,h-25],'#d9c57e66',1);ctx.setLineDash([]);
        ctx.fillStyle=selectedCut?.at===t?'#ffe0a8':'#d9c57e';ctx.beginPath();ctx.moveTo(px,1);ctx.lineTo(px+4,5);ctx.lineTo(px,9);ctx.lineTo(px-4,5);ctx.closePath();ctx.fill();
    }
    line(ctx,[x(currentMs),10],[x(currentMs),h-25],'#f0f5fa',1);ctx.restore();
    for(const id of sectionSurfaces.keys())if(!painted.has(id))sectionSurfaces.delete(id);
}
function resize(canvas, size) {
    const rect=size?{width:size[0],height:size[1]}:canvas.getBoundingClientRect(), dpr=devicePixelRatio||1;
    const w=Math.max(1,Math.round(rect.width*dpr)),h=Math.max(1,Math.round(rect.height*dpr));
    if(canvas.width!==w||canvas.height!==h){canvas.width=w;canvas.height=h;}
    const ctx=canvas.getContext("2d");ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,rect.width,rect.height);
    return [ctx,rect.width,rect.height];
}
function sampleIndex(data=project) {
    let low=0,high=data.times_ms.length-1;
    while(high-low>1){const mid=(low+high)>>1;if(data.times_ms[mid]<=currentMs)low=mid;else high=mid;}
    return Math.abs(data.times_ms[low]-currentMs)<Math.abs(data.times_ms[high]-currentMs)?low:high;
}
const finitePoint = point => point && point.every(Number.isFinite);
function line(ctx,a,b,color,width=2) {ctx.strokeStyle=color;ctx.lineWidth=width;ctx.beginPath();ctx.moveTo(...a);ctx.lineTo(...b);ctx.stroke();}
function drawOverlay(index, project) {
    const [ctx,w,h]=resize($("overlay"));
    const original=videoVariant==="original"&&videoMapping;
    const [ih,iw]=original?videoMapping.image_size:project.metadata.image_size;
    const [poseHeight,poseWidth]=project.metadata.image_size;
    const scale=Math.min(w/iw,h/ih),ox=(w-iw*scale)/2,oy=(h-ih*scale)/2;
    const pixel=(p,t=currentMs)=>{const q=original?originalPixel(videoMapping,p,t):p;return [q[0]*scale+ox,q[1]*scale+oy]};
    (project.pixels?.[index]||[]).forEach((person,slot)=>{
        for(const [a,b] of EDGES) if(finitePoint(person[a])&&finitePoint(person[b])) line(ctx,pixel(person[a]),pixel(person[b]),COLORS[slot%COLORS.length]);
        const roi=project.metadata.mask_boxes?.[index]?.[slot]||project.metadata.rois?.[slot];
        if(roi){const [x,y]=pixel([roi[0]*poseWidth,roi[1]*poseHeight]);ctx.strokeStyle=COLORS[slot%COLORS.length];ctx.strokeRect(x,y,roi[2]*poseWidth*scale,roi[3]*poseHeight*scale);ctx.fillStyle=ctx.strokeStyle;ctx.fillText(`${project.metadata.mask_video?"Mask person":"ROI"} ${slot}`,x+6,y+15);}
    });
    const slot=project.config.target_person,joints=project.anchor_indices?.target||ANCHORS[project.config.target_anchor];
    const pointAt=i=>{const points=joints.map(j=>project.pixels?.[i]?.[slot]?.[j]);if(!points.every(finitePoint))return null;return pixel([points.reduce((s,p)=>s+p[0],0)/points.length,points.reduce((s,p)=>s+p[1],0)/points.length],i===index?currentMs:project.times_ms[i]);};
    let previous=null;
    for(let i=Math.max(0,index-40);i<=index;i++){
        if(project.times_ms[i]<currentMs-1000||!project.valid[i]){previous=null;continue;}
        if(i&&project.segments[i]!==project.segments[i-1])previous=null;
        const p=pointAt(i);if(p&&previous)line(ctx,previous,p,"#eabf71",2);previous=p;
    }
    const selected=pointAt(index);
    if(selected){
        ctx.strokeStyle="#fff";ctx.fillStyle="#eabf71";ctx.lineWidth=2;ctx.beginPath();ctx.arc(...selected,7,0,Math.PI*2);ctx.fill();ctx.stroke();
        ctx.font="bold 12px system-ui";
        const label=`Target: ${project.config.target_anchor.replaceAll("_"," ")}`;
        ctx.fillText(label,Math.max(4,Math.min(w-ctx.measureText(label).width-4,selected[0]+12)),Math.max(18,Math.min(h-12,selected[1]-12)));
    }
}
function project3(point,w,h,scale=1) {
    let [x,y,z]=point;
    const a=orbit.yaw,b=orbit.pitch;
    [x,z]=[x*Math.cos(a)+z*Math.sin(a),-x*Math.sin(a)+z*Math.cos(a)];
    [y,z]=[y*Math.cos(b)-z*Math.sin(b),y*Math.sin(b)+z*Math.cos(b)];
    return [w/2+x*scale,h/2-y*scale];
}
function drawSkeleton(index, project, axis) {
    const [ctx,w,h]=resize($("skeleton"));
    $('posePanel').querySelector('small').textContent=project.metadata.image_motion?'2D image measurement':'estimated metres · camera basis';
    if(project.metadata.image_motion){ctx.fillStyle='#afc4d1';ctx.font='14px system-ui';ctx.fillText('Image motion · no 3D pose estimated',16,32);return;}
    const people=project.points?.[index]||[], target=people[project.config.target_person];
    if(!target||!finitePoint(target[9])||!finitePoint(target[10]))return;
    const center=target[9].map((v,i)=>(v+target[10][i])/2);
    const map=point=>project3([point[0]-center[0],-(point[1]-center[1]),-(point[2]-center[2])],w,h,Math.min(w,h)*.6*orbit.zoom);
    people.forEach((person,slot)=>{for(const [a,b]of EDGES)if(finitePoint(person[a])&&finitePoint(person[b]))line(ctx,map(person[a]),map(person[b]),COLORS[slot%COLORS.length],3);});
    const selected=(project.anchor_indices?.target||ANCHORS[project.config.target_anchor]).map(j=>target[j]);
    if(selected.every(finitePoint)){
        const p=selected[0].map((_,i)=>selected.reduce((n,v)=>n+v[i],0)/selected.length);ctx.fillStyle="#eabf71";ctx.beginPath();ctx.arc(...map(p),6,0,Math.PI*2);ctx.fill();
        const motion=project.config.axis_settings[axis].component==="auto"?motionForAxis(project,axis):null;
        const report=motion?.spans.find(s=>index>=s.start&&index<s.end);
        if(report){
            const d=motion.directions?.[index]??report.direction,relative=project.config.frame==="reference_body";
            let vector=[-d[2],d[0]*(relative?1:-1),d[1]];
            if(relative){const frame=bodyFrame(people[project.config.reference_person]);if(frame)vector=[0,1,2].map(i=>frame.reduce((sum,v,j)=>sum+v[i]*vector[j],0));}
            if(project.config.axis_settings[axis].invert)vector=vector.map(v=>-v);
            const a=map(p.map((v,i)=>v-vector[i]*.12)),b=map(p.map((v,i)=>v+vector[i]*.18));
            line(ctx,a,b,"#78baf7",3);const angle=Math.atan2(b[1]-a[1],b[0]-a[0]);
            for(const turn of [-.5,.5])line(ctx,b,[b[0]-10*Math.cos(angle+turn),b[1]-10*Math.sin(angle+turn)],"#78baf7",3);
            ctx.fillStyle="#78baf7";ctx.font="12px system-ui";ctx.fillText(`Auto ${axis}${axis.startsWith("R")?" rotation axis":" direction"}`,Math.max(4,Math.min(w-145,b[0]+8)),Math.max(14,Math.min(h-8,b[1]-8)));
        }
    }
    const origin=map(center);[[[.25,0,0],"#e89393"],[[0,-.25,0],"#8fd399"],[[0,0,-.25],"#8eb7f7"]].forEach(([p,c])=>line(ctx,origin,map(center.map((v,i)=>v+p[i])),c));
}
function deviceFit(width,height) {
    const device=$('device').value,sleeve=$('deviceSleeve').checked;
    const key=[device,sleeve,deviceOrbit.yaw,deviceOrbit.pitch,width,height].join(':');
    if(deviceFitCache?.key===key)return deviceFitCache;
    // Frame the neutral model consistently so playback cannot zoom in and out
    // with every stroke. User zoom is applied separately below.
    const lines=projectWireframe(buildDeviceWireframe(device,{}, {sleeve}),width,height,{...deviceOrbit,zoom:1});
    let left=Infinity,right=-Infinity,top=Infinity,bottom=-Infinity;
    for(const line of lines)for(const p of [line.a,line.b]){left=Math.min(left,p[0]);right=Math.max(right,p[0]);top=Math.min(top,p[1]);bottom=Math.max(bottom,p[1]);}
    const zoom=Math.min(2.5,.84*Math.min(width/Math.max(1,right-left),height/Math.max(1,bottom-top)));
    deviceFitCache={key,zoom,x:(width/2-(left+right)/2)*zoom,y:(height/2-(top+bottom)/2)*zoom};return deviceFitCache;
}
function drawRobot() {
    const [ctx,w,h]=resize($("robot"));
    const output=deviceOutputResult(),adjusted=$("deviceMotion").value==="adjusted"&&output?.script;
    const scripts=adjusted?{L0:output.script}:project.scripts;
    const values=Object.fromEntries(AXES.map(a=>[a,evaluate(scripts[a]?.actions,currentMs)]));
    const device=$("device").value;
    const framing=deviceFit(w,h);
    ctx.save();ctx.translate(w/2,h/2);ctx.scale(deviceOrbit.zoom,deviceOrbit.zoom);ctx.translate(-w/2+framing.x,-h/2+framing.y);
    const frame=drawDeviceWireframe(ctx,w,h,device,values,{...deviceOrbit,zoom:framing.zoom,sleeve:$("deviceSleeve").checked});
    ctx.restore();
    $("readouts").replaceChildren(...DEVICE_INFO[device].axes.map(a=>{const el=document.createElement("span");el.dataset.axis=a;el.textContent=`${a} ${values[a].toFixed(1)}${scripts[a]?"":" (off)"}`;return el;}));
    $("deviceMotionStatus").textContent=adjusted?`Adjusted L0 · ${(output.mapping.zone_min_mm+values.L0/100*(output.mapping.zone_max_mm-output.mapping.zone_min_mm)).toFixed(1)} mm in selected zone · other axes neutral. Commanded motion; physical response unknown.`:"Authored main · schematic playback";
    $("deviceReach").hidden=frame.reachable!==false;
    $("deviceReach").textContent=frame.reachable===false?"Outside schematic linkage reach · dashed coral rods":"";
}
function drawAudioSync(ctx,w,h) {
    const x=t=>42+(t-bounds[0])/(bounds[1]-bounds[0])*(w-54);
    ctx.save();ctx.font='11px system-ui';
    for(const region of audioSyncRegions(project)){
        const left=Math.max(42,x(region.start_ms)),right=Math.min(w-12,x(region.end_ms));
        if(right<=left)continue;
        ctx.fillStyle='#547d9f33';ctx.fillRect(left,10,right-left,h-35);
        ctx.fillStyle='#82b9d4';ctx.fillRect(left,10,right-left,3);
        ctx.save();ctx.beginPath();ctx.rect(left,14,right-left,18);ctx.clip();
        ctx.fillStyle='#dcf1ff';ctx.fillText('Audio sync',left+5,27);ctx.restore();
    }
    ctx.restore();
}
function drawCurve(canvas, data, axis, isMain, active, window, size, sharedScale) {
    const [ctx,w,h]=resize(canvas,size),composed=isMain&&project.timeline.main[axis].assembled;
    const actions=data.scripts[axis].actions,s=data.config.axis_settings[axis],color=isMain?"#75e2ba":"#78baf7";
    const scale=sharedScale??(isMain?[0,100]:sourceScale([sourceExtent(actions)]));curveScales.set(canvas,scale);
    const x=t=>42+(t-bounds[0])/(bounds[1]-bounds[0])*(w-54),y=p=>h-25-(p-scale[0])/(scale[1]-scale[0])*(h-40);
    const output=isMain&&axis==="L0"&&project.device_output?.show_curve!==false?deviceOutputResult()?.script:null;
    if(isMain)$("mainOutputBadge").hidden=!output;
    const key=JSON.stringify([w,h,devicePixelRatio,bounds,axis,comparisonRevision,composed,s,window,!!output,scale]);
    let layer=curveLayers.get(canvas);
    if(!layer||layer.key!==key||layer.data!==data||layer.actions!==actions){
        const surface=layer?.surface||document.createElement("canvas");surface.width=canvas.width;surface.height=canvas.height;
        const paint=surface.getContext("2d");paint.setTransform(devicePixelRatio||1,0,0,devicePixelRatio||1,0,0);
        const source=composed?{raw:[],processed:[],spans:[]}:motionForAxis(data,axis);
        paint.font="11px system-ui";paint.fillStyle="#8197ab";
        for(const p of curveTicks(scale)){line(paint,[42,y(p)],[w-12,y(p)],p===0||p===100?"#65777f":"#2a3c4c",1);paint.fillText(p,9,y(p)+4);}
        for(const tick of rulerTicks(...bounds,w-54,project.metadata.duration_ms)){
            line(paint,[x(tick.time),10],[x(tick.time),h-25],"#263744",1);
            paint.fillText(tick.label,Math.max(42,Math.min(w-12-paint.measureText(tick.label).width,x(tick.time)-paint.measureText(tick.label).width/2)),h-6);
        }
        paint.save();paint.beginPath();paint.rect(42,10,w-54,h-30);paint.clip();
        function stroke(length,timeAt,valueAt,strokeColor,width=1,breakAt=()=>false){
            const indices=displayIndices(length,timeAt,valueAt,...bounds,w-54,breakAt);
            paint.strokeStyle=strokeColor;paint.lineWidth=width;paint.beginPath();let pen=false;
            for(const i of indices){
                if(i===null||!Number.isFinite(valueAt(i))){pen=false;continue;}
                const px=x(timeAt(i)),py=y(valueAt(i));
                if(breakAt(i))pen=false;
                if(pen)paint.lineTo(px,py);else paint.moveTo(px,py);pen=true;
            }paint.stroke();
        }
        paint.save();
        if(window){
            paint.fillStyle="#0c121977";paint.fillRect(42,10,x(window[0])-42,h-30);paint.fillRect(x(window[1]),10,w-12-x(window[1]),h-30);
            paint.beginPath();paint.rect(x(window[0]),10,x(window[1])-x(window[0]),h-30);paint.clip();
        }
        const timeAt=i=>data.times_ms[i],breakAt=i=>i>0&&data.segments[i]!==data.segments[i-1];
        const [first,stop]=visibleRange(data.times_ms.length,timeAt,...bounds);
        for(let i=first;!composed&&i<stop;i++)if(!data.valid[i]||breakAt(i)){
            paint.fillStyle="#8c593b66";paint.fillRect(x(timeAt(i)),15,Math.max(2,x(data.times_ms[i+1]??timeAt(i)+10)-x(timeAt(i))),h-40);
        }
        for(const [field,strokeColor] of [["raw","#607689"],["processed","#bb9457"]]){
            stroke(source[field].length,timeAt,i=>data.valid[i]?axisValue(source,s,i,field):null,strokeColor,1,breakAt);
        }
        stroke(actions.length,i=>actions[i].at,i=>actions[i].pos,color,2);
        if(!isMain&&(scale[0]<0||scale[1]>100)) {
            const playback=clampActions(actions);paint.setLineDash([4,4]);
            stroke(playback.length,i=>playback[i].at,i=>playback[i].pos,'#e5eaf0',1.5);paint.setLineDash([]);
        }
        const compared=isMain?folderComparison?.scripts?.[axis]?.actions:null;
        if(compared)stroke(compared.length,i=>compared[i].at,i=>compared[i].pos,'#f2a6d5',2);
        if(output)stroke(output.actions.length,i=>output.actions[i].at,i=>output.actions[i].pos,"#ffc07d",2);
        const [a,b]=visibleRange(actions.length,i=>actions[i].at,...bounds);
        // Individual handles are meaningful only when points can be distinguished.
        if(b-a<=(w-54)/4){paint.fillStyle=color;for(let i=a;i<b;i++){const action=actions[i];paint.beginPath();paint.arc(x(action.at),y(action.pos),3,0,Math.PI*2);paint.fill();}}
        paint.restore();
        const ref=isMain?project.references?.[axis]:null;
        let referenceLabel="No reference loaded for this axis";
        if(ref){
            const shift=ref.offset_ms||0;
            stroke(ref.actions.length,i=>ref.actions[i].at+shift,i=>ref.actions[i].pos,"#dcadfa",2);
            if(!comparisonCache||comparisonCache.axis!==axis||comparisonCache.revision!==comparisonRevision){comparisonCache={axis,revision:comparisonRevision,value:referenceAgreement(actions,ref,composed?0:data.times_ms[0],composed?project.metadata.duration_ms:data.times_ms.at(-1))};}
            const m=comparisonCache.value;
            referenceLabel=m?`Reference agreement · MAE ${m.mae.toFixed(1)} / 100 · RMSE ${m.rmse.toFixed(1)} · correlation ${m.correlation===null?"undefined":m.correlation.toFixed(3)} · full overlap`:'Reference does not overlap this analysis';
        }
        if(isMain)for(const region of project.timeline.main[axis].regions){
            if(region.end<bounds[0]||region.start>bounds[1])continue;
            paint.fillStyle="#eabf7177";paint.fillRect(x(region.start),10,x(region.end)-x(region.start),4);
            const left=Math.max(44,x(region.start)+4),right=Math.min(w-12,x(region.end));
            if(right-left>35){paint.save();paint.beginPath();paint.rect(left,15,right-left,14);paint.clip();paint.fillStyle="#eabf71";paint.fillText(region.name,left,24);paint.restore();}
        }
        paint.restore();
        let count=0,clipped=0;
        for(let i=0;i<source.processed.length;i++)if(data.valid[i]&&Number.isFinite(source.processed[i])){
            const value=axisValue(source,s,i);++count;if(value<0||value>100)++clipped;
        }
        layer={key,data,actions,surface,source,clipped:count?clipped/count*100:0,referenceLabel};curveLayers.set(canvas,layer);
    }
    ctx.drawImage(layer.surface,0,0,layer.surface.width,layer.surface.height,0,0,w,h);
    if(isMain)drawAudioSync(ctx,w,h);
    if(isMain){
        ctx.save();ctx.beginPath();ctx.rect(42,0,w-54,h-25);ctx.clip();
        for(const issue of folderIssues){if(issue.end_ms<bounds[0]||issue.start_ms>bounds[1])continue;
            ctx.fillStyle='#efbc6280';ctx.fillRect(x(issue.start_ms),h-30,Math.max(2,x(issue.end_ms)-x(issue.start_ms)),5);}
        ctx.restore();
    }
    if($("showSceneCuts").checked){
        ctx.save();ctx.beginPath();ctx.rect(42,0,w-54,h-25);ctx.clip();
        for(const t of visibleSceneCuts(...bounds,(w-54)/8)){
            const px=x(t);ctx.setLineDash([2,5]);line(ctx,[px,10],[px,h-25],"#d9c57e66",1);ctx.setLineDash([]);
            ctx.fillStyle=selectedCut?.at===t?"#ffe0a8":"#d9c57e";ctx.beginPath();ctx.moveTo(px,1);ctx.lineTo(px+4,5);ctx.lineTo(px,9);ctx.lineTo(px-4,5);ctx.closePath();ctx.fill();
        }
        ctx.restore();
    }
    ctx.save();ctx.beginPath();ctx.rect(42,10,w-54,h-30);ctx.clip();
    if(patternDraft && patternDraft.key===patternKey() && (canvas.dataset.track||"main")===project.timeline.active){
        const points=patternDraft.inside, indices=displayIndices(points.length,i=>points[i].at,i=>points[i].pos,...bounds,w-54);
        ctx.strokeStyle="#ff91bc";ctx.lineWidth=2.5;ctx.setLineDash([6,4]);ctx.beginPath();let pen=false;
        for(const i of indices){if(i===null){pen=false;continue;}const p=points[i];if(pen)ctx.lineTo(x(p.at),y(p.pos));else ctx.moveTo(x(p.at),y(p.pos));pen=true;}
        ctx.stroke();ctx.setLineDash([]);
    }
    const goldDraft=normalizationDraft||reductionDraft;
    if(goldDraft && (canvas.dataset.track||"main")===project.timeline.active && goldDraft.key===(normalizationDraft?normalizationKey():reductionKey())){
        const points=goldDraft.inside;
        const indices=displayIndices(points.length,i=>points[i].at,i=>points[i].pos,...bounds,w-54);
        ctx.strokeStyle=ctx.fillStyle="#ffd08a";ctx.lineWidth=2.5;ctx.setLineDash([5,3]);ctx.beginPath();let pen=false;
        for(const i of indices){if(i===null){pen=false;continue;}const p=points[i];if(pen)ctx.lineTo(x(p.at),y(p.pos));else ctx.moveTo(x(p.at),y(p.pos));pen=true;}
        ctx.stroke();ctx.setLineDash([]);
        for(const i of indices){if(i===null)continue;const p=points[i];ctx.beginPath();ctx.arc(x(p.at),y(p.pos),4,0,Math.PI*2);ctx.fill();}
    }
    const [start,end]=project.timeline.selection;
    if(end>start){
        const source=selectionTrack(project),chosen=(canvas.dataset.track||"main")===(project.timeline.selection_lane||source?.id);
        if(chosen){ctx.fillStyle="#78baf733";ctx.fillRect(x(start),10,x(end)-x(start),h-35);}else ctx.setLineDash([4,4]);
        for(const t of [start,end])line(ctx,[x(t),10],[x(t),h-25],chosen?"#78baf7":isMain&&source?"#eabf71":"#607689",1);
        ctx.setLineDash([]);
    }
    line(ctx,[x(currentMs),10],[x(currentMs),h-25],"#f0f5fa",1);ctx.restore();
    if(isMain)$("referenceMetrics").textContent=layer.referenceLabel;
    if(!active)return;
    const overflow=!isMain&&(scale[0]<0||scale[1]>100);
    $('sourceOverflowHint').hidden=!overflow;
    $("metrics").textContent=`${actions.length} actions · ${evaluate(actions,currentMs).toFixed(1)} · ${composed?"assembled main":overflow?'source detail retained · output limited to 0–100':`${layer.clipped.toFixed(1)}% beyond output limits`}`;
    $("directionInfo").hidden=composed||s.component!=="auto";
    const index=sampleIndex(data),direction=layer.source.spans.find(span=>index>=span.start&&index<span.end);
    const vector=layer.source.directions?.[index]??direction?.direction;
    if(layer.source.ranges&&$("range").disabled&&$("calibration").value==="adaptive")$("range").value=Number.isFinite(layer.source.ranges[index])?layer.source.ranges[index].toFixed(6):"";
    if(s.component==="auto")$("directionInfo").textContent=direction?`Auto ${axis} · ${layer.source.ranges?`Adaptive ${data.config.target_anchor.replaceAll("_"," ")} · `:"Whole clip · "}${["Up","Forward","Left"].map((name,i)=>`${name} ${vector[i]>=0?"+":""}${vector[i].toFixed(2)}`).join(" / ")} · ${(direction.share*100).toFixed(0)}% directional share${direction.mode==="still"?" · very little motion":direction.mode==="body_fallback"?` · mixed movement; ${direction.orientation} direction used`:""} · blue arrow in 3D view`:"Auto · no analysed direction at this time";
}
function render() {
    videoControls();
    if(!project)return;
    playbackControls();
    patternControls();reductionControls();normalizationControls();
    $("time").textContent=project.metadata.duration_ms>=60000?formatTime(currentMs,3,project.metadata.duration_ms>=3600000):(currentMs/1000).toFixed(3)+" s";
    $("time").dataset.ms=String(currentMs);
    const selectedContext=selected(), outputAxis=$("axis").value;
    const pose=selectedContext.track?selectedContext:project.timeline.main[outputAxis].assembled?mainPoseProject(project,outputAxis,currentMs):selectedContext;
    const data=pose.data,i=sampleIndex(data),available=data.valid[i]&&currentMs>=data.times_ms[0]&&currentMs<=data.metadata.duration_ms&&Math.abs(currentMs-data.times_ms[i])<=data.config.max_gap_ms;
    if(available){drawOverlay(i,data);drawSkeleton(i,data,pose.axis);}
    else for(const name of ["overlay","skeleton"]){const[ctx,w,h]=resize($(name));if(!data.metadata.manual_only){ctx.fillStyle="#eabf71";ctx.font="13px system-ui";ctx.fillText("No analysed pose at this time",12,h/2);}}
    if(!video.paused&&view.follow&&!dragging)view=followView(project.metadata.duration_ms,view,currentMs);
    navigationControls();renderSceneCutActions();
    $("sceneCutCount").textContent=sceneCuts.length?`${sceneCuts.length} cuts`:"";
    const audioZones=audioSyncRegions(project);
    $('mainAudioSync').hidden=!audioZones.length;
    $('mainAudioSync').textContent=`Audio sync · ${audioZones.length} ${audioZones.length===1?'zone':'zones'}`;
    $('mainAudioSync').title=audioZones.map(r=>`${formatTime(r.start_ms,3)}–${formatTime(r.end_ms,3)}`).join(' · ');
    $('curve').setAttribute('aria-label',`Main export timeline${audioZones.length?' · Audio sync: '+$('mainAudioSync').title:''}`);
    $("showSceneCuts").parentElement.title=sceneCuts.length?"Detected scene cuts · click a diamond for In / Out and shot selection":"Detect cuts in the connected processing timeline to show them here";
    drawRobot();
    const mainContext=editProject(project,outputAxis,"main");
    if(!$("mainLane").classList.contains("collapsed"))drawCurve($("curve"),mainContext.data,outputAxis,true,project.timeline.active==="main");
    const listRect=$("tracks").getBoundingClientRect();
    if($('sourceLayout').value==='sections')drawSections();
    else for(const track of project.timeline.tracks){
        if(track.collapsed)continue;
        const canvas=[...$("tracks").children].find(row=>row.dataset.track===track.id).querySelector("canvas"),rect=canvas.getBoundingClientRect();
        if(track.id===project.timeline.active||rect.bottom>=Math.max(0,listRect.top)&&rect.top<=Math.min(innerHeight,listRect.bottom))drawCurve(canvas,trackProject(project,track),track.axis,false,track.id===project.timeline.active,track.window);else curveLayers.delete(canvas);
    }
    beats.render();
}
function updateVideoTime(seconds){
    if(mediaLoading||video.seeking||!project||!video.getAttribute("src")||!video.readyState)return;
    if(enforcePlaybackRange(seconds))return;
    const time=previewTimelineTime(seconds,videoVariant,videoMapping,project.metadata.source_origin_ms||0),end=project.metadata.duration_ms;
    if(videoVariant==="original"&&(time<-.5||time>end+.5)){
        if(time>end)video.pause();
        currentMs=Math.max(0,Math.min(end,time));
        video.currentTime=previewMediaTime(currentMs,videoVariant,videoMapping,project.metadata.source_origin_ms||0);
    }else currentMs=time;
}
function frameCallback(_,metadata){
    // A paused seek can still deliver the previous decoded frame. The seeked
    // event owns that position; a late frame must not undo a curve click.
    if(!video.paused)updateVideoTime(metadata.mediaTime);
    render();video.requestVideoFrameCallback(frameCallback);
}
if(video.requestVideoFrameCallback)video.requestVideoFrameCallback(frameCallback);
video.addEventListener("timeupdate",()=>{if(!video.requestVideoFrameCallback||video.paused){updateVideoTime(video.currentTime);render();}});
video.addEventListener("seeked",()=>{updateVideoTime(video.currentTime);if(project&&view.follow&&!dragging)view=followView(project.metadata.duration_ms,view,currentMs);render();});
video.addEventListener("error",()=>status("Choose the source video locally if this browser cannot load the server copy"));
$("axis").addEventListener("change",()=>{discardPattern("Axis changed. Preview before applying.");controls();render();});
$("zoom").addEventListener("change",()=>{if(project)zoomTimeline(Number($("zoom").value)||project.metadata.duration_ms);});
$("zoomLevel").addEventListener("input",()=>{if(project)zoomTimeline(sliderSpan(project.metadata.duration_ms,Number($("zoomLevel").value)));});
$("zoomIn").onclick=()=>zoomTimeline(view.span_ms/2);$("zoomOut").onclick=()=>zoomTimeline(view.span_ms*2);
$("showPlayhead").onclick=()=>{if(project)changeView(followView(project.metadata.duration_ms,view,currentMs,true));};
$("followPlayhead").onchange=()=>{if(project)changeView({...view,follow:$("followPlayhead").checked});};
$("zoomSelection").onclick=()=>{if(!project)return;const [start,end]=project.timeline.selection;if(end>start)changeView({...view,start_ms:start,span_ms:end-start,follow:false});};
$("timelineScroll").addEventListener("scroll",()=>{
    const scroll=$("timelineScroll");if(!project||Math.abs(scroll.scrollLeft-scrollPosition)<.5)return;
    const travel=scroll.scrollWidth-scroll.clientWidth;
    scrollTimeline(travel>0?scroll.scrollLeft/travel*(project.metadata.duration_ms-view.span_ms):0);
});
$("timelineScroll").addEventListener("wheel",event=>timelineWheel(event,$("curve")),{passive:false});
$("timelineScroll").addEventListener("keydown",event=>{
    if(!project||!["ArrowLeft","ArrowRight","Home","End"].includes(event.key))return;
    event.preventDefault();scrollTimeline(event.key==="Home"?0:event.key==="End"?project.metadata.duration_ms:view.start_ms+view.span_ms*(event.key==="ArrowLeft"?-.1:.1));
});
$("invert").addEventListener("change",()=>{
    if(!project||locked())return;
    const {data,axis,track}=selected();
    if($("invert").checked===data.config.axis_settings[axis].invert)return;
    const mirrored=invertAxis(data,axis),pendingCenter=$("center").valueAsNumber;
    record();data.config.axis_settings[axis]=mirrored.settings;data.scripts[axis]=mirrored.script;commitSelected(data,axis,track);
    const target=track||project.timeline.main[axis];
    if(target.patterns)target.patterns=target.patterns.map(p=>({...p,before:p.before.map(a=>({...a,pos:100-a.pos}))}));
    if(!track)for(const region of project.timeline.main[axis].regions){region.settings={...region.settings,center:100-region.settings.center,invert:!region.settings.invert};}
    if(Number.isFinite(pendingCenter)&&pendingCenter>=0&&pendingCenter<=100)$("center").value=100-pendingCenter;
    dirty();render();
});
function regenerate(data,axis,track) {
    data.scripts[axis]=rebuildAxis(data,axis,{unbounded:!!track});
    delete (track||project.timeline.main[axis]).patterns;
    const source=motionForAxis(data,axis),s=data.config.axis_settings[axis];
    const mapped=source.processed.map((v,i)=>axisValue(source,s,i)).filter(Number.isFinite);
    const raw=source.raw.filter(Number.isFinite);
    data.metrics??={};data.metrics[axis]={actions:data.scripts[axis].actions.length,
        clipped_fraction:mapped.filter(v=>v<0||v>100).length/mapped.length,
        raw_span:raw.reduce((m,v)=>Math.max(m,v),-Infinity)-raw.reduce((m,v)=>Math.min(m,v),Infinity),units:data.metadata.image_motion?'image fraction':axis.startsWith("R")?"deg":"m"};
    if(s.component==="auto")data.metrics[axis].auto_direction=source.spans;
    if(source.ranges){const ranges=source.ranges.filter(Number.isFinite);data.metrics[axis].auto_calibration={mode:"adaptive",anchor:data.config.target_anchor,window_ms:3000,step_ms:500,range_min:ranges.reduce((m,v)=>Math.min(m,v),Infinity),range_max:ranges.reduce((m,v)=>Math.max(m,v),-Infinity)};}
    commitSelected(data,axis,track);
}
$("rebuild").addEventListener("click",()=>{
    if(!project||assembled()||locked())return;
    const {data:current,axis:currentAxis}=selected();
    if($("component").value==="auto"&&$("calibration").value==="adaptive"&&current.config.axis_settings[currentAxis].auto_fit){fitAutomatic();return;}
    const range=Number($("range").value),center=Number($("center").value);
    if(!Number.isFinite(range)||range<=0||!Number.isFinite(center)||center<0||center>100){status("Range must be positive; center must be between 0 and 100");return;}
    record();const {data,axis,track}=selected();data.config.axis_settings[axis]={range,center,invert:$("invert").checked,component:$("component").value==="auto"?"auto":Number($("component").value),auto_fit:false,calibration:$("calibration").value};
    regenerate(data,axis,track);dirty();controls();render();
});
function fitAutomatic(calibration=$("calibration").value) {
    if(!project||assembled()||locked())return;
    try{
        const {data,axis,track}=selected(),component=$("component").value;
        const settings=component==="auto"?autoFitAxis(data,axis,!!track?.window&&calibration==="clip",calibration):fitComponentAxis(data,axis,Number(component),!!track?.window);
        record();data.config.axis_settings[axis]=settings;regenerate(data,axis,track);dirty();controls();render();
    }
    catch(error){status(error.message);}
}
$("autoFit").addEventListener("click",()=>fitAutomatic());
$("calibration").addEventListener("change",()=>fitAutomatic());
$("component").addEventListener("change",calibrationControls);
$("fitSelection").addEventListener("click",()=>{
    if(!project)return;const track=selected().track;if(!track)return;
    try{
        const fitted=fitSelectionTrack(project,track,project.timeline.selection);
        record();project.timeline.tracks.push(fitted);project.timeline.active=fitted.id;project.timeline.selection=trackCoverage(project,fitted);
        buildTracks();selectionControls();controls();dirty();render();$("tracks").lastElementChild?.scrollIntoView({block:"nearest"});
        status("Selection fitted as a new track · review its motion, then use selection in main");
    }catch(error){status(error.message);}
});
$("undo").addEventListener("click",()=>{if(!history.length)return;const old=JSON.parse(history.pop());project.scripts=old.scripts;project.config=old.config;project.references=old.references;project.metrics=old.metrics;project.device_output=old.device_output;project.audio_patterns=old.audio_patterns;restoreTimeline(project,old.timeline);$("undo").disabled=!history.length;buildTracks();selectionControls();controls();deviceOutputControls();dirty(false);render();});
function pointer(event,canvas){
    const rect=canvas.getBoundingClientRect(),[low,high]=curveScales.get(canvas)??[0,100];
    return {at:roundEven(Math.max(0,Math.min(project.metadata.duration_ms,bounds[0]+(event.clientX-rect.left-42)/(rect.width-54)*(bounds[1]-bounds[0])))),
        pos:roundEven(Math.max(low,Math.min(high,low+(rect.height-25-(event.clientY-rect.top))/(rect.height-40)*(high-low))))};
}
function nearest(event,canvas,actions){
    const a=pointer(event,canvas),rect=canvas.getBoundingClientRect(),[first,stop]=visibleRange(actions.length,i=>actions[i].at,...bounds);
    let closest=-1,distance=9;
    for(let i=first;i<stop;i++){
        const p=actions[i],d=Math.hypot((p.at-a.at)/(bounds[1]-bounds[0])*(rect.width-54),(p.pos-a.pos)/((curveScales.get(canvas)??[0,100])[1]-(curveScales.get(canvas)??[0,100])[0])*(rect.height-40));
        if(d<distance){closest=i;distance=d;}
    }
    return closest;
}
function seek(time){currentMs=time;if(video.readyState&&!mediaLoading)video.currentTime=previewMediaTime(time,videoVariant,videoMapping,project.metadata.source_origin_ms||0);render();}
const restoreLinkedPlayhead=linkedPlayhead({
    read:()=>project?{source:project.metadata.source,time_ms:currentMs,
        editor:new URLSearchParams(location.search).get('session'),
        timeline:new URLSearchParams(location.search).get('timeline')||project.metadata.processing_timeline?.session}:null,
    seek:time=>{
        video.pause();playingSelection=false;
        const at=Math.max(0,Math.min(project.metadata.duration_ms,time));
        view=followView(project.metadata.duration_ms,view,at);
        seek(at);
    },
});
window.s3fFolderSelectRange=(start,end,{play=false,track=null}={})=>{
    if(!project)return false;
    selectLane(track&&project.timeline.tracks.some(t=>t.id===track)?track:'main');
    setSelection(start,end);changeView({start_ms:Math.max(0,start-1000),span_ms:Math.max(5000,end-start+2000),follow:false});seek(start);
    if(play)window.s3fFolderPlaySelection();return true;
};
window.s3fFolderPlaySelection=()=>{
    if(!project)return false;
    const play=()=>{if(!playbackRange())setSelection(0,Math.min(10000,project.metadata.duration_ms));$('playSelection').click();};
    if(video.readyState&&!mediaLoading)play();else video.addEventListener('loadedmetadata',play,{once:true});return true;
};
window.s3fFolderIssues=issues=>{folderIssues=Array.isArray(issues)?issues:[];render();};
window.s3fFolderCompare=version=>{
    if(version){for(const script of Object.values(version.scripts||{}))validateReference(script);}
    folderComparison=version;comparisonRevision++;
    let notice=$('folderComparison');
    if(!notice){notice=document.createElement('p');notice.id='folderComparison';notice.style.color='#f2a6d5';$('mainLane').before(notice);}
    notice.hidden=!version;notice.textContent=version?`Comparing ${version.name} · pink saved curve / green current Main · exports use Main`:'';render();
};
function sceneCutAtPointer(event,canvas){
    const rect=canvas.getBoundingClientRect(),y=event.clientY-rect.top;
    if(!$('showSceneCuts').checked||y<0||y>12)return null;
    const time=bounds[0]+(event.clientX-rect.left-42)/Math.max(1,rect.width-54)*(bounds[1]-bounds[0]);
    const tolerance=(bounds[1]-bounds[0])/Math.max(1,rect.width-54)*7;
    return visibleSceneCuts(...bounds,(rect.width-54)/8).filter(t=>Math.abs(t-time)<=tolerance).sort((a,b)=>Math.abs(a-time)-Math.abs(b-time))[0]??null;
}
function bindCurve(canvas,target){
    let id=typeof target==='function'?null:target;
    const resolve=event=>{if(typeof target==='function')id=target(pointer(event,canvas).at);return id;};
    canvas.addEventListener("wheel",event=>timelineWheel(event,canvas),{passive:false});
    const actions=()=>id==="main"?project.scripts[$("axis").value].actions:(project.timeline.tracks.find(t=>t.id===id).curve_actions??project.timeline.tracks.find(t=>t.id===id).script.actions);
    canvas.addEventListener("pointerdown",event=>{
        if(!project||event.button!==0)return;
        const near=sceneCutAtPointer(event,canvas);
        resolve(event);
        if(!id){if(near!==null)id='main';else{seek(pointer(event,canvas).at);return;}}
        if(near!==null){event.preventDefault();selectSceneCut(near,canvas,id,event.shiftKey);return;}
        closeSceneCut();selectLane(id);canvas.focus({preventScroll:true});
        const p=pointer(event,canvas);
        if(event.shiftKey){dragging={canvas,start:p.at,selection:true};setSelection(p.at,p.at);if(event.isTrusted)canvas.setPointerCapture(event.pointerId);return;}
        const index=$("editPoints").checked?nearest(event,canvas,actions()):-1;
        if(index>=0&&!locked(id)){dragging={canvas,index,startX:event.clientX,startY:event.clientY};}
        else {seek(p.at);dragging={canvas,seek:true};}
        if(event.isTrusted)canvas.setPointerCapture(event.pointerId);
    });
    canvas.addEventListener("pointermove",event=>{
        if(dragging?.canvas!==canvas)return;
        const p=pointer(event,canvas);
        if(dragging.selection){setSelection(dragging.start,p.at);return;}
        if(dragging.seek){seek(p.at);return;}
        if(!$("editPoints").checked)return;
        if(!dragging.recorded){
            if(Math.hypot(event.clientX-dragging.startX,event.clientY-dragging.startY)<3)return;
            record();dragging.recorded=true;
        }
        if(locked(id))return;
        const track=project.timeline.tracks.find(t=>t.id===id),scope=typeof target==='function'&&track?trackCoverage(project,track):[0,roundEven(project.metadata.duration_ms)];
        const list=actions(),i=dragging.index,min=Math.max(scope[0],i?list[i-1].at+1:0),max=Math.min(scope[1],i+1<list.length?list[i+1].at-1:roundEven(project.metadata.duration_ms));
        list[i]={at:Math.max(min,Math.min(max,p.at)),pos:p.pos};dirty();render();
    });
    const release=()=>{if(dragging?.canvas===canvas){dragging=null;render();}};
    for(const name of ["pointerup","pointercancel","lostpointercapture"])canvas.addEventListener(name,release);
    canvas.addEventListener("dblclick",event=>{
        if(!project)return;
        const cut=sceneCutAtPointer(event,canvas);
        resolve(event);if(!id){if(cut!==null)id='main';else return;}
        if(cut!==null){event.preventDefault();selectSceneCut(cut,canvas,id);const range=sceneCutRange(1);if(range)setSelection(...range);return;}
        if(!project||!$("editPoints").checked||event.shiftKey||locked(id))return;selectLane(id);const list=actions(),p=pointer(event,canvas);if(list.some(a=>a.at===p.at))return;record();list.push(p);list.sort((a,b)=>a.at-b.at);dirty();render();});
    canvas.addEventListener("contextmenu",event=>{event.preventDefault();if(!project||!resolve(event)||!$("editPoints").checked||locked(id))return;selectLane(id);const list=actions(),i=nearest(event,canvas,list);if(i>=0&&list.length>1){record();list.splice(i,1);dirty();render();}});
}
$("editPoints").onchange=()=>{dragging=null;document.body.classList.toggle("editing-points",$("editPoints").checked);};
function activeCurveCanvas() {
    if(project.timeline.active==='main')return $('curve');
    if($('sourceLayout').value==='sections')return $('sectionCurve');
    return [...$('tracks').children].find(row=>row.dataset.track===project.timeline.active)?.querySelector('canvas');
}
function selectionToolControls() {
    if(!project)return;
    const {data,axis,track}=selected(),[start,end]=project.timeline.selection;
    const scope=track?trackCoverage(project,track):[0,roundEven(project.metadata.duration_ms)];
    const valid=end>start&&start>=scope[0]&&end<=scope[1]&&project.timeline.selection_lane===project.timeline.active;
    const canvas=activeCurveCanvas(),rect=canvas?.getBoundingClientRect();
    const list=track&&$('sourceLayout').value==='rows'?$('tracks').getBoundingClientRect():null;
    const top=Math.max(0,rect?.top??0,list?.top??0),bottom=Math.min(innerHeight,rect?.bottom??0,list?.bottom??innerHeight);
    selectionTools.hidden=!valid||!canvas?.offsetParent||bottom-top<20;
    const actions=data.scripts[axis].actions;
    const count=valid?actions.filter((p,i)=>i>0&&i<actions.length-1&&p.at>=start&&p.at<=end).length:0;
    $('selectionToolTarget').textContent=`${trackName(track)||'Main'} · ${axis} · ${(start/1000).toFixed(3)}–${(end/1000).toFixed(3)} s`;
    $('deleteSelectedPoints').disabled=locked()||!count;
    $('deleteSelectedPoints').textContent=`Delete selected points${count?` · ${count}`:''}`;
    $('repairSelection').disabled=locked()||!valid;
    $('applySelectionRepair').hidden=$('cancelSelectionRepair').hidden=!patternDraft?.repair;
    $('applySelectionRepair').disabled=locked()||!valid||!patternDraft?.repair;
    $('undoSelectionEdit').disabled=!history.length;
    if(!selectionTools.hidden){
        selectionTools.style.width=Math.min(rect.width,innerWidth-24)+'px';
        selectionTools.style.left=Math.max(12,Math.min(rect.left,innerWidth-selectionTools.offsetWidth-12))+'px';
        selectionTools.style.top=Math.max(12,Math.min(bottom+4,innerHeight-selectionTools.offsetHeight-12))+'px';
    }
}
$('deleteSelectedPoints').onclick=()=>{
    if(!project)return;selectionToolControls();if($('deleteSelectedPoints').disabled)return;
    const {data,axis,track}=selected(),[start,end]=project.timeline.selection;
    const result=deleteSelectedPoints(data.scripts[axis].actions,start,end,{unbounded:!!track});
    if(!result.removed)return;
    record();data.scripts[axis]={...data.scripts[axis],actions:result.actions};delete data.metrics?.[axis];
    commitSelected(data,axis,track);discardPattern();discardReduction();discardNormalization();dirty();controls();render();
    const message=`Deleted ${result.removed} point${result.removed===1?'':'s'} on ${trackName(track)||'Main'} · ${axis}. Remaining points connect with a straight line. Undo restores them.`;
    $('selectionToolStatus').textContent=message;status(message);activeCurveCanvas()?.focus({preventScroll:true});
};
$('repairSelection').onclick=()=>{
    if(!project)return;selectionToolControls();if($('repairSelection').disabled)return;
    discardPattern();discardReduction();discardNormalization();
    try {
        const {data,axis,track}=selected(),[start,end]=project.timeline.selection;
        const scope=track?trackCoverage(project,track):[0,roundEven(project.metadata.duration_ms)];
        const cuts=[...sceneCutTimes(project),...sceneCuts];
        for(let i=1;i<data.times_ms.length;i++)if(data.segments[i]!==data.segments[i-1]||data.times_ms[i]-data.times_ms[i-1]>data.config.max_gap_ms)cuts.push(data.times_ms[i]);
        if(!track)for(const region of project.timeline.main[axis].regions||[])cuts.push(region.start,region.end);
        if(cuts.some(at=>at>start&&at<end))throw new Error('Select an error within one section, without crossing a scene cut.');
        const contextBounds=[Math.max(scope[0],...cuts.filter(at=>at<=start)),Math.min(scope[1],...cuts.filter(at=>at>=end))];
        const result=repairSelectedMotion(data.scripts[axis].actions,start,end,{contextBounds,unbounded:!!track});
        patternDraft={...result,key:patternKey()};
        $('selectionToolStatus').textContent='Pink preview · check the replacement, then Apply repair. Cancel leaves the curve unchanged.';
        $('patternStatus').textContent=result.summary;
        render();
    }catch(error){$('selectionToolStatus').textContent=error.message;render();}
};
$('applySelectionRepair').onclick=()=>{if(patternDraft?.repair)$('applyPattern').click();};
$('cancelSelectionRepair').onclick=()=>{discardPattern();$('selectionToolStatus').textContent='Preview cancelled. The curve is unchanged.';render();};
$('undoSelectionEdit').onclick=()=>{$('undo').click();$('selectionToolStatus').textContent='Undid the last edit.';};
$('closeSelectionTools').onclick=()=>{if(project)setSelection(currentMs,currentMs);};
$("smoothSelection").onclick=()=>{
    if(!project||locked()||$("smoothSelection").disabled)return;
    try{
        const {data,axis,track}=selected(),[start,end]=project.timeline.selection;
        const actions=smoothActions(data.scripts[axis].actions,start,end,$("smoothMs").valueAsNumber,reductionBoundaries(project,track,axis,sceneCuts),{unbounded:!!track});
        record();data.scripts[axis]={...data.scripts[axis],actions};delete data.metrics?.[axis];
        commitSelected(data,axis,track);dirty();controls();render();
        status(`Smoothed ${trackName(track)||"Main"} · ${axis} over ${(start/1000).toFixed(3)}–${(end/1000).toFixed(3)} s · ${$("smoothMs").value} ms. Undo restores this curve.`);
    }catch(error){status(error.message);}
};
function normalizationOptions() {
    const {data,axis,track}=selected(),list=data.scripts[axis].actions;
    const coverage=track?trackCoverage(project,track):[list[0].at,list.at(-1).at];
    const [start,end]=$('normalizationScope').value==='whole'?coverage:project.timeline.selection;
    return {start,end,mode:normalizationMode,low:$('normalizationLow').valueAsNumber,high:$('normalizationHigh').valueAsNumber,
        strength:$('normalizationStrength').valueAsNumber/100,minSwing:$('normalizationMinSwing').valueAsNumber};
}
function normalizationKey() {
    return project?JSON.stringify([comparisonRevision,project.timeline.active,selected().axis,normalizationOptions(),sceneCuts]):null;
}
function discardNormalization(message='') {
    normalizationDraft=null;$('applyNormalization').disabled=true;$('cancelNormalization').disabled=true;
    if(message)$('normalizationStatus').textContent=message;
}
function normalizationControls() {
    if(!project)return;
    const {data,axis,track}=selected(),options=normalizationOptions(),scope=track?trackCoverage(project,track):[0,roundEven(project.metadata.duration_ms)];
    const valid=options.end>options.start&&options.start>=scope[0]&&options.end<=scope[1];
    if(normalizationDraft&&normalizationDraft.key!==normalizationKey())discardNormalization('Curve, range or settings changed. Preview again before applying.');
    const drift=options.mode==='drift';
    $('normalizationHint').textContent=drift?'Recenter repeated motion around 50 using its surrounding peaks and troughs. Keeps larger and smaller strokes, timing and holds. Range edges stay connected.':
        'Level peaks and troughs into a common range while keeping stroke timing and shape. Preview first; the range edges stay connected.';
    $('applyNormalization').textContent=drift?'Apply drift removal':'Apply normalization';
    $('previewDrift').disabled=$('previewNormalization').disabled=locked()||!valid||data.scripts[axis].actions.length<4;
    $('previewDrift').setAttribute('aria-pressed',String(!!normalizationDraft&&drift));
    $('previewNormalization').setAttribute('aria-pressed',String(!!normalizationDraft&&!drift));
    $('applyNormalization').disabled=locked()||!normalizationDraft?.changed;
    $('cancelNormalization').disabled=!normalizationDraft;
    $('normalizationTarget').textContent=`${trackName(track)||'Main'} · ${axis}${locked()?' · locked':valid?' · '+($('normalizationScope').value==='whole'?'whole curve':'selected range'):' · select a range within this track'}`;
}
function previewNormalization(mode){
    if(!project)return;normalizationControls();if($('previewNormalization').disabled)return;
    discardPattern();discardReduction();discardNormalization();
    normalizationMode=mode;saveCleanupPreferences();
    try {
        const {data,axis,track}=selected(),options=normalizationOptions();
        const result=normalizeStrokes(data.scripts[axis].actions,{...options,unbounded:!!track,protectedTimes:normalizationBoundaries(project,track,axis,sceneCuts)});
        normalizationDraft={...result,inside:result.actions.filter(p=>p.at>=result.start&&p.at<=result.end),key:normalizationKey()};
        const effect=options.mode==='drift'?'drift removed around 50 · stroke size variations retained':`${options.low}–${options.high}`;
        $('normalizationStatus').textContent=result.changed?`Gold preview · ${effect} at ${Math.round(options.strength*100)}% strength. Apply changes this curve only; Undo restores it.`:
            result.strokes?'No change with these settings.':options.mode==='drift'?'Need more repeating motion to estimate drift. Select a longer range or lower Minimum stroke.':'No repeating strokes found. Select a longer range or lower Minimum stroke.';
        normalizationControls();render();
    }catch(error){$('normalizationStatus').textContent=error.message;render();}
}
$('previewNormalization').onclick=()=>previewNormalization('level');
$('previewDrift').onclick=()=>previewNormalization('drift');
$('cancelNormalization').onclick=()=>{discardNormalization('Preview discarded. The curve is unchanged.');render();};
$('applyNormalization').onclick=()=>{
    if(!project)return;normalizationControls();if($('applyNormalization').disabled)return;
    const {data,axis,track}=selected(),draft=normalizationDraft;
    record();data.scripts[axis]={...data.scripts[axis],actions:draft.actions};delete data.metrics?.[axis];
    commitSelected(data,axis,track);discardNormalization();dirty();controls();render();
    const message=`${draft.mode==='drift'?'Removed slow drift from':'Normalized'} ${trackName(track)||'Main'} · ${axis}. Timing kept; Undo restores the original curve.${track?' Copy the wanted selection to Main when ready.':''}`;
    $('normalizationStatus').textContent=message;status(message);
};
for(const input of $('normalizationPanel').querySelectorAll('input,select'))for(const event of ['input','change'])input.addEventListener(event,()=>{
    saveCleanupPreferences();discardNormalization('Settings changed. Preview the correction before applying.');normalizationControls();render();
});
const cleanupPreferenceKey='s3f-curve-cleanup:1';
const cleanupInputs=['normalizationScope','normalizationStrength','normalizationMinSwing','normalizationLow','normalizationHigh'];
function saveCleanupPreferences(){
    try{localStorage.setItem(cleanupPreferenceKey,JSON.stringify({mode:normalizationMode,open:$('normalizationSettings').open,
        ...Object.fromEntries(cleanupInputs.map(id=>[id,$(id).value]))}));}catch{/* Keep usable controls without storage. */}
}
try{
    const saved=JSON.parse(localStorage.getItem(cleanupPreferenceKey));
    if(saved&&typeof saved==='object'){
        if(['drift','level'].includes(saved.mode))normalizationMode=saved.mode;
        for(const id of cleanupInputs){const control=$(id),value=saved[id];
            if(control.tagName==='SELECT'?[...control.options].some(o=>o.value===value):value!=null&&Number.isFinite(Number(value))&&Number(value)>=Number(control.min)&&Number(value)<=Number(control.max))control.value=value;
        }
        $('normalizationSettings').open=saved.open===true;
    }
}catch{/* Defaults remain usable when browser storage is unavailable. */}
$('normalizationSettings').ontoggle=saveCleanupPreferences;
const beatsCollapsedKey='s3f-beats-collapsed:1';
function collapseBeats(collapsed,persist=true){
    $('beatBody').hidden=collapsed;$('collapseBeats').setAttribute('aria-expanded',String(!collapsed));
    $('collapseBeats').textContent=(collapsed?'▸':'▾')+' Beats';
    if(collapsed)$('beatAudition').pause();
    if(persist){try{localStorage.setItem(beatsCollapsedKey,JSON.stringify(collapsed));}catch{}render();}
}
try{collapseBeats(JSON.parse(localStorage.getItem(beatsCollapsedKey))===true,false);}catch{}
$('collapseBeats').onclick=()=>collapseBeats(!$('beatBody').hidden);

function reductionOptions() {
    const {data,axis,track}=selected(),list=data.scripts[axis].actions;
    const [start,end]=$('reductionScope').value==='whole'?[list[0].at,list.at(-1).at]:project.timeline.selection;
    return {start,end,tolerance:$('reductionMode').value==='exact'?0:$('reductionTolerance').valueAsNumber};
}
function reductionKey() {
    return project?JSON.stringify([comparisonRevision,project.timeline.active,selected().axis,reductionOptions(),sceneCuts]):null;
}
function discardReduction(message='') {
    reductionDraft=null;$('applyReduction').disabled=true;$('cancelReduction').disabled=true;
    if(message)$('reductionStatus').textContent=message;
}
function reductionControls() {
    if(!project)return;
    const {data,axis,track}=selected(),options=reductionOptions(),scope=track?trackCoverage(project,track):[0,project.metadata.duration_ms];
    const valid=options.end>options.start&&($('reductionScope').value==='whole'||options.start>=scope[0]&&options.end<=scope[1]);
    if(reductionDraft&&reductionDraft.key!==reductionKey())discardReduction('Curve, range or settings changed. Preview again before applying.');
    $('reductionToleranceLabel').hidden=$('reductionMode').value==='exact';
    $('previewReduction').disabled=locked()||!valid||data.scripts[axis].actions.length<2;
    $('applyReduction').disabled=locked()||!reductionDraft?.removed;
    $('cancelReduction').disabled=!reductionDraft;
    $('reductionTarget').textContent=`${trackName(track)||'Main'} · ${axis}${locked()?' · locked':valid?' · '+($('reductionScope').value==='whole'?'whole curve':'selected range'):' · select a range within this track'}`;
}
$('previewReduction').onclick=()=>{
    if(!project)return;reductionControls();if($('previewReduction').disabled)return;
    discardPattern();discardReduction();discardNormalization();
    try{
        const {data,axis,track}=selected(),options=reductionOptions();
        const result=reduceActions(data.scripts[axis].actions,{...options,unbounded:!!track,protectedTimes:reductionBoundaries(project,track,axis,sceneCuts)});
        reductionDraft={...result,inside:result.actions.filter(p=>p.at>=result.start&&p.at<=result.end),key:reductionKey()};
        const error=result.tolerance?`maximum position change ${Number(result.maxError.toFixed(6))} / 100`:'exactly the same linear curve';
        $('reductionStatus').textContent=`Gold preview · ${result.before} → ${result.after} points · ${result.removed} removed · ${error}.${result.removed?' Apply changes this axis only; Undo restores it.':' No removable points under these settings.'}`;
        reductionControls();render();
    }catch(error){$('reductionStatus').textContent=error.message;render();}
};
$('cancelReduction').onclick=()=>{discardReduction('Preview discarded. The curve is unchanged.');render();};
$('applyReduction').onclick=()=>{
    if(!project)return;reductionControls();if($('applyReduction').disabled)return;
    const {data,axis,track}=selected(),draft=reductionDraft;
    record();data.scripts[axis]={...data.scripts[axis],actions:draft.actions};delete data.metrics?.[axis];
    commitSelected(data,axis,track);discardReduction();dirty();controls();render();
    const message=`Reduced ${trackName(track)||'Main'} · ${axis}: ${draft.before} → ${draft.after} points · maximum position change ${Number(draft.maxError.toFixed(6))} / 100. Undo restores the original points.`;
    $('reductionStatus').textContent=message;status(message);
};
for(const input of $('reductionPanel').querySelectorAll('input,select'))input.addEventListener('change',()=>{
    discardReduction('Settings changed. Preview the reduction before applying.');reductionControls();render();
});

$("patternShape").replaceChildren(...PATTERNS.map(name=>new Option(name,name)));
$("patternShape").value="Sine Wave";
const patternEdgeSettings={continue:{blend:true,ms:150},generate:{blend:false,ms:150}};
let patternMode=$("patternMode").value;
let patternListKey="";
function patternOptions() {
    const n=id=>$(id).valueAsNumber, ms=id=>n(id)*1000;
    return {mode:$("patternMode").value, side:$("patternSide").value, contextMs:ms("patternContext"),
        cycleMs:ms($("patternMode").value==="continue"?"patternCycleOverride":"patternCycle"),
        shape:$("patternShape").value, amplitude:n("patternAmplitude"), center:n("patternCenter"),
        fadeInMs:ms("patternFadeIn"),fadeOutMs:ms("patternFadeOut"),reverse:$("patternReverse").checked,seed:n("patternSeed"),
        joinMs:$("patternBlendEdges").checked?n("patternJoin"):0,stepMs:n("patternStep")};
}
function patternKey() {
    return project?JSON.stringify([comparisonRevision,project.timeline.active,selected().axis,project.timeline.selection,patternOptions(),sceneCuts]):null;
}
function discardPattern(message="") {
    clearTimeout(patternTimer);patternTimer=null;patternDraft=null;
    $("applyPattern").disabled=true;$("cancelPattern").disabled=true;
    if(message)$("patternStatus").textContent=message;
}
function patternControls() {
    if(!project)return;
    const {axis,track}=selected(),[start,end]=project.timeline.selection;
    const scope=track?trackCoverage(project,track):[0,roundEven(project.metadata.duration_ms)];
    const name=`${trackName(track)||"Main"} · ${axis}`, valid=end>start&&start>=scope[0]&&end<=scope[1];
    if(patternDraft&&patternDraft.key!==patternKey())discardPattern("Curve, range or settings changed. Preview again before applying.");
    $("previewPattern").disabled=locked()||!valid;
    $("applyPattern").disabled=locked()||!valid||!patternDraft;
    $("applyPattern").textContent=`Apply to ${name}`;
    $("cancelPattern").disabled=!patternDraft;
    $("patternTarget").textContent=`${name}${locked()?" · locked":valid?` · ${(start/1000).toFixed(3)}–${(end/1000).toFixed(3)} s`:" · select a range within this track"}`;
    $("continueOptions").hidden=$("patternMode").value!=="continue";
    $("generateOptions").hidden=$("patternMode").value!=="generate";
    $("patternSeedLabel").hidden=$("patternShape").value!=="Random";
    $("patternJoin").disabled=!$("patternBlendEdges").checked;
    $("patternJoinHint").textContent=$("patternBlendEdges").checked
        ?"Blending replaces the first and last part of the pattern inside the selection to meet the surrounding curve."
        :"The pattern fills the selection through both edges. The surrounding curve resumes with a cut outside the selection.";
    const patterns=(track||project.timeline.main[axis]).patterns||[];
    const listKey=JSON.stringify([project.timeline.active,axis,patterns.map(p=>[p.id,p.name,p.start,p.end])]);
    if(listKey!==patternListKey){
        patternListKey=listKey;
        $("appliedPattern").replaceChildren(...(patterns.length?patterns.map(p=>new Option(`${p.name} · ${(p.start/1000).toFixed(3)}–${(p.end/1000).toFixed(3)} s`,p.id)):[new Option("No saved patterns on this curve","")]));
        if(patterns.length)$("appliedPattern").value=patterns.at(-1).id;
    }
    $("appliedPattern").disabled=!patterns.length;
    const problem=locked()?"Unlock this curve before removing a pattern.":patternRemovalProblem(patterns,$("appliedPattern").value);
    $("removePattern").disabled=!!problem;$("removePattern").title=problem||"Restore this section to its curve before the pattern was applied, including any later point edits within the section.";
    selectionToolControls();
}
function previewPattern() {
    if(!project)return;patternControls();if($("previewPattern").disabled)return;
    discardPattern();discardReduction();discardNormalization();
    try{
        const {data,axis,track}=selected(),[start,end]=project.timeline.selection,options=patternOptions();
        options.protectedTimes=reductionBoundaries(project,track,axis,sceneCuts);
        options.unbounded=!!track;
        options.contextBounds=track?trackCoverage(project,track):[0,roundEven(project.metadata.duration_ms)];
        const result=(options.mode==="continue"?continuePattern:generatePattern)(data.scripts[axis].actions,start,end,options);
        patternDraft={...result,key:patternKey()};
        $("patternStatus").textContent=`Pink preview · ${result.summary} Apply changes this axis only.`;
        patternControls();render();
    }catch(error){$("patternStatus").textContent=error.message;render();}
}
$("previewPattern").onclick=previewPattern;
$("cancelPattern").onclick=()=>{discardPattern("Preview discarded. The curve is unchanged.");render();};
$("applyPattern").onclick=()=>{
    if(!project)return;patternControls();if($("applyPattern").disabled)return;
    const {data,axis,track}=selected(),draft=patternDraft;
    record();const target=track||project.timeline.main[axis];
    target.patterns=rememberPattern(target.patterns||[],data.scripts[axis].actions,...project.timeline.selection,draft.name||($("patternMode").value==="generate"?$("patternShape").value:"Continued motion"));
    data.scripts[axis]={...data.scripts[axis],actions:draft.actions};delete data.metrics?.[axis];
    commitSelected(data,axis,track);discardPattern();dirty();controls();render();
    const message=`Applied to ${trackName(track)||"Main"} · ${axis}. ${draft.summary} Undo restores the previous curve.`;
    $("patternStatus").textContent=message;$("selectionToolStatus").textContent=message;status(message);
};
$("appliedPattern").onchange=()=>{
    if(!project)return;const {axis,track}=selected(),patterns=(track||project.timeline.main[axis]).patterns||[];
    const entry=patterns.find(p=>p.id===$("appliedPattern").value);if(entry)setSelection(entry.start,entry.end);
};
$("removePattern").onclick=()=>{
    if(!project)return;patternControls();if($("removePattern").disabled)return;
    try{
        const {data,axis,track}=selected(),target=track||project.timeline.main[axis];
        const result=removePattern(data.scripts[axis].actions,target.patterns||[],$("appliedPattern").value);
        record();target.patterns=result.patterns;data.scripts[axis]={...data.scripts[axis],actions:result.actions};delete data.metrics?.[axis];
        commitSelected(data,axis,track);discardPattern();dirty();controls();render();
        const message=`Removed ${result.name} · restored the previous section on ${trackName(track)||"Main"} · ${axis}. Undo restores the pattern.`;
        $("patternStatus").textContent=message;status(message);
    }catch(error){$("patternStatus").textContent=error.message;}
};
$("patternRange").onclick=()=>{
    if(!project)return;const duration=$("patternDuration").valueAsNumber*1000;
    if(!Number.isFinite(duration)||duration<1||duration>3600000){$("patternStatus").textContent="Enter a duration between 0.001 and 3600 seconds.";return;}
    setSelection(currentMs,Math.min(project.metadata.duration_ms,currentMs+duration));
};
for(const input of $("patternPanel").querySelectorAll("input,select")){
    if(input.id==="appliedPattern")continue;
    const changed=()=>{
        const live=!!patternDraft||!!patternTimer;
        if(input.id==="patternMode"&&input.value!==patternMode){
            patternEdgeSettings[patternMode]={blend:$("patternBlendEdges").checked,ms:$("patternJoin").value};
            patternMode=input.value;const saved=patternEdgeSettings[patternMode];
            $("patternBlendEdges").checked=saved.blend;$("patternJoin").value=saved.ms;
        }
        discardPattern();patternControls();render();
        if(live&&input.id!=="patternDuration")patternTimer=setTimeout(previewPattern,180);
    };
    input.addEventListener("input",changed);input.addEventListener("change",changed);
}
async function toggleLock(target) {
    target.locked=!target.locked;
    // Unlock is explicit: Undo cannot reach behind a lock and replace its curve.
    history=[];$("undo").disabled=true;dragging=null;buildTracks();controls();dirty(false);render();
    if(session){try{await session.flush();}catch(error){status(error.message);}}
}
$("lockMain").onclick=()=>{if(project)toggleLock(project.timeline.main[$("axis").value]);};
bindCurve($("curve"),"main");
bindCurve($('sectionCurve'),time=>sectionAt(sectionBlocks,time)?.id??null);
$("selectMain").onclick=()=>selectLane("main");
$("tracks").addEventListener("scroll",render,{passive:true});
window.addEventListener("scroll",render,{passive:true});
$('restoreLatest').onclick=()=>{
    if(!project||!missingLatestSources(project).length)return;
    record();const restored=restoreLatestTracks(project,$('axis').value);
    buildTracks();chooseSection(restored[0].id);dirty(false);controls();render();
    status(`Restored ${restored.length} latest detection${restored.length===1?'':'s'} from saved data. Select a range and copy it to Main when ready.`);
};
$("addTrack").onclick=()=>{if(!project)return;const current=selected().track,source=defaultTrackSource(project,current);if(!source)return;record();const track=newTrack(project,source,current?.axis||$("axis").value);project.timeline.active=track.id;buildTracks();dirty();controls();render();$("tracks").lastElementChild?.scrollIntoView({block:"nearest"});};
$("markIn").onclick=()=>{if(project){const at=selectedCut?.at??currentMs;setSelection(at,Math.max(at,project.timeline.selection[1]));}};
$("markOut").onclick=()=>{if(project){const at=selectedCut?.at??currentMs;setSelection(Math.min(at,project.timeline.selection[0]),at);}};
for(const id of ["selectionStart","selectionEnd"])$(id).onchange=()=>{
    if(!project)return;
    let start=$("selectionStart").valueAsNumber*1000,end=$("selectionEnd").valueAsNumber*1000;
    if(![start,end].every(Number.isFinite))return;
    if(start>end){if(id==="selectionStart")end=start;else start=end;}
    setSelection(start,end);
};
$("selectTrack").onclick=()=>{const track=project&&selectionTrack(project);if(track)setSelection(...trackCoverage(project,track));};
$("join").onchange=()=>$("blendMs").disabled=$("join").value!=="blend";
function applySelection(whole){
    if(!project)return;const track=selectionTrack(project),problem=selectionProblem(project,track,whole);
    if(problem){$("selectionStatus").textContent=problem;return;}
    try{
        const [start,end]=project.timeline.selection,blendMs=$("blendMs").valueAsNumber;
        // Validate on a small copy before recording history or changing the main.
        const preview={...project,timeline:{...project.timeline}};
        const axes=copyTrackToMain(preview,track,{start,end,method:$("join").value,blendMs,whole});
        record();project.scripts=preview.scripts;project.metrics=preview.metrics;project.timeline.main=preview.timeline.main;
        dirty(false);controls();render();
        const message=`${whole?"Whole track":"Selection"} copied: ${trackName(track)} → Main ${axes.updated.join(", ")}.${axes.locked.length?` Locked axes kept: ${axes.locked.join(", ")}.`:""} Undo restores all copied axes.`;
        status(message);$("selectionStatus").textContent=message;
    }catch(error){status(error.message);$("selectionStatus").textContent=error.message;}
}
$("applySection").onclick=()=>applySelection(false);$("promoteTrack").onclick=()=>applySelection(true);
document.addEventListener("keydown",event=>{
    if(selectedCut&&!event.ctrlKey&&!event.metaKey&&!event.altKey){
        if(event.key==='Escape'){event.preventDefault();closeSceneCut(true);render();return;}
        if(event.target.closest('#sceneCutActions')||event.target===selectedCut.canvas){
            if(['ArrowLeft','ArrowRight'].includes(event.key)){event.preventDefault();navigateSceneCut(event.key==='ArrowLeft'?-1:1);return;}
            if(['i','o'].includes(event.key.toLowerCase())){event.preventDefault();$(event.key.toLowerCase()==='i'?'sceneCutIn':'sceneCutOut').click();return;}
        }
    }
    if(!project||event.defaultPrevented||event.isComposing||event.ctrlKey||event.metaKey||event.altKey||event.target.isContentEditable||event.target.closest('input,select,textarea,button,[role="textbox"]'))return;
    if(['Delete','Backspace'].includes(event.key)&&event.target===activeCurveCanvas()){
        event.preventDefault();if(!event.repeat)$('deleteSelectedPoints').click();return;
    }
    if(event.code==='Space'||event.key===' '){
        // Other media and interactive controls keep their own Space action.
        if(event.target.closest('audio,summary,a[href],[role="button"]'))return;
        event.preventDefault();
        if(!event.repeat)toggleVideoPlayback();
        return;
    }
    if(["+","=","-"].includes(event.key)&&event.target.closest(".curves")){event.preventDefault();zoomTimeline(view.span_ms*(event.key==="-"?2:.5));}
    if(event.key.toLowerCase()==="i"){$("markIn").click();event.preventDefault();}
    if(event.key.toLowerCase()==="o"){$("markOut").click();event.preventDefault();}
});
let lastOrbit;
$("skeleton").addEventListener("pointerdown",e=>{lastOrbit=[e.clientX,e.clientY];$("skeleton").setPointerCapture(e.pointerId);});
$("skeleton").addEventListener("pointermove",e=>{if(!lastOrbit)return;orbit.yaw+=(e.clientX-lastOrbit[0])*.01;orbit.pitch+=(e.clientY-lastOrbit[1])*.01;lastOrbit=[e.clientX,e.clientY];render();});
$("skeleton").addEventListener("pointerup",()=>lastOrbit=null);$("skeleton").addEventListener("pointercancel",()=>lastOrbit=null);
$("skeleton").addEventListener("wheel",e=>{e.preventDefault();orbit.zoom=Math.max(.1,Math.min(5,orbit.zoom*Math.exp(-e.deltaY*.001)));render();},{passive:false});
$('deviceFit').onclick=()=>{Object.assign(deviceOrbit,{yaw:.62,pitch:.27,zoom:1});render();};
const zoomDevice=factor=>{deviceOrbit.zoom=Math.max(.4,Math.min(4,deviceOrbit.zoom*factor));render();};
$('deviceZoomIn').onclick=()=>zoomDevice(1.2);$('deviceZoomOut').onclick=()=>zoomDevice(1/1.2);
$("device").addEventListener("change",()=>{
    preferredDevice=$("device").value;
    try{localStorage.setItem(deviceChoiceKey,preferredDevice);}catch{/* Keep this tab's choice. */}
    if(project)session?.changed();render();
});
window.addEventListener('storage',event=>{
    if(event.key!==deviceChoiceKey||!Object.hasOwn(DEVICE_INFO,event.newValue))return;
    preferredDevice=event.newValue;$("device").value=preferredDevice;if(project)render();
});
$("deviceSleeve").addEventListener("change",render);
let devicePointer;
$("robot").addEventListener("pointerdown",e=>{if(e.button!==0||devicePointer)return;devicePointer={id:e.pointerId,x:e.clientX,y:e.clientY};$("robot").setPointerCapture(e.pointerId);});
$("robot").addEventListener("pointermove",e=>{
    if(devicePointer?.id!==e.pointerId)return;
    deviceOrbit.yaw+=(e.clientX-devicePointer.x)*.009;
    deviceOrbit.pitch=Math.max(-1.25,Math.min(1.25,deviceOrbit.pitch+(e.clientY-devicePointer.y)*.009));
    devicePointer.x=e.clientX;devicePointer.y=e.clientY;render();
});
for(const event of ["pointerup","pointercancel","lostpointercapture"])$("robot").addEventListener(event,e=>{if(devicePointer?.id===e.pointerId)devicePointer=null;});
$("robot").addEventListener("wheel",e=>{e.preventDefault();zoomDevice(Math.exp(-e.deltaY*.001));},{passive:false});
$("robot").addEventListener("keydown",e=>{
    if(!["ArrowLeft","ArrowRight","ArrowUp","ArrowDown","+","=","-"].includes(e.key))return;
    e.preventDefault();
    if(e.key==="ArrowLeft")deviceOrbit.yaw-=.1;if(e.key==="ArrowRight")deviceOrbit.yaw+=.1;
    if(e.key==="ArrowUp")deviceOrbit.pitch-=.1;if(e.key==="ArrowDown")deviceOrbit.pitch+=.1;
    if(e.key==="+"||e.key==="=")deviceOrbit.zoom*=1.1;if(e.key==="-")deviceOrbit.zoom/=1.1;
    deviceOrbit.pitch=Math.max(-1.25,Math.min(1.25,deviceOrbit.pitch));deviceOrbit.zoom=Math.max(.4,Math.min(4,deviceOrbit.zoom));render();
});
$("projectFile").addEventListener("change",async e=>{try{install(JSON.parse(await e.target.files[0].text()));dirty(false);}catch(error){status(error.message);}});
$("videoFile").addEventListener("change",e=>{if(!e.target.files[0])return;const resume=!video.paused;if(localVideos[videoVariant])URL.revokeObjectURL(localVideos[videoVariant]);localVideoFiles[videoVariant]=e.target.files[0];videoURL=URL.createObjectURL(e.target.files[0]);localVideos[videoVariant]=videoURL;loadPreviewVideo(resume);status(`Local ${videoMapping?videoVariant:"source"} video loaded`);e.target.value="";render();});
$("videoVariant").onchange=()=>{const resume=!video.paused;videoVariant=$("videoVariant").value;videoChoices();loadPreviewVideo(resume);render();};
$("referenceFile").addEventListener("change",async e=>{if(!project){status("Open a project first");return;}try{const file=e.target.files[0],data=JSON.parse(await file.text()),actions=validateReference(data);record();project.references={...project.references,[$("axis").value]:{actions,offset_ms:0,source:{path:file.name},header_inverted:!!data.inverted,interpretation:"Positions compared as written; legacy headers not applied"}};dirty(false);controls();render();}catch(error){status(error.message);}});
$("referenceOffset").addEventListener("change",()=>{const ref=project?.references?.[$("axis").value],offset=Number($("referenceOffset").value);if(!ref||!Number.isFinite(offset))return;record();ref.offset_ms=offset;dirty(false);render();});
function downloadArchive(files,name) {
    const url=URL.createObjectURL(makeZip(files)),a=document.createElement("a");a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
}
$("downloadDevice").onclick=()=>{
    if(!project)return;
    try{
        const stem=project.metadata.source.path.split("/").at(-1).replace(/\.[^.]+$/,"");
        downloadArchive(deviceOutputFiles(project,stem),`${stem}-${project.device_output.profile}-L0.zip`);
        status("Adjusted L0 downloaded with its profile report and stroke-zone instructions");
    }catch(error){status(error.message);}
};
$("save").addEventListener("click",async()=>{
    if(!project)return;
    $("save").disabled=true;
    // Capture edits and the preview choice together before fetching the offline template.
    const snapshot=structuredClone({...project,preview:previewState()});
    const projectJSON=JSON.stringify(snapshot);
    try{
        if(!standaloneTemplate){
            const response=await fetch("viewer-standalone.html");
            if(!response.ok)throw new Error(`Offline viewer load failed (${response.status})`);
            standaloneTemplate=await response.text();
        }
        const html=standaloneTemplate.replace(/(<script id="s3f-project" type="application\/json">)[\s\S]*?(<\/script>)/,
            (_,open,close)=>open+projectJSON.replaceAll("<","\\u003c")+close);
        const stem=snapshot.metadata.source.path.split("/").at(-1).replace(/\.[^.]+$/,"");
        const files={"project.json":projectJSON,"viewer.html":"<!doctype html>\n"+html.replace(/^<!doctype html>\s*/i,"")};
        for(const [axis,script]of Object.entries(snapshot.scripts))files[stem+SUFFIX[axis]+".funscript"]=JSON.stringify(script);
        let outputNote="";
        if(snapshot.device_output?.profile&&snapshot.device_output.profile!=="none"){
            try{for(const [name,contents]of Object.entries(deviceOutputFiles(snapshot,stem)))files["device-output/"+name]=contents;outputNote=" · adjusted L0 included in device-output/";}
            catch(error){outputNote=` · authored scripts only; adjusted output omitted: ${error.message}`;}
        }
        downloadArchive(files,stem+"-motion.zip");
        status("Download created · extract and open viewer.html for offline playback"+outputNote);
    }catch(error){status(error.message);}finally{$("save").disabled=false;}
});
new ResizeObserver(render).observe(document.body);
new ResizeObserver(render).observe(floatingPanel);
const id=new URLSearchParams(location.search).get("project");
const embedded=document.getElementById("s3f-project");
if(embedded){try{const data=JSON.parse(embedded.textContent);if(data)install(data);}catch(error){status(error.message);}}
else if(id||session){try{
    if(!id){document.body.classList.add("waiting-for-workflow");$("workflowWaiting").hidden=false;}
    const fetchProject=async()=>{if(!id)return null;const response=await fetch(`../projects/${encodeURIComponent(id)}`);if(!response.ok)throw new Error(`Project load failed (${response.status})`);return response.json();};
    if(session)await session.load(fetchProject);else install(await fetchProject(),false,id);
}catch(error){status(error.message);}}
window.s3fEditorReady=true;
try{window.parent.s3fFolderEditorReady?.(window);}catch{/* Standalone viewer. */}
