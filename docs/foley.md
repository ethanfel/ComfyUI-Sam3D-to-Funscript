# Foley and voice for existing clips

Open a clip in the Folder workspace, then expand **Foley & voice** below its review controls.

1. Choose an **Audio mode**, write a short **Sound direction**, then click **Generate prompt**. The configured vLLM vision model describes chronological samples from the clip. You can edit the resulting prompt or write one yourself.
2. Choose **H3 video size** and **Segment length (seconds)**, then click **Generate Foley**, **Generate Inner voice + Foley** or **Generate Voice + Foley**. The default **0** generates the whole clip without splitting. Set 1–3600 seconds to split longer clips explicitly. H3 sees the working video with its video latent frozen and generates the audio. The original file is never changed.
3. Choose a take in **Preview only** and listen. **Set as clip default** applies it to the clip in its original categories. To use it only in an extra category, use **Add take to category** instead. The usage status shows where the take is applied and the current clip default. To revert the default, preview **Original soundtrack**, then click **Restore original as default**.

The selected soundtrack also plays in the clip editors. Original resolution, frame timestamps and funscript timing stay intact: preview files copy the original compressed video stream and add the generated audio. Working copies only condition the generator.

## Community audio prompt examples

**Models & prompt writer → Consult community audio prompts** is on by default and
remembered per folder. Both **Generate prompt** and **Auto Foley** use it. Set the
**LoRA Manager URL** to the server holding your cached Community examples (local
default: `http://127.0.0.1:8189`). It uses the same `/api/lm/examples/search` and
`get` research API as H3 Animator's `lora-community` integration.

The queued request snapshots the clip's effective tags and known Civitai tag IDs,
including user edits and exclusions. The vision model checks those tags against
the frames and chooses up to four useful action, material or setting tags per
search. Separate Manager tag searches are combined across all cached H3 LoRAs,
up to 240 candidates per search, rather than requiring every tag to match or
restricting research to the selected generation LoRA.

Candidates are ranked by weighted overlap with the clip's tags; distinctive tags
and the vision model's chosen scene tags carry more weight. The LLM sees the
matched tags, relevance score, original tags, and the API's separate likes-plus-
hearts ranking. Popularity breaks equal relevance scores. The first results favor
different LoRAs, and duplicate posts are merged. Missing tags stay unknown.
The LLM gets up to twelve candidates per search and can retrieve up to eight
original prompts before writing yours, with six searches and twenty tool calls
maximum. Pagination permits deeper searches within those limits.

Research has a separate context budget. The server's measured input usage reserves
room for the finished prompt, including the cost of the source images. Large
results are condensed into explicitly marked excerpts that prioritize original
soundscape wording; older search exchanges are removed as whole tool batches.
The final writer receives the original clip request and selected evidence, without
the accumulated search conversation. Full retrieved originals remain in the local
cache. If the server still reports a context limit, writing retries with less
community evidence within the same load/offload cycle. Clip frames, user direction,
dialogue and timing are preserved. Only when the source alone nearly fills the
window is the output allowance reduced; an oversized source fails clearly rather
than being silently truncated.

**Include Civitai search**, also remembered per folder, exposes `civitai_search`
and `civitai_get` to the same prompt writer. This searches live H3 videos beyond
installed LoRAs, resolves tag names to Civitai IDs, requests original prompt
metadata, and applies the same tag relevance ranking. It reuses the Civitai
browser's saved API key on the server; credentials never enter prompts, tool
results, job metadata or research reports. Only returned example IDs can be read.
Unresolvable tags do not fall back to an unrelated global feed. Identical videos
found through both providers count once. If one provider is unavailable, the
other remains usable.

Search excerpts are never treated as complete prompts. It adapts relevant audio
wording while keeping your clip, direction, audio mode, dialogue, timing and voice
reference in control. It does not apply community LoRAs, settings or workflows.
These are tag/keyword matches, not visual embeddings; example audio is not auditioned
and popularity does not establish audio quality. No media download or fresh Community collection is
performed. The entire research conversation shares one vLLM load/offload cycle.

**Community prompt examples** below the sound prompt lists the sources consulted,
their matched tags and reaction scores.
Full retrieved prompts and search records stay locally in the clip's
`cache/prompt-research/<request-id>.json`. If the Manager is unavailable, there
are no useful examples, or vLLM does not support tools, generation continues from
the clip and direction; the panel reports that limitation. Turn the switch off
to skip research.

The writer describes concrete sounds in `overall_soundscape`, rather than the
production label “Foley”: source, texture, rhythm, distance and room acoustics as
appropriate. Dialogue stays in `integrated_multimodal_description`. This follows
the [official H3 base prompt guide](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/docs/VIDEO_PROMPT_WRITING_GUIDE_base_en.md).
Existing saved prompts and exact dialogue are not rewritten automatically.

## Auto Foley

Choose your **Audio mode** and **Text profile**, then click **Auto Foley** beside the
profile controls. It applies that profile (or the mode's default; without either,
your current direction), extracts the original speech, generates a fresh prompt,
then generates a new audio take with the current model, voice and generation settings.
The initial audio mode stays selected throughout. Plain Foley keeps dialogue off.

Voice modes automatically use the extracted timing and retain your **Keep original
words / Replace words** choice. In Replace words, the profile's rewrite direction
guides the new dialogue; exact **Words to speak** use the span from the first original
word to the last. These options are available before extraction. Existing edited lines are kept when they still match the extracted
timing. With no recognized speech, it continues with the chosen mode and profile
without timed dialogue. Review the resulting take before setting it as the default
or assigning it to a category.

New clips start with the folder's last-used audio mode, text profile, direction,
words, Keep/Replace words choice, rewrite direction and delivery matching. Models,
voice selection and generation settings also retain their saved folder values.
Existing clip edits take priority. Transcript IDs, timestamps and edited dialogue
lines are never copied from another clip; Auto Foley extracts this clip's timings.

The sequence is one native ComfyUI queue job, with progress for speech, prompt and
audio. You can switch clips or close the tab. **Stop Auto Foley** stops at the next
cancellation check. **Retry request** resumes from the failed/interrupted stage;
completed extraction and prompt steps are saved, and generated segments keep the
normal retry cache. The queued profile, audio mode, settings and selected voice are
snapshots, so later changes do not alter a retry. No clip approval, soundtrack
selection, category assignment or HF upload happens automatically.

## Saved text profiles

The **Text profile** controls above Sound direction save **Sound direction**,
**Words to speak** and **Rewrite direction**. Open **Save / manage text profiles**, name the profile and
choose **Save as new profile**. Choose a saved profile and click **Apply** to fill
all three fields. **Update profile** replaces the selected profile with the current
text; **Delete profile** removes it without clearing the clip’s text.

Check **Default for Foley / Voice + Foley / Inner voice + Foley** to fill new clips
automatically for that mode. Uncheck it for manual application only. Each mode can
have its own default. Saved clip text and unsaved local edits take priority;
background refreshes do not reapply profiles. Profiles are saved on this ComfyUI
installation and shared across folders and browsers.

Profiles do not contain generated prompts, timing lines, generation settings or
soundtrack selections. Applying different profile text keeps an existing sound
prompt visible but requires regenerating or editing it before audio generation.
If timed dialogue is enabled, its clip-specific lines remain in use; turn it off
to use the profile’s Words to speak. Rewrite direction is used under **Original
speech & timing → Replace words**. Loading a clip's timings preserves that direction;
profiles never copy timestamps or per-line replacement words between clips.
Older profiles without a rewrite field leave the clip's existing rewrite direction
alone. Use **Update profile** to add it to an existing profile.

## Voice references

**Voice + Foley** and **Inner voice + Foley** default to **Voice reference →
Random from voice library**. Each new generation chooses one approved audio
preview from the private `ethanfel/private-voice-library` dataset's `curated`
catalogue. **None · use prompt only** disables this for new requests. Regular
Foley does not load a voice. Old queued requests retain their original behavior.

To pick a particular voice, set **Voice reference → Choose a voice**, search by
name or language, and select it in **Library voice**. **Listen to sample** plays
the approved reference without generating a take. Searching and selecting names
does not download audio. The selected voice is saved with the folder's generation
settings and reused for new takes until changed. Queuing a take pins the exact
sample and revision; later catalogue updates do not change that job or its retries.
If a selected voice disappears, choose another explicitly; it never silently
switches to a random voice. Random selection remains available.

Open **Voice library & HF access → Refresh catalogue** to update the local list;
the first generation or opening **Choose a voice** fetches it automatically if
needed. Only samples you preview or generate with are downloaded. Each is pinned
to its catalogue commit and checked against
the approved SHA-256 before use. Every segment and retry of a take keeps the
same voice, even if the catalogue changes. The chosen name is shown on the job
and in the take selector. In Random mode, a new take draws again and may occasionally repeat.

The existing Hugging Face login is reused. Alternatively, save a read token in
this panel. Its dedicated file is `$XDG_CONFIG_HOME/sam3d-funscript/voice-library-token`
(default `~/.config/sam3d-funscript/voice-library-token`) with owner-only read/write
permissions. It never enters browser drafts, Foley settings, prompts or dataset
uploads. **Forget saved token** removes this dedicated credential and falls back
to the existing HF login. It does not delete cached audio or log out other HF tools.

H3 receives the sample through native audio-reference conditioning (`<Audio 1>`),
encoded once per take by the audio VAE. The video latent stays frozen. The prompt
asks for the sample's voice identity with the requested words, timing and Foley,
without copying its sample dialogue or background. The reference is not mixed
directly into the generated soundtrack. The vLLM prompt writer receives the
reference instruction, not the sample audio.

Voice prompts use one short cue inside `integrated_multimodal_description`:
**(S1) uses the voice from &lt;Audio 1&gt;.** Existing reference descriptions are
kept without adding another cue. Prompt-writing instructions stay with vLLM;
they are not prepended to the H3 prompt. The old generated opening boilerplate
is removed when a prompt is opened, saved or used for generation, including
browser drafts. Dialogue and timing are preserved. Selecting None removes the
automatic cue; custom reference instructions still require review.
The hint below Sound prompt identifies the selected voice, or explains that
Random assigns one at generation. Voice names and private library paths are
not inserted into prompts or sent to the prompt writer.

Voice identity is guidance, not guaranteed cloning. The catalogue currently has
short 2.5-second audition samples; checkpoint behavior and sample clarity affect
similarity. A Ref2VA/reference-trained hybrid is preferable for this conditioning;
pure FL2VA checkpoints may ignore it. All installed H3 checkpoint choices remain
available. Listen to a take before applying it. No RVC weights are downloaded.

Library descriptors and samples stay local; exporting a selected take includes
its generated soundtrack, not its private voice sample or library provenance.

## Video size and reuse

**H3 video size** offers 0.3, 0.5, 0.75, 1, 1.5 and 2 MP, plus **Source size**.
These are working-size limits: small sources are not enlarged to fill the selected
megapixel budget; dimensions are aligned to H3’s 32-pixel grid. Existing size
choices are preserved. Larger inputs require more memory and sampling time.
Choose the size that sounds best for your clip; higher resolution does not
guarantee better audio.

**Models & prompt writer → vLLM preview size** controls only the small working
copy used to prepare prompt thumbnails (0.3 MP by default). It does not reduce
H3’s video input. Prompt thumbnails still fit the existing 480 × 270 layout.

The video VAE encoding and first conditioning frame are cached locally under the
clip’s `cache/video-latents` directory. Later takes reuse them without decoding
all video frames or loading the video VAE again. Changing the prompt, seed,
H3 checkpoint, LoRA or audio VAE can reuse the encoding. Changes to the source,
working copy/size, video VAE file or segment boundaries create a new encoding.
Progress reports **Reusing cached video encoding** on a hit. Cached tensors retain
their original precision; this does not approximate the H3 sampler or reuse audio.
Each take still runs prompt conditioning and audio sampling. Cache files use disk
space and can be removed while generation is idle; they rebuild on demand.
Old queued requests and retries keep their saved sizes and segment boundaries.

## Local vLLM fallback

Under **Models & prompt writer → Prompt writer · vLLM**, **Use local when main
is busy or unavailable** is enabled by default. The local fallback is `http://127.0.0.1:8002/v1`; leave **Local vision model**
empty to use the single model advertised by that server. These settings save with
the folder and clip, and queued requests keep their saved settings. Video
alternatives have the same controls under **Models and vLLM**.

Enable **Always use local (skip main)** to use the local server directly, even if
the main server is available or automatic fallback is off. It uses the same
load/offload cycle and saves with your settings. Turn it off to restore the
automatic fallback choice. Changes apply to new requests; queued jobs and retries
keep their original choice.

Prompt generation tries the main server again for each request. A busy controller,
connection failure, timeout or temporary HTTP error switches that request to the
fallback. Authentication and invalid-request errors are not retried elsewhere.
Models load through the on-demand controller; local loading first releases
ComfyUI's cached GPU models from inside the executing node. After the prompt,
the controller must confirm level-2 offload or full-process stop, including after
an error or cancellation. A server already handling another request is left alone.
The local fallback requires an on-demand controller and vision enabled (not
`LANGUAGE_MODEL_ONLY=true`). This follows H3 Animator's
handoff approach; its controller handles the weight reload required by
[vLLM level-2 sleep](https://docs.vllm.ai/en/latest/features/sleep_mode/).

With `IDLE_OFFLOAD_MODE=level2`, subsequent requests wake the existing process;
the client does not restart it to retry a failed completion. The progress message
distinguishes waking from a cold load. Sleep/wake transitions already in progress
are treated as busy so another request cannot take over that handoff.

## Audio modes

- **Foley** requests physical sounds and ambience. This remains the default for existing clips and requests.
- **Inner voice + Foley** combines the character's private thoughts as an intimate off-screen voice-over with physical Foley and scene ambience, independent of mouth movement.
- **Voice + Foley** combines speech spoken aloud with physical Foley and scene ambience. The original picture remains fixed, so this does not generate lip sync.

Both voice modes request a single mixed soundtrack with audible action sounds under and between lines, balanced for clear words. Timed dialogue windows constrain speech; they do not silence Foley during pauses. For an isolated voice, request **dry voice only, no Foley or ambience** in Sound direction. Generate a new prompt to apply these instructions to an existing draft; saved prompts and finished takes are preserved.

For either voice mode, describe the voice, language and delivery in **Sound direction**. Optionally fill **Words to speak** with the exact dialogue in its original language; otherwise vLLM drafts short lines from the direction and clip. The prompt asks for H3 speaker IDs and `<d>[Language]…</d>` dialogue blocks. Review the result before generation. A manual prompt also works without vLLM.

Switching modes updates an untouched default direction and preserves custom directions. Existing prompts stay visible, but changing the mode or words requires generating a fresh prompt or editing it to match before audio generation. These edits survive navigation. Mode and words are saved per clip; queued requests and retries keep their original choices. Take labels and exported audio metadata record the generated mode.

All modes support the same models, LoRA, soundtrack replacement and extra categories. Whole-clip generation avoids independently generated speech segments; if you choose splitting, review the joins for repeated or interrupted dialogue. Prompt instructions guide delivery but do not guarantee exact pronunciation or voice consistency.

## Reuse original speech timing

Expand **Original speech & timing** and click **Extract original speech**. This reads
the original video's soundtrack, even if a generated take is currently selected.
It saves the recognized words, estimated word start/end times, recognition
confidence, language and phrase windows locally. Extraction runs through the
ComfyUI queue with [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
on GPU in FP16 by default, with **CPU · int8** selectable. The device choice is
remembered and shared with the category speech batch. GPU extraction first offloads
idle local vLLM and ComfyUI models; Whisper is unloaded before prompt or H3
generation, including on stop or error. The Python package must be installed in
ComfyUI's environment. Changing device or GPU batch size reuses existing saved transcripts.
**GPU batch** defaults to 4, decoding audio windows together in both the initial
pass and Detailed short-word recovery. Set 1 for sequential decoding or to reduce
VRAM usage; CPU always uses sequential decoding. [faster-whisper batching](https://github.com/SYSTRAN/faster-whisper#batched-transcription)
can produce different recognition results, so keep reviewing saved word timings.
On Linux, CTranslate2's CUDA 12 backend needs cuBLAS 12 and cuDNN 9. If the
environment only has CUDA 13 PyTorch, install `nvidia-cublas-cu12` alongside it;
the speech loader finds pip's libraries without changing the launch command.
See [faster-whisper GPU requirements](https://github.com/SYSTRAN/faster-whisper#gpu). The default Small model is faster; Medium, Large v3 and
Large v3 Turbo are also selectable. First use may download the selected model's
weights; the original audio is not sent to a speech service. Repeating the request
reuses saved timings for the same file, model, language and detection mode.
Transcripts are stored in a local SQLite database outside temporary output
caches. **Folder workspace → Categories → Extract missing speech** prepares a
whole library incrementally; Foley reads those same records. See
[Category manager](category-manager.md) for storage and resume behavior.

**Detailed · recover short words** is the default detection mode. After the first
pass, it checks overlapping four-second windows with transcript gaps without the
silence filter. It can recover isolated words that a whole-clip pass skips.
The recovery pass keeps existing words, rejects low-confidence or partial-edge
words, and merges overlapping detections on the original timeline. Review the
added words: model confidence is not a guarantee of correctness. It takes longer
than **Standard · faster**, which uses the original single pass. The choice is
saved with the folder's Foley settings. Changing extraction settings and clicking
**Extract original speech** creates or reuses a result for those settings.
Extraction does not replace your adopted dialogue edits; choose **Use these timings**
when you are ready to use the new result.

The recognized transcript opens as soon as extraction finishes. **View transcript**
beside the job status returns to it, with line playback and expandable word times.
Viewing it does not change the prompt or enable dialogue. The indicator beside
**Generate prompt** says whether speech timing will be included.

Click **Use these timings** to fill dialogue windows. This selects Voice if the
current mode is Foley; you can switch to Inner voice. **Keep original words**
reuses the recognized text. Choose **Replace words** to type exact replacement
lines, or leave a replacement empty and write a **Rewrite direction** for vLLM.
**Match original delivery** requests similar syllable count, word rhythm, stressed
beats, pauses, vowel shapes and prominent consonant closures while conveying the
new meaning. It preserves exact replacement words when supplied. These are
prompting instructions: transcription does not measure phonemes or stress, and
H3 does not guarantee exact timing, pronunciation or lip sync.

Each row offers **Hear original**, editable phrase start/end times, and expandable
original word timings. Review recognition before using it; to correct a recognized
word, select Replace words and enter the corrected line. The stored original
transcript stays separate from replacement edits. Use timed dialogue can be
unchecked to return to the untimed Words to speak field. New extraction results
never discard line edits automatically; Use these timings explicitly adopts them.
Changing words, windows or delivery matching requires a fresh or manually edited
prompt. Queued jobs and retries retain their own timing snapshot. Segment prompts
receive local cue offsets and instructions to omit dialogue outside their window;
whole-clip generation remains preferable for continuous speech.

Silent videos and non-verbal audio can return no words. Original transcripts and
word timings remain in the local speech database and are not added to the public
audio catalog. Exported takes keep the resulting generation prompt as before.

## Extra categories for a soundtrack

Under **Foley → Preview only**, choose a finished take, then enter a category under **Use this take in extra categories** (existing or new, including `folder/category`) and click **Add take to category**. Repeat to classify that take in several categories. Each take can have its own assignments. Remove an assignment with its × button; the take, original video and scripts are kept.

The **Folders / categories** filter includes these assignments. Choosing one plays the matching Foley while keeping the same clip identity, Main draft and saved scripts. A clip appears once when several selected categories match. When multiple takes match, the default take wins if present; otherwise the first matching take is previewed. Whole folder and the physical folder keep the chosen default soundtrack. The Preview selector still lets you listen to another take.

**Set as clip default** remains independent: it replaces the default soundtrack without requiring any extra category. Adding or removing categories never changes that default. No extra video, script copy or physical category folder is created by classification. Playback may reuse the existing temporary remux cache.

## Delete an unwanted take

Choose the take in **Preview only**, click **Delete take…**, then **Delete permanently**. The confirmation lists its default and category usage. Deletion removes its local generated audio, cached preview and segments. If it was the clip default, the original soundtrack becomes the default again; its extra category assignments are removed. Other takes, the original video, scripts, prompt edits and speech timing cache are kept. A running request for this clip must finish or stop first.

The next dataset export records the removed assignments. Deletion does not remove files or encrypted backups already uploaded to HF.

## Requirements and queue behavior

The default vLLM URL/model match H3 Animator and can be changed under **Models & vLLM**. This is a separate vision service; a server memory refusal is shown in the job status and can be retried. Manual prompts remain available when that service cannot run.

H3 generation requires a compatible native MiniMax H3 audio/video checkpoint, its text encoder, video/audio VAEs, and `MiniMaxH3ChainAudioRefineSampler` from the Context Loop extension. The H3 model picker uses ComfyUI's installed diffusion-model list, including custom filenames such as 10Eros. Copy checkpoints into `ComfyUI/models/diffusion_models/`, click **Refresh model list**, choose the file and save. The selected file is checked for H3 audio/video weights and a complete copy before queuing. Refreshing preserves unsaved prompts and model choices; a missing file stays marked unavailable until restored or replaced. Foley runs in ComfyUI's normal queue. It does not start a competing background GPU worker or stop other workflows.

Segment length is your choice; longer spans use more memory. A nonzero length uses half-second overlaps, trimmed and blended on the original clock. These segments generate independently, so a crossfade does not guarantee consistent sound across joins. Finished segments are cached. **Stop after generation** (whole clip) or **Stop after segment** leaves existing takes intact; **Retry request** reuses the completed segments and the original request's saved length, even if you subsequently change the workspace setting. Requests created before this control existed keep their original eight-second boundaries on retry. New requests default to the whole clip. A restarted server marks interrupted requests for explicit retry. Queued requests and soundtrack choices use the folder's durable recovery storage.

**Models & vLLM → H3 LoRA** accepts one installed LoRA and a model strength (default 1.0). Choose a LoRA compatible with your H3 checkpoint; **None** or strength 0 bypasses it. The choice is saved with each request and take, so retries reuse the same LoRA and strength. **Refresh model list** updates checkpoints and LoRAs without discarding unsaved input. Background status checks reuse the model list and leave the refresh button stable.

**Use Kitchen attention**, beside the generation settings, selects ComfyUI's native Comfy Kitchen INT8 attention for the Foley H3 model. Off follows ComfyUI's default attention. The choice is remembered for this folder across clips and browser refreshes, and saved to the workspace with the next save or generation request. Queued jobs, retries and completed takes retain their own setting. It applies to Foley and both voice modes, without changing other workflows, the text encoder or VAEs. If the backend is unavailable, generation reports it rather than silently using a different backend.

Direction and prompt edits survive clip navigation in this browser. **Save direction & prompt**, **Generate prompt**, and **Generate Foley** save them to the workspace. The UI only polls Foley status while its panel is open.

## Dataset and playback

Foley is independent of **Audio sync**, script approval, quality, intensity and tags. A metadata-only video can have a selected Foley soundtrack without any funscript.

The normal dataset upload includes the default and classified lossless FLAC files under `audio/<video-key-prefix>/<video-key>/<audio-sha256>.flac`. Both catalogs keep a nullable `foley` object with the relative path, checksum, duration, sample rate, prompt and generation settings. Original Civitai identity is retained. When multiple local copies share that identity, the latest explicit soundtrack choice wins, including a switch back to the original; unclassified obsolete audio takes are omitted. Original videos/audio, short instructions, unclassified, unselected takes, API URLs and private notes remain local. Nothing is uploaded by generating or selecting a take.

Catalogs also expose `original_category_paths` and `foley_variants`: each variant has an `id`, `category_paths`, `categories_updated_at`, and the audio descriptor. They share the existing video key and script files. Empty category lists are removal markers. Players supporting dual classification should choose audio from the matching variant without duplicating the video. Older players can continue reading the default `foley` field.

An **Encrypted category** upload includes matching classified FLAC takes and their metadata inside the encrypted snapshot, alongside the same scripts. An audio-only category export also sets `foley` to the matching take for older players. Assignments outside the selected main category are excluded. No separate plaintext audio file is uploaded by that operation. A normal public upload still exports default and classified audio unencrypted. **Upload all videos · encrypted** stores the original video once and separate encrypted Foley audio linked to it, including classified takes; it does not upload a duplicate video per soundtrack.

FunCiv imports this video metadata, including linked local copies. Playlist preview/export downloads the selected audio, verifies its checksum and uses a cached remux with the original video stream. If the asset is unavailable or incompatible, it falls back to the original. Song compositions keep their existing song-audio behavior. Refresh the dataset after uploading a new selection.

## Validation

`tests/test_foley.py` covers request durability, cancellation/retry, duplicate submission, label isolation, proxy caching, unchanged video packets, segment timing and metadata-only export. `tests/test_foley_browser.mjs` exercises prompt generation controls, navigation, explicit selection, source fallback and cached playback in Chrome. The frame-route suite checks native queue submission and cancellation. FunCiv's `tests/composer/foley.test.mjs` checks catalog aliases, verified downloads, cache reuse, picture preservation and original fallback.
