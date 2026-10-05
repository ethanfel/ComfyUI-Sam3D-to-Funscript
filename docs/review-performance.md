# Clip review loading audit — 2026-09-27

The main path audited was **Approve → next clip**, including Civitai temporary
review, local folders, H3 review and their embedded editors.

## Fixed

| Delay | Change |
|---|---|
| Civitai review never used the local-folder preloader. | Prepare the previous and next saved clips from the actual review list; expose the same preload preference in review. |
| Promoting a preloaded editor downloaded its whole project again. | Revalidate with an ETag. An unchanged draft returns 304 with no project body or reinstall. Newer edits still load. |
| Editor GET parsed and re-encoded large pose projects on the HTTP event loop. | Serve the atomically saved JSON file directly. Editor saves and locked plan reads run in workers. |
| Timeline promotion rebuilt unchanged plans; simultaneous loads could report readiness before the first finished. | Share the pending request and skip unchanged state. Hidden editor tabs stop polling and refresh on selection. |
| Checks and automatic intensity each parsed the whole editor project. | Share a bounded cache of small derived results, invalidated by editor/plan file identity and timestamps. Approval version saving reuses its already loaded snapshot. |
| Civitai approval rewrote full projects inside its recovery journal for every transferred file. | Copy each original state file once; journal only filenames and progress. Old journals remain recoverable. |
| Approval left preview manifests pointing at the removed temporary video. | Relocate source and preview manifests in the same recoverable transaction. |
| Approve-and-next refreshed checks for the departing clip and scanned the library twice. | Omit departing checks and reuse the fresh post-approval listing for the successor. |

Preloading never approves, saves, downloads a new Civitai video or claims a
processing lease. It excludes active/waiting jobs, skipped clips and set-aside
clips. Navigation still saves the current edits and checks the next saved state.
Review now uses a three-card carousel: previous, current and next. Clicking a
neighbor, using the existing shortcuts, or pressing arrow keys while focused on
the cards navigates through the same filtered or random review order. Approval
remains a separate action.

At rest, only the current clip and its two neighbors are retained (at most six
editor iframes). A saved editor stays in its original DOM slot when parked, so
returning to it reuses its document, playhead and scroll position. Every promotion
still revalidates saved state. Failed saves keep the current clip open. Turning
**Preload nearby clips** off releases the inactive editors; changing filters,
processing status, review lists or sessions discards obsolete cached clips.

Civitai navigation uses the known review list and validates the exact selected
clip through the normal open request, without an extra catalogue scan before
every move. Newly completed results from that request prevent automatic
reprocessing. The editor area keeps its footprint during loading, with the old
clip covered and unavailable until the requested clip opens. Navigation no longer
scrolls the page down to the editors on every move.

## Measurements

An isolated localhost HTTP test used a temporary copy of a real **77.84 MB**
saved editor project. No user project was modified.

| Request | Previous handler | Updated handler |
|---|---:|---:|
| Initial response headers | 3,620 ms | 4.4 ms |
| Complete response body | 3,724 ms / 82.48 MB | 145 ms / 77.84 MB |
| Unchanged refresh | Full project response | 1.2 ms / 0 bytes (304) |

These are HTTP measurements on this machine, excluding browser parsing,
rendering and media decoding. They are not an end-to-end navigation guarantee.

A separate neutral approval fixture with an 8 MiB draft payload made nine
journal writes in both versions. Journal traffic fell from **75.63 MB to
17.28 KB**, plus one backup of each original state. Approval in that small local
fixture took 312 ms before and 86 ms after; network shares and real pose data
have different costs.

## Remaining costs

- The first Timeline open of an unindexed video still scans frame timestamps.
  Its disk cache is reused and a saved successor can warm it ahead of navigation.
- A cold Motion Studio load still parses and installs its pose project in the
  browser. Separating immutable pose data from editable draft state would further
  reduce large cold loads and saves, but requires a storage/API migration.
- Approval still safely transfers the video to its category, writes scripts and
  updates saved source references. Transfer time depends on the storage device.

Regression coverage includes conditional reads, changed drafts, concurrent
loads, hidden polling, approval with pending edits, reuse of Civitai preloaded
windows, failures during relocation, restart recovery and legacy journals.

Frontend changes apply after refreshing the workspace. Python handler and
approval changes take effect at the next ComfyUI restart; installing the files
does not restart an active processing session.
