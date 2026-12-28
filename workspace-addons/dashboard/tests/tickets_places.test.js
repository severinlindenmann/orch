"use strict";
// ORCH-4985 (owner picked A on ORCH-4961): the Tickets list shows what is built, not started and waiting, and for what.
// places.json: the same cases as the core's rule (test_places.py runs them through orch.standing.place).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const helpers = require(path.join(WEB, 'helpers.js'));
const src = fs.readFileSync(path.join(WEB, 'pages/tickets.js'), 'utf8');
const CASES = JSON.parse(fs.readFileSync(path.join(__dirname, 'places.json'), 'utf8'));
const GROUP = {needs:'waiting', waiting:'blocked'};  // the page's own names of two groups

function h(tag, attrs = {}, ...kids) {
  const n = {tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false), listeners:{}, dataset:{}, style:{setProperty() {}}, classList:{add() {}}};
  n.setAttribute = (k, v) => { n.attrs[k] = v; };
  n.addEventListener = (type, fn) => { n.listeners[type] = fn; };
  n.querySelector = () => null; n.querySelectorAll = () => [];
  Object.defineProperty(n, 'textContent', {get:() => text(n)});
  return n;
}
const text = n => n == null ? '' : typeof n !== 'object' ? String(n) : (n.children || []).map(text).join('');
const nodes = n => n && typeof n === 'object' ? [n, ...(n.children || []).flatMap(nodes)] : [];
const byKey = (root, key) => nodes(root).find(n => n.attrs?.['data-key'] === key);
function ctx(items, state = {}, hash = '#tickets') {
  const groups = [];
  const UI = {...require('./kit_state.js'), ticketPill:s => h('span', {}, s.word), helperPill:(_s, w) => h('span', {}, w), statusIcon:() => h('svg'),
    shortGroup:o => { groups.push(o); return h('section', {'data-key':o.key}); }};
  const c = {h, fragment:(...k) => h('frag', {}, ...k), window:{DashHelpers:helpers, UI}, array:v => Array.isArray(v) ? v : [], clean:String, URLSearchParams,
    questions:t => (t.questions || []).filter(q => q.answer == null), shown:t => t, chip:t => h('span', {}, t), statusChip:() => null, state:{runs:{}, tickets:items, ...state},
    starting:new Set(), needsList:() => [], tickets:() => items, ticketsAndDropped:() => items, ticketOf:id => items.find(t => t.id === id), sorted:v => v, name:v => String(v || ''), location:{hash}, snapshot:true,
    href:id => '#ticket/' + id, render() {}, iconEl:() => null, now:() => Date.now(), overdue:() => false, dueText:() => '', titleTag:() => null, localStorage:{getItem:() => null, setItem() {}}};
  vm.createContext(c); vm.runInContext(src, c); c.groups = groups; return c;
}
// the facts the core adds to a row (orch.standing.facts), for the cases of places.json
const standsOf = c => c.place === 'built' ? {built:true, pull:7} : c.place === 'trouble' ? {trouble:'checks', pull:7}
  : c.name === 'built, a helper works on it' ? {built:true, pull:7} : c.ticket.status === 'waiting' ? {waits:c.ticket.waiting_on?.hold ? 'computer' : c.ticket.waiting_on?.kind || 'other'} : undefined;

test('the page puts every case where the core does', () => {
  for (const x of CASES) {
    const t = {...x.ticket, stands:standsOf(x)}, c = ctx([t], {counts:{needs_you:{tickets:x.place === 'needs' ? [t.id] : []}}, runs:x.busy ? {[t.id]:{running:true, helper:{state:'working'}}} : {}});
    assert.equal(c.ticketGroupOf(t), x.place === null ? 'done' : GROUP[x.place] || x.place, x.name);
  }
});

const T = (id, status, o = {}) => ({id, key:'X-' + id, title:'T ' + id, status, ...o});
const LIST = [
  T('1', 'active'), T('2', 'ready', {stands:{built:true, pull:12}, checklist:[{done:true}, {done:true}]}), T('3', 'review', {stands:{built:true, pull:13}}), T('4', 'ready', {stands:{trouble:'conflict', pull:14}}),
  T('5', 'ready'), T('6', 'ready', {quiet_week:true}), T('7', 'open'),
  T('8', 'waiting', {waiting_on:{kind:'ticket', ref:'X-5'}, stands:{waits:'ticket'}}),
  T('9', 'waiting', {waiting_on:{kind:'ticket', ref:'X-7'}, stands:{waits:'ticket'}, held_by:{id:'7', key:'X-7', title:'T 7'}}),
  T('10', 'waiting', {waiting_on:{kind:'external', ref:'Monitor: This computer load_per_core 1.5', hold:'m'}, stands:{waits:'computer'}}),
  T('11', 'done', {done_at:new Date().toISOString()}),
];
const HELD = {settings:{merge_queue:true, helpers_now:{aim:3}}, counts:{needs_you:{tickets:[]}}};
const chips = c => Object.fromEntries(nodes(c.viewChips()).filter(n => n.attrs?.['data-key']?.startsWith('view-chip-')).map(n => [n.attrs['data-key'].slice(10), text(n)]));

test('each chip says how many tickets a click on it shows', () => {
  const c = ctx(LIST, HELD), all = chips(c);
  assert.deepEqual(all, {all:'All 10', 'needs-you':'Needs you 0', working:'Being built 1', built:'Built, waits for the merge 2', todo:'Not started 2', waiting:'Waiting 3', quiet:'Quiet for a week 1', backlog:'Backlog 1', 'done-week':'Done this week'});
  for (const [id, words] of Object.entries(all)) if (!['all', 'done-week'].includes(id)) {
    const view = ctx(LIST, HELD, '#tickets?view=' + id);
    assert.equal(view.filteredTickets().length, Number(/\d+$/.exec(words)[0]), id);
  }
  vm.runInContext("ticketSearch = 'T'", c);
  assert.equal(chips(c).all, 'All', 'no number beside a search: the server holds the rest of the hits');
});
test('a result nobody holds in a merge queue still needs the person, and Built says so', () => {
  const c = ctx(LIST, {...HELD, counts:{needs_you:{tickets:['3']}}});
  assert.equal(chips(c)['needs-you'], 'Needs you 1');
  c.toggleGroup('built');
  const table = c.ticketTable(c.filteredTickets());
  assert.match(text(byKey(table, 'group-built')), /Built, waits for the merge 2· after your look the merge queue takes them/);
  assert.match(text(byKey(table, 'part-built:look')), /Your look first \(Review\) 1/);
  assert.match(text(byKey(table, 'part-built:pull')), /Pull request open 1/);
});
test('Built starts folded, To do holds only what is not started, a broken pull request stands apart', () => {
  const c = ctx(LIST, HELD);
  let table = c.ticketTable(c.filteredTickets());
  assert.match(text(byKey(table, 'group-built')), /nothing to do, the merge queue takes them/);
  assert.ok(!byKey(table, 'tree-2'), 'folded');
  assert.match(text(byKey(table, 'group-ready')), /To do 2· not started · the next 2 start when a helper is free/);
  assert.match(text(byKey(table, 'group-trouble')), /Pull request needs work 1/);
  assert.match(text(byKey(table, 'tree-4')), /Pull request #14 has a conflict/);
  c.toggleGroup('built');
  table = c.ticketTable(c.filteredTickets());
  assert.match(text(byKey(table, 'tree-2')), /Pull request #12 open · all tasks done/);
});
test('a click on the Built chip shows its tickets, not a folded line', () => {
  const c = ctx(LIST, HELD, '#tickets?view=built');
  assert.ok(byKey(c.ticketTable(c.filteredTickets()), 'tree-2'));
});
test('the Built chip shows its tickets also when some still need a look, and a fold under All stays there', () => {
  const look = {...HELD, counts:{needs_you:{tickets:['3']}}};
  let table, c = ctx(LIST, look);
  c.toggleGroup('built');
  table = c.ticketTable(c.filteredTickets());
  assert.ok(!byKey(table, 'tree-3'), 'under All the line is folded');
  c = ctx(LIST, look, '#tickets?view=built');
  table = c.ticketTable(c.filteredTickets());
  assert.ok(byKey(table, 'tree-2') && byKey(table, 'tree-3'));
  byKey(table, 'part-toggle-built:look').listeners.click();
  assert.ok(!byKey(c.ticketTable(c.filteredTickets()), 'tree-3'), 'a click folds it');
});
test('Waiting: one folded line per reason with its number; a wait that cannot end stands open in the warning colour', () => {
  const c = ctx(LIST, HELD);
  const table = c.ticketTable(c.filteredTickets());
  assert.deepEqual(nodes(table).map(n => n.attrs?.['data-key']).filter(k => /^part-wait/.test(k || '')), ['part-wait:computer', 'part-wait:ticket']);
  assert.match(text(byKey(table, 'part-wait:computer')), /^› The computer is busy 1· it starts by itself when it has room$/);
  assert.ok(!byKey(table, 'tree-10'));
  const line = byKey(table, 'part-wait:ticket');
  assert.match(text(line), /^⌄ For another ticket 2· 1 can never start: the ticket it waits for is in Backlog$/);
  assert.ok(nodes(line).some(n => /is-warn/.test(n.attrs?.className || '')));
  assert.equal(text(byKey(table, 'waits-9')), 'Cannot start: X-7 is in Backlog');
  const order = nodes(table).map(n => n.attrs?.['data-key']).filter(k => ['tree-8', 'tree-9'].includes(k));
  assert.deepEqual(order, ['tree-9', 'tree-8'], 'the one that cannot start comes first');
  byKey(table, 'part-toggle-wait:ticket').listeners.click();
  assert.ok(!byKey(c.ticketTable(c.filteredTickets()), 'tree-9'), 'a click folds it');
  assert.doesNotMatch(text(c.waitsLine(LIST[9])), /load_per_core/, 'never the raw numbers of a hold');
});
test('the phone shows the same groups and lines', () => {
  const c = ctx(LIST, HELD);
  c.phoneList(c.filteredTickets());
  const of = title => c.groups.find(g => g.title === title);
  assert.equal(of('Built, waits for the merge').folded, true);
  assert.deepEqual(of('Waiting').parts.map(p => [p.label, p.count, p.folded, !!p.warn]), [['The computer is busy', 1, true, false], ['For another ticket', 2, false, true]]);
  assert.match(of('Waiting').parts[1].rows[0].fact, /^Cannot start: X-7 is in Backlog/);
});
test('a move just made is drawn by its new status until the core has looked', () => {
  const c = ctx([LIST[1]], HELD);
  c.shown = t => ({...t, status:'active'});
  assert.equal(c.ticketGroupOf(LIST[1]), 'active');
});
test('a chip shows its tickets, Waiting too; a click still folds a line (ORCH-6585)', () => {
  const look = {...HELD, counts:{needs_you:{tickets:['3']}}}, quiet = [...LIST.slice(0, 9), {...LIST[9], quiet_week:true}];
  let c = ctx(LIST, look, '#tickets?view=needs-you');
  assert.ok(byKey(c.ticketTable(c.filteredTickets()), 'tree-3'));
  c = ctx(quiet, HELD, '#tickets?view=quiet');
  assert.ok(byKey(c.ticketTable(c.filteredTickets()), 'tree-10'));
  c = ctx(LIST, HELD, '#tickets?view=waiting');
  const table = c.ticketTable(c.filteredTickets());
  assert.ok(['tree-8', 'tree-9', 'tree-10'].every(k => byKey(table, k)), 'every ticket the chip counts is in sight');
  c.phoneList(c.filteredTickets());
  assert.deepEqual(c.groups.find(g => g.title === 'Waiting').parts.map(p => p.folded), [false, false], 'the phone too');
  byKey(table, 'part-toggle-wait:computer').listeners.click();
  assert.ok(!byKey(c.ticketTable(c.filteredTickets()), 'tree-10'), 'a click folds it');
});
test('Built, as the Queue tab counts it: not with a helper on it, not when a person sent it back, also when orch put it in line', () => {
  const at = state => ctx(LIST, {...HELD, ...state}).ticketGroupOf(LIST[1]);
  assert.equal(at({start_line:{waiting:['2'], by_hand:[]}}), 'built');
  assert.equal(at({start_line:{waiting:['2'], by_hand:['2']}}), 'ready');
  assert.equal(at({runs:{2:{running:true, helper:{state:'idle'}}}}), 'active');
});
test('a release is a heading, not one of the tickets a chip counts', () => {
  const c = ctx([...LIST, T('12', 'ready', {release:true})], HELD);
  assert.equal(chips(c).todo, 'Not started 2');
});
test('a click on a kept button folds what is open now, also after its warning came or went', () => {
  const c = ctx(LIST, HELD), first = byKey(c.ticketTable(c.filteredTickets()), 'part-toggle-wait:ticket');
  delete LIST[8].held_by;  // the wait can end now: the next draw folds the line, the page keeps the first button
  assert.ok(!byKey(c.ticketTable(c.filteredTickets()), 'tree-9'));
  first.listeners.click();
  assert.ok(byKey(c.ticketTable(c.filteredTickets()), 'tree-9'));
  LIST[8].held_by = {id:'7', key:'X-7', title:'T 7'};
});
