'use strict';
// Settings layout M (ORCH-4149, the owner's pick on ORCH-4146 q2, words approved on q3): Settings opens on
//   1. four shortcuts for common jobs (draft B), each opening the place where it is set up,
//   2. Can do now / Cannot do (draft A): what is true in this workspace now, from the add-on states and the rules,
//   3. every add-on as a card, grouped by what a person wants (draft A), with the pages of Settings as rows,
// and "What helpers may do" (#settings/rules) is draft C's table: one line per thing a helper may do, with only the
// choices orch has today. Only settings that exist today: the new ones come with ORCH-4150.
// Mockup: workspace-addons/dashboard/mockup/settings/settings.html (draft: mockup/settings/draft-4146/m-layout.html).
// Looks: master widgets.css "Settings home" (gallery: Settings home).

// Draft A's groups: [group of the manifest's [about], name, line, pages of Settings]. Each add-on says its own group,
// what the workspace can do while it is on (can), what is missing while it is not (until) and who turns it on
// (manifest [about], ORCH-4149): the page never names an add-on. An add-on with no group joins Work on tickets.
const SH_GROUPS = [
  ['helper', 'Your helper', 'Who does the work and what it gets.', ['agent', 'rules']],
  ['tickets', 'Work on tickets', 'What you and your helpers use every day.', ['copies']],
  ['share', 'Work with others and share', 'Phones, other workspaces, links, code.', ['people']],
  ['safe', 'Keep safe', 'Copies, money, sign-in.', ['signin']],
  ['computer', 'This computer', 'What runs here and how much.', ['problems']],
  ['', 'This workspace', 'Rarely changed.', ['general', 'addons', 'about']],
];
// The pages of Settings: [address, name, line]
const SH_PAGES = {
  agent:['Your helper', 'Which program does the work and what it needs.'],
  rules:['What helpers may do', 'What a helper does without asking, and when it asks you first.'],
  copies:['Working copies', 'Several helpers at once, each in its own copy of your folder.'],
  people:['People', 'Who works here and what each one may do.'],
  signin:['Sign-in', 'How you open this dashboard from other devices.'],
  problems:['Report a problem', 'A log that helps a helper find out what went wrong.'],
  general:['This workspace', 'Name, description, tags, icon and folder.'],
  about:['About & updates', 'Version, updates, tools.'],
  addons:['Add-ons', 'Every add-on, its switch and Add add-ons.'],
};
const SH_NEVER = [
  'A helper never gives itself more rights. It can only make its rules stricter.',
  'A helper never accepts a draft or design, or picks between drafts.',
  'A helper never adds people or changes sign-in, logins, keys or spending limits. It may propose.',
  'Secrets are never backed up or shared.',
];
const SH_EXPLAIN = 'Off: it is added but does nothing until you turn it on. Not added: it is not here yet; Add brings it. Remove takes an add-on away again; your tickets stay.';
const SH_FILTERS = [['all', 'All add-ons'], ['on', 'On'], ['off', 'Off'], ['none', 'Not added']];
let shFilter = 'all';

// One add-on of the workspace or the catalogue, by its name or by its native card ('panel:phone'): installed first.
function shFind(settings, spec) {
  const hit = a => a && (spec.startsWith('panel:') ? a.panel === spec.slice(6) : a.name === spec);
  return array(settings?.addons).find(hit) || array(settings?.available).find(hit) || null;
}
// Every add-on of the workspace with its state: on | off | none (not added: shipped, not here yet).
function shAddons(settings) {
  const out = [], seen = new Set();
  for (const a of array(settings?.addons)) {
    if (!a || a.name === 'dashboard' || seen.has(a.name)) continue;
    seen.add(a.name);
    out.push({name:a.name, label:rowLabel(a), line:String(a.description || ''), state:a.active ? 'on' : 'off', preview:a.dashboard?.stage === 'preview', about:a.about || {}});
  }
  for (const a of array(settings?.available)) {
    if (!a || a.name === 'dashboard' || seen.has(a.name)) continue;
    seen.add(a.name);
    out.push({name:a.name, label:capitalise(String(a.label || a.name)), line:String(a.description || ''), state:'none', preview:false, about:a.about || {}});
  }
  return out;
}
// Where an add-on's card leads: its page in Settings; one that is not added opens Add add-ons with it ticked.
const shAddonHref = r => r.state === 'none' ? null : addonSettingsPlace(r.name);
function shPill(r) {
  return r.state === 'on' ? h('span', {className:'chip success'}, 'On') : r.state === 'none' ? h('span', {className:'chip outline'}, 'Not added') : h('span', {className:'chip'}, 'Off');
}
function shCard(r) {
  const body = [h('span', {className:'set-card-h'}, h('strong', {}, r.label), r.preview ? h('span', {className:'chip outline'}, 'Preview') : null, h('span', {className:'grow'}), shPill(r)),
    settingsText('span', {className:'set-card-l'}, r.line),
    r.about.turn_on === 'person' ? settingsText('span', {className:'meta set-card-f'}, 'Only you turn this on') : null];
  const cls = 'card set-card' + (r.state === 'on' ? '' : ' is-off');
  const href = shAddonHref(r);
  return href ? h('a', {className:cls, href, 'data-key':'settings-card-' + r.name}, body)
    : h('button', {type:'button', className:cls, 'data-action':'addon-catalog', 'data-name':r.name, 'data-key':'settings-card-' + r.name, disabled:snapshot || !!window.addonJobLive?.()}, body);
}
// What a helper may do, in one line (the rules page row of the home, and the first "Can do now" line).
const SH_MAYDO = {ask:'Helpers ask before they change anything', auto:'Helpers change files and run commands on their own, and ask for risky things', full:'Helpers change files and run commands without asking'};
const shPermission = settings => ['ask', 'auto', 'full'].includes(settings?.permissions) ? settings.permissions : 'auto';
function shPageLine(id, settings) {
  if (id === 'rules') return PERMISSION_CHOICES.find(([v]) => v === shPermission(settings))?.[1] || '';
  if (id === 'copies' && settings?.copies_possible === false) return 'Not here: this folder has no saved earlier versions, so each helper works in the folder itself.';
  if (id === 'people') return settings?.people_list?.state && settings.people_list.state !== 'off' ? SH_PAGES.people[1] : 'Only you work here';
  if (id === 'agent') { const chosen = array(settings?.agents).find(a => a.chosen); return chosen ? chosen.label : 'No helper chosen yet'; }
  return SH_PAGES[id][1];
}
function shLinks(ids, settings) {
  const rows = ids.filter(id => !(id === 'signin' && snapshot)).map(id => h('a', {className:'set-link', href:'#settings/' + (SETTINGS_TAB_ADDRESS[id] || id), 'data-key':'settings-page-link-' + id},
    h('strong', {}, SH_PAGES[id][0]), settingsText('span', {className:'meta'}, shPageLine(id, settings)), h('span', {className:'set-chev', 'aria-hidden':'true'}, '›')));
  return rows.length ? h('div', {className:'card set-links'}, rows) : null;
}
// B's jobs as four shortcuts: each opens the place where it is set up; "On" once it is.
function shJobs(settings, list) {
  const phone = shFind(settings, 'panel:phone'), links = shFind(settings, 'panel:links'), sync = shFind(settings, SYNC);
  const job = (id, title, line, r) => r ? {id, title, line, addon:r.name, done:!!r.active} : null;
  const jobs = [
    {id:'away', title:'Let helpers work while I’m away', line:'Finished work is checked and open questions get the suggested answer.', href:'#settings/rules', done:settings?.auto_reviewer_on === true && settings?.away_on === true},
    job('phone', 'Get questions on my phone', 'Answer a helper from anywhere; results arrive as a message.', phone),
    job('share', 'Share a result by link', 'Send someone a file, a report or a small app as a private link.', links),
    job('backup', 'Back up my tickets', 'Keep a copy of tickets and their files. Never secrets.', sync),
  ].filter(Boolean);
  return h('section', {className:'set-jobs', 'aria-label':'Shortcuts', 'data-key':'settings-jobs'}, jobs.map(j => {
    const r = j.addon ? list.find(x => x.name === j.addon) : null;
    const body = [h('strong', {}, j.title), settingsText('span', {className:'meta'}, j.line),
      h('span', {className:'set-job-s'}, j.done ? h('span', {className:'chip success'}, 'On') : h('span', {className:'set-job-go'}, 'Set this up →'))];
    return r && r.state === 'none'
      ? h('button', {type:'button', className:'card set-job', 'data-action':'addon-catalog', 'data-name':r.name, 'data-key':'settings-job-' + j.id, disabled:snapshot || !!window.addonJobLive?.()}, body)
      : h('a', {className:'card set-job', href:j.href || addonSettingsPlace(j.addon), 'data-key':'settings-job-' + j.id}, body);
  }));
}
function shCanCannot(settings, list) {
  const on = list.filter(r => r.state === 'on' && r.about.can), not = list.filter(r => r.state !== 'on' && r.about.until);
  const link = r => { const href = shAddonHref(r); const words = r.label + (r.state === 'none' ? ', not added' : r.state === 'off' ? ' is off' : ''); return href ? h('a', {className:'meta', href}, words) : settingsText('span', {className:'meta'}, words); };
  // copies only where the folder has saved earlier versions (ORCH-3405); else helpers share the folder itself
  const copies = settings?.copies_possible !== false && copiesModeOf(settings || {}) !== 'off';
  const core = [SH_MAYDO[shPermission(settings)], copies ? 'Several helpers at once, each in its own copy' : null].filter(Boolean);
  const li = (text, r) => h('li', {}, text + ' ', r ? link(r) : null);
  return h('section', {className:'card set-cando', id:'cannot', 'aria-label':'What ' + clean(state.workspace || 'this workspace') + ' can and cannot do', 'data-key':'settings-cando'},
    h('div', {}, h('h3', {}, 'Can do now'), h('ul', {}, core.map(t => li(t)), on.map(r => li(r.about.can, r)))),
    h('div', {}, h('h3', {}, 'Cannot do'), settingsText('p', {className:'meta set-cando-h'}, 'Until you turn it on'),
      h('ul', {'data-key':'settings-cannot-until'}, not.length ? not.map(r => li(r.about.until, r)) : [li('Nothing: every add-on is on.')]),
      settingsText('p', {className:'meta set-cando-h'}, 'Never here'), h('ul', {}, SH_NEVER.map(t => li(t)))));
}
const settingsHomeLine = settings => { const list = shAddons(settings); return 'What ' + clean(state.workspace || 'this workspace') + ' can do: ' + list.length + ' add-ons, ' + list.filter(r => r.state === 'on').length + ' on.'; };
function settingsHomePage(settings) {
  const list = shAddons(settings);
  const F = {all:() => true, on:r => r.state === 'on', off:r => r.state === 'off', none:r => r.state === 'none'};
  if (!F[shFilter]) shFilter = 'all';
  const known = new Set(SH_GROUPS.map(g => g[0]).filter(Boolean));
  const groupOf = r => known.has(r.about.group) ? r.about.group : 'tickets';
  const groups = SH_GROUPS.map(([id, name, line, pages]) => {
    const cards = id ? list.filter(r => groupOf(r) === id).filter(F[shFilter]) : [];
    const links = shFilter === 'all' ? shLinks(pages, settings) : null;
    if (!cards.length && !links) return null;
    return h('section', {className:'set-group', 'data-key':'settings-group-' + (id || 'workspace')}, h('div', {className:'set-group-h'}, h('h2', {}, name), settingsText('span', {className:'meta'}, line)),
      cards.length ? h('div', {className:'set-cards'}, cards.map(shCard)) : null, links);
  });
  const pills = SH_FILTERS.map(([k, label]) => h('button', {type:'button', className:'chip' + (shFilter === k ? ' active' : ''), 'aria-pressed':shFilter === k, 'data-action':'settings-filter', 'data-filter':k, 'data-key':'settings-filter-' + k},
    label + ' ', h('span', {className:'set-n'}, String(list.filter(F[k]).length))));
  return h('div', {className:'stack set-home', 'data-key':'settings-home'},
    snapshot ? null : shJobs(settings, list), shCanCannot(settings, list),
    h('div', {className:'set-tools'}, h('div', {className:'row', role:'group', 'aria-label':'Show'}, pills), settingsText('p', {className:'meta set-explain'}, SH_EXPLAIN)),
    groups);
}

// ---- What helpers may do (draft C): one line per thing a helper may do, the choices orch has today.
const RULE_WORDS = {never:'Never', ask:'Asks first', alone:'Alone'};
// The lines. ch: the choices; a line with one choice shows it without a control. needs: the add-on it needs.
// get(settings) -> the choice now. p: [Careful, Balanced, Hands-off].
const RULES = [
  {g:'In this folder', note:'One choice sets these three together.'},
  {id:'files', n:'Change files', ch:['ask', 'alone'], p:['ask', 'alone', 'alone'], get:s => shPermission(s) === 'ask' ? 'ask' : 'alone',
    say:{ask:'A helper asks before it changes a file.', alone:'Helpers change files in this folder without asking.'}},
  {id:'cmd', n:'Run commands', ch:['ask', 'alone'], p:['ask', 'alone', 'alone'], get:s => shPermission(s) === 'ask' ? 'ask' : 'alone',
    say:{ask:'A helper asks before each command, except the ones you allowed.', alone:'Helpers run commands without asking.'}},
  {id:'risky', n:'Do risky things', sub:'delete, install, send', ch:['ask', 'alone'], p:['ask', 'ask', 'alone'], get:s => shPermission(s) === 'full' ? 'alone' : 'ask',
    say:{ask:'A helper asks before it deletes, installs or sends something.', alone:'Helpers never ask. Only use this if you trust them.'}},
  {g:'Outside this folder'},
  {id:'web', n:'Read web pages', needs:'panel:browser', ch:['ask'], say:{ask:'Helpers read the sites on your list; a new site needs your yes.'}},
  {id:'share', n:'Share by link', needs:'panel:links', ch:['alone'], say:{alone:'Helpers share what you asked for, without another question.'}},
  {id:'message', n:'Message other workspaces or your phone', needs:'panel:phone', ch:['alone'], say:{alone:'Helpers send questions and results to your phone and to workspaces you allowed.'}},
  {g:'Add-ons, helpers and money'},
  {id:'features', n:'Turn on add-ons', ch:['alone'], say:{alone:'A helper turns on an add-on it needs. Usage stays yours.'}},
  {id:'model', n:'Move its ticket to a bigger model', ch:['alone'], say:{alone:'A helper may move its own ticket up one step, with a reason.'}},
  {id:'spend', n:'Change limits, accounts or keys', ch:['ask'], say:{ask:'A helper may only propose one card; you apply it.'}},
  {g:'Finished work'},
  {id:'finish', n:'Finish its own tickets', ch:['ask', 'alone'], p:['ask', 'ask', 'alone'], get:s => s?.agents_may_finish ? 'alone' : 'ask',
    say:{ask:'A helper asks you to review before a ticket is Done.', alone:'A helper marks its own ticket Done.'}},
  {id:'accept', n:'Accept finished work for you', ch:['never', 'ask', 'alone'], p:['never', 'ask', 'alone'], get:s => s?.auto_reviewer_on !== true ? 'never' : s?.reviewer_propose_on === true ? 'ask' : 'alone',
    say:{never:'You check every finished ticket yourself.', ask:'The Reviewer checks and proposes; you accept with one click.', alone:'The Reviewer accepts work that meets its Done when.'}},
  {id:'answers', n:'Answer open questions for you', ch:['never', 'alone'], p:['never', 'never', 'alone'], get:s => s?.away_on === true ? 'alone' : 'never',
    say:{never:'Questions wait for you.', alone:'Questions get the suggested answer. Money, wording, sending, deleting and keys still wait.'}},
  {id:'deploy', n:'Put new versions live', needs:'pull-requests', ch:['ask', 'alone'], p:['ask', 'ask', 'alone'], get:s => s?.release_merge_on === true ? 'alone' : 'ask',
    say:{ask:'A new version waits for your click.', alone:'A new version goes live when every check is green.'}},
];
const RULE_PRESETS = [['Careful', 'Helpers ask before every change and before anything leaves this computer.'],
  ['Balanced', 'Helpers work on their own and ask for risky or outside-visible things.'],
  ['Hands-off', 'Helpers ask almost nothing. Only use this if you trust them.']];
let rulePreview = null;
// Put new versions live also works in a workspace with pull requests but without the add-on (ORCH-79).
const ruleOff = (r, settings) => !!r.needs && !(shFind(settings, r.needs)?.active === true)
  && !(r.id === 'deploy' && (settings?.pull_requests === true || settings?.release_merge_on === true));
const ruleNow = (r, settings) => r.get ? r.get(settings) : r.ch[0];
// The lines a set of rules would change (only lines with a choice, and only where its add-on is on).
const ruleChanges = (i, settings) => RULES.filter(r => r.p && !ruleOff(r, settings) && ruleNow(r, settings) !== r.p[i]);
// The permission mode the three folder lines stand for after one of them changes.
function rulePermission(id, val, mode) {
  if (id === 'risky') return val === 'alone' ? 'full' : mode === 'full' ? 'auto' : mode;
  return val === 'ask' ? 'ask' : mode === 'ask' ? 'auto' : mode;
}
// What to send for one line set to val: [op, args, busy key] steps, in order.
function ruleSteps(id, val, settings) {
  const s = settings || {};
  if (['files', 'cmd', 'risky'].includes(id)) { const mode = rulePermission(id, val, shPermission(s)); return mode === shPermission(s) ? [] : [['config.permissions', mode === 'full' ? {mode, confirm:true} : {mode}, 'permissions']]; }
  if (id === 'finish') return [['workflow.set', {on:val === 'alone'}, 'workflow']];
  // the stricter step first, so a step that fails never leaves the Reviewer looser than chosen; Never also ends
  // propose mode, so nothing stays switched on behind it
  if (id === 'accept') {
    const mode = [['reviewer_mode.set', {on:val === 'ask'}, 'reviewer_mode']], auto = [['auto_reviewer.set', {on:val !== 'never'}, 'auto_reviewer']];
    if (val === 'never') return [...auto, ...(s.reviewer_propose_on === true ? [['reviewer_mode.set', {on:false}, 'reviewer_mode']] : [])];
    return val === 'ask' ? [...mode, ...auto] : [...auto, ...mode];
  }
  if (id === 'answers') return [['away.set', {on:val === 'alone'}, 'away']];
  if (id === 'deploy') return [['release_merge.set', {on:val === 'alone'}, 'release_merge']];
  return [];
}
// The steps for a whole set of rules: the folder lines become one permission step.
function presetSteps(i, settings) {
  const s = Object.assign({}, settings || {}), steps = [];
  for (const r of ruleChanges(i, settings)) {
    for (const st of ruleSteps(r.id, r.p[i], s)) {
      if (st[0] === 'config.permissions') { s.permissions = st[1].mode; const at = steps.findIndex(x => x[0] === 'config.permissions'); if (at >= 0) { steps[at] = st; continue; } }
      steps.push(st);
    }
  }
  return steps;
}
const ruleBusy = () => ['permissions', 'workflow', 'auto_reviewer', 'reviewer_mode', 'away', 'release_merge', 'rules'].some(k => settingsBusy.has(k));
async function ruleRun(steps) {
  for (const [op, args, key] of steps) {
    const result = await settingsSend(op, args, key);
    if (!result?.ok) return false;
  }
  return true;
}
// Steps that give helpers more room are confirmed first, like the radio and the switch they replace: Full (never
// asks) and helpers finishing their own tickets (the old switch showed a review first).
function ruleConfirm(steps, run) {
  if (steps.some(s => s[1].mode === 'full')) { settingsConfirm('Let the helper do everything?', FULL_WARNING, '', 'Yes, use Full', run); return true; }
  if (steps.some(s => s[0] === 'workflow.set' && s[1].on) && state.settings?.agents_may_finish !== true) {
    const t = settingsReviewText('workflow', state.settings || {});
    settingsConfirm('Let helpers finish their own tickets?', t.what + ' ' + t.affects, '', 'Turn on', run);
    return true;
  }
  return false;
}
// One line changed by the person.
async function ruleSet(id, val) {
  if (snapshot || ruleBusy()) return;
  const steps = ruleSteps(id, val, state.settings);
  if (!steps.length) return;
  const run = async () => { if (await ruleRun(steps)) window.orch.toast('Saved.', 'ok'); };
  if (!ruleConfirm(steps, run)) await run();
}
function rulePresetShow(i) { rulePreview = rulePreview === i ? null : i; render(); }
async function rulePresetApply() {
  const i = rulePreview;
  if (i === null || snapshot || ruleBusy()) return;
  const steps = presetSteps(i, state.settings);
  rulePreview = null;
  const run = async () => { if (await ruleRun(steps)) window.orch.toast(RULE_PRESETS[i][0] + ' is set.', 'ok'); };
  if (!ruleConfirm(steps, run)) await run();
}
function rulesTable(settings) {
  const pv = rulePreview, busy = snapshot || ruleBusy();
  const same = RULE_PRESETS.findIndex((x, i) => !ruleChanges(i, settings).length);
  const body = RULES.map(r => {
    if (r.g) return h('div', {className:'may-group'}, h('h4', {}, r.g), r.note ? settingsText('p', {className:'meta'}, r.note) : null);
    const off = ruleOff(r, settings), now = ruleNow(r, settings), to = pv !== null && r.p && !off && r.p[pv] !== now ? r.p[pv] : null;
    const need = off ? shFind(settings, r.needs) : null, installed = need && array(settings?.addons).includes(need);
    const label = need ? (installed ? rowLabel(need) : capitalise(String(need.label || need.name))) : '';
    const control = off ? (snapshot || !need ? null : h('button', {type:'button', className:'btn outline sm', 'data-action':installed ? 'settings-addon' : 'addon-catalog', 'data-name':need.name, 'data-key':'rule-turn-on-' + r.id}, 'Turn on ' + label + ' to use'))
      : r.ch.length === 1 ? h('span', {className:'chip outline', 'data-key':'rule-now-' + r.id}, RULE_WORDS[now])
      : h('div', {className:'segmented', role:'group', 'aria-label':r.n}, r.ch.map(k => h('button', {type:'button', className:'btn' + (to === k ? ' may-to' : ''), 'aria-pressed':now === k, 'data-action':'settings-rule', 'data-rule':r.id, 'data-val':k, 'data-key':'rule-' + r.id + '-' + k, disabled:busy}, RULE_WORDS[k])));
    return h('div', {className:'may-row' + (off ? ' is-off' : '') + (to ? ' is-prev' : ''), 'data-key':'rule-row-' + r.id},
      h('div', {className:'may-name'}, h('div', {className:'may-h'}, h('strong', {}, r.n), r.sub ? settingsText('span', {className:'meta'}, r.sub) : null),
        settingsText('p', {className:'meta'}, off ? (label ? label + ' is off, so helpers cannot do this.' : 'Helpers cannot do this here.')  : r.say[now] || ''),
        to ? settingsText('p', {className:'may-would'}, RULE_PRESETS[pv][0] + ' would set: ' + RULE_WORDS[to]) : null),
      h('div', {className:'may-ctl'}, control));
  });
  const w = pv === null ? [] : ruleChanges(pv, settings);
  const bar = pv === null ? null : h('div', {className:'banner info', 'data-key':'rules-preview'}, h('div', {className:'grow'},
    h('strong', {}, RULE_PRESETS[pv][0] + ' would change ' + w.length + (w.length === 1 ? ' line.' : ' lines.')),
    settingsText('p', {}, RULE_PRESETS[pv][1] + ' ' + (w.length ? 'The lines are marked below. Nothing is changed yet.' : 'Your rules are already like this.'))),
    w.length ? h('button', {type:'button', className:'btn primary sm', 'data-action':'settings-preset-apply', 'data-key':'rules-preset-apply', disabled:busy}, 'Apply ' + RULE_PRESETS[pv][0]) : null,
    h('button', {type:'button', className:'btn outline sm', 'data-action':'settings-preset', 'data-preset':String(pv), 'data-key':'rules-preset-cancel'}, 'Cancel'));
  return [h('section', {className:'card may-sum', 'data-key':'rules-now'}, h('div', {className:'may-sum-h'}, h('h3', {}, 'Your rules now'),
    settingsText('span', {className:'meta'}, same >= 0 ? 'The same as ' + RULE_PRESETS[same][0] + '.' : 'How ' + clean(state.workspace || 'this workspace') + ' is set today.'), h('span', {className:'grow'}),
    snapshot ? null : settingsText('span', {className:'meta'}, 'Try a set of rules:'),
    snapshot ? null : RULE_PRESETS.map(([name, line], i) => h('button', {type:'button', className:'btn outline sm', 'aria-pressed':pv === i, title:line, 'data-action':'settings-preset', 'data-preset':String(i), 'data-key':'rules-preset-' + i}, name)),
    settingsSaving('permissions')), bar),
    h('section', {className:'card may-table', 'data-key':'rules-table'}, body)];
}
function settingsRulesPage(settings) {
  const pr = settings.pull_requests === true || settings.reviewer_on;
  return [...rulesTable(settings), allowedCard(),
    pr ? namedSection('rules-more', 'More about finished work', reviewerCard(settings)) : null];
}

if (typeof module === 'object' && module.exports) module.exports = {RULES, RULE_PRESETS, rulePermission, ruleSteps, presetSteps, ruleChanges, SH_GROUPS, SH_PAGES, shPageLine};
