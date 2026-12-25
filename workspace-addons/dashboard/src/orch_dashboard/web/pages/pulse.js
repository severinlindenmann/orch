'use strict';
// Pulse (#pulse, ORCH-4232; the owner picked C2 "Pulse" on ORCH-3984, 15 Dec): what happens in the workspace, live, as
// one trace per ticket like the lines of a heart monitor. On top one sentence of what happened since the person was
// last here (C3's headline), then Needs you (Home's rows: a plain question answers in one click with 5 s Undo, a
// costly one opens on Review first), the filter chips, Last 15 / 60 min / 3 h and Pause, and the traces: All helpers
// first, then each ticket with steps or files (a spike per step, a dot per file, the thin line under it the state of
// the ticket over time, an amber ring where it needs you); the quiet ones fold into one row; a click on a ticket opens
// its lines. Data: the workspace stream of ORCH-4231 (GET /api/activity?since=3h&follow=1, server-sent events,
// orch.feed/1). Nothing here writes, except an answer through Home's question rows.
const PULSE_NAME = 'Pulse';
const PULSE_MIN = 60000;
const PULSE_LAST = [[15, 'Last 15 min', '15 min'], [60, 'Last 60 min', '60 min'], [180, 'Last 3 h', '3 h']];
const PULSE_FILTERS = [['all', 'All'], ['needs', 'Needs you'], ['files', 'Files'], ['questions', 'Questions'], ['prs', 'Pull requests']];
const PULSE_ROWS = 8;           // tickets with steps or files drawn as traces; the rest say "N more"
const PULSE_NEEDS = 2;          // Needs you rows before "Show N more"
const PULSE_FOLD = 5 * PULSE_MIN;   // a helper's steps or files with less than this between them are one line
const PULSE_WORKING = 4 * PULSE_MIN; // a helper line this young: the ticket is working
const PULSE_KEEP = 3 * 60 * PULSE_MIN; // what the page holds (the widest time choice)
const PULSE_SEEN = 'orch.pulse.seen';  // when the person last looked at the page (this browser)
const pulseUi = {byId:new Map(), list:[], pending:[], paused:false, state:'idle', src:null, last:60, f:'all', open:null, sel:null,
  fold:false, needsAll:false, seen:null, since:null, timer:null, fresh:new Set(), drawn:0, failed:false};

// ---- the stream -----------------------------------------------------------------------------------------------
const pulseAt = e => { const t = Date.parse(e?.at); return Number.isNaN(t) ? null : t; };
function pulseAdd(e) {
  if (!e || typeof e.id !== 'string' || pulseUi.byId.has(e.id) || pulseAt(e) == null) return false;
  const x = {...e, t:pulseAt(e)};
  pulseUi.byId.set(e.id, x);
  const l = pulseUi.list;
  let i = l.length;
  while (i > 0 && l[i - 1].t > x.t) i--;  // nearly always at the end; a late line goes in its place
  l.splice(i, 0, x);
  return true;
}
function pulseTrim(now = Date.now()) {
  const cut = now - Math.max(PULSE_KEEP, now - (pulseUi.since || now));
  let n = 0;
  while (n < pulseUi.list.length && pulseUi.list[n].t < cut) pulseUi.byId.delete(pulseUi.list[n++].id);
  if (n) pulseUi.list.splice(0, n);
}
function pulseTake(e) {
  if (pulseUi.paused) { if (!pulseUi.byId.has(e?.id) && !pulseUi.pending.some(p => p.id === e?.id)) pulseUi.pending.push(e); return; }
  if (pulseAdd(e)) pulseUi.fresh.add(e.id);
}
function pulseConnect() {
  if (pulseUi.src || snapshot) return;
  if (typeof EventSource !== 'function') { pulseUi.state = 'offline'; return; }
  // a stream the server closed for good is opened again only by Try again (never on every draw)
  if (pulseUi.failed) { pulseUi.state = 'offline'; return; }
  // the since-you-left line needs what happened since the last look (at most a day), the traces the last 3 h
  const seen = pulseSeen(), back = seen ? Math.min(24 * 60, Math.max(180, Math.ceil((Date.now() - seen) / PULSE_MIN) + 1)) : 180;
  pulseUi.since = Date.now() - back * PULSE_MIN;
  pulseUi.state = 'loading';
  const src = new EventSource('/api/activity?since=' + back + 'm&follow=1');
  pulseUi.src = src;
  src.addEventListener('activity', m => { try { pulseTake(JSON.parse(m.data)); } catch (_) { return; } pulseUi.state = 'live'; pulseSoon(); });
  src.addEventListener('problem', () => { pulseUi.state = 'offline'; pulseSoon(); });
  src.onopen = () => { if (pulseUi.state !== 'live') { pulseUi.state = 'live'; pulseSoon(); } };
  src.onerror = () => { if (src.readyState === 2) { pulseUi.src = null; pulseUi.failed = true; } pulseUi.state = 'offline'; pulseSoon(); };
}
function pulseClose() {
  pulseUi.src?.close();
  pulseUi.src = null;
  clearInterval(pulseUi.timer); pulseUi.timer = null;
  // the next visit counts from this leave: the time kept for this stay is read again from what pulseLeave stored
  if (pulseUi.state !== 'idle') { pulseLeave(); pulseUi.seen = null; }
  pulseUi.state = 'idle';
}
let pulseDraw = 0;
function pulseSoon() {
  if (pulseDraw) return;
  // a burst of lines is drawn once; the page waits while a line is open, so nothing moves under the reader
  pulseDraw = setTimeout(() => { pulseDraw = 0; if (route().kind === 'pulse' && (!pulseUi.sel || pulseUi.state !== 'live')) render(); }, 250);
}
function pulseSeen() {
  if (pulseUi.seen != null) return pulseUi.seen;
  let v = null;
  try { v = Number(localStorage.getItem(PULSE_SEEN + ':' + (state?.workspace || ''))) || null; } catch (_) { v = null; }
  pulseUi.seen = v && v <= Date.now() ? v : 0;
  return pulseUi.seen;
}
function pulseLeave() {
  try { localStorage.setItem(PULSE_SEEN + ':' + (state?.workspace || ''), String(Date.now())); } catch (_) { /* private window */ }
}
globalThis.document?.addEventListener?.('visibilitychange', () => { if (document.hidden && route().kind === 'pulse') pulseLeave(); });
globalThis.addEventListener?.('pagehide', () => { if (pulseUi.state !== 'idle') pulseLeave(); });

// ---- what a line is -------------------------------------------------------------------------------------------
const pulseWho = e => e?.who?.kind === 'helper' ? 'helper' : e?.who?.kind === 'person' ? 'person' : 'orch';
// step / file: a helper's own work (a spike, a dot); upkeep: a small update; null: a line that matters
function pulseCls(e) {
  if (e.kind === 'step') return 'step';
  if (e.kind === 'file' && pulseWho(e) === 'helper') return 'file';
  if (e.kind === 'task' && e.data?.how === 'added') return 'upkeep';
  if (e.kind === 'helper') return 'upkeep';
  return null;
}
const pulseGroup = e => e.kind === 'file' ? 'files' : e.kind === 'question' ? 'questions' : e.kind === 'pull_request' || e.kind === 'test' ? 'prs' : 'other';
// a question still open now: the dashboard's own ticket list says so (the line is as old as when it was asked)
function pulseOpenQ(e) {
  if (e.kind !== 'question' || !e.data?.asked || !e.ticket?.id) return false;
  const t = typeof ticketOf === 'function' ? ticketOf(e.ticket.id) : null, q = array(t?.questions).find(x => x.id === e.data.q);
  return t ? !!q && (q.answer == null || q.answer === '') : !!e.data.open;
}
function pulseMatch(e, f) {
  if (f === 'all') return pulseCls(e) !== 'upkeep';
  if (f === 'needs') return pulseOpenQ(e);
  return pulseGroup(e) === f;
}
function pulseTier(x) {
  const e = x.fold ? x.events[x.events.length - 1] : x;
  if (!x.fold && pulseOpenQ(e)) return 'needs';
  if (pulseCls(e) === 'upkeep') return 'quiet';
  return pulseWho(e);
}
const PULSE_ICON = {step:'list', file:'file', helper:'spark', ticket:'ticket', state:'ticket', question:'comment', task:'check', test:'check', pull_request:'pull', phone:'note', signin:'note'};

// steps and files of one helper on one ticket become one line each (a run ends after 5 min of quiet or when someone
// says something that matters on that ticket); lines of the same ticket by the same one in a row become one row
function pulseFold(list) {
  const out = [], runs = {};
  for (const e of list) {
    const cls = pulseCls(e), tk = e.ticket?.id || '', who = e.who?.name || '';
    if (!cls) {
      if (pulseWho(e) !== 'orch') for (const k of Object.keys(runs)) if (k.startsWith(tk + '|')) delete runs[k];
      const prev = out[out.length - 1];
      if (prev && !pulseOpenQ(e) && (prev.ticket?.id || '') === tk && prev.who?.name === who && (prev.cls === 'group' || (!prev.fold && !pulseCls(prev) && !pulseOpenQ(prev)))) {
        if (prev.cls === 'group') { prev.events.push(e); prev.t = e.t; prev.kind = e.kind; }
        else out[out.length - 1] = {fold:true, cls:'group', id:'g-' + prev.id, kind:e.kind, who:e.who, ticket:e.ticket, t:e.t, t0:prev.t, events:[prev, e]};
        continue;
      }
      out.push(e);
      continue;
    }
    const key = tk + '|' + cls + '|' + (cls === 'upkeep' ? '' : who);
    let run = runs[key];
    if (run && e.t - run.t < PULSE_FOLD) {
      run.events.push(e); run.t = e.t;
      out.splice(out.indexOf(run), 1); out.push(run);
      continue;
    }
    run = runs[key] = {fold:true, id:'f-' + e.id, cls, kind:e.kind, who:e.who, ticket:e.ticket, t:e.t, t0:e.t, events:[e]};
    out.push(run);
  }
  return out.map(x => x.fold && x.events.length === 1 ? x.events[0] : x);
}
// the sentence of a line, as parts for UI.actRow ({b} is the bold name). The stream's text starts with who did it.
function pulseSay(x) {
  const one = e => {
    const name = e.who?.name || '', text = String(e.text || '');
    return name && text.startsWith(name + ' ') ? [{b:name}, text.slice(name.length)] : [text];
  };
  if (!x.fold && pulseCls(x) === 'file' && x.data?.name) return [{b:x.who?.name || 'A helper'}, ' wrote ' + x.data.name];
  if (!x.fold) return one(x);
  const n = x.events.length, last = x.events[n - 1], name = x.who?.name || 'A helper';
  const rest = e => { const p = one(e); return String(p.length > 1 ? p[1] : p[0]).trim(); };
  if (x.cls === 'step') return [{b:name}, ' worked through ' + n + ' steps, now: ' + rest(last)];
  if (x.cls === 'file') return [{b:name}, ' wrote ' + n + ' files, last ' + (last.data?.name || rest(last))];
  if (x.cls === 'group') return [...one(last), ' (+' + (n - 1) + ' before)'];
  return ['+' + n + ' small updates'];
}
const pulsePlain = x => pulseSay(x).map(p => typeof p === 'object' ? p.b : p).join('');

// ---- tickets and their states over time -----------------------------------------------------------------------
const PULSE_STATE = {open:'quiet', ready:'quiet', backlog:'quiet', active:'working', working:'working', waiting:'you', review:'review', done:'done', wontdo:'done'};
// the thin line under a trace: [[time, state], ...] per ticket, from the stream's state changes, questions and helper work
function pulseStates(list) {
  const by = {};
  const set = (k, t, to) => { if (!to || to === k.state) return; if (to === 'you') k.before = k.state === 'you' ? k.before : k.state; k.state = to; k.segs.push([t, to]); };
  for (const e of list) {
    const id = e.ticket?.id;
    if (!id) continue;
    const k = by[id] || (by[id] = {segs:[], state:null, work:0, before:null});
    if (k.state === 'working' && k.work && e.t - k.work > PULSE_FOLD) set(k, k.work + PULSE_FOLD, 'quiet');
    const helper = pulseWho(e) === 'helper' && (pulseCls(e) === 'step' || pulseCls(e) === 'file' || e.kind === 'helper');
    if (e.kind === 'state') set(k, e.t, PULSE_STATE[e.data?.to] || 'quiet');
    else if (e.kind === 'question' && e.data?.asked && e.needs_you) set(k, e.t, 'you');
    else if (e.kind === 'question' && !e.data?.asked && k.state === 'you') set(k, e.t, k.before || 'quiet');
    else if (helper && (!k.state || k.state === 'quiet')) set(k, e.t, 'working');
    if (helper) k.work = e.t;
  }
  const now = Date.now();
  for (const k of Object.values(by)) if (k.state === 'working' && now - k.work > PULSE_FOLD) set(k, k.work + PULSE_FOLD, 'quiet');
  return by;
}
// one entry per ticket with a line: its key, title, state now (needs / working / review / done / quiet)
function pulseTickets(list, needsIds, now = Date.now()) {
  const by = {};
  for (const e of list) {
    const id = e.ticket?.id;
    if (!id) continue;
    const t = by[id] || (by[id] = {id, key:e.ticket.key || '', title:e.ticket.title || '', status:e.ticket.state || '', last:0, lastReal:0, lastHelper:0});
    t.last = e.t;
    if (pulseCls(e) !== 'upkeep') t.lastReal = e.t;
    if (pulseWho(e) === 'helper') t.lastHelper = e.t;
    if (e.kind === 'state' && e.data?.to) t.status = e.data.to;
  }
  for (const t of Object.values(by)) {
    const known = typeof ticketOf === 'function' ? ticketOf(t.id) : null;
    if (known) { t.status = known.status || t.status; t.title = known.title || t.title; t.key = typeof known.key === 'string' ? known.key : t.key; }
    t.state = needsIds.has(t.id) ? 'needs' : now - t.lastHelper < PULSE_WORKING && ['active', 'working', ''].includes(t.status || '') ? 'working'
      : t.status === 'done' || t.status === 'wontdo' ? 'done' : t.status === 'review' ? 'review' : 'quiet';
  }
  return Object.values(by);
}

// ---- the since-you-left line (C3's headline): what needs you first, then what moved to Done, to Review, then the rest
function pulseSince(list, from, need, now = Date.now()) {
  const asks = need?.questions || 0, checks = need?.results || 0;
  const away = now - from, mins = Math.round(away / PULSE_MIN);
  const when = !pulseUi.seen ? 'In the last hour' : 'Since you left ' + (mins < 2 ? 'a moment ago' : mins < 60 ? mins + ' min ago' : mins < 24 * 60 ? Math.round(mins / 60) + ' h ago' : 'yesterday');
  const win = list.filter(e => e.t >= from), key = e => e.ticket?.key || e.ticket?.title || 'a ticket';
  const moved = to => [...new Map(win.filter(e => e.kind === 'state' && e.data?.to === to).map(e => [e.ticket?.id, key(e)])).values()];
  const parts = [];
  if (asks) parts.push(asks === 1 ? '1 question waits for you' : asks + ' questions wait for you');
  if (checks) parts.push(checks === 1 ? '1 result is ready to check' : checks + ' results are ready to check');
  const done = moved('done'), review = moved('review');
  const names = l => l.length <= 2 ? l.join(' and ') : l.length + ' tickets';
  if (review.length) parts.push(names(review) + ' moved to Review');
  if (done.length) parts.push(names(done) + (review.length ? ' to Done' : ' moved to Done'));
  const steps = win.filter(e => pulseCls(e) === 'step'), files = win.filter(e => pulseCls(e) === 'file');
  if (parts.length < 3 && (steps.length || files.length)) {
    const on = new Set([...steps, ...files].map(e => e.ticket?.id)).size;
    parts.push('helpers did ' + steps.length + (steps.length === 1 ? ' step' : ' steps') + (files.length ? ' and wrote ' + files.length + (files.length === 1 ? ' file' : ' files') : '') + ' on ' + on + (on === 1 ? ' ticket' : ' tickets'));
  }
  if (!parts.length) return {tone:'done', text:when + ': nothing happened.'};
  const s = parts.length === 1 ? parts[0] : parts.slice(0, -1).join(', ') + ' and ' + parts[parts.length - 1];
  return {tone:asks || checks ? 'needs' : 'done', text:when + ': ' + s + '.'};
}

// ---- the page -------------------------------------------------------------------------------------------------
// scope: '' = outside Spaces (the rows of the card), a space id = what waits in that Space's own Review (ORCH-4412)
function pulseNeedsItems(scope = '') {
  if (typeof needsToday !== 'function') return [];
  return array(needsToday(scope).askedItems).filter(i => i.question || (!i.start && !window.DashHelpers.workStopped(i)));
}
// ORCH-5456: the Spaces that wait ([{space, n}], pages/home.js): one row each under the card's own rows, as on Home,
// so the card never says "Nothing needs you now." while questions wait in a Space.
const pulseSpaces = () => typeof spacesWaiting === 'function' ? array(spacesWaiting()) : [];
function pulseNeedsCard(items, spaces = []) {
  const rows = [];
  for (const i of items) {
    if (!pulseUi.needsAll && rows.length >= PULSE_NEEDS) break;
    const fill = !rows.length;  // the page's one filled button: the first answer, as on Home
    const row = i.question ? needQuestionRow(i, fill) : needResultRow(i, fill);
    if (row) { row.id = 'pulse-need-' + (i.ticket || '') + '-' + (i.question || 'r'); rows.push(row); }
  }
  const rest = items.length - rows.length;
  const more = rest > 0 ? h('div', {className:'card-row', 'data-key':'pulse-needs-more'}, h('button', {type:'button', className:'btn ghost sm', 'data-pulse':'needs-all'}, 'Show ' + rest + ' more'))
    : pulseUi.needsAll && items.length > PULSE_NEEDS ? h('div', {className:'card-row', 'data-key':'pulse-needs-more'}, h('button', {type:'button', className:'btn ghost sm', 'data-pulse':'needs-few'}, 'Show fewer')) : null;
  const inSpaces = typeof spaceWaitRow === 'function' ? spaces.map(spaceWaitRow) : [];
  return h('section', {className:'card home-card', id:'pulse-needs', 'data-key':'pulse-needs', 'aria-label':'Needs you'},
    h('header', {className:'card-h'}, h('h2', {}, 'Needs you'), h('span', {className:'grow'}), h('span', {className:'meta', 'data-key':'pulse-needs-n'}, String(items.length + spaces.reduce((k, x) => k + x.n, 0)))),
    rows.length || inSpaces.length ? [rows, more, inSpaces] : h('div', {className:'card-row muted', 'data-key':'pulse-needs-none'}, 'Nothing needs you now.'));
}
function pulseTools(counts) {
  const chips = h('div', {className:'chip-row', role:'group', 'aria-label':'Show', 'data-key':'pulse-chips'},
    PULSE_FILTERS.map(([id, word]) => h('button', {type:'button', className:'chip-btn' + (pulseUi.f === id ? ' sel' : ''), 'aria-pressed':String(pulseUi.f === id), 'data-pulse':'filter', 'data-f':id, 'data-key':'pulse-f-' + id},
      word, h('span', {className:'n'}, String(counts[id] || 0)))));
  const seg = h('div', {className:'segmented', role:'group', 'aria-label':'Time shown', 'data-key':'pulse-last'},
    PULSE_LAST.map(([m, word, short]) => h('button', {type:'button', className:'btn', 'aria-pressed':String(pulseUi.last === m), 'data-pulse':'last', 'data-last':String(m), 'aria-label':word},
      h('span', {className:'wide-only'}, word), h('span', {className:'phone-only'}, short))));
  const n = pulseUi.pending.length;
  const pause = h('button', {type:'button', className:'btn outline sm', 'aria-pressed':String(pulseUi.paused), 'data-pulse':'pause', 'data-key':'pulse-pause'},
    iconEl(pulseUi.paused ? 'play' : 'pause'), pulseUi.paused ? 'Go on' + (n ? ' · ' + n + ' new' : '') : 'Pause');
  return h('div', {className:'list-tools pulse-tools', 'data-key':'pulse-tools'}, chips, h('span', {className:'grow'}), seg, pause);
}
const pulsePill = s => {
  const w = {needs:['Needs you', 'needs', 'needs'], working:['Working', 'working', 'working'], review:['Review', 'check', ''], done:['Done', 'done', 'done'], quiet:['Quiet', 'todo', '']}[s] || ['Quiet', 'todo', ''];
  return h('span', {className:'pill' + (w[2] ? ' ' + w[2] : '')}, window.UI?.statusIcon ? window.UI.statusIcon(w[1]) : null, w[0]);
};
const pulseNum = (n, one) => [h('b', {}, String(n)), ' ' + (n === 1 ? one : one + 's')];
const pulseSet = (node, k, v) => { node.style.setProperty(k, v); return node; };
function pulseRel(t) {
  const d = Date.now() - t;
  if (d < 45000) return 'now';
  if (d < 60 * PULSE_MIN) return Math.round(d / PULSE_MIN) + ' min ago';
  return Math.floor(d / (60 * PULSE_MIN)) + ' h ago';
}
const pulseExact = t => window.UI?.stamp ? window.UI.stamp(new Date(t).toISOString()) : new Date(t).toLocaleString();
const pulseClock = t => window.UI?.clock ? window.UI.clock(new Date(t).toISOString()) : new Date(t).toTimeString().slice(0, 5);
function pulseLine(x, o = {}) {
  const open = pulseOpenQ(x.fold ? x.events[x.events.length - 1] : x) && !x.fold;
  return window.UI.actRow({id:x.id, when:pulseRel(x.t), exact:pulseExact(x.t), icon:PULSE_ICON[x.fold && x.cls !== 'group' ? x.cls : x.kind] || 'note',
    tier:pulseTier(x), fold:!!x.fold && x.cls !== 'group', sel:pulseUi.sel === x.id, key:o.key ? x.ticket?.key : null, title:o.key ? x.ticket?.title : null, say:pulseSay(x),
    end:open ? [h('span', {className:'chip attn'}, 'Needs you')] : []});
}
// the traces' order: tickets with steps or files in the window first (one that only waits for an answer is in Needs
// you above already, so many of them never push the work going on now out of the shown rows), then needs you,
// working, the rest; the newest first
function pulseOrder(tickets, win) {
  const moving = new Set(win.filter(e => e.ticket?.id && (pulseCls(e) === 'step' || pulseCls(e) === 'file')).map(e => e.ticket.id));
  const rank = t => (moving.has(t.id) ? 0 : 3) + (t.state === 'needs' ? 0 : t.state === 'working' ? 1 : 2);
  return [...tickets].sort((a, b) => rank(a) - rank(b) || b.lastReal - a.lastReal);
}
function pulseMonitor(win, from, now, needsIds) {
  const span = now - from, live = pulseUi.state === 'live' && !pulseUi.paused;
  const all = pulseTickets(pulseUi.list, needsIds, now), states = pulseStates(pulseUi.list);
  const cnt = (id, c) => win.filter(e => e.ticket?.id === id && pulseCls(e) === c).length;
  const busy = t => cnt(t.id, 'step') || cnt(t.id, 'file') || t.state === 'working' || t.state === 'needs';
  const seen = all.filter(t => t.last >= from || t.state === 'working' || t.state === 'needs');
  const act = pulseOrder(seen.filter(busy), win);
  const shown = act.slice(0, PULSE_ROWS), quiet = seen.filter(t => !busy(t)).sort((a, b) => b.last - a.last);
  const step = (pulseUi.last === 15 ? 3 : pulseUi.last === 60 ? 10 : 30) * PULSE_MIN, ax = h('div', {className:'pulse-ax', 'aria-hidden':'true'});
  for (let t = Math.ceil(from / step) * step; t <= now; t += step) {
    const x = (t - from) / span * 100;
    if (x > 4 && x < 88) ax.append(pulseSet(h('span', {className:'pulse-tick'}, pulseClock(t)), '--x', x + '%'));
  }
  ax.append(h('span', {className:'pulse-now'}, 'now'));
  const lastWord = PULSE_LAST.find(l => l[0] === pulseUi.last)[1];
  const rows = [h('div', {className:'pulse-row is-head', 'data-key':'pulse-head'}, h('span', {className:'pulse-l meta'}, 'Ticket'), ax, h('span', {className:'pulse-r meta'}, lastWord))];
  const work = win.filter(e => pulseWho(e) === 'helper' && (pulseCls(e) === 'step' || pulseCls(e) === 'file'));
  const working = all.filter(t => t.state === 'working').length, wsteps = work.filter(e => pulseCls(e) === 'step'), wfiles = work.filter(e => pulseCls(e) === 'file');
  rows.push(h('div', {className:'pulse-row is-all' + (working ? ' is-working' : ''), 'data-key':'pulse-all'},
    h('div', {className:'pulse-l'}, h('span', {className:'pulse-k'}, h('b', {}, 'All helpers')), h('span', {className:'pulse-t'}, working ? working + (working === 1 ? ' helper working' : ' helpers working') : 'No helper is working')),
    window.UI.pulseTrace({from, to:now, many:true, steps:wsteps.map(e => e.t), files:wfiles.map(e => ({t:e.t, label:pulseClock(e.t) + ' ' + pulsePlain(e)})), beat:working > 0 && live}),
    h('span', {className:'pulse-r'}, h('span', {className:'pulse-n'}, pulseNum(wsteps.length, 'step'), ' · ', pulseNum(wfiles.length, 'file')),
      h('span', {className:'pulse-last'}, 'on ' + new Set(work.map(e => e.ticket?.id)).size + (new Set(work.map(e => e.ticket?.id)).size === 1 ? ' ticket' : ' tickets')))));
  const one = t => {
    const ev = win.filter(e => e.ticket?.id === t.id), open = pulseUi.open === t.id, label = [t.key, t.title].filter(Boolean).join(' · ');
    const items = pulseFold(ev).filter(x => !pulseCls(x) || x.cls === 'group');
    let lastX = -9;
    const marks = [];
    for (const it of items) {
      const tier = pulseTier(it), x = (it.t - from) / span * 100;
      if ((tier === 'orch' || tier === 'quiet') && x - lastX < 1.4) continue;
      lastX = x;
      const dim = it.fold ? !it.events.some(e => pulseMatch(e, pulseUi.f)) : !pulseMatch(it, pulseUi.f);
      marks.push({id:it.id, t:it.t, tier, dim, sel:pulseUi.sel === it.id, fresh:(it.fold ? it.events.some(e => pulseUi.fresh.has(e.id)) : pulseUi.fresh.has(it.id)),
        label:pulseClock(it.t) + ' ' + pulsePlain(it)});
    }
    const steps = cnt(t.id, 'step'), files = cnt(t.id, 'file'), lastLine = ev.filter(e => pulseCls(e) !== 'upkeep').pop();
    const need = t.state === 'needs';
    const right = need ? h('span', {className:'pulse-r'}, h('button', {type:'button', className:'pulse-go', 'data-pulse':'goto-needs', 'data-key':'pulse-go-' + t.id}, 'Needs you, see above'),
      lastLine ? h('span', {className:'pulse-last', title:pulsePlain(lastLine)}, pulsePlain(lastLine)) : null)
      : h('span', {className:'pulse-r'}, h('span', {className:'pulse-n'}, steps || files ? [pulseNum(steps, 'step'), ' · ', pulseNum(files, 'file')] : h('span', {className:'meta'}, 'No steps')),
        lastLine ? h('span', {className:'pulse-last', title:pulseExact(lastLine.t) + ' · ' + pulsePlain(lastLine)}, pulseRel(lastLine.t) + ': ' + pulsePlain(lastLine)) : null);
    const tr = window.UI.pulseTrace({from, to:now, steps:ev.filter(e => pulseCls(e) === 'step').map(e => e.t),
      files:ev.filter(e => pulseCls(e) === 'file').map(e => ({t:e.t, label:pulseClock(e.t) + ' file written: ' + (e.data?.name || pulsePlain(e))})),
      states:[[from, 'quiet'], ...(states[t.id]?.segs || [])], marks, beat:t.state === 'working' && live});
    tr.dataset.pulse = 'open'; tr.dataset.tk = t.id;
    const out = [h('div', {className:'pulse-row is-' + t.state + (open ? ' is-open' : ''), 'data-key':'pulse-row-' + t.id},
      h('button', {type:'button', className:'pulse-l', 'data-pulse':'open', 'data-tk':t.id, 'aria-expanded':String(open), title:label},
        h('span', {className:'pulse-k'}, h('span', {className:'key'}, t.key || 'Ticket'), pulsePill(t.state)), h('span', {className:'pulse-t'}, t.title)),
      tr, right)];
    if (open) {
      const lines = pulseFold(ev.filter(e => pulseMatch(e, pulseUi.f))).slice(-30).reverse();
      out.push(h('div', {className:'pulse-lines', 'data-key':'pulse-lines-' + t.id},
        lines.length ? h('ul', {className:'act-list no-tk'}, lines.map(x => pulseLine(x))) : h('p', {className:'pulse-none'}, 'No lines here.'),
        h('div', {className:'card-row'}, h('a', {className:'btn outline sm', href:'#ticket/' + encodeURIComponent(t.id), 'data-key':'pulse-open-ticket'}, 'Open ticket'),
          t.state === 'working' && typeof liveAddon === 'function' && liveAddon() ? h('a', {className:'btn ghost sm', href:'#addon/' + encodeURIComponent(liveAddon().name) + '/t/' + encodeURIComponent(t.id), 'data-key':'pulse-watch'}, 'Watch the helper') : null)));
    }
    return out;
  };
  for (const t of shown) rows.push(...one(t));
  const hidden = act.length - shown.length;
  if (quiet.length) {
    rows.push(h('button', {type:'button', className:'pulse-fold', 'data-pulse':'fold', 'aria-expanded':String(pulseUi.fold), 'data-key':'pulse-fold'},
      h('b', {}, quiet.length + (quiet.length === 1 ? ' ticket' : ' tickets')), ' with only small updates', window.UI.chevron ? window.UI.chevron() : null));
    if (pulseUi.fold) for (const t of quiet) rows.push(...one(t));
  }
  if (!shown.length && !quiet.length) rows.push(h('p', {className:'pulse-none', 'data-key':'pulse-none'}, 'No ticket had a line in the ' + lastWord.toLowerCase() + '. ',
    pulseUi.last < 180 ? h('button', {type:'button', className:'btn ghost sm', 'data-pulse':'last', 'data-last':'180'}, 'Show the last 3 h') : null));
  const note = 'The thin line under a trace shows the state of the ticket over time. Click a ticket or a mark to read its lines.' + (hidden > 0 ? ' ' + hidden + (hidden === 1 ? ' more ticket with steps is' : ' more tickets with steps are') + ' not shown.' : '');
  return h('section', {className:'card', 'aria-label':'One trace per ticket', 'data-key':'pulse-mon'}, h('div', {className:'pulse'}, rows), window.UI.pulseLegend({note}));
}
function pulseCounts(win, needsN) {
  const c = {all:0, needs:needsN, files:0, questions:0, prs:0};
  for (const e of win) {
    if (pulseCls(e) === 'upkeep') continue;
    c.all++;
    const g = pulseGroup(e);
    if (g in c && g !== 'needs') c[g]++;
  }
  return c;
}
function pulsePage() {
  pulseConnect();
  if (!pulseUi.timer) pulseUi.timer = setInterval(() => { if (route().kind === 'pulse' && !document.hidden && !pulseUi.sel && !pulseUi.paused) render(); else if (route().kind !== 'pulse') pulseClose(); }, 4000);
  const now = Date.now(), from = now - pulseUi.last * PULSE_MIN;
  pulseTrim(now);
  const win = pulseUi.list.filter(e => e.t >= from && e.t <= now + 60000);
  // a ticket that asks in a Space is "Needs you" in the traces too; its question waits in that Space's Review
  const needs = pulseNeedsItems(), spaces = pulseSpaces(), asks = [...needs, ...spaces.flatMap(x => pulseNeedsItems(x.space.id))], needsIds = new Set(asks.map(i => i.ticket));
  const head = heading(PULSE_NAME, 'What happens in your workspace, live.', {});
  if (snapshot) return fragment(head, window.UI.pageNotice({what:'Not in a shared copy.', still:'Open the dashboard of this workspace to see what happens live.'}));
  const notice = pulseUi.state === 'offline' ? window.UI.pageNotice({what:'Not live.', still:'Trying again… Your tickets and helpers keep working.',
    action:h('button', {type:'button', className:'btn primary sm', 'data-pulse':'retry', 'data-key':'pulse-retry'}, 'Try again')}) : null;
  if (pulseUi.state === 'loading' && !pulseUi.list.length) return fragment(head, notice, window.UI.state({kind:'loading'}));
  const since = pulseSince(pulseUi.list, pulseSeen() || now - 60 * PULSE_MIN, {questions:asks.filter(i => i.question).length, results:asks.filter(i => !i.question).length}, now);
  const sinceLine = h('p', {className:'since-line', 'data-key':'pulse-since', role:'status'}, window.UI.statusIcon(since.tone), h('span', {}, since.text));
  if (!pulseUi.list.length && !asks.length && !spaces.length && pulseUi.state === 'live') {
    return fragment(head, sinceLine, window.UI.pageEmpty({title:'All quiet', text:'No helper worked in the last 3 hours and nothing waits for you. New lines show up here by themselves.', dataKey:'pulse-empty'}));
  }
  pulseUi.fresh.clear();
  return fragment(head, notice, sinceLine, pulseNeedsCard(needs, spaces), pulseTools(pulseCounts(win, asks.length)), pulseMonitor(win, from, now, needsIds));
}
// The mark a tap means: marks closer together than a finger is wide lie over each other, so the nearest one counts,
// not the one drawn on top (ORCH-5731). A key press has no place: the mark that has the focus.
function pulseMarkAt(ev) {
  let best = ev.target.closest('.pulse-mark');
  if (!best || !ev.detail) return best;
  const off = m => { const r = m.getBoundingClientRect(); return Math.abs(r.left + r.width / 2 - ev.clientX); };
  for (const m of best.parentElement.querySelectorAll('.pulse-mark')) if (off(m) < off(best)) best = m;
  return best;
}
// one click handler for the page (the page is drawn again often; a node's own listener would be lost)
globalThis.document?.addEventListener?.('click', ev => {
  const b = ev.target.closest?.('[data-pulse]');
  if (!b || route().kind !== 'pulse') return;
  const what = b.dataset.pulse;
  if (what === 'filter') pulseUi.f = b.dataset.f;
  else if (what === 'last') pulseUi.last = Number(b.dataset.last) || 60;
  else if (what === 'pause') {
    pulseUi.paused = !pulseUi.paused;
    if (!pulseUi.paused) { for (const e of pulseUi.pending) pulseTake(e); pulseUi.pending = []; }
  } else if (what === 'fold') pulseUi.fold = !pulseUi.fold;
  else if (what === 'needs-all') pulseUi.needsAll = true;
  else if (what === 'needs-few') pulseUi.needsAll = false;
  else if (what === 'goto-needs') { pulseUi.needsAll = true; render(); document.getElementById('pulse-needs')?.scrollIntoView({block:'start', behavior:matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'}); return; }
  else if (what === 'retry') { pulseUi.src?.close(); pulseUi.src = null; pulseUi.failed = false; pulseConnect(); }
  else if (what === 'open') {
    const mark = pulseMarkAt(ev);
    if (mark) { pulseUi.open = b.dataset.tk; pulseUi.sel = mark.dataset.id; }
    else { pulseUi.open = pulseUi.open === b.dataset.tk ? null : b.dataset.tk; pulseUi.sel = null; }
  } else return;
  render();
});
globalThis.addEventListener?.('keydown', ev => { if (ev.key === 'Escape' && !ev.defaultPrevented && !ev.target?.closest?.('input, textarea, select, [contenteditable]') && route().kind === 'pulse' && (pulseUi.sel || pulseUi.open) && !document.querySelector('dialog[open]')) { pulseUi.sel = null; pulseUi.open = null; render(); } });
