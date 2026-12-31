'use strict';
// ORCH-5235: what Settings > Computers says about a computer in a customer's network.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/settings-reach.js'), 'utf8');
// the page's own reading of the relay connection (settings.js), not a copy of it
const relayInfo = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/settings.js'), 'utf8').match(/^function relayInfo[^]*?^}\n/m)[0];

const OK = {customer:'Muster AG', joined:true, checked:true, answers:true, last_seen:'2026-12-28T10:00:00Z', ok_until:'2027-12-01', ok_counts:true, ok_from:'Petra Keller',
  ok_date:'2026-12-02', ok_name:'ok.pdf', ok_back_ms:null, addresses:['db.intern:5432'], computer:'werk-pc-2', switch:{on:true, since:'2026-12-22T08:00:00Z'}, code_a:null};
function page({customers = [], allowed = [], commands = [], away = null, on = true, tickets = [], relay = true, owner_only, fail = false} = {}) {
  const h = (tag, attrs, ...kids) => ({tag, attrs:attrs || {}, dataset:{}, setAttribute() {}, kids:kids.flat(9).filter(x => x != null && x !== false)});
  const asked = [], forms = [], sent = [];
  const ctx = vm.createContext({h, settingsText:h, button:(t, c, click) => Object.assign(h('button', {}, t), {click}), array:v => Array.isArray(v) ? v : [], snapshot:false, settingsBusy:new Set(),
    settingsAskedJustNow:() => false, settingsTab:'computers', route:() => ({kind:'settings'}), render() {}, clearTimeout() {}, tickets:() => tickets, clean:s => String(s || ''), spareForm:(...a) => forms.push(a), settingsLoadFailed:(k, t) => t + ' Try again', settingsSend:async (...a) => { sent.push(a); return {ok:true}; }, setTimeout:() => 0, document:{visibilityState:'visible'}, age:() => 'just now',
    window:{orch:{toast() {}}, DashHelpers:{ticketKey:t => t.key}, UI:{stamp:(v, o) => (o ? 'day ' : 'time ') + v}}, state:{settings:{addons:[{name:'network-reach', active:on}, {name:'relay', active:true, detail:{connected:relay}}]}},
    fetch:async url => { asked.push(url); return {ok:!fail, json:async () => owner_only ? {owner_only} : {customers, allowed, commands, away}}; }});
  ctx.addons = () => [{name:'relay', dashboard:{panel:'phone'}}];
  vm.runInContext(relayInfo + src, ctx);
  const text = n => n == null ? '' : Array.isArray(n) ? n.map(text).join(' ') : typeof n === 'object' ? text(n.kids) : String(n);
  const find = (n, key) => n == null || typeof n !== 'object' ? null : n.dataset?.key === key ? n : array(n).concat(array(n.kids)).map(k => find(k, key)).find(Boolean) || null;
  const array = v => Array.isArray(v) ? v : [];
  return {asked, forms, sent, text, find:key => find(ctx.settingsReach(), key), draw:async () => { ctx.settingsReach(); await new Promise(r => setTimeout(r, 5)); return text(ctx.settingsReach()).replace(/\s+/g, ' '); }};
}

test('nothing is asked with the add-on off, and another person than the owner sees nothing', async () => {
  const off = page({customers:[OK], on:false});
  assert.equal(await off.draw(), '');
  assert.deepEqual(off.asked, []);
  assert.equal(await page({owner_only:true}).draw(), '');
});

test('the first customer is added from the page, and without a relay the page says what comes first', async () => {
  const p = page();
  assert.match(await p.draw(), /In a customer’s network No customer computer yet .*written ok\. Add customer computer/);
  p.find('reach-add').click();
  assert.deepEqual([p.forms[0][0], p.forms[0][3]], ['Add a customer computer', 'Add customer']);
  const none = page({relay:false});
  assert.match(await none.draw(), /Connect the relay first\. Open Relay settings/);
  assert.equal(none.find('reach-add'), null);
  const failed = await page({fail:true}).draw();
  assert.match(failed, /could not be loaded\. Try again/);
  assert.doesNotMatch(failed, /No customer computer yet/, 'a list that was not read is not an empty one');
});

test('the first thing that stops a customer is what the page says', async () => {
  for (const [change, says, not] of [
    [{}, /Muster AG On answered just now/, /Check again/],
    [{switch:{on:false, since:'2026-12-22T08:00:00Z'}}, /Switched off by the customer, since day 2026-12-22/, /Check again/],
    [{answers:false}, /Cannot be reached since time .*Commands can’t run there now.*Check again/],
    [{checked:false}, /Codes not compared.*orch-reach check/],
    [{checked:false, code_a:'123456'}, /Read this code out by phone: 123 456\..*Enter their code/],
    [{joined:false, checked:false, computer:''}, /Not connected yet.*New code.*None yet/],
    [{ok_counts:false}, /Ok ended.*Nothing runs there any more.*Add the new ok/, /the ticket asks you/],
    [{ok_counts:false, ok_back_ms:1.79e12}, /Ok taken back/],
  ]) {
    const t = await page({customers:[{...OK, ...change}]}).draw();
    assert.match(t, says);
    if (not) assert.doesNotMatch(t, not);
  }
  const away = await page({customers:[OK], away:'no relay'}).draw();
  assert.match(away, /The relay cannot be reached now.*Not known now/);
  assert.doesNotMatch(away, /answered/);
});

test('no answer says that it is not known whether the command ran, and nothing offers to send it again', async () => {
  const run = (state, reason) => ({id:'rq_1', ticket:'t_abc123', key:'ORCH-7', customer:'Muster AG', command:'ls /archive', at_ms:1.79e12, state, reason});
  const t = await page({customers:[OK], commands:[run('no_answer')]}).draw();
  assert.match(t, /ls \/archive.*it is not known whether it ran No answer/);
  assert.doesNotMatch(t, /again/i);
  assert.match(await page({customers:[OK], commands:[run('refused', 'not_listed')]}).draw(), /not on the customer’s list Refused/);
  assert.match(await page({customers:[OK], commands:[run('failed', 'interrupted')]}).draw(), /not known how far it got Failed/);
  assert.doesNotMatch(await page({customers:[OK], commands:[{...run('done'), customer:'Other'}]}).draw(), /ls \/archive/, 'another customer’s command');
});

test('a command that ended with an error is Failed, never Done (ORCH-6916)', async () => {
  const run = more => ({id:'rq_1', ticket:'t_abc123', key:'ORCH-7', customer:'Muster AG', command:'ls /archive', at_ms:1.79e12, state:'done', ...more});
  const says = async more => page({customers:[OK], commands:[run(more)]}).draw();
  const bad = await says({exit:2});
  assert.match(bad, /ORCH-7 · it ended with an error Failed/);
  assert.doesNotMatch(bad, /Done/);
  for (const well of [{exit:0}, {exit:null}, {}]) {  // {}: an add-on from before this told no number
    const t = await says(well);
    assert.match(t, /ORCH-7 Done/);
    assert.doesNotMatch(t, /Failed|error/);
  }
});

test('a ticket shows who allowed it and when it ends at the latest', async () => {
  const t = await page({customers:[OK], allowed:[{ticket:'t_abc123', key:'ORCH-7', title:'Check the export', customer:'Muster AG', by:'Severin', ends_ms:1.79e12}]}).draw();
  assert.match(t, /ORCH-7 Check the export Allowed by Severin\. Ends when the ticket is done, time .* at the latest\. End now/);
});

test('a person allows a ticket: only open ones of this workspace that are not allowed yet, those at work first', async () => {
  const t = (id, more) => ({id, key:id.toUpperCase(), title:'T ' + id, status:'ready', updated_at:'2026-12-01', ...more});
  const tickets = [t('a1'), t('a2', {status:'active'}), t('a3', {status:'done'}), t('a4', {ext:{relay:{origin:'workspace'}}}), t('a5', {general:true}), t('a6'), t('a7', {updated_at:'2026-12-05'})];
  const p = page({customers:[OK], allowed:[{ticket:'a6', key:'A6', title:'', customer:'Muster AG', by:'Severin', ends_ms:1.79e12}], tickets});
  assert.match(await p.draw(), /Allowed for A6 .*End now.*Another ticket Each ticket needs your ok\. Allow a ticket/);
  p.find('reach-allow-Muster AG').click();
  const [title, [[, pick, ends]], lead, label, send] = p.forms[0];
  assert.deepEqual([title, label], ['Allow a ticket', 'Allow']);
  assert.match(lead, /at Muster AG, only to db\.intern:5432\./);
  assert.match(ends, /7 days at the latest/);
  assert.deepEqual(pick.kids.map(o => o.attrs.value), ['a2', 'a7', 'a1']);
  pick.value = 'a7';
  await send();
  assert.equal(JSON.stringify(p.sent[0].slice(0, 2)), JSON.stringify(['reach.allow', {ticket:'a7', customer:'Muster AG'}]));
  for (const change of [{ok_counts:false}, {checked:false}]) assert.doesNotMatch(await page({customers:[{...OK, ...change}], tickets}).draw(), /Allow a ticket/);
  assert.doesNotMatch(await page({customers:[OK]}).draw(), /Allow a ticket/, 'no ticket to allow');
});

test('every reason the add-on knows has plain words here', () => {
  const py = fs.readFileSync(path.join(__dirname, '../../network-reach/src/orch_reach/workspace.py'), 'utf8');
  const why = py.slice(py.indexOf('WHY = {'), py.indexOf('\n}', py.indexOf('WHY = {')));
  const reasons = [...why.matchAll(/^ {4}"([a-z_]+)":/gm)].map(m => m[1]);
  assert.ok(reasons.length > 8);
  for (const r of reasons) assert.match(src, new RegExp('\\b' + r + ':\''), r);
});
