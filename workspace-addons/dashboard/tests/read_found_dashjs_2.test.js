'use strict';
// ORCH-5135: eight more bugs in the dashboard's browser code, found by reading (second round after ORCH-5010).
// One test each; each failed before its fix.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const web = path.join(__dirname, '../src/orch_dashboard/web');
const read = f => fs.readFileSync(path.join(web, f), 'utf8');
const helpers = require(path.join(web, 'helpers.js'));
const turn = () => new Promise(r => setImmediate(r));

// ---- 1. Tickets: a search the server cannot answer
test('a ticket search the server fails is asked again twice, then no more until the words change', async () => {
  let now = 0, serial = 0, asked = 0;
  const timers = new Map();
  const ctx = vm.createContext({URLSearchParams, snapshot:false, location:{hash:'#tickets'}, window:{DashHelpers:helpers},
    state:{tickets:[]}, array:v => v || [], tickets:() => [], history:{replaceState() {}},
    setTimeout:(fn, d) => { timers.set(++serial, {fn, at:now + d}); return serial; }, clearTimeout:id => timers.delete(id),
    fetch:async () => { asked++; return {ok:false, status:500}; }});
  ctx.render = () => ctx.api.wantSearch();  // every draw of the list asks for the search it shows
  vm.runInContext(read('pages/tickets.js') + '\nthis.api = {changeTicketSearch, wantSearch};', ctx);
  const wait = async seconds => {
    for (let i = 0; i < seconds * 10; i++) {
      now += 100;
      for (const [id, t] of timers) if (t.at <= now) { timers.delete(id); t.fn(); }
      await turn();
    }
  };
  ctx.api.changeTicketSearch('invoice');
  await wait(2);
  assert.equal(asked, 1, 'asked once in the first 2 s with nobody typing, not three times a second');
  await wait(58);
  assert.equal(asked, 3, 'two more tries, each after a pause, then it stops');
  ctx.api.changeTicketSearch('invoices');
  await wait(1);
  assert.equal(asked, 4, 'other words ask again');
});

// ---- 2. Live: Speak in the box of a stopped helper
for (const [name, key] of [['working helper', 't_abc123'], ['stopped helper', 't_abc123:stopped']]) {
  test('Speak keeps listening in the box of a ' + name, () => {
    const on = {}, ticks = [];
    let cancelled = 0;
    // the box as livegroups.js liveMsgBox draws it: data-live-msg = liveMsgKey(session, stopped)
    const present = new Set(['#live-dock [data-live-msg="' + key + '"]', '#live-dock [data-live-msg-text="t_abc123"]']);
    const ctx = {
      state:{settings:{addons:[{name:'relay', active:true, detail:{connected:true}}]}}, snapshot:false,
      navigator:{mediaDevices:{getUserMedia() {}}},
      window:{MediaRecorder:function () {}, UI:{voiceRecorder:() => ({start() {}, stop() {}, cancel() { cancelled++; }, secs:() => 1})}},
      document:{addEventListener:(t, f) => (on[t] ||= []).push(f), querySelector:s => s.split(',').some(x => present.has(x.trim())) ? {} : null},
      setInterval:f => (ticks.push(f), 1), clearInterval() {}, requestAnimationFrame() {},
    };
    vm.runInNewContext(read('pages/livevoice.js'), ctx);
    on.click[0]({target:{closest:() => ({dataset:{liveVoice:'start', session:'t_abc123'}})}});
    assert.equal(ticks.length, 1, 'the try started');
    ticks[0]();  // half a second later
    assert.equal(cancelled, 0, 'the recording was cancelled by itself');
    present.clear();  // the box is gone (the pane closed): now it is cancelled
    ticks[0]();
    assert.equal(cancelled, 1);
  });
}

// ---- 3 and 4. The ticket page with a fake page, as the other ticket tests do
const h = (tag, attrs = {}, ...children) => {
  const n = {tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false), dataset:{}, classList:{add() {}}, listeners:{}};
  n.append = (...c) => n.children.push(...c); n.addEventListener = (k, f) => { n.listeners[k] = f; }; n.setAttribute = (k, v) => { attrs[k] = v; };
  return n;
};
function ticketPage(extra = {}) {
  const c = {addEventListener() {}, setTimeout, document:{addEventListener() {}, querySelector:() => null}, h, name:v => String(v ?? ''),
    array:v => Array.isArray(v) ? v : [], iconEl:n => n, clean:v => String(v ?? ''), window:{DashHelpers:helpers, orch:{toast() {}}}, snapshot:false,
    route:() => ({kind:'ticket', id:'t_one'}), state:{}, render() {}, ticketTabs:new Map(), URL, TextDecoder, locks:new Set(), ...extra};
  vm.createContext(c); vm.runInContext(read('pages/ticket.js'), c);
  return c;
}

test('one failed read of a ticket\'s files keeps the files already shown', async () => {
  let reply = {ok:true, json:async () => ({files:[{name:'report.md', size:10}]})}, draws = 0;
  const c = ticketPage({ticketOf:() => ({id:'t_one'}), render() { draws++; }, fetch:async () => { if (!reply) throw new Error('offline'); return reply; }});
  const t = {id:'t_one', status:'active'};
  const again = async () => { vm.runInContext("artifactData.get('t_one').at -= 60000", c); c.loadArtifacts(t, true); await turn(); await turn(); await turn(); };
  c.loadArtifacts(t, true); await turn(); await turn(); await turn();
  assert.equal(c.ticketFileEntries(t).length, 1);
  reply = null;  // the dashboard restarts, or the network blinks
  const before = draws;
  await again();
  assert.equal(c.ticketFileEntries(t).length, 1, 'the list stays');
  assert.equal(draws, before, 'nothing changed: no draw');
  assert.equal(vm.runInContext("artifactData.get('t_one').busy", c), undefined, 'the next read is not held back');
  reply = {ok:true, json:async () => ({files:[]})};  // a list that really is empty still empties it
  await again();
  assert.equal(c.ticketFileEntries(t).length, 0);
  // a first read that fails still says the files did not load (no list to keep)
  reply = null;
  const first = {id:'t_two', status:'active'};
  c.loadArtifacts(first, true); await turn(); await turn(); await turn();
  assert.equal(vm.runInContext("artifactData.get('t_two').data", c), null);
});

test('saving task A when the person already edits task B leaves B\'s box open with what they typed', async () => {
  const t = {id:'t_one', checklist:[{id:'c1', text:'first'}, {id:'c2', text:'second'}]};
  let answer;
  const said = [];
  const c = ticketPage({ticketOf:() => t, act:() => new Promise(r => { answer = r; }), changeError:r => r.text});
  c.window.orch.toast = text => said.push(text);
  const edit = () => vm.runInContext("taskEdit.cid + ':' + taskEdit.value", c);
  c.taskEditStart('t_one', 'c1', 'text');
  vm.runInContext("taskEdit.value = 'first, changed'", c);
  c.locks.add('task-edit-probe');
  const saving = c.taskEditSave('t_one', 'c1');  // the click elsewhere takes the keyboard from A's box: it saves
  c.taskEditStart('t_one', 'c2', 'text');        // and that click was on B's title
  vm.runInContext("taskEdit.value = 'typed into B'", c);
  answer({ok:true}); await saving;
  assert.equal(edit(), 'c2:typed into B');
  // a refused save of A says so and still leaves B alone
  const again = c.taskEditSave('t_one', 'c2');
  c.taskEditStart('t_one', 'c1', 'text');
  answer({ok:false, text:'No.'}); await again;
  assert.equal(edit(), 'c1:first');
  assert.equal(said.length, 1);
  // the usual way still ends the edit
  vm.runInContext("taskEdit.value = 'first, again'", c);
  const last = c.taskEditSave('t_one', 'c1');
  answer({ok:true}); await last;
  assert.equal(edit(), 'null:');
});

// ---- 5. Chat: the saved half-written text of another chat
test('sending in chat A does not wipe the half-written text of chat B opened meanwhile', async () => {
  const A = 'm_aaaa000000000000a', B = 'm_bbbb000000000000b';
  const el = (tag, attrs, ...children) => ({tag, attrs:attrs || {}, style:{}, children:children.flat(Infinity).filter(c => c != null && c !== '' && c !== false),
    append(...n) { this.children.push(...n); }, prepend(...n) { this.children.unshift(...n); }, addEventListener() {}, setAttribute() {}});
  let done;
  const c = vm.createContext({h:el, fragment:(...k) => el('fragment', {}, k), array:v => Array.isArray(v) ? v : [], clean:v => String(v ?? ''), snapshot:false,
    state:{workspace:'Fish', chat:{day:'2026-12-20', running:false, messages:[{id:A, chat:A, by:'you', text:'a'}, {id:B, chat:B, by:'you', text:'b'}],
      chats:[{id:A, title:'A', count:1}, {id:B, title:'B', count:1}]}}, ticketOf:() => null, time:() => '', date:v => v, tickets:() => [],
    MutationObserver:class { observe() {} }, document:{documentElement:{}, querySelector:() => null}, CSS:{supports:() => false, escape:s => s},
    iconEl:n => el('i', {n}), window:{addEventListener() {}, orchAct:() => new Promise(r => { done = r; }), orch:{toast() {}}},
    location:{hash:'#chat/' + A, origin:'', pathname:'/'}, render() {}, setTimeout:() => 0, queueMicrotask, navigator:{onLine:true}, URL});
  for (const f of ['pages/chat.js', 'pages/helperchats.js']) vm.runInContext(read(f), c);
  const run = code => vm.runInContext(code, c);
  run(`chatUi.open = "chat"; chatUi.drafts.chat = "hello A"; hcDrafts['${A}'] = 'hello A'`);
  const sending = c.chatSend();
  c.location.hash = '#chat/' + B;  // the person opens B while A's message goes out (a file upload takes a while)
  run(`hcDrafts['${B}'] = 'long half-written text for B'`);
  done({ok:true}); await sending;
  assert.equal(run(`hcDrafts['${B}']`), 'long half-written text for B');
  assert.equal(run(`hcDrafts['${A}']`), '', 'the sent text of A is cleared');
});

// ---- 6. Blocks: a duration
test('a duration never says "60 s" or "60 min"', () => {
  const B = require(path.join(web, 'blocks.js'));
  assert.equal(B.duration(7180), '2 h 0 min');
  assert.equal(B.duration(3599.6), '1 h 0 min');
  assert.equal(B.duration(119.6), '2 min');
  assert.equal(B.duration(59.6), '1 min');
  for (let n = 0; n < 12000; n += 0.7) assert.doesNotMatch(B.duration(n), /\b60 (s|min)/, String(n));
  // as before
  assert.equal(B.duration(45), '45 s');
  assert.equal(B.duration(90), '1 min 30 s');
  assert.equal(B.duration(3599), '59 min 59 s');
  assert.equal(B.duration(5400), '1 h 30 min');
  assert.equal(B.duration('x'), '');
});

// ---- 7. Pulse: since when
test('Pulse counts "since you left" from the last time the page was left', () => {
  const store = {'orch.pulse.seen:Demo':String(Date.now() - 5 * 3600000)};
  const c = vm.createContext({array:v => v || [], snapshot:false, state:{workspace:'Demo'}, route:() => ({kind:'home'}), render() {},
    localStorage:{getItem:k => store[k] ?? null, setItem:(k, v) => { store[k] = v; }}, setTimeout, clearTimeout, setInterval, clearInterval});
  vm.runInContext(read('pages/pulse.js') + '\n;this.api = {pulseUi, pulseSeen, pulseClose, pulseSince};', c);
  const first = c.api.pulseSeen();  // the first visit of this page load: 5 h since the last look
  c.api.pulseUi.state = 'live';
  assert.equal(c.api.pulseSeen(), first, 'the time holds while the person stays on the page');
  c.api.pulseClose();               // the person goes to Tickets
  const now = Date.now() + 10 * 60000;  // and comes back 10 minutes later
  const text = c.api.pulseSince([], c.api.pulseSeen(), {}, now).text;
  assert.match(text, /^Since you left 10 min ago/, text);
});

// ---- 8. Live chat: a picture in an answer
test('a Markdown picture in a helper\'s answer is not a command to run', () => {
  const C = {};
  vm.runInNewContext(read('pages/livechat.js') + ';Object.assign(out, {liveChatParts});', {out:C});
  const cmds = text => Array.from(C.liveChatParts(text)).filter(p => p.t === 'cmd').map(p => p.text);
  assert.deepEqual(cmds('Here is the new page:\n\n![Login page](https://example.com/login.png)'), []);
  assert.deepEqual(cmds('Run this:\n\n!git status'), ['!git status'], 'a command with ! still counts');
  assert.deepEqual(cmds('Then:\n\n`orch doctor`'), ['orch doctor']);
});
