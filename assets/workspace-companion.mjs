// Share the visible app's library without delaying navigation or offline work.
export function installLibrarySharing(current) {
  let pending = Promise.resolve();
  function share(folder = current()) {
    if (!folder || document.hidden || !navigator.onLine) return pending;
    pending = pending.then(async () => {
      if (folder !== current() || document.hidden || !navigator.onLine) return;
      const response = await fetch('/sam3d_funscript/companion', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({folder}), cache: 'no-store', signal: AbortSignal.timeout(5000),
      });
      if (!response.ok) throw new Error(`Library sharing HTTP ${response.status}`);
    }).catch(error => console.warn('Civitai companion could not share the active library:', error.message));
    return pending;
  }
  window.addEventListener('focus', () => share());
  window.addEventListener('online', () => share());
  document.addEventListener('visibilitychange', () => { if (!document.hidden) share(); });
  return share;
}
