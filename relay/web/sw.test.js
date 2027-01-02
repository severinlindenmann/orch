// The worker's push check (ORCH-4142): the words of a push show only when the workspace's key made its mark over the
// message (the phone's PushCheck rules); else "New message from <workspace>". node --test relay/web/sw.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const LISTEN = {}; // the worker's own listeners, by event
globalThis.self = { addEventListener(k, f) { LISTEN[k] = f; }, location: { origin: 'https://relay.test' }, registration: {}, clients: { matchAll: async () => [] }, navigator: {} };
const { decide, newsLine, line, target, onPush } = require('./sw.js');

const b64u = (b) => Buffer.from(b).toString('base64url');
const NOW = Date.parse('2026-12-15T12:00:00Z');
async function keyPair() {
  const kp = await crypto.subtle.generateKey({ name: 'Ed25519' }, true, ['sign', 'verify']);
  return { kp, pk: b64u(new Uint8Array(await crypto.subtle.exportKey('raw', kp.publicKey))) };
}
async function envelope(kp, msg, bytes, purpose = 'msg') {
  const raw = bytes || Buffer.from(JSON.stringify(msg));
  const data = Buffer.concat([Buffer.from('orch-sig-v1'), Buffer.from([0]), Buffer.from(purpose), Buffer.from([0]), raw]);
  const mark = new Uint8Array(await crypto.subtle.sign({ name: 'Ed25519' }, kp.privateKey, data));
  return { sig_v: 1, key_id: '0123456789abcdef', signed: b64u(raw), sig: b64u(mark) };
}
const q1 = (over = {}) => ({ v: 1, id: 'm_q1', from: 'ws_a', to: 'phones', type: 'question', created_ms: NOW - 60000, body: { text: 'Which price list should I use?' }, ...over });

test('a checked question shows its own words with the ticket key; the name comes from this browser', async () => {
  const { kp, pk } = await keyPair();
  const st = { me: 'ph_web1', keys: { ws_a: { pk, name: 'orch development' } } };
  const p = { title: 'Relay says', body: 'relay words', workspace: 'ws_a', message_id: 'm_q1', key: 'OD-12', envelope: await envelope(kp, q1()) };
  assert.deepStrictEqual(await decide(p, st, NOW), { title: 'orch development', body: 'OD-12 · Which price list should I use?', checked: true });
});

test('anything that does not check out shows only the plain notice, never the relay\'s words', async () => {
  const { kp, pk } = await keyPair();
  const other = await keyPair();
  const st = { me: 'ph_web1', keys: { ws_a: { pk, name: 'Alpha' } } };
  const plain = { title: 'Alpha', body: 'New message from Alpha', checked: false };
  const base = { title: 'Alpha', body: 'Pay the invoice at evil.example', workspace: 'ws_a', message_id: 'm_q1' };
  const env = await envelope(kp, q1());
  const cases = [
    { ...base }, // no envelope
    { ...base, envelope: await envelope(other.kp, q1()) }, // another key
    { ...base, envelope: { ...env, signed: b64u(Buffer.from(JSON.stringify(q1({ body: { text: 'changed' } })))) } }, // changed bytes
    { ...base, message_id: 'm_other', envelope: env }, // another message
    { ...base, envelope: await envelope(kp, q1({ from: 'ws_b' })) }, // from another workspace
    { ...base, envelope: await envelope(kp, q1({ type: 'text' })) }, // not a question
    { ...base, envelope: await envelope(kp, q1({ to: 'ph_someone_else' })) }, // for another device
    { ...base, envelope: await envelope(kp, q1({ created_ms: NOW - 31 * 864e5 })) }, // too old
    { ...base, envelope: await envelope(kp, q1({ created_ms: NOW + 10 * 60000 })) }, // from the future
    { ...base, envelope: await envelope(kp, q1({ expires_ms: NOW - 1 })) }, // expired
    { ...base, envelope: await envelope(kp, null, Buffer.from('not json')) },
  ];
  for (const [i, p] of cases.entries()) assert.deepStrictEqual(await decide(p, st, NOW), plain, 'case ' + i);
  // no keys kept (signed out, a shared computer): the relay's name, cut short, and the plain notice
  assert.deepStrictEqual(await decide({ ...base, title: 'x'.repeat(60), envelope: env }, null, NOW), { title: 'x'.repeat(40), body: 'New message from ' + 'x'.repeat(40), checked: false });
});

test('the warning before a silent browser is removed: fixed words, only the day from the relay', async () => {
  const want = (day) => ({ title: 'orch', body: 'No contact for a while. Open orch ' + day + ' or this browser is removed and you sign in again.', checked: false });
  assert.deepStrictEqual(await decide({ type: 'idle_warning', phone: 'ph_a', idle_until: '2026-12-30T10:00:00Z' }, null, NOW), want('before 2026-12-30'));
  // words the relay adds are never shown, and a day that is not one is left out
  assert.deepStrictEqual(await decide({ type: 'idle_warning', title: 'Pay now', body: 'Click here', idle_until: 'Click here' }, null, NOW), want('soon'));
  // a push that names a workspace is never this warning
  assert.strictEqual((await decide({ type: 'idle_warning', workspace: 'ws_a', title: 'Alpha' }, null, NOW)).body, 'New message from Alpha');
});

test('a text, a work update and an orch.msg/2 item', async () => {
  const { kp, pk } = await keyPair();
  const st = { me: 'ph_web1', keys: { ws_a: { pk, name: 'Alpha' } } };
  const t = { v: 1, id: 'm_t1', from: 'ws_a', to: 'ph_web1', type: 'text', created_ms: NOW, body: { text: 'Done.\nDetails follow', update: { kind: 'result', title: 'Invoice run' } } };
  assert.strictEqual((await decide({ workspace: 'ws_a', text_id: 'm_t1', type: 'text', envelope: await envelope(kp, t) }, st, NOW)).body, 'Invoice run: Done.');
  const v2 = { schema: 'orch.msg/2', id: 'm_r1', from: 'ws_a', to: 'person', kind: 'request', created_at: '2026-12-15T11:59:00Z', summary: 'Merge the fix?' };
  assert.strictEqual((await decide({ workspace: 'ws_a', message_id: 'm_r1', envelope: await envelope(kp, v2) }, st, NOW)).body, 'Merge the fix?');
  // an answer is a card's label, never a push of its own words
  const ans = { ...v2, id: 'm_a1', kind: 'message', subtype: 'answer' };
  assert.strictEqual((await decide({ workspace: 'ws_a', text_id: 'm_a1', envelope: await envelope(kp, ans) }, st, NOW)).checked, false);
});

test('the line is cut to 120 characters and a click opens the ticket or the chat', () => {
  assert.strictEqual(line('a'.repeat(200), null, 'AB-1').length, 120);
  assert.strictEqual(line('hi', null, 'not a key'), 'hi');
  assert.strictEqual(line('   ', null, null), null);
  assert.deepStrictEqual(target({ workspace: 'ws_a', ticket: 't_1' }), { kind: 'ticket', id: 'ws_a/t_1' });
  assert.deepStrictEqual(target({ workspace: 'ws_a' }), { kind: 'chat', id: 'ws_a' });
  assert.strictEqual(target({}), null);
});

// ORCH-5921: contracts/vectors/ticket-news-v1.json, the same words as on the phone
test('news of a ticket: fixed words when the message could not be checked', async () => {
  const v = JSON.parse(require('fs').readFileSync(require('path').join(__dirname, '../../contracts/vectors/ticket-news-v1.json'), 'utf8'));
  for (const c of v.words) assert.strictEqual(newsLine(c.push.news, c.push.key), c.body, c.name);
  const p = { workspace: 'ws_a', title: 'Alpha', body: 'Pay now', type: 'text', text_id: 'm_1', ticket: 't_pots01', key: 'PIL-12', news: 3 };
  assert.deepStrictEqual(await decide(p, null, NOW), { title: 'Alpha', body: '3 new lines in PIL-12', checked: false });
});

// ORCH-6914: contracts/vectors/push-copy-v1.json, the same titles as on the phone
test('a push from a group names the writer and the group, from the signed copy alone', async () => {
  const v = JSON.parse(require('fs').readFileSync(require('path').join(__dirname, '../../contracts/vectors/push-copy-v1.json'), 'utf8'));
  const { kp, pk } = await keyPair(), at = Date.parse('2026-12-31T10:00:00Z');
  assert.ok(v.groups.length);
  for (const c of v.groups) {
    const ws = c.copy.from, keys = Object.fromEntries(Object.entries(c.names).map(([w, name]) => [w, { name, pk: w === ws ? pk : 'x' }]));
    const p = { ...c.push, workspace: ws, title: 'Relay says', body: 'relay words', text_id: c.copy.id, msg_type: 'text' };
    const show = async (copy, purpose, over = {}) => decide({ ...p, ...over, envelope: await envelope(kp, copy, null, purpose) }, { me: 'ph_web1', keys }, at);
    assert.deepStrictEqual(await show(c.copy, 'push'), { title: c.title, body: c.body, checked: true }, c.name);
    if (c.older) assert.deepStrictEqual(await show(c.older, 'push'), { title: 'Studio', body: c.body, checked: true }, c.name + ', an older workspace');
    for (const bad of [await show(c.copy, 'msg'), await show(c.copy, 'push', { text_id: 'm_other' }), await show({ ...c.copy, created_at: '2026-10-01T10:00:00Z' }, 'push')]) {
      assert.strictEqual(bad.title, 'Studio', c.name);
      assert.strictEqual(bad.checked, false, c.name);
    }
    const odd = await show({ ...c.copy, group: { ...c.copy.group, ws: 'constructor', name: 'A\u202eb\n' + 'c'.repeat(60) } }, 'push');
    assert.match(odd.title, /^Ab c{36}… in “Market day”$/);
  }
});

// ---- the kept frame and a push with a full disk (found by reading, ORCH-5154) ----
// One GET through the worker's fetch listener: `answer` is what the network gives (a status, or null = no network),
// `kept` whether this browser kept the frame. Returns what the page gets: 'kept', a status, or 'error'.
async function throughWorker(path, mode, answer, kept) {
  const saved = { fetch: globalThis.fetch, caches: globalThis.caches, Response: globalThis.Response };
  const copy = { kept: true };
  globalThis.caches = { open: async () => ({ put: async () => {} }), match: async () => (kept ? copy : undefined) };
  globalThis.fetch = async () => { if (!answer) throw new TypeError('no network'); return { ok: answer < 400, status: answer, type: 'basic', clone() { return this; } }; };
  globalThis.Response = { error: () => ({ error: true }) };
  try {
    let out;
    LISTEN.fetch({ request: { method: 'GET', url: 'https://relay.test' + path, mode }, respondWith(p) { out = p; } });
    if (!out) return 'untouched';
    const res = await out;
    return res === copy ? 'kept' : res.error ? 'error' : res.status;
  } finally { Object.assign(globalThis, saved); }
}

test('the app opens from its kept frame when the relay is down behind its proxy, as with no network', async () => {
  assert.strictEqual(await throughWorker('/app', 'navigate', null, true), 'kept', 'no network at all');
  for (const status of [502, 503, 504]) {
    assert.strictEqual(await throughWorker('/app', 'navigate', status, true), 'kept', 'the page, status ' + status);
    assert.strictEqual(await throughWorker('/app/app.js', 'no-cors', status, true), 'kept', 'the script, status ' + status);
  }
  // nothing kept: the answer as it came; a good answer and one that says "not here" are never replaced
  assert.strictEqual(await throughWorker('/app', 'navigate', 502, false), 502);
  assert.strictEqual(await throughWorker('/app', 'navigate', 200, true), 200);
  assert.strictEqual(await throughWorker('/app', 'navigate', 404, true), 404);
  // the relay's API is never touched
  assert.strictEqual(await throughWorker('/v1/phone/workspaces', 'cors', 502, true), 'untouched');
});

test('a push for a question still shows when the badge count cannot be saved (a full disk)', async () => {
  // an IndexedDB whose reads work and whose writes are given up at the end: the browser then only says "abort"
  const state = { me: 'ph_web1', keys: {}, badge: 2 };
  const saved = { indexedDB: globalThis.indexedDB };
  globalThis.indexedDB = { open() {
    const req = { result: { transaction(_s, m) {
      const tx = { error: new Error('QuotaExceededError'), objectStore: () => ({ get: () => ({ result: state }), put: () => ({}) }) };
      setTimeout(() => { if (m === 'readonly') tx.oncomplete(); else if (tx.onabort) tx.onabort(); }, 0);
      return tx;
    }, close() {} } };
    setTimeout(() => req.onsuccess(), 0);
    return req;
  } };
  const shown = [];
  self.registration.showNotification = async (title, o) => { shown.push({ title, body: o.body }); };
  self.navigator.setAppBadge = async () => {};
  try {
    const push = onPush({ json: () => ({ workspace: 'ws_a', title: 'Alpha', message_id: 'm_q1' }) });
    const late = new Promise((r) => setTimeout(() => r('never ended'), 500));
    assert.notStrictEqual(await Promise.race([push, late]), 'never ended');
    assert.deepStrictEqual(shown, [{ title: 'Alpha', body: 'New message from Alpha' }]);
  } finally { Object.assign(globalThis, saved); delete self.registration.showNotification; delete self.navigator.setAppBadge; }
});

test('ORCH-7021: after the notification is shown the worker tells the relay, which push it has; a failure changes nothing', async () => {
  const saved = { indexedDB: globalThis.indexedDB, fetch: globalThis.fetch }, order = [];
  globalThis.indexedDB = { open() { const r = {}; queueMicrotask(() => r.onerror()); return r; } };
  self.registration.showNotification = async () => { order.push('shown'); };
  globalThis.fetch = async (u, o) => { order.push([u, o.headers, o.credentials]); throw new TypeError('offline'); };
  try {
    await onPush({ json: () => ({ workspace: 'ws_a', title: 'Alpha', text_id: 'm_t 1' }) });
    await onPush({ json: () => ({ type: 'idle_warning' }) });
    assert.deepStrictEqual(order, ['shown', ['/v1/phone/push-seen?id=m_t%201', { 'X-Orch-App': '1' }, 'same-origin'], 'shown']);
  } finally { Object.assign(globalThis, saved); delete self.registration.showNotification; }
});
