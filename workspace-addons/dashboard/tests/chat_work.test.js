'use strict';
// ORCH-4586: live work in the Chat (pages/chatwork.js): the helper's steps before each answer, the live work, the words.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const file = path.join(__dirname, '../src/orch_dashboard/web/pages/chatwork.js');
const W = require(file);
const T0 = Date.parse('2026-12-20T14:20:00Z');
const at = s => new Date(T0 + s * 1000).toISOString();
const step = (id, s, e, extra = {}) => ({id, at:at(s), ...(e == null ? {} : {end:at(e)}), state:e == null ? 'running' : 'ok', words:'Read forms/signup.js', ...extra});

test('time words: seconds, minutes, hours', () => {
  assert.equal(W.cwSecs(0), '0 s');
  assert.equal(W.cwSecs(42.4), '42 s');
  assert.equal(W.cwSecs(60), '1 min');
  assert.equal(W.cwSecs(65), '1 min 5 s');
  assert.equal(W.cwSecs(3600), '1 h');
  assert.equal(W.cwSecs(3720), '1 h 2 min');
  assert.equal(W.cwSecs(-3), '0 s');
});

test('the helper answering the chat is no step; steps are read once each, oldest first', () => {
  const talk = {turns:[
    {w:'h', steps:[step('b', 5, 7), step('a', 1, 3), {id:'r', at:at(8), end:at(9), state:'ok', words:'Ran orch chat reply', cmd:'orch chat reply "Yes"'}]},
    {w:'h', steps:[{...step('b', 5, 9)}, {id:'x', state:'ok', words:'no time'}]},
  ]};
  const got = W.cwSteps(talk);
  assert.deepEqual(got.map(s => s.id), ['a', 'b']);
  assert.equal(got[1].end, at(9), 'the newest copy of a step wins');
  assert.ok(W.cwIsReply({cmd:'cd /w && orch chat reply --follow "x" "y"'}));
  assert.ok(!W.cwIsReply({cmd:'orch chat status'}));
  assert.deepEqual(W.cwSteps(null), []);
});

test('steps belong to the answer they came before; the rest is the live work', () => {
  const msgs = [{id:'q1', by:'you', at:at(0)}, {id:'a1', by:'helper', at:at(20)}, {id:'q2', by:'you', at:at(30)}];
  const steps = [step('s1', 2, 6), step('s2', 6, 18), step('s3', 31, 33), step('s4', 33, null)];
  const w = W.cwWork(msgs, steps, true, T0 + 40000);
  assert.deepEqual(w.before.a1.steps.map(s => s.id), ['s1', 's2']);
  assert.equal(w.before.a1.state, 'done');
  assert.equal(w.before.a1.secs, 16);
  assert.equal(W.cwHead(w.before.a1), 'Worked for 16 s · 2 steps');
  assert.deepEqual(w.live.steps.map(s => s.id), ['s3', 's4']);
  assert.equal(w.live.state, 'live');
  assert.equal(W.cwHead(w.live), 'Working · 9 s');
  assert.deepEqual(W.cwNow(w.live), {words:'Read forms/signup.js', since:at(33), cmd:false});
});

test('the helper stopped before it answered: "Stopped after"; nothing left over: no live work', () => {
  const msgs = [{id:'q1', by:'you', at:at(0)}];
  const w = W.cwWork(msgs, [step('s1', 1, 4)], false, T0 + 60000);
  assert.equal(w.live.state, 'stopped');
  assert.equal(W.cwHead(w.live), 'Stopped after 3 s · 1 step');
  assert.equal(W.cwNow(w.live), null, 'no live line once it stopped');
  const done = W.cwWork([...msgs, {id:'a', by:'helper', at:at(5)}], [step('s1', 1, 4)], false, T0 + 60000);
  assert.equal(done.live, null);
  assert.equal(W.cwWork([], [], true, T0).live, null);
});

test('a step running a command makes the live line lead to the terminal', () => {
  const w = W.cwWork([{id:'q', by:'you', at:at(0)}], [step('c', 2, null, {words:'Ran npm test', cmd:'npm test'})], true, T0 + 5000);
  assert.equal(W.cwNow(w.live).cmd, true);
  const thinking = W.cwWork([{id:'q', by:'you', at:at(0)}], [step('c', 2, 3)], true, T0 + 5000);
  assert.equal(W.cwNow(thinking.live).words, 'Thinking');
});

test('icons follow the plain words of a step', () => {
  assert.equal(W.cwIcon({words:'Read forms/signup.js'}), 'file');
  assert.equal(W.cwIcon({words:'Edited signup.js'}), 'pencil');
  assert.equal(W.cwIcon({words:'Ran npm test'}), 'test');
  assert.equal(W.cwIcon({words:'Ran git status', cmd:'git status'}), 'terminal');
  assert.equal(W.cwIcon({words:'Read a web page example.org'}), 'globe');
  assert.equal(W.cwIcon({words:'Searched for signup'}), 'search');
  assert.equal(W.cwIcon({words:'Something else'}), 'spark');
});

test('a step time: ended, running until now, unknown', () => {
  assert.equal(W.cwStepSecs(step('a', 1, 4), T0), 3);
  assert.equal(W.cwStepSecs(step('a', 1, null), T0 + 11000), 10);
  assert.equal(W.cwStepSecs({at:at(1), state:'unknown'}, T0), null);
});

test('a command that did not work says why in plain words; the output shows its last lines', () => {
  assert.equal(W.cwFailWords(127), 'The command was not found');
  assert.equal(W.cwFailWords(1), 'It did not work');
  const text = Array.from({length:12}, (_, i) => 'line ' + (i + 1)).join('\n');
  const t = W.cwTail(text, false);
  assert.equal(t.all, 12); assert.equal(t.more, true); assert.equal(t.shown.length, W.CW_TAIL); assert.equal(t.shown[0], 'line 5');
  assert.equal(W.cwTail(text, true).shown.length, 12);
  assert.equal(W.cwTail('', false).all, 0);
});

test('a command you ran shows in the chat you ran it from', () => {
  const jobs = [{at:at(10), text:'git status', job:{id:'j1'}}, {at:at(10), text:'ls', job:{id:'j2'}}, {at:at(500), text:'git status', job:{id:'j3'}}];
  const mine = [{chat:'m_a', text:'git status', at:at(9)}, {chat:'m_b', text:'ls', at:at(9)}];
  assert.deepEqual(W.cwJobsOf(jobs, mine, 'm_a').map(r => r.job.id), ['j1']);
  assert.deepEqual(W.cwJobsOf(jobs, mine, 'm_b').map(r => r.job.id), ['j2']);
  // the same command sent twice: each send takes its own job, none shows twice
  const twice = [{at:at(10), text:'ls', job:{id:'k1'}}, {at:at(20), text:'ls', job:{id:'k2'}}];
  assert.deepEqual(W.cwJobsOf(twice, [{chat:'m_a', text:'ls', at:at(9)}, {chat:'m_a', text:'ls', at:at(19)}], 'm_a').map(r => r.job.id), ['k1', 'k2']);
  assert.deepEqual(W.cwJobsOf(twice, [{chat:'m_a', text:'ls', at:at(9)}, {chat:'m_b', text:'ls', at:at(19)}], 'm_b').map(r => r.job.id), ['k2']);
});

test('the page part waits for chat.js and is wired after helperchats.js', () => {
  const src = fs.readFileSync(file, 'utf8');
  assert.match(src, /else if \(typeof chatPage === 'function'\) \{\n  \/\/ --- the page ---/);
  const index = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/index.html'), 'utf8');
  assert.ok(index.indexOf('pages/helperchats.js') < index.indexOf('pages/chatwork.js'));
  const server = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/server.py'), 'utf8');
  assert.match(server, /helperchats\|chatwork\|/);
});
