# Civitai library companion

This userscript connects Civitai to **Motion Workspace**, the Docker app that owns your library, categories, queue and series. ComfyUI workers run processing jobs; their tabs can stay closed. The companion also adds hover sound and author/post gallery shortcuts. Downloads, processing and funscript approval stay in the app.

## Install and connect

1. Open Motion Workspace (`http://192.168.1.51:8090` in the current Unraid deployment) and choose your video library.
2. Replace the old Tampermonkey script with [civitai-companion.user.js](civitai-companion.user.js), or open `http://192.168.1.51:8090/sam3d_funscript/civitai-companion.user.js` with Tampermonkey installed. Use your actual app address and disable the old downloader if it is a separate script.
3. Refresh Civitai, open **Funscript → Settings → App connection**, enter your Motion Workspace address, then **Connect**. **Active library** shows the app's library; no separate library picker is needed.

The app remembers its selected library on the server. The companion follows changes when returning to Civitai, on **Refresh status**, and during status polling. With one available library it can connect before opening an app tab. With several libraries, choose one in the app. A missing selected library disables server actions instead of switching to another folder. ComfyUI tabs and the app tab do not need to stay open.

Version **2.5.2** fixes the connection after newer Docker app updates. Library discovery is registered through the shared library routes, and the app shares its visible library without delaying navigation or offline work. A missing app endpoint reports an app connection error; it does not ask you to refresh ComfyUI. Update the script through the app's installation link, then refresh Civitai to load the new version.

Existing worker connections that forward workspace requests advertise the Docker app address. The companion confirms that address, switches to it, and merges saved selections for the same library into the app's selection storage. Queue entries, categories and series already belong to the migrated controller state; they are not copied or downloaded again.

## Interface

The companion starts as a small **Funscript** button after installing this interface update. **Browse** holds selection, categories and queue; **Series** builds a sequence directly from gallery clicks; **Clip** holds the chosen clip's labels, gallery shortcuts and review choices; **Settings** holds connection and playback. The last open/closed choice is remembered. Background refreshes and errors do not expand it.

Card controls appear at the **bottom left** on hover or keyboard focus: **+** selects, **⋯** opens Clip controls, and **♪** toggles sound. They fit in one compact row, clear of Civitai's top-right menu and link button and its top-left duration. Idle cards keep only a small status dot for known clips; selected clips keep their check mark. Full status text is in the controls' tooltip and the Clip section. Touch devices show the compact buttons directly.

Once the active library is known, **+** and the Clip section's **Select** respond during connection, status refreshes and queue saves. Selection is kept locally; it does not wait for the library scan. Server actions wait for the refresh and check the current library before saving.

For an unmigrated ComfyUI installation, the companion still follows the selected, prepared Folder Processing Timeline node. Keep its ComfyUI tab open in that mode. The current target is checked before every server change in both modes; a changed library blocks the save and preserves the selection for retry.

The companion works on `civitai.com`, `civitai.red`, and `civitaired.com`. Connections support a remote app host and a proxy path, including `/api/`. Tampermonkey may ask you to allow the configured server. The script uses [Tampermonkey's request bridge](https://www.tampermonkey.net/documentation.php#api:GM_xmlhttpRequest) to contact that server from the Civitai page. Civitai API credentials remain in Motion Workspace.

Use `127.0.0.1` for an app published on the browser’s own machine. The script converts the listening addresses `0.0.0.0` and `[::]` to `127.0.0.1`, preserving the port. For a Docker app on Unraid, use Unraid’s reachable address and published port.

## Hover sound and galleries

Enable **Settings → Gallery playback → Sound on hover**, then move the mouse over a video. **Play on hover** defaults to enabled; **Volume** controls the preview's sound. Moving to another card silences the previous preview. Leaving a card, scrolling it out of view or leaving the tab stops its sound. These settings are remembered and work without connecting the app. The card's **♪ / ♫** sound button also controls its audio directly.

The companion uses the existing gallery `<video>` and its audio track, including players inserted after hovering. It does not fetch an original video to replace a silent preview. If the delivered preview has no audio track, it remains silent. Browsers can initially block audible autoplay; click **♪** on a card if prompted. This follows the browser's [media playback policy](https://developer.mozilla.org/en-US/docs/Web/API/HTMLMediaElement/play).

The **Clip** section offers **Author videos** and **Post**. The author shortcut opens Civitai's [video gallery route](https://github.com/civitai/civitai/blob/main/src/pages/user/%5Busername%5D/videos.tsx), on the current site. The post shortcut opens that clip's post. The companion uses an unambiguous nearby author/post link or cached library metadata first. Missing details are looked up only when clicked, through Civitai's own [image detail endpoint](https://github.com/civitai/civitai/blob/main/src/server/routers/image.router.ts), with the website's normal signed-in access. Results are cached for the open page. An unavailable clip shows an error rather than opening an unrelated author's gallery. Expand **Gallery links** for ordinary links and **Find links**.

From **2.5.4**, user profiles and user image galleries also get a **Videos** shortcut beside their **Images** link when that navigation is missing a video link. It follows the current creator and Civitai site, preserves the gallery's sort order, and works without an app connection. It handles navigation and links that load later, and keeps an existing Videos tab.

The updated app also supports status requests for the current gallery, focused clip and selections. These requests check the matching saved videos and their scripts without walking the whole library. Status for old downloads needs the app's filename index; until indexed, **Status pending** keeps the result explicit. Existing app connections remain compatible. Playback and profile links do not start an app connection until you configure one.

## Series labels

From **2.6.0**, open **Series → Start creator**, then click **+** on the gallery clips in the order you want. The first clip starts the series at **#1**, and each later click adds the next clip. An optional name can be entered before starting; otherwise the first clip's visible title or saved filename supplies it, with an author/clip-ID fallback when a title is unavailable. A new series gets a distinct name if that title already exists. Choose an existing series in the dropdown to continue after its last number.

Clips save immediately to the app's series metadata. Rapid clicks wait in click order, and checked cards are already included. From **2.6.4**, **Finish & queue** adds the series clips to the app queue in series order. It uses the Browse destination category when selected, otherwise each existing clip's category. Existing queue entries and completed, active, ignored or set-aside clips are kept; downloaded videos and drafts are reused. Start downloads or processing in Motion Workspace. The script only adds queue entries.

Once the app confirms the queue, Finish restores the normal selection button and resets the creator to **Create a new series**, with an empty name and list. A failed queue save keeps the series open for **Retry changes**, including after a reload. The completed series stays saved and available in the dropdown. To queue a series created with an earlier script, choose it in the dropdown and click **Add series to queue**. Creator mode shows completed clips even with Hide done enabled, so they can be included in the sequence.

From **2.6.1**, every clip in the creator list has **Remove**. Use it to undo a mistake before finishing. Waiting clips are cancelled; if a save is already in progress, its removal runs immediately afterwards. Removing a saved clip shifts later numbers down one position: removing #2 from #1, #2, #3 leaves #1, #2. Videos, files and processing queue entries are kept. The gallery's + becomes available again after removal.

From **2.6.3**, use **↑ / ↓** beside a saved clip to swap it with the previous or next clip. The app saves both new numbers and keeps all other positions unchanged. Arrows become available once pending changes finish. An interrupted move follows navigation and reloads; **Retry changes** completes it without moving the clip twice. Finish and discarding are unavailable until the move completes.

The mode and pending changes follow navigation and reloads in the same Civitai tab, scoped to its app and library. A failed save keeps the unfinished changes and pauses the sequence; **Retry changes** refreshes status and continues it. Retrying a save whose response was lost keeps that clip's original number; retrying a removal resumes its planned renumbering without shifting twice. **Discard pending** removes the remaining pending changes. Creator mode also works with apps that already support manual series labels: it refreshes before each addition. Updated app support assigns numbers atomically when clips are added from several tabs.

Click **⋯** on a card, check **Part of a series**, then choose an existing series in the **Series** dropdown or **Create a new series…** and enter its name. Enter a positive whole **Clip number**, then **Save series**. Choosing an existing series suggests its next number if the number field is empty. On hover, the card shows `#3`, for example, with the series name in its tooltip. Uncheck the box and save to remove the label.

If the chosen number is occupied by another clip in that series, **Insert clip** moves that clip and all later clips in the same series up one position, then saves the new clip at your chosen number. For example, inserting at `2` changes existing `2, 3` to `3, 4`. The panel previews how many clips will move. A free number leaves other labels unchanged, and another series is unaffected. The labels and recovery copy are saved together; a rejected save keeps every label unchanged. The app must include the series insertion backend.

Series labels can be saved before downloading or queuing a clip. They are scoped to the app’s library and keyed by Civitai video ID, so duplicate local copies share the label. Category changes, queue removal, approval and restarts retain it. Labels live in the folder's `civitai_series` metadata, included in its recovery copy, and are available through the Civitai library API for later use. They do not start processing, change queue order or automatically assemble clips. Unsaved edits survive status polling and failed saves. Series saving requires the updated app backend.

The **Sequence & automatic series…** button opens the Folder workspace’s [Series builder](../docs/series-builder.md), where categories can share numbered stages and same-author clips can be grouped from sampled frames. The shortcut opens the app with the current library and Series view selected.

## Browse and queue

Each video card reveals a **+** selection button and **⋯** controls on hover or keyboard focus. The selection follows the video ID when Civitai reuses a card during scrolling. Still images in mixed galleries are excluded. On the video-only `/videos` gallery, poster-only cards can also be selected.

Choose a **Destination category**, select clips individually or with **Select visible / Select loaded**, then click **Add selected to queue**. Selections and planned categories survive reloads and are kept separately for each app server and library. Successful queue additions leave the selection; failed saves keep it for retry. Existing queue entries are not duplicated.

From **2.6.5**, bulk and series queue additions also respect local review rejections. Ignored or set-aside selections are skipped without blocking eligible clips; skipped Browse selections stay selected for review. If the app reports an ignored copy missing from the fast status lookup, the companion refreshes the full catalogue once and retries the eligible clips. When a video has multiple local copies, the default copy is one that is not ignored. Explicitly selected ignored copies remain ignored, and no clip is restored automatically.

Open Motion Workspace, download waiting queue clips there, then start their processing in the app. The userscript has no download or processing controls. **Open Motion Workspace**, **Review in app**, and the Series shortcut open the app with the matching library selected.

The **Node pack queue** list supports **Do next**, **Retry** and **Remove**. Active downloads or processing cannot be removed. Removal keeps saved media and drafts.

## Categories and review choices

Enter a new category such as `Dance/October` and click **Add category** to save it in the library. Choosing a destination updates the planned category of selected clips. You can choose a different category for each clip in **Selected clips**.

**Apply category** saves the category for an existing queued or local clip. For temporary clips, it changes the destination for approval and keeps staging files. For an existing local clip, it moves that video and its funscripts through the node pack's category operation. If there are several local copies, choose the intended copy first. Active work, open editors and destination collisions are handled by the existing server checks. Errors remain visible and selections are retained. A new remote clip must be queued before its category can be applied; its planned category is sent when added.

Clip controls also offer **Ignore / Restore ignored** and **Set aside / Return to review**. These choices use the same records as the node pack. Setting a waiting clip aside removes it from the processing queue; active work finishes safely. Saved files and drafts are kept.

## Status badges

| Badge | Meaning |
| --- | --- |
| New | No matching local copy or queue entry in this library. |
| In queue | Saved to the processing queue and waiting. |
| Downloading / Processing | The app is downloading or a controller job is processing the clip. |
| In library · needs processing | A local video exists, without a completed draft or saved script. |
| Draft · ready for review | A generated draft or ready queue entry awaits review. |
| Done · funscript saved | The library reports approved or existing usable funscript files, or an approved queue entry. |
| Queue failed / Interrupted / Waiting for editor | The queue needs attention; retry is available. |
| Ignored / Set aside | The library's saved review choice. |

Status comes from the node pack automatically. A draft is not marked done just because processing finished. Review and approve it in the Folder workspace to save final scripts. **Hide done** hides completed gallery cards while keeping drafts, selected clips, and the current detail video accessible.

The visible Civitai tab refreshes status every 15 seconds and when returning to it. From **2.5.3**, these checks run quietly and leave the controls usable. Repeated focus events within five seconds share the latest check. Starting an action discards any older background response, and saves still confirm the app's active library. **Refresh status** checks immediately. If the app is unavailable, the last successful status is identified as stale, server actions are disabled, and selections are retained.

The old downloader's private profiles, download history and local download queue are not imported into the node pack. Their Tampermonkey storage keys are left intact. Existing downloaded videos are recognized by the node pack's usual `_civitai_<ID>_` filenames.

## Development checks

`node tests/test_civitai_userscript.mjs` exercises the companion against a neutral Civitai page, a generated video with an audio track and a simulated Tampermonkey request bridge. `test_companion_workspace.py` covers controller discovery, persistent library selection, origin checks, queue/categories/series, and controller job status. Python library and route tests also cover the legacy bridge and recovery without remote media requests. The browser test uses the repository's existing headless Chrome location and FFmpeg.

Local installation follows the existing update procedure: validate source/installed file hashes, back up the installed files, replace only validated files, then verify their installed hashes. The Docker app uses its own mounted source directory; updating the development checkout or a ComfyUI worker alone does not update that app. Python host changes require a controller restart while idle; browser assets require a page refresh. Workers and their running processing jobs are not restarted for this companion update.
