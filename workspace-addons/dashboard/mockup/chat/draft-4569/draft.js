// ORCH-4569 drafts A, B, C, D and the mix E: chat with your helpers. Mockup only: nothing is saved, no helper answers.
// Every screen is its own page (x-start, x-quick, x-ticket, x-space). A page's parts carry data-when="<state> ...":
// none (before the click), only (ticket made, not started), ticket (made, the helper on its first step: Undo is
// there), going (first step done: only Stop), needs and answered (B and E: the helper asks one question),
// space / space2, epic / epic2, undone, kept, added (D). After a click the page moves on by itself.
// Stop is a switch on top of the state: parts with data-run show while the helper works, parts with data-halt show
// while it is stopped ("Go on" takes it back).
// Motion: only what is NEW moves. A page that opens simply shows its chat; a message you send is answered with dots
// and words one by one; "Play again" in the draft bar (?play=1) plays the screen from the top and presses the main
// button. With "reduce motion" on (also when it is switched on in the middle), or ?still=1, everything simply shows.
// For pictures: ?done=1 opens a page right after the click, ?done=<state> any state, ?stopped=1 with the helper
// stopped, ?as=epic the proposal as an epic, ?session=survey B's panel on another helper, ?menu=1 C's three dots,
// ?closed=1 D with the chat closed, ?copyfail=1 a Copy that does not work. E's own are listed at its part below.
(() => {
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const body = document.body, draft = body.dataset.draft, params = new URLSearchParams(location.search);
const mk = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
const tok = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const ms = n => parseFloat(tok(n)) || 0;   // the master's motion tokens are in ms
const wait = t => new Promise(r => setTimeout(r, t));
const PACE = 45, THINK = 300;   // one word every 45 ms; the dots show for a third of a second
const svg = (name) => { const t = document.createElement('template'); t.innerHTML = window.icon ? window.icon(name, 16) : ''; return t.content.firstChild; };

// reduce motion is asked again whenever it changes: what still moves is finished at once
const calm = matchMedia('(prefers-reduced-motion: reduce)');
let still = calm.matches || params.has('still');
calm.addEventListener('change', () => {
  still = calm.matches || params.has('still');
  if (still) document.getAnimations().forEach(a => { try { a.finish(); } catch { a.cancel(); } });
});

// icons from the master set
$$('i[data-i]').forEach(i => { const ic = svg(i.dataset.i); if (ic) i.replaceWith(ic); else i.remove(); });

const again = (el, cls) => { el.classList.remove(cls); void el.offsetWidth; el.classList.add(cls); };
const shown = el => !!el && !el.hidden && el.getClientRects().length > 0;

// ---------- the chat follows the newest line only while you are reading there ----------
const log = $('[data-log]');
let stick = true, pinUntil = 0, pinning = false;
const nearEnd = () => log.scrollHeight - log.scrollTop - log.clientHeight < 80;
const pill = mk('button', 'btn outline sm new-pill d4569-newpill', 'New below'); pill.type = 'button'; pill.hidden = true;
if (log) {
  const down = svg('chevron-down'); if (down) pill.prepend(down);
  $('.chat-composer-area', log.parentElement)?.prepend(pill);
  log.addEventListener('scroll', () => { stick = nearEnd(); if (stick) pill.hidden = true; });
  pill.addEventListener('click', () => { toEnd(true); $('.composer-field', log.parentElement)?.focus({preventScroll: true}); });
}
function toEnd(force) {
  if (!log) return;
  if (force) { stick = true; pill.hidden = true; }
  if (stick) log.scrollTop = log.scrollHeight;
  else if (pill.hidden && !nearEnd()) { pill.hidden = false; if (!still) again(pill, 'new-pill'); }   // reading higher up: say it, do not pull
}
const follow = t => {
  pinUntil = Math.max(pinUntil, performance.now() + t);
  if (pinning || still) { toEnd(); return; }
  pinning = true;
  const tick = () => { toEnd(); if (performance.now() < pinUntil) requestAnimationFrame(tick); else pinning = false; };
  requestAnimationFrame(tick);
};

// ==================== E, round 4: the full chat ====================
// Built from master parts: answers in rich text (FileViewer.renderMd), files as result widgets with their big overlay
// (UI.result), the message box (UI.composer, layout box) with a "+" menu and a command mode, the OK card and the
// command card (UI.runCard), what a command printed (the master .term block), and the terminal (UI.term) beside the
// chat in a master pane split (UI.paneSplit), a full-screen sheet on a phone.
// For pictures: ?files=1 (files added to the box, one still uploading), ?drop=1 (files dragged over the chat),
// ?mode=command, ?typed=<command> (a command you ran), ?term=1 or ?term=own, ?open=1 (a long answer unfolded),
// e-command.html?done=running|done|failed|denied, ?viewer=<file> (the big preview open).
const isE = draft === 'e', UIm = window.UI || {};
const phone = matchMedia('(max-width: 720px)');
const b64 = s => btoa(String.fromCharCode(...new TextEncoder().encode(s)));
const SAMPLES = '../../../../../workspace/src/orch_ui/static/samples/';
const tpl = h => { const t = document.createElement('template'); t.innerHTML = h; return t.content.firstElementChild; };
const iconBtn = (cls, icon, label, attrs) => {   // static words only
  const b = mk('button', 'btn ' + cls); b.type = 'button';
  const ic = icon && svg(icon); if (ic) b.append(ic);
  if (label) b.append(mk('span', '', label));
  Object.entries(attrs || {}).forEach(([k, v]) => b.setAttribute(k, v));
  return b;
};

// ---------- answers in rich text: headings, lists, bold, links, a table, code with its language and Copy, a quote ----------
const LANG = {html: 'HTML', js: 'JavaScript', css: 'CSS', json: 'JSON', py: 'Python', sh: 'Command', bash: 'Command', text: 'Text'};
function renderMd(el) {
  const src = el.dataset.src ?? el.textContent; el.dataset.src = src;
  if (!window.FileViewer) return;
  const md = FileViewer.renderMd(src);
  const langs = [...src.matchAll(/^```(\w*)[ \t]*$/gm)].filter((m, i) => i % 2 === 0).map(m => m[1]);
  $$('pre', md).forEach((pre, i) => {
    const box = mk('div', 'd4569-code'), h = mk('div', 'd4569-code-h');
    h.append(mk('span', 'meta', LANG[langs[i]] || langs[i] || 'Code'), iconBtn('ghost xs', 'copy', 'Copy', {'data-copy-code': ''}));
    pre.before(box); box.append(h, pre); pre.tabIndex = 0; pre.setAttribute('aria-label', (LANG[langs[i]] || 'Code') + ' to copy');
  });
  $$('table', md).forEach(t => { const w = mk('div', 'd4569-tablewrap'); t.before(w); w.append(t); });
  $$('pre a', md).forEach(a => a.replaceWith(a.textContent));   // an address inside code is code, not a link
  md.normalize();
  $$('a[href]', md).forEach(a => { a.target = '_blank'; a.rel = 'noopener noreferrer'; });
  el.replaceChildren(md);
}
// a long answer you are not reading right now is folded (the master's message fold); the newest one never is
const FOLD = 420;
function unfold(el) { el.classList.remove('msg-fold', 'open'); if (el.nextElementSibling?.matches('.msg-fold-more')) el.nextElementSibling.remove(); }
function fold(el) {
  if (el.matches('.msg-fold') || el.scrollHeight <= FOLD) return;
  el.classList.add('msg-fold');
  const b = mk('button', 'msg-fold-more'), word = mk('span', '', 'Show the whole answer'); b.type = 'button'; b.setAttribute('aria-expanded', 'false');
  const mins = Math.max(1, Math.round((el.dataset.src || '').split(/\s+/).length / 200));
  b.append(word, mk('span', 'meta', mins + ' min to read'));
  b.addEventListener('click', () => {
    const open = el.classList.toggle('open'); word.textContent = open ? 'Show less' : 'Show the whole answer'; b.setAttribute('aria-expanded', String(open));
    if (!open) el.closest('article')?.scrollIntoView({block: 'nearest'});
  });
  el.after(b);
}
// written piece by piece: words in text, whole lines in code; a block shows up with its first word
async function streamMd(el) {
  unfold(el); renderMd(el);
  if (still) return;
  const units = [], texts = [], tw = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  while (tw.nextNode()) texts.push(tw.currentNode);
  texts.forEach(t => {
    if (!t.nodeValue.trim()) return;
    const f = document.createDocumentFragment(), code = !!t.parentElement.closest('pre');
    t.nodeValue.split(code ? /(?<=\n)/ : /(\s+)/).forEach(p => {
      if (!p) return;
      if (!code && /^\s+$/.test(p)) { f.append(p); return; }
      const s = mk('span', 'd4569-word d4569-off', p); units.push(s); f.append(s);
    });
    t.replaceWith(f);
  });
  $$('p, li, h2, h3, h4, h5, tr, blockquote, ul, ol, table, hr, .d4569-code, .d4569-tablewrap', el).forEach(b => b.classList.add('d4569-off'));
  el.setAttribute('aria-hidden', 'true');   // read out once, when it is whole
  const caret = mk('span', 'd4569-caret'), per = Math.max(1, Math.ceil(units.length / 120));
  for (let i = 0; i < units.length && !halted && !still; i += per) {
    const now = units.slice(i, i + per);
    now.forEach(u => { u.classList.remove('d4569-off'); for (let p = u.parentElement; p && p !== el; p = p.parentElement) p.classList.remove('d4569-off'); });
    now[now.length - 1].after(caret);
    follow(ms('--dur-base') + 60); await wait(PACE);
  }
  caret.remove(); el.removeAttribute('aria-hidden');
  if (!halted) { renderMd(el); return; }   // whole again, as it was written
  $$('.d4569-off', el).forEach(x => x.remove());   // stopped: what was written stays, as plain text again
  $$('.d4569-word', el).forEach(w => w.replaceWith(w.textContent)); el.normalize();
  el.dataset.src = el.innerText.trim();   // Copy gives what you can read
}
if (isE) $$('[data-md]').forEach(renderMd);
$$('[data-status-icon]').forEach(s => { if (UIm.statusIcon) s.replaceWith(UIm.statusIcon(s.dataset.statusIcon)); else s.remove(); });

// ---------- files in the chat: the master's result widgets; one click opens the big preview ----------
const NOTES_MD = ['# Export of the October invoices', 'The export is ready to send. Nothing needs a decision from you.', '',
  '## What I did', '- Added an **Export CSV** button to the invoices page.', '- Kept the old file name, as Anna asked.',
  '- Wrote the amounts with a point, so the accountant\'s program reads them.', '- Added a note for the support team to the help page.', '',
  '## What is in the file', 'Eight invoices from October: number, customer, amount in CHF and whether it is paid.',
  'Two invoices are still open: Velo Meier AG and Garage Frey.', '',
  '## How I checked it', '- Opened the file in a spreadsheet: 8 rows, 4 columns, no empty cells.', '- Added up the amounts: 14\'206.50, the same as on the page.',
  '- Sent the file to myself and opened it on a phone.', '',
  '## Known gaps', 'The export has no filter by customer yet. Say so if the accountant needs one.', 'Invoices from before 2026 are not in it.'].join('\n');
const CSV_OUT = 'Invoice,Customer,Amount CHF,Status\nINV-2041,Bäckerei Huber,1240.00,Paid\nINV-2042,Velo Meier AG,3980.50,Open\nINV-2043,Café Lindengarten,612.00,Paid\n'
  + 'INV-2044,Praxis Dr. Keller,2150.00,Paid\nINV-2045,Garage Frey,1890.00,Open\nINV-2046,Blumen Arnold,430.00,Paid\nINV-2047,Schreinerei Lutz,2764.00,Paid\nINV-2048,Hotel Seeblick,1140.00,Paid\n';
const CSV_IN = 'Invoice,Customer,Amount\n2041,Bäckerei Huber,1240\n2042,Velo Meier AG,3980.5\n2043,Café Lindengarten,612\n2044,Praxis Dr. Keller,2150\n2045,Garage Frey,1890\n2046,Blumen Arnold,430\n2047,Schreinerei Lutz,2764\n2048,Hotel Seeblick,1140\n';
const MAIL = 'Hello Ms Brunner,\n\nHere are the October invoices as a file for your program: eight invoices, two of them still open.\nThe one-page summary is attached as well.\n\nKind regards,\nSeverin';
const WORDS = 'Please keep the old file name, and add a note for the support team.';
const FILES = {
  'in-csv': {type: 'table', name: 'invoices-october.csv', meta: 'Table · 3 columns · 8 rows', text: CSV_IN, numeric: [2], download: SAMPLES + 'sample-responses.csv', size: 'sm'},
  'in-voice': {type: 'audio', name: 'voice-note-anna.wav', meta: 'Audio · 0:01', duration: '0:01', src: SAMPLES + 'sample-tone.wav', transcript: WORDS, download: SAMPLES + 'sample-tone.wav', size: 'sm'},
  picture: {type: 'picture', name: 'invoices-page.png', meta: 'Picture · 680 × 380', width: 680, height: 380, src: SAMPLES + 'sample-poster.svg', alt: 'The October invoices page with the new Export CSV button',
    href: SAMPLES + 'sample-poster.svg', download: SAMPLES + 'sample-poster.svg', size: 'sm'},
  video: {type: 'video', name: 'export-walkthrough.webm', meta: 'Video · 0:02', duration: '0:02', src: SAMPLES + 'sample-clip.webm', poster: SAMPLES + 'sample-poster.svg', download: SAMPLES + 'sample-clip.webm', size: 'lg'},
  audio: {type: 'audio', name: 'voice-note-anna.wav', meta: 'Audio · 0:01', duration: '0:01', src: SAMPLES + 'sample-tone.wav', transcript: WORDS, download: SAMPLES + 'sample-tone.wav', size: 'lg'},
  pdf: {type: 'pdf', name: 'october-summary.pdf', meta: 'PDF · 1 page', pages: 1, src: SAMPLES + 'sample-summary.pdf', href: SAMPLES + 'sample-summary.pdf', download: SAMPLES + 'sample-summary.pdf', size: 'sm'},
  csv: {type: 'table', name: 'invoices-october-export.csv', meta: 'Table · 4 columns · 8 rows', text: CSV_OUT, numeric: [2], download: SAMPLES + 'sample-responses.csv', size: 'lg'},
  txt: {type: 'text', name: 'mail-to-accountant.txt', meta: 'Text · 7 lines', text: MAIL, download: SAMPLES + 'sample-message.txt', size: 'lg'},
  md: {type: 'md', name: 'export-notes.md', meta: 'Document · 21 lines', text: NOTES_MD, download: SAMPLES + 'sample-notes.md', size: 'lg', span: true, fold: true}
};
const chatFiles = () => $$('.d4569-previews').flatMap(h => h.dataset.files.split(' ')).map(id => FILES[id]).filter(Boolean);
function drawPreviews(host, state) {
  if (!UIm.result) return;
  const list = chatFiles();
  host.replaceChildren(...host.dataset.files.split(' ').filter(id => FILES[id]).map(id => {
    const it = FILES[id], card = UIm.result(state ? {...it, state} : it, {size: it.size, list, index: list.indexOf(it)});
    card.dataset.file = id; if (it.span) card.classList.add('d4569-span');
    if (it.fold && !state) {   // a long document: about twelve lines, then Show all
      const b = $('.result-body', card), more = mk('button', 'msg-fold-more'), word = mk('span', '', 'Show all'); more.type = 'button'; more.setAttribute('aria-expanded', 'false');
      b.classList.add('msg-fold'); more.append(word, mk('span', 'meta', it.meta.split(' · ').pop()));
      more.addEventListener('click', () => { const on = b.classList.toggle('open'); word.textContent = on ? 'Show less' : 'Show all'; more.setAttribute('aria-expanded', String(on)); });
      b.after(more);
    }
    return card;
  }));
}
// a preview that is new shows the master's loading look first, then the file
async function loadPreviews(host) {
  host.classList.remove('d4569-hold');
  if (still) { drawPreviews(host); return; }
  drawPreviews(host, 'loading'); again(host, 'd4569-fade'); follow(ms('--dur-settle') + 60);
  await wait(500);
  drawPreviews(host); again(host, 'd4569-fade'); follow(ms('--dur-settle') + 60);
}
$$('.d4569-previews').forEach(h => drawPreviews(h));
if (log && window.ResizeObserver) {   // a picture that arrives late makes the chat longer: who reads at the end stays at the end
  const grow = new ResizeObserver(() => { if (stick) toEnd(true); });
  $$('.d4569-previews').forEach(h => grow.observe(h));
}

// ---------- what a command printed: a compact terminal block in the chat (the master .term), the last 8 lines ----------
const CWD = '~/work/website';
const RUN_TEST = {cmd: 'npm run test:form -- --page pricing --to support@example.org', secs: 3, lines: [
  '> website@2.4.0 test:form', '> node scripts/test-form.js --page pricing --to support@example.org', '',
  'Opening https://example.org/pricing', 'Filling the form as "Test customer"', 'Pressing Send',
  '✔ The form answered: "Thank you, we got your message."', 'Waiting for the message in the support inbox',
  '✔ The message arrived after 2.1 s', '', '1 test passed']};
const RUN_FAIL = {cmd: RUN_TEST.cmd, secs: 31, exit: 1, lines: [...RUN_TEST.lines.slice(0, 8), '✖ No message arrived in the support inbox within 30 s', '', '1 test failed']};
const RUNS = {
  'orch ticket list': {secs: 1, lines: ['ORCH-612  Working  Fix the contact form on the pricing page', 'ORCH-12   Review   Plan the autumn newsletter', 'ORCH-14   Waiting  Price list for the partners', '', '3 tickets']},
  'git status': {secs: 1, lines: ['On branch fix/contact-form', 'Changes not staged for commit:', '  modified:   forms/contact.js', '', 'no changes added to commit']}
};
function termBlock(o) {
  const el = mk('div', 'term run-out d4569-out'), h = mk('div', 'term-h'), b = mk('div', 'term-b d4569-out-b'), f = mk('div', 'd4569-out-f');
  const right = mk('span', 'run-right'), state = mk('span', 'd4569-out-state');
  const all = iconBtn('ghost xs', '', 'Show all', {'aria-expanded': 'false'}), retry = iconBtn('outline xs', 'refresh', 'Try again');
  el.setAttribute('role', 'group'); el.setAttribute('aria-label', 'What the command printed');
  right.setAttribute('role', 'status'); state.setAttribute('role', 'status');
  h.append(mk('span', '', 'In ' + (o.cwd || CWD)), right);
  b.tabIndex = 0; b.setAttribute('aria-label', 'Output of ' + o.cmd); b.append(mk('div', 'c', '$ ' + o.cmd));
  all.hidden = retry.hidden = true;
  f.append(state, retry, mk('span', 'grow'), all, iconBtn('ghost xs', 'terminal', 'Open terminal', {'data-term-open': ''}));
  el.append(h, b, f);
  let n = 1;
  const label = () => { const on = el.classList.contains('open'); all.firstChild.textContent = on ? 'Show the last 8 lines' : 'Show all ' + n + ' lines'; all.setAttribute('aria-expanded', String(on)); };
  const tail = () => { all.hidden = n <= 8; label(); if (!el.classList.contains('open')) b.scrollTop = b.scrollHeight; };
  const add = (text, move) => {
    const d = mk('div', /^✔/.test(text) ? 'ok' : /^✖/.test(text) ? 'd4569-bad' : '', text || ' ');
    if (move && !still) d.classList.add('d4569-fade');
    b.append(d); n++; tail();
  };
  all.addEventListener('click', () => { el.classList.toggle('open'); tail(); toEnd(); });
  const set = s => {
    el.dataset.state = s; right.replaceChildren(); state.replaceChildren(); retry.hidden = s !== 'failed';
    if (s === 'running') right.append(mk('span', 'spinner'), mk('span', '', 'Running'));
    else if (s === 'done') { const c = svg('check'); if (c) state.append(c); state.append(mk('span', '', 'Done in ' + o.secs + ' s')); }
    else if (s === 'failed') state.append(mk('span', '', 'Failed, exit ' + o.exit));
    else state.append(mk('span', '', 'Stopped.'));
  };
  const finish = upTo => { o.lines.slice(0, upTo || o.lines.length).forEach(l => add(l)); set(upTo ? 'running' : o.exit ? 'failed' : 'done'); requestAnimationFrame(tail); };
  const run = async () => {
    set('running'); if (!still) again(el, 'd4569-grow');
    for (const l of o.lines) {
      if (!still) await wait(l && !l.startsWith('>') ? 280 : 90);
      if (halted) { set('stopped'); return 'stopped'; }
      add(l, true); follow(ms('--dur-base') + 60);
    }
    set(o.exit ? 'failed' : 'done'); toEnd();
    return el.dataset.state;
  };
  return {el, run, finish, set, retry, body: b};
}

// ---------- the message box: the master's composer, a "+" menu, Make a ticket, Send or Stop, a command mode ----------
// (a preview: a file you add is read by the browser at once, so the upload is slowed down here to show its progress)
const boxRoot = isE && $('[data-ebox]');
let box = null, mode = 'chat', editing = null, setMode = () => {}, stopEdit = () => {}, startEdit = () => {};
const holdUpload = params.get('files') ? 'offer-acme.pdf' : '';
if (boxRoot && UIm.composer) {
  const Real = window.FileReader;
  window.FileReader = class {
    constructor() { this.r = new Real(); }
    abort() { this.dead = true; }
    readAsDataURL(file) {
      const r = this.r;
      r.onerror = () => this.onerror && this.onerror();
      r.onload = async () => {
        this.result = r.result;
        const hold = file.name === holdUpload;
        if (!still || hold) for (let p = 18; p < 100 && !this.dead; p += 22) {
          if (this.onprogress) this.onprogress({lengthComputable: true, loaded: p, total: 100});
          if (hold && p >= 60) return;
          await wait(170);
        }
        if (!this.dead && this.onload) this.onload();
      };
      r.readAsDataURL(file);
    }
  };
  const words = boxRoot.dataset.placeholder;
  box = UIm.composer(boxRoot, {layout: 'box', interrupt: false, enterSends: true, sendLabel: 'Send', attachLabel: 'Add files', label: words, placeholder: words,
    hint: 'Enter sends · Shift+Enter starts a new line', emptyError: 'Write a message first.', dropTarget: boxRoot.closest('.chat-main') || boxRoot, dropLabel: 'Drop files to add them',
    accept: ['png', 'jpg', 'jpeg', 'webp', 'svg', 'pdf', 'txt', 'md', 'csv', 'docx', 'xlsx', 'wav', 'mp3', 'm4a', 'webm', 'mp4'], onSend: m => sendE(m)});
  const form = $('form', boxRoot), foot = $('.composer-foot', boxRoot), attach = $('[data-attach]', boxRoot), send = $('[type=submit]', boxRoot), label = $('label', boxRoot);
  form.dataset.esend = '';
  attach.hidden = true;   // Add files is the first line of the + menu
  const plus = tpl('<details class="menu d4569-menu d4569-plus"><summary class="btn ghost icon sm" aria-label="Add files, make a ticket or run a command"></summary>'
    + '<div class="menu-pop" role="menu"><button type="button" class="menu-item" role="menuitem" data-plus="files"><span>Add files</span></button>'
    + '<button type="button" class="menu-item" role="menuitem" data-plus="ticket"><span>Make a ticket</span></button>'
    + '<button type="button" class="menu-item" role="menuitem" data-plus="command"><span>Run a command</span></button></div></details>');
  $('summary', plus).append(svg('plus'));
  ['clip', 'ticket', 'terminal'].forEach((n, i) => $$('.menu-item', plus)[i].prepend(svg(n)));
  const ticket = iconBtn('ghost sm d4569-tbtn', 'ticket', 'Make a ticket');
  if (boxRoot.dataset.ticket === 'preview') { ticket.setAttribute('data-preview', ''); ticket.dataset.when = 'none undone kept'; } else ticket.dataset.go = 'e-ticket.html';
  const stop = iconBtn('outline sm', 'stop', 'Stop', {'data-stop-stream': ''}); stop.hidden = true;
  foot.prepend(plus, ticket); send.before(stop);
  // the field sits in a wrap, so a "$" can stand before a command; a line above it says what the box does right now
  const wrap = mk('div', 'd4569-fieldwrap'), prompt = mk('span', 'd4569-prompt', '$'); prompt.setAttribute('aria-hidden', 'true');
  box.field.before(wrap); wrap.append(prompt, box.field);
  const note = mk('p', 'meta d4569-boxline'), noteText = mk('span', 'grow'), noteBtn = iconBtn('ghost xs', '', ' '); note.hidden = true; note.append(noteText, noteBtn); wrap.before(note);
  const say_ = (text, btn, run) => { note.hidden = !text; noteText.textContent = text || ''; noteBtn.firstChild.textContent = btn || ''; noteBtn.onclick = run || null; };
  setMode = m => {
    mode = m; boxRoot.dataset.mode = m;
    const cmd = m === 'command', w = cmd ? 'Type a command' : words;
    send.textContent = cmd ? 'Run' : 'Send'; box.field.placeholder = cmd ? 'Type a command, for example: orch ticket list' : words; label.textContent = w;
    box.field.spellcheck = !cmd; ticket.classList.toggle('d4569-hold', cmd);
    if (cmd) { stopEdit(); say_(phone.matches ? 'A command: Run starts it.' : 'A command: Enter runs it. Esc goes back to the chat.', 'Back to the chat', () => setMode('chat')); } else say_('');
    box.field.focus({preventScroll: true});
  };
  startEdit = m => {
    if (mode === 'command') setMode('chat');
    $$('.d4569-editing').forEach(x => x.classList.remove('d4569-editing'));
    editing = m; m.classList.add('d4569-editing');
    box.field.value = $('.d4569-text', m).textContent; box.field.dispatchEvent(new Event('input'));
    say_('You are changing your message. Send puts it in place of the old one and of the answers after it.', 'Cancel', () => { box.field.value = ''; box.field.dispatchEvent(new Event('input')); stopEdit(); box.field.focus(); });
    box.field.focus(); box.field.setSelectionRange(box.field.value.length, box.field.value.length);
  };
  stopEdit = () => { if (!editing) return; editing.classList.remove('d4569-editing'); editing = null; if (mode !== 'command') say_(''); };
  plus.addEventListener('click', e => {
    const it = e.target.closest('[data-plus]'); if (!it) return;
    plus.open = false;
    if (it.dataset.plus === 'files') attach.click();
    else if (it.dataset.plus === 'ticket') ticket.click();
    else setMode('command');
  });
  box.field.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || (mode !== 'command' && !editing)) return;
    e.preventDefault(); e.stopPropagation();
    if (mode === 'command') setMode('chat'); else noteBtn.click();
  });
  if (params.get('mode') === 'command') { setMode('command'); box.field.value = 'orch ticket list'; box.field.dispatchEvent(new Event('input')); }
  if (params.get('drop')) { const d = $('.attachment-drop'); if (d) d.hidden = false; }
  if (params.get('files')) {   // three files in the box: a picture, a table, and one still on its way
    const c = document.createElement('canvas'), g = c.getContext('2d'), col = n => tok(n) || 'gray'; c.width = 160; c.height = 128;
    g.fillStyle = col('--surface-2'); g.fillRect(0, 0, 160, 128); g.fillStyle = col('--border-strong'); [20, 48, 76].forEach(y => g.fillRect(16, y, 128, 18));
    g.fillStyle = col('--danger'); g.fillRect(16, 104, 96, 8);
    c.toBlob(blob => box.add([new File([blob], 'contact-form-error.png', {type: 'image/png'}), new File([CSV_IN], 'invoices-october.csv', {type: 'text/csv'}),
      new File([new Uint8Array(1258291)], 'offer-acme.pdf', {type: 'application/pdf'})]));
    box.field.value = 'Here are the picture of the error and the two files.'; box.field.dispatchEvent(new Event('input'));
  }
}
// a message you send, an answer of the helper: the same parts the pages have
const mactRow = mine => {
  const r = tpl('<div class="d4569-row d4569-mact"><button type="button" class="btn ghost icon sm d4569-mact-more" aria-label="More for this message" aria-expanded="false" data-mact></button><span class="d4569-mact-b"></span></div>');
  r.firstChild.append(svg('more'));
  r.lastChild.append(iconBtn('ghost sm', 'copy', 'Copy', {'data-say': ''}), mine ? iconBtn('ghost sm', 'pencil', 'Edit and send again', {'data-edit': ''}) : iconBtn('ghost sm', 'refresh', 'Try again', {'data-again': ''}));
  return r;
};
const eMine = (text, files, cmd) => {
  const a = mk('article', 'thread-line msg-row mine d4569-mine'), col = mk('div', 'd4569-col d4569-col-r'), bub = mk('div', 'msg-bubble');
  bub.append(mk('div', 'thread-line-text d4569-text' + (cmd ? ' d4569-cmdtext' : ''), text), mk('span', 'msg-time', clock())); col.append(bub);
  if (files && files.length) {
    const row = mk('span', 'd4569-files');
    files.forEach(f => { const c = mk('span', 'chip outline', f.name); c.prepend(svg(/^image\//.test(f.type) ? 'image' : 'file')); row.append(c); });
    col.append(row);
  }
  col.append(mactRow(true)); a.append(col);
  return a;
};
const eAnswer = md => {
  const a = mk('article', 'd4569-answer'), w = mk('div', 'thread-line-text chat-message-text d4569-text d4569-md', md);
  a.setAttribute('data-msg', ''); w.setAttribute('data-md', ''); a.append(w, mactRow(false)); renderMd(w);
  return a;
};
// a command you typed: it shows as your message, what it printed comes under it
function runTyped(cmd, move) {
  if (!log) { location.href = 'e-quick.html?typed=' + encodeURIComponent(cmd); return; }
  const m = eMine(cmd, null, true), a = mk('article', 'd4569-answer d4569-ran');
  const b = termBlock({cmd, secs: 1, lines: ['This is a preview: the command did not really run.'], ...RUNS[cmd.trim()]});
  a.append(b.el); if (move && !still) m.classList.add('d4569-rise');
  log.append(m, a); toEnd(true);
  if (move) { halted = false; busy(true); b.run().then(() => { busy(false); toEnd(); }); } else b.finish();
}
async function sendE(message) {
  const text = message.text.trim();
  if (mode === 'command') {
    if (!text) return {ok: false, text: 'Type a command first.'};
    if (busyCount > 0) return {ok: false, text: 'Something is still running. Press Stop first, or wait a moment.'};
    runTyped(text, true); return {ok: true};
  }
  if (boxRoot.dataset.go) { location.href = boxRoot.dataset.go; return {ok: true}; }
  if (busyCount > 0) return {ok: false, text: 'The helper is still answering. Press Stop first, or wait a moment.'};
  halted = false;
  if (editing) {   // the changed message takes the place of the old one and of what came after it
    const gone = []; for (let n = editing; n; n = n.nextElementSibling) gone.push(n);
    gone.forEach(n => n.remove()); stopEdit();
  }
  const m = eMine(text, message.files); if (!still) m.classList.add('d4569-rise');
  const a = eAnswer('This is a preview, so **no helper answers here**. The numbers in the bar on top show what happens next.');
  log.append(m, a); toEnd(true); follow(ms('--dur-settle') + 60); say([a]);   // you sent it, so you are taken to it
  return {ok: true};
}

// ---------- a command the helper needs: the master OK card, then what it printed; a sign-in is the master command card ----------
const cmdParts = $$('[data-cmd]');
let failNext = params.get('done') === 'failed';
async function cmdShow(s, move) {
  const anim = move && !still; body.dataset.cmd = s;   // move: you clicked; anim: and motion is on
  const fresh = [], slot = $('[data-out=test]');
  cmdParts.forEach(el => { const on = el.dataset.cmd.split(' ').includes(s); if (on && el.hidden) fresh.push(el); el.hidden = !on; });
  const block = o => { const b = termBlock(o); slot.replaceChildren(b.el); b.retry.addEventListener('click', () => { failNext = false; cmdShow('running', true); }); return b; };
  if (termUI) termPaint();
  if (s === 'running') {
    const b = block(failNext ? RUN_FAIL : RUN_TEST); failNext = false;
    if (!move) { b.finish(6); toEnd(true); return; }   // opened in the middle of it: a picture of it running
    toEnd(true); b.body.focus({preventScroll: true}); halted = false; busy(true);
    const end = await b.run(); busy(false);
    if (end !== 'stopped') cmdShow(end, true);
    return;
  }
  if ((s === 'done' || s === 'failed') && slot && slot.firstChild?.dataset.state !== s) block(s === 'failed' ? RUN_FAIL : RUN_TEST).finish();
  if (move) {
    const answers = fresh.filter(el => el.matches('[data-msg]'));
    if (anim) fresh.filter(el => !answers.includes(el) && el !== slot).forEach(el => again(el, 'd4569-slide'));
    follow(ms('--dur-slow') + 80);
    if (answers.length) say(answers);
    if (s === 'denied') $('.composer-field')?.focus({preventScroll: true});
    else if (s === 'failed') slot.querySelector('button:not([hidden])')?.focus({preventScroll: true});
  }
  markLatest(); toEnd(move ? undefined : true);
}
$$('[data-runcard]').forEach(h => {
  if (!UIm.runCard) return;
  h.append(UIm.runCard({no_label: 'Not now', ok_label: 'I signed in', run: {command: 'gh auth login', cwd: CWD, class: 'copy', changes: '', undo: ''}},
    {primary: true, no: async () => ({ok: true}), show: () => openTerm(null, 'own'),
      typeIn: async cmd => { typedCmd = cmd; openTerm(null, 'own'); return {ok: true, terminal: 't_chat'}; }}));
});

// ---------- the terminal: beside the chat with a line to drag (the master's pane split), the whole screen on a phone ----------
const ESC = '\x1b[';
const SCREEN_ASK = [ESC + '1m⏺ ' + ESC + '0mI changed the address the contact form sends to.', '  ' + ESC + '32m✔' + ESC + '0m forms/contact.js ' + ESC + '2m(1 line)' + ESC + '0m',
  '  ' + ESC + '32m✔' + ESC + '0m 2 tests of the form pass ' + ESC + '2m(38 ms)' + ESC + '0m', '',
  ESC + '33m⏺ ' + ESC + '0mNext: one test message from the pricing page.', '', '  npm run test:form -- --page pricing', '      --to support@example.org', '',
  '  Run this command?', '  ' + ESC + '7m 1 ' + ESC + '0m Yes, once     2  No', ''].join('\r\n');
const SCREEN_DONE = [ESC + '1m⏺ ' + ESC + '0mI changed the address the contact form sends to.', '  ' + ESC + '32m✔' + ESC + '0m forms/contact.js ' + ESC + '2m(1 line)' + ESC + '0m', '',
  ESC + '2m$ npm run test:form -- --page pricing' + ESC + '0m', '  Opening https://example.org/pricing', '  Pressing Send',
  '  ' + ESC + '32m✔' + ESC + '0m The form answered', '  ' + ESC + '32m✔' + ESC + '0m The message arrived after 2.1 s', '  1 test passed', '',
  ESC + '33m⏺ ' + ESC + '0mNext: put the fix online. Please sign in first.', '', ESC + '7m> ' + ESC + '0m'].join('\r\n');
let termUI = null, termKind = '', split = null, sheet = null, termFrom = null, typedCmd = '';
function termPaint() {
  if (!termUI) return;
  const own = termKind === 'own', data = own ? ESC + '2m' + CWD + ESC + '0m $ ' + typedCmd : body.dataset.cmd === 'done' ? SCREEN_DONE : SCREEN_ASK;
  termUI.screen({cols: 52, rows: own ? 6 : 14, data: b64(data)});
}
function termWord() { $$('.d4569-headmore [data-term-open] span').forEach(x => { x.textContent = body.dataset.term === 'open' ? 'Close terminal' : 'Open terminal'; }); }
function openTerm(from, kind) {
  kind = kind || 'helper';
  if (!UIm.term || !$('.chat-main')) return;
  if (body.dataset.term === 'open') { if (termKind === kind) { termPaint(); return; } closeTerm(); }
  termFrom = from || document.activeElement; termKind = kind;
  const inMenu = termFrom?.closest?.('details.d4569-menu .menu-pop');   // a line of a menu: the menu closes, its button gets the focus back
  if (inMenu) termFrom = inMenu.closest('details').querySelector('summary');
  $$('details.d4569-menu[open]').forEach(d => { d.open = false; });
  const own = kind === 'own', name = own ? 'Your terminal' : 'Terminal', sub = own ? CWD : 'Helper · ORCH-612';
  termUI = UIm.term({label: own ? 'your terminal' : 'ORCH-612', plain: own, onInput: async () => ({ok: true}), onSize: () => {}});
  termUI.hello({typing_allowed: true});
  if (phone.matches) {   // the whole screen, with one way back
    sheet = mk('dialog', 'd4569-sheet ui-bottom-close'); sheet.setAttribute('aria-label', name);
    const h = mk('div', 'd4569-sheet-h');
    h.append(iconBtn('ghost sm', 'chevron-left', 'Back to chat', {'data-term-close': ''}), mk('strong', '', name), mk('span', 'meta truncate', sub));
    sheet.append(h, termUI.el); body.append(sheet);
    sheet.addEventListener('close', () => closeTerm(true));
    sheet.showModal();
  } else {
    const main = $('.chat-main'), head = mk('div', 'd4569-term-h'), pane = mk('div', 'd4569-term-b'), top = log ? log.scrollTop : 0, was = stick;
    const ic = svg('terminal'); if (ic) head.append(ic);
    head.append(mk('strong', '', name), mk('span', 'meta truncate', sub), mk('span', 'grow'), iconBtn('ghost icon sm', 'x', '', {'data-term-close': '', 'aria-label': 'Close terminal'}));
    pane.append(termUI.el);
    split = UIm.paneSplit({label: 'Chat and terminal', sizes: [0.56, 0.44], panes: [{el: main, label: 'Chat'}, {el: pane, head, label: name}]});
    $('.chat-page').append(split.el);
    if (log) { stick = was; if (was) toEnd(true); else log.scrollTop = top; }
    if (!still) again(split.el.lastElementChild, 'd4569-panel-in');
  }
  body.dataset.term = 'open'; termWord();
  requestAnimationFrame(() => { termPaint(); if (!sheet) $('[data-term-close]')?.focus({preventScroll: true}); });
}
function closeTerm(bySheet) {
  if (body.dataset.term !== 'open') return;
  body.dataset.term = 'closed'; delete body.dataset.list;
  if (sheet) { const s = sheet; sheet = null; if (!bySheet) s.close(); s.remove(); }
  if (split) {
    const main = $('.chat-main'), top = log ? log.scrollTop : 0, was = stick;
    split.el.replaceWith(main); split = null;
    if (log) { stick = was; if (was) toEnd(true); else log.scrollTop = top; }
  }
  try { termUI.dispose(); } catch { /* already gone */ }
  termUI = null; termWord();
  [termFrom, $('.d4569-headmore > summary'), $('.composer-field')].find(shown)?.focus({preventScroll: true});
}
phone.addEventListener('change', () => closeTerm());

// ---------- clicks in E: the actions on a message, Copy on code, the OK card, the terminal ----------
function markLatest() {   // the newest answer keeps its actions in view; the others show them on hover or focus
  if (!isE || !log) return;
  $$('[data-latest]', log).forEach(x => x.removeAttribute('data-latest'));
  $$('.chat-log > [data-msg]').filter(shown).pop()?.setAttribute('data-latest', '');
}
const flash = (b, ok) => {
  const word = $('span', b), old = word.textContent; if (b.dataset.busy) return;
  b.dataset.busy = '1'; word.textContent = ok ? 'Copied' : 'Could not copy'; b.classList.add(ok ? 'd4569-copied' : 'd4569-copyfail');
  setTimeout(() => { word.textContent = old; b.classList.remove('d4569-copied', 'd4569-copyfail'); delete b.dataset.busy; }, 1500);
};
if (isE) document.addEventListener('click', e => {
  const t = e.target, hit = s => t.closest(s);
  let b;
  if ((b = hit('[data-mact]'))) {
    const on = b.getAttribute('aria-expanded') !== 'true'; b.setAttribute('aria-expanded', String(on));
    if (on) $('.d4569-mact-b button', b.parentElement)?.focus();
  } else if ((b = hit('[data-edit]'))) { if (box) startEdit(b.closest('.d4569-mine')); }
  else if ((b = hit('[data-again]'))) {
    const a = b.closest('[data-msg]'); if (busyCount > 0 || !a) return;
    $$('.d4569-stopped', a).forEach(x => x.remove()); halted = false; say([a]);
  } else if ((b = hit('[data-copy-code]'))) { const code = $('pre', b.closest('.d4569-code')).textContent; copy(code, b).then(() => flash(b, true), () => flash(b, false)); }
  else if ((b = hit('[data-ok-allow]'))) cmdShow('running', true);
  else if ((b = hit('[data-ok-deny]'))) cmdShow('denied', true);
  else if ((b = hit('[data-term-close]'))) closeTerm();
  else if ((b = hit('[data-term-open]'))) { if (body.dataset.term === 'open' && b.closest('.d4569-headmore')) closeTerm(); else openTerm(b.closest('.d4569-headmore') ? null : b); }
  else if ((b = hit('[data-list-unfold]'))) {
    body.dataset.list = 'shown';
    // with the list back there is less room: the terminal keeps its width, the chat gives (the line's own arrow keys)
    const line = $('.pane-divider');
    for (let i = 0; line && i < 6 && +line.getAttribute('aria-valuenow') > 42; i++) line.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowLeft', bubbles: true}));
    requestAnimationFrame(() => { if (termUI) termPaint(); });
    $('.chat-search')?.focus();
  }
});
// the header gets its line once the chat is scrolled
if (isE && log) { const hd = $('.d4569-head'), mark = () => hd.toggleAttribute('data-scrolled', log.scrollTop > 4); log.addEventListener('scroll', mark); requestAnimationFrame(mark); }
// first look of an E page
if (isE && cmdParts.length) cmdShow(params.get('done') || 'ask', false);
if (isE && log && !params.get('play') && !params.has('open')) $$('.chat-log > [data-msg] > .d4569-md').slice(0, -1).forEach(fold);
if (isE) requestAnimationFrame(() => {
  const typed = params.get('typed'); if (typed && log) runTyped(typed, false);
  if (body.dataset.screen === 'terminal' || params.get('term')) { if (params.get('term') === 'own') typedCmd = 'gh auth login'; openTerm($('.d4569-headmore > summary'), params.get('term') === 'own' ? 'own' : 'helper'); }
  const view = params.get('viewer'); if (view) $('[data-file="' + view + '"] :is(.result-open, [aria-label^="Open a big preview"])')?.click();
  markLatest(); toEnd(true);
});
// ==================== end of E, round 4 ====================

// ---------- motion pieces: transform and opacity only, the place of everything is final from the first frame ----------
const grow = el => { if (still) return Promise.resolve(); again(el, 'd4569-grow'); follow(ms('--dur-slow') + 60); return wait(ms('--dur-slow')); };
// a progress bar fills from where the last one stood (scaleX, no width)
const fill = (span, from) => {
  if (still) return;
  const to = span.style.getPropertyValue('--f');
  span.style.setProperty('--f', from); void span.offsetWidth; span.style.setProperty('--f', to);
};

// Send turns into Stop while the helper thinks and writes; the chat says "busy" so the answer is read out once
let busyCount = 0, halted = false;
const busy = on => {
  busyCount = Math.max(0, busyCount + (on ? 1 : -1));
  log?.setAttribute('aria-busy', String(busyCount > 0));
  $$('form[data-send], form[data-esend]').forEach(f => {
    const stop = $('[data-stop-stream]', f), send = $('[type=submit]', f), had = document.activeElement === stop;
    send.hidden = busyCount > 0; stop.hidden = busyCount === 0;
    if (had && stop.hidden) $('.composer-field', f).focus({preventScroll: true});   // a hidden button never keeps the focus
  });
};
$$('[data-stop-stream]').forEach(b => b.addEventListener('click', () => { halted = true; }));

// the answer is written word by word, a soft cursor marks the end; a reader hears it once, when it is whole
const stream = async el => {
  if (el.hasAttribute('data-md')) return streamMd(el);   // E: rich text
  const text = el.dataset.full ?? el.textContent; el.dataset.full = text;
  if (still) { el.textContent = text; return; }
  const inner = mk('span', 'd4569-stream'), caret = mk('span', 'd4569-caret'); inner.setAttribute('aria-hidden', 'true');
  el.textContent = ''; el.append(inner); inner.append(caret);
  for (const part of text.split(/(\s+)/)) {
    if (halted || still) break;
    if (!part) continue;
    if (/^\s+$/.test(part)) { caret.before(part); continue; }
    caret.before(mk('span', 'd4569-word', part));
    follow(ms('--dur-base') + 60);
    await wait(PACE);
  }
  caret.remove();
  el.textContent = halted ? inner.textContent : text;
};

// everything in an answer that is not its words: cards, button rows, lines
const extrasOf = (el, words) => {
  const after = n => { const o = []; for (let x = n.nextElementSibling; x; x = x.nextElementSibling) o.push(x); return o; };
  const bubble = words.closest('.msg-bubble');
  return [...after(words), ...(bubble ? after(bubble) : [])].filter(x => !x.matches('.msg-time'));
};
const CARD = '.d4569-preview, .d4569-suggest, .chat-ticket, .d4569-prompts';
const enterOne = async el => {
  el.classList.remove('d4569-hold');
  if (el.hidden) return;
  if (el.matches('.d4569-previews')) { await loadPreviews(el); return; }
  if (el.matches('.d4569-ask')) { el.classList.add('needs-in', 'needs-pulse'); follow(ms('--dur-slow') * 2); await wait(still ? 0 : ms('--dur-slow')); }
  else if (el.matches(CARD)) await grow(el);
  else { if (!still) again(el, 'd4569-fade'); follow(ms('--dur-settle') + 60); }
};
// one answer: dots, then the words, then (never while the words are written) what belongs under them
const reply = async el => {
  const words = $('.d4569-text', el);
  if (!words) { await enterOne(el); return; }
  if (words.matches('.msg-fold')) unfold(words);
  const extras = extrasOf(el, words);
  extras.forEach(x => x.classList.add('d4569-hold'));
  el.classList.remove('d4569-hold');
  if (!still) {
    const text = words.textContent; words.dataset.full = text;
    const dots = mk('span', 'd4569-dots'); dots.setAttribute('aria-hidden', 'true');
    dots.append(mk('i'), mk('i'), mk('i')); words.textContent = ''; words.append(dots);
    again(el, 'd4569-fade'); follow(ms('--dur-settle') + 60);
    for (let t = 0; t < THINK && !halted && !still; t += 100) await wait(100);
  }
  await stream(words);
  if (halted) {
    const p = mk('p', 'meta d4569-stopped', 'Stopped.'); extras.filter(x => x.hidden || x.matches('.d4569-row, .d4569-under')).forEach(x => x.classList.remove('d4569-hold'));
    words.after(p); toEnd(); return;
  }
  for (const x of extras) await enterOne(x);
};
// answers are written one after the other
let chain = Promise.resolve();
const say = els => {
  els.forEach(el => el.classList.add('d4569-hold'));
  busy(true);
  chain = chain.then(async () => {
    for (const el of els) {
      if (halted) {   // stopped: what was still to come stays away, later states of the page still work
        if (el.matches('.d4569-attach')) { el.classList.remove('d4569-hold'); [...el.children].filter(k => !k.hidden).forEach(k => k.classList.add('d4569-hold')); }
        continue;
      }
      if (el.matches('[data-msg]')) await reply(el);
      else if (el.matches('.d4569-attach')) { el.classList.remove('d4569-hold'); const kids = [...el.children]; kids.forEach(k => k.classList.add('d4569-hold')); for (const k of kids) await enterOne(k); }
      else await enterOne(el);
    }
    busy(false); toEnd(); markLatest();
  });
  return chain;
};

// ---------- the states of a page ----------
let state = 'none', stopped = false, later, auto = false;
const NEXT = {ticket: 'going', space: 'space2', epic: 'epic2'};
if (draft === 'b' || draft === 'e') NEXT.going = 'needs';   // these two show the helper's question
const zone = el => el.closest('.chat-composer-area, .d4569-live, .chat-log') || body;
const parts = () => $$('[data-when], [data-run], [data-halt]');
const wanted = el => (!el.dataset.when || el.dataset.when.split(' ').includes(state))
  && !(stopped && el.hasAttribute('data-run')) && !(!stopped && el.hasAttribute('data-halt'));
const proposal = () => $$('.d4569-suggest, .d4569-preview').find(c => (c.dataset.when || '').split(' ').includes('none') && shown(c));
const titleOf = c => $('.chat-ticket-title, .d4569-space-h, .d4569-preview-t', c);
// a control that goes away never keeps the focus: it moves to what took its place, else to the result line, else the box
const refocus = was => {
  if (!was || was === body || shown(was) || !was.closest('.d4569')) return;
  const near = was.closest('.d4569-status, .d4569-acts, .d4569-made, .d4569-ask, article');
  const to = [...(near ? $$('button, a[href]', near) : []), ...$$('.d4569-made button'), ...$$('.composer-field')].find(shown);
  to?.focus({preventScroll: !stick});
};

const show = (s, move) => {
  move = move && !still;
  const all = parts(), before = new Set(all.filter(el => !el.hidden)), was = document.activeElement;
  // the proposal turns into the made card: remember where its title stood
  const from = move && proposal(), first = from && titleOf(from) && {y: titleOf(from).getBoundingClientRect().top - from.getBoundingClientRect().top};
  state = s; body.dataset.made = s; body.dataset.stopped = stopped ? '1' : '0'; clearTimeout(later);
  all.forEach(el => { el.hidden = !wanted(el); });
  if (move) enter(all.filter(el => !el.hidden && !before.has(el)), [...before].filter(el => el.hidden), first);
  toEnd(); refocus(was); markLatest();
  // the helper works on: once its first step is done, Undo is gone and only Stop is left
  if (auto && !stopped && NEXT[s]) later = setTimeout(() => show(NEXT[s], true), s === 'going' ? 4000 : 5000);
};
function enter(fresh, gone, first) {
  const top = fresh.filter(el => !fresh.some(o => o !== el && o.contains(el)));
  const answers = [];
  const hadStatus = gone.some(el => el.matches('.d4569-status'));
  const oldBar = z => { const g = gone.map(el => zone(el) === z && $('.progress > span', el)).find(Boolean); return g ? g.style.getPropertyValue('--f') : '0'; };
  let morphed = false;
  top.forEach(el => {
    $$('.progress > span', el).forEach(sp => fill(sp, oldBar(zone(el))));
    if (el.closest('.chat-list, .d4569-head, .chat-thread-head')) again(el, 'row-new');   // the chip in the list of chats
    else if (el.matches('[data-msg]')) answers.push(el);
    else if (el.matches('.d4569-attach')) answers.push(el);
    else if (el.matches('.d4569-ask')) answers.push(el);   // the question comes after the helper's words
    else if (el.matches('.chat-ticket, .d4569-preview') && first && !morphed && titleOf(el)) { morphed = true; morph(el, first); }
    else if (el.matches(CARD)) grow(el);
    else if (el.matches('.d4569-status')) { if (hadStatus) again($('[data-working-text]', el), 'd4569-tick'); else again(el, 'd4569-slide'); }
    else if (el.matches('span, button, .chip')) again(el, 'd4569-tick');   // a step count, a word or a button changes in place
    else again(el, 'd4569-slide');
  });
  follow(ms('--dur-slow') + 80);
  if (answers.length) say(answers);
}
// the made card stands where the proposal stood: its title slides from its old place (measured once), the rest fades
// in, the ticket key pops in. Nothing changes size while it moves.
function morph(el, first) {
  const title = titleOf(el), dy = first.y - (title.getBoundingClientRect().top - el.getBoundingClientRect().top);
  title.animate([{transform: 'translateY(' + dy + 'px)'}, {transform: 'none'}], {duration: ms('--dur-settle'), easing: tok('--ease-move')});
  again(el, 'd4569-morph');
}
const make = async (kind) => {
  halted = false; auto = true; stopped = false;
  const card = !still && proposal();
  if (card) { card.classList.add('d4569-leaving'); await wait(ms('--dur-fast')); card.classList.remove('d4569-leaving'); }   // its fields fade away
  show(kind, true);
  $$('.d4569-made [data-undo]').find(shown)?.focus({preventScroll: !stick});   // the next thing you may want is right there
};
$$('[data-undone]').forEach(l => { l.textContent = $('[data-undo]')?.dataset.undo || ''; });
// the answer you gave is kept: the line under the question and the helper's next step say it
const answer = b => {
  body.dataset.answer = b.dataset.answer;
  $$('[data-answer-text]').forEach(x => { x.textContent = b.dataset.answer; });
  $$('[data-answer-step]:not(button)').forEach(x => { x.textContent = b.dataset.answerStep; });
};
const hasStates = !!$('[data-when]');
if (hasStates) { const d = params.get('done'); stopped = params.has('stopped'); show(!d ? 'none' : d === '1' ? body.dataset.default || 'none' : d, false); }
document.addEventListener('click', e => {
  const b = e.target.closest('[data-make], [data-undo], [data-keep], [data-stop], [data-resume], [data-preview]'); if (!b) return;
  $$('details.d4569-menu[open]').forEach(d => { d.open = false; });
  if (b.dataset.make) { if (b.dataset.answer) answer(b); make(b.dataset.make); }
  else if (b.hasAttribute('data-undo')) { auto = false; stopped = false; $$('[data-undone]').forEach(l => { l.textContent = b.dataset.undo; }); show('undone', true); }
  else if (b.hasAttribute('data-stop')) { auto = false; stopped = true; show(state, true); }      // Stop really stops: line, card and chip say so
  else if (b.hasAttribute('data-resume')) { auto = true; stopped = false; show(state, true); }
  else if (b.hasAttribute('data-preview')) preview();
  else { auto = false; show('kept', true); }
});
// every way to make a ticket opens the same filled-in card; nothing is made before its own button is pressed
function preview() {
  if (state !== 'none' && state !== 'undone') show('none', true);
  const card = proposal(); if (!card) return;
  card.classList.remove('d4569-hold');
  card.scrollIntoView({block: 'nearest', behavior: still ? 'auto' : 'smooth'});
  if (!still) again(card, 'status-change');
  $('.btn.primary', card)?.focus({preventScroll: true});
}
// "An epic" under Make it bigger: the same proposal, with the epic as the first button
if (params.get('as') === 'epic') {
  const sp = $('[data-when~=none] [data-make=space]'), ep = $('[data-when~=none] [data-make=epic]');
  if (sp && ep) {
    ep.className = 'btn primary sm'; sp.className = 'btn outline sm'; sp.before(ep);
    sp.textContent = sp.textContent.replace('Make space', 'A space'); ep.textContent = ep.textContent.replace('One epic', 'Make epic');
    const sub = $('.d4569-space-h .meta', ep.closest('article')); if (sub) sub.textContent = sub.textContent.replace('A space with', 'An epic with').replace('tickets', 'sub-tickets');
  }
}
// on a phone the steps of a proposal are folded, so its title and its buttons are seen together
if (matchMedia('(max-width: 720px)').matches) $$('.d4569-will[open]').forEach(d => { d.open = false; });

// ---------- starters, links on buttons, Copy ----------
$$('button[data-go]').forEach(b => b.addEventListener('click', () => { location.href = b.dataset.go; }));
$$('[data-fill]').forEach(b => b.addEventListener('click', () => {
  const box = $('.composer-field'); if (!box) return;
  box.value = b.lastChild.textContent.trim(); box.dispatchEvent(new Event('input')); box.focus();
}));
// Copy says "Copied" with a check for a moment, or "Could not copy" when the browser refuses
const copy = async (text, back) => {
  if (params.has('copyfail')) throw new Error('refused');
  try { await navigator.clipboard.writeText(text); return; } catch { /* no clipboard here: try the old way */ }
  const t = mk('textarea', 'sr-only'); t.value = text; t.readOnly = true; body.append(t); t.select();
  let ok = false; try { ok = document.execCommand('copy'); } catch { ok = false; }
  t.remove(); back.focus({preventScroll: true});
  if (!ok) throw new Error('refused');
};
document.addEventListener('click', e => {   // Copy copies the text as it was written
  const b = e.target.closest('[data-say]'); if (!b || b.dataset.busy) return;
  b.dataset.busy = '1';
  const word = $('span', b), old = $('svg', b), check = svg('check');
  const from = $('.d4569-text', b.closest('[data-msg], .mine')), text = from?.dataset.src ?? from?.textContent ?? '';
  const done = ok => {
    word.textContent = ok ? 'Copied' : 'Could not copy'; b.classList.add(ok ? 'd4569-copied' : 'd4569-copyfail');
    if (ok && old && check) { old.replaceWith(check); if (!still) again(check, 'd4569-pop'); }
    setTimeout(() => {
      word.textContent = 'Copy'; b.classList.remove('d4569-copied', 'd4569-copyfail'); delete b.dataset.busy;
      if (check.isConnected && old) check.replaceWith(old);
      const m = b.closest('details'); if (m) m.open = false;
    }, 1500);
  };
  copy(text, b).then(() => done(true), () => done(false));
});

// ---------- the message box: Enter sends, Shift+Enter starts a new line ----------
const clock = () => new Date().toTimeString().slice(0, 5);
const line = (text, mine) => {
  let a;
  if (draft === 'c') {
    a = mk('article', 'thread-line chat-message' + (mine ? ' chat-out' : ''));
    const av = mk('span', 'avatar chat-avatar ' + (mine ? 'd4569-me' : 'chat-helper-pic'), mine ? 'S' : 'H'); av.setAttribute('aria-hidden', 'true');
    const b = mk('div', 'thread-line-body'), h = mk('div', 'thread-line-head', mine ? 'You' : 'Helper'); h.append(mk('span', 'meta', clock()));
    b.append(h, mk('div', 'thread-line-text chat-message-text d4569-text', text)); a.append(av, b);
  } else if ((draft === 'a' || draft === 'e') && !mine) { a = mk('article', 'd4569-answer'); a.append(mk('div', 'thread-line-text d4569-text', text)); }
  else {
    a = mk('article', 'thread-line msg-row' + (mine ? ' mine' : ' d4569-msg')); const bub = mk('div', 'msg-bubble');
    if (!mine) { const av = mk('span', 'avatar helper', 'H'); av.setAttribute('aria-hidden', 'true'); a.append(av); bub.append(mk('div', 'msg-from', 'Helper')); }
    bub.append(mk('div', 'thread-line-text d4569-text', text), mk('span', 'msg-time', clock())); a.append(bub);
  }
  if (!mine) a.setAttribute('data-msg', '');
  return a;
};
$$('form[data-send]').forEach(form => {
  const box = $('textarea', form), send = $('[type=submit]', form);
  const dim = () => { send.disabled = !box.value.trim(); };   // Send is dimmed while the box is empty
  box.addEventListener('input', dim); dim();
  box.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!send.hidden) form.requestSubmit(); } });
  form.addEventListener('submit', e => {
    e.preventDefault();
    const text = box.value.trim(); if (!text) { box.focus(); return; }
    if (form.dataset.go) { location.href = form.dataset.go; return; }
    halted = false;
    box.value = ''; dim(); box.focus({preventScroll: true});   // the box clears, its height stays, you can type on
    const m = line(text, true); if (!still) m.classList.add('d4569-rise'); log.append(m);
    const a = line('This is a preview, so no helper answers here. The numbers in the bar on top show what happens next.', false);
    log.append(a); toEnd(true); follow(ms('--dur-settle') + 60); say([a]);   // you sent it, so you are taken to it
  });
});
// E: the helper did not answer
$$('[data-retry]').forEach(b => b.addEventListener('click', () => {
  const a = $('[data-retry-answer]'); b.closest('[data-error]').remove(); a.hidden = false; halted = false;
  $('.composer-field')?.focus({preventScroll: true}); say([a]);
}));
// E offline: a message that waits can still be changed or taken away
const pending = edit => {
  const m = $('[data-pending]'), box = $('.composer-field'); if (!m) return;
  if (edit) { box.value = $('.d4569-text', m).textContent; box.dispatchEvent(new Event('input')); }
  m.remove(); $('[data-pending-line]')?.remove();
  const t = $('[data-offline-text]'); if (t) t.textContent = edit ? 'You are offline. Your message is back in the box.' : 'You are offline. Nothing is waiting to be sent.';
  box.focus();
};
$('[data-pending-edit]')?.addEventListener('click', () => pending(true));
$('[data-pending-remove]')?.addEventListener('click', () => pending(false));

// ---------- menus close on a click elsewhere and on Escape ----------
const menus = $$('details.d4569-menu');
document.addEventListener('click', e => menus.forEach(m => { if (m.open && !m.contains(e.target)) m.open = false; }));
if (params.get('menu')) { const m = $('[data-demo-menu]'); if (m) m.open = true; }

// ---------- A, C and E on a phone: the list of chats or the open chat ----------
$$('[data-list-toggle]').forEach(b => b.addEventListener('click', () => {
  const f = $('.chat-frame'); f.classList.toggle('chat-thread-open'); f.classList.toggle('chat-list-open');
}));

// ---------- who answers: the picker in the chat header ----------
$$('[data-who-pick]').forEach(b => b.addEventListener('click', () => {
  const m = b.closest('details');
  $$('[data-who-pick]', m).forEach(x => x.setAttribute('aria-checked', String(x === b)));
  $('[data-who]', m).textContent = b.textContent.trim(); m.open = false; $('summary', m).focus();
}));

// ---------- B: the helpers in the Live panel ----------
const session = id => {
  $$('[data-session-view]').forEach(v => { v.hidden = v.dataset.sessionView !== id; if (!v.hidden && !still) again(v, 'd4569-fade'); });
  $$('.d4569-strip [data-session]').forEach(b => { const on = b.dataset.session === id; b.classList.toggle('sel', on); b.setAttribute('aria-selected', String(on)); });
};
$$('[data-session]').forEach(b => b.addEventListener('click', () => session(b.dataset.session)));
if (params.get('session')) session(params.get('session'));

// ---------- D: the Chat button opens the chat ----------
// On a wide screen the chat stands beside the page and the page is narrower. On a smaller screen and on the phone it
// lies over the page like the master's side panel: the page keeps its size under a scrim and cannot be reached,
// focus stays in the chat, Escape closes it and focus goes back to the Chat button. (The draft bar on top is not part
// of the product, so it is left alone; that is why this is not the browser's own modal dialog.)
const side = matchMedia('(min-width: 1520px)');
const drawerEl = $('.d4569-drawer'), under = $('.d4569-under-page');
const over = () => body.dataset.drawer === 'open' && !side.matches;
function layer() {
  const on = over();
  under.inert = on; body.dataset.over = on ? '1' : '0';
  drawerEl.setAttribute('role', on ? 'dialog' : 'complementary');
  if (on) drawerEl.setAttribute('aria-modal', 'true'); else drawerEl.removeAttribute('aria-modal');
}
function drawer(open) {
  body.dataset.drawer = open ? 'open' : 'closed'; layer();
  if (open) { if (!still) again(drawerEl, 'd4569-drawer-in'); $('.composer-field', drawerEl).focus(); } else $('[data-drawer-open]').focus();
}
if (draft === 'd') {
  body.dataset.drawer = params.get('closed') ? 'closed' : 'open'; layer();
  $('[data-drawer-open]').addEventListener('click', () => drawer(true));
  $('[data-drawer-close]').addEventListener('click', () => drawer(false));
  side.addEventListener('change', layer);
  document.addEventListener('keydown', e => {   // focus stays inside the chat while it lies over the page
    if (e.key !== 'Tab' || !over()) return;
    const f = $$('button, a[href], textarea, summary', drawerEl).filter(n => !n.disabled && shown(n)), a = document.activeElement;
    if (!drawerEl.contains(a)) { e.preventDefault(); f[0].focus(); }
    else if (e.shiftKey && a === f[0]) { e.preventDefault(); f[f.length - 1].focus(); }
    else if (!e.shiftKey && a === f[f.length - 1]) { e.preventDefault(); f[0].focus(); }
  });
}
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  const open = menus.find(m => m.open);
  if (open) { open.open = false; $('summary', open).focus(); }
  else if (draft === 'd' && body.dataset.drawer === 'open' && (over() || drawerEl.contains(document.activeElement))) drawer(false);
});

// ---------- a page simply shows its chat; "Play again" plays it from the top and presses the main button ----------
$('[data-replay]')?.addEventListener('click', () => { if (location.search === '?play=1') location.reload(); else location.search = '?play=1'; });
toEnd(true);
const play = async () => {
  const kids = [...log.children], i = kids.map(k => k.matches('.mine, .chat-out')).lastIndexOf(true);
  if (i < 0) return;
  const rest = kids.slice(i + 1).filter(k => !k.hidden && !k.matches('[data-error], .msg-state'));
  if (!rest.length) return;
  again(kids[i], 'd4569-rise'); toEnd(true);
  rest.forEach(p => p.classList.add('d4569-hold'));
  await wait(ms('--dur-settle') + 150);
  await say(rest);
  if (!halted) {   // the demo presses the main button by itself
    const b = $$('.chat-log .btn.primary[data-make], .chat-log .btn.suggested[data-make], .chat-log [data-ok-allow]').find(shown);
    if (!b) return;
    await wait(900); b.classList.add('d4569-press'); await wait(180); b.classList.remove('d4569-press'); b.click();
  }
};
if (!still && log && params.get('play')) play();
// an explicit first entry: the start of a new chat, and the overview
const hello = !still && !params.has('done') && $('.d4569-hero, .d4569-hello-b, .d4569-hello-d, .d4569-index-b');
if (hello) again(hello, 'page-enter');
})();
