// ORCH-3867: the way back from Sign in with the relay. The page's script takes code and state out of the address,
// POSTs them with this tab's verifier (sessionStorage, used once) to /signin/relay/finish, keeps the page key from
// the answer and goes to the start page; a refusal shows its one line with "Try again".
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function load(answer, { verifier = 'v'.repeat(43), search = '?code=c123&state=s456' } = {}) {
  const src = fs.readFileSync(path.join(__dirname, '..', 'src', 'orch_dashboard', 'web', 'relay-back.js'), 'utf8');
  const sent = [], local = {}, tab = verifier ? { orch_relay_verifier: verifier } : {}, moved = [], shown = [];
  const store = (o) => ({ getItem: (k) => o[k] || null, setItem: (k, v) => { o[k] = v; }, removeItem: (k) => { delete o[k]; } });
  const el = () => ({ setAttribute(k, v) { this[k] = v; } });
  const card = { replaceChildren: (...c) => shown.push(...c) };
  const ctx = {
    location: { search, pathname: '/signin/relay/back', replace: (u) => moved.push(u) },
    history: { replaceState: (a, b, u) => moved.push('history:' + u) },
    sessionStorage: store(tab), localStorage: store(local),
    document: { getElementById: (id) => (id === 'relay-card' ? card : null), createElement: el },
    fetch: (u, i) => { sent.push({ u, i }); return answer instanceof Error ? Promise.reject(answer) : Promise.resolve(answer); },
    JSON, String, Promise,
  };
  vm.runInNewContext(src, ctx);
  return { sent, local, tab, moved, shown };
}

const settle = () => new Promise((r) => setTimeout(r, 0));

test('finishes with this tab\'s verifier, keeps the key and goes to the start page', async () => {
  const ok = { ok: true, status: 200, json: () => Promise.resolve({ secret: 'k'.repeat(43) }) };
  const p = load(ok);
  await settle();
  assert.strictEqual(p.moved[0], 'history:/signin/relay/back');  // code and state leave the address first
  assert.strictEqual(p.sent.length, 1);
  assert.strictEqual(p.sent[0].u, '/signin/relay/finish');
  assert.strictEqual(p.sent[0].i.method, 'POST');
  assert.deepStrictEqual(JSON.parse(p.sent[0].i.body), { query: '?code=c123&state=s456', verifier: 'v'.repeat(43) });
  assert.strictEqual(p.tab.orch_relay_verifier, undefined);  // used once
  assert.strictEqual(p.local.orch_page_secret, 'k'.repeat(43));
  assert.strictEqual(p.moved.at(-1), '/');  // always the start page
});

test('a refusal shows its one line and Try again, and keeps no key', async () => {
  const no = { ok: false, status: 403, text: () => Promise.resolve('This sign-in was not started in this tab. Start again here.') };
  const p = load(no);
  await settle(); await settle();
  assert.strictEqual(p.local.orch_page_secret, undefined);
  assert.strictEqual(p.shown[0].textContent, 'This sign-in was not started in this tab. Start again here.');
  assert.strictEqual(p.shown[0].role, 'alert');
  assert.strictEqual(p.shown[1].textContent, 'Try again');
  assert.strictEqual(p.shown[1].href, '/');
  assert.ok(!p.moved.includes('/'));
});

test('an empty key is never kept, and no answer says so', async () => {
  const empty = { ok: true, status: 200, json: () => Promise.resolve({ secret: '' }) };
  let p = load(empty);
  await settle(); await settle();
  assert.strictEqual(p.local.orch_page_secret, undefined);
  assert.strictEqual(p.shown[0].textContent, 'This sign-in did not finish. Sign in again.');
  p = load(new Error('offline'));
  await settle(); await settle();
  assert.strictEqual(p.shown[0].textContent, 'The dashboard could not be reached. Try again.');
});
