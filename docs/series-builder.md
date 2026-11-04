# Series builder

Open **Folder workspace → Series**, or **Sequence & automatic series…** in the
Civitai companion's Clip / Series menu (userscript 2.4.0).

Under **Category order within a series**, set a number beside each category you
want to include: **1 = first, 2 = next**. Categories can share a number for equal
priority; leave it blank to exclude that category. Matching includes folder
parents and saved category labels. A clip belonging to several configured categories
uses its earliest stage. Within a stage, clips are ordered by ascending Civitai ID.
Stages need not be consecutive or all present in a series. Click **Save order**,
or start a search to save the current settings and run it together. Unsaved settings
survive refreshes in the same browser tab.

Choose one author or all authors, a minimum visual similarity (85% by default),
then **Build series automatically**. Turn off **Save matching series automatically**
to find groups first and create them individually after review. Existing series are
left intact: searches consider only unassigned, downloaded, non-skipped clips with
a configured category and known Civitai author. They do not require processed scripts.
Use the Civitai queue's download-only action for queued clips, and **Fetch missing
author metadata** when authors are unavailable. Progress and unavailable records
are shown automatically; the author list and eligible counts refresh when it
finishes. Missing authors exclude only those clips. The Build button explains
when category order numbers or a same-author pair are still missing.

Each comparison uses three sampled frames per clip, at 15%, 50% and 85%, arranged
into two image sheets. The saved Foley vision model and main/local fallback settings
are used through ComfyUI's native queue and its existing load/offload handoff. No
new recognition model is downloaded. Clips from different authors are never compared.
The model must report both consistent people/cast and a consistent setting; generic
style alone is insufficient. Every pair in a group must pass, so one bridging match
cannot join two unrelated scenes. The score is a model estimate, not verified identity;
obscured people or changing scenes can cause missed or mistaken matches.

The interface shows eligible clips and pair count before starting. Comparisons are
pairwise within each author, so a large author's collection can take time. **Stop**
keeps finished comparisons; **Resume unfinished** reuses them and retries failures.
Changing the threshold or category sequence reuses visual results. Changed videos
or saved vLLM connection/model settings require fresh comparisons. Comparisons are
saved in `series.sqlite3` beside `speech.sqlite3` in the local recovery directory;
frame sheets are a disposable cache under the output root's `series/frames` folder.

Results include the visual evidence and ordered clips. Automatic creation writes the
existing `civitai_series` labels, which are shared by duplicate local copies and shown
in the companion. New series are named `Author · Series N`. Series labels, settings
and job checkpoints use the existing folder recovery database. Source/category changes
or manual assignments made during analysis prevent stale groups from overwriting labels.

Under **Saved series**, expand a series to open clips, move a clip to a numbered
position using the existing insertion behavior, or remove its series label. These
actions do not duplicate, concatenate or re-encode video, change its scripts, or
alter its category. Restart ComfyUI after installation and reload the Folder workspace.
