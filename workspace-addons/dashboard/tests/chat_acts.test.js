'use strict';
// ORCH-7039: what only the person can do (Put it live, Run it) and where a helper is stuck, in a ticket's chat
// (pages/chatacts.js): which card is which, that the act needs the second step and goes once, and that Undo stands
// only where orch can take it back.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const web = path.join(__dirname, '../src/orch_dashboard/web');
const A = require(path.join(web, 'pages/chatacts.js'));
const T = m => '2027-01-02T10:' + String(m).padStart(2, '0') + ':00Z';
const plain = x => JSON.parse(JSON.stringify(x));
const flush = async () => { for (let i = 0; i < 4; i++) await new Promise(setImmediate); };
const ID = 'core:q:t_abcdef:q1';
const LINK = {card:{kind:'link', ok_label:'Looks good'}, card_kind:{kind:'put_live'}};
const MERGE = {card:{kind:'link', ok_label:'Merge'}, card_kind:{kind:'put_live'}};
const RUN = {card:{kind:'run', run:{class:'orch', command:'orch config set a on', changes:'Turns a on', undo:'orch config set a off', op:{verb:'config.set'}}}, card_kind:{kind:'run_it'}, run_undo:'Turns a off'};
const TRY = {card:{kind:'draft', ok_label:'It works'}, card_kind:{kind:'try_yourself'}};

test('which card is which', () => {
  const k = raw => A.chatActKind({key:'q1', ...raw});
  assert.deepEqual([k(LINK), k(MERGE), k(RUN), k(TRY)], ['live', 'live', 'run', 'try']);
  assert.equal(k({card:{kind:'run', run:{class:'other'}}}), 'run');
  assert.equal(k({card:{kind:'run', run:{class:'copy'}}}), 'hands');
  assert.equal(k({card:{}, card_kind:{kind:'stuck'}}), 'blocked');
  const stuck = cause => A.chatActKind({key:'stuck', cause, card:{kind:'stuck'}});
  assert.deepEqual(['helper:idle', 'helper:gone', 'helper:failing', 'helper:unmerged', 'helper:permission', 'reviewer:unsure'].map(stuck), ['blocked', 'blocked', 'blocked', 'live', '', '']);
  for (const no of [{card:{}, card_kind:{kind:'question'}}, {card:{kind:'draft'}, card_kind:{kind:'pictures'}}, {key:'review', ...LINK}]) assert.equal(k(no), '');
});

test('Undo is said before the click, and only promised where orch can do it', () => {
  const facts = raw => Object.fromEntries(A.chatActView('run', {raw}).facts.map(f => [f.name, f.text]));
  assert.equal(facts(RUN).Undo, 'Possible afterwards: Turns a off');
  assert.equal(facts({card:{run:{class:'other', command:'brew install x', undo:'brew uninstall x'}}}).Undo, 'Not with a click. This puts it back:');
  assert.equal(facts({card:{run:{class:'other', command:'x'}}}).Undo, 'Not possible.');
  const live = A.chatActView('live', {raw:MERGE, okLabel:'Merge'});
  assert.match(live.facts.find(f => f.name === 'Undo').text, /Not possible/);
  assert.match(live.step, /orch cannot take it back/);
  assert.deepEqual([live.label, live.now], ['Put it live', 'Put it live now']);
});

test('what went wrong goes with the steps that went well', () => {
  const s = ['a', 'b', 'c'];
  assert.equal(A.chatActWrong(s, new Set([0, 1]), ' no light '), 'It does not work. Steps 1, 2 of 3 went well. Then: no light');
  assert.equal(A.chatActWrong(s, new Set(), 'no light'), 'It does not work: no light');
  assert.equal(A.chatActWrong(s, new Set([0]), '  '), '');
});

// ------------------------------------------------------------------ the page
function page(o = {}) {
  const calls = {api:[], acts:[], toasts:[], timers:[]}, clock = {now:1e6};
  const raw = {id:ID, key:'q1', ticket:'t_abcdef', digest:'d1', since:T(5), ...(o.raw || RUN)};
  const st = {review:{cards:o.cards || [raw]}};
  const item = c => ({id:c.id, digest:c.digest, title:c.card.title || 'X', okLabel:c.card.ok_label, cardKind:c.card_kind?.kind, raw:c, preview:{steps:['a', 'b']}});
  const api = {hold:() => calls.api.push('hold'), release:() => calls.api.push('release'), settled:() => calls.api.push('settled'), canDiscard:() => true,
    answer:async a => { calls.api.push({answer:a}); return o.slow ? o.slow : o.reply || {ok:true}; }, run:async a => { calls.api.push({run:a}); return o.slow ? o.slow : o.reply || {ok:true}; }};
  class Clock extends Date { static now() { return clock.now; } }
  const c = vm.createContext({snapshot:false, Date:Clock, clean:String, array:x => Array.isArray(x) ? x : [], now:() => new Date(), time:x => x, needAddress:id => '#' + id, LIVE_ASK_UNDO_MS:5200, liveAskPending:new Map(), liveAskDrafts:new Map(), liveAskOpen:new Set(),
    setTimeout:fn => calls.timers.push(fn), clearTimeout() {}, document:{activeElement:null, querySelectorAll:() => []}, oneChatRefill() {}, refresh() {}, ticketOf:id => id === 't_abcdef' ? {id, questions:[]} : null, liveAskOnPage:() => false, liveViewOf:() => 'chat',
    act:async (op, a) => { calls.acts.push([op, a]); return o.undo || {ok:true}; }, reviewStuckCards:() => o.stuck || [],
    chatResultPlace:require(path.join(web, 'pages/chatresult.js')).chatResultPlace, reviewApi:() => api, reviewAnswered:() => o.answered || [], state:st,
    window:{UI:{chatCard:x => x, chatAct:x => x, review:{mapCard:item, joinItems:x => x, liveWord:w => /looks good/i.test(w) ? 'Put it live' : w}}, orch:{toast:(text, kind, undo) => { calls.toasts.push({text, kind, undo}); return {endAction() {}}; }}}});
  for (const f of ['pages/chatcards.js', 'pages/chatacts.js']) vm.runInContext(fs.readFileSync(path.join(web, f), 'utf8'), c);
  const box = {closest:s => s === '[data-one-chat]' ? {dataset:{place:'chat'}} : null};
  const cards = (rows = [{w:'h', at:T(1)}]) => c.chatCardsIn(rows, box, 't_abcdef').filter(r => r.w === 'k');
  return {c, calls, clock, box, cards, node:(rows, i = -1) => c.chatCardNode(cards(rows).at(i), 't_abcdef')};
}

test('the real act needs the second step, not a double click, and goes once', async () => {
  for (const [raw, want] of [[RUN, {run:{id:ID, digest:'d1', confirmed:false}}], [LINK, {answer:{id:ID, digest:'d1', verdict:'ok'}}], [MERGE, {answer:{id:ID, digest:'d1', verdict:'ok'}}]]) {
    const p = page({raw});
    p.node().onNow(); await flush();
    assert.deepEqual(p.calls.api, [], 'without the first step nothing goes');
    p.node().onArm();
    assert.ok(p.node().armed);
    p.node().onNow(); p.clock.now += A.CHAT_ACT_MS - 1; p.node().onNow(); await flush();
    assert.deepEqual(p.calls.api, [], 'a double click is not the real step');
    p.clock.now += 1;
    const n = p.node(); n.onNow(); n.onNow(); p.node().onNow(); await flush();
    assert.deepEqual(plain(p.calls.api), [want], 'once');
    assert.equal(p.calls.timers.length, 0, 'no Undo toast on a real act');
  }
});

test('Not yet closes the step; a card that changed since asks again', async () => {
  const p = page({raw:LINK}), old = p.node();
  old.onArm(); p.node().onDisarm(); p.clock.now += 5000; p.node().onNow(); await flush();
  assert.deepEqual([p.calls.api, p.node().armed], [[], false]);
  p.node().onArm();
  p.c.state.review.cards = [{...p.c.state.review.cards[0], digest:'d2'}];
  assert.equal(p.node().armed, false, 'the yes was for the card as it was');
  p.clock.now += 5000; p.node().onNow(); await flush();
  assert.deepEqual(p.calls.api, []);
});

test('no answer in words on a card that does a real act', () => {
  for (const raw of [RUN, LINK, MERGE]) {
    const n = page({raw}).node();
    assert.ok(!n.onWrite && !n.onSay && !n.onAnswer && !n.onOk, 'the only yes is the button with its step');
  }
});

test('answered elsewhere meanwhile: refused, said, and not tried again', async () => {
  const p = page({raw:LINK, reply:{ok:false, error:{code:'decided', message:'Answered already.'}}});
  p.node().onArm(); p.clock.now += 1000; p.node().onNow(); await flush();
  assert.deepEqual([p.calls.api.length, p.calls.api[1], p.node().error, p.node().armed], [2, 'settled', 'Answered already.', false]);
});

test('a command that failed keeps its card with what it printed', () => {
  const n = page({raw:{...RUN, run_last:{error:'It ended with exit code 1', output:'no space'}}}).node();
  assert.deepEqual([n.error, n.output, n.act.label], ['It ended with exit code 1', 'no space', 'Run it again']);
});

test('Undo stands on the answered line only when orch can take it back, and has its own step', async () => {
  const e = {id:ID, key:'q1', ticket:'t_abcdef', digest:'d1', at:T(2), decision:{action:'use'}, undo:'Turns a off', ...RUN}, rows = [{w:'d', q:'q1', at:T(2), text:'You ran it'}];
  const p = page({cards:[], answered:[e]}), n = () => p.node(rows);
  assert.deepEqual([n().state, n().act.label, n().step], ['done', 'Undo', 'This is the real step: Turns a off.']);
  n().onNow(); n().onArm(); n().onNow(); await flush();
  assert.deepEqual(p.calls.acts, []);
  p.clock.now += 1000; n().onNow(); n().onNow(); await flush();
  assert.deepEqual(plain(p.calls.acts), [['card.undo', {ticket:'t_abcdef', key:'q1', digest:'d1'}]]);
  assert.ok(!page({cards:[], answered:[{...e, undo:undefined}]}).node(rows).act, 'no Undo where it is not possible');
  const back = page({cards:[], answered:[{...e, undo:undefined, decision:{ran:{undone:{}}}}]}).node(rows);
  assert.deepEqual([back.did, !!back.act], ['You ran it, then took it back', false]);
});

test('Blocked: the ways on are Review\'s own; once one is taken the card is a line with Another way', () => {
  const s = {id:'stuck:core:gone:t_abcdef', key:'stuck', ticket:'t_abcdef', digest:'s1', since:T(6), cause:'helper:gone', text:'The helper stopped.', card:{kind:'stuck'}, answers:[{label:'Continue', picked:'nudge'}, {label:'Start fresh', picked:'fresh'}]};
  const p = page({cards:[], stuck:[s]}), n = p.node();
  assert.deepEqual([n.family, n.kind, n.ways.map(w => w.label), typeof n.onSay], ['needs', 'blocked', ['Continue', 'Start fresh'], 'function']);
  assert.equal(p.c.chatActSaysBlocked(p.box, 't_abcdef'), true);
  const done = page({cards:[], stuck:[{...s, done:{word:'Reminded', at:1e6}}]});
  assert.deepEqual([done.node().state, done.node().again.label], ['done', 'Another way']);
  done.node().again.onClick();
  assert.equal(done.node().state, '');
});

test('Try it yourself: ticks stay on the page; only the two buttons answer', async () => {
  const p = page({raw:TRY});
  p.node().onTick(0, true);
  assert.deepEqual([...p.node().ticked], [0]);
  assert.deepEqual(p.calls.api, []);
  p.node().onNo(); assert.ok(p.node().asking); assert.deepEqual(p.calls.api, []);
  p.node().onWrite('  '); assert.deepEqual(p.calls.api, []);
  p.node().onWrite('no light'); p.calls.timers[0](); await flush();
  assert.deepEqual(plain(p.calls.api[1].answer.note), {text:'It does not work. Step 1 of 2 went well. Then: no light'});
  assert.equal(p.calls.api[1].answer.verdict, 'talk');
});
