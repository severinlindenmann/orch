'use strict';
// ORCH-4884: an ideas question (orch ask --idea) shows its ideas on the ticket page and leads to its Review card.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.js'), 'utf8');

function load(snapshot = false) {
  const part = re => src.match(re)[0];
  const ctx = {
    snapshot, array: x => Array.isArray(x) ? x : [], clean: x => String(x ?? ''),
    h: (tag, attrs = {}, ...kids) => ({tag, attrs, kids: kids.flat().filter(Boolean)}),
    ticketPhone: () => null, ticketAfterAnswer: () => 'One click answers',
    window: {DashHelpers: {}, UI: {docBox: p => ({tag: 'doc', attrs: {}, kids: p.rows.map(r => r.title)})}},
  };
  vm.createContext(ctx);
  vm.runInContext([/const requestInfo = .*\n/, /function ticketEyeline\([\s\S]*?\n\}/, /function ticketQuestion\([\s\S]*?\n\}/, /function ticketQuestionFacts\([\s\S]*?\n\}/, /function ticketIdeasShown\([\s\S]*?\n\}/,
    /const ticketCardLink = .*\n/].map(part).join('\n') + '\nthis.ticketQuestion = ticketQuestion;', ctx);
  return ctx.ticketQuestion;
}
const flat = n => typeof n === 'string' ? [n] : [n, ...n.kids.flatMap(flat)];
const T = {id: 't_a'}, IDEAS = ['A coffee machine', 'A prize wheel'];

test('the ideas are listed, with one click to the Review card and no empty answer box', () => {
  const all = flat(load()(T, {id: 'q4', text: 'Which ideas do we keep?', ideas: IDEAS}));
  for (const idea of IDEAS) assert.ok(all.includes(idea), idea);
  assert.equal(all.find(n => n.tag === 'a').attrs.href, '#review?card=' + encodeURIComponent('core:q:t_a:q4'));
  assert.ok(!all.some(n => n.attrs?.['data-question']) && !all.includes('One click answers'));
});

test('a shared copy lists the ideas without the link; a plain question keeps its answer box', () => {
  const copy = flat(load(true)(T, {id: 'q4', text: 'Which?', ideas: IDEAS}));
  assert.ok(copy.includes(IDEAS[0]) && copy.includes('Waiting for an answer') && !copy.some(n => n.tag === 'a'));
  const plain = flat(load()(T, {id: 'q1', text: 'Which?', options: ['A', 'B']}));
  assert.ok(plain.some(n => n.attrs?.['data-question'] === 'q1') && plain.includes('One click answers'));
});
