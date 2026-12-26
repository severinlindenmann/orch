  function setState(st) {
    document.body.dataset.state = st;
    $$('[data-show]').forEach((el) => { el.hidden = !el.dataset.show.split(' ').includes(st); });
    $$('[data-signin]').forEach((b) => {
      const busy = st === 'joining';
      b.disabled = busy; b.setAttribute('aria-busy', String(busy));
      b.innerHTML = busy ? '<span class="spinner x-spin" aria-hidden="true"></span> Connecting…' : 'Sign in';
    });
  }
  // "this browser had a web sign-in": a session gone on the next start means the admin or the relay ended it
  const WEBMARK = 'orch.app.web';
  const webMark = (on) => { try { if (on) localStorage.setItem(WEBMARK, '1'); else localStorage.removeItem(WEBMARK); } catch (_) { /* private window */ } };
  const hadWeb = () => { try { return !!localStorage.getItem(WEBMARK); } catch (_) { return false; } };
  // a cut browser keeps a mark that says why, but never opens kept data offline, also when a wipe did not finish
  const keptWeb = () => { try { return localStorage.getItem(WEBMARK) === '1'; } catch (_) { return false; } };
  const markCut = () => { try { if (hadWeb()) localStorage.setItem(WEBMARK, 'cut'); } catch (_) { /* private window */ } };
  // signed out or cut: the keys, the kept feed, the pictures and what the page shows all go
  // the large view of a sent picture keeps nothing once it is closed or the person is signed out
  function pictureClear() {
    const dlg = document.getElementById('picture'); if (!dlg) return;
    const img = dlg.querySelector('img'), get = dlg.querySelector('[data-download]');
    img.removeAttribute('src'); img.alt = ''; dlg.querySelector('h2').textContent = '';
    get.dataset.download = ''; delete get.dataset.name;
  }
  // A cut keeps a web mark until the next sign-in: the open page often notices it first, while nobody looks, and
  // the page loaded again must still say why (ORCH-5839).
  function endSession(state) {
    // what still runs stops too: a text being read aloud, the microphone, an open file; the person's settings go
    recDrop(); speakStop();
    if (V.view && V.view.src) URL.revokeObjectURL(V.view.src);
    Object.assign(V, { view: null, pins: [], pinMode: false, pinEdit: null, settings: null, settingsAsked: false });
    if (state === 'cut') markCut(); else webMark(false);
    draftsForget(); feedReset(); feedForget(); hereForget(); dropDev(); keysDrop(); blobsDrop(); offlineForget();
    DEV = null; DKEY = null; MEMKEY = null; clearInterval(timer);
    Object.assign(D, { ws: [], tickets: [], questions: [], messages: [], thread: [], loaded: false });
    for (const id of ['b-list', 'b-thread']) { const el = document.getElementById(id); if (el) el.innerHTML = ''; }
    V.shown = null;
    for (const d of document.querySelectorAll('dialog[open]')) d.close();
    pictureClear();
    setState(state);
  }
  function cut() { endSession('cut'); }

  let timer = null, busy = false;
  // ifNew: draw only when something new was read, so a page somebody is using is not drawn again for nothing
  async function refresh(withThread, ifNew) {
    if (busy || !DEV) return;
    busy = true;
    try {
      if (F.conn !== 'live' && !F.filling) await feedCatchUp().catch((e) => { if (e instanceof Cut) throw e; }); // the stream is down: read the feed here
      const was = ifNew ? D.sig + JSON.stringify(D.thread) : '';
      await loadAll(); if (withThread !== false) await loadThread();
      if (!ifNew || was !== D.sig + JSON.stringify(D.thread)) render();
      badgeAgain(); snapSave(); pushStateSave(); if (P.out.length) outboxFlush();
      newsLoad(); hereSync();
    } catch (e) { if (e instanceof Cut) cut(); } finally { busy = false; }
  }
  // The live stream says something came in the old format (ORCH-4939): read it now, at most once a second; a read
  // that is already running may have missed it, so another one follows it.
  let soon = null, lastSoon = 0;
  function refreshSoon() {
    if (soon) return;
    soon = setTimeout(() => {
      soon = null;
      if (!DEV || document.hidden) return; // a hidden page reads again when it is shown
      if (busy || !D.loaded) return refreshSoon();
      lastSoon = Date.now(); refresh(true, true);
    }, Math.max(100, lastSoon + 1000 - Date.now()));
  }
  async function startApp(welcome) {
    setState('app');
    clearInterval(timer);
    const dev = DEV;
    if (!dev.web) DKEY = (await keyGet(dev.id)) || null;
    if (DEV !== dev) return;
    feedReset(); D.loaded = false;
    render();
    // The list comes from the workspaces and tickets; the feed is read behind it (from the place this browser
    // kept, else from the start) and each page is drawn as it comes (ORCH-3341).
    const kept = SHARED ? null : await feedLoad(dev.id);
    if (DEV !== dev) return;
    if (kept) feedRestore(kept);
    feedFill(dev);
    try { await loadAll(); render(); await loadThread(); render(); } catch (e) { if (e instanceof Cut) return cut(); toast('The relay could not be reached. Trying again.', true); }
    if (P.open) openItem(P.open);
    snapSave(); pushStateSave(); outboxFlush();
    if (welcome) toast('You are signed in. This browser is called ' + (DEV.name || 'This browser') + '.');
    timer = setInterval(() => { if (!document.hidden) refresh(); }, POLL_MS);
    if (!startApp.seen) { startApp.seen = true; document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); }); }
  }

  // ---- sign in with the relay account (ORCH-4140) ----
  // The relay's own pages ask for the name, the password and the code (or an outside account); this tab keeps the
  // state and the PKCE verifier until the relay sends it back to /app/signin/back.
  const PEND = 'orch.app.signin';
  const hadInvite = /(?:^#|&)code=pc_/.test(location.hash || ''); // an old invitation link: no longer used
  if (hadInvite) history.replaceState(null, '', location.pathname);
  function signinError(words) {
    setState('signin');
    const err = $('[data-signin-error]'); err.textContent = words; err.hidden = false;
  }
  async function meWeb() {
    try {
      const r = await fetch('/app/me', { headers: webHeaders(), credentials: 'same-origin', cache: 'no-store' });
      clockFrom(r);
      if (r.status >= 500) return OFFLINE; // the relay is down or restarting: not signed out
      return r.ok ? await r.json() : null;
    } catch (_) { return OFFLINE; } // no connection
  }
  async function signIn() {
    setState('joining');
    $('[data-signin-error]').hidden = true;
    try {
      const verifier = b64u(crypto.getRandomValues(new Uint8Array(32)));
      const state = b64u(crypto.getRandomValues(new Uint8Array(24)));
      const challenge = b64u(await crypto.subtle.digest('SHA-256', enc(verifier)));
      const shared = !!($('[data-shared]') && $('[data-shared]').checked);
      sessionStorage.setItem(PEND, JSON.stringify({ state, verifier, shared }));
      const r = await fetch('/app/signin/start', { method: 'POST', headers: webHeaders({ 'Content-Type': 'application/json' }), body: JSON.stringify({ state, code_challenge: challenge, code_challenge_method: 'S256' }), credentials: 'same-origin', cache: 'no-store' });
      if (r.status === 429) return signinError('Too many sign-ins started from this network. Wait a few minutes, then try again.');
      if (!r.ok) throw new Error('start ' + r.status);
      location.assign((await r.json()).url);
    } catch (_) { signinError('Sign-in did not work. Check the connection and press Sign in again.'); }
  }
  async function finishSignIn() {
    const q = new URLSearchParams(location.search);
    history.replaceState(null, '', '/app'); // the code leaves the address bar and the history at once
    let p = null;
    try { p = JSON.parse(sessionStorage.getItem(PEND) || 'null'); sessionStorage.removeItem(PEND); } catch (_) { p = null; }
    const code = q.get('code'), state = q.get('state');
    if (!p || !code || p.state !== state) return signinError('This sign-in was started in another tab or has ended. Press Sign in again.');
    setState('joining');
    try {
      const r = await fetch('/app/signin/finish', { method: 'POST', headers: webHeaders({ 'Content-Type': 'application/json' }), body: JSON.stringify({ code, state, code_verifier: p.verifier, shared: p.shared }), credentials: 'same-origin', cache: 'no-store' });
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        // switched off by the admin: trying again cannot help, so the relay's sentence says who can (ORCH-5287)
        return signinError((j.error === 'devices_off' && j.message) || 'Sign-in did not work. Press Sign in again.');
      }
      const me = await meWeb();
      if (!me || me.kind !== 'web') return signinError('Sign-in did not work. Press Sign in again.');
      if (DEV && !DEV.web) { dropDev(); keysDrop(); } // the old browser link on this browser is no longer needed
      return startWeb(me, true);
    } catch (_) { return signinError('Sign-in did not work. Check the connection and press Sign in again.'); }
  }
  async function startWeb(me, welcome) {
    DEV = { id: me.device, name: me.person ? me.person + ' · ' + me.name : me.name, web: true, own: me.devices || [] };
    SHARED = !!me.shared;
    webMark(!SHARED);
    if (SHARED) { await feedForget(); await keysDrop(); await offlineForget(); }
    draftsLoad();
    try { DKEY = await ensureKey(me); } catch (x) { if (x instanceof Cut) return cut(); DKEY = null; }
    P.offline = false;
    if (!SHARED) await swStart();
    try { await notifyCheck(me); } catch (x) { if (x instanceof Cut) return cut(); }
    await outboxRead();
    await startApp(false);
    if (welcome) toast('You are signed in' + (SHARED ? '. Nothing is kept on this computer.' : '.'));
  }
  // A fresh authenticator code for Always, a command approval, Put it live, or a new key (resolves true when accepted).
  function stepUp() {
    return new Promise((ok) => {
      const d = $('#stepup'), f = d.querySelector('form'), err = d.querySelector('[data-stepup-error]');
      err.hidden = true; f.reset();
      const done = (v) => { f.onsubmit = null; d.onclose = null; if (d.open) d.close(); ok(v); };
      f.onsubmit = async (e) => {
        e.preventDefault();
        const r = await fetch('/app/stepup', { method: 'POST', headers: webHeaders({ 'Content-Type': 'application/json' }), body: JSON.stringify({ code: f.elements.code.value.trim() }), credentials: 'same-origin', cache: 'no-store' }).catch(() => null);
        if (r && r.ok) return done(true);
        let j = {}; try { j = r ? await r.json() : {}; } catch (_) { /* no body */ }
        err.textContent = j.message || 'That did not work. Check the connection and try again.'; err.hidden = false;
      };
      d.onclose = () => done(false);
      d.showModal(); f.elements.code.focus();
    });
  }
  // An old browser link learns when it stops (the relay cuts it then).
  async function oldLinkNote() {
    try {
      const r = await fetch('/app/me', { headers: { 'X-Orch-Phone': DEV.id, Authorization: 'Bearer ' + DEV.token }, credentials: 'omit', cache: 'no-store' });
      if (r.status === 410) return cut();
      const j = r.ok ? await r.json() : {};
      if (!j.old_link_ends) return;
      const b = $('#b-oldlink');
      b.querySelector('[data-oldlink-text]').textContent = 'This browser link stops on ' + new Date(j.old_link_ends).toLocaleDateString([], { day: 'numeric', month: 'long' }) + '. Sign in with your relay account instead.';
      b.hidden = false;
    } catch (_) { /* shown next time */ }
  }

