# Standalone Motion Workspace

The CPU web application hosts the existing library, category manager, Timeline and Motion Studio. ComfyUI is an execution worker; its UI does not need to remain open. Open the Unraid app at `http://192.168.1.51:8090`.

The [Civitai Tampermonkey companion](../tampermonkey/README.md) also connects to this app. Its active library follows the app’s library choice, saved on the controller, so neither the app tab nor a ComfyUI tab needs to remain open. Install userscript 2.5.0 from `/sam3d_funscript/civitai-companion.user.js`; forwarded worker addresses automatically move to the app while retaining selections for the same library.

Jobs are stored in `/data/jobs.sqlite3`. The configured worker order is significant: main is preferred, secondary takes a job when main is busy or unavailable, and jobs wait when both are occupied. Separate clips can run simultaneously. A clip's jobs are serialized. Interactive processing has priority over waiting batch jobs. Pausing stops new dispatches and lets current jobs finish; Cancel targets a specific prompt, including when other ComfyUI workflows are present.

Each job gets an isolated snapshot under `output/sam3d_funscript/workspace_tasks/<job-id>`. Workers write there, using their local user directory for SQLite databases, and publish a receipt. The controller collects changed files and database records. Newer manual Main edits are preserved while incoming detections join the candidate pool. Conflicting timeline changes keep the newer timeline and retain the worker's files for recovery. Job IDs survive controller restarts; an uncertain submission is never automatically duplicated.

The existing Civitai queue's download pass remains separate. Download queued clips first, then start their processing. The original queue method and selection are used. Folder bulk processing and individual Timeline buttons also dispatch through the controller. The Jobs drawer shows worker, progress and cancellation controls. Model support can differ: this deployment routes video variants to secondary because main lacks `BFSShotH3Conditioning`.

Keep **Preload nearby clips** enabled for fast review. The next clip's settings, Foley state, review flags and saved-version list are prepared alongside its video and editors. Preparation does not claim the clip or defer queued processing. Approval and opening the next clip use one request; unchanged editor snapshots are reused, while changed snapshots reload before editing is enabled. A failed save keeps the current clip open. If approval succeeds but the next clip is unavailable, the app reports that distinction without exporting again.

Timeline settings and review fields save in the background in the standalone app. Navigation waits for outstanding saves, including changes made during a save. Worker state changes update individual library entries; the full library check runs less frequently. Approval responses include separate `save_ms` and `next_ms` timings for diagnosis. Tests measure the complete browser transition separately; local synthetic timings are not a guarantee for a large library or slow storage.

## Installation

1. Install this full node pack, including `assets/device-previews`, on both ComfyUI workers. Install its existing CoTracker and speech dependencies in each worker's actual Python environment. Both must see the media and output using the same absolute paths.
2. Build `Dockerfile.workspace` or use `compose.workspace.yaml`. Copy `motion_app/config.example.json` to the persistent data directory as `config.json` and adjust the endpoints and mounts. Unraid's media user is `99:100`; source and appdata files must be readable by that user. Keep the full shares read-only and grant writes only to the chosen library and motion output.
3. Back up the existing folder records and editor sessions. Copy recovery databases using SQLite's backup API from the former ComfyUI user directory into `/data/sam3d_funscript_recovery/<same-output-path-hash>`. This retains transcripts, visual reviews, tags and series. Keep HF credentials private under `/data/huggingface` if using uploads or private voice samples.
4. On each worker, create `motion-worker.json` in the node-pack directory with `{"controller_url":"http://192.168.1.51:8090"}` and restart it while idle. Workspace HTTP requests from older tabs then reach the same controller. Legacy folder-node execution points the user to the app; ordinary ComfyUI workflows continue normally. Removing that file and restarting disables forwarding.
5. Verify both `/s3f-worker/info` endpoints, compare clip IDs/draft counts, and use `/api/diagnostic` for a small CUDA test before starting a large batch.

`source_timestamp_ns: 100` is required here because the old workers see timestamps through SMB, with 100 ns resolution, while Docker reads the native Unraid filesystem. Without normalization, the same files can acquire different identities. Leave this at 1 or omit it for a library originally indexed on a native local filesystem. No source timestamps are changed.

## Recovery and scope

The controller preserves job history and private worker results. `unknown` means submission or completion could not be confirmed: inspect that worker's queue/history before deliberately retrying. `conflict` means a result was retained but a newer edit prevented safe replacement. The job result lists conflicting paths. Private task folders are not automatically deleted.

The application currently exposes existing registered libraries. This deployment targets the video library; project-specific H3 drawing trials still require the original workflow integration and are not part of the standalone host bridge. Full automatic visual review/Foley generation should be checked on a small selection before a large run after migration; the deployment smoke tests cover routing, recovery, editor saving, approval and actual CoTracker inference on both GPUs.

The standalone app is intended for the trusted LAN, like its ComfyUI workers. It has no separate account system.

Validation: `python -m unittest discover -s tests -p test_motion_app.py`, the existing `test_frame_routes.py` and `test_folder_node.py` suites, and `S3F_TEST_PYTHON=/path/to/python node tests/test_motion_app_browser.mjs` (headless Chrome). The browser test creates an isolated library and checks save/Approve & Next. Deployment checks also ran actual CoTracker on both GPUs and restarted the controller during an active worker job.
