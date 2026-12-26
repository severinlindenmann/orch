import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const require = createRequire(import.meta.url);

// A tiny DOM and a fake xterm: enough for term.js to build its element, take the bridge's events and hand typed data
// out. The real xterm is clicked in the browser (click-through step 22). innerHTML is recorded so a test can prove
// that nothing goes in as markup.
const markup = [];
class Node_ {
  constructor(tag) {
    this.tag = tag; this.children = []; this.listeners = {}; this.attrs = {}; this.dataset = {}; this.className = '';
    this.hidden = false; this._text = ''; this.parentNode = null;
  }
  set innerHTML(v) { markup.push(v); }
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(''); }
  append(...c) { for (const x of c) { x.parentNode = this; this.children.push(x); } }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  fire(t, e = {}) {
    const ev = Object.assign({preventDefault() { ev.defaultPrevented = true; }, stopPropagation() {}, target: this}, e);
    (this.listeners[t] || []).forEach(f => f(ev));
    return ev;
  }
  click() { this.fire('click'); }
  contains(n) { for (let x = n; x; x = x.parentNode) if (x === this) return true; return false; }
  focus() { globalThis.document.activeElement = this; for (let x = this; x; x = x.parentNode) x.fire('focusin', {target: this}); }
  getContext() { return globalThis.noGL ? null : {}; }
  getBoundingClientRect() { return this.rect || {left: 0, top: 0, width: 0, height: 0}; }
  find(pred) { if (pred(this)) return this; for (const c of this.children) { const r = c.find(pred); if (r) return r; } return null; }
}
const terms = [];
class FakeTerminal {
  constructor(options) { this.options = {...options}; this.cols = options.cols; this.rows = options.rows; this.written = []; this.sizes = []; this.pasted = []; this.sel = ''; this.csi = []; this.parser = {registerCsiHandler: (id, f) => { this.csi.push([id.prefix + id.final, f]); }}; terms.push(this); }
  csiRun(key, params) { return this.csi.filter(([k]) => k === key).map(([, f]) => f(params)).some(Boolean); }
  loadAddon(a) { a.term = this; (this.addons ||= []).push(a); }
  open(host) { this.host = host; this.textarea = new Node_('textarea'); host.append(this.textarea); }
  onData(f) { this.data = f; }
  attachCustomKeyEventHandler(f) { this.keys = f; }
  reset() { this.written = []; }
  refresh(a, b) { this.refreshed = [a, b]; }
  resize(c, r) { this.sizes.push([c, r]); this.cols = c; this.rows = r; }
  write(b) { this.written.push(Buffer.from(b).toString('utf8')); }
  focus() { this.textarea.focus(); }
  paste(t) { this.pasted.push(t); if (!this.options.disableStdin) this.data(t); }
  onSelectionChange(f) { this.selChanged = f; }
  hasSelection() { return !!this.sel; }
  getSelection() { return this.sel; }
  dispose() { this.disposed = true; }
  type(d) { if (!this.options.disableStdin) this.data(d); }  // what xterm does with a key: nothing while stdin is off
  get buffer() { const w = this.written.join('').split('\n'); return {active: {length: w.length, getLine: i => ({translateToString: () => w[i]})}}; }
}
globalThis.window = globalThis;
globalThis.document = {createElement: t => new Node_(t), activeElement: null};
globalThis.Terminal = FakeTerminal;
globalThis.WebglAddon = {WebglAddon: class { onContextLoss(f) { this.lost = f; } dispose() { this.disposed = true; } }};
// fitSize: a size, or a function of the terminal (a box of a set width: fewer columns at a larger font)
globalThis.FitAddon = {FitAddon: class { proposeDimensions() { const z = globalThis.fitSize; return (typeof z === 'function' ? z(this.term) : z) || {cols: 120, rows: 30}; } }};
const copied = [];
Object.defineProperty(globalThis, 'navigator', {value: {clipboard: {writeText: async t => { copied.push(t); }}}, configurable: true});
require('../static/term.js');
const T = window.UI.term;
const byKey = (root, k) => root.find(n => n.attrs['data-key'] === k);
const byClass = (root, c) => root.find(n => String(n.className).split(' ').includes(c));
const wait = ms => new Promise(r => setTimeout(r, ms));
const ESC_GAP = 560;  // a little more than term.js waits for a second Esc
const b64 = s => Buffer.from(s, 'utf8').toString('base64');
const SCREEN = {cols: 80, rows: 24, data: b64('\x1b[31mhello\x1b[0m\r\n$ ')};
function live(opts = {}, allowed = true) {
  const sent = [], sizes = [];
  const ui = T({label: 'ORCH-1', onInput: async d => { sent.push(d); return opts.answer ? opts.answer(d) : {ok: true}; }, onSize: z => sizes.push(z)});
  ui.hello({typing_allowed: allowed});
  ui.screen(SCREEN);
  return {ui, sent, sizes, xt: terms[terms.length - 1]};
}

test('pure parts: what a paste hands over, base64 to bytes, sizes the bridge takes', () => {
  assert.equal(T.pasteText('one line'), 'one line');
  assert.equal(T.pasteText('rm -rf x\n'), 'rm -rf x', 'no Enter at the end (ORCH-2199)');
  assert.equal(T.pasteText('a\r\nb\nc\r\n\n'), 'a\nb\nc', 'line ends inside stay, those at the end go');
  assert.equal(Buffer.from(T.bytes(b64('grün ✓'))).toString('utf8'), 'grün ✓');
  assert.equal(T.bytes('%%%').length, 0);
  assert.deepEqual(T.clamp({cols: 1000, rows: 1}), {cols: 500, rows: 3});
  assert.equal(T.clamp({cols: 0, rows: 5}), null);
});

test('the screen from the bridge is written to the terminal at the helper\'s size, more bytes follow', () => {
  const {ui, xt} = live();
  assert.equal(ui.el.dataset.state, 'live');
  assert.deepEqual(xt.sizes, [[80, 24]]);
  assert.match(xt.written.join(''), /hello/);
  ui.write(b64(' more'));
  assert.match(xt.written.join(''), /\$  more$/);
  ui.size({cols: 100, rows: 30});
  assert.deepEqual(xt.sizes.at(-1), [100, 30]);
  assert.equal(xt.options.disableStdin, true, 'a terminal starts with no input');
  assert.equal(markup.length, 0);
});

test('ORCH-2199: no switch; a click into the screen types there, a drag only selects, Esc twice stops', async () => {
  const {ui, sent, xt} = live();
  assert.equal(ui.el.dataset.typing, 'off');
  assert.equal(byClass(ui.el, 'term-sw'), null, 'no Let me type switch');
  assert.equal(byClass(ui.el, 'term-say').hidden, true, 'no explaining line while watching');
  xt.type('x');
  await wait(40);
  assert.deepEqual(sent, [], 'keys before a click send nothing');
  const screen = byClass(ui.el, 'term-screen');
  screen.fire('pointerdown', {button: 0, clientX: 10, clientY: 10});
  screen.fire('pointerup', {clientX: 60, clientY: 30});
  assert.equal(ui.typing(), false, 'a drag selects, it does not start typing');
  screen.fire('pointerdown', {button: 0, clientX: 10, clientY: 10});
  screen.fire('pointerup', {clientX: 11, clientY: 10});
  assert.equal(ui.typing(), true, 'a click types');
  assert.equal(xt.options.disableStdin, false);
  assert.equal(byKey(ui.el, 'term-type').getAttribute('aria-pressed'), 'true', 'the keyboard icon is lit');
  xt.type('l'); xt.type('s'); xt.type('\r');
  await wait(40);
  assert.deepEqual(sent, ['ls\r'], 'typed data goes out in one request');
  assert.equal(xt.keys({type: 'keydown', key: 'Tab', shiftKey: true, preventDefault() {}}), true, 'Shift+Tab goes to the helper');
  assert.equal(ui.typing(), true);
  const esc = {type: 'keydown', key: 'Escape', preventDefault() {}};
  assert.equal(xt.keys(esc), false);
  await wait(ESC_GAP);
  assert.deepEqual(sent.at(-1), '\x1b', 'one Esc goes to the helper a moment later');
  assert.equal(ui.typing(), true);
  xt.keys(esc); xt.keys(esc);
  assert.equal(ui.typing(), false, 'Esc twice stops typing');
  await wait(ESC_GAP);
  assert.equal(sent.filter(x => x === '\x1b').length, 1, 'the two Escs that stopped typing are not sent');
  assert.equal(xt.options.disableStdin, true);
  assert.equal(xt.keys({type: 'keydown', key: 'Enter', preventDefault() {}}), false);
  assert.equal(ui.typing(), true, 'Enter on the screen types there too (the keyboard way in)');
});

const escAt = timeStamp => ({type: 'keydown', key: 'Escape', timeStamp, preventDefault() {}});
const busy = ms => { const end = Date.now() + ms; while (Date.now() < end) { /* the page stalls: no timer, no key */ } };
function typingNow() { const l = live(); l.ui.setTyping(true); return l; }

test('ORCH-6130: Esc twice stops typing when a busy page handles the second press late', async () => {
  const {ui, sent, xt} = typingNow();
  const t = performance.now();
  xt.keys(escAt(t));
  busy(ESC_GAP);
  xt.keys(escAt(t + 80));
  assert.equal(ui.typing(), false, 'pressed 80 ms apart, however late the page got to it');
  await wait(ESC_GAP);
  assert.deepEqual(sent, [], 'the helper gets no Esc');
});

test('ORCH-6130: the wait for a second Esc ran out in a stall: a second press already there still only stops typing', async () => {
  const {ui, sent, xt} = typingNow();
  const t = performance.now();
  xt.keys(escAt(t));
  const second = new Promise(r => setTimeout(() => { xt.keys(escAt(t + 80)); r(); }, ESC_GAP - 30));  // due after term.js' own timer
  busy(ESC_GAP);
  await second;
  assert.equal(ui.typing(), false);
  await wait(60);
  assert.deepEqual(sent, [], 'the helper gets no Esc');
});

test('ORCH-6130: two Escs pressed far apart but handled together are both the helper\'s', async () => {
  const {ui, sent, xt} = typingNow();
  const t = performance.now();
  xt.keys(escAt(t));
  xt.keys(escAt(t + ESC_GAP));
  await wait(ESC_GAP);
  assert.equal(ui.typing(), true);
  assert.equal(sent.join(''), '\x1b\x1b', 'the first press is not lost');
});

test('Ctrl+C or Cmd+C with a selection copies it and is not sent; without a selection Ctrl+C goes to the helper', () => {
  const {ui, xt} = live();
  ui.setTyping(true);
  xt.sel = 'hello';
  assert.equal(xt.keys({type: 'keydown', key: 'c', ctrlKey: true, preventDefault() {}}), false);
  assert.equal(xt.keys({type: 'keydown', key: 'c', metaKey: true, preventDefault() {}}), false);
  assert.deepEqual(copied.slice(-2), ['hello', 'hello']);
  xt.sel = '';
  assert.equal(xt.keys({type: 'keydown', key: 'c', ctrlKey: true, preventDefault() {}}), true);
  assert.equal(xt.keys({type: 'keydown', key: 'v', metaKey: true, preventDefault() {}}), false, 'Cmd keys stay with the browser');
});

test('Copy copies the selection, or the whole screen', async () => {
  const {ui, xt} = live();
  xt.sel = '';
  byKey(ui.el, 'term-copy').click();
  await wait(5);
  assert.match(copied.at(-1), /hello/);
  xt.sel = 'ell';
  byKey(ui.el, 'term-copy').click();
  await wait(5);
  assert.equal(copied.at(-1), 'ell');
});

test('typing stays off when the workspace setting is off, and a refused request turns it off', async () => {
  const off = live({}, false);
  assert.equal(byKey(off.ui.el, 'term-type').hidden, true);
  off.ui.setTyping(true);
  assert.equal(off.ui.typing(), false);
  assert.match(byClass(off.ui.el, 'term-say').textContent, /typing is off/);
  const {ui, xt} = live({answer: () => ({ok: false, status: 403, text: 'Sign in to type here.'})});
  ui.setTyping(true);
  xt.type('a');
  await wait(40);
  assert.equal(ui.typing(), false);
  assert.equal(byKey(ui.el, 'term-type').hidden, true, 'no keyboard icon once the server said no');
});

test('ORCH-3977: off a Mac Ctrl+V and Ctrl+Shift+V paste (left to the browser); Ctrl+Shift+C is never a stop; on a Mac Ctrl+V stays the helper\'s', () => {
  const {ui, xt} = live();
  ui.setTyping(true);
  xt.sel = '';
  const key = (k, o = {}) => xt.keys({type: 'keydown', key: k, ctrlKey: true, preventDefault() { throw new Error('the browser paste must not be stopped'); }, ...o});
  navigator.platform = 'Win32';
  try {
    assert.equal(key('v'), false, 'Ctrl+V goes to the browser, which pastes');
    assert.equal(key('V', {shiftKey: true}), false, 'Ctrl+Shift+V too');
    assert.equal(key('C', {shiftKey: true}), false, 'Ctrl+Shift+C with nothing selected is not sent as Ctrl+C');
    assert.equal(key('c'), true, 'plain Ctrl+C still stops the helper');
    navigator.platform = 'MacIntel';
    assert.equal(key('v'), true, 'on a Mac Cmd+V pastes; Ctrl+V is a key for the program');
  } finally { delete navigator.platform; }
  // the paste the browser then fires goes in as one block
  const p = ui.el.fire('paste', {target: xt.textarea, clipboardData: {getData: () => 'git status'}});
  assert.ok(p.defaultPrevented);
});

test('ORCH-2199: a paste goes in as one block without a question and never presses Enter by itself', async () => {
  const {ui, sent, xt} = live();
  const p = ui.el.fire('paste', {target: xt.textarea, clipboardData: {getData: () => 'echo hi\nrm x\n'}});
  assert.ok(p.defaultPrevented);
  assert.equal(byClass(ui.el, 'term-ask'), null, 'no paste question');
  assert.equal(ui.typing(), true, 'a paste into the screen types there');
  await wait(40);
  assert.deepEqual(xt.pasted, ['echo hi\nrm x']);
  assert.deepEqual(sent, ['echo hi\nrm x'], 'the last line end is dropped');
});

test('nothing typed before typing was turned off goes out later', async () => {
  let release;
  const {ui, sent, xt} = live({answer: () => (sent.length === 1 ? new Promise(r => { release = () => r({ok: true}); }) : {ok: true})});
  ui.setTyping(true);
  xt.type('a');
  ui.setTyping(false);
  await wait(40);
  assert.deepEqual(sent, [], 'data still waiting is dropped');
  ui.setTyping(true);
  xt.type('b');
  await wait(40);
  assert.deepEqual(sent, ['b']);
  xt.type('rm -rf x\r');  // waits behind the first request
  ui.setTyping(false); ui.setTyping(true);
  release();
  await wait(40);
  assert.deepEqual(sent, ['b'], 'nothing from before the off and on went out');
});

test('the size: sent while typing when the box differs, never while watching or after typing stopped', async () => {
  const {ui, sizes} = live();
  ui.setTyping(true); ui.setTyping(false);
  await wait(20);
  assert.deepEqual(sizes, [], 'nothing went out while watching');
  ui.setTyping(true);
  await wait(20);
  assert.deepEqual(sizes, [{cols: 120, rows: 30}]);
  globalThis.fitSize = {cols: 80, rows: 24};
  ui.setTyping(false); ui.setTyping(true);
  await wait(20);
  assert.equal(sizes.length, 1, 'the same size as the helper\'s is not sent');
  delete globalThis.fitSize;
});

test('the screen closing ends typing and says so; no screen says why; no xterm says so', () => {
  const {ui} = live();
  ui.setTyping(true);
  ui.end('none');
  assert.equal(ui.typing(), false);
  assert.equal(ui.el.dataset.state, 'ended');
  const p = ui.el.find(n => n.tag === 'p' && String(n.className).includes('term-state'));
  assert.match(p.textContent, /closed/);
  const none = T({label: 'ORCH-2'});
  none.end('oneshot');
  assert.equal(none.el.dataset.state, 'oneshot');
  const saved = globalThis.Terminal;
  globalThis.Terminal = undefined;
  const gl = T({label: 'ORCH-3'});
  gl.hello({typing_allowed: true}); gl.screen(SCREEN);
  assert.equal(gl.el.dataset.state, 'nogl');
  globalThis.Terminal = saved;
});

// ORCH-2204: WebGL off, failing or lost: the normal renderer draws the screen, its rules copied into a CSSOM sheet
test('without WebGL the terminal still opens, drawn by the normal renderer', () => {
  globalThis.noGL = true;
  const n = terms.length;
  const {ui, xt} = live();
  assert.equal(ui.el.dataset.state, 'live');
  assert.equal(ui.el.dataset.renderer, 'dom');
  assert.equal(terms.length, n + 1);
  assert.ok(!xt.addons?.some(a => a.onContextLoss), 'no WebGL addon loaded');
  assert.match(xt.written.join(''), /hello/);
  delete globalThis.noGL;
});

test('a WebGL addon that fails opens the normal renderer instead', () => {
  const Saved = globalThis.WebglAddon;
  globalThis.WebglAddon = {WebglAddon: class { onContextLoss() { throw new Error('no context'); } }};
  const {ui} = live();
  assert.equal(ui.el.dataset.state, 'live');
  assert.equal(ui.el.dataset.renderer, 'dom');
  globalThis.WebglAddon = Saved;
});

// ORCH-3959: the browser takes a WebGL drawing back (16 per page, sleep/wake, a graphics switch). The terminal kept
// waiting for a new screen that never came: an empty box for good. Now it keeps its screen and draws on with the
// normal renderer at once, and the helper's later output still reaches it.
test('a lost WebGL context keeps the screen and draws on with the normal renderer', () => {
  const {ui, xt} = live();
  assert.equal(ui.el.dataset.renderer, undefined);
  const gl = xt.addons.find(a => a.lost);
  gl.lost();
  assert.equal(gl.disposed, true, 'the WebGL renderer is let go');
  assert.notEqual(xt.disposed, true, 'the terminal and its screen stay');
  assert.equal(ui.el.dataset.state, 'live');
  assert.equal(ui.el.dataset.renderer, 'dom');
  assert.deepEqual(xt.refreshed, [0, xt.rows - 1], 'the screen is drawn again at once');
  ui.write(b64('more from the helper'));
  assert.match(xt.written.join(''), /hello[\s\S]*more from the helper/);
});

test('a lost WebGL context that cannot switch renderer asks for the whole screen again', () => {
  let stale = 0;
  const ui = T({label: 'ORCH-1', onStale: () => { stale++; }});
  ui.hello({typing_allowed: true});
  ui.screen(SCREEN);
  const xt = terms[terms.length - 1];
  const gl = xt.addons.find(a => a.lost);
  gl.dispose = () => { throw new Error('gone'); };
  gl.lost();
  assert.equal(stale, 1, 'the page is asked for a new screen');
  assert.equal(xt.disposed, true);
  ui.screen(SCREEN);
  assert.equal(ui.el.dataset.state, 'live');
  assert.equal(ui.el.dataset.renderer, 'dom');
});

test('domSheet copies the renderer\'s blocked style elements into an adopted sheet and follows changes', async () => {
  class Sheet { replaceSync(t) { this.text = t; } }
  const els = [{textContent: '.a{color:red}'}, {textContent: '.b{width:9px}'}];
  const host = {querySelectorAll: () => els};
  const doc = {adoptedStyleSheets: ['page']};
  const savedSheet = globalThis.CSSStyleSheet, savedMO = globalThis.MutationObserver;
  let fire = null;
  globalThis.CSSStyleSheet = Sheet;
  globalThis.MutationObserver = class { constructor(f) { fire = f; } observe() {} disconnect() { this.off = true; } };
  const stop = T.domSheet(host, doc);
  assert.equal(doc.adoptedStyleSheets.length, 2);
  const sheet = doc.adoptedStyleSheets[1];
  assert.equal(sheet.text, '.a{color:red}\n.b{width:9px}');
  els[1].textContent = '.b{width:10px}';
  fire();
  assert.match(sheet.text, /width:10px/);
  stop();
  assert.deepEqual(doc.adoptedStyleSheets, ['page']);
  assert.equal(typeof T.domSheet({querySelectorAll: () => []}, {}), 'function', 'no adoptedStyleSheets: nothing to do');
  globalThis.CSSStyleSheet = savedSheet; globalThis.MutationObserver = savedMO;
});

test('a redraw gives the keyboard back to the screen while typing, never away from another field', () => {
  const {ui, xt} = live();
  ui.setTyping(true);
  assert.equal(document.activeElement, xt.textarea);
  document.activeElement = null;  // the pane was drawn again
  ui.back();
  assert.equal(document.activeElement, xt.textarea);
  const other = new Node_('textarea');
  document.activeElement = other;
  ui.back();
  assert.equal(document.activeElement, other);
});

test('links from a program open only http and https, without the page behind them', () => {
  const {xt} = live();
  const opened = [];
  globalThis.open = (...a) => opened.push(a);
  xt.options.linkHandler.activate({}, 'javascript:alert(1)');
  xt.options.linkHandler.activate({}, 'file:///etc/passwd');
  xt.options.linkHandler.activate({}, 'https://example.com/a');
  assert.deepEqual(opened, [['https://example.com/a', '_blank', 'noopener,noreferrer']]);
  assert.equal(xt.options.linkHandler.allowNonHttpProtocols, false);
});

test('reconnecting: typing stops, the last screen stays, typing needs a new hello and the person again', () => {
  const {ui, xt} = live();
  ui.setTyping(true);
  ui.show('loading');
  assert.equal(ui.typing(), false);
  assert.equal(xt.options.disableStdin, true);
  assert.equal(ui.el.find(n => String(n.className) === 'term-screen').hidden, false, 'the last screen stays in view');
  assert.match(byClass(ui.el, 'term-say').textContent, /Connecting/);
  ui.setTyping(true);
  assert.equal(ui.typing(), false, 'no typing before the new stream is there');
  ui.hello({typing_allowed: true}); ui.screen(SCREEN);
  assert.equal(ui.typing(), false, 'the switch stays off until the person turns it on');
  ui.setTyping(true);
  assert.equal(ui.typing(), true);
});

test('a long paste is cut between letters, never inside one; sizes are numbers only', async () => {
  const {ui, sent, xt} = live();
  ui.setTyping(true);
  xt.type('a'.repeat(59999) + '😀' + 'b');
  await wait(60);
  assert.equal(sent.length, 2);
  assert.equal(sent[0].length, 59999);
  assert.ok(sent[1].startsWith('😀'));
  assert.equal(T.clamp({cols: Infinity, rows: 5}), null);
  assert.equal(T.clamp({cols: '80', rows: 24}), null);
  assert.equal(T.clamp({cols: true, rows: 24}), null);
});

test('a size that did not go out is tried again', async () => {
  const sizes = [];
  const ui = T({label: 'ORCH-9', onInput: async () => ({ok: true}), onSize: z => { sizes.push(z); return Promise.resolve({ok: sizes.length > 1}); }});
  ui.hello({typing_allowed: true}); ui.screen(SCREEN);
  ui.setTyping(true);
  await wait(20);
  ui.setTyping(false); ui.setTyping(true);
  await wait(20);
  assert.equal(sizes.length, 2, 'the failed size was sent again');
});

test('a paste never carries control characters: no early end of the bracketed paste, no Ctrl+C inside', () => {
  assert.equal(T.cleanPaste('ok\x1b[201~rm -rf x\x03\tend\r\n'), 'ok[201~rm -rf x\tend\r\n');
  const {ui, xt} = live();
  ui.setTyping(true);
  const p = ui.el.fire('paste', {target: xt.textarea, clipboardData: {getData: () => 'a\x1b[201~b'}});
  assert.ok(p.defaultPrevented, 'the browser\'s own paste never reaches xterm');
  assert.equal(xt.pasted.at(-1), 'a[201~b');
});

test('a plain terminal says this terminal, not the helper', () => {
  const ui = T({label: 'Plain terminal', plain: true, onInput: async () => ({ok: true})});
  ui.hello({typing_allowed: true}); ui.screen(SCREEN); ui.setTyping(true);
  assert.match(byKey(ui.el, 'term-type').getAttribute('title'), /into this terminal/);
});

test('ORCH-2199: Copy says what it copies; a page can put the tools in its own header', () => {
  const {ui, xt} = live();
  const copy = byKey(ui.el, 'term-copy');
  assert.equal(copy.textContent, 'Copy all');
  xt.sel = 'ell'; xt.selChanged?.();
  assert.equal(copy.textContent, 'Copy selection');
  const out = T({label: 'ORCH-1', toolsOut: true});
  assert.equal(byClass(out.el, 'term-bar'), null, 'no row on top of the screen');
  assert.ok(byKey(out.tools, 'term-copy'), 'the tools are handed to the page');
});

test('Copy gives the lines without the spaces a program pads them with, wrapped lines joined (ORCH-885)', async () => {
  assert.equal(T.plainText([{text: 'one   '}, {text: 'two\t  '}, {text: ''}, {text: '   '}]), 'one\ntwo');
  assert.equal(T.plainText([{text: 'a long li'}, {text: 'ne   ', wrapped: true}, {text: '  indented'}]), 'a long line\n  indented');
  assert.equal(T.plainText([{text: 'hello '}, {text: 'world   ', wrapped: true}]), 'hello world', 'a space at the wrap stays');
  const {ui, xt} = live();
  ui.write(b64('\r\npadded' + ' '.repeat(70)));
  xt.sel = '';
  byKey(ui.el, 'term-copy').click();
  await wait(5);
  assert.ok(!/ \n| $/.test(copied.at(-1)), 'no line ends in spaces');
  assert.match(copied.at(-1), /padded$/);
  xt.sel = 'one   \ntwo  ';
  byKey(ui.el, 'term-copy').click();
  await wait(5);
  assert.equal(copied.at(-1), 'one\ntwo', 'a selection loses its trailing spaces too');
});

test('ORCH-2955: a selection copies the same clean text by button, key and the browser copy', async () => {
  assert.equal(T.cleanSelection('    field names.  \n\n    next line   \n      deeper\n'), 'field names.\n\nnext line\n  deeper');
  assert.equal(T.cleanSelection('a\n  b'), 'a\n  b', 'no shared indent, nothing cut');
  const {ui, xt} = live();
  xt.sel = '   one  \n   two   ';
  byKey(ui.el, 'term-copy').click();
  await wait(5);
  assert.equal(copied.at(-1), 'one\ntwo');
  assert.equal(xt.keys({type: 'keydown', key: 'c', ctrlKey: true, preventDefault() {}}), false);
  await wait(5);
  assert.equal(copied.at(-1), 'one\ntwo', 'Ctrl+C gives the button text');
  let set = null, stopped = false;
  const ev = {clipboardData: {setData: (k, v) => { set = [k, v]; }}, preventDefault() { stopped = true; }};
  (ui.el.listeners.copy || []).forEach(f => f(ev));
  assert.deepEqual(set, ['text/plain', 'one\ntwo']);
  assert.ok(stopped);
});

test('while watching the box follows the newest line and the cursor (ORCH-882)', () => {
  // a 24-row screen at 16 px a row in a box 200 px tall (the pane under a page): the box scrolls so row 23 shows
  assert.equal(T.followTop({cursorRow: 23, lastRow: 20, rowPx: 16, pad: 8, view: 200, height: 400}), 200);
  // a shell with its prompt on row 2: the top stays in view
  assert.equal(T.followTop({cursorRow: 2, lastRow: 2, rowPx: 16, pad: 8, view: 200, height: 400}), 0);
  // a menu below the cursor: the last row with text counts
  assert.equal(T.followTop({cursorRow: 3, lastRow: 18, rowPx: 16, pad: 0, view: 200, height: 400}), 104);
  // the screen fits: no scroll; never past the end
  assert.equal(T.followTop({cursorRow: 23, lastRow: 23, rowPx: 16, pad: 8, view: 500, height: 500}), 0);
  assert.equal(T.followTop({cursorRow: 299, lastRow: 0, rowPx: 16, pad: 8, view: 200, height: 400}), 200);
});

test('watching fits the helper\'s whole width in the box with a smaller font; typing draws the page font (ORCH-1758)', () => {
  // pure: 120 columns fit at 13 px, the screen has 150: 10.4 px, in half pixels down; never above the page font or under 11 (W-002)
  assert.equal(T.fitFont({base: 13, cur: 13, fitCols: 120, cols: 135}), 11.5);
  assert.equal(T.fitFont({base: 13, cur: 13, fitCols: 120, cols: 150}), 11, '10.4 px would fit, but text never goes under 11 px');
  assert.equal(T.fitFont({base: 13, cur: 10, fitCols: 200, cols: 150}), 13);
  assert.equal(T.fitFont({base: 13, cur: 13, fitCols: 40, cols: 300}), 11);
  assert.equal(T.MIN_FONT, 11);
  assert.equal(T.fitFont({base: 13, min: 13, cur: 13, fitCols: 40, cols: 300}), 13, 'your own terminal keeps the page font');
  assert.equal(T.fitFont({base: 13, cur: 13, fitCols: 0, cols: 150}), 13);
  // a box 960 px wide; a cell is 0.6 of the font size, rounded up to whole pixels like xterm does
  globalThis.fitSize = t => ({cols: Math.floor(960 / Math.ceil(t.options.fontSize * 0.6)), rows: 30});
  try {
    const {ui, xt} = live({}, false);  // typing is off in Settings: this page never sizes the helper's screen
    assert.equal(xt.options.fontSize, 13, 'an 80-column screen fits at the page font');
    ui.size({cols: 130, rows: 40});
    assert.ok(xt.options.fontSize < 13, 'a wider screen is drawn smaller');
    assert.ok(globalThis.fitSize(xt).cols >= 130, 'and its whole width fits: ' + xt.options.fontSize);
    assert.equal(xt.cols, 130, 'drawn at the helper\'s own columns while they fit');
    ui.size({cols: 600, rows: 40});
    assert.equal(xt.options.fontSize, 13, 'a screen too wide even at 11 px is drawn at the page font (W-002 improve)');
    assert.equal(xt.cols, globalThis.fitSize(xt).cols, 'and wraps at the box\'s width: never wider than its pane');
    assert.ok(xt.cols < 600);
    ui.size({cols: 100, rows: 40});
    assert.equal(xt.cols, 100, 'a screen that fits again is drawn at its own columns');
    // your own terminal (plain) is never drawn smaller than the page font: it wraps at the box at 13 px
    const mine = T({label: 'Plain terminal', plain: true, onInput: async () => ({ok: true})});
    mine.hello({typing_allowed: false});
    mine.screen({cols: 600, rows: 40, data: b64('wide')});
    const own = terms[terms.length - 1];
    assert.equal(own.options.fontSize, 13);
    assert.equal(own.cols, globalThis.fitSize(own).cols, 'wrapped at the box');
  } finally { delete globalThis.fitSize; }
});

test('W-002 improve: the box size goes out again after a reconnect, and when the page is looked at again', async () => {
  globalThis.fitSize = t => ({cols: Math.floor(960 / Math.ceil(t.options.fontSize * 0.6)), rows: Math.floor(468 / (t.options.fontSize * 1.2))});
  const listeners = {}, docListeners = {};
  const addW = globalThis.addEventListener, remW = globalThis.removeEventListener;
  globalThis.addEventListener = (t, f) => { (listeners[t] ||= []).push(f); };
  globalThis.removeEventListener = (t, f) => { listeners[t] = (listeners[t] || []).filter(x => x !== f); };
  document.addEventListener = (t, f) => { (docListeners[t] ||= []).push(f); };
  document.removeEventListener = (t, f) => { docListeners[t] = (docListeners[t] || []).filter(x => x !== f); };
  try {
    const sizes = [];
    const ui = T({label: 'ORCH-1', onInput: async () => ({ok: true}), onSize: z => { sizes.push(z); return {ok: true}; }});
    ui.hello({typing_allowed: true});
    ui.screen({cols: 200, rows: 50, data: b64('wide')});
    await wait(5);
    assert.equal(sizes.length, 1);
    ui.size(sizes[0]);
    const xt = terms[terms.length - 1];
    assert.equal(xt.cols, sizes[0].cols, 'the helper took the box size');
    // the stream drops (the dashboard restarted) and the helper is back at its own 200 x 50: the new stream's hello
    // and screen send the same box size again (it was dropped as "already sent" before W-002 improve)
    ui.show('loading');
    ui.hello({typing_allowed: true});
    ui.screen({cols: 200, rows: 50, data: b64('back')});
    assert.ok(xt.cols < 200, 'until then it wraps at the box');
    await wait(5);
    assert.equal(sizes.length, 2, 'the box size went out again after the reconnect');
    assert.deepEqual(sizes[1], sizes[0]);
    ui.size(sizes[1]);
    // another page (another tab) set its size; this page is looked at again: it sends its own box size
    ui.size({cols: 160, rows: 45});
    assert.equal(sizes.length, 2, 'a size from another page is drawn here, nothing sent yet');
    (listeners.focus || []).forEach(f => f());
    await wait(5);
    assert.equal(sizes.length, 3, 'focus sends this page\'s box size');
    ui.size(sizes[2]);
    ui.size({cols: 160, rows: 45});
    document.visibilityState = 'hidden';
    (docListeners.visibilitychange || []).forEach(f => f());
    await wait(5);
    assert.equal(sizes.length, 3, 'a hidden tab sends nothing');
    document.visibilityState = 'visible';
    (docListeners.visibilitychange || []).forEach(f => f());
    await wait(5);
    assert.equal(sizes.length, 4, 'a tab shown again sends its box size');
    ui.dispose();
    assert.equal((listeners.focus || []).length, 0, 'dispose lets go of the window');
    assert.equal((docListeners.visibilitychange || []).length, 0);
  } finally {
    delete globalThis.fitSize; delete document.visibilityState; delete document.addEventListener; delete document.removeEventListener;
    globalThis.addEventListener = addW; globalThis.removeEventListener = remW;
  }
});

test('watching sizes the helper\'s screen to the box when typing is allowed and no other page types (ORCH-1758)', async () => {
  // a box 960 px wide; a cell is 0.6 of the font size, rounded up to whole pixels like xterm does
  globalThis.fitSize = t => ({cols: Math.floor(960 / Math.ceil(t.options.fontSize * 0.6)), rows: Math.floor(468 / (t.options.fontSize * 1.2))});
  const fonts = [];
  try {
    const sizes = [], answers = [];
    const ui = T({label: 'ORCH-1', onInput: async () => ({ok: true}), onSize: z => { sizes.push(z); return answers.shift() || {ok: true}; }});
    ui.hello({typing_allowed: true});
    ui.screen({cols: 200, rows: 50, data: b64('wide')});  // the helper's own 200-column screen
    const xt = terms[terms.length - 1];
    const opts = xt.options; let f = opts.fontSize;
    Object.defineProperty(opts, 'fontSize', {get: () => f, set: v => { f = v; fonts.push(v); }, configurable: true});
    assert.equal(opts.fontSize, 13, 'too wide even at 11 px: the page font (W-002 improve)');
    assert.equal(xt.cols, 120, 'wrapped at the box until the helper takes the box size');
    await wait(5);
    assert.equal(sizes.length, 1, 'the box size goes to the helper while watching');
    assert.ok(Math.abs(sizes[0].cols - 120) <= 5 && sizes[0].rows >= 28, 'the columns at the page font: ' + JSON.stringify(sizes[0]));
    assert.deepEqual(fonts, [], 'measuring never changes the font (no flicker)');
    ui.size(sizes[0]);  // the bridge answers with the new size
    assert.equal(opts.fontSize, 13, 'the screen of the box size is drawn at the page font');
    assert.ok(globalThis.fitSize(xt).cols >= sizes[0].cols, 'and fits');
    ui.screen({cols: sizes[0].cols, rows: sizes[0].rows, data: b64('again')});  // sent again after a gap
    ui.typingBy('other');  // another page types: its size wins, this one draws smaller and sends nothing
    ui.size({cols: 200, rows: 50});
    assert.equal(xt.cols, 120, 'drawn wrapped at the box');
    ui.size({cols: 130, rows: 50});
    assert.ok(opts.fontSize < 13, 'a screen a little wider is drawn smaller');
    assert.equal(xt.cols, 130, 'whole, not wrapped');
    await wait(5);
    assert.equal(sizes.length, 1, 'no size after a screen sent again, none while another page types');
    ui.typingBy('none');  // nobody types: this page sizes the window again
    await wait(5);
    assert.equal(sizes.length, 2);
    answers.push({ok: false, status: 403, text: 'Typing is off'});
    ui.size({cols: 150, rows: 40});
    ui.typingBy('none');
    await wait(5);
    assert.equal(sizes.length, 3);
    ui.size({cols: 130, rows: 40});
    ui.typingBy('none');
    await wait(5);
    assert.equal(sizes.length, 3, 'after a refusal (typing off in Settings) no more sizes until the next hello');
    assert.ok(globalThis.fitSize(xt).cols >= 130, 'drawn smaller to fit instead');
    ui.hello({typing_allowed: true});
    ui.setTyping(true);
    assert.equal(opts.fontSize, 13, 'typing draws the page font');
    await wait(5);
    assert.deepEqual(sizes.at(-1), {cols: 120, rows: 30}, 'and sends the box size');
  } finally { delete globalThis.fitSize; }
});

test('ORCH-2461: watch only (typing off in Settings) still sizes the helper\'s screen to the box, so lines do not wrap', async () => {
  // a 40 % pane: 576 px wide; a 200-column screen does not fit even at 11 px and wrapped at the pane before
  globalThis.fitSize = t => ({cols: Math.floor(576 / Math.ceil(t.options.fontSize * 0.6)), rows: Math.floor(468 / (t.options.fontSize * 1.2))});
  try {
    const sizes = [], answers = [];
    const ui = T({label: 'ORCH-1', onInput: async () => ({ok: true}), onSize: z => { sizes.push(z); return answers.shift() || {ok: true}; }});
    ui.hello({typing_allowed: false});
    ui.screen({cols: 200, rows: 50, data: b64('wide')});
    const xt = terms[terms.length - 1];
    await wait(5);
    assert.equal(ui.typing(), false, 'watching only');
    assert.equal(sizes.length, 1, 'the box size goes to the helper also with typing off');
    assert.deepEqual(sizes[0], {cols: 72, rows: 30});
    ui.size(sizes[0]);  // the bridge answers with the new size
    assert.equal(xt.cols, 72, 'the helper\'s whole screen fits the pane: nothing wraps');
    assert.equal(xt.options.fontSize, 13, 'at the page font');
    ui.typingBy('other');  // another page types: its size wins, this one sends nothing
    ui.size({cols: 90, rows: 30});
    await wait(5);
    assert.equal(sizes.length, 1);
    answers.push({ok: false, status: 403, text: 'Sign in to type here.'});
    ui.typingBy('none');
    await wait(5);
    assert.equal(sizes.length, 2);
    ui.size({cols: 100, rows: 30});
    ui.typingBy('none');
    await wait(5);
    assert.equal(sizes.length, 2, 'a refused size (no sign-in) is not sent again until the next hello');
  } finally { delete globalThis.fitSize; }
});

test('another page takes the typing: this one goes back to watching and says so; Let me type takes it back (ORCH-883)', () => {
  const turned = [];
  const ui = T({label: 'ORCH-1', onInput: async () => ({ok: true}), onTyping: (on, byOther) => turned.push([on, byOther])});
  ui.hello({typing_allowed: true});
  ui.screen(SCREEN);
  ui.setTyping(true);
  assert.equal(ui.typing(), true);
  ui.typingBy('you');
  assert.equal(ui.typing(), true, 'its own claim changes nothing');
  ui.typingBy('other');
  assert.equal(ui.typing(), false);
  assert.match(byClass(ui.el, 'term-say').textContent, /Another page is typing/);
  assert.deepEqual(turned, [[true, false], [false, true]]);
  byKey(ui.el, 'term-type').click();
  assert.equal(ui.typing(), true);
  assert.match(byKey(ui.el, 'term-type').getAttribute('title'), /^Typing/);
  ui.setTyping(false);
  ui.typingBy('none');
  assert.equal(byClass(ui.el, 'term-say').hidden, true, 'nothing to say while watching');
});

test('ORCH-1600: with typing off, Turn typing on leads to the switch in Settings; it hides once typing is allowed', () => {
  const ui = T({label: 'ORCH-1', settingsHref: '#settings/addons/focus', onInput: async () => ({ok: true}), onSize: () => {}});
  ui.hello({typing_allowed: false});
  ui.screen(SCREEN);
  const a = byKey(ui.el, 'term-settings');
  assert.equal(a.hidden, false);
  assert.equal(a.getAttribute('href'), '#settings/addons/focus');
  assert.equal(byClass(ui.el, 'term-say').textContent, 'Watch only');  // said once: the link says the rest
  ui.hello({typing_allowed: true});
  assert.equal(a.hidden, true);
  assert.equal(byKey(live().ui.el, 'term-settings'), null);  // no address given: no link
});

test('ORCH-1695: no screen is one line and one next step: the bar does not say it again, the box shrinks', () => {
  const steps = [];
  const ui = T({label: 'ORCH-4', next: {text: 'Show the chat', attrs: {'data-live-view': 'chat'}, run: s => steps.push(s)}});
  ui.end('none');
  const bar = byClass(ui.el, 'term-bar'), go = byKey(ui.el, 'term-next');
  const note = ui.el.find(n => n.tag === 'p' && String(n.className).includes('term-state'));
  assert.equal(note.hidden, false);
  assert.equal(note.textContent, T.WORDS.none);
  assert.equal(bar.hidden, true, 'the same line is not said twice');
  assert.equal(ui.el.dataset.note, '');
  assert.equal(go.hidden, false);
  assert.equal(go.textContent, 'Show the chat');
  assert.equal(go.getAttribute('data-live-view'), 'chat');
  go.click();
  assert.deepEqual(steps, ['none']);
  ui.hello({typing_allowed: true}); ui.screen(SCREEN);
  assert.equal(bar.hidden, false);
  assert.equal(go.hidden, true);
  assert.equal(ui.el.dataset.note, undefined);
  const plain = T({label: 'Plain terminal', plain: true});
  plain.end('none');
  assert.equal(plain.el.find(n => n.tag === 'p' && String(n.className).includes('term-state')).textContent, 'This terminal is not running right now.');
  assert.equal(byKey(plain.el, 'term-next'), null, 'no next step given: no button');
});

test('ORCH-3594: a program asking for the mouse (tmux mouse on) never stops a drag from selecting', async () => {
  assert.deepEqual(T.mouseSplit([1000, [1006], 25]), {mouse: [1000, 1006], rest: [25]});
  assert.equal(T.wheelSeq(true, 3, 4, true), '\x1b[<64;3;4M');
  assert.equal(T.wheelSeq(false, 1, 1, false), '\x1b[M' + String.fromCharCode(97, 33, 33));
  assert.equal(T.wheelSeq(false, 2, 5, false, true), '\x1b[97;2;5M', 'urxvt (1015)');
  const {ui, sent, xt} = live();
  assert.equal(xt.csiRun('?h', [1000]), true, 'the mouse mode is kept from xterm');
  assert.equal(xt.csiRun('?h', [1006]), true);
  assert.equal(xt.csiRun('?h', [25]), false, 'other modes go to xterm as before');
  const before = xt.written.length;
  assert.equal(xt.csiRun('?h', [1002, 2004]), false, 'a mixed line is set by xterm in its place (screen order kept)');
  assert.equal(xt.written.slice(before).join(''), '\x1b[?1002l', 'and the mouse goes off again right after');
  assert.equal(xt.csiRun('?l', [1002]), false, 'our own off line reaches xterm');
  assert.equal(xt.csiRun('?l', [1002]), true, 'the program\'s own off line is kept from xterm again');
  assert.equal(xt.csiRun('?h', [1002]), true);
  // watching: a wheel turn scrolls the box, nothing goes to the helper
  const host = byClass(ui.el, 'term-host');
  host.rect = {left: 0, top: 0, width: 800, height: 240};
  const screen = byClass(ui.el, 'term-screen');
  let ev = screen.fire('wheel', {deltaY: -10, clientX: 25, clientY: 15});
  assert.ok(!ev.defaultPrevented);
  ui.setTyping(true);
  ev = screen.fire('wheel', {deltaY: -1, deltaMode: 1, clientX: 25, clientY: 15});
  assert.ok(ev.defaultPrevented, 'typing: the wheel goes to the program that asked for the mouse');
  ev = screen.fire('wheel', {deltaY: -10, ctrlKey: true, clientX: 25, clientY: 15});
  assert.ok(!ev.defaultPrevented, 'Ctrl+wheel (a pinch zoom) stays with the browser');
  screen.fire('wheel', {deltaY: -20, clientX: 25, clientY: 15});  // pixels: 20 px at 10 px a row, 3 lines a step
  await wait(60);
  assert.ok(sent.join('').includes('\x1b[<64;3;2M'), JSON.stringify(sent));
  assert.equal(xt.csiRun('?l', [1000, 1002, 1006]), true);
  ev = screen.fire('wheel', {deltaY: 10, clientX: 25, clientY: 15});
  assert.ok(!ev.defaultPrevented, 'mouse off again: the box scrolls');
  ui.setTyping(false);
});

test('ORCH-3594: Cmd+C and Copy work on a plain http address (no navigator.clipboard)', async () => {
  const doc = globalThis.document, nav = globalThis.navigator;
  const docListeners = {}, board = [];
  globalThis.document = Object.assign(Object.create(doc), {
    addEventListener: (t, f) => { (docListeners[t] ||= []).push(f); },
    removeEventListener: (t, f) => { docListeners[t] = (docListeners[t] || []).filter(x => x !== f); },
    execCommand: cmd => {
      if (cmd !== 'copy') return false;
      const ev = {clipboardData: {setData: (k, v) => board.push([k, v])}, preventDefault() {}, stopImmediatePropagation() {}};
      (docListeners.copy || []).slice().forEach(f => f(ev));
      return true;
    },
  });
  Object.defineProperty(globalThis, 'navigator', {value: {}, configurable: true});  // http: no Clipboard API
  try {
    const {ui, xt} = live();
    xt.sel = '  https://example.test/a  ';
    let prevented = false;
    assert.equal(xt.keys({type: 'keydown', key: 'c', metaKey: true, preventDefault() { prevented = true; }}), false);
    assert.ok(prevented);
    assert.deepEqual(board.at(-1), ['text/plain', 'https://example.test/a']);
    await wait(5);
    assert.equal(byKey(ui.el, 'term-copy').textContent, 'Copied');
    xt.sel = '';
    byKey(ui.el, 'term-copy').click();
    await wait(5);
    assert.match(board.at(-1)[1], /hello/);
    assert.equal((docListeners.copy || []).length, 0, 'the copy listener goes again');
  } finally {
    globalThis.document = doc;
    Object.defineProperty(globalThis, 'navigator', {value: nav, configurable: true});
  }
});

// ORCH-4294: the grey loading lines never stay for good, and no box stays empty
const noteOf = ui => ui.el.find(n => n.tag === 'p' && String(n.className).includes('term-state'));
const skelOf = ui => ui.el.find(n => String(n.className) === 'term-state');
test('ORCH-4294: waiting for the first screen longer than LATE_MS replaces the grey lines with a word', async () => {
  const ui = T({label: 'ORCH-5'});
  assert.equal(skelOf(ui).hidden, false);
  assert.equal(noteOf(ui).hidden, true);
  await wait(T.LATE_MS + 300);
  assert.equal(skelOf(ui).hidden, true);
  assert.equal(noteOf(ui).hidden, false);
  assert.equal(noteOf(ui).textContent, T.WORDS.late);
  ui.dispose();
});
test('ORCH-4294: held back by the limit of open screens says so', () => {
  const ui = T({label: 'ORCH-6'});
  ui.show('held');
  assert.equal(noteOf(ui).hidden, false);
  assert.equal(noteOf(ui).textContent, T.WORDS.held);
  assert.equal(skelOf(ui).hidden, true);
  ui.dispose();
});
test('ORCH-4294: a refused stream with no screen drawn yet says so (it was an empty box), a kept screen stays', () => {
  const ui = T({label: 'ORCH-7'});
  ui.show('error');
  assert.equal(noteOf(ui).hidden, false);
  assert.equal(noteOf(ui).textContent, T.WORDS.errorNone);
  const {ui: kept} = live();
  kept.show('error');
  assert.equal(noteOf(kept).hidden, true, 'the last screen stays while it reconnects');
});

test('a press outside stops typing, and the keyboard icon keeps its place until the button is up', async () => {
  const on = {};  // the header buttons beside the icon moved under the mouse, so one click on Chat did nothing
  document.addEventListener = (t, f) => { (on[t] ||= []).push(f); };
  document.removeEventListener = (t, f) => { on[t] = (on[t] || []).filter(x => x !== f); };
  const fire = (t, target) => [...(on[t] || [])].forEach(f => f({target}));
  try {
    const {ui, sent, xt} = live();
    const icon = byKey(ui.tools, 'term-type') || byKey(ui.el, 'term-type'), chat = new Node_('button');
    for (const end of ['pointerup', 'pointercancel']) {
      ui.setTyping(true);
      assert.equal(icon.hidden, false);
      fire('pointerdown', chat);
      assert.equal(ui.typing(), false, 'typing stops with the press');
      xt.type('x');
      assert.equal(icon.hidden, false, 'nothing in the header moves while the button is down');
      assert.equal(icon.getAttribute('aria-pressed'), 'false');
      fire(end, chat);
      await wait(120);
      assert.equal(icon.hidden, true, 'gone after the click');
    }
    assert.deepEqual(sent, [], 'no key went out after the press');
    ui.setTyping(true);
    fire('pointerdown', chat);
    ui.dispose();
    assert.deepEqual(Object.values(on).flat(), [], 'nothing stays behind on the page');
  } finally { delete document.addEventListener; delete document.removeEventListener; }
});
