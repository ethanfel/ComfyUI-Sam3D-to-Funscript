import assert from 'node:assert/strict';
import {bindProfiles,llmProfiles,profileControls} from '../assets/llm-profiles.mjs';

class Control extends EventTarget {value=''; checked=false; disabled=false;}
const controls=Object.fromEntries(['llm-profile','base_url','llm_model','force_local'].map(k=>[k,new Control()]));
const $=key=>controls[key];
let changed=0;
const selector=bindProfiles($,()=>{changed++;selector.sync();});
$('base_url').value='http://custom/v1';$('llm_model').value='existing-custom-model';selector.sync();
assert.equal($('llm-profile').value,'custom');
for(const profile of [...llmProfiles].reverse()){
    $('force_local').checked=true;
    $('llm-profile').value=profile.id;$('llm-profile').dispatchEvent(new Event('change'));
    assert.equal($('base_url').value,profile.base_url);
    assert.equal($('llm_model').value,profile.llm_model);
    assert.equal($('force_local').checked,false);
}
$('llm-profile').value='custom';$('llm-profile').dispatchEvent(new Event('change'));
assert.equal($('base_url').value,'http://custom/v1');assert.equal($('llm_model').value,'existing-custom-model');
assert.equal(changed,3);
selector.lock(true);assert.equal($('llm-profile').disabled,true);
assert.match(profileControls('test-'),/test-enable_thinking/);
assert.doesNotMatch(profileControls('test-'),/checked/);
console.log('PASS prompt profiles: endpoint/model pair, Fable restore, custom preservation, force-local bypass, thinking default, lock');
