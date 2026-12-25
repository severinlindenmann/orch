'use strict';
// ORCH-5518: a start that is not the Start button (the Queue tab's Start / First / "no longer waits, start", Home's
// Remind, a fresh restart) and is refused because another session holds the ticket offers Take over with the Start
// button's words and confirm (ORCH-3412). It showed the server's text with its terminal command, after a second
// "Could not start the helper" notice from the same click.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const helpers = require('../src/orch_dashboard/web/helpers.js');
const S = require('../../../workspace/src/orch_ui/static/start-choice-state.js');

const PAGES = path.join(__dirname, '../src/orch_dashboard/web/pages');
const TID = 't_abcdef';
// the refusal as workspace/src/orch/runs.py refuse_if_held writes it, with the X-Orch-Held facts act() passes on
const HELD = {ok:false, status:409, held:{quiet:false},
  text:'No helper started: another session is working on DM-1 (Claude Code, 2 min ago). Tell that session, or start a helper anyway: orch run start DM-1 --take-over'};
function node(tag, attrs = {}, children = []) {
  return {tag, attrs, children:children.flat(Infinity).filter(c => c != null && c !== false), dataset:{}, listeners:{},
    addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }, querySelectorAll() { return []; }};
}
const all = (n, f) => !n || typeof n !== 'object' ? [] : [...(f(n) ? [n] : []), ...(n.children || []).flatMap(x => all(x, f))];
const click = async n => { for (const fn of n.listeners.click || []) await fn({preventDefault() {}}); };
const tick = () => new Promise(r => setImmediate(r));

// start(args): what the server answers to run.start; refused as held until the start takes the ticket over
function context(start = args => args.take_over ? {ok:true} : HELD) {
  const calls = [], toasts = [], ticket = {id:TID, key:'DM-1', title:'Invoice export', status:'ready'};
  const toast = (text, kind, again) => toasts.push({text, kind, again});
  const c = vm.createContext({
    window:{DashHelpers:helpers, StartChoiceState:S, orch:{toast}}, queueMicrotask,
    localStorage:{getItem:() => null, setItem() {}}, document:{getElementById:() => null, addEventListener() {}},
    h:(tag, attrs, ...children) => node(tag, attrs || {}, children), fragment:(...children) => node('fragment', {}, children),
    button:(t, cls, fn) => { const b = node('button', {className:'btn ' + cls}, [t]); b.listeners.click = [fn]; return b; },
    iconEl:name => node('icon', {name}), array:v => Array.isArray(v) ? v : [], snapshot:false, clean:v => String(v ?? ''),
    capitalise:v => String(v), today:() => '2026-12-24', render() {}, setTimeout:() => 1, clearTimeout() {}, locks:new Set(),
    tickets:() => [ticket], ticketOf:id => id === TID ? ticket : null, href:id => '#ticket/' + id, state:{runs:{}, settings:{}}, addons:() => [],
    route:() => ({kind:'home'}), ticketShelf:'', fetch:async () => ({ok:false, status:503}),
    // the page's act() (app.js): a failed run.start says "Could not start the helper" by itself unless it is quiet
    act:async (op, args, opts = {}) => {
      calls.push(JSON.parse(JSON.stringify([op, args])));
      const r = op === 'run.start' ? start(args) : {ok:true};
      if (op === 'run.start' && !r.ok && !opts.quiet) toast('Could not start the helper on Invoice export.', 'error');
      return r;
    },
  });
  for (const f of ['home.js', 'start.js', 'queue.js']) vm.runInContext(fs.readFileSync(path.join(PAGES, f), 'utf8'), c);
  vm.runInContext('qUi.data = ' + JSON.stringify({line:[{id:TID, key:'DM-1', title:'Invoice export', source:'ready'}]}), c);
  return {c, calls, toasts};
}
// One notice with Take over, in the Start button's words; Take over asks once, then starts with the ticket taken over.
async function takesOver(x, startArgs, saidAfter) {
  assert.equal(x.toasts.length, 1, 'one notice per click: ' + JSON.stringify(x.toasts.map(t => t.text)));
  const first = x.toasts[0];
  assert.equal(first.text, S.heldText(HELD.text, HELD.held));
  assert.equal(first.kind, 'error');
  assert.doesNotMatch(first.text, /orch run|--take-over|Tell that session/);
  assert.equal(first.again?.label, 'Take over');
  assert.deepEqual(x.calls.filter(c => c[0] === 'run.start'), [['run.start', startArgs]]);
  first.again(); await tick();
  assert.equal(x.toasts.length, 2);
  assert.equal(x.toasts[1].text, S.TAKE_OVER_CONFIRM);
  assert.equal(x.toasts[1].again?.label, 'Take over');
  assert.equal(x.calls.filter(c => c[0] === 'run.start').length, 1, 'nothing starts before the confirm');
  x.toasts[1].again(); await tick();
  assert.deepEqual(x.calls.filter(c => c[0] === 'run.start')[1], ['run.start', {...startArgs, take_over:true}]);
  assert.equal(x.toasts.length, 3);
  assert.deepEqual([x.toasts[2].text, x.toasts[2].kind], [saidAfter, 'ok']);
}

test('Queue: Start on a ticket another session holds offers Take over, once, with no terminal command', async () => {
  const x = context();
  await x.c.queueRowAct('start', TID);
  await takesOver(x, {ticket:TID}, '“Invoice export” started.');
});
test('Queue: First and "no longer waits, start" offer the same Take over and keep what they asked for', async () => {
  const first = context();
  await first.c.queueRowAct('first', TID);
  await takesOver(first, {ticket:TID, priority:'high'}, '“Invoice export” is first in line. Every helper is busy: it starts when one is free.');
  const nowait = context();
  await nowait.c.queueRowAct('nowait-start', TID);
  assert.deepEqual(nowait.calls[0], ['ticket.wait', {ticket:TID, clear:true}]);
  await takesOver(nowait, {ticket:TID}, '“Invoice export” no longer waits and starts now.');
});
test('Queue: a start refused for another reason says it once; a take-over that fails says why', async () => {
  const other = context(() => ({ok:false, status:409, text:'No helper started: the workspace is paused.'}));
  await other.c.queueRowAct('start', TID);
  assert.deepEqual(other.toasts.map(t => [t.text, t.kind, t.again]), [['No helper started: the workspace is paused.', 'error', undefined]]);
  const fails = context(args => args.take_over ? {ok:false, status:500, text:'The helper tool is not installed.'} : HELD);
  await fails.c.queueRowAct('start', TID);
  fails.toasts[0].again(); await tick();
  fails.toasts[1].again(); await tick();
  assert.deepEqual([fails.toasts[2].text, fails.toasts[2].kind], ['The helper tool is not installed.', 'error']);
});
test('Home: Remind with no live helper offers Take over instead of the terminal command', async () => {
  const x = context();
  const row = x.c.stoppedRow({id:'core:idle:' + TID, source:'core', kind:'helper:idle', ticket:TID, title:'Invoice export', text:'The helper has been idle for 14 min.'});
  await click(all(row, n => n.tag === 'button')[0]);
  await takesOver(x, {ticket:TID}, 'Message sent');
});
test('the fresh restart Home shares with the Review card: the words it gets back name no command, Take over starts fresh', async () => {
  const x = context(), said = [];
  const r = await x.c.restartFresh(TID, res => said.push(res.ok));
  assert.equal(r.ok, false);
  assert.equal(r.text, S.heldText(HELD.text, HELD.held));
  assert.equal(x.toasts.length, 1);
  x.toasts[0].again(); await tick();
  x.toasts[1].again(); await tick();
  assert.deepEqual(x.calls.filter(c => c[0] === 'run.start')[1], ['run.start', {ticket:TID, fresh:true, take_over:true}]);
  assert.deepEqual(said, [true]);
});
test('no page starts a helper past the one path: run.start goes through the Start button or startDirect', () => {
  for (const f of ['queue.js', 'home.js', 'review.js', 'livewall.js']) {
    const src = fs.readFileSync(path.join(PAGES, f), 'utf8');
    assert.doesNotMatch(src, /(act|queueDo)\('run\.start'/, f + ' starts a helper without the Take over offer');
  }
});
