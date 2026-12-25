'use strict';
// @ in a ticket's chat (ORCH-4701): pages/chatat.js, the plain part.
const test = require('node:test'), assert = require('node:assert/strict'), path = require('node:path');
const A = require(path.join(__dirname, '../src/orch_dashboard/web/pages/chatat.js'));
const x = {members:['Kitchen'], spaces:[{id:'s_1', name:'Winter sale'}, {id:'s_2', name:'Old', finished:true}],
  tickets:[{id:'t_1', key:'PIL-1', title:'Winter menu', status:'done'}, {id:'t_2', key:'PIL-2', title:'Winter plans', status:'todo'}, {id:'t_own', key:'PIL-3', title:'Winter'}]};

test('the @word at the cursor; an address is none', () => {
  assert.deepEqual(A.chatAtWord('ask @Kit', 8), {from:4, q:'kit'});
  assert.deepEqual(A.chatAtWord('@', 1), {from:0, q:''});
  for (const [t, n] of [['a@b', 3], ['ask @Kit now', 12], ['ask', 3]]) assert.equal(A.chatAtWord(t, n), null, t);
});
test('workspaces of the chat, open Spaces, then tickets with the open ones first; never this ticket', () => {
  assert.deepEqual(A.chatAtItems('wint', x, 't_own').map(i => i.key || i.label), ['Winter sale', 'PIL-2', 'PIL-1']);
  assert.equal(A.chatAtItems('', x, 't_own')[0].put, '@Kitchen');
  assert.deepEqual(A.chatAtItems('zzz', x), []);
});
test('picking puts plain words in place of the @word, the rest stays', () => {
  const t = 'see @wint please', w = A.chatAtWord(t, 9);
  assert.deepEqual(A.chatAtPut(t, w, 9, 'PIL-2 (Winter plans)'), {text:'see PIL-2 (Winter plans) please', caret:25});
});
