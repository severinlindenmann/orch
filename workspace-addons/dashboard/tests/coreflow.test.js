const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const WEB = require('node:path').join(__dirname, '../src/orch_dashboard/web');
const read = f => fs.readFileSync(require('node:path').join(WEB, f), 'utf8');
// app.js (shell) and the page modules share one scope as classic scripts; the checks slice one concatenation.
const source = [read('app.js'), ...['home', 'tickets', 'ticket', 'newticket', 'settings'].map(p => read('pages/' + p + '.js'))].join('\n');
const action = source.slice(source.indexOf('async function act('), source.indexOf('async function refresh('));
function context(fetch, snapshot = false) {
  const ctx = {snapshot, state:{tickets:[{id:'t_abcdef', status:'ready'}]}, starting:new Set(), startedAt:new Map(), writing:0, mutation:0, refreshAgain:false, served:null, saving:new Map(), savedOver:false, savingEnd:id => ctx.saving.delete(id), fetch, renders:[], toasts:[]};
  ctx.ticketOf = id => ctx.state.tickets.find(t => t.id === id);
  ctx.render = () => ctx.renders.push({status:ctx.state.tickets[0].status, starting:ctx.starting.has('t_abcdef')});
  ctx.accept = next => { ctx.state = next; };
  ctx.window = {DashHelpers:require('../src/orch_dashboard/web/helpers.js'), orch:{toast:text => ctx.toasts.push(text)}};
  ctx.busyOn = () => null; ctx.busyOff = () => {};  // the pressed button's busy state (click_speed.test.js)
  vm.createContext(ctx); vm.runInContext(action, ctx); return ctx;
}
test('Start moves immediately and reconciles with the server', async () => {
  let resolve;
  const ctx = context(() => new Promise(r => { resolve = r; }));
  const pending = ctx.act('run.start', {ticket:'t_abcdef'});
  assert.equal(ctx.state.tickets[0].status, 'active');
  assert.equal(ctx.starting.has('t_abcdef'), true);
  resolve({status:200, json:async () => ({tickets:[{id:'t_abcdef', status:'review'}]})});
  assert.equal((await pending).ok, true);
  assert.equal(ctx.state.tickets[0].status, 'review');
  assert.equal(ctx.starting.size, 0);
});
test('Start failure restores the status and reports it', async () => {
  const ctx = context(async () => ({status:422, text:async () => 'No agent'}));
  assert.equal((await ctx.act('run.start', {ticket:'t_abcdef'})).ok, false);
  assert.equal(ctx.state.tickets[0].status, 'ready');
  assert.equal(ctx.toasts.length, 1);
  assert.equal(ctx.writing, 0);
});
test('a failed action never shows the raw answer: a proxy page, a crash or no answer become one plain sentence (R8.4)', async () => {
  const proxy = await context(async () => ({status:502, text:async () => '<html><body><h1>502 Bad Gateway</h1></body></html>'})).act('ticket.edit', {ticket:'t_abcdef'});
  assert.equal(proxy.text, 'orch did not answer. Try again in a moment.');
  const crash = await context(async () => ({status:500, text:async () => 'Traceback (most recent call last):\n  File "x.py", line 1'})).act('ticket.edit', {ticket:'t_abcdef'});
  assert.equal(crash.text, 'orch did not answer. Try again in a moment.');
  const refused = await context(async () => ({status:400, text:async () => ''})).act('ticket.edit', {ticket:'t_abcdef'});
  assert.equal(refused.text, 'That did not work. Try again.');
  const plain = await context(async () => ({status:422, text:async () => 'Give the ticket a title first.'})).act('ticket.edit', {ticket:'t_abcdef'});
  assert.equal(plain.text, 'Give the ticket a title first.', 'the server\'s own plain sentence is kept');
  const offline = await context(async () => { throw new TypeError('Failed to fetch'); }).act('ticket.edit', {ticket:'t_abcdef'});
  assert.equal(offline.ok, false);
  assert.equal(offline.text, 'orch did not answer. Try again in a moment.');
});
test('snapshot actions never fetch or alter tickets', async () => {
  const ctx = context(() => { throw Error('network'); }, true);
  assert.equal((await ctx.act('run.start', {ticket:'t_abcdef'})).ok, false);
  assert.equal(ctx.state.tickets[0].status, 'ready');
});
const initSource = read('app.js').slice(read('app.js').lastIndexOf('if (snapshot) accept('));
const refSource = source.slice(source.indexOf('const oneLine ='), source.indexOf('function refRows('));
function referenceContext(snapshot) {
  const ctx = {snapshot, URL, array:x => x || [], ticketOf:() => ({id:'t_other01', title:'Current title', status:'review'}), clean:x => x, statusWord:() => 'Review', href:id => '#ticket/' + id, iconEl:x => x, h:(tag, attrs, ...children) => ({tag, attrs, children})};
  vm.createContext(ctx); vm.runInContext(refSource, ctx); return ctx;
}
test('snapshot file and artifact references have no opening action', () => {
  const ctx = referenceContext(true);
  for (const ref of [{kind:'file', path:'docs/a.md'}, {kind:'file', path:'/local/a.md', local:true}, {kind:'artifact', ticket:'t_other01', name:'a.md'}]) {
    const row = ctx.refRow({refs:[ref]}, ref);
    assert.equal(row.children[0].tag, 'span');
    assert.equal(row.children[0].attrs['data-action'], undefined);
  }
});
test('live local files stay text, project files use stored indices and tickets resolve current titles', () => {
  const ctx = referenceContext(false);
  const ref = {kind:'file', path:'docs/a.md'};
  const row = ctx.refRow({id:'t_abcdef', refs:[{}, ref]}, ref);
  assert.equal(row.children[0].attrs['data-n'], 2);
  assert.equal(row.children[0].attrs['data-action'], 'ref-preview');
  assert.equal(ctx.refRow({refs:[ref]}, {...ref, local:true}).children[0].tag, 'span');
  const ticket = ctx.refRow({refs:[]}, {kind:'ticket', ticket:'t_other01'});
  assert.equal(ticket.children[0].attrs.href, '#ticket/t_other01');
  assert.match(JSON.stringify(ticket), /Current title/);
  assert.match(JSON.stringify(ticket), /Review/);
});
test('push uses a 50 ms debounce and changes polling only while live', () => {
  const streams = [], intervals = [], timeouts = new Map();
  let refreshed = 0, nextTimer = 0;
  const ctx = {
    main:{replaceChildren(node) { assert.equal(node, 'loading'); }}, skeletonFor:() => 'loading', hashKind:() => 'home', startNav() {}, paintUpdated() {}, location:{hash:''}, document:{querySelector:() => null, getElementById:() => null, addEventListener() {}, visibilityState:'visible'}, navigator:{},
    snapshot:false, window:{addEventListener() {}, get EventSource() { return ctx.EventSource; }}, refresh:() => { refreshed++; },
    setInterval:(_, ms) => { intervals.push(ms); return intervals.length; }, clearInterval() {},
    setTimeout:(fn, ms) => { assert.equal(ms, 50); timeouts.set(++nextTimer, fn); return nextTimer; }, clearTimeout:id => timeouts.delete(id),
    EventSource:class { constructor(url) { assert.equal(url, '/api/events'); streams.push(this); } addEventListener(event, fn) { assert.equal(event, 'rev'); this.rev = fn; } },
  };
  vm.createContext(ctx);
  vm.runInContext(initSource, ctx);
  assert.equal(refreshed, 1);
  streams[0].onopen(); assert.equal(intervals.at(-1), 20000);
  streams[0].rev(); streams[0].rev(); assert.equal(timeouts.size, 1);
  [...timeouts.values()][0](); assert.equal(refreshed, 2);
  streams[0].onerror(); assert.equal(intervals.at(-1), 3000);
  ctx.snapshot = true; ctx.accept = () => {}; ctx.window.ORCH_SNAPSHOT = {};
  vm.runInContext(initSource, ctx);
  assert.equal(streams.length, 1);
});

// ORCH-1670: a sign-in link is spent while the page loads (no stop, no reload): nothing asks for data or opens the
// event stream before the sign-in is done.
test('the data and the event stream start only after a sign-in link is spent', async () => {
  let refreshed = 0, streams = 0, signedIn;
  const ctx = {
    main:{replaceChildren() {}}, skeletonFor:() => 'loading', hashKind:() => 'home', startNav() {}, paintUpdated() {}, location:{hash:''}, document:{querySelector:() => null, getElementById:() => null, addEventListener() {}, visibilityState:'visible'}, navigator:{},
    snapshot:false, refresh:() => { refreshed++; }, setInterval:() => 1, clearInterval() {}, setTimeout:() => 1, clearTimeout() {},
    EventSource:class { constructor() { streams++; } addEventListener() {} },
  };
  ctx.window = {addEventListener() {}, get EventSource() { return ctx.EventSource; }, orchSignIn: new Promise(r => { signedIn = r; })};
  vm.createContext(ctx);
  vm.runInContext(initSource, ctx);
  await new Promise(r => setTimeout(r, 5));
  assert.equal(refreshed, 0);
  assert.equal(streams, 0);
  signedIn();
  await new Promise(r => setTimeout(r, 5));
  assert.equal(refreshed, 1);
  assert.equal(streams, 1);
});

const ticketsSource = read('pages/tickets.js');
const homeSource = read('pages/home.js');
test('ticket search matches title, key, owner and note; Mine excludes agents', () => {
  const ctx = vm.createContext({});
  vm.runInContext(ticketsSource.slice(ticketsSource.indexOf('function filterTickets'), ticketsSource.indexOf('function filteredTickets')), ctx);
  const items = [{id:'a', title:'Launch', owner:'agent:claude'}, {id:'b', key:'PIL-2', owner:'human:me', note:'Invoice'}, {id:'c', owner:''}, {id:'d', owner:'Sam'}];
  for (const [query, mine, ids] of [[' LAUNCH ', false, ['a']], ['pil-2', true, ['b']], ['invoice', false, ['b']], ['SAM', true, ['d']], ['', true, ['b','c','d']], ['missing', false, []]]) {
    assert.deepEqual(Array.from(ctx.filterTickets(items, query, mine), t => t.id), ids);
  }
  ctx.window = {DashHelpers:{}};
  const linked = ctx.ticketParents([{id:'p', children:['a','b']}, {id:'a'}, {id:'b', parent:'other'}]);
  assert.equal(linked[1].parent, undefined); assert.equal(linked[2].parent, 'other');
});

// ORCH-5782: people remember what came out, not the title. The same words as search_text in orch/ticketsearch.py.
test('ticket search finds the words of a result, an outcome, a task and its proof', () => {
  const ctx = vm.createContext({});
  vm.runInContext(ticketsSource.slice(ticketsSource.indexOf('function filterTickets'), ticketsSource.indexOf('function filteredTickets')), ctx);
  const items = [{id:'a', title:'October sales', summary:'Sales up 8%, two new customers.', outcome:{changed:'The chart shows margins'}},
    {id:'b', title:'Trip', description:'By train', checklist:[null, {text:'Call them', evidence:[null, {type:'note', ref:'Linde agreed'}, {type:'command', ref:'pytest -q', text:'42 passed'}, {type:'file', ref:'x', title:'Offer', summary:'Moved to Friday'}]}]},
    {id:'c', title:'Bare', checklist:null, outcome:null}];
  for (const [query, ids] of [['Two New customers', ['a']], ['margins', ['a']], ['linde', ['b']], ['42 passed', ['b']], ['offer', ['b']], ['friday', ['b']], ['call them', ['b']], ['train', ['b']], ['pytest -q', []], ['42', ['b']], ['4', []], ['8', ['a']]]) {
    assert.deepEqual(Array.from(ctx.filterTickets(items, query, false), t => t.id), ids, query);
  }
});

// ORCH-58: typing the number (58, ORCH-58, #58) finds that ticket and only that one; 58 is not ORCH-158.
test('ticket search finds a ticket by its number', () => {
  const ctx = vm.createContext({});
  vm.runInContext(ticketsSource.slice(ticketsSource.indexOf('function filterTickets'), ticketsSource.indexOf('function filteredTickets')), ctx);
  const items = [{id:'a', key:'ORCH-58', title:'Numbers on rows'}, {id:'b', key:'ORCH-158', title:'Other'}, {id:'c', key:'ORCH-5', title:'Five'}, {id:'d', key:'ORCH-7', title:'Port 58 is busy'}];
  for (const [query, ids] of [['58', ['a', 'd']], ['ORCH-58', ['a']], ['orch-58', ['a']], ['#58', ['a']], ['058', ['a']], ['5', ['c', 'd']], ['orch-5', ['a', 'c']], ['numbers', ['a']]]) {
    assert.deepEqual(Array.from(ctx.filterTickets(items, query, false), t => t.id), ids, query);
  }
});

// A small DOM double exercises the page controls without a browser dependency.
function pageContext(snapshot = false) {
  class Element {
    constructor(tag, attrs = {}, ...children) { this.tag = tag; this.attrs = attrs; this.dataset = {}; this.children = children.flat(Infinity).filter(x => x != null); this.disabled = false; this.classList = {add(){}}; }
    addEventListener(type, fn) { if (type === 'click') this.click = fn; }
    querySelectorAll(tag) { return this.children.flatMap(c => c instanceof Element ? [...(c.tag === tag ? [c] : []), ...c.querySelectorAll(tag)] : []); }
    replaceChildren(...children) { this.children = children; }
  }
  const connection = {hidden:true, dataset:{}}, toasts = [], calls = [];
  const t = {id:'t_one', title:'Launch', questions:[{id:'q1', text:'Which greeting?'}]};
  const ctx = {snapshot, state:{runs:{}}, locks:new Set(), document:{getElementById:() => connection},
    h:(...args) => new Element(...args), button:(label, cls, click) => Object.assign(new Element('button', {}, label), {click}),
    array:v => Array.isArray(v) ? v : [], clean:x => x, href:id => '#ticket/' + id, ticketOf:() => t, ticketTitle:() => new Element('h3'), parentLine:() => null,
    setTimeout, clearTimeout, window:{DashHelpers:{needAction:() => ({label:'Answer'}), plainWhy:text => text, ticketKey:t => (t && t.key) || ''}, orch:{toast:text => toasts.push(text)}}, render:() => calls.push('render'), refresh:() => calls.push('refresh')};
  vm.createContext(ctx);
  vm.runInContext(homeSource.slice(homeSource.indexOf('function changeUnavailable'), homeSource.indexOf('const finishedAt')), ctx);
  vm.runInContext(homeSource.slice(homeSource.indexOf('const HELD_WORDS'), homeSource.indexOf('// Chat (former General)')), ctx);
  return {ctx, connection, toasts, calls};
}
test('connection notice keeps the saved view and offers Try again', () => {
  const {ctx, connection, calls} = pageContext();
  connection.replaceChildren = (...children) => { connection.children = children; };
  ctx.connectionNotice(connection, false);
  assert.equal(connection.hidden, false); assert.match(connection.children[0].children[1].children[0], /Reconnect to load your workspace/);
  connection.children[1].click(); assert.deepEqual(calls, ['refresh']);
  ctx.connectionNotice(connection, true); assert.match(connection.children[0].children[1].children[0], /Showing the last saved view/);
  assert.equal(connection.children[0].children[0].children[0], 'Can’t reach the workspace');
});
test('a server error and a slow answer have their own words; only a failure holds changes', async () => {
  const {ctx, connection, toasts} = pageContext();
  connection.replaceChildren = (...c) => { connection.children = c; };
  ctx.connectionNotice(connection, true, 'error');
  assert.equal(connection.children[0].children[0].children[0], 'orch had a problem');
  assert.equal(connection.children[1].children[0], 'Try again');
  assert.equal(ctx.changeUnavailable(), true);
  assert.match(toasts.at(-1), /orch had a problem/);
  // ORCH-3772: late is a calm word in the top bar; the banner over the page stays hidden, so nothing moves
  const slow = {hidden:true, dataset:{}, replaceChildren(...c) { this.children = c; }};
  ctx.document.getElementById = id => id === 'slow-note' ? slow : id === 'slow-note-phone' ? null : connection;
  connection.hidden = true;
  ctx.connectionNotice(connection, true, 'slow');
  assert.equal(connection.hidden, true, 'no banner that pushes the page down');
  assert.equal(slow.hidden, false);
  assert.equal(slow.children[0].children[1].children[0], 'Workspace is slow');
  assert.match(slow.children[1].children[0], /taking longer than usual/, 'the longer words for a screen reader');
  assert.equal(ctx.changeUnavailable(), false);
  const before = slow.children;
  ctx.connectionNotice(connection, true, 'slow');
  assert.equal(slow.children, before, 'the same note again is not drawn again');
  ctx.slowNote('state', null);
  assert.equal(slow.hidden, true);
});
test('an add-on page keeps its own slow word, shown only on its page; the workspace word comes first', () => {
  const {ctx} = pageContext();
  const slow = {hidden:true, dataset:{}, replaceChildren(...c) { this.children = c; }};
  const phone = {hidden:true, dataset:{}, replaceChildren(...c) { this.children = c; }};
  ctx.document.getElementById = id => id === 'slow-note-phone' ? phone : slow;
  ctx.location = {hash:'#addon/insights'};
  let again = 0;
  ctx.slowNote('page:#addon/insights', {word:'Insights is slow', title:'What you see is from 10:42.', again:() => again++});
  assert.equal(slow.hidden, false);
  const btn = slow.children[0];
  assert.equal(btn.tag, 'button');
  assert.equal(btn.children[1].children[0], 'Insights is slow');
  assert.equal(phone.hidden, false, 'the phone shows it too, as a pill in the corner');
  btn.click(); assert.equal(again, 1, 'a click tries again');
  ctx.location.hash = '#tickets'; ctx.paintSlowNote();
  assert.equal(slow.hidden, true, 'another page: no word');
  ctx.location.hash = '#addon/insights'; ctx.slowNote('state', {word:'Workspace is slow', title:'t'});
  assert.equal(slow.children[0].children[1].children[0], 'Workspace is slow');
  ctx.slowNote('state', null);
  assert.equal(slow.children[0].children[1].children[0], 'Insights is slow');
});
test('the page says which part still loads, and since when an old copy is (ORCH-6428)', () => {
  const {ctx} = pageContext();
  const at = '2026-12-27T21:14:00Z';
  assert.equal(ctx.lateNote([]), null);
  assert.equal(ctx.lateNote(undefined), null, 'an older copy says nothing');
  const one = ctx.lateNote([{part:'settings', words:'Settings', since:at}]);
  assert.equal(one.word, 'Still loading: Settings');
  assert.match(one.title, /What you see there is from .+\. The rest of the page is up to date\./);
  assert.equal(ctx.lateNote([{part:'logins', words:'Logins', since:null}, {part:'signins', words:'Logins', since:null}, {part:'runs', words:'Helpers at work', since:null}]).word,
    'Still loading: Logins and 1 more');
  const whole = ctx.lateNote([{part:'all', words:'', since:at}]);
  assert.equal(whole.word, 'Loading new changes');
  assert.match(whole.title, /^The page is from \S/);
});
test('while offline the Start and Try again buttons are off and come back with the connection', () => {
  const {ctx, connection} = pageContext();
  connection.replaceChildren = (...c) => { connection.children = c; };
  const mk = (txt, cls = 'btn outline sm') => ({textContent:txt, disabled:false, dataset:{}, matches:sel => sel.includes('.btn.primary') && cls.includes('primary'), removeAttribute(){}});
  const start = mk('Start'), retry = mk('Try again'), other = mk('Open');
  const content = {querySelectorAll:() => [start, retry, other]};
  ctx.document.getElementById = id => id === 'content' ? content : connection;
  ctx.connectionNotice(connection, true);
  assert.deepEqual([start.disabled, retry.disabled, other.disabled], [true, true, false]);
  connection.hidden = true; ctx.holdChanges();
  assert.deepEqual([start.disabled, retry.disabled], [false, false]);
});

test('act keeps small requests alive and omits keepalive for large bodies', async () => {
  const requests = [];
  const ctx = context(async (url, options) => {
    requests.push(options);
    return {status:200, json:async () => ({tickets:[]})};
  });
  for (const size of [100, 59999, 60000]) {
    const overhead = JSON.stringify({op:'ticket.new', args:{long_text:''}}).length;
    await ctx.act('ticket.new', {long_text:'a'.repeat(size - overhead)});
  }
  assert.equal(requests[0].keepalive, true);
  assert.equal(requests[1].body.length, 59999);
  assert.equal(requests[1].keepalive, true);
  assert.equal(requests[2].body.length, 60000);
  assert.equal(Object.hasOwn(requests[2], 'keepalive'), false);
});
// fb1: a status change shows at once (card moves, notice with Undo), a failed save puts the card back.
const moveSource = source.slice(source.indexOf('const movePending'), source.indexOf('function list()'));
function moveContext(actRetry) {
  const toasts = [];
  const ctx = {snapshot:false, locks:new Set(), state:{tickets:[{id:'t1', status:'review', revision:3}]}, renders:0, toasts, actRetry,
    STATUS_CHOICES:[['active', 'Working'], ['done', 'Done']], matchMedia:() => ({matches:true}), setTimeout,
    changeUnavailable:() => false, changeError:r => r.text, render:() => { ctx.renders++; },
    h:(tag, attrs) => { const n = {tag, attrs, listeners:{}, addEventListener(t, f) { n.listeners[t] = f; }, remove() { n.removed = true; }}; return n; },
    document:{querySelectorAll:() => []}};
  ctx.ticketOf = id => ctx.state.tickets.find(t => t.id === id);
  ctx.window = {orch:{toast:(text, kind) => { const item = {text, kind, remove() { item.removed = true; }, querySelector:() => null,
    // the master toast (UI.toast): its Dismiss button carries the word, no aria-label (ORCH-2149: Undo was looked up by the label and never shown)
    querySelectorAll:() => [{textContent:'Dismiss', getAttribute:() => null, before(n) { item.undo = n; }}]}; toasts.push(item); return item; }}};
  vm.createContext(ctx); vm.runInContext(moveSource, ctx); return ctx;
}
test('status change is optimistic with an Undo notice, before the server answers', async () => {
  let resolve;
  const ctx = moveContext(() => new Promise(r => { resolve = r; }));
  const run = ctx.moveTicket('t1', 'done');
  assert.equal(ctx.state.tickets[0].status, 'done');
  assert.equal(ctx.toasts[0].text, 'Moved to Done');
  assert.ok(ctx.toasts[0].undo);
  resolve({ok:true});
  await run;
  assert.equal(ctx.state.tickets[0].status, 'done');
  assert.equal(ctx.locks.size, 0);
});
test('a failed status save restores the card and says so', async () => {
  const ctx = moveContext(async () => ({ok:false, status:500, text:'Could not save'}));
  await ctx.moveTicket('t1', 'done');
  assert.equal(ctx.state.tickets[0].status, 'review');
  assert.equal(ctx.toasts.at(-1).kind, 'error');
  assert.equal(ctx.toasts[0].removed, true);
});
// ORCH-5893: Done by hand before the merge asks once, for one ticket and for many
test('Done before the pull request is merged asks once: Mark Done anyway or nothing changes', async () => {
  const ctx = moveContext(async () => ({ok:true})), asked = [];
  ctx.clean = x => String(x);
  let click = false;
  ctx.button = (label, cls, fn) => ({label, fn});
  ctx.dialog = title => { let closed; const d = {addEventListener:(_, f) => { closed = f; }, append:(...k) => { asked.push([title, JSON.stringify(k)]); }, showModal:() => { if (click) go.fn(); closed(); }};
    let go; return {d, actions:{append:b => { go = b; }}}; };
  ctx.window.orch.close = () => {};
  ctx.h = (tag, attrs, ...kids) => ({tag, attrs, kids, addEventListener() {}, remove() {}});
  ctx.ticketsWord = n => n + ' tickets';
  Object.assign(ctx.state.tickets[0], {key:'PIL-1', unmerged:{count:1, text:'pull request #12 is not merged yet'}});
  await ctx.moveTicket('t1', 'done');
  assert.equal(ctx.state.tickets[0].status, 'review', 'Cancel leaves it');
  assert.equal(asked[0][0], 'Mark Done before the merge?');
  assert.match(asked[0][1], /Pull request #12 is not merged yet\. Nobody looks after the merge once the ticket is Done\./);
  click = true;
  await ctx.moveTicket('t1', 'done');
  assert.equal(ctx.state.tickets[0].status, 'done'); assert.equal(asked.length, 2);
  const u = {count:1, text:'pull request #12 is not merged yet'};
  assert.match(ctx.unmergedWords([{id:'a', key:'A-1', status:'review', unmerged:u}, {id:'b', key:'A-2', status:'review'}]), /^1 ticket has a pull request that is not merged yet: A-1\. /);
  assert.match(ctx.unmergedWords([1, 2, 3, 4].map(n => ({id:'t' + n, key:'A-' + n, status:'review', unmerged:u}))), /^4 tickets have a pull request that is not merged yet: A-1, A-2, A-3 and 1 more\. /);
  assert.equal(ctx.unmergedWords([{id:'b', status:'review'}]), '');
});
test('Undo moves the ticket back', async () => {
  const ctx = moveContext(async () => ({ok:true}));
  await ctx.moveTicket('t1', 'done');
  await ctx.toasts[0].undo.listeners.click();
  await new Promise(r => setTimeout(r, 10));
  assert.equal(ctx.state.tickets[0].status, 'review');
});
// ORCH-248 (owner 17 Nov): a move to Working by hand offers Start instead of a silent fall back to To do.
test('a move to Working offers Start helper, a move to Done does not', async () => {
  const acts = [];
  const ctx = moveContext(async () => ({ok:true}));
  ctx.act = async (op, args) => { acts.push([op, args]); return {ok:true}; };
  // ORCH-475: the offer is the one Start button (kit), built in the notice for that ticket
  const built = [];
  ctx.startButtonIn = (host, t, o) => { built.push([host.attrs['data-action'], t.id, o.style]); return {}; };
  await ctx.moveTicket('t1', 'active');
  const offer = ctx.toasts.find(t => t.text === 'No helper is working on it yet.');
  assert.ok(offer, 'the offer is shown');
  assert.equal(offer.undo.attrs['data-action'], 'offer-start');
  assert.deepEqual(built, [['offer-start', 't1', 'ghost']]);
  const done = moveContext(async () => ({ok:true}));
  await done.moveTicket('t1', 'done');
  assert.equal(done.toasts.some(t => /No helper/.test(t.text)), false);
});
// ORCH-152: a move to Waiting or Superseded writes its detail with the status; Undo puts the old wait back.
test('a lane move sends the wait date or the replacing ticket, and Undo restores the wait', async () => {
  const sent = [];
  const ctx = moveContext(async (op, body) => { sent.push(JSON.parse(JSON.stringify(body()))); return {ok:true}; });
  ctx.window.DashHelpers = require('../src/orch_dashboard/web/helpers.js');
  const until = '2030-01-07T08:00:00Z';
  ctx.state.tickets = [{id:'t1', status:'open', revision:3}, {id:'t2', status:'waiting', waiting_on:{kind:'time', until}, revision:5}];
  await ctx.moveTicket('t1', 'waiting', false, {data:{waiting_on:{kind:'time', until}}});
  assert.deepEqual(sent[0].data, {status:'waiting', waiting_on:{kind:'time', until}});
  assert.equal(ctx.toasts[0].text, 'Moved to Waiting');
  await ctx.moveTicket('t1', 'dropped', false, {data:{superseded_by:'t2'}});
  assert.deepEqual(sent[1].data, {status:'dropped', superseded_by:'t2'});
  assert.equal(ctx.state.tickets[0].superseded_by, 't2');
  assert.equal(ctx.toasts[1].text, 'Moved to Superseded');
  await ctx.moveTicket('t2', 'ready');
  assert.equal(ctx.state.tickets[1].waiting_on, null);
  await ctx.toasts[2].undo.listeners.click();
  await new Promise(r => setTimeout(r, 10));
  assert.deepEqual(sent.at(-1).data, {status:'waiting', waiting_on:{kind:'time', until}});
  assert.deepEqual(JSON.parse(JSON.stringify(ctx.state.tickets[1].waiting_on)), {kind:'time', until});
});
// ORCH-5706: the page may patch only a time, an outside wait or a question; every other wait is set with ticket.wait.
test('Undo of a move sets every wait of the ticket again, in order, and says which ticket it could not put back', async () => {
  const plain = x => JSON.parse(JSON.stringify(x)), PR = 'https://github.com/o/r/pull/7';
  const TIME = {kind:'time', until:'2030-01-07T08:00:00Z'}, A = {kind:'ticket', ref:'t_aaaaaa', on:'review', at:'2026-12-24T08:00:00Z'};
  const undo = async (waiting_on, waits, answer = () => ({ok:true})) => {
    const sent = [];
    const ctx = moveContext(async (op, body) => { sent.push([op, plain(body())]); return answer(op, sent.length); });
    ctx.state.tickets = [{id:'t1', key:'ORCH-7', status:'waiting', revision:3, waiting_on, ...(waits ? {waits} : {})}];
    await ctx.moveTicket('t1', 'open');
    await ctx.toasts[0].undo.listeners.click();
    await new Promise(r => setTimeout(r, 10));
    return {sent:sent.slice(1), ctx};
  };
  let r = await undo(A);
  assert.deepEqual(r.sent, [['ticket.wait', {ticket:'t1', on:'t_aaaaaa', event:'review'}]]);
  assert.equal(r.ctx.state.tickets[0].status, 'waiting');
  r = await undo({...A, workspace:'ws_abcdef0123'});
  assert.deepEqual(r.sent, [['ticket.wait', {ticket:'t1', on:'t_aaaaaa', event:'review', workspace:'ws_abcdef0123'}]]);
  r = await undo({kind:'pr', ref:PR});
  assert.deepEqual(r.sent, [['ticket.wait', {ticket:'t1', kind:'pr', on:PR}]]);
  // several: the time first (a patch), the others added to it
  r = await undo(TIME, [A, {kind:'pr', ref:PR}, {kind:'external', ref:'the shop calls'}, TIME]);
  assert.deepEqual(r.sent.map(([op, a]) => [op, a.data || a]), [['ticket.patch', {status:'waiting', waiting_on:TIME}],
    ['ticket.wait', {ticket:'t1', on:'t_aaaaaa', event:'review', also:true}], ['ticket.wait', {ticket:'t1', kind:'pr', on:PR, also:true}],
    ['ticket.wait', {ticket:'t1', kind:'external', on:'the shop calls', also:true}]]);
  // its own question last: the other waits stay beside it
  r = await undo({kind:'question', ref:'q1'}, [A]);
  assert.deepEqual(r.sent.map(([op, a]) => [op, a.data?.waiting_on?.ref || a.on]), [['ticket.wait', 't_aaaaaa'], ['ticket.patch', 'q1']]);
  // refused (the other ticket is Done meanwhile): back in Backlog, and the notice names the ticket
  r = await undo(A, null, (op) => op === 'ticket.wait' ? {ok:false, text:'ORCH-1 is in Review already.'} : {ok:true});
  assert.equal(r.ctx.state.tickets[0].status, 'open');
  assert.deepEqual([r.ctx.toasts.at(-1).kind, r.ctx.toasts.at(-1).text], ['error', 'ORCH-7 could not be put back as it was. ORCH-1 is in Review already.']);
  // a wait no page can set (a start orch holds): said, nothing sent
  r = await undo({kind:'external', ref:'the helper did not start', start:true});
  assert.deepEqual(r.sent, []);
  assert.match(r.ctx.toasts.at(-1).text, /^ORCH-7 could not be put back as it was\. What it waited for cannot be set again from here\./);
});
// ORCH-235: Done on an epic whose sub-tickets are still open asks once ("Mark Done anyway" or Cancel); with all
// sub-tickets finished it moves at once.
function kidsContext(kidStatus) {
  const sent = [], dialogs = [];
  const ctx = moveContext(async (op, body) => { sent.push(JSON.parse(JSON.stringify(body()))); return {ok:true}; });
  ctx.window.DashHelpers = require('../src/orch_dashboard/web/helpers.js');
  ctx.state.tickets = [{id:'t1', status:'active', revision:3, title:'Spring catalogue', epic:true},
    {id:'t2', key:'DM-2', status:kidStatus, parent:'t1', title:'Photos'}, {id:'t3', key:'DM-3', status:'done', parent:'t1', title:'Texts'}];
  ctx.tickets = () => ctx.state.tickets;
  ctx.activeTicket = t => !['done', 'dropped'].includes(t.status);
  ctx.clean = v => String(v ?? '');
  ctx.button = (label, cls, click) => ({label, click});
  ctx.h = (tag, attrs, ...children) => ({tag, attrs, children:children.flat(Infinity), listeners:{}, addEventListener(t, f) { this.listeners[t] = f; }, remove() {}});
  ctx.window.orch.close = d => d.listeners.close();
  ctx.dialog = title => {
    const d = {title, listeners:{}, parts:[], addEventListener(t, f) { d.listeners[t] = f; }, append(...p) { d.parts.push(...p); }, showModal() { d.open = true; }};
    const actions = {buttons:[], append(b) { actions.buttons.push(b); }};
    dialogs.push({d, actions}); return {d, actions};
  };
  return {ctx, sent, dialogs};
}
test('Done on an epic with an open sub-ticket asks first; Cancel keeps it, Mark Done anyway moves it', async () => {
  let {ctx, sent, dialogs} = kidsContext('ready');
  let run = ctx.moveTicket('t1', 'done');
  assert.equal(dialogs.length, 1);
  assert.match(dialogs[0].d.title, /open sub-tickets/);
  assert.match(JSON.stringify(dialogs[0].d.parts), /1 sub-ticket is not done yet: DM-2/);
  assert.equal(ctx.state.tickets[0].status, 'active', 'nothing moves before the answer');
  ctx.window.orch.close(dialogs[0].d);  // Cancel
  await run;
  assert.equal(sent.length, 0); assert.equal(ctx.state.tickets[0].status, 'active');
  ({ctx, sent, dialogs} = kidsContext('ready'));
  run = ctx.moveTicket('t1', 'done');
  dialogs[0].actions.buttons.find(b => b.label === 'Mark Done anyway').click();
  await run;
  assert.equal(sent.length, 1); assert.equal(sent[0].data.status, 'done');
});
test('Done on an epic whose sub-tickets are all finished moves at once', async () => {
  const {ctx, sent, dialogs} = kidsContext('dropped');
  await ctx.moveTicket('t1', 'done');
  assert.equal(dialogs.length, 0); assert.equal(sent[0].data.status, 'done');
});
