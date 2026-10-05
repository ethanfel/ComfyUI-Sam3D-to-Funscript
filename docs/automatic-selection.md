# Automatic curve selection

Automatic mode now prepares **pelvis, mouth, chest, left hand, and right hand**
for each detected person. Chest uses the existing pose extraction and is also
available in folder presets and H3 drawing checks. New automatic regions get
all five anchors; existing regions retain their configured anchors. To compare
chest in an existing region, enable it under Additional anchors and process with
the pose cache enabled.

The selector ranks the extracted L0 curves without reshaping them. Tracking
reliability contributes 40% of the score. The remaining evidence is substantial
repeated strokes (15%), rhythm (20%), regular reversals (20%), and smoothness
(5%). Poor crop coverage and abrupt pose jumps reduce the shape contribution.
There is no reward for speed alone, no anchor-specific preference, and no fixed
waveform imposed on Main. A preferred-anchor preset still takes precedence.
Manual anchor choices, locked regions, and authored Main edits retain their
existing protection.

Curves are sampled uniformly at 25 Hz for scoring, independently of action count.
Cuts, missing poses and long timestamp gaps separate the measurements. Long
spans are limited to 50,000 scoring samples. This runs locally on CPU, adds no
model or network call, and saves its feature values in each candidate's metadata.

## Agreement with reviewed choices

The read-only audit of the local library on 2026-09-30 found 151 approved clips.
It excluded audio-sync clips, ratings below four stars, and editor revisions
changed since approval. Of the 85 eligible videos, 79 had a clear source choice
covering most of a scene and at least two retained candidates: **104 scenes**.
Linked copies are counted once. Mixed-source scenes without a majority choice
are excluded. Twenty-four complete videos were held out from tuning; their
scenes were not mixed into the development group.

| Group | Videos | Scenes | Previous selector | Updated selector |
| --- | ---: | ---: | ---: | ---: |
| Development | 55 | 77 | 34 matched (44%) | 53 matched (69%) |
| Validation | 24 | 27 | 8 matched (30%) | 17 matched (63%) |
| Total | 79 | 104 | 42 matched (40%) | 70 matched (67%) |

On validation scenes, 11 previously mismatched choices improved and 2 previously
matching choices regressed. This measures exact agreement with the source the
reviewer used, not physical correctness or video synchronization. Similar curves
from another anchor count as a mismatch. Existing approved choices can include
unchanged automatic drafts, and this small local sample does not establish
accuracy on other libraries. Chest has no approved examples in this comparison;
its benefit still needs review on new clips.

Reproduce against the existing local output directory (no inference or live
state changes):

```bash
python scripts/audit_auto_selection.py \
  --root /path/to/output/sam3d_funscript \
  --folder REGISTERED_FOLDER_ID \
  --output /tmp/automatic-selection-audit.json
```

The report contains aggregate counts only. Restart ComfyUI after current
processing finishes to use the new selector, then refresh the workspace for the
Chest preset controls. Saved scripts are not retroactively replaced.

## Suggested draft stars

This is a conservative curve-quality heuristic, separate from human Quality.
Stars describe the latest primary automatic source for each scene. Analysis
also compares retained alternatives from the same scene and processed span.
It does not compare video timing or certify synchronization. Five stars requires at
least 0.82 candidate score, 98% valid crop coverage, no review warnings, at
most 0.5% abrupt pose jumps, at most 2% clipping, and strong substantial,
regular repeated motion. Four stars relaxes those checks and allows person-overlap
notes when coverage and motion checks pass; those notes remain visible for the
final preview. Actual missing samples, abrupt jumps and other tracking warnings
still lower the suggestion. The weakest scene determines the clip suggestion.
More than 1% unprocessed time caps the suggestion at two stars. Audio-sync
clips are left unrated because these visual checks cannot evaluate audio.

New processing results store the suggestion and the `clean auto draft` tag
for five-star drafts. Both single-clip analysis and the optional older-draft
check use saved metadata, curves and pose samples on CPU. Folder listings
read the stored summary only, so the new filter does not load editors or
rescore clips during navigation. Manual Main edits, human ratings and notes
are left intact. The automatic tag can be removed through the normal Tags
field; subsequent analysis respects that explicit exclusion.

## Curated review

A clip can enter Ready to review when every automatic scene rates at least four
stars, the selected source is top-ranked among usable alternatives, its sections
are already in unedited, unlocked generated Main lanes, and automatic content
tagging has completed. This is a review shortlist,
not automatic approval. The five-star clean-draft tag remains more selective.
If another usable four-star source scores within 0.05 of the selected source,
analysis names the alternative as a preview warning. A near tie, including
another person's pelvis, does not exclude an otherwise strong winning draft.
If an alternative scores higher, the old selection stays in Manual drafts until
the best source is selected. Weak scenes, missing coverage, tracking failures,
unfinished tags and modified or locked Main curves still prevent automatic
eligibility. Human ratings, edits and explicit Needs work decisions are kept.
Near-identical output curves are treated as equivalent choices: at least 0.95
correlation at the same timestamps and at most 10 position units mean difference.
Inverted or out-of-phase motion does not qualify as equivalent.
This margin is a preview heuristic, not a confidence probability. Explicit
anchor preferences are respected. Ambiguous choices do not receive the clean-draft
tag, even when the selected curve itself rates five stars. Older assessments
need another **Check existing drafts** or **Select best curves** pass after
restarting ComfyUI to apply assessment version 5; the retained
curves and poses are sufficient, with no detection rerun. **Check existing drafts**
and **Select best curves** now re-rank saved sources and rebuild untouched automatic
Main using the winning sources and existing join settings. A recovery version
is saved before each changed selection. Repeated checks do not create extra
revisions when the selection is already current. The open editor is flushed
before analysis and refreshed after an update. A concurrent save or approval
prevents the analysis from overwriting that newer state.
Analysis never replaces preserved/manual Main curves to obtain eligibility.
Sending a candidate to Manual drafts persists against the selected source IDs;
checking those same curves again does not put it back in the shortlist. New
source curves can be considered again after another processing run.
