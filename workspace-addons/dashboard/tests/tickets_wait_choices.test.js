// ORCH-6543: on a Monday "Next Monday" and "In a week" are the same moment, and on a Sunday "Tomorrow" and "Next Monday":
// "Wait until when?" offered the same day and time on two buttons.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const js = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/tickets.js'), 'utf8');
const source = js.match(/^function waitChoices\([\s\S]*?^}/m)[0];
const waitChoices = new Function(source + '; return waitChoices;')();
const names = now => waitChoices(now).map(([label]) => label);

test('each quick time to wait until is offered once, on every day of the week', () => {
  for (let day = 21; day < 28; day++) {
    const times = waitChoices(new Date(2026, 11, day, 15, 30)).map(([, at]) => at.getTime());
    assert.equal(new Set(times).size, times.length, 'day ' + day);
  }
});

test('an ordinary day keeps all three; Monday and Sunday keep the first name of the shared time', () => {
  assert.deepEqual(names(new Date(2026, 11, 23, 15, 30)), ['Tomorrow', 'Next Monday', 'In a week']);
  assert.deepEqual(names(new Date(2026, 11, 28, 15, 30)), ['Tomorrow', 'Next Monday']);
  assert.deepEqual(names(new Date(2026, 11, 27, 15, 30)), ['Tomorrow', 'In a week']);
});
