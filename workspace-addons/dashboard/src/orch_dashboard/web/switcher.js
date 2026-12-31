'use strict';
// The workspace switcher: the workspace box at the top of the sidebar shows this workspace's badge; a click opens one
// menu with two parts (ORCH-1273, owner picked draft A on 21 Nov):
// - "On this computer": the workspaces orch knows on the computer this dashboard runs on (state.look.workspaces).
// - "Saved places": the person's own list of dashboards, relay and publish pages, kept in this browser (places.js).
//   This lifts the 8 Nov rule that a workspace in another network is never listed: the person adds it themselves.
// Signed in through the relay (ORCH-4249) the menu is ONE list of all the person's workspaces instead (merged in
// places.js from the relay's list, this computer and the Saved places); every other sign-in looks as described above.
// The menu shows one thing at a time: the list, or a step (Add place, the keep question for places that came in a
// link, Share my places) with a back arrow. Add place and a rename stay when the menu is closed and opened again, so
// typed text is not lost. Needs look.js (window.OrchLook.badge) and places.js (window.OrchPlaces); qr.js from the kit for the QR.
// No workspace or place string is put into markup: everything is built with createElement and textContent.
(() => {
  const box = document.querySelector('.workspace');
  if (!box) return;
  const P = window.OrchPlaces || null;
  let look = null, slot = null, menu = null, wired = false;
  // what the menu shows: the list, or one step; renaming and the "…" menu belong to the list
  const S = {step: null, form: null, renaming: null, renameText: null, rowMenu: null, arrived: [], find: '', hiddenOpen: false};
  let shownRows = [];  // the merged rows as drawn last (the row menu finds its row here)
  let rel = null, relAt = 0, relBusy = false, relChange = 0, lastState = null;  // the relay's list for this sign-in (/api/places)
  const n = (tag, attrs = {}, ...kids) => {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === 'className') node.className = v;
      else if (k.startsWith('on') && typeof v === 'function') node[k] = v;
      else if (k === 'value') node.value = v;
      else node.setAttribute(k, v === true ? '' : String(v));
    }
    node.append(...kids.flat().filter(x => x != null && x !== false));
    return node;
  };
  const ICONS = {
    chev: 'm7 15 5 5 5-5M7 9l5-5 5 5', back: 'm15 18-6-6 6-6', plus: 'M12 5v14M5 12h14',
    share: 'M4 12v7a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-7M16 6l-4-4-4 4M12 2v13',
    from: 'M7 8h11l-3-3M17 16H6l3 3', computer: 'M5 4h14a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zM8 20h8M12 16v4',
    saved: 'M6 3h12v18l-6-4-6 4z',
    relay: 'M7 7h10M7 7l3-3M7 7l3 3M17 17H7M17 17l-3-3M17 17l-3 3',
    publish: 'M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7',
  };
  const icon = (name, size = 14, cls) => {
    const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    for (const [k, v] of [['viewBox', '0 0 24 24'], ['width', size], ['height', size], ['fill', 'none'], ['stroke', 'currentColor'], ['stroke-width', '2'],
      ['stroke-linecap', 'round'], ['stroke-linejoin', 'round'], ['aria-hidden', 'true']]) s.setAttribute(k, String(v));
    if (cls) s.setAttribute('class', cls);
    const p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    p.setAttribute('d', ICONS[name]);
    s.append(p);
    return s;
  };
  const KIND = {workspace: 'Workspace', relay: 'Relay', publish: 'Publish'};
  const UI = () => window.UI || {};
  const toast = (text, undo) => (UI().toast ? UI().toast(text, undo) : null);
  const now = () => Date.now();
  const here = () => location.origin + location.pathname.replace(/\/+$/, '');

  // ---- the saved list in this browser
  const load = () => (P ? P.load(null, now()) : []);
  // save() is false when this browser refuses to keep anything (storage off, private window): say so, never "Saved".
  const save = list => !!(P && P.save(null, list, now()));
  const refused = () => toast('This browser does not keep saved places. Allow this site to store data and try again.');
  // This dashboard itself, as a place: passed on in a link so the next dashboard can come back here.
  function self() {
    if (!P || !look || P.isLocal(here())) return null;
    const pid = typeof look.place_id === 'string' && /^ws_[0-9a-f]{24}$/.test(look.place_id) ? look.place_id : null;
    if (!pid) return null;
    return P.check({id: pid.slice(3), url: here(), kind: 'workspace', name: (window.OrchLook && window.OrchLook.name()) || '', color: look.color,
      icon: look.icon, wsid: pid, changed: now()});
  }
  const withSelf = list => { const me = self(); return me && !P.live(list).some(p => p.wsid === me.wsid || p.url === me.url) ? list.concat(me) : list; };
  const isHere = p => p.url === here() || !!(look && p.wsid && p.wsid === look.place_id);

  function ago(t) {
    const d = Math.max(0, now() - t), hour = 3600000, day = 24 * hour;
    if (d < hour) return 'last opened just now';
    if (d < day) return 'last opened today';
    if (d < 2 * day) return 'last opened yesterday';
    if (d < 14 * day) return 'last opened ' + Math.floor(d / day) + ' days ago';
    if (d < 60 * day) return 'last opened ' + Math.floor(d / (7 * day)) + ' weeks ago';
    return 'last opened ' + Math.floor(d / (30 * day)) + ' months ago';
  }
  const placeLine = p => {
    const state = P.isLocal(p.url) ? 'Only in this browser' : p.opened ? ago(p.opened) : 'Sign in once';
    return p.kind === 'workspace' ? state : KIND[p.kind] + ' · ' + state;
  };
  function placeBadge(p, size = 32) {
    if (p.kind === 'relay' || p.kind === 'publish') {
      const b = n('span', {className: 'wsb s' + size, 'data-c': p.color || (p.kind === 'relay' ? 'red' : 'blue'), role: 'img', 'aria-label': KIND[p.kind]});
      b.append(icon(p.kind, size > 26 ? 16 : 14));
      return b;
    }
    return window.OrchLook.badge({icon: p.icon || null, color: p.color || null}, p.name, size);
  }


  // ---- the person's relay list (ORCH-4249): only a relay sign-in gets one; `relay: null` leaves the menu as it was
  const LOOKID = /^[a-z0-9-]{1,32}$/;
  function takeRel(j) {
    if (!j || typeof j !== 'object') return null;
    const list = Array.isArray(j.relay) ? j.relay.slice(0, 200).filter(r => r && typeof r.id === 'string' && typeof r.name === 'string').map(r => {
      const u = typeof r.dashboard_url === 'string' ? P.address(r.dashboard_url) : null;
      return {id: r.id.slice(0, 64), name: r.name.slice(0, 60), icon: typeof r.icon === 'string' && LOOKID.test(r.icon) ? r.icon : null, color: typeof r.color === 'string' && LOOKID.test(r.color) ? r.color : null,
        current: r.current === true, hidden: typeof r.hidden === 'boolean' ? r.hidden : null, online: r.online !== false, dashboard_url: u && u.ok && /^https:/.test(u.url) ? u.url : null};
    }) : null;
    const relayUrl = typeof j.relay_url === 'string' ? P.address(j.relay_url) : null;
    return {relay: list, computer: typeof j.computer === 'string' && j.computer ? j.computer.slice(0, 40) : 'this computer',
      relayName: typeof j.relay_name === 'string' ? j.relay_name.slice(0, 60) : null, relayUrl: relayUrl && relayUrl.ok && /^https:/.test(relayUrl.url) ? relayUrl.url : null};
  }
  async function loadRel(force) {
    if (!P || relBusy || (!force && rel && now() - relAt < 60000)) return;
    relBusy = true;
    const before = relChange;
    try {
      const res = await fetch('/api/places', {cache: 'no-store'});
      if (before !== relChange) relAt = 0;  // ask again at the next open
      else if (res.ok) {  // a Hide or Show ran meanwhile: this list may be from before it
        rel = takeRel(await res.json()); relAt = rel && Array.isArray(rel.relay) ? now() : 0; redraw(); }  // no list yet: ask again at the next open
    } catch (_) { /* no list: the menu stays as it is */ } finally { relBusy = false; }
  }
  const relayMode = () => !!(P && rel && Array.isArray(rel.relay) && rel.relay.length);
  const pageLocal = () => P.isLocal(location.origin);
  // This workspace's number is Home's own (home.js needsYouTotal), never a second count (ORCH-5469); a page without Home
  // (the mockup) shows the list's number
  function hereNeeds() {
    if (lastState && typeof needsYouTotal === 'function') return needsYouTotal();
    const w = ((look && look.workspaces) || []).find(x => x.here);
    return w && Number.isInteger(w.needs) ? w.needs : null;
  }
  const NOT_SECURE = 'This address is not encrypted (http). Others on the network could read it.';
  const LABEL = {relay: () => 'From your relay', computer: () => 'On ' + rel.computer, saved: () => 'Saved in this browser'};

  // One row of the merged list: badge, name, one line, the marks that say where it comes from, the tick on the current one.
  function mergedRow(r) {
    const L = window.OrchLook;
    const badge = r.saved && !r.relayRow && !r.local && r.saved.kind !== 'workspace' ? placeBadge(r.saved)
      : L.badge({icon: r.icon, color: r.color}, r.name, 32);
    const line = r.lineParts.map(x => (typeof x === 'string' ? x : ago(x.ago)));
    const prefix = r.saved && !r.relayRow && !r.local && r.saved.kind !== 'workspace' ? KIND[r.saved.kind] : null;
    if (prefix) line.unshift(prefix);
    const needs = Number.isInteger(r.needs) ? (r.needs > 0 ? n('span', {className: 'sw-needs'}, r.needs + (r.needs === 1 ? ' needs you' : ' need you')) : 'Nothing waiting') : null;
    const from = ['relay', 'computer', 'saved'].filter(k => r.sources[k]);
    // where it comes from in words: the phone has no hover, so there the words stand on the line instead of the marks
    const words = from.length ? n('span', {className: 'src-words', 'aria-hidden': 'true'}, (line.length || needs ? ' · ' : '') + from.map(k => LABEL[k]()).join(' · ')) : null;
    const mark = r.insecure ? n('span', {className: 'badge attn', title: NOT_SECURE}, 'not secure', n('span', {className: 'sr-only'}, '. ' + NOT_SECURE)) : null;
    const sub = line.length || needs || words || mark ? n('span', {className: 'meta'}, mark, mark && (line.length || needs) ? ' ' : null, line.join(' · '), line.length && needs ? ' · ' : null, needs, words) : null;
    const details = n('span', {className: 'grow sw-item-details'}, n('span', {className: 'sw-name'}, n('span', {className: 'ws-item-name'}, r.name)), sub);
    const marks = n('span', {className: 'src-marks'}, from.map(k => {
      const label = LABEL[k]();
      const m = n('span', {className: 'src', title: label, role: 'img', 'aria-label': label});
      m.append(icon(k === 'relay' ? 'from' : k, 16));
      return m;
    }));
    const tick = r.here ? n('span', {className: 'sw-tick', 'aria-hidden': 'true'}, '✓') : null;
    const attrs = {className: 'sw-item' + (r.here || r.href ? '' : ' off'), role: 'menuitem', 'data-testid': 'ws-item'};
    if (r.here) attrs['aria-current'] = 'true';
    else if (r.href) attrs.href = r.href;
    else { attrs['aria-disabled'] = 'true'; attrs.title = r.reason || ''; }
    if (r.href && !r.here) attrs.title = r.href;
    const item = n(r.href && !r.here ? 'a' : 'div', attrs, badge, details, marks, tick);
    if (!r.href || r.here) item.tabIndex = 0;
    if (r.here) item.onclick = () => { close(); box.focus(); };
    else if (r.href && r.saved) {
      item.onclick = e => {
        if (e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        const list = P.tidy(load().map(q => (q.id === r.saved.id && !q.removed ? Object.assign({}, q, {opened: now(), changed: now()}) : q)), now());
        save(list);
        location.href = r.href === r.saved.url ? P.openUrl(r.saved, withSelf(list), now()) : r.href;
      };
    }
    const kids = [item];
    if (r.hidden || r.shownAgain) {
      const show = n('button', {className: 'btn outline sm', type: 'button', 'aria-label': 'Show ' + r.name, 'data-testid': 'ws-show'}, 'Show');
      show.onclick = e => { e.stopPropagation(); setHidden(r, false); };
      kids.push(show);
    } else if (r.saved || (r.hide && !r.here)) {
      const more = n('button', {className: 'btn ghost icon sm sw-more', type: 'button', 'aria-label': 'More for ' + r.name, 'aria-haspopup': 'menu',
        'aria-expanded': String(S.rowMenu === r.key), 'data-more': r.key, 'data-saved': r.saved ? r.saved.id : null}, '⋯');  // the saved place's id: land() finds its row
      more.onclick = e => { e.stopPropagation(); S.rowMenu = S.rowMenu === r.key ? null : r.key; draw(); };
      kids.push(more);
    } else kids.push(n('span', {className: 'sw-more-gap', 'aria-hidden': 'true'}));  // the marks stay in one column
    if (r.saved && S.renaming === r.saved.id) return renameRow(r.saved);
    return n('div', {className: 'sw-row', 'data-place': r.saved ? r.saved.id : null, 'data-name': r.name.toLowerCase()}, kids);
  }

  // Hide and Show (ORCH-4525): the relay keeps it for the person, so every dashboard, the web app and the phone follow.
  // The list changes at once; when the relay does not take it, the row goes back and a line says so.
  function mark(r, hidden) {
    if (r.hide.local) return P.hideHere(null, r.hide.local, hidden);
    const row = rel && Array.isArray(rel.relay) ? rel.relay.find(x => x.id === r.hide.relay) : null;
    if (row) row.hidden = hidden;
    relChange++;
    return true;
  }
  async function setHidden(r, hidden) {
    S.rowMenu = null;
    if (!mark(r, hidden)) { refused(); return; }
    draw();
    if (menu) (menu.querySelector('[data-testid=ws-hidden]') || menu.querySelector('[role=menuitem]'))?.focus();
    const mine = r.hide.relay ? (hideLast[r.hide.relay] = (hideLast[r.hide.relay] || 0) + 1) : 0;
    const why = r.hide.relay ? await sendHidden(r.hide.relay, hidden) : null;
    if (r.hide.relay && hideLast[r.hide.relay] !== mine) return;  // Hide or Show was pressed again: that one decides
    if (why) {
      mark(r, !hidden);
      draw();
      toast(why);
      return;
    }
    if (hidden) {
      const box2 = toast('Hidden: ' + r.name, () => setHidden(r, false));
      if (box2) box2.querySelector('.btn.ghost')?.remove();  // Undo only; the toast hides by itself
    }
  }
  const hideLast = {};  // relay id -> the newest press
  let hideSent = Promise.resolve();  // one after the other, so the relay ends with the last press
  function sendHidden(id, hidden) {
    const next = hideSent.then(() => postHidden(id, hidden));
    hideSent = next;
    return next;
  }
  async function postHidden(id, hidden) {
    try {
      const res = await fetch('/api/places/hidden', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id, hidden})});
      return res.ok ? null : ((await res.text()).slice(0, 200) || 'The change was not saved. Try again.');
    } catch (_) { return 'The change was not saved. Try again.'; }
  }

  // The menu for a relay sign-in: one list, the find field from 7 rows on (the + beside it adds a place).
  function mergedList(banner, openAdd) {
    const rows = P.merge(rel.relay, look.workspaces || [], P.live(load()), {computer: rel.computer, pageLocal: pageLocal(), hereUrl: here(), hereWsid: look.place_id, hereNeeds: hereNeeds(), hiddenHere: P.hiddenHere(null)});
    shownRows = rows;
    const list = n('div', {className: 'sw-list', role: 'group', 'aria-label': 'Your workspaces'}, rows.filter(r => !r.hidden).map(mergedRow));
    const away = rows.filter(r => r.hidden), waits = away.reduce((a, r) => a + (r.needs > 0 ? r.needs : 0), 0);
    const awayList = n('div', {className: 'sw-list', role: 'group', 'aria-label': 'Hidden', id: 'sw-hidden'}, away.map(mergedRow));
    const awayHead = !away.length ? null : n('button', {className: 'btn ghost sm sw-hidden-h', type: 'button', 'aria-expanded': String(S.hiddenOpen), 'aria-controls': 'sw-hidden', 'data-testid': 'ws-hidden'},
      n('span', {className: 'chev', 'aria-hidden': 'true'}), 'Hidden (' + away.length + ')', waits ? n('span', {className: 'sw-needs'}, ' · ' + waits + (waits === 1 ? ' needs you' : ' need you')) : null);
    const fold = open => {
      awayList.hidden = !open;
      if (awayHead) awayHead.setAttribute('aria-expanded', String(open));
    };
    fold(S.hiddenOpen);
    if (awayHead) awayHead.onclick = () => { S.hiddenOpen = awayHead.getAttribute('aria-expanded') !== 'true'; fold(S.hiddenOpen); };
    const none = n('p', {className: 'meta sw-hint', hidden: true, role: 'status'}, 'Nothing found.');
    const plus = n('button', {className: 'btn ghost icon', type: 'button', 'aria-label': 'Add place', title: 'Add place', onclick: openAdd, 'data-testid': 'ws-add'}, icon('plus', 16));
    const addText = n('button', {className: 'btn ghost sm', type: 'button', onclick: openAdd, 'data-testid': 'ws-add'}, icon('plus'), 'Add place');
    const kids = [banner];
    if (rows.length >= 7) {
      const find = n('input', {className: 'input', type: 'search', placeholder: 'Find a workspace', 'aria-label': 'Find a workspace', value: S.find, autocomplete: 'off', 'data-find': true});
      const apply = () => {
        const q = find.value.trim().toLowerCase();
        S.find = find.value;
        let shown = 0;
        const match = (part, count) => part.querySelectorAll('.sw-row').forEach(row => { const ok = !q || (row.getAttribute('data-name') || '').includes(q); row.hidden = !ok; if (ok) count(); });
        let inAway = 0;
        match(list, () => { shown++; });
        match(awayList, () => { shown++; inAway++; });
        fold(q ? inAway > 0 : S.hiddenOpen);  // a search looks into the hidden ones too
        if (awayHead) awayHead.hidden = !!q && !inAway;
        none.hidden = shown > 0;
      };
      find.oninput = apply;
      kids.push(n('div', {className: 'sw-find'}, find, plus));
      setTimeout(apply, 0);
    }
    kids.push(list, awayHead, away.length ? awayList : null, none);
    const foot = [];
    if (rows.length < 7) foot.push(addText);
    if (rel.relayUrl) foot.push(n('a', {className: 'btn ghost sm', href: rel.relayUrl + '/login', 'data-testid': 'ws-all'}, 'All my workspaces'));
    if (P.live(load()).some(p => !P.isLocal(p.url))) {
      const share = n('button', {className: 'btn ghost sm', type: 'button', 'data-testid': 'ws-share'}, icon('share'), 'Share my places');
      share.onclick = () => { S.step = 'share'; S.rowMenu = null; draw(); };
      foot.push(share);
    }
    if (foot.length) kids.push(n('hr', {className: 'sw-rule'}), n('div', {className: 'sw-foot'}, foot));
    return kids;
  }

  function wire() {
    if (wired) return;
    wired = true;
    const name = document.getElementById('workspace-name'), meta = box.querySelector('.meta');
    slot = n('span', {className: 'ws-badge-slot'});
    const text = n('span', {className: 'ws-text'});
    text.append(...[name, meta].filter(Boolean));
    box.classList.add('ws-switch');
    box.setAttribute('role', 'button');
    box.setAttribute('tabindex', '0');
    box.setAttribute('aria-haspopup', 'menu');
    box.setAttribute('aria-expanded', 'false');
    box.setAttribute('data-testid', 'ws-switch');
    box.replaceChildren(slot, text, icon('chev', 14, 'ws-chev'));
    box.addEventListener('click', toggle);
    box.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(); } else if (e.key === 'Escape') close(); });
  }

  function dropRowMenu() { document.querySelectorAll('.sw-row-menu').forEach(x => x.remove()); }
  function close() {
    dropRowMenu();
    S.rowMenu = null;
    S.find = '';
    if (S.step !== 'add') S.step = null;  // only typed text (Add place, a rename) waits for the next open
    if (menu) { menu.remove(); menu = null; }
    box.setAttribute('aria-expanded', 'false');
  }

  // One workspace on this computer (as before: the name on the full row width, one grey line under it).
  function item(w) {
    const L = window.OrchLook;
    // The row follows the gallery (.sw-item): the name gets the whole row width and wraps to a second line when long
    // (manager review 17 Nov: a cut name cannot tell two workspaces apart). Under it one grey line holds the state
    // ("Current", "Not running" or the type) and who waits ("1 needs you"); the right side only has the tick on the current one.
    // E2E r12 #20: the workspace's name as the header says it ("ORCH Development"); its folder lower down, in the grey line
    const label = w.here && typeof L.name === 'function' && L.name() ? L.name() : w.name;
    const folder = typeof w.folder === 'string' && w.folder && w.folder !== label ? w.folder : null;
    const state = w.here ? 'Current' : !w.url ? 'Not running' : typeof w.type === 'string' && w.type.trim() ? w.type : null;
    const waits = w.here ? hereNeeds() : w.needs;
    const needs = Number.isInteger(waits) && waits > 0
      ? n('span', {className: 'sw-needs'}, waits + (waits === 1 ? ' needs you' : ' need you')) : null;
    const sub = state || needs || folder ? n('span', {className: 'meta'}, [folder, state].filter(Boolean).join(' · '), (folder || state) && needs ? ' · ' : null, needs) : null;
    const details = n('span', {className: 'grow sw-item-details'}, n('span', {className: 'ws-item-name'}, label), sub);
    const status = w.here ? n('span', {className: 'sw-item-status'}, n('span', {className: 'sw-tick', 'aria-hidden': 'true'}, '✓')) : null;
    // Running workspaces on this computer are links (switching = opening their dashboard); the current one and stopped ones are not.
    const attrs = {className: 'sw-item' + (w.here || w.url ? '' : ' off'), role: 'menuitem', 'data-testid': 'ws-item'};
    if (w.here) Object.assign(attrs, {'aria-current': 'true'});
    else if (w.url) attrs.href = w.url;
    else attrs['aria-disabled'] = 'true';
    const row = n(w.url && !w.here ? 'a' : 'div', attrs, L.badge(w, label, 32), details, status);
    if (!w.url || w.here) row.tabIndex = 0;
    row.onclick = () => { if (w.here) { close(); box.focus(); } };
    return row;
  }

  // One saved place: the place (a link: one click opens it; a dashboard gets the kept list after #) and "…".
  function placeRow(p) {
    if (S.renaming === p.id) return renameRow(p);
    const mark = P.isSecure(p.url) ? null : n('span', {className: 'badge attn', title: NOT_SECURE}, 'not secure', n('span', {className: 'sr-only'}, '. ' + NOT_SECURE));
    const details = n('span', {className: 'grow sw-item-details'},
      n('span', {className: 'sw-name'}, n('span', {className: 'ws-item-name'}, p.name), mark), n('span', {className: 'meta'}, placeLine(p)));
    const link = n('a', {className: 'sw-item', role: 'menuitem', href: p.url, title: p.url, 'data-testid': 'ws-place'}, placeBadge(p), details);
    link.onclick = e => {
      if (e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;  // a new tab keeps the plain address
      e.preventDefault();
      const list = P.tidy(load().map(q => (q.id === p.id && !q.removed ? Object.assign({}, q, {opened: now(), changed: now()}) : q)), now());
      save(list);
      location.href = P.openUrl(p, withSelf(list), now());
    };
    const more = n('button', {className: 'btn ghost icon sm sw-more', type: 'button', 'aria-label': 'More for ' + p.name, 'aria-haspopup': 'menu',
      'aria-expanded': String(S.rowMenu === p.id), 'data-more': p.id}, '⋯');
    more.onclick = e => { e.stopPropagation(); S.rowMenu = S.rowMenu === p.id ? null : p.id; draw(); };
    return n('div', {className: 'sw-row', 'data-place': p.id}, link, more);
  }

  // The "…" menu: never over another row. Desktop: beside the menu, level with its row. Phone: one line over its own row.
  function placeRowMenu() {
    dropRowMenu();
    const r = relayMode() ? shownRows.find(x => x.key === S.rowMenu) : null;
    const p = r ? r.saved && load().find(x => x.id === r.saved.id && !x.removed) : load().find(x => x.id === S.rowMenu && !x.removed);
    const btn = (p || r) && menu && [...menu.querySelectorAll('[data-more]')].find(b => b.getAttribute('data-more') === S.rowMenu);
    if (!btn) return;
    const phone = matchMedia('(max-width:720px)').matches;
    const act = (word, run) => n('button', {className: 'menu-item', type: 'button', role: 'menuitem', onclick: run}, word);
    const acts = [
      r && r.hide && !r.here ? act('Hide', () => setHidden(r, true)) : null,
      p ? act('Rename', () => { S.rowMenu = null; S.renaming = p.id; S.renameText = null; draw(); }) : null,
      p ? act('Remove', () => removePlace(p)) : null,
    ].filter(Boolean);
    const pop = n('div', {className: 'menu-pop sw-row-menu' + (phone ? ' line' : ''), role: 'menu', 'aria-label': 'More for ' + (r || p).name}, acts);
    pop.onkeydown = e => { if (e.key === 'Escape') { e.stopPropagation(); S.rowMenu = null; draw(); land(btn.getAttribute('data-more')); } };
    document.body.append(pop);
    const line = btn.closest('.sw-row').getBoundingClientRect(), side = menu.getBoundingClientRect();
    const pw = pop.offsetWidth, ph = pop.offsetHeight;
    pop.style.left = (phone ? Math.max(8, btn.getBoundingClientRect().left - pw - 4) : Math.min(side.right + 4, innerWidth - pw - 8)) + 'px';
    pop.style.top = Math.max(8, Math.min(line.top + (line.height - ph) / 2, innerHeight - ph - 8)) + 'px';
    acts[0]?.focus({preventScroll: true});
  }

  // draw() replaces every row: the keyboard goes on at the "…" of this place, or at the first row when it is gone
  function land(id) {
    if (!menu) return;
    ([...menu.querySelectorAll('[data-more]')].find(b => [b.getAttribute('data-more'), b.getAttribute('data-saved')].includes(id)) || menu.querySelector('[role=menuitem]'))?.focus({preventScroll: true});
  }

  function removePlace(p) {
    if (!save(P.remove(load(), p.id, now()))) { refused(); return; }
    S.rowMenu = null;
    draw(); land();
    const box2 = toast('Removed ' + p.name, () => { save(P.restore(load(), p, now())); draw(); });
    if (box2) box2.querySelector('.btn.ghost')?.remove();  // Undo only; the toast hides by itself
  }

  function renameRow(p) {
    const input = n('input', {className: 'input', value: S.renameText ?? p.name, maxlength: P.NAME_MAX, 'aria-label': 'Name of ' + p.name});
    input.oninput = () => { S.renameText = input.value; };
    const cancel = n('button', {className: 'btn ghost sm', type: 'button'}, 'Cancel');
    cancel.onclick = () => { S.renaming = null; S.renameText = null; draw(); land(p.id); };
    const form = n('form', {className: 'sw-row sw-rename'}, placeBadge(p), input, n('button', {className: 'btn primary sm', type: 'submit'}, 'Save'), cancel);
    form.onsubmit = e => {
      e.preventDefault();
      if (input.value.trim() && !save(P.rename(load(), p.id, input.value, now()))) { refused(); return; }
      S.renaming = null; S.renameText = null; draw(); land(p.id);
    };
    setTimeout(() => input.focus(), 0);
    return form;
  }

  // Add place: address, kind, optional name. A bad address is refused in plain words (places.js).
  function hintFor(text) {
    const a = text.trim() ? P.address(text) : null;
    if (!a || !a.ok) return '';
    if (P.isLocal(a.url)) return 'Works only on this computer. It stays in this browser.';
    if (!P.isSecure(a.url)) return 'This address is not secure (http).';
    return '';
  }
  function addForm() {
    const f = S.form;
    const hint = n('p', {className: 'meta sw-hint', id: 'sw-add-hint'}, hintFor(f.address));
    const error = n('p', {className: 'sw-error', id: 'sw-add-error', role: 'alert'}, f.error || '');
    const address = n('input', {className: 'input', id: 'sw-add-address', value: f.address, placeholder: 'https://', autocomplete: 'off', inputmode: 'url',
      autocapitalize: 'off', spellcheck: 'false', 'aria-describedby': 'sw-add-error sw-add-hint', 'aria-invalid': f.error ? 'true' : null});
    address.oninput = () => { f.address = address.value; f.error = ''; error.textContent = ''; address.removeAttribute('aria-invalid'); hint.textContent = hintFor(f.address); };
    const name = n('input', {className: 'input', id: 'sw-add-name', value: f.name, maxlength: P.NAME_MAX, autocomplete: 'off'});
    name.oninput = () => { f.name = name.value; };
    const kinds = n('div', {className: 'segmented', role: 'radiogroup', 'aria-label': 'Kind'}, P.KINDS.map(k => {
      const radio = n('input', {className: 'sr-only', type: 'radio', name: 'sw-add-kind', value: k, checked: f.kind === k});
      radio.onchange = () => { f.kind = k; };
      return n('label', {}, radio, KIND[k]);
    }));
    const cancel = n('button', {className: 'btn ghost', type: 'button'}, 'Cancel');
    cancel.onclick = () => { S.form = null; S.step = null; draw(); };
    const form = n('form', {className: 'sw-form', 'aria-label': 'Add place', novalidate: true},
      n('label', {className: 'field', for: 'sw-add-address'}, 'Address', address), error, hint,
      n('div', {className: 'field'}, n('span', {}, 'Kind'), kinds),
      n('label', {className: 'field', for: 'sw-add-name'}, 'Name (optional)', name),
      n('div', {className: 'row sw-form-actions'}, n('button', {className: 'btn primary', type: 'submit'}, 'Save'), cancel));
    form.onsubmit = e => {
      e.preventDefault();
      const r = P.add(load(), {url: f.address, kind: f.kind, name: f.name}, now());
      if (!r.ok) { f.error = r.why; draw(); return; }
      if (!save(r.list)) { refused(); return; }
      S.form = null; S.step = null;
      draw(); land(r.place.id);
      toast('Saved ' + r.place.name);
    };
    setTimeout(() => address.focus(), 0);
    return form;
  }

  // "New places from a link: keep?": nothing is saved without a tap; every address is shown in full.
  function keepPending() {
    if (!S.arrived.length) { P.clearIncoming(); return; }
    try { sessionStorage.setItem(P.INCOMING, P.pack(S.arrived, now())); } catch (_) { /* only this view */ }
  }
  function keepStep() {
    // false when nothing could be kept (storage off, or 50 places already): the places stay in the question
    const keep = list => {
      const before = P.live(load()).length, next = P.keep(load(), list, now()), added = P.live(next).length - before;
      if (added < list.length) { toast('You can keep up to ' + P.MAX + ' places. Remove one first.'); if (!added) return false; }
      if (!save(next)) { refused(); return false; }
      const kept = list.slice(0, added);
      S.arrived = S.arrived.filter(p => !kept.includes(p)); keepPending();
      return true;
    };
    const rows = S.arrived.map(p => {
      const yes = n('button', {className: 'btn outline sm', type: 'button', 'aria-label': 'Keep ' + p.name}, 'Keep');
      yes.onclick = () => { if (keep([p])) { draw(); toast('Kept ' + p.name); } };
      const no = n('button', {className: 'btn ghost sm', type: 'button', 'aria-label': 'Not now for ' + p.name}, 'Not now');
      no.onclick = () => { S.arrived = S.arrived.filter(q => q !== p); keepPending(); draw(); };
      return n('div', {className: 'sw-keep-row'}, placeBadge(p),
        n('span', {className: 'sw-keep-text'}, n('span', {className: 'ws-item-name'}, p.name), n('span', {className: 'meta sw-address'}, p.url)),
        n('span', {className: 'row sw-keep-actions'}, yes, no));
    });
    let all = null;
    if (S.arrived.length > 1) {
      const yes = n('button', {className: 'btn primary sm', type: 'button'}, 'Keep all');
      yes.onclick = () => { const count = S.arrived.length; if (keep([...S.arrived])) { draw(); if (!S.arrived.length) toast('Kept ' + count + ' places'); } };
      const no = n('button', {className: 'btn ghost sm', type: 'button'}, 'Not now');
      no.onclick = () => { S.arrived = []; keepPending(); draw(); };
      all = n('div', {className: 'row sw-keep-all'}, yes, no);
    }
    return n('section', {className: 'sw-keep', 'aria-label': 'New places from a link'}, rows, all, n('p', {className: 'meta'}, 'Only places you keep are saved here.'));
  }

  // Share my places: a link (and its QR code) that opens this dashboard with the kept places; local ones stay here.
  function shareStep() {
    const list = load(), url = P.shareUrl(here(), withSelf(list), now());
    if (!url) return n('div', {className: 'sw-share'}, n('p', {className: 'muted'}, P.isSecure(here())
      ? 'There is nothing to share yet: places that only work on this computer stay here.'
      : 'Share my places works from a secure address (https). Open this dashboard with https and try again.'));
    const locals = P.live(list).filter(p => P.isLocal(p.url)).map(p => p.name);
    const field = n('input', {className: 'input', readonly: true, value: url, 'aria-label': 'Link to your places'});
    field.onfocus = () => field.select();
    const copy = n('button', {className: 'btn primary', type: 'button'}, 'Copy');
    copy.onclick = () => { if (UI().copy) UI().copy(url); };
    const picture = window.OrchQR ? window.OrchQR.svg(url, {label: 'QR code with the link to your places'}) : null;
    return n('div', {className: 'sw-share'},
      n('p', {className: 'muted'}, 'Open this link on a new phone or in another browser. It asks there which places to keep.'),
      n('div', {className: 'sw-share-link'}, field, copy),
      picture || n('p', {className: 'meta'}, 'Too many places for a QR code. Copy the link instead.'),
      n('p', {className: 'meta'}, 'Anyone with this link sees these addresses.'),
      n('p', {className: 'meta'}, 'Addresses that only work on this computer are not included' + (locals.length ? ' (' + locals.join(', ') + ').' : '.')));
  }

  // Every step (Save, Cancel, Keep, Not now) draws the menu again: the keyboard stays in it, never on nothing (ORCH-6733).
  // The callers that know a better place (land, a field) go on from here.
  function draw() {
    const had = !!menu && menu.contains(document.activeElement);
    drawMenu();
    if (had && menu && document.activeElement === document.body) (menu.querySelector('[role=menuitem]') || menu.querySelector('button'))?.focus({preventScroll: true});
  }
  function drawMenu() {
    if (!menu) return;
    dropRowMenu();
    const back = title => {
      const b = n('button', {className: 'btn ghost icon sm', type: 'button', 'aria-label': 'Back to all places'}, icon('back', 16));
      b.onclick = () => { S.step = null; S.form = null; draw(); if (menu) menu.querySelector('[role=menuitem]')?.focus(); };
      return n('div', {className: 'sw-head'}, b, n('strong', {}, title));
    };
    if (S.step === 'keep' && !S.arrived.length) S.step = null;
    let kids;
    if (P && S.step === 'add') kids = [back('Add place'), addForm()];
    else if (P && S.step === 'share') kids = [back('Share my places'), shareStep()];
    else if (P && S.step === 'keep') kids = [back('New places from a link: keep?'), keepStep()];
    else {
      const local = (look.workspaces || []).filter(w => w.here || !w.url || /^http:\/\/(127\.0\.0\.1|localhost)[:/]/.test(w.url))
        .sort((a, b) => (Number(!!b.here) - Number(!!a.here)) || a.name.localeCompare(b.name));
      const saved = P ? P.live(load()).filter(p => !isHere(p)) : [];
      let banner = null;
      if (S.arrived.length) {
        const review = n('button', {className: 'btn outline sm', type: 'button'}, 'Review');
        review.onclick = () => { S.step = 'keep'; S.rowMenu = null; draw(); };
        banner = n('div', {className: 'banner attn sw-arrived', role: 'status'},
          n('span', {className: 'grow'}, S.arrived.length === 1 ? '1 new place from a link' : S.arrived.length + ' new places from a link'), review);
      }
      const openAdd = () => { S.form = S.form || {address: '', kind: 'workspace', name: '', error: ''}; S.step = 'add'; S.rowMenu = null; draw(); };
      if (relayMode()) { menu.setAttribute('aria-label', 'Your workspaces'); menu.replaceChildren(...mergedList(banner, openAdd).flat().filter(Boolean)); menu.style.top = box.offsetTop + box.offsetHeight + 4 + 'px'; if (S.rowMenu) placeRowMenu(); return; }
      menu.setAttribute('aria-label', 'Workspaces and saved places');
      kids = [banner, n('p', {className: 'eyebrow'}, 'On this computer'), local.map(item),
        local.length === 0 ? n('p', {className: 'meta sw-hint'}, 'No local workspaces available.') : null];
      if (P) {
        kids.push(n('p', {className: 'eyebrow'}, 'Saved places'));
        if (saved.length) {
          const add = n('button', {className: 'btn ghost sm', type: 'button', onclick: openAdd, 'data-testid': 'ws-add'}, icon('plus'), 'Add place');
          const share = n('button', {className: 'btn ghost sm', type: 'button', 'data-testid': 'ws-share'}, icon('share'), 'Share my places');
          share.onclick = () => { S.step = 'share'; S.rowMenu = null; draw(); };
          kids.push(saved.map(placeRow), n('hr', {className: 'sw-rule'}), n('div', {className: 'sw-foot'}, add, saved.some(p => !P.isLocal(p.url)) ? share : null));
        } else {
          kids.push(n('div', {className: 'sw-empty'}, n('p', {className: 'meta'}, 'Nothing saved yet. Add a place to switch to it from here.'),
            n('button', {className: 'btn outline sm', type: 'button', onclick: openAdd, 'data-testid': 'ws-add'}, icon('plus'), 'Add place')));
        }
      }
    }
    menu.replaceChildren(...kids.flat().filter(Boolean));
    menu.style.top = box.offsetTop + box.offsetHeight + 4 + 'px';
    if (S.rowMenu) placeRowMenu();
  }

  // The list arrived while the menu is open: draw() replaces every row, so the keyboard focus goes back to the same entry
  // (or the first one), never to the page (ORCH-5118). A step or a rename does not show the list: the way back draws it.
  function redraw() {
    if (!menu || S.step || S.renaming) return;
    const was = menu.contains(document.activeElement) ? document.activeElement : null;
    const same = x => x.getAttribute('aria-current') || x.getAttribute('href') || x.getAttribute('aria-label') || x.textContent;
    const key = was && same(was), caret = was && was.matches('input') ? [was.selectionStart, was.selectionEnd] : null;
    draw();
    if (!was || S.rowMenu) return;  // an open "…" menu takes the focus itself
    const to = [...menu.querySelectorAll('[role=menuitem], button, a, input')].find(x => same(x) === key) || menu.querySelector('[role=menuitem]');
    to?.focus({preventScroll: true});
    if (caret && to?.matches('input')) to.setSelectionRange(...caret);
  }

  function toggle() {
    if (!look) return;
    if (menu) { close(); return; }
    menu = n('div', {className: 'sw-menu sw-places', role: 'menu', 'aria-label': 'Workspaces and saved places', 'data-testid': 'ws-menu'});
    menu.addEventListener('focusout', e => {
      const to = e.relatedTarget;
      if (to && menu && !menu.contains(to) && !box.contains(to) && !(to.closest && to.closest('.sw-row-menu, .ui-toasts'))) close();
    });
    box.insertAdjacentElement('afterend', menu);
    box.setAttribute('aria-expanded', 'true');
    loadRel(false);
    draw();
    if (!S.step && !S.renaming) menu.querySelector('[role=menuitem]')?.focus();
    menu.onkeydown = e => {
      if (e.target.matches('input')) return;
      // arrows move over every row and button (Review, "…", Add place, Share my places); Tab leaving the menu closes it
      const rows = [...menu.querySelectorAll('[role=menuitem], button')];
      const index = rows.indexOf(document.activeElement);
      const next = {ArrowDown: (index + 1) % rows.length, ArrowUp: (index - 1 + rows.length) % rows.length, Home: 0, End: rows.length - 1};
      if (e.key in next && rows.length) { e.preventDefault(); rows[next[e.key]]?.focus(); }
    };
  }

  document.addEventListener('click', e => {
    const t = e.target, pop = document.querySelector('.sw-row-menu');
    if (t && t.isConnected === false) return;  // a button in the menu that the click itself redrew (a step opened) is not outside
    const inside = sel => !!(t && t.closest && t.closest(sel));
    if (pop && !pop.contains(t) && !inside('.sw-more')) { S.rowMenu = null; pop.remove(); }
    if (menu && !menu.contains(t) && !box.contains(t) && !(pop && pop.contains(t)) && !inside('.ui-toasts')) close();
  });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && menu) { close(); box.focus(); } });

  // After sign-in (the first state): this page describes itself to its own saved row, and what came in a link
  // becomes the keep question (removals and name changes of kept places apply at once).
  function arrive() {
    if (!P || !look) return;
    const got = P.arrive(load(), P.incoming(null, now()), now());
    save(P.describe(got.list, here(), {wsid: look.place_id, name: window.OrchLook && window.OrchLook.name(), color: look.color, icon: look.icon}, now()));
    const me = self();
    S.arrived = got.fresh.filter(p => !isHere(p) && !(me && p.wsid === me.wsid));
    keepPending();
    if (menu) draw();
  }

  function paint() {
    if (!look || !window.OrchLook) { if (menu) close(); return; }
    wire();
    slot.replaceChildren(window.OrchLook.badge(look, window.OrchLook.name(), 32));
    if (menu && !(look.workspaces || []).some(w => w.here)) close();
  }

  let first = true;
  window.addEventListener('orch:state', e => {
    // a state without a look (orch look timed out on a busy computer) keeps the last one: the open menu and what was
    // typed in Add place stay
    look = e.detail && e.detail.look ? e.detail.look : look;
    lastState = e.detail || lastState;
    paint();
    if (look && first) { first = false; arrive(); loadRel(true); }
  });
  window.addEventListener('orch:look-saved', paint);
  window.addEventListener('orch:places-arrived', () => { if (!first) arrive(); });
})();
