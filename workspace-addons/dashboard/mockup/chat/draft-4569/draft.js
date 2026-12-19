// ORCH-4569 drafts A, B, C, D and the mix E: chat with your helpers. Mockup only: nothing is saved, no helper answers.
// Every screen is its own page (x-start, x-quick, x-ticket, x-space). A page's parts carry data-when="<state> ...":
// none (before the click), ticket (made, the helper on its first step: Undo is there), going (first step done: only
// Stop), needs and answered (B and E: the helper asks one question), space / space2, epic / epic2, undone, kept.
// After a click the page moves on by itself (ticket -> going -> needs).
// Motion: a page plays its last exchange when it opens (your message rises in, the helper thinks, the answer is
// written word by word, then the card grows in). "Play again" in the draft bar (?play=1) replays it and presses the
// main button by itself. With "reduce motion" on, or ?still=1, everything simply shows.
// For pictures: ?done=1 opens a page right after the click, ?done=<state> any state, ?as=epic the proposal as an
// epic, ?session=survey B's panel on another helper, ?menu=1 C's three dots, ?closed=1 D with the chat closed.
(() => {
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const body = document.body, draft = body.dataset.draft, params = new URLSearchParams(location.search);
const mk = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
const still = matchMedia('(prefers-reduced-motion: reduce)').matches || params.has('still');
const tok = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const ms = n => parseFloat(tok(n)) || 0;   // the master's motion tokens are in ms
const wait = t => new Promise(r => setTimeout(r, t));
const PACE = 45, THINK = 900;   // one word every 45 ms; the dots show for about one loop
const svg = (name) => { const t = document.createElement('template'); t.innerHTML = window.icon ? window.icon(name, 16) : ''; return t.content.firstChild; };

// icons from the master set
$$('i[data-i]').forEach(i => { const ic = svg(i.dataset.i); if (ic) i.replaceWith(ic); else i.remove(); });

const log = $('[data-log]');
const toEnd = () => { if (log) log.scrollTop = log.scrollHeight; };
// while something grows, the view stays pinned to the newest line
let pinUntil = 0, pinning = false;
const follow = t => {
  pinUntil = Math.max(pinUntil, performance.now() + t);
  if (pinning || still) { toEnd(); return; }
  pinning = true;
  const tick = () => { toEnd(); if (performance.now() < pinUntil) requestAnimationFrame(tick); else pinning = false; };
  requestAnimationFrame(tick);
};
const again = (el, cls) => { el.classList.remove(cls); void el.offsetWidth; el.classList.add(cls); };
const shown = el => !!el && !el.hidden && el.getClientRects().length > 0;

// ---------- motion pieces ----------
// a card grows in: height and fade (the height is measured, so this one cannot be a keyframe in draft.css)
const grow = el => {
  rows(el);
  if (still) return Promise.resolve();
  const h = el.offsetHeight; follow(ms('--dur-slow') + 60);
  el.style.overflow = 'hidden';
  return el.animate([{height: '0px', opacity: 0, paddingBlock: '0px'}, {height: h + 'px', opacity: 1}],
    {duration: ms('--dur-slow'), easing: tok('--ease-enter')}).finished.catch(() => {}).then(() => { el.style.overflow = ''; });
};
// the tickets of a space appear one by one
function rows(el) { $$('.d4569-tickets li', el).forEach((li, i) => { li.style.setProperty('--i', i); again(li, 'd4569-rowin'); }); }
// a progress bar fills from where the last one stood
const fill = (span, from) => {
  if (still) return;
  const to = span.style.getPropertyValue('--value');
  span.style.setProperty('--value', from); void span.offsetWidth; span.style.setProperty('--value', to);
};

// Send turns into Stop while the helper thinks and writes
let busyCount = 0, halted = false;
const busy = on => {
  busyCount = Math.max(0, busyCount + (on ? 1 : -1));
  $$('form[data-send]').forEach(f => { $('[type=submit]', f).hidden = busyCount > 0; $('[data-stop-stream]', f).hidden = busyCount === 0; });
};
$$('[data-stop-stream]').forEach(b => b.addEventListener('click', () => { halted = true; }));

// the answer is written word by word; its box grows smoothly, a soft cursor marks the end
const stream = async el => {
  const text = el.dataset.full ?? el.textContent; el.dataset.full = text;
  if (still) { el.textContent = text; return; }
  const inner = mk('span', 'd4569-stream'), caret = mk('span', 'd4569-caret'); caret.setAttribute('aria-hidden', 'true');
  el.textContent = ''; el.append(inner); inner.append(caret);
  el.style.height = inner.offsetHeight + 'px'; el.classList.add('d4569-streaming');
  for (const part of text.split(/(\s+)/)) {
    if (halted) break;
    if (!part) continue;
    if (/^\s+$/.test(part)) { caret.before(part); continue; }
    caret.before(mk('span', 'd4569-word', part));
    el.style.height = inner.offsetHeight + 'px'; follow(ms('--dur-base') + 60);
    await wait(PACE);
  }
  caret.remove();
  const said = inner.textContent;
  el.classList.remove('d4569-streaming'); el.style.height = ''; el.textContent = halted ? said : text;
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
  if (el.matches('.d4569-ask')) { el.classList.add('needs-in', 'needs-pulse'); follow(ms('--dur-slow') * 2); await wait(still ? 0 : ms('--dur-slow')); }
  else if (el.matches(CARD)) await grow(el);
  else { again(el, 'd4569-fade'); follow(ms('--dur-settle') + 60); }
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
    const dots = mk('span', 'd4569-dots'); dots.setAttribute('role', 'status'); dots.setAttribute('aria-label', 'The helper is thinking');
    dots.append(mk('i'), mk('i'), mk('i')); words.textContent = ''; words.append(dots);
    again(el, 'd4569-fade'); follow(ms('--dur-settle') + 60);
    for (let t = 0; t < THINK && !halted; t += 100) await wait(100);
  }
  await stream(words);
  if (halted) {
    const p = mk('p', 'meta', 'Stopped.'); extras.filter(x => x.hidden || x.matches('.d4569-row, .d4569-under')).forEach(x => x.classList.remove('d4569-hold'));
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
    busy(false); toEnd();
  });
  return chain;
};

// ---------- the states of a page ----------
let state = 'none', later, auto = false;
const NEXT = {ticket: 'going', space: 'space2', epic: 'epic2'};
if (draft === 'b' || draft === 'e') NEXT.going = 'needs';   // these two show the helper's question
const zone = el => el.closest('.chat-composer-area, .d4569-live, .chat-log') || body;
const proposal = () => $$('.d4569-suggest, .d4569-preview').find(c => (c.dataset.when || '').split(' ').includes('none') && shown(c));
const titleOf = c => $('.chat-ticket-title, .d4569-space-h, .d4569-preview-t', c);

const show = (s, move) => {
  move = move && !still;
  const all = $$('[data-when]'), before = new Set(all.filter(el => !el.hidden));
  // the proposal turns into the made card: remember where it stood
  const from = move && proposal(), first = from && titleOf(from) && {h: from.offsetHeight, y: titleOf(from).getBoundingClientRect().top - from.getBoundingClientRect().top};
  state = s; body.dataset.made = s; clearTimeout(later);
  all.forEach(el => { el.hidden = !el.dataset.when.split(' ').includes(s); });
  if (move) enter(all.filter(el => !el.hidden && !before.has(el)), [...before].filter(el => el.hidden), first);
  toEnd();
  // the helper works on: once its first step is done, Undo is gone and only Stop is left
  if (auto && NEXT[s]) later = setTimeout(() => show(NEXT[s], true), s === 'going' ? 4000 : 5000);
};
function enter(fresh, gone, first) {
  const top = fresh.filter(el => !fresh.some(o => o !== el && o.contains(el)));
  const answers = [];
  const hadStatus = gone.some(el => el.matches('.d4569-status'));
  const oldBar = z => { const g = gone.map(el => zone(el) === z && $('.progress > span', el)).find(Boolean); return g ? g.style.getPropertyValue('--value') : '0%'; };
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
    else if (el.matches('span')) again(el, 'd4569-tick');   // a step count ticks over
    else again(el, 'd4569-slide');
  });
  follow(ms('--dur-slow') + 80);
  if (answers.length) say(answers);
}
// the made card stands where the proposal stood: the title stays, the rest fades in, the ticket key pops in
function morph(el, first) {
  rows(el);
  const title = titleOf(el), h = el.offsetHeight, dy = first.y - (title.getBoundingClientRect().top - el.getBoundingClientRect().top);
  const o = {duration: ms('--dur-settle'), easing: tok('--ease-move')};
  el.style.overflow = 'hidden';
  el.animate([{height: first.h + 'px'}, {height: h + 'px'}], o).finished.catch(() => {}).then(() => { el.style.overflow = ''; });
  title.animate([{transform: 'translateY(' + dy + 'px)'}, {transform: 'none'}], o);
  again(el, 'd4569-morph');
}
const make = async (kind) => {
  halted = false; auto = true;
  const card = !still && proposal();
  if (card) { card.classList.add('d4569-leaving'); await wait(ms('--dur-fast')); card.classList.remove('d4569-leaving'); }   // its fields fade away
  show(kind, true);
};
$$('[data-undone]').forEach(l => { l.textContent = $('[data-undo]')?.dataset.undo || ''; });
const hasStates = !!$('[data-when]');
if (hasStates) { const d = params.get('done'); show(!d ? 'none' : d === '1' ? body.dataset.default || 'none' : d, false); }
document.addEventListener('click', e => {
  const b = e.target.closest('[data-make], [data-undo], [data-keep]'); if (!b) return;
  $$('details.d4569-menu[open]').forEach(d => { d.open = false; });
  if (b.dataset.make) make(b.dataset.make);
  else if (b.hasAttribute('data-undo')) { auto = false; $$('[data-undone]').forEach(l => { l.textContent = b.dataset.undo; }); show('undone', true); }
  else { auto = false; show('kept', true); }
});
// "An epic" under Make it bigger: the same proposal, with the epic as the first button
if (params.get('as') === 'epic') {
  const sp = $('[data-when~=none] [data-make=space]'), ep = $('[data-when~=none] [data-make=epic]');
  if (sp && ep) {
    ep.className = 'btn primary sm'; sp.className = 'btn outline sm'; sp.before(ep);
    sp.textContent = sp.textContent.replace('Make space', 'A space'); ep.textContent = ep.textContent.replace('One epic', 'Make epic');
    const sub = $('.d4569-space-h .meta', ep.closest('article')); if (sub) sub.textContent = sub.textContent.replace('A space with', 'An epic with').replace('tickets', 'sub-tickets');
  }
}

// ---------- starters, links on buttons, Copy ----------
$$('button[data-go]').forEach(b => b.addEventListener('click', () => { location.href = b.dataset.go; }));
$$('[data-fill]').forEach(b => b.addEventListener('click', () => {
  const box = $('.composer-field'); if (!box) return;
  box.value = b.lastChild.textContent.trim(); box.dispatchEvent(new Event('input')); box.focus();
}));
// Copy turns into "Copied" with a check for a moment
$$('[data-say]').forEach(b => b.addEventListener('click', () => {
  if (b.classList.contains('d4569-copied')) return;
  const text = $('.d4569-text', b.closest('[data-msg]'))?.textContent || '';
  try { navigator.clipboard.writeText(text).catch(() => {}); } catch { /* a file page may not copy: the words stay markable */ }
  const word = $('span', b), old = $('svg', b), check = svg('check');
  word.textContent = 'Copied'; b.classList.add('d4569-copied'); if (old && check) { old.replaceWith(check); again(check, 'd4569-pop'); }
  setTimeout(() => {
    word.textContent = 'Copy'; b.classList.remove('d4569-copied'); if (old && check) check.replaceWith(old);
    const m = b.closest('details'); if (m) m.open = false;
  }, 1500);
}));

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
    box.value = ''; dim();   // the box clears, its height stays
    const m = line(text, true); m.classList.add('d4569-rise'); log.append(m);
    const a = line('This is a preview, so no helper answers here. The numbers in the bar on top show what happens next.', false);
    log.append(a); follow(ms('--dur-settle') + 60); say([a]);
  });
});
// Stop on the line above the box stops the work on the ticket
$$('[data-stop]').forEach(b => b.addEventListener('click', () => {
  const row = b.closest('.d4569-status'); auto = false; clearTimeout(later);
  const t = $('[data-working-text]', row); t.textContent = 'Stopped. The ticket keeps what is done so far.'; again(t, 'd4569-tick');
  $('.live-dot', row)?.remove(); b.remove();
}));
// E: the helper did not answer
$$('[data-retry]').forEach(b => b.addEventListener('click', () => {
  const a = $('[data-retry-answer]'); b.closest('[data-error]').remove(); a.hidden = false; halted = false; say([a]);
}));

// ---------- menus close on a click elsewhere and on Escape ----------
const menus = $$('details.d4569-menu');
document.addEventListener('click', e => menus.forEach(m => { if (m.open && !m.contains(e.target)) m.open = false; }));
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  const open = menus.find(m => m.open);
  if (open) { open.open = false; $('summary', open).focus(); } else if (body.dataset.drawer === 'open' && $('.d4569-drawer')?.contains(document.activeElement)) drawer(false);
});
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

// ---------- D: the Chat button opens the chat beside the page ----------
// The page beside the chat makes room. The mockup's Tickets page loses its rows under 1100 px, so on a small screen
// the page is shown a little smaller instead (in the product it would simply be narrower).
function fit() {
  const st = $('.d4569-stage'), fr = $('.d4569-under-page'), dr = $('.d4569-drawer'), desk = innerWidth > 720;
  const room = st.clientWidth - (desk && body.dataset.drawer === 'open' ? dr.offsetWidth : 0), wide = Math.max(room, desk ? 1100 : 0), k = room / wide;
  fr.style.width = wide + 'px'; fr.style.height = st.clientHeight / k + 'px'; fr.style.transform = k < 1 ? 'scale(' + k + ')' : '';
}
function drawer(open) {
  body.dataset.drawer = open ? 'open' : 'closed'; fit();
  if (open) { if (!still) again($('.d4569-drawer'), 'd4569-drawer-in'); $('.d4569-drawer .composer-field').focus(); } else $('[data-drawer-open]').focus();
}
if (draft === 'd') {
  body.dataset.drawer = params.get('closed') ? 'closed' : 'open';
  $('[data-drawer-open]').addEventListener('click', () => drawer(true));
  $('[data-drawer-close]').addEventListener('click', () => drawer(false));
  addEventListener('resize', fit); fit();
}

// ---------- the page plays its last exchange; "Play again" replays it and presses the main button ----------
$('[data-replay]')?.addEventListener('click', () => { if (location.search === '?play=1') location.reload(); else location.search = '?play=1'; });
const intro = async () => {
  if (!log) return;
  const kids = [...log.children], i = kids.map(k => k.matches('.mine, .chat-out')).lastIndexOf(true);
  if (i < 0) { again($('.d4569-hero, .d4569-hello-b, .d4569-hello-d, .chat-message', log.parentElement) || log, 'page-enter'); return; }
  const parts = kids.slice(i + 1).filter(k => !k.hidden && !k.matches('[data-error], .msg-state'));
  if (!parts.length) return;
  again(kids[i], 'd4569-rise'); toEnd();
  parts.forEach(p => p.classList.add('d4569-hold'));
  await wait(ms('--dur-settle') + 150);
  await say(parts);
  if (params.get('play') && !halted) {   // the demo presses the main button by itself
    const b = $$('.chat-log .btn.primary[data-make], .chat-log .btn.suggested[data-make]').find(shown);
    if (!b) return;
    await wait(900); b.classList.add('d4569-press'); await wait(180); b.classList.remove('d4569-press'); b.click();
  }
};
if (!still && !params.has('done') && !params.has('menu') && !params.has('session')) intro();
if (!still && body.dataset.draft === 'index') again($('.d4569-index-b'), 'page-enter');
})();
