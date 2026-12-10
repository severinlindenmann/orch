// ORCH-3724: back from Sign in with the relay, the cookie holds a one-time code, never the page key. session.js drops
// the cookie, trades the code for the key (POST /signin/relay/key) and keeps the key; every other request of the load
// waits for it, so the first ones already carry the key.
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function load(cookie, answer) {
  const src = fs.readFileSync(path.join(__dirname, '..', 'src', 'orch_dashboard', 'web', 'session.js'), 'utf8');
  const sent = [], saved = { orch_relay_verifier: 'v'.repeat(43) }, cookies = [];
  let release;
  const gate = new Promise((r) => { release = r; });
  const window = {
    addEventListener() {},
    fetch: (u, i) => {
      sent.push({ u: String(u), body: i && i.body, key: i && i.headers && i.headers.got && i.headers.got['X-Orch-Page'] });
      if (String(u) === '/signin/relay/key') return gate.then(() => answer);
      return Promise.resolve({ ok: true, status: 200 });
    },
  };
  const el = { hasAttribute: () => false };
  const document = { getElementById: () => null, querySelectorAll: () => [], body: el, documentElement: el, readyState: 'complete' };
  Object.defineProperty(document, 'cookie', { get: () => cookie, set: (v) => { cookies.push(v); } });
  const loc = { hash: '', pathname: '/', search: '', href: 'https://ws.example/', origin: 'https://ws.example', protocol: 'https:', reload() {} };
  const ctx = {
    window, document, location: loc, history: { replaceState() {} }, navigator: {},
    localStorage: { getItem: (k) => saved[k] || '', setItem: (k, v) => { saved[k] = v; }, removeItem: (k) => { delete saved[k]; } },
    sessionStorage: { getItem: () => '', removeItem() {}, setItem() {} },
    Headers: class { constructor() { this.got = {}; } set(k, v) { this.got[k] = v; } }, URL, Object, JSON, Promise,
  };
  vm.runInNewContext(src, ctx);
  return { window, sent, saved, cookies, release };
}

const ok = { ok: true, status: 200, json: () => Promise.resolve({ secret: 'k'.repeat(43) }) };

test('the one-time code is traded for the page key before any other request', async () => {
  const code = 'c'.repeat(43);
  const p = load('other=1; orch_relay_code=' + code, ok);
  assert.ok(p.cookies.some((c) => c.startsWith('orch_relay_code=;') && c.includes('Max-Age=0') && c.includes('Secure')));
  assert.deepStrictEqual(p.sent.map((s) => s.u), ['/signin/relay/key']);
  assert.deepStrictEqual(JSON.parse(p.sent[0].body), { code, verifier: 'v'.repeat(43) });  // the verifier of this origin
  assert.strictEqual(p.saved.orch_relay_verifier, undefined);  // used once
  const early = p.window.fetch('/api/state');  // a script asks while the trade runs: it waits
  await new Promise((r) => setTimeout(r, 5));
  assert.strictEqual(p.sent.length, 1);
  p.release();
  await early;
  assert.strictEqual(p.saved.orch_page_secret, 'k'.repeat(43));
  assert.strictEqual(p.sent[1].u, '/api/state');
  assert.strictEqual(p.sent[1].key, 'k'.repeat(43));  // the first data request carries the key
});

test('a refused code keeps no key and lets the page go on', async () => {
  const p = load('orch_relay_code=' + 'c'.repeat(43), { ok: false, status: 403 });
  p.release();
  await p.window.fetch('/api/state');
  assert.strictEqual(p.saved.orch_page_secret, undefined);
});

test('no code cookie: nothing is traded', () => {
  const p = load('orch_relay_page=' + 'k'.repeat(43), ok);  // an old key cookie is never read
  assert.strictEqual(p.sent.length, 0);
});
