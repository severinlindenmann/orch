'use strict';
// New places for add-ons (ORCH-4320, concept ORCH-3575 section 4): a card on Home ([[home_card]]) and a panel on the
// ticket page ([[ticket_panel]]). Both are an add-on's answer to `orch <name> <args>` (GET /api/addon-place), drawn
// with OrchBlocks from the place blocks only (stat, list, chart, chips; the server drops the rest), never the add-on's
// own HTML. A Home card can be moved or hidden; that choice is kept in this browser (localStorage), like the Tickets view.

const placeViews = new Map();   // key -> {res, at, busy}: the last answer of each card or panel
const PLACE_PREFS = 'orch.home.addonCards';
const PLACE_ID = /^[a-z][a-z0-9-]{1,31}#[0-9]{1,2}$/;

function placePrefs() {
  try {
    const v = JSON.parse(localStorage.getItem(PLACE_PREFS) || '{}') || {};
    const ids = k => array(v[k]).filter(s => typeof s === 'string' && PLACE_ID.test(s)).slice(0, 60);
    return {hidden:ids('hidden'), order:ids('order')};
  } catch (_) { return {hidden:[], order:[]}; }
}
function placePrefsSave(p) {
  try { localStorage.setItem(PLACE_PREFS, JSON.stringify({hidden:p.hidden, order:p.order})); } catch (_) { /* fine without storage */ }
}
// The last answer for a place; asks again once it is older than `every` seconds (one ask at a time), then repaints.
function placeLoad(key, url, every) {
  const v = placeViews.get(key);
  if (snapshot || (v && (v.busy || Date.now() - v.at < every * 1000))) return v ? v.res : null;
  const entry = {res:v ? v.res : null, at:Date.now(), busy:true};
  placeViews.delete(key);
  placeViews.set(key, entry);
  if (placeViews.size > 80) placeViews.delete(placeViews.keys().next().value);
  fetch(url, {cache:'no-store'}).then(r => r.ok ? r.json() : null).catch(() => null).then(res => {
    entry.busy = false;
    entry.at = Date.now();
    if (res && typeof res === 'object') entry.res = res;
    else entry.res = entry.res?.view ? {...entry.res, state:'stale', message:'It did not answer.'} : {state:'error', view:null, message:'It did not answer.'};
    if (typeof render === 'function') {
      render();
      // asked again after `every` seconds while its page is open (a repaint there asks; another page does not)
      if (typeof setTimeout === 'function') setTimeout(() => { if (placeViews.get(key) === entry) render(); }, every * 1000 + 50);
    }
  });
  return entry.res;
}
// The answer in the master's .place-body (the card's padding on Home; the ticket page's cards have their own)
function placeBody(res, key, addon, cls = 'place-body') {
  const box = (...kids) => h('div', {className:cls}, ...kids);
  if (!res) return box(h('p', {className:'meta', 'data-key':key + '-loading'}, 'Loading…'));
  if (!res.view) return box(h('p', {className:'meta', 'data-key':key + '-error'}, clean(res.message || 'It could not be read right now.')));
  const blocks = array(res.view.blocks);
  // an older answer kept because the last read failed: said plainly, with the time it is from
  const stale = res.state === 'stale' ? h('p', {className:'meta', 'data-key':key + '-stale'}, clean(res.message || 'It could not be read right now.') + (res.as_of && typeof UI !== 'undefined' && UI.stamp ? ' Shown: ' + UI.stamp(res.as_of) + '.' : '')) : null;
  return box(stale,
    res.view.notice ? h('p', {className:'meta', 'data-key':key + '-notice'}, clean(res.view.notice)) : null,
    blocks.length ? OrchBlocks.render(blocks, {self:addon}) : h('p', {className:'meta', 'data-key':key + '-empty'}, 'Nothing to show yet.'));
}
const placeLabel = a => clean(a?.dashboard?.label || a?.name || 'Add-on');
// the add-on's name in small text beside the title; left out when the title already says it
const placeName = (label, title) => String(label).toLowerCase() === clean(title).toLowerCase() ? null : h('span', {className:'meta'}, label);

// ---- Home: the cards in the person's order (moved ones first, in the order they left them), hidden ones left out.
function homeCardList() {
  const list = addons().flatMap(a => array(a.home_card).map((c, i) => ({...c, id:a.name + '#' + i, addon:a.name, i, label:placeLabel(a)})));
  const {order} = placePrefs(), at = id => { const n = order.indexOf(id); return n < 0 ? 1000 : n; };
  return list.map((c, n) => [c, n]).sort((x, y) => at(x[0].id) - at(y[0].id) || x[1] - y[1]).map(([c]) => c);
}
function homeCardMove(shown, from, to) {
  const ids = shown.map(c => c.id);
  [ids[from], ids[to]] = [ids[to], ids[from]];
  const p = placePrefs();
  placePrefsSave({hidden:p.hidden, order:ids});
  render();
}
function homeCardHide(id, show) {
  const p = placePrefs(), hidden = show ? p.hidden.filter(x => x !== id) : [...new Set([...p.hidden, id])];
  placePrefsSave({hidden, order:p.order});
  render();
}
function homeCardShowAll() {
  placePrefsSave({hidden:[], order:placePrefs().order});
  render();
}
function placeMenuItem(label, key, click) {
  const b = h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-key':key}, label);
  b.onclick = e => { e.preventDefault(); b.closest?.('details')?.removeAttribute('open'); click(); };
  return b;
}
function homeCard(c, n, shown) {
  const key = 'home-addon-' + c.addon + '-' + c.i;
  const res = placeLoad(key, '/api/addon-place?addon=' + encodeURIComponent(c.addon) + '&place=home&i=' + c.i, c.refresh);
  const menu = h('details', {className:'menu', 'data-key':key + '-menu'},
    h('summary', {className:'btn ghost sm icon', 'aria-label':'More for this card', title:'More for this card'}, iconEl('more')),
    h('div', {className:'menu-pop menu-right', role:'menu'},
      n > 0 ? placeMenuItem('Move up', key + '-up', () => homeCardMove(shown, n, n - 1)) : null,
      n < shown.length - 1 ? placeMenuItem('Move down', key + '-down', () => homeCardMove(shown, n, n + 1)) : null,
      placeMenuItem('Hide this card', key + '-hide', () => {
        homeCardHide(c.id, false);
        window.UI?.toast?.('Card hidden', Object.assign(() => homeCardHide(c.id, true), {label:'Undo'}));
      })));
  return h('section', {className:'card home-card', 'data-key':key, 'data-addon-card':c.id},
    h('header', {className:'card-h'}, h('h2', {}, clean(c.title)), h('span', {className:'grow'}), placeName(c.label, c.title), menu),
    placeBody(res, key, c.addon, 'place-body pad'));
}
// The add-on cards on Home: two small ones side by side, a wide one alone; one quiet line brings hidden ones back.
function homeAddonCards() {
  if (snapshot || typeof addons !== 'function') return null;
  const all = homeCardList(), hidden = new Set(placePrefs().hidden), shown = all.filter(c => !hidden.has(c.id));
  // rows of cards: a wide card alone, small cards two by two; a small card left alone takes the whole row
  const rows = [];
  shown.forEach((c, n) => {
    const last = rows[rows.length - 1];
    if (c.size !== 'wide' && last && last.small && last.cards.length < 2) last.cards.push(homeCard(c, n, shown));
    else rows.push({small:c.size !== 'wide', n, cards:[homeCard(c, n, shown)]});
  });
  const out = rows.map(r => r.cards.length === 2 ? h('div', {className:'grid-2', 'data-key':'home-addon-row-' + r.n}, r.cards) : r.cards[0]);
  const away = all.length - shown.length;
  if (away) {
    const show = h('button', {type:'button', className:'btn ghost sm', 'data-key':'home-addon-show'}, 'Show');
    show.onclick = homeCardShowAll;
    out.push(h('div', {className:'card-row muted', 'data-key':'home-addon-hidden'},
      h('span', {className:'grow'}, away + (away === 1 ? ' add-on card is hidden.' : ' add-on cards are hidden.')), show));
  }
  return out.length ? out : null;
}

// ---- Ticket page: the panels whose `when` fits this ticket ("ext": it holds ext.<name>; else its kind is listed).
function ticketPanelFits(t, a, p) {
  if (p.when === 'ext') return !!(t.ext && typeof t.ext === 'object' && t.ext[a.name] != null);
  const kind = t.kind && typeof t.kind === 'object' ? t.kind.name : t.kind;
  return typeof kind === 'string' && array(p.when).includes(kind);
}
function ticketAddonPanels(t) {
  if (snapshot || !t || typeof addons !== 'function' || !/^t_[a-z0-9]{1,32}$/.test(String(t.id))) return null;
  const panels = addons().flatMap(a => array(a.ticket_panel).map((p, i) => [a, p, i])).filter(([a, p]) => ticketPanelFits(t, a, p));
  return panels.length ? panels.map(([a, p, i]) => {
    const key = 'ticket-addon-' + a.name + '-' + i;
    const url = '/api/addon-place?addon=' + encodeURIComponent(a.name) + '&place=ticket&i=' + i + '&ticket=' + encodeURIComponent(t.id);
    const res = placeLoad(key + '-' + t.id, url, 60);
    return h('section', {className:'card', 'data-key':key, 'data-addon-panel':a.name + '#' + i},
      h('div', {className:'section-head'}, h('h2', {}, clean(p.title)), placeName(placeLabel(a), p.title)),
      placeBody(res, key, a.name));
  }) : null;
}
if (typeof module !== 'undefined') module.exports = {placePrefs, ticketPanelFits, homeCardList};
