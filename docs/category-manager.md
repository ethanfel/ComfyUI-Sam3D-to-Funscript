# Category manager

Open **Folder workspace → Categories**. The searchable list shows all existing
library categories, including folders without rules. Select a category to edit
its own rules; **No rules yet** means it has not been configured for automatic
sorting. **New** creates a category. **Rename…** explicitly changes the current
rule's path; selecting another category never renames it or copies its rules.

Use the arrow beside a parent category to collapse or expand its subcategories.
Click its name to edit its shared rules. Collapsed groups are remembered per library
in this browser. Search finds matching subcategories even inside collapsed groups;
clearing search restores the collapsed view.

In **Clips & suggested categories**, enable **Hide sorted** to show only clips
without an assigned category. Existing category folders, manual/automatic labels
and Foley category assignments count as sorted; proposed download destinations do
not. This choice is remembered per library in this browser. Hidden sorted clips
are also excluded from batch actions, even if they were selected earlier. Newly
assigned clips disappear from the filtered list after the assignment completes.

You can switch categories freely. Unsaved drafts are kept separately in this
browser tab, including across page refreshes. **Save rules** and **Reset edits**
affect only the open category. Saving commits the rule and updates the editor immediately,
without rescanning the media library or refreshing the outer workspace. Draft writes
are debounced while typing. Routine polling reads only rules and job progress; full
library scans happen on opening, explicit refresh or completion of batch work. On wide screens, tag search/suggestions, tag rules,
and spoken-word rules are side by side, with Save/Reset at the top.

- Match any/all tags or recognized words and phrases; optionally exclude either.
- Every populated tag and word group must match. A category requiring words is
  excluded when those words are absent or speech has not been extracted. Old
  **Either can match** rules follow this requirement without needing to be resaved.
- Require speech, no detected speech, or no original audio; optionally set a
  minimum word confidence. Missing extraction is never treated as silence.
- Tags match exactly after normal tag normalization. Words match whole words,
  ignoring case and punctuation: `yes` does not match `yesterday`.

## Clip length and copying categories

Set **Clip length · seconds → Min / Max** in a category rule. Blank means no limit;
bounds are inclusive. For example, a `Long clips` parent with Min `60` matches clips
of at least one minute and passes that limit to its subcategories. Length can be the
only rule, or an additional requirement alongside tags and words. Unknown lengths
never qualify for a length rule. **Tools → Filter length** narrows the review list
without changing saved rules. Each clip displays its length.

Lengths reuse current original-speech metadata when available. Otherwise, the app
reads the local video header without decoding frames or loading GPU models. Results
are saved in `clip-media.sqlite3` in the recovery directory and reused until the
source file changes. Rule saves and copies do not scan or probe the library.

Select a category and click **Copy…**. Choose this category alone, its whole branch,
or **All subcategories**, then choose or type the destination parent. The dialog
previews the resulting paths. For example, copying subcategories of `Regular` into
`Long clips` creates `Long clips/Walking`, `Long clips/Talking`, etc.

Copies retain tags, words, length limits, enabled state and inheritance settings.
They use the new ancestors when inheritance is enabled. Current edits to the selected
category are included without changing its original saved rule; descendants use
saved rules. Copies have independent identities. Existing destination categories
are skipped while the remaining categories are created; the result reports both
counts. Subcategories marked **No rules yet** are included, with automatic sorting
disabled until configured. All visible nesting levels are recreated. Selecting a
parent defaults to copying all its subcategories into the destination. No videos,
assignments or scripts are copied.

## Shared rules and one automatic destination

Select **Whole library · shared rules** to set conditions for every category, or
select a parent folder to set conditions shared by its subfolders. Missing parent
folders appear in the category list as soon as a child rule is saved.

Each level remains a separate requirement: a parent’s **Any** tags and the child’s
**Any** tags must both pass. The child can add tags, words or exclusions to refine
the shared rule. The inherited conditions are displayed separately from the child’s
editable fields. Uncheck **Use parent rules** to stop inheritance at that category;
its children can still inherit its own rules. Disabled rules contribute no conditions.
At least one positive condition somewhere in the enabled chain is required.

Choose a clip scope and click **Preview rule matches**. The first preview fills
missing per-clip Civitai scores in a background batch, then shows the matches.
**Cache missing Civitai tag scores** can also prepare them independently. Stop and
retry keep completed results, including clips for which the API returned no tags.

Automatic selection chooses at most one destination per clip. Only categories that
pass every condition enter the ranking. **A matching word or phrase always takes
priority over a category without matching words**, regardless of tag count or
Civitai score. Inherited and translated word matches get the same priority.
Detecting speech without matching a requested word does not get this priority.
Categories without word matches remain available as manual alternatives; they
cannot create a tie with word matches. A matching child supersedes its parent,
unless the child opted out of inherited words and has no word match of its own.

Within each priority level, support determines the order and recommendation.
Each distinct matching tag and phrase contributes, including inherited conditions;
duplicates across levels or repeated transcript words count once. Unmatched **Any**
alternatives add nothing. Tag support combines as the square root of the sum of
squared weights; word support adds 0.75 times the square root of the distinct phrase
count. A required speech state adds 0.25, and a matching length condition adds 0.25
once per chain. This gives diminishing returns within each
source while rewarding agreement between tags and spoken words.

Civitai’s per-clip `score` supplies bounded tag support; `upVotes - abs(downVotes)` is
used if score is absent. Missing scores use neutral tag support. The evidence shows
support from tags and words separately, with exact score/vote counts under each
match. These are ranking values, **not confidence percentages**. Civitai defines
these fields in its [VotableTagModel](https://github.com/civitai/civitai/blob/main/src/libs/tags.ts).
Scores within 0.025 at the highest priority level use a tiebreaker: matching tags
that occur on fewer tagged clips distinguish a narrower category from broad
appearance conditions. The evidence shows each tag's library frequency and says
when rarer tags broke the tie. Specificity is the support-weighted mean of
`log((tagged clips + 1) / (clips with tag + 1))`; differences under 0.05 remain
ambiguous, with no destination preselected. This only separates close scores;
it cannot override stronger support or word-match priority. Counts come from the
already-loaded library inventory, counting a tag once per clip. A changed tag
profile invalidates old previews. Choose unresolved ties after reviewing the clip.
The UI and server prevent applying several automatic destinations.

Each row has a thumbnail and **Watch clip** button. Watch, seek and listen to the
original clip beside its category choices. Choosing a category or background polling
keeps playback in place. Starting another video pauses the previous one; leaving the
tab, filtering the row out or changing pages unloads it. Videos load on demand.
**Open in workspace** remains available for editing. Narrow layouts keep choices next
to the preview where space allows, then stack them on small screens.

Click **Apply chosen categories** after reviewing the evidence. Applying replaces
previous rule-owned assignments while retaining deliberate manual labels, physical
folders and separately classified Foley takes. **Manual category** still allows
extra labels. Existing multiple labels are not silently changed merely by opening
the panel or saving rules; preview and apply to resolve old automatic assignments.

Previews use saved rules. Unsaved drafts are not included. Changed source files,
rules, tag scores or transcripts invalidate old previews. Labels appear in library
filters and dataset metadata, sharing the same video and scripts. They use the
clip’s default soundtrack; Foley classifications keep their own audio. Renaming or
deleting a managed category updates its labels, not physical folders or approval.

## Dominant tags and Civitai search

**Learn tags from existing categories** imports physical folders and assigned
categories, including their parents, and fills empty rules with several dominant
tags in **Any of these tags**. Existing tag or speech rules are preserved. Learning
keeps all unsaved drafts and skips their categories while learning the others. Save
each draft whenever you are ready. Learning does not assign clips; preview rule
matches before applying them.

The **Dominant tags from this category** list counts each tag once per clip, even
if the clip belongs through both a physical folder and a label. It includes clips
in subfolders and valid Foley classifications. A temporary download's proposed
destination is not a classified example. Counts use saved manual/local tags and
cached Civitai metadata, respecting excluded tags; learning makes no remote calls.

The list ranks tags by clip count and shows coverage here and elsewhere in the
library. Recommendations require at least two supporting clips, at least 50% of
the category's tagged clips, and at least ten percentage points higher coverage
than outside it when outside examples exist. Up to eight are used to initialize a
rule. The display shows the thirty most frequent tags plus any recommendations.
Missing tags are reported separately. You can select other displayed tags and
add them to **Any**, **All**, or **Exclude** without replacing existing text.

**Search Civitai tags** searches the selected site's actual tag list using the
same saved Civitai access as the browser. Type a name, then click a suggestion or
use arrows and Enter. Selected tags are added to the chosen rule field and kept
when you save the category. Searches are debounced and cached in `civitai-tags.sqlite3` in the recovery
directory for seven days, so reopening the page does not repeat the same query.
Keys include the site, rating filter and an account fingerprint; no token is stored
in this cache. Old responses cannot replace the current query. Free text remains available.
Per-clip names and scores are persisted in `civitai/video-metadata.json` under the
output root. Existing names-only records are upgraded once by the score batch.
Later ordinary browse responses do not overwrite their detailed scores. A forced
Civitai tag refresh updates changing votes when needed.

## Prepare speech in a batch

Choose the speech model, device, language and detection mode, then **Extract missing
speech**. The scope defaults to all filtered clips; select individual rows to use
**Selected clips only**. Skipped clips are excluded unless explicitly included.

The batch runs in ComfyUI's native queue and extracts the original audio, using
the same local Whisper implementation as Foley. **GPU · FP16** is the default;
**CPU · int8** remains available. The device choice is remembered with Foley settings.
Before loading on GPU, it offloads idle local vLLM through its existing controller
and releases ComfyUI models. A busy vLLM is left alone and reported for retry.
Whisper stays loaded across the batch and is unloaded on completion, stop or error.
**GPU batch** defaults to 4 audio windows per inference batch (1 restores sequential
decoding). It batches both the first transcription pass and Detailed recovery windows.
CPU uses sequential decoding. The next clip’s audio is decoded in a single background
worker while the current clip transcribes; only one clip is preloaded. No extra audio
files are saved. Progress updates are throttled, while every finished transcript and
clip checkpoint is still committed before advancing. Native queue cancellation stays
immediate at the next check; the panel Stop flag is checked at least twice a second
between blocking operations. During a running batch, automatic polling reads only
the saved job progress; it does not rescan all video files or rebuild category
statistics. The clip list refreshes when the batch ends, or with **Refresh library**.
A GPU setup or inference error stops the batch with unfinished clips retryable;
choose CPU and **Extract missing speech** to continue without GPU. The first use of a model
can download its weights. It does not generate Foley audio or prompts.

Changing device or GPU batch size does not invalidate saved transcripts. Existing current results are skipped, including **No audio track** and
**No speech detected**. A failed extraction remains retryable. To refresh results
produced with a different model/language/detection mode, tick **Also refresh
results from different extraction settings**. This still reuses matching results.

**Stop** keeps completed work. **Resume unfinished** retries unfinished/failed
clips after a stop, restart or queue interruption. Clips with queued Foley work
are deferred as retryable errors; resume after their Foley jobs finish.

Use **View words** to review the recognized lines against the original video.
Line buttons seek to their timestamps; hovering a line shows individual word
times and confidence. Recognition can still miss or mishear words. The saved
results are available in Foley's **Original speech & timing** panel; adoption of
timings and replacement dialogue follows its existing controls.

### Translate foreign speech for sorting

Enable **Auto-translate foreign speech** and choose the language used by your
category word rules (English by default). Click **Prepare speech + translations**
to save this choice and prepare the selected scope. This option is remembered
for the folder. Leave the extraction language blank to let Whisper detect it.

Existing original transcripts are reused. Only speech in another detected language
needs translation; clips without speech and clips already in the target language
are skipped. Changing the target language prepares missing translations without
rerunning Whisper. **Also refresh results from different extraction settings**
still controls whether the original transcription is refreshed.

Translation uses the saved Foley vLLM connection, including its local fallback and
**Always use local** setting. Whisper is unloaded before this phase starts, so the
two models do not compete for GPU memory. Several transcripts are translated per
request. A translation error preserves the originals; **Resume unfinished** retries
the missing translations. Transcription and translation are separate saved results.

When enabled, category word rules check both the original and the selected translation,
including excluded phrases. Preview evidence marks **Translated words** explicitly.
Clip search also finds translated text, and **View words** shows each translated line
beside its original line and timing. Minimum confidence uses the lowest original
word confidence in that line; translations do not invent word timings or their own
confidence. Review translations before applying labels, as meaning can be mistranslated.
Disabling translation stops using it for new rule matches without deleting saved
translations or existing labels. Original Foley speech and timings remain unchanged.

## Persistent storage

Transcripts are records in a transactional SQLite database:

`<ComfyUI user directory>/sam3d_funscript_recovery/<output-root hash>/speech.sqlite3`

Each record keeps the clip identity, source size/mtime fingerprint, extraction
settings/version, language, words, timestamps, confidence and empty-result state.
Existing saved Foley transcripts are imported automatically. Temporary JSON
speech caches are also reused when the same extraction is requested, but deleting
those caches does not delete database records. Category definitions, assignments
and batch checkpoints use the folder store and its existing SQLite recovery copy.

Translations use a separate table in the same database. They are keyed by the
original transcript content/timings, video fingerprint and target language;
changed originals invalidate old translations. They are not public dataset fields.

Back up this user recovery directory alongside the library. Transcripts stay
local and are not included in public dataset metadata. Restart ComfyUI after
installing the new route/node, then reload the Folder workspace.
# Visual sorting review

Open **Categories → Visual sorting review**. Choose **Competing matches** for
unresolved rule ties or **All assignments** to audit existing sorting too. The
default scope is the whole downloaded library, including already sorted clips;
**Current clip scope** uses the filters/selection in the clips section. Ignored
clips are skipped. Only saved rules are used.

**Only clips not visually reviewed** is enabled by default. It excludes videos
with a completed visual review, including saved reviews from earlier batches
and existing visual assignments. Sorting by rules alone does not exclude a clip.
Changing categories, tags, rules, transcripts or the vLLM server does not make a
reviewed video eligible again. Completion is saved in the database and follows
the clip through category moves; replacing the source video makes it eligible.
The progress line shows how many previously reviewed clips were skipped. They
are not sent to the model and no frames are extracted for them. The library's
saved metadata is still read to build the batch.

Turn that option off to audit previously reviewed clips again. **Recheck
unchanged clips** then forces a new model review instead of using the inference
cache. **Recheck unresolved & parent choices** and individual retry buttons
remain explicit ways to revisit a result.

With **Visual evidence overrides tags** enabled (default), each clip is reviewed
using six chronological frames, effective tags and cached Civitai scores,
duration, current categories, and saved original/translated speech. Subcategories
with missing or contradictory tags remain available to the model if their speech
and duration gates pass. A clear, sufficiently confident visual category choice
can be applied even when existing tags contradict it or required tags are missing.
It does not need a complete tag repair first. The result records the visual
reason and overridden tag rules. Optional tag edits still need explicit evidence;
tags are never invented automatically to make a rule pass. With the option off,
review uses three frames and existing tags must pass unchanged.

Missing required words cannot be excused by tags or plausible frames. When any
eligible category matches required words, tag-only categories are excluded.
Speech exclusions and duration limits remain mandatory, including inherited
parent/library requirements, and are checked again on apply. The model is asked
to prefer the most specific visible category; matching tags cannot force it into
a different child category. Ordinary rule-based sorting remains strict.

Visual overrides correct annotations, not the meaning of a category. The model
checks the parent family before choosing an activity, distinguishes rendered
animation from photographic footage, and prefers a clearly supported setting
over a generic family. A `3d` tag alone is not proof of animation. Setting/length
categories can cover varied activities when their own criteria remain consistent.
Repeated rules are shared in prompts while inherited constraints and tag votes
are retained, keeping expanded trees within the context budget.

Exact category paths and IDs are both accepted. Invalid category selections and
truncated responses are retried once. Invalid optional tag edits are discarded
when the category remains valid without them; required words and duration are
still checked. Unresolved selection errors are shown as **Needs correction** with
the specific error. Model confidence and frame clarity are preserved. **Retry
correction** rechecks just that clip without running category discovery. Old
rejected results did not save the original confidence, so the UI labels it
unavailable until retried.

Review confidence defaults to 80%, configurable under **Options** when starting
or refining a pass. Existing cached reviews are evaluated at this threshold
without new inference. Discovery retains its separate strict 90% requirement.
Unclear frames still prevent automatic application regardless of confidence.
Sampled frames can miss short events; review questionable proposals in the player.

The panel shows current → proposed category, reasons, observed evidence, tag
corrections and inline video playback. **Parent only**, **Needs review** and
**Unresolved** distinguish general-folder choices from uncertainty and no choice.
**Select eligible changes** skips parent-only choices; they can be selected
individually. **Apply selected** saves proposed tag corrections and assignments
together, replacing previous rule-owned labels while keeping manual and Foley
labels and physical folders. Source, tags, speech, rules and assignment changes
invalidate stale proposals. **Change history & undo** restores both tags and
labels, unless those fields have since been edited.

Every result has a searchable **Correct category** dropdown and **Set category**
button. This is an explicit manual choice, so any existing category can be used
regardless of automatic rules or confidence. It replaces the clip's saved category
labels without changing tags, physical folders, or Foley labels. It has the same
change history and undo support.

Reviews, discovery proposals, verification results and job progress are stored in
`category-review.sqlite3` in the configured recovery directory. Cache keys include
source stamps, tags/scores, transcripts/translation, rules, assignments and saved
model settings. **Recheck unresolved & parent choices** reexamines only uncertain,
unresolved and general-folder choices, keeping good leaf reviews and applied
changes. **Recheck unchanged clips** bypasses model caches when starting a pass;
use it after replacing a model behind an unchanged server/model name. **Resume
unfinished** reuses completed work. Progress polling does not scan the library.
Changing rules during a run prevents applying those reviews; start a new pass.

Tracking can use a clear saved visual observation before you apply its category.
It is marked as provisional and does not change categories, tags or curve approval.
These per-clip observations survive starting a different review batch and changing
categories. CoTracker checks their source, tags/votes and speech evidence before
using them, and still verifies its own shot frames. Applying an applicable visual
review gives that review priority. Sorting in this tab leaves existing tracking
drafts available for later curve review.

The native **Library · Visual Category Review** queue node uses the Foley vision
model/main-to-local fallback settings. One completion session keeps the local
model loaded across the batch and releases it at the end or on interruption.
Opening the panel never starts a model or changes assignments.

## Discovering categories

Under **Options**, enable **Discover new subcategories**, choose an existing
parent folder, and set a minimum of 5–20 distinct clips (default 5). The parent
does not need its own saved rule; enabled parent and library rules apply with
the normal inheritance settings. Discovery includes
the selected scope even in tie mode, looking for confidently understood clips
whose scene does not fit any eligible category. Original speech must first be
prepared, including confirmed no-audio/no-speech results. Similar observations
are considered in bounded groups of 20 using a shared tag/rule vocabulary and
limited speech excerpts to keep prompts within the local context budget, so large libraries may need subsequent
passes or a more focused scope to surface a repeated distinction.

Every proposed category must satisfy these checks:

- A direct child of the selected parent, with explicit positive tag/word rules;
  all parent/shared requirements apply. Invented tags and unsupported words fail.
- Rules are tested against the entire downloaded library. Broad proposals over
  100 matching clips are held for refinement. Existing non-ancestor categories
  with equivalent rules or at least 80% overlap of their combined matching sets
  block creation. Overlaps are shown for review.
- Copies with the same content hash or Civitai ID, and videos with near-identical
  sampled-frame hashes, count once. This is conservative duplicate screening,
  not perfect detection of all re-encodings or alternate edits.
- Every rule match is visually checked against the proposed distinction. At
  least 90% must clearly pass, each with at least 90% model confidence, with the
  configured minimum of distinct verified clips. Only verified clips are assigned.
- A tag-only discovery cannot displace a match with required spoken words.

Inspect the rule, examples, overlaps and failed checks, then **Create category &
assign verified clips**. **Auto-create categories that pass every check** is
optional, off by default, and remembered when starting a batch. Ordinary audit
corrections always require selecting and applying them. Creation and assignment
are recorded together with undo information; no video files are moved.
