// Background polling must not swallow an explicit Refresh or replace newer edits.
import assert from 'node:assert/strict';
import fs from 'node:fs';
const source=fs.readFileSync(new URL('../assets/folder.js',import.meta.url),'utf8');
const implementation=source.slice(source.indexOf('function refresh(force='),source.indexOf('function request(action,'));
const calls=[],shown=[];
const fetch=(url,options)=>new Promise((resolve,reject)=>calls.push({url,options,resolve,reject}));
const {refresh,edit}=new Function('fetch','shown',`
    const folder='test',location={href:'http://localhost/sam3d_funscript/assets/folder.html'};
    let listingRequest=null,listingGeneration=0,lastListingRefresh=0,listingPollToken='known',listingPollInFlight=false;
    const useListing=value=>{shown.push(value);listingGeneration++;};
    ${implementation}
    return {refresh,edit:()=>listingGeneration++};
`)(fetch,shown);
const answer=(call,status,value)=>call.resolve({status,ok:status===200,json:async()=>value});
let pending=refresh(false,{poll:true});
assert.equal(calls.at(-1).url.searchParams.get('poll'),'known');
answer(calls.at(-1),304);await pending;
assert.deepEqual(shown,[],'An unchanged poll must not rebuild the list or replace editor state');

pending=refresh(false,{poll:true});
const background=calls.at(-1),before=calls.length,manual=refresh();
assert.equal(calls.length,before,'Explicit Refresh waits for the active poll');
answer(background,304);await pending;await Promise.resolve();
assert.equal(calls.length,before+1,'Explicit Refresh still performs a full read after a no-change poll');
assert.equal(calls.at(-1).url.searchParams.has('poll'),false);
answer(calls.at(-1),200,{poll_token:'new',entries:[]});await manual;
assert.equal(shown.length,1);

pending=refresh(false,{poll:true});
assert.equal(calls.at(-1).url.searchParams.get('poll'),'new');
edit();answer(calls.at(-1),200,{poll_token:'stale',entries:['stale']});await pending;
assert.equal(shown.length,1,'A background response cannot undo a newer local update');
pending=refresh(false,{poll:true});
assert.equal(calls.at(-1).url.searchParams.get('poll'),'new','A discarded response cannot advance the poll token');
calls.at(-1).reject(new Error('Disconnected'));await assert.rejects(pending,/Disconnected/);
pending=refresh(true);
assert.equal(calls.at(-1).url.searchParams.get('refresh'),'1');
assert.equal(calls.at(-1).url.searchParams.has('poll'),false);
answer(calls.at(-1),200,{poll_token:'reconnected',entries:[]});await pending;
assert.equal(shown.length,2);
console.log('Folder polling: no-change skips rendering; explicit refresh, edit races and reconnect remain safe');
