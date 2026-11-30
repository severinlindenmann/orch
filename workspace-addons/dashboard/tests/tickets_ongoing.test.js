'use strict';
// ORCH-2581 (owner picked draft B, 30 Nov): Work and Ongoing on the Tickets page.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const helpers = require(path.join(WEB, 'helpers.js'));
const listSrc = fs.readFileSync(path.join(WEB, 'pages/tickets.js'), 'utf8');

// A node that keeps its listeners, so a test can click the button of an EARLIER draw: the page keeps a drawn button
// (reconcile, by data-key) and with it the click it got then.
function h(tag, attrs = {}, ...kids) {
  const n = {tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false), listeners:{}, dataset:{}, style:{setProperty() {}}, classList:{add() {}}};
  n.setAttribute = (k, v) => { n.attrs[k] = v; };
  n.addEventListener = (type, fn) => { (n.listeners[type] ||= []).push(fn); };
  n.querySelector = () => null; n.querySelectorAll = () => [];
  n.click = () => (n.listeners.click || []).forEach(fn => fn({target:{closest:() => null}}));
  return n;
}
const text = n => !n ? '' : typeof n === 'string' ? n : (n.children || []).map(text).join('');
const nodes = n => n && typeof n === 'object' ? [n, ...(n.children || []).flatMap(nodes)] : [];
const byKey = (root, key) => nodes(root).find(n => n.attrs?.['data-key'] === key);
const keys = (root, prefix) => nodes(root).map(n => n.attrs?.['data-key']).filter(k => k && k.startsWith(prefix));
const pill = word => h('span', {className:'pill'}, word);
const UI = {...require('./kit_state.js'), ticketPill:s => pill(s.word), helperPill:(state, word) => pill(word), statusIcon:name => h('svg', {className:'st ' + name}),
  shortGroup:o => h('section', {className:'card short-group', 'data-key':o.key, folded:o.folded, toggle:o.onToggle}, o.title, o.folded ? [] : o.rows.map(r => h('div', {className:'short-row', 'data-key':r.dataKey, href:r.href}, r.title, r.fact, r.side)))};

function listCtx(items, extra = {}) {
  let draws = 0;
  const c = {h, fragment:(...k) => h('frag', {}, ...k), window:{DashHelpers:helpers, UI}, array:v => Array.isArray(v) ? v : [], clean:String, URLSearchParams,
    questions:t => (t.questions || []).filter(q => q.answer == null), shown:t => t, chip:(t, cls) => h('span', {className:'chip ' + cls}, t),
    statusChip:t => h('span', {className:'chip'}, t.status), state:{runs:{}, tickets:items}, starting:new Set(), needsList:() => [], tickets:() => c.state.tickets,
    ticketOf:id => c.state.tickets.find(t => t.id === id), sorted:v => v, name:v => String(v || ''), location:{hash:'#tickets'}, history:{replaceState(_a, _b, url) { c.location.hash = url; }},
    snapshot:true, href:id => '#ticket/' + id, render() { draws++; }, iconEl:() => null, now:() => Date.now(), overdue:() => false, dueText:() => '',
    titleTag:() => null, parentLine:t => h('p', {}, 'Sub-ticket of ' + t.parent), localStorage:{getItem:() => null, setItem() {}},
    heading:(...a) => h('header', {}, a.filter(x => typeof x === 'string')), statusItems:() => null,
    button:(label, cls) => h('button', {className:'btn ' + cls}, label), ...extra};
  c.draws = () => draws;
  vm.createContext(c); vm.runInContext(listSrc, c); return c;
}
const at = n => '2026-11-2' + (n % 8) + 'T0' + (n % 9) + ':00:00Z';
const BASIC = [
  {id:'q', key:'D-1', title:'Pick a logo', status:'waiting', questions:[{id:'q1', text:'Blue or green?'}], created_at:at(1)},
  {id:'r', key:'D-2', title:'Newsletter draft', status:'review', created_at:at(2)},
  {id:'w', key:'D-3', title:'Price list', status:'active', created_at:at(3)},
  {id:'o', key:'D-4', title:'Later idea', status:'open', created_at:at(4)},
  {id:'d', key:'D-5', title:'Old thing', status:'done', done_at:at(5), created_at:at(0)},
];

const REP = (id, extra = {}) => ({id, key:'R-' + id, title:'Role ' + id, status:'ready', created_at:at(1), repeat:{cron:'*/5 * * * *', next_run:'2026-11-30T06:25:00Z', paused:false, ...extra}});
const ITEMS = [
  ...BASIC,
  REP('rep'),
  REP('paused', {paused:true}),
  {id:'kept', key:'K-1', title:'Dashboard tester', status:'ready', kept_open:true, created_at:at(2)},
  {id:'keptq', key:'K-2', title:'Reviewer', status:'waiting', kept_open:true, questions:[{id:'q1', text:'Which?'}], created_at:at(3)},
  {id:'keptdone', key:'K-3', title:'Old role', status:'done', kept_open:true, created_at:at(4)},
];
const ids = list => list.map(t => t.id).sort();

test('ORCH-2581: a ticket is Ongoing when it repeats or is kept open, and never once finished', () => {
  assert.equal(helpers.ongoingKind(ITEMS.find(t => t.id === 'rep')), 'repeating');
  assert.equal(helpers.ongoingKind(ITEMS.find(t => t.id === 'paused')), 'repeating', 'a paused repeat still repeats');
  assert.equal(helpers.ongoingKind(ITEMS.find(t => t.id === 'kept')), 'kept');
  assert.equal(helpers.ongoingKind(ITEMS.find(t => t.id === 'keptdone')), '', 'a finished ticket is with the finished ones');
  assert.equal(helpers.ongoingKind({...REP('x'), status:'dropped'}), '');
  assert.equal(helpers.ongoingKind({id:'w', status:'active'}), '');
  assert.equal(helpers.ongoingKind({id:'w', status:'ready', kept_open:'yes'}), '', 'only true counts');
  assert.equal(helpers.ongoingKind({id:'w', status:'ready', repeat:null}), '');
});

test('ORCH-2581: the one line of an Ongoing ticket: how often and when next, Paused, or Kept open', () => {
  assert.equal(helpers.ongoingLine(ITEMS.find(t => t.id === 'rep'), () => '07:25'), 'Next 07:25 · every 5 minutes');
  assert.equal(helpers.ongoingLine(ITEMS.find(t => t.id === 'paused'), () => '07:25'), 'Paused');
  assert.equal(helpers.ongoingLine(ITEMS.find(t => t.id === 'kept')), 'Kept open');
  assert.equal(helpers.ongoingLine({id:'w', status:'ready'}), '');
  assert.equal(helpers.ongoingLine(REP('n', {cron:undefined, next_run:undefined})), 'Repeats');
});

test('ORCH-2581: Work leaves Ongoing tickets out, except one that needs the person; Ongoing shows only them', () => {
  const c = listCtx(ITEMS);
  const work = ids(c.filteredTickets());
  assert.deepEqual(work, ['d', 'keptdone', 'keptq', 'o', 'q', 'r', 'w'], 'the kept ticket with a question stays in Needs you');
  c.location.hash = '#tickets?shelf=ongoing'; c.syncTicketAddress();
  assert.deepEqual(ids(c.filteredTickets()), ['kept', 'keptq', 'paused', 'rep']);
  const table = c.ticketTable(c.filteredTickets());
  assert.deepEqual(keys(table, 'group-toggle-'), ['group-toggle-repeating', 'group-toggle-kept'], 'two groups, nothing else');
  assert.match(text(byKey(table, 'group-toggle-repeating')), /Repeating 2/);
  assert.match(text(byKey(table, 'group-toggle-kept')), /Kept open 2/);
  assert.equal(c.ticketAddress(), '#tickets?shelf=ongoing', 'the choice stays on the address');
  assert.equal(c.ticketAddress({shelf:''}), '#tickets');
});

test('ORCH-2581: the phone list shows the same two groups, each row with its line', () => {
  const c = listCtx(ITEMS), rows = [], titles = [];
  const row = c.window.UI.shortGroup;
  c.window.UI.shortGroup = o => { titles.push(o.title); rows.push(...o.rows); return row(o); };
  c.location.hash = '#tickets?shelf=ongoing'; c.syncTicketAddress();
  c.phoneList(c.filteredTickets());
  assert.deepEqual(titles, ['Repeating', 'Kept open']);
  assert.equal(rows.find(r => r.dataKey === 'short-paused').fact, 'Paused');
  assert.equal(rows.find(r => r.dataKey === 'short-kept').fact, 'Kept open');
});

test('ORCH-2581: the Board in Ongoing has the two rows and no dragging; the work Board has no Ongoing tickets', () => {
  const c = listCtx(ITEMS, {snapshot:false});
  c.location.hash = '#tickets?layout=board'; c.syncTicketAddress();
  const work = keys(c.board(), 'card-').filter(k => !k.startsWith('card-menu'));
  assert.ok(!work.includes('card-rep') && !work.includes('card-kept'), 'roles are not among the work');
  assert.ok(work.includes('card-keptq'), 'a question still shows');
  c.location.hash = '#tickets?layout=board&shelf=ongoing'; c.syncTicketAddress();
  const b = c.board();
  assert.deepEqual(keys(b, 'col-').filter(k => !k.startsWith('col-body')), ['col-repeating', 'col-kept']);
  const card = byKey(b, 'card-rep');
  assert.equal(card.attrs.draggable, null, 'Ongoing rows are not lanes to drag between');
  assert.match(text(card), /Next .* · every 5 minutes/);
});

test('ORCH-2581: the menu offers Keep open on work, Stop keeping open on a kept ticket, nothing on a repeat or a finished one', () => {
  const c = listCtx(ITEMS, {snapshot:false});
  const of = id => c.keepOpenItem(ITEMS.find(t => t.id === id));
  assert.equal(text(of('o')), 'Keep open'); assert.equal(of('o').attrs['data-on'], '1');
  assert.equal(text(of('kept')), 'Stop keeping open'); assert.equal(of('kept').attrs['data-on'], '0');
  assert.equal(of('rep'), null);
  const both = {...REP('both'), kept_open:true};  // kept open first, a repeat set later: the mark can still come off
  assert.equal(text(c.keepOpenItem(both)), 'Stop keeping open');
  assert.equal(of('d'), null);
  assert.equal(listCtx(ITEMS).keepOpenItem(ITEMS[3]), null, 'never on a shared copy');
});

test('ORCH-2581: the Work / Ongoing tabs show only once a ticket is Ongoing, with its count', () => {
  assert.equal(listCtx(BASIC).shelfTabs(), null);
  const tabs = listCtx(ITEMS).shelfTabs();
  assert.equal(tabs.attrs.className, 'tabs ticket-shelf', 'the master tabs');
  assert.equal(text(byKey(tabs, 'shelf-work')), 'Work');
  assert.equal(text(byKey(tabs, 'shelf-ongoing')), 'Ongoing4');
  assert.equal(byKey(tabs, 'shelf-work').attrs['aria-current'], 'page');
});
