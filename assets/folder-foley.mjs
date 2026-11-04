import {profileControls, bindProfiles} from './llm-profiles.mjs';
// Foley has its own review choice; it never changes the Audio sync label.
export function videoVariant(video, url, original, failed=()=>{}) {
    const controller=new AbortController();let loading=true;
    const at=video.currentTime,playing=!video.paused,rate=video.playbackRate;
    const resume=(position,play,speed)=>{video.currentTime=Math.min(position,Number.isFinite(video.duration)?video.duration:position);video.playbackRate=speed;if(play)void video.play().catch(()=>{});};
    const restore=()=>{const position=loading?at:video.currentTime,play=loading?playing:!video.paused,speed=video.playbackRate;video.addEventListener('loadedmetadata',()=>resume(position,play,speed),{once:true});video.src=original;};
    video.addEventListener('loadedmetadata',()=>{loading=false;resume(at,playing,rate);},{once:true,signal:controller.signal});
    video.addEventListener('error',()=>{controller.abort();restore();failed();},{once:true,signal:controller.signal});
    video.src=url;
    return (reset=true)=>{controller.abort();if(reset&&video.getAttribute('src')===url)restore();};
}

export function voicePrompt(prompt,enabled){
    const cue='(S1) uses the voice from <Audio 1>.';
    const old=['Use <Audio 1> as the voice identity and timbre reference for speaker (S1).',
        'Speak the requested dialogue in its requested language, using the scripted timing and expression.',
        'Do not repeat the sample words or copy its background sounds.',
        'Keep the same voice throughout, following the requested sound mix.',
        'You have not heard that sample; do not invent its accent, age, gender or other vocal characteristics.',
        'Keep this reference instruction separate from the spoken words, and retain it in your final prompt.'];
    if(prompt.trimStart().startsWith(old[0])){
        prompt=prompt.trimStart();
        let line;while((line=old.find(line=>prompt.startsWith(line))))prompt=prompt.slice(line.length).trimStart();
    }
    const parts=prompt.split(/(<d>[\s\S]*?(?:<\/d>|$))/i);
    if(!enabled){
        for(let i=0;i<parts.length;i+=2)parts[i]=parts[i].replace(/^[ \t]*\(S1\) uses the voice from <Audio 1>\.[ \t]*(?:\r?\n|$)/gm,'');
        return parts.join('');
    }
    if(!prompt.trim()||/<Audio\s+1>/i.test(parts.filter((_,i)=>i%2===0).join('')))return prompt;
    for(let i=0;i<parts.length;i+=2){
        const heading=/^[ \t#*`]*(?:integrated_multimodal_description|subject_definitions|detailed_description)[ \t*`]*:[ \t*`]*/im.exec(parts[i]);
        if(heading){
            const at=heading.index+heading[0].length;
            parts[i]=parts[i].slice(0,at)+'\n'+cue+'\n'+parts[i].slice(at).replace(/^[\r\n]+/,'');
            return parts.join('');
        }
    }
    return cue+'\n\n'+prompt;
}

export function folderFoley({folder, videos, changed, categories=()=>[]}) {
    const preparedClips=new Map();
    const root=document.createElement('details');root.id='foley-panel';root.hidden=true;
    root.innerHTML=`<summary>Foley &amp; voice · <span id="foley-summary">Original soundtrack</span></summary>
    <div class="foley-layout"><section class="foley-compose" aria-labelledby="foley-compose-title"><h3 id="foley-compose-title">Sound direction &amp; prompt</h3><div class="controls"><label>Audio mode <select id="foley-mode" aria-describedby="foley-mode-hint"><option value="foley">Foley</option><option value="inner_voice">Inner voice + Foley</option><option value="voice">Voice + Foley</option></select></label></div>
    <p id="foley-mode-hint" class="hint"></p>
    <div class="controls foley-profile-row"><label>Text profile <select id="foley-profile"><option value="">Choose a saved profile</option></select></label><button id="foley-profile-apply">Apply</button><label><input id="foley-profile-default" type="checkbox"><span id="foley-profile-default-label">Use by default</span></label></div>
    <details id="foley-profile-manage" class="foley-profile-manage"><summary>Save / manage text profiles</summary><div class="controls"><label>Name <input id="foley-profile-name" maxlength="100" placeholder="e.g. Soft voice and ambience"></label><button id="foley-profile-save">Save as new profile</button><button id="foley-profile-update">Update profile</button><button id="foley-profile-delete">Delete profile</button></div><p class="hint">Saves Sound direction, Words to speak and Rewrite direction. Profiles are shared across folders. Defaults fill new clips for the chosen audio mode; existing clip edits are kept. Rewrite direction is used with timed dialogue → Replace words.</p></details>
    <p id="foley-profile-status" class="hint" role="status" hidden></p>
    <div class="controls"><button id="foley-auto" class="primary">Auto Foley</button><span id="foley-auto-hint" class="hint">Profile → transcript → prompt → audio, using the current audio mode. Creates a take to preview.</span></div>
    <label class="foley-field">Sound direction<textarea id="foley-instruction" rows="2" maxlength="4000" placeholder="Describe the sounds you want"></textarea></label>
    <label id="foley-speech-field" class="foley-field" hidden>Words to speak · optional<textarea id="foley-speech" rows="2" maxlength="4000" placeholder="Write the exact words in their original language, or leave empty for vLLM to draft them"></textarea></label>
    <div id="foley-voice-panel" hidden><div class="controls"><label>Voice reference <select id="foley-voice_reference"><option value="random">Random from voice library</option><option value="selected">Choose a voice</option><option value="none">None · use prompt only</option></select></label><span id="foley-voice-choice" class="hint" role="status"></span></div>
    <div id="foley-voice-picker" hidden><label class="foley-field">Find a voice<input id="foley-voice-search" type="search" placeholder="Search names or languages" autocomplete="off"></label><label class="foley-field">Library voice<select id="foley-voice_id" size="6" aria-describedby="foley-voice-matches"><option value="">Choose a voice</option></select></label><div class="controls"><span id="foley-voice-matches" class="hint" role="status"></span><button id="foley-voice-listen">Listen to sample</button><audio id="foley-voice-audio" controls preload="none" hidden></audio><span id="foley-voice-listen-status" class="hint" role="status"></span></div></div>
    <details id="foley-voice-library"><summary>Voice library &amp; HF access</summary><div class="controls"><span id="foley-voice-status" class="hint" role="status"></span><button id="foley-voice-refresh">Refresh catalogue</button></div>
    <p class="hint">Random draws a voice for each new take; Choose a voice keeps your selection. Segments and retries keep the same sample. Only previewed or generated samples are downloaded and cached. Ref2VA or reference-trained hybrid checkpoints usually suit voice references better; any H3 model remains selectable.</p>
    <div class="controls foley-voice-auth"><label>HF read token <input id="foley-voice-token" type="password" autocomplete="off" spellcheck="false" placeholder="Use existing HF login, or save a token" maxlength="1000"></label><button id="foley-voice-token-save">Save token locally</button><button id="foley-voice-token-forget">Forget saved token</button></div><p class="hint">Stored on this ComfyUI machine only, outside the dataset. Never saved in browser drafts, prompts or uploads.</p></details></div>
    <details id="foley-timing-panel"><summary>Original speech &amp; timing</summary>
    <div class="controls"><button id="foley-transcribe">Extract original speech</button><label>Speech model <select id="foley-speech_model"><option value="small">Small · faster</option><option value="medium">Medium</option><option value="large-v3">Large v3</option><option value="large-v3-turbo">Large v3 Turbo</option></select></label><label>Device <select id="foley-speech_device"><option value="cuda">GPU · FP16</option><option value="cpu">CPU · int8</option></select></label><label>GPU batch <input id="foley-speech_batch_size" type="number" min="1" max="32" value="4" title="Audio windows decoded together. 1 uses sequential decoding; CPU always uses 1."></label><label>Language <input id="foley-speech_language" maxlength="3" placeholder="auto" title="Language code, e.g. en, fr, ja; blank detects it"></label><label>Detection <select id="foley-speech_detection"><option value="detailed">Detailed · recover short words</option><option value="standard">Standard · faster</option></select></label></div>
    <p id="foley-speech-detection-hint" class="hint">Detailed checks short overlapping audio windows for missed words. Review added words and timing before use. Reads locally; first use may download model weights. Timings are cached per model, language and detection mode.</p>
    <p id="foley-timing-status" class="hint"></p><details id="foley-transcript" hidden open><summary>Recognized words</summary><div id="foley-transcript-lines"></div></details>
    <div class="controls"><button id="foley-timing-use">Use these timings</button><label><input id="foley-timing-enabled" type="checkbox"> Use timed dialogue</label></div>
    <div id="foley-dialogue-controls" hidden><div class="controls"><label>Words <select id="foley-wording"><option value="original">Keep original words</option><option value="replace">Replace words</option></select></label><label><input id="foley-match-delivery" type="checkbox" checked> Match original delivery</label></div>
    <label id="foley-rewrite-field" class="foley-field" hidden>Rewrite direction<textarea id="foley-rewrite" rows="2" maxlength="4000" placeholder="What should the new lines mean? Empty replacement lines will be drafted to fit their original timing."></textarea></label>
    <p class="hint">Match syllable count, stressed beats, pauses and similar vowel/consonant shapes. Exact replacement words stay fixed. Word times and H3 delivery are approximate; this does not guarantee lip sync.</p></div>
    <div id="foley-dialogue-lines"></div></details>
    <div class="controls"><button id="foley-prompt-generate">Generate prompt</button><button id="foley-save">Save direction &amp; prompt</button></div>
    <p id="foley-timing-hint" class="hint" hidden></p>
    <label class="foley-field">Sound prompt<textarea id="foley-prompt" rows="5" maxlength="16000" placeholder="Generate a description from the clip, or write your own"></textarea></label>
    <p id="foley-prompt-voice" class="hint" role="status" hidden></p>
    <p id="foley-prompt-hint" class="hint" hidden></p>
    <details id="foley-research" hidden><summary id="foley-research-summary">Community prompt examples</summary><p id="foley-research-note" class="hint"></p><div id="foley-research-sources"></div></details>
    <fieldset class="foley-generation"><legend>Generation</legend>
    <div class="foley-generation-row"><div class="foley-generation-fields">
      <label class="foley-setting">H3 video size<select id="foley-megapixels" aria-describedby="foley-size-hint"><option value="0.3">0.3 MP</option><option value="0.5">0.5 MP</option><option value="0.75">0.75 MP</option><option value="1">1 MP</option><option value="1.5">1.5 MP</option><option value="2">2 MP</option><option value="0">Source size</option></select></label>
      <label class="foley-setting">Steps<input id="foley-steps" type="number" min="1" max="100" value="20"></label>
      <label class="foley-setting">Seed<input id="foley-seed" type="number" min="0" max="281474976710655" value="1"></label>
      <label class="foley-setting">Segment length (s)<input id="foley-segment_seconds" type="number" min="0" max="3600" step="any" value="0" aria-describedby="foley-segment-hint"></label>
    </div><div class="controls foley-generate-actions"><button id="foley-generate" class="primary">Generate Foley</button><button id="foley-stop" hidden>Stop after segment</button><button id="foley-retry" hidden>Retry request</button></div></div>
    <p id="foley-progress" role="status"></p><button id="foley-view-transcript" hidden>View transcript</button>
    <p id="foley-segment-hint" class="hint">0 = whole clip, no splitting. Longer spans use more memory.</p>
    <p id="foley-size-hint" class="hint">H3 video input only; larger sizes use more memory. Video encoding is reused for later takes at the same size.</p>
    <div class="controls foley-attention"><label><input id="foley-kitchen_attention" type="checkbox" aria-describedby="foley-kitchen-hint"> Use Kitchen attention</label><span id="foley-kitchen-hint" class="hint"></span></div>
    </fieldset>
    </section>
    <section class="foley-preview" aria-labelledby="foley-preview-title"><h3 id="foley-preview-title">Preview &amp; use</h3><video id="foley-video" controls preload="none"></video><div class="controls"><label>Preview only <select id="foley-takes"><option value="">Original soundtrack</option></select></label><button id="foley-delete">Delete take…</button></div>
    <p id="foley-take-voice" class="hint" hidden></p>
    <fieldset id="foley-delete-panel" class="foley-assignment" hidden><legend>Delete this take?</legend><p id="foley-delete-message"></p><div class="controls"><button id="foley-delete-confirm">Delete permanently</button><button id="foley-delete-cancel">Cancel</button></div></fieldset>
    <p id="foley-usage" class="hint" role="status"></p>
    <fieldset class="foley-assignment"><legend>Default audio for this clip</legend><p id="foley-default"></p><button id="foley-select">Set as clip default</button><p class="hint">Used in the clip's original categories. Extra categories keep their assigned takes. The original video file is preserved.</p></fieldset>
    <fieldset id="foley-classification" class="foley-assignment"><legend>Use this take in extra categories</legend><p id="foley-category-hint" class="hint"></p><label class="foley-field">Category<div class="controls"><input id="foley-category" list="foley-category-options" maxlength="500" placeholder="Category or folder/category"><datalist id="foley-category-options"></datalist><button id="foley-category-add">Add take to category</button></div></label><div id="foley-categories" class="controls"></div></fieldset>
    <p class="hint">Preview uses the original picture and timing. The default audio and takes with extra categories are included in your next dataset upload.</p></section></div>
    <details id="foley-models"><summary>Models &amp; prompt writer</summary><div class="foley-model-grid">
      <section class="foley-model-group" aria-labelledby="foley-h3-title">
        <div class="foley-group-heading"><h3 id="foley-h3-title">H3 audio generation</h3><button id="foley-model-refresh">Refresh model list</button></div>
        <p class="hint">Choose any installed H3 checkpoint and an optional LoRA.</p>
        <div class="foley-settings">
          <label class="foley-setting">H3 model<select id="foley-model"></select></label>
          <div class="foley-lora-row"><div class="foley-setting"><div class="foley-lora-heading"><label for="foley-lora">H3 LoRA</label><span id="foley-lora-matches" class="hint" role="status"></span></div><div class="foley-lora-picker"><input id="foley-lora-search" type="search" placeholder="Search LoRAs…" aria-label="Search LoRA filenames or folders" aria-describedby="foley-lora-matches" autocomplete="off" spellcheck="false"><select id="foley-lora" aria-describedby="foley-lora-matches"><option value="">None</option></select></div></div><label class="foley-setting">Strength<input id="foley-lora_strength" type="number" min="-100" max="100" step="0.05" value="1"></label></div>
        </div>
        <details class="foley-encoders"><summary>Text encoder &amp; VAEs</summary><div class="foley-settings">
          <label class="foley-setting">Text encoder<select id="foley-clip"></select></label>
          <div class="foley-settings-pair"><label class="foley-setting">Video VAE<select id="foley-video_vae"></select></label><label class="foley-setting">Audio VAE<select id="foley-audio_vae"></select></label></div>
        </div></details>
      </section>
      <section class="foley-model-group" aria-labelledby="foley-vllm-title">
        <div class="foley-group-heading"><h3 id="foley-vllm-title">Prompt writer · vLLM</h3></div>
        <label class="foley-setting">vLLM preview size<select id="foley-preview_megapixels" aria-describedby="foley-preview-size-hint"><option value="0.3">0.3 MP</option><option value="0.5">0.5 MP</option></select></label>
        <p id="foley-preview-size-hint" class="hint">Small working copy for prompt thumbnails. Independent of H3 video size.</p>
        <label><input id="foley-community_examples" type="checkbox" checked> Consult community audio prompts</label>
        <label><input id="foley-civitai_examples" type="checkbox" checked> Include Civitai search</label>
        <p id="foley-community-hint" class="hint">Matches your clip’s tags across H3 LoRAs. Civitai also searches beyond cached examples using the saved Civitai API key.</p>
        <label class="foley-setting">LoRA Manager URL<input id="foley-lora_manager_url" type="url" value="http://127.0.0.1:8189"></label>
        <div class="foley-server-options"><label><input id="foley-force_local" type="checkbox"> Always use local (skip main)</label><label><input id="foley-fallback_enabled" type="checkbox"> Use local when main is busy or unavailable</label></div>
        ${profileControls('foley-')}<fieldset class="foley-server"><legend>Main server</legend><div class="foley-settings-pair">
          <label class="foley-setting">API URL<input id="foley-base_url" type="url"></label><label class="foley-setting">Vision model<input id="foley-llm_model"></label>
        </div></fieldset>
        <fieldset class="foley-server"><legend>Local server</legend><div class="foley-settings-pair">
          <label class="foley-setting">API URL<input id="foley-fallback_base_url" type="url"></label><label class="foley-setting">Vision model<input id="foley-fallback_model" placeholder="Automatic from local server"></label>
        </div></fieldset>
        <p class="hint">Local vLLM loads after ComfyUI releases its models, then offloads before audio generation.</p>
      </section>
    </div></details>`;
    document.getElementById('current').after(root);
    const $=id=>root.querySelector('#foley-'+id),overlays=new Map(),originals=new WeakMap(),pendingSaves=new Map();
    let clip=null,value=null,capabilities=null,supported=false,busy=false,dirty=false,polling=false,refreshingModels=false,refreshPending=false,generation=0,timer=null,previewCleanup=null,blocked=false,categoryTake;
    const emptyDialogue=()=>({enabled:false,timing_id:'',wording:'original',match_delivery:true,rewrite:'',lines:[]});
    let formMode='foley',promptContext={mode:'foley',speech:''},dialogue=emptyDialogue(),speechPreview=null,pendingDelete=null;
    let profiles=null,canAutoProfile=false,promptNeedsReview=false,voiceLibrary=null;
    const fields=['enable_thinking','base_url','llm_model','fallback_enabled','force_local','fallback_base_url','fallback_model','model','lora','lora_strength','clip','video_vae','audio_vae','megapixels','preview_megapixels','steps','seed','segment_seconds','speech_model','speech_device','speech_batch_size','speech_language','speech_detection','kitchen_attention','voice_reference','voice_id','community_examples','civitai_examples','lora_manager_url'];
    const promptProfiles=bindProfiles($,()=>{dirty=true;remember();controls();});
    const kitchenKey=`s3f-foley-kitchen:${folder}`;
    let kitchenPreference=null;
    try{const stored=localStorage.getItem(kitchenKey);if(stored==='on'||stored==='off')kitchenPreference=stored==='on';}catch{}
    const uuid=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
    const media=(id,take)=>new URL(`../foley/${folder}/${id}/video/${take}`,location.href).href;
    const message=(text,error=false)=>{$('progress').textContent=text;$('progress').classList.toggle('error',error);};
    async function request(id,action,body={}){
        const response=await fetch(new URL(`../foley/${folder}/${id}/${action}`,location.href),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal:AbortSignal.timeout(30000)});
        if(!response.ok)throw new Error(await response.text());return response.json();
    }
    const timed=()=>$('mode').value!=='foley'&&dialogue.enabled;
    function syncVoicePrompt(){
        $('prompt').value=voicePrompt($('prompt').value,$('mode').value!=='foley'&&['random','selected'].includes($('voice_reference').value));
    }
    const context=()=>({mode:$('mode').value,speech:$('mode').value==='foley'||timed()?'':$('speech').value,...(timed()?{dialogue:structuredClone(dialogue)}:{})});
    const modeLabel=mode=>value?.modes?.[mode]?.label||({'foley':'Foley','inner_voice':'Inner voice + Foley','voice':'Voice + Foley'})[mode]||'Foley';
    function takeLabel(id){
        if(!id)return 'Original soundtrack';
        const takes=value?.takes.filter(t=>t.compatible)||[],index=takes.findIndex(t=>t.id===id);
        return index<0?'Unavailable take':`Take ${index+1} · ${modeLabel(takes[index].mode)}`+(takes[index].voice?' · '+takes[index].voice.name:'');
    }
    function draft(){return {mode:$('mode').value,profile_id:$('profile').value||null,speech:$('speech').value,dialogue:structuredClone(dialogue),prompt_context:promptContext,prompt_needs_review:promptNeedsReview,instruction:$('instruction').value,prompt:$('prompt').value,settings:Object.fromEntries(fields.map(k=>[k,$(k).type==='checkbox'?$(k).checked:['megapixels','preview_megapixels','steps','seed','lora_strength','segment_seconds','speech_batch_size'].includes(k)?Number($(k).value):$(k).value]))};}
    function remember(){if(clip&&dirty)try{localStorage.setItem(`s3f-foley:${folder}:${clip}`,JSON.stringify(draft()));}catch{}}
    function profileChoices(){
        const selected=$('profile').value,options=[['','Choose a saved profile'],...(profiles?.items||[]).map(p=>[p.id,p.name])],signature=JSON.stringify(options);
        if($('profile').dataset.signature!==signature){$('profile').replaceChildren(...options.map(([id,name])=>new Option(name,id)));$('profile').dataset.signature=signature;}
        $('profile').value=profiles?.items.some(p=>p.id===selected)?selected:'';
    }
    function applyProfile(profile,automatic=false){
        if(!profile)return;
        const modified=$('instruction').value!==profile.instruction||$('speech').value!==profile.speech||(typeof profile.rewrite==='string'&&dialogue.rewrite!==profile.rewrite);
        $('instruction').value=profile.instruction;$('speech').value=profile.speech;$('profile').value=profile.id;$('profile-name').value=profile.name;
        // Older profiles have no rewrite field; they must not clear a clip's
        // existing direction. An explicitly saved empty field does clear it.
        if(typeof profile.rewrite==='string'){dialogue.rewrite=profile.rewrite;$('rewrite').value=profile.rewrite;}
        if(modified&&$('prompt').value.trim())promptNeedsReview=true;
        if(!automatic)canAutoProfile=false;
        dirty=true;remember();controls();
        $('profile-status').hidden=false;$('profile-status').textContent=`${automatic?'Default applied':'Applied'}: ${profile.name}.`+(timed()?' Clip timings and replacement lines kept. Rewrite direction is used with Replace words; turn timed dialogue off to use Words to speak.':'');
    }
    async function profileAction(operation,body){
        if(busy||blocked||!clip||!profiles)return;
        const id=clip,version=++generation;busy=true;controls();
        try{
            const result=await request(id,operation,body);
            if(id!==clip||version!==generation)return;
            profiles=result.profiles;profileChoices();
            if(operation==='profile_save')$('profile').value=profiles.items.find(p=>p.name===body.name.trim())?.id||'';
            $('profile-status').hidden=false;
            $('profile-status').textContent=operation==='profile_delete'?'Profile deleted. Current text is kept.':operation==='profile_default'?(body.id?'Default saved for '+modeLabel(body.mode)+'. Existing clips are kept.':'Automatic profile disabled for '+modeLabel(body.mode)+'.'):'Profile saved: Sound direction, Words to speak and Rewrite direction.';
            if(operation==='profile_save'&&profiles.items.find(p=>p.id===$('profile').value)?.rewrite!==body.rewrite)$('profile-status').textContent='Restart ComfyUI to save Rewrite direction, then click Update profile. Your current text is kept.';
        }catch(error){if(id===clip)message(error.message,true);}finally{busy=false;controls();}
    }
    async function voiceAction(operation,body={}){
        if(busy||blocked||!clip||!voiceLibrary)return;
        const id=clip,version=++generation;busy=true;controls();
        $('voice-status').textContent=operation==='voice_refresh'?'Refreshing private catalogue…':'Updating local access…';
        try{
            const result=await request(id,operation,body);
            if(id!==clip||version!==generation)return;
            voiceLibrary=result.voice_library;voiceChoices();
            $('voice-token').value='';$('voice-status').dataset.error='';
        }catch(error){if(id===clip){$('voice-status').dataset.error=error.message;$('voice-library').open=true;}}
        finally{busy=false;controls();}
    }
    function voiceChoices(selected=$('voice_id').value){
        const normalize=text=>text.normalize('NFKD').replace(/\p{M}/gu,'').toLocaleLowerCase();
        const terms=normalize($('voice-search').value).trim().split(/\s+/).filter(Boolean),voices=voiceLibrary?.voices||[];
        const matches=voices.filter(v=>terms.every(term=>normalize(v.name+' '+v.language+' '+v.id).includes(term))).sort((a,b)=>a.name.localeCompare(b.name));
        const chosen=voices.find(v=>v.key===selected);
        const label=v=>v.name+(v.language&&v.language!=='Unspecified'?' · '+v.language:'');
        const options=[['','Choose a voice'],...matches.map(v=>[v.key,label(v)])];
        if(selected&&!matches.some(v=>v.key===selected))options.splice(1,0,[selected,chosen?'Selected: '+label(chosen):'Saved voice unavailable · refresh or choose another']);
        const signature=JSON.stringify(options);
        if($('voice_id').dataset.signature!==signature){$('voice_id').replaceChildren(...options.map(([key,name])=>new Option(name,key)));$('voice_id').dataset.signature=signature;}
        $('voice_id').value=selected;
        $('voice-matches').textContent=voices.length?`${matches.length} / ${voices.length} voices`:'Refresh the catalogue to load voices.';
    }
    function stopVoicePreview(){
        const player=$('voice-audio');player.pause();player.removeAttribute('src');player.load();player.hidden=true;$('voice-listen-status').textContent='';
    }
    function loraChoices(selected=$('lora').value){
        const names=[...new Set((capabilities?.models?.lora||[]).filter(Boolean))];
        const normalize=text=>text.normalize('NFKD').replace(/\p{M}/gu,'').toLocaleLowerCase().replace(/[_/\\-]+/g,' ');
        const terms=normalize($('lora-search').value).split(/\s+/).filter(Boolean);
        const matches=names.filter(name=>terms.every(term=>normalize(name).includes(term)));
        const options=[['','None'],...matches.map(name=>[name,name])];
        if(selected&&!matches.includes(selected))options.push([selected,selected+(names.includes(selected)?' · selected':' · unavailable')]);
        const signature=JSON.stringify(options);
        if($('lora').dataset.signature!==signature){$('lora').replaceChildren(...options.map(([name,label])=>new Option(label,name)));$('lora').dataset.signature=signature;}
        if($('lora').value!==selected)$('lora').value=selected;
        $('lora').title=selected||'None';
        $('lora-matches').textContent=terms.length?(matches.length?`${matches.length} / ${names.length} matches`:'No matching LoRAs'):`${names.length} LoRAs`;
    }
    function listenVoice(){
        if($('voice-listen').disabled||!clip)return;
        const player=$('voice-audio');player.src=new URL(`../foley/${folder}/${clip}/voice-preview/${$('voice_id').value}`,location.href).href;
        player.hidden=false;$('voice-listen-status').textContent='Loading sample…';void player.play().catch(()=>{});
    }
    function controls(){
        const active=['queued','running'].includes(value?.job?.state),locked=busy||blocked||active||!value||!supported;
        for(const id of ['save','prompt-generate',...fields,'instruction','prompt','speech'])$(id).disabled=locked;
        promptProfiles.sync();promptProfiles.lock(locked);
        $('fallback_enabled').disabled=locked||$('force_local').checked;
        const communitySupported=typeof value?.settings?.community_examples==='boolean';
        $('community_examples').disabled=locked||!communitySupported;
        $('civitai_examples').disabled=locked||typeof value?.settings?.civitai_examples!=='boolean'||!$('community_examples').checked;
        $('lora_manager_url').disabled=locked||!communitySupported||!$('community_examples').checked;
        $('community-hint').textContent=value&&(!communitySupported||typeof value.settings?.civitai_examples!=='boolean')?'Restart ComfyUI to enable tag matching and Civitai prompt research.':
            'Matches your clip’s tags across H3 LoRAs. Civitai also searches beyond cached examples using the saved Civitai API key.';
        const kitchenSupported=typeof value?.settings?.kitchen_attention==='boolean';
        $('kitchen_attention').disabled=locked||!kitchenSupported;
        $('kitchen-hint').textContent=value&&!kitchenSupported?'Restart ComfyUI to enable this switch.':'Remembered for this folder. Off uses ComfyUI’s default attention.';
        const speechDetectionSupported=typeof value?.settings?.speech_detection==='string';
        $('speech_detection').disabled=locked||!speechDetectionSupported;
        $('speech-detection-hint').textContent=value&&!speechDetectionSupported?'Restart ComfyUI to enable short-word recovery, then extract speech again.':
            'Detailed checks short overlapping audio windows for missed words. Review added words and timing before use. Reads locally; first use may download model weights. Timings are cached per model, language and detection mode.';
        $('mode').disabled=locked||!value?.modes;
        for(const id of ['profile','profile-name','profile-save'])$(id).disabled=locked||!profiles;
        for(const id of ['profile-apply','profile-update','profile-delete','profile-default'])$(id).disabled=locked||!profiles||!$('profile').value;
        $('profile-save').disabled||=!$('profile-name').value.trim();$('profile-update').disabled||=!$('profile-name').value.trim();
        $('profile-default').checked=!!$('profile').value&&profiles?.defaults[$('mode').value]===$('profile').value;
        $('profile-default-label').textContent='Default for '+modeLabel($('mode').value);
        if(value&&!profiles){$('profile-status').hidden=false;$('profile-status').textContent='Restart ComfyUI to enable saved text profiles.';}
        $('speech-field').hidden=$('mode').value==='foley'||timed();
        $('voice-panel').hidden=$('mode').value==='foley';
        $('voice_reference').disabled=locked||!voiceLibrary;
        const manualVoice=$('voice_reference').value==='selected',chosenVoice=voiceLibrary?.voices?.find(v=>v.key===$('voice_id').value);
        $('voice_reference').querySelector('option[value="selected"]').disabled=!Array.isArray(voiceLibrary?.voices);
        $('voice-picker').hidden=!manualVoice;
        $('voice-search').disabled=locked||!Array.isArray(voiceLibrary?.voices);
        $('voice_id').disabled=locked||!Array.isArray(voiceLibrary?.voices);
        $('voice-listen').disabled=busy||blocked||!chosenVoice;
        for(const id of ['voice-token','voice-refresh','voice-token-save','voice-token-forget'])$(id).disabled=busy||blocked||!voiceLibrary;
        $('voice-token-save').disabled||=!$('voice-token').value.trim();
        $('voice-token-forget').disabled||=voiceLibrary?.auth!=='saved';
        if(!busy)$('voice-status').textContent=$('voice-status').dataset.error||(!voiceLibrary?'Restart ComfyUI to enable voice references.':
            `${voiceLibrary.count||0} cached voices · `+({saved:'Dedicated HF token saved locally.',existing:'Using existing HF login.',missing:'Save an HF read token to access the private library.'})[voiceLibrary.auth]);
        const voiceJob=value?.job,voice=['generate','auto'].includes(voiceJob?.kind)?voiceJob.voice:null;
        $('voice-choice').textContent=active&&voice?`Request voice: ${voice.name}`:manualVoice?(chosenVoice?'Selected: '+chosenVoice.name:'Choose a voice below.'):$('voice_reference').value==='random'?'A new random voice for each take.':'Voice is described by the sound prompt.';
        $('prompt-voice').hidden=$('mode').value==='foley'||$('voice_reference').value==='none';
        const boundVoice=active&&voice?voice:manualVoice?chosenVoice:null;
        $('prompt-voice').textContent=boundVoice?`<Audio 1> = ${boundVoice.name}. The prompt uses this reference for (S1); H3 receives the audio sample at generation.`:manualVoice?'Choose a library voice to supply as <Audio 1> for (S1).':'<Audio 1> = one random library voice per take, shared by all segments. The prompt writer is told to use this reference for (S1).';
        const timingReady=value?.speech_timing_current&&value?.speech_timing?.lines?.length>0;
        $('view-transcript').hidden=!value?.speech_timing?.lines?.length;
        $('transcribe').disabled=locked||!value?.speech_timing_supported;
        const adopted=dialogue.lines.length>0&&dialogue.timing_id===value?.speech_timing?.id;
        $('timing-use').disabled=locked||!timingReady||adopted;
        $('timing-use').textContent=adopted?'Timings loaded':'Use these timings';
        $('timing-enabled').disabled=locked||!dialogue.lines.length||$('mode').value==='foley';
        $('dialogue-controls').hidden=$('mode').value==='foley';
        for(const id of ['wording','match-delivery','rewrite'])$(id).disabled=locked;
        $('rewrite-field').hidden=dialogue.wording!=='replace';
        for(const input of $('dialogue-lines').querySelectorAll('input,textarea'))input.disabled=locked||(input.tagName==='TEXTAREA'&&dialogue.wording!=='replace');
        for(const button of $('dialogue-lines').querySelectorAll('button'))button.disabled=busy||blocked;
        $('mode-hint').textContent=!value?.modes&&value?'Restart ComfyUI to enable voice modes.':{
            foley:'Physical sounds and ambience matching the clip.',
            inner_voice:'Private thoughts as off-screen voice-over, mixed with scene Foley and ambience. Describe the voice, language and sounds below, or request dry voice only.',
            voice:'Speech spoken aloud, mixed with scene Foley and ambience. Describe the voice, language and sounds below, or request dry voice only. This does not add lip sync.'
        }[$('mode').value];
        const missingVoice=($('mode').value==='foley'||$('voice_reference').value==='none')&&/<Audio\s+1>/i.test($('prompt').value);
        const stale=missingVoice||promptNeedsReview||JSON.stringify(promptContext)!==JSON.stringify(context());
        $('prompt-hint').hidden=!stale||!$('prompt').value.trim();
        $('prompt-hint').textContent=missingVoice?'This prompt mentions <Audio 1>. Enable a library voice or regenerate/edit the prompt without that reference.':'The direction, mode, words or timing changed. Generate a new prompt, or edit this prompt to match, before generating audio.';
        $('generate').textContent='Generate '+modeLabel($('mode').value);
        $('lora_strength').disabled=locked||!$('lora').value;
        $('lora-search').disabled=locked;
        const span=Number($('segment_seconds').value),segmentSupport=typeof value?.settings?.segment_seconds==='number';
        $('segment_seconds').disabled=locked||!segmentSupport;
        $('segment-hint').textContent=!segmentSupport&&value?'Restart ComfyUI to enable configurable segment length.':span===0?'Whole clip · no splitting. Longer spans use more memory.':`${span}-second segments with 0.5-second overlaps. Set 0 for the whole clip.`;
        const missing=Object.entries(capabilities?.models||{}).some(([key,names])=>!(key==='lora'&&(!$('lora').value||Number($('lora_strength').value)===0))&&!names.includes($(key).value));
        $('auto').disabled=locked||!value?.auto_supported||!capabilities?.available||missing||$('mode').value!=='foley'&&manualVoice&&!chosenVoice;
        $('auto-hint').textContent=value&&!value.auto_supported?'Restart ComfyUI to enable Auto Foley.':
            `${profiles?.items.find(p=>p.id===$('profile').value)?.name||'Current direction'} → transcript → prompt → ${modeLabel($('mode').value)}${$('mode').value==='foley'?'':dialogue.wording==='replace'?' · Replace words':' · Keep original words'}. Creates a take to preview.`;
        $('generate').disabled=locked||!capabilities?.available||missing||!$('prompt').value.trim()||stale;
        $('generate').disabled||=$('mode').value!=='foley'&&manualVoice&&!chosenVoice;
        const timingStale=timed()&&(!timingReady||dialogue.timing_id!==value?.speech_timing?.id);
        $('generate').disabled||=timingStale;$('prompt-generate').disabled||=timingStale;
        $('timing-hint').hidden=!value?.speech_timing?.lines?.length&&!dialogue.lines.length;
        $('timing-hint').textContent=timingStale?'Saved timings no longer match this video. Extract and load its speech again before generating a prompt.':
            timed()?`Generate prompt will use ${dialogue.lines.length} timed lines, original word timing and pauses. H3 receives the same line windows as guidance.`:
            dialogue.lines.length?($('mode').value==='foley'?'Speech timing is off in Foley mode. Choose Voice or Inner voice and enable Use timed dialogue to include it in the prompt.':'Speech timing is off. Enable Use timed dialogue to include it in the generated prompt.'):
            'Transcript available; speech timing is not yet used in the prompt. Choose Use these timings above, then Generate prompt.';
        $('generate').disabled||=segmentSupport&&(!$('segment_seconds').value||!Number.isFinite(span)||!(span===0||span>=1&&span<=3600));
        $('auto').disabled||=segmentSupport&&(!$('segment_seconds').value||!Number.isFinite(span)||!(span===0||span>=1&&span<=3600));
        $('model-refresh').disabled=busy||refreshingModels||refreshPending||!clip||!supported;
        $('stop').hidden=!active;$('stop').disabled=busy||value?.job?.cancel;
        $('stop').textContent=value?.job?.kind==='auto'?'Stop Auto Foley':value?.job?.kind==='transcribe'?'Stop extraction':value?.job?.settings?.segment_seconds===0?'Stop after generation':'Stop after segment';
        $('retry').hidden=!['interrupted','stopped','error'].includes(value?.job?.state);$('retry').disabled=busy||blocked;
        const isDefault=$('takes').value===(value?.selected||'');
        $('select').disabled=busy||blocked||!value||isDefault;
        $('select').textContent=isDefault?'Already the clip default':$('takes').value?'Set as clip default':'Restore original as default';
        $('default').textContent=value?'Current default: '+takeLabel(value.selected):'Loading current default…';
        $('summary').textContent=categoryTake?'Category audio: '+takeLabel(categoryTake):'Default: '+takeLabel(value?.selected);
        const take=value?.takes.find(t=>t.id===$('takes').value&&t.compatible),unavailable=!take||!value?.categories_supported;
        $('take-voice').hidden=!take?.voice;
        $('take-voice').textContent=take?.voice?'Voice reference: '+take.voice.name+' · '+take.voice.duration_seconds+' s sample.':'';
        const deleting=value?.takes.find(t=>t.id===pendingDelete);
        if(!deleting)pendingDelete=null;
        $('delete').disabled=busy||blocked||active||!take||!value?.delete_supported;
        $('delete').title=value&&!value.delete_supported?'Restart ComfyUI to enable take deletion.':'Delete the previewed take from this workspace';
        $('takes').disabled=busy||!!pendingDelete;
        $('delete-panel').hidden=!pendingDelete;
        $('delete-confirm').disabled=busy||blocked||active||!deleting;
        $('delete-cancel').disabled=busy;
        if(deleting)$('delete-message').textContent=`Delete ${takeLabel(deleting.id)} and its local generated audio and previews? `+
            (deleting.id===value.selected?'The clip default will return to Original soundtrack. ':'The clip default will stay unchanged. ')+
            (deleting.category_paths?.length?'Its extra category assignments will be removed: '+deleting.category_paths.join(', ')+'. ':'')+
            'The original video, scripts and other takes are kept. Previously uploaded copies are not deleted.';
        $('category').disabled=busy||blocked||unavailable;
        $('category-add').disabled=busy||blocked||unavailable||!$('category').value.trim();
        const paths=take?.category_paths||[],signature=JSON.stringify([take?.id,paths]);
        $('usage').textContent=!value?'Loading audio choices…':!take?(isDefault?'Original soundtrack is the clip default.':'Preview only · the clip default remains '+takeLabel(value.selected)+'.'):
            isDefault?'This take is the clip default'+(paths.length?' and is also used in: '+paths.join(', '):'')+'.':
            paths.length?'This take is used only in: '+paths.join(', ')+'. The clip default remains '+takeLabel(value.selected)+'.':
            'Preview only · this take is not applied to the clip or any category.';
        if($('categories').dataset.signature!==signature){
            $('categories').replaceChildren(...paths.map(path=>{const button=document.createElement('button');button.type='button';button.textContent=path+' ×';button.title='Remove this extra category; keep the take and clip default';button.onclick=()=>void classify(path,true);return button;}));
            $('categories').dataset.signature=signature;
        }
        for(const button of $('categories').children)button.disabled=busy||blocked||unavailable;
        $('category-hint').textContent=!take?'Select a generated take in Preview to add it to another category.':!value.categories_supported?'Restart ComfyUI to enable Foley categories.':'Hear this take in these extra categories. Adding one keeps the clip default unchanged and shares the same video and scripts.';
    }
    function playback(entry){
        const take=entry?.playback_foley??entry?.foley;
        const wanted=new Map((videos()||[]).map(video=>[video,take?media(entry.id,take):null]));
        for(const [video,record]of overlays)if(!wanted.get(video)||wanted.get(video)!==record.url){record.cleanup(wanted.has(video));overlays.delete(video);}
        for(const [video,url]of wanted){
            const src=video.getAttribute('src');let original=originals.get(video);
            if(!original||(!src?.includes(`/foley/${folder}/`)&&src!==original))originals.set(video,original=src);
            if(url&&!overlays.has(video))overlays.set(video,{url,cleanup:videoVariant(video,url,original,()=>message('Foley unavailable; playing the original soundtrack.',true))});
            else if(!url&&src!==original&&src?.includes(`/foley/${folder}/`))videoVariant(video,original,original);
        }
    }
    function preview(){
        speechPreview?.abort();speechPreview=null;
        previewCleanup?.(false);previewCleanup=null;
        const video=$('video');
        video.preload='none';
        if(!root.open||!clip){video.pause();video.removeAttribute('src');video.load();return;}
        const source=new URL(`../civitai/${folder}/local/${clip}`,location.href).href;
        const target=$('takes').value?media(clip,$('takes').value):source;
        if(video.getAttribute('src')!==target)previewCleanup=videoVariant(video,target,source,()=>message('This take could not be loaded. Playing the original soundtrack.',true));
    }
    function hearOriginal(start,end){
        previewCleanup?.(false);previewCleanup=null;speechPreview?.abort();speechPreview=new AbortController();
        const video=$('video'),url=new URL(`../civitai/${folder}/local/${clip}`,location.href).href,signal=speechPreview.signal;
        const play=()=>{video.currentTime=start/1000;void video.play().catch(()=>{});};
        video.addEventListener('timeupdate',()=>{if(video.currentTime>=end/1000)video.pause();},{signal});
        if(video.getAttribute('src')===url&&video.readyState)play();
        else{video.addEventListener('loadedmetadata',play,{once:true,signal});video.preload='metadata';video.src=url;video.load();}
    }
    function dialogueChanged(){dirty=true;$('dialogue-lines').dataset.signature=dialogueSignature();remember();controls();}
    function dialogueSignature(){return JSON.stringify([value?.speech_timing?.id,dialogue]);}
    function wordTimings(original){
        const detail=document.createElement('details'),summary=document.createElement('summary');summary.textContent='Original word timings';detail.append(summary);
        for(const word of original?.words||[]){const span=document.createElement('span');span.textContent=`${word.text.trim()} [${(word.start_ms/1000).toFixed(2)}–${(word.end_ms/1000).toFixed(2)}s]`;span.title=`Recognition confidence: ${Math.round(word.probability*100)}%`;detail.append(span,document.createTextNode(' '));}
        return detail;
    }
    function renderDialogue(){
        const timing=value?.speech_timing;
        $('transcript').hidden=!timing?.lines?.length;
        if($('transcript-lines').dataset.timing!==(timing?.id||'')){
            $('transcript-lines').dataset.timing=timing?.id||'';$('transcript-lines').replaceChildren();
            for(const row of timing?.lines||[]){
                const section=document.createElement('div');section.className='foley-transcript-line';
                const listen=document.createElement('button');listen.textContent=`▶ ${(row.start_ms/1000).toFixed(2)}–${(row.end_ms/1000).toFixed(2)} s`;listen.title='Hear this line in the original soundtrack';listen.onclick=()=>hearOriginal(row.start_ms,row.end_ms);
                const words=document.createElement('p');words.textContent=row.text;section.append(listen,words,wordTimings(row));$('transcript-lines').append(section);
            }
        }
        $('timing-status').textContent=!value?.speech_timing_supported?'Restart ComfyUI to enable original speech timing.':!timing?'Extract words and pauses from the original audio, then choose Use these timings.':
            `${timing.words.length} words · ${timing.lines.length} lines · ${timing.language||'language unknown'}. ${timing.note||''}${!value.speech_timing_current?' The original file changed; extract its speech again.':''}${dialogue.enabled&&dialogue.timing_id!==timing.id?' New timings available; Use these timings replaces the current line edits.':''}`;
        $('timing-enabled').checked=dialogue.enabled;$('wording').value=dialogue.wording;
        $('match-delivery').checked=dialogue.match_delivery;$('rewrite').value=dialogue.rewrite;
        const signature=dialogueSignature();if($('dialogue-lines').dataset.signature===signature)return;
        $('dialogue-lines').dataset.signature=signature;$('dialogue-lines').replaceChildren();
        const originals=new Map((timing?.id===dialogue.timing_id?timing.lines:[]).map(row=>[row.id,row]));
        for(const row of dialogue.lines){
            const original=originals.get(row.id),section=document.createElement('div');section.className='foley-dialogue-line';
            const top=document.createElement('div');top.className='controls';
            for(const [key,label] of [['start_ms','Start (s)'],['end_ms','End (s)']]){
                const field=document.createElement('label'),input=document.createElement('input');field.textContent=label+' ';
                input.type='number';input.min='0';input.step='0.01';input.value=(row[key]/1000).toFixed(3);input.dataset.field=key;
                input.oninput=()=>{dialogue.lines.find(line=>line.id===row.id)[key]=Math.round(input.valueAsNumber*1000);dialogueChanged();};field.append(input);top.append(field);
            }
            const listen=document.createElement('button');listen.textContent='Hear original';listen.onclick=()=>hearOriginal(original?.start_ms??row.start_ms,original?.end_ms??row.end_ms);top.append(listen);section.append(top);
            const words=document.createElement('p');words.textContent=original?.text||'Original transcript unavailable for these timings.';section.append(words);
            section.append(wordTimings(original));
            const label=document.createElement('label');label.className='foley-field';label.textContent='Replacement words · optional';
            const input=document.createElement('textarea');input.rows=2;input.maxLength=4000;input.value=row.text;input.placeholder='Exact replacement words, or leave empty to use Rewrite direction';input.oninput=()=>{dialogue.lines.find(line=>line.id===row.id).text=input.value;dialogueChanged();};label.append(input);label.hidden=dialogue.wording!=='replace';section.append(label);
            $('dialogue-lines').append(section);
        }
    }
    function show(incoming,initial=false){
        const previousTiming=value?.speech_timing?.id;
        value=incoming;capabilities=incoming.capabilities||capabilities;
        voiceLibrary=incoming.voice_library||voiceLibrary;
        profiles=incoming.profiles??null;profileChoices();
        let saved=null;
        if(initial)try{saved=JSON.parse(localStorage.getItem(`s3f-foley:${folder}:${clip}`));}catch{}
        const form=saved||(initial||!dirty?incoming:null);
        if(initial)canAutoProfile=!saved&&incoming.direction_saved===false&&!incoming.last_used_settings;
        if(incoming.direction_saved)canAutoProfile=false;
        for(const key of fields){
            if(key==='enable_thinking'||key==='fallback_enabled'||key==='force_local'||key==='community_examples'||key==='civitai_examples'){
                if(form)$(key).checked=form.settings?.[key]??incoming.settings[key]??(!['force_local','enable_thinking'].includes(key));
                continue;
            }
            if(key==='kitchen_attention'){
                if(form)$(key).checked=kitchenPreference??form.settings?.[key]??incoming.settings[key]??false;
                continue;
            }
            const selected=form?String(form.settings?.[key]??incoming.settings[key]??(key==='lora_manager_url'?'http://127.0.0.1:8189':key==='fallback_base_url'?'http://127.0.0.1:8002/v1':key==='lora_strength'?1:key==='segment_seconds'?8:key==='preview_megapixels'?.3:key==='speech_model'?'small':key==='speech_device'?'cuda':key==='speech_batch_size'?4:key==='speech_detection'?'detailed':key==='voice_reference'?'random':'')):$(key).value;
            if(key==='voice_id'){voiceChoices(selected);continue;}
            if(key==='lora'){loraChoices(selected);continue;}
            if(['megapixels','preview_megapixels'].includes(key)&&selected&&!Array.from($(key).options).some(option=>option.value===selected))$(key).add(new Option(Number(selected)===0?'Source size':`${selected} MP`,selected));
            const names=capabilities?.models?.[key];
            if(names){
                const options=names.map(name=>[name,name]);
                if(selected&&!names.includes(selected))options.push([selected,selected+' · unavailable']);
                const signature=JSON.stringify(options);
                if($(key).dataset.signature!==signature){$(key).replaceChildren(...options.map(([value,label])=>new Option(label,value)));$(key).dataset.signature=signature;}
            }
            if($(key).value!==selected)$(key).value=selected;
        }
        if(form){
            $('mode').value=formMode=form.mode??incoming.mode??'foley';$('speech').value=form.speech??incoming.speech??'';
            if(initial)$('profile').value=form.profile_id??incoming.profile_id??'';
            promptContext=form.prompt_context??{mode:'foley',speech:''};
            promptNeedsReview=form.prompt_needs_review??false;
            dialogue=structuredClone(form.dialogue??incoming.dialogue??emptyDialogue());
            $('instruction').value=form.instruction??incoming.instruction;$('prompt').value=form.prompt??incoming.prompt;
            if($('prompt').value.trimStart().startsWith('Use <Audio 1> as the voice identity and timbre reference for speaker (S1).'))syncVoicePrompt();
        }
        if(initial&&canAutoProfile)applyProfile(profiles?.items.find(p=>p.id===profiles.defaults[$('mode').value]),true);
        if(saved)dirty=true;
        const research=incoming.prompt_research;
        $('research').hidden=!research||research.status==='disabled';
        const researchSignature=JSON.stringify(research);
        if($('research').dataset.signature!==researchSignature){
            $('research').dataset.signature=researchSignature;
            const sources=research?.sources||[];
            $('research-summary').textContent=sources.length?`Community prompt examples · ${sources.length} consulted`:'Community prompt examples · none used';
            $('research-note').textContent=research?.note||(sources.length?'Original prompts consulted for wording; example audio was not assessed.':'No complete relevant examples were retrieved. Prompt written from the clip and your direction.');
            $('research-sources').replaceChildren(...sources.map(source=>{
                const row=document.createElement('p'),label=`${source.model?.name||'H3 example'}${source.creator?' · '+source.creator:''} · ${source.source||'community'}`;
                let url;try{url=new URL(source.source_url);}catch{}
                if(url&&['http:','https:'].includes(url.protocol)&&!url.username&&!url.password){
                    const link=document.createElement('a');link.textContent=label;link.href=url.href;link.target='_blank';link.rel='noopener noreferrer';row.append(link);
                }else row.textContent=label;
                const matched=source.relevance?.matched_tags||[];
                const reactions=Number(source.ranking?.score);
                const detail=[matched.length?`Matched: ${matched.slice(0,6).join(', ')}`:'Tags unavailable or no overlap',
                    Number.isFinite(reactions)?`${reactions} reactions`:''].filter(Boolean).join(' · ');
                const note=document.createElement('span');note.className='hint';note.textContent=` · ${detail}`;row.append(note);
                return row;
            }));
        }
        renderDialogue();
        if(incoming.speech_timing?.lines?.length&&(initial||previousTiming!==incoming.speech_timing.id)){
            $('timing-panel').open=true;$('transcript').open=dialogue.timing_id!==incoming.speech_timing.id;
        }
        const previous=$('takes').value,options=[new Option('Original soundtrack'+(!incoming.selected?' · clip default':''),''),...incoming.takes.filter(t=>t.compatible).map(t=>new Option(takeLabel(t.id)+(t.id===incoming.selected?' · clip default':''),t.id))];
        const signature=JSON.stringify(options.map(o=>[o.value,o.text]));
        if($('takes').dataset.signature!==signature){$('takes').replaceChildren(...options);$('takes').value=initial?(categoryTake||incoming.selected||''):options.some(o=>o.value===previous)?previous:incoming.selected||'';$('takes').dataset.signature=signature;preview();}
        const progress=incoming.job?.state==='complete'&&['generate','auto'].includes(incoming.job.kind)?'Soundtrack ready. Preview it, then choose where to use it.':incoming.job?.progress;
        message(dirty?'Unsaved direction or prompt.':progress||'Write a sound direction, then generate its prompt.',incoming.job?.state==='error');
        if(!capabilities?.available&&!incoming.job?.progress)message('H3 Foley models or the audio refinement sampler are unavailable. Check Models & prompt writer.',true);
        changed(clip,incoming.selected,incoming.takes.filter(t=>t.compatible&&t.category_paths?.length).map(t=>({take:t.id,category_paths:t.category_paths})));controls();
    }
    async function poll(refreshModels=false){
        if(!root.open||!clip||!supported||busy)return;
        if(polling){if(refreshModels){refreshPending=true;controls();}return;}
        const id=clip,version=generation;polling=true;refreshingModels=refreshModels;controls();
        try{const result=await request(id,'status',{models:refreshModels||!capabilities});if(id===clip&&version===generation)show(result,!value);}
        catch(error){if(id===clip)message(error.message,true);}finally{
            polling=false;refreshingModels=false;controls();
            if(refreshPending){refreshPending=false;void poll(true);}
        }
    }
    async function save(id=clip,body=draft()){
        const prior=pendingSaves.get(id)||Promise.resolve();
        const pending=prior.catch(()=>{}).then(()=>request(id,'save',body));pendingSaves.set(id,pending);
        try{
            const result=await pending;
            try{localStorage.removeItem(`s3f-foley:${folder}:${id}`);}catch{}
            if(id===clip&&JSON.stringify(body)===JSON.stringify(draft()))dirty=false;
            return result;
        }finally{if(pendingSaves.get(id)===pending)pendingSaves.delete(id);}
    }
    async function act(action){
        if(busy||!clip)return;const id=clip,version=generation,profile=$('profile').value;busy=true;controls();
        try{
            if(['save','prompt','generate','transcribe','auto'].includes(action)){const result=await save();if(id===clip)show(result);}
            if(action!=='save'){
                const result=await request(id,action,action==='select'?{take:$('takes').value||null}:{request_id:uuid(),...(action==='auto'?{profile_id:profile||null}:{})});
                if(id===clip&&version===generation)show(result);
            }
        }catch(error){if(id===clip)message(error.message,true);}finally{busy=false;controls();}
    }
    async function classify(category,remove=false){
        if(busy||blocked||!clip||!$('takes').value)return;
        const id=clip,version=generation,take=$('takes').value;busy=true;controls();
        try{
            const result=await request(id,'category',{take,category,remove});
            if(id===clip&&version===generation){if(!remove)$('category').value='';show(result);message(remove?'Extra category removed. Video, scripts and soundtrack kept.':'Extra category saved. The default soundtrack is unchanged.');}
        }catch(error){if(id===clip)message(error.message,true);}finally{busy=false;controls();}
    }
    async function deleteTake(){
        if(!pendingDelete||busy||blocked)return;
        const id=clip,version=generation,take=pendingDelete;busy=true;controls();
        try{
            const result=await request(id,'delete',{take});
            if(id===clip&&version===generation){pendingDelete=null;show(result);message('Take deleted from this workspace. Original video and scripts kept.');}
        }catch(error){if(id===clip)message(error.message,true);}finally{busy=false;controls();}
    }
    $('delete').onclick=()=>{pendingDelete=$('takes').value;controls();};
    $('voice-refresh').onclick=()=>void voiceAction('voice_refresh');
    $('voice-token-save').onclick=()=>void voiceAction('voice_token',{token:$('voice-token').value.trim()});
    $('voice-token-forget').onclick=()=>void voiceAction('voice_forget');
    $('voice-token').oninput=controls;
    $('voice-search').oninput=()=>{voiceChoices();controls();};
    $('voice-listen').onclick=listenVoice;
    $('voice-audio').oncanplay=()=>{$('voice-listen-status').textContent='';};
    $('voice-audio').onerror=()=>{if($('voice-audio').getAttribute('src'))$('voice-listen-status').textContent='Sample could not load. Check HF access or refresh the catalogue.';};
    $('profile').onchange=()=>{$('profile-name').value=profiles?.items.find(p=>p.id===$('profile').value)?.name||'';controls();};
    $('profile-name').oninput=controls;
    $('profile-apply').onclick=()=>applyProfile(profiles?.items.find(p=>p.id===$('profile').value));
    const profileBody=()=>({name:$('profile-name').value,instruction:$('instruction').value,speech:$('speech').value,rewrite:dialogue.rewrite});
    $('profile-save').onclick=()=>void profileAction('profile_save',profileBody());
    $('profile-update').onclick=()=>void profileAction('profile_save',{...profileBody(),id:$('profile').value});
    $('profile-delete').onclick=()=>void profileAction('profile_delete',{id:$('profile').value});
    $('profile-default').onchange=()=>void profileAction('profile_default',{mode:$('mode').value,id:$('profile-default').checked?$('profile').value:null});
    $('delete-cancel').onclick=()=>{pendingDelete=null;controls();};
    $('delete-confirm').onclick=()=>void deleteTake();
    $('category-add').onclick=()=>void classify($('category').value.trim());
    $('category').oninput=controls;
    $('category').onkeydown=event=>{if(event.key==='Enter'&&!$('category-add').disabled){event.preventDefault();$('category-add').click();}};
    $('save').onclick=()=>void act('save');$('prompt-generate').onclick=()=>void act('prompt');$('generate').onclick=()=>void act('generate');$('stop').onclick=()=>void act('stop');$('retry').onclick=()=>void act('retry');$('select').onclick=()=>void act('select');
    $('model-refresh').onclick=()=>void poll(true);
    $('auto').onclick=()=>{if(!$('auto').disabled)void act('auto');};
    $('transcribe').onclick=()=>void act('transcribe');
    $('view-transcript').onclick=()=>{$('timing-panel').open=true;$('transcript').open=true;$('transcript').scrollIntoView({block:'center',behavior:'smooth'});};
    $('timing-use').onclick=()=>{
        const timing=value?.speech_timing;if(!timing?.lines.length)return;
        dialogue={...dialogue,enabled:true,timing_id:timing.id,lines:timing.lines.map(row=>({id:row.id,start_ms:row.start_ms,end_ms:row.end_ms,text:''}))};
        if($('mode').value==='foley'){$('mode').value='voice';$('mode').dispatchEvent(new Event('change'));}
        dirty=true;renderDialogue();remember();controls();
        $('transcript').open=false;
    };
    $('timing-enabled').onchange=()=>{dialogue.enabled=$('timing-enabled').checked;dialogueChanged();};
    $('wording').onchange=()=>{dialogue.wording=$('wording').value;dirty=true;renderDialogue();remember();controls();};
    $('match-delivery').onchange=()=>{dialogue.match_delivery=$('match-delivery').checked;dialogueChanged();};
    $('rewrite').oninput=()=>{canAutoProfile=false;$('profile-status').hidden=true;dialogue.rewrite=$('rewrite').value;dialogueChanged();};
    $('takes').onchange=()=>{preview();controls();};
    $('mode').onchange=()=>{
        stopVoicePreview();
        const instruction=$('instruction').value,defaults=value?.modes;
        if(!instruction.trim()||instruction===defaults?.[formMode]?.instruction)$('instruction').value=defaults?.[$('mode').value]?.instruction||instruction;
        formMode=$('mode').value;syncVoicePrompt();dirty=true;remember();controls();
        if(canAutoProfile){
            $('instruction').value=defaults?.[formMode]?.instruction||'';$('speech').value='';
            $('profile').value=profiles?.defaults[formMode]||'';$('profile-status').hidden=true;
            applyProfile(profiles?.items.find(p=>p.id===$('profile').value),true);remember();controls();
        }
    };
    $('lora-search').oninput=()=>loraChoices();
    $('lora-search').onkeydown=event=>{
        if(event.key==='Escape'){event.preventDefault();event.stopPropagation();$('lora-search').value='';loraChoices();}
        else if(event.key==='ArrowDown'){event.preventDefault();$('lora').focus();}
    };
    for(const id of ['instruction','prompt','speech',...fields])$(id).addEventListener('input',()=>{
        if(id==='prompt'){promptContext=context();promptNeedsReview=false;}
        if(['instruction','speech','prompt'].includes(id))canAutoProfile=false;
        if(['instruction','speech'].includes(id))$('profile-status').hidden=true;
        if(id==='kitchen_attention'){kitchenPreference=$(id).checked;try{localStorage.setItem(kitchenKey,kitchenPreference?'on':'off');}catch{}}
        if(id==='voice_id'||id==='voice_reference'){stopVoicePreview();syncVoicePrompt();}
        if(id==='lora')loraChoices();
        dirty=true;remember();controls();
        if(id==='voice_reference'&&$(id).value==='selected'&&Array.isArray(voiceLibrary?.voices)&&!voiceLibrary.voices.length)void voiceAction('voice_refresh');
    });
    root.ontoggle=()=>{if(root.open){void poll();preview();}else{preview();stopVoicePreview();}};
    timer=setInterval(()=>void poll(),2500);
    window.addEventListener('pagehide',()=>{remember();clearInterval(timer);for(const record of overlays.values())record.cleanup(false);previewCleanup?.(false);});
    return {preload(id,data){if(data){preparedClips.set(id,data);while(preparedClips.size>4)preparedClips.delete(preparedClips.keys().next().value);}},render(entry,available,locked){
        supported=available;blocked=locked;root.hidden=!entry;
        const changedCategory=categoryTake!==entry?.playback_foley;categoryTake=entry?.playback_foley;
        const names=categories(),signature=JSON.stringify(names);
        if($('category-options').dataset.signature!==signature){$('category-options').replaceChildren(...names.map(name=>new Option(name,name)));$('category-options').dataset.signature=signature;}
        if(clip!==entry?.id){remember();stopVoicePreview();$('voice-search').value='';$('lora-search').value='';$('voice-token').value='';generation++;clip=entry?.id;value=null;dirty=false;canAutoProfile=false;promptNeedsReview=false;dialogue=emptyDialogue();$('profile-status').hidden=true;speechPreview?.abort();speechPreview=null;$('transcript').hidden=true;$('transcript-lines').replaceChildren();$('transcript-lines').dataset.timing='';$('timing-status').textContent='';$('dialogue-lines').replaceChildren();$('dialogue-lines').dataset.signature='';$('category').value='';previewCleanup?.(false);previewCleanup=null;$('video').pause();$('video').removeAttribute('src');$('video').load();$('takes').replaceChildren(new Option('Original soundtrack',''));$('takes').dataset.signature='';void poll();}
        else if(changedCategory&&value){$('takes').value=categoryTake||entry?.foley||'';preview();}
        if(clip&&!value&&preparedClips.has(clip)){const prepared=preparedClips.get(clip);preparedClips.delete(clip);show(prepared,true);}
        playback(entry);controls();
        if(entry&&!supported)message('Restart ComfyUI to enable Foley generation.');
    }};
}
