'use strict';
// ORCH-3780: the top bar's "Last updated" while the workspace cannot be reached uses the one date and time format of
// every page (UI.stamp: "today 15:34"), never the browser's own "03:35 PM".
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/app.js'), 'utf8');
const fn = /function paintUpdated\(\) \{[\s\S]*?\n\}\n/.exec(src)[0];
const kit = {};
vm.runInContext(fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/date.js'), 'utf8'), vm.createContext({window:kit}));

function paint(lastOk, down) {
  const updated = {textContent:''}, banner = {hidden:!down, dataset:{kind:down ? 'down' : ''}};
  const c = vm.createContext({lastOk, Date, window:{UI:kit.UI, DashHelpers:{updatedText:() => 'Updated just now'}},
    document:{getElementById:id => id === 'updated' ? updated : id === 'connection' ? banner : null}});
  vm.runInContext(fn + 'paintUpdated();', c);
  return updated.textContent;
}
test('offline: Last updated reads like the rest of the page (24 h, today)', () => {
  const at = new Date(); at.setHours(15, 34, 0, 0);
  assert.equal(paint(at.getTime(), true), ' · Last updated today 15:34');
});
test('online: the usual Updated line', () => {
  assert.equal(paint(Date.now(), false), ' · Updated just now');
});
