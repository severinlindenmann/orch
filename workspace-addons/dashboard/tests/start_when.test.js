'use strict';
// ORCH-4061 (owner picked variant C of draft ORCH-4055): the ticket page shows a wait on another ticket.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const helpers = require(path.join(WEB, 'helpers.js'));
const src = fs.readFileSync(path.join(WEB, 'pages/ticket.js'), 'utf8');
// the page's own status word (app.js), the one its chips use
const statusWordSrc = fs.readFileSync(path.join(WEB, 'app.js'), 'utf8').match(/^const statusWord = .*$/m)[0];
const h = (tag, attrs = {}, ...kids) => ({tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false)});
const text = n => !n ? '' : typeof n === 'string' ? n : (n.children || []).map(text).join('');
const nodes = n => n && typeof n === 'object' ? [n, ...(n.children || []).flatMap(nodes)] : [];

function ctx(all) {
  const calls = [], toasts = [];
  const c = {h, array:v => Array.isArray(v) ? v : [], clean:v => String(v ?? ''), href:id => '#ticket/' + id, tickets:() => all.filter(t => t.status !== 'dropped'), ticketsAndDropped:() => all, questions:t => (t.questions || []).filter(q => q.answer == null),
    state:{settings:{agents:[{name:'claude', label:'Claude', chosen:true}, {name:'codex', label:'Codex'}]}}, window:{DashHelpers:helpers, orch:{toast:(...x) => toasts.push(x)}},
    act:async (op, args) => { calls.push({op, args}); return {ok:true}; },
    ticketButton:(label, cls, click, attrs = {}) => { const b = h('button', {className:'btn ' + cls, ...attrs}, label); b.onclick = click; return b; }};
  vm.createContext(c);
  vm.runInContext(statusWordSrc, c);
  vm.runInContext(src.slice(src.indexOf('const START_WHEN_WORDS'), src.indexOf('function ticketPlanFirstLine')), c);
  return {c, calls, toasts};
}
const other = {id:'t_pri012', key:'ORCH-12', title:'Pricing page', status:'active'};
const waiting = {id:'t_new061', key:'ORCH-61', title:'Newsletter', status:'waiting', revision:7, waiting_on:{kind:'ticket', ref:'ORCH-12', on:'review'}};

test('the waiting ticket says after which ticket it starts, with Start now and Remove the wait', async () => {
  const {c, calls, toasts} = ctx([other, waiting]);
  const card = c.ticketStartWhenCard(waiting);
  assert.equal(card.attrs.className, 'wait-card');
  assert.equal(text(card.children[0]), 'Claude starts by itself when ORCH-12 · Pricing page is in Review. It gets that ticket’s summary and results.');
  assert.equal(nodes(card).find(n => n.tag === 'a').attrs.href, '#ticket/t_pri012');
  assert.equal(text(card.children[1]), 'ORCH-12 is Working now.');
  const [start, remove] = nodes(card).filter(n => n.tag === 'button');
  await start.onclick();
  // the wait is cleared on the revision shown (a wake meanwhile wins), then the helper starts
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [
    {op:'ticket.patch', args:{ticket:'t_new061', data:{status:'ready'}, if_revision:7}}, {op:'run.start', args:{ticket:'t_new061'}}]);
  calls.length = 0; await remove.onclick();
  assert.deepEqual(calls.map(x => x.op), ['ticket.patch']);
  assert.match(toasts.at(-1)[0], /The wait is removed/);
});
test('ORCH-5104: another ticket that only waits is Waiting, not Needs you; an open question is Needs you', () => {
  const line = extra => {
    const b = {...other, status:'waiting', ...extra}, {c} = ctx([b, waiting]);
    return text(c.ticketStartWhenCard(waiting).children[1]);
  };
  for (const waiting_on of [{kind:'ticket', ref:'ORCH-11', on:'review'}, {kind:'time', until:'2030-01-07T09:00:00Z'}, {kind:'external', ref:'https://github.com/acme/shop/pull/12'}])
    assert.equal(line({waiting_on}), 'ORCH-12 is Waiting now.');
  const questions = [{id:'q1', text:'Which price?'}];
  assert.equal(line({waiting_on:{kind:'question', ref:'q1'}, questions}), 'ORCH-12 is Needs you now.');
  assert.equal(line({waiting_on:{kind:'ticket', ref:'ORCH-11'}, questions}), 'ORCH-12 is Needs you now.');
});
test('Done as the event, and a question open (dropped other ticket): the question card speaks instead', () => {
  const {c} = ctx([other]);
  const done = {...waiting, waiting_on:{kind:'ticket', ref:'t_pri012', on:'done'}};
  assert.match(text(c.ticketStartWhenCard(done)), /^Claude starts by itself when ORCH-12 · Pricing page is Done\./);
  assert.match(text(c.ticketStartWhenCard({...done, owner:'agent:codex'})), /^Codex starts by itself/);
  assert.equal(c.ticketStartWhenCard({...done, questions:[{id:'q1', text:'ORCH-12 was dropped. Start ORCH-61 anyway, or drop it too?'}]}), null);
});
test('the other ticket says what starts next; nothing when nothing waits on it or it is finished', () => {
  const second = {...waiting, id:'t_new062', key:'ORCH-62', title:'Flyer', waiting_on:{kind:'ticket', ref:'t_pri012', on:'done'}};
  let {c} = ctx([other, waiting]);
  const card = c.ticketStartWhenCard(other);
  assert.equal(card.attrs.className, 'wait-card next');
  assert.equal(text(card), 'Next: ORCH-61 · Newsletter starts when this is in Review.');
  ({c} = ctx([other, waiting, second]));
  assert.equal(text(c.ticketStartWhenCard(other)), 'Next: ORCH-61 · Newsletter, ORCH-62 · Flyer start when this is in Review or Done.');
  assert.equal(c.ticketStartWhenCard({...other, status:'done'}), null);
  ({c} = ctx([other]));
  assert.equal(c.ticketStartWhenCard(other), null);
});
test('the status line names the event; an old wait keeps its words', () => {
  const all = [other];
  assert.equal(helpers.waitWords(waiting, all), 'Starts when ORCH-12 is in Review');
  // ORCH-6418: a workspace that is off
  const onArchive = {id:'t_a', status:'waiting', waiting_on:{kind:'external', ref:'Archive'}};
  assert.equal(helpers.waitWords(onArchive, all), 'Waits: Archive');
  const ago = s => new Date(Date.now() - s * 1000).toISOString();
  assert.equal(helpers.waitWords({...onArchive, wait_unreceived:ago(20)}, all), 'Waits: Archive', 'just sent: it may still arrive');
  assert.equal(helpers.waitWords({...onArchive, wait_unreceived:ago(70)}, all), 'Waits: Archive, which has not received this yet. It arrives by itself when that workspace runs again');
  assert.equal(helpers.waitWords({...waiting, waiting_on:{kind:'ticket', ref:'ORCH-12', on:'done'}}, all), 'Starts when ORCH-12 is Done');
  assert.equal(helpers.waitWords({...waiting, waiting_on:{kind:'ticket', ref:'ORCH-12'}}, all), 'Waits for ORCH-12');
});
test('the other ticket was dropped: the card and the status line name it and promise no start', () => {
  const gone = {...other, status:'dropped'}, {c} = ctx([gone, waiting]);
  const card = text(c.ticketStartWhenCard(waiting));
  assert.match(card, /^ORCH-12 · Pricing page was dropped\. Start this ticket anyway, or remove the wait\./);
  assert.doesNotMatch(card, /starts by itself|not found here/);
  assert.match(card, /Start nowRemove the wait$/);
  assert.equal(helpers.waitWords(waiting, [gone, waiting]), 'Waits for ORCH-12, which was dropped');
});
test('a ticket in a chain shows both cards; a failed start says the wait is gone; no bare id', async () => {
  const third = {id:'t_thr063', key:'ORCH-63', title:'Flyer', status:'waiting', waiting_on:{kind:'ticket', ref:'ORCH-61', on:'review'}};
  let {c, toasts} = ctx([other, waiting, third]);
  const both = c.ticketStartWhenCard(waiting);
  assert.equal(both.length, 2);
  assert.equal(both[1].attrs.className, 'wait-card next');
  c.act = async op => (op === 'run.start' ? {ok:false, text:'no helper slot'} : {ok:true});
  await nodes(both[0]).find(n => n.tag === 'button').onclick();
  assert.match(toasts.at(-1)[0], /The wait is removed, but the helper did not start: no helper slot/);
  ({c} = ctx([]));
  const lost = {...waiting, waiting_on:{kind:'ticket', ref:'t_gone99', on:'review'}};
  assert.match(text(c.ticketStartWhenCard(lost)), /when another ticket is in Review/);
  assert.equal(helpers.waitWords(lost, []), 'Starts when another ticket is in Review');
});
test('ORCH-5705: a ticket with several waits names each one, and each other ticket says what starts next', () => {
  const at = {kind:'time', until:'2031-05-01T08:00:00Z'}, on = {kind:'ticket', ref:'ORCH-12', on:'done'};
  const both = {...waiting, waiting_on:at, waits:[on, at]}, stamp = () => '1 May 2031, 08:00';
  assert.equal(helpers.waitWords(both, [other], stamp), 'Waits until 1 May 2031, 08:00, or starts when ORCH-12 is Done');
  assert.equal(helpers.waitWords({...waiting, waits:[waiting.waiting_on, {kind:'pr', ref:'https://github.com/acme/shop/pull/7'}, {kind:'external', ref:'the supplier'}]}, [other]),
    'Starts when ORCH-12 is in Review, or for pull request #7, or for the supplier');
  const away = {kind:'ticket', ref:'MKT-7', on:'done', workspace:'ws_marketing1'};
  assert.match(helpers.waitWords({...both, waits:[at, away]}, [other], stamp), /, or starts when MKT-7 of another workspace is Done$/);
  const {c} = ctx([other, both]);
  assert.equal(text(c.ticketStartWhenCard(other)), 'Next: ORCH-61 · Newsletter starts when this is Done.');
  // one wait, a question, a held start or a run that one of them woke: no other wait is named
  assert.equal(helpers.waitWords({...both, waits:[at]}, [other], stamp), 'Waits until 1 May 2031, 08:00');
  assert.deepEqual(helpers.waitsOf({...both, waiting_on:{kind:'question', ref:'q1'}}), []);
  assert.deepEqual(helpers.waitsOf({...both, waiting_on:{kind:'external', ref:'x', start:true}}), []);
  assert.deepEqual(helpers.waitsOf({...both, status:'active', waiting_on:null}), []);
});
// ORCH-5105: no add-on here starts a waiting ticket (state.starts_waits false): no promise, then "can start now"
test('nothing starts it by itself: the card says it waits, then that it can start now', () => {
  const at = (all, t) => { const {c} = ctx(all); c.state.starts_waits = false; return c.ticketStartWhenCard(t); };
  const card = at([other, waiting], waiting);
  assert.equal(text(card.children[0]), 'This ticket waits until ORCH-12 · Pricing page is in Review. Then press Start now.');
  assert.doesNotMatch(text(card) + card.attrs['aria-label'], /by itself/);
  const over = {...other, status:'review'}, ready = at([over, waiting], waiting);
  assert.equal(text(ready.children[0]), 'This ticket can start now.');
  assert.equal(helpers.waitWords(waiting, [over], null, false), 'Can start now: ORCH-12 is in Review');
  assert.match(text(at([other, waiting], other)), /waits until this is in Review\.$/);
  const dropped = at([{...other, status:'dropped'}, waiting], waiting);
  assert.match(text(dropped.children[0]), /was dropped\. Start this ticket anyway, or remove the wait\.$/);
  // another workspace's ticket starts it when the word arrives: as before
  assert.match(text(at([], {...waiting, waiting_on:{...waiting.waiting_on, workspace:'ws_x'}})), /starts by itself/);
  assert.equal(helpers.waitWords(waiting, [other], null, false), 'Waits until ORCH-12 is in Review');
  // several waits (ORCH-5705): none of them is promised either
  const two = {...waiting, waits:[waiting.waiting_on, {kind:'pr', ref:'https://github.com/acme/shop/pull/7'}]};
  assert.equal(helpers.waitWords(two, [other], null, false), 'Waits until ORCH-12 is in Review, or for pull request #7');
  const merged = {...two, refs:[{url:'https://github.com/acme/shop/pull/7', status:'merged'}]};
  assert.equal(helpers.waitWords(merged, [other], null, false), 'Waits until ORCH-12 is in Review, or can start now: pull request #7 is merged');
});
test('a pull request wait shows the card only when nothing starts it by itself', () => {
  const url = 'https://github.com/o/r/pull/9', t = {...waiting, waiting_on:{kind:'pr', ref:url}, refs:[{url, status:'checks running'}]};
  const {c} = ctx([t]);
  assert.equal(c.ticketStartWhenCard(t), null);
  c.state.starts_waits = false;
  assert.equal(text(c.ticketStartWhenCard(t).children[0]), 'This ticket waits until the pull request is merged. Then press Start now.');
  assert.equal(text(c.ticketStartWhenCard({...t, refs:[{url, status:'merged'}]}).children[0]), 'This ticket can start now.');
  assert.equal(nodes(c.ticketStartWhenCard({...t, waiting_on:{kind:'pr', ref:'javascript:alert(1)'}})).some(n => n.tag === 'a'), false);
  // another pull request whose number starts the same is not this one
  const other90 = {...t, refs:[{url:url + '0', status:'merged'}, {url, status:'checks running'}]};
  assert.match(text(c.ticketStartWhenCard(other90).children[0]), /waits until the pull request is merged/);
  assert.equal(helpers.waitWords(other90, [], null, false), 'Waits for pull request #9');
  assert.equal(helpers.waitWords({...t, refs:[{url, status:'merged'}]}, [], null, false), 'Can start now: pull request #9 is merged');
});
