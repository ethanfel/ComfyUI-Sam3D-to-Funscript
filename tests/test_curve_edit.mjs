import assert from 'node:assert/strict';
import {test} from 'node:test';
import {smoothActions,normalizeStrokes,deleteSelectedPoints} from '../assets/curve-edit.mjs';
import {evaluate,validateReference} from '../assets/curve.mjs';

test('Deleting selected points reconnects retained neighbors without moving time or other points',()=>{
    const actions=[{at:0,pos:50},{at:100,pos:20},{at:150,pos:90},{at:180,pos:0},{at:200,pos:40},{at:300,pos:50}];
    const before=structuredClone(actions),result=deleteSelectedPoints(actions,140,190);
    assert.equal(result.removed,2);assert.deepEqual(result.actions,[actions[0],actions[1],actions[4],actions[5]]);
    assert.equal(evaluate(result.actions,150),30);assert.equal(evaluate(result.actions,180),36);
    assert.deepEqual(actions,before);validateReference(result);
    assert.deepEqual(deleteSelectedPoints(actions,0,300).actions,[actions[0],actions.at(-1)],'whole selection retains valid outer anchors');
    assert.equal(deleteSelectedPoints(actions,150,150).removed,1,'exact point deletion is inclusive');
    assert.equal(deleteSelectedPoints(actions,151,179).removed,0);
    assert.equal(deleteSelectedPoints([actions[0]],0,300).removed,0);
    const unbounded=actions.map(p=>({...p,pos:p.pos-80}));
    assert.deepEqual(deleteSelectedPoints(unbounded,140,190,{unbounded:true}).actions,[unbounded[0],unbounded[1],unbounded[4],unbounded[5]]);
    for(const [a,b] of [[NaN,100],[-1,100],[200,100]])assert.throws(()=>deleteSelectedPoints(actions,a,b));
});

test('Time smoothing reduces a spike and preserves the selected boundaries and outside actions',()=>{
    const actions=[{at:0,pos:20},{at:400,pos:20},{at:500,pos:100},{at:600,pos:20},{at:1000,pos:20}],before=JSON.stringify(actions);
    const result=smoothActions(actions,300,700,200);
    assert.ok(evaluate(result,500)<65);
    for(const t of [0,200,300,700,800,1000])assert.equal(evaluate(result,t),evaluate(actions,t));
    assert.deepEqual(result.filter(p=>p.at<300||p.at>700),actions.filter(p=>p.at<300||p.at>700));
    assert.equal(JSON.stringify(actions),before);validateReference({actions:result});
});
test('Smoothing is based on elapsed time and is stable for sparse versus dense collinear points',()=>{
    const sparse=[{at:0,pos:0},{at:200,pos:100},{at:400,pos:0},{at:600,pos:100},{at:800,pos:0}];
    const dense=Array.from({length:81},(_,i)=>({at:i*10,pos:evaluate(sparse,i*10)}));
    const a=smoothActions(sparse,100,700,160),b=smoothActions(dense,100,700,160);
    for(let t=0;t<=800;t++)assert.ok(Math.abs(evaluate(a,t)-evaluate(b,t))<1.1);
});
test('A one-ms cut becomes a gradual transition; holds and ramps remain bounded',()=>{
    const result=smoothActions([{at:0,pos:0},{at:499,pos:0},{at:500,pos:100},{at:1000,pos:100}],200,800,200);
    assert.ok(evaluate(result,499)>40&&evaluate(result,500)<60);
    assert.ok(Math.abs(evaluate(result,500)-evaluate(result,499))<2);
    for(const window of [1,200,10000]){
        const held=smoothActions([{at:0,pos:67},{at:1000,pos:67}],0,1000,window);
        assert.ok(held.every(p=>p.pos===67));validateReference({actions:held});
    }
    const ramp=[{at:0,pos:0},{at:1000,pos:100}],smoothed=smoothActions(ramp,200,800,200);
    for(let t=0;t<=1000;t+=10)assert.ok(Math.abs(evaluate(smoothed,t)-evaluate(ramp,t))<=.5);
    for(const args of [[1,1,200],[0,100,0],[0,100,-1],[NaN,100,200]])assert.throws(()=>smoothActions(ramp,...args));
});

const fallingWave=[50,65,90,75,60,50,70,80,80,65,40,60,70,50,30,40,60,40,20,30].map((pos,i)=>({at:i*100,pos}));
test('Normalization levels drifting, uneven strokes without moving reversals, holds or samples',()=>{
    const before=structuredClone(fallingWave),result=normalizeStrokes(fallingWave,{start:0,end:1900});
    assert.ok(result.changed>0);assert.equal(result.strokes,7);validateReference(result);
    assert.deepEqual(fallingWave,before);
    assert.deepEqual(result.actions.map(p=>p.at),fallingWave.map(p=>p.at));
    for(const i of [2,7,8,12,16])assert.equal(result.actions[i].pos,100);
    for(const i of [5,10,14,18])assert.equal(result.actions[i].pos,0);
    assert.equal(result.actions[6].pos,67,'the measured two-thirds rise stays two-thirds, rather than becoming a synthetic waveform');
    assert.deepEqual(result.actions[0],fallingWave[0]);assert.deepEqual(result.actions.at(-1),fallingWave.at(-1));
    const mild=normalizeStrokes(fallingWave,{start:0,end:1900,strength:.5});
    for(let i=0;i<fallingWave.length;i++)assert.ok(Math.abs(mild.actions[i].pos-(result.actions[i].pos+fallingWave[i].pos)/2)<=.5);
});
test('Noise, holds and a single drift or bump are not promoted into full strokes',()=>{
    for(const values of [[50,51,50,49,50,52,50],[20,20,20,20],[10,20,30,40,50],[10,30,50,30,10]]){
        const actions=values.map((pos,i)=>({at:i*50,pos})),result=normalizeStrokes(actions,{start:0,end:actions.at(-1).at});
        assert.deepEqual(result.actions,actions);assert.equal(result.changed,0);
    }
    const actions=[50,90,88,89,50,20,22,21,60,80,50,10,30].map((pos,i)=>({at:i*100,pos}));
    const result=normalizeStrokes(actions,{start:0,end:1200});
    assert.equal(result.strokes,3,'two-unit reversals are not separate full-height strokes');
    for(const i of [2,3,6,7])assert.ok(Math.abs(result.actions[i].pos-result.actions[i-1].pos)<5);
});
test('Selected edges and cut/gap intervals retain exact outside interpolation',()=>{
    const result=normalizeStrokes(fallingWave,{start:125,end:1775,protectedTimes:[655,1100]});
    assert.ok(result.changed>0);
    for(const [start,end] of [[0,200],[600,700],[1100,1100],[1700,1900]])
        for(let t=start;t<=end;t++)assert.equal(evaluate(result.actions,t),evaluate(fallingWave,t));
    assert.deepEqual(result.actions.map(p=>p.at),fallingWave.map(p=>p.at));
    // Both halves have no repeating strokes; looking across the cut would
    // otherwise invent a cycle out of unrelated movements.
    const isolated=[10,20,80,40,20,50,80,20].map((pos,i)=>({at:i*100,pos}));
    assert.equal(normalizeStrokes(isolated,{start:0,end:700,protectedTimes:[350]}).changed,0);
});
test('Custom output band and strength preserve boundaries and never invert edge strokes',()=>{
    const band=normalizeStrokes(fallingWave,{start:0,end:1900,low:20,high:80});
    for(const i of [2,7,8,12,16])assert.equal(band.actions[i].pos,80);
    for(const i of [5,10,14,18])assert.equal(band.actions[i].pos,20);
    const edges=fallingWave.map(p=>({...p}));edges[0].pos=85;edges[1].pos=87;
    const result=normalizeStrokes(edges,{start:0,end:1900,low:20,high:80});
    assert.ok(result.actions[2].pos>=result.actions[1].pos&&result.actions[1].pos>=result.actions[0].pos);
    assert.deepEqual(normalizeStrokes(fallingWave,{start:0,end:1900,strength:0}).actions,fallingWave);
    for(const options of [{low:90,high:10},{strength:2},{minSwing:0},{start:NaN},{end:0}])
        assert.throws(()=>normalizeStrokes(fallingWave,{start:0,end:1900,...options}));
});

test('Drift removal recenters a moving baseline while retaining growing stroke amplitudes and timing',()=>{
    const actions=Array.from({length:1201},(_,i)=>{
        const at=i*10;return {at,pos:Math.round(70-40*at/12000+(8+12*at/12000)*Math.sin(2*Math.PI*at/400))};
    }),before=structuredClone(actions);
    const options={start:0,end:12000,mode:'drift'},result=normalizeStrokes(actions,options);
    assert.ok(result.changed>0);validateReference(result);assert.deepEqual(actions,before);
    assert.deepEqual(result.actions.map(p=>p.at),actions.map(p=>p.at));
    for(const point of result.actions.filter(p=>p.at>=500&&p.at<=11500)) {
        const expected=50+(8+12*point.at/12000)*Math.sin(2*Math.PI*point.at/400);
        assert.ok(Math.abs(point.pos-expected)<2,`at ${point.at}: ${point.pos} instead of ${expected}`);
    }
    const span=(from,to)=>{
        const values=result.actions.filter(p=>p.at>=from&&p.at<=to).map(p=>p.pos);return Math.max(...values)-Math.min(...values);
    };
    assert.ok(span(10000,11000)>1.8*span(1000,2000),'larger late strokes stay larger');
    assert.deepEqual(result.actions[0],actions[0]);assert.deepEqual(result.actions.at(-1),actions.at(-1));
    const partial=normalizeStrokes(actions,{...options,strength:.5});
    for(let i=0;i<actions.length;i++)assert.ok(Math.abs(partial.actions[i].pos-(actions[i].pos+result.actions[i].pos)/2)<=1);
    assert.deepEqual(normalizeStrokes(actions,{...options,strength:0}).actions,actions);
});
test('Drift removal preserves holds, outside motion and cut edges, without leveling the strokes',()=>{
    const result=normalizeStrokes(fallingWave,{start:0,end:1900,mode:'drift'});
    assert.ok(result.changed>0);assert.equal(result.actions[7].pos,result.actions[8].pos);
    assert.ok(result.actions.every(p=>p.pos>0&&p.pos<100),'local heights are retained rather than expanded to the full range');
    const repeated=Array.from({length:81},(_,i)=>({at:i*100,pos:Math.round(70-i*.5+15*Math.sin(i*Math.PI/2))}));
    const cut=normalizeStrokes(repeated,{start:125,end:7875,mode:'drift',protectedTimes:[3655]});
    assert.ok(cut.changed>0);
    for(const [start,end] of [[0,200],[3600,3700],[7800,8000]])
        for(let t=start;t<=end;t++)assert.equal(evaluate(cut.actions,t),evaluate(repeated,t));
    const invalidHeight=normalizeStrokes(fallingWave,{start:0,end:1900,mode:'drift',low:NaN,high:NaN});
    assert.deepEqual(invalidHeight.actions,result.actions,'unused height controls cannot block drift mode');
});
test('Drift removal leaves quiet passages and insufficient cycles alone',()=>{
    for(const values of [[50,51,50,49,50,52,50],[20,20,20,20],[10,20,30,40,50],[50,80,20,70,40]]) {
        const actions=values.map((pos,i)=>({at:i*50,pos}));
        assert.deepEqual(normalizeStrokes(actions,{start:0,end:actions.at(-1).at,mode:'drift'}).actions,actions);
    }
    assert.throws(()=>normalizeStrokes(fallingWave,{start:0,end:1900,mode:'unknown'}));
});
