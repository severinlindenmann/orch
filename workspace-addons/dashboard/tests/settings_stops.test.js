// ORCH-4914 (owner's pick A): where a subscription stops is set in one place, Change rules on the Usage page. Settings >
// Your helper only links there, and only while the Usage add-on is on.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/settings.js'), 'utf8');
const part = src.slice(src.indexOf('function subscriptionStops('), src.indexOf('function helperNeedsCard'));
const h = (tag, props, ...kids) => ({tag, props, kids: kids.flat(9).filter(k => k != null && k !== false)});
const card = (settings, snapshot = false) => new Function('h', 'array', 'snapshot', part + '; return subscriptionStops;')(h, v => Array.isArray(v) ? v : [], snapshot)(settings);
const all = n => typeof n === 'object' ? [n, ...n.kids.flatMap(all)] : [];
const usage = active => ({addons: [{name: 'usage', active}]});

test('with Usage on: one link to the Usage page and no field', () => {
  const nodes = all(card(usage(true)));
  assert.deepEqual(nodes.filter(n => n.tag === 'a').map(n => n.props.href), ['#addon/usage']);
  assert.equal(nodes.filter(n => n.tag === 'input').length, 0);
});

test('without Usage nothing shows', () => {
  for (const s of [usage(false), {addons: []}, {}, null]) assert.equal(card(s), null);
  assert.equal(card(usage(true), true), null);
});
