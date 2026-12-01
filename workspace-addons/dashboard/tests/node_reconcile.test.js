const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const app = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/app.js'), 'utf8');
const ctx = vm.createContext({});
vm.runInContext(app.slice(app.indexOf('const locks ='), app.indexOf('const seenNeeds =')) + '\nthis.nodeKey = nodeKey; this.reconcile = reconcile;', ctx);

// Generic Element nodes (for example, imported XML) need not expose HTMLElement.dataset.
function element(text, dataset) {
  return {nodeType: 1, nodeName: 'label', tagName: 'label', dataset, attributes: [],
    childNodes: [{nodeType: 3, nodeName: '#text', data: text}],
    classList: {contains: () => false}, hasAttribute: () => false, matches: () => false};
}

test('polling reconciles an element without dataset and preserves its text node', () => {
  const target = element('Before'), source = element('After');
  const text = target.childNodes[0];
  assert.equal(ctx.nodeKey(target), '');
  ctx.sync(target, source);
  assert.equal(target.childNodes[0], text);
  assert.equal(text.data, 'After');
});

test('normal dashboard keys and action identities still distinguish controls', () => {
  assert.equal(ctx.nodeKey(element('', {key: 'ticket-1'})), 'ticket-1');
  assert.equal(ctx.nodeKey(element('', {action: 'answer', need: 'q1', ticket: 't_one'})), 'answer:q1:t_one:');
  assert.equal(ctx.nodeKey({nodeType: 3, data: 'text'}), '');
});

// ORCH-2557: a kept node that holds the keyboard is never moved; the nodes in front of it go behind it instead.
class Fake {
  constructor(key) { this.nodeType = 1; this.nodeName = 'LI'; this.tagName = 'LI'; this.dataset = {key}; this.attributes = []; this.childNodes = []; this.parent = null; this.moves = 0; }
  get classList() { return {contains: () => false}; }
  get nextSibling() { const s = this.parent?.childNodes; return s ? s[s.indexOf(this) + 1] || null : null; }
  hasAttribute() { return false; }
  matches() { return false; }
  querySelector() { return null; }
  contains(n) { return n === this || this.childNodes.some(c => c.contains?.(n)); }
  detach() { if (this.parent) { const s = this.parent.childNodes; s.splice(s.indexOf(this), 1); this.moves++; } this.parent = null; }
  insertBefore(n, at) { n.detach(); const s = this.childNodes; s.splice(at ? s.indexOf(at) : s.length, 0, n); n.parent = this; return n; }
  after(...ns) { const p = this.parent; let at = this.nextSibling; for (const n of ns) { if (n === at) { at = n.nextSibling; continue; } p.insertBefore(n, at); } }
  remove() { this.detach(); }
}
const list = keys => { const ol = new Fake('list'); for (const k of keys) ol.insertBefore(new Fake(k), null); return ol; };

test('a redraw that removes a row above the focused one moves the rows around it, not it', () => {
  const old = list(['a', 'b', 'c', 'd']), focused = old.childNodes[2];
  ctx.document = {activeElement: focused, body: {}};
  try {
    ctx.reconcile(old, list(['c', 'd', 'e']));
    assert.deepEqual(old.childNodes.map(n => n.dataset.key), ['c', 'd', 'e']);
    assert.equal(old.childNodes[0], focused);
    assert.equal(focused.moves, 0);
  } finally { delete ctx.document; }
});

test('a reorder keeps the focused row in the document and still ends in the new order', () => {
  const old = list(['a', 'b', 'c']), focused = old.childNodes[2];
  ctx.document = {activeElement: focused, body: {}};
  try {
    ctx.reconcile(old, list(['c', 'a', 'b']));
    assert.deepEqual(old.childNodes.map(n => n.dataset.key), ['c', 'a', 'b']);
    assert.equal(focused.moves, 0);
    ctx.reconcile(old, list(['b', 'c', 'a']));
    assert.deepEqual(old.childNodes.map(n => n.dataset.key), ['b', 'c', 'a']);
    assert.equal(focused.moves, 0);
  } finally { delete ctx.document; }
});
