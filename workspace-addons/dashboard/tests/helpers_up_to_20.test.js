'use strict';
// ORCH-4737 (owner, 22 Dec): up to 20 helpers on the Queue tab and in Settings > Limits, and one short line while
// Monitor holds new helpers because the computer is busy.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const H = require(path.join(WEB, 'helpers.js'));
const read = f => fs.readFileSync(path.join(WEB, 'pages', f), 'utf8');
const h = (tag, attrs, ...children) => ({tag, attrs:attrs || {}, children:children.flat(Infinity).filter(c => c != null && c !== false)});
const all = (n, f) => !n || typeof n !== 'object' ? [] : [...(f(n) ? [n] : []), ...n.children.flatMap(x => all(x, f))];
const byKey = (n, key) => all(n, x => x.attrs['data-key'] === key)[0];
const HOLD = {id:'monitor:hold-1', kind:'monitor:hold', text:'Processor overloaded: new helpers wait: this computer load_per_core 1.3'};
const DISK = {id:'monitor:hold-2', kind:'monitor:hold', text:'Disk nearly full: new helpers wait: / free_gb 8.0 GB'};
const BUSY = 'This computer is busy: new helpers wait.';

function page(needs = []) {
  const sent = [];
  const c = vm.createContext({h, snapshot:false, state:{needs}, window:{DashHelpers:H}, iconEl:() => null, fragment:(...k) => h('f', {}, ...k),
    array:v => Array.isArray(v) ? v : [], settingsBusy:new Set(), settingsPending:new Map(), settingsSaving:() => null, neverMoreRow:() => null,
    settingsText:(tag, a, t) => h(tag, a, t), sent});
  vm.runInContext(read('queue.js') + '\nqueueSet = (id, v) => { sent.push([id, v]); };', c);
  vm.runInContext(read('settings-limits.js'), c);
  return c;
}
const queue = (c, settings, target) => { c.d = {settings, target}; return vm.runInContext('qUi.data = d; queueSettings(d)', c); };
const step = (c, id, dir) => { c.b = {dataset:{set:id, dir:String(dir)}, closest:() => null, getAttribute:() => null}; vm.runInContext("queueAction('queue-step', b)", c); return c.sent.pop(); };

test('Queue tab: both numbers go up to 20 and stop there', () => {
  const c = page();
  let el = queue(c, {auto_max:10, live_max:10});
  assert.equal(byKey(el, 'queue-step-auto1').attrs['aria-disabled'], 'false', '10 is no longer the top');
  assert.deepEqual([...step(c, 'auto', 1)], ['auto', 11]);
  assert.deepEqual([...step(c, 'live', 1)], ['live', 11]);
  el = queue(c, {auto_max:20, live_max:20});
  assert.equal(byKey(el, 'queue-step-auto1').attrs['aria-disabled'], 'true');
  assert.deepEqual([...step(c, 'auto', 1)], ['auto', 20]);
  assert.deepEqual([...step(c, 'live', 1)], ['live', null], 'above 20 comes No limit');
});

test('the busy hint shows only while Monitor holds new helpers for load or memory', () => {
  assert.equal(H.computerBusy([HOLD]), BUSY);
  assert.equal(H.computerBusy([{...HOLD, text:'Memory almost full: new helpers wait: this computer memory_pct 93 %'}]), BUSY);
  for (const rows of [undefined, [], [DISK], [{...HOLD, stale:true}], [{...HOLD, kind:'monitor:alert'}]]) assert.equal(H.computerBusy(rows), '');
});

test('the hint is on the Queue tab and under Helpers working at once, never twice', () => {
  const settings = line => ({setting_rules:[{key:'workspace.auto_max', rule:'stricter', value:3}], helpers_now:{line}});
  const limits = (c, line) => { c.s = settings(line); return vm.runInContext('slHelpersCard(s)', c); };
  const c = page([HOLD]);
  assert.equal(byKey(queue(c, {auto_max:3}), 'queue-busy').children[0], BUSY);
  assert.equal(byKey(limits(c, 'Now: 2 of 3 working.'), 'set-helpers-busy').children[0], BUSY);
  assert.equal(byKey(queue(c, {auto_max:3, dispatcher:true}, {target:0, held:'the computer is busy (load 20 on 16 cores)'}), 'queue-busy'), undefined);
  assert.equal(byKey(limits(c, 'Now: 2 of 3 working, 1 in line: Monitor: Processor overloaded.'), 'set-helpers-busy'), undefined);
  const calm = page([]);
  assert.equal(byKey(queue(calm, {auto_max:3}), 'queue-busy'), undefined);
  assert.equal(byKey(limits(calm, 'Now: 2 of 3 working.'), 'set-helpers-busy'), undefined);
});
