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
