# Civitai library companion

This userscript connects the Civitai website to this node pack's **Folder Processing Timeline → Civitai browser**. Queue entries, categories, ignored clips and set-aside choices are saved by the node pack. The script does not fetch or save video files, submit processing jobs, or approve funscripts.

## Install and connect

1. Update the node pack and restart ComfyUI when your current processing work has finished.
2. In **Folder Processing Timeline**, choose your video library, enable **include_subfolders**, and run **prepare** once.
3. Replace the contents of your old Tampermonkey downloader with [civitai-companion.user.js](civitai-companion.user.js), then save. Alternatively, with Tampermonkey installed, open `http://127.0.0.1:8188/sam3d_funscript/civitai-companion.user.js` to install the companion. Use your actual ComfyUI host/port, and disable the old downloader if you installed a separate script.
4. Open Civitai. In **Connection**, enter your ComfyUI address or paste a Folder/workspace URL, then **Connect**. Select your library by its folder path. A single available library is selected automatically; multiple libraries require a choice.

The companion works on `civitai.com`, `civitai.red`, and `civitaired.com`. Connections support a remote ComfyUI host and a proxy path, including `/api/`. Tampermonkey may ask you to allow the configured server. The script uses [Tampermonkey's request bridge](https://www.tampermonkey.net/documentation.php#api:GM_xmlhttpRequest) to contact that server from the Civitai page. Civitai API credentials remain in the node pack.

## Browse and queue

Each video card has a **+** selection button and a status badge. Click a badge to open that clip's controls. The selection follows the video ID when Civitai reuses a card during scrolling. Still images in mixed galleries are excluded. On the video-only `/videos` gallery, poster-only cards can also be selected.

Choose a **Destination category**, select clips individually or with **Select visible / Select loaded**, then click **Add selected to queue**. Selections and planned categories survive reloads and are kept separately for each ComfyUI server and library. Successful queue additions leave the selection; failed saves keep it for retry. Existing queue entries are not duplicated. Clips added to a running node-pack queue can be picked up by that run.

Open the existing Folder workspace in ComfyUI and use **Start queue** there. The userscript itself has no download or processing controls. Its **Open ComfyUI** link opens the server; review and approval belong in the workspace opened from the Folder node.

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
| Downloading / Processing in ComfyUI | The node pack is working on the clip. |
| In library · needs processing | A local video exists, without a completed draft or saved script. |
| Draft · ready for review | A generated draft or ready queue entry awaits review. |
| Done · funscript saved | The library reports approved or existing usable funscript files, or an approved queue entry. |
| Queue failed / Interrupted / Waiting for editor | The queue needs attention; retry is available. |
| Ignored / Set aside | The library's saved review choice. |

Status comes from the node pack automatically. A draft is not marked done just because processing finished. Review and approve it in the Folder workspace to save final scripts. **Hide done** hides completed gallery cards while keeping drafts, selected clips, and the current detail video accessible.

The visible Civitai tab refreshes status every 15 seconds and when returning to it. **Refresh status** checks immediately. If ComfyUI is unavailable, the last successful status is identified as stale, server actions are disabled, and selections are retained.

The old downloader's private profiles, download history and local download queue are not imported into the node pack. Their Tampermonkey storage keys are left intact. Existing downloaded videos are recognized by the node pack's usual `_civitai_<ID>_` filenames.

## Development checks

`node tests/test_civitai_userscript.mjs` exercises the companion against a neutral Civitai page and a simulated Tampermonkey request bridge. Python library and route tests cover discovery, serving the installable script, and queue persistence without media requests. The browser test uses the repository's existing headless Chrome location.
