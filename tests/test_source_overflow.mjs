import assert from 'node:assert/strict';
import {test} from 'node:test';
import {clampActions,evaluate,rebuildAxis,validateReference,reduceActions,invertAxis} from '../assets/curve.mjs';
import {normalizeStrokes,smoothActions} from '../assets/curve-edit.mjs';
import {initializeTimeline,trackProject,copyTrackToMain,newTrack,assignTrack} from '../assets/timeline.mjs';
import {generatePattern,rememberPattern,removePattern} from '../assets/patterns.mjs';

function fixture() {
    const project={schema:'sam3d-funscript/1',metadata:{duration_ms:4000,image_motion:{signal_origin:0}},
        times_ms:[0,1000,2000,3000,4000],valid:[true,true,true,true,true],segments:[0,0,0,0,0],
        raw:[[-.2],[.2],[-.2],[.2],[-.2]],processed:[[-.2],[.2],[-.2],[.2],[-.2]],
        config:{target_anchor:'image_motion',target_person:0,max_gap_ms:1500,tolerance:0,
            axis_settings:{L0:{component:0,range:.2,center:50,invert:false}}},scripts:{},metrics:{}};
    project.scripts.L0=rebuildAxis(project,'L0');return project;
}
test('Clamping keeps flat output at the rails without changing ramp timing or source detail',()=>{
    const source=[{at:0,pos:50},{at:100,pos:150},{at:200,pos:150},{at:400,pos:-50},{at:600,pos:50}];
    const before=structuredClone(source),output=clampActions(source);
    assert.deepEqual(output,[{at:0,pos:50},{at:50,pos:100},{at:100,pos:100},{at:200,pos:100},
        {at:250,pos:100},{at:350,pos:0},{at:400,pos:0},{at:500,pos:0},{at:600,pos:50}]);
    for(let t=0;t<=600;t++)assert.equal(evaluate(output,t),Math.max(0,Math.min(100,evaluate(source,t))));
    assert.deepEqual(source,before);validateReference({actions:output});
    assert.throws(()=>validateReference({actions:source}));
    validateReference({actions:source},{unbounded:true});
    for(const pos of [Infinity,NaN,1.5,Number.MAX_SAFE_INTEGER+1])assert.throws(()=>clampActions([{at:0,pos}]));
    validateReference({actions:clampActions([{at:0,pos:1000},{at:1,pos:-1000}])});
});
test('High gain retains source extremes through initialization, reload, reassign and bounded Main copying',()=>{
    const project=fixture(),originalMain=structuredClone(project.scripts);
    assert.ok(project.scripts.L0.actions.every(p=>p.pos>=0&&p.pos<=100));
    const full=rebuildAxis(project,'L0',{unbounded:true});
    assert.deepEqual(full.actions.map(p=>p.pos),[-50,150,-50,150,-50]);
    initializeTimeline(project);const track=project.timeline.tracks[0];
    assert.deepEqual(track.curve_actions,full.actions);
    assert.deepEqual(project.scripts,originalMain,'opening changes no Main scripts');
    assert.deepEqual(trackProject(project,track).scripts.L0,full);
    const copy=JSON.parse(JSON.stringify(project));initializeTimeline(copy);
    assert.deepEqual(copy,project,'reopen does not remap an existing curve');
    const sourceBefore=structuredClone(track);
    copyTrackToMain(project,track,{whole:true});
    assert.deepEqual(track,sourceBefore);
    for(let t=0;t<=4000;t+=5)assert.equal(evaluate(project.scripts.L0.actions,t),Math.max(0,Math.min(100,evaluate(full.actions,t))));
    validateReference(project.scripts.L0);
    const extra=newTrack(project,track.source,'L0');assert.deepEqual(extra.curve_actions,full.actions);
    extra.curve_actions=[{at:0,pos:200}];assignTrack(project,extra,track.source,'L0');
    assert.deepEqual(extra.curve_actions,full.actions);
    // Older authored curves need explicit regeneration so opening cannot erase edits.
    const legacy=fixture();initializeTimeline(legacy);const old=legacy.timeline.tracks[0];
    delete old.curve_actions;old.edited=true;old.script.actions=[{at:0,pos:37},{at:4000,pos:63}];
    const saved=structuredClone(old);initializeTimeline(legacy);assert.deepEqual(old,saved);
});
test('Normalization, drift removal, smoothing, reduction and inversion use unclipped source peaks',()=>{
    const actions=Array.from({length:201},(_,i)=>({at:i*10,pos:Math.round(110+30*Math.sin(i*Math.PI/20))}));
    const original=structuredClone(actions),output=clampActions(actions);
    assert.equal(evaluate(output,500),100);assert.equal(evaluate(actions,500),140);
    for(const mode of ['level','drift']) {
        const fixed=normalizeStrokes(actions,{start:0,end:2000,mode,unbounded:true}).actions;
        assert.deepEqual(fixed.map(p=>p.at),actions.map(p=>p.at));
        assert.ok(fixed.find(p=>p.at===500).pos>fixed.find(p=>p.at===470).pos,'rounded peak is recovered instead of a flat top');
        assert.ok(fixed.find(p=>p.at===500).pos>fixed.find(p=>p.at===530).pos);
        validateReference({actions:clampActions(fixed)});
    }
    const partial=normalizeStrokes(actions,{start:300,end:1700,unbounded:true});
    assert.deepEqual(partial.actions.filter(p=>p.at<=300||p.at>=1700),actions.filter(p=>p.at<=300||p.at>=1700));
    const smoothed=smoothActions(actions,200,1800,80,[],{unbounded:true});
    assert.ok(Math.max(...smoothed.map(p=>p.pos))>100);
    const reduced=reduceActions(actions,{tolerance:1,unbounded:true}).actions;
    assert.ok(Math.max(...reduced.map(p=>p.pos))>100);
    const project=fixture();initializeTimeline(project);const data=trackProject(project,project.timeline.tracks[0]);
    assert.deepEqual(invertAxis(data,'L0').script.actions,data.scripts.L0.actions.map(p=>({...p,pos:100-p.pos})));
    assert.deepEqual(actions,original);
});
test('Source patterns preserve overflow and removal history stays valid when copied to Main',()=>{
    const project=fixture();initializeTimeline(project);const track=project.timeline.tracks[0],original=structuredClone(track.curve_actions);
    const result=generatePattern(original,0,4000,{shape:'Sine Wave',cycleMs:500,amplitude:50,center:90,unbounded:true});
    assert.ok(result.actions.some(p=>p.pos>100));
    track.patterns=rememberPattern([],original,0,4000,'Sine');
    track.curve_actions=result.actions;track.script.actions=clampActions(result.actions);
    copyTrackToMain(project,track,{whole:true});
    const main=project.timeline.main.L0;
    validateReference({actions:removePattern(project.scripts.L0.actions,main.patterns,main.patterns[0].id).actions});
    assert.deepEqual(removePattern(result.actions,track.patterns,track.patterns[0].id).actions,original);
    track.patterns=[{id:'empty',name:'empty',start:100,end:200,before:[]}];
    assert.doesNotThrow(()=>copyTrackToMain(project,track,{whole:true}));
});
