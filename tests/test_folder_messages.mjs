// Exercise the real request boundary with the same uncloneable Proxy values
// handed to the Folder window by reactive ComfyUI node properties.
import assert from 'node:assert/strict';
import fs from 'node:fs';
const source=fs.readFileSync(new URL('../assets/folder.js',import.meta.url),'utf8');
const requestSource=source.slice(source.indexOf('function request('),source.indexOf('async function loadPreset('));
const pending=new Map(),timers=new Map(),messages=[];
let sequence=0,failSend=false;
const reactive=value=>value&&typeof value==='object'?new Proxy(value,{get:(target,key)=>reactive(Reflect.get(target,key))}):value;
const versions={'neutral.funscript':'reviewed-hash'},current=reactive({id:'clip',script_versions:versions});
assert.throws(()=>structuredClone(current.script_versions),{name:'DataCloneError'});
const host={postMessage(message){
    if(failSend)throw new DOMException('Window unavailable','InvalidStateError');
    messages.push(structuredClone(message));
    const wait=pending.get(message.request);timers.delete(wait.timer);pending.delete(message.request);wait.resolve({ok:true});
}};
const deps={workflowHost:()=>host,current,folder:'folder',node:'9',client:'client',uuid:()=>String(++sequence),pending,location:{origin:'http://localhost'},
    setTimeout:callback=>{const id=++sequence;timers.set(id,callback);return id},clearTimeout:id=>timers.delete(id)};
const request=new Function(...Object.keys(deps),requestSource+'\nreturn request;')(...Object.values(deps));
for(const action of ['approve','civitai_approve']){
    assert.deepEqual(await request(action,'clip',reactive({replace:true,settings:{anchor:'pelvis'}})),{ok:true});
    assert.deepEqual(messages.at(-1).expected,versions);
    assert.equal(messages.at(-1).replace,true);
    assert.deepEqual(messages.at(-1).settings,{anchor:'pelvis'});
}
assert.deepEqual(await request('approve','clip',{expected:{},replace:true}),{ok:true});
assert.deepEqual(messages.at(-1).expected,{},'An explicitly reviewed empty snapshot is preserved');
await request('approve','another-clip');
assert.equal(messages.at(-1).expected,undefined,'Another clip cannot inherit this clip’s file snapshot');
failSend=true;
await assert.rejects(request('approve','clip',{replace:true}),{name:'InvalidStateError'});
assert.equal(pending.size,0,'A failed send must not retain a pending request');
assert.equal(timers.size,0,'A failed send must not leave a later timeout');
failSend=false;assert.deepEqual(await request('approve','clip',{replace:true}),{ok:true});
console.log('PASS: reactive approval metadata becomes cloneable JSON; expected hashes survive; failed sends clean up and allow retry.');
