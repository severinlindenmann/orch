// ORCH-3143: exercise the real delete handler with a pending response and hashchange redraws.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_personal/web/personal.js'), 'utf8');
const handler = src.slice(src.indexOf('  function openDelete(m)'), src.indexOf("  $('delete-cancel')"));

function setup(hash) {
  const ids = {}, calls = [], redraws = [], notices = [];
  let resolve, reject;
  const pending = new Promise((ok, no) => { resolve = ok; reject = no; });
  const route = () => redraws.push(hash);
  const location = {get hash() { return hash; }, set hash(value) { if (value !== hash) { hash = value; queueMicrotask(route); } }};
  const ctx = vm.createContext({location, route, today: {can_add: []},
    $: id => ids[id] ||= {textContent: '', close() {}, showModal() {}},
    act: (op, args) => { calls.push([op, args.id]); return pending; }, say: text => notices.push(text)});
  vm.runInContext(handler + '\nopenDelete({id: "meeting-1", title: "Planning"});', ctx);
  return {ctx, ids, calls, redraws, notices, resolve, reject, location};
}

for (const hash of ['#meetings/meeting-1', '#meetings']) {
  test(`delete from ${hash} waits for success and redraws once`, async () => {
    const b = setup(hash);
    const click = b.ids['delete-ok'].onclick();
    await Promise.resolve();
    assert.deepEqual(b.calls, [['meet_delete', 'meeting-1']]);
    assert.equal(b.location.hash, hash);
    assert.equal(b.redraws.length, 0);
    assert.notEqual(b.ctx.today, null);
    b.resolve({});
    await click;
    await Promise.resolve();
    assert.equal(b.ctx.today, null);
    assert.equal(b.location.hash, '#meetings');
    assert.deepEqual(b.redraws, ['#meetings']);
    assert.deepEqual(b.notices, ['Deleted from Personal. Your recorder still has it.']);
  });
}

test('failed deletion keeps the meeting and cached data, and reports the error', async () => {
  const b = setup('#meetings/meeting-1');
  const click = b.ids['delete-ok'].onclick();
  b.reject(new Error('Could not delete. Try again.'));
  await click;
  assert.equal(b.location.hash, '#meetings/meeting-1');
  assert.notEqual(b.ctx.today, null);
  assert.equal(b.redraws.length, 0);
  assert.deepEqual(b.notices, ['Could not delete. Try again.']);
});
