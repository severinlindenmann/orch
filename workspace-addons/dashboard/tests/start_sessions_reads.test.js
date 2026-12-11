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

test('a ticket that ran asks its sessions once per 15 s, not on every draw', () => {
  const {facts, asked} = load();
  const t = {id:'t_ran001', title:'Ran', sessions:[{id:'s1', agent:'claude'}]};
  assert.equal(facts(t).sessions, null);  // loading
  facts(t);
  assert.deepEqual(asked, ['/api/sessions/t_ran001']);
});

test('a ticket whose helper runs now but has no session yet still asks', () => {
  const {facts, asked} = load({t_runs01:{running:true}});
  facts({id:'t_runs01', title:'Runs', sessions:[]});
  assert.deepEqual(asked, ['/api/sessions/t_runs01']);
});
