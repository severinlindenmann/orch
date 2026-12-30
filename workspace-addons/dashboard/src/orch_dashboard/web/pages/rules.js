'use strict';
// Rules (#rules, ORCH-4334; draft B "one timeline" that Severin picked on ORCH-4109): every change to what helpers may
// do here, newest first, with who made it. Menu word and page title: RULES_PAGE_NAME (pages/rules-name.js).
// Data: /api/rules = `orch config changes --json --did` (workspace/src/orch/rulelog.py): {started, week_start, changes,
// areas}. Read once with what the rules did; By, Area and the switch only filter here, in the browser. A read
// holds the newest 200 changes and the newest 200 rows of what the rules did, each counted for itself; "Load earlier"
// reads the next ones with ?before=, and the re-read every 20 seconds keeps them (rlJoin). The page shows and links:
// each rule is still changed on its own page.
// Kit looks (widgets.css, gallery "Rule changes timeline"): .rlog-filters, .rlog, .rlog-day, .rlog-item, .rlog-more,
// .rlog-nohist-row.
const RL_PAGE = 200;
const RL_ICON = {ask:'comment', review:'shield', protected:'box', contacts:'phone', skills:'list', spending:'chart', computer:'monitor', web:'globe'};
const RL_MONTH = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const RL_DAY = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const rlUi = {data:null, at:0, loading:false, failed:false, more:{change:false, did:false}, moreLoading:false, who:'all', area:'all', did:false, open:new Set()};
const rlArr = v => Array.isArray(v) ? v : [];
const rlKey = c => [c.at, c.area, c.what, c.by].join('|');
const rlKind = c => c.kind === 'did' ? 'did' : 'change';
const rlOf = (rows, kind) => rows.filter(c => rlKind(c) === kind);
const rlLast = rows => rows.length ? String(rows[rows.length - 1].at) : '';

// ---- two reads into one list. Each kind stays without a hole: `older` rows join only where they meet `newer` ones.
// more[kind]: the core still has older rows of that kind.
function rlJoin(newer, older) {
  const changes = [], more = {};
  for (const kind of ['change', 'did']) {
    const top = rlOf(newer.changes, kind), low = rlOf(older.changes, kind), have = new Set(top.map(rlKey));
    const end = rlLast(top), meets = low.length > 0 && String(low[0].at) >= end;
    const add = newer.more[kind] && meets ? low.filter(c => String(c.at) <= end && !have.has(rlKey(c))) : [];
    changes.push(...top, ...add);
    more[kind] = newer.more[kind] && (!meets || older.more[kind]);
  }
  changes.sort((a, b) => String(a.at) < String(b.at) ? 1 : String(a.at) > String(b.at) ? -1 : 0);
  return {changes, more};
}
const rlFull = rows => ({change:rlOf(rows, 'change').length >= RL_PAGE, did:rlOf(rows, 'did').length >= RL_PAGE});
// the kinds the filters show that have older rows; what the rules did counts only while it is shown
const rlEarlier = () => ['change', 'did'].filter(k => rlUi.more[k] && (k === 'change' || (rlUi.did && rlUi.who === 'all')));

// ---- reading
async function rulesLoad(force = false) {
  if (snapshot || rlUi.loading) return;
  if (!force && (rlUi.data || rlUi.failed)) return;
  rlUi.loading = true;
  // the first look shows the answer the dashboard kept from the last one, then the fresh one (ORCH-5904)
  const first = !rlUi.data && !rlUi.failed;
  try {
    const res = await fetch('/api/rules' + (first ? '?kept=1' : ''), {cache:'no-store'});
    if (!res.ok) throw new Error(String(res.status));
    const d = await res.json();
    if (!Array.isArray(d?.changes) || !Array.isArray(d?.areas)) throw new Error('shape');
    const all = rlJoin({changes:d.changes, more:rlFull(d.changes)}, {changes:rlArr(rlUi.data?.changes), more:rlUi.more});
    rlUi.data = {...d, changes:all.changes}; rlUi.more = all.more; rlUi.failed = false;
  } catch (_) { rlUi.failed = true; if (rlUi.data?.kept) rlUi.data = null; }  // a kept answer never stands as today's
  finally { rlUi.loading = false; rlUi.at = Date.now(); }  // a failed read waits as long as a good one
  if (route().kind === 'rules') render();
  if (rlUi.data?.kept) await rulesLoad(true);
}
async function rulesMore() {
  const kinds = rlEarlier();
  if (!kinds.length || rlUi.moreLoading) return;
  // the newest of the ends, so no shown kind skips a row
  const before = kinds.map(k => rlLast(rlOf(rlArr(rlUi.data?.changes), k))).sort().pop();
  rlUi.moreLoading = true; render();
  try {
    const res = await fetch('/api/rules?before=' + encodeURIComponent(before), {cache:'no-store'});
    if (!res.ok) throw new Error(String(res.status));
    const got = rlArr((await res.json()).changes), rows = rlArr(rlUi.data?.changes);  // rows: a re-read may have come in between
    const all = rlJoin({changes:rows, more:rlUi.more}, {changes:got, more:rlFull(got)});
    // nothing new for these kinds: the core has no older row to give
    for (const k of kinds) if (rlOf(all.changes, k).length === rlOf(rows, k).length && !rlOf(got, k).some(c => String(c.at) < before)) all.more[k] = false;
    rlUi.data = {...rlUi.data, changes:all.changes}; rlUi.more = all.more;
  } catch (_) { window.orch.toast('Could not read the earlier changes. Try again.', 'error'); }
  finally { rlUi.moreLoading = false; }
  if (route().kind === 'rules') render();
}

// ---- small parts
const rlClock = d => window.UI?.clock ? window.UI.clock(d) : String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
const rlSameDay = (a, b) => a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
// today, this week (since the core's week_start) or earlier
function rlGroup(c, today, weekStart) {
  const d = parse(c.at);
  if (d && rlSameDay(d, today)) return 'today';
  return d && weekStart && d >= weekStart ? 'week' : 'earlier';
}
function rlWhen(c, group) {
  const d = parse(c.at);
  if (!d) return '';
  if (group === 'today') return rlClock(d);
  const day = d.getDate() + ' ' + RL_MONTH[d.getMonth()] + (d.getFullYear() === now().getFullYear() ? '' : ' ' + d.getFullYear());
  return (group === 'week' ? RL_DAY[d.getDay()] + ' ' : '') + day + ' ' + rlClock(d);
}
const rlDayHead = (group, today) => group === 'today' ? 'Today, ' + RL_DAY[today.getDay()] + ' ' + today.getDate() + ' ' + RL_MONTH[today.getMonth()] : group === 'week' ? 'This week' : 'Earlier';
function rlAreaOf(areas, id) { return areas.find(a => a && a.id === id) || null; }
const rlLink = a => a?.page && /^#/.test(a.page) ? h('a', {className:'btn outline sm', href:a.page, 'data-key':'rules-go-' + a.id}, clean(a.page_label || 'Change it') + ' →') : null;
const rlIcon = id => iconEl(RL_ICON[id] || 'shield');
function rlWho(c) {
  if (c.who_kind === 'orch') return h('span', {className:'rlog-who'}, h('span', {className:'avatar sm rlog-orch', 'aria-hidden':'true'}, iconEl('refresh')), clean(c.who_name || 'orch itself'));
  let name = clean(c.who_name || 'Unknown');
  if (c.who_kind === 'helper' && c.ticket) {
    const t = tickets().find(x => sameTicket(x, c.ticket));
    if (t?.key) name += ' on ' + t.key;
  }
  return h('span', {className:'rlog-who'}, h('span', {className:'avatar sm' + (c.who_kind === 'helper' ? ' helper' : ''), 'aria-hidden':'true'}, (name.trim()[0] || '?').toUpperCase()), name);
}
const rlFact = (label, value) => h('div', {className:'rlog-fact'}, h('span', {className:'muted'}, label), h('span', {className:'grow'}, value));

function rlItem(c, a, group) {
  const did = c.kind === 'did', k = rlKey(c), open = rlUi.open.has(k);
  const facts = [c.before != null ? rlFact('Before', clean(c.before)) : null, c.after != null ? rlFact('After', clean(c.after)) : null,
    a?.now ? rlFact('The rule now', clean(a.now)) : null, a?.who ? rlFact('Who can change this', clean(a.who)) : null,
    c.home ? rlFact('Applies to', 'For every workspace on this computer') : null, c.imported ? rlFact('History', 'From before this page') : null];
  return h('details', {className:'rlog-item' + (did ? ' rlog-did' : ''), 'data-who':c.who_kind, 'data-rl-key':k, 'data-key':'rules-row', open:open ? '' : null},
    h('summary', {},
      h('span', {className:'rlog-dot', 'aria-hidden':'true'}), h('span', {className:'meta'}, rlWhen(c, group)),
      h('span', {className:'rlog-what'}, clean(c.what), did ? h('span', {className:'chip'}, 'What a rule did') : null, c.who_kind === 'helper' ? h('span', {className:'badge needs'}, 'Made by a helper') : null),
      h('span', {className:'chip'}, clean(a?.label || c.area)), rlWho(c), h('span', {className:'chev', 'aria-hidden':'true'})),
    h('div', {className:'rlog-more'}, facts, rlLink(a) ? h('div', {className:'rlog-acts'}, rlLink(a)) : null));
}

// the rows the filters leave: By (people and helpers only show their own changes, what a rule did only under Everyone),
// the Area, and what the rules did only with the switch on
function rlShown(rows) {
  return rows.filter(c => {
    if (rlUi.area !== 'all' && c.area !== rlUi.area) return false;
    if (c.kind === 'did') return rlUi.did && rlUi.who === 'all';
    return rlUi.who === 'all' || (rlUi.who === 'people' ? c.who_kind === 'person' : c.who_kind === 'helper');
  });
}

// ---- the page
function rulesPage() {
  const head = heading(RULES_PAGE_NAME, 'What helpers may do here, and who changed it');
  rulesLoad();
  if (rlUi.data && !rlUi.loading && Date.now() - rlUi.at > 20000) rulesLoad(true);
  if (rlUi.failed && !rlUi.data) return fragment(head, pageNotice({tone:'error', what:'The changes could not be read.', still:'Nothing was changed. Your rules work as before.',
    action:h('button', {type:'button', className:'btn primary sm', 'data-rl-act':'retry', 'data-key':'rules-retry'}, 'Try again'), dataKey:'rules-failed'}));
  if (!rlUi.data) return fragment(head, h('div', {'data-key':'rules-loading', 'aria-busy':'true'}, skeletonFor('section')));
  const d = rlUi.data, areas = rlArr(d.areas), rows = rlArr(d.changes);
  const areaRow = (a, since) => h('div', {className:'list-row rlog-nohist-row', 'data-key':'rules-nohist-' + a.id},
    h('span', {className:'rlog-nohist-ic', 'aria-hidden':'true'}, rlIcon(a.id)),
    h('span', {className:'grow'}, h('strong', {}, clean(a.label)), a.now ? h('span', {className:'meta muted'}, clean(a.now)) : null, since ? h('span', {className:'meta muted'}, since) : null),
    rlLink(a));
  const nothingYet = !rows.some(c => c.kind !== 'did') && !(rlUi.did && rows.length);
  const seg = h('div', {className:'segmented', role:'group', 'aria-labelledby':'rlog-who-l', 'data-key':'rules-who'},
    [['all', 'Everyone'], ['people', 'People'], ['helpers', 'Helpers']].map(([v, w]) => h('button', {type:'button', className:'btn', 'data-rl-who':v, 'aria-pressed':String(rlUi.who === v)}, w)));
  const sel = h('select', {id:'rlog-area', 'aria-label':'Area', 'data-key':'rules-area'}, h('option', {value:'all'}, 'All areas'),
    areas.map(a => h('option', {value:a.id}, clean(a.label))));
  sel.value = rlUi.area === 'all' || areas.some(a => a.id === rlUi.area) ? rlUi.area : 'all';
  const sw = h('input', {id:'rlog-did', className:'switch', type:'checkbox', role:'switch', 'data-key':'rules-did'});
  sw.checked = rlUi.did;
  const filters = h('section', {className:'card rlog-filters', 'aria-label':'Show', 'data-key':'rules-filters'},
    h('div', {className:'rlog-f'}, h('span', {className:'meta muted', id:'rlog-who-l'}, 'By'), seg),
    h('label', {className:'rlog-f rlog-f-area'}, h('span', {className:'meta muted'}, 'Area'), sel),
    h('label', {className:'row rlog-f-did'}, sw, h('span', {}, 'Show what the rules did')));
  // ORCH-4802: nothing changed yet: the page is the rules themselves, and says so once; the filters only with rows of what the rules did (ORCH-5903)
  if (nothingYet) return fragment(head, h('div', {className:'stack', 'data-key':'rules-body'},
    rows.length ? filters : null,
    h('section', {className:'card', 'aria-label':'What helpers may do here', 'data-key':'rules-nohist'},
      h('div', {className:'card-h'}, h('h2', {}, 'What helpers may do here'), h('span', {className:'meta'}, 'No changes yet')),
      areas.map(a => areaRow(a)))));
  const today = now(), weekStart = parse(d.week_start);
  const weekRows = rows.filter(c => c.kind !== 'did' && parse(c.at) && weekStart && parse(c.at) >= weekStart);
  const quiet = areas.filter(a => !a.last);
  const n = areas.length;
  const strip = h('div', {className:'banner slim info rlog-strip', 'data-key':'rules-strip'}, h('p', {className:'grow'},
    h('strong', {}, n + (n === 1 ? ' area' : ' areas')), ' · ', h('strong', {}, weekRows.length + (weekRows.length === 1 ? ' change' : ' changes') + ' this week'),
    quiet.length ? [' · ', h('a', {href:'#rules', 'data-rl-act':'nohist', 'data-key':'rules-to-nohist'}, h('strong', {}, quiet.length + (quiet.length === 1 ? ' area' : ' areas') + ' with no change recorded yet'))] : null));
  const shown = rlShown(rows), kids = [];
  let last = '';
  for (const c of shown) {
    const g = rlGroup(c, today, weekStart);
    if (g !== last) { kids.push(h('h2', {className:'rlog-day'}, rlDayHead(g, today))); last = g; }
    kids.push(rlItem(c, rlAreaOf(areas, c.area), g));
  }
  if (!shown.length) kids.push(h('p', {className:'rlog-none', 'data-key':'rules-nomatch'}, 'Nothing matches this filter.',
    h('button', {type:'button', className:'btn outline sm', 'data-rl-act':'reset', 'data-key':'rules-reset'}, 'Show all')));
  if (rlEarlier().length) kids.push(h('div', {className:'rlog-acts'}, h('button', {type:'button', className:'btn outline sm', 'data-rl-act':'more', 'data-key':'rules-more', disabled:rlUi.moreLoading ? '' : null}, rlUi.moreLoading ? 'Loading…' : 'Load earlier changes')));
  const log = h('section', {className:'card rlog', 'aria-label':'Rule changes', 'data-key':'rules-log'},
    h('p', {className:'sr-only', role:'status', 'aria-live':'polite'}, shown.length + (shown.length === 1 ? ' line shown' : ' lines shown')), kids);
  // the day the log started; on that very day "since today" says nothing, so it says not yet
  const since = d.started && date(d.started) !== date(new Date().toISOString()) ? 'Nothing changed since ' + date(d.started) : 'Nothing recorded yet';
  const nohist = quiet.length ? h('section', {className:'card', id:'rlog-nohist', 'aria-label':'No change recorded yet', 'data-key':'rules-nohist'},
    h('div', {className:'card-h'}, h('h2', {}, 'No change recorded yet'), h('span', {className:'meta'}, 'These areas have not changed since the list began.')),
    quiet.map(a => areaRow(a, since))) : null;
  return fragment(head, h('div', {className:'stack', 'data-key':'rules-body'}, strip, filters, log, nohist));
}

document.addEventListener('click', e => {
  const c = e.target.closest?.('[data-rl-act],[data-rl-who]');
  if (!c || c.disabled) return;
  if (c.dataset.rlWho) { rlUi.who = c.dataset.rlWho; render(); return; }
  e.preventDefault();
  const a = c.dataset.rlAct;
  if (a === 'retry') { rlUi.failed = false; rulesLoad(true); render(); return; }
  if (a === 'more') { rulesMore(); return; }
  if (a === 'reset') { rlUi.who = 'all'; rlUi.area = 'all'; render(); return; }
  if (a === 'nohist') document.getElementById('rlog-nohist')?.scrollIntoView({behavior:window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block:'start'});
});
document.addEventListener('change', e => {
  const t = e.target;
  if (t?.id === 'rlog-area') { rlUi.area = t.value; render(); } else if (t?.id === 'rlog-did') { rlUi.did = t.checked; render(); }
});
// which rows are open stays when the page draws again
document.addEventListener('toggle', e => {
  const t = e.target, k = t?.dataset?.rlKey;
  if (k && t.matches('details.rlog-item')) { if (t.open) rlUi.open.add(k); else rlUi.open.delete(k); }
}, true);
