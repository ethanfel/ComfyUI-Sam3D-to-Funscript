export function seriesBuilder(root,{folder,openClip=async()=>{},openBrowser=()=>{}}){
    root.innerHTML=`<div class="sb-heading"><div><h2>Series builder</h2><p class="hint">Group clips from the same author by matching people and surroundings, then order them by category.</p></div><button id="sb-refresh">Refresh library</button></div>
    <p id="sb-message" role="status"></p><div class="sb-layout"><section class="sb-sequence"><div class="sb-heading"><h3>Category order within a series</h3><button id="sb-save">Save order</button></div>
    <p class="hint"><strong>1 = first, 2 = next, 3 = after that.</strong> Give categories the same number for equal priority. Leave blank to skip a category. Choose at least one category to enable matching.</p>
    <input id="sb-category-search" type="search" placeholder="Find a category" aria-label="Find a sequence category"><div id="sb-stages"></div><div id="sb-order" aria-label="Sequence preview"></div><p id="sb-dirty" class="hint"></p></section>
    <div class="sb-main"><section><div class="sb-heading"><h3>Automatic series</h3><button id="sb-download">Open Civitai queue</button></div>
    <div class="controls"><label>Author<select id="sb-author"><option value="">All authors · kept separate</option></select></label><label>Minimum similarity<input id="sb-threshold" type="number" min="50" max="100" step="1" value="85">%</label><label><input id="sb-auto" type="checkbox" checked> Save matching series automatically</label></div>
    <p id="sb-counts" class="hint"></p><p class="hint">Uses 3 sampled frames per clip and your saved Foley vision model / local fallback. Both people and setting must match. Similarity is a model estimate; review the resulting series.</p>
    <div class="controls"><button id="sb-start" class="primary">Build series automatically</button><button id="sb-stop" hidden>Stop</button><button id="sb-retry" hidden>Resume unfinished</button><button id="sb-authors">Fetch missing author metadata</button></div>
    <p id="sb-progress" role="status" class="hint"></p><progress id="sb-meter" max="1" value="0" hidden></progress><details id="sb-errors" hidden><summary>Items needing attention</summary><div></div></details>
    <p class="hint">Only downloaded, unassigned clips in the chosen categories are compared. Download the waiting queue first if needed. Existing series labels are kept. Saved comparisons are reused when clips and model settings are unchanged.</p></section>
    <section><h3>Matched groups</h3><div id="sb-results"></div></section><section><div class="sb-heading"><h3>Saved series</h3><input id="sb-series-search" type="search" placeholder="Find a series" aria-label="Find a saved series"></div><div id="sb-saved"></div></section></div></div>`;
    const $=id=>root.querySelector('#sb-'+id),key='s3f-series-draft:'+folder;
    let data=null,active=false,busy=false,timer=null,dirty=false,stages=new Map(),signature='',savedSignature='',metadataSignature='',epoch=0,refreshNumber=0;
    const running=()=>['queued','running','stopping'].includes(data?.job.stage);
    const metadataRunning=()=>data?.metadata_job?.kind==='metadata'&&['running','stopping'].includes(data.metadata_job.stage);
    const text=(tag,value,className='')=>{const node=document.createElement(tag);node.textContent=value;if(className)node.className=className;return node;};
    async function request(action,body={},area='series'){
        const response=await fetch(new URL(`../${area}/${folder}/${action}`,location.href),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
        if(!response.ok)throw Error(await response.text());return response.json();
    }
    function message(value,error=false){$('message').textContent=value;$('message').classList.toggle('error',error);}
    function metadataStatus(){
        const job=data?.metadata_job;if(job?.kind!=='metadata'||job.stage==='idle')return;
        const value=JSON.stringify(job);if(value===metadataSignature)return;metadataSignature=value;
        const errors=job.errors?.length||0,checked=`${job.completed||0}/${job.total||0} checked`;
        const state={running:'Refreshing author metadata',stopping:'Stopping author refresh',complete:'Author metadata refresh finished',error:'Author metadata refresh failed',stopped:'Author metadata refresh stopped',interrupted:'Author metadata refresh interrupted'}[job.stage]||job.stage;
        message(`${state} · ${checked}`+(errors?` · ${errors} need attention. See details below.`:''),!!errors||['error','interrupted'].includes(job.stage));
    }
    function options(){return {stages:[...stages].filter(([,position])=>position!=='').map(([category,position])=>({category,position:Number(position)})),threshold:Number($('threshold').value)/100,auto_create:$('auto').checked};}
    function changed(){dirty=true;try{sessionStorage.setItem(key,JSON.stringify(options()));}catch{}order();controls();}
    function clean(){dirty=false;try{sessionStorage.removeItem(key);}catch{}}
    function loadOptions(value){stages=new Map(value.stages.map(row=>[row.category,String(row.position)]));$('threshold').value=Math.round(value.threshold*100);$('auto').checked=value.auto_create;}
    function stageList(){
        const query=$('category-search').value.toLocaleLowerCase(),paths=[...new Set([...(data?.categories||[]),...stages.keys()])].sort((a,b)=>a.localeCompare(b));
        $('stages').replaceChildren(...paths.filter(path=>path.toLocaleLowerCase().includes(query)).map(path=>{
            const label=document.createElement('label'),input=document.createElement('input');input.type='number';input.min='1';input.max='999';input.step='1';input.placeholder='Skip';input.value=stages.get(path)||'';input.setAttribute('aria-label','Order for '+path);input.disabled=busy||running();
            input.oninput=()=>{stages.set(path,input.value);changed();};label.append(input,text('span',path));return label;
        }));
        if(!paths.length)$('stages').append(text('p','Categories will appear after clips have a folder or category label.','hint'));
    }
    function order(){
        const groups=new Map();for(const row of options().stages.sort((a,b)=>a.position-b.position)){if(!groups.has(row.position))groups.set(row.position,[]);groups.get(row.position).push(row.category);}
        $('order').replaceChildren(...[...groups].map(([number,paths])=>text('span',`${number} · ${paths.join(' / ')}`,'sb-stage')));
        $('dirty').textContent=dirty?'Unsaved changes · starting a search also saves these settings.':options().stages.length?'Order saved for this library.':'No categories selected yet.';
    }
    function controls(){
        const locked=busy||running();for(const id of ['start','save','author','threshold','auto'])$(id).disabled=locked||!data;
        $('start').disabled||=!options().stages.length;$('save').disabled||=!dirty;
        $('start').textContent=$('auto').checked?'Build series automatically':'Find matching series';
        $('refresh').disabled=busy;$('authors').disabled=busy||metadataRunning();$('authors').textContent=metadataRunning()?'Refreshing authors…':'Fetch missing author metadata';$('stop').hidden=!running();$('stop').disabled=busy;
        $('retry').hidden=!['stopped','interrupted','error','complete_with_errors'].includes(data?.job.stage);$('retry').disabled=busy;
        for(const input of $('stages').querySelectorAll('input'))input.disabled=locked;
        for(const button of $('results').querySelectorAll('button[data-create]'))button.disabled=locked;
        for(const control of $('saved').querySelectorAll('[data-edit]'))control.disabled=locked;
        const entries=data?.entries||[],author=$('author').value,eligible=entries.filter(e=>!e.ignored&&!e.series&&e.author&&(!author||e.author===author)&&options().stages.some(row=>e.categories.includes(row.category)));
        const counts=new Map();for(const item of eligible)counts.set(item.author.toLowerCase(),(counts.get(item.author.toLowerCase())||0)+1);
        const pairs=[...counts.values()].reduce((sum,count)=>sum+count*(count-1)/2,0);
        const missing=entries.filter(e=>!e.author&&!e.ignored).length,hasStages=!!options().stages.length;
        $('counts').textContent=hasStages?`${eligible.length} eligible clips · ${pairs} same-author comparisons · ${missing} missing author metadata`+(pairs?'':' · Need at least two eligible clips from the same author.'):`Choose category order numbers to enable matching · ${entries.length} downloaded clips · ${missing} missing author metadata`;
        $('start').disabled||=!pairs;$('start').title=!hasStages?'Choose category order numbers first.':!pairs?'Need at least two downloaded, unassigned clips from the same author in the selected categories.':'';
    }
    function clipCard(item,number){
        const card=document.createElement('div');card.className='sb-clip';const image=document.createElement('img');image.loading='lazy';image.alt='';image.src=new URL(`../civitai/${folder}/thumbnail/${item.clip}`,location.href).href;
        const button=text('button',`${number}. ${item.name}`);button.className='sb-clip-link';button.onclick=()=>void openClip(item.clip).catch(error=>message(error.message,true));
        const info=document.createElement('div');info.append(button);if(item.stage)info.append(text('small',`Order ${item.stage.position} · ${item.stage.category}`));card.append(image,info);return card;
    }
    function results(){
        const value=JSON.stringify(data?.job.groups||[]);if(value!==signature){signature=value;$('results').replaceChildren();
            for(const group of data?.job.groups||[]){const panel=document.createElement('article');panel.className='sb-group';panel.append(text('h4',group.saved_name||group.author+' · matched group'),text('p',`${Math.round(group.score*100)}% visual similarity · ${group.reason}`,'hint'));
                for(const [index,item] of group.items.entries())panel.append(clipCard(item,index+1));
                if(group.saved_name)panel.append(text('p','Created · current membership is shown under Saved series','hint'));else{const create=text('button','Create this series');create.dataset.create='';create.onclick=()=>void perform(async()=>{const result=await request('create',{job:data.job.id,groups:[group.id]});message(result.created.join(', ')+' saved.');await refresh();});panel.append(create);}
                $('results').append(panel);
            }
            if(!data?.job.groups?.length)$('results').append(text('p','Run a search to find groups with consistent people and settings.','hint'));
        }
        const job=data?.job||{};$('progress').textContent=(job.progress||'')+(job.total?` · ${job.done||0}/${job.total} checked · ${job.cached||0} reused`:'');
        $('meter').hidden=!job.total;$('meter').max=job.total||1;$('meter').value=job.done||0;
        const authorErrors=data?.metadata_job?.kind==='metadata'?data.metadata_job.errors||[]:[];
        $('errors').hidden=!job.errors?.length&&!authorErrors.length;$('errors').lastElementChild.replaceChildren(...authorErrors.map(error=>text('p',`Author metadata · Civitai ${error.id}: ${error.error}`)),...(job.errors||[]).map(error=>text('p',error.pair.join(' / ')+': '+error.error)));
    }
    function saved(){
        const query=$('series-search').value.toLocaleLowerCase(),value=JSON.stringify([data?.series,query]);if(value===savedSignature)return;savedSignature=value;
        const grouped=new Map();for(const [id,label] of Object.entries(data?.series||{})){if(!label.name.toLocaleLowerCase().includes(query))continue;if(!grouped.has(label.name))grouped.set(label.name,[]);grouped.get(label.name).push({id,...label});}
        const byId=new Map((data?.entries||[]).map(row=>[row.id,row]));$('saved').replaceChildren();
        for(const [name,items] of [...grouped].sort(([a],[b])=>a.localeCompare(b))){const detail=document.createElement('details');detail.append(text('summary',`${name} · ${items.length} clips`));
            for(const label of items.sort((a,b)=>a.number-b.number)){const item=byId.get(label.id),card=item?clipCard(item,label.number):text('div',`${label.number}. Civitai ${label.id} · not downloaded`);card.classList.add('sb-clip');const actions=document.createElement('div');actions.className='sb-clip-actions';
                const position=document.createElement('input');position.type='number';position.min='1';position.step='1';position.value=label.number;position.dataset.edit='';position.setAttribute('aria-label','Clip number for '+label.id);
                const move=text('button','Move'),remove=text('button','Remove from series');move.dataset.edit=remove.dataset.edit='';
                move.onclick=()=>void perform(async()=>{await request('series',{id:label.id,enabled:true,name,number:Number(position.value)},'civitai');await refresh();});
                remove.onclick=()=>void perform(async()=>{await request('series',{id:label.id,enabled:false},'civitai');await refresh();});actions.append(position,move,remove);card.append(actions);detail.append(card);
            }$('saved').append(detail);
        }
        if(!grouped.size)$('saved').append(text('p','No saved series match this view.','hint'));
    }
    async function refresh(){
        const number=++refreshNumber,version=epoch,next=await request('status');if(number!==refreshNumber||version!==epoch)return;data=next;const author=$('author').value;$('author').replaceChildren(new Option('All authors · kept separate',''),...data.authors.map(name=>new Option(name,name)));$('author').value=author;
        if(!dirty)loadOptions(data.settings);stageList();order();metadataStatus();results();saved();controls();
    }
    async function perform(action){if(busy)return;++epoch;busy=true;controls();try{await action();}catch(error){message(error.message,true);}finally{busy=false;controls();}}
    function poll(){clearTimeout(timer);if(!active)return;timer=setTimeout(async()=>{try{if(!busy&&(running()||metadataRunning())){const version=epoch,wasRunning=running(),wasFetching=metadataRunning(),result=await request('progress');if(version!==epoch||busy)return;data.job=result.job;data.metadata_job=result.metadata_job;metadataStatus();results();controls();if((wasRunning&&!running())||(wasFetching&&!metadataRunning()))await refresh();}}catch(error){message(error.message,true);}finally{poll();}},3000);}
    $('category-search').oninput=stageList;$('series-search').oninput=saved;$('author').onchange=controls;$('threshold').oninput=$('auto').oninput=changed;
    $('refresh').onclick=()=>void perform(refresh);$('download').onclick=openBrowser;
    $('save').onclick=()=>void perform(async()=>{await request('settings',options());clean();await refresh();message('Category order saved.');});
    $('start').onclick=()=>void perform(async()=>{const result=await request('start',{settings:options(),author:$('author').value});clean();data.job=result.job;results();order();message(result.job.progress);});
    $('stop').onclick=()=>void perform(async()=>{data.job=(await request('stop')).job;results();});
    $('retry').onclick=()=>void perform(async()=>{data.job=(await request('retry')).job;results();});
    $('authors').onclick=()=>void perform(async()=>{data.metadata_job=await request('authors');metadataSignature='';metadataStatus();results();if(!metadataRunning())await refresh();});
    try{const draft=JSON.parse(sessionStorage.getItem(key));if(draft?.stages){loadOptions(draft);dirty=true;}}catch{}
    return {activate:async()=>{active=true;++epoch;try{await refresh();}catch(error){message('Could not load Series. Restart ComfyUI after installing the update. '+error.message,true);}poll();},deactivate:()=>{active=false;++epoch;clearTimeout(timer);}};
}
