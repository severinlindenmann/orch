// ORCH-5519: the sign-in page (signin.html) has nothing on it but a "Loading…" only a screen reader reads. When the
// workspace did not answer the page's first check (no connection, 500, 503), or the page had already reloaded itself
// in the last minute, login.js showed nothing and never tried again: an empty page until the person reloaded.
// The real login.js runs here, as on the page; the real UI.doorProblem of the master is checked at the end.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const login = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/login.js'), 'utf8');
const widgets = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.js'), 'utf8');

const tick = () => new Promise(r => setTimeout(r, 20));
const NO_ANSWER = /cannot reach the workspace/;

// me: what /session/me answers, in turn ('offline' or a status); the last one stays. signInPage: signin.html or the dashboard
async function open(me, {signInPage = true, kept = {}, storage = true} = {}) {
  const doors = [], timers = [], asked = [], signals = [];
  let reloads = 0, n = 0;
  const answer = (status, body) => ({status, ok: status < 400, text: async () => String(body), json: async () => body});
  const node = (kind, o) => ({kind, o, dataset: {}, remove() { doors.splice(doors.indexOf(this), 1); }});
  const store = {
    getItem: k => { if (!storage) throw new Error('no storage'); return kept[k] ?? null; },
    setItem: (k, v) => { if (!storage) throw new Error('no storage'); kept[k] = v; },
    removeItem: k => { delete kept[k]; },
  };
  const ctx = {
    location: {hash: '', pathname: '/', search: '', reload() { reloads++; }},
    history: {replaceState() {}}, CustomEvent: class {}, dispatchEvent() {}, addEventListener() {},
    localStorage: store, sessionStorage: store, Date, Number, String, JSON, Promise, Array,
    setTimeout: (fn, ms) => { timers.push({fn, ms}); return timers.length; }, clearTimeout: id => { if (timers[id - 1]) timers[id - 1].off = true; },
    document: {readyState: 'complete', currentScript: null, documentElement: {hasAttribute: a => signInPage && a === 'data-signin-only'},
      body: {append: d => doors.push(d)}, getElementById: () => null, querySelectorAll: () => []},
    UI: {doorLogin: o => node('card', o), doorProblem: o => node('problem', o)},
    AbortSignal: {timeout: ms => `after ${ms}`},
    fetch: async (url, opts) => {
      asked.push(url);
      if (url === '/session/me') signals.push(opts.signal);
      if (url === '/signin/door') return answer(200, {password: false});
      const now = await me[Math.min(n++, me.length - 1)];
      if (now === 'offline') throw new TypeError('Failed to fetch');
      return answer(now, now === 200 ? {login: 'link'} : 'Server error');
    },
  };
  ctx.window = ctx;
  vm.createContext(ctx);
  vm.runInContext(login, ctx);
  await tick();
  const next = async () => { const t = timers.find(x => !x.done && !x.off); assert.ok(t, 'the page tries again by itself'); t.done = true; t.fn(); await tick(); return t; };
  return {doors, timers, asked, signals, next, reloads: () => reloads, checks: () => asked.filter(u => u === '/session/me').length};
}

for (const [what, me] of [['there is no connection', 'offline'], ['the workspace answers 500', 500], ['the workspace answers 503', 503]]) {
  test(`${what}: the sign-in page says so in one sentence, with Try again`, async () => {
    const p = await open([me]);
    assert.equal(p.doors.length, 1, 'the page is not empty');
    assert.equal(p.doors[0].kind, 'problem');
    assert.match(p.doors[0].o.text, NO_ANSWER);
    assert.equal(typeof p.doors[0].o.onRetry, 'function');
    assert.equal(p.reloads(), 0);
  });

  test(`${what}: Try again asks once more, and a 401 then opens the sign-in`, async () => {
    const p = await open([me, 401]);
    await p.doors[0].o.onRetry();
    await tick();
    assert.equal(p.checks(), 2);
    assert.deepEqual(p.doors.map(d => d.kind), ['card'], 'the sign-in takes the place of the sentence');
    assert.ok(!p.timers.some(t => !t.done && !t.off), 'nothing tries again once the workspace answered');
  });
}

test('the page tries again by itself, each time later, and stops when the workspace is back', async () => {
  const p = await open(['offline', 503, 'offline', 401]);
  const first = await p.next();
  const second = await p.next();
  assert.ok(second.ms > first.ms, 'a longer wait each time');
  assert.equal(p.doors.length, 1, 'still one sentence, not one per try');
  assert.equal(p.doors[0].kind, 'problem');
  await p.next();
  assert.deepEqual(p.doors.map(d => d.kind), ['card']);
  assert.equal(p.checks(), 4);
  assert.ok(!p.timers.some(t => !t.done && !t.off));
});

test('the waits between tries have an upper end', async () => {
  const p = await open(['offline']);
  let last;
  for (let i = 0; i < 12; i++) last = await p.next();
  assert.ok(last.ms <= 30000, 'at most half a minute between two tries');
  assert.equal(p.doors.length, 1);
});

test('the workspace is back and this browser is signed in: the page reloads for the dashboard', async () => {
  const p = await open(['offline', 200]);
  await p.next();
  assert.equal(p.reloads(), 1);
});

test('signed in, but the sign-in page came a second time within a minute: one sentence and Try again, no reload by itself', async () => {
  const p = await open([200], {kept: {orch_signin_reload: String(Date.now() - 5000)}});
  assert.equal(p.reloads(), 0, 'no reload without end');
  assert.equal(p.doors.length, 1, 'the page is not empty');
  assert.equal(p.doors[0].kind, 'problem');
  assert.match(p.doors[0].o.text, /dashboard did not open/);
  await p.doors[0].o.onRetry();
  assert.equal(p.reloads(), 1, 'Try again loads the page again');
});

test('signed in, and the browser keeps no data for this page: one sentence and Try again', async () => {
  const p = await open([200], {storage: false});
  assert.equal(p.reloads(), 0);
  assert.equal(p.doors.length, 1);
  assert.equal(p.doors[0].kind, 'problem');
  await p.doors[0].o.onRetry();
  assert.equal(p.reloads(), 1);
});

test('signed in, the first time on the sign-in page: the page reloads at once (as before)', async () => {
  const p = await open([200]);
  assert.equal(p.reloads(), 1);
  assert.equal(p.doors.length, 0);
});

test('a dashboard page that gets no answer is left to its own notice (as before)', async () => {
  const p = await open(['offline'], {signInPage: false});
  assert.equal(p.doors.length, 0);
  assert.equal(p.timers.length, 0);
});

// a try by itself is still out while the person presses Try again: two checks at once
test('a check that is answered late leaves no wait behind the sign-in', async () => {
  let late;
  const p = await open(['offline', new Promise(r => { late = r; }), 'offline']);
  await p.next();  // out, not answered yet
  await p.doors[0].o.onRetry();  // fails and sets a new wait
  await tick();
  late(401);
  await tick();
  assert.deepEqual(p.doors.map(d => d.kind), ['card']);
  assert.ok(!p.timers.some(t => !t.done && !t.off), 'nothing tries again behind the sign-in');
});

test('two checks that both say signed in reload once, with no sentence about a dashboard that did not open', async () => {
  let one, two;
  const p = await open(['offline', new Promise(r => { one = r; }), new Promise(r => { two = r; })]);
  await p.next();
  p.doors[0].o.onRetry();
  await tick();
  one(200);
  await tick();
  two(200);
  await tick();
  assert.equal(p.reloads(), 1);
  assert.doesNotMatch(p.doors[0].o.text, /did not open/);
});

test('the first check on the sign-in page is given up after a while; a dashboard page sets no limit', async () => {
  assert.equal((await open(['offline'])).signals[0], 'after 10000');
  assert.equal((await open(['offline'], {signInPage: false})).signals[0], undefined);
});

// the real builder of the master, on a small stand-in for the DOM
test('UI.doorProblem: the sentence as an alert and one Try again button that runs onRetry once at a time', async () => {
  const el = tag => ({tag, children: [], dataset: {}, attrs: {}, listeners: {}, className: '', textContent: '',
    setAttribute(k, v) { this.attrs[k] = v; }, removeAttribute(k) { delete this.attrs[k]; },
    append(...c) { this.children.push(...c); }, addEventListener(name, fn) { this.listeners[name] = fn; }});
  const ctx = {document: {createElement: el, createTextNode: t => ({text: t})}, Math, String, Array, Promise, setTimeout: () => 0};
  ctx.window = ctx;
  vm.createContext(ctx);
  const from = widgets.indexOf('/* Sign-in card (ORCH-1035'), to = widgets.indexOf('/* Password door (');
  assert.ok(from >= 0 && to > from, 'the door builders are still in the master widgets.js');
  vm.runInContext(widgets.slice(from, to) + '})();', ctx);
  let tries = 0, done;
  const door = ctx.UI.doorProblem({text: 'This page cannot reach the workspace.', onRetry: () => { tries++; return new Promise(r => { done = r; }); }});
  const all = n => [n, ...(n.children || []).flatMap(all)];
  const line = all(door).find(n => n.attrs?.role === 'alert');
  assert.equal(line.textContent, 'This page cannot reach the workspace.');
  const buttons = all(door).filter(n => n.tag === 'button');
  assert.equal(buttons.length, 1, 'one obvious next action');
  assert.equal(buttons[0].textContent, 'Try again');
  buttons[0].listeners.click();
  buttons[0].listeners.click();  // a second click while the first try runs
  assert.equal(tries, 1);
  assert.equal(buttons[0].disabled, true);
  done();
  await tick();
  assert.equal(buttons[0].disabled, false);
});
