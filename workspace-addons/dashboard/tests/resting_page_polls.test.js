// ORCH-5741: what an open page asks for while nobody touches it. It asked 39 times a minute (the sessions every 3 s on
// every page, the update status every 4 s, also while the last ask was still open, the state every 20 s): two resting
// Home pages cost a tenth of a processor core all day. The real scripts run here on a clock of their own.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const web = path.join(__dirname, '../src/orch_dashboard/web/');
const src = f => fs.readFileSync(web + f, 'utf8');
const MOST_A_MINUTE = 10;

// A page with a clock the test turns: timers fire in order, an answer comes back after `slow` ms.
function page({shows = false, sessions = [], update = {}, slow = 20, store = {}} = {}) {
  let now = 1000, id = 0;
  const timers = new Map(), asked = [], open = {}, most = {}, listeners = {};
  const p = {asked, most, shows, sessions, update, slow, store};
  const later = (fn, ms, every) => { timers.set(++id, {at: now + (ms || 0), fn, every}); return id; };
  const document = {
    visibilityState: 'visible', body: {insertBefore() {}}, addEventListener() {}, getElementById: () => null,
    createElement: () => ({style: {}, setAttribute() {}, appendChild() {}, remove() {}}),
    querySelector: s => (p.shows && s.includes('wall-body') ? {} : null), querySelectorAll: () => [],
  };
  const win = {
    document, console, Date: {now: () => now, parse: Date.parse}, Promise, JSON, Math, Number, String, Array, Object,
    CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init?.detail; } },
    addEventListener: (t, f) => (listeners[t] ||= []).push(f),
    dispatchEvent: e => (listeners[e.type] || []).forEach(f => f(e)),
    sessionStorage: {getItem: k => p.store[k] ?? null, setItem: (k, v) => { p.store[k] = v; }, removeItem: k => { delete p.store[k]; }},
    localStorage: {getItem: () => null}, location: {reload() {}}, liveFocusOn: () => true,
    setTimeout: (f, ms) => later(f, ms), clearTimeout: n => timers.delete(n), setInterval: (f, ms) => later(f, ms, ms),
    fetch: url => {
      const what = url.includes('update-status') ? 'update' : 'sessions';
      asked.push([what, now]);
      open[what] = (open[what] || 0) + 1;
      most[what] = Math.max(most[what] || 0, open[what]);
      return new Promise(done => later(() => {
        open[what]--;
        const body = what === 'update' ? p.update : {sessions: p.sessions};
        done({ok: true, status: 200, headers: {get: () => ''}, json: async () => JSON.parse(JSON.stringify(body))});
      }, p.slow));
    },
  };
  win.window = win;
  vm.createContext(win);
  vm.runInContext(src('pages/livesessions.js'), win);
  vm.runInContext(src('update.js'), win);
  p.win = win;
  p.settle = async () => { for (let i = 0; i < 12; i++) await null; await new Promise(setImmediate); };
  p.run = async ms => {
    const end = now + ms;
    for (;;) {
      await p.settle();
      const next = [...timers].filter(([, t]) => t.at <= end).sort((a, b) => a[1].at - b[1].at || a[0] - b[0])[0];
      if (!next) break;
      const [n, t] = next;
      now = Math.max(now, t.at);
      if (t.every) t.at += t.every; else timers.delete(n);
      t.fn();
    }
    now = end;
  };
  p.count = what => asked.filter(x => x[0] === what).length;
  win.LiveSessions.sync();
  return p;
}
const idle = {id: 't_a', status: 'idle', lines: ['$'], open_seconds: 5};
const working = {id: 't_a', status: 'working', lines: ['1'], open_seconds: 5};

test('a resting page asks at most ten times a minute, the state read included', async () => {
  const cadence = Number(/up \? (\d+) : 3000/.exec(src('app.js'))[1]);
  for (const what of [{sessions: []}, {sessions: [idle]}, {sessions: [working]}, {sessions: [idle], shows: true}]) {
    const p = page(what);
    await p.run(60000);  // the first minute after opening
    p.asked.length = 0;
    await p.run(600000);
    const perMinute = p.asked.length / 10 + 60000 / cadence;
    assert.ok(perMinute <= MOST_A_MINUTE, `${perMinute} a minute with ${JSON.stringify(what)}`);
    assert.ok(p.count('sessions') >= 30 && p.count('update') >= 15, 'it still looks');
  }
});

test('no poll starts while its last one is still open', async () => {
  const p = page({slow: 100000, sessions: [working], shows: true, store: {'orch-update-started': '1'}});
  await p.run(900000);
  assert.deepEqual(p.most, {sessions: 1, update: 1});
  assert.ok(p.count('update') >= 8 && p.count('sessions') >= 8, 'it goes on after each answer');
});

test('the wall follows a working helper every few seconds', async () => {
  const p = page({sessions: [working], shows: true});
  await p.run(60000);
  assert.ok(p.count('sessions') >= 18, String(p.count('sessions')));
});

test('a new state of orch and a page that begins to show the lines are read at once', async () => {
  const p = page({sessions: [idle]});
  await p.run(61000);
  let n = p.count('sessions');
  p.win.dispatchEvent(new p.win.CustomEvent('orch:state', {detail: {rev: 'r2'}}));
  await p.run(100);
  assert.equal(p.count('sessions'), n + 1);
  p.shows = true;
  p.win.LiveSessions.sync();
  p.win.LiveSessions.sync();  // every render calls it: only the change counts
  await p.run(100);
  assert.equal(p.count('sessions'), n + 2);
});

test('a state that comes while the list is on its way is not missed', async () => {
  const p = page({sessions: [idle], slow: 500});
  await p.run(100);
  p.win.dispatchEvent(new p.win.CustomEvent('orch:state', {detail: {rev: 'r2'}}));
  await p.run(1500);
  assert.equal(p.count('sessions'), 2);
});

test('an update is followed every 4 s, wherever it was started', async () => {
  const p = page({update: {state: 'running'}});
  await p.run(60000);
  assert.ok(p.count('update') >= 14, String(p.count('update')));
  const mine = page({store: {'orch-update-started': '1000'}});
  await mine.run(60000);
  assert.ok(mine.count('update') >= 14, String(mine.count('update')));
});
