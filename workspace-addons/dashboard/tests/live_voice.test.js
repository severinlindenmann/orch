'use strict';
// ORCH-696: voice into the message box of the new Focus (pages/livevoice.js). The microphone shows only with the relay
// on and connected; the words go after what is typed, inside the box's limit; the words on screen are plain sentences.
const test = require('node:test');
const assert = require('node:assert/strict');
const V = require('../src/orch_dashboard/web/pages/livevoice.js');

const relay = (active, connected) => ({settings:{addons:[{name:'relay', active, detail:connected == null ? null : {connected}}]}});

test('the microphone shows only while the relay add-on is on and connected', () => {
  assert.equal(V.liveVoiceOn(relay(true, true), false), true);
  assert.equal(V.liveVoiceOn(relay(false, true), false), false, 'add-on off');
  assert.equal(V.liveVoiceOn(relay(true, false), false), false, 'not connected');
  assert.equal(V.liveVoiceOn(relay(true, null), false), false, 'never connected');
  assert.equal(V.liveVoiceOn({settings:{addons:[{name:'publish', active:true, detail:{connected:true}}]}}, false), false, 'publish is not the relay');
  assert.equal(V.liveVoiceOn({}, false), false, 'no settings (a watch-only page)');
  assert.equal(V.liveVoiceOn(relay(true, true), true), false, 'a snapshot never listens');
});
const NOTE = '\n\n(Voice transcript: some words may be misheard.)';
test('spoken words go after what is typed, inside the limit, and say that they were spoken', () => {
  assert.equal(V.liveVoiceJoin('', 'Keep the old name.'), 'Keep the old name.' + NOTE);
  assert.equal(V.liveVoiceJoin('Thanks.  ', ' Keep the old name. '), 'Thanks. Keep the old name.' + NOTE);
  assert.equal(V.liveVoiceJoin('Typed', '   '), 'Typed', 'nothing heard changes nothing');
  assert.equal(V.liveVoiceJoin(V.liveVoiceJoin('', 'One.'), 'Two.'), 'One. Two.' + NOTE, 'spoken twice: the line once, last');
  const full = V.liveVoiceJoin('x'.repeat(1990), 'y'.repeat(50));
  assert.equal(full.length, 2000); assert.ok(full.endsWith(NOTE), 'the line stays when the words are cut');
  assert.equal(V.liveVoiceJoin('x'.repeat(1490), 'y'.repeat(50), 1500).length, 1500, 'the box\'s own limit wins');
});
// ORCH-7056: a long recording comes in pieces; every piece is written down, in order.
const reply = (status, body) => ({ok:status === 200, status, json:async () => body, text:async () => String(body)});
const writer = (answers, asked = []) => ({failed:'Failed.', answer:(s, t, f) => t || f, wait:async () => {},
  post:async (_url, o) => { asked.push(o.body.n); const a = answers[o.body.n]; const r = Array.isArray(a) ? a.shift() : a; if (r instanceof Error) throw r; return r; }});
const files = n => Array.from({length:n}, (_, i) => ({n:i, type:'audio/webm'}));
test('the words of all pieces, in order; a silent piece is no failure', async () => {
  const r = await V.liveVoiceWrite(files(3), writer([reply(200, {text:'one'}), reply(422, 'No words'), reply(200, {text:'three'})]));
  assert.deepEqual(r, {text:'one three', fail:''});
});
test('a busy service gets more tries; one that never works fails the whole', async () => {
  const asked = [];
  let r = await V.liveVoiceWrite(files(2), writer([[reply(502, 'no'), new TypeError('offline'), reply(200, {text:'one'})], reply(200, {text:'two'})], asked));
  assert.deepEqual(r, {text:'one two', fail:''}); assert.deepEqual(asked, [0, 0, 0, 1]);
  r = await V.liveVoiceWrite(files(2), writer([reply(502, 'Not now.'), reply(200, {text:'two'})]));
  assert.deepEqual(r, {text:'', fail:'Not now.'}, 'the whole waits for Try again, no words go missing unseen');
});
test('a box that keeps its limit says when the words do not fit', () => {
  assert.equal(V.liveVoiceOver('', 'y'.repeat(3000), 2000), true);
  assert.equal(V.liveVoiceOver('', 'y'.repeat(3000), -1), false, 'a long text goes whole as a file');
  assert.equal(V.liveVoiceOver('Hi.', 'there', 2000), false);
});
test('Try again: the pieces already written down are not sent again', async () => {
  const fs = files(2), done = new Map(), asked = [];
  let r = await V.liveVoiceWrite(fs, {...writer([reply(200, {text:'one'}), reply(409, 'Off.')], asked), done});
  assert.deepEqual(r, {text:'', fail:'Off.'}); assert.deepEqual(asked, [0, 1], 'a refusal is not tried again by itself');
  r = await V.liveVoiceWrite(fs, {...writer([null, reply(200, {text:'two'})], asked), done});
  assert.deepEqual(r, {text:'one two', fail:''}); assert.deepEqual(asked, [0, 1, 1]);
});
test('Cancel while writing down ends it', async () => {
  const stop = Object.assign(new Error('x'), {name:'AbortError'});
  await assert.rejects(V.liveVoiceWrite(files(2), writer([stop, stop])), {name:'AbortError'});
});
test('the clock reads like the draft', () => {
  assert.equal(V.liveVoiceClock(4), '0:04');
  assert.equal(V.liveVoiceClock(75), '1:15');
  assert.equal(V.liveVoiceClock(-1), '0:00');
});
test('every refusal is one plain sentence; half an hour, in pieces the speech service takes', () => {
  for (const t of Object.values(V.LIVE_VOICE_SAY)) assert.match(t, /^[A-Z][^.]*\.$/);
  assert.equal(V.LIVE_VOICE_DONE, 'From your voice. Check the words, change what is wrong, then send.');
  assert.equal(V.LIVE_VOICE_MAX_SECS, 1800);
  assert.ok(V.LIVE_VOICE_PART_SECS <= 115, 'the speech service refuses more than 120 s');
});
// ORCH-4587: the Chat box (words by our own speech service through the relay after Done, owner's answer q1: B).
test('Chat box: every problem says what to do next, in plain words', () => {
  for (const [k, line] of Object.entries(V.VOICE_BOX_SAY)) {
    assert.match(line, /^[A-Z].*\.$/, k);
    assert.doesNotMatch(line, /relay|whisper|server|error|API/i, k + ' names no machinery');
  }
});
