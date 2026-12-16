/* ORCH-3975 drafts A, B, C: one start for a terminal, a helper and a chat on the Live page, and a chat that feels
   sent at once. A = one New menu, B = an ask box on top, C = tabs. All three share the sessions, the chat, the
   terminal look and the "runs on" picker below; they differ in where a start sits and where a session opens.
   Nothing is saved or sent: every answer and every terminal line comes from data.js.
   Page address: ?net=slow|off sets the Connection switch of the draft bar (for the pictures). */
(() => {
  'use strict';
  const D = window.D3975, draft = document.body.dataset.draft, q = new URLSearchParams(location.search);
  const root = document.getElementById('lm-root');
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
  const ic = (name, px = 16) => (window.icon ? window.icon(name, px) : '');
  const button = (cls, html, label) => { const b = el('button', cls); b.type = 'button'; b.innerHTML = html; if (label) b.setAttribute('aria-label', label); return b; };
  const calm = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const clock = () => new Date().toTimeString().slice(0, 5);
  const toEnd = n => { if (n) n.scrollTop = n.scrollHeight; };
  const page = location.pathname.split('/').pop();
  const HEAD = '<header class="page-heading"><div><h1>Live</h1><p class="muted">Watch your helpers work and step in when one needs you.</p></div></header>';

  /* ---------- state ---------- */
  const PICK_KEY = 'd3975-runs-on';
  const pickOk = p => p && D.tools.some(t => t.name === p.tool && !t.off && t.models.some(m => m[0] === p.model));
  const readPick = () => { try { const p = JSON.parse(localStorage.getItem(PICK_KEY)); if (pickOk(p)) return {tool: p.tool, model: p.model}; } catch (e) { /* no store: the usual one */ } return {...D.usual}; };
  const S = {net: ['slow', 'off'].includes(q.get('net')) ? q.get('net') : 'ok', pick: readPick(), list: [], terms: 0, seq: 0, cur: null};
  const pickWord = () => S.pick.tool + ' · ' + S.pick.model;
  const costWord = () => D.tools.find(t => t.name === S.pick.tool).cost;
  let show = () => {}, hide = () => {}, changed = () => {};

  /* ---------- the draft bar (draft chrome, not part of the product) ---------- */
  const bar = document.getElementById('lm-bar');
  bar.innerHTML = '<strong>Draft ORCH-3975</strong><a href="index.html">Overview</a>'
    + D.drafts.map(([l, href, name]) => `<a href="${href}"${href === page ? ' aria-current="page"' : ''}>${l} · ${name}</a>`).join('')
    + '<span class="lm-sep" aria-hidden="true"></span><span>Connection:</span>'
    + [['ok', 'Good'], ['slow', 'Slow connection'], ['off', 'Offline']].map(([k, w]) => `<button type="button" data-net="${k}" aria-pressed="${S.net === k}">${w}</button>`).join('')
    + '<span class="grow"></span><span>Preview: nothing is saved or sent.</span>';
  bar.addEventListener('click', e => { const b = e.target.closest('[data-net]'); if (!b) return; S.net = b.dataset.net; bar.querySelectorAll('[data-net]').forEach(x => x.setAttribute('aria-pressed', String(x === b))); });

  /* ---------- one pop-up for every menu: under its button, and from the bottom of the screen on a phone ---------- */
  let popNow = null;
  function closePop(back) {
    if (!popNow) return;
    const p = popNow; popNow = null;
    p.pop.remove(); p.scrim.remove(); p.btn.setAttribute('aria-expanded', 'false');
    if (back !== false) p.btn.focus();
  }
  /* build(view, fill) gives the pop-up's content; fill('model') swaps it in place (the picker never opens a second layer) */
  function openPop(btn, label, build, cls) {
    if (popNow && popNow.btn === btn) return closePop();
    closePop(false);
    const pop = el('div', 'menu-pop lm-pop' + (cls ? ' ' + cls : '')); pop.setAttribute('role', 'dialog'); pop.setAttribute('aria-label', label);
    const scrim = el('div', 'lm-scrim'); scrim.onclick = () => closePop();
    const fill = view => { pop.replaceChildren(...[].concat(build(view, fill))); const first = pop.querySelector('button:not(:disabled)'); if (first) first.focus({preventScroll: true}); };
    btn.parentNode.append(scrim, pop); btn.setAttribute('aria-expanded', 'true');
    popNow = {pop, scrim, btn}; fill('main');
  }
  const anchor = btn => { const a = el('span', 'lm-anchor'); btn.setAttribute('aria-haspopup', 'dialog'); btn.setAttribute('aria-expanded', 'false'); a.append(btn); return a; };
  document.addEventListener('pointerdown', e => { if (popNow && !popNow.pop.contains(e.target) && !popNow.btn.contains(e.target) && e.target !== popNow.scrim) closePop(false); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && popNow) { e.preventDefault(); closePop(); } });

  /* ---------- "runs on": a quiet chip one level under the word helper; the choice is kept for next time ---------- */
  const paintChips = () => document.querySelectorAll('[data-lm-chip]').forEach(b => { b.innerHTML = `<span>${pickWord()}</span>` + ic('chevron-down', 14); b.setAttribute('aria-label', 'Helpers run on ' + pickWord() + '. Change'); });
  const paintCosts = () => document.querySelectorAll('[data-lm-cost]').forEach(n => { n.textContent = costWord(); });
  function chip() { const b = button('chip-btn lm-chip', ''); b.dataset.lmChip = ''; b.innerHTML = `<span>${pickWord()}</span>` + ic('chevron-down', 14); b.setAttribute('aria-label', 'Helpers run on ' + pickWord() + '. Change'); return b; }
  function picker(done, back) {
    const out = [];
    if (back) { const b = button('menu-item lm-back', ic('chevron-left') + '<span>Back</span>'); b.onclick = back; out.push(b); }
    out.push(el('p', 'eyebrow lm-gh', 'Helpers run on'));
    D.tools.forEach(t => {
      if (t.off) { const r = button('menu-item', `<span>${t.name}</span><span class="grow"></span><span class="meta">${t.off}</span>`); r.disabled = true; out.push(r); return; }
      t.models.forEach(([m, note]) => {
        const on = S.pick.tool === t.name && S.pick.model === m;
        const r = button('menu-item', `<span>${t.name} · ${m}</span><span class="meta">${note}</span><span class="grow"></span>${on ? '<span class="lm-ck">' + ic('check') + '</span>' : ''}`);
        r.setAttribute('role', 'menuitemradio'); r.setAttribute('aria-checked', String(on));
        r.onclick = () => { S.pick = {tool: t.name, model: m}; try { localStorage.setItem(PICK_KEY, JSON.stringify(S.pick)); } catch (e) { /* kept for this page only */ } paintChips(); paintCosts(); done(); };
        out.push(r);
      });
    });
    out.push(el('p', 'meta lm-note', costWord() + '. Kept for next time.'));
    return out;
  }

  /* ---------- sessions: a terminal, a helper without a ticket (chat, no task, manager) or a ticket's helper ---------- */
  function make(kind, t) {
    const s = {id: 's' + (++S.seq), kind, view: 'chat', first: [], term: [], turn: 0, scroll: {}};
    if (kind === 'terminal') { s.n = ++S.terms; s.title = s.tab = 'Terminal ' + s.n; s.view = 'term'; s.sub = D.kinds.terminal.cost; s.term = (s.n === 1 ? D.shell.start : D.shell.fresh).slice(); }
    else if (kind === 'ticket') { s.key = t.key; s.title = t.title; s.tab = t.key; s.state = t.s; s.sub = 'Claude · ' + t.model; s.first = t.chat; s.term = t.term.slice(); s.ask = t.s === 'needs-you'; }
    else {
      s.title = D.kinds[kind].title; s.sub = pickWord() + ' · ' + (kind === 'manager' ? D.kinds.manager.cost : costWord());
      if (kind === 'chat') s.title = s.tab = 'New chat';  // named after its first question once that is sent
      else s.tab = kind === 'manager' ? 'Manager' : 'Helper';  // what it runs on is never in a name, only in the quiet line under it
      s.term = [['dim', '✻ Claude Code · ' + S.pick.model + ' · ~/work/demo'], ['', '']];
      if (kind === 'empty') s.first = [['h', clock(), D.chat.firstEmpty]];
      if (kind === 'manager') s.first = [['h', clock(), D.chat.firstManager]];
    }
    S.list.push(s); return s;
  }
  const helper = s => s && s.kind !== 'terminal';

  function addTerm(s, add) {
    s.term.push(...add);
    if (!s.pre) return;
    add.forEach(([k, text]) => { const l = el('span', 'lm-l', text + '\n'); if (k) l.dataset.k = k; s.pre.append(l); });
    toEnd(s.screen);
  }
  /* a plain terminal runs what it is given: the few commands data.js knows print their lines */
  function run(s, cmd) {
    const known = D.shell.commands[cmd.trim()];
    addTerm(s, [['you', D.shell.prompt + ' ' + cmd], ...(known || [['dim', '(preview: try ' + D.shell.tries.join(', ') + ')']])]);
  }

  /* one message: yours shows at once, faint, with "Sending…"; then "Sent", or "Not sent" with Retry */
  function msgNode(w, time, text) {
    const n = el('div', 'live-chat-msg lm-msg'); if (w === 'y') n.dataset.w = 'y';
    n.append(el('span', 'meta', (w === 'y' ? 'You' : 'Helper') + ' · ' + time), el('p', '', text));
    return n;
  }
  function attempt(s, node, text) {
    const st = node.querySelector('.lm-st');
    node.dataset.state = 'sending'; st.replaceChildren('Sending…');
    const slow = S.net === 'slow';
    setTimeout(() => {
      if (S.net === 'off') {
        node.dataset.state = 'failed';
        const again = button('btn xs lm-retry', 'Retry'); again.onclick = () => attempt(s, node, text);
        st.replaceChildren('Not sent', el('span', '', ' · '), again);
        return;
      }
      node.dataset.state = 'sent'; st.replaceChildren('Sent');
      addTerm(s, [['you', '> ' + text], ['', '']]);
      answer(s, text);
    }, S.net === 'off' ? 1200 : slow ? 4000 : 600);
  }
  /* a chat takes its name from its first question; cards, tabs, chips and the pane title all show it */
  function nameChat(s, text) {
    if (s.kind !== 'chat' || s.named) return;
    const a = D.chat.answers.find(x => x.when.test(text));
    let n = a ? a.name : text.replace(/[?.!]+$/, '').split(/\s+/).slice(0, 4).join(' ');
    if (n.length > 28) n = n.slice(0, 27).trimEnd() + '…';
    s.named = true; s.title = s.tab = n.charAt(0).toUpperCase() + n.slice(1);
    if (s.el) { s.el.setAttribute('aria-label', s.title); s.el.querySelector('.lm-pane-t b').textContent = s.title; }
    changed();
  }
  function send(s, text) {
    nameChat(s, text);
    const node = msgNode('y', clock(), text), st = el('span', 'meta lm-st'); st.setAttribute('role', 'status');
    node.append(st); node.classList.add('lm-new');
    if (s.tries) s.tries.remove();
    if (s.askCard) { s.askCard.remove(); s.askCard = null; }
    s.log.append(node); toEnd(s.log);
    attempt(s, node, text);
  }
  /* after "Sent": one quiet line "Helper is thinking…" with the kit's small dots, until the answer starts; then its
     words come in a few at a time (all at once with reduced motion) */
  function answer(s, text) {
    const a = s.kind === 'ticket' ? D.chat.thanks : (D.chat.answers.find(x => x.when.test(text)) || D.chat.other[s.turn++ % D.chat.other.length]);
    const node = msgNode('h', clock(), ''), p = node.querySelector('p'); node.classList.add('lm-new');
    const think = el('p', 'live-ev meta lm-think'); think.setAttribute('role', 'status');
    think.innerHTML = '<span>Helper is thinking…</span><span class="msg-dots" aria-hidden="true"><i></i><i></i><i></i></span>';
    s.log.append(think); toEnd(s.log);
    setTimeout(() => addTerm(s, a.term), 400);
    setTimeout(() => {
      think.remove(); s.log.append(node); toEnd(s.log);
      const done = () => { p.textContent = a.text; toEnd(s.log); addTerm(s, [['', ''], ['', '⏺ ' + a.text.split('\n')[0]], ['', '']]); };
      if (calm()) return done();
      const parts = a.text.split(/(\s+)/); let i = 0;
      p.textContent = '';
      const tick = setInterval(() => { i += 2; p.textContent = parts.slice(0, i).join(''); toEnd(s.log); if (i >= parts.length) { clearInterval(tick); done(); } }, 40);
    }, 1400);
  }

  /* the box you write in; Enter sends, Shift+Enter makes a new line. It empties at once, the message is already above. */
  function composer(placeholder, onSend, sendWord) {
    const box = el('div', 'composer-box lm-box'), form = el('form'), id = 'lm-f' + (++S.seq);
    const lab = el('label', 'sr-only', placeholder); lab.htmlFor = id;
    const ta = el('textarea', 'composer-field'); ta.id = id; ta.rows = 1; ta.placeholder = placeholder;
    const foot = el('div', 'composer-foot'), go = button('btn primary sm', ic('send') + `<span>${sendWord || 'Send'}</span>`); go.type = 'submit';
    const paint = () => { if (ta.value.trim()) delete go.dataset.state; else go.dataset.state = 'empty'; };
    foot.append(el('span', 'grow'), el('span', 'meta composer-keys', 'Enter to send'), go);
    form.append(lab, ta, foot); box.append(form); paint();
    ta.addEventListener('input', paint);
    ta.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); } });
    form.addEventListener('submit', e => { e.preventDefault(); const text = ta.value.trim(); if (!text) return; ta.value = ''; paint(); onSend(text); ta.focus(); });
    return {box, ta, foot, go, paint};
  }
  const tryChips = (words, onPick) => { const row = el('div', 'lm-tries'); words.forEach(w => { const b = button('chip-btn', ''); b.textContent = w; b.onclick = () => onPick(w); row.append(b); }); return row; };

  /* Chat and Terminal are two views of one session: both stay in the page, so the place you scrolled to and the
     words you typed are still there when you come back */
  function setView(s, v) {
    if (!helper(s) || s.view === v) return;
    s.scroll[s.view] = scroller(s).scrollTop;
    s.view = v; s.el.dataset.view = v;
    s.log.hidden = v !== 'chat'; s.termEl.hidden = v !== 'term';
    scroller(s).scrollTop = s.scroll[v] ?? 1e6;
    s.el.querySelectorAll('[data-view-btn]').forEach(b => { const on = b.dataset.viewBtn === v; b.setAttribute(b.getAttribute('role') === 'tab' ? 'aria-selected' : 'aria-pressed', String(on)); });
    const flip = s.el.querySelector('[data-view-flip]');
    if (flip) flip.innerHTML = v === 'chat' ? ic('terminal') + '<span>Show terminal</span>' : ic('chat') + '<span>Show chat</span>';
  }

  /* the pane of one session, built once and kept */
  function pane(s) {
    if (s.el) return s.el;
    const p = s.el = el('section', 'lm-pane'); p.dataset.kind = s.kind; p.dataset.view = s.view; p.setAttribute('aria-label', s.title);
    const h = el('header', 'lm-pane-h'), back = button('btn ghost icon sm lm-back-btn', ic('chevron-left'), 'Back to Live'), t = el('div', 'lm-pane-t');
    back.onclick = () => hide(s);
    if (s.key) t.append(el('span', 'wall-key', s.key));
    t.append(el('b', '', s.title), el('span', 'meta', s.sub));
    h.append(back, t);
    if (helper(s)) {
      if (draft === 'B') { const f = button('btn ghost sm lm-flip', ''); f.dataset.viewFlip = ''; f.onclick = () => setView(s, s.view === 'chat' ? 'term' : 'chat'); h.append(f); }
      else {
        const viewSwitch = asTabs => {
          const sw = el('div', asTabs ? 'tabs lm-views' : 'segmented live-view'); sw.setAttribute('role', asTabs ? 'tablist' : 'group'); sw.setAttribute('aria-label', 'View');
          [['chat', 'Chat'], ['term', 'Terminal']].forEach(([v, w]) => { const b = button(asTabs ? '' : 'btn', w); b.dataset.viewBtn = v; if (asTabs) { b.setAttribute('role', 'tab'); b.setAttribute('aria-selected', String(s.view === v)); } else b.setAttribute('aria-pressed', String(s.view === v)); b.onclick = () => setView(s, v); sw.append(b); });
          return sw;
        };
        h.append(viewSwitch(draft === 'C'));
        if (draft === 'C') { const ph = viewSwitch(false); ph.classList.add('lm-seg-phone'); h.append(ph); }  // phone: one full-width switch
      }
    }
    const x = button('btn ghost icon sm lm-close', ic('x'), 'Close'); x.onclick = () => hide(s); h.append(x);
    const body = el('div', 'lm-pane-b');
    // terminal view: the helper's own screen, or the plain shell
    const term = s.termEl = el('div', 'term lm-term'), tb = el('div', 'term-bar');
    tb.append(el('span', 'term-say meta', helper(s) ? 'Watching · select text to copy it' : 'Your keys go to this terminal'));
    s.screen = el('div', 'term-screen'); s.screen.tabIndex = 0; s.screen.setAttribute('aria-label', s.title + ', terminal');
    s.pre = el('pre', 'lm-lines'); const had = s.term; s.term = []; s.screen.append(s.pre); addTerm(s, had);
    if (helper(s)) s.screen.append(el('p', 'lm-prompt', '> '));
    else {
      const f = el('form', 'lm-cmd'), lab = el('label', '', D.shell.prompt), inp = el('input'); inp.id = 'lm-c' + s.id; lab.htmlFor = inp.id;
      inp.autocomplete = 'off'; inp.spellcheck = false; inp.setAttribute('autocapitalize', 'off'); inp.placeholder = 'type a command, e.g. ' + D.shell.tries[1];
      f.append(lab, inp); f.addEventListener('submit', e => { e.preventDefault(); const c = inp.value.trim(); if (!c) return; inp.value = ''; run(s, c); });
      s.screen.append(f); s.input = inp;
    }
    term.append(tb, s.screen);
    if (helper(s)) {
      s.log = el('div', 'live-chat lm-log'); s.log.setAttribute('role', 'log'); s.log.tabIndex = 0; s.log.setAttribute('aria-label', 'Chat with the helper, newest at the bottom');
      s.first.forEach(([w, time, text]) => s.log.append(msgNode(w, time, text)));
      if (s.ask) {
        const card = s.askCard = el('div', 'live-ask lm-ask-card'), opts = el('div', 'live-ask-opts');
        card.append(el('p', 'live-ask-q', 'When a board is picked on the map, should the list jump to it?'));
        ['Jump to it', 'Stay where it is'].forEach((w, i) => { const b = button('btn sm' + (i ? '' : ' primary'), w); b.onclick = () => send(s, w); opts.append(b); });
        card.append(opts); s.log.append(card);
      }
      body.append(s.log); s.log.hidden = s.view !== 'chat'; term.hidden = s.view !== 'term';
    }
    body.append(term); p.append(h, body);
    if (helper(s) && draft !== 'B') {
      const c = composer(s.kind === 'chat' ? 'Ask the helper anything…' : 'Write to the helper…', text => send(s, text));
      s.ta = c.ta;
      if (s.kind === 'chat' && !s.first.length) { s.tries = tryChips(D.chat.tries, w => { c.ta.value = w; c.paint(); c.ta.focus(); }); s.log.append(s.tries); }
      p.append(c.box);
    }
    const flip = p.querySelector('[data-view-flip]'); if (flip) flip.innerHTML = ic('terminal') + '<span>Show terminal</span>';
    return p;
  }
  /* put a session's pane into a place; a pane that leaves keeps the spot it was scrolled to */
  const scroller = s => (s.view === 'chat' ? s.log : s.screen);
  function mount(host, s, other) {
    const old = host.lmNow; if (old && old.el) old.scroll[old.view] = scroller(old).scrollTop;
    host.replaceChildren(...(s ? [pane(s)] : other ? [other] : [])); host.lmNow = s || null;
    if (s) scroller(s).scrollTop = s.scroll[s.view] ?? 1e6;
  }
  const focusIn = s => { const f = s.ta || s.input; if (f && window.matchMedia('(min-width: 721px)').matches) f.focus({preventScroll: true}); };
  const ticketSession = t => S.list.find(s => s.key === t.key) || make('ticket', t);
  function start(kind) {
    closePop(false);
    const s = (kind === 'manager' && S.list.find(x => x.kind === 'manager')) || make(kind);
    changed(); show(s); focusIn(s);
    return s;
  }

  /* ---------- the wall as it is today, kept short: one summary line, a filter, the bands ---------- */
  const SYM = {'needs-you': '◆', working: '●', idle: '◐'};
  function wall(host, opts) {
    const need = D.tickets.filter(t => t.s === 'needs-you').length, work = D.tickets.length - need;
    host.innerHTML = `<div class="wall"><div class="wall-body"><div class="wall-sum"><p class="wall-hero"><span class="wall-st" data-s="needs-you"><span class="wall-sym" aria-hidden="true">◆</span>${need} needs you</span><span class="wall-st" data-s="working"><span class="wall-sym" aria-hidden="true">●</span>${work} working</span></p><p class="meta" data-lm-count></p></div></div>
<div class="wall-tools"><label class="sr-only" for="lm-filter">Filter sessions</label><input class="input" id="lm-filter" type="search" placeholder="Filter by name, ticket or status" autocomplete="off"></div>
<div class="wall-body"><div class="wall-bands">${opts.yours ? '<section class="wall-band" data-band="pin" data-lm-yours></section>' : ''}<section class="wall-band" data-band="need" aria-label="Needs you and working (${D.tickets.length})"><h2 class="wall-bh"><button type="button" class="wall-bt" aria-expanded="true"><span class="wall-chev" aria-hidden="true">▾</span>Needs you and working (${D.tickets.length})</button></h2><div class="wall-tiles" data-lm-tickets></div></section></div></div></div>`;
    const tiles = host.querySelector('[data-lm-tickets]');
    D.tickets.forEach(t => {
      const a = el('article', 'wall-tile'); a.dataset.s = t.s;
      const pct = Math.round(t.steps[0] / t.steps[1] * 100);
      a.innerHTML = `<button type="button" class="wall-open" aria-label="Open ${t.key}, ${t.short}, ${t.word}"><span class="wall-th"><span class="wall-st" data-s="${t.s}"><span class="wall-sym" aria-hidden="true">${SYM[t.s]}</span>${t.word}</span><span class="wall-key">${t.key}</span></span><span class="wall-tt">${t.title}</span><span class="wall-now">${t.now}</span>${t.s === 'working' ? '<span class="wall-peek" aria-hidden="true"></span>' : ''}</button><span class="wall-meta meta"><span>Helper · ${t.model}</span><span>${t.open}</span></span><span class="wall-foot"><span class="wall-steps"><span class="progress" role="progressbar" aria-label="Tasks done" aria-valuemin="0" aria-valuemax="${t.steps[1]}" aria-valuenow="${t.steps[0]}"><span></span></span><span class="meta">${t.steps[0]} of ${t.steps[1]} tasks</span></span><span class="grow"></span><a class="wall-tk" href="../../ticket/ticket.html">Open ticket</a></span>`;
      a.querySelector('.progress > span').style.setProperty('--value', pct + '%');
      const peek = a.querySelector('.wall-peek'); if (peek) peek.textContent = t.term.filter(l => l[1]).slice(-3).map(l => l[1]).join('\n');
      a.querySelector('.wall-open').onclick = () => { const s = ticketSession(t); changed(); show(s); };
      tiles.append(a);
    });
    host.addEventListener('click', e => { const b = e.target.closest('.wall-bt'); if (!b) return; const open = b.getAttribute('aria-expanded') !== 'true'; b.setAttribute('aria-expanded', String(open)); b.querySelector('.wall-chev').textContent = open ? '▾' : '▸'; b.closest('.wall-band').querySelector('.wall-tiles').hidden = !open; });
    host.querySelector('#lm-filter').addEventListener('input', e => { const w = e.target.value.trim().toLowerCase(); host.querySelectorAll('.wall-tile').forEach(t => { t.hidden = !!w && !t.textContent.toLowerCase().includes(w); }); });
    const count = () => { const n = D.tickets.length + S.list.filter(s => s.kind !== 'ticket').length; host.querySelector('[data-lm-count]').textContent = n + ' sessions'; };
    /* A: your own terminals and helpers, each its own card */
    const yours = host.querySelector('[data-lm-yours]');
    const drawYours = () => {
      count(); if (!yours) return;
      const own = S.list.filter(s => s.kind !== 'ticket');
      yours.setAttribute('aria-label', 'Terminals and chats (' + own.length + ')');
      yours.innerHTML = `<h2 class="wall-bh"><button type="button" class="wall-bt" aria-expanded="true"><span class="wall-chev" aria-hidden="true">▾</span>Terminals and chats (${own.length})</button></h2><div class="wall-tiles"></div>`;
      own.forEach(s => {
        const a = el('article', 'wall-tile'); a.dataset.s = 'idle'; if (S.cur === s) a.dataset.cur = '';
        a.innerHTML = `<button type="button" class="wall-open"><span class="wall-th"><span class="wall-st" data-s="idle"><span class="wall-sym" aria-hidden="true">◐</span>Open</span><span class="wall-key"></span></span><span class="wall-tt"></span><span class="wall-now"></span></button>`;
        a.querySelector('.wall-key').textContent = helper(s) ? s.sub.split(' · ').slice(0, 2).join(' · ') : s.sub;
        a.querySelector('.wall-tt').textContent = s.title;
        a.querySelector('.wall-now').textContent = helper(s) ? D.kinds[s.kind].what + '.' : 'A shell in the workspace folder.';
        a.querySelector('.wall-open').onclick = () => { show(s); focusIn(s); };
        yours.querySelector('.wall-tiles').append(a);
      });
    };
    drawYours();
    return drawYours;
  }

  /* a two-line row of a start menu: icon, name, one quiet line, and a word on the right */
  function row(icon, name, what, right, go) {
    const b = button('menu-item lm-row', `${ic(icon, 18)}<span class="lm-row-t"><b></b><span class="meta"></span></span><span class="grow"></span><span class="meta lm-row-r"></span>`);
    b.querySelector('b').textContent = name; b.querySelector('.lm-row-t .meta').textContent = what; b.querySelector('.lm-row-r').textContent = right || '';
    if (!what) b.querySelector('.lm-row-t .meta').remove();
    b.onclick = go; return b;
  }
  const group = (name, cost, costKey) => { const p = el('p', 'eyebrow lm-gh'); p.append(el('span', '', name)); if (cost) { const c = el('span', 'meta', cost); if (costKey) c.dataset.lmCost = ''; p.append(c); } return p; };
  const K = D.kinds;

  /* ================= A · One New menu ================= */
  function initA() {
    root.innerHTML = HEAD + '<div class="lm-split"><div class="lm-main"></div><aside class="lm-side" aria-label="Open session" hidden></aside></div>';
    const acts = el('div', 'actions'), side = root.querySelector('.lm-side');
    const neu = button('btn primary', ic('plus') + '<span>New</span>');
    acts.append(anchor(neu)); root.querySelector('.page-heading').append(acts);
    make('terminal');  // Terminal 1 is open
    const drawYours = wall(root.querySelector('.lm-main'), {yours: true});
    changed = drawYours;
    show = s => { S.cur = s; side.hidden = false; mount(side, s); document.body.dataset.pane = 'open'; drawYours(); };
    hide = () => { S.cur = null; mount(side, null); side.hidden = true; delete document.body.dataset.pane; drawYours(); neu.focus(); };
    neu.onclick = () => openPop(neu, 'New', (view, fill) => {
      if (view === 'model') return picker(() => fill('main'), () => fill('main'));
      const foot = el('div', 'lm-menu-foot'), c = chip(); c.onclick = () => fill('model');
      foot.append(el('span', 'meta', 'Helpers run on'), c);
      const hr = el('hr', 'lm-hr');
      return [group('Helpers', costWord(), true),
        row(K.chat.icon, K.chat.title, K.chat.what, '', () => start('chat')),
        row(K.empty.icon, K.empty.title, K.empty.what, '', () => start('empty')),
        group('Terminals', K.terminal.cost),
        ...S.list.filter(s => s.kind === 'terminal').map(s => row('terminal', s.title, '', 'Open · go to it', () => { closePop(false); show(s); focusIn(s); })),
        row('plus', 'New terminal', '', '', () => start('terminal')),
        hr, row(K.manager.icon, K.manager.title, K.manager.what + '. ' + K.manager.cost + '.', '', () => start('manager')),
        foot];
    }, 'lm-menu');
  }

  /* ================= B · Ask box first ================= */
  function initB() {
    root.innerHTML = HEAD + '<section class="lm-ask" aria-label="Ask a helper or run a command"></section><div class="lm-openrow" aria-label="Open now"></div><div class="lm-under"></div><div class="lm-main"></div>';
    const ask = root.querySelector('.lm-ask'), openRow = root.querySelector('.lm-openrow'), under = root.querySelector('.lm-under');
    const B = {mode: 'chat', term: make('terminal')};
    const c = composer('Ask a helper anything…', text => {
      if (!S.cur) { S.cur = make('chat'); place(); }
      send(S.cur, text);
      if (window.matchMedia('(max-width: 720px)').matches) ask.scrollIntoView({block: 'start', behavior: calm() ? 'auto' : 'smooth'});  // the box and the new message both in view
    });
    c.box.classList.add('lm-big'); c.ta.rows = 2;
    // the switch on the box, and More beside it
    const top = el('div', 'lm-box-top'), seg = el('div', 'segmented'); seg.setAttribute('role', 'group'); seg.setAttribute('aria-label', 'What the box does');
    const bChat = button('btn', ic('chat') + '<span>Chat</span>'), bTerm = button('btn', ic('terminal') + '<span>Terminal</span>'); bTerm.dataset.tip = '⌘I';  // the shortcut shows on hover and focus only
    bChat.onclick = () => setMode('chat'); bTerm.onclick = () => setMode('term'); seg.append(bChat, bTerm);
    const more = button('btn ghost sm', '<span>More</span>' + ic('chevron-down', 14));
    more.onclick = () => openPop(more, 'More', () => [
      row(K.empty.icon, K.empty.title, K.empty.what + '. ' + costWord() + '.', '', () => start('empty')),
      el('hr', 'lm-hr'),
      row(K.manager.icon, K.manager.title, K.manager.what + '. ' + K.manager.cost + '.', '', () => start('manager'))], 'lm-menu');
    top.append(seg, el('span', 'grow'), anchor(more)); c.box.querySelector('form').prepend(top);
    // the foot: what a helper runs on (Chat) or which terminal gets the command (Terminal), and what it costs
    const slot = el('span', 'lm-anchor'), cost = el('span', 'meta lm-cost'), model = chip(), tchip = button('chip-btn lm-chip', '');
    model.setAttribute('aria-haspopup', 'dialog'); tchip.setAttribute('aria-haspopup', 'dialog');
    model.onclick = () => openPop(model, 'Helpers run on', () => picker(() => closePop()), 'lm-pop-left');
    tchip.onclick = () => openPop(tchip, 'Terminal', () => [
      ...S.list.filter(s => s.kind === 'terminal').map(s => row('terminal', s.title, '', s === B.term ? 'This one' : '', () => { closePop(false); B.term = s; setMode('term', true); })),
      row('plus', 'New terminal', '', K.terminal.cost, () => { closePop(false); B.term = make('terminal'); setMode('term', true); })], 'lm-pop-left');
    c.foot.prepend(slot, cost);
    /* the page's main job stays in view: what needs you, one click away */
    const waits = D.tickets.filter(t => t.s === 'needs-you'), w0 = waits[0];
    const need = button('lm-needline', `<span class="wall-st" data-s="needs-you"><span class="wall-sym" aria-hidden="true">◆</span>${waits.length} needs you</span><span class="meta" aria-hidden="true">·</span><span class="wall-key">${w0.key}</span><span class="truncate">${w0.short}</span><span aria-hidden="true">→</span>`);
    need.onclick = () => { const s = ticketSession(w0); changed(); show(s); };
    const tries = el('div'); ask.append(need, c.box, tries);

    function place() {
      const s = B.mode === 'term' ? B.term : S.cur;
      mount(under, s);
      c.ta.placeholder = S.cur ? (S.cur.key ? 'Write to the helper on ' + S.cur.key + '…' : 'Write to the helper…') : 'Ask a helper anything…';
      c.box.querySelector('label').textContent = c.ta.placeholder;
      // every open terminal and helper, one click away
      openRow.replaceChildren(el('span', 'meta', 'Open now'));
      tries.hidden = B.mode === 'chat' && !!S.cur;
      const own = S.list.filter(s2 => s2.kind !== 'ticket' || s2 === S.cur);
      own.forEach(s2 => { const b = button('chip-btn' + (s2 === s ? ' sel' : ''), ''); b.textContent = s2.tab; b.setAttribute('aria-pressed', String(s2 === s)); b.onclick = () => { if (helper(s2)) { S.cur = s2; setMode('chat', true); } else { B.term = s2; setMode('term', true); } }; openRow.append(b); });
      if (S.cur) { const n = button('chip-btn dash', ic('plus', 14) + '<span>New chat</span>'); n.onclick = () => { S.cur = null; setMode('chat', true); c.ta.focus(); }; openRow.append(n); }
      const nt = button('chip-btn dash', ic('plus', 14) + `<span>New terminal</span><span class="n">${K.terminal.cost}</span>`); nt.onclick = () => { B.term = make('terminal'); setMode('term'); }; openRow.append(nt);
    }
    function setMode(m, keep) {
      B.mode = m;  // in Terminal the box has no field of its own: the terminal under it takes the keys
      bChat.setAttribute('aria-pressed', String(m === 'chat')); bTerm.setAttribute('aria-pressed', String(m === 'term'));
      c.box.dataset.mode = m;
      tchip.innerHTML = `<span>${B.term.title}</span>` + ic('chevron-down', 14);
      slot.replaceChildren(m === 'term' ? tchip : model);
      if (m === 'term') { delete cost.dataset.lmCost; cost.textContent = K.terminal.cost; } else { cost.dataset.lmCost = ''; cost.textContent = costWord(); }
      tries.replaceChildren(tryChips(m === 'term' ? D.shell.tries : D.chat.tries, w => { if (B.mode === 'term') { B.term.input.value = w; B.term.input.focus(); } else { c.ta.value = w; c.paint(); c.ta.focus(); } }));
      place();
      if (m === 'term') { if (keep) focusIn(B.term); else B.term.input.focus({preventScroll: true}); }
      else if (!keep) c.ta.focus({preventScroll: true});
    }
    changed = place;
    show = s => { if (helper(s)) { S.cur = s; setMode('chat', true); } else { B.term = s; setMode('term', true); } under.scrollIntoView({block: 'nearest', behavior: calm() ? 'auto' : 'smooth'}); };
    hide = s => { if (s === S.cur) S.cur = null; place(); };
    document.addEventListener('keydown', e => { if ((e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'i') { e.preventDefault(); setMode(B.mode === 'chat' ? 'term' : 'chat'); } });
    wall(root.querySelector('.lm-main'), {});
    setMode('chat', true);
  }

  /* ================= C · Tabs ================= */
  function initC() {
    root.innerHTML = HEAD + '<div class="lm-tabsrow"><div class="tabs lm-strip" role="tablist" aria-label="Open sessions"></div></div><div class="lm-panel" role="tabpanel"></div>';
    const strip = root.querySelector('.lm-strip'), panel = root.querySelector('.lm-panel'), over = el('div', 'lm-main');
    const plus = button('btn outline icon lm-plus', ic('plus'), 'New'); root.querySelector('.lm-tabsrow').append(anchor(plus));
    make('terminal'); make('terminal');
    const chat = make('chat'), a0 = D.chat.answers[0];
    chat.first = [['y', '15:44', D.chat.tries[0]], ['h', '15:44', a0.text]]; chat.title = chat.tab = a0.name; chat.named = true;
    chat.term.push(['you', '> ' + D.chat.tries[0]], ['', ''], ...a0.term, ['', ''], ['', '⏺ ' + a0.text.split('\n')[0]], ['', '']);
    make('ticket', D.tickets[0]);
    const count = wall(over, {});
    function tabs() {
      strip.replaceChildren();
      [null, ...S.list].forEach(s => {
        const w = el('span', 'lm-tab'), b = button('', ''); b.setAttribute('role', 'tab'); b.setAttribute('aria-selected', String(S.cur === s));
        if (s && s.state === 'needs-you') { const d = el('span', 'wall-sym lm-need', '◆'); d.setAttribute('aria-label', 'Needs you'); b.append(d); }
        b.append(el('span', '', s ? s.tab : 'Overview')); b.onclick = () => show(s); w.append(b);
        if (s) { const x = button('lm-x', ic('x', 14), 'Close ' + s.tab); x.onclick = () => { const i = S.list.indexOf(s); S.list.splice(i, 1); if (S.cur === s) S.cur = S.list[i - 1] || S.list[i] || null; show(S.cur); }; w.append(x); }
        else w.append(el('span', 'lm-x lm-x-gap'));  // the same room on every tab, so the gaps are even
        strip.append(w);
      });
      count();
    }
    show = s => { S.cur = s || null; mount(panel, s, over); tabs(); const on = strip.querySelector('[aria-selected=true]'); if (on) on.parentNode.scrollIntoView({block: 'nearest', inline: 'nearest'}); };
    hide = () => show(null); changed = tabs;
    /* the "+" sheet: three big choices, the manager as a small link under them */
    plus.onclick = () => openPop(plus, 'New', (view, fill) => {
      if (view === 'model') return picker(() => fill('main'), () => fill('main'));
      const grid = el('div', 'lm-tiles');
      [['terminal', 'Terminal ' + (S.terms + 1), K.terminal.cost, false], ['empty', 'Helper', '', true], ['chat', 'Chat', '', false]].forEach(([kind, name, costLine, withChip]) => {
        const t = el('div', 'lm-tile'), go = button('lm-tile-go', `${ic(K[kind].icon, 24)}<b></b><span class="meta"></span>`);
        go.querySelector('b').textContent = name; go.querySelector('.meta').textContent = K[kind].what;
        go.onclick = () => start(kind); t.append(go);
        const f = el('div', 'lm-tile-f');
        if (withChip) { const c = chip(); c.onclick = () => fill('model'); f.append(c); }
        const cl = el('span', 'meta', costLine || costWord()); if (!costLine) cl.dataset.lmCost = ''; f.append(cl);
        t.append(f); grid.append(t);
      });
      const m = el('p', 'lm-mgr'), link = button('btn ghost sm', ic(K.manager.icon) + '<span>Start the manager</span>'); link.onclick = () => start('manager');
      m.append(link, el('span', 'meta', K.manager.what + '. ' + K.manager.cost + '.'));
      return [grid, m];
    }, 'lm-sheet');
    show(null);
  }

  ({A: initA, B: initB, C: initC})[draft]();
})();
