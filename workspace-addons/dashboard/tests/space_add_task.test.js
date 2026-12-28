'use strict';
// ORCH-6543: tasks typed into a Space one after the other. Enter while the task before was still being saved did
// nothing, and the next words were glued to it: two tasks became one.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/spaces.js'), 'utf8');
const part = src.slice(src.search(/^(let spAddLine|async function spAddTask)/m), src.indexOf('function spEditDialog('));

function ctx() {
  const input = {value:'', focus() {}}, to = {value:'next'}, sent = [], waiting = [];
  const c = {spUi:{addFiles:[]}, URL:{revokeObjectURL() {}}, render() {}, spStageWord:s => s, spReadFiles:async files => files.map(f => ({name:f.name})),
    document:{activeElement:null, body:null, querySelector:q => q.startsWith('[data-sp-add-in') ? input : to},
    spDo:(op, args) => { sent.push(args); return new Promise(ok => waiting.push(ok)); }};
  vm.createContext(c);
  vm.runInContext(part, c);
  const settle = () => new Promise(r => setTimeout(r, 0));
  return {c, input, sent, settle, enter:async text => { input.value += text; c.spAddTask('s_1'); await settle(); }, answer:async r => { waiting.shift()(r); await settle(); }};
}

test('Enter while the task before is still being saved: each stays its own task, in order', async () => {
  const x = ctx();
  await x.enter('Alpha');
  await x.enter('Beta');
  assert.equal(x.input.value, '', 'the box is free for the next words');
  await x.enter('Gamma');
  assert.equal(x.sent.length, 1, 'one at a time, so the order stays');
  await x.answer({ok:true}); await x.answer({ok:true}); await x.answer({ok:true});
  assert.equal(x.sent.map(a => a.text).join(), 'Alpha,Beta,Gamma');
});

test('a task that was refused comes back into the box, with its files, and loses no words typed since', async () => {
  const x = ctx();
  x.c.spUi.addFiles = [{file:{name:'plan.png'}}];
  await x.enter('Alpha');
  assert.equal(x.c.spUi.addFiles.length, 0, 'the picture goes with its own task, not with the next one');
  x.input.value = 'Be';
  await x.answer(null);
  assert.equal(x.input.value, 'Alpha Be');
  assert.equal(x.c.spUi.addFiles.map(f => f.file.name).join(), 'plan.png');
});
