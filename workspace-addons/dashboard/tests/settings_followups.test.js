// ORCH-242: a turned-off add-on has no link and its address says so; limited fields show their limit; the report
// dialog keeps its text on Escape and its words match its ticks.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const read = name => fs.readFileSync(path.join(WEB, name), 'utf8');

test('an add-on that is off: the switch drops its link at once and its address says it is off', () => {
  const app = read('app.js');
  const sw = app.slice(app.indexOf("if (action === 'settings-addon')"), app.indexOf("if (action === 'addon-remove')"));
  assert.ok(sw.includes('state.addons = array(before).filter(a => a.name !== addon.name)'), 'link goes before the restart');
  assert.ok(sw.includes('state.addons = before'), 'a refused switch brings the link back');
  const off = app.slice(app.indexOf('function offAddonName'), app.indexOf('// Sidebar icons'));
  assert.ok(off.includes("'addon-off'") && off.includes(' is turned off'));
  assert.ok(off.includes('!row.active') && off.includes('!addons().some'), 'only an installed add-on that is not active');
});

test('an add-on is named by its menu label (Relay), not its folder name (relay), in its dialogs and off page', () => {
  const app = read('app.js');
  assert.ok(/function addonRowLabel\(row\) \{\s*return String\(row\?\.label/.test(app), 'the label comes first');
  assert.ok(app.includes("settingsConfirm('Turn on ' + addonRowLabel(addon) + '?'"));
  assert.ok(app.includes("settingsConfirm('Remove ' + addonRowLabel(addon) + '?'"));
  const off = app.slice(app.indexOf('function offAddonLabel'), app.indexOf("heading('Page not found'"));
  assert.ok(off.includes('addonRowLabel(') && !off.includes('capitalise(off)'));
  assert.ok(!/capitalise\(addon\.name\)/.test(app), 'no folder name shown as a title');
  // ORCH-3009: the top bar names the turned-off page like its heading (Relay), not 'Add-on turned off'
  assert.ok(!app.includes('Add-on turned off'));
  assert.ok(app.includes("offAddonName(r.hash) ? offAddonLabel(r.hash) : 'Page not found'"));
  assert.ok(/function offAddonLabel\(hash\) \{[^}]*addonRowLabel\(/.test(app));
});

test('the report dialog keeps what was typed when it closes without a report, and every field shows its limit', () => {
  const report = read('pages/report.js');
  assert.ok(report.includes('reportUi.draft = null'), 'a made report clears the draft');
  assert.ok(report.includes('happened.value = draft.happened') && report.includes('about = draft.about'));
  assert.ok(report.includes("input.value.length + ' / ' + input.maxLength"), 'a counter shows used / limit');
  assert.ok(!report.includes('Nothing is sent'), 'the words do not contradict the ticked boxes');
  assert.ok(report.includes('The picture can show ticket text.'));
});

test('the workspace profile names its limits: name 60, description 280, tags 4 of 24', () => {
  const look = read('look.js');
  assert.ok(look.includes('up to 60 characters') && look.includes('Up to 280 characters'));
  assert.ok(look.includes('Up to four short words') && look.includes('Each up to 24 characters'));
});

test('add-on Details use plain words, not commands and processes', () => {
  const data = fs.readFileSync(path.join(WEB, '../data.py'), 'utf8');
  assert.ok(!data.includes('Adds the command') && !data.includes('Runs a background process'));
  assert.ok(data.includes('Keeps running in the background while it is on.'));
});

test('Safety rules: the rules for software projects sit in one closed line that names them (ORCH-4899)', () => {
  const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/settings-limits.js'), 'utf8');
  const h = (tag, attrs, ...children) => ({tag, attrs, children:children.flat(Infinity).filter(c => c != null)});
  const c = vm.createContext({h, array:x => Array.isArray(x) ? x : [], snapshot:false, settingsBusy:new Set(), settingsPending:new Map(), settingsSaving:() => null, settingsText:(tag, a, t) => h(tag, a, t)});
  vm.runInContext(src, c);
  const all = (n, f) => n && n.children ? [...(f(n) ? [n] : []), ...n.children.flatMap(k => all(k, f))] : [];
  const words = n => typeof n === 'string' ? n : (n.children || []).map(words).join('');
  const page = (machines, more = {}, keys = ['workspace.protected_machines', 'workspace.ios_builds']) => h('main', {}, c.settingsSafetyPage({permissions:'auto', setting_rules:[{key:'workspace.protected_machines', rule:'person', value:machines}, {key:'workspace.ios_builds', rule:'person', value:'ci'}].filter(r => keys.includes(r.key)), ...more}));
  const fold = p => all(p, n => n.tag === 'details')[0];
  const line = p => words(all(p, n => n.tag === 'summary')[0]);
  const day1 = page([]);
  assert.equal(all(day1, n => n.tag === 'details').length, 1);
  assert.ok(!('open' in fold(day1).attrs), 'closed at first');
  assert.equal(line(day1), 'For software projects2 rules: protected machines, iPhone app builds');
  for (const key of ['workspace.protected_machines', 'workspace.ios_builds']) assert.equal(all(fold(day1), n => n.attrs?.['data-key'] === 'set-row-' + key).length, 1, key + ' is still there');
  assert.equal(line(page(['shop.example.com'])), 'For software projects2 rules: 1 protected machine, iPhone app builds');
  assert.equal(line(page(['a.example', 'b.example'])), 'For software projects2 rules: 2 protected machines, iPhone app builds');
  assert.equal(line(page([], {}, ['workspace.ios_builds'])), 'For software projects1 rule: iPhone app builds');
  assert.equal(fold(page([], {}, [])), undefined, 'an older core lists no rule: no empty line');
  assert.match(words(day1), /Helpers already ask before anything that cannot be undone\./);
  assert.doesNotMatch(words(page([], {permissions:'full'})), /already ask/, 'not said while helpers do risky things alone');
});

// ORCH-6531: the example said {task}; orch only fills {prompt}, so a tool got the word {task} itself
test('the example command of an own helper uses the placeholder orch fills', () => {
  const page = require('node:fs').readFileSync(require('node:path').join(__dirname, '../src/orch_dashboard/web/pages/settings.js'), 'utf8');
  const form = page.slice(page.indexOf('function openAgentForm('), page.indexOf('function openAgentForm(') + 3000);
  assert.match(form, /placeholder:'report-tool --task \{prompt\}'/);
  assert.doesNotMatch(form, /\{task\}/);
});
