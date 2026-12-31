// ORCH-5049: a page drawn from a view asks for it as soon as Turn on is answered (it waited for its 15 s turn), and says
// so with Start when its background work has stopped, like Home.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const helpers = require('../src/orch_dashboard/web/helpers.js');
const PAGES = path.join(__dirname, '../src/orch_dashboard/web/pages');

const el = (tag, props, ...kids) => ({tag, props:props || {}, attrs:{}, dataset:{}, children:[], kids:kids.flat().filter(k => k != null), addEventListener() {}, append() {}, querySelectorAll:() => [], querySelector:() => null});
function context(services = []) {
  const fetched = [];
  const c = vm.createContext({
    window:{DashHelpers:helpers, orch:{toast() {}}}, localStorage:{getItem:() => null, setItem() {}},
    h:el, fragment:(...k) => el('frag', {}, ...k), el:() => el('x'), button:() => el('button'), iconEl:() => el('i'), array:v => Array.isArray(v) ? v : [],
    snapshot:false, clean:v => String(v ?? ''), time:() => '', today:() => '2026-12-23', render() {}, route:() => ({kind:'addon', id:'services'}), location:{hash:'#addon/services'},
    requestAnimationFrame:fn => fn(), queueMicrotask() {}, clearTimeout() {}, clearInterval() {}, setInterval:() => 1, setTimeout:() => 1,
    document:{getElementById:() => null, querySelector:() => null}, slowNote() {}, skeletonFor:() => el('skeleton'), OrchBlocks:{appHash:() => null},
    locks:new Set(), state:{settings:{addons:[]}, services}, addons:() => [{name:'services', dashboard:{label:'Services'}}], URL, main:el('main'),
    fetch:async url => { fetched.push(url); return {ok:true, json:async () => ({state:'ok', view:{blocks:[]}})}; },
  });
  vm.runInContext(fs.readFileSync(path.join(PAGES, 'settings.js'), 'utf8') + '\nthis.body = addonBody; this.skipped = addonSkipped; this.views = addonViews;', c);
  return {c, fetched};
}
const find = (n, key) => !n || typeof n === 'string' ? null : n.props?.['data-key'] === key ? n : (n.kids || []).map(k => find(k, key)).find(Boolean) || null;
const text = n => n == null ? '' : typeof n === 'string' ? n : (n.kids || []).map(text).join('');

test('the page asks for its view right after the answer of Turn on, once, without waiting for its timer', async () => {
  const {c, fetched} = context();
  await c.settingsSend('addon.set', {name:'services', on:true}, 'addon-services', async () => {
    c.startAddon('services');  // the page opens while the add-on is still being turned on
    assert.deepEqual(fetched, [], 'not before the answer');
    return {ok:true};
  });
  assert.deepEqual(fetched, ['/api/addon/services']);
  assert.equal(c.skipped.size, 0);
});

test('while the page still waits for a possible restart it already reads its view; a failure there shows nothing', async () => {
  for (const [answer, shown] of [[{state:'ok', view:{blocks:[]}}, true], [{state:'error', message:'no'}, false], [null, false]]) {
    const {c, fetched} = context();
    let during;
    c.fetch = async url => { fetched.push(url); if (!answer) throw new Error('cut off'); return {ok:true, json:async () => answer}; };
    const run = c.settingsSend('addon.set', {name:'services', on:true}, 'addon-services', async () => {
      c.startAddon('services');
      await c.addonPeek('services');
      during = !!c.views.services;
      return {ok:true};
    });
    await run;
    assert.equal(during, shown);
    assert.deepEqual(fetched, ['/api/addon/services', '/api/addon/services'], 'and once more after the wait');
  }
});

test('the page that asks during the wait is the one just turned on, right after the answer', () => {
  const app = fs.readFileSync(path.join(PAGES, '../app.js'), 'utf8');
  const set = app.slice(app.indexOf('async function addonSet('), app.indexOf('async function addonUninstall('));
  assert.ok(set.indexOf('addonPeek(name)') > 0 && set.indexOf('addonPeek(name)') < set.indexOf('afterRestart('));
});

test('while another add-on is still changing the page waits for that one too', async () => {
  const {c, fetched} = context();
  let done;
  const other = c.settingsSend('addon.set', {name:'files', on:true}, 'addon-files', () => new Promise(r => { done = r; }));
  await c.settingsSend('addon.set', {name:'services', on:true}, 'addon-services', async () => { c.startAddon('services'); return {ok:true}; });
  assert.deepEqual(fetched, []);
  done({ok:true});
  await other;
  assert.deepEqual(fetched, ['/api/addon/services']);
});

const A = {name:'services', dashboard:{label:'Services'}};
test('a view page whose background work has stopped shows the notice of Home, with Start for that add-on only', () => {
  const {c} = context([{addon:'services', running:false}]);
  const page = c.body(A, {state:'ok', view:{blocks:[]}});
  assert.match(text(find(page, 'page-stopped')), /^Services has stopped\. Its work waits\./);
  assert.equal(find(page, 'page-start').props['data-action'], 'start');
  assert.equal(find(page, 'page-start').props['data-name'], 'services');
  assert.equal(text(find(page, 'page-start')), 'Start Services');
});

test('no notice while it runs or is off on purpose, and never two: a view with its own Start keeps that one', () => {
  for (const s of [{running:true}, {running:false, idle:true}]) {
    assert.equal(find(context([{addon:'services', ...s}]).c.body(A, {state:'ok', view:{blocks:[]}}), 'page-stopped'), null);
  }
  const own = {blocks:[], notice:'Services is stopped: nothing is checked.', notice_tone:'warn', button:{label:'Start', action:{op:'addon.start'}}};
  const page = context([{addon:'services', running:false}]).c.body(A, {state:'ok', view:own});
  assert.equal(find(page, 'page-stopped'), null);
  assert.match(text(page), /nothing is checked\.Start$/);
});

test("the page's own turn asks nothing while its last ask is still open (ORCH-5741)", async () => {
  const {c, fetched} = context();
  let turn, done;
  c.setInterval = fn => { turn = fn; return 1; };
  c.fetch = url => { fetched.push(url); return new Promise(ok => { done = () => ok({ok:true, json:async () => ({state:'ok', view:{blocks:[]}})}); }); };
  const settle = () => new Promise(setImmediate);
  c.startAddon('services');
  turn(); turn();
  assert.equal(fetched.length, 1);
  done(); await settle();
  assert.equal(fetched.length, 1, 'and none follows it by itself');
  turn();
  assert.equal(fetched.length, 2);
  done(); await settle();
});
