'use strict';
// ORCH-4802 (uxcore-16): an Inbox that holds nothing is one empty state with Choose files, not controls for nothing.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/inbox.js'), 'utf8');
const h = (tag, attrs = {}, ...kids) => ({tag, attrs, style:{setProperty() {}}, children:kids.flat(Infinity).filter(x => x != null && x !== false)});
const all = n => n && typeof n === 'object' ? [n, ...(n.children || []).flatMap(all)] : [];
const keys = page => all(page).map(n => n.attrs?.['data-key']).filter(Boolean);

function draw(counts, extra = {}) {
  const c = {h, clean:String, fragment:(...k) => h('fragment', {}, k), heading:(t, s) => h('header', {}, t, s), iconEl:() => null, skeletonFor:() => null,
    state:{}, snapshot:false, route:() => ({kind:'other'}), document:{addEventListener() {}}, window:{}, location:{hash:''}, render() {},
    fetch:async () => { throw new Error('no fetch'); }, ...extra};
  vm.createContext(c);
  vm.runInContext(src + '\nthis.inboxUi = inboxUi;', c);
  c.inboxUi.data.set('waiting', {groups:[], counts});
  c.inboxUi.data.set('put', {groups:[], counts});
  return c.inboxPage();
}

test('nothing waiting, put or binned: one empty state with Choose files; no tabs, search or hint', () => {
  const page = draw({waiting:0, bin:0});
  assert.ok(keys(page).includes('inbox-empty-all') && keys(page).includes('inbox-choose'));
  assert.ok(!keys(page).some(k => ['inbox-tools', 'inbox-views', 'inbox-search', 'inbox-hint'].includes(k)));
});

test('once anything exists the tabs come back, so the bin stays reachable', () => {
  const page = draw({waiting:0, bin:1});
  assert.ok(keys(page).includes('inbox-views') && keys(page).includes('inbox-empty-waiting'));
  assert.ok(!keys(page).includes('inbox-empty-all'));
});
