// ORCH-3444: a Done or Won't do ticket's chat leaves the Chat list and its count by itself, yet stays reachable:
// from its ticket (the open chat keeps its row) and by search.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
function context(tickets) {
  const h = (tag, attrs, ...children) => ({tag, attrs, style:{}, children:children.flat(Infinity).filter(c => c != null),
    append(...nodes){this.children.push(...nodes);}, prepend(...nodes){this.children.unshift(...nodes);},
    addEventListener(){}, querySelectorAll:() => [], get textContent(){return this.children.map(c => typeof c === 'object' ? c.textContent : c).join('');}});
  const c = vm.createContext({h, fragment:(...children) => h('fragment', {}, children),
    array:v => Array.isArray(v) ? v : [], clean:v => String(v || ''), snapshot:false,
    state:{workspace:'Fish', chat:{messages:[]}, ticket_chats:tickets.map((t, i) => ({id:t.id, key:'FS-' + i, title:t.title, status:t.status,
      last_at:'2026-12-0' + (i + 1) + 'T08:00:00Z', last:{kind:'line', text:'hello'}, unread:2}))},
    ticketOf:id => tickets.find(t => t.id === id) || null, statusWord:t => t.status, shown:t => t,
    time:() => '', date:v => v, MutationObserver:class {observe(){}}, document:{documentElement:{}, addEventListener(){}}, CSS:{supports:() => false},
    iconEl:() => null, window:{addEventListener(){}}, location:{hash:''}, render(){}, setTimeout:() => 0});
  for (const f of ['chat.js', 'ticketchat.js']) vm.runInContext(fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages', f), 'utf8'), c);
  return c;
}
const tickets = [{id:'t_working1', title:'Working one', status:'active'}, {id:'t_review01', title:'Review one', status:'review'},
  {id:'t_doneone1', title:'Done one', status:'done'}, {id:'t_dropped1', title:'Dropped one', status:'dropped'}];
const listed = c => vm.runInContext('chatMoreRows()', c).map(x => x.row.attrs['data-id']).sort().join(',').split(',');

test('chats of Done and Won\'t do tickets leave the list and its count', () => {
  const c = context(tickets);
  assert.deepEqual(listed(c), ['t_review01', 't_working1']);
  assert.equal(vm.runInContext('chatBadge()', c).textContent, '4', 'only the two open chats count (2 unread each)');
});

test('a finished chat stays reachable: while open and while searching', () => {
  const c = context(tickets);
  vm.runInContext("chatUi.open = 't_doneone1'", c);
  assert.deepEqual(listed(c), ['t_doneone1', 't_review01', 't_working1']);
  vm.runInContext("chatUi.open = 'chat'; chatUi.search = 'one'", c);
  assert.deepEqual(listed(c), ['t_doneone1', 't_dropped1', 't_review01', 't_working1']);
});

test('the ticket\'s own status wins over the list row\'s older one', () => {
  const c = context(tickets);
  c.state.ticket_chats[0].status = 'done';  // the row is from an older build; the ticket is working again
  assert.ok(listed(c).includes('t_working1'));
});

// ORCH-5723: a ticket with no chat line and no open question has no row in state.ticket_chats (`orch chat list`).
test('ORCH-5723: the chat of a ticket with nothing in it writes no read mark, however often the state comes', async () => {
  const c = context(tickets), sent = [];
  // as on the page: the answer of every action is a new state, and the open chat marks on every state
  c.act = async (op, args) => { sent.push([op, args]); if (sent.length < 50) await vm.runInContext('tcMarkRead(chatUi.open)', c); return {ok:true}; };
  c.state.ticket_chats = c.state.ticket_chats.filter(r => r.id !== 't_working1');
  vm.runInContext("chatUi.open = 't_working1'", c);
  await vm.runInContext("tcMarkRead('t_working1')", c);
  assert.deepEqual(sent, [], 'no row: nothing is unread');
  // a chat with something new is still marked, once
  vm.runInContext("chatUi.open = 't_review01'", c);
  await vm.runInContext("tcMarkRead('t_review01')", c);
  assert.deepEqual(JSON.parse(JSON.stringify(sent)), [['chat.read', {ticket:'t_review01'}]]);
});

test('ORCH-5723: the open chat keeps its row while its ticket has no chat line and no open question', () => {
  const c = context(tickets);
  c.state.ticket_chats = c.state.ticket_chats.filter(r => r.id !== 't_working1');
  assert.deepEqual(listed(c), ['t_review01'], 'not open: no row, as before');
  vm.runInContext("chatUi.open = 't_working1'", c);
  assert.deepEqual(listed(c), ['t_review01', 't_working1']);
  const row = vm.runInContext('chatMoreRows()', c).find(x => x.row.attrs['data-id'] === 't_working1').row;
  assert.equal(row.attrs['aria-current'], 'true');
  assert.match(row.textContent, /Working one/);
  assert.equal(vm.runInContext('chatBadge()', c).textContent, '2', 'it adds nothing to the number');
  vm.runInContext("chatUi.open = 't_review01'", c);
  assert.deepEqual(listed(c), ['t_review01'], 'another chat opened: it leaves the list again');
});

// ORCH-6972: a group chat said "Not sent. Try again." for a key in the text, though the server had the reason (a plain
// sentence with 422) and trying again never works.
test('ORCH-6972: a refused group message says why under the box and in the note', async () => {
  const c = context(tickets), said = [];
  const why = 'The message has a GitHub token in its text at column 12, so nothing was sent. Remove it and send again.';
  c.state.groups = {hosted:[{ticket:'t_working1', members:[{ws:'ws_a', host:true}, {ws:'ws_b', name:'Printshop'}]}]};
  c.window.orch = {toast:text => said.push(text)};
  c.window.orchAct = async () => ({ok:false, status:422, text:why});
  const r = await vm.runInContext("tcSay({id:'t_working1'}, 'my token x')", c);
  assert.equal(r.ok, false);
  assert.equal(r.text, why);
  assert.deepEqual(said, ['Could not send your message: ' + why]);
  // no reason (no answer at all): the plain line as before
  c.window.orchAct = async () => ({ok:false});
  assert.equal((await vm.runInContext("tcSay({id:'t_working1'}, 'hello')", c)).text, 'Not sent. Try again.');
});
