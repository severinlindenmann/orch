// ORCH-6711: Settings > Spare computers asks by itself whether a computer can be reached, right after Add and while
// sending is on; an answer from before a change never wins.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/settings-spare.js'), 'utf8');
const h = (tag, attrs, ...children) => ({tag, attrs, dataset:{}, children:children.flat(Infinity).filter(c => c != null && c !== false), addEventListener() {}, setAttribute() {}});
const text = n => Array.isArray(n) ? Array.from(n).map(text).join(' ') : n == null ? '' : typeof n !== 'object' ? String(n) : Array.from(n.children || []).map(text).join(' ');
const tick = () => new Promise(r => setImmediate(r));

function load() {
  const asked = [], sent = [];
  const c = vm.createContext({h, array:v => Array.isArray(v) ? v : [], snapshot:false, settingsBusy:new Set(), settingsText:(tag, a, t) => h(tag, a, t),
    button:(t, cls, run) => Object.assign(h('button', {}, t), {run}), route:() => ({kind:'settings'}), render() {}, settingsAskedJustNow:() => false, aboutLoading:() => null, window:{orch:{toast() {}}},
    settingsSend:async (op, args) => { sent.push([op, {...args}]); return {ok:true}; },
    fetch:url => new Promise(ok => asked.push({url, answer:doc => { ok({ok:!!doc, json:async () => doc}); return tick(); }}))});
  vm.runInContext(src, c);
  return {c, asked, sent, page:() => text(c.settingsSparePage())};
}
const mac = {name:'spare-mac', ssh:'studio', sessions:2};
const bad = {...mac, room:false, line:'not reached (ssh: x)', help:'Look for a typing mistake in it.', swap:true};
const doc = (computers, on = false) => ({computers, keys:['k'], accounts:['a'], notes:[], projects:[], chosen:{key:'k', account:'a', on}});
const LOST = 'nothing is sent';

test('right after Add the page asks the computer, and says what is wrong', async () => {
  const {c, asked, page} = load();
  page(); await asked[0].answer(doc([]));
  await c.spareSend('spare.add', {}, 'Added.');
  await asked[1].answer(doc([mac]));
  assert.deepEqual(asked.map(a => a.url), ['/api/spare', '/api/spare', '/api/spare?check=1']);
  assert.match(page(), /spare-mac .*Checking…/);
  await asked[2].answer(doc([bad]));
  assert.match(page(), /Not reached .*typing mistake .*can be reached as an address/);
  assert.ok(!page().includes(LOST), 'sending is off');
  assert.equal(asked.length, 3, 'no second check by itself');
});

test('opening the page asks the computers only while sending is on', async () => {
  const off = load(); off.page(); await off.asked[0].answer(doc([mac]));
  assert.equal(off.asked.length, 1);
  const on = load(); on.page(); await on.asked[0].answer(doc([mac], true));
  assert.equal(on.asked[1].url, '/api/spare?check=1');
  assert.ok(!on.page().includes(LOST), 'nothing is claimed before the answer');
  await on.asked[1].answer(doc([bad], true));
  assert.ok(on.page().includes(LOST));
});

test('one computer that can be reached, also a full one, is enough', async () => {
  const {asked, page} = load(); page(); await asked[0].answer(doc([mac], true));
  await asked[1].answer(doc([bad, {name:'full', ssh:'full', sessions:1, room:false, help:null, line:'no room: busy'}], true));
  assert.ok(!page().includes(LOST));
});

test('a change during a slow check: the old answer is dropped, the check runs again', async () => {
  const {c, asked, page} = load(); page(); await asked[0].answer(doc([mac], true));
  const other = {name:'other', ssh:'other', sessions:1};
  await c.spareSend('spare.add', other, 'Added.');
  await asked[2].answer(doc([mac, other], true));
  await asked[1].answer(doc([bad], true));
  assert.match(page(), /other/); assert.ok(!page().includes(LOST));
  assert.equal(asked[3].url, '/api/spare?check=1');
});

test('a check that fails is not asked again and again', async () => {
  const {asked, page} = load(); page(); await asked[0].answer(doc([mac], true));
  await asked[1].answer(null);
  assert.equal(asked.length, 2);
  assert.match(page(), /could not be refreshed/);
});

test('the swap is two ops of the person: add with the fields turned round, then remove', async () => {
  const {c, sent} = load();
  await c.spareSwap(bad);
  assert.deepEqual(sent, [['spare.add', {name:'studio', ssh:'spare-mac', sessions:2}], ['spare.remove', {name:'spare-mac'}]]);
});

test('a swap offered before a change is not kept until a new check offers it again', async () => {
  const {c, asked, page} = load(); page(); await asked[0].answer(doc([mac], true));
  await asked[1].answer(doc([bad], true));
  const other = {name:'studio', ssh:'other', sessions:1};
  await c.spareSend('spare.add', other, 'Added.');
  await asked[2].answer(doc([mac, other], true));
  assert.ok(!page().includes('can be reached as an address'));
});

test('ORCH-6918: a short name on the list is said at its field and nothing is sent', async () => {
  const {c, asked, sent, page} = load(); page(); await asked[0].answer(doc([mac]));
  let send, fields;
  c.spareForm = (title, f, lead, label, run) => { fields = f; send = run; };
  c.spareAdd();
  const [[, name, , wrong], [, host]] = fields;
  Object.assign(name, {value:' spare-mac ', focus() {}}); host.value = 'other';
  assert.equal((await send()).ok, false);
  assert.equal(sent.length, 0);
  assert.equal(wrong.hidden, false);
  assert.equal(wrong.textContent, 'spare-mac is on the list already. Pick another name or remove it first.');
  name.value = 'second';
  await send();
  assert.deepEqual(sent, [['spare.add', {name:'second', ssh:'other', sessions:2}]]);
});
