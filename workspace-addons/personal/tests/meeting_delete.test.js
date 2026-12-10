// ORCH-3143: exercise the real delete handler with a pending response and hashchange redraws.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_personal/web/personal.js'), 'utf8');
const handler = src.slice(src.indexOf('  function openDelete(m)'), src.indexOf("  $('delete-cancel')"));

function setup(hash, meeting = {id: 'meeting-1', title: 'Planning'}) {
  const ids = {}, calls = [], sent = [], redraws = [], notices = [];
  let resolve, reject;
  const pending = new Promise((ok, no) => { resolve = ok; reject = no; });
  const route = () => redraws.push(hash);
  const location = {get hash() { return hash; }, set hash(value) { if (value !== hash) { hash = value; queueMicrotask(route); } }};
  const ctx = vm.createContext({meeting, location, route, today: {can_add: []},
    $: id => ids[id] ||= {textContent: '', close() {}, showModal() {}},
    act: (op, args) => { calls.push([op, args.id]); sent.push(args); return pending; }, say: text => notices.push(text)});
  vm.runInContext(handler + '\nopenDelete(meeting);', ctx);
  return {ctx, ids, calls, sent, redraws, notices, resolve, reject, location};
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

const withTickets = {id: 'meeting-1', title: 'Planning', tickets_using: ['t_a', 't_b'], keys: {t_a: 'DT-28', t_b: 'DT-31'}};

test('no tick box when no ticket was made from the meeting', async () => {
  const b = setup('#meetings', {id: 'meeting-1', title: 'Planning', tickets_using: [], keys: {}});
  assert.equal(b.ids['delete-tickets'].hidden, true);
  b.resolve({});
  await b.ids['delete-ok'].onclick();
  assert.equal(b.sent[0].from_tickets, false);
});

test('the tick box names the tickets, is off by default and off keeps the tickets as they are', async () => {
  const b = setup('#meetings', withTickets);
  assert.equal(b.ids['delete-tickets'].hidden, false);
  assert.equal(b.ids['delete-from'].checked, false);
  assert.equal(b.ids['delete-from-text'].textContent, 'Also take it off 2 tickets: DT-28, DT-31');
  assert.match(b.ids['delete-more'].textContent, /^Its transcript, summary and next steps leave Personal\. Your recorder on this computer still has it\.$/);
  b.resolve({});
  await b.ids['delete-ok'].onclick();
  assert.deepEqual(JSON.parse(JSON.stringify(b.sent)), [{id: 'meeting-1', from_tickets: false}]);
});

test('ticked: the delete also asks to take the meeting off the tickets', async () => {
  const b = setup('#meetings', withTickets);
  b.ids['delete-from'].checked = true;
  b.resolve({});
  await b.ids['delete-ok'].onclick();
  assert.deepEqual(JSON.parse(JSON.stringify(b.sent)), [{id: 'meeting-1', from_tickets: true}]);
});

test('a tick left over from an earlier dialog never carries over', () => {
  const b = setup('#meetings', withTickets);
  b.ids['delete-from'].checked = true;
  vm.runInContext('openDelete(meeting);', b.ctx);
  assert.equal(b.ids['delete-from'].checked, false);
});

test('one ticket reads in the singular', () => {
  const b = setup('#meetings', {id: 'm', title: 'T', tickets_using: ['t_a'], keys: {t_a: 'DT-28'}});
  assert.equal(b.ids['delete-from-text'].textContent, 'Also take it off 1 ticket: DT-28');
});
