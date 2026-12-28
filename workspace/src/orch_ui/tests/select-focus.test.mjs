// ORCH-6531: a list in Settings is switched off while its new value is saved. The browser takes the keyboard away from a
// button that is switched off, so after a choice by keys the next Tab started at the top of the page again.
import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const require = createRequire(import.meta.url);

class N {
  constructor(tag) { Object.assign(this, {tag, kids: [], parent: null, attrs: {}, dataset: {}, className: '', textContent: '', hidden: false, off: false, style: {}, classList: {add() {}}, labels: [], options: []}); }
  get isConnected() { let n = this; while (n.parent) n = n.parent; return n.tag === 'body'; }
  get disabled() { return this.off; }
  set disabled(v) { this.off = !!v; if (v && document.activeElement === this) document.activeElement = document.body; }
  get selectedOptions() { return this.options.slice(this.selectedIndex, this.selectedIndex + 1); }
  take(c) { if (c.parent) c.parent.kids = c.parent.kids.filter(x => x !== c); c.parent = this; return c; }
  append(...c) { c.forEach(x => this.kids.push(this.take(x))); }
  before(c) { this.parent.kids.splice(this.parent.kids.indexOf(this), 0, c); c.parent = this.parent; }
  replaceChildren(...c) { this.kids = []; this.append(...c); }
  contains(n) { for (; n; n = n.parent) if (n === this) return true; return false; }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k] ?? null; }
  addEventListener() {}
  dispatchEvent(e) { this['on' + e.type]?.(e); }
  closest() { return null; }
  getBoundingClientRect() { return {left: 0, top: 0, bottom: 20, width: 200, height: 20}; }
  showPopover() {}
  hidePopover() { if (this.contains(document.activeElement)) document.activeElement = document.body; }
  scrollIntoView() {}
  querySelector(q) { return this.querySelectorAll(q)[0] || null; }
  querySelectorAll() { return this.all('button').filter(b => !b.disabled); }
  focus() { if (!this.disabled) document.activeElement = this; }
  all(tag) { return this.kids.flatMap(k => [...(k.tag === tag ? [k] : []), ...k.all(tag)]); }
}
function list() {
  const body = new N('body'), on = {}, watch = new Map();
  globalThis.innerWidth = 1280; globalThis.innerHeight = 800;
  globalThis.window = {addEventListener() {}};
  globalThis.document = {body, activeElement: body, createElement: t => new N(t), addEventListener: (t, f) => { on[t] = f; }, querySelectorAll: t => body.all(t)};
  globalThis.MutationObserver = class { constructor(f) { this.f = f; } observe(n) { watch.set(n, this.f); } };
  delete require.cache[require.resolve('../static/select.js')];
  require('../static/select.js');
  const select = new N('select'), other = new N('button');
  select.selectedIndex = 0;
  select.options = ['3', '4'].map(textContent => ({textContent, disabled: false}));
  body.append(select, other);
  on.DOMContentLoaded();
  const set = v => { select.disabled = v; watch.get(select)(); };
  return {body, select, other, trigger: body.all('button').find(b => b.className === 'ui-select-trigger'), set};
}
const choose = l => { l.trigger.focus(); l.trigger.onclick(); l.body.all('button').filter(b => b.className === 'ui-option')[1].focus(); document.activeElement.onclick(); };

test('a list that is switched off while its choice is saved gets the keyboard back', () => {
  const l = list();
  l.select.onchange = () => { l.select.disabled = true; };
  choose(l);
  assert.equal(l.trigger.disabled, true);
  l.set(false);
  assert.equal(document.activeElement, l.trigger);
});

test('a person who went on to another field in the meantime stays there', () => {
  const l = list();
  l.select.onchange = () => { l.select.disabled = true; };
  choose(l);
  l.other.focus();
  l.set(false);
  assert.equal(document.activeElement, l.other);
});

test('a list nobody was in does not take the keyboard', () => {
  const l = list();
  l.set(true); l.set(false);
  assert.equal(document.activeElement, l.body);
});
