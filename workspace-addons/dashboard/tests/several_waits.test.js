'use strict';
// ORCH-4656: a ticket can wait on several things at once; the wait line names the first and "+N waits".
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const helpers = require(path.join(__dirname, '../src/orch_dashboard/web/helpers.js'));

const time = {kind:'time', until:'2099-01-05T08:00:00Z'};
const pr = {kind:'pr', ref:'https://github.com/o/r/pull/9'};
const hook = {kind:'external', ref:'wh_abc'};

test('one wait reads as before', () => {
  const t = {status:'waiting', waiting_on:time};
  assert.equal(helpers.waitWords(t, [], v => 'Mon 08:00'), 'Waits until Mon 08:00');
});

test('several waits name the first and how many more', () => {
  assert.equal(helpers.waitWords({status:'waiting', waiting_on:time, waits:[time, pr]}, [], v => 'Mon 08:00'), 'Waits until Mon 08:00 · +1 wait');
  assert.equal(helpers.waitWords({status:'waiting', waiting_on:time, waits:[time, pr, hook]}, [], v => 'Mon 08:00'), 'Waits until Mon 08:00 · +2 waits');
});

test('waits kept while a run works are not counted on a ticket that is not Waiting', () => {
  assert.equal(helpers.waitWords({status:'active', waiting_on:null, waits:[pr, hook]}, []), '');
});
