// ORCH-6531: Rename, Remove and Escape in the "…" menu of a saved place draw the list again. The keyboard was then on
// nothing: arrows did not move any more and Tab started at the top of the page.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const P = require('../src/orch_dashboard/web/places.js');

function page() {
  const doc = {activeElement: null, addEventListener() {}, getElementById: () => null, querySelectorAll: () => []};
  class N {
    constructor(tag) { Object.assign(this, {tag, kids: [], parent: null, attrs: {}, className: '', style: {}, value: '', offsetTop: 0, offsetHeight: 40, offsetWidth: 80, classList: {add() {}}}); }
    append(...c) { c.flat().forEach(x => { if (x instanceof N) { x.remove(); x.parent = this; } this.kids.push(x); }); }
    replaceChildren(...c) { this.kids.forEach(x => { if (x instanceof N) { x.leave(); x.parent = null; } }); this.kids = []; this.append(...c); }
    leave() { if (this.contains(doc.activeElement)) doc.activeElement = doc.body; }  // as a browser: a node that goes loses the keyboard
    remove() { if (this.parent) { this.leave(); this.parent.kids = this.parent.kids.filter(x => x !== this); this.parent = null; } }
    insertAdjacentElement(_, el) { this.parent.append(el); }
    contains(n) { for (; n; n = n.parent) if (n === this) return true; return false; }
    setAttribute(k, v) { this.attrs[k] = v; } getAttribute(k) { return this.attrs[k] ?? null; } removeAttribute(k) { delete this.attrs[k]; }
    addEventListener(k, f) { this['on' + k] = f; }
    setSelectionRange() {}
    getBoundingClientRect() { return {left: 0, right: 200, top: 0, height: 40}; }
    focus() { let n = this; while (n.parent) n = n.parent; if (n === doc.body) doc.activeElement = this; }
    is(q) { return q.split(',').map(x => x.trim()).some(x => { const m = /^\[([\w-]+)(?:="?([^"\]]*)"?)?\]$/.exec(x); return m ? m[1] in this.attrs && (m[2] === undefined || String(this.attrs[m[1]]) === m[2]) : x[0] === '.' ? this.className.split(' ').includes(x.slice(1)) : this.tag === x; }); }
    matches(q) { return this.is(q); }
    closest(q) { let n = this; while (n && !n.is(q)) n = n.parent; return n; }
    querySelectorAll(q) { return this.kids.filter(k => k instanceof N).flatMap(k => [...(k.is(q) ? [k] : []), ...k.querySelectorAll(q)]); }
    querySelector(q) { return this.querySelectorAll(q)[0] || null; }
  }
  doc.body = new N('body'); doc.activeElement = doc.body;
  doc.createElement = t => new N(t); doc.createElementNS = (_, t) => new N(t);
  const box = new N('div'); box.className = 'workspace'; doc.body.append(box);
  doc.querySelector = q => q === '.workspace' ? box : doc.body.querySelector(q);
  let list = [];
  for (const name of ['Rigi', 'Laden']) list = P.add(list, {url: `https://${name.toLowerCase()}.example.ch`, name}, Date.now()).list;
  const kept = {...P, load: () => list, save: (_, next) => { list = next; return true; }, incoming: () => null, arrive: l => ({list: l, fresh: []}), describe: l => l};
  const win = {on: {}, addEventListener(k, f) { this.on[k] = f; }, OrchPlaces: kept, OrchLook: {badge: () => new N('span'), name: () => 'Studio'}, UI: {toast: () => null}};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/switcher.js'), 'utf8'), {document: doc, window: win, setTimeout: f => f(), clearTimeout() {},
    location: {origin: 'https://studio.example.ch', pathname: '/', hash: ''}, matchMedia: () => ({matches: false}), innerWidth: 1280, innerHeight: 800, URL, Event, fetch: async () => ({ok: false})});
  win.on['orch:state']({detail: {look: {workspaces: [{name: 'Studio', here: true}]}}});
  box.onclick({});
  const words = n => n instanceof N ? n.kids.map(words).join('') : String(n);
  const click = n => n.onclick({stopPropagation() {}, preventDefault() {}});
  const id = kept.live(list).find(p => p.name === 'Laden').id;
  const more = () => doc.body.querySelectorAll('[data-more]').find(x => x.attrs['data-more'] === id);
  const pop = () => doc.body.querySelector('.sw-row-menu');
  const pick = word => { click(more()); click(pop().querySelectorAll('button').find(b => words(b) === word)); };
  return {doc, more, pop, pick, click, words, inMenu: () => doc.body.querySelector('[data-testid="ws-menu"]').contains(doc.activeElement)};
}

test('Escape in the "…" menu goes back to its button', () => {
  const p = page();
  p.click(p.more());
  p.pop().onkeydown({key: 'Escape', stopPropagation() {}});
  assert.equal(p.doc.activeElement, p.more());
});

test('after Rename, saved or not, the keyboard is on the same place', () => {
  const p = page();
  p.pick('Rename');
  p.click(p.doc.body.querySelectorAll('button').find(b => p.words(b) === 'Cancel'));
  assert.equal(p.doc.activeElement, p.more());
  p.pick('Rename');
  p.doc.body.querySelector('form').onsubmit({preventDefault() {}});
  assert.equal(p.doc.activeElement, p.more());
});

test('after Remove the keyboard stays in the list', () => {
  const p = page();
  p.pick('Remove');
  assert.equal(p.more(), undefined);
  assert.equal(p.inMenu(), true);
});

// ORCH-6733: Save and Cancel of Add place draw the list again too
const steps = p => ({
  add: () => p.click(p.doc.body.querySelector('[data-testid="ws-add"]')),
  button: word => p.doc.body.querySelectorAll('button').find(b => p.words(b) === word),
  form: () => p.doc.body.querySelector('form'),
});

test('after Add place, saved, the keyboard is on the new place', () => {
  const p = page(), s = steps(p);
  s.add();
  const field = p.doc.body.querySelector('[id="sw-add-address"]');
  field.value = 'https://eins.example.com'; field.oninput();
  s.form().onsubmit({preventDefault() {}});
  assert.equal(s.form(), null, 'saved');
  assert.match(p.doc.activeElement.attrs['aria-label'] || '', /eins/i);
  assert.equal(p.inMenu(), true);
});

test('after Cancel in Add place the keyboard stays in the list', () => {
  const p = page(), s = steps(p);
  s.add();
  p.click(s.button('Cancel'));
  assert.equal(s.form(), null);
  assert.equal(p.inMenu(), true);
});
