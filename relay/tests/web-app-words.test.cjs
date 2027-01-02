// The web app loses no word a person typed (ORCH-5839, ORCH-5840, ORCH-5784), with no browser: the page script the
// relay joins into /app/app.js (api.rs app_js) runs here against a small stand-in for the page, the network and the
// browser's stores. The same with a real browser and relay: browser-page/badline.mjs.
// Run: node --test relay/tests/web-app-words.test.cjs
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const read = (f) => fs.readFileSync(path.join(__dirname, '..', 'web', 'app', f), 'utf8');
const PARTS = ['core', 'data', 'feed', 'cards-v2', 'cards', 'signin', 'screens', 'more', 'offline', 'main']; // api.rs app_js()
const SRC = `${read('rules.js')}\n;\n(function () {\n'use strict';\n${PARTS.map((p) => read(p + '.js')).join('\n')}
;window.__app = { P, D, V, go, bubble, composerHtml, lines, outboxFlush, reachable, redraw, refresh };\n})();\n`;
// The pages' own timers end with the tests; else Node would wait for them for ever.
const timers = new Set();
let over = false;
test.after(() => { over = true; for (const id of timers) clearTimeout(id); });
const tick = (ms = 5) => new Promise((r) => setTimeout(r, ms));
const settle = async (until, what) => { for (let i = 0; i < 400; i++) { if (until()) return; await tick(); } assert.fail('waited too long for: ' + what); };

function el() {
  return { hidden: false, dataset: {}, style: { setProperty() {} }, classList: { toggle() {}, add() {}, remove() {} }, elements: { text: { value: '' } },
    innerHTML: '', textContent: '', value: '', scrollTop: 0, scrollHeight: 0, clientHeight: 0, offsetHeight: 0, firstChild: null, open: false,
    addEventListener() {}, setAttribute() {}, removeAttribute() {}, getAttribute: () => null, focus() {}, close() {}, showModal() {}, reset() {},
    contains: () => false, matches: () => false, closest: () => null, replaceWith() {}, remove() {}, appendChild() {},
    querySelector: () => el(), querySelectorAll: () => [] };
}
const store = (kept) => ({ getItem: (k) => (k in kept ? kept[k] : null), setItem: (k, v) => { kept[k] = String(v); }, removeItem: (k) => { delete kept[k]; } });
function idb(kept, disk) { // disk: a write to the browser's store takes as long as this promise
  return { deleteDatabase(n) { delete kept[n]; },
    open(name) {
      const m = (kept[name] = kept[name] || new Map());
      const st = { get: (k) => ({ result: m.get(k) }), getAll: () => ({ result: [...m.values()] }), put: (v, k) => { m.set(k, structuredClone(v)); return { result: k }; }, delete: (k) => { m.delete(k); return {}; }, clear: () => { m.clear(); return {}; } };
      const db = { createObjectStore() {}, close() {}, transaction: (_, mode) => { const tx = { objectStore: () => st }; const done = () => setImmediate(() => tx.oncomplete && tx.oncomplete()); if (mode === 'readwrite' && disk) disk().then(done); else done(); return tx; } };
      const r = { result: db }; setImmediate(() => r.onsuccess && r.onsuccess()); return r;
    } };
}
// One page load. The page's own waits run 100 times faster (15 s = 150 ms). `ahead`: how far this device's clock is off.
function load({ net, local = {}, kept = {}, ahead = 0, disk }) {
  const toasts = [], byId = {}, on = {};
  const one = (k) => (byId[k] = byId[k] || el());
  let shown = '';
  Object.defineProperty(one('.toasts'), 'innerHTML', { get: () => shown, set: (v) => { shown = v; if (v) toasts.push(v.replace(/<[^>]+>/g, '')); } });
  class Clock extends Date { constructor(...a) { if (a.length) super(...a); else super(Date.now() + ahead); } static now() { return Date.now() + ahead; } }
  const rec = { stopped: 0, all: [], jump: (ms) => { ahead += ms; } };
  class MediaRecorder { constructor() { rec.all.push(this); } static isTypeSupported() { return true; } start() {} stop() { rec.stopped += 1; setImmediate(() => { this.ondataavailable({ data: new Blob(['x']) }); this.onstop(); }); } }
  const ctx = {
    console, TextEncoder, TextDecoder, URL, URLSearchParams, Blob, AbortController, atob, btoa, crypto: globalThis.crypto, MediaRecorder, Date: Clock,
    document: { body: el(), hidden: false, activeElement: null, querySelector: one, querySelectorAll: () => [], getElementById: one, createElement: () => el(), addEventListener(t, f) { (on[t] = on[t] || []).push(f); } },
    localStorage: store(local), sessionStorage: store({}),
    location: { hash: '', pathname: '/app', search: '', host: 'relay.test', assign() {} }, history: { replaceState() {} },
    navigator: { userAgent: 'node', maxTouchPoints: 0, onLine: true, mediaDevices: { getUserMedia: async () => ({ getTracks: () => [] }) } },
    indexedDB: idb(kept, disk), matchMedia: () => ({ matches: false, addEventListener() {} }), CSS: { escape: String }, isSecureContext: true,
    addEventListener() {}, removeEventListener() {},
    setTimeout: (fn, ms) => { if (over) return 0; const id = setTimeout(fn, ms / 100); timers.add(id); return id; }, clearTimeout, setInterval: () => ({}), clearInterval() {},
    fetch: (p, o = {}) => new Promise((ok, no) => { if (o.signal) o.signal.addEventListener('abort', () => no(new DOMException('stopped', 'AbortError'))); Promise.resolve().then(() => net(p, o)).then(ok, no); }),
  };
  ctx.window = ctx;
  vm.runInNewContext(SRC, ctx);
  const submit = (kind, elements, more = {}) => { const f = { ...el(), matches: (s) => s === kind, elements, ...more }; return Promise.all(on.submit.map((h) => h({ target: f, preventDefault() {} }))); };
  return { app: ctx.__app, toasts, one, submit, rec, on, state: () => ctx.document.body.dataset.state };
}
const said = (o) => { try { return JSON.parse(typeof o.body === 'string' ? o.body : new TextDecoder().decode(o.body)); } catch (_) { return {}; } };
const ME = { kind: 'web', device: 'ph_web1', name: 'Chrome', person: 'Anna', shared: false, has_key: false, workspaces: [], push_key: 'AAAA', push_on: false };
const WS = [{ id: 'ws_a', name: 'Offer desk' }, { id: 'ws_b', name: 'Front desk' }];
// A relay that keeps the right time, says it on every answer and takes a write only with a proof made at that time.
function relay({ me = {}, send } = {}) {
  const r = { texts: [], tries: 0, hang: false };
  const json = (status, body) => ({ ok: status < 300, status, headers: new Headers({ Date: new Date().toUTCString() }), json: async () => body, body: null });
  const fresh = (t) => Math.abs(Number(t) - Date.now() / 1000) <= 300;
  r.net = async (p, o) => {
    if (p === '/app/me') return json(200, { ...ME, ...me });
    if (p === '/app/key') return fresh(said(o).t) ? json(200, {}) : json(422, { error: 'invalid', message: 'The time is wrong.' });
    if (p === '/app/signout') return json(200, {});
    if (p === '/v1/feed/live') return json(503, {});
    if (p.startsWith('/v1/feed')) return json(200, { items: [], more: false });
    if (p === '/v1/phone/workspaces') return json(200, { items: WS.map((w) => ({ ...w, last_seen: new Date().toISOString() })) });
    if ((o.method || 'GET') === 'GET') return json(200, { items: [] });
    if (!fresh(String((o.headers || {})['X-Orch-Proof']).split('.')[0])) return json(403, { error: 'proof_needed', message: 'This browser could not prove it is the one that signed in. Reload the page.' });
    if (p === '/v1/phone/transcribe') return json(200, { text: 'spoken words' });
    if (p === '/v1/phone/blobs') return r.upload ? r.upload(json) : json(200, { blob_id: 'b_1', size: 3, sha256: 'x' });
    if (p !== '/v1/phone/send') return json(200, {});
    r.tries += 1;
    if (r.hang) return new Promise(() => {});
    const own = send && send(said(o), json); if (own) return own;
    r.texts.push(said(o));
    return json(201, { id: 'm_' + r.texts.length });
  };
  return r;
}
const start = async (opts) => { const page = load(opts); await settle(() => page.app.D.loaded, 'the signed-in start'); await tick(20); return page; };
const BOX = '[data-composer] [name=text]';
const write = async (page, ws, words) => { page.app.go('chat', ws); const box = page.one(BOX); box.value = words; await page.submit('[data-composer]', { text: box }); return box; };
const HOUR = 3600e3;

for (const [how, ahead] of [['ahead', HOUR], ['behind', -HOUR]]) {
  test(`a clock an hour ${how}: the text goes out, with the relay's time on it`, async () => {
    const r = relay(), page = await start({ net: r.net, ahead });
    await write(page, 'ws_a', 'order twelve trays');
    await settle(() => r.texts.length === 1, 'the text at the relay');
    const signed = JSON.parse(Buffer.from(r.texts[0].envelope.signed, 'base64url'));
    assert.ok(Math.abs(signed.created_ms - Date.now()) < 60e3, 'signed with the right time');
    assert.ok(page.app.reachable(page.app.D.ws[0]), 'a workspace seen just now is not "not reachable"');
  });
}

test('the relay refuses the time of a proof (the clock just jumped): the text goes out with the time of that answer', async () => {
  let first = true;
  const r = relay({ send: (b, json) => { if (!first) return null; first = false; return json(403, { error: 'proof_needed', message: 'no' }); } });
  const page = await start({ net: r.net });
  await write(page, 'ws_a', 'after the jump');
  await settle(() => r.texts.length === 1, 'the text at the relay');
  assert.strictEqual(r.tries, 2);
});

test('a send that is never answered: the text waits, other chats open and it goes out once by itself', async () => {
  const kept = {}, r = relay(), page = await start({ net: r.net, kept });
  r.hang = true;
  const box = page.one(BOX); write(page, 'ws_a', 'keep these words'); // not awaited: the send hangs
  await settle(() => r.tries === 1, 'the send');
  assert.strictEqual(box.value, '', 'the box is free again');
  const mine = () => page.app.lines(null, 'ws_a').filter((x) => x.text === 'keep these words');
  assert.strictEqual(mine().length, 1);
  assert.match(page.app.bubble(mine()[0]), /Waiting to send/);
  page.app.go('chat', 'ws_b');
  assert.strictEqual(page.app.V.id, 'ws_b', 'another chat opens while it hangs');
  await settle(() => mine()[0].waits, 'the 15 seconds');
  assert.match(page.app.bubble(mine()[0]), /Waits for the connection/);
  assert.strictEqual(kept['orch.relay.outbox'].size, 1, 'a reload keeps it');
  r.hang = false; await page.app.outboxFlush();
  assert.deepStrictEqual(r.texts.map((t) => t.text), ['keep these words']);
  assert.strictEqual(kept['orch.relay.outbox'].size, 0);
  assert.strictEqual(mine().length, 1, 'it stays in the chat until the list has it');
  assert.match(page.app.bubble(mine()[0]), />Sent</);
});

test('the relay took the text but its answer was lost: the chat shows it once, before and after the second try', async () => {
  let lost = true;
  const list = [], r = relay({ send: (b, json) => {
    if (!list.length) list.push({ message: { id: 'm_9', from: ME.device, to: b.to, type: 'text', created_at: new Date().toISOString(), body: { text: b.text } }, client_id: b.client_id });
    return lost ? json(503, { error: 'The relay is busy. Try again.' }) : json(200, { id: 'm_9' });
  } });
  const net = async (p, o) => { const a = await r.net(p, o); return p.startsWith('/v1/phone/messages') ? { ...a, json: async () => ({ items: list }) } : a; };
  const page = await start({ net }), app = page.app;
  await write(page, 'ws_a', 'only once please');
  const mine = () => app.lines(null, 'ws_a').filter((x) => x.text === 'only once please');
  await settle(() => app.P.out[0] && app.P.out[0].waits, 'the lost answer');
  assert.strictEqual(mine().length, 1, 'it waits');
  await app.refresh(); await settle(() => app.D.messages.length, "the relay's list");
  assert.strictEqual(mine().length, 1, 'the relay has it, the outbox still holds it');
  lost = false; await app.outboxFlush(); await settle(() => !app.P.out.length, 'the second try');
  assert.strictEqual(mine().length, 1, 'sent');
});

test('a page loaded again sends the text that hung, also one an older page kept', async () => {
  const old = { cid: 'c1', dev: 'ph_web1', at: Date.now() - 1000, t: 1, to: 'ws_a', ticket: null, text: 'from before', body: JSON.stringify({ to: 'ws_a', client_id: 'c1', text: 'from before', envelope: { sig: 'old' } }), proof: '1.x' };
  const kept = { 'orch.relay.outbox': new Map([['c1', old]]) }, r = relay();
  await start({ net: r.net, kept });
  await settle(() => r.texts.length === 1, 'the kept text');
  assert.strictEqual(r.texts[0].client_id, 'c1');
  assert.notStrictEqual(r.texts[0].envelope.sig, 'old');
});

test('a refused text comes back into the box of its own chat and the page says why', async () => {
  const r = relay({ send: (b, json) => json(403, { error: 'not_allowed', message: 'This phone may not send to that workspace.' }) }), local = {};
  const page = await start({ net: r.net, local });
  await write(page, 'ws_a', 'the offer for Basel');
  page.app.go('chat', 'ws_b');
  await settle(() => page.toasts.length, 'a line that says it');
  assert.match(page.toasts.at(-1), /could not be sent.*the offer for Basel.*may not send to that workspace/);
  assert.match(local['orch.app.drafts'], /the offer for Basel/);
  page.one(BOX).value = '';
  page.app.go('chat', 'ws_a');
  assert.strictEqual(page.one(BOX).value, 'the offer for Basel');
});

for (const shared of [false, true]) {
  test(`typed words are in the box again after another chat${shared ? ', and a shared computer keeps none' : ' and after a reload'}`, async () => {
    const local = {}, r = relay({ me: { shared } }), page = await start({ net: r.net, local });
    const type = (words) => { const box = page.one(BOX); box.value = words; box.matches = (s) => s.includes(BOX); for (const h of page.on.input) h({ target: box }); };
    page.app.go('chat', 'ws_a'); type('half a sentence');
    page.one(BOX).value = ''; page.app.go('chat', 'ws_b'); // a new pane is drawn with an empty box
    assert.strictEqual(page.one(BOX).value, '', 'not in the other chat');
    page.app.go('chat', 'ws_a');
    assert.strictEqual(page.one(BOX).value, 'half a sentence');
    assert.strictEqual('orch.app.drafts' in local, !shared);
    if (shared) return;
    const next = await start({ net: r.net, local }); next.app.go('chat', 'ws_a');
    assert.strictEqual(next.one(BOX).value, 'half a sentence');
  });
}

test('a shared computer: a hanging text waits in the page only', async () => {
  const kept = {}, r = relay({ me: { shared: true } }), page = await start({ net: r.net, kept });
  r.hang = true; await write(page, 'ws_a', 'on the hotel PC');
  await settle(() => page.app.P.out[0] && page.app.P.out[0].waits, 'the 15 seconds');
  assert.ok(!(kept['orch.relay.outbox'] || new Map()).size);
  r.hang = false; await page.app.outboxFlush();
  assert.strictEqual(r.texts.length, 1);
});

test('a picture that goes up says so in its chat and blocks no other', async () => {
  const r = relay(), page = await start({ net: r.net }), app = page.app;
  let up; r.upload = (json) => new Promise((ok) => { up = () => ok(json(200, { blob_id: 'b_1', size: 3, sha256: 'x' })); });
  app.go('chat', 'ws_a'); app.V.staged.push({ file: new Blob(['abc'], { type: 'image/png' }), name: 'a.png', size: 3 });
  const box = page.one(BOX); box.value = 'look';
  const done = page.submit('[data-composer]', { text: box });
  await settle(() => up, 'the upload');
  assert.match(app.composerHtml(app.D.ws[0], null), /Your picture is going up/);
  app.go('chat', 'ws_b');
  assert.strictEqual(app.V.id, 'ws_b');
  assert.doesNotMatch(app.composerHtml(app.D.ws[1], null), /going up|disabled/);
  await write(page, 'ws_b', 'meanwhile'); await settle(() => r.texts.length === 1, 'the text in the other chat');
  up(); await done; await settle(() => r.texts.length === 2, 'the picture');
  assert.strictEqual(r.texts[1].attachments.length, 1);
  assert.strictEqual(r.texts[1].to, 'ws_a');
});

test('files are up and the browser still stores the text: Send pressed again sends nothing twice', async () => {
  let slow = null;
  const r = relay(), page = await start({ net: r.net, disk: () => slow || Promise.resolve() }), app = page.app;
  app.go('chat', 'ws_a'); app.V.staged.push({ file: new Blob(['abc'], { type: 'image/png' }), name: 'a.png', size: 3 });
  const box = page.one(BOX); box.value = 'look';
  let stored; slow = new Promise((ok) => { stored = ok; });
  const first = page.submit('[data-composer]', { text: box });
  await settle(() => app.P.out.length, 'the text in the outbox');
  assert.match(app.composerHtml(app.D.ws[0], null), /type="submit"[^>]* disabled/, 'Send stays off until the box is empty');
  const second = page.submit('[data-composer]', { text: box });
  await tick(20); stored(); await Promise.all([first, second]);
  await settle(() => !app.P.out.length, 'the send'); await tick(20);
  assert.strictEqual(r.texts.length, 1);
  assert.strictEqual(box.value, '');
  assert.doesNotMatch(app.composerHtml(app.D.ws[0], null), /going up|disabled/);
});

test('sent and delivered read differently, as on the iPhone', async () => {
  const { app } = await start({ net: relay().net });
  const word = (x) => app.bubble({ k: 'me', at: new Date().toISOString(), text: 'x', ...x }).replace(/<[^>]+>/g, ' ');
  assert.match(word({}), / Sent /); assert.doesNotMatch(word({}), /Waiting|Delivered/);
  assert.match(word({ delivered: '2026-12-25T00:00:00Z' }), / Delivered /);
});

test('Start ticket promises no helper before the workspace has the text', async () => {
  const r = relay(), page = await start({ net: r.net });
  page.app.go('new');
  await page.submit('[data-new]', { text: { value: 'three laptops', focus() {} } }, { querySelector: (s) => (s.includes('ws') ? { value: 'ws_a' } : { value: '1' }) });
  await settle(() => page.toasts.length && r.texts.length, 'the line');
  assert.match(page.toasts.at(-1), /^Sent to Offer desk\.$/);
  assert.strictEqual(page.app.V.id, 'ws_a');
});

test('Send while it listens ends the recording and writes the words down', async () => {
  const r = relay(), page = await start({ net: r.net }), app = page.app;
  app.go('chat', 'ws_a');
  const mic = { ...el(), dataset: { mic: 'composer' }, closest: () => mic };
  for (const h of page.on.click) h({ target: mic, preventDefault() {} });
  await settle(() => app.V.rec === 'composer', 'listening');
  const box = page.one(BOX); box.value = '';
  await page.submit('[data-composer]', { text: box });
  assert.strictEqual(page.rec.stopped, 1);
  await settle(() => box.value === 'spoken words\n\n(Voice transcript: some words may be misheard.)', 'the words in the box, saying that they were spoken');
  assert.strictEqual(r.texts.length, 0, 'read first, then sent');
});

// ORCH-7056: the relay writes down two minutes at a time; a longer recording goes up in pieces
for (const [how, broken] of [['all written down', null], ['one that never works is marked', [2, 3, 4]], ['also when it is the first', [1, 2, 3]]]) {
  test(`a recording of five minutes goes up in pieces, in order: ${how}`, async () => {
    const r = relay(); let n = 0;
    const net = (p, o) => {
      if (!p.startsWith('/v1/phone/transcribe')) return r.net(p, o);
      n += 1;
      if (broken && broken.includes(n)) return { ok: false, status: 502, headers: { get: () => null }, json: async () => ({ error: 'bad', message: 'Not now.' }) };
      return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({ text: 'part ' + n }) };
    };
    const page = await start({ net }), app = page.app;
    app.go('chat', 'ws_a');
    const mic = { ...el(), dataset: { mic: 'composer' }, closest: () => mic };
    for (const h of page.on.click) h({ target: mic, preventDefault() {} });
    await settle(() => app.V.rec === 'composer', 'listening');
    const box = page.one(BOX); box.value = '';
    const talk = (sec) => { for (let i = 0; i < sec; i += 1) { page.rec.jump(1000); page.rec.all.at(-1).ondataavailable({ data: new Blob(['x']) }); } };
    talk(109); assert.strictEqual(page.rec.all.length, 1);
    talk(191); assert.strictEqual(page.rec.all.length, 3, 'a new piece at the latest after 110 seconds');
    await page.submit('[data-composer]', { text: box });
    await settle(() => box.value.includes('misheard'), 'the words in the box');
    assert.strictEqual(box.value.split('\n\n')[0], !broken ? 'part 1 part 2 part 3' : broken[0] === 2 ? 'part 1 [part missing] part 5' : '[part missing] part 4 part 5');
  });
}

for (const words of ['the plan', '']) {
  test(`a refused send gives the picked file back${words ? ' with its words' : ', also with no words'}`, async () => {
    const r = relay({ send: (b, json) => json(403, { error: 'not_allowed', message: 'This phone may not send to that workspace.' }) });
    const page = await start({ net: r.net }), app = page.app;
    app.go('chat', 'ws_a'); app.V.staged.push({ file: new Blob(['abc'], { type: 'image/png' }), name: 'a.png', size: 3 });
    const box = page.one(BOX); box.value = words;
    await page.submit('[data-composer]', { text: box });
    await settle(() => page.toasts.length, 'a line that says it');
    assert.deepStrictEqual(Array.from(app.V.staged, (s) => s.name), ['a.png']);
    assert.match(page.toasts.at(-1), words ? /A text could not be sent: “the plan”.*It is back in its message box/ : /^A file could not be sent\..*It is back in its message box/);
  });
}

test('signed out by the admin: the page says so, and still says so after a reload', async () => {
  let ended = false;
  const local = {}, r = relay(), net = (p, o) => (ended ? out : r.net(p, o)), page = await start({ net, local });
  const out = { ok: false, status: 401, headers: new Headers(), json: async () => ({}), body: null };
  // the open page notices it first (its live line is refused), then the person loads the page again
  ended = true; await page.app.refresh();
  await settle(() => page.state() === 'cut', 'the open page notices it');
  for (const again of ['the first', 'the second']) {
    const next = load({ net, local });
    await settle(() => next.state(), 'the start');
    assert.strictEqual(next.state(), 'cut', again + ' reload says why');
  }
});

test('signed out by the person: a reload shows the plain sign-in', async () => {
  const local = {}, r = relay(), page = await start({ net: r.net, local });
  const yes = { ...el(), dataset: { signoutYes: '' }, closest: (s) => (s.startsWith('button') ? yes : null) };
  for (const h of page.on.click) h({ target: yes, preventDefault() {} });
  await settle(() => page.state() === 'left', 'the sign-out');
  const next = load({ net: async () => ({ ok: false, status: 401, headers: new Headers(), json: async () => ({}), body: null }), local });
  await settle(() => next.state(), 'the start');
  assert.strictEqual(next.state(), 'signin');
});

// Issue 5907: a new item drew the pane between the press and its release, and the click went nowhere
test('a new item does not draw the page while a button is pressed, only right after, and a lost release holds it no longer than 2 seconds', async () => {
  const page = load({ net: relay().net });
  await settle(() => page.state() === 'app' && page.app.D.loaded, 'the app');
  const list = page.one('#b-list'), fire = (t) => (page.on[t] || []).forEach((h) => h({ target: el() }));
  const drawn = () => list.innerHTML !== 'before';
  await tick(50); // what the start still draws
  list.innerHTML = 'before';
  fire('pointerdown');
  page.app.redraw();
  await tick(100);
  assert.ok(!drawn(), 'drawn during the press');
  fire('pointerup');
  await settle(drawn, 'the drawing after the press');
  list.innerHTML = 'before';
  fire('pointerdown'); // its release never comes (the window lost it)
  page.app.redraw();
  await tick(2300);
  assert.ok(drawn(), 'a lost release stops the drawing for good');
});
