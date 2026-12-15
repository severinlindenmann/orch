/* The relay's web app (ORCH-1197, sign-in since ORCH-4140). A person signs in with their relay account at /app: the
   relay's own sign-in pages, then back to /app/signin/back, whose script finishes the sign-in with a same-origin POST
   (the code, the state and the PKCE verifier kept in this tab). The relay then sets an HttpOnly session cookie this
   script never sees; every call sends `X-Orch-App: 1`, and every write carries a proof made with this browser's own
   Ed25519 key (never extractable, kept in IndexedDB; in memory only on a shared computer). Always, a command
   approval and Merge ask for a fresh authenticator code. An old browser link (a device token in localStorage) keeps
   working until the relay cuts it and says when that is. Every text from a server is put on the page escaped (esc)
   or as textContent; nothing is ever inserted as HTML from a server. */
(function () {
  'use strict';
  const KEY = 'orch.relay.device';
  const POLL_MS = 10000;
  const FRESH_MS = 5 * 60 * 1000; // a workspace counts as reachable while last_seen is at most 5 minutes old
  const COLORS = ['var(--brand)', 'var(--chart-4)', 'var(--chart-2)', 'var(--chart-3)', 'var(--chart-5)', 'var(--info)'];
  const STATUS = { needs: 'Needs you', working: 'Working', review: 'Ready to check', done: 'Done' };
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const ic = (n, s) => (typeof window.icon === 'function' ? window.icon(n, s) : '');
  // The relay dedupes retries on (device, client_id); a client_id is a UUID (message.schema.json).
  const cid = () => {
    if (crypto.randomUUID) return crypto.randomUUID();
    const b = crypto.getRandomValues(new Uint8Array(16)); b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
    const x = [...b].map((v) => v.toString(16).padStart(2, '0')).join('');
    return `${x.slice(0, 8)}-${x.slice(8, 12)}-${x.slice(12, 16)}-${x.slice(16, 20)}-${x.slice(20)}`;
  };

  // ---- the device (kept in this browser only) ----
  function loadDev() { try { const d = JSON.parse(localStorage.getItem(KEY) || 'null'); return d && d.id && d.token ? d : null; } catch (_) { return null; } }
  function saveDev(d) { try { localStorage.setItem(KEY, JSON.stringify(d)); } catch (_) { /* private window: signed in for this tab only */ } }
  function dropDev() { try { localStorage.removeItem(KEY); } catch (_) { /* nothing kept */ } }
  let DEV = loadDev(); // an old browser link: {id, token}; a web-app browser: {id, name, web: true}
  let SHARED = false, MEMKEY = null; // a shared computer keeps nothing on disk: the key lives in this page only
  const webHeaders = (h = {}) => ({ ...h, 'X-Orch-App': '1' });

  class Cut extends Error {}
  async function api(method, path, body, raw, again) {
    const web = !!DEV.web;
    const h = web ? webHeaders() : { 'X-Orch-Phone': DEV.id, Authorization: 'Bearer ' + DEV.token };
    let b;
    if (raw) { b = raw; h['Content-Type'] = raw.type || 'application/octet-stream'; } else if (body !== undefined) { b = JSON.stringify(body); h['Content-Type'] = 'application/json'; }
    // a web-app write carries the proof of this browser's key over method, path, body and time (ORCH-4140)
    if (web && method !== 'GET' && method !== 'HEAD' && path.startsWith('/v1/')) {
      const bytes = b === undefined ? new Uint8Array(0) : raw ? new Uint8Array(await raw.arrayBuffer()) : enc(b);
      if (raw) b = bytes;
      const pr = await proofFor(method, path, bytes);
      if (pr) h['X-Orch-Proof'] = pr;
    }
    const r = await fetch(path, { method, headers: h, body: b, credentials: web ? 'same-origin' : 'omit', cache: 'no-store', referrerPolicy: 'no-referrer' });
    if (r.status === 401) throw new Cut();
    if (!r.ok) {
      let e = {}; try { e = await r.json(); } catch (_) { /* no body */ }
      const words = (e.error && e.error.message) || (typeof e.message === 'string' && e.message) || 'Something went wrong. Try again.';
      const err = new Error(words); err.status = r.status; err.code = typeof e.error === 'string' ? e.error : ''; err.body = e;
      if (web && err.code === 'step_up_needed' && !again && await stepUp()) return api(method, path, body, raw, true);
      throw err;
    }
    return r.status === 204 ? null : r.json();
  }

  // ---- this browser's own key (message-standard.md §12.5, D4) ----
  // Made with WebCrypto at pairing, never extractable, kept in this browser's IndexedDB under the device id. The
  // public half goes with the pairing; every answer, decision and read mark is signed with it. A browser without
  // Ed25519 pairs without a key: it reads everything but answers nothing on the new cards.
  const KEYDB = 'orch.relay.keys';
  const enc = (s) => new TextEncoder().encode(s);
  const cat = (...parts) => { const n = parts.reduce((a, p) => a + p.length, 0), out = new Uint8Array(n); let i = 0; for (const p of parts) { out.set(p, i); i += p.length; } return out; };
  const hex = (b) => Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('');
  function b64u(buf) {
    const b = new Uint8Array(buf); let s = '';
    for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000));
    return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }
  function idb(name) {
    return new Promise((ok, no) => {
      const r = indexedDB.open(name, 1);
      r.onupgradeneeded = () => r.result.createObjectStore('k');
      r.onsuccess = () => ok(r.result); r.onerror = () => no(r.error);
    });
  }
  async function dbStore(name, mode, fn) {
    const db = await idb(name);
    try {
      return await new Promise((ok, no) => {
        const tx = db.transaction('k', mode), q = fn(tx.objectStore('k'));
        tx.oncomplete = () => ok(q ? q.result : undefined); tx.onerror = () => no(tx.error); tx.onabort = () => no(tx.error);
      });
    } finally { db.close(); }
  }
  const keyStore = (mode, fn) => dbStore(KEYDB, mode, fn);
  const keyGet = (id) => keyStore('readonly', (s) => s.get(id)).catch(() => null);
  const keyPut = (id, k) => keyStore('readwrite', (s) => s.put({ priv: k.priv, pub: k.pub, kid: k.kid }, id));
  const keysDrop = () => keyStore('readwrite', (s) => { s.clear(); }).catch(() => {});
  async function makeKey() {
    try {
      const kp = await crypto.subtle.generateKey({ name: 'Ed25519' }, false, ['sign', 'verify']);
      const raw = new Uint8Array(await crypto.subtle.exportKey('raw', kp.publicKey));
      const h = new Uint8Array(await crypto.subtle.digest('SHA-256', cat(enc('ed25519'), raw)));
      return { priv: kp.privateKey, pub: b64u(raw), kid: hex(h.subarray(0, 8)) }; // key_id as msgsig.md
    } catch (_) { return null; }
  }
  let DKEY = null; // this device's key, read from IndexedDB at start; null = this browser only reads the new cards
  const sha256hex = async (bytes) => hex(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)));
  async function proofFor(method, path, bytes) {
    if (!DKEY) return null;
    const t = Math.floor(Date.now() / 1000);
    const text = `orch-web-proof-v1\n${method}\n${path}\n${await sha256hex(bytes)}\n${t}`;
    return t + '.' + b64u(await crypto.subtle.sign({ name: 'Ed25519' }, DKEY.priv, enc(text)));
  }
  // The web app's key: kept from before, else made now and registered (proof of possession). A browser that lost
  // its key (cleared site data) registers a new one after a fresh code; without Ed25519 it only reads.
  async function ensureKey(me) {
    let k = SHARED ? MEMKEY : await keyGet(DEV.id);
    if (k && me.has_key) return k;
    if (!k) k = await makeKey();
    if (!k) return null;
    const t = Math.floor(Date.now() / 1000);
    const proof = b64u(await crypto.subtle.sign({ name: 'Ed25519' }, k.priv, enc(`orch-web-key-v1\n${DEV.id}\n${k.pub}\n${t}`)));
    try { await api('POST', '/app/key', { public_key: k.pub, t, proof }); } catch (x) { if (x instanceof Cut) throw x; return null; }
    if (SHARED) MEMKEY = k; else await keyPut(DEV.id, k).catch(() => { MEMKEY = k; });
    return k;
  }
  // The msgsig.md envelope, purpose msg: the signed bytes are the orch.msg/2 message itself, without `envelope`.
  async function signedBody(m) {
    const bytes = enc(JSON.stringify(m));
    const sig = await crypto.subtle.sign({ name: 'Ed25519' }, DKEY.priv, cat(enc('orch-sig-v1'), [0], enc('msg'), [0], bytes));
    return { ...m, envelope: { sig_v: 1, key_id: DKEY.kid, signed: b64u(bytes), sig: b64u(sig) } };
  }
  // A text to /v1/phone/send signed like the phone's (msgsig.md, v1 `msg`, ORCH-3623): the signed body is the body the
  // relay builds from the request (client_id, text, attachments), every file listed with its size and hash.
  async function signedText(req, files) {
    const body = {}; for (const k of ['client_id', 'text', 'attachments']) if (req[k] !== undefined) body[k] = req[k];
    const m = { v: 1, id: rid('m_', 16), from: DEV.id, to: req.to, type: 'text', created_ms: Date.now(), origin: 'person', body };
    if (req.ticket) m.ticket = req.ticket;
    if (files.length) m.files = files;
    const env = (await signedBody(m)).envelope;
    return { ...req, envelope: env };
  }

  // ---- data ----
  const D = { ws: [], tickets: [], questions: [], messages: [], thread: [], loaded: false };
  const V = { id: null, shown: null, filter: 'all', answered: {}, answeredQ: {}, answerIds: {}, staged: null, sending: false, sendId: null, gen: 0 };

  function reachable(w) { return !!(w && w.last_seen && Date.now() - Date.parse(w.last_seen) <= FRESH_MS); }
  function wsById(id) { return D.ws.find((w) => w.id === id); }
  function tById(id) { return D.tickets.find((t) => t.id === id); }
  // Questions with no ticket in the list (a ticket proposal, or a ticket older than the newest 100) go to the
  // workspace's own conversation, so every open question can be answered.
  function looseQs(wsId) { return D.questions.filter((q) => q.message.from === wsId && !D.tickets.some((t) => t.ws === wsId && t.ticket === q.message.ticket)); }
  function qOpen(t) { return D.questions.filter((q) => q.message.from === t.ws && q.message.ticket === t.ticket && !V.answered[q.message.id]); }
  function status(t) {
    if (qOpen(t).length || v2Open(t.ws, t.ticket).length) return 'needs';
    const s = t.view && t.view.status;
    if (s === 'review') return 'review';
    if (s === 'done' || s === 'dropped') return 'done';
    return 'working';
  }
  function when(iso) {
    if (!iso) return '';
    const d = new Date(iso), now = new Date();
    const hm = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    if (d.toDateString() === now.toDateString()) return hm;
    const y = new Date(now); y.setDate(now.getDate() - 1);
    if (d.toDateString() === y.toDateString()) return 'Yesterday';
    if (now - d < 6 * 864e5) return d.toLocaleDateString([], { weekday: 'short' });
    return d.toLocaleDateString([], { day: 'numeric', month: 'short' });
  }

  async function loadAll() {
    const [ws, up, qs, ms] = await Promise.all([
      api('GET', '/v1/phone/workspaces'),
      api('GET', '/v1/phone/updates?limit=100'),
      api('GET', '/v1/phone/questions'),
      api('GET', '/v1/phone/messages?limit=200'),
    ]);
    D.ws = (Array.isArray(ws) ? ws : ws.items || []).map((w, i) => ({ ...w, c: COLORS[i % COLORS.length] }));
    D.tickets = (up.items || []).map((u) => ({
      id: u.workspace + '/' + u.ticket, ws: u.workspace, ticket: u.ticket, key: u.key || '',
      title: (u.ticket_view && u.ticket_view.title) || u.title || u.key || 'Ticket', view: u.ticket_view || null, at: u.at, last: u.text || '',
    }));
    D.questions = Array.isArray(qs) ? qs : qs.items || [];
    D.messages = Array.isArray(ms) ? ms : ms.items || [];
    D.loaded = true;
    mergeV2Tickets();
  }
  async function loadThread() {
    const t = tById(V.id), gen = V.gen;
    if (!t) { D.thread = []; return; }
    const r = await api('GET', '/v1/phone/updates?workspace=' + encodeURIComponent(t.ws) + '&ticket=' + encodeURIComponent(t.ticket) + '&limit=100');
    // Another conversation was opened while this one loaded: drop the answer, never show it under the wrong title.
    if (gen === V.gen) D.thread = r.items || [];
  }

  // ---- the one feed (message-standard.md §12, ORCH-2832) ----
  // /v1/feed, then the live stream /v1/feed/live (resumed with Last-Event-ID). Request and command cards, every
  // state of them as the relay keeps it, read marks. Nothing lives only in this tab: a card's label comes from the
  // state items in the feed. It runs next to the old /v1/phone/* view until the cut-over (ORCH-2836).
  const F = { epoch: 0, rows: [], ids: new Set(), cursor: null, states: new Map(), marks: new Map(), tview: new Map(), conn: 'off', retryAt: 0, tries: 0, ctl: null, timer: null, dog: null, gen: 0, busy: {}, pend: {}, sentMark: {}, marking: {}, moreOpen: null };
  const RANK = { open: 0, read: 1, answered: 2, allowed: 2, refused: 2, expired: 2, taken_back: 2, started: 3, finished: 4, failed: 4 };
  const SETTLED = new Set(['answered', 'allowed', 'refused', 'expired', 'taken_back']);
  const isWs = (a) => /^ws_/.test(a || ''), isDev = (a) => /^ph_/.test(a || '');
  // The workspace an item belongs to: the other side of a device write, a command's target, else its sender.
  const wsOfItem = (m) => (isDev(m.from) || m.kind === 'command' ? m.to : m.from);
  // a ticket another workspace owns (a command's sender's own ticket) never shows under this item's workspace
  const tidOf = (m) => (m.ticket && m.ticket.id && (!m.ticket.owner || m.ticket.owner === wsOfItem(m)) ? m.ticket.id : null);

  function feedTake(it) {
    const m = it && it.message;
    if (!m || typeof m !== 'object' || m.schema !== 'orch.msg/2' || typeof m.id !== 'string') return;
    if (it.cursor) F.cursor = it.cursor;
    if (F.ids.has(m.id)) return;
    F.ids.add(m.id);
    m.workspace_name = it.workspace_name;
    if (typeof it.from_name === 'string' && it.from_name) m.from_name = it.from_name; // who sent it (ORCH-2854)
    const s = m.state || {};
    if (m.kind === 'state' && m.subtype === 'item' && s.of) {
      if (!F.states.has(s.of)) F.states.set(s.of, []);
      F.states.get(s.of).push(m);
      return;
    }
    if (m.kind === 'state' && m.subtype === 'read' && m.chat && Number.isInteger(s.read_up_to)) {
      // one mark per reader (§12.6): a workspace's dashboard, or a device's person; the highest wins
      const who = isWs(m.from) ? m.from + '/' + s.reader : String(s.reader || '');
      const where = isWs(m.from) ? 'workspace' : (m.via && m.via.by) || 'phone';
      if (!F.marks.has(m.chat)) F.marks.set(m.chat, new Map());
      const per = F.marks.get(m.chat), old = per.get(who);
      if (!old || s.read_up_to > old.upto) per.set(who, { upto: s.read_up_to, where, mine: s.reader === 'human:' + (DEV && DEV.id), at: s.at });
      return;
    }
    if (m.kind === 'state' && m.subtype === 'ticket' && tidOf(m) && s.ticket_view) {
      const k = wsOfItem(m) + '/' + tidOf(m), old = F.tview.get(k);
      if (!old || (s.rev || 0) >= old.rev) F.tview.set(k, { rev: s.rev || 0, view: { ...(s.light && old ? old.view : {}), ...s.ticket_view }, at: s.at });
      return;
    }
    if (m.kind === 'state') return; // grants are the workspace's; not shown here
    F.rows.push(m);
  }

  // §12.4: events in rev order, the owner's after the relay's at the same rev. The relay only moves a value forward
  // and never over a settled one; the owner moves forward, confirms or overrides a settled value, never back.
  function itemState(id) {
    const evs = (F.states.get(id) || []).slice().sort((a, b) => (a.state.rev || 0) - (b.state.rev || 0) || (a.relay ? 0 : 1) - (b.relay ? 0 : 1));
    let cur = { value: 'open', rev: 0, relay: false };
    for (const m of evs) {
      const s = m.state, v = s.value;
      if (!(v in RANK)) continue;
      if (m.relay) { if (RANK[cur.value] >= 2 || RANK[v] <= RANK[cur.value]) continue; }
      else if (RANK[v] < RANK[cur.value] || (RANK[v] === RANK[cur.value] && !SETTLED.has(v) && v !== cur.value)) continue;
      cur = { value: v, rev: s.rev || cur.rev, where: s.where, by: s.by, at: s.at, reason: s.reason, relay: !!m.relay };
    }
    return cur;
  }
  const PLACE = { workspace: 'in the workspace', phone: 'on the phone', browser: 'in the browser', other_workspace: 'in another workspace', orch: 'by orch' };
  function stateLabel(st) {
    const place = st.by && DEV && st.by === 'human:' + DEV.id ? 'from this browser' : PLACE[st.where] || '';
    const w = { answered: 'Answered ' + place, allowed: 'Allowed ' + place, refused: 'Not allowed ' + place, expired: 'No longer needed', taken_back: 'No longer needed', started: 'Started', finished: 'Finished', failed: 'Failed' }[st.value] || '';
    return w.trim() + (st.relay ? ' · from the relay' : ''); // "from the relay" until the owner confirms (§12.4)
  }
  const isCard = (m) => m.kind === 'request' || m.kind === 'command';
  function mayAct(m) {
    if (m.kind === 'command') return true; // a command to a workspace on this browser's list: its person decides (D4)
    const who = (m.request && m.request.respondents) || [];
    return who.includes('human:owner') || who.includes('human:' + DEV.id);
  }
  const cardOpen = (m) => RANK[itemState(m.id).value] < 2 && mayAct(m) && !(m[m.kind] && m[m.kind].expires_at && Date.parse(m[m.kind].expires_at) <= Date.now());
  // The items of one conversation: a ticket of a workspace, or the workspace's own chat (no ticket).
  const v2Of = (ws, tid) => F.rows.filter((m) => wsOfItem(m) === ws && tidOf(m) === (tid || null));
  const v2Open = (ws, tid) => v2Of(ws, tid).filter((m) => isCard(m) && cardOpen(m));
  // §12.6 view rule: "read" for the person = the highest mark of any of the person's devices and dashboard.
  function personMark(chat) { let n = 0; for (const x of (F.marks.get(chat) || new Map()).values()) n = Math.max(n, x.upto); return n; }
  // While the feed is still read from the start the read marks are not all in yet: no count until they are.
  const unreadOf = (ws, tid) => F.filling && !F.kept ? 0 : v2Of(ws, tid).filter((m) => !isDev(m.from) && Number.isInteger(m.seq) && m.chat && m.seq > personMark(m.chat)).length;
  // Tickets that so far reach this browser only as orch.msg/2 items join the list next to the old ones.
  function mergeV2Tickets() {
    for (const m of F.rows) {
      const tid = tidOf(m), ws = wsOfItem(m);
      if (!tid || !wsById(ws)) continue;
      const id = ws + '/' + tid, tv = F.tview.get(id), view = tv ? tv.view : null;
      let t = tById(id);
      if (!t) { t = { id, ws, ticket: tid, key: m.ticket.key || '', title: (view && view.title) || m.ticket.key || 'Ticket', view, at: m.created_at, last: m.summary || '', v2: true }; D.tickets.push(t); }
      else if (t.v2) { if (view) { t.view = view; t.title = view.title || t.title; } if (!isDev(m.from) && m.summary && Date.parse(m.created_at) >= Date.parse(t.at || 0)) { t.at = m.created_at; t.last = isCard(m) && RANK[itemState(m.id).value] >= 2 ? stateLabel(itemState(m.id)) : m.summary; } }
    }
    D.tickets.sort((a, b) => Date.parse(b.at || 0) - Date.parse(a.at || 0));
  }

  // ---- render ----
  const wsb = (w, size = 's32') => `<span class="wsb ${size}" data-c="${esc(w.c)}" aria-hidden="true"><b>${esc((w.name || '?').trim().charAt(0).toUpperCase())}</b></span>`;
  const reachDot = (w) => `<span class="dot ${reachable(w) ? 'ok' : 'idle'}" aria-hidden="true"></span>`;
  const badge = (st) => `<span class="badge ${st === 'review' ? 'needs' : st}">${STATUS[st]}</span>`;

  function questionCard(q, where) {
    const m = q.message, b = m.body || {}, qb = b.question || b;
    const t = D.tickets.find((x) => x.ws === m.from && x.ticket === m.ticket);
    const picked = V.answered[m.id];
    if (picked) {
      const waits = !reachable(wsById(m.from));
      return `<section class="qcard" data-phase="${waits ? 'pending' : 'sent'}"><h3>${esc(qb.title || qb.text)}</h3>
        <p class="qstatus ${waits ? 'notsent' : 'sent'}" role="status">${waits ? 'Your answer waits and is sent when the workspace is reachable again: ' : 'Answered from this browser: '}${esc(picked)}</p></section>`;
    }
    const opts = Array.isArray(qb.options) ? qb.options : [];
    const label = { accept: 'Accept', changes: 'Ask for changes', make: 'Make ticket', not_now: 'Not now' };
    const head = where === 'list' ? `<span class="badge needs">Needs you</span> ${esc(q.workspace_name || '')}${t ? ' · ' + esc(t.key) : ''}` : 'Question';
    return `<section class="qcard" aria-label="Question"><p class="qmeta meta">${head}</p>
      ${qb.title && qb.title !== qb.text ? `<h3>${esc(qb.title)}</h3><p class="muted">${esc(qb.text)}</p>` : `<h3>${esc(qb.text)}</h3>`}
      <div class="qoptions x-qoptions">${opts.map((o) => `<button type="button" class="btn qoption${o === qb.recommended ? ' suggested' : ''}" data-answer="${esc(o)}" data-q="${esc(m.id)}"><span>${esc(label[o] || o)}</span>${o === qb.recommended ? '<span class="suggested-label">Suggested</span>' : ''}</button>`).join('')}</div></section>`;
  }

  // ---- cards of the new format (message-standard.md §5.3, §9: filled primary, No always there, Always behind More…) ----
  const NOKEY = 'This browser can only read here. To answer, use a newer browser and sign in again.';
  const NOKEY_SEND = 'This browser cannot send here. To send, use a newer browser and sign in again.';
  function settledLine(m) {
    const st = itemState(m.id);
    if (RANK[st.value] < 2) return '';
    const ok = st.value === 'answered' || st.value === 'allowed' || st.value === 'started' || st.value === 'finished';
    const picked = chosen(m, st);
    return `${picked ? `<p class="x-chosen" data-chosen>${ic('check', 14)} ${esc(picked)}</p>` : ''}<p class="qstatus ${ok ? 'sent' : 'undone'}" role="status" data-settled="${esc(st.value)}">${esc(stateLabel(st))}</p>${st.reason ? `<p class="meta">${esc(st.reason)}</p>` : ''}`;
  }
  // The answer or decision that settled the item, in the words the person picked (a device write in the feed).
  function chosen(m, st) {
    const sub = m.kind === 'command' ? 'decision' : 'answer';
    const w = F.rows.find((r) => r.subtype === sub && r.reply_to === m.id && (!st.by || st.by === 'human:' + r.from || (r.via && r.via.person === st.by)));
    if (!w) return '';
    if (sub === 'answer') return (w.answer && (w.answer.label || w.answer.text)) || '';
    const d = w.decision || {}, sc = (d.grant && d.grant.scope) || {};
    if (d.choice === 'allow_once') return 'Allow once';
    if (d.choice === 'always') return sc.of === 'workspace' ? 'Always, anywhere in this workspace' : sc.of === 'ticket' ? 'Always, on this ticket' : 'Always, in this chat';
    return d.choice === 'no' ? 'No' : '';
  }
  const detailsFold = (m) => (m.details ? `<details class="x-details"><summary class="meta">Details</summary><p class="x-pre">${esc(m.details)}</p></details>` : '');
  function cardFoot(m, open) {
    if (!open) return '';
    if (F.busy[m.id]) return `<p class="qstatus pending" role="status"><span class="spinner x-spin" aria-hidden="true"></span> Sending…</p>`;
    return DKEY ? '' : `<p class="meta">${esc(NOKEY)}</p>`;
  }
  function requestCard(m) {
    const st = itemState(m.id), open = RANK[st.value] < 2 && cardOpen(m), rq = m.request || {}, dis = F.busy[m.id] || !DKEY ? ' disabled' : '';
    const opts = Array.isArray(rq.options) ? rq.options : [];
    const buttons = open ? `<div class="qoptions x-qoptions">${opts.map((o) => `<button type="button" class="btn qoption${o.recommended ? ' suggested' : ''}" data-v2-answer="${esc(o.id)}" data-item="${esc(m.id)}"${dis}><span>${esc(o.label)}</span>${o.recommended ? '<span class="suggested-label">Suggested</span>' : ''}</button>`).join('')}</div>` : '';
    const waits = RANK[st.value] < 2 && !mayAct(m) ? '<p class="meta">Someone else answers this.</p>' : '';
    return `<section class="qcard" aria-label="Question" data-item="${esc(m.id)}"${open ? '' : ' data-phase="sent"'}><p class="qmeta meta">${open ? '<span class="badge needs">Needs you</span> ' : ''}Question</p><h3>${esc(m.summary)}</h3>${detailsFold(m)}${buttons}${cardFoot(m, open)}${waits}${settledLine(m)}</section>`;
  }
  const DOES = { start_ticket: 'start a ticket here', make_ticket: 'make a ticket here', open_chat: 'open a chat with you' };
  const DOING = { start_ticket: 'start tickets', make_ticket: 'make tickets', open_chat: 'open chats' };
  function senderName(m) {
    if (isDev(m.from)) return m.via && m.via.by === 'browser' ? 'A browser of yours' : 'Your phone';
    const w = wsById(m.from);
    // the relay names the sender even when it is not on this browser's list; an older relay does not
    return w ? w.name : m.from_name || 'Another workspace';
  }
  function commandCard(m) {
    const st = itemState(m.id), open = RANK[st.value] < 2 && cardOpen(m), c = m.command || {}, who = senderName(m);
    const target = (wsById(c.target) || {}).name || m.workspace_name || 'this workspace';
    const dis = F.busy[m.id] || !DKEY ? ' disabled' : '';
    const tkt = c.ticket && c.ticket.key ? c.ticket.key : 'a new ticket';
    // Always states its scope before the tap (§5.5): this chat by default; this ticket or the whole workspace under More…
    const scopes = [['chat', `Always let ${who} ${DOING[m.subtype] || 'do this'} in this chat`]];
    if (c.ticket && c.ticket.id && c.ticket.owner === c.target) scopes.push(['ticket', `Always let ${who} ${DOING[m.subtype] || 'do this'} on ${c.ticket.key || 'this ticket'}`]);
    scopes.push(['workspace', `Always let ${who} ${DOING[m.subtype] || 'do this'} anywhere in ${target}`]);
    const buttons = open ? `<div class="x-decide"><button type="button" class="btn primary" data-v2-decide="allow_once" data-item="${esc(m.id)}"${dis}>Allow once</button><button type="button" class="btn" data-v2-decide="no" data-item="${esc(m.id)}"${dis}>No</button>
      <details class="x-more" data-more="${esc(m.id)}"${F.moreOpen === m.id ? ' open' : ''}><summary class="btn ghost"${dis ? ' aria-disabled="true"' : ''}>More…</summary><div class="x-more-pop">${scopes.map(([k, w]) => `<button type="button" class="btn" data-v2-decide="always" data-scope="${k}" data-item="${esc(m.id)}"${dis}>${esc(w)}</button>`).join('')}</div></details></div>` : '';
    return `<section class="qcard" aria-label="Command" data-item="${esc(m.id)}"${open ? '' : ' data-phase="sent"'}><p class="qmeta meta">${open ? '<span class="badge needs">Needs you</span> ' : ''}${esc(who)} wants to ${esc(DOES[m.subtype] || 'do something here')}</p>
      <h3>${esc(c.title || m.summary)}</h3><p class="meta">In ${esc(target)} · ${esc(tkt)}</p>${c.task ? `<p class="x-pre x-task">${esc(c.task)}</p>` : ''}${detailsFold(m)}${buttons}${cardFoot(m, open)}${settledLine(m)}</section>`;
  }
  // "Read on the phone" under the last line another reader of this person saw (§12.6: shows the others' marks).
  function othersRead(chat) {
    let best = null;
    for (const x of (F.marks.get(chat) || new Map()).values()) if (!x.mine && (!best || x.upto > best.upto)) best = x;
    return best;
  }

  function threadItems() {
    const t = tById(V.id);
    const out = [];
    if (t) {
      for (const u of D.thread) out.push({ k: 'helper', at: u.at, text: u.text, kind: u.kind, id: u.id });
      for (const it of D.messages) { const m = it.message; if (m.from === DEV.id && m.to === t.ws && m.ticket === t.ticket) out.push({ k: 'me', at: m.created_at, text: (m.body && m.body.text) || '', files: m.body && m.body.attachments, delivered: it.delivered_at, id: m.id }); }
    } else {
      for (const it of D.messages) {
        const m = it.message;
        if (m.ticket) continue;
        if (m.from === DEV.id && m.to === V.id) out.push({ k: 'me', at: m.created_at, text: (m.body && m.body.text) || '', files: m.body && m.body.attachments, delivered: it.delivered_at, id: m.id });
        else if (m.from === V.id) out.push({ k: 'helper', at: m.created_at, text: (m.body && m.body.text) || '', id: m.id });
      }
    }
    const ws = t ? t.ws : wsById(V.id) ? V.id : null;
    if (ws) for (const m of v2Of(ws, t ? t.ticket : null)) {
      if (m.kind === 'message' && ['answer', 'decision', 'receipt'].includes(m.subtype)) continue; // shown as the card's label
      out.push({ k: 'v2', at: m.created_at, id: m.id, m });
    }
    const seen = new Set();
    return out.filter((x) => (seen.has(x.id) ? false : seen.add(x.id))).sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  }
  const fileChip = (f) => `<span class="file-chip"><span class="file-type">${esc(((f.name || '').split('.').pop() || 'file').slice(0, 4).toUpperCase())}</span><span><strong>${esc(f.name)}</strong><br><span class="meta">${esc(Math.max(1, Math.round((f.size || 0) / 1024)))} KB</span></span></span>`;

  function threadHtml() {
    const w = wsById(V.id) || wsById((tById(V.id) || {}).ws);
    let h = '';
    if (w && !reachable(w)) h += `<div class="banner attn x-banner" role="status"><div class="grow"><strong>${esc(w.name)} is not reachable right now</strong><p>The computer it runs on may be asleep. Your messages wait here and are sent when it is back.</p></div></div>`;
    const items = threadItems();
    if (!items.length) h += `<div class="empty"><p>${tById(V.id) ? 'Nothing here yet.' : 'Write here to start something new. Each new message starts a ticket.'}</p></div>`;
    // the last line each chat's other readers saw: "Read on the phone" goes under it
    const readAt = new Map();
    for (const it of items) {
      const m = it.m, o = m && m.chat && Number.isInteger(m.seq) ? othersRead(m.chat) : null;
      if (o && m.seq <= o.upto) readAt.set(m.chat, { id: m.id, o });
    }
    for (const m of items) {
      if (m.k === 'v2') {
        h += v2Html(m.m);
        const r = readAt.get(m.m.chat);
        if (r && r.id === m.id) h += `<p class="meta x-read" data-read-mark>${ic('check', 12)} Read ${esc(PLACE[r.o.where] || 'elsewhere')}</p>`;
        continue;
      }
      if (m.k === 'me') h += `<div class="msg me"><p>${esc(m.text)}</p>${(m.files || []).map(fileChip).join('')}<p class="meta">${m.delivered ? esc(when(m.at)) + ' · Sent' : ic('clock', 12) + ' Waiting to send'}</p></div>`;
      else if (m.kind === 'ack' || m.kind === 'working') h += `<p class="meta x-step">${esc(m.text)}</p>`;
      else h += `<div class="msg"><p class="meta">${m.kind === 'result' ? '<span class="badge done">Result</span> ' : ''}Your helper · ${esc(when(m.at))}</p><p>${esc(m.text)}</p></div>`;
    }
    const t = tById(V.id);
    if (!t && wsById(V.id)) {
      const qs = looseQs(V.id);
      for (const q of Object.values(V.answeredQ)) if (q.message.from === V.id && !D.tickets.some((x) => x.ws === V.id && x.ticket === q.message.ticket) && !qs.some((x) => x.message.id === q.message.id)) qs.push(q);
      for (const q of qs) h += questionCard(q, 'thread');
    }
    if (t) {
      // An answered question leaves the open list at once; its card stays here with the answer for this visit.
      const qs = D.questions.filter((q) => q.message.from === t.ws && q.message.ticket === t.ticket);
      for (const q of Object.values(V.answeredQ)) if (q.message.from === t.ws && q.message.ticket === t.ticket && !qs.some((x) => x.message.id === q.message.id)) qs.push(q);
      for (const q of qs) h += questionCard(q, 'thread');
    }
    return `<div class="msgs">${h}</div>`;
  }

  function v2Html(m) {
    if (m.kind === 'request') return requestCard(m);
    if (m.kind === 'command') return commandCard(m);
    const text = esc(m.summary || '') + '', more = detailsFold(m);
    if (isDev(m.from)) return `<div class="msg me"><p>${text}</p>${more}<p class="meta">${esc(when(m.created_at))} · ${m.from === DEV.id ? 'Sent' : m.via && m.via.by === 'browser' ? 'From another browser' : 'From the phone'}</p></div>`;
    if (m.subtype === 'update') return `<p class="meta x-step">${text}</p>`;
    return `<div class="msg"><p class="meta">${m.subtype === 'result' ? '<span class="badge done">Result</span> ' : ''}Your helper · ${esc(when(m.created_at))}</p><p>${text}</p>${more}</div>`;
  }

  function composerHtml() {
    const t = tById(V.id), w = wsById(V.id) || wsById(t && t.ws);
    if (!w) return '';
    const note = !reachable(w) ? 'Not reachable. Your message waits until it is back.' : !t ? 'A new message starts a new ticket.' : status(t) === 'done' ? 'Saved for the next run.' : 'Your helper reads it after the current step.';
    const to = t ? 'your helper' : w.name;
    return `<form class="x-composer" data-composer><div class="x-staged" data-staged>${V.staged ? fileChip(V.staged) : ''}</div><div class="x-composer-line">
      <label class="btn icon ghost" aria-label="Add a file">${ic('clip', 18)}<input type="file" class="sr-only" data-attach></label>
      <input class="input" name="text" autocomplete="off" maxlength="20000" aria-label="Message ${esc(to)}" placeholder="Message ${esc(to)}…"${V.sending ? ' readonly' : ''}>
      <button class="btn primary" type="submit"${V.sending ? ' disabled aria-busy="true"' : ''}>${ic('send', 16)}<span class="x-send-word">Send</span></button></div><p class="meta" data-note>${esc(note)}</p></form>`;
  }

  // The newest line of a workspace's own chat (no ticket), as the phone's list shows it (ORCH-3183): without it a
  // new note from the workspace was invisible in the list until the chat was opened. Old texts and feed items both.
  function wsLast(ws) {
    let best = null;
    const take = (at, text, me) => {
      text = String(text || '').split('\n')[0].trim();
      if (text && (!best || Date.parse(at) > Date.parse(best.at))) best = { at, text, me };
    };
    for (const it of D.messages) {
      const m = it && it.message;
      if (m && !m.ticket && (m.from === ws || (DEV && m.from === DEV.id && m.to === ws))) take(m.created_at, m.body && m.body.text, m.from !== ws);
    }
    for (const m of v2Of(ws, null)) {
      if (m.kind !== 'message' || ['answer', 'decision', 'receipt'].includes(m.subtype)) continue; // a card's label
      take(m.created_at, m.summary || (m.body && m.body.text), isDev(m.from));
    }
    return best;
  }

  // Shown in the list until the workspaces and tickets are there.
  const LOADING = '<div class="stack" aria-busy="true" aria-label="Loading the chats"><span class="skeleton line short"></span>' + '<span class="skeleton sk-row"></span>'.repeat(4) + '</div>';
  function render() {
    if (!V.id || (!tById(V.id) && !wsById(V.id))) V.id = (D.tickets[0] && D.tickets[0].id) || (D.ws[0] && D.ws[0].id) || null;
    const needs = D.tickets.filter((t) => status(t) === 'needs').length + D.ws.filter((w) => looseQs(w.id).some((q) => !V.answered[q.message.id]) || v2Open(w.id, null).length).length;
    let h = `<div class="segmented" role="group" aria-label="Show"><button type="button" class="btn" data-filter="all" aria-pressed="${V.filter === 'all'}">All</button><button type="button" class="btn" data-filter="needs" aria-pressed="${V.filter === 'needs'}">Needs you${needs ? ' <span class="count">' + needs + '</span>' : ''}</button></div>`;
    if (F.filling && !F.kept) h += `<span class="badge" role="status" data-feed-loading><span class="dot working" aria-hidden="true"></span> Loading messages…</span>`;
    let any = false;
    for (const w of D.ws) {
      const ts = D.tickets.filter((t) => t.ws === w.id && (V.filter === 'all' || status(t) === 'needs'));
      const loose = looseQs(w.id).filter((q) => !V.answered[q.message.id]).length + v2Open(w.id, null).length;
      const newHere = unreadOf(w.id, null);
      const last = wsLast(w.id);
      if (V.filter === 'needs' && !ts.length && !loose) continue;
      any = true;
      h += `<section class="b-group" aria-label="${esc(w.name)}"><div class="b-group-h">${wsb(w, 's26')}<strong class="grow truncate">${esc(w.name)}</strong><span class="meta">${reachDot(w)} ${reachable(w) ? 'Online' : 'Not reachable'}</span></div>
        ${V.filter === 'all' || loose ? `<button type="button" class="b-row" data-open="${esc(w.id)}" aria-current="${V.id === w.id}"><span class="${loose ? 'dot needs' : 'b-ic muted'}" aria-hidden="true">${loose ? '' : ic('pencil', 16)}</span><span class="grow"><strong>New message</strong><span class="meta truncate">${loose ? 'Waiting for your answer' : last ? esc((last.me ? 'You: ' : '') + last.text) : 'Starts a new ticket'}</span></span>${last || newHere ? `<span class="a-side x-side">${last ? `<span class="meta">${esc(when(last.at))}</span>` : ''}${newHere ? `<span class="count" aria-label="${newHere} new">${newHere}</span>` : ''}</span>` : ''}</button>` : ''}
        ${ts.map((t) => { const st = status(t), n = unreadOf(t.ws, t.ticket); return `<button type="button" class="b-row" data-open="${esc(t.id)}" aria-current="${V.id === t.id}"><span class="dot ${st === 'needs' ? 'needs' : st === 'done' ? 'ok' : 'working'}" aria-hidden="true"></span><span class="grow"><strong class="truncate">${esc(t.title)}</strong><span class="meta truncate">${t.key ? '<span class="key">' + esc(t.key) + '</span> · ' : ''}${esc(st === 'needs' ? 'Waiting for your answer' : t.last)}</span></span><span class="a-side x-side"><span class="meta">${esc(when(t.at))}</span>${n ? `<span class="count" aria-label="${n} new">${n}</span>` : ''}</span></button>`; }).join('')}</section>`;
    }
    if (!D.ws.length) h += `<div class="empty"><p>No workspace is shared with this browser yet.</p></div>`;
    else if (!any) h += `<div class="empty"><p>Nothing needs you right now.</p></div>`;
    $('#b-list').innerHTML = h;
    const off = D.ws.filter((w) => !reachable(w));
    $('#b-reach').innerHTML = off.length === 1 ? `<span class="badge">${reachDot(off[0])} ${esc(off[0].name)} is not reachable</span>` : off.length > 1 ? `<span class="badge"><span class="dot idle" aria-hidden="true"></span> ${off.length} workspaces are not reachable</span>` : '';
    connRender();
    const t = tById(V.id), w = wsById(V.id) || wsById(t && t.ws);
    // The scroll is kept only when the same chat is drawn again and the person scrolled up in it; another chat, and
    // a chat whose messages arrive after it opened, starts at its newest message (ORCH-3424).
    const scroll = V.shown === V.id ? $('.b-scroll') : null;
    const keep = scroll && scroll.scrollTop + scroll.clientHeight < scroll.scrollHeight - 4 ? scroll.scrollTop : null;
    const draft = V.shown === V.id ? $('[data-composer] [name=text]') : null, draftText = draft ? draft.value : '', hadFocus = draft && document.activeElement === draft;
    // The open More… comes from the page too: its toggle event arrives a moment after the click, and a redraw in
    // between would close the menu again (ORCH-3195).
    if (V.shown === V.id) { const o = $('#b-thread details[data-more][open]'); F.moreOpen = o ? o.dataset.more : null; }
    V.shown = V.id;
    if (!w) { $('#b-thread').innerHTML = ''; return; }
    const v = t && t.view, done = v && typeof v.done === 'number' ? v.done : null, total = v && typeof v.total === 'number' ? v.total : null;
    $('#b-thread').innerHTML = `<header class="b-thread-h"><button type="button" class="btn icon ghost b-back" data-back aria-label="Back to the list">${ic('chevron-right', 18)}</button>
      <div class="grow"><h1 class="truncate">${esc(t ? t.title : w.name)}</h1><span class="meta truncate">${t ? (t.key ? '<span class="key">' + esc(t.key) + '</span> · ' : '') + 'Your helper · ' + esc(w.name) : 'A new message starts a new ticket'}</span></div>
      ${t ? badge(status(t)) + (total ? `<div class="b-steps"><span class="meta">${done} of ${total} steps done</span><div class="progress"><span data-value="${Math.round((done / total) * 100)}"></span></div></div>` : '') : ''}</header>
      <div class="b-scroll">${threadHtml()}</div><div class="b-compose">${composerHtml()}</div>`;
    // Inline style attributes are blocked by the page's content rules; set the few values through the DOM.
    $$('[data-c]').forEach((el) => el.style.setProperty('--c', el.dataset.c));
    $$('.progress [data-value]').forEach((el) => el.style.setProperty('--value', el.dataset.value + '%'));
    const ns = $('.b-scroll');
    if (ns) ns.scrollTop = keep == null ? ns.scrollHeight : keep;
    const nd = $('[data-composer] [name=text]');
    if (nd) { nd.value = draftText; if (hadFocus) nd.focus(); }
    const me = DEV.name || 'This browser';
    $('#me-name').textContent = me; $('#me-letter').textContent = me.charAt(0).toUpperCase(); $('#me-line').textContent = 'Signed in as ' + me;
    sendReadMarks();
  }

  function toast(text, bad) {
    let box = $('.toasts');
    if (!box) { box = document.createElement('div'); box.className = 'toasts'; box.setAttribute('role', 'status'); document.body.append(box); }
    box.innerHTML = `<div class="toast${bad ? ' bad' : ''}">${ic(bad ? 'x' : 'check', 16)}<span>${esc(text)}</span></div>`;
    clearTimeout(toast.t); toast.t = setTimeout(() => { box.innerHTML = ''; }, 5000);
  }

  // ---- the live connection (relay-api.md /v1/feed/live) ----
  // fetch, not EventSource: the device signs in with headers. One stream per tab; a dropped stream comes back with
  // Last-Event-ID after 1, 2, 4 … at most 30 s (60 s when the relay says too many streams); 70 s without a byte
  // (the relay pings every 25 s) counts as dropped. A 401 is the sign-out page, never a retry.
  const CONN = { live: 'Live', connecting: 'Connecting…', retry: 'Offline', busy: 'Open in too many tabs' };
  function connRender() {
    const el = $('#b-conn'); if (!el) return;
    const c = F.conn === 'off' ? 'connecting' : F.conn, secs = Math.max(0, Math.ceil((F.retryAt - Date.now()) / 1000));
    const tip = c === 'live' ? 'New items show here at once.' : c === 'connecting' ? 'Connecting to the relay.' : c === 'busy' ? 'Close this page in another tab; trying again in ' + secs + ' s.' : 'No connection to the relay; trying again in ' + secs + ' s.';
    el.dataset.conn = c;
    el.innerHTML = `<span class="dot ${c === 'live' ? 'ok' : c === 'connecting' ? 'working' : 'bad'}" aria-hidden="true"></span><span class="x-conn-word">${esc(CONN[c])}</span>${c === 'retry' || c === 'busy' ? '<button type="button" class="btn ghost xs" data-conn-retry>Try now</button>' : ''}`;
    el.title = tip; el.setAttribute('aria-label', CONN[c] + '. ' + tip);
  }
  function setConn(c, wait) { F.conn = c; F.retryAt = wait ? Date.now() + wait : 0; connRender(); }
  let drawSoon = null;
  const redraw = () => { if (!drawSoon) drawSoon = setTimeout(() => { drawSoon = null; if (DEV && D.loaded && document.body.dataset.state === 'app') { mergeV2Tickets(); render(); } }, 60); };
  // One catch-up at a time: a second caller waits for the one already running. Each page is drawn as it comes
  // (ORCH-3341: a feed of 11 585 items took 40 s to read, and the list stayed empty that long).
  function feedCatchUp() {
    if (F.catching) return F.catching;
    const epoch = F.epoch;
    const p = (F.catching = (async () => {
      for (let i = 0; i < 500; i++) { // read behind the list, so no small cap; the live stream sends whatever is left
        const r = await api('GET', '/v1/feed?limit=200' + (F.cursor ? '&after=' + encodeURIComponent(F.cursor) : ''));
        if (epoch !== F.epoch) return; // signed out or started again meanwhile
        for (const it of r.items || []) feedTake(it);
        if (r.next) F.cursor = r.next;
        feedSaveSoon(); redraw();
        if (!r.more) break;
      }
    })().finally(() => { if (F.catching === p) F.catching = null; }));
    return p;
  }
  // ---- the feed kept in this browser (ORCH-3341) ----
  // What this browser read of its feed, and where it stopped, waits in IndexedDB under the device id: the next open
  // draws it at once and asks the relay only for what came after. Signing out (or a cut) deletes it.
  const FEEDDB = 'orch.relay.feed', FEED_V = 1;
  const feedDb = (mode, fn) => dbStore(FEEDDB, mode, fn);
  async function feedLoad(id) {
    try {
      const s = await feedDb('readonly', (st) => st.get(id));
      return s && s.v === FEED_V && typeof s.cursor === 'string' && Array.isArray(s.rows) && s.ids instanceof Set ? s : null;
    } catch (_) { return null; }
  }
  // kept = the whole feed was read once; a place saved halfway through still shows the loading state
  function feedRestore(s) { Object.assign(F, { rows: s.rows, ids: s.ids, cursor: s.cursor, states: s.states, marks: s.marks, tview: s.tview, kept: s.done === true }); }
  function feedSave() {
    clearTimeout(F.saveT); F.saveT = null;
    if (!DEV || !F.cursor) return;
    if (DEV.web) { if (SHARED) return; } else { const kept = loadDev(); if (!kept || kept.id !== DEV.id) return; } // signed out in another tab: write nothing back
    const id = DEV.id, snap = { v: FEED_V, done: !F.filling || F.kept, cursor: F.cursor, rows: F.rows, ids: F.ids, states: F.states, marks: F.marks, tview: F.tview };
    feedDb('readwrite', (st) => st.put(snap, id)).catch(() => { /* private window or full: read again next time */ });
  }
  function feedSaveSoon() { if (!F.saveT) F.saveT = setTimeout(feedSave, 3000); }
  const feedForget = () => feedDb('readwrite', (st) => { st.clear(); }).catch(() => {});
  function feedStop() { F.gen += 1; if (F.ctl) F.ctl.abort(); F.ctl = null; clearTimeout(F.timer); clearTimeout(F.dog); F.conn = 'off'; }
  function feedReset() { feedStop(); clearTimeout(F.saveT); Object.assign(F, { rows: [], ids: new Set(), cursor: null, states: new Map(), marks: new Map(), tview: new Map(), tries: 0, busy: {}, pend: {}, sentMark: {}, marking: {}, filling: false, kept: false, catching: null, saveT: null, epoch: F.epoch + 1 }); }
  // Read the rest of the feed behind the drawn list, then go live. A kept place the relay no longer knows starts
  // over from the beginning.
  async function feedFill(dev) {
    F.filling = true; redraw();
    let epoch = F.epoch;
    try {
      try { await feedCatchUp(); }
      catch (e) {
        if (!(e instanceof Cut) && e.status === 422 && F.cursor && epoch === F.epoch) { feedReset(); F.filling = true; epoch = F.epoch; feedForget(); await feedCatchUp(); }
        else throw e;
      }
    } catch (e) { if (e instanceof Cut) { if (epoch === F.epoch) cut(); return; } /* the live stream sends what is left */ }
    if (DEV !== dev || epoch !== F.epoch) return; // signed out or started again meanwhile: that run goes on
    F.filling = false; feedSave(); redraw();
    feedLive();
  }
  function feedAgain(gen, busy) {
    if (gen !== F.gen || !DEV) return;
    F.tries += 1;
    const wait = busy ? 60000 : Math.min(30000, 1000 * 2 ** Math.min(F.tries - 1, 5)) + Math.floor(Math.random() * 500);
    setConn(busy ? 'busy' : 'retry', wait);
    clearTimeout(F.timer); F.timer = setTimeout(() => feedLive(), wait);
    clearInterval(feedAgain.tick); feedAgain.tick = setInterval(() => { if (F.conn === 'retry' || F.conn === 'busy') connRender(); else clearInterval(feedAgain.tick); }, 1000);
  }
  async function feedLive() {
    if (!DEV) return;
    feedStop();
    const gen = F.gen, ctl = (F.ctl = new AbortController());
    setConn('connecting');
    let r;
    try {
      const h = DEV.web ? webHeaders({ Accept: 'text/event-stream' }) : { 'X-Orch-Phone': DEV.id, Authorization: 'Bearer ' + DEV.token, Accept: 'text/event-stream' };
      if (F.cursor) h['Last-Event-ID'] = F.cursor;
      r = await fetch('/v1/feed/live', { headers: h, signal: ctl.signal, credentials: DEV.web ? 'same-origin' : 'omit', cache: 'no-store', referrerPolicy: 'no-referrer' });
    } catch (_) { return feedAgain(gen, false); }
    if (gen !== F.gen) return;
    if (r.status === 401) return cut();
    if (!r.ok || !r.body) return feedAgain(gen, r.status === 429);
    setConn('live'); F.tries = 0;
    const pet = () => { clearTimeout(F.dog); F.dog = setTimeout(() => ctl.abort(), 70000); };
    pet();
    const rd = r.body.pipeThrough(new TextDecoderStream()).getReader();
    let buf = '', ev = {};
    try {
      for (;;) {
        const { value, done } = await rd.read();
        if (done || gen !== F.gen) break; // stopped here meanwhile: nothing more goes into the feed
        pet();
        buf += value;
        let i;
        while ((i = buf.indexOf('\n')) >= 0) {
          let line = buf.slice(0, i); buf = buf.slice(i + 1);
          if (line.endsWith('\r')) line = line.slice(0, -1);
          if (line === '') {
            if (ev.data != null && (!ev.event || ev.event === 'msg')) { try { feedTake(JSON.parse(ev.data)); } catch (_) { /* not one item: skipped */ } redraw(); }
            if (ev.id) { F.cursor = ev.id; feedSaveSoon(); }
            ev = {}; continue;
          }
          if (line.startsWith(':')) continue; // the relay's ping
          const c = line.indexOf(':'), f = c < 0 ? line : line.slice(0, c);
          let v = c < 0 ? '' : line.slice(c + 1); if (v.startsWith(' ')) v = v.slice(1);
          if (f === 'data') ev.data = ev.data == null ? v : ev.data + '\n' + v; else if (f === 'id') ev.id = v; else if (f === 'event') ev.event = v;
        }
      }
    } catch (_) { /* dropped, or stopped here */ }
    clearTimeout(F.dog);
    if (gen === F.gen) feedAgain(gen, false);
  }

  // ---- writes of this browser on the new cards: signed, to the item's workspace ----
  const rid = (p, n) => p + Array.from(crypto.getRandomValues(new Uint8Array(n)), (b) => 'abcdefghijklmnopqrstuvwxyz0123456789'[b % 36]).join('');
  const nowZ = () => new Date().toISOString().replace(/\.\d+Z$/, 'Z');
  const v2msg = (to, chat, kind, subtype, extra) => ({ schema: 'orch.msg/2', id: rid('m_', 16), from: DEV.id, to, chat, created_at: nowZ(), kind, subtype, ...extra });
  const findRow = (id) => F.rows.find((m) => m.id === id);
  async function v2Settle(m, key, build) {
    if (F.busy[m.id]) return;
    if (!DKEY) return toast(NOKEY, true);
    // A retry of the same choice is the same message (id, client_id, words): the relay answers it with the first result.
    const pk = m.id + '|' + key, msg = (F.pend[pk] = F.pend[pk] || build());
    F.busy[m.id] = true; render();
    try {
      await api('POST', '/v1/feed/messages', await signedBody(msg));
      delete F.pend[pk];
    } catch (x) {
      if (x instanceof Cut) return cut();
      if (x.status === 409 && x.body && x.body.settled) { delete F.pend[pk]; const s = x.body.settled; toast((m.kind === 'command' ? 'Already decided: ' : 'Already answered: ') + stateLabel({ value: s.value, where: s.where }) + '.', true); }
      else if (x.status && x.status < 500 && x.status !== 429) { delete F.pend[pk]; toast(x.message, true); }
      else toast(x.status ? x.message : 'The relay could not be reached. Press again to retry.', true);
    } finally { delete F.busy[m.id]; }
    if (F.conn !== 'live' && !F.filling) { try { await feedCatchUp(); } catch (_) { /* the next refresh tries again */ } }
    redraw();
  }
  function answer(m, optId) {
    const o = ((m.request && m.request.options) || []).find((x) => x.id === optId); if (!o) return;
    return v2Settle(m, optId, () => v2msg(wsOfItem(m), m.chat, 'message', 'answer', { reply_to: m.id, summary: o.label, answer: { option: o.id, label: o.label, client_id: cid() } }));
  }
  function decide(m, choice, scope) {
    const c = m.command || {};
    return v2Settle(m, choice + ':' + (scope || ''), () => {
      const d = { choice, params_sha256: c.params_sha256, client_id: cid() };
      if (choice === 'always') {
        const sc = scope === 'ticket' ? { of: 'ticket', ticket: c.ticket.id } : scope === 'workspace' ? { of: 'workspace' } : { of: 'chat', chat: m.chat };
        d.grant = { id: rid('g_', 14), sender: m.from, receiver: c.target, action: m.subtype, scope: sc, created_at: nowZ(), created_by: 'human:' + DEV.id };
      }
      const words = { allow_once: 'Allowed once', always: 'Always allowed', no: 'Not allowed' }[choice];
      return v2msg(wsOfItem(m), m.chat, 'message', 'decision', { reply_to: m.id, summary: words, decision: d });
    });
  }
  // This browser's own read mark (§12.6): sent when an open conversation shows a line no device of this person and
  // no dashboard has read yet. Once per chat and line; a refusal is not retried until a newer line comes.
  function sendReadMarks() {
    if (F.filling || !DKEY || document.hidden || document.body.dataset.state !== 'app') return;
    if (matchMedia('(max-width:720px)').matches && document.body.dataset.pane !== 'thread') return;
    const t = tById(V.id), ws = t ? t.ws : wsById(V.id) ? V.id : null; if (!ws) return;
    const top = new Map();
    for (const m of v2Of(ws, t ? t.ticket : null)) if (m.chat && Number.isInteger(m.seq) && !isDev(m.from)) top.set(m.chat, Math.max(top.get(m.chat) || 0, m.seq));
    for (const [chat, upto] of top) {
      if (upto <= personMark(chat) || upto <= (F.sentMark[chat] || 0) || F.marking[chat]) continue;
      F.marking[chat] = true; F.sentMark[chat] = upto;
      const msg = v2msg(ws, chat, 'state', 'read', { state: { reader: 'human:' + DEV.id, read_up_to: upto, at: nowZ() } });
      signedBody(msg).then((b) => api('POST', '/v1/feed/messages', b)).then(() => { feedTake({ message: { ...msg, via: { by: 'browser' } } }); redraw(); })
        .catch((x) => { if (x instanceof Cut) cut(); }).finally(() => { delete F.marking[chat]; });
    }
  }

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
  const hadWeb = () => { try { return localStorage.getItem(WEBMARK) === '1'; } catch (_) { return false; } };
  function cut() { webMark(false); feedReset(); feedForget(); dropDev(); keysDrop(); DEV = null; DKEY = null; MEMKEY = null; clearInterval(timer); setState('cut'); }

  let timer = null, busy = false;
  async function refresh(withThread) {
    if (busy || !DEV) return;
    busy = true;
    try {
      if (F.conn !== 'live' && !F.filling) await feedCatchUp().catch((e) => { if (e instanceof Cut) throw e; }); // the stream is down: read the feed here
      await loadAll(); if (withThread !== false) await loadThread(); render();
    } catch (e) { if (e instanceof Cut) cut(); } finally { busy = false; }
  }
  async function startApp(welcome) {
    setState('app');
    clearInterval(timer);
    const dev = DEV;
    if (!dev.web) DKEY = (await keyGet(dev.id)) || null;
    if (DEV !== dev) return;
    feedReset(); D.loaded = false;
    $('#b-list').innerHTML = LOADING; $('#b-thread').innerHTML = '';
    // The list comes from the workspaces and tickets; the feed is read behind it (from the place this browser
    // kept, else from the start) and each page is drawn as it comes (ORCH-3341).
    const kept = SHARED ? null : await feedLoad(dev.id);
    if (DEV !== dev) return;
    if (kept) feedRestore(kept);
    feedFill(dev);
    try { await loadAll(); render(); await loadThread(); render(); } catch (e) { if (e instanceof Cut) return cut(); toast('The relay could not be reached. Trying again.', true); }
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
      return r.ok ? await r.json() : null;
    } catch (_) { return null; }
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
      if (!r.ok) return signinError('Sign-in did not work. Press Sign in again.');
      const me = await meWeb();
      if (!me || me.kind !== 'web') return signinError('Sign-in did not work. Press Sign in again.');
      if (DEV && !DEV.web) { dropDev(); keysDrop(); } // the old browser link on this browser is no longer needed
      return startWeb(me, true);
    } catch (_) { return signinError('Sign-in did not work. Check the connection and press Sign in again.'); }
  }
  async function startWeb(me, welcome) {
    DEV = { id: me.device, name: me.person ? me.person + ' · ' + me.name : me.name, web: true };
    SHARED = !!me.shared;
    webMark(!SHARED);
    try { DKEY = await ensureKey(me); } catch (x) { if (x instanceof Cut) return cut(); DKEY = null; }
    await startApp(false);
    if (welcome) toast('You are signed in' + (SHARED ? '. Nothing is kept on this computer.' : '.'));
    if (!(me.workspaces || []).length) toast('No workspace has the web app on for you yet. Ask your relay admin.', true);
  }
  // A fresh authenticator code for Always, a command approval, Merge, or a new key (resolves true when accepted).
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

  // ---- events ----
  document.addEventListener('click', async (e) => {
    const el = e.target.closest('[data-v2-answer],[data-v2-decide],[data-conn-retry],[data-signin],[data-answer],[data-signout],[data-signout-yes],[data-close-dialog],[data-open],[data-back],[data-filter]');
    if (!el) return;
    if (el.matches('[data-signin]')) return signIn();
    if (el.matches('[data-conn-retry]')) { F.tries = 0; return feedLive(); }
    if (el.matches('[data-v2-answer],[data-v2-decide]')) {
      const m = findRow(el.dataset.item); if (!m || el.disabled) return;
      const d = el.closest('details'); if (d) d.open = false;
      return el.matches('[data-v2-answer]') ? answer(m, el.dataset.v2Answer) : decide(m, el.dataset.v2Decide, el.dataset.scope);
    }
    if (el.matches('[data-open]')) { if (V.sending) return; V.id = el.dataset.open; V.gen += 1; V.staged = null; V.sendId = null; document.body.dataset.pane = 'thread'; D.thread = []; render(); try { await loadThread(); render(); } catch (x) { if (x instanceof Cut) cut(); } return; }
    if (el.matches('[data-back]')) { document.body.dataset.pane = 'list'; return render(); }
    if (el.matches('[data-filter]')) { V.filter = el.dataset.filter; return render(); }
    if (el.matches('[data-answer]')) {
      const qid = el.dataset.q, ans = el.dataset.answer;
      $$(`[data-q="${CSS.escape(qid)}"]`).forEach((b) => { b.disabled = true; });
      try {
        const id = (V.answerIds[qid] = V.answerIds[qid] || cid()); // a retry of the same answer is not a second one
        await api('POST', '/v1/phone/answer', { question_message_id: qid, answer: ans, client_id: id });
        V.answered[qid] = ans;
        const q = D.questions.find((x) => x.message.id === qid); if (q) V.answeredQ[qid] = q;
        render(); refresh();
      } catch (x) {
        if (x instanceof Cut) return cut();
        if (x.status === 409) { toast(x.message, true); refresh(); return; }
        $$(`[data-q="${CSS.escape(qid)}"]`).forEach((b) => { b.disabled = false; });
        toast(x.message, true);
      }
      return;
    }
    if (el.matches('[data-signout]')) { $$('details[open]').forEach((d) => { d.open = false; }); return $('#signout').showModal(); }
    if (el.matches('[data-close-dialog]')) return el.closest('dialog').close();
    if (el.matches('[data-signout-yes]')) {
      $$('dialog[open]').forEach((d) => d.close());
      try { await api('POST', DEV.web ? '/app/signout' : '/v1/phone/signout'); } catch (x) {
        // 401 = the relay already cut it off. Anything else: the token still works, so stay and say it.
        if (!(x instanceof Cut)) { toast('Sign-out did not work. Check the connection and try again.', true); return; }
      }
      webMark(false); feedReset(); feedForget(); dropDev(); keysDrop(); DEV = null; DKEY = null; MEMKEY = null; clearInterval(timer); setState('left');
    }
  });
  // an open More… stays open while new items redraw the page
  document.addEventListener('toggle', (e) => { const d = e.target; if (!d.matches || !d.matches('[data-more]')) return; if (d.open) F.moreOpen = d.dataset.more; else if (F.moreOpen === d.dataset.more) F.moreOpen = null; }, true);
  document.addEventListener('input', (e) => { if (e.target.matches('[data-composer] [name=text]') && !V.sending) V.sendId = null; });
  document.addEventListener('change', (e) => {
    if (!e.target.matches('[data-attach]')) return;
    if (V.sending) { e.target.value = ''; return; }
    V.sendId = null;
    const f = e.target.files[0]; if (!f) return;
    if (f.size > 25 * 1024 * 1024) { toast('This file is bigger than 25 MB.', true); e.target.value = ''; return; }
    V.staged = { file: f, name: f.name, size: f.size };
    $('[data-staged]').innerHTML = fileChip(V.staged);
  });
  document.addEventListener('submit', async (e) => {
    const f = e.target.closest('[data-composer]'); if (!f) return;
    e.preventDefault();
    const text = f.elements.text.value.trim();
    if ((!text && !V.staged) || V.sending) return;
    // Everything is read once here: switching the conversation or picking another file while it sends changes nothing.
    const t = tById(V.id), to = t ? t.ws : V.id, staged = V.staged, convo = V.id;
    V.sendId = V.sendId || cid(); // kept for a retry of this same message, so a lost answer never makes a second one
    const sendId = V.sendId;
    V.sending = true; f.querySelector('[type=submit]').disabled = true;
    f.elements.text.readOnly = true; // the text sent and a retry of it stay the same; nothing typed meanwhile is lost
    try {
      const body = { to, client_id: sendId };
      if (text) body.text = text;
      if (t) body.ticket = t.ticket;
      if (staged) {
        if (!staged.blob) staged.blob = await api('POST', '/v1/phone/blobs', undefined, staged.file);
        const mime = /^[a-z]+\/[a-z0-9.+-]+$/i.test(staged.file.type) ? staged.file.type : 'application/octet-stream';
        body.attachments = [{ blob_id: staged.blob.blob_id, kind: mime.startsWith('image/') ? 'image' : 'file', name: staged.name.slice(0, 255) || 'file', size: staged.blob.size, mime }];
      }
      // signed with this browser's key; without one the relay takes it only while it still takes unsigned texts
      const files = staged ? [{ blob_id: staged.blob.blob_id, size: staged.blob.size, sha256: staged.blob.sha256 }] : [];
      await api('POST', '/v1/phone/send', DKEY ? await signedText(body, files) : body);
      V.sendId = null;
      if (V.staged === staged) V.staged = null;
      const box = V.id === convo ? $('[data-composer] [name=text]') : null; if (box) { box.value = ''; box.readOnly = false; }
      V.sending = false;
      await refresh();
      const inp = $('[data-composer] [name=text]'); if (inp) inp.focus();
    } catch (x) {
      V.sending = false;
      if (x instanceof Cut) return cut();
      for (const form of new Set([f, $('[data-composer]')])) if (form) { form.querySelector('[type=submit]').disabled = false; form.elements.text.readOnly = false; }
      toast(x.code === 'missing_signature' ? NOKEY_SEND : x.message, true);
    }
  });

  // ---- start ----
  (async () => {
    if (location.pathname === '/app/signin/back') return finishSignIn();
    const me = await meWeb();
    if (me && me.kind === 'web') return startWeb(me, false);
    if (DEV && !DEV.web) { await startApp(false); return oldLinkNote(); }
    if (hadWeb()) return cut();
    setState(hadInvite ? 'used' : 'signin');
  })();
})();
