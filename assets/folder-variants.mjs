import {profileControls, bindProfiles} from './llm-profiles.mjs';
import {variantMaskEditor} from './variant-mask.mjs?v=1';
const uuid=()=>[...crypto.getRandomValues(new Uint8Array(16))].map(n=>n.toString(16).padStart(2,'0')).join('');
const running=job=>['queued','running'].includes(job?.state);
const numeric=new Set(['video_megapixels','size_multiple','seed','body_strength','mask_time','mask_feather','mask_confidence']);

export function folderVariants(root,{folder}){
    root.innerHTML=`<div class="vv-layout">
      <aside class="vv-library"><strong>Clips with scripts</strong><input id="vv-find" type="search" placeholder="Find a clip or category" aria-label="Find a scripted clip"><p id="vv-count" class="vv-note"></p><div id="vv-cards" class="vv-cards"></div><button id="vv-more" hidden>Show more clips</button></aside>
      <div id="vv-empty" class="vv-empty">Choose a clip with a saved funscript to create alternatives.</div>
      <main id="vv-main" class="vv-main" hidden>
        <div class="vv-bar"><h2 id="vv-title" class="vv-grow"></h2><button id="vv-prev">← Previous</button><button id="vv-next">Next →</button></div>
        <div class="vv-preview"><figure><figcaption>Original</figcaption><video id="vv-original" controls preload="metadata" playsinline></video></figure><figure><figcaption><select id="vv-takes" aria-label="Video alternative"><option value="">No alternatives yet</option></select><button id="vv-rename">Rename</button></figcaption><video id="vv-alternative" controls preload="metadata" playsinline muted></video></figure></div>
        <div><div class="vv-bar"><label><input id="vv-sync" type="checkbox" checked> Play together</label><span class="vv-note vv-grow">Shared Main script · click the curve to seek</span><a id="vv-download" hidden>Download video</a><a id="vv-script">Download script</a></div><canvas id="vv-curve" width="1000" height="76" aria-label="Shared Main funscript curve"></canvas><p id="vv-curve-note" class="vv-note"></p></div>
        <div class="vv-steps"><fieldset class="vv-step"><legend>1 · References and subject mask</legend>
          <p class="vv-note">Face/body references define the new appearance. Upload one or both; they do not need a mask. Crop them to the person you want to use. Reference backgrounds are not removed automatically.</p>
          <div class="vv-refs">${['face','body'].map(role=>`<div class="vv-reference"><label>${role==='face'?'Face':'Body'} reference<input id="vv-${role}-upload" type="file" accept="image/*" data-lock></label><img id="vv-${role}-image" alt="${role} reference" hidden><button id="vv-${role}-remove" data-lock hidden>Remove ${role} reference</button></div>`).join('')}</div>
          <div class="vv-fields"><label>Subject<input id="vv-mask_text" placeholder="person" data-setting data-lock></label><label>Seed time (s)<input id="vv-mask_time" type="number" min="0" step="0.1" data-setting data-lock></label><label>Matting model<select id="vv-mask_model" data-setting data-lock><option value="sam2.1_base_plus">SAM2.1 Base+</option><option value="sam2.1_tiny">SAM2.1 Tiny</option><option value="sam3">SAM3 Matting</option></select></label><label>Detection confidence<input id="vv-mask_confidence" type="number" min="0.01" max="1" step="0.05" data-setting data-lock></label><label>Edge feather<input id="vv-mask_feather" type="number" min="0" max="64" data-setting data-lock></label></div>
          <p class="vv-note">The mask goes on the original video: select the subject to replace. Describe it above for automatic detection, or draw the initial mask yourself.</p>
          <div class="vv-bar"><button id="vv-use-time" data-lock>Use current frame</button><button id="vv-seed-draw" data-lock>Draw initial mask</button><button id="vv-seed-remove" data-lock hidden>Remove manual mask</button></div>
          <div class="vv-seed-summary"><img id="vv-seed-image" alt="Saved initial mask: white subject, black background" hidden><p id="vv-seed-status" class="vv-note"></p></div>
          <details><summary>Upload an existing seed mask</summary><p class="vv-note">White marks the subject; black marks the background. Use an image matching the source frame at the seed time above.</p><input id="vv-seed-upload" type="file" accept="image/*" aria-label="Seed mask" data-lock></details>
          <div class="vv-bar"><button id="vv-mask" data-lock>Create mask</button><span id="vv-mask-status" class="vv-note"></span></div>
          <video id="vv-mask-preview" class="vv-mask-preview" controls preload="none" playsinline muted hidden></video>
        </fieldset>
        <fieldset class="vv-step"><legend>2 · Describe the alternative</legend><label for="vv-instruction">Edit direction</label><textarea id="vv-instruction" rows="3" data-lock></textarea><div class="vv-bar"><button id="vv-prompt-generate" data-lock>Generate prompt with vLLM</button></div><label for="vv-prompt">H3 prompt</label><textarea id="vv-prompt" rows="9" placeholder="Generate a prompt, or write your own." data-lock></textarea><p class="vv-note">The source video supplies movement and timing. Face and body images supply appearance. Review the alternative against the shared script before using it.</p></fieldset></div>
        <fieldset class="vv-step"><legend>3 · H3 generation</legend><div class="vv-fields"><label>H3 model<select id="vv-model" data-model data-setting data-lock></select></label><label>Acceleration<select id="vv-engine" data-setting data-lock><option value="dmd">DMD · 8 steps · Euler</option><option value="dmad">DMAD · 4 steps · Euler beta57 · 0.8</option></select></label><label>Video size (MP)<input id="vv-video_megapixels" type="number" min="0.05" max="16" step="0.05" list="vv-size-presets" data-setting data-lock></label><label>Size multiple<input id="vv-size_multiple" type="number" min="32" max="1024" step="32" data-setting data-lock></label><datalist id="vv-size-presets"><option value="0.3"></option><option value="0.5"></option><option value="1"></option><option value="2"></option><option value="4"></option><option value="8"></option></datalist><label>Seed<input id="vv-seed" type="number" min="0" max="281474976710655" step="1" data-setting data-lock></label><label>Guide LoRA<select id="vv-body_lora" data-model data-setting data-lock></select></label><label>LoRA strength<input id="vv-body_strength" type="number" step="0.05" min="-10" max="10" data-setting data-lock></label></div>
          <p id="vv-size-note" class="vv-note"></p><p id="vv-engine-note" class="vv-note"></p><details><summary>Models and prompt writer</summary>${profileControls('vv-')}<button id="vv-model-refresh">Refresh model list</button><div class="vv-bar"><label><input id="vv-force_local" type="checkbox" data-setting data-lock> Always use local (skip main)</label><label><input id="vv-fallback_enabled" type="checkbox" data-setting data-lock> Use local vLLM when main is busy or unavailable</label></div><div class="vv-fields"><label>vLLM URL<input id="vv-base_url" data-setting data-lock></label><label>Vision model<input id="vv-llm_model" data-setting data-lock></label><label>Local fallback URL<input id="vv-fallback_base_url" data-setting data-lock></label><label>Local vision model<input id="vv-fallback_model" placeholder="Automatic from local server" data-setting data-lock></label><p class="vv-note">Local vLLM loads after releasing ComfyUI models and offloads after writing the prompt.</p><label>Text encoder<select id="vv-clip" data-model data-setting data-lock></select></label><label>Video VAE<select id="vv-video_vae" data-model data-setting data-lock></select></label><label>Audio VAE<select id="vv-audio_vae" data-model data-setting data-lock></select></label><label>Motion guide<select id="vv-guide_mode" data-setting data-lock><option value="native reference video (Video 1)">Source as reference video</option><option value="both">Reference + aligned guide</option></select></label></div></details>
        </fieldset>
        <div class="vv-bottom"><div class="vv-bar"><button id="vv-generate" class="vv-primary" data-lock>Create alternative</button><button id="vv-save" data-lock>Save settings & prompt</button><button id="vv-stop" hidden>Stop this request</button><button id="vv-retry" hidden>Retry interrupted request</button></div><p id="vv-status" class="vv-status" role="status"></p></div>
      </main></div>`;
    const $=id=>root.querySelector('#vv-'+id),base=new URL(`../variants/${folder}/`,location.href);
    let active=false,entries=[],clip=null,value=null,caps=null,dirty=false,busy=false,epoch=0,poll=null,listSignature='',limit=60,actions=[],formSignature='',takeSignature='';
    const api=async(action,body={},id=clip)=>{
        const response=await fetch(new URL(`${id}/${action}`,base),{method:'POST',headers:body instanceof FormData?{}:{'Content-Type':'application/json'},body:body instanceof FormData?body:JSON.stringify(body)});
        if(!response.ok)throw Error((await response.text())||`Request failed (${response.status})`);
        return response.json();
    };
    const media=(kind,id)=>new URL(`${clip}/${kind}/${id}`,base).href;
    const note=(message,error=false)=>{$('status').textContent=message;$('status').classList.toggle('error',error);};
    const fields=[...root.querySelectorAll('[data-setting]')];
    const values=()=>({instruction:$('instruction').value,prompt:$('prompt').value,settings:Object.fromEntries(fields.map(el=>{const key=el.id.slice(3);return[key,el.type==='checkbox'?el.checked:numeric.has(key)?Number(el.value):el.value];}))});
    const draftKey=id=>`s3f-video-variant:${folder}:${id}`;
    const forget=id=>{try{sessionStorage.removeItem(draftKey(id));}catch{}};
    const remember=()=>{dirty=true;try{sessionStorage.setItem(draftKey(clip),JSON.stringify(values()));}catch{}controls();};
    const promptProfiles=bindProfiles($,remember);
    const painter=variantMaskEditor(root,{onChange:()=>controls(),onSave:async({key,blob,time})=>{
        if(busy||key!==clip)throw Error('Reopen this clip before saving its initial mask.');
        busy=true;controls();
        try{
            await save(key);const form=new FormData();form.append('image',blob,'initial-mask.png');form.append('seed_time',String(time));
            const v=await api('upload/seed',form,key);if(key===clip){render(v);note('Initial mask saved. Choose Create mask to follow it through the video.');}
        }finally{busy=false;controls();}
    }});
    for(const el of [...fields,$('instruction'),$('prompt')])el.addEventListener('input',remember);
    const filtered=()=>{const q=$('find').value.trim().toLowerCase();return entries.filter(e=>e.name.toLowerCase().includes(q));};
    function cards(){
        const found=filtered();$('count').textContent=`${found.length} clips with saved scripts`;
        $('cards').replaceChildren(...found.slice(0,limit).map(entry=>{
            const button=document.createElement('button');button.className='vv-card';button.dataset.clip=entry.id;button.setAttribute('aria-current',String(entry.id===clip));
            const image=document.createElement('img');image.loading='lazy';image.alt='';image.src=new URL(`../civitai/${folder}/thumbnail/${entry.id}`,location.href).href;
            const text=document.createElement('span');text.textContent=entry.name;button.append(image,text);button.onclick=()=>void open(entry.id);return button;
        }));$('more').hidden=found.length<=limit;navigation();
    }
    function navigation(){
        const found=filtered(),at=found.findIndex(e=>e.id===clip);
        $('prev').disabled=at<=0;$('next').disabled=at<0||at>=found.length-1;
        for(const button of $('cards').children)button.setAttribute('aria-current',String(button.dataset.clip===clip));
    }
    $('find').oninput=()=>{limit=60;cards();};$('more').onclick=()=>{limit+=60;cards();};
    for(const [id,delta]of [['prev',-1],['next',1]])$(id).onclick=()=>{const found=filtered(),next=found[found.findIndex(e=>e.id===clip)+delta];if(next)void open(next.id);};
    function models(options){
        for(const el of root.querySelectorAll('[data-model]')){
            const key=el.id.slice(3),names=caps?.models?.[key]||[],selected=options[key]??el.value;
            const choices=[...names];if(!choices.includes(selected))choices.push(selected);
            const signature=JSON.stringify(choices);
            if(el.dataset.choices!==signature){el.replaceChildren(...choices.map(n=>new Option(n||'None',n)));el.dataset.choices=signature;}
            el.value=selected;
        }
    }
    function fill(v){
        const options={...value?.settings,...v.settings};
        models(options);for(const el of fields){const key=el.id.slice(3);if(el.type==='checkbox')el.checked=options[key]??(key==='fallback_enabled');else el.value=String(options[key]??(key==='fallback_base_url'?'http://127.0.0.1:8002/v1':''));}
        $('instruction').value=v.instruction;$('prompt').value=v.prompt;dirty=false;formSignature=JSON.stringify([v.settings,v.instruction,v.prompt]);
    }
    function resolution(){
        const megapixels=Number($('video_megapixels').value),multiple=Number($('size_multiple').value),video=$('original');
        const round=n=>n%1===.5?2*Math.round(n/2):Math.round(n);
        let dimensions='';
        if(video.videoWidth&&video.videoHeight&&Number.isFinite(megapixels)&&megapixels>=.05&&Number.isInteger(multiple)&&multiple>=32){
            const h=Math.sqrt(megapixels*1e6/(video.videoWidth/video.videoHeight)),w=h*video.videoWidth/video.videoHeight;
            dimensions=`${Math.max(multiple,round(w/multiple)*multiple)} × ${Math.max(multiple,round(h/multiple)*multiple)} px · `;
        }
        $('size-note').textContent=dimensions+'Workflow default: 0.5 MP, multiple 128. Enter a larger value for higher resolution (up to 16 MP). Reference images use 0.3 MP.';
    }
    function controls(){
        resolution();
        const locked=busy||!value||running(value.job);
        for(const el of root.querySelectorAll('[data-lock]'))el.disabled=locked;
        promptProfiles.sync();
        $('fallback_enabled').disabled=locked||$('force_local').checked;
        $('stop').hidden=!running(value?.job);$('stop').disabled=busy||!!value?.job?.cancel;
        $('retry').hidden=!['error','interrupted','stopped'].includes(value?.job?.state);$('retry').disabled=busy;
        const maskEdited=dirty&&['video_megapixels','size_multiple','mask_model','mask_text','mask_time','mask_confidence'].some(k=>String(values().settings[k])!==String(value?.settings[k]));
        const pendingMask=painter.hasDraft(clip),hasSeed=!!value?.assets.seed;
        $('mask-status').textContent=pendingMask?'Save your drawing first':value?.mask_current&&!maskEdited?'Mask ready':value?.mask?'Mask needs updating':'Create a mask to continue';
        $('generate').disabled=locked||pendingMask||!value?.mask_current||maskEdited||!$('prompt').value.trim()||!['face','body'].some(k=>value?.assets[k]);
        $('mask').disabled=locked||pendingMask;
        for(const id of ['mask_time','use-time','mask_text','mask_confidence'])$(id).disabled=locked||hasSeed;
        $('seed-draw').textContent=pendingMask?'Continue drawing':hasSeed?'Edit initial mask':'Draw initial mask';
        $('seed-status').textContent=pendingMask?'Unsaved drawing kept while this page stays open. Open it to save or discard.':hasSeed?`Manual mask saved at ${Number(value.settings.mask_time).toFixed(3)} s. Create mask uses this drawing instead of text detection.`:'Create mask detects the subject from the description. Draw initial mask lets you paint it instead.';
        const engine=$('engine').value;
        $('engine-note').textContent=(caps&&!caps.available?'Missing nodes: '+caps.missing.join(', ')+'. ':'')+
            (caps&&!caps.engines?.[engine]?'The selected acceleration LoRA is not installed. ':'')+
            (engine==='dmad'?'DMAD uses the Animator 4-step preset; quality can differ by checkpoint.':'DMD uses the reference-to-video 8-step preset.')+' Choose any installed H3 checkpoint above.';
    }
    function setVideo(el,src){if(el.dataset.source===src)return;el.pause();el.dataset.source=src;if(src)el.src=src;else{el.removeAttribute('src');el.load();}}
    function takes(){
        const items=(value?.takes||[]).filter(t=>t.compatible),signature=JSON.stringify(items.map(t=>[t.id,t.name]));
        if(signature!==takeSignature){
            const previous=$('takes').value;takeSignature=signature;
            $('takes').replaceChildren(...(items.length?items.map(t=>new Option(t.name,t.id)):[new Option('No alternatives yet','')]));
            $('takes').value=items.some(t=>t.id===previous)?previous:items.at(-1)?.id||'';chooseTake();
        }
        $('rename').disabled=busy||!$('takes').value;
    }
    function chooseTake(){
        const id=$('takes').value;setVideo($('alternative'),id?media('video',id):'');
        $('download').hidden=!id;if(id)$('download').href=media('video',id)+'?download=1';
        $('script').textContent=id?'Download scripts (ZIP)':'Download Main script';
        $('script').href=id?media('scripts',id):media('script','L0')+'?download=1';
    }
    $('takes').onchange=chooseTake;
    function render(v,{force=false}={}){
        value=v;if(v.capabilities)caps=v.capabilities;
        if(force||!dirty&&formSignature!==JSON.stringify([v.settings,v.instruction,v.prompt]))fill(v);
        for(const role of ['face','body','seed']){
            $(role+'-remove').hidden=!v.assets[role];
            const image=$(role+'-image');image.hidden=!v.assets[role];if(v.assets[role]){const src=media('asset',v.assets[role]);if(image.src!==src)image.src=src;}
        }
        $('mask-preview').hidden=!v.mask;setVideo($('mask-preview'),v.mask?media('mask',v.mask.key):'');
        takes();controls();note(v.job?.progress||(dirty?'Unsaved edits are kept in this browser tab.':'Add references, create the subject mask, then generate a prompt and an alternative.'),v.job?.state==='error');
    }
    function draw(){
        const canvas=$('curve'),ctx=canvas.getContext('2d'),duration=Number.isFinite($('original').duration)?$('original').duration*1000:actions.at(-1)?.at||1;
        ctx.clearRect(0,0,1000,76);ctx.strokeStyle='#7ac7b0';ctx.lineWidth=1.5;ctx.beginPath();
        actions.forEach((a,i)=>{const x=a.at/duration*1000,y=70-a.pos*.64;i?ctx.lineTo(x,y):ctx.moveTo(x,y);});ctx.stroke();
        ctx.strokeStyle='#eed387';const x=$('original').currentTime*1000/duration*1000;ctx.beginPath();ctx.moveTo(x,0);ctx.lineTo(x,76);ctx.stroke();
    }
    async function open(id){
        if(clip===id&&value)return;painter.close();clip=id;value=null;dirty=false;epoch++;const generation=epoch;actions=[];takeSignature='';formSignature='';
        for(const video of root.querySelectorAll('video'))video.pause();
        $('title').textContent=entries.find(e=>e.id===id)?.name||'Video alternatives';$('main').hidden=false;$('empty').hidden=true;
        setVideo($('original'),new URL(`../civitai/${folder}/local/${id}`,location.href).href);setVideo($('alternative'),'');setVideo($('mask-preview'),'');
        navigation();controls();note('Loading saved alternatives…');
        try{
            const v=await api('status',{models:!caps},id);if(generation!==epoch)return;render(v,{force:true});
            if(!running(v.job))try{const saved=JSON.parse(sessionStorage.getItem(draftKey(id)));if(saved){fill(saved);dirty=true;controls();note('Your unsaved edits have been restored.');}}catch{}
            const response=await fetch(media('script','L0'));if(!response.ok)throw Error('Shared script is unavailable.');const script=await response.json();if(generation!==epoch)return;
            actions=script.actions||[];$('curve-note').textContent=`${actions.length} actions · all alternatives use this clip’s current saved Main script. Original audio is retained.`;draw();
        }catch(error){if(generation===epoch)note(error.message,true);}
    }
    async function save(id){const body=values();const result=await api('save',body,id);forget(id);if(id===clip){dirty=false;render(result);}return result;}
    async function act(operation,body={}){
        if(busy||!clip)return;const id=clip;busy=true;controls();
        try{
            if(['prompt','mask','generate','save'].includes(operation)){await save(id);if(operation==='save'){if(id===clip)note('Settings and prompt saved.');return;}}
            const v=await api(operation,{request_id:uuid(),...body},id);if(id===clip)render(v);
        }catch(error){if(id===clip)note(error.message,true);}
        finally{busy=false;controls();}
    }
    for(const [button,operation]of [['mask','mask'],['prompt-generate','prompt'],['generate','generate'],['save','save'],['stop','stop'],['retry','retry']])$(button).onclick=()=>void act(operation);
    $('model-refresh').onclick=async()=>{
        if(!clip)return;const id=clip,options=values().settings;$('model-refresh').disabled=true;
        try{const v=await api('status',{models:true},id);if(id!==clip)return;caps=v.capabilities;models(options);controls();note('Installed model list refreshed. Your selection is kept.');}
        catch(error){note(error.message,true);}finally{$('model-refresh').disabled=false;}
    };
    for(const role of ['face','body','seed']){
        $(role+'-upload').onchange=async event=>{
            const file=event.target.files?.[0];if(!file||busy)return;const id=clip;busy=true;controls();
            try{await save(id);const form=new FormData();form.append('image',file);const v=await api('upload/'+role,form,id);if(id===clip)render(v);}
            catch(error){if(id===clip)note(error.message,true);}finally{event.target.value='';busy=false;controls();}
        };
        $(role+'-remove').onclick=()=>void act('remove_asset',{role});
    }
    $('use-time').onclick=()=>{$('mask_time').value=$('original').currentTime.toFixed(3);remember();};
    $('seed-draw').onclick=()=>{
        if(busy||!value)return;$('original').pause();$('alternative').pause();
        void painter.open({key:clip,src:$('original').src,time:value.assets.seed?Number(value.settings.mask_time):Number($('mask_time').value)||0,seed:value.assets.seed?media('asset',value.assets.seed):null});
    };
    $('rename').onclick=()=>{const name=prompt('Name this alternative',$('takes').selectedOptions[0]?.textContent||'');if(name?.trim())void act('rename',{take:$('takes').value,name});};
    let syncing=false;
    const sync=(from,to,kind)=>{
        if(syncing||!$('sync').checked||!to.getAttribute('src'))return;syncing=true;
        if(kind==='seek'&&Math.abs(to.currentTime-from.currentTime)>.08)to.currentTime=from.currentTime;
        if(kind==='play'){if(Math.abs(to.currentTime-from.currentTime)>.12)to.currentTime=from.currentTime;void to.play().catch(()=>{});}
        if(kind==='pause')to.pause();syncing=false;
    };
    for(const [a,b]of [['original','alternative'],['alternative','original']]){
        $(a).addEventListener('play',()=>sync($(a),$(b),'play'));$(a).addEventListener('pause',()=>sync($(a),$(b),'pause'));$(a).addEventListener('seeking',()=>sync($(a),$(b),'seek'));
    }
    $('original').addEventListener('timeupdate',()=>{draw();if(!$('original').paused&&Math.abs($('alternative').currentTime-$('original').currentTime)>.2)sync($('original'),$('alternative'),'seek');});$('original').addEventListener('loadedmetadata',()=>{draw();resolution();});
    $('curve').onclick=event=>{const rect=$('curve').getBoundingClientRect(),duration=$('original').duration;if(Number.isFinite(duration))$('original').currentTime=Math.max(0,Math.min(duration,(event.clientX-rect.left)/rect.width*duration));};
    async function refresh(){
        if(active&&clip&&!busy){const id=clip,generation=epoch;try{const v=await api('status',{models:false},id);if(active&&generation===epoch&&!busy)render(v);}catch(error){if(active&&generation===epoch)note(error.message,true);}}
        if(active)poll=setTimeout(refresh,2000);
    }
    function setListing(listing){
        const next=(listing?.entries||[]).filter(e=>e.existing?.length&&!e.script_warning&&e.status!=='ignored'),signature=JSON.stringify(next.map(e=>[e.id,e.name]));
        if(signature!==listSignature){entries=next;listSignature=signature;cards();}
    }
    return {
        setListing,
        async activate(listing){active=true;setListing(listing);if(!clip&&entries.length)await open(entries[0].id);if(!poll)poll=setTimeout(refresh,2000);},
        deactivate(){active=false;clearTimeout(poll);poll=null;painter.close();for(const video of root.querySelectorAll('video'))video.pause();},
    };
}
