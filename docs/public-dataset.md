# Public funscript dataset

The standalone exporter collects video metadata and completed **saved Main** scripts from registered Folder workspaces. Run it alongside ComfyUI: it reads saved JSON and video file information, without decoding videos, loading models, modifying the library or restarting the server. Build a new snapshot later to collect clips that finish in the meantime.

## Sync new and updated content

**Folder tools → Hugging Face → Sync to Hugging Face** saves current edits, then
uploads scripts/metadata using the selected mode and backs up all library videos
and associated audio encrypted. The confirmed key is required before either step
starts. Public mode exports scripts/metadata except for encrypted-only categories.
Uploading an **Encrypted category** permanently protects that category and every
subfolder from later public exports. Protection is saved separately from the last
upload mode in `dataset_privacy/<folder>.json` and displayed beside the sync controls.
A protected physical folder, manual/rule label or Foley category excludes the whole
clip, even if it also has a public category. Encrypted category exports and encrypted
video backups still include protected clips. The combined Sync button also uploads
each protected category's scripts and metadata encrypted, using the same entered
key and incremental receipts. Category and review filters never
restrict video backup.

Public refreshes also remove previously published records for protected categories
instead of retaining them as missing local clips. This removes current public files;
it does not erase old HF history. A privacy incident additionally requires removing
the exposed revisions, including any derived refs. The export's privacy sidecar is
local only and is never included in a public manifest or upload.

Repeat clicks compare content and skip unchanged uploads. Public files are compared
with the remote manifest by SHA-256; rebuilding a snapshot timestamp alone does not
make another commit. Changed public files and indexes are updated in place.
Encrypted scripts use incremental snapshots as described below. Videos retain their
existing per-file retry receipts. Progress reports uploaded and unchanged counts.
If media fails after scripts finish, that success remains visible and retry skips
already completed content. Local checks and the video-only action are under
**Local checks / separate video sync**. No upload runs automatically.

## Encrypt an entire category

In **Folder tools → Hugging Face**, choose **Scripts & metadata → Encrypted category**, then
choose your main category and enter your own encryption key twice. The category is
remembered for this workspace; the key starts empty in a new tab. Once confirmed,
the key is remembered in that tab, including refreshes. This includes that category and every subfolder, using
the exact main folder name: `September` does not include `September extra`.
Temporary Civitai downloads follow their selected destination category.

The encrypted bundle contains **all exported information**: funscripts, category
names and paths, video IDs, tags, ratings, indexes, catalogs, the snapshot manifest
and license. It uses the usual saved Main export rules. The script snapshot excludes videos;
the main Sync action runs encrypted video backup afterward. Private notes and credentials are
excluded from both actions. Existing source files are never encrypted
in place or replaced.

- **Simulate locally · no upload** builds a temporary snapshot from the saved data,
  encrypts it, verifies decryption and checksums, then removes the temporary files.
  It does not save unsaved editor changes, use HF credentials, contact Hugging Face
  or change the last successful upload link.
- **Sync to Hugging Face** saves current edits and verifies the encrypted script
  update before publishing it, followed by encrypted video backup. The script
  step uploads only new ciphertext, a generic README under `bundles/`, and an
  encrypted-file manifest.
  Use the same repository as your ordinary dataset, an existing encrypted dataset,
  or an empty repository. Encrypted uploads preserve the public catalog, scripts
  and main README; ordinary uploads preserve encrypted bundles and their manifest.
  Older encrypted repositories are supported. New repositories are public;
  existing private encrypted repositories retain their visibility.

The first script sync for a repository, category and key creates a full encrypted
baseline. Later syncs upload only changed files, with an encrypted pointer to the
previous bundle; unchanged syncs create no bundle or commit. Category metadata,
checksums, file names and the pointer stay inside encryption. Ciphertext still uses
fresh random salts, nonces and opaque bundle names. Keep earlier bundles: newer
snapshots reuse them. Existing standalone uploads stay valid. The first sync after
upgrading or losing script receipts creates a new baseline; it does not delete old
bundles. Keep `dataset_uploads/*-scripts-*.json` alongside the video receipts.
Changing the key creates a separate baseline. Receipts never store the key or a
fast password hash. Completed script syncs survive later media failures.
Category names never enter remote filenames or commit messages. On a public repo,
the repository name, encrypted file sizes, bundle count and commit times are still
visible. Encryption cannot revoke copies or history of previously public data.
Choose a repository name that does not disclose information you want hidden.

Keep your key separately: it is sent to your ComfyUI server for the requested
operation, held in memory, and never saved to job settings, workflow files or HF.
Use a trusted connection to your server. The password inputs stay masked, and
repeated simulations or uploads reuse the confirmed key. It is stored only in
browser `sessionStorage` for this workspace, not persistent `localStorage`.
**Forget key** clears both fields and the session copy; replacing a key requires
confirmation again. If session storage is unavailable, the key stays in the open
page but cannot survive a refresh. Keys must contain 16–1024 UTF-8 bytes; use a long random key or
passphrase. Spaces are significant. Losing the key means the bundle cannot be
recovered. Public mode still applies to the whole workspace for scripts/metadata; videos
remain encrypted. Encrypted category applies to the selected operation, not a
permanent category privacy policy.

Install optional dependencies with `python -m pip install -r requirements-dataset.txt`
in the ComfyUI environment. Restart the backend and reload the workspace after
installing this feature. A backend without encryption support cannot enable the
encrypted action. No upload or migration runs automatically.

To try a completely isolated **synthetic** demonstration with no user dataset,
login or network access:

```bash
python scripts/funscript_dataset.py demo-encryption
```

It invents two categories, exports only one, verifies encryption/decryption and
unchanged source files, lists the files that would be uploaded, and removes all
temporary artifacts. Its test key is generated for this demonstration only and
is not printed or retained.

To decrypt a downloaded bundle into a new directory, using the same project and
optional dependencies:

```bash
python scripts/funscript_dataset.py decrypt downloaded-bundle.s3fenc \
  --output /path/to/new-decrypted-snapshot
```

The command prompts for the key without echoing it. It authenticates the entire
bundle and verifies the manifest before creating output files. A wrong key,
damaged bundle or unexpected archive path fails before any files are extracted.
After decryption, the ordinary dataset format and lookup contract below apply.

The CLI also supports `build --category MAIN_CATEGORY`, `encrypt SNAPSHOT --output
NEW_ENCRYPTED_DIRECTORY`, and `publish-encrypted ENCRYPTED_DIRECTORY --repo
account/dataset`. Encryption prompts for a key and confirmation; no secret belongs
in command arguments. `encrypt` creates a separate copy and does not upload.

The v1 format uses [AES-256-GCM authenticated encryption](https://cryptography.io/en/latest/hazmat/primitives/aead/#cryptography.hazmat.primitives.ciphers.aead.AESGCM)
with a fresh 16-byte salt and 12-byte nonce for every bundle. A 32-byte key is
derived with [scrypt](https://cryptography.io/en/latest/hazmat/primitives/key-derivation-functions/#scrypt)
(`N=131072`, `r=8`, `p=1`). The authenticated header is `S3FENC1\n`, salt, nonce;
the remaining bytes are encrypted ZIP data followed by the 16-byte GCM tag.
Snapshots are limited to 512 MiB of expanded content. The public
`encrypted-manifest.json` uses schema `s3f-encrypted-funscripts/1` and lists only
encrypted bundle paths and their SHA-256 checksums, plus `bundles/README.md`.
Older manifests using the root README are migrated on the next upload without
changing previous encrypted bundles.
Uploads use an explicit file allowlist and the inspected HF parent commit.

To restore an incremental script snapshot, download its latest bundle and keep
its earlier bundles alongside it. The current decrypt command resolves and
verifies the chain before writing any restored files. Alternatively, let it fetch
only required encrypted bases at the saved upload commit:

```bash
python scripts/funscript_dataset.py decrypt LATEST.s3fenc --output restored \
  --repo account/dataset --revision COMMIT
```

The key is entered locally and is never sent to HF. Authentication uses the existing
HF login when the repository is private. Old complete snapshots still decrypt alone.

## Upload from the Folder workspace

Open **Folder tools → Hugging Face**, enter `account/dataset`, and click **Sync to Hugging Face**. The server uses its existing Hugging Face login or `HF_TOKEN`; credentials are never stored in the workflow. The repository is remembered for this workspace. A backend restart and workspace reload are needed after installing or updating the exporter. Older running backends cannot upload the new video metadata, so the button stays disabled until restart.

The button saves the current clip's review metadata and Motion Studio edits, then builds and uploads in a background worker. Progress and the last successful dataset link survive closing the workspace. Other clips remain available for review. Only one upload can run per ComfyUI output store. Restarting the server interrupts an active upload; check the dataset before retrying.

The scope is this registered workspace and **all its subfolders**, regardless of the visible Subfolder, Show, Quality and Find filters. Video tags (including their sources), categories and Audio sync are included even without a funscript. Available scripts include intensity, quality and review status. Videos are handled by the following encrypted backup step; private notes are excluded. Review status is automatic: approved scripts stay approved, and unreviewed scripts stay drafts. Editing an approved Main curve makes the changed result a draft until it is approved again. Older saved all-drafts settings are ignored. Changes saved after the snapshot starts need another upload. Processing and tagging do not publish automatically.

## Video backup: always encrypted

The main **Sync to Hugging Face** button includes encrypted video backup. For a
separate backup, open **More sync options → Sync videos only · encrypted**. It uses
the same repository and session key as encrypted script uploads. The **Scripts &
metadata** access choice and its main-category selection apply only to scripts
and metadata; there is no unencrypted video mode.

The video action scans the entire registered library, including all subfolders,
temporary downloads, set-aside/skipped clips and videos without scripts or Civitai
IDs. It includes the originals, completed alternate videos compatible with those
originals, and separate FLAC files for default or classified Foley takes. These audio
files link to the original video and shared scripts; categories do not duplicate the video.
Original embedded audio is encrypted with its video. Masks, reference images,
unfinished renders and private review notes are not included. Missing generated
files are reported; they are not silently treated as uploaded.

The separate video-only action does not approve scripts, change category assignments, or save current
script edits. **Check videos locally** encrypts and verifies the files without
contacting HF. Neither action changes the source video. No upload starts merely
by opening the panel.

Each video or Foley audio file is a separate opaque `bundles/<random>.s3fenc` file. Its filename,
category, original/alternate/Foley relationship and Civitai ID are encrypted inside
it. Public files and earlier bundles remain in the repository. The public
`encrypted-manifest.json` lists only opaque paths and ciphertext checksums.
Repository observers can still see sizes, counts and commit times.

Encryption, authentication checks and publication use bounded memory; a video may
be up to 63 GiB. Temporary disk space holds a batch of up to ten files or roughly
512 MiB, whichever is reached first; a single larger file occupies its own batch.
Completed batches are checkpointed locally. Retry uses these receipts, the current
content SHA-256 and the remote encrypted manifest to reuse files already uploaded
with this key. File hashes are cached against size, times and filesystem identity;
changed fingerprints are rechecked. Moving, renaming or copying an identical file,
or changing its Foley classifications, updates the encrypted index without
encrypting or sending its bytes again. Existing receipts are reused. Changing
the key or the actual content uploads a new bundle.
Keep `dataset_uploads/*-videos-*.json` for incremental retries. Receipts never store
the key; their key check is protected with scrypt. Deleting a local clip does not
delete its uploaded backup.

The progress display distinguishes files checked, newly uploaded and already on
HF. A failed or interrupted run retains committed batches; retry continues with
the remaining files. The last successful result shows its commit ID and a
**Download encrypted video index** link. Decrypt this small bundle first to get
`videos.json`, which maps private filenames, Civitai IDs and version kinds to
opaque video bundles. Its contents are encrypted with the same key. The public
manifest's `video_indexes` list locates these lookup bundles without revealing
their contents; later script uploads preserve them.

The latest encrypted index owns current names, locations and classifications.
The metadata inside a reused media bundle describes its first upload. To restore
current metadata, keep the downloaded bundle's opaque filename and pass the latest
downloaded encrypted index:

```bash
python scripts/funscript_dataset.py decrypt 0123456789abcdef0123456789abcdef.s3fenc \
  --video-index latest-index.s3fenc --output restored-video
```

When several locations share a bundle, add `--source-name 'Classic/example.mp4'`
to choose an index entry. Both the index and video are authenticated, and their
content hashes must agree before restored files are exposed.

### Explicit cleanup

Normal sync continues to keep earlier uploads. **More sync options → Preview
cleanup of missing clips** compares the entire local library with the selected
repository and displays missing public Civitai records and encrypted media.
This preview changes nothing on HF. **Remove listed files from HF** applies the
reviewed list; changes to the library or repository invalidate the preview.
Public records are compared repository-wide, so check the list if other libraries
also publish there. A clip still present locally is kept even when its scripts
cannot currently be exported. Moves and identical copies do not count as missing.

Cleanup removes missing public indexes/scripts/audio and verified, locally
receipted encrypted media, updating the catalogs in one commit. Superseded indexes
owned by this library are replaced with a current encrypted index. Shared media
and files whose index ownership cannot be verified are kept; other keys can thus
prevent encrypted media cleanup. Missing receipts cannot authorize deletion.
Unavailable/downloading media blocks cleanup, and new media must be synced first
when encrypted media removal is planned. No local clip is deleted. Encrypted
script snapshots and their incremental bases remain, as do older HF commits;
this is current-revision cleanup, not a purge of repository history.

Download the wanted opaque bundle and use the existing command:

```bash
python scripts/funscript_dataset.py decrypt downloaded.s3fenc --output restored-video
```

The command recognizes video indexes (`S3FIDX1\n` plus the same encrypted header,
with JSON plaintext), videos and older script snapshots. For a video, it prompts
for the key, verifies authentication and SHA-256, then exposes
`video.<extension>` and `metadata.json` in a new directory. The metadata identifies
the original name and script owner. The video format starts with `S3FVID1\n`, a
16-byte salt and 12-byte nonce, followed by AES-256-GCM ciphertext and a 16-byte
tag. The complete header is authenticated. Scrypt uses the same settings as script
bundles. The plaintext is a four-byte big-endian metadata length, JSON metadata,
then unchanged video bytes. Decryption follows the library's requirement to
[authenticate before using decrypted data](https://cryptography.io/en/latest/hazmat/primitives/symmetric-encryption/#cryptography.hazmat.primitives.ciphers.modes.GCM).

## Build locally

Use the Python environment containing this node's dependencies:

```bash
python scripts/funscript_dataset.py build \
  --store /path/to/ComfyUI/output/sam3d_funscript \
  --output /path/to/new-dataset-snapshot
```

All registered Folder workspaces are included by default. To restrict the export, add `--folder FOLDER_ID`; repeat it for several workspaces. The ID is the `folder` query parameter in the folder workspace URL. Optional filters: `--approved-only` and `--min-quality 3`.

The exporter keeps all available Main axes and **preserves each script's saved review status**. Scripts matching their approved exports are labeled `approved`; unreviewed scripts are labeled `draft`. Assigning a quality rating does not approve a script. The manifest records `review_policy: "folder-approval"` and review counts for script variants. Each script catalog row and index variant carries the corresponding label; video metadata by itself has no approval status.

Editing an approved saved Main afterward returns the changed result to draft until it is approved again. `--approved-only` filters the export to approved results. The older `--use-folder-approval` flag is still accepted but no longer needed. Initial blank projects and merely imported existing scripts do not contribute script rows; imported scripts explicitly approved in this workspace can be included. Historical source tracks and unsaved browser edits are excluded.

Clips being processed, failed or outdated results do not contribute a fresh script, but their video metadata is still exported. Clips without a Civitai ID are omitted. **Skip & next** (the former Ignore button) only affects local review and bulk processing; it does not exclude an otherwise eligible saved Main script. Civitai IDs come from managed download records or existing `*_civitai_ID_*.mp4` filenames. The summary separates total videos, videos with scripts, and videos with metadata only. Skip counts explain why fresh scripts were omitted; those clips can still have video metadata. A private `SNAPSHOT.local-report.json` beside the dataset directory lists skipped filenames; it is **outside** the public export and is not uploaded.

Each build requires a new output directory. A partial build without a complete manifest cannot be published. Check a completed snapshot with:

```bash
python scripts/funscript_dataset.py check /path/to/new-dataset-snapshot
```

## Publish to Hugging Face

The dataset card and included LICENSE specify **GPL-3.0**. The public script license does not cover source videos; video backups are encrypted separately. The Hub's license identifier is documented in its [license list](https://huggingface.co/docs/hub/repositories-licenses).

The `publish` command uses the optional `huggingface_hub` package, your existing Hugging Face login or `HF_TOKEN`. It never writes a token into the export or workflow. If needed, install the package in your environment and use `hf auth login` locally.

Choose an `account/dataset-name`; the command creates a **public dataset** when it does not exist:

```bash
python scripts/funscript_dataset.py publish /path/to/new-dataset-snapshot \
  --repo YOUR_ACCOUNT/YOUR_DATASET
```

Only manifest-listed files are uploaded. The command checks their hashes first, refuses private or unrelated populated repositories, and commits against the repository revision it inspected. For an update, build another snapshot and publish to the same repository. Uploads retain the last published result for video IDs absent from the new snapshot, including clips awaiting reprocessing or missing from a filtered export. Fresh results replace the published variants for their matching video IDs; only those superseded script files are removed. All retained downloads are checksum-verified at the inspected HF revision, and the catalog, indexes and manifest include them. Skipping a clip locally does not unpublish it. Unrelated repository files are left alone. Retained variants keep their curves, hashes and review status. When a local video is present, its latest tags, categories and Audio sync update the retained records even if its new curve cannot be exported. Older all-drafts publications gain approved labels for matching local approvals when those clips are included in a new upload.

Uploads use Hugging Face's [official folder upload API](https://huggingface.co/docs/huggingface_hub/guides/upload). The Folder button runs this same exporter in the background after an explicit click. The processing queue does not publish automatically.

## Third-party lookup contract

Schema: `s3f-public-funscripts/1`.

```text
key = lowercase_hex(SHA256(UTF8("civitai:" + decimal_video_id)))
index path = index/{key[0:2]}/{key}.json
```

Use a positive decimal Civitai ID without leading zeroes. Both Civitai site variants use the same namespace. These hashes encode names; the numeric Civitai ID remains in the catalog for discovery.

| File | Contents |
| --- | --- |
| `manifest.json` | Schema, license, snapshot date, counts and managed-file hashes |
| `data/videos.jsonl` | One row per video, including tags, tag sources, categories, Audio sync, and `has_script`; no script required |
| `data/catalog.jsonl` | One row per video/script variant, with ID, categories, rating, review status, duration and axis paths |
| `index/ab/HASH.json` | All variants for a single Civitai ID, its preferred variant and video metadata; `variants: []` and `preferred_variant: null` when no script exists |
| `scripts/ab/HASH/VARIANT.funscript` | L0 actions; other axes have `.surge`, `.sway`, `.twist`, `.roll` or `.pitch` suffixes |

The video catalog is also the Hub **videos** configuration. Join it to script records by `civitai_id` or `video_key`. Your app must read this catalog to include tags and Audio sync for videos without funscripts; reading only `data/catalog.jsonl` will still show only scripted videos. Metadata-only rows have no script approval status. `manifest.video_catalog` identifies the video catalog; older snapshots without it have only script metadata.

Variants are content-addressed using sanitized script hashes and source duration. Identical copies are deduplicated. Different results for the same Civitai ID stay separate, and axes from different results are never mixed. The preferred variant ranks approved results first, then quality, then variant hash for deterministic ties. Quality is the author's 0–5 rating, with 0 meaning unrated.

Each variant and catalog row also has `audio_sync: true` or `false`, set with **Audio sync** beside Quality in the Folder workspace. The video catalog and index also include this checkbox label, even when there is no script. It is independent of the star rating and draft/approved status. False (or an absent field in older exports) means unmarked, not a failed synchronization test. Identical script copies combine the label: any marked copy makes the shared variant true. Changing this label does not change script hashes. Publish a new export to send updated labels to other apps.

**Intensity** is exported as `intensity` in each variant and catalog row: integer 1–5 (very gentle, gentle, moderate, strong, very strong), with 0 for unrated. Older missing fields also mean unrated. `intensity_mode` identifies `manual` ratings and `auto` estimates. Auto values are recomputed from the exported Main L0 curve, so reruns or later edits do not publish stale estimates. Both modes are independent of quality, Audio sync and review status; an automatic estimate is not human validation. Older exports without a mode contain manual ratings. Duplicate script copies use the highest assigned intensity; unrated copies do not clear a rating. Metadata changes leave script hashes and variant IDs unchanged. Retained older publications gain `intensity: 0` when they had no rating.

Both category forms are included in every catalog row and variant:

```json
{"categories":["dance"],"category_paths":["September_2026/dance"]}
```

`categories` contains final folder names; `category_paths` preserves the hierarchy relative to the registered library. The video catalog and index also combine categories across all local copies of that ID. Duplicate copies in different folders contribute all labels without duplicating scripts or changing script hashes. Labels reflect the publisher's folders, not Civitai tags or approval status. Files directly in the library root have empty lists. Temporary downloads use their selected destination category; internal review directories are excluded. Older snapshots without category fields can be read as empty lists.

An app can:

1. Browse Civitai, compute the selected video's key, and request its dataset index.
2. Check `has_script`. If false, use the available video metadata; there is no script to download. Otherwise, choose an approved result or explicitly allow a draft.
3. Download the requested axis and verify its SHA-256.
4. Obtain the matching video through Civitai and check its duration before playback.

Pin the index and scripts to the same Hugging Face commit; see the executable Python lookup example in the generated dataset README. Action times are milliseconds from the local video's start. The ID identifies an individual Civitai media item, not exact video bytes: edited, trimmed or speed-adjusted copies may not synchronize. The separate `post_id` groups items uploaded in the same gallery. The per-axis start/end times describe action coverage, not review coverage.

Exports contain scripts, category names, relative category paths and the documented lookup fields. They exclude videos, audio, original filenames, absolute local paths, private notes, full project metadata and credentials.

Video rows, indexes and script variants include `creator_username` and `post_id` (null when unknown), plus a `civitai_metadata` object. Available details are `created_at`, `width`, `height`, `base_model`, `model_version_ids`, `content_rating`, `stats`, `site`, `fetched_at`, `video_url`, `post_url` and `creator_url`. Content ratings are the API's string labels or numeric codes encoded as strings; they are not inferred age labels. These are cached observations; counters and availability can change. Existing downloads can be enriched from **Civitai browser → Library metadata → Fill missing metadata** before uploading. No script is required. Fresh metadata updates retained published scripts without changing their variant hashes or review status. Omitted source fields preserve previously published values.

Clip tags are included in **`data/videos.jsonl` regardless of script availability**, each per-video index, and the script records in `data/catalog.jsonl`. Each
variant has `tags: ["dancing", "woman"]` and `tag_sources`, a mapping from
`civitai`, `local`, and/or `manual` to lists of labels. Tags use lowercase,
whitespace-normalized text; underscores become spaces. User-excluded tags are
removed. The video catalog and index combine metadata from all local copies with the same Civitai ID, including copies without usable scripts. Current video metadata updates older retained publications; records absent from the local snapshot keep their previous metadata.

Tags are suggestions and author labels, independent of `review_status`, quality,
Audio sync and intensity. Tagging never validates a draft. No frames, raw prompts,
private notes or model credentials are included. Tag changes appear on the next
explicit dataset export/upload; tagging does not upload by itself.


### Foley classifications

`category_paths` includes the physical category and any Foley categories. `original_category_paths` identifies the physical classification. `foley_variants` binds each extra category to an audio descriptor (`id`, `category_paths`, `categories_updated_at`, `path`, `sha256`, duration and generation metadata). The existing nullable `foley` remains the independent default soundtrack. Script variants and audio classifications share the video key and the same script files. An empty variant category list records removal; it has no audio asset. A category-only snapshot includes only matching classifications and uses their audio as `foley` when the original category is outside that scope.

Encrypted video backups store Foley as `audio.flac` in the existing authenticated media container, with `video_owner` and `script_owner` linking it to the original clip. Existing video-only containers and older muxed Foley backups can still be decrypted. Earlier HF backups are retained; new Foley backups upload audio rather than duplicate video streams.
