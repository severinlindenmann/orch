/* The web app's worker (ORCH-4142, proposal of ORCH-4137 section 5.2), scope /app.
   - Keeps only the app frame (page, style, script, icon) for a start without a connection; never an answer of the
     relay. Network first, so a new relay build is used at once; the copy is only for when the network is gone.
   - Shows a push. The words come from the workspace's own envelope, checked with the workspace key this browser
     keeps (the app writes it after each load); anything that does not check out shows only
     "New message from <workspace>" (the phone's rule, mobile/OrchMobile/PushCheck.swift).
   - A click on a notification opens its chat or ticket. A question raises the app badge by one.
   A shared computer never registers this worker; sign-out removes it with everything it kept. */
'use strict';
const BUILD = '__ORCH_BUILD__';
const SHELL = 'orch-app-' + BUILD;
const FILES = ['/app', '/app/app.css', '/app/app.js', '/app/icon-192.png', '/favicon.svg'];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(SHELL).then((c) => c.addAll(FILES)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys()
    .then((ks) => Promise.all(ks.filter((k) => k.startsWith('orch-app-') && k !== SHELL).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', (e) => {
  const r = e.request;
  if (r.method !== 'GET') return;
  const u = new URL(r.url);
  if (u.origin !== self.location.origin) return;
  const path = r.mode === 'navigate' ? (u.pathname === '/app' ? '/app' : null) : (FILES.includes(u.pathname) && !u.search ? u.pathname : null);
  if (!path) return; // the relay's API, sign-in and files: never touched
  e.respondWith(fetch(r).then((res) => {
    if (res.ok && res.type === 'basic') { const copy = res.clone(); caches.open(SHELL).then((c) => c.put(path, copy)).catch(() => {}); }
    // a server error (the relay down behind its proxy: 502, 503, 504): the kept frame, as with no network at all; the page then
    // shows what this device kept (its own /app/me check reads such an answer as "no connection" too)
    if (res.status >= 500) return caches.match(path).then((m) => m || res, () => res);
    return res;
  }).catch(() => caches.match(path).then((m) => m || Response.error())));
});

// ---- what the app left for the worker: {me, keys: {<workspace>: {pk, name}}, badge} ----
const PUSHDB = 'orch.relay.push';
function db() {
  return new Promise((ok, no) => {
    const r = indexedDB.open(PUSHDB, 1);
    r.onupgradeneeded = () => r.result.createObjectStore('k');
    r.onsuccess = () => ok(r.result); r.onerror = () => no(r.error);
  });
}
async function kv(mode, fn) {
  const d = await db();
  try {
    return await new Promise((ok, no) => {
      const tx = d.transaction('k', mode), q = fn(tx.objectStore('k'));
      // a write the browser gives up at the end (a full disk) only says "abort": without it this never ended, and a
      // push waited for the badge count for good and showed nothing
      tx.oncomplete = () => ok(q ? q.result : undefined); tx.onerror = () => no(tx.error); tx.onabort = () => no(tx.error);
    });
  } finally { d.close(); }
}
const stateGet = () => kv('readonly', (s) => s.get('state')).catch(() => null);

// ---- the check (the phone's PushCheck.decide) ----
const MAX_CHARS = 120, MAX_NAME = 40, MAX_GROUP = 60, FUTURE_MS = 5 * 60 * 1000, MAX_AGE_MS = 30 * 864e5;
const enc = (s) => new TextEncoder().encode(s);
const cat = (...p) => { const out = new Uint8Array(p.reduce((a, x) => a + x.length, 0)); let i = 0; for (const x of p) { out.set(x, i); i += x.length; } return out; };
function unb64u(s) {
  if (typeof s !== 'string' || !/^[A-Za-z0-9_-]*$/.test(s)) return null;
  const b = atob(s.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((s.length + 3) % 4));
  return Uint8Array.from(b, (c) => c.charCodeAt(0));
}
const generic = (name) => (name ? 'New message from ' + name : 'New message');

// "<key> · <update title>: <first line>" or "<key> · <text>", cut to 120 characters; null when empty.
function line(text, updateTitle, key) {
  if (typeof text !== 'string') return null;
  let out = typeof updateTitle === 'string' ? updateTitle + ': ' + text.split('\n')[0] : text;
  if (typeof key === 'string' && /^[A-Z0-9]{2,4}-[1-9][0-9]{0,8}$/.test(key)) out = key + ' · ' + out;
  const cut = Array.from(out).slice(0, MAX_CHARS).join('');
  return cut.trim() ? cut : null;
}

// News of a ticket (ORCH-5921) whose words could not be checked: fixed words, a number and a key of the right form.
function newsLine(n, key) {
  if (!Number.isInteger(n) || n < 1 || typeof key !== 'string' || !/^[A-Z0-9]{2,4}-[1-9][0-9]{0,8}$/.test(key)) return null;
  return n === 1 ? 'News in ' + key : n + ' new lines in ' + key;
}

// The envelope's message, when the workspace's key made its mark over exactly those bytes (msgsig.md, purpose msg; `push` for the copy of the words alone)
async function opened(env, pk, purpose = 'msg') {
  try {
    if (!env || env.sig_v !== 1) return null;
    const bytes = unb64u(env.signed), mark = unb64u(env.sig), raw = unb64u(pk);
    if (!bytes || !mark || mark.length !== 64 || !raw || raw.length !== 32) return null;
    const key = await crypto.subtle.importKey('raw', raw, { name: 'Ed25519' }, false, ['verify']);
    const good = await crypto.subtle.verify({ name: 'Ed25519' }, key, mark, cat(enc('orch-sig-v1'), [0], enc(purpose), [0], bytes));
    if (!good) return null;
    const m = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
    return m && typeof m === 'object' && !Array.isArray(m) ? m : null;
  } catch (_) { return null; } // an old browser without Ed25519: the plain notice
}

function fresh(createdMs, expiresMs, now) {
  if (!Number.isFinite(createdMs) || createdMs > now + FUTURE_MS) return false;
  if (Number.isFinite(expiresMs)) return now < expiresMs;
  return createdMs >= now - MAX_AGE_MS;
}

function v1Text(m, ws, id, type, me, key, now) {
  const b = m.body || {};
  const toOk = m.to === me || (m.to === 'phones' && /^ph_/.test(me));
  if (m.v !== 1 || m.from !== ws || m.id !== id || m.type !== type || !toOk) return null;
  if (!fresh(m.created_ms, m.expires_ms, now)) return null;
  return line(b.text, b.update && b.update.title, key);
}

function v2Text(m, ws, id, type, key, now) {
  if (m.schema !== 'orch.msg/2' || m.from !== ws || m.id !== id) return null;
  if (!(m.to === 'person' || /^c_[A-Za-z0-9]{16}$/.test(m.to || ''))) return null;
  if (!fresh(Date.parse(m.created_at), NaN, now)) return null;
  if (type === 'question' ? m.kind !== 'request' : m.kind !== 'message') return null;
  if (type !== 'question' && ['answer', 'decision', 'receipt'].includes(m.subtype)) return null;
  return line(m.summary, m.body && m.body.update && m.body.update.title, key);
}

// The workspace's copy for a push (orch.push/1, msgsig.md "Push copy"): its words, or for the news of a ticket the fixed
// words, and who wrote in which group (ORCH-6914). null = it is not for this push.
function copyShown(m, ws, id, type, p, now) {
  if (m.schema !== 'orch.push/1' || m.from !== ws || m.id !== id || !fresh(Date.parse(m.created_at), NaN, now)) return null;
  if (m.kind === 'state') return type !== 'question' && m.group ? newsLine(p.news, p.key) : null;
  if (m.kind !== (type === 'question' ? 'request' : 'message')) return null;
  return line(m.summary, m.update_title, p.key);
}
// A name on one line, without marks that hide or turn text, cut to n characters.
function clean(s, n) {
  if (typeof s !== 'string') return '';
  const one = Array.from(s.normalize('NFKC').replace(/[\p{Cc}\p{Zl}\p{Zp}\s]+/gu, ' ').replace(/[\p{Cf}\p{Co}\p{Cn}]/gu, '').trim());
  return one.length > n ? one.slice(0, n - 1).join('') + '…' : one.join('');
}
// "Archive in “Market day”", with this browser's own name for the writer where it knows the workspace.
function groupTitle(g, keys) {
  if (!g || typeof g !== 'object') return null;
  const own = typeof g.ws === 'string' && Object.hasOwn(keys, g.ws) ? keys[g.ws].name : '';
  const who = clean(own || g.name, MAX_NAME), title = clean(g.title, MAX_GROUP);
  return who && title ? who + ' in “' + title + '”' : null;
}

// ORCH-5605: the relay's warning before it removes a silent browser. The words are fixed here; only the day
// comes from the relay (and only when it reads as a day).
function idleWarning(p) {
  const day = typeof p.idle_until === 'string' && /^\d{4}-\d{2}-\d{2}T/.test(p.idle_until) ? p.idle_until.slice(0, 10) : '';
  return { title: 'orch', body: 'No contact for a while. Open orch' + (day ? ' before ' + day : ' soon') + ' or this browser is removed and you sign in again.', checked: false };
}

async function decide(p, st, now) {
  if (p && p.type === 'idle_warning' && !p.workspace) return idleWarning(p);
  const ws = typeof p.workspace === 'string' ? p.workspace : '';
  const k = st && st.keys && ws ? st.keys[ws] : null;
  const name = (k && k.name) || String(typeof p.title === 'string' ? p.title : '').slice(0, MAX_NAME);
  const plain = { title: name || 'orch', body: newsLine(p.news, p.key) || generic(name), checked: false };
  const me = st && typeof st.me === 'string' ? st.me : '';
  if (!ws || !me || !k || !k.pk) return plain;
  let id, type;
  if (typeof p.message_id === 'string') { id = p.message_id; type = 'question'; }
  else if (typeof p.text_id === 'string') { id = p.text_id; type = typeof p.msg_type === 'string' ? p.msg_type : 'text'; }
  else return plain;
  const m = await opened(p.envelope, k.pk);
  if (!m) {
    const c = await opened(p.envelope, k.pk, 'push'), said = c && copyShown(c, ws, id, type, p, now);
    return said ? { title: groupTitle(c.group, st.keys) || plain.title, body: said, checked: true } : plain;
  }
  const text = m.schema === 'orch.msg/2' ? v2Text(m, ws, id, type, p.key, now) : v1Text(m, ws, id, type, me, p.key, now);
  return text ? { title: plain.title, body: text, checked: true } : plain;
}

// Where a click goes: the ticket when the push names one, else the workspace's chat.
function target(p) {
  const ws = typeof p.workspace === 'string' ? p.workspace : '';
  if (!ws) return null;
  return typeof p.ticket === 'string' && p.ticket ? { kind: 'ticket', id: ws + '/' + p.ticket } : { kind: 'chat', id: ws };
}

async function onPush(data) {
  let p = {};
  try { p = data ? data.json() : {}; } catch (_) { p = {}; }
  const st = await stateGet();
  const shown = await decide(p, st, Date.now());
  if (typeof p.message_id === 'string' && st && self.navigator.setAppBadge) {
    const n = (Number(st.badge) || 0) + 1;
    await kv('readwrite', (s) => s.put({ ...st, badge: n }, 'state')).catch(() => {});
    await self.navigator.setAppBadge(n).catch(() => {});
    // an open page that has this question already sets the real count again (ORCH-5462)
    for (const w of await self.clients.matchAll({ type: 'window', includeUncontrolled: true })) w.postMessage({ counted: p.message_id });
  }
  await self.registration.showNotification(shown.title, {
    body: shown.body,
    // news of one ticket are one notification: the newest takes the place of the last
    tag: (Number.isInteger(p.news) && p.ticket ? 'news:' + p.workspace + ':' + p.ticket : p.message_id || p.text_id) || undefined,
    silent: p.silent === true,
    icon: '/app/icon-192.png',
    data: { open: target(p) },
  });
  // ORCH-7021: the relay keeps how long the push took, nothing else; without an answer nothing is missing
  const id = p.message_id || p.text_id;
  if (typeof id === 'string') await fetch('/v1/phone/push-seen?id=' + encodeURIComponent(id), { headers: { 'X-Orch-App': '1' }, credentials: 'same-origin', cache: 'no-store', signal: AbortSignal.timeout(10000) }).catch(() => {});
}
self.addEventListener('push', (e) => { e.waitUntil(onPush(e.data)); });

self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  const open = e.notification.data && e.notification.data.open;
  e.waitUntil((async () => {
    const all = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const win = all.find((c) => new URL(c.url).pathname === '/app');
    if (win) { await win.focus(); if (open) win.postMessage({ open }); return; }
    await self.clients.openWindow('/app' + (open ? '#open=' + encodeURIComponent(open.kind + ':' + open.id) : ''));
  })());
});

// The tests run the check without a browser (node --test relay/web/sw.test.js).
if (typeof module === 'object' && module.exports) module.exports = { decide, line, newsLine, target, opened, onPush };
