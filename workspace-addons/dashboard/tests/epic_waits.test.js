'use strict';
// ORCH-4302: an epic waits for its sub-tickets and says how far they are.
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const helpers = require(path.join(__dirname, '../src/orch_dashboard/web/helpers.js'));

test('an epic that waits for its sub-tickets names how many are done', () => {
  const epic = {id:'t_epic01', status:'waiting', waiting_on:{kind:'tickets', ref:'t_epic01'}};
  const all = [epic, {id:'t_a', parent:'t_epic01', status:'done'}, {id:'t_b', parent:'t_epic01', status:'review'},
    {id:'t_c', parent:'t_epic01', status:'dropped'}, {id:'t_d', parent:'t_other', status:'done'}];
  assert.equal(helpers.waitWords(epic, all), 'Waits for its sub-tickets (2 of 3 done)');
  assert.equal(helpers.waitWords(epic, []), 'Waits for its sub-tickets');
});
