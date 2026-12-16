/* ORCH-4303 drafts A, B, C: run a command the helper suggests right in the Live chat, and see there what happens,
   without the side terminal. The page is one ticket session of Live in Chat view (the product's live-chat, live-cmd
   and live-run looks; the small terminal is the run card's from ORCH-3600). The drafts differ in where the command
   runs: A a small terminal in the message, B one click with the output in the chat, C a list above the message box.
   Nothing runs for real: data.js holds what each command prints, and it is played back line by line.
   Page address: ?state=typed|running|password|terminal|done|failed|stopped|all (the "Try" line, and for the pictures). */
(() => {
  'use strict';
  const D = window.D4303, q = new URLSearchParams(location.search), draft = document.body.dataset.draft, T = D.ticket, C = D.commands;
  const state = q.get('state') || '';
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
  const ic = (name, px = 16) => (window.icon ? window.icon(name, px) : '');
  const mark = name => { const s = el('span', 'dz-mark'); s.innerHTML = ic(name, 16); s.setAttribute('aria-hidden', 'true'); return s; };
  const btn = (cls, word, on) => { const b = el('button', 'btn ' + cls, word); b.type = 'button'; if (on) b.onclick = on; return b; };
  const say = text => { if (window.UI && UI.toast) UI.toast(text); const l = document.getElementById('dz-live'); if (l) l.textContent = text; };
  const shown = cmd => cmd.replace(/^!\s*/, '');   // run here, a "!command" is just the command
  document.title = T.title + ' · draft ' + draft + ' · orch';

  /* ---------- the draft bar (draft chrome, not part of the product) ---------- */
  const page = location.pathname.split('/').pop();
  const tries = [['', 'Start'], draft === 'A' ? ['typed', 'Waiting for Enter'] : null, ['running', 'Running'], ['password', 'Asks a password'],
    draft === 'B' ? ['terminal', 'Typing the password'] : null, ['done', 'Done'], ['failed', 'Failed'], ['stopped', 'Stopped'], draft === 'C' ? ['all', 'Run all in order'] : null].filter(Boolean);
  document.getElementById('dz-bar').innerHTML = '<strong>Draft ORCH-4303</strong><a href="index.html">Overview</a>'
    + D.drafts.map(([l, href, name]) => `<a href="${href}"${href === page ? ' aria-current="page"' : ''}>${l} · ${name}</a>`).join('')
    + '<span class="dz-sep" aria-hidden="true"></span><span>Try:</span>'
    + tries.map(([k, w]) => `<a href="${page}${k ? '?state=' + k : ''}"${k === state ? ' aria-current="true"' : ''}>${w}</a>`).join('')
    + '<span class="grow"></span><span>Preview: nothing is saved or sent.</span>';

  /* ---------- a command's run, played back ---------- */
  const runs = {};
  const runOf = key => runs[key] || (runs[key] = {key, def: C[key], st: 'idle', out: [], i: 0, pw: false, open: false, term: false, focus: false, timer: 0, at: '', subs: [], onEnd: null});
  const changed = r => r.subs.slice().forEach(f => f(r));
  const ended = r => { r.at = T.clock; changed(r); if (r.onEnd) { const f = r.onEnd; r.onEnd = null; f(r); } };
  function tick(r) {
    const d = r.def;
    if (d.password && !r.pw) { r.st = 'password'; return changed(r); }
    if (r.i < d.lines.length) { r.out.push(d.lines[r.i++]); changed(r); r.timer = setTimeout(() => tick(r), d.ms); return; }
    r.st = d.exit ? 'failed' : 'done'; r.open = !!d.exit; ended(r);
  }
  function start(r) { clearTimeout(r.timer); Object.assign(r, {out: [], i: 0, pw: false, term: draft === 'A', st: 'running', open: true}); changed(r); r.timer = setTimeout(() => tick(r), r.def.ms); }
  function stop(r) { clearTimeout(r.timer); r.st = 'stopped'; r.open = false; ended(r); }
  function password(r) { r.pw = true; r.st = 'running'; r.out.push('Password:'); changed(r); r.timer = setTimeout(() => tick(r), r.def.ms); }
  /* for the "Try" line and the pictures: a run that is already at its end, at its password or stopped halfway */
  function jump(r, how) {
    clearTimeout(r.timer); Object.assign(r, {out: [], i: 0, pw: false, term: draft === 'A', open: true});
    if (how === 'password') { r.st = 'password'; return changed(r); }
    if (how === 'stop') { r.out = r.def.lines.slice(0, 3); r.i = r.out.length; return stop(r); }
    r.out = (r.def.password ? ['Password:'] : []).concat(r.def.lines); r.i = r.def.lines.length; r.st = r.def.exit ? 'failed' : 'done'; r.open = !!r.def.exit; ended(r);
  }
  const live = r => r.st === 'typed' || r.st === 'running' || r.st === 'password';
  const over = r => r.st === 'done' || r.st === 'failed' || r.st === 'stopped';

  /* ---------- the small terminal (the run card's look, ORCH-3600) ---------- */
  function term(r) {
    const st = r.st, t = el('div', 'term run-out run-term' + (st === 'typed' || st === 'password' ? ' is-waiting' : '')), h = el('div', 'term-h'), right = el('span', 'run-right'), b = el('div', 'term-b');
    t.tabIndex = 0; t.setAttribute('role', 'group'); t.setAttribute('aria-label', 'Terminal in this chat');
    h.append(el('span', '', 'Terminal in this chat · ' + T.folder));
    if (st === 'running') right.append(el('span', 'spinner'), el('span', '', 'Running'));
    else right.textContent = {typed: 'Waiting for your Enter', password: 'Waiting for your password', done: 'Exit 0', failed: 'Exit ' + r.def.exit, stopped: 'Stopped'}[st] || '';
    right.setAttribute('role', 'status'); h.append(right);
    b.append(el('div', 'c', '$ ' + shown(r.def.cmd) + (st === 'typed' ? ' ▍' : '')));
    r.out.forEach(x => b.append(el('div', st === 'failed' ? 'run-err' : st === 'done' && x !== 'Password:' ? 'ok' : '', x)));
    if (st === 'password') {
      const f = el('form', 'c dz-pw'), id = 'dz-pw-' + r.key, l = el('label', '', 'Password:'), i = el('input', 'dz-pwin'), go = el('button', 'btn sm', 'Enter');
      l.htmlFor = id; i.id = id; i.type = 'password'; i.autocomplete = 'off'; i.setAttribute('aria-describedby', id + '-h'); go.type = 'submit';
      f.append(l, i, go); f.onsubmit = e => { e.preventDefault(); r.focus = true; password(r); }; b.append(f);
    }
    if (st === 'done' && !r.def.lines.length) b.append(el('div', '', '(it printed nothing)'));
    if (st === 'stopped') b.append(el('div', '', '^C'));
    t.onkeydown = e => {
      if (e.target !== t) return;
      if (e.key === 'Enter' && r.st === 'typed') { e.preventDefault(); r.focus = true; start(r); }
      if (e.key === 'c' && e.ctrlKey && r.st === 'running') { e.preventDefault(); r.focus = true; stop(r); }
    };
    t.append(h, b); return t;
  }
  const pwHelp = r => { const p = el('p', 'meta dz-help', 'Type your Mac password and press Enter. It goes only to this command: never to the helper, never onto the ticket.'); p.id = 'dz-pw-' + r.key + '-h'; return p; };
  /* the output as the chat shows it (the product's look for a "!" command's output, ORCH-3272) */
  function outBox(r) {
    const text = r.out.length ? r.out.join('\n') : r.st === 'running' ? 'Started…' : r.st === 'done' ? '(it printed nothing)' : '(nothing yet)';
    const p = el('pre', 'live-job-out' + (r.st === 'failed' ? ' run-err' : ''), text); p.tabIndex = 0; p.setAttribute('aria-label', 'What it printed'); return p;
  }
  /* one line once it ended: "Ran at 11:42 · exit 0 · Show output" */
  function ranLine(r, showOut) {
    const p = el('p', 'dz-ran'), st = r.st; p.dataset.st = st; p.setAttribute('role', 'status');
    p.append(mark(st === 'done' ? 'check' : st === 'failed' ? 'x' : 'stop'),
      el('span', '', st === 'stopped' ? 'Stopped at ' + r.at : 'Ran at ' + r.at + ' · exit ' + r.def.exit + (st === 'failed' ? ' · It did not work' : '')));
    if (showOut !== false) { const b = btn('ghost sm dz-toggle', r.open ? 'Hide output' : 'Show output', () => { r.open = !r.open; r.focus = true; changed(r); }); b.setAttribute('aria-expanded', String(r.open)); p.append(b); }
    return p;
  }
  const changesLine = r => { const p = el('p', 'meta dz-changes'); p.append(mark('shield'), el('span', '', r.def.changes)); return p; };
  /* after a redraw that the person caused, the focus goes where the next step is */
  function refocus(r, box) {
    if (!r.focus) return; r.focus = false;
    const f = box.querySelector(r.st === 'password' ? '.dz-pwin' : r.st === 'typed' ? '.run-term' : '[data-next], .dz-toggle, .btn');
    if (f) f.focus({preventScroll: false});
  }

  /* ---------- A · Terminal in the message ---------- */
  function cmdA(key) {
    const r = runOf(key), box = el('div', 'dz-cmd');
    const type = () => { r.st = 'typed'; r.out = []; r.focus = true; changed(r); };
    const draw = () => {
      const st = r.st, head = el('div', 'live-cmd'), kids = [head]; box.dataset.st = st;
      head.append(el('code', '', r.def.cmd));
      if (!live(r)) {
        const kind = over(r) ? 'outline' : 'primary', split = el('span', 'dz-split'), run = btn(kind + ' sm', over(r) ? 'Run again' : 'Run here', type), m = el('details', 'menu live-run'), s = el('summary', 'btn ' + kind + ' sm icon'), pop = el('div', 'menu-pop');
        run.dataset.next = '1'; s.innerHTML = ic('chevron-down', 16); s.setAttribute('aria-label', 'Other ways to run it'); pop.setAttribute('role', 'menu'); pop.setAttribute('aria-label', 'Where to run it');
        const here = btn('ghost sm', 'Run here', () => { m.open = false; type(); }), side = btn('ghost sm', 'Type into the side terminal', () => { m.open = false; say('Typed into the side terminal. Press Enter there to run it.'); });
        here.setAttribute('role', 'menuitem'); side.setAttribute('role', 'menuitem'); pop.append(here, side); m.append(s, pop); split.append(run, m); head.append(split);
      }
      if (live(r)) {
        const row = el('div', 'run-row'); kids.push(term(r));
        if (st === 'typed') { const go = btn('primary sm', 'Press Enter', () => { r.focus = true; start(r); }); row.append(go, btn('ghost sm', 'Close', () => { r.st = 'idle'; r.focus = true; changed(r); }), el('span', 'meta', 'Typed, not run yet. Read it, then press Enter.')); }
        else { const s = btn('outline sm', 'Stop', () => { r.focus = true; stop(r); }); s.dataset.next = '1'; row.append(s); }
        if (st === 'password') kids.push(pwHelp(r));
        kids.push(row);
      } else if (over(r)) { kids.push(ranLine(r)); if (r.open) kids.push(term(r)); }
      box.replaceChildren(...kids); refocus(r, box); if (st !== 'idle' && box.isConnected) box.scrollIntoView({block: 'nearest'});
    };
    r.subs.push(draw); draw(); return box;
  }

  /* ---------- B · One click, output in the chat ---------- */
  function cmdB(key) {
    const r = runOf(key), box = el('div', 'dz-cmd');
    const draw = () => {
      const st = r.st, head = el('div', 'live-cmd'), kids = [head]; box.dataset.st = st;
      head.append(el('code', '', r.def.cmd));
      if (!live(r)) { const b = btn((over(r) ? 'outline' : 'primary') + ' sm', over(r) ? 'Run again' : 'Run', () => { r.focus = true; start(r); }); b.dataset.next = '1'; head.append(b); }
      if (st === 'idle' && r.def.changes) kids.push(changesLine(r));
      if (live(r)) {
        const res = el('div', 'dz-res'), h = el('div', 'dz-res-h'), s = btn('outline sm', 'Stop', () => { r.focus = true; stop(r); }); s.dataset.next = '1';
        if (st === 'running') h.append(el('span', 'spinner'), el('strong', '', 'Running')); else h.append(mark('lock'), el('strong', '', 'It asks for your Mac password'));
        h.append(el('span', 'meta dz-where', 'Runs in ' + T.folder), el('span', 'grow'), s); h.setAttribute('role', 'status'); res.append(h);
        if (r.term) { res.append(term(r)); if (st === 'password') res.append(pwHelp(r)); }
        else if (st === 'password') {
          const t = btn('primary sm', 'Type it in a terminal here', () => { r.term = true; r.focus = true; changed(r); });
          res.append(el('p', 'dz-help', 'A password never goes through the chat. Type it in a small terminal that opens here; the helper does not see it.'), t);
        } else res.append(outBox(r));
        kids.push(res);
      } else if (over(r)) { kids.push(ranLine(r)); if (r.open) kids.push(outBox(r)); }
      box.replaceChildren(...kids); refocus(r, box); if (st !== 'idle' && box.isConnected) box.scrollIntoView({block: 'nearest'});
    };
    r.subs.push(draw); draw(); return box;
  }

  /* ---------- C · Steps above the message box ---------- */
  const latest = D.chat.filter(m => m.latest).flatMap(m => m.parts.filter(p => p.c).map(p => p.c));
  let todo = latest.slice(), folded = false, all = false, halt = '', cleared = false;
  const pins = el('div', 'live-ask dz-todo'), listSubs = [];
  const listChanged = () => { drawTodo(); listSubs.forEach(f => f()); };
  const stepWord = r => ({running: 'Running', password: 'Asks for your password', done: 'exit 0 · ' + r.at, failed: 'It did not work · exit ' + r.def.exit, stopped: 'Stopped'})[r.st] || '';
  function runAll() {
    const next = () => {
      const k = todo.find(x => runOf(x).st !== 'done'); if (!k) { all = false; return drawTodo(); }
      const r = runOf(k), n = todo.indexOf(k) + 1, left = () => todo.map((x, i) => [x, i + 1]).slice(n).filter(([x]) => runOf(x).st !== 'done').map(([, i]) => i);
      r.onEnd = x => { if (x.st === 'done') return next(); all = false; halt = 'Stopped at step ' + n + (x.st === 'failed' ? ': it did not work.' : '.') + (l => l.length ? ' ' + (l.length === 1 ? 'Step ' + l[0] + ' did not run.' : l.length + ' steps did not run.') : '')(left()); drawTodo(); };
      start(r);
    };
    all = true; halt = ''; folded = false; next();
  }
  function drawTodo() {
    if (draft !== 'C') return;
    pins.hidden = !todo.length; if (!todo.length) return pins.replaceChildren();
    const rs = todo.map(runOf), doneN = rs.filter(r => r.st === 'done').length, busy = rs.some(live), allDone = doneN === rs.length;
    const card = el('div', 'live-pin'), h = el('div', 'dz-todo-h'), fold = btn('ghost sm icon dz-fold', '', () => { folded = !folded; drawTodo(); pins.querySelector('.dz-fold').focus(); });
    card.setAttribute('role', 'group'); card.setAttribute('aria-label', 'Commands to run');
    fold.innerHTML = ic(folded ? 'chevron-up' : 'chevron-down', 16); fold.setAttribute('aria-expanded', String(!folded)); fold.setAttribute('aria-label', folded ? 'Show the steps' : 'Hide the steps');
    h.append(el('strong', '', 'To run'), el('span', 'meta', allDone ? (rs.length === 1 ? 'It ran' : 'All ' + rs.length + ' ran') : doneN + ' of ' + rs.length + ' done'), el('span', 'grow'));
    if (allDone) h.append(btn('ghost sm', 'Clear the list', () => { todo = []; cleared = true; listChanged(); }));
    else if (rs.length > 1) { const b = btn('primary sm', all ? 'Running in order…' : 'Run all in order', runAll); b.disabled = busy; h.append(b); }
    h.append(fold); card.append(h);
    if (!folded) {
      card.append(el('p', 'meta dz-where', 'From the helper. Each one runs in ' + T.folder));
      const ol = el('ol', 'dz-steps');
      rs.forEach((r, i) => {
        const li = el('li', 'dz-step'), row = el('div', 'dz-step-h'), num = el('span', 'dz-num'), st = r.st; li.dataset.st = st; li.dataset.step = r.key;
        if (st === 'running') num.append(el('span', 'spinner')); else if (st === 'done') num.innerHTML = ic('check', 16); else if (st === 'failed') num.innerHTML = ic('x', 16); else num.textContent = String(i + 1);
        num.setAttribute('aria-label', 'Step ' + (i + 1));
        row.append(num, el('code', 'dz-step-cmd', r.def.cmd));
        const w = stepWord(r); if (w) { const s = el('span', 'meta dz-step-st', w); s.setAttribute('role', 'status'); row.append(s); }
        const acts = el('span', 'dz-step-acts');
        if (live(r)) { const s = btn('outline sm', 'Stop', () => { r.focus = true; stop(r); }); s.dataset.next = '1'; acts.append(s); }
        else {
          if (over(r)) { const t = btn('ghost sm dz-toggle', r.open ? 'Hide output' : 'Show output', () => { r.open = !r.open; r.focus = true; changed(r); }); t.setAttribute('aria-expanded', String(r.open)); acts.append(t); }
          if (st !== 'done') { const b = btn('outline sm', st === 'idle' ? 'Run' : 'Run again', () => { halt = ''; r.focus = true; start(r); }); b.dataset.next = '1'; b.disabled = all; b.setAttribute('aria-label', (st === 'idle' ? 'Run step ' : 'Run step again: ') + (i + 1)); acts.append(b); }
        }
        row.append(acts); li.append(row);
        if (st === 'idle' && r.def.changes) li.append(changesLine(r));
        if (st === 'password') li.append(term(r), pwHelp(r)); else if (st === 'running' || (over(r) && r.open)) li.append(outBox(r));
        ol.append(li);
        if (r.focus) setTimeout(() => refocus(r, li), 0);
      });
      card.append(ol);
      if (halt) { const p = el('p', 'dz-halt', halt); p.setAttribute('role', 'alert'); card.append(p); }
    }
    pins.replaceChildren(card);
    const out = pins.querySelectorAll('.live-job-out'); out.forEach(o => { o.scrollTop = o.scrollHeight; });
  }
  function addToList(key) { if (!todo.includes(key)) { todo.push(key); cleared = false; const r = runOf(key); if (!r.subs.includes(drawTodo)) r.subs.push(drawTodo); } folded = false; listChanged(); }
  function showStep(key) {
    if (folded) { folded = false; drawTodo(); }
    const li = pins.querySelector(`[data-step="${key}"]`); if (!li) return;
    li.scrollIntoView({block: 'nearest'}); li.dataset.flash = '1'; setTimeout(() => { delete li.dataset.flash; }, 1400);
    const b = li.querySelector('.btn'); if (b) b.focus();
  }
  function cmdC(key) {
    const r = runOf(key), box = el('div', 'dz-cmd');
    const draw = () => {
      const head = el('div', 'live-cmd'), n = todo.indexOf(key) + 1, kids = [head];
      head.append(el('code', '', r.def.cmd));
      if (n) { const b = btn('ghost sm dz-jump', 'Step ' + n + ' of ' + todo.length + (r.st === 'done' ? ' · done' : ' · in the list below'), () => showStep(key)); if (r.st === 'done') b.prepend(mark('check')); head.append(b); }
      else if (over(r)) { head.append(btn('outline sm', 'Run again', () => addToList(key))); kids.push(ranLine(r, false)); }
      else head.append(btn('outline sm', 'Add to the list', () => { addToList(key); showStep(key); }));
      box.replaceChildren(...kids);
    };
    r.subs.push(draw); listSubs.push(draw); draw(); return box;
  }

  /* ---------- the Live page: one ticket session in Chat view ---------- */
  const zoom = document.getElementById('dz-live-page');
  zoom.innerHTML = `<h1 class="sr-only">Live: ${T.key} ${T.title}</h1><section class="mw-pane" data-size="lg" data-s="wait" aria-label="${T.key}, ${T.title}">
<header class="mw-ph"><span class="mw-st" data-s="wait"><span class="mw-sym" aria-hidden="true">◆</span>Needs you</span><span class="mw-key">${T.key}</span><span class="mw-pt truncate">${T.title}</span>
<span class="mw-view"><span class="segmented" role="group" aria-label="View"><button class="btn sm" type="button" aria-pressed="true">Chat</button><button class="btn sm" type="button" aria-pressed="false" id="dz-term-view">Terminal</button></span></span>
<a class="btn ghost sm dz-wide-only" href="../../ticket/ticket-idle.html">Open ticket</a></header>
<div class="mw-pb"><div class="mw-pmain"><div class="live-chat" id="dz-chat" role="log" tabindex="0" aria-label="Messages and ticket events of ${T.key}"></div><div id="dz-pins"></div>
<form class="mw-comp" id="dz-comp"><div class="mw-crow"><button class="btn icon ghost" type="button" aria-label="Attach files">${ic('clip', 18)}</button><label class="sr-only" for="dz-msg">Message to the helper on ${T.key}</label><input class="input" id="dz-msg" placeholder="Message the helper" autocomplete="off"><button class="btn icon ghost dz-wide-only" type="button" aria-label="Speak">${ic('mic', 18)}</button><button class="btn primary" type="submit">Send</button></div></form>
</div></div></section>`;
  const chat = document.getElementById('dz-chat'), widget = {A: cmdA, B: cmdB, C: cmdC}[draft];
  const message = m => {
    if (m.w === 'e') { const p = el('p', 'live-ev meta', '✓ ' + m.text + ' · ' + m.t); return p; }
    const a = el('div', 'live-chat-msg'); a.dataset.w = m.w; a.append(el('span', 'meta', (m.w === 'y' ? 'You' : 'Helper') + ' · ' + m.t));
    m.parts.forEach(p => a.append(typeof p === 'string' ? el('p', '', p) : widget(p.c)));
    return a;
  };
  D.chat.forEach(m => chat.append(message(m)));
  if (draft === 'C') { document.getElementById('dz-pins').append(pins); todo.forEach(k => runOf(k).subs.push(drawTodo)); drawTodo(); }
  document.getElementById('dz-term-view').onclick = () => say('The Terminal view shows the helper\'s own screen. It is not part of this draft.');
  document.getElementById('dz-comp').onsubmit = e => { e.preventDefault(); const i = document.getElementById('dz-msg'), t = i.value.trim(); if (!t) return; chat.append(message({w: 'y', t: T.clock, parts: [t]})); i.value = ''; chat.scrollTop = chat.scrollHeight; };

  /* ---------- the "Try" line: open the page in one of its states ---------- */
  const key = {typed: 'unblock', running: 'upgrade', password: 'sudo', terminal: 'sudo', done: 'upgrade', failed: 'status', stopped: 'upgrade'}[state];
  if (key && draft === 'C' && !todo.includes(key)) addToList(key);
  if (state === 'typed') { runOf(key).st = 'typed'; changed(runOf(key)); }
  else if (state === 'running') start(runOf(key));
  else if (state === 'password' || state === 'terminal') { jump(runOf(key), 'password'); if (state === 'terminal') { runOf(key).term = true; changed(runOf(key)); } }
  else if (state === 'done') { jump(runOf('upgrade'), 'done'); jump(runOf('version'), 'done'); }
  else if (state === 'failed') jump(runOf(key), 'done');
  else if (state === 'stopped') jump(runOf(key), 'stop');
  else if (state === 'all' && draft === 'C') runAll();
  requestAnimationFrame(() => {
    chat.scrollTop = chat.scrollHeight;
    const at = key && draft !== 'C' && [...chat.querySelectorAll('.dz-cmd')].find(b => b.dataset.st && b.dataset.st !== 'idle');
    if (at) at.scrollIntoView({block: 'center'});
    const step = key && draft === 'C' && pins.querySelector(`[data-step="${key}"]`); if (step) step.scrollIntoView({block: 'nearest'});
  });
})();
