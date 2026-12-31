// A sign-in link that is refused (used twice, ended) must show its words, not leave the page on empty boxes.
// ORCH-1670: a sign-in link on a fresh load never stops or reloads the page; requests wait for the sign-in instead.
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const nav = {};
function run(status, text, opts = {}, made = []) {
  const src = fs.readFileSync(path.join(__dirname, '..', 'src', 'orch_dashboard', 'web', 'session.js'), 'utf8');
  const added = [];
  const el = (tag) => { const e = { tag, style: {}, setAttribute() {}, appendChild() {}, remove() {}, set textContent(v) { this.text = v; }, get textContent() { return this.text; } }; made.push(e); return e; };
  const body = { firstChild: null, insertBefore(b) { added.push(b); }, hasAttribute: (n) => !!opts.signinOnly && n === 'data-signin-only' };
  const document = { getElementById: () => null, createElement: el, querySelectorAll: () => [], body, documentElement: body };
  const listeners = {}, posted = [], stopped = [], saved = {}, sent = [];
  const window = {
    stop() { stopped.push(true); },
    addEventListener(n, f) { listeners[n] = f; },
    fetch: (u, i) => { posted.push(i && i.body); sent.push({ u, h: i && i.headers && (i.headers.got || i.headers) }); return Promise.resolve({ ok: status === 200, status, text: () => Promise.resolve(text), json: () => Promise.resolve(opts.json || { secret: 's3' }), clone() { return this; } }); },
  };
  const loc = { hash: opts.hash !== undefined ? opts.hash : '#launch=' + 'a'.repeat(30), pathname: '/', search: '', reloaded: 0, reload() { this.reloaded++; }, href: 'http://127.0.0.1:1/', origin: 'http://127.0.0.1:1' };
  if (opts.have) saved.orch_page_secret = opts.have;
  const ctx = {
    window, document, localStorage: { getItem: (k) => saved[k] || '', setItem: (k, v) => { saved[k] = v; } }, sessionStorage: { getItem: () => '', removeItem() {} },
    location: loc,
    history: { replaceState() { loc.hash = ''; } }, navigator: nav, Headers: class { constructor() { this.got = {}; } set(k, v) { this.got[k] = v; } }, URL, Object, JSON, Promise,
  };
  if (opts.login) window.orchLogin = { available: () => true, linkFailed: () => { opts.shown.push(window.orchLinkNote); } };
  vm.runInNewContext(src, ctx);
  if (opts.paste) {  // a sign-in link pasted into the open tab: only the hash changes, no load
    loc.hash = opts.paste;
    const ev = { stoppedNow: false, stopImmediatePropagation() { this.stoppedNow = true; } };
    listeners.hashchange(ev);
    opts.event = ev;
  }
  let early = null;
  if (opts.early) early = window.fetch('/api/state');  // a script asks for data while the sign-in still runs
  const out = { added, posted, stopped, loc, listeners, saved, sent, window, early };
  return new Promise((r) => setTimeout(() => r(opts.full ? out : added), 20));
}

test('a refused sign-in link shows the server words', async () => {
  const added = await run(403, 'Someone else tried to use this sign-in link. Sign in again: run orch login in your own terminal, or click Open dashboard in the orch menu.');
  assert.strictEqual(added.length, 1);
});

test('an accepted sign-in link shows no notice', async () => {
  assert.strictEqual((await run(200, '{}')).length, 0);
});

// #1918: a sign-in link pasted into an already open tab (only the hash changes) signs in instead of "Page not found".
test('a sign-in link pasted into an open tab signs in and reloads', async () => {
  const opts = { hash: '#home', paste: '#launch=' + 'b'.repeat(30), full: true };
  const out = await run(200, '{}', opts);
  assert.strictEqual(out.posted.length, 1);
  assert.match(out.posted[0], /"token":"b{30}"/);
  assert.strictEqual(out.loc.hash, '');             // the token left the address bar before the app could route to it
  assert.strictEqual(opts.event.stoppedNow, true);  // the app's router never sees this hash change
  assert.strictEqual(out.stopped.length, 0);        // a loaded page is not stopped
  assert.strictEqual(out.saved.orch_page_secret, 's3');  // the page secret is kept for after the reload
  assert.strictEqual(out.loc.reloaded, 1);
});

test('an ordinary page change in an open tab is left to the app', async () => {
  const opts = { hash: '#home', paste: '#tickets', full: true };
  const out = await run(200, '{}', opts);
  assert.strictEqual(out.posted.length, 0);
  assert.strictEqual(opts.event.stoppedNow, false);
  assert.strictEqual(out.loc.hash, '#tickets');
});

test('a notice that names the sign-in command offers to copy it', async () => {
  const made = [];
  await run(403, 'Someone else tried to use this sign-in link. Sign in again: run orch login in your own terminal, or click Open dashboard in the orch menu.', {}, made);
  const copy = made.find((e) => e.tag === 'button' && e.text === 'Copy command');
  assert.ok(copy, 'a Copy command button');
  let copied = '';
  nav.clipboard = { writeText: (t) => { copied = t; return Promise.resolve(); } };
  copy.onclick();
  await new Promise((r) => setTimeout(r, 5));
  delete nav.clipboard;
  assert.strictEqual(copied, 'orch login');
  assert.strictEqual(copy.text, 'Copied');
});

test('a notice without the command has no copy button', async () => {
  const made = [];
  await run(403, 'This sign-in link did not work.', {}, made);
  assert.ok(!made.some((e) => e.text === 'Copy command'));
});

test('a sign-in link on a fresh load neither stops nor reloads the page', async () => {
  const out = await run(200, '{}', { full: true, early: true });
  assert.strictEqual(out.stopped.length, 0);  // window.stop() aborted every script on its way (63 ERR_ABORTED)
  assert.strictEqual(out.loc.reloaded, 0);     // and the reload loaded the page a second time
  assert.strictEqual(out.loc.hash, '');        // the token still leaves the address bar at once
  assert.strictEqual(out.saved.orch_page_secret, 's3');
  await out.window.orchSignIn;                 // app.js starts its data after this
  await out.early;
  const data = out.sent.find((s) => s.u === '/api/state');
  assert.ok(data, 'the early request was sent');
  assert.strictEqual(data.h['X-Orch-Page'], 's3');  // after the sign-in, with the new page secret
  assert.strictEqual(out.sent[0].u, '/session');    // and not before it
});

test('a refused sign-in link on a fresh load starts nothing', async () => {
  const out = await run(403, 'This sign-in link was already used.', { full: true, early: true });
  assert.strictEqual(out.added.length, 1);
  assert.strictEqual(out.stopped.length, 0);
  assert.strictEqual(out.loc.reloaded, 0);
  let settled = false;
  out.window.orchSignIn.then(() => { settled = true; });
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(settled, false);                       // the app never starts on a refused link
  assert.ok(!out.sent.some((s) => s.u === '/api/state'));   // and no data request goes out
});

test('a page without a sign-in link has no sign-in to wait for', async () => {
  const out = await run(200, '{}', { hash: '#home', full: true });
  assert.strictEqual(out.window.orchSignIn, undefined);
  assert.strictEqual(out.posted.length, 0);
});

// ORCH-1851: with the login screen there, a refused link opens it with a line that says so and how to get in; the
// page then goes on as a browser that is not signed in (the login screen's own request must not wait forever).
test('a refused sign-in link opens the login screen with a next step', async () => {
  const opts = { full: true, early: true, login: true, shown: [] };
  const out = await run(403, 'This sign-in link was already used or has ended. Sign in again: run orch login in your own terminal, or click Open dashboard in the orch menu.', opts);
  assert.strictEqual(out.added.length, 0);  // no banner over empty boxes
  assert.deepStrictEqual(opts.shown, ['This sign-in link was already used or has ended. Ask the person who sent it for a new one.']);
  await out.window.orchSignIn;
  await out.early;
  assert.ok(out.sent.some((s) => s.u === '/api/state'));
});

test('a watch-only page keeps its own words, not the login screen', async () => {
  const opts = { full: true, login: true, shown: [] };
  const out = await run(403, 'A helper started this page, so it is watch-only. Run orch start in your own terminal, then open it again.', opts);
  assert.strictEqual(opts.shown.length, 0);
  assert.strictEqual(out.added.length, 1);
});

// ORCH-3438: signed out, the server sends the sign-in page alone (signin.html, <html data-signin-only>). A sign-in link
// opened there has no dashboard to start after it: the page reloads once and the server sends the dashboard.
test('a sign-in link on the sign-in page reloads into the dashboard once', async () => {
  const out = await run(200, '{}', { signinOnly: true, full: true });
  assert.strictEqual(out.posted.length, 1);
  assert.strictEqual(out.saved.orch_page_secret, 's3');  // kept before the reload
  assert.strictEqual(out.loc.reloaded, 1);
  assert.strictEqual(out.stopped.length, 0);
});

test('a refused sign-in link on the sign-in page does not reload', async () => {
  const shown = [];
  const out = await run(403, 'Someone else tried to use this sign-in link.', { signinOnly: true, full: true, login: true, shown });
  assert.strictEqual(out.loc.reloaded, 0);
});

// ORCH-3773: the same browser opens its own sign-in link again. It sends the page secret it holds; the server keeps
// the session ("kept"), the page keeps its secret, shows no notice and does not reload.
test('a sign-in link opened again in the browser that holds its session keeps it signed in', async () => {
  const out = await run(200, '{}', { full: true, have: 'mine', json: { kept: true } });
  assert.strictEqual(out.sent[0].u, '/session');
  assert.strictEqual(out.sent[0].h['X-Orch-Page'], 'mine');  // the held secret goes along
  assert.strictEqual(out.saved.orch_page_secret, 'mine');    // never overwritten
  assert.strictEqual(out.added.length, 0);
  assert.strictEqual(out.loc.reloaded, 0);
});

test('a browser with no session sends no page secret with the sign-in link', async () => {
  const out = await run(200, '{}', { full: true });
  assert.strictEqual(out.sent[0].h['X-Orch-Page'], undefined);
  assert.strictEqual(out.saved.orch_page_secret, 's3');
});
