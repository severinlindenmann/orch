'use strict';
// ORCH-4802 (uxcore-15): with no Space yet the list is one empty page with one New space button; the dashed card
// comes once a Space exists.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/spaces.js'), 'utf8');
const h = (tag, attrs = {}, ...kids) => ({tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false)});
const all = n => n && typeof n === 'object' ? [n, ...(n.children || []).flatMap(all)] : [];
const buttons = page => all(page).filter(n => n.attrs?.['data-sp-act'] === 'new').map(n => n.attrs['data-key']);

function draw(spaces) {
  const from = src.indexOf('function spacesPage'), to = src.indexOf('// ---- New space:');
  const c = {h, clean:String, iconEl:() => null, fragment:(...k) => h('fragment', {}, k), heading:(t, s, o = {}) => h('header', {}, t, s, o.actions),
    spUi:{list:{spaces}, listAt:Date.now()}, spacesLoad(){}, spArr:v => Array.isArray(v) ? v : [], spWaiting:() => 0, spHelpers:() => [], spIcon:() => null, spVar:n => n,
    spDot:() => null, spEnds:() => 'Open-ended', spCount:String, age:String, date:String,
    window:{UI:{pageEmpty:o => h('section', {'data-key':o.dataKey}, o.title, o.text, o.step)}}};
  vm.createContext(c);
  vm.runInContext(src.slice(from, to), c);
  return c.spacesPage();
}

test('no Space yet: one New space button and no dashed card', () => {
  const page = draw([]);
  assert.deepEqual(buttons(page), ['spaces-new']);
  assert.ok(all(page).some(n => n.attrs?.['data-key'] === 'spaces-empty'));
});

test('with a Space: the button on top and the dashed card after the spaces', () => {
  assert.deepEqual(buttons(draw([{id:'s_1', name:'Camp', tickets:[]}])), ['spaces-new', 'space-card-new']);
});
