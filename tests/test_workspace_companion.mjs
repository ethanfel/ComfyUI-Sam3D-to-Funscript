// Exercise controller library sharing independently of editor/device queues.
import assert from 'node:assert/strict';
import {installLibrarySharing} from '../assets/workspace-companion.mjs';

const handlers = new Map(), calls = [], releases = [];
globalThis.window = {addEventListener(name, fn) {handlers.set(name, fn);}};
globalThis.document = {hidden:false, addEventListener(name, fn) {handlers.set(name, fn);}};
Object.defineProperty(globalThis, 'navigator', {value:{onLine:true}, configurable:true});
globalThis.fetch = async (url, options) => {
  calls.push({url, folder:JSON.parse(options.body).folder});
  await new Promise(resolve => releases.push(resolve));
  return {ok:true};
};
let folder = 'a'.repeat(32);
const share = installLibrarySharing(() => folder);
const first = share();
await Promise.resolve();assert.equal(calls.length, 1);
folder = 'b'.repeat(32);const second = share();
await Promise.resolve();assert.equal(calls.length, 1, 'Library writes are serialized');
releases.shift()();await first;await Promise.resolve();
assert.equal(calls.at(-1).folder, folder);releases.shift()();await second;
document.hidden=true;await share();assert.equal(calls.length, 2, 'A hidden app cannot change the library');
document.hidden=false;navigator.onLine=false;await share();assert.equal(calls.length, 2, 'Offline navigation needs no server');
navigator.onLine=true;handlers.get('online')();
await Promise.resolve();assert.equal(calls.length, 3);releases.shift()();await shareWhileHidden();
handlers.get('focus')();await Promise.resolve();assert.equal(calls.length, 4);releases.shift()();await shareWhileHidden();
document.hidden=false;handlers.get('visibilitychange')();await Promise.resolve();
assert.equal(calls.length, 5);releases.shift()();await shareWhileHidden();
assert(calls.every(row => row.url==='/sam3d_funscript/companion'));
console.log('PASS: app library sharing, serialized changes, focus/reconnect and offline navigation.');
async function shareWhileHidden() {document.hidden=true;await share();document.hidden=false;}
