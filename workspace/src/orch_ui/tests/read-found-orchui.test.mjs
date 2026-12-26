// ORCH-5143: bugs in the shared UI library found by reading it. One test per bug; each failed before its fix.
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';

const require = createRequire(import.meta.url);
const read = f => readFileSync(new URL('../static/' + f, import.meta.url), 'utf8');
const tick = () => new Promise(r => setImmediate(r));

// ---- components.js: the Copy buttons -------------------------------------------------------------------------------
function components() {
  const heard = {}, copied = [], said = [];
  const document = {body: {style: {}, dataset: {}}, addEventListener: (t, f) => { (heard[t] ||= []).push(f); },
    querySelector: () => null, querySelectorAll: () => []};
  const window = {};
  vm.runInNewContext(read('components.js'), {window, document, console, setTimeout, clearTimeout, URL, innerHeight: 800,
    location: {href: 'http://127.0.0.1:8790/#settings'}, addEventListener() {}, requestAnimationFrame() {}});
  window.UI.copyText = async v => { copied.push(v); return true; };
  window.UI.toast = (...a) => { said.push(a); };
  // a button with these data-* attributes, as closest() of a real one answers
  const click = async dataset => {
    const attrs = Object.keys(dataset).map(k => 'data-' + k.replace(/[A-Z]/g, c => '-' + c.toLowerCase()));
    const target = {dataset, closest: sel => sel.split(',').some(s => attrs.includes(s.trim().slice(1, -1))) ? target : null};
    heard.click.forEach(f => f({target, preventDefault() {}, stopImmediatePropagation() {}}));
    await tick();
  };
  return {copied, said, click};
}

test('a Copy button for plain words copies exactly those words, not an address made from them', async () => {
  const page = components();
  await page.click({copyText: '/Users/anna/My Workspace'});
  assert.deepEqual(page.copied, ['/Users/anna/My Workspace']);
  assert.equal(page.said[0][0], 'Copied');
  // a link keeps its full address and its own words
  const links = components();
  await links.click({copy: 'samples/sample-notes.md'});
  assert.deepEqual(links.copied, ['http://127.0.0.1:8790/samples/sample-notes.md']);
  assert.equal(links.said[0][0], 'Link copied');
});

// ---- date.js: the calendar -------------------------------------------------------------------------------------------
function calendar() {
  const node = tag => {
    const n = {tag, dataset: {}, attrs: {}, kids: [], parent: null, heard: {}, hidden: false, value: '', open: false,
      get isConnected() { return !!n.parent; },
      setAttribute(k, v) { n.attrs[k] = v; }, replaceChildren() { n.kids = []; },
      append(...c) { c.forEach(x => { x.parent = n; n.kids.push(x); }); },
      remove() { if (n.parent) n.parent.kids = n.parent.kids.filter(x => x !== n); n.parent = null; },
      addEventListener(t, f) { (n.heard[t] ||= []).push(f); }, dispatchEvent() {}, focus() {}, insertAdjacentHTML() {},
      showModal() { n.open = true; }, close() { n.open = false; (n.heard.close || []).forEach(f => f()); }};
    const parts = {};
    n.querySelector = sel => parts[sel] || (parts[sel] = node('part'));
    return n;
  };
  const body = node('body'), document = {createElement: node, body};
  const c = vm.createContext({window: {}, document, Event: function () {}});
  vm.runInContext(read('date.js'), c);
  const pick = () => { const value = node('input'), toggle = node('button'); c.window.UI.date(value, toggle, null, {time: true}); return {value, toggle}; };
  return {body, pick, dialogs: () => body.kids.filter(k => k.tag === 'dialog')};
}

test('two date fields without an id get calendars with their own ids', () => {
  const page = calendar(), a = page.pick(), b = page.pick();
  assert.notEqual(a.toggle.attrs['aria-controls'], b.toggle.attrs['aria-controls']);
  a.toggle.onclick(); b.toggle.onclick();
  const [da, db] = page.dialogs();
  assert.equal(da.id, a.toggle.attrs['aria-controls']);
  assert.equal(db.id, b.toggle.attrs['aria-controls']);
  assert.notEqual(da.querySelector('[data-time]').id, db.querySelector('[data-time]').id);
});

test('a calendar is in the page only while it is open, so a page that draws its date fields again leaves none behind', () => {
  const page = calendar();
  for (let i = 0; i < 3; i++) page.pick();   // three paints of one field
  assert.equal(page.dialogs().length, 0);
  const {toggle} = page.pick();
  toggle.onclick();
  assert.equal(page.dialogs().length, 1);
  assert.equal(page.dialogs()[0].open, true);
  page.dialogs()[0].close();
  assert.equal(page.dialogs().length, 0);
  toggle.onclick();                          // and it opens again
  assert.equal(page.dialogs().length, 1);
});

// ---- question-card-state.js --------------------------------------------------------------------------------------------
const Q = require('../static/question-card-state.js');
const still = {setTimeout: () => 1, clearTimeout() {}, now: () => 0};   // no real timers: nothing keeps the test alive
const memory = () => { const m = new Map(); return {getItem: k => m.get(k) ?? null, setItem: (k, v) => m.set(k, v), removeItem: k => m.delete(k), m}; };

test('taking a listener off twice leaves the other listeners on', () => {
  const card = Q.create({key: 'q', clock: still, send: async () => ({status: 200})});
  const seen = [];
  card.subscribe(s => seen.push(s.phase));
  const off = card.subscribe(() => {});
  off(); off();
  card.reset();
  assert.deepEqual(seen, ['idle']);
});

test('a card that was reset while its answer was on the way stays reset when the reply comes', async () => {
  let reply;
  const storage = memory();
  const card = Q.create({key: 'q', storage, clock: still, send: () => new Promise(r => { reply = r; })});
  assert.ok(card.choose('Yes', {immediate: true}).ok);
  assert.equal(card.getState().phase, 'sending');
  card.reset();
  assert.ok(card.choose('No').ok);            // the next answer waits for its 5 seconds, kept for a reload
  assert.equal(storage.m.size, 1);
  reply({status: 200, who: 'human:anna', via: 'dashboard'});
  await tick();
  assert.equal(card.getState().phase, 'pending');
  assert.equal(card.getState().answer, 'No');
  assert.equal(storage.m.size, 1);
  card.reset();
});

// ---- widgets.js: file sizes ------------------------------------------------------------------------------------------
test('a file just under one MB never reads "1024 KB"', () => {
  const UI = {};
  vm.runInNewContext(read('widgets.js'), {window: {UI, icon: () => ''}, document: {createElement: () => ({})}, setTimeout, clearTimeout, console});
  assert.equal(UI.sizeWords(1048063), '1023 KB');
  assert.equal(UI.sizeWords(1048064), '1.0 MB');
  assert.equal(UI.sizeWords(1048575), '1.0 MB');
  assert.equal(UI.sizeWords(1887436), '1.8 MB');
});
