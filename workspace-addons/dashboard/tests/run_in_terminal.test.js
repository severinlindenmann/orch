'use strict';
// ORCH-3197: Run in terminal on a run card orch cannot run itself. The page opens the workspace's plain terminal in
// its live layer and types the command there (never Enter), from any signed-in browser; a refusal is one sentence.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const read = f => fs.readFileSync(path.join(WEB, f), 'utf8');

// pages/livechat.js with a fake terminal: state.sessions, act and window.LiveTerm are what the page has.
function chat({sessions = [], newOk = true, send = {ok:true}} = {}) {
  const acts = [], sent = [];
  const c = {
    state:{sessions}, acts, sent,
    act:async (op, args) => {
      acts.push([op, args]);
      if (!newOk) return {ok:false, text:'The plain terminal needs tmux. Install it with brew install tmux.'};
      c.state.sessions = [...c.state.sessions, {id:'t_term01', kind:'terminal', open:true}];
      return {ok:true};
    },
    window:{LiveTerm:{send:async (id, text, o) => { sent.push([id, text, o]); return send; }}, LiveSessions:{refresh:async () => {}}},
    document:{addEventListener() {}}, localStorage:{getItem:() => null, setItem() {}},
  };
  vm.createContext(c); vm.runInContext(read('pages/livechat.js'), c);
  return c;
}

test('liveRunPlain: no terminal open, it starts the one plain terminal and types the command there', async () => {
  const c = chat();
  const r = await c.liveRunPlain('!sh /tmp/sync pins.sh');
  assert.deepEqual(JSON.parse(JSON.stringify(r)), {ok:true, id:'t_term01'});
  assert.deepEqual(c.acts.map(a => a[0]), ['session.new']);
  assert.deepEqual(JSON.parse(JSON.stringify(c.sent)), [['t_term01', 'sh /tmp/sync pins.sh', {plain:true}]], 'typed without the "!" and without Enter');
});

test('liveRunPlain: an open terminal is used as it is (the workspace has one plain terminal)', async () => {
  const c = chat({sessions:[{id:'t_open01', kind:'terminal', open:true}]});
  const r = await c.liveRunPlain('git log -5');
  assert.equal(r.ok, true);
  assert.equal(r.id, 't_open01');
  assert.equal(c.acts.length, 0);
});

test('liveRunPlain: a terminal that cannot start, or a refused typing, says why in one sentence', async () => {
  const a = await chat({newOk:false}).liveRunPlain('git log -5');
  assert.equal(a.ok, false);
  assert.match(a.text, /Install it with brew install tmux\./);
  const b = await chat({sessions:[{id:'t_open01', kind:'terminal', open:true}], send:{ok:false, status:403, text:'Typing into the plain terminal is off.'}}).liveRunPlain('git log -5');
  assert.equal(b.ok, false);
  assert.equal(b.told, true, 'the terminal already showed it as a toast');
});

// pages/review.js's runCardTypeIn and its wiring into the cards (Review, Home and the ticket page)
function review({typing = false, setOk = true, plain = {ok:true, id:'t_term01'}, snapshot = false, phone = false, live = true} = {}) {
  const acts = [], typed = [], places = [];
  const c = {
    state:{settings:{terminal_typing_on:typing}}, snapshot, acts, typed, places,
    act:async (op, args) => { acts.push([op, args]); return setOk ? {ok:true} : {ok:false, status:403, text:'Only the owner can turn typing into the plain terminal on or off. Ask the owner to do it in Settings, People.'}; },
    liveRunPlain:async cmd => { typed.push(cmd); return plain; },
    liveLayerPhone:() => phone, liveLayerPage:() => live ? {name:'live'} : null,
    window:{DashHelpers:require(path.join(WEB, 'helpers.js')), orch:{toast() {}}, LiveLayer:{place:p => places.push(p)}},
    document:{addEventListener() {}, getElementById:() => null}, addEventListener() {}, localStorage:{getItem:() => null, setItem() {}},
    setTimeout, clearTimeout, array:v => Array.isArray(v) ? v : [], clean:String, mounts:new Map(), h:() => ({}),
  };
  vm.createContext(c); vm.runInContext(read('pages/review.js'), c);
  return c;
}

test('Run in terminal turns on typing in the plain terminal first (the person\'s own click), then types', async () => {
  const c = review();
  const r = await c.runCardTypeIn('sh /tmp/sync.sh');
  assert.deepEqual(JSON.parse(JSON.stringify(r)), {ok:true, terminal:'t_term01'});
  assert.deepEqual(JSON.parse(JSON.stringify(c.acts)), [['terminal-typing.set', {on:true}]]);
  assert.deepEqual(c.typed, ['sh /tmp/sync.sh']);
  assert.equal(c.state.settings.terminal_typing_on, true);
  const on = review({typing:true});
  await on.runCardTypeIn('git log -5');
  assert.equal(on.acts.length, 0, 'typing already on: nothing changes');
});

test('Run in terminal: a person who may not turn typing on gets the server\'s sentence, nothing is typed', async () => {
  const c = review({setOk:false});
  const r = await c.runCardTypeIn('git log -5');
  assert.equal(r.ok, false);
  assert.match(r.error, /Ask the owner to do it in Settings, People\./);
  assert.equal(c.typed.length, 0);
  const t = await review({typing:true, plain:{ok:false, text:'The terminal is not listed yet. Open it from New and try again.'}}).runCardTypeIn('x');
  assert.match(t.error, /Open it from New and try again\./);
});

test('on a phone the terminal takes the whole screen', async () => {
  const c = review({typing:true, phone:true});
  await c.runCardTypeIn('git log -5');
  assert.deepEqual(c.places, ['full']);
});

test('the Review deck gets typeIn; a snapshot (read-only page) or a page without the live view does not', async () => {
  assert.equal(typeof review().reviewApi().typeIn, 'function');
  assert.equal(review({snapshot:true}).reviewApi().typeIn, undefined);
  const off = review({live:false});
  assert.equal(off.reviewApi().typeIn, undefined, 'no live view: the card keeps Copy and its own words');
  assert.equal((await off.runCardTypeIn('git log -5')).ok, false);
  assert.equal(off.acts.length, 0, 'nothing is turned on');
});

// ORCH-3225: the ticket page draws its run cards anew on every new state; a typed card stays typed while its terminal
// is open (it fell back to Run in terminal a moment after the click).
test('a card drawn again after Run in terminal starts as typed while that terminal is open', async () => {
  const c = review();
  const made = [];
  c.window.UI = {runCard:(card, o) => { made.push(o); return {}; }};
  let open = [{id:'t_term01', kind:'terminal', open:true}];
  c.liveTermsOpen = () => open;
  const q = {id:'q1', card:{kind:'run', run:{command:'git log -5', class:'copy'}}};
  c.runCardNode('t_abc123', q);
  assert.equal(made[0].typed, undefined);
  assert.equal((await made[0].typeIn('git log -5')).ok, true);
  c.runCardNode('t_abc123', q);
  assert.equal(made[1].typed, 't_term01', 'drawn again: still typed');
  c.runCardNode('t_other1', q);
  assert.equal(made[2].typed, undefined, 'another ticket\'s card with the same question id is not');
  open = [];
  c.runCardNode('t_abc123', q);
  assert.equal(made[3].typed, undefined, 'the terminal was closed: Run in terminal again');
});
