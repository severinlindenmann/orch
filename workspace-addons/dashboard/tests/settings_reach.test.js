'use strict';
// ORCH-5235: what Settings > Computers says about a computer in a customer's network.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/settings-reach.js'), 'utf8');

const OK = {customer:'Muster AG', joined:true, checked:true, answers:true, last_seen:'2026-12-28T10:00:00Z', ok_until:'2027-12-01', ok_counts:true, ok_from:'Petra Keller',
  ok_date:'2026-12-02', ok_name:'ok.pdf', ok_back_ms:null, addresses:['db.intern:5432'], computer:'werk-pc-2', switch:{on:true, since:'2026-12-22T08:00:00Z'}, code_a:null};
function page({customers = [], allowed = [], commands = [], away = null, on = true} = {}) {
  const h = (tag, attrs, ...kids) => ({tag, attrs:attrs || {}, dataset:{}, setAttribute() {}, kids:kids.flat(9).filter(x => x != null && x !== false)});
  const asked = [];
  const ctx = vm.createContext({h, settingsText:h, button:(t, c, click) => Object.assign(h('button', {}, t), {click}), array:v => Array.isArray(v) ? v : [], snapshot:false, settingsBusy:new Set(),
    settingsAskedJustNow:() => false, settingsTab:'computers', route:() => ({kind:'settings'}), render() {}, clearTimeout() {}, setTimeout:() => 0, document:{visibilityState:'visible'}, age:() => 'just now',
    window:{UI:{stamp:(v, o) => (o ? 'day ' : 'time ') + v}}, state:{settings:{addons:[{name:'network-reach', active:on}]}},
    fetch:async url => { asked.push(url); return {ok:true, json:async () => ({customers, allowed, commands, away})}; }});
  vm.runInContext(src, ctx);
  const text = n => n == null ? '' : Array.isArray(n) ? n.map(text).join(' ') : typeof n === 'object' ? text(n.kids) : String(n);
  return {asked, draw:async () => { ctx.settingsReach(); await new Promise(r => setTimeout(r, 5)); return text(ctx.settingsReach()).replace(/\s+/g, ' '); }};
}

test('nothing is asked with the add-on off, and nothing is shown without a customer', async () => {
  const off = page({customers:[OK], on:false});
  assert.equal(await off.draw(), '');
  assert.deepEqual(off.asked, []);
  assert.equal(await page().draw(), '');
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

test('a ticket shows who allowed it and when it ends at the latest', async () => {
  const t = await page({customers:[OK], allowed:[{ticket:'t_abc123', key:'ORCH-7', title:'Check the export', customer:'Muster AG', by:'Severin', ends_ms:1.79e12}]}).draw();
  assert.match(t, /ORCH-7 Check the export Allowed by Severin\. Ends when the ticket is done, time .* at the latest\. End now/);
});

test('every reason the add-on knows has plain words here', () => {
  const py = fs.readFileSync(path.join(__dirname, '../../network-reach/src/orch_reach/workspace.py'), 'utf8');
  const why = py.slice(py.indexOf('WHY = {'), py.indexOf('\n}', py.indexOf('WHY = {')));
  const reasons = [...why.matchAll(/^ {4}"([a-z_]+)":/gm)].map(m => m[1]);
  assert.ok(reasons.length > 8);
  for (const r of reasons) assert.match(src, new RegExp('\\b' + r + ':\''), r);
});
