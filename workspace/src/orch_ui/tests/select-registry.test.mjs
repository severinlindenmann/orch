// ORCH-5752: select.js keeps the selects that are on the page and no other. It kept every select it ever saw, and with
// each one the whole page it stood on (a visit of the Tickets list each time), until the tab was closed.
import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const require = createRequire(import.meta.url);

class N {
  constructor(tag) { Object.assign(this, {tag, kids: [], parent: null, attrs: {}, dataset: {}, className: '', textContent: '', hidden: false, disabled: false, style: {}, on: {}, classList: {add() {}}, labels: [], options: [], selectedOptions: []}); }
  get isConnected() { let n = this; while (n.parent) n = n.parent; return n.tag === 'body'; }
  take(c) { c.remove(); c.parent = this; return c; }
  append(...c) { c.forEach(x => this.kids.push(this.take(x))); }
  before(c) { this.parent.kids.splice(this.parent.kids.indexOf(this), 0, c); c.parent = this.parent; }
  remove() { if (this.parent) this.parent.kids = this.parent.kids.filter(x => x !== this); this.parent = null; }
  replaceChildren(...c) { this.kids.forEach(x => { x.parent = null; }); this.kids = []; this.append(...c); }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k] ?? null; }
  addEventListener(t, f) { (this.on[t] ||= []).push(f); }
  closest() { return null; }
  focus() {}
  all(tag) { return this.kids.flatMap(k => [...(k.tag === tag ? [k] : []), ...k.all(tag)]); }
}
function load() {
  const body = new N('body'), on = {}, seen = [];
  globalThis.window = {addEventListener() {}};
  globalThis.document = {body, activeElement: null, createElement: t => new N(t), addEventListener: (t, f) => { on[t] = f; }, querySelectorAll: t => body.all(t)};
  globalThis.MutationObserver = class { constructor(f) { this.f = f; } observe(n) { if (n === body) seen.push(this.f); } };
  delete require.cache[require.resolve('../static/select.js')];
  require('../static/select.js');
  on.DOMContentLoaded();
  return {body, changed: () => seen.forEach(f => f()), select: window.UI.select};
}
const page = () => { const p = new N('main'); p.append(new N('select'), new N('select')); return p; };

test('ten pages that came and went leave no select behind', () => {
  const {body, changed, select} = load();
  for (let i = 0; i < 10; i++) {
    const p = page();
    body.append(p); changed();
    assert.equal(select.count(), 2);
    p.remove(); changed();
    assert.equal(select.count(), 0);
  }
});

test('a select that comes back is known again and not wrapped a second time', () => {
  const {body, changed, select} = load(), p = page();
  body.append(p); changed();
  p.remove(); changed();
  body.append(p); changed();
  assert.equal(select.count(), 2);
  assert.equal(p.all('span').filter(n => n.className === 'ui-select').length, 2);
});
