// The server serves an add-on view it read a while ago at once and renews it (`old`): the page asks again soon
// instead of showing old data under "Updated just now" until the 15 s look.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const helpers = require('../src/orch_dashboard/web/helpers.js');

const PAGES = path.join(__dirname, '../src/orch_dashboard/web/pages');
const LIST = [{name: 'automation', active: true, dashboard: {label: 'Automation'}}];
function context() {
  const fetched = [], timers = [], answers = [];
  const node = () => ({tag: 'x', attrs: {}, children: [], dataset: {}, addEventListener() {}, append() {}, querySelectorAll() { return []; }, querySelector() { return null; }});
  const c = vm.createContext({
    window: {DashHelpers: helpers, orch: {toast() {}}}, localStorage: {getItem() { return null; }, setItem() {}},
    h: () => node(), fragment: () => node(), el: () => node(), button: () => node(), iconEl: () => node(), array: v => Array.isArray(v) ? v : [],
    snapshot: false, clean: v => String(v ?? ''), time: () => '', today: () => '2026-12-25', render() {}, route: () => ({kind: 'home'}), location: {hash: '#home'},
    requestAnimationFrame: fn => fn(), queueMicrotask() {}, clearTimeout() {}, clearInterval() {}, setInterval: () => 1,
    setTimeout: (fn, ms) => { timers.push({fn, ms}); return timers.length; }, document: {getElementById: () => null},
    locks: new Set(), state: {settings: {addons: []}}, addons: () => LIST, URL, main: node(),
    fetch: async url => { fetched.push(url); return {ok: true, json: async () => answers.shift() || {state: 'ok', old: true, view: {blocks: []}}}; },
  });
  vm.runInContext(fs.readFileSync(path.join(PAGES, 'settings.js'), 'utf8'), c);
  c.shownAddon = () => 'automation';
  return {c, fetched, timers, answers};
}
const settle = () => new Promise(done => setImmediate(done));

test('an old view is asked for again after about 2 s, and the new one ends the asking', async () => {
  const {c, fetched, timers, answers} = context();
  answers.push({state: 'ok', old: true, view: {blocks: []}}, {state: 'ok', view: {blocks: []}});
  await c.loadAddon('automation');
  assert.deepEqual(timers.map(t => t.ms), [2000]);
  timers[0].fn();
  await settle();
  assert.equal(fetched.length, 2);
  assert.equal(timers.length, 1, 'a fresh answer asks for nothing more');
});

test('a view that stays old is asked for a few times only', async () => {
  const {c, fetched, timers} = context();
  await c.loadAddon('automation');
  for (let i = 0; i < timers.length && i < 10; i++) { timers[i].fn(); await settle(); }
  assert.equal(fetched.length, 4, 'the first look and three more');
});

test('a page the person left is not asked for again', async () => {
  const {c, fetched, timers} = context();
  await c.loadAddon('automation');
  c.shownAddon = () => null;
  timers[0].fn();
  await settle();
  assert.equal(fetched.length, 1);
});
