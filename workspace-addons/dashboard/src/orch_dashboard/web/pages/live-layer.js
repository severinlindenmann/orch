'use strict';
// The layer of the live page (draft D, ORCH-338; pages/live.js). One dock under every
// page, outside main, so it stays open while the page changes: a panel at the bottom, on the right or full screen,
// above a bar; minimised it is only the bar, closed to the side it is a slim edge tab. Place and size are kept per
// browser. Esc goes one step back: an open menu, then full screen, then the panel to the bar. The split (ORCH-339):
// 1, 2 or 3 sessions side by side (stacked on the right), one of them selected; each pane has pin, add beside, place,
// full screen, minimise and close, each with its word (ORCH-463). A compact pane (split, narrow or short of room) shows
// them as one row of icon buttons beside the title (draft D, ORCH-1328); full screen folds into More there, pin and
// place only in a tight pane (ORCH-1568). Add
// beside asks which session to show (a menu of the live sessions not shown yet). On a phone
// only the selected session shows. A pane shows the session's live data (pages/livesessions.js, ORCH-359): what it
// does now, its last lines, tool and model, open time; the chat and terminal tasks fill it further.
// Look: the kit's .live-* rules (widgets.css). The bar's session chips go into [data-key="live-bar-sessions"].
const LIVE_LAYER_KEY = 'orch.live.layer';
const LIVE_PLACES = ['bottom', 'right'];
const LIVE_SIZE = {height:[200, 0.85], width:[320, 0.7]};  // smallest px, largest share of the window
const LIVE_MAX = 4;  // sessions shown at once (ORCH-2200: free splits, e.g. 2 x 2)
const LIVE_ALONG = 440;  // the chat that comes along opens this wide (ORCH-4701); the person drags it wider
const LIVE_NARROW = 600;  // a pane narrower than this folds pin, place and Chat | Terminal into More (draft D; the full header needs about 600 px)
const LIVE_TIGHT = 400;  // a pane narrower than this folds pin and place into More too (draft D shows them down to about 430 px, ORCH-1568)
const LIVE_CROWDED = 1500;  // a single wide pane under this puts Pin, Add beside and Minimise in More, so its title shows whole (ORCH-1600)
const LIVE_ROOMY = 1200;
// ORCH-1616 (owner's look stop, split at 1280 cut every title): a pane in a split gets at least LIVE_PANE_MIN px, so 2
// panes show side by side at 1280 wide and 3 at 1920; the others stay open on the bar (its chip opens them here). On
// the right the panes stack: at most LIVE_RIGHT_MAX. The page beside the right panel keeps LIVE_PAGE_MIN px.
const LIVE_PANE_MIN = 480, LIVE_RIGHT_MAX = 2, LIVE_PAGE_MIN = 600;  // a single pane narrower than this is compact too: its title gets a row of its own (ORCH-463)

// --- the model: plain data, no page (tested in tests/live_layer.test.js) ---
// ORCH-2200 (owner pick F a): free splits. The panes sit in a tree: a leaf is a session key (one pane), a node is
// {d:'row'|'col', k:[child, ...], z:[share, ...]} (row = side by side, col = stacked; the shares add up to 1). A pane
// keeps its place in the tree when its session changes or a status changes (the bar's order no longer moves panes);
// splitting right or down puts the new pane beside the one it was split from. s.panes is always the tree's leaves.
const LIVE_KEY_RE = /^[A-Za-z0-9_.-]{1,64}$/;
// W-047 (owner, 28 Nov: "a loading animation, then open"): a session started from New gets its pane at the click, under
// a key of its own, filled with the master's starting pane (UI.startingPane). When the session is there it takes that
// pane's place in the tree (step swap), so the pane keeps its size and only its inside changes. The key is never kept
// over a reload (liveLayerRead drops it).
const LIVE_BOOT_PRE = '_starting.', LIVE_BOOT_SLOW = 3000;  // after this many ms the pane says it still works
const liveBooting = new Map();  // pane key -> {kind, name, state:'starting'|'slow'|'failed', text, retry, at}
const liveSettle = new Set();   // sessions whose body replaces a starting pane on the next paint: they fade in, no slide
const liveBootKey = kind => LIVE_BOOT_PRE + String(kind || '').replace(/[^A-Za-z0-9_-]/g, '');
const liveBootPaintKey = () => JSON.stringify([...liveBooting].map(([k, x]) => [k, x.state, x.text, !!x.retry]));
const LIVE_SHARE_MIN = 0.15;  // a pane keeps at least this share of its split while a divider moves
const liveTreeLeaves = t => !t ? [] : typeof t === 'string' ? [t] : t.k.flatMap(liveTreeLeaves);
const liveTreeShares = z => { const sum = z.reduce((a, b) => a + b, 0) || 1; return z.map(x => Math.round(x / sum * 10000) / 10000); };
// A tree read from the browser store, made safe: known keys only, no repeats, at most LIVE_MAX panes; null when empty.
function liveTreeOk(t, seen = new Set(), depth = 0) {
  if (typeof t === 'string') { if (!LIVE_KEY_RE.test(t) || seen.has(t) || seen.size >= LIVE_MAX) return null; seen.add(t); return t; }
  if (!t || typeof t !== 'object' || depth > 4 || !['row', 'col'].includes(t.d) || !Array.isArray(t.k)) return null;
  const kids = [], z = [];
  t.k.forEach((c, i) => { const ok = liveTreeOk(c, seen, depth + 1); if (ok) { kids.push(ok); z.push(Number.isFinite(t.z?.[i]) && t.z[i] > 0 ? t.z[i] : 1); } });
  if (!kids.length) return null;
  if (kids.length === 1) return kids[0];
  return {d:t.d, k:kids, z:liveTreeShares(z)};
}
// The tree for panes that have none yet (an older store, or panes added by an open): side by side, stacked on the right.
function liveTreeFrom(panes, where = 'bottom') {
  const list = (Array.isArray(panes) ? panes : []).slice(0, LIVE_MAX);
  if (list.length < 2) return list[0] || null;
  return {d:where === 'right' ? 'col' : 'row', k:list, z:liveTreeShares(list.map(() => 1))};
}
function liveTreeMap(t, f) { return typeof t === 'string' ? f(t) : t && {...t, k:t.k.map(c => liveTreeMap(c, f))}; }
// The pane `at` shows another session in the same place.
function liveTreeSwap(t, at, key) { return liveTreeMap(t, x => x === at ? key : x); }
// Split the pane `at` right (side by side) or down (stacked) with `key`: in a node of that direction it goes in next to
// `at` and every pane of the node gives it an equal slice; else `at` becomes a node of the two.
function liveTreeSplit(t, at, key, dir) {
  const d = dir === 'down' ? 'col' : 'row';
  if (!t) return key;
  if (t === at) return {d, k:[at, key], z:[0.5, 0.5]};
  if (typeof t === 'string') return t;
  const i = t.k.indexOf(at);
  if (i >= 0 && t.d === d) {
    const k = [...t.k], n = k.length, z = t.z.map(v => v * n / (n + 1));  // the new pane takes 1/(n+1) from all, not half of one (four in a row stay readable)
    k.splice(i + 1, 0, key); z.splice(i + 1, 0, 1 / (n + 1));
    return {d, k, z:liveTreeShares(z)};
  }
  return {...t, k:t.k.map(c => liveTreeSplit(c, at, key, dir))};
}
// Close the pane `key`: its room goes to its neighbours in the same split; a split left with one pane is that pane.
function liveTreeDrop(t, key) {
  if (!t || t === key) return null;
  if (typeof t === 'string') return t;
  const kids = [], z = [];
  t.k.forEach((c, i) => { const n = liveTreeDrop(c, key); if (n) { kids.push(n); z.push(t.z[i]); } });
  if (!kids.length) return null;
  if (kids.length === 1) return kids[0];
  return {d:t.d, k:kids, z:liveTreeShares(z)};
}
// The node at a path of child indexes ('' = the root, '0.1' = second child of the first child).
function liveTreeAt(t, path) {
  let n = t;
  for (const p of String(path || '').split('.').filter(Boolean)) n = n && typeof n === 'object' ? n.k[Number(p)] : null;
  return n && typeof n === 'object' ? n : null;
}
function liveTreeEdit(t, path, f) {
  const ps = String(path || '').split('.').filter(Boolean).map(Number);
  const go = (n, i) => i === ps.length ? f(n) : {...n, k:n.k.map((c, j) => j === ps[i] ? go(c, i + 1) : c)};
  return liveTreeAt(t, path) ? go(t, 0) : t;
}
// A divider moved: the panes on its two sides share their room anew (each keeps at least LIVE_SHARE_MIN of it).
function liveTreeSize(t, path, i, share) {
  return liveTreeEdit(t, path, n => {
    if (!(i >= 0 && i < n.k.length - 1)) return n;
    const z = [...n.z], both = z[i] + z[i + 1], f = Math.min(1 - LIVE_SHARE_MIN, Math.max(LIVE_SHARE_MIN, Number(share) || 0.5));
    z[i] = both * f; z[i + 1] = both - z[i];
    return {...n, z:liveTreeShares(z)};
  });
}
// Double click on a divider: every pane of that split gets the same room.
function liveTreeEqual(t, path) { return liveTreeEdit(t, path, n => ({...n, z:liveTreeShares(n.z.map(() => 1))})); }
// Keeps the tree and the pane list the same: panes no longer listed leave the tree, new ones split off the last pane.
function liveTreeSync(t, panes, where = 'bottom') {
  let tree = liveTreeOk(t);
  for (const k of liveTreeLeaves(tree)) if (!panes.includes(k)) tree = liveTreeDrop(tree, k);
  for (const k of panes) if (!liveTreeLeaves(tree).includes(k)) { const l = liveTreeLeaves(tree); tree = l.length ? liveTreeSplit(tree, l[l.length - 1], k, where === 'right' ? 'down' : 'right') : k; }
  return tree;
}
// Only the panes in `show` (a phone, quiet panes folded while the page behind has cards to answer, ORCH-261).
function liveTreeKeep(t, show) {
  let tree = t;
  for (const k of liveTreeLeaves(t)) if (!show.includes(k)) tree = liveTreeDrop(tree, k);
  return tree;
}
// A layer that was never placed opens on the right on every desktop window (ORCH-4701, draft C: the chat comes along
// beside the page; ORCH-1643 had it up to 1600 px only). A place the person picked is always kept.
function liveLayerFirstPlace(win, phone) {
  const w = Number(win) || 0;
  return !phone && w > 720 ? 'right' : 'bottom';
}
function liveLayerFresh(first = 'bottom') {
  const at = LIVE_PLACES.includes(first) ? first : 'bottom';
  return {mode:'bar', last:at, back:at, height:null, width:null, panes:[], tree:null, cur:'', menu:''};
}
// Narrow panes: on a phone, on the right with more than one, or when a share of the room is under LIVE_NARROW
// (one pane on the right at 1280 wide too: its header would push Full screen out of sight).
function liveLayerNarrow(where, n, room, phone) {
  return !!phone || (n > 1 && where === 'right') || room / Math.max(n, 1) < LIVE_NARROW;
}
// Tight panes: pin and place fold into More (draft D, ORCH-1568): on a phone, stacked on the right, or under LIVE_TIGHT.
function liveLayerTight(where, n, room, phone) {
  return !!phone || (n > 1 && where === 'right') || room / Math.max(n, 1) < LIVE_TIGHT;
}
// Compact panes: icon buttons beside the title, the words as tooltips (draft D, ORCH-1328; ORCH-463 had the words on a
// second row, which cost the split a row). Every split is compact, and so is a narrow or small pane.
function liveLayerCompact(where, n, room, phone) {
  return liveLayerNarrow(where, n, room, phone) || n > 1 || room < LIVE_ROOMY;
}
// Crowded panes (ORCH-1600): a single pane with the full header but under LIVE_CROWDED (1280 wide) keeps its title whole:
// Pin, Add beside and Minimise go into More; Chat | Terminal, History, Stop, End session and the way out stay.
function liveLayerCrowded(where, n, room, phone) {
  return !liveLayerCompact(where, n, room, phone) && room < LIVE_CROWDED;
}
// The width of the dashboard's side menu (0 on a phone, where it is not beside the page).
function liveLayerSide() {
  const el = typeof document === 'object' ? document.querySelector('.shell > .sidebar') : null;
  return el && getComputedStyle(el).position !== 'fixed' ? el.offsetWidth : 0;
}
// How many of the open panes show at once in this room; the selected one (cur) is always among them.
// ORCH-261 ship stop (bottom split over Review): while the page behind has cards to answer, a pane with nothing in it
// yet (quiet: no message, no question) folds to its chip on the bar, so the split does not spend half its room on
// "No messages yet". The selected pane always shows, and a split of only quiet panes stays as it is.
function liveLayerFit(panes, cur, where, room, phone, quiet = []) {
  let list = Array.isArray(panes) ? panes : [];
  const hush = Array.isArray(quiet) ? quiet : [];
  if (hush.length && list.some(k => !hush.includes(k))) list = list.filter(k => k === cur || !hush.includes(k));
  if (phone) return list.length ? [list.includes(cur) ? cur : list[0]] : [];
  const most = where === 'right' ? LIVE_RIGHT_MAX : Math.max(1, Math.min(LIVE_MAX, Math.floor((Number(room) || 0) / LIVE_PANE_MIN)));
  if (list.length <= most) return list.slice();
  const out = list.slice(0, most);
  if (cur && list.includes(cur) && !out.includes(cur)) out[most - 1] = cur;
  return out;
}
// ORCH-261 ship stop: the bottom panel's height when the person never dragged it. While the page behind has cards to
// answer it keeps LIVE_ANSWER_ROOM px of the window above the bar and panel (top bar, page heading, one card and its
// answer buttons), never under LIVE_ANSWER_MIN (a pane header, a question card and the message box with two attached
// files stay whole in the panel); otherwise the style sheet's own height (null).
const LIVE_ANSWER_ROOM = 412, LIVE_BAR_H = 48, LIVE_ANSWER_MIN = 340;
function liveLayerBottomCap(winH, answering) {
  if (!answering) return null;
  const h = Number(winH) || 0;
  return Math.max(LIVE_ANSWER_MIN, Math.min(Math.round(h * 0.45), h - LIVE_ANSWER_ROOM - LIVE_BAR_H));
}
// The widest the right panel may be so the page beside it keeps LIVE_PAGE_MIN px (never under the smallest size).
function liveLayerRightMax(win, side) {
  return Math.max(LIVE_SIZE.width[0], (Number(win) || 0) - (Number(side) || 0) - LIVE_PAGE_MIN);
}
// Kept per workspace (issue 1351: the dashboards of two workspaces can get the same port, so the same browser store).
function liveLayerKey(ws) { return ws ? LIVE_LAYER_KEY + '.' + ws : LIVE_LAYER_KEY; }
function liveLayerRead(store, ws = '', first = 'bottom') {
  const s = liveLayerFresh(first);
  let saved = null;
  try { saved = JSON.parse(store?.getItem(liveLayerKey(ws)) || 'null'); } catch { saved = null; }
  if (!saved || typeof saved !== 'object') return {...s, fresh:true};  // never placed by the person: the chat that comes along may open it once (chatfollow.js)
  // ORCH-1661: full screen is kept after a reload too, as every other place; Esc still goes back to where it was
  if (['bar', 'side', 'bottom', 'right', 'full'].includes(saved.mode)) s.mode = saved.mode;
  if (LIVE_PLACES.includes(saved.last)) s.last = saved.last;
  s.back = s.mode === 'full' && (LIVE_PLACES.includes(saved.back) || ['bar', 'side'].includes(saved.back)) ? saved.back : s.last;
  for (const k of ['height', 'width']) if (Number.isFinite(saved[k]) && saved[k] > 0) s[k] = Math.round(saved[k]);
  if (Array.isArray(saved.panes)) s.panes = saved.panes.filter((k, i, a) => typeof k === 'string' && /^[A-Za-z0-9_.-]{1,64}$/.test(k) && !k.startsWith(LIVE_BOOT_PRE) && a.indexOf(k) === i).slice(0, LIVE_MAX);
  s.tree = liveTreeSync(saved.tree || liveTreeFrom(s.panes, s.last), s.panes, s.last);  // ORCH-2200: the layout survives a reload
  s.panes = liveTreeLeaves(s.tree);
  s.cur = s.panes.includes(saved.cur) ? saved.cur : s.panes[0] || '';
  if (!s.panes.length && s.mode !== 'bar' && s.mode !== 'side') s.mode = 'bar';
  return s;
}
function liveLayerWrite(store, s, ws = '') {
  try { store?.setItem(liveLayerKey(ws), JSON.stringify({mode:s.mode, last:s.last, back:s.back, height:s.height, width:s.width, panes:s.panes, tree:s.tree || null, cur:s.cur})); } catch { /* private window: nothing kept */ }
}
// Panes sit in the same order as the chips in the bar (draft D): order is the bar's list; a session not in it stays last.
function liveLayerSort(s, order) {
  const at = k => { const i = order.indexOf(k); return i < 0 ? order.length : i; };
  const panes = s.panes.map((k, i) => [k, i]).sort((a, b) => at(a[0]) - at(b[0]) || a[1] - b[1]).map(x => x[0]);
  return panes.every((k, i) => k === s.panes[i]) ? s : {...s, panes};
}
// Where the layer really is: on a phone the right edge falls back to the bottom.
function liveLayerWhere(s, phone) {
  return phone && s.mode === 'right' ? 'bottom' : s.mode;
}
function liveLayerOpenAt(s, phone) {
  return phone ? 'bottom' : s.last;
}
// One step of the layer: returns the next model, never changes the one it got.
function liveLayerStep(s, act, phone = false) {
  const out = liveLayerStep1(s, act, phone);
  if (out === s) return s;
  // ORCH-2200: the tree and the panes stay one: the steps below keep the tree in place, anything else is synced
  const tree = liveTreeSync(out.tree, out.panes, out.last);
  return {...out, tree, panes:liveTreeLeaves(tree)};
}
function liveLayerStep1(s, act, phone = false) {
  const n = {...s, panes:[...s.panes], tree:s.tree || liveTreeFrom(s.panes, s.last), menu:'', fresh:false};
  const opened = () => { if (n.mode === 'bar' || n.mode === 'side') n.mode = liveLayerOpenAt(n, phone); return n; };
  switch (act.type) {
    case 'open':  // a session from the bar, a tile or a ticket: shown already, it is selected; else it takes the selected pane
      if (act.key && !n.panes.includes(act.key)) {
        const at = n.panes.indexOf(n.cur);
        if (at < 0) { n.panes = [act.key, ...n.panes].slice(0, LIVE_MAX); n.tree = liveTreeSync(n.tree, n.panes, n.last); }
        else { n.panes[at] = act.key; n.tree = liveTreeSwap(n.tree, n.cur, act.key); }  // the pane keeps its place (ORCH-2200)
      }
      if (act.key) n.cur = act.key;
      if (!n.panes.length) return s;
      if (!n.panes.includes(n.cur)) n.cur = n.panes[0];
      return opened();
    case 'follow':  // the chat that comes along (ORCH-4701): the only pane shows the page's chat; a closed panel stays closed
      if (!act.key || n.panes.length > 1) return s;
      n.panes = [act.key]; n.tree = act.key; n.cur = act.key;
      if (act.open) { n.last = 'right'; n.back = 'right'; n.mode = 'right'; n.width = n.width || LIVE_ALONG; }
      else n.fresh = s.fresh;
      return n;
    case 'beside': {  // Add beside: one more pane next to the others (the third is the most: it then takes the last pane)
      if (!act.key) return s;
      if (!n.panes.includes(act.key)) {
        const at = n.panes.includes(n.cur) ? n.cur : n.panes[n.panes.length - 1];
        if (n.panes.length >= LIVE_MAX) { n.tree = liveTreeSwap(n.tree, n.panes[LIVE_MAX - 1], act.key); n.panes[LIVE_MAX - 1] = act.key; }
        else { n.tree = liveTreeSplit(n.tree, at, act.key, 'right'); n.panes.push(act.key); }
      }
      n.cur = act.key;
      return opened();
    }
    case 'split': {  // ORCH-2200: split the pane `at` right or down with another session (a new plain terminal too)
      if (!act.key || !n.panes.includes(act.at) || n.panes.includes(act.key) || n.panes.length >= LIVE_MAX) return s;
      n.tree = liveTreeSplit(n.tree, act.at, act.key, act.dir === 'down' ? 'down' : 'right');
      n.panes = liveTreeLeaves(n.tree);
      n.cur = act.key;
      return opened();
    }
    case 'resize':  // a divider dragged or moved with the arrow keys; the menu that is open stays
      n.tree = liveTreeSize(n.tree, act.path, act.i, act.share);
      n.menu = s.menu;
      return JSON.stringify(n.tree) === JSON.stringify(s.tree) ? s : n;
    case 'equal':  // double click on a divider
      n.tree = liveTreeEqual(n.tree, act.path);
      return JSON.stringify(n.tree) === JSON.stringify(s.tree) ? s : n;
    case 'swap': {  // the group switcher of a pane (ORCH-345): that pane shows another session of its group
      if (!act.key || !n.panes.includes(act.from)) return s;
      if (act.key === act.from) { if (n.cur === act.key) return s; n.cur = act.key; return n; }
      if (n.panes.includes(act.key)) { n.panes.splice(n.panes.indexOf(act.from), 1); n.tree = liveTreeDrop(n.tree, act.from); }  // shown already: the two become one
      else { n.panes[n.panes.indexOf(act.from)] = act.key; n.tree = liveTreeSwap(n.tree, act.from, act.key); }
      n.cur = act.key;
      return opened();
    }
    case 'select':
      if (!n.panes.includes(act.key) || n.cur === act.key) return s;
      n.cur = act.key;
      return n;
    case 'place':
      if (act.mode === 'bar' || act.mode === 'side') { if (n.mode === 'full') n.back = n.back || n.last; n.mode = act.mode; return n; }
      if (act.mode === 'full') { if (!n.panes.length) return s; if (n.mode !== 'full') n.back = LIVE_PLACES.includes(n.mode) ? n.mode : liveLayerOpenAt(n, phone);
        if (act.from === 'bar' || act.from === 'side') n.back = act.from;  // ORCH-6882: it was put away before, so it goes away again
        n.mode = 'full'; return n; }
      if (!LIVE_PLACES.includes(act.mode)) return s;
      if (!n.panes.length) return s;
      n.mode = phone ? 'bottom' : act.mode;
      if (!phone) n.last = act.mode;
      n.back = n.mode;
      return n;
    case 'reopen':  // Open in the bar, or the edge tab: where it was last
      if (!n.panes.length) return s;
      n.mode = liveLayerOpenAt(n, phone);
      return n;
    case 'leave-full':
      if (n.mode !== 'full') return s;
      n.mode = n.back === 'bar' || n.back === 'side' ? n.back : phone ? 'bottom' : (LIVE_PLACES.includes(n.back) ? n.back : n.last);
      return n;
    case 'min':
      if (n.mode === 'full') n.back = n.back || n.last;
      n.mode = 'bar';
      return n;
    case 'to-ticket':  // Open ticket: a layer over the page (bottom, full screen) steps down to the bar so the ticket page is usable; docked right sits beside it
      if (n.mode !== 'full' && n.mode !== 'bottom') return s;
      return liveLayerStep(n, {type:'min'}, phone);
    case 'close': {  // the others take its room and the selection moves to its neighbour; the last pane closes: the bar stays
      const at = n.panes.indexOf(act.key);
      if (at < 0) return s;
      n.panes.splice(at, 1);
      n.tree = liveTreeDrop(n.tree, act.key);
      if (!n.panes.includes(n.cur)) n.cur = n.panes[Math.min(at, n.panes.length - 1)] || '';
      if (!n.panes.length) n.mode = n.mode === 'side' ? 'side' : 'bar';
      return n;
    }
    case 'menu':
      n.menu = s.menu === act.menu ? '' : act.menu;
      return n;
    case 'size': {
      const k = act.dim === 'width' ? 'width' : 'height', [lo, share] = LIVE_SIZE[k], hi = Math.max(lo, Math.round((act.room || 0) * share));
      n[k] = Math.round(Math.min(hi, Math.max(lo, act.px)));
      n.menu = s.menu;
      return n;
    }
    case 'escape':  // one step back
      if (s.menu) return n;
      if (n.mode === 'full') return liveLayerStep(n, {type:'leave-full'}, phone);
      if ((n.mode === 'bottom' || n.mode === 'right') && act.inside) { n.mode = 'bar'; return n; }
      return s;
    default:
      return s;
  }
}

// The question a ticket's helper waits on, as the pane shows it (ORCH-675): the first unanswered one, its options when
// it is a plain question (kind unset), else only a link to the ticket where its card (plan, draft, choice) lives.
function liveAskModel(t) {
  const q = Array.isArray(t?.questions) ? t.questions.find(x => x && x.answer == null) : null;
  if (!q) return null;
  const options = Array.isArray(q.options) ? q.options.filter(o => typeof o === 'string' && o.trim()).slice(0, 6) : [];
  // ORCH-1643 (draft D): a suggested answer is highlighted only with the helper's reason; without one, nothing is
  const because = typeof q.because === 'string' ? q.because.trim() : '';
  const suggest = because && options.includes(q.recommended) ? q.recommended : '';
  const merge = typeof mergeAsk === 'function' && mergeAsk(q);
  return {id:q.id, digest:q.digest, text:String(q.text || ''), options, plain:q.kind == null && !merge, suggest, because:suggest ? because : '', ...(merge ? {merge} : {})};
}
// The line under a question with a suggested answer: "The helper suggests “Keep the old name”: links keep working."
function liveAskWhy(q) {
  return q && q.suggest && q.because ? 'The helper suggests \u201c' + q.suggest + '\u201d: ' + q.because : '';
}
// ORCH-1358: the pane header follows the live sessions API, the list the bar and the wall read, so the three never
// disagree (the page's own state is polled at another time): a session that ended has no helper (never Working), one
// that needs you says Needs you. Without an answer of the API yet, the page's own helper state (`own`) stays.
const LIVE_LAYER_HELPER = {'needs-you':'you', working:'working', idle:'idle'};
const LIVE_LAYER_FINE = {Starting:'starting', Waiting:'waiting', Blocked:'stuck', 'Stopped: usage limit':'limit'};
function liveLayerHelper(live, own) {
  if (!live || typeof live.status !== 'string') return own || null;
  const st = LIVE_LAYER_HELPER[live.status];
  if (!st) return null;  // in line or closed: no helper runs
  if (own && (own.state === st || (st === 'working' && ['working', 'starting', 'waiting', 'stuck', 'limit'].includes(own.state)))) return own;
  // a working session keeps the API's finer word (Starting, Waiting, Blocked, Stopped: usage limit)
  const fine = st === 'working' ? LIVE_LAYER_FINE[live.word] : null;
  // ORCH-2201: a helper at its prompt reads "Quiet 2 d", the time it has been quiet, instead of Idle or Blocked
  const quiet = st === 'idle' || LIVE_LAYER_FINE[live.word] === 'stuck';
  return {state:fine || st, word:quiet && typeof liveQuietWord === 'function' ? liveQuietWord(live.idle_seconds) : fine ? live.word : {you:'Needs you', working:'Working', idle:'Idle'}[st], detail:typeof live.detail === 'string' ? live.detail : ''};
}
// ORCH-1362 (UX checklist D5): Add beside is never greyed. When nothing can go beside, its menu says why and what to
// do instead; '' when there are sessions to pick.
function liveBesideNote(total, others) {
  if (total >= LIVE_MAX) return 'Up to four sessions show at once. Close one to show another here.';
  return others > 0 ? '' : 'No other session is live. Start one from the wall or New on the bar, then add it here.';
}
// ORCH-1659: a pane added beside that leaves another without room (two fit at 1280, three at 1920) says so once, with
// the names of the sessions that wait on the bar; '' when every pane shows.
function liveBesideHidden(shown, names) {
  const n = Number(shown) || 0, wait = (Array.isArray(names) ? names : []).filter(Boolean);
  if (!n || !wait.length) return '';
  const room = n === 1 ? 'Room for 1 session here' : 'Room for ' + n + ' sessions here';
  return room + ', so ' + wait.join(', ') + (wait.length === 1 ? ' waits' : ' wait') + ' on the bar. Open it there, or close a pane.';
}
// ORCH-1600: which sides of a pane are folded, as stored on this computer (anything unreadable: both open)
const LIVE_FOLD_KEY = 'orch.live.fold';
function liveFoldRead(store) {
  try { const v = JSON.parse(store?.getItem(LIVE_FOLD_KEY) || '{}'); return {left:v?.left === true, right:v?.right === true}; } catch { return {left:false, right:false}; }
}
// ORCH-2202 (owner pick I a): the layer on the right beside a page at 1280 x 772. When the page would get under
// LIVE_PAGE_FIT px with the layer at its wanted width (LIVE_LAYER_WANT, or the width the person dragged), the side menu
// folds to its icon rail (the same rail as its own Close menu button, .shell[data-live-rail]) and the layer takes the room;
// the page beside then goes to one column (body[data-live-narrow]: the ticket's Properties under its Progress). At
// 1680 the page keeps more than that, so nothing folds. Only from 1280 px: narrower windows have the rail already.
const LIVE_PAGE_FIT = 560, LIVE_LAYER_WANT = 620;
function liveLayerRailWanted(win, side, want, right) {
  return !!right && (Number(win) || 0) >= 1280 && (Number(win) || 0) - (Number(side) || 0) - (Number(want) || LIVE_LAYER_WANT) < LIVE_PAGE_FIT;
}
// ORCH-4607 (as the chat itself, ORCH-3977): text the person selected in a pane, to copy it, stays selected while
// something they did not do changes the panel (another helper starts or ends, its Start choice, a model name): that
// repaint waits until the selection ends, at most LIVE_LAYER_HOLD and once per selection, so a highlight left in place
// does not freeze the panel. What the person does (open, close, move or size a pane, a menu, a rename) always paints.
// held: {at, done} from the last call; returns {hold, held}.
const LIVE_LAYER_HOLD = 30000;
function liveLayerHoldStep(held, {changed, mine, selecting, now}) {
  const h = held || {at:0, done:false};
  if (!selecting) return {hold:false, held:{at:0, done:false}};
  if (!changed || !mine || h.done) return {hold:false, held:h};
  const at = h.at || now;
  if (now - at < LIVE_LAYER_HOLD) return {hold:true, held:{at, done:false}};
  return {hold:false, held:{at:0, done:true}};
}
// ORCH-5080: the one fixed line of a ticket's pane, under its header: where the helper is ("Step 3 of 7 · the task",
// Home's words for it), what it waits on (liveNow's words), and the ticket's newest link, so "where are we, are we blocked, which
// address do I open" never needs a click or a scroll. Plain data: step is the core's {n, of} (DashHelpers.stepOf),
// items the ticket's results (resultsItems). A pull request is not the link to open; a link that only works on the
// workspace's own computer (plain, ORCH-4849) stays words. Nothing to say: null, and the line is not shown.
const LIVE_WHERE_CUT = 90;
function liveWhereModel(live, t, step, items) {
  if (!t || typeof t !== 'object') return null;
  const tasks = (Array.isArray(t.checklist) ? t.checklist : []).filter(Boolean);
  const ok = step && Number.isInteger(step.n) && Number.isInteger(step.of) && step.n >= 1 && step.n <= step.of;
  const task = ok ? String(tasks[step.n - 1]?.text || '').replace(/\s+/g, ' ').trim() : '';
  const on = ok ? {n:step.n, of:step.of, text:'Step ' + step.n + ' of ' + step.of, task:task.length > LIVE_WHERE_CUT ? task.slice(0, LIVE_WHERE_CUT - 1) + '\u2026' : task} : null;
  const w = Array.isArray(live?.waiting_on) ? live.waiting_on.filter(x => x && x.what && x.kind !== 'person').map(x => String(x.what)).join(', ') : '';
  // waiting for the person or for a helper place is on the status pill beside it already: only what else it waits on
  const waits = !w || ['needs-you', 'in-line', 'closed'].includes(live?.status) ? '' : /^until /.test(w) ? 'Waiting ' + w : 'Waiting for ' + w;
  const links = (Array.isArray(items) ? items : []).filter(x => x && x.type === 'link' && (x.plain || /^https?:\/\//i.test(String(x.href || ''))));
  const last = links.reduce((a, b) => !a || String(b.at || '') >= String(a.at || '') ? b : a, null);
  const link = last ? {name:String(last.name || last.meta || last.href || ''), href:last.plain ? '' : String(last.href), more:links.length - 1} : null;
  return on || waits || link ? {step:on, waits, link} : null;
}
// --- the page ---
let liveLayer = null;
let liveLayerPainted = '';
let liveLayerPaintedMine = '';  // the part of the last paint the person changes (ORCH-4607)
let liveLayerHeld = null;
let liveLayerHeldWatch = false;
function liveLayerSelecting(host) {
  const sel = typeof document.getSelection === 'function' ? document.getSelection() : null;
  if (!host || !sel || sel.isCollapsed || !sel.rangeCount) return false;
  return host.contains(sel.anchorNode) || host.contains(sel.focusNode);
}
let liveLayerWas = '';
let liveLayerWasPanes = [];  // the panes painted last: a new one slides in
let liveLayerActed = 0;  // when a person last changed the layer: only then it moves, never on a live-data repaint
let liveLayerFrom = null;  // {id, rect}: the wall tile a session was opened from; its pane grows out of it (draft D zoom)
function liveLayerStore() { try { return window.localStorage; } catch { return null; } }
// ORCH-1600 (owner): the helper list on the left and the Results column on the right fold away for more room, and the
// choice is remembered on this computer. A folded side keeps a narrow strip with the button that opens it again.
let liveFoldNow = null;
function liveFold() { if (!liveFoldNow) liveFoldNow = liveFoldRead(liveLayerStore()); return liveFoldNow; }
function liveFoldSet(side, on) {
  liveFoldNow = {...liveFold(), [side]:!!on};
  try { liveLayerStore()?.setItem(LIVE_FOLD_KEY, JSON.stringify(liveFoldNow)); } catch { /* private window: it lasts this page */ }
}
const LIVE_FOLD_WORDS = {left:['Hide the helper list', 'Show the helper list'], right:['Hide results', 'Show results']};
function liveFoldBtn(side) {
  const folded = liveFold()[side], label = LIVE_FOLD_WORDS[side][folded ? 1 : 0];
  return h('button', {type:'button', className:'btn icon sm ghost live-fold', 'data-live':'fold', 'data-side':side, 'data-key':'live-fold-' + side,
    'aria-expanded':String(!folded), 'aria-label':label, title:label}, liveIc((side === 'left') === folded ? 'chevron-right' : 'chevron-left'));
}
// Folds or opens a side in every pane in place: no repaint, so the terminal and the keyboard stay where they are.
function liveFoldApply(host) {
  const f = liveFold();
  host?.querySelectorAll('.live-pane').forEach(p => { p.toggleAttribute('data-fold-left', f.left); p.toggleAttribute('data-fold-right', f.right); });
  // the buttons change in place: the one just clicked keeps the keyboard and shows no keyboard ring after a mouse click, so
  // both arrows always look the same
  host?.querySelectorAll('.live-fold').forEach(b => { const n = liveFoldBtn(b.dataset.side); for (const a of ['aria-expanded', 'aria-label', 'title']) b.setAttribute(a, n.getAttribute(a)); b.replaceChildren(...n.childNodes); });
}
function liveLayerPhone() { return !!window.matchMedia?.('(max-width: 720px)').matches; }
let liveLayerWs = null;
function liveLayerModel() {
  const ws = typeof state === 'object' && state ? String(state.workspace || '') : '';
  if (!liveLayer || (ws && liveLayerWs !== ws)) { liveLayer = liveLayerRead(liveLayerStore(), ws, liveLayerFirstPlace(window.innerWidth, window.matchMedia('(max-width: 720px)').matches)); liveLayerWs = ws; }  // a state without its name (an answer in between) keeps the layer
  return liveLayer;
}
// Where the panel stands on this page: put away while the page itself shows its chat (chatfollow.js, ORCH-4701).
function liveLayerAt(s) {
  const where = liveLayerWhere(s, liveLayerPhone());
  return typeof chatFollowAside === 'function' && chatFollowAside(s, where) ? 'bar' : where;
}
function liveLayerPage() {
  return addons().find(a => a.page?.live_session === true) || null;
}
function liveLayerName() {
  return addonLabel(liveLayerPage());
}
// A session the layer can show: a ticket of this workspace, named by its key (ORCH-12), never its raw id; or an open
// session without a ticket (state.sessions: empty helper, chat helper, plain terminal, Manager), named by its title.
function liveLayerSession(key) {
  const t = array(state?.tickets).find(x => x.id === key || x.key === key);
  if (!t) {
    const x = array(state?.sessions).find(o => o && o.id === key && (o.open === true || o.kind !== 'terminal'));
    if (!x) return null;
    const live = window.LiveSessions?.get(x.id) || null;
    const running = live ? ['working', 'needs-you', 'idle'].includes(live.status) && x.kind !== 'terminal' : !!state.runs?.[x.id]?.running;
    // ORCH-817: an ended helper without a ticket (Manager, empty or chat helper) keeps its pane: Start again and History
    const quiet = live?.status === 'idle' && x.kind !== 'terminal' && window.UI?.helperPill && typeof liveQuietWord === 'function' ? window.UI.helperPill('idle', liveQuietWord(live.idle_seconds)) : null;
    return {pill:quiet, key:'', id:x.id, title:clean(x.title) || 'Session', live, kind:x.kind, number:x.number, running, ended:!running && x.kind !== 'terminal' && (x.open !== true || (!!window.LiveSessions?.ready && !live))};
  }
  const run = state.runs?.[t.id], live = window.LiveSessions?.get(t.id) || null;
  const own = run?.running && window.DashHelpers?.helperState ? window.DashHelpers.helperState(run, t) : null;
  // ORCH-2314 (owner pick C a): a helper that waits for an OK on its screen says so in the pane's pill, above its OK card
  const waits = liveLayerHelper(live, own), helper = waits?.state === 'you' && liveOkWaits({status:'needs-you', detail:waits.detail}) ? {...waits, word:'Waits for your OK'} : waits;
  const pill = window.UI?.ticketState && window.UI?.ticketPill ? window.UI.ticketPill(window.UI.ticketState(t, helper)) : null;
  return {pill, key:window.DashHelpers?.ticketKey?.(t) || '', id:t.id, title:clean(live ? liveName(live) : t.title) || 'Untitled', live,
    running:live ? ['working', 'needs-you', 'idle'].includes(live.status) : !!state.runs?.[t.id]?.running};
}
// The live sessions in the bar's order (needs you, pinned, working, idle; pages/livebar.js), else the ticket order.
function liveLayerLive() {
  const list = array(window.LiveSessions?.list).filter(x => ['working', 'needs-you', 'idle'].includes(x.status));
  if (typeof liveBarModel !== 'function') return list.map(x => x.id);
  return liveBarModel(list, liveLayerPins()).map(o => o.id);
}
// What Open shows when nothing was open yet: the first working helper.
function liveLayerFirst() {
  return liveLayerLive()[0] || '';
}
// What Add beside offers: the live sessions not shown yet, in the bar's order; the person picks one (ORCH-463).
function liveLayerOthers(panes) {
  return liveLayerLive().filter(k => !panes.includes(k));
}
function liveLayerNext(panes) {
  return liveLayerOthers(panes)[0] || '';
}
// Pinned sessions: kept by orch for the workspace (window.LiveSessions.pins, ORCH-361); the bar and the wall read them.
function liveLayerPins() {
  return array(window.LiveSessions?.pins);
}
function liveLayerPin(key) {
  const on = !liveLayerPins().includes(key);
  if (typeof liveWallBeforePin === 'function') liveWallBeforePin();  // the wall's tile slides to its band (pages/livewall.js)
  window.LiveSessions?.pin(key, on);  // shows at once ('orch:live-pins'), saved in the workspace
  return on;
}
// A pin or unpin (here, on the wall, after a failed save): a pinned session moves first, in the bar and here.
window.addEventListener('orch:live-pins', () => {
  if (!document.getElementById('live-dock')) return;
  window.paintLiveBar?.();
  if (typeof chatFollow === 'function') chatFollow();
  liveLayerPaint();  // ORCH-2200: a pin no longer moves the panes; they stay where the person put them
});
// Renaming a session in its pane header (draft D: click the name, type, Enter): which session and what is typed so
// far, so a repaint while typing keeps the text.
let liveRen = '', liveRenText = '';
function liveRenForm(key, title) {
  const id = 'live-ren-' + String(key).replace(/[^a-z0-9_]/gi, '');
  return h('form', {className:'live-ren', 'data-live-ren':key, 'data-key':'live-ren'},
    h('label', {className:'sr-only', for:id}, 'Name of this session'),
    h('input', {className:'input', id, value:liveRenText || title, maxlength:'60', autocomplete:'off', 'data-key':'live-ren-input'}),
    h('button', {type:'submit', className:'btn outline sm', 'data-key':'live-ren-save'}, 'Save name'));
}
function liveRenStart(key) {
  liveRen = key; liveRenText = '';
  liveLayerPainted = '';
  liveLayerPaint();
  const input = document.querySelector('#live-dock [data-live-ren] input');
  input?.focus({preventScroll:true});
  input?.select();
}
// `before`: the own name the session had (null = none); Undo on the toast puts it back (ORCH-1359).
function liveRenEnd(key, saved, before = null) {
  liveRen = ''; liveRenText = '';
  liveLayerPainted = '';
  liveLayerPaint();
  document.querySelector('#live-dock ' + liveSel(key, 'live-rename'))?.focus({preventScroll:true});
  if (saved) window.orch?.toast?.('Name saved.', 'ok', () => window.LiveSessions?.rename(key, before || ''));
}
function liveDockHost() {
  // Inside the mount that survives a page change (#keep of the soft page changes: render() never touches it and a
  // page change closes only dialogs outside it). Where that is missing, right after main, where #keep sits.
  let host = document.getElementById('live-dock');
  if (!host) {
    host = document.createElement('div');
    host.id = 'live-dock';
  }
  const keep = document.getElementById('keep');
  if (keep && host.parentNode !== keep) {
    if (typeof window.orchKeep?.mount === 'function') window.orchKeep.mount(host); else keep.append(host);
  } else if (!keep && !host.isConnected) document.getElementById('content')?.after(host);
  host.className = 'live-dock';
  // The shared bar mounts after the paint and the panel changes height by itself (a drag, the phone sheet): the room
  // kept for the layer follows its real size, or the page's last links stay under the bar (ORCH-1360).
  if (typeof ResizeObserver === 'function' && !host.dataset.sized) { host.dataset.sized = '1'; new ResizeObserver(() => liveLayerPad()).observe(host); }
  return host;
}
function liveLayerDo(act, after) {
  if (['open', 'place', 'select', 'split'].includes(act.type) && typeof chatFollowOpened === 'function') chatFollowOpened();
  const before = liveLayerModel(), stepped = liveLayerStep(before, act, liveLayerPhone());
  if (stepped === before) return;
  liveLayerActed = Date.now();
  const next = stepped;  // ORCH-2200: panes stay in place (no sorting by the bar's order)
  liveLayer = next;
  liveLayerWrite(liveLayerStore(), next, liveLayerWs);
  liveLayerPaint();
  const to = after ? document.querySelector('#live-dock ' + after) : null;
  to?.focus({preventScroll:true});
  // ORCH-3733: on a phone the bar is put away behind its tab when the layer goes back to it: the keyboard goes there
  if (to && document.activeElement !== to) document.querySelector('#tabbar [data-tab="live"]')?.focus({preventScroll:true});
  if (act.type === 'beside') liveBesideSay(next);
  liveLayerTell(next, true);
}
// The bar hears which sessions are open and which of them are in sight ({mode, panes, shown}): a pane with no room
// gets its own chip there (ORCH-1684). Told after every change of the layer, and when a paint changes what fits.
let liveLayerTold = '';
function liveLayerTell(s, always) {
  const mode = liveLayerAt(s);
  const shown = s.panes.length && mode !== 'bar' && mode !== 'side' ? [...liveLayerView(s, mode).shown] : null;
  const detail = {mode, panes:[...s.panes], shown}, key = JSON.stringify(detail);
  if (!always && key === liveLayerTold) return;
  liveLayerTold = key;
  window.dispatchEvent(new CustomEvent('orch:live-layer', {detail}));
}
// After Add beside: the panes that found no room are named (ORCH-1659: at 1280 the third quietly hid one). Said to a
// screen reader only: the bar shows each of them as a chip, so no toast lies over the page's cards (ORCH-1684).
function liveBesideSay(s) {
  const where = liveLayerAt(s);
  if (liveLayerPhone() || where === 'bar' || where === 'side' || !s.panes.length) return;
  const v = liveLayerView(s, where);
  // a quiet pane folded because the page behind has cards to answer (ORCH-261) did not lose its place for lack of room
  // (only when the fold happened: a split of only quiet panes folds nothing, liveLayerFit)
  const hush = liveLayerAnswering() ? liveLayerQuiet(s.panes) : [], quiet = s.panes.some(k => !hush.includes(k)) ? hush : [];
  const wait = s.panes.filter(k => !v.shown.includes(k) && !quiet.includes(k)).map(k => liveLayerSession(k)?.title || k);
  const text = liveBesideHidden(v.n, wait);
  if (text) liveLayerSay(text);
}
function liveLayerSay(text) {
  let el = document.getElementById('live-say');
  if (!el) { el = h('div', {id:'live-say', className:'sr-only', role:'status', 'aria-live':'polite', 'data-key':'live-say'}); document.body.append(el); }
  el.textContent = '';
  setTimeout(() => { el.textContent = text; }, 50);  // a fresh text is read even when it is the same as last time
}
const liveIc = name => { const s = h('span', {className:'ic-wrap', 'aria-hidden':'true'}); s.innerHTML = icon(name, 18); return s; };
function liveBtn(cls, act, label, glyph, extra = {}, word = '') {
  // a button with a word is named by it; the longer label stays the tooltip, and the name when it starts with the word
  const named = !word || label.startsWith(word);
  return h('button', {type:'button', className:cls, 'data-live':act, 'aria-label':named ? label : null, title:label, ...extra}, glyph ? liveIc(glyph) : null, word ? h('span', {className:'live-word'}, word) : null);
}
// A pane's button: the icon and its word (ORCH-463: the owner asked for words, not only icons)
const livePaneBtn = (act, label, glyph, word, extra = {}) => liveBtn('btn sm ghost live-pbtn', act, label, glyph, extra, word);
const liveOpt = (mode, glyph, words, on) => {
  const needsSession = ['bottom', 'right', 'full'].includes(mode);
  const reason = needsSession && !liveLayerModel().panes.length ? 'Open a session first'
    : mode === 'right' && liveLayerPhone() ? 'Use a wider window' : '';
  return h('button', {type:'button', className:'live-opt', 'data-live':'place', 'data-mode':mode, 'aria-pressed':String(on), disabled:!!reason},
    liveIc(glyph), h('span', {}, words, reason ? h('span', {className:'meta'}, ' · ' + reason) : null));
};
function livePlaceMenu(where, inPane) {
  const phone = liveLayerPhone(), placeWords = 'Where ' + liveLayerName() + ' sits', opt = liveOpt;
  return h('div', {className:'live-pop', role:'group', 'aria-label':placeWords, 'data-key':'live-place-menu'},
    h('p', {className:'live-pop-h'}, placeWords),
    opt('bottom', 'dock-bottom', 'Bottom panel', where === 'bottom'),
    opt('right', 'dock-right', 'Right panel', where === 'right'),
    opt('full', 'full-screen', 'Full screen', where === 'full'),
    opt('bar', 'chevron-down', 'Bar only', where === 'bar'),
    opt('side', 'dock-side', 'Hide Live', where === 'side'));
}
// Add beside's menu: which live session shows next to this one (ORCH-463: it used to take the first one unasked).
function liveBesideMenu(key, label, others, note) {
  const head = 'Show beside ' + label;
  return h('div', {className:'live-pop live-pop-scroll', role:'group', 'aria-label':head, 'data-key':'live-beside-menu'},
    h('p', {className:'live-pop-h'}, head),
    note ? h('p', {className:'meta', role:'status', 'data-key':'live-beside-none'}, note) : others.map(id => {
      const o = liveLayerSession(id), name = o ? (o.key ? o.key + ' ' : '') + o.title : id;
      const word = o?.live?.status === 'needs-you' ? 'Needs you' : clean(o?.live?.word || '');
      return h('button', {type:'button', className:'live-opt', 'data-live':'beside-pick', 'data-session':id, 'data-key':'live-beside-pick', 'aria-label':'Show ' + name + ' beside ' + label},
        h('span', {className:'live-opt-t'}, h('span', {}, o ? (o.key ? h('span', {className:'key'}, o.key + ' ') : null) : null, o ? o.title : id), word ? h('span', {className:'meta'}, word) : null));
    }));
}
// ORCH-2200 (owner pick F a): Split right / Split down asks what goes there: Chat with… or Terminal (a live session not
// shown yet, in that view) or a new Plain terminal. menu: 'split:<right|down>:<pane>' and ':chat' / ':term' for the list.
const liveSplitPlain = () => liveBarNewKinds(typeof state === 'object' ? state?.settings : null).some(n => n.kind === 'terminal');
function liveSplitMenu(menu, key, label, others, note) {
  const m = /^split:(right|down):([A-Za-z0-9_.-]+)(?::(chat|term))?$/.exec(menu || '');
  if (!m || m[2] !== key) return null;
  const [, dir, , step] = m, base = 'split:' + dir + ':' + key;
  const head = step === 'chat' ? 'Chat with' : step === 'term' ? 'Terminal of' : dir === 'right' ? 'Split right with' : 'Split down with';
  const full = !!note && note === liveBesideNote(LIVE_MAX, 0);  // four panes: no choice at all, only why
  return h('div', {className:'live-pop live-pop-scroll', role:'group', 'aria-label':head, 'data-key':'live-split-menu'},
    h('p', {className:'live-pop-h'}, head),
    full ? h('p', {className:'meta', role:'status', 'data-key':'live-split-none'}, note)
    : !step ? fragment(
      h('button', {type:'button', className:'live-opt', 'data-live':'menu', 'data-menu':base + ':chat', 'data-key':'live-split-chat', 'aria-haspopup':'true'}, liveIc('comment'), h('span', {}, 'Chat with\u2026')),
      h('button', {type:'button', className:'live-opt', 'data-live':'menu', 'data-menu':base + ':term', 'data-key':'live-split-term', 'aria-haspopup':'true'}, liveIc('code'), h('span', {}, 'Terminal')),
      // ORCH-5492: a new plain terminal only where the bar's New offers one (liveBarNewKinds: the owner let people type into it)
      liveSplitPlain() ? h('button', {type:'button', className:'live-opt', 'data-live':'split-new', 'data-at':key, 'data-dir':dir, 'data-key':'live-split-plain'}, liveIc('terminal'), h('span', {}, 'Plain terminal')) : null)
    : note ? h('p', {className:'meta', role:'status', 'data-key':'live-split-none'}, note)
    : others.map(id => {
      const o = liveLayerSession(id), name = o ? (o.key ? o.key + ' ' : '') + o.title : id;
      const word = o?.live?.status === 'needs-you' ? 'Needs you' : clean(o?.live?.word || '');
      return h('button', {type:'button', className:'live-opt', 'data-live':'split-pick', 'data-session':id, 'data-at':key, 'data-dir':dir, 'data-view':step, 'data-key':'live-split-pick',
        'aria-label':(step === 'term' ? 'Terminal of ' : 'Chat with ') + name + (dir === 'right' ? ', right of ' : ', below ') + label},
        h('span', {className:'live-opt-t'}, h('span', {}, o?.key ? h('span', {className:'key'}, o.key + ' ') : null, o ? o.title : id), word ? h('span', {className:'meta'}, word) : null));
    }));
}
// A new plain terminal from Split goes next to the pane it was split from (the bar's New starts it, then opens it).
let liveSplitWant = null;
// The More menu of every pane (ORCH-2199, owner pick G a): only Stop, End session, History and Where it sits (Bar only
// is the old Minimise). Pin and Split sit in the header; a pane under LIVE_FOLD_W px folds them into here (CSS
// container query on .live-pane: [data-fold] hides in the header, [data-fold-item] shows here), and Chat | Terminal
// with them (Show terminal / Show chat here); a phone pane always has it here.
function liveMoreMenu(key, label, where, pinned, narrow, besideMenu) {
  const sess = liveLayerSession(key), phone = liveLayerPhone(), item = (act, glyph, words, extra = {}) => h('button', {type:'button', className:'live-opt', 'data-live':act, 'data-session':key, ...extra}, liveIc(glyph), h('span', {}, words));
  return h('div', {className:'live-pop', role:'group', 'aria-label':'More for ' + label, 'data-key':'live-more-menu'},
    h('p', {className:'live-pop-h'}, 'More for ' + label),
    phone ? null : item('pin', 'pinned', pinned ? 'Unpin' : 'Pin', {'aria-pressed':String(pinned), 'data-key':'live-pin', 'data-fold-item':''}),
    ...(phone ? [] : ['right', 'down'].map(dir => h('button', {type:'button', className:'live-opt', 'data-live':'menu', 'data-menu':'split:' + dir + ':' + key, 'data-key':'live-more-split-' + dir, 'aria-haspopup':'true', 'data-fold-item':''},
      liveIc('split-' + dir), h('span', {}, dir === 'right' ? 'Split right' : 'Split down')))),
    sess && !sess.kind && typeof liveViewOf === 'function' ? (v => h('button', {type:'button', className:'live-opt', 'data-live':'view', 'data-live-view':v, 'data-session':key, 'data-key':'live-more-view', 'data-fold-item':narrow ? null : 'view'},
      liveIc(v === 'term' ? 'code' : 'comment'), h('span', {}, v === 'term' ? 'Show terminal' : 'Show chat')))(liveViewOf(key) === 'term' ? 'chat' : 'term') : null,
    sess && typeof window.liveEndMenu === 'function' ? liveMoreEnd(key) : null,
    typeof liveHistMenuItem === 'function' ? liveHistMenuItem(key) : null,
    h('p', {className:'live-pop-h'}, 'Where ' + liveLayerName() + ' sits'),
    liveOpt('bottom', 'dock-bottom', 'Bottom panel', where === 'bottom'),
    liveOpt('right', 'dock-right', 'Right panel', where === 'right'),
    liveOpt('full', 'full-screen', 'Full screen', where === 'full'),
    liveOpt('bar', 'chevron-down', 'Bar only', false),
    liveOpt('side', 'dock-side', 'Hide Live', where === 'side'));
}
// The status pill of a pane opens what used to fill lines above the screen (ORCH-2199, owner picks A a, H a): model,
// step, open time, how long it stays, permissions (they restart the helper) and Open ticket. A plain terminal has none.
function liveStatusPill(sess, key, open, label) {
  if (!sess || sess.kind === 'terminal') return null;
  // a helper that waits for an OK on its screen says so (ORCH-2314, owner pick C a): the OK card is in the pane below
  const live = sess.live, word = live?.status === 'needs-you' ? (liveOkWaits(live) ? 'Waits for your OK' : 'Needs you') : clean(live?.word || '') || (sess.running ? 'Working' : 'Ended');
  const pill = sess.pill || (window.UI?.ticketPill ? window.UI.ticketPill({pill:live?.status === 'needs-you' ? 'needs' : live?.status === 'working' ? 'working' : 'todo', word}) : h('span', {className:'pill'}, word));
  return h('button', {type:'button', className:'live-stat', 'data-live':'menu', 'data-menu':'status:' + key, 'data-key':'live-status',
    'aria-expanded':String(open), 'aria-haspopup':'true', title:'About ' + label}, pill);
}
function liveStatusMenu(sess, key, label) {
  const live = sess.live, rows = [], row = (k, name, v) => rows.push(h('div', {className:'live-stat-row', 'data-key':'live-status-' + k}, h('span', {className:'meta'}, name), v));
  const model = typeof window.liveModelChoices === 'function' && (!sess.kind || sess.kind === 'empty') ? window.liveModelChoices(sess) : null;
  if (model) row('model', 'Model', model);
  else if (live?.model) row('model', 'Model', h('span', {}, live.model));
  const step = live && typeof liveNow === 'function' ? liveNow(live) : '';
  if (step) row('step', 'Step', h('span', {}, step));
  if (Number.isFinite(live?.open_seconds) && typeof liveDur === 'function') row('open', 'Open', h('span', {}, liveDur(live.open_seconds)));
  const warm = live && typeof liveWarm === 'function' ? liveWarm(live) : '';
  const perm = sess.kind && typeof window.livePermChoices === 'function' ? window.livePermChoices(sess) : null;
  return h('div', {className:'live-pop live-stat-pop', 'data-down':'', role:'group', 'aria-label':'About ' + label, 'data-key':'live-status-menu'},
    rows,
    warm ? h('p', {className:'meta live-stat-warm'}, warm.charAt(0).toUpperCase() + warm.slice(1)) : null,
    perm,
    sess.kind ? null : h('a', {className:'live-opt', href:'#ticket/' + encodeURIComponent(sess.id), 'data-key':'live-open-ticket', 'data-live-ticket':'', 'aria-label':'Open ticket ' + label}, liveIc('ticket'), h('span', {}, 'Open ticket')));
}
// Stop and End session in More (ORCH-817): End closes More and opens the one question under the header.
function liveMoreEnd(key) {
  const m = typeof liveEndModel === 'function' ? liveEndModel(window.LiveSessions?.get(key) || null) : {on:false};
  if (!m.on) return null;
  return fragment(h('p', {className:'live-pop-h'}, 'This session'),
    m.stop ? h('button', {type:'button', className:'live-opt', 'data-live-end':'stop', 'data-id':key, 'data-key':'live-more-stop'}, liveIc('stop'),
      h('span', {className:'live-opt-t'}, h('span', {}, 'Stop'), h('span', {className:'meta'}, m.busy ? 'Ends the current step. The session stays.' : 'Nothing is running right now.'))) : null,
    h('button', {type:'button', className:'live-opt', 'data-live-end':'ask', 'data-where':'pane:' + key, 'data-id':key, 'data-key':'live-more-end'}, liveIc('power'), h('span', {}, 'End session')));
}
// ORCH-817: Stop (the current step) and End session (asks once) of every kind of session: pages/live-end.js. In a
// narrow pane (a phone) they sit in More; a compact one keeps them in its header; the End question then opens under the header.
const liveEndHere = (key, label) => typeof window.liveEndButtons !== 'function' ? []
  : [window.liveEndOpenAt?.('pane') === key ? window.liveEndMenu(key, 'pane:' + key) : null];
// ORCH-2199: a pane narrower than this folds Pin and Split into More (owner pick G a; widgets.css container query)
const LIVE_FOLD_W = 720;  // owner's drawing: 480 px; the header here also has Split down, Copy and (typing off) Turn typing on: the layer beside a ticket at 1280 is 615 px (ORCH-2314). Chat | Terminal folds under 600
function livePane(key, where, s, o) {
  if (liveBooting.has(key)) return liveBootPane(key, s, o);
  const sess = liveLayerSession(key), name = liveLayerName(), n = o.n, compact = o.compact;
  const title = sess ? sess.title : 'This session has ended', label = sess?.key || title, on = key === s.cur;
  const pinned = o.pins.includes(key), placeMenu = 'pane:' + key, moreMenu = 'more:' + key, besideMenu = 'beside:' + key;
  // a sign-in card's terminal full screen (on a phone, ORCH-865): the way back says where it goes, in words
  const signin = array(state?.sessions).some(o => o?.id === key && o.signin === true);
  const leave = where !== 'full' ? null : signin
    ? h('button', {type:'button', className:'btn sm outline', 'data-live':'leave-full', 'data-key':'live-full', title:'Leave full screen'}, 'Back to the ticket')
    : livePaneBtn('leave-full', 'Leave full screen', 'full-exit', 'Leave full screen', {'data-key':'live-full'});
  const besideNone = liveBesideNote(o.total, o.others.length);
  const statusMenu = 'status:' + key, plain = sess?.kind === 'terminal';
  const group = sess && !sess.kind && typeof liveGroupOf === 'function' ? liveGroupOf(liveGroups(), sess.id) : null;
  return h('section', {className:'live-pane', 'data-key':'live-pane', 'data-session':key, 'data-on':on && n > 1 ? '' : null,
    'data-new':o.fresh ? '' : null, 'data-group':group ? '' : null, 'data-narrow':o.narrow ? '' : null, 'data-tight':o.tight ? '' : null,
    'data-fold-left':liveFold().left ? '' : null, 'data-fold-right':liveFold().right ? '' : null, tabindex:'-1', 'aria-label':(sess?.key ? sess.key + ', ' : '') + title},
    liveIconRow(h('header', {className:'live-ph', 'data-compact':''},
      // ORCH-2199 (owner picks A a, G a, H a): the header is the pane's only row above the screen: status pill (its
      // popover holds model, step, open time and Open ticket) · key · title · Chat | Terminal · the screen's tools ·
      // full screen · split · pin · close · More. A plain terminal reads ">_ Plain terminal · <folder>".
      plain ? h('span', {className:'live-plain-ic', 'aria-hidden':'true'}, liveIc('terminal')) : liveStatusPill(sess, key, s.menu === statusMenu, label),
      sess && s.menu === statusMenu && !plain ? liveStatusMenu(sess, key, label) : null,
      sess?.key ? h('span', {className:'key'}, sess.key) : null,
      n > 1 && !on
        ? h('button', {type:'button', className:'live-pt', 'data-live':'select', 'data-session':key, title, 'aria-label':'Select the pane of ' + label}, title)
        : sess && liveRen === key ? liveRenForm(key, title)
        : sess?.live ? h('button', {type:'button', className:'live-pt', 'data-live':'rename', 'data-session':key, 'data-key':'live-rename', title:title + ' · Click to rename', 'aria-label':'Rename ' + title}, title)
        : h('span', {className:'live-pt', title}, title),
      plain && state?.workspace ? h('span', {className:'meta live-pfolder', title:String(state.workspace)}, '\u00b7 ' + state.workspace) : null,
      o.phone || typeof liveViewSwitch !== 'function' ? null : liveViewSwitch(sess),
      h('span', {className:'live-term-tools', 'data-live-term-tools':key}),  // the screen's keyboard icon and Copy (pages/liveterm.js)
      h('span', {className:'live-ctl'},
        ...(sess ? liveEndHere(key, label) : []),
        leave || (o.phone ? null : livePaneBtn('full', 'Full screen', 'full-screen', 'Full screen', {'data-key':'live-full'})),
        ...(o.phone ? [] : ['right', 'down'].map(dir => { const m = 'split:' + dir + ':' + key, on = s.menu === m || s.menu.startsWith(m + ':');
          return livePaneBtn('menu', (dir === 'right' ? 'Split right' : 'Split down') + (besideNone ? ': ' + besideNone : ''), 'split-' + dir, dir === 'right' ? 'Split right' : 'Split down',
            {'data-menu':m, 'aria-expanded':String(on), 'aria-haspopup':'true', 'data-key':'live-split-' + dir, 'data-fold':''}); })),
        o.phone || (n === 1 && where === 'right' && typeof chatFollowWas === 'string' && chatFollowWas) ? null : livePaneBtn('pin', (pinned ? 'Unpin ' : 'Pin ') + label, 'pinned', pinned ? 'Unpin' : 'Pin', {'data-session':key, 'aria-pressed':String(pinned), 'data-key':'live-pin', 'data-fold':''}),
        livePaneBtn('close', o.total > 1 ? 'Close this pane' : 'Close (the bar stays)', 'x', 'Close', {'data-session':key, 'data-key':'live-close'}),
        livePaneBtn('menu', 'More for ' + label, 'more', 'More', {'data-menu':moreMenu, 'aria-expanded':String(s.menu === moreMenu), 'data-key':'live-pane-more'}),
        s.menu === placeMenu ? livePlaceMenu(where, true) : null,
        s.menu === besideMenu ? liveBesideMenu(key, label, o.others, besideNone) : null,
        liveSplitMenu(s.menu, key, label, o.others, besideNone),
        s.menu === moreMenu ? liveMoreMenu(key, label, where, pinned, o.phone, besideMenu) : null)), true),
    n === 1 && where === 'right' && typeof chatFollowBar === 'function' ? chatFollowBar(key, s.menu === 'chats:' + key) : null,
    // ORCH-5080: the fixed line under the header (step, what it waits on, the newest link); filled by liveWhereFill
    sess && !sess.kind && sess.id ? h('div', {className:'live-where', 'data-live-where':sess.id, 'data-key':'live-where', role:'status', hidden:true}) : null,
    group ? h('div', {className:'live-gwrap', 'data-key':'live-gwrap'}, liveFoldable(liveGroupSwitcher(group, key, o.narrow), o.narrow), liveShelfWrap(livePaneBody(key, sess, label), sess, label, n))
      : liveShelfWrap(livePaneBody(key, sess, label), sess, label, n));
}
// The fixed line of each ticket's pane (ORCH-5080), written only when its words change so a poll never flickers it.
function liveWhereFill(root = document) {
  for (const el of root.querySelectorAll('[data-live-where]')) {
    const id = el.dataset.liveWhere, t = typeof ticketOf === 'function' ? ticketOf(id) : null;
    const live = window.LiveSessions?.get(id) || null;
    const step = t && live?.status !== 'closed' && window.DashHelpers?.stepOf ? window.DashHelpers.stepOf(state?.counts, t) : null;
    const m = liveWhereModel(live, t, step, t && typeof resultsItems === 'function' ? resultsItems(t, null) : []);
    const sig = JSON.stringify(m);
    if (el.dataset.sig === sig) continue;
    el.dataset.sig = sig;
    el.hidden = !m;
    const typed = el.contains(document.activeElement);  // the link keeps the keyboard when the words around it change
    if (!m) { el.replaceChildren(); continue; }
    const bar = m.step ? h('span', {}) : null;
    if (bar) bar.style.width = Math.round((m.step.n - 1) / m.step.of * 100) + '%';
    el.replaceChildren(...[
      m.step ? h('span', {className:'live-where-step', 'data-key':'live-where-step'},
        h('span', {className:'progress', 'aria-hidden':'true'}, bar),
        h('strong', {}, m.step.text), m.step.task ? h('span', {className:'live-where-task truncate', title:m.step.task}, m.step.task) : null) : null,
      m.waits ? h('span', {className:'badge outline', 'data-key':'live-where-waits'}, m.waits) : null,
      m.link ? h('span', {className:'live-where-link', 'data-key':'live-where-link'}, h('span', {className:'meta'}, 'Newest link'),
        m.link.href ? h('a', {className:'btn sm outline', href:m.link.href, target:'_blank', rel:'noopener noreferrer', title:m.link.href + ' \u00b7 opens in a new tab'},
          h('span', {className:'truncate'}, m.link.name), typeof iconEl === 'function' ? iconEl('external') : null)
          : h('span', {className:'truncate', title:m.link.name}, m.link.name)) : null,
    ].filter(Boolean));
    if (typed) el.querySelector('a')?.focus({preventScroll:true});
  }
}
// W-047: the pane of a session that is starting: the header the session's pane will have (a plain terminal's >_ icon,
// its name, the folder) with Close, and the master's starting pane inside (spinner, Still starting, or the reason and
// Try again). It has the place and size the session's pane gets.
function liveBootPane(key, s, o) {
  const x = liveBooting.get(key), plain = x.kind === 'terminal';
  return h('section', {className:'live-pane', 'data-key':'live-pane', 'data-session':key, 'data-starting':x.state, 'data-on':key === s.cur && o.n > 1 ? '' : null,
    'data-new':o.fresh ? '' : null, tabindex:'-1', 'aria-label':x.name},
  liveIconRow(h('header', {className:'live-ph', 'data-compact':''},
    plain ? h('span', {className:'live-plain-ic', 'aria-hidden':'true'}, liveIc('terminal')) : null,
    h('span', {className:'live-pt', title:x.name}, x.name),
    plain && state?.workspace ? h('span', {className:'meta live-pfolder', title:String(state.workspace)}, '\u00b7 ' + state.workspace) : null,
    h('span', {className:'live-ctl'}, livePaneBtn('close', o.total > 1 ? 'Close this pane' : 'Close (the bar stays)', 'x', 'Close', {'data-session':key, 'data-key':'live-close'}))), true),
  h('div', {className:'live-pb', 'data-key':'live-starting'}, typeof window.UI?.startingPane === 'function'
    ? window.UI.startingPane({name:x.name, state:x.state, text:x.text, onRetry:x.retry ? () => x.retry() : null})
    : h('p', {role:'status'}, x.state === 'failed' ? x.text : 'Starting ' + x.name + '…')));
}
// The group switcher of a wide pane gets its fold button (ORCH-1600); a narrow pane shows it as a strip on top.
function liveFoldable(sw, narrow) { if (!narrow && sw) sw.prepend(liveFoldBtn('left')); return sw; }
// The Results shelf of a ticket's pane (draft D, ORCH-1356): the ticket's results as the style guide's widgets, so an
// earlier result does not scroll away with the chat. widgets.css places it: a column beside the chat in full screen and
// in the bottom layer from 900 px wide, a one-row strip above the chat on the right and at phone width. A split pane
// leaves it out (draft D: no room), and so does a session without a ticket (it has no results).
const LIVE_SHELF_EMPTY = 'Nothing yet. Pictures, pages and tables show up here.';
function liveShelfOn(sess, n) {
  return !!(sess && !sess.kind && sess.id && n === 1 && !snapshot && typeof resultsHost === 'function' && typeof window === 'object' && window.UI?.result);
}
function liveShelfWrap(body, sess, label, n) {
  if (!liveShelfOn(sess, n)) return body;
  return h('div', {className:'live-pbw', 'data-key':'live-pbw'}, body,
    h('aside', {className:'live-shelf', 'aria-label':'Results', 'data-key':'live-shelf'},
      h('div', {className:'live-shelf-top'}, h('h2', {className:'live-shelf-h'}, 'Results'), liveFoldBtn('right')),
      resultsHost(sess.id, {key:'shelf-results-' + sess.id, cls:'live-shelf-list', empty:LIVE_SHELF_EMPTY, label:'Results of ' + label, own:true})));
}
// A repaint draws the panel anew; the shelf a pane already showed is put back as it was, so its widgets do not flash
// empty while they load again (the paint gives the keyboard back to a widget that had it).
function liveShelfKeep(old, host) {
  old.forEach(el => {
    if (!el.dataset.key) return;
    const fresh = host.querySelector(`[data-results-host][data-key="${el.dataset.key.replace(/["\\]/g, '')}"]`);
    if (fresh && fresh !== el) fresh.replaceWith(el);
  });
}
// A compact pane's header is one row of icon buttons beside the title (draft D, ORCH-1328): each button keeps its word
// for the screen reader and its tooltip; the row wraps under the title only where even the icons do not fit (a phone).
function liveIconRow(head, compact) {
  if (!compact) return head;
  for (const b of head.querySelectorAll('.live-ctl > .live-pbtn')) {
    b.classList.add('icon');
    b.querySelector('.live-word')?.classList.add('sr-only');
  }
  return head;
}
// The body of a pane: the History tab, the Start choice, or the session itself with its message box (ORCH-345).
function livePaneBody(key, sess, label) {
  if (sess?.running) liveWasRunning.add(sess.id);
  // ORCH-3272: a helper that ran and stopped keeps its chat and its message box; Fresh start opens the Start choice
  const stopped = !!sess && !sess.kind && !sess.running && typeof window.liveStoppedPane === 'function' && window.liveStoppedPane(sess, liveWasRunning.has(sess.id));
  // ORCH-4701: a ticket no helper worked on yet, with words in its chat: the same conversation as on the Chat page
  const spoken = !!sess && !sess.kind && !sess.running && !stopped && !snapshot && typeof oneChatSpoken === 'function' && oneChatSpoken(ticketOf(sess.id));
  const fresh = (stopped || spoken) && !!window.liveFreshOpen?.(sess.id);
  if (spoken && !fresh && !(typeof liveHistShown === 'function' && liveHistShown(sess))) return oneChat(ticketOf(sess.id), 'panel');
  return typeof liveHistShown === 'function' && liveHistShown(sess) ? h('div', {className:'live-pb live-pb-hist'}, liveHistBody(sess))
      : sess && !sess.kind && !sess.running && (!(stopped || spoken) || fresh) && typeof window.liveStartBody === 'function' ? h('div', {className:'live-pb live-pb-start'}, fresh ? liveFreshBack(sess) : liveEndedNote(sess), window.liveStartBody(sess))
      : sess?.ended ? h('div', {className:'live-pb live-pb-start'}, liveEndedBody(sess, label))
      : sess ? h('div', {className:'live-pb', 'data-live-body':key, 'data-live-kind':sess.kind || null, 'data-stopped-chat':stopped ? '' : null},
      // ORCH-2199 (owner picks A a, H a): no lines about the session above the screen; tool, model, open time and Open
      // ticket are in the status pill's popover. The line stays only for a waiting question the card cannot show.
      h('p', {className:'live-now', 'data-live-now':'', hidden:true}),
      sess.kind === 'terminal' ? null : h('div', {className:'live-ask', 'data-live-ask':'', role:'group', 'aria-label':'Question for you', hidden:true}),
      sess.kind === 'terminal' ? null : h('div', {className:'live-end-idle', 'data-live-idle':'', role:'status', hidden:true}),
      typeof liveChatBox === 'function' ? liveChatBox(sess, label) : null,
      // the helper's browser, small and live (ORCH-1494): under the conversation, its newest line
      !sess.kind && typeof browsePeekHost === 'function' ? browsePeekHost(sess.id, 'pane') : null,
      sess.kind ? null : h('p', {className:'meta', 'data-live-log-note':'', 'data-key':'live-log-note', hidden:true}),  // a one-step helper's log instead of its screen (ORCH-1797)
      h('pre', {className:'live-lines', 'data-live-lines':'', 'aria-label':'Last lines of ' + label, tabindex:'0', hidden:true}),
      typeof liveMsgBox === 'function' ? liveMsgBox(sess, {stopped}) : null)
      : h('div', {className:'live-pb'}, h('p', {}, 'This session is no longer in the list.'));
}
// Above the Start choice that Fresh start opened (ORCH-3272): the way back to the stopped helper's chat.
function liveFreshBack(sess) {
  return h('div', {className:'row', 'data-key':'live-fresh-back'},
    h('button', {type:'button', className:'btn ghost sm', 'data-live-fresh-back':sess.id}, 'Back to the chat'));
}
// ORCH-1664 (technical finding 4): a session that ends while its pane is open says so plainly above the Start choice,
// instead of the pane quietly turning into it. Only for a session this page saw working (a ticket opened without a
// helper shows the Start choice alone).
const liveWasRunning = new Set();
function liveEndedNote(sess) {
  if (!liveWasRunning.has(sess.id)) return null;
  return h('div', {className:'live-ended', role:'status', 'data-key':'live-ended-note'},
    h('h3', {}, 'This session ended.'),
    h('p', {className:'meta'}, 'Its messages and results stay on the ticket. Start a helper below to go on, or open History to read it again.'));
}
// An ended helper without a ticket (ORCH-817): Start again goes on with the same conversation (`session.new`), and
// History lists the earlier conversations with Reopen (pages/live-history.js, `orch run history` of its hidden ticket).
function liveEndedBody(sess, label) {
  return h('div', {className:'live-ended'},
    h('h3', {}, label + ' has ended'),
    // ORCH-4696: the Manager's chat always starts new, from its memory page
    h('p', {className:'meta'}, sess.kind === 'manager' ? 'What was said is kept to read. The next one starts new, with what the Manager noted down.' : 'Its conversation is kept. Continue where it stopped, or reopen an earlier conversation.'),
    h('div', {className:'row'}, h('button', {type:'button', className:'btn outline sm', 'data-live-again':sess.kind, 'data-session':sess.id, 'data-key':'live-start-again'}, sess.kind === 'manager' ? 'Start it' : 'Continue')),
    typeof liveHistBody === 'function' ? liveHistBody(sess) : null);
}
// ORCH-5536: Continue on Empty helper 2 and up names it by its id, as End does (liveEndSessionArgs); the kind alone
// is number 1.
async function liveStartAgain(kind, b, id = b?.dataset?.session) {
  const sess = array(state?.sessions).find(o => o && o.id === id) || {};
  if (b) b.disabled = true;
  const r = await act('session.new', liveEndSessionArgs(kind, sess), {quiet:true});
  if (b) b.disabled = false;
  if (r.ok) window.orch?.toast?.(kind === 'manager' ? 'The Manager is there.' : 'It goes on with the same conversation.', 'ok');
  else (window.liveFail || ((t, f) => window.orch?.toast?.(t || f, 'error')))(r.text, 'Could not start it again.', () => liveStartAgain(kind, null, id));
}
document.addEventListener('click', e => {
  const b = e.target.closest?.('#live-dock [data-live-again]');
  if (!b || b.disabled) return;
  liveStartAgain(b.dataset.liveAgain, b);
});
// The waiting question of a ticket's pane: its words, one button per option and a field for an own answer, so it is
// answered where it is shown (ORCH-675). Written only when the question changes, so a typed answer stays.
const liveAskDrafts = new Map();
// With answer buttons the own answer is folded away behind "Write an answer", as draft D shows only the buttons
// (ORCH-1568): a short split pane keeps its buttons in sight. Opened once (or with typed words) it stays open.
const liveAskOpen = new Set();
// ORCH-1616: the screen question last answered per session, so its card does not come back before the helper moves on
const liveAskSaid = new Map();
// An answer waits LIVE_ASK_UNDO_MS with Undo on its toast before it is sent (as on Home, ORCH-1359); meanwhile the
// question is hidden in every pane. Leaving the page sends it at once, so it is not lost.
const LIVE_ASK_UNDO_MS = 5200, liveAskPending = new Map();  // ticket/question → send now
addEventListener('pagehide', () => { for (const now of [...liveAskPending.values()]) now(); });
// ORCH-2197 (owner pick C a, 26 Nov): a helper that waits for an OK on its screen gets an OK card in its pane, in
// Chat and in Terminal view: what it wants to run, shown (owner's comment), and Allow once / Don't allow / Open terminal.
// The two answers come only with a prompt the server recognised on the screen just now (GET /api/term/confirm); the
// answer names that prompt (its digest), so a screen that changed meanwhile is never answered. Nothing without a click.
const liveOk = new Map();  // session → {at, prompt, loading, busy}
const LIVE_OK_MS = 2500;  // the prompt is read again at most this often while the card shows
const LIVE_OK_LEAD = 'Your OK on the screen';
function liveOkWaits(live) { return live?.status === 'needs-you' && String(live.detail || '').startsWith(LIVE_OK_LEAD); }
async function liveOkLoad(id) {
  const o = liveOk.get(id) || {};
  if (o.loading || o.busy || (o.at && Date.now() - o.at < LIVE_OK_MS)) return;
  liveOk.set(id, {...o, loading:true});
  let prompt = null;
  try {
    const r = await fetch('/api/term/confirm?ticket=' + encodeURIComponent(id), {headers:{Accept:'application/json'}});
    if (r.ok) prompt = (await r.json())?.prompt || null;
  } catch { /* offline for a moment: the card keeps Open terminal */ }
  liveOk.set(id, {...liveOk.get(id), loading:false, at:Date.now(), prompt});
  liveLayerFill();
}
async function liveOkAnswer(id, prompt, choice) {
  const o = liveOk.get(id) || {};
  if (o.busy) return;
  liveOk.set(id, {...o, busy:true});
  liveLayerFill();
  const post = typeof liveTermPost === 'function' ? liveTermPost : async () => ({ok:false, status:0, text:''});
  const r = await post('/api/term/confirm', {ticket:id, answer:choice, digest:prompt.digest});
  liveOk.set(id, {at:0, prompt:null, busy:false});  // read the screen again on the next round
  if (r.ok) window.orch?.toast?.(choice === 'yes' ? 'Allowed once.' : 'Not allowed. The helper goes on without it.', 'ok');
  // the screen may have moved on, so the toast's button opens the terminal rather than sending the answer again
  else window.liveFail?.(r.text, 'That did not reach the helper. Answer it in the terminal.', () => { if (typeof liveViewSet === 'function') liveViewSet(id, 'term'); liveLayerFill(); }, 'Open terminal');
  liveLayerFill();
}
function liveOkFill(box, id, live) {
  liveOkLoad(id);
  const o = liveOk.get(id) || {}, p = o.prompt && !o.prompt.unclear ? o.prompt : null, term = typeof liveViewOf === 'function' && liveViewOf(id) === 'term';
  const asks = String(live.detail || '').slice(LIVE_OK_LEAD.length).replace(/^:\s*/, '');
  const cmd = p ? (p.command || '') : asks;
  const sig = ['ok', p?.digest || '', cmd, p?.reason || '', o.busy ? 1 : 0, term ? 1 : 0].join('\u0001');
  if (box.dataset.sig === sig && !box.hidden) return;
  box.dataset.sig = sig; box.textContent = ''; box.hidden = false;
  box.setAttribute('aria-label', 'Your OK for the helper');
  const title = cmd ? 'Helper asks to run a command' : 'Helper asks for your OK';
  box.append(h('p', {className:'live-ask-q live-ok-t', 'data-key':'live-ok-title'}, window.UI?.statusIcon ? window.UI.statusIcon('needs') : null, title));
  const why = p?.reason || (p && !cmd ? p.question : '');
  if (why) box.append(h('p', {className:'meta live-ask-why', 'data-key':'live-ok-why'}, why));
  if (cmd) box.append(h('pre', {className:'code-block live-ok-cmd', 'data-key':'live-ok-command', tabindex:'0', 'aria-label':'The command'}, cmd));
  const btns = [];
  if (p) {
    const yes = h('button', {type:'button', className:'btn primary sm', 'data-key':'live-ok-allow', disabled:o.busy || null}, 'Allow once');
    const no = h('button', {type:'button', className:'btn outline sm', 'data-key':'live-ok-deny', disabled:o.busy || null}, 'Don\u2019t allow');
    yes.addEventListener('click', () => liveOkAnswer(id, p, 'yes'));
    no.addEventListener('click', () => liveOkAnswer(id, p, 'no'));
    btns.push(yes, no);
    if (window.orchLogin?.may && !window.orchLogin.may('term.confirm')) box.append(h('p', {className:'meta', 'data-key':'live-ok-owner'}, 'Only the owner can allow this. Ask the owner to answer it.'));  // ORCH-4980
  } else if (term) {
    box.append(h('p', {className:'meta', 'data-key':'live-ok-here'}, 'Answer it in the terminal.'));
  }
  if (!term) btns.push(h('button', {type:'button', className:'btn ghost sm', 'data-live-view':'term', 'data-session':id, 'data-key':'live-ok-term'}, 'Open terminal'));
  if (btns.length) box.append(h('div', {className:'live-ask-opts'}, ...btns));
}
// the page beside the panel shows this ticket's question card: the ticket's own page, or Review with its question on
// top (not on a phone: the panel covers the page)
function liveAskOnPage(id) {
  if (typeof liveLayerPhone === 'function' && liveLayerPhone()) return false;
  if (typeof chatFollowPage !== 'function' || chatFollowPage() !== id) return false;
  const onTicket = route().kind === 'ticket', onReview = typeof reviewListCur === 'string' && reviewListCur.startsWith('core:q:' + id + ':');
  const card = onTicket ? document.querySelector('main .next-question') : onReview ? document.querySelector('main .swipe-card:not(.under):not(.under2)') : null;
  return !!card && card.getClientRects().length > 0;
}
// ORCH-4704: a session without a ticket (Manager, Chat helper, Empty helper) has a hidden ticket the page does not list:
// its open questions come with its row in state.sessions.
function liveAskTicket(id) {
  return ticketOf(id) || (Array.isArray(state?.sessions) ? state.sessions : []).find(x => x && x.id === id) || null;
}
function liveAskFill(box, id) {
  // a session that waits on a question its ticket does not carry here (yet) still shows the card, with the way to answer
  // it on the ticket (ORCH-1328: a split pane or the phone sheet showed only the bold words, nothing to press)
  // (a question the ticket answered already is not shown again while the sessions answer still names it)
  const live = window.LiveSessions?.get(id) || null, t = liveAskTicket(id), words = x => String(x || '').split(/\s+/).join(' ').trim();
  const asked = live?.status === 'needs-you' ? words(live.question) : '';
  if (liveAskSaid.has(id) && liveAskSaid.get(id) !== asked) liveAskSaid.delete(id);  // the helper moved on: a new ask shows again
  const known = asked && Array.isArray(t?.questions) && t.questions.some(x => x && words(x.text).slice(0, 300) === asked.slice(0, 300));  // orch sends the first 300 characters
  // ORCH-1616: one question card everywhere: a question the helper asks on its screen gets the same card, its own answer
  // goes straight to that helper (lone), never a lone "Answer on the ticket" button
  const lone = asked && !known ? {id:'', digest:'', text:asked, options:[], plain:true, lone:true} : null;
  // ORCH-3274: every open ask of the ticket, newest on top (pages/livepinned.js); an answer still in its Undo window is
  // not shown again (ORCH-1359)
  // (a Review row, ORCH-1643, keeps its one question: the stack is the pane's)
  const inPane = !!box.closest?.('#live-dock, [data-one-chat]');
  const all = snapshot ? [] : (inPane && typeof window.livePinItems === 'function' ? window.livePinItems(t) : [liveAskModel(t)].filter(Boolean));
  // ORCH-7038: what stands as a card in this chat is not asked a second time above the box
  const cards = inPane && typeof chatCardAsks === 'function' ? chatCardAsks(box, id) : new Set();
  const items = all.filter(x => !liveAskPending.has(id + '/' + x.id) && !cards.has(x.id));
  if (!snapshot && lone && liveAskSaid.get(id) !== lone.text && !liveAskPending.has(id + '/')) items.unshift(lone);
  const okWaits = liveOkWaits(live), up = cards.size ? chatCardPointer(id) : null;
  if (!items.length && okWaits) { liveOkFill(box, id, live); return; }  // ORCH-2197: the helper waits for an OK on its screen
  const max = !inPane || (typeof liveLayerPhone === 'function' && liveLayerPhone()) ? 1 : (window.LIVE_PIN_MAX || 3);  // the phone: one card high
  const open = !!window.livePinOpen?.(id), view = window.livePinShown ? window.livePinShown(items, open, max) : {shown:items.slice(0, 1), more:0};
  // ORCH-4701: a question shows once per page: the open ticket page has its card, so the panel beside it only points there
  if (items.length && !okWaits && !lone && box.closest?.('#live-dock') && liveAskOnPage(id)) {
    if (box.dataset.sig === 'on-page') return;
    box.dataset.sig = 'on-page'; box.textContent = ''; box.hidden = false;
    box.setAttribute('aria-label', 'Question for you');
    box.append(h('p', {className:'live-ask-why', 'data-key':'one-answer-on-card'}, 'A question waits. Answer it on the card.'));
    return;
  }
  const started = q => q.run && typeof window.liveJobsFor === 'function' && window.liveJobsFor(id).some(r => r.job.card === q.id && r.job.state === 'running');
  // ORCH-3454: the OK card also shows beside open asks (the helper is stopped until it is answered), so its own state
  // (the prompt read, busy, the view) is part of the stack's sig
  const okNow = okWaits ? (liveOkLoad(id), liveOk.get(id) || {}) : null;
  const okSig = okNow ? ['ok', okNow.prompt?.digest || '', okNow.prompt?.unclear ? 1 : 0, okNow.busy ? 1 : 0, String(live.detail || ''), typeof liveViewOf === 'function' ? liveViewOf(id) : ''].join('\u0003') : '';
  const sig = [okSig, up ? chatCardTail.get(id) : '', open ? 1 : 0, max, ...view.shown.map(q => [q.id, q.digest, q.text, q.options.join('|'), started(q) ? 1 : 0].join('\u0001')), view.more].join('\u0002');
  if (box.dataset.sig === sig) {  // the same asks: a run card still follows its command (ORCH-7015)
    for (const q of view.shown) {
      const old = q.run ? [...box.querySelectorAll('.live-pin')].find(n => n.dataset.q === q.id)?.querySelector('.run-card') : null;
      old?.runUpdate?.({underway:q.q?.run_login, last:q.q?.run_last, left:q.q?.run_left});
    }
    return;
  }
  box.dataset.sig = items.length || up ? sig : ''; box.textContent = ''; box.hidden = !items.length && !up;
  if (up) box.append(up);
  if (!items.length) { if (up) box.setAttribute('aria-label', 'Question for you'); return; }
  box.setAttribute('aria-label', items.length === 1 ? 'Question for you' : items.length + ' things for you');
  // ORCH-3454: a helper stopped at an OK on its screen gets the whole OK card (Allow once / Don't allow) on top of the
  // asks, not only a line that points to the terminal
  if (okWaits) { const ok = h('div', {className:'live-pin', 'data-key':'live-pin-ok'}); liveOkFill(ok, id, live); box.append(ok); }
  view.shown.forEach((q, i) => box.append(liveAskItem(box, id, q, i, started(q))));
  if (view.more || (open && items.length > max)) {
    const more = h('button', {type:'button', className:'btn ghost sm', 'data-key':'live-pin-more', 'aria-expanded':String(open)}, open ? 'Show fewer' : 'and ' + view.more + ' more');
    more.addEventListener('click', () => { window.livePinToggle?.(id, !open); box.dataset.sig = ''; liveAskFill(box, id); box.querySelector('[data-key="live-pin-more"]')?.focus(); });
    box.append(more);
  }
}
// One ask of the stack: its words, and the one click that answers it (an option, Run it now or Run once, or the ticket for
// a card the pane cannot show). The newest (i 0) keeps the keys the pane always had.
function liveAskItem(box, id, q, i, started = false) {
  const key = k => i === 0 ? 'live-ask-' + k : 'live-pin-' + i + '-' + k;
  const wrap = h('div', {className:'live-pin', 'data-pin':String(i), 'data-q':q.id || ''});
  const send = async answer => {
    const text = String(answer || '').trim(), slot = id + '/' + q.id; if (!text || box.dataset.busy || liveAskPending.has(slot)) return;
    // a disabled or removed button drops the keyboard to the page, where Esc no longer reaches the layer (ORCH-709):
    // it goes back into the pane (the next question or Open ticket)
    const had = box.contains(document.activeElement) && !!box.closest('#live-dock');  // on the Review page (ORCH-1643) the keyboard stays where it is
    let toast = null, over = false;
    const undone = await new Promise(done => {
      const timer = setTimeout(() => finish(false), LIVE_ASK_UNDO_MS);
      // once the window ends the answer goes out: a later Undo (the toast kept open by the keyboard or the mouse) does nothing
      const finish = back => { clearTimeout(timer); if (over) return; over = true; if (back) liveAskPending.delete(slot); done(back); };
      liveAskPending.set(slot, () => finish(false));
      liveLayerFill();
      if (had) { liveLayerWant = {id, until:Date.now() + 5000, ask:true}; liveLayerTake(); requestAnimationFrame(liveLayerTake); }
      toast = window.orch?.toast?.('Answered: ' + text, 'ok', () => { finish(true); liveLayerFill(); }, {name:text});
    });
    if (undone) return;
    toast?.endAction?.();  // sent: a late Undo would do nothing
    const r = q.lone ? await act('run.send', {ticket:id, text}) : await act('answer', {ticket:id, question:q.id, digest:q.digest, answer:text});
    if (r.ok && q.lone && typeof liveChatNote === 'function') liveChatNote(id, text);  // it shows in the chat at once
    if (r.ok && q.lone) liveAskSaid.set(id, q.text);  // answered: not shown again while the sessions answer still names it
    liveAskPending.delete(slot);
    if (r.ok) liveAskDrafts.delete(slot);
    else (window.liveFail || ((t, f) => window.orch?.toast?.(t || f, 'error')))(r.text, 'Could not send your answer.', () => { if (q.lone || liveAskTicket(id)?.questions?.some(x => x && x.id === q.id && x.answer == null)) send(text); }, 'Send again');  // the question and the typed words come back; Send again only while that question still waits
    liveLayerFill();
    // the answer redraws the pane: the keyboard goes back into it again unless the person moved it out meanwhile
    const now = document.activeElement;
    if (had && (!now || now === document.body || now.closest?.('#live-dock'))) { liveLayerWant = {id, until:Date.now() + 5000, ask:true}; liveLayerTake(); requestAnimationFrame(liveLayerTake); }
  };
  wrap.append(h('p', {className:'live-ask-q'}, q.text));
  const why = liveAskWhy(q);
  if (why) wrap.append(h('p', {className:'meta live-ask-why', 'data-key':key('why')}, why));
  if (typeof q.q?.arrived === 'string' && q.q.arrived) wrap.append(h('p', {className:'meta', 'data-key':key('arrived')}, q.q.arrived));  // ORCH-5833
  // ORCH-4704: without a ticket page the plan of a plan card is read here, else its words are nowhere on the page
  const plan = !ticketOf(id) && q.q?.card?.kind === 'plan' && Array.isArray(q.q.card.preview?.paras) ? q.q.card.preview.paras.filter(x => typeof x === 'string' && x.trim()) : [];
  if (plan.length && window.FileViewer?.renderMd) wrap.append(h('div', {className:'live-ask-doc', 'data-key':key('plan'), tabindex:'0', role:'group', 'aria-label':'The plan'}, window.FileViewer.renderMd(plan.join('\n\n'))));
  // ORCH-3274: a run card answers with its own buttons (Run it now, or Run once for a command orch did not check)
  if (q.run && typeof runCardNode === 'function') {
    const node = runCardNode(id, q.q, {started});
    if (node) { wrap.append(node); return wrap; }
  }
  const fill = on => 'btn outline sm' + (on ? ' suggested' : '');
  // ORCH-3069: a question that no longer matters (answered another way, done elsewhere) is settled in one click; the
  // helper is told and the ticket can move on. Not on a question only on the helper's screen (no ticket question).
  const discard = q.lone ? null : h('button', {type:'button', className:'btn ghost sm', 'data-key':key('discard'), title:'It no longer matters: close it without an answer', 'aria-label':'Discard this question: it no longer matters'}, 'Discard');
  discard?.addEventListener('click', async () => {
    if (discard.disabled || box.dataset.busy) return;
    discard.disabled = true;
    const r = await act('question.discard', {ticket:id, question:q.id, digest:q.digest});  // ORCH-5522: the question as shown
    if (r.ok) { liveAskDrafts.delete(id + '/' + q.id); window.orch?.toast?.('Discarded · the helper is told', 'ok'); liveLayerFill(); return; }
    discard.disabled = false;
    (window.liveFail || ((t, f) => window.orch?.toast?.(t || f, 'error')))(r.text, 'Could not discard this question.');
  });
  // ORCH-5315: a merge card goes straight to its card, where Merge and Not now are
  if (!q.plain) { wrap.append(h('div', {className:'live-ask-opts'}, h('a', {className:'btn outline sm', href:q.merge ? '#review?card=' + encodeURIComponent('core:q:' + id + ':' + q.id) : '#ticket/' + encodeURIComponent(id), 'data-key':key('open')}, q.merge ? 'Look and answer' : 'Answer on the ticket'), discard)); return wrap; }
  const row = h('div', {className:'live-ask-opts'});
  // at most one filled button per pane, as in draft D (ORCH-1357): the suggested choice when it has a reason (ORCH-1643);
  // the own answer's Send stays outlined (the message box's Send is always outlined)
  q.options.forEach((o, n) => { const b = h('button', {type:'button', className:fill(i === 0 && !!q.suggest && o === q.suggest), 'data-key':key('option-' + n)}, o); b.addEventListener('click', () => send(o)); row.append(b); });
  const input = h('input', {type:'text', className:'input', 'data-key':key('text'), placeholder:q.options.length ? 'Or write an answer' : 'Write an answer', 'aria-label':'Your answer', value:liveAskDrafts.get(id + '/' + q.id) || ''});
  input.addEventListener('input', () => liveAskDrafts.set(id + '/' + q.id, input.value));  // a redraw of the pane keeps it
  const go = h('button', {type:'button', className:'btn outline sm', 'data-key':key('send')}, 'Send');
  go.addEventListener('click', () => send(input.value)); input.addEventListener('keydown', e => { if (e.key === 'Enter') send(input.value); });
  const line = h('div', {className:'live-ask-line'}, input, go), slot = id + '/' + q.id;
  if (q.options.length && !liveAskOpen.has(slot) && !input.value) {
    line.hidden = true;
    const write = h('button', {type:'button', className:'btn ghost sm', 'data-key':key('write'), 'aria-expanded':'false'}, 'Write an answer');
    write.addEventListener('click', () => { liveAskOpen.add(slot); line.hidden = false; write.remove(); input.focus(); });
    row.append(write);
  }
  if (discard) (q.options.length ? row : line).append(discard);
  if (q.options.length) wrap.append(row);
  wrap.append(line);
  return wrap;
}
// The live part of a pane, written in place on every answer of the sessions API: no repaint, so the keyboard place,
// an open menu and the scroll of the lines stay.
function liveLayerFill() {
  liveWhereFill(document.getElementById('live-dock') || document);
  window.oneChatRefill?.();  // the same chat on the page (pages/onechat.js, ORCH-4701)
  for (const body of document.querySelectorAll('#live-dock [data-live-body]:not([data-one-chat])')) {  // onechat.js fills its own
    const live = window.LiveSessions?.get(body.dataset.liveBody) || null;
    const now = body.querySelector('[data-live-now]'), pre = body.querySelector('[data-live-lines]');
    const kind = body.dataset.liveKind || '';  // a session without a ticket (ORCH-364)
    // a sign-in card's window in front (ORCH-865): the pane is titled Sign-in and needs no line about the terminal
    const text = kind === 'terminal' ? (live?.signin ? '' : 'A plain terminal in this workspace, no helper.')
      : !window.LiveSessions?.ready ? 'Loading…' : live ? liveNow(live) : kind ? 'This helper is not on right now.' : 'No helper is working on this ticket right now.';
    if (now.textContent !== text) now.textContent = text;
    // the line is the waiting question when the card has no answers to show: the chat keeps it in sight (ORCH-1361)
    now.toggleAttribute('data-live-q', live?.status === 'needs-you');
    const askBox = liveAskPlace(body);
    if (askBox) liveAskFill(askBox, body.dataset.liveBody);
    const idle = body.querySelector('[data-live-idle]');
    if (idle && typeof window.liveEndIdleFill === 'function') window.liveEndIdleFill(idle, body.dataset.liveBody);
    // only a question the card does not show (ORCH-2199, 687); a quiet helper shows only its pill (ORCH-2201)
    now.hidden = live?.status !== 'needs-you' || (!!askBox && (!askBox.hidden || (typeof chatCardAsks === 'function' && chatCardAsks(askBox, body.dataset.liveBody).size > 0))) || (!!idle && !idle.hidden);
    if (!text) now.hidden = true;  // a sign-in in front: no line about the terminal (ORCH-865)
    const lines = live && Array.isArray(live.lines) ? live.lines.join('\n') : '';
    if (pre.textContent !== lines) {
      pre.textContent = lines;
    }
    pre.hidden = !lines;
    window.UI?.stayAtEnd?.(pre);  // ORCH-6874: the last lines show at their newest
    if (typeof liveViewApply === 'function') liveViewApply(body);
    if (typeof liveTermApply === 'function') liveTermApply(body, live);  // the real screen (pages/liveterm.js)
  }
}
// ORCH-1600 (owner): in the Terminal view the waiting question sits at the top of the Results column on the right, so
// the terminal keeps its full height; with Results folded, a strip, or no Results at all it stays above the screen.
function liveAskPlace(body) {
  const pane = body.closest?.('.live-pane'), box = pane?.querySelector('[data-live-ask]') || body.querySelector('[data-live-ask]');
  if (!box) return null;
  const shelf = pane?.querySelector('.live-shelf'), id = body.dataset.liveBody;
  const side = !!shelf && !pane.hasAttribute('data-fold-right') && typeof liveViewOf === 'function' && liveViewOf(id) === 'term'
    && getComputedStyle(shelf).flexDirection === 'column';
  if (side && box.parentNode !== shelf) shelf.querySelector('.live-shelf-top')?.after(box);
  // ORCH-3274: pinned right above the message box (under the chat), so what waits for you is next to where you write
  else if (!side) { const at = body.querySelector(':scope > .live-msg, :scope > [data-live-msg], :scope > form') || null; if (box.parentNode !== body || box.nextElementSibling !== at) body.insertBefore(box, at); }
  return box;
}
// The layer's part of the bar: Open (when only the bar shows), Place with its menu, and in full screen the way out.
function liveBarEnd(where, s) {
  const name = liveLayerName(), open = where === 'bottom' || where === 'right' || where === 'full';
  return h('span', {className:'live-end', 'data-key':'live-end'},
    where === 'full' ? h('span', {className:'meta live-word'}, 'Esc to leave') : null,
    open ? null : liveBtn('btn sm ghost', 'reopen', 'Open ' + name + ' where it was last', 'up', {'data-key':'live-open'}, 'Open'),
    where === 'full' ? liveBtn('btn icon sm ghost', 'leave-full', 'Leave full screen', 'full-exit', {'data-key':'live-bar-leave'})
      : liveBtn('btn sm ghost', 'menu', 'Where ' + name + ' sits', where === 'right' ? 'dock-right' : 'dock-bottom', {'data-menu':'bar', 'aria-expanded':String(s.menu === 'bar'), 'data-key':'live-place'}, open ? (where === 'right' ? 'Right' : 'Bottom') : ''),
    s.menu === 'bar' ? livePlaceMenu(where, false) : null);
}
// The bar of the bar task (pages/livebar.js, window.LiveBar) when it is there; else a minimal bar of the layer's own.
function liveBarShared() {
  return window.LiveBar && typeof window.LiveBar.mount === 'function' && typeof window.LiveBar.end === 'function' ? window.LiveBar : null;
}
function liveBar(where, s) {
  const name = liveLayerName();
  return h('div', {className:'live-bar', role:'group', 'aria-label':name + ' bar', 'data-key':'live-bar', 'data-toast-clear':''},
    h('a', {className:'live-home', href:'#addon/' + encodeURIComponent(liveLayerPage()?.name || ''), title:name + ' start page'}, name),
    h('div', {className:'live-bar-sessions', 'data-key':'live-bar-sessions'}),
    liveBarEnd(where, s));
}
function liveLayerTree(s, where) {
  if (where === 'side') {
    const name = liveLayerName();
    return h('button', {type:'button', className:'live-edge', 'data-live':s.panes.length ? 'reopen' : 'place', 'data-mode':'bar', 'data-key':'live-edge', 'data-toast-clear':'', 'aria-label':'Open ' + name + ' again'}, liveIc('dock-side'), h('span', {}, name));
  }
  const bar = liveBarShared() ? null : liveBar(where, s);
  if (where === 'bar' || !s.panes.length) return bar;
  const dim = where === 'right' ? 'width' : 'height', px = s[dim], v = liveLayerView(s, where);
  const panel = h('div', {className:'live-panel', 'data-mode':where, 'data-n':String(v.shown.length), 'data-key':'live-panel', 'data-toast-clear':''},
    where === 'full' ? null : h('div', {className:'live-grip', role:'separator', tabindex:'0', 'data-live-grip':dim,
      'aria-orientation':dim === 'width' ? 'vertical' : 'horizontal', 'aria-label':dim === 'width' ? 'Width of the panel' : 'Height of the panel',
      ...liveGripValues(dim, px), title:'Drag or use the arrow keys to resize'}),
    liveTreeDraw(v.tree, '', k => livePane(k, where, s, {...v, fresh:!!liveLayerWasPanes.length && !liveLayerWasPanes.includes(k) && !liveSettle.has(k)})));
  return fragment(panel, bar);
}
// ORCH-2200: the split tree drawn: a node is a row or column of its children with a 1 px divider between two (drag it,
// arrow keys move it, double click makes the split equal); each child takes its share (--f).
function liveTreeDraw(t, path, pane) {
  if (!t) return null;
  if (typeof t === 'string') return pane(t);
  const box = h('div', {className:'live-split', 'data-dir':t.d, 'data-path':path, 'data-key':'live-split'});
  t.k.forEach((c, i) => {
    if (i) box.append(liveDivider(t, path, i - 1));
    const el = liveTreeDraw(c, path === '' ? String(i) : path + '.' + i, pane);
    el.style.setProperty('--f', String(t.z[i]));
    box.append(el);
  });
  return box;
}
function liveDivider(t, path, i) {
  const pct = Math.round(t.z[i] / (t.z[i] + t.z[i + 1]) * 100);
  return h('div', {className:'live-div', role:'separator', tabindex:'0', 'data-live-div':'', 'data-path':path, 'data-i':String(i), 'data-key':'live-divider',
    'aria-orientation':t.d === 'row' ? 'vertical' : 'horizontal', 'aria-label':t.d === 'row' ? 'Width of the panes beside it' : 'Height of the panes above and below it',
    'aria-valuemin':String(LIVE_SHARE_MIN * 100), 'aria-valuemax':String(100 - LIVE_SHARE_MIN * 100), 'aria-valuenow':String(pct),
    title:'Drag or use the arrow keys to resize; double click for equal sizes'});
}
// A focusable separator must say its size (ARIA): smallest, largest and now, in px. Without a kept size the CSS default
// (45% of the height, 42% of the width up to 760 px) stands in until liveLayerPad writes the measured one.
function liveGripValues(dim, px) {
  const [lo, share] = LIVE_SIZE[dim], room = dim === 'width' ? window.innerWidth : window.innerHeight;
  const hi = Math.max(lo, Math.round(room * share)), def = dim === 'width' ? Math.min(room * 0.42, 760) : room * 0.45;
  const now = Math.round(Math.min(hi, Math.max(lo, px || def)));
  return {'aria-valuemin':String(lo), 'aria-valuemax':String(hi), 'aria-valuenow':String(now)};
}
// What the panel shows: on a phone only the selected session; whether the panes are narrow; what Add beside opens.
// ORCH-261 ship stop: the page behind has cards to answer (Review or Home with something waiting on the person), so
// the bottom panel keeps them in reach and quiet panes fold to the bar.
function liveLayerAnswering() {
  // THE needs-you number (pages/home.js): what Review's heading and Home's cards count
  const kind = typeof route === 'function' ? route().kind : '';
  return (kind === 'review' || kind === 'home') && typeof needsYouTotal === 'function' && needsYouTotal() > 0;
}
// The open ticket sessions with nothing in their chat yet: no finished step, no message, no question, not waiting on
// the person. Sessions without a ticket (plain terminal, Manager, chat helper) never count as quiet.
function liveLayerQuiet(panes) {
  if (typeof liveChatModel !== 'function' || typeof state !== 'object' || !state) return [];
  return array(panes).filter(k => {
    const t = array(state.tickets).find(x => x.id === k);
    if (!t || window.LiveSessions?.get(k)?.status === 'needs-you') return false;
    const sent = typeof liveChatSent === 'object' ? liveChatSent.get(k) : null;
    return liveChatModel(t, state.me || '', liveChatMine(state.runs?.[k], sent)).length === 0;
  });
}
function liveLayerView(s, where) {
  const phone = liveLayerPhone();
  const host = document.getElementById('live-dock');
  const room = where === 'right' ? Math.min(s.width || Math.min(window.innerWidth * 0.42, 760), liveLayerRightMax(document.documentElement.clientWidth, liveLayerSide())) : (host?.offsetWidth || window.innerWidth);
  // ORCH-2200: every pane of the tree shows (the person sized them); a phone shows the selected one, and quiet panes
  // still fold to the bar while the page behind has cards to answer (ORCH-261)
  const hush = liveLayerAnswering() ? liveLayerQuiet(s.panes) : [];
  const shown = phone ? liveLayerFit(s.panes, s.cur, where, room, phone, hush) : liveLayerFit(s.panes, s.cur, 'bottom', Infinity, false, hush).filter(k => s.panes.includes(k));
  const tree = liveTreeKeep(s.tree || liveTreeFrom(s.panes, where), shown);
  const others = liveLayerOthers(s.panes);
  return {shown, tree, n:shown.length, total:s.panes.length, phone, narrow:liveLayerNarrow(where, shown.length, room, phone),
    compact:liveLayerCompact(where, shown.length, room, phone), tight:liveLayerTight(where, shown.length, room, phone), crowded:liveLayerCrowded(where, shown.length, room, phone), pins:liveLayerPins(), others, next:others[0] || ''};
}
// Paints the dock when something it shows changed; a state poll that changes nothing leaves it alone (no flicker, the
// keyboard place and any open menu stay).
function liveLayerPaint() {
  const host = liveDockHost(), s = liveLayerModel(), where = liveLayerAt(s);
  const shown = s.panes.map(liveLayerSession).map(x => x && [x.key, x.title, x.running, x.pill?.textContent || '', !!x.ended, x.live?.status || '', typeof liveEndModel === 'function' ? (m => [m.busy, m.hung])(liveEndModel(x.live)) : null, x.ended && typeof liveHistData === 'object' ? JSON.stringify(liveHistData.get(x.id)?.data || null) : '']);
  const v = s.panes.length && where !== 'bar' && where !== 'side' ? liveLayerView(s, where) : null;
  const key = JSON.stringify([where, typeof chatFollowSig === 'function' ? chatFollowSig(s, where) : '', typeof oneChatSpoken === 'function' ? s.panes.map(k => oneChatSpoken(ticketOf(k))) : '', s.menu, s.panes, s.tree, s.cur, shown, liveRen, v && [v.shown, v.narrow, v.compact, v.tight, v.crowded, v.pins.filter(k => s.panes.includes(k)), v.others], liveLayerName(), liveLayerPage()?.name, typeof liveHistKey === 'function' ? liveHistKey() : null, typeof window.liveStartKey === 'function' ? window.liveStartKey() : null, typeof window.liveModelKey === 'function' ? window.liveModelKey(s.panes) : null, typeof window.livePermKey === 'function' ? window.livePermKey() : null, typeof liveGroupKey === 'function' ? liveGroupKey(s.panes) : null, typeof window.liveVoiceKey === 'function' ? window.liveVoiceKey() : null, typeof window.liveEndKey === 'function' ? window.liveEndKey() : null, typeof window.liveStoppedKey === 'function' ? window.liveStoppedKey(s.panes) : null, liveBootPaintKey()]);
  host.dataset.mode = where;
  const cap = where === 'bottom' && !s.height && !liveLayerPhone() ? liveLayerBottomCap(window.innerHeight, liveLayerAnswering()) : null;
  host.style.setProperty('--live-h', s.height ? s.height + 'px' : cap ? cap + 'px' : '');
  host.style.setProperty('--live-w', s.width ? Math.min(s.width, liveLayerRightMax(document.documentElement.clientWidth, liveLayerSide())) + 'px' : '');
  if (!s.height && !cap) host.style.removeProperty('--live-h');
  if (!s.width) host.style.removeProperty('--live-w');
  const mine = JSON.stringify([where, s.menu, s.panes, s.tree, s.cur, liveRen]);
  const hold = liveLayerHoldStep(liveLayerHeld, {changed:key !== liveLayerPainted, mine:!!liveLayerPainted && mine === liveLayerPaintedMine,
    selecting:liveLayerSelecting(host), now:Date.now()});
  liveLayerHeld = hold.held;
  if (hold.hold && !liveLayerHeldWatch) {
    liveLayerHeldWatch = true;
    // the selection ended (a click elsewhere, Esc): the panel catches up at once
    document.addEventListener('selectionchange', () => { if (liveLayerHeld?.at && !liveLayerSelecting(document.getElementById('live-dock'))) liveLayerPaint(); });
  }
  if (key !== liveLayerPainted && !hold.hold) {
    liveLayerPaintedMine = mine;
    // the panel animates only when it appears or moves, not on every repaint
    if (where === liveLayerWas) host.dataset.still = ''; else delete host.dataset.still;
    const shared = liveBarShared(), keepBar = shared ? document.getElementById('live-bar') : null;
    const typing = document.activeElement?.closest?.('#live-dock [data-live-msg-text]')?.dataset.liveMsgText;  // the message box keeps the keyboard
    const renaming = !!document.activeElement?.closest?.('#live-dock [data-live-ren]');
    // only real shelves: the leaving picture of a pane (motion.js) has no data-key and is never put back
    const shelves = [...host.querySelectorAll('.live-shelf [data-results-host][data-key]')];
    const shelfFocus = shelves.some(el => el.contains(document.activeElement)) ? document.activeElement : null;
    // motion (draft D): where each pane and the panel were, so they can move from there (pages/live-layer.js liveLayerMove)
    const was = liveLayerMotionBefore(host, where);
    if (typeof liveChatPlacesKeep === 'function') liveChatPlacesKeep(host);  // who scrolled up in a chat keeps their place (ORCH-6874)
    host.replaceChildren(...[liveLayerTree(s, where)].filter(Boolean), ...(keepBar ? [keepBar] : []));
    liveShelfKeep(shelves, host);
    if (typeof mountOneChat === 'function') mountOneChat(host);
    // W-047: a session that took a starting pane's place settles in: its body fades in where the starting pane was
    for (const k of liveSettle) host.querySelector('.live-pane[data-session="' + String(k).replace(/["\\]/g, '') + '"] .live-pb')?.classList.add('pane-settle');
    liveSettle.clear();
    if (shelfFocus?.isConnected) shelfFocus.focus({preventScroll:true});  // a taken-out node loses the keyboard; give it back
    if (renaming) host.querySelector('[data-live-ren] input')?.focus({preventScroll:true});
    if (shared) {
      // the shared bar goes after the panel in the dock (on top in full screen) and carries Open and Place at its end
      if (!keepBar || keepBar.parentNode !== host) shared.mount(host, {docked:true});
      shared.end(() => [liveBarEnd(liveLayerAt(liveLayerModel()), liveLayerModel())]);
    }
    if (typing) {
      const box = host.querySelector(`[data-live-msg-text="${typing.replace(/["\\]/g, '')}"]`);
      if (box) { box.focus({preventScroll:true}); box.setSelectionRange(box.value.length, box.value.length); }
    }
    liveLayerMove(host, where, was);
    liveLayerPainted = key;
    liveLayerWas = where;
    // the panes in sight: one that comes into sight (a pane closed and one that did not fit takes its room) slides in
    liveLayerWasPanes = where === 'bar' || where === 'side' ? [] : [...(v?.shown || s.panes)];
  }
  liveLayerTell(s);
  // the room for the layer first (ORCH-1686): a part below that fails must not leave the page's last row and the
  // Review answers under the bar
  document.body.dataset.liveLayer = where;
  liveLayerInert(where === 'full');
  liveLayerPad();
  if (typeof mountOneChat === 'function') mountOneChat(host);
  liveLayerFill();
  if (typeof liveChatPlacesDone === 'function') liveChatPlacesDone();
  if (typeof resultsFillAll === 'function') resultsFillAll(host);  // the Results shelf of each pane
  window.liveStartMount?.();  // the Start choice of a pane with no helper (pages/live-start.js)
  if (typeof mountLiveBrowse === 'function') mountLiveBrowse();  // the helper's browser, small and live (ORCH-1494)
  // the parts above may change the layer's height
  liveLayerPad();
  liveLayerTake();
}
// The keyboard goes into a pane a ticket's button or address opened (ORCH-677). The pane is drawn again when its live
// data or Start choice arrives and that drops the keyboard to the page, so every paint puts it back until the person
// presses a key or clicks somewhere (or 5 seconds pass). After an answer in the pane (`ask`) it goes to the next
// question's first choice when there is one, else to Open ticket (ORCH-709).
// Motion of the layer (draft D, ORCH-1329), on the master motion helpers (kit/motion.js: orch.flip, orch.leave), so
// reduced motion keeps all of it still. The panel's own entry (up from the bottom, in from the right, full screen) is
// CSS (widgets.css .live-panel); here: a pane grows out of the wall tile it was opened from, panes that stay slide and
// resize to their new place when one is added or closed, and the panel leaves for --dur-exit when it closes to the bar.
// ORCH-2200: from two panes on they sit in the split tree's boxes (.live-split), not straight under the panel
const LIVE_PANES_SEL = ':scope > .live-panel .live-pane';
function liveLayerMotionBefore(host, where) {
  const m = window.orch;
  if (!m?.flip || Date.now() - liveLayerActed > 1000) { liveLayerFrom = null; return null; }
  const panel = host.querySelector(':scope > .live-panel');
  const from = liveLayerFrom && Date.now() - liveLayerFrom.at < 1000 ? liveLayerFrom : null;
  liveLayerFrom = null;
  return {panel, rect:panel?.getBoundingClientRect() || null, panes:m.rects(host, LIVE_PANES_SEL, 'data-session'), from, where:liveLayerWas};
}
function liveLayerMove(host, where, was) {
  const m = window.orch;
  if (!was || !m?.flip) return;
  const open = where !== 'bar' && where !== 'side';
  if (!open) {
    // closed to the bar or the side: the old panel fades out where it was instead of vanishing
    if (was.panel && was.rect && was.where !== 'bar' && was.where !== 'side') {
      // ORCH-1662: the leaving picture loses its ids and keys. The message boxes are kept per session and come back
      // on the next opening: the picture gets copies of them, else every reopen added one more microphone
      if (typeof liveMsgBoxes === 'object') for (const kept of liveMsgBoxes.values()) if (was.panel.contains(kept.root)) kept.root.replaceWith(kept.root.cloneNode(true));
      m.leave(was.panel, was.rect, host);
    }
    return;
  }
  const panes = [...host.querySelectorAll(LIVE_PANES_SEL)];
  const grown = was.from && panes.find(p => p.dataset.session === was.from.id && !was.panes.has(p.dataset.session));
  if (grown) {
    // zoom: the pane grows out of its tile; the panel does not slide in at the same time (one move at a time)
    delete grown.dataset.new;
    host.dataset.still = '';
    m.flip(grown, was.from.rect);
  }
  if (was.where !== where) return;  // the panel moved place: its own entry is the one move
  for (const p of panes) if (p !== grown && was.panes.has(p.dataset.session)) m.flip(p, was.panes.get(p.dataset.session));
}
function liveLayerFromTile(id) {
  const tile = document.querySelector('main [data-tile="' + String(id).replace(/["\\]/g, '') + '"]');
  const r = tile?.getBoundingClientRect();
  liveLayerFrom = r && r.width && r.height ? {id, rect:r, at:Date.now()} : null;
}
let liveLayerWant = null;
function liveLayerTake() {
  if (!liveLayerWant) return;
  if (Date.now() > liveLayerWant.until) { liveLayerWant = null; return; }
  const pane = document.querySelector('#live-dock .live-pane[data-session="' + String(liveLayerWant.id).replace(/["\\]/g, '') + '"]');
  if (!pane) return;
  const a = document.activeElement, ask = liveLayerWant.ask && pane.querySelector('[data-live-ask]:not([hidden]) :is(button, input):not(:disabled), .asked-card:not([data-state]) :is(button, input)[data-key^="live-ask-"]:not(:disabled)');
  if (a && a !== document.body && pane.contains(a) && !(ask && a.matches('[data-live-ask]'))) return;
  (ask || pane.querySelector('[data-key="live-status"]') || pane).focus({preventScroll:true});
}
for (const type of ['keydown', 'pointerdown']) document.addEventListener(type, () => { liveLayerWant = null; }, true);
// Full screen covers the page: the page behind leaves the Tab order and the screen reader (inert), so the keyboard
// cannot wander into what is not shown (ORCH-340). Dialogs and live regions stay usable; only what this set is undone.
function liveLayerInert(on) {
  const dock = document.getElementById('live-dock');
  for (const el of document.querySelectorAll('body > *, .shell > *, .shell-body > *')) {  // .shell > *: the side menu too (ORCH-1360)
    if (on) {
      if (el.inert || (dock && el.contains(dock)) || el.matches('script, dialog, #ui-toasts, #ui-toast-say, [aria-live], [role=status], [role=alert]')) continue;
      el.inert = true;
      el.dataset.liveInert = '';
    } else if (el.hasAttribute('data-live-inert')) {
      el.inert = false;
      delete el.dataset.liveInert;
    }
  }
}
// Keeps the page usable behind the layer: room at the bottom for the bar (and the bottom panel), at the right for the
// right panel; the phone's bottom tab bar stays visible under it.
function liveLayerPad() {
  const host = document.getElementById('live-dock');
  if (!host) return;
  const tabbar = document.getElementById('tabbar'), tb = tabbar && getComputedStyle(tabbar).display !== 'none' ? tabbar.offsetHeight : 0;
  host.style.setProperty('--live-bottom', tb + 'px');
  const where = host.dataset.mode, panel = host.querySelector('.live-panel');
  liveLayerRail(where === 'right' && !!panel);
  const pad = where === 'side' || where === 'full' ? 0 : host.offsetHeight;
  document.body.style.setProperty('--live-pad', pad + 'px');
  document.body.style.setProperty('--live-padr', where === 'right' && panel ? panel.offsetWidth + 'px' : '0px');
  // ORCH-1616: beside the right panel a page under 900 px takes its narrow rules (top bar icons only, one column),
  // so its header and rows read normally instead of being squeezed
  const pageRoom = where === 'right' && panel ? document.documentElement.clientWidth - liveLayerSide() - panel.offsetWidth : Infinity;
  const marksWas = liveRoomMarks();
  if (pageRoom < 900) document.body.dataset.liveNarrow = ''; else delete document.body.dataset.liveNarrow;
  // ORCH-1643: under 1100 px (the side split at 1920) a page with a rail beside its list stacks the rail above it
  if (pageRoom < 1100) document.body.dataset.liveStack = ''; else delete document.body.dataset.liveStack;
  // W-001: these two marks are the page-room contract of the kit (DESIGN.md, "The room a page really has"); a page whose
  // code draws two different things (not only CSS) hears of a change here
  if (liveRoomMarks() !== marksWas) window.dispatchEvent(new CustomEvent('orch:page-room', {detail:{narrow:pageRoom < 900, stack:pageRoom < 1100}}));
  // Tab scrolls the next link of the page clear of the layer, never under it (ORCH-1360).
  const root = document.documentElement.style;
  root.setProperty('scroll-padding-bottom', (pad + tb + (pad ? 12 : 0)) + 'px');  // the phone's tab bar sits under the layer; the grip sticks out 8 px above it
  root.setProperty('scroll-padding-right', where === 'right' && panel ? panel.offsetWidth + 'px' : '0px');
  const grip = panel?.querySelector('[data-live-grip]');
  if (grip) {
    const v = liveGripValues(grip.dataset.liveGrip, grip.dataset.liveGrip === 'width' ? panel.offsetWidth : panel.offsetHeight);
    for (const [k, x] of Object.entries(v)) if (grip.getAttribute(k) !== x) grip.setAttribute(k, x);
  }
  window.UI?.toastPlace?.();  // a toast already shown moves with the bar and the message box (ORCH-1359)
}
const liveRoomMarks = () => (document.body.dataset.liveNarrow === undefined ? '' : 'n') + (document.body.dataset.liveStack === undefined ? '' : 's');
function liveLayerRail(right) {
  const shell = document.querySelector('.shell');
  if (!shell) return;
  const wide = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--sidebar-width')) || 232;
  const on = shell.dataset.side !== 'rail' && liveLayerRailWanted(document.documentElement.clientWidth, wide, liveLayerModel().width || LIVE_LAYER_WANT, right && !liveLayerPhone());
  if (on === shell.hasAttribute('data-live-rail')) return;
  shell.toggleAttribute('data-live-rail', on);
  document.body.toggleAttribute('data-live-rail', on);
}
function liveLayerOff() {
  liveLayerInert(false);
  liveLayerRail(false);
  document.getElementById('live-dock')?.remove();
  delete document.body.dataset.liveLayer;
  document.body.style.removeProperty('--live-pad');
  document.body.style.removeProperty('--live-padr');
  const hadMarks = liveRoomMarks();
  delete document.body.dataset.liveNarrow;
  delete document.body.dataset.liveStack;
  if (hadMarks) window.dispatchEvent(new CustomEvent('orch:page-room', {detail:{narrow:false, stack:false}}));
  document.documentElement.style.removeProperty('scroll-padding-bottom');
  document.documentElement.style.removeProperty('scroll-padding-right');
  liveLayerPainted = '';
  liveLayerWas = '';
  liveLayerWasPanes = [];
}
// Called after every page render (app.js): on wherever the live page runs, gone without it (a shared copy, no add-on).
function liveDockSync() {
  window.LiveSessions?.sync();
  if (!liveFocusOn() || !liveLayerPage()) { liveLayerOff(); return; }
  if (typeof chatFollow === 'function') chatFollow();
  liveLayerPaint();
}
// A new answer of the sessions API: the panes' live part in place; the dock itself only when what it shows changed.
window.addEventListener('orch:live-sessions', () => { if (document.getElementById('live-dock')) liveLayerPaint(); });
// For the bar, the wall and the ticket page: open a session in the layer.
window.LiveLayer = {
  open(key, into = false) {  // the bar marks chips by ticket id; a ticket's session button moves the keyboard into the pane
    const id = liveLayerSession(key)?.id || key;
    liveLayerFromTile(id);
    const want = liveSplitWant && Date.now() < liveSplitWant.until && liveLayerModel().panes.includes(liveSplitWant.at) ? liveSplitWant : null;
    liveSplitWant = null;
    if (want && !liveLayerModel().panes.includes(id)) liveLayerDo({type:'split', at:want.at, dir:want.dir, key:id}, liveSel(id, 'live-close'));  // a plain terminal from Split (ORCH-2200)
    else liveLayerDo({type:'open', key:id});
    if (into) { liveLayerWant = {id, until:Date.now() + 5000}; liveLayerTake(); }
  },
  // W-047: New (pages/livebar.js) opens the pane at the click: starting(kind, name, retry) shows the master's starting
  // pane at once (Still starting after LIVE_BOOT_SLOW, one timer per start, never repeated); started(kind, id) puts the
  // session in its place (false when the person closed the pane meanwhile: nothing is opened against their click);
  // failed(kind, name, text, retry) keeps the reason in the pane with Try again (retry null: no Try again).
  starting(kind, name, retry) {
    const key = liveBootKey(kind), at = Date.now();
    liveBooting.set(key, {kind, name:String(name || 'Session'), state:'starting', text:'', retry:null, at});
    setTimeout(() => { const x = liveBooting.get(key); if (x && x.at === at && x.state === 'starting') { x.state = 'slow'; liveLayerPaint(); } }, LIVE_BOOT_SLOW);
    if (liveLayerModel().panes.includes(key)) { liveLayerDo({type:'select', key}); liveLayerPaint(); }
    else this.open(key);
    liveLayerWant = {id:key, until:Date.now() + 5000}; liveLayerTake();
  },
  started(kind, id) {
    const key = liveBootKey(kind), had = liveLayerModel().panes.includes(key);
    liveBooting.delete(key);
    if (!had) { liveLayerPaint(); return false; }
    liveSettle.add(id);
    liveLayerDo({type:'swap', from:key, key:id});
    liveSettle.delete(id);  // used by that paint only (an unchanged paint key leaves it to nobody)
    liveLayerWant = {id, until:Date.now() + 5000}; liveLayerTake();
    return true;
  },
  failed(kind, name, text, retry) {
    const key = liveBootKey(kind), x = liveBooting.get(key);
    liveBooting.set(key, {kind, name:String(x?.name || name || 'Session'), state:'failed', text:String(text || ''), retry:typeof retry === 'function' ? retry : null, at:Date.now()});
    if (liveLayerModel().panes.includes(key)) liveLayerPaint(); else this.open(key);
    document.querySelector('#live-dock ' + liveSel(key, 'pane-starting-again'))?.focus({preventScroll:true});
  },
  place(mode, from) { liveLayerDo({type:'place', mode, from}); },
  beside(key) { const id = liveLayerSession(key)?.id || key; liveLayerFromTile(id); liveLayerDo({type:liveLayerPhone() ? 'open' : 'beside', key:id}); },  // a wall tile's Add beside
  pin(key) { return liveLayerPin(liveLayerSession(key)?.id || key); },
  get mode() { return liveLayerAt(liveLayerModel()); },
  get panes() { return [...liveLayerModel().panes]; },
  get pins() { return liveLayerPins(); },
};

// The session button of a ticket (draft D feature 3): on the ticket page (long: "Watch in" + the page's name) and on every ticket row.
// It opens the ticket's session in the layer; with no helper running the pane offers the Start choice (pages/live-start.js).
// Only where the live page runs; otherwise null and the page keeps what it had (Watch live, Answer).
function liveFocusButton(t, long = false) {
  if (!t?.id || snapshot || !liveFocusOn() || !liveLayerPage() || !window.DashHelpers?.helperState) return null;
  const verb = liveFocusVerb(t, state.runs?.[t.id], window.DashHelpers.helperState);
  if (!verb) return null;
  const name = liveLayerName(), key = window.DashHelpers.ticketKey?.(t) || clean(t.title) || 'this ticket';
  const b = h('button', {type:'button', className:'btn outline sm', 'data-key':'live-session-btn', 'data-ticket':t.id,
    'data-verb':verb, 'aria-label':verb + ' ' + key + ' in ' + name}, long ? verb + ' in ' + name : verb);
  b.addEventListener('click', e => { e.stopPropagation(); window.LiveLayer.open(t.id, true); });
  return b;
}
document.addEventListener('click', e => {
  // Open ticket: the layer would stay over the ticket page (full screen hides it, the bottom panel covers the answer buttons)
  if (e.target.closest?.('#live-dock :is([data-live-ticket], [data-key="term-settings"])')) liveLayerDo({type:'to-ticket'});
  const b = e.target.closest?.('#live-dock [data-live]');
  if (!b) {
    if (liveLayer?.menu && !e.target.closest?.('#live-dock .live-pop')) liveLayerDo({type:'menu', menu:liveLayer.menu});
    return;
  }
  const act = b.dataset.live;
  if (act === 'menu') liveLayerDo({type:'menu', menu:b.dataset.menu},
    /^live-(more-)?split/.test(b.dataset.key || '') ? '[data-key="live-split-menu"] .live-opt' : `[data-menu="${b.dataset.menu}"]`);  // a split menu's next step: the keyboard goes into the choice
  else if (act === 'place') liveLayerDo({type:'place', mode:b.dataset.mode}, b.dataset.mode === 'side' ? '[data-key="live-edge"]' : '[data-key="live-place"]');
  else if (act === 'reopen') {
    const s = liveLayerModel();
    if (s.panes.length) liveLayerDo({type:'reopen'}, '.live-pane :is([data-key="live-min"], [data-key="live-pane-more"])');
    else { const first = liveLayerFirst(); if (first) liveLayerDo({type:'open', key:first}, '.live-pane :is([data-key="live-min"], [data-key="live-pane-more"])'); else liveLayerDo({type:'place', mode:'bar'}, '[data-key="live-open"]'); }
  }
  else if (act === 'full') liveLayerDo({type:'place', mode:'full'}, '[data-key="live-full"]');
  else if (act === 'leave-full') liveLayerDo({type:'leave-full'}, LIVE_BACK_FROM_FULL);
  else if (act === 'min') liveLayerDo({type:'min'}, '[data-key="live-open"]');
  else if (act === 'close') {
    const s = liveLayerModel(), at = s.panes.indexOf(b.dataset.session);
    liveBooting.delete(b.dataset.session);  // W-047: a starting pane closed: its session, when it comes, opens no pane
    liveLayerDo({type:'close', key:b.dataset.session}, s.panes.length > 1 ? liveSel(s.panes[at + 1] || s.panes[at - 1], 'live-close') : '[data-key="live-open"]');
  }
  else if (act === 'beside-pick') liveLayerDo({type:'beside', key:b.dataset.session}, liveSel(b.dataset.session, 'live-close'));
  else if (act === 'split-pick') {  // ORCH-2200: the picked session goes right of or below the pane, in the view picked
    const id = b.dataset.session;
    if (typeof liveViewSet === 'function' && !liveLayerSession(id)?.kind) liveViewSet(id, b.dataset.view === 'term' ? 'term' : 'chat');
    liveLayerDo({type:'split', at:b.dataset.at, dir:b.dataset.dir, key:id}, liveSel(id, 'live-close'));
  }
  else if (act === 'split-new') {
    const menu = liveLayerModel().menu;
    if (menu) liveLayerDo({type:'menu', menu});
    liveSplitWant = {at:b.dataset.at, dir:b.dataset.dir, until:Date.now() + 60000};
    if (liveSplitPlain() && window.LiveNew?.start) window.LiveNew.start('terminal'); else liveSplitWant = null;
  }
  else if (act === 'select') liveLayerDo({type:'select', key:b.dataset.session}, liveSel(b.dataset.session, 'live-close'));
  else if (act === 'swap') {  // a row of the group switcher: History closes, the keyboard stays on the row
    const to = b.dataset.to;
    if (typeof liveHistOpen === 'object') liveHistOpen.delete(b.dataset.session);
    liveLayerDo({type:'swap', from:b.dataset.session, key:to}, liveSel(to, 'live-group-' + to));
    if (b.dataset.session === to && typeof liveHistOpen === 'object') liveLayerPaint();
  }
  else if (act === 'view') {  // Show chat / Show terminal in the More menu: livechat.js switched it; the menu closes
    const menu = liveLayerModel().menu;
    if (menu) liveLayerDo({type:'menu', menu}, liveSel(b.dataset.session, 'live-pane-more'));
  }
  else if (act === 'fold') {  // ORCH-1600: fold or open a side; the question card moves with the Results column
    const side = b.dataset.side === 'left' ? 'left' : 'right', host = document.getElementById('live-dock');
    liveFoldSet(side, !liveFold()[side]);
    liveFoldApply(host);
    liveLayerFill();
  }
  else if (act === 'rename') liveRenStart(b.dataset.session);
  else if (act === 'pin') {
    const key = b.dataset.session, menu = liveLayerModel().menu;
    liveLayerPin(key);
    if (menu) liveLayerDo({type:'menu', menu});  // the More menu closes after its choice
    document.querySelector('#live-dock ' + liveSel(key, 'live-pin') + ', #live-dock ' + liveSel(key, 'live-pane-more'))?.focus({preventScroll:true});
  }
});
// Where the keyboard lands after full screen: Full screen, or More where a compact pane keeps it (ORCH-463).
const LIVE_BACK_FROM_FULL = ':is([data-key="live-full"], [data-key="live-pane-more"])';
// A control of one pane, for the keyboard place after a repaint.
function liveSel(key, what) {
  return `.live-pane[data-session="${String(key || '').replace(/["\\]/g, '')}"] [data-key="${what}"]`;
}
document.addEventListener('input', e => {
  if (e.target.closest?.('#live-dock [data-live-ren]')) liveRenText = e.target.value;
});
document.addEventListener('submit', e => {
  const form = e.target.closest?.('#live-dock [data-live-ren]');
  if (!form) return;
  e.preventDefault();
  const key = form.dataset.liveRen, text = form.querySelector('input')?.value || '';
  const sess = liveLayerSession(key), own = text.trim() && text.trim() !== clean(sess?.live?.title || '') ? text.trim() : '';
  const before = typeof sess?.live?.name === 'string' && sess.live.name.trim() ? sess.live.name.trim() : null;
  if (own === (before || '')) { liveRenEnd(key, false); return; }  // nothing changed: no toast
  const saved = window.LiveSessions?.rename(key, own);  // an empty name, or the title itself, goes back to the title
  liveRenEnd(key, true, before);
  Promise.resolve(saved).then(() => requestAnimationFrame(() => {  // the page is drawn again when orch answers
    const a = document.activeElement;
    if (!a || a === document.body || !a.isConnected) document.querySelector('#live-dock ' + liveSel(key, 'live-rename'))?.focus({preventScroll:true});
  }));
});
document.addEventListener('keydown', e => {
  if (!document.getElementById('live-dock')) return;
  if (e.key === 'Escape' && liveRen && e.target.closest?.('#live-dock [data-live-ren]')) {  // Esc leaves the name as it was
    e.preventDefault();
    liveRenEnd(liveRen, false);
    return;
  }
  const div = e.target.closest?.('#live-dock [data-live-div]');
  if (div && /^Arrow(Up|Down|Left|Right)$/.test(e.key)) {  // ORCH-2200: a divider moves 5 % per press
    const row = div.getAttribute('aria-orientation') === 'vertical', back = row ? e.key === 'ArrowLeft' : e.key === 'ArrowUp', fwd = row ? e.key === 'ArrowRight' : e.key === 'ArrowDown';
    if (!back && !fwd) return;
    e.preventDefault();
    const n = liveTreeAt(liveLayerModel().tree, div.dataset.path), i = Number(div.dataset.i);
    if (!n) return;
    liveLayerDo({type:'resize', path:div.dataset.path, i, share:n.z[i] / (n.z[i] + n.z[i + 1]) + (fwd ? 0.05 : -0.05)}, `[data-live-div][data-path="${div.dataset.path}"][data-i="${i}"]`);
    return;
  }
  const grip = e.target.closest?.('[data-live-grip]');
  if (grip && /^Arrow(Up|Down|Left|Right)$/.test(e.key)) {
    const dim = grip.dataset.liveGrip, panel = grip.closest('.live-panel'), now = dim === 'width' ? panel.offsetWidth : panel.offsetHeight;
    const grow = dim === 'width' ? e.key === 'ArrowLeft' : e.key === 'ArrowUp', shrink = dim === 'width' ? e.key === 'ArrowRight' : e.key === 'ArrowDown';
    if (!grow && !shrink) return;
    e.preventDefault();
    liveLayerDo({type:'size', dim, px:now + (grow ? 24 : -24), room:dim === 'width' ? window.innerWidth : window.innerHeight}, '[data-live-grip]');
    return;
  }
  if (e.key === 'Tab' && !e.defaultPrevented && !document.querySelector('dialog[open]') && liveLayerModel().mode === 'full') {
    liveLayerTabWrap(e);
    return;
  }
  if (e.key !== 'Escape' || e.defaultPrevented || document.querySelector('dialog[open]')) return;
  const inside = !!e.target.closest?.('#live-dock'), s = liveLayerModel();
  if (!inside && s.mode !== 'full' && !s.menu) return;
  const was = s.menu;
  const splitAt = /^split:(right|down):([A-Za-z0-9_.-]+)/.exec(was || '');
  liveLayerDo({type:'escape', inside}, was ? (splitAt ? (liveBesideFromMore(was) ? liveSel(splitAt[2], 'live-pane-more') : liveSel(splitAt[2], 'live-split-' + splitAt[1])) : `[data-menu="${was}"]`) : s.mode === 'full' ? LIVE_BACK_FROM_FULL : '[data-key="live-open"]');
});
// ORCH-1661: in full screen Tab and Shift+Tab go round inside the layer. The page behind is inert, but past the last
// button the browser handed the keyboard to the page's body (2 in 40 presses), out of the layer.
function liveLayerTabWrap(e) {
  const panel = document.querySelector('#live-dock .live-panel');
  if (!panel) return;
  const all = [...panel.querySelectorAll('a[href], button, input, select, textarea, [tabindex]')]
    .filter(el => !el.disabled && el.tabIndex >= 0 && !el.closest('[hidden], [inert]') && el.getClientRects().length);
  if (!all.length) return;
  const first = all[0], last = all[all.length - 1], at = document.activeElement;
  const out = !panel.contains(at);
  if (e.shiftKey && (out || at === first)) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && (out || at === last)) { e.preventDefault(); first.focus(); }
}
// Add beside opened from More (ORCH-1600, a crowded pane): the header has no Add beside button, so Esc goes back to More.
const liveBesideFromMore = menu => {
  const m = /^split:(right|down):([A-Za-z0-9_.-]+)/.exec(menu);
  if (!m) return false;
  const btn = document.querySelector(`#live-dock [data-key="live-split-${m[1]}"][data-menu="split:${m[1]}:${m[2]}"]`);
  return !btn || !btn.getClientRects().length;  // folded into More in a narrow pane (ORCH-2199)
};
// The message box sticks to the bottom of a pane: Tab onto a message or result behind it scrolls the pane until it is
// clear (ORCH-1360); something taller than the room above the box keeps its top in view.
document.addEventListener('focusin', e => {
  const body = e.target.closest?.('#live-dock .live-pb[data-live-body]'), msg = body?.querySelector(':scope > .live-msg');
  if (!msg || msg.contains(e.target)) return;
  const r = e.target.getBoundingClientRect(), over = r.bottom - msg.getBoundingClientRect().top + 8, room = r.top - body.getBoundingClientRect().top;
  if (over > 8 && room > 0) body.scrollTop += Math.min(over, room);
});
// ORCH-2200: drag a divider between two panes; the two share their room anew (kept when the drag ends). Double click: equal.
document.addEventListener('dblclick', e => {
  const div = e.target.closest?.('#live-dock [data-live-div]');
  if (div) liveLayerDo({type:'equal', path:div.dataset.path}, `[data-live-div][data-path="${div.dataset.path}"][data-i="${div.dataset.i}"]`);
});
document.addEventListener('pointerdown', e => {
  const div = e.target.closest?.('#live-dock [data-live-div]');
  if (!div || e.button !== 0) return;
  e.preventDefault();
  const row = div.getAttribute('aria-orientation') === 'vertical', a = div.previousElementSibling, b = div.nextElementSibling;
  if (!a || !b) return;
  const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect(), start = row ? ra.left : ra.top, both = row ? rb.right - ra.left : rb.bottom - ra.top;
  const fa = parseFloat(a.style.getPropertyValue('--f')) || 0.5, fb = parseFloat(b.style.getPropertyValue('--f')) || 0.5;
  let share = fa / (fa + fb);
  div.dataset.drag = '';
  div.setPointerCapture?.(e.pointerId);
  const move = ev => {
    const at = (row ? ev.clientX : ev.clientY) - start;
    share = Math.min(1 - LIVE_SHARE_MIN, Math.max(LIVE_SHARE_MIN, both > 0 ? at / both : 0.5));
    a.style.setProperty('--f', String((fa + fb) * share)); b.style.setProperty('--f', String((fa + fb) * (1 - share)));
  };
  let done = false;
  const up = () => {
    if (done) return;
    done = true;
    div.removeEventListener('pointermove', move);
    delete div.dataset.drag;
    liveLayerDo({type:'resize', path:div.dataset.path, i:Number(div.dataset.i), share}, `[data-live-div][data-path="${div.dataset.path}"][data-i="${div.dataset.i}"]`);
  };
  div.addEventListener('pointermove', move);
  for (const end of ['pointerup', 'pointercancel', 'lostpointercapture']) div.addEventListener(end, up, {once:true});
});
// Drag to resize: the top edge of the bottom panel, the left edge of the right one. Kept when the drag ends.
document.addEventListener('pointerdown', e => {
  const grip = e.target.closest?.('#live-dock [data-live-grip]');
  if (!grip || e.button !== 0) return;
  e.preventDefault();
  const dim = grip.dataset.liveGrip, panel = grip.closest('.live-panel'), host = document.getElementById('live-dock');
  const start = dim === 'width' ? e.clientX : e.clientY, from = dim === 'width' ? panel.offsetWidth : panel.offsetHeight;
  const room = () => dim === 'width' ? window.innerWidth : window.innerHeight;
  let px = from;
  grip.dataset.drag = '';
  grip.setPointerCapture?.(e.pointerId);
  const move = ev => {
    const at = dim === 'width' ? ev.clientX : ev.clientY;
    px = liveLayerStep(liveLayerModel(), {type:'size', dim, px:from + (start - at), room:room()})[dim];
    host.style.setProperty(dim === 'width' ? '--live-w' : '--live-h', (dim === 'width' ? Math.min(px, liveLayerRightMax(document.documentElement.clientWidth, liveLayerSide())) : px) + 'px');
    liveLayerPad();
  };
  let done = false;
  const up = () => {
    if (done) return;  // pointerup and lostpointercapture both come: keep the size once
    done = true;
    grip.removeEventListener('pointermove', move);
    delete grip.dataset.drag;
    liveLayerDo({type:'size', dim, px, room:room()}, '[data-live-grip]');
  };
  grip.addEventListener('pointermove', move);
  for (const end of ['pointerup', 'pointercancel', 'lostpointercapture']) grip.addEventListener(end, up, {once:true});
});
{
  let frame = 0, phone = null, crowd = null;  // crowd: wide enough for the whole header (ORCH-1600)
  window.addEventListener('resize', () => {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => {
      if (!document.getElementById('live-dock')) return;
      const now = liveLayerPhone(), wide = window.innerWidth >= LIVE_CROWDED;
      if (now !== phone || wide !== crowd) { phone = now; crowd = wide; liveLayerPainted = ''; liveLayerPaint(); } else liveLayerPaint();  // unchanged: only the sizes (the bottom cap too) and the padding; the keyboard place and the open menu stay
    });
  });
}
