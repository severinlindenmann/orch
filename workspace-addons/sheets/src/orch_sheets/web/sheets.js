/* Sheets page (ORCH-3172, owner approved draft ORCH-3163): the Sheets tab and one sheet you can type into.
   Text goes in with textContent only; the looks are the master kit's (.sheet-*, .change-*, .file-badge). */
(() => {
  'use strict';
  const P = document.documentElement.dataset.prefix || '';
  const main = document.getElementById('content');
  const HOUR = 3600;
  const POLL_MS = 10000;

  const frameUrl = u => (window.OrchFrame && window.OrchFrame.url ? window.OrchFrame.url(u) : u);
  // a place of this add-on opens through a link click, so the dashboard's frame script gives the new page its pass
  // where a sheet and the tab live: the add-on's own addresses; the mockup page names its files instead
  const D0 = document.documentElement.dataset;
  const sheetHref = id => (D0.sheetHref || P + '/sheet/{id}').replace('{id}', encodeURIComponent(id));
  const tabHref = () => D0.tabHref || P + '/';
  const go = href => { const a = el('a'); a.href = href; a.hidden = true; document.body.append(a); a.click(); a.remove(); };
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = String(text); return n; };
  const icon = (name) => { const s = el('span'); s.innerHTML = window.icon ? window.icon(name, 16) : ''; return s.firstChild || s; };

  async function api(path, body) {
    const opts = body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {};
    const r = await fetch(P + path, opts);
    const type = r.headers.get('Content-Type') || '';
    const data = type.includes('json') ? await r.json() : { error: await r.text() };
    if (!r.ok) { const e = new Error(data.error || 'That did not work. Try again in a moment.'); e.status = r.status; e.data = data; throw e; }
    return data;
  }

  // ---------- words ----------
  // one date and time format for every page (kit date.js): "today 10:42", "yesterday 09:10", "Mon 08:00"
  const when = ts => UI.stamp(new Date(ts * 1000));
  const initial = who => who.kind === 'helper' ? 'H' : (who.name || '?').trim().charAt(0).toUpperCase();
  function changeLine(c, short) {
    // a cell change says what changed; other changes (from the commands) bring their own words in `text`
    const who = c.who || { kind: 'you', name: 'You' };
    const p = el('div');
    const b = el('b', '', who.name);
    if (c.text) { p.append(b, ' ' + c.text); return p; }
    if (short) {
      p.append(b, ' ' + (c.ref || '') + ': ' + (c.old ? c.old + ' → ' : '') + (c.new === '' ? '(empty)' : c.new));
    } else {
      p.append(b, (who.kind === 'link' ? ' (shared link)' : '') + (c.new === '' ? ' cleared ' + c.ref : ' changed ' + c.ref + ' to ' + c.new));
    }
    return p;
  }
  function changeList(items, opts) {
    const ul = el('ul', 'change-list');
    items.forEach(c => {
      const li = el('li');
      li.append(el('span', 'change-who' + (c.who && c.who.kind === 'helper' ? ' helper' : ''), initial(c.who || {})));
      const body = changeLine(c, opts.short);
      const meta = [];
      if (!opts.short && c.title) meta.push(c.title);
      if (c.who && c.who.kind === 'link') meta.push('shared link'); else if (c.ticket) meta.push(c.ticket);
      meta.push(when(c.at));
      body.append(el('p', 'meta', meta.join(' · ')));
      li.append(body);
      ul.append(li);
    });
    return ul;
  }

  function show(nodes) {
    main.replaceChildren(...nodes);
  }
  function failed(err, retry) {
    show([UI.pageTop({ title: 'Sheets', tag: 'Preview' }),
      UI.pageNotice({ tone: 'error', what: 'Can’t show Sheets right now.', still: err && err.status === 404 ? 'This sheet is not here any more.' : 'Nothing was changed.', action: { label: 'Try again', onClick: retry } })]);
  }

  // ---------- the Sheets tab ----------
  async function newSheet(btn) {
    if (btn) btn.disabled = true;
    try {
      const r = await api('/api/act', { op: 'new', args: {} });
      go(sheetHref(r.result.id));
    } catch (e) {
      if (btn) btn.disabled = false;
      UI.toast(e.message, null, 'error');
    }
  }
  function newButton(primary) {
    const b = el('button', 'btn ' + (primary ? 'primary' : 'outline') + ' sm');
    b.type = 'button';
    b.append(icon('plus'), el('span', '', 'New sheet'));
    b.onclick = () => newSheet(b);
    return b;
  }

  async function tabPage() {
    let o;
    try { o = await api('/api/overview'); } catch (e) { return failed(e, tabPage); }
    document.title = 'Sheets · orch';
    const top = UI.pageTop({ title: 'Sheets', tag: 'Preview', text: 'Excel files you and the helpers work on. Shared ones have a private link.', actions: o.count ? [newButton(false)] : [] });
    // files a person put in the sheets folder that the page does not show: say so instead of leaving them out (ORCH-3872)
    const left = o.skipped || [];
    const notice = left.length ? [skippedNotice(left)] : [];
    if (!o.count) {
      return show([top, ...notice, UI.pageEmpty({ title: 'No sheets yet', text: 'Ask a helper on a ticket ("make a budget sheet"), or put an .xlsx file in the sheets folder.', step: { label: 'New sheet', onClick: e => newSheet(e.currentTarget) } })]);
    }
    const stats = el('div', 'stat-row sheet-stats');
    stats.append(UI.stat('Sheets in this workspace', o.count), UI.stat('Shared by link', o.shared),
      UI.stat('Changes today', o.changes_today, o.changes_today ? { delta: o.changes_today_helper + ' by helpers' } : {}));

    const listCard = el('section', 'card');
    const head = el('div', 'card-h'); head.append(el('h2', '', 'Sheets')); listCard.append(head);
    const table = el('table', 'sheet-list'); table.setAttribute('aria-label', 'Sheets');
    const thead = el('thead'); const hr = el('tr');
    [['Name'], ['Ticket', 'hide-s'], ['Changed'], ['Link']].forEach(([t, c]) => hr.append(el('th', c || '', t)));
    thead.append(hr); table.append(thead);
    const tb = el('tbody');
    o.sheets.forEach(s => {
      const tr = el('tr');
      const name = el('td'); const a = el('a', '', s.title); a.href = sheetHref(s.id);
      const nm = el('span', 'sheet-name'); nm.append(el('span', 'file-badge', 'XLS'), a); name.append(nm);
      const tk = el('td', 'hide-s'); if (s.ticket_key) tk.append(el('span', 'key', s.ticket_key)); else tk.append(el('span', 'meta', 'none'));
      const ch = el('td', 'meta', when(s.changed) + (s.by ? ' · ' + (s.by.kind === 'helper' ? 'helper' : s.by.kind === 'you' ? 'you' : s.by.name) : ''));
      const ln = el('td'); if (s.shared) ln.append(el('span', 'chip success', 'Shared')); else ln.append(el('span', 'meta', 'Only here'));
      tr.append(name, tk, ch, ln); tb.append(tr);
    });
    table.append(tb); listCard.append(table);

    const recent = el('section', 'card pad stack');
    recent.append(el('h2', '', 'Recent changes'));
    recent.append(o.recent.length ? changeList(o.recent, { short: false }) : el('p', 'meta', 'No changes yet. Changes by you and the helpers show up here.'));
    const split = el('div', 'sheet-split'); split.append(listCard, recent);
    show([top, ...notice, stats, split]);
  }
  function skippedNotice(left) {
    // one sentence per reason, naming its files (at most 3, then how many more)
    const name = p => String(p).split('/').pop();
    const groups = new Map();
    left.forEach(x => { if (!groups.has(x.why)) groups.set(x.why, []); groups.get(x.why).push(name(x.path)); });
    const shown = [...groups].map(([why, files]) => {
      const list = files.slice(0, 3).join(', ') + (files.length > 3 ? ' and ' + (files.length - 3) + ' more' : '');
      return list + ': ' + why + '.';
    });
    const what = left.length === 1 ? '1 file is not shown.' : left.length + ' files are not shown.';
    return UI.pageNotice({ what, still: shown.join(' '), dataKey: 'sheets-skipped' });
  }

  // ---------- one sheet ----------
  const S = { id: '', tab: 0, data: null, sel: 'A1', editing: null, saving: false };
  const colIndex = ref => { const m = /^([A-Z]+)(\d+)$/.exec(ref); if (!m) return null; let c = 0; for (const ch of m[1]) c = c * 26 + ch.charCodeAt(0) - 64; return { c, r: +m[2] }; };
  const colName = n => { let s = ''; while (n) { const r = (n - 1) % 26; s = String.fromCharCode(65 + r) + s; n = (n - 1 - r) / 26; } return s; };
  const cellAt = (r, c) => { const row = S.data.rows[r - 1]; return row ? row[c - 1] || null : null; };
  const sizes = () => ({ rows: Math.max(S.data.rows.length + 5, 20), cols: Math.max(S.data.cols.length + 2, 8) });

  function changedRefs() {
    const now = Date.now() / 1000; const set = new Set();
    // a change names one cell (B3) or a range (I2:I6); every cell in it is marked
    (S.data.changes || []).forEach(c => {
      if (!c.ref || !c.who || c.who.kind !== 'helper' || now - c.at >= HOUR || (c.tab || 0) !== S.tab) return;
      // one line for several cells names each of them (ORCH-3872): mark those, not the whole range around them
      if (Array.isArray(c.cells)) { c.cells.forEach(x => { if (x && colIndex(String(x.ref))) set.add(String(x.ref)); }); return; }
      const [a, b] = String(c.ref).split(':'); const p = colIndex(a), q = colIndex(b || a);
      if (!p || !q) return;
      for (let r = Math.min(p.r, q.r); r <= Math.max(p.r, q.r) && r - p.r < 500; r++)
        for (let k = Math.min(p.c, q.c); k <= Math.max(p.c, q.c) && k - p.c < 60; k++) set.add(colName(k) + r);
    });
    return set;
  }

  function drawGrid() {
    const { rows, cols } = sizes();
    const changed = changedRefs();
    const t = el('table', 'sheet-grid'); t.setAttribute('aria-label', S.data.tabs[S.tab] || 'Sheet');
    const thead = el('thead'); const hr = el('tr');
    const corner = el('th', 'sheet-rn'); corner.setAttribute('aria-hidden', 'true'); hr.append(corner);
    for (let c = 1; c <= cols; c++) { const th = el('th', '', colName(c)); th.scope = 'col'; hr.append(th); }
    thead.append(hr); t.append(thead);
    const tb = el('tbody');
    for (let r = 1; r <= rows; r++) {
      const tr = el('tr'); const rn = el('th', 'sheet-rn', r); rn.scope = 'row'; tr.append(rn);
      for (let c = 1; c <= cols; c++) {
        const ref = colName(c) + r; const cell = cellAt(r, c);
        const td = el('td', '', cell ? cell.v : '');
        td.dataset.ref = ref;
        if (cell && cell.n) td.classList.add('num');
        if (cell && cell.b) td.classList.add('is-bold');
        if (cell && /^#[A-Z/0!?]+[!?]?$/.test(cell.v)) td.classList.add('is-err');
        if (changed.has(ref)) td.classList.add('is-changed');
        if (ref === S.sel) td.classList.add('is-sel');
        if (cell && cell.f) td.title = cell.f;
        tr.append(td);
      }
      tb.append(tr);
    }
    t.append(tb);
    return t;
  }

  function typedOf(ref) { const p = colIndex(ref); const cell = p && cellAt(p.r, p.c); return cell ? (cell.f != null ? cell.f : cell.v) : ''; }

  function select(ref, focus) {
    const p = colIndex(ref); if (!p) return;
    const { rows, cols } = sizes();
    if (p.r < 1 || p.c < 1 || p.r > rows || p.c > cols) return;
    S.sel = ref;
    const wrap = document.getElementById('sheet-grid');
    wrap.querySelectorAll('td.is-sel').forEach(n => n.classList.remove('is-sel'));
    const td = wrap.querySelector('td[data-ref="' + ref + '"]');
    if (td) { td.classList.add('is-sel'); if (focus !== false) td.scrollIntoView({ block: 'nearest', inline: 'nearest' }); }
    document.getElementById('sheet-ref').textContent = ref;
    document.getElementById('sheet-fx').value = typedOf(ref);
    if (focus !== false) wrap.focus({ preventScroll: true });
  }

  function move(dr, dc) { const p = colIndex(S.sel); select(colName(Math.max(1, p.c + dc)) + Math.max(1, p.r + dr)); }

  function edit(start) {
    if (S.saving) return;
    const td = document.querySelector('#sheet-grid td[data-ref="' + S.sel + '"]'); if (!td) return;
    const old = typedOf(S.sel);
    const input = el('input'); input.type = 'text'; input.value = start != null ? start : old;
    input.setAttribute('aria-label', 'Cell ' + S.sel);
    td.classList.add('is-editing'); td.replaceChildren(input);
    S.editing = { ref: S.sel, td, old };
    input.focus(); input.setSelectionRange(input.value.length, input.value.length);
    input.addEventListener('keydown', e => {
      if (e.key === 'Enter') { e.preventDefault(); commit(input.value, 1, 0); }
      else if (e.key === 'Tab') { e.preventDefault(); commit(input.value, 0, e.shiftKey ? -1 : 1); }
      else if (e.key === 'Escape') { e.preventDefault(); cancel(); }
      e.stopPropagation();
    });
    input.addEventListener('blur', () => { if (S.editing && S.editing.td === td) commit(input.value, 0, 0, true); });
  }
  function unedit(td, ref) {
    const p = colIndex(ref); const cell = cellAt(p.r, p.c);
    td.classList.remove('is-editing'); td.textContent = cell ? cell.v : '';
  }
  function cancel() {
    if (!S.editing) return;
    const { td, ref } = S.editing; S.editing = null;
    unedit(td, ref);
    select(ref);
  }

  async function save(ref, text) {
    if (text === typedOf(ref)) return true;
    S.saving = true;
    const td = document.querySelector('#sheet-grid td[data-ref="' + ref + '"]');
    if (td) { td.classList.add('is-saving'); td.textContent = text; }
    try {
      await api('/api/act', { op: 'set', args: { sheet: S.id, tab: S.tab, ref, text, rev: S.data.rev } });
      await reload();
      return true;
    } catch (e) {
      if (e.status === 409) { await reload(); UI.toast('A helper changed this sheet meanwhile. It shows the newest now; type it again.', null, 'error'); }
      else { await reload(); UI.toast(e.message, null, 'error'); }
      return false;
    } finally { S.saving = false; }
  }
  async function commit(text, dr, dc, blur) {
    if (!S.editing) return;
    const { ref, td } = S.editing; S.editing = null;
    if (text === typedOf(ref)) unedit(td, ref);
    else await save(ref, text);
    if (!blur) { select(ref); if (dr || dc) move(dr, dc); }
  }

  function gridKeys(e) {
    if (S.editing || S.saving) return;
    const k = e.key;
    if (k === 'ArrowUp') move(-1, 0); else if (k === 'ArrowDown') move(1, 0);
    else if (k === 'ArrowLeft') move(0, -1); else if (k === 'ArrowRight') move(0, 1);
    else if (k === 'Tab') { e.preventDefault(); move(0, e.shiftKey ? -1 : 1); return; }
    else if (k === 'Enter' || k === 'F2') edit();
    else if (k === 'Delete' || k === 'Backspace') { save(S.sel, '').then(() => select(S.sel)); }
    else if (k.length === 1 && !e.metaKey && !e.ctrlKey && !e.altKey) { e.preventDefault(); edit(k); return; }
    else return;
    e.preventDefault();
  }

  function drawSheet() {
    const d = S.data;
    document.title = d.title + ' · Sheets · orch';
    const dl = el('a', 'btn ghost sm'); dl.href = frameUrl(P + '/api/download?s=' + encodeURIComponent(d.id)); dl.setAttribute('download', '');
    dl.append(icon('download'), el('span', '', 'Download .xlsx'));
    const top = UI.pageTop({ back: { label: 'Sheets', href: tabHref() }, title: d.title, tag: 'Preview', actions: [dl] });
    const line = el('p', 'meta sheet-bar');
    const last = (d.changes || [])[0];
    line.append(el('span', '', (last ? 'Saved ' + when(last.at) + ' · ' : '') + 'revision ' + d.rev));
    if (d.shared) line.append(el('span', 'chip success', 'Shared'));
    top.querySelector('.page-top-text').append(line);

    const card = el('section', 'card pad stack'); card.setAttribute('aria-label', 'The sheet');
    const bar = el('div', 'sheet-bar');
    const tabs = el('div', 'tabs'); tabs.setAttribute('role', 'tablist'); tabs.setAttribute('aria-label', 'Sheets in this file');
    d.tabs.forEach((name, i) => {
      const b = el('button', '', name); b.type = 'button'; b.setAttribute('role', 'tab');
      b.setAttribute('aria-selected', String(i === S.tab)); if (i !== S.tab) b.tabIndex = -1;
      b.onclick = () => { if (i !== S.tab) { S.tab = i; S.sel = 'A1'; reload(true); } };
      tabs.append(b);
    });
    bar.append(tabs, el('span', 'grow'));
    if (changedRefs().size) { const lg = el('span', 'sheet-legend'); lg.append(el('i'), 'changed by a helper in the last hour'); bar.append(lg); }

    const fbar = el('label', 'sheet-fbar');
    const ref = el('span', 'sheet-ref', S.sel); ref.id = 'sheet-ref';
    const fx = el('input'); fx.id = 'sheet-fx'; fx.type = 'text'; fx.setAttribute('aria-label', 'What is in the chosen cell'); fx.autocomplete = 'off'; fx.spellcheck = false;
    fx.addEventListener('keydown', e => {
      if (e.key === 'Enter') { e.preventDefault(); const r = S.sel; save(r, fx.value).then(() => { select(r); move(1, 0); }); }
      else if (e.key === 'Escape') { e.preventDefault(); fx.value = typedOf(S.sel); select(S.sel); }
    });
    fbar.append(ref, fx);

    const wrap = el('div', 'sheet-gridwrap'); wrap.id = 'sheet-grid'; wrap.tabIndex = 0;
    wrap.setAttribute('aria-label', 'Cells. Arrow keys move, Enter or typing changes a cell.');
    wrap.append(drawGrid());
    wrap.addEventListener('click', e => { const td = e.target.closest('td[data-ref]'); if (td && !td.classList.contains('is-editing')) select(td.dataset.ref); });
    wrap.addEventListener('dblclick', e => { const td = e.target.closest('td[data-ref]'); if (td) { select(td.dataset.ref); edit(); } });
    wrap.addEventListener('keydown', gridKeys);
    card.append(bar, fbar, wrap);
    if (d.cut) card.append(el('p', 'meta', 'This sheet is large: the page shows the first 500 rows and 52 columns. Download it to see everything.'));
    if ((d.charts || []).length) {
      const ch = el('div', 'sheet-charts');
      d.charts.forEach(c => { const box = el('div', 'card pad stack'); box.append(el('h3', '', c.title)); const img = el('img'); img.src = frameUrl(P + c.src); img.alt = c.alt || c.title; box.append(img); ch.append(box); });
      card.append(ch);
    }

    const side = el('aside', 'card pad stack'); side.setAttribute('aria-label', 'Changes');
    side.append(el('h2', '', 'Changes'));
    side.append((d.changes || []).length ? changeList(d.changes.slice(0, 12), { short: true }) : el('p', 'meta', 'No changes yet.'));
    side.append(el('h2', '', 'On ticket'));
    if (d.ticket_key) { const p = el('p'); p.append(el('span', 'key', d.ticket_key)); if (d.ticket_title) p.append(' ' + d.ticket_title); side.append(p); }
    else side.append(el('p', 'meta', 'Not on a ticket yet.'));
    side.append(el('p', 'meta', 'File: ' + d.path));

    const split = el('div', 'sheet-split wide'); split.append(card, side);
    show([top, split]);
    select(S.sel, false);
  }

  let gen = 0;
  async function reload(redraw) {
    const mine = ++gen;
    let d;
    try { d = await api('/api/sheet?s=' + encodeURIComponent(S.id) + '&tab=' + S.tab); } catch (e) { return mine === gen ? failed(e, () => reload(true)) : undefined; }
    if (mine !== gen) return;  // a newer load started meanwhile: this answer is stale
    const same = S.data && S.data.rev === d.rev && !redraw;
    S.data = d;
    if (!same) drawSheet();
  }

  function fxDirty() {  // the person is typing in the formula bar: a poll must not redraw over it
    const fx = document.getElementById('sheet-fx');
    return !!fx && document.activeElement === fx && fx.value !== typedOf(S.sel);
  }
  function sheetPage(id) {
    S.id = id;
    reload(true);
    setInterval(() => { if (!document.hidden && !S.editing && !S.saving && S.data && !fxDirty()) reload(false); }, POLL_MS);
  }

  function boot() {
    const m = /\/sheet\/([a-z0-9][a-z0-9-]{0,63})\/?$/.exec(location.pathname);
    const mock = D0.sheetHref ? new URLSearchParams(location.search).get('s') : null;
    if (m || mock) sheetPage(m ? m[1] : mock); else tabPage();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
