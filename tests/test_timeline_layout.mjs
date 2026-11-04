import assert from "node:assert/strict";
import {test} from "node:test";
import {LAYOUT_DEFAULTS,layoutSettings,previewWidth,thumbnailCount,stageHeight} from "../assets/timeline-layout.mjs";

test("Saved view sizes are bounded and tolerate invalid or older local storage",()=>{
    for(const value of [undefined,null,"broken",{},[]])assert.deepEqual(layoutSettings(value),LAYOUT_DEFAULTS);
    assert.deepEqual(layoutSettings({wide:false,stage:99999,thumbnails:-1,tracking:NaN,split:99,overview:Infinity}),{...LAYOUT_DEFAULTS,wide:false,stage:1100,thumbnails:40,split:.8});
    const saved={wide:false,stage:650,split:.37,thumbnails:140,tracking:180,stabilization:120,overview:80};
    assert.deepEqual(layoutSettings(JSON.parse(JSON.stringify(saved))),{...LAYOUT_DEFAULTS,...saved});
    assert.equal(layoutSettings({...saved,split:null}).split,null);
});
test("Automatic preview sizing bounds the inspector for portrait and landscape clips",()=>{
    const portrait=previewWidth(1800,500,9/16),landscape=previewWidth(1800,500,16/9);
    assert.equal(portrait,landscape);assert.ok(portrait>1200);
    assert.equal(previewWidth(1800,700,9/16),portrait);
    assert.ok(stageHeight(1080,100,LAYOUT_DEFAULTS)>stageHeight(768,100,LAYOUT_DEFAULTS));
    assert.equal(stageHeight(768,100,{stage:600}),600,'explicit resizing remains available');
    for(const width of [320,560,760,1200,3840])for(const aspect of [.3,9/16,1,16/9,4,NaN]){
        const actual=previewWidth(width,500,aspect);assert.ok(actual>0&&actual<width);
        if(width>=760)assert.ok(width-actual>=330);
    }
    assert.equal(previewWidth(1800,500,9/16,.5),previewWidth(1800,500,16/9,.5));
});
test("Thumbnail density follows full-frame aspect and resized height, with bounded requests",()=>{
    assert.ok(thumbnailCount(1400,90,9/16)>thumbnailCount(1400,90,16/9));
    assert.ok(thumbnailCount(1400,160,9/16)<thumbnailCount(1400,90,9/16));
    assert.equal(thumbnailCount(100000,40,.1),40);assert.equal(thumbnailCount(1,100,1),2);
    assert.ok(Number.isFinite(thumbnailCount(500,90,NaN)));
});

test("Collapsed timeline gives space to preview and keeps independent resize heights",()=>{
    assert.ok(stageHeight(1080,80,{...LAYOUT_DEFAULTS,timelineCollapsed:true})>stageHeight(1080,80,LAYOUT_DEFAULTS)+200);
    const view=layoutSettings({...LAYOUT_DEFAULTS,stage:420,timelineCollapsed:true,collapsedStage:820});
    assert.equal(stageHeight(1080,80,view),820);
    assert.equal(stageHeight(1080,80,{...view,timelineCollapsed:false}),420);
    assert.equal(layoutSettings({...view,collapsedStage:99999}).collapsedStage,1100);
});
