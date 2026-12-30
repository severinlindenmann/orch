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

function ctx(store = new Map()) {
  const input = {value:'', focus() {}}, to = {value:'next'}, sent = [], ids = [], toasts = [], waiting = [];
  let n = 0;
  const c = {sessionStorage:{getItem:k => store.get(k) ?? null, setItem:(k, v) => store.set(k, v), removeItem:k => store.delete(k)}, newActId:() => 'click-' + store.size + '-' + (++n) + '-' + Math.random(),
    window:{orchBoot:() => c.boot, orch:{toast:t => toasts.push(t)}}, h:(tag, attrs, ...kids) => ({tag, attrs, kids}), spUi:{addFiles:[]}, URL:{revokeObjectURL() {}}, render() {}, spStageWord:s => s, spReadFiles:async files => files.map(f => ({name:f.name})),
    document:{activeElement:null, body:null, querySelector:q => q.startsWith('[data-sp-add-in') ? input : to},
    spDo:(op, args, said, undo, sid, o) => { sent.push(args); ids.push(o?.id); return new Promise(ok => waiting.push(ok)); }};
  vm.createContext(c);
  vm.runInContext(part, c);
  const settle = () => new Promise(r => setTimeout(r, 0));
  return {c, input, sent, ids, toasts, store, settle, enter:async text => { input.value += text; c.spAddTask('s_1'); await settle(); }, answer:async r => { waiting.shift()(r); await settle(); }};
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

test('a reload while tasks still wait: all ten are sent, each once, in order (ORCH-6731)', async () => {
  const store = new Map(), before = ctx(store), words = [...Array(10)].map((_, i) => 'Task ' + (i + 1));
  for (const w of words) await before.enter(w);
  assert.equal(before.c.spAddWaits('s_1').kids[0], 'Saving 10 tasks…', 'the page says what still waits');
  assert.equal(before.c.spAddWaits('s_2'), null);
  await before.answer({ok:true});  // the first is saved; the second is on its way when the page goes
  const after = ctx(store);
  after.c.spAddResume();
  await after.settle();
  for (let i = 0; i < 9; i++) await after.answer({ok:true});
  assert.equal([before.sent[0], ...after.sent].map(a => a.text).join(), words.join());
  assert.equal(after.ids[0], before.ids[1], 'the one on its way keeps its click id, so the server never adds it twice');
  assert.equal(store.size, 0, 'nothing is left to send');
});

test('after a reload an old rest is not sent again, and one that had a picture is named, not sent without it', async () => {
  const store = new Map(), before = ctx(store);
  before.c.spUi.addFiles = [{file:{name:'plan.png'}}];
  await before.enter('With a picture');
  const after = ctx(store);
  after.c.spAddResume();
  await after.settle();
  assert.equal(after.sent.length, 0);
  assert.match(after.toasts[0], /“With a picture” may be missing/);
  const old = new Map(), first = ctx(old);
  await first.enter('Alpha');
  const late = ctx(old);
  late.c.spAddResume(Date.now() + 3600e3);
  await late.settle();
  assert.equal(late.sent.length, 0);
});

test('Finish with a helper at work: plain words and a button to that helper (ORCH-6731)', () => {
  const fin = src.slice(src.indexOf('function spFinishAsk('), src.indexOf("document.addEventListener('click'", src.indexOf('function spFinishAsk(')));
  assert.match(fin, /Open the helper/);
  const body = fin.slice(fin.indexOf('const failed = '), fin.indexOf("  go.addEventListener"));
  const toasts = [], opened = [];
  const failed = new Function('window', 'state', 'array', 'd', 'href', body + 'return failed;')({orch:{toast:(...a) => toasts.push(a), close:async () => {}}, LiveLayer:{open:id => opened.push(id)}},
    {tickets:[{id:'t_1', key:'STU-162'}]}, v => v || [], {}, id => id);
  assert.equal(failed({text:'A helper works on STU-162 in this space. Let it finish or stop it first, then finish the space.'}), true);
  assert.doesNotMatch(toasts[0][0], /orch run/);
  return toasts[0][2]().then(() => assert.deepEqual(opened, ['t_1']));
});

test('the dashboard restarted before the reload: the task on its way is named, the ones not sent yet go on', async () => {
  const store = new Map(), before = ctx(store);
  before.c.boot = 'one';
  for (const w of ['Alpha', 'Beta', 'Gamma']) await before.enter(w);
  const after = ctx(store);
  after.c.boot = 'two';
  after.c.spAddResume();
  await after.settle();
  await after.answer({ok:true}); await after.answer({ok:true});
  assert.equal(after.sent.map(a => a.text).join(), 'Beta,Gamma');
  assert.match(after.toasts[0], /“Alpha” may be missing/);
});
