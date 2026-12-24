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
// the list's warm reopen over its 1 s limit; the buttons of one draw now ask in reads of up to 10 tickets.
test('the buttons of one draw ask together, 10 tickets a read', async () => {
  const {facts, asked} = load();
  const ids = Array.from({length:26}, (_, i) => 't_row' + String(i).padStart(3, '0'));
  ids.forEach(id => facts({id, title:id, sessions:[{id:'s1'}]}));
  await tick();
  assert.deepEqual(asked, [0, 10, 20].map(i => '/api/sessions/many?ids=' + ids.slice(i, i + 10).join(',')));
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

// ORCH-5709 put a Continue button on every "Work stopped" row of Home: at 10,000 tickets about 110 of them, so opening
// Home sent 11 reads before its first picture was done (0.48 s became 0.72 s). A whenSeen host asks once it is on screen.
function mountPage(count, eyes) {
  const asked = [], updates = [];
  const hosts = Array.from({length:count}, (_, i) => ({dataset:{startHost:'t_row' + String(i).padStart(3, '0'), key:'k' + i}, isConnected:true}));
  const mounts = new Map();
  class Eye {
    constructor(cb) { this.cb = cb; this.on = new Set(); eyes.push(this); }
    observe(x) { this.on.add(x); }
    unobserve(x) { this.on.delete(x); }
  }
  const c = {window:{DashHelpers:helpers, UI:{startButton:(host, o) => { updates.push(o.sessions); return {update:u => updates.push(u.sessions)}; }}},
    state:{runs:{}, settings:{}, logins:{}}, snapshot:false, IntersectionObserver:Eye, queueMicrotask,
    array:v => Array.isArray(v) ? v : [], clean:v => String(v ?? ''), act:async () => ({ok:true}), mounts,
    ticketOf:id => ({id, title:id, sessions:[{id:'s1'}]}), h:() => ({}), module:{exports:{}},
    fetch:url => { asked.push(url.split('=')[1].split(',')); return new Promise(() => {}); }};
  vm.createContext(c);
  vm.runInContext(source, c);
  const {startHost, startMount} = c.module.exports;
  const mount = () => startMount({querySelectorAll:() => hosts});
  return {asked, hosts, mounts, startHost, mount};
}
const show = (eye, list) => eye.cb(list.map(target => ({target, isIntersecting:true})));

test('110 rows of Home ask nothing while the page is drawn, then only for the rows on screen, in one read', async () => {
  const eyes = [], p = mountPage(110, eyes);
  p.hosts.forEach(x => p.startHost({id:x.dataset.startHost, title:'T', sessions:[{id:'s1'}]}, x.dataset.key, {whenSeen:true}));
  p.mount(); p.mount();  // the first draw and the state that follows it
  await tick();
  assert.deepEqual(p.asked, []);
  assert.equal(eyes.length, 1);
  show(eyes[0], p.hosts.slice(0, 8));
  await tick();
  assert.deepEqual(p.asked, [p.hosts.slice(0, 8).map(x => x.dataset.startHost)]);
  p.mount();
  await tick();
  assert.equal(p.asked.length, 1, 'a later draw asks nothing more');
  show(eyes[0], p.hosts.slice(8, 10));  // scrolled down
  await tick();
  assert.deepEqual(p.asked[1], p.hosts.slice(8, 10).map(x => x.dataset.startHost));
  p.mounts.get(p.hosts[50]).destroy();
  assert.equal(eyes[0].on.has(p.hosts[50]), false, 'a row that left the page is not watched any more');
});

test('a Start button that is not marked whenSeen asks at once, as before', async () => {
  const eyes = [], p = mountPage(3, eyes);
  p.hosts.forEach(x => p.startHost({id:x.dataset.startHost, title:'T', sessions:[{id:'s1'}]}, x.dataset.key, {}));
  p.mount();
  await tick();
  assert.equal(p.asked.length, 1);
  assert.equal(eyes.length, 0);
});
