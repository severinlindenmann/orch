// ORCH-3731 item 1: the sign-in setup page keeps its link token for the tab, so a reload or back/forward still
// works; a finished setup or a gone link drops it. Run: node --test relay/tests/signin-setup.test.cjs
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const SRC = fs.readFileSync(path.join(__dirname, '..', 'web', 'signin-setup.js'), 'utf8');

function el() {
  return { hidden: false, dataset: {}, textContent: '', style: {}, elements: {}, focus() {}, setAttribute() {}, removeAttribute() {},
    addEventListener() {}, querySelector: () => el(), querySelectorAll: () => [], replaceChildren() {}, append() {} };
}

// One page load: `hash` after #, the tab's sessionStorage carried over, `answer` for /signin/setup/start.
async function load(hash, store, answer) {
  const calls = [];
  const bad = el(); // the line of the "bad" step (#su-bad)
  const document = { querySelector: (q) => (q === '#su-bad' ? bad : el()), querySelectorAll: () => [], createElement: () => el() };
  const sessionStorage = {
    getItem: (k) => (k in store ? store[k] : null),
    setItem: (k, v) => { store[k] = String(v); },
    removeItem: (k) => { delete store[k]; },
  };
  const fetch = async (p, o) => {
    calls.push({ path: p, body: JSON.parse(o.body) });
    return { ok: answer.status === 200, status: answer.status, json: async () => answer.body };
  };
  const ctx = { document, sessionStorage, fetch, location: { hash: hash ? '#' + hash : '', pathname: '/signin/setup' },
    history: { replaceState() {} }, navigator: {}, crypto: globalThis.crypto, console };
  vm.runInNewContext(SRC, ctx);
  await new Promise((r) => setTimeout(r, 10));
  calls.bad = bad.textContent;
  return calls;
}

test('Copy of the recovery codes says Copied', async () => {
  let press; const button = el(); button.addEventListener = (_, fn) => { press = fn; };
  const document = { querySelector: (q) => (q === '[data-copy]' ? button : el()), querySelectorAll: () => [], createElement: () => el() };
  vm.runInNewContext(SRC, { document, sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} }, fetch: async () => { throw new Error('offline'); },
    location: { hash: '#ss_token1', pathname: '/signin/setup' }, history: { replaceState() {} }, navigator: { clipboard: { writeText: async () => {} } }, crypto: globalThis.crypto, console });
  // like a browser: the event forgets its button once the handler has given up its turn
  const event = { currentTarget: button }, done = press(event); event.currentTarget = null;
  await done;
  assert.strictEqual(button.textContent, 'Copied');
});

const OK = { status: 200, body: { name: 'Anna', qr: 'data:', key: 'ABCD', relay: 'Relay' } };

test('a reload without the # part still starts the setup with the kept token', async () => {
  const store = {};
  let calls = await load('ss_token1', store, OK);
  assert.deepStrictEqual(calls.map((c) => c.body.token), ['ss_token1']);
  calls = await load('', store, OK); // reload: the address bar no longer has the token
  assert.deepStrictEqual(calls.map((c) => c.body.token), ['ss_token1']);
});

test('a link the relay says is gone is forgotten', async () => {
  const store = {};
  await load('ss_old', store, { status: 410, body: { message: 'gone' } });
  const calls = await load('', store, OK);
  assert.strictEqual(calls.length, 0, 'nothing kept to start with');
});

test('a reload sends the same mark, another tab its own; a gone link drops it', async () => {
  const store = {};
  const first = (await load('ss_token1', store, OK))[0].body.mark;
  assert.match(first, /^[0-9a-f]{32}$/);
  assert.strictEqual((await load('', store, OK))[0].body.mark, first, 'the reload');
  assert.notStrictEqual((await load('ss_token1', {}, OK))[0].body.mark, first, 'another tab');
  await load('', store, { status: 410, body: { message: 'gone' } });
  assert.deepStrictEqual(store, {});
});

// Found by reading: only "gone" (410) means the link is over. A wait (429) or trouble on the relay is said as it is,
// and the link stays for this tab so a reload tries again.
test('a refusal that is not "gone" shows its own line and keeps the link', async () => {
  for (const [status, message] of [[429, 'Too many tries from this network. Wait an hour, then try again.'], [500, 'Something went wrong on the relay.']]) {
    const store = {};
    let calls = await load('ss_token2', store, { status, body: { message } });
    assert.strictEqual(calls.bad, message, status + ': the relay\'s own line, not "this setup link no longer works"');
    calls = await load('', store, OK);
    assert.deepStrictEqual(calls.map((c) => c.body.token), ['ss_token2'], status + ': a reload tries the same link again');
  }
  const gone = await load('ss_old2', {}, { status: 410, body: { message: 'gone' } });
  assert.strictEqual(gone.bad, '', 'a gone link keeps the page\'s own line');
});
