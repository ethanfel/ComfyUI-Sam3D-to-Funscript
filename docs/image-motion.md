# Image motion without a body pose

Use this when SAM3D cannot reconstruct a useful body: a cropped subject, a drawing,
or a moving object. It follows visible image features and creates an editable L0
source in Motion Studio. It does not estimate depth or invent torso rotation.

## Use it

1. In **Timeline**, select or add a tracking region inside one shot.
2. In **Region settings**, choose **CoTracker · image motion**. Its point controls
   sit at the top of the inspector, including when correcting an automatic scene.
3. Pause on a clear original frame. Click **1 · Target**, then click the
   preview. The tool advances to reference placement. **More tools** also offers
   dragged target/reference regions for textured surfaces.
4. Optionally click a second point on the same frame. Two marks automatically
   choose **Distance to reference**. Without a reference, choose vertical,
   horizontal or dominant direction. **Remove reference** restores the preceding
   single-point direction; **Go to marks** returns to the marked frame.
5. Click **Track region** beside the point buttons. Manual marks switch off
   automatic target replacement for this region. Review the curve in
   **Motion Studio**, then copy the wanted range to Main.

**Repair gaps** in the source row replaces flat holds caused by recorded tracking
loss with an estimate from adjacent motion, without rerunning the tracker.
Rhythm fitting stays next to the gap so distant changes of pace or amplitude do
not take over. When there are too few complete cycles, gaps up to 800 ms can use
a bounded bridge based on clean entry/exit velocities and support on both sides.
It repairs complete gaps inside the selected range, or the whole source if no
range is selected. **Select range** includes every gap in that source.
Observed holds, existing patterns and edits inside gaps are kept. Repairs do not
cross scene cuts or use other estimated sections as evidence; gaps longer than
three seconds or two surrounding cycles are left unchanged, as are gaps without
enough repeating context or reliable local motion. Review the **Gaps repaired · Review** result, then copy
it to Main. **Undo** restores the previous curve; saved repairs can also be removed
under **Fill gaps & generate patterns → Applied patterns**. Original tracking-loss
shading stays visible because a repair is estimated motion, not recovered tracking.

| Measurement | Meaning |
| --- | --- |
| Vertical / horizontal | Target displacement, minus reference displacement if marked |
| Dominant image direction | Principal direction of the measured 2D displacement; fixed sign |
| Distance to reference | Change in separation between the two marked targets |
| Rotation of region | In-plane similarity-fit rotation; relative to reference rotation if present |
| Size change of region | Logarithmic apparent scale; relative to reference scale if present |

Rotation and size need a spread of visible points: draw regions for both marks.
A reference removes common translation from vertical/horizontal measurements;
it does not fully correct perspective, camera zoom or parallax. Size is not depth.
The gold stabilization lane remains independent of this source.

Only L0 is measured. Other channels remain neutral. The source range control uses
image fractions (turns for rotation, log ratio for scale), not metres. Invert and
range remain editable in Motion Studio; its body-specific automatic calibration
controls are hidden. Changing measurement, inversion or smoothing reuses tracked
points. Changing marks, reference frame, backend or analysis range tracks again.

New extractions start at **Center 50**. The midpoint of the measured motion is
stored separately from this output center, so a reference point far from the
movement's midpoint does not force Center to 0 or 100. Changing range adjusts the
stroke around Center; Invert mirrors it. Raw measurements and tracked pixels are
kept. Older saved curves keep their calibration until you process the region again
with **use_cache** enabled; the updated conversion reuses its tracked points.

Each source section ends at its processed region boundary. Splitting and then
processing a section does not give it the full video's range in Motion Studio.
Main still uses the complete video clock, and applying a source selection only
changes the selected interval.

## Level drifting or uneven strokes

In **Motion Studio**, select the source curve and mark a range (or choose
**Whole curve**). The **Curve cleanup** bar is always visible just below
the source curve. Use **Preview normalization → Apply normalization** to level repeated highs and lows
into the chosen output range without re-running tracking.
Stroke timing, shape and holds are retained; range edges stay connected and cuts
and tracking gaps are handled separately. Lower **Strength** to retain some of
the original height variation. **Minimum stroke** ignores small tracking jitters.

Use **Preview drift removal → Apply drift removal** to recenter repeated motion around 50 while retaining
differences in stroke size. It estimates the baseline between neighbouring peaks
and troughs and needs at least two highs and two lows within an uninterrupted
section. **Strength** controls how much drift is removed. Preview it on the source
curve, apply it, then copy the wanted selection to Main. Holds and timestamps stay
fixed; incomplete strokes at range edges remain connected to the existing curve.
This is a curve correction, not a new tracking pass or proof of camera movement.

Both preview buttons share scope, strength and **Settings**. These preferences
and the Settings disclosure are remembered in this browser across clips and reloads.
The **Beats** heading also collapses its lane and remembers that choice.

The gold preview does not alter the draft. Apply edits only the selected curve;
**Undo** restores it. Copy the wanted source selection to Main when ready.
Source curves retain positions beyond 0–100 when increasing gain with **Full-scale
range**. The graph expands to show these peaks in blue; the dashed white line
shows the bounded playback output, flat at 0 or 100 until the source returns
inside those limits. Source normalization, drift removal and other edits use the
full curve. Copying to Main and exporting funscripts use the bounded output;
the editable source remains in the saved project, including offline exports.

For an older source already flattened by gain, use **Regenerate selected axis**
once to rebuild from saved measurements without running CoTracker again, then
apply drift removal or normalization. Regeneration replaces manual edits on that
source; **Undo** restores them. Merely opening a draft preserves authored and
locked source curves, and Main changes only when you copy the result into it.

## When the target leaves the picture

Choose **Lost tracking → Repeat motion across gaps** in the image-motion settings,
then **Apply** and process that selected region with the node's **use_cache** enabled.
Changing this setting or **Maximum gap** rebuilds the curve from cached trajectories;
it does not need another CoTracker run. New image-motion regions use Repeat; older
saved regions keep **Hold last position** until you change them.

Repeat first fits the rhythm and stroke shape from observed samples on both sides.
It can use nearby cycles that also have missing portions. Separate fits before and
after the gap must agree. When natural changes in pace or amplitude prevent that
fit, two similar adjacent strokes can support a shorter bridge around one hidden
turn. This bridge follows the measured exit and re-entry slopes; it does not
require every cycle to have the same height or timing.

When both neighbouring turns are hidden or the pace changes too much, a third
fallback joins short losses from the clean local motion on each side. It matches
the observed positions and fitted endpoint velocities with a cubic curve. This
fallback is limited to **400 ms** (and the configured Maximum gap), requires
longer contiguous observations on both sides, and rejects noise, stationary sides,
large position jumps, extra oscillations and excessive overshoot. It does not need
a complete visible cycle. All methods leave observed samples untouched.

For losses of at most **120 ms**, uneven tracking steps can still support a
bridge when the nearest five observations on each side move consistently in one
direction. This uses their median velocity, so one unusually large step does not
control the curve. Direction reversals, stationary samples, insufficient context
and excessive overshoot still leave the gap held. Updated curve conversion reuses
the cached trajectories when you process the selected region with **use_cache**.

If these methods cannot bridge a gap, Repeat retries the periodic fit with
progressively shorter context on each side (3 seconds down to 500 ms). This keeps
a distant change of pace from hiding a locally consistent rhythm. Each fit still
needs sufficient original observations and cycle coverage on both sides, and the
two sides must agree. It does not relax the fit thresholds or use reconstructed
samples as evidence. Previously accepted bridges remain unchanged.

The default maximum is 1,500 ms, also limited to 1.5 estimated cycles for the
periodic fit or 0.65 cycles for the local turn. Abrupt changes, noisy or dissimilar
strokes, excessive overshoot, insufficient context and processing-section
boundaries leave the gap held. No motion is extrapolated before the first or after
the last observation. Only observations support a bridge, never earlier estimates.
Keep regions inside a single shot; this does not detect an unmarked scene cut.

Estimated intervals appear in the workspace's review checks as **Estimated
repeating motion — check hidden interval** or **Estimated local motion — check
hidden interval**. Their pixels stay untracked; the curve
contains estimates, and metadata records the measured fraction separately. The
estimates remain editable in Motion Studio and are not automatic approval.

A neutral 9-second, 25-FPS local CoTracker trial with a point repeatedly leaving
the frame accepted 162 of 225 frames. Repeat reconstructed 49 missing frames in
seven intervals with 0.73-pixel RMS error against known motion; 14 frames stayed held
where surrounding context was insufficient. This synthetic result validates the
implementation, not accuracy on every real clip. Numerical tests also cover
asymmetric cycles, irregular timestamps, noisy tracks, changed rhythm and cuts.

## Tracker choice and research

| Approach | Assessment for this workflow |
| --- | --- |
| [CoTracker3](https://github.com/facebookresearch/co-tracker) | Default implemented backend. Tracks arbitrary points with predicted visibility; the existing online installation handles bounded model windows and bidirectional tracking. Tested locally. |
| [OpenCV pyramidal Lucas–Kanade](https://docs.opencv.org/4.x/d4/dee/tutorial_optical_flow.html) | Implemented quick CPU alternative. Uses forward/backward consistency and seed-patch appearance checks. Best for short, textured, smoothly moving targets; rejected identities are not automatically reacquired. Tested locally. |
| [TAPIR / TAPNext++](https://github.com/google-deepmind/tapnet) | Learned alternatives with point/visibility predictions. Worth comparing on a representative failure set; not installed or benchmarked here. A new backend is not evidence of better curves by itself. |
| [SAM2](https://github.com/facebookresearch/sam2) / [SAM3](https://github.com/facebookresearch/sam3) | Region segmentation can isolate complex silhouettes; the existing reference-mask workflow already provides mask tools. A changing silhouette's centroid is not a stable physical landmark, so this addition measures point trajectories rather than using mask-center motion as its default. No new segmentation benchmark was performed. |

These are engineering choices for this repository, not a ranking of the published
models. The existing painted 3D mesh anchor still requires SAM3D; it is different
from this direct image-motion source. The new controls support points and
rectangular regions. They do not yet take a painted target mask or text prompt.

## Local trial — 2026-10-01

Neutral generated clips: 320×240, 25 FPS, 75 frames, known oscillation, a separately
moving background, a line drawing, a static target, and a 12-frame occlusion.
CPU: OpenCV 4.11.0; GPU: RTX 5090, installed CoTracker3 scaled online weights.
Errors are measured before curve smoothing/calibration, only on genuinely visible
frames accepted by the tracker. Coverage is reported separately to avoid hiding
failures behind small errors.

| Scenario | CPU median error / visible coverage | CoTracker median error / visible coverage |
| --- | --- | --- |
| Moving textured object | 0.044 px / 100% | 0.091 px / 100% |
| Subject plus camera translation | 0.046 px / 100% | 0.066 px / 100% |
| Occluded object | 0.041 px / 44% | 0.075 px / 100% |
| Line drawing plus camera translation | 0.001 px / 100% | 0.077 px / 100% |
| Static drawing, moving camera | <0.001 px / 100% | 0.050 px / 100% |

Both rejected all 12 hidden frames. CoTracker recovered all 35 frames after the
occlusion; optical flow stayed lost. CPU runs took about 0.5 seconds per clip;
CoTracker about 2.8–3.0 seconds after an 8.6-second first run including imports.
These simple fixtures validate the mechanics, not accuracy on real partial bodies
or every drawing style. A representative user-clip comparison remains necessary.

Reproduce without reading or changing any user project:

```sh
python scripts/benchmark_image_motion.py --output /tmp/image-motion.json
# Include the installed learned tracker:
python scripts/benchmark_image_motion.py --comfy-root /path/to/ComfyUI \
  --checkpoint /path/to/cotracker3_scaled_online.pth --output /tmp/image-motion.json
```

With **Hold last position**, loss of visibility holds the last accepted position;
the next accepted span can step, so review that boundary. Visibility is a model decision, not a guarantee of
correct identity. Split at cuts, avoid regions containing independently moving
surfaces, and use a new reference frame if tracking drifts. No clip is approved
automatically by this feature. Disk-backed resized frames bound decoding memory;
successful trajectories are cached separately from curve conversion.
