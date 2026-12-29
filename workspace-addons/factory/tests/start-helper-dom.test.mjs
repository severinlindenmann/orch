// Start helper on an order whose helper stopped before the first draft (ORCH-5051), on a tiny DOM.
// Run: node --test tests/start-helper-dom.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const js = readFileSync(new URL('../src/orch_factory/web/factory.js', import.meta.url), 'utf8');

class Node_ {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.attrs = {}; this.dataset = {}; this.className = ''; this.textContent = ''; this.style = {}; }
  append(...c) { this.children.push(...c); }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  click() { return Promise.all((this.listeners.click || []).map(f => f({}))); }
  get classList() { return {add() {}}; }
  all(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach(c => c instanceof Node_ && c.all(pred, out)); return out; }
  words() { return [this.hidden ? '' : this.textContent, ...this.children.map(c => (c instanceof Node_ ? c.words() : String(c)))].filter(Boolean).join(' '); }
}

const ORDER = 't_abc1234';
// `after`: the dashboard answers that many milliseconds later, on a fake clock that `advance` moves.
function kit({embedded = true, answer, after = 0} = {}) {
  const posted = [], hear = [], later = [], timers = [];
  let now = 0;
  const advance = ms => {
    for (const end = now + ms; ;) {
      const next = timers.filter(t => t.at <= end).sort((a, b) => a.at - b.at)[0];
      if (!next) { now = end; return; }
      timers.splice(timers.indexOf(next), 1); now = next.at; next.f();
    }
  };
  const tell = m => hear.forEach(f => f({source: win, origin: 'http://x', data: {id: m.id, ...answer}}));
  const win = {addEventListener: (t, f) => { if (t === 'message') hear.push(f); }, OrchFrame: {url: u => u, chan: 'c1'}};
  win.parent = win;
  win.top = embedded ? {} : win;
  win.postMessage = m => { posted.push(m); if (after) timers.push({at: now + after, f: () => tell(m)}); else tell(m); };
  const doc = {documentElement: {dataset: {prefix: '/a/factory'}}, getElementById: () => new Node_('div'), createElement: t => new Node_(t), createTextNode: t => t};
  const head = js.slice(js.indexOf("'use strict';") + 13, js.indexOf('  function stopPage('));
  const make = new Function('window', 'document', 'location', 'setTimeout', 'clearTimeout', 'render', head + '\nreturn {draftState: o => group(\'stack\', ...draftState(o))};');
  const drawn = [];
  const {draftState} = make(win, doc, {origin: 'http://x', hash: ''}, (f, ms) => { const t = {at: now + ms, f}; if (ms === 8000) later.push(f); else timers.push(t); return t; },
    t => { if (timers.includes(t)) timers.splice(timers.indexOf(t), 1); }, quiet => drawn.push(quiet));
  return {draftState, posted, later, drawn, advance};
}
const buttons = n => n.all(x => x.tag === 'button');

test('an order whose helper ended without a draft says so and one click starts the helper', async () => {
  const k = kit({answer: {type: 'orch.run.done', ticket: ORDER, queued: false}});
  const box = k.draftState({id: ORDER, phase: 'draft', needs_helper: true, working: false});
  assert.match(box.words(), /No helper is working on the first draft\. Start your helper to go on\./);
  assert.deepEqual(buttons(box).map(b => b.textContent), ['Start helper']);
  await buttons(box)[0].click();
  assert.equal(k.posted.length, 1);
  assert.equal(k.posted[0].type, 'orch.run');
  assert.equal(k.posted[0].ticket, ORDER);
  assert.match(box.words(), /Your helper is starting\./);
  assert.equal(buttons(box)[0].disabled, true);
  k.later.forEach(f => f());
  assert.deepEqual(k.drawn, [true]);  // read again without a loading frame
});

test('a start that is refused says why and can be pressed again; one in line says so', async () => {
  let k = kit({answer: {type: 'orch.run.failed', error: 'The workspace is paused.'}});
  let box = k.draftState({id: ORDER, needs_helper: true});
  await buttons(box)[0].click();
  assert.match(box.words(), /The workspace is paused\./);
  assert.equal(buttons(box)[0].disabled, false);
  k = kit({answer: {type: 'orch.run.done', ticket: ORDER, queued: true}});
  box = k.draftState({id: ORDER, needs_helper: true});
  await buttons(box)[0].click();
  assert.match(box.words(), /waits in line for a free place/);
});

// ORCH-5398: the dashboard gives the start 180 seconds (a slow computer waits for the copy step's lock); the page
// gave up after 120 and threw the later answer away.
test('a start the dashboard answers after 170 seconds is never called failed, and then says it is starting', async () => {
  const tick = () => new Promise(r => setImmediate(r));
  const k = kit({answer: {type: 'orch.run.done', ticket: ORDER, queued: false}, after: 170000});
  const box = k.draftState({id: ORDER, needs_helper: true});
  const clicked = buttons(box)[0].click();
  for (let s = 0; s < 169; s += 1) {
    k.advance(1000); await tick();
    assert.doesNotMatch(box.words(), /did not start/);
    assert.match(box.words(), /Starting your helper…/);
    assert.equal(buttons(box)[0].disabled, true);
  }
  k.advance(1000); await clicked;
  assert.match(box.words(), /Your helper is starting\./);
  assert.doesNotMatch(box.words(), /did not start/);
  assert.equal(k.posted.length, 1);
});

test('a slow start that fails still says why, and a dashboard that never answers ends with Try again', async () => {
  let k = kit({answer: {type: 'orch.run.failed', error: 'No place is free for a helper.'}, after: 170000});
  let box = k.draftState({id: ORDER, needs_helper: true});
  let clicked = buttons(box)[0].click();
  k.advance(170000); await clicked;
  assert.match(box.words(), /No place is free for a helper\./);
  assert.equal(buttons(box)[0].disabled, false);
  k = kit({answer: {type: 'orch.other'}, after: 1});  // an older dashboard: no answer the page knows
  box = k.draftState({id: ORDER, needs_helper: true});
  clicked = buttons(box)[0].click();
  k.advance(180000);
  assert.doesNotMatch(box.words(), /did not start/);  // not before the dashboard's own 180 seconds are over
  k.advance(60000); await clicked;
  assert.match(box.words(), /Your helper did not start\. Try again\./);
  assert.equal(buttons(box)[0].disabled, false);
});

test('a working or waiting helper has no button, and outside the dashboard the ticket is linked', () => {
  const k = kit();
  for (const o of [{working: true}, {working: false}]) assert.equal(buttons(k.draftState({id: ORDER, needs_helper: false, ...o})).length, 0);
  const out = kit({embedded: false}).draftState({id: ORDER, needs_helper: true});
  assert.equal(buttons(out).length, 0);
  assert.match(out.words(), /Open the ticket/);
});

test('the home card, the order page and the draft page all use it', () => {
  assert.equal(js.match(/draftState\(o, orderLink\(o\)\)|draftState\(order[,)]/g).length, 3);
});
