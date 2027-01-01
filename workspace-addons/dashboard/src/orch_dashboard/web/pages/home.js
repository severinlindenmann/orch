'use strict';
// Page controls use direct listeners; h() only sets attributes.
function changeUnavailable() {
  const banner = document.getElementById('connection');
  if (banner?.hidden !== false || banner.dataset?.kind === 'slow') return false;  // a slow answer is no failure: changes go on
  window.orch.toast(banner.dataset?.kind === 'error' ? 'orch had a problem. Your change was not sent; try again in a moment.' : "Can't reach orch. Your change was not sent; try again in a moment.", 'error');
  return true;
}
function changeError(result) {
  if (result.status === 0) return "Can't reach orch. Your change was not sent; try again in a moment.";
  const text = window.DashHelpers.scrubText(result.text);
  // the page was older than the ticket (a new round started, the work changed): nothing was approved
  if (/changed while you worked|Read it again/i.test(text)) return 'This ticket changed since you opened it. Look at it again, then accept.';
  // an answer to a question that is settled or changed meanwhile (ORCH-1047): plain words, no question id
  if (/^q[0-9]+ is already answered/.test(text)) return 'This question was already answered.';
  if (/^q[0-9]+ changed after it was shown/.test(text)) return 'This question changed since you saw it. Look at it again, then answer.';
  return text;
}
// ORCH-5821: a switch that came turned on with the files, with the one press that turns it on on this computer.
function switchHereRow(row, key) {
  const keys = array(state?.settings?.not_here);
  return listRow(key, clean(row.title), clean(row.text), snapshot || !keys.length ? null
    : h('button', {type:'button', className:'btn outline sm', 'data-action':'switch-here', 'data-keys':keys.join(' '), 'data-key':key + '-here'}, 'Turn on here'), {'data-need-row':row.id});
}
// A row of the quiet list at the foot of Home (O-01 D): something to know that is neither blocked work nor a card of
// the Review page: an add-on's own row with its buttons, a notice, a wait that is late.
// ORCH-4795: an add-on that became part of another one which is not on here: turn that one on, or never be asked again
function movedRow(row, key) {
  const to = row.turn_on, busy = locks.has(key);
  const later = button('Not now', 'quiet sm', async () => {
    if (changeUnavailable() || locks.has(key)) return;
    locks.add(key); render();
    try {
      const result = await act('addon.dismiss', {name:to.old});
      window.orch.toast(result.ok ? 'You can turn it on later in Settings › Add-ons.' : changeError(result), result.ok ? 'ok' : 'error');
    } finally { locks.delete(key); render(); }
  });
  // the one window that adds an add-on: what it does, one Yes, then its steps (it may have to be installed first)
  const on = button('Turn on ' + to.label, 'outline sm', () => { if (!changeUnavailable()) addonCatalog(null, to.name); });
  later.dataset.key = key + '-later'; on.dataset.key = key + '-on';
  later.disabled = on.disabled = busy;
  return h('div', {className:'card-row home-need need-acts', 'data-key':key, 'data-need-row':row.id},
    h('div', {className:'grow'}, h('p', {}, h('strong', {}, clean(row.title))), h('p', {className:'meta'}, clean(row.text))),
    h('div', {className:'acts'}, later, on));
}
function noteRow(row) {
  const key = 'need-' + row.id;
  if (row.kind === 'switch:not-here') return switchHereRow(row, key);  // ORCH-5821
  if (!snapshot && row.source === 'core' && row.turn_on) return movedRow(row, key);
  if (needActs(row).length) return needActionsRow(row, key);
  if (!row.ticket && array(row.answer?.options).length) return needNoticeRow(row, key);
  const t = ticketOf(row.ticket), source = !t && row.source ? addonName(row.source) : '', when = typeof age === 'function' ? age(row.since) : '';
  const meta = [t ? [window.DashHelpers.ticketKey(t), clean(t.title)].filter(Boolean).join(' ') : source, when].filter(Boolean).join(' · ');
  const said = shortQuestion(needQuestion(row)), title = source && String(said).trim().toLowerCase() === String(row.source).toLowerCase() ? source : window.DashHelpers.plainWhy(said, 'The helper');
  // ORCH-4802: Monitor's row has no ticket: what happens next is its second line, and Monitor is one click away
  const watch = !t && row.source === 'monitor';
  const open = t ? h('a', {className:'btn outline sm', href:href(t.id), 'data-key':key + '-open'}, 'Open')
    : watch ? h('a', {className:'btn outline sm', href:'#addon/monitor', 'data-key':key + '-open'}, 'Open Monitor') : null;
  return listRow(key, clean(title), watch && row.kind === 'monitor:hold' ? clean(row.text) : meta, open, {'data-need-row':row.id});
}
// The Factory page's address of an order's draft or proposal (the Review card links there); the ticket without that page.
function factoryOrderHref(id, part) {
  const page = typeof addons === 'function' && addons().some(a => a.name === 'factory' && a.page);
  return page && /^t_[a-z0-9]{6,16}$/.test(id) ? '#addon/factory/#/order/' + id + '/' + part : href(id);
}
const isFactoryDraftRow = row => !!window.DashHelpers.isFactoryDraft?.(row);
// A row that offers choices but belongs to no ticket cannot be answered as a ticket question (the answer needs a
// ticket). It shows as a plain notice and can always be put off for the day.
function needNoticeRow(row, key) {
  const later = snapshot ? null : button('Not now', 'quiet sm', () => {
    try { localStorage.setItem(NEED_LATER, JSON.stringify({...needsLater(), [row.id]:today()})); } catch (_) { /* fine without storage */ }
    window.orch.toast('Asking again tomorrow.', 'ok'); render();
  });
  if (later) later.dataset.key = key + '-later';
  return h('div', {className:'card-row home-need need-acts need-notice', 'data-key':key, 'data-need-row':row.id},
    h('div', {className:'grow'}, h('p', {}, clean(row.text || row.title)), h('p', {className:'meta'}, typeof capitalise === 'function' ? capitalise(row.source || 'orch') : 'orch')),
    h('div', {className:'acts'}, later));
}
// The display name of an add-on from its id ("sync" -> "Sync"): its dashboard label, else the id with a capital.
function addonName(id) {
  const a = typeof addons === 'function' ? addons().find(x => x.name === id) : null;
  return typeof addonLabel === 'function' && a ? addonLabel(a) : String(id).replace(/^./, c => c.toUpperCase());
}
// A command the helper wrote in backticks in its question ("Sign in again with `az login`") shows with a Copy button (ORCH-218).
function questionCommandRows(text, key) {
  if (!window.UI?.commandCopy || !window.DashHelpers.questionCommands) return null;
  return window.DashHelpers.questionCommands(text).map((c, i) => window.UI.commandCopy(c, {dataKey:key + '-cmd-' + i}));
}
function needQuestionOf(row) { return array(ticketOf(row.ticket)?.questions).find(q => q.id === row.answer?.question); }
function needQuestion(row) { return needQuestionOf(row)?.text || row.title || row.text; }
// An add-on row that names its own buttons (needs.schema.json `actions`, e.g. sync): each runs that add-on's verb on
// the one generic op, a signed one after the person's sign step; "Not now" waits a day, "View file" opens the file.
// The only core op a row may name is the existing, signed private.move, and only in a row of the sync add-on. Its button
// and sign step always use the core's own words below: a row's label and review are never shown for a core op.
const NEED_OPS = {'private.move':{label:'Move', title:'Move your orch files out of the team repository?',
  body:'Why: your team’s repository holds orch files that are not shared with the team, so everyone on the team sees each change. Where: they stay in this folder on this computer; the team repository no longer keeps them. Your team’s files are not touched.',
  done:'Moved your orch files.'}};
const needOp = (row, a) => row.source === 'sync' && typeof a.op === 'string' && Object.prototype.hasOwnProperty.call(NEED_OPS, a.op) ? NEED_OPS[a.op] : null;
const needLabel = a => a.core ? a.core.label : a.label;
const NEED_LATER = 'orch.needs.later';
function needsLater() {
  try { const v = JSON.parse(localStorage.getItem(NEED_LATER) || '{}'); return v && typeof v === 'object' ? v : {}; } catch (_) { return {}; }
}
const laterToday = row => { const day = needsLater()[row.id]; return !!day && day === today(); }; // only a "Not now" button sets it
// a core op: only {op, core wording}, always signed; an add-on verb, "Not now" or "View file" as the row names it
const needAct = (row, a) => {
  if (!a || typeof a !== 'object') return null;
  if ('op' in a) { const core = needOp(row, a); return core ? {op:a.op, core, sign:true} : null; }
  return typeof a.label === 'string' && (a.later || a.view || a.page === true || /^[a-z][a-z-]{0,20}$/.test(String(a.verb || ''))) ? a : null;
};
const needActs = row => !snapshot && /^[a-z][a-z0-9-]{1,31}$/.test(String(row.source || '')) && row.source !== 'core' ? array(row.actions).map(a => needAct(row, a)).filter(Boolean).slice(0, 4) : [];
async function needActRun(row, a) {
  const result = a.op ? await act(a.op, {}) : await act('addon.act', {addon:row.source, verb:a.verb, target:a.target});
  if (!a.sign) window.orch.toast(result.ok ? 'Done.' : changeError(result), result.ok ? 'ok' : 'error');
  if (!result.ok && result.status && !a.op) await needsReload();
  return result;
}
// ORCH-6688: an add-on refused a click, often because what the row says changed meanwhile: the page shows it as it is now
async function needsReload() {
  try {
    const res = await fetch('/api/state?fresh=1', {cache:'no-store'});
    if (res.ok) accept(await res.json());
  } catch (_) { /* the next refresh brings it */ }
}
function needActionsRow(row, key) {
  // ORCH-4920: a row whose one button opens the add-on's own page: what is wrong, the facts, the page
  const open = needActs(row).find(a => a.page === true);
  if (open) return blockedRow(key, 'addon', h('strong', {}, clean(row.title)), clean(row.text),
    h('a', {className:'btn outline sm', href:'#addon/' + row.source, 'data-key':key + '-open'}, clean(open.label)), {'data-need-row':row.id});
  const acts = needActs(row), signed = acts.some(a => a.sign && !a.later && !a.view);
  const source = typeof addonLabel === 'function' && typeof addons === 'function' ? addonLabel(addons().find(a => a.name === row.source) || {name:capitalise(row.source)}) : capitalise(row.source);
  const controls = acts.map(named => {
    const quiet = named.later || named.view;
    const control = button(needLabel(named), quiet ? 'quiet sm' : 'outline sm', async () => {
      // ORCH-6688: a redraw keeps this button and its listener and updates only its attributes: what it acts on is read
      // from there, so a click is always for the line shown now
      const a = control.dataset.needTarget === undefined ? named : {...named, target:control.dataset.needTarget};
      if (changeUnavailable() || locks.has(key)) return;
      if (a.later) {
        try { localStorage.setItem(NEED_LATER, JSON.stringify({...needsLater(), [row.id]:today()})); } catch (_) { /* fine without storage */ }
        window.orch.toast('Asking again tomorrow.', 'ok'); render(); return;
      }
      if (a.view) { if (typeof previewFile === 'function' && a.view.ticket && a.view.name) previewFile(a.view.ticket, 'artifacts', a.view.name); return; }
      if (a.core) { signStep({title:a.core.title, body:a.core.body, done:a.core.done, run:() => needActRun(row, a)}); return; }
      // the sign step shows the add-on's review of exactly what it will sign (signedAct), not the row's text
      if (a.sign) { signedAct({addon:row.source, verb:a.verb, target:a.target}, String(a.review?.done || '').slice(0, 120)); return; }
      locks.add(key);
      try { await needActRun(row, a); } finally { locks.delete(key); render(); }
    });
    control.dataset.key = key + '-act-' + needLabel(named);
    if (typeof named.target === 'string') control.dataset.needTarget = named.target;
    return control;
  });
  return h('div', {className:'card-row home-need need-acts', 'data-key':key, 'data-need-row':row.id},
    h('div', {className:'grow'}, h('p', {}, clean(row.text)), h('p', {className:'meta'}, source)),
    h('div', {className:'acts'}, signed ? h('span', {className:'sig', 'data-key':key + '-sig'}, iconEl('shield'), 'Needs your OK') : null, controls));
}
// O-01 D (owner, 28 Nov): Home answers one question first: is anything broken or blocked? "Blocked now" lists only what
// stops work, each as one line with one action: a sign-in or tool that stopped, a helper that could not start, a
// merge that waits, a helper that waits for an OK on its screen or keeps failing, an idle helper, a service work
// depends on. Questions and results are never rows here: they are one line that opens Review.
function blockedRow(key, kind, what, why, action, attrs = {}) {
  // data-counts: how much of THE number (the Review badge) the row carries; the browser check adds them up (ORCH-476)
  return h('div', {className:'card-row home-need need-acts', 'data-key':key, 'data-blocked':kind, 'data-counts':'0', ...attrs},
    h('div', {className:'grow'}, h('p', {}, what), why ? h('p', {className:'meta'}, why) : null),
    action ? h('div', {className:'acts'}, action) : null);
}
const ticketLink = t => h('a', {href:href(t.id)}, window.DashHelpers.keyTag(t, h), clean(t.title));
// Work that stopped short (core rows): a pull request left open after its checks passed (Merge), a helper idle at its
// prompt (Remind), a helper that is gone with tasks open on a started ticket (Continue, ORCH-5709), a helper waiting on
// the person's OK on its screen or a step whose checks keep failing (Open: the answer is on the ticket). A ticket the Reviewer was not sure about is a card of the Review page, not a row here.
const STUCK_ROWS = ['helper:permission', 'helper:failing', 'reviewer:unsure'];
const HELPER_ROWS = ['helper:unmerged', 'helper:idle', 'helper:gone', ...STUCK_ROWS];
const isHelperRow = row => !!row && row.source === 'core' && HELPER_ROWS.includes(row.kind) && !!row.ticket;
// The words sent to the helper are fixed here; the Review page's stuck card sends the same ones.
const MERGE_ASK = 'The pull request of this ticket passed its checks but is still open. If the ticket or the workspace rules say to merge it, merge it now and record it on the ticket; if not, say on the ticket why it stays open.';
const NUDGE = 'You have been idle for a while with open tasks on this ticket. Carry on with the next open task, or ask if something blocks you.';
// report(result): how the start went that Take over sent (pages/start.js startDirect, ORCH-5518); an answer with
// told:true already has its notice on screen.
async function nudgeHelper(tid, text, report) {
  const sent = await act('run.send', {ticket:tid, text});
  if (!sent.ok) return sent;
  return state.runs?.[tid]?.running === true ? sent : startDirect({ticket:tid}, report);
}
async function restartFresh(tid, report) {
  if (state.runs?.[tid]?.running === true) {
    const stopped = await act('run.stop', {ticket:tid});
    if (!stopped.ok) return stopped;
  }
  return startDirect({ticket:tid, fresh:true}, report);
}
function stoppedRow(row) {
  const key = 'need-' + row.id, t = ticketOf(row.ticket), pull = row.pull || {};
  const click = (label, done, run) => {
    const control = button(label, 'outline sm', async () => {
      if (changeUnavailable() || locks.has(key)) return;
      locks.add(key);
      try {
        const say = result => window.orch.toast(result.ok ? done : changeError(result), result.ok ? 'ok' : 'error');
        const result = await run(say);
        if (!result.told) say(result);
      } finally { locks.delete(key); render(); }
    });
    control.dataset.key = key + '-act-' + label;
    return control;
  };
  const pullNumber = (/\/pull\/(\d+)(?:[/?#]|$)/.exec(String(pull.url || '')) || [])[1];
  const action = row.kind === 'helper:unmerged' ? (snapshot ? null : click(pullNumber ? 'Merge #' + pullNumber : 'Merge pull request', 'Merged', () => act('pull.merge', {ticket:row.ticket, url:pull.url, head:pull.head})))
    : row.kind === 'helper:idle' ? (snapshot ? null : click('Remind', 'Message sent', say => nudgeHelper(row.ticket, NUDGE, say)))
    // ORCH-5709: the helper is gone with tasks open: the one Start button, as Continue (as startFailedRow's Try again)
    : row.kind === 'helper:gone' ? (snapshot ? null : (t && startHost(t, key + '-continue', {label:'Continue', continueLabel:'Continue'})) || click('Continue', 'Helper started', say => startDirect({ticket:row.ticket}, say)))
    : t ? h('a', {className:'btn outline sm', href:href(t.id), 'data-key':key + '-open'}, 'Open') : null;
  const link = row.kind === 'helper:unmerged' && /^https:\/\/github\.com\//.test(String(pull.url || '')) ? h('a', {href:pull.url, target:'_blank', rel:'noopener noreferrer'}, 'Pull request') : null;
  return blockedRow(key, 'stopped', clean(row.text), [t ? ticketLink(t) : clean(row.title), link ? [' · ', link] : null], action,
    {'data-need-row':row.id, 'data-stopped':row.kind, 'data-counts':'1'});
}
function startFailedRow(t, sf) {
  const key = 'start-failed-' + t.id;
  const again = snapshot ? null : startHost(t, key + '-retry', {label:'Try again', continueLabel:'Try again'}) || button('Try again', 'outline sm', async () => {
    if (changeUnavailable()) return;
    const say = result => window.orch.toast(result.ok ? 'Starting again' : changeError(result), result.ok ? 'ok' : 'error');
    const result = await startDirect({ticket:t.id}, say);
    if (!result.told) say(result);
  });
  return blockedRow(key, 'start', clean(sf.text), ticketLink(t), again, {'data-counts':'1'});
}
// One row of a quiet list: the title, one line saying where it comes from, and ONE button.
function listRow(key, title, meta, action, attrs = {}) {
  return h('div', {className:'card-row', 'data-key':key, ...attrs}, h('div', {className:'grow'}, h('h3', {}, title), meta ? h('p', {className:'meta'}, meta) : null), action);
}
// A long add-on question (a whole proposal) shows as its first sentence; the full text is in the question card.
function shortQuestion(text) {
  // "e.g." and "i.e." end no sentence
  const said = String(text || '');
  // a Factory stop names what to decide in its second sentence (ORCH-6913): without it every stop of a stage reads the same
  let first = (/^Stop at [^.?]{1,40}\. Decide: [^.?(\n]+/.exec(said) || [])[0]?.trim() || said.split(/(?<![\s(](?:e\.g|i\.e)\.)(?<=[?.])\s/)[0].trim();
  // ORCH-6418: a quote is never cut in its middle: the words before it say what is asked, else the whole quote stays
  if (first.split('"').length % 2 === 0) {
    const at = first.lastIndexOf('"'), before = first.slice(0, at).trim().replace(/:$/, ''), end = said.indexOf('"', at + 1);
    first = before || (end > 0 ? said.slice(0, end + 1).trim() : first);
  }
  return first.length > 110 ? first.slice(0, 107) + '…' : first;
}
// Changes a helper made in its own copy, waiting to be added to the person's files (the signed copies.approve path).
function changeRow(t) {
  let action = h('a', {className:'btn outline sm', href:href(t.id)}, 'See what changed');
  if (!snapshot && t.bring_back?.tip && typeof ticketBringBackDialog === 'function') {
    action = h('button', {type:'button', className:'btn outline sm', 'data-key':'add-files-' + t.id}, 'Apply changes');
    action.onclick = () => ticketBringBackDialog(t);
  }
  return listRow('change-' + t.id, [window.DashHelpers.keyTag(t, h), clean(t.title)], t.bring_back?.empty ? 'No changes to apply' : 'Apply the changes?', action);
}
// One group per ticket; a single question asked the same way (same words, same choices) on several tickets is one group.
// ORCH-6972: the backup's question about one missing ticket (Leave deleted | OK) stands in Needs you, not at the foot.
// It is not a card of Review, so Home adds it to its own number, as it does the Spaces' rows.
const isAskRow = row => row?.kind === 'sync:deleted' && needActs(row).length > 1;
function homeNeeds(rows) {
  const groups = new Map(), out = [], byQuestion = new Map();
  for (const row of rows) {
    const key = isHelperRow(row) || isAskRow(row) ? row.id : isFactoryDraftRow(row) ? 'draft:' + row.ticket : row.ticket || row.id;  // work that stopped never hides behind a question of its ticket
    if (!groups.has(key)) groups.set(key, {row, count:0, same:[], asked:0});
    const g = groups.get(key);
    if (g.row !== row && !g.row.answer?.question && row.answer?.question && !isHelperRow(g.row)) g.row = row;  // a question leads its ticket's row
    g.count++;
    if (row.ticket && row.answer?.question) g.asked++; else if (isFactoryDraftRow(row)) g.asked = 1;  // a ready Factory draft is one of THE number
  }
  for (const g of groups.values()) {
    const options = array(g.row.answer?.options);
    const sig = g.count === 1 && g.row.ticket && options.length && !needActs(g.row).length ? clean(needQuestion(g.row)).toLowerCase() + '\n' + options.join('\n') : null;
    const first = sig && byQuestion.get(sig);
    if (first) { first.same.push(g.row); first.asked += g.asked; continue; }
    if (sig) byQuestion.set(sig, g);
    out.push(g);
  }
  return out;
}
// ORCH-1741: results whose pull request is on its way in (in the merge queue, or its checks only just passed) need
// nobody: one quiet line, no card, not counted. They come back as a result to check if it is not merged after all.
// ORCH-5734: the same words as on Review (DashHelpers.mergeWaitWords).
function queueLine(queued) {
  const n = array(queued).length;
  return n ? h('div', {className:'card-row', 'data-key':'needs-queue'}, h('span', {className:'meta'}, window.DashHelpers.mergeWaitWords(n, state?.counts?.needs_you?.queue_since, now().getTime()))) : null;
}
// ORCH-4922: a warning with no button that must be seen (`own_line`, e.g. a computer that does not answer): its own line
// with since when and a link to its add-on's page, never folded into "nothing to do" and never counted.
function ownLineRow(row) {
  const key = 'need-' + row.id, a = typeof addons === 'function' ? addons().find(x => x.name === row.source) : null;
  const stamp = window.UI?.stamp ? window.UI.stamp(row.since) : '', since = stamp ? 'since ' + stamp.replace(/^today /, '') : '';
  const open = a?.page && !snapshot ? h('a', {className:'btn outline sm', href:'#addon/' + a.name, 'data-key':key + '-open'}, clean(a.page.label || 'Open')) : null;
  return listRow(key, clean(row.title), [addonName(row.source), since].filter(Boolean).join(' · '), open, {'data-need-row':row.id});
}
let notesOpen = false;
// The notes that need no answer ("11 sync notes, nothing to do") are one quiet line; Show lists them.
function notesLine(notices) {
  const sources = [...new Set(notices.map(n => addonName(n.source || 'orch').toLowerCase()))];
  const label = notices.length + ' ' + (sources.length === 1 ? sources[0] + ' ' : '') + (notices.length === 1 ? 'note' : 'notes') + ', nothing to do';
  return h('div', {className:'card-row', 'data-key':'needs-notes'}, h('span', {className:'meta'}, label),
    button(notesOpen ? 'Hide' : 'Show', 'ghost xs', () => { notesOpen = !notesOpen; render(); }));
}
// ORCH-2431: what is parked (state.parked, the core's list): one quiet line; Show lists each with its reason and Bring back.
let parkedOpen = false;
function parkedList() { return array(state?.parked).filter(r => r && ticketOf(r.ticket)); }
function parkedIds() { return new Set(array(state?.parked).map(r => r && r.ticket)); }
// a parked ticket gives no row on Home (the core leaves it out of needs and the number; this covers Home's own rows)
function isParked(t, ids = parkedIds()) { return !!t && (t.status === 'open' || ids.has(t.id)); }
function parkedLine(list) {
  const label = list.length + ' parked, ' + (list.length === 1 ? 'it asks' : 'they ask') + ' nothing until ' + (list.length === 1 ? 'it comes' : 'they come') + ' back';
  return h('div', {className:'card-row', 'data-key':'needs-parked'}, h('span', {className:'meta'}, label),
    button(parkedOpen ? 'Hide' : 'Show', 'ghost xs', () => { parkedOpen = !parkedOpen; render(); }));
}
function parkedRow(r) {
  const t = ticketOf(r.ticket), n = Number(r.questions) || 0;
  const meta = [clean(r.reason), n ? n + (n === 1 ? ' question' : ' questions') + ' kept' : ''].filter(Boolean).join(' · ');
  const back = snapshot || typeof bringBack !== 'function' ? null : h('button', {type:'button', className:'btn outline sm', 'data-key':'parked-back-' + t.id}, 'Bring back');
  if (back) back.onclick = () => bringBack(ticketOf(r.ticket));
  return listRow('parked-' + t.id, [window.DashHelpers.keyTag(t, h), h('a', {href:href(t.id)}, clean(t.title))], meta, back, {'data-counts':'0'});
}
// ORCH-4412 (owner's pick A on ORCH-4410): the questions, results and stopped work of a ticket in a Space wait in that
// Space's own Review, never in the main one. A ticket's Space is its own `space` field (a sub-ticket carries its
// parent's), counted only when this page knows that Space (state.spaces, open and finished ones); '' is the main Review.
let needSpaceList = null, needSpaceIds = new Set();
function needSpaces() {
  const list = Array.isArray(state?.spaces) ? state.spaces : [];
  if (needSpaceList !== list) { needSpaceList = list; needSpaceIds = new Set(list.filter(s => s && typeof s.id === 'string').map(s => s.id)); }
  return list;
}
function ticketSpace(t) {
  needSpaces();
  return t && typeof t.space === 'string' && needSpaceIds.has(t.space) ? t.space : '';
}
const needSpaceOf = tid => tid ? ticketSpace(ticketOf(tid)) : '';
// a needs-you item or a Review card: the core names its Space (ORCH-4412); an older core: its ticket says it
function itemSpace(i) {
  needSpaces();
  if (i && typeof i.space === 'string' && needSpaceIds.has(i.space)) return i.space;
  return needSpaceOf(i?.ticket || i?.ticketId);
}
// The Spaces that wait, with their number (needsToday of each), in the menu's order: [{space, n}]
function spacesWaiting() {
  return needSpaces().filter(sp => sp && typeof sp.id === 'string').map(sp => ({space:sp, n:needsToday(sp.id).count})).filter(x => x.n > 0);
}
// What needs the person today (Home, the Home badge and the Menu count all use this): the parts of the Home subtitle, summed.
// scope (ORCH-4412): '' = everything outside Spaces (the main Review, its badge), a space id = only that Space's.
function needsToday(scope = '') {
  const mine = r => (r && r.ticket ? needSpaceOf(r.ticket) : '') === scope;
  const rows = needsList().filter(mine);
  const hidden = rows.filter(laterToday);
  const live = rows.filter(r => !laterToday(r));
  const notices = live.filter(window.DashHelpers.isNotice);
  const needs = live.filter(r => !window.DashHelpers.isNotice(r) && !window.DashHelpers.isBringBack(r));
  const all = tickets().filter(t => ticketSpace(t) === scope);
  const failed = all.map(t => [t, window.DashHelpers.startFailure(t, state.runs?.[t.id], state.settings)]).filter(([t, sf]) => sf && !needs.some(n => n.ticket === t.id));
  const groups = homeNeeds(needs);
  const nu = state.counts?.needs_you, scoped = Array.isArray(nu?.items) ? {...state.counts, needs_you:{...nu, items:nu.items.filter(i => itemSpace(i) === scope)}} : state.counts;
  // ORCH-1741: with the core's count, only the tickets whose Check card shows are results to check: one the merge queue
  // holds waits on nobody (one line, queueLine), one with another card (a question, a pull request to merge) is that card
  const checks = Array.isArray(scoped?.needs_you?.items) ? new Set(scoped.needs_you.items.filter(i => i && !i.question && !i.stopped && !i.start).map(i => i.ticket)) : null;
  const review = all.filter(t => t.status === 'review' && (!checks || checks.has(t.id)));  // each result to check is one row and one count, like the Review page cards
  const queued = scope ? [] : array(state.counts?.needs_you?.queue);
  const resting = parkedIds();
  const changes = all.filter(t => t.bring_back?.state === 'waiting' && !isParked(t, resting));
  const asked = groups.length + failed.length, results = review;
  const drafts = groups.filter(g => isFactoryDraftRow(g.row)).length;  // a ready Factory draft waits like a question (ORCH-479)
  // what helpers need: a login that runs out soon is a row of Home's list; the stopped ones are the banner
  const logins = scope ? {soon:[], stopped:[]} : loginWarnings();
  // Work that stopped (stuck tickets, a pull request left open, an idle helper) is part of THE number, so Home, the
  // top bar, Menu, the live bar and the wall say the same (ORCH-705). A ticket the Reviewer was not sure about is that
  // row, not also a result to check.
  // One order is one item: a ticket whose ready Factory draft is a card of its own (a helper moved it to Review) is that
  // draft, not also a result to check, so the draft counts and its result row does not (owner-visible double count)
  const stuck = groups.filter(g => isHelperRow(g.row)), unsure = new Set([...stuck.filter(g => g.row.kind === 'reviewer:unsure').map(g => g.row.ticket),
    ...groups.filter(g => isFactoryDraftRow(g.row)).map(g => g.row.ticket)]);
  const hiddenResults = review.filter(t => unsure.has(t.id)).length;
  // ORCH-476: questions and results are the core's (state.counts); an older core without it: counted here as before
  const core = window.DashHelpers.needsYouFrom(scoped, hidden);
  const questions = core ? core.questions : window.DashHelpers.needsYouCount(needs), resultCount = core ? core.results : review.length;
  // #2385: the core counts the work that stopped (and leaves out the result a "Reviewer not sure" row stands for); an
  // older core: the rows are added here
  const stoppedCount = core && core.stopped != null ? core.stopped : stuck.length;
  // ORCH-1358: a helper that needs you on its screen (an OK in the terminal, no written question) is in Home's Helpers
  // list as Needs you and an orange chip in the live bar, so it counts here too; a ticket already counted is not again
  // (never a finished ticket, nor one already in the needs list or the core's count: a Home row, or one snoozed for
  // later or just answered)
  const counted = new Set([...rows.map(r => r.ticket), ...review.map(t => t.id), ...(core ? core.items.map(i => i.ticket) : [])]);
  const screenRows = window.DashHelpers.helperRows(all, state.runs, state.counts).filter(r => r.state === 'you' && !r.finished && !counted.has(r.ticket.id) && !isParked(r.ticket, resting)), screen = screenRows.length;
  // the open questions the number counts, by ticket (the Review page lists those that have no card of their own)
  const askedItems = core ? core.items : needs.map(r => ({ticket:r.ticket, question:r.answer?.question || r.id}));
  return {needs, notices, failed, groups, review, changes, asked, logins, stuck, unsure, hiddenResults, questions, results:Math.max(0, resultCount - hiddenResults), screen, screenRows, askedItems, queued, fromCore:!!core,
    // ORCH-1687: a ticket whose helper could not start is a row of Home's Needs you with its own Try again, so it is
    // part of THE number too (the Review badge said 2 above a Needs you list of 5); the Review page and the Tickets
    // Needs you view list it the same way
    count:questions + resultCount + stoppedCount - hiddenResults + screen + failed.length + drafts};
}
// The one needs-you number (questions, results to check and work that stopped): the Review badge shows it (ORCH-1616:
// only there), the Review page's line, the live bar's need-you end on a phone and the wall read the same one.
// ORCH-3737: "All N tickets" counts what the Tickets list it opens shows (workCount in tickets.js), and opens it with
// Top tickets only off and Space tickets shown (ORCH-4223), so the list's "Ticket · N" is the same N.
function allTicketsLink() {
  const n = typeof workCount === 'function' ? workCount() : tickets().length;
  return h('a', {className:'btn ghost sm', href:'#tickets?top=0&spaces=1', 'data-key':'all-tickets'}, 'All ' + n + (n === 1 ? ' ticket →' : ' tickets →'));
}
function needsYouTotal() { return state ? needsToday().count : 0; }
// ORCH-1687: the tickets the number counts beyond their own questions and results (a helper that could not start, work
// that stopped, a helper waiting on its screen), for the Tickets Needs you view; read once per paint (every ticket
// row asks).
let needIds = null;
function needsYouTicketIds() {
  if (!state) return new Set();
  if (needIds) return needIds;
  const n = needsToday();
  needIds = new Set([...n.failed.map(([t]) => t.id), ...n.stuck.map(g => g.row.ticket), ...n.screenRows.map(r => r.ticket.id)].filter(Boolean));
  Promise.resolve().then(() => { needIds = null; });
  return needIds;
}
// Services that should run but do not (one that is off on purpose, like Sync before it is turned on, is not one).
// The Dashboard itself is never listed while it serves this page (a background finish can still show it as off).
function stoppedServices() { return array(state.services).filter(s => s.running === false && !s.idle && (snapshot || s.addon !== 'dashboard')); }
function stoppedServicesRow() {
  const stopped = stoppedServices(), names = stopped.map(s => { const a = addons().find(x => x.name === s.addon); const n = a?.dashboard?.label || s.addon; return n.charAt(0).toUpperCase() + n.slice(1); });
  if (!names.length) return null;
  const list = names.length > 1 ? names.slice(0, -1).join(', ') + ' and ' + names.at(-1) : names[0];
  const fresh = stopped.every(s => s.last_seen === null);  // ORCH-4912: just turned on, never ran: nothing stopped
  const start = snapshot ? null : h('button', {type:'button', className:'btn outline sm', 'data-action':'start', ...(stopped.length === 1 ? {'data-name':stopped[0].addon} : {})}, names.length > 1 ? 'Start them' : 'Start ' + names[0]);
  return blockedRow('background', 'service', h('strong', {}, list + (fresh ? (names.length > 1 ? ' are' : ' is') + ' not started yet.' : names.length > 1 ? ' have stopped.' : ' has stopped.')),
    fresh ? 'Your tickets and everything else work without ' + (names.length > 1 ? 'them.' : 'it.') : (names.length > 1 ? 'Their' : 'Its') + ' work waits. Your tickets and everything else still work.', start);
}
// After an automatic update (Settings > About & updates): the new version and what changed, or a plain note that it
// failed and orch stays on the old version. "Got it" clears it. While an update waits and orch is many changes behind
// (or has waited long), one line says so and why, with the way to update now (ORCH-2660); it goes away by itself.
function autoUpdateNote() {
  const n = state.auto_update_note;
  if (n && n.state === 'behind') {
    const count = Number.isInteger(n.behind) && n.behind > 1 ? n.behind + ' changes' : null;
    const why = clean(n.why || '').replace(/[.\s]+$/, '');
    return h('div', {className:'banner info', 'data-key':'auto-update-note', role:'status'}, h('p', {className:'grow'},
      (count ? 'orch is ' + count + ' behind the newest version.' : 'A newer version of orch has waited for a while.') +
      ' It updates itself at the next quiet moment' + (why ? ' (now: ' + why + ').' : '.')),
      h('a', {className:'btn outline sm', href:'#settings/about', 'data-key':'auto-update-now'}, 'Update now'));
  }
  if (!n || (n.state !== 'updated' && n.state !== 'failed')) return null;
  // "orch 17" is a release ("17", as drawn); a development build ("orch develop 5d59166f") is a test version: never a
  // branch name or commit id on Home (report r-1118-0907)
  const rel = v => (/^orch (\d+)$/.exec(String(v || '')) || [])[1];
  const to = rel(n.to) || 'the newest test version';
  const got = snapshot ? null : h('button', {type:'button', className:'btn ghost sm', 'data-action':'auto-update-note-ok', 'data-key':'auto-update-note-ok'}, 'Got it');
  if (n.state === 'failed') {
    return h('div', {className:'banner attn', 'data-key':'auto-update-note', role:'status'}, h('p', {className:'grow'},
      'orch could not update itself to ' + to + (n.reason ? ': ' + clean(n.reason).replace(/[.\s]+$/, '') : '') + '. ' +
      (rel(n.from) ? 'It is still ' + rel(n.from) : 'It keeps the version it has') + ' and tries again later.'), got);
  }
  const changes = array(n.changes).filter(c => typeof c === 'string' && c.trim()).slice(0, 3);
  return h('section', {className:'banner info', 'data-key':'auto-update-note', role:'status'},
    h('div', {className:'grow'}, h('p', {}, 'orch updated itself to ' + to),
      changes.length ? h('ul', {className:'upd-changes', 'data-key':'auto-update-changes'}, changes.map(c => h('li', {className:'truncate', title:clean(c)}, clean(c)))) : null),
    h('a', {className:'btn ghost sm', href:'#settings/about'}, 'All changes'), got);
}
// After an update whose short self-check failed (ORCH-551): what does not work, and one button to go back to the
// release the update came from. "Not now" clears it.
function updateCheckCard() {
  const c = state.update_check;
  if (!c || !array(c.failed).length) return null;
  // A page server that could not sign in ("x sign-in failed (answer 403)"; the code stays in the stored check for
  // the problem log): on screen its name and what to do, never a code a person cannot use. A restart is not known
  // to fix a refused sign-in, so the card offers Report a problem (report r-1122-0539).
  let signIn = false;
  const whys = array(c.failed).map(f => clean(f.why || f.name).replace(/[.\s]+$/, '').replace(/^(\S+) sign-in failed(?: \(answer [^)]*\))?$/, (m, who) => {
    signIn = true;
    return who.charAt(0).toUpperCase() + who.slice(1) + ' could not sign in';
  })).filter(Boolean);
  const what = (c.release ? 'After the update to version ' + c.release + ', ' : 'After the update, ') + (whys.length > 1 ? 'these do not work: ' + whys.join('; ') + '.' : whys[0] + '.');
  const actions = snapshot ? [] : [
    c.back_to ? h('button', {type:'button', className:'btn outline sm', 'data-action':'update-check-back', 'data-to':String(c.back_to), 'data-key':'update-check-back'}, 'Go back to ' + c.back_to) : null,
    signIn ? h('button', {type:'button', className:'btn outline sm', 'data-action':'update-check-report', 'data-key':'update-check-report'}, 'Report a problem') : null,
    h('button', {type:'button', className:'btn ghost sm', 'data-action':'update-check-ok', 'data-key':'update-check-ok'}, c.back_to ? 'Not now' : 'Got it'),
  ];
  return h('div', {className:'banner attn', 'data-key':'update-check', role:'status'},
    h('p', {className:'grow'}, what + (c.back_to ? ' Go back to release ' + c.back_to + '?' : '')), ...actions);
}
// The first plain sentence of a result waiting to be checked: what the helper wrote changed, else the last finished
// task's own line. '' when there is none.
function resultSentence(t) {
  const task = array(t.checklist).filter(c => c && c.done && !c.wont_do).at(-1);
  const words = typeof outcomeOf === 'function' && outcomeOf(t).changed || (task ? window.DashHelpers.outcome(task) : '');
  return words === 'Completed.' ? '' : plainChanged(String(words).split('\n')[0], 90);
}
// Plain words only (ORCH-407, report r-1118-0544: whole helper summaries with commit ids, file
// and test names, 8+ lines each): the sentences without technical names, in order, up to CHANGED_CHARS; when no
// sentence is plain, the first one, cut short.
const CHANGED_CHARS = 200;
const TECHNICAL = [
  /\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b/,  // a commit id
  /[\w/-]\.(py|js|cjs|mjs|ts|json|jsonl|md|css|html|sh|rs|toml|ya?ml|swift|txt|lock)\b/i,  // a file name
  /\w_\w/, /\b[a-z_]+\.[a-z_]+\.[a-z_]+/, /\b[a-z]+[A-Z]\w*\(/,  // code names
  /(^|\s)--?[a-z][\w-]*/, /[`<>{}]/, /\/\w+\//,  // flags, code marks, paths
];
function plainChanged(text, max = CHANGED_CHARS) {
  const all = String(text || '').replace(/\s+/g, ' ').trim();
  if (!all) return '';
  const sentences = all.split(/(?<=[.!?])\s+/), cut = s => s.length <= max ? s : s.slice(0, s.lastIndexOf(' ', max - 1) > 40 ? s.lastIndexOf(' ', max - 1) : max - 1).replace(/[\s,;:]+$/, '') + '…';
  const plain = sentences.filter(s => !TECHNICAL.some(r => r.test(s)));
  if (!plain.length) return cut(sentences[0]);
  let out = '';
  for (const s of plain) {
    if (out && out.length + 1 + s.length > max) break;
    out = out ? out + ' ' + s : s;
  }
  return cut(out);
}
// What helpers need (ORCH-45, drawn and chosen on ORCH-43): a login, connection or key that runs out within three days
// is a row in Needs you; one that stopped working or cannot be reached is the red banner at the top, naming the tickets
// it stops. The Renew button comes from the renew step (a page function renewButton) when it is there; until then
// Check again runs every check once more (orch logins), and Try again for one that cannot be reached.
const loginWarnings = () => window.DashHelpers.needWarnings(snapshot ? null : state?.logins);
function loginTicketLinks(list) {
  return list.flatMap((t, i) => [i ? ' · ' : null, h('a', {href:href(t.id), 'data-key':'login-ticket-' + t.id}, (typeof t.key === 'string' && t.key && t.key !== t.id && !/^t_[a-z0-9]+$/i.test(t.key) ? t.key + ' ' : '') + clean(t.title || ''))]);
}
async function checkLogins(item, key) {
  if (changeUnavailable() || locks.has(key)) return;
  locks.add(key);
  try {
    const result = await act('logins.check', {});
    if (!result.ok) { window.orch.toast(changeError(result), 'error'); return; }
    const after = window.DashHelpers.needItems(state?.logins).find(i => i.name === item.name);
    window.orch.toast(clean(window.DashHelpers.needName(item)) + ': ' + (after ? window.DashHelpers.needState(after).word.replace(/^✓ /, '') : 'checked'), after?.state === 'works' ? 'ok' : after?.state === 'unchecked' ? undefined : 'error');
  } finally { locks.delete(key); render(); }
}
function loginAction(item, key, quiet = false) {
  if (snapshot) return null;
  const own = typeof renewButton === 'function' ? renewButton(item, {key, quiet}) : null;
  if (own || quiet) return own || null;
  const ask = typeof renewAsk === 'function' ? renewAsk(item, key) : null;
  if (ask) return ask;
  const reach = item.state === 'unreachable';
  const control = button(reach ? 'Try again' : 'Check again', 'outline sm', () => checkLogins(item, key));  // one filled button per view
  control.dataset.key = key + '-check';
  return control;
}
// A tool orch cannot renew itself says the one step the person takes (ORCH-48); with its sign-in command the command
// itself and one Copy button (ORCH-218).
function loginHow(item, key = 'login-how-' + item.name) {
  const how = window.DashHelpers.needHow(item), cmd = window.DashHelpers.needSignIn(item);
  if (cmd && window.UI?.commandCopy) return window.UI.commandCopy(cmd, {lead:how, dataKey:key});
  return how ? h('p', {className:'meta', 'data-key':key}, how + (cmd ? ' ' + cmd : '')) : null;
}
// ORCH-6737: somebody wrote from a phone or browser the owner has not matched to a person: nothing they send is
// accepted until then. Matched in Settings, People.
function waitingPersonRow(dev) {
  const what = dev.kind === 'browser' ? 'browser' : 'phone';
  return h('div', {className:'card-row home-need need-acts', 'data-key':'people-waiting-' + dev.id, 'data-people-waiting':dev.id},
    h('div', {className:'grow'}, h('p', {}, h('strong', {}, 'Somebody waits to be matched: ' + clean(dev.name) + '.')),
      h('p', {className:'meta'}, 'What they send from this ' + what + ' is not accepted until you say whose it is.')),
    h('div', {className:'acts'}, h('a', {className:'btn outline sm', href:'#settings/people', 'data-key':'people-waiting-open-' + dev.id}, 'Match')));
}
function loginSoonRow(item) {
  const key = 'login-soon-' + item.name, n = item.stops.length;
  return h('div', {className:'card-row', 'data-key':key, 'data-login':'soon'},
    h('div', {className:'grow'}, h('p', {}, h('strong', {}, 'The ' + clean(window.DashHelpers.needName(item)) + ' ends on ' + window.DashHelpers.needEnds(item) + '.')),
      n ? h('p', {className:'meta'}, 'After that helpers stop on ' + n + (n === 1 ? ' ticket: ' : ' tickets: '), loginTicketLinks(item.stops)) : null,
      loginHow(item)),
    loginAction(item, key));
}
// W-017 (28 Nov): a sign-in or tool that stopped is one line with one button in Blocked now. A helper tool's own
// sign-in shows only for the tool chosen in Settings (a workspace never hears about a tool it does not run); the line
// never names a terminal: orch renews it where it can (Renew), else Sign in opens the tool's step in Settings. One that
// never worked here says "<tool> is not signed in yet." with its sign-in step (ORCH-3402).
const blockedLogins = stopped => stopped.filter(i => !i.helper || i.chosen);
function loginStoppedRow(item) {
  const key = 'login-stopped-' + item.name, n = item.stops.length;
  const noNew = item.chosen && item.state === 'renew';
  const never = window.DashHelpers.needNever(item);
  // ORCH-3732: a helper tool never signed in says the one sentence of every page (DashHelpers.SIGN_IN_WHY) with Sign in
  const why = never && item.helper ? [n ? 'Helpers stopped on ' + n + (n === 1 ? ' ticket.' : ' tickets.') : '', window.DashHelpers.SIGN_IN_WHY].filter(Boolean).join(' ')
    : n ? 'Helpers stopped on ' + n + (n === 1 ? ' ticket' : ' tickets') + (noNew ? ' and start no new work.' : '.') : noNew ? 'Helpers start no new work.' : '';
  const own = snapshot || typeof renewButton !== 'function' ? null : never && typeof signInAction === 'function' ? signInAction(item, key) : renewButton(item, {key}) || (typeof renewAsk === 'function' ? renewAsk(item, key) : null);
  const action = snapshot ? null : own || (item.state === 'renew' ? h('a', {className:'btn outline sm', href:'#settings/agent', 'data-key':key + '-sign-in'}, 'Sign in') : loginAction(item, key));
  // ORCH-3743 (R7.5): a helper tool's row says "Your helper", the same words as New ticket, Chat and Live
  const tool = item.helper && item.helper === item.name && !item.approve;  // the helper tool's own sign-in
  const line = !tool ? window.DashHelpers.needStoppedLine(item) : item.state === 'unreachable' ? 'Your helper cannot be reached.'
    : never ? 'Your helper is not signed in yet.' : 'Your helper\'s sign-in stopped working.';
  return blockedRow(key, 'login', h('strong', {}, clean(line)), why, action, {'data-login':'stopped', 'data-never':never ? 'yes' : null});
}
// Tickets waiting in line for a helper, and why none starts now (ORCH-266: the computer looked busy and nothing said so).
// One short line, never the list of waiting tickets (ORCH-1100: 112 links filled the screen; owner picked design B).
// No reason (only the short pause between two starts): no banner, it passes within seconds.
function lineWords(line) {
  if (line.limit || /the most (?:it|orch) starts/i.test(clean(line.why))) return 'Helper limit reached.';
  const why = clean(line.why);
  if (/^the usage limit/i.test(why)) return 'Usage limit reached.';
  if (/^the disk is almost full/i.test(why)) return 'Disk almost full.';
  if (/busy/i.test(why)) return 'Computer too busy to start more work.';
  return why.charAt(0).toUpperCase() + why.slice(1).replace(/\.?$/, '.');
}
// ORCH-4920 (owner picked A, 22 Dec): the line stands still (the core's one answer, orch.standstill: tickets wait, a place
// is free, nobody started for 15 minutes). A row in Blocked now takes the banner's place; its button starts the next one.
function lineStandsRow() {
  const up = snapshot ? null : state.start_line?.stands, t = up && ticketOf(up.next);
  if (!up) return null;
  // a plain button: the shared Start choice greys out for a ticket that waits in line, and that is the very case here
  const busy = locks.has('line-stands');
  const start = button(busy ? 'Starting…' : 'Start the next one', 'outline sm', async () => {
    if (changeUnavailable() || locks.has('line-stands')) return;
    locks.add('line-stands');
    render();
    try {
      const say = result => window.orch.toast(result.ok ? 'Starting' : changeError(result), result.ok ? 'ok' : 'error');
      const result = await startDirect({ticket:t.id}, say);  // ORCH-5518: held by another session: it offers Take over
      if (!result.told) say(result);
    } finally { locks.delete('line-stands'); render(); }
  });
  start.dataset.key = 'line-stands-start';
  start.disabled = busy;
  if (busy) start.setAttribute('aria-busy', 'true');
  return blockedRow('line-stands', 'line', h('strong', {}, clean(up.title)), clean(up.text), t ? start : null);  // a ticket this page does not list: the row still says it
}
function lineBanner() {
  const line = snapshot ? null : state.start_line;
  if (!line || line.stands || !line.why || !array(line.waiting).length) return null;
  const known = new Set(tickets().map(t => t.id));
  if (!array(line.waiting).some(id => known.has(id))) return null;
  return h('div', {className:'banner attn', role:'status', 'data-key':'start-line'},
    h('p', {className:'grow'}, h('strong', {}, lineWords(line))),
    line.limit || /the most (?:it|orch) starts/i.test(clean(line.why)) ? h('a', {className:'btn outline sm', href:'#settings/limits', 'data-key':'start-line-limit'}, 'Allow more helpers') : null);
}
// ORCH-5696: the computer's record of which add-ons are on was damaged. Said here, with what went off in this workspace.
function addonRecordBanner() {
  const r = snapshot ? null : state.addon_record;
  if (!r) return null;
  const off = array(r.off).map(n => addonName(n));
  const [head, rest] = r.kind === 'closed' ? ['orch cannot open its record of your add-ons, so they show as off.', 'Close the program that uses the file, then look again.']
    : off.length ? ['The record of your add-ons was damaged.', (off.length === 1 ? 'This one is off now: ' : 'These are off now: ') + off.join(', ') + '.']
    : ['The record of your add-ons is damaged.', 'All add-ons of this workspace are still on. Turning one on again repairs it.'];
  return h('div', {className:'banner attn', role:'status', 'data-key':'addon-record'},
    h('p', {className:'grow'}, h('strong', {}, head), ' ' + rest),
    h('a', {className:'btn outline sm', href:'#settings/addons', 'data-key':'addon-record-open'}, off.length ? 'Turn on again' : 'Open add-ons'));
}
// Home A (ORCH-3902, owner picked A on ORCH-3699, 11 Dec; replaces O-01 D's one Review line): a calm page. The heading
// says the day and how many things need the person; Blocked now stays first while anything stops work; then Needs you
// (the core's one list, at most three rows: a plain question answers in one click with 5 s Undo, anything that costs
// money, cannot be undone or has more than three choices or long ones opens first; a result to check closes in one click or takes a
// comment on Review), Working now (one row per helper at work, its step; it changes only when a step is done) and one
// row for the tickets done today.
const NEEDS_SHOWN = 3;
function reviewCardOf(id) { return array(state?.review?.cards).find(c => c && c.id === id) || null; }
const needAddress = id => '#review?card=' + encodeURIComponent(id);
// the row of a Needs you item: its round icon, its words and where it comes from, and its buttons at the end
const fullName = t => [typeof t.key === 'string' && !/^t_/.test(t.key) ? t.key : '', clean(t.title)].filter(Boolean).join(' ');
// The second line names the ticket; a result row, whose title is the ticket, says there what waits (fact).
function needItemRow(id, tone, icon, title, t, side, fact) {
  return h('div', {className:'short-row short-wrap home-need-row', 'data-key':'need-' + id, 'data-ticket-row':t.id, 'data-need-row':id, 'data-counts':'1'},
    h('span', {className:'short-ic', 'data-tone':tone, 'aria-hidden':'true'}, iconEl(icon)),
    // a long question or ticket name is cut (two lines, one line) and says itself whole on hover
    h('span', {className:'grow'}, h('span', {className:'short-title', title}, title),
      h('span', {className:'short-fact', title:fact ? fullName(t) + ' · ' + fact : fullName(t)}, window.DashHelpers.keyTag(t, h), fact || clean(t.title), t.pinned === true && typeof pinnedIcon === 'function' ? [' ', pinnedIcon()] : null)),
    h('span', {className:'short-side'}, side));
}
// A question: the plain ones (the core's one_tap: no money, nothing that cannot be undone, nothing sent out) with up to
// three short choices answer here (ORCH-4890), in the master question card's compact row (the ticket page's own send, op
// answer); the others open on Review with what will happen (R2.4, R7.3). Short: together they fit beside the question.
const HERE_CHOICES = 3, HERE_LETTERS = 60;
const answersHere = options => options.length >= 1 && options.length <= HERE_CHOICES && options.reduce((n, o) => n + clean(o).length, 0) <= HERE_LETTERS;
// "Online booking page · Printshop was asked, no answer yet" (ORCH-6913): a sub-ticket put its question to another workspace
// (asked_of), which this person does not answer; it stands on their own decision's row instead. '' when none is open.
function askedThere(t) {
  const names = [...new Set(tickets().filter(x => x.parent === t.id && !['done', 'dropped'].includes(x.status))
    .flatMap(x => questions(x)).filter(q => q.asked_of?.name).map(q => clean(q.asked_of.name)))];
  return names.length ? clean(t.title) + ' · ' + names.join(' and ') + (names.length === 1 ? ' was' : ' were') + ' asked, no answer yet' : '';
}
function needQuestionRow(item, fill) {
  const t = ticketOf(item.ticket), q = array(t?.questions).find(x => x.id === item.question);
  if (!t || !q) return null;
  const id = 'core:q:' + t.id + ':' + q.id, card = reviewCardOf(id), options = array(q.options);
  // ORCH-6913: another workspace asks this one in a group: who and about what, and Answer opens that group's page
  if (q.kind === 'relay:question' && q.request) {
    const open = !snapshot && array(state.groups?.joined).some(g => g?.id === q.request.group && g.asks);
    return needItemRow(id, 'attn', 'comment', shortQuestion(clean(q.request.said)), t,
      h('a', {className:'btn outline sm', href:open ? '#chat/' + q.request.group : href(t.id), 'data-key':'need-open-' + id}, 'Answer'),
      clean(q.request.who) + ' asks · ' + clean(t.title).replace(/^Your view: (.+?)(?: · [^·]*)?$/, '$1'));
  }
  const here = !snapshot && card?.one_tap === true && answersHere(options);
  const side = here ? h('div', {'data-question':q.id, 'data-ticket':t.id, 'data-compact':'1', 'data-fill':fill ? '1' : null, 'data-key':'need-answer-' + id})
    : snapshot ? h('a', {className:'btn outline sm', href:href(t.id), 'data-key':'need-open-' + id}, 'Open')
    : h('a', {className:'btn outline sm', href:needAddress(id), 'data-key':'need-open-' + id}, 'Open to decide');
  return needItemRow(id, 'attn', 'comment', shortQuestion(clean(q.text)), t, side, askedThere(t));
}
// A result to check: the card's own OK word (Close it) answers it through the Review page's path (review.answer, after the
// same 5 s Undo); Comment opens its card on Review with the comment box open. A card that cannot be closed yet (a question still open) opens there.
// So does one the card itself would keep working on (ORCH-5634: its suggest is 'no', a step left, a part without proof,
// no picture of the result), or whose pull request is not merged yet (ORCH-5893, 'wait'): the row says what is left and never offers a one-tap Close it.
function needResultRow(item, fill) {
  const t = ticketOf(item.ticket);
  if (!t) return null;
  // the card's short need ("A part you asked for may be missing") when it has one; its long ask names Review's buttons
  const id = 'core:review:' + t.id, card = reviewCardOf(id), need = clean(card?.card?.need || '').replace(/\.$/, '');
  const open = ['no', 'wait'].includes(card?.card?.suggest), left = open ? clean(card.card.left?.title || '').replace(/\.$/, '') : '';
  // ORCH-4802: the ticket is the row's title (the only thing that differs between results); what waits is the second line
  const said = need || left ? '' : resultSentence(t);
  const here = !snapshot && card && !card.card?.blocked && !open && typeof card.digest === 'string';
  const side = here ? [h('div', {'data-result':id, 'data-fill':fill ? '1' : null, 'data-key':'need-close-' + id}),
    h('a', {className:'btn outline sm', href:needAddress(id) + '&comment=1', 'data-key':'need-comment-' + id}, 'Comment')]
    : h('a', {className:'btn outline sm', href:snapshot ? href(t.id) : needAddress(id), 'data-key':'need-open-' + id}, snapshot ? 'Open' : 'Open to decide');
  return needItemRow(id, open ? 'attn' : 'ok', 'check', clean(t.title), t, side, need || left || 'Result ready' + (said ? ': ' + said : ''));
}
// ORCH-4412: one row per Space that waits ("World Trip 2027 · 3 waiting"), so a Space not opened for days is never
// forgotten; it opens that Space's Review.
function spaceWaitRow({space:sp, n}) {
  return h('div', {className:'card-row', 'data-key':'needs-space-' + sp.id, 'data-counts':String(n)},
    h('div', {className:'grow'}, h('h3', {}, sp.icon ? h('span', {'aria-hidden':'true'}, sp.icon + ' ') : null, clean(sp.name)), h('p', {className:'meta'}, n + ' waiting in this Space')),
    h('a', {className:'btn outline sm', href:'#space/' + sp.id + '/review', 'data-key':'needs-space-open-' + sp.id}, 'Open'));
}
function needsCard(items, waiting, filled, spaces = [], asks = []) {
  const rows = [];
  // ORCH-4802: an open question holds up work, so it stands before the finished results (each kept in the core's order)
  for (const i of [...items].sort((a, b) => !!b.question - !!a.question)) {
    if (rows.length >= NEEDS_SHOWN) break;
    const fill = filled && !rows.length;
    // a result the Reviewer left for the person (stopped: reviewer:unsure) is its Check card on Review: a result row too
    const result = !i.question && !i.start && (!i.stopped || i.stopped === 'reviewer:unsure');
    const row = i.question ? needQuestionRow(i, fill) : result ? needResultRow(i, fill) : null;
    if (row) rows.push(row);
  }
  const rest = Math.max(0, waiting - rows.length);
  const all = rest ? h('div', {className:'card-row', 'data-key':'needs-all', 'data-counts':String(rest)},
    h('span', {className:'meta grow'}, rows.length ? '' : waiting + (waiting === 1 ? ' thing waits' : ' things wait') + ' in Review'),
    h('a', {className:'btn ghost sm', href:'#review', 'data-key':'review-all'}, 'All ' + waiting + ' in Review →')) : null;
  const inSpaces = spaces.map(spaceWaitRow), total = waiting + asks.length + spaces.reduce((k, x) => k + x.n, 0);
  return h('section', {className:'card home-card', 'data-key':'needs-card'},
    h('header', {className:'card-h'}, h('h2', {}, 'Needs you'), h('span', {className:'grow'}), h('span', {className:'meta', 'data-key':'needs-count'}, String(total))),
    asks.length || rows.length || all || inSpaces.length ? [asks, rows, all, inSpaces] : h('div', {className:'card-row muted', 'data-key':'needs-none', 'data-counts':'0'}, 'Nothing needs you now.'));
}
// Working now: the helpers at work, each "Step x of y · the task". No minutes or live lines (those move every few
// seconds and stay in Live); Watch opens the helper in the Live layer without leaving Home.
function liveAddon() { return (typeof menuPages === 'function' ? menuPages() : typeof addons === 'function' ? addons() : []).find(a => a?.page?.live_session === true) || null; }
function workingLine(r) {
  const t = r.ticket, step = r.step, task = step ? array(t.checklist).filter(Boolean)[step.n - 1] : null;
  const words = step ? 'Step ' + step.n + ' of ' + step.of + (task?.text ? ' · ' + clean(task.text) : '') : r.word || 'Working';
  return words.length > 90 ? words.slice(0, 89) + '…' : words;
}
function workingCard(rows) {
  const live = liveAddon();
  const watch = t => {
    if (snapshot) return null;
    const b = h('button', {type:'button', className:'btn ghost sm', 'data-key':'watch-' + t.id}, iconEl('target'), 'Watch');
    b.onclick = () => { if (typeof window.LiveLayer?.open === 'function') window.LiveLayer.open(t.id, true); else location.hash = href(t.id); };
    return b;
  };
  return h('section', {className:'card home-card', 'data-key':'working-card'},
    h('header', {className:'card-h'}, h('h2', {}, 'Working now'), h('span', {className:'grow'}),
      live && !snapshot ? h('a', {className:'btn ghost sm', href:'#addon/' + encodeURIComponent(live.name), 'data-key':'working-all'}, 'All in Live →') : null),
    rows.map(r => h('div', {className:'short-row short-wrap', 'data-key':'working-' + r.ticket.id},
      h('span', {className:'short-ic', 'data-tone':'info', 'aria-hidden':'true'}, iconEl('play')),
      h('span', {className:'grow'}, h('a', {className:'short-title', href:href(r.ticket.id), title:fullName(r.ticket)}, clean(r.ticket.title)),
        h('span', {className:'short-fact', 'data-key':'working-step-' + r.ticket.id, title:workingLine(r)}, window.DashHelpers.keyTag(r.ticket, h), workingLine(r))),
      h('span', {className:'short-side'}, watch(r.ticket)))));
}
// One row instead of the Finished card: how many tickets were done today and the last one, to the done list.
const finishedAt = t => parse(window.DashHelpers.doneAt(t));
function doneTodayRow(all) {
  const done = all.filter(t => t.status === 'done' && finishedAt(t)).sort((a, b) => finishedAt(b) - finishedAt(a));
  if (!done.length) return null;
  const n = done.filter(t => finishedAt(t).toDateString() === now().toDateString()).length, last = done[0];
  const words = n ? n + (n === 1 ? ' ticket done today' : ' tickets done today') : 'No ticket done today yet';
  return h('a', {className:'card home-card short-row home-done', href:n ? '#tickets?view=done-today' : '#tickets?view=done-week', 'data-key':'done-today'},
    h('span', {className:'short-ic', 'data-tone':'ok', 'aria-hidden':'true'}, iconEl('check')),
    h('span', {className:'grow'}, h('span', {className:'short-title'}, words),
      h('span', {className:'short-fact', 'data-key':'done-last', title:fullName(last)}, 'Last: ' + clean(last.title) + ', ' + time(finishedAt(last)))),
    h('span', {className:'short-side'}, iconEl('chevron-right')));
}
function greeting() {
  // the name the person picked ("You: ..."), never the computer's login
  const hour = now().getHours(), who = clean(String(state.people?.me || '')).trim();
  return (hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening') + (who && who !== state.login && who.length <= 40 ? ', ' + who : '');
}
// ORCH-4898 (owner picked A, 22 Dec): the first day. Until the first ticket exists Home leads with "Start here": three
// steps, each with the button that exists today; the next open one is filled. No setting; it goes with the first ticket.
// The helper step reads the last sign-in check: the chosen tool's own login, or a helper that needs none.
function helperStep() {
  const H = window.DashHelpers, out = H.helperSignedOut(state.logins), title = 'Sign in your helper';
  const bad = state.settings?.file_problem;  // ORCH-5110: the list of helpers is empty then, but one may be set up
  if (bad) return {title:'orch cannot read its settings file', text:clean(bad.text) + ' ' + clean(bad.fix)};
  if (out) {
    const never = H.needNever(out);
    return {title, text:never ? H.SIGN_IN_WHY : H.helperStartReason(state.logins), item:out,
      action:look => typeof signInAction === 'function' ? signInAction(out, 'login-stopped-' + out.name, look) : null};
  }
  const agents = state.settings?.agents;
  if (Array.isArray(agents) && !agents.some(a => a && a.found !== false && a.status !== 'not found')) {
    return {title:'Set up a helper', text:'No helper is set up yet.', action:look => h('a', {className:'btn ' + look + ' sm', href:'#settings/helper', 'data-key':'start-here-helper'}, 'Set up a helper')};
  }
  const checking = !state.logins || H.needItems(state.logins).some(i => i.helper && i.chosen && i.state === 'unchecked');
  return checking ? {title, text:'orch is checking the sign-in.'} : {title:'Your helper is ready', text:'It can start work.', done:true};
}
function startHereCard(helper, fill) {
  const steps = [{title:'orch is set up in ' + clean(state.settings?.ws_name || state.workspace || 'this workspace'), text:'Tickets and the dashboard work.', done:true}, helper,
    {title:'Write your first ticket', text:'One sentence is enough.', action:look => h('button', {type:'button', className:'btn ' + look + ' sm', 'data-action':'new'}, 'New ticket')}];
  const next = steps.find(s => !s.done && s.action);
  return h('section', {className:'card home-card', 'data-key':'start-here'},
    h('header', {className:'card-h'}, h('h2', {}, 'Start here'), h('span', {className:'grow'}), h('span', {className:'meta', 'data-key':'start-here-count'}, steps.filter(s => s.done).length + ' of 3 done')),
    steps.map((s, i) => h('div', {className:'short-row short-wrap', 'data-key':'start-here-' + (i + 1), 'data-done':s.done ? 'yes' : null},
      h('span', {className:'short-ic', 'data-tone':s.done ? 'ok' : null, 'aria-hidden':'true'}, s.done ? iconEl('check') : String(i + 1)),
      h('span', {className:'grow'}, h('span', {className:'short-title'}, s.title), h('span', {className:'short-fact', title:s.text}, s.text)),
      h('span', {className:'short-side'}, s.done ? h('span', {className:'meta'}, 'Done') : s.action ? s.action(fill && s === next ? 'primary' : 'outline') : null))));
}
// The work that stopped short, one row per ticket. ORCH-5822: at 10,000 tickets it was 108 rows (ORCH-5709), and drawing
// them all took Home from 0.47 s to 0.70 s. The first WORK_FIRST are drawn, the next ones as the end of the card nears
// the view (the Tickets list's "Loading more…" mark, pages/tickets.js); the mark carries the count of what it hides.
const WORK_FIRST = 20;
function workRows(failed, stopped) {
  const rows = [...failed.map(([t, sf]) => () => startFailedRow(t, sf)), ...stopped.map(g => () => stoppedRow(g.row))];
  // the mark draws more only once seen: without an observer every row shows. moreMark and capOf (pages/tickets.js) are
  // always there when Home draws: asking for them by typeof here would cost the page one more file (server.py, bundles)
  const paged = rows.length > WORK_FIRST && typeof IntersectionObserver === 'function';
  const cap = paged ? capOf('home-work', WORK_FIRST) : rows.length, hidden = Math.max(0, rows.length - cap);
  const more = hidden ? moreMark('home-work', hidden, null, WORK_FIRST) : null;
  more?.setAttribute('data-counts', String(hidden));
  return {rows:rows.slice(0, cap).map(row => row()), more, hidden};
}
// The tickets that have a row of their own in a card (needItemRow).
function rowTickets(card) {
  const out = [], walk = el => { if (!el) return; const id = el.dataset?.ticketRow || el.attrs?.['data-ticket-row']; if (id) out.push(id); for (const c of el.children || []) walk(c); };
  walk(card);
  return out;
}
function home() {
  const {notices, failed, groups, changes, logins, stuck, askedItems, queued, count:mainCount} = needsToday(), all = tickets();
  // ORCH-4412: Home says everything that waits, the Spaces' questions too (one row per Space); the Review badge only the main part
  const spaces = snapshot ? [] : spacesWaiting(), asks = groups.filter(g => isAskRow(g.row)), needCount = mainCount + asks.length + spaces.reduce((k, x) => k + x.n, 0);
  // a ticket waiting for review is the person's result, never an idle helper (ORCH-407)
  const helpers = window.DashHelpers.helperRows(all, state.runs, state.counts).filter(r => !(r.ticket.status === 'review' && ['idle', 'stuck'].includes(r.state)));
  const stopped = stuck.filter(g => g.row.kind !== 'reviewer:unsure');
  // an add-on's own row that says something is broken and offers the fix (a service work depends on, W-054 A)
  const broken = groups.filter(g => !isHelperRow(g.row) && g.row.tone === 'bad' && needActs(g.row).length);
  // the first day: the helper's sign-in is a step of Start here, never a second time a row of Blocked now
  // a dropped ticket was a first ticket too: the card never comes back
  const firstDay = !all.length && !array(state.tickets).length && !snapshot, helper = firstDay ? helperStep() : null;
  const signIns = blockedLogins(logins.stopped).filter(i => i.name !== helper?.item?.name);
  const holdsFilled = el => !!el && (/\bprimary\b/.test(String(el.className || el.attrs?.className || '')) || [...(el.children || [])].some(holdsFilled));
  const mark = (el, kind) => { el.setAttribute?.('data-blocked', kind); el.setAttribute?.('data-counts', '0'); return el; };
  const work = workRows(failed, stopped);
  const blocked = [...signIns.map(loginStoppedRow), ...(typeof serverSignins === 'function' ? serverSignins().map(serverSigninRow) : []), stoppedServicesRow(), lineStandsRow(), ...broken.map(g => mark(needActionsRow(g.row, 'need-' + g.row.id), 'addon')),
    ...work.rows].filter(Boolean);
  // THE number (the Review badge) minus the blocked rows that are part of it: what Needs you holds
  const waiting = Math.max(0, mainCount - stopped.length - failed.length);
  // what is neither blocked nor a card of Review, quiet at the foot: a login that runs out soon, an add-on's own
  // row, changes to put live, the notes, the merge queue and what is parked
  // a background add-on that does not run is the row of Blocked now (stoppedServicesRow), never a second one here (ORCH-5407)
  const other = groups.filter(g => !broken.includes(g) && g.row.kind !== 'addon:not-running' && !isAskRow(g.row) && !isHelperRow(g.row) && !isFactoryDraftRow(g.row) && (needActs(g.row).length || !g.row.ticket || !g.row.answer?.question));
  const parked = parkedList();
  const own = notices.filter(r => r.own_line === true), notes = notices.filter(r => r.own_line !== true);
  const also = [...array(state.people_waiting).map(waitingPersonRow), ...own.map(ownLineRow), ...logins.soon.map(loginSoonRow), ...other.map(g => noteRow(g.row)), ...changes.map(changeRow),
    ...(notes.length ? [notesLine(notes), ...(notesOpen ? notes.map(noteRow) : [])] : []), queueLine(queued),
    ...(parked.length ? [parkedLine(parked), ...(parkedOpen ? parked.map(parkedRow) : [])] : [])].filter(Boolean);
  const banner = [addonRecordBanner(), typeof brokenFilesBanner === 'function' ? brokenFilesBanner() : null, lineBanner(), typeof reviewPausedLine === 'function' ? reviewPausedLine() : null, typeof browseAskBanner === 'function' ? browseAskBanner() : null, updateCheckCard(), autoUpdateNote()];
  const day = now().toLocaleDateString('en-GB', {weekday:'long', day:'numeric', month:'long'});
  // ORCH-3401: ONE Blocked number (the core's counts.blocked): the card's number, Insights and `orch counts` say the
  // same. The card lists what stops work as rows, and the blocked tickets that have no row of their own as one line.
  const {count:coreCount, tickets:stuckOnly} = blockedNow(all, [...failed.map(([t]) => t.id), ...stopped.map(g => g.row.ticket)], blocked.length + work.hidden);
  // the sign-in that is a step of Start here is not counted a second time over the rows of Blocked now
  const inSteps = helper?.item && array(state.counts?.blocked?.items).some(i => i && i.kind === 'login' && i.name === helper.item.name) ? 1 : 0;
  const blockedCount = Math.max(0, coreCount - inSteps);
  const said = [day, needCount ? needCount + (needCount === 1 ? ' thing needs you' : ' things need you') : '',
    blockedCount ? blockedCount + ' blocked' : ''].filter(Boolean).join(' · ');  // ORCH-4920: the card's own number
  // ORCH-3904: the phone keeps the top bar with New ticket, so Home has no second one (it had, ORCH-1698)
  // ORCH-1699: a workspace with no ticket yet never links to "All 0 tickets"; its empty page names the first step
  const head = heading(all.length || firstDay ? greeting() : blocked.length || also.length ? 'Things to look at' : 'Nothing needs you', all.length ? said : day, {
    actions:all.length ? allTicketsLink() : null});
  const stuckLine = stuckOnly ? h('div', {className:'card-row muted', 'data-key':'blocked-tickets', 'data-blocked':'tickets', 'data-counts':'0'},
    h('span', {className:'grow'}, stuckOnly + (stuckOnly === 1 ? ' ticket is' : ' tickets are') + ' blocked.'),
    h('a', {className:'btn ghost sm', href:'#tickets?view=stuck', 'data-key':'blocked-show'}, 'Show')) : null;
  const blockedCard = blocked.length || stuckLine ? h('section', {className:'card home-card', 'data-key':'blocked', id:'needs-you'},
    h('header', {className:'card-h'}, h('h2', {}, 'Blocked now'), h('span', {className:'grow'}), h('span', {className:'meta', 'data-key':'blocked-count'}, String(blockedCount))), blocked, work.more, stuckLine) : null;
  const alsoCard = also.length ? h('section', {className:'card home-card', 'data-key':'needs-notes-card'}, also) : null;
  if (firstDay) return fragment(head, banner, startHereCard(helper, !blocked.some(holdsFilled)), blockedCard, alsoCard);
  if (!all.length) {  // a read-only copy, or every ticket was dropped
    // W-017 (28 Nov): day one is the first step and nothing else: one sentence, one filled New ticket
    const step = typeof newButton === 'function' ? newButton() : null, first = 'Write your first ticket';
    const text = 'Say in one sentence what needs doing. A helper works on it and asks you only for real decisions.';
    return fragment(head, banner, blockedCard, window.UI?.pageEmpty ? window.UI.pageEmpty({title:first, text, step, dataKey:'empty'})
      : h('section', {className:'card page-empty', 'data-key':'empty'}, h('h2', {}, first), h('p', {}, text), step), alsoCard);
  }
  // a read-only copy has no run data: no Working now card
  const working = helpers.filter(r => ['working', 'starting'].includes(window.DashHelpers.helperShown(r).state) && !r.finished);
  // one filled button on the page: a blocked row's own filled one (Renew a sign-in) is the main thing while it shows
  const needs = snapshot && !waiting && !asks.length ? null : needsCard(askedItems, waiting, !snapshot && !blocked.some(holdsFilled), spaces,
    asks.map(g => noteRow(g.row)));
  // ORCH-6227 (owner picked D4): what is new on the pinned tickets, after Needs you. No ticket is said twice: what has a
  // row above is left out here, and a pinned ticket is left out of Working now.
  const above = new Set([...failed.map(([t]) => t.id), ...stopped.map(g => g.row.ticket), ...rowTickets(needs)]);
  const pinned = !snapshot && typeof pinnedHome === 'function' ? pinnedHome(above) : null, atWork = pinned ? working.filter(r => r.ticket.pinned !== true || above.has(r.ticket.id)) : working;
  return fragment(head, banner, blockedCard, needs, pinned,
    atWork.length ? workingCard(atWork) : null,
    typeof homeAddonCards === 'function' ? homeAddonCards() : null,   // ORCH-4320: add-on cards ([[home_card]])
    doneTodayRow(all),
    typeof managerReport === 'function' ? managerReport() : null,  // ORCH-4697
    alsoCard);
}
// ORCH-3401: {count, tickets}: the one Blocked count (the core's counts.blocked) and how many of it are blocked tickets
// with no row of their own on Home. An older core or a read-only copy: Home's own rows (rowCount) plus the blocked
// tickets that are not one of them (rowTickets: the tickets a row stands for), so the card and the number still agree.
function blockedNow(all, rowTickets, rowCount) {
  const core = state.counts?.blocked;
  if (core && Number.isInteger(core.count) && Array.isArray(core.items)) {
    // the standing line comes and goes between two counts (its time is read fresh), so its row counts as it is drawn
    const line = Number(!!lineStandsRow()) - core.items.filter(i => i && i.kind === 'line').length;
    return {count:core.count + line, tickets:core.items.filter(i => i && i.kind === 'ticket').length};
  }
  const rows = new Set(rowTickets);
  const stuck = all.filter(t => isStuck(t) && !rows.has(t.id)).length;
  return {count:rowCount + stuck, tickets:stuck};
}
// Three different states, three sets of words: nothing arrived (offline), the server answered with a failure
// (error), the answer is only late (slow: no failure, nothing is held back).
const HELD_WORDS = /^(Start|Start helper|Try again|Check again)$/;
function connectionNotice(connectionEl, hadState, kind = 'offline') {
  if (kind === 'slow') {  // ORCH-3772: late is no failure: the calm word in the top bar, the page stays where it is
    slowNote('state', {word:'Workspace is slow', title:'orch is taking longer than usual to answer. Nothing is lost.'});
    return;
  }
  const saved = hadState ? 'Showing the last saved view. You can’t change anything until ' : '';
  const words = kind === 'slow' ? ['Still loading', 'orch is taking longer than usual to answer. Nothing is lost.']
    : kind === 'error' ? ['orch had a problem', hadState ? saved + 'it works again.' : 'orch answered with an error. Your data has not been changed.']
    : ['Can’t reach the workspace', hadState ? saved + 'you’re back online.' : 'Reconnect to load your workspace. Your data has not been changed.'];
  connectionEl.dataset.kind = kind;
  // No null child: replaceChildren writes null as the text "null" (seen in the corner of Still loading at phone width)
  connectionEl.replaceChildren(...[h('div', {className:'grow'}, h('h3', {}, words[0]), h('p', {}, words[1])),
    kind === 'slow' ? null : button('Try again', 'outline sm', () => refresh())].filter(Boolean));
  connectionEl.hidden = false;
  holdChanges();
  if (typeof paintUpdated === 'function') paintUpdated();
}
// ORCH-3772 (owner 10 Dec): a slow answer (the workspace, an add-on page) is one small calm word in the top bar, never a
// banner over the page that pushes it down. Each note belongs to the state ('state') or to one page address ('page:#…');
// the top bar shows the workspace's first, else the shown page's. A note with again is a button that tries again.
const slowNotes = new Map();
function slowNote(key, note) {
  if (note) slowNotes.set(key, note); else slowNotes.delete(key);
  paintSlowNote();
}
// Two places, one note: the top bar (computer), a small pill in the corner over the page (phone: no top bar there).
function paintSlowNote() {
  const hash = typeof location === 'object' ? location.hash || '#home' : '';
  const note = slowNotes.get('state') || slowNotes.get('page:' + hash) || slowNotes.get('late') || null;
  for (const id of ['slow-note', 'slow-note-phone']) paintSlowBox(document.getElementById(id), note);
}
// ORCH-6428: what this copy still misses (state.late). A part that takes too long shows what it said last; after a
// restart or a quiet time the page shows the copy of before at once. The note says so until the new copy is here.
function lateNote(late) {
  const list = array(late), whole = list.find(p => p.part === 'all'), at = v => window.UI?.stamp ? window.UI.stamp(new Date(v)) : new Date(v).toTimeString().slice(0, 5);
  if (whole) return {word:'Loading new changes', title:'The page is from ' + at(whole.since) + '. What changed since shows here by itself.'};
  if (!list.length) return null;
  const names = [...new Set(list.map(p => clean(p.words)))], since = list.map(p => p.since).filter(Boolean).sort()[0];
  return {word:'Still loading: ' + names[0] + (names.length > 1 ? ' and ' + (names.length - 1) + ' more' : ''),
    title:(names.length > 1 ? names.join(', ') + '. ' : '') + (since ? 'What you see there is from ' + at(since) + '. ' : '') + 'The rest of the page is up to date.'};
}
globalThis.window?.addEventListener?.('orch:state', e => slowNote('late', snapshot ? null : lateNote(e.detail?.late)));
function paintSlowBox(box, note) {
  if (!box) return;
  const sig = note ? note.word + '|' + note.title + '|' + !!note.again : '';
  if (box.dataset.sig === sig) return;  // the same note: no redraw, nothing moves
  box.dataset.sig = sig;
  box.hidden = !note;
  if (!note) { box.replaceChildren(); return; }
  const inner = [h('span', {className:'dot dot-warn', 'aria-hidden':'true'}), h('span', {}, note.word)];
  const item = note.again ? h('button', {type:'button', className:'btn ghost sm', title:note.title + ' Click to try again.', 'data-key':'slow-again'}, ...inner)
    : h('span', {className:'topbar-slow-word', title:note.title}, ...inner);
  if (note.again) item.addEventListener('click', () => note.again());
  box.replaceChildren(item, h('span', {className:'sr-only'}, ' ' + note.title));
}
// While the workspace is unreachable or failing, the buttons that start or change something stay off; they come
// back with the connection. A page drawn again meanwhile is held again (see the observer in app.js).
function holdChanges() {
  const banner = document.getElementById('connection'), main = document.getElementById('content');
  if (!main?.querySelectorAll) return;
  const hold = banner?.hidden === false && banner.dataset?.kind !== 'slow';
  for (const b of main.querySelectorAll('button')) {
    if (hold && (b.matches('.btn.primary, [data-action="start"]') || HELD_WORDS.test((b.textContent || '').trim())) && !b.disabled) {
      b.disabled = true; b.dataset.held = '1'; b.title = 'Not available while the workspace is offline.';
    } else if (!hold && b.dataset.held) { b.disabled = false; delete b.dataset.held; b.removeAttribute('title'); }
  }
}
// Chat (former General) lives in pages/chat.js.