'use strict';
// ORCH-4795: Settings › This workspace, What helpers did: how long it is kept, what is shared, and deleting one
// ticket's details. It belongs to orch itself, so it is there with every add-on off.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const h = (tag, attrs = {}, ...children) => ({tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false && x !== '')});
const nodes = n => Array.isArray(n) ? n.flatMap(nodes) : n && typeof n === 'object' ? [n, ...n.children.flatMap(nodes)] : [];
const words = n => nodes(n).flatMap(x => x.children).filter(x => typeof x === 'string').join(' ');
const RECORDED = {keep_days:90, max_mb:2048, share_counts:true, share_names:false, share_blocked:null, detail_mb:312};
const TICKETS = [{id:'t_aaaaaa', key:'ORCH-1', title:'Old one', updated_at:'2026-12-01T08:00:00Z'}, {id:'t_bbbbbb', key:'ORCH-2', title:'New one', updated_at:'2026-12-20T08:00:00Z'}];

function page(recorded = {}, extra = {}) {
  const saved = [], sent = [], asked = [];
  const c = {h, snapshot:false, settingsBusy:new Set(), settingsPending:new Map(), settingsSaving:() => null, settingsText:h, clean:String, array:v => Array.isArray(v) ? v : [],
    window:{DashHelpers:{ticketKey:t => t.key}, orch:{toast(){}}}, addons:() => [], state:{tickets:TICKETS, runs:{}}, namedSection:(id, title, ...kids) => h('section', {id}, title, ...kids),
    settingSave:(...a) => saved.push(a), settingsSend:async (op, args) => { sent.push([op, {...args}]); return {ok:true}; }, settingsConfirm:(...a) => asked.push(a), ...extra};
  vm.createContext(c); vm.runInContext(fs.readFileSync(path.join(WEB, 'pages/settings-recorded.js'), 'utf8'), c);
  const tree = c.recordedSection({recorded:recorded && {...RECORDED, ...recorded}});
  return {tree, saved, sent, asked, find:key => nodes(tree).find(n => n.attrs?.['data-key'] === key)};
}

test('each choice is saved under its own insights setting', () => {
  const p = page(), keep = p.find('set-pick-insights.keep_days'), max = p.find('set-pick-insights.max_mb');
  assert.equal(keep.value, '90'); assert.equal(max.value, '2048');
  keep.value = '30'; keep.onchange();
  p.find('set-switch-insights.share_names').onclick();
  assert.deepEqual(p.saved, [['insights.keep_days', '30'], ['insights.share_names', 'on', true]]);
});

test('a value set in the terminal is shown as it is', () => {
  const keep = page({keep_days:45}).find('set-pick-insights.keep_days');
  assert.equal(keep.value, '45');
  assert.match(words(keep), /^45 days/);
});

test('sharing that is not possible here is off, cannot be pressed and says why', () => {
  const p = page({share_blocked:'off_by_admin'}), sw = p.find('set-switch-insights.share_counts');
  assert.equal(sw.attrs.disabled, true); assert.equal(sw.attrs['aria-checked'], false);
  assert.match(words(p.tree), /Your admin switched this off\./);
});

test('deleting starts at the newest ticket, says what goes, and only its Yes sends it', async () => {
  const p = page();
  assert.equal(p.find('recorded-ticket').value, 't_bbbbbb');
  p.find('recorded-delete').onclick();
  assert.deepEqual(p.sent, []);
  const [title, text, , yes, run, tone] = p.asked[0];
  assert.equal(title, 'Delete the details?'); assert.equal(yes, 'Delete details'); assert.equal(tone, 'danger');
  assert.match(text, /^ORCH-2 New one: .*The ticket and the counts stay\.$/);
  await run();
  assert.deepEqual(p.sent, [['record.delete', {ticket:'t_bbbbbb'}]]);
});

test('no section in a shared copy or with an older orch, no delete without tickets', () => {
  assert.equal(page({}, {snapshot:true}).tree, null);
  assert.equal(page(null).tree, null);
  assert.equal(page({}, {state:{tickets:[]}}).find('recorded-delete'), undefined);
});
