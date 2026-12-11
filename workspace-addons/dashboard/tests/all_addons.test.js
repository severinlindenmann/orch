'use strict';
// ORCH-3903 (owner picked A on ORCH-3699): the All add-ons page (pages/addons.js): which add-ons are on, which wait to be
// turned on, how Turn on works for each, the find box's words and the page sentence; the menu's way to the page.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {addonsList, addonsHit, addonsSentence} = require('../src/orch_dashboard/web/pages/addons.js');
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
