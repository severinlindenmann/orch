// What the draft page says after Plan the run / Ask for changes (ORCH-5116), on a tiny DOM.
// Run: node --test tests/draft-actions-dom.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const js = readFileSync(new URL('../src/orch_factory/web/factory.js', import.meta.url), 'utf8');

class Node_ {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.attrs = {}; this.dataset = {}; this.className = ''; this.textContent = ''; this.style = {}; this.value = ''; }
  append(...c) { this.children.push(...c); }
  replaceChildren(...c) { this.children = c; }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  fire(t) { (this.listeners[t] || []).forEach(f => f({})); }
  focus() {}
  get classList() { const n = this; return {add: c => { n.className = (n.className + ' ' + c).trim(); }}; }
  all(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach(c => c instanceof Node_ && c.all(pred, out)); return out; }
}

const ORDER = 't_abc1234';
/** The page inside a dashboard that answers orch.send with `answer`. */
function kit(answer) {
  const posted = [], timers = [];
  let hear = [];
  const win = {addEventListener: (t, f) => { if (t === 'message') hear.push(f); }, OrchFrame: {url: u => u, chan: 'c1'}, top: {}};
  win.parent = {postMessage: m => {
    posted.push(m);
    const data = {type: 'orch.send.done', id: m.id, ticket: m.ticket, ...answer};
    hear.forEach(f => f({source: win.parent, origin: 'http://x', data}));
  }};
  const doc = {documentElement: {dataset: {prefix: '/a/factory'}}, getElementById: () => new Node_('div'), createElement: t => new Node_(t), createElementNS: (_, t) => new Node_(t), createTextNode: t => t};
  const head = js.slice(js.indexOf("'use strict';") + 13, js.indexOf('  function ideaBox('));
  const make = new Function('window', 'document', 'location', 'setTimeout', 'clearTimeout', head + '\nreturn {draftActions, draftNote};');
  return {...make(win, doc, {origin: 'http://x', hash: ''}, (f, ms) => { timers.push(ms); return 1; }, () => {}), posted, timers};
}
const button = (box, words) => box.all(n => n.tag === 'button' && n.textContent === words)[0];
const status = box => box.all(n => n.attrs.role === 'status')[0].textContent;
const settle = () => new Promise(r => setImmediate(r));
async function press(answer, change) {
  const k = kit(answer), box = k.draftActions({id: ORDER}, () => {});
  if (change) {
    button(box, 'Ask for changes').fire('click');
    const note = box.all(n => n.tag === 'textarea')[0];
    note.value = change; note.fire('input');
    button(box, 'Send').fire('click');
  } else button(box, 'Plan the run').fire('click');
  await settle();
  return {...k, box, said: status(box)};
}

test('the click that started the helper says so', async () => {
  const started = {delivered: false, queued: true, started: true, busy: false};
  const plan = await press(started);
  assert.equal(plan.said, 'Sent. Your helper has started and is planning the run; the proposal shows up here.');
  assert.match(plan.posted[0].text, /^Now plan the run:/);
  const change = await press(started, 'shorter');
  assert.equal(change.said, 'Sent. Your helper has started and is changing the draft.');
  assert.equal(change.posted[0].text, 'Change the draft: shorter');
});

test('a helper that took the words is not said to have started', async () => {
  assert.equal((await press({delivered: true, queued: true, started: false, busy: true})).said, 'Sent. Your helper is planning the run; the proposal shows up here.');
});

test('"as soon as it is free" only when a helper is busy (or an older dashboard does not say)', async () => {
  for (const busy of [true, undefined]) {
    const r = await press({delivered: false, queued: true, started: false, busy}, 'shorter');
    assert.equal(r.said, 'Saved. Your helper gets it as soon as it is free.');
  }
});

test('no helper could start: the page says so, links the ticket and is not redrawn', async () => {
  const r = await press({delivered: false, queued: true, started: false, busy: false});
  assert.equal(r.said, 'Saved, but no helper could start. Open the ticket to start one.');
  assert.equal(r.box.all(n => n.tag === 'a' && n.textContent === 'Open the ticket').length, 1);
  assert.ok(!r.timers.includes(8000));
});

test('the card names what your helper is doing', () => {
  const {draftNote} = kit({});
  assert.equal(draftNote({working: true, planning: true}).textContent, 'Your helper is planning the run.');
  assert.equal(draftNote({working: true, planning: false}).textContent, 'Your helper is working on the draft.');
});
