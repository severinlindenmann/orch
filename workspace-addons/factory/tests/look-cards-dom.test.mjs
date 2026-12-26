// Look options at a taste stop (#949) as picture cards, on a tiny DOM. Run: node --test tests/look-cards-dom.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const js = readFileSync(new URL('../src/orch_factory/web/factory.js', import.meta.url), 'utf8');

class Node_ {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.attrs = {}; this.dataset = {}; this.className = ''; this.textContent = ''; this.style = {}; }
  append(...c) { this.children.push(...c); }
  replaceChildren(...c) { this.children = c; }
  replaceWith() {}
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  click() { (this.listeners.click || []).forEach(f => f({})); }
  get classList() { const n = this; return {add: c => { n.className = (n.className + ' ' + c).trim(); }, contains: c => n.className.split(' ').includes(c)}; }
  all(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach(c => c instanceof Node_ && c.all(pred, out)); return out; }
  words() { return [this.textContent, ...this.children.map(c => (c instanceof Node_ ? c.words() : String(c)))].filter(Boolean).join(' '); }
}

// Everything the page defines before the stop page, then lookCards out of the closure. Nothing renders or fetches.
function kit({embedded = true} = {}) {
  const posted = [], opened = [];
  const top = {};
  const win = {
    addEventListener() {}, postMessage: m => posted.push(m),
    UI: {resultOverlay: (items, i) => opened.push([items, i])},
    OrchFrame: {url: u => u + '?f=1', chan: 'c1'},
  };
  win.top = embedded ? top : win;
  win.parent = win;
  const doc = {documentElement: {dataset: {prefix: '/a/factory'}}, getElementById: () => new Node_('div'), createElement: t => new Node_(t), createTextNode: t => t};
  const head = js.slice(js.indexOf("'use strict';") + 13, js.indexOf('  function stopPage('));
  const make = new Function('window', 'document', 'location', 'setTimeout', head + '\nreturn {lookCards, shipWords, waitWords};');
  return {...make(win, doc, {origin: 'http://x', hash: ''}, () => 0), posted, opened};
}

const ORDER = 't_abc1234';
const item = {title: 'Page colour', tag: 'taste', looks: [{title: 'Calm', picture: 'calm.png'}, {title: 'Bold', picture: 's1/bold.png'}, {title: 'Warm', picture: 'warm.png'}]};
const question = {q: 'q7', text: 'Which look for the page?', options: ['Calm', 'Bold', 'Warm'], recommended: null};

test('three looks show as three picture cards that open big', () => {
  const {lookCards, opened} = kit();
  const out = lookCards({id: ORDER, questions: [question]}, item);
  assert.equal(out[0].textContent, 'Pick a look');
  const grid = out[1];
  assert.equal(grid.className, 'decision-shown');
  const shots = grid.children;
  assert.equal(shots.length, 3);
  assert.deepEqual(shots.map(s => s.className), ['decision-shot', 'decision-shot', 'decision-shot']);
  assert.deepEqual(shots.map(s => s.children[1].textContent), ['Look A: Calm', 'Look B: Bold', 'Look C: Warm']);
  const img = shots[1].all(n => n.tag === 'img')[0];
  assert.equal(img.src, '/a/factory/api/order/' + ORDER + '/file/s1/bold.png?f=1');
  assert.equal(img.alt, 'Look B: Bold');
  shots[2].click();
  assert.equal(opened.length, 1);
  assert.equal(opened[0][1], 2);
  assert.deepEqual(opened[0][0].map(x => x.name), ['Look A: Calm', 'Look B: Bold', 'Look C: Warm']);
});

test('Choose a look opens the dashboard question card of the matching question, never answers', () => {
  const {lookCards, posted} = kit();
  const out = lookCards({id: ORDER, questions: [{q: 'q2', options: ['Yes', 'No']}, question]}, item);
  const button = out[2].all(n => n.tag === 'button')[0];
  assert.equal(button.textContent, 'Choose a look');
  assert.ok(!button.className.includes('primary'), 'the stop answer stays the one filled button');
  button.click();
  assert.deepEqual(posted, [{type: 'orch.question', ticket: ORDER, question: 'q7', chan: 'c1'}]);
});

test('without the matching question the cards still show and say how to pick', () => {
  const {lookCards} = kit();
  const out = lookCards({id: ORDER, questions: [{q: 'q2', options: ['Calm', 'Bold']}]}, item);
  assert.equal(out[1].children.length, 3);
  assert.equal(out[2].tag, 'p');
  assert.equal(out[2].textContent, 'Say which look you want when you answer this pause.');
});

test('a bad picture name never becomes an address, and one look alone is no choice', () => {
  const {lookCards} = kit();
  const out = lookCards({id: ORDER, questions: []}, {...item, looks: [{title: 'Calm', picture: '../x.png'}, {title: 'Bold', picture: 'https://e.x/b.png'}]});
  assert.deepEqual(out[1].children.map(c => c.words()), ['Look A: Calm Picture unavailable.', 'Look B: Bold Picture unavailable.']);
  assert.equal(out[1].all(n => n.tag === 'img').length, 0);
  assert.deepEqual(lookCards({id: ORDER}, {...item, looks: [item.looks[0]]}), []);
});

// Exercise the real loading/retry path without a browser, server or helper.
function loadingKit() {
  const view = new Node_('main'), notices = new Node_('aside'), said = new Node_('span');
  notices.contains = child => notices.children.includes(child);
  view.querySelector = () => null;
  view.querySelectorAll = () => [];
  let fail = true;
  const node = (tag, words, cls) => { const n = new Node_(tag); n.textContent = words || ''; n.className = cls || ''; return n; };
  const group = (cls, ...children) => { const n = node('div', '', cls); n.append(...children); return n; };
  const bits = js.slice(js.indexOf('  let titles = new Map()'), js.indexOf("  document.querySelector('.skip-link')"));
  const follow = js.slice(js.indexOf('  async function follow()'), js.indexOf('  setInterval(follow,'));
  const make = new Function('env', `
    const {view, notices, said, node, group, read} = env;
    const location = {hash:'#/'}, document = {visibilityState:'visible'};
    let request = 0, controller, lastHome = null;
    const array = x => x || [], validId = () => true, busy = () => false;
    const heading = title => node('h1', title), theIdea = () => node('p', 'Your idea'), settingsButton = () => [];
    const p = t => node('p', t), card = (title, ...kids) => group('card', heading(title), ...kids);
    const home = () => view.append(node('article', 'Last good page'));
    const showNotices = () => notices.replaceChildren(), placeNow = () => ({}), putBack = () => {};
    ${bits}
    ${follow}
    return {render, follow};
  `);
  const api = make({view, notices, said, node, group, read:async () => {
    if (fail) throw new Error('fixture read failure');
    return {orders:[]};
  }});
  return {...api, view, notices, setFail:v => { fail = v; }};
}

test('W-056: initial failure has one Try again; later failures keep content and recover', async () => {
  const k = loadingKit();
  await k.render();
  const buttons = k.view.all(n => n.tag === 'button');
  assert.deepEqual(buttons.map(b => b.textContent), ['Try again']);
  assert.doesNotMatch(k.view.words(), /Back to Factory|go back/);
  k.setFail(false);
  await buttons[0].listeners.click[0]();
  assert.match(k.view.words(), /Last good page/);
  const kept = k.view.children[0];
  k.setFail(true);
  await k.render(true);
  assert.equal(k.view.children[0], kept);
  assert.equal(k.notices.words(), 'Updating…');
  assert.equal(k.notices.children[0].attrs.role, 'status');
  await k.follow();
  assert.equal(k.notices.children.length, 1, 'one status after repeated failures');
  k.setFail(false);
  await k.follow();
  await new Promise(r => setImmediate(r));
  assert.equal(k.notices.children.length, 0, 'unchanged home data still clears a failed refresh');
  assert.match(k.view.words(), /Last good page/);
});

test('the Put it live page says what Ship it does and how to undo it, other pauses do not (ORCH-5114)', () => {
  const {shipWords} = kit();
  const order = {id: ORDER, proposal: {ship: {does: 'Merges the reviewed page into develop.', undo: 'A revert task.'}}};
  const [box] = shipWords(order, {stage: 'ship'});
  assert.equal(box.words(), 'What putting it live does Merges the reviewed page into develop. Undo: A revert task.');
  assert.deepEqual(shipWords(order, {stage: 'build'}), []);
  assert.deepEqual(shipWords({id: ORDER, proposal: null}, {stage: 'ship'}), []);
});

test('a paused run says so in plain words, never a restart soon or a command (ORCH-5113)', () => {
  const {waitWords} = kit();
  const paused = waitWords({waiting: {kind: 'paused'}});
  assert.equal(paused, 'Automation is paused, so nothing moves on right now. The run goes on by itself when automation is turned on again.');
  assert.equal(waitWords({waiting: {kind: 'you', paused: true, task: 'Form'}}), 'Nothing moves on until you answer · Form and automation is turned on again.');
  assert.match(waitWords({waiting: {kind: 'you'}}), /Your answer moves it on\.$/);
});
