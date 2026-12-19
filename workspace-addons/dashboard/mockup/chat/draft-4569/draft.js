// ORCH-4569 drafts A, B, C, D: chat with your helpers. Mockup only: nothing is saved, no helper answers.
// Every screen is its own page (x-start, x-quick, x-ticket, x-space). A page's parts carry data-when="<state> ...":
// none (before the click), ticket, space, epic, kept, and in B also needs and answered. ?done=1 opens a page after
// the click (for pictures), ?done=<state> any state, ?view=live B's Live side on a phone, ?menu=1 C's three dots,
// ?closed=1 D with the chat closed.
(() => {
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const body = document.body, draft = body.dataset.draft, params = new URLSearchParams(location.search);
const mk = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };

// icons from the master set
$$('i[data-i]').forEach(i => {
  const t = document.createElement('template'); t.innerHTML = window.icon ? window.icon(i.dataset.i, 16) : '';
  if (t.content.firstChild) i.replaceWith(t.content.firstChild); else i.remove();
});

const log = $('[data-log]');
const toEnd = () => { if (log) log.scrollTop = log.scrollHeight; };

// ---------- the states of a page ----------
let state = 'none', later;
const show = s => {
  state = s; body.dataset.made = s; clearTimeout(later);
  $$('[data-when]').forEach(el => { el.hidden = !el.dataset.when.split(' ').includes(s); });
  toEnd();
};
if ($('[data-when]')) { const d = params.get('done'); show(!d ? 'none' : d === '1' ? body.dataset.default || 'none' : d); }
document.addEventListener('click', e => {
  const b = e.target.closest('[data-make], [data-undo], [data-keep]'); if (!b) return;
  $$('details[open]').forEach(d => { d.open = false; });
  if (b.dataset.make) {
    show(b.dataset.make);
    // B: the helper works on, then asks one question (the steps go live in the right panel)
    if (draft === 'b' && state === 'ticket') later = setTimeout(() => show('needs'), 4000);
    $$('[data-undo]').find(u => u.offsetParent)?.focus();
  } else show(b.hasAttribute('data-keep') ? 'kept' : 'none');
});

// ---------- starters, links on buttons, Copy ----------
$$('button[data-go]').forEach(b => b.addEventListener('click', () => { location.href = b.dataset.go; }));
$$('[data-fill]').forEach(b => b.addEventListener('click', () => {
  const box = $('.composer-field'); if (!box) return;
  box.value = b.lastChild.textContent.trim(); box.focus();
}));
$$('[data-say]').forEach(b => b.addEventListener('click', () => {
  const text = $('.d4569-text', b.closest('[data-msg]'))?.textContent || '';
  try { navigator.clipboard.writeText(text).catch(() => {}); } catch { /* a file page may not copy: the words stay markable */ }
  const word = $('span', b); word.textContent = 'Copied';
  setTimeout(() => { word.textContent = 'Copy'; const m = b.closest('details'); if (m) m.open = false; }, 1200);
}));

// ---------- the message box: Enter sends, Shift+Enter starts a new line ----------
const clock = () => new Date().toTimeString().slice(0, 5);
const line = (text, mine) => {
  if (draft === 'c') {
    const a = mk('article', 'thread-line chat-message' + (mine ? ' chat-out' : ''));
    const av = mk('span', 'avatar chat-avatar ' + (mine ? 'd4569-me' : 'chat-helper-pic'), mine ? 'S' : 'H'); av.setAttribute('aria-hidden', 'true');
    const b = mk('div', 'thread-line-body'), h = mk('div', 'thread-line-head', mine ? 'You' : 'Helper'); h.append(mk('span', 'meta', clock()));
    b.append(h, mk('div', 'thread-line-text chat-message-text d4569-text', text)); a.append(av, b); return a;
  }
  if (draft === 'a' && !mine) { const a = mk('article', 'd4569-answer'); a.append(mk('div', 'thread-line-text d4569-text', text)); return a; }
  const a = mk('article', 'thread-line msg-row' + (mine ? ' mine' : '')), bub = mk('div', 'msg-bubble');
  if (!mine) { const av = mk('span', 'avatar helper', 'H'); av.setAttribute('aria-hidden', 'true'); a.append(av); bub.append(mk('div', 'msg-from', 'Helper')); }
  bub.append(mk('div', 'thread-line-text d4569-text', text), mk('span', 'msg-time', clock())); a.append(bub); return a;
};
let answering;
const busy = $('[data-working]');
$$('form[data-send]').forEach(form => {
  const box = $('textarea', form);
  box.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); } });
  form.addEventListener('submit', e => {
    e.preventDefault();
    const text = box.value.trim(); if (!text) { box.focus(); return; }
    if (form.dataset.go) { location.href = form.dataset.go; return; }
    box.value = ''; log.append(line(text, true)); if (busy) busy.hidden = false; toEnd();
    clearTimeout(answering);
    answering = setTimeout(() => {
      if (busy) busy.hidden = true;
      log.append(line('This is a preview, so no helper answers here. The numbers in the bar on top show what happens next.', false)); toEnd();
    }, 1600);
  });
});
$$('[data-stop]').forEach(b => b.addEventListener('click', () => {
  const row = b.closest('.d4569-working');
  if (row === busy) { clearTimeout(answering); busy.hidden = true; log.append(mk('p', 'chat-system', 'Stopped')); toEnd(); return; }
  $('[data-working-text]', row).textContent = 'Stopped. The ticket keeps what is done so far.'; $('.msg-dots', row)?.remove(); b.remove();
}));

// ---------- menus close on a click elsewhere and on Escape ----------
const menus = $$('details.d4569-more, details.d4569-chats');
document.addEventListener('click', e => menus.forEach(m => { if (m.open && !m.contains(e.target)) m.open = false; }));
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  const open = menus.find(m => m.open);
  if (open) { open.open = false; $('summary', open).focus(); } else if (body.dataset.drawer === 'open' && $('.d4569-drawer')?.contains(document.activeElement)) drawer(false);
});
if (params.get('menu')) { const m = $('[data-demo-menu]'); if (m) m.open = true; }

// ---------- A and C on a phone: the list of chats or the open chat ----------
$$('[data-list-toggle]').forEach(b => b.addEventListener('click', () => {
  const f = $('.chat-frame'); f.classList.toggle('chat-thread-open'); f.classList.toggle('chat-list-open');
}));

// ---------- B: the helpers in the Live panel, and Chat / Live on a phone ----------
const frame = $('.chat-frame[data-view]');
const view = v => { frame.dataset.view = v; $$('.d4569-tabs [data-view-btn]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.viewBtn === v))); };
const session = id => {
  $$('[data-session-view]').forEach(s => { s.hidden = s.dataset.sessionView !== id; });
  $$('.d4569-strip [data-session]').forEach(b => { const on = b.dataset.session === id; b.classList.toggle('sel', on); b.setAttribute('aria-selected', String(on)); });
};
if (frame) {
  $$('[data-view-btn]').forEach(b => b.addEventListener('click', () => view(b.dataset.viewBtn)));
  $$('[data-session]').forEach(b => b.addEventListener('click', () => session(b.dataset.session)));
  if (params.get('view')) view(params.get('view'));
  if (params.get('session')) session(params.get('session'));
}

// ---------- D: the Chat button opens the chat over the page ----------
function drawer(open) {
  body.dataset.drawer = open ? 'open' : 'closed';
  if (open) $('.d4569-drawer .composer-field').focus(); else $('[data-drawer-open]').focus();
}
if (draft === 'd') {
  body.dataset.drawer = params.get('closed') ? 'closed' : 'open';
  $('[data-drawer-open]').addEventListener('click', () => drawer(true));
  $('[data-drawer-close]').addEventListener('click', () => drawer(false));
}
})();
