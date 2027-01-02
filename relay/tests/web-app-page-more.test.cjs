// The web app's page script with no browser, third round of reading (ORCH-5248): the parts the relay joins into
// /app/app.js (api.rs app_js) run here against a small stand-in for the page, the network, the browser's stores,
// its player and its microphone. Each case is one thing a person does and what the page must do then.
// Run: node --test relay/tests/web-app-page-more.test.cjs
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const WEB = path.join(__dirname, '..', 'web');
const read = (f) => fs.readFileSync(path.join(WEB, f), 'utf8');
// the order of api.rs app_js(); the last line hands the test what it looks at
const PARTS = ['core', 'data', 'feed', 'cards-v2', 'cards', 'signin', 'screens', 'more', 'offline', 'main'];
const SRC = `${read('app/rules.js')}\n;\n(function () {\n'use strict';\n${PARTS.map((p) => read('app/' + p + '.js')).join('\n')}
;window.__app = { P, D, V, S, speak, cut, startWeb, startRec, stopRec, sendText, recEnd: () => finishRec(rec), draftOf: (c) => drafts[c], moreClick, openView, answerQ, ticketPane, F, H, needsItems, needsHtml, ticketsShown, ticketsHtml, unreadOf, chatsHtml, hiddenHereHtml, hereSync, readUndoEnd, render, refresh, blobUrl, blobsDrop, groupPane, installRow, installDismiss, keepFocus, setShared: (v) => { SHARED = v; }, get DEV() { return DEV; } };\n})();\n`;

// Anything on the page: takes every call, keeps what is set on it.
function el() {
  return { hidden: false, dataset: {}, style: { setProperty() {} }, classList: { toggle() {}, add() {}, remove() {} }, elements: {},
    innerHTML: '', textContent: '', value: '', scrollTop: 0, scrollHeight: 0, clientHeight: 0, offsetHeight: 0, firstChild: null, open: false,
    addEventListener() {}, setAttribute() {}, removeAttribute() {}, getAttribute: () => null, focus() {}, close() {}, showModal() {}, reset() {},
    contains: () => false, matches: () => false, closest: () => null, replaceWith() {}, remove() {}, appendChild() {},
    querySelector: () => el(), querySelectorAll: () => [] };
}
const store = (kept) => ({ getItem: (k) => (k in kept ? kept[k] : null), setItem: (k, v) => { kept[k] = String(v); }, removeItem: (k) => { delete kept[k]; } });
const json = (status, body) => ({ ok: status >= 200 && status < 300, status, json: async () => body, body: null });
const file = () => ({ ok: true, status: 200, blob: async () => new Blob(['x']), text: async () => 'x', body: null });
const tick = (ms = 20) => new Promise((r) => setTimeout(r, ms));
// The browser's IndexedDB, as much as the page uses: one store per database, kept in `kept` ({name: Map}).
function idb(kept) {
  return { deleteDatabase(n) { delete kept[n]; },
    open(name) {
      const m = (kept[name] = kept[name] || new Map());
      const st = { get: (k) => ({ result: m.get(k) }), getAll: () => ({ result: [...m.values()] }), put: (v, k) => { m.set(k, v); return { result: k }; }, delete: (k) => { m.delete(k); return {}; }, clear: () => { m.clear(); return {}; } };
      const db = { createObjectStore() {}, close() {}, transaction: () => { const tx = { objectStore: () => st }; setImmediate(() => tx.oncomplete && tx.oncomplete()); return tx; } };
      const r = { result: db }; setImmediate(() => r.onsuccess && r.onsuccess()); return r;
    } };
}

// One page load. `net(path, opts)` answers every request (a thrown error = no connection); `local` is what the
// browser kept in localStorage, `kept` in IndexedDB; `mic()` hands out a microphone. Returns the page's own state,
// what it asked the relay, every line it showed at the bottom (toasts), the players and the page's parts by selector.
function load({ net, local = {}, kept = {}, mic, tab, blobAgain }) {
  const calls = [], toasts = [], audios = [], byId = {};
  const one = (k) => (byId[k] = byId[k] || el());
  let shown = '';
  Object.defineProperty(one('.toasts'), 'innerHTML', { get: () => shown, set: (v) => { shown = v; if (v) toasts.push(v.replace(/<[^>]+>/g, '')); } });
  class Audio { constructor() { this.paused = true; audios.push(this); } addEventListener() {} async play() { this.paused = false; } pause() { this.paused = true; } }
  class MediaRecorder { constructor(stream) { this.stream = stream; this.mimeType = 'audio/webm'; } static isTypeSupported() { return true; } start() { this.ondataavailable({ data: new Blob(['x']) }); } stop() {} }
  const ctx = {
    console, TextEncoder, TextDecoder, URL, URLSearchParams, Blob, AbortController, atob, btoa, crypto: globalThis.crypto, Audio, MediaRecorder,
    document: { body: el(), hidden: false, activeElement: null, querySelector: one, querySelectorAll: () => [], getElementById: one, createElement: () => el(), addEventListener() {} },
    localStorage: store(local), sessionStorage: store(tab ? { 'orch.app.tab': tab } : {}),
    location: { hash: '', pathname: '/app', search: '', host: 'relay.test', assign() {} }, history: { replaceState() {} },
    navigator: { userAgent: 'node', maxTouchPoints: 0, onLine: true, mediaDevices: { getUserMedia: () => mic() } },
    indexedDB: idb(kept),
    matchMedia: () => ({ matches: false, addEventListener() {} }),
    CSS: { escape: (s) => String(s) },
    isSecureContext: true,
    addEventListener() {}, removeEventListener() {},
    setTimeout: (fn, ms) => { const h = setTimeout(fn, ms); h.unref(); return h; }, clearTimeout,
    setInterval: () => ({}), clearInterval() {},
    fetch: async (p, o = {}) => { calls.push({ path: p, method: o.method || 'GET', headers: o.headers || {} }); return net(p, o); },
  };
  ctx.window = ctx;
  vm.runInNewContext(blobAgain ? SRC.replace(/BLOB_AGAIN = \d+/, 'BLOB_AGAIN = ' + blobAgain) : SRC, ctx);
  return { ctx, app: Object.assign(ctx.__app, { groupsOf: ctx.OrchWebRules.groupsOf }), calls, toasts, audios, one, body: ctx.document.body };
}
const settle = async (until, what) => {
  for (let i = 0; i < 400; i++) { if (until()) return; await tick(5); }
  assert.fail('waited too long for: ' + what);
};

const ME = { kind: 'web', device: 'ph_web1', name: 'Chrome on Mac', person: 'Anna', shared: false, has_key: true, stepped_up: true, workspaces: [], push_key: 'AAAA', push_on: false };
// A relay that answers a signed-in browser: nothing in its lists, every write taken. `more` answers first.
const relay = (more) => (p, o) => {
  const own = more && more(p, o);
  if (own) return own;
  if (p === '/app/me') return json(200, ME);
  if (p === '/v1/feed/live') return json(503, {});
  if (p.startsWith('/v1/feed')) return json(200, { items: [], more: false });
  if ((o.method || 'GET') !== 'GET') return json(200, {});
  return json(200, { items: [] });
};
const signedIn = async (opts) => { const page = load(opts); await settle(() => page.app.D.loaded, 'the signed-in start'); return page; };
// a microphone whose tracks say whether they were stopped
const microphone = () => { const tracks = [{ stopped: false, stop() { this.stopped = true; } }]; return { tracks, getTracks: () => tracks }; };

test('no connection: an answer that cannot go out says so in the page\'s words, not the browser\'s', async () => {
  const { app, toasts } = await signedIn({ net: relay((p) => { if (p === '/v1/phone/answer') throw new TypeError('Failed to fetch'); }) });
  await app.answerQ('m_q1', { answer: 'yes' }, 'yes');
  const last = toasts[toasts.length - 1];
  assert.doesNotMatch(last, /Failed to fetch/, 'the browser\'s own error text is not shown');
  assert.match(last, /could not be reached/);
});

test('waiting texts: one sent and one refused in the same go still tells which one was lost', async () => {
  const t = Math.floor(Date.now() / 1000);
  const waiting = (cid, text, n) => [cid, { cid, dev: 'ph_web1', at: Date.now() - 60000 + n, t, to: 'ws_a', ticket: null, text, body: JSON.stringify({ to: 'ws_a', client_id: cid, text }), proof: t + '.x' }];
  const kept = { 'orch.relay.outbox': new Map([waiting('c1', 'the offer for Basel', 1), waiting('c2', 'thanks', 2)]) };
  let sends = 0;
  const { toasts, calls } = await signedIn({ kept, net: relay((p, o) => (p === '/v1/phone/send' && o.method === 'POST' ? json(++sends === 1 ? 400 : 200, { message: 'no' }) : null)) });
  await settle(() => calls.filter((c) => c.path === '/v1/phone/send').length === 2 && toasts.length > 0, 'both waiting texts tried');
  await tick(80);
  assert.strictEqual(kept['orch.relay.outbox'].size, 0, 'nothing waits any more');
  const last = toasts[toasts.length - 1];
  assert.match(last, /could not be sent/, 'the line that stays says a text was lost');
  assert.match(last, /the offer for Basel/, 'and names it');
});

test('signed out by the relay while a text is read aloud: the reading stops', async () => {
  const { app, audios, body } = await signedIn({ net: relay((p) => (p.startsWith('/v1/phone/speech/') ? file() : null)) });
  await app.speak('m_1', 'The offer', 'Sales');
  assert.strictEqual(audios.length, 1);
  assert.strictEqual(audios[0].paused, false, 'it plays');
  app.cut();
  assert.strictEqual(body.dataset.state, 'cut');
  assert.strictEqual(audios[0].paused, true, 'no helper text is read on after the sign-out');
  assert.strictEqual(app.S.id, null);
});

test('signed out while the last recording is written down or a file goes up: nothing of it stays for the next person', async () => {
  let written, up;
  const { app, calls } = await signedIn({ mic: async () => microphone(), net: relay((p) => {
    if (p === '/v1/phone/transcribe') return new Promise((r) => { written = () => r(json(200, { text: 'my own words' })); });
    if (p === '/v1/phone/blobs') return new Promise((r) => { up = () => r(json(200, { blob_id: 'b1', size: 1, sha256: 'x' })); });
    return null;
  }) });
  const convo = app.V.kind + ':' + app.V.id;
  await app.startRec('composer'); app.recEnd();
  const sending = app.sendText('ws_a', { text: 'with a file' }, [{ name: 'a.txt', file: new Blob(['x'], { type: 'text/plain' }) }], 'chat:ws_a').catch((x) => x);
  await settle(() => written && up, 'both on their way');
  app.cut();
  app.V.kind = 'chat'; app.V.id = 'ws_b';
  written(); up(); await sending; await tick(40);
  assert.strictEqual(app.draftOf(convo), undefined, 'the words are not kept for whoever signs in next');
  assert.strictEqual(app.P.out.length, 0, 'the text does not wait under another sign-in');
  assert.strictEqual(calls.filter((c) => c.path === '/v1/phone/send').length, 0);
});

test('signed out by the relay while the microphone records: the microphone is let go', async () => {
  const mics = [];
  const { app, toasts } = await signedIn({ net: relay(), mic: async () => { const m = microphone(); mics.push(m); return m; } });
  await app.startRec('composer');
  assert.strictEqual(app.V.rec, 'composer');
  const before = toasts.length;
  app.cut();
  assert.ok(mics[0].tracks[0].stopped, 'the microphone is off');
  assert.strictEqual(app.V.rec, null);
  await tick(30);
  assert.strictEqual(toasts.length, before, 'and nothing is said about a recording nobody sends');
});

test('the next person at this browser does not get the settings of the one before', async () => {
  let speak = 'never';
  const { app } = await signedIn({ net: relay((p, o) => (p === '/v1/phone/settings' && (o.method || 'GET') === 'GET' ? json(200, { speak }) : null)) });
  await settle(() => app.V.settings && app.V.settings.speak === 'never', 'Anna\'s settings');
  app.cut();
  assert.strictEqual(app.V.settings, null, 'nothing of Anna\'s settings stays in the page');
  speak = 'always';
  await app.startWeb({ ...ME, device: 'ph_web2', person: 'Ben' }, false);
  await settle(() => app.V.settings && app.V.settings.speak === 'always', 'Ben\'s own settings are read');
});

test('comments on a picture: Change on a comment opens that comment, also when an emptied one above it goes', async () => {
  const { app, one } = await signedIn({ net: relay() });
  const pin = (n, text) => ({ n, anchor: { type: 'image', x_e6: n, y_e6: n }, place: { x: 0.1 * n, y: 0.1 }, text });
  Object.assign(app.V, { kind: 'view', id: 'b_1', view: { title: 'Poster', kind: 'image', blob: 'b_1', src: 'blob:x' }, pins: [pin(1, ''), pin(2, 'make the logo bigger'), pin(3, 'other blue')], pinEdit: 1 });
  one('[data-pin-text="1"]').value = ''; // the first comment's words were deleted
  app.moreClick({}, {}, { pinEdit: '2' }); // Change on "make the logo bigger"
  assert.strictEqual(app.V.pins.length, 2, 'the emptied comment is gone');
  const open = app.V.pins.find((p) => p.n === app.V.pinEdit);
  assert.ok(open, 'a comment is open to change');
  assert.strictEqual(open.text, 'make the logo bigger');
});

test('read aloud: a first text that fails late does not stop the second one that plays', async () => {
  let first;
  const slow = new Promise((ok) => { first = ok; });
  const { app, audios, toasts } = await signedIn({ net: relay((p) => (p === '/v1/phone/speech/m_a' ? slow : p === '/v1/phone/speech/m_b' ? file() : null)) });
  const a = app.speak('m_a', 'First', 'Sales');
  await tick();
  await app.speak('m_b', 'Second', 'Sales');
  assert.strictEqual(app.S.id, 'm_b');
  const before = toasts.length;
  first(json(429, { message: 'Many readings in a short time.' }));
  await a;
  assert.strictEqual(app.S.id, 'm_b', 'the second text is still the one read');
  assert.strictEqual(audios[audios.length - 1].paused, false, 'and it still plays');
  assert.strictEqual(toasts.length, before, 'nothing is said about the text the person left');
});

test('the microphone button pressed twice in a row asks for one microphone, and Delete lets it go', async () => {
  const mics = [], asked = [];
  const { app } = await signedIn({ net: relay(), mic: () => new Promise((ok) => { asked.push(() => { const m = microphone(); mics.push(m); ok(m); }); }) });
  const one = app.startRec('composer'), two = app.startRec('composer'); // the second press comes before the browser answered
  await tick();
  for (const give of asked) give();
  await Promise.all([one, two]);
  app.stopRec(true); // Delete
  await tick();
  assert.ok(mics.length >= 1);
  assert.ok(mics.every((m) => m.tracks[0].stopped), 'no microphone stays on');
  assert.strictEqual(app.V.rec, null);
});

test('an old browser link opens a picture result with its own sign-in and stays signed in', async () => {
  const auth = (o) => (o.headers || {}).Authorization === 'Bearer tok_old';
  const net = (p, o) => {
    if (!auth(o)) return json(401, { error: 'signed_out' });
    if (p === '/app/me') return json(200, { kind: 'browser', old_link_ends: null });
    if (p.startsWith('/v1/phone/blobs/')) return file();
    return relay()(p, o);
  };
  const { app, calls, body } = await signedIn({ net, local: { 'orch.relay.device': JSON.stringify({ id: 'ph_old1', token: 'tok_old' }) } });
  const view = { title: 'Poster', kind: 'image', blob: 'b_1' };
  app.openView(view);
  await settle(() => calls.some((c) => c.path === '/v1/phone/blobs/b_1'), 'the picture is asked for');
  await tick(40);
  assert.strictEqual(body.dataset.state, 'app', 'the browser is still signed in');
  assert.ok(app.DEV, 'the link is kept');
  assert.ok(view.src, 'the picture is there');
});

// ---- Read all and Hide in this browser (ORCH-6215) ----
// A relay with two workspaces, one open question of each, and a feed; it keeps the mutes and the read marks it is sent.
function twoWs({ lines = 3, mutes = {} } = {}) {
  const at = (n) => new Date(Date.now() - 86400e3 + n * 1000).toISOString();
  const s = { mutes: { ...mutes }, marks: [], down: false, off: false, news: [], extra: [] };
  const item = (ws, n) => ({ cursor: 'c' + n, message: { schema: 'orch.msg/2', id: `m_${ws}_${n}`, from: ws, to: 'person', chat: 'chat_' + ws, seq: n, created_at: at(n), kind: 'message', subtype: 'text', summary: 'line ' + n } });
  const feed = [...Array.from({ length: lines }, (_, i) => item('ws_a', i + 1)), item('ws_b', 1)];
  const wsItem = (id, name) => ({ id, name, last_seen: new Date().toISOString(), muted_until: s.mutes[id] || null });
  s.net = relay((p, o) => {
    if (s.off) throw new TypeError('no connection');
    const m = o.method || 'GET';
    if (p === '/v1/phone/workspaces') return json(200, [wsItem('ws_a', 'Altyca'), wsItem('ws_b', 'Berg')]);
    if (p.startsWith('/v1/phone/workspaces/') && m === 'PATCH') { const id = p.split('/').pop(); s.mutes[id] = JSON.parse(o.body).muted_until; return json(200, wsItem(id, id)); }
    if (p === '/v1/phone/questions') return json(200, ['ws_a', 'ws_b'].map((w) => ({ message: { id: 'm_q_' + w, from: w, created_at: at(1), body: { text: s.words || 'Which one?' } } })).concat(s.more || []));
    if (p.startsWith('/v1/phone/updates')) return json(200, { items: ['ws_a', 'ws_b'].map((w) => ({ workspace: w, ticket: 't_1', key: 'K-1', title: 'Laptops', at: at(1), text: 'x', ticket_view: (s.views || {})[w] })) });
    if (p === '/v1/phone/settings') return json(200, { ticket_news: s.news });
    if (p.startsWith('/v1/phone/tickets/')) { s.news = []; return json(200, { ticket_news: [] }); }
    if (p === '/v1/feed/messages') { if (s.down) return json(503, {}); s.marks.push(JSON.parse(o.body)); return json(200, {}); }
    if (p.startsWith('/v1/feed?')) return json(200, { items: feed.concat(s.extra), more: false });
  });
  s.item = item;
  return s;
}
const HERE = 'orch.app.here';
const press = (app, d) => app.moreClick({}, {}, d);

test('Hide in this browser: gone from Chats, Tickets and Needs you, silent, and back after a new start only by Show', async () => {
  const s = twoWs(), local = {};
  let { app } = await signedIn({ net: s.net, local });
  assert.match(app.chatsHtml(), /Altyca/);
  assert.strictEqual(app.needsItems().length, 2);
  press(app, { hideHere: 'ws_a' });
  assert.doesNotMatch(app.chatsHtml(), /Altyca/);
  assert.strictEqual(app.needsItems().length, 1, 'Needs you and its badge');
  assert.deepStrictEqual([...app.ticketsShown().map((t) => t.ws)], ['ws_b']);
  assert.match(app.hiddenHereHtml(), /1 hidden in this browser/);
  await settle(() => s.mutes.ws_a === 'forever', 'the relay sends this browser nothing of it');
  assert.strictEqual(s.mutes.ws_b, undefined);

  s.extra = [s.item('ws_a', 99)]; // a new message, and the page is opened again
  ({ app } = await signedIn({ net: s.net, local }));
  await settle(() => app.F.ids.has('m_ws_a_99'), 'the new message');
  assert.doesNotMatch(app.chatsHtml(), /Altyca/, 'a new message does not bring it back');
  press(app, { showHere: 'ws_a' });
  assert.match(app.chatsHtml(), /Altyca/);
  assert.strictEqual(app.hiddenHereHtml(), '');
  await settle(() => s.mutes.ws_a === null && !(HERE in local), 'it rings again and nothing is kept');
});

test('Hide in this browser: the mute from before comes back, and without a connection it follows later', async () => {
  const s = twoWs({ mutes: { ws_a: 'forever' } });
  const { app } = await signedIn({ net: s.net });
  press(app, { hideHere: 'ws_a' }); press(app, { showHere: 'ws_a' });
  await settle(() => !Object.keys(app.H.restoring).length, 'told');
  assert.strictEqual(s.mutes.ws_a, 'forever', 'it was muted before');
  s.off = true;
  press(app, { hideHere: 'ws_b' });
  assert.doesNotMatch(app.chatsHtml(), /Berg/, 'hidden at once');
  await app.hereSync();
  assert.strictEqual(s.mutes.ws_b, undefined);
  s.off = false;
  await app.refresh();
  await settle(() => s.mutes.ws_b === 'forever', 'the silence follows');
});

test('the last workspace hidden leaves the way back open, and nothing breaks', async () => {
  const { app } = await signedIn({ net: twoWs().net });
  press(app, { hideHere: 'ws_a' }); press(app, { hideHere: 'ws_b' });
  assert.match(app.chatsHtml(), /All workspaces are hidden in this browser/);
  assert.match(app.hiddenHereHtml(), /<details[^>]* open/);
  assert.match(app.hiddenHereHtml(), /data-show-here="ws_a"[\s\S]*data-show-here="ws_b"/);
  press(app, { toastUndo: '' }); // the Undo of the last one
  assert.match(app.chatsHtml(), /Berg/);
});

test('hiding the open chat opens no other one: that would read it', async () => {
  const { app } = await signedIn({ net: twoWs().net });
  app.V.kind = 'chat'; app.V.id = 'ws_a'; app.render();
  press(app, { hideHere: 'ws_a' });
  app.render();
  assert.strictEqual(app.V.kind, null);
});

test('sign-out forgets what was hidden here', async () => {
  const local = {}, { app } = await signedIn({ net: twoWs().net, local });
  press(app, { hideHere: 'ws_a' });
  assert.match(local[HERE], /ws_a/);
  app.cut();
  assert.ok(!(HERE in local));
  assert.strictEqual(Object.keys(app.H.hidden).length, 0);
});

test('Read all: 1,000 messages read at once, told to the other devices only when Undo is over', async () => {
  const s = twoWs({ lines: 1000 }), local = {};
  const { app } = await signedIn({ net: s.net, local, tab: 'start' }) /* no chat opens (and is read) by itself */;
  await settle(() => app.unreadOf('ws_a', null) === 1000 && !app.F.filling, 'the feed');
  const t0 = performance.now();
  press(app, { readAll: 'ws_a' });
  assert.ok(performance.now() - t0 < 1000, 'under a second');
  assert.strictEqual(app.unreadOf('ws_a', null), 0);
  assert.strictEqual(app.unreadOf('ws_b', null), 1, 'only this workspace');
  await app.hereSync();
  assert.strictEqual(s.marks.length, 0, 'nobody hears of it while Undo is there');
  press(app, { toastUndo: '' });
  assert.strictEqual(app.unreadOf('ws_a', null), 1000, 'Undo');

  press(app, { readAll: 'ws_a' });
  app.readUndoEnd(); s.down = true; await app.hereSync();
  assert.match(local[HERE], /chat_ws_a/, 'a busy relay: it waits here, over a restart too');
  assert.strictEqual(app.unreadOf('ws_a', null), 0);
  s.down = false; await app.hereSync();
  assert.deepStrictEqual(s.marks.map((m) => [m.to, m.subtype, m.state.read_up_to]), [['ws_a', 'read', 1000]]);
  assert.strictEqual(app.unreadOf('ws_a', null), 0);
  assert.deepStrictEqual(JSON.parse(local[HERE]).marks, {}, 'nothing is left to tell');
});

test('Undo of Read all puts the keyboard back on the row', async () => {
  const s = twoWs(), { app, one } = await signedIn({ net: s.net, tab: 'start' });
  await settle(() => app.unreadOf('ws_a', null) === 3, 'the feed');
  press(app, { readAll: 'ws_a' });
  let there = 0; one('[data-place-menu="ws_a"] > summary').focus = () => { there++; };
  press(app, { toastUndo: '' });
  assert.strictEqual(there, 1);
});

test('Read all: a line that comes later is new again', async () => {
  const s = twoWs(), { app } = await signedIn({ net: s.net, tab: 'start' });
  await settle(() => app.unreadOf('ws_a', null) === 3, 'the feed');
  press(app, { readAll: 'ws_a' });
  s.extra = [s.item('ws_a', 7)];
  await app.refresh();
  await settle(() => app.unreadOf('ws_a', null) === 1, 'only the new one counts');
});

// ---- Read all and Mark as read empty Needs you (ORCH-6352) ----
test('Read all takes the open questions out of Needs you and its number, and Undo brings them back', async () => {
  const s = twoWs(), local = {}, { app } = await signedIn({ net: s.net, local, tab: 'start' });
  await settle(() => app.unreadOf('ws_a', null) === 3, 'the feed');
  assert.match(app.chatsHtml(), /Needs you 1[\s\S]*Needs you 1/);
  press(app, { readAll: 'ws_a' });
  assert.deepStrictEqual([...app.needsItems().map((x) => x.q.message.id)], ['m_q_ws_b'], 'the list, the red number and the icon');
  assert.strictEqual((app.chatsHtml().match(/Needs you 1/g) || []).length, 1, 'the row of the workspace');
  assert.match(app.needsHtml(), /1 read, still open/);
  assert.strictEqual(app.D.questions.length, 2, 'nothing is answered');
  press(app, { toastUndo: '' });
  assert.strictEqual(app.needsItems().length, 2);
  assert.doesNotMatch(app.needsHtml(), /still open/);
});

test('Read all works when only a question is left, and it stays read after a new start', async () => {
  const s = twoWs({ lines: 0 }), local = {};
  let { app } = await signedIn({ net: s.net, local, tab: 'start' });
  assert.strictEqual(app.unreadOf('ws_a', null), 0);
  assert.match(app.chatsHtml(), /data-read-all="ws_a"/, 'the menu offers it');
  press(app, { readAll: 'ws_a' });
  assert.strictEqual(app.needsItems().length, 1);
  assert.doesNotMatch(app.chatsHtml(), /data-read-all="ws_a"/);
  ({ app } = await signedIn({ net: s.net, local, tab: 'start' }));
  assert.strictEqual(app.needsItems().length, 1, 'kept');
  s.words = 'Which one, really?';
  await app.refresh();
  assert.strictEqual(app.needsItems().length, 2, 'a changed question comes back');
  press(app, { readAll: 'ws_a' });
  s.more = [{ message: { id: 'm_q_new', from: 'ws_a', ticket: 't_1', created_at: new Date().toISOString(), body: { text: 'And the colour?' } } }];
  await app.refresh();
  assert.ok(app.needsItems().some((x) => x.q.message.id === 'm_q_new'), 'a new question comes back');
  app.cut();
  assert.ok(!(HERE in local), 'sign-out forgets it');
});

test('Mark as read is one ticket; opening a ticket never takes its question off the list', async () => {
  const s = twoWs(), { app, toasts } = await signedIn({ net: s.net, tab: 'start' });
  s.more = [{ message: { id: 'm_q_t', from: 'ws_a', ticket: 't_1', created_at: new Date().toISOString(), body: { text: 'Blue or red?', options: ['Blue', 'Red'] } } }];
  await app.refresh();
  assert.strictEqual(app.needsItems().length, 3);
  app.V.kind = 'ticket'; app.V.id = 'ws_a/t_1'; app.render(); await tick(30);
  assert.strictEqual(app.needsItems().length, 3, 'looked at, not answered: it stays');
  assert.match(app.needsHtml(), /data-mark-read="ws_a\/t_1"/);
  press(app, { markRead: 'ws_a/t_1' });
  assert.deepStrictEqual([...app.needsItems().map((x) => x.q.message.id)].sort(), ['m_q_ws_a', 'm_q_ws_b'], 'the workspace\'s other question stays');
  assert.match(toasts[toasts.length - 1], /Laptops is read. Nothing was answered./);
  const t = app.ticketsShown().find((x) => x.id === 'ws_a/t_1');
  assert.strictEqual(t.status, 'needs', 'the question is still open on the ticket');
  assert.strictEqual(t.read, true);
  press(app, { toastUndo: '' });
  assert.strictEqual(app.needsItems().length, 3);
  press(app, { markRead: 'ws_a/' }); // the question of the workspace's own chat
  assert.ok(!app.needsItems().some((x) => x.q.message.id === 'm_q_ws_a'));
});

// ---- the filter of Tickets (ORCH-6353) ----
test('Tickets: the filter thins out the list, stays after a new start, and an empty list goes back in one tap', async () => {
  const s = twoWs(), local = {};
  s.views = { ws_b: { title: 'Laptops', status: 'dropped' } };
  let { app } = await signedIn({ net: s.net, local, tab: 'start' });
  const opened = (h) => [...h.matchAll(/data-open-ticket="([^"]+)"/g)].map((m) => m[1]).sort();
  assert.deepStrictEqual(opened(app.ticketsHtml()), ['ws_a/t_1', 'ws_b/t_1']);
  press(app, { ticketShow: 'active' });
  assert.deepStrictEqual(opened(app.ticketsHtml()), ['ws_a/t_1'], 'Won\'t do is not active');
  ({ app } = await signedIn({ net: s.net, local, tab: 'start' }));
  assert.deepStrictEqual(opened(app.ticketsHtml()), ['ws_a/t_1'], 'the choice is the default now');
  assert.match(app.ticketsHtml(), /data-ticket-show="active" aria-pressed="true"/);
  press(app, { ticketWs: 'ws_b' });
  assert.deepStrictEqual(opened(app.ticketsHtml()), []);
  assert.match(app.ticketsHtml(), /The filter Active · Berg hides 2 tickets\./);
  press(app, { ticketShowAll: '' });
  assert.deepStrictEqual(opened(app.ticketsHtml()), ['ws_a/t_1', 'ws_b/t_1']);
  assert.ok(!(HERE in local), 'nothing is kept for All');
  press(app, { ticketWs: 'ws_a' }); press(app, { ticketWs: 'ws_b' });
  assert.strictEqual(opened(app.ticketsHtml()).length, 2, 'several');
  press(app, { ticketWs: 'ws_a' }); press(app, { hideHere: 'ws_b' });
  assert.deepStrictEqual(opened(app.ticketsHtml()), ['ws_a/t_1'], 'the one picked is hidden here: it filters nothing, and it is not listed');
});

// ---- an answered result leaves a line in the ticket chat (ORCH-6358) ----
test('Accept and a change request stand in the ticket chat, once, also after a new start; sign-out forgets them', async () => {
  const s = twoWs(), local = {}, at = new Date(Date.now() + 60000).toISOString(); // the computer's clock is a minute ahead
  const round = (n, ticket) => ({ message: { id: 'm_r' + n, from: 'ws_a', ticket, created_at: at, body: { question_id: 'review-' + n, text: 'Is this done?', options: ['accept', 'changes'], review: true, digest: 'd'.repeat(64) } } });
  s.more = [round(1, 't_1')];
  let { app } = await signedIn({ net: s.net, local, tab: 'start' });
  await app.refresh();
  const show = async (a) => { a.V.kind = 'ticket'; a.V.id = 'ws_a/t_1'; a.render(); await tick(30); return a.ticketPane(a.D.tickets.find((t) => t.id === 'ws_a/t_1'), a.D.ws.find((w) => w.id === 'ws_a')); };
  assert.match(await show(app), /class="card pad attention x-review"/, 'the result waits');
  await app.answerQ('m_r1', { answer: 'Send back', verdict: { verdict: 'talk', digest: 'd'.repeat(64), note: { words: { text: 'Make the <b>heading blue' } } } }, 'Ask for changes');
  s.more = [];
  const count = (h, re) => (h.match(re) || []).length;
  let h = await show(app);
  assert.strictEqual(count(h, /thread-line-text">Make the &lt;b&gt;heading blue/g), 1, 'my words, as my message');
  assert.strictEqual(count(h, /x-review/g), 0, 'and not a second time as a card');
  s.more = [round(2, 't_1')]; await app.refresh();
  assert.match(await show(app), /class="card pad attention x-review"/, 'the next round waits again');
  await app.answerQ('m_r2', { answer: 'Looks good', verdict: { verdict: 'ok', digest: 'd'.repeat(64) } }, 'Looks good');
  s.more = [];
  ({ app } = await signedIn({ net: s.net, local, tab: 'start' }));
  h = await show(app);
  assert.strictEqual(count(h, /class="sys-line">You accepted this · /g), 1, 'after a new start too');
  assert.strictEqual(count(h, /heading blue/g), 1);
  assert.ok(h.indexOf('heading blue') < h.indexOf('You accepted this'), 'in the order they were said');
  app.cut();
  assert.ok(!('orch.app.reviewed' in local), 'sign-out forgets them');
});
test('an answered result of the feed: my line or my words once, the card says it no second time, somebody else\'s answer stays on the card', async () => {
  const { app } = await signedIn({ net: twoWs().net, tab: 'start' });
  await app.refresh();
  const { F, DEV } = app, at = '2026-12-27T08:00:00Z', chat = 'c_' + '1'.repeat(16);
  const ask = (id) => ({ schema: 'orch.msg/2', id, from: 'ws_a', to: 'person', chat, ticket: { id: 't_1', owner: 'ws_a' }, created_at: at, kind: 'request', subtype: 'review', summary: 'Is this done?', request: { options: [{ id: 'accept', label: 'accept' }, { id: 'changes', label: 'changes' }], respondents: ['human:owner'] }, body: { review: true } });
  const answer = (id, of, from, a) => ({ schema: 'orch.msg/2', id, from, to: 'ws_a', chat, ticket: { id: 't_1', owner: 'ws_a' }, created_at: '2026-12-27T08:05:00Z', kind: 'message', subtype: 'answer', reply_to: of, summary: 'x', answer: a });
  const settled = (of, from) => F.states.set(of, [{ relay: true, state: { of, value: 'answered', rev: 1, where: 'browser', by: 'human:' + from } }]);
  F.rows.push(ask('m_v1'), answer('m_a1', 'm_v1', DEV.id, { option: 'accept', label: 'accept' }), ask('m_v2'), answer('m_a2', 'm_v2', DEV.id, { option: 'changes', label: 'changes', text: 'Use the new price' }),
    ask('m_v3'), answer('m_a3', 'm_v3', 'ph_other', { option: 'accept', label: 'accept' }));
  settled('m_v1', DEV.id); settled('m_v2', DEV.id); settled('m_v3', 'ph_other');
  const h = app.ticketPane(app.D.tickets.find((t) => t.id === 'ws_a/t_1'), app.D.ws.find((w) => w.id === 'ws_a')), count = (re) => (h.match(re) || []).length;
  assert.strictEqual(count(/class="sys-line">You accepted this · /g), 1);
  assert.strictEqual(count(/thread-line-text">Use the new price/g), 1);
  assert.strictEqual(count(/data-settled=/g), 1, 'only the card somebody else answered says so');
  assert.strictEqual(count(/data-item="m_v[123]"/g), 3, 'the cards stay: they name the result');
});
test('an answer is kept when the list is read again meanwhile, and a second tab takes nothing away', async () => {
  const s = twoWs(), local = {};
  const round = (n) => ({ message: { id: 'm_r' + n, from: 'ws_a', ticket: 't_1', created_at: '2026-12-27T08:00:00Z', body: { question_id: 'review-' + n, text: 'Is this done?', options: ['accept', 'changes'], review: true } } });
  s.more = [round(1), round(2)];
  const one = (await signedIn({ net: s.net, local, tab: 'start' })).app; await one.refresh();
  const two = (await signedIn({ net: s.net, local, tab: 'start' })).app; await two.refresh();
  const sending = one.answerQ('m_r1', { answer: 'accept' }, 'Accept'); one.D.questions = []; await sending;
  await two.answerQ('m_r2', { answer: 'accept' }, 'Accept');
  assert.deepStrictEqual(Object.keys(JSON.parse(local['orch.app.reviewed']).answers).sort(), ['m_r1', 'm_r2']);
});
test('a choice on a draft is no line of the chat, and "changes" without words says nothing', () => {
  const { reviewSaid } = require(path.join(WEB, 'app/rules.js'));
  assert.strictEqual(reviewSaid({ question_id: 'q1' }, { answer: 'accept' }), undefined);
  assert.strictEqual(reviewSaid({ review: true }, { answer: 'changes' }), undefined);
  assert.strictEqual(reviewSaid({ review: true }, { answer: ' Accept ' }), null);
  assert.strictEqual(reviewSaid({ review: true }, { answer: 'Rename Y too' }), 'Rename Y too');
});

test('relay admin page: stopping one old browser link says "1 old browser link stopped"', async () => {
  const line = (/^async function stopOldLinks\(\)\{.*\}$/m.exec(read('portal.html')) || [])[0];
  assert.ok(line, 'portal.html has stopOldLinks on one line');
  const said = (stopped) => new Promise((ok, no) => {
    vm.runInNewContext(line + '\nstopOldLinks().catch(no);', { confirmDialog: async () => true, api: async () => ({ stopped }), toast: ok, route: async () => {}, oldLinks: {}, no });
  });
  assert.strictEqual(await said(1), '1 old browser link stopped');
  assert.strictEqual(await said(3), '3 old browser links stopped');
  assert.strictEqual(await said(0), '0 old browser links stopped');
});

// ---- the full test of 28 Dec (ORCH-6537) ----
test('a shared computer: Not now on the install row takes it away, and nothing is kept for the next person', async () => {
  const local = {};
  const { app } = await signedIn({ local, net: relay() });
  app.setShared(true); app.V.installPrompt = { prompt() {} };
  assert.match(app.installRow(), /Install orch on this device/);
  app.installDismiss();
  assert.strictEqual(app.installRow(), '', 'the click does something');
  assert.ok(!Object.keys(local).some((k) => /install/.test(k)), 'a shared computer keeps nothing');
});

test('a picture that failed on a bad line comes once the line is back; one that is gone is not asked for again', async () => {
  let bad = true;
  const asked = (id) => calls.filter((c) => c.path === '/v1/phone/blobs/' + id).length;
  const { app, calls } = await signedIn({ net: relay((p) => {
    if (p === '/v1/phone/blobs/b_gone') return json(404, {});
    if (p.startsWith('/v1/phone/blobs/')) { if (bad) throw new TypeError('Failed to fetch'); return file(); }
    return null;
  }), blobAgain: 10 });
  app.blobUrl('b_pic'); app.blobUrl('b_gone');
  await settle(() => app.blobUrl('b_pic') === null && app.blobUrl('b_gone') === null, 'both failed');
  bad = false;
  await settle(() => /^blob:/.test(app.blobUrl('b_pic') || ''), 'the picture is there without a reload');
  await tick(60);
  assert.strictEqual(asked('b_gone'), 1, 'the relay said it is gone: asked once');
  bad = true; app.blobUrl('b_later'); await settle(() => app.blobUrl('b_later') === null, 'failed');
  app.blobsDrop(); await tick(5); const n = asked('b_later'); await tick(80);
  assert.strictEqual(asked('b_later'), n, 'after the sign-out nothing is asked for any more');
});

test('a group shows the files: one I sent without words, before and after the host has it, and one the host shared', async () => {
  const host = 'ws_aaaaaaaaaa', ticket = 't_grp001', at = '2026-12-28T10:00:00Z';
  const members = [{ ws: host, name: 'Depot four' }, { ws: 'ws_bbbbbbbbbb', name: 'Depot five' }];
  const g = (seq, id, body) => ({ message: { id, from: host, to: 'phones', type: 'text', ticket, created_at: at, body: { group: { id: 'grp_' + ticket, host, title: 'Launch', members, seq }, ...body } } });
  const mine = (id, body) => ({ message: { id, from: 'ph_web1', to: host, type: 'text', ticket, created_at: at, body } });
  const { app } = await signedIn({ net: relay((p) => (p.startsWith('/v1/phone/blobs/') ? file() : null)) });
  const names = { [host]: 'Depot four', ws_bbbbbbbbbb: 'Depot five' };
  const flyer = [{ blob_id: 'b_0000000000000001', name: 'flyer.pdf', size: 2048, mime: 'application/pdf' }];
  const list = { blob_id: 'b_0000000000000002', name: 'prices.csv', size: 900, kind: 'file', title: 'Prices' };
  const draw = (items) => { app.D.messages = items; return app.groupPane(app.groupsOf(items, names, ['ph_web1'])[0]); };
  const first = g(1, 'm_1', { text: 'We can print it.', by: 'ws_bbbbbbbbbb' });
  assert.match(draw([first, mine('m_f', { text: '', attachments: flyer })]), /flyer\.pdf/, 'a file without words is not an empty bubble');
  assert.strictEqual(draw([first, mine('m_l', { load: true })]).includes('msg-row mine'), false, 'a ticket opened on one of my devices is no empty bubble');
  const echoed = draw([first, mine('m_g', { text: 'The flyer', attachments: flyer }), g(2, 'm_2', { text: 'The flyer', by: 'you', via: 'phone', phone: 'ph_web1', echo_of: 'm_g', origin: { id: 'm_g', from: 'ph_web1', at }, update: { kind: 'note' } })]);
  assert.strictEqual(echoed.split('The flyer').length - 1, 1, 'my text stands once');
  assert.match(echoed, /flyer\.pdf/, 'and keeps its file once the host has it');
  const shared = draw([first, g(2, 'm_3', { text: 'Prices', by: 'ws_bbbbbbbbbb', update: { kind: 'note' }, ticket_view: { title: 'Launch', attachments: [list, { ...list, blob_id: 'b_0000000000000003', name: 'other.csv' }] }, shared_files: [list.blob_id] })]);
  assert.match(shared, /prices\.csv/, 'a file shared with the group stands in it');
  assert.doesNotMatch(shared, /other\.csv/, 'only the shared one');
});

test('a redraw gives the keyboard back to the button it was on', async () => {
  const { app, ctx } = await signedIn({ net: relay() });
  const on = (dataset, more = {}) => ({ id: '', name: '', dataset, tagName: 'BUTTON', closest: () => null, matches: () => false, ...more });
  const found = []; let got = 0;
  const root = { querySelectorAll: (s) => { found.push(s); return [{ focus() { got += 1; } }]; }, querySelector: () => null };
  ctx.document.activeElement = on({ openChat: 'ws_a' });
  app.keepFocus(root)();
  assert.strictEqual(got, 1); assert.strictEqual(found.pop(), 'button[data-open-chat="ws_a"]');
  ctx.document.activeElement = on({});
  assert.strictEqual(app.keepFocus(root), null, 'a button nothing tells apart is not guessed');
});

test('full test: in the list after @ the arrow keys move the mark and Enter takes the marked name', () => {
  const src = read('app/more.js'), from = src.indexOf('  function mentionMark('), to = src.indexOf('  function mentionPick(');
  assert.ok(from > 0 && to > from, 'the list knows the arrow keys');
  const names = ['ws_a', 'ws_b', 'ws_c'].map((ws, i) => ({ id: 'b-mention-' + i, dataset: { mention: ws }, a: { 'aria-selected': String(i === 0) },
    getAttribute(k) { return this.a[k] ?? null; }, setAttribute(k, v) { this.a[k] = v; } }));
  const box = { querySelectorAll: () => names }, input = { a: {}, setAttribute(k, v) { this.a[k] = v; }, removeAttribute(k) { delete this.a[k]; } };
  const picked = [];
  let open = true;
  const key = vm.runInNewContext(`(${'function'} () { ${src.slice(from, to)} return mentionKey; })()`, { $: () => (open ? box : null), mentionPick: (ws) => picked.push(ws) });
  let stopped = 0;
  const press = (k) => key({ key: k, target: input, preventDefault: () => { stopped++; } });
  press('ArrowDown'); press('ArrowDown'); press('ArrowDown'); press('ArrowUp');
  assert.deepStrictEqual(names.map((n) => n.a['aria-selected']), ['false', 'false', 'true'], 'round the end and back');
  assert.strictEqual(input.a['aria-activedescendant'], 'b-mention-2', 'a screen reader hears the marked name');
  press('Enter');
  assert.deepStrictEqual(picked, ['ws_c']);
  assert.strictEqual(stopped, 5);
  press('x'); open = false; press('ArrowDown'); press('Enter');
  assert.strictEqual(stopped, 5, 'without the list the keys do what they always do');
});
