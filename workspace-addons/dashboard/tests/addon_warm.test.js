// Owner feedback 14 Nov fb22: add-on pages are slow to open the first time: hovering a menu entry fetches its view
// right away (the server pulls each once at its start). ORCH-3569: a page load no longer fetches them all.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const helpers = require('../src/orch_dashboard/web/helpers.js');

const PAGES = path.join(__dirname, '../src/orch_dashboard/web/pages');
function context(list) {
  const fetched = [], timers = [];
  const node = () => ({tag:'x', attrs:{}, children:[], dataset:{}, addEventListener() {}, append() {}, querySelectorAll() { return []; }, querySelector() { return null; }});
  const c = vm.createContext({
    window:{DashHelpers:helpers, orch:{toast() {}}}, localStorage:{getItem() { return null; }, setItem() {}},
    h:() => node(), fragment:() => node(), el:() => node(), button:() => node(), iconEl:() => node(), array:v => Array.isArray(v) ? v : [],
    snapshot:false, clean:v => String(v ?? ''), time:() => '', today:() => '2026-11-14', render() {}, route:() => ({kind:'home'}), location:{hash:'#home'},
    requestAnimationFrame:fn => fn(), queueMicrotask() {}, clearTimeout() {}, clearInterval() {}, setInterval:() => 1,
    setTimeout:(fn, ms) => { timers.push([fn, ms]); return timers.length; }, document:{getElementById:() => null},
    locks:new Set(), state:{settings:{addons:[{name:'sync', active:true}]}}, addons:() => list, addonLabel:a => a?.name, URL, main:node(),
    fetch:async url => { fetched.push(url); return {ok:true, json:async () => ({state:'ok', view:{blocks:[]}})}; },
  });
  vm.runInContext(fs.readFileSync(path.join(PAGES, 'settings.js'), 'utf8'), c);
  return {c, fetched, timers};
}
const LIST = [
  {name:'automation', active:true, dashboard:{label:'Automation'}},
  {name:'insights', active:true, dashboard:{label:'Insights'}, page:{path:'/'}},
  {name:'sync', active:true, dashboard:{label:'Sync'}},
  {name:'phone', active:true},
];

test('ORCH-3569: a page load fetches no add-on view by itself (each was 1.5-3.9 s over the private address)', () => {
  const {c, fetched, timers} = context(LIST);
  assert.equal(typeof c.warmAddons, 'undefined', 'no background fetch of every add-on after a load');
  assert.deepEqual(fetched, []);
  assert.equal(timers.length, 0);
});

test('fb22: hovering a menu entry fetches that view when it is not there yet, and only then', async () => {
  const {c, fetched} = context(LIST);
  await c.warmAddonView('automation');
  await c.warmAddonView('automation');
  await c.warmAddonView('insights');
  assert.deepEqual(fetched, ['/api/addon/automation']);
});

test('ORCH-3614: the view of a list kept in pages is asked for page by page, and a page past the end follows the answer', async () => {
  const {c, fetched} = context(LIST);
  const answers = [];
  c.fetch = async url => { fetched.push(url); return {ok: true, json: async () => answers.shift()}; };
  const paged = at => ({state: 'ok', view: {blocks: [{type: 'list', title: 'Saved lessons', items: [], page: {at, of: 3, from: (at - 1) * 50}}]}});
  answers.push(paged(1));
  await c.loadAddon('automation');
  assert.deepEqual(fetched, ['/api/addon/automation'], 'page 1 asks the plain way');
  vm.runInContext('addonPageAt.automation = 9', c);
  answers.push(paged(3));
  await c.loadAddon('automation');
  assert.equal(fetched[1], '/api/addon/automation?page=9');
  answers.push(paged(3));
  await c.loadAddon('automation');  // a refresh keeps the page that came back
  assert.equal(fetched[2], '/api/addon/automation?page=3');
});

// ORCH-5505: a shared copy makes no requests: the later pages of a long list are in the copy and Next picks them.
test('ORCH-5505: in a shared copy Next shows page 2 from the copy, Previous page 1 again, and nothing is fetched', async () => {
  const {c, fetched} = context(LIST);
  const paged = at => ({state: 'ok', view: {blocks: [{type: 'list', title: 'Saved lessons', count: 120, items: [{title: 'Lesson ' + (120 - (at - 1) * 50)}], page: {at, of: 3, from: (at - 1) * 50}}]}});
  vm.runInContext('snapshot = true', c);
  c.state.views = {automation: paged(1)};
  c.state.view_pages = {automation: {2: paged(2), 3: paged(3)}};
  const shown = () => vm.runInContext('addonViews.automation.view.blocks[0].items[0].title', c);
  await c.loadAddon('automation');
  assert.equal(shown(), 'Lesson 120');
  assert.equal(c.copyPagesHeld('automation'), 3);
  vm.runInContext('addonPageAt.automation = 2', c);   // the click on Next page
  await c.loadAddon('automation');
  assert.equal(shown(), 'Lesson 70', 'page 2, not page 1 again');
  vm.runInContext('addonPageAt.automation = 3', c);
  await c.loadAddon('automation');
  assert.equal(shown(), 'Lesson 20');
  vm.runInContext('addonPageAt.automation = 1', c);
  await c.loadAddon('automation');
  assert.equal(shown(), 'Lesson 120');
  vm.runInContext('addonPageAt.automation = 7', c);   // a page the copy does not hold: page 1, never an empty page
  await c.loadAddon('automation');
  assert.equal(shown(), 'Lesson 120');
  assert.equal(vm.runInContext('addonPageAt.automation', c), 1);
  assert.deepEqual(fetched, []);
  // a copy made before this fix holds page 1 only; the live dashboard holds no count at all
  delete c.state.view_pages;
  assert.equal(c.copyPagesHeld('automation'), 1);
  vm.runInContext('snapshot = false', c);
  assert.equal(c.copyPagesHeld('automation'), null);
});
