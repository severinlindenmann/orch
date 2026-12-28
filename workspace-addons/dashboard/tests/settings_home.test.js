'use strict';
// ORCH-4149 Settings layout M: What helpers may do (draft C's table) sends only settings that exist today. The three
// folder lines stand for one setting (workspace.permissions); a set of rules is one list of steps, Never asks only
// with the confirm; every page of the home is a real address.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const web = path.join(__dirname, '../src/orch_dashboard/web');
const src = fs.readFileSync(path.join(web, 'pages/settings-home.js'), 'utf8');
const ctx = {module: {exports: {}}, array: v => Array.isArray(v) ? v : []};
vm.createContext(ctx);
vm.runInContext(src, ctx);
const H = ctx.module.exports;

test('the folder lines move workspace.permissions one step at a time', () => {
  assert.equal(H.rulePermission('files', 'ask', 'auto'), 'ask');
  assert.equal(H.rulePermission('cmd', 'alone', 'ask'), 'auto');
  assert.equal(H.rulePermission('files', 'alone', 'full'), 'full', 'files alone keeps Never asks');
  assert.equal(H.rulePermission('risky', 'alone', 'auto'), 'full');
  assert.equal(H.rulePermission('risky', 'ask', 'full'), 'auto');
  assert.equal(H.rulePermission('risky', 'ask', 'ask'), 'ask');
});

test('one line sends the setting it stands for, and nothing when it is already so', () => {
  const s = {permissions:'auto', agents_may_finish:false};
  assert.deepEqual(JSON.parse(JSON.stringify(H.ruleSteps('files', 'alone', s))), []);
  assert.deepEqual(JSON.parse(JSON.stringify(H.ruleSteps('risky', 'alone', s))), [['config.permissions', {mode:'full', confirm:true}, 'permissions']]);
  assert.deepEqual(JSON.parse(JSON.stringify(H.ruleSteps('finish', 'alone', s))), [['workflow.set', {on:true}, 'workflow']]);
  // the stricter step goes first: propose mode before the Reviewer is on, the Reviewer off before propose ends
  assert.deepEqual(JSON.parse(JSON.stringify(H.ruleSteps('accept', 'ask', s))), [['reviewer_mode.set', {on:true}, 'reviewer_mode'], ['auto_reviewer.set', {on:true}, 'auto_reviewer']]);
  assert.deepEqual(JSON.parse(JSON.stringify(H.ruleSteps('accept', 'alone', s))), [['auto_reviewer.set', {on:true}, 'auto_reviewer'], ['reviewer_mode.set', {on:false}, 'reviewer_mode']]);
  assert.deepEqual(JSON.parse(JSON.stringify(H.ruleSteps('accept', 'never', s))), [['auto_reviewer.set', {on:false}, 'auto_reviewer']]);
  assert.deepEqual(JSON.parse(JSON.stringify(H.ruleSteps('accept', 'never', {...s, reviewer_propose_on:true}))), [['auto_reviewer.set', {on:false}, 'auto_reviewer'], ['reviewer_mode.set', {on:false}, 'reviewer_mode']], 'Never also ends propose mode');
  assert.deepEqual(JSON.parse(JSON.stringify(H.ruleSteps('answers', 'alone', s))), [['away.set', {on:true}, 'away']]);
  assert.deepEqual(JSON.parse(JSON.stringify(H.ruleSteps('deploy', 'alone', s))), [['release_merge.set', {on:true}, 'release_merge']]);
  assert.deepEqual(JSON.parse(JSON.stringify(H.ruleSteps('web', 'alone', s))), [], 'a line with one choice sends nothing');
});

test('a set of rules: one permission step, and lines whose add-on is off are left alone', () => {
  const today = {permissions:'auto', agents_may_finish:false, auto_reviewer_on:true, reviewer_propose_on:true, away_on:false, release_merge_on:false, addons:[]};
  assert.deepEqual([...H.ruleChanges(1, today).map(r => r.id)], [], 'this is Balanced');
  assert.deepEqual([...H.ruleChanges(1, {...today, auto_reviewer_on:false}).map(r => r.id)], ['accept'], 'the default Reviewer off differs from Balanced in one line');
  const careful = JSON.parse(JSON.stringify(H.presetSteps(0, today)));
  assert.deepEqual(careful, [['config.permissions', {mode:'ask'}, 'permissions'], ['auto_reviewer.set', {on:false}, 'auto_reviewer'], ['reviewer_mode.set', {on:false}, 'reviewer_mode']]);
  const hands = JSON.parse(JSON.stringify(H.presetSteps(2, today)));
  assert.deepEqual(hands.filter(s => s[0] === 'config.permissions'), [['config.permissions', {mode:'full', confirm:true}, 'permissions']]);
  assert.ok(hands.some(s => s[0] === 'away.set') && hands.some(s => s[0] === 'workflow.set'));
  assert.ok(!hands.some(s => s[0] === 'release_merge.set'), 'Put new versions live needs pull requests: left alone');
  const withPr = JSON.parse(JSON.stringify(H.presetSteps(2, {...today, pull_requests:true})));
  assert.ok(withPr.some(s => s[0] === 'release_merge.set'), 'a workspace with pull requests: changed');
});

test('every tab of Settings is a page of the router with a name, and no line offers a choice orch does not have', () => {
  const app = fs.readFileSync(path.join(web, 'app.js'), 'utf8');
  const pages = /#settings\(\?:\\\/\(([a-z|]+)/.exec(app)[1].split('|');
  const address = {agent:'helper'};
  for (const id of H.SH_TABS) if (id !== 'home') { assert.ok(pages.includes(address[id] || id), id); assert.ok(H.SH_PAGES[id], id); }
  assert.equal(H.SH_TABS[0], 'home', 'Settings opens on its first tab');
  const exist = {files:['ask', 'alone'], cmd:['ask', 'alone'], risky:['ask', 'alone'], finish:['ask', 'alone'], accept:['never', 'ask', 'alone'], answers:['never', 'alone'], deploy:['ask', 'alone']};
  for (const r of H.RULES.filter(r => r.id && r.ch.length > 1)) assert.deepEqual([...r.ch], exist[r.id], r.id);
});

test('Settings sorts its pages under four headings: every page once, the helper pages together (ORCH-5016)', () => {
  assert.deepEqual([...H.SH_GROUPS].map(g => g[0]), ['Add-ons', 'Helpers', 'This workspace', 'Help']);
  const all = [...H.SH_GROUPS].flatMap(g => [...g[1]]);
  assert.deepEqual([...H.SH_TABS], all, 'the tabs are the groups in order');
  assert.equal(new Set(all).size, all.length, 'no page under two headings');
  assert.deepEqual([...all].sort(), ['about', 'agent', 'computers', 'copies', 'general', 'home', 'inbox', 'limits', 'notify', 'people', 'problems', 'rules', 'signin'], 'no page was lost or added');
  const helpers = [...H.SH_GROUPS[1][1]];
  for (const id of ['agent', 'rules', 'limits', 'computers']) assert.ok(helpers.includes(id), id + ' is a helper page');
  assert.equal(H.SH_TAB_NAMES.home, 'All add-ons');
  assert.equal(H.SH_TAB_NAMES.general, 'Name and look', 'the page is not called like its heading');
  for (const g of H.SH_GROUPS) for (const id of g[1]) assert.notEqual(H.SH_TAB_NAMES[id] || H.SH_PAGES[id === 'home' ? 'addons' : id][0], g[0], id);
  // the line under each page on a phone: how it is set now where orch knows it
  ctx.rowLabel = a => a.name; ctx.capitalise = v => v;  // app.js helpers the add-on count reads
  const s = {addons:[{name:'relay', active:true, tier:'built-in'}, {name:'publish', active:false, tier:'built-in'}], available:[{name:'backup', tier:'orch'}], agents:[{label:'Codex', chosen:true}]};
  assert.equal(H.shPageLine('home', s), '3 add-ons, 1 on');
  assert.equal(H.shPageLine('agent', s), 'Codex');
  for (const id of all) if (id !== 'rules') assert.ok(H.shPageLine(id === 'home' ? 'home' : id, s), id + ' has a line');
});

test('no copies in a folder without saved earlier versions: the home does not claim them', () => {
  assert.equal(H.shPageLine('copies', {copies_possible:false}), 'Not here: this folder has no saved earlier versions, so each helper works in the folder itself.');
  assert.equal(H.shPageLine('copies', {copies_possible:true}), 'Several helpers at once, each in its own copy of your folder.');
});

test('an add-on made here sits in Made here: ready to turn on, changed, or on (ORCH-4321)', () => {
  assert.ok(H.SH_TIERS.some(t => t[0] === 'own' && t[1] === 'Made here'));
  const own = (name, state, active) => ({name, description:'x', active, own:{state, made:{git:true, by:'Ben', commit:'abc123', when:'2026-12-17', subject:'Tweak', saved:true}}});
  ctx.rowLabel = a => a.name; ctx.capitalise = s => s;
  const rows = H.shAddons({addons:[own('ink', 'new', false), own('kvm', 'changed', false), own('desk', 'on', true), own('gone', 'off', false)]});
  const by = Object.fromEntries(rows.map(r => [r.name, r]));
  assert.equal(by.ink.tier, 'own'); assert.equal(by.ink.state, 'new');
  assert.equal(by.kvm.state, 'changed'); assert.equal(by.desk.state, 'on');
  assert.equal(by.gone.state, 'new', 'turned off here: Turn on again shows its card');
  assert.match(H.ownMadeLine(own('x', 'on', true).own.made), /Last changed by Ben in commit abc123/);
  assert.match(H.ownMadeLine({git:true, commit:''}), /not saved in git yet/);
});

test('ORCH-5239: a click on the row of a new own add-on reads its card, as its button does', async () => {
  const sent = [], waits = [];
  const own = name => ({name, active:false, own:{state:'new'}});
  const c = vm.createContext({module:{exports:{}}, snapshot:false, array:v => Array.isArray(v) ? v : [], render() {},
    state:{settings:{addons:[own('mine'), own('other'), {name:'usage', active:true}]}},
    act:(op, args) => { sent.push([op, args.do, args.name].join(' ')); return new Promise(done => waits.push(() => done({ok:true, state:{addon_link:{card:{name:args.name, hash:'h'}}}}))); }});
  vm.runInContext(src, c);
  const rest = () => new Promise(done => setImmediate(done));
  c.settingsAddonOpen('mine');
  c.settingsAddonOpen('other');  // opened while the first is still read: its turn comes
  assert.deepEqual(sent, ['addon.link own_read mine']);
  waits.shift()(); await rest();
  assert.deepEqual(sent, ['addon.link own_read mine', 'addon.link own_read other']);
  waits.shift()(); await rest();
  c.settingsAddonOpen('other');  // closed
  c.settingsAddonOpen('other');  // open again: its card is here
  c.settingsAddonOpen('usage');  // not one made here
  await rest();
  assert.equal(sent.length, 2);
});

test('both example sentences of the add-on search box find their add-on', () => {
  // the add-ons' own shipped words: the page code names no add-on, so their own line has to say it
  const own = f => /^description = "([^"]+)"/m.exec(fs.readFileSync(path.join(__dirname, '../../..', f), 'utf8'))[1];
  const rows = [
    {name:'sync', label:'Backup', line:own('workspace-addons/sync/src/orch_sync/orch-addon.toml'), tier:'orch'},
    {name:'relay', label:'Relay', line:own('workspace/src/orch/builtin/relay/orch-addon.toml'), tier:'built-in'},
    {name:'files', label:'Files', line:'Find a file of this workspace.', tier:'built-in'},
  ];
  const find = q => rows.filter(r => H.shHit(r, q)).map(r => r.name);
  const examples = /SH_FIND = 'For example: ([^']+)'/.exec(src)[1].split(', ');
  assert.deepEqual(examples, ['back up my tickets', 'answer from my phone']);
  assert.deepEqual(find(examples[0]), ['sync']);
  assert.deepEqual(find(examples[1]), ['relay']);
  assert.deepEqual(find(''), ['sync', 'relay', 'files']);
  assert.deepEqual(find('zebra'), []);
});

test('Limits and Notifications say once who may change them; only a row with another rule says it again', () => {
  const limits = fs.readFileSync(path.join(web, 'pages/settings-limits.js'), 'utf8');
  assert.match(limits, /if \(r && r\.rule === slSaid\) return null;/);
  assert.match(limits, /slLimitRow = \(settings, key, extra = null\) => slRow\(settings, key, extra, false\)/);  // Limits: ORCH-5017
  assert.match(limits, /slUnder\('person'/);
  assert.match(limits, /'Only you change these\.'/);
});
