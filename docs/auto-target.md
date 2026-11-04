# Experimental automatic CoTracker target placement

In Region settings, choose **SAM3D · body pose** or **CoTracker · image motion**.
**Use by default** remembers the method for new clips, newly created regions and
Automatic mode in this browser. Existing saved regions and isolated sections keep
their settings. CoTracker defaults to **Auto target when processing** enabled.

With Auto target enabled, **Process all**, **Process selected regions** and
**Process unfinished** locate the target before tracking. The target selector is
saved with the region: **Auto · identify scene**, **Moving hand**, or **Penis base**.
Explicit landmark choices remain overrides on subsequent processing runs.
All needed annotations share a vision lease, which releases before motion models
run. Resolved marks are saved before tracking; repeated requests use cached
proposals. If placement is uncertain, processing stops with an actionable message
and retains the authored plan rather than silently using an old or guessed mark.

**Preview targets** proposes marks on the current frame. Two other sampled frames
provide context, but the preview cannot move the reference to one of them. During
automatic processing, the model can choose among the first frame and two later
samples. The first frame is included because it may have the clearest view.

Auto uses the same scene-aware selector as the queue. It distinguishes the action
before selecting a compatible pair and must not infer hand motion merely because
a hand is visible, holding or bracing. Incompatible landmark types are rejected.
For pelvic motion, the visible base is the target and the other participant's
visible contact landmark is the reference, even when the reference moves more.
A nearby surface can stand in for an obscured contact landmark; an arbitrary
distant body point is not the preferred reference. Reversed base/contact pairs
are put in the same order before tracking so signed measurements are consistent.
This does not establish curve polarity for every camera angle; curve review and
the manual Invert control still apply.
The saved Foley vision connection is reused. Library clips also supply a compact
summary of their categories, relevant tags and cached Civitai votes, applied visual
reviews (or saved provisional observations awaiting category approval), original
speech within the shot (plus a cached translation when enabled),
and saved series position. No extra inference, transcription, metadata requests or
library scans are needed to assemble this context. Queue lookahead and timeline
processing use the same summary and proposal cache.

Provisional observations are indexed per clip independently of the displayed
category-review batch. They require matching source stamps, tags/votes, speech and
translation. Category edits and in-library moves do not discard them. They remain
unapproved hints and never apply a category or proposed tag correction themselves.

Applied reviews are reused only while the source size/modification time, assignment
and effective category rules still match their saved provenance. Older reviews
without provenance are omitted unless their source and rules were independently
verified and indexed in the local tracking-context cache; that cache also requires
the exact same review to remain applied. Speech must match the current source and is limited
to six short lines per shot. A whole-clip review or series label does not prove what
happens in a particular shot: current images still decide the action and visible
landmarks. Explicit target choices stay authoritative.
Standalone timelines use the default connection.
Split at shot changes first; mixed-shot annotations are rejected.

With automatic CoTracker targets enabled, completed whole regions also receive a
[bounded curve review](automatic-fallback.md#bounded-result-review): vLLM compares
relative movement with the resulting curve, can propose inversion, modest gain,
drift removal or one retracking attempt, and must accept the result in a final
comparison. The original stays available beside the reviewed source. Manual marks,
locked regions and partial selections do not start this pass.

**Manual marks & reference** contains drawing and reference navigation. Drawing a
mark or removing a reference disables Auto target, keeping that manual choice for
processing. **Tracking & smoothing** contains the backend and gap controls.
**Undo** restores previous marks. Uncertain preview detections leave marks intact.
Point proposals switch rotation/size measurements to dominant direction; distance
requires a reference. Preview placement itself never generates a curve or edits Main.

Proposal caches include the source, region, scene summary, connection/model and
frame-selection mode. Disable the node's **use_cache** for a fresh detection when
server weights change under the same model name. The revised Auto selector has a
new cache version, so old automatic proposals are not reused.

This is an experiment, not validated anatomical detection. The vision model's
confidence is self-reported. Good visibility scores from CoTracker do not prove
that the seed identified the correct landmark or that tracking retained identity.
The anatomical base must be visibly identifiable; a hidden junction must not be
replaced with a guessed pelvis center. Hand detection can select the wrong hand
or a point that becomes occluded. Manual correction remains available.

Restart ComfyUI and reload its main tab after installing this backend/bridge update.
