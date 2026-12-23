'use strict';
// A repeat in Properties of a ticket reads in words, the same as on the Automation page (automation view.py cron_human):
// "0 */3 * * *" was shown as it is stored (ORCH-5365).
const test = require('node:test');
const assert = require('node:assert/strict');
const {cronHuman} = require('../src/orch_dashboard/web/helpers.js');

test('a plan every few hours is said in words', () => {
  assert.equal(cronHuman('0 */3 * * *'), 'Every 3 hours');
  assert.equal(cronHuman('0 */1 * * *'), 'Every hour');
  assert.equal(cronHuman('*/15 * * * *'), 'Every 15 minutes');
  assert.equal(cronHuman('0 2 * * *'), 'Every day at 02:00');
  assert.equal(cronHuman('0 */3 * * 1'), '0 */3 * * 1');  // only on Mondays: not said wrongly
});
