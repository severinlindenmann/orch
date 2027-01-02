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

test('ORCH-7015: a terminal opened for one command is never the one another command is typed into', async () => {
  const c = chat({sessions:[{id:'t_card01', kind:'terminal', open:true, command:true}]});
  const r = await c.liveRunPlain('git log -5');
  assert.equal(r.id, 't_term01');
  assert.deepEqual(c.acts.map(a => a[0]), ['session.new']);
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

// ORCH-3863: Run once and the card's own terminal window run only from the sign-in link (ORCH-3279).
// A browser signed in another way does not get those buttons; the card says how to get the sign-in link. The owner saw the server's
// refusal after the click.
function cardFor(kind, {typing = false, owner = false} = {}) {
  const c = review({typing});
  const made = [];
  c.window.UI = {runCard:(card, o) => { made.push(o); return {}; }};
  c.window.LiveTerm = {mount() { return true; }};
  c.window.orchLogin = {kind:() => kind, owner:() => owner};
  c.liveTermsOpen = () => [];
  c.runCardNode('t_abc123', {id:'q1', run_terminal:true, run_here:true, card:{kind:'run', run:{command:'kill 8674', class:'copy'}}});
  return {o:made[0], api:c.reviewApi(), c};
}

test('the sign-in link gets Run once and Run in terminal, no refusal line', () => {
  const {o, api} = cardFor('link');
  assert.equal(typeof o.once, 'function');
  assert.equal(typeof o.termRun, 'function');
  assert.equal(typeof o.typeIn, 'function');
  assert.equal(o.refused, undefined);
  assert.equal(typeof api.termRun, 'function');
});

test('another sign-in (password, relay, old token): no Run once, no terminal window, the line says how', () => {
  for (const kind of ['password', 'relay', 'token']) {
    const {o, api, c} = cardFor(kind);
    assert.equal(o.once, undefined, kind);
    assert.equal(o.termRun, undefined, kind);
    assert.equal(o.typeIn, undefined, kind + ': typing is off and only the sign-in link turns it on');
    assert.equal(o.refused, vm.runInContext("RUN_CARD_LINK_ONLY_BOTH", c), kind);
    assert.match(o.refused, /orch login/);
    assert.equal(api.termRun, undefined, kind);
    assert.equal(api.typeIn, undefined, kind);
  }
  const on = cardFor('password', {typing:true});
  assert.equal(typeof on.o.typeIn, 'function', 'typing already on: Run in terminal types there (ORCH-3197)');
  assert.equal(on.o.refused, vm.runInContext("RUN_CARD_LINK_ONLY", on.c));
});

test('ORCH-4350: the owner on their own password or relay sign-in gets Run once and Run in terminal', () => {
  for (const kind of ['password', 'relay']) {
    const {o, api} = cardFor(kind, {owner:true});
    assert.equal(typeof o.once, 'function', kind);
    assert.equal(typeof o.termRun, 'function', kind);
    assert.equal(typeof o.typeIn, 'function', kind + ': the owner turns typing on with the click');
    assert.equal(o.refused, undefined, kind);
    assert.equal(typeof api.termRun, 'function', kind);
  }
});

test('the Review deck asks when it draws: a sign-in answer after the mount takes the buttons away', () => {
  const {api, c} = cardFor(undefined);
  assert.equal(typeof api.termRun, 'function');
  c.window.orchLogin = {kind:() => 'password'};
  assert.equal(api.termRun, undefined);
  assert.equal(api.typeIn, undefined);
});

test('before the sign-in answer is here, or reading only, the server decides (buttons stay)', () => {
  for (const kind of [undefined, null]) {
    const {o} = cardFor(kind);
    assert.equal(typeof o.once, 'function', String(kind));
    assert.equal(o.refused, undefined, String(kind));
  }
});

test('the page\'s line names the server\'s rule: the sign-in link (orch login)', () => {
  const server = fs.readFileSync(path.join(WEB, '../actions.py'), 'utf8');
  assert.match(server, /LOCAL_RUN_OPS = frozenset\(\s*\{[^}]*"card\.once"[^}]*"card\.term"/);
  assert.match(server, /from their own sign-in \(orch login\)/);
});

// ORCH-3863: the ticket page's question said its text twice (eyeline and heading) when the card's title is the question.
test('the eyeline does not repeat the question', () => {
  const src = read('pages/ticket.js');
  const fn = /function ticketEyeline\([\s\S]*?\n}\n/.exec(src)[0];
  const ctx = {};
  vm.createContext(ctx); vm.runInContext(fn, ctx);
  const q = 'I passed the Restart button idea to ORCH Development; until it exists, run this to stop the old dashboard?';
  assert.equal(ctx.ticketEyeline(q, q, true), 'Next step');
  assert.equal(ctx.ticketEyeline(q.slice(0, 40) + '…', q, true), 'Next step', 'a cut copy of the question');
  assert.equal(ctx.ticketEyeline(q, q, false), 'Your answer');
  assert.equal(ctx.ticketEyeline('Stop the old dashboard', q, true), 'Next step · Stop the old dashboard');
  assert.equal(ctx.ticketEyeline('', q, false), 'Your answer');
  assert.equal(ctx.ticketEyeline('Stop', 'Stop the old dashboard?', true), 'Next step · Stop', 'a short title is the card\'s name, not a copy');
  assert.equal(ctx.ticketEyeline('Stop the old dashboard', 'Stop the old dashboard?', true), 'Next step');
});

// ORCH-4903: an orch command has no Run once, so the line for another sign-in does not name it.
test('an orch command: the line for another sign-in names only Run in terminal', () => {
  const {c} = cardFor('password');
  const line = c.runCardRefused('orch review security 5670 fixed-by 5728', false);
  assert.match(line, /^Run in terminal works only in the dashboard opened with the sign-in link/);
  assert.doesNotMatch(line, /Run once/);
  assert.equal(c.runCardRefused('orch review security 5670 fixed-by 5728', true), undefined);
});
