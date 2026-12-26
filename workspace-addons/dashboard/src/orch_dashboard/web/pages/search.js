'use strict';
// Search (ORCH-3699, owner picked A on 11 Dec): the menu's Search row and Ctrl/Cmd K on any page open the master
// palette (kit UI.palette). It lists, from the state the page already has (no read of its own):
//   Needs you        the workspace's one needs-you list (state.counts.needs_you.items, the Review badge's number)
//   Helpers working  the live sessions at work (window.LiveSessions, the Live bar's list); Enter watches in Live
//   Go to            Home, Tickets, Review, Live, Chat, every add-on page, All add-ons, Settings, Documentation
//   Do               New ticket, Report a problem
//   Tickets          once something is typed: tickets by key or title, then "Search all tickets for …"
// searchGroups is pure (tests/search_palette.test.js); the rest wires it to the page.
const SEARCH_MAX = {needs:5, helpers:5, pages:6, tickets:8};

// Every word typed is somewhere in the row's words (key, title, the group's own words).
function searchHit(q, ...words) {
  const hay = words.filter(Boolean).join(' ').toLowerCase();
  return String(q || '').toLowerCase().split(/\s+/).filter(Boolean).every(w => hay.includes(w));
}
// src: {needs:[{id, label, key, href, kind}], helpers:[{id, label, key, href}], pages:[{id, label, icon, href, addon}],
// actions:[{id, label, icon, hint, run}], tickets:[{id, label, key, href}]} -> palette groups (empty ones left out).
function searchGroups(q, src) {
  const s = src || {}, typed = String(q || '').trim(), list = k => Array.isArray(s[k]) ? s[k] : [];
  const pick = (k, max) => list(k).filter(r => searchHit(typed, r.key, r.label, r.words)).slice(0, max);
  const needs = pick('needs', SEARCH_MAX.needs).map(r => ({...r, icon:r.icon || (r.kind === 'check' ? 'check' : 'comment'), hint:r.hint || 'Open'}));
  const helpers = pick('helpers', SEARCH_MAX.helpers).map(r => ({...r, icon:'play', hint:'Watch'}));
  // nothing typed: the core pages and the first add-ons; typed: every page that matches
  const pages = list('pages').filter(r => searchHit(typed, r.label, r.words)).slice(0, typed ? 99 : SEARCH_MAX.pages)
    .map(r => ({...r, hint:r.addon ? 'Add-on' : 'Page'}));
  const actions = list('actions').filter(r => searchHit(typed, r.label, r.words));
  const out = [{head:'Needs you', rows:needs}, {head:'Helpers working', rows:helpers}, {head:'Go to', rows:pages}, {head:'Do', rows:actions}];
  if (typed) {
    const hits = list('tickets').filter(r => searchHit(typed, r.key, r.label)).slice(0, SEARCH_MAX.tickets).map(r => ({...r, icon:'ticket'}));
    hits.push({id:'tickets-all', icon:'search', label:'Search all tickets for “' + typed + '”', hint:'Tickets', href:'#tickets?q=' + encodeURIComponent(typed)});
    out.push({head:'Tickets', rows:hits});
  }
  return out.filter(g => g.rows.length);
}
// What a Needs you row without a question says and opens. A result the Reviewer left for the person (stopped:
// reviewer:unsure) is a result to check, as on Home and Review: no work stopped there.
function searchNeed(item, title) {
  const check = !item.start && (!item.stopped || item.stopped === 'reviewer:unsure');
  return {check, label:check ? title + ' is ready to check' : item.stopped ? title + ': the work stopped' : title + ': the helper could not start'};
}
// The number of helpers at work, for the Live row of the menu ("2 working"); 0 when Live has no list yet.
// ORCH-4161: the core's one count (state.counts.working) when the page has it, the very number of Live and Monitor.
function searchWorking(sessions, counts) {
  if (Number.isInteger(counts?.working) && counts.working >= 0) return counts.working;
  return (Array.isArray(sessions) ? sessions : []).filter(x => x && x.status === 'working').length;
}

// One Needs you row of the palette: an open question opens its ticket, a result to check opens the Review that holds
// its card: the main one, or its Space's own (ORCH-5456; space = the Space id, '' outside Spaces).
// text: the page's clean (app.js), handed in: a typeof test of it here would cost the page a script file.
function searchNeedRow(i, n, t, key, space, text = v => String(v == null ? '' : v).trim()) {
  const q = i.question ? (Array.isArray(t.questions) ? t.questions : []).find(x => x && x.id === i.question) : null, title = text(t.title) || 'Ticket';
  const need = q ? null : searchNeed(i, title), label = q ? text(q.text) || title : need.label, check = !!need?.check;
  return {id:'need-' + n, label, key, words:title, kind:check ? 'check' : 'question',
    href:check ? (space ? '#space/' + encodeURIComponent(space) + '/review' : '#review') : '#ticket/' + encodeURIComponent(t.id)};
}

if (typeof module === 'object' && module.exports) {
  module.exports = {searchGroups, searchHit, searchNeed, searchWorking, searchNeedRow, SEARCH_MAX};
} else {
  (() => {
    const key = t => window.DashHelpers?.ticketKey?.(t) || '';
    const liveAddon = () => array(state?.addons).find(a => a.page?.live_session === true) || null;
    function needs() {
      const items = Array.isArray(state?.counts?.needs_you?.items) ? state.counts.needs_you.items
        : (typeof needsToday === 'function' ? needsToday().askedItems : []);
      return items.map((i, n) => {
        const t = ticketOf(i.ticket);
        return t ? searchNeedRow(i, n, t, key(t), typeof itemSpace === 'function' ? itemSpace(i) : '', clean) : null;
      }).filter(Boolean);
    }
    function helpers() {
      const a = liveAddon();
      if (!a) return [];
      return array(window.LiveSessions?.list).filter(x => x && x.status === 'working').map(x => ({id:'helper-' + x.id, key:typeof x.key === 'string' ? x.key : '',
        label:String(x.name || x.title || x.key || 'Helper'), href:'#addon/' + encodeURIComponent(a.name) + '/t/' + encodeURIComponent(x.opens || x.id)}));
    }
    function pages() {
      const live = liveAddon(), core = [{id:'home', label:'Home', icon:'inbox', href:'#home'}, {id:'tickets', label:'Tickets', icon:'ticket', href:'#tickets'}];
      if (!snapshot) core.push({id:'review', label:'Review', icon:'check', href:'#review'});
      if (live) core.push({id:'live', label:addonLabel(live), icon:'target', href:'#addon/' + encodeURIComponent(live.name)});
      if (state?.chat || state?.general) core.push({id:'chat', label:'Chat', icon:'chat', href:'#chat'});
      const own = menuPages().filter(a => a !== live)
        .map(a => ({id:'addon-' + a.name, label:addonLabel(a), icon:a.dashboard?.icon || a.icon, href:'#addon/' + encodeURIComponent(a.name), addon:true, words:a.name}));
      if (window.DashAddons && !snapshot) own.push({id:'addons', label:'All add-ons', icon:'box', href:'#addons', addon:true, words:'add-ons addons turn on'});
      const end = snapshot ? [] : [{id:'settings', label:'Settings', icon:'settings', href:'#settings'}, {id:'docs', label:'Documentation', icon:'book', href:'#docs'}];
      return core.concat(own, end);
    }
    function actions() {
      if (snapshot) return [];
      return [{id:'new', label:'New ticket', icon:'plus', hint:'N', run:() => openNewTicket()},
        {id:'report', label:'Report a problem', icon:'bell', words:'bug feedback', run:() => reportOpen()}];
    }
    const ticketRows = () => tickets().map(t => ({id:'t-' + t.id, key:key(t), label:clean(t.title) || 'Ticket', href:'#ticket/' + encodeURIComponent(t.id)}));
    let palette = null;
    function searchOpen() {
      if (!window.UI?.palette || !state) return;
      palette = palette || window.UI.palette({label:'Search', placeholder:'Search tickets, pages, helpers, actions',
        foot:'↑↓ choose · ↵ open · esc close · ' + (document.getElementById('side-search-keys')?.textContent || 'Ctrl K') + ' from any page',
        none:q => 'Nothing matches “' + q + '”.',
        items:q => searchGroups(q, {needs:needs(), helpers:helpers(), pages:pages(), actions:actions(), tickets:q ? ticketRows() : []})});
      palette.open();
    }
    // app.js's state, read when asked (no typeof on it: that would keep app.js out of the page's bundle)
    const searchCounts = () => { try { return state?.counts ?? null; } catch { return null; } };
    window.DashSearch = {open:searchOpen, working:() => searchWorking(window.LiveSessions?.list, searchCounts())};
    // Ctrl/Cmd K on any page, also while typing in a field (it is the one way to search from everywhere); a window
    // that is open already keeps the keys, except the palette itself, which K closes again.
    document.addEventListener('keydown', e => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey || String(e.key).toLowerCase() !== 'k') return;
      const open = document.querySelector('dialog[open]');
      if (open && open !== palette?.el) return;
      e.preventDefault();
      if (open) palette.close(); else searchOpen();
    });
  })();
}
