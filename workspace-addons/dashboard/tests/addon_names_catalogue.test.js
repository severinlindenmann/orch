const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const web = path.join(__dirname, '../src/orch_dashboard/web');
const ssrc = fs.readFileSync(path.join(web, 'pages/settings.js'), 'utf8');

const el = (tag, props, ...kids) => {
  const n = {tag, props: props || {}, kids: kids.flat(Infinity).filter(k => k != null)};
  n.addEventListener = () => {}; n.append = (...k) => { n.kids.push(...k.flat(Infinity)); };
  n.replaceChildren = (...k) => { n.kids = k.flat(Infinity); };
  return n;
};
const text = n => n == null ? '' : typeof n === 'string' ? n : (n.kids || []).map(text).join('');
const find = (n, pred) => !n || typeof n === 'string' ? null : pred(n) ? n : (n.kids || []).map(k => find(k, pred)).find(Boolean) || null;
const byKey = key => n => n.props?.['data-key'] === key;
const slice = (src, from, to) => { const i = src.indexOf(from); assert.ok(i >= 0, from); const j = src.indexOf(to, i); assert.ok(j > i, to); return src.slice(i, j); };

const capitalise = v => String(v).replace(/^./, c => c.toUpperCase());
function settingsCtx(extra = {}) {
  const ctx = {
    h: el, fragment: (...k) => ({tag: 'frag', props: {}, kids: k.flat(Infinity).filter(k2 => k2 != null)}),
    array: v => Array.isArray(v) ? v : [], capitalise, snapshot: false, settingsBusy: new Set(),
    addonWaiting: new Set(), ADDON_WAIT_TEXT: 'Waiting for orch to restart…',
    state: {settings: {addons: [], available: []}, addons: []}, addons: () => [],
    asList: v => Array.isArray(v) ? v : [v],
    heading: (t, s, o) => el('h1', {}, t, s, o && o.actions),
    settingsText: (tag, attrs, value) => el(tag, attrs, String(value ?? '')),
    ...extra,
  };
  return vm.createContext(ctx);
}
function load(ctx, ...parts) { vm.runInContext(parts.join('\n') + '\nthis.rowLabel = rowLabel; this.switchBusy = switchBusy; this.addonChanging = addonChanging;', ctx); return ctx; }
const head = slice(ssrc, '// The add-on\'s name, the same', 'const asList');

// 26/42: one display name on or off
test('an add-on has the same display name on or off (never the lower-case package name)', () => {
  const c = load(settingsCtx(), head);
  for (const n of ['factory', 'insights', 'sync', 'publish', 'relay']) assert.equal(c.rowLabel({name: n, active: false}), capitalise(n));
  assert.equal(c.rowLabel({name: 'relay', active: true, dashboard: {label: 'Relay'}}), 'Relay');
});

// ORCH-141: the Settings list says the menu name (Publish, Relay), the same as the sidebar
test('the Settings list row uses the menu name that the sidebar shows', () => {
  const c = load(settingsCtx(), head);
  assert.equal(c.rowLabel({name: 'publish', label: 'Publish'}), 'Publish');
  assert.equal(c.rowLabel({name: 'relay', label: 'Relay'}), 'Relay');
  assert.equal(c.rowLabel({name: 'relay', dashboard: {label: 'Relay'}}), 'Relay');
  assert.equal(c.rowLabel({name: 'sync'}), 'Sync');
});

// 40: "Turning on…" next to the switch while it runs
test('the switch shows Turning on… / Turning off… while the change runs', () => {
  const ctx = settingsCtx(); const c = load(ctx, head);
  assert.equal(c.switchBusy({name: 'factory', active: false}), null);
  ctx.settingsBusy.add('addon-factory');
  assert.equal(text(c.switchBusy({name: 'factory', active: false})), 'Turning on…');
  assert.equal(text(c.switchBusy({name: 'factory', active: true})), 'Turning off…');
  assert.equal(c.addonChanging(), true);
  ctx.addonWaiting.add('factory');  // the dashboard restarts after the change (ORCH-1046)
  assert.equal(text(c.switchBusy({name: 'factory', active: false})), 'Waiting for orch to restart…');
});

// 23: no call to an add-on that is off/removed, none while the services restart
test('loadAddon asks nothing for a removed add-on or while an add-on change runs', async () => {
  const calls = [];
  const ctx = settingsCtx({
    addonBusy: new Set(), addonAgain: new Set(), addonSkipped: new Set(), pendingRepeat: null, addonViews: {}, addonPageAt: {}, addonPageOf: () => 1, fetch: async u => { calls.push(u); return {ok: true, json: async () => ({})}; },
    addons: () => [{name: 'sync'}], state: {}, isPublish: () => false, shownAddon: () => null, main: {querySelector: () => null},
    paintAddon: () => {}, loadSharedLinks: async () => {}, askAgainIfOld: () => {},
  });
  vm.runInContext(head + '\n' + slice(ssrc, 'async function loadAddon(', '\n}\n') + '\n}\nthis.loadAddon = loadAddon;', ctx);
  await ctx.loadAddon('factory');
  assert.deepEqual(calls, []);
  ctx.settingsBusy.add('addon-sync');
  await ctx.loadAddon('sync');
  assert.deepEqual(calls, []);
  ctx.settingsBusy.delete('addon-sync');
  await ctx.loadAddon('sync');
  assert.deepEqual(calls, ['/api/addon/sync']);
});

// 39 + 22: the catalogue (pages/addon-add.js, ORCH-1739: a pick list) lists add-ons that are off next to those not
// installed yet, and reads the add-ons again when it opens
const asrc = fs.readFileSync(path.join(web, 'pages/addon-add.js'), 'utf8');
function catalogue(state, freshState) {
  const title = el('h2', {});
  const dialogEl = el('dialog', {}); dialogEl.isConnected = true;
  Object.assign(dialogEl, {setAttribute() {}, contains: () => false, querySelector: q => q === 'h2' ? title : null});
  title.focus = () => {};
  const accepted = []; const fetched = [];
  const ctx = settingsCtx({
    state, dialog: () => ({d: dialogEl, actions: el('div', {})}), render: () => {}, accept: s => { accepted.push(s); ctx.state = s; },
    window: {orch: {open: () => {}, toast: () => {}}}, document: {addEventListener() {}, activeElement: null, querySelectorAll: () => []},
    localStorage: {getItem: () => null, setItem() {}},
    fetch: async u => { fetched.push(u); return {ok: true, json: async () => freshState}; },
  });
  vm.runInContext(head + '\n' + asrc + '\nthis.addonCatalog = addonCatalog;', ctx);
  ctx.addonCatalog();
  return {ctx, dialogEl, accepted, fetched};
}
test('the pick list offers add-ons that are off next to those not installed yet, never the dashboard or one that is on', () => {
  const st = {settings: {
    addons: [{name: 'factory', active: false, description: 'Turn an idea into finished work.', consent: 'Turn an idea into finished work.\nfactory 0.1.0\nAdds the command: orch factory'}, {name: 'dashboard', active: false}, {name: 'sync', active: true}],
    available: [{name: 'insights', label: 'insights', description: 'See usage.', consent: 'See usage.\ninsights 0.1.0'}]}};
  const {dialogEl} = catalogue(st, st);
  const list = find(dialogEl, byKey('catalog-list'));
  assert.ok(find(list, byKey('catalog-pick-factory')));
  assert.equal(text(find(list, byKey('catalog-card-factory'))).startsWith('Factory'), true);
  assert.ok(find(list, byKey('catalog-pick-insights')));
  assert.equal(text(find(list, byKey('catalog-card-insights'))).startsWith('Insights'), true);
  assert.equal(find(list, byKey('catalog-pick-sync')), null);       // on: nothing to add
  assert.equal(find(list, byKey('catalog-pick-dashboard')), null);  // the dashboard is never offered
  assert.equal(find(list, n => n.props?.type === 'checkbox' && n.checked), null);  // nothing ticked to start with
  assert.equal(text(find(dialogEl, byKey('addon-job-go'))), 'Add add-ons');
  assert.equal(find(dialogEl, byKey('addon-job-go')).props.disabled, true);
});
test('the catalogue reads the add-ons again when it opens (an add-on removed in the terminal is there at once)', async () => {
  const before = {settings: {addons: [], available: []}};
  const after = {settings: {addons: [], available: [{name: 'factory', description: 'x', consent: 'x'}]}};
  const {dialogEl, fetched, accepted} = catalogue(before, after);
  assert.ok(find(dialogEl, byKey('catalog-empty')));
  await new Promise(r => setImmediate(r));
  assert.deepEqual(fetched, ['/api/state?fresh=1']);
  assert.equal(accepted.length, 1);
  assert.ok(find(dialogEl, byKey('catalog-pick-factory')));
  assert.equal(find(dialogEl, byKey('catalog-empty')), null);
});

// 40: one plain sentence, the technical lines behind Details
test('turning on says one plain sentence and keeps the technical lines behind Details', () => {
  const body = slice(ssrc, 'function settingsConfirm(', 'async function settingsSend(');
  const d = el('dialog', {}); const kids = d.kids;
  d.querySelector = () => ({});
  const ctx = settingsCtx({dialog: () => ({d, actions: Object.assign(el('div', {}), {querySelectorAll: () => []})}), window: {orch: {open: () => {}, close: async () => {}}}});
  vm.runInContext(body + '\nthis.settingsConfirm = settingsConfirm;', ctx);
  ctx.settingsConfirm('Turn on Factory?', 'Adds a Factory tab.\nfactory 0.1.0\nAdds the command: orch factory\nRuns a background process.', 'preserve-lines', 'Turn on', async () => {});
  assert.equal(text(kids[0]), 'Adds a Factory tab.');
  assert.equal(kids[1].tag, 'details');
  assert.equal(text(kids[1].kids[0]), 'Details');
  assert.match(text(kids[1]), /Adds the command: orch factory/);
  assert.doesNotMatch(text(kids[0]), /command|background/);
});

// The add-on page's own options (W-011, W-059) are drawn by other parts of settings.js: stand-ins here.
const OWN_STUBS = "const SYNC = 'sync', syncUi = {card: null}; const backupPlaced = () => true, backupMade = () => true, backupNoneChip = () => null, addonOnWord = a => h('span', {className:'switch-text'}, a.active ? 'On' : 'Off'); const syncInfoLine = () => null, syncCard = () => null, sharingOn = () => false;\n";
// 20/21: Remove is offered, except for the add-ons that are part of orch (said plainly)
test('the add-on page offers Remove, and says plainly when the add-on is part of orch', () => {
  const ctx = settingsCtx({
    addons: () => [], state: {look: null}, heading: (t) => el('h1', {}, t), settingsBack: null,
  });
  vm.runInContext(head + '\n' + OWN_STUBS + slice(ssrc, 'function addonDetailRows(', 'function settingsPage()') + '\nthis.page = addonDetailPage;', ctx);
  const removable = ctx.page({name: 'factory', active: false, description: 'd', removable: true});
  assert.equal(text(find(removable, byKey('addon-detail-remove'))), 'Remove');
  // D6: one list: on or off first, Remove last with one line about what stays; Back goes to Settings › Add-ons
  assert.match(text(find(removable, byKey('addon-detail-switch'))), /^Factory is off/);
  assert.match(text(find(removable, byKey('addon-detail-remove-row'))), /^Remove FactoryYour tickets stay as they are\./);
  assert.equal(find(removable, byKey('addon-detail-back')).props?.href ?? find(removable, byKey('addon-detail-back')).attrs?.href, '#settings/addons');
  assert.equal(text(find(removable, byKey('addon-detail-back'))), '← Back to Add-ons');
  assert.equal(find(removable, byKey('addon-detail-open')), null, 'no Open row: the page is reached from the menu');
  assert.equal(find(removable, byKey('addon-about')), null, 'no second copy of the description');
  ctx.settingsBack = {hash: '#addon/factory', label: 'Factory'};
  const fromPage = ctx.page({name: 'factory', active: true, description: 'd', removable: true});
  assert.equal(text(find(fromPage, byKey('addon-detail-back'))), '← Back to Factory');
  const core = ctx.page({name: 'relay', active: false, description: 'd', removable: false});
  assert.equal(find(core, byKey('addon-detail-remove')), null);
  assert.doesNotMatch(text(find(core, byKey('addon-detail-core'))), /Remove Relay/, 'no Remove title where nothing can be removed');
  assert.match(text(find(core, byKey('addon-detail-core'))), /Relay is part of orch\. You can turn it off, but not remove it\./);
});

// ORCH-816: the new Focus is the only Focus; its add-on page has no Preview switch, in any state
test('the live-session add-on page has no Preview switch', () => {
  const ctx = settingsCtx({addons: () => [], state: {look: null, settings: {focus_preview_on: false, typing_on: false}}, heading: t => el('h1', {}, t), settingsBack: null});
  vm.runInContext(head + '\n' + OWN_STUBS + slice(ssrc, 'function addonDetailRows(', 'function settingsPage()') + '\nthis.page = addonDetailPage;', ctx);
  const page = ctx.page({name: 'focus', label: 'Focus', page: {live_session: true}, active: true, description: 'd', removable: true});
  assert.equal(find(page, byKey('addon-detail-live-preview')), null);
  assert.doesNotMatch(text(page), /Preview|today’s Focus/);
  assert.ok(find(page, byKey('addon-detail-typing')), 'the Typing switch stays');
  // W-059 (owner 28 Nov): Typing is a plain row of the add-on's one list, never under a "More settings" heading
  assert.equal(find(page, byKey('settings-more-addon-focus')), null);
  assert.doesNotMatch(text(page), /More settings/);
  const linked = ctx.page({name: 'sync', active: true, description: 'd', detail: {connected: true}});
  assert.ok(find(linked, byKey('addon-detail-status')));
});

// 19: the Update button keeps the version before, so the end says "Updated orch 23 → 24."
test('the Update button keeps the installed version for the finished banner', () => {
  const ssrc = fs.readFileSync(path.join(web, 'pages', 'settings.js'), 'utf8');
  assert.match(ssrc, /sessionStorage\.setItem\('orch-update-from'/);
});

// 885: the Focus add-on page has the one switch the refusal points to
test('the Focus add-on page shows the typing switch with one plain line, only when Focus is on', () => {
  const mk = (settings) => {
    const ctx = settingsCtx({addons: () => [], state: {look: null, settings}, heading: t => el('h1', {}, t), settingsBack: null});
    vm.runInContext(head + '\n' + OWN_STUBS + slice(ssrc, 'function addonDetailRows(', 'function settingsPage()') + '\nthis.page = addonDetailPage;', ctx);
    return ctx;
  };
  const on = mk({typing_on: false}).page({name: 'focus', page: {live_session: true}, active: true, description: 'd', removable: true});
  const sw = find(on, byKey('addon-detail-typing'));
  assert.equal(sw.props['data-action'], 'session-typing');
  assert.equal(sw.props['aria-checked'], false);
  assert.match(text(find(on, byKey('addon-detail-typing-row'))), /Let me type into the helper’s screen.*click the helper’s live screen and type into it/);
  assert.equal(find(mk({typing_on: false}).page({name: 'focus', page: {live_session: true}, active: false, description: 'd'}), byKey('addon-detail-typing')), null);
  assert.equal(find(mk({typing_on: true}).page({name: 'sync', active: true, description: 'd'}), byKey('addon-detail-typing')), null);
});

// ORCH-261 (owner): the plain terminal is a shell, so typing into it has its own switch, off by default. ORCH-1684: the
// switch is the owner's, in People; the Focus page keeps only the helper's Typing, and says its description once
test('the plain terminal switch sits in People, not on the Focus add-on page; the description shows once', () => {
  const focus = {name: 'focus', page: {live_session: true}, active: true, description: 'Watch helpers work and answer them'};
  const mk = (settings, list = [focus]) => {
    const ctx = settingsCtx({addons: () => list, state: {look: null, settings}, heading: t => el('h1', {}, t), settingsBack: null});
    vm.runInContext(head + '\n' + OWN_STUBS + slice(ssrc, 'function addonDetailRows(', 'function settingsPage()')
      + '\n' + slice(ssrc, 'function terminalTypingCard(', 'function peoplePanel(') + '\nthis.page = addonDetailPage; this.card = terminalTypingCard;', ctx);
    return ctx;
  };
  const c = mk({typing_on: true, terminal_typing_on: false});
  const page = c.page(focus);
  assert.doesNotMatch(text(page), /plain terminal/, 'no plain terminal switch on the add-on page');
  assert.ok(find(page, byKey('addon-detail-typing')), 'the helper switch stays as it was');
  assert.equal(text(page).split('Watch helpers work and answer them').length, 2, 'the description shows once');
  assert.equal(find(page, byKey('addon-about')), null, 'no About section that only repeats the description');
  // the connection address is the Connection row's own line (D6: one list), not a section under it
  assert.match(text(find(c.page({name: 'relay', active: true, description: 'd', detail: {connected: true, address: 'https://relay.example'}}), byKey('addon-detail-connection'))), /Connection address: https:\/\/relay\.example/);
  const card = c.card({typing_on: true, terminal_typing_on: false});
  const sw = find(card, byKey('settings-terminal-typing-switch'));
  assert.equal(sw.props['data-action'], 'terminal-typing');
  assert.equal(sw.props['aria-checked'], false, 'helper typing on leaves the plain terminal off');
  assert.match(text(card), /Plain terminal.*Let me type into the plain terminal.*shell on this computer.*Only the owner can change this/);
  assert.equal(mk({}).card({typing_on: true}), null, 'an older core without the setting: no card');
  assert.equal(mk({}, [{...focus, active: false}]).card({terminal_typing_on: true}), null, 'no add-on with live sessions on: no card');
  assert.match(ssrc, /panel\('people', \[\.\.\.peoplePanel\(settings\), terminalTypingCard\(settings\), shareCard\(settings\)\]\)/);
});
