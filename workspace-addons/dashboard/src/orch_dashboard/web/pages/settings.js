'use strict';
// Settings, add-on pages and add-on actions.
let settingsTab = 'home', settingsAddon = null, settingsAtSafety = false;
// D6 (26 Nov): where an add-on's settings were opened from ({hash, label}), so "Back to <add-on name>" returns there in one
// hop. Opened from Settings › Add-ons (or a fresh load): Back goes to that list.
let settingsBack = null;
function noteSettingsBack(oldUrl, hash) {
  const m = /^#settings\/addons\/([a-z][a-z0-9-]{1,31})$/.exec(hash || '');
  if (!m) return;
  const prev = String(oldUrl || '').includes('#') ? String(oldUrl).slice(String(oldUrl).indexOf('#')) : '';
  if (prev === '#settings') { settingsBack = {hash:'#settings', label:'Settings'}; return; }
  if (/^#settings(\/|$)/.test(prev)) { if (prev === '#settings/addons' || prev.startsWith('#settings/addons/')) settingsBack = null; return; }
  const own = /^#addon\/([a-z][a-z0-9-]{1,31})(?:[/#?]|$)/.exec(prev);
  const row = own && array(state?.settings?.addons).find(a => a && a.name === own[1]);
  const label = own ? (row ? rowLabel(row) : addonLabel(addons().find(a => a.name === own[1]))) : prev === '' || prev === '#' || prev === '#home' ? 'Home' : prev.startsWith('#tickets') ? 'Tickets' : prev.startsWith('#review') ? 'Review' : null;
  settingsBack = label ? {hash:prev || '#home', label} : null;
}
const settingsBusy = new Set();
// ORCH-227: a choice shows at once, with "Saving…", while it is saved; a click while one saves is sent after it (the
// last click wins). settingsPending holds the picked value per key, settingsQueued the next send.
const settingsPending = new Map(), settingsQueued = new Map();
async function settingsChoose(key, value, send) {
  settingsPending.set(key, value);
  if (settingsBusy.has(key)) { settingsQueued.set(key, send); render(); return null; }
  let result = await send();
  while (settingsQueued.has(key)) {
    const next = settingsQueued.get(key);
    settingsQueued.delete(key);
    result = await next();
  }
  settingsPending.delete(key);
  render();
  return result;
}
const settingsSaving = key => settingsPending.has(key) ? settingsText('span', {className:'meta', role:'status', 'data-key':'settings-saving-' + key}, 'Saving…') : null;
// The add-on's name, the same whether it is on or off (never the lower-case package name, never a tab label).
const rowLabel = a => capitalise(a?.label || a?.dashboard?.label || a?.name || 'add-on');
// "Turning on…" next to a switch while the change runs (it can take half a minute: the services restart).
// While the dashboard restarts after the change: "Waiting for orch to restart…" (ORCH-1046).
const switchBusy = a => settingsBusy.has('addon-' + a.name) ? h('span', {className:'meta', 'data-key':'addon-busy-' + a.name, role:'status'}, addonWaiting.has(a.name) ? ADDON_WAIT_TEXT : a.active ? 'Turning off…' : 'Turning on…') : null;
// A change of the add-ons restarts this page's server: nothing asks it (or an add-on's page) until it is back.
const addonChanging = () => [...settingsBusy].some(k => String(k).startsWith('addon-'));
const asList = value => Array.isArray(value) ? value : [value];
const folderName = path => String(path || '').replace(/[\\/]+$/, '').split(/[\\/]/).pop();
const settingsText = (tag, attrs, value) => {
  const node = h(tag, attrs);
  node.textContent = String(value ?? '');
  return node;
};
const addonOpen = new Set(), agentTests = Object.create(null);
const short = text => { const first = String(text || '').split(/(?<=[.!?])\s/)[0]; return first.length > 70 ? first.slice(0, 67).replace(/\s+\S*$/, '') + '…' : first; };
const FULL_WARNING = 'Never asks: a helper can change or delete anything in this folder and run any command without asking.';
const PERMISSION_CHOICES = [['ask', 'Asks first', 'Before it changes anything. Example: it asks before editing a file.'], ['auto', 'Asks for risky things', 'It works on its own and asks only when something is risky. Example: it asks before deleting.'], ['full', 'Never asks', 'It changes things without asking. Example: it deletes a file straight away. Only use this if you trust it.']];
// ORCH-3274: Allowed without asking (the words the owner picked, 6 Dec): the scripts a helper may run here without asking
// (orch run allowed), each with when it was last used and Remove. Only the person adds one (after Run once, its line in
// the chat) or removes one; GET /api/allowed reads the list for the sign-in link's session only.
const allowedUi = {rows:null, ownerOnly:false, loading:false, failed:false, at:0, busy:new Set()};
// A read of Settings that failed is asked again by itself at most once a minute (every answer draws the page, and every
// drawing asks); Try again asks at once (ORCH-4856).
const SETTINGS_ASK_MS = 60000;
const settingsAskedJustNow = ui => Date.now() - ui.at < SETTINGS_ASK_MS;
function settingsLoadFailed(key, text, again, busy = false) {
  const b = button('Try again', 'outline sm', again);
  b.dataset.key = key + '-retry';
  b.disabled = busy;
  return h('div', {className:'card-row', role:'alert', 'data-key':key + '-failed'}, settingsText('p', {className:'meta grow'}, text), b);
}
function allowedLoad(force = false) {
  if (snapshot || typeof fetch !== 'function' || allowedUi.loading || (!force && (allowedUi.rows || settingsAskedJustNow(allowedUi)))) return;
  allowedUi.loading = true; allowedUi.at = Date.now();
  fetch('/api/allowed', {cache:'no-store'}).then(r => r.ok ? r.json() : null).catch(() => null).then(d => {
    allowedUi.failed = !Array.isArray(d?.allowed);
    allowedUi.rows = allowedUi.failed ? null : d.allowed;  // not read: the page says so, never "None yet"
    allowedUi.ownerOnly = d?.owner_only === true;
    allowedUi.loading = false;
    if (route().kind === 'settings') render();
  });
}
function allowedCard() {
  if (snapshot) return null;
  allowedLoad();
  const rows = allowedUi.rows || [];
  const day = at => Number.isFinite(Date.parse(at || '')) ? new Date(at).toLocaleDateString('en-GB', {day:'numeric', month:'short'}) : '';
  const used = r => r.last_used ? 'Last used ' + (typeof age === 'function' ? age(r.last_used) : String(r.last_used).slice(0, 10)) : 'Not used yet';
  const body = allowedUi.failed ? [settingsLoadFailed('settings-allowed', 'The list of allowed commands could not be loaded.', () => { allowedUi.failed = false; allowedLoad(true); render(); })]
    : !allowedUi.rows ? [settingsText('p', {className:'card-row meta'}, 'Loading\u2026')]
    : allowedUi.ownerOnly ? [settingsText('p', {className:'card-row meta', 'data-key':'settings-allowed-owner'}, 'Only the owner sees this list.')]
    : !rows.length ? [settingsText('p', {className:'card-row meta', 'data-key':'settings-allowed-empty'}, 'None yet. After you Run once a script from a helper\u2019s card, its line in the chat offers Allow without asking next time.')]
    : rows.map(r => h('div', {className:'card-row', 'data-key':'settings-allowed-' + r.id},
        h('div', {className:'grow'}, settingsText('code', {className:'run-code'}, String(r.command || '')), settingsText('p', {className:'meta'}, used(r) + (day(r.added) ? ' \u00b7 allowed on ' + day(r.added) : ''))),
        h('div', {}, h('button', {type:'button', className:'btn outline sm', 'data-action':'allowed-remove', 'data-entry':r.id, 'data-key':'settings-allowed-remove-' + r.id, disabled:allowedUi.busy.has(r.id)}, 'Remove'))));
  return h('div', {className:'stack', 'data-key':'settings-allowed'}, h('h2', {className:'set-sub'}, 'Allowed without asking'),
    h('div', {className:'card'}, settingsText('p', {className:'card-row meta'}, window.LIVE_ALLOW_WORDS || 'Runs without asking; it has your account\u2019s rights.'), ...body));
}
async function allowedRemove(entry) {
  allowedUi.busy.add(entry); render();
  const r = await act('run.allow.remove', {entry}, {quiet:true});
  allowedUi.busy.delete(entry);
  if (r.ok) window.orch?.toast?.('Removed. Helpers ask again before they run it.', 'ok');
  else window.orch?.toast?.(r.text || 'It was not removed. Try again.', 'error');
  allowedLoad(true);
}
if (typeof document === 'object' && typeof document.addEventListener === 'function') document.addEventListener('click', e => {
  const b = e.target.closest?.('[data-action="allowed-remove"]');
  if (b && !b.disabled) allowedRemove(b.dataset.entry);
});
// What helpers need (ORCH-45, drawn and chosen on ORCH-43): every tool login, connection and key a helper needs here,
// with whether it works, when it runs out and how many tickets it stops. The buttons are Home's (loginAction): Renew
// from the renew step when it is there, else Check again / Try again. Never checked yet or nothing set: no card.
function helperNeedsCard() {
  const D = window.DashHelpers, items = D.needItems(snapshot ? null : state.logins);
  if (!items.length) return null;
  const at = state.logins.checked_at, when = typeof age === 'function' ? age(at) : '';
  const rows = items.map(item => {
    const key = 'settings-need-' + item.name, st = D.needState(item), stops = D.needStopsWord(item.state === 'works' ? 0 : item.stops.length);
    const action = typeof loginAction === 'function' ? loginAction(item, key, item.state === 'works') : null;
    return h('div', {className:'setting-row', 'data-key':key, 'data-state':item.state},
      h('div', {className:'row-label'}, settingsText('span', {}, D.needListName(item)), settingsText('p', {className:'meta'}, D.needKindWord(item))),
      h('div', {className:'row-value'}, h('span', {className:'badge ' + st.tone}, st.word), stops ? settingsText('p', {className:'meta'}, stops) : null,
        typeof loginHow === 'function' ? loginHow(item, key + '-how') : D.needHow(item) ? settingsText('p', {className:'meta', 'data-key':key + '-how'}, D.needHow(item)) : null),
      h('div', {className:'row-action'}, action));
  });
  return h('section', {className:'card', id:'needs', 'data-key':'settings-needs'},
    h('header', {className:'card-h row between'}, h('h3', {}, 'What helpers need'), when ? settingsText('span', {className:'meta', 'data-key':'settings-needs-when'}, 'Checked ' + when) : null),
    rows);
}
// Setup check (ORCH-4729, `orch doctor workspace`): is this workspace ready for its helpers, one row per part that is
// on. To look at only: nothing here holds work, asks or notifies. Not looked at yet: no card.
function setupCheckCard(settings) {
  const d = settings?.setup_check, list = array(d?.rows);
  if (snapshot || !list.length) return null;
  const when = typeof age === 'function' ? age(d.checked_at) : '';
  const rows = list.map(r => h('div', {className:'setting-row', 'data-key':'settings-setup-' + r.id},
    h('div', {className:'row-label'}, settingsText('span', {}, r.label)),
    h('div', {className:'row-value'}, settingsText('p', {}, r.fact), r.next ? settingsText('p', {className:'meta'}, r.next) : null),
    h('div', {className:'row-action'}, r.ok === null ? null : h('span', {className:'badge ' + (r.ok ? 'done' : 'needs')}, r.ok ? 'Ready' : 'To do'))));
  return h('section', {className:'card', id:'setup-check', 'data-key':'settings-setup-check'},
    h('header', {className:'card-h row between'}, h('h3', {}, 'Setup check'), when ? settingsText('span', {className:'meta'}, 'Checked ' + when) : null),
    rows);
}
// Share with team: off by default; on writes one short entry into the team's AGENTS.md (the orch files stay local).
// Never more than (ORCH-16; one name with Tickets > Queue since ORCH-5017): no limit by default; a number makes the
// next helper wait in line until one is finished, a person's own Start too. A row of the Helpers card on Limits
// (pages/settings-limits.js), saved on change like the copies cap (a select, no typed words).
const LIVE_MAX_CHOICES = [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20];
function neverMoreRow(settings) {
  const want = settingsPending.has('live') ? settingsPending.get('live') : settings.live_max;
  const n = LIVE_MAX_CHOICES.includes(want) ? want : null;
  const pick = h('select', {className:'input copies-max', 'aria-label':'Never more than', 'data-key':'settings-live-max', disabled:snapshot},
    h('option', {value:'none'}, 'No limit'), LIVE_MAX_CHOICES.map(v => h('option', {value:String(v)}, String(v))));
  pick.value = n ? String(n) : 'none';
  return h('div', {className:'card-row', 'data-key':'settings-live'},
    h('div', {className:'grow'}, h('h3', {}, 'Never more than', ' ', settingsSaving('live')),
      settingsText('p', {className:'meta'}, n ? 'When ' + n + ' helpers are working, the next one waits in line and starts when one is finished, your own Start too.' : 'A hard stop for your own Start too. Pick a number if this computer gets slow.')),
    pick);
}
// A named section of a tab (W-059, owner 28 Nov): the fields that stay in Settings sit under a heading that says what
// they are, never under a generic "More settings".
function namedSection(key, title, ...cards) {
  const shown = cards.filter(Boolean);
  return shown.length ? h('div', {className:'stack', 'data-key':'settings-section-' + key}, h('h2', {className:'set-sub'}, title), ...shown) : null;
}
function shareCard(settings) {
  const on = settings.share === true;
  return h('div', {className:'stack', 'data-key':'settings-share'},
    h('div', {className:'card'}, h('div', {className:'card-row'},
      h('div', {className:'grow'}, settingsText('h3', {}, 'Tell teammates about orch'),
        settingsText('p', {}, 'Adds a short note to your project’s guide file so your teammates’ helpers know orch is used here.'),
        settingsText('p', {className:'meta'}, 'Example: a colleague’s helper learns how to open your tickets.')),
      h('span', {className:'switch-text', 'aria-hidden':'true'}, on ? 'On' : 'Off'), h('button', {type:'button', className:'switch', role:'switch', 'aria-checked':on, 'aria-label':'Tell teammates about orch', 'data-key':'settings-switch-share', 'data-action':'settings-share', disabled:snapshot || settingsBusy.has('share')})),
      reviewPanel('share', settings)));
}
// The CLI hint stays out of the page: a missing sign-in is said in plain words.
const plainTest = reason => /not logged in|\/login/i.test(String(reason || '')) ? 'The helper is not signed in yet.' : reason;
// Every field the approval covers, in full (name, adapter, command, interactive, prompt).
const pendingText = p => [['Helper', p.name], ['Adapter', p.adapter], ['Command', p.command], ['Live command', p.interactive], ['Prompt', p.prompt]].filter(r => r[1]).map(r => r[0] + ': ' + r[1]).join('\n');
function privateCard(settings) {
  const info = settings.git_private;
  const pending = array(info?.pending);
  const hidden = pending.filter(p => !p.showable).length;
  if (!info || !(info.count > 0 || pending.length)) return null;
  const lines = array(info.lines);
  return h('div', {className:'stack', 'data-key':'settings-private'},
    info.count > 0 ? h('div', {className:'card'}, h('div', {className:'card-row'}, h('div', {className:'grow'},
      settingsText('h3', {}, 'Private files are in your team repo'), settingsText('p', {className:'meta'}, lines[0])),
      snapshot ? null : settingsText('button', {type:'button', className:'btn', 'data-action':'private-move', 'data-key':'settings-private-move', disabled:settingsBusy.has('private')}, 'Move to private'))) : null,
    ...pending.filter(p => p.showable).map(p => h('div', {className:'card', 'data-key':'settings-private-pending-' + p.name}, h('div', {className:'card-row'}, h('div', {className:'grow'},
      settingsText('h3', {}, 'This workspace asks to run a command'), settingsText('pre', {className:'meta mono preserve-lines'}, pendingText(p))),
      snapshot ? null : settingsText('button', {type:'button', className:'btn', 'data-action':'private-allow', 'data-name':p.name, 'data-key':'settings-private-allow-' + p.name, disabled:settingsBusy.has('private')}, 'Allow on this computer')))),
    /* Requests orch cannot show safely cannot be allowed: one card for all of them, not N identical ones. */
    hidden ? h('div', {className:'card', 'data-key':'settings-private-pending-hidden'}, h('div', {className:'card-row'}, h('div', {className:'grow'},
      settingsText('h3', {}, 'This workspace asks to run a command'),
      settingsText('p', {className:'meta'}, hidden + (hidden === 1 ? " request" : " requests") + " orch can't show safely. Not allowed.")))) : null);
}
// Report a problem (diagnostics, D3): the debug log switch (one click) and the saved reports.
function diagCard(settings, titled = true) {
  const on = settings.diag_enabled !== false, reports = settings.diag?.reports || {};
  const off = snapshot || settingsBusy.has('diag');
  const n = Number(reports.count) || 0;
  return h('div', {className:'stack', 'data-key':'settings-diag'}, titled ? h('h2', {className:'set-sub'}, 'Report a problem') : null, h('div', {className:'card'},
    h('div', {className:'card-row'}, h('div', {className:'grow'}, settingsText('h3', {}, 'Problem log'),
      settingsText('p', {}, 'orch notes steps, errors and timings in the background, so a helper can find out what went wrong. It stays on this computer.'),
      settingsText('p', {className:'meta'}, 'On by default. Keeps the last 7 days. Off stops new notes.')),
      h('span', {className:'switch-text', 'aria-hidden':'true'}, on ? 'On' : 'Off'), h('button', {type:'button', className:'switch', role:'switch', 'aria-label':'Problem log', 'aria-checked':on, 'data-key':'settings-switch-diag', 'data-action':'diag-set', disabled:off})),
    h('div', {className:'card-row name-row'}, h('span', {className:'set-label'}, 'Saved reports'),
      h('div', {className:'grow set-ctl'}, h('p', {'data-key':'settings-diag-reports'}, n === 1 ? '1 report' : n + ' reports', reports.last ? h('span', {className:'meta'}, ' · last ' + time(reports.last)) : null),
        // what Delete all does, under the count it deletes (one row, not a loose line below the card's rows)
        settingsText('p', {className:'meta', 'data-key':'settings-diag-delete-help'}, 'Deletes the saved problem reports on this computer. Your tickets and files stay.')),
      snapshot ? null : h('button', {type:'button', className:'btn outline sm', 'data-action':'diag-delete-reports', 'data-key':'settings-diag-delete-reports', disabled:off || !n}, 'Delete all'))));
}
async function diagSwitch() {
  const on = state.settings?.diag_enabled === false;
  const result = await settingsSend('diag.set', {on}, 'diag');
  if (result.ok) window.orch.toast(on ? 'Problem log is on.' : 'Problem log is off.', 'ok');
}
async function diagDelete() {
  const result = await settingsSend('diag.delete_reports', {}, 'diag');
  if (result.ok) window.orch.toast('Reports deleted.', 'ok');
}
function reviewerIdleRow(settings) {
  const line = settings.reviewer_on && typeof switchIdle === 'function' ? switchIdle(settings, settings.passes_run, ['workflow.reviewer'], 'Nothing is accepted by itself', 'settings-reviewer-idle') : null;
  return line ? h('div', {className:'card-row'}, h('div', {className:'grow'}, line)) : null;
}
// Accept small finished work for me (ORCH-77): one switch that saves at once; the Reviewer's work shows on Review.
function reviewerCard(settings) {
  return h('div', {className:'stack', 'data-key':'settings-reviewer'},
    h('div', {className:'card'}, h('div', {className:'card-row'},
      h('div', {className:'grow'}, settingsText('h3', {}, 'Accept small finished work for me'),
        settingsText('p', {className:'meta'}, 'Merged work where all tests passed and no change to looks, words or rules is marked Done for you. You see it on Review and can send any back.')),
      h('span', {className:'switch-text', 'aria-hidden':'true'}, settings.reviewer_on ? 'On' : 'Off'), h('button', {type:'button', className:'switch', role:'switch', 'aria-label':'Accept small finished work for me', 'aria-checked':!!settings.reviewer_on, 'data-key':'settings-switch-reviewer', 'data-action':'reviewer-set', disabled:snapshot || settingsBusy.has('reviewer')})),
      reviewerIdleRow(settings),
      reviewerKindsRow(settings)));
}
// ORCH-645: which kinds of tickets it accepts by itself (the helper sets a ticket's kind). Draft or design is shown
// and never on: drafts, mockups and designs are only accepted by a person.
const REVIEWER_KINDS = [['bug', 'Bug'], ['small_bug', 'Small bug'], ['feature', 'New feature'], ['small_feature', 'Small feature'], ['other', 'Other']];
function reviewerKindsRow(settings) {
  const on = new Set(Array.isArray(settings.reviewer_kinds) ? settings.reviewer_kinds : []);
  const busy = snapshot || settingsBusy.has('reviewer_kinds');
  return h('div', {className:'card-row', 'data-key':'settings-reviewer-kinds'},
    h('div', {className:'grow stack'}, settingsText('p', {}, 'Which kinds of tickets'),
      h('div', {className:'grid-2', role:'group', 'aria-label':'Kinds accepted for me'},
        REVIEWER_KINDS.map(([k, label]) => h('label', {className:'check-label'},
          h('input', {type:'checkbox', value:k, checked:on.has(k) || null, disabled:busy, 'data-action':'reviewer-kind', 'data-kind':k}), label)),
        h('label', {className:'check-label'}, h('input', {type:'checkbox', disabled:true}), 'Draft or design')),
      settingsText('p', {className:'meta'}, 'Drafts, mockups and designs always wait for you.')));
}
// h() writes every value but null as an attribute, so an unticked box gets no checked at all.
// From the saved list, never from the box: the click handler reads the box after the browser may have put it back.
async function reviewerKindToggle(box) {
  const now = new Set(state.settings?.reviewer_kinds || []), k = box.dataset.kind;
  if (now.has(k)) now.delete(k); else now.add(k);
  await settingsSend('reviewer.kinds', {kinds:REVIEWER_KINDS.map(([x]) => x).filter(x => now.has(x))}, 'reviewer_kinds');
}
async function reviewerSwitch() {
  await settingsSend('reviewer.set', {on:state.settings?.reviewer_on !== true}, 'reviewer');
}
// People (ORCH-1161, owner 21 Nov: its own tab, a bit nicer): the workspace's person list. Only here, only at this
// computer (core refuses helpers). Off: the master empty state with Turn on. On: add a person first (the tab's one
// main action), then one row per person: name, what they may do in plain words, the three rights as checkboxes
// (saved on click), Rename and Remove (Remove asks once in the row; the owner has none). Below: what each right
// means, and who was removed (their names stay in the history). A new person starts with Write.
// The words People / Write / Decide / Start work wait for the owner's pick (R4.2, ORCH-1159).
const PEOPLE_RIGHTS = [['write', 'Write', 'Chat, add steps and files.'], ['decide', 'Decide', 'Answer questions and accept drafts.'], ['start', 'Start work', 'Start a helper, which spends your budget, and merge finished work.']];
let peopleRenaming = null, peopleRemoving = null, peopleCutting = null;
function peopleCan(p) {
  if (p.owner) return 'Owner: may do everything and manages the people.';
  const words = {write:'write', decide:'decide', start:'start work'};
  const can = PEOPLE_RIGHTS.map(([id]) => id).filter(id => p.rights.includes(id)).map(id => words[id]);
  if (!can.length) return 'May only read.';
  return 'May ' + (can.length > 1 ? can.slice(0, -1).join(', ') + ' and ' + can[can.length - 1] : can[0]) + '.';
}
const RIGHTS_CARD = () => h('div', {className:'card', 'data-key':'settings-people-rights'}, PEOPLE_RIGHTS.map(([id, label, what]) => h('div', {className:'card-row name-row'}, h('span', {className:'set-label'}, label), settingsText('p', {className:'grow meta'}, what))));
// The plain terminal's typing switch (ORCH-1684): a plain terminal is a shell with the owner's logins and keys, so its
// switch sits in People, the owner's own tab, not on an add-on's page; the server refuses it from anyone else too.
// Shown when an add-on with live sessions is on and the core has the setting.
function terminalTypingCard(settings) {
  const on = settings?.terminal_typing_on;
  if (typeof on !== 'boolean' || !addons().some(a => a.active !== false && a.page?.live_session === true)) return null;
  return h('div', {className:'stack', 'data-key':'settings-terminal-typing'}, h('h2', {className:'set-sub'}, 'Plain terminal'),
    h('div', {className:'card'}, h('div', {className:'card-row name-row', 'data-key':'settings-terminal-typing-row'},
      h('div', {className:'grow'}, settingsText('p', {}, 'Let me type into the plain terminal'), settingsText('p', {className:'meta'}, 'A plain terminal is a shell on this computer. When on, the owner can type commands into it from this dashboard. Only the owner can change this.')),
      h('span', {className:'switch-text', 'aria-hidden':'true'}, on ? 'On' : 'Off'),
      h('button', {type:'button', className:'switch', role:'switch', 'aria-checked':on, 'aria-label':'Let me type into the plain terminal', 'data-action':'terminal-typing', 'data-key':'settings-terminal-typing-switch', disabled:snapshot || settingsBusy.has('terminal-typing')}, on ? 'On' : 'Off'))));
}
function peoplePanel(settings) {
  const list = settings.people_list || {state:'off', people:[]};
  const busy = settingsBusy.has('people');
  const intro = h('p', {className:'meta'}, 'Who works in ' + clean(state.workspace || 'this workspace') + ' and what each one may do. Only you can change this.');
  if (list.state === 'broken') return [intro, h('div', {className:'card'}, h('div', {className:'card-row', 'data-key':'settings-people'},
    h('div', {className:'grow'}, settingsText('h3', {}, 'The people list can’t be read'), settingsText('p', {className:'meta'}, 'Nobody but you can do anything until it is set up again. Move the file .orch/local/people.json away, then turn People on here.'))))];
  if (list.state !== 'on') return [intro, h('div', {className:'empty', 'data-key':'settings-people'},
    h('span', {className:'empty-mark', 'aria-hidden':'true'}, '+'), h('h3', {}, 'Only you work here'),
    h('p', {}, 'Turn on People to add the people who work with you and choose what each one may do. You stay the owner.'),
    snapshot ? null : h('button', {type:'button', className:'btn outline sm', 'data-action':'people-on', 'data-key':'settings-people-on', disabled:busy}, 'Turn on'))];
  const active = array(list.people).filter(p => !p.removed), removed = array(list.people).filter(p => p.removed);
  const row = p => {
    const key = 'settings-people-row-' + p.id;
    if (peopleRenaming === p.id) return h('div', {className:'card-row', 'data-key':key},
      h('input', {type:'text', className:'input grow', maxLength:40, value:p.name, 'aria-label':'New name for ' + p.name, 'data-key':'settings-people-rename-name', 'data-people-enter':'people-rename-save', 'data-id':p.id, disabled:busy}),
      h('button', {type:'button', className:'btn primary sm', 'data-action':'people-rename-save', 'data-id':p.id, 'data-key':'settings-people-rename-save', disabled:busy}, 'Save'),
      h('button', {type:'button', className:'btn ghost sm', 'data-action':'people-rename-cancel', 'data-key':'settings-people-rename-cancel'}, 'Cancel'));
    if (peopleRemoving === p.id) return h('div', {className:'card-row', 'data-key':key, role:'alert'},
      h('div', {className:'grow'}, settingsText('h3', {}, 'Remove ' + p.name + '?'), settingsText('p', {className:'meta'}, 'They can’t write, decide or start work here any more. What they did stays in the history with their name.')),
      h('button', {type:'button', className:'btn danger sm', 'data-action':'people-remove-yes', 'data-id':p.id, 'data-key':'settings-people-remove-yes', disabled:busy}, 'Remove'),
      h('button', {type:'button', className:'btn ghost sm', 'data-action':'people-remove-cancel', 'data-key':'settings-people-remove-cancel'}, 'Cancel'));
    const rights = h('div', {className:'row', role:'group', 'aria-label':'Rights of ' + p.name}, PEOPLE_RIGHTS.map(([id, label]) =>
      h('label', {className:'check-label'}, h('input', {type:'checkbox', 'data-people-right':id, 'data-id':p.id, 'data-key':'settings-people-' + p.id + '-' + id, ...(p.owner || p.rights.includes(id) ? {checked:''} : {}), disabled:snapshot || busy || p.owner}), label)));
    // the actions sit under the rights, so the rights keep the whole width at phone size
    const actions = snapshot ? null : h('div', {className:'row'},
      h('button', {type:'button', className:'btn ghost sm', 'data-action':'people-rename', 'data-id':p.id, 'data-key':'settings-people-rename-' + p.id, 'aria-label':'Rename ' + p.name, disabled:busy}, 'Rename'),
      p.owner ? null : h('button', {type:'button', className:'btn ghost sm', 'data-action':'people-remove', 'data-id':p.id, 'data-key':'settings-people-remove-' + p.id, 'aria-label':'Remove ' + p.name, disabled:busy}, 'Remove'));
    return h('div', {className:'card-row', 'data-key':key},
      h('span', {className:'avatar', 'aria-hidden':'true'}, (String(p.name).trim()[0] || '?').toUpperCase()),
      h('div', {className:'grow'}, h('div', {}, h('h3', {}, String(p.name), p.owner ? ' ' : null, p.owner ? h('span', {className:'badge'}, 'Owner') : null), settingsText('p', {className:'meta'}, peopleCan(p))), rights, actions));
  };
  const add = snapshot ? null : h('div', {className:'card'}, h('div', {className:'card-row', 'data-key':'settings-people-add'},
    h('input', {type:'text', className:'input grow', maxLength:40, placeholder:'Name', 'aria-label':'Name of the new person', autocomplete:'off', 'data-key':'settings-people-name', 'data-people-enter':'people-add', disabled:busy}),
    h('button', {type:'button', className:'btn primary sm', 'data-action':'people-add', 'data-key':'settings-people-add-btn', disabled:busy}, 'Add person')));
  const count = active.length === 1 ? '1 person' : active.length + ' people';
  return [intro,
    h('div', {className:'stack', 'data-key':'settings-people'},
      h('h2', {className:'set-sub'}, 'Add a person'), h('p', {className:'meta'}, 'A new person starts with Write. Tick more below.'), add,
      h('h2', {className:'set-sub'}, 'What the rights mean'), RIGHTS_CARD(),
      h('h2', {className:'set-sub'}, count), h('div', {className:'card', 'data-key':'settings-people-list'}, active.map(row))),
    peoplePhones(list, active, busy),
    peopleRefusals(list),
    removed.length ? h('div', {className:'stack', 'data-key':'settings-people-removed'}, h('h2', {className:'set-sub'}, 'Removed'),
      h('div', {className:'card'}, h('div', {className:'card-row'}, settingsText('p', {className:'grow'}, removed.map(p => p.name).join(', ')), settingsText('p', {className:'meta'}, 'Their names stay in the history.')))) : null];
}
function peopleRefusals(list) {
  const rows = array(list.refused).slice().reverse();
  if (!rows.length) return null;
  return h('div', {className:'stack', 'data-key':'settings-people-refused'},
    h('h2', {className:'set-sub'}, 'Messages not accepted'),
    h('p', {className:'meta'}, 'Check whose device it is and what that person may do, then ask them to try again.'),
    h('div', {className:'card'}, rows.map((r, i) => h('div', {className:'card-row', 'data-key':'people-refused-' + i},
      h('div', {className:'grow'}, h('h3', {}, array(list.phones).find(p => p.id === r.device)?.name || 'Unlisted device'),
        settingsText('p', {className:'meta'}, String(r.why || 'This message was not accepted.')),
        settingsText('p', {className:'meta'}, window.UI.stamp(r.at)))))));
}
// Phones and browsers (step 4, ORCH-1197): every device paired on the relay, and whose it is. A device does nothing
// until it is tied to a person; Cut stops one lost device at once (the relay admin page still lists it until it is
// removed there). A browser signs in on the relay's own page and is tied, cut and checked exactly like a phone.
function peoplePhones(list, active, busy) {
  const phones = array(list.phones);
  if (!phones.length) return null;
  const nameOf = id => (array(list.people).find(p => p.id === id) || {}).name;
  const row = ph => {
    const key = 'settings-people-phone-' + ph.id, owner = nameOf(ph.person), kind = ph.kind === 'browser' ? 'browser' : 'phone';
    if (peopleCutting === ph.id) return h('div', {className:'card-row', 'data-key':key, role:'alert'},
      h('div', {className:'grow'}, settingsText('h3', {}, 'Cut off ' + ph.name + '?'), settingsText('p', {className:'meta'}, 'It can’t write, decide or start work here any more. What it already shows can’t be taken back. Also remove it on the relay admin page.')),
      h('button', {type:'button', className:'btn danger sm', 'data-action':'people-cut-yes', 'data-phone':ph.id, 'data-key':'settings-people-cut-yes', disabled:busy}, 'Cut off'),
      h('button', {type:'button', className:'btn ghost sm', 'data-action':'people-cut-cancel', 'data-key':'settings-people-cut-cancel'}, 'Cancel'));
    const status = ph.cut ? 'Cut off. Also remove it on the relay admin page.'
      : !ph.paired ? 'Not paired with this workspace any more.'
      : ph.relay ? ph.relay.name + '’s ' + kind + '. The relay manages it.'
      : owner ? owner + '’s ' + kind + '.' : 'Not tied to anyone yet, so it can’t do anything here.';
    const pick = snapshot || ph.relay ? null : h('select', {'aria-label':'Whose ' + kind + ' is ' + ph.name, 'data-people-phone':ph.id, 'data-key':key + '-who', disabled:busy || !ph.paired},
      h('option', {value:'', ...(owner && !ph.cut ? {} : {selected:''})}, 'Whose?'),
      active.map(p => h('option', {value:p.id, ...(p.id === ph.person && !ph.cut ? {selected:''} : {})}, String(p.name))));
    const fresh = !ph.person && !ph.relay && ph.paired;
    return h('div', {className:'card-row', 'data-key':key},
      h('div', {className:'grow'}, h('h3', {}, String(ph.name), fresh ? ' ' : null, fresh ? h('span', {className:'badge'}, 'New') : null), settingsText('p', {className:'meta'}, status)),
      pick,
      snapshot || !(ph.person || ph.relay) || ph.cut ? null : h('button', {type:'button', className:'btn ghost sm', 'data-action':'people-cut', 'data-phone':ph.id, 'data-key':key + '-cut', 'aria-label':'Cut off ' + ph.name, disabled:busy}, 'Cut off'));
  };
  return h('div', {className:'stack', 'data-key':'settings-people-phones'}, h('h2', {className:'set-sub'}, 'Phones and browsers'),
    h('p', {className:'meta'}, phones.every(ph => ph.relay)
      ? 'Phones and browsers are managed on the relay admin page: who they belong to and what that person may do.'
      : 'Phones and browsers are connected on the relay admin page. Choose whose each one is: only then can it write, decide or start work, as that person may.'),
    h('div', {className:'card'}, phones.map(row)));
}
async function peopleTie(select) {
  const list = state.settings?.people_list || {};
  if (snapshot || !select.value) return;
  const r = await settingsSend('people.tie', {phone:select.dataset.peoplePhone, id:select.value, revision:list.revision}, 'people');
  const ph = array(list.phones).find(x => x.id === select.dataset.peoplePhone) || {};
  if (r.ok) window.orch.toast('Saved. That ' + (ph.kind === 'browser' ? 'browser' : 'phone') + ' now acts as ' + (array(list.people).find(p => p.id === select.value) || {}).name + '.', 'ok');
}
async function peopleAction(action, control) {
  const list = state.settings?.people_list || {}, revision = list.revision;
  const person = array(list.people).find(p => p.id === control?.dataset.id);
  const value = key => (document.querySelector('[data-key="' + key + '"]')?.value || '').trim();
  if (action === 'people-on') {
    const me = state.people?.me;
    const r = await settingsSend('people.on', me ? {name:me} : {}, 'people');
    if (r.ok) window.orch.toast('People is on. You are the owner.', 'ok');
  } else if (action === 'people-add') {
    const name = value('settings-people-name');
    if (!name) { document.querySelector('[data-key="settings-people-name"]')?.focus(); return; }
    const r = await settingsSend('people.add', {name, rights:['write'], revision}, 'people');
    if (r.ok) {
      window.orch.toast('Added ' + name + '.', 'ok');
      const field = document.querySelector('[data-key="settings-people-name"]');
      if (field) { field.value = ''; field.focus(); }
    }
  } else if (action === 'people-rename' && person) { peopleRenaming = person.id; peopleRemoving = null; render(); document.querySelector('[data-key="settings-people-rename-name"]')?.select();
  } else if (action === 'people-rename-cancel') { peopleRenaming = null; render();
  } else if (action === 'people-rename-save' && person) {
    const name = value('settings-people-rename-name');
    if (!name || name === person.name) { peopleRenaming = null; render(); return; }
    const r = await settingsSend('people.rename', {id:person.id, name, revision}, 'people');
    if (r.ok) { peopleRenaming = null; render(); }
  } else if (action === 'people-remove' && person) { peopleRemoving = person.id; peopleRenaming = null; render(); document.querySelector('[data-key="settings-people-remove-cancel"]')?.focus();
  } else if (action === 'people-cut') { peopleCutting = control.dataset.phone; render(); document.querySelector('[data-key="settings-people-cut-cancel"]')?.focus();
  } else if (action === 'people-cut-cancel') { peopleCutting = null; render();
  } else if (action === 'people-cut-yes') {
    const r = await settingsSend('people.cut', {phone:control.dataset.phone, revision}, 'people');
    if (r.ok) { peopleCutting = null; window.orch.toast('Cut off. Also remove it on the relay admin page.', 'ok'); render(); }
  } else if (action === 'people-remove-cancel') { peopleRemoving = null; render();
  } else if (action === 'people-remove-yes' && person) {
    const r = await settingsSend('people.remove', {id:person.id, revision}, 'people');
    if (r.ok) { peopleRemoving = null; window.orch.toast('Removed ' + person.name + '.', 'ok'); render(); }
  }
}
async function peopleRight(box) {
  const list = state.settings?.people_list || {};
  const person = array(list.people).find(p => p.id === box.dataset.id);
  if (!person || person.owner || snapshot) return;
  const rights = PEOPLE_RIGHTS.map(([id]) => id).filter(id => id === box.dataset.peopleRight ? box.checked : person.rights.includes(id));
  await settingsSend('people.rights', {id:person.id, rights, revision:list.revision}, 'people');
}
const RELEASE_MERGE_WORDS = 'A release where all tests passed goes live by itself with your GitHub login. You get the short highlights afterwards. Off: you decide on the card.';
function releaseMergeButton(settings, key = 'settings-switch-release-merge') {
  return h('button', {type:'button', className:'switch', role:'switch', 'aria-label':'Put new versions live without my click', 'aria-checked':!!settings?.release_merge_on, 'data-key':key, 'data-action':'release-merge-set', disabled:snapshot || settingsBusy.has('release_merge')});
}
// The same switch as a row of the pull-requests add-on's own settings page (#1228), same words, same release_merge.set.
function releaseMergeRow(item, settings) {
  return item('Put new versions live without my click', RELEASE_MERGE_WORDS,
    fragment(h('span', {className:'switch-text', 'aria-hidden':'true'}, settings.release_merge_on ? 'On' : 'Off'), releaseMergeButton(settings, 'addon-detail-release-merge')), 'addon-detail-release-merge-row');
}
// Merge queue (ORCH-5019): the two settings of the queue a person changes in the day's work, on the pull-requests
// add-on's own Settings page. Each control runs the add-on's own command (`orch pull-requests queue set`) through
// addon.act as the signed-in person; a helper is refused there. Where it merges into is shown, not changed here.
const QUEUE_CHECKS = [['github', 'On GitHub'], ['shadow', 'Both, GitHub decides'], ['local', 'On this computer']];
function mergeQueueSection(queue) {
  if (!queue) return null;
  const busy = snapshot || settingsBusy.has('queue');
  const row = (title, line, control, key) => h('div', {className:'card-row set-item', 'data-key':key}, h('div', {className:'grow'}, settingsText('h3', {}, title), settingsText('p', {className:'meta'}, line)), control);
  const size = h('select', {className:'input copies-max', 'aria-label':'Pull requests in one group', 'data-queue-size':'', 'data-key':'queue-size', disabled:busy},
    Array.from({length:20}, (_, i) => h('option', {value:String(i + 1)}, String(i + 1))));
  size.value = String(queue.max_group);
  const check = h('div', {className:'segmented', role:'group', 'aria-label':'Check each group', 'data-key':'queue-check'}, QUEUE_CHECKS.map(([value, words]) =>
    h('button', {type:'button', className:'btn sm', 'aria-pressed':String(queue.group_check === value), 'data-action':'queue-check', 'data-value':value, 'data-key':'queue-check-' + value, disabled:busy}, words)));
  return namedSection('merge-queue', 'Merge queue', h('div', {className:'card', 'data-key':'settings-card-merge-queue'},
    row('Pull requests in one group', 'More in one group is faster; fewer is easier to tell which one broke it.', size, 'queue-size-row'),
    row('Check each group', 'On GitHub is the usual way. On this computer saves GitHub minutes and needs this computer to stay on.', check, 'queue-check-row'),
    row('Merges into', 'main and master are never merged by the queue.', h('span', {className:'row'}, array(queue.bases).map(b => h('span', {className:'chip outline'}, b))), 'queue-bases-row')));
}
async function mergeQueueSet(verb, target) {
  if (snapshot || settingsBusy.has('queue')) return;
  const result = await settingsSend('addon.act', {addon:'pull-requests', verb, target}, 'queue');
  if (result?.ok) window.orch.toast('Saved.', 'ok');
}
async function mergeQueueSize(select) {
  const n = Number(select.value), now = state.settings?.merge_queue_choices?.max_group;
  if (!Number.isInteger(n) || n < 1 || n > 20 || n === now) { render(); return; }  // snaps back to the saved value
  await mergeQueueSet('group-size', String(n));
}
async function mergeQueueCheck(control) {
  const value = control.dataset.value;
  if (!QUEUE_CHECKS.some(c => c[0] === value) || value === state.settings?.merge_queue_choices?.group_check) return;
  await mergeQueueSet('group-check', value);
}
// Prepare new tickets when I save (ORCH-741, draft ORCH-730 section 4; on Limits beside its daily cap and with the
// name Tickets > Queue uses since ORCH-5017): on by default; off = Save without starting keeps the ticket as written
// until Start. Only a person turns it on (it starts helpers).
function prepareRow(settings) {
  const on = settings.prepare_on_save !== false;
  return h('div', {className:'card-row', 'data-key':'settings-prepare'},
    h('div', {className:'grow'}, settingsText('h3', {}, 'Prepare new tickets when I save'),
      settingsText('p', {className:'meta'}, 'When you save a ticket without starting it, a helper writes the title, description, done-when, estimate and first steps. It does no work until you press Start.' + (settings.prepare_cost ? ' Each one costs ' + settings.prepare_cost + '.' : ''))),
    h('span', {className:'switch-text', 'aria-hidden':'true'}, on ? 'On' : 'Off'), h('button', {type:'button', className:'switch', role:'switch', 'aria-label':'Prepare new tickets when I save', 'aria-checked':on, 'data-key':'settings-switch-prepare', 'data-action':'prepare-set', disabled:snapshot || settingsBusy.has('prepare')}));
}
async function prepareSwitch() {
  await settingsSend('prepare.set', {on:state.settings?.prepare_on_save === false}, 'prepare');
}
async function releaseMergeSwitch() {
  await settingsSend('release_merge.set', {on:state.settings?.release_merge_on !== true}, 'release_merge');
}
// Separate copies (draft 1f, owner pass 11 Nov): one plain row with a switch; when, how many, what is on this
// computer, how a copy is prepared and what it needs sit behind Details.
const COPY_CHOICES = [['together', 'When helpers work at the same time'], ['always', 'Every time, even for one helper']];
// Text fields on this page: Edit, then the field with Save / Cancel (like Description); switches save at once.
let copySetupEditing = false;
// Review step (owner rule): a change here is one plain click after a shown review: what will happen and what it
// touches, then [Verb] [Cancel]; never a typed word. It opens in place, in the same look as the command review of
// "+ Add your own helper" (.cmd-preview with its .acts row). Only its first button makes the change.
let settingsReview = null, settingsReviewFrom = null;
const SETTINGS_REVIEW_BUSY = {share:'share', 'copies-switch':'copies', 'copies-clean':'copies-clean'};
const copiesModeOf = settings => ['off', 'together', 'always'].includes(settings.copies) ? settings.copies : 'together';
function settingsReviewText(id, settings) {
  if (id === 'share') return settings.share === true
    ? {verb:'Stop sharing', what:'Your team will no longer see that this workspace uses orch.', affects:'The short orch entry is taken out of AGENTS.md. Nothing else in your files changes.'}
    : {verb:'Share', what:'Your team will see that this workspace uses orch.', affects:'A short orch entry is added to AGENTS.md in your team’s files. Everything else from orch stays on this computer.'};
  if (id === 'workflow') return settings.agents_may_finish
    ? {verb:'Turn off', what:'Helpers will ask you to review finished work, and you decide when it is Done.', affects:'Only new finished work. Tickets that are already Done stay Done.'}
    : {verb:'Turn on', what:'Helpers will mark their finished work Done themselves.', affects:'You will not be asked to look at it first. Tickets already waiting for your check stay there.'};
  if (id === 'copies-switch') return copiesModeOf(settings) !== 'off'
    ? {verb:'Turn off', what:'Helpers will all work in your own folder, also when they work at the same time.', affects:'Copies that already exist stay until their ticket is done. Your own files are not touched.'}
    : {verb:'Turn on', what:'When helpers work at the same time, each one gets its own copy of your files.', affects:'At most ' + (settings.copies_max || 3) + ' copies at the same time. They take space on this computer and are removed when their ticket is done. Your own files are not touched.'};
  const n = settings.copies_disk?.copies;
  return {verb:'Clean up', what:'Copies of your files that no helper needs any more will be removed now.',
    affects:(n === 0 ? 'There are no copies right now, so nothing will be removed.'
      : typeof n === 'number' ? 'Up to ' + n + (n === 1 ? ' copy' : ' copies') + ' will be removed, only the ones no ticket needs any more. Saved changes stay in the saved earlier versions.'
      : 'Only copies no ticket needs any more are removed. Saved changes stay in the saved earlier versions.') + ' Your own files are not touched.'};
}
function reviewPanel(id, settings) {
  if (settingsReview !== id || snapshot) return null;
  const r = settingsReviewText(id, settings);
  return h('div', {className:'cmd-preview settings-review', role:'group', tabindex:'-1', 'aria-labelledby':'settings-review-what', 'aria-describedby':'settings-review-affects', 'data-key':'settings-review-' + id},
    settingsText('p', {id:'settings-review-what', className:'settings-review-what'}, r.what),
    settingsText('p', {id:'settings-review-affects', className:'meta'}, r.affects),
    h('div', {className:'acts'},
      settingsText('button', {type:'button', className:'btn sm primary', 'data-key':'settings-review-ok', 'data-action':'settings-review-ok', disabled:settingsBusy.has(SETTINGS_REVIEW_BUSY[id])}, r.verb),
      settingsText('button', {type:'button', className:'btn sm ghost', 'data-key':'settings-review-cancel', 'data-action':'settings-review-cancel'}, 'Cancel')));
}
function copiesDiskText(d) {
  if (!d || typeof d.copies !== 'number') return 'Counting…';
  const n = d.copies, b = Number(d.bytes) || 0;
  const size = b >= 1e9 ? (b / 1e9).toFixed(1) + ' GB' : b >= 1e6 ? Math.round(b / 1e6) + ' MB' : b > 0 ? 'under 1 MB' : '0 MB';
  const gone = array(d.orphaned).reduce((sum, o) => sum + (Number(o.copies) || 0), 0);
  return (n ? n + (n === 1 ? ' copy' : ' copies') + ' · ' + (d.partial ? 'more than ' : '') + size + ' · removed by themselves when a ticket is done' : 'None right now · a copy is removed by itself when its ticket is done')
    + (gone ? ' · ' + gone + (gone === 1 ? ' copy' : ' copies') + ' from a moved or deleted project' : '')
    + (d.changed ? ' · ' + d.changed + (d.changed === 1 ? ' removed copy' : ' removed copies') + ' changed after being saved, kept for you to look at' : '')
    + array(d.stuck).map(() => ' · a copy could not be cleaned up').join('');
}
const SETTINGS_NO_COPIES = 'Not here: this folder has no saved earlier versions, so each helper works in the folder itself.';
function copiesCard(settings) {
  const mode = copiesModeOf(settings), on = mode !== 'off', busy = settingsBusy.has('copies');
  const disk = settings.copies_disk, off = snapshot || busy, noCopies = settings.copies_possible === false;
  const cap = h('select', {className:'input copies-max', 'aria-label':'Most copies at the same time', 'data-key':'settings-copies-max', disabled:off},
    [...new Set([1, 2, 3, 4, 5, 6, 8, 10, 20, settings.copies_max || 3])].sort((a, b) => a - b).map(n => h('option', {value:String(n)}, String(n))));
  cap.value = String(settings.copies_max || 3);
  const setup = copySetupEditing && !snapshot
    ? h('div', {className:'copies-setup-edit'}, h('input', {type:'text', className:'input copies-setup', maxLength:500, value:settings.copy_setup || '', placeholder:'For example: install the packages', 'aria-label':'Get each working copy ready with', 'data-key':'settings-copy-setup', disabled:busy}),
      h('div', {className:'row'}, h('button', {type:'button', className:'btn sm primary', 'data-key':'settings-copy-setup-save', 'data-action':'copies-setup', disabled:busy}, 'Save'),
        h('button', {type:'button', className:'btn sm ghost', 'data-key':'settings-copy-setup-cancel', 'data-action':'copies-setup-cancel'}, 'Cancel')))
    : h('div', {className:'row copies-setup-view'}, settingsText('p', {className:settings.copy_setup ? 'grow mono' : 'grow meta'}, settings.copy_setup || 'Nothing'),
      snapshot ? null : h('button', {type:'button', className:'btn sm', 'data-key':'settings-copy-setup-edit', 'data-action':'copies-setup-edit'}, 'Edit'));
  const row = (title, hint, ...rest) => h('div', {className:'copies-sub'}, settingsText('h3', {}, title), hint ? settingsText('p', {className:'meta'}, hint) : null, ...rest);
  const diskRow = () => h('div', {className:'copies-sub', 'data-key':'settings-copies-disk'}, settingsText('h3', {}, 'Copies on this computer'), settingsText('p', {className:'meta'}, copiesDiskText(disk)),
    h('div', {className:'row'},
      array(disk?.stuck).length ? h('button', {type:'button', className:'btn sm ghost', 'data-key':'settings-copies-retry', 'data-action':'copies-retry', disabled:off || settingsBusy.has('copies-clean')}, 'Try again') : null,
      array(disk?.orphaned).length ? h('button', {type:'button', className:'btn sm ghost', 'data-key':'settings-copies-orphaned', 'data-action':'copies-orphaned', disabled:off || settingsBusy.has('copies-clean')}, 'Remove the moved ones') : null,
      h('button', {type:'button', className:'btn sm outline', 'data-key':'settings-copies-clean', 'data-action':'copies-clean', disabled:off || settingsBusy.has('copies-clean')}, 'Clean up now')),
    reviewPanel('copies-clean', settings));
  // ORCH-3405 (R1.3), ORCH-4899 (the owner's pick A): a folder with no saved earlier versions gets no copies, so the
  // page is one sentence with no switch or choice. Copies left on this computer can still be cleaned up.
  if (noCopies) {
    const left = disk && (disk.copies > 0 || disk.changed > 0 || array(disk.stuck).length || array(disk.orphaned).length);
    return h('div', {className:'stack', 'data-key':'settings-copies'},
      settingsText('p', {'data-key':'settings-copies-none'}, SETTINGS_NO_COPIES),
      left ? h('div', {className:'card'}, h('div', {className:'copies-details'}, h('div', {className:'stack copies-more'}, diskRow()))) : null);
  }
  return h('div', {className:'stack', 'data-key':'settings-copies'},
    h('div', {className:'card'},
      h('div', {className:'card-row'}, h('div', {className:'grow'}, settingsText('h3', {}, 'Several helpers at once'),
        settingsText('p', {}, 'Each helper works in its own copy of your folder, so two helpers never change the same file.'),
        settingsText('p', {className:'meta'}, 'Example: one helper writes the newsletter while another fixes the website.')),
        h('span', {className:'switch-text', 'aria-hidden':'true'}, on ? 'On' : 'Off'), h('button', {type:'button', className:'switch', role:'switch', 'aria-checked':on, 'aria-label':'Several helpers at once', 'data-key':'settings-switch-copies', 'data-action':'copies-switch', 'data-mode':on ? 'off' : 'together', disabled:off})),
      reviewPanel('copies-switch', settings),
      !on ? null : h('div', {className:'copies-details', 'data-key':'settings-copies-details'},
        h('div', {className:'stack copies-more'},
          row('When', '', h('div', {className:'row copies-choices', role:'radiogroup', 'aria-label':'When each helper gets its own copy'}, COPY_CHOICES.map(([id, label]) =>
            h('button', {type:'button', className:'btn sm ' + (mode === id ? 'primary' : 'ghost'), role:'radio', 'aria-checked':mode === id, 'data-key':'settings-copies-' + id, 'data-action':'copies-mode', 'data-mode':id, disabled:off || !on}, label)))),
          row('Most copies at the same time', 'When this many exist, the next helper works in your own folder.', cap),
          diskRow(),
          row('Get each working copy ready with', 'Runs once in each new copy, for example to install what the project needs.', setup),
          settingsText('p', {className:'meta'}, 'Needs saved earlier versions in this folder. When a copy is removed, its saved changes stay in the saved earlier versions.')))));
}
// Sync (draft sync-card.html, Variant A): on the add-on's own Settings page (W-058d, W-059: one place to edit). Every fact and change goes through
// the sync add-on's own verbs on the ONE generic op: `orch sync act status|check|set|now|use-public -- <target>`.
// The address and the choice come only from the person's clicks here; choices that decide for the person are signed.
const SYNC = 'sync';
// Each choice says what it does in one line below it (bug hunt 17 Nov: three bare choices).
const SYNC_WHERE = [['off', 'Off', 'No copy is kept.'],
  ['local', 'On this computer only', 'Saves earlier versions in the workspace folder every 5 minutes. Nothing is sent to another device.'],
  ['remote', 'Another computer or your own storage', 'A copy in a private place you own, such as a GitHub repository. You give its address next.']];
const SYNC_EVERY = [['5', '5 min'], ['15', '15 min'], ['60', '1 hour']];
const SYNC_PUBLIC = 'This backup address is public. Anyone can read your tickets.';
const SYNC_STATUS = {synced:['ok', 'Last backup'], never:['', 'No backup yet'], offline:['', 'No connection. Backup goes on by itself.'], syncing:['live', 'Backing up…'], paused:['you', 'Paused, review below'], problem:['you', 'Not backed up, see below']};
// card = the add-on's last status answer; draft = the person's unsaved choice (the review line shows while it differs)
const syncUi = {card:null, loading:false, failed:false, draft:null, check:null, note:'', busy:false, nowBusy:false, details:false, wasOff:false, timer:null};
const syncSaved = card => ({where:card?.mode === 'remote' ? 'remote' : card?.mode === 'local' ? 'local' : 'off', addr:card?.mode === 'remote' ? card.remote || '' : '', every:String(card?.interval && card.mode === 'remote' ? card.interval : 15)});
// ORCH-6583: a place is chosen and a copy was made there. Added alone is not a backup, so "On" waits for this.
const backupMade = card => !!card && ((card.mode !== 'off' && !!card.last_ok) || (!!card.copy?.on && !!card.copy.last_ok));
const backupPlaced = card => !!card && (card.mode !== 'off' || !!card.copy?.on);
// The word beside an add-on's switch: none for Backup without a copy, its amber chip says it (nothing while it is not read).
function addonOnWord(a) {
  return a.name === SYNC && a.active && !snapshot && !backupMade(syncUi.card) ? null : h('span', {className:'switch-text', 'aria-hidden':'true'}, a.active ? 'On' : 'Off');
}
function backupNoneChip(a) {
  return a.name === SYNC && a.active && !snapshot && syncUi.card && !backupMade(syncUi.card) ? h('span', {className:'chip warning', 'data-key':'backup-none'}, 'Added, no backup yet') : null;
}
// The line under Backup in the add-on lists while there is no copy: what is missing, with the way to it.
function backupNoneLine(a) {
  if (a.name !== SYNC || !a.active || snapshot) return null;
  if (!syncUi.loading && !syncUi.timer) queueMicrotask(syncLoad);
  if (!syncUi.card || backupMade(syncUi.card)) return null;
  const placed = backupPlaced(syncUi.card);
  return h('p', {className:'meta mkt-row-note', 'data-key':'backup-none-line'}, placed ? 'The first copy is not made yet. ' : 'No copy is kept. ',
    h('a', {href:addonSettingsPlace(SYNC), 'data-key':'backup-choose'}, placed ? 'Look at Backup' : 'Choose where to keep one'));
}
const syncNow = () => syncUi.draft || syncSaved(syncUi.card);
const syncSame = (a, b) => a.where === b.where && (a.where !== 'remote' || (a.addr === b.addr && a.every === b.every));
const syncHost = addr => { const text = String(addr || '').trim(); const scp = /^[^@\s/]+@([^:\s/]+):/.exec(text); if (scp) return scp[1]; try { return new URL(text).host || text; } catch (_) { return text; } };
const syncEveryLabel = every => (SYNC_EVERY.find(([v]) => v === String(every)) || SYNC_EVERY[1])[1];
// The shapes sync takes (https, ssh, git@host:path; a plain path or file: only for a test install): anything else is wrong before Save
const syncAddrOk = addr => { const t = String(addr || '').trim(); return !/\s/.test(t) && (/^(https|ssh):\/\/[^/\s:@]+/i.test(t) || /^git@[A-Za-z0-9.-]+:\S+$/.test(t) || /^(\/|file:)/.test(t)); };
const SYNC_BAD_ADDR = 'This is not a valid backup address. Use one that starts with https:// or ssh://, or looks like git@host:name.';
function syncReviewText(s) {
  if (s.where === 'off') return 'Backup will stop. Your tickets stay on this computer as they are.';
  if (s.where === 'local') return 'Backup will keep a copy on this computer only.';
  if (!s.addr.trim()) return 'Enter a backup address first.';
  if (!syncAddrOk(s.addr)) return SYNC_BAD_ADDR;
  return 'Backup will copy tickets to ' + syncHost(s.addr) + ' every ' + syncEveryLabel(s.every) + '.';
}
// One click on the sync add-on's own verb; its answer comes back as state.act_answer.
async function syncAct(verb, target, extra = {}) {
  const result = await act('addon.act', {addon:SYNC, verb, target, ...extra});
  if (verb !== 'status' && verb !== 'check' && typeof addonViews === 'object') delete addonViews[SYNC];  // the Sync page's saved view is old now: it asks again, so Settings and the page agree (ORCH-184)
  const answer = result.ok && result.state?.act_answer?.addon === SYNC ? result.state.act_answer.answer : null;
  return {...result, text:result.text && backupWords(result.text), answer};
}
// The card's status is a read, not a click (ORCH-413): GET with the rights of /api/state, so a page opened without a
// signed-in session shows the setting and sends no click that is refused (no 'Sign in to do this' banner).
async function syncRead() {
  try {
    const res = await fetch('/api/addon-read?addon=' + SYNC + '&verb=status', {cache:'no-store'});
    const answer = res.ok ? await res.json() : null;
    return {ok:res.ok, answer:answer && typeof answer === 'object' && !Array.isArray(answer) ? answer : null};
  } catch (_) { return {ok:false, answer:null}; }
}
// The Sync card lives in Settings › General and on the Sync page itself (#addon/sync): both change settings in place.
// The settings say Sync is installed but off (ORCH-960): the 15 s look stops instead of reading a status that is refused.
const syncTurnedOff = () => array(state.settings?.addons).find(a => a.name === SYNC)?.active === false;
const syncPageOpen = () => { const r = route(); return r.kind === 'settings' || r.kind === 'addons' || (r.kind === 'addon' && r.id === SYNC); };
async function syncLoad() {
  if (syncUi.loading || snapshot) return;
  clearTimeout(syncUi.timer); syncUi.timer = null;
  if (addonChanging()) { syncUi.timer = setTimeout(syncLoad, 3000); return; }  // the server is restarting: look again soon
  if (!syncPageOpen()) return;  // the page was left: it loads again when Settings or the Sync page opens
  if (syncTurnedOff()) return;  // Sync was turned off: no status read (it would be refused); it loads again once it is on
  syncUi.loading = true;
  const clicks = copyUi.clicks;
  try {
    const result = await syncRead();
    if (clicks !== copyUi.clicks && result.answer && syncUi.card?.copy) result.answer.copy = syncUi.card.copy;
    syncUi.failed = !(result.answer && typeof result.answer.shown === 'string');
    if (!syncUi.failed) {
      syncUi.card = result.answer;
      // just turned on here: "On this computer only" is offered, the person saves it in the review line
      if (syncUi.wasOff && result.answer.mode === 'off' && !syncUi.draft) syncUi.draft = {where:'local', addr:'', every:'15'};
      syncUi.wasOff = false;
    }
  } finally {
    syncUi.loading = false;
    // before render: a render never starts a second load; sooner while the encrypted copy is being made
    syncUi.timer = setTimeout(syncLoad, syncUi.card?.copy?.shown === 'copying' ? 3000 : 15000);
    render();
  }
}
const syncStatusText = card => card.shown === 'synced' ? 'Last synced ' + (time(card.last_ok) || '') : (SYNC_STATUS[card.shown] || SYNC_STATUS.never)[1];
// ORCH-6542: to the row on Home that waits for the person. It is under everything else there, Home is drawn a moment
// after the address changes, and its add-on cards come later and push the row down: so this looks for up to 3 seconds and
// follows the row while the keyboard is still on it.
function syncReview(event) {
  event.preventDefault(); location.hash = '#home';
  let found = false, top = null;
  const look = left => {
    const row = document.querySelector('main [data-need-row^="sync:"]');
    if (found && !row?.contains(document.activeElement)) return;  // the person went on to something else
    if (row) {
      const at = row.getBoundingClientRect().top + window.scrollY;
      if (at !== top) { top = at; row.scrollIntoView({block:'center'}); }
      if (!found) { found = true; row.querySelector('button, a')?.focus({preventScroll:true}); }
    }
    if (left) setTimeout(() => look(left - 1), 50);
  };
  setTimeout(() => look(60), 0);
}
function syncStatusLine(card) {
  const shown = syncUi.nowBusy ? 'syncing' : card.shown, [dot] = SYNC_STATUS[shown] || SYNC_STATUS.never;
  const text = backupWords(syncUi.nowBusy ? 'Syncing…' : syncStatusText(card));
  let label = text;
  if (shown === 'paused') {
    label = h('a', {href:'#home', 'data-key':'sync-paused-link'}, text);
    label.addEventListener('click', syncReview);
  }
  const n = array(card.not_synced).length + (card.not_synced_more || 0);
  const skipped = n ? h('button', {type:'button', className:'sync-skipped', 'aria-controls':'sync-details', 'data-key':'sync-skipped'}, n + (n === 1 ? ' file not backed up' : ' files not backed up')) : null;
  skipped?.addEventListener('click', () => { syncUi.details = true; render(); });
  return h('span', {className:'sync-status-line', 'data-key':'sync-status-line'},
    h('span', {className:'sync-status' + (shown === 'paused' || shown === 'problem' ? ' you' : ''), role:'status', 'data-key':'sync-status'}, h('span', {className:'dot ' + dot, 'aria-hidden':'true'}), label), skipped);
}
// "Not synced: tickets/t_x.json: secret" in the words a person reads; other texts stay as the add-on wrote them.
const SYNC_WHY = {secret:'it may contain a password or access key', path:'its name or folder is never backed up', 'cannot-check':'it could not be checked'};
const SYNC_STOP = {secret:'a ticket or file may contain a password or access key', path:'a file name or folder is never backed up', 'cannot-check':'a file could not be checked'};
// The page has one word, Backup; the add-on's own texts and its commands say sync (`orch sync now`). The names of files stay.
function backupWords(text) {
  const say = [['last synced', 'last backup'], ['not synced', 'not backed up'], ['syncing', 'backing up'], ['synced', 'backed up'], ['to sync it', 'to back it up'], ['to sync', 'to back up'], ['syncs', 'backups'], ['sync again', 'back up again'], ['sync', 'backup']];
  return say.reduce((t, [a, b]) => t.replace(new RegExp('(^|[\\s(“"\'])' + a + '(?=$|[\\s,:;)”"\'…]|[.!?](?:\\s|$))', 'gi'), (_, lead, at, all) =>
    lead + (/[A-Z]/.test(all[at + lead.length]) ? capitalise(b) : b)), String(text ?? ''));
}
function syncPlainError(text) {
  const m = /^Not synced: (.+): (secret|path|cannot-check)$/.exec(String(text));
  if (!m) return backupWords(text);
  const file = m[1].split('/').pop();
  return 'Not backed up: ' + file + ' (' + SYNC_WHY[m[2]] + ').';
}
function syncLastError(card) {
  if (!card.last_error) return 'Last error: none';
  const when = time(card.last_try);
  return 'Last error' + (when ? ' ' + when : '') + ': ' + (card.problem ? backupWords(card.problem) + '.' : card.last_error === 'offline' ? 'could not reach the backup address.' : syncPlainError(card.last_error));
}
// Paused: what is wrong in one plain line, and the one button that goes to the place where the person decides.
function syncPausedHelp(card) {
  const m = /^Not synced: .+: (secret|path|cannot-check)$/.exec(String(card.last_error || ''));
  const what = m ? 'Backup stopped: ' + SYNC_STOP[m[1]] + '.' : 'Backup stopped: something needs your decision.';
  const go = h('a', {className:'btn primary sm', href:'#home', 'data-key':'sync-paused-button'}, 'Review it now');
  go.addEventListener('click', syncReview);
  return h('div', {className:'sync-warn sync-paused', 'data-key':'sync-paused-help'}, h('p', {}, what), h('div', {className:'row'}, go));
}
// ---- The Sync page (fb18): where, what and when, the last 5 syncs, one plain error with one button. ----
const syncSize = n => n >= 1e6 ? Math.round(n / 1e6) + ' MB' : n > 0 ? Math.max(1, Math.round(n / 1e3)) + ' KB' : '0 KB';
const syncWhen = value => time(value);
// ORCH-5508: the encrypted copy in the Backup page's words: where it is and its last good time. While it fails the
// line never reads as if all were well; the problem itself is copyPageProblem.
function copyWords(copy) {
  const where = 'Encrypted copy in ' + (copy.place || 'your folder'), when = syncWhen(copy.last_ok);
  if (copy.shown === 'problem') return where + (when ? ': the last good copy is from ' + when + '.' : ': not made yet.');
  return where + ', last time ' + (when || 'not yet') + '.';
}
// The copy's problem on the Backup page itself, with the one button that helps: Try again, or, when the key is
// damaged and trying again never helps, the way to Backup settings where a new copy starts.
function copyPageProblem(card) {
  const copy = card?.copy;
  if (!copy?.on || copy.shown !== 'problem') return null;
  const go = snapshot ? null : copy.key_damaged ? h('a', {className:'btn primary sm', href:addonSettingsPlace(SYNC), 'data-key':'copy-page-settings'}, 'Open Backup settings')
    : copyButton('Try again', 'primary sm', 'copy-page-retry', () => copyClick('copy-now'));
  return h('div', {className:'banner error', role:'alert', 'data-key':'copy-page-problem'},
    h('div', {className:'grow'}, h('strong', {}, 'The encrypted copy was not made.'), h('p', {}, String(copy.problem || 'The copy was not made. Try again.'))), go);
}
function syncInfoLine(card, withLink = true) {
  if (!card) return null;
  const link = withLink && !snapshot ? h('a', {className:'btn ghost sm', href:addonSettingsPlace(SYNC), 'data-key':'sync-settings-link'}, 'Backup settings →') : null;
  // ORCH-5201: the encrypted copy runs on its own, also while the other copy is off
  if (card.mode === 'off' && card.copy?.on) return !withLink ? null : h('p', {className:'status-line', 'data-key':'sync-line'}, h('span', {}, copyWords(card.copy)), link);
  // ORCH-3746 (UX audit 10 Dec): off is the master page-empty card with one button, not a quiet line beside the
  // page's own Settings button.
  // In Backup settings (withLink false) the choice sits right below, so the plain line stays there.
  if (card.mode === 'off' && !withLink) return h('p', {className:'status-line', 'data-key':'sync-line'}, h('span', {}, 'Backup is off: no copy is kept.'));
  if (card.mode === 'off') return h('section', {className:'card page-empty', 'data-key':'sync-off'},
    h('h2', {}, 'Backup is off'),
    h('p', {}, 'No copy of your tickets and their files is kept. Turn it on to keep one on this computer or on your own storage.'),
    !snapshot ? h('div', {className:'page-empty-step'}, h('a', {className:'btn primary', href:addonSettingsPlace(SYNC), 'data-key':'sync-turn-on'}, 'Turn on backup')) : null);
  const place = card.mode === 'remote' && card.remote ? 'your storage at ' + (syncHost(card.remote) || 'the address you gave') : card.mode === 'remote' ? 'this computer (no storage address yet)' : card.copy?.on ? 'this computer' : 'this computer only';
  // in Backup settings (withLink false) the encrypted copy's own card sits right below and says it
  return h('p', {className:'status-line', 'data-key':'sync-line'}, h('span', {}, 'Backed up to ' + place + ', last time ' + (syncWhen(card.last_ok) || 'not yet') + '.' + (withLink && card.copy?.on ? ' ' + copyWords(card.copy) : '')), link);
}
function syncInfo(card) {
  if (!card || card.mode === 'off') return null;
  const c = card.counts || {tickets:0, files:0, bytes:0}, remote = card.mode === 'remote' && card.remote, copy = card.copy?.on ? card.copy : null;
  const box = (key, title, ...body) => h('section', {className:'card', 'data-key':key}, h('header', {className:'card-h'}, h('h3', {}, title)), h('div', {className:'card-row sync-info-body'}, h('div', {className:'stack'}, ...body)));
  const failed = card.shown === 'offline' || (card.last_error && card.shown !== 'paused' && card.shown !== 'syncing');
  const banner = failed ? h('div', {className:'banner error', role:'alert', 'data-key':'sync-error'},
    h('div', {className:'grow'}, h('strong', {}, 'The last copy was not finished.'),
      h('p', {}, card.problem ? backupWords(card.problem) + '.' : card.shown === 'offline' || card.last_error === 'offline' ? 'orch could not reach your storage. Check the address or your internet connection.' : 'orch will try again by itself, or you can try now.')),
    (() => { const b = button('Try again', 'primary sm', syncNowClick); b.dataset.key = 'sync-error-retry'; return b; })()) : null;
  const history = array(card.history).slice(0, 5);
  return h('div', {className:'stack', 'data-key':'sync-info'}, banner,
    h('div', {className:'grid-3'},
      box('sync-where-info', 'Backup destination',
        h('strong', {}, remote ? 'Your storage repository' : card.mode === 'remote' ? 'Choose a storage address in Backup settings' : copy ? 'Workspace folder' : 'Workspace folder only'),
        remote ? h('div', {className:'more-text'}, h('p', {className:'meta'}, card.remote)) : null,
        h('div', {className:'more-text'}, h('p', {className:'meta'}, 'Local history: ' + (card.folder_path || (card.folder ? card.folder + '/.orch' : 'the workspace’s .orch folder')))),
        copy ? h('p', {className:'meta', 'data-key':'sync-copy-info'}, copyWords(copy)) : !remote ? h('p', {className:'meta'}, 'No backup on another device.') : null),
      box('sync-what-info', 'What is backed up', h('strong', {}, 'Tickets and their attached files'),
        h('p', {className:'meta'}, 'Saved locally: ' + c.tickets + (c.tickets === 1 ? ' ticket · ' : ' tickets · ') + c.files + (c.files === 1 ? ' file · ' : ' files · ') + syncSize(c.bytes)),
        h('p', {className:'meta'}, 'Other workspace files, settings, passwords and keys are not included.' + (array(card.not_synced).length ? ' Skipped files are listed below.' : ''))),
      box('sync-when-info', 'When', h('strong', {}, 'Every ' + (card.interval || (card.mode === 'local' ? 5 : 15)) + ' minutes while running'),
        h('p', {className:'meta'}, 'Last copy: ' + (syncWhen(card.last_ok) || 'not yet')),
        h('p', {className:'meta', 'data-key':'sync-service'}, card.shown === 'paused' ? 'Paused. Review what needs you below.' : !card.running ? 'Backup is stopped. Turn it off and on to start it again.' : card.shown === 'offline' ? 'Waiting for a connection. Backup goes on by itself.' : 'Next: ' + (syncWhen(card.next_run) || 'waiting for the first run')))),
    history.length ? h('section', {className:'card', 'data-key':'sync-history'}, h('header', {className:'card-h'}, h('h3', {}, history.length === 1 ? 'Last backup' : 'Last ' + history.length + ' backups')),
      history.map(e => h('div', {className:'card-row', 'data-key':'sync-history-row'}, h('span', {className:'dot ' + (e.ok ? 'ok' : 'bad'), 'aria-hidden':'true'}), h('span', {className:'meta'}, syncWhen(e.at)), h('span', {className:'grow'}, capitalise(backupWords(e.text)))))) : null);
}
// What needs the person on the Backup page (paused, a public address, files left out): said there, with the way to
// the Settings page where it is fixed.
function syncPageNeeds(card) {
  if (!card || card.mode === 'off') return null;
  const notSynced = array(card.not_synced), paused = card.shown === 'paused';
  if (!paused && !card.public && !card.last_error && !notSynced.length) return null;
  return h('section', {className:'card', 'data-key':'sync-page-needs'}, h('header', {className:'card-h'}, h('h3', {}, paused || card.public ? 'Needs you' : 'Left out'), syncStatusLine(card)),
    paused ? h('div', {className:'card-row'}, syncPausedHelp(card)) : null,
    card.public ? h('p', {className:'card-row'}, SYNC_PUBLIC + ' Choose what to do in Backup settings.') : null,
    card.last_error || notSynced.length ? h('div', {className:'sync-details', 'data-key':'sync-details'}, h('ul', {}, card.last_error ? h('li', {'data-key':'sync-last-error'}, syncLastError(card)) : null, notSynced.map((f, i) => h('li', {'data-key':'sync-not-synced-' + i}, 'Not backed up: ' + f.name + (f.why ? ' (' + backupWords(f.why) + ')' : ''))), card.not_synced_more ? h('li', {'data-key':'sync-not-synced-more'}, 'And ' + card.not_synced_more + ' more') : null)) : null);
}
// The add-on is off: what the card knew is dropped, the 15 s status look stops (ORCH-960), and turning it on again
// offers "On this computer only" in the review line (wasOff).
function syncWentOff() {
  syncUi.wasOff = true; syncUi.card = null; syncUi.draft = null; copyUi.choose = null; copyUi.error = '';
  clearTimeout(syncUi.timer); syncUi.timer = null;
}
function syncCard(settings) {
  const addon = array(settings.addons).find(a => a.name === SYNC);
  if (!addon || snapshot) return null;
  // aria-busy until the setting is read: orch shot waits for it instead of picturing the placeholder (ORCH-2021)
  const wrap = (body, busy = false) => h('div', {className:'stack sync-wrap', 'data-key':'settings-sync'}, addon.active ? copyCard() : null, h('div', {className:'card sync-card', id:'sync-card', 'aria-busy':busy ? 'true' : 'false'}, body));
  if (!addon.active) {
    syncWentOff();
    return wrap(h('div', {className:'card-row'}, h('span', {className:'grow sync-lbl'}, 'Keep a copy of my tickets'),
      h('span', {className:'switch-text', 'aria-hidden':'true'}, 'Off'), h('button', {type:'button', className:'switch', role:'switch', 'aria-checked':false, 'aria-label':'Keep a copy of my tickets', 'data-key':'settings-switch-sync-off', 'data-action':'settings-addon', 'data-name':addon.name, disabled:settingsBusy.has('addon-' + addon.name)})));
  }
  const card = syncUi.card;
  if (!syncUi.loading && !syncUi.timer) queueMicrotask(syncLoad);  // then every 15 s while Settings is open
  const cur = syncNow(), saved = syncSaved(card), changed = !!card && !syncSame(cur, saved), off = !card || syncUi.busy;
  const paused = card?.shown === 'paused', blocked = paused || !!card?.public;
  // ORCH-5101: another place is offered only when Backup can save it here; one already in use stays shown
  const places = SYNC_WHERE.filter(([value]) => value !== 'remote' || card?.remote_allowed !== false || saved.where === 'remote');
  const radios = places.map(([value, label, says]) => {
    const radio = h('input', {type:'radio', name:'sync-where', value, 'data-sync-where':value, 'data-key':'sync-where-' + value, disabled:off});
    radio.checked = !!card && cur.where === value;  // no choice is shown before the real status is read (ORCH-287)
    radio.addEventListener('change', () => { syncUi.draft = {...syncNow(), where:value}; render(); });
    return h('label', {className:'card-row radio-row', 'data-key':'sync-where-row-' + value}, radio,
      h('span', {className:'radio-text'}, h('span', {}, label), h('span', {className:'meta', 'data-key':'sync-where-says-' + value}, value === 'off' && card?.copy?.on ? 'Only the encrypted copy is kept.' : says)));  // ORCH-6781
  });
  const addr = h('input', {type:'text', className:'input mono', id:'sync-addr', 'data-key':'sync-addr', 'data-settings-field':'sync-addr', value:cur.addr, placeholder:'https://github.com/your-name/orch-copy', spellcheck:'false', autocomplete:'off', disabled:off});
  addr.addEventListener('input', () => { syncUi.draft = {...syncNow(), addr:addr.value}; syncUi.check = null; render(); });
  const check = button('Check connection', '', async () => {
    const target = (syncNow().addr || '').trim();
    if (!target) { syncUi.check = {state:'bad'}; render(); return; }
    syncUi.check = {state:'checking'}; render();
    const result = await syncAct('check', target);
    syncUi.check = {state:result.answer?.ok === true ? 'ok' : 'bad'};
    render();
  });
  check.dataset.key = 'sync-check';
  const res = syncUi.check ? h('span', {className:'check-res' + (syncUi.check.state === 'ok' ? ' ok' : syncUi.check.state === 'bad' ? ' bad' : ''), role:'status', 'data-key':'sync-check-res'},
    syncUi.check.state === 'checking' ? null : iconEl(syncUi.check.state === 'ok' ? 'check' : 'x'),
    syncUi.check.state === 'checking' ? 'Checking…' : syncUi.check.state === 'ok' ? 'Connection works' : 'Can’t reach this address') : null;
  const chips = SYNC_EVERY.map(([value, label]) => {
    const chip = h('button', {type:'button', className:'sync-chip', 'aria-pressed':cur.every === value, 'data-key':'sync-every-' + value, disabled:off}, label);
    chip.addEventListener('click', () => { syncUi.draft = {...syncNow(), every:value}; render(); });
    return chip;
  });
  const now = h('button', {type:'button', className:'btn ' + (blocked ? 'ghost' : 'primary'), 'data-key':'sync-now', disabled:off || syncUi.nowBusy || saved.where === 'off'}, iconEl('refresh'), 'Back up now');
  now.addEventListener('click', syncNowClick);
  const remoteBox = cur.where === 'remote' ? h('div', {className:'sync-sub', 'data-key':'sync-remote'},
    h('div', {className:'sync-field'}, h('label', {className:'meta', for:'sync-addr'}, 'Backup address'), h('div', {className:'sync-field-line'}, addr, check), res,
      h('span', {className:'meta', 'data-key':'sync-addr-example'}, 'For example: github.com/your-name/orch-copy, a private repository you own.')),
    h('div', {className:'sync-every'}, h('span', {className:'meta', id:'sync-every-lbl'}, 'Back up every'), h('div', {className:'sync-chips', role:'group', 'aria-labelledby':'sync-every-lbl'}, chips)),
    h('div', {className:'sync-act'}, now, syncUi.note ? h('span', {className:'sync-note', role:'status', 'data-key':'sync-note'}, syncUi.note) : null)) : null;
  const review = changed ? h('div', {className:'sync-review', role:'group', 'aria-label':'Review before saving', 'data-key':'sync-review'},
    h('p', {'data-key':'sync-review-text'}, syncReviewText(cur)),
    h('div', {className:'row'}, button('Undo', 'quiet', () => { syncUi.draft = null; syncUi.check = null; render(); }), (() => {
      const save = button('Save', 'primary', syncSave);
      save.dataset.key = 'sync-review-save';
      save.disabled = syncUi.busy || (cur.where === 'remote' && (!cur.addr.trim() || !syncAddrOk(cur.addr)));
      return save;
    })())) : null;
  const warn = card?.public ? h('div', {className:'sync-warn', role:'alert', 'data-key':'sync-public'}, h('p', {}, SYNC_PUBLIC),
    h('div', {className:'row'}, button('Use public location', '', () => signedAct({addon:SYNC, verb:'use-public', target:'pending'}, 'Using the public location.', syncLoad)),
    button('Keep on this computer', '', async () => {
      syncUi.busy = true; render();
      const r = await syncAct('set', 'local');
      syncUi.busy = false; syncUi.draft = null;
      window.orch.toast(r.ok ? 'Your tickets stay on this computer only.' : r.text, r.ok ? 'ok' : 'error');
      await syncLoad();
    }))) : null;
  const notSynced = array(card?.not_synced);
  const details = card && card.mode !== 'off' && (card.last_error || notSynced.length) ? h('div', {className:'sync-details', id:'sync-details', 'data-key':'sync-details'},
    h('ul', {}, card.last_error ? h('li', {'data-key':'sync-last-error'}, syncLastError(card)) : null, notSynced.map((f, i) => h('li', {'data-key':'sync-not-synced-' + i}, 'Not backed up: ' + f.name + (f.why ? ' (' + backupWords(f.why) + ')' : ''))), card.not_synced_more ? h('li', {'data-key':'sync-not-synced-more'}, 'And ' + card.not_synced_more + ' more') : null)) : null;
  const status = card && card.mode !== 'off' ? syncStatusLine(card) : null;
  const retry = () => { const b = button('Try again', 'outline sm', () => { syncUi.failed = false; render(); return syncLoad(); }); b.dataset.key = 'sync-unread-retry'; return b; };
  const unread = card ? null : syncUi.failed
    ? h('div', {className:'sync-warn', role:'alert', 'data-key':'sync-unread'}, h('p', {}, 'Can’t read the backup setting right now. Nothing was changed.'), retry())
    : h('p', {className:'meta sync-unread', role:'status', 'data-key':'sync-unread'}, 'Reading the backup setting…');
  return wrap([
    // The card sits on the add-on's Settings page, whose heading already names the add-on: the card names the choice.
    h('header', {className:'card-h', 'data-key':'sync-where-head'}, h('h3', {id:'sync-where-title'}, 'Where to keep a copy'), status),
    paused && card.mode !== 'off' ? syncPausedHelp(card) : null,
    warn,
    h('fieldset', {className:'sync-where', 'aria-labelledby':'sync-where-title'}, radios),
    unread,
    remoteBox, review, details], !card);
}
// The encrypted copy (ORCH-5201; mockup settings/addon-detail-backup.html?copy=...): a card above "Where to keep a copy",
// drawn from the `copy` part of the add-on's status. choose = the open folder choice; the recovery code is fetched for
// one open dialog only and never enters page state (POST /api/copy-code, the owner's own session).
// clicks = how many clicks were sent: a status read that began before the last one is old and is dropped
const copyUi = {choose:null, places:null, example:'', busy:false, error:'', clicks:0};
const COPY_STATUS = {copied:['ok', 'Copied'], copying:['live', 'Copying…'], problem:['you', 'Not copied, see below'], never:['', 'Not copied yet']};
const copyPlaceName = p => p.kind === 'disk' ? 'Disk “' + p.name + '”' : p.name;
const copyPlaceSays = p => p.kind === 'disk' ? 'Only copied while the disk is connected.' : p.name === 'iCloud Drive' ? 'Also reaches your other Apple devices.' : 'Also reaches your other computers.';
const copyFolder = () => (copyUi.choose?.pick === 'other' ? copyUi.choose.path : copyUi.choose?.pick || '').trim();
function copyButton(label, cls, key, run, off = false) {
  const b = button(label, cls, run);
  b.dataset.key = key; b.disabled = copyUi.busy || off;
  return b;
}
async function copyChoose() {
  copyUi.choose = {pick:'', path:''}; copyUi.places = null; copyUi.error = ''; render();
  const result = await syncAct('copy-places', SYNC);
  copyUi.places = array(result.answer?.places);
  copyUi.example = String(result.answer?.example || '');
  if (!result.ok) copyUi.error = result.text || 'That did not work. Try again.';
  render();
}
async function copySend(verb, target) {
  if (copyUi.busy) return null;
  copyUi.busy = true; copyUi.error = ''; copyUi.clicks++; render();
  const result = await syncAct(verb, target);
  copyUi.busy = false; copyUi.clicks++;
  if (result.ok && result.answer?.copy && syncUi.card) syncUi.card.copy = result.answer.copy;
  return result;
}
async function copyTurnOn() {
  const folder = copyFolder();
  if (!folder) return;
  const result = await copySend('copy-on', folder);
  if (!result) return;
  if (!result.ok) { copyUi.error = result.text || 'That did not work. Try again.'; render(); return; }
  copyUi.choose = null; render();
  if (syncUi.card?.copy && !syncUi.card.copy.code_seen) await copyShowCode();
  await syncLoad();
}
async function copyClick(verb, done = '') {
  const result = await copySend(verb, SYNC);
  if (!result) return;
  if (!result.ok) window.orch.toast(result.text || 'That did not work. Try again.', 'error');
  else if (done) window.orch.toast(done, 'ok');
  render();
  await syncLoad();
}
async function copyCode() {
  try {
    const r = await fetch('/api/copy-code', {method:'POST', cache:'no-store', headers:{'Content-Type':'application/json'}, body:'{}'});
    if (!r.ok) return {ok:false, text:window.DashHelpers.answerText(r.status, await r.text()).slice(0, 200)};
    const j = await r.json();
    return typeof j?.value === 'string' ? {ok:true, value:j.value} : {ok:false, text:'That did not work. Try again.'};
  } catch { return {ok:false, text:'The dashboard did not answer. Try again.'}; }
}
async function copyShowCode() {
  if (copyUi.busy) return;
  copyUi.busy = true; render();
  const got = await copyCode();
  copyUi.busy = false; render();
  if (!got.ok) { window.orch.toast(got.text, 'error'); return; }
  const known = !!syncUi.card?.copy?.code_seen;
  const {d, actions} = dialog('Your recovery code', 'dialog dialog-fit ui-bottom-close', 'settings-other');
  const say = h('p', {className:'meta', role:'status', 'data-key':'copy-code-say'}, '');
  const copy = button('Copy code', 'outline', async () => { say.textContent = await window.UI.copyText(got.value) ? 'Copied.' : 'Could not copy. Select the code and copy it.'; });
  copy.autofocus = true;
  d.append(h('div', {className:'dialog-body stack'},
    h('p', {}, 'Write it down or save it in your password manager, not only on this computer.'),
    h('p', {className:'code-show', 'data-key':'copy-code-value'}, got.value),
    h('p', {className:'meta'}, 'If this computer is lost, only this code opens the copy. orch can’t make it again.'), say), actions);
  const leave = actions.firstChild;
  if (leave) leave.textContent = known ? 'Done' : 'Later';  // not 'Close': the kit takes a button of that name out
  actions.append(copy);
  if (!known) {
    const wrote = button('I wrote it down', 'primary', async () => { await window.orch.close(d); await copyClick('copy-written'); });
    wrote.dataset.key = 'copy-written';
    actions.append(wrote);
  }
  window.orch.open(d);
}
function copyChooseBody(copy) {
  const c = copyUi.choose, places = array(copyUi.places);
  const row = (value, name, says, key) => {
    const radio = h('input', {type:'radio', name:'copy-place', value, 'data-copy-place':value, 'data-key':key, disabled:copyUi.busy});
    radio.checked = c.pick === value;
    radio.addEventListener('change', () => { copyUi.choose = {...copyUi.choose, pick:value}; copyUi.error = ''; render(); });
    return h('label', {className:'card-row radio-row', 'data-key':key + '-row'}, radio, h('span', {className:'radio-text'}, h('span', {}, name), h('span', {className:'meta'}, says)));
  };
  const path = h('input', {type:'text', className:'input mono', id:'copy-path', 'data-key':'copy-path', 'data-settings-field':'copy-path', value:c.path, placeholder:copyUi.example, spellcheck:'false', autocomplete:'off', disabled:copyUi.busy});
  path.addEventListener('input', () => { copyUi.choose = {...copyUi.choose, path:path.value}; copyUi.error = ''; render(); });
  return [
    copyUi.places ? h('fieldset', {className:'sync-where', 'aria-label':'Folder for the encrypted copy'},
      places.map((p, i) => row(p.folder, copyPlaceName(p), copyPlaceSays(p), 'copy-place-' + i)),
      row('other', 'Another folder', 'You type where it is' + (copyUi.example ? ', for example ' + copyUi.example : '') + '.', 'copy-place-other'))
      : h('p', {className:'meta sync-unread', role:'status', 'data-key':'copy-looking'}, 'Looking for your cloud drives and disks…'),
    c.pick === 'other' ? h('div', {className:'sync-sub', 'data-key':'copy-other'}, h('div', {className:'sync-field'}, h('label', {className:'meta', for:'copy-path'}, 'Folder'), h('div', {className:'sync-field-line'}, path),
      h('span', {className:'meta'}, 'The folder must exist already and not be inside this workspace.'))) : null,
    copyUi.error ? h('div', {className:'sync-warn', role:'alert', 'data-key':'copy-error'}, h('p', {}, copyUi.error)) : null,
    h('div', {className:'sync-review', role:'group', 'aria-label':copy.on ? 'Change the folder' : 'Turn on the encrypted copy', 'data-key':'copy-review'},
      h('p', {}, 'The first copy starts now, then once a day. Settings, passwords and keys stay out. '
        + (copy.code_seen ? 'Your recovery code stays the same.' : 'You see your ' + (copy.key_damaged ? 'new ' : '') + 'recovery code next: have a pen or your password manager ready.')),
      h('div', {className:'row'}, copyButton('Cancel', 'quiet', 'copy-cancel', () => { copyUi.choose = null; copyUi.error = ''; render(); }),
        copyButton(copy.on ? 'Use this folder' : 'Turn on', 'primary', 'copy-turn-on', copyTurnOn, !copyFolder())))];
}
// Which files those are: the first five by name (a copy made by an older orch has only the number).
function copyLeftNames(list, count) {
  const names = array(list).slice(0, 5), more = count - names.length;
  return names.length ? ': ' + names.join(', ') + (more > 0 ? ' and ' + more + ' more' : '') : '';
}
function copyOnBody(copy) {
  const row = (key, title, says, action) => h('div', {className:'card-row set-item', 'data-key':key}, h('div', {className:'grow'}, h('h3', {}, title), h('p', {className:'meta'}, says)), action || null);
  const copying = copy.shown === 'copying', problem = copy.shown === 'problem', damaged = !!copy.key_damaged;
  const show = () => copyButton('Show code', 'outline sm', 'copy-code-show', copyShowCode);
  const days = Math.floor((now() - new Date(copy.last_ok)) / 864e5);
  const last = copy.last_ok ? capitalise(time(copy.last_ok)) + (problem && days > 1 ? ', ' + days + ' days ago' : '') + ' · ' + Number(copy.files || 0).toLocaleString('en-US') + (copy.files === 1 ? ' file' : ' files') + ' · ' + syncSize(copy.bytes) + '. The last 14 days stay.' : '';
  const left = copy.last_ok && copy.left_out ? ' Left out: ' + copy.left_out + (copy.left_out === 1 ? ' file' : ' files') + ' that may be a key or a link' + copyLeftNames(copy.left_out_names, copy.left_out) + '.' : '';
  // ORCH-6783: a file held shut waits for the next copy; say which, so the person can close it
  const it = copy.held === 1 ? 'it' : 'them';
  const held = copy.last_ok && copy.held ? ' Not copied this time: ' + copy.held + (copy.held === 1 ? ' file' : ' files') + ' another program holds or orch may not read' + copyLeftNames(copy.held_names, copy.held) + '. Close ' + it + '; the next copy takes ' + it + '.' : '';
  return [
    problem ? h('div', {className:'sync-warn', role:'alert', 'data-key':'copy-problem'}, h('p', {}, String(copy.problem || 'The copy was not made. Try again.')),
      // ORCH-5508: a damaged key never gets better by trying again; the way on is the folder choice (a new copy, a new code)
      h('div', {className:'row'}, damaged ? copyButton('Choose the folder', '', 'copy-new', copyChoose) : copyButton('Try again', '', 'copy-retry', () => copyClick('copy-now')))) : null,
    copy.code_seen || copy.no_key || damaged ? null : h('div', {className:'sync-warn', role:'alert', 'data-key':'copy-unwritten'}, h('p', {}, 'Write down your recovery code. If this computer is lost, only this code opens the copy.'), h('div', {className:'row'}, show())),
    copy.last_ok ? row('copy-last', 'Last good copy', last + left + held, copying || problem ? null : copyButton('Copy now', 'outline sm', 'copy-now', () => copyClick('copy-now')))
      : row('copy-last', 'First copy', copying ? 'It is being made now. You can keep working.' : 'Not made yet.' + (syncUi.card?.running === false ? ' Backup is not running. Turn Backup off and on.' : ''), copying || problem ? null : copyButton('Copy now', 'outline sm', 'copy-now', () => copyClick('copy-now'))),
    row('copy-folder', 'Folder', String(copy.place || copy.folder || ''), copyButton('Change', 'outline sm', 'copy-change', copyChoose)),
    copy.code_seen ? row('copy-code', 'Recovery code', 'You said you wrote it down.', show()) : null,
    copy.back && copy.last_ok ? h('div', {className:'card-row set-item', 'data-key':'copy-back'}, h('div', {className:'grow'}, h('h3', {}, 'Get it back on a new computer'),
      h('p', {className:'meta'}, 'Install orch, open an empty folder, run this line and type the recovery code.'), h('p', {className:'mono', 'data-key':'copy-back-line'}, copy.back)),
      h('button', {type:'button', className:'btn outline sm', 'aria-label':'Copy the line that gets it back', 'data-copy-text':copy.back}, 'Copy')) : null,
    row('copy-not', 'Not in the copy', 'Settings, passwords and keys. On a new computer you set these up again.'),
    row('copy-off', 'Stop the daily copy', 'What was copied stays in its folder, and your code still opens it.',
      copyButton('Turn off', 'outline sm', 'copy-turn-off', () => copyClick('copy-off', 'The encrypted copy is off. What was copied stays in its folder.')))];
}
function copyCard() {
  const copy = syncUi.card?.copy;
  if (!copy || snapshot) return null;
  const [dot, words] = COPY_STATUS[copy.shown] || COPY_STATUS.never;
  const status = copy.on ? h('span', {className:'sync-status' + (copy.shown === 'problem' ? ' you' : ''), role:'status', 'data-key':'copy-status'}, h('span', {className:'dot ' + dot, 'aria-hidden':'true'}), words + (copy.shown === 'copied' ? ' ' + time(copy.last_ok) : '')) : null;
  const body = copyUi.choose ? copyChooseBody(copy) : copy.on ? copyOnBody(copy)
    : h('div', {className:'card-row set-item', 'data-key':'copy-what'}, h('div', {className:'grow'}, h('h3', {}, 'Keep a copy outside this computer'),
      h('p', {className:'meta'}, 'Once a day, your tickets with their files and evidence, your Spaces and your chats go into a folder you choose. Only your recovery code opens them.')),
      copyButton('Choose a folder', 'outline sm', 'copy-choose', copyChoose));
  return h('div', {className:'card sync-card', id:'copy-card', 'data-key':'settings-copy'}, h('header', {className:'card-h', 'data-key':'copy-head'}, h('h3', {}, 'Encrypted copy'), status), body);
}
async function syncSave() {
  const s = syncNow();
  if (syncUi.busy || (s.where === 'remote' && (!s.addr.trim() || !syncAddrOk(s.addr)))) return;
  const saved = syncSaved(syncUi.card), sameAddr = s.where === 'remote' && saved.where === 'remote' && syncUi.card?.confirmed === true && s.addr.trim() === saved.addr;  // an unconfirmed address is never a 'same address' shortcut
  if (s.where === 'remote' && !sameAddr) {
    // choosing the sync address is the person's signed choice: the sign step shows the address the add-on returns
    await signedAct({addon:SYNC, verb:'set', target:s.addr.trim(), value:s.every}, 'Sync address chosen.', async result => {
      await syncLoad();
      if (result.ok) { syncUi.draft = null; syncUi.note = ''; render(); }
    });
    return;
  }
  syncUi.busy = true; render();
  const result = sameAddr ? await syncAct('set', s.addr.trim(), {value:s.every}) : await syncAct('set', s.where);  // how often: unsigned
  if (!result.ok) { syncUi.busy = false; window.orch.toast(result.text || 'That did not work. Try again.', 'error'); render(); return; }
  await syncLoad();  // before the choice is let go: else the page shows the old one until the new status is here (ORCH-6542)
  syncUi.busy = false; syncUi.draft = null; syncUi.note = ''; render();
  if (!result.answer?.public) window.orch.toast('Saved.', 'ok');
}
// Sync now never clears a pause or a public address that waits: the add-on says what still needs the person.
async function syncNowClick() {
  if (syncUi.nowBusy) return;
  syncUi.nowBusy = true; syncUi.note = ''; render();
  const result = await syncAct('now', SYNC);
  syncUi.nowBusy = false;
  if (!result.ok) window.orch.toast(result.text || 'That did not work. Try again.', 'error');
  else if (result.answer?.still_paused || result.answer?.choose_first) syncUi.note = backupWords(result.answer.text);
  await syncLoad();
}
// A signed add-on click in two phases: the add-on says what it signs ({target, review}, worked out from the same bytes
// the target hashes), the sign step shows exactly that review (never the row's or the page's own text), and Sign
// echoes the target it showed (`seen`): the server mints only while the add-on still names that same target.
async function signedAct(args, done, after) {
  const asked = await act('addon.act', {...args, review:true});
  const got = asked.ok && asked.state?.act_answer?.addon === args.addon ? asked.state.act_answer.answer : null;
  if (!got || !got.review || typeof got.review.title !== 'string') {
    window.orch.toast(asked.text || 'This can’t be confirmed right now. Nothing was changed.', 'error');
    return null;
  }
  const {title, body, here, there, value} = got.review;
  const say = args.addon === SYNC ? backupWords : String;
  return signStep({title:say(title), body:body && say(body), here, there, value, done:done && say(done), run:async () => {
    const result = await act('addon.act', {...args, sign:true, seen:typeof got.target === 'string' ? got.target : null});
    if (after) await after(result);
    return result;
  }});
}
// The person's sign step (the draft's modal): what will happen, the exact value signed (an address, a file, a peer's
// value), both versions when there are two, "You confirm this as <name>", then Confirm. No typed word.
function signStep({title, body, here, there, value, done, run}) {
  const {d, actions} = dialog(String(title || ''), 'dialog confirm-step');
  const sides = here || there ? h('ul', {className:'confirm-sides'}, h('li', {}, h('b', {}, 'Here:'), ' ', String(here || '')), h('li', {}, h('b', {}, 'Other computer:'), ' ', String(there || ''))) : null;
  const shown = value ? settingsText('p', {className:'mono confirm-value', 'data-key':'confirm-value'}, String(value)) : null;
  const who = name(state?.who) || 'you';
  const sign = h('button', {type:'button', className:'btn primary', 'data-key':'confirm-ok'}, iconEl('shield'), 'Confirm');
  let pending = false;
  d.addEventListener('cancel', event => { if (pending) event.preventDefault(); });
  sign.addEventListener('click', async () => {
    if (pending) return;
    pending = true;
    actions.querySelectorAll('button').forEach(b => { b.disabled = true; });
    const result = await run();
    await window.orch.close(d);
    window.orch.toast(result?.ok ? 'Confirmed. ' + (done || '') : result?.text || 'That did not work. Try again.', result?.ok ? 'ok' : 'error');
  });
  actions.append(sign);
  d.append(...[shown, sides, body ? settingsText('p', {className:'meta'}, body) : null, settingsText('p', {className:'meta'}, 'You confirm this as ' + who + '.'), actions].filter(Boolean));
  window.orch.open(d);
  return d;
}
// Phone & workspaces (draft settings-phone): 1. the relay connection, 2. phones (paired on the relay admin page) + delivery,
// then the workspaces this one may talk to. Everything comes from the relay add-on's saved connection (no network).
function relayInfo(phoneAddon) {
  const row = array(state.settings?.addons).find(a => a.name === phoneAddon.name), d = row?.detail;
  return {connected:!!(row?.active && d?.connected), refused:clean(d?.refused), address:d?.address || '', workspaces:array(d?.workspaces), webApp:d?.web_app || null};
}
// Web app (ORCH-4190): one row, only when the relay admin turned the Web app on here (or this workspace turned it off).
// One click turns it off for this workspace alone, or on again. Nothing is shown for a relay without a Web app.
const webAppUi = {busy:false};
function webAppRow(w) {
  if (!w || !(w.on || w.off_here)) return null;
  const when = Number.isFinite(Date.parse(w.at || '')) ? new Date(w.at).toLocaleDateString('en-GB', {day:'numeric', month:'short', year:'numeric'}) : '';
  const value = w.off_here ? 'Off for this workspace' : 'On: turned on by the relay admin' + (when ? ', ' + when : '');
  const meta = w.address ? 'People with a right on this workspace can open it in a browser at ' + w.address + '.' : 'People with a right on this workspace can open it in a browser.';
  const action = snapshot ? null : h('button', {type:'button', className:'btn outline sm', 'data-action':'relay-web-app', 'data-off':w.off_here ? 'false' : 'true', 'data-key':'phone-web-app-action', disabled:webAppUi.busy}, w.off_here ? 'Turn on again' : 'Turn off for this workspace');
  return h('div', {className:'setting-row', 'data-key':'phone-web-app'},
    h('div', {className:'row-label'}, 'Web app'),
    h('div', {className:'row-value', 'data-key':'phone-web-app-value'}, value, settingsText('div', {className:'meta', 'data-key':'phone-web-app-meta'}, meta)),
    h('div', {className:'row-action'}, action));
}
async function relayWebApp(control) {
  if (webAppUi.busy) return;
  const off = control.dataset.off === 'true';
  webAppUi.busy = true; render();
  const result = await act('relay.web_app', {off});
  webAppUi.busy = false;
  if (!result.ok) { window.orch.toast(result.text || 'That did not work. The relay can’t be reached.', 'error'); render(); return; }
  await refresh();
  render();
  window.orch.toast(off ? 'Web app is off for this workspace.' : 'Web app is on again.', 'ok');
}
// ORCH-6262: whether a workspace's requests wait for the person or start by themselves. The one place the rule is set;
// both choices are the Always list's own ops (contact.give_always / contact.take_back), a signed-in person's click only.
const relayRuleUi = {busy:''};
const relayRuleRows = () => { const a = addons().find(x => x.dashboard?.panel === 'phone'); return a ? relayInfo(a).workspaces : []; };
function relayRuleRow(w) {
  const about = w.starts || w.may_ask;
  const pick = (label, on, start) => h('button', {type:'button', className:'btn', 'aria-pressed':String(on), 'data-action':'relay-rule', 'data-ws':w.id, 'data-start':String(start), 'data-key':'phone-rule-' + (start ? 'start-' : 'ask-') + w.id, disabled:relayRuleUi.busy === w.id}, label);
  const say = !w.id ? '' : !about ? 'Can’t ask this workspace. Your admin decides.' : snapshot ? (w.starts ? 'Start by themselves' : 'Ask me first') : '';
  const choice = !w.id || say ? null
      : h('div', {className:'segmented', role:'group', 'aria-label':'When ' + w.name + ' asks for something'}, pick('Ask me first', !w.starts, false), pick('Start by themselves', !!w.starts, true));
  return h('div', {className:'card-row row-split', 'data-key':'phone-ws-' + (w.id || w.name)},
    h('div', {className:'grow'}, h('span', {className:w.online ? 'on-dot' : 'off-dot', title:w.online ? 'online' : 'offline'}, settingsText('span', {}, w.name)), say ? settingsText('p', {className:'meta'}, say) : null), choice);
}
async function relayRule(control) {
  const id = control.dataset.ws, start = control.dataset.start === 'true';
  const row = () => relayRuleRows().find(w => w.id === id), w = row();
  if (!w || relayRuleUi.busy || !!w.starts === start) return;
  relayRuleUi.busy = id; render();
  const calls = start ? [['contact.give_always', {peer:id, action:'make_ticket'}]] : array(w.grants).map(grant => ['contact.take_back', {grant}]);
  let why = calls.length ? '' : 'Could not change it. Load the page again.';
  for (const [op, args] of calls) {
    const result = await act(op, args);
    if (!result.ok) why = result.text || 'Could not change it. Try again.';
  }
  await refresh();
  relayRuleUi.busy = '';
  render();
  const now = row();
  if (!why && now && !!now.starts !== start) why = 'Could not change it. Try again.';   // the saved rule decides what is said
  window.orch.toast(why || (start ? w.name + ' does not ask you first any more.' : w.name + ' asks you first again.'), why ? 'error' : 'ok');
}
// The quiet link of a ticket ("Settings"): this tab, at the list of workspaces.
function relayRuleLink(text = 'Settings') {
  const a = h('a', {href:'#settings/contacts', 'data-key':'relay-rule-link'}, text);
  a.addEventListener('click', event => {
    event.preventDefault();
    location.hash = '#settings/contacts';
    setTimeout(() => document.querySelector('[data-key="phone-allowed"]')?.scrollIntoView({block:'start'}), 60);
  });
  return a;
}
function phonePanel(phoneAddon, settings) {
  const {connected, refused, address, workspaces, webApp} = relayInfo(phoneAddon);
  const rowOf = (label, value, action, key) => h('div', {className:'card-row name-row', 'data-key':key}, h('span', {className:'set-label'}, label), h('div', {className:'grow set-ctl'}, ...asList(value)), action);
  const btn = (label, cls, name, extra = {}) => snapshot ? null : h('button', {type:'button', className:'btn sm ' + cls, 'data-action':name, 'data-key':'phone-' + name, ...extra}, label);
  const note = snapshot ? null : h('button', {type:'button', className:'btn outline sm', 'data-action':'relay-note', 'data-key':'phone-relay-note'}, 'Copy a note for my admin');
  const step = (n, done, title, ...rest) => h('div', {className:'card-row', 'data-key':'phone-step-' + n}, h('div', {className:'grow stack-sm'}, h('strong', {}, (done ? '✓ ' : n + '. ') + title), ...rest));
  const relay = h('div', {className:'stack', 'data-key':'phone-relay'}, h('h2', {className:'set-sub'}, 'Connection'), h('div', {className:'card'},
    step(1, connected, connected ? 'Connect this workspace' : 'Connect this workspace',
      connected ? settingsText('p', {className:'meta', 'data-key':'phone-relay-address'}, 'Connected' + (address ? ' to ' + address : '') + '.')
        : refused ? settingsText('p', {className:'meta', role:'status', 'data-key':'phone-relay-refused'}, 'Not connected any more. ' + refused + ' Paste the whole text from your admin here.')
        : settingsText('p', {className:'meta', 'data-key':'phone-relay-steps'}, 'Your admin adds this workspace on the admin page and gives you a short text. Paste the whole text here. orch finds the right line by itself. Nothing leaves this workspace until you press Connect.'),
      connected ? null : relayPaste(), connected ? null : note),
    step(2, connected && workspaces.length > 0, 'Your admin chooses who you can write to',
      settingsText('p', {className:'meta', 'data-key':'phone-step2-line'}, !connected ? 'This is your admin’s step. Nothing for you to do.' : workspaces.length ? workspaces.length + (workspaces.length === 1 ? ' workspace is' : ' workspaces are') + ' connected to you.' : 'Nobody yet. This is your admin’s step, not yours. This page checks by itself; a new workspace shows up here without a click.'),
      connected && !workspaces.length ? note : null),
    connected ? webAppRow(webApp) : null));
  const adminHref = connected && /^https?:\/\//.test(address) ? address.replace(/\/+$/, '') + '/admin' : '';
  const phones = array(state.settings?.people_list?.phones);
  const phoneRows = phones.length ? h('div', {className:'card', 'data-key':'phone-list'}, phones.map(ph => h('div', {className:'card-row', 'data-key':'phone-row-' + ph.id}, h('div', {className:'grow'}, settingsText('h3', {}, String(ph.name)), settingsText('p', {className:'meta'}, ph.cut ? 'Removed.' : 'Paired.')),
    snapshot || ph.cut ? null : h('button', {type:'button', className:'btn ghost sm', 'data-action':'people-cut-yes', 'data-phone':ph.id, 'data-key':'phone-remove-' + ph.id, 'aria-label':'Remove ' + ph.name}, 'Remove')))) : null;
  const pair = h('div', {className:'stack', 'data-key':'phone-phones'}, h('h2', {className:'set-sub'}, 'Phones'), h('div', {className:'card'},
    step(1, false, 'Ask your admin for a phone code', note),
    step(2, false, 'Install the orch app on your iPhone and scan the code'),
    step(3, phones.length > 0, 'Done. Your phone shows up in the list below'),
    adminHref && !snapshot ? h('div', {className:'card-row'}, h('a', {className:'btn sm outline', href:adminHref, target:'_blank', rel:'noopener', 'data-key':'phone-relay-admin'}, 'Open the relay admin page')) : null),
    phoneRows);
  const allowed = h('div', {className:'stack', 'data-key':'phone-allowed'}, h('div', {className:'row between'}, h('h2', {className:'set-sub'}, 'Workspaces'),
    settingsText('span', {className:'meta'}, (connected ? workspaces.length : 0) + ' allowed')),
    connected && workspaces.length ? settingsText('p', {className:'meta', 'data-key':'phone-rule-say'}, 'When one of them asks this workspace to do something: you decide each time, or a helper starts without asking you.') : null,
    connected && workspaces.length ? h('div', {className:'card'}, workspaces.map(relayRuleRow))
      : h('div', {className:'card pad empty-note', 'data-key':'phone-allowed-empty'}, settingsText('h3', {}, refused ? 'Relay is not connected' : 'No other workspaces yet'), settingsText('p', {className:'meta'}, refused ? 'The workspaces your admin connects to you show here once Relay is connected.' : 'Your admin chooses who you can write to.')));
  // W-059 (owner 28 Nov): this tab is the add-on's one Settings page: its on/off and Remove rows sit here too, last
  // (rare), so no second page holds a part of its settings.
  const row = array(settings.addons).find(a => a.name === phoneAddon.name);
  const own = row ? h('div', {className:'stack', 'data-key':'phone-addon'}, h('h2', {className:'set-sub'}, 'The add-on'), h('div', {className:'card'}, addonDetailRows(row, false))) : null;
  return h('div', {className:'stack', 'data-key':'settings-phone'}, relay, pair, allowed, own,
    h('div', {className:'row'}, h('a', {className:'btn outline sm', href:'#addon/' + encodeURIComponent(phoneAddon.name), 'data-key':'phone-open-messages'}, 'Open Relay →')));
}
// Not connected: the line from the relay's admin page is pasted here and Connect runs it (ORCH-1693).
const relayUi = {line:'', busy:false, error:''};
function relayPaste() {
  const input = h('textarea', {rows:4, className:'input', 'data-key':'phone-relay-line', 'aria-label':'Text from your admin', placeholder:'Paste the whole text here. It starts with “Connect this workspace…”', autocomplete:'off', spellcheck:'false', disabled:relayUi.busy});
  input.value = relayUi.line;
  input.oninput = () => { relayUi.line = input.value; };
  return h('div', {className:'stack-sm'}, input,
    relayUi.error ? settingsText('p', {className:'meta', role:'alert', 'data-key':'phone-relay-error'}, relayUi.error) : null,
    h('button', {type:'button', className:'btn sm primary', 'data-action':'relay-connect', 'data-key':'phone-relay-connect', disabled:relayUi.busy}, relayUi.busy ? 'Connecting…' : 'Connect'));
}
async function relayNote() {
  const name = clean(state?.workspace) || 'this workspace';
  const text = 'Please connect ' + name + ' on the relay admin page and send me the connect text. Then tell me which workspaces I may write to.';
  try { await navigator.clipboard.writeText(text); window.orch.toast('Copied. Send it to your admin.', 'ok'); }
  catch (_) { window.orch.toast('Could not copy. Ask your admin to connect ' + name + '.', 'error'); }
}
async function relayConnect() {
  const line = relayUi.line.trim();
  if (relayUi.busy) return;
  if (!line) { relayUi.error = 'Paste the text from your admin first.'; render(); return; }
  relayUi.error = '';
  relayUi.busy = true; render();
  const result = await act('relay.connect', {line});
  relayUi.busy = false;
  if (!result.ok) { relayUi.error = result.text || 'That did not work. The relay can’t be reached or the text is not valid.'; render(); return; }
  relayUi.line = '';
  await refresh();
  window.orch.toast('Connected to the relay.', 'ok');
}
async function relayReconnect(control) {
  if (control.disabled) return;
  control.disabled = true;
  await refresh();
  const phoneAddon = addons().find(a => a.dashboard?.panel === 'phone');
  const ok = phoneAddon && relayInfo(phoneAddon).connected;
  window.orch.toast(ok ? 'Checked. Relay is connected.' : 'Relay is not connected.', ok ? 'ok' : 'error');
  control.disabled = false;
}
// One add-on's own settings page (D6, 26 Nov, owner picked A): everything in one list - on or off, its options, the
// connection, and Remove with one line about what stays. "Back to <page>" returns to where it was opened from (the
// add-on's Settings button, settingsBack); opened from Settings › Add-ons it goes back to that list.
// Reached from the add-on's Settings button and from a row of the Add-ons tab (#settings/addons/<name>).
// The rows every add-on has on its Settings page: on or off, its connection, its own switches, Remove last.
function addonDetailRows(addon, connection = true) {
  const d = addon.detail, label = rowLabel(addon);
  const connected = addon.active && d?.connected;
  const row = (title, value, action, key) => h('div', {className:'card-row name-row', 'data-key':key}, h('span', {className:'set-label'}, title), h('div', {className:'grow set-ctl'}, ...asList(value)), action);
  // A row of the one list: what it is (bold), one plain line, its control at the right.
  const item = (title, line, control, key) => h('div', {className:'card-row set-item', 'data-key':key}, h('div', {className:'grow'}, settingsText('h3', {}, title), line ? settingsText('p', {className:'meta'}, line) : null), control);
  // ORCH-5699: Backup turned on keeps no copy until a place is picked: this line then claims neither (syncInfoLine and
  // the choice below say it). Also while the place is not read yet.
  const card = syncUi.card, noCopy = addon.name === SYNC && addon.active && !backupPlaced(card), noneYet = addon.name === SYNC && addon.active && !backupMade(card);
  const settingsRows = [
    item(noneYet ? label : label + (addon.active ? ' is on' : ' is off'), noCopy ? (card ? 'No copy is kept. Choose below where to keep one.' : '') : noneYet ? 'The first copy is not made yet.' : addon.description || '',
      fragment(switchBusy(addon), backupNoneChip(addon), addonOnWord(addon), h('button', {type:'button', className:'switch', role:'switch', 'aria-checked':!!addon.active, 'aria-label':label + ' on or off', 'data-key':'settings-switch-' + addon.name, 'data-action':'settings-addon', 'data-name':addon.name, disabled:snapshot || settingsBusy.has('addon-' + addon.name)}, addon.active ? 'On' : 'Off')), 'addon-detail-switch'),
    addon.page?.live_session === true && addon.active && typeof state.settings?.typing_on === 'boolean' ? item('Let me type into the helper\u2019s screen', 'When on, you can click the helper\u2019s live screen and type into it.',
      fragment(h('span', {className:'switch-text', 'aria-hidden':'true'}, state.settings.typing_on ? 'On' : 'Off'), h('button', {type:'button', className:'switch', role:'switch', 'aria-checked':state.settings.typing_on, 'aria-label':'Let me type into the helper\u2019s screen', 'data-action':'session-typing', 'data-key':'addon-detail-typing', disabled:snapshot || settingsBusy.has('session-typing')}, state.settings.typing_on ? 'On' : 'Off')), 'addon-detail-typing-row') : null,
    connection && addon.active && d ? item('Connection', connected && d.address ? 'Connection address: ' + d.address : '', connected ? h('span', {className:'on-dot', 'data-key':'addon-detail-status'}, 'Connected') : h('span', {className:'off-dot', 'data-key':'addon-detail-status'}, 'Not connected yet'), 'addon-detail-connection') : null,
    addon.name === 'pull-requests' && addon.active && state.settings ? releaseMergeRow(item, state.settings) : null,
  ];
  // Typing is technical: it sits after the connection, as a plain row (W-059: no "More settings").
  settingsRows.push(...settingsRows.splice(1, 1));
  // Remove is the list's last row, with one line about what stays; a part of orch says it cannot be removed.
  if (!snapshot && addon.name !== 'dashboard') settingsRows.push(addon.removable === false
    ? item('Stays installed', label + ' is part of orch. You can turn it off, but not remove it.', null, 'addon-detail-core')
    : item('Remove ' + label, 'Your tickets stay as they are. You can add it again any time.', h('button', {type:'button', className:'btn outline sm', 'data-action':'addon-remove', 'data-name':addon.name, 'data-key':'addon-detail-remove', disabled:settingsBusy.has('addon-' + addon.name)}, 'Remove'), 'addon-detail-remove-row'));
  return settingsRows.filter(Boolean);
}
function addonDetailPage(addon) {
  const label = rowLabel(addon), settingsRows = addonDetailRows(addon);
  const back = settingsBack || {hash:'#settings/addons', label:'Add-ons'};
  const master = typeof window !== 'undefined' && window.UI?.pageBack ? window.UI.pageBack({label:'Back to ' + back.label, href:back.hash}) : null;
  if (master) master.dataset.key = 'addon-detail-back';
  const backLink = master || h('a', {className:'page-back', href:back.hash, 'data-key':'addon-detail-back'}, '← Back to ' + back.label);
  // Drawn in the Add-ons tab of Settings (the draft: Settings' tabs stay, the add-on's list sits in its tab).
  // W-011, W-059 (owner 28 Nov): the add-on's own options live here and nowhere else; other places link to this page.
  const own = addonOwnOptions(addon);
  return h('div', {className:'stack', 'data-key':'settings-addon-detail'}, backLink,
    settingsText('h2', {className:'set-page-h addon-detail-name', 'data-key':'settings-page-name'}, label),
    h('div', {className:'card'}, settingsRows),
    own.length ? h('div', {className:'stack', 'data-key':'addon-detail-own'}, own) : null);
}
// The options an add-on brings to its Settings page (drawn under its on/off list). Backup: where the copy is kept
// (W-058d). Shared links: how a shared page looks. An add-on that is off shows none: turning it on comes first.
function addonOwnOptions(addon) {
  if (addon.name === SYNC && !addon.active) syncWentOff();
  if (!addon.active || snapshot) return [];
  const out = [];
  if (addon.name === SYNC) out.push(syncInfoLine(syncUi.card, false), syncCard(state.settings));
  if (addon.name === 'pull-requests') out.push(mergeQueueSection(state.settings?.merge_queue_choices));
  if (addons().find(a => a.name === addon.name)?.dashboard?.panel === 'links' && sharingOn()) out.push(window.OrchLook?.settingsSection('Shared pages'));
  return out.filter(Boolean);
}
// Where an add-on's settings are edited: its part of Settings. The add-on with the phone panel has a tab of its own,
// which is that page (one door: every link to its settings leads to the tab).
function addonSettingsPlace(name) {
  const phone = addons().find(a => a.dashboard?.panel === 'phone');
  return phone && phone.name === name ? '#settings/contacts' : '#settings/addons/' + encodeURIComponent(name);
}
// ORCH-4899: a helper tool that is not found leads to its own install page (the adapter's install_url), in a new tab.
function installLink(agent) {
  if (!/^https:\/\//.test(String(agent.install_url || ''))) return null;
  return h('a', {className:'btn outline sm', href:agent.install_url, target:'_blank', rel:'noopener noreferrer', 'aria-label':'How to install ' + agent.label, 'data-key':'settings-install-' + agent.name}, 'How to install');
}
function settingsPage() {
  const settings = state.settings;
  const phoneAddon = addons().find(a => a.dashboard?.panel === 'phone');
  const opened = settingsTab;  // 'home' only for #settings itself (#settings/addons is the add-on list)
  if (settingsTab === 'phone' && !phoneAddon) settingsTab = 'home';
  // W-059: the add-on with the phone panel has one Settings page, its tab: its add-on address shows that tab too
  if (settingsTab === 'addons' && phoneAddon && settingsAddon === phoneAddon.name) settingsTab = 'phone';
  // ORCH-4802: an old link to Safety rules opens What helpers may do, at that card
  const toSafety = settingsTab === 'safety';
  if (toSafety) settingsTab = 'rules';
  if (!toSafety) settingsAtSafety = false;
  else if (!settingsAtSafety && typeof document === 'object') setTimeout(() => {
    const at = document.querySelector('[data-key="settings-section-safety"]');
    if (at) { settingsAtSafety = true; at.scrollIntoView({block:'start'}); }
  }, 0);
  const agents = array(settings.agents).map(agent => {
    const radio = h('input', {type:'radio', 'aria-label':agent.label, name:'settings-agent', value:agent.name, 'data-key':'settings-agent-' + agent.name, 'data-settings-agent':agent.name, disabled:settingsBusy.has('agent') || (!agent.found && agent.status !== 'your command')});
    radio.checked = !!agent.chosen;
    const missing = !agent.found && agent.status !== 'your command';
    const status = agent.status === 'your command' ? 'Your own helper' : agent.found ? 'Found' : 'Not found on this computer. Install it, then it shows up here.';
    return h('div', {className:'card card-row agent-opt agent-card' + (missing ? ' off' : '') + (agent.chosen ? ' sel' : ''), 'data-key':'settings-agent-row-' + agent.name}, h('label', {className:'tap-box'}, radio),
      h('div', {className:'grow'}, settingsText('h3', {}, agent.label), settingsText('p', {className:'meta'}, status)),
      agent.chosen ? h('span', {className:'chip active def'}, 'Default') : null, missing ? installLink(agent) : null);
  }).map(row => row);
  array(settings.agents).forEach((agent, i) => {
    // An unavailable helper has nothing to test: its row already says how to get it.
    if (snapshot || (!agent.found && agent.status !== 'your command')) return;
    const test = h('button', {type:'button', className:'btn ghost sm', 'data-action':'agent-test', 'data-name':agent.name, 'data-key':'settings-test-' + agent.name, disabled:settingsBusy.has('test-' + agent.name)}, 'Test');
    const note = agentTests[agent.name] ? h('p', {role:'status', className:'meta test-note'}, plainTest(agentTests[agent.name].reason)) : null;
    agents[i].append(test);
    if (note) agents[i].append(note);
  });
  // Layout M (ORCH-4149) with tabs like draft C (owner, q4): every page of Settings is a tab on the left, under four
  // headings (ORCH-5016); on a phone Settings opens as that list and a page has a way back to it. A wide window opens
  // on All add-ons (its home).
  const panel = (id, body) => h('section', {className:'set-sec', id:'settings-panel-' + id, 'data-key':'settings-panel-' + id, 'aria-label':(id !== 'home' && typeof SH_TAB_NAMES === 'object' && SH_TAB_NAMES[id]) || SETTINGS_PAGE_NAMES[id] || 'Settings', hidden:settingsTab !== id}, body);
  const detailAddon = settingsTab === 'addons' && settingsAddon ? array(settings.addons).find(a => a.name === settingsAddon && a.name !== 'dashboard') : null;
  // ORCH-4319: the add-on list is the Add-ons tab itself (one list, draft B): #settings/addons without an add-on, or
  // with one that is not here, shows it
  if (settingsTab === 'addons' && !detailAddon) settingsTab = 'home';
  // W-059 (owner 28 Nov): an add-on's options are edited on that add-on's Settings page only (Backup, shared pages,
  // the phone); the Settings home shows their state on the add-on cards (layout M replaced "Everyday settings").
  const home = settingsTab === 'home', inDetail = settingsTab === 'addons' && !!detailAddon;
  const pageName = home ? 'Add-ons' : phoneAddon && settingsTab === 'phone' ? phoneAddon.dashboard.label : (typeof SH_TAB_NAMES === 'object' && SH_TAB_NAMES[settingsTab]) || SETTINGS_PAGE_NAMES[settingsTab] || '';
  // the tabs under their four headings (ORCH-5016): the add-on list and an add-on's own page belong to All add-ons
  const tabShown = id => !((id === 'signin' || id === 'computers') && snapshot) && !(id === 'inbox' && (snapshot || typeof inboxSettingsPanel !== 'function'));
  const groups = (typeof SH_GROUPS === 'object' ? SH_GROUPS : [['', ['home', 'inbox', 'agent', 'rules', 'limits', 'computers', 'general', 'people', 'signin', 'notify', 'copies', 'problems', 'about']]])
    .map(([name, ids]) => [name, ids.filter(tabShown).flatMap(id => id === 'home' && phoneAddon ? [id, 'phone'] : [id])]).filter(g => g[1].length);
  const current = settingsTab === 'addons' ? 'home' : settingsTab;
  const tabNames = typeof SH_TAB_NAMES === 'object' ? SH_TAB_NAMES : {home:'Add-ons'};
  const tabLabel = id => tabNames[id] || (id === 'phone' ? phoneAddon.dashboard.label : SETTINGS_PAGE_NAMES[id]);
  // All add-ons has its own address: on a phone #settings is the list of pages, and the add-on list is one of them
  const tabHref = id => id === 'home' ? '#settings/addons' : '#settings/' + (SETTINGS_TAB_ADDRESS[id] || id);
  // one line per page saying how it is set now; a phone shows it under the name (the list), a wide window does not
  const tabLine = id => id === 'phone' ? String(phoneAddon.description || '') : typeof shPageLine === 'function' ? shPageLine(id, settings) : '';
  const nav = h('nav', {className:'settings-nav set-rail', 'aria-label':'Settings', 'data-key':'settings-tabs-' + current},
    settingsText('p', {className:'meta set-rail-pick'}, 'Pick what you want to change.'),
    groups.map(([name, ids], i) => h('div', {className:'set-rail-g', role:'group', 'aria-labelledby':name ? 'settings-group-' + i : null, 'data-key':'settings-group-' + i},
      name ? h('p', {className:'set-rail-h', id:'settings-group-' + i}, name) : null,  // a label, not a heading: the page has its own
      h('div', {className:'set-rail-l'}, ids.map(id =>
        h('a', {href:tabHref(id), 'aria-current':current === id ? 'page' : null, 'data-key':'settings-tab-' + id},
          h('span', {className:'set-rail-n'}, tabLabel(id)), settingsText('span', {className:'meta set-rail-s'}, tabLine(id)), h('span', {className:'chev', 'aria-hidden':'true'})))))));
  // #settings alone is the list of pages on a phone (the styles hide the page under it); a wide window shows both
  const atList = opened === 'home';
  return fragment(h('div', {className:'settings stack settings-wide', 'data-key':'settings-root', 'data-page':settingsTab, 'data-at':atList ? 'list' : 'page'},
    heading('Settings', home && typeof settingsHomeLine === 'function' ? settingsHomeLine(settings) : ''),
    typeof ownerSettingsNote === 'function' ? ownerSettingsNote() : null,
    h('div', {className:'settings-layout set-layout'}, nav, h('div', {className:'settings-content'},
    inDetail ? null : h('a', {className:'page-back set-back', href:'#settings', 'data-key':'settings-back'}, '← Back to Settings'),
    pageName && !inDetail ? h('h2', {className:'set-page-h', 'data-key':'settings-page-name'}, pageName) : null,
    home && typeof settingsHomePage === 'function' ? panel('home', settingsHomePage(settings)) : null,
    snapshot ? null : panel('signin', settingsTab === 'signin' ? signinPanel() : []),
    // ORCH-4002: Settings › Inbox (pages/inbox.js): one switch and level per source
    snapshot ? null : panel('inbox', settingsTab === 'inbox' && typeof inboxSettingsPanel === 'function' ? inboxSettingsPanel() : []),
    panel('general', [snapshot ? null : window.OrchLook?.profileCard(), privateCard(settings), h('div', {className:'stack', 'data-key':'settings-workspace'}, h('h2', {className:'set-sub'}, 'Folder'), h('div', {className:'card'},
      // Folder: its name plainly and Copy path; the full path only on hover (ORCH-1693: no raw path at first level).
      h('div', {className:'card-row name-row folder-row'}, h('span', {className:'set-label'}, 'Folder'), h('div', {className:'grow set-ctl'},
        settingsText('strong', {title:String(settings.folder || ''), 'data-key':'settings-folder-name'}, folderName(settings.folder) || state.workspace)),
        snapshot || !settings.folder ? null : settingsText('button', {type:'button', className:'btn outline sm', 'data-copy-text':String(settings.folder), 'data-key':'settings-copy-path'}, 'Copy path')))),
      settingsTab === 'general' && typeof recordedSection === 'function' ? recordedSection(settings) : null]),
    panel('rules', settingsTab === 'rules' && typeof settingsRulesPage === 'function' ? settingsRulesPage(settings) : []),
    // ORCH-4150: Limits (pages/settings-limits.js); ORCH-5017: every cap sits on Limits
    panel('limits', settingsTab === 'limits' && typeof settingsLimitsPage === 'function' ? settingsLimitsPage(settings) : []),
    snapshot ? null : panel('computers', settingsTab === 'computers' && typeof settingsSparePage === 'function' ? settingsSparePage() : []),
    panel('notify', settingsTab === 'notify' && typeof settingsNotifyPage === 'function' ? settingsNotifyPage(settings) : []),
    panel('copies', copiesCard(settings)),
    panel('problems', [diagCard(settings, false), typeof reportTicketsCard === 'function' ? reportTicketsCard(settings) : null]),
    panel('people', [...peoplePanel(settings), terminalTypingCard(settings), shareCard(settings)]),
    panel('agent', [h('p', {className:'meta'}, 'Pick the helper tool to use. It is saved right away.'), h('div', {className:'stack'}, h('div', {className:'agent-cards', role:'radiogroup', 'aria-label':'Helper tool'}, agents),
      snapshot ? null : h('div', {className:'agent-foot', 'data-key':'settings-add-slot'}, h('button', {type:'button', className:'btn ghost sm', 'data-key':'settings-add-agent', 'data-action':'agent-add'}, '+ Add your own helper'))),
      helperNeedsCard(), setupCheckCard(settings), h('p', {className:'meta', 'data-key':'settings-agent-rules'}, 'What a helper may do without asking: ', h('a', {href:'#settings/rules'}, 'What helpers may do')),
      typeof modelKindsCard === 'function' ? modelKindsCard(settings) : null,
      // ORCH-5017: the stops of each account and preparing new tickets are caps too, so they sit on Limits
      h('p', {className:'meta', 'data-key':'settings-agent-limits'}, 'How many helpers work at once, where each account stops and preparing new tickets: ', h('a', {href:'#settings/limits'}, 'Limits'))]),
    phoneAddon ? panel('phone', phonePanel(phoneAddon, settings)) : null,
    panel('addons', detailAddon ? addonDetailPage(detailAddon) : []),
    panel('about', aboutPanel())))
  ));
}
// The page names of Settings (layout M): the home's rows lead to these.
const SETTINGS_PAGE_NAMES = {general:'This workspace', signin:'Sign-in', people:'People', agent:'Your helper', rules:'What helpers may do', limits:'Limits', computers:'Computers', safety:'Safety rules', notify:'Notifications', copies:'Working copies', problems:'Report a problem', addons:'Add-ons', inbox:'Inbox', about:'About & updates'};
// ---- About & updates (Settings): the installed release, the newest one, what changed, one Update button, the steps.
// Data: GET /api/update-info (orch asks its install source; nothing is sent). The click runs a detached `orch update`.
// The phase comes from update.js ("orch-update-state" events).
const updUi = {info:null, loading:false, phase:'idle', from:null, to:null, reason:'', completedAt:null};
// While a check is under way: master skeleton lines (app.js skeletonLines), never a bare "…" that then jumps.
const aboutLoading = (label, n, key) => typeof skeletonLines === 'function' ? skeletonLines(label, n, key) : settingsText('p', {className:'meta', 'data-key':key}, label);
const UPD_STEPS = ['Downloading', 'Installing', 'Restarting', 'Done'];
function updLoad(force = false) {
  if (updUi.loading || (updUi.info && !force)) return;
  updUi.loading = true;
  fetch(force ? '/api/update-info?again=1' : '/api/update-info', {cache:'no-store'}).then(r => r.ok ? r.json() : {}).catch(() => ({})).then(info => {
    updUi.info = info && typeof info === 'object' ? info : {}; updUi.loading = false;
    if (updUi.phase === 'restarting' || updUi.phase === 'running') return;
    if (updUi.phase === 'done' && updUi.info.installed) updUi.to = updUi.info.installed.release || updUi.info.installed.label;
    if (route().kind === 'settings') render();
  });
}
async function updStart(to) {
  const was = updUi.info?.installed;
  updUi.from = was?.release || was?.label || null; updUi.phase = 'running'; updUi.reason = ''; render();
  try { sessionStorage.setItem('orch-update-from', JSON.stringify(updUi.from)); } catch (e) {}
  let res = null;
  try { res = await fetch('/api/act', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({op:'update.start', args:to === 'release' || to === 'development' || /^[1-9][0-9]{0,5}(\.[1-9][0-9]{0,3})?$/.test(String(to || '')) ? {to:String(to)} : {}})}); } catch (e) { /* the server may already be restarting */ }
  if (res && res.status !== 202) { updUi.phase = 'failed'; updUi.reason = window.DashHelpers.answerText(res.status, await res.text(), 'It did not start.').slice(0, 200); render(); return; }
  try { sessionStorage.setItem('orch-update-started', String(Date.now())); } catch (e) {}
}
if (typeof window !== 'undefined' && window.addEventListener) window.addEventListener('orch-update-state', event => {
  const d = event.detail || {};
  if (d.state === 'running' && updUi.phase === 'idle') updUi.phase = 'running';
  else if (d.state === 'unreachable' && updUi.phase === 'running') updUi.phase = 'restarting';
  else if (d.state === 'finished') {
    if (updUi.from == null) { try { updUi.from = JSON.parse(sessionStorage.getItem('orch-update-from')); } catch (e) {} }
    updUi.phase = 'done'; updUi.info = null; updUi.loading = false; updUi.completedAt = Date.now();
  } else if (d.state === 'failed') { updUi.phase = 'failed'; updUi.reason = String(d.reason || 'It did not finish.'); }
  if (route().kind === 'settings') render();
  if (d.state === 'finished') updLoad(true);
});
function updButton(text, key, fn) { const b = button(text, 'primary', fn); b.dataset.key = key; return b; }
// Where this orch came from (issue 957): "Release" or "Development build" on the Installed line, and one click to switch.
// The switch is the same detached `orch update` as the Update button, with --to (the official source at that branch).
function buildLine(info, phase) {
  const dev = info?.build === 'development';
  if (info?.build !== 'release' && !dev) return null;
  const idle = phase === 'idle' || phase === 'failed';
  return [
    h('span', {className:dev ? 'badge needs' : 'badge', 'data-key':'update-build'}, dev ? 'Test version' : 'Release'),
    // What the build is sits under its name; what the button does sits beside the button (manager, 17 Nov).
    dev ? settingsText('p', {className:'meta', 'data-key':'update-build-note'}, 'The newest changes, not yet tested as a release.') : null,
    idle && !snapshot ? h('div', {className:'row'}, (() => { const b = button(dev ? 'Switch to release' : 'Switch to test version', 'outline sm', () => updStart(dev ? 'release' : 'development')); b.dataset.key = 'update-switch'; return b; })(),
      settingsText('span', {className:'meta', 'data-key':'update-switch-note'}, (dev ? 'Installs the newest release' : 'Installs the newest changes, not yet tested as a release,') + ' and restarts. Your helpers keep their work.')) : null];
}
// The installed version in plain words: a release number, else just "orch" (a test build's commit only on hover).
function installedName(have, info) { return have?.release != null ? updNum(have.release) : have || info ? 'orch' : '…'; }
function updNum(v) { return typeof v === 'number' ? 'orch ' + v : String(v || ''); }
function updateCheckFailure(info) {
  const checked = info?.checked_at ? window.UI.stamp(info.checked_at * 1000) : null;
  return h('div', {className:'row'}, settingsText('p', {className:'meta', 'data-key':'update-unknown'},
    'Could not check for a newer version; ' + (checked ? 'last checked ' + checked : 'no check time recorded') + '.'),
    snapshot ? null : (() => { const b = button('Check again', 'outline', () => { updUi.info = null; updLoad(true); render(); }); b.dataset.key = 'update-check-again'; return b; })());
}
function aboutPanel() {
  if (settingsTab === 'about') updLoad();  // the check runs when the tab is open, not on every Settings page
  const info = updUi.info, have = info?.installed, newest = info?.newest, phase = updUi.phase;
  const updatedAt = updUi.completedAt || (state.auto_update_note?.state === 'updated' ? state.auto_update_note.at * 1000 : null);
  const line = (label, body) => h('div', {className:'card-row name-row'}, h('span', {className:'set-label'}, label), h('div', {className:'grow set-ctl'}, body));
  const steps = h('ol', {className:'upd-steps', 'data-key':'update-steps', 'aria-label':'Update steps'}, UPD_STEPS.map((name, i) => {
    const at = phase === 'done' ? 4 : phase === 'restarting' ? 2 : phase === 'running' ? 0 : -1;  // Downloading + Installing run as one step
    const state = i < at ? 'done' : (i === at || (at === 0 && i === 1)) && phase !== 'failed' ? 'now' : 'next';
    return h('li', {className:'upd-step ' + state, 'aria-current':state === 'now' ? 'step' : null}, (state === 'done' ? '✓ ' : '') + name);
  }));
  let body;
  if (phase === 'running' || phase === 'restarting') {
    body = [steps, settingsText('p', {className:'meta', role:'status', 'data-key':'update-note'}, 'Your helpers keep their work and carry on after the restart.')];
  } else if (phase === 'done') {
    const to = updUi.to ?? have?.release ?? have?.label;
    const text = updUi.from != null && to != null && updUi.from !== to ? 'Updated ' + (typeof updUi.from === 'number' ? updUi.from : String(updUi.from).replace(/^orch /, '')) + ' → ' + (typeof to === 'number' ? to : String(to).replace(/^orch /, '')) : 'Updated';
    body = [steps, settingsText('p', {className:'upd-done', role:'status', 'data-key':'update-done'}, text),
      info && !newest ? updateCheckFailure(info) : null,
      array(info?.changes).length ? h('ul', {className:'upd-changes', 'data-key':'update-changes'}, array(info.changes).map(c => settingsText('li', {}, c))) : null];
  } else if (phase === 'failed') {
    body = [settingsText('p', {className:'bad', role:'alert', 'data-key':'update-failed'}, 'The update did not finish: ' + clean(updUi.reason).replace(/[.\s]+$/, '') + '. orch is still the old version.'),
      snapshot ? null : updButton('Try again', 'update-retry', () => { updUi.phase = 'idle'; render(); })];
  } else if (!info) {
    body = aboutLoading('Checking for a newer version…', 1, 'update-loading');
  } else {
    const ready = info.update_available === true && newest;
    body = [
      !newest ? updateCheckFailure(info)
        : ready ? h('div', {className:'upd-ready'}, settingsText('strong', {}, updNum(newest.release) || newest.label), settingsText('span', {className:'meta'}, ' is ready to install'))
        : settingsText('p', {className:'meta', 'data-key':'update-current'}, 'You have the newest version.'),
      ready && array(info.changes).length ? h('div', {className:'stack', 'data-key':'update-changes'}, h('h3', {}, 'What changed'), h('ul', {className:'upd-changes'}, array(info.changes).map(c => settingsText('li', {}, c)))) : null,
      ready && !snapshot ? h('div', {className:'row'}, updButton('Update to ' + String(newest.release || newest.label).replace(/^orch /, ''), 'update-start', updStart),
        info.source ? settingsText('span', {className:'meta'}, 'From ' + info.source) : null) : null];
  }
  return h('div', {className:'stack', 'data-key':'settings-about'}, h('h2', {className:'set-sub'}, 'Version'), h('div', {className:'card'},
    line('Installed', h('div', {className:'stack'}, have?.label || info ? h('div', {className:'row'}, settingsText('strong', {'data-key':'update-installed', title:have?.label || null}, installedName(have, info)), buildLine(info, phase)?.[0]) : aboutLoading('Reading the installed version…', 2, 'update-installed'),
      updatedAt ? settingsText('p', {className:'meta', 'data-key':'update-installed-at'}, 'Updated ' + window.UI.stamp(updatedAt)) : null,
      ...(buildLine(info, phase) || []).slice(1))),
    line(phase === 'idle' || phase === 'failed' ? 'Newest' : 'Update', h('div', {className:'stack'}, body))),
    autoUpdateCard(info),
    dashRestartCard(),
    toolsCard(),
    snapshot || !meetingsOn() ? null : companionCard(),
    // About sits with the version (ORCH-89: it was under General)
    snapshot ? null : h('div', {className:'stack', 'data-key':'settings-about-orch'}, h('h2', {className:'set-sub'}, 'About'), h('div', {className:'card'},
      h('div', {className:'card-row name-row'}, h('span', {className:'set-label'}, 'Style guide'), h('div', {className:'grow set-ctl'}, h('a', {className:'btn outline sm', href:'/styleguide', target:'_blank', rel:'noopener', 'data-key':'settings-style-guide'}, 'Open the style guide'))))),
    debugCard());
}
// ---- Debug (ORCH-3592, owner picked draft A on ORCH-3572): the connection speed chip in the top bar. Kept for this
// browser only (speed.js keeps it in localStorage), so a phone or a teammate does not see it. Off measures nothing.
function debugCard() {
  const speed = window.OrchSpeed;
  if (!speed || snapshot) return null;
  const on = speed.on();
  // h(), not app.js's button(): the page tests load this file without app.js
  const sw = h('button', {type:'button', className:'switch', role:'switch', 'aria-checked':on, 'aria-label':'Show connection speed in the top bar', 'data-key':'settings-switch-speed'});
  sw.onclick = () => { speed.set(!speed.on()); render(); };
  return h('div', {className:'stack', 'data-key':'settings-debug'}, h('h2', {className:'set-sub'}, 'Debug'),
    h('div', {className:'card'}, h('div', {className:'card-row'},
      h('div', {className:'grow'}, settingsText('h3', {}, 'Show connection speed in the top bar'),
        settingsText('p', {}, 'Shows the delay to this workspace and how much data goes back and forth. Helps when pages feel slow.'),
        settingsText('p', {className:'meta'}, 'Only in this browser. Off: nothing is measured.')),
      h('span', {className:'switch-text', 'aria-hidden':'true'}, on ? 'On' : 'Off'), sw)));
}
// ---- Tools (ORCH-589): the helper tools and the other tools this workspace uses, newest version, what's new and
// one Update button each. Data: GET /api/tool-updates (orch keeps the answers 6 hours; Check now asks again).
// Update runs `orch tools update <name>` in the background; while it runs the card asks again every 3 seconds.
const toolUi = {data:null, loading:false, starting:null, reason:'', timer:null, clicked:new Set()};
function toolLoad(refresh = false) {
  if (toolUi.loading || (toolUi.data && !refresh)) return;
  toolUi.loading = true;
  fetch('/api/tool-updates' + (refresh === true ? '?refresh=1' : ''), {cache:'no-store'}).then(r => r.ok ? r.json() : null).catch(() => null).then(data => {
    toolUi.loading = false;
    if (data && typeof data === 'object' && Array.isArray(data.tools)) toolUi.data = data;
    else if (!toolUi.data || toolUi.data.failed) toolUi.data = {tools:[], failed:true};  // keep what was shown; else say it failed
    const running = toolUi.data.job?.status === 'running';
    // while an update runs, ask again every 3 s from orch's kept answers (no outside question each time)
    if (running || toolUi.starting) { clearTimeout(toolUi.timer); toolUi.timer = setTimeout(() => toolLoad('poll'), 3000); }
    if (!running && toolUi.data.job?.name === toolUi.starting) toolUi.starting = null;
    if (route().kind === 'settings') render();
  });
}
async function toolStart(name) {
  toolUi.starting = name; toolUi.clicked.add(name); toolUi.reason = ''; render();
  let res = null;
  try { res = await fetch('/api/act', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({op:'tools.update', args:{name}})}); } catch (e) { /* shown below */ }
  if (!res || res.status !== 202) { toolUi.starting = null; toolUi.reason = res ? window.DashHelpers.answerText(res.status, await res.text(), 'It did not start.').slice(0, 200) : 'It did not start.'; render(); return; }
  setTimeout(() => toolLoad('poll'), 1500);
}
function toolRow(t, job) {
  const running = (job?.status === 'running' && job.name === t.name) || toolUi.starting === t.name;
  const busy = job?.status === 'running' || !!toolUi.starting;  // one update at a time: the other buttons wait
  // the result of an update started from this page (an older one from another day is not news)
  const finished = job && job.name === t.name && toolUi.clicked.has(t.name) && (job.status === 'done' || job.status === 'failed') ? job : null;
  const notes = array(t.notes);
  const body = [
    h('div', {className:'row'}, t.update ? h('span', {className:'badge', 'data-key':'tool-ready'}, 'Update available')
        : settingsText('strong', {}, t.compare === 'current' ? 'Up to date' : t.installed ? 'Installed' : 'Version unknown'),
      settingsText('span', {className:'meta', 'data-key':'tool-installed'}, t.installed ? (t.update ? t.installed + ' \u2192 ' + t.newest : t.installed) : '')),
    t.update && notes.length ? h('div', {className:'stack', 'data-key':'tool-notes'}, notes.map(n => h('div', {className:'stack'},
      settingsText('h3', {}, 'What\u2019s new in ' + n.version),
      h('ul', {className:'upd-changes'}, array(n.lines).map(x => settingsText('li', {}, x))))),
      t.more || t.notes_url ? h('p', {className:'meta'}, t.more ? 'And ' + t.more + ' more. ' : '', t.notes_url ? h('a', {href:t.notes_url, target:'_blank', rel:'noopener noreferrer'}, 'All notes') : null) : null) : null,
    running ? settingsText('p', {className:'meta', role:'status', 'data-key':'tool-updating'}, 'Updating\u2026 You can leave this page.')
      : t.can_update && !snapshot && !busy ? h('div', {className:'row'}, (() => { const b = button('Update to ' + t.newest, 'outline sm', () => toolStart(t.name)); b.dataset.key = 'tool-update'; return b; })(),
        t.helper ? settingsText('span', {className:'meta'}, 'Helpers working now keep going; they use the new version from their next start.') : null)
      : t.update && t.manual ? settingsText('p', {className:'meta', 'data-key':'tool-manual'}, t.manual) : null,
    finished && !running ? settingsText('p', {className:finished.status === 'failed' ? 'bad' : 'upd-done', role:'status', 'data-key':'tool-result'}, finished.say || '') : null,
    t.error ? settingsText('p', {className:'meta', 'data-key':'tool-error'}, t.last_good_at && t.newest ? 'Could not check right now. This is from ' + fmtAgo(t.last_good_at) + '.' : 'Could not check for a newer version right now.') : null];
  return h('div', {className:'card-row name-row', 'data-key':'tool-' + t.name}, h('span', {className:'set-label'}, t.label), h('div', {className:'grow set-ctl'}, h('div', {className:'stack'}, body)));
}
function fmtAgo(at) { const ago = window.DashHelpers?.ago; const d = new Date(at); return ago && !isNaN(d) ? ago(at, Date.now()) : isNaN(d) ? String(at) : d.toLocaleString([], {dateStyle:'medium', timeStyle:'short'}); }
function toolsCard() {
  if (settingsTab === 'about') toolLoad();
  const data = toolUi.data, tools = array(data?.tools);
  if (data && !tools.length && !data.failed) return null;  // no tool orch can check here: nothing to show
  const checked = tools.map(t => t.checked_at).filter(Boolean).sort()[0];
  return h('div', {className:'stack', 'data-key':'settings-tools'}, h('h2', {className:'set-sub'}, 'Tools'),
    h('div', {className:'card'},
      !data ? h('div', {className:'card-row'}, h('div', {className:'grow'}, aboutLoading('Checking your tools for newer versions\u2026', 3, 'tools-loading')))
        : data.failed ? h('div', {className:'card-row'}, settingsText('p', {className:'meta', 'data-key':'tools-unknown'}, 'Could not check your tools right now.'))
        : tools.map(t => toolRow(t, data.job)),
      toolUi.reason ? h('div', {className:'card-row'}, settingsText('p', {className:'bad', role:'alert', 'data-key':'tools-failed'}, 'The update did not start: ' + clean(toolUi.reason))) : null,
      data && !snapshot ? h('div', {className:'card-row'}, h('div', {className:'row'},
        checked ? settingsText('span', {className:'meta', 'data-key':'tools-checked'}, 'Checked ' + fmtAgo(checked)) : null,
        (() => { const b = button(toolUi.loading ? 'Checking\u2026' : 'Check now', 'outline sm', () => { toolLoad(true); render(); }); b.dataset.key = 'tools-check'; b.disabled = toolUi.loading; return b; })())) : null));
}
// orch Companion (ORCH-1721): the Mac app that records calls for Meetings. Newest release and its download from
// GET /api/companion (orch asks GitHub at most every 6 hours); without an answer the button opens the release list.
// Shown only while the Personal add-on (it holds Meetings, which receives the recordings) is on (R1.1, ORCH-3408).
const meetingsOn = () => array(state.settings?.addons).some(a => a && a.name === 'personal' && a.active === true);
const compUi = {data:null, loading:false, at:0};
function companionLoad() {
  if (compUi.loading || (compUi.data && Date.now() - compUi.at < 600000)) return;  // asks again after 10 minutes
  compUi.loading = true; compUi.at = Date.now();
  fetch('/api/companion', {cache:'no-store'}).then(r => r.ok ? r.json() : null).catch(() => null).then(data => {
    compUi.loading = false;
    compUi.data = data && typeof data === 'object' ? data : {};
    if (route().kind === 'settings') render();
  });
}
function companionCard() {
  if (settingsTab === 'about') companionLoad();
  const d = compUi.data, ok = typeof d?.url === 'string' && /^https:\/\/github\.com\//.test(d.url) && typeof d.version === 'string';
  const page = typeof d?.page === 'string' && /^https:\/\/github\.com\//.test(d.page) ? d.page : 'https://github.com/severinlindenmann/orch/releases?q=companion';
  return h('div', {className:'stack', 'data-key':'settings-companion'}, h('h2', {className:'set-sub'}, 'orch Companion'),
    h('div', {className:'card'}, h('div', {className:'card-row'},
      h('div', {className:'grow'}, settingsText('p', {'data-key':'companion-what'}, 'Records your calls and adds them to Meetings. Opens when your Mac starts.'),
        settingsText('p', {className:'meta', 'data-key':'companion-version'}, !d ? 'Looking for the newest version\u2026' : ok ? 'Version ' + d.version + ' \u00b7 Mac only for now' : 'Mac only for now')),
      d ? h('a', {className:'btn outline sm', href:ok ? d.url : page, target:ok ? null : '_blank', rel:'noopener', 'data-key':'companion-download'}, ok ? 'Download for Mac' : 'See downloads') : null)));
}
// Update automatically (off until the person turns it on): one switch. A development build follows its own branch, said plainly.
function autoUpdateCard(info) {
  const auto = info?.auto;
  if (!auto || typeof auto.on !== 'boolean') return null;
  return h('div', {className:'card', 'data-key':'settings-auto-update'}, h('div', {className:'card-row'},
    h('div', {className:'grow'}, settingsText('h3', {}, 'Update automatically when a new release is out'),
      settingsText('p', {}, 'orch installs it by itself at a quiet moment, never while a helper is working, and shows on Home what changed.'),
      auto.branch ? settingsText('p', {className:'meta', 'data-key':'settings-auto-update-branch'}, 'This is a test version: it gets every new change as soon as it is ready, not only releases.') : null),
    h('span', {className:'switch-text', 'aria-hidden':'true'}, auto.on ? 'On' : 'Off'), h('button', {type:'button', className:'switch', role:'switch', 'aria-checked':auto.on, 'aria-label':'Update automatically when a new release is out', 'data-key':'settings-switch-auto-update', 'data-action':'auto-update-set', disabled:snapshot || settingsBusy.has('auto-update')})));
}
// Restart dashboard (ORCH-3781): one click runs `orch dashboard restart` detached (it also ends an old dashboard of
// this workspace that still holds the address). The page waits for a NEW run of the server (X-Orch-Boot) and opens
// again; after about a minute it says so, with Try again and the terminal command as the fallback.
const dashUi = {phase:'idle', reason:''};
const DASH_WAIT = {head:2500, pause:1500, tries:40};
function dashRestartCard() {
  if (snapshot) return null;
  const p = dashUi.phase;
  const started = typeof state.dashboard_started === 'number' ? state.dashboard_started * 1000 : null;
  const body = p === 'running'
    ? [h('p', {className:'row', 'data-key':'dashboard-restarting'}, h('span', {className:'spinner', 'aria-hidden':'true'}), settingsText('strong', {}, 'Restarting…')),
      settingsText('p', {className:'meta'}, 'About 10 seconds. This page opens again by itself. Your helpers keep their work.')]
    : p === 'failed'
      ? [h('div', {className:'banner attn', role:'alert', 'data-key':'dashboard-restart-failed'}, h('div', {className:'grow'},
        h('p', {}, settingsText('strong', {}, dashUi.reason || 'The dashboard did not start again.')),
        dashUi.reason ? null : settingsText('p', {}, 'An old copy of it is still running. Your helpers keep their work.'),
        h('p', {className:'meta'}, 'Try again. If it stays like this, the command ', h('code', {}, 'orch dashboard restart'), ' in a terminal on this computer fixes it.')))]
      : [h('p', {}, settingsText('strong', {}, 'Running'), started ? settingsText('span', {className:'meta', 'data-key':'dashboard-started'}, ' since ' + window.UI.stamp(started)) : null),
        settingsText('p', {}, 'Restart it when a page does not load or shows old things. Your helpers keep their work; people on this dashboard are away for a few seconds.')];
  // h(), not app.js's button(): the page tests load this file without app.js
  const b = h('button', {type:'button', className:'btn outline sm', 'data-key':'dashboard-restart', disabled:p === 'running'},
    p === 'running' ? 'Restarting…' : p === 'failed' ? 'Try again' : 'Restart dashboard');
  b.onclick = dashRestart;
  return h('div', {className:'card', 'data-key':'settings-dashboard-restart'}, h('div', {className:'card-row name-row'},
    h('span', {className:'set-label'}, 'Dashboard'), h('div', {className:'grow set-ctl', 'aria-live':'polite'}, body), b));
}
async function dashBack(boot) {
  const wait = ms => new Promise(done => setTimeout(done, ms));
  await wait(DASH_WAIT.head);
  for (let i = 0; i < DASH_WAIT.tries; i++) {
    if (i) await wait(DASH_WAIT.pause);
    try {
      const res = await fetch('/api/state?fresh=1', {cache:'no-store'});
      const now = res.headers?.get?.('X-Orch-Boot');  // any answer: a new run may ask for the sign-in first
      if (boot && now && now !== boot) return true;  // a new run answers; the old one answering means it did not stop yet
      if (!boot && i >= 3) return true;  // the page never knew its run: open again once the server answers
    } catch (_) { /* still restarting */ }
  }
  return false;
}
async function dashRestart() {
  if (dashUi.phase === 'running') return;
  const boot = window.orchBoot?.() || null;
  dashUi.phase = 'running'; dashUi.reason = ''; render();
  const loud = window.orchQuietFor ? window.orchQuietFor(DASH_WAIT.head + (DASH_WAIT.tries + 2) * DASH_WAIT.pause) : () => {};
  try {
    let res = null;
    try { res = await fetch('/api/act', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({op:'dashboard.restart', args:{}})}); } catch (_) { /* the server may already be stopping */ }
    if (res && res.status !== 202 && res.status !== 409) {  // 409: it already restarts (another tab): wait for it too
      dashUi.phase = 'failed';
      dashUi.reason = window.DashHelpers.answerText(res.status, await res.text(), 'It did not start.').slice(0, 200);
      render(); return;
    }
    if (await dashBack(boot)) { location.reload(); return; }
    dashUi.phase = 'failed'; render();
  } finally { loud(); }
}
async function autoUpdateSwitch() {
  if (settingsBusy.has('auto-update')) return;
  const on = updUi.info?.auto?.on !== true;
  const result = await settingsSend('update.auto', {on}, 'auto-update');
  if (result.ok) { if (updUi.info?.auto) updUi.info.auto.on = on; window.orch.toast(on ? 'orch now updates by itself.' : 'Automatic updates are off.', 'ok'); render(); }
}
// An agent that is started with a command: a small form that opens in the list; the command is shown before it is added.
function openAgentForm(control) {
  const slot = control.closest('[data-key="settings-add-slot"]');
  if (!slot || locks.has('settings-add-slot')) return;
  locks.add('settings-add-slot');
  const input = (tag, attrs = {}) => Object.assign(el(tag, 'input'), attrs);
  const nameIn = input('input', {type:'text', placeholder:'Name, e.g. report-tool', maxLength:32});
  const cmdIn = input('input', {type:'text', placeholder:'report-tool --task {prompt}'});
  const via = input('select');
  via.append(new Option('The task goes in as an argument', 'arg'), new Option('The task goes in on stdin', 'stdin'));
  const err = el('p', 'bad'); err.setAttribute('role', 'alert');
  const row = (label, control, hint) => { const l = el('label', '', label); l.append(control); if (hint) { const t = el('span', 'hint', hint); t.setAttribute('aria-hidden', 'true'); t.id = 'hint-' + label.toLowerCase().replace(/\W+/g, '-'); control.setAttribute('aria-describedby', t.id); l.append(t); } return l; };
  const form = el('div', 'add-form');
  const preview = el('div', 'cmd-preview');
  preview.hidden = true;
  const cancel = () => { locks.delete('settings-add-slot'); render(); };
  const back = button('Back', 'ghost sm', () => { preview.hidden = true; fields.hidden = false; });
  const fields = el('div', 'add-form');
  fields.append(row('Name', nameIn, '2–32 characters: lowercase letters, numbers or hyphens, a letter first.'), row('Command', cmdIn, 'Type the command you use to start your tool. {prompt} is where the ticket text goes.'), row('How the task goes in', via), err);
  const next = button('Save', 'primary sm', () => {
    const draft = {name:nameIn.value.trim(), command:cmdIn.value, prompt_via:via.value};
    err.textContent = !/^[a-z][a-z0-9-]{1,31}$/.test(draft.name) ? 'Name: 2–32 characters, a lowercase letter first, then lowercase letters, numbers or hyphens.'
      : !draft.command.trim() || /[\r\n\u2028\u2029]/.test(draft.command) || Array.from(draft.command).length > 500 ? 'Enter a command on one line, up to 500 characters.' : '';
    if (err.textContent) return;
    fields.hidden = true;
    preview.hidden = false;
    preview.replaceChildren(el('p', 'meta', 'orch will run this for each ticket:'), settingsText('pre', {className:'cmd-preview mono preserve-lines'}, draft.command),
      (() => { const a = el('div', 'acts'); a.append(back, button('Add helper', 'primary sm', async () => {
        const args = {name:draft.name, command:draft.command};
        if (draft.prompt_via === 'stdin') args.prompt_via = 'stdin';
        const result = await settingsSend('config.agent.add', args, 'add');
        if (!result.ok) { preview.hidden = true; fields.hidden = false; err.textContent = result.text; return; }
        await settingsSend('config.agent', {name:draft.name}, 'agent');
        window.orch.toast(draft.name + ' added and set as the default.', 'ok');
        cancel();
      })); return a; })());
  });
  const acts = el('div', 'acts');
  acts.append(button('Cancel', 'ghost sm', cancel), next);
  fields.append(acts);
  form.append(fields, preview);
  slot.replaceChildren(form);
  nameIn.focus();
}
// The catalogue ("Add add-ons": pick several, one run) is pages/addon-add.js (ORCH-1739).
function settingsConfirm(title, text, cls, label, send, tone = 'primary') {
  const {d, actions} = dialog(title, 'dialog', 'settings-other');
  d.querySelector('h2').textContent = title;
  const confirm = h('button', {type:'button', className:'btn ' + tone}, label);
  let pending = false;
  d.addEventListener('cancel', event => { if (pending) event.preventDefault(); });
  confirm.addEventListener('click', async () => {
    if (pending) return;
    pending = true;
    actions.querySelectorAll('button').forEach(control => { control.disabled = true; });
    const then = await send();
    await window.orch.close(d);
    if (typeof then === 'function') then();  // a toast after the window is gone (a toast inside it would go with it)
  });
  actions.append(confirm);
  const [lead, ...rest] = String(text).split('\n');
  if (rest.length && cls === 'preserve-lines') {
    // one plain sentence first; the technical lines (version, command, where data is kept) behind a small click
    d.append(settingsText('p', {}, lead), h('details', {className:'meta'}, settingsText('summary', {}, 'Details'), settingsText('pre', {className:cls + ' consent-details'}, rest.join('\n'))), actions);
  } else d.append(settingsText('pre', {className:cls}, text), actions);
  window.orch.open(d);
}
async function settingsSend(op, args, key, run) {
  settingsBusy.add(key);
  render();
  const result = await (run ? run(op, args) : act(op, args));
  settingsBusy.delete(key);
  if (!result.ok) window.orch.toast(result.text, 'error');
  else if (op === 'addon.set') window.orch.toast(args.on ? 'Turned on.' : 'Turned off.', 'ok');
  render();
  addonCatchUp();
  return result;
}
// The review step: the control opens the panel and the keyboard moves into it; Cancel or Escape closes it and the
// keyboard goes back to the control; the panel's first button runs the same action the control ran before.
const settingsReviewFocus = key => { if (key) document.querySelector('[data-key="' + key + '"]')?.focus(); };
function settingsReviewOpen(id, control) {
  if (snapshot || control.disabled || !SETTINGS_REVIEW_BUSY[id]) return;
  settingsReview = id;
  settingsReviewFrom = control.dataset.key || null;
  render();
  settingsReviewFocus('settings-review-' + id);
}
function settingsReviewClose() {
  const from = settingsReviewFrom;
  settingsReview = null; settingsReviewFrom = null;
  render();
  settingsReviewFocus(from);
}
async function settingsReviewRun() {
  const id = settingsReview, from = settingsReviewFrom, settings = state.settings || {};
  if (!id || snapshot || settingsBusy.has(SETTINGS_REVIEW_BUSY[id])) return;
  settingsReview = null; settingsReviewFrom = null;
  if (id === 'share') {
    const on = settings.share !== true;
    const result = await settingsSend('share.set', {on}, 'share');
    if (result.ok) window.orch.toast(on ? 'Shared. Your team can now see this workspace.' : 'Not shared any more.', 'ok');
  } else if (id === 'copies-switch') await settingsSend('copies.set', {mode:copiesModeOf(settings) === 'off' ? 'together' : 'off'}, 'copies');
  else await settingsSend('copies.clean', {}, 'copies-clean');
  settingsReviewFocus(from);
}

const addonViews = Object.create(null), addonBusy = new Set();
// ORCH-3614: the page of a long list the add-on keeps (list `page`), per add-on; the view of page k is asked for alone
const addonPageAt = Object.create(null);
const addonPageOf = view => { const b = (view?.blocks || []).find(x => x && x.type === 'list' && x.page && Number.isInteger(x.page.at)); return b ? b.page.at : 1; };
// ORCH-5505: how many pages of an add-on's long list a shared copy holds (1 to n, no hole); null on the live dashboard
function copyPagesHeld(id) {
  if (!snapshot) return null;
  const later = state.view_pages?.[id] || {};
  let n = 1;
  while (later[n + 1]) n++;
  return n;
}
let addonTimer, activeAddon = null;
// The server answers at once with what it has and says `old` while it reads anew: ask again after OLD_AGAIN ms, a
// few times at most (a read can take longer than one wait), instead of showing old data until the next 15 s look.
const addonOldAsks = Object.create(null), OLD_AGAIN = 2000, OLD_TRIES = 3;
function askAgainIfOld(id) {
  if (!addonViews[id]?.old) { delete addonOldAsks[id]; return; }
  if (shownAddon() !== id || (addonOldAsks[id] || 0) >= OLD_TRIES) return;
  addonOldAsks[id] = (addonOldAsks[id] || 0) + 1;
  setTimeout(() => { if (shownAddon() === id && document.visibilityState !== 'hidden') loadAddon(id); }, OLD_AGAIN);
}
// The label comes from the add-on's own manifest; `panel` is a capability the manifest declares (repeats | links | phone).
const panelOf = id => addons().find(a => a.name === id)?.dashboard?.panel || null;
const addonLabel = a => a?.dashboard?.label || a?.label || a?.name || 'Add-on';
// A page served by the add-on's background service: while that service is stopped the page shows why and a Start
// button (addon.start, like Start now in the catalogue) instead of the proxy's bare "not found".
function pageStopped(r) {
  const notice = stoppedNotice(r.id);
  if (!notice) return null;
  const a = addons().find(a => a.name === r.id);
  // D5 (26 Nov): the page keeps its name; one notice under it says what happened, what still works, one green button.
  return fragment(heading(addonTitle(a), a?.dashboard?.subtitle || '', {settings:addonSettingsHref(r.id)}), notice);
}
// The same notice on a page drawn from a view, above what it last knew (ORCH-5049). `view`: like Home, one that is off
// on purpose (idle) has not stopped.
function stoppedNotice(id, view = false) {
  const svc = array(state?.services).filter(s => s && s.addon === id);
  if (snapshot || !svc.length || svc.some(s => s.running === true || (view && s.idle))) return null;
  const label = addonLabel(addons().find(a => a.name === id));
  const fresh = svc.every(s => s.last_seen === null);  // ORCH-4912: just turned on, never ran here: nothing stopped
  return pageNotice({what:label + (fresh ? ' is not started yet.' : ' has stopped.'), still:fresh ? 'Your tickets and everything else work without it.' : 'Its work waits. Your tickets and everything else still work.', dataKey:'page-stopped',
    action:h('button', {type:'button', className:'btn primary sm', 'data-action':'start', 'data-name':id, 'data-key':'page-start'}, 'Start ' + label)});
}
// D5 (26 Nov): the one notice, from the master (UI.pageNotice): what happened, what still works, one button.
function pageNotice({what, still = '', action = null, tone = 'attn', dataKey = null}) {
  if (window.UI?.pageNotice) return window.UI.pageNotice({what, still, action, tone, dataKey});
  return h('div', {className:'banner page-notice ' + (tone === 'error' ? 'error' : 'attn'), role:'status', ...(dataKey ? {'data-key':dataKey} : {})}, h('p', {className:'grow'}, h('strong', {}, what), still ? ' ' + still : ''), action);
}
// Every add-on page runs sandboxed: its own origin is opaque, so a script in it can never read this page's
// secret or reach into this page (ORCH-186). One orch ships acts with a pass for that add-on only, handed over in
// the frame address's fragment (kit/frame.js takes it out at once); one orch did not ship gets no pass.
const SHIPPED_SANDBOX = 'allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox allow-downloads';
const framePasses = new Map(), framePassAsks = new Map(), framePassFailed = new Map(), frameFresh = new Map();
const framePassTimers = new Map();  // add-on -> the one retry waiting for its pause to end (ORCH-4802)
let frameGen = 0;  // a dashboard restart (framesForget) ends every pass ask still under way: its answer is the old run's
// The server ends a pass after its life (`life` seconds, framepass.py LIFE): one kept longer is asked for again
// before a page opens with it, so its first call never answers 401 (ORCH-1004). The frame on screen keeps its pass
// (a new one would load it again); when that one ends, its next call answers 401 and the frame asks for new ones.
function framePass(name) {
  const kept = framePasses.get(name);
  if (kept && (Date.now() < kept.until || frameShown()?.getAttribute('src')?.includes('#orch-frame=' + kept.pass + '&'))) return kept;
  if (kept) framePasses.delete(name);
  if (framePassAsks.has(name) || Date.now() - (framePassFailed.get(name) || 0) < 10000) return null;  // the pause after a refused or lost ask
  const asked = Date.now(), gen = frameGen;  // the server's clock for the pass starts before its answer arrives
  const ask = fetch('/api/frame-pass', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({addon:name})})
    .then(r => r.ok ? r.json() : null)
    .then(j => {
      if (gen !== frameGen) return;
      // used up to 60 s before the server ends it (half its life when that is short)
      const life = Number.isFinite(j?.life) && j.life > 0 ? j.life : 900, keep = Math.max(life / 2, life - 60);
      if (j && typeof j.pass === 'string' && typeof j.file === 'string') framePasses.set(name, {pass:j.pass, file:j.file, chan:frameChanNew(), until:asked + keep * 1000});
      else framePassFailed.set(name, Date.now());
    })
    .catch(() => { if (gen === frameGen) framePassFailed.set(name, Date.now()); })
    .finally(() => {
      if (framePassAsks.get(name) === ask) framePassAsks.delete(name);
      if (gen !== frameGen) return;
      // a refused ask draws the page too (it says so), and once more after the pause, which asks again: one retry per
      // add-on, and only while its page is still the one on screen
      clearTimeout(framePassTimers.get(name)); framePassTimers.delete(name);
      if (framePasses.has(name)) framePassFailed.delete(name);
      else framePassTimers.set(name, setTimeout(() => {
        framePassTimers.delete(name);
        const r = route();
        if (framePassFailed.has(name) && r.kind === 'page' && r.id === name) render();
      }, 10100));
      render();
    });
  framePassAsks.set(name, ask);
  return null;
}
// A per-frame code the page's messages must carry: a document that is navigated into the frame (not the add-on's
// own page, which got it in its address) cannot drive the dashboard (ORCH-186 review M1).
function frameChanNew() { const b = new Uint8Array(16); crypto.getRandomValues(b); return Array.from(b, x => x.toString(16).padStart(2, '0')).join(''); }
globalThis.orchFrameChan = () => { const r = route(); return r.kind === 'page' ? framePasses.get(r.id)?.chan || null : null; };
// Passes go only to the add-on's own page (its start page and its own places such as t/<id>), never to one of
// its files, pictures, answers or ticket pages (api/, page/, kit/, web/, or any name with a dot): those can carry
// content an agent made (ORCH-186 review H1).
const frameEntry = path => /^[A-Za-z0-9_\/-]{0,300}$/.test(path) && !/^(api|page|kit|web)(\/|$)/i.test(path) && !path.includes('//');
// The shown page moved inside itself (frame-at, ORCH-241): while the address is the one it moved to, the frame keeps
// the address it was opened with, so drawing the page again never reloads it. {id, hash, pass, src}
// Only while that same frame is still on screen: a new frame (back from another page) opens at the address's place.
let frameKeep = null;
const frameShown = () => document.querySelector('iframe.embed[data-key="embed"]');
// The shown add-on page takes the keyboard once it has loaded, so its own keys (such as 1 to 4) work without a click
// first (ORCH-465); never while the person types in a field of the dashboard or a dialog is open.
function frameTakesKeys(frame, doc = document) {
  const a = doc.activeElement;
  if (!frame.isConnected || doc.querySelector('dialog[open]')) return false;
  if (a && a !== doc.body && a !== frame && a.matches?.('input,textarea,select,[contenteditable],[contenteditable] *')) return false;
  frame.focus({preventScroll:true});
  return true;
}
function pageFrame(r) {
  const stopped = pageStopped(r);
  if (stopped) return stopped;
  const shipped = !!addons().find(a => a.name === r.id)?.shipped, base = '/addon/' + r.id + '/' + r.path;
  const entry = shipped && frameEntry(r.path), p = entry ? framePass(r.id) : null;
  if (entry && !p) {
    if (framePassFailed.has(r.id)) return framePassNotice(r.id);
    return frameWait(r);
  }
  const kept = entry && frameKeep && frameKeep.id === r.id && frameKeep.hash === r.hash && frameKeep.pass === p.pass && frameShown()?.getAttribute('src') === frameKeep.src ? frameKeep.src : null;
  if (!kept) frameKeep = null;
  const src = kept || (entry ? base + '#orch-frame=' + p.pass + '&orch-file=' + p.file + '&orch-chan=' + p.chan + (r.inner ? '&' + r.inner : '') : base + (r.inner ? '#' + r.inner : ''));
  const frame = h('iframe', {className:'embed' + (shellAddons.has(r.id) ? ' embed-shell' : ''), 'data-key':'embed', src, title:addonLabel(addons().find(a => a.name === r.id)), allow:'fullscreen', sandbox:shipped ? SHIPPED_SANDBOX : 'allow-scripts'});  // allow alone: both log a warning (ORCH-186)
  frame.addEventListener('load', () => frameTakesKeys(frame));
  // A skeleton shows until the add-on page has painted, then goes (no blank frame on add-on switch).
  const skeleton = framesLoaded.has(src) ? null : frameWait(r);
  if (skeleton) { frame.classList.add('embed-loading'); frame.addEventListener('load', () => framePainted(frame, src), {once:true}); frameSlow(frame, src); }
  return fragment(frameSlowNotice(r, src), skeleton, frame);
}
// ORCH-4802: while a framed page loads, its name stands where the page's own head will (grey bars below it), so the
// page never looks like another one. The name only: each page writes its own line under it.
function frameWait(r) {
  return h('div', {className:'stack', 'data-key':'embed-skeleton'}, heading(addonLabel(addons().find(a => a.name === r.id)), ''), skeletonFor('section'));
}
// ORCH-4802: no pass, no page: say it instead of grey bars that never end.
function framePassNotice(name) {
  const again = button('Try again', 'primary sm', () => { framePassFailed.delete(name); render(); });
  again.dataset.key = 'frame-pass-retry';
  return fragment(pageNotice({tone:'error', what:'Can’t show ' + addonLabel(addons().find(a => a.name === name)) + ' right now.', still:'It did not answer. Nothing here was changed.', action:again, dataKey:'frame-pass-failed'}));
}
// D5 (26 Nov): a page that takes too long says so in the one notice, with Try again, instead of grey bars that never end.
// Drawn by pageFrame itself (so a redraw keeps it) once the frame for that address has loaded for FRAME_SLOW_MS without luck.
const FRAME_SLOW_MS = 10000, framesSlow = new Set();
function frameSlow(frame, src) {
  setTimeout(() => {
    if (!frame.isConnected || !frame.classList.contains('embed-loading') || framesLoaded.has(src)) return;
    framesSlow.add(src); render();
  }, FRAME_SLOW_MS);
  frame.addEventListener('load', () => { if (framesSlow.delete(src)) render(); }, {once:true});
}
// ORCH-3772: said by the calm word in the top bar (click: try again), never a notice that pushes the page down.
function frameSlowNotice(r, src) {
  const label = addonLabel(addons().find(a => a.name === r.id));
  slowNote('page:' + r.hash, framesSlow.has(src) ? {word:label + ' is slow', title:label + ' is taking longer than usual. Your tickets and everything else still work.',
    again:() => { framesSlow.delete(src); frameShown()?.remove(); render(); }} : null);
  return null;
}
// The shown shipped add-on page asks to open another of its places (a link, or a fresh pass after a reload or an
// expired one): the dashboard opens it, so the new page gets a pass. A link to the dashboard's own page moves it.
// A move inside the page itself (frame-at) only changes the address: the frame is not loaded again.
globalThis.addEventListener?.('message', e => {
  const d = e.data, r = route();
  if (snapshot || e.origin !== 'null' || !d || !['frame-go', 'frame-top', 'frame-at'].includes(d.orch) || r.kind !== 'page') return;
  const frame = document.querySelector('iframe.embed[data-key="embed"]');
  if (!frame || e.source !== frame.contentWindow || !addons().find(a => a.name === r.id)?.shipped) return;
  const hash = typeof d.hash === 'string' && /^[A-Za-z0-9_\/-]{0,200}$/.test(d.hash) ? d.hash : null;
  if (hash === null) return;
  if (d.orch === 'frame-top') { if (hash && d.chan && d.chan === globalThis.orchFrameChan()) location.hash = '#' + hash; return; }
  const prefix = '/addon/' + r.id + '/', rel = typeof d.path === 'string' && d.path.startsWith(prefix) ? d.path.slice(prefix.length) : null;
  if (rel === null || rel.startsWith('/') || !frameEntry(rel)) return;  // only the add-on's own page gets opened with a pass
  if (d.orch === 'frame-at') {  // only the page that had the code, and only a place on the page that is shown
    if (!d.chan || d.chan !== globalThis.orchFrameChan() || rel !== r.path) return;
    const at = '#addon/' + r.id + (rel ? '/' + rel : '') + (hash ? '#' + hash : '');
    if (location.hash === at) return;
    const src = frame.getAttribute('src') || '';
    try { followAddress(at); } catch (_) { return; }  // the browser may refuse many address changes in a row
    frameKeep = {id:r.id, hash:at, pass:/#orch-frame=([A-Za-z0-9_-]+)&/.exec(src)?.[1] || null, src};  // the pass the frame really has
    return;
  }
  if (d.fresh && d.chan && d.chan === globalThis.orchFrameChan()) {  // new passes only for the page that had the code
    if (Date.now() - (frameFresh.get(r.id) || 0) < 5000) return;
    frameFresh.set(r.id, Date.now()); framePasses.delete(r.id);
  }
  const next = '#addon/' + r.id + (rel ? '/' + rel : '') + (hash ? '#' + hash : '');
  if (location.hash !== next) location.hash = next;
  else render();
});
const framesLoaded = new Set();
// The shown frame got the dashboard's starting page (its add-on's service is restarting after an add-on was added or
// removed, ORCH-1055): open a new frame in a moment. Only this page can: a reload from inside the sandboxed frame is
// cross-site and refused. A new element, as the same address with its #pass would not load again. Meanwhile the
// page's skeleton shows (the starting page itself is empty). At most FRAME_RETRIES times per address within 5
// minutes; after that the skeleton stays until the person opens the page again.
const FRAME_RETRY_MS = 2000, FRAME_RETRIES = 30, frameRetries = new Map(), frameRetrying = new WeakSet();
// The frame loaded: the skeleton goes. Not for the starting page: its message comes before its load, and without the
// skeleton its empty document is a white area until the next try (ORCH-5477).
function framePainted(frame, src) {
  if (frameRetrying.has(frame)) return;
  framesLoaded.add(src);
  document.querySelectorAll('[data-key="embed-skeleton"]').forEach(n => n.remove());
  frame.classList.remove('embed-loading');
}
globalThis.addEventListener?.('message', e => {
  const frame = frameShown(), r = route();
  if (snapshot || e.origin !== 'null' || e.data?.orch !== 'frame-starting' || r.kind !== 'page' || !frame || e.source !== frame.contentWindow) return;
  if (frameRetrying.has(frame)) return;  // already opening it again
  const was = frameRetries.get(r.hash), fresh = !was || Date.now() - was.since > 5 * 60000;  // a later restart counts anew
  const n = fresh ? 1 : was.n + 1;
  if (n > FRAME_RETRIES) return;
  frameRetries.set(r.hash, {n, since:fresh ? Date.now() : was.since});
  const src = frame.getAttribute('src') || '';
  framesLoaded.delete(src);  // the starting page was no load of the add-on page: the new frame gets its skeleton
  if (!document.querySelector('[data-key="embed-skeleton"]')) {
    frame.before(frameWait(r));
  }
  frame.classList.add('embed-loading');
  frameRetrying.add(frame);
  setTimeout(() => {
    if (!frame.isConnected || frameShown() !== frame || route().hash !== r.hash) return;  // the person moved on
    document.querySelectorAll('[data-key="embed-skeleton"]').forEach(n => n.remove());
    frame.replaceWith(pageFrame(route()));
  }, FRAME_RETRY_MS);
});
// The dashboard restarted (app.js noteBoot): its passes are gone. Forget ours and the shown frame itself, so the
// next drawing asks for a new pass and loads the add-on page anew: also one that failed while the dashboard was down
// (its calls refused), which would wait for its own next refresh. A new element: a new #pass alone loads nothing.
function framesForget() {
  frameGen++; framePassAsks.clear();
  framePasses.clear(); framePassFailed.clear(); frameFresh.clear(); frameRetries.clear(); frameKeep = null;
  framePassTimers.forEach(t => clearTimeout(t)); framePassTimers.clear();
  frameShown()?.remove();
}
// A page that is the dashboard's own shell (three columns, no header) says so once; its frame then fills the page.
const shellAddons = new Set();
globalThis.addEventListener?.('message', event => {
  const ours = event.origin === location.origin || (event.origin === 'null' && !!event.data?.chan && event.data.chan === globalThis.orchFrameChan() && [...document.querySelectorAll('iframe.embed')].some(f => f.contentWindow === event.source));
  const name = ours && event.data?.orch === 'embed-shell' && /^\/addon\/([a-z][a-z0-9-]{1,31})\//.exec(String(event.data.path || ''))?.[1];
  if (!name || shellAddons.has(name)) return;
  shellAddons.add(name);
  document.querySelectorAll('iframe.embed').forEach(f => { if ((f.getAttribute('src') || '').startsWith('/addon/' + name + '/')) f.classList.add('embed-shell'); });
});
const addonHost = id => h('div', {id:'addon-body', className:'stack', 'data-name':id});
// Sharing not connected yet (ORCH-2170, RP2): the admin's whole text is pasted on the add-on's own page and Connect
// runs its connect from that text (the core finds the connect line). The view asks for it with its Connect button.
const linkUi = {text:'', busy:false, error:''};
const linkNeedsConnect = id => isPublish(id) && !snapshot && addonViews[id]?.view?.header?.button?.action?.op === 'link.connect';
function linkPaste(id) {
  const a = addons().find(a => a.name === id);
  const input = h('textarea', {rows:4, className:'input', 'data-native':'link-text', 'data-key':'link-connect-text', 'aria-label':'Text from your admin', placeholder:'Paste the whole text here. It starts with “Connect this workspace…”', autocomplete:'off', spellcheck:'false', disabled:linkUi.busy});
  input.value = linkUi.text;
  return h('section', {className:'card pad stack-sm', 'data-key':'link-connect'},
    settingsText('h2', {}, 'Connect ' + addonTitle(a)),
    settingsText('p', {className:'meta'}, 'Your admin gives you a short text. Paste all of it here, then share a file.'),
    input,
    linkUi.error ? settingsText('p', {className:'meta', role:'alert', 'data-key':'link-connect-error'}, linkUi.error) : null,
    h('div', {className:'row'}, h('button', {type:'button', className:'btn sm primary', 'data-native':'link-connect', 'data-key':'link-connect-button', disabled:linkUi.busy}, linkUi.busy ? 'Connecting…' : 'Connect')));
}
async function linkConnect(id) {
  const text = linkUi.text.trim();
  if (linkUi.busy || !id) return;
  linkUi.error = text ? '' : 'Paste the text from your admin first.';
  linkUi.busy = !!text;
  paintAddon(id);
  if (!text) return;
  const result = await act('link.connect', {text});
  linkUi.busy = false;
  if (!result.ok) { linkUi.error = result.text || 'That did not work. Copy the whole text from your admin again and paste it here.'; paintAddon(id); return; }
  linkUi.text = '';
  window.orch.toast('Connected. You can share a file now.', 'ok');
  await loadAddon(id);
}
// Shared-link controls belong to the built-in sharing add-on only: a `panel` in some other add-on's manifest never earns them.
const isPublish = id => { const a = addons().find(a => a.name === id); return !!a && a.name === 'publish' && a.shipped === true; };
const sharingOn = () => addons().some(a => a.active !== false && isPublish(a.name));
const addonTitle = a => a?.dashboard?.title || addonLabel(a);
// The add-on's part of Settings (the Settings button in its page top), or null where this browser has no Settings.
// D6 (26 Nov): an add-on's one Settings button (heading's `settings`, the master UI.settingsButton through UI.pageTop)
// opens that add-on's part of Settings; its Back returns here (settingsBack, set when the address changes).
const addonSettingsHref = id => snapshot || !id || id === 'dashboard' || !state?.settings || !array(state.settings.addons).some(a => a && a.name === id) ? null : addonSettingsPlace(id);
// The add-on's own page heading (manifest `title`/`subtitle`) with what its view puts at the right: a status pill, a
// quiet link and/or one primary button (view `header`). Redrawn when the view arrives.
function addonHeaderNodes(id) {
  const header = addonViews[id]?.view?.header;
  if (!header || snapshot) return [];
  const out = [];  // the view's status is the heading's one status line (addonStatusLine), not a pill here (ORCH-3903)
  const to = header.link && !noticeTakesLink(addonViews[id].view) ? OrchBlocks.appHash(header.link.to) : null;
  if (to) out.push(h('a', {className:'btn ghost sm', href:to}, clean(header.link.label)));
  const op = header.button?.action?.op;
  if (op === 'link.share' && isPublish(id)) out.push(h('button', {type:'button', className:'btn primary sm', 'data-native':'link-share'}, 'Share a file'));
  else if (op === 'addon.refresh') out.push(h('button', {type:'button', className:'btn outline sm', 'data-action':'retry-addon'}, clean(header.button.label)));
  return out;
}
// ORCH-3903 (owner picked A): every add-on page starts with one header: its name, ONE status line (what it does, then
// the status its view gives: "Runs tickets on a schedule · 3 on, 1 paused"), Settings, its one filled button. The status
// part is redrawn in place when the view arrives (paintAddon), so the heading never jumps.
const ADDON_DOT = {good:'ok', ok:'ok', warn:'warn', warning:'warn', paused:'warn', needs:'warn', bad:'err', error:'err', danger:'err', working:'work'};
function addonStatusDot(tone) { return ADDON_DOT[tone] || ''; }
function addonStatusLine(head, id) {
  const status = snapshot ? null : addonViews[id]?.view?.header?.status;
  const label = clean(status?.label || '');
  // the old pill's tone stays as a kit dot before the words: good green, warning amber, error red; neutral none
  const tone = addonStatusDot(status?.tone);
  const text = head?.querySelector?.('.page-top-text') || head?.firstElementChild;
  if (!text) return head;
  let line = text.querySelector(':scope > p.muted'), span = line?.querySelector('[data-key="addon-status"]');
  if (!label) { if (span) { span.remove(); if (!line.textContent.trim()) line.remove(); } return head; }
  if (!line) { line = h('p', {className:'muted'}); text.append(line); }
  const lead = [...line.childNodes].filter(n => n !== span).map(n => n.textContent).join('').trim();
  if (!span) { span = h('span', {'data-key':'addon-status', role:'status'}); line.append(span); }
  span.dataset.tone = tone || 'neutral';
  span.replaceChildren(lead ? ' · ' : '', ...(tone ? [h('span', {className:'dot-' + tone, 'aria-hidden':'true'}), ' '] : []), label);
  return head;
}
const syncNative = () => !snapshot && array(state.settings?.addons).some(a => a.name === SYNC && a.active);
function addonTab(id) {
  // Sync is changed on its own page: the same card as in Settings, no trip to another page.
  if (id === SYNC && syncNative()) {
    const a = addons().find(a => a.name === id);
    // W-058d: the page says where the copy goes and when it last worked; the choice is edited on its Settings page
    if (!syncUi.card && !syncUi.loading && !syncUi.timer) queueMicrotask(syncLoad);
    const waiting = syncUi.card ? null : syncUi.failed
      ? pageNotice({tone:'error', what:'Can’t read the backup setting right now.', still:'Nothing was changed.', action:(() => { const b = button('Try again', 'primary sm', () => { syncUi.failed = false; render(); return syncLoad(); }); b.dataset.key = 'sync-unread-retry'; return b; })(), dataKey:'sync-unread'})
      : h('p', {className:'meta', role:'status', 'data-key':'sync-unread'}, 'Reading the backup setting…');
    return fragment(heading(addonTitle(a), a?.dashboard?.subtitle || '', {settings:addonSettingsHref(id)}), h('div', {className:'settings stack', 'data-key':'sync-page'}, h('div', {className:'stack'}, waiting, syncInfoLine(syncUi.card), copyPageProblem(syncUi.card), syncInfo(syncUi.card), syncPageNeeds(syncUi.card))));
  }
  // The Browser page (panel "browser", ORCH-1494): every helper's browser, drawn here (pages/livebrowse.js).
  if (panelOf(id) === 'browser' && typeof browserListPage === 'function') return browserListPage(addons().find(a => a.name === id));
  // The add-on that repeats tickets has a page of its own (its heading is its menu name): its main button sits in the heading.
  // One top for every page (D1, ORCH-2282): Settings first on the right (this add-on's part of Settings), then the
  // view's own status and link, the one filled button last.
  const a = addons().find(a => a.name === id), slot = h('div', {id:'addon-header', className:'row'}, addonHeaderNodes(id));
  const settings = addonSettingsHref(id);
  if (panelOf(id) === 'repeats') {
    const add = snapshot ? null : h('button', {type:'button', className:'btn primary sm', 'data-native':'repeat'}, iconEl('plus'), 'New repeat');
    if (add) add.onclick = () => repeatsDialog(null, id);
    return fragment(addonStatusLine(heading(addonTitle(a), a?.dashboard?.subtitle || 'Repeat work on a plan you choose.', {settings, actions:h('div', {className:'row'}, slot, add)}), id),
      typeof ownerRepeatsNote === 'function' ? ownerRepeatsNote() : null, addonHost(id));
  }
  return fragment(addonStatusLine(heading(addonTitle(a), a?.dashboard?.subtitle || '', {settings, actions:slot}), id), addonHost(id));
}
// The add-on whose blocks view is on screen: its own tab.
function shownAddon() {
  const r = route();
  return r.kind === 'addon' && !(r.id === SYNC && syncNative()) && panelOf(r.id) !== 'browser' ? r.id : null;
}
// The address names a tab like its label: Helper is #settings/helper, Relay is #settings/contacts.
const SETTINGS_TAB_ADDRESS = {agent:'helper', phone:'contacts'};
// Choosing a Settings tab stays on Settings: the address becomes #settings/<tab> (one history entry, so Back returns to the tab before).
function settingsGo(tab) {
  settingsTab = tab;
  settingsAddon = null;
  settingsReview = null;
  if (location.hash !== '#settings/' + (SETTINGS_TAB_ADDRESS[tab] || tab)) history.pushState(null, '', '#settings/' + (SETTINGS_TAB_ADDRESS[tab] || tab));
  render();
}
function addonBody(a, res) {
  if (!res) return fragment(skeletonFor('section'));
  const retry = snapshot ? null : h('button', {type:'button', className:'btn primary sm', 'data-action':'retry-addon'}, 'Try again');
  // D5: one notice under the page name, the same look everywhere; the page keeps what it can still show.
  if (res.state === 'error' || !res.view) return fragment(pageNotice({tone:'error', what:'Can’t show ' + addonLabel(a) + ' right now.', still:clean(res.message || 'It did not answer.') + ' Nothing here was changed.', action:retry, dataKey:'addon-error'}));
  // ORCH-3772: late is the calm word in the top bar (click: try again); the page keeps what it shows and does not move.
  slowNote('page:' + location.hash, res.state === 'stale' && !snapshot ? {word:addonLabel(a) + ' is slow', title:'What you see is from ' + time(res.as_of) + '.' + (res.message ? ' ' + clean(res.message) : ''),
    again:() => loadAddon(a.name, true)} : null);
  // One notice: while its background work has stopped that is the one, unless the view offers its own Start.
  const stopped = res.view.button?.action?.op === 'addon.start' && res.state !== 'stale' ? null : stoppedNotice(a.name, true);
  return fragment(stopped || (res.state === 'stale' ? null : addonNotice(res.view)), h('div', {id:'addon-blocks'}));
}
// D5: a warning notice without a button of its own takes the heading's link (to a page of the dashboard) as its one
// green button, so what to do sits with what happened (Relay: "Connect Relay").
// The first sentence says what happened (bold), the rest what still works.
const noticeParts = text => { const t = clean(text), m = /^(.+?[.!?])\s+(.+)$/.exec(t); return m ? {what:m[1], still:m[2]} : {what:t}; };
const noticeTakesLink = view => !!view?.notice && !view.button && ['warn', 'needs-you', 'bad'].includes(view.notice_tone) && !!OrchBlocks.appHash(view.header?.link?.to);
// W-052 (owner 28 Nov): a heading link that leads to the add-on's own page, on a view whose list comes in pages, is the
// way to the next page ("Show older …"): a button here, never a link that leaves the page. On the last page
// there is nothing older to show, so the notice stands without a button.
const noticeOlder = view => noticeTakesLink(view) && OrchBlocks.appHash(view.header.link.to) === '#addon/' + shownAddon();
function addonPageTurn(id) {
  paintAddon(id);
  const list = document.querySelector('#addon-blocks section[data-list-page]');
  if (!list) return;
  list.setAttribute('tabindex', '-1');
  list.focus({preventScroll:true});
  list.scrollIntoView({block:'start'});
}
function addonNotice(view) {
  if (!view.notice) return null;
  if (noticeOlder(view) && !snapshot) {
    const tone = view.notice_tone === 'bad' ? 'error' : 'attn';
    // E2E r12 #22: a list the add-on keeps in pages: the button opens its oldest page, where the old rows are
    const kept = array(view.blocks).find(b => b && b.type === 'list' && Number.isInteger(b.page?.at) && Number.isInteger(b.page?.of) && b.page.at < b.page.of);
    if (kept) return pageNotice({tone, ...noticeParts(view.notice), action:h('button', {type:'button', className:'btn primary sm', 'data-key':'notice-older', 'data-addon-page':String(kept.page.of)}, clean(view.header.link.label))});
    if (!OrchBlocks.listHasOlder(view.blocks)) return pageNotice({tone, ...noticeParts(view.notice)});
    return pageNotice({tone, ...noticeParts(view.notice), action:h('button', {type:'button', className:'btn primary sm', 'data-key':'notice-older', 'data-list-older':''}, clean(view.header.link.label))});
  }
  if (noticeTakesLink(view) && !snapshot) return pageNotice({tone:view.notice_tone === 'bad' ? 'error' : 'attn', ...noticeParts(view.notice), action:h('a', {className:'btn primary sm', href:OrchBlocks.appHash(view.header.link.to), 'data-key':'notice-link'}, clean(view.header.link.label))});
  if (view.header?.status && view.notice_tone === 'good') return null;   // the heading's status pill already says it
  const tone = 'banner ' + (view.notice_tone === 'bad' ? 'error' : ['warn', 'needs-you'].includes(view.notice_tone) ? 'attn' : '');
  const b = view.button;
  // "Running. Next run in 2 days." -> a small state badge and the rest of the line
  const split = view.notice_tone === 'good' && /^([^.]{1,24})\. (.+)$/.exec(String(view.notice));
  if (split) return h('p', {className:'status-line'}, h('span', {className:'badge done'}, '● ' + clean(split[1])), h('span', {}, clean(split[2])));
  const op = b?.action?.op;
  if (snapshot || (op !== 'addon.start' && op !== 'addon.refresh')) return view.notice_tone === 'bad' || ['warn', 'needs-you'].includes(view.notice_tone) ? pageNotice({tone:view.notice_tone === 'bad' ? 'error' : 'attn', ...noticeParts(view.notice)}) : h('p', {className:tone}, clean(view.notice));
  return pageNotice({tone:view.notice_tone === 'bad' ? 'error' : 'attn', ...noticeParts(view.notice), action:h('button', {type:'button', className:'btn primary sm', 'data-action':op === 'addon.start' ? 'start' : 'retry-addon', ...(op === 'addon.start' ? {'data-name':shownAddon()} : {})}, clean(b.label))});
}
let pendingRepeat = null;  // {addon, tid, title, plan, removing, savedAt}: the repeat being saved or removed, shown as a row
// The cells of that row: "DEM-9 · Weekly report · Saving…" first, the new plan in the second cell (one line when one cell).
// ORCH-1006: once stored (savedAt) the row drops the Saving word at once, with the toast, and stays until the list has it.
function pendingCells(n, p) {
  const head = p.title + (p.savedAt ? '' : p.removing ? ' · Removing…' : ' · Saving…');
  if (n < 2) return [head + (p.plan && !p.removing ? ' · ' + p.plan : '')];
  return Array.from({length:n}, (_, i) => i === 0 ? head : i === 1 && !p.removing ? p.plan || '' : '');
}
function paintAddon(id) {
  const host = document.getElementById('addon-body'), a = addons().find(a => a.name === id);
  if (!host || host.dataset.name !== id || !a) return;
  const scroll = [window.scrollX, window.scrollY];
  addonRoomWas = OrchBlocks.roomNarrow();
  addonStoppedWas = !!stoppedNotice(id, true);
  const template = addonBody(a, addonViews[id]);
  const blocks = template.querySelector('#addon-blocks');
  if (blocks) {
    if (linkNeedsConnect(id)) blocks.append(linkPaste(id));   // not connected yet: the paste box is the page (RP2)
    else if (ownPageOf(id)) blocks.append(...ownPageNodes(id));   // its own design, in a closed frame (pages/addon-own.js)
    else blocks.append(...ownFailedNodes(id), OrchBlocks.render(addonViews[id].view.blocks, {layout:addonViews[id].view.layout, addonUrl, self:id, links:isPublish(id), pagesHeld:copyPagesHeld(id), find:addonViews[id].view.find, bind:bindAddonControls, inApp:name => addons().some(a => a.name === name && a.page) ? path => pageHash(name, path) : null}));
    if (addonViews[id].view.accent || addonViews[id].view.layout) blocks.dataset.accent = addonViews[id].view.accent || 'mint';
    if (!blocks.childNodes.length) blocks.append(window.UI?.pageEmpty ? window.UI.pageEmpty({title:'Nothing here yet', text:'It fills in as work happens. Nothing to do for you.'}) : stateNote('Nothing here yet', 'It fills in as work happens.'));
    blocks.querySelectorAll('.blk:not(.blk-above, .blk-wsc)').forEach(n => n.classList.add('card'));
    // Block text is supplied by add-ons; keep internal keys out of visible copy.
    const walker = document.createTreeWalker(blocks, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) walker.currentNode.data = cleanTextNode(walker.currentNode.data);
  }
  // A repeat that is being saved or removed shows at once, with its number and plan, until the list has the change:
  // in place of the ticket's own row when it has one, else as a new row on top.
  // A removed repeat simply leaves. With no table yet (the first repeat) the line takes the place of the empty card,
  // never above a "No schedules yet" (ORCH-1006).
  if (pendingRepeat && pendingRepeat.addon === id && blocks) {
    const body = blocks.querySelector('table tbody'), first = body?.querySelector('tr');
    const own = body ? [...body.querySelectorAll('[data-addon-edit]')].find(n => n.dataset.addonEdit === pendingRepeat.tid)?.closest('tr') : null;
    if (pendingRepeat.removing && pendingRepeat.savedAt) own?.remove();
    else if (body && first) {
      const row = h('tr', {'data-key':'repeat-saving', role:'status'}, pendingCells((own || first).children.length, pendingRepeat).map(text => h('td', {}, text)));
      if (own) own.replaceWith(row); else body.prepend(row);
    } else if (!pendingRepeat.removing) {
      const empty = blocks.querySelector('.blk-empty');
      if (empty) {   // drawn as the list's own row: the name, the plan below it
        const [head, plan] = pendingCells(2, pendingRepeat);
        empty.replaceWith(h('ul', {className:'blk-list'}, h('li', {'data-key':'repeat-saving', role:'status'},
          h('span', {className:'li-row'}, h('span', {className:'li-main'}, h('span', {className:'li-title'}, head), plan ? h('small', {className:'li-sub'}, plan) : null)))));
      } else blocks.prepend(h('p', {className:'status-line', 'data-key':'repeat-saving', role:'status'}, pendingCells(1, pendingRepeat)[0]));
    }
  }
  reconcile(host, template);
  const slot = document.getElementById('addon-header');
  if (slot) { slot.replaceChildren(...addonHeaderNodes(id)); bindAddonControls(slot); }
  addonStatusLine(main.querySelector('[data-key="heading"]'), id);
  bindAddonControls(host);
  ownFrames(host, id);
  host.querySelectorAll('[data-action="retry-addon"]').forEach(n => { n.disabled = false; });
  window.scrollTo(...scroll);
}
// W-051, O-25 (owner 28 Nov): an add-on's rows have a two-line form for a page area under 900 px (blocks.js). When the
// room crosses that line (the right panel opens, closes or the window changes) the page on screen is drawn again from
// the view it already has: no request, at most one paint per crossing.
let addonRoomWas = null, addonStoppedWas = false;  // addonStoppedWas: the page was painted with its background work stopped
function addonRoomChanged() {
  if (typeof route !== 'function') return;  // app.js (route) loads after this file: a resize in between is no error (ORCH-5736)
  const narrow = OrchBlocks.roomNarrow();
  if (narrow === addonRoomWas) return;
  addonRoomWas = narrow;
  const id = shownAddon();
  if (id && addonViews[id] && document.getElementById('addon-blocks')) paintAddon(id);
}
if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
  window.addEventListener('orch:page-room', addonRoomChanged);
  window.addEventListener('resize', addonRoomChanged);
}
const addonAgain = new Set();
const addonSkipped = new Set();  // loads held back while an add-on was being turned on or off
// ORCH-5049: that change is done, so the page on screen asks now, not at its next 15 s turn (it showed loading bars until then).
function addonCatchUp() {
  if (!addonSkipped.size || addonChanging()) return;
  const id = shownAddon(), held = addonSkipped.has(id);
  addonSkipped.clear();
  if (held && !addonBusy.has(id)) loadAddon(id);
}
async function loadAddon(id, manual = false) {
  if (addonBusy.has(id)) { addonAgain.add(id); return; }  // a load is under way: it may predate this change, so one more follows it
  if (addonChanging()) { addonSkipped.add(id); return; }
  if (!snapshot && state && !addons().some(a => a.name === id)) return;  // turned off or removed: nothing to ask
  addonBusy.add(id);
  const asked = Date.now();  // a load asked after a repeat was stored has it: the waiting row can go (ORCH-1006)
  const retry = main.querySelector('[data-action="retry-addon"]');
  if (manual && retry) { retry.disabled = true; retry.textContent = 'Trying…'; }
  try {
    if (snapshot) {  // ORCH-5505: a copy asks nobody: the clicked page of a long list comes from the copy, page 1 otherwise
      addonViews[id] = (addonPageAt[id] > 1 && state.view_pages?.[id]?.[addonPageAt[id]]) || state.views?.[id] || {state:'error', message:'This shared copy has no view.'};
      addonPageAt[id] = addonPageOf(addonViews[id].view);
    }
    else {
      const page = addonPageAt[id] > 1 ? addonPageAt[id] : 1;
      const res = await fetch('/api/addon/' + encodeURIComponent(id) + (page > 1 ? '?page=' + page : ''), {cache:'no-store'});
      if (!res.ok) throw new Error('No answer.');
      addonViews[id] = await res.json();
      addonPageAt[id] = addonPageOf(addonViews[id].view);  // a page past the end came back as the last one
    }
  } catch (_) {
    addonViews[id] = addonViews[id]?.view ? {...addonViews[id], state:'stale'} : {state:'error', message:'It did not answer.'};
  } finally { addonBusy.delete(id); }
  if (pendingRepeat?.savedAt && pendingRepeat.addon === id && asked >= pendingRepeat.savedAt) pendingRepeat = null;
  if (isPublish(id) && !snapshot) await loadSharedLinks();
  if (shownAddon() === id) paintAddon(id);
  if (addonAgain.delete(id)) await loadAddon(id);
  else if (!snapshot) askAgainIfOld(id);
}
// The view of an add-on tab costs the server 0.5-4 s the first time (`orch <name> view`). The server pulls each once
// when it starts (server.warm_views); a menu entry that is hovered is fetched at once, so the click finds it ready.
// ORCH-3569: the page no longer fetches every add-on's view after each load (over the private address that was
// 1.5-3.9 s per add-on on every page, Review included): an add-on's data comes when it is pointed at or opened.
// The page add-ons (own web page) and the native Sync card have no view to fetch.
const warmable = id => { const a = addons().find(a => a.name === id); return !!a && !!a.dashboard && !a.page && a.dashboard.panel !== 'browser' && !(id === SYNC && syncNative()); };
async function warmAddonView(id) {
  if (snapshot || addonViews[id] || addonBusy.has(id) || !warmable(id)) return;
  await loadAddon(id);
}
// ORCH-5049: Turn on is answered, but the page still waits some seconds for a restart that often never comes: the page
// on screen reads its view once meanwhile. A restart that cuts it off is no error; addonCatchUp asks after the wait.
async function addonPeek(id) {
  if (snapshot || shownAddon() !== id) return;
  try {
    const res = await fetch('/api/addon/' + encodeURIComponent(id), {cache:'no-store'}), got = res.ok ? await res.json() : null;
    if (!got?.view || got.state === 'error' || !addonChanging()) return;
    addonViews[id] = got;
    if (shownAddon() === id) paintAddon(id);
  } catch (_) { /* restarting: asked again after it */ }
}
function startAddon(id) {
  clearInterval(addonTimer);
  activeAddon = id;
  delete addonOldAsks[id];
  paintAddon(id);
  loadAddon(id);
  if (!snapshot) addonTimer = setInterval(() => { if (document.visibilityState !== 'hidden' && !addonBusy.has(id)) loadAddon(id); }, 15000);  // never beside the last ask (ORCH-5741)
}

// An add-on row's switch or button: the DOM only carries verb + ticket (blocks.js checked them); the page adds
// the add-on of the open tab, so a view can never address another add-on.
// ORCH-6585: an act whose answer names its way back (`undo`: {verb, target}, contracts/addon-manifest.md) ends in a
// message with Undo.
// ORCH-6733: the act draws the list again and the keyboard was on nothing. It goes back to the button that was pressed (its
// verb may be another one now: Stop, Start), else (its row is gone) to the row that took its place, else to the last one.
// Asked before the act, given back after it.
const actRows = () => [...document.querySelectorAll('#addon-blocks li, #addon-blocks .short-row, #addon-blocks tbody tr')];
const actRowStart = row => row?.querySelector('summary,a[href],button:not(:disabled)');
const actTwins = target => [...document.querySelectorAll('#addon-blocks [data-addon-act]')].filter(n => n.dataset.target === target);
// the list as it is after the act: a read that was under way (the 15 s look) is followed by one more
const addonSettled = id => new Promise(done => { const look = () => addonBusy.has(id) || addonAgain.has(id) ? setTimeout(look, 100) : done(); look(); });
function actPlace(id, control) {
  const target = control.dataset.target, nth = actTwins(target).indexOf(control), at = actRows().indexOf(control.closest('li,.short-row,tr'));
  return async () => {
    await addonSettled(id);
    if (shownAddon() !== id) return;
    const twins = actTwins(target), rows = actRows();
    window.UI?.handBack?.(twins[nth], ...twins, ...(at < 0 ? [] : [actRowStart(rows[Math.min(at, rows.length - 1)]), main]));
  };
}
function addonActUndo(id, answer) {
  const undo = answer?.undo, words = typeof answer?.next === 'string' ? clean(answer.next.split(/(?<=\.)\s/)[0]).replace(/\.$/, '').slice(0, 160) : '';
  if (typeof undo?.verb !== 'string' || typeof undo.target !== 'string' || !words) return;
  window.orch.toast(words, 'ok', async () => {
    const back = await act('addon.act', {addon:id, verb:undo.verb, target:undo.target});
    window.orch.toast(back.ok ? 'Undone' : back.text || 'Could not undo it. Try again.', back.ok ? 'ok' : 'error');
    await loadAddon(id);
    await addonSettled(id);
    if (shownAddon() === id) window.UI?.handBack?.(actRowStart(actTwins(undo.target)[0]?.closest('li,.short-row,tr')), main);
  });
}
// One add-on action runs at a time: a click during another one waits its turn, its button busy meanwhile (ORCH-1806).
const addonTurn = () => new Promise(done => { const look = () => locks.has('addon-act') ? setTimeout(look, 150) : done(); look(); });
async function addonAct(control, still) {
  const id = shownAddon();
  if (!id || control.disabled) return;
  if (locks.has('addon-act')) {
    control.disabled = true; control.setAttribute('aria-busy', 'true');
    await addonTurn();
    control.disabled = false; control.removeAttribute('aria-busy');
    if (shownAddon() !== id) return;   // the person left this add-on meanwhile
  }
  if (control.dataset.review) return addonReview(id, control);
  const send = async () => {
    if (still && !still()) { window.orch.toast('This changed while the question was open. Nothing was done.', 'error'); return; }
    const giveBack = actPlace(id, control);
    locks.add('addon-act'); control.disabled = true;
    const result = await act('addon.act', {addon:id, verb:control.dataset.verb, target:control.dataset.target});
    const answer = result.ok && result.state?.act_answer?.addon === id ? result.state.act_answer.answer : null;
    locks.delete('addon-act'); if (control.isConnected) control.disabled = false;
    if (!result.ok && /^No helper is set yet/.test(result.text || '')) {   // one click to the place that fixes it
      const {d, actions} = dialog('No helper is set yet', 'dialog');
      d.append(el('p', '', 'Choose a helper first, then start again.'));
      actions.append(button('Open Helper settings', 'primary', async () => { await window.orch.close(d); location.hash = '#settings/helper'; }));
      d.append(actions); window.orch.open(d);
    } else if (!result.ok) window.orch.toast(result.text || 'That did not work. Try again.', 'error');
    else if (answer?.undo) { await loadAddon(id); await giveBack(); addonActUndo(id, answer); return; }   // the list first: what was deleted is gone when the message says so
    else if (control.closest('.blk-split,.vb-board') || control.dataset.say) {   // list and panel: say what happened, in the add-on's own words
      const said = answer?.next;
      if (typeof said === 'string' && said) window.orch.toast(clean(said.split(/(?<=\.)\s/)[0]).slice(0, 160), 'ok');   // the first sentence: no path, no command
    }
    await loadAddon(id);
    await giveBack();
  };
  if (!control.dataset.confirm) return send();
  const {d, actions} = dialog(control.dataset.confirm, 'dialog');
  if (control.dataset.confirmLines) {
    // What will happen, in plain lines; Keep it and the action's own word (danger look), never a typed word.
    const list = el('ul');
    control.dataset.confirmLines.split('\n').filter(Boolean).forEach(line => list.append(el('li', '', line)));
    d.append(el('p', '', 'This is what happens:'), list);
    actions.firstChild.textContent = control.dataset.keep || 'Keep it';
    actions.append(button(control.dataset.label || 'Yes', 'danger', async () => { await window.orch.close(d); send(); }));
  } else actions.append(button('Yes', 'primary', async () => { await window.orch.close(d); send(); }));
  d.append(actions);
  window.orch.open(d);
}
// "Allow this script" on a repeat whose script is not allowed here yet: the add-on answers what the person reads
// (the command in full, never behind Details) and a target that ends in the entry's key; the click sends that key back,
// so only what was shown is allowed (as Settings > Allow this command).
async function addonReview(id, control) {
  if (snapshot) return;
  const args = {addon:id, verb:control.dataset.verb, target:control.dataset.target};
  // reading what the add-on would allow takes a few seconds: say so on the button, so the click is seen at once
  const label = control.textContent;
  locks.add('addon-act'); control.disabled = true; control.setAttribute('aria-busy', 'true'); control.textContent = 'Checking\u2026';
  const asked = await act('addon.act', {...args, review:true});
  locks.delete('addon-act'); control.disabled = false; control.removeAttribute('aria-busy'); control.textContent = label;
  const got = asked.ok && asked.state?.act_answer?.addon === id ? asked.state.act_answer.answer : null;
  const key = typeof got?.target === 'string' ? (/:([0-9a-f]{64})$/.exec(got.target) || [])[1] : null;
  if (!got?.review || typeof got.review.title !== 'string' || !key) {
    window.orch.toast(asked.text || 'This can\u2019t be allowed right now. Nothing was changed.', 'error');
    return;
  }
  const text = [got.review.value, got.review.body].filter(x => typeof x === 'string' && x).join('\n\n');
  settingsConfirm(String(got.review.title), text, 'scroll-all', 'Allow', async () => {
    locks.add('addon-act');
    const result = await act('addon.act', {...args, value:key});
    locks.delete('addon-act');
    window.orch.toast(result.ok ? 'Script allowed.' : result.text || 'That did not work. Try again.', result.ok ? 'ok' : 'error');
    await loadAddon(id);
  });
}
// "Allow on this computer" on a schedule that came by sync: the person signs sync's own Allow for that ticket's
// block (the sign step shows exactly the block); afterwards the page reads the add-on again.
async function syncAllow(tid) {
  const id = shownAddon();
  if (!id || !/^t_[a-z0-9]{6,16}$/.test(String(tid)) || locks.has('addon-act')) return;
  await signedAct({addon:SYNC, verb:'allow', target:tid + ':' + id}, 'Allowed on this computer.', () => loadAddon(id));
}
async function addonRadio(input) {
  const id = shownAddon();
  if (snapshot || !id) return;
  if (input.dataset.radioGo) { location.hash = '#' + input.dataset.radioGo; return; }
  if (locks.has('addon-act')) return;
  const group = [...input.closest('.sync-options').querySelectorAll('input')];
  locks.add('addon-act'); group.forEach(n => { n.disabled = true; });
  const result = await act('addon.act', {addon:id, verb:input.dataset.radioVerb, target:input.dataset.radioTarget});
  locks.delete('addon-act');
  window.orch.toast(result.ok ? 'Saved.' : result.text || 'That did not work. Try again.', result.ok ? 'ok' : 'error');
  await loadAddon(id);
}
// RP5: write in a workspace's thread on the Relay page itself (the same message.send path as the Chat page).
async function convSendClick(control) {
  const id = shownAddon(), ws = control.dataset.convSend, box = control.parentElement?.querySelector('input');
  const text = (box?.value || '').trim();
  if (snapshot || !id || !/^ws_[a-z0-9]{10}$/.test(ws || '') || !text || locks.has('addon-act')) return;
  locks.add('addon-act'); control.disabled = true;
  const result = await act('message.send', {workspace:ws, text});
  locks.delete('addon-act'); control.disabled = false;
  if (result.ok) { OrchBlocks.convSent(ws); if (box) box.value = ''; } else window.orch.toast(result.text || 'That did not work. Try again.', 'error');
  await loadAddon(id);
}
// Workspace messages are composed in their persistent Chat thread.
function messageSend(control) {
  if (snapshot) return;
  const peer = control.dataset.sendTo;
  if (/^ws_[a-z0-9]{10}$/.test(peer)) { if (typeof chatDmHint === 'function') chatDmHint(peer, control.dataset.who); location.hash = '#chat/' + peer; }
  else if (/^ph_[a-z0-9]{10}$/.test(peer) || peer === 'phones') location.hash = '#chat';
}
async function copyText(control) {
  try { await navigator.clipboard.writeText(control.dataset.copy); window.orch.toast('Copied', 'ok'); }
  catch (_) { window.orch.toast('Could not copy. Select the text and copy it.', 'error'); }
}

// The add-on that declares the `repeats` panel (state.addons lists only active add-ons, with no `active` field); null when off (then no Copy/Repeat shows on a ticket).
const repeatsAddon = () => addons().find(a => a.dashboard?.panel === 'repeats')?.name || null;
// ---- "How often": plain choices that become one of the phrases (or a five-field cron) the repeating add-on accepts. ----
const REPEAT_DAYS = [['Mon', 'Monday', 1], ['Tue', 'Tuesday', 2], ['Wed', 'Wednesday', 3], ['Thu', 'Thursday', 4], ['Fri', 'Friday', 5], ['Sat', 'Saturday', 6], ['Sun', 'Sunday', 0]];
const andList = list => list.length < 2 ? list.join('') : list.slice(0, -1).join(', ') + ' and ' + list[list.length - 1];
// {freq: daily|weekly|monthly|custom, days: [cron weekday numbers], monthday, every, time: 'HH:MM'} -> {phrase, summary, hint}
function repeatPlan(c) {
  if (c.freq === 'custom' && (c.unit === 'minutes' || c.unit === 'hours')) {  // a steady rhythm: no time of day
    const n = Number(c.every), mins = c.unit === 'minutes', word = mins ? 'minutes' : n === 1 ? 'hour' : 'hours';
    if (!Number.isInteger(n) || n < (mins ? 5 : 1) || n > (mins ? 59 : 23)) return {phrase:null, summary:mins ? 'Choose between 5 and 59 minutes.' : 'Choose between 1 and 23 hours.', hint:''};
    return {phrase:'every ' + n + ' ' + word, summary:'Repeats every ' + n + ' ' + word, hint:''};
  }
  const [hh, mm] = String(c.time || '').split(':').map(Number);
  if (!Number.isInteger(hh) || !Number.isInteger(mm) || hh < 0 || hh > 23 || mm < 0 || mm > 59) return {phrase:null, summary:'Choose a time.', hint:''};
  const at = String(hh).padStart(2, '0') + ':' + String(mm).padStart(2, '0');
  if (c.freq === 'daily') return {phrase:'daily ' + at, summary:'Repeats every day at ' + at, hint:''};
  if (c.freq === 'weekly') {
    const picked = REPEAT_DAYS.filter(d => c.days.includes(d[2]));
    if (!picked.length) return {phrase:null, summary:'Choose at least one day.', hint:''};
    const phrase = picked.length === 1 ? 'every ' + picked[0][1].toLowerCase() + ' ' + at : mm + ' ' + hh + ' * * ' + picked.map(d => d[2]).join(',');
    return {phrase, summary:'Repeats every ' + andList(picked.map(d => d[1])) + ' at ' + at, hint:''};
  }
  if (c.freq === 'monthly') {
    const day = Number(c.monthday);
    if (!Number.isInteger(day) || day < 1 || day > 31) return {phrase:null, summary:'Choose a day from 1 to 31.', hint:''};
    return {phrase:'monthly ' + day + ' ' + at, summary:'Repeats on day ' + day + ' of every month at ' + at, hint:day > 28 ? 'In shorter months it happens on the last day.' : ''};
  }
  const n = Number(c.every);
  if (!Number.isInteger(n) || n < 1 || n > 30) return {phrase:null, summary:'Choose between 1 and 30 days.', hint:''};
  if (n === 1) return {phrase:'daily ' + at, summary:'Repeats every day at ' + at, hint:''};
  return {phrase:mm + ' ' + hh + ' */' + n + ' * *', summary:'Repeats every ' + n + ' days at ' + at, hint:'Counted from the 1st of each month.'};
}
// The reverse of repeatPlan for the plans it writes: a saved 5-field cron -> the dialog's choices (null when it is some other plan).
function cronToChoice(cron) {
  const f = String(cron || '').trim().split(/\s+/);
  const base0 = {freq:'custom', days:[1], monthday:1, time:'08:00'};
  if (f.length === 5 && /^\*\/\d+$/.test(f[0]) && f.slice(1).every(x => x === '*') && Number(f[0].slice(2)) >= 5 && Number(f[0].slice(2)) <= 59) return {...base0, unit:'minutes', every:Number(f[0].slice(2))};
  if (f.length === 5 && f[0] === '0' && /^\*\/\d+$/.test(f[1]) && f.slice(2).every(x => x === '*') && Number(f[1].slice(2)) >= 1 && Number(f[1].slice(2)) <= 23) return {...base0, unit:'hours', every:Number(f[1].slice(2))};
  if (f.length !== 5 || !/^\d+$/.test(f[0]) || !/^\d+$/.test(f[1]) || f[3] !== '*') return null;
  const time = String(f[1]).padStart(2, '0') + ':' + String(f[0]).padStart(2, '0'), base = {freq:'weekly', days:[1], monthday:1, every:2, time};
  if (f[2] === '*' && f[4] === '*') return {...base, freq:'daily'};
  if (f[2] === '*' && /^[0-6](,[0-6])*$/.test(f[4])) return {...base, freq:'weekly', days:f[4].split(',').map(Number)};
  if (/^\d+$/.test(f[2]) && f[4] === '*') return {...base, freq:'monthly', monthday:Math.min(31, Number(f[2]))};
  if (/^\*\/\d+$/.test(f[2]) && f[4] === '*') return {...base, freq:'custom', unit:'days', every:Number(f[2].slice(2))};
  return null;
}
// A saved rule the choices below cannot show (set by the helper): its plain words, read-only. null when it is one of ours.
function cronWords(cron) {
  const f = String(cron || '').trim().split(/\s+/);
  if (f.length === 5 && /^\*\/\d+$/.test(f[0]) && f.slice(1).every(x => x === '*')) return 'every ' + f[0].slice(2) + ' minutes';
  if (f.length === 5 && f[0] === '0' && /^\*\/\d+$/.test(f[1]) && f.slice(2).every(x => x === '*')) return 'every ' + f[1].slice(2) + ' hours';
  return 'a custom plan';
}
// A saved repeat in plain words ("Repeats every Monday at 08:00"); a plan set by the helper in its own words.
function savedRepeatWords(cron) {
  const c = cronToChoice(cron), plan = c ? repeatPlan(c) : null;
  if (plan?.phrase) return plan.summary;
  const w = cronWords(cron);
  return w === 'a custom plan' ? 'Repeats on a custom plan' : 'Repeats ' + w;
}
// A ticket as the repeat list names it: its number first ("DEM-9 · Weekly sales report").
function repeatTicketName(t) { return (t.key ? t.key + ' · ' : '') + (t.title || t.id); }
const REPEAT_UNITS = [['minutes', 'minutes'], ['hours', 'hours'], ['days', 'days']];
const REPEAT_FREQ = [['daily', 'Every day'], ['weekly', 'Every week'], ['monthly', 'Every month'], ['custom', 'Custom']];
// The zone the repeat window's time is read in (ORCH-1861), from the add-on's `zones`: a ticket that already repeats
// its own (an old one without a zone reads in the zone it runs in), a new repeat the default `repeat` saves. Save
// keeps a repeat's own zone (the add-on does, ORCH-1969), so what the window names is what is saved.
function repeatZone(zones, tid, saved) {
  const isSaved = !!(tid && saved?.recurring === true && saved.cron);
  return (isSaved ? zones?.repeats?.[tid] || saved.tz : zones?.new) || 'Uses the workspace’s time zone.';
}

// The ticket is chosen in the window, or fixed when it is opened from a ticket's menu (`only`).
function repeatsDialog(only = null, addonName = null) {
  if (snapshot) return;
  const key = addonName || repeatsAddon();
  const repeatOf = id => { const x = tickets().find(t => t.id === id)?.ext?.[key]; return x?.recurring === true && x.cron ? x : null; };
  const saved = only ? tickets().find(t => t.id === only)?.ext?.[key] : null;
  const had = saved?.recurring === true ? cronToChoice(saved.cron) : null;
  const {d, actions} = dialog(had ? 'Edit repeat' : 'New repeat', 'dialog repeat-dialog');
  const ticket = h('select', {className:'input', name:'ticket', id:'repeat-ticket'});
  tickets().filter(t => only ? t.id === only : !['done', 'dropped'].includes(t.status)).forEach(t => ticket.append(new Option(repeatTicketName(t) + (!only && repeatOf(t.id) ? ' · already repeats' : ''), t.id)));
  const none = !ticket.options.length;
  // ORCH-6918: a new repeat starts with no ticket chosen, so one quick press never replaces a plan that works
  if (!only && !none) { ticket.prepend(new Option('Choose a ticket', '')); ticket.value = ''; }
  const nameOf = id => { const t = tickets().find(t => t.id === id) || {id}; return t.title || t.id; };  // as its row says it (ORCH-1697: no key)
  const choice = had || {freq:'weekly', days:[1], monthday:1, every:2, time:'08:00', unit:'minutes'};
  const outside = !had && saved?.recurring === true && saved.cron ? cronWords(saved.cron) : null;  // set by the helper: shown, never overwritten silently
  if (outside) Object.assign(choice, {freq:'custom', unit:'minutes', every:5});
  const summary = h('p', {className:'repeat-summary', role:'status'}), hint = h('span', {className:'meta'});
  // The zone the time is read in, from the add-on (never the browser's): the chosen ticket's own repeat zone, a new
  // repeat's default. Saving keeps it (ORCH-1969).
  const zoneTag = h('span', {className:'meta', id:'repeat-zone', 'data-key':'repeat-zone'});
  const showZone = () => { zoneTag.textContent = repeatZone(addonViews[key]?.view?.zones, ticket.value, tickets().find(t => t.id === ticket.value)?.ext?.[key]); };
  showZone();
  const waitZone = n => { showZone(); if (!addonViews[key]?.view?.zones && n > 0) setTimeout(() => waitZone(n - 1), 500); };
  if (!addonViews[key]?.view?.zones && !snapshot) loadAddon(key).then(() => waitZone(6), () => {});
  const rowsHost = h('div', {className:'schedule-fields'});
  const row = (label, ...kids) => h('div', {className:'schedule-row'}, h('span', {}, label), ...kids);
  const save = button('Save repeat', 'primary', async () => {
    const plan = repeatPlan(choice);
    if (save.disabled || !ticket.value || !plan.phrase) return;
    save.disabled = true;
    const target = ticket.value;
    await repeatSend(d, {addon:addonName || route().id, verb:'repeat', target, value:plan.phrase}, {tid:target, title:nameOf(target), plan:plan.summary}, 'Repeat saved.');
  });
  // A new repeat for a ticket that already repeats replaces that plan: the window says so and Save says Replace
  // (bug hunt 17 Nov: the old repeat was gone without a word).
  const replaces = h('p', {className:'banner attn', role:'status', 'data-key':'repeat-replaces', hidden:true});
  const refreshReplace = () => {
    const old = only ? null : repeatOf(ticket.value);
    replaces.hidden = !old;
    replaces.textContent = old ? 'This ticket already repeats ' + savedRepeatWords(old.cron).replace(/^Repeats /, '') + '. Saving replaces that plan.' : '';
    save.textContent = old ? 'Replace repeat' : 'Save repeat';
    showZone();
  };
  ticket.onchange = () => { refreshReplace(); refreshSummary(); };
  const refreshSummary = () => {
    const plan = repeatPlan(choice);
    summary.textContent = plan.summary; hint.textContent = plan.hint;
    hint.hidden = !plan.hint; save.disabled = !plan.phrase || !ticket.value; once.disabled = !ticket.value;
  };
  const draw = () => {
    const plan = repeatPlan(choice), kids = [];
    if (choice.freq === 'custom') {
      const unit = h('select', {className:'input', 'aria-label':'Minutes, hours or days'});
      REPEAT_UNITS.forEach(([v, label]) => unit.append(new Option(label, v)));
      unit.value = choice.unit || 'days';
      const n = h('input', {className:'input', type:'number', min:unit.value === 'minutes' ? '5' : '1', max:unit.value === 'minutes' ? '59' : unit.value === 'hours' ? '23' : '30', value:String(choice.every), 'aria-label':'How many'});
      n.oninput = () => { choice.every = n.value; refreshSummary(); };
      unit.onchange = () => { choice.unit = unit.value; choice.every = unit.value === 'minutes' ? Math.max(5, Number(choice.every) || 5) : Math.min(Number(choice.every) || 1, unit.value === 'hours' ? 23 : 30); draw(); };
      kids.push(row('Every', h('div', {className:'custom-interval'}, n, unit)));
      if (choice.unit !== 'days') kids.push(h('p', {className:'meta'}, 'Pick minutes or hours for a steady rhythm. For fixed times of day choose Every day or Every week.'));
    }
    if (choice.freq === 'weekly') {
      const chips = REPEAT_DAYS.map(([short, long, num]) => {
        const box = h('input', {type:'checkbox', value:String(num), 'aria-label':long});
        box.checked = choice.days.includes(num);
        box.onchange = () => { choice.days = box.checked ? [...choice.days, num] : choice.days.filter(x => x !== num); refreshSummary(); };
        return h('label', {className:'day-chip'}, box, h('span', {'aria-hidden':'true'}, short));
      });
      kids.push(row('Days of week', h('div', {className:'day-chips', role:'group', 'aria-label':'Days of week'}, chips)));
    }
    if (choice.freq === 'monthly') {
      const day = h('select', {className:'input', 'aria-label':'Day of month'});
      for (let i = 1; i <= 31; i++) day.append(new Option(i > 28 ? i + ' \u2014 or the last day in shorter months' : String(i), String(i)));
      day.value = String(choice.monthday);
      day.onchange = () => { choice.monthday = Number(day.value); refreshSummary(); };
      kids.push(row('Day of month', h('div', {className:'schedule-value'}, day, plan.hint ? hint : null)));
    }
    if (choice.freq !== 'custom' || choice.unit === 'days') {
      const time = h('input', {className:'input', type:'time', value:choice.time, required:'', 'aria-label':'Time', 'aria-describedby':'repeat-zone'});
      time.oninput = () => { choice.time = time.value; refreshSummary(); };
      kids.push(row('Time', h('div', {className:'schedule-value'}, h('div', {className:'schedule-time'}, time, zoneTag))));
    }
    rowsHost.replaceChildren(...kids);
    refreshSummary();
  };
  const freq = h('div', {className:'segmented frequency-control', role:'radiogroup', 'aria-label':'How often'},
    REPEAT_FREQ.map(([value, label]) => {
      const input = h('input', {type:'radio', name:'frequency', value});
      input.checked = value === choice.freq;
      input.onchange = () => { choice.freq = value; if (value === 'custom') { choice.unit = choice.unit || 'minutes'; if (choice.unit === 'minutes' && !(Number(choice.every) >= 5)) choice.every = 5; } draw(); };
      return h('label', {}, input, h('span', {}, label));
    }));
  const fields = h('div', {className:'form-fields'}, h('label', {className:'field'}, 'Ticket', ticket), replaces,
    h('fieldset', {className:'repeat-block'}, h('legend', {}, 'How often'), freq, rowsHost, summary,
      outside ? h('p', {className:'meta', 'data-key':'repeat-set-by-helper'}, 'Set by your helper: ' + outside + '. Change it with the options above.') : null));
  if (none) fields.append(stateNote('No open tickets yet', 'A repeat needs a ticket to start from. Make one first.', 'empty', {label:'New ticket', onClick:async () => { await window.orch.close(d); location.hash = '#new'; }}));
  // ORCH-6418: Start now, as on the page of the repeats and on the ticket, and it does the same (before: Run once now, a copy)
  const once = button('Start now', 'ghost', async () => {
    if (!ticket.value) return;
    const result = await act('addon.act', {addon:addonName || route().id, verb:'run', target:ticket.value});
    window.orch.toast(result.ok ? clean(result.data?.text || 'Run started.') : result.text || 'That did not work. Try again.', result.ok ? 'ok' : 'error');
    if (result.ok) await window.orch.close(d);
    if (route().kind === 'addon') await loadAddon(route().id);
  });
  draw();
  // An existing schedule: Save changes, or remove it (its tickets stay); a new one may also copy the ticket.
  // Delete asks first, in the window itself, and sits apart from Save (bug hunt 17 Nov: it acted at once, next to Save).
  const sure = h('div', {className:'banner attn', role:'alert', 'data-key':'repeat-delete-confirm', hidden:true});
  const remove = button('Delete repeat', 'outline danger', () => {
    if (remove.disabled) return;
    remove.hidden = true; sure.hidden = false; yes.focus();
  });
  const keep = button('Keep it', 'ghost', () => { sure.hidden = true; remove.hidden = false; remove.focus(); });
  const yes = button('Delete repeat', 'danger', async () => {
    if (yes.disabled) return;
    yes.disabled = true; keep.disabled = true;
    await repeatSend(d, {addon:addonName || route().id, verb:'delete', target:only}, {tid:only, title:nameOf(only), removing:true}, 'Repeat removed. Its tickets stay.');
  });
  sure.append(h('p', {className:'grow'}, 'Delete this repeat? It stops repeating. The ticket and its history stay.'), keep, yes);
  if (had) { actions.prepend(remove, h('span', {className:'grow', 'aria-hidden':'true'})); actions.append(save); d.append(fields, sure, actions); }
  else { actions.append(once, save); d.append(fields, actions); }
  refreshReplace();
  window.orch.open(d);
}
// Save or Delete in the repeat window: it closes at once and the list shows the change ("Saving…" / "Removing…",
// with the ticket's number) until it is stored. It always ends: the answer, or after 30 s a plain "taking too long"
// (the change may still have been made).
// Stored: the row loses its Saving word together with the toast and stays (plain) until a reload asked after the
// save has painted the list (ORCH-1006: the reload takes seconds, so clearing it later read "Saving…" after "Repeat saved").
async function repeatSend(d, args, pending, okText) {
  await window.orch.close(d);
  const mine = {...pending, addon:args.addon};
  pendingRepeat = mine;
  if (route().kind === 'addon') paintAddon(route().id);
  let timer;
  const late = new Promise(done => { timer = setTimeout(() => done({ok:false, text:'This is taking too long. Check the list, then try again.'}), 30000); });
  let result;
  try { result = await Promise.race([act('addon.act', args), late]); }
  catch (err) { result = {ok:false, text:'That did not work. Try again.'}; }
  finally { clearTimeout(timer); }
  if (pendingRepeat === mine) pendingRepeat = result.ok ? {...mine, savedAt:Date.now()} : null;
  if (route().kind === 'addon') paintAddon(route().id);
  window.orch.toast(result.ok ? okText : result.text || 'That did not work. Try again.', result.ok ? 'ok' : 'error');
  if (route().kind === 'addon') await loadAddon(route().id);
}
// `addon.prompt` (a row's Edit in an add-on view): one text in a field of three lines in a small window, prefilled; Save sends the add-on's
// own verb with the new text. 1 to 200 characters; the add-on's refusal is shown here in one sentence.
const PROMPT_MAX = 200;
function promptDialog(control) {
  const id = shownAddon();
  if (snapshot || !id) return;
  const {verb, addonPrompt: target, value = '', promptLabel = 'Edit'} = control.dataset;
  const {d, actions} = dialog(promptLabel, 'dialog');
  const input = h('textarea', {className:'input', rows:3, maxLength:PROMPT_MAX + 50, 'aria-label':promptLabel}, value);
  const hint = h('p', {className:'meta', role:'status'}), failed = h('p', {className:'meta', role:'alert', hidden:true});
  const save = button('Save', 'primary', async () => {
    const text = input.value.trim().replace(/\s*\n\s*/g, ' ');  // the add-on takes one line
    if (save.disabled || !text || text.length > PROMPT_MAX) return;
    save.disabled = true; failed.hidden = true;
    const label = save.textContent; save.textContent = 'Saving…';
    let result;
    try { result = await act('addon.act', {addon:id, verb, target, value:text}); }
    catch (err) { result = {ok:false, text:'That did not work. Try again.'}; }
    save.textContent = label;
    if (!result.ok) { failed.textContent = result.text || 'That did not work. Try again.'; failed.hidden = false; refresh(); return; }
    await window.orch.close(d);
    window.orch.toast('Saved.', 'ok');
    await loadAddon(id);
  });
  const refresh = () => {
    const n = input.value.trim().length;
    save.disabled = n === 0 || n > PROMPT_MAX;
    hint.textContent = n === 0 ? 'Write at least one character.' : n > PROMPT_MAX ? 'Too long: at most ' + PROMPT_MAX + ' characters (now ' + n + ').' : '';
    hint.hidden = !hint.textContent;
  };
  input.addEventListener('input', () => { failed.hidden = true; refresh(); });
  input.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); save.click(); } });
  d.append(h('div', {className:'form-fields'}, h('label', {className:'field'}, input), hint, failed), actions);
  actions.append(save);
  refresh();
  window.orch.open(d);
  input.focus();
}
let sharedLinks = null, sharedLinksDown = false, sharedApps = null, sharedMaxMb = 100;
async function loadSharedLinks() {
  try {
    const res = await fetch('/api/links', {cache:'no-store'});
    if (res.status !== 200) { sharedLinks = null; sharedApps = null; sharedLinksDown = false; return; }
    const data = await res.json();
    sharedLinks = Array.isArray(data.links) ? data.links : null;
    sharedApps = Array.isArray(data.apps) ? data.apps : null;
    sharedLinksDown = data.unreachable === true;
    if (data.max_file_mb > 0) sharedMaxMb = data.max_file_mb;
  } catch (_) { sharedLinks = null; sharedApps = null; sharedLinksDown = false; }
}
// A published app (ORCH-2465): Copy link gives its link (with the private link's key when it needs one, read from
// this computer like a file key); Settings shows who can open it and offers restart (start), stop and delete.
async function appAction(control) {
  if (snapshot || control.disabled) return;
  const app = sharedApps?.find(a => a.name === control.dataset.appName);
  if (!app) {   // the list changed since it was drawn: read it again, then say so
    await loadSharedLinks();
    if (shownAddon()) await loadAddon(shownAddon());
    window.orch.toast('That app is not in the list any more.', 'error');
    return;
  }
  if (control.dataset.native === 'app-copy') {
    if (!app.copy) { window.orch.toast('This app has no link saved on this computer.', 'error'); return; }
    if (await window.UI.copyText(app.link)) window.orch.toast('Link copied.', 'ok'); else window.UI.showLink(app.link);
    return;
  }
  if (control.dataset.native === 'app-open') {
    if (!app.link) { window.orch.toast('This app has no link saved on this computer.', 'error'); return; }
    window.open(app.link, '_blank', 'noopener,noreferrer');
    return;
  }
  appSettings(app);
}
function appSettings(app) {
  const {d, actions} = dialog(app.name, 'dialog app-settings');
  const sleeping = app.status === 'running' && app.awake === false;
  const state = app.status == null ? 'State unknown right now' : sleeping ? 'Sleeping, starts on the next visit' : {running:'Running', stopped:'Stopped', failed:'Failed'}[app.status] || 'Not running';
  const until = app.expires_at ? new Date(app.expires_at).toLocaleString([], {day:'numeric', month:'short', year:'numeric', hour:'2-digit', minute:'2-digit'}) : '';
  const ends = until ? 'Ends ' + until : 'Kept until you delete it';
  const list = h('dl', {className:'facts'}, ...[['State', state], ['End', ends]].flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v)]));
  const opt = (value, label) => h('option', {value}, label);
  const reach = h('select', {className:'input', 'aria-label':'Who can reach it', 'data-key':'app-reach'},
    opt('public', 'Anyone on the internet'), opt('private', 'Only your private network'));
  const auth = h('select', {className:'input', 'aria-label':'Link', 'data-key':'app-auth'},
    opt('1', 'Needs its private link'), opt('0', 'Opens without the private link'));
  const keep = h('select', {className:'input', 'aria-label':'Keep it', 'data-key':'app-keep'},
    opt('', app.expires_at ? 'As now (ends ' + until + ')' : 'Until you delete it'),
    ...(app.expires_at ? [opt('permanent', 'Until you delete it')] : []),
    opt('7', 'For 7 days from today'), opt('30', 'For 30 days from today'), opt('90', 'For 90 days from today'));
  reach.value = app.reach === 'private' ? 'private' : 'public'; auth.value = app.auth ? '1' : '0'; keep.value = '';
  const note = h('p', {className:'meta', role:'status'});
  const down = sharedLinksDown;
  const changes = () => {
    const out = {};
    if (reach.value !== (app.reach === 'private' ? 'private' : 'public')) out.reach = reach.value;
    if ((auth.value === '1') !== !!app.auth) out.auth = auth.value === '1';
    if (keep.value === 'permanent') out.permanent = true; else if (keep.value) out.days = Number(keep.value);
    return out;
  };
  let busy = false;   // one change at a time: every control of the window waits while one is sent
  const lock = () => { busy = true; d.querySelectorAll('button, select').forEach(x => { x.disabled = true; }); };
  const after = async (result, done) => {
    window.orch.toast(result.ok ? done : result.text || 'That did not work. Try again.', result.ok ? 'ok' : 'error');
    await loadSharedLinks();
    if (shownAddon()) await loadAddon(shownAddon());
  };
  const send = async (op, done) => {
    if (busy) return;
    lock();
    await after(await act(op, {name:app.name}), done);
    await window.orch.close(d);
  };
  const save = button('Save changes', 'primary', async () => {
    const what = changes();
    if (busy || !Object.keys(what).length) return;
    lock();
    const result = await act('app.set', {name:app.name, ...what});
    await after(result, 'Saved. ' + app.name + ' has its new settings.');
    // a new private link (turned on, or moved between networks): copy it at once, the old one stopped working
    const fresh = result.ok && sharedApps?.find(a => a.name === app.name);
    if (fresh && fresh.copy && (what.auth === true || (what.reach && fresh.auth)) && await window.UI.copyText(fresh.link)) window.orch.toast('The new link is copied.', 'ok');
    await window.orch.close(d);
  });
  const renew = button('New private link', 'outline', async () => {
    await window.orch.close(d);
    settingsConfirm('Make a new private link for ' + app.name + '?', 'The old link stops working. People need the new one.', '', 'Make new link', async () => {
      const result = await act('app.set', {name:app.name, new_token:true});
      await after(result, 'New link made.');
      const fresh = result.ok && sharedApps?.find(a => a.name === app.name);
      if (fresh && fresh.copy && await window.UI.copyText(fresh.link)) window.orch.toast('The new link is copied.', 'ok');
    });
  });
  const refresh = () => { if (!busy) save.disabled = down || !Object.keys(changes()).length; };
  [reach, auth, keep].forEach(x => x.addEventListener('change', refresh));
  const stopped = app.status === 'stopped' || app.status === 'failed';
  const restart = button(stopped ? 'Start' : 'Restart', 'outline', () => send('app.restart', app.name + (stopped ? ' started.' : ' restarted.')));
  const stop = button('Stop', 'outline', () => send('app.stop', app.name + ' stopped.'));
  const del = button('Delete', 'outline danger', async () => {
    await window.orch.close(d);
    settingsConfirm('Delete ' + app.name + '?', 'The app and its link stop working. Its files on this computer stay.', '', 'Delete app', async () => {
      await after(await act('app.delete', {name:app.name}), app.name + ' deleted.');
    });
  });
  stop.hidden = stopped;
  renew.hidden = !app.auth;
  if (down) { [restart, stop, del, renew].forEach(b => { b.disabled = true; }); note.textContent = "Sharing can't be reached right now. Try again in a few minutes."; }
  const run = h('div', {className:'row'}, renew, restart, stop, del);
  const fields = h('div', {className:'form-fields'},
    h('label', {className:'field'}, 'Who can reach it', reach), h('label', {className:'field'}, 'Link', auth), h('label', {className:'field'}, 'Keep it', keep), run);
  actions.append(save);
  refresh();
  d.append(list, fields, appAddresses(app, d, down), appVariables(app, d, down), note, actions);
  window.orch.open(d);
}
// An app's addresses (ORCH-3269, look A of ORCH-3167): the default link, and the app's own domain next to it. Add
// your own domain stores the name (the CLI's domain command, app.domain.set); the server answers with the DNS entries to
// make, shown here with Copy, and checks them; Check now looks again. Only an app anyone on the internet can reach
// can have one; a sharing server without own domains shows the default link only.
function appAddresses(app, d, down) {
  const box = h('div', {className:'stack', 'data-key':'app-addresses'});
  const failed = h('p', {className:'meta', role:'alert', hidden:true});
  const status = h('p', {className:'meta', role:'status'});
  let busy = false, adding = false;
  const fail = text => { failed.textContent = text; failed.hidden = false; };
  const copyButton = (label, value, aria) => {
    const b = button(label, 'ghost sm', async () => {
      if (await window.UI.copyText(value)) { status.textContent = 'Copied.'; } else window.UI.showLink(value);
    });
    if (aria) b.setAttribute('aria-label', aria);
    return b;
  };
  // one change at a time; the window's other buttons stay as they are
  const send = async (op, args, done) => {
    if (busy || down) return;
    busy = true; failed.hidden = true; draw();
    status.textContent = op === 'app.domain.check' ? 'Checking the DNS entries…' : op === 'app.domain.set' ? 'Adding the domain and checking its DNS…' : 'Removing…';
    const result = await act(op, {name:app.name, ...args});
    busy = false;
    status.textContent = '';
    if (!result.ok) { fail(result.text || 'That did not work. Try again.'); draw(); return false; }
    await loadSharedLinks();
    const fresh = sharedApps?.find(a => a.name === app.name);
    if (fresh) app = fresh;
    if (shownAddon()) await loadAddon(shownAddon());
    adding = false;
    draw();
    const dom = app.domain;
    status.textContent = done(dom);
    return true;
  };
  // an app on the private network answers nothing on its own domain: its DNS entries are right already, so the
  // server's reason is shown and no DNS guide (ORCH-5325)
  const off = dom => !!dom && dom.status !== 'ready' && app.reach === 'private';
  const draw = () => {
    const rows = [];
    const plain = app.url || (app.link || '').split('?')[0];
    if (plain) {
      rows.push(h('div', {className:'list-row', role:'listitem'},
        h('div', {className:'grow'}, h('p', {className:'title'}, 'Default link'), h('code', {className:'meta'}, plain)),
        app.copy ? h('div', {className:'row-acts'}, copyButton('Copy', app.link, 'Copy the default link')) : ''));
    }
    const dom = app.domain;
    if (dom) {
      const ready = dom.status === 'ready';
      const chip = h('span', {className:'chip ' + (ready ? 'success' : 'warning')}, ready ? 'Working' : off(dom) ? 'Off on the private network' : 'Waiting for your DNS entries');
      const remove = button('Remove', 'ghost sm', async () => {
        await window.orch.close(d);
        settingsConfirm('Remove ' + dom.host + '?', dom.host + ' stops opening ' + app.name + ' at once. The default link stays.', '', 'Remove domain', async () => {
          const result = await act('app.domain.remove', {name:app.name});
          await loadSharedLinks();
          if (shownAddon()) await loadAddon(shownAddon());
          return () => window.orch.toast(result.ok ? 'Removed ' + dom.host + '. The default link stays.' : result.text || 'That did not work. Try again.', result.ok ? 'ok' : 'error');
        });
      });
      remove.setAttribute('aria-label', 'Remove ' + dom.host);
      remove.disabled = busy || down;
      rows.push(h('div', {className:'list-row', role:'listitem', 'data-domain':dom.host},
        h('div', {className:'grow'}, h('p', {className:'title'}, 'Your own domain'), h('code', {className:'meta'}, ready ? dom.url : dom.host), h('div', {}, chip)),
        h('div', {className:'row-acts'}, ready ? copyButton('Copy', dom.url, 'Copy ' + dom.url) : '', remove)));
    }
    const list = h('div', {className:'card', role:'list', 'aria-label':'Addresses'}, ...rows);
    const parts = [h('h3', {}, 'Addresses'), list];
    if (off(dom)) parts.push(h('p', {className:'meta'}, dom.problem || 'This app is on the private network now, so nothing answers on its own domain. Let anyone on the internet reach it and the domain works again, or remove the domain.'));
    else if (dom && dom.status !== 'ready') parts.push(...guide(dom));
    else if (!dom && app.domains) parts.push(...addPart());
    box.replaceChildren(...parts, status, failed);
  };
  // the DNS guide while the domain waits: what is wrong in one sentence, the entries to make, Check now
  const guide = dom => {
    // one row per field to fill in (name, then value), each with its own Copy: room for long names on any width
    const recs = (dom.records || []).flatMap(r => [['Name', r.name, 'name'], [r.type === 'TXT' ? 'Value' : 'Points to', r.value, 'value']].map(([label, value, what]) =>
      h('div', {className:'list-row', role:'listitem'},
        h('div', {className:'grow'}, h('p', {className:'title'}, r.type + ' entry · ' + label), h('code', {className:'meta'}, value)),
        h('div', {className:'row-acts'}, copyButton('Copy', value, 'Copy the ' + what + ' of the ' + r.type + ' entry')))));
    const check = button('Check now', 'outline sm', () => send('app.domain.check', {}, x =>
      x?.status === 'ready' ? x.host + ' works now.' : 'Not there yet. A new entry can take up to an hour to show.'));
    check.disabled = busy || down;
    const checked = dom.checked_at ? h('span', {className:'meta'}, 'Last checked ' + window.UI.clock(dom.checked_at)) : '';
    return [
      h('p', {className:'meta'}, 'Log in where you bought ' + dom.host + ' and add these DNS entries. A new entry can take up to an hour to show; then press Check now.' + ' Add the A entry for the name itself, even if you already have a wildcard (*) entry: once the TXT entry exists, the wildcard no longer covers the name.'),
      // the server's sentence, unless it only repeats the entries listed below (no entry yet, not confirmed yet)
      ...(dom.problem && !/has no DNS entry yet|is not confirmed as yours yet/.test(dom.problem) ? [h('p', {className:'meta'}, dom.problem)] : []),
      ...(recs.length ? [h('div', {className:'card', role:'list', 'aria-label':'DNS entries to add'}, ...recs)] : []),
      h('div', {className:'row'}, check, checked),
    ];
  };
  // Add your own domain: a button, then one field; the DNS entries come with the answer
  const addPart = () => {
    if (app.reach === 'private') return [h('p', {className:'meta'}, 'Only an app anyone on the internet can reach can have its own domain.')];
    if (!adding) {
      const open = button('Add your own domain', 'outline sm', () => { adding = true; draw(); box.querySelector('[data-key="app-domain"]')?.focus(); });
      open.disabled = busy || down;
      return [open];
    }
    const input = h('input', {className:'input', type:'text', maxLength:'253', autocomplete:'off', spellcheck:'false', inputMode:'url', placeholder:'travel.example.com', 'data-key':'app-domain'});
    const add = button('Add domain', 'outline sm', () => {
      const v = input.value.trim().replace(/^https?:\/\//i, '').replace(/\/+$/, '');
      if (!v) { fail('Write the domain first, like travel.example.com.'); return; }
      send('app.domain.set', {domain:v}, x => x?.status === 'ready' ? x.host + ' works now.' : 'Added. Now add the DNS entries below.');
    });
    const cancel = button('Cancel', 'ghost sm', () => { adding = false; failed.hidden = true; draw(); });
    input.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); add.click(); } });
    input.addEventListener('input', () => { failed.hidden = true; });
    add.disabled = busy || down;
    return [
      h('label', {className:'field'}, 'Your domain', input),
      h('p', {className:'meta'}, 'A domain you own, for example travel.example.com. Next you see the DNS entries to add where you bought it.'),
      h('div', {className:'row'}, add, cancel),
    ];
  };
  draw();
  return h('section', {className:'stack space-top', 'aria-label':'Addresses'}, box);
}
// An app's own variables (ORCH-2590): passwords, keys and settings it reads. Only names are shown; a value is typed
// here, sent once (to the app's `env set` command on stdin, never a command line) and never shown again. To change
// one, type a new value under its name (Replace). The sharing server keeps them encrypted.
const APP_VAR_NAME = /^[A-Z_][A-Z0-9_]{0,63}$/;
function appVariables(app, d, down) {
  const rows = h('div', {className:'card', role:'list', 'aria-label':'Variables', 'data-key':'app-vars'});
  const status = h('p', {className:'meta', role:'status'});
  const failed = h('p', {className:'meta', role:'alert', hidden:true});
  const nameIn = h('input', {className:'input', type:'text', maxLength:'64', autocomplete:'off', spellcheck:'false', autocapitalize:'characters', 'data-key':'app-var-name'});
  const valueIn = h('input', {className:'input', type:'password', autocomplete:'new-password', spellcheck:'false', 'data-key':'app-var-value'});
  let names = [], busy = false;
  const fail = text => { failed.textContent = text; failed.hidden = false; };
  const check = () => {
    const n = nameIn.value.trim();
    add.textContent = names.includes(n) ? 'Replace' : 'Add';
    add.disabled = busy || down || !n || !valueIn.value;
  };
  const add = button('Add', 'outline', async () => {
    const name = nameIn.value.trim(), value = valueIn.value;
    if (add.disabled) return;
    failed.hidden = true;
    if (!APP_VAR_NAME.test(name)) { fail('A name has 1 to 64 characters: A-Z, 0-9 and _, not starting with a digit.'); return; }
    if (/[\r\n]/.test(value)) { fail('The value has a line break: give it as one line.'); return; }
    busy = true; check();
    const label = add.textContent; add.textContent = 'Saving…';
    const result = await act('app.env.set', {name:app.name, var:name, value});
    busy = false; add.textContent = label;
    // a refusal changed nothing; a saved value the app did not start with (ORCH-5610) is in the list: read it again
    if (!result.ok) { fail(result.text || 'That did not work. Try again.'); await load(); return; }
    nameIn.value = ''; valueIn.value = '';
    const running = app.status === 'running';
    window.orch.toast('Saved ' + name + '. ' + (running ? app.name + ' restarted and uses it now.' : 'It applies when ' + app.name + ' starts.'), 'ok');
    await load();
  });
  const draw = () => {
    rows.replaceChildren(...names.map(name => {
      const replace = button('Replace', 'ghost sm', () => { nameIn.value = name; valueIn.value = ''; check(); valueIn.focus(); });
      replace.setAttribute('aria-label', 'Replace ' + name);
      const remove = button('Remove', 'ghost sm', async () => {
        await window.orch.close(d);
        settingsConfirm('Remove ' + name + ' from ' + app.name + '?', (app.status === 'running' ? app.name + ' restarts without it. ' : '') + 'Its value is gone; to use it again, add it again.', '', 'Remove', async () => {
          const result = await act('app.env.unset', {name:app.name, var:name});
          return () => window.orch.toast(result.ok ? 'Removed ' + name + '.' : result.text || 'That did not work. Try again.', result.ok ? 'ok' : 'error');
        });
      });
      remove.setAttribute('aria-label', 'Remove ' + name);
      if (down) { replace.disabled = true; remove.disabled = true; }
      return h('div', {className:'list-row', role:'listitem', 'data-var':name}, h('code', {className:'grow'}, name), replace, remove);
    }));
    rows.hidden = !names.length;
  };
  async function load() {
    status.textContent = 'Loading the variables…'; status.hidden = false;
    let data = null;
    try {
      const res = await fetch('/api/app-env?name=' + encodeURIComponent(app.name), {cache:'no-store'});
      if (res.status === 200) data = await res.json();
    } catch (_) { data = null; }
    if (!data || data.unreachable || !Array.isArray(data.vars)) {
      names = []; draw();
      status.textContent = "The variables can't be read right now. Try again in a few minutes.";
      check(); return;
    }
    names = data.vars.map(v => v.name).filter(n => typeof n === 'string');
    draw();
    status.textContent = names.length ? '' : 'No variables yet.';
    status.hidden = !status.textContent;
    check();
  }
  [nameIn, valueIn].forEach(x => x.addEventListener('input', () => { failed.hidden = true; check(); }));
  valueIn.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); add.click(); } });
  check();
  load();
  return h('section', {className:'stack space-top', 'aria-label':'Variables'},
    h('h3', {}, 'Variables'),
    h('p', {className:'meta'}, 'Passwords, keys and settings the app reads. They are kept encrypted on the server; a saved value is never shown again.'),
    rows, status,
    h('div', {className:'form-fields'}, h('label', {className:'field'}, 'Name', nameIn), h('label', {className:'field'}, 'Value', valueIn), h('div', {className:'row'}, add)),
    failed);
}
const SHARE_PIECE = 3 * 1024 * 1024;  // one piece of a file (actions.SHARE_PIECE)
const KEEP_DAYS = [7, 30, 90];
// "Keep it": the same three choices when a link is made and when it is extended (ORCH-5077).
const keepSelect = (tail = '', days = 7) => { const s = h('select', {className:'input', 'aria-label':'Keep it', 'data-key':'link-keep'}, ...KEEP_DAYS.map(n => h('option', {value:String(n)}, 'For ' + n + ' days' + tail))); s.value = String(days); return s; };
// Hands a picked file to the dashboard piece by piece. Gives {ok, upload} or {ok:false, text}; `open` false = the window
// was closed: the pieces already sent are removed.
async function shareUpload(file, open, progress) {
  const upload = [...crypto.getRandomValues(new Uint8Array(16))].map(x => x.toString(16).padStart(2, '0')).join('');
  let sent = false;
  const drop = async text => { if (sent) await act('link.upload', {upload, drop:true}); return {ok:false, text}; };
  if (!file.size) return {ok:false, text:'That file is empty. Pick a file with something in it.'};
  for (let at = 0; at < file.size; at += SHARE_PIECE) {
    if (!open()) return drop('');
    let data = '';
    try {
      const bytes = new Uint8Array(await file.slice(at, at + SHARE_PIECE).arrayBuffer());
      for (let i = 0; i < bytes.length; i += 32768) data += String.fromCharCode(...bytes.subarray(i, i + 32768));
    } catch (_) { return drop('That file could not be read. Pick it again.'); }
    sent = true;
    const out = await act('link.upload', {upload, at, size:file.size, data:btoa(data)});
    if (!out.ok) return drop(out.text || 'That did not work. Try again.');
    progress(Math.min(100, Math.floor((at + SHARE_PIECE) / file.size * 100)));
  }
  return open() ? {ok:true, upload} : drop('');
}
// "Share a file": pick a file here (or start from a ticket file: `start` = {name, url}); the dashboard hands it to the
// sharing server (encrypted on this computer). The dialog stays open on success and shows the new link, copied once.
// The link is rebuilt from the list row (it holds the key), never sent back by the server in the answer.
function shareDialog(start = null) {
  if (snapshot) return;
  const {d, actions} = dialog('Share a file', 'dialog share-dialog');
  const picker = start ? null : h('input', {type:'file', className:'input', id:'share-file', 'aria-label':'File'});
  const keep = keepSelect();
  const words = h('input', {type:'text', className:'input', maxLength:280, placeholder:'A line for the person who opens it (optional)', 'aria-label':'Note', 'data-key':'link-note'});
  const fields = [picker, keep, words].filter(Boolean);
  const note = h('p', {className:'meta', role:'status'});
  const result = h('div', {className:'stack', hidden:true});
  const free = () => { create.disabled = false; fields.forEach(x => { x.disabled = false; }); };
  const create = button('Create link', 'primary', async () => {
    if (create.disabled) return;
    let file = picker ? picker.files[0] : null;
    if (!start && !file) { note.textContent = 'Choose a file first.'; return; }
    create.disabled = true; fields.forEach(x => { x.disabled = true; }); note.textContent = 'Uploading…';
    if (start) {
      try { const res = await fetch(start.url, {cache:'no-store'}); if (!res.ok) throw new Error('read'); file = new File([await res.blob()], start.name); }
      catch (_) { note.textContent = 'That file could not be read. Pick it again.'; free(); return; }
    }
    const days = Number(keep.value);
    const up = await shareUpload(file, () => d.isConnected && d.open, done => { note.textContent = done < 100 ? 'Uploading… ' + done + ' %' : 'Creating the link…'; });
    if (!up.ok) { note.textContent = up.text; free(); return; }
    const before = new Set((sharedLinks || []).map(l => String(l.id)));
    const out = await act('link.share', {name:file.name, upload:up.upload, days, note:words.value.trim()}, {long:true}); // a big file on a slow line takes longer than some browsers wait
    free();
    if (!out.ok) { note.textContent = out.text || 'That did not work. Try again.'; return; }
    await loadSharedLinks();
    if (shownAddon()) await loadAddon(shownAddon());
    const row = (sharedLinks || []).filter(l => !before.has(String(l.id)) && l.link)[0];
    if (!row) { window.orch.toast('Link created. Copy it from the list.', 'ok'); await window.orch.close(d); return; }
    const copied = await window.UI.copyText(row.link);
    const box = h('input', {className:'input', type:'text', readOnly:true, value:row.link, 'aria-label':'Link'});
    box.addEventListener('focusin', () => box.select());
    const again = button('Copy', 'outline sm', async () => { if (await window.UI.copyText(row.link)) { note.textContent = 'Copied'; } else { box.focus(); box.select(); note.textContent = 'Press Ctrl+C (Cmd+C on a Mac) to copy.'; } });
    result.replaceChildren(h('p', {className:'muted'}, 'Your link is ready. It works for ' + days + ' days.'), h('div', {className:'row'}, box, again));
    result.hidden = false;
    fields.forEach(x => { x.closest('label').hidden = true; });
    intro.hidden = true; create.hidden = true;
    actions.firstChild.textContent = 'Close';  // nothing is left to cancel
    note.textContent = copied ? 'Copied' : 'Press Ctrl+C (Cmd+C on a Mac) to copy.';
    if (!copied) { box.focus(); box.select(); }
  });
  actions.append(create);
  const intro = h('p', {className:'muted'}, (start ? 'Share ' + start.name + ' by private link.' : 'Choose a file to share by private link, up to ' + sharedMaxMb + ' MB.') + ' You can extend it or stop sharing any time.');
  d.append(intro, ...(picker ? [h('label', {className:'field'}, 'File', picker)] : []), h('label', {className:'field'}, 'Keep it', keep), h('label', {className:'field'}, 'Note', words), result, note, actions);
  window.orch.open(d);
}
// Extend a link: the same Keep it choices, counted from today. The sharing server never makes a link end sooner, so a
// choice that ends before the link does now says so instead of "extended".
function extendDialog(link) {
  const {d, actions} = dialog('Extend ' + link.name, 'dialog share-dialog');
  const day = iso => new Date(iso).toLocaleDateString([], {day:'numeric', month:'short', year:'numeric'});
  const left = link.expires_at ? (new Date(link.expires_at) - Date.now()) / 86400000 : Infinity;
  const keep = keepSelect(' from today', KEEP_DAYS.find(n => n > left + 1) || 90);
  const note = h('p', {className:'meta', role:'status'});
  const save = button('Extend', 'primary', async () => {
    const days = Number(keep.value);
    if (save.disabled) return;
    if (days <= left) { note.textContent = 'The link already lasts longer than that. Choose more days.'; return; }
    save.disabled = keep.disabled = true;
    const out = await act('link.extend', {id:link.id, days});
    if (!out.ok) { save.disabled = keep.disabled = false; note.textContent = out.text || 'That did not work. Try again.'; return; }
    await loadSharedLinks();
    if (shownAddon()) await loadAddon(shownAddon());
    const now = sharedLinks?.find(l => l.id === link.id)?.expires_at;
    window.orch.toast('Link extended.' + (now ? ' It ends on ' + day(now) + '.' : ''), 'ok');
    await window.orch.close(d);
  });
  actions.append(save);
  d.append(h('p', {className:'muted'}, 'The link stays the same.' + (link.expires_at ? ' It ends on ' + day(link.expires_at) + ' now.' : ' It has no end date.')), h('label', {className:'field'}, 'Keep it', keep), note, actions);
  window.orch.open(d);
}
async function sharedLinkAction(control) {
  if (snapshot || control.disabled) return;
  if (control.dataset.native === 'link-share') { shareDialog(); return; }
  const link = sharedLinks?.find(link => String(link.id) === control.dataset.linkId);
  if (!link) return;
  if (control.dataset.native === 'link-copy') {
    if (!link.copy) return;
    if (await window.UI.copyText(link.link)) window.orch.toast('Link copied.', 'ok'); else window.UI.showLink(link.link);
    return;
  }
  if (control.dataset.native === 'link-open') {
    if (!link.link) { window.orch.toast('This file has no link saved on this computer.', 'error'); return; }
    window.open(link.link, '_blank', 'noopener,noreferrer');
    return;
  }
  if (control.dataset.native === 'link-extend') { extendDialog(link); return; }
  const stop = control.dataset.native === 'link-stop';
  const send = async () => {
    control.disabled = true;
    const result = stop ? await act('link.stop', {id:link.id}) : await act('link.unpreview', {id:link.id});
    window.orch.toast(result.ok ? (stop ? 'Sharing stopped.' : 'Preview removed. Chats that already showed it may keep it.') : result.text || 'That did not work. Try again.', result.ok ? 'ok' : 'error');
    await loadSharedLinks();
    await loadAddon(shownAddon());
    control.disabled = false;
  };
  if (stop) settingsConfirm('Stop sharing ' + link.name + '?', 'The link stops working.', '', 'Stop sharing', send);
  else await send();
}
// Pin or unpin a shared file or an app on the shared-links page (ORCH-3484): kept on this computer, so it works while
// the link server is down. The page waits for it, then draws the view again (search, filter and open groups stay).
const PIN_NATIVE = /^(link|app)-(pin|unpin)$/;
async function pinAction(control) {
  if (snapshot || control.disabled) return;
  const [, kind, verb] = PIN_NATIVE.exec(control.dataset.native);
  const args = kind === 'link' ? {id:control.dataset.linkId} : {name:control.dataset.appName};
  // the toast names what was pinned: the row's name (a pushpin), the menu's title (its Pin item), else the id
  const name = control.closest('.mrow')?.querySelector('.mrow-title')?.textContent || control.closest('dialog')?.getAttribute('aria-label') || args.id || args.name;
  control.disabled = true; control.setAttribute('aria-busy', 'true');
  const result = await act(kind + '.' + verb, args);
  window.orch.toast(result.ok ? (verb === 'pin' ? `Pinned ${name}. It stays on top.` : `Unpinned ${name}.`) : result.text || 'That did not work. Try again.', result.ok ? 'ok' : 'error');
  await loadAddon(shownAddon());
  control.disabled = false; control.removeAttribute('aria-busy');
}
// Rebind after reconciliation: retained DOM nodes must use the current link data.
function bindAddonControls(host) {
  const down = isPublish(shownAddon()) && addonViews[shownAddon()]?.view?.notice_tone === 'warn';   // sharing can't be reached: share, extend and stop sharing wait
  host.querySelectorAll('[data-native]').forEach(control => {
    if (down && ['link-share', 'link-extend', 'link-stop', 'link-unpreview'].includes(control.dataset.native)) control.disabled = true;
    if (control.dataset.native === 'link-text') { control.oninput = () => { linkUi.text = control.value; }; return; }
    control.onclick = () => control.dataset.native === 'repeat' ? repeatsDialog() : control.dataset.native === 'link-connect' ? linkConnect(shownAddon()) : PIN_NATIVE.test(control.dataset.native) ? pinAction(control) : control.dataset.native.startsWith('app-') ? appAction(control) : sharedLinkAction(control);
  });
  // W-052: a list in pages: its two pager buttons and the notice's "Show older …" turn the page of the view on screen
  host.querySelectorAll('button[data-list-page]').forEach(b => { b.onclick = () => { if (OrchBlocks.listGo(b.dataset.listPage, Number(b.dataset.to))) addonPageTurn(shownAddon()); }; });
  host.querySelectorAll('button[data-addon-page]').forEach(b => { b.onclick = async () => {
    const id = shownAddon(), to = Number(b.dataset.addonPage);
    if (!id || !Number.isInteger(to) || to < 1) return;
    host.querySelectorAll('button[data-addon-page]').forEach(x => { x.disabled = true; });
    addonPageAt[id] = to;
    await loadAddon(id);
    if (shownAddon() === id) addonPageTurn(id);
  }; });
  host.querySelectorAll('button[data-list-older]').forEach(b => { b.onclick = () => { const id = shownAddon(); if (id && OrchBlocks.listOlder(addonViews[id]?.view?.blocks)) addonPageTurn(id); }; });
}


// Settings > Sign-in (ORCH-3032): this browser, how long a sign-in lasts, every signed-in device with Sign out, and
// Sign out everywhere. The list comes from GET /session/list (no secrets); a sign-out posts /session/end.
const signinUi = {data:null, loading:false, at:0, failed:false};
function signinLoad(force) {
  if (signinUi.loading || (!force && settingsAskedJustNow(signinUi))) return;
  signinUi.loading = true; signinUi.at = Date.now();
  fetch('/session/list', {cache:'no-store'}).then(r => r.ok ? r.json() : null).catch(() => null).then(data => {
    signinUi.loading = false;
    signinUi.failed = !data || !Array.isArray(data.sessions);
    signinUi.data = signinUi.failed ? signinUi.data : data;
    if (route().kind === 'settings') render();
  });
}
function signinDate(sec) { return window.UI?.stamp ? window.UI.stamp(new Date(sec * 1000), {time:false}) : ''; }
async function signinEnd(body, own) {
  const res = await fetch('/session/end', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)}).catch(() => null);
  if (!res || !res.ok) {
    const said = res ? (await res.text().catch(() => '')).slice(0, 200) : '';
    window.orch.toast(said || 'That did not work. Try again.', 'error');
    signinLoad(true);
    return;
  }
  const out = await res.json().catch(() => ({}));
  if (own || out.self) { try { localStorage.removeItem('orch_page_secret'); } catch (e) { /* none */ } location.reload(); return; }
  window.orch.toast('Signed out.', 'ok');
  signinLoad(true);
}
function signinRow(s) {
  const how = s.door === 'token' ? 'with a token' : s.door === 'password' ? 'with password and code'
    : s.via ? 'with ' + s.via : 'with a sign-in link';  // via: the relay's name (ORCH-3033)
  const who = s.person ? clean(s.person) + ' \u00b7 ' : '';
  const used = s.this ? 'In use now' : 'Last used ' + fmtAgo(new Date(s.last_used * 1000).toISOString());
  const out = button('Sign out', 'outline sm', () => signinEnd({sid:s.sid}, s.this));
  out.dataset.key = 'signin-out-' + s.sid;
  out.setAttribute('aria-label', 'Sign out ' + (s.device || 'this browser'));
  return h('div', {className:'card-row', 'data-key':'signin-row-' + s.sid},
    h('div', {className:'grow'}, h('p', {}, settingsText('strong', {}, s.device || 'A browser'), s.this ? ' ' : null, s.this ? h('span', {className:'chip success'}, 'This device') : null),
      settingsText('p', {className:'meta'}, who + 'Signed in ' + how + ' \u00b7 ' + used + ' \u00b7 until ' + signinDate(s.until))),
    out);
}
function signinPanel() {
  if (settingsTab === 'signin') signinLoad();
  const data = signinUi.data, rows = array(data?.sessions);
  const everywhere = button('Sign out everywhere', 'danger sm', () => settingsConfirm('Sign out everywhere?', 'Every device is signed out, this one too. Each one signs in again.', '', 'Sign out everywhere', () => signinEnd({all:true}, true)));
  everywhere.dataset.key = 'signin-everywhere';
  everywhere.disabled = !rows.length;
  return [
    h('div', {className:'stack', 'data-key':'signin-stay'}, h('h2', {className:'set-sub'}, 'Sign-in'),
      h('div', {className:'card'}, h('div', {className:'card-row name-row'}, h('span', {className:'set-label'}, 'Stay signed in'),
        h('div', {className:'grow set-ctl'}, settingsText('p', {}, 'Sign-in lasts ' + (data?.idle_days || 30) + ' days and renews on use.'),
          settingsText('p', {className:'meta'}, 'After ' + (data?.cap_days || 180) + ' days each device signs in once more.'))))),
    h('div', {className:'stack', 'data-key':'signin-devices'},
      h('div', {className:'row between'}, h('h2', {className:'set-sub'}, 'Signed-in devices'), everywhere),
      h('div', {className:'card'},
        !data && !signinUi.failed ? h('div', {className:'card-row'}, h('div', {className:'grow'}, aboutLoading('Loading the signed-in devices\u2026', 2, 'signin-loading')))
          : !data ? settingsLoadFailed('signin', 'The signed-in devices could not be loaded.', () => { signinUi.failed = false; signinLoad(true); if (pwUi.failed) pwLoad(true); render(); })
          : rows.length ? rows.map(signinRow)
          : h('div', {className:'card-row'}, settingsText('p', {className:'meta', 'data-key':'signin-empty'}, 'No device is signed in.')))),
    passwordCard(),
    deviceLinkCard()];
}

// Settings > Sign-in > Password sign-in (ORCH-3035, Login 2): the people who sign in on the network address with
// name, password and authenticator code. Everyone sees their own recovery codes count, New recovery codes and New
// authenticator; a person who manages people also invites, resets and removes, and sees the recent sign-in activity. A
// change asks for a fresh code when the sign-in is older than 10 minutes (step-up). Links and codes live only in
// the open dialog: never in page state, storage or diagnostics.
const pwUi = {data:null, loading:false, at:0, failed:false};
function pwLoad(force) {
  if (pwUi.loading || (!force && settingsAskedJustNow(pwUi))) return;
  pwUi.loading = true; pwUi.at = Date.now();
  fetch('/signin/people', {cache:'no-store'}).then(r => r.ok ? r.json() : null).catch(() => null).then(data => {
    pwUi.loading = false; pwUi.failed = !data;
    if (data) pwUi.data = data;
    render();
  });
}
// POST a change; a 401 asks for the authenticator code once (step-up), then sends again with it
async function pwPost(path, body) {
  const send = extra => fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({...body, ...extra})}).catch(() => null);
  let res = await send({});
  if (res && res.status === 401) {
    const code = await pwAskCode();
    if (!code) return null;
    res = await send({code});
  }
  if (!res || !res.ok) {
    window.orch.toast(res ? (await res.text().catch(() => '')).slice(0, 200) || 'That did not work. Try again.' : 'That did not work. Try again.', 'error');
    return null;
  }
  return res.json().catch(() => ({}));
}
function pwAskCode() {
  return new Promise(done => {
    const {d, actions} = dialog('Confirm with your code', 'dialog', 'settings-other');
    const input = h('input', {className:'input door-code', id:'pw-step-code', inputmode:'numeric', autocomplete:'one-time-code', maxlength:'6'});
    const ok = h('button', {type:'submit', className:'btn primary'}, 'Confirm');
    let sent = null;
    const form = h('form', {className:'stack'}, settingsText('p', {}, 'Type the code from your authenticator app to make this change.'),
      h('div', {className:'field'}, h('label', {htmlFor:'pw-step-code'}, '6-digit code'), input), actions);
    form.addEventListener('submit', e => { e.preventDefault(); sent = input.value.replace(/\s/g, ''); if (sent) window.orch.close(d); });
    actions.append(ok);
    d.addEventListener('close', () => done(sent), {once:true});
    d.append(form);
    window.orch.open(d);
    setTimeout(() => input.focus(), 0);
  });
}
function pwShowLink(title, text, fragment, hours) {
  const url = new URL(location.origin); url.pathname = '/'; url.hash = fragment;
  const {d, actions} = dialog(title, 'dialog dialog-fit', 'settings-other');
  const copy = h('button', {type:'button', className:'btn primary'}, 'Copy link');
  copy.onclick = () => window.UI.copy(url.href);
  const body = h('div', {className:'dialog-body stack'}, settingsText('p', {}, text),
    settingsText('p', {className:'meta'}, 'Works once, for ' + hours + '. Send it only to that person.'));
  const svg = window.OrchQR?.svg(url.href);
  if (svg) { const qr = h('div', {className:'device-qr', role:'img', 'aria-label':'Scan to open the link'}); qr.append(svg); body.append(qr); }
  actions.append(copy);
  d.append(body, actions);
  window.orch.open(d);
}
function pwShowCodes(codes) {
  const {d, actions} = dialog('Your new recovery codes', 'dialog dialog-fit', 'settings-other');
  const list = h('ol', {className:'door-codes', 'aria-label':'Recovery codes'}, ...codes.map(c => h('li', {}, c)));
  const copy = h('button', {type:'button', className:'btn primary'}, 'Copy');
  copy.onclick = () => window.UI.copy('Recovery codes\n' + codes.join('\n') + '\n');
  d.append(h('div', {className:'dialog-body stack'}, settingsText('p', {}, 'Save these codes. Each one works once if you lose your phone; the old ones no longer work.'), list), actions);
  actions.append(copy);
  window.orch.open(d);
}
async function pwNewAuthenticator() {
  const got = await pwPost('/signin/authenticator', {});
  if (!got || !window.UI?.doorSetup) return;
  const node = window.UI.doorSetup({
    title: 'New authenticator', text: 'Connect your authenticator app. The old one stops working once this one does.', app: got,
    onCode: async code => {
      const r = await fetch('/signin/authenticator/finish', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({code})}).catch(() => null);
      if (!r || !r.ok) return r ? (await r.text().catch(() => '')).slice(0, 200) || 'That did not work. Try again.' : 'That did not work. Try again.';
      return r.json();
    },
    onDone: () => { node.remove(); window.orch.toast('Your new authenticator works. Other devices were signed out.', 'ok'); pwLoad(true); signinLoad(true); },
  });
  node.dataset.testid = 'new-authenticator';
  document.body.append(node);
}
function pwInvite() {
  const {d, actions} = dialog('Invite someone', 'dialog', 'settings-other');
  const name = h('input', {className:'input', id:'pw-invite-name', maxlength:'40', autocomplete:'off'});
  const admin = h('input', {type:'checkbox', id:'pw-invite-admin'});
  const ok = h('button', {type:'submit', className:'btn primary'}, 'Make invite link');
  const form = h('form', {className:'stack'},
    h('div', {className:'field'}, h('label', {htmlFor:'pw-invite-name'}, 'Their name'), name),
    h('label', {className:'row'}, admin, 'Can manage people (invite, reset, remove)'), actions);
  actions.append(ok);
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const n = name.value.trim(); if (!n) { name.focus(); return; }
    ok.disabled = true;
    // ORCH-3709: the dialog stays open until the invite is made, so a refusal or a cancelled code keeps the name
    const got = await pwPost('/signin/invite', {name:n, admin:admin.checked});
    ok.disabled = false;
    if (got) { await window.orch.close(d); pwShowLink('Invite link for ' + n, 'Send this link to ' + n + '. It sets up their sign-in with a password and an authenticator app.', got.fragment, '24 hours'); pwLoad(true); }
  });
  d.append(form);
  window.orch.open(d);
  setTimeout(() => name.focus(), 0);
}
function pwPersonRow(p, me) {
  const tags = [p.owner ? h('span', {className:'chip'}, 'Owner') : p.admin ? h('span', {className:'chip'}, 'Manages people') : null,
    p.ready ? null : h('span', {className:'chip warning'}, 'Not set up yet')].filter(Boolean);
  const acts = [];
  if (me?.admin && p.id !== me.id) {
    const reset = button('Reset', 'outline sm', () => settingsConfirm('Reset the sign-in of ' + p.name + '?', p.name + ' is signed out everywhere and gets a new link to choose a password and an authenticator again.', '', 'Reset', async () => {
      const got = await pwPost('/signin/reset', {id:p.id});
      if (got) return () => { pwShowLink('Reset link for ' + p.name, 'Send this link to ' + p.name + '.', got.fragment, '10 minutes'); pwLoad(true); };
      return null;
    }));
    reset.setAttribute('aria-label', 'Reset the sign-in of ' + p.name); reset.dataset.key = 'pw-reset-' + p.id;
    acts.push(reset);
    if (!p.owner) {
      const rm = button('Remove', 'ghost sm', () => settingsConfirm('Remove ' + p.name + '?', p.name + ' is signed out everywhere and can no longer sign in here.', '', 'Remove', async () => {
        const got = await pwPost('/signin/remove', {id:p.id});
        if (got) return () => { window.orch.toast(p.name + ' was removed.', 'ok'); pwLoad(true); };
        return null;
      }));
      rm.setAttribute('aria-label', 'Remove ' + p.name); rm.dataset.key = 'pw-remove-' + p.id;
      acts.push(rm);
    }
  }
  return h('div', {className:'card-row', 'data-key':'pw-person-' + p.id},
    h('div', {className:'grow'}, h('p', {}, settingsText('strong', {}, p.name), ...tags.flatMap(t => [' ', t]))), ...acts);
}
const PW_WHAT = {signed_in:'signed in', signed_in_recovery:'signed in with a recovery code', wrong_password:'wrong password', wrong_code:'wrong code',
  wrong_recovery:'wrong recovery code', set_up:'set up sign-in', reset:'sign-in was reset', reset_done:'set up sign-in again', removed:'was removed',
  invited:'invited someone', new_authenticator:'new authenticator', new_recovery_codes:'new recovery codes'};
function passwordCard() {
  if (snapshot) return null;
  if (settingsTab === 'signin') pwLoad();
  const data = pwUi.data, me = data?.me, people = array(data?.people);
  // not read: say so, once (when the devices above did not load either, their Try again asks for both)
  if (!data && pwUi.failed && signinUi.data) return h('section', {className:'stack', 'data-key':'pw-signin'}, h('h2', {className:'set-sub'}, 'Password sign-in'),
    h('div', {className:'card'}, settingsLoadFailed('pw', 'The people who sign in with a password could not be loaded.', () => { pwLoad(true); render(); }, pwUi.loading)));
  if (!data || (!me && !people.length)) return null;  // nobody signs in with a password here: nothing to show
  const mine = me ? h('div', {className:'card-row', 'data-key':'pw-me'},
    h('div', {className:'grow'}, settingsText('p', {}, 'You sign in as ' + me.name + ' with password and code.'),
      settingsText('p', {className:'meta'}, me.recovery_left + ' of 10 recovery codes left.')),
    button('New recovery codes', 'outline sm', async () => { const got = await pwPost('/signin/recovery-codes', {}); if (got?.recovery) { pwShowCodes(got.recovery); pwLoad(true); } }),
    button('New authenticator', 'outline sm', pwNewAuthenticator)) : null;
  const invite = me?.admin ? button('Invite someone', 'outline sm', pwInvite) : null;
  if (invite) invite.dataset.key = 'pw-invite';
  const log = array(data.log).slice(0, 8);
  return h('section', {className:'stack', 'data-key':'pw-signin'},
    h('div', {className:'row between'}, h('h2', {className:'set-sub'}, 'Password sign-in'), invite),
    h('div', {className:'card'}, mine, ...people.map(p => pwPersonRow(p, me))),
    log.length ? h('details', {className:'meta', 'data-key':'pw-log'}, settingsText('summary', {}, 'Recent activity'),
      h('ul', {className:'stack-sm'}, ...log.map(e => settingsText('li', {}, signinDate(e.at) + ' \u00b7 ' + (e.name || 'Unknown name') + ' ' + (PW_WHAT[e.what] || e.what) + (e.by ? ' (by ' + e.by + ')' : ''))))) : null);
}
// Kept only in the open dialog: sign-in links never enter page state, storage or diagnostics.
function deviceLinkCard() {
  // only the sign-in link's own session makes this link (an old token, password or relay sign-in signs in again its own way)
  // (ORCH-2571) and a browser that may only read cannot make one either
  if (snapshot || window.orchLogin?.token() || window.orchLogin?.ownName?.() || window.orchLogin?.viewOnly?.()) return null;
  const button = h('button', {type:'button', className:'btn outline sm'}, 'Create sign-in link');
  button.onclick = async () => {
    button.disabled = true; button.textContent = 'Creating link…';
    try {
      const res = await fetch('/session/device-link', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
      if (!res.ok) {
        // a refusal carries the server's own sentence (who may make the link); anything else the plain one
        const said = res.status === 403 ? (await res.text().catch(() => '')).slice(0, 200) : '';
        throw new Error(said || 'The sign-in link could not be made. Try again.');
      }
      const data = await res.json();
      const url = new URL(data.base || location.origin); url.pathname = '/'; url.hash = data.fragment;
      const link = h('a', {className:'text-link', href:url.href, target:'_blank', rel:'noopener noreferrer'}, 'Open dashboard');
      const copy = h('button', {type:'button', className:'btn primary'}, 'Copy sign-in link');
      copy.onclick = () => window.UI.copy(url.href);
      const close = h('button', {type:'button', className:'btn outline'}, 'Close');
      const body = h('div', {className:'dialog-body stack'},
        h('p', {}, 'Scan the code or copy the link to your other device. Both devices need access to this workspace’s network.'),
        h('p', {className:'meta'}, 'Valid for ' + Math.ceil(data.valid_seconds / 60) + ' minutes, once. Creating another link replaces this one.'), link);
      const svg = window.OrchQR?.svg(url.href);
      if (svg) { const qr = h('div', {className:'device-qr', role:'img', 'aria-label':'Scan to open the dashboard'}); qr.append(svg); body.append(qr); }
      const dialog = h('dialog', {className:'dialog dialog-fit', 'aria-labelledby':'device-link-title'}, h('h2', {id:'device-link-title'}, 'Open on another device'), body,
        h('div', {className:'actions'}, close, copy));
      close.onclick = () => window.orch.close(dialog);
      dialog.addEventListener('close', () => dialog.remove(), {once:true});
      button.disabled = false; button.textContent = 'Create sign-in link';
      button.focus();
      document.body.append(dialog); window.orch.open(dialog);
    } catch (error) { window.orch.toast(error.message, 'error'); }
    finally { button.disabled = false; button.textContent = 'Create sign-in link'; }
  };
  return h('section', {className:'stack', 'data-key':'device-link'}, h('h2', {className:'set-sub'}, 'Open on another device'),
    h('div', {className:'card pad stack-sm'}, h('p', {}, 'Make a one-time sign-in link for your other computer or phone.'), button));
}
