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
// ?closed=1 D with the chat closed, ?copyfail=1 a Copy that does not work.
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
  $$('form[data-send]').forEach(f => {
    const stop = $('[data-stop-stream]', f), send = $('[type=submit]', f), had = document.activeElement === stop;
    send.hidden = busyCount > 0; stop.hidden = busyCount === 0;
    if (had && stop.hidden) $('.composer-field', f).focus({preventScroll: true});   // a hidden button never keeps the focus
  });
};
$$('[data-stop-stream]').forEach(b => b.addEventListener('click', () => { halted = true; }));

// the answer is written word by word, a soft cursor marks the end; a reader hears it once, when it is whole
const stream = async el => {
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
    for (let t = 0; t < THINK && !halted && !still; t += 100) await wait(100);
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
  toEnd(); refocus(was);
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
$$('[data-say]').forEach(b => b.addEventListener('click', () => {
  if (b.dataset.busy) return;
  b.dataset.busy = '1';
  const word = $('span', b), old = $('svg', b), check = svg('check');
  const text = $('.d4569-text', b.closest('[data-msg]'))?.textContent || '';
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
    const b = $$('.chat-log .btn.primary[data-make], .chat-log .btn.suggested[data-make]').find(shown);
    if (!b) return;
    await wait(900); b.classList.add('d4569-press'); await wait(180); b.classList.remove('d4569-press'); b.click();
  }
};
if (!still && log && params.get('play')) play();
// an explicit first entry: the start of a new chat, and the overview
const hello = !still && !params.has('done') && $('.d4569-hero, .d4569-hello-b, .d4569-hello-d, .d4569-index-b');
if (hello) again(hello, 'page-enter');
})();
