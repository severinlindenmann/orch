/* ORCH-4281 drafts A, B, C: one quick place on the ticket page to add a mail, a page or a file to a ticket that is
   working or closed, without opening Ticket chat. The box in every draft is the master's one feedback box
   (UI.composer, ORCH-422) with the ticket page's limits; the drafts differ in where it sits and how it opens.
   Nothing is saved or sent: Add puts the note into this page's Conversation and Files only.
   Page address: ?ticket=working|done · ?tab=conversation|files · ?state=filled|added|error|drag (for the pictures). */
(() => {
  'use strict';
  const D = window.D4281, q = new URLSearchParams(location.search), draft = document.body.dataset.draft;
  const tk = q.get('ticket') === 'done' ? 'done' : 'working', T = D.tickets[tk], closed = tk === 'done', S = D.samples;
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
  const ic = (name, px = 16) => (window.icon ? window.icon(name, px) : '');
  const esc = s => String(s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'})[c]);
  const sizeWord = n => n < 1048576 ? Math.max(1, Math.round(n / 1024)) + ' KB' : (n / 1048576).toFixed(1) + ' MB';
  const kindWord = name => { const e = name.split('.').pop().toLowerCase(); return ['png', 'jpg', 'jpeg', 'gif', 'webp'].includes(e) ? 'Picture' : e === 'pdf' ? 'PDF' : ['csv', 'xlsx'].includes(e) ? 'Table' : ['webm', 'ogg', 'm4a'].includes(e) ? 'Voice note' : 'Text'; };
  const root = document.getElementById('ticket-loaded');
  document.title = T.title + ' · draft ' + draft + ' · orch';
  const crumb = document.getElementById('dz-crumb'); if (crumb) { crumb.textContent = T.key; crumb.title = T.title; }

  /* ---------- the draft bar (draft chrome, not part of the product) ---------- */
  const bar = document.getElementById('dz-bar');
  const page = location.pathname.split('/').pop();
  bar.innerHTML = '<strong>Draft ORCH-4281</strong><a href="index.html">Overview</a>'
    + D.drafts.map(([l, href, name]) => `<a href="${href}?ticket=${tk}"${href === page ? ' aria-current="page"' : ''}>${l} · ${name}</a>`).join('')
    + '<span class="dz-sep" aria-hidden="true"></span>'
    + `<a href="${page}?ticket=working"${closed ? '' : ' aria-current="true"'}>Working ticket</a><a href="${page}?ticket=done"${closed ? ' aria-current="true"' : ''}>Closed ticket</a>`
    + '<span class="dz-sep" aria-hidden="true"></span><span>Try:</span>'
    + [['mail', 'Paste a mail'], ['teams', 'Paste a Teams message'], ['link', 'Paste a link'], ['pdf', 'Choose a file'], ['big', 'Choose a file that is too big'], ['drag', 'Simulate drag']]
      .map(([k, w]) => `<button type="button" data-try="${k}"${k === 'drag' ? ' class="dz-wide-only"' : ''}>${w}</button>`).join('')
    + '<span class="grow"></span><span>Preview: nothing is saved or sent.</span>';

  /* ---------- the ticket page, as it is today ---------- */
  const barButtons = closed
    ? `<button type="button" class="btn outline sm">${ic('undo')}Reopen</button><a class="btn outline sm" href="../../chat/chat.html">${ic('chat')}Ticket chat</a>`
    : `<a class="btn primary sm" href="../../focus/focus-v4d.html">${ic('target')}Watch in Live</a><button type="button" class="btn outline sm">${ic('stop')}Stop</button><a class="btn outline sm" href="../../chat/chat.html">${ic('chat')}Ticket chat</a>`;
  const addButton = draft === 'B' ? `<button type="button" class="btn outline sm" data-dz-open title="Add to this ticket">${ic('plus')}Add</button>` : '';
  const tabs = [['Overview', null], ['Conversation', T.talk.length], ['Tasks', T.tasks.length], ['Files', T.files.length], ['Activity', T.talk.length + 2]];
  root.innerHTML = `
<header class="ticket-heading strip strip-plain"><div class="strip-h"><div class="grow">
  <p class="dz-back"><a href="../../board/board.html">← Tickets</a></p>
  <p class="t-meta strip-kicker state-line"><span class="key">${T.key}</span><span aria-hidden="true">·</span><span class="${T.pill}">${T.state}</span>${T.meta.map(m => `<span aria-hidden="true">·</span><span>${esc(m)}</span>`).join('')}</p>
  <h1 class="t-title">${esc(T.title)}</h1>
  <div class="btn-bar ticket-bar" role="group" aria-label="Ticket actions">${barButtons}${addButton}<button type="button" class="btn outline sm dz-actions" aria-label="Actions"><span class="dz-act-word">Actions</span><span class="dz-act-dots" aria-hidden="true">${ic('more')}</span><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg></button></div>
</div></div></header>
<div id="dz-above"></div>
<nav class="ticket-tabs" role="tablist" aria-label="Ticket sections">${tabs.map(([name, n], i) => `<button type="button" class="btn ghost" role="tab" id="tab-${name.toLowerCase()}" aria-controls="panel-${name.toLowerCase()}" aria-selected="${i === 0}" tabindex="${i === 0 ? 0 : -1}">${name}${n == null ? '' : ` <span class="dz-n" data-count="${name}">${n}</span>`}</button>`).join('')}</nav>
<div id="dz-under"></div>
<div class="columns ticket-layout">
  <div class="story">
    <section class="ticket-tab-panel stack" role="tabpanel" id="panel-overview" aria-labelledby="tab-overview"></section>
    <section class="ticket-tab-panel stack" role="tabpanel" id="panel-conversation" aria-labelledby="tab-conversation" hidden></section>
    <section class="ticket-tab-panel stack" role="tabpanel" id="panel-tasks" aria-labelledby="tab-tasks" hidden></section>
    <section class="ticket-tab-panel stack" role="tabpanel" id="panel-files" aria-labelledby="tab-files" hidden></section>
    <section class="ticket-tab-panel stack" role="tabpanel" id="panel-activity" aria-labelledby="tab-activity" hidden></section>
  </div>
  <div class="ticket-side rail-sheet" data-open="false" aria-label="Properties"><div id="dz-rail"></div><aside class="side-panel properties">
    <div class="rail-sheet-h"><h2>Properties</h2></div>
    <dl><div><dt>I review the result</dt><dd><button type="button" class="switch" role="switch" aria-checked="true" aria-label="I review the result"></button></dd></div>
    ${T.props.map(([k, v]) => `<div class="rail-long"><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>
    <p class="meta">${esc(T.stamp)}</p>
  </aside></div>
</div>`;
  const $ = s => root.querySelector(s);
  const panel = name => document.getElementById('panel-' + name);
  const showTab = name => root.querySelectorAll('[role=tab]').forEach(b => { const on = b.id === 'tab-' + name; b.setAttribute('aria-selected', String(on)); b.tabIndex = on ? 0 : -1; panel(b.id.slice(4)).hidden = !on; });
  root.querySelector('.ticket-tabs').addEventListener('click', e => { const b = e.target.closest('[role=tab]'); if (b) showTab(b.id.slice(4)); });
  const bump = (name, by) => { const n = root.querySelector(`[data-count="${name}"]`); n.textContent = String(Number(n.textContent) + by); };

  // Overview
  const doneN = T.tasks.filter(t => t[0] === 'done').length, skipN = T.tasks.filter(t => t[0] === 'skipped').length, doing = T.tasks.find(t => t[0] === 'doing');
  panel('overview').innerHTML = (T.result ? `<section class="story-section"><div class="section-head"><h2>Results</h2><span class="meta">1 note</span></div><article class="card completion-note"><p class="eyebrow">${esc(T.result[0])}</p><h2>${esc(T.result[1])}</h2><p class="muted">${esc(T.result[2])}</p></article></section>` : '')
    + `<div class="tab-head"><div class="progress-steps" role="progressbar" aria-label="Tasks done" aria-valuemin="0" aria-valuemax="${T.tasks.length - skipN}" aria-valuenow="${doneN}">${T.tasks.map(t => `<span class="${t[0]}"></span>`).join('')}</div><strong>${doneN} of ${T.tasks.length - skipN} tasks done</strong>${skipN ? `<span class="meta">${skipN} won't do</span>` : ''}${doing ? `<span class="meta">The helper is on: ${esc(doing[1])}</span>` : ''}</div>`
    + (T.dock ? `<div class="session-dock in-card"><div class="session-dock-h"><span class="live-dot" aria-hidden="true"></span><b>Helper conversation</b><span class="grow"></span><span class="meta">Live</span></div><div class="session-dock-b" tabindex="0" role="log" aria-label="The helper's screen, read only">${esc(T.dock)}</div></div>` : '')
    + `<section class="story-section"><div class="section-head"><h2>Latest</h2><button type="button" class="btn outline sm" data-go="conversation">Open the conversation</button></div><div class="history-list" id="dz-latest"></div></section>`
    + `<section class="story-section"><div class="section-head"><h2>What was asked</h2></div><p class="preserve-lines">${esc(T.asked)}</p><p class="meta">${esc(T.askedBy)}</p></section>`;
  const eventRow = (text, time) => { const ev = el('div', 'history-event'), ln = el('div', 'history-event-line'); const dot = el('span', 'history-dot'); dot.setAttribute('aria-hidden', 'true'); ln.append(dot, el('p', 'grow', text), el('time', 'meta', time)); ev.append(ln); return ev; };
  const latest = document.getElementById('dz-latest');
  T.talk.slice(-3).forEach(m => latest.append(eventRow(m.ev || (m.who + ': ' + m.text), m.t)));

  // Conversation
  const fileRow = (type, name, meta, url) => { const r = el('div', 'file-row row'); if (url) { const img = new Image(); img.className = 'thumbnail'; img.src = url; img.alt = ''; r.append(img); } else r.append(el('span', 'file-type', type)); const g = el('div', 'grow'); g.append(el('p', 'file-name', name), el('p', 'meta', meta)); r.append(g); return r; };
  const message = m => { const a = el('article', 'history-msg' + (m.mine ? ' mine' : '')), hd = el('div', 'history-msg-h'); hd.append(el('b', '', m.who)); if (m.tag) hd.append(el('span', 'tag', m.tag)); hd.append(el('span', 'grow'), el('time', 'meta', m.t)); a.append(hd); if (m.text) a.append(el('p', 'preserve-lines', m.text)); (m.files || (m.file ? [m.file] : [])).forEach(f => a.append(fileRow(...f))); return a; };
  const convBox = el('div', 'history-list history-scroll'); convBox.setAttribute('role', 'log'); convBox.tabIndex = 0; convBox.setAttribute('aria-label', 'Conversation, newest at the bottom');
  const day = el('section', 'history-day'); day.append(el('h3', 'history-day-h', closed ? 'November' : 'Today'));
  T.talk.forEach(m => day.append(m.ev ? eventRow(m.ev, m.t) : message(m))); convBox.append(day);
  const convFoot = el('div', 'history-foot'); convFoot.append(el('span', 'meta', 'Newest at the bottom.')); const write = el('a', 'btn ghost sm', 'Write in Ticket chat'); write.href = '../../chat/chat.html'; convFoot.append(write);
  const conv = el('section', 'stack conversation'); conv.append(convBox, convFoot); panel('conversation').append(conv);

  // Tasks
  const taskList = el('ol', 'task-list tasks-list');
  T.tasks.forEach(([st, title, note]) => { const r = el('li', 'task-row' + (st === 'skipped' ? ' skipped' : '')); const tick = el('span', 'task-check' + (st === 'done' ? ' on' : ''), st === 'done' ? '✓' : st === 'skipped' ? '–' : ''); const line = el('div', 'grow task-line'); line.append(el('span', 'task-title' + (st === 'skipped' ? ' task-wont' : ''), title), el('p', 'meta task-snippet', note)); r.append(tick, line); if (st === 'doing') r.append(el('span', 'meta task-word', 'Working')); taskList.append(r); });
  panel('tasks').append(taskList);

  // Files
  const files = T.files.slice(), filesBox = el('div', 'files-list'), filesMid = el('div', 'files-mid'), filesHead = el('div', 'files-head');
  [['Name', ''], ['Kind', 'kindcol'], ['Size', ''], ['Changed', ''], ['Added by', '']].forEach(([w, cls]) => { const b = el('button', cls, w); b.type = 'button'; filesHead.append(b); });
  const drawFiles = () => { const out = []; ['Result', 'Added by you'].forEach(g => { const inG = files.filter(f => f.group === g); if (!inG.length) return; const gh = el('h3', 'files-group-h', g); gh.append(el('span', 'meta', String(inG.length))); out.push(gh);
    inG.forEach(f => { const r = el('div', 'files-row' + (f.fresh ? ' dz-fresh' : '')); r.tabIndex = 0; const nm = el('div', 'files-name'), title = el('span', '', f.name); title.append(el('span', 'tag', f.group === 'Result' ? 'Result' : 'Added by you'));
      nm.append(el('span', '', '▫'), title, el('span', 'sub', f.who === 'You' ? 'You added it' : 'Helper run'), el('span', 'sub phone', [f.kind, f.size, f.when, f.who].join(' · ')));
      r.append(nm, el('span', 'kindcol cut', f.kind), el('span', 'num', f.size), el('span', 'cut', f.when), el('span', 'cut', f.who)); out.push(r); }); }); filesBox.replaceChildren(...out); };
  drawFiles(); filesMid.append(filesHead, filesBox); panel('files').append(filesMid);

  // Activity
  const activity = el('div', 'activity-list');
  const activityRow = (t, text) => { const d = el('div'); d.append(el('time', '', t), el('span', '', text)); return d; };
  activity.append(activityRow(T.talk[0].t, 'Ticket created'));
  T.talk.forEach(m => activity.append(activityRow(m.t, m.ev || (m.who + ' wrote: ' + m.text))));
  activity.append(activityRow(T.talk[T.talk.length - 1].t, closed ? 'Closed' : 'The helper started the next task'));
  panel('activity').append(activity);
  root.addEventListener('click', e => { const go = e.target.closest('[data-go]'); if (go) showTab(go.dataset.go); });

  /* ---------- the one feedback box, with the ticket page's limits (FEEDBACK_BOX in pages/ticket.js) ---------- */
  const BOX = {accept: ['txt', 'md', 'csv', 'tsv', 'json', 'log', 'png', 'jpg', 'jpeg', 'gif', 'webp', 'webm', 'ogg', 'm4a', 'mp3', 'wav', 'pdf', 'docx', 'xlsx', 'pptx', 'odt', 'rtf'],
    maxFiles: 10, maxBytes: 25 * 1024 * 1024, interrupt: false, voice: true, layout: 'box', label: 'Add to this ticket', attachLabel: 'Choose files', sendLabel: 'Add to ticket',
    acceptError: 'Only text files, pictures, voice recordings, PDF and Office documents can be added.', dropLabel: 'Drop to add to ' + T.key};
  const host = el('div'); host.id = 'dz-box';
  const limits = el('p', 'meta dz-limits', 'Up to 10 files, 25 MB each');  // shows only with an error (draft.css)
  let comp, undoLast = null, tellNext = false;
  const doneLine = el('div', 'dz-done'); doneLine.setAttribute('role', 'status'); doneLine.hidden = true;

  /* what Add does in every draft: one note with all its files in Conversation, the files on the Files tab */
  function added(msg) {
    const told = tellNext, names = msg.files.map(f => f.name); tellNext = false;
    const note = message({who: 'From you', mine: true, t: 'now', tag: told ? 'Sent to the helper' : 'Note', text: msg.text.trim(),
      files: msg.files.map(f => [f.name.split('.').pop().toUpperCase().slice(0, 4), f.name, kindWord(f.name) + ' · ' + sizeWord(f.size), String(f.type).startsWith('image/') ? f.url : ''])});
    note.classList.add('dz-fresh'); day.append(note);
    const rows = msg.files.map(f => ({name: f.name, kind: kindWord(f.name), size: sizeWord(f.size), when: 'now', group: 'Added by you', who: 'You', fresh: true}));
    files.push(...rows); drawFiles();
    const what = msg.text.trim() ? (names.length ? 'a note with ' + (names.length === 1 ? '1 file' : names.length + ' files') : 'a note') : (names.length === 1 ? '1 file' : names.length + ' files');
    const act = activityRow('now', 'You added ' + what); activity.append(act);
    bump('Conversation', 1); bump('Files', rows.length); bump('Activity', 1);
    const late = eventRow('You added ' + what, 'now'); latest.append(late);
    requestAnimationFrame(() => { convBox.scrollTop = convBox.scrollHeight; });
    undoLast = () => { note.remove(); act.remove(); late.remove(); rows.forEach(r => files.splice(files.indexOf(r), 1)); drawFiles(); bump('Conversation', -1); bump('Files', -rows.length); bump('Activity', -1); doneLine.hidden = true; undoLast = null; openBox(); comp.restore(msg); };
    /* the line after Add, one short line with Undo; it stays until Undo, the next Add or (B) its close button */
    if (draft === 'B') win.close();
    doneLine.replaceChildren(); doneLine.hidden = false;
    const mark = el('span', 'dz-ok'); mark.innerHTML = ic('check', 16); mark.setAttribute('aria-hidden', 'true');
    const text = el('p', 'grow', 'Added to ' + T.title + '. ' + (closed ? 'The ticket stays closed.' : told ? 'Sent to the helper.' : 'Not sent to the helper.'));
    const undo = el('button', 'btn sm', 'Undo'); undo.type = 'button'; undo.onclick = () => undoLast && undoLast();
    doneLine.append(mark, text, undo);
    if (draft === 'B') { const x = el('button', 'btn ghost icon sm'); x.type = 'button'; x.innerHTML = ic('x', 16); x.setAttribute('aria-label', 'Close'); x.onclick = () => { doneLine.hidden = true; }; doneLine.append(x); }
  }
  const onSend = msg => { added(msg); return {ok: true, text: ''}; };
  const field = () => host.querySelector('textarea');
  const addText = t => { const f = field(); f.value = (f.value.trim() ? f.value.replace(/\s+$/, '') + '\n\n' : '') + t; f.dispatchEvent(new Event('input', {bubbles: true})); };
  const noKitOverlay = el('div'); noKitOverlay.hidden = true;  // A and B show a drop in their own place, not the kit's full-page layer

  /* ---------- A · Always there: a slim box under the header buttons, on every tab ---------- */
  let strip, win, card, openBox = () => {};
  if (draft === 'A') {
    strip = el('section', 'dz-strip'); strip.setAttribute('aria-label', 'Add to this ticket');
    const dropWord = el('p', 'dz-strip-drop', 'Drop to add to ' + T.key); dropWord.setAttribute('aria-hidden', 'true');
    strip.append(doneLine, host, limits, dropWord); document.getElementById('dz-above').append(strip);
    comp = window.UI.composer(host, {...BOX, sendStyle: 'outline', dropTarget: noKitOverlay, placeholder: 'Drop a mail, a link or a file, or paste', onSend});
    openBox = () => { strip.scrollIntoView({block: 'nearest'}); };
  }
  /* ---------- B · One button: Add in the header bar opens a small window (a bottom sheet on the phone) ---------- */
  if (draft === 'B') {
    document.getElementById('dz-above').append(doneLine);
    win = el('dialog', 'dialog dz-win'); win.setAttribute('aria-labelledby', 'dz-win-h');
    const head = el('div', 'dz-win-h'); const h = el('h2', '', 'Add to ' + T.title); h.id = 'dz-win-h';
    head.append(h);  // the master adds its own Close to a dialog
    win.append(head, host, limits); if (closed) win.append(el('p', 'meta dz-win-foot', 'The ticket stays closed.')); document.body.append(win);
    comp = window.UI.composer(host, {...BOX, dropTarget: noKitOverlay, placeholder: 'Drop a mail, a link or a file here, or paste', onSend});
    openBox = () => { if (!win.open) win.showModal(); field().focus(); };
    root.addEventListener('click', e => { if (e.target.closest('[data-dz-open]')) openBox(); });
    win.addEventListener('click', e => { if (e.target === win) win.close(); });
  }
  /* ---------- C · Beside the work: a card above Properties (on the phone: first under the tabs, on every tab) ---------- */
  if (draft === 'C') {
    card = el('section', 'card pad stack-sm dz-card'); card.setAttribute('aria-label', 'Add to this ticket');
    card.append(el('h2', '', 'Add to this ticket'), doneLine, host, limits); if (closed) card.append(el('p', 'meta', 'The ticket stays closed.'));
    comp = window.UI.composer(host, {...BOX, sendStyle: 'outline', dropTarget: document.body, placeholder: 'Paste a mail, a link or a picture', onSend});
    if (!closed) { const tell = el('button', 'btn sm dz-tell', 'Add and tell the helper'); tell.type = 'button'; tell.onclick = () => { tellNext = true; host.querySelector('form').requestSubmit(); tellNext = false; }; host.querySelector('.composer-foot').append(tell); }
    const wide = matchMedia('(min-width:1100px)'), place = () => (wide.matches ? document.getElementById('dz-rail') : document.getElementById('dz-under')).append(card);
    wide.addEventListener('change', place); place();
    openBox = () => { card.scrollIntoView({block: 'nearest'}); };
  }

  /* ---------- drag: a file, a link or marked text dragged over the page ---------- */
  const dragOn = on => {
    if (draft === 'A') strip.toggleAttribute('data-drag', on);
    if (draft === 'B') { if (on) openBox(); win.toggleAttribute('data-drag', on); }
    if (draft === 'C') card.toggleAttribute('data-drag', on);
  };
  const kinds = e => Array.from(e.dataTransfer?.types || []);
  const ours = e => { const k = kinds(e); return draft === 'C' ? !k.includes('Files') && (k.includes('text/uri-list') || k.includes('text/plain')) : k.includes('Files') || k.includes('text/uri-list') || k.includes('text/plain'); };  // C: the kit's own layer takes files
  let depth = 0;
  document.addEventListener('dragenter', e => { if (!ours(e)) return; e.preventDefault(); depth++; dragOn(true); });
  document.addEventListener('dragover', e => { if (ours(e)) e.preventDefault(); });
  document.addEventListener('dragleave', e => { if (!ours(e)) return; if (--depth <= 0) { depth = 0; dragOn(false); } });
  document.addEventListener('drop', e => { if (!ours(e)) return; e.preventDefault(); depth = 0; dragOn(false); openBox();
    if (e.dataTransfer.files.length) comp.add(e.dataTransfer.files); else { const t = e.dataTransfer.getData('text/uri-list') || e.dataTransfer.getData('text/plain'); if (t) addText(t); } });
  /* paste anywhere on the page (not inside another field) lands in the box */
  document.addEventListener('paste', e => { if (e.target.closest && e.target.closest('textarea, input, [contenteditable]')) return;
    const pasted = window.UI.pastedFiles ? window.UI.pastedFiles(e) : []; const text = e.clipboardData?.getData('text/plain') || '';
    if (!pasted.length && !text) return; e.preventDefault(); openBox(); if (pasted.length) comp.add(pasted); else addText(text); });

  /* ---------- Try: the draft bar's stand-ins for a real paste, pick and drag ---------- */
  const fakeFile = s => new File([new Uint8Array(s.bytes)], s.name, {type: s.type});
  const picture = async () => { try { const r = await fetch(S.picture.src); if (!r.ok) return null; return new File([await r.blob()], S.picture.name, {type: S.picture.type}); } catch { return null; } };
  const kitLayer = () => document.querySelector('body > .attachment-drop');
  const simulateDrag = hold => { if (draft === 'C') { kitLayer().hidden = false; } else dragOn(true);
    if (hold) return; setTimeout(() => { if (draft === 'C') kitLayer().hidden = true; else dragOn(false); openBox(); comp.add([fakeFile(S.pdf)]); }, 1400); };
  const tryIt = k => { if (k === 'drag') { simulateDrag(false); return; } openBox();
    if (k === 'pdf') comp.add([fakeFile(S.pdf)]); else if (k === 'big') comp.add([S.big]); else addText(S[k]); };
  bar.addEventListener('click', e => { const b = e.target.closest('[data-try]'); if (b) tryIt(b.dataset.try); });

  /* ---------- states by address, for the pictures ---------- */
  const tab = q.get('tab'); if (tab && document.getElementById('tab-' + tab)) showTab(tab);
  const st = q.get('state');
  const fill = async () => { openBox(); addText(closed ? S.teams + '\n\n' + S.link : S.mail); const pic = closed ? null : await picture(); comp.add([fakeFile(S.pdf), ...(pic ? [pic] : [])]); };
  if (st === 'filled') fill();
  if (st === 'error') { openBox(); addText(S.teams); comp.add([fakeFile(S.pdf), S.big]); }
  if (st === 'drag') simulateDrag(true);
  if (st === 'added' || st === 'told') fill().then(() => setTimeout(() => { if (st === 'told' && host.querySelector('.dz-tell')) host.querySelector('.dz-tell').click(); else host.querySelector('form').requestSubmit(); if (tab) showTab(tab); }, 600));
})();
