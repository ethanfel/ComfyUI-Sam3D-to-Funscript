export const llmProfiles = [
    {id:'fable', label:'Fable (default)', base_url:'http://192.168.1.12:8000/v1', llm_model:'qwen3.8-27b-twin-turbo-ultra'},
    {id:'turbo_brilliance', label:'Turbo Brilliance — Flash-Next', base_url:'http://192.168.1.12:18000/v1', llm_model:'qwen3.8-flash-next-turbo-brilliance', context_limit:262144},
];

export function profileControls(prefix) {
    return `<label>Prompt model<select id="${prefix}llm-profile" data-lock>${llmProfiles.map(p=>`<option value="${p.id}" title="${p.context_limit?`${p.context_limit} tokens total, including input and output`:p.label}">${p.label}</option>`).join('')}<option value="custom">Custom endpoint & model</option></select></label>
    <label><input id="${prefix}enable_thinking" type="checkbox" data-setting data-lock> Enable thinking for prompt requests</label>`;
}

export function bindProfiles($, changed) {
    const picker=$('llm-profile');
    let custom=null;
    function sync() {
        picker.value=llmProfiles.find(p=>p.base_url===$('base_url').value.replace(/\/$/,'')&&p.llm_model===$('llm_model').value)?.id||'custom';
        if(picker.value==='custom')custom={base_url:$('base_url').value,llm_model:$('llm_model').value};
    }
    picker.addEventListener('change',()=>{
        const profile=picker.value==='custom'?custom:llmProfiles.find(p=>p.id===picker.value);
        if(profile){
            $('base_url').value=profile.base_url;
            $('llm_model').value=profile.llm_model;
            // A selected main profile must not be silently bypassed by this switch.
            $('force_local').checked=false;
            changed();
        }
    });
    for(const key of ['base_url','llm_model'])$(key).addEventListener('input',sync);
    return {sync, lock:disabled=>{picker.disabled=disabled;}};
}
