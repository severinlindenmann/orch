'use strict';
// ORCH-5470: a ticket that waits on a ticket of ANOTHER workspace (waiting_on.workspace, ORCH-4062). That ticket is
// not here: a ticket here with the same key is a different one. The page and the lists name the other workspace,
// never look the key up here, never say "not found" and promise no summary (only title and status come over).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const helpers = require(path.join(WEB, 'helpers.js'));
const src = fs.readFileSync(path.join(WEB, 'pages/ticket.js'), 'utf8');
const listSrc = fs.readFileSync(path.join(WEB, 'pages/tickets.js'), 'utf8');
const statusWordSrc = fs.readFileSync(path.join(WEB, 'app.js'), 'utf8').match(/^const statusWord = .*$/m)[0];
const h = (tag, attrs = {}, ...kids) => ({tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false)});
const text = n => !n ? '' : typeof n === 'string' ? n : (n.children || []).map(text).join('');
const nodes = n => n && typeof n === 'object' ? [n, ...(n.children || []).flatMap(nodes)] : [];

function ctx(all) {
  const calls = [];
  const c = {h, clean:v => String(v ?? ''), href:id => '#ticket/' + id, tickets:() => all, questions:t => (t.questions || []).filter(q => q.answer == null),
    state:{settings:{agents:[{name:'claude', label:'Claude', chosen:true}]}}, window:{DashHelpers:helpers, orch:{toast() {}}},
    act:async (op, args) => { calls.push({op, args}); return {ok:true}; },
    ticketButton:(label, cls, click, attrs = {}) => { const b = h('button', {className:'btn ' + cls, ...attrs}, label); b.onclick = click; return b; }};
  vm.createContext(c);
  vm.runInContext(statusWordSrc, c);
  vm.runInContext(src.slice(src.indexOf('const START_WHEN_WORDS'), src.indexOf('function ticketPlanFirstLine')), c);
  return {c, calls};
}
// the page's own choice between the two cards, as ticket.js makes it where the page is built
const pick = src.match(/^ {4}(t\.waiting_on\?\.workspace \? ticketStartWhenAwayCard\(t\) : ticketStartWhenCard\(t\)),$/m)[1];
const card = (c, t) => { c.t = t; return vm.runInContext(pick, c); };
const ownSameKey = {id:'t_own012', key:'ORCH-12', title:'Our own pricing page', status:'active'};
const waiting = {id:'t_new061', key:'ORCH-61', title:'Newsletter', status:'waiting', revision:7, wait_workspace:'Marketing',
  waiting_on:{kind:'ticket', ref:'ORCH-12', on:'review', workspace:'ws_marketing1'}};
const WORDS = 'Claude starts by itself when ORCH-12 of Marketing is in Review. It gets that ticket’s title and status.';

test('same key here: the card names the other workspace, never the ticket here with that key', async () => {
  const {c, calls} = ctx([ownSameKey, waiting]);
  const got = card(c, waiting);
  assert.equal(got.attrs.className, 'wait-card');
  assert.equal(text(got.children[0]), WORDS);
  assert.equal(text(got.children[1]), 'That ticket is in Marketing, not in this one. Marketing tells this workspace only when its person allowed it.');
  assert.equal(nodes(got).filter(n => n.tag === 'a').length, 0, 'no link to the ticket here');
  assert.doesNotMatch(text(got), /Our own pricing page|Working|summary|results|not found/);
  // the ticket here with the same key says nothing about a ticket that does not wait on it
  assert.equal(card(c, ownSameKey), null);
  const [start, remove] = nodes(got).filter(n => n.tag === 'button');
  assert.deepEqual([text(start), text(remove)], ['Start now', 'Remove the wait']);
  await start.onclick();
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [
    {op:'ticket.patch', args:{ticket:'t_new061', data:{status:'ready'}, if_revision:7}}, {op:'run.start', args:{ticket:'t_new061'}}]);
});
test('no such key here: the same words, nothing about "not found"', () => {
  const {c} = ctx([waiting]);
  const got = card(c, waiting);
  assert.equal(text(got.children[0]), WORDS);
  assert.doesNotMatch(text(got), /not found|summary/);
  // the name is not known (a shared copy, an unreadable list): never the bare id
  const noName = {...waiting, wait_workspace:undefined, waiting_on:{...waiting.waiting_on, on:'done'}};
  assert.equal(text(card(c, noName).children[0]), 'Claude starts by itself when ORCH-12 of another workspace is Done. It gets that ticket’s title and status.');
  assert.equal(text(card(c, noName).children[1]), 'That ticket is in another workspace, not in this one. The other workspace tells this workspace only when its person allowed it.');
  assert.doesNotMatch(text(card(c, noName)), /ws_marketing1/);
});
test('a question open (the other ticket was dropped) speaks instead; what waits on this ticket still shows', () => {
  const third = {id:'t_thr063', key:'ORCH-63', title:'Flyer', status:'waiting', waiting_on:{kind:'ticket', ref:'ORCH-61', on:'review'}};
  let {c} = ctx([waiting]);
  assert.equal(card(c, {...waiting, questions:[{id:'q1', text:'ORCH-12 of Marketing was dropped. Start ORCH-61 anyway, or drop it too?'}]}), null);
  ({c} = ctx([ownSameKey, waiting, third]));
  const both = card(c, waiting);
  assert.equal(both.length, 2);
  assert.equal(text(both[0].children[0]), WORDS);
  assert.equal(text(both[1]), 'Next: ORCH-63 · Flyer starts when this is in Review.');
});
test('the status line and the lists name the other workspace, with or without the same key here', () => {
  for (const all of [[ownSameKey, waiting], [waiting], []]) {
    assert.equal(helpers.waitWords(waiting, all), 'Starts when ORCH-12 of Marketing is in Review');
    assert.equal(helpers.waitWords({...waiting, waiting_on:{...waiting.waiting_on, on:'done'}}, all), 'Starts when ORCH-12 of Marketing is Done');
    assert.equal(helpers.waitWords({...waiting, wait_workspace:''}, all), 'Starts when ORCH-12 of another workspace is in Review');
  }
  // a ref that is no key (a hand-edited file) is never shown as it is
  assert.equal(helpers.waitOf({wait_workspace:'Marketing', waiting_on:{kind:'ticket', ref:'t_abc123', workspace:'ws_marketing1'}}), 'a ticket of Marketing');
});
test('the board tile names the other workspace and offers no pair with the ticket here', () => {
  const c = {h, window:{DashHelpers:helpers}, clean:String, ticketOf:ref => (ref === 'ORCH-12' ? ownSameKey : null), shown:t => t, questions:() => [],
    isOngoingLane:() => false, helperChip:() => null};
  vm.createContext(c);
  const from = listSrc.indexOf('function boardSignal');
  vm.runInContext(listSrc.slice(from, listSrc.indexOf('\n}\n', from) + 3), c);
  const chip = c.boardSignal(waiting, 'blocked');
  assert.equal(chip.tag, 'span');
  assert.equal(text(chip), 'Waits for: ORCH-12 of Marketing');
  // a wait on a ticket here keeps its pair
  const here = c.boardSignal({...waiting, waiting_on:{kind:'ticket', ref:'ORCH-12', on:'review'}}, 'blocked');
  assert.equal(here.attrs['data-other'], 't_own012');
});
