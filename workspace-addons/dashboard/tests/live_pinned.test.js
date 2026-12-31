'use strict';
// ORCH-3274: open asks pinned above the message box (pages/livepinned.js): newest on top, at most three with "and N
// more", one line in the chat once answered, and the words of a command row (Run once, Ran without asking, Allow).
const test = require('node:test');
const assert = require('node:assert/strict');
const P = require('../src/orch_dashboard/web/pages/livepinned.js');

const q = (id, at, extra = {}) => ({id, text: 'Question ' + id, options: ['Yes', 'No'], answer: null, asked_at: at, digest: 'd' + id, ...extra});
const run = (id, at, cmd = 'sh tools/hello.sh') => q(id, at, {options: ['Not now'], card: {kind: 'run', run: {command: cmd, class: 'copy'}}});

test('every open ask, newest on top; answered ones are not in the stack', () => {
  const t = {questions: [q('q1', '2026-12-06T09:00:00Z'), q('q2', '2026-12-06T09:05:00Z', {answer: 'Yes'}), run('q3', '2026-12-06T09:10:00Z'), q('q4', '2026-12-06T09:02:00Z', {kind: 'plan'})]};
  const items = P.livePinItems(t);
  assert.deepEqual(items.map(x => x.id), ['q3', 'q4', 'q1']);
  assert.equal(items[0].run, true, 'a run card answers with its own buttons');
  assert.equal(items[0].plain, false);
  assert.equal(items[1].plain, false, 'a plan card is answered on the ticket');
  assert.equal(items[2].plain, true);
});

test('the same time keeps the order they were asked in (the later one on top)', () => {
  const at = '2026-12-06T09:00:00Z';
  assert.deepEqual(P.livePinItems({questions: [q('a', at), q('b', at)]}).map(x => x.id), ['b', 'a']);
});

test('at most three show; "and N more" opens the rest', () => {
  const items = [1, 2, 3, 4, 5].map(n => ({id: 'q' + n}));
  assert.deepEqual(P.livePinShown(items, false).shown.map(x => x.id), ['q1', 'q2', 'q3']);
  assert.equal(P.livePinShown(items, false).more, 2);
  assert.equal(P.livePinShown(items, true).shown.length, 5);
  assert.equal(P.livePinShown(items, true).more, 0);
  assert.equal(P.LIVE_PIN_MAX, 3);
});

test('a suggested answer only with the helper\'s reason', () => {
  const [a] = P.livePinItems({questions: [q('q1', '2026-12-06T09:00:00Z', {recommended: 'Yes'})]});
  assert.equal(a.suggest, '');
  const [b] = P.livePinItems({questions: [q('q1', '2026-12-06T09:00:00Z', {recommended: 'Yes', because: 'it is faster'})]});
  assert.equal(b.suggest, 'Yes');
  assert.equal(b.because, 'it is faster');
});

test('an answered ask shrinks to one line in the chat', () => {
  const base = {text: 'Run sh tools/hello.sh?', answered_at: '2026-12-06T09:36:00Z', answered_by: 'human:pat', card: {kind: 'run'}};
  assert.equal(P.livePinDone({...base, answer: 'I ran it', decision: {ran: {exit: 0, once: true}}}, 'human:pat').text, 'You ran it once · exit 0');
  assert.equal(P.livePinDone({...base, answer: 'I ran it', decision: {ran: {exit: 0}}}, 'human:pat').text, 'You ran it · exit 0');
  assert.equal(P.livePinDone({...base, answer: 'Not now'}, 'human:pat').text, 'You answered: Not now');
  const other = P.livePinDone({...base, card: undefined, answer: 'Build as planned', answered_by: 'human:anna'}, 'human:pat');
  assert.equal(other.text, 'Anna answered: Build as planned');
  assert.equal(other.who, 'Anna');
  const robot = P.livePinDone({...base, card: undefined, answer: 'Keep', answered_by: 'agent:reviewer'}, 'human:pat');
  assert.equal(robot.text, 'Answered for you: Keep');
  assert.equal(robot.w, 'd');
  assert.equal(robot.ask, 'Run sh tools/hello.sh?');
  assert.equal(P.livePinDone({...base, answer: null}), null, 'an open one is in the stack, not the chat');
  assert.equal(P.livePinDone({...base, answered_at: 'never', at: undefined, answer: 'x'}), null);
});

test('a long question is cut on its line', () => {
  const s = P.livePinDone({text: 'x'.repeat(200), answer: 'Yes', answered_at: '2026-12-06T09:36:00Z', answered_by: 'human:pat'}, 'human:pat');
  assert.ok(s.ask.length <= 90 && s.ask.endsWith('…'));
});

test('command rows say what they are; only a Run once that may be allowed offers it', () => {
  assert.equal(P.liveJobLead({kind: 'local'}), 'You ran on this computer');
  assert.equal(P.liveJobLead({kind: 'once'}), 'You ran it once');
  assert.equal(P.liveJobLead({kind: 'allowed', allowedOn: '6 Dec'}), 'Ran without asking · allowed by you on 6 Dec');
  assert.deepEqual(P.liveJobAllow({kind: 'once', allow: {ok: true}}), {offer: true});
  assert.deepEqual(P.liveJobAllow({kind: 'once', allow: {ok: false, on: true, why: 'x'}}), {on: true});
  assert.deepEqual(P.liveJobAllow({kind: 'once', allow: {ok: false, why: 'A deploy asks every time.'}}), {why: 'A deploy asks every time.'});
  assert.equal(P.liveJobAllow({kind: 'local', allow: {ok: true}}), null, 'a "!" line is never offered');
  assert.equal(P.liveJobAllow({kind: 'once'}), null);
});

test('the allow words say it is not a sandbox', () => {
  assert.match(P.LIVE_ALLOW_WORDS, /your account.s rights/);
  assert.match(P.LIVE_ALLOW_WORDS, /not what it calls/);
});

test('the phone shows one ask, "and N more" opens the rest', () => {
  const items = [1, 2, 3].map(n => ({id: 'q' + n}));
  assert.deepEqual(P.livePinShown(items, false, 1), {shown: [{id: 'q1'}], more: 2});
});

test('a merge card gets no text field: only its Merge click answers it (ORCH-5315)', () => {
  const url = 'https://github.com/o/r/pull/1';
  const merge = q('q1', '2026-12-23T09:00:00Z', {options: [], card: {kind: 'link', open: url, ok_label: 'Merge'}, action: {merge: url}});
  const item = P.livePinItems({questions: [merge]})[0];
  assert.equal(item.merge, true);
  assert.equal(item.plain, false);
  assert.equal(P.mergeAsk(q('q2', '2026-12-23T09:00:00Z', {card: {kind: 'link', open: url}})), false, 'a plain link card keeps its field');
});
