'use strict';
// ORCH-4498: the Space helper card read "Working · [object Object]": the ticket's model is a record {name, by, why},
// not a word. The card now shows the model's name.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/spaces.js'), 'utf8');
const c = vm.createContext({});
vm.runInContext(src.match(/function spModelWord\(m\) \{[\s\S]*?\n\}/)[0], c);

test('a ticket model record shows its name, never [object Object]', () => {
  assert.equal(c.spModelWord({name:'opus', by:'orch', why:'not clearly a small fix'}), 'Opus');
  assert.equal(c.spModelWord({name:'sonnet'}), 'Sonnet');
  assert.equal(c.spModelWord({}), '');
});

test('a run model word stays as it is; nothing gives an empty word', () => {
  assert.equal(c.spModelWord('haiku'), 'Haiku');
  assert.equal(c.spModelWord('claude-opus-5-5'), 'claude-opus-5-5');
  assert.equal(c.spModelWord(null), '');
  assert.equal(c.spModelWord(undefined), '');
});

test('the card reads the model through spModelWord', () => {
  assert.match(src, /const model = spModelWord\(state\.runs\?\.\[t\.id\]\?\.model\) \|\| spModelWord\(t\.model\);/);
  assert.doesNotMatch(src, /clean\(state\.runs\?\.\[t\.id\]\?\.model \|\| t\.model/);
});
