// Sync card (Settings › General, draft sync-card.html Variant A) and the sync rows on Home › Needs you.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const helpers = require('../src/orch_dashboard/web/helpers.js');

const PAGES = path.join(__dirname, '../src/orch_dashboard/web/pages');
function node(tag, attrs = {}, children = []) {
  return {tag, attrs, children:children.flat(Infinity).filter(c => c != null && c !== false), dataset:{}, listeners:{},
    addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }, append(...kids) { this.children.push(...kids.filter(Boolean)); },
    querySelectorAll() { return []; }};
}
const text = n => n == null ? '' : typeof n === 'string' || typeof n === 'number' ? String(n) : n.textContent != null ? String(n.textContent) : (n.children || []).map(text).join(' ').replace(/\s+/g, ' ').trim();
const all = (n, f) => !n || typeof n !== 'object' ? [] : [...(f(n) ? [n] : []), ...(n.children || []).flatMap(x => all(x, f))];
const byKey = (n, key) => all(n, x => x.attrs?.['data-key'] === key || x.dataset?.key === key)[0];
const click = async n => { for (const fn of n.listeners.click || []) await fn({preventDefault() {}}); };

// reviews: the add-on's {target, review} answer to the review phase (`review: true`), per verb
function context({settings = {}, needs = [], answers = {}, reviews = {}} = {}) {
  const calls = [], dialogs = [], toasts = [];
  const c = vm.createContext({
    window:{DashHelpers:helpers, orch:{toast:(t, k) => toasts.push([t, k]), open() {}, close:async () => {}}},
    localStorage:{store:{}, getItem(k) { return this.store[k] ?? null; }, setItem(k, v) { this.store[k] = v; }},
    h:(tag, attrs, ...children) => node(tag, attrs || {}, children), fragment:(...children) => node('fragment', {}, children),
    el:(tag, cls, t) => node(tag, {className:cls}, t === undefined ? [] : [t]),
    button:(t, cls, fn) => { const b = node('button', {className:'btn ' + cls}, [t]); b.listeners.click = [fn]; return b; },
    iconEl:name => node('icon', {name}), array:v => Array.isArray(v) ? v : [], snapshot:false, clean:v => String(v ?? ''),
    name:v => String(v ?? '').replace(/^(human|agent):/, ''), capitalise:v => String(v).replace(/^./, x => x.toUpperCase()),
    time:v => v ? '10:15' : '', today:() => '2026-11-11', render() {}, route:() => ({kind:'settings'}), location:{hash:'#settings'},
    requestAnimationFrame:fn => fn(), queueMicrotask() {}, setTimeout:() => 1, clearTimeout() {}, document:{getElementById:() => null},
    locks:new Set(), changeUnavailable:() => false, changeError:r => r.text, previewFile:(...a) => calls.push(JSON.parse(JSON.stringify(['preview', ...a]))),
    tickets:() => [], ticketOf:() => null, needsList:() => needs, questions:() => [], shown:t => t, href:id => '#ticket/' + id,
    chip:(t, cls) => node('span', {className:'chip ' + cls}, [t]), statusChip:() => null, heading:(...t) => node('h1', {}, t),
    now:() => new Date('2026-11-11T13:00:00'), parse:() => null, emptyRow:t => node('p', {}, [t]), card:(k, t, s, b) => node('section', {}, [t, b]),
    activeTicket:() => true, sorted:v => v, state:{who:'mia', settings, needs}, addons:() => [], addonLabel:a => a?.dashboard?.label || a?.name,
    dialog:title => { const d = node('dialog', {title}), actions = node('div', {className:'actions'}); dialogs.push({d, actions, title}); return {d, actions}; },
    URL,
    // the status is a GET read (ORCH-413): recorded as ['addon.read', {addon, verb}], never a click
    fetch:async url => {
      const q = new URL(url, 'http://127.0.0.1').searchParams, args = {addon:q.get('addon'), verb:q.get('verb')};
      calls.push(['addon.read', args]);
      const answer = typeof answers[args.verb] === 'function' ? answers[args.verb](args) : answers[args.verb];
      return {ok:true, status:200, json:async () => JSON.parse(JSON.stringify(answer ?? {}))};
    },
    act:async (op, args) => {
      calls.push(JSON.parse(JSON.stringify([op, args])));  // plain objects of this realm
      if (args?.review) return reviews[args.verb] ? {ok:true, state:{act_answer:{addon:args.addon, answer:reviews[args.verb]}}} : {ok:false, text:'This file is not waiting for a choice'};
      const answer = typeof answers[args?.verb] === 'function' ? answers[args.verb](args) : answers[args?.verb];
      return {ok:true, state:{act_answer:{addon:'sync', answer:answer ?? {}}}};
    },
  });
  for (const file of ['home', 'settings']) vm.runInContext(fs.readFileSync(path.join(PAGES, file + '.js'), 'utf8'), c);
  return {c, calls, dialogs, toasts, ui:vm.runInContext('syncUi', c)};
}
const BASE = {mode:'remote', remote:'https://files.example.org/mia/month-end', confirmed:true, unconfirmed:false, interval:15, shown:'synced', last_ok:'2026-11-11T09:15:00Z',
  last_try:'2026-11-11T09:15:00Z', last_error:null, paused_needs:0, not_synced:[], public:null, remote_allowed:true, running:true};
const ON = {addons:[{name:'sync', active:true, consent:'sync 1.0'}]};

test('add-on off: one switch row that turns it on through the add-on switch path; not installed: no card', () => {
  const {c} = context();
  assert.equal(c.syncCard({addons:[]}), null);
  const row = c.syncCard({addons:[{name:'sync', active:false, consent:'sync 1.0'}]});
  assert.equal(text(row), 'Keep a copy of my tickets Off');  // the switch's state in words beside it
  const sw = byKey(row, 'settings-switch-sync-off');
  assert.deepEqual([sw.attrs.role, sw.attrs['aria-checked'], sw.attrs['data-action'], sw.attrs['data-name']], ['switch', false, 'settings-addon', 'sync']);
  assert.equal(all(row, n => n.tag === 'fieldset').length, 0);
});

test('turned off: the 15 s status look stops and reads no status (ORCH-960)', async () => {
  const cleared = [];
  const {c, calls, ui} = context({settings:ON, answers:{status:{...BASE}}});
  c.clearTimeout = id => cleared.push(id);
  await c.syncLoad();
  assert.deepEqual(calls.map(([, a]) => a.verb), ['status']);
  assert.ok(ui.timer, 'while on it looks again in 15 s');
  const OFF = {addons:[{name:'sync', active:false, consent:'sync 1.0'}]};
  c.state.settings = OFF;
  const timer = ui.timer;
  c.syncCard(OFF);
  assert.equal(ui.timer, null);
  assert.ok(cleared.includes(timer), 'the waiting look is cancelled');
  await c.syncLoad();  // a look that was already due when Sync went off
  assert.deepEqual(calls.map(([, a]) => a.verb), ['status'], 'no status read while Sync is off');
  assert.equal(ui.timer, null);
});

// W-059, W-058d (owner 28 Nov): the choice is edited in one place, the add-on's own Settings page; General links there.
test('Settings › This workspace has no Backup card: Backup is edited on its own page, the home shows its card', () => {
  const {c, ui} = context({settings:{...ON, folder:'/Users/mia/close'}});
  ui.card = {...BASE};
  vm.runInContext("settingsTab = 'general'", c);
  const general = all(c.settingsPage(), n => n.attrs?.id === 'settings-panel-general')[0];
  assert.equal(byKey(general, 'settings-sync'), undefined, 'no editor in This workspace');
  assert.equal(all(general, n => n.attrs?.type === 'radio').length, 0);
  assert.equal(byKey(general, 'settings-everyday-sync-row'), undefined, 'layout M: no Everyday settings rows');
  assert.equal(all(general, n => n.tag === 'h2' && text(n) === 'More settings').length, 0, 'named sections only');
  assert.deepEqual(all(general, n => n.tag === 'h2').map(text), ['Folder']);
});

test('the add-on\u2019s Settings page holds the Backup choice: the line, the three places, the address', () => {
  const {c, ui} = context({settings:{...ON}});
  vm.runInContext("state.settings.addons[0].description = 'Keeps a copy.'; addons = () => [{name:'sync', active:true, dashboard:{label:'Backup'}}];", c);
  ui.card = {...BASE};
  const page = c.addonDetailPage({name:'sync', active:true, label:'Backup', description:'Keeps a copy.'});
  assert.equal(text(byKey(page, 'sync-line')), 'Backed up to your storage at files.example.org, last time 10:15.');
  assert.ok(byKey(page, 'settings-sync') && byKey(page, 'sync-where-remote') && byKey(page, 'sync-where-local') && byKey(page, 'sync-where-off'));
  assert.equal(byKey(page, 'sync-addr').attrs.value, 'https://files.example.org/mia/month-end');
  assert.equal(byKey(page, 'sync-settings-link'), undefined, 'no link to itself');
  // an add-on that is off shows its switch only: turning it on comes first
  assert.equal(byKey(c.addonDetailPage({name:'sync', active:false, label:'Backup'}), 'settings-sync'), undefined);
});

test('ORCH-5699: Backup turned on with no place picked never says that Backup is on or that a copy is kept', () => {
  const {c, ui} = context({settings:{...ON}});
  const sync = {name:'sync', active:true, label:'Backup', description:'Keeps a copy.'};
  vm.runInContext("addons = () => [{name:'sync', active:true, dashboard:{label:'Backup'}}];", c);
  const row = () => text(byKey(c.addonDetailPage(sync), 'addon-detail-switch'));
  ui.card = {...BASE, mode:'off', shown:'off'};
  assert.match(row(), /^Backup No copy is kept\. Choose below where to keep one\. Added, no backup yet/);
  assert.doesNotMatch(text(c.addonDetailPage(sync)), /Backup is on|Keeps a copy/);
  assert.equal(text(byKey(c.addonDetailPage(sync), 'sync-line')), 'Backup is off: no copy is kept.');
  ui.card = null;   // not read yet: no claim either way
  assert.doesNotMatch(row(), /Backup is on|Backup is off|copy/);
  ui.card = {...BASE};
  assert.match(row(), /^Backup is on Keeps a copy\./);
  ui.card = {...BASE, mode:'off', shown:'off', copy:{on:true, last_ok:'2026-11-11T10:15:00Z'}};   // the encrypted copy runs on its own
  assert.match(row(), /^Backup is on Keeps a copy\./);
  assert.match(text(byKey(c.addonDetailPage({...sync, active:false}), 'addon-detail-switch')), /^Backup is off/);
});

test('turned on just now: "On this computer only" is offered in the review line, nothing saved without Save', async () => {
  const {c, calls, ui} = context({answers:{status:{...BASE, mode:'off', remote:null, shown:'off'}}});
  c.syncCard({addons:[{name:'sync', active:false}]});
  await c.syncLoad();
  assert.deepEqual(calls.map(([, a]) => a.verb), ['status']);
  const card = c.syncCard(ON);
  assert.equal(byKey(card, 'sync-where-local').checked, true);
  assert.equal(text(byKey(card, 'sync-review-text')), 'Backup will keep a copy on this computer only.');
  assert.equal(ui.draft.where, 'local');
});

test('the status line, one state at a time; files not synced; Details with the last error and the names', () => {
  const {c, ui} = context();
  const cases = {synced:'Last backup 10:15', never:'No backup yet', offline:'No connection. Backup goes on by itself.', syncing:'Backing up…', paused:'Paused, review below'};
  for (const [shown, want] of Object.entries(cases)) {
    ui.card = {...BASE, shown};
    const card = c.syncCard(ON);
    assert.equal(text(byKey(card, 'sync-status')), want, shown);
    const link = byKey(card, 'sync-paused-link');
    assert.equal(!!link, shown === 'paused', shown);
    if (link) assert.equal(link.attrs.href, '#home');
    assert.match(byKey(card, 'sync-status').attrs.className, shown === 'paused' ? /you/ : /^sync-status$/);
  }
  ui.card = {...BASE, shown:'offline', last_error:'offline', not_synced:[{name:'scans-march.zip', why:'too big, stays on this computer'},
    {name:'payroll-access.txt', why:'may contain a password or access key'}]};
  const card = c.syncCard(ON);
  assert.equal(text(byKey(card, 'sync-skipped')), '2 files not backed up');
  assert.equal(text(byKey(card, 'sync-last-error')), 'Last error 10:15: could not reach the backup address.');
  assert.deepEqual(all(byKey(card, 'sync-details'), n => n.tag === 'li').map(text),
    ['Last error 10:15: could not reach the backup address.', 'Not backed up: scans-march.zip (too big, stays on this computer)', 'Not backed up: payroll-access.txt (may contain a password or access key)']);
  ui.card = {...BASE, mode:'off', shown:'off'};
  const off = c.syncCard(ON);
  assert.equal(byKey(off, 'sync-status'), undefined);
  assert.equal(byKey(off, 'sync-details'), undefined);
  assert.equal(byKey(off, 'sync-where-off').checked, true);
  assert.doesNotMatch(text(c.syncCard(ON)), /\b(git|rebase|commit|branch|VPN)\b/i);
});

// ORCH-6583 (owner's yes, 28 Dec): the page has one word, Backup; the commands and the add-on's own texts keep sync.
const SEEN = n => typeof n === 'string' ? n : !n ? '' : [n.attrs?.['aria-label'], n.attrs?.placeholder, n.attrs?.title, ...(n.children || []).map(SEEN)].filter(Boolean).join(' ');
test('the Backup page and its settings never say sync, whatever state the add-on is in', () => {
  const extra = {public:'https://a.example/x', history:[{at:'2026-11-11T09:15:00Z', ok:false, text:'A synced ticket is dated in the future'}],
    not_synced:[{name:'sync-notes.txt', why:"its name has a character sync can't send (like : or ?): rename it to sync it"}], not_synced_more:2};
  const errors = [null, 'offline', 'Not synced: tickets/t_abc123.json: path', 'Sync stopped: ValueError', 'Too much to sync', 'File exceeds sync limit: a/sync.json'];
  for (const shown of ['synced', 'never', 'offline', 'syncing', 'paused', 'problem']) for (const last_error of errors) for (const problem of [null, 'Your storage took too long. Sync tries again on its own']) {
    const card = {...BASE, ...INFO, ...extra, shown, last_error, problem};
    const {page} = syncPage(card);
    for (const seen of [SEEN(page).replace(/^Sync /, ''), SEEN(settingsCard(card))]) assert.doesNotMatch(seen.replace(/sync-notes\.txt|a\/sync\.json/g, ''), /\bsync/i, [shown, last_error].join(' / '));  // (^Sync: this test's own label of the add-on)
  }
  const {page, c} = syncPage({...BASE, ...INFO, history:[{at:'2026-11-11T09:15:00Z', ok:false, text:'did not finish'}]});
  assert.match(text(byKey(page, 'sync-history')), /^Last backup .*Did not finish/);
  assert.equal(c.backupWords('Not synced: my sync.txt, sync-notes.md. Sync tries again'), 'Not backed up: my sync.txt, sync-notes.md. Backup tries again');
});

test('Backup says On only when a copy was made; before that: Added, no backup yet, and the way to choose a place', () => {
  const {c, ui} = context({settings:{...ON}});
  vm.runInContext("addons = () => [{name:'sync', active:true, dashboard:{label:'Backup'}}];", c);
  const a = {name:'sync', active:true, label:'Backup'}, say = card => { ui.card = card; const line = c.backupNoneLine(a); const [word, chip] = [c.addonOnWord(a), c.backupNoneChip(a)]; assert.ok(!(word && chip), 'never both'); return [text(word || chip), line ? text(line) : null]; };
  assert.deepEqual(say({...BASE, mode:'off', shown:'off', last_ok:null}), ['Added, no backup yet', 'No copy is kept. Choose where to keep one']);
  assert.equal(byKey(c.backupNoneLine(a), 'backup-choose').attrs.href, '#settings/addons/sync');
  assert.match(c.backupNoneChip(a).attrs.className, /warning/);
  assert.deepEqual(say({...BASE, shown:'never', last_ok:null}), ['Added, no backup yet', 'The first copy is not made yet. Look at Backup']);
  assert.deepEqual(say({...BASE, mode:'off', shown:'off', copy:{on:true, shown:'problem', last_ok:null}})[0], 'Added, no backup yet');
  assert.deepEqual(say({...BASE}), ['On', null]);
  ui.card = null;   // not read yet: neither On nor the chip
  assert.deepEqual([c.addonOnWord(a), c.backupNoneChip(a)], [null, null]);
  assert.equal(text(c.addonOnWord({...a, active:false})), 'Off');
  assert.equal(text(c.addonOnWord({name:'relay', active:true})), 'On');
});

test('more files left out than the page lists are counted, never dropped (ORCH-6557)', () => {
  const {c, ui} = context();
  const kept = [{name:'Was?.txt', why:'its name has a character'}];
  ui.card = {...BASE, not_synced:kept, not_synced_more:12};
  const card = c.syncCard(ON);
  assert.equal(text(byKey(card, 'sync-skipped')), '13 files not backed up');
  assert.equal(text(byKey(card, 'sync-not-synced-more')), 'And 12 more');
  assert.match(text(c.syncPageNeeds(ui.card)), /And 12 more/);
  ui.card = {...BASE, not_synced:kept};
  assert.equal(byKey(c.syncCard(ON), 'sync-not-synced-more'), undefined);
});

test('the card has the draft parts: where, sync address with Check connection, Sync every chips, Sync now', async () => {
  const {c, calls, ui} = context({answers:{check:a => ({ok:a.target.startsWith('https://files')})}});
  ui.card = {...BASE};
  const card = c.syncCard(ON);
  assert.equal(text(all(byKey(card, 'sync-where-head'), n => n.tag === 'h3')[0]), 'Where to keep a copy');
  assert.deepEqual(all(card, n => n.attrs?.type === 'radio').map(n => [n.attrs.value, n.checked]), [['off', false], ['local', false], ['remote', true]]);
  assert.equal(byKey(card, 'sync-addr').attrs.value, 'https://files.example.org/mia/month-end');
  assert.deepEqual(['5', '15', '60'].map(v => [text(byKey(card, 'sync-every-' + v)), byKey(card, 'sync-every-' + v).attrs['aria-pressed']]), [['5 min', false], ['15 min', true], ['1 hour', false]]);
  assert.equal(byKey(card, 'sync-now').attrs.className, 'btn primary');
  assert.equal(byKey(card, 'sync-review'), undefined, 'no review line while nothing changed');
  await click(byKey(card, 'sync-check'));
  assert.deepEqual(calls.at(-1), ['addon.act', {addon:'sync', verb:'check', target:'https://files.example.org/mia/month-end'}]);
  assert.equal(text(byKey(c.syncCard(ON), 'sync-check-res')), 'Connection works');
  ui.draft = {...vm.runInContext('syncNow()', c), addr:'https://nowhere.example'};
  await click(byKey(c.syncCard(ON), 'sync-check'));
  assert.equal(text(byKey(c.syncCard(ON), 'sync-check-res')), 'Can’t reach this address');
});

const SET_TARGET = 'sync:set-remote:' + 'c'.repeat(64);
const SET_REVIEW = {target:SET_TARGET, review:{title:'Sync to this address?', body:'Your tickets and their files are copied there every 60 minutes.', value:'https://box.example.net/orch'}};

test('changing the choice, address or interval shows a review line; Undo drops it, Save sends the click', async () => {
  const {c, calls, ui, toasts, dialogs} = context({answers:{set:{mode:'remote'}, status:{...BASE, remote:'https://box.example.net/orch', interval:60}}, reviews:{set:SET_REVIEW}});
  ui.card = {...BASE, mode:'off', remote:null, shown:'off'};
  ui.draft = {where:'remote', addr:'https://box.example.net/orch', every:'60'};
  let card = c.syncCard(ON);
  assert.equal(text(byKey(card, 'sync-review-text')), 'Backup will copy tickets to box.example.net every 1 hour.');
  assert.deepEqual(all(byKey(card, 'sync-review'), n => n.tag === 'button').map(text), ['Undo', 'Save']);
  await click(byKey(card, 'sync-review-save'));
  // choosing the address is signed: the add-on's review first (the exact address), then Sign echoes its target
  assert.deepEqual(calls, [['addon.act', {addon:'sync', verb:'set', target:'https://box.example.net/orch', value:'60', review:true}]]);
  const {d, actions, title} = dialogs.at(-1);
  assert.equal(title, 'Backup to this address?');
  assert.equal(text(byKey(d, 'confirm-value')), 'https://box.example.net/orch');
  await click(byKey(actions, 'confirm-ok'));
  assert.deepEqual(calls.slice(-2), [['addon.act', {addon:'sync', verb:'set', target:'https://box.example.net/orch', value:'60', sign:true, seen:SET_TARGET}], ['addon.read', {addon:'sync', verb:'status'}]]);
  assert.deepEqual(toasts.at(-1), ['Confirmed. Backup address chosen.', 'ok']);
  assert.equal(ui.draft, null);
  // the same address, only how often: no sign step
  ui.card = {...BASE, remote:'https://box.example.net/orch', interval:60};
  ui.draft = {where:'remote', addr:'https://box.example.net/orch', every:'5'};
  await click(byKey(c.syncCard(ON), 'sync-review-save'));
  assert.deepEqual(calls.at(-2), ['addon.act', {addon:'sync', verb:'set', target:'https://box.example.net/orch', value:'5'}]);
  assert.equal(dialogs.length, 1);
  assert.equal(byKey(c.syncCard(ON), 'sync-review'), undefined);
  ui.draft = {where:'off', addr:'', every:'15'};
  card = c.syncCard(ON);
  assert.equal(text(byKey(card, 'sync-review-text')), 'Backup will stop. Your tickets stay on this computer as they are.');
  await click(all(byKey(card, 'sync-review'), n => n.tag === 'button')[0]);
  assert.equal(ui.draft, null);
  ui.draft = {where:'remote', addr:'  ', every:'15'};
  card = c.syncCard(ON);
  assert.equal(text(byKey(card, 'sync-review-text')), 'Enter a backup address first.');
  assert.equal(byKey(card, 'sync-review-save').disabled, true);
  ui.draft = {where:'remote', addr:'not a real address', every:'15'};
  card = c.syncCard(ON);
  assert.match(text(byKey(card, 'sync-review-text')), /^This is not a valid backup address\./);
  assert.equal(byKey(card, 'sync-review-save').disabled, true);
  for (const good of ['https://github.com/me/copy', 'git@github.com:me/copy.git', 'ssh://box.example.net/orch']) {
    ui.draft = {where:'remote', addr:good, every:'15'};
    assert.equal(byKey(c.syncCard(ON), 'sync-review-save').disabled, false, good);
  }
  ui.draft = {where:'local', addr:'', every:'15'};
  await click(byKey(c.syncCard(ON), 'sync-review-save'));
  assert.deepEqual(calls.at(-2), ['addon.act', {addon:'sync', verb:'set', target:'local'}]);
});

test('Sync now while paused is secondary and never clears the pause: "Still paused: N things need you"', async () => {
  const paused = {...BASE, shown:'paused', paused_needs:2, last_error:'Not synced: tickets/t_abc123.json: conflict'};
  const {c, calls, ui} = context({answers:{now:{still_paused:2, text:'Still paused: 2 things need you'}, status:paused}});
  ui.card = paused;
  const card = c.syncCard(ON);
  assert.equal(byKey(card, 'sync-now').attrs.className, 'btn ghost');
  await click(byKey(card, 'sync-now'));
  assert.deepEqual(calls.map(([, a]) => a.verb), ['now', 'status']);
  const after = c.syncCard(ON);
  assert.equal(text(byKey(after, 'sync-note')), 'Still paused: 2 things need you');
  assert.equal(text(byKey(after, 'sync-status')), 'Paused, review below');
});

const PUBLIC_TARGET = 'sync:use-public:' + 'd'.repeat(64);

test('a public sync address: the warning, Use public location goes through the sign step, Keep on this computer', async () => {
  // the card's own `public` text and the address the add-on signs differ: the dialog shows only the add-on's review
  const {c, calls, ui, dialogs, toasts} = context({answers:{status:{...BASE, mode:'local', shown:'synced', public:'https://github.com/mia/orch'}, 'use-public':{mode:'remote'}, set:{mode:'local'}},
    reviews:{'use-public':{target:PUBLIC_TARGET, review:{title:'Use a public location?', body:'Anyone who knows the address can read your tickets.', value:'https://github.com/mia/orch-public'}}}});
  ui.card = {...BASE, mode:'local', public:'https://github.com/mia/orch'};
  const card = c.syncCard(ON);
  const warn = byKey(card, 'sync-public');
  assert.equal(warn.attrs.role, 'alert');
  assert.equal(text(all(warn, n => n.tag === 'p')[0]), 'This backup address is public. Anyone can read your tickets.');
  const [use, keep] = all(warn, n => n.tag === 'button');
  assert.deepEqual([text(use), text(keep)], ['Use public location', 'Keep on this computer']);
  await click(use);
  assert.deepEqual(calls, [['addon.act', {addon:'sync', verb:'use-public', target:'pending', review:true}]], 'only the review before the person signs');
  const {d, actions, title} = dialogs.at(-1);
  assert.equal(title, 'Use a public location?');
  assert.equal(text(byKey(d, 'confirm-value')), 'https://github.com/mia/orch-public', 'the exact address the add-on signs');
  assert.match(text(d), /Anyone who knows the address can read your tickets\. You confirm this as mia\./);
  await click(byKey(actions, 'confirm-ok'));
  assert.deepEqual(calls[1], ['addon.act', {addon:'sync', verb:'use-public', target:'pending', sign:true, seen:PUBLIC_TARGET}]);
  assert.deepEqual(toasts.at(-1), ['Confirmed. Using the public location.', 'ok']);
  await click(keep);
  assert.deepEqual(calls.find(([, a]) => a.verb === 'set'), ['addon.act', {addon:'sync', verb:'set', target:'local'}]);
});

const ROWS = [
  {id:'sync:paused:abc', source:'sync', kind:'sync:paused', ticket:null, title:'t_abc123.json', tone:'needs-you', since:'2026-11-11T10:12:00Z',
    text:'Sync paused: “Close March books” changed here and on another computer.', answer:{question:'q1', options:['Keep mine', 'Keep theirs'], recommended:null},
    actions:[{label:'Keep mine', verb:'keep-mine', target:'tickets/t_abc123.json', sign:true, review:{title:'Keep your version of “Close March books”?', body:'The change from the other computer is set aside.', here:'Due: 2026-03-31', there:'Note: bank fees', done:'Kept your version.'}},
      {label:'Keep theirs', verb:'keep-theirs', target:'tickets/t_abc123.json', sign:true, review:{title:'Keep the other computer’s version of “Close March books”?', body:'The change made here is set aside.', here:'Due: 2026-03-31', there:'Note: bank fees', done:'Kept the other version.'}}]},
  {id:'sync:move:orch-files', source:'sync', kind:'sync:move', ticket:null, title:'Sync', tone:'needs-you', since:'2026-11-11T10:12:00Z',
    text:'Move your orch files out of the team repository?',
    actions:[{label:'Move', op:'private.move', sign:true, review:{title:'Move your orch files out of the team repository?', body:'Why: … Where: …', done:'Moved your orch files.'}}, {label:'Not now', later:true}]},
  {id:'sync:secret:def', source:'sync', kind:'sync:secret', ticket:null, title:'payroll-access.txt', tone:'needs-you', since:'2026-11-11T10:12:00Z',
    text:'Not synced: payroll-access.txt may contain a password or access key.',
    actions:[{label:'Leave it out', verb:'leave-out', target:'tickets/t_abc123/artifacts/payroll-access.txt', sign:true, review:{title:'Leave payroll-access.txt out of sync?', body:'It stays on this computer only.', done:'Left out. It stays on this computer.'}},
      {label:'View file', view:{ticket:'t_abc123', name:'payroll-access.txt'}}]},
];

test('Home: the three sync rows in the draft words, with "Needs your OK" and their buttons', () => {
  const {c} = context({needs:ROWS});
  vm.runInContext('needsOpen = true', c);
  const home = c.home();
  const rows = all(home, n => String(n.attrs?.className || '').includes('need-acts'));
  assert.equal(rows.length, 3);
  assert.deepEqual(rows.map(r => text(all(r, n => n.tag === 'p')[0])), ROWS.map(r => r.text));
  assert.deepEqual(rows.map(r => text(all(r, n => n.tag === 'p')[1])), ['Sync', 'Sync', 'Sync']);
  assert.deepEqual(rows.map(r => all(r, n => n.attrs?.className === 'sig').map(text)), [['Needs your OK'], ['Needs your OK'], ['Needs your OK']]);
  assert.deepEqual(rows.map(r => all(r, n => n.tag === 'button').map(text)), [['Keep mine', 'Keep theirs'], ['Move', 'Not now'], ['Leave it out', 'View file']]);
  // ORCH-63: the number counts ticket questions and results only (the Review cards); sync's rows stay listed here
  assert.match(text(home), /Sync paused/); assert.doesNotMatch(text(home), /Needs you · /);
});

const KEEP_TARGET = 'sync:keep-theirs:' + 'e'.repeat(64);
// the add-on's own review of the click (from the bytes it hashes): deliberately not the row's words
const KEEP_REVIEW = {target:KEEP_TARGET, review:{title:'Keep the other computer’s version of “Close March books (v2)”?', body:'The change made here is set aside.',
  here:'due: 2026-03-31; note: (none)', there:'due: (none); note: bank fees'}};

test('a signed need shows the add-on’s review (not the row’s) and signs the target it showed; Move uses the signed core op', async () => {
  const {c, calls, dialogs, toasts} = context({needs:ROWS, reviews:{'keep-theirs':KEEP_REVIEW}});
  const row = c.noteRow(ROWS[0], null);
  await click(all(row, n => n.tag === 'button')[1]);
  assert.deepEqual(calls, [['addon.act', {addon:'sync', verb:'keep-theirs', target:'tickets/t_abc123.json', review:true}]], 'only the review before Sign');
  const {d, actions, title} = dialogs.at(-1);
  assert.equal(title, 'Keep the other computer’s version of “Close March books (v2)”?');
  assert.deepEqual(all(d, n => n.tag === 'li').map(text), ['Here: due: 2026-03-31; note: (none)', 'Other computer: due: (none); note: bank fees']);
  assert.doesNotMatch(text(d), /Due: 2026-03-31|Note: bank fees/, 'never the row’s own text');
  assert.match(text(d), /The change made here is set aside\. You confirm this as mia\./);
  assert.match(text(byKey(actions, 'confirm-ok')), /Confirm/);
  await click(byKey(actions, 'confirm-ok'));
  assert.deepEqual(calls[1], ['addon.act', {addon:'sync', verb:'keep-theirs', target:'tickets/t_abc123.json', sign:true, seen:KEEP_TARGET}]);
  assert.deepEqual(toasts.at(-1), ['Confirmed. Kept the other version.', 'ok']);
  await click(all(c.noteRow(ROWS[1], null), n => n.tag === 'button')[0]);
  await click(byKey(dialogs.at(-1).actions, 'confirm-ok'));
  assert.deepEqual(calls[2], ['private.move', {}]);
  await click(all(c.noteRow(ROWS[2], null), n => n.tag === 'button')[1]);
  assert.deepEqual(calls[3], ['preview', 't_abc123', 'artifacts', 'payroll-access.txt']);
});

test('no review from the add-on: no sign step, nothing signed', async () => {
  const {c, calls, dialogs, toasts} = context({needs:ROWS});
  await click(all(c.noteRow(ROWS[0], null), n => n.tag === 'button')[0]);
  assert.equal(dialogs.length, 0);
  assert.deepEqual(calls.map(([, a]) => [a.verb, !!a.review, !!a.sign]), [['keep-mine', true, false]]);
  assert.deepEqual(toasts.at(-1), ['This file is not waiting for a choice', 'error']);
});

test('private.move in a row: only from the sync add-on, always with the core’s own label and wording', async () => {
  const sneaky = {...ROWS[1], id:'sync:move:x', actions:[{label:'Keep mine', op:'private.move', sign:true, review:{title:'Keep your version?', body:'Nothing changes.', done:'Kept.'}}]};
  const {c, calls, dialogs} = context({needs:[sneaky]});
  const row = c.noteRow(sneaky, null);
  const [move] = all(row, n => n.tag === 'button');
  assert.equal(text(move), 'Move', 'the row’s label is never shown for a core op');
  await click(move);
  const {d, title} = dialogs.at(-1);
  assert.equal(title, 'Move your orch files out of the team repository?');
  assert.match(text(d), /everyone on the team sees each change/);
  assert.doesNotMatch(text(d), /Keep your version|Nothing changes/);
  await click(byKey(dialogs.at(-1).actions, 'confirm-ok'));
  assert.deepEqual(calls, [['private.move', {}]]);
  // from any other add-on: no button at all (also not when it names a verb next to the op)
  for (const source of ['insights', 'automation']) {
    const other = {...sneaky, source, id:source + ':move:x'};
    assert.equal(all(c.noteRow(other, null), n => String(n.attrs?.className || '').includes('need-acts')).length, 0, source);
    const mixed = {...other, actions:[{label:'Move', op:'private.move', verb:'move', sign:true}]};
    assert.equal(all(c.noteRow(mixed, null), n => String(n.attrs?.className || '').includes('need-acts')).length, 0, source + ' op+verb');
  }
  const smuggled = {...sneaky, actions:[{label:'Fix', op:'ticket.patch', verb:'fix'}]};
  assert.equal(all(c.noteRow(smuggled, null), n => String(n.attrs?.className || '').includes('need-acts')).length, 0, 'an op next to a verb is not a verb');
});

// ORCH-6688: Allow carries the code of the change its line shows; the add-on refuses it once that changed
const HELD = code => ({id:'sync:held:t_abc123', source:'sync', kind:'sync:held', ticket:'t_abc123', title:'Sync needs you', tone:'needs-you', since:'2026-11-11T10:12:00Z',
  text:'Close March books (CLOSE-12): another computer changed Pull requests: Merge when green from “Off” to “On”. Allow?',
  actions:[{label:'Allow', verb:'allow', target:'t_abc123:pull-requests:' + code}, {label:'Ignore', verb:'ignore', target:'t_abc123:pull-requests:' + code}]});

test('an Allow that is refused because the value changed: the reason stays, and the page reads the new line at once', async () => {
  const {c, calls, toasts} = context({needs:[HELD('a1')]});
  const reads = [], taken = [];
  c.act = async (op, args) => { calls.push([op, {...args}]); return {ok:false, status:422, text:'This changed since you saw it. Nothing was used or ignored. Look at it and choose again.'}; };
  c.fetch = async url => { reads.push(url); return {ok:true, json:async () => ({needs:[HELD('b2')]})}; };
  c.accept = next => taken.push(next);
  await click(all(c.noteRow(HELD('a1'), null), n => n.tag === 'button')[0]);
  assert.deepEqual(calls, [['addon.act', {addon:'sync', verb:'allow', target:'t_abc123:pull-requests:a1'}]]);
  assert.match(toasts.at(-1)[0], /Look at it and choose again/); assert.equal(toasts.at(-1)[1], 'error');
  assert.deepEqual(reads, ['/api/state?fresh=1']);
  assert.equal(taken[0].needs[0].id, 'sync:held:t_abc123');
});

test('a redraw keeps the button and updates what it answers: the click is for the line shown now', async () => {
  const {c, calls} = context({needs:[HELD('a1')]});
  const allow = row => all(row, n => n.tag === 'button')[0];
  const kept = allow(c.noteRow(HELD('a1'), null)), fresh = allow(c.noteRow(HELD('b2'), null));
  assert.equal(kept.dataset.key, fresh.dataset.key, 'the page matches the two and keeps the first');
  Object.assign(kept.dataset, fresh.dataset);  // what the page's redraw does (app.js sync): attributes, never listeners
  await click(kept);
  assert.equal(calls[0][1].target, 't_abc123:pull-requests:b2');
});

test('an Allow that went through reads nothing extra', async () => {
  const {c, toasts} = context({needs:[HELD('a1')]});
  let reads = 0;
  c.fetch = async () => { reads++; return {ok:true, json:async () => ({})}; };
  await click(all(c.noteRow(HELD('a1'), null), n => n.tag === 'button')[0]);
  assert.equal(reads, 0); assert.deepEqual(toasts.at(-1), ['Done.', 'ok']);
});

test('Not now waits a day; a row may not name any other core op; snapshots show no buttons', async () => {
  const {c, calls} = context({needs:ROWS});
  await click(all(c.noteRow(ROWS[1], null), n => n.tag === 'button')[1]);
  assert.equal(calls.length, 0);
  assert.equal(all(c.home(), n => String(n.attrs?.className || '').includes('need-acts')).length, 2);
  const acts = n => all(n, x => String(x.attrs?.className || '').includes('need-acts') && !String(x.attrs?.className).includes('need-notice')).length;
  const evil = {...ROWS[1], id:'sync:x:y', actions:[{label:'Delete', op:'ticket.patch', sign:true}]};
  assert.equal(acts(c.noteRow(evil, null)), 0);
  const core = {...ROWS[0], source:'core'};
  assert.equal(acts(c.noteRow(core, null)), 0);
});

// Owner feedback 14 Nov, fb14: a row with answer options but no ticket and no buttons showed as a ticket question
// titled ".json"; every click failed with "That is not a ticket id." and it could not be removed.
test('a row with options but no ticket and no buttons is a notice in plain words that can always be dismissed', async () => {
  const stuck = {id:'sync:paused:zz', source:'sync', kind:'sync:paused', ticket:null, title:'.json', tone:'needs-you', since:'2026-11-11T10:12:00Z',
    text:'Sync paused: “.json” changed here and on another computer.', answer:{question:'q1', options:['Keep mine', 'Keep theirs'], recommended:null}};
  const {c, calls} = context({needs:[stuck]});
  const row = c.noteRow(stuck, null);
  const labels = all(row, n => n.tag === 'button').map(text);
  assert.deepEqual(labels, ['Not now'], 'no answer buttons that can only fail');
  assert.match(text(row), /Sync paused/);
  assert.doesNotMatch(text(row), /Choose an answer|Write your own/);
  await click(all(row, n => n.tag === 'button')[0]);
  assert.equal(calls.length, 0);
  assert.equal(all(c.home(), n => String(n.attrs?.className || '').includes('home-need')).length, 0, 'gone for today');
});

// Owner feedback 14 Nov fb9: the Sync page itself changes the settings (no redirect to Settings), and says in
// plain words what is wrong with one button to press.
// Owner feedback 14 Nov (fb18): the Sync page says where, what and when, the last 5 syncs, and one plain error line + one button.
const INFO = {folder:'Demo', folder_path:'/Users/anna/Work/Demo/.orch', next_run:'2026-11-11T09:30:00Z', counts:{tickets:24, files:31, bytes:18e6}, running:true,
  history:[{at:'2026-11-11T09:15:00Z', ok:true, text:'12 tickets, 3 files'}, {at:'2026-11-11T08:45:00Z', ok:false, text:'could not reach your storage'}]};
function syncPage(card) {
  const {c, ui, calls} = context({settings:{...ON}});
  vm.runInContext("route = () => ({kind:'addon', id:'sync'}); addons = () => [{name:'sync', active:true, dashboard:{label:'Sync', subtitle:'Keep another copy.'}}];", c);
  ui.card = card;
  return {page:c.addonTab('sync'), c, calls, ui};
}
// W-058d (owner 28 Nov) replaces fb9's "controls on the page itself": the page says where the backup goes and when it
// last worked in one line; the choice is edited in Backup settings, one click away.
test('W-058d: #addon/sync opens with "Backed up to <place>, last time <when>" and one link to Backup settings', async () => {
  const cases = [
    [{...BASE}, 'Backed up to your storage at files.example.org, last time 10:15.'],
    [{...BASE, mode:'local', remote:null}, 'Backed up to this computer only, last time 10:15.'],
    [{...BASE, mode:'local', remote:null, last_ok:null, shown:'never'}, 'Backed up to this computer only, last time not yet.'],
    [{...BASE, remote:null, unconfirmed:true}, 'Backed up to this computer (no storage address yet), last time 10:15.'],
  ];
  for (const [card, words] of cases) {
    const {page} = syncPage(card);
    const line = byKey(page, 'sync-line');
    assert.equal(text(all(line, n => n.tag === 'span')[0]), words);
    const link = byKey(line, 'sync-settings-link');
    assert.deepEqual([link.tag, link.attrs.href, text(link)], ['a', '#settings/addons/sync', 'Backup settings →']);
    assert.equal(byKey(page, 'settings-sync'), undefined, 'the choice is not edited here');
    assert.equal(all(page, n => n.attrs?.type === 'radio').length, 0);
  }
});

test('ORCH-3746: Backup off is one empty card with one Turn on backup button, not a quiet line', async () => {
  const {page} = syncPage({...BASE, mode:'off', remote:null});
  assert.equal(byKey(page, 'sync-line'), undefined);
  assert.equal(byKey(page, 'sync-settings-link'), undefined, 'no second route next to the page Settings button');
  const off = byKey(page, 'sync-off');
  assert.match(off.attrs.className, /\bpage-empty\b/);
  assert.equal(text(all(off, n => n.tag === 'h2')[0]), 'Backup is off');
  const go = byKey(off, 'sync-turn-on');
  assert.deepEqual([go.tag, go.attrs.href, text(go)], ['a', '#settings/addons/sync', 'Turn on backup']);
});

test('W-058d: before the setting is read the page says so; a failed read has Try again; what needs you stays on the page', async () => {
  const {page} = syncPage(null);
  assert.equal(text(byKey(page, 'sync-unread')), 'Reading the backup setting…');
  assert.equal(byKey(page, 'sync-line'), undefined);
  const {c, ui} = context({settings:{...ON}});
  vm.runInContext("route = () => ({kind:'addon', id:'sync'}); addons = () => [{name:'sync', active:true, dashboard:{label:'Backup'}}];", c);
  ui.failed = true;
  const failed = c.addonTab('sync');
  assert.match(text(byKey(failed, 'sync-unread')), /Can’t read the backup setting right now\. Nothing was changed\./);
  assert.ok(byKey(failed, 'sync-unread-retry'));
  const paused = syncPage({...BASE, shown:'paused', paused_needs:1, last_error:'Not synced: tickets/t_awwgkw.json: secret', not_synced:[{name:'notes.txt', why:'it may contain a password or access key'}]}).page;
  const needs = byKey(paused, 'sync-page-needs');
  assert.match(text(needs), /Needs you/);
  assert.match(text(byKey(needs, 'sync-paused-help')), /password or access key/);
  assert.match(text(byKey(needs, 'sync-not-synced-0')), /Not backed up: notes\.txt/);
  assert.equal(byKey(syncPage({...BASE}).page, 'sync-page-needs'), undefined, 'nothing wrong: no such card');
});

test('fb9: the sync status loads while the Sync page is open', async () => {
  const {c, calls} = context({settings:{...ON}, answers:{status:{...BASE}}});
  vm.runInContext("route = () => ({kind:'addon', id:'sync'});", c);
  await c.syncLoad();
  assert.deepEqual(calls.map(([, a]) => a.verb), ['status']);
});

test('fb9: a paused sync says in plain words what is wrong and has one button to press', () => {
  const {c, ui} = context({settings:{...ON}});
  ui.card = {...BASE, shown:'paused', paused_needs:1, last_error:'Not synced: tickets/t_awwgkw.json: secret'};
  const card = c.syncCard(ON);
  const line = text(byKey(card, 'sync-paused-help'));
  assert.match(line, /password or access key/);
  assert.match(line, /^Backup stopped: a ticket or file may contain a password or access key\. /);
  assert.doesNotMatch(line, /t_awwgkw|: secret/);
  const button = byKey(card, 'sync-paused-button');
  assert.equal(button.tag, 'a');
  assert.equal(button.attrs.href, '#home');
  assert.equal(text(button), 'Review it now');
  const err = text(byKey(card, 'sync-last-error'));
  assert.doesNotMatch(err, /: secret$/);
});

// Owner feedback 14 Nov (W13): the sweep pressed "Sync now" while sync was off here: a refused request (422) in the console.
test('Sync now is not offered while the saved sync mode is off', () => {
  const src = require('node:fs').readFileSync(require('node:path').join(__dirname, '../src/orch_dashboard/web/pages/settings.js'), 'utf8');
  const i = src.indexOf("'data-key':'sync-now'");
  assert.ok(/saved\.where === 'off'/.test(src.slice(i, i + 120)));
});

test('fb18: the Sync page shows Where, What and When, then the last syncs', () => {
  const {page} = syncPage({...BASE, ...INFO});
  assert.match(text(byKey(page, 'sync-where-info')), /Your storage repository.*https:\/\/files\.example\.org\/mia\/month-end.*Local history: \/Users\/anna\/Work\/Demo\/\.orch/);
  assert.match(text(byKey(page, 'sync-what-info')), /Tickets and their attached files.*Saved locally: 24 tickets · 31 files · 18 MB.*Other workspace files, settings, passwords and keys are not included/);
  assert.match(text(byKey(page, 'sync-when-info')), /Every 15 minutes while running.*Last copy: .*Next:/);
  assert.match(text(byKey(page, 'sync-service')), /Next:/);
  const rows = all(byKey(page, 'sync-history'), n => n.attrs?.['data-key'] === 'sync-history-row');
  assert.equal(rows.length, 2);
  assert.match(text(rows[0]), /12 tickets, 3 files/);
  assert.match(text(rows[1]), /Could not reach your storage/);
});
const settingsCard = card => { const {c, ui} = context(); ui.card = card; return c.syncCard(ON); };
test('fb18: the storage choice says "Another computer or your own storage" and gives an example address', () => {
  const card = settingsCard({...BASE, ...INFO});
  assert.match(text(byKey(card, 'sync-where-row-remote')), /Another computer or your own storage/);
  assert.match(text(byKey(card, 'sync-addr-example')), /github\.com\/your-name\/orch-copy/);
});
test('ORCH-5101: another place is offered only when Backup can save it; one in use stays shown', () => {
  const local = {...BASE, ...INFO, mode:'local', remote:null};
  assert.ok(byKey(settingsCard(local), 'sync-where-row-remote'));
  const card = settingsCard({...local, remote_allowed:false});
  assert.equal(byKey(card, 'sync-where-row-remote'), undefined);
  assert.ok(byKey(card, 'sync-where-row-local') && byKey(card, 'sync-where-row-off'));
  assert.equal(byKey(settingsCard({...BASE, ...INFO, remote_allowed:false}), 'sync-where-remote').checked, true);
});
test('fb18: a failed sync is one plain sentence and one button, never a raw error', async () => {
  const {page, calls} = syncPage({...BASE, ...INFO, shown:'offline', last_error:'offline'});
  const banner = byKey(page, 'sync-error');
  assert.match(text(banner), /The last copy was not finished\..*could not reach your storage/);
  assert.equal(all(banner, n => n.tag === 'button').length, 1);
  assert.doesNotMatch(text(banner), /offline$/);
  const ok = syncPage({...BASE, ...INFO});
  assert.equal(byKey(ok.page, 'sync-error'), undefined);
  assert.equal(byKey(syncPage({...BASE, ...INFO, mode:'off', shown:'off'}).page, 'sync-where-info'), undefined);
});

test('ORCH-184: changing Sync in Settings drops the Sync page\'s saved view, so the page and Settings never disagree', async () => {
  const {c} = context({answers:{set:{mode:'local'}, status:BASE}});
  vm.runInContext("addonViews.sync = {state:'ok', view:{}}; addonViews.other = {state:'ok'};", c);
  await vm.runInContext("syncRead()", c);
  assert.equal(vm.runInContext("!!addonViews.sync", c), true, 'reading the status keeps it');
  await vm.runInContext("syncAct('set', 'local')", c);
  assert.equal(vm.runInContext("addonViews.sync", c), undefined, 'a change drops it');
  assert.equal(vm.runInContext("!!addonViews.other", c), true, 'other add-ons keep theirs');
});

test('before the sync status is read no choice is selected (not a false Off), then the real mode shows', () => {
  const {c, ui} = context();
  ui.card = null;
  const before = c.syncCard(ON);
  assert.deepEqual(all(before, n => n.attrs?.type === 'radio').map(n => [n.attrs.value, n.checked, n.attrs.disabled]), [['off', false, true], ['local', false, true], ['remote', false, true]]);
  assert.match(text(byKey(before, 'sync-unread')), /Reading the backup setting/);
  const busy = n => all(n, x => x.attrs?.id === 'sync-card')[0].attrs['aria-busy'];
  assert.equal(busy(before), 'true', 'orch shot waits while the setting is read (ORCH-2021)');
  ui.card = {...BASE, mode:'local', remote:null};
  const after = c.syncCard(ON);
  assert.equal(byKey(after, 'sync-where-local').checked, true);
  assert.equal(byKey(after, 'sync-unread'), undefined);
  assert.equal(busy(after), 'false');
});

test('bug hunt 17 Nov: each place to keep a copy says what it does, and the card names the choice, not the add-on again', () => {
  const card = settingsCard({...BASE, ...INFO});
  for (const [key, want] of [['off', /No copy is kept\./], ['local', /Nothing is sent to another device\./], ['remote', /private place you own/]])
    assert.match(text(byKey(card, 'sync-where-says-' + key)), want);
  assert.equal(all(card, n => n.tag === 'h3' && text(n) === 'Backup').length, 0);
  assert.equal(text(all(byKey(card, 'sync-where-head'), n => n.tag === 'h3')[0]), 'Where to keep a copy');
  assert.equal(all(card, n => n.tag === 'fieldset')[0].attrs['aria-labelledby'], 'sync-where-title');
});

test('ORCH-413: the status is read with a GET, never a click: a page without a session sends nothing that is refused', async () => {
  const {c, calls, ui} = context({settings:{...ON}, answers:{status:{...BASE}}});
  await c.syncLoad();
  assert.deepEqual(calls, [['addon.read', {addon:'sync', verb:'status'}]]);
  assert.equal(ui.card.mode, 'remote');
  const card = c.syncCard(ON);
  assert.equal(byKey(card, 'sync-unread'), undefined);
  assert.equal(byKey(card, 'sync-where-remote').checked, true);
});

test('ORCH-413: a status read that fails says so with Try again, and sends no click', async () => {
  const {c, calls, ui} = context({settings:{...ON}});
  c.fetch = async () => ({ok:false, status:422, json:async () => { throw new Error('not json'); }});
  ui.card = null;
  await c.syncLoad();
  assert.deepEqual(calls, []);
  assert.equal(ui.card, null);
  // not a "Reading…" line forever: what happened and one button that reads again (a GET, still no click)
  const card = c.syncCard(ON);
  assert.match(text(byKey(card, 'sync-unread')), /Can’t read the backup setting right now\. Nothing was changed\./);
  assert.equal(byKey(card, 'sync-unread').attrs.role, 'alert');
  c.fetch = async () => ({ok:true, status:200, json:async () => ({...BASE, mode:'local', remote:null})});
  await click(byKey(card, 'sync-unread-retry'));
  assert.equal(ui.failed, false);
  assert.equal(ui.card.mode, 'local');
  assert.deepEqual(calls, []);
});

test('Sync page polish: no "Last error: none", plurals, history lines start with a capital', () => {
  const {page} = syncPage({...BASE, ...INFO, counts:{tickets:1, files:1, bytes:900}, history:[{at:'2026-11-11T09:15:00Z', ok:true, text:'nothing new'}]});
  assert.equal(byKey(page, 'sync-details'), undefined, 'nothing went wrong: no error line at all');
  assert.match(text(byKey(page, 'sync-what-info')), /^What is backed up.*Saved locally: 1 ticket · 1 file · 1 KB/);
  assert.match(text(byKey(page, 'sync-history')), /Nothing new/);
  assert.equal(text(byKey(settingsCard({...BASE, ...INFO, shown:'never'}), 'sync-status')), 'No backup yet');
});

// ORCH-2160: saved destinations remain explicit even when a draft or a stopped run exists.
test('Backup distinguishes local history, a remote destination and an unconfirmed address', () => {
  for (const folder_path of ['/Users/anna/Work/Demo/.orch', 'C:\\Users\\Anna Müller\\Work files\\.orch']) {
    const {page} = syncPage({...BASE, ...INFO, mode:'local', remote:null, interval:5, folder_path});
    const where = text(byKey(page, 'sync-where-info'));
    assert.ok(where.includes(folder_path));
    assert.match(where, /Workspace folder only.*No backup on another device/);
    assert.match(text(byKey(page, 'sync-when-info')), /Every 5 minutes/);
  }
  const {page} = syncPage({...BASE, ...INFO, remote:null, unconfirmed:true});
  assert.match(text(byKey(page, 'sync-where-info')), /Choose a storage address in Backup settings.*No backup on another device/);
  const remote = 'git@example.org:team/a-repository-with-a-long-name.git';
  assert.ok(text(byKey(syncPage({...BASE, ...INFO, remote}).page, 'sync-where-info')).includes(remote));
});
test('ORCH-3834: a sign-in, address or rule problem says what failed and the next step, never offline', () => {
  const problem = 'Your storage did not accept the sign-in. Sign in to it with git on this computer (or renew the token), then sync again';
  const {page} = syncPage({...BASE, ...INFO, shown:'problem', last_error:'auth', problem});
  const banner = byKey(page, 'sync-error');
  assert.ok(text(banner).includes(problem.replace('then sync', 'then back up') + '.'));
  assert.doesNotMatch(text(banner), /could not reach/);
  assert.doesNotMatch(text(byKey(page, 'sync-when-info')), /Waiting for a connection/);
  const {c, ui} = context();
  ui.card = {...BASE, shown:'problem', last_error:'auth', problem};
  const card = c.syncCard(ON);
  assert.equal(text(byKey(card, 'sync-status')), 'Not backed up, see below');
  assert.match(byKey(card, 'sync-status').attrs.className, /you/);
});
test('Backup never promises a next run while paused, offline or stopped', () => {
  for (const [change, expected] of [[{shown:'paused'}, /Paused/], [{shown:'offline'}, /Waiting for a connection/], [{running:false}, /Backup is stopped/]]) {
    const {page} = syncPage({...BASE, ...INFO, ...change});
    const when = text(byKey(page, 'sync-when-info'));
    assert.match(when, expected);
    assert.doesNotMatch(when, /Next:/);
  }
});

test('Backup counts describe zero and one saved ticket without claiming a remote upload', () => {
  for (const [n, expected] of [[0, /Saved locally: 0 tickets · 0 files/], [1, /Saved locally: 1 ticket · 1 file/]]) {
    const {page} = syncPage({...BASE, ...INFO, counts:{tickets:n, files:n, bytes:0}, not_synced:[]});
    assert.match(text(byKey(page, 'sync-what-info')), expected);
    assert.doesNotMatch(text(byKey(page, 'sync-what-info')), /Skipped files are listed/);
  }
});

// ---- The encrypted copy (ORCH-5201): the card above "Where to keep a copy" ----
const OFF_COPY = {on:false, folder:null, last_ok:null, code_seen:false, shown:'off', place:null};
const ON_COPY = {on:true, folder:'/Users/mia/Cloud', place:'iCloud Drive', shown:'copied', last_ok:'2026-11-11T09:15:00Z', files:1284, bytes:312e6, left_out:0, code_seen:true};
const PLACES = {places:[{name:'iCloud Drive', folder:'/Users/mia/Cloud', kind:'cloud'}, {name:'Backup', folder:'/Volumes/Backup', kind:'disk'}], example:'/Users/mia/Documents/Copies'};
// the code's own route; every other fetch stays the status read
function withCode(c, code, asked = []) {
  const read = c.fetch;
  c.fetch = async (url, opts) => url !== '/api/copy-code' ? read(url, opts) : (asked.push(opts), {ok:true, status:200, json:async () => ({value:code})});
  c.dialog = title => { const d = node('dialog', {title}), actions = node('div', {}, [node('button', {}, ['Cancel'])]); Object.defineProperty(actions, 'firstChild', {get() { return this.children[0]; }}); c.shownDialog = d; return {d, actions}; };
  return asked;
}
const pick = (n, value) => { const r = all(n, x => x.attrs?.name === 'copy-place' && x.attrs.value === value)[0]; r.listeners.change.forEach(f => f()); };

test('encrypted copy: choose a folder (none picked for you), Turn on, the code in one dialog, I wrote it down', async () => {
  const on = {...ON_COPY, shown:'copying', last_ok:null, code_seen:false};
  let copy = OFF_COPY;
  const {c, calls, ui} = context({answers:{status:() => ({...BASE, copy}), 'copy-places':PLACES,
    'copy-on':() => ({copy:copy = on}), 'copy-written':() => ({copy:copy = {...on, code_seen:true}})}});
  const asked = withCode(c, 'ABCD-EFGH');
  ui.card = {...BASE, copy};
  const card = () => byKey(c.syncCard(ON), 'settings-copy');
  assert.match(text(card()), /^Encrypted copy Keep a copy outside this computer .*Choose a folder$/);
  await click(byKey(card(), 'copy-choose'));
  const radios = all(card(), n => n.attrs?.type === 'radio');
  assert.deepEqual(radios.map(n => [n.attrs.value, n.checked]), [['/Users/mia/Cloud', false], ['/Volumes/Backup', false], ['other', false]]);
  assert.match(text(card()), /Disk “Backup” Only copied while the disk is connected\./);
  assert.equal(byKey(card(), 'copy-turn-on').disabled, true, 'nothing picked yet');
  pick(card(), '/Users/mia/Cloud');
  assert.equal(byKey(card(), 'copy-turn-on').disabled, false);
  await click(byKey(card(), 'copy-turn-on'));
  assert.deepEqual(calls.find(([, a]) => a.verb === 'copy-on')[1], {addon:'sync', verb:'copy-on', target:'/Users/mia/Cloud'});
  assert.equal(asked.length, 1);
  assert.match(text(c.shownDialog), /Later Copy code I wrote it down/);
  assert.equal(text(byKey(c.shownDialog, 'copy-code-value')), 'ABCD-EFGH');
  assert.doesNotMatch(JSON.stringify([ui.card, vm.runInContext('copyUi', c), calls]), /ABCD-EFGH/, 'the code is only in the dialog');
  assert.match(text(card()), /Copying….*Write down your recovery code\..*It is being made now/);
  await click(byKey(c.shownDialog, 'copy-written'));
  assert.equal(byKey(card(), 'copy-unwritten'), undefined);
  assert.match(text(byKey(card(), 'copy-code')), /You said you wrote it down/);
});

test('ORCH-6912: the encrypted copy says how to get it back on a new computer, below the code', () => {
  const back = "orch init --no-starter; orch addon add sync; orch sync copy restore '/Users/mia/Cloud'";
  const {c, ui} = context();
  const card = copy => { ui.card = {...BASE, copy}; return byKey(c.syncCard(ON), 'settings-copy'); };
  const shown = card({...ON_COPY, back});
  assert.match(text(shown), /Recovery code.*Get it back on a new computer Install orch, open an empty folder, run this line and type the recovery code\..*Not in the copy/);
  const row = byKey(shown, 'copy-back');
  assert.equal(text(byKey(row, 'copy-back-line')), back);
  assert.equal(all(row, n => n.tag === 'button')[0].attrs['data-copy-text'], back);
  // no copy to get back yet, or an older Backup that does not say the line: nothing half
  assert.equal(byKey(card({...ON_COPY, back, last_ok:null}), 'copy-back'), undefined);
  assert.equal(byKey(card(ON_COPY), 'copy-back'), undefined);
});

test('encrypted copy: a typed folder that is refused says why and keeps what was typed', async () => {
  const {c, ui} = context({answers:{'copy-places':{places:[], example:'/Users/mia/Documents/Copies'}}});
  ui.card = {...BASE, copy:OFF_COPY};
  const act = c.act;
  c.act = async (op, a) => a.verb === 'copy-on' ? {ok:false, text:'This folder does not exist: /nope. Make it first, then try again.'} : act(op, a);
  const card = () => byKey(c.syncCard(ON), 'settings-copy');
  await click(byKey(card(), 'copy-choose'));
  pick(card(), 'other');
  const field = byKey(card(), 'copy-path');
  assert.equal(field.attrs.placeholder, '/Users/mia/Documents/Copies');
  field.value = '/nope'; field.listeners.input[0]();
  await click(byKey(card(), 'copy-turn-on'));
  assert.match(text(byKey(card(), 'copy-error')), /does not exist/);
  assert.equal(byKey(card(), 'copy-path').attrs.value, '/nope');
});

test('encrypted copy: the last good copy, a missing folder with Try again, and Backup never says "no copy" while it runs', () => {
  const {c, ui} = context();
  ui.card = {...BASE, mode:'off', shown:'off', copy:ON_COPY};
  const card = () => byKey(c.syncCard(ON), 'settings-copy');
  assert.equal(text(byKey(card(), 'copy-status')), 'Copied 10:15');
  assert.match(text(byKey(card(), 'copy-last')), /Last good copy 10:15 · 1,284 files · 312 MB\. The last 14 days stay\. Copy now/);
  assert.equal(c.syncInfoLine(ui.card, false), null);
  ui.card.copy = {...ON_COPY, shown:'problem', problem:'The folder is not there. Connect the disk or the cloud drive, then try again.', last_ok:'2026-11-07T09:15:00Z'};
  assert.match(text(byKey(card(), 'copy-problem')), /The folder is not there\..*Try again/);
  assert.match(text(byKey(card(), 'copy-last')), /4 days ago/);
  assert.equal(byKey(card(), 'copy-now'), undefined, 'one way to try again');
  ui.card.copy = {...ON_COPY, shown:'problem', problem:'The key of this encrypted copy is not on this computer.', code_seen:false, no_key:true};
  assert.equal(byKey(card(), 'copy-unwritten'), undefined, 'no code to show when its key did not come along');
  ui.card.copy = undefined;
  assert.equal(card(), undefined, 'an older add-on brings no card');
});

test('encrypted copy: a status read that began before a click never undoes it; not running says so', async () => {
  let release;
  const {c, ui} = context({settings:ON, answers:{'copy-off':{copy:OFF_COPY}}});
  ui.card = {...BASE, copy:ON_COPY};
  c.fetch = () => new Promise(done => { release = () => done({ok:true, json:async () => ({...BASE, copy:ON_COPY})}); });
  const reading = c.syncLoad();
  await click(byKey(c.syncCard(ON), 'copy-turn-off'));
  release(); await reading;
  assert.equal(ui.card.copy.on, false);
  ui.card = {...BASE, running:false, copy:{...ON_COPY, shown:'never', last_ok:null}};
  assert.match(text(byKey(c.syncCard(ON), 'copy-last')), /Not made yet\. Backup is not running\. Turn Backup off and on\./);
});

// ---- ORCH-5508: the Backup page (#addon/sync) names the encrypted copy and shows its problem ----
const NOT_THERE = 'The folder is not there. Connect the disk or the cloud drive, then try again.';
const DAMAGED = 'The key of the encrypted copy is damaged, so no new copy can be made. Choose the folder again to start a new copy with a new recovery code. The copies made so far still open with the code you wrote down.';
test('ORCH-5508: with "On this computer only" and the encrypted copy both on, the Backup page names the copy and never says there is no backup elsewhere', () => {
  const {page} = syncPage({...BASE, ...INFO, mode:'local', remote:null, interval:5, copy:ON_COPY});
  assert.equal(text(byKey(page, 'sync-line')).replace(' Backup settings →', ''), 'Backed up to this computer, last time 10:15. Encrypted copy in iCloud Drive, last time 10:15.');
  assert.equal(text(byKey(page, 'sync-copy-info')), 'Encrypted copy in iCloud Drive, last time 10:15.');
  assert.doesNotMatch(text(page), /No backup on another device|computer only|folder only/);
  assert.equal(byKey(page, 'copy-page-problem'), undefined, 'nothing wrong: no banner');
  // a storage address and the copy: both are named
  const both = syncPage({...BASE, ...INFO, copy:ON_COPY}).page;
  assert.match(text(byKey(both, 'sync-line')), /Backed up to your storage at files\.example\.org, last time 10:15\. Encrypted copy in iCloud Drive, last time 10:15\./);
  assert.match(text(byKey(both, 'sync-where-info')), /Your storage repository.*Encrypted copy in iCloud Drive/);
  // the copy off (or an older add-on without it): the page says what it said before
  for (const copy of [OFF_COPY, undefined]) {
    const alone = syncPage({...BASE, ...INFO, mode:'local', remote:null, copy}).page;
    assert.match(text(byKey(alone, 'sync-line')), /^Backed up to this computer only, last time 10:15\./);
    assert.match(text(byKey(alone, 'sync-where-info')), /Workspace folder only.*No backup on another device\./);
    assert.equal(byKey(alone, 'sync-copy-info'), undefined);
  }
  // Backup settings: the copy's own card is right below the line, so the line only stops saying "only"
  const {c} = context();
  assert.equal(text(c.syncInfoLine({...BASE, mode:'local', remote:null, copy:ON_COPY}, false)), 'Backed up to this computer, last time 10:15.');
});

test('ORCH-6781: Off does not say that no copy is kept while the encrypted copy is on', () => {
  const says = copy => { const {c, ui} = context(); ui.card = {...BASE, mode:'off', shown:'off', remote:null, copy}; return text(byKey(c.syncCard(ON), 'sync-where-says-off')); };
  assert.equal(says(ON_COPY), 'Only the encrypted copy is kept.');
  for (const copy of [OFF_COPY, undefined]) assert.equal(says(copy), 'No copy is kept.');
});

test('ORCH-5508: a failing encrypted copy shows its problem with Try again on the Backup page, with both on and with the copy alone', async () => {
  const failing = {...ON_COPY, shown:'problem', problem:NOT_THERE, last_ok:'2026-11-07T09:15:00Z'};
  for (const card of [{...BASE, ...INFO, mode:'local', remote:null, copy:failing}, {...BASE, mode:'off', shown:'off', remote:null, copy:failing}]) {
    const {page, calls} = syncPage(card);
    const banner = byKey(page, 'copy-page-problem');
    assert.equal(banner.attrs.role, 'alert');
    assert.match(text(banner), /^The encrypted copy was not made\. The folder is not there\. Connect the disk or the cloud drive, then try again\. Try again$/);
    assert.match(text(byKey(page, 'sync-line')), /Encrypted copy in iCloud Drive: the last good copy is from 10:15\./, 'the line is not calm while it fails');
    assert.doesNotMatch(text(byKey(page, 'sync-line')), /Encrypted copy in iCloud Drive, last time/);
    await click(byKey(banner, 'copy-page-retry'));
    assert.deepEqual(calls.find(([, a]) => a.verb === 'copy-now')[1], {addon:'sync', verb:'copy-now', target:'sync'});
  }
  const never = syncPage({...BASE, mode:'off', shown:'off', remote:null, copy:{...failing, last_ok:null}}).page;
  assert.match(text(byKey(never, 'sync-line')), /Encrypted copy in iCloud Drive: not made yet\./);
});

test('encrypted copy: the files it leaves out are named (ORCH-6557)', () => {
  const {c, ui} = context();
  const last = copy => { ui.card = {...BASE, copy:{...ON_COPY, ...copy}}; return text(byKey(byKey(c.syncCard(ON), 'settings-copy'), 'copy-last')); };
  assert.match(last({left_out:1, left_out_names:['schlüssel ä.pem']}), /Left out: 1 file that may be a key or a link: schlüssel ä\.pem\./);
  assert.match(last({left_out:7, left_out_names:['a', 'b', 'c', 'd', 'e', 'f', 'g']}), /: a, b, c, d, e and 2 more\./);
  assert.match(last({left_out:2}), /Left out: 2 files that may be a key or a link\./);
  // ORCH-6783: a file held shut waits for the next copy, and the card says which
  assert.match(last({held:1, held_names:['Preise.xlsx']}), /Not copied this time: 1 file another program holds or orch may not read: Preise\.xlsx\. Close it; the next copy takes it\./);
  assert.doesNotMatch(last({held:0, held_names:[]}), /Not copied/);
});

test('ORCH-5508: a damaged key names the way on (a new copy from the folder choice), with no Try again and no code to write down', async () => {
  const damaged = {...ON_COPY, shown:'problem', problem:DAMAGED, key_damaged:true, code_seen:false};
  const {page, calls} = syncPage({...BASE, ...INFO, mode:'local', remote:null, copy:damaged});
  const banner = byKey(page, 'copy-page-problem');
  assert.ok(text(banner).includes(DAMAGED));
  assert.equal(byKey(banner, 'copy-page-retry'), undefined, 'trying again never helps');
  const go = byKey(banner, 'copy-page-settings');
  assert.deepEqual([go.tag, go.attrs.href, text(go)], ['a', '#settings/addons/sync', 'Open Backup settings']);
  assert.equal(calls.some(([, a]) => a?.verb === 'copy-now'), false);
  // Backup settings: the same line with the one button that opens the folder choice
  const {c, ui, calls:sent} = context({answers:{'copy-places':PLACES}});
  ui.card = {...BASE, copy:damaged};
  const card = () => byKey(c.syncCard(ON), 'settings-copy');
  assert.ok(text(byKey(card(), 'copy-problem')).includes(DAMAGED));
  assert.equal(byKey(card(), 'copy-retry'), undefined);
  assert.equal(byKey(card(), 'copy-unwritten'), undefined, 'no code that can be shown: nothing to write down');
  await click(byKey(card(), 'copy-new'));
  assert.ok(sent.some(([, a]) => a.verb === 'copy-places'));
  assert.match(text(byKey(card(), 'copy-review')), /You see your new recovery code next/);
  assert.equal(text(byKey(card(), 'copy-turn-on')), 'Use this folder');
});

// ORCH-6542: after Save the page showed the OLD choice again, beside "Saved.", until the new status was read.
test('Save keeps the new choice on the page until the new status is there', async () => {
  const seen = [];  // what a redraw at that moment shows; the page redraws at any time, also while the status is read
  const look = () => seen.push(vm.runInContext('syncNow().where', c));
  const {c, ui, toasts} = context({answers:{set:{mode:'local'}, status:() => { look(); return {...BASE, mode:'local', remote:null}; }}});
  ui.card = {...BASE, mode:'off', remote:null, shown:'never'}; ui.draft = {where:'local', addr:'', every:'15'};
  c.render = look;
  await c.syncSave();
  assert.deepEqual([...new Set(seen)], ['local'], 'never the old choice');
  assert.equal(ui.card.mode, 'local');
  assert.equal(ui.draft, null);
  assert.equal(ui.busy, false);
  assert.deepEqual(toasts.map(([t]) => t), ['Saved.']);
});

// ORCH-6542: "Review it now" opened Home at its top; the row it means is the last one there, out of sight.
test('Review it now goes to the row of the backup on Home, once Home is drawn', async () => {
  const {c, ui} = context({settings:{...ON}});
  ui.card = {...BASE, shown:'paused', paused_needs:1, last_error:'Not synced: tickets/t_awwgkw/artifacts/a.zip: cannot-check'};
  c.window.scrollY = 0;
  for (const key of ['sync-paused-button', 'sync-paused-link']) {
    const went = [], waits = [], first = {focus:o => { went.push(['focus', o.preventScroll]); c.document.activeElement = first; }};
    let drawn = false, top = 700;
    const row = {scrollIntoView:o => went.push(['scroll', o.block]), querySelector:() => first, contains:n => n === first, getBoundingClientRect:() => ({top})};
    c.document.activeElement = null;
    c.document.querySelector = q => drawn && q.includes('data-need-row^="sync:"') ? row : null;
    c.setTimeout = fn => { waits.push(fn); return 1; };
    await click(byKey(c.syncCard(ON), key));
    waits.shift()();
    assert.equal(c.location.hash, '#home');
    assert.deepEqual(went, [], 'Home is not drawn yet');
    drawn = true;
    waits.shift()(); waits.shift()();
    assert.deepEqual(went, [['scroll', 'center'], ['focus', true]], key);
    top = 900;  // an add-on card came in above it
    waits.shift()(); waits.shift()();
    assert.deepEqual(went.slice(2), [['scroll', 'center']], 'the page follows the row');
    c.document.activeElement = {};
    waits.shift()();
    assert.equal(waits.length, 0, 'the person went on: the page stays where it is');
  }
});
