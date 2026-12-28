'use strict';
// ORCH-4959: the Queue tab names every ticket by its title (never its internal id), lists each ticket once and shows
// no cron text; the Triage menu opens in the top layer, inside the screen.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const helpers = require(path.join(WEB, 'helpers.js'));
const h = (tag, attrs = {}, ...kids) => ({tag, attrs:attrs || {}, children:kids.flat(Infinity).filter(x => x != null && x !== false), style:{setProperty(){}}});
const text = n => typeof n === 'string' ? n : (n?.children || []).map(text).join(' ');
const nodes = n => n && typeof n === 'object' ? [n, ...n.children.flatMap(nodes)] : [];

function page(data, open = {}) {
  const c = {h, snapshot:false, fragment:(...k) => h('fragment', {}, k), iconEl:() => null, href:id => '#ticket/' + id, window:{DashHelpers:helpers}};
  vm.createContext(c); vm.runInContext(fs.readFileSync(path.join(WEB, 'pages/queue.js'), 'utf8'), c);
  vm.runInContext('qUi.open = ' + JSON.stringify(open), c);
  const d = {running:[], line:[], after:[], timed:[], needs:[], wont:[], built:[], waits:[], backlog:0, ...data};
  return {say:text(c.queueSay(d)).replace(/\s+/g, ' ').trim(), body:c.queueBody(d)};
}
// every fold and Show open, so each listed ticket is in the tree
const body = data => page(data, {'wait-ticket':true, 'wait-pr':true, 'wait-tickets':true, line:true, timed:true}).body;
const names = tree => nodes(tree).filter(n => n.attrs.className === 'queue-t').map(text);
const card = (tree, id) => nodes(tree).find(n => n.attrs['data-key'] === 'queue-card-' + id);
const once = tree => { const all = names(tree).filter(x => !/^(For (a|its|another|something) |The computer)/.test(x)); assert.deepEqual(all, [...new Set(all)], 'a ticket is listed twice'); assert.ok(!all.some(x => /^t_/.test(x)), 'an id is shown: ' + all); return all; };
const t = (id, more = {}) => ({id:'t_' + id, key:'K-' + id, title:'Ticket ' + id, ...more});
const after = (id, on, more = {}) => t(id, {on:'t_' + on, on_key:'t_' + on, on_title:'Ticket ' + on, event:'review', ...more});

test('a ticket that is not on the page has its title, once, with all that wait for it under it', () => {
  const tree = body({after:[after('b', 'a'), after('c', 'a'), after('d', 'b')]});
  assert.deepEqual(once(tree), ['Ticket a', 'Ticket b', 'Ticket d', 'Ticket c']);
  assert.match(text(card(tree, 'wait')), /Waiting 3[\s\S]*For another ticket 3 tickets in 1 chain/);
  assert.equal(nodes(tree).find(n => n.tag === 'ul').attrs['aria-label'], 'Starts after Ticket a');
});
test('a ticket that is gone or in another workspace has words and no link, never an id', () => {
  const tree = body({after:[after('b', 'gone', {on:null, on_title:''}), after('c', 'x', {on:null, on_key:'MKT-7', on_title:'MKT-7'})]});
  assert.deepEqual(once(tree), ['Another ticket', 'Ticket b', 'MKT-7', 'Ticket c']);
  assert.deepEqual(nodes(tree).filter(n => n.tag === 'a').map(n => n.attrs.href), ['#ticket/t_b', '#ticket/t_c']);
});
test('the followed ticket is named by key and title with its state, in Backlog, Review or Done (ORCH-5291)', () => {
  const tree = body({after:[after('b', 'park', {on_ticket:'PIL-12', on_status:'open', on_backlog:true}),
    after('c', 'read', {on_ticket:'PIL-13', on_status:'review'}), after('d', 'sent', {on_ticket:'PIL-14', on_status:'done'})]});
  assert.deepEqual(names(tree).filter(x => x.startsWith('PIL-')), ['PIL-12 Ticket park', 'PIL-13 Ticket read', 'PIL-14 Ticket sent']);
  for (const said of [/is in Backlog · 1 ticket waits for it/, /is in Review/, /is Done/]) assert.match(text(tree), said);
});
test('a followed ticket with its own row in the group has its key too, and a title that is only the key is not doubled', () => {
  const tree = body({wont:[t('s', {kind:'stopped'})], after:[after('b', 's', {on_ticket:'K-s'}), after('c', 'x', {on_ticket:'K-x', on_title:'K-x', on_status:'done'})]});
  assert.ok(names(tree).includes('K-s Ticket s'), names(tree).join());
  assert.ok(names(tree).includes('K-x'), names(tree).join());
});
test('a chain at a set time, or after a ticket with a question, is not listed a second time', () => {
  const tree = body({timed:[t('a', {at:null, repeat:null})], needs:[t('q', {why:'question'})], after:[after('b', 'a'), after('c', 'b'), after('d', 'q')]});
  assert.deepEqual(once(tree), ['Ticket q', 'Ticket d', 'Ticket a', 'Ticket b', 'Ticket c']);
  assert.equal(card(tree, 'wait'), undefined);
});
test('a stopped ticket that others wait for stands with them and keeps Resume, not again in the fold', () => {
  const tree = body({wont:[t('s', {kind:'stopped'}), t('p', {kind:'person'})], after:[after('b', 's')]});
  assert.deepEqual(once(tree), ['Ticket s', 'Ticket b', 'Ticket p']);
  assert.match(text(card(tree, 'wait')), /stopped by you · 1 ticket waits for it and cannot start .*Resume/);
  assert.match(text(tree), /Won’t start by itself \( 1 \)|Won’t start by itself \(1\)/);
});
test('a repeat is a plain sentence, never the cron line', () => {
  const says = repeat => text(body({timed:[t('a', {repeat, at:null})]}));
  assert.match(says('0 */1 * * *'), /every hour at :00/);
  assert.match(says('0 */6 * * *'), /every 6 hours at :00/);
  for (const odd of ['0 8 * 1 *', '1,31 */5 * * 2', ' 0 8 * 1 * ']) { assert.match(says(odd), /repeats/); assert.ok(!says(odd).includes('*')); }
});
test('a wait for a pull request has words', () => {
  const w = ref => helpers.waitWords({status:'waiting', waiting_on:{kind:'pr', ref}}, []);
  assert.equal(w('https://github.com/o/r/pull/5833'), 'Waits for pull request #5833');
  assert.equal(w(undefined), 'Waits for a pull request');
});

const many = (n, p, more) => Array.from({length:n}, (_, i) => t(p + i, {...more, place:i + 1}));
test('the sentence counts every place, with the numbers the cards show (ORCH-4982)', () => {
  const data = {running:many(5, 'r', {state:'working'}), line:many(27, 'l'), built:many(56, 'b'), timed:many(17, 'm', {at:null, repeat:null}),
    waits:[...many(14, 'c', {reason:'computer'}), ...many(9, 'k', {reason:'tickets'}), ...many(7, 'p', {reason:'pr', number:3})],
    after:[after('x', 'l1'), after('y', 'z', {on_backlog:true}), after('w', 'p1')]};
  const {say, body:tree} = page(data);
  assert.equal(say, '5 helpers are working, 27 tickets are in line. 56 are built and wait for the merge. 32 wait, 14 of them for the computer. 17 start at a set time. 1 more follows one of these.');
  assert.match(text(card(tree, 'wait')), /^\s*Waiting 32 .*The computer is busy 14 tickets.*For another ticket 1 ticket in 1 chain.*For its sub-tickets 9 tickets.*For a pull request 8 tickets/);
  assert.match(text(tree), /Built, waits for the merge \(56\)/);
  assert.match(text(card(tree, 'next')), /Next in line 27 \+ 1 that follows/);
  assert.equal(page({waits:many(1, 'c', {reason:'computer'}), built:many(1, 'b')}).say, '0 helpers are working, 0 tickets are in line. 1 is built and waits for the merge. 1 waits, for the computer.');
});
test('long lists are short: 8 in line, 3 at a set time, then one button for the rest', () => {
  const data = {line:many(10, 'l'), timed:many(5, 'm', {at:null, repeat:null})};
  const short = page(data).body;
  assert.equal(names(short).length, 11);
  assert.match(text(short), /Show 2 more[\s\S]*Show 2 more/);
  assert.equal(names(page(data, {line:true, timed:true}).body).length, 15);
  assert.ok(!/Show \d+ more/.test(text(page({line:many(8, 'l')}).body)));
});
test('a chain that cannot start stands open with its reason and Move to To do; the others wait behind Show', () => {
  const data = {after:[after('b', 'park', {on_backlog:true}), after('c', 'b'), after('d', 'seen')]};
  const shut = page(data).body;
  assert.deepEqual(names(shut).filter(x => x.startsWith('Ticket')), ['Ticket park', 'Ticket b', 'Ticket c']);
  assert.match(text(shut), /is in Backlog · 2 tickets wait for it and cannot start/);
  const todo = nodes(shut).filter(n => n.attrs['data-act'] === 'todo');
  assert.deepEqual(todo.map(n => [n.attrs['data-ticket'], text(n)]), [['t_park', 'Move to To do']]);
  assert.ok(names(page(data, {'wait-ticket':true}).body).includes('Ticket d'));
});
test('a pull request that needs work says so in line, and a ticket nobody works on says so', () => {
  const tree = body({line:[t('a', {place:1, trouble:'checks', at:10}), t('b', {place:2, source:'line'})], needs:[t('g', {why:'gone'})], running:[t('o', {state:'own'})]});
  assert.match(text(tree), /its pull request has failed checks · starts in about 10 min/);
  assert.match(text(tree), /starts when a helper is free/);
  assert.match(text(tree), /no helper works on it now/);
  assert.match(text(tree), /works in a session of its own/);
});

// ORCH-5474: Change what it waits for. What the sheet sends for one click, in order.
async function change(row, click, more = {}) {
  const sent = [], kid = (tag, attrs = {}, ...kids) => Object.assign(h(tag, attrs, ...kids), {append() {}, addEventListener(_, fn) { this.click = fn; }});
  let sheet;
  const c = {h:kid, snapshot:false, route:() => ({kind:''}), fetch:async () => ({ok:false}), fragment:(...k) => h('fragment', {}, k), iconEl:() => null, href:id => '#ticket/' + id,
    act:async (op, args) => { sent.push([op, args]); return {ok:true}; }, dialog:() => ({d:{append(n) { sheet = n; }}}),
    window:{DashHelpers:helpers, orch:{open() {}, close() {}, toast() {}}}};
  vm.createContext(c); vm.runInContext(fs.readFileSync(path.join(WEB, 'pages/queue.js'), 'utf8'), c);
  vm.runInContext('qUi.data = ' + JSON.stringify({running:[t('run')], line:[t('new', {key:'K-new'})], after:[row], ...more}), c);
  c.queueWait(row.id);
  await sheet.click({target:{closest:() => ({dataset:click, disabled:false})}});
  return sent.map(([op, args]) => { assert.equal(op, 'ticket.wait'); return JSON.parse(JSON.stringify(args)); });  // plain objects of this realm
}
test('the Review/Done switch keeps the workspace of the wait and the other waits of the ticket', async () => {
  const far = after('b', 'x', {on:null, on_key:'WEB-9', workspace:'ws_other', more:2});
  assert.deepEqual(await change(far, {waitEvent:'done'}), [{ticket:'t_b', on:'WEB-9', workspace:'ws_other', event:'done', also:true}]);
  assert.deepEqual(await change(after('b', 'run', {workspace:null, more:0}), {waitEvent:'done'}), [{ticket:'t_b', on:'t_run', event:'done'}]);
});
test('another ticket to wait for replaces only the wait shown: the other waits stay', async () => {
  const far = after('b', 'x', {on:null, on_key:'WEB-9', workspace:'ws_other', more:1, event:'done'});
  assert.deepEqual(await change(far, {waitTo:'K-new'}), [{ticket:'t_b', on:'K-new', event:'done', also:true}, {ticket:'t_b', clear:true, on:'WEB-9', workspace:'ws_other'}]);
  assert.deepEqual(await change(after('b', 'run', {more:0}), {waitTo:'K-new'}), [{ticket:'t_b', on:'K-new', event:'review'}]);
  assert.deepEqual(await change(after('b', 'new', {more:1}), {waitTo:'K-new'}), [], 'the ticket it waits for already: nothing is sent, nothing is cleared');
});
// #6484: with no add-on on that starts waiting tickets (state.starts_waits, ORCH-5105) no words here promise a start
function words(starts_waits, row = after('b', 'run')) {
  const kid = (tag, attrs = {}, ...kids) => Object.assign(h(tag, attrs, ...kids), {append(...n) { this.children.push(...n); }, addEventListener() {}}), sheets = [];
  const c = {h:kid, snapshot:false, state:{starts_waits, runs:[]}, fragment:(...k) => kid('fragment', {}, k), iconEl:() => null, href:id => '#ticket/' + id, addons:() => [],
    dialog:() => { const d = kid('dialog'); sheets.push(d); return {d}; }, window:{DashHelpers:helpers, orch:{open() {}, close() {}, toast() {}}, matchMedia:() => ({matches:false})}};
  vm.createContext(c); vm.runInContext(fs.readFileSync(path.join(WEB, 'pages/queue.js'), 'utf8'), c);
  vm.runInContext('queueFollow = () => {}; queueSettings = () => null; qUi.data = ' + JSON.stringify({running:[t('run')], line:[], after:[row]}), c);
  const legend = text(nodes(c.queuePage()).find(n => n.attrs['data-key'] === 'queue-legend')).trim();
  c.queueHow(); c.queueWait(row.id);
  return {legend, sheets:sheets.map(text).join(' ')};
}
test('no word on the Queue page promises a start that nothing here makes', () => {
  const off = words(false), on = words(true);
  assert.match(off.legend, /waits until the ticket above is in Review or Done\. Nothing starts it by itself here\.$/);
  assert.doesNotMatch(off.legend + off.sheets, /starts by itself|Start when that ticket/);
  assert.match(off.sheets, /“Ticket b” waits for the ticket you pick here\./);
  assert.match(on.legend, /starts by itself when the ticket above is in Review or Done$/);
  assert.match(on.sheets, /“Ticket b” starts by itself after the ticket you pick here\./);
  assert.match(words(false, after('b', 'x', {on:null, on_key:'WEB-9', workspace:'ws_o'})).legend, /starts by itself/, 'another workspace starts it on arrival');
});
test('Move to To do on a followed ticket the state does not list yet sends the revision the Queue read (ORCH-5740)', async () => {
  const sent = [];
  const c = {h, snapshot:false, window:{DashHelpers:helpers}, ticketOf:() => null, actRetry:async (op, args) => { sent.push([op, args()]); return {ok:true}; }};
  vm.createContext(c); vm.runInContext(fs.readFileSync(path.join(WEB, 'pages/queue.js'), 'utf8'), c);
  vm.runInContext('qUi.data = ' + JSON.stringify({after:[after('b', 'a', {on_revision:3})]}), c);
  await vm.runInContext("qPatch('t_a', {status:'ready'})", c);
  assert.deepEqual(JSON.parse(JSON.stringify(sent)), [['ticket.patch', {ticket:'t_a', data:{status:'ready'}, if_revision:3}]]);
});
