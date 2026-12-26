'use strict';
// ORCH-4412 (owner's pick A and draft D on ORCH-4410): a Space's questions wait in that Space's own Review. The main
// Review, its badge and its cards leave them out and point to them in an "In Spaces" block; Home keeps one row per
// waiting Space; the Space page has a Review tab with its number, the Work tab says "3 questions wait for you" and
// "Asks you" on the rows; a link to a Space card on #review opens it in that Space's Review.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const read = f => fs.readFileSync(path.join(WEB, f), 'utf8');
const helpers = require(path.join(WEB, 'helpers.js'));
const kit = {}; vm.runInContext(fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/date.js'), 'utf8'), vm.createContext({window:kit}));
const h = (tag, attrs = {}, ...children) => { const n = {tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false), dataset:{}, classList:{add(){}, remove(){}}}; n.append = (...c) => n.children.push(...c); n.setAttribute = (k, v) => { n.attrs[k] = v; }; n.addEventListener = () => {}; return n; };
const nodes = n => n && typeof n === 'object' ? [n, ...(n.children || []).flatMap(nodes)] : [];
const text = n => !n ? '' : typeof n === 'string' ? n : (n.children || []).map(text).join('');
const byKey = (root, k) => nodes(root).find(n => n.attrs?.['data-key'] === k);
const D = 'a'.repeat(64);

const TRIP = {id:'s_trip01', name:'World Trip 2027', icon:'🌏'};
const OLD = {id:'s_old001', name:'Old move', icon:'', finished:true};
const TICKETS = [
  {id:'t_tax001', key:'PER-88', title:'Tax return', status:'waiting', questions:[{id:'q1', text:'Send it now?'}]},
  {id:'t_fly001', key:'PER-166', title:'Book the flights', status:'waiting', space:TRIP.id, questions:[{id:'q1', text:'Flights to book now'}]},
  {id:'t_hos001', key:'PER-201', title:'Hostel', status:'waiting', space:TRIP.id, parent:'t_fly001', questions:[{id:'q2', text:'3 nights or 4?'}]},
  {id:'t_rep001', key:'PER-190', title:'Sort the trip tickets', status:'review', space:TRIP.id, questions:[]},
  {id:'t_old001', key:'PER-12', title:'Boxes', status:'waiting', space:OLD.id, questions:[{id:'q1', text:'Keep the boxes?'}]},
];
const card = (tid, q, extra = {}) => ({id:q ? 'core:q:' + tid + ':' + q : 'core:review:' + tid, ticket:tid, key:q || 'review', kind:q ? 'choice' : 'check',
  card:{kind:q ? 'choice' : 'check', title:tid}, digest:D, since:'2026-12-17T09:00:00Z', ...extra});
const CARDS = [card('t_tax001', 'q1'), card('t_fly001', 'q1', {space:TRIP.id}), card('t_hos001', 'q2', {space:TRIP.id}), card('t_rep001', null, {space:TRIP.id}), card('t_old001', 'q1', {space:OLD.id})];
const ITEMS = [{ticket:'t_tax001', question:'q1'}, {ticket:'t_fly001', question:'q1', space:TRIP.id}, {ticket:'t_hos001', question:'q2', space:TRIP.id},
  {ticket:'t_rep001', question:null, space:TRIP.id}, {ticket:'t_old001', question:'q1', space:OLD.id}];
const ROWS = TICKETS.filter(t => t.questions.length).map(t => ({id:'core:q:' + t.id + ':' + t.questions[0].id, source:'core', ticket:t.id, since:'2026-12-17T09:00:00Z', title:t.title, answer:{question:t.questions[0].id, digest:D, options:['A', 'B']}}));

function ctx(over = {}) {
  const state = {settings:{}, runs:{}, services:[], spaces:[TRIP, OLD], review:{cards:CARDS, answered:[{ticket:'t_tax001', id:'x1'}, {ticket:'t_fly001', id:'x2'}]},
    counts:{needs_you:{count:5, items:ITEMS, outside:1, spaces:{[TRIP.id]:3, [OLD.id]:1}, stopped:0, queue:[]}}, ...over};
  const c = {h, window:{DashHelpers:helpers, UI:kit.UI, orch:{toast(){}}}, document:{addEventListener(){}, getElementById:() => null}, addEventListener(){}, locks:new Set(), localStorage:{getItem:() => null, setItem(){}}, setTimeout, clearTimeout,
    name:v => String(v || ''), capitalise:v => v, iconEl:n => n, card:(key, title, suffix, kids) => h('section', {'data-key':key}, title, suffix, kids), emptyRow:t => h('p', {}, t), button:(label, cls) => h('button', {className:'btn ' + cls}, label),
    render(){}, time:v => v, parse:v => new Date(v), now:() => new Date('2026-12-17T12:00:00Z'), array:v => Array.isArray(v) ? v : [], clean:String, state, mounts:new Map(), snapshot:false,
    fragment:(...k) => h('fragment', {}, k), heading:(t, s) => h('header', {'data-key':'heading'}, t, s), el:(tag, cls, t) => h(tag, {className:cls}, t),
    tickets:() => TICKETS, ticketOf:id => TICKETS.find(t => t.id === id), href:id => '#ticket/' + id, needsList:() => ROWS, titleTag:() => null, shown:t => t,
    act:async () => ({ok:true, status:200})};
  vm.createContext(c);
  for (const f of ['pages/review.js', 'pages/ticket.js', 'pages/home.js']) vm.runInContext(read(f), c);
  vm.runInContext(read('pages/tickets.js').match(/function isStuck\(t\) \{[\s\S]*?\n\}/)[0], c);
  return c;
}

test('the counts split: the main Review and its badge leave Space questions out; each Space has its own number', () => {
  const c = ctx();
  assert.equal(c.needsYouTotal(), 1, 'the badge: only the tax question');
  assert.equal(c.needsToday(TRIP.id).count, 3, 'two questions and a result to check in the trip');
  assert.equal(c.needsToday(OLD.id).count, 1, 'a finished Space keeps its question');
  assert.equal(c.spacesWaiting().map(x => x.space.id + ':' + x.n).join(), TRIP.id + ':3,' + OLD.id + ':1');
});

test('a sub-ticket counts in its parent\'s Space; an older core without item spaces is sorted by the ticket', () => {
  const c = ctx({counts:{needs_you:{count:5, items:ITEMS.map(({space, ...i}) => i), stopped:0, queue:[]}}});
  assert.equal(c.needsYouTotal(), 1);
  assert.equal(c.needsToday(TRIP.id).count, 3, 'PER-201 is a sub-ticket of PER-166, in the trip too');
});

test('the main Review shows only cards outside Spaces and an In Spaces block; the Space Review only its own', async () => {
  const c = ctx();
  c.reviewPage('');
  assert.equal((await c.reviewApi().stack()).map(x => x.ticket).join(), 't_tax001');
  assert.equal(c.reviewSubtitle(), '1 thing needs you.');
  assert.equal((await c.reviewApi().answered()).map(x => x.id).join(), 'x1', 'Answered: this scope only');
  const block = c.reviewInSpaces();
  assert.equal(text(block.children[0]), 'In Spaces');
  const row = byKey(block, 'review-in-space-' + TRIP.id);
  assert.equal(row.attrs.href, '#space/' + TRIP.id + '/review');
  assert.match(text(row), /World Trip 2027.*3 waiting/);
  c.reviewPage(TRIP.id);
  assert.equal((await c.reviewApi().stack()).map(x => x.ticket).sort().join(), 't_fly001,t_hos001,t_rep001');
  assert.equal(c.reviewInSpaces(), null, 'no In Spaces block inside a Space');
  assert.equal(c.reviewTicketHref('t_fly001'), '#space/' + TRIP.id + '/review?ticket=t_fly001', 'Open ticket keeps the Space Review');
  const page = c.reviewPage(TRIP.id);
  assert.equal(byKey(page, 'heading'), undefined, 'the Space head stands above it, no second heading');
  assert.ok(byKey(page, 'review-host-' + TRIP.id), 'its own deck');
});

test('Home: the main questions as rows, one row per waiting Space that opens its Review', () => {
  const c = ctx();
  Object.assign(c, {heading:(t, s) => h('header', {}, t, s)});
  const page = c.home();
  assert.equal(text(byKey(page, 'needs-count')), '5', 'everything that waits, the Spaces too');
  assert.ok(byKey(page, 'need-open-core:q:t_tax001:q1') || byKey(page, 'need-answer-core:q:t_tax001:q1'), 'the tax question is a row');
  assert.equal(byKey(page, 'need-open-core:q:t_fly001:q1'), undefined, 'a trip question is not');
  const row = byKey(page, 'needs-space-' + TRIP.id);
  assert.match(text(row), /World Trip 2027.*3 waiting in this Space/);
  assert.equal(byKey(page, 'needs-space-open-' + TRIP.id).attrs.href, '#space/' + TRIP.id + '/review');
});

test('the router: a #review link to a Space card opens it in that Space\'s Review; the Space has a Review tab', () => {
  const src = read('app.js');
  assert.match(src, /card=core%3A\(\?:q\|review\)%3A\(t_\[a-z0-9\]\{6,16\}\)/);
  assert.match(src, /history\.replaceState\(null, '', '#space\/' \+ sid \+ '\/review' \+ full\.slice\(query\)\)/);
  assert.match(src, /\(files\|links\|review\|chat\)/);  // ORCH-4511 Links, ORCH-4227 Chat
  assert.match(src, /r\.kind === 'space' && r\.tab === 'review'\)\) mountReview\(main\)/);
  const sp = read('pages/spaces.js');
  assert.match(sp, /'data-key':'space-tab-review'/);
  assert.match(sp, /' questions wait for you'/);
  assert.match(sp, /'Asks you'/);
  assert.match(sp, /' questions still open'/);
  assert.match(sp, /'Answer them'/);
  assert.match(sp, /'Finish anyway'/);
  assert.doesNotMatch(sp, /plan-needs/, 'the Work tab has no Needs you list any more');
});

test('ORCH-4506: every tab of a Space, Review too, has the one head with the page heading (ORCH-5422)', () => {
  const sp = read('pages/spaces.js'), page = sp.slice(sp.indexOf('function spacePage(r)'), sp.indexOf('function spModelWord'));
  assert.doesNotMatch(sp, /space-fold/);
  assert.equal(page.match(/className:'space-head'/g).length, 1);
  assert.equal(page.match(/h\('h1'/g).length, 1);
  assert.equal(page.match(/head, crew, tabs,/g).length, 2, 'Review and the other tabs start the same');
});

// ---- ORCH-5456: the pages beside Home and Review that read the needs-you list (found after the merge of ORCH-4412) ----
// ctx with pages/pulse.js and pages/livewall.js loaded on top of the real home.js / review.js
function ctxWith(files, over = {}, more = {}) {
  const c = ctx(over);
  Object.assign(c, {route:() => ({kind:'pulse'}), setInterval:() => 0, clearInterval(){}, Date, ...more});
  c.window.addEventListener = () => {};
  for (const f of files) vm.runInContext(read(f), c);
  return c;
}
const ONLY_SPACES = () => ({counts:{needs_you:{count:4, items:ITEMS.filter(i => i.space), outside:0, spaces:{[TRIP.id]:3, [OLD.id]:1}, stopped:0, queue:[]}}});

test('ORCH-5456 Pulse: questions that wait only in Spaces are one row per Space, never "Nothing needs you now."', () => {
  const c = ctxWith(['pages/pulse.js'], ONLY_SPACES());
  c.needsList = () => ROWS.filter(r => r.ticket !== 't_tax001');
  assert.equal(c.pulseNeedsItems().length, 0, 'nothing outside Spaces');
  const el = c.pulseNeedsCard(c.pulseNeedsItems(), vm.runInContext('pulseSpaces()', c));
  assert.equal(byKey(el, 'pulse-needs-none'), undefined, text(el));
  assert.doesNotMatch(text(el), /Nothing needs you/);
  assert.equal(text(byKey(el, 'pulse-needs-n')), '4', 'the card\'s number counts what waits in the Spaces');
  assert.match(text(byKey(el, 'needs-space-' + TRIP.id)), /World Trip 2027.*3 waiting in this Space/);
  assert.equal(byKey(el, 'needs-space-open-' + TRIP.id).attrs.href, '#space/' + TRIP.id + '/review');
  // with nothing anywhere the card still says so
  const none = ctxWith(['pages/pulse.js'], {counts:{needs_you:{count:0, items:[], stopped:0, queue:[]}}});
  none.needsList = () => []; none.tickets = () => [];
  assert.match(text(none.pulseNeedsCard(none.pulseNeedsItems(), vm.runInContext('pulseSpaces()', none))), /Nothing needs you now\./);
});

test('ORCH-5456 Pulse: the line above the card and the "Needs you" chip count what waits in the Spaces too', () => {
  const c = ctxWith(['pages/pulse.js'], ONLY_SPACES());
  c.needsList = () => ROWS.filter(r => r.ticket !== 't_tax001');
  c.window.UI = {...c.window.UI, statusIcon:() => null, pageNotice:() => null, pageEmpty:o => h('div', {'data-key':o.dataKey}, o.title), state:() => null};
  let since = null, chip = null;
  Object.assign(c, {pulseTools:n => { chip = n.needs; return null; }, pulseMonitor:() => null});
  vm.runInContext('pulseUi.state = "live"', c);
  const page = c.pulsePage();
  since = text(byKey(page, 'pulse-since'));
  assert.match(since, /3 questions wait for you and 1 result is ready to check/);
  assert.equal(chip, 4);
  assert.equal(byKey(page, 'pulse-empty'), undefined, 'not "All quiet" while Spaces wait');
});

test('ORCH-5456 the wall: its needs-you tiles and its number hold the Space tickets too', () => {
  const c = ctxWith(['pages/livewall.js']);
  assert.deepEqual(JSON.parse(JSON.stringify(c.liveWallNeeds().map(n => n.id))).sort(), ['t_fly001', 't_hos001', 't_old001', 't_rep001', 't_tax001']);
  assert.equal(c.liveWallNeeds().find(n => n.id === 't_rep001').word, 'Review');
  assert.equal(c.liveWallNeedTotal(), 5, '1 outside, 3 and 1 in the two Spaces');
  assert.equal(c.needsYouTotal(), 1, 'the Review badge stays the main Review\'s number');
});

test('ORCH-5456 search: a result to check in a Space opens that Space\'s Review, one outside the main Review', () => {
  const {searchNeedRow} = require(path.join(WEB, 'pages/search.js'));
  const rep = TICKETS.find(t => t.id === 't_rep001'), fly = TICKETS.find(t => t.id === 't_fly001');
  assert.equal(searchNeedRow({ticket:rep.id, question:null}, 0, rep, 'PER-190', TRIP.id).href, '#space/' + TRIP.id + '/review');
  assert.equal(searchNeedRow({ticket:rep.id, question:null}, 0, rep, 'PER-190', '').href, '#review');
  const left = searchNeedRow({ticket:rep.id, question:null, stopped:'reviewer:unsure'}, 0, rep, 'PER-190', '');
  assert.equal(left.label, 'Sort the trip tickets is ready to check', 'ORCH-5711: a result the Reviewer left, not stopped work'); assert.equal(left.href, '#review');
  const q = searchNeedRow({ticket:fly.id, question:'q1'}, 1, fly, 'PER-166', TRIP.id);
  assert.deepEqual([q.kind, q.href, q.label, q.id], ['question', '#ticket/t_fly001', 'Flights to book now', 'need-1']);
  // the palette asks the page which Space an item is in (pages/home.js itemSpace)
  assert.match(read('pages/search.js'), /searchNeedRow\(i, n, t, key\(t\), typeof itemSpace === 'function' \? itemSpace\(i\) : '', clean\)/);
});

test('ORCH-5456 a Space\'s Review: a click on its ticket link remembers the scroll place like the main Review', () => {
  let click = null;
  const c = ctx();
  const win = {...c.window, scrollY:340};
  const c2 = vm.createContext({...c, window:win, route:() => ({kind:'space', id:TRIP.id, tab:'review'}), location:{hash:'#space/' + TRIP.id + '/review'},
    document:{addEventListener:(type, fn) => { if (type === 'click' && !click) click = fn; }, getElementById:() => null, querySelector:() => null}});
  vm.runInContext(read('pages/review.js') + '\n;globalThis.__keep = () => reviewKeepY;', c2);
  const link = href => ({getAttribute:() => href, closest:() => null});
  // a tiny stand-in for closest(): the listener's own selector list decides
  const target = href => ({closest:sel => sel.includes('a[href') ? (sel.split(/,(?=a\[)/).some(one => {
    const starts = /href\^="([^"]+)"/.exec(one), has = /href\*="([^"]+)"/.exec(one);
    return starts && href.startsWith(starts[1]) && (!has || href.includes(has[1]));
  }) ? link(href) : null) : null});
  click({target:target('#space/' + TRIP.id + '/review?ticket=t_fly001')});
  assert.equal(c2.__keep()?.y, 340, 'the Space Review link is not seen by the click listener');
  vm.runInContext('reviewKeepY = null', c2);
  click({target:target('#space/' + TRIP.id)});
  assert.equal(c2.__keep(), null, 'a link to the Space\'s Work tab is not a Review link');
  click({target:target('#review?ticket=t_tax001')});
  assert.equal(c2.__keep()?.y, 340, 'the main Review link still counts');
});
