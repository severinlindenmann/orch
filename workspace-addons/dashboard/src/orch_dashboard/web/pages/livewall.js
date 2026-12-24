'use strict';
// The wall of the live page (draft D, ORCH-360; pages/live.js). Every session of the
// workspace in bands: Pinned, Needs you and working (orange needs-you tiles first), In line, Idle and no session. A
// working tile shows what its helper does in one sentence and a peek of its last lines, kept current by the live
// sessions API (pages/livesessions.js, ORCH-359). A filter keeps the matching tiles; a band folds away and stays
// folded (per workspace, in this browser); a search opens a folded band that holds a match (ORCH-2063). Clicking a tile zooms into it: it opens in the layer (pages/live-layer.js);
// full screen and Esc are the layer's. Pins and own names are kept by orch for the workspace (window.LiveSessions, ORCH-361).
// Look: the kit's .wall-* rules (widgets.css).
const LIVE_WALL_KEY = 'orch.live.wall';
const LIVE_WALL_MANY = 12;  // from this many sessions the long bands scroll inside themselves (draft D, 24 and more)
const LIVE_WALL_FIRST = 24;  // entries a band draws first; the next ones as its end nears the view (ORCH-2271)
const LIVE_WALL_PEEK = 3;  // last lines in a tile's peek
const LIVE_WALL_SYM = {'needs-you':'◆', working:'●', 'in-line':'◷', idle:'◐', closed:'○'};
const LIVE_WALL_WORD = {'needs-you':'Needs you', working:'Working', 'in-line':'In line', idle:'Idle', closed:'No session'};

// --- the model: plain data, no page (tested in tests/live_wall.test.js) ---
// Groups (ORCH-345, pages/livegroups.js): an epic or a run order is ONE entry, found by any of its helpers.
const liveWallGroups = typeof liveGroupFold === 'function' ? {fold:liveGroupFold, match:liveGroupMatch}
  : (() => { try { const g = require('./livegroups.js'); return {fold:g.liveGroupFold, match:g.liveGroupMatch}; } catch { return null; } })();
// ORCH-790: one that asks the person: a question, or an idle or closed session whose ticket waits for them (`needs`).
// The band, the summary and the filter all read this one rule.
function liveWallAsks(s) {
  return !!s && (s.status === 'needs-you' || ((s.status === 'idle' || s.status === 'closed') && s.needs === true));
}
// The words the filter finds a session by: what its tile says (key, name, title, its reason such as "Check" or its
// status word) and, for one that asks, "Needs you" as its band and the summary call it (ORCH-2045).
function liveWallWords(s) {
  return [s.key, s.name, s.title, s.word, LIVE_WALL_WORD[s.status], liveWallAsks(s) ? LIVE_WALL_WORD['needs-you'] : '']
    .filter(x => typeof x === 'string' && x).join(' ').toLowerCase();
}
// The bands of the wall from the sessions (the API's order), the pinned ids, the filter text and the groups.
// Pinned sessions sit in their own band; a pinned one that needs you is still orange there.
function liveWallBands(sessions, pins, filter, groups) {
  const pinned = new Set(Array.isArray(pins) ? pins.map(String) : []);
  const f = String(filter || '').trim().toLowerCase();
  const folded = Array.isArray(groups) && groups.length && liveWallGroups ? liveWallGroups.fold(sessions, groups) : sessions;
  const all = (Array.isArray(folded) ? folded : []).filter(s => s && typeof s.id === 'string' && LIVE_WALL_WORD[s.status]);
  // a group is found by any of its helpers, also by the words of a helper's own entry (a result to check in a group)
  const own = new Map((Array.isArray(sessions) ? sessions : []).filter(s => s && typeof s.id === 'string').map(s => [s.id, s]));
  const shown = f ? all.filter(s => s.group ? liveWallGroups.match(s.group, f)
    || (s.group.members || []).some(m => m && own.has(m.id) && liveWallWords(own.get(m.id)).includes(f)) : liveWallWords(s).includes(f)) : all;
  const rank = {'needs-you':0, working:1, idle:2, 'in-line':3, closed:4};
  const asks = liveWallAsks;
  const sorted = shown.map((s, i) => [s, i]).sort((a, b) => (asks(a[0]) ? 0 : rank[a[0].status]) - (asks(b[0]) ? 0 : rank[b[0].status]) || a[1] - b[1]).map(x => x[0]);
  const pin = sorted.filter(s => pinned.has(s.id)), rest = sorted.filter(s => !pinned.has(s.id));
  return {
    pin, need:rest.filter(s => asks(s) || s.status === 'working'),
    queue:rest.filter(s => s.status === 'in-line'), idle:rest.filter(s => !asks(s) && (s.status === 'idle' || s.status === 'closed')),
    total:all.length, shown:shown.length,
  };
}
// ORCH-1687: the wall lists what its "N need you" counts. A ticket the number counts that has no session (a result
// to check, a question, a helper that could not start; it never ran) joins as a no-session entry that asks, so it sits
// in the Needs you band. needs: [{id, key, title, word}]; a ticket already in the sessions keeps its own entry, and an
// idle or closed one the number counts is marked as asking, so the band and the number agree (#1801).
function liveWallWithNeeds(sessions, needs) {
  const want = new Set((Array.isArray(needs) ? needs : []).filter(n => n && typeof n.id === 'string').map(n => n.id));
  const list = (Array.isArray(sessions) ? sessions : []).map(s => s && want.has(s.id) && s.needs !== true
    && (s.status === 'idle' || s.status === 'closed') ? {...s, needs:true} : s);
  const have = new Set(list.map(s => s && s.id));
  const extra = (Array.isArray(needs) ? needs : []).filter(n => n && typeof n.id === 'string' && !have.has(n.id))
    .map(n => ({id:n.id, key:n.key || '', title:n.title || '', status:'closed', needs:true, word:n.word || 'Needs you', lines:[], wall:'need'}));
  return extra.length ? [...list, ...extra] : list;
}
// The summary line: counts of every session, whatever the filter says.
function liveWallCounts(sessions) {
  const c = {'needs-you':0, working:0, 'in-line':0, idle:0, closed:0, total:0};
  // ORCH-1358: one that asks (`needs`, ORCH-790) counts as needs you, as its tile sits in that band and the bar shows it
  // ORCH-3406: a ticket no helper session was ever on is no session: never counted as one
  for (const s of Array.isArray(sessions) ? sessions : []) if (s && typeof s.id === 'string' && LIVE_WALL_WORD[s.status] && s.started !== false) {
    c[liveWallAsks(s) ? 'needs-you' : s.status]++; c.total++;
  }
  return c;
}
// The parts of the summary line, in draft D's words: "3 need you", "1 needs you", "4 working", "9 in line", "8 idle".
// `total` is the one number of things waiting on the person (the Review badge, as the live bar reads it, ORCH-464);
// the wall never says less than it or than the sessions that ask (ORCH-674).
// ORCH-2149 (8): `tiles` is how many tiles the Needs you band shows. Two things on one ticket (two questions, a
// question and a result) are one tile, so "5 need you" stood over 4 tiles while Review listed 5 cards: the line then
// says both, "5 need you on 4 tickets".
// ORCH-4161: `working` is the core's one "N working" (state.counts.working, the menu's and Monitor's number too); the
// sessions' own count only without it (an older core).
function liveWallSummary(sessions, total, tiles, working) {
  const c = liveWallCounts(sessions), out = [];
  if (Number.isInteger(working) && working >= 0) c.working = working;
  c['needs-you'] = Math.max(Number(total) || 0, c['needs-you']);
  const on = Number.isInteger(tiles) && tiles > 0 && tiles < c['needs-you'] ? ' on ' + tiles + (tiles === 1 ? ' ticket' : ' tickets') : '';
  out.push(c['needs-you'] ? {s:'needs-you', text:c['needs-you'] + (c['needs-you'] === 1 ? ' needs you' : ' need you') + on} : {s:'', text:'Nobody needs you'});
  if (c.working) out.push({s:'working', text:c.working + ' working'});
  if (c['in-line']) out.push({s:'in-line', text:c['in-line'] + ' in line'});
  if (c.idle) out.push({s:'idle', text:c.idle + ' idle'});
  return out;
}
// "1 session", "2 sessions"
// ORCH-3743 (R7.5): the person counts helpers, not sessions
function liveWallSessions(n) { return n + (n === 1 ? ' helper' : ' helpers'); }
// What the wall shows under its filter: the bands, or one state (loading, error, empty, no match). An error only before
// the first answer: a read that fails later keeps the sessions on the wall (the next read tries again by itself).
function liveWallView(ready, failed, total, shown) {
  if (!ready) return failed ? 'error' : 'wait';
  return !total ? 'empty' : !shown ? 'nomatch' : 'bands';
}
// ORCH-790/1687: an idle or closed entry that asks sits with needs you: it carries the needs-you mark and colour too.
function liveWallMark(s) {
  return liveWallAsks(s) ? 'needs-you' : s.status;
}
// The line under the summary (draft D): "24 sessions · 8 of 8 helpers working"; ORCH-1695: plain words, not "helper
// places in use". Without a limit (Settings > Helper > Helpers at once) the counts above say it already: the sessions
// only. p: {used, max} as the Start choice reads it (pages/live-start.js).
function liveWallTotal(n, p) {
  if (!p || typeof p !== 'object') return liveWallSessions(n);
  const max = Number.isInteger(p.max) && p.max > 0 ? p.max : null;
  return max === null ? liveWallSessions(n) : liveWallSessions(n) + ' · ' + liveWallPlaces(p);
}
// "8 of 8 helpers working", "3 helpers working" (no limit): also under the bar's New menu (ORCH-1660).
// ORCH-4161: the number is the helpers working (p.working, the core's count of the header and the menu), never the
// sessions open; and never more than the limit ("5 of 4"): a helper started past it (an urgent start, the Manager, a
// limit lowered while helpers work) is named after it: "4 of 4 helpers working · 1 more past the limit".
function liveWallPlaces(p) {
  const max = Number.isInteger(p?.max) && p.max > 0 ? p.max : null;
  const n = Number.isInteger(p?.working) ? Math.max(0, p.working) : Number.isInteger(p?.used) ? Math.max(0, p.used) : 0;
  if (max === null) return n + (n === 1 ? ' helper' : ' helpers') + ' working';
  const over = n > max ? ' · ' + (n - max) + ' more past the limit' : '';
  return Math.min(n, max) + ' of ' + max + (max === 1 ? ' helper' : ' helpers') + ' working' + over;
}
// The peek: the last few lines that say something; none while a question waits (the tile shows the question).
function liveWallPeek(s, n = LIVE_WALL_PEEK) {
  if (!s || s.status === 'needs-you' || !Array.isArray(s.lines)) return '';
  // a terminal pads right-aligned text with a long run of spaces: two spaces in a peek (report r-1127-0540-ws-2)
  return s.lines.map(x => String(x == null ? '' : x).replace(/\s+$/, '').replace(/(\S)[ \t\u00a0]{3,}(?=\S)/g, '$1  ')).filter(x => x.trim()).slice(-n).join('\n');
}
// ORCH-2063: is a band shown folded? While a search runs, a band the person folded opens by itself when it holds a
// match (their saved choice stays as it is). A fold click during the search counts for that search only (ui.sf, never
// saved) and is dropped when the search is cleared, so the next search starts from the saved choice again.
function liveWallFolded(id, ui, n) {
  const col = !!ui?.col?.[id];
  if (!String(ui?.f || '').trim()) return col;
  const now = ui?.sf && typeof ui.sf === 'object' ? ui.sf : {};
  return Object.prototype.hasOwnProperty.call(now, id) ? now[id] === true : col && !n;
}
// What is kept per workspace in this browser: the folded bands. The filter is not kept (a fresh visit shows all).
function liveWallRead(store, ws) {
  try {
    const all = JSON.parse(store?.getItem(LIVE_WALL_KEY) || 'null');
    const mine = all && typeof all === 'object' ? all[String(ws || '')] : null;
    const col = mine && typeof mine.col === 'object' ? mine.col : {};
    return {col:Object.fromEntries(['pin', 'need', 'queue', 'idle'].filter(k => col[k] === true).map(k => [k, true]))};
  } catch { return {col:{}}; }
}
function liveWallWrite(store, ws, ui) {
  try {
    let all = JSON.parse(store?.getItem(LIVE_WALL_KEY) || 'null');
    if (!all || typeof all !== 'object' || Array.isArray(all)) all = {};
    all[String(ws || '')] = {col:ui.col};
    store?.setItem(LIVE_WALL_KEY, JSON.stringify(all));
  } catch { /* private window: nothing kept */ }
}

if (typeof module === 'object' && module.exports) {
  module.exports = {liveWallNotStarted, liveWallBands, liveWallAsks, liveWallWords, liveWallEmpty, liveWallFolded, liveWallWithNeeds, liveWallCounts, liveWallSummary, liveWallSessions, liveWallView, liveWallMark, liveWallTotal, liveWallPlaces, liveWallPeek, liveWallBandTitle, liveWallRead, liveWallWrite, liveWallCut, LIVE_WALL_MANY, LIVE_WALL_FIRST};
}

// --- the page ---
let liveWallUi = null;
let liveWallWs = null;
function liveWallStore() { try { return window.localStorage; } catch { return null; } }
function liveWallState() {
  const ws = typeof state === 'object' && state ? String(state.workspace || state.settings?.ws_name || '') : '';
  if (!liveWallUi || liveWallWs !== ws) { liveWallUi = {...liveWallRead(liveWallStore(), ws), f:liveWallUi?.f || '', sf:{}}; liveWallWs = ws; }
  return liveWallUi;
}
function liveWallPins() {
  return Array.isArray(window.LiveSessions?.pins) ? window.LiveSessions.pins : [];
}
function liveWallStat(s) {
  const mark = liveWallMark(s);
  return h('span', {className:'wall-st', 'data-s':mark},
    h('span', {className:'wall-sym', 'aria-hidden':'true'}, LIVE_WALL_SYM[mark]), s.status === 'needs-you' ? 'Needs you' : s.word || LIVE_WALL_WORD[s.status]);
}
function liveWallLabel(s) { return s.key || liveName(s) || 'this session'; }
function liveWallOpen(s, cls, ...children) {
  return h('button', {type:'button', className:cls, 'data-wall-open':s.opens || s.id, 'data-key':'wall-open-' + s.id,
    'aria-label':'Open ' + liveWallLabel(s) + ', ' + liveName(s) + ', ' + (s.status === 'needs-you' ? 'Needs you' : s.word || LIVE_WALL_WORD[s.status])}, ...children);
}
function liveWallTicketLink(s) {
  const t = typeof ticketOf === 'function' ? ticketOf(s.id) : null;
  return t ? h('a', {className:'wall-tk', href:'#ticket/' + encodeURIComponent(t.id), 'data-key':'wall-ticket-' + s.id, 'aria-label':'Open ticket ' + liveWallLabel(s)}, 'Open ticket') : null;
}
// ORCH-3406: a ticket no helper session was ever on offers Start (`run.start` = `orch run start`), never "continue it later"
function liveWallNotStarted(s) {
  return !!s && s.status === 'closed' && s.started === false && !s.kind && !liveWallAsks(s);
}
function liveWallStart(s) {
  return liveWallNotStarted(s) ? h('button', {type:'button', className:'btn sm', 'data-wall-start':s.id, 'data-key':'wall-start-' + s.id, 'aria-label':'Start ' + liveWallLabel(s)}, 'Start') : null;
}
function liveWallSteps(s) {
  const t = typeof ticketOf === 'function' ? ticketOf(s.id) : null, tasks = Array.isArray(t?.checklist) ? t.checklist : [];
  if (!tasks.length || !window.DashHelpers) return null;
  const done = tasks.filter(window.DashHelpers.resolved).length, bar = h('span', {});
  bar.style.width = Math.round(done / tasks.length * 100) + '%';
  return h('span', {className:'wall-steps'},
    h('span', {className:'progress', role:'progressbar', 'aria-label':'Tasks done', 'aria-valuemin':0, 'aria-valuemax':tasks.length, 'aria-valuenow':done}, bar),
    h('span', {className:'meta'}, window.DashHelpers.stepsText(done, tasks.length)));
}
function liveWallBeside(s) {
  return h('button', {type:'button', className:'btn icon sm ghost wall-beside', 'data-wall-beside':s.opens || s.id, 'data-key':'wall-beside-' + s.id,
    'aria-label':'Open ' + liveWallLabel(s) + ' beside what is open', title:'Open beside'}, iconEl('plus'));
}
// Pin or unpin from the wall (draft D: on every tile and line); kept by orch for the workspace (ORCH-361).
function liveWallPin(s, pinned) {
  return h('button', {type:'button', className:'btn icon sm ghost', 'data-wall-pin':s.id, 'data-key':'wall-pin-' + s.id,
    'aria-pressed':String(pinned), 'aria-label':(pinned ? 'Unpin ' : 'Pin ') + liveWallLabel(s), title:pinned ? 'Unpin' : 'Pin'}, iconEl('pinned'));
}
// Stop and End session from the wall (ORCH-817, pages/live-end.js): a More button with its menu on tiles and lines.
function liveWallEnd(s) {
  if (typeof window.liveEndMore !== 'function' || s.group) return [];
  return [window.liveEndMore(s.id, 'tile', liveWallLabel(s)), window.liveEndOpenAt('tile') === s.id ? window.liveEndMenu(s.id, 'tile:' + s.id) : null];
}
// A group's tile (ORCH-345): the group's title, its helper counts, the small tree; orange when one helper needs you.
function liveWallGroupTile(s, pinned) {
  const g = s.group;
  return h('article', {className:'wall-tile', 'data-s':s.status, 'data-group':'', 'data-key':'wall-tile-' + s.id, 'data-tile':s.id, 'data-pinned':pinned ? '1' : null},
    liveWallOpen(s, 'wall-open',
      h('span', {className:'wall-th'}, liveWallStat(s), h('span', {className:'wall-key'}, s.key || '')),
      h('span', {className:'wall-tt'}, s.title || ''),
      h('span', {className:'wall-now', 'data-wall-now':s.id}, liveGroupLine(g)),
      liveGroupPreview(g)),
    h('span', {className:'wall-foot'}, liveWallSteps(s), h('span', {className:'grow'}), liveWallTicketLink(s), liveWallPin(s, pinned), liveWallBeside(s)));
}
function liveWallTile(s, pinned) {
  if (s.group && typeof liveGroupPreview === 'function') return liveWallGroupTile(s, pinned);
  const peek = liveWallPeek(s), meta = liveMeta(s);
  return h('article', {className:'wall-tile', 'data-s':s.status, 'data-key':'wall-tile-' + s.id, 'data-tile':s.id, 'data-pinned':pinned ? '1' : null, 'data-wall-extra':s.wall === 'need' ? '1' : null},
    liveWallOpen(s, 'wall-open',
      h('span', {className:'wall-th'}, liveWallStat(s), h('span', {className:'wall-key'}, s.key || '')),
      h('span', {className:'wall-tt'}, liveName(s)),
      h('span', {className:'wall-now', 'data-wall-now':s.id}, liveNow(s)),
      peek ? h('span', {className:'wall-peek', 'data-wall-peek':s.id, 'aria-hidden':'true'}, peek) : null),
    meta.length ? h('span', {className:'wall-meta meta'}, meta.map(x => h('span', {}, x))) : null,
    liveWallResults(s),
    // the buttons stay together: a tile with a task bar never leaves ⋯ alone on a row of its own (ORCH-1663)
    h('span', {className:'wall-foot'}, liveWallSteps(s), h('span', {className:'grow'}), h('span', {className:'wall-acts'}, liveWallStart(s), liveWallTicketLink(s), liveWallPin(s, pinned), liveWallBeside(s), ...liveWallEnd(s))));
}
// The ticket's newest result, small, and "+N more" (ORCH-697); a click opens it big. None without a ticket.
function liveWallResults(s) {
  const t = typeof ticketOf === 'function' ? ticketOf(s.id) : null;
  return t && typeof resultsHost === 'function' ? resultsHost(t.id, {key:'wall-results-' + s.id, max:typeof RESULTS_TILE === 'number' ? RESULTS_TILE : 1, cls:'wall-results', label:'Results of ' + liveWallLabel(s)}) : null;
}
function liveWallLine(s, pinned) {
  const meta = [liveWarm(s)].filter(Boolean), now = liveNow(s);
  const said = now && ![s.word, LIVE_WALL_WORD[s.status]].includes(now) ? now : '';  // "Idle" once, not twice
  return h('div', {className:'wall-line', 'data-s':s.status, 'data-key':'wall-tile-' + s.id, 'data-tile':s.id, 'data-wall-extra':s.wall === 'need' ? '1' : null},
    liveWallOpen(s, 'wall-lopen', liveWallStat(s), h('span', {className:'wall-key'}, s.key || ''), h('span', {className:'wall-tt'}, liveName(s)),
      h('span', {className:'wall-lnow', 'data-wall-now':s.id, 'aria-hidden':said ? null : 'true'}, said || '\u00a0')),
    meta.length ? h('span', {className:'wall-lmeta meta'}, meta.map(x => h('span', {}, x))) : null,
    liveWallStart(s), liveWallTicketLink(s), liveWallPin(s, pinned), ...liveWallEnd(s));
}
const LIVE_WALL_BANDS = [
  ['pin', 'Pinned', 'Nothing is pinned. Pin a helper to keep it here.'],
  ['need', 'Needs you and working', 'Nothing needs you and no helper is working right now.'],
  ['queue', 'In line', ''],
  ['idle', 'Idle and no session', 'Nothing is idle right now.'],
];
// ORCH-1687: an empty band never says something the header or the Pinned band contradicts ("Every ticket has a working
// helper" while none worked, "No helper is working" under "2 need you"): it names what is pinned instead.
function liveWallEmpty(id, empty, b) {
  const pinned = Array.isArray(b?.pin) ? b.pin : [];
  const resting = pinned.filter(s => (s.status === 'idle' || s.status === 'closed') && !liveWallAsks(s)), idle = resting.length;
  const terms = resting.filter(s => s.kind === 'terminal').length;  // a plain terminal is no helper (ORCH-4885)
  const busy = pinned.length - idle - pinned.filter(s => s.status === 'in-line').length;
  if (id === 'idle') {
    const what = !terms ? 'helper' : terms === idle ? 'terminal' : 'session';
    return idle ? (idle === 1 ? 'The idle ' + what + ' is pinned above.' : 'The idle ' + what + 's are pinned above.') : 'Nothing is idle right now.';
  }
  if (id === 'need' && busy) return 'Nothing needs you outside Pinned.';
  return empty;
}
// ORCH-2271: a band draws its first LIVE_WALL_FIRST entries and the next ones as its end nears the view (the Tickets
// list's own "Loading more…" mark, pages/tickets.js). At 10,000 tickets Needs you held about 480 tiles, each reading its
// ticket's files: the wall took 3.8 s.
function liveWallCut(id, list) {
  // the mark draws more only once seen: without an observer every entry shows, as before
  const paged = typeof moreMark === 'function' && typeof capOf === 'function' && typeof IntersectionObserver === 'function';
  const cap = paged ? capOf('wall-' + id, LIVE_WALL_FIRST) : list.length;
  return {shown:list.slice(0, cap), more:paged && list.length > cap ? moreMark('wall-' + id, list.length - cap, null, LIVE_WALL_FIRST) : null};
}
// A band's heading with its count. Needs you and working has none: the summary above already says how many need you
// and how many work, and its tiles (one per ticket) never add up to that number of things to answer (owner, report
// r-1127-0540-ws-2: '162 need you · 4 working' above 'Needs you and working (142)').
function liveWallBandTitle(id, title, n) { return id === 'need' ? title : title + ' (' + n + ')'; }
function liveWallBand(id, title, empty, list, ui, many) {
  const col = liveWallFolded(id, ui, list.length), tiles = id === 'pin' || id === 'need', cut = liveWallCut(id, list);
  return h('section', {className:'wall-band', 'data-band':id, 'data-key':'wall-band-' + id, 'aria-label':title},
    h('h2', {className:'wall-bh'}, h('button', {type:'button', className:'wall-bt', 'data-wall-fold':id, 'data-key':'wall-fold-' + id, 'aria-expanded':String(!col)},
      h('span', {className:'wall-chev', 'aria-hidden':'true'}, col ? '▸' : '▾'), liveWallBandTitle(id, title, list.length))),
    col ? null : list.length
      ? h('div', {className:tiles ? 'wall-tiles' : 'wall-lines', 'data-key':'wall-list-' + id, 'data-many':many && list.length > 4 ? '1' : null},
        cut.shown.map(s => tiles ? liveWallTile(s, id === 'pin') : liveWallLine(s, false)), cut.more)
      : h('p', {className:'meta wall-none'}, empty));
}
// The bands and the summary (repainted in place on every answer of the sessions API).
// The tickets the needs-you number counts, as wall entries (home.js needsToday: questions, results, failed starts).
// Read once per page state: the summary and the bands both ask on every answer of the sessions API, and each entry
// looks its ticket up in the whole list (at 10,000 tickets a second read per paint made the page a third slower,
// perf check of ORCH-2149).
let liveWallNeedsMemo = null;
// the Spaces that wait ([{space, n}], pages/home.js spacesWaiting); none on a page without it
function liveWallSpaces() {
  try { return typeof spacesWaiting === 'function' ? array(spacesWaiting()) : []; } catch (e) { return []; }
}
// The wall's needs-you number: the main Review's (needsYouTotal) plus what waits in the Spaces (ORCH-5456). The
// Spaces' part is read with the list below, once per page state.
function liveWallNeedTotal() {
  liveWallNeeds();
  const m = liveWallNeedsMemo, st = typeof state === 'object' ? state : null;
  const inSpaces = m && st && m.state === st ? m.inSpaces : liveWallSpaces().reduce((k, x) => k + x.n, 0);
  return (typeof needsYouTotal === 'function' ? needsYouTotal() || 0 : 0) + inSpaces;
}
function liveWallNeeds() {
  if (typeof needsToday !== 'function' || typeof ticketOf !== 'function') return [];
  const st = typeof state === 'object' ? state : null, m = liveWallNeedsMemo;
  if (st && m && m.state === st && m.tickets === st.tickets && m.needs === st.needs && m.counts === st.counts && m.runs === st.runs && m.spaces === st.spaces) return m.list;
  // ORCH-5456: the wall is the whole workspace, so also what waits in each Space's own Review (needsToday of a Space)
  let ids;
  const spaces = liveWallSpaces();
  try {
    ids = ['', ...spaces.map(x => x.space.id)].flatMap(scope => {
      const n = needsToday(scope);
      return [...array(n.askedItems).map(i => i.ticket), ...array(n.review).map(t => t.id), ...array(n.failed).map(([t]) => t.id)];
    });
  } catch (e) { return []; }
  const list = [...new Set(ids)].map(ticketOf).filter(Boolean).map(t => ({id:t.id, key:t.key || '', title:t.title || '',
    word:t.status === 'review' ? 'Review' : t.waiting_on?.start === true && !array(t.questions).some(q => q && q.answer == null) ? 'Could not start' : 'Needs you'}));
  if (st) liveWallNeedsMemo = {state:st, tickets:st.tickets, needs:st.needs, counts:st.counts, runs:st.runs, spaces:st.spaces, list, inSpaces:spaces.reduce((k, x) => k + x.n, 0)};
  return list;
}
// One of the master's states (kit UI.state via stateNote) under the filter; its button is caught by the click below.
function liveWallNote(key, title, text, kind, label, attr) {
  const el = typeof stateNote === 'function' ? stateNote(title, text, kind, label ? {label} : null) : h('p', {className:'meta wall-none'}, title + (text ? ' ' + text : ''));
  el.dataset.key = key;
  const btn = label ? el.querySelector('button') : null;
  if (btn) btn.setAttribute(attr, '1');
  return el;
}
// The summary on top (counts, total, start buttons); repainted in place on every answer of the sessions API.
function liveWallHead() {
  // the header and the session total count the sessions (the header never says less than the needs-you number)
  const ready = !!window.LiveSessions?.ready, sessions = window.LiveSessions?.list || [];
  return h('div', {className:'wall-sum', 'data-key':'wall-sum'},
    h('p', {className:'wall-hero', 'data-key':'wall-hero', role:'status'}, liveWallSummary(sessions, liveWallNeedTotal(),
      ready ? liveWallWithNeeds(sessions, liveWallNeeds()).filter(liveWallAsks).length : null, state?.counts?.working).map(p => h('span', {className:'wall-st', 'data-s':p.s || null},
      p.s ? h('span', {className:'wall-sym', 'aria-hidden':'true'}, LIVE_WALL_SYM[p.s]) : null, p.text))),
    // no "0 sessions" while the list is still being read
    ready ? h('p', {className:'meta', 'data-key':'wall-total'}, liveWallTotal(liveWallCounts(sessions).total,
      typeof liveStartPlaces === 'function' ? liveStartPlaces(state?.runs, state?.settings, state?.start_line, state?.counts) : null)) : null,
    // ORCH-3738: one Start menu after the counts (pages/live.js); Runs on and the cost are in its menu (pages/livebar.js)
    typeof liveStartMenu === 'function' ? liveStartMenu() : null,
    typeof liveSignIn === 'function' ? liveSignIn() : null);
}
// The bands under the filter, or the one state that stands for them (loading, error, empty, no match).
function liveWallBody() {
  // the bands also hold the tickets the needs-you number counts without a session (ORCH-1687)
  const ui = liveWallState(), ready = !!window.LiveSessions?.ready, sessions = window.LiveSessions?.list || [];
  const list = ready ? liveWallWithNeeds(sessions, liveWallNeeds()) : sessions;
  const b = liveWallBands(list, liveWallPins(), ui.f, window.LiveSessions?.groups), many = b.total >= LIVE_WALL_MANY;
  const view = liveWallView(ready, !!window.LiveSessions?.failed, b.total, b.shown);
  // loading: the shape of the tiles, not a line of text (UX checklist E1)
  if (view === 'wait') return h('div', {className:'wall-tiles', 'data-key':'wall-wait', 'aria-busy':'true'},
    h('p', {className:'sr-only', role:'status'}, 'Loading the helpers…'), [1, 2, 3].map(() => h('div', {className:'skeleton sk-card', 'aria-hidden':'true'})));
  if (view === 'error') return liveWallNote('wall-error', 'The helpers did not load', 'orch did not answer just now. It tries again by itself.', 'error', 'Try again', 'data-wall-retry');
  if (view === 'empty') return window.UI?.pageEmpty ? window.UI.pageEmpty({title:'No helpers yet', text:'A helper shows here as soon as it starts work on a ticket.', dataKey:'wall-empty'})
    : liveWallNote('wall-empty', 'No helpers yet', 'A helper shows here as soon as it starts work on a ticket.', 'empty');
  if (view === 'nomatch') return liveWallNote('wall-nomatch', 'No helper matches “' + ui.f.trim() + '”', 'Try another word, or show all helpers again.', 'empty', 'Clear filter', 'data-wall-clear');
  return h('div', {className:'wall-bands', 'data-key':'wall-bands', 'data-many':many ? '1' : null},
    // with a filter, a band without a match is left out: its "nothing here" line would not be true (ORCH-2045)
    LIVE_WALL_BANDS.filter(([id]) => !['pin', 'queue'].includes(id) || b[id].length).filter(([id]) => b[id].length || !ui.f.trim())
      .map(([id, title, empty]) => liveWallBand(id, title, liveWallEmpty(id, empty, b), b[id], ui, many)));
}
// In the order they are seen and reached by keyboard: the summary, the filter, the bands (the filter sat after every
// tile before, so Tab from it left the page).
function liveWall() {
  const ui = liveWallState();
  return h('div', {className:'wall', 'data-key':'live-wall'},
    h('div', {className:'wall-body', 'data-key':'wall-head'}, liveWallHead()),
    h('div', {className:'wall-tools', 'data-key':'wall-tools'},
      h('label', {className:'sr-only', for:'wall-filter'}, 'Filter helpers'),
      h('input', {className:'input', id:'wall-filter', type:'search', placeholder:'Filter by name, ticket or status', autocomplete:'off', value:ui.f, 'data-wall-filter':'1'})),
    h('div', {className:'wall-body', 'data-key':'wall-body'}, liveWallBody()));
}
// Motion (draft D, ORCH-1329): a pin or unpin (on the wall or in a pane) notes where every tile is; the next repaint
// slides the tiles from there to their new band (kit/motion.js orch.flip; still with reduced motion). A routine data
// refresh moves nothing.
let liveWallMoving = null;
function liveWallBeforePin() {
  const host = document.querySelector('main [data-key="wall-body"]');
  liveWallMoving = host && window.orch?.flip ? {rects:window.orch.rects(host, '[data-tile]', 'data-tile'), at:Date.now()} : null;
}
// Only the summary on top (the Start menu opened, closed or changed: pages/livebar.js); the tiles stay as they are.
function liveWallRepaintHead() {
  const head = typeof document === 'object' ? document.querySelector('main [data-key="wall-head"]') : null;
  if (head && typeof reconcile === 'function') reconcile(head, h('div', {}, liveWallHead()));
}
function liveWallRepaint() {
  const host = document.querySelector('main [data-key="wall-body"]');
  if (!host || typeof reconcile !== 'function') return;
  const moving = liveWallMoving && Date.now() - liveWallMoving.at < 1000 ? liveWallMoving.rects : null;
  liveWallMoving = null;
  const head = document.querySelector('main [data-key="wall-head"]');
  if (head) reconcile(head, h('div', {}, liveWallHead()));
  reconcile(host, h('div', {}, liveWallBody()));
  if (typeof resultsFillAll === 'function') resultsFillAll(host);
  if (typeof armLoadMore === 'function') armLoadMore(document.querySelector('main'));  // a band's "Loading more…" mark
  if (moving) for (const el of host.querySelectorAll('[data-tile]')) { const r = moving.get(el.dataset.tile); if (r) window.orch.flip(el, r, {scale:false}); }
}
if (typeof window === 'object' && typeof document === 'object' && !(typeof module === 'object' && module.exports)) {
  window.addEventListener('orch:live-sessions', liveWallRepaint);
  window.addEventListener('orch:live-pins', liveWallRepaint);
  document.addEventListener('input', e => {
    if (!e.target.matches?.('[data-wall-filter]')) return;
    const ui = liveWallState();
    ui.f = e.target.value;
    if (!ui.f.trim()) ui.sf = {};  // a cleared search forgets its own fold clicks (ORCH-2063)
    liveWallRepaint();
  });
  document.addEventListener('click', e => {
    if (e.target.closest?.('[data-wall-retry]')) { window.LiveSessions?.refresh?.(); return; }
    if (e.target.closest?.('[data-wall-clear]')) {
      const ui = liveWallState();
      ui.f = '';
      ui.sf = {};  // a cleared search forgets its own fold clicks (ORCH-2063)
      const input = document.querySelector('main [data-wall-filter]');
      if (input) input.value = '';
      liveWallRepaint();
      input?.focus({preventScroll:true});
      return;
    }
    const fold = e.target.closest?.('[data-wall-fold]');
    if (fold) {
      const ui = liveWallState(), id = fold.dataset.wallFold;
      // during a search the click folds or opens what is on screen for this search only; the saved choice stays
      if (ui.f.trim()) ui.sf = {...ui.sf, [id]:fold.getAttribute('aria-expanded') === 'true'};
      else {
        if (ui.col[id]) delete ui.col[id]; else ui.col[id] = true;
        liveWallWrite(liveWallStore(), liveWallWs, ui);
      }
      liveWallRepaint();
      document.querySelector('main [data-wall-fold="' + id + '"]')?.focus({preventScroll:true});
      return;
    }
    const start = e.target.closest?.('[data-wall-start]');
    if (start) {
      if (start.getAttribute('aria-busy') === 'true' || typeof act !== 'function') return;
      start.setAttribute('aria-busy', 'true');
      Promise.resolve(act('run.start', {ticket:start.dataset.wallStart})).then(r => r?.ok ? window.LiveSessions?.refresh?.() : null)
        .finally(() => start.removeAttribute('aria-busy'));
      return;
    }
    const pin = e.target.closest?.('[data-wall-pin]');
    if (pin && window.LiveSessions) {
      const id = pin.dataset.wallPin;
      // the tile moves band, and the page is drawn again when orch answers: keep the keyboard on its pin button
      const keep = () => {
        const a = document.activeElement;
        if (!a || a === document.body || !a.isConnected || a.dataset?.wallPin === id) document.querySelector('main [data-wall-pin="' + id + '"]')?.focus({preventScroll:true});
      };
      liveWallBeforePin();
      const saved = window.LiveSessions.pin(id, pin.getAttribute('aria-pressed') !== 'true');
      keep();
      Promise.resolve(saved).then(() => requestAnimationFrame(keep));
      return;
    }
    const beside = e.target.closest?.('[data-wall-beside]');
    if (beside && window.LiveLayer) { window.LiveLayer.beside(beside.dataset.wallBeside); return; }
    const open = e.target.closest?.('[data-wall-open]');
    if (open && window.LiveLayer) window.LiveLayer.open(open.dataset.wallOpen, true);  // zoom: the session in the layer, the keyboard in its pane
  });
}
