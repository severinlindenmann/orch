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
// (rounds 4 and 5.) Built from master parts: answers in rich text (FileViewer.renderMd), files as result widgets with
// their big overlay (UI.result), the message box (UI.composer, layout box) with a "+" menu and a command mode, the OK
// card, what a command printed (the master .term block), and the terminal (UI.term) beside the chat in a master pane
// split (UI.paneSplit), a full-screen sheet on a phone.
// For pictures: ?files=1 (files added to the box: one uploading, one that failed), ?drop=1 (files dragged over the
// chat), ?mode=command, ?typed=<command> (a command you ran), ?term=1 or ?term=own (the sign-in), ?viewer=<file> (the
// big preview open), e-command.html?done=running|done|failed|stopped|denied, ?first=1 (no chats yet), ?q=<words> (a
// search in the list of chats), ?list=1 (the list over the chat while the terminal is open).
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
// An answer always shows in full, like in the chats people know. Nothing folds it.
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
// Written piece by piece: words in text, whole lines in code. The whole answer is laid out from the first frame and
// its pieces only become visible (opacity), so nothing moves while it is written. A long answer starts at its top.
async function streamMd(el) {
  renderMd(el);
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
  const art = el.closest('article');
  if (log && art && art.offsetHeight > log.clientHeight - 80) { stick = false; log.scrollTop = Math.max(0, art.offsetTop - 12); } else toEnd();
  const caret = mk('span', 'd4569-caret'), per = Math.max(1, Math.ceil(units.length / 120));
  for (let i = 0; i < units.length && !cur.dead && !still; i += per) {
    const now = units.slice(i, i + per);
    now.forEach(u => { u.classList.remove('d4569-off'); for (let p = u.parentElement; p && p !== el; p = p.parentElement) p.classList.remove('d4569-off'); });
    now[now.length - 1].after(caret);
    await wait(PACE);
  }
  caret.remove(); el.removeAttribute('aria-hidden');
  if (!cur.dead) { renderMd(el); return; }   // whole again, as it was written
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
const INVOICES = [['INV-2041', 'Bäckerei Huber', '1240.00', 'Paid', '03'], ['INV-2042', 'Velo Meier AG', '3980.50', 'Open', '06'], ['INV-2043', 'Café Lindengarten', '612.00', 'Paid', '09'],
  ['INV-2044', 'Praxis Dr. Keller', '2150.00', 'Paid', '13'], ['INV-2045', 'Garage Frey', '1890.00', 'Open', '16'], ['INV-2046', 'Blumen Arnold', '430.00', 'Paid', '21'],
  ['INV-2047', 'Schreinerei Lutz', '2764.00', 'Paid', '24'], ['INV-2048', 'Hotel Seeblick', '1140.00', 'Paid', '29']];
const CSV_OUT = 'Invoice,Customer,Amount CHF,Status\n' + INVOICES.map(r => r.slice(0, 4).join(',')).join('\n') + '\n';
const CSV_IN = 'Invoice,Customer,Amount\n' + INVOICES.map(r => [r[0].slice(4), r[1], String(+r[2])].join(',')).join('\n') + '\n';
const MAIL = 'Hello Ms Brunner,\n\nHere are the October invoices as a file for your program: eight invoices, two of them still open.\nThe one-page summary is attached as well.\n\nKind regards,\nSeverin';
const WORDS = 'Please keep the old file name, and add a note for the support team.';
const CHECK_TXT = ['Check of the October export', 'Every invoice in the file against the invoices page.', '',
  ...INVOICES.flatMap(r => [r[0] + '  ' + r[1], '  amount ' + r[2] + ' is the same as on the page', '  status ' + r[3] + ' is the same as on the page', '  date ' + r[4] + ' October 2026 lies in October', '']),
  '8 invoices checked, 0 differences', 'Sum 14206.50, the same as on the page'].join('\n');
const linesOf = t => t.replace(/\n$/, '').split('\n').length;
const FOLD_AT = 40, FOLD_SHOWS = 12;   // only a very long file is folded, and always between two lines
const FILES = {
  'in-csv': {type: 'table', name: 'invoices-october.csv', meta: 'Table · 3 columns · 8 rows', text: CSV_IN, numeric: [2], download: '#', w: 'sm'},
  'in-voice': {type: 'audio', name: 'voice-note-anna.wav', meta: 'Audio · 0:01', duration: '0:01', src: SAMPLES + 'sample-tone.wav', transcript: WORDS, download: SAMPLES + 'sample-tone.wav', w: 'sm'},
  picture: {type: 'picture', name: 'invoices-page.svg', meta: 'Picture · 680 × 380', width: 680, height: 380, src: SAMPLES + 'sample-poster.svg', alt: 'The October invoices page with the new Export CSV button',
    href: SAMPLES + 'sample-poster.svg', download: SAMPLES + 'sample-poster.svg', w: 'sm'},
  video: {type: 'video', name: 'export-walkthrough.webm', meta: 'Video · 0:02', duration: '0:02', src: SAMPLES + 'sample-clip.webm', poster: SAMPLES + 'sample-poster.svg', download: SAMPLES + 'sample-clip.webm', w: 'lg'},
  audio: {type: 'audio', name: 'voice-note-anna.wav', meta: 'Audio · 0:01', duration: '0:01', src: SAMPLES + 'sample-tone.wav', transcript: WORDS, download: SAMPLES + 'sample-tone.wav', w: 'lg'},
  pdf: {type: 'pdf', name: 'october-summary.pdf', meta: 'PDF · 1 page', pages: 1, src: SAMPLES + 'sample-summary.pdf', href: SAMPLES + 'sample-summary.pdf', download: SAMPLES + 'sample-summary.pdf', w: 'sm'},
  csv: {type: 'table', name: 'invoices-october-export.csv', meta: 'Table · 4 columns · 8 rows', text: CSV_OUT, numeric: [2], download: '#', w: 'lg'},
  txt: {type: 'text', name: 'mail-to-accountant.txt', meta: 'Text · 7 lines', text: MAIL, download: '#', w: 'lg'},
  md: {type: 'md', name: 'export-notes.md', meta: 'Document · ' + linesOf(NOTES_MD) + ' lines', text: NOTES_MD, download: '#', w: 'lg', span: true},
  log: {type: 'text', name: 'export-check.txt', meta: 'Text · ' + linesOf(CHECK_TXT) + ' lines', text: CHECK_TXT, download: '#', w: 'lg', span: true}
};
const itemsOf = host => host._items || (host.dataset.files || '').split(' ').map(id => FILES[id]).filter(Boolean);
const chatFiles = () => $$('.d4569-previews').flatMap(itemsOf);
// a download gives exactly what is shown: a text, a table or a document is handed over as the shown text itself
const textUrls = new Map();
const exact = (root, it) => {
  if (!it) return;
  $$('a[download]', root).forEach(a => {
    if (typeof it.text === 'string') { if (!textUrls.has(it)) textUrls.set(it, URL.createObjectURL(new Blob([it.text], {type: 'text/plain'}))); a.href = textUrls.get(it); }
    a.setAttribute('download', it.name);
  });
};
// a video shows its poster, with Play and the time under the frame (nothing lies over the picture)
const clockOf = s => Math.floor(s / 60) + ':' + String(Math.floor(s % 60)).padStart(2, '0');
function ownControls(v, it) {
  if (v.dataset.own) return; v.dataset.own = '1';
  const src = v.getAttribute('src'); v.removeAttribute('src'); v.controls = false; v.preload = 'none'; v.src = src; v.tabIndex = -1;
  const total = (it && it.duration) || '0:00';
  const row = mk('div', 'd4569-vrow'), play = iconBtn('outline sm', 'play', 'Play', {'data-vplay': ''}), time = mk('span', 'meta', '0:00 / ' + total), seek = mk('input', 'd4569-vseek');
  seek.type = 'range'; seek.min = '0'; seek.max = '100'; seek.value = '0'; seek.setAttribute('aria-label', 'Place in the video');
  row.setAttribute('role', 'group'); row.setAttribute('aria-label', 'Play ' + ((it && it.name) || 'the video'));
  const word = on => { play.lastChild.textContent = on ? 'Pause' : 'Play'; const ic = svg(on ? 'pause' : 'play'); if (ic) play.firstChild.replaceWith(ic); };
  const toggle = () => { if (v.paused) { word(true); v.play().catch(() => word(false)); } else v.pause(); };
  play.addEventListener('click', toggle); v.addEventListener('click', toggle);
  v.addEventListener('play', () => word(true)); v.addEventListener('pause', () => word(false)); v.addEventListener('ended', () => word(false));
  v.addEventListener('timeupdate', () => { time.textContent = clockOf(v.currentTime) + ' / ' + (v.duration ? clockOf(v.duration) : total); if (v.duration) seek.value = String(Math.round(v.currentTime / v.duration * 100)); });
  seek.addEventListener('input', () => { if (v.duration) v.currentTime = v.duration * seek.value / 100; });
  row.append(play, seek, time); v.after(row);
}
const kindIcon = (root, it, sel) => {   // a document wears the icon of a file with lines, not a pencil
  if (!it || it.type !== 'md') return;
  const old = $(sel, root), ic = svg('text'); if (old && ic && !old.dataset.swapped) { ic.dataset.swapped = '1'; ic.setAttribute('class', old.getAttribute('class') || ''); old.replaceWith(ic); }
};
function drawPreviews(host, state) {
  if (!UIm.result) return;
  const list = chatFiles(), open = host._open || (host._open = new Set());
  host.replaceChildren(...itemsOf(host).map(it => {
    const long = typeof it.text === 'string' && /^(text|md|code)$/.test(it.type) && linesOf(it.text) >= FOLD_AT, cut = long && !open.has(it) && !state;
    const shown = cut ? {...it, text: it.text.split('\n').slice(0, FOLD_SHOWS).join('\n')} : it;
    const card = UIm.result(state ? {...shown, state} : shown, {size: it.w, list, index: list.indexOf(it), onOpen: () => UIm.resultOverlay(list, list.indexOf(it), {})});
    card.dataset.file = Object.keys(FILES).find(k => FILES[k] === it) || it.name; if (it.span) card.classList.add('d4569-span');
    exact(card, it); kindIcon(card, it, '.result-head > svg'); $$('video', card).forEach(v => ownControls(v, it));
    if (long && !state) {   // what is not shown is not in the page, so nothing hidden can be reached with the keyboard
      const more = iconBtn('ghost sm d4569-showall', '', cut ? 'Show all' : 'Show less', {'aria-expanded': String(!cut)});
      more.addEventListener('click', () => { if (cut) open.add(it); else open.delete(it); drawPreviews(host); $('[data-file="' + card.dataset.file + '"] .d4569-showall', host)?.focus({preventScroll: true}); });
      $('.result-body', card).after(more);
    }
    return card;
  }));
}
// a preview that is new: the loading look shows only while a picture is really still on its way
async function loadPreviews(host) {
  host.classList.remove('d4569-hold');
  const need = itemsOf(host).map(it => it.type === 'picture' ? it.src : it.poster).filter(Boolean);
  let here = false;
  const ready = Promise.all(need.map(s => new Promise(r => { const im = new Image(); im.onload = im.onerror = r; im.src = s; }))).then(() => { here = true; });
  await Promise.race([ready, wait(120)]);
  if (!here) { drawPreviews(host, 'loading'); follow(ms('--dur-settle') + 60); await ready; }
  drawPreviews(host); if (!still) again(host, 'd4569-fade'); follow(ms('--dur-settle') + 60);
}
$$('.d4569-previews').forEach(h => drawPreviews(h));
const growWatch = log && window.ResizeObserver ? new ResizeObserver(() => { if (stick) toEnd(true); }) : null;   // a picture that arrives late: who reads at the end stays at the end
if (growWatch) $$('.d4569-previews').forEach(h => growWatch.observe(h));
// the big preview (the master's overlay): a click beside it closes it too; its downloads, icon and video get the same care
if (isE) new MutationObserver(recs => recs.forEach(r => r.addedNodes.forEach(d => {
  if (!(d instanceof HTMLElement) || !d.matches('dialog.result-overlay')) return;
  d.addEventListener('click', e => { if (e.target === d) d.close(); });
  const main = $('.result-ov-body', d);
  const care = () => { const it = chatFiles().find(x => x.name === $('.result-ov-title', d).textContent); exact(d, it); kindIcon(d, it, '.result-ov-icon > svg'); $$('video', d).forEach(v => ownControls(v, it)); };
  new MutationObserver(care).observe(main, {childList: true}); care();
}))).observe(body, {childList: true});

// ---------- what a command printed: a compact terminal block in the chat (the master .term), the last 8 lines ----------
// Every command is its own run: what it printed, how far it is, who asked for it. "Open terminal" under a block opens
// the terminal of that run, and the terminal shows the same state as the chat.
const CWD = '~/work/website';
const RUN_TEST = {cmd: 'npm run test:form -- --page pricing --to support@example.org', secs: 3, retry: 'Send the test again', lines: [
  '> website@2.4.0 test:form', '> node scripts/test-form.js --page pricing --to support@example.org', '',
  'Opening https://example.org/pricing', 'Filling the form as "Test customer"', 'Pressing Send',
  '✔ The form answered: "Thank you, we got your message."', 'Waiting for the message in the support inbox',
  '✔ The message arrived after 2.1 s', '', '1 test passed']};
const RUN_FAIL = {cmd: RUN_TEST.cmd, secs: 31, exit: 1, failed: 'No message arrived within 30 seconds', retry: 'Send another test',
  lines: [...RUN_TEST.lines.slice(0, 8), '✖ No message arrived in the support inbox within 30 s', '', '1 test failed']};
const RUNS = {
  'orch ticket list': {secs: 1, lines: ['ORCH-612  Working  Fix the contact form on the pricing page', 'ORCH-12   Review   Plan the autumn newsletter', 'ORCH-14   Waiting  Price list for the partners', '', '3 tickets']},
  'git status': {secs: 1, lines: ['On branch fix/contact-form', 'Changes not staged for commit:', '  modified:   forms/contact.js', '', 'no changes added to commit']}
};
const HELP = {who: 'helper', cmd: RUN_TEST.cmd, cwd: CWD, lines: [], state: 'ask'};   // the command the helper asks for
function termBlock(o, R) {
  R = R || {who: 'you', cmd: o.cmd, cwd: o.cwd || CWD};
  R.lines = []; R.state = 'running'; R.cmd = o.cmd;
  const el = mk('div', 'term run-out d4569-out'), h = mk('div', 'term-h'), b = mk('div', 'term-b d4569-out-b'), f = mk('div', 'd4569-out-f');
  const right = mk('span', 'run-right'), state = mk('span', 'd4569-out-state');
  const all = iconBtn('ghost xs', '', 'Show all', {'aria-expanded': 'false'}), count = mk('span', 'meta'), retry = iconBtn('outline xs', 'refresh', o.retry || 'Run it again', {'data-out-retry': ''});
  const term = iconBtn('ghost xs', 'terminal', 'Open terminal', {'data-term-run': ''});
  el.setAttribute('role', 'group'); el.setAttribute('aria-label', 'What the command printed');
  right.setAttribute('role', 'status'); state.setAttribute('role', 'status');
  h.append(mk('span', '', 'In ' + (R.cwd || CWD)), right);
  b.tabIndex = 0; b.setAttribute('aria-label', 'Output of ' + o.cmd); b.append(mk('div', 'c', '$ ' + o.cmd));
  all.append(count); all.hidden = retry.hidden = true;
  f.append(state, retry, mk('span', 'grow'), all, term);
  el.append(h, b, f); el._run = R;
  let n = 1;
  const tail = () => {
    const on = el.classList.contains('open');
    all.hidden = n <= 8; all.firstChild.textContent = on ? 'Show less' : 'Show all'; count.textContent = n + ' lines'; all.setAttribute('aria-expanded', String(on));
    if (!on) b.scrollTop = b.scrollHeight;
  };
  const add = (text, move) => {
    const d = mk('div', /^✔/.test(text) ? 'ok' : /^✖/.test(text) ? 'd4569-bad' : '', text || ' ');
    if (move && !still) d.classList.add('d4569-fade');
    b.append(d); n++; R.lines.push(text); tail(); termSync(R);
  };
  all.addEventListener('click', () => { el.classList.toggle('open'); tail(); toEnd(); });
  term.addEventListener('click', () => openTerm(term, R));
  const set = s => {
    el.dataset.state = s; R.state = s; right.replaceChildren(); state.replaceChildren(); retry.hidden = s !== 'failed' && s !== 'stopped';
    if (s === 'running') right.append(mk('span', 'spinner'), mk('span', '', 'Running'));
    else if (s === 'done') { const c = svg('check'); if (c) state.append(c); state.append(mk('span', '', 'Done in ' + o.secs + ' s')); }
    else if (s === 'failed') state.append(mk('span', '', o.failed || 'It did not work'));   // plain words; the exit number is in the lines above
    else state.append(mk('span', '', 'Stopped'));
    termSync(R);
  };
  const finish = (upTo, as) => { o.lines.slice(0, upTo || o.lines.length).forEach(l => add(l)); set(as || (upTo ? 'running' : o.exit ? 'failed' : 'done')); requestAnimationFrame(tail); };
  const run = async () => {
    const op = newOp('command');
    try {
      set('running'); if (!still) again(el, 'd4569-grow');
      for (const l of o.lines) {
        if (!still) await wait(l && !l.startsWith('>') ? 280 : 90);
        if (op.dead) { set('stopped'); return 'stopped'; }
        add(l, true); follow(ms('--dur-base') + 60);
      }
      set(o.exit ? 'failed' : 'done'); toEnd();
      return el.dataset.state;
    } finally { ops.delete(op); }
  };
  return {el, run, finish, set, retry, body: b, R};
}

// ---------- the message box: the master's composer, a "+" menu, Send or Stop, a command mode ----------
// (a preview: a file you add is read by the browser at once, so the upload is slowed down here to show its progress;
// with reduce motion it is not)
const boxRoot = isE && $('[data-ebox]');
let box = null, mode = 'chat', editing = null, setMode = () => {}, stopEdit = () => {}, startEdit = () => {};
const holdUpload = params.get('files') ? 'offer-acme.pdf' : '', failUpload = params.get('files') ? 'scan-of-receipt.jpg' : '', failedOnce = new Set();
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
        if (file.name === failUpload && !failedOnce.has(file.name)) { failedOnce.add(file.name); if (this.onerror) this.onerror(); return; }   // one file that does not make it, to show Try again
        const hold = file.name === holdUpload;
        for (let p = 18; p < 100 && !this.dead && (hold || !still); p += 22) {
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
  if (phone.matches) box.field.rows = 1;   // an empty box is one line high on a phone
  const plus = tpl('<details class="menu d4569-menu d4569-plus"><summary class="btn ghost icon sm" aria-label="Add files, make a ticket or run a command"></summary>'
    + '<div class="menu-pop" role="menu"><button type="button" class="menu-item" role="menuitem" data-plus="files"><span>Add files</span></button>'
    + '<button type="button" class="menu-item" role="menuitem" data-plus="ticket"><span>Make a ticket</span></button>'
    + '<button type="button" class="menu-item" role="menuitem" data-plus="command"><span>Run a command</span></button></div></details>');
  $('summary', plus).append(svg('plus'));
  ['clip', 'ticket', 'terminal'].forEach((n, i) => $$('.menu-item', plus)[i].prepend(svg(n)));
  // Make a ticket is in one place, the + menu. It opens the same filled-in card as before; once the ticket is made it is gone.
  if (boxRoot.dataset.ticket === 'preview') $('[data-plus=ticket]', plus).dataset.when = 'none undone kept';
  const stop = iconBtn('outline sm', 'stop', 'Stop', {'data-stop-stream': ''}); stop.hidden = true;
  foot.prepend(plus); send.before(stop);
  // a file that could not be added: the master's chip says so and has Try again; here that button gets the look of a button
  const tray = $('.staged-files', boxRoot);
  if (tray) new MutationObserver(() => $$('.attachment-tile > button:not(.btn)', tray).forEach(b => { b.className = 'btn outline xs d4569-retry'; b.closest('.attachment-tile').classList.add('d4569-failed'); }))
    .observe(tray, {childList: true, subtree: true});
  // the field sits in a wrap, so a "$" can stand before a command; a line above it says what the box does right now
  const wrap = mk('div', 'd4569-fieldwrap'), prompt = mk('span', 'd4569-prompt', '$'); prompt.setAttribute('aria-hidden', 'true');
  box.field.before(wrap); wrap.append(prompt, box.field);
  const note = mk('p', 'meta d4569-boxline'), noteText = mk('span', 'grow'), noteBtn = iconBtn('ghost xs', '', ' '); note.hidden = true; note.append(noteText, noteBtn); wrap.before(note);
  const say_ = (text, btn, run) => { note.hidden = !text; noteText.textContent = text || ''; noteBtn.firstChild.textContent = btn || ''; noteBtn.onclick = run || null; };
  const put = v => { box.field.value = v; box.field.dispatchEvent(new Event('input')); };
  const drafts = {chat: '', command: ''};   // each mode keeps its own text: what you wrote to the helper never turns into a command
  setMode = m => {
    if (m !== mode) { drafts[mode] = box.field.value; mode = m; put(drafts[m]); }
    boxRoot.dataset.mode = m;
    const cmd = m === 'command', w = cmd ? 'Type a command' : words;
    send.textContent = cmd ? 'Run' : 'Send'; box.field.placeholder = cmd ? 'Type a command, for example: orch ticket list' : words; label.textContent = w;
    box.field.spellcheck = !cmd;
    if (cmd) { stopEdit(); say_('Runs in ' + CWD + (phone.matches ? '' : ' · Enter runs it'), 'Back to the chat', () => setMode('chat')); } else say_('');
    box.field.focus({preventScroll: true});
  };
  startEdit = m => {
    if (mode === 'command') setMode('chat');
    $$('.d4569-editing').forEach(x => x.classList.remove('d4569-editing'));
    editing = m; m.classList.add('d4569-editing');
    put($('.d4569-text', m).textContent);
    say_('You are changing your message. Send puts it in place of the old one and of the answers after it. Tickets and commands stay.', 'Cancel', () => { put(''); stopEdit(); box.field.focus(); });
    box.field.focus(); box.field.setSelectionRange(box.field.value.length, box.field.value.length);
  };
  stopEdit = () => { if (!editing) return; editing.classList.remove('d4569-editing'); editing = null; if (mode !== 'command') say_(''); };
  plus.addEventListener('click', e => {
    const it = e.target.closest('[data-plus]'); if (!it) return;
    plus.open = false;
    if (it.dataset.plus === 'files') attach.click();
    else if (it.dataset.plus === 'ticket') { if (boxRoot.dataset.ticket === 'preview') preview(); else location.href = 'e-ticket.html'; }
    else setMode('command');
  });
  box.field.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || (mode !== 'command' && !editing)) return;
    e.preventDefault(); e.stopPropagation();
    if (mode === 'command') setMode('chat'); else noteBtn.click();
  });
  if (params.get('mode') === 'command') { setMode('command'); put('orch ticket list'); }
  if (params.get('drop')) { const d = $('.attachment-drop'); if (d) d.hidden = false; }
  if (params.get('files')) {   // files in the box: a picture, a table, one still on its way and one that failed
    const c = document.createElement('canvas'), g = c.getContext('2d'), col = n => tok(n) || 'gray'; c.width = 160; c.height = 128;
    g.fillStyle = col('--bg'); g.fillRect(0, 0, 160, 128); g.fillStyle = col('--surface-2'); g.fillRect(12, 12, 136, 104);
    g.fillStyle = col('--text-muted'); g.fillRect(22, 24, 60, 8); g.fillStyle = col('--border-strong'); [42, 60].forEach(y => g.fillRect(22, y, 116, 12));
    g.fillStyle = col('--brand'); g.fillRect(96, 82, 42, 16); g.fillStyle = col('--danger'); g.fillRect(22, 86, 62, 6);
    c.toBlob(blob => box.add([new File([blob], 'contact-form-error.png', {type: 'image/png'}), new File([new Uint8Array(3565158)], 'scan-of-receipt.jpg', {type: 'image/jpeg'}),
      new File([new Uint8Array(1258291)], 'offer-acme.pdf', {type: 'application/pdf'}), new File([CSV_IN], 'invoices-october.csv', {type: 'text/csv'})]));
    put('Here is the picture of the error, with the offer and the list.');
  }
}
// a message you send, an answer of the helper: the same parts the pages have
const mactRow = mine => {
  const r = tpl('<div class="d4569-row d4569-mact"><button type="button" class="btn ghost icon sm d4569-mact-more" aria-label="More for this message" aria-expanded="false" data-mact></button><span class="d4569-mact-b"></span></div>');
  r.firstChild.append(svg('more'));
  r.lastChild.append(iconBtn('ghost sm', 'copy', 'Copy', {'data-say': ''}), mine ? iconBtn('ghost sm', 'pencil', 'Edit and send again', {'data-edit': ''}) : iconBtn('ghost sm', 'refresh', 'Try again', {'data-again': ''}));
  return r;
};
// a file you sent shows as the same preview a file of the helper gets, and opens big with one click
const sizeWord = n => n < 1048576 ? Math.max(1, Math.round(n / 1024)) + ' KB' : (n / 1048576).toFixed(1) + ' MB';
const sentItem = f => {
  let kind = UIm.result.kindOf(f.name); const url = f.url || '';
  const it = {name: f.name, w: 'sm'};
  if (/^(table|text|md|code|data)$/.test(kind)) { try { it.text = new TextDecoder().decode(Uint8Array.from(atob(url.slice(url.indexOf(',') + 1)), c => c.charCodeAt(0))); it.download = '#'; } catch { kind = 'file'; } }
  else if (/^(picture|audio|video)$/.test(kind)) it.src = url;
  else kind = 'file';
  it.type = kind; it.meta = (UIm.result.TYPES.find(t => t.id === kind)?.word || 'File') + ' · ' + sizeWord(f.size || 0);
  return it;
};
const eMine = (text, files, cmd) => {
  const a = mk('article', 'thread-line msg-row mine d4569-mine' + (cmd ? ' d4569-ranq' : '')), col = mk('div', 'd4569-col d4569-col-r'), bub = mk('div', 'msg-bubble');
  bub.append(mk('div', 'thread-line-text d4569-text' + (cmd ? ' d4569-cmdtext' : ''), text), mk('span', 'msg-time', clock())); col.append(bub);
  if (files && files.length && UIm.result) {
    const host = mk('div', 'd4569-previews d4569-previews-r'); host._items = files.map(sentItem);
    col.append(host); requestAnimationFrame(() => { drawPreviews(host); growWatch?.observe(host); toEnd(); });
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
  b.retry.addEventListener('click', () => { if (busyCount > 0) return; a.remove(); m.remove(); runTyped(cmd, true); });
  a.append(b.el); if (move && !still) m.classList.add('d4569-rise');
  log.append(m, a); toEnd(true);
  if (move) { busy(true, 'Your command is running.'); b.run().finally(() => { busy(false, 'Your command ended.'); toEnd(); }); } else b.finish();
}
// what stays when you change an earlier message: work that was done (a ticket, a command and what it printed)
const isWork = n => n.matches('.d4569-ran, .d4569-ranq') || !!$$('.d4569-out, .d4569-ok, .chat-ticket, .d4569-made', n).find(x => !x.hidden && !x.closest('[hidden]'));
async function sendE(message) {
  const text = message.text.trim();
  if (mode === 'command') {
    if (!text) return {ok: false, text: 'Type a command first.'};
    if (busyCount > 0) return {ok: false, text: 'Something is still running. Press Stop first, or wait a moment.'};
    runTyped(text, true); return {ok: true};
  }
  if (boxRoot.dataset.go) { location.href = boxRoot.dataset.go; return {ok: true}; }
  if (busyCount > 0) return {ok: false, text: 'The helper is still answering. Press Stop first, or wait a moment.'};
  const m = eMine(text, message.files); if (!still) m.classList.add('d4569-rise');
  const a = eAnswer('This is a preview, so **no helper answers here**. The numbers in the bar on top show what happens next.');
  if (editing) {   // the changed message takes the place of the old one and of the answers after it; work that was done stays
    const after = []; for (let n = editing.nextElementSibling; n; n = n.nextElementSibling) after.push(n);
    after.filter(n => !isWork(n)).forEach(n => n.remove());
    const old = editing; stopEdit(); old.replaceWith(m); m.after(a);
  } else log.append(m, a);
  toEnd(true); follow(ms('--dur-settle') + 60); say([a]);   // you sent it, so you are taken to it
  return {ok: true};
}

// ---------- a command the helper needs: the master OK card is the one place to answer; then what it printed ----------
const cmdParts = $$('[data-cmd]'), okCard = $('.d4569-ok'), askPill = $('[data-ask-pill]');
let failNext = params.get('done') === 'failed', cardOut = false;
// scrolled away from the question: one pill leads back to it (no second place to answer)
const pillShow = () => { if (askPill) askPill.hidden = !(body.dataset.cmd === 'ask' && cardOut); };
if (okCard && log && window.IntersectionObserver) new IntersectionObserver(es => { cardOut = !es[es.length - 1].isIntersecting; pillShow(); }, {root: log, threshold: 0.2}).observe(okCard);
async function cmdShow(s, move) {
  const anim = move && !still; body.dataset.cmd = s;   // move: you clicked; anim: and motion is on
  if (s === 'ask' || s === 'denied') { HELP.state = s; HELP.lines = []; }
  const fresh = [], slot = $('[data-out=test]');
  cmdParts.forEach(el => { const on = el.dataset.cmd.split(' ').includes(s); if (on && el.hidden) fresh.push(el); el.hidden = !on; });
  const block = o => { const b = termBlock(o, HELP); slot.replaceChildren(b.el); b.retry.addEventListener('click', () => { failNext = false; cmdShow('running', true); }); return b; };
  pillShow(); termSync(HELP);
  if (s === 'running') {
    const b = block(failNext ? RUN_FAIL : RUN_TEST); failNext = false;
    if (!move) { b.finish(6); toEnd(true); return; }   // opened in the middle of it: a picture of it running
    toEnd(true); b.body.focus({preventScroll: true});
    let end = 'stopped'; busy(true, 'The command is running.');
    try { end = await b.run(); } finally { busy(false, 'The command ended.'); }
    cmdShow(end, true);   // done, failed or stopped: the chat, the page and the terminal all say the same
    return;
  }
  if (/^(done|failed|stopped)$/.test(s) && slot && slot.firstChild?.dataset.state !== s) { const b = block(s === 'failed' ? RUN_FAIL : RUN_TEST); if (s === 'stopped') b.finish(5, 'stopped'); else b.finish(); }
  if (move) {
    const answers = fresh.filter(el => el.matches('[data-msg]'));
    if (anim) fresh.filter(el => !answers.includes(el) && el !== slot).forEach(el => again(el, 'd4569-slide'));
    follow(ms('--dur-slow') + 80);
    if (answers.length) say(answers);
    if (s === 'denied') $('.composer-field')?.focus({preventScroll: true});
    else if (s === 'failed' || s === 'stopped') slot.querySelector('[data-out-retry]')?.focus({preventScroll: true});
  }
  markLatest(); toEnd(move ? undefined : true);
}
// a step only you can do (a sign-in): one card, one main button; it opens the sign-in in your terminal
const SIGN = {who: 'you', signin: true, cmd: 'gh auth login', cwd: CWD, state: 'idle', lines: []};
const SIGN_LINES = ['? Where do you use GitHub?  GitHub.com', '? How do you want to sign in?  With the browser', '', '! Your one-time code: 4F2A-91C7', 'Press Enter to open github.com in your browser'];
const signCard = $('[data-signin]');
const signSay = (text, chip) => {
  if (!signCard) return;
  $('[data-signin-text]', signCard).textContent = text;
  const c = $('[data-signin-chip]', signCard); if (chip === null) c.hidden = true; else if (chip) { c.textContent = chip; c.className = 'chip success'; }
};
function signIn(from) {
  if (SIGN.state === 'idle') { SIGN.state = 'waiting'; SIGN.lines = SIGN_LINES.slice(); }
  if (SIGN.state === 'waiting') { signSay('The sign-in is open in the terminal. Follow the steps there.'); const l = $('[data-signin-later]', signCard); if (l) l.hidden = true; }
  openTerm(from, SIGN);
}
function signedIn() {
  if (SIGN.state !== 'waiting') return;
  SIGN.state = 'done'; SIGN.lines.push('', '✔ Signed in to github.com as severin');
  signSay('You are signed in to GitHub. The helper puts the fix online.', 'Done'); $('.d4569-signin-b', signCard).hidden = true;
  termSync(SIGN);
}

// ---------- the terminal: beside the chat with a line to drag (the master's pane split), the whole screen on a phone ----------
// It shows one run: the helper's command, a command you typed, or the sign-in. The helper's terminal is for looking:
// the answer to its question is given in the chat, on the card.
const ESC = '\x1b[', DIM = ESC + '2m', OFF = ESC + '0m', GREEN = ESC + '32m', RED = ESC + '31m', AMBER = ESC + '33m', BOLD = ESC + '1m';
const paint = l => /^✔/.test(l) ? GREEN + '✔' + OFF + l.slice(1) : /^✖/.test(l) ? RED + l + OFF : /^!/.test(l) ? AMBER + '!' + OFF + l.slice(1) : l;
const OWN = {who: 'you', cmd: '', cwd: CWD, state: 'idle', lines: []};   // a plain terminal of your own, nothing run in it yet
const wrapAt = (text, cols, pad) => {   // break between words; what follows keeps the indent
  const out = []; let line = '';
  text.split(' ').forEach(w => { if (line && (line + ' ' + w).length > cols) { out.push(line); line = pad + w; } else line = line ? line + ' ' + w : w; });
  out.push(line); return out;
};
function termScreen(R, cols) {
  const o = [], fit = (l, pad) => !l ? [''] : wrapAt(l, cols - 2, pad == null ? '  ' : pad);
  if (R.who === 'helper') {
    o.push(BOLD + '⏺ ' + OFF + 'I changed the address of the form.', '  ' + GREEN + '✔' + OFF + ' forms/contact.js ' + DIM + '(1 line)' + OFF, '  ' + GREEN + '✔' + OFF + ' 2 tests of the form pass ' + DIM + '(38 ms)' + OFF, '',
      AMBER + '⏺ ' + OFF + 'Next: one test message from the form.', '', '  npm run test:form -- --page pricing', '      --to support@example.org', '');
    if (R.state === 'ask') o.push('  ' + AMBER + 'Waiting for your OK in the chat' + OFF);
    else if (R.state === 'denied') o.push('  ' + RED + 'Not allowed in the chat.' + OFF, '', BOLD + '⏺ ' + OFF + 'I go on without the test.');
    else {
      o.push(DIM + '$ npm run test:form -- --page pricing' + OFF, ...R.lines.filter(l => !l.startsWith('>')).flatMap(l => fit(l)).map(l => '  ' + paint(l)));
      if (R.state === 'done') o.push('', AMBER + '⏺ ' + OFF + 'Next: put the fix online.', '  Please sign in first, in the chat.');
      else if (R.state === 'failed') o.push('', RED + '⏺ ' + OFF + 'The test failed.', '  You can send another test from the chat.');
      else if (R.state === 'stopped') o.push('', '  ' + AMBER + 'Stopped in the chat.' + OFF);
    }
  } else {
    const at = DIM + (R.cwd || CWD) + OFF + ' $ ';
    if (!R.cmd) o.push(at);
    else {
      o.push(at + R.cmd, ...R.lines.flatMap(l => fit(l, '    ')).map(paint));
      if (R.state === 'stopped') o.push(AMBER + 'Stopped.' + OFF);
      if (!/^(running|waiting|typing)$/.test(R.state)) o.push('', at);
    }
  }
  return o;
}
let termUI = null, termRun = null, termSize = null, split = null, sheet = null, termFrom = null;
function termPaint() {
  if (!termUI || !termRun) return;
  const cols = Math.max(30, Math.min(termSize?.cols || (phone.matches ? 44 : 52), 120)), rows = termScreen(termRun, cols);
  termUI.screen({cols, rows: Math.max(6, rows.length + 1), data: b64(rows.join('\r\n'))});
}
function termSync(R) { if (termUI && termRun === R) termPaint(); }
function termWord() { $$('.d4569-headmore [data-term-open] span').forEach(x => { x.textContent = body.dataset.term === 'open' ? 'Close terminal' : 'Open terminal'; }); }
function openTerm(from, R) {
  R = R || (cmdParts.length ? HELP : OWN);
  if (!UIm.term || !$('.chat-main')) return;
  if (body.dataset.term === 'open') { if (termRun === R) { termPaint(); return; } const keep = termFrom; closeTerm(true); from = from || keep; }
  termFrom = from || document.activeElement; termRun = R; termSize = null;
  const inMenu = termFrom?.closest?.('details.d4569-menu .menu-pop');   // a line of a menu: the menu closes, its button gets the focus back
  if (inMenu) termFrom = inMenu.closest('details').querySelector('summary');
  $$('details.d4569-menu[open]').forEach(d => { d.open = false; });
  const own = R.who === 'you', name = own ? 'Your terminal' : 'Terminal', sub = own ? R.cwd || CWD : 'Helper · ORCH-612';
  termUI = UIm.term({label: own ? 'your terminal' : 'ORCH-612', plain: own,
    onInput: async data => {   // a preview: the sign-in goes on with Enter; in a plain terminal what you type shows, nothing runs
      const d = String(data), enter = /[\r\n]/.test(d);
      if (R.signin) { if (enter) signedIn(); return {ok: true}; }
      if (R !== OWN) return {ok: true};
      if (enter) { if (OWN.cmd) { OWN.lines = ['This is a preview: the command did not really run.']; OWN.state = 'done'; } }
      else if (d === '\x7f') OWN.cmd = OWN.cmd.slice(0, -1);
      else if (/^[\x20-\x7e]+$/.test(d)) { if (OWN.state === 'done') { OWN.cmd = ''; OWN.lines = []; } OWN.state = 'typing'; OWN.cmd += d; }
      termPaint(); return {ok: true};
    },
    onSize: z => { if (z && z.cols && (!termSize || termSize.cols !== z.cols)) { termSize = z; termPaint(); } }});
  termUI.hello({typing_allowed: own});
  if (!own) {   // the helper's terminal is for looking; the master's line names a setting, here the answer is given in the chat
    const line = $('.term-say', termUI.el), word = () => { if (line && /Settings/.test(line.textContent)) line.textContent = 'You watch · you answer in the chat'; };
    if (line) { new MutationObserver(word).observe(line, {childList: true, characterData: true, subtree: true}); word(); }
  }
  if (phone.matches) {   // the whole screen, with one way back
    const s = sheet = mk('dialog', 'd4569-sheet ui-bottom-close'); s.setAttribute('aria-label', name);
    const h = mk('div', 'd4569-sheet-h');
    h.append(iconBtn('ghost sm', 'chevron-left', 'Back to chat', {'data-term-close': ''}), mk('strong', '', name), mk('span', 'meta truncate', sub));
    s.append(h, termUI.el); body.append(s);
    s.addEventListener('close', () => { closeTerm(); s.remove(); termBack(); });   // Escape, Back to chat: the sheet is taken away once it is really closed
    s.showModal();
  } else {
    const main = $('.chat-main'), head = mk('div', 'd4569-term-h'), pane = mk('div', 'd4569-term-b'), top = log ? log.scrollTop : 0, was = stick;
    const ic = svg('terminal'); if (ic) head.append(ic);
    head.append(mk('strong', '', name), mk('span', 'meta truncate', sub), mk('span', 'grow'), iconBtn('ghost icon sm', 'x', '', {'data-term-close': '', 'aria-label': 'Close terminal', title: 'Close (Esc)'}));
    pane.append(termUI.el);
    // the chat keeps a width you can read in (about 560 px). The master's split has no smallest width, so it is set
    // here; when the line was pushed past it, the split is laid again at the widths you see, so the keys and the next
    // drag start from where the line really is.
    const lay = sizes => {
      const old = split, keep = log ? log.scrollTop : 0;
      const sp = split = UIm.paneSplit({label: 'Chat and terminal', sizes, panes: [{el: main, label: 'Chat'}, {el: pane, head, label: name}], onResize: z => {
        const wa = main.getBoundingClientRect().width, wb = pane.getBoundingClientRect().width, real = wa / (wa + wb);
        if (Math.abs(real - z[0] / (z[0] + z[1])) < 0.01) return;
        const keys = document.activeElement?.matches('.pane-divider'); lay([real, 1 - real]); if (keys) $('.pane-divider', split.el).focus();
      }});
      const hold = () => { const v = sp.el.style.getPropertyValue('--pane-cols'); if (v && !v.includes('min(')) sp.el.style.setProperty('--pane-cols', v.replace('minmax(0,', 'minmax(min(calc(var(--s9) * 8.75), 62%),')); };
      new MutationObserver(hold).observe(sp.el, {attributes: true, attributeFilter: ['style']}); hold();
      if (old) { old.el.replaceWith(sp.el); if (log) log.scrollTop = keep; } else $('.chat-page').append(sp.el);
    };
    lay([0.58, 0.42]);
    if (log) { stick = was; if (was) toEnd(true); else log.scrollTop = top; }
    if (!still) again(split.el.lastElementChild, 'd4569-panel-in');
  }
  body.dataset.term = 'open'; termWord();
  requestAnimationFrame(() => { termPaint(); if (!sheet) $('[data-term-close]')?.focus({preventScroll: true}); });
}
const termBack = () => [termFrom, $('.d4569-headmore > summary'), $('.composer-field')].find(x => x && x.isConnected && shown(x))?.focus({preventScroll: true});
function closeTerm(switching) {
  if (body.dataset.term !== 'open') return;
  body.dataset.term = 'closed'; listShow(false);
  const s = sheet; sheet = null;
  if (split) {
    const main = $('.chat-main'), top = log ? log.scrollTop : 0, was = stick;
    split.el.replaceWith(main); split = null;
    if (log) { stick = was; if (was) toEnd(true); else log.scrollTop = top; }
  }
  try { termUI.dispose(); } catch { /* already gone */ }
  termUI = null; termRun = null; termWord();
  if (s) { if (s.open) s.close(); return; }   // its close event takes the sheet away and hands the focus back
  if (!switching) termBack();
}
phone.addEventListener('change', () => closeTerm());
// while the terminal is open on a laptop the list of chats lies over the chat, it is not a third column
function listShow(on, back) {
  if (!on && body.dataset.list !== 'shown') return;
  if (on) { body.dataset.list = 'shown'; $('[data-list-close]')?.focus({preventScroll: true}); }
  else { delete body.dataset.list; if (back) $('[data-list-unfold]')?.focus({preventScroll: true}); }
  $('[data-list-unfold]')?.setAttribute('aria-expanded', String(!!on));
}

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
  if (body.dataset.list === 'shown' && !hit('.chat-list, [data-list-unfold]')) listShow(false);   // a click beside the list puts it away
  if ((b = hit('[data-mact]'))) {
    const on = b.getAttribute('aria-expanded') !== 'true'; b.setAttribute('aria-expanded', String(on));
    if (on) $('.d4569-mact-b button', b.parentElement)?.focus();
  } else if ((b = hit('[data-edit]'))) { if (box) startEdit(b.closest('.d4569-mine')); }
  else if ((b = hit('[data-again]'))) {
    const a = b.closest('[data-msg]'); if (busyCount > 0 || !a) return;
    $$('.d4569-stopped', a).forEach(x => x.remove()); say([a]);
  } else if ((b = hit('[data-copy-code]'))) { const code = $('pre', b.closest('.d4569-code')).textContent; copy(code, b).then(() => flash(b, true), () => flash(b, false)); }
  else if ((b = hit('[data-ok-allow]'))) cmdShow('running', true);
  else if ((b = hit('[data-ok-deny]'))) cmdShow('denied', true);
  else if ((b = hit('[data-ask-pill]'))) { okCard.scrollIntoView({block: 'center', behavior: still ? 'auto' : 'smooth'}); $('[data-ok-allow]', okCard)?.focus({preventScroll: true}); }
  else if ((b = hit('[data-signin-go]'))) signIn(b);
  else if ((b = hit('[data-signin-later]'))) { signSay('Not now. The fix stays offline until you sign in.', null); b.hidden = true; $('[data-signin-go]', signCard)?.focus(); }
  else if ((b = hit('[data-term-close]'))) closeTerm();
  else if ((b = hit('[data-term-open]'))) { if (body.dataset.term === 'open' && b.closest('.d4569-headmore')) closeTerm(); else openTerm(b.closest('.d4569-headmore') ? null : b); }
  else if ((b = hit('[data-list-unfold]'))) listShow(body.dataset.list !== 'shown', true);
  else if ((b = hit('[data-list-close]'))) listShow(false, true);
  else if ((b = hit('[data-search-clear]'))) { const q = $('.chat-search'); q.value = ''; q.dispatchEvent(new Event('input')); q.focus(); }
});
// Escape: the three dots of a message, the list over the chat, then the terminal beside the chat (not while you type)
if (isE) document.addEventListener('keydown', e => {
  if (e.key !== 'Escape' || e.defaultPrevented) return;
  const a = document.activeElement, more = a?.closest?.('.d4569-mact') && $('[data-mact][aria-expanded=true]', a.closest('.d4569-mact'));
  if (more) { e.preventDefault(); more.setAttribute('aria-expanded', 'false'); more.focus(); return; }
  if ($('details.d4569-menu[open]') || $('dialog[open]')) return;
  if (body.dataset.list === 'shown') { e.preventDefault(); listShow(false, true); return; }
  if (split && !(a && a.matches('textarea, input'))) { e.preventDefault(); closeTerm(); }
});
// the list of chats: search by the name of a chat; nothing found says so, with one way back
const search = isE && $('.chat-search');
if (search) {
  const none = $('[data-nochats]'), rows = $$('.d4569-hist'), days = $$('.chat-list > h2');
  search.addEventListener('input', () => {
    const q = search.value.trim().toLowerCase();
    rows.forEach(r => { r.hidden = !!q && !r.textContent.toLowerCase().includes(q); });
    days.forEach(h => { let any = false; for (let n = h.nextElementSibling; n && n.matches('.d4569-hist'); n = n.nextElementSibling) any = any || !n.hidden; h.hidden = !any; });
    const found = rows.some(r => !r.hidden);
    if (none) { none.hidden = found || body.dataset.first === '1'; $('[data-nochats-text]', none).textContent = 'No chats found for "' + search.value.trim() + '".'; }
  });
  if (params.get('q')) { search.value = params.get('q'); search.dispatchEvent(new Event('input')); }
}
// the very first time: no chats yet, one clear first step
if (isE && params.get('first')) {
  body.dataset.first = '1';
  $$('.d4569-hist, .chat-list > h2').forEach(x => x.remove()); const fc = $('[data-firstchats]'); if (fc) fc.hidden = false; if (search) search.hidden = true;
  const hello = $('.d4569-hello'), st = $('.d4569-starters');
  if (hello) { hello.textContent = 'Hello Severin. This is your helper.'; hello.nextElementSibling.textContent = 'Ask it anything, or hand it work. Nothing becomes a ticket unless you say so.'; }
  if (st) { const one = tpl('<button type="button" class="chat-prompt"><span>A good first question</span>What can you do for me?</button>'); one.addEventListener('click', () => { const f = $('.composer-field'); f.value = 'What can you do for me?'; f.dispatchEvent(new Event('input')); f.focus(); }); st.replaceChildren(one); st.classList.add('d4569-one'); }
}
// the header gets its line once the chat is scrolled
if (isE && log) { const hd = $('.d4569-head'), mark = () => hd.toggleAttribute('data-scrolled', log.scrollTop > 4); log.addEventListener('scroll', mark); requestAnimationFrame(mark); }
// first look of an E page
if (isE && cmdParts.length) cmdShow(params.get('done') || 'ask', false);
if (isE) requestAnimationFrame(() => {
  const typed = params.get('typed'); if (typed && log) runTyped(typed, false);
  if (params.get('term') === 'own') signIn($('[data-signin-go]'));
  else if (body.dataset.screen === 'terminal' || params.get('term')) openTerm($('.d4569-headmore > summary'));
  if (params.get('list') && body.dataset.term === 'open') listShow(true);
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

// Send turns into Stop while the helper thinks and writes. Every piece of work that can be stopped is its own run:
// Stop in the message box stops what is written or run right now, a ticket's Stop and Undo stop only what the ticket
// started. A reader hears it once: A to D mark the chat busy; E says it in one short status line (so the progress of
// a command is not held back) and leaves the chat itself alone.
let busyCount = 0, cur = {dead: false};
const ops = new Set();
const newOp = kind => { const o = {kind, dead: false}; ops.add(o); return o; };
const cancel = kind => ops.forEach(o => { if (!kind || o.kind === kind) o.dead = true; });
const progress = isE && log ? mk('p', 'sr-only') : null;
if (progress) { progress.setAttribute('role', 'status'); progress.dataset.progress = ''; log.after(progress); }
const busy = (on, what) => {
  const was = busyCount > 0;
  busyCount = Math.max(0, busyCount + (on ? 1 : -1));
  if (!progress) log?.setAttribute('aria-busy', String(busyCount > 0));
  else if (busyCount > 0) progress.textContent = what || 'The helper is writing.';
  else if (was) progress.textContent = what || 'The helper answered.';
  $$('form[data-send], form[data-esend]').forEach(f => {
    const stop = $('[data-stop-stream]', f), send = $('[type=submit]', f), had = document.activeElement === stop;
    send.hidden = busyCount > 0; stop.hidden = busyCount === 0;
    if (had && stop.hidden) $('.composer-field', f).focus({preventScroll: true});   // a hidden button never keeps the focus
  });
};
$$('[data-stop-stream]').forEach(b => b.addEventListener('click', () => cancel()));

// the answer is written word by word, a soft cursor marks the end; a reader hears it once, when it is whole
const stream = async el => {
  if (el.hasAttribute('data-md')) return streamMd(el);   // E: rich text
  const text = el.dataset.full ?? el.textContent; el.dataset.full = text;
  if (still) { el.textContent = text; return; }
  const inner = mk('span', 'd4569-stream'), caret = mk('span', 'd4569-caret'); inner.setAttribute('aria-hidden', 'true');
  el.textContent = ''; el.append(inner); inner.append(caret);
  for (const part of text.split(/(\s+)/)) {
    if (cur.dead || still) break;
    if (!part) continue;
    if (/^\s+$/.test(part)) { caret.before(part); continue; }
    caret.before(mk('span', 'd4569-word', part));
    follow(ms('--dur-base') + 60);
    await wait(PACE);
  }
  caret.remove();
  el.textContent = cur.dead ? inner.textContent : text;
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
  const extras = extrasOf(el, words);
  extras.forEach(x => x.classList.add('d4569-hold'));
  el.classList.remove('d4569-hold');
  if (!still) {
    const text = words.textContent; words.dataset.full = text;
    const dots = mk('span', 'd4569-dots'); dots.setAttribute('aria-hidden', 'true');
    dots.append(mk('i'), mk('i'), mk('i')); words.textContent = ''; words.append(dots);
    again(el, 'd4569-fade'); follow(ms('--dur-settle') + 60);
    for (let t = 0; t < THINK && !cur.dead && !still; t += 100) await wait(100);
  }
  await stream(words);
  if (cur.dead) {
    const p = mk('p', 'meta d4569-stopped', 'Stopped.'); extras.filter(x => x.hidden || x.matches('.d4569-row, .d4569-under')).forEach(x => x.classList.remove('d4569-hold'));
    words.after(p); toEnd(); return;
  }
  for (const x of extras) await enterOne(x);
};
// answers are written one after the other
let chain = Promise.resolve();
const say = (els, kind) => {
  els.forEach(el => el.classList.add('d4569-hold'));
  const op = newOp(kind || 'chat');
  busy(true);
  chain = chain.then(async () => {
    cur = op;
    try { await written(els); } finally { ops.delete(op); busy(false); toEnd(); markLatest(); }   // whatever happens, the chat is not left busy
  });
  return chain;
};
const written = async els => {
    for (const el of els) {
      if (cur.dead) {   // stopped: what was still to come stays away, later states of the page still work
        if (el.matches('.d4569-attach')) { el.classList.remove('d4569-hold'); [...el.children].filter(k => !k.hidden).forEach(k => k.classList.add('d4569-hold')); }
        continue;
      }
      if (el.matches('[data-msg]')) await reply(el);
      else if (el.matches('.d4569-attach')) { el.classList.remove('d4569-hold'); const kids = [...el.children]; kids.forEach(k => k.classList.add('d4569-hold')); for (const k of kids) await enterOne(k); }
      else await enterOne(el);
    }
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
  if (answers.length) say(answers, 'ticket');
}
// the made card stands where the proposal stood: its title slides from its old place (measured once), the rest fades
// in, the ticket key pops in. Nothing changes size while it moves.
function morph(el, first) {
  const title = titleOf(el), dy = first.y - (title.getBoundingClientRect().top - el.getBoundingClientRect().top);
  title.animate([{transform: 'translateY(' + dy + 'px)'}, {transform: 'none'}], {duration: ms('--dur-settle'), easing: tok('--ease-move')});
  again(el, 'd4569-morph');
}
const make = async (kind) => {
  auto = true; stopped = false;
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
  else if (b.hasAttribute('data-undo')) { cancel('ticket'); auto = false; stopped = false; $$('[data-undone]').forEach(l => { l.textContent = b.dataset.undo; }); show('undone', true); }
  else if (b.hasAttribute('data-stop')) { cancel('ticket'); auto = false; stopped = true; show(state, true); }      // Stop really stops: line, card and chip say so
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
    box.value = ''; dim(); box.focus({preventScroll: true});   // the box clears, its height stays, you can type on
    const m = line(text, true); if (!still) m.classList.add('d4569-rise'); log.append(m);
    const a = line('This is a preview, so no helper answers here. The numbers in the bar on top show what happens next.', false);
    log.append(a); toEnd(true); follow(ms('--dur-settle') + 60); say([a]);   // you sent it, so you are taken to it
  });
});
// E: the helper did not answer
$$('[data-retry]').forEach(b => b.addEventListener('click', () => {
  const a = $('[data-retry-answer]'); b.closest('[data-error]').remove(); a.hidden = false;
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
  // E: the button you pressed goes away with its half of the screen, so the focus moves to its twin on the other half
  if (isE) (f.classList.contains('chat-list-open') ? $('.chat-list [data-list-toggle]') : $('.d4569-head [data-list-toggle]'))?.focus({preventScroll: true});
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
  if (!cur.dead) {   // the demo presses the main button by itself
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
