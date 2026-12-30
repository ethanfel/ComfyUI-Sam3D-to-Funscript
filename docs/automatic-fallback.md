# Automatic point tracking

Select **CoTracker + SAM3D recovery** in the processing queue's Mode control or in
Timeline → Automatic mode → Method. The queue saves the selection on the
server and reads it when each clip starts. Changing it during a run affects
the next clip, without interrupting the active one. Completed drafts remain
completed; changing the mode does not requeue them.

For an overnight pass over **existing drafts plus waiting clips**, select
CoTracker mode, click **Include existing drafts**, then **Start processing**.
The inclusion action finds unapproved Civitai drafts throughout this library,
including those removed from the queue. It adds candidates without rerunning
SAM3D, saves a recovery version, and applies the best-curve chooser across both
methods. Manual/locked Main, approved clips and exported scripts are preserved.
Completed comparisons are remembered; repeating inclusion or resuming a paused
run does not start them over. Failed comparisons keep the original draft and
can be retried. Waiting clips are processed normally in the same run.

CoTracker mode starts without the person detector, SAM3D inference or automatic
stabilization preparation. A failed result review can trigger one SAM3D recovery
pass for the affected shots. Existing SAM3D candidates are compared first;
unchanged recovery results and failures are cached. No fallback can recurse into
another CoTracker pass. If both methods remain uncertain, the draft stays in
manual review. Approved clips, locked regions, explicit anchor preferences and
manual Main edits remain protected. Imported or detected cuts define separate shots.
If visual guidance flags different shots inside one region, automatic tracking
rescans that interval at high cut sensitivity. When the scan finds no boundary,
a second visual check sees timestamped frames from the current clip alone.
A continuous verdict allows the usual landmark checks and eligible fallback
trackers to proceed. A cut or uncertain verdict keeps the region in review.
The saved Foley vision connection examines up to three original frames per
shot, identifies the motion and proposes a visible target/reference pair.
Category and tag data are hints; points must be visible. Hidden or ambiguous
landmarks, stationary shots and detected mixtures of shots are left for review.
The model cannot establish calibrated confidence or guarantee correct identity.

Saved category-review observations can guide tracking before you apply the
category. They are supplied as provisional evidence, without assigning a folder,
applying proposed tag edits or approving a curve. Clear observations are saved per
clip in the review database, so replacing the displayed review batch does not lose
them. Category changes and in-library moves preserve this evidence; changed video
stamps, tags/votes, speech or translation prevent stale evidence from being used.
An applicable applied review takes priority, and current frames must still confirm
the action and landmarks. Older cached reviews gain this index when reused by a
category-review pass, without repeating unchanged model requests.

Each shot starts fresh tracking. Distance or relative displacement produces an
L0 curve; no 3D pose or additional motion axes are inferred. Raw measurements
remain available in Motion Studio. Reliable nonperiodic movement is retained
with a review note. Curves with substantial lost tracking, abrupt jumps or
negligible movement do not become automatic drafts. Lost intervals hold their
value instead of synthesizing repeated strokes.

**SAM3D** mode additionally offers **Vision + CoTracker fallback**, enabled by
default on new automatic runs. It evaluates whole automatic shots after the
SAM3D pass. A shot skips vision when a candidate has at least 80% crop coverage,
at most 3% abrupt jumps, score 0.55 and stroke strength 0.2. Otherwise vision
can propose a relative CoTracker curve. That candidate must have at least 85%
measured coverage, at most 3% jumps, 0.005 image-fraction movement, repeated
stroke strength 0.2 and score 0.5, and score above the SAM3D alternatives, before
it replaces the default. These are review heuristics, not accuracy probabilities.
Every extracted SAM3D candidate remains available for comparison.

## Bounded result review

After CoTracker finishes, vLLM first observes up to twelve clean frames in three
short sequences spread across the shot, including its middle. This request sees
no curve, tracking marks, prior verdict or category hints. A separate critique
then sees the curve, tracked target marks and shaded unobserved spans. Numerical
checks compare the script against the saved independent observations; a confident
model verdict cannot override contradictory or insufficient movement evidence.
The sequences are decoded once each rather than seeking separately for every frame. A good
curve follows relative movement and visible reversals, preserves pauses and
stroke-size changes, and does not invent strokes during lost tracking. Smoothness,
large range and regular rhythm alone are not evidence of correct motion.

Physical approach maps toward 0 and separation toward 100. The reviewer checks
body-relative motion, so an upward movement on screen can require an inverted
curve when the participants' positions are reversed. Inversion needs at least four
confident comparisons, both directions, and evidence in at least two sequences. Mistimed reversals are reported separately;
an inversion is not accepted as a timing repair.

Each shot allows one proposal and at most one CoTracker retry with new visible
landmarks. A retry must improve measured coverage, gaps or jumps, or correct
independently observed timing while preserving tracking quality. Gain is capped at 1.25 and rejected when it clips peaks. Drift
removal uses the same peak/trough-envelope method as Motion Studio, separately
within observed sections; slow monotone motion and incomplete edge strokes stay.

A changed candidate gets one final original-versus-candidate visual comparison.
Only a confident, aligned improvement is accepted. The comparison cannot request
another round. Original, corrected and rejected attempts remain separate sources;
the best-curve chooser does not revert an accepted correction to its own original.
Manual Main edits, locked regions, manual marks and partial selections are protected.
Uncertain results keep their curves with a review note and cannot receive more
than two suggested stars. Confirmation only describes the sampled intervals,
not guaranteed alignment throughout the entire shot. SAM3D recovery candidates
are checked against the same independent observations when available.

Proposals and decisions are cached by source, curve, context and model. Resuming
does not repeat reviews or stack gain/drift/inversion edits. Disable Use cache to
explicitly rerun a review. Independent observations, initial reviews, CPU-only curve edits and final
comparisons share one vLLM lease. Only a CoTracker retry splits the lease, releasing
local vLLM before tracking and waking it for the final comparison. Sampled-frame judgments remain
heuristics and need checking on real clips, especially for fast or hidden motion.

Locked regions, manual anchor choices, explicit preferred-anchor presets and
existing Main edit protections are retained. Automatic recovery processes a
whole shot; selecting only part of one does not trigger new automatic point
placement. Existing disabled regions stay disabled. Newly discovered shots
without a person crop can go directly to vision when fallback is enabled.

## Model sharing and caching

All visual annotations for a clip run before its CoTracker passes. Requests
share one vLLM lease but use separate prompts and context windows. The local
controller retains its configured level-2 offload behavior. ComfyUI models are
released before waking local vLLM, and local vLLM release must finish before tracking.
The main server on another machine stays loaded between annotations, local
tracking and reviews. This client never offloads or stops it; the server's own
idle policy still applies. Busy main requests use the local fallback when enabled.
Cancellation and GPU handoff failures stop the pass; optional annotation or
service failures leave the SAM3D results available for review.

The CoTracker-only queue also prepares up to eight shots from four downloaded
clips at a time. It consumes that prepared group before extending lookahead,
avoiding a wake for just one new clip on every iteration. Future clips' plans,
scripts and approval state are not edited by this preparation. Missing downloads
are left to the queue's normal download step; downloading the waiting queue first
lets more clips share a vision lease.

Annotations, including negative results, and tracking trajectories are cached.
The annotation key includes the source fingerprint, shot range, categories,
tags, connection/model settings and annotation version. Fully cached batches
never wake vLLM. Changed cuts or context invalidate the relevant entries.
Replacing server weights under an unchanged model identifier requires disabling
Use cache for a rerun. Lookahead is disabled for such uncached runs.

## Local check

On 2026-10-05, the same two frame sets took **17.17 seconds** with separate
level-2 wake/offload cycles and **12.97 seconds** with a shared lease in a warm,
reverse-order comparison: about **24% less vision time**. Each response retained
its own scene and point annotations. The first cold pass was slower and is not
used for that comparison. This small test does not predict total queue throughput.

Unit and browser checks cover per-cut isolation, direct mode without SAM3D,
locks/manual choices, poor and nonperiodic curves, cache reuse, cancellation,
queue mode persistence and grouped GPU release before tracking.

## Qwen4 tracking on Unraid Power

The Power worker can select Qwen4 for automatic target placement, shot lookahead
and curve review. Set `tracking_vision_profile` to `qwen4_fp8` in the worker's
`motion-worker.json`. Its managed endpoint is
`http://192.168.1.12:18004/v1` and its model ID is
`Qwen/Qwen4-35B-A3B-FP8`. Include the endpoint in `shared_gpu_vllm_urls` on
the machine that runs both inference and tracking. Removing the profile setting
restores the library's saved vision selection. Reading order, references and
other Series Maker settings are independent of this worker setting.

The [tracking server Dockerfile](../extras/qwen4-tracking/Dockerfile) uses
the existing Unraid on-demand controller. Publish container port 8000 on host
port 18004, mount the Hugging Face cache at `/models`, allow the NVIDIA GPU,
provide at least 16 GiB shared memory and map `host.docker.internal` to the host
gateway so the controller can check ComfyUI. The server defaults to
`chat_template_kwargs.reasoning_effort="off"` and accepts up to 12 images per
request. Automatic tracking preserves its per-stage sampling and output budgets.
Consecutive annotations reuse the loaded model within a session. The session
releases the inference process when it finishes so tracking can reclaim VRAM.
Power keeps the on-demand controller running between jobs.

The tracking image gives vLLM up to ten seconds to finish cleanup on shutdown.
This grace period is separate from the controller's ten-minute idle timer.
During startup, the image runs vLLM's built-in mixed prefill and decode warmup
at six intermediate token counts. These batches exercise attention and expert
routing before clients connect. The extra warmup is specific to the pinned
NVIDIA Qwen4 engine. Recheck the build hook when updating vLLM.

To verify a deployment, wait for the GPU and ComfyUI queue to be idle. Check
for `Qwen4 intermediate prefill warmup` before the server reports ready. Send
a short text request and a multi-image request, then unload the idle server.
Check for first-request compilation warnings, forced EngineCore termination and
leftover semaphore warnings. Confirm GPU memory returns to its pre-load level.

On December 11, 2026, Power tested 12 four-second windows from different
creators against their manually approved curves. Each Qwen4 run received the
same three frames per window, the same placement prompt and an initial 3,600-token
output budget. The Flash-Next comparison reused its saved placements for those
frames. All runs used the same CoTracker and curve selector.

| Placement model | Curves selected | Curves meeting the threshold | Median placement time with model loaded |
| --- | ---: | ---: | ---: |
| Flash-Next, saved placements | 9/12 | 6/12 | — |
| Qwen4, reasoning off | 10/12 | 6/12 | 2.5 s |
| Qwen4, low reasoning | 2/12 | 2/12 | 11.8 s |
| Qwen4, high reasoning | 0/12 | 0/12 | 20.3 s |
| Qwen4, high with capped requests retried at 8,192 tokens | 2/12 | 1/12 | 53.3 s including retries |

A curve passed when it had correlation ≥ 0.80 with the approved curve, mean
absolute position error ≤ 15 and tracked coverage ≥ 85%. Four low-reasoning
and nine high-reasoning requests exhausted the initial output budget. All nine
capped high-reasoning requests returned an empty final answer. Six completed on
retry. One produced a passing curve for a clip where reasoning off had yielded
no curve. All Qwen4 runs confirmed full model
unload before CoTracker started. These measurements cover target placement and
curve selection on short windows. Full clips can contain additional cuts and
tracking failures.

### Measuring changes against approved scripts

Run `python scripts/compare_draft_curves.py paired-curves.json` on a local
export of matched intervals. Each row has `start_ms`, `end_ms`, an
`approved` action list, and `before` and `after` results containing
`actions` and a `coverage` fraction. Use an empty action list for a
failed attempt. Keep the approved script separate from model inputs.

The comparison samples the original timeline every 40 ms. It keeps missing
or flat results in the total and calculates mean position error, correlation
and turning-point F1 on intervals with motion in both versions. A matched
turn must have the same direction and be within 120 ms of its counterpart.
The pass threshold is the same as in the table above.
