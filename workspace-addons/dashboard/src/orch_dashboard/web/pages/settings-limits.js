'use strict';
// ORCH-4150: the settings that were terminal-only, on Settings in the places of layout M (words approved on ORCH-4146
// q3): Limits and Safety rules are tabs of their own, Finishing and review sits on What helpers may do, Problem
// reports become tickets on Report a problem. Every row says who may change it; the words and the values come from
// settings.setting_rules (orch.settingrules), the one table `orch config set` checks too, so page and terminal agree.
// A row whose setting the core does not list (an older core) is not shown. Everything saves at once through one op
// (setting.set); numbers are picked from a list, never typed.

const SL_WHO = {person:'Only you', stricter:'Helpers may only make it stricter', helper:'Helpers may change it'};
const SL_SWITCH_WHO = {person:'Only you turn this on', stricter:'Only you turn this on'};
const slMinutes = v => v < 60 ? v + ' min' : v % 1440 === 0 ? (v / 1440) + (v === 1440 ? ' day' : ' days') : v % 60 === 0 ? (v / 60) + (v === 60 ? ' hour' : ' hours') : v + ' min';
// key: n name, say one line, o the choices (num), w the words of a value, sw on/off values (switch), pick [value, words]
const SL = {
  'workflow.prepare_daily_limit': {n:'Tickets prepared per day', say:'Stops preparing after this many in one day.', o:[0, 5, 10, 20, 30, 50, 100], w:v => v === 0 ? 'Off' : String(v)},  // 0 = none prepared at all, not no limit
  // ORCH-4530 (owner pick A): one number for everything orch starts by itself, the budget start included
  'workspace.auto_max': {n:'Helpers working at once', say:'orch starts no more helpers on its own while this many work, yours counted too. Your own Start always goes.', o:[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20]},
  'workspace.background_max': {n:'Background tasks', say:'How many small background tasks run at once. They wait while this computer is busy.', o:[1, 2, 3, 4, 6, 8, 12, 16]},
  'workspace.helpers_priority': {n:'Helpers give way to other programs', say:'When the computer is full, this workspace’s helpers and all they start get the processor last. Counts for helpers that start from now on.', sw:['low', 'normal']},
  'workspace.live_idle_minutes': {n:'Close a quiet live session after', say:'Time without anything happening before a live session closes.', o:[10, 15, 30, 60, 120, 240, 480, 1440], w:slMinutes},
  // ORCH-5017: one name per setting, the same on Tickets > Queue (pages/queue.js) and in docs/wording.md
  'workflow.budget_cap_percent': {n:'Use of the weekly budget', say:'orch starts no new ticket by itself once this much of the week is used.', o:[50, 55, 60, 65, 70, 75, 80, 85, 90, 95, 100], w:v => 'up to ' + v + ' %'},
  'workflow.dispatcher': {n:'Start tickets by themselves', say:'orch starts To do tickets on its own, up to Helpers working at once, and slower while the week’s budget goes too fast.', sw:['on', 'off']},
  'github.merge_per_hour': {n:'Merges', o:[5, 10, 20, 30, 60, 120]},
  'github.pr_per_hour': {n:'Pull requests', o:[5, 10, 20, 30, 60, 120]},
  'github.comment_per_hour': {n:'Comments', o:[5, 10, 20, 30, 60, 120]},
  'github.other_per_hour': {n:'Other writes', o:[5, 10, 20, 30, 60, 120]},
  'workspace.ios_builds': {n:'iPhone app builds', say:'Where iPhone apps are built. “Build server only” keeps this computer free.', pick:[['ci', 'Build server only'], ['here', 'On this computer too']]},
  'workspace.protected_machines': {n:'Protected machines', say:'Computers and servers a helper must never reach, except in a release step.'},
  'workflow.reviewer_answers': {n:'Reviewer answers routine questions', say:'Questions with one clear suggested answer are answered for you after 30 minutes.', sw:['on', 'off']},
  'workflow.reviewer_look': {n:'Second look on bigger work', say:'A second helper reads bigger changes before they reach you.', sw:['on', 'off']},
  'workflow.decision_first': {n:'Review cards start with the decision', say:'The question and the buttons come first, the details below.', sw:['on', 'off']},
  'workflow.sort': {n:'Sort incoming items to a ticket', say:'A small model guesses which ticket a new message or file belongs to. Nothing moves by itself.', sw:['suggest', 'off']},
  ...Object.fromEntries([['small_bug', 'Small bug'], ['bug', 'Bug'], ['small_feature', 'Small feature'], ['feature', 'New feature'], ['draft', 'Draft or design'], ['other', 'Other']]
    .map(([k, n]) => ['models.' + k, {n, pick:[['auto', 'orch picks'], ['haiku', 'Small model · Haiku'], ['sonnet', 'Big model · Sonnet'], ['opus', 'Biggest model · Opus'], ['fable', 'Design model · Fable']]}])),
  'diag.report_tickets': {n:'Problem reports become tickets', say:'A saved problem report opens a ticket, so a helper looks into it.', sw:['on', 'off']},
  // Notifications: what your phone is told about (orch.notify)
  'notify.questions': {n:'Questions that wait for me', say:'A question a helper asked you.', sw:['on', 'off']},
  'notify.budget': {n:'Budget nearly used', say:'Usage’s warning when an account runs out soon or every account is full or at its stop.', sw:['on', 'off']},
  'notify.logins': {n:'Logins that run out', say:'A login, connection or key a helper needs stops working or ends soon.', sw:['on', 'off']},
  'notify.quiet': {n:'Quiet hours', say:'Nothing is sent then, except a login that runs out today. One summary follows.'},
};
const slRule = (settings, key) => array(settings?.setting_rules).find(r => r && r.key === key) || null;
const slBusy = key => snapshot || settingsBusy.has('set:' + key);
// The value shown: the one being saved, else the one in force.
const slNow = (settings, key) => settingsPending.has('set:' + key) ? settingsPending.get('set:' + key) : slRule(settings, key)?.value;
// ORCH-4802: a page that says once, at its top, who may change its rows (`slSaid`) repeats it on no row; a row with
// another rule still says so.
let slSaid = null;
function slUnder(rule, build) { slSaid = rule; try { return build(); } finally { slSaid = null; } }
function slWho(settings, key, isSwitch = false) {
  const r = slRule(settings, key);
  if (r && r.rule === slSaid) return null;
  const words = isSwitch && SL_SWITCH_WHO[r?.rule] ? SL_SWITCH_WHO[r.rule] : SL_WHO[r?.rule] || '';
  return words ? settingsText('p', {className:'meta', 'data-key':'set-who-' + key}, words) : null;
}
// The choices of a number, with the value in force added when it is not one of them (set at the terminal).
function slChoices(key, now) {
  const o = SL[key].o.slice();
  if (Number.isInteger(now) && !o.includes(now)) o.push(now);
  return o.sort((a, b) => a - b);
}
function slSelect(settings, key, label) {
  const now = slNow(settings, key), d = SL[key];
  const pick = h('select', {className:'input copies-max', 'aria-label':label || d.n, 'data-setting-num':key, 'data-key':'set-num-' + key, disabled:slBusy(key)},
    slChoices(key, now).map(v => h('option', {value:String(v)}, d.w ? d.w(v) : String(v))));
  pick.value = Number.isInteger(now) ? String(now) : '';
  return pick;
}
function slSwitch(settings, key) {
  const d = SL[key], on = slNow(settings, key) === true || slNow(settings, key) === d.sw[0];
  return [h('span', {className:'switch-text', 'aria-hidden':'true'}, on ? 'On' : 'Off'),
    h('button', {type:'button', className:'switch', role:'switch', 'aria-label':d.n, 'aria-checked':on, 'data-action':'setting-switch', 'data-setting':key, 'data-key':'set-switch-' + key, disabled:slBusy(key)})];
}
// One row: name, what it does, who may change it, and its control (a switch or a list of numbers). Limits says who
// may change its rows once, in its first line (ORCH-5017): its rows pass who = false.
function slRow(settings, key, extra = null, who = true) {
  if (!slRule(settings, key)) return null;
  const d = SL[key];
  return h('div', {className:'card-row', 'data-key':'set-row-' + key},
    h('div', {className:'grow'}, h('h3', {}, d.n, ' ', settingsSaving('set:' + key)), d.say ? settingsText('p', {className:'meta'}, d.say) : null, who ? slWho(settings, key, !!d.sw) : null, extra),
    d.sw ? slSwitch(settings, key) : slSelect(settings, key));
}
const slCard = (key, rows) => { const shown = rows.filter(Boolean); return shown.length ? h('div', {className:'card', 'data-key':'settings-card-' + key}, shown) : null; };

// ---- Limits: every cap in one place, in three cards (ORCH-5017): Helpers, Money, This computer. Each setting has
// the name Tickets > Queue uses for its quick control, and both pages send the same commands.
const slLimitRow = (settings, key, extra = null) => slRow(settings, key, extra, false);
// Helpers: the number orch starts by itself (ORCH-4530) with the line of what it means right now, the hard limit
// for every start (Never more than, settings.js), and the switch that lets orch start tickets.
function slHelpersCard(settings) {
  const now = settings?.helpers_now;
  const line = now && typeof now.line === 'string' ? settingsText('p', {'data-key':'set-helpers-now'}, now.line) : null;
  const busy = !/computer is busy|Monitor:/.test(now?.line || '') && typeof state === 'object' && window.DashHelpers.computerBusy(state?.needs);  // the line may say it already
  const hint = busy ? settingsText('p', {className:'meta', 'data-key':'set-helpers-busy'}, busy) : null;
  return slCard('helpers', [slLimitRow(settings, 'workspace.auto_max', [line, hint]), neverMoreRow(settings), slLimitRow(settings, 'workflow.dispatcher'), slIdle(settings, 'workflow.dispatcher', 'Nothing starts by itself')]);
}
// ORCH-5761: the switch is on and nothing here does what it says: one row under it, with the way out
function slIdle(settings, key, say) {
  const on = slNow(settings, key) === true || slNow(settings, key) === 'on';
  const line = on && typeof switchIdle === 'function' ? switchIdle(settings, settings?.passes_run, [key], say, 'set-idle-' + key) : null;
  return line ? h('div', {className:'card-row'}, h('div', {className:'grow'}, line)) : null;
}
// Money: how much of the week orch uses, where each account stops, and preparing new tickets beside its daily cap.
// Where each subscription stops is set in one place, Change rules on the Usage page (owner, ORCH-4914): the row links
// there and holds no field. Only while the Usage add-on is on.
function slStopsRow(settings) {
  if (snapshot || !array(settings?.addons).some(a => a.name === 'usage' && a.active)) return null;
  return h('div', {className:'card-row', 'data-key':'set-row-stops'},
    h('div', {className:'grow'}, h('h3', {}, 'Where each account stops'),
      settingsText('p', {className:'meta', 'data-key':'set-stops-line'}, 'Which one helpers use first, and where each one stops taking new helpers, is set on the Usage page with Change rules.')),
    h('a', {className:'btn outline sm', href:'#addon/usage', 'data-key':'settings-stops-link'}, 'Open Usage'));
}
function slMoneyCard(settings) {
  const b = settings?.budget;
  const used = b && Number.isFinite(b.used) ? settingsText('p', {'data-key':'set-budget-line'}, b.used + ' % of this week used, ' + b.word + '.') : null;
  return slCard('money', [slLimitRow(settings, 'workflow.budget_cap_percent', used), slStopsRow(settings),
    typeof prepareRow === 'function' ? prepareRow(settings) : null, slLimitRow(settings, 'workflow.prepare_daily_limit')]);
}
function slGithubCard(settings) {
  const keys = ['github.merge_per_hour', 'github.pr_per_hour', 'github.comment_per_hour', 'github.other_per_hour'].filter(k => slRule(settings, k));
  if (settings?.pull_requests !== true || !keys.length) return null;
  return h('div', {className:'card', 'data-key':'settings-card-github'},
    h('div', {className:'card-row'}, h('div', {className:'grow'}, h('h3', {}, 'Writes to GitHub per hour'),
      settingsText('p', {className:'meta'}, 'Helpers wait for a free slot when they reach one of these.'))),
    keys.map(k => h('div', {className:'card-row', 'data-key':'set-row-' + k}, h('div', {className:'grow'}, h('span', {}, SL[k].n, ' ', settingsSaving('set:' + k))), slSelect(settings, k))));
}
function settingsLimitsPage(settings) {
  return [settingsText('p', {className:'meta', 'data-key':'set-limits-who'}, 'Every cap in one place. A helper may lower these; only you raise them.'),
    namedSection('limits-helpers', 'Helpers', slHelpersCard(settings)),
    namedSection('limits-money', 'Money', slMoneyCard(settings)),
    namedSection('limits-computer', 'This computer', slCard('limits', ['workspace.background_max', 'workspace.helpers_priority', 'workspace.live_idle_minutes'].map(k => slLimitRow(settings, k))), slGithubCard(settings))];
}

// ---- Safety rules: what no helper may ever touch. Only a person changes these.
let slMachinesEditing = false;
const slMachineList = text => String(text || '').split(/[\s,]+/).map(s => s.trim()).filter(Boolean);
const SL_MACHINE = /^[A-Za-z0-9][A-Za-z0-9.:-]{0,252}$/;  // as the core: a name or address, host:port too
function slMachinesRow(settings) {
  const key = 'workspace.protected_machines';
  if (!slRule(settings, key)) return null;
  const list = array(slNow(settings, key)).map(String), d = SL[key];
  const shown = slMachinesEditing && !snapshot
    ? h('div', {className:'stack set-ctl', 'data-key':'set-machines-edit'},
      h('textarea', {className:'input', rows:'4', 'aria-label':'Protected machines, one per line', 'data-key':'set-machines-text', spellcheck:'false'}, list.join('\n')),
      settingsText('p', {className:'meta'}, 'One name or address per line, like shop.example.com or 10.0.0.5:22. At most 20.'),
      h('div', {className:'acts'}, settingsText('button', {type:'button', className:'btn sm primary', 'data-action':'setting-machines-save', 'data-key':'set-machines-save', disabled:slBusy(key)}, 'Save'),
        settingsText('button', {type:'button', className:'btn sm ghost', 'data-action':'setting-machines-cancel', 'data-key':'set-machines-cancel'}, 'Cancel')))
    : list.length ? h('div', {className:'row', 'data-key':'set-machines-list'}, list.map(m => settingsText('span', {className:'chip outline'}, m)))
    : settingsText('p', {className:'meta', 'data-key':'set-machines-none'}, 'None yet. Helpers may reach any machine they have access to.');
  return h('div', {className:'card-row', 'data-key':'set-row-' + key},
    h('div', {className:'grow'}, h('h3', {}, d.n, ' ', settingsSaving('set:' + key)), settingsText('p', {className:'meta'}, d.say), slWho(settings, key), shown),
    slMachinesEditing || snapshot ? null : settingsText('button', {type:'button', className:'btn outline sm', 'data-action':'setting-machines-edit', 'data-key':'set-machines-open', disabled:slBusy(key)}, 'Edit'));
}
function slPick(settings, key, now) {
  const d = SL[key];
  const pick = h('select', {className:'input copies-max', 'aria-label':d.n, 'data-setting-pick':key, 'data-key':'set-pick-' + key, disabled:slBusy(key)},
    d.pick.map(([v, words]) => h('option', {value:v}, words)));
  pick.value = d.pick.some(p => p[0] === now) ? now : d.pick[0][0];
  return pick;
}
function slIosRow(settings) {
  const key = 'workspace.ios_builds';
  if (!slRule(settings, key)) return null;
  const d = SL[key], pick = slPick(settings, key, slNow(settings, key) === 'ci' ? 'ci' : 'here');
  return h('div', {className:'card-row', 'data-key':'set-row-' + key},
    h('div', {className:'grow'}, h('h3', {}, d.n, ' ', settingsSaving('set:' + key)), settingsText('p', {className:'meta'}, d.say), slWho(settings, key)), pick);
}
// ORCH-4899 (the owner's pick A): both rules matter only for software work, so they sit in one closed line that names
// them, with how many machines are protected. The page keeps an open line open when it draws again (app.js, details).
function slSoftwareFold(settings) {
  const machines = slMachinesRow(settings), ios = slIosRow(settings), rows = [machines, ios].filter(Boolean);
  if (!rows.length) return null;
  const n = machines ? array(slNow(settings, 'workspace.protected_machines')).length : 0;
  const names = [machines ? (n ? n + ' protected machine' + (n === 1 ? '' : 's') : 'protected machines') : '', ios ? 'iPhone app builds' : ''].filter(Boolean);
  return h('details', {className:'plan-group space-notes-fold', 'data-key':'settings-card-safety'},
    h('summary', {className:'plan-group-h', 'data-key':'settings-safety-software'}, h('h2', {}, 'For software projects'),
      settingsText('span', {className:'meta'}, rows.length + (rows.length === 1 ? ' rule: ' : ' rules: ') + names.join(', ')), h('span', {className:'chev', 'aria-hidden':'true'})),
    rows);
}
function settingsSafetyPage(settings) {
  // "already ask" is true only while Do risky things says Asks first
  const asks = settings?.permissions !== 'full';
  return [settingsText('p', {className:'meta'}, 'What no helper may ever touch, whatever else you allow.'),
    h('p', {'data-key':'settings-safety-say'}, 'Nothing to set here for most workspaces. ', asks ? 'Helpers already ask before anything that cannot be undone.' : null),
    slSoftwareFold(settings)];
}

// ---- Model for each kind of work (Your helper): a rule per kind; a person's model on a ticket still wins.
const SL_MODEL_KEYS = ['small_bug', 'bug', 'small_feature', 'feature', 'draft', 'other'].map(k => 'models.' + k);
function modelKindsCard(settings) {
  const keys = SL_MODEL_KEYS.filter(k => slRule(settings, k));
  if (!keys.length) return null;
  // ORCH-4891: the helper chosen here takes no model (a person's own command, or a tool without a model choice): one line, the start panel's words
  if (array(settings?.agents).some(a => a?.chosen === true && a.models === false)) {
    return namedSection('models', 'Model for each kind of work', h('div', {className:'card', 'data-key':'settings-card-models'},
      h('div', {className:'card-row'}, settingsText('p', {className:'meta', 'data-key':'set-models-own'}, 'This tool uses its own model.'))));
  }
  return namedSection('models', 'Model for each kind of work', h('div', {className:'card', 'data-key':'settings-card-models'},
    h('div', {className:'card-row'}, h('div', {className:'grow'},
      settingsText('p', {className:'meta'}, 'A model you pick on a ticket comes first, then this list, then orch’s guess from the ticket. A helper may still move its own ticket up, with a reason.'),
      slWho(settings, keys[0]))),
    keys.map(k => h('div', {className:'card-row', 'data-key':'set-row-' + k}, h('div', {className:'grow'}, h('span', {}, SL[k].n, ' ', settingsSaving('set:' + k))), slPick(settings, k, slNow(settings, k))))));
}

// ---- When helpers ask you (What helpers may do): the list helpers read before they ask. Only you edit it.
let slAskEditing = false;
function askWhenCard(settings) {
  const a = settings?.ask_when;
  if (!a || !Array.isArray(a.lines)) return null;
  const busy = snapshot || settingsBusy.has('askwhen');
  // ORCH-5451: a file that is there but cannot be read is named, never shown as orch's default list; Save would be refused, so no Edit
  const bad = typeof a.unreadable === 'string' && a.unreadable;
  const body = bad ? settingsText('p', {'data-key':'set-ask-unreadable'}, 'orch cannot read .orch/ask-when.md: ' + bad + '. Helpers read that file themselves, so orch’s default list does not count.')
    : slAskEditing && !snapshot
    ? h('div', {className:'stack', 'data-key':'set-ask-edit'},
      h('textarea', {className:'input', rows:String(Math.max(5, a.lines.length + 1)), 'aria-label':'When helpers ask you, one rule per line', 'data-key':'set-ask-text'}, a.lines.join('\n')),
      settingsText('p', {className:'meta'}, 'One rule per line. Other text in the file stays as it is.'),
      h('div', {className:'acts'}, settingsText('button', {type:'button', className:'btn sm primary', 'data-action':'ask-when-save', 'data-key':'set-ask-save', disabled:busy}, 'Save'),
        settingsText('button', {type:'button', className:'btn sm ghost', 'data-action':'ask-when-cancel', 'data-key':'set-ask-cancel'}, 'Cancel')))
    : h('ul', {className:'stack', 'data-key':'set-ask-list'}, a.lines.map(l => settingsText('li', {}, l)));
  const reset = a.own && !a.by_hand ? settingsText('button', {type:'button', className:'btn ghost sm', 'data-action':'ask-when-reset', 'data-key':'set-ask-reset', disabled:busy}, 'Back to orch’s default list') : null;
  return namedSection('ask-when', 'When helpers ask you', h('div', {className:'card', 'data-key':'settings-card-ask-when'},
    h('div', {className:'card-row' + (bad ? ' ad-row' : '')}, h('div', {className:'grow'},
      settingsText('p', {className:'meta', 'data-key':'set-ask-whose'}, bad ? 'Your own list, but it cannot be shown here.' : a.own ? 'Your list. Helpers ask you before a step that is:' : 'orch’s default list. Helpers ask you before a step that is:'),
      body, settingsText('p', {className:'meta'}, 'Only you. A helper may only propose a line.'), settingsSaving('askwhen')),
      snapshot ? null : bad ? reset : slAskEditing ? null : h('div', {className:'acts'},
        settingsText('button', {type:'button', className:'btn outline sm', 'data-action':'ask-when-edit', 'data-key':'set-ask-open', disabled:busy}, 'Edit'), reset))));
}
function askWhenEdit(on) { slAskEditing = on; render(); document.querySelector(on ? '[data-key="set-ask-text"]' : '[data-key="set-ask-open"]')?.focus(); }
async function askWhenSave() {
  const lines = String(document.querySelector('[data-key="set-ask-text"]')?.value || '').split('\n').map(s => s.trim()).filter(Boolean);
  if (!lines.length) { window.orch.toast('Write at least one line, or go back to orch’s default list.', 'error'); return; }
  if (lines.length > 30 || lines.some(l => l.length > 200)) { window.orch.toast('Use at most 30 lines, each under 200 characters.', 'error'); return; }
  const result = await settingsSend('askwhen.set', {lines}, 'askwhen');
  if (result?.ok) { window.orch.toast('Saved.', 'ok'); askWhenEdit(false); }
}
function askWhenReset() {
  settingsConfirm('Back to orch’s default list?', 'Helpers then ask before the five steps orch lists. Your list is kept as a copy in the workspace, so it can be brought back.', '', 'Use the default list', async () => {
    const result = await settingsSend('askwhen.reset', {}, 'askwhen');
    if (result?.ok) return () => { window.orch.toast('Back to orch’s default list.', 'ok'); document.querySelector('[data-key="set-ask-open"]')?.focus(); };
  });
}

// ---- What finished work must show (ORCH-4329): one line per kind of work, checked by orch at the move to Review.
// Only you edit it; the line under the list says what orch understood.
let slProofEditing = false;
function proofListCard(settings) {
  const p = settings?.proof_list;
  if (!p || !Array.isArray(p.lines)) return null;
  const busy = snapshot || settingsBusy.has('prooflist'), bad = typeof p.unreadable === 'string' && p.unreadable;
  const editing = slProofEditing && !snapshot && !bad;
  const body = editing
    ? h('div', {className:'stack', 'data-key':'set-proof-edit'},
      h('textarea', {className:'input', rows:String(Math.max(6, p.lines.length + 1)), 'aria-label':'What finished work must show, one kind of work per line', 'data-key':'set-proof-text'}, p.lines.join('\n')),
      settingsText('p', {className:'meta'}, 'One kind of work per line. Words you can use: ' + array(p.words).join(', ') + '. Add (welcome) after a word that is only nice to have.'),
      h('div', {className:'acts'}, settingsText('button', {type:'button', className:'btn sm primary', 'data-action':'proof-list-save', 'data-key':'set-proof-save', disabled:busy}, 'Save'),
        settingsText('button', {type:'button', className:'btn sm ghost', 'data-action':'proof-list-cancel', 'data-key':'set-proof-cancel'}, 'Cancel')))
    : h('ul', {className:'stack', 'data-key':'set-proof-list'}, p.lines.map(l => settingsText('li', {}, l.slice(0, 1).toUpperCase() + l.slice(1))));
  const said = !editing && typeof p.said === 'string' && p.said ? (bad || array(p.unknown).length
    ? h('div', {className:'banner attn', 'data-key':'set-proof-said'}, settingsText('p', {}, p.said))
    : settingsText('p', {className:'meta', 'data-key':'set-proof-said'}, p.said)) : null;
  const reset = p.own && !p.by_hand ? settingsText('button', {type:'button', className:'btn ghost sm', 'data-action':'proof-list-reset', 'data-key':'set-proof-reset', disabled:busy}, 'Back to orch’s default list') : null;
  return namedSection('proof-list', 'What finished work must show', h('div', {className:'card', 'data-key':'settings-card-proof-list'},
    h('div', {className:'card-row'}, h('div', {className:'grow stack'},
      settingsText('p', {className:'meta', 'data-key':'set-proof-whose'}, (p.own && !bad ? 'Your list.' : 'orch’s default list.') + ' orch checks it when a helper says its work is finished.'),
      body, said,
      settingsText('p', {className:'meta'}, 'Code, screen, security fix and visual work goes back to its helper when something is missing. Other work only gets a mark. Only you change this list.'), settingsSaving('prooflist'),
      snapshot || editing ? null : h('div', {className:'acts'},
        bad ? null : settingsText('button', {type:'button', className:'btn outline sm', 'data-action':'proof-list-edit', 'data-key':'set-proof-open', disabled:busy}, 'Edit'), reset)))));
}
function proofListEdit(on) { slProofEditing = on; render(); document.querySelector(on ? '[data-key="set-proof-text"]' : '[data-key="set-proof-open"]')?.focus(); }
async function proofListSave() {
  const lines = String(document.querySelector('[data-key="set-proof-text"]')?.value || '').split('\n').map(s => s.trim()).filter(Boolean);
  if (!lines.length) { window.orch.toast('Write at least one line, or go back to orch’s default list.', 'error'); return; }
  if (lines.length > 30 || lines.some(l => l.length > 200)) { window.orch.toast('Use at most 30 lines, each under 200 characters.', 'error'); return; }
  const result = await settingsSend('prooflist.set', {lines}, 'prooflist');
  if (result?.ok) { window.orch.toast('Saved.', 'ok'); proofListEdit(false); }
}
function proofListReset() {
  settingsConfirm('Back to orch’s default list?', 'Finished work is then checked by orch’s own list. Your list is kept as a copy in the workspace, so it can be brought back.', '', 'Use the default list', async () => {
    const result = await settingsSend('prooflist.reset', {}, 'prooflist');
    if (result?.ok) return () => { window.orch.toast('Back to orch’s default list.', 'ok'); document.querySelector('[data-key="set-proof-open"]')?.focus(); };
  });
}

// ---- Finishing and review (on What helpers may do), and Report a problem.
function finishingReviewCard(settings) {
  return namedSection('finishing', 'Finishing and review', slCard('finishing', ['workflow.reviewer_answers', 'workflow.reviewer_look', 'workflow.decision_first', 'workflow.sort'].map(k => slRow(settings, k))));
}
const reportTicketsCard = settings => slCard('report-tickets', [slRow(settings, 'diag.report_tickets')]);

// ---- Saving: one op for every row; the core refuses what the signed-in person may not change.
async function settingSave(key, value, shown = value) {
  if (snapshot) return null;
  const result = await settingsChoose('set:' + key, shown, () => settingsSend('setting.set', {key, value}, 'set:' + key));
  if (result?.ok) window.orch.toast('Saved.', 'ok');
  return result;
}
async function settingSwitch(control) {
  const key = control.dataset.setting, d = SL[key];
  if (!d?.sw || slBusy(key)) return;
  const on = slNow(state.settings, key) === true || slNow(state.settings, key) === d.sw[0];
  await settingSave(key, on ? d.sw[1] : d.sw[0], !on);
}
async function settingNumber(select) {
  const key = select.dataset.settingNum, v = Number(select.value);
  if (!SL[key]?.o || !Number.isInteger(v) || slBusy(key)) { render(); return; }  // snaps back to the saved value
  await settingSave(key, v);
}
async function settingChoice(select) {
  const key = select.dataset.settingPick, v = select.value;
  if (!SL[key]?.pick?.some(p => p[0] === v) || slBusy(key) || slNow(state.settings, key) === v) { render(); return; }
  await settingSave(key, v);
}
// the keyboard goes into the list on Edit and back to Edit on Save or Cancel
function settingMachinesEdit(on) { slMachinesEditing = on; render(); document.querySelector(on ? '[data-key="set-machines-text"]' : '[data-key="set-machines-open"]')?.focus(); }
async function settingMachinesSave() {
  const box = document.querySelector('[data-key="set-machines-text"]');
  const list = [...new Set(slMachineList(box?.value))];
  const bad = list.find(m => !SL_MACHINE.test(m));
  if (bad) { window.orch.toast('“' + bad + '” is not a machine name. Write names like shop.example.com.', 'error'); return; }
  if (list.length > 20) { window.orch.toast('At most 20 machines.', 'error'); return; }
  const result = await settingSave('workspace.protected_machines', list);
  if (result?.ok) settingMachinesEdit(false);
}

// Settings > Notifications (ORCH-4150): what your phone is told about, where it goes, and quiet hours.
const SL_NOTIFY_KEYS = ['notify.questions', 'notify.budget', 'notify.logins'];
const SL_HOURS = Array.from({length:24}, (_, i) => String(i).padStart(2, '0') + ':00');
// "22:00-07:00" -> ['22:00', '07:00']; off -> null. A time set at the terminal off the hour (22:30) is kept.
function slQuiet(v) {
  const m = /^((?:[01]\d|2[0-3]):[0-5]\d)-((?:[01]\d|2[0-3]):[0-5]\d)$/.exec(String(v || ''));
  return m ? [m[1], m[2]] : null;
}
// the whole hours, with a time in force that is not one of them (set at the terminal) in its place
const slHourList = (...have) => [...new Set([...SL_HOURS, ...have.filter(Boolean)])].sort();
function notifyWhere(settings) {
  // as the Phone page (settings.js relayInfo): the add-on that brings that page, and its saved connection
  const phoneAddon = typeof addons === 'function' ? addons().find(a => a.dashboard?.panel === 'phone') : null;
  const row = phoneAddon ? array(settings?.addons).find(a => a.name === phoneAddon.name) : null;
  const connected = !!(row?.active && row?.detail?.connected);
  const phones = array(settings?.people_list?.phones).filter(p => !p.cut);
  const address = String(row?.detail?.address || '');
  const admin = connected && /^https?:\/\//.test(address) ? address.replace(/\/+$/, '') + '/admin' : '';
  const line = connected && phones.length ? (phones.length === 1 ? 'Your phone' : 'Your ' + phones.length + ' phones')
    : connected ? 'No phone yet. Phones are paired on the relay admin page.' : 'Nowhere yet: turn on the relay and pair a phone to get these.';
  return h('div', {className:'card-row', 'data-key':'set-row-notify-where'},
    h('div', {className:'grow'}, h('h3', {}, 'Where'), settingsText('p', {className:'meta', 'data-key':'set-notify-where'}, line)),
    connected && !phones.length && admin && !snapshot ? h('a', {className:'btn outline sm', href:admin, target:'_blank', rel:'noopener', 'data-key':'set-notify-admin'}, 'Open the relay admin page')
      : !connected && phoneAddon && !snapshot ? h('a', {className:'btn outline sm', href:'#settings/phone', 'data-key':'set-notify-phone'}, 'Set up') : null);
}
function quietRow(settings) {
  const key = 'notify.quiet';
  if (!slRule(settings, key)) return null;
  const q = slQuiet(slNow(settings, key));
  const sel = (which, value, options) => {
    const s = h('select', {className:'input copies-max', 'aria-label':which === 'from' ? 'Quiet hours from' : 'Quiet hours until', 'data-quiet':which, 'data-key':'set-quiet-' + which, disabled:slBusy(key)},
      options.map(([v, words]) => h('option', {value:v}, words)));
    s.value = value;
    return s;
  };
  const hours = slHourList(...(q || [])).map(t => [t, t]);
  return h('div', {className:'card-row', 'data-key':'set-row-' + key},
    h('div', {className:'grow'}, h('h3', {}, SL[key].n, ' ', settingsSaving('set:' + key)), settingsText('p', {className:'meta'}, SL[key].say), slWho(settings, key)),
    h('div', {className:'row'}, sel('from', q ? q[0] : 'off', [['off', 'Off'], ...hours]),
      q ? settingsText('span', {className:'meta'}, 'to') : null, q ? sel('to', q[1], hours) : null));
}
function settingsNotifyPage(settings) {
  return slUnder('person', () => slNotifyParts(settings));
}
function slNotifyParts(settings) {
  const rows = SL_NOTIFY_KEYS.map(k => slRow(settings, k)).filter(Boolean);
  return [
    rows.length ? settingsText('p', {className:'meta', 'data-key':'set-notify-who'}, 'Only you change these.') : null,
    rows.length ? namedSection('notify-what', 'Tell me about', h('div', {className:'card'}, ...rows, notifyWhere(settings))) : null,
    slRule(settings, 'notify.quiet') ? h('div', {className:'stack', 'data-key':'settings-section-notify-quiet'}, h('div', {className:'card'}, quietRow(settings))) : null,
  ];
}
// From "Off" to a time starts quiet hours until 07:00 (or the hour after, when it starts at 07:00); "Off" ends them.
async function settingQuiet(select) {
  const key = 'notify.quiet';
  if (slBusy(key)) { render(); return; }
  const q = slQuiet(slNow(state.settings, key)), v = select.value, which = select.dataset.quiet;
  const list = slHourList(...(q || []));
  let next;
  if (which === 'from') {
    if (v === 'off') next = 'off';
    else if (list.includes(v)) { const to = q ? q[1] : '07:00'; next = v + '-' + (to === v ? SL_HOURS[(Number(v.slice(0, 2)) + 1) % 24] : to); }
  } else if (q && list.includes(v)) next = v === q[0] ? null : q[0] + '-' + v;
  if (!next || next === (q ? q.join('-') : 'off')) { render(); return; }  // snaps back (the same start and end is no span)
  await settingSave(key, next);
  // the keyboard stays on the list it used (the page was drawn again); Off leaves only the first one
  document.querySelector('[data-key="set-quiet-' + (next === 'off' ? 'from' : which) + '"]')?.focus();
}

if (typeof module === 'object' && module.exports) module.exports = {SL, SL_WHO, SL_MODEL_KEYS, SL_NOTIFY_KEYS, slChoices, slMachineList, slMinutes, slQuiet, slHourList};
