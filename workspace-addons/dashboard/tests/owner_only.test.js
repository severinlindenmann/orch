'use strict';
// ORCH-4980: the page greys what only the owner may do, from the server's own list (pages/owneronly.js).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const web = path.join(__dirname, '../src/orch_dashboard/web');
const file = path.join(web, 'pages/owneronly.js');
const {ownerMay, OWNER_CONTROLS, OWNER_SETTINGS_OPEN} = require(file);
const MAY = {ops:['ticket.edit', 'session.new'], acts:[['services', 'list']], why:'Only the owner can do this.'};

test('the owner may do everything; another person only what the server lists', () => {
  assert.equal(ownerMay(null, 'config.agent.add'), true);
  assert.equal(ownerMay(MAY, 'ticket.edit'), true);
  assert.equal(ownerMay(MAY, 'config.agent.add'), false);
  assert.equal(ownerMay(MAY, 'session.new', {kind:'empty'}), true);
  assert.equal(ownerMay(MAY, 'session.new', {kind:'terminal'}), false);
  assert.equal(ownerMay(MAY, 'addon.act', {addon:'services', verb:'list'}), true);
  assert.equal(ownerMay(MAY, 'addon.act', {addon:'services', verb:'start'}), false);
});

// a control as the page has it: greyed, and the sentence that is put behind it
const control = (more = {}) => ({disabled:false, hidden:false, closest:() => null, matches:() => false, nextElementSibling:null,
  after(n) { this.nextElementSibling = n; }, ...more});
function page(hits) {
  const ctx = {seen:0, requestAnimationFrame:f => f(), shownAddon:() => 'services', route:() => ({}),
    MutationObserver:class { constructor(f) { ctx.changed = f; } observe() { ctx.seen++; } disconnect() { ctx.seen--; } },
    document:{body:{}, createElement:() => ({dataset:{}}), querySelectorAll:sel => hits[sel] || []}};
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(file, 'utf8'), ctx);
  return ctx;
}

test('for the owner nothing is watched and nothing is greyed', () => {
  const start = {disabled:false}, c = page({[OWNER_CONTROLS[0][0]]:[start]});
  c.ownerOnlySet(undefined);
  assert.equal(c.seen, 0);
  assert.equal(start.disabled, false);
});

test('for another person the owner controls are greyed with why, again after a redraw; Settings stays readable', () => {
  const start = control(), list = {disabled:false, dataset:{verb:'list'}}, stop = {disabled:false, dataset:{verb:'stop'}};
  const save = {disabled:false, matches:() => false}, find = {disabled:false, matches:() => true};
  const c = page({[OWNER_CONTROLS[0][0]]:[start], '[data-addon-act], [data-addon-prompt]':[list, stop],
    '.settings-content':[{querySelectorAll:() => [save, find]}]});
  c.ownerOnlySet(MAY);
  assert.equal(c.seen, 1);
  assert.deepEqual([start, list, stop, save, find].map(x => x.disabled), [true, false, true, true, false]);
  assert.equal(start.title, MAY.why);
  start.disabled = false;  // a redraw took it away
  c.changed();
  assert.equal(start.disabled, true);
});

test('the Edit button of a repeat is grey like the other buttons of its row: only Save was refused (full test, 28 Dec)', () => {
  const edit = {disabled:false}, sel = OWNER_CONTROLS.map(c => c[0]).find(s => s.includes('[data-addon-edit]'));
  assert.ok(sel);
  page({[sel]:[edit]}).ownerOnlySet(MAY);
  assert.deepEqual([edit.disabled, edit.title], [true, MAY.why]);
});

test('Locked mode and All sites are grey like the other buttons of the Browser page (full test, 28 Dec)', () => {
  const sel = OWNER_CONTROLS.map(c => c[0]).find(s => s.includes('[data-browse-act="add"]'));
  for (const act of ['open', 'add', 'confirm', 'remove', 'lock', 'all']) assert.ok(sel.includes('[data-browse-act="' + act + '"]'), act);
});

test('ORCH-5653: signed in while the page scripts still load (settings.js is there, app.js with route() is not)', () => {
  const start = control(), c = page({[OWNER_CONTROLS[0][0]]:[start]});
  delete c.route;
  c.shownAddon = () => c.route().id;  // as pages/settings.js: route() comes with app.js, the last script
  c.ownerOnlySet(MAY);
  assert.equal(start.disabled, true);
  c.route = () => ({id:'services'});
  const list = {disabled:false, dataset:{verb:'list'}}, stop = {disabled:false, dataset:{verb:'stop'}};
  const all = c.document.querySelectorAll;
  c.document.querySelectorAll = sel => sel.startsWith('[data-addon-act]') ? [list, stop] : all(sel);
  c.changed();
  assert.deepEqual([list.disabled, stop.disabled], [false, true]);
});

test('login.js hands the list over, before the dashboard draws who is signed in', () => {
  const src = fs.readFileSync(path.join(web, 'login.js'), 'utf8'), html = fs.readFileSync(path.join(web, 'index.html'), 'utf8');
  assert.ok(src.indexOf('ownerOnlySet?.(me.may)') > 0 && src.indexOf('ownerOnlySet?.(me.may)') < src.indexOf('if (me.own_name)'));
  assert.ok(html.indexOf('pages/owneronly.js') > 0 && html.indexOf('pages/owneronly.js') < html.indexOf('src="login.js"'));
});

test('Copy path and the Copy beside an address stay usable for a person who is not the owner', () => {
  // ORCH-5143: these buttons copy their words with data-copy-text (data-copy is a link)
  const open = OWNER_SETTINGS_OPEN.split(',').map(s => s.trim());
  assert.ok(open.includes('[data-copy-text]') && open.includes('[data-copy]'));
  const settings = fs.readFileSync(path.join(web, 'pages', 'settings.js'), 'utf8');
  assert.match(settings, /'data-copy-text':String\(settings\.folder\)/);
});

test('full test: the page knows when who is signed in was read, also for the owner', () => {
  const c = page({});
  assert.equal(vm.runInContext('ownerOnly.known', c), false);
  c.ownerOnlySet(undefined);
  assert.equal(vm.runInContext('ownerOnly.known', c), true);
});

// ORCH-6586: on a phone no mouse shows why a control is grey.
test('one short sentence stands where a grey button was; a switch stays and gets the sentence behind it', () => {
  const start = control(), sw = control({matches:s => s === '.switch'}), menu = control({closest:s => s.includes('menu') ? {} : null});
  const here = '[data-action="switch-here"], [data-key="review-paused-on"]', queue = '[data-action="queue-switch"], [data-key^="review-switch-"]';
  const c = page({'[data-action="start"]':[start], [here]:[], [queue]:[sw, menu],
    '[data-action="queue-switch"], [data-action="queue-step"], [data-action="switch-here"]':[sw, menu]});
  c.ownerOnlySet(MAY);
  assert.deepEqual([start.hidden, start.nextElementSibling.textContent], [true, 'Ask the owner to start it.']);
  assert.deepEqual([sw.hidden, sw.disabled, sw.nextElementSibling.textContent], [false, true, 'Only the owner can change this.']);
  assert.equal(menu.nextElementSibling, null, 'not inside a menu');
  const first = start.nextElementSibling;
  c.changed();
  assert.equal(start.nextElementSibling, first, 'said once');
});
test('Start it again of a stopped merge queue: who to ask stands there at once (ORCH-6915)', () => {
  const again = control({dataset:{verb:'start-queue'}});
  const c = page({'[data-verb="start-queue"]':[again], '[data-addon-act], [data-addon-prompt]':[again]});
  c.ownerOnlySet(MAY);
  assert.deepEqual([again.disabled, again.hidden, again.nextElementSibling.textContent], [true, true, 'Ask the owner to start it again.']);
});
test('Automation says on top why its buttons are grey, and nothing to the owner (ORCH-6915)', () => {
  const c = page({});
  c.h = (tag, attrs, ...kids) => ({tag, attrs, kids});
  assert.equal(c.ownerRepeatsNote(), null);
  c.ownerOnlySet(MAY);
  const note = c.ownerRepeatsNote();
  assert.equal(note.kids[0].kids[0], 'Only the owner can change this page. Ask the owner.');
  assert.equal(note.attrs.className, 'banner slim');
  const src = fs.readFileSync(path.join(web, 'pages', 'settings.js'), 'utf8');
  assert.match(src, /if \(panelOf\(id\) === 'repeats'\) \{[\s\S]{0,900}ownerRepeatsNote\(\) : null, addonHost\(id\)/);
});
test('the open add-on pages hear it too, and the page draws again with it', () => {
  const c = page({}), told = [];
  Object.assign(c, {embedFrames:() => [{contentWindow:'frame'}], postWindowWide:w => told.push(w), render:() => told.push('render')});
  vm.runInContext('var state = {}', c);
  c.ownerOnlySet(undefined);
  assert.deepEqual(told, []);
  c.ownerOnlySet(MAY);
  assert.deepEqual(told, ['render', 'frame']);
});
test('Skills, Monitor and Usage carry the sentence, and their buttons are marked for it', () => {
  const read = f => fs.readFileSync(path.join(__dirname, '../..', f), 'utf8');
  for (const [name, words] of [['skills', 'skills and services'], ['monitor', 'this page'], ['usage', 'accounts and rules']]) {
    const html = read(name + '/src/orch_' + name + '/web/index.html');
    assert.ok(html.includes('owner-note" role="status"><p>Only the owner can change ' + words + '. Ask the owner for a change.</p>'), name);
  }
  assert.match(read('monitor/src/orch_monitor/web/monitor.js'), /'data-owner-act': '', text: a\.label, onclick: e => act\(/);
  const skills = read('skills/src/orch_skills/web/skills.js');
  for (const word of ["text: 'New skill'", "text: 'Restore'", "text: 'Edit'", "text: it.on ? 'Turn off'", "text: ACT[v]"]) {
    const at = skills.indexOf("'data-owner-act': '', " + word);
    assert.ok(at > 0, word);
  }
  const kit = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.css'), 'utf8');
  assert.match(kit, /html\[data-not-owner\] \[data-owner-act\]\{display:none!important\}/);
});
