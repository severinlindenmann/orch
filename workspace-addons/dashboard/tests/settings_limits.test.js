// ORCH-5017: Settings > Limits holds every cap in three cards (Helpers, Money, This computer), each setting has the
// one name Tickets > Queue uses for its quick control, and who may change them is said once, on top.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const pages = path.join(__dirname, '../src/orch_dashboard/web/pages');
const read = name => fs.readFileSync(path.join(pages, name), 'utf8');
const h = (tag, attrs, ...children) => ({tag, attrs, children:children.flat(Infinity).filter(c => c != null && c !== false)});
// (Array.from: lists made inside the vm context are not this file's Array)
const all = (n, f) => Array.isArray(n) ? Array.from(n).flatMap(x => all(x, f)) : !n || typeof n !== 'object' ? [] : [...(f(n) ? [n] : []), ...Array.from(n.children || []).flatMap(x => all(x, f))];
const text = n => Array.isArray(n) ? n.map(text).join(' ') : n == null ? '' : typeof n !== 'object' ? String(n) : (n.children || []).map(text).join(' ');
const key = (n, k) => all(n, x => x.attrs?.['data-key'] === k)[0];
// The five settings that had two names (the ticket's note.md): [setting, the one name]
const NAMES = [['workspace.auto_max', 'Helpers working at once'], ['workspace.live_max', 'Never more than'], ['workflow.dispatcher', 'Start tickets by themselves'],
  ['workflow.prepare_on_save', 'Prepare new tickets when I save'], ['workflow.budget_cap_percent', 'Use of the weekly budget']];
const OLD = ['Helpers at once', 'Start waiting tickets by budget', 'Prepare tickets when I save', 'Prepare new tickets right away'];

function load() {
  const src = read('settings.js');
  const part = (from, to) => src.slice(src.indexOf(from), src.indexOf(to));
  const c = vm.createContext({h, array:v => Array.isArray(v) ? v : [], snapshot:false, settingsBusy:new Set(), settingsPending:new Map(), settingsSaving:() => null,
    settingsText:(tag, a, t) => h(tag, a, t), state:{}, render() {}, document:{querySelector:() => null}, window:{orch:{toast() {}}},
    subscriptionStops:s => h('div', {'data-key':'settings-section-stops'}, 'stops of ' + s.usage_stops.accounts.length)});
  vm.runInContext(part('const LIVE_MAX_CHOICES', 'function shareCard') + part('function prepareRow', 'async function prepareSwitch') + read('settings-limits.js'), c);
  return c;
}
const rule = (key, value) => ({key, rule:'stricter', value});
const settings = (more = {}) => ({live_max:null, prepare_on_save:true, prepare_cost:'about $0.50', helpers_now:{line:'Now: 2 of 3 working, 1 in line.'},
  budget:{used:61, word:'on pace'},
  setting_rules:[rule('workspace.auto_max', 3), rule('workflow.dispatcher', true), rule('workflow.budget_cap_percent', 100), rule('workflow.prepare_daily_limit', 30),
    rule('workspace.background_max', 4), rule('workspace.live_idle_minutes', 60)],
  usage_stops:{accounts:[{id:'n', label:'NORTHWIND', type:'subscription', rows:[{window:'5h', stop:70}, {model:'fable', label:'Fable', stop:48}, {window:'week', stop:null}]},
    {id:'k', label:'Key', type:'api-key', rows:[]}]}, ...more});

test('Limits: three cards hold every cap, each row with its one name, in the order of the proposal', () => {
  const c = load(), page = c.settingsLimitsPage(settings());
  const section = k => key(page, 'settings-section-' + k);
  const names = k => all(section(k), n => n.tag === 'h3').map(n => text(n).trim());
  assert.deepEqual(all(page, n => n.tag === 'h2').map(text), ['Helpers', 'Money', 'This computer']);
  assert.deepEqual(names('limits-helpers'), ['Helpers working at once', 'Never more than', 'Start tickets by themselves']);
  assert.deepEqual(names('limits-money'), ['Use of the weekly budget', 'Where each account stops', 'Prepare new tickets when I save', 'Tickets prepared per day']);
  assert.deepEqual(names('limits-computer'), ['Background tasks', 'Close a quiet live session after']);
  for (const old of OLD) assert.ok(!text(page).includes(old), old);
});

test('Limits: the weekly budget use and the hard limit are set here, with the commands Queue sends', () => {
  const c = load(), page = c.settingsLimitsPage(settings());
  const cap = key(page, 'set-num-workflow.budget_cap_percent');
  assert.equal(cap.value, '100'); assert.equal(cap.attrs['data-setting-num'], 'workflow.budget_cap_percent');
  assert.deepEqual(all(cap, n => n.tag === 'option').map(text), ['up to 50 %', 'up to 55 %', 'up to 60 %', 'up to 65 %', 'up to 70 %', 'up to 75 %', 'up to 80 %', 'up to 85 %', 'up to 90 %', 'up to 95 %', 'up to 100 %']);
  assert.equal(text(key(page, 'set-budget-line')), '61 % of this week used, on pace.');
  assert.equal(key(page, 'settings-live-max').value, 'none', 'Never more than shows with no limit set too');
  assert.equal(key(c.settingsLimitsPage(settings({live_max:4})), 'settings-live-max').value, '4');
  assert.equal(key(page, 'settings-switch-prepare').attrs['data-action'], 'prepare-set');
  const queue = read('queue.js');
  for (const op of ["act('setting.set', {key:'workflow.budget_cap_percent', value:v})", "act('live.set', {max:v})", "act('prepare.set', {on:v})", "act('setting.set', {key:'workspace.auto_max', value:v})"]) assert.ok(queue.includes(op), op);
});

test('Limits: who may change the numbers is said once on top, never under each row', () => {
  const c = load(), page = c.settingsLimitsPage(settings());
  assert.equal(text(key(page, 'set-limits-who')), 'Every cap in one place. A helper may lower these; only you raise them.');
  assert.equal(all(page, n => String(n.attrs?.['data-key'] || '').startsWith('set-who-')).length, 0);
  assert.ok(!/Helpers may only make it stricter|Only you turn this on/.test(text(page)));
  // other pages keep the line under each row
  assert.equal(text(key(c.slRow(settings(), 'workflow.dispatcher'), 'set-who-workflow.dispatcher')), 'Only you turn this on');
});

test('Limits: Where each account stops says the stops in one line; Change opens them under the Money card, Done closes them', () => {
  const c = load();
  let page = c.settingsLimitsPage(settings());
  assert.equal(text(key(page, 'set-stops-line')), 'NORTHWIND: 5 hours 70 %, Fable 48 %, week no stop');
  const open = key(page, 'set-stops-open');
  assert.equal(text(open), 'Change'); assert.equal(open.attrs['aria-expanded'], 'false'); assert.equal(open.attrs['data-action'], 'setting-stops-open');
  assert.equal(key(page, 'settings-section-stops'), undefined);
  c.settingStopsOpen(true);
  page = c.settingsLimitsPage(settings());
  assert.equal(text(key(page, 'set-stops-open')), 'Done'); assert.equal(key(page, 'set-stops-open').attrs['aria-expanded'], 'true');
  assert.ok(key(key(page, 'settings-section-limits-money'), 'settings-section-stops'), 'the stops open inside Money');
  c.settingStopsOpen(false);
  assert.equal(key(c.settingsLimitsPage(settings()), 'settings-section-stops'), undefined);
  // no Usage add-on, or no subscription: no row, and the rest of Money stays
  const none = c.settingsLimitsPage(settings({usage_stops:null, budget:null}));
  assert.equal(key(none, 'set-row-stops'), undefined); assert.equal(key(none, 'set-budget-line'), undefined);
  assert.ok(key(none, 'set-num-workflow.budget_cap_percent'));
});

test('one name per setting: Queue, Settings, the core and docs/wording.md say the same five names', () => {
  const queue = read('queue.js'), limits = read('settings-limits.js'), settingsJs = read('settings.js');
  const wording = fs.readFileSync(path.join(__dirname, '../../../docs/wording.md'), 'utf8');
  for (const [setting, name] of NAMES) {
    assert.ok(queue.includes("'" + name + "'"), 'Queue: ' + name);
    assert.ok((limits + settingsJs).includes("'" + name + "'"), 'Settings: ' + name);
    assert.ok(wording.includes(name) && wording.includes('`' + setting + '`'), 'docs/wording.md: ' + name);
  }
  for (const old of OLD) for (const [where, src] of [['queue.js', queue], ['settings-limits.js', limits], ['settings.js', settingsJs]]) assert.ok(!src.includes("'" + old + "'") && !src.includes('“' + old + '”'), where + ' still says ' + old);
  const app = fs.readFileSync(path.join(pages, '../app.js'), 'utf8');
  assert.ok(app.includes("action === 'setting-stops-open'"), 'the Change button is wired');
});
