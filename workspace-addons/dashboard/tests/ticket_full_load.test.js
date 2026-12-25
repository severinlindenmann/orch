// ORCH-522: the live state holds rows cut short ("slim"); ticketOf gives the whole ticket read from /api/ticket/<id>.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/app.js'), 'utf8');
const block = src.slice(src.indexOf('const sameTicket'), src.indexOf('const href'));
function setup(rows, answers) {
  const log = {urls:[], renders:0};
  const c = vm.createContext({snapshot:false, log, state:{tickets:rows}, array:v => Array.isArray(v) ? v : [], String, Promise,
    render: () => { log.renders++; },
    fetch: async url => { log.urls.push(url); const body = answers[url]; return body ? {ok:true, status:200, json:async () => body} : {ok:false, status:404}; }});
  vm.runInContext(block + ';globalThis.ticketOf = ticketOf; globalThis.fullMissing = fullMissing; globalThis.brokenTickets = brokenTickets;', c);
  return c;
}
const idle = ms => new Promise(r => setTimeout(r, ms));
test('a whole row is used as it is, nothing is read', () => {
  const c = setup([{id:'t_a', key:'WS-1', title:'A'}], {});
  assert.equal(c.ticketOf('ws-1').title, 'A');
  assert.equal(c.log.urls.length, 0);
});
test('a slim row: the whole ticket once read, by id or key', async () => {
  const c = setup([{id:'t_a', key:'WS-1', slim:true, updated_at:'2026-11-18T10:00:00Z', history:[1]}],
    {'/api/ticket/t_a': {ticket:{id:'t_a', key:'WS-1', updated_at:'2026-11-18T10:00:00Z', history:[1, 2, 3]}}});
  assert.equal(c.ticketOf('t_a').slim, true);
  await c.loadFullTicket('t_a');
  assert.equal(c.ticketOf('t_a').history.length, 3);
  assert.equal(c.ticketOf('WS-1').history.length, 3);
  assert.equal(c.log.renders, 1);
});
test('a newer row reads the ticket again and shows the last whole copy meanwhile', async () => {
  const c = setup([{id:'t_a', slim:true, updated_at:'2026-11-18T10:00:00Z'}],
    {'/api/ticket/t_a': {ticket:{id:'t_a', updated_at:'2026-11-18T10:00:00Z', v:1}}});
  await c.loadFullTicket('t_a');
  c.state.tickets = [{id:'t_a', slim:true, updated_at:'2026-11-18T11:00:00Z'}];
  assert.equal(c.ticketOf('t_a').v, 1);
  assert.deepEqual(c.log.urls, ['/api/ticket/t_a', '/api/ticket/t_a']);
  await idle(10);
});
// #3675: a ticket's time counts whole seconds. Two changes in one second (a helper's commands, or a person's two quick
// changes) left the first one's whole copy on the page: its next change carried the old revision and was refused (409).
test('a row changed again in the same second (same time, higher revision) reads the ticket again, once', async () => {
  const at = '2026-11-18T10:00:00Z';
  const answers = {'/api/ticket/t_a': {ticket:{id:'t_a', updated_at:at, revision:3, title:'Posters'}}};
  const c = setup([{id:'t_a', slim:true, updated_at:at, revision:3}], answers);
  await c.loadFullTicket('t_a');
  answers['/api/ticket/t_a'] = {ticket:{id:'t_a', updated_at:at, revision:4, title:'Posters', owner:'Anna'}};
  c.state.tickets = [{id:'t_a', slim:true, updated_at:at, revision:4}];
  assert.equal(c.ticketOf('t_a').revision, 3, 'the last whole copy meanwhile');
  c.ticketOf('t_a');  // a redraw meanwhile asks nothing more
  await idle(10);
  assert.deepEqual(c.log.urls, ['/api/ticket/t_a', '/api/ticket/t_a']);
  assert.equal(c.ticketOf('t_a').revision, 4);
  assert.equal(c.ticketOf('t_a').owner, 'Anna');
  // a whole copy newer than the row (read after a change the live state does not hold yet) is kept, not read again
  c.state.tickets = [{id:'t_a', slim:true, updated_at:at, revision:3}];
  assert.equal(c.ticketOf('t_a').revision, 4);
  await idle(10);
  assert.equal(c.log.urls.length, 2);
});
// #3675: a change that arrives while an older read is still under way. That read answers with the ticket as it was
// before; the change must still get its own read after it, or the page keeps the old copy until the next change.
test('a row that changes while the ticket is being read is read again when that read ends', async () => {
  const at = '2026-11-18T10:00:00Z';
  const c = setup([{id:'t_a', slim:true, updated_at:at, revision:2}], {'/api/ticket/t_a': {ticket:{id:'t_a', updated_at:at, revision:2}}});
  await c.loadFullTicket('t_a');           // the page holds the whole ticket at revision 2
  let n = 0, release;
  c.fetch = async url => {
    c.log.urls.push(url);
    const revision = ++n === 1 ? 3 : 4;    // the first read began before the second change was saved
    if (n === 1) await new Promise(r => { release = r; });
    return {ok:true, status:200, json:async () => ({ticket:{id:'t_a', updated_at:at, revision}})};
  };
  c.render = () => { c.log.renders++; c.ticketOf('t_a'); };  // a redraw asks again, as the page does
  c.log.urls.length = 0;
  c.state.tickets = [{id:'t_a', slim:true, updated_at:at, revision:3}];  // a change: its read begins
  c.ticketOf('t_a');
  await idle(5);
  c.state.tickets = [{id:'t_a', slim:true, updated_at:at, revision:4}];  // the next change arrives during that read
  c.ticketOf('t_a');
  assert.equal(c.log.urls.length, 1, 'one read at a time');
  release();
  await idle(30);
  assert.equal(c.log.urls.length, 2, 'the second change got its own read once the first one ended');
  assert.equal(c.ticketOf('t_a').revision, 4);
  await idle(10);
  assert.equal(c.log.urls.length, 2);
});
// #3675: the answer to a change carries the ticket's row whole; the next refresh cuts it short again. The whole copy
// read before the change must not come back then, not even for the moment until it is read again.
test('a whole row newer than the copy read before replaces it: a slim row after it never shows the older copy', async () => {
  const at = '2026-11-18T10:00:00Z';
  const c = setup([{id:'t_a', slim:true, updated_at:at, revision:12}], {'/api/ticket/t_a': {ticket:{id:'t_a', updated_at:at, revision:12, owner:'Anna'}}});
  await c.loadFullTicket('t_a');
  c.state.tickets = [{id:'t_a', updated_at:at, revision:14, owner:''}];  // the answer to the page's own change: whole
  assert.equal(c.ticketOf('t_a').revision, 14);
  c.state.tickets = [{id:'t_a', slim:true, updated_at:at, revision:14}];  // the refresh after it: cut short again
  assert.equal(c.ticketOf('t_a').revision, 14);
  assert.equal(c.ticketOf('t_a').owner, '');
  await idle(10);
  assert.equal(c.log.urls.length, 1, 'nothing to read again: the whole row was the ticket');
  // an older whole row (a refresh that began before the read) does not replace a newer copy
  c.state.tickets = [{id:'t_a', updated_at:at, revision:13, owner:'Old'}];
  c.ticketOf('t_a');
  c.state.tickets = [{id:'t_a', slim:true, updated_at:at, revision:14}];
  assert.equal(c.ticketOf('t_a').owner, '');
});
test('a finished ticket outside the live state is found once read; an unknown one is marked missing', async () => {
  const c = setup([], {'/api/ticket/t_old': {ticket:{id:'t_old', status:'done'}}});
  assert.equal(c.ticketOf('t_old'), undefined);
  await c.loadFullTicket('t_old');
  assert.equal(c.ticketOf('t_old').status, 'done');
  assert.equal(await c.loadFullTicket('t_nope'), null);
  assert.equal(c.fullMissing.has('t_nope'), true);
});
test('the server answers an unknown ticket with ticket null (no 404): marked missing too', async () => {
  const c = setup([], {'/api/ticket/t_gone': {ticket:null}});
  assert.equal(await c.loadFullTicket('t_gone'), null);
  assert.equal(c.fullMissing.has('t_gone'), true);
});
test('a Looks good still being saved on the live row shows Done on the whole copy, which stays as read', async () => {
  const c = setup([{id:'t_a', slim:true, status:'review', updated_at:'2026-11-18T10:00:00Z'}],
    {'/api/ticket/t_a': {ticket:{id:'t_a', status:'review', updated_at:'2026-11-18T10:00:00Z', history:[1, 2]}}});
  await c.loadFullTicket('t_a');
  c.state.tickets = [{id:'t_a', slim:true, status:'done', accept_saving:true, accept_was:'review', updated_at:'2026-11-18T10:00:00Z'}];
  const t = c.ticketOf('t_a');
  assert.equal(t.status, 'done'); assert.equal(t.accept_saving, true); assert.equal(t.history.length, 2);
  c.state.tickets = [{id:'t_a', slim:true, status:'review', updated_at:'2026-11-18T10:00:00Z'}];  // Undo: the server's row again
  assert.equal(c.ticketOf('t_a').status, 'review');
});
test('a shared copy never reads', () => {
  const c = setup([], {}); c.snapshot = true;
  assert.equal(c.loadFullTicket('t_a'), null);
  assert.equal(c.log.urls.length, 0);
});
test('a failed read for a newer row is not tried again on every redraw', async () => {
  const c = setup([{id:'t_a', slim:true, updated_at:'2026-11-18T10:00:00Z'}],
    {'/api/ticket/t_a': {ticket:{id:'t_a', updated_at:'2026-11-18T10:00:00Z', v:1}}});
  await c.loadFullTicket('t_a');
  c.fetch = async url => { c.log.urls.push(url); return {ok:false, status:500}; };  // the server fails from now on
  c.render = () => { c.log.renders++; c.ticketOf('t_a'); };  // a redraw asks again, as the page does
  c.state.tickets = [{id:'t_a', slim:true, updated_at:'2026-11-18T11:00:00Z'}];
  c.ticketOf('t_a');
  await idle(30);
  assert.equal(c.log.urls.length, 2, 'one read for the newer row, not one per redraw');
  c.state.tickets = [{id:'t_a', slim:true, updated_at:'2026-11-18T12:00:00Z'}];  // the next change reads again
  c.ticketOf('t_a');
  await idle(30);
  assert.equal(c.log.urls.length, 3);
});
test('the parts counted at the last build show on the kept whole copy', async () => {
  const c = setup([{id:'t_a', slim:true, updated_at:'2026-11-18T10:00:00Z', parts_done:0, parts_total:2, children:['t_b', 't_c']}],
    {'/api/ticket/t_a': {ticket:{id:'t_a', updated_at:'2026-11-18T10:00:00Z', parts_done:0, parts_total:2, children:['t_b', 't_c'], v:1}}});
  await c.loadFullTicket('t_a');
  c.state.tickets = [{id:'t_a', slim:true, updated_at:'2026-11-18T10:00:00Z', parts_done:1, parts_total:2, children:['t_b', 't_c']}];  // a part finished
  const t = c.ticketOf('t_a');
  assert.equal(t.v, 1);
  assert.equal(t.parts_done, 1);
  assert.equal(c.log.urls.length, 1, 'the ticket itself did not change: not read again');
});

// ORCH-2388: the row is found through an index built once per ticket list, never by a scan per call.
test('ticketOf finds a row by id or key without scanning the list, and still gives what a scan gives', () => {
  const rows = Array.from({length:10000}, (_, i) => ({id:'t_' + i, key:'WS-' + i, title:'T' + i}));
  const c = setup(rows, {});
  let reads = 0;
  const counted = rows.map(r => new Proxy(r, {get(t, k) { if (k === 'id') reads++; return t[k]; }}));
  c.state.tickets = counted;
  assert.equal(c.ticketOf('t_9999').title, 'T9999');  // builds the index: one pass
  reads = 0;
  for (let i = 0; i < 200; i++) { assert.equal(c.ticketOf('t_' + (9999 - i)).title, 'T' + (9999 - i)); assert.equal(c.ticketOf('ws-' + (9000 - i)).title, 'T' + (9000 - i)); }
  assert.ok(reads < 2000, 'a few reads per look-up, not a scan of 10,000 rows each: ' + reads);
  assert.equal(c.ticketOf('t_nope'), undefined);
  // the first row that fits wins, as with the scan: an id that is another ticket's key
  c.state.tickets = [{id:'t_a', key:'WS-1', title:'A'}, {id:'WS-1', title:'B'}];
  assert.equal(c.ticketOf('WS-1').title, 'A');
  // a list changed in place (same length, or longer) is still answered right
  const list = [{id:'t_a', title:'A'}, {id:'t_b', title:'B'}];
  c.state.tickets = list;
  assert.equal(c.ticketOf('t_b').title, 'B');
  list[1] = {id:'t_c', title:'C'};
  assert.equal(c.ticketOf('t_c').title, 'C'); assert.equal(c.ticketOf('t_b'), undefined);
  list.push({id:'t_d', title:'D'}); list[0] = null;
  assert.equal(c.ticketOf('t_d').title, 'D'); assert.equal(c.ticketOf('t_a'), undefined);
  // a new list replaces the old one
  c.state.tickets = [{id:'t_b', title:'B2'}];
  assert.equal(c.ticketOf('t_b').title, 'B2');
});
test('ORCH-5108: a broken file is remembered with its reason, and forgotten once it is fixed', async () => {
  const answers = {'/api/ticket/MB-2': {ticket:null, broken:{text:'The file is broken.', sure:true}}};
  const c = setup([], answers);
  await c.loadFullTicket('MB-2');
  assert.equal(c.brokenTickets.get('MB-2').text, 'The file is broken.');
  answers['/api/ticket/MB-2'] = {ticket:{id:'t_b', key:'MB-2'}};
  await c.loadFullTicket('MB-2');
  assert.equal(c.brokenTickets.size, 0);
  assert.equal(c.ticketOf('MB-2').id, 't_b');
});
