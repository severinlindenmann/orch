// ORCH-4848: Settings > Your helper > Subscriptions. An empty 5 hours stop is no "No stop": Usage sends new helpers
// elsewhere from its built-in 90 %, so the field shows 90, marked as the default (owner's pick on the ticket).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/settings.js'), 'utf8');
const part = src.slice(src.indexOf('const settingsStopSaved'), src.indexOf('function helperNeedsCard'));

function load(sent = [], toasts = []) {
  const h = (tag, props, ...kids) => ({tag, props, kids: kids.flat(9).filter(k => k != null && k !== false),
    style: {vars: {}, setProperty(k, v) { this.vars[k] = v; }}, on: {}, value: props.value,
    addEventListener(name, fn) { this.on[name] = fn; }, setAttribute() {}, removeAttribute() {}});
  const env = {h, array: v => Array.isArray(v) ? v : [], snapshot: false, settingsBusy: new Set(), render() {},
    window: {orch: {toast: t => toasts.push(t)}}, settingsSend: async (_n, args) => { sent.push(args.target); return {ok: true}; }};
  return new Function(...Object.keys(env), part + '; return {stopRow, subscriptionStops};')(...Object.values(env));
}
const text = n => typeof n === 'object' ? n.kids.map(text).join('') : String(n);
const find = (n, ok) => typeof n !== 'object' ? null : ok(n) ? n : n.kids.map(k => find(k, ok)).find(Boolean) || null;
const field = row => find(row, n => n.tag === 'input');
const bar = row => find(row, n => /^stop-bar( |$)/.test(n.props.className || ''));
const acc = {id: 'a_1', label: 'NORTHWIND'};
const five = more => ({window: '5h', used: 92, stop: null, default_stop: 90, ...more});

test('no own stop at 92 % of the 5 hours: 90 in the field, marked as the default, and the row is past its stop', () => {
  const row = load().stopRow(acc, five());
  assert.equal(field(row).props.value, '');
  assert.equal(field(row).props.placeholder, '90');
  assert.match(field(row).props['aria-label'], /empty means the default, 90%/);
  assert.match(text(row), /default/);
  assert.match(bar(row).props.className, /is-at/);
  assert.equal(bar(row).style.vars['--stop'], '90');
  // soft: with no room anywhere else, helpers still start here (switching.judge), so never plainly "go to the next one"
  assert.match(text(row), /Past its stop: .* the next one that has room\./);
});

test('an own stop is shown as before, without the default mark', () => {
  const row = load().stopRow(acc, five({stop: 95}));
  assert.equal(field(row).props.value, '95');
  assert.doesNotMatch(text(row), /default|its stop/);
  assert.equal(bar(row).style.vars['--stop'], '95');
});

test('a week with no stop still says No stop', () => {
  const row = load().stopRow(acc, {window: 'week', used: 99, stop: null, default_stop: null});
  assert.equal(field(row).props.placeholder, 'No stop');
  assert.match(bar(row).props.className, /is-none/);
  assert.doesNotMatch(text(row), /default|its stop/);
});

test('emptying an own 5 hours stop removes it and the row goes back to the default', async () => {
  const sent = [], r = five({stop: 70}), {stopRow} = load(sent), input = field(stopRow(acc, r));
  input.value = '';
  await input.on.change();
  assert.deepEqual(sent, ['a_1:5h:none']);
  assert.equal(field(stopRow(acc, r)).props.placeholder, '90');
});

test('the text above the rows and the refused number say what an empty field means', async () => {
  const toasts = [], {stopRow, subscriptionStops} = load([], toasts);
  const page = text(subscriptionStops({usage_stops: {accounts: [{...acc, type: 'subscription', rows: [five()]}]}}));
  assert.match(page, /An empty 5 hours field means the default, 90%\. Any other empty field means no stop\./);
  const input = field(stopRow(acc, five()));
  input.value = '140';
  await input.on.change();
  assert.match(toasts[0], /empty for the default, 90%/);
});
