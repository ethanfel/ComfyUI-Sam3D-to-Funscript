import assert from 'node:assert/strict';
import {test} from 'node:test';
import {sameVideoSource} from '../assets/editor-session.mjs';

test('Playback is preserved only for the same source file and known fingerprint',()=>{
    const source={path:'/videos/one.mp4',size:90000,mtime_ns:1780595540152825100};
    assert.equal(sameVideoSource(source,{...source}),true);
    assert.equal(sameVideoSource(source,{path:source.path}),true);
    assert.equal(sameVideoSource(source,{...source,path:'/videos/two.mp4'}),false);
    assert.equal(sameVideoSource(source,{...source,size:90001}),false);
    assert.equal(sameVideoSource(source,{...source,mtime_ns:source.mtime_ns+1000000}),false);
    assert.equal(sameVideoSource(null,source),false);
    assert.equal(sameVideoSource(source,null),false);
    assert.equal(sameVideoSource({},{}),false);
});

const {editorSession, editorContent} = await import('../assets/editor-session.mjs');
const fixture=()=>({schema:'sam3d-funscript/1',metadata:{source:{path:'neutral.mp4',size:100,mtime_ns:1000}},times_ms:[0,1000],
    config:{axis_settings:{L0:{center:50}}},scripts:{L0:{actions:[{at:0,pos:20},{at:1000,pos:80}]}},preview:{wide_layout:true},
    timeline:{version:1,sources:[{id:'source',data:{scripts:{L0:{actions:[{at:0,pos:20},{at:1000,pos:80}]}}}}],geometries:{},
        tracks:[{id:'track_0',source:'source',axis:'L0',locked:false,script:{actions:[{at:0,pos:20},{at:1000,pos:80}]}}],
        main:{L0:{source:'source',locked:false,regions:[]}},active:'main',selection:[0,0]}});

function harness(t) {
    const original=new Map(['location','document','window','BroadcastChannel','fetch','setTimeout','clearTimeout'].map(key=>[key,Object.getOwnPropertyDescriptor(globalThis,key)]));
    const channels=[],state={revision:1,output:'fixture',project:fixture()};
    let beforeRead, beforePost, posts=0, downloads=[], nextTimer=0;const timers=new Map(),reads=[];
    globalThis.location={search:'?session='+ 'a'.repeat(32)};
    globalThis.document={getElementById:()=>null};
    const listeners=new Map();
    globalThis.window={addEventListener:(name,fn)=>{const list=listeners.get(name)||[];list.push(fn);listeners.set(name,list);},
        dispatchEvent:event=>{for(const fn of listeners.get(event.type)||[])fn(event);}};
    globalThis.setTimeout=(callback,ms)=>{const id=++nextTimer;timers.set(id,{callback,ms});return id;};
    globalThis.clearTimeout=id=>timers.delete(id);
    globalThis.BroadcastChannel=class {constructor(){channels.push(this)}postMessage(data){this.messages??=[];this.messages.push(data);}};
    globalThis.fetch=async (url,options)=>{
        if(options.method==='POST'){
            posts++;const body=JSON.parse(options.body);await beforePost?.(body);
            if(body.revision!==state.revision)return new Response('Another editor changed this project.',{status:409});
            state.revision++;state.project=body.project;return Response.json({revision:state.revision});
        }
        await beforeRead?.();const etag='"revision-'+state.revision+'"';
        const unchanged=options.headers?.['If-None-Match']===etag;
        reads.push({etag:options.headers?.['If-None-Match'],status:unchanged?304:200});
        return unchanged?new Response(null,{status:304}):Response.json(structuredClone(state),{headers:{ETag:etag}});
    };
    t.after(()=>{for(const [key,descriptor]of original)if(descriptor)Object.defineProperty(globalThis,key,descriptor);else delete globalThis[key];});
    function editor(options={}){
        let project=null;const messages=[],recoveries=[];
        const session=editorSession({install:data=>{project=data},snapshot:()=>project,status:message=>messages.push(message),recovery:value=>recoveries.push(value),
            downloadDraft:json=>{downloads.push(JSON.parse(json))},waiting:()=>{project=null},...options});
        return {session,channel:channels.at(-1),messages,recoveries,get project(){return project}};
    }
    return {state,editor,downloads,timers,reads,async retry(){const [id,timer]=timers.entries().next().value;timers.delete(id);await timer.callback();},get posts(){return posts},set beforeRead(fn){beforeRead=fn},set beforePost(fn){beforePost=fn}};
}

test('Unchanged drafts revalidate without a project body; changed curves and recovery still load',async t=>{
    const h=harness(t),validations=[];let unavailable=false;
    const a=h.editor({validate:async project=>{validations.push(project);return unavailable?'Different timeline source':null;}});
    await a.session.load();const original=a.project;
    await window.s3fUpdate();
    assert.equal(h.reads.at(-1).status,304);assert.equal(a.project,original);assert.equal(validations.at(-1),original);
    h.state.revision++;h.state.project.scripts.L0.actions[0].pos=61;
    await window.s3fUpdate();assert.equal(h.reads.at(-1).status,200);assert.equal(a.project.scripts.L0.actions[0].pos,61);
    unavailable=true;await window.s3fUpdate();assert.equal(a.project,null,'Timeline ownership is checked even after a 304');
    unavailable=false;await window.s3fUpdate();assert.equal(h.reads.at(-1).status,200);assert.equal(a.project.scripts.L0.actions[0].pos,61);
    changeCurve(a,42);await a.session.flush();await window.s3fUpdate();
    assert.equal(h.reads.at(-1).status,200,'Saves invalidate the accepted server ETag');
    await window.s3fUpdate();assert.equal(h.reads.at(-1).status,304);
    assert.equal(a.project.scripts.L0.actions[0].pos,42);
});

const changeCurve=(editor,value)=>{editor.project.scripts.L0.actions[0].pos=value;editor.session.changed()};

test('View-only conflicts adopt newer curves and retain the local selection',async t=>{
    const h=harness(t),a=h.editor(),b=h.editor();await a.session.load();await b.session.load();
    changeCurve(a,42);await a.session.flush();
    b.project.timeline.active='track_0';b.project.timeline.selection=[100,800];b.project.preview.wide_layout=false;b.session.changed();
    await b.session.flush();
    assert.equal(b.project.scripts.L0.actions[0].pos,42);assert.equal(h.state.project.scripts.L0.actions[0].pos,42);
    assert.deepEqual(b.project.timeline.selection,[100,800]);assert.equal(b.project.preview.wide_layout,false);
    assert.equal(b.recoveries.at(-1),null);
});

test('An authored edit retries over a simultaneous layout-only save',async t=>{
    const h=harness(t),a=h.editor(),b=h.editor();await a.session.load();await b.session.load();
    a.project.timeline.tracks[0].collapsed=true;a.session.changed();changeCurve(b,37);
    await Promise.all([a.session.flush(),b.session.flush()]);
    assert.equal(h.state.project.scripts.L0.actions[0].pos,37);assert.equal(b.recoveries.at(-1),null);
});

test('Competing curve edits keep both versions intact until explicit recovery',async t=>{
    const h=harness(t),a=h.editor(),b=h.editor();await a.session.load();await b.session.load();
    changeCurve(a,42);changeCurve(b,37);await a.session.flush();
    await assert.rejects(b.session.flush(),/Another editor/);
    assert.equal(h.state.project.scripts.L0.actions[0].pos,42);assert.equal(b.project.scripts.L0.actions[0].pos,37);
    assert.ok(b.recoveries.at(-1));
    // The failed tab explicitly backs up its complete draft before loading.
    await b.session.recover();
    assert.equal(h.downloads[0].scripts.L0.actions[0].pos,37);assert.equal(b.project.scripts.L0.actions[0].pos,42);
    assert.equal(h.state.project.scripts.L0.actions[0].pos,42);assert.equal(b.recoveries.at(-1),null);
    changeCurve(b,60);await b.session.flush();assert.equal(h.state.project.scripts.L0.actions[0].pos,60);
});

test('A temporary connection failure can be retried without reloading or losing edits',async t=>{
    const h=harness(t),a=h.editor();await a.session.load();changeCurve(a,35);
    h.beforePost=()=>{throw Error('Connection interrupted')};await assert.rejects(a.session.flush(),/Connection/);
    h.beforePost=null;await a.session.flush();assert.equal(h.state.project.scripts.L0.actions[0].pos,35);assert.equal(a.recoveries.at(-1),null);
});

test('A lost acknowledgement recognizes the already-saved draft',async t=>{
    const h=harness(t),a=h.editor();await a.session.load();changeCurve(a,35);
    h.beforePost=body=>{h.state.project=body.project;h.state.revision++;h.beforePost=null;throw Error('Connection interrupted')};
    await assert.rejects(a.session.flush(),/Connection/);await a.session.flush();
    assert.equal(h.state.project.scripts.L0.actions[0].pos,35);assert.equal(a.recoveries.at(-1),null);
});

test('Edits made while conflict recovery reads the server are never discarded',async t=>{
    const h=harness(t),a=h.editor();await a.session.load();a.project.preview.wide_layout=false;a.session.changed();
    h.state.project.scripts.L0.actions[0].pos=42;h.state.revision++;
    h.beforeRead=()=>{changeCurve(a,37);h.beforeRead=null};
    await assert.rejects(a.session.flush(),/Another editor/);
    assert.equal(a.project.scripts.L0.actions[0].pos,37);assert.equal(h.state.project.scripts.L0.actions[0].pos,42);
});

test('Source switches load automatically only when the local draft has no authored edits',async t=>{
    const h=harness(t),a=h.editor(),b=h.editor();await a.session.load();await b.session.load();
    a.project.preview.wide_layout=false;a.session.changed();changeCurve(b,37);
    h.state.project.metadata.source.path='other.mp4';h.state.revision++;
    await a.session.flush();assert.equal(a.project.metadata.source.path,'other.mp4');
    await assert.rejects(b.session.flush(),/Another editor/);
    assert.equal(b.project.metadata.source.path,'neutral.mp4');assert.equal(h.state.project.scripts.L0.actions[0].pos,20);
});

test('Locks, source geometry, anchor calibration and changed inference remain protected',async t=>{
    const h=harness(t),a=h.editor();await a.session.load();changeCurve(a,37);
    h.state.project.timeline.main.L0.locked=true;h.state.revision++;
    await assert.rejects(a.session.flush(),/Another editor/);assert.equal(h.state.project.timeline.main.L0.locked,true);
    const base=fixture(),content=editorContent(base);
    for(const edit of [p=>p.times_ms.push(2000),p=>p.config.axis_settings.L0.center=30,p=>p.timeline.tracks[0].locked=true,p=>p.timeline.sources[0].data.scripts.L0.actions[0].pos=99]){
        const copy=structuredClone(base);edit(copy);assert.notEqual(editorContent(copy),content);
    }
});

test('Rerun preparation recovers a harmless stale view instead of blocking the workflow',async t=>{
    const h=harness(t),a=h.editor();await a.session.load();a.project.timeline.active='track_0';a.session.changed();
    h.state.project.scripts.L0.actions[0].pos=42;h.state.revision++;
    a.channel.onmessage({data:{type:'prepare-run',request:'run-1'}});
    for(let i=0;i<100&&!a.channel.messages.some(m=>m.type==='prepared');i++)await new Promise(resolve=>setImmediate(resolve));
    const prepared=a.channel.messages.find(m=>m.type==='prepared');assert.ok(prepared);assert.equal(prepared.error,undefined);
    assert.equal(a.project.scripts.L0.actions[0].pos,42);
});

test('Recovery includes edits made during the read and does not replace a draft on read failure',async t=>{
    const h=harness(t),a=h.editor();await a.session.load();changeCurve(a,35);
    h.beforeRead=()=>{throw Error('Disconnected')};await assert.rejects(a.session.recover(),/Disconnected/);
    assert.equal(a.project.scripts.L0.actions[0].pos,35);assert.equal(h.downloads.length,0);
    h.beforeRead=()=>{changeCurve(a,44);h.beforeRead=null};await a.session.recover();
    assert.equal(h.downloads[0].scripts.L0.actions[0].pos,44);assert.equal(a.project.scripts.L0.actions[0].pos,20);
});

test('A server restart retries pending edits automatically and clears recovery after reconnect',async t=>{
    const h=harness(t),a=h.editor();await a.session.load();changeCurve(a,35);
    h.beforePost=()=>{throw new TypeError('Failed to fetch')};
    await assert.rejects(a.session.flush(),/Failed to fetch/);
    assert.equal(h.timers.size,1);assert.match(a.messages.at(-1),/retrying/);
    // The restored server has a newer export revision but the same curves.
    h.beforePost=null;h.state.revision++;
    await h.retry();assert.equal(h.state.project.scripts.L0.actions[0].pos,35);
    assert.equal(a.recoveries.at(-1),null);assert.equal(h.timers.size,0);
});

test('Reconnection tolerates reordered JSON and automatic marker updates while preserving authored changes',async t=>{
    const h=harness(t),a=h.editor();await a.session.load();changeCurve(a,35);
    h.state.project=Object.fromEntries(Object.entries(h.state.project).reverse());
    h.state.project.metadata.scene_cuts={times_ms:[250,500]};h.state.revision++;
    await a.session.flush();
    assert.equal(h.state.project.scripts.L0.actions[0].pos,35);
    assert.deepEqual(h.state.project.metadata.scene_cuts.times_ms,[250,500]);
});

test('An older tab with only refreshed marker data loads the new saved curves',async t=>{
    const h=harness(t),a=h.editor();await a.session.load();
    a.project.metadata.scene_cuts={times_ms:[500]};
    a.project.timeline.tracks[0].metrics={actions:2};a.session.changed();
    h.state.project.scripts.L0.actions[0].pos=42;h.state.revision++;
    await a.session.flush();assert.equal(a.project.scripts.L0.actions[0].pos,42);
});

test('The backend region identity migration does not strand a retained tab',async t=>{
    const h=harness(t);
    Object.assign(h.state.project.timeline.sources[0].data,{metadata:{processing_region:{id:'region-1'}},config:{target_anchor:'pelvis'}});
    h.state.project.timeline.latest={project_0:'source'};
    const a=h.editor();await a.session.load();changeCurve(a,35);
    h.state.project.timeline.sources[0].input='region:region-1:pelvis';
    h.state.project.timeline.latest={'region:region-1:pelvis':'source'};h.state.revision++;
    await a.session.flush();assert.equal(h.state.project.scripts.L0.actions[0].pos,35);
});

test('Real curve conflicts never schedule an automatic overwrite',async t=>{
    const h=harness(t),a=h.editor();await a.session.load();changeCurve(a,35);
    h.state.project.scripts.L0.actions[0].pos=42;h.state.revision++;
    await assert.rejects(a.session.flush(),/Another editor/);assert.equal(h.timers.size,0);
});

test('Edits made after a lost save acknowledgement resume on top of that saved draft',async t=>{
    const h=harness(t),a=h.editor();await a.session.load();changeCurve(a,35);
    h.beforePost=body=>{h.state.project=body.project;h.state.revision++;h.beforePost=null;throw new TypeError('Failed to fetch')};
    await assert.rejects(a.session.flush(),/Failed to fetch/);
    changeCurve(a,36);await h.retry();
    assert.equal(h.state.project.scripts.L0.actions[0].pos,36);assert.equal(a.recoveries.at(-1),null);
});

test('A new Timeline video waits without restoring or overwriting the previous editor session',async t=>{
    const h=harness(t);let reason='new.mp4 has no motion result yet';
    const a=h.editor({validate:async()=>reason});await a.session.load(()=>{throw Error('Must not use a stale project fallback')});
    assert.equal(a.project,null);assert.equal(h.posts,0);assert.match(a.messages.at(-1),/new.mp4/);
    reason=null;await window.s3fUpdate();assert.equal(a.project.metadata.source.path,'neutral.mp4');
    changeCurve(a,42);reason='another.mp4 has no motion result yet';
    await window.s3fUpdate();assert.equal(a.project,null);assert.equal(h.state.project.scripts.L0.actions[0].pos,42,'Flush the previous draft before hiding it');
    const posts=h.posts;a.session.changed();await a.session.flush();assert.equal(h.posts,posts,'Waiting must not write an empty project');
    reason=null;await window.s3fUpdate();assert.equal(a.project.scripts.L0.actions[0].pos,42,'Reopening the prior video also works without a newer revision');
    reason='new.mp4 has no motion result yet';await window.s3fUpdate();
    h.state.project=fixture();h.state.project.metadata.source.path='new.mp4';h.state.revision++;reason=null;
    await window.s3fUpdate();assert.equal(a.project.metadata.source.path,'new.mp4');assert.equal(a.project.scripts.L0.actions[0].pos,20);
});

test('An edit made while checking the Timeline is kept until the next refresh',async t=>{
    const h=harness(t);let validate=async()=>null;
    const a=h.editor({validate:p=>validate(p)});await a.session.load();
    validate=async()=>{changeCurve(a,37);return 'new.mp4 has no motion result yet'};
    await window.s3fUpdate();assert.equal(a.project.scripts.L0.actions[0].pos,37);
    validate=async()=> 'new.mp4 has no motion result yet';await window.s3fUpdate();
    assert.equal(a.project,null);assert.equal(h.state.project.scripts.L0.actions[0].pos,37);
});

test('Prefetched editors stay read-only until promoted and revalidate newer drafts',async t=>{
    const h=harness(t);window.frameElement={dataset:{prefetch:'true'}};
    const a=h.editor();await a.session.load();changeCurve(a,99);await a.session.flush();
    assert.equal(h.posts,0);assert.equal(h.timers.size,0);
    a.channel.onmessage({data:{type:'prepare-run',request:'test'}});
    assert.equal(a.channel.messages?.length||0,0,'Preload does not participate in workflow saves');
    h.state.revision++;h.state.project.scripts.L0.actions[0].pos=46;
    await window.s3fUpdate();assert.equal(a.project.scripts.L0.actions[0].pos,46);
    delete window.frameElement.dataset.prefetch;
    changeCurve(a,71);await a.session.flush();assert.equal(h.posts,1);
    assert.equal(h.state.project.scripts.L0.actions[0].pos,71);
});

test('Prefetch never creates a missing editor draft',async t=>{
    const h=harness(t);window.frameElement={dataset:{prefetch:'true'}};
    globalThis.fetch=async()=>Response.json(null);
    let fallback=false;const a=h.editor();await a.session.load(()=>{fallback=true;return fixture()});
    assert.equal(fallback,false);assert.equal(a.project,null);assert.equal(h.posts,0);
});

test('Edits on different source tracks save together without losing the new detection',async t=>{
    const h=harness(t),second=structuredClone(h.state.project.timeline.tracks[0]);second.id='track_1';h.state.project.timeline.tracks.push(second);
    const a=h.editor(),b=h.editor();await a.session.load();await b.session.load();
    a.project.timeline.tracks[0].script.actions[0].pos=43;a.project.manual_edits=true;a.session.changed();
    b.project.timeline.tracks[1].script.actions[0].pos=36;b.project.manual_edits=true;b.session.changed();
    await a.session.flush();await b.session.flush();
    assert.equal(h.state.project.timeline.tracks[0].script.actions[0].pos,43);
    assert.equal(h.state.project.timeline.tracks[1].script.actions[0].pos,36);
    assert.equal(b.project.timeline.tracks[0].script.actions[0].pos,43);assert.equal(b.recoveries.at(-1),null);
});

test('A new detection can arrive while an unchanged older source track is being edited',async t=>{
    const h=harness(t),a=h.editor();await a.session.load();
    a.project.timeline.tracks[0].script.actions[0].pos=38;a.session.changed();
    const source=structuredClone(h.state.project.timeline.sources[0]);source.id='new_detection';h.state.project.timeline.sources.push(source);
    h.state.project.timeline.latest={new:source.id};
    const track=structuredClone(h.state.project.timeline.tracks[0]);track.id='track_1';track.source=source.id;h.state.project.timeline.tracks.push(track);
    h.state.project.scripts.L0.actions[0].pos=60;h.state.revision++;
    await a.session.flush();
    assert.equal(a.project.timeline.tracks.length,2);assert.equal(a.project.timeline.tracks[0].script.actions[0].pos,38);
    assert.equal(h.state.project.scripts.L0.actions[0].pos,60);assert.equal(a.project.scripts.L0.actions[0].pos,60);
    assert.equal(a.recoveries.at(-1),null);
});

test('Source-track rebasing refuses competing curves, changed locks and replaced geometry',async t=>{
    const h=harness(t);
    for(const update of [p=>p.timeline.tracks[0].script.actions[0].pos=70,p=>p.timeline.tracks[0].locked=true,
        p=>p.timeline.sources[0].data.scripts.L0.actions[0].pos=91,p=>p.times_ms.push(2000)]){
        h.state.project=fixture();h.state.project.timeline.sources[0].geometry='base';h.state.revision++;
        const a=h.editor();await a.session.load();a.project.timeline.tracks[0].script.actions[0].pos=38;a.session.changed();
        update(h.state.project);h.state.revision++;
        await assert.rejects(a.session.flush(),/Another editor/);
        assert.equal(a.project.timeline.tracks[0].script.actions[0].pos,38);assert.ok(a.recoveries.at(-1));
    }
});

test('A split arriving during a refresh is read again before refresh finishes',async t=>{
    const h=harness(t);let split=false;
    const a=h.editor({validate:async()=>{
        if(split){split=false;h.state.revision++;h.state.project.timeline.tracks.push({...structuredClone(h.state.project.timeline.tracks[0]),id:'split_child'});void window.s3fUpdate();}
        return null;
    }});
    await a.session.load();h.state.revision++;split=true;
    await window.s3fUpdate();
    assert.equal(a.project.timeline.tracks.length,2);assert.equal(window.s3fEditorRevision(),h.state.revision);
});

test('Opening Motion Studio after applying a split refreshes the saved tracks',async t=>{
    const h=harness(t),a=h.editor();await a.session.load();
    h.state.revision++;h.state.project.timeline.tracks.push({...structuredClone(h.state.project.timeline.tracks[0]),id:'split_child'});
    window.dispatchEvent(new Event('s3f-editor-visible'));
    for(let i=0;i<50&&a.project.timeline.tracks.length!==2;i++)await new Promise(resolve=>setImmediate(resolve));
    assert.equal(a.project.timeline.tracks.length,2);assert.equal(h.posts,0);
});
