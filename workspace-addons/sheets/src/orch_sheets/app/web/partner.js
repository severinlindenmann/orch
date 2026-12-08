/* The partner page of a shared sheet (ORCH-3173): what the person with the private link sees.
   Runs sandboxed by publish (no cookies, no storage): the key and the typed name live in the address after #
   (#k=<key>&n=<name>), which never goes to a server. Text goes in with textContent only. Looks: master kit classes
   (.sheet-*, .change-*, .card, .btn), the same as the Sheets page in the workspace. */
(() => {
  'use strict';
  const main = document.getElementById('content');
  const POLL_MS = 10000;
  const S = { tab: 0, sel: 'A1', data: null, editing: null, saving: false, key: '', name: '' };

  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = String(text); return n; };
  const colName = n => { let s = ''; while (n) { const r = (n - 1) % 26; s = String.fromCharCode(65 + r) + s; n = Math.floor((n - 1) / 26); } return s; };
  const colIndex = ref => { const m = /^([A-Z]{1,3})([0-9]+)$/.exec(ref || ''); if (!m) return null; let c = 0; for (const ch of m[1]) c = c * 26 + ch.charCodeAt(0) - 64; return { r: +m[2], c }; };
  const pad = n => String(n).padStart(2, '0');
  const when = ts => { const d = new Date(ts * 1000); const today = new Date().toDateString() === d.toDateString(); return (today ? 'today ' : d.toLocaleDateString() + ' ') + pad(d.getHours()) + ':' + pad(d.getMinutes()); };

  function readHash() {
    const h = new URLSearchParams(location.hash.slice(1));
    S.key = h.get('k') || '';
    S.name = (h.get('n') || '').slice(0, 40);
  }
  function keepName(name) {
    S.name = name;
    const h = new URLSearchParams(location.hash.slice(1));
    if (name) h.set('n', name); else h.delete('n');
    history.replaceState(null, '', '#' + h.toString());  // the name stays with this address only
  }

  async function api(path, body) {
    const opts = { headers: { Authorization: 'Bearer ' + S.key } };
    if (body) { opts.method = 'POST'; opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
    let r;
    try { r = await fetch(path, opts); } catch (_) { const e = new Error('The sheet could not be reached. Check your connection and try again.'); e.status = 0; throw e; }
    const type = r.headers.get('Content-Type') || '';
    const data = type.includes('json') ? await r.json() : { error: await r.text() };
    if (!r.ok) { const e = new Error(data.error || 'That did not work. Try again in a moment.'); e.status = r.status; e.data = data; throw e; }
    return data;
  }

  function show(nodes) { main.replaceChildren(...nodes); }
  function problem(title, text, retry) {
    const card = el('section', 'card pad stack'); card.setAttribute('role', 'alert');
    card.append(el('h1', '', title), el('p', 'meta', text));
    if (retry) { const b = el('button', 'btn primary', 'Try again'); b.type = 'button'; b.onclick = retry; card.append(b); }
    show([card]);
  }

  // ---------- the name, once ----------
  function askName(then) {
    const card = el('section', 'card pad stack'); card.setAttribute('aria-label', 'Your name');
    card.append(el('h1', '', S.data ? S.data.title : 'Shared sheet'));
    const f = el('form', 'stack');
    const lab = el('label', 'field'); lab.append(el('span', '', 'Your name'));
    const input = el('input', 'input'); input.type = 'text'; input.maxLength = 40; input.autocomplete = 'name'; input.required = true; input.value = S.name;
    lab.append(input);
    f.append(lab, el('p', 'meta', 'Type it once: each change you make shows this name. It is only what you type, not a sign-in.'));
    const go = el('button', 'btn primary', 'Open the sheet'); go.type = 'submit';
    f.append(go);
    f.addEventListener('submit', e => { e.preventDefault(); const v = input.value.trim().replace(/\s+/g, ' ').slice(0, 40); if (!v) { input.setAttribute('aria-invalid', 'true'); input.focus(); return; } keepName(v); then(); });
    card.append(f);
    show([card]);
    input.focus();
  }

  // ---------- the grid ----------
  const cellAt = (r, c) => { const row = S.data.rows[r - 1]; return row ? row[c - 1] : null; };
  const typedOf = ref => { const p = colIndex(ref); const cell = p && cellAt(p.r, p.c); return cell ? (cell.f != null ? cell.f : cell.v) : ''; };
  const canEdit = () => S.data && S.data.role === 'edit';
  function sizes() {
    const d = S.data;
    return { rows: Math.max(d.rows.length + (canEdit() ? 5 : 0), 10), cols: Math.max(d.cols.length + (canEdit() ? 2 : 0), 6) };
  }
  function drawGrid() {
    const { rows, cols } = sizes();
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
        const td = el('td', '', cell ? cell.v : ''); td.dataset.ref = ref;
        if (cell && cell.n) td.classList.add('num');
        if (cell && cell.b) td.classList.add('is-bold');
        if (cell && /^#[A-Z/0!?]+[!?]?$/.test(cell.v)) td.classList.add('is-err');
        if (ref === S.sel) td.classList.add('is-sel');
        if (cell && cell.f) td.title = cell.f;
        tr.append(td);
      }
      tb.append(tr);
    }
    t.append(tb);
    return t;
  }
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

  function note(text) { const n = document.getElementById('sheet-note'); if (n) n.textContent = text || ''; }

  async function save(ref, text) {
    if (!canEdit() || text === typedOf(ref)) return true;
    S.saving = true;
    const td = document.querySelector('#sheet-grid td[data-ref="' + ref + '"]');
    if (td) { td.classList.add('is-saving'); td.textContent = text; }
    note('Saving…');
    try {
      await api('api/set', { tab: S.tab, cells: { [ref]: text }, rev: S.data.rev, name: S.name });
      await reload(true);
      note('Saved.');
      return true;
    } catch (e) {
      await reload(true).catch(() => {});
      note(e.status === 409 ? 'Someone changed this sheet meanwhile. It shows the newest now; type it again.' : e.message);
      return false;
    } finally { S.saving = false; }
  }
  function edit(start) {
    if (!canEdit() || S.saving) return;
    const td = document.querySelector('#sheet-grid td[data-ref="' + S.sel + '"]'); if (!td) return;
    const input = el('input'); input.type = 'text'; input.value = start != null ? start : typedOf(S.sel);
    input.setAttribute('aria-label', 'Cell ' + S.sel);
    td.classList.add('is-editing'); td.replaceChildren(input);
    S.editing = { ref: S.sel, td };
    input.focus(); input.setSelectionRange(input.value.length, input.value.length);
    input.addEventListener('keydown', e => {
      if (e.key === 'Enter') { e.preventDefault(); commit(input.value, 1, 0); }
      else if (e.key === 'Tab') { e.preventDefault(); commit(input.value, 0, e.shiftKey ? -1 : 1); }
      else if (e.key === 'Escape') { e.preventDefault(); cancel(); }
      e.stopPropagation();
    });
    input.addEventListener('blur', () => { if (S.editing && S.editing.td === td) commit(input.value, 0, 0, true); });
  }
  function unedit(td, ref) { const p = colIndex(ref); const cell = cellAt(p.r, p.c); td.classList.remove('is-editing'); td.textContent = cell ? cell.v : ''; }
  function cancel() { if (!S.editing) return; const { td, ref } = S.editing; S.editing = null; unedit(td, ref); select(ref); }
  async function commit(text, dr, dc, blur) {
    if (!S.editing) return;
    const { ref, td } = S.editing; S.editing = null;
    if (text === typedOf(ref)) unedit(td, ref); else await save(ref, text);
    if (!blur) { select(ref); if (dr || dc) move(dr, dc); }
  }
  function gridKeys(e) {
    if (S.editing || S.saving) return;
    const k = e.key;
    if (k === 'ArrowUp') move(-1, 0); else if (k === 'ArrowDown') move(1, 0);
    else if (k === 'ArrowLeft') move(0, -1); else if (k === 'ArrowRight') move(0, 1);
    else if (k === 'Tab') { e.preventDefault(); move(0, e.shiftKey ? -1 : 1); return; }
    else if (canEdit() && (k === 'Enter' || k === 'F2')) edit();
    else if (canEdit() && (k === 'Delete' || k === 'Backspace')) { save(S.sel, '').then(() => select(S.sel)); }
    else if (canEdit() && k.length === 1 && !e.metaKey && !e.ctrlKey && !e.altKey) { e.preventDefault(); edit(k); return; }
    else return;
    e.preventDefault();
  }

  async function download() {
    try {
      const r = await fetch('api/xlsx', { headers: { Authorization: 'Bearer ' + S.key } });
      if (!r.ok) throw new Error();
      const url = URL.createObjectURL(await r.blob());
      const a = el('a'); a.href = url; a.download = (S.data.title || 'sheet').replace(/[^A-Za-z0-9._ -]+/g, '-') + '.xlsx';
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (_) { note('The download did not work. Try again in a moment.'); }
  }

  function changeList(items) {
    const ul = el('ul', 'change-list');
    items.forEach(c => {
      const li = el('li');
      const who = c.who || { kind: 'helper', name: 'Helper' };
      li.append(el('span', 'change-who' + (who.kind === 'helper' ? ' helper' : ''), who.kind === 'helper' ? 'H' : (who.name || '?').charAt(0).toUpperCase()));
      const p = el('div');
      p.append(el('b', '', who.name), ' ' + (c.ref || '') + ': ' + (c.old ? c.old + ' → ' : '') + (c.new === '' ? '(empty)' : c.new));
      p.append(el('p', 'meta', (who.kind === 'link' ? 'typed name · ' : '') + when(c.at)));
      li.append(p); ul.append(li);
    });
    return ul;
  }

  function draw() {
    const d = S.data;
    document.title = d.title + ' · shared sheet';
    const head = el('header', 'page-header');
    const h = el('div', 'stack');
    h.append(el('h1', '', d.title));
    const line = el('p', 'meta sheet-bar');
    line.append(el('span', '', (d.by ? 'Shared by ' + d.by + ' · ' : '') + 'revision ' + d.rev));
    if (canEdit()) {
      const me = el('button', 'chip', 'You are ' + S.name + ' · change'); me.type = 'button';
      me.onclick = () => askName(() => draw());
      line.append(me);
    } else line.append(el('span', 'chip', 'Only look'));
    h.append(line);
    const dl = el('button', 'btn ghost sm', 'Download .xlsx'); dl.type = 'button'; dl.onclick = download;
    head.append(h, dl);

    const card = el('section', 'card pad stack'); card.setAttribute('aria-label', 'The sheet');
    if (d.tabs.length > 1) {
      const tabs = el('div', 'tabs'); tabs.setAttribute('role', 'tablist');
      d.tabs.forEach((name, i) => {
        const b = el('button', '', name); b.type = 'button'; b.setAttribute('role', 'tab'); b.setAttribute('aria-selected', String(i === S.tab));
        b.onclick = () => { if (i !== S.tab) { S.tab = i; S.sel = 'A1'; reload(true); } };
        tabs.append(b);
      });
      card.append(tabs);
    }
    const fbar = el('label', 'sheet-fbar');
    const ref = el('span', 'sheet-ref', S.sel); ref.id = 'sheet-ref';
    const fx = el('input'); fx.id = 'sheet-fx'; fx.type = 'text'; fx.autocomplete = 'off'; fx.spellcheck = false;
    fx.setAttribute('aria-label', 'What is in the chosen cell'); fx.readOnly = !canEdit();
    fx.addEventListener('keydown', e => {
      if (e.key === 'Enter' && canEdit()) { e.preventDefault(); const r = S.sel; save(r, fx.value).then(() => { select(r); move(1, 0); }); }
      else if (e.key === 'Escape') { e.preventDefault(); fx.value = typedOf(S.sel); select(S.sel); }
    });
    fbar.append(ref, fx);
    const wrap = el('div', 'sheet-gridwrap'); wrap.id = 'sheet-grid'; wrap.tabIndex = 0;
    wrap.setAttribute('aria-label', canEdit() ? 'Cells. Arrow keys move, Enter or typing changes a cell.' : 'Cells. Arrow keys move.');
    wrap.append(drawGrid());
    wrap.addEventListener('click', e => { const td = e.target.closest('td[data-ref]'); if (td && !td.classList.contains('is-editing')) select(td.dataset.ref); });
    wrap.addEventListener('dblclick', e => { const td = e.target.closest('td[data-ref]'); if (td) { select(td.dataset.ref); edit(); } });
    wrap.addEventListener('keydown', gridKeys);
    const status = el('p', 'meta', ''); status.id = 'sheet-note'; status.setAttribute('role', 'status');
    card.append(fbar, wrap, status);
    if (d.cut) card.append(el('p', 'meta', 'This sheet is large: the page shows the first 500 rows and 52 columns. Download it to see everything.'));

    const side = el('aside', 'card pad stack'); side.setAttribute('aria-label', 'Changes');
    side.append(el('h2', '', 'Changes'));
    side.append((d.changes || []).length ? changeList(d.changes.slice(0, 12)) : el('p', 'meta', 'No changes yet.'));
    const split = el('div', 'sheet-split wide'); split.append(card, side);
    show([head, split, el('p', 'meta', 'Made with orch sheets.')]);
    select(S.sel, false);
  }

  async function reload(redraw) {
    const d = await api('api/sheet?tab=' + S.tab);
    const same = S.data && S.data.rev === d.rev && !redraw;
    S.data = d;
    if (!same) draw();
  }

  async function boot() {
    readHash();
    if (!S.key) return problem('This link is not complete', 'The part after # is missing. Ask the person who shared the sheet to send the whole link again.');
    try { S.data = await api('api/sheet?tab=0'); } catch (e) {
      if (e.status === 401) return problem('This link does not work any more', 'The person who shared the sheet made a new link or stopped sharing. Ask them for the new link.');
      return problem('The sheet could not be opened', e.message, boot);
    }
    const start = () => { draw(); setInterval(() => { if (!document.hidden && !S.editing && !S.saving) reload(false).catch(() => {}); }, POLL_MS); };
    if (canEdit() && !S.name) askName(start); else start();
  }
  window.addEventListener('hashchange', () => location.reload());  // a new key or name: start again
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
