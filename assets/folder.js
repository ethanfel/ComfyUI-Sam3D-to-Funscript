import {workflowHost} from './workflow-host.mjs';
import {handoffPlayhead,restoreFramePlayhead} from './video-preview.mjs?v=playhead-sync-1';
import {folderFoley} from './folder-foley.mjs?v=speech-batching-1';
import {matchesCategory,categoryChoices,categoryPlayback,categoryPicker} from './folder-categories.mjs?v=category-manager-1';
import {civitaiBrowser} from './civitai-browser.mjs?v=cotracker-drafts-1';
const uuid=()=>[...crypto.getRandomValues(new Uint8Array(16))].map(value=>value.toString(16).padStart(2,'0')).join('');
const $=id=>document.getElementById(id),params=new URLSearchParams(location.search),folder=params.get('folder'),node=params.get('node'),client=uuid();
const approvalCategoryPicker=categoryPicker($('approval-category'),()=>[...$('approval-categories').options].map(option=>option.value));
let listing=null,selected=null,current=null,busy=false,batching=false,batchStarting=false,queuedClip=null,reviewDirty=false,refreshing=false;
let variants=null,variantsLoading=null,variantsActive=false;
let categories=null,categoriesLoading=null,categoriesActive=false;
let series=null,seriesLoading=null,seriesActive=false;
let tagsDirty=false,tagger=null,taggerLoading=null;
let assessingDrafts=false,stopAssessing=false,assessingClip=null,assessmentMessage='';
let reviewPool='all',qualityDirty=false,retainedReviewClip=null;
let reviewSave=null,reviewSaveTimer;
const queueReviewKey=`s3f-folder-queue-review:${folder}`;
let queueReviewFilter=null;
try{const saved=localStorage.getItem(queueReviewKey);if(['all','finished'].includes(saved))queueReviewFilter=saved;}catch{}
const assessmentErrors=new Map();
let uploader=null,uploaderLoading=null;
let issues=[],issueIndex=-1,versions=[],compared=false,presetLoading=false,presetRequest=0;
let listingRequest=null,listingGeneration=0,lastListingRefresh=0,reviewGeneration=0,versionGeneration=0,listingPollToken=null;
let listingPollInFlight=false;
let intensityEstimate=null,intensityRequest=null,intensityRetry=0;
let civitaiReview=false,civitaiReviewClip=null,activeEditor='timeline';
let approvalClip=null,categorySource='';
const processingClips=new Set();
const selectedSubfolders=new Set(['']);
let subfolderPaths=[];
const reviewOrderKey=`s3f-folder-review:${folder}`;
let reviewOrder={mode:'alphabetical',scope:'',ids:[]};
try{
    const saved=JSON.parse(localStorage.getItem(reviewOrderKey));
    if(saved&&['alphabetical','random'].includes(saved.mode)&&typeof saved.scope==='string'&&Array.isArray(saved.ids))
        reviewOrder={mode:saved.mode,scope:saved.scope,ids:[...new Set(saved.ids.filter(id=>typeof id==='string'))]};
}catch{/* Review remains available when browser storage is disabled. */}
$('review-order').value=reviewOrder.mode;
for(const button of document.querySelectorAll('[data-folder-tool]'))button.onclick=()=>{
    $('folder-tools').open=true;
    const show=button.getAttribute('aria-expanded')!=='true';
    for(const control of document.querySelectorAll('[data-folder-tool]')){
        const active=show&&control===button,panel=$(control.dataset.folderTool);
        control.setAttribute('aria-expanded',String(active));panel.hidden=!active;panel.open=true;
    }
};
const pending=new Map(),frames=new Map(),labels={pending:'Without scripts',ignored:'Skipped for now',approved:'Approved',existing:'Existing funscript'};
// Private review notes are already persisted by the running server and survive approval/moves.
const foleyMarker='[Foley needed]';
const markedForFoley=entry=>(entry?.note||'').includes(foleyMarker);
// Older single-line note inputs can remove the separator but preserve the mark.
const reviewNoteText=note=>(note||'').replace(/\r?\n?\[Foley needed\]/g,'');
function reviewNote(){
    const note=reviewNoteText($('note').value);
    return $('mark-foley').checked?[note,foleyMarker].filter(Boolean).join('\n'):note;
}
const foleyMark=$('mark-foley-label'),foleyMarkHome=document.createComment('Local Foley reminder');
foleyMark.before(foleyMarkHome);
const foley=folderFoley({folder,videos:()=>[...frames.values()].filter(frame=>frame.dataset.clip===current?.id&&frame.dataset.prepared==='true').flatMap(frame=>[...frame.contentDocument?.querySelectorAll('video')||[]]),categories:()=>subfolderPaths,changed:(id,take,bindings)=>{const entry=listing?.entries.find(e=>e.id===id);if(entry&&(entry.foley!==take||JSON.stringify(entry.foley_categories||[])!==JSON.stringify(bindings))){entry.foley=take;entry.foley_categories=bindings;updateFolderChoices(categoryChoices(listing.entries));render();}}});
const queueClipStatus=entry=>entry.processing?'Processing':({waiting:entry.draft?'Draft queued for reprocessing':'Waiting for processing',downloading:'Downloading',processing:'Processing',ready:'Queue pass finished',error:'Processing failed',interrupted:'Processing interrupted',deferred:'Processing deferred'})[entry.queue_state]||'';
const clipStatus=entry=>[entry.status==='pending'&&entry.batch_result==='ready'?'Draft ready for review':labels[entry.status],queueClipStatus(entry),markedForFoley(entry)?'Marked for Foley':''].filter(Boolean).join(' · ');
let h3=null,h3Loading=null;
const editorLoads=new Map();
const cachedClips=new Map();
let prefetchTimer=null;
try{$('prefetch').checked=localStorage.getItem('s3f-folder-prefetch')!=='off';}catch{}
const autoQualityKey=`s3f-folder-auto-quality:${folder}`;
try{$('auto-quality-apply').checked=localStorage.getItem(autoQualityKey)==='on';}catch{}
function rememberAutoQuality(enabled){
    $('auto-quality-apply').checked=enabled;
    try{localStorage.setItem(autoQualityKey,enabled?'on':'off');}catch{/* Keep the choice for this window. */}
}
const prefetchControls=$('prefetch').closest('.prefetch-controls'),prefetchHome=document.createComment('Local preload controls');
prefetchControls.before(prefetchHome);
const presetFields={preferred_anchor:'anchor',smoothing_ms:'smoothing',range_mode:'range-mode',movement_range:'range',sample_fps:'fps',batch_size:'batch',cut_sensitivity:'cuts'};
const defaultPreset={preferred_anchor:'auto',smoothing_ms:30,range_mode:'adaptive',movement_range:.2,sample_fps:0,batch_size:8,cut_sensitivity:'normal'};
const gallery=civitaiBrowser($('civitai-panel'),{folder,
    openClip:async(id,options)=>{await act('open',id,{propagate:true});if(options&&(!options.current||options.current()))showEditor(options.processed||current?.batch_result==='ready'||current?.existing?.length?'motion':'timeline');},
    processClips:async ids=>{await act('bulk',null,{clip_ids:ids,propagate:true});},startQueue:()=>act('queue_start',null,{propagate:true}),refreshFolder:refresh,
    reviewState:()=>({entry:listing?.entries.find(e=>e.id===current?.id),busy,batching,processing:batchStarting&&queuedClip===current?.id,ready:!editorLoads.has('motion')&&!!motion()?.s3fEditorRevision}),
    reviewMode:(value,clip)=>{civitaiReview=value;civitaiReviewClip=clip;workbench();schedulePrefetch();},
    reviewChanged:()=>schedulePrefetch(),
    categorize:(id,clip,category)=>act('civitai_category',clip,{id,category,propagate:true}),
    decide:async(action,id,category)=>act('civitai_'+action,id,{category,propagate:true})});
const carouselRoot=document.createElement('nav');
carouselRoot.id='review-carousel';carouselRoot.hidden=true;
const carouselHome=document.createComment('Local review carousel');$('status').before(carouselHome,carouselRoot);
const carousel=reviewCarousel(carouselRoot,{
    thumbnail:entry=>/^[a-f0-9]{32}$/.test(entry.id)?new URL(`../civitai/${folder}/thumbnail/${entry.id}`,location.href).href:'',
    navigate:delta=>{const id=$('local-panel').hidden?(delta<0?'cv-previous':'cv-next'):(delta<0?'previous':'next');if(!$(id).disabled)$(id).click();}
});
function reviewNeighbors(){
    if(variantsActive||categoriesActive||seriesActive)return null;
    if($('local-panel').hidden)return civitaiReview?gallery.reviewCards():null;
    const entries=visibleEntries(),index=entries.findIndex(e=>e.id===current?.id),count=entries.length;
    return {current:listing?.entries.find(e=>e.id===current?.id)||current,
        previous:count>1&&index>=0?entries[(index-1+count)%count]:null,
        next:count?entries[index<0?0:(index+1)%count]:null,
        position:index>=0?`${index+1} / ${count}`:'Outside current filters',locked:busy};
}
function renderCarousel(){
    const remote=$('local-panel').hidden,neighbors=reviewNeighbors();
    carouselRoot.hidden=!!listing?.h3||!neighbors?.current;
    document.body.classList.toggle('has-review-carousel',!carouselRoot.hidden);
    if(carouselRoot.hidden)return;
    if(remote)$('clip-workbench').dataset.loadingLabel=neighbors.loading?'Opening selected clip…':'Clip unavailable · retry opening or choose another card.';
    if(remote){const parent=$('cv-review-panel');if(carouselRoot.parentElement!==parent)parent.firstElementChild.after(carouselRoot);}
    else if(carouselRoot.parentElement!==carouselHome.parentElement)carouselHome.after(carouselRoot);
    carousel.render(neighbors,entry=>{
        if(entry.id===current?.id)return editorLoads.size?'Loading…':clipStatus(entry)||'Current clip';
        const cached=cachedClips.get(entry.id);
        return cacheReady(cached)?'Ready to open':cached?.frames.size?'Preparing…':clipStatus(entry)||'Open clip';
    });
}
function assessableDrafts(){
    // `draft` only means a timeline was opened: it includes approved clips
    // and empty editor sessions. The review pools identify generated drafts.
    return audioSyncScope().filter(e=>matchesQueueReview(e)&&e.status==='pending'&&e.draft&&['candidate','manual'].includes(e.review_pool)
        &&!e.processing&&!e.audio_sync&&!e.civitai_set_aside);
}
function draftCheckScope(){const eligible=assessableDrafts(),unchecked=eligible.filter(e=>e.auto_quality?.version!==listing?.auto_quality_version);return {entries:unchecked.length?unchecked:eligible,recheck:!!eligible.length&&!unchecked.length};}
function matchesQueueReview(entry){return listing?.h3||reviewPool==='foley'||queueReviewFilter!=='finished'||entry.queue_state==='ready'&&!entry.processing;}
function retainingReviewClip(){return !!current&&retainedReviewClip===current.id&&listing?.entries.some(e=>e.id===current.id&&e.status!=='ignored');}
function reviewPoolControls(entry,locked){
    $('review-pools').hidden=!!listing?.h3;
    const scope=audioSyncScope().filter(matchesQueueReview);
    for(const [key,label] of [['all','All clips'],['candidate','Ready to review'],['manual','Manual drafts'],['foley','Foley later']]){
        const button=$('pool-'+key),count=key==='foley'?audioSyncScope().filter(e=>e.status!=='ignored'&&markedForFoley(e)).length:key==='all'?scope.length:scope.filter(e=>e.review_pool===key).length;
        button.textContent=`${label} · ${count}`;button.setAttribute('aria-pressed',String(reviewPool===key));button.disabled=busy||key!=='all'&&!listing?.curated_review;
    }
    const tagging=scope.filter(e=>e.status==='pending'&&e.auto_tags==='pending').length;
    $('pool-hint').textContent=(!listing?.curated_review?'Restart ComfyUI after processing finishes to enable review lists.':reviewPool==='foley'?'Clips marked for Foley, including approved scripts. Open Foley & voice when ready; uncheck Mark for Foley when finished.':reviewPool==='candidate'?'4–5 star automatic drafts with a clear source choice already in Main. Preview, then approve or send to Manual drafts.':reviewPool==='manual'?'Drafts to improve or compare source choices, including candidates you sent back.':'Choose Ready to review for a quick approval pass.')+(tagging?` ${tagging} clips awaiting tags.`:'');
    if(retainingReviewClip()&&!visibleEntries().some(e=>e.id===current.id))$('pool-hint').textContent=entry?.processing?'Current clip is processing. Its editors stay visible; editing resumes when processing finishes. Your list filters are unchanged.':(entry?.review_pool&&entry.review_pool!==reviewPool?`Current clip is now in ${entry.review_pool==='candidate'?'Ready to review':'Manual drafts'}.`:'Current clip no longer matches these filters.')+' Kept open so you can finish editing; your list filters are unchanged.';
    $('pool-hint').hidden=reviewPool!=='foley'&&!!listing?.curated_review&&!tagging&&!(retainingReviewClip()&&!visibleEntries().some(e=>e.id===current.id));
    $('review-pools').title=$('pool-hint').textContent;
    $('manual-next').hidden=!!listing?.h3||entry?.review_pool!=='candidate'||civitaiReview;
    $('manual-next').disabled=busy||locked||!entry||entry.id!==current?.id;
    $('filter').closest('label').hidden=reviewPool!=='all'&&!listing?.h3;
}
async function chooseReviewPool(pool){
    if(busy)return;
    retainedReviewClip=null;reviewPool=pool;$('filter').value='active';$('quality-filter').value=$('auto-quality-filter').value='all';
    render();
    const entries=visibleEntries();
    if(entries.length&&!entries.some(e=>e.id===selected))await act('open',entries[0].id);
    if(pool==='candidate')showEditor('motion');
    schedulePrefetch();
}
function qualitySuggestionControls(entry,locked){
    const supported=listing?.auto_quality_version>=4,suggestion=entry?.auto_quality,level=entry?.audio_sync?0:suggestion?.level||0;
    $('auto-quality-tools').hidden=$('auto-quality-row').hidden=!!listing?.h3;
    $('auto-quality-suggestion').textContent=level?`Suggested ${'★'.repeat(level)} · ${level}/5 · automatic draft`:'Automatic draft · not rated';
    $('auto-quality-suggestion').classList.toggle('clean-draft',!!suggestion?.clean&&!entry?.audio_sync);
    $('auto-quality-current').disabled=!supported||busy||locked||editorLoads.has('motion')||!entry?.draft||assessingDrafts;
    $('auto-quality-current').textContent=assessingClip===entry?.id?'Analyzing…':'Select best curves';
    $('auto-quality-use').hidden=!level;
    $('auto-quality-use').disabled=busy||locked||!level;
    $('auto-quality-apply').disabled=busy||locked||!supported||!entry;
    $('auto-quality-reason').textContent=assessmentErrors.get(entry?.id)||(!supported?'Restart ComfyUI after processing finishes to enable saved curve selection.':suggestion?.version!==listing?.auto_quality_version&&level?'Analyze this draft again to select its best saved curves for Main.':level>=4&&suggestion?.main_ready===false?'Main differs from the automatic selection or is edited/locked. Kept in Manual drafts; your edits are preserved.':suggestion?.selection_clear===false&&level?`${entry?.review_pool==='candidate'?'Ready to review · ':''}${suggestion.reasons.join(' ')}`:suggestion?.main_ready&&suggestion?.level>=4?`Main: ${suggestion.anchors.join(', ')} · ${suggestion.review_notes?.length?suggestion.review_notes.join(' '):'Preview, then approve. Suggested stars are accepted if you have not rated this clip.'}`:suggestion?.clean?'Strong source curves; Main still needs a manual review.':suggestion?.reasons?.join(' ')||'Select the best saved curves for untouched automatic Main; manual edits and your rating are kept.');
    const scope=draftCheckScope();
    $('auto-quality-batch').disabled=!supported||busy||assessingDrafts||!scope.entries.length;
    $('auto-quality-batch').textContent=`${scope.recheck?'Recheck':'Check'} existing drafts (${scope.entries.length})`;
    $('auto-quality-batch').title=(scope.recheck?'All eligible drafts have been checked. Click to compare their saved curves again. ':'')+'Compare saved sources and update untouched automatic Main in unapproved drafts. Manual edits and locked curves are kept. Approved clips, empty editors, skipped and set-aside clips are excluded.';
    $('auto-quality-stop').hidden=!assessingDrafts;
    $('auto-quality-stop').disabled=stopAssessing;
    $('auto-quality-progress').textContent=assessmentMessage;
}
async function analyzeDrafts(entries){
    if(assessingDrafts||!(listing?.auto_quality_version>=4)||!entries.length||busy)return;
    // Snapshot IDs, not the live filtered list: each saved draft is read once.
    assessingDrafts=true;stopAssessing=false;let completed=0,failed=0,updated=0;
    try{
        for(const entry of entries){
            if(stopAssessing)break;
            if(current?.id===entry.id&&visibleEntries().some(e=>e.id===entry.id))retainedReviewClip=entry.id;
            assessingClip=entry.id;assessmentErrors.delete(entry.id);
            assessmentMessage=`Analyzing unapproved drafts · ${completed+failed} / ${entries.length} clips`;render();
            try{
                if(current?.id===entry.id){
                    if(editorLoads.has('motion'))throw new Error('Wait for Motion Studio to load, then analyze this draft.');
                    await saveReview();
                    await motion()?.s3fFlush?.();
                }
                const response=await fetch(new URL(`../folders/${folder}/auto_quality`,location.href),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({clip:entry.id,select_sources:true}),signal:AbortSignal.timeout(120000)});
                if(!response.ok)throw new Error(await response.text());
                const result=await response.json(),saved=listing.entries.find(e=>e.id===entry.id);
                if(saved){Object.assign(saved,result.entry||{auto_quality:result.auto_quality,tags:result.tags,tag_sources:result.tag_sources});}
                if(result.main_updated){
                    updated++;removeCachedClip(entry.id);
                    if(current?.id===entry.id)await refreshResult(entry.id,{timeline:false});
                }
                completed++;
            }catch(error){failed++;assessmentErrors.set(entry.id,error.message);}
        }
    }finally{
        assessingDrafts=false;assessingClip=null;
        assessmentMessage=`${stopAssessing?'Stopped · ':''}${completed} draft${completed===1?'':'s'} checked · ${completed===1&&!updated?'Main kept as saved':`Main updated in ${updated}`}${failed?` · ${failed} failed; retry this clip`:''}`;render();
    }
}
function tagControls(locked){
    tagger?.render(listing?.tagging===true,busy||locked);
    if(listing?.tagging&&!tagger&&!taggerLoading){
        taggerLoading=import('./folder-tags.mjs?v=2').then(({folderTags})=>{
            tagger=folderTags({folder,scope:()=>audioSyncScope().filter(e=>e.status!=='ignored'),selected:()=>current?.id,saveReview:()=>act('review',null,{propagate:true}),refresh,status});render();
        }).catch(error=>status('Could not load tag controls: '+error.message,true));
    }
}
function uploadControls(){
    uploader?.render(listing?.dataset_upload===true,busy||editorLoads.has('motion'));
    if(listing?.dataset_upload&&!uploader&&!uploaderLoading){
        uploaderLoading=import('./folder-upload.mjs?v=hf-content-sync-2').then(({folderUpload})=>{
            uploader=folderUpload({folder,saveEdits:()=>act('prepare-upload',null,{propagate:true})});render();
        }).catch(error=>status('Could not load upload controls: '+error.message,true));
    }
}
function workbench(){
    if(variantsActive||categoriesActive||seriesActive){$('clip-workbench').hidden=true;prefetchControls.hidden=true;pauseEditors();return;}
    prefetchControls.hidden=false;
    const remote=$('local-panel').hidden;
    const preloadParent=remote&&civitaiReview?$('cv-review-panel'):prefetchHome.parentElement;
    if(prefetchControls.parentElement!==preloadParent){
        if(remote&&civitaiReview)$('cv-review-status').before(prefetchControls);
        else prefetchHome.after(prefetchControls);
    }
    const switching=remote&&civitaiReview&&(!civitaiReviewClip||current?.id!==civitaiReviewClip);
    if(remote&&civitaiReview){
        const approve=$('cv-approve');if(approve&&foleyMark.parentElement!==approve.parentElement)approve.before(foleyMark);
    }else if(foleyMark.parentElement!==foleyMarkHome.parentElement)foleyMarkHome.after(foleyMark);
    const markEntry=listing?.entries.find(e=>e.id===selected);
    $('mark-foley').disabled=switching||busy||!markEntry||markEntry.id!==current?.id||markEntry.status==='ignored'
        ||markEntry.processing||assessingClip===markEntry.id||(batchStarting&&queuedClip===markEntry.id);
    $('clip-workbench').hidden=(remote&&(!civitaiReview||!current))||(listing?.h3&&(!h3||!h3.reviewVisible()||!h3.matchesPage(current)))||(!remote&&!listing?.h3&&(reviewPool!=='all'||queueReviewFilter==='finished')&&!retainingReviewClip()&&!visibleEntries().some(e=>e.id===current?.id));
    $('clip-workbench').classList.toggle('review-switching',switching);
    $('clip-workbench').inert=switching;
    if(switching)$('clip-workbench').setAttribute('aria-busy','true');else $('clip-workbench').removeAttribute('aria-busy');
    $('clip-workbench').classList.toggle('civitai-review',remote&&civitaiReview);
    $('approve').parentElement.hidden=civitaiReview&&$('local-panel').hidden;
    $('approval-destination').hidden=$('local-panel').hidden||!categoryEditable(listing?.entries.find(e=>e.id===selected));
    $('folder-shortcuts').hidden=civitaiReview&&$('local-panel').hidden;
    if($('clip-workbench').hidden||switching)pauseEditors();
}
function pauseMedia(frame){frame.contentDocument?.querySelectorAll('video,audio').forEach(media=>media.pause());frame.contentWindow.s3fPausePreview?.();}
function pauseEditors(except=null){for(const frame of frames.values())if(frame!==except)pauseMedia(frame);}
function restoreEditorScroll(frame){
    if(frame.s3fScrollY===undefined||!frame.getClientRects().length)return;
    frame.contentWindow.scrollTo(0,frame.s3fScrollY);delete frame.s3fScrollY;
}
function showEditor(kind,scroll=false){
    const changed=activeEditor!==kind;
    if(changed){
        const clipFrames=[...frames.values()].filter(frame=>frame.dataset.clip===current?.id);
        handoffPlayhead(clipFrames.find(frame=>frame.dataset.kind===activeEditor),clipFrames.find(frame=>frame.dataset.kind===kind));
    }
    activeEditor=kind;
    for(const [name,panel]of [['timeline','processing'],['motion','result']]){
        const selected=name===kind,tab=$(`${name}-tab`);
        tab.setAttribute('aria-selected',String(selected));tab.tabIndex=selected?0:-1;$(panel).hidden=!selected;
    }
    for(const frame of frames.values()){
        if(frame.dataset.kind!==kind||$('clip-workbench').hidden)pauseMedia(frame);
        else if(!editorLoads.has(kind)){
            restoreEditorScroll(frame);
            if(changed)frame.contentWindow.dispatchEvent(new Event('s3f-editor-visible'));
        }
    }
    if(scroll)$('editors').scrollIntoView({behavior:'smooth',block:'start'});
}
for(const kind of ['timeline','motion'])$(`${kind}-tab`).onclick=()=>showEditor(kind);
$('editor-tabs').addEventListener('keydown',event=>{
    if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;
    event.preventDefault();const kind=event.key==='Home'?'timeline':event.key==='End'?'motion':activeEditor==='timeline'?'motion':'timeline';
    showEditor(kind);$(`${kind}-tab`).focus();
});
function closeSeries(){seriesActive=false;series?.deactivate();$('series-panel').hidden=true;$('series-tab').setAttribute('aria-pressed','false');}
function showLibrary(remote){
    closeSeries();
    categoriesActive=false;categories?.deactivate();$('categories-panel').hidden=true;$('categories-tab').setAttribute('aria-pressed','false');
    variantsActive=false;variants?.deactivate();$('variants-panel').hidden=true;$('variants-tab').setAttribute('aria-pressed','false');
    $('local-panel').hidden=remote;$('civitai-panel').hidden=!remote;
    $('local-tab').setAttribute('aria-pressed',String(!remote));$('civitai-tab').setAttribute('aria-pressed',String(remote));
    workbench();
    if(remote){pauseEditors();void gallery.activate().catch(error=>status(error.message,true));}
    else gallery.deactivate();
    schedulePrefetch();
}
$('local-tab').onclick=()=>showLibrary(false);$('civitai-tab').onclick=()=>showLibrary(true);
$('variants-tab').onclick=async()=>{
    closeSeries();
    categoriesActive=false;categories?.deactivate();$('categories-panel').hidden=true;$('categories-tab').setAttribute('aria-pressed','false');
    variantsActive=true;$('variants-panel').hidden=false;$('local-panel').hidden=$('civitai-panel').hidden=true;
    for(const id of ['local-tab','civitai-tab','variants-tab'])$(id).setAttribute('aria-pressed',String(id==='variants-tab'));
    gallery.deactivate();workbench();renderCarousel();clearTimeout(prefetchTimer);prefetchTimer=null;
    try{
        if(!variantsLoading)variantsLoading=import('./folder-variants.mjs?v=vllm-force-local-1').then(({folderVariants})=>variants=folderVariants($('variants-panel'),{folder}));
        await variantsLoading;
        if(variantsActive)await variants.activate(listing);
    }catch(error){variantsLoading=null;$('variants-panel').textContent='Could not open Video variants: '+error.message;}
};
$('categories-tab').onclick=async()=>{
    closeSeries();
    categoriesActive=true;variantsActive=false;variants?.deactivate();gallery.deactivate();
    $('categories-panel').hidden=false;$('local-panel').hidden=$('civitai-panel').hidden=$('variants-panel').hidden=true;
    for(const id of ['local-tab','civitai-tab','variants-tab','categories-tab'])$(id).setAttribute('aria-pressed',String(id==='categories-tab'));
    workbench();renderCarousel();clearTimeout(prefetchTimer);prefetchTimer=null;
    try{
        if(!categoriesLoading)categoriesLoading=import('./category-manager.mjs?v=unreviewed-2').then(({categoryManager})=>categories=categoryManager($('categories-panel'),{folder,changed:refresh,openClip:async id=>{showLibrary(false);await act('open',id,{propagate:true});}}));
        await categoriesLoading;if(categoriesActive)await categories.activate();
    }catch(error){categoriesLoading=null;$('categories-panel').textContent='Could not open Category manager: '+error.message;}
};
$('series-tab').onclick=async()=>{
    seriesActive=true;categoriesActive=variantsActive=false;categories?.deactivate();variants?.deactivate();gallery.deactivate();
    $('series-panel').hidden=false;for(const id of ['local-panel','civitai-panel','variants-panel','categories-panel'])$(id).hidden=true;
    for(const id of ['local-tab','civitai-tab','variants-tab','categories-tab','series-tab'])$(id).setAttribute('aria-pressed',String(id==='series-tab'));
    workbench();renderCarousel();clearTimeout(prefetchTimer);prefetchTimer=null;
    try{
        if(!seriesLoading)seriesLoading=import('./series-builder.mjs?v=author-progress-2').then(({seriesBuilder})=>series=seriesBuilder($('series-panel'),{folder,openBrowser:()=>showLibrary(true),openClip:async id=>{showLibrary(false);await act('open',id,{propagate:true});}}));
        await seriesLoading;if(seriesActive)await series.activate();
    }catch(error){seriesLoading=null;$('series-panel').textContent='Could not open Series: '+error.message;}
};
function status(text,error=false){
    $('status').textContent=text;$('status').classList.toggle('error',error);
    $('status').classList.toggle('idle-hint',!error&&(text.startsWith('Library loaded ·')||['Clip ready. Process, refine and review the result below.','Browse clips with the arrows, or choose folders to bulk process unscripted videos.'].includes(text)));
}
function motion(){return frames.get(`motion:${current?.editor_session}`)?.contentWindow;}
function intensityKey(){
    if(!current||current.id!==selected||editorLoads.has('motion'))return null;
    const revision=motion()?.s3fEditorRevision?.();
    return revision>0?`${current.id}:${revision}`:null;
}
function intensityControls(entry){
    const supported=['auto','manual'].includes(entry?.intensity_mode);
    $('intensity-auto').disabled=$('intensity').disabled||!supported;
    if(!reviewDirty)$('intensity-auto').checked=supported&&entry.intensity_mode==='auto';
    const automatic=$('intensity-auto').checked,estimate=intensityEstimate?.key===intensityKey()?intensityEstimate:null;
    if(automatic&&estimate&&Number($('intensity').value)!==estimate.level){
        $('intensity').value=String(estimate.level);reviewDirty=true;
    }
    $('intensity-estimate').textContent=!supported?'Restart ComfyUI to enable Auto':estimate
        ?estimate.level?`${automatic?'Auto':'Manual · estimate '+estimate.level} · Main L0 · ${estimate.typical_range}% range · ${estimate.cycles_per_second} cycles/s`:'Add a Main L0 curve to estimate intensity.'
        :automatic?'Estimating Main L0…':'Manual';
    $('intensity-estimate').title='Estimate from sustained curve speed and travel. Scene cuts and tiny jitter are discounted. This is relative intensity, not device speed.';
    $('intensity-meter').value=Number($('intensity').value);
    $('intensity-meter').title=$('intensity').selectedOptions[0]?.textContent||'Unrated';
}
async function refreshIntensity(){
    const entry=listing?.entries.find(e=>e.id===selected),key=intensityKey();
    if(busy||entry?.processing||!entry?.intensity_mode||!key||key===intensityEstimate?.key||key===intensityRequest?.key||Date.now()<intensityRetry)return;
    const pending={key};intensityRequest=pending;
    try{
        const result=await request('intensity',entry.id);
        if(key!==intensityKey()||result.clip!==current?.id||result.revision!==motion()?.s3fEditorRevision?.())return;
        intensityEstimate={...result,key};intensityRetry=0;render();
    }catch{
        if(key===intensityKey()){
            intensityRetry=Date.now()+5000;
            $('intensity-estimate').textContent='Estimate unavailable · retrying. Manual intensity is available.';
        }
    }finally{if(intensityRequest===pending)intensityRequest=null;}
}
function inSubfolder(e){return listing?.h3?(h3?h3.accepts(e):(e.h3?.main??e.h3?.latest)):[...selectedSubfolders].some(sub=>matchesCategory(e,sub));}
function audioSyncScope(){return (listing?.entries||[]).filter(inSubfolder);}
function audioSyncControls(){
    const entries=audioSyncScope(),marked=entries.filter(e=>e.audio_sync).length,supported=listing?.bulk_audio_sync===true;
    const scope=listing?.h3?'selected page and take scope':[...selectedSubfolders].map(path=>path||'Whole folder').join(' + ')||'No folders selected';
    $('bulk-audio-count').textContent=`${entries.length} clips · ${marked} marked Audio sync · ${scope}`;
    $('bulk-audio-mark').disabled=busy||!supported||marked===entries.length;
    $('bulk-audio-clear').disabled=busy||!supported||!marked;
    $('bulk-audio-hint').textContent=!supported?'Restart ComfyUI after processing finishes to enable bulk Audio sync.':`Labels all drafts, approved and skipped clips in the ${listing?.h3?'page and take scope':'selected folders and their nested folders'} for dataset exports. Show, Quality and Find only filter review. The curves are unchanged.`;
}
function folderCandidates(){return (listing?.entries||[]).filter(e=>inSubfolder(e)&&e.status==='pending'&&!e.civitai_set_aside&&e.batch_result!=='ready'&&e.h3?.render_mode!=='still');}
function folderScope(){return !listing?.h3&&selectedSubfolders.size===1?{subfolder:[...selectedSubfolders][0]}:{clip_ids:folderCandidates().map(e=>e.id)};}
function folderSelectionChanged(){
    retainedReviewClip=null;
    render();void loadPreset().catch(error=>status(error.message,true));
}
function showFolderPicker(open){
    $('subfolder-menu').hidden=!open;$('subfolder').setAttribute('aria-expanded',String(open));
    if(open)$('subfolder-search').focus();
}
function updateFolderChoices(paths){
    if(JSON.stringify(paths)===JSON.stringify(subfolderPaths))return;
    subfolderPaths=paths;
    $('subfolder-options').replaceChildren(...paths.map(path=>{
        const label=document.createElement('label'),input=document.createElement('input');input.type='checkbox';input.value=path;
        label.append(input,document.createTextNode(path));input.onchange=()=>{
            selectedSubfolders.delete('');
            if(input.checked)selectedSubfolders.add(path);else selectedSubfolders.delete(path);
            folderSelectionChanged();
        };return label;
    }));
    let changed=false;for(const path of selectedSubfolders)if(path&&!paths.includes(path)){selectedSubfolders.delete(path);changed=true;}
    if(changed)folderSelectionChanged();
}
function renderFolderPicker(){
    const all=selectedSubfolders.has(''),paths=[...selectedSubfolders],query=$('subfolder-search').value.toLowerCase();
    $('subfolder').textContent=all?'Whole folder':paths.length===1?paths[0]:paths.length?`${paths.length} folders selected`:'Choose folders';
    $('subfolder').title=paths.join('\n');$('subfolder-whole').setAttribute('aria-pressed',String(all));
    for(const id of ['subfolder-whole','subfolder-clear','subfolder-search'])$(id).disabled=busy;
    let matches=0;
    for(const input of $('subfolder-options').querySelectorAll('input')){
        input.checked=selectedSubfolders.has(input.value);input.disabled=busy;
        input.parentElement.hidden=!input.value.toLowerCase().includes(query);if(!input.parentElement.hidden)matches++;
    }
    $('subfolder-empty').hidden=matches>0;
    $('subfolder-count').textContent=all?'Whole folder, including nested folders':`${paths.length} folders selected · nested folders included`;
}
function saveReviewOrder(){try{localStorage.setItem(reviewOrderKey,JSON.stringify(reviewOrder));}catch{/* Keep the order for this window. */}}
function shuffled(values){
    const result=[...values];
    for(let i=result.length-1;i>0;i--){const j=Math.floor(Math.random()*(i+1));[result[i],result[j]]=[result[j],result[i]];}
    return result;
}
function mixedFolderOrder(entries,firstId=null){
    const first=entries.find(e=>e.id===firstId),groups=new Map(),parent=e=>e.name.slice(0,e.name.lastIndexOf('/')+1);
    for(const entry of entries)if(entry!==first){const name=parent(entry);if(!groups.has(name))groups.set(name,[]);groups.get(name).push(entry.id);}
    const folders=shuffled([...groups.keys()]);
    // The open clip starts the pass. Prefer another folder immediately after it.
    if(first&&folders.includes(parent(first))){folders.splice(folders.indexOf(parent(first)),1);folders.push(parent(first));}
    const queues=folders.map(name=>shuffled(groups.get(name))),ids=first?[first.id]:[];
    while(queues.some(queue=>queue.length))for(const queue of queues)if(queue.length)ids.push(queue.pop());
    return ids;
}
function visibleEntries(){
    if(!listing)return [];
    const filter=$('filter').value,quality=$('quality-filter').value,autoQuality=listing.h3?'all':$('auto-quality-filter').value,query=$('search').value.toLowerCase();
    const entries=listing.entries.filter(e=>matchesQueueReview(e)&&inSubfolder(e)&&(e.h3?.label||e.name).toLowerCase().includes(query)
    &&(reviewPool==='foley'&&!listing.h3?e.status!=='ignored'&&markedForFoley(e):reviewPool!=='all'&&!listing.h3?e.review_pool===reviewPool:filter==='all'||filter==='active'&&e.status!=='ignored'||filter==='ready'&&e.status==='pending'&&e.batch_result==='ready'||filter==='done'&&['existing','approved'].includes(e.status)||e.status===filter)
    &&(quality==='all'||quality==='low'&&e.quality>=1&&e.quality<=2||Number(quality)===(e.quality||0))
    &&(autoQuality==='all'||autoQuality==='low'&&e.auto_quality?.level>=1&&e.auto_quality.level<=2||Number(autoQuality)===(e.auto_quality?.level||0)));
    if(listing.h3||reviewOrder.mode!=='random')return entries;
    const scope=JSON.stringify([[...selectedSubfolders].sort(),reviewPool,queueReviewFilter,filter,quality,autoQuality,query]),byId=new Map(entries.map(e=>[e.id,e]));
    let ids;
    if(scope!==reviewOrder.scope)ids=mixedFolderOrder(entries,selected);
    else{
        ids=reviewOrder.ids.filter(id=>byId.has(id));const known=new Set(ids);
        ids.push(...mixedFolderOrder(entries.filter(e=>!known.has(e.id))));
    }
    if(scope!==reviewOrder.scope||JSON.stringify(ids)!==JSON.stringify(reviewOrder.ids)){
        reviewOrder={...reviewOrder,scope,ids};saveReviewOrder();
    }
    return ids.map(id=>byId.get(id));
}
function batchStatus(batch){
    if(!batch){$('batch-status').textContent='';return;}
    const stages={complete:'Complete',paused:'Paused after clip',stopped:'Stopped · drafts kept',interrupted:'Interrupted · drafts kept',running:'Processing'};
    const eta=Number.isFinite(batch.eta_seconds)?` · about ${Math.max(1,Math.ceil(batch.eta_seconds/60))} min remaining`:'';
    $('batch-status').textContent=`${stages[batch.stage]||batch.stage} · ${batch.completed.length} / ${batch.total} drafts ready · ${batch.failed.length} failed${batch.current?' · '+batch.current:''}${eta}`
        +(batch.deferred?.length?`\n${batch.deferred.length} clips deferred while open for review.`:'')
        +(batch.failed.length?'\n'+batch.failed.map(e=>`${e.name}: ${e.error}`).join('\n'):'');
}
function civitaiId(entry){
    return entry?.civitai_id||entry?.name.split('/').at(-1).match(/(?:^|_)civitai_([1-9]\d*)(?:_|\.)/i)?.[1];
}
function categoryEditable(entry){return !!entry&&!listing?.h3&&(entry.civitai_temporary||!!civitaiId(entry));}
function clipCategory(entry){
    if(!entry?.civitai_temporary)return entry?.name.split('/').slice(0,-1).join('/')||'';
    const paths=[...new Set(entry.category_paths||[])];
    const destinations=paths.filter(path=>!paths.some(other=>other.startsWith(path+'/')));
    if(destinations.length===1)return destinations[0];
    return !destinations.length||destinations.includes(entry.category_hint)?entry.category_hint||'':'';
}
function render(){
    if(variantsActive)variants?.setListing(listing);
    const entries=listing?.entries||[],entry=entries.find(e=>e.id===selected),visible=visibleEntries(),analyzing=!!entry&&assessingClip===entry.id,locked=analyzing||!!entry?.processing||(batchStarting&&entry?.id===queuedClip);
    if(entry&&current?.id===entry.id){
        if(entry.processing)processingClips.add(entry.id);
        else if(processingClips.delete(entry.id))void refreshResult(entry.id).catch(error=>status(error.message,true));
    }
    for(const frame of frames.values())frame.inert=busy||locked||editorLoads.has(frame.dataset.kind);
    $('root').textContent=listing?.root||'';$('counts').textContent=listing?Object.entries(listing.counts).map(([k,v])=>`${v} ${labels[k].toLowerCase()}`).join(' · '):'';
    $('selected').textContent=current?(current.h3?.label||(current.civitai_temporary?current.name.split('/').at(-1)+' · Temporary review':current.name)):'Select a video';$('detail').textContent=entry?`${clipStatus(entry)}${analyzing?' · selecting saved curves':locked?' · processing · this clip is read-only':entry.batch_result==='ready'?'':entry.draft?' · saved draft':''}${entry.script_warning?' · '+entry.script_warning:''}${entry.error?' · last batch: '+entry.error:''}`:'';
    const temporary=!!entry?.civitai_temporary,category=$('approval-category'),categoryClipChanged=approvalClip!==entry?.id,categoryValue=clipCategory(entry);
    // Keep typed destinations through polling; follow externally applied moves
    // only when this input still shows the previous saved category.
    if(categoryClipChanged||category.value===categorySource)category.value=categoryValue;
    if(categoryClipChanged)approvalCategoryPicker.close();
    approvalClip=entry?.id;categorySource=categoryValue;
    $('approval-destination').hidden=!categoryEditable(entry)||$('local-panel').hidden;
    $('category-label').textContent=temporary?'Save into category':'Category / folder';
    $('move-category').hidden=temporary;
    $('move-category').disabled=busy||locked||editorLoads.size>0||!entry||entry.id!==current?.id||!listing?.recursive||!category.value.trim()||category.value.trim()===categoryValue;
    $('category-hint').textContent=temporary?'Choose or type a folder; approval saves the video and Main scripts there.':!listing?.recursive?'Enable include_subfolders on the Folder node to move clips into categories.':'Choose or type a folder, then Move to category. Moves the video and saved scripts together; keeps your draft and review.';
    category.title=$('category-hint').textContent;
    category.disabled=busy||locked||!entry;
    if(categoryEditable(entry)&&(categoryClipChanged||document.activeElement!==category)){
        const categories=new Set(gallery.categoryNames());
        for(const e of entries){
            for(const path of e.category_paths||[])categories.add(path);
            if(e.category_hint)categories.add(e.category_hint);
            if(!e.civitai_temporary&&e.name.includes('/'))categories.add(e.name.slice(0,e.name.lastIndexOf('/')));
        }
        const names=[...categories].sort((a,b)=>a.localeCompare(b)),suggestions=$('approval-categories');
        if(names.length!==suggestions.options.length||names.some((name,i)=>suggestions.options[i].value!==name))
            suggestions.replaceChildren(...names.map(name=>new Option(name,name)));
    }
    approvalCategoryPicker.refresh();
    $('approve').textContent=temporary?'Approve & save in category':entry?.existing.length?'Approve & replace scripts':'Approve & save next to video';
    $('approval-hint').textContent=temporary?'This is a temporary download. Choose or type a destination category above, then approve to save the video and Main funscripts there. Until approval, it remains a draft.':'Approval saves the Main curves from Motion Studio. After reprocessing, copy the source sections you want into Main before approving. Replacing approved scripts keeps a backup of the previous files.';
    for(const id of ['review','note','quality','save-version','restore-version','rate-version'])$(id).disabled=busy||locked||!entry;
    $('clip-tags').disabled=busy||locked||!listing?.tagging||!entry;
    $('clip-tags-origin').textContent=Object.entries(entry?.tag_sources||{}).map(([source,tags])=>`${source}: ${tags.length} tags`).join(' · ')+(entry?.auto_tags==='pending'?' · Adding content tags…':entry?.auto_tags==='error'?` · Tagging needs retry: ${entry.auto_tags_error||'Open Tags to retry.'}`:'');
    $('audio-sync').disabled=busy||locked||typeof entry?.audio_sync!=='boolean';
    $('audio-sync').title=entry&&typeof entry.audio_sync!=='boolean'?'Restart ComfyUI after processing finishes to enable Audio sync.':'Marks this script as synchronized to audio in dataset exports. Independent of quality and approval.';
    $('intensity').disabled=busy||locked||!Number.isInteger(entry?.intensity);
    $('intensity').title=entry&&!Number.isInteger(entry.intensity)?'Restart ComfyUI after processing finishes to enable saved intensity ratings.':'How intense the motion feels: 1 very gentle to 5 very strong. Independent of quality.';
    $('approve').disabled=busy||locked||editorLoads.has('motion')||!entry||entry.id!==current?.id||entry.status==='ignored'||temporary&&!category.value.trim();$('approve-next').disabled=$('approve').disabled;
    $('approve').title=$('approve-next').title=temporary&&!category.value.trim()?'Choose or type a destination category first.':'';
    $('mark-foley-label').hidden=!!listing?.h3;
    $('ignore').disabled=busy||locked||!entry||entry.status==='ignored';
    $('restore').disabled=busy||locked||entry?.status!=='ignored';$('refresh').disabled=busy;$('open').disabled=busy||!entry;
    $('previous').disabled=$('next').disabled=busy||!visible.some(e=>e.id!==selected);
    for(const id of ['filter','subfolder','quality-filter','auto-quality-filter','queue-review-filter','search','clips','review-order'])$(id).disabled=busy;
    $('queue-review-filter').value=reviewPool==='foley'?'all':queueReviewFilter||'all';
    $('queue-review-filter').disabled=busy||reviewPool==='foley';
    $('reshuffle').disabled=busy||reviewOrder.mode!=='random'||visible.length<2;
    $('reshuffle').hidden=reviewOrder.mode!=='random';
    $('review-order-hint').textContent=reviewOrder.mode==='random'?'Takes turns between folders. Each clip appears once per pass; new clips join at the end.':'Review clips in filename order.';
    $('review-order').title=$('review-order-hint').textContent;
    $('tools-activity').textContent=batching?'Processing in background · open Processing for progress':'';
    renderFolderPicker();
    const choices=visible.some(e=>e.id===selected)||(reviewPool!=='all'||queueReviewFilter==='finished')&&!retainingReviewClip()?visible:[...(entry?[entry]:[]),...visible];
    if(document.activeElement!==$('clips'))$('clips').replaceChildren(...choices.map(e=>new Option(`${e.h3?.label||e.name} · ${e.processing?'Processing':clipStatus(e)}${!e.h3&&e.quality?' · '+e.quality+'★':''}${!e.h3&&e.audio_sync?' · Audio sync':''}`,e.id,false,e.id===selected)));
    $('position').textContent=visible.length?`${visible.findIndex(e=>e.id===selected)+1 || '–'} / ${visible.length}`:'No matches';
    const candidates=folderCandidates();
    const reprocessEntries=audioSyncScope().filter(e=>e.status!=='ignored'&&e.h3?.render_mode!=='still');
    $('reprocess').disabled=busy||batching||!listing?.bulk_reprocess||!reprocessEntries.length;
    $('reprocess-count').textContent=listing?.bulk_reprocess?`${reprocessEntries.length} clips eligible for reprocessing`:'Restart ComfyUI and reload the main tab to enable reprocessing.';
    $('bulk-count').textContent=`${candidates.length} clips to process`;$('bulk').disabled=busy||batching||!candidates.length;
    $('bulk').textContent=['paused','stopped','interrupted'].includes(listing?.batch?.stage)?'Resume remaining clips':selectedSubfolders.has('')?'Process whole folder':selectedSubfolders.size===1?'Process selected folder':'Process selected folders';
    $('retry').disabled=busy||batching||!candidates.some(e=>e.batch_result==='error');$('cancel').disabled=$('pause').disabled=!batching;
    $('save-preset').disabled=busy||batching||presetLoading||selectedSubfolders.size!==1;$('preflight').disabled=busy||!candidates.length;
    for(const id of Object.values(presetFields))$('preset-'+id).disabled=$('save-preset').disabled;
    $('compare').disabled=busy||!$('versions').value;$('restore-version').disabled||=!$('versions').value;$('rate-version').disabled||=!$('versions').value;
    $('clear-compare').disabled=!compared;$('next-issue').disabled=!issues.length;$('refresh-issues').disabled=busy||!current;
    if(!tagsDirty)$('clip-tags').value=(entry?.tags||[]).join(', ');
    if(!reviewDirty){$('note').value=reviewNoteText(entry?.note);$('mark-foley').checked=markedForFoley(entry);$('quality').value=String(entry?.quality||0);$('audio-sync').checked=entry?.audio_sync===true;$('intensity').value=String(entry?.intensity||0);}
    qualitySuggestionControls(entry,locked);
    reviewPoolControls(entry,locked);
    const activeFilters=['filter','quality-filter','auto-quality-filter'].filter(id=>!$(id).closest('label').hidden&&$(id).value!==(id==='filter'?'active':'all'));
    $('review-options-label').textContent=activeFilters.length?`Filters · ${activeFilters.length} active`:'Filters & draft check';
    $('review-options').classList.toggle('filters-active',activeFilters.length>0);
    $('review-options').querySelector('summary').title=activeFilters.map(id=>$(id).selectedOptions[0]?.textContent).join(' · ');
    const tagCount=$('clip-tags').value.split(',').filter(tag=>tag.trim()).length,suggestion=entry?.audio_sync?0:entry?.auto_quality?.level||0;
    $('clip-review-summary').textContent=[tagCount?`${tagCount} tags`:'',suggestion?`Suggested ${suggestion}/5 stars`:'',issues.length?`${issues.length} review ${issues.length===1?'flag':'flags'}`:'',assessmentErrors.has(entry?.id)?'Analysis needs attention':''].filter(Boolean).join(' · ');
    intensityControls(entry);
    const autoLevel=entry?.auto_quality?.level;
    if($('auto-quality-apply').checked&&!listing?.h3&&!busy&&!locked&&entry?.id===current?.id
        &&!$('audio-sync').checked&&entry?.auto_quality?.version===listing?.auto_quality_version
        &&Number.isInteger(autoLevel)&&autoLevel>=1&&autoLevel<=5&&Number($('quality').value)!==autoLevel){
        $('quality').value=String(autoLevel);qualityDirty=reviewDirty=true;
    }
    h3?.render(listing,entry,busy);
    audioSyncControls();
    tagControls(locked);
    uploadControls();
    foley.render(listing?.h3?null:categoryPlayback(current&&entries.find(e=>e.id===current.id),[...selectedSubfolders]),listing?.foley===true,busy||locked);
    workbench();
    schedulePrefetch();
}
async function refreshResult(clip,{timeline=true}={}){
    if(current?.id!==clip)return;
    const results=await Promise.allSettled([
        motion()?.s3fUpdate?.(),
        ...(timeline?[frames.get(`timeline:${current.timeline}`)?.contentWindow.s3fTimelineLoad?.()]:[]),
    ]);
    if(current?.id===clip)await loadReview();
    const failed=results.find(result=>result.status==='rejected');if(failed)throw failed.reason;
}
function useListing(value,refreshed=true,{retainCurrent=true}={}){
    if(queueReviewFilter===null)queueReviewFilter=value.batch?.queue&&['queued','running','paused'].includes(value.batch.stage)?'finished':'all';
    $('queue-review-filter').value=queueReviewFilter;
    // Saving or reprocessing can move this clip out of its review filters. A refresh must not
    // collapse the workbench (and its scroll position) while it is being edited.
    const wasVisible=retainCurrent&&!listing?.h3&&!$('local-panel').hidden&&current?.id===selected&&visibleEntries().some(e=>e.id===current.id);
    if(value.partial){
        if(!listing||value.folder!==listing.folder)throw new Error('Refresh the folder before updating this clip.');
        const updates=new Map(value.entries.map(e=>[e.id,e]));
        const entries=listing.entries.map(e=>{const update=updates.get(e.id);updates.delete(e.id);return update||e;}).concat([...updates.values()]);
        value={...listing,...('batch' in value?{batch:value.batch}:{}),entries,counts:Object.fromEntries(Object.keys(labels).map(state=>[state,entries.filter(e=>e.status===state).length]))};
        refreshed=false;
    }
    listing=value;listingGeneration++;if(refreshed)lastListingRefresh=Date.now();
    if(listing.h3&&!h3&&!h3Loading){
        h3Loading=import('./h3-project.mjs?v=8').then(({h3Project})=>{
            h3=h3Project({folder,host:workflowHost(),change:()=>render(),run:(action,extra)=>act(action,null,extra),open:id=>act('open',id)});render();
        }).catch(error=>{h3Loading=null;status('Could not load the H3 workspace: '+error.message,true);});
    }
    if(!batchStarting)batching=['queued','running'].includes(listing.batch?.stage);
    updateFolderChoices(categoryChoices(listing.entries));
    if(!listing.entries.some(e=>e.id===selected))selected=current?.id||listing.entries.find(e=>e.status==='pending')?.id||listing.entries[0]?.id||null;
    if(wasVisible&&!visibleEntries().some(e=>e.id===current.id))retainedReviewClip=current.id;
    batchStatus(listing.batch);render();
}
function refresh(force=false,{poll=false}={}){
    if(listingRequest)return force||!poll&&listingPollInFlight?listingRequest.then(()=>refresh(force)):listingRequest;
    const generation=listingGeneration;
    listingPollInFlight=poll;
    listingRequest=(async()=>{
        const url=new URL(`../folders/${folder}`,location.href);if(force)url.searchParams.set('refresh','1');
        if(poll&&!force&&listingPollToken)url.searchParams.set('poll',listingPollToken);
        const response=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(120000)});
        if(response.status===304){lastListingRefresh=Date.now();return;}
        if(!response.ok)throw new Error(await response.text());
        const value=await response.json();if(generation===listingGeneration){listingPollToken=value.poll_token||null;useListing(value);}
    })().finally(()=>{listingRequest=null;listingPollInFlight=false;});
    return listingRequest;
}
function request(action,clip,extra={}){
    const host=workflowHost();if(!host)throw new Error('Open this folder from its ComfyUI node.');
    if(['approve','civitai_approve'].includes(action)&&current?.id===clip)extra={expected:current.script_versions,...extra};
    // Node properties may be reactive Proxies; this bridge carries JSON API data.
    const id=uuid(),message=JSON.parse(JSON.stringify({type:'s3f-folder-action',folder,node,client,request:id,action,clip,compact:true,...extra}));
    return new Promise((resolve,reject)=>{const timer=setTimeout(()=>{pending.delete(id);reject(new Error('ComfyUI did not reply. Refresh to check the action before retrying.'));},120000);
        pending.set(id,{resolve,reject,timer});
        try{host.postMessage(message,location.origin);}catch(error){clearTimeout(timer);pending.delete(id);reject(error);}
    });
}
async function loadPreset(){
    const generation=++presetRequest;presetLoading=false;
    if(selectedSubfolders.size!==1){$('preset-origin').textContent='Select one folder to edit its preset. Each clip uses its own folder’s saved preset during processing.';render();return;}
    presetLoading=true;$('preset-origin').textContent='Loading saved folder settings…';render();
    try{
        const result=await request('preset',null,{subfolder:[...selectedSubfolders][0]});if(generation!==presetRequest)return;
        for(const [key,id]of Object.entries(presetFields))$('preset-'+id).value=(result.settings||defaultPreset)[key];
        $('preset-origin').textContent=result.settings?`Using preset from ${result.subfolder||'the whole folder'}`:'No saved preset · processing uses the node settings until you save one.';
    }catch(error){
        if(generation===presetRequest)$('preset-origin').textContent=`Could not load saved folder settings: ${error.message}`;
        throw error;
    }finally{if(generation===presetRequest){presetLoading=false;render();}}
}
async function loadReview({savedVersions}={}){
    if(!current)return;const clip=current.id,generation=++reviewGeneration,versionRequest=versionGeneration;
    const prepared=current.review_bundle;delete current.review_bundle;
    const [found,saved]=await Promise.all([prepared?.issues??request('issues',clip),savedVersions??prepared?.versions??request('versions',clip)]);if(current?.id!==clip||generation!==reviewGeneration)return;
    issues=found;issueIndex=-1;
    $('issue-count').textContent=issues.length?`${issues.length} ranges to inspect`:'No review flags found';
    $('issues').replaceChildren(...issues.map((issue,index)=>{const b=document.createElement('button');b.textContent=`${(issue.start_ms/1000).toFixed(1)}–${(issue.end_ms/1000).toFixed(1)}s · ${issue.reason}`;b.onclick=()=>showIssue(index);return b;}));
    motion()?.s3fFolderIssues?.(issues);
    if(versionRequest===versionGeneration)showVersions(saved);
    render();
}
function showVersions(saved){
    versions=saved;
    const old=$('versions').value;$('versions').replaceChildren(new Option('Choose a saved version',''),...versions.map(v=>new Option(`${v.name}${!listing?.h3&&v.quality?' · '+v.quality+'★':''}`,v.id)));if(versions.some(v=>v.id===old))$('versions').value=old;
}
function showIssue(index){issueIndex=index;const issue=issues[index];if(!issue)return;showEditor('motion',true);motion()?.s3fFolderSelectRange?.(issue.start_ms,issue.end_ms,{play:$('autoplay').checked,track:issue.track});}
function versionFields(){const v=versions.find(v=>v.id===$('versions').value);$('version-name').value=v?.name||'';$('version-quality').value=String(v?.quality||0);$('version-note').value=v?.note||'';render();}
function shortcuts(event){
    if(categoriesActive||seriesActive)return;
    if(variantsActive){
        if(event.altKey&&!event.ctrlKey&&!event.metaKey&&!event.repeat&&!event.target.closest?.('input,textarea,select,[contenteditable=true]')){
            const id={ArrowLeft:'vv-prev',ArrowRight:'vv-next'}[event.key];
            if(id){event.preventDefault();if($(id)&&!$(id).disabled)$(id).click();}
        }return;
    }
    if($('local-panel').hidden){
        if(civitaiReview&&event.altKey&&!event.ctrlKey&&!event.metaKey&&!event.repeat&&!event.target.closest?.('input,textarea,select,[contenteditable=true]')){
            const id={ArrowLeft:'cv-previous',ArrowRight:'cv-next',Enter:'cv-approve'}[event.key];
            if(id){event.preventDefault();if(!$(id).disabled)$(id).click();}
        }return;
    }
    if(!event.altKey||event.ctrlKey||event.metaKey||event.repeat||event.target.closest?.('input,textarea,select,[contenteditable=true]'))return;
    const action={ArrowLeft:'previous',ArrowRight:'next',Enter:'approve-next',Backspace:'ignore'}[event.key];
    if(action){event.preventDefault();if(!$(action).disabled)void act(action);}
    else if(!listing?.h3&&/^[1-5]$/.test(event.key)&&!$('quality').disabled){event.preventDefault();$('quality').value=event.key;$('quality').onchange();void act('review');}
}
window.s3fWorkflowHost=()=>workflowHost();
window.s3fFolderFrames=()=>[...frames].map(([key,frame])=>({key,window:frame.contentWindow}));
window.s3fFolderEditorVisible=win=>!$('clip-workbench').hidden&&!$('clip-workbench').inert&&[...frames.values()].some(frame=>frame.contentWindow===win&&frame.dataset.kind===activeEditor&&!editorLoads.has(activeEditor));
window.s3fFolderIdentity=()=>({folder,entry:current});window.s3fHasUnsavedEdits=()=>reviewDirty;
window.s3fApplyClipUpdates=value=>{
    if(busy||!listing||value.folder!==folder)return false;
    for(const entry of value.entries)if(entry.id!==current?.id)removeCachedClip(entry.id);
    useListing(value);return true;
};
window.s3fFolderViewerReady=win=>{
    if(win!==motion())return;win.s3fFolderIssues?.(issues);
    void refreshIntensity();
};
function removeCachedClip(id){
    const cached=cachedClips.get(id);if(!cached)return;
    for(const frame of cached.frames.values()){pauseMedia(frame);frame.remove();}
    cachedClips.delete(id);
}
function discardPrefetch(){
    clearTimeout(prefetchTimer);prefetchTimer=null;
    for(const id of cachedClips.keys())removeCachedClip(id);
    updatePrefetchStatus();
}
function readyForPrefetch(entry){
    return entry&&entry.id!==current?.id&&entry.draft&&entry.timeline&&entry.editor_session&&!entry.processing&&entry.status!=='ignored'&&!entry.civitai_set_aside
        &&!['waiting','downloading','processing'].includes(entry.queue_state)?entry:null;
}
const sameSessions=(a,b)=>a?.id===b?.id&&a?.timeline===b?.timeline&&a?.editor_session===b?.editor_session;
const cacheReady=cached=>cached?.frames.size===2&&[...cached.frames.values()].every(frame=>frame.dataset.prepared);
function cacheCandidates(){
    if(!$('prefetch').checked||!current)return [];
    const neighbors=reviewNeighbors();
    return [...new Map([neighbors?.next,neighbors?.previous].map(readyForPrefetch).filter(Boolean).map(entry=>[entry.id,entry])).values()];
}
function updatePrefetchStatus(){
    const candidates=cacheCandidates(),ready=candidates.filter(entry=>cacheReady(cachedClips.get(entry.id))).length;
    $('prefetch-status').textContent=!candidates.length?'':ready===candidates.length?'Nearby clips ready':`Preparing nearby clips · ${ready} / ${candidates.length}`;
    $('prefetch-status').title=candidates.map(entry=>entry.name).join('\n');
    renderCarousel();
}
function parkFrame(frame){
    // Only fully opened, saved editors can become a reusable neighbor. They stay
    // in the same DOM slot: moving an iframe to another parent would reload it.
    const entry=frame.s3fEntry,available=cacheCandidates().find(e=>sameSessions(e,entry));
    if(!available||!frame.dataset.prepared||frame.contentWindow.s3fHasUnsavedEdits?.()){frame.remove();return;}
    let cached=cachedClips.get(entry.id);
    if(cached&&!sameSessions(cached.entry,entry)){removeCachedClip(entry.id);cached=null;}
    if(!cached){cached={entry:available,frames:new Map()};cachedClips.set(entry.id,cached);}
    const existing=cached.frames.get(frame.dataset.kind);if(existing&&existing!==frame)existing.remove();
    frame.s3fScrollY??=frame.contentWindow.scrollY;
    pauseMedia(frame);frame.dataset.prefetch='true';frame.className='editor-prefetch';frame.inert=true;frame.setAttribute('aria-hidden','true');frame.tabIndex=-1;
    cached.frames.set(frame.dataset.kind,frame);
}
function bindEditor(frame){
    const doc=frame.contentDocument;if(!doc||frame.s3fBoundDocument===doc)return;
    frame.s3fBoundDocument=doc;
    doc.addEventListener('keydown',event=>{if(!frame.dataset.prefetch)shortcuts(event);},true);
    doc.addEventListener('play',()=>{
        if(frame.dataset.prefetch||editorLoads.has(frame.dataset.kind)||frame.dataset.kind!==activeEditor||$('clip-workbench').hidden||$('clip-workbench').inert)pauseMedia(frame);else pauseEditors(frame);
    },true);
}
function schedulePrefetch(){
    renderCarousel();
    if(variantsActive||categoriesActive||seriesActive)return;
    // Preserve candidates while the host saves/opens a clip. Only idle review
    // prepares neighbors; processing jobs never acquire speculative editors.
    if(busy||editorLoads.size||$('local-panel').hidden&&civitaiReview&&!civitaiReviewClip)return;
    const candidates=cacheCandidates();
    for(const [id,cached] of cachedClips)if(!candidates.some(entry=>sameSessions(entry,cached.entry)))removeCachedClip(id);
    updatePrefetchStatus();
    if(prefetchTimer||!candidates.some(entry=>cachedClips.get(entry.id)?.frames.size!==2))return;
    prefetchTimer=setTimeout(async()=>{
        prefetchTimer=null;if(variantsActive||categoriesActive||seriesActive||busy||editorLoads.size)return;
        // Next has priority. The previous clip is normally already retained.
        for(const entry of cacheCandidates()){
            let cached=cachedClips.get(entry.id);
            if(!cached){cached={entry,frames:new Map()};cachedClips.set(entry.id,cached);}
            // Prepare settings and review details before the hidden editors.
            // This never takes a review lease or defers a queued processing job.
            if(workflowHost()?.s3fPrepareReview&&!cached.bundle){
                if(cached.preparing)continue;
                cached.preparing=true;
                try{cached.bundle=await workflowHost().s3fPrepareReview(entry.id);}
                catch{if(cachedClips.get(entry.id)===cached)removeCachedClip(entry.id);continue;}
                finally{cached.preparing=false;}
                if(cachedClips.get(entry.id)!==cached||busy||editorLoads.size)continue;
            }
            for(const kind of ['timeline','motion']){
                if(cached.frames.has(kind))continue;
                const url=new URL(kind==='motion'?'viewer.html':'processing-timeline.html',location.href);
                url.searchParams.set('session',kind==='motion'?entry.editor_session:entry.timeline);
                url.searchParams.set(kind==='motion'?'timeline':'node',kind==='motion'?entry.timeline:node);
                const frame=document.createElement('iframe');frame.dataset.kind=kind;frame.dataset.clip=entry.id;frame.s3fEntry=entry;frame.dataset.prefetch='true';frame.className='editor-prefetch';
                frame.title=`Nearby clip · ${kind}`;frame.inert=true;frame.setAttribute('aria-hidden','true');frame.tabIndex=-1;
                cached.frames.set(kind,frame);
                frame.onload=()=>{if(!frame.isConnected)return;bindEditor(frame);pauseMedia(frame);window.s3fFolderEditorReady(frame.contentWindow);};
                frame.src=url.href;$(kind==='motion'?'motion-frame':'timeline-frame').append(frame);
            }
        }
        updatePrefetchStatus();
    },300);
}
function prefetchReady(win){
    const frame=[...cachedClips.values()].flatMap(cached=>[...cached.frames.values()]).find(frame=>frame.contentWindow===win);
    if(!frame)return false;
    pauseMedia(frame);
    const video=win.document.querySelector('video');
    if(!win.s3fEditorReady)return true;
    if(video?.getAttribute('src')&&video.readyState<2&&!video.error){
        if(!frame.s3fWaitingVideo){
            frame.s3fWaitingVideo=true;
            for(const event of ['loadeddata','error'])video.addEventListener(event,()=>prefetchReady(win),{once:true});
        }
        return true;
    }
    frame.dataset.prepared='true';updatePrefetchStatus();
    return true;
}
function clearEditorLoad(kind,removePrevious=true){
    const loading=editorLoads.get(kind);if(!loading)return;
    clearTimeout(loading.timer);loading.cleanup?.();loading.notice.remove();
    if(removePrevious&&loading.previous)parkFrame(loading.previous);
    loading.slot.removeAttribute('aria-busy');editorLoads.delete(kind);
}
function revealEditor(kind){
    const loading=editorLoads.get(kind);if(!loading||loading.revealing)return;
    const {frame,version}=loading;loading.revealing=true;loading.cleanup?.();
    // Give the incoming editor a paint before replacing the paused previous clip.
    requestAnimationFrame(()=>requestAnimationFrame(()=>{
        if(editorLoads.get(kind)!==loading||loading.version!==version)return;
        pauseMedia(frame);restoreFramePlayhead(frame);frame.dataset.prepared='true';frame.classList.remove('editor-pending');frame.classList.add('editor-reveal');
        frame.s3fScrollY=loading.scroll;restoreEditorScroll(frame);
        clearEditorLoad(kind);render();
    }));
}
window.s3fFolderEditorReady=win=>{
    if(prefetchReady(win))return;
    for(const [kind,loading]of editorLoads){
        if(loading.frame.contentWindow!==win)continue;
        if(!win.s3fEditorReady||loading.revealing)return;
        if(loading.revalidating)return;
        if(loading.prefetched){
            loading.prefetched=false;loading.revalidating=true;
            const version=loading.version;
            const expected=current?.snapshot_tags?.[kind];
            if(expected&&win.s3fSnapshotTag?.()===expected&&!win.s3fHasUnsavedEdits?.()){
                loading.revalidating=false;delete loading.frame.dataset.prefetch;
                window.s3fFolderEditorReady(win);return;
            }
            // Opening still saves the old clip and runs the backend's normal
            // checks. Re-read this draft before exposing any preloaded controls.
            const refresh=kind==='motion'?win.s3fUpdate:win.s3fTimelineLoad;
            Promise.resolve().then(()=>{if(!refresh)throw new Error('Editor is not ready');return refresh();}).then(()=>{
                if(editorLoads.get(kind)!==loading||loading.version!==version)return;
                loading.revalidating=false;delete loading.frame.dataset.prefetch;
                window.s3fFolderEditorReady(win);
            }).catch(()=>{if(editorLoads.get(kind)===loading&&loading.version===version)loading.start();});
            return;
        }
        const video=win.document.querySelector('video');
        loading.cleanup?.();
        if(!video||!video.getAttribute('src')||video.readyState>=2||video.error){revealEditor(kind);return;}
        const ready=()=>revealEditor(kind);
        video.addEventListener('loadeddata',ready,{once:true});video.addEventListener('error',ready,{once:true});
        loading.cleanup=()=>{video.removeEventListener('loadeddata',ready);video.removeEventListener('error',ready);};
        loading.label.textContent='Preparing the next video preview…';
        return;
    }
};
function createEditor(descriptor,previous){
    const {kind}=descriptor,url=new URL(descriptor.url,location.href);
    if(url.origin!==location.origin)throw new Error('Invalid clip editor');
    const slot=$(kind==='motion'?'motion-frame':'timeline-frame');
    let cached=cachedClips.get(current?.id);
    if(cached&&!sameSessions(cached.entry,current)){removeCachedClip(current.id);cached=null;}
    const frame=cached?.frames.get(kind)||document.createElement('iframe');
    const prefetched=frame.dataset.prefetch==='true';if(prefetched)cached.frames.delete(kind);
    if(cached&&!cached.frames.size)cachedClips.delete(current.id);
    frame.dataset.clip=current.id;frame.s3fEntry=current;
    frame.title=descriptor.label;frame.dataset.kind=kind;frame.allow='fullscreen';frame.removeAttribute('aria-hidden');frame.removeAttribute('tabindex');
    frame.className='editor-pending';frame.inert=true;
    const notice=document.createElement('div'),label=document.createElement('span'),retry=document.createElement('button');
    notice.className='editor-loading';notice.setAttribute('role','status');label.textContent='Loading next clip…';
    retry.type='button';retry.textContent='Reload editor';retry.hidden=true;notice.append(label,retry);
    const scroll=frame.s3fScrollY??previous?.contentWindow.scrollY??0;
    if(previous){previous.s3fScrollY??=previous.contentWindow.scrollY;pauseMedia(previous);previous.dataset.prefetch='true';previous.inert=true;previous.classList.add('editor-previous');previous.setAttribute('aria-hidden','true');}
    const loading={frame,previous,slot,notice,label,scroll,version:0,prefetched};editorLoads.set(kind,loading);frames.set(descriptor.key,frame);
    const watch=()=>{clearTimeout(loading.timer);loading.timer=setTimeout(()=>{if(editorLoads.get(kind)===loading){label.textContent='This editor is taking longer to load.';retry.hidden=false;}},15000);};
    const start=()=>{
        loading.cleanup?.();clearTimeout(loading.timer);loading.version++;loading.revealing=false;retry.hidden=true;label.textContent='Loading next clip…';
        loading.prefetched=loading.revalidating=false;delete frame.dataset.prefetch;delete frame.dataset.prepared;watch();
        frame.src=url.href;
    };
    loading.start=start;
    retry.onclick=start;
    frame.onload=()=>{
        if(frames.get(descriptor.key)!==frame)return;
        window.parent.s3fWorkspaceFramesChanged?.();bindEditor(frame);
        pauseMedia(frame);if(kind==='motion')window.s3fFolderViewerReady(frame.contentWindow);
        window.s3fFolderEditorReady(frame.contentWindow);
    };
    slot.setAttribute('aria-busy','true');
    if(prefetched){watch();slot.append(notice);frame.onload();}
    else{start();slot.append(frame,notice);}
}
window.s3fFolderCurrent=(entry,descriptors=[])=>{
    // Keep a detached snapshot when ComfyUI hands us reactive node properties.
    if(entry)entry=JSON.parse(JSON.stringify(entry));
    if(entry?.review_bundle?.foley)foley.preload(entry.id,entry.review_bundle.foley);
    if(entry&&sameSessions(current,entry)&&entry.script_versions===undefined&&current.script_versions!==undefined)
        entry={...entry,script_versions:current.script_versions};
    if(current?.id!==entry?.id){
        retainedReviewClip=null;
        current=entry;selected=entry?.id||selected;qualityDirty=tagsDirty=reviewDirty=false;issues=[];versions=[];compared=false;
        intensityEstimate=intensityRequest=null;intensityRetry=0;
        $('issues').replaceChildren();$('issue-count').textContent=entry?'Loading review details…':'';
        $('versions').replaceChildren(new Option('Choose a saved version',''));
        void loadReview().catch(error=>{if(current?.id===entry?.id)status(error.message,true);});
    }else current=entry;
    const wanted=new Set(descriptors.map(d=>d.key)),previous=new Map();
    for(const [key,frame]of frames)if(!wanted.has(key)){
        const kind=frame.dataset.kind,loading=editorLoads.get(kind),visible=loading?.previous||frame;
        clearEditorLoad(kind,false);if(frame!==visible)frame.remove();
        pauseMedia(visible);frames.delete(key);previous.set(kind,visible);
    }
    for(const d of descriptors)if(!frames.has(d.key)){createEditor(d,previous.get(d.kind));previous.delete(d.kind);}
    for(const frame of previous.values())parkFrame(frame);
    render();
};
window.s3fOpenWorkspacePage=(url,kind)=>{if(kind!=='motion')return;const session=new URL(url,location.href).searchParams.get('session');const frame=frames.get(`motion:${session}`);if(frame){showEditor('motion',true);void frame.contentWindow.s3fUpdate?.();}};
window.s3fReconnect=async({hostChanged=false}={})=>{
    if(hostChanged){for(const p of pending.values()){clearTimeout(p.timer);p.reject(new Error('ComfyUI’s main tab reloaded. Completed drafts and your edits are kept.'));}pending.clear();batchStarting=false;}
    await refresh();
};
window.addEventListener('message',event=>{
    if(event.origin!==location.origin||event.source!==workflowHost())return;
    if(event.data?.type==='s3f-folder-progress'){
        if(event.data.batch&&current?.id===selected&&visibleEntries().some(e=>e.id===current.id))retainedReviewClip=current.id;
        if(event.data.batch){batchStarting=false;batching=event.data.batch.stage==='running';if(listing){listing.batch=event.data.batch;for(const e of listing.entries)e.processing=batching&&e.id===event.data.batch.current_id;}batchStatus(event.data.batch);render();}
        else if(event.data.text)$('batch-status').textContent=event.data.text;return;
    }
    if(event.data?.type==='s3f-folder-finished'){
        batching=batchStarting=false;
        void (async()=>{await refresh();await loadReview();status(event.data.error||'Batch finished · review your drafts below.',!!event.data.error);})().catch(error=>status(error.message,true));return;
    }
    if(event.data?.type!=='s3f-folder-result')return;const p=pending.get(event.data.request);if(!p)return;pending.delete(event.data.request);clearTimeout(p.timer);event.data.error?p.reject(new Error(event.data.error)):p.resolve(event.data.result);
});
function reviewDraft(){
    const entry=listing?.entries.find(e=>e.id===selected);
    return {quality:Number($('quality').value),note:reviewNote(),
        ...(tagsDirty?{tags:$('clip-tags').value.split(',')}:{}),
        ...(typeof entry?.audio_sync==='boolean'?{audio_sync:$('audio-sync').checked}:{}),
        ...(Number.isInteger(entry?.intensity)?{intensity:Number($('intensity').value)}:{}),
        ...(entry?.intensity_mode?{intensity_mode:$('intensity-auto').checked?'auto':'manual'}:{})};
}
function scheduleReviewSave(){
    if(!workflowHost()?.s3fStandaloneWorkspace)return;
    clearTimeout(reviewSaveTimer);
    reviewSaveTimer=setTimeout(()=>{if(!busy&&reviewDirty)void saveReview().catch(error=>status(`Review save failed: ${error.message}`,true));},700);
}
async function saveReview(){
    clearTimeout(reviewSaveTimer);
    if(reviewSave){await reviewSave;return saveReview();}
    if(!reviewDirty||!selected)return;
    const clip=selected,body=reviewDraft(),snapshot=JSON.stringify(body);
    if(body.note.length>2000)throw new Error('Shorten the review note to leave room for the Foley mark.');
    reviewSave=(async()=>{
        const result=await request('review',clip,body),saved=result.entries.find(e=>e.id===clip);
        if(markedForFoley(saved)!==body.note.includes(foleyMarker))throw new Error('The Foley mark was not saved. Retry before approving this clip.');
        if('audio_sync' in body&&saved?.audio_sync!==body.audio_sync)throw new Error('Audio sync was not saved. Retry before approving.');
        if('intensity' in body&&body.intensity_mode!=='auto'&&saved?.intensity!==body.intensity)throw new Error('Intensity was not saved. Retry before approving.');
        if(body.intensity_mode&&saved?.intensity_mode!==body.intensity_mode)throw new Error('Intensity mode was not saved. Retry before approving.');
        if(body.tags){const expected=[...new Set(body.tags.map(t=>t.normalize('NFKC').toLowerCase().replaceAll('_',' ').trim().replace(/\s+/g,' ')).filter(Boolean))].sort();if(JSON.stringify(expected)!==JSON.stringify(saved?.tags))throw new Error('Tags were not saved. Retry before approving.');}
        if(selected===clip&&JSON.stringify(reviewDraft())===snapshot)tagsDirty=reviewDirty=false;
        useListing(result);
    })();
    try{await reviewSave;}finally{reviewSave=null;}
    if(reviewDirty&&selected===clip)return saveReview();
}
async function openClip(id){
    const retained=current?.id===id;
    status('Saving edits and opening the next clip…');
    const result=await request('open',id);
    await acceptOpenedClip(result,id,retained);
}
async function acceptOpenedClip(result,id,retained=false){
    if(result?.id!==id||!result.timeline||!result.editor_session)throw new Error('The server returned a different clip. Refresh the folder and retry.');
    // Bind to the acknowledged clip even if the opener has not delivered its
    // updated frame descriptors yet. A queue row must never reuse another video.
    const descriptors=['timeline','motion'].map(kind=>{
        const session=kind==='motion'?result.editor_session:result.timeline;
        const url=new URL(kind==='motion'?'viewer.html':'processing-timeline.html',location.href);
        url.searchParams.set('session',session);url.searchParams.set(kind==='motion'?'timeline':'node',kind==='motion'?result.timeline:node);
        return {key:`${kind}:${session}`,kind,label:kind==='motion'?'Motion Studio':'Timeline',url:url.href};
    });
    window.s3fFolderCurrent(result,descriptors);selected=id;compared=false;
    // The open response has fresh state for this clip. Review details load once
    // when its editors attach; neither requires another full library scan here.
    const entries=listing.entries.some(e=>e.id===id)?listing.entries.map(e=>e.id===id?result:e):[...listing.entries,result];
    useListing({...listing,entries,counts:Object.fromEntries(Object.keys(labels).map(state=>[state,entries.filter(e=>e.status===state).length]))},false);
    if(retained&&!result.processing)await refreshResult(id);
    status(result.script_warning||'Clip ready. Process, refine and review the result below.');
}
async function act(action,target=null,extra={}){
    if(['cancel','pause'].includes(action)){try{await request(action);status(action==='pause'?'Pause requested · the current clip will finish first.':'Stop requested · completed drafts are kept.');}catch(error){status(error.message,true);}return;}
    if(busy){if(extra.propagate)throw new Error('Wait for the current folder action to finish.');return;}busy=true;render();
    try{
        // Saving a rating can remove the current clip from the active filter.
        // Capture its neighbours first so navigation keeps its review order.
        const before=visibleEntries(),position=before.findIndex(e=>e.id===selected);
        const approving=listing.entries.find(e=>e.id===(target||selected));
        if(['approve','approve-next','civitai_approve'].includes(action)&&approving?.review_pool==='candidate'&&!qualityDirty&&!approving.quality){
            $('quality').value=String(approving.auto_quality.level);reviewDirty=true;
        }
        await saveReview();
        if(action==='prepare-upload'){
            if(editorLoads.has('motion'))throw new Error('Wait for Motion Studio to finish loading, then upload.');
            await motion()?.s3fFlush?.();status('Current edits saved for the dataset upload.');return true;
        }
        if(['h3_save_draft','h3_restore_draft'].includes(action)){const result=await request(action,current?.id,extra);useListing(result.listing);if(action==='h3_restore_draft')await loadReview();return true;}
        if(action==='h3_trial')return await request(action,current?.id,extra);
        if(action==='bulk-audio-mark'||action==='bulk-audio-clear'){
            const audio_sync=action==='bulk-audio-mark',clip_ids=audioSyncScope().map(e=>e.id);
            // Folder metadata does not depend on the workflow graph or its
            // cached message handler. As with tags, save through the Folder API.
            const response=await fetch(new URL(`../folders/${folder}/review_audio_sync`,location.href),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({clip_ids,audio_sync}),signal:AbortSignal.timeout(60000)});
            if(!response.ok)throw new Error(await response.text());
            const result=await response.json();
            useListing(result.listing);
            status(`Audio sync ${audio_sync?'marked':'cleared'} for ${result.updated} clips · ${result.matched} clips in the selected scope.`);return;
        }
        if(['h3_exclude_page','h3_exclude_panel','h3_confidence'].includes(action)){
            useListing(await request(action,null,extra));status(action==='h3_confidence'?'Confidence saved for detector checks and future automatic processing.':'Page inclusion updated. Videos and scripts are kept.');return true;
        }
        if(action==='refresh'){await refresh(!!listing?.h3);await loadReview();status(listing?.h3?'H3 project refreshed.':'Folder refreshed.');return;}
        if(action==='review'){status('Review saved.');return;}
        if(action==='preflight'){const result=await request('preflight',null,folderScope());status((result.ok?'Ready · ':'Missing requirements · ')+[...result.checks,...result.errors].join(' · '),!result.ok);return;}
        if(action==='save-preset'){const settings=Object.fromEntries(Object.entries(presetFields).map(([key,id])=>[key,typeof defaultPreset[key]==='number'?Number($('preset-'+id).value):$('preset-'+id).value]));await request('preset',null,{subfolder:[...selectedSubfolders][0],settings});await loadPreset();status('Subfolder preset saved.');return;}
        if(action==='civitai_category'){
            const result=await request(action,target,{id:extra.id,category:extra.category});
            useListing(result.listing);
            if(extra.localReview){
                // The bridge has flushed and refreshed this same editor; keep
                // it open even when its new folder leaves the current filter.
                $('approval-category').value=clipCategory(listing.entries.find(e=>e.id===target));
                status(`Moved to ${result.category||extra.category} · video and saved scripts moved; draft and review kept.`);
            }
            return result;
        }
        if(action==='civitai_approve'||action==='civitai_reject'){
            const result=await request(action,target,{category:extra.category,replace:!!listing.entries.find(e=>e.id===target)?.existing.length});
            // The browser advances immediately; checks for the departing clip
            // must not delay navigation (and a rejected clip may be gone).
            useListing(result.listing);return result;
        }
        if(action==='bulk'||action==='retry'||action==='reprocess'||action==='queue_start'){
            // The queue may have returned to idle after a previous run while
            // the folder still holds that run's queued report. The host and
            // server check actual queued/running jobs before starting it.
            if(batching&&action!=='queue_start')throw new Error('A folder batch is already running. Review it in Local clips before starting another.');
            if(action==='reprocess'&&!extra.clip_ids)extra.clip_ids=audioSyncScope().filter(e=>e.status!=='ignored'&&!e.civitai_set_aside&&e.h3?.render_mode!=='still').map(e=>e.id);
            queuedClip=listing.entries.find(e=>e.id===current?.id&&(extra.clip_ids?extra.clip_ids.includes(e.id):inSubfolder(e))&&(action==='reprocess'||e.status==='pending'&&e.batch_result!=='ready')&&(action!=='retry'||e.batch_result==='error'))?.id;
            const scope=action==='queue_start'?{}:extra.clip_ids?{clip_ids:extra.clip_ids}:folderScope();
            batchStarting=batching=true;render();let result;try{result=await request(action==='queue_start'?'queue_start':'bulk',null,{...scope,retry_failed:action==='retry',reprocess:action==='reprocess'});}catch(error){batchStarting=batching=false;throw error;}
            status('Batch queued. You can review other completed clips while it processes.');return result;
        }
        if(action==='refresh-issues'){await loadReview();return;}
        if(action==='next-issue'){showIssue((issueIndex+1)%issues.length);return;}
        if(action==='compare'){const v=await request('version',selected,{version:$('versions').value});if(!motion()?.s3fFolderCompare)throw new Error('Wait for Motion Studio to load.');showEditor('motion',true);motion().s3fFolderCompare(v);compared=true;status(`Comparing ${v.name} in pink with current Main in green.`);return;}
        if(action==='clear-compare'){motion()?.s3fFolderCompare?.(null);compared=false;return;}
        if(['save-version','rate-version','restore-version'].includes(action)){
            const requestAction=action.replaceAll('-','_');
            const result=await request(requestAction,selected,{version:$('versions').value,name:$('version-name').value,quality:Number($('version-quality').value),note:$('version-note').value});
            if(action==='restore-version'){motion()?.s3fFolderCompare?.(null);compared=false;}
            if(action==='rate-version'){versionGeneration++;showVersions(result);}
            else await loadReview({savedVersions:result.versions});
            status(action==='restore-version'?'Version restored into Main. The previous Main is saved as a recovery version. Approve to export.':'Version saved.');return;
        }
        if(action==='previous'||action==='next'){
            const forward=action==='next',visible=new Set(visibleEntries().map(e=>e.id));
            const ordered=position<0?before:[...before.slice(position+1),...before.slice(0,position)];
            const candidates=forward?ordered:[...ordered].reverse();
            target=candidates.find(e=>e.id!==selected&&visible.has(e.id))?.id;
            if(!target){status('No more clips in this filtered view.');return;}
            action='open';
        }
        const nextAfter=['approve-next','ignore','manual-next'].includes(action);if(nextAfter)action=action.split('-')[0];
        const id=target||selected,entry=listing.entries.find(e=>e.id===id);if(!entry)return;
        if(action==='open'){await openClip(id);return true;}
        const temporaryApproval=action==='approve'&&entry.civitai_temporary,category=temporaryApproval?$('approval-category').value.trim():undefined;
        const nextCandidates=position<0?before:[...before.slice(position+1),...before.slice(0,position)];
        const approveNext=action==='approve'&&nextAfter?nextCandidates.find(e=>e.id!==id):null;
        if(temporaryApproval&&!category)throw new Error('Choose or type a destination category before approving this temporary clip.');
        let result;
        if(action==='manual'){
            await motion()?.s3fFlush?.();
            const response=await fetch(new URL(`../folders/${folder}/manual_review`,location.href),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({clip:id,signature:entry.auto_quality?.signature}),signal:AbortSignal.timeout(30000)});
            if(!response.ok)throw new Error(await response.text());result=await response.json();
        }else result=await request(temporaryApproval?'civitai_approve':action==='restore'?'ignore':action,id,{ignored:action!=='restore',note:reviewNote(),replace:action==='approve'&&entry.existing.length>0,...(temporaryApproval?{category}:{}),...(approveNext?{advance_to:approveNext.id}:{})});
        retainedReviewClip=null;
        if(action==='approve'){useListing(result.listing,true,{retainCurrent:false});const saved=listing.entries.find(e=>e.id===id);status(`Approved · ${result.files.length} scripts saved beside ${saved?.name||entry.name}${result.backups?.length?' · previous scripts backed up':''}.`);}
        else{useListing(result,true,{retainCurrent:false});status(action==='manual'?'Moved to Manual drafts. Curves, tags and review notes are kept.':action==='restore'?'Video restored.':'Video skipped for now. Its draft, rating, note and published scripts are kept.');}
        if(result.opened&&approveNext){await acceptOpenedClip(result.opened,approveNext.id);return;}
        if(result.advance_error){await loadReview();status(`Approved and saved. Could not open the next clip: ${result.advance_error}`,true);return;}
        if(nextAfter){
            const candidates=nextCandidates;
            const visible=new Set(visibleEntries().filter(e=>action!=='ignore'||e.status!=='ignored').map(e=>e.id));
            const next=candidates.find(e=>e.id!==id&&visible.has(e.id));
            if(next){await openClip(next.id);return;}
            status(action==='manual'?'Moved to Manual drafts. No more clips in this review list.':action==='ignore'?'Clip skipped and edits saved. No more clips to review in this filtered view. Change the filters or restore this video.':'No more clips in this filtered view.');
        }
        // Skip/restore only changes review status; unchanged checks and versions
        // must not delay unlocking the controls when staying on the same clip.
        if(['ignore','restore','manual'].includes(action))return;
        await loadReview();
    }catch(error){status(error.message,true);if(extra.propagate)throw error;}finally{busy=false;render();}
}
for(const id of ['open','approve','approve-next','ignore','restore','previous','next','refresh','review','bulk','retry','preflight','pause','cancel','save-preset','compare','clear-compare','save-version','rate-version','restore-version','refresh-issues','next-issue','bulk-audio-mark','bulk-audio-clear','reprocess'])$(id).onclick=()=>act(id);
$('clips').onchange=()=>act('open',$('clips').value);$('versions').onchange=versionFields;
$('approval-category').oninput=()=>render();
$('approval-category').onblur=()=>render();
$('move-category').onclick=()=>{
    const entry=listing?.entries.find(e=>e.id===selected);
    if(entry&&!entry.civitai_temporary)void act('civitai_category',entry.id,{id:civitaiId(entry),category:$('approval-category').value.trim(),localReview:true});
};
for(const id of ['filter','quality-filter','auto-quality-filter'])$(id).onchange=()=>{retainedReviewClip=null;render();};
$('queue-review-filter').onchange=()=>{
    queueReviewFilter=$('queue-review-filter').value;retainedReviewClip=null;
    try{localStorage.setItem(queueReviewKey,queueReviewFilter);}catch{}
    discardPrefetch();render();
};
for(const pool of ['all','candidate','manual','foley'])$('pool-'+pool).onclick=()=>void chooseReviewPool(pool);
$('mark-foley').onchange=()=>{reviewDirty=true;void act('review');};
$('manual-next').onclick=()=>act('manual-next');
$('auto-quality-current').onclick=()=>{const entry=listing?.entries.find(e=>e.id===selected);if(entry)void analyzeDrafts([entry]);};
$('auto-quality-batch').onclick=()=>void analyzeDrafts(draftCheckScope().entries);
$('auto-quality-stop').onclick=()=>{stopAssessing=true;render();};
$('auto-quality-use').onclick=()=>{const level=listing?.entries.find(e=>e.id===selected)?.auto_quality?.level;if(level){$('quality').value=String(level);qualityDirty=reviewDirty=true;}};
$('auto-quality-apply').onchange=()=>{rememberAutoQuality($('auto-quality-apply').checked);render();};
$('review-order').onchange=()=>{reviewOrder.mode=$('review-order').value;saveReviewOrder();render();};
$('prefetch').onchange=()=>{try{localStorage.setItem('s3f-folder-prefetch',$('prefetch').checked?'on':'off');}catch{}discardPrefetch();schedulePrefetch();};
$('reshuffle').onclick=()=>{reviewOrder.scope='';render();};
$('subfolder').onclick=()=>showFolderPicker($('subfolder-menu').hidden);
$('subfolder-whole').onclick=()=>{selectedSubfolders.clear();selectedSubfolders.add('');folderSelectionChanged();};
$('subfolder-clear').onclick=()=>{selectedSubfolders.clear();folderSelectionChanged();};
$('subfolder-done').onclick=()=>{showFolderPicker(false);$('subfolder').focus();};
$('subfolder-search').oninput=renderFolderPicker;
document.addEventListener('pointerdown',event=>{
    if(!$('subfolder-picker').contains(event.target))showFolderPicker(false);
    if(!listing?.h3)for(const id of ['library-info','review-options'])if(!$(id).contains(event.target))$(id).open=false;
});
for(const id of ['library-info','review-options'])$(id).addEventListener('keydown',event=>{
    if(event.key==='Escape'&&!listing?.h3){event.preventDefault();$(id).open=false;$(id).querySelector('summary').focus();}
});
$('subfolder-picker').addEventListener('keydown',event=>{if(event.key==='Escape'){event.preventDefault();showFolderPicker(false);$('subfolder').focus();}});
$('clip-tags').oninput=()=>{tagsDirty=reviewDirty=true;};
$('search').oninput=()=>{retainedReviewClip=null;render();};$('note').oninput=$('quality').onchange=$('audio-sync').onchange=()=>{reviewDirty=true;};document.addEventListener('keydown',shortcuts,true);
$('quality').onchange=()=>{qualityDirty=reviewDirty=true;rememberAutoQuality(false);};
$('intensity').onchange=()=>{$('intensity-auto').checked=false;reviewDirty=true;render();};
$('intensity-auto').onchange=()=>{reviewDirty=true;render();void refreshIntensity();};
for(const id of ['clip-tags','note','quality','audio-sync','intensity','intensity-auto']){
    $(id).addEventListener(id==='note'||id==='clip-tags'?'input':'change',scheduleReviewSave);
}
window.addEventListener('beforeunload',event=>{if(workflowHost()?.s3fStandaloneWorkspace&&(reviewDirty||reviewSave)){event.preventDefault();event.returnValue='';}});
setInterval(()=>void refreshIntensity(),1000);
setInterval(async()=>{if(refreshing||busy)return;refreshing=true;try{
    const entry=listing?.entries.find(e=>e.id===current?.id);
    if(current&&(!batchStarting||current.id!==queuedClip)&&!entry?.processing&&!['waiting','downloading','processing'].includes(entry?.queue_state))await request('lease',current.id);
    if(!document.hidden&&!categoriesActive&&!seriesActive&&!busy&&Date.now()-lastListingRefresh>=(workflowHost()?.s3fStandaloneWorkspace?60000:15000))await refresh(false,{poll:true});
}catch{/* Reconnection keeps the current draft. */}finally{refreshing=false;}},8000);
refresh().then(()=>{
    status(`Library loaded · ${listing?.entries.length||0} clips. Browse with the arrows or choose a folder.`);
    if(params.get('view')==='series')$('series-tab').click();
    // A delayed workflow bridge or preset request is not a library scan.
    // Keep its progress/error beside the settings without blocking browsing.
    void loadPreset().catch(()=>{});
}).catch(error=>status(error.message,true));

// Small, stable DOM: rendering status updates must not reload thumbnails or
// replace the focused navigation button while a clip is being saved.
function reviewCarousel(root,{thumbnail,navigate}){
    root.setAttribute('aria-label','Clip carousel');
    root.setAttribute('aria-roledescription','carousel');
    const cards=[-1,0,1].map(delta=>{
        const card=document.createElement(delta?'button':'div');
        card.className='review-card';card.dataset.direction=String(delta);
        if(delta){card.type='button';card.onclick=()=>navigate(delta);}
        else card.setAttribute('aria-current','true');
        const image=document.createElement('img');image.alt='';image.decoding='async';
        image.onerror=()=>{image.hidden=true;};
        const text=document.createElement('span'),heading=document.createElement('span'),name=document.createElement('strong'),state=document.createElement('span');
        text.className='review-card-text';heading.className='review-card-heading';state.className='review-card-status';
        text.append(heading,name,state);card.append(image,text);root.append(card);
        return {card,image,heading,name,state,delta};
    });
    root.addEventListener('keydown',event=>{
        if(event.defaultPrevented||event.altKey||event.ctrlKey||event.metaKey||event.repeat)return;
        const delta=event.key==='ArrowLeft'?-1:event.key==='ArrowRight'?1:0;
        if(!delta)return;
        event.preventDefault();
        const target=cards.find(item=>item.delta===delta).card;
        if(!target.disabled)target.click();
    });
    return {render(neighbors,status){
        for(const {card,image,heading,name,state,delta} of cards){
            const entry=neighbors[delta<0?'previous':delta?'next':'current'];
            const title=delta<0?'← Previous':delta?'Next →':`Reviewing · ${neighbors.position}`;
            heading.textContent=title;
            name.textContent=entry?.name?.split('/').at(-1)|| (delta<0?'Start of list':'End of list');
            state.textContent=entry?status(entry):'';
            card.title=entry?.name||'';
            card.dataset.clip=entry?.id||'';
            if(delta){card.disabled=!entry||entry.id===neighbors.current?.id||neighbors.locked;card.setAttribute('aria-label',`${delta<0?'Previous':'Next'} clip${entry?': '+entry.name:''}`);}
            const src=entry?thumbnail(entry):'';
            if(image.dataset.src!==src){image.dataset.src=src;image.hidden=!src;if(src)image.src=src;else image.removeAttribute('src');}
        }
        root.setAttribute('aria-busy',String(!!neighbors.loading));
    }};
}
