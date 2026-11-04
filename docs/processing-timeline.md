# Processing timeline

**Processing Timeline** plans which parts of a video to analyze before opening the
result in Motion Studio. It accepts a core `VIDEO`, keeps the source video's clock,
and provides separate **Tracking** and **Stabilization** lanes. A region can use a
different set of anchors without requiring a separate copy of the entire video workflow.

For cropped subjects, drawings or objects that SAM3D cannot reconstruct, choose
**Region settings → Tracking → Image motion**. It generates a curve directly from
a marked point or region, with an optional motion reference. See
[Image motion](image-motion.md) for measurements, tracker tests and limitations.

Open [01 · Single video](../workflows/01_single_video.json) in ComfyUI.
The example connects:

```text
Load Video → Processing Timeline
                  └─ workspace: Timeline / Motion Studio
```

The input video stays file-backed. The new timeline does not replace core video
loading or Motion Studio's curve editor.

## First run

1. Choose a file in core **Load Video**. The distributed example deliberately has
   no source file selected.
2. Keep the timeline node's **operation** on `prepare` and run the workflow once.
   This opens Motion Studio with the video, a neutral Main curve and audio/manual
   pattern tools. No pose extraction is required: audio-only projects can be saved
   and exported immediately. Detected source tracks appear when you process regions.
   **plan_json** can be blank or `{}`: a new session starts with a full-video
   region; an existing session restores its saved plan. Clearing that field does
   not erase saved regions or cached results.
3. Click **Open processing timeline**. Use the timeline's zoom and horizontal
   navigation to select the part of the source you want to work on.
4. Edit the initial full-video **Tracking** region or split it into smaller regions.
   To change just one interval, mark its time range inside a region and choose
   **Isolate selected range**. This creates adjacent before/selected/after pieces;
   choose the selected piece's **Main anchor** and analysis settings. Tick any
   **Additional anchors in this section** to generate alternative tracks alongside it.
   Add a **Stabilization** region separately wherever a reference needs to stay
   still. Stabilization is optional. Deleting the last region in a lane marks the
   whole clip for replacement; otherwise it marks the deleted interval. Click
   **Create / isolate** to replace it, or mark a different range first. In an empty
   lane with no marked range, a new region covers the whole clip, regardless of zoom
   and playhead position.
5. Use **Process marked range**, **Process selected regions**, **Process all**, or
   **Process unfinished**. Each action applies the plan and queues the timeline and its upstream inputs;
   they do not repeatedly run the downstream Motion Studio export nodes.
6. Open **Motion Studio** from the timeline to review the latest result. The
   workspace refreshes it after processing. Choose another **operation** in the
   node when you want a normal workflow run to process regions as well.

The plan is stored in the node's `plan_json` widget. Save the ComfyUI workflow after
editing it. The starter uses the timeline's own Motion Studio session. For custom
graphs, you can also connect the `project` output to a separate export node; see
[advanced recipes](../extras/advanced/README.md).

Changing the input video keeps that Motion Studio connection, but stores the
previous video's edits separately. Its locked tracks do not block the new video
or get copied onto it. Processing the previous video again restores its saved
edits and locks. These histories stay separate for independently connected Motion
Studio nodes and survive ComfyUI restarts.

After preparing a new video, Motion Studio checks the current Timeline before
restoring a saved session. It opens that video's saved edits or a blank authoring
project, without displaying the previous video's tracks. Pending edits are saved
before the old view clears. Adding tracking later keeps authored audio patterns
and manual Main edits; the updated project appears without switching tabs.
Older timelines that have never created a Motion Studio project need one `prepare`
run. Tracking and Automatic remain optional.

**Download plan** saves a JSON backup. **Restore plan** checks that the backup
belongs to this source and previews its region counts before you restore it as a
draft. Review the restored plan, then **Apply to node** and save the workflow.
Locked regions must be unlocked before a restore can replace their settings.
Opening a backup alone does not change the plan.

## Import known cuts from DaVinci Resolve

For an end-to-end montage, export the rendered video and a **timeline EDL** from
the same Resolve timeline (Media Pool timeline → Timelines → Export → timeline
export, choose EDL). Use the video track containing the final sequence. A
**Timeline Markers to EDL** export is a different format and is not supported.

In Processing Timeline, open **Scene cuts → Import cuts…**, choose the EDL, and
review the frame rate, start timecode, edit names and cut count. The rate defaults
to the loaded video. **Video starts at timecode** defaults to the first video
edit; for an In–Out render, enter the timeline timecode of the rendered file’s
first frame. This origin addresses the original loaded file even when an upstream
node trims it. Choose **Preview cuts** after changing either timing field, then
**Import cuts** to save the markers.

Imported boundaries use record/timeline timecodes, not source-clip timecodes.
They snap to the indexed source frames, support fractional rates and 29.97/59.94
drop-frame EDLs, and survive a restart with the processing session. Mismatched
frame clocks are rejected: use a constant-frame-rate montage rendered at the
timeline rate. Gaps and edits outside the loaded range appear in the preview
warnings. Overlapping video tracks, dissolves and wipes require a simpler
single-track hard-cut EDL. No additional Python package is needed.

Import replaces the current cut annotations and keeps existing regions, locks
and motion edits. **Run automatic mode** uses these markers without scene
detection, and names new regions after the EDL clips where available. It fills
uncovered intervals as usual; import alone does not split or reprocess existing
regions. To replace imported markers with a visual scan, use **Detect cuts**.

For rotating shots, **Correction → Orientation only · head** follows a marked head area and rotates the source before pose extraction. See [head orientation](reference-stabilization.md#head-orientation-in-the-processing-timeline) for setup, gap correction and manual keys. Prepared orientation regions also participate in Automatic mode.

## Automatic stabilization from a prepared mask

1. Add a gold stabilization section over the interval needing correction. Keep
   its crop large enough to contain the reference throughout the section.
2. In **1 · Mask**, choose a clear frame and paint one reference surface, or use
   **Generate initial mask** with SAM3 and refine its outline with Paint / Erase.
   You can leave it at this stage; separate propagation and tracking runs are optional.
3. Choose **Correction → Position, rotation & scale** for rotation or zoom. New
   stabilization sections default to this; existing sections keep their old mode.
4. Open **Automatic mode**, leave **Use prepared stabilization** selected, and run it.
   It prepares scene/person candidates, saves points sampled inside the painted
   reference, propagates the mask in both directions, tracks and renders each
   section, then extracts the four anchor candidates for each detected person.

Only enabled masked sections overlapping enabled, unlocked automatic tracking
regions are prepared. Manual point sets and additional reference keyframes stay
available. Untouched automatically generated points refresh when the paint or
point-spacing settings change. Editing those points makes them your manual set.
Locked stabilization sections reuse their saved result. **Use existing reference
setup** skips automatic point generation and mask propagation.

Completed mask, point and pose stages reuse their caches. A failed reference is
reported on the affected scene and other scenes continue; a completely held
reference does not generate a fresh automatic pose result. Partly held sections
are marked for review. Inspect the stabilized preview and highlighted gaps before
using the motion. This corrects a 2D similarity transform, not perspective or depth.

## Automatic first pass

After preparing a new video, open **Automatic mode → Run automatic mode** in the
Processing Timeline. It uses the existing scene markers, or detects cuts when
there are none, then finds people inside each scene. **All detected people** is
the default; **Most prominent person** is available for a smaller candidate set.
All reliable person candidates remain available, including scenes with more than
eight rectangles. SAM3D splits crowded frames into groups within the configured
batch size; person indices and each person's five anchors are preserved.
The untouched initial full-video placeholder is replaced by scene regions.
On an edited project, automatic mode fills uncovered intervals and retains
existing regions, including disabled or locked ones.

Each person gets **mouth, pelvis, chest, left hand, and right hand** candidates from the
same pose extraction. Motion Studio keeps these in one scene block with an
anchor selector. A heuristic combines crop coverage and pose reliability with
substantial repeated strokes, rhythm, regular reversals, and smoothness to suggest
one candidate for Main. Cuts and missing poses are measured separately, and large
pose jumps reduce the shape contribution. Shape analysis uses the existing curves;
chest shares the same pose extraction. See the [selection audit](automatic-selection.md)
for the measured agreement with reviewed choices. It does not identify contact or
guarantee that the suggested motion is the one you want. Existing authored Main
edits and locks still use the usual rerun protection.

Use **Next scene to review** to visit missing detections, changing framing,
ambiguous crops, or failed candidates. Draw or adjust the person rectangles,
enable a disabled scene if needed, and process that region again. Choosing its
person or Main anchor manually turns off **Suggest a main anchor when processing
this scene**; you can turn it back on in the region settings. In Motion Studio,
switching the anchor selector only changes the displayed candidate. Use the
existing copy-to-Main controls to replace the draft with your preferred motion.

Person detection samples the scene at 2 fps and combines matching boxes into a
crop covering their movement. These are fixed scene crops, not continuous
identity tracking. **Exclude outside crop from SAM3D** starts enabled so native
crop padding cannot bring back a person outside the proposed rectangle. Crossings,
brief appearances, occlusion, camera rotation and
zoom can still fail. Detections that do not persist reliably are excluded, and
scenes without a reliable person remain disabled for manual correction. A larger
crop can keep movement in view, but does not compensate for camera zoom or
separate overlapping people. Inspect every final section before export.

The detector runs locally on CPU and caches sampled boxes; SAM3D poses also reuse
the existing processing cache. Automatic mode does not download models. Install
the optional `requirements-automatic.txt` dependencies in ComfyUI's Python
environment and place `yolo11m.pt` under
`models/ultralytics/bbox/YOLO11/`. Registered Ultralytics model folders, YOLO11s,
and `person_yolov8m-seg.pt` are also supported. Disconnect a single-person mask
input for automatic discovery; it cannot describe all people in the source.

The timeline's **Open Motion Studio** link uses that same saved editing session
when there is one directly connected standalone owner. With no sole owner, the
timeline keeps its own independent saved Motion Studio session. Generated mains
refresh on processing reruns. Once a main has been edited, its existing sections
stay intact and newly completed sections still insert into unused flat gaps,
including sections skipped by an earlier version. Inserts blend at both edges
inside the new section. Existing sections, patterns, custom motion in gaps and
locked main axes are protected; use the copy controls for an intentional replacement.

## Stabilization in three stages

Select a gold Stabilization region to open **1 · Mask**, **2 · Stabilize**, and
**3 · Anchors**. Manual numbered points remain fully supported: choose **Use
manual points →** to skip the optional mask stage. Existing point regions open
on Stabilize.

1. **Mask (optional).** Seek to a clear frame within the region, choose **Use this
   frame**, and paint one reference surface, or use **Generate initial mask**
   under **Initial mask from text · SAM3**. The default prompt is `man` with
   confidence `0.15`. This queues detection on the current original frame and
   selects the highest-scoring subject. Review the outline before propagating;
   a low threshold may include the wrong subject or background. Choose **Brush →
   Erase**, set the radius, and paint over unwanted parts of the generated mask.
   **Paint** adds to it; **Undo brush stroke** reverses the latest brush edit.
   **Replace mask with SAM3** replaces the seed on the current frame while keeping
   numbered points and reference keyframes. Global **Undo** restores the old mask.
   **Propagate mask** uses the installed
   ComfyUI-SAM2Matting package to propagate before and after that frame, throughout
   this gold region. Scrub the original preview to inspect the green overlay.
   Propagation does not run CoTracker or SAM3D.
2. **Stabilize.** Place numbered points manually or generate them from the painted
   mask using **Spacing** and **Maximum points**. With no points yet, Propagate
   mask generates a set automatically. Replacing an existing set requires checking
   **Replace existing points and reference keyframes**; global Undo restores it.
   **Track region** runs CoTracker and renders the stabilized preview without
   SAM3D. A propagated mask filters point trajectories; it does not replace them.
   The default **Mask tracking tolerance** is 6 source pixels to allow small matte
   holes and uncertain edges. Set 0 for strict filtering. Review held frames and
   the agreeing-point count. Additional marked reference frames can prefill from
   compatible tracking results; orange/unconfirmed points must be repositioned
   before tracking. Manual point placement, deletion and online/offline modes stay
   available.
3. **Anchors.** Open an overlapping tracking region to edit its main and additional
   anchors. **Create / isolate this section’s anchor region** creates a tracking region in an
   empty gap, or isolates this range within one existing unlocked region.
   **Extract anchors** processes this gold region’s full time range, reusing its
   completed stabilization and running SAM3D for the anchor tracks. It preserves
   any unrelated marked selection on the timeline.

The initial-mask **Model** dropdown keeps **SAM3Matting** as the default and adds
installed **SAM3** and **SAM3.1** checkpoints, labelled with their version, filename
and model folder. **Refresh models** updates the list after installing weights.
SAM3Matting uses the installed ComfyUI-SAM2Matting text-mask implementation and
`SAM2Matting-SAM3.pt`. Regular SAM3 and SAM3.1 use ComfyUI's native detector and
loader; they require a full checkpoint with its text encoder included. These
choices come from ComfyUI's registered `checkpoints`, `diffusion_models`,
`detection`, and `sam3` folders when available, including configured extra paths.
For SAM3.1, use Comfy-Org's
[sam3.1_multiplex_fp16.safetensors](https://huggingface.co/Comfy-Org/sam3.1/tree/main/checkpoints).
MLX exports use different weight names and tensor layouts; renaming them does
not make them compatible with the native loader.
A saved choice that is no longer installed stays visible as unavailable until
you restore it or select another model. For **SAM3Matting**, **Generate initial mask**
reuses weights from ComfyUI's registered `sam2matting` paths. If missing, it
downloads the official `SAM2Matting-SAM3.pt` using the installed SAM2Matting
package into its first registered model directory, or
`<ComfyUI model root>/sam2matting/` when none is registered. This respects
`--models-directory` and configured extra model paths; no machine-specific
folders are searched. Download progress appears beside the mask action, and
partial downloads are never treated as installed checkpoints. The propagation
model is a separate choice, so a SAM3 seed can still use SAM2.1 Base+ propagation.

Each stage shows its readiness. Missing or unconfirmed points and masks needing
propagation are explained beside **Track region** before it can run. **Extract
anchors** becomes available when the current stabilization has been rendered and
an enabled tracking region overlaps it. After configuring anchors, **Back to
stabilization** returns to the originating section.

The preview shows the active editing tool. **Review** permits inspection without
painting or placing points. Opening Timeline tools, selecting another region, or
switching stabilization stages returns the hidden tools to Review. To paint again,
choose Paint explicitly; **Use this frame** also enters Paint.

Each processing action applies the current plan and uses the normal ComfyUI queue
with progress and cancellation. Masks, points and keyframes save with the workflow;
completed masks/renders also survive reloads in the session’s output directory.
**Clear mask · keep points** returns to point-only tracking without deleting points.
Locked regions remain protected. Changing a mask or region bounds requires updated
propagation; changing point density only affects the next point generation, while
changing mask tolerance repeats stabilization using cached point trajectories.

Install ComfyUI-SAM2Matting and its video model separately. Base+ is the default
(`sam2matting/SAM2Matting-SAM2.1Base+.pt`); Tiny and SAM3Matting need their matching
checkpoints. Propagation resolves the existing package and ComfyUI model paths;
the initial-mask action can download its missing SAM3Matting checkpoint as described
above. Frames are decoded into a temporary disk spool
and read lazily, with bounded propagation state. Packed PNG masks remain on disk
and are read one frame at a time; scratch disk usage grows with section length.
The reference mask is not passed to SAM3D as a person mask.

## Workspace size and video shape

**Timeline tools** beside the video contains Selection, Zoom and Scene cuts.
**Region settings** shares that panel; selecting or adding a region opens its
settings. The timeline's **Timeline tools ↗** button returns to the controls.
The filmstrip sits directly below the preview, without control rows between them.
On narrow screens the tools panel follows the timeline instead.

Open **Layout** for sizing options. **Wide layout** uses the full browser width by
default; turn it off for a centered workspace.
**Full screen** expands the workspace, including its tool tabs when present. Press
Escape or click **Exit full screen** to return.

The default layout bounds the settings column and gives the remaining width to
the preview. Its height adapts to the window, leaving room for the filmstrip and
both region lanes. **Fit video shape** explicitly sizes the preview column to the
source aspect ratio. **Reset layout** returns to the balanced defaults. Frames
remain proportional inside the available area; the dividers do not crop the source.
The marked range and selected-region count remain visible above the timeline;
processing controls and progress stay at the bottom of the desktop workspace.

Drag the visible dividers to resize:

- the width between **Original source** and **Region settings**;
- the height below the preview/settings panels;
- the filmstrip, each tracking/stabilization lane and the overview using their
  bottom dividers.

Double-click a divider to reset that size, or use **Reset layout** for all sizes.
Focused dividers accept arrow keys (Shift for larger vertical steps); Home resets
them. On narrow screens the preview, timeline and settings stack vertically. Lanes keep
enough space for overlapping regions even when their requested height is smaller.

The thumbnail strip shows complete source frames, including portrait footage,
and its density adapts to frame shape and strip height. Click a thumbnail to seek
to that sampled source frame. Thumbnail requests stay bounded to the visible range.

Layout choices are stored locally in this browser, independently of plans, locks,
processing caches and edits. They survive reopening the workspace and do not need
**Apply to node**.

## Multiple anchors in one section

Select a Tracking region, choose its **Main anchor**, then tick the desired
**Additional anchors in this section**. For example, one section can produce mouth,
left-hand and right-hand tracks together. Pose extraction runs once for that section;
all selected anchors use those same poses. Automatic direction and adaptive range
are calculated for each anchor.

The main anchor supplies that section of the assembled main curve on all enabled
axes. Additional anchors appear as separate Motion Studio source tracks named
`Section · anchor`. Select one there to adjust its calibration or copy a time range
into the main. Additional anchors do not automatically replace the main.

For individual landmarks, open **Detailed anchors…** beside **Main anchor**.
Search the grouped list (for example, `left index` or `shoulder`), then choose
**Use as main** or tick **Extra track**. This exposes the full supported landmark
catalog while leaving the everyday dropdown short. Only the active detailed main
anchor is added to that dropdown. Detailed extra tracks appear as removable chips
below the general extra-anchor choices; changing a general checkbox retains them.
These choices save with the section, respect its lock and use the same extracted
poses as the general anchors. Left/right refer to the person's anatomical sides.

Adding or changing anatomical anchors with **Use cache** enabled reuses the already processed
pose coverage. Split and duplicate retain the section's anchor choices. Locked
sections retain every completed anchor track until you unlock them.

## Painted mask as a 3D anchor

**Preview anchor on this frame**, below **Main anchor**, inspects the current
source frame without processing the tracking region. It pauses playback and
switches to **Original**, showing the main anchor in gold and additional anchors
in blue. A painted anchor also highlights the selected mesh vertices. Use
**Show anchor** to hide or show the overlay; it appears only on the frame and
settings it was calculated for. Previewing is available on locked regions and
does not replace their completed motion.

The preview runs through ComfyUI's queue and has progress and **Cancel preview**
controls. Painted references on a different frame may require that reference
frame plus the current frame. With **Use cache** enabled, repainting or changing
anchors on the same frame can reuse its CPU prediction. Only the most recent
frame is retained; full-region tracking and mask propagation are not run.

In a **Tracking** region, choose **Main anchor → Painted mask · 3D**. Set the
correct **Subject** / ROI, pause on a clear frame inside the region, and use the
**Original** preview. Click **Mark reference frame**, then paint the visible body
patch. Paint/Erase, brush radius, **Undo stroke**, and **Clear paint** edit that
reference. **Go to reference** returns to its exact source frame.

**Use stabilization mask** copies the first matching stabilization region's painted
reference when its seed frame falls inside this tracking region. It copies the
painting and rebases its frame number; editing the anchor does not alter the
stabilization mask or its tracking points. Painting an anchor does not require
SAM2 or CoTracker weights.

Process the region with **Process selected regions** or **Process all**. Use
**Process marked range** when you only want the marked interval.
SAM3D first reconstructs the reference frame. The painted area selects the visible
surface of that person's mesh; the same vertex IDs are then averaged in 3D on
every processed frame and across every chunk. Mask propagation is not required:
the surface identities stay fixed instead of following a changing mask centroid.
A painting that misses the mesh produces an actionable error, with no fallback to
a different anatomical anchor.

Motion Studio receives this patch's position as the main anchor on all enabled
axes, with the usual additional anatomical source tracks. Linear axes use the
patch's position; rotational axes continue to use the torso orientation. This is
an estimated body surface: painting cannot add geometry absent from the SAM3D
mesh, and occluded positions remain model estimates. Check the projected anchor
and curves before using the result.

Only one extra 3D point and its projection are stored per frame; full meshes are
not retained in the pose cache. Paint and the exact reference frame survive saves,
workflow reloads and restarts. Changing the paint rebinds the patch and invalidates
that region's pose results. Locks preserve completed output. Splitting keeps the
paint only on the side containing its reference frame, rebasing it on the right;
the other side needs a new reference. Moving or resizing retains the painting if
its original source frame remains inside the region, rebasing its local frame
number. Excluding that frame removes the painting; the editor reports this and
Undo restores it. Duplicating into other footage requires a new painting.

After installing this feature, restart ComfyUI and reopen the timeline so the
Python backend and editor assets are updated together.

## Connected tools in one browser tab

The **Open processing timeline**, **Open reference editor** and **Open Motion
Studio in new tab** node buttons open a shared **Motion workspace** for connected
tools. A Timeline connected to Motion Studio shows two tabs; adding a Reference
Stabilize node in that chain adds a Reference editor tab. Intermediate pose and
anchor nodes are supported. The embedded Motion Studio preview still works.

Editors remain loaded when switching tabs, so selections, unfinished edits and
progress remain available. Apply, Track and processing buttons still act on their
own connected node. Run the workflow once to prepare an unavailable tool; its tab
becomes available after the run. Clicking another connected node's Open button
focuses its tab in the existing browser window.

Grouping does not merge editing sessions. Linked Motion Studio views still share
`editor_session`, and independent chains keep separate workspaces. Sharing only a
Load Video node does not combine two separate analysis branches. Downloaded offline
Motion Studio exports remain self-contained editors.

## Tracking and stabilization are independent

Adjacent regions stay on the same row when a frame index and an automatic cut store the same boundary with different decimal precision. Creating or resizing a region joins its edge to the exact neighbouring boundary; existing completed regions keep their times. Recovered replacement drafts are aligned when applying. Actual overlapping regions still use separate rows.

Tracking regions choose the analysis interval, person/ROI slot, anchor, smoothing
and calibration settings. This first version uses SAM3D Body for pose extraction;
it does not offer interchangeable pose-estimation models under one generic
tracking menu. L0 starts with automatic direction and adaptive calibration. The
advanced settings accept the same motion configuration used by the anchor node.

**Subject** lists the configured person regions. Expand **Edit person rectangles** to
redraw the selected person's rectangle or add another directly on the paused
Original preview. The rectangles are normalized to source dimensions; their
numbers identify the SAM3D person slots. **Show regions** controls their overlay.

For a small subject or a distracting second person, choose **Crop to person** and
draw a rectangle on the original preview. This updates the selected person slot,
enables **Exclude outside crop from SAM3D**, and turns on **Zoom to person**.
SAM3D normally expands rectangles for extra context; exclusion blacks out pixels
outside each rectangle before that expansion. Keep useful body context and cover
the person's movement throughout this section; split the section when a different
crop is needed. Use **Preview anchor on this frame** to check the result before
processing the section.

**Zoom to person** only changes the preview. It does not change tracking settings
or require reprocessing. Source timing and coordinates stay unchanged, including
painted anchors. You can turn exclusion and preview zoom off independently.
Changing the rectangle or exclusion setting requires reprocessing that section.
When a mask video is connected, SAM3D uses the mask's per-frame bounding box;
exclusion applies to that box. Stabilized sections use the existing transformed
person bounds, which cover the person's translated positions over the chunk.

Output-axis checkboxes and **Invert L0** cover common output settings. Raw ROI and
axis JSON remain in **Advanced person coordinates** and **Advanced axis settings**
for less common configurations.

Enabled regions on the same lane must not overlap. Select a region, seek to the
change, and use **Split selected · S** above the timeline (or **Split at playhead**
in region settings). At a scene-cut diamond, **Split here** can split tracking,
stabilization, or both lanes at the same frame. Both pieces remain; the right side
is selected for editing. Locked regions block the split, and Undo restores both
lanes together. You can also create regions inside unassigned gaps. Tracking and
stabilization regions may overlap each other because their lanes have different
purposes. Stabilization boundaries divide processing even when one tracking region
crosses them.

After splitting, **Apply to node** partitions matching saved detections in Motion
Studio without rerunning tracking or changing the Main curve. Automatic review
notes do not block this reuse. Apply also repairs an earlier saved split that did
not reach Motion Studio, provided its tracking settings still match the cache.
Splits reuse shared pose data across candidate tracks. Slow saves allow up to two
minutes; after a lost reply, Apply checks the saved plan before reporting failure.
Unconfirmed edits remain in the tab for retry.

Stabilization regions choose where the source should be corrected before pose
analysis. They use the existing CoTracker3 reference-stabilization backend. A
reference selection needs a crop and at least three points on the same visible
surface. Keep that crop large enough to cover the reference's movement. Draw the
crop in the timeline's source preview, seek to a clear frame and click **Mark
reference frame**. Place the numbered points, seek to another clear frame, mark it,
and place the **same physical points in the same order**. The **Place** selector
repositions a point; **Reference frames** jumps between keys. **Remove frame**
removes one frame; right-clicking a point removes its identity from all frames.

**Tracker** is selected per stabilization region: Online uses bounded windows;
Offline uses the whole region and the companion offline weights. Both support
references in the middle of a section and tracking in both directions. Independent
estimates correct endpoint drift and reject disagreements. A hidden point is never
silently accepted as a reliable reference. See [reference-stabilization.md](reference-stabilization.md)
for memory behavior and installation.

Keys and mode are saved in the plan, workflow, and recoverable local draft. Locked
regions protect them. Splitting and isolating a range keep reference keyframes and
the painted mask on the side containing their source frames, rebasing right-side
frame numbers. Manual correction sections are clipped to each piece. A side with
no reference frame needs new points or a new painted mask. Each piece can then
use its own crop, reference, and tracker mode without changing the other piece.
Re-propagate retained masks and track the new intervals before extracting anchors;
the old full-region result is not a newly processed split result. Directly moving
region bounds follows the same rule: references inside the new bounds remain on
their original source frames, and only excluded references are removed. The editor
reports what was retained or removed. Undo restores the original bounds and references.

Use **Track region** in the stabilization inspector to track the entire selected
gold region and render its preview, without running SAM3D. It saves and applies
the point settings automatically, shows progress and **Cancel** beside the button,
and opens the stabilized preview when finished. No overlapping tracking region is
required; the marked In/Out selection does not shorten this operation.

Existing motion curves and pose results remain intact. Locked regions cannot be
retracked from the editor. Completed reference results are cached for subsequent
**Process all / marked range / selected regions / unfinished** runs, which extract poses using stabilization
where the lanes overlap. Changed references invalidate affected pose caches on the
next Process run. Failed or cancelled tracking retains previously completed clips.

Crop coordinates and reset actions are under **Crop coordinates & reset**; point
placement instructions are under **Point placement & tracking help**. Preview
statistics are marked **Previous result** when reference settings have changed.

The reference stabilizer uses translation with fixed black padding. It does not
recover an invisible reference or correct rotation, perspective or depth. It holds
the last accepted translation across unreliable frames. The timeline's first
version provides crop and point selection; its own manual correction-keyframe
editor is not included. The separate reference-stabilization workflow provides
that correction editor. See [reference-stabilization.md](reference-stabilization.md)
for its workflow and optional backend installation.

An optional **mask_video** must match the original source timeline and canvas.
The current timeline accepts it for unstabilized analysis only. Combining this
input with stabilization is rejected until an aligned mask-transformation path is
available; an original mask must not be applied to a translated video.
One mask identifies one person, exposed as person slot 0.

## Hard-cut guides

Motion Studio also shows the connected timeline's detected cuts: gold diamonds
and faint vertical guides align across main and every source curve. Click a
diamond at the top of a curve to seek and open its floating actions. Use
**Use as In / Out**, **Shot before / after**, or Shift-click another cut to select
between boundaries. Double-click selects the following shot. The popup follows
the clicked main or source curve; source selections stop at that track's coverage.
**Copy selection · all axes** uses the existing copy operation and preserves locked
main axes. **Fit selection** zooms to the marked range. Previous/next buttons or
arrow keys navigate cuts; I/O mark boundaries and Escape closes the popup. The
same controls work in downloaded offline viewers. Toggle **Scene cuts** beside the
zoom controls to hide the guides. New scans appear without rerunning pose extraction. The source video
and editing session must match; downloaded projects retain their cut markers.

Motion Studio's toolbar has **Wide layout** (on by default) to use the full tab
width; turn it off for the centered layout. The browser remembers this choice,
and offline project downloads retain it. **Full screen** fills the display;
inside the combined workspace it keeps the tool tabs available. Escape exits
full screen.

Motion Studio defaults to **Section blocks · one row**: source curves occupy only
their analysed intervals on one shared row. Click a block heading to select its
range and show its controls. Use **Overlapping anchors** to choose which existing
anchor curve is displayed when tracks overlap. This changes the presentation;
each track retains its own curve, calibration and lock. The **Section** selector
and previous/next buttons also reach short or offscreen sections. Scene-cut
markers, selection, point editing and copying into main work on the shared row.
**Collapse sections** keeps the block headings available. The view and anchor
choices are saved with the editor and offline project.

Choose **Separate rows** for comparison. Use the **▾** button on a track to collapse its curve while keeping
the row controls available; **▸** expands it. This works on locked tracks too,
and saved projects retain the collapsed state. Each source row's **Select range**
button selects its exact analysed interval. Selections made on a source stop at
that source's boundaries; main selections span the video. There is one shared
selection: blue fill identifies the selected row, and dashed guides align that
same interval on the other rows. **Copy selection · all axes** copies the row's
available matching axes into unlocked main axes.

Open **Timeline tools**, expand **Scene cuts**, and click **Detect cuts** to scan the input video. This is a
separate, cached CPU scan; it does not run SAM3D or stabilization. It follows every
source frame regardless of the pose **sample_fps** setting, uses small images and
bounded decoder buffers, and puts each marker on the first frame of the new shot
using the original presentation timestamp. Upstream trims retain their source
clock. The scan uses the video actually wired into the Timeline node.

Cuts appear as faint dashed lines across both lanes, small ruler ticks, and marks
in the clip overview. **Previous cut** and **Next cut** move the playhead to a
boundary. **Select shot** selects the interval between the surrounding cuts; use
**Isolate selected range** on the active tracking region to make it its own
scheduled section. **Snap to cuts** aligns nearby pointer selections and region
edges with markers. **Show cuts** hides or displays the guides.

If detection misses a cut, seek to the **first frame of the new shot** and click
**Add cut at frame · C** above the timeline (or press **C**). The new diamond
opens its cut actions immediately. Choose **Shot before → Make region**, then
click the same diamond and choose **Shot after → Make region** to place adjacent
sections. You can also use **Split here** if a region already spans the cut.

Manual markers save immediately, independently of unapplied region edits, and
survive reopening and **Detect cuts** reruns. **Remove cut** in the marker's menu
removes only the marker; existing regions and results stay intact. Removed
markers stay suppressed on future scans. An explicit EDL import replaces the
marker set, including these manual corrections.

For marking without a cut marker, **O** includes the displayed frame; **Shift+O**
(**Out before frame**) ends immediately before it. At a selected cut, **O** uses
the exact boundary before the incoming frame.

Click a **diamond cut marker** on the ruler to select its boundary and open its
actions. The selected edge is highlighted across both lanes. Marker selection
works even when **Snap to cuts** is off.

- **Use as In / Use as Out**, or **I / O**, put a selection boundary exactly at
  that cut. A cut is before the incoming shot's first frame: using it as Out
  excludes that frame, so adjacent zones meet without leaking a frame across cuts.
- **Shift-click a second cut** to select the interval between the two markers,
  in either direction.
- **Shot before / Shot after** select the adjacent shot, using the clip's first
  and last boundaries where necessary. Double-click a marker to select its
  following shot.
- Choose **Tracking** or **Stabilization**, then **Make region**. Inside an
  existing region, this isolates the chosen interval and preserves its settings.
  Inside an empty gap, it creates a new region. Locked regions cannot be split;
  a selection crossing several existing regions is rejected without modifying
  them. An exact match selects the existing region. New stabilization regions
  still need their reference crop and points.

The floating actions sit above the ruler and appear only while a cut is selected.
Escape, clicking elsewhere, frame stepping, or playing dismisses the boundary
mode. Ordinary **Mark Out** then returns to including the displayed frame. The
selection hint and button tooltip state which behavior is active. At overview
zoom, crowded marker targets are grouped to keep them clickable; zoom in or use
the cut actions' previous/next arrows to reach every detected boundary.

Detection only annotates the timeline. It does not automatically split regions,
change anchors, invalidate completed motion, or overwrite locks. Markers persist
with the timeline's source and survive restarts. Repeated scans reuse their cache;
a different source or trim gets its own markers. Cancelled scans retain the prior
completed markers. **Use cache = false** rescans the video.

**Sensitivity** defaults to Normal. High finds smaller changes and can add extra
markers; Low requires stronger changes. Detection uses
[PySceneDetect's adaptive content detector](https://www.scenedetect.com/docs/latest/api/detectors.html#adaptivedetector)
with a short rolling window and suppression of isolated single-frame flashes.
These are suggested hard-cut boundaries: similar-looking shots may be missed,
strong motion or longer flashes can still produce false markers, and one-frame
inserts can be suppressed. Fades and dissolves are outside this feature's scope.
Review a marker before using it as an analysis boundary.

PySceneDetect is included in `requirements.txt`; no model weights are required.
The node's `detect_cuts` operation performs the same scan from ComfyUI. It emits
annotations only, so downstream motion nodes wait until a normal prepare or
processing run supplies a project.

## Navigate and select

The **Timeline tools** panel groups **Scale / Zoom**, **Playhead**, and **Selection** separately.
Mark buttons sit next to their In/Out values; selection actions follow them.
The **Scene cuts** section expands when needed, keeping detection settings out of
the main editing row. Its header shows the latest scan status even when collapsed.
Entering In beyond Out moves Out up to meet it; entering Out before In moves In
down to meet it. The boundary you entered stays where you put it.

- The default **Frames** scale shows original source frame numbers, starting at
  **0**. **Go to** accepts a frame number; Enter seeks and focuses the ruler so
  keyboard navigation can continue immediately. **Time** is an optional seconds
  display. Both modes snap new selections and region boundaries to source frames.
- **Left/Right** step exactly one source frame; **Shift+Left/Right** step ten.
  **Home/End** go to the first/last frame of the available clip. These shortcuts
  do not take over typing in text fields or resizing a focused layout divider.
  During decoding, the preview holds its last complete frame. Rapid steps are
  combined into the latest requested destination rather than overlapping seeks.
- Use **I / Mark In**, step or play to the other end, then **O / Mark Out** to
  select an interval without dragging. Mark Out **includes the displayed frame**
  unless a cut marker is selected, when it uses that exact cut boundary instead.
  In/Out fields use an exclusive Out boundary: frames 3, 4 and 5 are **In 3,
  Out 6**. This also allows the very last frame to be selected. **Select frame**
  selects only the displayed frame.
- Click or drag the ruler to scrub; **Shift-drag** a lane to select an interval.
  **Frame detail** zooms around the playhead for individual frame ticks. At wider
  zoom levels labels are spaced out to remain readable.
- Use the zoom slider or **Ctrl/Cmd-wheel** to zoom; use the horizontal scrollbar,
  overview or **Shift-wheel** to move along the video.
- **Fit selection**, **Show playhead** and **Follow** help navigate long clips.
- Turn on **Edit region positions** before dragging or resizing regions. With it
  off, navigation does not accidentally move a region boundary. Moving a region
  preserves its frame count, including on variable-frame-rate video.
- The region inspector exposes its name, **In/Out** boundaries, enabled state and lock.
  Duplicate a region into the selection, split it at the playhead, or delete it.

Region positions and marked ranges serve different purposes. Selecting a region
does not clear an existing marked range. Use the separate processing buttons to
choose which scope to run; neither changes the source video. **Create / isolate**
uses a marked range consistently: an empty gap creates a region, a range inside
one region isolates it, and an exact match selects that region.

Frame navigation uses decoded presentation timestamps, not average FPS or the pose
sampling rate. On first open, the backend streams the source through bounded CPU
decoder buffers to build a timestamp index. It retains only numbers, never a full
video tensor; the first scan can take time on a long video. The completed index is
cached and shared across sessions and trims of that file. Trims retain original
source frame numbers. Variable-frame-rate frames retain their actual spacing on
the timeline. Plans and exported actions still store original-video milliseconds;
changing display scale does not rewrite existing regions or locked results.
If loading stalls, the recovery panel offers Retry after 15 seconds, including
during frame indexing. An indexing request times out after two minutes instead of
leaving the workspace disabled indefinitely.

## Process only the work you need

**Process marked range** runs enabled tracking coverage between In and Out.
**Process selected regions** runs the selected regions independently of those
marks. Selecting a stabilization region processes its overlapping tracking
coverage; **Track region** remains the CoTracker-only action. Both scope buttons
preserve the saved marks and region selection. The processing bar shows which
scope each button will use; advanced chunk, join, gap and report controls are
under **Options & report**.

After an update, restart ComfyUI, refresh its main browser tab, then reopen the
timeline. Scope requests check backend support and use a distinct bridge action
so an outdated main tab cannot silently fall back to the old selection behavior.

The node's operations remain available for normal workflow runs:

| Operation | Use |
| --- | --- |
| `detect_cuts` | Scan the source for hard-cut guides without pose extraction or motion output. |
| `prepare` | Open the planning interface and Motion Studio, creating a blank audio/manual project if needed. Pass the current project downstream without inference. |
| `all` | Process the eligible tracking regions in the plan. |
| `selected` | In a normal node run, use the marked range if nonempty, otherwise selected regions. Editor buttons submit their explicit scope for that run only. |
| `unfinished` | Resume eligible work without repeating valid completed chunks. |

Completed chunk results are saved persistently after each successful chunk, so a
long video can be processed over several runs. **Cancel** stops the current job;
completed chunks remain available for the next run. The default chunk duration is
30 seconds and can be changed in the editor. Calibration is calculated over the
available region coverage rather than independently resetting at every chunk.

Splitting a completed tracking region without changing its detection settings
retains the saved detections on **Apply**. Both halves get their own time bounds,
poses, and anchor tracks, including all people and additional anchors. Curves
keep their existing values and calibration; authored Main motion and manual
source edits are preserved. The timeline shows **split · apply to retain** until
the split is saved, then restores the completion badges. Open Motion Studio
editors save before the split and refresh afterward. No inference is queued.
This also works for repeated splits. A split of a stabilization region changes
its reference setup and still requires tracking those new intervals.

A change to detection settings requires processing again; unchanged work can be reused.
Completed lane badges and report rows change to **needs processing** when their
anchor, person, ROI, smoothing, axis, painting, or overlapping stabilization
settings change. Existing results remain available for review. Older cached
results without enough configuration metadata are labeled **previous result**
rather than being asserted current.
**Use cache = false** requests fresh processing for eligible unlocked work. Keep
this enabled for normal iteration. Changing an anchor or calibration setting can
reuse the existing pose extraction when its inputs are unchanged.

Lock an approved region to protect its stored settings and completed result.
Processing again, including `all` with **Use cache = false**, must not replace a
locked result. A region locked before its first processing can still obtain its
initial result. Unlock it explicitly before changing it. Motion Studio's curve
locks remain separate: they protect edits in the final motion editor rather than
the analysis plan.

Unprocessed intervals are not evidence of tracked motion. **Gap policy** defaults
to `hold`: the assembled curve starts at neutral 50 until tracked output exists,
then holds the previous output across gaps. `neutral` uses 50 for uncovered
intervals instead. The project includes notes about missing coverage.

The default **Join** is 200 ms. At each incoming processed region, a smooth blend
reconciles its output with the preceding curve, limited to that region's available
coverage. The assembly updates all six axes together. Review these joins in Motion
Studio, where the curves remain editable.

When copying a source selection into Main, **Blend** joins it to the existing
motion on either side. At the start or end of the video there is no outside
section to join, so Main keeps the source's endpoint. Recopy a selection to repair
an end ramp created by an older editor; the source detection does not need rerunning.

## One source clock

Region boundaries and generated actions use the original source-file timeline.
Processing a later section does not move its actions back to zero. If the input
`VIDEO` represents an upstream trim, the plan retains its position on the source
clock. This keeps separate region runs aligned when the final project is assembled.

The assembled Motion Studio project uses the original source for its unified
video preview. Projected pose coordinates from stabilized regions are mapped back
onto that original image; the inferred 3D motion remains measured from the
stabilized analysis.

In the **Processing timeline**, choose **Stabilized** beside the video heading to
review rendered stabilization at the current source frame. Playback automatically
switches between rendered sections and the original video in uncovered intervals.
The heading identifies which view is actually displayed. Frame stepping, selection
marks and seeking always use original source frame numbers, including trimmed clips.

Select a gold region and use **Preview stabilized** to jump into its saved render,
or **Open clip** to play that file separately. These controls discover existing
completed renders; no processing rerun is needed. Changed crop, points, timing or
tracking thresholds label the saved clip **previous render** until you process it
again. Deleted/disabled regions do not take over timeline playback. Reference point
editing returns to the original marked reference frame so coordinates stay correct; crop editing also uses original coordinates.
The stabilization inspector also reports **tracked / held frames**. During a held
frame the preview shows an amber **HELD · previous correction** label and its reason
(missing points, disagreement or a tracking jump). Held means the stabilizer reused
its last accepted translation; it does not mean the reference stayed still.
**Show tracked points** overlays the visible tracker estimates on the render or
original preview. These points can drift to another surface even when visible;
inspect them against the image. **Previous gap / Next gap** jump to held intervals
on the original source clock. Loaded regions also show their held percentage in
the gold lane. These diagnostics review saved results without rerunning extraction.

Rendered stabilization clips have black padding and no audio; the original video
retains its own audio when playback returns to it.

Motion Studio keeps the play/pause button, seek bar, time, mute/volume and video
fullscreen controls **below the image**, including in floating and fullscreen views.
Click the video or press Space to play/pause; playback controls do not cover the pose.

Motion Studio's **Preview** selector above the video offers **Panels** (the original
separate views), **Beside video** (a compact device beside the image), and **Over
video** (a movable device overlay). The device selector remembers your choice in
this browser across clips and reloads, including already prefetched previews.
Drag the **Device preview** heading to place
it beside the subject, or focus the heading and use arrow keys (Shift moves farther).
The **Position** menu snaps it back to a corner. **Settings** opens the device,
sleeve and motion controls in compact mode. **Fit**, **−** and **+** keep the device
large enough to compare with the video; dragging the model still orbits it. The default
framing fits the neutral model and stays steady during playback. Layout and position
are remembered in this browser and included in offline projects. The overlay stays
inside the video area when resizing or floating the video.

**Float video** keeps the same video, projected pose overlay and any compact device
preview above the tracks
while you scroll. Drag its heading to move it, drag the lower-right handle to
resize it, and use **Dock video** to return it to the top. Focus the heading or
resize handle and use arrow keys for keyboard adjustment (Shift makes larger steps).
The floating preview stays within its editor tab.

Beside Motion Studio's selection controls, **Play selection** plays from In to Out
once. Enable **Loop selection** to repeat that range; the video, pose and device
preview follow the same playhead. Empty selections disable looping. The loop option
is saved with the project and works in the offline viewer; preview playback does
not change exported motion.

**sample_fps = 0** follows source frames. A lower nonzero rate samples fewer frames;
it does not change playback speed. **batch_size** changes how pose extraction is
batched, not the region's timestamps. Video decoding and tracking use bounded
buffers; retained coordinates, cached results and review metadata still grow with
the amount of processed footage.

Analysis includes context around chunk boundaries and keeps output inside the
requested coverage. Context does not cross stabilization boundaries. Mark scene
cuts with separate tracking regions so they remain explicit in the plan.

## Reducing curve points

Motion Studio's **Reduce points…** panel works on the active main axis or source
track. Choose **Selected range** or **Whole curve**, then **Preview reduction**.
The gold overlay shows the remaining points, with before/after counts and the
maximum position change. **Apply reduction** commits that axis; **Cancel preview**
leaves it unchanged and **Undo** restores the original points after applying.
Locked curves cannot be reduced. Changing the curve, range or settings requires
a fresh preview.

**Exact · no curve change** removes only points that lie exactly on the line
between their neighbours. It preserves linear playback, including between
timestamps, but may remove few points on a curved passage. **Small tolerance**
allows a specified position error (initially **0.5 out of 100**, not milliseconds).
It retains reversals, hold endpoints, cut steps and section boundaries. Points
outside a selected range remain untouched. Reduction never shifts timestamps or
smooths the source signal.

Exact cleanup also runs automatically on newly generated scripts and after
smoothing, source joins and pattern insertion. Existing projects can use the
panel without rerunning tracking. The controls and reduced curves are included
in offline project exports.

## Loading after an update or restart

Editor assets revalidate on load so a new page does not mix updated code with
older helper modules. If startup fails, an error and **Retry loading** appear
above the editor. Retry reloads the page and retains the saved plan and the
browser's unapplied draft; there is no need to clear browser storage. A delayed
startup also exposes Retry while it waits for code or the local server.

**Indexing source frames** is a separate step and may take time on a long clip's
first open. Subsequent opens reuse its timestamp index. If a backend update is
required, the error identifies it; restarting ComfyUI interrupts any active job.

A delayed workspace heartbeat does not stop processing. If a job-status request
times out, the editor keeps monitoring the same ComfyUI job and retries the
status check automatically. It never queues a replacement run on reconnect.
Reloading ComfyUI's main browser tab replaces that job monitor; check its queue
before starting another run from the retained Timeline tab.

## Current scope

The first version focuses on manual regional planning, SAM3D anchor analysis,
optional CoTracker stabilization, persistent results and protected approved work.
Hard-cut guides assist manual planning; automatic identity recovery through cuts
and device motion accuracy are not implied by a completed processing status. Review the
assembled curves and joins in Motion Studio before exporting.

Regenerate both distributed workflow formats with:

```bash
python scripts/create_processing_timeline_workflow.py
```

Select a segment and check **Audio sync** in **Region settings**, then **Apply
to node**. This uses the Audio sync flag for an interval to fill later in another
program. Apply clears Main motion inside that interval to a flat placeholder on
all axes; existing source results remain available. Main must be unlocked.
Both timelines label the interval **Audio sync**, and Motion Studio refreshes
automatically after Apply. Tracking, target detection and automatic recovery
skip it. Split segments inherit the flag and can be changed independently.
Clearing the flag permits tracking again; it does not automatically restore an
old Main curve. Reapplying the same flag preserves motion authored there later.
Navigation and processing save changed plans only. An explicit **Apply to node**
can retry a saved split or Audio sync repair; simply moving to the next clip does
not repeat that work. Required backend features share one compatibility check per
save, with unsupported features still leaving the edits in the tab.

The node pack remains GPL-3.0-only. Optional model code and weights retain their
own licenses; CoTracker3 uses CC-BY-NC-4.0.

When tracking regions are deleted and rebuilt with different boundaries, Motion
Studio shows the latest detections across their new coverage. Previous detections
remain available in the history selector and separate rows, including edited or
locked curves; their old scene boundaries no longer subdivide a replacement.
A unique overlapping replacement follows the old selection when the result loads.

Removing a Source row does not delete its saved detection. Use **Restore latest
detections** beside **Add track** to recreate missing latest rows without running
tracking again. Main, existing source rows and their edits are kept, and this action
can be undone. **Add track** also prefers a missing latest detection over older
saved sources. After restoring, select the source range and copy it into Main if
you want to replace the exported motion.
