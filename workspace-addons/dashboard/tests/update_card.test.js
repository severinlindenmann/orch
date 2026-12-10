// Settings > About & updates: installed + newest release, what changed, one Update button, the steps, "Updated 15 → 16".
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/settings.js'), 'utf8');
const block = src.slice(src.indexOf('// ---- About & updates'), src.indexOf('// An agent that is started with a command'));
function node(tag, attrs = {}, children = []) {
  return {tag, attrs, children:children.flat(Infinity).filter(c => c != null && c !== false), dataset:{}, listeners:{},
    addEventListener(t, fn) { (this.listeners[t] ||= []).push(fn); }};
}
const text = n => n == null ? '' : typeof n === 'string' ? n : (n.children || []).map(text).join(' ').replace(/\s+/g, ' ').trim();
// the Tools card (ORCH-589) and Restart dashboard (ORCH-3781) sit in the same panel; these tests look at the update only
const all = (n, f) => !n || typeof n !== 'object' || ['settings-tools', 'settings-dashboard-restart'].includes(n.attrs?.['data-key']) ? [] : [...(f(n) ? [n] : []), ...(n.children || []).flatMap(x => all(x, f))];
let companion = {};
function context(info, meetings = false) {
  const posts = [], listeners = {}, store = {};
  const c = vm.createContext({
    state:meetings ? {settings:{addons:[{name:'personal', active:true}]}} : {}, settingsTab:'about', h:(tag, attrs, ...kids) => node(tag, attrs || {}, kids), array:v => Array.isArray(v) ? v : [], clean:v => String(v ?? ''), snapshot:false,
    settingsText:(tag, attrs, v) => node(tag, attrs || {}, [v]), render() {}, route:() => ({kind:'settings'}),
    button:(t, cls, fn) => { const b = node('button', {className:'btn ' + cls}, [t]); b.listeners.click = [fn]; return b; },
    sessionStorage:{getItem:k => store[k] ?? null, setItem:(k, v) => { store[k] = v; }},
    window:{UI:{stamp:v => 'stamp:' + v}, addEventListener:(name, fn) => { listeners[name] = fn; }},
    fetch:async (url, opt) => url === '/api/update-info' ? {ok:true, json:async () => info}
      : String(url).startsWith('/api/tool-updates') ? {ok:true, json:async () => ({tools:[]})}
      : url === '/api/companion' ? {ok:true, json:async () => companion}
      : (posts.push(JSON.parse(opt.body)), {status:202, text:async () => 'Update started.'}),
  });
  vm.runInContext(block, c);
  return {c, posts, fire:detail => listeners['orch-update-state']({detail})};
}
const INFO = {installed:{label:'orch 15', release:15}, newest:{label:'orch 16', release:16}, update_available:true,
  changes:['Helpers tidy up new tickets', 'Sync shows where your copy lives'], source:'https://github.com/o/orch (main)'};

test('shows installed, newest, what changed and one Update button', async () => {
  const {c} = context(INFO);
  c.aboutPanel(); await new Promise(r => setImmediate(r));  // first call loads, second call shows
  const view = c.aboutPanel(), t = text(view);
  assert.match(t, /Installed orch 15/); assert.match(t, /orch 16 is ready to install/);
  assert.match(t, /Helpers tidy up new tickets/); assert.match(t, /Sync shows where your copy lives/);
  const buttons = all(view, n => n.tag === 'button');
  assert.deepEqual(buttons.map(b => text(b)), ['Update to 16']);
});

test('up to date: no button; unknown newest says so plainly', async () => {
  let {c} = context({...INFO, update_available:false, changes:[]});
  c.aboutPanel(); await new Promise(r => setImmediate(r));
  assert.match(text(c.aboutPanel()), /You have the newest version/);
  assert.equal(all(c.aboutPanel(), n => n.tag === 'button').length, 0);
  ({c} = context({installed:{label:'orch 15'}, newest:null, update_available:false, changes:[]}));
  c.aboutPanel(); await new Promise(r => setImmediate(r));
  assert.match(text(c.aboutPanel()), /Could not check for a newer version/);
  // the error has a next step: Check again reads the install source once more
  const again = all(c.aboutPanel(), n => n.tag === 'button' && text(n) === 'Check again');
  assert.equal(again.length, 1); assert.equal(again[0].dataset['key'] ?? again[0].dataset.key, 'update-check-again');
  // A test version still checks its source; a failed check must not claim checks are skipped.
  ({c} = context({installed:{label:'orch main f093f5c5', sha:'f093f5c5'.padEnd(40, '0'), release:null}, newest:null, update_available:false, changes:[], ref:'main'}));
  c.aboutPanel(); await new Promise(r => setImmediate(r));
  const branch = text(c.aboutPanel());
  assert.match(branch, /Could not check for a newer version/); assert.doesNotMatch(branch, /checks are skipped/i);
});

test('click posts update.start once, then steps, restart and "Updated 15 → 16"', async () => {
  const {c, posts, fire} = context(INFO);
  c.aboutPanel(); await new Promise(r => setImmediate(r));
  const [btn] = all(c.aboutPanel(), n => n.tag === 'button');
  await btn.listeners.click[0]();
  assert.deepEqual(posts, [{op:'update.start', args:{}}]);
  let t = text(c.aboutPanel());
  for (const s of ['Downloading', 'Installing', 'Restarting', 'Done']) assert.match(t, new RegExp(s));
  assert.equal(all(c.aboutPanel(), n => n.tag === 'button').length, 0, 'no second click while running');
  fire({state:'unreachable'});
  assert.equal(all(c.aboutPanel(), n => n.attrs['aria-current'] === 'step').length, 1);
  assert.match(text(all(c.aboutPanel(), n => n.attrs['aria-current'] === 'step')[0]), /Restarting/);
  const after = {installed:{label:'orch 16', release:16}, newest:{label:'orch 16', release:16}, update_available:false, changes:[]};
  c.fetch = async () => ({ok:true, json:async () => after});
  vm.runInContext('fetch = async () => ({ok:true, json:async () => (' + JSON.stringify(after) + ')})', c);
  fire({state:'finished'}); await new Promise(r => setImmediate(r));
  t = text(c.aboutPanel());
  assert.match(t, /Updated 15 → 16/);
});

test('a failed update says why in plain words and offers Try again', () => {
  const {c, fire} = context(INFO);
  fire({state:'failed', reason:'The download stopped.'});
  const t = text(c.aboutPanel());
  assert.match(t, /The update did not finish: The download stopped\. orch is still the old version\./);
  assert.deepEqual(all(c.aboutPanel(), n => n.tag === 'button').map(b => text(b)), ['Try again']);
});

// issue 957: Release / Development build on the Installed line, one click to switch (the same update.start)
test('a release says so and offers the test version in one click', async () => {
  const {c, posts} = context({...INFO, build:'release'});
  c.aboutPanel(); await new Promise(r => setImmediate(r));
  const view = c.aboutPanel(), t = text(view);
  assert.match(t, /Installed orch 15 Release/);
  assert.match(t, /Switch to test version Installs the newest changes, not yet tested as a release, and restarts\. Your helpers keep their work\./);
  const btn = all(view, n => n.tag === 'button').find(b => text(b) === 'Switch to test version');
  assert.ok(btn);
  await btn.listeners.click[0]();
  assert.deepEqual(posts, [{op:'update.start', args:{to:'development'}}]);
});

test('a development build says so plainly and switches back to the release', async () => {
  const {c, posts} = context({...INFO, build:'development'});
  c.aboutPanel(); await new Promise(r => setImmediate(r));
  const view = c.aboutPanel(), t = text(view);
  assert.match(t, /Test version The newest changes, not yet tested as a release\. Switch to release Installs the newest release and restarts\./);
  assert.doesNotMatch(t, /Installed orch 15 Release|branch/);
  const btn = all(view, n => n.tag === 'button').find(b => text(b) === 'Switch to release');
  await btn.listeners.click[0]();
  assert.deepEqual(posts, [{op:'update.start', args:{to:'release'}}]);
  // while it runs: no switch button
  assert.equal(all(c.aboutPanel(), n => n.tag === 'button' && /Switch/.test(text(n))).length, 0);
});

test('no build known: no badge and no switch', async () => {
  const {c} = context(INFO);
  c.aboutPanel(); await new Promise(r => setImmediate(r));
  assert.doesNotMatch(text(c.aboutPanel()), /Release|Test version|Switch/);
});

test('while checking: skeleton lines for Installed, Newest and Tools, never a bare "…"', () => {
  const {c} = context(INFO);
  c.skeletonLines = (label, n, key) => node('div', {className:'skeleton-late', 'data-key':key}, [label]);
  const keys = [], walk = n => { if (!n || typeof n !== 'object') return; if ((n.attrs?.className || '').includes('skeleton-late')) keys.push(n.attrs['data-key']); (n.children || []).forEach(walk); };
  const view = c.aboutPanel(); walk(view);
  assert.deepEqual(keys, ['update-installed', 'update-loading', 'tools-loading']);
  assert.ok(!all(view, n => n.tag === 'strong' && text(n) === '…').length);
});

// orch Companion (ORCH-1721): version, what it does, Mac only and one Download link
test('orch Companion card: newest version and its download, the release list when GitHub had no answer', async () => {
  const card = view => { let hit = null; const walk = n => { if (!n || typeof n !== 'object') return; if (n.attrs?.['data-key'] === 'settings-companion') hit = n; (n.children || []).forEach(walk); }; walk(view); return hit; };
  const link = n => { let a = null; const walk = x => { if (!x || typeof x !== 'object') return; if (x.tag === 'a') a = x; (x.children || []).forEach(walk); }; walk(n); return a; };
  companion = {version:'0.1.1', url:'https://github.com/severinlindenmann/orch/releases/download/companion-v0.1.1/orch-Companion-0.1.1.zip', page:'https://github.com/severinlindenmann/orch/releases/tag/companion-v0.1.1'};
  // Meetings off (Personal add-on missing or off): no Companion card, and GitHub is not asked for it
  let {c} = context(INFO);
  c.aboutPanel(); await new Promise(r => setImmediate(r));
  assert.equal(card(c.aboutPanel()), null);
  c.state.settings = {addons:[{name:'personal', active:false}, {name:'automation', active:true}]};
  assert.equal(card(c.aboutPanel()), null);
  // Meetings on: the card shows
  ({c} = context(INFO, true));
  assert.match(text(card(c.aboutPanel())), /Looking for the newest version/);
  await new Promise(r => setImmediate(r));
  let k = card(c.aboutPanel());
  assert.match(text(k), /orch Companion Records your calls and adds them to Meetings/); assert.match(text(k), /Version 0\.1\.1 · Mac only for now/);
  assert.equal(text(link(k)), 'Download for Mac'); assert.equal(link(k).attrs.href, companion.url);
  companion = {page:'https://github.com/severinlindenmann/orch/releases?q=companion'};
  ({c} = context(INFO, true)); c.aboutPanel(); await new Promise(r => setImmediate(r));
  k = card(c.aboutPanel());
  assert.doesNotMatch(text(k), /Version/); assert.match(text(k), /Mac only for now/);
  assert.equal(text(link(k)), 'See downloads'); assert.equal(link(k).attrs.href, companion.page);
  companion = {url:'javascript:alert(1)', version:'9', page:'https://evil.example/'};
  ({c} = context(INFO, true)); c.aboutPanel(); await new Promise(r => setImmediate(r));
  assert.equal(link(card(c.aboutPanel())).attrs.href, 'https://github.com/severinlindenmann/orch/releases?q=companion');
  companion = {};
});


test('W-062: successful update and failed check are independent facts; outlined retry recovers', async () => {
  const {c} = context({...INFO, newest:null, checked_at:1800000060});
  c.state.auto_update_note = {state:'updated', at:1800000000};
  c.aboutPanel(); await new Promise(r => setImmediate(r));
  const page = c.aboutPanel();
  assert.match(text(page), /Updated stamp:1800000000000/);
  assert.match(text(page), /Could not check for a newer version; last checked stamp:1800000060000/);
  const retry = all(page, n => n.tag === 'button' && text(n) === 'Check again')[0];
  assert.equal(retry.attrs.className, 'btn outline');
  c.fetch = async () => ({ok:true, json:async () => ({...INFO, update_available:false})});
  retry.listeners.click[0](); await new Promise(r => setImmediate(r));
  assert.match(text(c.aboutPanel()), /You have the newest version/);
  assert.match(text(c.aboutPanel()), /Updated stamp:1800000000000/);
});

test('W-062: failed update is never labelled as updated', async () => {
  const {c} = context({...INFO, newest:null});
  c.state.auto_update_note = {state:'failed', at:1800000000};
  c.aboutPanel(); await new Promise(r => setImmediate(r));
  assert.doesNotMatch(text(c.aboutPanel()), /Updated stamp/);
  assert.match(text(c.aboutPanel()), /no check time recorded/);
});
