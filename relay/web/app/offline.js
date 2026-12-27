/* offline (ORCH-4142, proposal of ORCH-4137 section 5.2): the installed app. The worker (/app/sw.js), notifications
   with Web Push, the Needs you count on the app icon, a copy of the lists for a start without a connection, and the
   outbox: every text waits here until the relay has it (up to 24 hours), so none is lost to a bad line, and goes out
   once; the words typed but not sent stay here too. A shared computer keeps none of it; sign-out and a cut
   wipe all of it, the notification address on the relay included. */
  const SNAPDB = 'orch.relay.snap', OUTDB = 'orch.relay.outbox', PUSHDB = 'orch.relay.push';
  const NOTIFY_NO = 'orch.app.notify-no';
  const OUTBOX_MAX_S = 24 * 3600;
  const SNAP_V = 1;
  const OFFLINE = { offline: true }; // meWeb: the relay could not be reached (not: signed out)
  const P = { reg: null, me: null, subOn: false, out: [], flushing: false, sent: [], gone: new Set(), offline: false, snapAt: 0, pushState: '', badge: -1, open: null };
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
    draftsLoad(); await outboxRead();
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

  // ---- the outbox: every text goes through it, so a hanging, lost or reloaded send is the same as no connection ----
  // P.out is what waits, oldest first; the browser's store keeps a copy (not on a shared computer, not for an old
  // browser link). A text is signed and proved when it goes out; its client id makes a second try the same text.
  const outDb = (mode, fn) => dbStore(OUTDB, mode, fn);
  const outKept = () => !!(DEV && DEV.web && !SHARED);
  async function outboxRead() {
    if (!outKept()) return;
    const all = await outDb('readonly', (o) => o.getAll()).catch(() => []);
    const more = (all || []).filter((x) => x && x.dev === DEV.id && !P.out.some((y) => y.cid === x.cid));
    P.out = [...P.out, ...more.map((x) => ({ ...x, waits: true }))].sort((a, b) => a.at - b.at);
  }
  // Puts a text into the outbox and starts sending. convo: the chat whose box gets the words back if they are refused.
  const picked = new Map(); // cid -> the files picked for a text, held by this page until the relay has the text
  async function outboxAdd(req, files, convo, staged) {
    const it = { cid: req.client_id, dev: DEV.id, at: Date.now(), to: req.to, ticket: req.ticket || null, text: req.text || '', req, files, convo: convo || null, waits: P.offline };
    if (staged && staged.length) picked.set(it.cid, staged);
    P.out.push(it);
    if (outKept()) await outDb('readwrite', (o) => o.put(it, it.cid)).catch(() => { /* full or private: it waits in this page */ });
    outboxFlush();
    return it.cid;
  }
  function outDrop(it) {
    P.out = P.out.filter((x) => x.cid !== it.cid);
    return outKept() ? outDb('readwrite', (o) => o.delete(it.cid)).catch(() => {}) : null;
  }
  // How the first try of a text ended: 'sent', 'queued' (it waits) or 'refused' (the page has said so).
  const outWait = new Map();
  const outcome = (id) => new Promise((ok) => {
    const it = P.out.find((x) => x.cid === id);
    if (!it) return ok(P.gone.has(id) ? 'refused' : 'sent');
    return it.waits ? ok('queued') : outWait.set(id, ok);
  });
  const outSay = (id, how) => { const ok = outWait.get(id); outWait.delete(id); if (ok) ok(how); };
  // The lines of texts on their way in one chat; one that went out stays as Sent until the relay's list shows it.
  function outLines(to, ticket) {
    const here = (o) => o.to === to && (o.ticket || null) === (ticket || null);
    const there = (o) => D.messages.some((m) => m.client_id === o.cid); // the relay has it, only its answer was lost: its own list shows it
    const line = (o) => ({ k: 'me', at: new Date(Math.min(o.at + SKEW, relayNow())).toISOString(), text: o.text, files: o.req && o.req.attachments, location: o.req && o.req.location });
    return [...P.sent.filter(here).map((o) => ({ ...line(o), id: o.id })), ...P.out.filter((o) => here(o) && !there(o)).map((o) => ({ ...line(o), id: 'out:' + o.cid, queued: true, waits: o.waits }))];
  }
  const isNetErr = (x) => !x.status && (x instanceof TypeError || (typeof navigator.onLine === 'boolean' && !navigator.onLine));
  async function outboxFlush() {
    if (P.flushing || P.offline || !DEV || !P.out.length) return;
    P.flushing = true;
    const dev = DEV, back = [];
    let late = 0, sent = 0;
    try {
      while (P.out.length && DEV === dev) {
        const it = P.out[0];
        let why = Date.now() - it.at > OUTBOX_MAX_S * 1000 ? 'It waited more than a day.' : '';
        if (!why) {
          try {
            const { envelope, ...req } = it.req || JSON.parse(it.body); // body: kept by a page from before ORCH-5839
            const r = await api('POST', '/v1/phone/send', DKEY ? await signedText(req, it.files || [], Math.min(it.at + SKEW, relayNow())) : req);
            if (DEV !== dev) return;
            P.sent = [...P.sent, { ...it, id: (r && r.id) || 'out:' + it.cid }].slice(-50);
            sent += 1; if (it.waits) late += 1;
          } catch (x) {
            if (x instanceof Cut) throw x;
            if (DEV !== dev) return;
            if (isNetErr(x) || x.status >= 500 || x.status === 429 || x.status === 408) { // no way through now: the next try
              for (const o of P.out) { o.waits = true; outSay(o.cid, 'queued'); }
              break;
            }
            why = x.code === 'missing_signature' || x.code === 'key_needed' ? NOKEY_SEND : x.message || 'The relay did not take it.';
          }
        }
        await outDrop(it);
        const held = picked.get(it.cid); picked.delete(it.cid);
        if (why) {
          back.push({ it, why, held }); P.gone.add(it.cid);
          if (it.convo) draftBack(it.convo, it.text);
          // back to be sent again, so they go up again too
          if (it.convo && held) V.files[it.convo] = [...held.map(({ blob, ...s }) => s), ...(V.files[it.convo] || [])];
        }
        outSay(it.cid, why ? 'refused' : 'sent');
      }
    } catch (x) { if (x instanceof Cut) { P.flushing = false; return cut(); } throw x; } finally { P.flushing = false; }
    // one line for both: the page shows one at a time, so "was sent" never covers a text that came back
    const said = [];
    if (late) said.push(late === 1 ? 'Your waiting text was sent.' : `Your ${late} waiting texts were sent.`);
    if (back.length === 1) {
      const { it, why, held } = back[0];
      const lost = !held && it.req && it.req.attachments; // a page loaded again no longer holds the files
      said.push(`${it.text ? `A text could not be sent: “${firstLine(it.text).slice(0, 60)}”.` : 'A file could not be sent.'} ${why}${it.convo && (it.text || held) ? ' It is back in its message box.' : ''}${lost ? ' Pick the file again.' : ''}`);
    }
    else if (back.length) said.push(`${back.length} texts could not be sent. ${back[0].why} They are back in their message boxes.`);
    if (said.length) toast(said.join(' '), !!back.length);
    if (sent) refresh(); else render();
  }

  // ---- what I answered to a result (ORCH-6358): the workspace sends neither an Accept nor a change request back as a chat
  // line, and an answered review question leaves the list. So this browser keeps its own (not on a shared computer), as
  // the phone app does (ReviewRules.swift trace), and the ticket chat shows them. ----
  const REVIEWED = 'orch.app.reviewed', REVIEWED_MAX = 200;
  let reviewed = {}; // question id -> {ws, ticket, at, text}; text null = accepted
  function reviewedLoad() {
    let k = null; try { k = outKept() ? JSON.parse(lsGet(REVIEWED) || 'null') : null; } catch (_) { /* unreadable: none */ }
    if (k && k.dev === DEV.id && k.answers) reviewed = { ...k.answers, ...reviewed };
  }
  function reviewedPut(q, body) {
    reviewedLoad(); // another tab of this browser may have answered meanwhile
    const m = q.message, said = R.reviewSaid(qbOf(q), body);
    if (!m.ticket || said === undefined) return;
    const now = Date.now(), asked = Date.parse(m.created_at) || 0; // never above the result it answers
    reviewed[m.id] = { ws: m.from, ticket: m.ticket, at: new Date(Math.max(now, asked)).toISOString(), text: said };
    const old = Object.keys(reviewed).sort((a, b) => Date.parse(reviewed[b].at) - Date.parse(reviewed[a].at)).slice(REVIEWED_MAX);
    for (const id of old) delete reviewed[id];
    if (outKept()) lsSet(REVIEWED, JSON.stringify({ dev: DEV.id, answers: reviewed }));
  }
  // The lines of one ticket's chat: these, and the answers to results of the feed (`told`, cards-v2.js reviewTold). The same
  // words that stand there already, within ten minutes, are not said twice.
  function reviewedLines(t, chat) {
    const own = Object.entries(reviewed).filter(([, a]) => a.ws === t.ws && a.ticket === t.ticket);
    return own.concat(chat.filter((c) => c.told).map((c) => [c.told.id, c.told]))
      .filter(([, a]) => a.text == null || !chat.some((c) => c.k === 'me' && c.text === a.text && Math.abs(Date.parse(c.at) - Date.parse(a.at)) < 600000))
      .map(([id, a]) => (a.text == null ? { k: 'sys', accepted: true, id: 'r_' + id, at: a.at, text: 'You accepted this · ' + clockOf(a.at) } : { k: 'me', id: 'r_' + id, at: a.at, text: a.text }));
  }
  const clockOf = (iso) => new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

  // ---- words typed but not sent: one draft per chat, kept in this browser (not on a shared computer) ----
  const DRAFTS = 'orch.app.drafts';
  const DBOX = '[data-composer] [name=text]', NBOX = '#new-text';
  let drafts = {}; // chat (V.kind:V.id) -> {text, mentions}
  function draftsLoad() {
    let k = null; try { k = outKept() ? JSON.parse(lsGet(DRAFTS) || 'null') : null; } catch (_) { /* unreadable: none */ }
    if (k && k.dev === DEV.id && k.chats) drafts = { ...k.chats, ...drafts };
    reviewedLoad();
  }
  function draftsSave() { if (outKept()) lsSet(DRAFTS, Object.keys(drafts).length ? JSON.stringify({ dev: DEV.id, chats: drafts }) : null); }
  function draftsForget() { reviewed = {}; lsSet(REVIEWED, null); picked.clear(); drafts = {}; V.files = {}; V.up = {}; P.sent = []; P.gone.clear(); outWait.clear(); lsSet(DRAFTS, null); }
  function draftPut(convo, text) {
    const d = drafts[convo], mentions = (d && d.mentions) || [];
    if (text || mentions.length) drafts[convo] = { text, mentions }; else delete drafts[convo];
    draftsSave();
  }
  const draftBox = () => $(V.kind === 'new' ? NBOX : DBOX);
  function draftKeep() { const b = draftBox(); if (b && V.shown === V.kind + ':' + V.id) draftPut(V.shown, b.value); }
  function draftShow() { const b = draftBox(), d = drafts[V.kind + ':' + V.id]; if (b && d && !b.value) b.value = d.text; }
  // A text that came back, or words spoken into a chat that is no longer open: in front of what is typed there.
  function draftBack(convo, text) {
    if (!text) return;
    const b = V.shown === convo ? draftBox() : null, now = b ? b.value : (drafts[convo] || {}).text;
    draftPut(convo, text + (now ? '\n' + now : ''));
    if (b) { b.value = drafts[convo].text; growBox(); }
  }
  function draftSent(convo, text) { const d = drafts[convo]; if (d && d.text.trim() === text) { delete drafts[convo]; draftsSave(); } }
  const upWords = (n) => (n.pictures === n.all ? (n.all === 1 ? 'Your picture is going up…' : `Your ${n.all} pictures are going up…`) : n.all === 1 ? 'Your file is going up…' : `Your ${n.all} files are going up…`);
  window.addEventListener('online', () => { outboxFlush(); });

  // ---- nothing behind: sign-out, a cut, or the shared-computer mark ----
  async function offlineForget() {
    clearInterval(offlineWait.t); lsSet(DRAFTS, null); lsSet(REVIEWED, null);
    P.out = []; P.snapAt = 0; P.pushState = ''; P.badge = -1; P.me = null; P.open = null;
    await swGone();
    // the feed and the key stores too: emptied by their own modules, deleted here so not even their names stay
    for (const n of [SNAPDB, OUTDB, PUSHDB, FEEDDB, KEYDB]) { try { indexedDB.deleteDatabase(n); } catch (_) { /* nothing kept */ } }
    try { if (navigator.clearAppBadge) await navigator.clearAppBadge(); } catch (_) { /* no badges here */ }
    lsSet(NOTIFY_NO, null);
  }
