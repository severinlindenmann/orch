/* core: constants, helpers, the relay API with this browser's proof, the browser's own key and signing (ORCH-4140). */
  const KEY = 'orch.relay.device';
  const POLL_MS = 10000;
  const FRESH_MS = 5 * 60 * 1000; // a workspace counts as reachable while last_seen is at most 5 minutes old
  const COLORS = ['var(--brand)', 'var(--chart-4)', 'var(--chart-2)', 'var(--chart-3)', 'var(--chart-5)', 'var(--info)'];
  const R = window.OrchWebRules;
  const STATUS = R.STATUS_WORD;
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  // text for the page, with its https addresses as links that open in a new tab
  const rich = (s) => R.linkParts(s).map((p) => (p.href ? `<a class="x-link" href="${esc(p.href)}" target="_blank" rel="noopener noreferrer">${esc(p.text)}</a>` : esc(p.text))).join('');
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

  // The relay's time (ORCH-5840): this device's clock may be an hour wrong, and the relay takes a write only with a
  // proof made about now. Every answer says the relay's time (Date); less than a minute apart is only the way here.
  let SKEW = 0;
  const relayNow = () => Date.now() + SKEW;
  function clockFrom(r) {
    const t = Date.parse((r.headers && r.headers.get('Date')) || '');
    if (t) SKEW = Math.abs(t - Date.now()) < 60000 ? 0 : t - Date.now();
  }
  // How long an answer may take before the page says so instead of waiting for ever (ORCH-5839). A file and a
  // recording get the relay's own longest time, a list 60 seconds, a text 15.
  const waitFor = (path, raw) => (path === '/v1/phone/blobs' && raw ? 310000 : raw ? 130000 : path === '/v1/phone/send' ? 15000 : 60000);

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
    const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), waitFor(path, raw));
    let r, e = {}, out = null;
    try {
      r = await fetch(path, { method, headers: h, body: b, signal: ctl.signal, credentials: web ? 'same-origin' : 'omit', cache: 'no-store', referrerPolicy: 'no-referrer' });
      clockFrom(r);
      if (r.ok) out = r.status === 204 ? null : await r.json(); else try { e = await r.json(); } catch (_) { /* no body */ }
    } catch (x) {
      if (ctl.signal.aborted) throw new TypeError('The relay did not answer. Check the connection and try again.'); // as no connection (isNetErr)
      // no way through: the page's own words, never the browser's ("Failed to fetch", "Load failed"); still a TypeError (isNetErr)
      throw x && x.name === 'TypeError' ? new TypeError('The relay could not be reached. Check the connection and try again.') : x;
    } finally { clearTimeout(timer); }
    if (r.status === 401) throw new Cut();
    if (!r.ok) {
      const words = (e.error && e.error.message) || (typeof e.message === 'string' && e.message) || 'Something went wrong. Try again.';
      const err = new Error(words); err.status = r.status; err.code = typeof e.error === 'string' ? e.error : ''; err.body = e;
      // the clock jumped since the last answer: once more, with the time this answer brought
      if (web && err.code === 'proof_needed' && !again) return api(method, path, body, raw, true);
      if (web && err.code === 'step_up_needed' && !again && await stepUp()) return api(method, path, body, raw, true);
      throw err;
    }
    return out;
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
    const t = Math.floor(relayNow() / 1000);
    const n = b64u(crypto.getRandomValues(new Uint8Array(12))); // one proof is taken once: two equal writes must differ
    const text = `orch-web-proof-v1\n${method}\n${path}\n${await sha256hex(bytes)}\n${t}\n${n}`;
    return t + '.' + n + '.' + b64u(await crypto.subtle.sign({ name: 'Ed25519' }, DKEY.priv, enc(text)));
  }
  // The web app's key: kept from before, else made now and registered (proof of possession). A browser that lost
  // its key (cleared site data) registers a new one after a fresh code; without Ed25519 it only reads.
  async function ensureKey(me) {
    let k = SHARED ? MEMKEY : await keyGet(DEV.id);
    if (k && me.has_key) return k;
    if (!k) k = await makeKey();
    if (!k) return null;
    const t = Math.floor(relayNow() / 1000);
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
  async function signedText(req, files, at) {
    // the location, feedback and team choice too (ORCH-4143): the relay copies them into the body it checks
    const body = {}; for (const k of ['client_id', 'general', 'text', 'attachments', 'location', 'feedback', 'team', 'load', 'load_file']) if (req[k] !== undefined) body[k] = req[k];
    if (typeof req.human_review === 'boolean' && !req.ticket) body.human_review = req.human_review; // a new ticket's choice, signed as the relay builds it
    const m = { v: 1, id: rid('m_', 16), from: DEV.id, to: req.to, type: 'text', created_ms: at || relayNow(), origin: 'person', body };
    if (req.ticket) m.ticket = req.ticket;
    if (req.reply_to) m.reply_to = req.reply_to; // a group answer names the host's text (ORCH-4143)
    if (files.length) m.files = files;
    const env = (await signedBody(m)).envelope;
    return { ...req, envelope: env };
  }

