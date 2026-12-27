// ORCH-6262: Settings > Relay, one row per workspace: Ask me first / Start by themselves, and what each click sends.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/settings.js'), 'utf8');
const code = src.slice(src.indexOf('const relayRuleUi'), src.indexOf('function relayRuleLink'));

function setup(rows, {snapshot = false, answer = () => ({ok:true}), after} = {}) {
  let list = rows;
  const calls = [], toasts = [];
  const h = (tag, props, ...kids) => ({tag, props:props || {}, kids:kids.flat().filter(k => k != null && k !== false)});
  const deps = {h, settingsText:h, snapshot, array:v => Array.isArray(v) ? v : [], addons:() => [{name:'x', dashboard:{panel:'phone'}}], relayInfo:() => ({workspaces:list}), render() {},
    act:async (op, args) => { calls.push([op, args]); return answer(op, args); }, refresh:async () => { if (after) list = after; },
    window:{orch:{toast:(text, kind) => toasts.push([text, kind])}}};
  const api = new Function(...Object.keys(deps), code + '\nreturn {relayRuleRow, relayRule};')(...Object.values(deps));
  return {...api, calls, toasts};
}
const flat = n => typeof n === 'string' ? [n] : [n, ...n.kids.flatMap(flat)];
const buttons = row => flat(row).filter(n => n.tag === 'button');
const texts = row => flat(row).filter(n => typeof n === 'string');
const FERN = {id:'ws_fernscout1', name:'Fernscout', online:true, may_ask:true, starts:false, grants:[]};
const KITCHEN = {id:'ws_kitchen001', name:'Kitchen', may_ask:true, starts:true, grants:['g_0123456789abcdef', 'g_fedcba9876543210']};
const click = (id, start) => ({dataset:{ws:id, start:String(start)}});

test('each row shows the rule that is saved', () => {
  const s = setup([FERN, KITCHEN]);
  const on = w => buttons(s.relayRuleRow(w)).filter(b => b.props['aria-pressed'] === 'true').map(b => b.kids[0]);
  assert.deepEqual(on(FERN), ['Ask me first']);
  assert.deepEqual(on(KITCHEN), ['Start by themselves']);
});

test('a workspace that cannot ask here has no choice, unless an old rule is there to take back', () => {
  const s = setup([]);
  assert.equal(buttons(s.relayRuleRow({...FERN, may_ask:false})).length, 0);
  assert.equal(buttons(s.relayRuleRow({...KITCHEN, may_ask:false})).length, 2);
  assert.equal(buttons(s.relayRuleRow({name:'Old', online:true})).length, 0);
});

test('a read-only copy says the rule and offers no click', () => {
  const row = setup([], {snapshot:true}).relayRuleRow(KITCHEN);
  assert.equal(buttons(row).length, 0);
  assert.ok(texts(row).includes('Start by themselves'));
});

test('Start gives the one Always, Ask me first takes every one back', async () => {
  const s = setup([FERN], {after:[{...FERN, starts:true}]});
  await s.relayRule(click(FERN.id, true));
  assert.deepEqual(s.calls, [['contact.give_always', {peer:FERN.id, action:'make_ticket'}]]);
  assert.equal(s.toasts[0][1], 'ok');
  const k = setup([KITCHEN], {after:[{...KITCHEN, starts:false, grants:[]}]});
  await k.relayRule(click(KITCHEN.id, false));
  assert.deepEqual(k.calls, KITCHEN.grants.map(grant => ['contact.take_back', {grant}]));
  assert.deepEqual(k.toasts, [['Kitchen asks you first again.', 'ok']]);
});

test('a click on the choice that is on does nothing', async () => {
  const s = setup([KITCHEN]);
  await s.relayRule(click(KITCHEN.id, true));
  assert.deepEqual([s.calls, s.toasts], [[], []]);
});

test('a refusal, or a rule that is still on afterwards, is never called done', async () => {
  const no = setup([KITCHEN], {answer:() => ({ok:false, text:'Sign in first.'})});
  await no.relayRule(click(KITCHEN.id, false));
  assert.deepEqual(no.toasts, [['Sign in first.', 'error']]);
  const still = setup([KITCHEN]);
  await still.relayRule(click(KITCHEN.id, false));
  assert.equal(still.toasts[0][1], 'error');
});
