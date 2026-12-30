'use strict';
// ORCH-6732 (full test 04): who a history line names, and what a replaced ticket's last move says.
const test = require('node:test');
const assert = require('node:assert/strict');
const H = require('../src/orch_dashboard/web/helpers.js');

test('people on: a line of the computer\'s login is the person at the computer, not whoever looks', () => {
  const lea = {login: 'lume', machine_person: 'Anna', people: {me: 'Lea'}};  // Lea signed in on her own browser
  assert.equal(H.personName('human:lume', lea), 'Anna');
  assert.equal(H.historyWho('human:lume', 'Lea', lea), 'Anna', 'sentence lines too');
  assert.equal(H.personName('human:lume', {login: 'lume', people: {me: 'Severin'}}), 'Severin', 'people off: as before');
});

const moved = text => [{at: '2026-12-30T10:00:00Z', by: 'human:anna', text}];
const PATCH = 'Patched status, superseded_by (status open -> dropped)';
const said = (entries, ticket) => H.historyView(entries, [], 'human:anna', {}, ticket).map(v => v.sentence);

test('the move that made a ticket Superseded says Superseded', () => {
  assert.deepEqual(said(moved(PATCH), {status: 'dropped', superseded_by: 't_other0'}), ['You moved it to Superseded']);
});

test('a ticket that is only set aside keeps saying Won\'t do', () => {
  assert.match(said(moved(PATCH), {status: 'dropped'})[0], /moved it to Won't do$/);
});

test('replaced from the terminal (two lines) says Superseded too', () => {
  const entries = [...moved('Superseded by t_other0'), ...moved('Status open -> dropped')];
  assert.equal(said(entries, {status: 'dropped', superseded_by: 't_other0'}).at(-1), 'You moved it to Superseded');
});
