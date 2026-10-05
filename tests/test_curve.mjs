import assert from "node:assert/strict";
import {evaluate, roundEven, makeZip, rebuildAxis, validateReference, referenceAgreement, motionForAxis, axisValue, invertAxis} from "../assets/curve.mjs";
import {writeFileSync, readFileSync} from "node:fs";

assert.equal(evaluate([{at:0,pos:0},{at:100,pos:100}],25),25);
assert.equal(evaluate([{at:0,pos:0},{at:100,pos:100}],200),100);
assert.equal(evaluate(undefined,50),50);
assert.equal(roundEven(12.5),12);assert.equal(roundEven(13.5),14);assert.equal(roundEven(-1.5),-2);
const reference={actions:[{at:100,pos:0},{at:1100,pos:100}],offset_ms:-100};
assert.equal(referenceAgreement([{at:0,pos:0},{at:1000,pos:100}],reference,0,1000).rmse,0);
assert.throws(()=>validateReference({actions:[{at:0,pos:5},{at:0,pos:6}]}));
assert.equal(validateReference(reference).length,2);
const image={metadata:{duration_ms:2000,image_motion:{signal_origin:.12}},times_ms:[0,1000,2000],
    valid:[true,true,true],segments:[0,0,0],raw:[[.1],[.12],[.14]],processed:[[.1],[.12],[.14]],
    config:{max_gap_ms:1500,tolerance:.75,axis_settings:{L0:{component:0,range:.05,center:50,invert:false}}},scripts:{}};
const motion=motionForAxis(image,'L0'),settings=image.config.axis_settings.L0;
image.scripts.L0=rebuildAxis(image,'L0');
assert.deepEqual(image.scripts.L0.actions.map(a=>a.pos),[10,90]);
settings.range=.1;
assert.equal(Math.round(axisValue(motion,settings,1)),50,'Changing gain keeps the motion midpoint at Center');
assert.deepEqual(rebuildAxis(image,'L0').actions.map(a=>a.pos),[30,70]);
settings.center=60;
assert.deepEqual(rebuildAxis(image,'L0').actions.map(a=>a.pos),[40,80]);
image.scripts.L0=rebuildAxis(image,'L0');const inverse=invertAxis(image,'L0');image.config.axis_settings.L0=inverse.settings;
assert.deepEqual(rebuildAxis(image,'L0'),inverse.script,'Invert preserves the separate measurement origin');
const legacy=structuredClone(image);delete legacy.metadata.image_motion.signal_origin;
assert.equal(motionForAxis(legacy,'L0').processed[1],.12,'Older saved curves retain their calibration');
if(process.argv[2]){
    const project=JSON.parse(readFileSync(process.argv[2],"utf8"));
    for(const axis of Object.keys(project.scripts))assert.deepEqual(rebuildAxis(project,axis),project.scripts[axis],axis+" browser/Python export parity");
    for(const [axis,ref] of Object.entries(project.references||{})){
        const actual=referenceAgreement(project.scripts[axis].actions,ref,project.times_ms[0],project.times_ms.at(-1));
        const expected=project.reference_comparison?.[axis];
        if(expected){assert.ok(Math.abs(actual.rmse-expected.rmse)<1e-8);assert.ok(Math.abs(actual.correlation-expected.correlation)<1e-8);}
    }
}
const archive=makeZip({"example.funscript":JSON.stringify({actions:[{at:0,pos:50}]}),"project.json":"{}"});
writeFileSync("/tmp/s3f-test.zip",new Uint8Array(await archive.arrayBuffer()));
console.log("Curve evaluation, rounding, ZIP and optional Python export parity passed");
