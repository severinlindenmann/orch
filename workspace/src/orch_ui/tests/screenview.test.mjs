import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const require = createRequire(import.meta.url);

// Just enough of a page for screenview.js; innerHTML would show site or helper text used as markup.
class Node_ {
  constructor(tag) { this.tag = tag; this.children = []; this.l = {}; this.attrs = {}; this.dataset = {}; this.className = ''; this.style = {}; this.hidden = false; this._t = ''; this.classList = {toggle() {}}; }
  set innerHTML(v) { throw new Error('markup: ' + v); }
  set textContent(v) { this._t = String(v); this.children = []; }
  get textContent() { return this._t + this.children.map(c => typeof c === 'string' ? c : c.textContent).join(''); }
  append(...c) { this.children.push(...c); }
  replaceChildren(...c) { this._t = ''; this.children = c; }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(t, f) { (this.l[t] ||= []).push(f); }
  emit(t, e) { for (const f of this.l[t] || []) f(e); }
  querySelector(tag) { return this.children.find(c => c.tag === tag) || null; }
  contains(n) { return n === this || this.children.some(c => typeof c !== 'string' && c.contains(n)); }
  focus() { this.focused = true; }
}
globalThis.window = {};
globalThis.document = {createElement: t => new Node_(t)};
const timers = [];
globalThis.setTimeout = (f, ms) => timers.push({f, ms});
globalThis.clearTimeout = () => {};
const screenView = require('../static/screenview.js');
const all = (n, tag) => typeof n === 'string' ? [] : [...(n.tag === tag ? [n] : []), ...n.children.flatMap(c => all(c, tag))];
const press = (v, words) => { const b = all(v.el, 'button').find(x => x.textContent === words); assert.ok(b, words); b.emit('click', {}); };
const settle = async () => { for (let i = 0; i < 6; i += 1) await Promise.resolve(); };

function setup() {
  const links = [], keys = [], shown = [];
  class RFB {
    constructor(_el, ch) { this.l = {}; this.ch = ch; shown.push(this); ch.onmessage = () => {}; }
    addEventListener(t, f) { this.l[t] = f; }
    sendKey(...k) { keys.push(k); }
    focus() {} disconnect() {}
  }
  const v = screenView({load: async () => ({RFB}), onHide() {}, connect: (mode, move, on) => {
    const link = {mode, move, on, acts: [], send() {}, act: async (...a) => { link.acts.push(a); return {ok: true}; }, close() { link.closed = true; }};
    links.push(link); return link;
  }});
  const live = async state => { await settle(); const l = links.at(-1); l.on.data(new Uint8Array([1])); shown.at(-1).l.connect(); if (state) l.on.control(state); return l; };
  return {v, links, keys, shown, live};
}

test('it opens to watch, without input; Control opens a second view that types and fills the window', async () => {
  const {v, links, shown, live} = setup();
  assert.match(v.el.textContent, /Connecting to the browser/);
  await live({state: 'helper', epoch: 1});
  assert.equal(links[0].mode, 'watch');
  assert.equal(shown[0].viewOnly, true);
  assert.match(v.el.textContent, /You are watching\. Nothing you press reaches the browser\./);
  let told = 0;
  shown[0].ch.onclose = () => { told += 1; };
  shown[0].ch.close(); shown[0].ch.close();
  press(v, 'Control');
  assert.equal(links[0].closed, true);
  await live({state: 'person', epoch: 3, mine: true});
  assert.deepEqual([links[1].mode, links[1].move, shown[1].viewOnly, v.el.dataset.full], ['control', false, false, 'true']);
  assert.equal(told, 1, 'noVNC hears once that its channel closed');
  assert.match(v.el.textContent, /Your sign-in stays, and helpers can use it\./);
  press(v, 'Give back');
  assert.deepEqual(links[1].acts, [['give', 3]]);
  links[1].on.end({why: ''});
  await live({state: 'helper', epoch: 4});
  assert.equal(links[2].mode, 'watch');
  assert.equal(v.el.dataset.full, undefined);
});

test('control on another page moves only by Control here; a closed page leaves Give back and Control again', async () => {
  const {v, links, live} = setup();
  const l = await live({state: 'person', epoch: 3, mine: false});
  assert.match(v.el.textContent, /You have control on another page\./);
  l.on.control({state: 'paused', epoch: 4, mine: false});
  assert.match(v.el.textContent, /The helpers still wait\./);
  press(v, 'Give back');
  assert.deepEqual(l.acts, [['give', 4]]);
  l.on.control({state: 'person', epoch: 5, mine: false});
  press(v, 'Control here');
  await settle();
  assert.deepEqual([links.at(-1).mode, links.at(-1).move], ['control', true]);
});

test('a refused control watches again; an ended watch says why and tries again', async () => {
  const {v, links, live} = setup();
  await live({state: 'helper', epoch: 1});
  press(v, 'Control');
  await settle();
  links.at(-1).on.end({why: 'The browser did not get ready for you. Try again.'});
  const l = await live({state: 'helper', epoch: 1});
  assert.equal(l.mode, 'watch');
  l.on.end({why: 'No browser is open.'});
  assert.match(v.el.textContent, /No browser is open\./);
  assert.equal(v.el.dataset.state, 'ended');
  const t = timers.at(-1);
  assert.equal(t.ms, 1000);
  t.f();
  await settle();
  assert.equal(links.at(-1).mode, 'watch');
  v.dispose();
  assert.equal(links.at(-1).closed, true);
});

test('in control: F6 leaves, a paste is typed without Ctrl, while watching no key goes anywhere', async () => {
  const {v, keys, live} = setup();
  await live({state: 'helper', epoch: 1});
  const paste = {preventDefault() {}, clipboardData: {getData: () => 'pä€\n'}};
  v.el.emit('paste', paste);
  assert.deepEqual(keys, []);
  let kept = 0;
  const pic = v.el.children[1].children[0], letter = (target, more) => v.el.emit('keydown', {key: 'n', target, stopImmediatePropagation() { kept += 1; }, ...more});
  letter(pic);
  assert.equal(kept, 1, 'a letter on the picture runs no shortcut of the page');
  letter(v.el.children[0]); letter(pic, {ctrlKey: true});
  assert.equal(kept, 1, 'the page keeps its own keys everywhere else');
  press(v, 'Control');
  await live({state: 'person', epoch: 2, mine: true});
  let stopped = 0;
  const key = (key, more) => v.el.emit('keydown', {key, preventDefault() {}, stopImmediatePropagation() { stopped += 1; }, ...more});
  key('a');
  assert.equal(stopped, 0);
  key('F6');
  key('v', {ctrlKey: true});
  assert.equal(stopped, 2);
  assert.equal(all(v.el, 'button').find(b => b.textContent === 'Give back').focused, true);
  v.el.emit('paste', paste);
  const up = keys.filter(k => k[2] === false), typed = keys.filter(k => k.length === 1).map(k => k[0]);
  assert.ok(up.some(k => k[0] === 0xFFE3));
  assert.deepEqual(typed, [0x70, 0xE4, 0x01000000 | 0x20AC, 0xFF0D]);
});

test('the phone keyboard: what went and what came', () => {
  assert.deepEqual(screenView.typed('ab', 'abc'), {back: 0, text: 'c'});
  assert.deepEqual(screenView.typed('helo', 'hello'), {back: 1, text: 'lo'});
  assert.deepEqual(screenView.typed('ab', 'a'), {back: 1, text: ''});
});

test('a helper that asks shows its words as text', () => {
  const p = screenView.paint('watch', 'live', {state: 'helper', asking: '<b>Please sign in</b>'});
  assert.equal(p.line, '<b>Please sign in</b>');
  assert.deepEqual(p.acts, [['Take control', 'primary', 'control']]);
});

test('a Mac watching: no noVNC, nothing is sent, pictures are drawn and go with the view', async () => {
  const drawn = [];
  globalThis.createImageBitmap = async () => ({width: 640, height: 400, close() {}});
  Node_.prototype.getContext = () => ({drawImage: (...a) => drawn.push(a)});
  const links = [];
  const v = screenView({pictures: true, load: async () => { throw new Error('noVNC is not loaded'); }, connect: (mode, move, on) => {
    const link = {mode, on, sent: [], send: b => link.sent.push(b), act: async () => ({ok: true}), close() { link.closed = true; }};
    links.push(link); return link;
  }});
  await settle();
  assert.equal(links[0].mode, 'watch');
  assert.deepEqual(all(v.el, 'button').map(b => b.textContent), ['Watch', 'Control']);
  links[0].on.picture(new Uint8Array([0xff, 0xd8]));
  await settle();
  const pic = v.el.children[1].children[0];
  assert.deepEqual([drawn.length, pic.children[0].tag, pic.children[0].width, v.el.dataset.state], [1, 'canvas', 640, 'live']);
  assert.match(v.el.textContent, /You are watching\. Nothing you press reaches the browser\./);
  links[0].on.picture(new Uint8Array(0));
  assert.match(v.el.textContent, /No page is open in the browser right now\./);
  assert.deepEqual([pic.children.length, v.el.children[1].hidden], [0, true]);
  links[0].on.picture(new Uint8Array([0xff, 0xd8]));
  await settle();
  assert.equal(v.el.children[1].hidden, false);
  links[0].on.end({why: 'You are signed out.'});
  assert.equal(pic.children.length, 0, 'no picture stays after the view ends');
  assert.deepEqual(links[0].sent, []);
  // a picture still being decoded when the view changes never holds up the next view's first one
  let late;
  globalThis.createImageBitmap = () => new Promise(done => { late = done; });
  timers.at(-1).f();
  await settle();
  links[1].on.picture(new Uint8Array([1]));
  links[1].on.end({why: ''});
  timers.at(-1).f();
  await settle();
  globalThis.createImageBitmap = async () => ({width: 320, height: 200, close() {}});
  links[2].on.picture(new Uint8Array([2]));
  late({width: 640, height: 400, close() {}});
  await settle();
  assert.equal(pic.children[0].width, 320);
  v.dispose();
});

test('a Mac in control: clicks and keys go up as lines of JSON for the page shown; a list is drawn and picked', async () => {
  globalThis.createImageBitmap = async () => ({width: 1000, height: 500, close() {}});
  Node_.prototype.getContext = () => ({drawImage() {}});
  Node_.prototype.getBoundingClientRect = () => ({left: 0, top: 0, width: 500, height: 250});
  const links = [];
  const v = screenView({pictures: true, connect: (mode, move, on) => {
    const link = {mode, on, sent: [], send: b => link.sent.push(JSON.parse(new TextDecoder().decode(b))), act: async () => ({ok: true}), close() {}};
    links.push(link); return link;
  }});
  await settle();
  press(v, 'Control');
  await settle();
  const l = links.at(-1), screen = v.el.children[1], pic = screen.children[0], field = screen.children[1], list = screen.children[2];
  assert.equal(l.mode, 'control');
  l.on.page({tabs: [{id: 'A', site: 'example.com', title: 'Sign in'}], front: 'A'});
  l.on.page({shown: 'A'});
  l.on.picture(new Uint8Array([1]));
  await settle();
  l.on.control({state: 'person', epoch: 2, mine: true});
  assert.equal(v.el.dataset.full, 'true');
  assert.match(v.el.textContent, /example\.comSign in/);
  const ev = more => ({button: 0, detail: 1, clientX: 100, clientY: 50, preventDefault() {}, stopImmediatePropagation() {}, ...more});
  pic.emit('mousedown', ev()); pic.emit('mouseup', ev());
  assert.deepEqual(l.sent.map(b => [b.at, b.w, b.h]), [['A', 1000, 500], ['A', 1000, 500]]);
  assert.deepEqual(l.sent.flatMap(b => b.events).map(e => [e.t, e.x, e.y, e.button]), [['down', 200, 100, 'left'], ['up', 200, 100, 'left']]);
  l.sent.length = 0;
  v.el.emit('keydown', ev({key: 'Enter', target: field}));
  v.el.emit('keydown', ev({key: 'a', metaKey: true, target: field}));
  v.el.emit('keydown', ev({key: 'q', target: field}));  // a letter arrives as the text it makes
  field.value = 'q'; field.emit('input', {});
  v.el.emit('paste', {preventDefault() {}, target: field, clipboardData: {getData: () => 'pä€'}});
  assert.deepEqual(l.sent.flatMap(b => b.events).map(e => [e.t, e.type || '', e.key || e.text]),
    [['key', 'down', 'Enter'], ['key', 'up', 'Enter'], ['key', 'down', 'a'], ['key', 'up', 'a'], ['text', '', 'q'], ['paste', '', 'pä€']]);
  assert.equal(field.value.includes('q'), false, 'what was typed does not stay in the page');
  l.sent.length = 0;
  l.on.page({pick: {id: 7, selected: 0, options: [{label: '<i>CH</i>', group: 'Europe'}, {label: 'Japan', off: true}]}});
  assert.equal(list.hidden, false);
  assert.match(list.textContent, /Europe<i>CH<\/i>Japan/);
  all(list, 'button')[0].emit('click', {});
  assert.deepEqual(l.sent.map(b => b.events), [[{t: 'pick', id: 7, index: 0}]]);
  assert.equal(list.hidden, true);
  // another page in front: nothing goes to it, or follows from before, until its own picture is drawn
  let clock = 1000;
  const realNow = Date.now;
  Date.now = () => clock;
  l.sent.length = 0;
  pic.emit('mousemove', ev());
  l.on.page({tabs: [{id: 'A', site: 'example.com', title: 'Sign in'}, {id: 'B', site: '', title: ''}], front: 'B'});
  timers.at(-1).f();
  const enter = () => v.el.emit('keydown', ev({key: 'Enter', target: field}));
  clock += 5000;
  enter();
  l.on.picture(new Uint8Array([2]));  // still a picture of A, on its way
  await settle();
  enter();
  assert.deepEqual(l.sent, []);
  assert.match(v.el.textContent, /No web address/);
  l.on.page({shown: 'B'});
  l.on.picture(new Uint8Array([3]));
  await settle();
  enter();
  assert.deepEqual(l.sent, []);  // it came up by itself
  clock += 800;
  enter();
  assert.equal(l.sent[0].at, 'B');
  // one that comes up by itself also waits a moment after its picture
  l.sent.length = 0;
  l.on.page({tabs: [{id: 'B', site: '', title: ''}, {id: 'C', site: 'accounts.example', title: ''}], front: 'C'});
  l.on.page({shown: 'C'});
  clock += 5000;  // a slow picture: the moment counts from when it is drawn, not from when it was announced
  l.on.picture(new Uint8Array([4]));
  await settle();
  enter();
  assert.deepEqual(l.sent, []);
  clock += 800;
  enter();
  assert.equal(l.sent[0].at, 'C');
  Date.now = realNow;
  l.on.page({closed: 'dialog'});
  assert.match(v.el.textContent, /The site showed a pop-up box\. It was closed\./);
  v.dispose();
});
