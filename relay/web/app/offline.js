/* offline (ORCH-4142, proposal of ORCH-4137 section 5.2): the installed app. The worker (/app/sw.js), notifications
   with Web Push, the Needs you count on the app icon, a copy of the lists for a start without a connection, and the
   outbox: a text written offline waits here with its proof made when it was written and goes out when the connection
   is back (the relay takes it up to 24 hours later, once). A shared computer keeps none of it; sign-out and a cut
   wipe all of it, the notification address on the relay included. */
  const SNAPDB = 'orch.relay.snap', OUTDB = 'orch.relay.outbox', PUSHDB = 'orch.relay.push';
  const NOTIFY_NO = 'orch.app.notify-no';
  const OUTBOX_MAX_S = 24 * 3600;
  const SNAP_V = 1;
  const OFFLINE = { offline: true }; // meWeb: the relay could not be reached (not: signed out)
  const P = { reg: null, me: null, subOn: false, out: [], flushing: false, offline: false, snapAt: 0, pushState: '', badge: -1, open: null };
  const swOk = () => 'serviceWorker' in navigator && window.isSecureContext;
  const pushOk = () => swOk() && 'PushManager' in window && 'Notification' in window;
  const standalone = () => matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
  function unb64u(s) {
    const b = atob(String(s).replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((String(s).length + 3) % 4));
    return Uint8Array.from(b, (c) => c.charCodeAt(0));
  }
  const lsGet = (k) => { try { return localStorage.getItem(k); } catch (_) { return null; } };
  const lsSet = (k, v) => { try { if (v == null) localStorage.removeItem(k); else localStorage.setItem(k, v); } catch (_) { /* private window */ } };

  // ---- the worker: only for a browser that keeps things ----
  async function swStart() {
    if (!swOk() || SHARED || !DEV || !DEV.web) return null;
    try { P.reg = await navigator.serviceWorker.register('/app/sw.js', { scope: '/app' }); } catch (_) { P.reg = null; }
    return P.reg;
  }
  async function swGone() {
    if (!swOk()) return;
    try {
      const reg = await navigator.serviceWorker.getRegistration('/app');
      if (reg) { const s = reg.pushManager && await reg.pushManager.getSubscription(); if (s) await s.unsubscribe(); await reg.unregister(); }
    } catch (_) { /* nothing registered */ }
    try { for (const k of await caches.keys()) if (k.startsWith('orch-app-')) await caches.delete(k); } catch (_) { /* no cache storage */ }
    P.reg = null; P.subOn = false;
  }

  // ---- what the worker needs to check a push: this device, the workspaces' keys and names, the badge ----
  async function pushStateSave() {
    if (SHARED || !DEV || !DEV.web || !P.subOn) return;
    const keys = {};
    for (const w of D.ws) { const k = w.signing_key; if (k && typeof k.public_key === 'string') keys[w.id] = { pk: k.public_key, name: String(w.name || '').slice(0, 40) }; }
    const st = { me: DEV.id, keys, badge: Math.max(0, P.badge) };
    const s = JSON.stringify(st);
    if (s === P.pushState) return;
    P.pushState = s;
    await dbStore(PUSHDB, 'readwrite', (o) => o.put(st, 'state')).catch(() => { P.pushState = ''; });
  }
  // the Needs you count on the installed app's icon
  function badgeSet(n) {
    if (SHARED || n === P.badge) return;
    P.badge = n;
    try { if (navigator.setAppBadge) (n ? navigator.setAppBadge(n) : navigator.clearAppBadge()).catch(() => {}); } catch (_) { /* no badges here */ }
    pushStateSave();
  }

  // The worker counts a push up by itself, so what it left on the icon can differ from what this page set last
  // (ORCH-5462): after each load, and when the worker counted something this page knows, the real count is set again.
  function badgeAgain() {
    if (!P.subOn || !D.loaded) return;
    P.badge = -1; P.pushState = '';
    badgeSet(needsItems().length);
  }

  // ---- notifications ----
  // The row under Chats after the install row: draft A's second state. Only after a click is the browser asked.
  function notifyRow() {
    if (!pushOk() || SHARED || !DEV || !DEV.web || P.subOn || !P.me || lsGet(NOTIFY_NO) === '1' || Notification.permission === 'denied') return '';
    return `<div class="banner x-install" data-notify-row><div class="grow"><p><strong>${standalone() ? 'orch is on this device.' : 'Notifications on this device.'}</strong> Get a notification when a helper needs you?</p></div>
      <div class="actions"><button type="button" class="btn outline sm" data-notify-go>Turn on notifications</button><button type="button" class="btn ghost sm" data-notify-no>Not now</button></div></div>`;
  }
  function notifyDismiss() { if (!SHARED) lsSet(NOTIFY_NO, '1'); }
  async function notifyOn() {
    if (!pushOk() || SHARED || !P.me) return;
    let perm = Notification.permission;
    try { if (perm === 'default') perm = await Notification.requestPermission(); } catch (_) { perm = 'denied'; }
    if (perm !== 'granted') {
      notifyDismiss();
      toast(perm === 'denied' ? 'Notifications are blocked for this site. Allow them in the browser settings, then try again.' : 'Notifications stay off.', perm === 'denied');
      return render();
    }
    try {
      const reg = P.reg || await swStart();
      if (!reg) throw new Error('This browser cannot show notifications for orch.');
      await navigator.serviceWorker.ready;
      let sub = await reg.pushManager.getSubscription();
      if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: unb64u(P.me.push_key) });
      await api('POST', '/v1/phone/push', { webpush: sub.toJSON() });
      P.subOn = true; P.pushState = ''; await pushStateSave();
      toast('Notifications are on for this device.');
    } catch (x) { if (x instanceof Cut) return cut(); toast(x.message || 'Notifications could not be turned on. Try again.', true); }
    render();
  }
  async function notifyOff(quiet) {
    try { const reg = P.reg || (swOk() && await navigator.serviceWorker.getRegistration('/app')); const s = reg && await reg.pushManager.getSubscription(); if (s) await s.unsubscribe(); } catch (_) { /* gone already */ }
    P.subOn = false; P.pushState = '';
    await dbStore(PUSHDB, 'readwrite', (o) => { o.clear(); }).catch(() => {});
    try { await api('DELETE', '/v1/phone/push'); } catch (x) { if (x instanceof Cut) return cut(); if (!quiet) toast(x.message, true); }
    if (!quiet) { toast('Notifications are off for this device.'); render(); }
  }
  // At start: is this browser's address still on the relay? A browser that has one the relay forgot sends it again.
  async function notifyCheck(me) {
    P.me = me; P.subOn = false;
    if (!pushOk() || SHARED) return;
    try {
      const reg = P.reg || await navigator.serviceWorker.getRegistration('/app');
      const sub = reg && Notification.permission === 'granted' ? await reg.pushManager.getSubscription() : null;
      if (sub && !me.push_on) await api('POST', '/v1/phone/push', { webpush: sub.toJSON() });
      P.subOn = !!sub;
    } catch (x) { if (x instanceof Cut) throw x; }
  }
  // The Settings row: on or off for this device, with one line why it cannot be turned on here.
  function notifySetting() {
    const why = SHARED ? 'A shared computer gets no notifications.' : !pushOk() ? (/iPhone|iPad/.test(navigator.userAgent) && !standalone() ? 'On iPhone and iPad: add orch to the Home Screen first (Share, then Add to Home Screen).' : 'This browser cannot show notifications for orch.') : typeof Notification !== 'undefined' && Notification.permission === 'denied' ? 'Blocked for this site. Allow notifications in the browser settings.' : 'When a helper asks you something or a result is ready.';
    const can = pushOk() && !SHARED && (P.subOn || Notification.permission !== 'denied');
    return `<div class="card-row x-set"><span class="grow"><span class="title">Notifications on this device</span><p class="meta">${esc(why)}</p></span><button type="button" role="switch" class="switch" aria-checked="${P.subOn}" data-notify-set aria-label="Notifications on this device"${can ? '' : ' disabled'}></button></div>`;
  }

  // ---- a notification was clicked: open its chat or ticket ----
  function openItem(o) {
    if (!o || typeof o.id !== 'string') return;
    if (!D.loaded) { P.open = o; return; }
    P.open = null;
    if (o.kind === 'ticket' && tById(o.id)) { if (V.tab === 'settings') V.tab = 'tickets'; return go('ticket', o.id); }
    const ws = o.kind === 'chat' ? o.id : o.id.split('/')[0];
    if (wsById(ws)) { if (V.tab === 'settings') V.tab = 'chats'; go('chat', ws); }
  }
  function openFromHash() {
    const m = /^#open=([^&]+)/.exec(location.hash || '');
    if (!m) return;
    history.replaceState(null, '', location.pathname);
    let words = '';
    try { words = decodeURIComponent(m[1]); } catch (_) { return; } // a broken link opens the app as it is
    const [kind, ...rest] = words.split(':');
    if (['ticket', 'chat'].includes(kind)) P.open = { kind, id: rest.join(':') };
  }
  if (swOk()) navigator.serviceWorker.addEventListener('message', (e) => {
    if (e.data && e.data.open) openItem(e.data.open);
    if (e.data && e.data.counted && (F.ids.has(e.data.counted) || D.questions.some((q) => q.message.id === e.data.counted))) badgeAgain();
  });

  // ---- the copy of the lists for a start without a connection ----
  function snapSave() {
    if (SHARED || !DEV || !DEV.web || !D.loaded || Date.now() - P.snapAt < 30000) return;
    P.snapAt = Date.now();
    const snap = { v: SNAP_V, dev: { id: DEV.id, name: DEV.name, own: DEV.own }, at: Date.now(), ws: D.ws, tickets: D.tickets, questions: D.questions, messages: D.messages };
    dbStore(SNAPDB, 'readwrite', (o) => o.put(snap, 'last')).catch(() => { /* full or private: read again next time */ });
  }
  const snapLoad = () => dbStore(SNAPDB, 'readonly', (o) => o.get('last')).then((s) => (s && s.v === SNAP_V && s.dev && s.dev.id ? s : null), () => null);
  // No connection at start, but this browser had a web sign-in: show what it kept, then go live once the relay answers.
  async function startOffline() {
    const s = await snapLoad();
    if (!s) { setState('signin'); signinError('No connection. orch opens when the connection is back.'); return offlineWait(); }
    DEV = { id: s.dev.id, name: s.dev.name, web: true, own: s.dev.own };
    SHARED = false;
    DKEY = (await keyGet(DEV.id)) || null;
    Object.assign(D, { ws: s.ws || [], tickets: s.tickets || [], questions: s.questions || [], messages: s.messages || [], loaded: true });
    const kept = await feedLoad(DEV.id); if (kept) feedRestore(kept);
    P.offline = true; setState('app');
    await outboxRead();
    render();
    toast('No connection. You see what this device kept; texts you write go out when it is back.');
    offlineWait();
  }
  function offlineWait() {
    clearInterval(offlineWait.t);
    // The timer and the browser's "online" can come together, and "online" can come again long after the start:
    // the wait ends once, with the first answer of the relay.
    let over = false;
    const again = async () => {
      if (over) return;
      const me = await meWeb();
      if (me === OFFLINE || over) return;
      over = true;
      clearInterval(offlineWait.t); window.removeEventListener('online', again);
      P.offline = false;
      if (me && me.kind === 'web') return startWeb(me, false);
      cut();
    };
    offlineWait.t = setInterval(again, 15000);
    window.addEventListener('online', again, { once: true });
  }

  // ---- the outbox ----
  const outDb = (mode, fn) => dbStore(OUTDB, mode, fn);
  async function outboxRead() {
    if (!DEV || !DEV.web || SHARED) { P.out = []; return; }
    const all = await outDb('readonly', (o) => o.getAll()).catch(() => []);
    P.out = (all || []).filter((x) => x && x.dev === DEV.id).sort((a, b) => a.at - b.at);
  }
  // A text that could not go out for lack of a connection: kept with its proof (made now) for up to 24 hours.
  // Files need the connection (they are uploaded first), so only words wait.
  async function outboxQueue(req, files) {
    if (!DEV || !DEV.web || SHARED || !DKEY || files.length) return false;
    const body = JSON.stringify(req), bytes = enc(body);
    const proof = await proofFor('POST', '/v1/phone/send', bytes);
    if (!proof) return false;
    const item = { cid: req.client_id, dev: DEV.id, at: Date.now(), t: Number(proof.split('.')[0]), to: req.to, ticket: req.ticket || null, text: req.text || '', body, proof };
    try { await outDb('readwrite', (o) => o.put(item, item.cid)); } catch (_) { return false; }
    await outboxRead();
    return true;
  }
  const isNetErr = (x) => x instanceof TypeError || (typeof navigator.onLine === 'boolean' && !navigator.onLine);
  async function outboxFlush() {
    if (P.flushing || P.offline || !DEV || !DEV.web || SHARED) return;
    await outboxRead();
    if (!P.out.length) return;
    P.flushing = true;
    let sent = 0;
    const gone = [];
    try {
      for (const it of P.out) {
        if (Date.now() / 1000 - it.t > OUTBOX_MAX_S) { gone.push(it); await outDb('readwrite', (o) => o.delete(it.cid)).catch(() => {}); continue; }
        const r = await fetch('/v1/phone/send', { method: 'POST', headers: webHeaders({ 'Content-Type': 'application/json', 'X-Orch-Proof': it.proof, 'X-Orch-Queued': '1' }), body: it.body, credentials: 'same-origin', cache: 'no-store', referrerPolicy: 'no-referrer' }).catch(() => null);
        if (!r || r.status >= 500 || r.status === 429) break; // still no way through: the next try
        if (r.status === 401) throw new Cut();
        if (!r.ok) gone.push(it); else sent += 1;
        await outDb('readwrite', (o) => o.delete(it.cid)).catch(() => {});
      }
    } catch (x) { if (x instanceof Cut) { P.flushing = false; return cut(); } } finally { P.flushing = false; }
    await outboxRead();
    // one line for both: the page shows one line at a time, so "was sent" must not cover a text that was lost
    const lost = !gone.length ? '' : gone.length === 1 ? `A text could not be sent: “${firstLine(gone[0].text).slice(0, 60)}”. Write it again.` : `${gone.length} texts could not be sent. Write them again.`;
    const went = !sent ? '' : sent === 1 ? 'Your waiting text was sent.' : `Your ${sent} waiting texts were sent.`;
    if (lost || went) toast([went, lost].filter(Boolean).join(' '), !!lost);
    if (sent) refresh(); else render();
  }
  window.addEventListener('online', () => { outboxFlush(); });

  // ---- nothing behind: sign-out, a cut, or the shared-computer mark ----
  async function offlineForget() {
    clearInterval(offlineWait.t);
    P.out = []; P.snapAt = 0; P.pushState = ''; P.badge = -1; P.me = null; P.open = null;
    await swGone();
    // the feed and the key stores too: emptied by their own modules, deleted here so not even their names stay
    for (const n of [SNAPDB, OUTDB, PUSHDB, FEEDDB, KEYDB]) { try { indexedDB.deleteDatabase(n); } catch (_) { /* nothing kept */ } }
    try { if (navigator.clearAppBadge) await navigator.clearAppBadge(); } catch (_) { /* no badges here */ }
    lsSet(NOTIFY_NO, null);
  }
