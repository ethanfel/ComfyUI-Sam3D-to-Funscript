import assert from 'node:assert/strict';
import {test} from 'node:test';
import {evaluate} from '../assets/curve.mjs';
import {trackingGaps,heldTrackingGaps,repairTrackingGaps,repairSelectedMotion,rememberPattern,removePattern} from '../assets/patterns.mjs';
import {normalizeStrokes} from '../assets/curve-edit.mjs';
import {normalizationBoundaries,reductionBoundaries} from '../assets/timeline.mjs';

function fixture(losses=[[10800,11600]]) {
    const times=Array.from({length:1201},(_,i)=>i*10),valid=times.map(t=>!losses.some(([a,b])=>t>=a&&t<b));
    const segments=times.map(()=>0),truth=times.map(at=>({at,pos:Math.round(50+40*Math.sin(at/900*2*Math.PI))}));
    let previous=truth[0].pos;
    const actions=truth.map((p,i)=>({at:p.at,pos:valid[i]?(previous=p.pos):previous}));
    for(let i=1;i<times.length;i++)if(valid[i]&&!valid[i-1])actions.push({at:times[i]-1,pos:actions[i-1].pos});
    actions.sort((a,b)=>a.at-b.at);
    return {times,valid,segments,truth,actions,bounds:[0,12000]};
}
test('Repairs the held tail gap from previous cycles, preserving measured motion and endpoints',()=>{
    const f=fixture(),snapshot=JSON.stringify(f),gaps=trackingGaps(f.times,f.valid,f.segments,f);
    assert.deepEqual(gaps,[{start:10790,end:11600,contextBounds:[0,12000]}]);
    const result=repairTrackingGaps(f.actions,heldTrackingGaps(f.actions,gaps));
    assert.equal(result.repaired.length,1);assert.equal(result.skipped.length,0);
    const error=f.truth.filter(p=>p.at>10890&&p.at<11500).map(p=>Math.abs(evaluate(result.actions,p.at)-p.pos));
    assert.ok(error.reduce((a,b)=>a+b,0)/error.length<4);
    assert.deepEqual(result.actions.filter(p=>p.at<=10790||p.at>=11600),f.actions.filter(p=>p.at<=10790||p.at>=11600));
    assert.equal(JSON.stringify(f),snapshot);
    assert.equal(heldTrackingGaps(result.actions,gaps).length,0,'Repaired motion is not overwritten on a second click');
});
test('Observed flat holds, existing patterns, and edited movement are preserved',()=>{
    const f=fixture(),gaps=trackingGaps(f.times,f.valid,f.segments,f);
    assert.deepEqual(trackingGaps(f.times,f.valid.map(()=>true),f.segments,f),[]);
    assert.deepEqual(heldTrackingGaps(f.actions,gaps,[{start:11000,end:11500}]),[]);
    assert.deepEqual(heldTrackingGaps(f.truth,gaps),[]);
});
test('Context stops at losses, scene cuts, source bounds and previously inferred motion',()=>{
    const f=fixture([[3000,3800],[10800,11600]]);
    const gaps=trackingGaps(f.times,f.valid,f.segments,{...f,cuts:[5000],inferred:[{start_ms:9000,end_ms:10000}]});
    assert.deepEqual(gaps.map(g=>g.contextBounds),[[0,5000],[10000,12000]]);
    assert.equal(trackingGaps(f.times,f.valid,f.segments,{...f,cuts:[11200]}).length,1,'Never reconstruct across a scene cut');
    assert.equal(trackingGaps(f.times,f.valid,f.times.map(t=>t<11200?0:1),f).length,1,'Never reconstruct across source segments');
    assert.equal(trackingGaps(f.times,f.valid,f.segments,{bounds:[10900,12000]}).length,0,'A clipped gap cannot change motion outside the local-fit range');
});
test('Insufficient repetition and long gaps remain unchanged with an explanation',()=>{
    const f=fixture(),flat=f.actions.map(p=>({...p,pos:50}));
    for(const [actions,gaps] of [[flat,trackingGaps(f.times,f.valid,f.segments,f)],
        [f.actions,[{start:8000,end:12000,contextBounds:f.bounds}]]]){
        const result=repairTrackingGaps(actions,gaps);
        assert.equal(result.repaired.length,0);assert.equal(result.skipped.length,1);
        assert.equal(result.actions,actions);assert.ok(result.skipped[0].reason);
    }
});
test('Multiple repairs use the original evidence and retain unbounded source amplitudes',()=>{
    const f=fixture([[3000,3500],[10800,11600]]),gaps=trackingGaps(f.times,f.valid,f.segments,f);
    const actions=f.actions.map(p=>({...p,pos:(p.pos-50)*2+50}));
    const result=repairTrackingGaps(actions,gaps);
    assert.equal(result.repaired.length,2);
    assert.deepEqual(result.actions.filter(p=>gaps.every(g=>p.at<=g.start||p.at>=g.end)),actions.filter(p=>gaps.every(g=>p.at<=g.start||p.at>=g.end)));
    assert.ok(result.actions.some(p=>p.at>10790&&p.at<11600&&p.pos>100));
});

test('A slow hidden turn can be repaired before enough full cycles are visible',()=>{
    const times=Array.from({length:241},(_,i)=>1000+i*10),valid=times.map(t=>t<2000||t>=2580),segments=times.map(()=>0);
    const truth=times.map(at=>({at,pos:Math.round(50-40*Math.cos((at-2350)/2400*2*Math.PI))}));
    let last=truth[0].pos;const actions=truth.map((p,i)=>({at:p.at,pos:valid[i]?(last=p.pos):last}));
    actions.push({at:2579,pos:actions.find(p=>p.at===2570).pos});actions.sort((a,b)=>a.at-b.at);
    const gaps=trackingGaps(times,valid,segments,{bounds:[1000,3400]}),result=repairTrackingGaps(actions,heldTrackingGaps(actions,gaps));
    assert.equal(result.repaired.length,1);assert.equal(result.repaired[0].model,'local_motion');
    const error=truth.filter(p=>p.at>gaps[0].start&&p.at<gaps[0].end).map(p=>Math.abs(evaluate(result.actions,p.at)-p.pos));
    assert.ok(error.reduce((a,b)=>a+b,0)/error.length<4,'the hidden turn follows the neighboring velocities');
    assert.deepEqual(result.actions.filter(p=>p.at<=gaps[0].start||p.at>=gaps[0].end),actions.filter(p=>p.at<=gaps[0].start||p.at>=gaps[0].end));
});

test('Local fallback does not bridge a stationary side, noisy joins or an unsupported long turn',()=>{
    const times=Array.from({length:201},(_,i)=>i*10);
    for(const style of ['stationary','noise','long']){
        const actions=times.map(at=>({at,pos:at<700?50+20*Math.sin(at/130):(at<=1000?30:style==='stationary'?30:style==='noise'?30+20*Math.sin(at*2):30+20*Math.sin(at/130))}));
        const gap={start:700,end:style==='long'?1550:1000,contextBounds:[500,1200]};
        const result=repairTrackingGaps(actions,[gap]);assert.equal(result.repaired.length,0,style);assert.equal(result.actions,actions);
    }
});

test('Repair follows adjacent cycles when a later section has a different pace and amplitude',()=>{
    const truth=Array.from({length:601},(_,i)=>{const at=i*10;return {at,pos:Math.round(50+(at<3000?18*Math.sin((at-2200)/350*2*Math.PI):45*Math.sin((at-3000)/700*2*Math.PI)))};});
    const actions=truth.map(p=>({at:p.at,pos:p.at>2000&&p.at<2200?50:p.pos}));actions.push({at:2199,pos:50});actions.sort((a,b)=>a.at-b.at);
    const gap={start:2000,end:2200,contextBounds:[1900,6000]},result=repairTrackingGaps(actions,[gap]);
    assert.equal(result.repaired.length,1);
    assert.ok(Math.abs(evaluate(result.actions,2100)-32)<4,'the gap uses the nearby small strokes rather than the distant stronger rhythm');
    assert.deepEqual(result.actions.filter(p=>p.at<=2000||p.at>=2200),actions.filter(p=>p.at<=2000||p.at>=2200));
});

test('Fast same-direction boundary velocities do not introduce a false reversal into a short descent',()=>{
    const actions=Array.from({length:301},(_,i)=>{const at=i*10;return {at,pos:Math.round(at<=1000?150-at*.14:at<1580?10:at<=1780?-10-(at-1580)*.08:-26+(at-1780)*.03)};});
    const result=repairTrackingGaps(actions,[{start:1000,end:1580,contextBounds:[300,2300]}]);
    assert.equal(result.repaired.length,1);
    const inside=result.actions.filter(p=>p.at>=1000&&p.at<=1580);
    assert.ok(inside.every((p,i)=>!i||p.pos<=inside[i-1].pos));
});

function repairedProject() {
    const f=fixture([[4300,4500],[10800,11000],[11300,11400]]);
    f.actions=f.actions.map(p=>({...p,pos:Math.round(30+(p.pos-50)*.4)}));
    const gaps=trackingGaps(f.times,f.valid,f.segments,f);
    // Keep the first loss unrepaired to verify that cleanup still protects it.
    const repair=repairTrackingGaps(f.actions,gaps.slice(1));
    assert.equal(repair.repaired.length,2);
    const patterns=repair.repaired.reduce((list,g)=>rememberPattern(list,f.actions,g.start,g.end,'Repaired tracking gap'),[]);
    const data={metadata:{duration_ms:12000},config:{max_gap_ms:250,axis_settings:{L0:{}}},valid:f.valid,
        scripts:{L0:{actions:repair.actions}}};
    const track={id:'track_0',source:'source_0',axis:'L0',settings:{},script:data.scripts.L0,patterns};
    const project={...data,times_ms:f.times,segments:f.segments,timeline:{sources:[{id:track.source,geometry:'base',data}],
        tracks:[track],main:{L0:{patterns:structuredClone(patterns)}}}};
    return {project,track,gaps,actions:repair.actions};
}

test('Drift removal and normalization follow repaired strokes through their joins on source and Main',()=>{
    const {project,track,gaps,actions}=repairedProject(),before=JSON.stringify(project);
    for(const target of [track,null])for(const mode of ['drift','level']) {
        const clean=normalizeStrokes(actions,{start:0,end:12000,mode,protectedTimes:normalizationBoundaries(project,target,'L0')});
        // A continuous curve must get the same cleanup as one with no old loss
        // markers there. The still-unrepaired loss remains a real boundary.
        const expected=normalizeStrokes(actions,{start:0,end:12000,mode,protectedTimes:[4290,4300,4490,4500]});
        assert.deepEqual(clean.actions,expected.actions,`${mode} ${target?'source':'Main'}`);
        assert.deepEqual(clean.actions.map(p=>p.at),actions.map(p=>p.at));
        if(mode==='drift')for(const gap of gaps.slice(1))for(const at of [gap.start,gap.end])
            assert.ok(evaluate(clean.actions,at)>evaluate(actions,at)+12,'repair joins move with their surrounding baseline');
        for(let at=4290;at<=4500;at++)assert.equal(evaluate(clean.actions,at),evaluate(actions,at),'unrepaired hold stays intact');
        for(const at of [0,12000])assert.equal(evaluate(clean.actions,at),evaluate(actions,at));
    }
    assert.equal(JSON.stringify(project),before,'cleanup cannot change observations or repair restoration data');
    // Point reduction must still preserve repaired edges, unlike cleanup.
    assert.ok(reductionBoundaries(project,track,'L0').includes(gaps[1].start));
});

test('Repairs cannot hide scene cuts, source boundaries, other patterns or missing timestamps from cleanup',()=>{
    const {project,track,gaps}=repairedProject(),g=gaps[1];
    project.metadata.scene_cuts={times_ms:[g.start]};
    project.timeline.sources[0].data.metadata.processing_region={start_ms:g.start+10,end_ms:g.end-10};
    track.patterns.push({id:'other',name:'Sine Wave',start:g.start+30,end:g.end-30});
    const i=project.times_ms.indexOf(10900);project.segments[i]=1;
    project.times_ms[i+3]+=5;project.config.max_gap_ms=12;
    const boundaries=normalizationBoundaries(project,track,'L0',[g.end]);
    for(const at of [g.start,g.end,g.start+10,g.end-10,g.start+30,g.end-30,10890,10900,10910,10920,10935])
        assert.ok(boundaries.includes(at),`real boundary ${at} remains protected`);
});

test('Removing a saved repair restores the held gap and its cleanup boundaries',()=>{
    const {project,track,gaps,actions}=repairedProject();
    const restored=removePattern(actions,track.patterns,track.patterns[0].id);track.patterns=restored.patterns;
    const boundaries=normalizationBoundaries(project,track,'L0');
    for(const at of [gaps[1].start,10800,10990,gaps[1].end])assert.ok(boundaries.includes(at));
    assert.equal(heldTrackingGaps(restored.actions,gaps,track.patterns).length,2);
});

test('Manual selection repair removes extra reversals even without a recorded tracking loss',()=>{
    const truth=Array.from({length:1401},(_,i)=>({at:i*10,pos:Math.round(50+30*Math.cos(i*10/400*2*Math.PI))}));
    for(const start of [5100,6900,13100]){
        const end=start+200,actions=truth.map(p=>({...p,pos:p.at>start&&p.at<end?50+Math.round(12*Math.sin(p.at/25)):p.pos}));
        const before=structuredClone(actions),fixed=repairSelectedMotion(actions,start,end);
        assert.deepEqual(fixed.actions.filter(p=>p.at<=start||p.at>=end),actions.filter(p=>p.at<=start||p.at>=end));
        const error=truth.filter(p=>p.at>start&&p.at<end).map(p=>Math.abs(p.pos-evaluate(fixed.actions,p.at)));
        assert.ok(error.reduce((s,v)=>s+v,0)/error.length<4,'repaired cycle follows the surrounding rhythm');
        assert.deepEqual(actions,before);assert.equal(fixed.name,'Repaired selection');
        const records=rememberPattern([],actions,start,end,fixed.name);
        assert.deepEqual(removePattern(fixed.actions,records,records[0].id).actions,actions);
    }
    assert.throws(()=>repairSelectedMotion(truth,1000,5000),/short error/);
    assert.throws(()=>repairSelectedMotion(truth,1000,1300,{contextBounds:[1100,14000]}),/one uninterrupted section/);
    assert.throws(()=>repairSelectedMotion(truth.map(p=>({...p,pos:50})),1000,1300),/No repeating motion/);
});
