'use strict';
// Pulse (ORCH-4232): the page's own logic on stream lines (orch.feed/1): which line is a step, a file or a small
// update; a helper's steps and files fold into one line each; the state line under a trace; the since-you-left
// sentence; Pause keeps new lines aside until Go on. The page itself runs in clickthrough/features/g-pulse.cjs.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');

function load(extra = {}) {
  const c = {array:v => Array.isArray(v) ? v : [], snapshot:false, state:{workspace:'Demo'}, route:() => ({kind:'home'}), render(){},
    ticketOf:() => null, localStorage:{getItem:() => null, setItem(){}}, setTimeout, clearTimeout, setInterval, clearInterval, Date, ...extra};
  vm.createContext(c);
  // const and arrow functions of a classic script are not properties of its context: hand them out
  vm.runInContext(fs.readFileSync(path.join(WEB, 'pages/pulse.js'), 'utf8') + '\n;globalThis.__pulse = {pulseUi, pulseGroup, pulsePlain, pulseWho, pulseOrder, pulsePill};', c);
  return Object.assign(c, c.__pulse);
}
const plain = v => JSON.parse(JSON.stringify(v));  // arrays of the page's context, compared as plain data
const NOW = Date.parse('2026-12-16T14:00:00Z');
const at = m => new Date(NOW - m * 60000).toISOString();
let n = 0;
const ev = (m, kind, text, more = {}) => ({id:'e' + (++n), at:at(m), t:NOW - m * 60000, kind, text, ticket:{id:'t_a', key:'DM-1', title:'Newsletter logo', state:'active'},
  who:{kind:'helper', name:'Claude'}, data:{}, needs_you:false, ...more});

test('a helper step is a spike, a helper file a dot, a task added a small update; the rest are lines', () => {
  const c = load();
  assert.equal(c.pulseCls(ev(1, 'step', 'Claude read brief.md')), 'step');
  assert.equal(c.pulseCls(ev(1, 'file', 'Claude edited logo.svg')), 'file');
  assert.equal(c.pulseCls(ev(1, 'file', 'Anna added the file plan.pdf', {who:{kind:'person', name:'Anna'}})), null, 'a file a person added is a line');
  assert.equal(c.pulseCls(ev(1, 'task', 'Claude added a task: Print', {data:{how:'added'}})), 'upkeep');
  assert.equal(c.pulseCls(ev(1, 'state', 'Claude moved it to Review', {data:{to:'review'}})), null);
  assert.equal(c.pulseGroup(ev(1, 'pull_request', 'x')), 'prs');
  assert.equal(c.pulseGroup(ev(1, 'question', 'x')), 'questions');
});

test('steps of one helper on one ticket fold into one line until 5 min of quiet or a line that matters', () => {
  const c = load();
  const list = [ev(30, 'step', 'Claude read brief.md'), ev(29, 'step', 'Claude ran a command'), ev(28, 'step', 'Claude edited logo.svg'),
    ev(20, 'step', 'Claude read brief.md'),  // 8 min later: a new run
    ev(19, 'state', 'Anna moved it to Review', {who:{kind:'person', name:'Anna'}, data:{to:'review'}}),
    ev(18, 'step', 'Claude ran a command')];  // after a person's line: a new run
  const out = c.pulseFold(list);
  assert.deepEqual(plain(out.map(x => x.fold ? x.cls + ':' + x.events.length : x.kind)), ['step:3', 'step', 'state', 'step']);
  assert.equal(c.pulsePlain(out[0]), 'Claude worked through 3 steps, now: edited logo.svg');
  assert.equal(c.pulsePlain(out[2]), 'Anna moved it to Review');
  const files = c.pulseFold([ev(5, 'file', 'Claude edited a.svg', {data:{name:'a.svg'}}), ev(4, 'file', 'Claude edited b.svg', {data:{name:'b.svg'}})]);
  assert.equal(c.pulsePlain(files[0]), 'Claude wrote 2 files, last b.svg');
  assert.equal(c.pulsePlain(ev(3, 'file', 'Claude edited c.svg', {data:{name:'c.svg'}})), 'Claude wrote c.svg', 'one file says wrote, not the step\'s words twice');
});

test('lines of the same ticket by the same person in a row are one row with "+N before"', () => {
  const c = load();
  const p = {who:{kind:'person', name:'Anna'}};
  const out = c.pulseFold([ev(10, 'task', 'Anna finished a task: Draft', {...p, data:{how:'done'}}), ev(9, 'state', 'Anna moved it to Review', {...p, data:{to:'review'}})]);
  assert.equal(out.length, 1);
  assert.equal(c.pulsePlain(out[0]), 'Anna moved it to Review (+1 before)');
});

test('the thin line under a trace follows the ticket: working, needs you, back, quiet after 5 min', () => {
  const c = load({Date:{...Date, now:() => NOW, parse:Date.parse}});
  const segs = c.pulseStates([ev(40, 'step', 'Claude read a'), ev(39, 'step', 'Claude read b'),
    ev(30, 'question', 'Claude asked: Which?', {needs_you:true, data:{asked:true, q:'q1', open:true}}),
    ev(20, 'question', 'Anna answered: A', {who:{kind:'person', name:'Anna'}, data:{asked:false, q:'q1'}}),
    ev(10, 'state', 'Claude moved it to Review', {data:{to:'review'}})]).t_a.segs;
  assert.deepEqual(plain(segs.map(s => s[1])), ['working', 'quiet', 'you', 'quiet', 'review']);
  assert.equal(segs[1][0], NOW - 34 * 60000, 'quiet 5 min after the last step');
});

test('the since-you-left line: what needs you first, then Review and Done, then the helpers\' work', () => {
  const c = load();
  const list = [ev(50, 'step', 'Claude read a'), ev(49, 'file', 'Claude edited a', {data:{name:'a'}}),
    ev(30, 'state', 'Claude moved it to Review', {data:{to:'review'}}),
    ev(20, 'state', 'Anna moved it to Done', {ticket:{id:'t_b', key:'DM-2', title:'B'}, who:{kind:'person', name:'Anna'}, data:{to:'done'}})];
  c.pulseUi.seen = NOW - 120 * 60000;
  const s = c.pulseSince(list, NOW - 120 * 60000, {questions:1, results:0}, NOW);
  assert.equal(s.text, 'Since you left 2 h ago: 1 question waits for you, DM-1 moved to Review, DM-2 to Done.'.replace(', DM-2', ' and DM-2'));
  assert.equal(s.tone, 'needs');
  const q = c.pulseSince(list, NOW - 120 * 60000, {questions:0, results:0}, NOW);
  assert.equal(q.text, 'Since you left 2 h ago: DM-1 moved to Review, DM-2 to Done and helpers did 1 step and wrote 1 file on 1 ticket.');
  assert.equal(c.pulseSince([], NOW - 10 * 60000, {}, NOW).text, 'Since you left 10 min ago: nothing happened.');
  c.pulseUi.seen = 0;
  assert.match(c.pulseSince([], NOW - 60 * 60000, {}, NOW).text, /^In the last hour: nothing happened\.$/);
});

test('Pause keeps new lines aside, Go on draws them; a line comes once', () => {
  const c = load();
  const a = {id:'x1', at:new Date().toISOString(), kind:'step', text:'Claude read a', who:{kind:'helper', name:'Claude'}, ticket:{id:'t_a'}, data:{}};
  c.pulseTake(a);
  c.pulseTake(a);
  assert.equal(c.pulseUi.list.length, 1, 'the same line twice is one line');
  c.pulseUi.paused = true;
  c.pulseTake({...a, id:'x2'});
  assert.equal(c.pulseUi.list.length, 1);
  assert.equal(c.pulseUi.pending.length, 1);
  c.pulseUi.paused = false;
  for (const e of c.pulseUi.pending) c.pulseTake(e);
  assert.equal(c.pulseUi.list.length, 2);
});

test('a stream the server closed for good is not opened again on every draw; Try again does', () => {
  let made = 0;
  function EventSource() { made++; this.readyState = 0; this.addEventListener = () => {}; this.close = () => {}; }
  const c = load({EventSource});
  c.pulseConnect();
  assert.equal(made, 1);
  const src = c.pulseUi.src;
  src.readyState = 2; src.onerror();
  assert.equal(c.pulseUi.state, 'offline');
  c.pulseConnect(); c.pulseConnect();
  assert.equal(made, 1, 'no new stream after a hard failure until Try again');
  c.pulseUi.failed = false;
  c.pulseConnect();
  assert.equal(made, 2);
});

test('many tickets that only wait for an answer never push the ticket a helper works on out of the traces', () => {
  const c = load();
  const waiting = Array.from({length:10}, (_, i) => ({id:'t_w' + i, state:'needs', lastReal:NOW - i * 60000}));
  const work = {id:'t_a', state:'working', lastReal:NOW - 30 * 60000};
  const asks = {id:'t_q', state:'needs', lastReal:NOW - 50 * 60000};
  const win = [ev(30, 'step', 'Read'), ev(29, 'file', 'wrote logo.svg', {data:{name:'logo.svg', how:'written'}}),
    ev(50, 'step', 'Bash', {ticket:{id:'t_q', key:'DM-2', title:'Sign-in page', state:'waiting'}})];
  const order = plain(c.pulseOrder([...waiting, work, asks], win).map(t => t.id));
  assert.deepEqual(order.slice(0, 2), ['t_q', 't_a'], 'tickets with steps come first, the one that also needs you on top');
  assert.deepEqual(order.slice(2, 4), ['t_w0', 't_w1'], 'then the ones that only wait, the newest first');
});

test('a tap where marks lie over each other means the nearest one; a key press the one with the focus (ORCH-5731)', () => {
  const c = load();
  const marks = [100, 112, 160].map((mid, i) => ({id:'m' + i, getBoundingClientRect:() => ({left:mid - 22, width:44})}));
  for (const m of marks) { m.parentElement = {querySelectorAll:() => marks}; m.closest = () => m; }
  const tap = (on, x, detail = 1) => c.pulseMarkAt({target:marks[on], clientX:x, detail}).id;
  assert.equal(tap(1, 101), 'm0', 'drawn under its neighbour, but nearer');
  assert.equal(tap(1, 113), 'm1');
  assert.equal(tap(2, 150), 'm2');
  assert.equal(tap(1, 0, 0), 'm1', 'Enter on a mark has no place on the screen');
  assert.equal(c.pulseMarkAt({target:{closest:() => null}, clientX:5, detail:1}), null, 'beside every mark the row opens or closes');
});

test('Pulse says about a helper what Live says: idle a minute after its last line, working 10 min after it (ORCH-6585)', () => {
  const DashHelpers = require(path.join(WEB, 'helpers.js'));
  const list = ['t_a', 't_b', 't_c'].map(id => ({id, key:id, title:id, status:'active'}));
  const runs = {t_a:{running:true, helper:{state:'idle'}}, t_b:{running:true, helper:{state:'stuck'}}};
  const c = load({state:{runs}, window:{DashHelpers}, tickets:() => list, ticketOf:id => list.find(t => t.id === id), h:(tag, attrs, ...kids) => ({tag, attrs, kids})});
  const lines = [ev(1, 'step', 'Claude read a'), ev(1, 'step', 'Claude read b', {ticket:{id:'t_b'}}), ev(1, 'step', 'Claude read c', {ticket:{id:'t_c'}})];
  const states = () => plain(c.pulseTickets(lines, new Set()).map(t => [t.state, t.word || '']));
  assert.deepEqual(states(), [['idle', 'Idle'], ['idle', 'Blocked'], ['quiet', '']], 'no helper in Live is no helper here');
  assert.equal(c.pulseHelpersWord().text, 'Nobody is working, 1 is idle');
  assert.deepEqual(plain(c.pulsePill('idle', 'Idle')), {tag:'span', attrs:{className:'pill'}, kids:['Idle']});
  runs.t_b = {running:true, helper:{state:'idle'}};
  assert.equal(c.pulseHelpersWord().text, 'Nobody is working, 2 are idle');
  runs.t_a = {running:true, helper:{state:'working'}};
  lines[0] = ev(10, 'step', 'Claude read a');
  assert.deepEqual(states()[0], ['working', 'Working']);
  assert.equal(c.pulseHelpersWord().text, '1 helper working, 1 idle');
  assert.equal(c.pulseTickets(lines, new Set(['t_a']))[0].state, 'needs', 'what waits for the person comes first');
  delete runs.t_a; delete runs.t_b;
  assert.equal(c.pulseHelpersWord().text, 'No helper is working');
});
