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
        && (!attr || (attr in this.attrs && (val == null || this.attrs[attr] === val))
          || (attr.startsWith('data-') && val == null && attr.slice(5).replace(/-(\w)/g, (_, c) => c.toUpperCase()) in this.dataset));
    });
  }
  matches(sel) { return this.one(sel); }
  querySelectorAll(sel) { const out = []; const walk = n => n.children.forEach(c => { if (c.one(sel)) out.push(c); walk(c); }); walk(this); return out; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  contains(n) { for (; n; n = n.parent) if (n === this) return true; return false; }
  get parentElement() { return this.parent; }
  closest(sel) { for (let n = this; n; n = n.parent) if (n.one(sel)) return n; return null; }
}

function load() {
  const body = new N('body');
  let ready = null, observed = null;
  const keys = [];
  globalThis.window = {};
  const on = {};
  globalThis.document = Object.assign(body, {body, activeElement: null, addEventListener(t, f, capture) { if (t === 'DOMContentLoaded') ready = f; else (on[t] ||= []).push(f); if (t === 'keydown' && capture) keys.push(f); }});
  globalThis.MutationObserver = class { constructor(f) { observed = f; } observe() {} };
  delete require.cache[require.resolve('../static/components.js')];
  require('../static/components.js');
  ready();
  return {body, redraw: () => observed(), keys, click: target => (on.click || []).forEach(f => f({target})), press: target => (on.pointerdown || []).forEach(f => f({target}))};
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

// ORCH-5356: the Start choice sits inside a row's "…" menu. Opening it closed the menu around it, so it never showed.
test('a menu opened inside an open menu leaves that one open; a menu beside it still closes it', () => {
  const {body, redraw, press} = load();
  const inner = details(pop('menu-pop start-pop', {role: 'group'}, 'Fresh start'));
  const outer = details(new N('div', 'menu-pop').append(inner, new N('button', '', {'aria-label': 'Keep open'})));
  const beside = details(pop('menu-pop', {}, 'Stop'));
  const outside = new N('button');
  body.append(outer, beside, outside);
  redraw();
  const toggle = (d, open) => { d.open = open; d.listeners.toggle.forEach(f => f()); };
  toggle(outer, true);
  toggle(inner, true);
  assert.equal(outer.open, true, 'the menu around the opened one closed');
  // a press in the outer menu, outside the inner one: only the inner one closes
  press(outer.children[1].children[1]);
  assert.deepEqual([inner.open, outer.open], [false, true]);
  // a press outside both closes both
  toggle(inner, true);
  press(outside);
  assert.deepEqual([inner.open, outer.open], [false, false]);
  // after a press inside the outer one closed the inner one, a press outside still closes the outer one
  toggle(outer, true); toggle(inner, true);
  press(outer.children[1].children[1]);
  press(outside);
  assert.equal(outer.open, false, 'the outer menu stayed open after a press outside');
  // the outer menu closes (its button, Escape): the one inside closes with it, so it is not open the next time
  toggle(outer, true); toggle(inner, true);
  toggle(outer, false);
  assert.equal(inner.open, false, 'the inner menu stayed open inside the closed one');
  // two menus side by side: opening one closes the other, as before
  toggle(outer, true);
  toggle(beside, true);
  assert.deepEqual([outer.open, beside.open], [false, true]);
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

test('a top-layer menu with data-end ends at its button, and starts at it where that leaves the window (ORCH-6492)', () => {
  const fs = require('node:fs'), vm = require('node:vm');
  const source = fs.readFileSync(new URL('../static/components.js', import.meta.url), 'utf8');
  const pop = {offsetWidth:320, scrollHeight:160, matches:() => true, style:{}, dataset:{}};
  let at = null;
  const UI = {};
  vm.runInNewContext(source.match(/UI.placeMenu=d=>.*?;\n/)[0], {
    UI, $:sel => sel.includes('summary') ? {getBoundingClientRect:() => at} : pop, layerFloor:() => 800,
    document:{documentElement:{clientWidth:1280, getBoundingClientRect:() => ({width:1280})}},
  });
  const left = (l, r) => { at = {left:l, right:r, top:240, bottom:276}; UI.placeMenu({dataset:{end:''}}); return pop.style.left; };
  assert.equal(left(1124, 1256), '936px');  // room to its left: both end at 1256
  assert.equal(left(88, 220), '88px');      // no room there: it would start at -100
});

test('ORCH-5752: a redraw that takes the marks off gets the roles back, and no second set of listeners', () => {
  const {body, redraw} = load();
  const d = details(pop('menu-pop', {}, 'Rename'));
  body.append(d);
  redraw();
  const heard = () => Object.values(d.listeners).flat().length, first = heard();
  assert.ok(first > 0);
  for (let i = 0; i < 10; i++) {
    delete d.dataset.menuReady;
    d.children[1].removeAttribute('role');
    redraw();
    assert.equal(d.children[1].getAttribute('role'), 'menu');
  }
  assert.equal(heard(), first);
});

test('Escape closes an open menu and stops there; a closed menu leaves Escape to the page (ORCH-5117)', () => {
  const {body, redraw} = load();
  const d = details(pop('menu-pop', {}, 'Stop', 'Move'));
  body.append(d);
  redraw();
  d.children[0].focus = () => {};
  const press = () => { let taken = false; d.listeners.keydown.forEach(f => f({key: 'Escape', preventDefault() { taken = true; }, stopImmediatePropagation() {}})); return taken; };
  d.open = true;
  assert.equal(press(), true);
  assert.equal(d.open, false);
  assert.equal(press(), false);
});

test('Escape the page closes an open menu with is taken: neither the menu nor the page acts on it again (ORCH-5117)', () => {
  const {body, redraw, keys} = load();
  const d = details(pop('menu-pop', {}, 'Stop', 'Move'));
  body.append(d);
  redraw();
  d.children[0].focus = () => {};
  d.open = true;
  d.listeners.toggle.forEach(f => f());  // the page now knows this menu is the open one
  const e = {key: 'Escape', defaultPrevented: false, target: d.children[0], preventDefault() { this.defaultPrevented = true; }, stopImmediatePropagation() {}};
  keys.forEach(f => f(e));  // document, capture: before the menu's own handler
  assert.equal(d.open, false);
  assert.equal(e.defaultPrevented, true);
});

// ORCH-6543: Safari gives a pressed button no keyboard focus; it goes to the page's <main tabindex=-1> around it. The menu
// took that for leaving and closed between press and release, so no choice in a menu did anything.
const opened = () => {
  const {body, redraw, press, keys} = load();
  const d = details(pop('menu-pop', {}, 'Waiting', 'Move'));
  const main = new N('main').append(d), other = new N('button');
  body.append(main, other);
  redraw();
  d.open = true;
  d.listeners.toggle.forEach(f => f());
  const leave = to => d.listeners.focusout.forEach(f => f({target: d.children[0], relatedTarget: to}));
  const tab = () => keys.forEach(f => f({key: 'Tab', target: d.children[0], preventDefault() {}, stopImmediatePropagation() {}}));
  return {d, main, other, press, leave, tab, item: d.children[1].children[0]};
};

test('a press on a menu item keeps the menu open when the focus goes to the page around it', () => {
  const m = opened();
  m.press(m.item);
  m.leave(m.main);
  assert.equal(m.d.open, true);
});

test('the focus leaving with Tab, a press outside or a jump to another place still closes the menu', () => {
  const byTab = opened();
  byTab.press(byTab.d.children[0]);
  byTab.tab();
  byTab.leave(byTab.main);
  assert.equal(byTab.d.open, false);
  const outside = opened();
  outside.press(outside.other);
  assert.equal(outside.d.open, false);
  const jump = opened();
  jump.press(jump.item);
  jump.leave(jump.other);
  assert.equal(jump.d.open, false);
});

// ORCH-4699: the Manager's three tabs draw into one panel. Pressing the tab that is open already hid it, and nothing
// drew it again.
const tabs = (...panels) => {
  const {body, click} = load();
  const list = new N('div', '', {role: 'tablist'}).append(...panels.map((p, i) => Object.assign(new N('button', '', {role: 'tab', 'aria-controls': p}), {id: 'tab-' + i})));
  const drawn = [...new Set(panels)].map(p => Object.assign(new N('div'), {id: p, hidden: false}));
  body.append(list, ...drawn);
  document.getElementById = id => drawn.find(p => p.id === id) || null;
  return {press: i => click(list.children[i]), chosen: () => list.children.map(b => b.getAttribute('aria-selected')), drawn};
};

test('tabs that share one panel never hide it, whichever is pressed', () => {
  const t = tabs('pane', 'pane', 'pane');
  for (const i of [0, 1, 1, 2]) {
    t.press(i);
    assert.equal(t.drawn[0].hidden, false, 'tab ' + i);
    assert.equal(t.drawn[0].getAttribute('aria-labelledby'), 'tab-' + i);
    assert.deepEqual(t.chosen(), [0, 1, 2].map(n => String(n === i)));
  }
});

test('tabs with a panel each show only the one of the pressed tab', () => {
  const t = tabs('a', 'b');
  t.press(1);
  assert.deepEqual(t.drawn.map(p => p.hidden), [true, false]);
  t.press(0);
  assert.deepEqual(t.drawn.map(p => p.hidden), [false, true]);
});
