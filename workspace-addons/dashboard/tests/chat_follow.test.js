'use strict';
// The chat comes along (ORCH-4701, draft C): pages/chatfollow.js, the plain part.
const test = require('node:test'), assert = require('node:assert/strict'), path = require('node:path');
const F = require(path.join(__dirname, '../src/orch_dashboard/web/pages/chatfollow.js'));
const at = x => F.chatFollowStep({want:'t_b', was:'t_a', cur:'t_a', panes:['t_a'], mode:'right', last:'right', held:false, fresh:false, wide:true, phone:false, ...x});

test('which chat a page belongs to; a page that shows a chat itself has none', () => {
  const w = F.chatFollowWant;
  assert.equal(w({kind:'ticket', id:'t_a'}), 't_a');
  assert.equal(w({kind:'review', card:'t_c'}), 't_c');
  assert.equal(w({kind:'review', card:'t_c', side:'t_c'}), '', 'the ticket beside the card has its own Chat tab');
  assert.equal(w({kind:'space', tab:'work', lead:'t_l'}), 't_l');
  assert.equal(w({kind:'space', tab:'chat', lead:'t_l'}), '');
  for (const kind of ['chat', 'home', 'live', 'tickets']) assert.equal(w({kind, id:'t_a', card:'t_a'}), '');
  assert.equal(w({kind:'ticket', id:'"><img>'}), '');
});
test('it follows the page, and never away from a pinned chat, unsent words, or a chat the person just chose', () => {
  assert.deepEqual(at({}), {go:'t_b', look:'', open:false});
  assert.deepEqual(at({held:true}), {go:'', look:'t_b', open:false});
  assert.deepEqual(at({was:'t_b'}), {go:'', look:'t_b', open:false}, 'the person picked another chat on this page');
  assert.deepEqual(at({was:'t_b', cur:'', panes:[]}), {go:'t_b', look:'', open:false}, 'closed: Open shows this page again');
  assert.deepEqual(at({want:''}), {go:'', look:'', open:false});
});
test('it leaves an arrangement alone: more panes, the bottom, full screen, a phone', () => {
  for (const x of [{panes:['t_a', 't_c']}, {mode:'bottom'}, {mode:'full'}, {mode:'bar', last:'bottom'}, {phone:true}]) assert.equal(at(x).go, '', JSON.stringify(x));
});
test('it opens by itself only while the person never placed it, and only on a wide window', () => {
  assert.equal(at({fresh:true, mode:'bar'}).open, true);
  assert.equal(at({fresh:true, mode:'bar', wide:false}).open, false);
  assert.equal(at({fresh:true, mode:'bar', talk:false}).open, false, 'nothing said yet: only the Start choice');
  assert.equal(at({mode:'bar'}).open, false, 'closed by the person: it stays closed');
});
test('the filter: all, working (also waiting for you), tickets, spaces', () => {
  const rows = [{id:'t_1', state:'working'}, {id:'t_2', state:'you', space:true}, {id:'t_3'}, {id:'m_x'}];
  const ids = f => rows.filter(r => F.chatFilterRow(r, f)).map(r => r.id);
  assert.deepEqual([ids('all').length, ids('working'), ids('tickets'), ids('spaces')], [4, ['t_1', 't_2'], ['t_1', 't_3'], ['t_2']]);
});
