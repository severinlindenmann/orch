const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/tickets.js'), 'utf8');

// persona test F6: the search words and List/Board were not in the address, so a reload or a shared link lost them.
function load(hash, stored) {
  const from = src.indexOf('const TICKET_VIEWS'), to = src.indexOf('const changesPending');
  const ctx = {location:{hash}, history:{replaceState:(_s, _t, url) => { ctx.location.hash = url; }}, searchFolds:new Set(),
    URLSearchParams, localStorage:{getItem:() => stored || null}, ticketSearch:'', ticketPerson:'', ticketGroup:'', ticketTop:false, ticketSpaces:false, ticketShelf:'', ticketView:'list', calMode:'month', calDay:'', window:{DashHelpers:require('../src/orch_dashboard/web/helpers.js')}};
  vm.createContext(ctx);
  vm.runInContext(src.slice(from, to).replace('let ticketAddressKey', 'var ticketAddressKey') + '\nthis.api = {ticketAddress, writeTicketAddress, syncTicketAddress, savedView};', ctx);
  return ctx;
}
test('the address holds view, search words and the board', () => {
  const ctx = load('#tickets?view=working');
  assert.equal(ctx.api.ticketAddress(), '#tickets?view=working');
  ctx.ticketSearch = ' invoice run '; ctx.ticketView = 'board';
  assert.equal(ctx.api.ticketAddress(), '#tickets?view=working&q=invoice+run&layout=board');
  assert.equal(ctx.api.ticketAddress({view:''}), '#tickets?q=invoice+run&layout=board');
  ctx.ticketSearch = ''; ctx.ticketView = 'list';
  assert.equal(ctx.api.ticketAddress({view:''}), '#tickets');
  ctx.ticketPerson = 'anna';
  assert.equal(ctx.api.ticketAddress({view:''}), '#tickets?who=anna', 'ORCH-236: the Person filter is in the address');
});
test('ORCH-2883: the list names itself on the address when this browser keeps another layout', () => {
  const ctx = load('#tickets?layout=list', 'board');
  ctx.api.syncTicketAddress();
  assert.equal(ctx.ticketView, 'list');
  ctx.ticketTop = true;  // a change in the view row rewrites the address
  ctx.api.writeTicketAddress();
  assert.equal(ctx.location.hash, '#tickets?top=1&layout=list', 'without layout=list a reload shows the kept Board');
  const fresh = load(ctx.location.hash, 'board');
  fresh.api.syncTicketAddress();
  assert.equal(fresh.ticketView, 'list');
  assert.equal(load('#tickets', 'list').api.ticketAddress(), '#tickets', 'the list kept here stays off the address');
});
test('typing writes the address without a new history entry; a reload adopts it', () => {
  const ctx = load('#tickets');
  ctx.api.syncTicketAddress();
  ctx.ticketSearch = 'bill';
  ctx.api.writeTicketAddress();
  assert.equal(ctx.location.hash, '#tickets?q=bill');
  const fresh = load(ctx.location.hash);
  fresh.api.syncTicketAddress();
  assert.equal(fresh.ticketSearch, 'bill');
  const board = load('#tickets?layout=board');
  board.api.syncTicketAddress();
  assert.equal(board.ticketView, 'board');
});
test('Back to an address with no search clears the search', () => {
  const ctx = load('#tickets?q=bill');
  ctx.api.syncTicketAddress();
  assert.equal(ctx.ticketSearch, 'bill');
  ctx.location.hash = '#tickets';
  ctx.api.syncTicketAddress();
  assert.equal(ctx.ticketSearch, '');
});
test('the address is not rewritten when another page is shown', () => {
  const ctx = load('#review');
  ctx.ticketSearch = 'x';
  ctx.api.writeTicketAddress();
  assert.equal(ctx.location.hash, '#review');
});
test('ORCH-1081: the calendar layout, its week view and shown day round-trip through the address', () => {
  const ctx = load('#tickets');
  ctx.ticketView = 'calendar';
  assert.equal(ctx.api.ticketAddress(), '#tickets?layout=calendar');
  ctx.calMode = 'week'; ctx.calDay = '2026-11-16'; ctx.ticketSearch = 'bill';
  ctx.location.hash = '#tickets';
  ctx.api.writeTicketAddress();
  assert.equal(ctx.location.hash, '#tickets?q=bill&layout=calendar&cal=week&day=2026-11-16');
  const fresh = load(ctx.location.hash);
  fresh.api.syncTicketAddress();
  assert.equal(fresh.ticketView, 'calendar');
  assert.equal(fresh.calMode, 'week');
  assert.equal(fresh.calDay, '2026-11-16');
  // the week and day belong to the calendar only; the list and the board never write them
  ctx.ticketView = 'list';
  assert.equal(ctx.api.ticketAddress({q:''}), '#tickets');
  // Back to the month view of today: the address changes, so the shown state follows
  fresh.location.hash = '#tickets?q=bill&layout=calendar';
  fresh.api.syncTicketAddress();
  assert.equal(fresh.calMode, 'month');
  assert.equal(fresh.calDay, '');
  const junk = load('#tickets?layout=calendar&day=tomorrow');
  junk.api.syncTicketAddress();
  assert.equal(junk.calDay, '', 'a broken day is ignored');
  const impossible = load('#tickets?layout=calendar&day=2026-02-30');
  impossible.api.syncTicketAddress();
  assert.equal(impossible.calDay, '', 'a day that does not exist means today, so Next steps from what is shown');
});
test('ORCH-1081: the calendar is remembered like the board when the address names no layout', () => {
  const ctx = load('#tickets', 'calendar');
  ctx.api.syncTicketAddress();
  assert.equal(ctx.ticketView, 'calendar');
});
test('ORCH-905: the Part of filter is in the address and a reload adopts it', () => {
  const ctx = load('#tickets');
  ctx.api.syncTicketAddress();
  ctx.ticketGroup = 't_abc123';
  ctx.api.writeTicketAddress();
  assert.equal(ctx.location.hash, '#tickets?part=t_abc123');
  const fresh = load(ctx.location.hash);
  fresh.api.syncTicketAddress();
  assert.equal(fresh.ticketGroup, 't_abc123');
  ctx.location.hash = '#tickets';
  ctx.api.syncTicketAddress();
  assert.equal(ctx.ticketGroup, '');
});
test('ORCH-905: the ticket page tab is written to and read from the address', () => {
  const t = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.js'), 'utf8');
  const from = t.indexOf('// The selected tab lives'), to = t.indexOf('function selectTicketTab');
  const ctx = {location:{hash:'#ticket/t_x'}, history:{replaceState:(_a, _b, u) => { ctx.location.hash = u; }}, URLSearchParams, href:id => '#ticket/' + encodeURIComponent(id)};
  vm.createContext(ctx);
  vm.runInContext(t.slice(from, to) + '\nthis.api = {writeTicketTab, tabFromAddress};', ctx);
  ctx.api.writeTicketTab('t_x', 'tasks');
  assert.equal(ctx.location.hash, '#ticket/t_x?tab=tasks');
  assert.equal(ctx.api.tabFromAddress('t_x'), 'tasks');
  assert.equal(ctx.api.tabFromAddress('t_y'), '');
  ctx.api.writeTicketTab('t_x', 'overview');
  assert.equal(ctx.location.hash, '#ticket/t_x');
});
test('an explicit layout=list wins over a remembered Board', () => {
  const ctx = load('#tickets?layout=list', 'board');
  ctx.ticketView = 'board';
  ctx.api.syncTicketAddress();
  assert.equal(ctx.ticketView, 'list');
});
test('card and row tooltips show a friendly date, not the raw ISO time; the empty state names the search only when there is one', () => {
  assert.doesNotMatch(src, /title:String\(at/);
  assert.match(src, /title:whenTitle\(at\)/);
  assert.match(src, /ticketSearch \? 'Try another view or clear the search\.' : 'Try another view\.'/);
});
