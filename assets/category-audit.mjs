import {categoryPicker} from './folder-categories.mjs?v=visual-corrections-1';

export function categoryAudit(root,{folder,scope,categories,changed}){
    root.innerHTML=`<details class="ca-panel"><summary>Visual sorting review <span class="hint">· resolve ties, audit assignments, discover categories</span></summary>
    <div class="ca-toolbar"><label>Review<select data-ca="mode"><option value="ties">Competing matches</option><option value="audit">All assignments</option></select></label><label>Clips<select data-ca="scope"><option value="all">Whole library · includes sorted</option><option value="scope">Current clip scope</option></select></label><label title="Skip completed visual reviews even if categories, tags, rules or the model setting changed."><input data-ca="unreviewed" type="checkbox" checked> Only clips not visually reviewed</label><span data-ca="unreviewed-status" class="hint" hidden>Restart ComfyUI to enable this filter.</span><button data-ca="start" class="primary">Start visual review</button><button data-ca="refine">Recheck unresolved &amp; parent choices</button><button data-ca="stop" hidden>Stop</button><button data-ca="resume" hidden>Resume unfinished</button><details class="ca-options"><summary>Options</summary><div>
    <label><input data-ca="corrections" type="checkbox" checked> Visual evidence overrides tags</label><label>Minimum confidence %<input data-ca="confidence" type="number" min="50" max="100" value="80"></label><label><input data-ca="discover" type="checkbox"> Discover new subcategories</label><label>Under category<span class="category-picker"><input id="ca-discovery-parent" data-ca="parent" placeholder="Choose an existing category" autocomplete="off"></span></label><label>Minimum distinct clips<input data-ca="minimum" type="number" min="5" max="20" value="5"></label><label><input data-ca="auto" type="checkbox"> Auto-create categories that pass every check</label><label><input data-ca="force" type="checkbox"> Recheck unchanged clips</label>
    <p class="hint">Choose where new subcategories will go. The parent folder does not need its own rule; enabled parent and library rules still apply. Discovery requires completed speech extraction (including no audio), at least 90% visual agreement, and no duplicate rule. Copies and near-identical frame samples count once. Options are remembered when you start.</p></div></details></div>
    <p class="hint">Uses the saved Foley vision model and fallback. Required words, speech exclusions and length limits still apply. A clear visual match can override missing or conflicting tags. Optional tag edits are shown before applying; six sampled frames help find the most specific category. Reviews are saved. Only clips not visually reviewed is on by default; sorted clips without a visual review are still included. Each batch keeps the model loaded. Manual and Foley labels are preserved.</p>
    <p data-ca="progress" role="status"></p><p data-ca="message" role="status"></p>
    <div class="ca-toolbar"><label>Show<select data-ca="filter"><option value="changes">Changes &amp; unresolved</option><option value="unresolved">Unresolved &amp; needs review</option><option value="parents">Parent choices</option><option value="all">All reviews</option></select></label><button data-ca="select">Select eligible changes</button><button data-ca="apply" disabled>Apply selected</button><span data-ca="count" class="hint"></span><button data-ca="prev">Previous</button><button data-ca="next">Next</button></div>
    <div data-ca="results" class="ca-results"></div><div data-ca="proposals" class="ca-proposals"></div><details><summary>Change history &amp; undo</summary><div data-ca="history"></div></details></details>`;
    const $=name=>root.querySelector(`[data-ca="${name}"]`),panel=root.firstElementChild,selected=new Set(),rows=new Map();
    let supportsUnreviewed=false,active=false,timer=null,busy=false,loading=false,initialized=false,job={stage:'idle',items:[],proposals:[]},page=0,history=[],proposalSignature='',historySignature='';
    const parentPaths=()=>categories().filter(c=>!c.draftKey).map(c=>c.path).filter(Boolean);
    const picker=categoryPicker($('parent'),parentPaths,{allowNew:false});
    const msg=(text,error=false)=>{$('message').textContent=text;$('message').classList.toggle('error',error);};
    const running=()=>['queued','running','stopping'].includes(job.stage);
    async function request(action,body={}){
        const response=await fetch(new URL(`../categories/${folder}/audit_${action}`,location.href),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal:AbortSignal.timeout(120000)});
        if(!response.ok)throw Error(await response.text());return response.json();
    }
    function eligible(item){return item.state==='done'&&item.review?.actionable&&item.change&&!item.applied;}
    const needsRefine=item=>!item.applied&&(item.state!=='done'||!item.review?.actionable||item.parent_only);
    const rejected=item=>!!item.review?.validation_error||item.review?.reason?.startsWith('The model did not choose an eligible category after retry.');
    const reviewOptions=()=>({tag_corrections:$('corrections').checked,confidence:Number($('confidence').value)/100});
    function make(tag,text,className){const el=document.createElement(tag);if(text!==undefined)el.textContent=text;if(className)el.className=className;return el;}
    function player(clip,name){
        const box=make('div',undefined,'ca-media'),button=make('button');button.title=name;
        const image=make('img');image.loading='lazy';image.alt='';image.src=new URL(`../civitai/${folder}/thumbnail/${clip}`,location.href).href;image.onerror=()=>{image.hidden=true;};
        button.append(image,make('span','▶ Watch clip'));
        button.onclick=()=>{
            for(const video of root.querySelectorAll('video'))video.pause();
            const video=make('video');video.controls=true;video.preload='metadata';video.src=new URL(`../civitai/${folder}/local/${clip}`,location.href).href;
            box.replaceChildren(video);void video.play().catch(()=>{});
        };box.append(button);return box;
    }
    function controls(){
        $('refine').disabled=busy||running()||!job.items.some(needsRefine);
        for(const row of rows.values()){row.input.disabled=busy||running();row.save.disabled=busy||running()||!parentPaths().includes(row.input.value);row.picker.refresh();if(row.retry)row.retry.disabled=busy||running();}
        const needsUpdate=$('unreviewed').checked&&!supportsUnreviewed;$('unreviewed-status').hidden=!needsUpdate;
        $('start').disabled=busy||running()||needsUpdate;$('stop').hidden=!running();$('stop').disabled=busy||job.stage==='stopping';
        const errors=job.stage==='complete'&&job.items.some(i=>i.state==='error');
        $('resume').hidden=!['stopped','error'].includes(job.stage)&&!errors;$('resume').disabled=busy;$('resume').textContent=errors?'Retry errors':'Resume unfinished';
        $('apply').disabled=busy||running()||!job.items.some(i=>selected.has(i.clip)&&eligible(i));
        $('select').disabled=busy||running()||!job.items.some(eligible);
        $('force').disabled=$('unreviewed').checked;if($('unreviewed').checked)$('force').checked=false;
        $('parent').disabled=!$('discover').checked;$('minimum').disabled=!$('discover').checked;$('auto').disabled=!$('discover').checked;
        for(const button of $('proposals').querySelectorAll('button[data-create]'))button.disabled=busy||running()||button.dataset.created==='true';
        for(const button of $('history').querySelectorAll('button'))button.disabled=busy||running();
    }
    function render(){
        $('progress').textContent=[job.progress,job.total?`${job.done||0} / ${job.total} · ${job.cached||0} reused`:'',job.skipped_reviewed?`${job.skipped_reviewed} already visually reviewed · skipped`:''].filter(Boolean).join(' · ');
        const filter=$('filter').value;
        const filtered=job.items.filter(i=>i.state!=='pending'&&(filter==='all'||filter==='parents'&&i.parent_only||filter==='unresolved'&&!i.review?.actionable||filter==='changes'&&(i.change||i.parent_only||!i.review?.actionable||i.state==='error')));
        page=Math.min(page,Math.max(0,Math.ceil(filtered.length/12)-1));const visible=filtered.slice(page*12,(page+1)*12),shown=new Set(visible.map(i=>i.clip));
        for(const [id,row] of rows)if(!shown.has(id)){for(const video of row.el.querySelectorAll('video'))video.pause();row.picker.destroy();row.el.remove();rows.delete(id);}
        for(const item of visible){
            const signature=JSON.stringify(item);let row=rows.get(item.clip);
            if(row?.signature!==signature){
                if(row){for(const video of row.el.querySelectorAll('video'))video.pause();row.picker.destroy();row.el.remove();}
                const el=make('article',undefined,'ca-result'),check=make('input');check.type='checkbox';check.checked=selected.has(item.clip);check.disabled=!eligible(item);check.setAttribute('aria-label','Select '+item.name);
                check.onchange=()=>{check.checked?selected.add(item.clip):selected.delete(item.clip);controls();};
                const clip=make('div');clip.append(make('strong',item.name.split('/').at(-1)),player(item.clip,item.name));
                const detail=make('div');detail.append(make('div',(item.current||[]).join(', ')||'No category','hint'));
                detail.append(make('strong',item.manual_path?`Assigned manually → ${item.manual_path}`:item.applied?`Applied → ${item.proposed}`:item.proposed?`→ ${item.proposed}${item.parent_only?' · parent only':!item.review?.actionable?' · needs review':item.change?'':' · keep'}`:rejected(item)?'Needs correction':'Unresolved'));
                if(rejected(item))detail.append(make('p',item.review.validation_error||'The previous review failed validation. Retry to see the specific conflict.','error'));
                detail.append(make('p',item.error||item.review?.reason||''));
                if(item.review?.visual_override)detail.append(make('p','Visual match overrides tag metadata','hint'));
                if(item.review){const assessment=rejected(item)&&!item.review.validation_version?'Original confidence unavailable for this older rejected result':`${Math.round(item.review.confidence*100)}% model confidence${item.review.clear?'':' · unclear frames'}`;detail.append(make('span',assessment,'hint'));
                    const evidence=make('details');evidence.append(make('summary','Observed evidence'),make('p',item.review.observation),make('p',(item.review.supported_tags||[]).join(', ')));for(const conflict of item.review.overridden_tag_rules||[])evidence.append(make('p',conflict));detail.append(evidence);}
                if(item.review?.tag_changes?.length){
                    const edits=make('div',undefined,'ca-tag-changes');edits.append(make('strong','Proposed tag corrections'));
                    for(const edit of item.review.tag_changes)edits.append(make('p',`${edit.action==='add'?'+':'−'} ${edit.tag} · ${edit.reason}`));
                    detail.append(edits);
                }
                const correction=make('div',undefined,'ca-toolbar'),label=make('label','Correct category'),wrapper=make('span',undefined,'category-picker'),input=make('input'),save=make('button','Set category');
                input.id='ca-correct-'+item.clip;input.value=item.manual_path||item.proposed||item.review?.suggested_category||'';input.placeholder='Choose or search a category';input.autocomplete='off';
                wrapper.append(input);label.append(wrapper);correction.append(label,save);detail.append(correction);
                const rowPicker=categoryPicker(input,parentPaths,{allowNew:false});input.addEventListener('input',controls);
                save.title='Replace this clip’s category labels with your choice. Does not change tags or physical folders. Undo is available.';
                save.onclick=()=>perform(async()=>{const result=await request('assign',{job:job.id,clip:item.clip,path:input.value});selected.delete(item.clip);await changed();await refresh();msg(`Assigned to ${result.assigned}. You can undo this in change history.`);});
                let retry=null;
                if(rejected(item)&&!item.applied){retry=make('button','Retry correction');retry.onclick=()=>perform(async()=>{
                    job=(await request('refine',{clip_ids:[item.clip],settings:reviewOptions()})).job;
                    selected.delete(item.clip);render();msg('This clip is queued again. Other reviews are kept.');
                });correction.append(retry);}
                el.append(check,clip,detail);row={el,signature,input,save,retry,picker:rowPicker};rows.set(item.clip,row);
            }
            const at=$('results').children[visible.indexOf(item)];if(at!==row.el)$('results').insertBefore(row.el,at||null);
            row.el.querySelector('input').checked=selected.has(item.clip);
        }
        $('count').textContent=filtered.length?`${page*12+1}–${Math.min(filtered.length,(page+1)*12)} / ${filtered.length}`:'No reviews to display';
        $('prev').disabled=page===0;$('next').disabled=(page+1)*12>=filtered.length;
        const ps=JSON.stringify(job.proposals||[]);
        if(ps!==proposalSignature){proposalSignature=ps;$('proposals').replaceChildren();
            if(job.settings?.discover)$('proposals').append(make('h3','New category proposals'));
            if(job.settings?.discover&&!job.proposals?.length&&job.stage==='complete')$('proposals').append(make('p','No new category met the repeated-evidence requirements.','hint'));
            for(const proposal of job.proposals||[]){
                const card=make('article',undefined,'ca-proposal');card.append(make('h4',proposal.path||'Invalid proposal'),make('p',proposal.reason));
                card.append(make('p',`${proposal.matches.length} rule matches · ${proposal.distinct.length} distinct videos · ${Object.values(proposal.verified).filter(v=>v.matches&&v.confidence>=.9).length} visually verified`,'hint'));
                const rule=make('details');rule.append(make('summary','Rule, examples & overlaps'));
                const fields={tags_any:'Any tag',tags_all:'All tags',tags_none:'Exclude tags',speech_any:'Any phrase',speech_all:'All phrases',speech_none:'Exclude phrases'};
                for(const [key,label] of Object.entries(fields))if(proposal.rule[key]?.length)rule.append(make('p',`${label}: ${proposal.rule[key].join(', ')}`));
                for(const [key,label] of [['min_duration','Minimum seconds'],['max_duration','Maximum seconds']])if(proposal.rule[key]!=null)rule.append(make('p',`${label}: ${proposal.rule[key]}`));
                rule.append(make('p','Parent and library requirements also apply.','hint'));
                for(const clip of proposal.matches){const ex=make('div',undefined,'ca-example');ex.append(make('span',job.items.find(i=>i.clip===clip)?.name||clip),player(clip,clip));rule.append(ex);}
                if(proposal.overlaps.length)rule.append(make('p','Overlap: '+proposal.overlaps.map(o=>`${o.path} (${o.clips}/${o.total})`).join(', ')));
                card.append(rule);
                if(proposal.issues.length)card.append(make('p',proposal.issues.join(' '),'error'));
                if(proposal.auto_error)card.append(make('p',proposal.auto_error,'error'));
                if(proposal.ready){const button=make('button',proposal.created?'Category created':'Create category & assign verified clips');button.dataset.create=proposal.id;button.dataset.created=String(!!proposal.created);button.onclick=()=>perform(async()=>{const result=await request('create',{job:job.id,proposal:proposal.id});await changed();await refresh();msg(`Created ${result.created.path}; assigned ${result.assigned} clips.`);});card.append(button);}
                $('proposals').append(card);
            }
        }
        const hs=JSON.stringify(history);
        if(hs!==historySignature){historySignature=hs;$('history').replaceChildren(...history.map(log=>{const line=make('div',undefined,'ca-toolbar');line.append(make('span',`${new Date(log.created_at*1000).toLocaleString()} · ${log.path||'Assignment review'} · ${log.count} clips${log.undone?' · undone':''}`));if(!log.undone){const button=make('button','Undo');button.onclick=()=>perform(async()=>{await request('undo',{history:log.id});await changed();await refresh();msg('Changes undone.');});line.append(button);}return line;}));}
        controls();
    }
    async function refresh(){
        if(loading)return;loading=true;
        try{const result=await request('status');if(!active)return;job=result.job;history=result.history;supportsUnreviewed=result.capabilities?.unreviewed_filter===true;
            if(!initialized){const s=result.settings;$('unreviewed').checked=s.only_unreviewed!==false;$('mode').value=s.mode;$('discover').checked=s.discover;$('parent').value=s.parent;$('minimum').value=s.minimum;$('auto').checked=s.auto_create;$('corrections').checked=s.tag_corrections!==false;$('confidence').value=Math.round((s.confidence??.8)*100);initialized=true;}
            render();
        }finally{loading=false;}
    }
    async function perform(action){if(busy)return;busy=true;controls();try{await action();}catch(error){msg(error.message,true);}finally{busy=false;controls();}}
    $('start').onclick=()=>perform(async()=>{
        const options={...reviewOptions(),only_unreviewed:$('unreviewed').checked,mode:$('mode').value,discover:$('discover').checked,parent:$('parent').value.trim(),minimum:Number($('minimum').value),auto_create:$('discover').checked&&$('auto').checked};
        if(options.discover){
            const parent=parentPaths().find(path=>path.toLocaleLowerCase()===options.parent.toLocaleLowerCase());
            if(!parent){root.querySelector('.ca-options').open=true;$('parent').focus();throw Error('Choose where new subcategories should go in Under category. The parent does not need its own rule.');}
            options.parent=parent;
        }
        const body={settings:options,force:!options.only_unreviewed&&$('force').checked};if($('scope').value==='scope')body.clip_ids=scope().map(e=>e.clip);
        job=(await request('start',body)).job;selected.clear();page=0;render();msg('');
    });
    $('refine').onclick=()=>perform(async()=>{job=(await request('refine',{settings:reviewOptions()})).job;selected.clear();page=0;render();msg('Only unresolved, uncertain and parent choices are queued again. Other reviews are kept.');});
    for(const [id,action] of [['stop','stop'],['resume','retry']])$(id).onclick=()=>perform(async()=>{job=(await request(action)).job;render();});
    $('select').onclick=()=>{const items=job.items.filter(i=>eligible(i)&&!i.parent_only),all=items.every(i=>selected.has(i.clip));for(const item of items)all?selected.delete(item.clip):selected.add(item.clip);render();};
    $('apply').onclick=()=>perform(async()=>{const result=await request('apply',{job:job.id,clips:job.items.filter(i=>selected.has(i.clip)&&eligible(i)).map(i=>i.clip)});selected.clear();await changed();await refresh();msg(`Applied ${result.applied.length} changes.${result.conflicts.length?` ${result.conflicts.length} changed since review; review them again.`:''}`,!!result.conflicts.length);});
    $('filter').onchange=()=>{page=0;render();};$('prev').onclick=()=>{page--;render();};$('next').onclick=()=>{page++;render();};$('discover').onchange=controls;$('unreviewed').onchange=controls;
    panel.ontoggle=()=>{if(panel.open&&active)void refresh().catch(e=>msg(e.message,true));};
    return {activate(){active=true;if(panel.open)void refresh().catch(e=>msg(e.message,true));if(!timer)timer=setInterval(()=>{if(active&&panel.open&&!busy)void refresh().catch(e=>msg(e.message,true));},4000);},deactivate(){active=false;picker.close();for(const row of rows.values())row.picker.close();clearInterval(timer);timer=null;for(const v of root.querySelectorAll('video'))v.pause();}};
}
