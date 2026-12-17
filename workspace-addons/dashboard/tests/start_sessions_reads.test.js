'use strict';
// ORCH-3673: every Start button asked GET /api/sessions/<ticket> (about 40 on one Tickets list open, each a `run
// history` through the three read workers). A ticket that never ran has no earlier sessions: no read for it, and the
// button gets the same empty answer the server would give, so it draws exactly as before.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const helpers = require('../src/orch_dashboard/web/helpers.js');
const source = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/start.js'), 'utf8');

function load(runs = {}) {
  const asked = [];
  const c = {window:{DashHelpers:helpers, UI:{}}, state:{runs, settings:{}, logins:{}}, snapshot:false,
    array:v => Array.isArray(v) ? v : [], clean:v => String(v ?? ''), act:async () => ({ok:true}), mounts:new Map(),
    ticketOf:() => null, h:() => null, module:{exports:{}},
    fetch:url => { asked.push(url); return new Promise(() => {}); }};
  vm.createContext(c);
  vm.runInContext(source, c);
  return {facts:c.module.exports.startFacts, asked};
}

test('a ticket that never ran asks no sessions and shows none', () => {
  const {facts, asked} = load();
  const f = facts({id:'t_never1', title:'Never ran', sessions:[]});
  assert.deepEqual(asked, []);
  assert.deepEqual(JSON.parse(JSON.stringify(f.sessions)), {available:true, sessions:[]});
  assert.equal(f.hasSessions, false);
});

const tick = () => new Promise(r => setImmediate(r));

test('a ticket that ran asks its sessions once per 15 s, not on every draw', async () => {
  const {facts, asked} = load();
  const t = {id:'t_ran001', title:'Ran', sessions:[{id:'s1', agent:'claude'}]};
  assert.equal(facts(t).sessions, null);  // loading
  facts(t);
  await tick();
  assert.deepEqual(asked, ['/api/sessions/many?ids=t_ran001']);
});

test('a ticket whose helper runs now but has no session yet still asks', async () => {
  const {facts, asked} = load({t_runs01:{running:true}});
  facts({id:'t_runs01', title:'Runs', sessions:[]});
  await tick();
  assert.deepEqual(asked, ['/api/sessions/many?ids=t_runs01']);
});

// ORCH-4273: one read per row (about 26 on a Tickets list open) queued behind the browser's six connections and held
// the list's warm reopen over its 1 s limit; the buttons of one draw now ask in one read of up to 50 tickets.
test('the buttons of one draw ask together, 50 tickets a read', async () => {
  const {facts, asked} = load();
  const ids = Array.from({length:60}, (_, i) => 't_row' + String(i).padStart(3, '0'));
  ids.forEach(id => facts({id, title:id, sessions:[{id:'s1'}]}));
  await tick();
  assert.equal(asked.length, 2);
  assert.equal(asked[0], '/api/sessions/many?ids=' + ids.slice(0, 50).join(','));
  assert.equal(asked[1], '/api/sessions/many?ids=' + ids.slice(50).join(','));
});

test('each ticket gets its own list, and one the answer leaves out counts as unread', async () => {
  const lists = {t_aaaaaa:{available:true, sessions:[{id:'s1'}]}};
  const refreshed = [];
  const c = {window:{DashHelpers:helpers, UI:{}}, state:{runs:{}, settings:{}, logins:{}}, snapshot:false,
    array:v => Array.isArray(v) ? v : [], clean:v => String(v ?? ''), act:async () => ({ok:true}), mounts:new Map(),
    ticketOf:() => null, h:() => null, module:{exports:{}},
    fetch:async () => ({ok:true, json:async () => ({lists})})};
  vm.createContext(c);
  vm.runInContext(source, c);
  vm.runInContext('startRefresh = id => globalThis.__refreshed.push(id)', Object.assign(c, {__refreshed:refreshed}));
  const facts = c.module.exports.startFacts;
  facts({id:'t_aaaaaa', title:'A', sessions:[{id:'s1'}]});
  facts({id:'t_bbbbbb', title:'B', sessions:[{id:'s1'}]});
  for (let i = 0; i < 5; i++) await tick();
  assert.deepEqual(refreshed.sort(), ['t_aaaaaa', 't_bbbbbb']);
  assert.deepEqual(JSON.parse(JSON.stringify(facts({id:'t_aaaaaa', sessions:[{id:'s1'}]}).sessions)), lists.t_aaaaaa);
  assert.deepEqual(JSON.parse(JSON.stringify(facts({id:'t_bbbbbb', sessions:[{id:'s1'}]}).sessions)), {available:false});
});
