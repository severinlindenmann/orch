// The web app's page script with no browser (found by reading, ORCH-5154): the parts the relay joins into
// /app/app.js (api.rs app_js) run here against a small stand-in for the page, the network and the browser's stores,
// so what the page does after a start, a click or a timer can be checked in seconds.
// Run: node --test relay/tests/web-app-page.test.cjs
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const WEB = path.join(__dirname, '..', 'web', 'app');
const read = (f) => fs.readFileSync(path.join(WEB, f), 'utf8');
// the order of api.rs app_js(); the last line hands the test what it looks at
const PARTS = ['core', 'data', 'feed', 'cards-v2', 'cards', 'signin', 'screens', 'more', 'offline', 'main'];
const SRC = `${read('rules.js')}\n;\n(function () {\n'use strict';\n${PARTS.map((p) => read(p + '.js')).join('\n')}
;window.__app = { P, D, V, Older, lines, chatPane, setShared, notifyOn, get DEV() { return DEV; }, get SHARED() { return SHARED; } };\n})();\n`;

// Anything on the page: takes every call, keeps what is set on it.
function el() {
  const e = { hidden: false, dataset: {}, style: { setProperty() {} }, classList: { toggle() {}, add() {}, remove() {} }, elements: {},
    innerHTML: '', textContent: '', value: '', scrollTop: 0, scrollHeight: 0, clientHeight: 0, offsetHeight: 0, firstChild: null, open: false,
    addEventListener() {}, setAttribute() {}, removeAttribute() {}, getAttribute: () => null, focus() {}, close() {}, showModal() {}, reset() {},
    contains: () => false, matches: () => false, closest: () => null, replaceWith() {}, remove() {}, appendChild() {},
    querySelector: () => el(), querySelectorAll: () => [] };
  return e;
}
const store = (kept) => ({ getItem: (k) => (k in kept ? kept[k] : null), setItem: (k, v) => { kept[k] = String(v); }, removeItem: (k) => { delete kept[k]; } });
const json = (status, body) => ({ ok: status >= 200 && status < 300, status, json: async () => body, body: null });

// One page load. `net(path, opts)` answers every request (a thrown TypeError = no connection); `local` is what the
// browser kept in localStorage. Returns the page's own state, what it asked the relay, and its timers and listeners.
function load({ net, local = {} }) {
  const calls = [], timers = [], listeners = {}, byId = {};
  const one = (k) => (byId[k] = byId[k] || el());
  const sub = { toJSON: () => ({ endpoint: 'https://push.example/x', keys: { p256dh: 'p', auth: 'a' } }), unsubscribe: async () => true };
  let subscribed = null;
  const reg = { pushManager: { getSubscription: async () => subscribed, subscribe: async () => (subscribed = sub) }, unregister: async () => true };
  const ctx = {
    console, TextEncoder, TextDecoder, URL, URLSearchParams, Blob, AbortController, atob, btoa, crypto: globalThis.crypto,
    document: { body: el(), hidden: false, activeElement: null, querySelector: one, querySelectorAll: () => [], getElementById: one, createElement: () => el(), addEventListener() {} },
    localStorage: store(local), sessionStorage: store({}),
    location: { hash: '', pathname: '/app', search: '', host: 'relay.test', assign() {} }, history: { replaceState() {} },
    navigator: { userAgent: 'node', maxTouchPoints: 0, onLine: true,
      serviceWorker: { addEventListener() {}, register: async () => reg, getRegistration: async () => reg, ready: Promise.resolve(reg) } },
    Notification: { permission: 'granted', requestPermission: async () => 'granted' }, PushManager: function PushManager() {},
    caches: { keys: async () => [], delete: async () => true },
    // no IndexedDB here (as in a private window): every store of the page says so and goes on without
    indexedDB: { open() { const r = { error: new Error('no store') }; setImmediate(() => r.onerror && r.onerror()); return r; }, deleteDatabase() {} },
    matchMedia: () => ({ matches: false, addEventListener() {} }),
    CSS: { escape: (s) => String(s) },
    isSecureContext: true,
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    removeEventListener(type, fn) { listeners[type] = (listeners[type] || []).filter((f) => f !== fn); },
    setTimeout: (fn, ms) => { const h = setTimeout(fn, ms); h.unref(); return h; }, clearTimeout,
    setInterval: (fn, ms) => { const t = { fn, ms, on: true }; timers.push(t); return t; },
    clearInterval: (t) => { if (t) t.on = false; },
    fetch: async (p, o = {}) => { const c = { path: p, method: o.method || 'GET' }; calls.push(c); return net(p, o); },
  };
  ctx.window = ctx;
  vm.runInNewContext(SRC, ctx);
  return { app: ctx.__app, calls, timers, listeners };
}
const settle = async (until, what) => {
  for (let i = 0; i < 400; i++) { if (until()) return; await new Promise((r) => setTimeout(r, 5)); }
  assert.fail('waited too long for: ' + what);
};

const ME = { kind: 'web', device: 'ph_web1', name: 'Chrome on Mac', person: 'Anna', shared: false, has_key: true, stepped_up: true, workspaces: [], push_key: 'AAAA', push_on: false };
// A relay that answers a signed-in browser: nothing in its lists, every write taken.
function relay(p, o) {
  if (p === '/app/me') return json(200, ME);
  if (p === '/v1/feed/live') return json(503, {});
  if (p.startsWith('/v1/feed')) return json(200, { items: [], more: false });
  if ((o.method || 'GET') !== 'GET') return json(200, {});
  return json(200, { items: [] });
}

test('notifications can be turned on again after "This is a shared computer" was on and off', async () => {
  const { app, calls } = load({ net: relay });
  await settle(() => app.D.loaded && app.P.me, 'the signed-in start');
  await app.setShared(true);
  assert.strictEqual(app.SHARED, true);
  await app.setShared(false);
  assert.strictEqual(app.SHARED, false);
  await app.notifyOn(); // the Settings switch "Notifications on this device"
  assert.ok(calls.some((c) => c.method === 'POST' && c.path === '/v1/phone/push'), 'the browser\'s address goes to the relay');
  assert.strictEqual(app.P.subOn, true);
});

test('the timer and the browser\'s "online" at the same moment start the app once', async () => {
  let online = false;
  const net = (p, o) => { if (!online) throw new TypeError('no connection'); return relay(p, o); };
  // this browser had a web sign-in and kept nothing to show: it waits for the connection
  const { app, calls, timers, listeners } = load({ net, local: { 'orch.app.web': '1' } });
  await settle(() => timers.some((t) => t.on && t.ms === 15000) && (listeners.online || []).length >= 2, 'the wait for the connection');
  online = true;
  const tick = timers.find((t) => t.on && t.ms === 15000).fn;
  // the page's own listeners for "online": the outbox's and the wait's (the wait's came last)
  const cameBack = listeners.online[listeners.online.length - 1];
  await Promise.all([tick(), cameBack()]);
  await settle(() => app.D.loaded, 'the start');
  await new Promise((r) => setTimeout(r, 50));
  assert.strictEqual(calls.filter((c) => c.path === '/v1/phone/workspaces').length, 1, 'the lists are read once');
  assert.strictEqual(timers.filter((t) => t.on && t.ms === 10000).length, 1, 'one timer reads the lists from now on');
  // "online" once more later (the Wi-Fi drops and comes back) does not start the app a second time
  for (const f of listeners.online) await f();
  await new Promise((r) => setTimeout(r, 50));
  assert.strictEqual(calls.filter((c) => c.path === '/app/me').length, 3, 'no further check of the sign-in: the wait is over');
});

test('an empty chat says that nothing is there only when no earlier messages are left to load (ORCH-6217)', async () => {
  const { app } = load({ net: relay });
  await settle(() => app.D.loaded, 'the start');
  const w = { id: 'ws_a', name: 'Sales desk', online: true };
  app.D.ws = [w]; app.D.messages = [];
  assert.match(app.chatPane(w), /Nothing here yet/);
  app.Older.next = 'c100';
  assert.doesNotMatch(app.chatPane(w), /Nothing here yet/, 'nobody knows that yet');
  assert.match(app.chatPane(w), /data-older/);
});

test('General chat: its name, Read only once a helper has the text, and the marks are no lines (ORCH-6216)', async () => {
  const { app } = load({ net: relay });
  await settle(() => app.D.loaded, 'the start');
  const at = (s) => `2026-12-26T08:00:0${s}Z`, w = { id: 'ws_a', name: 'Sales desk', online: true };
  const msg = (id, from, s, body, reply_to) => ({ message: { id, from, to: from === 'ws_a' ? 'phones' : 'ws_a', type: 'text', created_at: at(s), reply_to, body }, delivered_at: from === 'ws_a' ? null : at(s) });
  app.D.ws = [w];
  const mine = msg('m_1', 'ph_web1', 1, { text: 'hello', general: true });
  const ack = msg('m_2', 'ws_a', 2, { text: 'Got it', general: true, update: { kind: 'ack' } }, 'm_1');
  const works = msg('m_3', 'ws_a', 3, { text: 'Working on it', general: true, update: { kind: 'working' } }, 'm_1');
  const answer = msg('m_4', 'ws_a', 4, { text: 'Hi Anna', general: true }, 'm_1');
  const state = (...list) => { app.D.messages = list.reverse(); const l = app.lines(null, 'ws_a'); return [l.map((x) => x.id).join(), !!l[0].read]; };
  assert.deepStrictEqual(state(mine), ['m_1', false]);
  assert.deepStrictEqual(state(mine, ack), ['m_1', false], 'the computer has it, no helper read it');
  assert.deepStrictEqual(state(mine, ack, works), ['m_1', true]);
  assert.deepStrictEqual(state(mine, answer), ['m_1,m_4', true]);
  const html = app.chatPane(w);
  assert.match(html, /<h1 class="truncate">General chat<\/h1><span class="meta">Sales desk · /);
  assert.match(html, />Read</);
  assert.doesNotMatch(html, /starts a new ticket/);
});
