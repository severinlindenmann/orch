// ORCH-5740: while a click on a ticket is on its way the page keeps refreshing (it stood still, for minutes on a busy
// workspace). The clicked ticket keeps the row the page shows until its answer came; everything else is the server's.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const web = path.join(__dirname, '../src/orch_dashboard/web');
const app = fs.readFileSync(path.join(web, 'app.js'), 'utf8');
const slice = (from, to) => app.slice(app.indexOf(from), app.indexOf(to, app.indexOf(from)));

const row = (id, status) => ({id, status});
const full = (rev, a, b) => ({rev, tickets:[row('a', a), row('b', b)], needs:[]});
const delta = (base, rev, ...upsert) => ({delta:true, base, rev, keys:['rev', 'needs'], set:{rev, needs:[]}, upsert});

function harness() {
  const asked = [], open = [];
  const reply = (body, status = 200) => ({ok:status === 200, status, headers:{get:() => null}, json:async () => body, text:async () => 'No.'});
  const c = vm.createContext({
    console, setTimeout, clearTimeout, Date, Map, Set, JSON, Promise, encodeURIComponent, Uint8Array, Math,
    fetch:(url, o) => new Promise(done => { asked.push(url); open.push({url, have:o?.headers?.['X-Orch-Have'], answer:(b, s) => done(reply(b, s))}); }),
    document:{getElementById:() => ({hidden:true}), addEventListener() {}},
  });
  c.window = c;
  vm.runInContext(fs.readFileSync(path.join(web, 'helpers.js'), 'utf8'), c);
  vm.runInContext(`
    let state, fetching = false, writing = 0, mutation = 0, signedOut = false, lastFetch = 0, lastOk = 0;
    const snapshot = false, starting = new Set(), startedAt = new Map(), seenNeeds = new Set();
    let wsNames; const array = v => Array.isArray(v) ? v : [];
    const ticketOf = id => array(state?.tickets).find(t => t.id === id);
    const render = () => {}, paintUpdated = () => {}, holdChanges = () => {}, slowNote = () => {}, connectionNotice = () => {}, lateSignInCheck = () => {}, toSignIn = () => {};
    const busyOn = () => null, busyOff = () => {}, asBrowserPerson = x => x;
    window.dispatchEvent = () => {}; window.orchQuiet = () => false; window.addEventListener = () => {};
    var CustomEvent = function () {};
    ${slice('let served = null;', 'function route() {')}
    ${slice('async function act(', 'const LOST_NOT_DONE')}
    let serverBoot = null, stateOldAt = 0, oldChanged = false; const noteBoot = () => false; const actLost = async () => ({ok:false, status:0, text:''});
    ${slice('async function actAnswer(', '// ORCH-3569: no sign-in')}
    ${slice('async function refresh()', 'function dialog(')}
    this.act = act; this.accept = accept; this.refresh = refresh;
    this.show = (id, status) => { state.tickets = state.tickets.map(t => t.id === id ? {...t, status} : t); };
    this.now = () => ({rev:state.rev, ...Object.fromEntries(state.tickets.map(t => [t.id, t.status]))});
  `, c);
  const next = async part => { for (let i = 0; i < 50; i++) { const at = open.findIndex(x => x.url.startsWith(part)); if (at >= 0) return open.splice(at, 1)[0]; await new Promise(r => setImmediate(r)); } throw new Error('never asked: ' + part); };
  const quiet = async () => { for (let i = 0; i < 10; i++) await new Promise(r => setImmediate(r)); };
  c.accept(full('r1', 'open', 'open'));
  return {c, next, quiet, asked, now:() => ({...c.now()})};
}

test('a refresh during a click shows the other tickets and leaves the clicked one as the page shows it', async () => {
  const {c, next, quiet, now} = harness();
  const click = c.act('ticket.patch', {ticket:'a'});
  c.show('a', 'done');  // the page's own quick change
  const post = await next('/api/act');
  assert.equal(post.have, 'r1');
  c.refresh();
  (await next('/api/state')).answer(delta('r1', 'r2', row('b', 'active')));
  await quiet();
  assert.deepEqual(now(), {rev:'r2', a:'done', b:'active'}, 'the page went on while the click was open');
  // the answer is a delta to the copy the click was sent with, not to the one the refresh brought: it still fits
  post.answer(delta('r1', 'r3', row('a', 'done')));
  assert.equal((await click).ok, true);
  assert.equal(now().a, 'done');
  // that answer may be older than the refresh: the page asks once more and ends on the newest
  (await next('/api/state?have=r3')).answer(delta('r3', 'r4', row('b', 'active')));
  await quiet();
  assert.deepEqual(now(), {rev:'r4', a:'done', b:'active'});
});

test('a refused click shows the ticket as the server has it', async () => {
  const {c, next, quiet, now} = harness();
  const click = c.act('ticket.patch', {ticket:'a'});
  c.show('a', 'done');
  const post = await next('/api/act');
  c.refresh();
  (await next('/api/state')).answer(delta('r1', 'r2', row('a', 'review')));
  await quiet();
  assert.equal(now().a, 'done');
  post.answer(null, 400);
  assert.equal((await click).ok, false);
  assert.equal(now().a, 'review');
});

test('a change that is no ticket click still holds the refreshes until its answer', async () => {
  const {c, next, quiet, asked} = harness();
  const click = c.act('live.set', {on:true});
  const post = await next('/api/act');
  c.refresh();
  await quiet();
  assert.deepEqual(asked, ['/api/act']);
  post.answer(delta('r1', 'r2'));
  await click;
  await next('/api/state?have=r2');  // the notice that came meanwhile
});

test('a redraw leaves a button alone while its click is on its way', () => {
  const c = vm.createContext({});
  vm.runInContext(slice('const locks =', 'const seenNeeds =') + '\nthis.sync = sync; this.busyNow = busyNow;', c);
  const taken = [];
  const b = {nodeType:1, dataset:{}, classList:{contains:() => false}, attributes:[{name:'aria-busy'}], childNodes:[], hasAttribute:() => false, matches:() => false, removeAttribute:n => taken.push(n)};
  const plain = {nodeType:1, attributes:[], childNodes:[], hasAttribute:() => false};
  c.busyNow.add(b); c.sync(b, plain);
  assert.deepEqual(taken, []);
  c.busyNow.delete(b); c.sync(b, plain);
  assert.deepEqual(taken, ['aria-busy']);
});

test('a tick on a task shows at once; a refused one goes back', async () => {
  const src = fs.readFileSync(path.join(web, 'pages/ticket.js'), 'utf8'), said = [];
  let answer;
  const c = vm.createContext({locks:new Set(), fullTickets:new Map(), render() {}, array:v => v || [],
    state:{tickets:[{id:'a', checklist:[{id:'c1', done:false}, {id:'c2', done:false}]}]},
    act:(op, args) => new Promise(done => { said.push(op, args.done); answer = done; })});
  c.window = {DashHelpers:{resolved:t => !!(t.done || t.wont_do)}, orch:{toast:text => said.push(text)}};
  c.ticketOf = id => c.state.tickets.find(t => t.id === id);
  vm.runInContext(src.slice(src.indexOf('async function toggleTask'), src.indexOf('function localUrl')), c);
  const done = () => c.state.tickets[0].checklist.map(x => x.done).join();
  const click = c.toggleTask('a', 'c1');
  assert.equal(done(), 'true,false', 'before any answer');
  answer({ok:false, text:'No.'});
  await click;
  assert.equal(done(), 'false,false');
  assert.deepEqual(said, ['check.set', true, 'No.']);
});
