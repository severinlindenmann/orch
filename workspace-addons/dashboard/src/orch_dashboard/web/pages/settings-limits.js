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
  'workflow.prepare_daily_limit': {n:'Tickets prepared per day', say:'Stops “Prepare tickets when I save” after this many in one day.', o:[0, 5, 10, 20, 30, 50, 100], w:v => v === 0 ? 'Off' : String(v)},  // 0 = none prepared at all, not no limit
  'workspace.auto_max': {n:'Helpers orch starts by itself', say:'How many helpers may run from a repeat or from arriving work at once.', o:[1, 2, 3, 4, 5, 6, 8, 10]},
  'workspace.background_max': {n:'Background tasks', say:'How many small background tasks run at once. They wait while this computer is busy.', o:[1, 2, 3, 4, 6, 8, 12, 16]},
  'workspace.live_idle_minutes': {n:'Close a quiet live session after', say:'Time without anything happening before a live session closes.', o:[10, 15, 30, 60, 120, 240, 480, 1440], w:slMinutes},
  'workflow.dispatcher': {n:'Start waiting tickets by budget', say:'orch starts tickets from the line by itself, paced so the week’s budget lasts.', sw:['on', 'off']},
  'workflow.dispatcher_helpers': {n:'Helpers while on pace', o:[1, 2, 3, 4, 5, 6, 8, 10]},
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
  'diag.report_tickets': {n:'Problem reports become tickets', say:'A saved problem report opens a ticket, so a helper looks into it.', sw:['on', 'off']},
};
const slRule = (settings, key) => array(settings?.setting_rules).find(r => r && r.key === key) || null;
const slBusy = key => snapshot || settingsBusy.has('set:' + key);
// The value shown: the one being saved, else the one in force.
const slNow = (settings, key) => settingsPending.has('set:' + key) ? settingsPending.get('set:' + key) : slRule(settings, key)?.value;
function slWho(settings, key, isSwitch = false) {
  const r = slRule(settings, key);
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
// One row: name, what it does, who may change it, and its control (a switch or a list of numbers).
function slRow(settings, key, extra = null) {
  if (!slRule(settings, key)) return null;
  const d = SL[key];
  return h('div', {className:'card-row', 'data-key':'set-row-' + key},
    h('div', {className:'grow'}, h('h3', {}, d.n, ' ', settingsSaving('set:' + key)), d.say ? settingsText('p', {className:'meta'}, d.say) : null, slWho(settings, key, !!d.sw), extra),
    d.sw ? slSwitch(settings, key) : slSelect(settings, key));
}
const slCard = (key, rows) => { const shown = rows.filter(Boolean); return shown.length ? h('div', {className:'card', 'data-key':'settings-card-' + key}, shown) : null; };

// ---- Limits: every cap in one place.
function slDispatcherRow(settings) {
  const on = slNow(settings, 'workflow.dispatcher') === true;
  // its helper count is one sentence under it, only while it is on
  const nested = on && slRule(settings, 'workflow.dispatcher_helpers') ? h('div', {className:'row', 'data-key':'set-row-workflow.dispatcher_helpers'},
    settingsText('p', {className:'meta'}, 'While the week is on pace, about'), slSelect(settings, 'workflow.dispatcher_helpers', 'Helpers while on pace'), settingsText('p', {className:'meta'}, 'helpers work at once.'), settingsSaving('set:workflow.dispatcher_helpers')) : null;
  return slRow(settings, 'workflow.dispatcher', nested);
}
function slGithubCard(settings) {
  const keys = ['github.merge_per_hour', 'github.pr_per_hour', 'github.comment_per_hour', 'github.other_per_hour'].filter(k => slRule(settings, k));
  if (settings?.pull_requests !== true || !keys.length) return null;
  return h('div', {className:'card', 'data-key':'settings-card-github'},
    h('div', {className:'card-row'}, h('div', {className:'grow'}, h('h3', {}, 'Writes to GitHub per hour'),
      settingsText('p', {className:'meta'}, 'Helpers wait for a free slot when they reach one of these.'), slWho(settings, keys[0]))),
    keys.map(k => h('div', {className:'card-row name-row', 'data-key':'set-row-' + k}, h('span', {className:'set-label'}, SL[k].n), h('div', {className:'grow'}, settingsSaving('set:' + k)), slSelect(settings, k))));
}
function settingsLimitsPage(settings) {
  return [settingsText('p', {className:'meta'}, 'Every cap in one place. A helper may lower these; only you raise them.'),
    helpersAtOnceCard(settings),
    slCard('limits', ['workflow.prepare_daily_limit', 'workspace.auto_max', 'workspace.background_max', 'workspace.live_idle_minutes'].map(k => slRow(settings, k))),
    slCard('dispatcher', [slDispatcherRow(settings)]),
    slGithubCard(settings)];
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
function slIosRow(settings) {
  const key = 'workspace.ios_builds';
  if (!slRule(settings, key)) return null;
  const d = SL[key], now = slNow(settings, key) === 'ci' ? 'ci' : 'here';
  const pick = h('select', {className:'input copies-max', 'aria-label':d.n, 'data-setting-pick':key, 'data-key':'set-pick-' + key, disabled:slBusy(key)},
    d.pick.map(([v, words]) => h('option', {value:v}, words)));
  pick.value = now;
  return h('div', {className:'card-row', 'data-key':'set-row-' + key},
    h('div', {className:'grow'}, h('h3', {}, d.n, ' ', settingsSaving('set:' + key)), settingsText('p', {className:'meta'}, d.say), slWho(settings, key)), pick);
}
function settingsSafetyPage(settings) {
  return [settingsText('p', {className:'meta'}, 'What no helper may ever touch, whatever else you allow.'),
    slCard('safety', [slMachinesRow(settings), slIosRow(settings)])];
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

if (typeof module === 'object' && module.exports) module.exports = {SL, SL_WHO, slChoices, slMachineList, slMinutes};
