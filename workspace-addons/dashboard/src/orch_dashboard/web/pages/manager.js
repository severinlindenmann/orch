'use strict';
// Manager (#manager, ORCH-4697, the owner picked draft A on ORCH-4685): on or off, what needs you, what it did, what it
// used, its tasks with what each may do by itself, and what it always asks first. Home shows a short report that links
// here. Data: /api/manager (core managerview.view). Writes: `orch manager on|off|may|always|limit|undo|check`, and an
// answer to its question goes the way of every question (op answer).
// What a ticket or a run said is set as text only, never as markup.
const MG_STALE_MS = 20000;
const MG_NAME = 'Manager';
const MG_LIMITS = [0, 1, 2, 4, 6, 10, 20];
const MG_TABS = [['tasks', 'Tasks'], ['did', 'What it did'], ['cost', 'Cost']];
// say: the sentence being written; form: what it became, not added yet; pick: the person's changes to the proposal
const mgUi = {data:null, at:0, loading:false, again:false, failed:false, open:new Set(), busy:new Set(), timer:0, say:'', form:null, pick:{kind:'', off:new Set(), may:{}}};
const mgArr = v => Array.isArray(v) ? v : [];
const mgUsd = n => '$' + (Number(n) || 0).toFixed(2);
const mgClock = iso => window.UI?.clock ? window.UI.clock(iso) : '';
const mgStamp = iso => { const s = window.UI?.stamp ? window.UI.stamp(iso) : ''; return s.replace(/^today /, ''); };
const mgOffered = () => !snapshot && !!state?.settings;

// ---- data
async function managerLoad(fresh = false) {
  if (snapshot) return;
  if (mgUi.loading) { if (fresh) mgUi.again = true; return; }
  mgUi.loading = true;
  try {
    const res = await fetch('/api/manager', {cache:'no-store'});
    if (!res.ok) throw new Error(String(res.status));
    const d = await res.json();
    if (!Array.isArray(d?.tasks) || !d.cost) throw new Error('shape');
    mgUi.data = d; mgUi.failed = false;
  } catch (_) { mgUi.failed = true; }
  mgUi.at = Date.now(); mgUi.loading = false;
  if (mgUi.again) { mgUi.again = false; return managerLoad(true); }
  if (['manager', 'home'].includes(route().kind)) render();
}
function managerFresh() {
  if (!mgUi.loading && Date.now() - mgUi.at > MG_STALE_MS) managerLoad();
  if (!mgUi.timer && typeof setInterval === 'function') {
    mgUi.timer = setInterval(() => {
      const kind = route().kind;
      if (kind !== 'manager' && kind !== 'home') { clearInterval(mgUi.timer); mgUi.timer = 0; return; }
      if (!document.hidden && Date.now() - mgUi.at > MG_STALE_MS) managerLoad();
    }, 5000);
  }
}

// ---- words
function mgSub(d) {
  if (!d?.on || d.state === 'stopped' || d.state === 'paused' || !d.looked_at) return 'Looks after this workspace.';
  return 'Looks after this workspace. Looked at ' + mgClock(d.looked_at) + (d.next_at ? ', next at ' + mgClock(d.next_at) : '') + '.';
}
function mgLastWords(t) {
  if (t.role || t.mine) return t.ran ? 'Last ran at ' + mgStamp(t.ran) : t.may === 'off' ? '' : 'Not run yet';
  const l = t.last;
  if (!l) return 'Not looked at yet';
  const at = mgStamp(l.at);
  return !l.ok ? 'The look ' + at + ' did not work' : l.count ? 'Found ' + l.count + ' at ' + at : 'Nothing found at ' + at;
}
const MG_HOW = {told:'Would do: ', failed:'Could not do: ', alone:'', yes:''};
function mgDidWords(r) {
  if (r.how === 'limit') return r.limit ? 'The limit of $' + r.limit + ' a day was reached' : 'The limit was set to 0';
  return (MG_HOW[r.how] || '') + clean(r.text || '');
}
function mgDidWhy(r) {
  if (r.how === 'limit') return mgArr(r.stopped).length ? 'Stopped: ' + r.stopped.map(clean).join(', ') + '. What was said is kept.' : 'It goes on looking, without AI.';
  const said = r.how === 'yes' ? 'You said yes. ' : '';
  return said + clean(r.how === 'failed' ? r.error || '' : r.why || '');
}

// ---- parts
const mgSwitch = d => h('div', {className:'mgr-onoff'},
  h('button', {type:'button', className:'switch', role:'switch', 'aria-label':MG_NAME, 'aria-checked':String(d.on === true), 'data-mgr':'on', 'data-key':'mgr-switch', disabled:mgUi.busy.has('on')}),
  h('span', {className:'switch-text', 'aria-hidden':'true'}, d.on ? 'On' : 'Off'));
function mgBar(cost) {
  const pct = cost.limit ? Math.min(100, Math.round(cost.used / cost.limit * 100)) : 0;
  return h('progress', {max:'100', value:String(pct), 'aria-label':mgUsd(cost.used) + ' of ' + mgUsd(cost.limit) + ' used today'});
}
function mgNotice(d) {
  const btn = (text, attrs) => h('button', {type:'button', className:'btn primary sm', ...attrs}, text);
  if (d.state === 'stopped') return window.UI.pageNotice({tone:'error', what:'The Manager stopped at ' + mgStamp(d.since) + '.', still:'Nothing is looked after until it runs again.', dataKey:'mgr-stopped',
    action:d.fix === 'start' ? btn('Start it again', {'data-action':'start', 'data-key':'mgr-start'}) : btn('Look now', {'data-mgr':'look', 'data-task':d.fix, 'data-key':'mgr-look-again'})});
  if (d.state === 'paused') return window.UI.pageNotice({what:'All automation is paused here.', still:'The Manager looks at nothing until it goes on.', dataKey:'mgr-paused',
    action:btn('Go on', {'data-mgr':'resume', 'data-key':'mgr-resume'})});
  if (!d.on) return h('div', {className:'banner info slim', 'data-key':'mgr-off'}, h('p', {className:'grow'}, h('strong', {}, 'The Manager is off.'), ' It looks at nothing and costs nothing. Your choices are kept.'));
  if (d.cost.state === 'full') return h('div', {className:'banner attn slim', role:'status', 'data-key':'mgr-full'}, h('p', {className:'grow'}, h('strong', {}, 'The limit for today is reached.'), ' It still looks, but without AI. Tomorrow it goes on by itself.'),
    h('button', {type:'button', className:'btn outline sm', 'data-mgr':'tab', 'data-tab':'cost', 'data-key':'mgr-to-cost'}, 'Change the limit'));
  if (d.cost.state === 'off') return h('div', {className:'banner info slim', 'data-key':'mgr-no-ai'}, h('p', {className:'grow'}, h('strong', {}, 'It uses no AI yet.'), ' It only looks and tells you. To let it decide, set the most it may use a day.'),
    h('button', {type:'button', className:'btn outline sm', 'data-mgr':'tab', 'data-tab':'cost', 'data-key':'mgr-to-cost'}, 'Set a limit'));
  return null;
}
function mgNeed(n, first) {
  const lock = 'q:' + n.question, busy = mgUi.busy.has(lock);
  return h('div', {className:'mgr-need', 'data-key':'mgr-need-' + n.question},
    h('div', {}, h('strong', {}, clean(n.text)), n.why ? h('p', {className:'muted'}, clean(n.why)) : null, mgArr(n.facts).map(f => h('p', {className:'meta'}, clean(f)))),
    h('div', {className:'mgr-acts'}, mgArr(n.options).map((o, i) => h('button', {type:'button', className:'btn sm ' + (first && !i ? 'primary' : 'outline'), 'data-mgr':'answer', 'data-ticket':n.ticket, 'data-mgr-q':n.question, 'data-answer':o, 'data-key':'mgr-answer-' + n.question + '-' + i, disabled:busy}, clean(o))),
      n.key ? h('a', {className:'btn ghost sm', href:href(n.ticket), 'data-key':'mgr-open-' + n.question}, 'Open ' + clean(n.key)) : null));
}
// ---- your own tasks, the proposal for a new workspace, and what it may be allowed to do alone
const mgSelect = (attrs, rows, value) => {
  const s = h('select', {className:'select', ...attrs}, rows.map(([v, words]) => h('option', {value:v}, words)));
  s.value = value;
  return s;
};
const mgLevels = (d, keys = ['off', 'tell', 'ask', 'alone']) => keys.map(k => [k, d.levels[k]]);
function mgEarned(t) {
  return mgArr(t.earned).map(e => {
    const lock = 'earn:' + t.id + ':' + e.action, busy = mgUi.busy.has(lock);
    const btn = (on, words, look, key) => h('button', {type:'button', className:'btn sm ' + look, 'data-mgr':'earn', 'data-task':t.id, 'data-action-id':e.action, 'data-on':on, 'data-key':key + t.id + '-' + e.action, disabled:busy}, words);
    return h('div', {className:'mgr-earn', 'data-key':'mgr-earn-' + t.id + '-' + e.action},
      h('span', {className:'grow'}, e.state === 'alone' ? 'Does this alone: ' + clean(e.words) : 'You said yes ' + e.yes + ' times in a row: ' + clean(e.words)),
      e.state === 'alone' ? btn('no', 'Ask me again', 'ghost', 'mgr-earn-back-')
        : h('span', {className:'mgr-acts'}, btn('yes', 'Let it do this alone', 'outline', 'mgr-earn-yes-'), btn('no', 'Keep asking', 'ghost', 'mgr-earn-no-')));
  });
}
function mgAdd(d) {
  const f = mgUi.form, busy = mgUi.busy.has('add');
  const field = (label, control) => h('label', {className:'field'}, h('span', {className:'meta'}, label), control);
  if (!f) {
    const input = h('input', {className:'input', 'aria-label':'New task, in one sentence', placeholder:'Every Friday, tell me which tickets nobody touched', maxlength:'200', 'data-mgr-say':'', 'data-key':'mgr-say'});
    input.value = mgUi.say;
    return h('div', {className:'mgr-add', 'data-key':'mgr-add'}, input, h('button', {type:'button', className:'btn outline', 'data-mgr':'read', 'data-key':'mgr-read', disabled:busy}, 'Add a task'));
  }
  const other = mgArr(d.needs).length || d.state === 'stopped' || d.state === 'paused';  // the page has its one filled button already
  const what = h('input', {className:'input', maxlength:'200', 'data-mgr-form':'what', 'data-key':'mgr-form-what'});
  what.value = f.what;
  return h('div', {className:'mgr-need', 'data-key':'mgr-form'}, h('strong', {}, 'Check the new task'), field('What', what),
    h('div', {className:'mgr-form'},
      field('When', mgSelect({'data-mgr-form':'when', 'data-key':'mgr-form-when'}, mgArr(f.choices).map(c => [c.id, c.words]), f.when)),
      field('What it may do', mgSelect({'data-mgr-form':'may', 'data-key':'mgr-form-may'}, mgLevels(d, ['tell', 'ask', 'alone']), f.may)),
      field('Model', mgSelect({'data-mgr-form':'model', 'data-key':'mgr-form-model'}, Object.entries(d.models || {}), f.model))),
    d.cost.state === 'off' ? h('p', {className:'meta'}, 'It needs a limit a day before it can run. Set one under Cost.') : null,
    h('div', {className:'mgr-acts'}, h('button', {type:'button', className:'btn sm ' + (other ? 'outline' : 'primary'), 'data-mgr':'add', 'data-key':'mgr-add-yes', disabled:busy}, 'Add task'),
      h('button', {type:'button', className:'btn ghost sm', 'data-mgr':'cancel', 'data-key':'mgr-add-no'}, 'Cancel')));
}
const mgSet = d => mgArr(d.proposal?.sets).find(s => s.id === (mgUi.pick.kind || d.proposal.kind));
const mgPicks = set => mgArr(set?.tasks).map((t, i) => ({n:i + 1, may:mgUi.pick.may[set.id + i] || t.may, on:!mgUi.pick.off.has(set.id + i), t, id:set.id + i})).filter(p => p.t);
function mgProposal(d) {
  const set = mgSet(d);
  if (!set) return null;
  const rows = mgPicks(set), chosen = rows.filter(r => r.on).length, busy = mgUi.busy.has('setup');
  return h('section', {className:'card mgr-prop', 'data-key':'mgr-proposal'},
    h('header', {className:'card-h'}, h('h2', {}, 'Tasks that fit this workspace'), h('span', {className:'grow'}),
      mgSelect({'data-mgr-kind':'', 'data-key':'mgr-kind', 'aria-label':'Kind of workspace'}, mgArr(d.proposal.sets).map(s => [s.id, s.name]), set.id)),
    h('p', {className:'mgr-why muted'}, clean(d.proposal.why) + ' Untick what you do not want.'),
    rows.map(r => {
      const box = h('input', {type:'checkbox', 'data-mgr-pick':r.id, 'data-key':'mgr-pick-' + r.id});
      box.checked = r.on;
      return h('div', {className:'mgr-line no-t', 'data-key':'mgr-prop-' + r.id},
        h('label', {className:'mgr-pick'}, box, h('span', {className:'grow'}, h('strong', {}, clean(r.t.title)), h('span', {className:'meta'}, clean(r.t.when_words)))),
        mgSelect({'data-mgr-may':r.id, 'data-key':'mgr-pick-may-' + r.id, 'aria-label':clean(r.t.title) + ': what it may do'}, mgLevels(d, ['tell', 'ask', 'alone']), r.may));
    }),
    h('div', {className:'mgr-need'}, h('div', {className:'mgr-acts'},
      h('button', {type:'button', className:'btn outline sm', 'data-mgr':'setup', 'data-key':'mgr-setup-yes', disabled:busy || !chosen}, chosen === 1 ? 'Add 1 task' : 'Add ' + chosen + ' tasks'),
      h('button', {type:'button', className:'btn ghost sm', 'data-mgr':'no-setup', 'data-key':'mgr-setup-no', disabled:busy}, 'No thanks'))));
}

function mgTask(d, t) {
  const open = mgUi.open.has(t.id), busy = mgUi.busy.has('may');
  const meta = [t.when, mgLastWords(t), t.cost ? mgUsd(t.cost) + ' today' : ''].filter(Boolean).join(' · ');
  return h('div', {className:'may-row' + (t.may === 'off' ? ' is-off' : ''), 'data-key':'mgr-task-' + t.id},
    h('div', {className:'may-name'}, h('div', {className:'may-h'}, h('button', {type:'button', className:'mgr-name', 'data-mgr':'open', 'data-task':t.id, 'aria-expanded':String(open), 'data-key':'mgr-open-' + t.id}, h('strong', {}, clean(t.title)))), h('p', {className:'meta'}, meta), t.note ? h('p', {className:'meta', 'data-key':'mgr-note-' + t.id}, clean(t.note)) : null),
    h('div', {className:'may-ctl'}, !mgArr(t.levels).length ? h('span', {className:'chip', 'data-key':'mgr-fixed-' + t.id}, 'Not set here') : h('div', {className:'segmented', role:'group', 'aria-label':clean(t.title)}, mgArr(t.levels).map(k =>
      h('button', {type:'button', className:'btn', 'aria-pressed':String(t.may === k), 'data-mgr':'may', 'data-task':t.id, 'data-level':k, 'data-key':'mgr-may-' + t.id + '-' + k, disabled:busy}, d.levels[k])))),
    mgEarned(t),
    open ? h('div', {className:'mgr-more', 'data-key':'mgr-more-' + t.id}, h('p', {}, clean(t.does)),
      mgArr(t.last?.found).length ? h('ul', {}, t.last.found.map(x => h('li', {}, clean(x)))) : null,
      (d.on && !t.role) || t.mine ? h('div', {className:'mgr-acts'}, d.on && !t.role ? h('button', {type:'button', className:'btn outline sm', 'data-mgr':'look', 'data-task':t.id, 'data-key':'mgr-look-' + t.id, disabled:mgUi.busy.has('look')}, mgUi.busy.has('look') ? 'Looking…' : 'Look now') : null,
        t.mine ? h('button', {type:'button', className:'btn ghost sm', 'data-mgr':'remove', 'data-task':t.id, 'data-key':'mgr-remove-' + t.id, disabled:mgUi.busy.has('remove')}, 'Remove task') : null) : null) : null);
}
function mgTasks(d) {
  const all = mgArr(d.tasks), set = all.filter(t => mgArr(t.levels).length), alone = set.filter(t => t.may === 'alone').length;
  const reach = (t, k) => t.levels.includes(k) ? k : 'tell';  // a task that only tells stays on Tells me
  const some = all.filter(t => !t.role);  // a role is on or off: "Set all to" leaves it as it is
  const same = ['tell', 'ask', 'alone'].find(k => some.every(t => t.may === reach(t, k)));
  return [mgProposal(d), h('section', {className:'card may-table', 'data-key':'mgr-tasks'},
    h('div', {className:'may-sum'}, h('div', {className:'may-sum-h'}, h('h2', {}, 'All tasks'), h('span', {className:'meta'}, alone + ' of ' + set.length + (alone === 1 ? ' runs alone.' : ' run alone.')), h('span', {className:'grow'}),
      h('span', {className:'meta', id:'mgr-all-l'}, 'Set all to:'), h('div', {className:'mgr-acts', role:'group', 'aria-labelledby':'mgr-all-l'}, ['tell', 'ask', 'alone'].map(k => h('button', {type:'button', className:'btn outline sm', 'aria-pressed':String(same === k), 'data-mgr':'may', 'data-task':'all', 'data-level':k, 'data-key':'mgr-all-' + k, disabled:mgUi.busy.has('may')}, d.levels[k]))))),
    all.map(t => mgTask(d, t)), mgAdd(d)),
  h('section', {className:'card', 'data-key':'mgr-always'}, h('header', {className:'card-h'}, h('h2', {}, 'Always asks you first'), h('span', {className:'muted'}, 'Also when a task runs alone')),
    mgArr(d.always).map(a => {
      const box = h('input', {type:'checkbox', 'data-mgr-always':a.id, 'data-key':'mgr-always-' + a.id, disabled:mgUi.busy.has('always')});
      box.checked = a.on === true;
      return h('label', {className:'mgr-check', 'data-key':'mgr-always-row-' + a.id}, box, h('span', {className:'grow'}, clean(a.words)));
    }))];
}
function mgDid(d) {
  const rows = mgArr(d.did);
  if (!rows.length) return window.UI.pageEmpty({title:'Nothing yet', text:'What the Manager does, or would do, shows up here with the reason.', dataKey:'mgr-did-empty'});
  return h('section', {className:'card', 'data-key':'mgr-did'}, rows.map((r, i) => h('div', {className:'mgr-line', 'data-key':'mgr-did-' + (r.id || r.at + i)},
    h('time', {datetime:r.at || null}, mgStamp(r.at)),
    h('div', {}, h('strong', {}, mgDidWords(r)), r.ticket && r.key ? [' ', h('a', {href:href(r.ticket)}, h('span', {className:'key'}, clean(r.key)), ' ', clean(r.title || ''))] : null, h('p', {className:'muted'}, mgDidWhy(r))),
    h('div', {className:'mgr-acts'}, r.undone ? h('span', {className:'meta'}, 'Undone') : r.undo ? h('button', {type:'button', className:'btn outline sm', 'data-mgr':'undo', 'data-id':r.id, 'data-key':'mgr-undo-' + r.id, disabled:mgUi.busy.has('undo')}, 'Undo') : null))));
}
function mgCost(d) {
  const c = d.cost, list = [...new Set([...MG_LIMITS, c.limit])].sort((a, b) => a - b);
  const sel = h('select', {id:'mgr-limit', className:'select', 'data-mgr-limit':'', 'data-key':'mgr-limit', disabled:mgUi.busy.has('limit')}, list.map(n => h('option', {value:String(n)}, n ? '$' + n + ' a day' : 'No AI')));
  sel.value = String(c.limit);
  const rows = [...mgArr(d.tasks).filter(t => !t.role).map(t => [t.title, t.cost]), ['Talking to it', c.by_task?.chat || 0]];
  return [h('section', {className:'card', 'data-key':'mgr-limit-card'}, h('header', {className:'card-h'}, h('h2', {}, 'Limit')),
    h('div', {className:'mgr-need'}, h('div', {className:'mgr-acts'}, h('label', {className:'grow', for:'mgr-limit'}, 'Most it may use'), sel), c.limit ? mgBar(c) : null,
      h('p', {className:'muted'}, (c.limit ? mgUsd(c.used) + ' used today, with the helpers it starts. ' : '') + 'At 80 % it stops using the big model. At the limit it still looks, but without AI, stops the helpers it started alone, and tells you once.'),
      c.blind ? h('p', {className:'meta'}, 'What its chat or a helper costs cannot be read with this AI tool, so it is not in this number.') : null)),
  h('section', {className:'card', 'data-key':'mgr-by-task'}, h('header', {className:'card-h'}, h('h2', {}, 'Today by task')),
    rows.map(([name, usd]) => h('div', {className:'mgr-line no-t'}, h('span', {}, clean(name)), h('span', {className:usd ? '' : 'muted'}, usd ? mgUsd(usd) : 'No AI used'))))];
}
function managerPage() {
  managerFresh();
  const d = mgUi.data;
  if (!d) {
    const head = heading(MG_NAME, 'Looks after this workspace.');
    return mgUi.failed ? fragment(head, window.UI.pageNotice({tone:'error', what:'The Manager could not be read.', still:'Nothing was changed. Your tickets and helpers work as before.', dataKey:'mgr-failed',
      action:h('button', {type:'button', className:'btn primary sm', 'data-mgr':'retry', 'data-key':'mgr-retry'}, 'Try again')})) : fragment(head, h('div', {'data-key':'mgr-loading', 'aria-busy':'true'}, skeletonFor('section')));
  }
  const live = typeof liveAddon === 'function' && liveAddon();
  const notice = mgNotice(d), needs = mgArr(d.needs), filled = !String(notice?.innerHTML || '').includes('btn primary');
  const tile = (key, label, ...value) => h('div', {className:'stat-tile', 'data-key':'mgr-n-' + key}, h('span', {className:'stat-label'}, label), ...value);
  const tab = route().tab || 'tasks';
  // ORCH-6547: the tool is not signed in or cannot be reached: Talk to it is off and the shared sentence says why (a click did nothing)
  const out = live && window.LiveNew?.signedOut?.() && !liveBarNewOpen(state.sessions, 'manager');
  return fragment(heading(MG_NAME, mgSub(d), {actions:fragment(live ? h('button', {type:'button', className:'btn outline', 'data-mgr':'talk', 'data-key':'mgr-talk', disabled:mgUi.busy.has('talk') || !!out}, mgUi.busy.has('talk') ? 'Opening…' : 'Talk to it') : null, mgSwitch(d))}), out ? window.LiveNew.signInFor('mgr-sign-in') : null, notice,
    h('div', {className:'mgr-stats' + (d.on ? '' : ' is-off'), 'data-key':'mgr-stats'},
      tile('needs', 'Needs you', h('span', {className:'stat-value'}, String(needs.length))),
      tile('done', 'Done lately', h('span', {className:'stat-value'}, String(d.done || 0))),
      tile('used', 'Used today', h('span', {className:'stat-value'}, mgUsd(d.cost.used), d.cost.limit ? h('span', {className:'meta'}, ' of ' + mgUsd(d.cost.limit)) : null), d.cost.limit ? mgBar(d.cost) : null)),
    needs.length ? h('section', {className:'card', 'data-key':'mgr-needs'}, h('header', {className:'card-h'}, h('h2', {}, 'Needs you')), needs.map((n, i) => mgNeed(n, filled && !i))) : null,
    h('div', {className:'tabs', role:'tablist', 'aria-label':MG_NAME, 'data-key':'mgr-tabs'}, MG_TABS.map(([k, name]) => h('button', {type:'button', role:'tab', id:'mgr-tab-' + k, 'aria-selected':String(tab === k), 'aria-controls':'mgr-pane', tabindex:tab === k ? '0' : '-1', 'data-mgr':'tab', 'data-tab':k, 'data-key':'mgr-tab-' + k}, name))),
    h('div', {className:'stack', role:'tabpanel', id:'mgr-pane', 'aria-labelledby':'mgr-tab-' + tab, 'data-key':'mgr-pane-' + tab}, tab === 'did' ? mgDid(d) : tab === 'cost' ? mgCost(d) : mgTasks(d)));
}

// ---- Home: the short report, only while the Manager is on. What needs the person is already in Home's Needs you.
function managerReport() {
  if (snapshot || state?.settings?.manager_on !== true) return null;
  managerFresh();
  const d = mgUi.data?.on ? mgUi.data : null, n = mgArr(d?.needs).length;
  const words = !d ? 'Reading…' : d.state === 'stopped' ? 'It stopped at ' + mgStamp(d.since) + '. Nothing is looked after until it runs again.' : d.state === 'paused' ? 'It is paused with all automation here.'
    : (d.done ? 'Did ' + d.done + (d.done === 1 ? ' thing' : ' things') + ' in the last day.' : 'Nothing to do in the last day.') + (n ? ' ' + n + (n === 1 ? ' question waits' : ' questions wait') + ' for you.' : '')
      + (d.cost.state === 'full' ? ' The limit of $' + d.cost.limit + ' for today is reached.' : d.cost.limit ? ' ' + mgUsd(d.cost.used) + ' of ' + mgUsd(d.cost.limit) + ' used today.' : '');
  return h('section', {className:'card home-card', 'data-key':'manager-card'},
    h('header', {className:'card-h'}, h('h2', {}, MG_NAME), h('span', {className:'grow'}), h('a', {className:'btn ghost sm', href:'#manager', 'data-key':'manager-open'}, 'Open →')),
    h('div', {className:'card-row', 'data-counts':'0'}, h('p', {className:'grow', 'data-key':'manager-words'}, words)));
}

// ---- clicks
async function mgAct(lock, op, args, done = '') {
  if (mgUi.busy.has(lock)) return {ok:false};
  mgUi.busy.add(lock); render();
  const r = await act(op, args);
  if (r.ok) { if (done) window.orch?.toast?.(done, 'ok'); } else window.orch?.toast?.(String(r.text || 'Could not save it.').slice(0, 300), 'error');
  await managerLoad(true);  // also after a refusal: the page goes back to what is really set
  mgUi.busy.delete(lock); render();
  return r;
}
// the sentence becomes the form (read only, no AI); nothing is added before the person says Add task
async function mgRead() {
  const say = mgUi.say.trim();
  if (!say) return document.querySelector?.('[data-mgr-say]')?.focus();
  mgUi.busy.add('add'); render();
  try {
    const res = await fetch('/api/manager/form?say=' + encodeURIComponent(say), {cache:'no-store'});
    if (res.ok) mgUi.form = await res.json(); else window.orch?.toast?.((await res.text()).slice(0, 300), 'error');
  } catch (_) { window.orch?.toast?.('Could not read it. Try again.', 'error'); }
  mgUi.busy.delete('add'); render();
  return null;
}
async function mgClick(b) {
  const k = b.dataset.mgr, d = mgUi.data, task = b.dataset.task;
  if (k === 'retry') return managerLoad(true);
  if (k === 'tab') { location.hash = '#manager' + (b.dataset.tab === 'tasks' ? '' : '/' + b.dataset.tab); return document.getElementById('mgr-tab-' + b.dataset.tab)?.focus({preventScroll:true}); }
  if (k === 'open') { if (!mgUi.open.delete(task)) mgUi.open.add(task); return render(); }
  if (k === 'talk') {
    if (mgUi.busy.has('talk')) return null;
    mgUi.busy.add('talk'); render();
    try { await window.LiveBar?.startNew?.('manager'); } finally { mgUi.busy.delete('talk'); render(); }
    return null;
  }
  if (k === 'read') return mgRead();
  if (k === 'cancel') { mgUi.form = null; return render(); }
  if (k === 'add') {
    const f = mgUi.form;
    if (!f) return null;
    const r = await mgAct('add', 'manager.add', {what:f.what, when:f.when, may:f.may, model:f.model}, 'Task added.');
    if (r.ok) { mgUi.form = null; mgUi.say = ''; render(); }
    return r;
  }
  if (k === 'remove') return mgAct('remove', 'manager.remove', {task}, 'Task removed.');
  if (k === 'setup' || k === 'no-setup') {
    const set = mgSet(d), picks = k === 'setup' ? mgPicks(set).filter(p => p.on).map(p => ({n:p.n, may:p.may})) : [];
    return mgAct('setup', 'manager.setup', {kind:k === 'setup' ? set.id : 'none', picks});
  }
  if (k === 'earn') return mgAct('earn:' + task + ':' + b.dataset.actionId, 'manager.alone', {task, action:b.dataset.actionId, on:b.dataset.on === 'yes'});
  if (k === 'on') return mgAct('on', 'manager.on', {on:d?.on !== true});
  if (k === 'resume') return mgAct('resume', 'pause.resume', {});
  if (k === 'may') return mgAct('may', 'manager.may', {task, level:b.dataset.level});
  if (k === 'look') return mgAct('look', 'manager.check', {task});
  if (k === 'undo') return mgAct('undo', 'manager.undo', {id:b.dataset.id}, 'Undone.');
  if (k === 'answer') {
    const q = mgArr(d?.needs).find(n => n.question === b.dataset.mgrQ);
    if (q) return mgAct('q:' + q.question, 'answer', {ticket:q.ticket, question:q.question, digest:q.digest, answer:b.dataset.answer}, 'Answered: ' + b.dataset.answer);
  }
  return null;
}
if (typeof document === 'object' && document.addEventListener) {
  document.addEventListener('click', e => { const b = e.target.closest?.('[data-mgr]'); if (b && !b.disabled) mgClick(b); });
  document.addEventListener('change', e => {
    const box = e.target.closest?.('[data-mgr-always]'), sel = e.target.closest?.('[data-mgr-limit]');
    // shown at once; the read after the click says what is really set
    if (box) { const row = mgArr(mgUi.data?.always).find(a => a.id === box.dataset.mgrAlways); if (row) row.on = box.checked; }
    if (sel && mgUi.data) mgUi.data.cost.limit = Number(sel.value);
    const t = e.target, form = t.closest?.('[data-mgr-form]'), kind = t.closest?.('[data-mgr-kind]'), pick = t.closest?.('[data-mgr-pick]'), may = t.closest?.('[data-mgr-may]');
    if (form && mgUi.form) mgUi.form[form.dataset.mgrForm] = form.value;
    if (kind) { mgUi.pick.kind = kind.value; render(); }
    if (pick) { mgUi.pick.off[pick.checked ? 'delete' : 'add'](pick.dataset.mgrPick); render(); }
    if (may) mgUi.pick.may[may.dataset.mgrMay] = may.value;
    if (box) mgAct('always', 'manager.always', {line:box.dataset.mgrAlways, on:box.checked});
    if (sel) mgAct('limit', 'manager.limit', {dollars:Number(sel.value)});
  });
  document.addEventListener('input', e => {  // kept while the page is drawn again
    const say = e.target.closest?.('[data-mgr-say]'), form = e.target.closest?.('[data-mgr-form]');
    if (say) mgUi.say = say.value;
    if (form && mgUi.form) mgUi.form[form.dataset.mgrForm] = form.value;
  });
  document.addEventListener('keydown', e => { if (e.key === 'Enter' && e.target.closest?.('[data-mgr-say]')) { e.preventDefault(); mgRead(); } });
  document.addEventListener('keydown', e => {  // the arrow keys move between the tabs
    const t = e.target.closest?.('[role=tab][data-mgr=tab]'), step = {ArrowRight:1, ArrowLeft:-1}[e.key];
    if (!t || !step) return;
    e.preventDefault();
    const at = MG_TABS.findIndex(([k]) => k === t.dataset.tab);
    mgClick({dataset:{mgr:'tab', tab:MG_TABS[(at + step + MG_TABS.length) % MG_TABS.length][0]}});
  });
}
