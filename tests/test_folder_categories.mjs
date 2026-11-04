import assert from 'node:assert/strict';
import {categoryChoices,categoryPlayback,matchesCategory} from '../assets/folder-categories.mjs';
const entry={id:'one',name:'Original/Scene/clip.mp4',foley:'default',foley_categories:[
    {take:'rain',category_paths:['Sounds/Quiet/Rain','Weather']},
    {take:'default',category_paths:['Sounds/Loud']}
]};
assert.deepEqual(categoryChoices([entry]),['Original','Original/Scene','Sounds','Sounds/Loud','Sounds/Quiet','Sounds/Quiet/Rain','Weather']);
for(const path of ['','Original','Original/Scene','Sounds','Sounds/Quiet','Weather'])assert.ok(matchesCategory(entry,path));
for(const path of ['Origin','Sound','Sounds/Missing'])assert.ok(!matchesCategory(entry,path));
assert.equal(categoryPlayback(entry,['']),entry,'Whole folder keeps the chosen default');
assert.equal(categoryPlayback(entry,['Original']),entry,'Default replacement still applies in the physical folder');
assert.equal(categoryPlayback(entry,['Original','Sounds/Quiet']),entry,'Including the original category keeps the default');
assert.equal(categoryPlayback(entry,['Sounds/Quiet']).playback_foley,'rain');
assert.equal(categoryPlayback(entry,['Sounds']).playback_foley,'default','Prefer default when multiple takes match');
assert.equal(categoryPlayback(entry,['Sounds/Quiet','Weather']).id,entry.id,'No duplicate clip or timeline');
assert.equal(entry.foley,'default','Browsing must not change the stored selection');
assert.equal(entry.playback_foley,undefined);
const labelled={...entry,category_paths:['Dialogue/Greetings']};
assert.ok(categoryChoices([labelled]).includes('Dialogue'));
assert.ok(matchesCategory(labelled,'Dialogue'));
assert.ok(!matchesCategory(labelled,'Dialog'));
assert.equal(categoryPlayback(labelled,['Dialogue']),labelled,'Category labels use the clip default');
assert.equal(categoryPlayback(labelled,['Weather']).playback_foley,'rain','Foley classifications keep their own soundtrack');
console.log('PASS Foley category filtering, shared identity and independent default soundtrack');
