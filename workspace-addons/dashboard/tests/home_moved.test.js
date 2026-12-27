'use strict';
// ORCH-4795: Insights is part of Usage now. A workspace that had only Insights gets one row on Home, with Not now and
// Turn on Usage; nothing is turned on before the person says so in the window that says what it does.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const read = f => fs.readFileSync(path.join(WEB, f), 'utf8');
const h = (tag, attrs = {}, ...children) => ({tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false), dataset:{}});
const nodes = n => n && typeof n === 'object' ? [n, ...n.children.flatMap(nodes)] : [];
const words = n => nodes(n).flatMap(x => x.children).filter(x => typeof x === 'string').join(' ');
const ROW = {id:'core:moved:insights', source:'core', kind:'addon:moved', ticket:null, title:'Insights is now part of Usage.',
  text:'Turn on Usage to see your numbers again. It sets no limits and switches no accounts until you say so.', turn_on:{name:'usage', label:'Usage', old:'insights'}};

function page(answer = {ok:true}) {
  const sent = [], opened = [], said = [];
  const c = {h, window:{DashHelpers:require(path.join(WEB, 'helpers.js')), orch:{toast:(t, k) => said.push([t, k])}}, document:{addEventListener(){}, getElementById:() => null}, addEventListener(){},
    array:v => Array.isArray(v) ? v : [], clean:String, snapshot:false, locks:new Set(), state:{settings:{}}, localStorage:{getItem:() => null}, render(){},
    button:(label, cls, fn) => { const b = h('button', {className:'btn ' + cls}, label); b.onclick = fn; return b; },
    act:async (op, args) => { sent.push([op, {...args}]); return answer; }, addonCatalog:(...a) => opened.push(a)};
  vm.createContext(c); vm.runInContext(read('pages/home.js'), c);
  const row = c.noteRow(ROW), press = key => nodes(row).find(n => n.dataset?.key === 'need-core:moved:insights-' + key);
  return {row, press, sent, opened, said, c};
}

test('the row says it in two sentences and has two plain buttons, no filled one', () => {
  const {row} = page();
  assert.match(words(row), /Insights is now part of Usage\. Turn on Usage to see your numbers again\./);
  const buttons = nodes(row).filter(n => n.tag === 'button');
  assert.deepEqual(buttons.map(words), ['Not now', 'Turn on Usage']);
  assert.ok(buttons.every(b => !/primary/.test(b.attrs.className)), 'Home keeps its one filled button');
});

test('Turn on Usage opens the window that says what it does; the click itself turns nothing on', async () => {
  const p = page();
  await p.press('on').onclick();
  assert.deepEqual(p.opened, [[null, 'usage', true]]);
  assert.deepEqual(p.sent, []);
});

test('Not now puts the row away for good, and a refusal is said', async () => {
  const p = page();
  await p.press('later').onclick();
  assert.deepEqual(p.sent, [['addon.dismiss', {name:'insights'}]]);
  assert.deepEqual(p.said, [['You can turn it on later in Settings › Add-ons.', 'ok']]);
  const no = page({ok:false, text:'Not possible.'});
  await no.press('later').onclick();
  assert.deepEqual(no.said, [['Not possible.', 'error']]);
  assert.equal(no.c.locks.size, 0);
});

test('for a person who is not the owner both buttons are greyed (ORCH-4980)', () => {
  const {OWNER_CONTROLS} = require(path.join(WEB, 'pages/owneronly.js'));
  const [sel] = OWNER_CONTROLS.find(([, op]) => op === 'addon.dismiss');
  assert.equal(sel, '[data-key^="need-core:moved:"] button');
  assert.ok(page().row.attrs['data-key'].startsWith('need-core:moved:'), 'the row carries the key the rule looks for');
});
