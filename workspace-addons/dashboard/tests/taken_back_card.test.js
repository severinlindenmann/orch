// ORCH-4616: a question its helper took back stayed in the ticket chat as a Needs you card with its buttons; Discard
// and the answer buttons only said "This question was taken back" in red and the card stayed. A refused click now
// reads the workspace again and, when the question was taken back, the card leaves; the chat shows the plain
// "No longer needed" line instead of the card.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const DashHelpers = require('../src/orch_dashboard/web/helpers.js');

const pages = path.join(__dirname, '../src/orch_dashboard/web/pages');
const ticketSrc = fs.readFileSync(path.join(pages, 'ticket.js'), 'utf8');
const start = ticketSrc.indexOf('function mountQuestion(');
const mountSrc = ticketSrc.slice(start, ticketSrc.indexOf('\nasync function openNeed(', start));

const REASON = 'Not needed: the five build tickets did start by themselves';
const TAKEN = {id:'q6', text:'Start them now?', options:['Start all five now', 'One after another', 'Wait'], recommended:'One after another',
  answer:'Taken back: ' + REASON, answered_by:'agent:claude', asked_at:'2026-12-20T08:21:44Z',
  taken_back:{at:'2026-12-20T08:22:46Z', by:'agent:claude', reason:REASON}};
const OPEN = {id:'q6', text:'Start them now?', options:['Start all five now', 'One after another', 'Wait'], recommended:'One after another', answer:null, asked_at:'2026-12-20T08:21:44Z'};

function mount({fresh, act}) {
  const tickets = [{id:'t_n6m837', key:'ORCH-4569', title:'Chat drafts', questions:[{...OPEN}]}];
  const calls = {renders:0, refreshes:0, toasts:[], destroyed:0, acts:[]};
  let opts = null;
  const host = {isConnected:true, dataset:{key:'question-q6'}, querySelector:() => null};
  const c = vm.createContext({
    array:v => Array.isArray(v) ? v : [], clean:v => String(v ?? ''), name:v => String(v || ''),
    ticketOf:id => tickets.find(t => t.id === id), locks:new Set(), mounts:new Map(), sends:new Map(), mutation:0,
    render:() => { calls.renders++; }, refresh:() => { calls.refreshes++; },
    accept:next => { tickets.splice(0, tickets.length, ...next.tickets); },
    act:async (...a) => { calls.acts.push(a); return act(...a); },
    fetch:async () => ({ok:true, json:async () => ({tickets:fresh})}),
    setTimeout:f => { f(); return 0; },
    window:{DashHelpers, orch:{toast:(text, kind) => calls.toasts.push([text, kind]), close:async () => {}, resolve:async () => {}},
      QuestionCard:{mount:(el, q, o) => { opts = o; return {destroy:() => { calls.destroyed++; }}; }}},
  });
  vm.runInContext(mountSrc, c);
  c.mountQuestion(host, {ticket:'t_n6m837', id:'q6', digest:'d', title:'Start them now?', text:'', options:[]});
  return {c, calls, host, opts: () => opts};
}
const refusedTakenBack = async () => ({ok:false, text:'This question was taken back: ' + REASON});

test('Discard on a question taken back meanwhile removes the card and says why once', async () => {
  const fresh = [{id:'t_n6m837', key:'ORCH-4569', title:'Chat drafts', questions:[{...TAKEN}]}];
  const {c, calls, host, opts} = mount({fresh, act:refusedTakenBack});
  assert.equal(c.mounts.has(host), true);
  const r = await opts().discard();
  assert.equal(r.ok, true, 'the card treats it as settled: no red error with buttons left');
  assert.equal(c.mounts.has(host), false, 'the mounted card is let go');
  assert.equal(calls.destroyed, 1);
  assert.ok(calls.renders >= 1, 'the page redraws, so the card leaves the chat');
  assert.equal(c.locks.has('question-q6'), false, 'the lock is let go');
  assert.deepEqual(calls.toasts.map(t => t[0]), ['This question was taken back: ' + REASON]);
});

test('an answer to a question taken back meanwhile removes the card too', async () => {
  const fresh = [{id:'t_n6m837', key:'ORCH-4569', title:'Chat drafts', questions:[{...TAKEN}]}];
  const {c, calls, host, opts} = mount({fresh, act:refusedTakenBack});
  const r = await c.sends.get(c.mounts.get(host))('One after another');
  assert.equal(r.status, 0);
  assert.equal(c.mounts.has(host), false);
  assert.ok(calls.renders >= 1);
  assert.equal(c.locks.has('question-q6'), false);
  assert.equal(calls.toasts.length, 1);
  assert.equal(typeof opts().discard, 'function');
});

test('a Discard refused for another reason keeps the card and its error', async () => {
  const fresh = [{id:'t_n6m837', key:'ORCH-4569', title:'Chat drafts', questions:[{...OPEN}]}];
  const {c, calls, host, opts} = mount({fresh, act:async () => ({ok:false, text:'Could not reach the workspace.'})});
  const r = await opts().discard();
  assert.deepEqual({...r}, {ok:false, text:'Could not reach the workspace.'});
  assert.equal(c.mounts.has(host), true, 'the question is still open: the card stays to try again');
  assert.equal(c.locks.has('question-q6'), false);
  assert.equal(calls.toasts.length, 0);
});

test('Discard that works still closes the card once', async () => {
  const {c, calls, host, opts} = mount({fresh:[], act:async () => ({ok:true})});
  const r = await opts().discard();
  assert.equal(r.ok, true);
  assert.equal(c.mounts.has(host), false);
  assert.deepEqual(calls.toasts.map(t => t[0]), ['Discarded · the helper is told']);
  // ORCH-5522: the question as the card showed it goes along, so one changed meanwhile is refused
  assert.deepEqual(JSON.parse(JSON.stringify(calls.acts)), [['question.discard', {ticket:'t_n6m837', question:'q6', digest:'d'}]]);
  assert.equal(calls.refreshes, 1);
});

test('the ticket chat shows a taken-back question as one No longer needed line, never a card or an answer', () => {
  const h = (tag, attrs, ...children) => ({tag, attrs, children:children.flat(Infinity).filter(x => x != null)});
  const c = vm.createContext({h, fragment:(...ch) => h('fragment', {}, ch), array:v => Array.isArray(v) ? v : [], clean:v => String(v ?? ''),
    snapshot:false, state:{}, MutationObserver:class {observe(){}}, document:{documentElement:{}, addEventListener(){}}, CSS:{supports:() => false},
    iconEl:() => null, location:{hash:''}, render(){}, setTimeout:() => 0, name:v => String(v || ''), date:v => v, time:() => '',
    window:{addEventListener(){}, DashHelpers, UI:{}}});
  for (const f of ['chat.js', 'ticketchat.js']) vm.runInContext(fs.readFileSync(path.join(pages, f), 'utf8'), c);
  const items = JSON.parse(JSON.stringify(c.tcItems({id:'t_n6m837', updated_at:'2026-12-20T08:22:46Z', history:[], questions:[{...TAKEN}]})));
  assert.deepEqual(items.map(i => i.kind), ['event']);
  assert.equal(items[0].text, 'No longer needed: Start them now? · ' + REASON);
  // a person's Discard is a take-back too: the same one line
  const gone = c.tcItems({id:'t', history:[], questions:[{...TAKEN, answer:'Taken back: Discarded by the person', taken_back:{at:'2026-12-20T08:30:00Z', reason:'Discarded by the person'}}]});
  assert.deepEqual(JSON.parse(JSON.stringify(gone.map(i => [i.kind, i.text]))), [['event', 'No longer needed: Start them now? · Discarded by the person']]);
  // an open question is still the card, an answered one the question and its answer
  assert.deepEqual([...c.tcItems({id:'t', history:[], questions:[{...OPEN}]}).map(i => i.kind)], ['question']);
  assert.deepEqual([...c.tcItems({id:'t', history:[], questions:[{...OPEN, answer:'Wait', answered_at:'2026-12-20T08:23:00Z'}]}).map(i => i.kind)], ['question', 'answer']);
});
