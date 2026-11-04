# Civitai browser and review

Open **Folder Processing Timeline**, set the library folder and enable **include_subfolders**, then run **prepare** once. Open its workspace and choose the **Civitai browser** tab. Use the top-level library folder if you want all of its profiles and categories included.

The [Tampermonkey companion](../tampermonkey/README.md) adds queue, categories, saved-status controls, hover sound, gallery shortcuts and numbered series on Civitai's website. In the Docker deployment it follows Motion Workspace’s active library, including controller processing jobs, without an open ComfyUI tab. Install from `/sam3d_funscript/civitai-companion.user.js` on the app server. Old worker addresses that forward to the app migrate automatically and retain selections for the same library. An unmigrated node pack still uses the prepared Folder Processing Timeline node in an open ComfyUI tab. The companion saves queue entries and labels; downloading, processing and approval stay in the workspace.

## Existing downloads

The initial **Already downloaded** view works without contacting Civitai. It recognizes filenames containing `_civitai_<video ID>_`, including the userscript's `original`, `fullsize`, legacy `playback` and browser duplicate suffixes. Existing folders become category choices. Matching base or multi-axis funscripts mark clips as scripted. Multiple local copies of the same ID are grouped, with a local-copy selector.

Existing files are reused when the same Civitai ID is selected again. Choosing a category selects a destination; use **Apply category** on the card to move an existing local copy and its saved funscripts together. **+ Add category → Add & apply** creates a new destination and applies it to that card. By default, these are single-card actions. When there are several copies, the local-copy selector determines which one moves. Draft curves, review labels, approval status, script versions and clip identity are kept. Existing destination files are never overwritten. Queued clips have their destination updated in place, and temporary clips keep their staging files until approval. An actively downloading or processing clip must finish before its category can be applied. These controls require the updated backend and a reload of the main ComfyUI tab. Open it for review to import its scripts and refine it using the ordinary timeline. Approving an existing clip saves beside its current video, with the usual backup and revision checks when replacing scripts.

To share a card's category and queue action, select the clips and tick **Also apply to N other selected clips** above a card's category. The option covers that card plus every selected clip, including other result pages. Choosing a category updates their planned destinations; **Apply category** also moves selected local copies with their funscripts and updates existing queued destinations. **+ Add category** creates the category once and applies it to the same group. **Add N clips to queue** queues that group with the card's category, without starting processing or duplicating existing queue rows. Successful queue additions leave the selection; failed changes stay selected and show an error for retry. Category changes keep the selection so you can queue it next. The option turns off when the selection is cleared or fully queued.

## Discover and select

Choose **Browse Civitai**, a site, ratings, sort and period, then **Browse videos**. **Ratings** defaults to **All ratings**; select PG, PG-13, R, X or XXX to narrow the feed. The choice is remembered for this folder. Changing it clears the loaded pages; click **Browse videos** to start again. Results retain the API's order. Creator is an exact username; Video ID can open an exact item. Local filters show new, downloaded, scripted/processed, ignored, or **Temporary · awaiting review** clips.

**Last 2 months**, **Last 3 months**, and **Last 6 months** filter by the video date
reported by Civitai. Choosing one switches Sort to **Newest**; loading ends when
the results reach that date cutoff. The cutoff uses calendar months (clamped to
the last valid day for shorter months) and stays fixed while paging. Undated
results are omitted. Tags, ratings and creator filters still apply.

Civitai's [images API](https://github.com/civitai/civitai/blob/main/src/pages/api/v1/images/index.ts)
only accepts Day, Week, Month, Year and AllTime. The added choices filter a Year
feed locally. You can change Sort back to a popularity order; that preserves
Civitai's Year ranking rather than inventing a two- or three-month popularity
score. After three consecutive pages without matching dates, automatic loading
pauses at **Continue searching**. Cached pages, gallery Back and selections are
preserved. These date options require only a workspace refresh.

**Navigation → Infinite scroll** loads the next results as you approach the bottom, keeping existing cards and their playing previews. **Navigation → Pages** shows one page at a time: use **Next page** to skip top results and **Previous page** to return. Visited pages are cached, and selections survive page changes. The mode is remembered for the workspace and works in the feed, post/creator galleries and local downloads. Civitai pages contain up to 24 results before local filtering; local pages contain 48 matching videos. Filtering can leave a remote page empty: page mode keeps its boundary, while infinite scroll continues looking for matching results. Temporary Civitai errors (429, 502, 503 or 504) retry at most twice, with a visible status message. Short server-requested delays are respected; delays above ten seconds require a manual retry. Changing filters, going Back or leaving the browser cancels retries. After a loading error persists, automatic requests pause until **Retry loading**. Existing loaded pages and selections are kept. **Browse videos** starts a fresh set of pages for the chosen filters.

The browser uses Civitai's video metadata API with its normal access controls. Browse requests send an explicit rating filter with your saved API key; without that filter the API defaults to PG even when authenticated. Exact-ID download lookups include all non-blocked ratings so they can find an already selected clip. Civitai still decides which results your account and region can access. Available sorts are Most Reactions, Most Comments, Most Collected, Newest and Oldest. API results can differ from a signed-in website feed. The integration does not copy website login cookies or bypass access checks. If the selected site rejects access or redirects its API, choose another offered site address or configure your Civitai API key.

Browsing filters are grouped under **Find clips**. Expand **Find by creator or video ID** for an exact search. **Destination category** sits beside the filters on wide screens and below them in compact windows; expand **+ New category** to add a destination, including nested paths such as `September/Dance`. The **Show** filter and selection actions sit above the results.

Use **Find clips → Tags · match any** to search Civitai tags directly, without opening a video first. Type a name such as `realistic`, then click a suggestion or use the arrow keys and Enter. Selecting a tag immediately browses matching videos with your current site, rating, sort, period and creator filter; the exact Video ID is cleared. Keep selecting suggestions or card tags to add more filters. Selected tags appear as chips beside the search field. Civitai matches **any** selected tag (OR), not all tags together; this follows its [search implementation](https://github.com/civitai/event-engine-common/blob/main/feeds/images.feed.ts#L595-L598). Click a chip’s **×** to remove just that tag, **Clear tags** to remove all, or **Back** to restore the previous results and tags. Typing alone does not apply a filter.

Suggestions use Civitai's [media tag lookup](https://github.com/civitai/civitai/blob/main/src/server/routers/tag.router.ts) and your saved API key. Typing is debounced, older requests are cancelled, and up to 64 recent searches are cached for ten minutes in the open workspace, separately for each site and rating. This lookup does not scan or load local videos. An empty result or API failure appears under the field; Enter retries. Restart ComfyUI after installing the server change, then refresh the workspace.

Each card also shows **Civitai tags** as clickable chips. Click **realistic**, for
example, to browse videos with that Civitai tag ID. Your selected site, rating,
sort, period (Day, Week, Month, etc.) and creator filter are kept. The exact Video
ID is cleared so the search can find other videos. **Tags · realistic** identifies
the active search. Its results use the usual selection, download, processing
queue, completed-video filter and page/infinite-scroll controls.

Changing period or sorting keeps all selected tags; use **Refresh gallery** to load the new
results. **Back** restores the prior results, filters, loaded pages and scroll
position. **Clear tags** starts an untagged search with the current filters.
Clicking a tag opens results; it does not download them automatically.
Tag filtering is performed by Civitai's search index. Its separately returned
display tags may be incomplete, so an absent displayed tag does not discard a
clip or reject the page. Changing Day/Week/Month keeps all selected tags and starts fresh
pagination; Civitai's result order and cursor are preserved.

Tags supplied in a results page require no per-card request. **Load tags** fetches
missing Civitai tags only when clicked, and **Refresh** explicitly updates them.
**Show all tags** expands longer lists. Remote IDs and names are cached in the
shared Civitai metadata file; the browser retains at most 256 fetched tag lists.
These source tags are kept separate from edited/local tagger labels. A tag-only
lookup does not mark creator/post metadata recovery as complete. This feature
requires a ComfyUI restart after installing its server changes; active processing
is not restarted by installation.

Tag filters and inline tag data use the `tags` and `withTags` parameters of
Civitai's [images endpoint](https://github.com/civitai/civitai/blob/main/src/pages/api/v1/images/index.ts).

Each card offers **Same post** for videos uploaded into the same Civitai gallery, and **More from this creator** for that author's videos. Follow either link from the results or another gallery; **Back** restores the previous results, loaded pages, filters and scroll position. Selections stay available for the queue. Gallery requests use the selected site, rating filter and saved API key, cover all time, and fetch videos only. Older local downloads resolve their post or author from the exact Civitai video ID on demand. Missing or inaccessible metadata produces an error rather than an unrelated gallery. Opening a gallery does not download clips. Post filtering and post IDs use Civitai's [images endpoint](https://github.com/civitai/civitai/blob/main/src/pages/api/v1/images/index.ts) and [response fields](https://github.com/civitai/civitai/blob/main/src/server/services/image-search.service.ts).

**Hide completed** removes green cards: videos with existing scripts or finished generated drafts. It is remembered for this folder and applies to the feed, post galleries and creator galleries. Finished clips remain accessible through queue review. Hidden completed clips are removed from the card selection; choosing **Show → Processed or scripted** reveals them again. Filtering affects the loaded results; infinite scrolling or **Next page** continues through Civitai's results. Restart ComfyUI after installing gallery support, then reload the workspace; navigation mode and hide-completed changes only require a workspace reload.

The **Civitai API key** panel opens when no key is configured or the server reports an access error; otherwise it stays compact. Generate a key in [Civitai account settings](https://civitai.com/user/account), paste it into **API key**, then click **Save key**. The input clears after saving and the status changes to **Key configured**. Click **Browse videos** again, or retry the selected download. Saving a key does not start a download or confirm access to every video.

Keys are kept in the ComfyUI output directory, outside workflow JSON, with owner-only file permissions. `CIVITAI_API_TOKEN` is also supported. Removing a saved key leaves an environment key in effect if one exists. Keys are sent to the selected metadata API only, not to media downloads.

## Review one clip at a time

Click **Review clip** on a card, or select several cards and choose **Review selected one by one**. The page shows one clip with its processing Timeline and Motion Studio together.

- **Auto-process new clips** starts automatic processing when opening an unfinished clip, if another batch is not already running. Completed drafts and existing scripts remain available for review. Use the embedded Timeline controls for manual reprocessing, masks, stabilization, anchor changes and other adjustments.
- **Approve into** chooses the category for a temporary clip. **Approve & next** first saves open editors, then saves the current Main scripts and puts the approved video and scripts into that category. It advances to the next selected clip.
- **Reject · delete temporary clip & next** removes only a temporary video registered as downloaded by this browser, together with any matching staging scripts. For pre-existing or already approved local videos, the action is **Ignore local clip & next**: it keeps the video and scripts.
- **Keep for later** saves current edits and retains the temporary clip. Use **Review temporary clips** to resume unfinished decisions, or the **Already downloaded → Temporary · awaiting review** filter to browse them. Nothing expires automatically.

Ratings, notes, script versions, locks, and clip identity are retained when a temporary clip is approved into a category. Existing files in that destination are never overwritten by the move. An interrupted category save can be recovered on reopening the Civitai library. Moving a clip can cause source-dependent caches to be rebuilt on a later reprocess; the saved curves and plan remain available.

## Processing queue

Select cards, check the clip names in the selection strip, and click **Add selected to queue**. This saves the selection without starting work. **Start processing** submits a ComfyUI job that downloads missing videos and generates draft funscripts one clip at a time. Existing local copies are reused; existing scripts and completed drafts are kept.

The queue shows **Waiting**, **Downloading**, **Generating funscript**, **Ready for review**, and failures. Add more clips while it runs, use **Do next** to prioritize a waiting clip, or **Remove** to take an inactive clip out of the queue without deleting its files. **Pause after current clip** keeps completed work and the remaining list. **Retry** puts a failed, deferred, or interrupted clip back into the waiting list. A clip open in another editor is deferred to protect its edits.

After the ComfyUI job is accepted, the queue runs on the server even if the workspace closes. ComfyUI must stay running. The list and drafts survive restarts; interrupted work requires Retry/Resume. Download errors do not prevent later clips from running.

Each saved queue change also commits a recovery copy in ComfyUI's local `user/sam3d_funscript_recovery/` directory, independently of the output folder. The copy includes queue order, destination categories, review metadata and set-aside choices; it retains the previous snapshot too. Missing or damaged folder records restore from the latest verified copy automatically. A normal restart keeps the queue and marks unfinished work interrupted. **Prepare** restores an available copy instead of starting an empty queue, and refuses to reset a library with surviving review records when no recovery copy exists. Keep the local user directory in your backups. If the output drive is unavailable, reconnect it before continuing; recovery does not recreate the missing drive. Existing libraries get their first recovery copy when opened after installing this update.

Choose **Review ready clips**, or **Review** on one queue row, to inspect and refine drafts. Approval remains separate: processing does not automatically approve clips or sort them into categories. **Clear finished** removes completed queue rows and keeps their files and scripts.

Review opens the exact selected copy and switches completed results to the embedded **Motion Studio** tab. It refreshes saved draft status and an already-loaded editor before review, so a completed queue job does not require reprocessing. The previous video stays hidden while the requested clip opens. If opening fails, use **Retry opening clip**; if the copy moved or changed, refresh the browser and select its current copy. A generated, unapproved result is labelled **Draft ready for review**; approval writes the final `.funscript` files beside the video.

**Download missing clips** downloads only waiting entries whose files are missing,
without starting inference. It runs on the server even when the workspace closes.
Already-local waiting entries are skipped without showing a new download. Each
completed download keeps its place as **Downloaded · waiting for processing**.
Use **Categories → Refresh library**
to prepare speech and classify those clips before generating funscripts.
**Pause after current download** stops after the current file; choose **Download
missing clips** again to continue. Failed downloads have **Retry**, and other clips
continue. **Start processing** later reuses the downloaded files. Pause a running
processing pass before starting this download pass. Queue order, destinations,
approvals, and existing scripts are preserved. Restart ComfyUI after installing
this feature, then refresh the workspace.

The Navigation selector shares the selection toolbar. Page navigation controls
appear only in Pages mode.

**Download only** still downloads the selected clips without inference; keep the workspace open for this separate download-only action. **Review clip** can also download and auto-process a single clip directly.

## Storage

**Library metadata** at the top of the browser can recover public Civitai details for existing downloads. Choose **Fill missing metadata** to look up uncached video IDs, or **Refresh all metadata** to update already saved records. It covers every recognized ID in this registered library, including skipped clips and clips without scripts; the visible card filters do not restrict it. Duplicate copies share one lookup. The selected Site and saved API key are used.

Recovery runs in the background in batches of 20. **Stop after batch** keeps completed work. Unavailable IDs are reported and can be retried; an API error stops further requests. Restarting ComfyUI interrupts the job; Fill missing metadata resumes with uncached IDs. It does not download videos, rerun tracking or change approval. Opening the browser alone does not start recovery.

Browsing, gallery lookups and new downloads also save creator username, post ID, posting date, dimensions, model references, content rating and public counters when supplied by the API. These are stored centrally in `sam3d_funscript/civitai/video-metadata.json`, shared across registered folders. Missing fields stay unknown; sparse responses retain previously known values. Saved metadata feeds creator/post navigation and the next explicit HF upload, including clips with no script. Raw prompts, workflow data, signed media URLs and credentials are excluded. Restart ComfyUI and reload the workspace after installing this backend feature.

Temporary videos live under `.s3f-civitai-review/<ID>/` inside the selected library, so the same Folder node can process them. Category hints, ownership records, review decisions, plans, editor drafts and versions are stored under `sam3d_funscript` in ComfyUI's output directory. Keep that output data to preserve drafts and recognition of owned temporary files. Without an ownership record, rejection keeps a local file rather than deleting it.

Approval transfers the video and scripts into the selected category, updates the retained editor/plan source location, and removes the staging copies after the transfer commits. Rejected IDs remain ignored in the browser. Approved and rejected review records may be retained even when the temporary video has been removed.

The downloader requests original or full-size video delivery and validates the returned container. It does not silently substitute the small gallery preview. A download is limited to 4 GB and 15 minutes. No videos are downloaded merely by opening the local library; remote thumbnails and previews contact Civitai when browsing its feed.

API behavior follows Civitai's [images endpoint](https://github.com/civitai/civitai/blob/main/src/pages/api/v1/images/index.ts) and [sort definitions](https://github.com/civitai/civitai/blob/main/src/server/common/enums.ts). Restart ComfyUI and refresh the main browser tab after installing the new routes and assets.

The processing queue offers **Edit review list** before opening any clip. It lists waiting, active and unreviewed entries without loading their videos or editors. Use it to select several clips and **Set aside selected**, or **Set aside & next** for the current clip. Set-aside clips are saved separately for this folder, excluded from normal browser results and temporary/ready review, and removed from waiting processing work. A clip already downloading or processing finishes safely. Files, drafts, ratings and categories are kept. The **Set-aside clips** list offers **Open manually** without automatic processing, or **Return selected to review**; restored clips become selected for review or queuing. These local choices do not change HF review labels. The saved list requires a ComfyUI restart after installation.

During a slow clip open, **Back to browser**, navigation and **Edit review list** stay available. Opening another clip waits for the current host request to finish; a late result cannot reveal or auto-process a clip you left. Leaving this loading screen does not cancel a running processing job.
