/* Live mockup state "Run here" (ORCH-4307, built from draft A of ORCH-4303, which the owner picked on 16 Dec): a command
   in a helper's chat message gets Run here; the small terminal of the run card opens right under it with the plain
   line above it, the command typed and waiting for Enter; Stop sits in the terminal's header; a password is typed in
   the terminal line; when it ends the block folds to one line with Show output, a failure says why in one sentence.
   The look is the product's (pages/livechat.js liveCmdBlock, kit widgets.css live-here). Nothing runs: data.js holds
   what each command prints and it is played back.
   Page address: ?state=typed|running|password|done|failed|stopped|row-typed|row-done|row-failed (row: several commands in a row, ORCH-5216) (the state line, and for the pictures). */
(() => {
  'use strict';
  const D = window.RUNHERE, q = new URLSearchParams(location.search), T = D.ticket, C = D.commands;
  const state = q.get('state') || '';
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
  const ic = (name, px = 16) => (window.icon ? window.icon(name, px) : '');
  const mark = name => { const s = el('span', 'live-here-mark'); s.innerHTML = ic(name, 16); s.setAttribute('aria-hidden', 'true'); return s; };
  const btn = (cls, word, on) => { const b = el('button', 'btn ' + cls, word); b.type = 'button'; if (on) b.onclick = on; return b; };
  const say = text => { if (window.UI && UI.toast) UI.toast(text); const l = document.getElementById('dz-live'); if (l) l.textContent = text; };
  const sudo = cmd => /^\s*sudo\s/.test(cmd);
  document.title = T.title + ' · Live · orch';

  /* ---------- the state line (mockup chrome, not part of the product) ---------- */
  const page = location.pathname.split('/').pop();
  const tries = [['', 'Start'], ['typed', 'Waiting for Enter'], ['running', 'Running'], ['password', 'Asks a password'], ['done', 'Done'], ['failed', 'Failed'], ['stopped', 'Stopped'], ['row-typed', 'Several: waiting'], ['row-done', 'Several: done'], ['row-failed', 'Several: failed']];
  document.getElementById('dz-bar').innerHTML = '<strong>Live · Run here</strong><a href="../focus-v4d.html">Live mockup</a><span class="dz-sep" aria-hidden="true"></span><span>State:</span>'
    + tries.map(([k, w]) => `<a href="${page}${k ? '?state=' + k : ''}"${k === state ? ' aria-current="true"' : ''}>${w}</a>`).join('')
    + '<span class="grow"></span><span>Mockup: nothing runs.</span>';

  /* ---------- a command's run, played back ---------- */
  const runs = {};
  const runOf = key => runs[key] || (runs[key] = {key, def: C[key], st: 'idle', out: [], i: 0, pw: false, open: false, timer: 0, at: '', subs: []});
  const changed = r => r.subs.slice().forEach(f => f(r));
  function tick(r) {
    const d = r.def;
    if (d.password && !r.pw) { r.st = 'password'; return changed(r); }
    if (r.i < d.lines.length) { r.out.push(d.lines[r.i++]); changed(r); r.timer = setTimeout(() => tick(r), d.ms); return; }
    r.st = d.exit ? 'failed' : 'done'; r.at = T.clock; r.open = false; changed(r);
  }
  function start(r) { clearTimeout(r.timer); Object.assign(r, {out: [], i: 0, pw: false, st: 'running', open: false}); changed(r); r.timer = setTimeout(() => tick(r), r.def.ms); }
  function stop(r) { clearTimeout(r.timer); r.st = 'stopped'; r.at = T.clock; changed(r); }
  function jump(r, how) {
    clearTimeout(r.timer); Object.assign(r, {out: [], i: 0, pw: false, open: false});
    if (how === 'password') { r.out = []; r.st = 'password'; return changed(r); }
    if (how === 'stop') { r.out = r.def.lines.slice(0, 3); return stop(r); }
    r.out = (r.def.password ? ['Password:'] : []).concat(r.def.lines); r.st = r.def.exit ? 'failed' : 'done'; r.at = T.clock; changed(r);
  }
  const live = r => r.st === 'typed' || r.st === 'running' || r.st === 'password';
  const over = r => r.st === 'done' || r.st === 'failed' || r.st === 'stopped';

  /* ---------- the small terminal (the run card's, ORCH-3600): what the window shows, the password typed in its line ---------- */
  function term(r) {
    const st = r.st, t = el('div', 'term run-out run-term' + (st === 'running' ? '' : ' is-waiting')), h = el('div', 'term-h'), right = el('span', 'run-right'), b = el('div', 'term-b');
    t.setAttribute('role', 'group'); t.setAttribute('aria-label', 'Terminal in this chat');
    h.append(el('span', 'live-here-where', 'Terminal in this chat · ' + T.folder));
    right.setAttribute('role', 'status');
    right.append(el('span', '', st === 'running' ? 'Running' : 'Waiting for your Enter'), btn('ghost xs', 'Stop', () => stop(r)));
    h.append(right);
    b.tabIndex = 0;
    b.append(el('div', '', 'orch: ' + T.folder), el('div', '', 'orch: press Enter to run it, or Ctrl+C to leave it.'), el('div', '', ' '), el('div', 'c', '$ ' + r.def.cmd + (st === 'typed' ? ' ▍' : '')));
    if (st === 'password') b.append(el('div', 'c', 'Password: ▍'));
    else r.out.forEach(x => b.append(el('div', '', x)));
    b.onkeydown = e => { if (e.key !== 'Enter') return; e.preventDefault(); if (st === 'typed') start(r); else if (st === 'password') { r.pw = true; r.st = 'running'; r.out.push('Password:'); changed(r); r.timer = setTimeout(() => tick(r), r.def.ms); } };
    t.append(h, b);
    return t;
  }
  const endLine = r => {
    const p = el('p', 'live-here-ran'), failed = r.st === 'failed';
    p.dataset.st = r.st; p.setAttribute('role', 'status');
    p.append(mark(r.st === 'done' ? 'check' : failed ? 'x' : 'minus'),
      el('span', '', r.st === 'stopped' ? 'Stopped at ' + r.at : 'Ran at ' + r.at + ' · exit ' + r.def.exit));
    if (r.out.length) { const b = btn('ghost sm', r.open ? 'Hide output' : 'Show output', () => { r.open = !r.open; changed(r); }); b.setAttribute('aria-expanded', String(r.open)); p.append(b); }
    return p;
  };

  /* ---------- one command block, as the product draws it ---------- */
  function block(c) {
    const r = runOf(c.c), box = el('div', 'live-here');
    const draw = () => {
      box.dataset.state = r.st === 'password' ? 'running' : r.st === 'typed' ? 'waiting' : r.st;
      const kids = [];
      if (c.fallback) kids.push(el('span', 'meta live-here-if', 'Only if needed: read the line above first'));
      const rows = r.def.rows, many = rows ? rows.length : 1;
      if (many > 1) kids.push(el('span', 'meta live-here-if', many + ' commands, one after the other. It stops at the first that fails.'));
      const row = el('div', 'live-cmd');
      row.append(el('code', '', many > 1 ? rows.join(' &&\n') : r.def.cmd));
      if (!live(r)) {
        const kind = over(r) || c.fallback ? 'outline' : 'primary', split = el('span', 'live-runbtns'), m = el('details', 'menu live-run'), s = el('summary', 'btn ' + kind + ' sm icon', '▾'), pop = el('div', 'menu-pop');
        s.setAttribute('aria-label', 'More ways to run it'); pop.setAttribute('role', 'menu');
        const go = () => { r.st = 'typed'; r.out = []; changed(r); };
        const here = btn('ghost sm', 'Run here', () => { m.open = false; go(); }), side = btn('ghost sm', 'Type into the side terminal', () => { m.open = false; say('Typed into the plain terminal. Press Enter to run it.'); });
        here.setAttribute('role', 'menuitem'); side.setAttribute('role', 'menuitem'); pop.append(here, side); m.append(s, pop);
        split.append(btn(kind + ' sm', over(r) ? 'Run again' : 'Run here', go), m);
        row.append(split);
      }
      kids.push(row);
      if (live(r)) {
        const s = el('p', 'live-here-say');
        s.append(mark(sudo(r.def.cmd) ? 'lock' : 'shield'), el('span', '', sudo(r.def.cmd)
          ? 'It may change this computer and ask for your password. Type it only in the terminal line below: orch does not keep it and the helper does not see it.'
          : many > 1 ? (r.st === 'running' ? 'orch did not check these commands. They run in the terminal below: Stop ends them.'
            : 'orch did not check these commands: read them, then press Enter once in the terminal below.')
          : r.st === 'running' ? 'orch did not check this command. It runs in the terminal below: Stop ends it.'
          : 'orch did not check this command: read it, then press Enter in the terminal below.'));
        kids.push(s, term(r));
        if (r.st === 'typed') kids.push(el('p', 'meta live-here-help', 'Typed, not run yet. Click into the terminal and press Enter to run it.'));
      }
      if (over(r)) {
        kids.push(endLine(r));
        if (r.st === 'stopped') kids.push(el('p', 'meta live-here-help', 'Stopped before it finished. The helper is told how it ended.'));
        if (r.st === 'failed') { const e = el('p', 'run-help run-error', (many > 1 ? 'One of them did not work, so the ones after it did not run: ' : 'It did not work: ') + r.def.lines[r.def.lines.length - 1] + ' The helper is told how it ended and answers here.'); e.setAttribute('role', 'alert'); kids.push(e); }
        if (r.open && r.out.length) { const pre = el('pre', 'live-job-out', r.out.join('\n')); pre.tabIndex = 0; pre.setAttribute('aria-label', 'What it printed'); kids.push(pre); }
      }
      box.replaceChildren(...kids);
    };
    r.subs.push(draw); draw(); return box;
  }

  /* ---------- the Live page: one ticket session in Chat view ---------- */
  const zoom = document.getElementById('dz-live-page');
  zoom.innerHTML = `<h1 class="sr-only">Live: ${T.key} ${T.title}</h1><section class="mw-pane" data-size="lg" data-s="wait" aria-label="${T.key}, ${T.title}">
<header class="mw-ph"><span class="mw-st" data-s="wait"><span class="mw-sym" aria-hidden="true">◆</span>Needs you</span><span class="mw-key">${T.key}</span><span class="mw-pt truncate">${T.title}</span>
<span class="mw-view"><span class="segmented" role="group" aria-label="View"><button class="btn sm" type="button" aria-pressed="true">Chat</button><button class="btn sm" type="button" aria-pressed="false" id="dz-term-view">Terminal</button></span></span>
<a class="btn ghost sm dz-wide-only" href="../../ticket/ticket-idle.html">Open ticket</a></header>
<div class="mw-pb"><div class="mw-pmain"><div class="live-chat" id="dz-chat" role="log" tabindex="0" aria-label="Messages and ticket events of ${T.key}"></div>
<form class="mw-comp" id="dz-comp"><div class="mw-crow"><button class="btn icon ghost" type="button" aria-label="Attach files">${ic('clip', 18)}</button><label class="sr-only" for="dz-msg">Message to the helper on ${T.key}</label><input class="input" id="dz-msg" placeholder="Message the helper" autocomplete="off"><button class="btn icon ghost dz-wide-only" type="button" aria-label="Speak">${ic('mic', 18)}</button><button class="btn primary" type="submit">Send</button></div></form>
</div></div></section>`;
  const chat = document.getElementById('dz-chat');
  const message = m => {
    if (m.w === 'e') return el('p', 'live-ev meta', '✓ ' + m.text + ' · ' + m.t);
    const a = el('div', 'live-chat-msg'); a.dataset.w = m.w; a.append(el('span', 'meta', (m.w === 'y' ? 'You' : 'Helper') + ' · ' + m.t));
    m.parts.forEach(p => a.append(typeof p === 'string' ? el('p', '', p) : block(p)));
    return a;
  };
  D.chat.forEach(m => chat.append(message(m)));
  document.getElementById('dz-term-view').onclick = () => say('The Terminal view shows the helper\'s own screen.');
  document.getElementById('dz-comp').onsubmit = e => { e.preventDefault(); const i = document.getElementById('dz-msg'), t = i.value.trim(); if (!t) return; chat.append(message({w: 'y', t: T.clock, parts: [t]})); i.value = ''; chat.scrollTop = chat.scrollHeight; };

  /* ---------- the state line: open the page in one of its states ---------- */
  const key = {typed: 'unblock', running: 'row', password: 'sudo', done: 'unblock', failed: 'status', stopped: 'row', 'row-typed': 'row', 'row-done': 'row', 'row-failed': 'row'}[state];
  if (state === 'typed' || state === 'row-typed') { runOf(key).st = 'typed'; changed(runOf(key)); }
  else if (state === 'running') { const r = runOf(key); Object.assign(r, {st: 'running', out: r.def.lines.slice(0, 3)}); changed(r); }
  else if (state === 'password') jump(runOf(key), 'password');
  else if (state === 'done') jump(runOf(key), 'done');
  else if (state === 'row-done') jump(runOf(key), 'done');
  else if (state === 'row-failed') { runOf(key).def = C.rowfail; jump(runOf(key), 'done'); }
  else if (state === 'failed') jump(runOf(key), 'done');
  else if (state === 'stopped') jump(runOf(key), 'stop');
  requestAnimationFrame(() => {
    chat.scrollTop = chat.scrollHeight;
    const at = key && [...chat.querySelectorAll('.live-here')].find(b => b.dataset.state && b.dataset.state !== 'idle');
    if (at) at.scrollIntoView({block: 'center'});
  });
})();
