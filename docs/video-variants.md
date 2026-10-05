# Video variants

Open **Folder workspace → Video variants**, immediately after Civitai browser.
This view lists local clips with a valid saved Main funscript. Search by video
name or category, then choose a clip without opening its processing editors.

1. Upload a face reference, a body reference, or both.
   These images define the new appearance, and do **not** need the source mask.
   Crop references to the intended person; reference backgrounds are not
   automatically removed.
2. Describe the subject to mask and choose a seed time. **Use current frame**
   copies the original player's time. **Create mask** uses SAM3 to find that
   subject, then SAM2Matting propagates its mask. For manual selection, choose
   **Draw initial mask**: paint over the subject in the **original video**,
   erase unwanted areas, or click an outline and fill it. The editor includes
   undo/redo, zoom, and a black-and-white mask view. Choose **Save initial mask**,
   then **Create mask** to track it through the clip. The green painted area
   is replaced; the original background outside it is kept. Paint only one
   frame, then review the propagated mask preview.
   A saved manual mask bypasses text detection. **Edit initial mask** reopens
   it; **Remove manual mask** returns to automatic text detection. Uploading
   a white-on-black seed mask is also available. If text detection misses the
   subject, try another frame or description, lower detection confidence, or
   use the drawing editor.
3. Enter an edit direction and choose **Generate prompt with vLLM**, or write
   the H3 prompt directly. The source is `<Video 1>`; supplied images become
   `<Picture 1>` and, when there are two references, `<Picture 2>`.
4. Choose the **H3 model** and **Acceleration** independently. The checkpoint
   dropdown uses ComfyUI's installed diffusion-model inventory, including
   custom names such as Eros. Refreshing the list preserves your selection.
5. **Create alternative** saves a new version. Existing alternatives remain in
   the preview dropdown and can be renamed. Play both previews together and
   click the shared script curve to seek.

The two acceleration profiles are:

| Profile | LoRA | Strength | Sampling |
| --- | --- | --- | --- |
| DMD | `minimax_h3_dmd_ref2va_8step_turbo_pruned.safetensors` | 1.0 | 8 steps, Euler, simple, video/audio shifts 12/3 |
| DMAD | `minimax_h3_DMAD_4step_full_lora_avg_rank_39_bf16.safetensors` | 0.8 | 4 steps, Euler, beta 0.5/0.7, video/audio shifts 12/2 |

DMAD follows the local H3 Animator preset. It is a community inference preset,
distinct from the [upstream DMAD sampling recipe](https://github.com/Yzmblog/DMAD).
The **Guide LoRA** selector provides an optional additional appearance/guide
LoRA and strength. Use a compatible guide LoRA, rather than stacking another
acceleration LoRA. Model compatibility is checked on the selected checkpoint;
model files are not opened just to populate the list.

The implementation uses [BFSNodes](https://github.com/alisson-anjos/ComfyUI-BFSNodes)
for native H3 reference-video and face/body conditioning. SAM2Matting supplies
the source subject mask; the rendered subject is composited onto the original
background. BiRefNet is not required. Optional aligned guidance is available
under **Models and vLLM → Motion guide**.

Video size is independent of Foley. The supplied WIP workflow defaults are
**0.5 MP**, **size multiple 128**, and **24 FPS**. Video size is an editable
number: use 0.3 or 0.5 MP, or larger values such as 1, 2, 4 or 8 MP, up to
16 MP. The tab shows the resulting pixel dimensions. Like BFSShotPlanner,
both sides are rounded to the nearest size multiple, then the source is
resized to cover and center-cropped to those dimensions. Small sources can
be enlarged. For example, a 720 × 1280 source at the workflow defaults becomes
512 × 896; at 2 MP it becomes 1024 × 1920.

Reference images have their own **0.3 MP, Lanczos** resize, matching the WIP
reference-image node. Changing video size or the size multiple requires a new
mask; existing alternatives remain available. Interrupted requests captured
before this correction retain their original dimensions when retried.

Four-second render segments respect detected scene cuts. Extra frames satisfy H3's frame
grid and are trimmed; overlap is blended only at continuous-motion boundaries.
Original duration and soundtrack are retained. This preserves the script's
timeline, but generated motion can still differ: review alignment before use.

Each alternative records its source fingerprint, prompt, references, model,
LoRAs and seed, and points to the original clip's script owner. Scripts are
not duplicated internally. Downloads read the original's current saved scripts. **Download scripts (ZIP)**
includes every saved axis with filenames matching the selected alternative.

References, masks, videos and completed render segments live under
`output/sam3d_funscript/variants/<folder>/<clip>/`. Folder records include the
variant index and participate in the existing transactional folder recovery
system. This protects metadata from a lost folder JSON; it does not replace
backups of generated media. Each render also writes a `variant.json` manifest.

Mask, prompt and generation jobs use ComfyUI's normal queue. **Stop this request**
removes its waiting job or interrupts that job if it is running. **Retry
interrupted request** reuses completed segments with the original captured
settings; changed source or model files require a new render. No job resumes
automatically after a restart. Unsaved form edits survive navigation within
the browser session; **Save settings & prompt** persists them with the project.
Mask drawings are retained per clip while this page stays open, including when
navigating away or closing the editor. **Save initial mask** persists the PNG
and its source-frame time together; unsaved drawings do not survive a reload.
Failed uploads leave the editor open for retry. Saving a seed does not start
a GPU job; **Create mask** runs the propagation separately.
