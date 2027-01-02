'use strict';
// ORCH-7008: the review card inside a ticket's chat (pages/chatresult.js): what it shows of Review's card, where it
// stands in the conversation, and that Done is Review's own answer after the Undo time.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const web = path.join(__dirname, '../src/orch_dashboard/web');
const file = path.join(web, 'pages/chatresult.js');
const R = require(file);
const T = m => '2027-01-01T14:' + String(m).padStart(2, '0') + ':00Z';
const plain = x => JSON.parse(JSON.stringify(x));

test('the card says what you got in the parts you asked for, pictures first, and never names a button of Review', () => {
  const raw = {card:{ask:'Ready for you to accept: Close it if it looks right, or press Keep working.'}};
  const it = {title:'Ready for you to accept: Close it if it looks right', ticketTitle:'Trip page', why:'The Reviewer checked: 1 picture.', okLabel:'Close it', then:'The ticket is done. Nothing else starts.',
    parts:[{asked:'Both ferries', got:'€148 and €104', state:'ok'}, {asked:'A hotel', got:'', state:'missing'}], left:{tone:'ok', title:'All steps are done'},
    files:[{label:'notes.pdf', type:'pdf', src:'/a'}, {label:'The page', type:'img', src:'/b'}]};
  const v = R.chatResultView(raw, it, 'today 14:10');
  assert.deepEqual([v.label, v.title, v.done, v.then, v.left, v.blocked], ['Result · today 14:10', 'Trip page', 'Done', '', null, '']);
  assert.deepEqual(v.got, [{text:'Both ferries', note:'€148 and €104', state:'ok'}, {text:'A hotel', note:'', state:'missing'}]);
  assert.deepEqual(v.shots.map(x => x.label), ['The page', 'notes.pdf']);
  assert.doesNotMatch(JSON.stringify(v), /Close it|Keep working/);
});

test('without a Done when the steps say it; what is left, a longer Done and an open question are said', () => {
  const v = R.chatResultView({card:{}}, {title:'Online booking', okLabel:'Close, leave 1 open', then:'Closes with 1 step not done. Nothing else starts.',
    preview:{steps:['Done: Build the page — Works on a phone', 'Open: Send the mail', "Won't do: An old idea"]}, left:{tone:'warn', title:'1 step is not done', text:'Send the mail'}});
  assert.deepEqual(v.got, [{text:'Build the page', note:'Works on a phone', state:'ok'}, {text:'Send the mail', note:'', state:'missing'}]);
  assert.equal(v.left.text, '', 'the missing line is named once');
  assert.deepEqual([v.done, v.then, v.left.title], ['Close, leave 1 open', 'Closes with 1 step not done. Nothing else starts.', '1 step is not done']);
  const held = R.chatResultView({card:{}}, {title:'x', left:{tone:'warn', title:'y'}, blocked:'A question on this ticket still waits for your answer. Answer it first, then press Close it.'});
  assert.equal(held.blocked, 'A question still waits for your answer below. After that you can press Done.');
  // ORCH-7035: another reason is said as it is; a ticket that stays open for good has no question that waits
  const stays = 'This ticket stays open for good, so it is not closed as finished work. Press Later, or move it back to To do on its page.';
  assert.equal(R.chatResultView({card:{}}, {title:'x', blocked:stays}).blocked, stays);
  assert.equal(held.left, null, 'one reason at a time');
});

test('the card stands where the result came, not at the ticket\'s last change', () => {
  const t = {history:[{at:T(1), text:'agent:claude finished the work and sent it to Review'}, {at:T(3), text:'Status review -> active'}, {at:T(5), text:'agent:claude finished the work and sent it to Review: a draft'}, {at:T(9), text:'And a hotel?'}]};
  assert.equal(R.chatResultAt(t, T(9)), T(5));
  assert.equal(R.chatResultAt({history:[{at:T(2), text:'Status active -> review'}]}, T(9)), T(2));
  assert.equal(R.chatResultAt({history:[]}, T(9)), T(9));
  const rows = [{at:T(1)}, {at:T(5)}, {at:T(9)}], card = {at:T(5), w:'c'};
  assert.equal(R.chatResultPlace(rows, card).indexOf(card), 2, 'after what was said at the same moment, before what came later');
  assert.equal(R.chatResultPlace(rows, {at:'', w:'c'}).length, 4);
  assert.equal(rows.length, 3, 'the rows it got stay as they are');
  assert.deepEqual(['review', 'waiting', 'done', 'active', 'ready'].map(status => R.chatResultGone({status})), [false, false, false, true, true]);
});

function page(o = {}) {
  const calls = {api:[], toasts:[], refills:0, timers:[], phases:[]}, raw = {id:'core:review:t_abcdef', digest:'d1', since:T(5), card:{kind:'check', title:'Trip page'}};
  const ticket = {id:'t_abcdef', status:'review', history:[], ...o.ticket};
  const c = vm.createContext({snapshot:!!o.snapshot, clean:String, now:() => new Date(), time:x => x, needAddress:id => '#review?card=' + id, LIVE_ASK_UNDO_MS:5200, liveAskPending:new Map(),
    setTimeout:fn => calls.timers.push(fn), clearTimeout() {}, document:{activeElement:o.focus || null}, oneChatRefill:() => { calls.refills++; }, refresh() { calls.phases.push(c.chatResultIn([], box('chat'), 't_abcdef')[0]?.phase); },
    reviewCardOf:id => id === raw.id ? raw : null, ticketOf:id => id === ticket.id ? ticket : null, route:() => o.route || {kind:'chat'}, reviewListCur:o.cur || '', liveLayerPhone:() => !!o.phone,
    reviewApi:() => ({hold:(it, v) => calls.api.push('hold ' + v), release:() => calls.api.push('release'), settled:() => calls.api.push('settled'), answer:async a => { calls.api.push(a); if (o.lost) throw new Error('offline'); return o.answer || {ok:true}; }}),
    window:{UI:{chatResult:x => x, review:{mapCard:() => ({title:'Trip page', okLabel:'Close it'})}}, orch:{toast:(text, kind, undo) => { calls.toasts.push({text, kind, undo}); return {endAction() {}}; }}}});
  vm.runInContext(fs.readFileSync(file, 'utf8'), c);
  const box = place => ({closest:s => s === '[data-one-chat]' ? (place === 'dock' ? null : {dataset:{place}}) : s === '#live-dock' && place === 'dock' ? {} : null});
  return {c, calls, raw, rows:(place = 'chat') => plain(c.chatResultIn([{at:T(1)}], box(place), 't_abcdef').map(r => r.w || 'line')), row:() => c.chatResultIn([], box('chat'), 't_abcdef')[0]};
}

test('one card per page: not beside Review\'s own card or the ticket\'s page, not in a copy, not while it is worked on again', () => {
  assert.deepEqual(page().rows(), ['line', 'c']);
  assert.deepEqual(page().rows('review'), ['line']);
  assert.deepEqual(page().rows('dock'), ['line', 'c'], 'the panel beside another page');
  assert.deepEqual(page({route:{kind:'ticket', id:'t_abcdef'}}).rows('dock'), ['line']);
  assert.deepEqual(page({route:{kind:'ticket', id:'t_abcdef'}, phone:true}).rows('dock'), ['line', 'c'], 'on a phone the panel covers the page');
  assert.deepEqual(page({route:{kind:'review'}, cur:'core:review:t_abcdef'}).rows('dock'), ['line']);
  assert.deepEqual(page({snapshot:true}).rows(), ['line']);
  assert.deepEqual(page({ticket:{status:'active'}}).rows(), ['line']);
});

test('Later folds this result only; Show brings it back', () => {
  const {c, raw, row} = page();
  c.chatResultCard(row(), 't_abcdef').onLater();
  assert.equal(row().phase, 'later');
  c.chatResultCard(row(), 't_abcdef').onShow();
  assert.equal(row().phase, '');
  c.chatResultCard(row(), 't_abcdef').onLater();
  raw.digest = 'd2';
  assert.equal(row().phase, '', 'a new result shows again');
});

test('Done waits for its Undo, then gives Review\'s answer with the digest the person saw', async () => {
  const {c, calls, row} = page(), card = c.chatResultCard(row(), 't_abcdef'), gone = card.onDone();
  assert.equal(row().phase, 'saving');
  card.onDone();  // a second press does nothing
  assert.deepEqual([calls.api, calls.toasts.length, calls.toasts[0].text], [['hold ok'], 1, 'Done · Trip page']);
  calls.timers[0]();
  await gone;
  assert.deepEqual(plain(calls.api), ['hold ok', {id:'core:review:t_abcdef', digest:'d1', verdict:'ok'}]);

  assert.deepEqual(calls.phases, ['saving'], 'no second Done while the page reads the new state');

  const back = page(), undo = back.c.chatResultCard(back.row(), 't_abcdef').onDone();
  back.calls.toasts[0].undo();
  await undo;
  back.calls.timers[0]();  // the clock that runs out later sends nothing
  assert.deepEqual(back.calls.api, ['hold ok', 'release']);
  assert.equal(back.row().phase, '');
});

test('a Done that was refused says so and the card comes back; one decided elsewhere goes', async () => {
  for (const [code, end] of [['error', 'release'], ['decided', 'settled']]) {
    const p = page({answer:{ok:false, error:{code, message:'Answered on the phone.'}}}), run = p.c.chatResultCard(p.row(), 't_abcdef').onDone();
    p.calls.timers[0]();
    await run;
    assert.equal(p.calls.api.at(-1), end);
    assert.deepEqual([p.calls.toasts.at(-1).text, p.calls.toasts.at(-1).kind], ['Answered on the phone.', 'error']);
  }
});

test('a lost answer never leaves the card on Done; after Undo in the toast the keyboard is on Done again', async () => {
  const p = page({lost:true}), run = p.c.chatResultCard(p.row(), 't_abcdef').onDone();
  p.calls.timers[0]();
  await run;
  assert.deepEqual([p.calls.api.at(-1), p.row().phase, p.calls.toasts.at(-1).text], ['release', '', 'Not saved. Try again.']);

  const at = [], log = {isConnected:true, contains:() => true, querySelector:s => ({focus:() => at.push(s)})};
  const k = page({focus:{closest:() => log}}), undo = k.c.chatResultCard(k.row(), 't_abcdef').onDone();
  k.calls.toasts[0].undo();
  await undo;
  assert.deepEqual(at, ['[data-key="chat-result-done-t_abcdef"]']);
});
