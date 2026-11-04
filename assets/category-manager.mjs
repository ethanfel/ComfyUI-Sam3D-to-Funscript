import {categoryAudit} from './category-audit.mjs?v=unreviewed-2';
import {categoryPicker} from './folder-categories.mjs?v=category-manager-1';

export function categoryManager(root,{folder,changed,openClip}){
    root.innerHTML=`<div class="cm-heading"><div><h2>Category manager</h2><p class="hint">Choose one automatic destination from tags and speech. Add extra labels manually when needed; videos and scripts stay shared.</p></div><button id="cm-refresh">Refresh library</button></div>
    <p id="cm-message" role="status"></p><div class="cm-layout"><aside class="cm-sidebar"><div class="controls"><h3>Categories</h3><span id="cm-category-count" class="hint"></span><button id="cm-new">New</button></div><input id="cm-category-search" type="search" placeholder="Find a category" aria-label="Find a category"><div id="cm-categories"></div><button id="cm-import">Learn tags from existing categories</button><p class="hint">All library categories are listed above. Learning fills empty rules from their clips; saved rules and your drafts stay as they are.</p></aside>
    <div class="cm-main"><section class="cm-editor"><div class="cm-editor-toolbar"><div><h3 id="cm-title">New category</h3><span id="cm-unsaved" class="hint" role="status"></span></div><div class="controls"><label><input id="cm-enabled" type="checkbox" checked> Enable rule</label><button id="cm-save" class="primary">Save rules</button><button id="cm-reset">Reset edits</button><button id="cm-copy">Copy…</button><button id="cm-rename">Rename…</button><button id="cm-delete">Delete rule…</button></div></div>
    <div id="cm-inheritance"><label><input id="cm-inherit" type="checkbox" checked> Use parent rules</label><div id="cm-inherited" class="hint"></div></div>
    <div id="cm-path-field"><label for="cm-path">Category path<input id="cm-path" placeholder="Type a new category path" maxlength="500" autocomplete="off"></label><p id="cm-rename-hint" class="hint" hidden>Renaming updates this rule and its labels. Physical folders stay in place. To edit another category, select it in the list.</p></div>
    <div id="cm-delete-panel" hidden><p>Delete this rule and its label assignments? Video files, physical folders and Foley category assignments stay in place.</p><button id="cm-delete-confirm">Delete rule &amp; labels</button><button id="cm-delete-cancel">Cancel</button></div>
    <div class="cm-rules"><fieldset class="cm-tag-tools"><legend>Find tags</legend>
    <div class="controls"><label>Add tags to<select id="cm-tag-target"><option value="tags_any">Any of these tags</option><option value="tags_all">All of these tags</option><option value="tags_none">Exclude these tags</option></select></label><select id="cm-tag-site" aria-label="Civitai tag site"><option>civitai.red</option><option>civitai.com</option><option>civitaired.com</option></select></div>
    <div class="cm-tag-picker"><label for="cm-tag-query">Search Civitai tags</label><input id="cm-tag-query" type="search" placeholder="Search the Civitai tag list…" maxlength="120" autocomplete="off" role="combobox" aria-autocomplete="list" aria-controls="cm-tag-results" aria-expanded="false"><div id="cm-tag-results" role="listbox" aria-label="Civitai tags" hidden></div></div><p id="cm-tag-search-status" class="hint" role="status"></p>
    <details id="cm-dominant"><summary>Dominant tags from this category</summary><p id="cm-dominant-summary" class="hint"></p><div id="cm-dominant-tags"></div><button id="cm-dominant-add">Add selected tags</button><p class="hint">Includes subfolders. “Elsewhere” is the frequency outside this category.</p></details></fieldset>
    <fieldset class="cm-tag-rules"><legend>Video tag rules</legend><label>Any of these tags<textarea id="cm-tags_any" rows="2" placeholder="walking, outdoors"></textarea></label><label>All of these tags<textarea id="cm-tags_all" rows="2"></textarea></label><label>Exclude these tags<textarea id="cm-tags_none" rows="2"></textarea></label></fieldset>
    <fieldset class="cm-speech-rules"><legend>Spoken words · original &amp; translation</legend><label>Any of these words or phrases<textarea id="cm-speech_any" rows="2" placeholder="hello, good morning"></textarea></label><label>All of these words or phrases<textarea id="cm-speech_all" rows="2"></textarea></label><label>Exclude these words or phrases<textarea id="cm-speech_none" rows="2"></textarea></label></fieldset></div>
    <div class="controls cm-length-rule"><label>Speech condition<select id="cm-speech_state"><option value="any">Any</option><option value="speech">Speech detected</option><option value="no_speech">Audio, no speech detected</option><option value="no_audio">No original audio track</option></select></label><label>Minimum word confidence<input id="cm-min_probability" type="number" min="0" max="1" step="0.05" value="0"></label><span>Clip length · seconds</span><label>Min<input id="cm-min_duration" type="number" min="0" step="any" placeholder="No limit" title="Length in seconds; blank means no limit. Parent limits also apply."></label><label>Max<input id="cm-max_duration" type="number" min="0" step="any" placeholder="No limit" title="Length in seconds; blank means no limit. Parent limits also apply."></label></div>
    <p class="hint">Separate tags and phrases with commas or new lines. Tags match exactly; phrases match whole words, ignoring case and punctuation. Every populated group must match: tags cannot substitute for requested words. “Any” needs at least one term; “All” needs every term. Exclusions always apply. At least one tag, word, speech or length condition is needed.</p>
    <p class="hint">Saving a rule does not move files or change approval. Preview its matches below, then apply the labels you want.</p></section>
    <section class="cm-batch"><div class="cm-heading"><h3>Prepare original speech for sorting &amp; Foley</h3><span id="cm-speech-counts" class="hint"></span></div>
    <div class="controls"><label>Model<select id="cm-speech-model"><option value="small">Small</option><option value="medium">Medium</option><option value="large-v3">Large v3</option><option value="large-v3-turbo">Large v3 Turbo</option></select></label><label>Device<select id="cm-speech-device"><option value="cuda">GPU · FP16</option><option value="cpu">CPU · int8</option></select></label><label>GPU batch<input id="cm-speech-batch" type="number" min="1" max="32" value="4" title="Audio windows decoded together. 1 uses sequential decoding; CPU always uses 1."></label><label>Language<input id="cm-language" maxlength="3" placeholder="auto"></label><label>Detection<select id="cm-detection"><option value="detailed">Detailed · recover short words</option><option value="standard">Standard</option></select></label></div>
    <div class="controls"><label><input id="cm-auto-translate" type="checkbox"> Auto-translate foreign speech for sorting</label><label>Translate to<select id="cm-translation-language"><option value="en">English</option><option value="fr">French</option><option value="de">German</option><option value="es">Spanish</option><option value="it">Italian</option><option value="pt">Portuguese</option><option value="ja">Japanese</option><option value="ko">Korean</option><option value="zh">Chinese</option></select></label><span id="cm-translation-counts" class="hint"></span></div>
    <p id="cm-translation-help" class="hint">Uses your saved Foley vLLM connection and local fallback after speech extraction. Originals stay available for Foley; category word rules also check the translation. Existing transcripts and translations are reused. Apply this choice with the preparation button below.</p>
    <div class="controls"><button id="cm-extract" class="primary">Extract missing speech</button><button id="cm-stop" hidden>Stop</button><button id="cm-resume" hidden>Resume unfinished</button><label><input id="cm-refresh-settings" type="checkbox"> Also refresh results from different extraction settings</label></div>
    <p id="cm-batch-progress" role="status" class="hint"></p><progress id="cm-progress" max="1" value="0" hidden></progress><details id="cm-errors" hidden><summary>Clips needing attention</summary><div></div></details>
    <p class="hint">Words and timestamps are saved in the local SQLite database and reused by Foley. Clips with no audio or no detected speech are complete results too. Finished clips survive stopping and restarting.</p></section>
    <section id="cm-visual-review"></section>
    <section class="cm-review"><div class="cm-heading"><h3>Clips &amp; suggested categories</h3><span id="cm-scope-count" class="hint"></span></div>
    <div class="cm-review-toolbar">
    <input id="cm-clip-search" type="search" placeholder="Find clip, tag or words" aria-label="Search clips">
    <select id="cm-speech-filter" aria-label="Filter by speech"><option value="all">All speech results</option><option value="missing">Missing / outdated</option><option value="speech">Speech detected</option><option value="no_speech">No speech detected</option><option value="no_audio">No audio track</option></select>
    <label title="Show clips without an assigned category or category folder. Proposed destinations do not count as sorted."><input id="cm-hide-sorted" type="checkbox"> Hide sorted</label>
    <label><input id="cm-include-ignored" type="checkbox"> Skipped</label>
    <select id="cm-scope" aria-label="Clip scope"><option value="filtered">All filtered clips</option><option value="selected">Selected clips only</option></select>
    <button id="cm-preview">Preview matches</button><button id="cm-apply" class="primary">Apply chosen categories</button><button id="cm-clear-selection" hidden>Clear selection</button>
    <details id="cm-review-tools"><summary>Tools<span id="cm-tools-status" role="status"></span></summary><div class="cm-review-tools-panel">
    <div class="controls cm-length-filter"><span>Filter length · seconds</span><label>Min<input id="cm-length-min" type="number" min="0" step="any" placeholder="Any"></label><label>Max<input id="cm-length-max" type="number" min="0" step="any" placeholder="Any"></label><button id="cm-length-clear">Clear</button></div>
    <div class="controls"><button id="cm-tag-cache">Cache missing Civitai tag scores</button><button id="cm-tag-stop" hidden>Stop tag cache</button></div><p id="cm-tag-progress" class="hint" role="status"></p>
    <div class="controls"><label>Manual category<select id="cm-manual-category"><option value="">Choose a category</option></select></label><button id="cm-assign">Assign to scope</button><button id="cm-unassign">Remove label from scope</button></div>
    </div></details></div>
    <div class="cm-table"><table><thead><tr><th><input id="cm-select-visible" type="checkbox" aria-label="Select filtered clips"></th><th>Clip / labels</th><th>Tags</th><th>Original speech</th><th>Rule matches</th></tr></thead><tbody id="cm-clips"></tbody></table></div><div class="controls"><button id="cm-prev">Previous</button><span id="cm-page" class="hint"></span><button id="cm-next">Next</button></div></section></div></div>
    <dialog id="cm-copy-dialog"><div class="cm-heading"><h3>Create category copies</h3><button id="cm-copy-close">Close</button></div>
    <p id="cm-copy-source"></p><div class="controls"><label>Copy<select id="cm-copy-mode"><option value="category">This category only</option><option value="branch">This category and subcategories</option><option value="children">All subcategories</option></select></label></div>
    <label for="cm-copy-parent">Destination parent</label><div class="category-picker"><input id="cm-copy-parent" placeholder="Choose or type a parent category" autocomplete="off"></div>
    <p class="hint">Creates categories with their tags, words and length rules. Includes current edits here; subcategories use saved rules. Categories without rules are created with auto-sorting off. Existing destination categories are skipped; the rest are created. Videos stay shared.</p>
    <div id="cm-copy-preview" class="hint"></div><p id="cm-copy-error" role="status"></p><button id="cm-copy-confirm" class="primary">Create copies</button></dialog>
    <dialog id="cm-transcript"><div class="cm-heading"><h3>Original speech</h3><button id="cm-transcript-close">Close</button></div><video controls preload="metadata"></video><div id="cm-transcript-lines"></div></dialog>`;
    const $=id=>root.querySelector('#cm-'+id),lists=['tags_any','tags_all','tags_none','speech_any','speech_all','speech_none'];
    let data=null,edited=null,dirty=false,settingsDirty=false,active=false,busy=false,refreshTask=null,timer=null,page=0,renaming=false,editorReady=false;
    let tagTimer=null,tagController=null,tagSequence=0,tagOptions=[],tagIndex=-1;const tagCache=new Map();
    const durationText=value=>Number.isFinite(value)?`${Number(value.toFixed(2))}s`:'Length unknown';
    const lengthBound=id=>$(id).value.trim()===''?null:Number($(id).value);
    const selected=new Set(),suggestions=new Map(),choices=new Map(),rowCache=new Map();
    const sortingFilterStorage='s3f-category-hide-sorted:'+folder;
    try{$('hide-sorted').checked=localStorage.getItem(sortingFilterStorage)==='true';}catch{}
    let rulesVersion=0,draftTimer=null,inventoryVersion=0,categoryCounts=new Map(),pendingPreview=null;
    const drafts=new Map(),draftStorage='s3f-category-drafts:'+folder;let currentKey='new',storageAvailable=true;
    try{const saved=JSON.parse(sessionStorage.getItem(draftStorage)||'null');if(saved?.version===1){for(const [key,value] of saved.drafts)drafts.set(key,value);currentKey=saved.currentKey;}}catch{storageAvailable=false;}
    const collapseStorage='s3f-category-collapsed:'+folder,collapsed=new Set();
    try{const saved=JSON.parse(localStorage.getItem(collapseStorage)||'[]');if(Array.isArray(saved))for(const path of saved)if(typeof path==='string')collapsed.add(path);}catch{}
    const labels={missing:'Not extracted',stale:'Source changed',speech:'Speech detected',no_speech:'No speech detected',no_audio:'No audio track'};
    const message=(text,error=false)=>{$('message').textContent=text;$('message').classList.toggle('error',error);};
    async function request(action,body={}){const response=await fetch(new URL(`../categories/${folder}/${action}`,location.href),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal:AbortSignal.timeout(60000)});if(!response.ok)throw Error(await response.text());return response.json();}
    const tagName=value=>value.normalize('NFKC').toLowerCase().replaceAll('_',' ').trim().replace(/\s+/g,' ');
    const fieldTags=id=>$(id).value.split(/[,\n]/).map(tagName).filter(Boolean);
    function addTags(names){
        if(busy)return;
        const target=$('tag-target').value,tags=[...new Set([...fieldTags(target),...names.map(tagName)])];
        if(tags.length>100){message('Use up to 100 tags per rule field.',true);return;}
        $(target).value=tags.join(', ');formChanged();
    }
    function renderDominant(){
        const path=$('path').value.trim(),profile=data?.tag_profiles?.[path],target=$('tag-target').value;
        const signature=JSON.stringify([path,profile,target,fieldTags(target)]),box=$('dominant-tags');
        if(box.dataset.signature===signature)return;
        const retain=box.dataset.path===path&&box.dataset.target===target;
        const checked=new Map([...box.querySelectorAll('input')].map(input=>[input.value,input.checked]));
        box.dataset.signature=signature;box.dataset.path=path;box.dataset.target=target;
        $('dominant-summary').textContent=!profile?'Choose an existing category to see its dominant tags.':
            !profile.tagged?`${profile.clips} clips · no saved tags yet. Use Folder tools → Tags first.`:
            `${profile.tagged} / ${profile.clips} clips have tags · ${profile.tags.length} most frequent tags`+(profile.tagged<2?' · one tagged clip is too little for automatic suggestions.':'');
        const current=new Set(fieldTags(target));
        box.replaceChildren(...(profile?.tags||[]).map(tag=>{
            const label=document.createElement('label'),input=document.createElement('input'),name=document.createElement('span'),count=document.createElement('small');
            input.type='checkbox';input.value=tag.name;input.checked=!current.has(tag.name)&&(retain&&checked.has(tag.name)?checked.get(tag.name):profile.recommended.includes(tag.name));
            input.onchange=controls;name.textContent=tag.name;
            count.textContent=`${tag.count}/${profile.tagged} · ${Math.round(tag.share*100)}% here · ${Math.round(tag.outside_share*100)}% elsewhere`+(current.has(tag.name)?' · already added':'');
            label.append(input,name,count);return label;
        }));
    }
    function closeTagSearch(){
        clearTimeout(tagTimer);tagTimer=null;tagController?.abort();tagController=null;tagSequence++;
        tagOptions=[];tagIndex=-1;$('tag-results').hidden=true;$('tag-results').replaceChildren();
        $('tag-query').setAttribute('aria-expanded','false');$('tag-query').removeAttribute('aria-activedescendant');
    }
    function showTags(tags){
        const existing=new Set(fieldTags($('tag-target').value));tagOptions=tags.filter(tag=>!existing.has(tagName(tag.name)));tagIndex=-1;
        $('tag-results').replaceChildren(...tagOptions.map((tag,index)=>{
            const button=document.createElement('button');button.type='button';button.id='cm-tag-option-'+index;button.setAttribute('role','option');button.setAttribute('aria-selected','false');button.textContent=tag.name;
            button.onmousedown=event=>event.preventDefault();button.onclick=()=>chooseTag(index);return button;
        }));
        $('tag-results').hidden=!tagOptions.length;$('tag-query').setAttribute('aria-expanded',String(!!tagOptions.length));
        $('tag-search-status').textContent=tagOptions.length?'Choose a tag to add it to the selected rule field.':'No new matching tags.';
    }
    function chooseTag(index){
        const tag=tagOptions[index];if(!tag||busy)return;
        addTags([tag.name]);closeTagSearch();$('tag-query').value='';$('tag-query').focus();
        $('tag-search-status').textContent='Added '+tag.name+'. Save the category to keep this rule.';
    }
    async function searchTags(){
        const query=$('tag-query').value.trim(),site=$('tag-site').value;
        closeTagSearch();if(!query||!active){$('tag-search-status').textContent='';return;}
        const key=site+':'+query.toLowerCase(),sequence=tagSequence;
        if(tagCache.has(key)){showTags(tagCache.get(key));return;}
        tagController=new AbortController();$('tag-search-status').textContent='Searching Civitai…';
        try{
            const response=await fetch(new URL(`../civitai/${folder}/tag_search`,location.href),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({query,site}),signal:AbortSignal.any([tagController.signal,AbortSignal.timeout(20000)])});
            if(!response.ok)throw Error(await response.text());const result=await response.json();
            if(sequence!==tagSequence||!active)return;
            tagCache.set(key,result.tags);if(tagCache.size>40)tagCache.delete(tagCache.keys().next().value);showTags(result.tags);
        }catch(error){if(sequence===tagSequence&&active)$('tag-search-status').textContent='Tag search unavailable. Press Enter to retry. '+error.message;}
    }
    $('tag-query').oninput=()=>{closeTagSearch();$('tag-search-status').textContent='';if($('tag-query').value.trim())tagTimer=setTimeout(()=>void searchTags(),250);};
    $('tag-query').onfocus=()=>{if($('tag-query').value.trim())void searchTags();};
    $('tag-query').onblur=()=>setTimeout(()=>{if(document.activeElement!==$('tag-query'))closeTagSearch();},100);
    $('tag-query').onkeydown=event=>{
        if(event.key==='Escape'){event.preventDefault();closeTagSearch();return;}
        if(event.key==='Enter'){event.preventDefault();tagIndex>=0?chooseTag(tagIndex):void searchTags();return;}
        if(!['ArrowDown','ArrowUp'].includes(event.key)||!tagOptions.length)return;
        event.preventDefault();tagIndex=tagIndex<0?(event.key==='ArrowDown'?0:tagOptions.length-1):(tagIndex+(event.key==='ArrowDown'?1:-1)+tagOptions.length)%tagOptions.length;
        for(const [index,button] of [...$('tag-results').children].entries())button.setAttribute('aria-selected',String(index===tagIndex));
        const option=$('tag-results').children[tagIndex];$('tag-query').setAttribute('aria-activedescendant',option.id);option.scrollIntoView({block:'nearest'});
    };
    $('tag-site').onchange=()=>void searchTags();
    $('tag-target').onchange=()=>{renderDominant();controls();if($('tag-query').value.trim())void searchTags();};
    $('dominant-add').onclick=()=>addTags([...root.querySelectorAll('#cm-dominant-tags input:checked')].map(input=>input.value));
    function sortingVisible(entry){return !$('hide-sorted').checked||!(entry.memberships?.length||entry.categories.length);}
    function filtered(){const minimum=lengthBound('length-min'),maximum=lengthBound('length-max');const terms=$('clip-search').value.toLocaleLowerCase().split(/\s+/).filter(Boolean),filter=$('speech-filter').value;return (data?.entries||[]).filter(e=>sortingVisible(e)&&(minimum===null||Number.isFinite(e.duration_seconds)&&e.duration_seconds>=minimum)&&(maximum===null||Number.isFinite(e.duration_seconds)&&e.duration_seconds<=maximum)&&(!e.ignored||$('include-ignored').checked)&&(filter==='all'||filter==='missing'&&['missing','stale'].includes(e.speech_state)||e.speech_state===filter)&&terms.every(t=>(e.name+' '+e.tags.join(' ')+' '+e.transcript+' '+(e.translation||'')).toLocaleLowerCase().includes(t)));}
    function scope(){return $('scope').value==='selected'?(data?.entries||[]).filter(e=>selected.has(e.clip)&&sortingVisible(e)):filtered();}
    function chosenMatch(row){return choices.has(row.clip)?choices.get(row.clip):row.matches.find(match=>match.recommended)?.id;}
    function selectedMatches(){return scope().flatMap(entry=>{const row=suggestions.get(entry.clip),match=row?.matches.find(match=>match.id===chosenMatch(row));return match&&(!match.assigned||match.needs_update)?[{clip:entry.clip,token:row.token,categories:[match.id]}]:[];});}
    const categoryKey=category=>category?.id?'id:'+category.id:category?.path?'path:'+category.path:'new';
    function formValues(){return {path:$('path').value,enabled:$('enabled').checked,inherit:$('inherit').checked,...Object.fromEntries([...lists,'speech_state','min_probability','min_duration','max_duration'].map(key=>[key,$(key).value]))};}
    function persistDrafts(){
        clearTimeout(draftTimer);draftTimer=null;
        try{sessionStorage.setItem(draftStorage,JSON.stringify({version:1,currentKey,drafts:[...drafts]}));storageAvailable=true;}catch{storageAvailable=false;}
    }
    function rememberDraft(){if(dirty)drafts.set(currentKey,{edited,values:formValues(),renaming});clearTimeout(draftTimer);draftTimer=setTimeout(persistDrafts,250);}
    function formChanged(event){const wasDirty=dirty;dirty=true;rememberDraft();if(!wasDirty)renderCategories();if(!event||event.target.id.startsWith('cm-tags_'))renderDominant();if(event?.target.id==='cm-path'||event?.target.id==='cm-inherit')renderInherited();controls(true);}
    function categories(){
        const saved=data?.categories||[],items=new Map(saved.map(category=>[categoryKey(category),category])),paths=new Set(data?.existing_paths||[]),savedPaths=new Set(saved.map(category=>category.path));
        for(const category of saved){const parts=category.path.split('/');while(parts.length>1){parts.pop();paths.add(parts.join('/'));}}
        for(const path of paths)if(!savedPaths.has(path))items.set('path:'+path,{path});
        for(const [key,draft] of drafts)if(!items.has(key)&&!(key==='id:library'&&data?.inheritance_supported))items.set(key,{...draft.edited,path:draft.edited?.path||draft.values.path||'New category',draftKey:key});
        return [...(data?.inheritance_supported?[data.shared_rule]:[]),...[...items.values()].sort((a,b)=>a.path.localeCompare(b.path))];
    }
    function edit(category){
        if(editorReady)rememberDraft();
        closeTagSearch();$('tag-query').value='';$('tag-search-status').textContent='';
        currentKey=category?.draftKey||categoryKey(category);const draft=drafts.get(currentKey);
        edited=structuredClone(draft?draft.edited:category||null);dirty=!!draft;renaming=draft?.renaming||false;editorReady=true;
        const values=draft?.values||{path:category?.path||'',enabled:category?.enabled??true,inherit:category?.inherit??true,...Object.fromEntries(lists.map(key=>[key,(category?.rule?.[key]||[]).join(', ')])),speech_state:category?.rule?.speech_state||'any',min_probability:category?.rule?.min_probability??0};
        $('min_duration').value=values.min_duration??category?.rule?.min_duration??'';$('max_duration').value=values.max_duration??category?.rule?.max_duration??'';
        $('inherit').checked=values.inherit??edited?.inherit??true;
        for(const [key,value] of Object.entries(values))if(key==='enabled'||key==='inherit')$(key).checked=value;else if(key!=='combine')$(key).value=value;
        $('delete-panel').hidden=true;message('');persistDrafts();render();
    }
    function renderCategories(){
        if(!data)return;
        const query=$('category-search').value.toLocaleLowerCase().trim(),all=categories(),parents=new Set();
        for(const category of all){const parts=category.path.split('/');while(parts.length>1){parts.pop();parents.add(parts.join('/'));}}
        const shown=all.filter(category=>query?(category.scope==='library'?'Whole library':category.path).toLocaleLowerCase().includes(query):![...collapsed].some(parent=>category.path.startsWith(parent+'/')));
        const signature=JSON.stringify([query,currentKey,all.map(category=>[categoryKey(category),category.path,category.enabled]),[...drafts.keys()],inventoryVersion,[...collapsed]]);
        $('category-count').textContent=query?`${shown.length} / ${all.length}`:String(all.length);
        if($('categories').dataset.signature===signature)return;
        $('categories').dataset.signature=signature;
        $('categories').replaceChildren(...shown.map(category=>{
            const key=category.draftKey||categoryKey(category),row=document.createElement('div'),button=document.createElement('button'),count=document.createElement('small');
            row.className='cm-category-row';row.style.paddingInlineStart=(Math.min(4,category.path.split('/').length-1)*10)+'px';button.className='cm-category-select';
            button.textContent=category.scope==='library'?'Whole library · shared rules':category.path;button.dataset.key=key;button.setAttribute('aria-pressed',String(currentKey===key));
            const clips=category.scope==='library'?data.entries.length:categoryCounts.get(category.path)||0;
            count.textContent=`${clips} clips · ${drafts.has(key)?'Unsaved draft':!category.id?'No rules yet':category.enabled?'Rules saved':'Rule disabled'}`;
            button.append(count);button.onclick=()=>{if(!busy)edit(category);};
            if(parents.has(category.path)){
                const toggle=document.createElement('button'),expanded=!!query||!collapsed.has(category.path);
                toggle.className='cm-category-toggle';toggle.dataset.path=category.path;toggle.textContent=expanded?'▾':'▸';toggle.type='button';
                toggle.setAttribute('aria-expanded',String(expanded));toggle.setAttribute('aria-label',(expanded?'Collapse ':'Expand ')+category.path);
                toggle.disabled=!!query;toggle.title=query?'Clear search to collapse categories.':(expanded?'Collapse ':'Expand ')+category.path;
                toggle.onclick=()=>{expanded?collapsed.add(category.path):collapsed.delete(category.path);try{localStorage.setItem(collapseStorage,JSON.stringify([...collapsed]));}catch{}renderCategories();[...root.querySelectorAll('.cm-category-toggle')].find(button=>button.dataset.path===category.path)?.focus();};
                row.append(toggle);
            }else {const spacer=document.createElement('span');spacer.className='cm-category-spacer';spacer.setAttribute('aria-hidden','true');row.append(spacer);}
            row.append(button);return row;
        }));
        if(!shown.length){const hint=document.createElement('p');hint.className='hint';hint.textContent=query?'No matching categories.':'No categories yet. Choose New to create one.';$('categories').append(hint);}
    }
    function renderInherited(){
        $('inheritance').hidden=!data?.inheritance_supported||edited?.scope==='library';
        const inherited=[];let use=$('inherit').checked;
        const parts=$('path').value.trim().split('/');parts.pop();
        while(use&&parts.length){const path=parts.join('/'),parent=data?.categories.find(category=>category.path.toLowerCase()===path.toLowerCase());if(parent){if(parent.enabled)inherited.unshift(parent);use=parent.inherit!==false;}parts.pop();}
        if(use&&data?.shared_rule?.enabled)inherited.unshift(data.shared_rule);
        const nodes=inherited.flatMap(parent=>{
            const rule=parent.rule,terms=lists.filter(key=>rule[key]?.length).map(key=>`${key.replaceAll('_',' ')}: ${rule[key].join(', ')}`);
            if(rule.min_duration!=null||rule.max_duration!=null)terms.push(`length: ${rule.min_duration??0}–${rule.max_duration??'unlimited'} seconds`);
            if(rule.speech_state!=='any')terms.push('speech: '+labels[rule.speech_state]);
            if(!terms.length)return [];
            const line=document.createElement('div'),button=document.createElement('button');button.textContent=parent.scope==='library'?'Whole library':parent.path;button.onclick=()=>{if(!busy)edit(parent);};
            line.append(button,document.createTextNode(' '+terms.join(' · ')+' (all populated groups required)'));return [line];
        });
        $('inherited').replaceChildren(...nodes);
        const note=document.createElement('div');note.textContent=nodes.length?'These saved parent conditions must also match. Fields below add this category’s refinements.':use?'No shared conditions yet. Select a parent folder or Whole library to add them.':'Only this category’s own conditions will be used.';$('inherited').append(note);
    }
    function countCategories(){categoryCounts=new Map();for(const entry of data.entries)for(const path of entry.memberships||entry.categories)categoryCounts.set(path,(categoryCounts.get(path)||0)+1);inventoryVersion++;}
    function controls(editorOnly=false){
        for(const id of ['path','enabled','inherit','speech_state','min_probability','min_duration','max_duration','tag-query','tag-site','tag-target',...lists])$(id).disabled=busy||!data;
        for(const id of ['save','reset','rename','delete','copy','copy-confirm'])$(id).disabled=busy||!data;
        const library=edited?.scope==='library';
        $('copy').disabled||=library||!$('path').value.trim();$('copy-confirm').disabled||=!$('copy-parent').value.trim();
        $('save').disabled||=!library&&!$('path').value.trim();$('delete').disabled||=library||!edited?.id;$('rename').disabled||=library||!edited?.path;
        $('unsaved').textContent=dirty?(storageAvailable?'Unsaved draft · kept in this tab':'Unsaved draft · kept until this page closes'):edited?.id?'Rules saved':edited?.path?'No rules yet · add conditions and save':'';
        $('title').textContent=library?'Whole library · shared rules':edited?.path||'New category';
        $('path-field').hidden=library||!!edited?.path&&!renaming;$('path').readOnly=!!edited?.path&&!renaming;$('rename-hint').hidden=!renaming;
        for(const button of root.querySelectorAll('#cm-dominant button,#cm-dominant input,#cm-tag-results button,#cm-inherited button'))button.disabled=busy;
        $('dominant-add').disabled=busy||!root.querySelector('#cm-dominant-tags input:checked');
        if(editorOnly===true)return;
        const job=data?.job||{},running=['queued','running','stopping'].includes(job.stage),count=scope().length;
        for(const id of ['import','new','refresh','preview','apply','assign','unassign','extract','resume','stop','tag-cache','tag-stop'])$(id).disabled=busy||!data;
        $('preview').disabled||=!count;$('extract').disabled||=running||!count;
        const matches=selectedMatches();$('apply').disabled||=!matches.length;$('assign').disabled||=!count||!$('manual-category').value;$('unassign').disabled=$('assign').disabled;
        $('stop').hidden=!running;$('stop').disabled||=job.cancel===true;$('resume').hidden=!['stopped','error','interrupted','complete_with_errors'].includes(job.stage);
        for(const id of ['speech-model','speech-device','speech-batch','language','detection','auto-translate','translation-language','refresh-settings'])$(id).disabled=busy||running;
        $('auto-translate').disabled||=!data?.translation_supported;$('translation-language').disabled||=!$('auto-translate').checked;
        $('translation-help').textContent=data&&!data.translation_supported?'Restart ComfyUI to enable speech translation.':'Uses your saved Foley vLLM connection and local fallback after speech extraction. Originals stay available for Foley; category word rules also check the translation. Existing transcripts and translations are reused. Apply this choice with the preparation button below.';
        $('extract').textContent=$('auto-translate').checked?'Prepare speech + translations':'Extract missing speech';
        $('clear-selection').hidden=!selected.size;
        $('scope-count').textContent=`${count} clips in scope · ${selected.size} selected`;
        $('apply').textContent=`Apply chosen categories${matches.length?' · '+matches.length+' clips':''}`;
        const tagJob=data?.tag_job||{},caching=tagJob.kind==='tags'&&['running','stopping'].includes(tagJob.stage),missing=scope().filter(entry=>entry.civitai_tag_id&&!entry.tag_scores_cached).length;
        $('tag-cache').disabled||=caching||!count;$('preview').disabled||=caching;$('tag-cache').textContent='Cache missing Civitai tag scores'+(missing?' · '+missing:'');$('tag-stop').hidden=!caching;$('tag-stop').disabled||=tagJob.stage==='stopping';
        $('tools-status').textContent=(lengthBound('length-min')!==null||lengthBound('length-max')!==null?' · length':'')+(caching?` · caching ${tagJob.completed}/${tagJob.total}`:tagJob.kind==='tags'&&tagJob.errors?.length?' · cache errors':'');
        $('tag-progress').textContent=tagJob.kind==='tags'?`${tagJob.stage} · ${tagJob.completed} / ${tagJob.total} fetched · ${tagJob.skipped} already cached`+(tagJob.errors?.length?' · '+tagJob.errors[0].error:''):'Saved per-clip scores help choose between matching categories. Missing scores use tag / word matches; ties need review.';
    }
    // Media stays attached while suggestions, choices and polling update the row.
    root.addEventListener('play',event=>{if(event.target.tagName==='VIDEO')for(const video of root.querySelectorAll('video'))if(video!==event.target)video.pause();},true);
    function clipRow(entry){
        const tr=document.createElement('tr');for(let i=0;i<5;i++)tr.append(document.createElement('td'));
        const choose=document.createElement('input');choose.type='checkbox';choose.setAttribute('aria-label','Select '+entry.name);
        choose.onchange=()=>{choose.checked?selected.add(entry.clip):selected.delete(entry.clip);$('scope').value='selected';render();};tr.cells[0].append(choose);
        const info=tr.cells[1],name=document.createElement('button'),paths=document.createElement('small'),frame=document.createElement('div'),watch=document.createElement('button'),thumb=document.createElement('img'),caption=document.createElement('span'),editor=document.createElement('button');
        name.className='cm-clip-link';name.textContent=entry.name;paths.className='cm-clip-labels';frame.className='cm-preview';watch.className='cm-watch';
        watch.setAttribute('aria-label','Watch '+entry.name);thumb.loading='lazy';thumb.decoding='async';thumb.alt='';thumb.src=new URL(`../civitai/${folder}/thumbnail/${entry.clip}`,location.href).href;thumb.onerror=()=>{thumb.hidden=true;};
        caption.textContent='▶ Watch clip';watch.append(thumb,caption);frame.append(watch);
        function start(){
            let player=frame.querySelector('video');
            if(!player){
                player=document.createElement('video');player.controls=true;player.playsInline=true;player.preload='none';player.setAttribute('aria-label','Preview '+entry.name);
                player.src=new URL(`../civitai/${folder}/local/${entry.clip}`,location.href).href;
                const close=document.createElement('button');close.className='cm-stop-preview';close.textContent='Close preview';close.onclick=()=>tr.stopPreview();
                player.onerror=()=>message('Could not load this clip. Refresh the library and try again.',true);
                watch.hidden=true;frame.append(player,close);
            }
            void player.play().catch(()=>{});
        }
        tr.stopPreview=()=>{const player=frame.querySelector('video');if(player){player.pause();player.removeAttribute('src');player.load();player.remove();frame.querySelector('.cm-stop-preview').remove();watch.hidden=false;}};
        watch.onclick=start;name.onclick=start;editor.className='cm-open-editor';editor.textContent='Open in workspace';editor.onclick=()=>void perform(async()=>{await openClip(entry.clip);});
        info.append(name,paths,frame,editor);return tr;
    }
    function render(){if(!data)return;
        renderCategories();renderInherited();
        const manual=$('manual-category').value,signature=JSON.stringify(data.categories.map(c=>[c.id,c.path]));if($('manual-category').dataset.signature!==signature){$('manual-category').replaceChildren(new Option('Choose a category',''),...data.categories.map(c=>new Option(c.path,c.id)));$('manual-category').dataset.signature=signature;$('manual-category').value=manual;}
        renderDominant();
        const savedNow=new Set(['queued','running','stopping'].includes(data.job.stage)?(data.job.items||[]).filter(i=>['done','skipped'].includes(i.state)).map(i=>i.clip):[]);
        const complete=data.entries.filter(e=>savedNow.has(e.clip)||!['missing','stale'].includes(e.speech_state)).length;$('speech-counts').textContent=`${complete} / ${data.entries.length} saved`;
        $('translation-counts').textContent=data.speech_translation?.enabled?`${data.entries.filter(entry=>entry.translation_state==='ready').length} translations saved · ${data.entries.filter(entry=>entry.speech_state==='speech'&&entry.translation_state==='missing').length} missing`:'';
        const job=data.job,items=job.items||[],done=items.filter(i=>['done','skipped','error'].includes(i.state)).length,skipped=items.filter(i=>i.state==='skipped').length,errors=items.filter(i=>i.state==='error');
        $('batch-progress').textContent=(job.progress||'')+(items.length?` · ${done}/${items.length} handled · ${skipped} already saved · ${errors.length} errors`:'');$('progress').hidden=!items.length;$('progress').max=items.length||1;$('progress').value=done;
        $('errors').hidden=!errors.length;$('errors').querySelector('div').replaceChildren(...errors.map(i=>{const p=document.createElement('p');p.textContent=i.name+': '+i.error;return p;}));
        const rows=filtered();page=Math.min(page,Math.max(0,Math.ceil(rows.length/30)-1));const displayed=rows.slice(page*30,page*30+30);
        const rendered=displayed.map(entry=>{
            const previous=rowCache.get(entry.clip),signature=JSON.stringify([entry,suggestions.get(entry.clip),choices.get(entry.clip)]);
            if(previous?.signature===signature){previous.tr.querySelector('input').checked=selected.has(entry.clip);return previous.tr;}
            const tr=previous?.tr||clipRow(entry);tr.cells[0].querySelector('input').checked=selected.has(entry.clip);
            tr.querySelector('.cm-clip-labels').textContent=[durationText(entry.duration_seconds),entry.folder_category&&'Folder: '+entry.folder_category,...entry.categories].filter(Boolean).join(' · ')||'No category';
            const tagsOpen=tr.cells[2].querySelector('details')?.open||false;let column=2;
            const cell=()=>{const td=tr.cells[column++];td.replaceChildren();return td;};
            const tags=cell(),details=document.createElement('details'),summary=document.createElement('summary');summary.textContent=entry.tags.length+' tags';const text=document.createElement('p');text.textContent=entry.tags.join(', ');details.open=tagsOpen;details.append(summary,text);tags.append(details);
            const speech=cell(),state=document.createElement('strong');state.textContent=labels[entry.speech_state]+(entry.language?' · '+entry.language:'');speech.append(state);if(entry.transcript){const quote=document.createElement('p');quote.textContent=entry.transcript.slice(0,180);speech.append(quote);}if(entry.translation){const translated=document.createElement('p');translated.className='cm-translation';translated.textContent=`${entry.translation_language} translation: ${entry.translation.slice(0,180)}`;speech.append(translated);}else if(entry.speech_state==='speech'&&entry.translation_state==='missing'){const missing=document.createElement('small');missing.textContent='Translation not prepared yet';speech.append(missing);}if(!['missing','stale'].includes(entry.speech_state)){const view=document.createElement('button');view.textContent=`View words · ${entry.word_count}`;view.onclick=()=>void transcript(entry);speech.append(view);}
            const expanded=new Set([...tr.cells[4].querySelectorAll('.cm-match')].filter(card=>card.querySelector('details').open).map(card=>card.dataset.match));
            const matches=cell(),preview=suggestions.get(entry.clip);if(!preview)matches.textContent='Preview rules to see matches';else if(!preview.matches.length)matches.textContent=preview.speech_state==='missing'?'No match · speech not extracted':'No matching rule';else {if(preview.ambiguous){const note=document.createElement('p');note.textContent='Similar matches · choose one destination';matches.append(note);}for(const match of preview.matches){
                const label=document.createElement('label'),input=document.createElement('input');input.type='checkbox';input.checked=match.id===chosenMatch(preview);input.onchange=()=>{choices.set(entry.clip,input.checked?match.id:null);render();};const span=document.createElement('span');span.textContent=match.path+(match.recommended?' · best match':'')+(match.assigned?' · applied':'');label.append(input,span);const reason=document.createElement('small');reason.textContent=[match.evidence.duration&&`Length: ${durationText(match.evidence.duration.seconds)} · required ${match.evidence.duration.min??0}–${match.evidence.duration.max??'unlimited'}s`,match.evidence.tag_support?.length&&match.evidence.tag_support.map(tag=>tag.name+': '+(tag.score!==undefined?'Civitai score '+tag.score:tag.basis)+(tag.upVotes!==undefined?' · +'+tag.upVotes+' / −'+Math.abs(tag.downVotes||0):'')+(tag.library_total?' · '+tag.library_count+'/'+tag.library_total+' tagged clips':'')).join('; '),match.evidence.tags.length&&'Tags: '+match.evidence.tags.join(', '),match.evidence.phrases.filter(phrase=>!match.evidence.translated_phrases?.includes(phrase)).length&&'Words: '+match.evidence.phrases.filter(phrase=>!match.evidence.translated_phrases?.includes(phrase)).join(', '),match.evidence.translated_phrases?.length&&`Translated words (${match.evidence.translation_language}): `+match.evidence.translated_phrases.join(', '),match.evidence.speech_state&&labels[match.evidence.speech_state]].filter(Boolean).join(' · ');const card=document.createElement('div');card.className='cm-match';card.dataset.match=match.id;card.append(label);
                if(match.evidence.ranking){const score=document.createElement('small');score.className='cm-rank';const parts=match.evidence.ranking;score.textContent=(match.evidence.phrases.length?'Word match · priority · ':'No word match · ')+`Support ${match.rank_score.toFixed(2)} · tags ${parts.tags.toFixed(2)} + words ${parts.words.toFixed(2)}`+(parts.speech_state?` + speech ${parts.speech_state.toFixed(2)}`:'')+(parts.duration?` + length ${parts.duration.toFixed(2)}`:'')+(parts.tiebreak==='rarer_tags'?' · rarer tags break the tie':'');card.append(score);}
                const explanation=document.createElement('details'),heading=document.createElement('summary');explanation.open=expanded.has(match.id);heading.textContent=`${match.evidence.tags.length} matching tags · ${match.evidence.phrases.length} matching phrases`;explanation.append(heading,reason);card.append(explanation);matches.append(card);
            }}rowCache.set(entry.clip,{signature,tr});return tr;
        });
        const body=$('clips');for(let i=0;i<rendered.length;i++)if(body.children[i]!==rendered[i])body.insertBefore(rendered[i],body.children[i]||null);while(body.children.length>rendered.length)body.lastChild.remove();
        const visible=new Set(displayed.map(e=>e.clip));for(const id of rowCache.keys())if(!visible.has(id)){rowCache.get(id).tr.stopPreview();rowCache.delete(id);}
        $('select-visible').checked=!!rows.length&&rows.every(e=>selected.has(e.clip));$('select-visible').indeterminate=rows.some(e=>selected.has(e.clip))&&!$('select-visible').checked;
        $('page').textContent=rows.length?`${page*30+1}–${Math.min(rows.length,(page+1)*30)} / ${rows.length} clips`:'No clips match these filters';$('prev').disabled=page===0;$('next').disabled=(page+1)*30>=rows.length;controls();
    }
    async function refresh(force=true){
        if(refreshTask){if(!force)return refreshTask;await refreshTask.catch(()=>{});return refresh();}
        const version=rulesVersion;
        refreshTask=(async()=>{
            if(!force&&data){
                const incoming=await request('rules');if(!active||version!==rulesVersion)return;
                const finished=['queued','running','stopping'].includes(data.job?.stage)&&!['queued','running','stopping'].includes(incoming.job?.stage)||['running','stopping'].includes(data.tag_job?.stage)&&!['running','stopping'].includes(incoming.tag_job?.stage)||pendingPreview&&!['running','stopping'].includes(incoming.tag_job?.stage);
                if(JSON.stringify(data.categories)!==JSON.stringify(incoming.categories)||JSON.stringify(data.shared_rule)!==JSON.stringify(incoming.shared_rule))suggestions.clear();
                Object.assign(data,incoming);render();
                if(!finished)return;
            }
            const incoming=await request('status');if(!active||version!==rulesVersion)return;data=incoming;countCategories();
            for(const id of selected)if(!data.entries.some(e=>e.clip===id))selected.delete(id);
            if(!settingsDirty){$('speech-model').value=data.speech_settings.speech_model;$('speech-device').value=data.speech_settings.speech_device||'cuda';$('speech-batch').value=data.speech_settings.speech_batch_size??4;$('language').value=data.speech_settings.speech_language;$('detection').value=data.speech_settings.speech_detection;$('auto-translate').checked=data.speech_translation?.enabled===true;$('translation-language').value=data.speech_translation?.language||'en';}
            if(!editorReady){const all=categories();edit(all.find(category=>(category.draftKey||categoryKey(category))===currentKey)||all[0]);}else render();
            if(pendingPreview&&!['running','stopping'].includes(data.tag_job?.stage)){const ids=pendingPreview;pendingPreview=null;await previewMatches(ids);}
        })();try{await refreshTask;}finally{refreshTask=null;}
    }
    async function perform(action){if(busy)return;busy=true;controls();try{await action();}catch(error){message(error.message,true);}finally{busy=false;controls();}}
    async function transcript(entry){await perform(async()=>{const {timing}=await request('transcript',{clip:entry.clip});if(!timing)throw Error('No current transcript. Extract missing speech first.');const player=$('transcript').querySelector('video');player.src=new URL(`../civitai/${folder}/local/${entry.clip}`,location.href).href;$('transcript-lines').replaceChildren(...timing.lines.map(line=>{const row=document.createElement('p'),button=document.createElement('button');button.textContent=`${(line.start_ms/1000).toFixed(2)}–${(line.end_ms/1000).toFixed(2)}s`;button.onclick=()=>{player.currentTime=line.start_ms/1000;void player.play().catch(()=>{});};row.append(button,document.createTextNode(' '+line.text));const translation=timing.translation?.lines.find(translated=>translated.id===line.id);if(translation){const translated=document.createElement('span');translated.className='cm-translation';translated.textContent=`${timing.translation.language} translation: ${translation.text}`;row.append(translated);}row.title=line.words.map(w=>`${(w.start_ms/1000).toFixed(2)}s ${w.text.trim()} · ${Math.round(w.probability*100)}%`).join('\n');return row;}));if(!timing.lines.length)$('transcript-lines').textContent=timing.note||'No spoken words detected.';$('transcript').showModal();});}
    $('transcript-close').onclick=()=>$('transcript').close();$('transcript').onclose=()=>{const player=$('transcript').querySelector('video');player.pause();player.removeAttribute('src');player.load();};
    for(const id of ['path','enabled','inherit','speech_state','min_probability','min_duration','max_duration',...lists])$(id).addEventListener('input',formChanged);
    for(const id of ['speech-model','speech-device','speech-batch','language','detection','auto-translate','translation-language'])$(id).addEventListener('input',()=>{settingsDirty=true;controls();});
    $('category-search').oninput=render;for(const id of ['clip-search','speech-filter','include-ignored','length-min','length-max'])$(id).oninput=()=>{page=0;render();};$('scope').onchange=controls;$('manual-category').onchange=controls;
    $('hide-sorted').onchange=()=>{try{localStorage.setItem(sortingFilterStorage,String($('hide-sorted').checked));}catch{}page=0;render();};
    $('select-visible').onchange=()=>{for(const e of filtered())$('select-visible').checked?selected.add(e.clip):selected.delete(e.clip);$('scope').value='selected';render();};$('clear-selection').onclick=()=>{selected.clear();$('scope').value='selected';render();};$('prev').onclick=()=>{page--;render();};$('next').onclick=()=>{page++;render();};
    $('length-clear').onclick=()=>{$('length-min').value='';$('length-max').value='';page=0;render();};
    $('new').onclick=()=>{edit(null);$('path').focus();};
    $('rename').onclick=()=>{renaming=true;controls();$('path').focus();$('path').select();};
    $('reset').onclick=()=>{drafts.delete(currentKey);dirty=false;edit(edited?.scope==='library'?data.shared_rule:data.categories.find(category=>category.id===edited?.id&&category.id)||data.categories.find(category=>category.path===edited?.path)||(edited?.path?{path:edited.path}:null));};
    function readRule(){return {...Object.fromEntries(lists.map(k=>[k,$(k).value.split(/[,\n]/).map(s=>s.trim()).filter(Boolean)])),combine:'all',speech_state:$('speech_state').value,min_probability:Number($('min_probability').value),min_duration:lengthBound('min_duration'),max_duration:lengthBound('max_duration')};}
    const copyPicker=categoryPicker($('copy-parent'),()=>categories().map(category=>category.path).filter(Boolean));
    function copyPaths(){
        const paths=new Set([...(data?.existing_paths||[]),...(data?.categories||[]).map(category=>category.path)]);
        for(const path of [...paths]){const parts=path.split('/');while(parts.length>1){parts.pop();paths.add(parts.join('/'));}}
        return [...paths].sort((a,b)=>a.localeCompare(b));
    }
    function copyPreview(){
        const source=$('path').value.trim(),parent=$('copy-parent').value.trim(),mode=$('copy-mode').value;
        const children=copyPaths().filter(path=>path.toLowerCase().startsWith(source.toLowerCase()+'/'));
        const paths=[...(mode==='children'?[]:[source]),...(mode==='category'?[]:children)];
        const base=mode==='children'?parent:parent+'/'+source.split('/').at(-1),targets=paths.map(path=>base+path.slice(source.length));
        const existing=new Set(copyPaths().map(path=>path.toLowerCase())),created=targets.filter(path=>!existing.has(path.toLowerCase())),skipped=targets.length-created.length;
        $('copy-preview').textContent=parent?`Create ${created.length} categories · skip ${skipped} existing${created.length?' → '+created.slice(0,5).join(', '):''}${created.length>5?' …':''}`:'Choose a destination to see the new category paths.';
        controls(true);$('copy-confirm').disabled||=!targets.length;
    }
    $('copy').onclick=()=>{$('copy-source').textContent='From '+$('path').value.trim();$('copy-error').textContent='';$('copy-parent').value='';$('copy-mode').value=copyPaths().some(path=>path.toLowerCase().startsWith($('path').value.trim().toLowerCase()+'/'))?'children':'category';copyPreview();$('copy-dialog').showModal();$('copy-parent').focus();};
    $('copy-close').onclick=()=>$('copy-dialog').close();$('copy-dialog').onclose=()=>copyPicker.close();
    $('copy-parent').oninput=copyPreview;$('copy-mode').onchange=copyPreview;
    $('copy-confirm').onclick=()=>void perform(async()=>{
        $('copy-error').textContent='';
        try{
            const result=await request('duplicate',{source_path:$('path').value.trim(),target_parent:$('copy-parent').value.trim(),mode:$('copy-mode').value,category_paths:copyPaths(),rule:readRule(),enabled:$('enabled').checked,inherit:$('inherit').checked});
            rulesVersion++;data.categories.push(...result.created);suggestions.clear();$('copy-dialog').close();render();message(`Created ${result.created.length} categories · skipped ${result.skipped.length} existing. Originals and current drafts are kept.`);
        }catch(error){$('copy-error').textContent=error.message;}
    });
    $('save').onclick=()=>void perform(async()=>{
        const rule=readRule();
        const result=await request('save',{id:edited?.id,revision:edited?.revision,scope:edited?.scope,path:$('path').value.trim(),enabled:$('enabled').checked,inherit:$('inherit').checked,rule});
        rulesVersion++;
        if(result.scope==='library')data.shared_rule=result;
        else {const index=data.categories.findIndex(category=>category.id===result.id),oldPath=edited?.path;if(index<0)data.categories.push(result);else data.categories[index]=result;
            if(oldPath&&oldPath!==result.path){for(const entry of data.entries){entry.categories=entry.categories.map(path=>path===oldPath?result.path:path);if(entry.memberships)entry.memberships=[...new Set([...entry.memberships,...entry.categories])];}countCategories();}}
        drafts.delete(currentKey);dirty=false;suggestions.clear();edit(result);message('Rules saved. Preview matches before applying.');
    });
    $('delete').onclick=()=>$('delete-panel').hidden=false;$('delete-cancel').onclick=()=>$('delete-panel').hidden=true;$('delete-confirm').onclick=()=>void perform(async()=>{await request('delete',{id:edited.id,revision:edited.revision});drafts.delete(currentKey);dirty=false;edit(edited?.path?{path:edited.path}:null);suggestions.clear();await refresh();await changed();message('Category rule and label assignments removed. Physical folders remain in the list.');});
    $('import').onclick=()=>void perform(async()=>{
        rememberDraft();const keepDraft=dirty,exclude_paths=[...new Set([...drafts.values()].flatMap(draft=>[draft.edited?.path,draft.values.path.trim()]).filter(Boolean))];
        const result=await request('learn',{...(keepDraft?{exclude_id:edited?.id,exclude_path:$('path').value.trim()}:{}),exclude_paths});
        await refresh();if(edited&&!keepDraft)edit(data.categories.find(category=>category.id===edited.id&&category.id)||data.categories.find(category=>category.path===edited.path)||edited);
        suggestions.clear();render();
        message(`Added ${result.created} categories; associated dominant tags with ${result.learned} empty rules. `+(drafts.size?'Your unsaved changes are kept; categories with drafts were skipped.':'Review the rules, then preview clip matches.'));
    });
    root.addEventListener('click',event=>{if(!$('review-tools').contains(event.target))$('review-tools').open=false;});
    $('review-tools').addEventListener('keydown',event=>{if(event.key==='Escape'){$('review-tools').open=false;$('review-tools').querySelector('summary').focus();event.stopPropagation();}});
    $('refresh').onclick=()=>void perform(refresh);
    async function previewMatches(clip_ids){
        const version=rulesVersion,result=await request('preview',{clip_ids});if(!active||version!==rulesVersion)return;suggestions.clear();choices.clear();for(const row of result.items)suggestions.set(row.clip,row);render();
        message(`${result.items.filter(row=>row.matches.length).length} clips match saved rules. `+(drafts.size?'Unsaved drafts are not included. ':'')+'One best match is selected per clip; close matches need your choice.');
    }
    $('preview').onclick=()=>void perform(async()=>{
        const rows=scope(),ids=rows.map(entry=>entry.clip);
        if(rows.some(entry=>entry.civitai_tag_id&&!entry.tag_scores_cached)){
            data.tag_job=(await request('tag_scores',{clip_ids:ids,site:$('tag-site').value})).tag_job;
            if(['running','stopping'].includes(data.tag_job.stage)){pendingPreview=ids;message('Caching missing Civitai tag scores. The preview will appear when this batch finishes.');render();return;}
        }
        await previewMatches(ids);
    });
    $('tag-cache').onclick=()=>void perform(async()=>{data.tag_job=(await request('tag_scores',{clip_ids:scope().map(entry=>entry.clip),site:$('tag-site').value})).tag_job;render();});
    $('tag-stop').onclick=()=>void perform(async()=>{pendingPreview=null;data.tag_job=(await request('tag_stop')).tag_job;render();});
    $('apply').onclick=()=>void perform(async()=>{const result=await request('apply',{items:selectedMatches()});suggestions.clear();await refresh();await changed();message(`Applied labels to ${result.applied.length} clips.`+(result.conflicts.length?` ${result.conflicts.length} changed since preview; preview them again.`:''),!!result.conflicts.length);});
    for(const [id,remove] of [['assign',false],['unassign',true]])$(id).onclick=()=>void perform(async()=>{const result=await request('assign',{clip_ids:scope().map(e=>e.clip),category:$('manual-category').value,remove});suggestions.clear();await refresh();await changed();message(`${remove?'Removed':'Assigned'} category label for ${result.updated} clips.`);});
    $('extract').onclick=()=>void perform(async()=>{const result=await request('transcribe',{clip_ids:scope().map(e=>e.clip),refresh_settings:$('refresh-settings').checked,translation:{enabled:$('auto-translate').checked,language:$('translation-language').value},settings:{speech_model:$('speech-model').value,speech_device:$('speech-device').value,speech_batch_size:Number($('speech-batch').value),speech_language:$('language').value.trim().toLowerCase(),speech_detection:$('detection').value}});data.job=result.job;settingsDirty=false;render();message(result.job.progress);});
    for(const [id,action] of [['stop','stop'],['resume','retry']])$(id).onclick=()=>void perform(async()=>{data.job=(await request(action)).job;render();});
    window.addEventListener('pagehide',persistDrafts);
    const audit=categoryAudit($('visual-review'),{folder,scope,categories,changed:async()=>{suggestions.clear();await refresh();await changed();}});
    controls();
    return {async activate(){active=true;audit.activate();try{await refresh();if(!timer)timer=setInterval(()=>{if(active&&!busy)void refresh(false).catch(e=>message(e.message,true));},4000);}catch(error){message(error.message,true);}},deactivate(){audit.deactivate();if($('copy-dialog').open)$('copy-dialog').close();for(const {tr} of rowCache.values())tr.stopPreview();active=false;pendingPreview=null;rememberDraft();persistDrafts();closeTagSearch();clearInterval(timer);timer=null;if($('transcript').open)$('transcript').close();}};
}
