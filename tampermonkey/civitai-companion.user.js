// ==UserScript==
// @name         Civitai — Sam3D Funscript Library Companion
// @namespace    local.civred-clip
// @version      2.0.0
// @description  Add Civitai videos to the node pack's queue, manage categories, and see saved library status while browsing.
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
    catch { throw new Error('Enter your ComfyUI address or Folder workspace URL.'); }
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) {
      throw new Error('Use an HTTP or HTTPS ComfyUI address without credentials in the URL.');
    }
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
  function statusOf(library, id) {
    if (!library) return { state: 'unknown', label: 'Connect library', done: false };
    const copies = library.items[id] || [], row = library.queue.items.find(item => item.id === id);
    if (library.set_aside?.[id]) return { state: 'aside', label: 'Set aside', done: false };
    if (library.ignored.includes(id) || copies.length && copies.every(item => item.status === 'ignored')) {
      return { state: 'ignored', label: 'Ignored', done: false };
    }
    const labels = { waiting: 'In queue', downloading: 'Downloading in ComfyUI', processing: 'Processing in ComfyUI',
      error: 'Queue failed', interrupted: 'Interrupted', deferred: 'Waiting for editor', skipped: 'Skipped' };
    if (row && labels[row.state]) return { state: row.state, label: labels[row.state], done: false };
    if (library.downloads?.[id]?.state === 'downloading') return { state: 'downloading', label: labels.downloading, done: false };
    if (copies.some(item => item.processing)) return { state: 'processing', label: labels.processing, done: false };
    if (row?.state === 'approved' || copies.some(item => ['approved', 'existing'].includes(item.status) && !item.script_warning)) {
      return { state: 'done', label: 'Done · funscript saved', done: true };
    }
    if (row?.state === 'ready' || copies.some(item => item.processed)) return { state: 'draft', label: 'Draft · ready for review', done: false };
    return copies.length ? { state: 'downloaded', label: 'In library · needs processing', done: false } : { state: 'new', label: 'New', done: false };
  }
  if (typeof module !== 'undefined' && module.exports) { module.exports = { connection, mediaId, statusOf }; return; }
  if (!SITES.has(location.hostname) || document.getElementById('s3f-civitai-companion')) return;

  const read = (key, fallback) => { try { return GM_getValue(key, fallback); } catch { return fallback; } };
  const saved = read(SETTINGS, {}) || {};
  let config;
  try { config = { ...connection(saved.server || 'http://127.0.0.1:8188/'), folder: FOLDER.test(saved.folder) ? saved.folder : '' }; }
  catch { config = { server: 'http://127.0.0.1:8188/', folder: '' }; }
  let library = null, selected = new Map(), cards = new Map(), badges = new Map(), focused = null;
  let busy = false, syncing = false, connected = false, generation = 0, scanTimer = null, lastSync = 0;
  let selectionSignature = '', queueSignature = '';
  let hideDone = saved.hideDone === true, collapsed = saved.collapsed === true;
  const placements = new Map(), host = document.createElement('aside');
  host.id = 's3f-civitai-companion';
  host.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:2147483646;width:min(390px,calc(100vw - 24px));color-scheme:dark;';
  const shadow = host.attachShadow({ mode: 'open' });
  shadow.innerHTML = `
    <style>
      :host { font:13px/1.45 system-ui,sans-serif; color:#e8edf5; text-align:left; }
      * { box-sizing:border-box; } [hidden] { display:none !important; }
      .panel { background:#131c2a; border:1px solid #45566c; border-radius:12px; box-shadow:0 10px 40px #0009; overflow:hidden; }
      header { display:flex; align-items:center; justify-content:space-between; padding:10px 12px; background:#1e2a3c; gap:8px; }
      header strong { font-size:14px; } #body { max-height:75vh; overflow:auto; padding:12px; }
      p { margin:8px 0; } .hint,small { color:#a9b8cd; font-size:12px; } .error { color:#ffb2b2; }
      .row { display:flex; align-items:center; flex-wrap:wrap; gap:6px; margin:8px 0; }
      button,input,select { font:inherit; color:inherit; border:1px solid #53647b; background:#213047; border-radius:6px; padding:6px 8px; }
      button { cursor:pointer; } button:hover:enabled { background:#314762; } button:disabled { opacity:.45; cursor:default; }
      button.primary { background:#176455; border-color:#4cba9b; }
      button:focus-visible,input:focus-visible,select:focus-visible { outline:2px solid #81dcc2; outline-offset:2px; }
      input[type=text],input[type=url],select { width:100%; min-width:0; } input[type=checkbox] { accent-color:#63d6b5; }
      label { display:block; margin:8px 0; } summary { cursor:pointer; color:#bed0e6; }
      details { margin:10px 0; } .row > input { flex:1; width:0; } .row > label { margin:0; }
      #connection-status,#status { overflow-wrap:anywhere; white-space:pre-line; }
      #clip { border:1px solid #45566c; padding:10px; border-radius:8px; margin-top:10px; }
      #clip-title { font-weight:700; } .pill { display:inline-block; border-radius:5px; padding:3px 7px; background:#293951; margin:5px 0; }
      [data-state=done] { background:#185440; color:#aaf0cb; } [data-state=draft] { background:#594623; color:#ffe0a3; }
      [data-state=waiting] { background:#234879; color:#c4ddff; }
      [data-state=error],[data-state=interrupted] { background:#632e36; color:#ffc5cc; }
      ol { list-style:none; padding:0; margin:0; } li { padding:8px 0; border-bottom:1px solid #324056; }
      li .row { margin:4px 0; } li strong { overflow-wrap:anywhere; } a { color:#8edfc7; }
      #selection-list,#queue-list { max-height:220px; overflow:auto; }
    </style>
    <section class="panel">
      <header><strong>Civitai · Funscript library</strong><button id="collapse" type="button" aria-label="Minimize panel">−</button></header>
      <div id="body">
        <p id="connection-status" role="status">Connect to your node pack.</p>
        <details id="settings" open><summary>Connection</summary>
          <label>ComfyUI address or workspace URL<input id="server" type="url" placeholder="http://127.0.0.1:8188/"></label>
          <div class="row"><button id="connect" class="primary">Connect</button></div>
          <p class="hint">Prepare your video folder in Folder Processing Timeline first.</p>
        </details>
        <label>Library<select id="library"><option value="">Connect to list libraries</option></select></label>
        <div class="row"><button id="refresh">Refresh status</button><a id="open-library" target="_blank" rel="noopener noreferrer" hidden>Open ComfyUI</a></div>
        <label>Destination category<select id="category"><option value="">Choose when approving</option></select></label>
        <div class="row"><input id="new-category" type="text" placeholder="New category, e.g. Dance/October" aria-label="New category"><button id="add-category">Add category</button></div>
        <div class="row"><label><input id="hide-done" type="checkbox"> Hide done</label><span id="counts"></span></div>
        <div class="row"><button id="visible">Select visible</button><button id="loaded">Select loaded</button><button id="clear">Clear selection</button></div>
        <div class="row"><button id="enqueue" class="primary">Add selected to queue</button><button id="apply-category">Apply category to selected</button></div>
        <p class="hint">Adding saves the queue. Start it in the node pack to download and process clips.</p>
        <p id="status" role="status" aria-live="polite"></p>
        <details id="selection"><summary>Selected clips · <span id="selected-count">0</span></summary><ol id="selection-list"></ol></details>
        <section id="clip" hidden>
          <div class="row"><span id="clip-title"></span><button id="clip-close" aria-label="Close clip controls">×</button></div>
          <span id="clip-state" class="pill"></span>
          <label id="copy-label" hidden>Local copy<select id="copy"></select></label>
          <label>Clip category<select id="clip-category"></select></label>
          <p id="clip-hint" class="hint"></p>
          <div class="row"><button id="clip-enqueue" class="primary">Add to queue</button><button id="clip-apply">Apply category</button><button id="clip-select">Select</button></div>
          <div class="row"><button id="clip-ignore">Ignore</button><button id="clip-aside">Set aside</button><button id="clip-remove">Remove from queue</button><button id="clip-retry">Retry</button></div>
          <a id="clip-review" target="_blank" rel="noopener noreferrer">Open ComfyUI · review in Folder workspace</a>
        </section>
        <details id="queue"><summary>Node pack queue · <span id="queue-count">0</span></summary><p id="queue-status" class="hint"></p><ol id="queue-list"></ol></details>
      </div>
    </section>`;
  document.body.append(host);
  const $ = id => shadow.getElementById(id);
  $('server').value = config.server; $('hide-done').checked = hideDone;
  function message(text, error = false) { $('status').textContent = text; $('status').classList.toggle('error', error); }
  function persist() { GM_setValue(SETTINGS, { ...config, hideDone, collapsed }); }
  const selectionKey = () => SELECTION + config.server + config.folder;
  function saveSelection() { if (config.folder) GM_setValue(selectionKey(), [...selected.values()]); }
  function loadSelection() {
    const rows = read(selectionKey(), []);
    selected = new Map((Array.isArray(rows) ? rows : []).filter(row => row && /^[1-9]\d*$/.test(row.id) &&
      typeof row.category === 'string' && SITES.has(row.site) && (!row.clip || FOLDER.test(row.clip))).map(row => [row.id, row]));
  }
  function apiURL(path, target = config) { return new URL('sam3d_funscript/' + path, target.server).href; }
  function comfyURL() { return config.server.replace(/\/api\/$/, '/'); }
  function request(path, body, target = { ...config }) {
    return new Promise((resolve, reject) => {
      const url = apiURL(path, target);
      GM_xmlhttpRequest({ method: body === undefined ? 'GET' : 'POST', url,
        headers: body === undefined ? { Accept: 'application/json' } : { Accept: 'application/json', 'Content-Type': 'application/json' },
        data: body === undefined ? undefined : JSON.stringify(body), timeout: 60000,
        onload(response) {
          if (response.finalUrl && new URL(response.finalUrl).origin !== new URL(url).origin) {
            reject(new Error('The ComfyUI request redirected to another server. Check the connection address.')); return;
          }
          if (response.status < 200 || response.status >= 300) {
            const detail = String(response.responseText || '').replace(/<[^>]*>/g, ' ').trim().slice(0, 400);
            reject(new Error(`ComfyUI ${response.status}: ${detail || 'request failed'}`)); return;
          }
          try { resolve(JSON.parse(response.responseText)); }
          catch { reject(new Error('ComfyUI did not return library data. Check its address and restart after updating the node pack.')); }
        },
        onerror() { reject(new Error('Cannot reach ComfyUI. Check that it is running and allow this server in Tampermonkey.')); },
        ontimeout() { reject(new Error('ComfyUI timed out. Your selection is kept; refresh status before retrying.')); },
      });
    });
  }
  function accept(value) {
    if (!value || value.folder !== config.folder || !value.items || !Array.isArray(value.categories) ||
      !Array.isArray(value.ignored) || !Array.isArray(value.queue?.items)) throw new Error('Invalid library response. Update the node pack and restart ComfyUI.');
    library = value; connected = true; lastSync = Date.now();
  }
  async function sync() {
    if (!config.folder || syncing) return;
    const epoch = generation, target = { ...config }; syncing = true;
    try {
      const value = await request('civitai/' + target.folder, undefined, target);
      if (epoch === generation) accept(value);
    } catch (error) { if (epoch === generation) { connected = false; throw error; } }
    finally { syncing = false; render(); }
  }
  async function act(fn) {
    if (busy || syncing) return;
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
  async function discover() {
    const next = connection($('server').value);
    if (!next.folder && next.server === config.server) next.folder = config.folder;
    // Keep the current connection and selection until discovery succeeds.
    let result;
    try { result = await request('civitai', undefined, next); }
    catch (error) { if (next.server === config.server) connected = false; throw error; }
    if (!Array.isArray(result.libraries)) throw new Error('Update the node pack and restart ComfyUI to list its libraries.');
    const libraries = result.libraries.filter(row => FOLDER.test(row.folder));
    if (!libraries.some(row => row.folder === next.folder)) next.folder = '';
    if (!next.folder && libraries.length === 1 && libraries[0].available) next.folder = libraries[0].folder;
    if (next.server !== config.server || next.folder !== config.folder) $('category').value = '';
    generation++; config = next; library = null; connected = false; focused = null; selected.clear();
    $('server').value = config.server;
    fill($('library'), libraries.map(row => ({ value: row.folder, label: row.root + (row.available ? '' : ' · drive unavailable'), disabled: !row.available })), config.folder, 'Choose library');
    persist();
    if (config.folder) { loadSelection(); await sync(); $('settings').open = false; message('Connected. Queue and category changes are saved in the node pack.'); }
    else message(libraries.length ? 'Choose the library you want to use.' : 'No video libraries found. Prepare a folder in Folder Processing Timeline, then Connect again.', !libraries.length);
    if (result.errors?.length) message('Some library records could not be read: ' + result.errors.map(row => row.error).join(' · '), true);
  }
  const copies = id => library?.items[id] || [], queued = id => library?.queue.items.find(row => row.id === id);
  function entry(id, clip) { return clip ? copies(id).find(row => row.id === clip) : copies(id).find(row => row.id === queued(id)?.clip) || copies(id)[0]; }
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
    if (busy || syncing) return;
    if (selected.has(id)) selected.delete(id); else selected.set(id, target(id, clip));
    try { saveSelection(); } catch (error) { message('Selection could not be saved: ' + error.message, true); } render();
  }
  function focus(id) {
    focused = { id, clip: selected.get(id)?.clip || queued(id)?.clip || copies(id)[0]?.id || null };
    collapsed = false; $('body').hidden = false; $('collapse').textContent = '−'; render(); $('clip').scrollIntoView({ block: 'nearest' });
  }
  async function enqueue(rows) {
    const additions = rows.filter(row => !queued(row.id));
    if (!additions.length) { message('These clips are already in the node pack queue.'); return; }
    const queue = await request('civitai/' + config.folder + '/queue', { action: 'add', items: additions });
    if (!Array.isArray(queue?.items)) throw new Error('Invalid queue response. Refresh status before retrying.');
    library.queue = queue;
    for (const row of rows) if (queued(row.id)) selected.delete(row.id);
    saveSelection(); await sync();
    message(`${additions.length} clip(s) saved to the node pack queue. Start the queue in ComfyUI when ready.`);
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
    $('queue-status').textContent = queue ? `Queue: ${queue.stage}. Start or pause processing in the node pack.` : 'Connect to see the saved queue.';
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
      : 'The category is the destination for approval. Review and approve drafts in the node pack.';
    $('clip-enqueue').disabled = locked || !!row || ['ignored', 'aside'].includes(status.state); $('clip-enqueue').textContent = row ? 'In queue' : 'Add to queue';
    $('clip-apply').disabled = locked || active || !chosen && !row || !$('clip-category').value;
    $('clip-select').disabled = busy || syncing; $('clip-select').textContent = selected.has(id) ? 'Deselect' : 'Select';
    $('clip-ignore').textContent = status.state === 'ignored' ? 'Restore ignored' : 'Ignore'; $('clip-ignore').disabled = locked || active;
    $('clip-aside').textContent = status.state === 'aside' ? 'Return to review' : 'Set aside'; $('clip-aside').disabled = locked || library?.set_aside === undefined;
    $('clip-remove').hidden = !row; $('clip-remove').disabled = locked || active;
    $('clip-retry').hidden = !row || !RETRY.has(row.state); $('clip-retry').disabled = locked;
    $('clip-review').href = comfyURL(); $('clip-review').hidden = !config.folder;
  }
  function render() {
    const locked = busy || syncing;
    $('connection-status').textContent = connected ? `Connected · ${library.root}\nSynced ${new Date(lastSync).toLocaleTimeString()}`
      : library ? 'ComfyUI unavailable · showing last saved status' : 'Connect to your node pack.';
    $('connection-status').classList.toggle('error', !!library && !connected);
    for (const id of ['connect', 'server', 'library']) $(id).disabled = locked;
    for (const id of ['category', 'new-category', 'add-category']) $(id).disabled = locked || !connected;
    $('refresh').disabled = locked || !config.folder; categoryOptions($('category'), $('category').value);
    $('open-library').hidden = !config.folder; if (config.folder) $('open-library').href = comfyURL();
    $('counts').textContent = `${new Set([...cards.values()].map(row => row.id)).size} loaded · ${selected.size} selected`;
    $('enqueue').disabled = locked || !connected || ![...selected.keys()].some(id => !queued(id));
    $('apply-category').disabled = locked || !connected || !selected.size;
    for (const id of ['visible', 'loaded']) $(id).disabled = locked || !config.folder;
    $('clear').disabled = locked || !selected.size; renderLists(); renderClip();
    const detailId = mediaId(location.href, location.origin);
    for (const [element, item] of cards) {
      const badge = badges.get(element); if (!badge) continue;
      const status = statusOf(library, item.id), isSelected = selected.has(item.id);
      badge.select.textContent = isSelected ? '✓' : '+'; badge.select.setAttribute('aria-pressed', String(isSelected));
      badge.select.setAttribute('aria-label', (isSelected ? 'Deselect' : 'Select') + ' Civitai ' + item.id); badge.select.disabled = locked || !config.folder;
      badge.state.textContent = status.label; badge.state.dataset.state = status.state;
      badge.state.title = `Civitai ${item.id}${connected ? '' : ' · status may be out of date'}. Open library controls.`;
      if (element.matches('a')) {
        if (hideDone && status.done && !isSelected && item.id !== detailId) element.setAttribute('data-s3f-hide-done', 'true');
        else element.removeAttribute('data-s3f-hide-done');
      }
    }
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
    badgeHost.style.cssText = 'position:absolute;left:8px;top:40px;z-index:30;max-width:calc(100% - 16px);display:block;pointer-events:auto;';
    const root = badgeHost.attachShadow({ mode: 'open' });
    root.innerHTML = `<style>
      div{display:flex;gap:4px;align-items:center}button{font:600 11px/1.3 system-ui,sans-serif;cursor:pointer;border:1px solid #a0b2ca;border-radius:5px;color:#edf4ff;background:#18283eea;padding:5px 7px;box-shadow:0 1px 4px #0007}
      button:first-child{font-size:15px;min-width:28px}button:hover{border-color:#8ee9c9}button[aria-pressed=true]{background:#176455}button:disabled{opacity:.5;cursor:default}
      button:focus-visible{outline:2px solid #8ee9c9;outline-offset:2px}[data-state=done]{background:#185440}[data-state=draft]{background:#594623}[data-state=waiting]{background:#234879}[data-state=error],[data-state=interrupted]{background:#632e36}
    </style><div><button type="button" aria-pressed="false">+</button><button type="button" data-state="unknown">Connect library</button></div>`;
    const [select, state] = root.querySelectorAll('button');
    for (const type of ['pointerdown', 'pointerup', 'mousedown', 'mouseup', 'dblclick', 'keydown', 'keyup']) badgeHost.addEventListener(type, event => event.stopPropagation());
    select.onclick = event => { event.preventDefault(); event.stopPropagation(); scan(); const live = cards.get(element); if (live) toggle(live.id); };
    state.onclick = event => { event.preventDefault(); event.stopPropagation(); scan(); const live = cards.get(element); if (live) focus(live.id); };
    container.append(badgeHost); return { host: badgeHost, container, select, state };
  }
  function unmount(element, badge) {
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
    const next = new Map(), videoGallery = /^\/videos\/?$/.test(location.pathname);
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
    for (const [element, badge] of badges) {
      const container = element.matches('video') ? element.parentElement : element;
      if (!cards.has(element) || container !== badge.container || badge.host.parentElement !== container) { unmount(element, badge); badges.delete(element); }
    }
    for (const element of cards.keys()) if (!badges.has(element)) { const badge = mount(element); if (badge) badges.set(element, badge); }
    render();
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
  $('connect').onclick = () => act(discover);
  $('library').onchange = () => act(async () => {
    generation++; config.folder = $('library').value; library = null; connected = false; focused = null;
    $('category').value = '';
    loadSelection(); persist(); await sync(); message('Library selected.');
  });
  $('refresh').onclick = () => act(async () => { await sync(); message('Library status refreshed.'); });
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
  $('clip-close').onclick = () => { focused = null; render(); };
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
    if (ignored) selected.delete(id); saveSelection(); message(ignored ? 'Clip ignored in the node pack. Saved files are kept.' : 'Clip restored.');
  });
  $('clip-aside').onclick = () => act(async () => {
    const row = focusedTarget(), restore = !!library.set_aside?.[row.id];
    library.queue = await request('civitai/' + config.folder + '/queue', { action: restore ? 'restore_review' : 'set_aside', items: [row] });
    if (!restore) selected.delete(row.id); saveSelection(); await sync(); message(restore ? 'Clip returned to review.' : 'Clip set aside. Saved files and drafts are kept.');
  });
  $('hide-done').onchange = () => { hideDone = $('hide-done').checked; try { persist(); } catch (error) { message(error.message, true); } render(); };
  function minimize(value) {
    collapsed = value; $('body').hidden = value; $('collapse').textContent = value ? '+' : '−'; $('collapse').setAttribute('aria-label', value ? 'Expand panel' : 'Minimize panel');
    try { persist(); } catch (error) { message(error.message, true); }
  }
  $('collapse').onclick = () => minimize(!collapsed); GM_registerMenuCommand('Show Civitai Funscript library', () => minimize(false));
  const style = document.createElement('style'); style.textContent = 'a[data-s3f-hide-done="true"]{display:none !important}'; document.head.append(style);
  new MutationObserver(scheduleScan).observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ['src', 'href', 'data-src', 'type'] });
  window.addEventListener('popstate', scheduleScan);
  const refresh = () => { if (!document.hidden && !busy && !syncing && config.folder) void sync().catch(error => message(error.message, true)); };
  window.addEventListener('focus', refresh); document.addEventListener('visibilitychange', refresh);
  setInterval(() => { scheduleScan(); refresh(); }, 15000);
  loadSelection(); minimize(collapsed); scan(); if (saved.server) void act(discover);
})();
