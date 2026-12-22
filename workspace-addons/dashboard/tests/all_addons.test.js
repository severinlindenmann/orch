'use strict';
// ORCH-3903 (owner picked A on ORCH-3699): the All add-ons page (pages/addons.js): which add-ons are on, which wait to be
// turned on, how Turn on works for each, the find box's words and the page sentence; the menu's way to the page.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {addonsList, addonsHit, addonsSentence, addonsCountWords} = require('../src/orch_dashboard/web/pages/addons.js');
const WEB = path.join(__dirname, '..', 'src', 'orch_dashboard', 'web');

const installed = [
  {name:'dashboard', label:'Dashboard', active:true},
  {name:'automation', label:'Automation', description:'Runs tickets on a schedule', active:true},
  {name:'sync', label:'Backup', description:'Keeps a copy of your tickets', active:true},
  {name:'lessons', label:'Lessons', description:'What helpers learned from your answers', active:false},
];
const available = [{name:'monitor', label:'Monitor', description:'Checks a page and makes a ticket'}, {name:'lessons', label:'Lessons'}];
const pages = [{name:'automation', label:'Automation', icon:'bolt', line:'3 schedules on', inMenu:true}];

test('on add-ons: a tile to the page with its live line and the in-menu tag; one without a page has no link', () => {
  const n = addonsList({installed, available, pages});
  assert.deepEqual(n.on.map(r => r.name), ['automation', 'sync']);
  assert.deepEqual(n.on[0], {name:'automation', label:'Automation', icon:'bolt', line:'3 schedules on', href:'#addon/automation', inMenu:true});
  assert.equal(n.on[1].href, null);
  assert.equal(n.on[1].line, 'Keeps a copy of your tickets');
  assert.equal(n.on[1].inMenu, false);
});

test('off add-ons: installed ones use the Settings switch, shipped ones not added yet the Add window; no twins, no dashboard', () => {
  const n = addonsList({installed, available, pages});
  assert.deepEqual(n.off.map(r => [r.name, r.how]), [['lessons', 'switch'], ['monitor', 'add']]);
  assert.equal(n.total, 4);
  assert.ok(![...n.on, ...n.off].some(r => r.name === 'dashboard'));
});

test('bad input draws an empty page, never throws', () => {
  for (const src of [null, {}, {installed:'x', available:[null, 3, {}], pages:{}}]) assert.deepEqual(addonsList(src), {on:[], off:[], total:0});
});

test('the find box: every typed word somewhere in the name, label or line', () => {
  assert.ok(addonsHit('', 'Automation'));
  assert.ok(addonsHit('sched auto', 'automation', 'Automation', '3 schedules on'));
  assert.ok(!addonsHit('backup', 'automation', 'Automation'));
});

test('the page sentence says how many are on and how many more there are', () => {
  assert.equal(addonsSentence({on:[1, 2], off:[1]}), 'Extra pages for your workspace. 2 on, 1 more to turn on.');
  assert.equal(addonsSentence({on:[1], off:[]}), 'Extra pages for your workspace. 1 on.');
  assert.equal(addonsSentence({on:[], off:[1]}), 'Extra pages for your workspace. 1 to turn on.');
  assert.equal(addonsSentence({on:[], off:[]}), 'Extra pages for your workspace. None are installed yet.');
});

test('the page is served, loaded before app.js, routed, and reached from the menu and Search', () => {
  const html = fs.readFileSync(path.join(WEB, 'index.html'), 'utf8'), app = fs.readFileSync(path.join(WEB, 'app.js'), 'utf8');
  assert.ok(html.indexOf('pages/addons.js') > 0 && html.indexOf('pages/addons.js') < html.indexOf('src="app.js"'));
  assert.match(fs.readFileSync(path.join(WEB, '..', 'server.py'), 'utf8'), /\|addons\|/);
  assert.match(app, /hash === '#addons'/);
  assert.match(app, /'All add-ons…'/);
  assert.match(app, /'Turn on add-ons'/);
  assert.match(fs.readFileSync(path.join(WEB, 'pages', 'search.js'), 'utf8'), /href:'#addons'/);
});

test('a read-only copy has no All add-ons: no menu row, no route, no Search entry (it has no add-on list)', () => {
  const app = fs.readFileSync(path.join(WEB, 'app.js'), 'utf8'), search = fs.readFileSync(path.join(WEB, 'pages', 'search.js'), 'utf8');
  assert.match(app, /hash === '#addons' && !snapshot/);
  assert.match(app, /const all = snapshot \|\| !window\.DashAddons/);
  assert.match(search, /window\.DashAddons && !snapshot\) own\.push\(\{id:'addons'/);
});

test('the menu number counts only the installed and shipped lists, not every page line', () => {
  const src = fs.readFileSync(path.join(WEB, 'pages', 'addons.js'), 'utf8');
  assert.match(src, /count:\(\) => addonsList\(\{installed:array\(state\?\.settings\?\.addons\), available:array\(state\?\.settings\?\.available\)\}\)\.total/);
});

test('an add-on page status line keeps its tone as a kit dot: good green, warning amber, error red, neutral none', () => {
  const vm = require('node:vm');
  const settings = fs.readFileSync(path.join(WEB, 'pages', 'settings.js'), 'utf8');
  const code = /const ADDON_DOT = [^\n]+\nfunction addonStatusDot[^\n]+/.exec(settings);
  assert.ok(code, 'addonStatusDot is in settings.js');
  const box = {};
  vm.runInNewContext(code[0] + '\nthis.dot = addonStatusDot;', box);
  assert.deepEqual(['good', 'warn', 'warning', 'bad', 'error', 'working', 'neutral', undefined, 'other'].map(box.dot),
    ['ok', 'warn', 'warn', 'err', 'err', 'work', '', '', '']);
  assert.match(settings, /h\('span', \{className:'dot-' \+ tone, 'aria-hidden':'true'\}\)/);
  assert.match(settings, /span\.dataset\.tone = tone \|\| 'neutral'/);
});

// ORCH-4100: the Live tile said 'Nobody working now' while the menu's Live row said '46 working': the page was drawn
// before the Live bar's list arrived and only the menu's row followed the list. Now the tile's line follows it too.
test('the Live tile says the same number as the menu and follows the Live bar list', () => {
  const {addonsLiveLine} = require('../src/orch_dashboard/web/pages/addons.js');
  assert.equal(addonsLiveLine(46), '46 working');
  assert.equal(addonsLiveLine(0), 'Nobody working now');
  const app = fs.readFileSync(path.join(WEB, 'app.js'), 'utf8');
  assert.match(app, /window\.DashSearch\?\.working\?\.\(\) \|\| 0, text = n \? n \+ ' working'/);  // the menu's source
  const vm = require('node:vm');
  const handlers = {}, tile = {dataset:{find:'live Live Nobody working now'}};
  const line = {textContent:'Nobody working now', closest:() => tile};
  let working = 46;
  const window = {addEventListener:(k, f) => { handlers[k] = f; }, DashSearch:{working:() => working}};
  const document = {querySelectorAll:q => q === '[data-key="addons-live-line"]' ? [line] : []};
  vm.runInNewContext(fs.readFileSync(path.join(WEB, 'pages', 'addons.js'), 'utf8'), {window, document});
  handlers['orch:live-sessions']();
  assert.equal(line.textContent, '46 working');
  assert.equal(tile.dataset.find, 'live Live 46 working');
  working = 0;
  handlers['orch:live-sessions']();
  assert.equal(line.textContent, 'Nobody working now');
});

test('E2E r12 #20: the menu count means the same in every workspace: on of all, the total alone when all are on', () => {
  assert.equal(addonsCountWords(addonsList({installed, available, pages})), '2 of 4');
  const all = addonsList({installed:installed.map(r => ({...r, active:true})), available:[]});
  assert.equal(addonsCountWords(all), '3');
  assert.equal(addonsCountWords(addonsList({})), '');
  const app = fs.readFileSync(path.join(WEB, 'app.js'), 'utf8');
  assert.match(app, /DashAddons\?\.countWords\?\.\(\)/, 'the menu row reads the words, not the bare total');
});

// ORCH-4743: an add-on made here needs a yes to its card, so no Turn on button may send the plain switch for it.
function clickTurnOn(addon) {
  const app = fs.readFileSync(path.join(WEB, 'app.js'), 'utf8');
  const from = app.indexOf("  if (action === 'settings-addon') {"), to = app.indexOf("  if (action === 'addon-remove') {", from);
  assert.ok(from > 0 && to > from);
  const seen = [];
  const c = vm.createContext({seen, state:{settings:{addons:[addon]}, addons:[]}, settingsBusy:new Set(), array:v => Array.isArray(v) ? v : [], render() {},
    addonRowLabel:a => a.name, addonSet() {}, ownOpenCard:async n => { seen.push('card ' + n); },
    settingsConfirm:title => { seen.push('ask ' + title); }, settingsSend:async (op, a) => { seen.push(op + ' ' + a.on); return {ok:true}; }});
  const run = vm.runInContext('(async (action, control) => {\n' + app.slice(from, to) + '\n})', c);
  return run('settings-addon', {dataset:{name:addon.name}}).then(() => seen);
}
test('Turn on of an add-on made here opens its card; turning it off, and every other add-on, stays the switch', async () => {
  for (const s of ['new', 'changed', 'off']) assert.deepEqual(await clickTurnOn({name:'ink', active:false, own:{state:s}}), ['card ink']);
  assert.deepEqual(await clickTurnOn({name:'ink', active:true, own:{state:'on'}}), ['addon.set false']);
  assert.deepEqual(await clickTurnOn({name:'lessons', active:false}), ['ask Turn on lessons?']);
});
