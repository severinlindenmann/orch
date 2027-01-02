'use strict';
// ORCH-4586: live work in the Chat (pages/chatlive.js): the helper's steps before each answer, the live work, the words.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const file = path.join(__dirname, '../src/orch_dashboard/web/pages/chatlive.js');
const W = require(file);
const T0 = Date.parse('2026-12-20T14:20:00Z');
const at = s => new Date(T0 + s * 1000).toISOString();
const step = (id, s, e, extra = {}) => ({id, at:at(s), ...(e == null ? {} : {end:at(e)}), state:e == null ? 'running' : 'ok', words:'Read forms/signup.js', ...extra});

test('time words: seconds, minutes, hours', () => {
  assert.equal(W.clwSecs(0), '0 s');
  assert.equal(W.clwSecs(42.4), '42 s');
  assert.equal(W.clwSecs(60), '1 min');
  assert.equal(W.clwSecs(65), '1 min 5 s');
  assert.equal(W.clwSecs(3600), '1 h');
  assert.equal(W.clwSecs(3720), '1 h 2 min');
  assert.equal(W.clwSecs(-3), '0 s');
});

test('the helper answering the chat is no step; steps are read once each, oldest first', () => {
  const talk = {turns:[
    {w:'h', steps:[step('b', 5, 7), step('a', 1, 3), {id:'r', at:at(8), end:at(9), state:'ok', words:'Ran orch chat reply', cmd:'orch chat reply "Yes"'}]},
    {w:'h', steps:[{...step('b', 5, 9)}, {id:'x', state:'ok', words:'no time'}]},
  ]};
  const got = W.clwSteps(talk);
  assert.deepEqual(got.map(s => s.id), ['a', 'b']);
  assert.equal(got[1].end, at(9), 'the newest copy of a step wins');
  assert.ok(W.clwIsReply({cmd:'cd /w && orch chat reply --follow "x" "y"'}));
  assert.ok(!W.clwIsReply({cmd:'orch chat status'}));
  assert.deepEqual(W.clwSteps(null), []);
});

test('steps belong to the answer they came before; the rest is the live work', () => {
  const msgs = [{id:'q1', by:'you', at:at(0)}, {id:'a1', by:'helper', at:at(20)}, {id:'q2', by:'you', at:at(30)}];
  const steps = [step('s1', 2, 6), step('s2', 6, 18), step('s3', 31, 33), step('s4', 33, null)];
  const w = W.clwWork(msgs, steps, true, T0 + 40000);
  assert.deepEqual(w.before.a1.steps.map(s => s.id), ['s1', 's2']);
  assert.equal(w.before.a1.state, 'done');
  assert.equal(w.before.a1.secs, 16);
  assert.equal(W.clwHead(w.before.a1), 'Worked for 16 s · 2 steps');
  assert.deepEqual(w.live.steps.map(s => s.id), ['s3', 's4']);
  assert.equal(w.live.state, 'live');
  assert.equal(W.clwHead(w.live), 'Working · 9 s');
  assert.deepEqual(W.clwNow(w.live), {words:'Read forms/signup.js', since:at(33), cmd:false});
});

test('the helper stopped before it answered: "Stopped after"; nothing left over: no live work', () => {
  const msgs = [{id:'q1', by:'you', at:at(0)}];
  const w = W.clwWork(msgs, [step('s1', 1, 4)], false, T0 + 60000);
  assert.equal(w.live.state, 'stopped');
  assert.equal(W.clwHead(w.live), 'Stopped after 3 s · 1 step');
  assert.equal(W.clwNow(w.live), null, 'no live line once it stopped');
  const done = W.clwWork([...msgs, {id:'a', by:'helper', at:at(5)}], [step('s1', 1, 4)], false, T0 + 60000);
  assert.equal(done.live, null);
  assert.equal(W.clwWork([], [], true, T0).live, null);
});

test('a step running a command makes the live line lead to the terminal', () => {
  const w = W.clwWork([{id:'q', by:'you', at:at(0)}], [step('c', 2, null, {words:'Ran npm test', cmd:'npm test'})], true, T0 + 5000);
  assert.equal(W.clwNow(w.live).cmd, true);
  const thinking = W.clwWork([{id:'q', by:'you', at:at(0)}], [step('c', 2, 3)], true, T0 + 5000);
  assert.equal(W.clwNow(thinking.live).words, 'Thinking');
});

test('icons follow the plain words of a step', () => {
  assert.equal(W.clwIcon({words:'Read forms/signup.js'}), 'file');
  assert.equal(W.clwIcon({words:'Edited signup.js'}), 'pencil');
  assert.equal(W.clwIcon({words:'Ran npm test'}), 'test');
  assert.equal(W.clwIcon({words:'Ran git status', cmd:'git status'}), 'terminal');
  assert.equal(W.clwIcon({words:'Read a web page example.org'}), 'globe');
  assert.equal(W.clwIcon({words:'Searched for signup'}), 'search');
  assert.equal(W.clwIcon({words:'Something else'}), 'spark');
});

test('a step time: ended, running until now, unknown', () => {
  assert.equal(W.clwStepSecs(step('a', 1, 4), T0), 3);
  assert.equal(W.clwStepSecs(step('a', 1, null), T0 + 11000), 10);
  assert.equal(W.clwStepSecs({at:at(1), state:'unknown'}, T0), null);
});

test('a command that did not work says why in plain words; the output shows its last lines', () => {
  assert.equal(W.clwFailWords(127), 'The command was not found');
  assert.equal(W.clwFailWords(1), 'It did not work');
  const text = Array.from({length:12}, (_, i) => 'line ' + (i + 1)).join('\n');
  const t = W.clwTail(text, false);
  assert.equal(t.all, 12); assert.equal(t.more, true); assert.equal(t.shown.length, W.CLW_TAIL); assert.equal(t.shown[0], 'line 5');
  assert.equal(W.clwTail(text, true).shown.length, 12);
  assert.equal(W.clwTail('', false).all, 0);
});

test('a command you ran shows in the chat you ran it from', () => {
  const jobs = [{at:at(10), text:'git status', job:{id:'j1'}}, {at:at(10), text:'ls', job:{id:'j2'}}, {at:at(500), text:'git status', job:{id:'j3'}}];
  const mine = [{chat:'m_a', text:'git status', at:at(9)}, {chat:'m_b', text:'ls', at:at(9)}];
  assert.deepEqual(W.clwJobsOf(jobs, mine, 'm_a').map(r => r.job.id), ['j1']);
  assert.deepEqual(W.clwJobsOf(jobs, mine, 'm_b').map(r => r.job.id), ['j2']);
  // the same command sent twice: each send takes its own job, none shows twice
  const twice = [{at:at(10), text:'ls', job:{id:'k1'}}, {at:at(20), text:'ls', job:{id:'k2'}}];
  assert.deepEqual(W.clwJobsOf(twice, [{chat:'m_a', text:'ls', at:at(9)}, {chat:'m_a', text:'ls', at:at(19)}], 'm_a').map(r => r.job.id), ['k1', 'k2']);
  assert.deepEqual(W.clwJobsOf(twice, [{chat:'m_a', text:'ls', at:at(9)}, {chat:'m_b', text:'ls', at:at(19)}], 'm_b').map(r => r.job.id), ['k2']);
});

test('the page part waits for chat.js and is wired after helperchats.js', () => {
  const src = fs.readFileSync(file, 'utf8');
  assert.match(src, /else if \(typeof chatPage === 'function'\) \{\n  \/\/ --- the page ---/);
  const index = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/index.html'), 'utf8');
  assert.ok(index.indexOf('pages/helperchats.js') < index.indexOf('pages/chatlive.js'));
  const server = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/server.py'), 'utf8');
  assert.match(server, /\|chatlive\|/);
});

test('ORCH-6911: a step cut off by Stop does not go on as Working', () => {
  const msgs = [{id:'m1', by:'you', at:at(0)}], steps = [step('a', 1, 3), step('b', 3)];
  assert.equal(W.clwWork(msgs, steps, false, T0 + 60000).live.state, 'live');
  const work = W.clwWork(msgs, steps, false, T0 + 60000, true).live;
  assert.equal(work.state, 'stopped');
  assert.equal(work.steps[1].state, 'stopped');
});

test('ORCH-7021: the words show in the chat they answer, until the answer stands there', () => {
  const mine = {id:'m1', by:'you', at:at(0)}, other = {id:'m9', by:'you', at:at(0)}, words = {to:['m1'], text:'Two tickets are open.\n', saved:null};
  assert.equal(W.clwWords(words, [mine]), 'Two tickets are open.');
  assert.equal(W.clwWords({...words, saved:'m2'}, [mine]), 'Two tickets are open.', 'saved, and its message is not on the page yet');
  assert.equal(W.clwWords(words, [mine, {id:'m2', by:'helper', at:at(5)}]), '', 'the answer is there');
  assert.equal(W.clwWords(words, [other]), '', 'another chat');
  const next = {id:'m3', by:'you', at:at(9)}, half = {...words, at:T0 / 1000};
  assert.equal(W.clwWords(half, [mine, next]), 'Two tickets are open.', 'you wrote again while it writes');
  assert.equal(W.clwWords(half, [mine, next], at(8)), '', 'you stopped it, then wrote again');
  assert.equal(W.clwWords(null, [mine]), '');
  assert.equal(W.clwWords({to:['m1'], text:''}, [mine]), '');
});
