'use strict';
// Tickets list, tree and board. Filter preferences last only for this page session.
const expanded = new Set();
const treeExpanded = new Set(), treeSeen = new Set(), treeAll = new Set(), ticketTabs = new Map();
let ticketSearch = '', ticketMine = false, ticketPerson = '', ticketGroup = '';
// O-14 D (ORCH-2439): "Top tickets only", off until the person turns it on: the list and the Board show the tickets
// that are part of no other ticket (epics, releases and tickets that stand alone). On the address as top=1.
// Improved 28 Nov (owner: "should be a ticker"): a labelled switch at the end of the view row, with the number it hides;
// the last choice is kept for the person in this browser (an address without top= uses it, as the layout does).
let ticketTop = false;
// ORCH-4223 (Spaces 2, draft D2 the owner approved): tickets that live in an open Space are left out of the List, the
// Board and the Calendar until the person ticks "Space tickets" in the Show menu; a Space ticket that needs the person
// stays out too (ORCH-4412: the Space's Review is its place). Kept per person in this browser like Top tickets only; on the address as spaces=1.
let ticketSpaces = false;
// ORCH-2581 (owner picked draft B, 30 Nov): two places at the top of the page. Work (default) is every ticket that gets
// finished; Ongoing holds the tickets that never finish: the ones that repeat by themselves and the ones a person marked
// Keep open. A ticket of Ongoing that needs the person still shows in Work's Needs you. On the address as shelf=ongoing.
let ticketShelf = '';
// ORCH-1081: the Calendar layout shows a month or a week; calDay is a day in it ('' = today).
let calMode = 'month', calDay = '';
// Saved views live on the address: #tickets?view=needs-you|working|built|todo|waiting|quiet|backlog|done-week.
// ORCH-4985 (owner picked A on ORCH-4961): the chips follow the work and each says how many tickets it shows.
const TICKET_VIEWS = [['', 'All'], ['needs-you', 'Needs you'], ['working', 'Being built'], ['built', 'Built, waits for the merge'], ['todo', 'Not started'], ['waiting', 'Waiting'], ['quiet', 'Quiet for a week'], ['backlog', 'Backlog'], ['done-week', 'Done this week']];
// Views reached only by a link (Home's "All finished today" and "Blocked now"): a chip only while one is open.
const LINK_VIEWS = [['done-today', 'Finished today'], ['stuck', 'Blocked'], ['this-week', 'This week']];
function savedView() {
  const full = typeof location === 'object' ? String(location.hash || '') : '', at = full.indexOf('?');
  const view = at < 0 ? '' : new URLSearchParams(full.slice(at + 1)).get('view') || '';
  return [...TICKET_VIEWS, ...LINK_VIEWS].some(([id]) => id && id === view) ? view : '';
}
// The address also holds the search words and the board: #tickets?view=working&q=invoice&layout=board.
// The calendar adds its week view and shown day: #tickets?layout=calendar&cal=week&day=2026-11-16.
// ticketAddress builds it from the shown state (one place), syncTicketAddress adopts it when it was changed from outside (reload, Back, a shared link).
function ticketAddress(over = {}) {
  const view = 'view' in over ? over.view : savedView(), q = 'q' in over ? over.q : String(ticketSearch).trim(), layout = 'layout' in over ? over.layout : ticketView;
  const who = 'who' in over ? over.who : ticketPerson, part = 'part' in over ? over.part : ticketGroup, mode = 'cal' in over ? over.cal : calMode, day = 'day' in over ? over.day : calDay;
  const top = 'top' in over ? over.top : ticketTop, shelf = 'shelf' in over ? over.shelf : ticketShelf, spaces = 'spaces' in over ? over.spaces : ticketSpaces;
  const p = new URLSearchParams();
  if (['ongoing', 'queue', 'pinned'].includes(shelf)) p.set('shelf', shelf);
  if (view) p.set('view', view);
  if (q) p.set('q', q);
  if (who) p.set('who', who);
  if (part) p.set('part', part);
  if (top) p.set('top', '1');
  if (spaces) p.set('spaces', '1');
  // the list is the default and stays off the address, unless this browser keeps another layout: then a reload of
  // the list would show that one (ORCH-2883)
  if (layout === 'board' || layout === 'calendar' || (layout === 'list' && listNotStored())) p.set('layout', layout);
  if (layout === 'calendar' && mode === 'week') p.set('cal', 'week');
  if (layout === 'calendar' && day) p.set('day', day);
  const text = p.toString();
  return '#tickets' + (text ? '?' + text : '');
}
let ticketAddressKey = null;
function writeTicketAddress() {
  const next = ticketAddress();
  if (typeof history === 'object' && location.hash !== next && (location.hash || '#home').split('?')[0] === '#tickets') history.replaceState(null, '', next);
  ticketAddressKey = ticketAddressPart();  // after the write, so Back to the old address is seen as a change
}
function ticketAddressPart() {
  const full = typeof location === 'object' ? String(location.hash || '') : '', at = full.indexOf('?'), p = new URLSearchParams(at < 0 ? '' : full.slice(at + 1));
  const layout = ['board', 'calendar', 'list'].includes(p.get('layout')) ? p.get('layout') : '';
  return (p.get('q') || '') + '|' + (p.get('who') || '') + '|' + (p.get('part') || '') + '|' + (p.get('top') === '1' ? 'top' : '') + '|' + (p.get('spaces') || '') + '|' + (['ongoing', 'queue', 'pinned'].includes(p.get('shelf')) ? p.get('shelf') : '') + '|' + layout + (layout === 'calendar' ? '|' + (p.get('cal') || '') + '|' + (p.get('day') || '') : '');
}
function syncTicketAddress() {
  const key = ticketAddressPart();
  if (key === ticketAddressKey) return;
  ticketAddressKey = key;
  const full = String(location.hash || ''), at = full.indexOf('?'), p = new URLSearchParams(at < 0 ? '' : full.slice(at + 1));
  if (ticketSearch !== (p.get('q') || '')) { ticketSearch = p.get('q') || ''; searchFolds.clear(); }
  ticketPerson = p.get('who') || '';
  ticketGroup = p.get('part') || '';
  ticketTop = p.has('top') ? p.get('top') === '1' : storedTop();
  ticketSpaces = p.has('spaces') ? p.get('spaces') === '1' : storedSpaces();
  ticketShelf = ['ongoing', 'queue', 'pinned'].includes(p.get('shelf')) ? p.get('shelf') : '';
  if (['board', 'calendar', 'list'].includes(p.get('layout'))) ticketView = p.get('layout');
  else if (at < 0 || !p.has('layout')) { try { ticketView = storedTicketView(); } catch (_) { ticketView = 'list'; } }
  calMode = p.get('cal') === 'week' ? 'week' : 'month';
  calDay = window.DashHelpers?.calendar ? window.DashHelpers.calendar.okDay(p.get('day')) : '';  // an impossible day (2026-02-30) means today
}
const listNotStored = () => { try { return storedTicketView() !== 'list'; } catch (_) { return false; } };
// The layout last picked on this computer: list, board or calendar.
function storedTicketView() { const v = localStorage.getItem('orch.tickets.view'); return v === 'board' || v === 'calendar' ? v : 'list'; }
// O-14: Top tickets only, kept per person (the picked name) in this browser.
const topStoreKey = () => 'orch.tickets.top' + (typeof state === 'object' && typeof state?.who === 'string' && state.who ? ':' + String(state.who).toLowerCase() : '');
function storedTop() { try { return localStorage.getItem(topStoreKey()) === '1'; } catch (_) { return false; } }
function storeTop(on) { try { localStorage.setItem(topStoreKey(), on ? '1' : '0'); } catch (_) { /* fine without storage */ } }
// ORCH-4223: Space tickets shown or not, kept the same way (hidden until the person ticks them).
const spacesStoreKey = () => topStoreKey().replace('orch.tickets.top', 'orch.tickets.spaces');
function storedSpaces() { try { return localStorage.getItem(spacesStoreKey()) === '1'; } catch (_) { return false; } }
function storeSpaces(on) { try { localStorage.setItem(spacesStoreKey(), on ? '1' : '0'); } catch (_) { /* fine without storage */ } }
// ORCH-523: with 10,000 tickets the page can neither hold nor draw every ticket. /api/state carries the open and
// recently finished ones (ORCH-522); /api/tickets brings older finished tickets a page at a time and searches every
// ticket on the server. Each group and lane draws its first rows and the next ones when its end scrolls into view.
// ORCH-2271: a list group draws its first LIST_FIRST rows (a screen shows about a dozen); its end then brings ROWS_STEP
// more as it nears the view. Six open groups of 50 rows were 11,000 elements and kept the list at 2 s at 10,000 tickets.
const ROWS_STEP = 50, LANE_STEP = 30, LIST_FIRST = 20, rowsCap = new Map(), moreHandlers = new Map();
const capOf = (key, step = ROWS_STEP) => rowsCap.get(key) || (key.startsWith('list-') ? LIST_FIRST : step);
const finished = {key:null, rows:new Map(), next:0, total:null, busy:false, end:false, failed:false};
const hits = {key:null, want:null, rows:[], next:null, total:0, busy:false, timer:null};
const pagingOn = () => !snapshot && typeof fetch === 'function';
function filterParams() { const p = {}; if (ticketPerson) p.who = ticketPerson; if (ticketMine) p.mine = '1'; if (ticketGroup) p.group = ticketGroup; return p; }
async function fetchTickets(params) {
  const r = await fetch('/api/tickets?' + new URLSearchParams(params), {credentials:'same-origin'});
  if (!r.ok) throw new Error('tickets ' + r.status);
  return r.json();
}
// The next page of finished tickets for the shown filters (newest finished first); rows already in the state win.
// A page that did not load is not fetched again by itself (`again`: the person's Try again).
function loadFinished(again = false) {
  if (!pagingOn()) return;
  const key = JSON.stringify(filterParams());
  if (finished.key !== key) Object.assign(finished, {key, rows:new Map(), next:0, total:null, end:false, failed:false});
  if (finished.busy || finished.end || (finished.failed && again !== true)) return;
  finished.busy = true; finished.failed = false;
  fetchTickets({...filterParams(), status:'done', offset:finished.next, limit:ROWS_STEP}).then(out => {
    if (finished.key !== key) return;
    const items = array(out.items);
    for (const t of items) finished.rows.set(t.id, t);
    finished.total = Number(out.total) || 0; finished.next += items.length; finished.end = out.next == null || !items.length;
  }).catch(() => { if (finished.key === key) finished.failed = true; }).finally(() => { finished.busy = false; render(); });
}
const finishedHere = () => finished.key === JSON.stringify(filterParams());
// How many finished tickets there are for the shown filters: the server's count, else the state's (no filter), else null.
function finishedTotal() {
  if (finishedHere() && finished.total != null) return finished.total;
  const n = state?.ticket_counts?.by_status?.done;
  return !ticketPerson && !ticketMine && !ticketGroup && Number.isFinite(n) ? n : null;
}
function moreFinished(loaded) {
  if (!pagingOn() || savedView() || String(ticketSearch).trim()) return false;
  if (finishedHere() && finished.end) return false;
  const total = finishedTotal();
  return total == null ? !finishedHere() : total > loaded;
}
function pageRows() {
  const own = tickets();
  if (!finished.rows.size || !finishedHere()) return own;
  const have = new Set(own.map(t => t.id));
  return [...own, ...[...finished.rows.values()].filter(t => !have.has(t.id))];
}
// A typed search runs on the server over every ticket (ORCH-523); until its answer arrives the page filters what it holds.
function searchKey() { const q = String(ticketSearch).trim(); return q ? JSON.stringify([q, filterParams()]) : ''; }
const searchServed = () => !!hits.key && hits.key === searchKey();
function wantSearch() {
  const key = searchKey();
  if (!pagingOn() || hits.want === key) return;
  hits.want = key; hits.fails = 0; clearTimeout(hits.timer);
  if (!key) return;
  hits.timer = setTimeout(() => searchPage(key, 0), 250);
}
const SEARCH_RETRIES = 2, SEARCH_RETRY_MS = 5000;
function searchPage(key, offset) {
  if (offset && hits.busy) return;
  hits.busy = true;
  const [q, params] = JSON.parse(key);
  fetchTickets({...params, q, offset, limit:ROWS_STEP}).then(out => {
    if (hits.want !== key) return;
    hits.rows = offset ? [...hits.rows, ...array(out.items)] : array(out.items);
    hits.key = key; hits.next = out.next ?? null; hits.total = Number(out.total) || 0;
  }).catch(() => {
    // A search the server could not answer is asked again twice, each after a pause, then no more until the words or
    // the filters change: forgetting what was asked made every draw ask again, three times a second, for good.
    if (hits.want !== key || offset || (hits.fails = (hits.fails || 0) + 1) > SEARCH_RETRIES) return;
    clearTimeout(hits.timer);
    hits.timer = setTimeout(() => { if (hits.want === key) searchPage(key, 0); }, SEARCH_RETRY_MS);
  }).finally(() => {
    if (searchKey() !== key) return;
    hits.busy = false; render();
  });
}
// The mark at the end of a cut group: drawn as "Loading more…", it shows the next rows (or fetches them) once seen.
function moreMark(key, hidden, fetchMore, step = ROWS_STEP) {
  moreHandlers.set(key, () => { if (hidden > 0) { rowsCap.set(key, capOf(key, step) + step); render(); } else if (fetchMore) fetchMore(); });
  // older finished tickets did not load: say so where they would be, with one Try again (R7.2, R8.4)
  if (hidden <= 0 && fetchMore === loadFinished && finished.failed && finishedHere()) {
    const again = h('button', {type:'button', className:'btn outline sm', 'data-key':'more-again-' + key}, 'Try again');
    again.onclick = () => { loadFinished(true); render(); };
    return h('p', {className:'meta load-more', role:'alert', 'data-key':'more-failed-' + key}, 'Older finished tickets did not load. ', again);
  }
  return h('p', {className:'meta load-more', role:'status', 'data-more':key, 'data-key':'more-' + key}, 'Loading more…');
}
let moreWatch = null;
function armLoadMore(root) {
  if (!root || typeof IntersectionObserver !== 'function') return;
  moreWatch ||= new IntersectionObserver(entries => { for (const e of entries) if (e.isIntersecting) moreHandlers.get(e.target.dataset.more)?.(); }, {rootMargin:'400px 0px'});
  moreWatch.disconnect();
  root.querySelectorAll('[data-more]').forEach(el => moreWatch.observe(el));
}
const changesPending = t => t?.bring_back?.state === 'waiting';
function inView(t, view, nowMs = Date.now()) {
  const status = window.DashHelpers.columnOf(shown(t).status);
  // ORCH-236: exactly what the one Needs you number counts (open questions and results to check), so the header and the
  // filter agree; changes waiting to be added show on Home and on the card, not here.
  // ORCH-1687: the same tickets Home's Needs you counts (a helper that could not start too), not a list of its own
  if (view === 'needs-you') return !FINISHED.includes(status) && ((questions(t).length > 0 && !parkedAsk(t)) || (status === 'review' && !mergeHolds(t)) || (typeof needsYouTicketIds === 'function' && needsYouTicketIds().has(t.id)));
  if (view === 'working') return ticketGroupOf(t) === 'active';
  if (view === 'built') return ticketGroupOf(t) === 'built';
  if (view === 'todo') return ticketGroupOf(t) === 'ready';
  if (view === 'quiet') return t.quiet_week === true && !['done', 'open'].includes(status);
  if (view === 'this-week') return window.DashHelpers.inThisWeek(t, status, nowMs);
  if (view === 'stuck') return isStuck(t);
  if (view === 'waiting') return ticketWaitsOnly(t) || status === 'blocked';  // the Waiting lane: no question for a person, it waits for a time, a ticket or the outside
  if (view === 'backlog') return status === 'open';
  if (view === 'done-today') { const at = new Date(window.DashHelpers.doneAt(t)); return status === 'done' && at.toDateString() === new Date(nowMs).toDateString(); }
  if (view === 'done-week') { const at = Date.parse(window.DashHelpers.doneAt(t)); return status === 'done' && (!Number.isFinite(at) || nowMs - at <= 7 * 86400000); }
  return true;
}
// ORCH-189: Stuck = the core's rule (old question, no news for a day, past due) or a stuck helper.
function isStuck(t) {
  if (window.DashHelpers.columnOf(shown(t).status) === 'done') return false;
  return !!t.stuck || window.DashHelpers.helperState(state?.runs?.[t.id], t)?.state === 'stuck';
}
// ORCH-1716: one person, one entry. Owners are typed by hand and by helpers, so "Severin", "severin", the computer's
// login ("lume") and the placeholder "owner" all mean the person using this dashboard (state.who). The same rule as
// owner_key in ticketpages.py, so the server's search finds the same tickets.
function ownerKey(owner, me = typeof state?.who === 'string' ? state.who : '', login = typeof state?.login === 'string' ? state.login : '') {
  const low = v => String(v || '').trim().toLowerCase().replace(/^[a-z]+:/, '').trim(), o = low(owner), m = low(me);
  return m && (o === m || o === 'owner' || (low(login) && o === low(login))) ? m : o;
}
function filterTickets(items, query, mine, me = '', person = '', view = '', group = '') {
  const needle = String(query || '').trim().toLowerCase(), who = person ? ownerKey(person, me) : '';
  return items.filter(t => (!mine || (me ? String(t.owner || '') === me : !String(t.owner || '').startsWith('agent:'))) &&
    (!who || ownerKey(t.owner, me) === who) && (!group || t.id === group || t.parent === group) && (!view || inView(t, view)) &&
    (!needle || keyMatch(t, needle) || wordMatch(t, needle)));
}
// ORCH-5782: people remember what came out, not the title. The same words as search_text in orch/ticketsearch.py: the
// result and what a task's evidence says too, but no command line, path or link (only a note's ref is words). Evidence
// is full of numbers: there only the whole number counts (58, not 358).
function wordMatch(t, needle) {
  const number = /^#?\d+$/.test(needle), list = v => Array.isArray(v) ? v.filter(Boolean) : [], tasks = list(t.checklist);
  const has = v => typeof v === 'string' && v.toLowerCase().includes(needle);
  if ([number ? '' : t.key, t.title, t.owner, t.note, t.description, t.summary].some(has) || Object.values(t.outcome || {}).some(has) || tasks.some(c => has(c.text))) return true;
  const proof = number ? v => has(v) && new RegExp('(^|\\D)' + needle + '(?!\\d)').test(v) : has;
  return tasks.some(c => list(c.evidence).some(e => proof(e.title) || proof(e.summary) || proof(e.text) || (e.type === 'note' && proof(e.ref))));
}
// ORCH-58: "58" or "ORCH-58" finds that ticket by its number (exact, so 58 is not ORCH-158); words search the text.
// ORCH-236: the key typed without its dash ("orch58", "orch 58") finds it too.
function keyMatch(t, needle) {
  const key = String(t.key || '').toLowerCase(), digits = needle.replace(/^#/, ''), flat = v => v.replace(/[\s-]+/g, '');
  return !!key && (/^\d+$/.test(digits) ? key.split('-').pop() === String(Number(digits)) : key === needle || flat(key) === flat(needle));
}
// O-14 D: the tickets that are part of no other ticket. The family is read from every ticket the page holds, so a
// sub-ticket never counts as a top ticket only because its parent is filtered away.
function topTickets(items) { const parent = familyOf().parent; return items.filter(t => !parent.has(t.id)); }
const topOnly = items => ticketTop ? topTickets(items) : items;
// ORCH-4223: the open Space a ticket lives in (state.spaces: id, name, icon), or null. A finished Space hides nothing.
let spaceRead = null, spaceById = new Map();
function spaceOf(t) {
  const list = Array.isArray(state?.spaces) ? state.spaces : [];
  if (spaceRead !== list) { spaceRead = list; spaceById = new Map(list.filter(s => s && s.id && !s.finished).map(s => [s.id, s])); }
  return t && typeof t.space === 'string' && t.space ? spaceById.get(t.space) || null : null;
}
// A Space ticket the Show menu leaves out: in an open Space, also when it needs the person (ORCH-4412: its questions
// wait in that Space's own Review).
const spaceHides = t => !!spaceOf(t);
const spaceOnly = items => ticketSpaces ? items : items.filter(t => !spaceHides(t));
// The small chip after a Space ticket's title: the Space's icon and name (kit .space-chip). `tight` (a month cell of
// the Calendar): the icon alone when the Space has one, the name in its tooltip.
function spaceChip(t, tight = false) {
  const sp = spaceOf(t);
  if (!sp) return null;
  const nm = clean(sp.name), iconOnly = tight && !!sp.icon;
  return h('span', {className:'space-chip', title:'In the Space ' + nm, 'data-key':'space-chip-' + t.id}, sp.icon ? h('span', {'aria-hidden':'true'}, sp.icon) : null,
    iconOnly ? null : boardShort(nm, 16), h('span', {className:'sr-only'}, (iconOnly ? ' In the Space ' + nm : ' Space')));
}
const spaceWord = t => { const sp = spaceOf(t); return sp ? (sp.icon ? sp.icon + ' ' : '') + boardShort(clean(sp.name), 16) : ''; };
// What is inside a top ticket, all levels: "12 sub-tickets · 3 need you" ('' with none, and while the filter is off:
// the list then shows them indented under it).
function partsWords(t) {
  if (!ticketTop) return '';
  const ids = boardFamily(t); ids.delete(t.id);
  if (!ids.size) return '';
  const inside = tickets().filter(x => ids.has(x.id)), need = inside.filter(x => inView(x, 'needs-you')).length;
  const kind = t.release || t.epic ? (inside.length === 1 ? ' ticket' : ' tickets') : inside.length === 1 ? ' sub-ticket' : ' sub-tickets';
  return inside.length + kind + (need ? ' · ' + need + (need === 1 ? ' needs you' : ' need you') : '');
}
const partsLine = t => { const words = partsWords(t); return words ? h('p', {className:'meta ticket-sub', 'data-key':'parts-line-' + t.id}, words) : null; };
// The parent of a sub-ticket shown without it (the parent sits in another status group, or is filtered away).
function partOfWords(t) {
  const parent = familyOf().parent.get(t.id) || boardParent(tickets(), t);
  return parent ? 'Part of ' + boardShort(parent.title, 32) : '';
}
function partOfTag(t) {
  const words = partOfWords(t), parent = familyOf().parent.get(t.id) || boardParent(tickets(), t);
  return words ? h('span', {className:'meta nowrap', title:'Part of ' + clean(parent.title), 'data-key':'part-of-' + t.id}, words) : null;
}
function boardChildren(all, t) {
  return window.DashHelpers.childrenOf ? window.DashHelpers.childrenOf(all, t) : all.filter(child => child.id !== t.id && child.parent && (child.parent === t.id || child.parent === t.key));
}
function boardParent(all, t) {
  return window.DashHelpers.parentOf ? window.DashHelpers.parentOf(all, t) : all.find(parent => parent.id !== t.id && t.parent && (parent.id === t.parent || parent.key === t.parent));
}
function ticketParents(items) {  // boardParent for every ticket, with maps (ORCH-523: thousands of rows)
  const byId = new Map(), byKey = new Map(), holder = new Map();
  for (const t of items) { if (!byId.has(t.id)) byId.set(t.id, t); if (t.key && !byKey.has(String(t.key).toLowerCase())) byKey.set(String(t.key).toLowerCase(), t); }
  // like boardParent: the children lists count only with the shared helper (DashHelpers.parentOf)
  if (window.DashHelpers?.parentOf) for (const t of items) for (const c of Array.isArray(t.children) ? t.children : []) if (!holder.has(c)) holder.set(c, t);
  return items.map(t => {
    const named = t.parent ? byId.get(t.parent) || byKey.get(String(t.parent).toLowerCase()) : null;
    const parent = named && named.id !== t.id ? named : holder.get(t.id);
    return parent && parent.id !== t.id ? {...t, parent:parent.id} : t;
  });
}
// ORCH-62: a waiting ticket without an open question only waits (for another ticket, a time or the outside): its own
// group, never Needs you, and not counted as Needs you.
// ORCH-1687: a ticket whose helper could not start needs the person (Try again): it is in Needs you, as Home counts it
// Report r-1130-1253-ws: a parked ticket (ORCH-2431: it waits on a time, a ticket or the outside) asks nothing now, even
// with a question open: it waits, as Home, Review and the one Needs you number (state.counts) say.
// ORCH-5633: a ticket in Backlog is parked too (parked.py): its question gives no Needs you filter row, lane or word.
const countedNeeds = () => { const ids = state?.counts?.needs_you?.tickets; return Array.isArray(ids) ? new Set(ids) : null; };
const PARK_KINDS = ['time', 'ticket', 'external'], FINISHED = ['done', 'dropped', 'superseded'];  // finished asks nothing (counts.OPEN_DONE)
const parkedAsk = t => { const ids = countedNeeds(), w = t.waiting_on, col = window.DashHelpers.columnOf(shown(t).status); return !!ids && !ids.has(t.id) && (col === 'open' || (col === 'waiting' && PARK_KINDS.includes(w?.kind) && w?.start !== true)); };
const ticketWaitsOnly = t => window.DashHelpers.columnOf(shown(t).status) === 'waiting' && (!questions(t).length || parkedAsk(t)) && t.waiting_on?.start !== true;
// ORCH-4985: the group a ticket stands in. Two groups are no status: built (only the merge is left) and trouble (its
// pull request has failed checks or a conflict). Both facts come from the core (t.stands, orch.standing, also behind the
// Queue tab and `orch ticket list`); standing.place is the same order, tests/places.json holds the cases for both.
function ticketGroupOf(t) {
  if (ticketWaitsOnly(t)) return 'blocked';
  const lane = ticketColumn(t);
  if (!['ready', 'active', 'review'].includes(lane)) return lane;
  if (lane !== 'review' && hasHelper(t)) return 'active';
  const f = shown(t).status === t.status ? t.stands || {} : {};  // a move just made: the core has not looked yet
  if (f.built && !array(state?.start_line?.by_hand).includes(t.id)) return 'built';  // in line for a helper: a person asked for more work
  return f.trouble ? 'trouble' : lane;
}
const hasHelper = t => !!window.DashHelpers.helperState(state?.runs?.[t.id], t);  // alive, also while it waits or is idle: as the Queue tab counts it
const atWork = t => ['working', 'starting'].includes(window.DashHelpers.helperState(state?.runs?.[t.id], t)?.state);
// A result the merge queue holds asks nothing of the person now (the core leaves it out of the one Needs you number).
const mergeHolds = t => { const ids = countedNeeds(); return !!t.stands?.built && !!ids && !ids.has(t.id); };
// What a Waiting ticket waits for; a wait set a moment ago has no word from the core yet.
const waitReason = t => t.stands?.waits || (['ticket', 'tickets', 'pr', 'time'].includes(t.waiting_on?.kind) ? t.waiting_on.kind : 'other');
const GROUP_TITLE = {active:'Being built', blocked:'Waiting', built:'Built, waits for the merge', trouble:'Pull request needs work'};
// The few quiet words after a group's number.
function groupNote(group) {
  const {status, tickets:list} = group;
  if (ticketShelf === 'ongoing') return '';
  if (status === 'active') return list.length && list.every(atWork) ? 'a helper works on ' + (list.length === 1 ? 'it' : 'them') + ' now' : '';
  if (status === 'trouble') return 'failed checks or a conflict';
  if (status === 'built') return !state?.settings?.merge_queue ? '' : list.some(looksFirst) ? 'after your look the merge queue takes them' : 'nothing to do, the merge queue takes them';
  if (status === 'ready') {
    const next = Math.min(Number(state?.settings?.helpers_now?.aim) || 0, list.length);
    return [list.some(ticketIsPaused) ? '' : 'not started', next ? (next === 1 ? 'the next one starts' : 'the next ' + next + ' start') + ' when a helper is free' : ''].filter(Boolean).join(' · ');
  }
  return '';
}
const looksFirst = t => shown(t).status === 'review' && inView(t, 'needs-you');
// The folded lines inside a group: Waiting by what it waits for, Built by who is next. null: the group is one list.
function groupParts(group) {
  const list = group.tickets;
  if (ticketShelf === 'ongoing' || !list.length) return null;
  if (group.status === 'built') {
    const look = list.filter(looksFirst);
    return look.length ? [{id:'built:look', label:'Your look first (Review)', tickets:look}, {id:'built:pull', label:'Pull request open', tickets:list.filter(t => !looksFirst(t))}].filter(p => p.tickets.length) : null;
  }
  if (group.status !== 'blocked') return null;
  return window.DashHelpers.WAIT_LINES.map(([id, label]) => {
    const mine = list.filter(t => waitReason(t) === id), stuck = mine.filter(t => t.held_by), n = stuck.length;
    return {id:'wait:' + id, label, tickets:n ? [...stuck, ...mine.filter(t => !t.held_by)] : mine, warn:n > 0 || id === 'signin',
      note:n ? n + ' can never start: the ticket ' + (n === 1 ? 'it waits' : 'they wait') + ' for is in Backlog' : id === 'computer' ? window.DashHelpers.WAIT_NOTE(mine.length) : ''};
  }).filter(p => p.tickets.length);
}
// A line starts folded, except one with a wait that cannot end; the person's own click then stays. A search opens all.
const partClicks = new Map();
const partKey = p => savedView() + '|' + p.id;  // each view has its own folds. A chip shows its tickets at once; Waiting is for its lines
const partFolded = p => String(ticketSearch).trim() ? searchFolds.has(p.id) : partClicks.has(partKey(p)) ? partClicks.get(partKey(p)) : savedView() && savedView() !== 'waiting' ? false : !p.note || !p.warn;
const partShut = new Map();  // as drawn last: the page keeps a button with the click of its first draw (O-13), so a click reads this
function togglePart(p) {
  if (!String(ticketSearch).trim()) partClicks.set(partKey(p), !partShut.get(p.id));
  else if (!searchFolds.delete(p.id)) searchFolds.add(p.id);
  render();
}
function ticketGroups(items) {
  if (ticketShelf === 'ongoing') return ONGOING_GROUPS.map(([status, title]) => ({status, title, tickets:items.filter(t => ongoingOf(t) === status)}));  // ORCH-2581
  const groups = GROUP_ORDER.map(status => ({status, title:GROUP_TITLE[status] || window.DashHelpers.STATUS_WORD[status], tickets:[]}));
  // ORCH-62: every ticket sits in one group, its own (never its parent's), so a group's count is the rows it shows and equals its
  // filter. A part whose parent is in another group stands alone with a "Sub-ticket of <parent>" line.
  for (const t of items) groups.find(group => group.status === ticketGroupOf(t))?.tickets.push(t);
  return groups;
}
// ORCH-37 (owner picked B): a release is a ticket of its own; the epics and tickets that ship together sit under it.
// On the list each release is its own group above the status groups: its whole tree (epic, then task) in one place,
// every row with its own status chip. Releases with work left come first (lowest first: 26 before 27), finished ones
// after them, folded. Tickets in no release stay in their status group as before.
function releaseGroups(items) {
  const all = tickets(), seen = new Set(), out = [];
  const releaseAbove = t => { for (let p = window.DashHelpers.parentOf(all, t), n = 0; p && n < 50; p = window.DashHelpers.parentOf(all, p), n++) if (p.release) return p; return null; };
  const tops = all.filter(t => t && t.release && !releaseAbove(t));
  const shownIds = new Set(items.map(t => t.id));
  for (const rel of tops) {
    const inside = [];
    for (let grow = [rel]; grow.length;) { const next = []; for (const p of grow) for (const c of window.DashHelpers.childrenOf(all, p)) if (!seen.has(c.id) && c.id !== rel.id) { seen.add(c.id); inside.push(c); next.push(c); } grow = next; }
    const members = inside.filter(t => shownIds.has(t.id));
    if (!members.length && !shownIds.has(rel.id)) continue;
    seen.add(rel.id);
    const done = inside.filter(t => window.DashHelpers.columnOf(shown(t).status) === 'done').length;
    out.push({status:'release:' + rel.id, release:rel, title:clean(rel.title), tickets:members, done, total:inside.length, finished:inside.length > 0 && done === inside.length});
  }
  const cmp = (a, b) => a.title.localeCompare(b.title, undefined, {numeric:true, sensitivity:'base'});
  out.sort((a, b) => a.finished - b.finished || (a.finished ? cmp(b, a) : cmp(a, b)));
  return {groups:out, inRelease:seen};
}
const releaseCount = g => g.total ? g.done + ' of ' + g.total + ' done' : 'No tickets yet';  // ORCH-906: not '0 of 0 done'
const releaseFoldSeen = new Set();
function releaseFolds(groups) {  // a finished release starts folded, once; the person's own fold or unfold then stays
  for (const g of groups) if (!releaseFoldSeen.has(g.status)) { releaseFoldSeen.add(g.status); if (g.finished) foldedGroups.add(g.status); }
}
// a plain link, never a button (O-15 C: a group line has no button)
const releaseOpen = g => h('a', {className:'meta group-action', href:href(g.release.id), 'data-key':'release-open-' + g.release.id}, 'Open release');
// "Waits for ORCH-56" under a ticket that waits for another one; "Waits until 18:00" for a time.
// ORCH-4985: a wait that cannot end says so; a wait for the computer never shows the raw numbers of its hold.
function waitsLine(t, section = '') {
  if (!ticketWaitsOnly(t)) return null;
  if (t.held_by) return h('p', {className:'ticket-sub group-note is-warn', 'data-key':'waits-' + t.id}, 'Cannot start: ' + clean(t.held_by.key || t.held_by.title || 'the ticket it waits for') + ' is in Backlog');
  const text = waitReason(t) === 'computer' ? (section === 'wait:computer' ? '' : 'Waits for the computer') : clean(window.DashHelpers.waitWords(t, ticketsAndDropped(), window.UI?.stamp, state?.starts_waits));
  return text ? h('p', {className:'meta ticket-sub', 'data-key':'waits-' + t.id}, text) : null;
}
// "Pull request #12 open · 3 of 3 tasks done" under a built ticket; what is wrong with it under one that needs work.
function pullLine(t) {
  const group = ticketGroupOf(t);
  if (group !== 'built' && group !== 'trouble') return null;
  const name = 'Pull request' + (t.stands.pull ? ' #' + t.stands.pull : ''), warn = group === 'trouble';
  const tasks = array(t.checklist).filter(c => !c.wont_do), done = tasks.filter(c => c.done).length;
  const text = warn ? name + (t.stands.trouble === 'conflict' ? ' has a conflict' : ' has failed checks')
    : name + ' open' + (tasks.length ? ' · ' + (done === tasks.length ? 'all tasks done' : done + ' of ' + tasks.length + ' tasks done') : '');
  return h('p', {className:warn ? 'ticket-sub group-note is-warn' : 'meta ticket-sub', 'data-key':'pull-' + t.id}, text);
}
// `section`: the group or column the row sits in; its own status chip is left out there. Done shows when it finished.
function ticketAttentionChip(t, section) {
  const status = shown(t).status;
  if (questions(t).length && status !== 'done' && !parkedAsk(t)) return section === 'waiting' ? null : chip('Needs you', 'attn');
  if (status === 'done') { const at = window.DashHelpers.doneAt(t); return at ? h('span', {className:'meta ticket-finished'}, 'Finished ' + localDay(at)) : null; }
  if (section && (window.DashHelpers.columnOf(status) === section || ticketGroupOf(t) === section || boardLane(t) === section)) return null;
  return statusChip(t);
}
const localDay = at => window.UI?.stamp ? window.UI.stamp(at, {time:false}) : '';
// A helper worked on it before (sessions) but it is not running now: paused, not new. Typed tasks alone are not.
const ticketIsPaused = t => array(t.sessions).length > 0;
// The tickets the search, person, Part of and view leave, before Top tickets only.
function shownBeforeTop() {
  const me = typeof state?.who === 'string' ? state.who : '';
  wantSearch();
  if (searchServed()) {  // the server searched every ticket for these words, person and group; the view is chosen here
    const own = new Map(tickets().map(t => [t.id, t]));
    return shelfTickets(filterTickets(ticketParents(hits.rows.map(t => own.get(t.id) || t)), '', false, me, '', savedView(), ''));
  }
  return shelfTickets(filterTickets(ticketParents(pageRows()), ticketSearch, ticketMine, me, ticketPerson, savedView(), ticketGroup));
}
// ORCH-2581: which of the two places a ticket belongs to ('repeating', 'kept' = Ongoing, '' = Work).
const ongoingOf = t => window.DashHelpers.ongoingKind ? window.DashHelpers.ongoingKind(t) : '';
// Work leaves out the Ongoing tickets except the ones that need the person (they stay in Needs you); Ongoing shows
// only them.
function shelfTickets(items) {
  return ticketShelf === 'ongoing' ? items.filter(t => ongoingOf(t)) : items.filter(t => !ongoingOf(t) || inView(t, 'needs-you'));
}
const ONGOING_GROUPS = [['repeating', 'Repeating'], ['kept', 'Kept open']];
// The places as the master's tabs (links: the address holds the choice). Ongoing is shown once a ticket is Ongoing, or
// while it is open (so its empty state can say how a ticket gets there). ORCH-4520: Queue (pages/queue.js) is always
// there: what runs, what starts next and when, with the start settings; its number is the tickets in line.
function shelfTabs() {
  const n = tickets().filter(t => ongoingOf(t)).length, q = typeof queueInLine === 'function' ? queueInLine() : null;
  const tab = (id, label, count) => h('a', {href:ticketAddress({shelf:id}), 'aria-current':ticketShelf === id ? 'page' : null, 'data-key':'shelf-' + (id || 'work'),
    'aria-label':id === 'queue' && count ? 'Queue, ' + count + ' in line' : id === 'pinned' && count ? 'Pinned, ' + count + (count === 1 ? ' ticket' : ' tickets') : null}, label, count ? h('sup', {}, String(count)) : null);
  const more = [n || ticketShelf === 'ongoing' ? tab('ongoing', 'Ongoing', n) : null, typeof queuePage === 'function' ? tab('queue', 'Queue', q) : null].filter(Boolean);
  if (typeof pinnedList === 'function') more.push(tab('pinned', 'Pinned', pinnedList().length));  // always there: it says how a ticket gets in
  return more.length ? h('nav', {className:'tabs ticket-shelf', 'aria-label':'Work, ongoing tickets, the queue or pinned tickets', 'data-key':'shelf-tabs'}, tab('', 'Work'), ...more) : null;
}
// What a ticket's menu offers for Ongoing: Keep open on a ticket that gets finished, Stop keeping open on a kept one;
// a repeating ticket is in Ongoing because it repeats (its repeat is changed on its own page).
function keepOpenItem(t) {
  if (snapshot || ['done', 'dropped', 'superseded'].includes(t.status)) return null;
  // a kept ticket can always lose its mark, also while it repeats (it then stays under Repeating)
  const on = t.kept_open === true;
  if (!on && ongoingOf(t) === 'repeating') return null;
  return h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-action':'keep-open', 'data-ticket':t.id, 'data-on':on ? '0' : '1', 'data-key':'keep-open-' + t.id},
    on ? 'Stop keeping open' : 'Keep open');
}
function filteredTickets() { return topOnly(spaceOnly(shownBeforeTop())); }
// ORCH-3737: the Work list with no filter, counted once for Home's "All N tickets" and this list's header.
function workCount() { return window.DashHelpers.workCount(tickets(), state?.ticket_counts, t => inView(t, 'needs-you')); }
const unfiltered = () => !String(ticketSearch).trim() && !ticketMine && !ticketPerson && !ticketGroup && !ticketTop && !savedView() && ticketShelf !== 'ongoing';
// How many shown tickets Top tickets only takes away (the sub-tickets of what the other filters leave).
function topHidden() { const all = spaceOnly(shownBeforeTop()); return all.length - topTickets(all).length; }
// ORCH-4223: how many shown tickets "Space tickets" takes away while it is unticked (or would, ticked).
function spacesHidden() { return shownBeforeTop().filter(spaceHides).length; }
// A native select styled with the kit's input class (the kit has no custom select yet).
function ticketSelect(label, key, choices, value, onChange) {
  const select = h('select', {className:'input ticket-select', 'aria-label':label, 'data-key':key}, choices.map(([id, text]) => h('option', {value:id, selected:id === value ? '' : null}, text)));
  select.value = value;
  select.addEventListener('change', event => onChange(event.currentTarget.value));
  return select;
}
// Views as chips on the Tickets page. ORCH-236 (owner, 17 Nov): no saved views of one's own. ORCH-4985: a chip's number
// is the tickets a click on it shows, with the person, Part of and Show choices of now; while a search is typed there is
// none (the server holds the rest of the hits). All counts the open tickets; the table's head counts the finished too.
function viewCounts() {
  if (String(ticketSearch).trim()) return {};
  const who = typeof state?.who === 'string' ? state.who : '';
  const list = topOnly(spaceOnly(shelfTickets(filterTickets(ticketParents(tickets()), '', ticketMine, who, ticketPerson, '', ticketGroup))));
  const out = {'':list.filter(t => !FINISHED.includes(shown(t).status)).length}, rows = list.filter(t => !t.release);  // a release is a heading, not a row
  for (const [id] of TICKET_VIEWS) if (id && id !== 'done-week') out[id] = (id === 'needs-you' ? list : rows).filter(t => inView(t, id)).length;
  return out;
}
function viewChips() {
  const current = savedView(), counts = viewCounts(), filtered = !!(ticketSearch || ticketPerson || ticketGroup);
  const chip = (label, active, attrs) => h('a', Object.assign({className:'chip view-chip' + (active ? ' active' : ''), 'aria-current':active ? 'true' : null}, attrs), label);
  return h('div', {className:'view-chips row chip-scroll', role:'group', 'aria-label':'Ticket views', 'data-key':'view-chips'},
    [...TICKET_VIEWS, ...LINK_VIEWS.filter(([id]) => id === current)].map(([id, text]) => chip(counts[id] == null ? text : [text + ' ', h('strong', {}, String(counts[id]))], id === current && !filtered, {href:ticketAddress({view:id}), 'data-key':'view-chip-' + (id || 'all')})));
}
// O-14, improved 28 Nov, then ORCH-4223 (Spaces 2, draft D2 the owner approved 15 Dec): what the list leaves out is ONE
// button that says how many tickets it hides ("13 hidden", "All tickets" when none) and opens the Show menu: a ticked
// line is shown. Space tickets (unticked at first) and Sub-tickets (the former Top tickets only, ticked at first), each
// with its number; the same menu on the List, the Board and the Calendar. A line shows only where it has something to
// do (a ticket in an open Space, a ticket with sub-tickets), or while it hides, so it can be ticked again.
function showLines(prefix = '') {
  const all = tickets(), parents = new Set(all.map(c => c.parent).filter(Boolean));
  const subsHere = ticketTop || all.some(t => parents.has(t.id) || (t.key && parents.has(t.key)));
  const spacesHere = all.some(t => spaceOf(t));
  if (!subsHere && !spacesHere) return null;
  const spaceN = spacesHidden(), subN = topHidden();
  const hidden = (ticketSpaces ? 0 : spaceN) + (ticketTop ? subN : 0);
  const opt = (id, words, on, n) => {
    const box = h('input', {type:'checkbox', checked:on ? '' : null, 'data-show-opt':id, 'data-key':prefix + 'show-opt-' + id, 'aria-describedby':id === 'spaces' ? prefix + 'show-note' : null});
    box.addEventListener('change', event => showOption(id, !!(event?.currentTarget || event?.target)?.checked));
    return h('label', {className:'show-opt', 'data-key':prefix + 'show-' + id}, box, h('span', {}, words, ' ', h('span', {className:'meta', 'data-key':prefix + 'show-count-' + id}, '(' + n + ')')));
  };
  return {hidden, lines:[h('p', {className:'eyebrow'}, 'Show'),
    spacesHere ? opt('spaces', 'Space tickets', ticketSpaces, spaceN) : null,
    subsHere ? opt('subs', 'Sub-tickets', !ticketTop, subN) : null,
    spacesHere ? h('p', {className:'meta show-note', id:prefix + 'show-note'}, 'Their questions wait in their Space\u2019s Review.') : null]};
}
function showMenu() {
  const show = showLines();
  if (!show) return null;
  const label = show.hidden ? show.hidden + ' hidden' : 'All tickets';
  return h('details', {className:'menu show-menu wide-only', 'data-key':'show-menu'},
    h('summary', {className:'btn outline', 'aria-label':'What the list shows: ' + label, 'data-hiding':show.hidden ? 'true' : null, 'data-key':'show-menu-btn'}, iconEl('filter'), h('span', {'data-key':'show-menu-label'}, label), h('span', {className:'chev', 'aria-hidden':'true'})),
    h('div', {className:'menu-pop show-pop', role:'group', 'aria-label':'What the list shows'}, show.lines));
}
// A tick in the Show menu: ticked = shown. The menu stays open, so both lines can be changed at once.
function showOption(id, on) {
  if (id === 'spaces') { ticketSpaces = on; storeSpaces(on); }
  else if (id === 'subs') { ticketTop = !on; storeTop(!on); }
  else return;
  writeTicketAddress(); render();
  if (typeof document !== 'object') return;
  const wide = document.querySelector('[data-key="show-opt-' + id + '"]');  // the keyboard stays on the tick after the redraw
  (wide?.offsetParent === null ? document.querySelector('[data-key="phone-show-opt-' + id + '"]') : wide)?.focus();
}
// ORCH-2159: leave typing in the native input; coalesce costly page redraws after a short pause.
// Keep the URL and server debounce current immediately, so a slow previous reply cannot win.
let ticketSearchTimer = null;
function changeTicketSearch(value) {
  ticketSearch = value; searchFolds.clear(); writeTicketAddress(); wantSearch();
  clearTimeout(ticketSearchTimer);
  const address = typeof location === 'object' ? location.hash : '';
  ticketSearchTimer = setTimeout(() => {
    ticketSearchTimer = null;
    if (typeof location === 'object' && location.hash !== address) return;
    render();
  }, 80);
}
// Person and Part of, where there is a choice; `prefix` names the phone's copies in its Filter menu
function ticketSelects(prefix = '') {
  const people = ticketOwners(tickets()), picked = ticketPerson ? ownerKey(ticketPerson) : '';
  const person = people.length > 1 || ticketPerson ? ticketSelect('Person', prefix + 'ticket-person', [['', 'Everyone'], ...people], picked, value => { ticketPerson = value; writeTicketAddress(); render(); }) : null;
  const all = tickets(), parents = new Set(all.map(c => c.parent).filter(Boolean)), heads = all.filter(t => parents.has(t.id) || (t.key && parents.has(t.key))).sort((a, b) => String(a.title).localeCompare(String(b.title)));
  const group = heads.length || ticketGroup ? ticketSelect('Part of', prefix + 'ticket-group', [['', 'Any ticket'], ...heads.map(t => [t.id, boardShort(t.title, 40)])], ticketGroup, value => { ticketGroup = value; writeTicketAddress(); render(); }) : null;
  return {group, person};
}
// ORCH-4802: on a phone the layout, Part of, Person and Show are one Filter menu beside the search, so tickets show
// on the first screen; the button says how many the list hides
function phoneFilter() {
  const {group, person} = ticketSelects('phone-'), show = showLines('phone-');
  const label = show?.hidden ? 'Filter \u00b7 ' + show.hidden + ' hidden' : 'Filter';
  const narrowed = !!(show?.hidden || ticketPerson || ticketGroup || ticketView !== 'list');
  return h('details', {className:'menu show-menu phone-only', 'data-key':'phone-filter'},
    h('summary', {className:'btn outline', 'data-hiding':narrowed ? 'true' : null, 'data-key':'phone-filter-btn'}, iconEl('filter'), h('span', {}, label), h('span', {className:'chev', 'aria-hidden':'true'})),
    h('div', {className:'menu-pop show-pop', role:'group', 'aria-label':'Filter the tickets'},
      h('p', {className:'eyebrow'}, 'View'), layoutToggle('phone-view-', '', false), person, group, show?.lines));
}
function ticketFilters() {
  const input = h('input', {className:'input', type:'search', placeholder:'Search tickets', 'aria-label':'Search tickets', 'data-key':'ticket-search', value:ticketSearch});
  input.addEventListener('input', event => changeTicketSearch(event.currentTarget.value));
  const {group, person} = ticketSelects();
  // the box hides the select on a phone, together with whatever the kit draws over it
  const wide = node => node && h('span', {className:'wide-only'}, node);
  return [wide(group), wide(person), h('span', {className:'grow wide-only'}), h('label', {className:'search-field search-grow'}, input), showMenu()];
}
// The Person choices: one [key, name] per person (ownerKey), named as "You: ..." says when it is the person, else the
// first spelling that starts with a capital letter.
function ticketOwners(list) {
  const byKey = new Map(), me = typeof state?.who === 'string' ? state.who : '';
  for (const t of list) {
    const raw = name(t.owner), key = raw ? ownerKey(t.owner) : '';
    if (!key) continue;
    const label = me && key === ownerKey(me) ? name(me) : raw, had = byKey.get(key);
    if (!had || (!/^\p{Lu}/u.test(had) && /^\p{Lu}/u.test(label))) byKey.set(key, label);
  }
  return [...byKey].sort((a, b) => a[1].localeCompare(b[1]));
}
function clearTicketFilters() {
  ticketSearch = ''; ticketMine = false; ticketPerson = ''; ticketGroup = ''; if (ticketTop) storeTop(false); ticketTop = false;
  if (savedView()) location.hash = ticketAddress({view:''}); else writeTicketAddress();
  const input = document.querySelector('[data-key="ticket-search"]');
  if (input) input.value = '';
  render(); input?.focus();
}
const initials = value => String(name(value) || '').split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0].toUpperCase()).join('');
const widthSpan = pct => { const node = h('span', {}); node.style.width = pct + '%'; return node; };
// O-15 C / W-022 C (owner, 28 Nov): no buttons on a ticket row or a group line. A row ends in ONE state mark, the
// master's pill (a coloured status icon and one word), in its own column so the marks stand in one line; a click on the
// row opens the ticket at the right place (its question, its result). Answering everything at once is on Review.
// The same reading gives the Board card its word and its icon (O-16 C).
function ticketMarkState(t) {
  const status = shown(t).status, run = state?.runs?.[t.id], st = window.DashHelpers.helperState(run, t);
  if (status === 'done') return {pill:'done', word:'Done'};
  if (status === 'dropped' || status === 'superseded') return {pill:'todo', word:t.superseded_by || status === 'superseded' ? 'Superseded' : "Won't do"};
  if (questions(t).length && !parkedAsk(t)) return {pill:'needs', word:'Question'};
  if (window.DashHelpers.startFailure(t, run, state?.settings)) return {helper:'stuck', word:'Start failed'};
  if (status === 'review') return {pill:'check', word:'Result'};
  if (st?.state === 'stuck' || t.stuck) return {helper:'stuck', word:'Blocked'};
  if (changesPending(t)) return {pill:'needs', word:'Changes'};
  if (ticketWaitsOnly(t) || status === 'blocked') return {pill:'todo', word:'Waiting'};
  if (st) return ['working', 'starting'].includes(st.state) ? {pill:'working', word:st.word} : st.state === 'you' ? {pill:'needs', word:'Needs you'} : {helper:st.state, word:st.state === 'limit' ? 'Usage limit' : st.word};
  if (['open', 'ready'].includes(status) && window.DashHelpers.changesAsked(t)) return {pill:'todo', word:'Changes asked'};
  if (['open', 'ready'].includes(status) && ticketIsPaused(t)) return {pill:'todo', word:'Paused'};
  // the rest is the ticket's own status, in the master's words (the ticket page's strip says the same)
  const plain = window.UI?.ticketState ? window.UI.ticketState(t, null) : null;
  return plain ? {pill:plain.pill, word:plain.word} : {pill:'todo', word:window.DashHelpers.STATUS_WORD[status] || status};
}
function ticketMark(t) {
  const s = ticketMarkState(t);
  const mark = !window.UI?.ticketPill ? chip(s.word, '') : s.helper ? window.UI.helperPill(s.helper, s.word) : window.UI.ticketPill({pill:s.pill, word:s.word});
  if (mark?.dataset) mark.dataset.key = 'mark-' + t.id;
  return mark;
}
// Where a click on the row or card lands: a ticket with an open question opens on its questions.
const ticketOpenHref = t => href(t.id) + (questions(t).length && shown(t).status !== 'done' ? '?tab=questions' : '');
// The one line under a row's title: the question asked, why the helper could not start, or that it is paused.
function ticketNextText(t) {
  const status = shown(t).status, need = needsList().find(n => n.ticket === t.id);
  let text = '';
  const failed = !questions(t).length && window.DashHelpers.startFailure(t, state.runs?.[t.id], state.settings);
  if (failed) text = failed.text;  // ORCH-1687: a helper that could not start is in Needs you and says why
  else if (questions(t).length || (status === 'waiting' && !ticketWaitsOnly(t))) {
    text = window.DashHelpers.questionPreview(t) || need?.title || '';
    if (text) text = 'Question: ' + text;
  } else if (ticketShelf === 'ongoing' && ongoingOf(t)) {
    text = window.DashHelpers.ongoingLine(t);  // ORCH-2581: how often it repeats and when next, Paused, or Kept open
  } else if (['open', 'ready'].includes(status) && !state.runs?.[t.id]?.running && !starting.has(t.id)) {
    // one word per state, the ticket page's (ORCH-1696): a sent-back ticket reads Changes asked, never Paused
    if (window.DashHelpers.changesAsked(t)) text = 'Changes asked';
    else if (ticketIsPaused(t)) text = 'Paused' + (t.updated_at ? ' ' + localDay(t.updated_at) : '');
  }
  return clean(text);
}
function ticketNext(t) {
  const text = ticketNextText(t);
  return text ? h('div', {className:'row ticket-next'}, h('span', {className:'meta'}, text)) : null;
}
// The row's "…" opens in the top layer (kit menu-layer, O-08): above its button when the room below is too small, so a
// low row's menu never runs past the window or under the phone's bottom bar (ORCH-5356).
function ticketMenu(t, scope) {
  if (snapshot) return null;
  return h('details', {className:'menu menu-layer status-menu', 'data-key':'status-menu-' + scope + '-' + t.id},
    h('summary', {className:'btn ghost icon sm move-button', 'aria-label':'Actions for ' + clean(t.title)}, iconEl('more')),
    h('div', {className:'menu-pop', role:'menu', 'aria-label':'Ticket actions'}, ticketMenuStart(t, scope), h('a', {className:'menu-item', role:'menuitem', href:href(t.id)}, 'Open ticket'), statusItems(t, scope), keepOpenItem(t)));
}
// Use the same Start control and cost words as the ticket, inside the menu only.
function ticketMenuStart(t, scope) {
  if (snapshot || !['open', 'ready'].includes(shown(t).status) || needsList().some(row => row.ticket === t.id && window.DashHelpers.isNotice(row)) || state?.runs?.[t.id]?.running || typeof startHost !== 'function') return null;
  return h('div', {role:'group', 'aria-label':'Start helper'},
    h('p', {className:'meta'}, window.DashHelpers.startCostWords(t)),
    startHost(t, 'menu-start-' + scope + '-' + t.id));
}
// Status badge of a table row: icon + the shared word (Backlog, To do, Working, Needs you, Waiting, Check, Done, ...).
const STATUS_BADGE = {open:['○', 'todo'], ready:['○', 'todo'], active:['◉', 'working'], waiting:['!', 'needs'], blocked:['◷', 'todo'], review:['◇', 'review'], done:['✓', 'done'], dropped:['–', 'todo'], superseded:['→', 'todo'], built:['○', 'todo'], trouble:['!', 'needs'], repeating:['↻', 'todo'], kept:['◎', 'todo']};
function ticketColumn(t) { const status = shown(t).status; return questions(t).length && !FINISHED.includes(status) && !parkedAsk(t) ? 'waiting' : window.DashHelpers.columnOf(status); }
// ORCH-62: the group says the status; a row carries a chip only when its helper is Idle or Stuck.
function helperChip(t) {
  const run = state?.runs?.[t.id], st = window.DashHelpers.helperState(run, t);
  if ((!st || st.state !== 'stuck') && t.stuck && window.DashHelpers.columnOf(shown(t).status) !== 'done') {
    return {chip:window.UI?.helperPill ? window.UI.helperPill('stuck', 'Blocked') : chip('Blocked', 'danger'), line:window.DashHelpers.stuckWords(t, Date.now())};
  }
  if (!st || !['idle', 'stuck'].includes(st.state)) return null;
  const mins = Number.isFinite(run?.idle_seconds) ? Math.floor(run.idle_seconds / 60) : null;
  return {chip:window.UI?.helperPill ? window.UI.helperPill(st.state, st.word) : chip(st.word, st.state === 'stuck' ? 'danger' : 'outline'),
    line:st.state === 'idle' ? (mins != null ? 'Nothing running for ' + mins + ' min' : 'Nothing running') : st.detail || ''};
}
// Steps as "3/4" with a bar, always on one line (ORCH-62); "–" when there are none.
function stepsCell(t, row) {
  // Won't-do tasks are left out of both numbers, like the ticket page ("0 of 1 tasks done · 1 won't do").
  const tasks = array(t.checklist).filter(task => !task.wont_do), total = tasks.length || row.children || 0, done = tasks.length ? tasks.filter(task => task.done).length : row.done || 0;
  if (!total) return h('span', {className:'meta'}, '–');
  return h('div', {className:'step-progress', title:window.DashHelpers.stepsText(done, total)}, h('div', {className:'progress', role:'progressbar', 'aria-label':'Tasks done', 'aria-valuemin':0, 'aria-valuemax':total, 'aria-valuenow':done}, widthSpan(Math.round(done / total * 100))),
    h('span', {className:'meta steps-count'}, done + '/' + total));
}
// ORCH-189: the due day (red when past, amber today) and helper time · money at list price; "–" when none.
function dueCell(t) {
  if (!t.due) return h('span', {className:'meta'}, '–');
  const late = window.DashHelpers.columnOf(shown(t).status) !== 'done' && (t.stuck === 'overdue' || overdue(t));
  const today = !late && String(t.due).slice(0, 10) === new Date(now()).toLocaleDateString('sv');
  return h('span', {className:late ? 'bad' : today ? 'warn' : ''}, dueText(t).replace(/^Due /, ''));  // the column head says Due
}
function spendCell(t) { const words = window.DashHelpers.spendWords(t.spend); return h('span', {className:'meta', title:words ? undefined : 'Not recorded'}, words || '–'); }
// One table row (a ticket or a part under its parent). `section` is the group it sits in.
function treeBranch(rows, index, section, cols) {
  const row = rows[index], t = row.ticket;
  if (!treeSeen.has(t.id)) { treeSeen.add(t.id); treeExpanded.add(t.id); }
  const open = treeExpanded.has(t.id), children = [];
  for (let i = index + 1; i < rows.length && rows[i].depth > row.depth; i++) if (rows[i].depth === row.depth + 1) children.push(i);
  const nextText = ticketNextText(t);
  const helper = helperChip(t);
  const inRelease = String(section || '').startsWith('release:');
  // O-14 D: with Top tickets only a ticket says what is inside it; a sub-ticket whose parent sits in another group
  // always names that parent beside its title (never only when nothing else was to say)
  const sub = partsLine(t) || changesLine(t) || waitsLine(t, section) || (questions(t).length ? null : pullLine(t)) || (nextText ? h('p', {className:'meta ticket-sub truncate', title:nextText}, nextText) : null) || (helper?.line ? h('p', {className:'meta ticket-sub'}, helper.line) : null);
  const at = shown(t).status === 'done' ? window.DashHelpers.doneAt(t) : t.updated_at;
  const node = h('tr', {className:'ticket-row' + (row.depth ? ' child' : '') + (picked.has(t.id) ? ' is-picked' : ''), 'data-key':'tree-' + t.id},
    pickCell(t), h('td', {className:'ticket-cell title-cell'}, h('div', {className:'ticket-line'},
      row.children ? h('button', {type:'button', className:'btn ghost icon sm', 'data-action':'tree', 'data-ticket':t.id, 'aria-expanded':open, 'aria-label':(open ? 'Collapse ' : 'Expand ') + clean(t.title)}, iconEl('down')) : null,
      h('a', {href:ticketOpenHref(t), className:'truncate', title:clean(t.title)}, window.DashHelpers.keyTag(t, h), clean(t.title)), window.DashHelpers.kindTag(t, h), titleTag(t), spaceChip(t), prepareWord(t), row.parentMissing && !inRelease ? partOfTag(t) : null), sub),
    cols.due ? h('td', {className:'due-cell'}, dueCell(t)) : null,
    h('td', {className:'steps'}, stepsCell(t, row)),
    cols.spend ? h('td', {className:'numeric spend-cell'}, spendCell(t)) : null,
    h('td', {className:'meta when' + (t.quiet_since ? ' quiet' : ''), title:whenTitle(at)}, t.quiet_since ? window.DashHelpers.quietWords(t.quiet_since, now()) : at && window.DashHelpers.ago ? (shown(t).status === 'done' ? 'Finished ' : '') + window.DashHelpers.ago(at, Date.now()) : ''),
    h('td', {className:'ticket-mark nowrap'}, ticketMark(t)),
    h('td', {className:'ticket-actions'}, h('div', {className:'ticket-actions-row'}, ticketMenu(t, 'tree'))));
  node.dataset.depth = String(Math.min(row.depth, 6));
  node.classList.add('row-click');
  // the ⋯ menu (a details with its summary) is not a click on the row: it opens the menu, never the ticket (ORCH-2581)
  node.addEventListener('click', e => { if (!e.target.closest('a,button,select,input,label,summary,details,[role="menu"]')) location.hash = ticketOpenHref(ticketOf(t.id) || t); });
  return fragment(node, open ? children.map(i => treeBranch(rows, i, section, cols)) : null);
}
// ORCH-742 (look B): a saved ticket in Backlog says quietly where Prepare stands; Prepared means described, not checked
function prepareWord(t) {
  const p = t && t.status === 'open' && t.prepare && typeof t.prepare === 'object' ? t.prepare.state : '';
  if (p === 'preparing') return h('span', {className:'prepare-word', 'data-key':'prepare-word-' + t.id}, '· Preparing…');
  if (p === 'prepared') return h('span', {className:'prepare-word', title:'Described by the helper, not checked', 'data-key':'prepare-word-' + t.id}, '· Prepared');
  return null;
}
const changesLine = t => changesPending(t) ? h('p', {className:'meta changes-pending', 'data-key':'changes-' + t.id}, 'Changes to add') : null;
// A friendly date for a tooltip, never the raw ISO string.
// One formatter for every row (ORCH-2271: toLocaleString with options builds a new one per call, 40 ms per list draw)
let whenFormat = null;
function whenTitle(at) {
  const d = new Date(at);
  if (!at || Number.isNaN(d.getTime())) return '';
  whenFormat ||= new Intl.DateTimeFormat(undefined, {weekday:'short', day:'numeric', month:'short', year:'numeric', hour:'2-digit', minute:'2-digit'});
  return whenFormat.format(d);
}
// A real relative time: when it finished, or when it last changed.
// G2: "Quiet since 09:20" on a Working ticket quiet for 6 h (the core computes quiet_since).
function quietLine(t) {
  const text = t.quiet_since ? window.DashHelpers.quietWords(t.quiet_since, now()) : '';
  return text ? h('span', {className:'meta quiet', 'data-key':'quiet-' + t.id}, text) : null;
}
function whenLine(t) {
  const at = shown(t).status === 'done' ? window.DashHelpers.doneAt(t) : t.updated_at;
  const text = at && window.DashHelpers.ago ? window.DashHelpers.ago(at, Date.now()) : '';
  return text ? h('span', {className:'meta when', title:whenTitle(at)}, text) : null;
}
let ticketView = 'list';
try { ticketView = storedTicketView(); } catch (_) { /* no storage: the list */ }
const boardMore = new Set();
// Two steady rows at every width (as the mockup): layout, Part of, Person and search; then the view chips on their own row.
const layoutToggle = (prefix, cls = '', icons = true) => h('div', {className:'view-toggle' + cls, role:'group', 'aria-label':'How to show tickets'}, [['list', 'List', 'text'], ['board', 'Board', 'table'], ['calendar', 'Calendar', 'calendar']].map(([id, label, icon]) => h('button', {type:'button', className:'btn ghost seg', 'aria-pressed':ticketView === id, 'data-action':'view', 'data-view':id, 'data-key':prefix + id}, icons ? iconEl(icon) : null, label)));
const viewToggle = () => h('div', {className:'board-toolbar row', 'data-key':'board-tools'},
  layoutToggle('view-', ' wide-only'), ticketFilters(), phoneFilter(), viewChips());
// The Tickets heading: on a phone without its second line, with Triage beside it (ORCH-4802)
function ticketsHeading() {
  const head = heading('Tickets', 'Every ticket, from Backlog to Done.', {actions:fragment(triageButton())});
  head?.classList?.add('heading-tight');
  return head;
}
/* ORCH-576 (owner picked draft C, 18 Nov): every status is a row of small tiles, the most urgent row first. A tile is
   the title (2 lines) and one line: tasks, ONE signal, the ticket it is part of, one add-on icon, ⋯. Kit: .status-row,
   .ticket-tile, .parts-bar, .kind-tag, .scope-bar (widgets.css). Drag, the ⋯ menu and the moves are the same as before. */
const BOARD_ROWS = ['waiting', 'review', 'active', 'blocked', 'ready', 'open', 'done', 'dropped', 'superseded'];
const BOARD_FOLDED = ['done', 'dropped', 'superseded'];  // long rows at the end start folded: one click shows them
const boardOpen = new Set(), boardPartsOpen = new Set();
let boardScope = null;  // {root, mark} = a ticket and all its parts; {pair:[a, b], words} = waits for / replaced by
const BOARD_TONE = {waiting:'needs-you', review:'review', active:'working', blocked:'paused', ready:'text-muted', open:'text-faint', done:'done', dropped:'border-strong', superseded:'border-strong', repeating:'brand', kept:'text-muted'};
const boardTone = lane => 'var(--' + (BOARD_TONE[lane] || 'text-faint') + ')';
const boardDot = lane => { const dot = h('span', {className:'sdot', 'aria-hidden':'true'}); dot.style?.setProperty('--c', boardTone(lane)); return dot; };
const boardLaneName = lane => (ONGOING_GROUPS.find(([id]) => id === lane) || window.DashHelpers.LANES.find(([id]) => id === lane) || [lane, lane])[1];
const isOngoingLane = lane => ONGOING_GROUPS.some(([id]) => id === lane);
const boardKind = t => t.release ? 'Release' : t.epic ? 'Epic' : '';
const boardShort = (text, n) => { const s = clean(text); return s.length > n ? s.slice(0, n - 1).trimEnd() + '…' : s; };
// Two rows of tiles before "Show N more"; a tile is at least 260 px wide (one column on the phone).
const boardTileColumns = () => { const w = (typeof document !== 'undefined' && document.getElementById('content')?.clientWidth) || 1200; return Math.max(1, Math.floor((w - (w > 720 ? 200 : 32)) / 266)); };
// A ticket and every ticket inside it, all levels.
function boardFamily(root) {
  const all = tickets(), ids = new Set();
  const walk = t => { if (!t || ids.has(t.id)) return; ids.add(t.id); boardChildren(all, t).forEach(walk); };
  walk(root); return ids;
}
const boardAncestors = t => { const out = []; for (let p = boardParent(tickets(), t); p && !out.includes(p); p = boardParent(tickets(), p)) out.unshift(p); return out; };
// The parts bar: one block per part, coloured by the row it is in, and "2/8" (an epic or release says "2/3 done").
function boardPartsBar(t, parts, open) {
  const done = parts.filter(p => boardLane(p) === 'done').length, order = BOARD_ROWS.slice().reverse();
  const blocks = parts.slice().sort((a, b) => order.indexOf(boardLane(b)) - order.indexOf(boardLane(a))).map(p => { const i = h('i', {}); i.style?.setProperty('--c', boardTone(boardLane(p))); return i; });
  const segs = h('span', {className:'parts-segs'}, blocks); segs.style?.setProperty('--n', String(parts.length));
  const words = done + ' of ' + parts.length + (t.release || t.epic ? ' tickets in this ' + boardKind(t).toLowerCase() : ' sub-tickets') + ' done';
  return h('button', {type:'button', className:'parts-bar', 'data-action':'board-parts', 'data-ticket':t.id, 'aria-expanded':open ? 'true' : 'false', title:words, 'aria-label':words, 'data-key':'parts-' + t.id},
    segs, h('span', {className:'tile-num'}, done + '/' + parts.length + (t.release || t.epic ? ' done' : '')));
}
// Add-on facts on a ticket: pull request states on its links and the fields an add-on shows on cards (show_on_card).
const BOARD_FACT_ORDER = ['bad', 'active', 'watch', 'info', 'good'];
const boardFactTone = word => /fail|conflict|error|red|blocked/i.test(word) ? 'bad' : /running|pending|behind|queued|draft/i.test(word) ? 'active' : /pass|green|merged|ready|done/i.test(word) ? 'good' : 'info';
function boardFacts(t) {
  const out = [], seen = new Set();
  for (const ref of array(t.refs)) {
    const v = ref?.view || {};
    if (!v.addon || !v.status) continue;
    seen.add(v.addon);
    out.push({tone:boardFactTone(v.status), icon:v.icon || 'link', text:clean((v.title || v.label || 'Link') + ': ' + v.status), url:ref.url});
  }
  for (const a of typeof addons === 'function' ? addons() : []) {
    const f = a.ticket_fields;
    if (!f || !array(f.show_on_card).length || seen.has(a.name)) continue;
    const ext = (t.ext || {})[a.name] || {};
    for (const key of f.show_on_card) {
      const value = ext[key];
      if (value == null || value === '') continue;
      const field = array(f.fields).find(x => x.key === key), label = field?.options?.find(o => o.value === value)?.label || String(value);
      out.push({tone:boardFactTone(label), icon:a.dashboard?.icon || a.icon || 'cards', text:clean((field?.title || key) + ': ' + label)});
    }
  }
  return out.sort((x, y) => BOARD_FACT_ORDER.indexOf(x.tone) - BOARD_FACT_ORDER.indexOf(y.tone));
}
function boardFactsIcon(t) {
  const facts = boardFacts(t);
  if (!facts.length) return null;
  const top = facts[0], words = facts.map(f => f.text).join(' · ');
  return h('details', {className:'menu tile-addon', 'data-key':'addon-' + t.id},
    h('summary', {className:'tile-icon', 'data-tone':top.tone, title:words, 'aria-label':words}, iconEl(top.icon), facts.length > 1 ? h('span', {className:'tile-num'}, String(facts.length)) : null),
    h('div', {className:'menu-pop tile-facts', role:'dialog', 'aria-label':'What add-ons say'}, facts.map(f => h('div', {className:'tile-fact', 'data-tone':f.tone}, iconEl(f.icon),
      h('div', {}, h('p', {}, f.text), f.url ? h('a', {href:f.url, target:'_blank', rel:'noopener'}, 'Open') : null)))));
}
// The one signal of a tile, most important first.
function boardSignal(t, lane, parts) {
  const status = shown(t).status;
  // O-15 C / O-16 C: a card has no button; its state is the word here and the icon in its top right corner
  if (questions(t).length && !FINISHED.includes(status) && !parkedAsk(t)) return h('span', {className:'tile-sig warn'}, 'Question');
  if (status === 'review') return h('span', {className:'tile-sig'}, 'Result');
  if (isOngoingLane(lane)) { const line = window.DashHelpers.ongoingLine(t); if (line) return h('span', {className:'tile-sig'}, line); }  // ORCH-2581
  if (t.due && overdue(t)) return h('span', {className:'tile-sig warn'}, dueText(t));
  const helper = helperChip(t);
  if (helper) return h('span', {className:'tile-sig' + (/stuck/i.test(helper.line) || t.stuck ? ' bad' : '')}, helper.line || 'Idle');
  if (typeof changesPending === 'function' && changesPending(t)) return h('span', {className:'tile-sig warn'}, 'Changes to add');
  if (lane === 'superseded') {
    const other = ticketOf(t.superseded_by);
    return h('button', {type:'button', className:'tile-sig tile-link', 'data-action':'board-pair', 'data-ticket':t.id, 'data-other':other?.id || '', title:'Replaced by ' + clean(other?.key || '') + ' ' + clean(other?.title || '')}, 'Replaced by: ' + clean(other?.title || 'another ticket'));
  }
  if (status === 'done') { const at = window.DashHelpers.doneAt(t); return at ? h('span', {className:'tile-sig'}, 'Finished ' + localDay(at)) : null; }
  // ORCH-5470: a ticket of another workspace is not on this board: named with its workspace, no pair to show
  if (t.waiting_on?.kind === 'ticket' && t.waiting_on.workspace) { const text = 'Waits for: ' + clean(window.DashHelpers.waitOf(t)); return h('span', {className:'tile-sig', title:text}, text); }
  if (t.waiting_on?.kind === 'ticket') {
    const other = ticketOf(t.waiting_on.ref);
    return h('button', {type:'button', className:'tile-sig tile-link', 'data-action':'board-pair', 'data-ticket':t.id, 'data-other':other?.id || '', title:'Waits for ' + clean(other?.key || t.waiting_on.ref || '') + ' ' + clean(other?.title || '')}, 'Waits for: ' + clean(other?.title || t.waiting_on.ref || 'another ticket'));
  }
  if (ticketWaitsOnly(t)) {
    const text = clean(window.DashHelpers.waitWords(t, ticketsAndDropped(), window.UI?.stamp, state?.starts_waits)).replace(/^Waits /, '').replace(/^until /, 'Until ');
    if (text) return h('span', {className:'tile-sig', title:text}, text);
  }
  if (ticketIsPaused(t) && ['open', 'ready'].includes(status) && !state.runs?.[t.id]?.running) return h('span', {className:'tile-sig'}, window.DashHelpers.changesAsked(t) ? 'Changes asked' : 'Paused');
  if (parts.length && !t.release && !t.epic) return boardPartsBar(t, parts, boardPartsOpen.has(t.id));
  const quiet = t.quiet_since ? window.DashHelpers.quietWords(t.quiet_since, now()) : '';
  if (quiet) return h('span', {className:'tile-sig'}, quiet);
  if (t.due) return h('span', {className:'tile-sig'}, dueText(t));
  return null;
}
// O-16 C (owner, 28 Nov, with his comment): a card is two lines. Line 1: number and title on one line (cut with …; the
// whole title is the link's tooltip and opens with the ticket) and, in the top right corner, the state as an icon plus
// what add-ons say (each with its words for a screen reader and on hover). Line 2: tasks, the state in a word, the
// short name of the ticket it is part of, and ⋯ to move it. No button on the card.
function boardStateIcon(t) {
  const s = ticketMarkState(t), look = s.helper ? {stuck:'needs', idle:'todo', waiting:'check', limit:'check'}[s.helper] || 'todo' : s.pill;
  if (!window.UI?.statusIcon) return null;
  return h('span', {className:'nowrap', role:'img', title:s.word, 'aria-label':s.word, 'data-state':s.helper || s.pill, 'data-key':'state-' + t.id}, window.UI.statusIcon(look));
}
function boardCard(t, lane = '') {
  const tasks = array(t.checklist).filter(task => !task.wont_do), done = tasks.filter(task => task.done).length;
  const parts = familyOf().kids.get(t.id) || [], parent = boardParent(tickets(), t), kind = boardKind(t);
  const open = boardPartsOpen.has(t.id) && parts.length;
  const late = t.due && overdue(t) && (questions(t).length || shown(t).status === 'review');
  const whole = clean((t.key ? t.key + ' · ' : '') + t.title);
  const partOf = parent && boardScope?.root !== parent.id ? h('button', {type:'button', className:'tile-part-of tile-link', 'data-action':'board-scope', 'data-ticket':parent.id, 'data-mark':t.id, title:'Part of ' + clean(parent.key || '') + ' ' + clean(parent.title) + '. Show all its parts'}, 'Part of: ' + boardShort(parent.title, 28)) : null;
  const card = h('article', {className:'ticket-tile' + (boardScope?.mark === t.id ? ' tile-mark' : ''), 'data-col':lane || null, draggable:snapshot || isOngoingLane(lane) ? null : 'true', 'data-ticket':t.id, 'data-key':'card-' + t.id},
    h('div', {className:'row', 'data-key':'tile-top-' + t.id},
      h('h3', {className:'tile-title grow'}, h('span', {className:'truncate'}, kind ? h('span', {className:'kind-tag', 'data-kind':kind.toLowerCase()}, kind) : null,
        h('a', {href:ticketOpenHref(t), title:whole}, window.DashHelpers.keyTag(t, h), clean(t.title)), titleTag(t), spaceChip(t))),
      boardFactsIcon(t), boardStateIcon(t)),
    h('div', {className:'tile-foot'},
      (kind && parts.length) ? boardPartsBar(t, parts, open) : tasks.length ? h('span', {className:'tile-num', title:window.DashHelpers.stepsText(done, tasks.length)}, done + '/' + tasks.length + ' tasks') : null,
      late ? h('span', {className:'tile-late', title:dueText(t), 'aria-label':dueText(t)}, iconEl('clock')) : null,
      boardSignal(t, lane, parts), partOf, h('span', {className:'grow'}),
      snapshot ? null : h('details', {className:'menu', 'data-key':'card-menu-' + t.id}, h('summary', {className:'tile-icon move-button', 'aria-label':'Move ' + clean(t.title) + ' to another column'}, iconEl('more')), h('div', {className:'menu-pop', role:'menu'}, ticketMenuStart(t, 'card'), statusItems(t, 'card', BOARD_MOVES), keepOpenItem(t), isOngoingLane(lane) ? null : laneOrderItems(t, lane)))),
    open ? h('div', {className:'tile-parts', 'data-key':'tile-parts-' + t.id}, parts.map(p => h('a', {className:'tile-part', href:href(p.id)},
      boardDot(boardLane(p)), window.DashHelpers.keyTag(p, h), h('span', {className:'grow tile-part-title'}, clean(p.title)), h('span', {className:'meta'}, boardLaneName(boardLane(p))))),
      h('button', {type:'button', className:'tile-link', 'data-action':'board-scope', 'data-ticket':t.id}, 'Show them on the board')) : null);
  card.style?.setProperty('--c', questions(t).length ? 'var(--needs-you)' : boardTone(lane));
  // the whole card opens the ticket (at its question, when it has one); a link, ⋯ or a part keeps its own click
  card.addEventListener?.('click', e => { if (!e.target.closest('a,button,summary,details,[role="menu"],[role="dialog"]')) location.hash = ticketOpenHref(ticketOf(t.id) || t); });
  return card;
}
const COLUMN_EMPTY = {repeating:'Nothing repeats by itself', kept:'Nothing kept open. Keep open in a ticket’s ⋯ menu puts it here', open:'New tickets land here', ready:'Nothing picked to do next', active:'No helper is working right now', waiting:'No questions for you. All clear',
  blocked:'Nothing waits for a date', review:'Nothing to review', done:'Finished tickets land here', dropped:'Nothing set aside', superseded:'Nothing replaced by another ticket'};
// ORCH-152: the lanes a card can move to from its menu (Needs you comes only from a helper's question).
const BOARD_MOVES = window.DashHelpers.MOVE_CHOICES;
const CAPPED_LANES = BOARD_ROWS;  // every row: two rows of tiles, then "Show N more"
const boardLane = t => window.DashHelpers.laneOf(t, shown(t).status, questions(t).length > 0 && !parkedAsk(t));
// The bar over a scoped board: "In Release 27 › Parts of epic ORCH-546 Fast fix path · Done · 3 tickets, all levels".
function boardScopeBar(members) {
  const where = BOARD_ROWS.map(lane => [lane, members.filter(t => boardLane(t) === lane).length]).filter(([, n]) => n).map(([lane, n]) => n + ' ' + boardLaneName(lane).toLowerCase()).join(' · ');
  let head, up = null;
  if (boardScope.pair) {
    const [a, b] = boardScope.pair.map(ticketOf);
    head = h('p', {className:'scope-title'}, window.DashHelpers.keyTag(a, h), clean(a?.title), h('span', {className:'meta'}, ' ' + boardScope.words + ' '), window.DashHelpers.keyTag(b, h), clean(b?.title));
  } else {
    const root = ticketOf(boardScope.root), kind = boardKind(root), ups = boardAncestors(root), parts = boardChildren(tickets(), root);
    up = ups.length ? h('p', {className:'scope-up meta'}, 'In ', ups.map((p, i) => [i ? ' › ' : '', h('button', {type:'button', className:'tile-link', 'data-action':'board-scope', 'data-ticket':p.id}, (boardKind(p) && !clean(p.title).startsWith(boardKind(p)) ? boardKind(p) + ' ' : '') + boardShort(p.title, 32))])) : null;
    head = h('p', {className:'scope-title'}, 'Parts of ' + (kind ? kind.toLowerCase() + ' ' : ''), window.DashHelpers.keyTag(root, h), clean(root.title), ' ',
      h('span', {className:'chip outline sm'}, boardLaneName(boardLane(root))), parts.length ? boardPartsBar(root, parts, false) : null);
  }
  const count = boardScope.pair ? '' : members.length + (members.length === 1 ? ' ticket' : ' tickets') + ', all levels · ';
  return h('div', {className:'scope-bar', role:'status', 'data-key':'scope-bar'}, h('div', {className:'grow'}, up, head, h('p', {className:'meta'}, count + where)),
    h('button', {type:'button', className:'btn outline sm', 'data-action':'board-scope-clear', 'data-key':'scope-clear'}, 'Back to all tickets'));
}
function board() {
  // Won't do and Superseded tickets are hidden everywhere else; the board shows them in their own rows.
  const who = typeof state?.who === 'string' ? state.who : '';
  // "Part of" on the board shows the ticket and every ticket inside it (all levels), like a click on "Part of: …".
  if (ticketGroup && !boardScope) boardScope = {root:ticketGroup, group:true};
  if (boardScope?.group && ticketGroup !== boardScope.root) boardScope = null;
  if (boardScope && !boardScope.pair && !ticketOf(boardScope.root)) boardScope = null;
  const group = boardScope ? '' : ticketGroup;
  const dropped = filterTickets(ticketParents(array(state?.tickets).filter(t => t.status === 'dropped')), ticketSearch, ticketMine, who, ticketPerson, savedView(), group);
  let visible = shelfTickets(sorted([...filterTickets(ticketParents(pageRows()), ticketSearch, ticketMine, who, ticketPerson, savedView(), group), ...dropped]));
  const ongoing = ticketShelf === 'ongoing', laneOfCard = t => ongoing ? ongoingOf(t) : boardLane(t);
  if (!boardScope) visible = spaceOnly(visible);  // ORCH-4223: the Show menu's Space tickets, as on the list
  if (ticketTop && !boardScope) visible = topTickets(visible);  // O-14 D: a scoped board shows the parts the person asked for
  if (boardScope) {
    const ids = boardScope.pair ? new Set(boardScope.pair) : boardFamily(ticketOf(boardScope.root));
    visible = visible.filter(t => ids.has(t.id) && t.id !== boardScope.root);
  }
  const search = String(ticketSearch).trim(), cols = boardTileColumns();
  const rows = (ongoing ? ONGOING_GROUPS.map(([id]) => id) : BOARD_ROWS).map(status => {
    const label = boardLaneName(status), mine = window.DashHelpers.laneSorted(visible.filter(t => laneOfCard(t) === status), status);  // ORCH-156: the person's order
    // ORCH-523: Done counts every finished ticket (most are not on the page) and loads more as its end scrolls into view
    const fetchMore = status === 'done' && !boardScope && moreFinished(mine.length) ? loadFinished : null, total = boardScope ? mine.length : groupCount(status, mine.length);
    if (!mine.length && (boardScope || ['dropped', 'superseded'].includes(status))) return null;  // ORCH-240: empty set-aside rows take no room
    const folded = BOARD_FOLDED.includes(status) && !boardOpen.has(status) && !search && !boardScope;
    const capped = !boardScope && !search && mine.length > cols * 2;  // a search or a scope shows every hit
    const cap = capped && !boardMore.has(status) ? cols * 2 : mine.length;
    const body = !mine.length ? h('p', {className:'meta status-row-none'}, COLUMN_EMPTY[status])
      : folded ? h('button', {type:'button', className:'tile-link status-row-none', 'data-action':'board-open', 'data-lane':status, 'data-key':'board-open-' + status}, 'Show ' + total)
      : [h('div', {className:'tile-grid', 'data-key':'grid-' + status}, mine.slice(0, cap).map(t => boardCard(t, status))),
        capped || (BOARD_FOLDED.includes(status) && boardOpen.has(status)) ? h('div', {className:'row status-row-foot'},
          capped ? h('button', {type:'button', className:'btn ghost sm show-done', 'data-action':'board-more', 'data-lane':status, 'data-key':'board-more-' + status}, boardMore.has(status) ? 'Show fewer' : 'Show ' + (Math.max(mine.length, total) - cols * 2) + ' more') : null,
          BOARD_FOLDED.includes(status) && boardOpen.has(status) ? h('button', {type:'button', className:'btn ghost sm', 'data-action':'board-open', 'data-lane':status, 'data-key':'board-fold-' + status}, 'Fold') : null) : null,
        fetchMore && (!capped || boardMore.has(status)) ? moreMark('lane-' + status, 0, fetchMore) : null];
    const dot = boardDot(status);
    return h('section', {className:'status-row' + (mine.length ? '' : ' is-empty'), 'data-status':status, 'data-key':'col-' + status, 'aria-label':label + ', ' + total},
      h('div', {className:'status-row-h'}, dot, h('h2', {}, label), h('span', {className:'status-count count-n'}, String(total))),
      h('div', {className:'status-row-main', 'data-key':'col-body-' + status}, body));
  }).filter(Boolean);
  const members = boardScope ? visible : [];
  return h('div', {className:'board status-rows', 'data-key':'board'}, boardScope ? boardScopeBar(members) : null,
    h('div', {className:'status-rows-track', title:snapshot || ongoing ? null : 'Drag a tile to another row, or use its ⋯ menu'}, rows));
}
// Tiles glide to their new place after a move, a filter or "Show more" (render keeps them by key). Nothing moves with
// reduced motion.
function boardTileRects(root) {
  if (!root.querySelector('.status-rows')) return null;
  return new Map([...root.querySelectorAll('.ticket-tile[data-ticket]')].map(el => [el.dataset.ticket, el.getBoundingClientRect()]));
}
function boardGlide(root, before) {
  if (!before || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  root.querySelectorAll('.ticket-tile[data-ticket]').forEach(el => {
    const b = before.get(el.dataset.ticket);
    if (!b) { el.animate?.([{opacity:0, transform:'translateY(4px)'}, {opacity:1, transform:'none'}], {duration:200, easing:'cubic-bezier(0, 0.4, 0, 1)'}); return; }
    const a = el.getBoundingClientRect(), dx = b.left - a.left, dy = b.top - a.top;
    if ((dx || dy) && Math.abs(dy) < innerHeight * 2) el.animate?.([{transform:'translate(' + dx + 'px, ' + dy + 'px)'}, {transform:'none'}], {duration:200, easing:'cubic-bezier(0.4, 0, 0, 1)'});
  });
}
// "Replaced by ORCH-60" on a Superseded card.
function replacedLine(t) {
  if (t.status !== 'dropped' || !t.superseded_by) return null;
  const other = ticketOf(t.superseded_by);
  return h('p', {className:'meta ticket-sub', 'data-key':'replaced-' + t.id}, 'Replaced by ', other ? h('a', {href:href(other.id)}, other.key || clean(other.title)) : 'another ticket');
}
/* ORCH-156: the order inside a lane. The whole lane is sent first to last (every card keeps its place); the cards
   move at once and go back when the save fails. `before`: the card it lands above, null = the end of the lane. */
// Parents and parts of every ticket, worked out once per state (ORCH-523: each board card asked over all tickets).
// The same rules as DashHelpers.parentOf / childrenOf: the parent field (id or key), else a parent's children list.
let familyMemo = {of:null};
function familyOf() {
  if (familyMemo.of === state?.tickets) return familyMemo;
  const all = tickets(), byId = new Map(all.map(t => [t.id, t])), kids = new Map(), parent = new Map();
  for (const t of ticketParents(all)) if (t.parent && byId.has(t.parent)) parent.set(t.id, byId.get(t.parent));
  const add = (pid, c) => { if (pid === c.id) return; const list = kids.get(pid) || []; if (!list.includes(c)) list.push(c); kids.set(pid, list); };
  const byKey = new Map(all.filter(t => t.key).map(t => [String(t.key).toLowerCase(), t]));
  for (const c of all) { const p = c.parent && (byId.get(c.parent) || byKey.get(String(c.parent).toLowerCase())); if (p) add(p.id, c); }
  for (const p of all) for (const id of array(p.children)) if (byId.has(id)) add(p.id, byId.get(id));
  for (const list of kids.values()) list.sort(window.DashHelpers.creationOrder);
  familyMemo = {of:state?.tickets, kids, parent};
  return familyMemo;
}
// The ids of a lane in its order, once per state (every card's Move up / Move down asks).
let laneMemo = {of:null, runs:null, lanes:new Map()};
function laneIds(lane) {
  if (laneMemo.of !== state?.tickets || laneMemo.runs !== state?.runs) laneMemo = {of:state?.tickets, runs:state?.runs, lanes:new Map()};
  if (!laneMemo.lanes.has(lane)) laneMemo.lanes.set(lane, laneTickets(lane).map(t => t.id));
  return laneMemo.lanes.get(lane);
}
function laneTickets(lane) {
  return window.DashHelpers.laneSorted(sorted(array(state?.tickets).filter(t => boardLane(t) === lane)), lane);
}
function orderInLane(id, lane, before) {
  if (snapshot || !lane || locks.has('order-' + lane) || changeUnavailable()) return Promise.resolve();
  const was = laneTickets(lane).map(t => t.id), ids = window.DashHelpers.laneReorder(was, id, before);
  if (ids.join() === was.join()) return Promise.resolve();
  const old = new Map(array(state.tickets).map(t => [t.id, t.lane_order]));
  const place = new Map(ids.map((x, i) => [x, {lane, n:i + 1}]));
  state.tickets = state.tickets.map(t => place.has(t.id) ? {...t, lane_order:place.get(t.id)} : t);
  locks.add('order-' + lane); render();
  return act('ticket.order', {lane, tickets:ids}).then(result => {
    locks.delete('order-' + lane);
    if (!result.ok) {
      state.tickets = state.tickets.map(t => place.has(t.id) ? {...t, lane_order:old.get(t.id)} : t);
      window.orch.toast(changeError(result), 'error');
    }
    render();
  });
}
// Move up / Move down in the card menu: the same order by keyboard, no dragging needed.
function laneStep(id, lane, step) {
  const ids = laneTickets(lane).map(t => t.id), at = ids.indexOf(id);
  if (at < 0) return Promise.resolve();
  if (step < 0) return at > 0 ? orderInLane(id, lane, ids[at - 1]) : Promise.resolve();
  return at < ids.length - 1 ? orderInLane(id, lane, ids[at + 2] ?? null) : Promise.resolve();
}
function laneOrderItems(t, lane) {
  if (!lane) return null;
  const ids = laneIds(lane), at = ids.indexOf(t.id);
  if (at < 0 || ids.length < 2) return null;
  return [['up', 'Move up', at > 0], ['down', 'Move down', at < ids.length - 1]].filter(x => x[2]).map(([dir, label]) =>
    h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-action':'lane-' + dir, 'data-ticket':t.id, 'data-lane':lane, 'data-key':'lane-' + dir + '-' + t.id}, label));
}
/* ORCH-152: a move to a lane. Waiting asks for the date it waits until, Superseded for the ticket that replaces it;
   every other lane moves at once (with Undo). */
function moveToLane(id, lane, from) {
  const t = ticketOf(id);
  if (!t || snapshot) return Promise.resolve();
  if (lane === 'blocked') return askWaitUntil(t, from);
  if (lane === 'superseded') return askReplacedBy(t, from);
  const data = window.DashHelpers.laneMove(lane);
  if (!data) return Promise.resolve();
  const {status, ...more} = data;
  if (lane === 'dropped' && t.status === 'dropped' && !t.superseded_by) return Promise.resolve();
  return moveTicket(id, status, false, lane === 'dropped' && !t.superseded_by ? {} : {data:more});
}
// Quick choices for Waiting, all at 09:00 local time: one click each.
function waitChoices(now = new Date()) {
  const at = days => { const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + days, 9, 0); return d; };
  const monday = (8 - now.getDay()) % 7 || 7;
  return [['Tomorrow', at(1)], ['Next Monday', at(monday)], ['In a week', at(7)]];
}
const utcStamp = d => d.toISOString().replace(/\.\d{3}Z$/, 'Z');
function askWaitUntil(t, from) {
  const {d, actions} = dialog('Wait until when?');
  // ORCH-235: what it waits for (optional), shown on the ticket next to the date
  const why = h('input', {className:'input', type:'text', maxLength:200, id:'wait-why-' + t.id, 'data-key':'wait-why', placeholder:'For example: the price list from the supplier'});
  const done = until => {
    window.orch.close(d);
    const reason = why.value.trim(), wait = {kind:'time', until:utcStamp(until), ...(reason ? {ref:reason} : {})};
    return moveTicket(t.id, 'waiting', false, {data:{waiting_on:wait}});
  };
  const input = h('input', {className:'input', type:'datetime-local', id:'wait-until-' + t.id, 'data-key':'wait-until'});
  const error = h('p', {className:'meta bad', role:'alert', hidden:true});
  const quick = h('div', {className:'row wrap'}, waitChoices().map(([label, at]) => { const when = window.UI?.stamp ? window.UI.stamp(at) : ''; return button(when ? when.charAt(0).toUpperCase() + when.slice(1) : label, 'outline sm', () => done(at)); }));
  const save = button('Wait', 'primary', () => {
    const at = input.value ? new Date(input.value) : null;
    if (!at || Number.isNaN(at.getTime()) || at <= new Date()) { error.textContent = 'Pick a day and time in the future.'; error.hidden = false; input.focus(); return; }
    done(at);
  });
  actions.append(save);
  d.append(h('div', {className:'stack'}, h('p', {className:'meta'}, clean(t.title)),
    h('label', {className:'field', for:why.id}, 'What does it wait for?', why), quick,
    h('label', {className:'field', for:input.id}, 'Or pick a day and time', input), error,
    h('p', {className:'meta'}, 'On that day it shows on Home again.')), actions);
  d.showModal();
  return Promise.resolve();
}
// ORCH-2431: "Not now" on a question: the ticket is parked. It asks nothing on Home or Review until the day picked
// here, or until the person brings it back (Home, Parked). Its question is kept. One click per choice, with Undo.
const NOT_NOW = 'Not now';
// ORCH-3005: park a ticket until a day, or until the person brings it back (at = null); Review's one Later uses it
function parkUntil(t, at) {
  if (!t || snapshot) return Promise.resolve();
  const wait = at ? {kind:'time', until:utcStamp(at), ref:NOT_NOW} : {kind:'external', ref:NOT_NOW};
  return moveTicket(t.id, 'waiting', false, {data:{waiting_on:wait}});
}
function askNotNow(t) {
  if (!t || snapshot) return Promise.resolve();
  const {d, actions} = dialog('Bring it back when?');
  const day = at => { window.orch.close(d); return parkUntil(t, at); };
  const input = h('input', {className:'input', type:'datetime-local', id:'not-now-until-' + t.id, 'data-key':'not-now-until'});
  const error = h('p', {className:'meta bad', role:'alert', hidden:true});
  const quick = h('div', {className:'row wrap'}, waitChoices().map(([label, at]) => { const when = window.UI?.stamp ? window.UI.stamp(at) : ''; const b = button(when ? when.charAt(0).toUpperCase() + when.slice(1) : label, 'outline sm', () => day(at)); b.dataset.key = 'not-now-day'; return b; }));
  const hand = button('When I bring it back', 'outline sm', () => day(null));
  hand.dataset.key = 'not-now-hand';
  quick.append(hand);
  const save = button('Park until then', 'primary', () => {
    const at = input.value ? new Date(input.value) : null;
    if (!at || Number.isNaN(at.getTime()) || at <= new Date()) { error.textContent = 'Pick a day and time in the future.'; error.hidden = false; input.focus(); return; }
    day(at);
  });
  actions.append(save);
  d.append(h('div', {className:'stack'}, h('p', {className:'meta'}, clean(t.title)), quick,
    h('label', {className:'field', for:input.id}, 'Or pick a day and time', input), error,
    h('p', {className:'meta'}, 'Until then it asks nothing on Home or Review. The question is kept; you find the ticket under Parked on Home.')), actions);
  d.showModal();
  return Promise.resolve();
}
// Bring a parked ticket back (ORCH-2431): one in Backlog moves to To do; a waiting one waits on its open question
// again (so the question shows), else it goes on (Working).
function bringBack(t) {
  if (!t) return Promise.resolve();
  if (t.status === 'open') return moveTicket(t.id, 'ready');
  const q = array(t.questions).find(x => x && x.answer == null && !x.taken_back);
  return q ? moveTicket(t.id, 'waiting', false, {data:{waiting_on:{kind:'question', ref:q.id}}}) : moveTicket(t.id, 'active');
}
function askReplacedBy(t, from) {
  const {d, actions} = dialog('Which ticket replaces it?');
  const others = sorted(tickets().filter(o => o.id !== t.id && activeTicket(o)));
  const select = h('select', {className:'input', id:'replaced-by-' + t.id, 'data-key':'replaced-by'},
    h('option', {value:''}, 'Choose a ticket'), others.map(o => h('option', {value:o.id}, (o.key ? o.key + ' ' : '') + clean(o.title))));
  const error = h('p', {className:'meta bad', role:'alert', hidden:true});
  const save = button('Move to Superseded', 'primary', () => {
    if (!select.value) { error.textContent = 'Choose the ticket that replaces it.'; error.hidden = false; select.focus(); return; }
    window.orch.close(d);
    moveTicket(t.id, 'dropped', false, {data:{superseded_by:select.value}});
  });
  actions.append(save);
  d.append(h('div', {className:'stack'}, h('p', {className:'meta'}, clean(t.title)),
    h('label', {className:'field', for:select.id}, 'Replaced by', select), error), actions);
  d.showModal();
  select.focus();
  return Promise.resolve();
}
const movePending = new Map();
/* ORCH-5706: the calls that set every wait of a Waiting ticket again, for Undo of a move: the time first, then each
   ticket, pull request or outside thing, a question of its own last. [] when one of them cannot be set from a page (a
   start orch holds, an epic's sub-tickets): Undo then says so instead of leaving a part out in silence. */
function waitSteps(t) {
  const w0 = t.waiting_on, kept = Array.isArray(t.waits) ? t.waits : [], all = !kept.length ? [w0] : w0.kind === 'question' ? [...kept, w0] : kept;
  const only = (w, ...keys) => Object.keys(w).every(k => ['kind', 'ref', ...keys].includes(k));
  const first = [], then = [], last = [];
  for (const w of all) {
    if (w?.kind === 'time' && only(w, 'until')) first.push({patch:w});
    else if (w?.kind === 'question' && only(w)) last.push({patch:w});
    else if (w?.kind === 'external' && only(w)) then.push(all.length === 1 ? {patch:w} : {wait:{kind:'external', on:w.ref}});
    else if (w?.kind === 'pr' && only(w)) then.push({wait:{kind:'pr', on:w.ref}});
    else if (w?.kind === 'ticket' && only(w, 'on', 'at', 'workspace') && ['review', 'done'].includes(w.on)) then.push({wait:{on:w.ref, event:w.on, ...(w.workspace ? {workspace:w.workspace} : {})}});
    else return [];
  }
  return [...first, ...then, ...last];
}
// What Undo needs to put a ticket back in the lane it is in now: its waits, or the ticket that replaces it.
const undoOf = t => t.status === 'waiting' && t.waiting_on ? {data:{waiting_on:t.waiting_on}, waits:waitSteps(t)} : t.status === 'dropped' && t.superseded_by ? {data:{superseded_by:t.superseded_by}} : {data:{}};
// Optimistic: the card moves and the notice (with Undo) shows at once; a failed save puts the card back.
// `extra`: more arguments of the change (Accept on a ticket in Review sends the review tip it showed).
function offerStart(id) {
  const toast = window.orch.toast('No helper is working on it yet.', 'ok');
  if (!toast?.querySelector) return;
  // the one Start button (ORCH-475): one click starts, the caret opens the Start choice, Starting… until it runs
  const start = h('span', {className:'start-host', 'data-action':'offer-start'});
  const look = {align:'start'};
  look.style = 'ghost';  // a quiet button in a notice
  if (!startButtonIn(start, ticketOf(id), look)) return;
  toastAction(toast, start);
}
/* ORCH-5893: the words about pull requests not merged yet, for one ticket or many; '' when there are none. */
const unmergedOf = list => list.filter(t => t?.unmerged?.count > 0 && t.status !== 'done');
function unmergedWords(list) {
  const open = unmergedOf(list);
  if (!open.length) return '';
  const said = String(open[0].unmerged.text || '');
  const what = list.length === 1 ? said[0].toUpperCase() + said.slice(1) + '. '
    : (open.length === 1 ? '1 ticket has' : open.length + ' tickets have') + ' a pull request that is not merged yet: ' + open.slice(0, 3).map(t => t.key || clean(t.title)).join(', ') + (open.length > 3 ? ' and ' + (open.length - 3) + ' more' : '') + '. ';
  return what + 'Nobody looks after the merge once the ticket is Done.';
}
/* ORCH-235: Done on a ticket whose sub-tickets are not all finished asks once (no typed word): "Mark Done anyway"
   or Cancel. ORCH-5893: the same for a pull request not merged yet, in the same window. Resolves true to go on. */
function confirmOpenKids(t, open, unmerged = '') {
  return new Promise(resolve => {
    const {d, actions} = dialog(open.length ? 'Mark Done with open sub-tickets?' : 'Mark Done before the merge?');
    let yes = false;
    d.addEventListener('close', () => resolve(yes));
    const names = open.slice(0, 3).map(k => k.key || clean(k.title)).join(', ') + (open.length > 3 ? ' and ' + (open.length - 3) + ' more' : '');
    actions.append(button('Mark Done anyway', 'primary', () => { yes = true; window.orch.close(d); }));
    d.append(h('div', {className:'stack'}, h('p', {className:'meta'}, clean(t.title)),
      open.length ? h('p', {}, (open.length === 1 ? '1 sub-ticket is' : open.length + ' sub-tickets are') + ' not done yet: ' + names + '. ' + (open.length === 1 ? 'It stays open.' : 'They stay open.')) : null,
      unmerged ? h('p', {}, unmerged) : null), actions);
    d.showModal();
  });
}
// ORCH-2149 (1): a button in a toast (Undo, Start helper) sits before its Dismiss button. The master toast's
// Dismiss carries its word, the older one an aria-label; with neither the button goes last. It was looked up by
// the aria-label only, so 'Moved to Done' had no Undo.
function toastAction(toast, button) {
  const all = toast?.querySelectorAll ? [...toast.querySelectorAll('button')] : [];
  const dismiss = all.find(b => b.getAttribute?.('aria-label') === 'Dismiss notification' || b.textContent === 'Dismiss');
  if (dismiss) dismiss.before(button); else toast?.append?.(button);
}
function moveTicket(id, status, undoing = false, extra = {}) {
  if (status === 'done' && !undoing && extra.quiet !== true && !extra.kids_ok) {
    const t = ticketOf(id), open = t && t.status !== 'done' && window.DashHelpers?.childrenOf ? window.DashHelpers.childrenOf(tickets(), t).filter(activeTicket) : [];
    const unmerged = t ? unmergedWords([t]) : '';
    if ((open.length || unmerged) && !snapshot) return confirmOpenKids(t, open, unmerged).then(yes => yes ? moveTicket(id, status, false, {...extra, kids_ok:true}) : undefined);
  }
  if ('kids_ok' in extra) { extra = {...extra}; delete extra.kids_ok; }
  const quiet = extra.quiet === true;  // the caller shows one toast for a whole batch
  if ('quiet' in extra) { extra = {...extra}; delete extra.quiet; }
  if (status === 'done' && !extra.review_tip) extra = {...extra, review_tip:'none'}; // this view showed no review tip
  const more = extra.data || {};  // ORCH-152: a wait date or the replacing ticket, written with the status
  if ('data' in extra) { extra = {...extra}; delete extra.data; }
  const waits = extra.waits;  // ORCH-5706: Undo sets every wait again (waitSteps)
  if ('waits' in extra) { extra = {...extra}; delete extra.waits; }
  const t = ticketOf(id), lock = 'status-' + id;
  const same = t && t.status === status && Object.keys(more).every(k => JSON.stringify(t[k] ?? null) === JSON.stringify(more[k]));
  if (!t || same || snapshot || locks.has(lock) || changeUnavailable()) return Promise.resolve();
  const previous = t.status, revision = t.revision;
  // Undo puts back what the lane needed: the wait of a waiting ticket, the replacing ticket of a Superseded one.
  const back = undoOf(t), before = back.data;
  locks.add(lock);
  const set = (value, fields = {}) => { state.tickets = state.tickets.map(x => x.id === id ? {...x, status:value, ...(value !== 'waiting' ? {waiting_on:null} : {}), ...(value !== 'dropped' ? {superseded_by:undefined} : {}), ...fields} : x); };
  document.querySelectorAll('[data-key="ticket-' + id + '"],[data-key="family-' + id + '"]').forEach(n => n.classList.add('status-leaving'));
  set(status, more);
  const unfade = () => document.querySelectorAll('.status-leaving').forEach(n => n.classList.remove('status-leaving'));
  const fade = new Promise(resolve => setTimeout(resolve, matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 160)).then(() => { unfade(); render(); });
  const lanes = window.DashHelpers?.LANES, lane = lanes && window.DashHelpers.laneOf({...t, status, ...more}, status, false);
  const label = (lanes && lanes.find(([id]) => id === lane)?.[1]) || STATUS_CHOICES.find(([value]) => value === status)?.[1] || status;
  const toast = quiet ? null : window.orch.toast(undoing ? 'Moved back' : 'Moved to ' + label, 'ok');
  if (!undoing && toast?.querySelector) {
    const undo = h('button', {type:'button', className:'btn ghost sm', 'data-action':'undo-move'}, 'Undo');
    undo.addEventListener('click', async () => { toast.remove(); await movePending.get(id); moveTicket(id, previous, true, back); });
    toastAction(toast, undo);
  }
  const run = (async () => {
    let result, saved = 0;
    const patch = data => actRetry('ticket.patch', () => ({...extra, ticket:id, data, if_revision:(ticketOf(id) || t).revision || revision}), () => { const now = ticketOf(id); return !!now && (saved > 0 || now.status === previous); });
    try {
      if (!waits) result = await patch({status, ...more});
      else if (!waits.length) result = {ok:false, status:400, text:'What it waited for cannot be set again from here.'};
      else for (const step of waits) {
        result = step.patch ? await patch({status, waiting_on:step.patch}) : await actRetry('ticket.wait', () => ({ticket:id, ...step.wait, ...(saved ? {also:true} : {})}), () => !!ticketOf(id));
        if (!result.ok) break;
        saved++;
      }
    }
    catch (err) { result = {ok:false, status:0, text:String(err?.message || err)}; }
    await fade;
    locks.delete(lock);
    if (!result.ok) {
      if (!saved) set(previous, before);  // a wait that was set before the refused one stays
      toast?.remove?.();
      window.orch.toast((undoing ? (t.key || String(t.title || '')) + ' could not be put back as it was. ' : '') + changeError(result), 'error');
    }
    unfade();
    render();
    // ORCH-248 (owner 17 Nov): a move to Working by hand starts no helper; offer Start instead of the silent fall back to To do.
    if (result.ok && status === 'active' && !undoing && !quiet && state.runs?.[id]?.running !== true) offerStart(id);
  })();
  movePending.set(id, run);
  run.finally(() => { if (movePending.get(id) === run) movePending.delete(id); });
  return run;
}
// ORCH-2581: Keep open (on = true) puts a ticket in Ongoing, Stop keeping open takes it back to Work. The toast says
// where it went and offers Undo; a refused save puts the mark back.
function keepOpen(id, on, undoing = false) {
  const t = ticketOf(id), lock = 'keep-' + id;
  if (!t || snapshot || locks.has(lock) || changeUnavailable() || (t.kept_open === true) === on) return Promise.resolve();
  locks.add(lock);
  const set = value => { state.tickets = state.tickets.map(x => x.id === id ? {...x, kept_open:value || undefined} : x); };
  set(on); render();
  const toast = window.orch.toast(undoing ? 'Moved back' : on ? 'Moved to Ongoing' : 'Moved to Work', 'ok');
  if (!undoing && toast?.querySelector) {
    const undo = h('button', {type:'button', className:'btn ghost sm', 'data-action':'undo-keep'}, 'Undo');
    undo.addEventListener('click', async () => { toast.remove(); await keepSaving.get(id); keepOpen(id, !on, true); });
    toastAction(toast, undo);
  }
  const run = (async () => {
    let result;
    try { result = await actRetry('ticket.edit', () => ({ticket:id, kept_open:on, if_revision:(ticketOf(id) || t).revision}), () => { const now = ticketOf(id); return !!now; }); }
    catch (err) { result = {ok:false, status:0, text:String(err?.message || err)}; }
    locks.delete(lock);
    if (!result.ok) { set(!on); toast?.remove?.(); window.orch.toast(changeError(result), 'error'); }
    render();
  })();
  keepSaving.set(id, run);
  run.finally(() => { if (keepSaving.get(id) === run) keepSaving.delete(id); });
  return run;
}
const keepSaving = new Map();
const GROUP_ORDER = ['waiting', 'review', 'active', 'trouble', 'built', 'ready', 'blocked', 'open', 'done'];
const groupOrder = () => ticketShelf === 'ongoing' ? ONGOING_GROUPS.map(([id]) => id) : GROUP_ORDER;  // ORCH-2581
// Ongoing has no release groups: a release is work that gets finished.
const shelfReleases = visible => ticketShelf === 'ongoing' ? {groups:[], inRelease:new Set()} : releaseGroups(visible);
// Built starts folded: nothing to do there. A view (a chip) opens its groups and has folds of its own.
const foldedGroups = new Set(['built']), searchFolds = new Set(), viewFolds = new Set();
let viewFoldsOf = '';
let foldSeen = false;
// O-13 (ORCH-2438): a click on a group line reads what is folded NOW. The page keeps the button of the last draw
// (reconcile, by data-key) with the click it got then, so a click that remembered "open" from its own draw folded the
// group again and again: a closed group never opened. While a search is typed the folds are that search's own.
const groupFolds = () => {
  const view = savedView();
  if (view !== viewFoldsOf) { viewFoldsOf = view; viewFolds.clear(); }
  return String(ticketSearch).trim() ? searchFolds : view ? viewFolds : foldedGroups;
};
function toggleGroup(status) {
  const folds = groupFolds();
  if (folds.has(status)) folds.delete(status); else folds.add(status);
  render();
}
// ORCH-4223: the server counts every hit; the rows the Show menu hides (Space tickets, sub-tickets) are taken off, so the
// head says what the list shows beside the button's "N hidden"
const searchHead = n => { const q = String(ticketSearch).trim(); if (q && searchServed() && !savedView()) n = Math.max(n, hits.total - (ticketSpaces ? 0 : spacesHidden()) - (ticketTop ? topHidden() : 0)); return q ? n + (n === 1 ? ' ticket matches “' : ' tickets match “') + q + '”' : 'Ticket · ' + n; };
// The number on a group: for Done the server's count when only part of the finished tickets are here (ORCH-523).
const groupCount = (status, n) => status === 'done' && !savedView() && !String(ticketSearch).trim() ? Math.max(n, finishedTotal() || 0) : n;
const searchMore = () => searchServed() && hits.next != null ? () => searchPage(hits.key, hits.next) : null;
// One line inside a group (ORCH-4985): its name, its number, a few words, and its tickets under it when it is open.
function partRows(p, cols, has) {
  const shut = partFolded(p), out = [];
  partShut.set(p.id, shut);
  const toggle = h('button', {type:'button', className:'part-toggle', 'aria-expanded':String(!shut), 'data-key':'part-toggle-' + p.id}, h('span', {'aria-hidden':'true'}, shut ? '› ' : '⌄ '), p.label + ' ', h('span', {className:'meta'}, String(p.tickets.length)),
    p.note ? h('span', {className:'group-note' + (p.warn ? ' is-warn' : '')}, '· ' + p.note) : null);
  toggle.addEventListener('click', () => togglePart(p));
  out.push(h('tr', {className:'part-row', 'data-key':'part-' + p.id}, h('th', {colSpan:cols}, toggle)));
  if (shut) return out;
  const rows = window.DashHelpers.treeRows(p.tickets), roots = rows.map((row, i) => ({row, i})).filter(({row}) => row.depth === 0), cap = capOf('list-' + p.id);
  for (const {i} of roots.slice(0, cap)) out.push(treeBranch(rows, i, p.id, has));
  if (roots.length > cap) out.push(h('tr', {className:'group-row', 'data-key':'more-row-' + p.id}, h('td', {colSpan:cols}, moreMark('list-' + p.id, roots.length - cap))));
  return out;
}
function ticketTable(visible) {
  const rel = shelfReleases(visible), groups = ticketGroups(visible.filter(t => !rel.inRelease.has(t.id)));
  if (!foldSeen) { foldSeen = true; if (groupCount('done', groups.find(g => g.status === 'done')?.tickets.length || 0) > 5) foldedGroups.add('done'); }
  // ORCH-4802: Due and Time · cost are columns only when some loaded ticket has one; a column of dashes takes the
  // title's room
  const loaded = [...tickets(), ...visible];
  const has = {due:loaded.some(t => t.due), spend:loaded.some(t => window.DashHelpers.spendWords(t.spend))};
  const body = [], cols = (picking() ? 8 : 7) - (has.due ? 0 : 1) - (has.spend ? 0 : 1);
  releaseFolds(rel.groups);
  for (const group of rel.groups) {
    const status = group.status, rows = window.DashHelpers.treeRows(group.tickets);
    const folded = groupFolds().has(status);
    const toggle = h('button', {type:'button', className:'group-toggle', 'aria-expanded':String(!folded), 'data-key':'group-toggle-' + status}, h('span', {'aria-hidden':'true'}, folded ? '› ' : '⌄ '), group.title + ' ', h('span', {className:'meta'}, releaseCount(group)));
    toggle.addEventListener('click', () => toggleGroup(status));
    body.push(h('tr', {className:'group-row', 'data-key':'group-' + status}, h('th', {colSpan:cols}, h('div', {className:'group-head'}, toggle, folded ? null : releaseOpen(group)))));
    if (folded) continue;
    const roots = rows.map((row, i) => ({row, i})).filter(({row}) => row.depth === 0), cap = capOf('list-' + status);
    for (const {i} of roots.slice(0, cap)) body.push(treeBranch(rows, i, status, has));
    if (roots.length > cap) body.push(h('tr', {className:'group-row', 'data-key':'more-row-' + status}, h('td', {colSpan:cols}, moreMark('list-' + status, roots.length - cap))));
  }
  for (const status of groupOrder()) {
    const group = groups.find(g => g.status === status), rows = window.DashHelpers.treeRows(group.tickets);
    const roots = rows.map((row, i) => ({row, i})).filter(({row}) => row.depth === 0);
    if (!roots.length && !(status === 'done' && moreFinished(0))) continue;  // Done shows with the server's count (ORCH-523)
    // a search shows its hits: every group opens while a search is typed; folding then lasts for that search (ORCH-58)
    const folds = groupFolds(), parts = groupParts(group), note = groupNote(group);
    const [icon] = STATUS_BADGE[status] || STATUS_BADGE.open, folded = folds.has(status);
    const toggle = h('button', {type:'button', className:'group-toggle', 'aria-expanded':String(!folded), 'data-key':'group-toggle-' + status}, h('span', {'aria-hidden':'true'}, (folded ? '› ' : '⌄ ') + icon + ' '), group.title + ' ', h('span', {className:'meta'}, String(groupCount(status, group.tickets.length))), note ? h('span', {className:'group-note'}, '· ' + note) : null);
    toggle.addEventListener('click', () => toggleGroup(status));
    body.push(h('tr', {className:'group-row', 'data-key':'group-' + status}, h('th', {colSpan:cols}, h('div', {className:'group-head'}, toggle))));
    if (folded) continue;
    if (parts) {
      for (const p of parts) body.push(...partRows(p, cols, has));
      continue;
    }
    const cap = capOf('list-' + status), fetchMore = status === 'done' && moreFinished(group.tickets.length) ? loadFinished : null;
    for (const {i} of roots.slice(0, cap)) body.push(treeBranch(rows, i, status, has));
    if (roots.length > cap || fetchMore) body.push(h('tr', {className:'group-row', 'data-key':'more-row-' + status}, h('td', {colSpan:cols}, moreMark('list-' + status, roots.length - cap, fetchMore))));
  }
  const more = searchMore();
  if (more) body.push(h('tr', {className:'group-row', 'data-key':'more-row-search'}, h('td', {colSpan:cols}, moreMark('search', 0, more))));
  // This week: one total line of helper time and money under the table
  if (savedView() === 'this-week' && has.spend) {
    const total = window.DashHelpers.spendTotal(visible);
    body.push(h('tr', {className:'group-row', 'data-key':'week-total'}, h('th', {colSpan:(picking() ? 1 : 0) + (has.due ? 3 : 2)}, h('span', {className:'meta'}, 'This week')),
      h('th', {className:'numeric'}, h('span', {className:'meta'}, window.DashHelpers.spendWords(total) || '–')), h('th', {colSpan:3})));
  }
  const heads = [[searchHead(unfiltered() ? Math.max(0, workCount() - (ticketSpaces ? 0 : spacesHidden())) : visible.length), ''], ...(has.due ? [['Due', '']] : []), ['Tasks', ''], ...(has.spend ? [['Time · cost', 'numeric']] : []), ['Last change', ''], ['State', '']];
  return h('div', {className:'table-wrap', 'data-key':'ticket-table'}, h('table', {className:'ticket-table'},
    h('thead', {}, h('tr', {}, pickAll(visible), heads.map(([label, cls]) => h('th', {scope:'col', className:cls || null}, label)), h('th', {scope:'col'}, h('span', {className:'sr-only'}, 'Actions')))),
    h('tbody', {}, body)));
}
/* ORCH-2034: pick several rows and set Status, Priority or Epic for all of them in one click. The same paths as one
   ticket (R4.3): moveTicket (ticket.patch) for the status, ticket.edit for priority and epic. One notice with Undo for
   the batch. Wide screens only (the phone list has no checkboxes); never on a shared copy. */
const picked = new Set();
let bulkSaving = '';
const picking = () => !snapshot && !!window.UI?.bulkBar;
// Waiting and Superseded ask something per ticket (a date, the replacing ticket): those stay on each ticket's Move to.
const BULK_STATUS = () => MOVE_CHOICES.filter(([lane]) => lane !== 'blocked' && lane !== 'superseded');
const BULK_PRIORITY = [['high', 'High'], ['normal', 'Normal'], ['low', 'Low']];
const shownIds = visible => new Set(visible.map(t => t.id));
function pickBox(id, on, label, mixed = false) {
  const box = h('input', {type:'checkbox', 'data-pick':id, 'data-mixed':mixed ? 'true' : null, 'aria-label':label, checked:on ? '' : null});
  box.indeterminate = mixed;
  return h('label', {className:'row-pick'}, box);
}
// ORCH-5117: the bar stands after the whole table, so a ticked row has its own short way there: the next Tab stop
// (.row-go, seen only while it holds the keyboard) moves the keyboard to the bar.
function pickCell(t) {
  if (!picking()) return null;
  const on = picked.has(t.id);
  return h('td', {className:'pick-cell'}, pickBox(t.id, on, 'Select ' + clean(t.title)),
    on ? h('button', {type:'button', className:'btn outline sm row-go', 'data-action':'bulk-go', 'data-ticket':t.id, 'data-key':'bulk-go-' + t.id}, 'Change ' + ticketsWord(picked.size)) : null);
}
function pickAll(visible) {
  if (!picking()) return null;
  const ids = shownIds(visible), n = [...picked].filter(id => ids.has(id)).length;
  return h('th', {scope:'col', className:'pick-cell'}, pickBox('*', n > 0 && n === ids.size, 'Select all shown tickets', n > 0 && n < ids.size));
}
let pickedAt = '';  // the row the keyboard goes back to when the bar leaves: the last one ticked, or the one it came from
function bulkGo(id) { pickedAt = id; document.querySelector('[data-key="ticket-bulk"] summary')?.focus(); }
// Clear and Escape: nothing is ticked any more. A keyboard that stood in the bar goes back to its row, never to <body>.
function bulkClear(scroll = true) {
  picked.clear(); render();
  if (typeof document !== 'object' || (document.activeElement && document.activeElement !== document.body)) return;
  [...document.querySelectorAll('input[data-pick]')].find(x => x.dataset.pick === pickedAt)?.focus({preventScroll:!scroll});
}
// Escape on the page clears the ticks; a text field, an open window and a running save keep their own Escape.
function bulkEscape(at) {
  if (!picked.size || bulkSaving || !document.querySelector('[data-key="ticket-bulk"]') || document.querySelector('dialog[open]')) return false;
  if (at !== document.body && !at?.closest?.('main')) return false;
  if (at.closest('input:not([type="checkbox"]),textarea,select,[contenteditable]')) return false;
  bulkClear();
  return true;
}
// A tick in the list (app.js sends every change of a [data-pick] box here). '*' = every shown ticket.
function pickTicket(id, on) {
  pickedAt = id;
  if (id === '*') { const ids = shownIds(filteredTickets()); if (on) ids.forEach(x => picked.add(x)); else picked.clear(); }
  else if (on) picked.add(id); else picked.delete(id);
  render();
}
function bulkMenu(label, field, items, note) {
  return h('details', {className:'menu', 'data-key':'bulk-' + field}, h('summary', {className:'btn outline sm'}, label, window.UI.chevron ? window.UI.chevron() : null),
    h('div', {className:'menu-pop', role:'menu', 'aria-label':label},
      items.length ? items.map(([value, word]) => h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-action':'bulk-set', 'data-field':field, 'data-value':value, 'data-key':'bulk-' + field + '-' + value}, word))
        : h('p', {className:'meta'}, note)));
}
// Open epics a picked ticket can go into: never a picked ticket itself or one inside a picked ticket.
function bulkEpics() {
  const all = ticketParents(tickets()), byId = new Map(all.map(t => [t.id, t]));
  const inside = t => { for (let x = t, n = 0; x && n < 50; x = byId.get(x.parent), n++) if (picked.has(x.id)) return true; return false; };
  return sorted(all.filter(t => t.epic && activeTicket(t) && !inside(t)));
}
function bulkBar(visible) {
  if (!picking()) return null;
  const ids = shownIds(visible);
  for (const id of [...picked]) if (!ids.has(id)) picked.delete(id);  // only rows that are shown stay picked
  if (!picked.size) return null;
  const epics = bulkEpics().map(t => [t.id, [t.key, boardShort(t.title, 48)].filter(Boolean).join(' ')]);
  const bar = window.UI.bulkBar({key:'ticket-bulk', label:'Selected tickets', count:picked.size, busy:bulkSaving || null,
    actions:[bulkMenu('Status', 'status', BULK_STATUS()), bulkMenu('Priority', 'priority', BULK_PRIORITY),
      bulkMenu('Epic', 'parent', epics.length ? [...epics, ['', 'Not in an epic']] : [['', 'Not in an epic']])],
    clear:h('button', {type:'button', className:'btn ghost sm', 'data-action':'bulk-clear'}, 'Clear')});
  bar.classList.add('wide-only');
  return bar;
}
// Run `job` for every ticket, four at a time, with "Saving n of N…" in the bar. Resolves to the tickets that saved.
async function bulkRun(list, job) {
  let next = 0, done = 0;
  const ok = [], step = () => { bulkSaving = 'Saving ' + Math.min(done + 1, list.length) + ' of ' + list.length + '…'; render(); };
  step();
  const worker = async () => { while (next < list.length) { const t = list[next++]; if (await job(t)) ok.push(t); done++; step(); } };
  try { await Promise.all(Array.from({length:Math.min(4, list.length)}, worker)); }
  finally { bulkSaving = ''; render(); }
  return ok;
}
const ticketsWord = n => n === 1 ? '1 ticket' : n + ' tickets';
function bulkNotice(text, ok, failed, undo) {
  if (ok.length) {
    const toast = window.orch.toast(text, 'ok');
    if (undo && toast?.querySelector) {
      const back = h('button', {type:'button', className:'btn ghost sm', 'data-action':'undo-move'}, 'Undo');
      back.addEventListener('click', () => { toast.remove(); undo(); });
      toastAction(toast, back);
    }
  }
  if (failed) window.orch.toast((failed === 1 ? '1 ticket' : failed + ' tickets') + ' could not be saved. Try again, or change them on their tickets.', 'error');
}
async function bulkStatus(lane) {
  const data = window.DashHelpers.laneMove(lane), word = (MOVE_CHOICES.find(([id]) => id === lane) || [])[1];
  if (!data || !word) return;
  const {status, ...more} = data;
  const list = [...picked].map(ticketOf).filter(t => t && !(t.status === status && (lane !== 'dropped' || !t.superseded_by)));
  if (!list.length) { window.orch.toast('Nothing to change: the selected tickets are in ' + word + ' already', 'ok'); return; }
  if (status === 'done' && window.DashHelpers?.childrenOf) {
    const open = list.flatMap(t => window.DashHelpers.childrenOf(tickets(), t)).filter(k => activeTicket(k) && !picked.has(k.id)), unmerged = unmergedWords(list);
    if ((open.length || unmerged) && !await confirmOpenKids({title:ticketsWord(list.length) + ' selected'}, [...new Map(open.map(k => [k.id, k])).values()], unmerged)) return;
  }
  const was = new Map(list.map(t => [t.id, {status:t.status, back:undoOf(t)}]));
  const ok = await bulkRun(list, async t => { await moveTicket(t.id, status, false, {quiet:true, data:lane === 'dropped' && !t.superseded_by ? {} : more}); return ticketOf(t.id)?.status === status; });
  bulkNotice('Moved ' + ticketsWord(ok.length) + ' to ' + word, ok, list.length - ok.length,
    () => bulkRun(ok, async t => { const b = was.get(t.id); await moveTicket(t.id, b.status, true, {...b.back, quiet:true}); return true; }));
}
// priority and epic: ticket.edit, as the ticket page's Priority and Part of fields
// A 409 (the ticket changed since this page read it, e.g. by the status just set) reads the state again and tries once
// more, as long as the field still has the value it had before.
const editTicket = (t, args, still) => actRetry('ticket.edit', () => ({ticket:t.id, ...args, if_revision:(ticketOf(t.id) || t).revision}),
  () => { const now = ticketOf(t.id); return !!now && still(now); }).then(r => !!r.ok, () => false);
async function bulkEdit(field, value) {
  const now = t => field === 'priority' ? (['high', 'low'].includes(t.priority) ? t.priority : 'normal') : (boardParent(tickets(), t)?.id || '');
  const list = [...picked].map(ticketOf).filter(t => t && now(t) !== value);
  if (!list.length) { window.orch.toast('Nothing to change: the selected tickets have this already', 'ok'); return; }
  const epic = value ? ticketOf(value) : null, name = epic ? epic.key || boardShort(epic.title, 48) : '';
  const text = n => field === 'priority' ? 'Priority ' + (BULK_PRIORITY.find(([p]) => p === value) || [, value])[1] + ' on ' + ticketsWord(n)
    : value ? 'Moved ' + ticketsWord(n) + ' into ' + name : 'Took ' + ticketsWord(n) + ' out of their epic';
  const was = new Map(list.map(t => [t.id, now(t)]));
  const arg = v => field === 'priority' ? {priority:v} : {parent:v || null};
  const ok = await bulkRun(list, t => editTicket(t, arg(value), x => now(x) === was.get(t.id)));
  bulkNotice(text(ok.length), ok, list.length - ok.length, () => bulkRun(ok, t => editTicket(t, arg(was.get(t.id)), x => now(x) === value)));
}
function bulkAction(control) {
  if (bulkSaving || snapshot || changeUnavailable()) return Promise.resolve();
  const {field, value} = control.dataset;
  return field === 'status' ? bulkStatus(value) : bulkEdit(field, value);
}
// Phone (ORCH-73, owner 16 Nov): the same groups as short rows (master UI.shortGroup), never a squeezed table.
// One row: number and title, one fact, one thing on the right (Answer where the person is needed, else steps n/m or an
// Idle/Stuck chip). A group shows its first PHONE_ROWS rows, then "n more".
const PHONE_ROWS = 8, phoneMore = new Set();
const SHORT_ICON = {waiting:'needs', review:'check', active:'working', blocked:'todo', ready:'todo', open:'todo', done:'done', built:'todo', trouble:'needs', repeating:'todo', kept:'todo'};
function shortFact(t, row, section = '') {
  const ago = iso => iso && window.DashHelpers.ago ? window.DashHelpers.ago(iso, Date.now()) : '';
  if (questions(t).length && shown(t).status !== 'done') { const since = window.DashHelpers.askedAt(t, needsList()); return 'Question' + (ago(since) ? ' · ' + ago(since) : ''); }
  if (ticketShelf === 'ongoing' && ongoingOf(t)) return window.DashHelpers.ongoingLine(t);  // ORCH-2581
  if (changesPending(t)) return 'Changes to add';
  const line = waitsLine(t, section) || pullLine(t);
  if (line?.textContent) return line.textContent;
  if (t.quiet_since) return window.DashHelpers.quietWords(t.quiet_since, now());
  const helper = helperChip(t);
  if (helper?.line) return helper.line;
  if (t.due && shown(t).status !== 'done') { const due = dueText(t); return /^(Due|Late)\b/.test(due) ? due : 'Due ' + due; }  // ORCH-189: the due day is the one fact when set
  const at = shown(t).status === 'done' ? window.DashHelpers.doneAt(t) : t.updated_at;
  return (shown(t).status === 'done' && at ? 'Finished ' : '') + ago(at);
}
// The one thing on the right of a compact row: the state mark (O-15 C, W-022 C), never a button.
function shortSide(t) { return ticketMark(t); }
// W-022 C: drawn when the page area is under 900 px wide (a phone, a panel beside it, a small window), at any screen
// width; the table is not drawn then.
function phoneList(visible) {
  const rel = shelfReleases(visible), groups = ticketGroups(visible.filter(t => !rel.inRelease.has(t.id))), out = [];
  releaseFolds(rel.groups);
  const order = [...rel.groups, ...groupOrder().map(status => groups.find(g => g.status === status))];
  for (const group of order) {
    const status = group.status, rows = window.DashHelpers.treeRows(group.tickets), isRel = !!group.release;
    const roots = rows.filter(row => row.depth === 0);
    if (!roots.length && !(!isRel && status === 'done' && moreFinished(0))) continue;
    const folded = groupFolds().has(status), parts = isRel ? null : groupParts(group), drawn = [];
    const shortRows = (list, section) => list.map(row => { drawn.push(row); return {key:typeof row.ticket.key === 'string' ? row.ticket.key : '', title:clean(row.ticket.title), href:ticketOpenHref(row.ticket), child:row.depth > 0,
      fact:[window.DashHelpers.kindWord(row.ticket), spaceWord(row.ticket), partsWords(row.ticket), shortFact(row.ticket, row, section), row.parentMissing && !isRel ? partOfWords(row.ticket) : ''].filter(Boolean).join(' · '), factWrap:window.DashHelpers.waitsOf(row.ticket).length > 1, side:shortSide(row.ticket), dataKey:'short-' + row.ticket.id}; });
    const shownRows = rows.filter(row => row.depth <= 1), all = phoneMore.has(status), cut = parts ? [] : shownRows.slice(0, all ? capOf('phone-' + status) : PHONE_ROWS);
    const fetchMore = !isRel && status === 'done' && moreFinished(group.tickets.length) ? loadFinished : null, total = isRel ? group.tickets.length : groupCount(status, group.tickets.length);
    const sec = window.UI.shortGroup({key:'short-' + status, title:isRel ? group.title + ' · ' + releaseCount(group) : group.title, icon:isRel ? (group.finished ? 'done' : 'todo') : SHORT_ICON[status], count:total, folded,
      note:isRel ? '' : groupNote(group), onToggle:() => toggleGroup(status), rows:shortRows(cut),
      parts:folded || !parts ? null : parts.map(p => {
        const list = window.DashHelpers.treeRows(p.tickets).filter(row => row.depth <= 1), shut = partFolded(p), some = list.slice(0, phoneMore.has(p.id) ? capOf('phone-' + p.id) : PHONE_ROWS);
        partShut.set(p.id, shut);
        return {key:'short-' + p.id, label:p.label, count:p.tickets.length, note:p.note, warn:p.warn, folded:shut, onToggle:() => togglePart(p), rows:shut ? [] : shortRows(some, p.id),
          more:!shut && some.length < list.length ? {label:(list.length - some.length) + ' more', onClick:() => { if (phoneMore.has(p.id)) rowsCap.set('phone-' + p.id, capOf('phone-' + p.id) + ROWS_STEP); phoneMore.add(p.id); render(); }} : null};
      }),
      more:!parts && !all && (cut.length < shownRows.length || fetchMore) ? {label:Math.max(shownRows.length - cut.length, total - cut.length) + ' more', onClick:() => { phoneMore.add(status); render(); }} : null});
    // ORCH-2627: a phone title wraps to two lines (widgets.css clamps it there, with …); the full title stays in the tooltip
    sec.querySelectorAll('.short-title').forEach(title => { if (!title.getAttribute('title')) title.setAttribute('title', title.textContent); });
    sec.querySelectorAll('.short-row').forEach(rowEl => {
      const t = drawn.find(row => 'short-' + row.ticket.id === rowEl.dataset.key)?.ticket;
      if (t && !snapshot) rowEl.querySelector('.short-side')?.append(ticketMenu(t, 'short'));
      rowEl.addEventListener('click', e => {
      if (e.target.closest('a,button,summary,details')) return;
      const link = rowEl.querySelector('a.short-title'); if (link) location.hash = link.getAttribute('href');
      });
    });
    sec.querySelector('.card-h button')?.setAttribute('data-key', 'short-toggle-' + status);
    out.push(sec);
    if (all && !parts && !folded && (cut.length < shownRows.length || fetchMore)) out.push(moreMark('phone-' + status, shownRows.length - cut.length, fetchMore));
  }
  const more = searchMore();
  if (more) out.push(moreMark('phone-search', 0, more));
  return h('div', {className:'short-list', 'data-key':'ticket-short'}, out);
}
/* ORCH-1081 (owner picked draft C, 20 Nov): the Calendar layout. Month = the weeks as rows (Mon-Fri and one Weekend
   cell; this week tallest, past weeks only "1 done"), Week = one full-width row per day with readable cards. Late
   tickets leave their day for one Late list on the left; on the phone Late comes first, past weeks fold, then a list
   per day. Only the due day counts. Looks: master widgets.css .cal-* (gallery: Tickets calendar). */
const CAL = () => window.DashHelpers.calendar;
const calToggled = new Set();  // phone groups the person folded or opened (Late starts open, past weeks folded)
const calIcon = t => window.UI.statusIcon(SHORT_ICON[ticketColumn(t)] || 'todo');
const calWord = t => statusWord(shown(t));
const calTone = t => overdue(t) ? 'late' : shown(t).status === 'done' ? 'done' : CAL().dayOf(t.due) === today() ? 'today' : '';
const calWasDue = t => 'Was due ' + CAL().dayShort(CAL().dayOf(t.due)) + (CAL().time(t.due) ? ', ' + CAL().time(t.due) : '');
// ORCH-4346: a Waiting ticket without a due date sits on the day it waits until; its time reads "Until 09:00".
const calWake = t => CAL().dayOf(t.due) ? '' : CAL().wake(t, shown(t).status);
// ORCH-5663: a wake time that has passed reads "Due now", as the wait line does (ORCH-2523), never "Until" a time that is gone
const calDueNow = t => !!calWake(t) && CAL().wakeDue(t, shown(t).status);
const calUntil = t => !calWake(t) ? '' : calDueNow(t) ? 'Due now' : 'Until ' + CAL().time(calWake(t));
const calUntilDay = (t, time = true) => (calDueNow(t) ? 'Due now, set for ' : 'Until ') + CAL().dayShort(CAL().dayOf(calWake(t))) + (time ? ', ' + CAL().time(calWake(t)) : '');
const calLabel = t => [[typeof t.key === 'string' ? t.key : '', clean(t.title)].filter(Boolean).join(' '), calWord(t), name(t.owner), overdue(t) ? calWasDue(t) : calWake(t) ? calUntilDay(t) : dueText(t)].filter(Boolean).join(', ');
const calKey = t => window.DashHelpers.keyTag(t, h);
// A ticket as one line on a day: status icon, key and title, then time and person (with the status word on the phone).
function calChip(t, o = {}) {
  const meta = o.meta === false ? '' : [o.word ? calWord(t) : '', calUntil(t) || CAL().time(t.due), name(t.owner)].filter(Boolean).join(' · ');
  return h('a', {className:'cal-chip', href:href(t.id), 'data-tone':calTone(t) || null, title:clean(t.title), 'aria-label':calLabel(t), 'data-key':'cal-chip-' + (o.at || '') + t.id},
    calIcon(t), h('span', {className:'cal-chip-t'}, calKey(t), clean(t.title)), spaceChip(t, true), meta ? h('span', {className:'cal-chip-m'}, meta) : null);
}
// A readable card for the week: status word, key and title, person, due time.
function calCard(t) {
  const tone = calTone(t), time = CAL().time(t.due), who = name(t.owner);
  const pill = h('span', {className:'pill ' + ({active:'working', done:'done', waiting:'needs'}[ticketColumn(t)] || '')}, calIcon(t), calWord(t));
  return h('a', {className:'cal-card', href:href(t.id), 'data-tone':tone || null, 'data-key':'cal-card-' + t.id},
    h('span', {className:'cal-card-s'}, pill), h('span', {className:'cal-card-t'}, calKey(t), clean(t.title), spaceChip(t)),
    h('span', {className:'cal-card-who'}, who ? [h('span', {className:'avatar sm', 'aria-hidden':'true'}, initials(t.owner)), who] : null),
    h('span', {className:'cal-card-due'}, tone === 'today' ? chip(time ? 'Due ' + time : 'Today', 'warning') : calUntil(t) ? h('span', {className:'cal-time'}, calUntil(t)) : time && tone !== 'done' ? h('span', {className:'cal-time'}, time) : null));
}
// A row of a day's whole list and of the phone groups (the master short row).
const calRow = (t, fact, side = null) => ({key:typeof t.key === 'string' ? t.key : '', title:clean(t.title), href:href(t.id), fact:[spaceWord(t), fact].filter(Boolean).join(' · '), side, dataKey:'cal-row-' + t.id});
const calLateRow = t => calRow(t, [name(t.owner), calWord(t), calWasDue(t)].filter(Boolean).join(' · '), chip('Late', 'danger'));
const calDueRow = t => calRow(t, [name(t.owner), calWord(t), calWake(t) ? (calDueNow(t) ? 'Due now, set for ' : 'Waits until ') + CAL().time(calWake(t)) : CAL().time(t.due) ? 'Due ' + CAL().time(t.due) : ''].filter(Boolean).join(' · '),
  calTone(t) === 'today' ? chip('Today', 'warning') : null);
const calMore = (day, n) => h('button', {type:'button', className:'btn ghost xs cal-more', 'data-action':'cal-day', 'data-day':day, 'data-key':'cal-more-' + day}, '+' + n + ' more');
const calNumText = day => CAL().num(day) === 1 ? '1 ' + CAL().dayShort(day).split(' ')[2] : String(CAL().num(day));
const calDayHead = (text, isToday) => h('header', {className:'cal-dhead'}, h('span', {className:'cal-num'}, text), isToday ? h('span', {className:'cal-tag nobreak'}, 'Today') : null);
// The date beside a day's list (week rows and phone): Fri / 20 / Today.
function calDate(day, plan) {
  const rel = day === plan.today ? 'Today' : day === CAL().add(plan.today, 1) ? 'Tomorrow' : '';
  return h('header', {className:'cal-date'}, h('span', {className:'cal-dow'}, CAL().DOW[CAL().dow(day)]), h('span', {className:'cal-dnum'}, String(CAL().num(day))), rel ? h('span', {className:'cal-rel nobreak'}, rel) : null);
}
function calDayBody(d, when) {
  if (when === 'past') return d.items.length ? h('button', {type:'button', className:'btn ghost xs cal-done', 'data-action':'cal-day', 'data-day':d.day, 'data-key':'cal-done-' + d.day}, window.UI.statusIcon('done'), d.items.length + ' done') : null;
  const show = CAL().cut(d.items);
  return [show.map(t => calChip(t, {meta:when !== 'later', at:'m'})), d.items.length > show.length ? calMore(d.day, d.items.length - show.length) : null];
}
const calCell = (d, when) => h('div', {className:'cal-cell', 'data-today':d.today ? '' : null, 'aria-label':CAL().dayLong(d.day), 'data-key':'cal-cell-' + d.day},
  calDayHead(calNumText(d.day), d.today), calDayBody(d, when));
// Saturday and Sunday share one cell.
const calWeekend = (a, b, when) => h('div', {className:'cal-cell cal-we', 'data-today':a.today || b.today ? '' : null, 'aria-label':CAL().dayLong(a.day) + ' and ' + CAL().dayLong(b.day), 'data-key':'cal-cell-' + a.day},
  calDayHead('Sat ' + CAL().num(a.day) + ' · Sun ' + CAL().num(b.day), a.today || b.today), calDayBody(a, when), calDayBody(b, when));
function calMonthGrid(plan) {
  return h('div', {className:'card cal-grid wide-only', 'data-key':'cal-grid'},
    h('div', {className:'cal-head', 'aria-hidden':'true'}, h('span', {}), CAL().DOW.slice(0, 5).map(d => h('span', {}, d)), h('span', {}, 'Weekend')),
    plan.weeks.map(w => h('section', {className:'cal-row', 'data-when':w.when, 'aria-label':w.name, 'data-key':'cal-row-' + w.mon},
      h('button', {type:'button', className:'cal-wk', title:'Show this week', 'data-action':'cal-week', 'data-day':w.mon, 'data-key':'cal-wk-' + w.mon},
        h('strong', {}, w.name), w.name === w.range ? null : h('span', {className:'meta'}, w.range), h('span', {className:'meta'}, calEmptyMonth(plan) ? '' : w.counts)),
      w.days.slice(0, 5).map(d => calCell(d, w.when)), calWeekend(w.days[5], w.days[6], w.when))));
}
function calWeekRows(plan) {
  const w = plan.weeks[0];
  return h('div', {className:'card cal-drows wide-only', 'data-key':'cal-drows'}, h('p', {className:'cal-drows-h'}, h('strong', {}, w.name + ': '), w.counts),
    w.days.map(d => h('section', {className:'cal-drow', 'data-today':d.today ? '' : null, 'data-none':d.items.length ? null : '', 'aria-label':CAL().dayLong(d.day), 'data-key':'cal-drow-' + d.day},
      calDate(d.day, plan), h('div', {className:'cal-items'}, d.items.length ? d.items.map(calCard) : h('p', {className:'meta cal-none'}, d.all ? 'Nothing else due' : 'Nothing due')))));
}
function calLane(plan) {
  return h('aside', {className:'card cal-lane wide-only', 'aria-label':'Late tickets', 'data-key':'cal-lane'},
    h('header', {className:'card-h'}, h('span', {className:'dot-err', 'aria-hidden':'true'}), h('h2', {}, 'Late'), h('span', {className:'cal-count'}, String(plan.late.length))),
    plan.late.length ? plan.late.map(t => h('a', {className:'cal-late', href:href(t.id), 'data-key':'cal-late-' + t.id},
      h('span', {className:'cal-late-t'}, calKey(t), clean(t.title)), h('span', {className:'cal-late-m'}, h('b', {}, calWasDue(t)), [name(t.owner), calWord(t)].filter(Boolean).map(x => ' · ' + x).join(''))))
      : h('p', {className:'meta cal-lane-none'}, 'Nothing is late.'));
}
const calFolded = (key, start) => calToggled.has(key) ? !start : start;
const calGroup = (key, title, rows, start, icon) => window.UI.shortGroup({key:'cal-g-' + key, title, icon, count:rows.length, folded:calFolded(key, start),
  onToggle:() => { if (calToggled.has(key)) calToggled.delete(key); else calToggled.add(key); render(); }, rows});
// The phone: Late first and open, past weeks folded with counts, then each week with a list per day.
function calPhone(plan) {
  const out = [];
  if (plan.late.length) { const late = calGroup('late', 'Late', plan.late.map(calLateRow), false); late.classList.add('cal-plate'); out.push(late); }
  for (const w of plan.weeks) {
    const days = w.days.filter(d => d.items.length);
    if (w.when === 'past' && plan.mode === 'month') {
      const ts = days.flatMap(d => d.items);
      if (ts.length) out.push(calGroup('w' + w.mon, w.name === w.range ? w.range : w.name + ', ' + w.range, ts.map(t => calRow(t, [name(t.owner), calWord(t), calWake(t) ? calUntilDay(t, false) : 'Due ' + CAL().dayShort(CAL().dayOf(t.due))].filter(Boolean).join(' · '))), true, 'done'));
      continue;
    }
    out.push(h('div', {className:'cal-pwk', 'data-key':'cal-pwk-' + w.mon}, h('h3', {}, w.name), w.name === w.range ? null : h('span', {className:'meta'}, w.range)));
    out.push(days.length ? h('div', {className:'card cal-pdays', 'data-key':'cal-pdays-' + w.mon}, days.map(d => { const show = CAL().cut(d.items);
      return h('section', {className:'cal-prow', 'data-today':d.today ? '' : null, 'aria-label':CAL().dayLong(d.day), 'data-key':'cal-prow-' + d.day}, calDate(d.day, plan),
        h('div', {className:'cal-plist'}, show.map(t => calChip(t, {word:true, at:'p'})), d.items.length > show.length ? calMore(d.day, d.items.length - show.length) : null)); }))
      : calEmptyMonth(plan) ? null : h('p', {className:'meta cal-none', 'data-key':'cal-pnone-' + w.mon}, 'Nothing due'));
  }
  return h('div', {className:'phone-only cal-phone', 'data-key':'cal-phone'}, out);
}
const calEmptyMonth = plan => plan.mode === 'month' && !plan.weeks.some(w => w.days.some(d => d.all));
const calPlan = visible => CAL().plan(visible, {now:now(), mode:calMode, day:calDay, statusOf:t => shown(t).status});
function calendarView(visible) {
  const plan = calPlan(visible), unit = plan.mode === 'week' ? 'week' : 'month';
  const step = (dir, label, glyph) => h('button', {type:'button', className:'btn outline icon sm', 'aria-label':label + ' ' + unit, 'data-action':'cal-step', 'data-dir':String(dir), 'data-key':'cal-step-' + dir}, iconEl(glyph));
  const bar = h('div', {className:'cal-bar', 'data-key':'cal-bar'},
    h('div', {className:'cal-nav'}, step(-1, 'Previous', 'chevron-left'), step(1, 'Next', 'chevron-right'), h('button', {type:'button', className:'btn outline sm nobreak', 'data-action':'cal-today', 'data-key':'cal-today'}, h('span', {className:'nobreak'}, 'Today'))),
    h('h2', {className:'t-sect cal-title', 'aria-live':'polite', 'data-key':'cal-title'}, plan.title), h('span', {className:'grow'}),
    h('div', {className:'view-toggle', role:'group', 'aria-label':'How much to show', 'data-key':'cal-modes'}, [['month', 'Month'], ['week', 'Week']].map(([id, label]) =>
      h('button', {type:'button', className:'btn ghost seg', 'aria-pressed':plan.mode === id, 'data-action':'cal-mode', 'data-mode':id, 'data-key':'cal-mode-' + id}, label))));
  const n = plan.noDue;
  const nodate = n ? h('p', {className:'cal-nodate', 'data-key':'cal-nodate'}, h('span', {}, (n === 1 ? '1 ticket has' : n + ' tickets have') + ' no due date, so ' + (n === 1 ? 'it is' : 'they are') + ' not on the calendar.'),
    h('button', {type:'button', className:'btn ghost sm', 'data-action':'view', 'data-view':'list', 'data-key':'cal-to-list'}, 'Show them in the list')) : null;
  return h('div', {className:'cal-page', 'data-key':'calendar'}, bar,
    calEmptyMonth(plan) ? h('p', {className:'meta cal-none', 'data-key':'cal-empty-month'}, 'Nothing due in ' + plan.title.replace(/ \d{4}$/, '')) : null,
    h('div', {className:'cal-body', 'data-key':'cal-body'}, calLane(plan), plan.mode === 'week' ? calWeekRows(plan) : calMonthGrid(plan), calPhone(plan)), nodate);
}
// "+N more", a past day's "1 done": that day's whole list in a side sheet (full width on the phone).
function calOpenDay(day) {
  const d = CAL().plan(filteredTickets(), {now:now(), mode:'week', day, statusOf:t => shown(t).status}).weeks[0].days.find(x => x.day === day);
  const ts = d ? d.items : [];
  const list = h('div', {className:'card cal-list'}); ts.forEach(t => list.append(window.UI.shortRow(calDueRow(t))));
  const body = h('div', {className:'cal-daylist'}, h('p', {className:'meta'}, ts.length + (ts.length === 1 ? ' ticket due' : ' tickets due')), list);
  const {d: sheet} = dialog(CAL().dayLong(day), 'sheet');  // the kit adds Close
  sheet.append(body); window.orch.open(sheet);
  body.addEventListener('click', e => { if (e.target.closest('a')) window.orch.close(sheet); });
}
// The calendar's own buttons (app.js hands every data-action click on the Tickets page here first).
function calendarAction(action, control) {
  if (action === 'cal-mode') calMode = control.dataset.mode === 'week' ? 'week' : 'month';
  else if (action === 'cal-today') calDay = '';
  else if (action === 'cal-step') { const at = calDay || today(), next = CAL().step(calMode, at, Number(control.dataset.dir) || 1, today());
    calDay = next === today() || (calMode === 'week' && CAL().monday(next) === CAL().monday(today())) ? '' : next; }
  else if (action === 'cal-week') { const mon = control.dataset.day; calMode = 'week'; calDay = mon === CAL().monday(today()) ? '' : mon; }
  else if (action === 'cal-day') { calOpenDay(control.dataset.day); return true; }
  else return false;
  writeTicketAddress(); render();
  // ORCH-5117: the week button goes with the month; the keyboard moves on to Week, the pressed button of the new view
  if (action === 'cal-week' && typeof document === 'object' && (!document.activeElement || document.activeElement === document.body)) document.querySelector('[data-key="cal-mode-week"]')?.focus();
  return true;
}
// A search says how many tickets it found to a screen reader too (ORCH-5117); empty while nothing is searched.
const searchSaid = n => h('p', {className:'sr-only', role:'status', 'data-key':'ticket-search-said'}, !String(ticketSearch).trim() ? '' : n ? searchHead(n) : 'No tickets match');
function list() {
  syncTicketAddress();
  const visible = filteredTickets();
  // ORCH-1699: no ticket at all: no views, filters or search, only the first step
  if (!tickets().length && !(ticketShelf === 'pinned' && typeof pinnedList === 'function' && pinnedList().length)) return fragment(heading('Tickets'), brokenFilesBanner(), ticketsEmpty());
  // the needs-you number shows only on the Review badge of the menu (ORCH-1616, owner: less noise)
  // ORCH-4520: the Queue tab is its own page under the same heading and tabs (no views, filters or layouts)
  if (ticketShelf === 'queue' && typeof queuePage === 'function') return fragment(ticketsHeading(), brokenFilesBanner(), shelfTabs(), queuePage());
  if (ticketShelf === 'pinned' && typeof pinnedPage === 'function') return fragment(ticketsHeading(), brokenFilesBanner(), shelfTabs(), pinnedPage());
  const top = [ticketsHeading(), brokenFilesBanner(), shelfTabs(), tickets().length ? viewToggle() : null, searchSaid(visible.length)];
  // ORCH-2581: Ongoing with nothing in it says how a ticket gets there
  if (!visible.length && ticketShelf === 'ongoing' && !(ticketSearch || ticketMine || ticketPerson || ticketGroup || savedView())) return fragment(top, window.UI.state({kind:'empty', title:'Nothing ongoing',
    text:'Tickets that never finish land here: the ones that repeat by themselves, and the ones you keep open from a ticket’s ⋯ menu.', action:{label:'Show work', onClick:() => { location.hash = ticketAddress({shelf:''}); }}}));
  // ORCH-4223: what is left (with or without a search) is only hidden Space tickets: say so, with the one click that shows them
  if (!visible.length && !ticketSpaces && spacesHidden()) return fragment(top, window.UI.state({kind:'empty', title:ticketSearch || ticketMine || ticketPerson || ticketGroup || savedView() ? 'Only Space tickets match' : 'Every ticket here is in a Space',
    text:'Space tickets are hidden on this list. Each Space shows its own.', action:{label:'Show Space tickets', onClick:() => { ticketSpaces = true; storeSpaces(true); writeTicketAddress(); render(); }}}));
  if (!visible.length && (ticketSearch || ticketMine || ticketPerson || ticketGroup || ticketTop || savedView())) return fragment(top, window.UI.state({kind:'empty', title:'No tickets match', text:ticketSearch ? 'Try another view or clear the search.' : 'Try another view.', action:{label:'Show all', onClick:clearTicketFilters}}));
  // ORCH-240: the Board on the phone too (lanes side by side, swipe to the next one)
  if (ticketView === 'board' && tickets().length) return fragment(top, h('div', {'data-key':'board-wide'}, board()));
  if (ticketView === 'calendar' && tickets().length) return fragment(top, calendarView(visible));
  // W-022 C: under 900 px of page area the list is the compact rows (name, one line of state, the state mark at the
  // right edge), never a table that scrolls sideways. One form only (ORCH-5752): the other one, drawn and hidden, made
  // every open and every refresh of the list twice as long.
  const narrow = pageNarrow() && !!window.UI?.shortGroup;
  return fragment(top, narrow ? phoneList(visible) : fragment(ticketTable(visible), bulkBar(visible)));
}
// The width of the page area (the window less the menu and a panel beside it). The list is drawn again when the
// area crosses 900 px (a panel opens, the menu folds, the window is resized): only then, so nothing loops.
// An area that has no width yet (not laid out) counts as wide as the window.
const LIST_NARROW = 900;
let narrowShown = false, narrowWatch = null;
function pageNarrow() {
  const area = typeof document === 'object' && document.getElementById ? document.getElementById('content') : null;
  const narrowNow = () => { const w = area?.clientWidth || globalThis.innerWidth || 0; return w > 0 && w < LIST_NARROW; };
  if (area && !narrowWatch && typeof ResizeObserver === 'function') {
    narrowWatch = new ResizeObserver(() => {
      if (narrowNow() !== narrowShown && String(location.hash || '').split('?')[0] === '#tickets' && ticketView === 'list') render();
    });
    narrowWatch.observe(area);
  }
  narrowShown = narrowNow();
  return narrowShown;
}
// No tickets at all: the master's one empty page (D4, UI.pageEmpty) with one sentence and New ticket (the page's one
// filled button).
function ticketsEmpty() {
  const text = 'Describe a job in plain words; a helper works on it and asks you only when it needs a decision.';
  const add = typeof newButton === 'function' ? newButton() : null;
  if (window.UI?.pageEmpty) return window.UI.pageEmpty({title:'No tickets yet', text, step:add, dataKey:'empty'});
  const box = window.UI?.state ? window.UI.state({kind:'empty', title:'No tickets yet', text}) : h('div', {}, h('h2', {}, 'No tickets yet'), h('p', {className:'muted'}, text));
  if (add) box.append(add);
  box.dataset.key = 'empty';
  return box;
}
// ORCH-151: one helper goes through the tickets of the lanes the person picks (orch triage --start --lanes ...);
// it opens the new Triage ticket. Lane ids and rules match the board lanes and core triage.lane_of.
const TRIAGE_LANES = [['backlog', 'Backlog'], ['todo', 'To do'], ['working', 'Working'], ['needs-you', 'Needs you'], ['waiting', 'Waiting'],
  ['check', 'Review'], ['done', 'Done'], ['wont-do', "Won't do"], ['superseded', 'Superseded']];
const triagePicked = new Set(['backlog', 'todo', 'working', 'needs-you', 'waiting', 'check']);
// The board's own lane rule (DashHelpers.laneOf, ORCH-152), named with the lane ids core triage takes.
const TRIAGE_ID = {open:'backlog', ready:'todo', active:'working', waiting:'needs-you', blocked:'waiting', review:'check', done:'done', dropped:'wont-do', superseded:'superseded'};
function triageLane(t) {
  const asks = (t.questions || []).some(q => q && q.answer == null);
  return TRIAGE_ID[window.DashHelpers.laneOf(t, t.status, asks)] || 'backlog';
}
function triageCounts() {
  const n = Object.fromEntries(TRIAGE_LANES.map(([id]) => [id, 0]));
  for (const t of tickets()) n[triageLane(t)]++;
  return n;
}
const triageTotal = n => [...triagePicked].reduce((sum, id) => sum + (n[id] || 0), 0);
const triageTitle = total => total ? (total === 1 ? '1 ticket' : total + ' tickets') + ' for a helper' : 'Pick a lane with tickets';
// ORCH-4802: a signed-out helper cannot triage: the menu says so before the click, not after it
const triageOff = () => window.DashHelpers.helperStartReason(state?.logins);
// ORCH-4983: orch tidies the list by fixed rules (orch triage, core triagerules.py): the menu shows the numbers before
// the click (/api/triage, read when it opens), Triage now does it, Undo takes it back. A helper only where a person asks.
// [rule, words for several, words for one, what happens to several, to one]; the last four go on the card
const TRIAGE_ROWS = [['merge_left', 'built, only the merge is left', 'built, only the merge is left', 'wait for their pull request', 'waits for its pull request'],
  ['steps_done', 'have every step ticked but are still open', 'has every step ticked but is still open', 'go to Review', 'goes to Review'],
  ['wait_passed', 'waited for a day that has passed', 'waited for a day that has passed', 'go back to To do', 'goes back to To do'],
  ['waits_backlog', 'wait for a ticket in Backlog', 'waits for a ticket in Backlog'], ['parent_closed', 'belong to a ticket that is closed', 'belongs to a ticket that is closed'],
  ['look_alike', 'have titles that look alike', 'looks like another ticket'], ['stale', 'had no change for two weeks', 'had no change for two weeks']];
// Where a line of the card is: on the open card, on the one after it, or on both.
function triageWhere(look, id) {
  if (!look.card) return 'one card for you';
  const on = look.on_card?.[id] || 0, later = look.counts[id] - on;
  return !on ? 'on a later card' : later > 0 ? on + ' on your card, ' + later + ' on a later one' : 'on your card';
}
let triageLook = null, triageState = '', triageBusyRule = '';  // the last answer · '' | loading | error · the click under way: run | undo
let triageBody = null;  // one element for every redraw of the page, made with the first menu
function drawTriage() {
  triageBody ||= h('div', {className:'stack', 'data-key':'triage-rules'});
  const look = triageLook, off = !!triageBusyRule;
  const btn = (label, key, op, cls) => {
    const b = button(triageBusyRule === op ? 'Working…' : label, cls, () => triageDo(op));
    b.setAttribute('data-key', key); b.setAttribute('data-keep-open', ''); b.disabled = off;
    if (triageBusyRule === op) b.setAttribute('aria-busy', 'true');
    return b;
  };
  if (!look) {
    if (triageState !== 'error') return triageBody.replaceChildren?.(h('p', {className:'meta', role:'status'}, 'Looking at the tickets…'));
    const again = button('Try again', 'outline sm', loadTriage); again.setAttribute('data-keep-open', '');
    return triageBody.replaceChildren?.(h('p', {role:'alert'}, 'orch could not look at the tickets.'), again);
  }
  const rows = TRIAGE_ROWS.filter(([id]) => look.counts[id]), acts = TRIAGE_ROWS.slice(0, 3).some(([id]) => look.counts[id]);
  const asks = !look.card && TRIAGE_ROWS.slice(3).some(([id]) => look.counts[id]);
  triageBody.replaceChildren?.(...[
    h('div', {className:'row between'}, h('strong', {'data-key':'triage-count'}, rows.length ? 'Triage · ' + look.tickets + ' of ' + look.open + ' tickets' : 'Nothing to triage'),
      acts || asks ? btn('Triage now', 'triage-run', 'run', 'outline sm') : null),
    rows.length ? h('p', {className:'meta'}, 'orch does this by rule, with a line on each ticket and Undo. No helper, no cost.')
      : h('p', {className:'meta'}, 'Every ticket is where it belongs.'),
    ...rows.map(([id, many, one, then, thenOne]) => h('div', {'data-key':'triage-row-' + id}, h('strong', {}, String(look.counts[id])), ' ' + (look.counts[id] === 1 ? one : many),
      h('p', {className:'meta'}, (look.counts[id] === 1 ? thenOne : then) || triageWhere(look, id)))),
    look.card ? h('a', {className:'btn outline sm', href:'#review', 'data-key':'triage-card'}, 'Answer the card on Review') : null,
    look.last?.tickets?.length ? btn(look.last.tickets.length === 1 ? 'Undo the last triage (1 ticket)' : 'Undo the last triage (' + look.last.tickets.length + ' tickets)', 'triage-undo', 'undo', 'ghost sm') : null,
  ].filter(Boolean));
}
async function loadTriage() {
  triageState = 'loading'; drawTriage();
  try {
    const res = await fetch('/api/triage', {cache:'no-store'});
    if (!res.ok) throw new Error(String(res.status));
    triageLook = await res.json(); triageState = '';
  } catch (_) { triageLook = null; triageState = 'error'; }
  drawTriage();
}
async function triageDo(op) {
  if (triageBusyRule || (typeof changeUnavailable === 'function' && changeUnavailable())) return;
  triageBusyRule = op; drawTriage();
  let result;
  try { result = op === 'undo' ? await act('triage.undo', {}) : await act('triage.run', {}); } finally { triageBusyRule = ''; }
  await loadTriage();
  if (!result.ok) return window.orch.toast(changeError(result), 'error');
  const did = result.state?.triage || {}, n = op === 'undo' ? did.undone : did.moved, count = n === 1 ? '1 ticket' : (n || 0) + ' tickets';
  window.orch.toast(op === 'undo' ? count + ' put back' : [n ? count + ' moved' : 'No ticket moved', did.kept ? did.kept + ' left alone' : '', did.asked ? 'one card for you on Review' : ''].filter(Boolean).join(', '), 'ok');
}
function triageButton() {
  const n = triageCounts();
  if (snapshot || !tickets().length) return null;
  const title = h('strong', {'data-key':'triage-title'}, triageTitle(triageTotal(n)));
  const off = triageOff();
  const start = triageStart(); start.disabled = triageStarting || !!off || !triageTotal(n);
  const boxes = TRIAGE_LANES.filter(([id]) => n[id]).map(([id, label]) => {
    const box = h('input', {type:'checkbox', 'data-key':'triage-lane-' + id});
    box.checked = triagePicked.has(id);
    box.addEventListener('change', () => {
      if (box.checked) triagePicked.add(id); else triagePicked.delete(id);
      const total = triageTotal(triageCounts());
      title.textContent = triageTitle(total); start.disabled = triageStarting || !!off || !total;
    });
    return h('label', {className:'check-label'}, box, label + ' · ' + n[id]);
  });
  // Owner pick 17 Nov (draft B): count and Start triage on one line, lanes in two columns, one short line under.
  // Starting a helper is never a one-click accident (UX D2/M1): the menu says what happens, then Start triage.
  // ORCH-4983: the rules come first; the helper stays one fold below, for when a person wants judgement.
  drawTriage();
  const menu = h('details', {className:'menu menu-layer', 'data-key':'triage'}, h('summary', {className:'btn outline sm'}, iconEl('spark'), 'Triage'),
    h('div', {className:'menu-pop menu-pop-wide', role:'dialog', 'aria-label':'Triage'}, triageBody,
      h('details', {'data-key':'triage-helper'}, h('summary', {}, 'Ask a helper to look at them'),
        h('div', {className:'stack'},
          h('div', {className:'row between'}, title, start),
          h('div', {className:'grid-2', role:'group', 'aria-label':'Lanes to go through'}, boxes),
          h('p', {className:'meta'}, 'A helper updates, groups and closes them. Each change gets a line.'),
          h('p', {className:'meta', 'data-key':'triage-cost'}, off || window.DashHelpers.startCostWords(null, '') + '.')))));
  menu.addEventListener('toggle', () => { if (menu.open && !triageBusyRule && triageState !== 'loading') loadTriage(); });
  return menu;
}
function triageStart() {
  const node = button('Start triage', 'outline sm', startTriage);
  node.setAttribute('data-key', 'triage-start'); node.setAttribute('data-keep-open', '');
  if (triageStarting) triageBusy(node, true);  // a redraw while orch opens the ticket keeps the busy look
  return node;
}
// ORCH-1096: the menu stays open and shows the kit's starting moment (UI.launch, as New ticket does; without it the
// button turns into "Starting…" with a spinner) while orch opens the Triage ticket; the page then opens that ticket by id at once and
// starts the helper there, where the ticket says "Getting started…". Starting the helper inside triage.start kept
// the page grey for ~30 s before it moved.
let triageStarting = false;  // kept off the button: a redraw during the request makes a new one
function triageBusy(btn, on) {
  if (!btn) return;
  if (on) {
    btn.setAttribute('aria-busy', 'true'); btn.disabled = true;
    btn.replaceChildren?.(h('span', {className:'spinner', 'aria-hidden':'true'}), 'Starting…');
  } else {
    btn.removeAttribute?.('aria-busy'); btn.disabled = false;
    btn.replaceChildren?.('Start triage');
  }
}
async function startTriage(e) {
  if (typeof changeUnavailable === 'function' && changeUnavailable()) return;
  const lanes = TRIAGE_LANES.map(([id]) => id).filter(id => triagePicked.has(id));
  if (!lanes.length) return;
  if (triageStarting) return;
  triageStarting = true;
  const btn = e?.currentTarget;
  triageBusy(btn, true);
  // The kit's starting moment (UI.launch, the one New ticket shows) in the menu while it is there; else the button alone.
  const pop = btn?.closest?.('.menu-pop'), kids = pop ? [...pop.children] : [];
  const launch = pop && window.UI?.launch ? window.UI.launch({title:'Starting…', sub:triageTitle(triageTotal(triageCounts())), steps:['Making the Triage list', 'Opening it']}) : null;
  if (launch) { kids.forEach(k => { k.hidden = true; }); pop.append(launch.el); }
  const known = new Set(tickets().map(t => t.id));
  let result;
  try { result = await act('triage.start', {lanes}); } finally { triageStarting = false; }
  const now = typeof document === 'object' && document.querySelector?.('[data-key="triage-start"]') || btn;
  triageBusy(now, false);
  if (!result.ok) {
    if (launch) { launch.fail(); kids.forEach(k => { k.hidden = false; }); }
    return window.orch.toast(changeError(result), 'error');
  }
  launch?.step(1);
  now?.closest?.('details')?.removeAttribute('open');
  const id = result.state?.created?.id || tickets().find(t => !known.has(t.id) && String(t.title || '').startsWith('Triage '))?.id;
  if (!id) return window.orch.toast('The Triage ticket is open on the board. Start a helper on it there.', 'ok');
  location.hash = href(id);
  const run = await act('run.start', {ticket:id}, {quiet:true});
  window.orch.toast(run.ok ? 'Triage started: a helper is going through the tickets'
    : run.queued ? 'The Triage ticket is open and waits for a free helper.'
    : 'The Triage ticket is open, but the helper did not start: ' + run.text, run.ok || run.queued ? 'ok' : 'error');
}
// ORCH-5108: the ticket files orch cannot read are in no list, so Home and Tickets say which ones and how to fix them
// (the core's one sentence, the same as `orch ticket list`).
function brokenFilesBanner() {
  const files = snapshot ? [] : array(state?.broken_files).filter(f => f?.text), more = files.length - 3;
  if (!files.length) return null;
  return h('div', {className:'banner attn', role:'status', 'data-key':'broken-files'}, h('div', {className:'grow'},
    h('strong', {}, files.length === 1 ? 'One ticket can’t be shown.' : files.length + ' tickets can’t be shown.'),
    files.slice(0, 3).map(f => h('p', {}, f.text)),
    more > 0 ? h('p', {}, 'And ' + more + ' more: orch doctor lists them all.') : null));
}
// broken: {text, sure} when a broken ticket file is the reason (ORCH-5108); not sure: the address may be wrong too.
function ticketNotFound(broken) {
  return fragment(h('section', {className:'not-found', 'data-key':'not-found'}, iconEl('search'), heading(broken?.sure ? 'This ticket can’t be read' : 'This ticket is not here', broken?.text || ''),
    h('a', {className:'btn primary', href:'#tickets'}, 'Go to Tickets')));
}
