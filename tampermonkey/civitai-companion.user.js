// ==UserScript==
// @name         Civitai — Sam3D Funscript Library Companion
// @namespace    local.civred-clip
// @version      2.6.5
// @description  Build numbered series from gallery clicks, queue and categorize videos, open author galleries, and hear previews on hover.
// @match        https://civitai.red/*
// @match        https://civitai.com/*
// @match        https://civitaired.com/*
// @run-at       document-idle
// @noframes
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_xmlhttpRequest
// @grant        GM_registerMenuCommand
// @connect      localhost
// @connect      127.0.0.1
// @connect      *
// ==/UserScript==

(() => {
  'use strict';
  const SETTINGS = 's3f-companion:settings:v2', SELECTION = 's3f-companion:selection:v2:';
  const FOLDER = /^[a-f0-9]{32}$/, SITES = new Set(['civitai.com', 'civitai.red', 'civitaired.com']);
  const ACTIVE = new Set(['downloading', 'processing']), RETRY = new Set(['error', 'interrupted', 'deferred']);

  function connection(raw) {
    let url;
    try { url = new URL(String(raw).trim()); }
    catch { throw new Error('Enter your Motion Workspace address or library URL.'); }
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) {
      throw new Error('Use an HTTP or HTTPS app address without credentials in the URL.');
    }
    if (url.hostname === '0.0.0.0' || url.hostname === '[::]') url.hostname = '127.0.0.1';
    const marker = url.pathname.indexOf('/sam3d_funscript');
    const prefix = marker >= 0 ? url.pathname.slice(0, marker + 1) : url.pathname.replace(/\/?$/, '/');
    const folder = url.searchParams.get('folder') || url.pathname.match(/\/civitai\/([a-f0-9]{32})(?:\/|$)/)?.[1] || '';
    if (folder && !FOLDER.test(folder)) throw new Error('This URL has an invalid library ID.');
    return { server: url.origin + prefix, folder };
  }
  function mediaId(href, origin) {
    try {
      const url = new URL(href, origin);
      return url.origin === origin ? url.pathname.match(/^\/(?:images|videos)\/([1-9]\d*)(?:\/|$)/)?.[1] || null : null;
    } catch { return null; }
  }
  function galleryDetails(payload, id) {
    const wrapper = Array.isArray(payload) ? payload[0] : payload, data = wrapper?.result?.data;
    const record = data?.json ?? data;
    if (wrapper?.error || !record || String(record.id) !== id || record.type !== 'video') throw new Error('Civitai did not identify this video.');
    const username = record.user?.username || record.username;
    return { username: typeof username === 'string' ? username : '', post: /^[1-9]\d*$/.test(String(record.postId)) ? String(record.postId) : '' };
  }
  function galleryURL(kind, info, origin) {
    if (kind === 'creator' && info.username) return new URL('/user/' + encodeURIComponent(info.username) + '/videos', origin).href;
    if (kind === 'post' && /^[1-9]\d*$/.test(info.post)) return new URL('/posts/' + info.post, origin).href;
    throw new Error(kind === 'creator' ? 'The author of this video is unavailable.' : 'The post for this video is unavailable.');
  }
  function seriesTitle(value, filename = false) {
    if (typeof value !== 'string') return '';
    if (filename) value = value.split(/[\\/]/).at(-1).replace(/\.[a-z0-9]{2,5}$/i, '').replace(/_civitai_[1-9]\d*_(?:original|fullsize|playback).*$/i, '').replace(/_/g, ' ');
    value = value.replace(/[\x00-\x1f\x7f]/g, ' ').replace(/\s+/g, ' ').trim().normalize('NFC').slice(0, 200);
    return /^(?:image|video|preview|thumbnail|civitai)(?:\s+\d+)?$/i.test(value) ? '' : value;
  }
  function nodeFromContext(value) {
    if (!value?.host_connected || !Array.isArray(value.nodes)) return null;
    return value.nodes.find(node => node.node === value.preferred) || (value.nodes.length === 1 ? value.nodes[0] : null);
  }
  function statusOf(library, id) {
    if (!library) return { state: 'unknown', label: 'Connect library', done: false };
    const copies = library.items[id] || [], row = library.queue.items.find(item => item.id === id);
    if (library.set_aside?.[id]) return { state: 'aside', label: 'Set aside', done: false };
    if (library.ignored.includes(id) || copies.length && copies.every(item => item.status === 'ignored')) {
      return { state: 'ignored', label: 'Ignored', done: false };
    }
    const labels = { waiting: 'In queue', downloading: 'Downloading', processing: 'Processing',
      error: 'Queue failed', interrupted: 'Interrupted', deferred: 'Waiting for editor', skipped: 'Skipped' };
    if (copies.some(item => item.processing || item.queue_state === 'processing')) return { state: 'processing', label: labels.processing, done: false };
    if (row && labels[row.state]) return { state: row.state, label: labels[row.state], done: false };
    if (library.downloads?.[id]?.state === 'downloading') return { state: 'downloading', label: labels.downloading, done: false };
    if (copies.some(item => item.queue_state === 'waiting')) return { state: 'waiting', label: labels.waiting, done: false };
    if (row?.state === 'approved' || copies.some(item => ['approved', 'existing'].includes(item.status) && !item.script_warning)) {
      return { state: 'done', label: 'Done · funscript saved', done: true };
    }
    if (row?.state === 'ready' || copies.some(item => item.processed)) return { state: 'draft', label: 'Draft · ready for review', done: false };
    if (!copies.length && (library.unindexed_ids?.includes(id) || library.status_ids && !library.status_ids.includes(id))) return { state: 'unknown', label: 'Status pending', done: false };
    return copies.length ? { state: 'downloaded', label: 'In library · needs processing', done: false } : { state: 'new', label: 'New', done: false };
  }
  if (typeof module !== 'undefined' && module.exports) { module.exports = { connection, mediaId, statusOf, galleryDetails, galleryURL, nodeFromContext, seriesTitle }; return; }
  if (!SITES.has(location.hostname) || document.getElementById('s3f-civitai-companion')) return;

  const read = (key, fallback) => { try { return GM_getValue(key, fallback); } catch { return fallback; } };
  const saved = read(SETTINGS, {}) || {};
  let config;
  try { config = { ...connection(saved.server || 'http://127.0.0.1:8090/'), folder: FOLDER.test(saved.folder) ? saved.folder : '', kind: saved.kind }; }
  catch { config = { server: 'http://127.0.0.1:8090/', folder: '' }; }
  let library = null, selected = new Map(), cards = new Map(), badges = new Map(), focused = null;
  let busy = false, syncing = false, connected = false, generation = 0, scanTimer = null, lastSync = 0;
  let nodeContext = null, connecting = false, following = saved.following !== false && !!saved.server, connectionNotice = '', connectionError = false;
  let backgroundRefreshing = false, refreshRevision = 0, lastRefreshAttempt = 0;
  let selectionSignature = '', queueSignature = '';
  let hideDone = saved.hideDone === true, collapsed = saved.uiVersion === 1 ? saved.collapsed !== false : true;
  let playHover = saved.playHover !== false, hoverSound = saved.hoverSound === true;
  let volume = Number.isFinite(saved.volume) ? Math.max(0, Math.min(1, saved.volume)) : .7;
  let hovered = null, mutedHover = null, activePreview = null, seriesForm = null, galleryBusy = false;
  let activeView = following ? 'browse' : 'settings';
  const galleryCache = new Map(), galleryRequests = new Map();
  let profileShortcut = null;
  let creator = { active: false, name: '', pending: [], removals: [], reorder: null, finishing: false, queueCategory: '', error: '' }, creatorSaving = false, creatorCurrent = null, creatorSignature = '';
  const placements = new Map(), host = document.createElement('aside');
  host.id = 's3f-civitai-companion';
  host.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:2147483646;color-scheme:dark;';
  const shadow = host.attachShadow({ mode: 'open' });
  shadow.innerHTML = `
    <style>
      :host { font:13px/1.45 system-ui,sans-serif; color:#e4eaf2; text-align:left; }
      * { box-sizing:border-box; } [hidden] { display:none !important; }
      .panel { background:#151b25; border:1px solid #344151; border-radius:12px; box-shadow:0 6px 24px #0005; overflow:hidden; }
      header { display:flex; align-items:center; justify-content:space-between; padding:12px 14px; gap:8px; }
      header strong { font-size:14px; } #panel-summary { display:block; max-width:265px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
      nav { display:flex; gap:4px; padding:0 12px 10px; border-bottom:1px solid #2e3847; }
      nav button { flex:1; background:transparent; border-color:transparent; }
      nav button[aria-selected=true] { background:#263447; color:#a8e5d0; }
      #body { max-height:min(65vh,580px); overflow:auto; padding:14px; }
      p { margin:8px 0; } p:empty { display:none; } .hint,small { color:#9daabd; font-size:12px; } .error { color:#ffb2b2; }
      .row { display:flex; align-items:center; flex-wrap:wrap; gap:7px; margin:10px 0; }
      .row > input { flex:1; width:0; } .row > label { margin:0; } .between { justify-content:space-between; }
      button,input,select { font:inherit; color:inherit; border:1px solid #425166; background:#202b3b; border-radius:7px; padding:7px 9px; }
      button { cursor:pointer; } button:hover:enabled { background:#2d3e53; } button:disabled { opacity:.4; cursor:default; }
      button.primary { background:#216651; border-color:#35866c; }
      button:focus-visible,input:focus-visible,select:focus-visible { outline:2px solid #88d9bb; outline-offset:2px; }
      input[type=text],input[type=url],select { width:100%; min-width:0; } input[type=checkbox] { accent-color:#72cfad; }
      input[type=number] { width:100%; } input[type=range] { width:100%; padding:0; }
      label { display:block; margin:10px 0; } .checkline { display:flex; align-items:center; gap:7px; }
      details { margin:14px 0; } summary { cursor:pointer; color:#bdc9d9; }
      #connection-status,#connect-result,#status,#node-folder { overflow-wrap:anywhere; white-space:pre-line; }
      #status:not(:empty) { margin-top:14px; padding-top:10px; border-top:1px solid #2e3847; }
      #clip-title { font-weight:700; } .pill { display:inline-block; border-radius:5px; padding:3px 7px; background:#293951; font-size:12px; }
      [data-state=done] { background:#20553f; color:#aaf0cb; } [data-state=draft] { background:#54432a; color:#ffe0a3; }
      [data-state=waiting] { background:#294664; color:#c4ddff; } [data-state=error],[data-state=interrupted] { background:#632e36; color:#ffc5cc; }
      ol { list-style:none; padding:0; margin:0; } li { padding:8px 0; border-bottom:1px solid #2e3847; }
      li .row { margin:4px 0; } li strong { overflow-wrap:anywhere; } a { color:#9bdbc3; }
      #selection-list,#queue-list,#creator-list { max-height:210px; overflow:auto; }
      .creator-row { display:grid; grid-template-columns:minmax(0,1fr) auto; align-items:center; gap:8px; margin:4px 0; }
      .creator-row a { overflow-wrap:anywhere; } .creator-actions { display:flex; gap:4px; }
      .creator-actions button { padding:5px 7px; } .creator-move { min-width:28px; }
      #launcher { display:flex; align-items:center; gap:7px; padding:7px 11px; border-radius:20px; background:#1a2432e8; box-shadow:0 2px 8px #0003; font-size:12px; }
      #launcher-count { background:#216651; padding:0 5px; border-radius:8px; }
      #launcher-indicator { width:6px; height:6px; border-radius:50%; background:#8694a6; }
      #launcher[data-connected=true] #launcher-indicator { background:#72cfad; } #launcher[data-error=true] #launcher-indicator { background:#ff9b9b; }
    </style>
    <button id="launcher" type="button" aria-label="Open Funscript controls" aria-controls="panel" aria-expanded="false"><span id="launcher-indicator" aria-hidden="true"></span><span id="launcher-label">Funscript</span><span id="launcher-count" hidden></span></button>
    <section id="panel" class="panel" hidden>
      <header><div><strong>Civitai companion</strong><small id="panel-summary">Following your active library</small></div><button id="collapse" type="button" aria-label="Close companion">×</button></header>
      <nav role="tablist" aria-label="Companion sections"><button id="tab-browse" role="tab" aria-controls="view-browse" aria-selected="true">Browse</button><button id="tab-creator" role="tab" aria-controls="view-creator" aria-selected="false">Series</button><button id="tab-clip" role="tab" aria-controls="view-clip" aria-selected="false" disabled>Clip</button><button id="tab-settings" role="tab" aria-controls="view-settings" aria-selected="false">Settings</button></nav>
      <div id="body">
        <section id="view-browse" role="tabpanel" aria-labelledby="tab-browse">
          <label>Destination category<select id="category"><option value="">Choose when approving</option></select></label>
          <details><summary>+ New category</summary><div class="row"><input id="new-category" type="text" placeholder="e.g. Dance/October" aria-label="New category"><button id="add-category">Create</button></div></details>
          <div class="row between"><strong>Select clips</strong><small id="counts"></small></div>
          <div class="row"><button id="visible">Visible</button><button id="loaded">All loaded</button><button id="clear">Clear</button></div>
          <div class="row"><button id="enqueue" class="primary">Add to queue</button><button id="apply-category">Apply category</button></div>
          <p class="hint">Start processing and review in Motion Workspace.</p>
          <details id="selection"><summary>Selected clips · <span id="selected-count">0</span></summary><ol id="selection-list"></ol></details>
          <details id="queue"><summary>Library queue · <span id="queue-count">0</span></summary><p id="queue-status" class="hint"></p><ol id="queue-list"></ol></details>
          <label class="checkline"><input id="hide-done" type="checkbox"> Hide done</label>
        </section>
        <section id="view-creator" role="tabpanel" aria-labelledby="tab-creator" hidden>
          <strong>Series creator</strong>
          <p class="hint">Click + on gallery clips, then use ↑ ↓ to change their order. Finish adds the series to the app queue.</p>
          <label>Series<select id="creator-pick"><option value="">Create a new series…</option></select></label>
          <label id="creator-name-label">Name (optional)<input id="creator-name" type="text" maxlength="200" placeholder="Use the first clip’s title"></label>
          <div class="row"><button id="creator-start" class="primary">Start creator</button><button id="creator-finish" class="primary" hidden>Finish &amp; queue</button><button id="creator-queue" hidden>Add series to queue</button></div>
          <p id="creator-summary" class="hint" role="status"></p>
          <p id="creator-status" role="status" aria-live="polite"></p>
          <div class="row" id="creator-recovery" hidden><button id="creator-retry" class="primary">Retry changes</button><button id="creator-discard">Discard pending</button></div>
          <ol id="creator-list"></ol>
        </section>
        <section id="view-clip" role="tabpanel" aria-labelledby="tab-clip" hidden>
          <section id="clip" hidden>
            <div class="row between"><span id="clip-title"></span><button id="clip-close">Back to browse</button></div>
            <span id="clip-state" class="pill"></span>
            <div class="row"><button id="clip-author-open">Author videos</button><button id="clip-post-open">Post</button></div>
            <details><summary>Gallery links</summary><div class="row"><a id="clip-author" target="_blank" rel="noopener noreferrer" hidden>Author's videos</a><a id="clip-post" target="_blank" rel="noopener noreferrer" hidden>Same post</a><button id="clip-gallery">Find links</button></div></details>
            <p id="gallery-status" class="hint" role="status"></p>
            <details id="series-panel" open><summary>Series · <span id="series-label">Not marked</span></summary>
              <label class="checkline"><input id="series-enabled" type="checkbox"> Part of a series</label>
              <div id="series-fields" hidden>
                <label>Series<select id="series-pick"><option value="">Create a new series…</option></select></label>
                <label id="series-name-label">New series name<input id="series-name" type="text" maxlength="200" placeholder="e.g. Night walk"></label>
                <label>Clip number<input id="series-number" type="number" min="1" step="1" placeholder="1"></label>
                <p id="series-insert-hint" class="hint"></p>
              </div>
              <button id="series-save" class="primary">Save series</button><button id="series-builder">Sequence &amp; automatic series…</button><p id="series-status" class="hint" role="status"></p>
            </details>
            <label id="copy-label" hidden>Local copy<select id="copy"></select></label>
            <label>Category<select id="clip-category"></select></label>
            <div class="row"><button id="clip-enqueue" class="primary">Add to queue</button><button id="clip-apply">Apply category</button><button id="clip-select">Select</button></div>
            <details><summary>Review choices</summary><p id="clip-hint" class="hint"></p><div class="row"><button id="clip-ignore">Ignore</button><button id="clip-aside">Set aside</button><button id="clip-remove">Remove from queue</button><button id="clip-retry">Retry</button></div><a id="clip-review" target="_blank" rel="noopener noreferrer">Review in app</a></details>
          </section>
        </section>
        <section id="view-settings" role="tabpanel" aria-labelledby="tab-settings" hidden>
          <details id="settings" open><summary>App connection</summary>
            <label>Server address<input id="server" type="url" placeholder="http://192.168.1.51:8090/"></label>
            <div class="row"><button id="connect" class="primary">Connect</button><button id="refresh">Refresh status</button></div>
            <p id="connect-result" class="hint" role="status"></p>
            <label>Active library<output id="node-folder" style="display:block">Waiting for the app</output></label>
            <a id="open-library" target="_blank" rel="noopener noreferrer" hidden>Open Motion Workspace</a>
          </details>
          <details id="playback" open><summary>Gallery playback</summary>
            <label class="checkline"><input id="play-hover" type="checkbox"> Play on hover</label>
            <label class="checkline"><input id="hover-sound" type="checkbox"> Sound on hover</label>
            <label>Volume · <span id="volume-label"></span><input id="volume" type="range" min="0" max="100" step="1" aria-label="Preview volume"></label>
            <p id="playback-status" class="hint" role="status">Sound uses the gallery preview's audio track.</p>
          </details>
          <p id="connection-status" class="hint" role="status"></p><small>Companion v2.6.5</small>
        </section>
        <p id="status" role="status" aria-live="polite"></p>
      </div>
    </section>`;
  document.body.append(host);
  const $ = id => shadow.getElementById(id);
  function renderViews() {
    if (activeView === 'clip' && !focused) activeView = 'browse';
    for (const view of ['browse', 'creator', 'clip', 'settings']) {
      $('view-' + view).hidden = view !== activeView;
      $('tab-' + view).setAttribute('aria-selected', String(view === activeView));
      $('tab-' + view).tabIndex = view === activeView ? 0 : -1;
    }
    $('tab-clip').disabled = !focused;
  }
  function showView(view) { activeView = view; renderViews(); $('body').scrollTop = 0; }
  $('server').value = config.server; $('hide-done').checked = hideDone;
  $('play-hover').checked = playHover; $('hover-sound').checked = hoverSound; $('volume').value = String(Math.round(volume * 100));
  $('volume-label').textContent = Math.round(volume * 100) + '%';
  function message(text, error = false) { $('status').textContent = text; $('status').classList.toggle('error', error); }
  function persist() { GM_setValue(SETTINGS, { ...config, following, hideDone, collapsed, playHover, hoverSound, volume, uiVersion: 1 }); }
  const selectionKey = () => SELECTION + config.server + config.folder;
  function saveSelection() { if (config.folder) GM_setValue(selectionKey(), [...selected.values()]); }
  function loadSelection() {
    const rows = read(selectionKey(), []);
    selected = new Map((Array.isArray(rows) ? rows : []).filter(row => row && /^[1-9]\d*$/.test(row.id) &&
      typeof row.category === 'string' && SITES.has(row.site) && (!row.clip || FOLDER.test(row.clip))).map(row => [row.id, row]));
    loadCreator();
  }
  const creatorKey = () => 's3f-companion:creator:v1:' + config.server + config.folder;
  function saveCreator() { if (config.folder) sessionStorage.setItem(creatorKey(), JSON.stringify(creator)); }
  function loadCreator() {
    let value; try { value = JSON.parse(sessionStorage.getItem(creatorKey())); } catch { /* No tab draft. */ }
    creator = { active: value?.active === true, name: seriesTitle(value?.name), error: typeof value?.error === 'string' ? value.error : '',
      pending: [...new Map((Array.isArray(value?.pending) ? value.pending : []).filter(row => typeof row?.id === 'string' && /^[1-9]\d*$/.test(row.id)).map(row => [row.id, { id: row.id, title: seriesTitle(row.title), attempted: row.attempted !== false }])).values()],
      removals: (Array.isArray(value?.removals) ? value.removals : []).filter(row => typeof row?.id === 'string' && /^[1-9]\d*$/.test(row.id) && seriesTitle(row.name) &&
        (row.following == null || Array.isArray(row.following) && row.following.every(label => typeof label?.id === 'string' && /^[1-9]\d*$/.test(label.id) && Number.isSafeInteger(label.from) && label.from > 1 && label.number === label.from - 1)))
        .map(row => ({ id: row.id, name: seriesTitle(row.name), following: row.following ?? null })), reorder: null,
      finishing: value?.active === true && value?.finishing === true, queueCategory: typeof value?.queueCategory === 'string' ? value.queueCategory : '' };
    const move = value?.reorder;
    if (creator.active && move?.name === creator.name && [move.id, move.other].every(id => typeof id === 'string' && /^[1-9]\d*$/.test(id)) && move.id !== move.other &&
      [move.from, move.number, move.temporary].every(number => Number.isSafeInteger(number) && number > 0) && new Set([move.from, move.number, move.temporary]).size === 3 &&
      Number.isInteger(move.step) && move.step >= 0 && move.step <= 3) creator.reorder = { id: move.id, other: move.other, name: move.name, from: move.from, number: move.number, temporary: move.temporary, step: move.step };
    creatorSignature = '';
    if (creator.active) activeView = 'creator';
  }
  function apiURL(path, target = config) { return new URL('sam3d_funscript/' + path, target.server).href; }
  function workspaceURL(view) {
    const url = new URL(nodeContext?.kind === 'workspace' ? config.server : view ? 'sam3d_funscript/assets/folder.html' : config.server.replace(/\/api\/$/, '/'), config.server);
    if (nodeContext?.kind === 'workspace' || view) url.searchParams.set('folder', config.folder);
    if (view) url.searchParams.set('view', view);
    return url.href;
  }
  function videoFor(element) { return element?.matches('video') ? element : element?.querySelector('video'); }
  function renderPlayback() {
    for (const [element, badge] of badges) {
      const playing = activePreview?.element === element && activePreview.sound;
      badge.sound.textContent = playing ? '♫' : '♪'; badge.sound.setAttribute('aria-pressed', String(!!playing));
      badge.sound.title = playing ? 'Mute preview' : 'Sound · play preview with audio'; badge.sound.setAttribute('aria-label', badge.sound.title);
      badge.sound.hidden = !videoFor(element);
    }
  }
  function stopPreview() {
    const preview = activePreview; activePreview = null;
    if (preview) {
      preview.video.removeEventListener('volumechange', preview.volumeChanged);
      preview.video.muted = true; preview.video.volume = preview.originalVolume;
      preview.video.pause();
    }
    renderPlayback();
  }
  function startPreview(element, sound = hoverSound, fromHover = true) {
    const video = videoFor(element), item = cards.get(element);
    if (!video || !item || document.hidden) return;
    if (fromHover && mutedHover === element) sound = false;
    if (activePreview?.video === video && activePreview.id === item.id && activePreview.sound === sound) return;
    stopPreview();
    const preview = { element, video, id: item.id, sound, fromHover, originalVolume: video.volume };
    activePreview = preview;
    video.volume = volume; video.muted = !sound;
    preview.volumeChanged = () => {
      // Civitai can reset muted when its hover player mounts or updates.
      if (activePreview === preview && preview.sound && video.muted) video.muted = false;
    };
    video.addEventListener('volumechange', preview.volumeChanged);
    renderPlayback();
    void (async () => {
      try { await video.play(); }
      catch (error) {
        if (activePreview !== preview) return;
        if (error.name === 'NotAllowedError' && sound) {
          preview.sound = false; video.muted = true;
          $('playback-status').textContent = 'Click Sound on a card once to allow audio for this tab.';
          try { await video.play(); } catch { /* The site's lazy player may not have a source yet. */ }
        } else if (error.name !== 'AbortError') {
          preview.failed = true;
          $('playback-status').textContent = 'This preview is not ready to play yet. Hover again when Civitai loads it.';
        }
        if (activePreview === preview) renderPlayback();
      }
    })();
  }
  const previewVisibility = new IntersectionObserver(entries => {
    for (const item of entries) if (!item.isIntersecting && activePreview?.element === item.target) stopPreview();
  });
  function knownGallery(id, element) {
    const local = library?.items[id]?.[0], cached = galleryCache.get(id) || {};
    const info = { username: cached.username || local?.creator_username || '', post: cached.post || local?.post_id || '' };
    const scopes = element ? [element] : [];
    const parent = element?.parentElement;
    // A wrapper shared by different media cards cannot identify this card's author.
    if (parent && [...parent.querySelectorAll('a[href*="/images/"],a[href*="/videos/"]')].every(link => !mediaId(link.href, location.origin) || mediaId(link.href, location.origin) === id)) scopes.push(parent);
    for (const scope of scopes) for (const link of scope.querySelectorAll('a[href]')) {
      try {
        const url = new URL(link.href, location.origin); if (url.origin !== location.origin) continue;
        const author = url.pathname.match(/^\/user\/([^/]+)(?:\/|$)/), post = url.pathname.match(/^\/posts\/([1-9]\d*)(?:\/|$)/);
        if (!info.username && author) info.username = decodeURIComponent(author[1]);
        if (!info.post && post) info.post = post[1];
      } catch { /* Ignore malformed page links. */ }
    }
    const author = location.pathname.match(/^\/user\/([^/]+)\/(?:videos|images)(?:\/|$)/), post = location.pathname.match(/^\/posts\/([1-9]\d*)(?:\/|$)/);
    if (!info.username && author) { try { info.username = decodeURIComponent(author[1]); } catch {} }
    if (!info.post && post) info.post = post[1];
    return info;
  }
  async function findGallery(id, element, kind) {
    const known = knownGallery(id, element);
    if (kind === 'creator' ? known.username : kind === 'post' ? known.post : known.username && known.post) return known;
    if (galleryRequests.has(id)) return galleryRequests.get(id);
    const promise = (async () => {
      const url = new URL('/api/trpc/image.get', location.origin);
      url.searchParams.set('input', JSON.stringify({ json: { id: Number(id) } }));
      const response = await fetch(url, { credentials: 'same-origin', signal: AbortSignal.timeout(20000) });
      if (!response.ok) throw new Error('Civitai could not load the author/post (HTTP ' + response.status + ').');
      const info = galleryDetails(await response.json(), id);
      galleryCache.set(id, info); if (galleryCache.size > 128) galleryCache.delete(galleryCache.keys().next().value);
      return info;
    })();
    galleryRequests.set(id, promise);
    try { return await promise; } finally { galleryRequests.delete(id); }
  }
  async function openGallery(kind, id, element) {
    const tab = window.open('about:blank', '_blank'); if (tab) tab.opener = null;
    try {
      const info = await findGallery(id, element, kind), url = galleryURL(kind, info, location.origin);
      if (tab) tab.location.href = url;
      else if (focused?.id === id) { renderGallery(); $('gallery-status').textContent = 'Open Gallery links here; the browser blocked a new tab.'; }
    } catch (error) { tab?.close(); if (focused?.id === id) $('gallery-status').textContent = error.message; else message(error.message, true); }
  }
  function renderGallery() {
    if (!focused) return;
    const element = [...cards].find(([, item]) => item.id === focused.id)?.[0], info = knownGallery(focused.id, element);
    for (const [id, kind, available] of [['clip-author', 'creator', info.username], ['clip-post', 'post', info.post]]) {
      $(id).hidden = !available; if (available) $(id).href = galleryURL(kind, info, location.origin);
    }
    $('clip-gallery').disabled = galleryBusy;
  }
  function renderSeries() {
    if (!focused) return;
    const value = library?.series?.[focused.id], key = generation + ':' + focused.id;
    const reset = !seriesForm || seriesForm.key !== key || !seriesForm.dirty && seriesForm.signature !== JSON.stringify(value);
    if (reset) {
      seriesForm = { key, dirty: false, signature: JSON.stringify(value) };
      $('series-enabled').checked = !!value; $('series-name').value = value?.name || ''; $('series-number').value = value?.number || '';
      $('series-status').textContent = '';
    }
    const names = [...new Set(Object.values(library?.series || {}).map(label => label.name))].sort((a, b) => a.localeCompare(b));
    fill($('series-pick'), names.map(name => ({ value: name, label: name })), reset ? value?.name || '' : $('series-pick').value, 'Create a new series…');
    $('series-name-label').hidden = !!$('series-pick').value;
    $('series-label').textContent = value ? value.name + ' · clip ' + value.number : 'Not marked';
    $('series-fields').hidden = !$('series-enabled').checked;
    const disabled = busy || syncing || !connected || !library?.series_labels;
    for (const id of ['series-enabled', 'series-pick', 'series-name', 'series-number', 'series-save']) $(id).disabled = disabled;
    const name = $('series-name').value.trim().normalize('NFC'), number = Number($('series-number').value);
    const following = Object.entries(library?.series || {}).filter(([id, label]) => id !== focused.id && label.name === name && label.number >= number);
    const insert = $('series-enabled').checked && !(value?.name === name && value.number === number) && following.some(([, label]) => label.number === number);
    $('series-save').textContent = insert ? 'Insert clip' : 'Save series';
    $('series-insert-hint').textContent = insert ? `Insert at #${number}: ${following.length} clip(s) will move up one position.` : 'Choose this clip’s position in the series.';
    if (insert && !library?.series_insert) { $('series-save').disabled = true; $('series-insert-hint').textContent = 'Update the app to enable series insertion.'; }
    if (connected && !library.series_labels) $('series-status').textContent = 'Update the app to save series labels.';
  }
  function seriesMembers(name = creator.name) {
    return Object.entries(library?.series || {}).filter(([, label]) => label.name === name).sort((a, b) => a[1].number - b[1].number);
  }
  function creatorClipTitle(id, element) {
    const scopes = element ? [element] : [], parent = element?.parentElement;
    if (parent && [...parent.querySelectorAll('a[href*="/images/"],a[href*="/videos/"]')].every(link => !mediaId(link.href, location.origin) || mediaId(link.href, location.origin) === id)) scopes.push(parent);
    for (const scope of scopes) {
      for (const value of [scope.getAttribute('title'), scope.getAttribute('aria-label'), ...[...scope.querySelectorAll('img[alt],video[title],h2,h3,a[href*="/posts/"]')].map(node => node.getAttribute('alt') || node.getAttribute('title') || node.textContent)]) {
        const title = seriesTitle(value); if (title) return title;
      }
    }
    const filename = seriesTitle(entry(id)?.name || queued(id)?.name, true);
    if (filename) return filename;
    const author = knownGallery(id, element).username;
    return seriesTitle(author ? author + ' · ' + id : 'Series from Civitai ' + id);
  }
  function renderCreator() {
    const members = seriesMembers().map(([id, label]) => [id, creator.reorder?.name === creator.name && id === creator.reorder.id ? { ...label, number: creator.reorder.number }
      : creator.reorder?.name === creator.name && id === creator.reorder.other ? { ...label, number: creator.reorder.from } : label]).sort((a, b) => a[1].number - b[1].number);
    const locked = busy || syncing || connecting;
    const names = [...new Set(Object.values(library?.series || {}).map(label => label.name))].sort((a, b) => a.localeCompare(b));
    fill($('creator-pick'), names.map(name => ({ value: name, label: name })), creator.active ? creator.name : $('creator-pick').value, 'Create a new series…');
    if (creator.active) $('creator-name').value = creator.name;
    $('creator-pick').disabled = $('creator-name').disabled = creator.active || locked;
    $('creator-name-label').hidden = !!$('creator-pick').value;
    $('creator-start').hidden = creator.active; $('creator-finish').hidden = !creator.active;
    $('creator-queue').hidden = creator.active || !$('creator-pick').value;
    $('creator-queue').disabled = locked || !connected;
    $('creator-start').disabled = locked || !connected || !library?.series_labels;
    const changes = creator.pending.length + creator.removals.length + (creator.reorder ? 1 : 0) + (creator.finishing ? 1 : 0);
    $('creator-finish').disabled = locked || !connected || creatorSaving || !!changes;
    $('creator-finish').textContent = creator.finishing ? 'Adding to queue…' : 'Finish & queue';
    $('creator-summary').textContent = creator.active ? creator.name ? creator.name + ' · next clip #' + ((members.at(-1)?.[1].number || 0) + 1) : 'Click + on the first clip to name the series and save clip #1.'
      : connected && !library?.series_labels ? 'Update Motion Workspace to enable series labels.' : 'Choose an existing series to continue it, or leave the name empty to use the first clip.';
    $('creator-status').textContent = creator.error || (creator.finishing ? 'Adding the series to the app queue. Existing files and drafts are kept.' : creator.reorder ? 'Saving the new clip order…' : changes ? `${creatorSaving ? 'Saving' : 'Waiting to save'} · ${creator.pending.length} pending clip(s)${creator.removals.length ? ' · ' + creator.removals.length + ' removal(s)' : ''}` : creator.active && members.length ? `${members.length} clip(s) saved. Click + to add the next one.` : '');
    $('creator-status').classList.toggle('error', !!creator.error);
    $('creator-recovery').hidden = !creator.error || !changes;
    $('creator-retry').disabled = locked || !connected; $('creator-discard').disabled = creatorSaving || !!creator.reorder || creator.finishing;
    const signature = JSON.stringify({ members, pending: creator.pending, removals: creator.removals, reorder: creator.reorder, finishing: creator.finishing, current: creatorCurrent, active: creator.active, connected, locked, error: creator.error, generation });
    if (signature !== creatorSignature) {
      creatorSignature = signature;
      const rows = new Map(members.map(([id, label]) => [id, { id, text: '#' + label.number + ' · Civitai ' + id }]));
      for (const row of creator.pending) rows.set(row.id, { ...row, pending: true, text: (creatorCurrent?.kind === 'append' && creatorCurrent.id === row.id ? 'Saving' : 'Pending') + ' · Civitai ' + row.id });
      for (const row of creator.removals) rows.set(row.id, { id: row.id, removing: true, text: 'Removing · Civitai ' + row.id });
      $('creator-list').replaceChildren(...[...rows.values()].map(row => {
        const li = document.createElement('li'), link = document.createElement('a'); link.textContent = row.text;
        li.dataset.clip = row.id;
        link.href = new URL('/images/' + row.id, location.origin).href; link.target = '_blank'; link.rel = 'noopener noreferrer';
        const line = document.createElement('div'); line.className = 'creator-row';
        const actions = document.createElement('div'); actions.className = 'creator-actions';
        const index = members.findIndex(([id]) => id === row.id);
        for (const [direction, label, symbol] of [[-1, 'up', '↑'], [1, 'down', '↓']]) {
          const move = document.createElement('button'); move.type = 'button'; move.className = 'creator-move creator-' + label; move.textContent = symbol;
          move.title = 'Move clip ' + label; move.setAttribute('aria-label', 'Move Civitai ' + row.id + ' ' + label + ' in this series');
          move.disabled = !creator.active || !connected || locked || !!changes || !!creator.error || row.pending || row.removing || index < 0 || index + direction < 0 || index + direction >= members.length;
          move.onclick = () => moveCreatorClip(row.id, direction); actions.append(move);
        }
        const remove = document.createElement('button'); remove.type = 'button'; remove.className = 'creator-remove'; remove.textContent = row.removing ? 'Removing…' : 'Remove';
        remove.setAttribute('aria-label', 'Remove Civitai ' + row.id + ' from this series');
        remove.disabled = !creator.active || creator.finishing || !!creator.reorder || row.removing || !connected && (!row.pending || row.attempted);
        remove.onclick = () => removeCreatorClip(row.id);
        actions.append(remove); line.append(link, actions); li.append(line); return li;
      }));
    }
  }
  function addCreatorClip(id, element) {
    if (!creator.active || creator.finishing || !connected || !library?.series_labels) return;
    if (creator.removals.some(row => row.id === id) || creator.pending.some(row => row.id === id) || creator.name && library.series?.[id]?.name === creator.name) return;
    creator.pending.push({ id, title: creatorClipTitle(id, element), attempted: false });
    try { saveCreator(); } catch (error) { creator.error = 'Could not keep the pending clips for this tab: ' + error.message; }
    render();
  }
  function removeCreatorClip(id) {
    if (!creator.active || creator.finishing || creator.reorder || creator.removals.some(row => row.id === id)) return;
    const index = creator.pending.findIndex(row => row.id === id), pending = creator.pending[index];
    const inFlight = creatorCurrent?.kind === 'append' && creatorCurrent.id === id;
    if (!connected && (!pending || pending.attempted || inFlight)) return;
    if (index >= 0) creator.pending.splice(index, 1);
    if (inFlight || pending?.attempted || library?.series?.[id]?.name === creator.name) creator.removals.push({ id, name: creator.name, following: null });
    if (index === 0 && !creatorSaving && creator.removals.every(row => row.id === id)) { creator.error = ''; message(''); }
    try { saveCreator(); } catch (error) { creator.error = error.message; }
    render();
  }
  function moveCreatorClip(id, direction) {
    if (!creator.active || creator.finishing || !connected || busy || syncing || connecting || creatorSaving || creator.error || creator.pending.length || creator.removals.length || creator.reorder || ![-1, 1].includes(direction)) return;
    const members = seriesMembers(), index = members.findIndex(([key]) => key === id), next = index + direction;
    if (index < 0 || next < 0 || next >= members.length) return;
    const numbers = new Set(members.map(([, label]) => label.number));
    if (numbers.size !== members.length) { message('This series has duplicate clip numbers. Refresh and correct them before moving clips.', true); return; }
    let temporary = members.at(-1)[1].number + 1;
    if (!Number.isSafeInteger(temporary)) { temporary = 1; while (numbers.has(temporary)) temporary++; }
    creator.reorder = { id, other: members[next][0], name: creator.name, from: members[index][1].number, number: members[next][1].number, temporary, step: 0 };
    try { saveCreator(); message(''); } catch (error) { creator.reorder = null; message(error.message, true); }
    render();
  }
  async function reorderCreatorSeries(plan, target, current) {
    const snapshot = await request('civitai/' + target.folder, undefined, target);
    if (!current()) return;
    accept(snapshot);
    const steps = [{ id: plan.id, from: plan.from, number: plan.temporary, other: plan.other, otherNumber: plan.number },
      { id: plan.other, from: plan.number, number: plan.from, other: plan.id, otherNumber: plan.temporary },
      { id: plan.id, from: plan.temporary, number: plan.number, other: plan.other, otherNumber: plan.from }];
    while (plan.step < steps.length) {
      const step = steps[plan.step], value = library.series?.[step.id], other = library.series?.[step.other];
      if (value?.name !== plan.name || other?.name !== plan.name || other.number !== step.otherNumber || ![step.from, step.number].includes(value.number)) throw new Error('Another edit changed these clips. Refresh status before retrying the move.');
      if (value.number !== step.number) {
        if (seriesMembers(plan.name).some(([id, label]) => id !== step.id && label.number === step.number)) throw new Error('Another clip now uses this position. Refresh status before retrying the move.');
        const result = await request('civitai/' + target.folder + '/series', { id: step.id, enabled: true, name: plan.name, number: step.number }, target);
        if (!current()) return;
        if (result.series?.name !== plan.name || result.series.number !== step.number || Object.keys(result.shifted || {}).length) throw new Error('The app did not confirm the clip order. Refresh status and retry the move.');
        acceptSeries(result, step.id);
      }
      plan.step++; saveCreator(); render();
    }
  }
  async function removeCreatorSeries(row, target, current) {
    const snapshot = await request('civitai/' + target.folder, undefined, target);
    if (!current()) return;
    accept(snapshot);
    const label = library.series?.[row.id];
    if (row.following === null) {
      row.following = label?.name === row.name ? seriesMembers(row.name).filter(([, value]) => value.number > label.number).map(([id, value]) => ({ id, from: value.number, number: value.number - 1 })) : [];
      saveCreator();
    }
    if (label?.name === row.name) {
      const result = await request('civitai/' + target.folder + '/series', { id: row.id, enabled: false }, target);
      if (!current()) return;
      if (result.series !== null) throw new Error('The app did not confirm removal. Retry this change.');
      acceptSeries(result, row.id);
    }
    for (const following of row.following) {
      const value = library.series?.[following.id];
      if (!value || value.name !== row.name || value.number === following.number) continue;
      if (value.number !== following.from) throw new Error('Another edit changed this series. Refresh status before retrying.');
      const result = await request('civitai/' + target.folder + '/series', { id: following.id, enabled: true, name: row.name, number: following.number }, target);
      if (!current()) return;
      if (result.series?.name !== row.name || result.series.number !== following.number) throw new Error('The app did not confirm the new clip number. Retry this change.');
      acceptSeries(result, following.id); render();
    }
  }
  function acceptSeries(result, id) {
    if (result.id !== id || !Object.hasOwn(result, 'series') || result.series && (typeof result.series.name !== 'string' || !Number.isSafeInteger(result.series.number) || result.series.number < 1)) throw new Error('Invalid series response. Refresh status before retrying.');
    if (result.shifted && (typeof result.shifted !== 'object' || Array.isArray(result.shifted) || Object.values(result.shifted).some(label => typeof label?.name !== 'string' || !Number.isSafeInteger(label.number) || label.number < 1))) throw new Error('Invalid series insertion response. Refresh status.');
    library.series ||= {}; Object.assign(library.series, result.shifted || {});
    if (result.series) library.series[id] = result.series; else delete library.series[id];
  }
  async function drainCreator() {
    if (!creator.active || !creator.pending.length && !creator.removals.length && !creator.reorder && !creator.finishing || creator.error || creatorSaving || busy || syncing || connecting || !connected || !library?.series_labels) return;
    const draft = creator, epoch = generation, target = { ...config };
    refreshRevision++; creatorSaving = true; busy = true;
    try {
      while (draft === creator && epoch === generation && (draft.pending.length || draft.removals.length || draft.reorder || draft.finishing)) {
        if (draft.reorder) {
          const plan = draft.reorder; creatorCurrent = { kind: 'reorder', id: plan.id }; render();
          await reorderCreatorSeries(plan, target, () => draft === creator && epoch === generation);
          if (draft !== creator || epoch !== generation) return;
          draft.reorder = null; saveCreator(); continue;
        }
        if (draft.removals.length) {
          const removal = draft.removals[0]; creatorCurrent = { kind: 'remove', id: removal.id }; render();
          await removeCreatorSeries(removal, target, () => draft === creator && epoch === generation);
          if (draft !== creator || epoch !== generation) return;
          draft.removals.shift(); saveCreator(); continue;
        }
        if (draft.finishing && !draft.pending.length) {
          const result = draft.name ? await queueCreatorSeries(draft.name, draft.queueCategory, target, () => draft === creator && epoch === generation) : { added: 0, skipped: 0 };
          if (draft !== creator || epoch !== generation) return;
          creator = { active: false, name: '', pending: [], removals: [], reorder: null, finishing: false, queueCategory: '', error: '' };
          $('creator-pick').value = ''; $('creator-name').value = ''; saveCreator();
          message(`${result.added} clip(s) added to the app queue.${result.skipped ? ' Already queued, completed, ignored or set-aside clips were kept.' : ''}\nStart downloads in Motion Workspace. Ready to create a new series.`);
          return;
        }
        const row = draft.pending[0];
        creatorCurrent = { kind: 'append', id: row.id };
        if (!draft.name) {
          const names = new Set(Object.values(library.series || {}).map(label => label.name));
          const base = row.title || 'Series from Civitai ' + row.id;
          let name = base, suffix = 2;
          while (names.has(name)) { const tail = ' (' + suffix++ + ')'; name = base.slice(0, 200 - tail.length) + tail; }
          draft.name = name; saveCreator();
        }
        render();
        let result;
        if (library.series_append) {
          row.attempted = true; saveCreator();
          result = await request('civitai/' + target.folder + '/series', { id: row.id, enabled: true, append: true, name: draft.name }, target);
        } else {
          const snapshot = await request('civitai/' + target.folder, undefined, target);
          if (draft !== creator || epoch !== generation) return;
          accept(snapshot);
          const previous = library.series?.[row.id];
          if (previous?.name === draft.name) result = { id: row.id, series: previous };
          else {
            const number = (seriesMembers().at(-1)?.[1].number || 0) + 1;
            if (!Number.isSafeInteger(number)) throw new Error('This series has reached the largest supported clip number.');
            row.attempted = true; saveCreator();
            result = await request('civitai/' + target.folder + '/series', { id: row.id, enabled: true, name: draft.name, number }, target);
          }
        }
        if (draft !== creator || epoch !== generation) return;
        if (!result.series || result.series.name !== draft.name) throw new Error('The app did not confirm the series addition. Refresh status and retry.');
        acceptSeries(result, row.id); draft.pending = draft.pending.filter(pending => pending.id !== row.id); saveCreator();
      }
    } catch (error) {
      if (draft === creator && epoch === generation) { draft.error = error.message; try { saveCreator(); } catch {} message('Series creator: ' + error.message, true); }
    } finally { creatorSaving = false; creatorCurrent = null; busy = false; render(); }
  }
  function updateProfileVideos() {
    const route = location.pathname.match(/^\/user\/([^/]+)(?:\/[^/]+)?\/?$/);
    let username;
    try { username = route && decodeURIComponent(route[1]); } catch { /* Invalid profile URL. */ }
    const remove = () => { profileShortcut?.remove(); profileShortcut = null; };
    if (!username) { remove(); return; }
    const profileLink = (link, view) => {
      try {
        const url = new URL(link.href, location.origin), match = url.pathname.match(/^\/user\/([^/]+)(?:\/([^/]+))?\/?$/);
        return url.origin === location.origin && match && decodeURIComponent(match[1]).toLowerCase() === username.toLowerCase() && (match[2] || '') === view;
      } catch { return false; }
    };
    const images = [...document.querySelectorAll('a[href*="/user/"]')].filter(link =>
      profileLink(link, 'images') && !link.matches('[aria-disabled="true"]') && getComputedStyle(link).display !== 'none');
    const image = images.find(link => link.closest('nav,[role="tablist"]')) || images.find(link => link.getAttribute('role') === 'tab') || images[0];
    if (!image) { remove(); return; }
    let scope = image.closest('nav,[role="tablist"]') || image.parentElement;
    if (!image.closest('nav,[role="tablist"]')) {
      for (let parent = image.parentElement, depth = 0; parent && depth < 3; parent = parent.parentElement, depth++) {
        scope = parent;
        if ([...parent.querySelectorAll('a[href]')].some(link => ['','posts','models'].some(view => profileLink(link, view)))) break;
      }
    }
    if ([...scope.querySelectorAll('a[href]')].some(link => link !== profileShortcut && profileLink(link, 'videos'))) { remove(); return; }
    const url = new URL(galleryURL('creator', { username }, location.origin));
    const sorting = new URL(location.href).searchParams.get('sort') || new URL(image.href).searchParams.get('sort');
    if (sorting) url.searchParams.set('sort', sorting);
    if (!profileShortcut?.isConnected || profileShortcut.previousElementSibling !== image) {
      remove(); profileShortcut = document.createElement('a'); profileShortcut.dataset.s3fProfileVideos = 'true';
      profileShortcut.textContent = 'Videos';
      image.after(profileShortcut);
    }
    if (profileShortcut.href !== url.href) profileShortcut.href = url.href;
    profileShortcut.title = 'Browse ' + username + '’s videos';
    profileShortcut.className = image.className;
    profileShortcut.style.cssText = image.style.cssText;
    const active = location.pathname.replace(/\/$/, '') === url.pathname;
    if (active) profileShortcut.setAttribute('aria-current', 'page'); else profileShortcut.removeAttribute('aria-current');
    if (image.getAttribute('role') === 'tab') {
      profileShortcut.setAttribute('role', 'tab'); profileShortcut.setAttribute('aria-selected', String(active));
    } else { profileShortcut.removeAttribute('role'); profileShortcut.removeAttribute('aria-selected'); }
  }
  async function readContext(target) {
    let value;
    try { value = await request('companion', undefined, target); }
    catch (error) {
      if (error.status !== 404) throw error;
      const missing = 'The Motion Workspace connection API is missing. Use the Docker app address in Settings and update its companion support.';
      if (target.kind === 'workspace' || target.server === config.server && config.kind === 'workspace') throw new Error(missing);
      const result = await request('civitai-node', undefined, target);
      if (!Array.isArray(result.nodes) || typeof result.host_connected !== 'boolean') throw new Error('Update the app or node pack to connect its library.');
      if (!result.host_connected) throw new Error(missing);
      const node = nodeFromContext(result);
      return { ...node, kind: 'comfyui', server: target.server,
        notice: !node ? result.nodes.length ? 'Select your Folder Processing Timeline node in ComfyUI, or open its workspace.' : 'The current ComfyUI workflow has no enabled Folder Processing Timeline node.'
          : !node.ready ? node.error || 'Run Prepare on your Folder Processing Timeline node.' : '' };
    }
    if (value?.app !== 'motion-workspace' || typeof value.url !== 'string' || value.library !== null &&
      (!FOLDER.test(value.library?.folder) || typeof value.library.root !== 'string' || value.library.ready !== true)) throw new Error('Invalid Motion Workspace connection response. Update the app.');
    const address = connection(value.url).server;
    return { ...value.library, kind: 'workspace', title: 'Motion Workspace', capabilities: value.capabilities,
      server: new URL(address).origin === new URL(target.server).origin ? target.server : address,
      notice: value.error || (value.library ? '' : 'Choose a library in Motion Workspace.') };
  }
  async function request(path, body, target = { ...config }, options = {}) {
    if (body !== undefined) {
      const context = await readContext(target);
      if (!context.ready || context.folder !== target.folder || context.server !== target.server || context.kind !== nodeContext?.kind || context.node !== nodeContext?.node) {
        connected = false; connectionError = true;
        connectionNotice = context.kind === 'workspace' ? 'Your active library changed. Click Refresh status to follow it before saving.' : 'Your Folder node changed. Click Refresh status to follow it before saving.';
        throw new Error(connectionNotice);
      }
    }
    return new Promise((resolve, reject) => {
      const address = new URL(apiURL(path, target));
      if (!options.fullCatalogue && nodeContext?.capabilities?.clip_status && /^civitai\/[a-f0-9]{32}(?:\/(?:category|ignore))?$/.test(path)) {
        const visible = [], loaded = [];
        for (const [element, item] of cards) {
          const rect = element.getBoundingClientRect();
          (rect.width && rect.height && rect.bottom > 0 && rect.top < innerHeight && rect.right > 0 && rect.left < innerWidth ? visible : loaded).push(item.id);
        }
        const ids = [...new Set([...(focused ? [focused.id] : []), ...(creator.active ? seriesMembers().map(([id]) => id) : []), ...visible, ...selected.keys(), ...loaded])].slice(0, 200);
        address.searchParams.set('ids', ids.join(','));
      }
      const url = address.href;
      GM_xmlhttpRequest({ method: body === undefined ? 'GET' : 'POST', url,
        headers: body === undefined ? { Accept: 'application/json' } : { Accept: 'application/json', 'Content-Type': 'application/json', ...(nodeContext?.kind === 'workspace' ? { Origin: new URL(target.server).origin } : {}) },
        data: body === undefined ? undefined : JSON.stringify(body), timeout: ['civitai-node', 'companion'].includes(path) ? 15000 : options.fullCatalogue || path.endsWith('/queue') && body?.action === 'add' ? 300000 : 60000,
        onload(response) {
          if (response.finalUrl && new URL(response.finalUrl).origin !== new URL(url).origin) {
            reject(new Error('The app request redirected to another server. Check the connection address.')); return;
          }
          if (response.status < 200 || response.status >= 300) {
            const detail = String(response.responseText || '').replace(/<[^>]*>/g, ' ').trim().slice(0, 400);
            const error = new Error(`App HTTP ${response.status}: ${detail || 'request failed'}`); error.status = response.status;
            reject(error); return;
          }
          try { resolve(JSON.parse(response.responseText)); }
          catch { reject(new Error('The app did not return library data. Check its address and installed version.')); }
        },
        onerror() { reject(new Error('Tampermonkey could not contact the app. Allow this address in the extension; check its network permissions.')); },
        onabort() { reject(new Error('The app request was cancelled.')); },
        ontimeout() { reject(new Error('The app timed out. Your selection is kept; refresh status before retrying.')); },
      });
    });
  }
  function accept(value) {
    if (!value || value.folder !== config.folder || !value.items || !Array.isArray(value.categories) ||
      !Array.isArray(value.ignored) || !Array.isArray(value.queue?.items)) throw new Error('Invalid library response. Update Motion Workspace.');
    if (Array.isArray(value.status_ids) && library?.folder === value.folder) {
      const items = { ...library.items };
      for (const id of value.status_ids) delete items[id];
      value = { ...value, items: { ...items, ...value.items },
        unindexed_ids: [...new Set([...(library.unindexed_ids || []).filter(id => !value.status_ids.includes(id)), ...(value.unindexed_ids || [])])],
        status_ids: [...new Set([...(library.status_ids || Object.keys(library.items)), ...value.status_ids])] };
    }
    library = value; connected = true; lastSync = Date.now();
  }
  async function syncLibrary(background = false, revision = refreshRevision) {
    if (!config.folder || syncing) return;
    const epoch = generation, target = { ...config };
    const current = () => epoch === generation && (!background || revision === refreshRevision && !busy && !connecting);
    if (!background) syncing = true;
    render();
    try {
      const value = await request('civitai/' + target.folder, undefined, target);
      if (current()) accept(value);
    } catch (error) { if (current()) { connected = false; connectionError = true; connectionNotice = 'Library unavailable · ' + error.message; throw error; } }
    finally { if (!background) syncing = false; render(); }
  }
  async function act(fn) {
    if (busy || syncing || connecting) return;
    refreshRevision++;
    busy = true; render();
    try { await fn(); } catch (error) { message(error.message, true); }
    finally { busy = false; render(); }
  }
  function fill(select, rows, value, placeholder) {
    const values = placeholder === undefined ? rows : [{ value: '', label: placeholder }, ...rows], signature = JSON.stringify(values);
    if (select.dataset.options !== signature) {
      select.replaceChildren(...values.map(row => {
        const option = document.createElement('option'); option.value = row.value; option.textContent = row.label; option.disabled = !!row.disabled; return option;
      }));
      select.dataset.options = signature;
    }
    select.value = values.some(row => row.value === value) ? value : '';
  }
  async function discover(quiet = false, background = false) {
    const next = quiet ? { ...config } : connection($('server').value);
    const revision = refreshRevision, current = () => !background || revision === refreshRevision && !busy && !connecting;
    lastRefreshAttempt = Date.now();
    if (background) backgroundRefreshing = true;
    else { connecting = true; connectionError = false; }
    following = true;
    if (!quiet) connectionNotice = 'Connecting to your library…';
    render();
    try {
      let node = await readContext(next);
      if (!current()) return;
      const migrated = node.server !== next.server;
      if (migrated) {
        const controller = await readContext({ server: node.server });
        if (!current()) return;
        if (controller.kind !== 'workspace' || controller.server !== node.server) throw new Error('The Motion Workspace address could not be confirmed. Enter the app address directly.');
        node = controller; next.server = controller.server;
      }
      next.folder = node?.ready && FOLDER.test(node.folder) ? node.folder : '';
      if (next.server !== config.server || next.folder !== config.folder) {
        saveCreator();
        const previousSelection = node.kind === 'workspace' && next.folder === config.folder ? [...selected.values()] : [];
        generation++; library = null; connected = false; focused = null; selected.clear(); $('category').value = '';
        config = next; loadSelection();
        for (const row of previousSelection) if (!selected.has(row.id)) selected.set(row.id, row);
        if (previousSelection.length) saveSelection();
      }
      const changedKind = config.kind !== node.kind;
      next.kind = node.kind;
      nodeContext = node; config = next; if (!quiet || migrated) $('server').value = config.server;
      connectionNotice = node.notice; connectionError = false;
      if (!quiet || migrated || changedKind) persist();
      if (config.folder) {
        await syncLibrary(background, revision);
        if (!current()) return;
        if (!quiet || migrated) { if (!quiet) $('settings').open = false; message(node.kind === 'workspace' ? `${migrated ? 'Connected directly to Motion Workspace. ' : ''}Following the app’s active library.` : 'Following your ComfyUI node. Queue and categories use its folder.'); }
      } else { connected = false; if (!quiet) message(connectionNotice); }
    } catch (error) {
      if (!current()) return;
      if (next.server === config.server) connected = false;
      connectionError = true;
      connectionNotice = error.status === 404 ? 'Connect to the Docker app address in Settings and update its companion support.'
        : library && next.server === config.server ? 'App unavailable · ' + error.message : error.message;
      throw new Error(connectionNotice);
    } finally { if (background) backgroundRefreshing = false; else connecting = false; render(); }
  }
  const sync = () => discover(true);
  const copies = id => library?.items[id] || [], queued = id => library?.queue.items.find(row => row.id === id);
  function entry(id, clip) { return clip ? copies(id).find(row => row.id === clip) : copies(id).find(row => row.id === queued(id)?.clip) || copies(id).find(row => row.status !== 'ignored') || copies(id)[0]; }
  function categoryOptions(select, value) {
    const names = [...new Set([...(library?.categories || []), ...(value ? [value] : [])])].sort((a, b) => a.localeCompare(b));
    fill(select, names.map(name => ({ value: name, label: name })), value, 'Choose when approving');
  }
  function target(id, clip) {
    const chosen = entry(id, clip), row = queued(id), previous = selected.get(id);
    return { id, clip: clip || previous?.clip || chosen?.id || null,
      category: previous?.category ?? ($('category').value || row?.category || chosen?.category || ''),
      name: chosen?.name || row?.name || 'Civitai ' + id, site: previous?.site || location.hostname };
  }
  function toggle(id, clip) {
    if (!config.folder) return;
    if (selected.has(id)) selected.delete(id); else selected.set(id, target(id, clip));
    try { saveSelection(); } catch (error) { message('Selection could not be saved: ' + error.message, true); } render();
  }
  function focus(id) {
    if (focused?.id !== id) $('gallery-status').textContent = '';
    focused = { id, clip: selected.get(id)?.clip || queued(id)?.clip || entry(id)?.id || null };
    minimize(false); showView('clip'); render();
  }
  async function enqueue(rows) {
    const epoch = generation, target = { ...config };
    const result = await saveQueue(() => rows.filter(row => !queued(row.id) && queueable(row)), target, () => epoch === generation);
    if (!result) return;
    const skipped = rows.filter(row => !queueable(row)).length;
    for (const row of rows) if (queued(row.id) && queueable(row)) selected.delete(row.id);
    saveSelection(); await sync();
    message(`${result.added} clip(s) saved to the library queue.${skipped ? ' Skipped ' + skipped + ' ignored or set-aside clip(s); these remain selected.' : ''}\nStart the queue in Motion Workspace when ready.`);
  }
  function queueable(row) {
    return !library.ignored.includes(row.id) && !library.set_aside?.[row.id] && entry(row.id, row.clip)?.status !== 'ignored';
  }
  async function saveQueue(getRows, target, current) {
    for (let attempt = 0; attempt < 2; attempt++) {
      const rows = getRows();
      if (!rows.length) return { added: 0 };
      let queue;
      try { queue = await request('civitai/' + target.folder + '/queue', { action: 'add', items: rows }, target); }
      catch (error) {
        if (!current()) return;
        if (attempt || error.status !== 400 || !/Restore ignored clips before adding them to the queue\./.test(error.message)) throw error;
        message('Checking local review decisions so ignored copies can be skipped…');
        const snapshot = await request('civitai/' + target.folder, undefined, target, { fullCatalogue: true });
        if (!current()) return;
        accept(snapshot); continue;
      }
      if (!current()) return;
      if (!Array.isArray(queue?.items) || rows.some(row => !queue.items.some(item => item.id === row.id))) throw new Error('The app did not confirm all clips in the queue. Refresh status and retry.');
      library.queue = queue;
      return { added: rows.length };
    }
  }
  async function queueCreatorSeries(name, category, target, current) {
    const snapshot = await request('civitai/' + target.folder, undefined, target);
    if (!current()) return;
    accept(snapshot);
    const members = seriesMembers(name);
    if (!members.length) return { added: 0, skipped: 0 };
    const additions = () => members.filter(([id]) => { const status = statusOf(library, id); return !queued(id) && !status.done && !ACTIVE.has(status.state) && !['ignored', 'aside'].includes(status.state); }).map(([id]) => {
      const chosen = entry(id);
      return { id, clip: chosen?.id || null, category: category || chosen?.category || '', name: chosen?.name || 'Civitai ' + id, site: location.hostname };
    }).filter(queueable);
    const result = await saveQueue(additions, target, current);
    if (!result) return;
    return { added: result.added, skipped: members.length - result.added };
  }
  function finishCreator(name = creator.name) {
    if (busy || syncing || connecting || !connected || creatorSaving || creator.pending.length || creator.removals.length || creator.reorder || creator.finishing) return;
    if (!creator.active) creator = { active: true, name, pending: [], removals: [], reorder: null, finishing: false, queueCategory: '', error: '' };
    creator.finishing = true; creator.queueCategory = $('category').value; creator.error = '';
    try { saveCreator(); message(''); } catch (error) { creator.finishing = false; message(error.message, true); }
    render();
  }
  async function applyCategories(rows) {
    const failures = []; let changed = 0;
    for (const row of rows) {
      if (!row.category) { failures.push('Civitai ' + row.id + ': choose a category.'); continue; }
      try {
        const local = copies(row.id), queue = queued(row.id);
        if (!local.length && !queue) { failures.push('Civitai ' + row.id + ': add it to the queue first.'); continue; }
        await request('folders/' + config.folder + '/civitai_category', { id: row.id, clip: row.clip || queue?.clip || local[0]?.id || null, category: row.category }); changed++;
      } catch (error) { failures.push('Civitai ' + row.id + ': ' + error.message); }
    }
    await sync(); message(`${changed} category change(s) saved.` + (failures.length ? '\n' + failures.join('\n') : ''), !!failures.length);
  }
  async function queueAction(action, id) {
    const row = queued(id); if (!row) throw new Error('This clip is no longer in the queue. Refresh status.');
    library.queue = await request('civitai/' + config.folder + '/queue', { action, key: row.key });
    await sync(); message(action === 'remove' ? 'Removed from queue. Saved files and drafts are kept.' : action === 'first' ? 'Clip moved to the front of the queue.' : 'Clip queued for retry.');
  }
  function button(label, fn, local = false) {
    const control = document.createElement('button'); control.type = 'button'; control.textContent = label;
    control.dataset.local = String(local);
    control.disabled = busy || syncing || !local && !connected; control.onclick = () => act(fn); return control;
  }
  function renderLists() {
    $('selected-count').textContent = String(selected.size);
    const selectionState = JSON.stringify({ generation, rows: [...selected.values()], categories: library?.categories });
    if (selectionState !== selectionSignature) {
      selectionSignature = selectionState;
      $('selection-list').replaceChildren(...[...selected.values()].map(row => {
        const li = document.createElement('li'), title = document.createElement('strong'), controls = document.createElement('div'), category = document.createElement('select');
        title.textContent = 'Civitai ' + row.id; controls.className = 'row'; category.setAttribute('aria-label', 'Category for Civitai ' + row.id);
        categoryOptions(category, row.category); category.disabled = busy || syncing;
        category.onchange = () => { row.category = category.value; try { saveSelection(); } catch (error) { message(error.message, true); } render(); };
        controls.append(button('Details', async () => focus(row.id), true), button('Deselect', async () => { selected.delete(row.id); saveSelection(); }, true));
        li.append(title, category, controls); return li;
      }));
    }
    const queue = library?.queue; $('queue-count').textContent = String(queue?.items.length || 0);
    $('queue-status').textContent = queue ? `Queue: ${queue.stage}. Start or pause processing in the workspace.` : 'Connect to see the saved queue.';
    const queueState = JSON.stringify({ generation, queue, status: queue?.items.map(row => statusOf(library, row.id)) });
    if (queueState !== queueSignature) {
      queueSignature = queueState;
      $('queue-list').replaceChildren(...(queue?.items || []).map(row => {
        const li = document.createElement('li'), title = document.createElement('strong'), state = document.createElement('span'), note = document.createElement('small'), controls = document.createElement('div');
        title.textContent = 'Civitai ' + row.id; title.title = row.name; controls.className = 'row';
        const status = statusOf(library, row.id); state.className = 'pill'; state.dataset.state = status.state; state.textContent = status.label;
        note.textContent = row.error || row.category || 'Category chosen at approval'; controls.append(button('Details', async () => focus(row.id), true));
        if (RETRY.has(row.state)) controls.append(button('Retry', () => queueAction('retry', row.id)));
        if (row.state === 'waiting') controls.append(button('Do next', () => queueAction('first', row.id)));
        if (!ACTIVE.has(row.state)) controls.append(button('Remove', () => queueAction('remove', row.id)));
        li.append(title, ' ', state, document.createElement('br'), note, controls); return li;
      }));
    }
    for (const control of shadow.querySelectorAll('#selection-list button,#queue-list button')) control.disabled = busy || syncing || !connected && control.dataset.local !== 'true';
    for (const control of $('selection-list').querySelectorAll('select')) control.disabled = busy || syncing;
  }
  function renderClip() {
    $('clip').hidden = !focused; if (!focused) return;
    const id = focused.id, local = copies(id), row = queued(id), chosen = entry(id, focused.clip), status = statusOf(library, id);
    const locked = busy || syncing || !connected, active = ACTIVE.has(row?.state) || chosen?.processing || library?.downloads?.[id]?.state === 'downloading';
    $('clip-title').textContent = 'Civitai ' + id; $('clip-state').textContent = status.label; $('clip-state').dataset.state = status.state;
    $('copy-label').hidden = local.length < 2 && (!focused.clip || !!chosen);
    fill($('copy'), local.map(item => ({ value: item.id, label: item.name })), chosen?.id, focused.clip && !chosen ? 'Copy changed · choose again' : undefined);
    categoryOptions($('clip-category'), selected.get(id)?.category ?? row?.category ?? chosen?.category ?? $('category').value);
    $('copy').disabled = $('clip-category').disabled = locked;
    $('clip-hint').textContent = chosen && !chosen.civitai_temporary ? 'Apply moves this local copy and its funscripts to the category.'
      : 'The category is the destination for approval. Review and approve drafts in the workspace.';
    $('clip-enqueue').disabled = locked || !!row || ['ignored', 'aside'].includes(status.state); $('clip-enqueue').textContent = row ? 'In queue' : 'Add to queue';
    $('clip-apply').disabled = locked || active || !chosen && !row || !$('clip-category').value;
    $('clip-select').disabled = !config.folder; $('clip-select').textContent = selected.has(id) ? 'Deselect' : 'Select';
    $('clip-ignore').textContent = status.state === 'ignored' ? 'Restore ignored' : 'Ignore'; $('clip-ignore').disabled = locked || active;
    $('clip-aside').textContent = status.state === 'aside' ? 'Return to review' : 'Set aside'; $('clip-aside').disabled = locked || library?.set_aside === undefined;
    $('clip-remove').hidden = !row; $('clip-remove').disabled = locked || active;
    $('clip-retry').hidden = !row || !RETRY.has(row.state); $('clip-retry').disabled = locked;
    $('clip-review').href = workspaceURL(); $('clip-review').hidden = !config.folder;
    renderGallery(); renderSeries();
  }
  function render() {
    const locked = busy || syncing || connecting;
    $('connection-status').textContent = connectionNotice || (connected ? `Connected · ${nodeContext.kind === 'workspace' ? 'following Motion Workspace’s active library' : `following ${nodeContext.title} (node ${nodeContext.node})`}\n${library.root}\nSynced ${new Date(lastSync).toLocaleTimeString()}`
      : library ? 'App unavailable · showing last saved status' : 'Connect to Motion Workspace.');
    $('connection-status').classList.toggle('error', connectionError || !!library && !connected);
    $('launcher').dataset.connected = String(connected); $('launcher').dataset.error = String(!!(connectionError || creator.error));
    $('launcher').title = $('connection-status').textContent;
    $('launcher-label').textContent = creator.active ? 'Series creator' : 'Funscript';
    $('launcher').title = creator.active ? 'Series creator · ' + (creator.error || creator.name || 'click + on the first clip') : $('connection-status').textContent;
    $('launcher-count').textContent = String(creator.active ? seriesMembers().length : selected.size); $('launcher-count').hidden = creator.active ? !seriesMembers().length : !selected.size;
    $('panel-summary').textContent = creator.active ? 'Series creator · ' + (creator.name || 'click + to start') : connected ? (library.root.split(/[\\/]/).filter(Boolean).at(-1) || 'Connected') + (nodeContext.kind === 'workspace' ? ' · app' : ' · node ' + nodeContext.node) : connecting ? 'Connecting…' : connectionError ? 'Connection needs attention' : 'Following your active library';
    $('panel-summary').title = $('connection-status').textContent;
    $('connect-result').textContent = $('connection-status').textContent; $('connect-result').classList.toggle('error', connectionError);
    $('connect').textContent = connecting ? 'Connecting…' : 'Connect';
    $('node-folder').textContent = nodeContext?.root ? nodeContext.root + (nodeContext.kind === 'workspace' ? '' : ' · node ' + nodeContext.node) : 'Choose a library in Motion Workspace';
    for (const id of ['connect', 'server']) $(id).disabled = locked || connecting;
    for (const id of ['category', 'new-category', 'add-category']) $(id).disabled = locked || !connected;
    $('refresh').disabled = locked || !following; categoryOptions($('category'), $('category').value);
    $('open-library').hidden = !config.folder; if (config.folder) $('open-library').href = workspaceURL();
    $('counts').textContent = `${new Set([...cards.values()].map(row => row.id)).size} loaded · ${selected.size} selected`;
    $('enqueue').disabled = locked || !connected || ![...selected.keys()].some(id => !queued(id));
    $('apply-category').disabled = locked || !connected || !selected.size;
    for (const id of ['visible', 'loaded']) $(id).disabled = locked || !config.folder;
    $('clear').disabled = locked || !selected.size; renderLists(); renderClip(); renderCreator(); renderViews();
    const detailId = mediaId(location.href, location.origin);
    for (const [element, item] of cards) {
      const badge = badges.get(element); if (!badge) continue;
      const status = statusOf(library, item.id), isSelected = selected.has(item.id);
      const inSeries = creator.active && creator.name && library?.series?.[item.id]?.name === creator.name, pending = creator.active && creator.pending.some(row => row.id === item.id);
      badge.select.textContent = pending ? '…' : (creator.active ? inSeries : isSelected) ? '✓' : '+';
      badge.select.setAttribute('aria-pressed', String(!!(creator.active ? inSeries : isSelected)));
      const selectLabel = creator.active ? pending ? 'Waiting to add' : inSeries ? 'Already in ' + creator.name + ' · clip ' + library.series[item.id].number : 'Add to ' + (creator.name || 'new series') : isSelected ? 'Deselect' : 'Select';
      badge.select.title = selectLabel + ' · Civitai ' + item.id; badge.select.setAttribute('aria-label', badge.select.title);
      badge.select.disabled = creator.active ? creator.finishing || !connected || !library?.series_labels : !config.folder;
      badge.host.dataset.selected = String(!!(creator.active ? inSeries || pending : isSelected)); badge.state.dataset.state = status.state;
      badge.state.title = `${status.label} · Civitai ${item.id}${connected ? '' : ' · status may be out of date'}. Open clip controls.`;
      badge.state.setAttribute('aria-label', badge.state.title);
      badge.indicator.hidden = ['new', 'unknown'].includes(status.state); badge.indicator.dataset.state = status.state; badge.indicator.title = status.label;
      const series = library?.series?.[item.id];
      badge.series.hidden = !series; badge.series.textContent = series ? '#' + series.number : '';
      badge.series.title = series ? series.name + ' · clip ' + series.number : '';
      if (element.matches('a')) {
        if (hideDone && !creator.active && status.done && !isSelected && item.id !== detailId) element.setAttribute('data-s3f-hide-done', 'true');
        else element.removeAttribute('data-s3f-hide-done');
      }
    }
    renderPlayback();
    if (creator.active && (creator.pending.length || creator.removals.length || creator.reorder || creator.finishing) && !creator.error && !creatorSaving && !locked && connected) queueMicrotask(drainCreator);
  }
  function mount(element) {
    const container = element.matches('video') ? element.parentElement : element; if (!container) return null;
    let placement = placements.get(container);
    if (!placement) {
      placement = { count: 0, changed: getComputedStyle(container).position === 'static', value: container.style.getPropertyValue('position'), priority: container.style.getPropertyPriority('position') };
      if (placement.changed) container.style.setProperty('position', 'relative'); placements.set(container, placement);
    }
    placement.count++;
    const badgeHost = document.createElement('span'); badgeHost.className = 's3f-civitai-badge';
    badgeHost.style.cssText = 'position:absolute;left:8px;bottom:8px;z-index:30;max-width:calc(100% - 16px);display:block;pointer-events:none;';
    const root = badgeHost.attachShadow({ mode: 'open' });
    root.innerHTML = `<style>
      div{display:flex;gap:4px;align-items:center}button{font:600 15px/1 system-ui,sans-serif;cursor:pointer;width:26px;height:26px;border:1px solid #68798e;border-radius:6px;color:#edf4ff;background:#182334e8;padding:0}
      button,.series{opacity:0;pointer-events:none;transition:opacity .1s}button:hover{border-color:#9cdec4}button[aria-pressed=true]{background:#216651}
      :host([data-active=true]) button,:host(:focus-within) button,:host([data-selected=true]) .select{opacity:1;pointer-events:auto}
      :host([data-active=true]) .series,:host(:focus-within) .series{opacity:1}
      :host([data-active=true]) button:disabled,:host(:focus-within) button:disabled{opacity:.4;cursor:default}
      button:focus-visible{outline:2px solid #9cdec4;outline-offset:2px}[data-state=done]{background:#387e58}[data-state=draft]{background:#9b7943}[data-state=waiting]{background:#4c79a6}[data-state=error],[data-state=interrupted]{background:#ad5967}
      [hidden]{display:none!important}.series{font:600 10px/1.3 system-ui,sans-serif;color:#ffe4bd;background:#5a422a;padding:3px 5px;border-radius:5px}
      .status-dot{position:absolute;right:9px;top:9px;width:8px;height:8px;border:1px solid #d4dfec66;border-radius:50%;background:#7c8798;pointer-events:auto}
      :host([data-active=true]) .status-dot,:host(:focus-within) .status-dot{opacity:0;pointer-events:none}
      @media(hover:none) and (pointer:coarse){button{opacity:1;pointer-events:auto}.status-dot{display:none}}
    </style><div><button class="select" type="button" aria-pressed="false">+</button><button type="button" data-state="unknown">⋯</button><button type="button" data-sound aria-pressed="false">♪</button><span class="series" hidden></span></div><span class="status-dot" hidden></span>`;
    const [select, state, sound] = root.querySelectorAll('button'), series = root.querySelector('.series'), indicator = root.querySelector('.status-dot');
    for (const type of ['pointerdown', 'pointerup', 'mousedown', 'mouseup', 'dblclick', 'keydown', 'keyup']) badgeHost.addEventListener(type, event => event.stopPropagation());
    select.onclick = event => { event.preventDefault(); event.stopPropagation(); scan(); const live = cards.get(element); if (live) { if (creator.active) addCreatorClip(live.id, element); else toggle(live.id); } };
    state.onclick = event => { event.preventDefault(); event.stopPropagation(); scan(); const live = cards.get(element); if (live) focus(live.id); };
    sound.onclick = event => {
      event.preventDefault(); event.stopPropagation(); scan();
      if (activePreview?.element === element && activePreview.sound) { mutedHover = element; stopPreview(); }
      else { mutedHover = null; startPreview(element, true, false); }
    };
    const hoverArea = element.matches('video') ? container : element;
    const enter = event => { if (event.pointerType === 'touch') return; badgeHost.dataset.active = 'true'; mutedHover = null; hovered = element; if (playHover) startPreview(element); };
    const leave = () => { badgeHost.dataset.active = 'false'; if (hovered === element) hovered = null; if (mutedHover === element) mutedHover = null; if (activePreview?.element === element) stopPreview(); };
    hoverArea.addEventListener('pointerenter', enter); hoverArea.addEventListener('pointerleave', leave); previewVisibility.observe(element);
    container.append(badgeHost);
    if (hoverArea.matches(':hover')) enter({ pointerType: 'mouse' });
    return { host: badgeHost, container, hoverArea, select, state, sound, series, indicator, enter, leave };
  }
  function unmount(element, badge) {
    if (activePreview?.element === element) stopPreview(); if (hovered === element) hovered = null;
    badge.hoverArea.removeEventListener('pointerenter', badge.enter); badge.hoverArea.removeEventListener('pointerleave', badge.leave); previewVisibility.unobserve(element);
    badge.host.remove(); element.removeAttribute('data-s3f-hide-done'); const placement = placements.get(badge.container);
    if (placement && --placement.count === 0) {
      if (placement.changed && badge.container.style.getPropertyValue('position') === 'relative' && !badge.container.style.getPropertyPriority('position')) {
        if (placement.value) badge.container.style.setProperty('position', placement.value, placement.priority); else badge.container.style.removeProperty('position');
      }
      placements.delete(badge.container);
    }
  }
  function scan() {
    clearTimeout(scanTimer); scanTimer = null;
    updateProfileVideos();
    const next = new Map(), videoGallery = /^\/(?:videos|user\/[^/]+\/videos)\/?$/.test(location.pathname);
    for (const element of document.querySelectorAll('a[href*="/images/"],a[href*="/videos/"]')) {
      const id = mediaId(element.href, location.origin);
      // Still images in mixed galleries must not enter a video processing queue.
      if (id && (element.querySelector('video,source[type^="video/"]') || videoGallery && element.querySelector('img,canvas'))) next.set(element, { id });
    }
    const detailId = mediaId(location.href, location.origin);
    if (detailId) for (const video of document.querySelectorAll('video')) {
      if (!video.closest('a[href*="/images/"],a[href*="/videos/"]')) next.set(video, { id: detailId });
    }
    cards = next;
    if (activePreview && (next.get(activePreview.element)?.id !== activePreview.id || videoFor(activePreview.element) !== activePreview.video)) stopPreview();
    if (activePreview?.failed && activePreview.video.readyState > 0) stopPreview();
    for (const [element, badge] of badges) {
      const container = element.matches('video') ? element.parentElement : element;
      if (!cards.has(element) || container !== badge.container || badge.host.parentElement !== container) { unmount(element, badge); badges.delete(element); }
    }
    for (const element of cards.keys()) if (!badges.has(element)) { const badge = mount(element); if (badge) badges.set(element, badge); }
    if (hovered && playHover && !activePreview && cards.has(hovered)) startPreview(hovered);
    render();
    if (nodeContext?.capabilities?.clip_status && connected && [...cards.values()].some(item => !library.status_ids?.includes(item.id))) refresh();
  }
  function scheduleScan() { if (!scanTimer) scanTimer = setTimeout(scan, 180); }
  function selectCards(onlyVisible) {
    scan();
    for (const [element, item] of cards) {
      if (element.getAttribute('data-s3f-hide-done') === 'true') continue;
      const rect = element.getBoundingClientRect();
      if (onlyVisible && (!rect.width || !rect.height || rect.bottom <= 0 || rect.top >= innerHeight || rect.right <= 0 || rect.left >= innerWidth || getComputedStyle(element).visibility === 'hidden')) continue;
      if (!selected.has(item.id) && !['ignored', 'aside'].includes(statusOf(library, item.id).state)) selected.set(item.id, target(item.id));
    }
    saveSelection(); $('selection').open = true;
  }
  $('connect').onclick = () => act(() => discover());
  $('refresh').onclick = () => act(async () => { await sync(); message('Library status refreshed.'); });
  function playbackPreferences() {
    playHover = $('play-hover').checked; hoverSound = $('hover-sound').checked; mutedHover = null;
    stopPreview();
    $('playback-status').textContent = hoverSound ? 'Hover a video to hear it. Only the hovered clip plays with sound.' : 'Use Sound on a card, or enable Sound on hover.';
    try { persist(); } catch (error) { message(error.message, true); }
  }
  $('play-hover').onchange = $('hover-sound').onchange = playbackPreferences;
  $('volume').oninput = () => {
    volume = Number($('volume').value) / 100; $('volume-label').textContent = Math.round(volume * 100) + '%';
    if (activePreview) activePreview.video.volume = volume;
    try { persist(); } catch (error) { message(error.message, true); }
  };
  $('add-category').onclick = () => act(async () => {
    const name = $('new-category').value.trim(); if (!name) throw new Error('Enter a category name.');
    accept(await request('civitai/' + config.folder + '/category', { name })); categoryOptions($('category'), name); $('new-category').value = ''; message('Category saved: ' + name);
  });
  $('category').onchange = () => {
    for (const row of selected.values()) row.category = $('category').value;
    try { saveSelection(); } catch (error) { message(error.message, true); } render();
  };
  $('visible').onclick = () => act(async () => selectCards(true)); $('loaded').onclick = () => act(async () => selectCards(false));
  $('clear').onclick = () => act(async () => { selected.clear(); saveSelection(); });
  $('enqueue').onclick = () => act(() => enqueue([...selected.values()])); $('apply-category').onclick = () => act(() => applyCategories([...selected.values()]));
  $('creator-pick').onchange = () => { $('creator-name').value = ''; renderCreator(); };
  $('creator-start').onclick = () => {
    if (busy || syncing || connecting || !connected || !library?.series_labels) return;
    const picked = $('creator-pick').value, base = seriesTitle($('creator-name').value);
    let name = picked || base, suffix = 2;
    const names = new Set(Object.values(library.series || {}).map(label => label.name));
    if (!picked && name) while (names.has(name)) { const tail = ' (' + suffix++ + ')'; name = base.slice(0, 200 - tail.length) + tail; }
    creator = { active: true, name, pending: [], removals: [], reorder: null, finishing: false, queueCategory: '', error: '' };
    try { saveCreator(); } catch (error) { creator.active = false; message(error.message, true); }
    message(''); showView('creator'); render();
  };
  $('creator-finish').onclick = () => finishCreator();
  $('creator-queue').onclick = () => { if (!creator.active && $('creator-pick').value) finishCreator($('creator-pick').value); };
  $('creator-retry').onclick = () => act(async () => {
    const draft = creator; await sync();
    if (draft !== creator) throw new Error('The active library changed. Start or resume its series creator.');
    draft.error = ''; saveCreator();
  });
  $('creator-discard').onclick = () => {
    if (creatorSaving || creator.reorder || creator.finishing) return;
    creator.pending = []; creator.removals = []; creator.error = ''; saveCreator(); render();
  };
  $('clip-close').onclick = () => { focused = null; showView('browse'); render(); };
  for (const [button, kind] of [['clip-author-open', 'creator'], ['clip-post-open', 'post']]) $(button).onclick = () => {
    const id = focused?.id; if (!id) return;
    const element = [...cards].find(([, item]) => item.id === id)?.[0]; void openGallery(kind, id, element);
  };
  $('clip-gallery').onclick = async () => {
    if (galleryBusy || !focused) return;
    const id = focused.id, element = [...cards].find(([, item]) => item.id === id)?.[0]; galleryBusy = true; renderGallery();
    $('gallery-status').textContent = 'Finding the author and post…';
    try { await findGallery(id, element); if (focused?.id === id) { renderGallery(); $('gallery-status').textContent = 'Gallery links ready.'; } }
    catch (error) { if (focused?.id === id) $('gallery-status').textContent = error.message; }
    finally { galleryBusy = false; renderGallery(); }
  };
  for (const id of ['series-enabled', 'series-name', 'series-number']) $(id).addEventListener(id === 'series-enabled' ? 'change' : 'input', () => {
    if (seriesForm) seriesForm.dirty = true; renderSeries(); $('series-status').textContent = 'Unsaved series label.';
  });
  $('series-pick').onchange = () => {
    if (seriesForm) seriesForm.dirty = true;
    $('series-name').value = $('series-pick').value;
    if ($('series-pick').value && !$('series-number').value) {
      const numbers = Object.values(library?.series || {}).filter(label => label.name === $('series-pick').value).map(label => label.number);
      const next = Math.max(0, ...numbers) + 1; $('series-number').value = Number.isSafeInteger(next) ? String(next) : '';
    }
    renderSeries(); $('series-status').textContent = 'Unsaved series label.';
  };
  $('series-builder').onclick = () => {
    if (!connected || !config.folder) { message('Connect the folder workspace first.', true); return; }
    window.open(workspaceURL('series'), '_blank', 'noopener');
  };
  $('series-save').onclick = () => act(async () => {
    const id = focused.id, formKey = seriesForm.key, enabled = $('series-enabled').checked, number = Number($('series-number').value), name = $('series-name').value.trim();
    if (enabled && (!name || !Number.isSafeInteger(number) || number < 1)) throw new Error('Enter a series name and a positive whole clip number.');
    const result = await request('civitai/' + config.folder + '/series', { id, enabled, name, number });
    acceptSeries(result, id);
    if (focused?.id === id && seriesForm.key === formKey) {
      seriesForm.dirty = false; renderSeries(); $('series-status').textContent = result.series ? 'Series label saved in the library.' : 'Series label removed.';
    }
    const moved = Object.keys(result.shifted || {}).length;
    message(result.series ? `${result.series.name} · clip ${result.series.number} saved.${moved ? ` Moved ${moved} clip(s) up one position.` : ''}` : 'Series label removed.');
  });
  $('copy').onchange = () => { focused.clip = $('copy').value || null; render(); };
  $('clip-category').onchange = () => {
    const row = selected.get(focused.id) || target(focused.id, focused.clip); row.clip = focused.clip; row.category = $('clip-category').value; selected.set(row.id, row);
    try { saveSelection(); } catch (error) { message(error.message, true); } render();
  };
  const focusedTarget = () => ({ ...target(focused.id, focused.clip), category: $('clip-category').value });
  $('clip-enqueue').onclick = () => act(() => enqueue([focusedTarget()])); $('clip-apply').onclick = () => act(() => applyCategories([focusedTarget()]));
  $('clip-select').onclick = () => toggle(focused.id, focused.clip);
  $('clip-remove').onclick = () => act(() => queueAction('remove', focused.id)); $('clip-retry').onclick = () => act(() => queueAction('retry', focused.id));
  $('clip-ignore').onclick = () => act(async () => {
    const id = focused.id, ignored = statusOf(library, id).state !== 'ignored'; accept(await request('civitai/' + config.folder + '/ignore', { id, ignored }));
    if (ignored) selected.delete(id); saveSelection(); message(ignored ? 'Clip ignored in the library. Saved files are kept.' : 'Clip restored.');
  });
  $('clip-aside').onclick = () => act(async () => {
    const row = focusedTarget(), restore = !!library.set_aside?.[row.id];
    library.queue = await request('civitai/' + config.folder + '/queue', { action: restore ? 'restore_review' : 'set_aside', items: [row] });
    if (!restore) selected.delete(row.id); saveSelection(); await sync(); message(restore ? 'Clip returned to review.' : 'Clip set aside. Saved files and drafts are kept.');
  });
  $('hide-done').onchange = () => { hideDone = $('hide-done').checked; try { persist(); } catch (error) { message(error.message, true); } render(); };
  function minimize(value) {
    collapsed = value; $('body').hidden = value; $('panel').hidden = value; $('launcher').hidden = !value;
    $('launcher').setAttribute('aria-expanded', String(!value)); host.style.width = value ? 'auto' : 'min(360px,calc(100% - 24px))';
    try { persist(); } catch (error) { message(error.message, true); }
  }
  $('launcher').onclick = () => { if (connectionError || !following) showView('settings'); minimize(false); };
  $('collapse').onclick = () => minimize(true); GM_registerMenuCommand('Show Civitai Funscript library', () => minimize(false));
  for (const view of ['browse', 'creator', 'clip', 'settings']) $('tab-' + view).onclick = () => showView(view);
  shadow.querySelector('nav').onkeydown = event => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    const buttons = [...shadow.querySelectorAll('nav button')].filter(button => !button.disabled), current = buttons.indexOf(shadow.activeElement);
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 : (current + (event.key === 'ArrowRight' ? 1 : -1) + buttons.length) % buttons.length;
    event.preventDefault(); buttons[next].click(); buttons[next].focus();
  };
  const style = document.createElement('style'); style.textContent = 'a[data-s3f-hide-done="true"]{display:none !important}'; document.head.append(style);
  new MutationObserver(scheduleScan).observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ['src', 'href', 'data-src', 'type'] });
  window.addEventListener('popstate', scheduleScan);
  const stopHover = () => { if (hovered) badges.get(hovered)?.leave(); hovered = null; stopPreview(); };
  window.addEventListener('blur', stopHover);
  document.addEventListener('visibilitychange', () => { if (document.hidden) stopHover(); });
  const refresh = () => {
    if (!document.hidden && !busy && !syncing && !connecting && !backgroundRefreshing && following && Date.now() - lastRefreshAttempt >= 5000) {
      void discover(true, true).catch(error => message(error.message, true));
    }
  };
  window.addEventListener('focus', refresh); document.addEventListener('visibilitychange', refresh);
  setInterval(() => { scheduleScan(); refresh(); }, 15000);
  loadSelection(); minimize(collapsed); scan(); if (following) void act(() => discover());
})();
