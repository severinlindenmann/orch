// ORCH-555: components.js menus() gives menuitem roles only inside a real menu. A pop that is not a menu (the Start
// choice is a group, Triage is a dialog) keeps its buttons as buttons, also when it is drawn with its body already in it
// (a redraw while open), and its trigger does not announce a menu.
import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const require = createRequire(import.meta.url);

// A tiny DOM: enough selectors for menus() (tag, .class, tag.class, tag[attr], [attr=value], comma lists).
class N {
  constructor(tag, cls = '', attrs = {}) { Object.assign(this, {tagName: tag.toUpperCase(), className: cls, attrs: {...attrs}, children: [], parent: null, dataset: {}, listeners: {}, open: false, disabled: false}); }
  append(...c) { c.forEach(x => { x.parent = this; this.children.push(x); }); return this; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  hasAttribute(k) { return k in this.attrs; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  getClientRects() { return [1]; }
  one(sel) {
    return sel.split(',').some(s => {
      const m = /^([a-z]*)(?:\.([\w-]+))?(?:\[([\w-]+)(?:=([\w-]+))?\])?$/.exec(s.trim());
      if (!m) throw new Error('selector not handled: ' + s);
      const [, tag, cls, attr, val] = m;
      return (!tag || this.tagName === tag.toUpperCase()) && (!cls || this.className.split(' ').includes(cls))
        && (!attr || (attr in this.attrs && (val == null || this.attrs[attr] === val)));
    });
  }
  matches(sel) { return this.one(sel); }
  querySelectorAll(sel) { const out = []; const walk = n => n.children.forEach(c => { if (c.one(sel)) out.push(c); walk(c); }); walk(this); return out; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  contains(n) { for (; n; n = n.parent) if (n === this) return true; return false; }
  get parentElement() { return this.parent; }
}

function load() {
  const body = new N('body');
  let ready = null, observed = null;
  const onDoc = {};
  globalThis.window = {};
  globalThis.document = Object.assign(body, {body, activeElement: null, addEventListener(t, f) { if (t === 'DOMContentLoaded') ready = f; else (onDoc[t] ||= []).push(f); }});
  globalThis.MutationObserver = class { constructor(f) { observed = f; } observe() {} };
  delete require.cache[require.resolve('../static/components.js')];
  require('../static/components.js');
  ready();
  return {body, redraw: () => observed(), press: target => onDoc.pointerdown.forEach(f => f({target}))};
}

const pop = (cls, attrs, ...buttons) => new N('div', cls, attrs).append(...buttons.map(b => new N('button', '', {'aria-label': b})));
const details = (...kids) => new N('details', 'menu').append(new N('summary'), ...kids);

test('a pop with no role becomes a menu and its buttons menuitems', () => {
  const {body, redraw} = load();
  const d = details(pop('menu-pop', {}, 'Stop', 'Move'));
  body.append(d);
  redraw();
  assert.equal(d.children[1].getAttribute('role'), 'menu');
  assert.deepEqual(d.children[1].children.map(b => b.getAttribute('role')), ['menuitem', 'menuitem']);
  assert.equal(d.children[0].getAttribute('aria-haspopup'), 'menu');
});

test('a details that is itself the menu still gets menuitems', () => {
  const {body, redraw} = load();
  const d = new N('details', 'dropdown').append(new N('summary'), new N('button'));
  body.append(d);
  redraw();
  assert.equal(d.children[1].getAttribute('role'), 'menuitem');
});

test('the Start choice (a group) drawn with its body already in it keeps its buttons and announces no menu', () => {
  const {body, redraw} = load();
  const d = details(pop('menu-pop start-pop', {role: 'group'}, 'Fresh start on ORCH-12', 'Claude Code'));
  d.open = true;
  body.append(d);
  redraw();
  assert.deepEqual(d.children[1].children.map(b => b.getAttribute('role')), [null, null]);
  assert.equal(d.children[0].hasAttribute('aria-haspopup'), false);
});

test('a dialog pop keeps its buttons and its trigger says dialog', () => {
  const {body, redraw} = load();
  const d = details(pop('menu-pop', {role: 'dialog'}, 'Start triage'));
  body.append(d);
  redraw();
  assert.equal(d.children[1].children[0].getAttribute('role'), null);
  assert.equal(d.children[0].getAttribute('aria-haspopup'), 'dialog');
});

test('focus that leaves an open menu (Tab) closes it; focus moving inside keeps it open', () => {
  const {body, redraw} = load();
  const d = details(pop('menu-pop', {}, 'Stop', 'Move'));
  const outside = new N('button');
  body.append(d, outside);
  redraw();
  const leave = to => d.listeners.focusout.forEach(f => f({relatedTarget: to}));
  d.open = true;
  leave(d.children[1].children[1]);
  assert.equal(d.open, true);
  leave(null); // the window lost focus: the menu stays as it was
  assert.equal(d.open, true);
  leave(outside);
  assert.equal(d.open, false);
});

// ORCH-5362: the Start button's choice sits in a ticket row's menu. Opening it closed the row's menu (and so itself).
const nested = () => {
  const {body, redraw, press} = load();
  const inner = details(pop('menu-pop start-pop', {role: 'group'}, 'Fresh start'));
  const outer = details(new N('div', 'menu-pop').append(inner, new N('button')));
  const other = details(pop('menu-pop', {}, 'Stop')), outside = new N('button');
  body.append(outer, other, outside);
  redraw();
  const set = (d, open) => { d.open = open; d.listeners.toggle.forEach(f => f()); };
  return {inner, outer, other, outside, press, set};
};

test('a menu that opens inside an open menu leaves that one open', () => {
  const {inner, outer, set} = nested();
  set(outer, true);
  set(inner, true);
  assert.equal(outer.open, true, 'the menu around it closed');
  assert.equal(inner.open, true);
});

test('with a menu open in a menu: a press outside closes both, a press in the outer one only the inner', () => {
  const {inner, outer, outside, press, set} = nested();
  set(outer, true);
  set(inner, true);
  press(outer.children[1].children[1]);
  assert.deepEqual([outer.open, inner.open], [true, false]);
  set(inner, false);
  press(outside);
  assert.equal(outer.open, false, 'the outer menu stayed open after the inner one closed');
  set(outer, true);
  set(inner, true);
  press(outside);
  assert.deepEqual([outer.open, inner.open], [false, false]);
});

test('closing the outer menu closes the one inside; another menu that opens closes both', () => {
  const {inner, outer, other, set} = nested();
  set(outer, true);
  set(inner, true);
  set(outer, false);
  assert.equal(inner.open, false);
  set(outer, true);
  set(inner, true);
  set(other, true);
  assert.deepEqual([outer.open, inner.open, other.open], [false, false, true]);
});

test('an inner menu the page drew anew while open: a press outside still closes the menu it sat in', () => {
  const {inner, outer, outside, press, set} = nested();
  set(outer, true);
  set(inner, true);
  outer.children[1].children.shift();
  inner.parent = null;
  inner.isConnected = false;
  press(outside);
  assert.equal(outer.open, false);
});

test('a top-layer menu fits the content viewport beside a reserved desktop scrollbar gutter', () => {
  const fs = require('node:fs'), vm = require('node:vm');
  const source = fs.readFileSync(new URL('../static/components.js', import.meta.url), 'utf8');
  const pop = {offsetWidth:320, scrollHeight:160, matches:() => true, style:{}, dataset:{}};
  const summary = {getBoundingClientRect:() => ({left:1100, top:300, bottom:330})};
  const UI = {};
  vm.runInNewContext(source.match(/UI.placeMenu=d=>.*?;\n/)[0], {
    UI, $:sel => sel.includes('summary') ? summary : pop, layerFloor:() => 800,
    document:{documentElement:{clientWidth:1280, getBoundingClientRect:() => ({width:1265})}}, innerWidth:1280,
  });
  UI.placeMenu({});
  assert.equal(pop.style.left, '937px');
  assert.equal(Number.parseFloat(pop.style.left) + pop.offsetWidth, 1257);
});
