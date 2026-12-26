'use strict';
// ORCH-5761: a switch that is on while Automation does not run says so where it is, with the button that ends it.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const read = f => fs.readFileSync(path.join(WEB, 'pages', f), 'utf8');
const h = (tag, attrs, ...children) => ({tag, attrs:attrs || {}, children:children.flat(Infinity).filter(c => c != null && c !== false)});
const all = (n, f) => !n || typeof n !== 'object' ? [] : [...(f(n) ? [n] : []), ...n.children.flatMap(x => all(x, f))];
const byKey = (n, key) => all(n, x => x.attrs['data-key'] === key)[0];
const text = n => typeof n === 'string' ? n : n.children.map(text).join('');
const pageNotice = o => h('div', {'data-key':o.dataKey}, o.what + ' ' + o.still, o.action);
const ADDON = {name:'automation', panel:'repeats'};

function page({on = false, settings = {}} = {}) {
  const said = [], sent = [];
  const c = vm.createContext({h, snapshot:false, state:{needs:[], settings:{addons:[ADDON], ...settings}}, iconEl:() => null, fragment:(...k) => h('f', {}, ...k),
    window:{DashHelpers:require(path.join(WEB, 'helpers.js')), orch:{toast:t => said.push(t)}}, addons:() => on ? [{name:'automation', dashboard:{panel:'repeats'}}] : [],
    array:v => Array.isArray(v) ? v : [], settingsBusy:new Set(), settingsPending:new Map(), settingsSaving:() => null, neverMoreRow:() => null, pageNotice, href:id => id, document:{visibilityState:'hidden'},
    addonSettingsPlace:n => '#settings/addons/' + n, settingsText:(tag, a, t) => h(tag, a, t), render:() => {}, act:async (op, args) => { sent.push([op, {...args}]); return {ok:true}; }, said, sent});
  vm.runInContext(read('queue.js') + '\nqueueFollow = () => {}; queueLoad = () => {};', c);
  vm.runInContext(read('settings-limits.js'), c);
  return c;
}
const queue = (c, settings) => { c.d = {settings:{auto_max:3, ...settings}, running:[], line:[], backlog:1}; return vm.runInContext('qUi.data = d; queuePage()', c); };

test('the queue page says that nothing starts, and how to start it', () => {
  const stopped = byKey(queue(page({on:true}), {dispatcher:true, runs:false}), 'queue-idle');
  assert.match(text(stopped), /Nothing starts by itself until Automation runs\. It is stopped here\.Start Automation/);
  assert.equal(byKey(stopped, 'queue-idle-start').attrs['data-action'], 'start');
  const off = byKey(queue(page(), {dispatcher:true, runs:false}), 'queue-idle');
  assert.equal(byKey(off, 'queue-idle-on').attrs.href, '#settings/addons/automation');
});

test('nothing is said while the switch is off, while Automation runs, or with an older core', () => {
  for (const s of [{dispatcher:false, runs:false}, {dispatcher:true, runs:true}, {dispatcher:true, runs:null}, {dispatcher:true}])
    assert.equal(byKey(queue(page({on:true}), s), 'queue-idle'), undefined);
});

test('turning it on never promises starts that nothing makes', async () => {
  for (const [runs, words] of [[false, /Nothing starts by itself until Automation runs/], [true, /orch now starts tickets by itself, up to 3 helpers at once/]]) {
    const c = page({on:true});
    queue(c, {dispatcher:false, runs});
    await vm.runInContext("queueSet('dispatcher', true)", c);
    assert.match(c.said[0], words);
  }
});

test('Settings, Limits says the same under the switch', () => {
  const limits = (value, run) => { const c = page({on:true}); c.s = {passes_run:run, setting_rules:[{key:'workflow.dispatcher', rule:'person', value}]}; return vm.runInContext('slHelpersCard(s)', c); };
  const key = 'set-idle-workflow.dispatcher';
  assert.match(text(byKey(limits(true, false), key)), /Nothing starts by itself until Automation runs/);
  for (const [v, run] of [[false, false], [true, true], [true, null]]) assert.equal(byKey(limits(v, run), key), undefined);
});

// ORCH-5821: the switch came with the files: it says so, and one press turns it on here.
test('a switch that came with the files starts nothing and has one button', async () => {
  const c = page({on:true}), notice = byKey(queue(c, {dispatcher:true, runs:true, not_here:['workflow.dispatcher']}), 'queue-idle');
  assert.match(text(notice), /Nothing starts by itself on this computer until you turn it on here\. It came turned on with this workspace\.Turn on here/);
  const b = byKey(notice, 'queue-idle-here');
  assert.deepEqual([b.attrs['data-action'], b.attrs['data-keys']], ['switch-here', 'workflow.dispatcher']);
  await vm.runInContext("turnOnHere(['workflow.dispatcher', 'workflow.away', 'workflow.reviewer_answers'])", c);
  assert.deepEqual(c.sent, [['setting.set', {key:'workflow.dispatcher', value:'on'}], ['away.set', {on:true}], ['setting.set', {key:'workflow.reviewer_answers', value:'on'}]]);
  assert.deepEqual(c.said, ['Turned on here.']);
});

test('it is said only under the switch it is about, and Automation that is off comes first', () => {
  const other = queue(page({on:true}), {dispatcher:true, runs:true, not_here:['workflow.away']});
  assert.equal(byKey(other, 'queue-idle'), undefined);
  const both = byKey(queue(page({on:true}), {dispatcher:true, runs:false, not_here:['workflow.dispatcher']}), 'queue-idle');
  assert.match(text(both), /until Automation runs/);
  const c = page({on:true});
  c.s = {passes_run:true, not_here:['workflow.dispatcher'], setting_rules:[{key:'workflow.dispatcher', rule:'person', value:true}]};
  assert.match(text(byKey(vm.runInContext('slHelpersCard(s)', c), 'set-idle-workflow.dispatcher')), /until you turn it on here/);
});
