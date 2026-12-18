/* ORCH-4507 Queue tab drafts. One model, three ideas: body[data-draft=A|B|C].
   A = time line (one lane per helper), B = one ordered line with reasons, C = what starts what.
   The times come from the one schedule in data.js (Q4507.schedule): one ticket per helper that gets free.
   Nothing is saved or sent: every switch, number and button only moves this page. Each change says what it did
   in a toast with Undo. ?state=loaded|loading|empty|error picks the page state (Preview pill). */
(() => {
  const D = window.Q4507, root = document.getElementById('q47'), draft = document.body.dataset.draft;
  if (!D || !root) return;
  const state = new URLSearchParams(location.search).get('state') || 'loaded';
  document.documentElement.dataset.state = state;
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const ic = (n, s) => (typeof window.icon === 'function' ? window.icon(n, s || 16) : '');
  const toast = (m, undo) => { if (window.UI && UI.toast) UI.toast(m, undo); };
  const T = D.tickets, name = k => T[k] || k, q = k => `“${name(k)}”`;
  const TICKET = '../../ticket/ticket-working.html', QUESTION = '../../ticket/ticket-question.html';
  const BW = 220;  // time line: width of a ticket whose length nobody knows yet
  let PX = 2;      // time line: px per minute, set from the room the chart has
  const phone = () => matchMedia('(max-width: 720px)').matches;
  const S3 = draft === 'B3', CALM = draft === 'B2' || S3;  // B3 = B2's calm base plus chains you can see
  const S2 = draft === 'B2';  // B2 = draft B made simpler (owner picked B, asked for less)

  let M = JSON.parse(JSON.stringify({ s: D.settings, running: D.running, line: D.line, after: D.after, timed: D.timed, skipped: D.skipped }));
  if (state === 'empty') { M.running = []; M.line = []; M.after = []; M.timed = []; M.skipped = []; M.s.auto = false; }
  let LINKS = [];
  const ui = { story: false, wont: false, chain: null };

  /* ---------- the rules, as the brief gives them ---------- */
  const limit = () => (M.s.limit > 10 ? Infinity : M.s.limit);
  const aim = () => Math.min(limit(), D.budget.pace === 'behind' ? Math.min(10, M.s.target * 2) : M.s.target);
  const full = () => M.running.length >= limit();
  const plan = () => D.schedule(M, limit(), aim());
  const dur = m => (m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ''}`);
  const clock = m => { const t = D.nowMin + m; return `${String(Math.floor(t / 60) % 24).padStart(2, '0')}:${String(t % 60).padStart(2, '0')}`; };
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  const kids = k => M.after.filter(a => a.on === k);
  const isEmpty = () => !(M.running.length + M.line.length + M.after.length + M.timed.length + M.skipped.length);
  const below = k => kids(k).reduce((all, a) => all.concat(a.key, below(a.key)), []);
  /* a ticket that may start right now starts */
  function settle() {
    const P = plan(), started = [];
    ['line', 'after'].forEach(kind => { M[kind] = M[kind].filter(x => {
      if (P[x.key].at !== 0) return true;
      M.running.push({ key: x.key, signal: 'working', says: 'Just started', left: null }); started.push(x.key); return false;
    }); });
    return started;
  }
  function find(key) {
    for (const kind of ['running', 'line', 'after', 'timed', 'skipped']) { const x = M[kind].find(y => y.key === key); if (x) return { kind, x }; }
    return null;
  }

  /* ---------- the one plain reason of every ticket ---------- */
  const BASE = { run: x => `Part of the run “${x.run}”`, due: x => `Due ${x.due}`, oldest: () => 'Oldest in To do', todo: () => 'In To do' };
  function lineWhy(x) {
    if (x.you) return 'You pressed Start';
    if (x.moved) return 'You moved it here';
    if (x.prio === 'high') return 'High priority';
    if (x.prio === 'low') return 'Low priority';
    return (BASE[x.base] || BASE.todo)(x);
  }
  const when = p => (p.off ? 'waits while Auto start is off' : p.at == null ? 'time not known yet' : `starts in about ${dur(p.at)}`);
  const runSays = (r, short) => `${r.says}${r.step && !short ? ` · step ${r.step[0]} of ${r.step[1]}` : ''} · ${r.left != null ? `about ${dur(r.left)} left` : 'no estimate yet'}`;
  const EV = { review: 'is in Review', done: 'is Done' };
  const afterWhy = a => (a.when === 'done' ? `After you move ${a.on} to Done` : `After ${a.on} is in Review`);
  const afterSays = (a, P) => `${afterWhy(a)} · ${P[a.key].at != null ? `starts in about ${dur(P[a.key].at)}, when a helper is free` : 'time not known yet'}`;
  const timedSays = t => (t.repeat ? `${t.repeat} · next ${t.at}` : `Starts by itself ${t.at.replace(/^Today/, 'today at')}`);
  const SKIP = {
    answer: { says: 'Waits for your answer', act: `<a class="btn outline sm" href="${QUESTION}">Answer</a>` },
    hold: { says: 'You hold it', act: 'back', label: 'Let it start' },
    stopped: { says: 'You stopped its helper', act: 'start' },
    backlog: { says: 'In Backlog', act: 'todo', label: 'Move to To do' }
  };
  function says(key, P) {
    const f = find(key); if (!f) return '';
    P = P || plan();
    if (f.kind === 'running') return runSays(f.x);
    if (f.kind === 'line') return `${lineWhy(f.x)} · ${when(P[key])}`;
    if (f.kind === 'after') return afterSays(f.x, P);
    if (f.kind === 'timed') return timedSays(f.x);
    return SKIP[f.x.why].says;
  }
  const needsYou = key => { const f = find(key); return !!f && f.kind === 'skipped' && f.x.why === 'answer'; };
  const NEED = '<span class="chip warning">Needs you</span>';
  const DOT = { working: 'working', command: 'working', quiet: 'idle' };
  const WHERE = { running: 'Running now', line: 'In line', after: 'Waits for another ticket', timed: 'Starts at a time', skipped: 'Not started by itself' };

  /* ---------- names: the title first, the key small and grey after it ---------- */
  const ref = k => `<button type="button" class="q47-ref" data-open="${k}" data-fid="ref:${k}">${esc(name(k))}<span class="key">${k}</span></button>`;
  const tk = k => `<button type="button" class="q47-tk" data-open="${k}" data-fid="open:${k}"><span class="q47-tt">${esc(name(k))}</span><span class="key">${k}</span></button>`;

  /* ---------- the sentence on top ---------- */
  function headline() {
    if (isEmpty()) return '';
    if (S2) return headline2();
    if (S3) return headline3();
    const P = plan(), r = M.running.length, n = M.line.length;
    const next = Object.keys(P).filter(k => P[k].at != null).sort((a, b) => P[a].at - P[b].at)[0];
    let s = `<strong>${plural(r, 'helper works', 'helpers work')}</strong>, ${plural(n, 'ticket waits', 'tickets wait')} in line.`;
    if (next) s += ` Next start in about ${dur(P[next].at)}: ${ref(next)}.`;
    else if (n && !M.s.auto) s += ' Auto start is off, so they wait for your Start.';
    return s;
  }
  function autoLine() {
    if (!M.s.auto) return 'Off: a ticket starts only when you press Start.';
    const a = aim();
    if (a > M.s.target) return `On: up to ${plural(M.s.target, 'helper', 'helpers')}. Behind this week and the computer has room, so up to ${a} for now.`;
    if (a < M.s.target) return `On: up to ${plural(a, 'helper', 'helpers')}, because that is the helper limit.`;
    return `On: orch starts To do tickets by itself, up to ${plural(a, 'helper', 'helpers')}.`;
  }

  /* ---------- settings: built once, then only their values move ---------- */
  const SET = {
    target: { min: 1, max: 10, step: 1, label: 'Usual number of helpers', note: 'orch keeps this many at work', fmt: v => String(v), less: 'Fewer helpers as the usual number', more: 'More helpers as the usual number' },
    share: { min: 50, max: 100, step: 10, label: 'Use of the weekly budget', note: () => `By the reset, ${D.budget.reset}`, fmt: v => `up to ${v} %`, less: 'Use less of the weekly budget', more: 'Use more of the weekly budget' },
    limit: { min: 1, max: 11, step: 1, label: 'Helper limit', note: 'Never more at once', fmt: v => (v > 10 ? 'No limit' : String(v)), less: 'Lower the helper limit', more: 'Raise the helper limit' }
  };
  const SW = {
    auto: { label: 'Auto start To do tickets', short: 'Auto start' },
    prepare: { label: 'Get new tickets ready when saved', short: 'Get new tickets ready when saved', note: `A helper prepares it first, up to ${D.prepareLimit} a day` }
  };
  if (CALM) { SW.auto.label = 'Start tickets by themselves'; SW.prepare.label = 'Prepare new tickets right away'; SET.target.label = 'Helpers at once'; SET.limit.label = 'Never more than'; }
  const sw = id => `<input type="checkbox" class="switch" role="switch" id="q47-${id}" data-set="${id}" data-fid="set:${id}" aria-label="${SW[id].label}">`;
  const stepper = id => `<span class="q47-step" role="group" aria-label="${SET[id].label}"><button type="button" class="btn outline icon sm" data-step="${id}" data-d="-1" data-fid="step:${id}:-1" aria-label="${SET[id].less}">${ic('minus')}</button><output class="q47-step-v" data-step-v="${id}" aria-live="off"></output><button type="button" class="btn outline icon sm" data-step="${id}" data-d="1" data-fid="step:${id}:1" aria-label="${SET[id].more}">${ic('plus')}</button></span>`;
  const budget = () => `<div class="progress-labeled q47-budget"><div class="progress" role="progressbar" aria-label="This week’s budget" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${D.budget.used}" aria-valuetext="${D.budget.used} % of this week used"><span style="width:${D.budget.used}%"></span></div><div class="progress-text"><span>${D.budget.used} % of this week used</span><span>resets ${D.budget.reset}</span></div></div>`;
  const howBtn = '<button type="button" class="btn ghost sm" data-info data-fid="info">How orch picks the next ticket</button>';
  function settingsStack() {
    const row = (label, note, ctl, id) => `<div class="q47-set-row"><div class="q47-set-t"><strong>${label}</strong><p class="meta muted"${id ? ` data-line="${id}"` : ''}>${note || ''}</p></div>${ctl}</div>`;
    const note = id => (typeof SET[id].note === 'function' ? SET[id].note() : SET[id].note);
    return row(SW.auto.label, '', sw('auto'), 'auto')
      + ['target', 'share', 'limit'].map(id => row(SET[id].label, note(id), stepper(id))).join('')
      + row(SW.prepare.label, SW.prepare.note, sw('prepare'))
      + `<div class="q47-set-foot">${budget()}${howBtn}</div>`;
  }
  function settingsBar() {
    const item = (label, ctl) => `<div class="q47-set-item"><span class="q47-set-l">${label}</span>${ctl}</div>`;
    return `<div class="q47-setbar-row">${item(SW.auto.short, sw('auto'))}${['target', 'share', 'limit'].map(id => item(SET[id].label, stepper(id))).join('')}${item(SW.prepare.short, sw('prepare'))}</div>`
      + `<div class="q47-setbar-foot"><p class="meta muted" data-line="auto"></p>${budget()}${howBtn}</div>`;
  }
  function syncSettings() {
    document.querySelectorAll('[data-set]').forEach(n => { n.checked = !!M.s[n.dataset.set]; });
    document.querySelectorAll('[data-step-v]').forEach(n => { const id = n.dataset.stepV; n.textContent = SET[id].fmt(M.s[id]); });
    document.querySelectorAll('[data-step]').forEach(n => {
      const c = SET[n.dataset.step], v = M.s[n.dataset.step], end = n.dataset.d === '-1' ? v <= c.min : v >= c.max;
      n.setAttribute('aria-disabled', String(end));
    });
    document.querySelectorAll('[data-line="auto"]').forEach(n => { n.textContent = autoLine(); });
    /* the number on the tab is the number of tickets in line, the same number the sentence on top says */
    const sup = document.getElementById('q47-count');
    const inLine = S2 ? nextList(plan()).length : M.line.length;
    if (sup) { sup.textContent = inLine || ''; sup.hidden = !inLine; sup.setAttribute('aria-label', `${inLine} next in line`); }
  }

  /* ---------- one ticket as a row (B, the phone list of A, and the lists under A and C) ---------- */
  const btn = (act, k, label, cls, aria) => `<button type="button" class="btn ${cls || 'outline'} sm" data-act="${act}" data-key="${k}" data-fid="${act}:${k}"${aria ? ` aria-label="${esc(aria)}"` : ''}>${label}</button>`;
  /* Start now only when a helper is free; when every helper is busy the same click puts the ticket first in line */
  const startBtn = k => (full() ? btn('start', k, 'Put first in line', 'outline', `Put ${name(k)} first in line`) : btn('start', k, 'Start now', 'outline', `Start ${name(k)} now`));
  const radio = (act, arg, k, label, on) => `<button type="button" class="menu-item" data-act="${act}" data-arg="${arg}" data-key="${k}" role="menuitemradio" aria-checked="${on}">${label}<span class="grow"></span>${on ? ic('check') : ''}</button>`;
  function lineMenu(x) {
    return `<details class="menu menu-layer"><summary class="btn ghost icon sm" data-fid="menu:${x.key}" aria-label="More for ${esc(name(x.key))}">${ic('more')}</summary><div class="menu-pop" role="menu"><p class="eyebrow">Priority</p>${['high', 'normal', 'low'].map(p => radio('prio', p, x.key, p[0].toUpperCase() + p.slice(1), x.prio === p)).join('')}<button type="button" class="menu-item q47-sep" data-act="out" data-key="${x.key}">Take out of line</button></div></details>`;
  }
  /* which ticket it starts after, when, or not at all */
  function afterMenu(a) {
    const no = new Set([a.key].concat(below(a.key)));
    const can = M.running.map(r => r.key).concat(M.line.map(x => x.key)).filter(k => !no.has(k));
    return `<details class="menu menu-layer"><summary class="btn ghost sm" data-fid="menu:${a.key}" aria-label="Change what ${esc(name(a.key))} waits for">Change…</summary><div class="menu-pop q47-menu-long" role="menu"><p class="eyebrow">Start after</p>${can.map(k => radio('relink', k, a.key, `<span class="q47-tt">${esc(name(k))}</span>`, a.on === k)).join('')}<p class="eyebrow q47-sep">When it</p>${radio('rewhen', 'review', a.key, 'is in Review', a.when === 'review')}${radio('rewhen', 'done', a.key, 'is Done', a.when === 'done')}<button type="button" class="menu-item q47-sep" data-act="unlink" data-key="${a.key}">Remove: wait in line instead</button></div></details>`;
  }
  function acts(key) {
    const f = find(key), x = f.x;
    if (f.kind === 'running') return `<a class="btn ghost sm" href="${TICKET}" aria-label="Open ${esc(name(key))}">Open</a>`;
    if (f.kind === 'line') {
      const i = M.line.indexOf(x), mv = (d, lab, icon) => `<button type="button" class="btn ghost icon sm" data-act="move" data-arg="${d}" data-key="${key}" data-fid="move${d}:${key}" aria-label="Move ${esc(name(key))} ${lab}"${(d < 0 ? i === 0 : i === M.line.length - 1) ? ' disabled' : ''}>${ic(icon)}</button>`;
      return mv(-1, 'up', 'up') + mv(1, 'down', 'down') + (i === 0 && x.you && full() ? '' : startBtn(key)) + lineMenu(x);
    }
    if (f.kind === 'after') return btn('nowait', key, 'Start without waiting', 'outline', `Start ${name(key)} without waiting for ${name(x.on)}`) + afterMenu(x);
    if (f.kind === 'timed') return startBtn(key);
    const s = SKIP[x.why];
    return s.act === 'start' ? startBtn(key) : s.label ? btn(s.act, key, s.label, 'outline', `${s.label}: ${name(key)}`) : s.act;
  }
  function row(key, o) {
    o = o || {};
    const f = find(key), r = f.kind === 'running' ? f.x : null;
    const lead = o.place ? `<span class="q47-n" aria-label="Place ${o.place} in line">${o.place}</span>` : r ? `<span class="dot ${DOT[r.signal]}" aria-hidden="true"></span>` : '';
    const why = needsYou(key) ? `<p>${NEED}</p>` : `<p class="meta muted">${esc(o.says || says(key, o.P))}</p>`;
    return `<div class="list-row q47-row${o.ind ? ` q47-ind${o.ind}` : ''}${o.ref ? ' is-ref' : ''}" data-row="${key}" role="listitem">${lead}<div class="grow q47-row-main">${tk(key)}${why}</div>${o.ref ? '' : `<div class="row-acts">${acts(key)}</div>`}</div>`;
  }
  /* the tickets that start after this one, nested under it */
  const nest = (k, P, d) => kids(k).map(a => row(a.key, { ind: Math.min(d || 1, 2), P }) + nest(a.key, P, (d || 1) + 1)).join('');
  function card(id, title, n, rows, tail) {
    return `<section class="card q47-card" aria-labelledby="q47-h-${id}"><div class="card-h"><h2 id="q47-h-${id}">${title}</h2><span class="count-n">${n}</span>${tail ? `<span class="muted">${tail}</span>` : ''}</div><div role="list">${rows || '<p class="list-row muted">None</p>'}</div></section>`;
  }
  /* waiting tickets whose ticket is neither running nor in line (it is held, timed, or gone): only these get their own list */
  function orphans() { const shown = new Set(); M.running.concat(M.line).forEach(x => below(x.key).forEach(k => shown.add(k))); return M.after.filter(a => !shown.has(a.key)); }
  function orphanRows(P) {
    const o = orphans(), keys = new Set(o.map(a => a.key));
    return o.filter(a => !keys.has(a.on)).map(a => { const f = find(a.on); return (f ? row(a.on, { ref: true, says: `${WHERE[f.kind]} · ${says(a.on, P)}` }) : '') + row(a.key, { ind: 1, P }) + nest(a.key, P, 2); }).join('');
  }
  const laterCards = P => {
    const o = orphans();
    return (o.length ? card('after', 'Waits for another ticket', o.length, orphanRows(P)) : '')
      + card('timed', 'Later at a time', M.timed.length, M.timed.map(t => row(t.key)).join(''))
      + card('skip', 'Not started by itself', M.skipped.length, M.skipped.map(s => row(s.key)).join(''));
  };

  /* ---------- B: the line ---------- */
  function viewB() {
    const P = plan(), w = list => list.reduce((n, x) => n + below(x.key).length, 0), tail = n => (n ? `and ${plural(n, 'ticket that starts', 'tickets that start')} after one of these` : '');
    return card('run', 'Running now', M.running.length, M.running.map(r => row(r.key) + nest(r.key, P)).join(''), tail(w(M.running)))
      + card('next', 'Up next', M.line.length, M.line.map((x, i) => row(x.key, { place: i + 1, P }) + nest(x.key, P)).join(''), tail(w(M.line)))
      + laterCards(P);
  }

  /* ---------- A: the time line ---------- */
  /* the chart fits its box where it can: 2 to 6 px a minute, from the room beside the lane names */
  function scale() {
    const room = (body ? body.clientWidth : 680) - 232, P = plan();
    const span = Math.max(60, ...M.running.map(r => r.left || 0), ...Object.values(P).map(p => p.at || 0));
    return Math.max(2, Math.min(6, Math.floor((room - BW - 96) / span)));
  }
  function viewA() {
    /* a phone has no room for a chart: the same tickets as the stacked list */
    if (phone()) return '<p class="meta muted q47-note">Time line works on a wider screen. Here are the same tickets as a list.</p>' + viewB();
    const P = plan(), X = {}, drawn = new Set();
    PX = scale();
    const bar = (k, cls, meta) => { drawn.add(k); const p = X[k]; return `<button type="button" class="q47-bar ${cls}" data-bar="${k}" data-open="${k}" data-fid="open:${k}" style="left:${p.x}px;width:${p.w}px" aria-label="${esc(`${name(k)}, ${k}: ${meta}`)}"><span class="q47-bar-t"><span class="q47-tt">${esc(name(k))}</span><span class="key">${k}</span></span><span class="q47-bar-m">${esc(meta)}</span></button>`; };
    const lane = (label, bars, cls) => `<div class="q47-lane${cls ? ` ${cls}` : ''}" role="listitem"><div class="q47-lane-l">${label}</div><div class="q47-lane-t">${bars}</div></div>`;
    const head = t => `<div class="q47-tl-h"><span>${t}</span></div>`;
    let h = head('Helpers at work, and the one ticket each takes next');
    M.running.forEach((r, i) => {
      drawn.add(r.key);
      const w = r.left != null ? r.left * PX : 200, nk = Object.keys(P).find(k => P[k].helper === r.key);
      X[r.key] = { x: 0, w };
      let bars = `<span class="q47-bar is-run${r.left == null ? ' is-open' : ''}" data-bar="${r.key}" style="left:0;width:${w}px" aria-hidden="true">${r.left == null ? '<span class="q47-bar-m">no estimate yet</span>' : ''}</span>`;
      if (nk) { const f = find(nk); X[nk] = { x: w + 8, w: BW }; bars += bar(nk, f.kind === 'after' ? 'is-after' : 'is-next', `about ${clock(P[nk].at)} · ${f.kind === 'after' ? afterWhy(f.x) : lineWhy(f.x)}`); }
      h += lane(`<span class="q47-lane-n">Helper ${i + 1}</span>${tk(r.key)}<span class="meta muted"><span class="dot ${DOT[r.signal]}" aria-hidden="true"></span>${esc(runSays(r, true))}</span>`, bars);
    });
    /* start after, with no time yet: its own lane, drawn a step after the ticket it waits for (not on the clock) */
    const order = [];
    const place = a => {
      if (!drawn.has(a.key)) { const p = X[a.on], r = M.running.find(y => y.key === a.on); X[a.key] = { x: !p ? 16 : r && r.left != null ? p.x + p.w + 16 : p.x + 32, w: BW }; order.push(a); }
      kids(a.key).forEach(place);
    };
    M.running.concat(M.line.filter(x => drawn.has(x.key))).forEach(x => kids(x.key).forEach(place));
    if (order.length) h += head('Start after another ticket, time not known yet');
    order.forEach(a => { h += lane(`<span class="q47-lane-n">${a.when === 'done' ? 'After you move to Done' : 'After it is in Review'}</span>${tk(a.on)}`, bar(a.key, 'is-after', `${afterWhy(a)} · time not known yet`), 'is-after'); });
    const W = Math.max(0, ...Object.values(X).map(p => p.x + p.w)) + 24;
    let ticks = '<span class="q47-tick is-now" style="left:0">Now</span>';
    for (let m = 30 - (D.nowMin % 30); m * PX < W - 40; m += 30) if (m * PX >= 36) ticks += `<span class="q47-tick" style="left:${m * PX}px">${clock(m)}</span>`;
    LINKS = M.after.map(a => ({ from: a.on, to: a.key }));
    const noTime = M.line.filter(x => !drawn.has(x.key)), rest = orphans().filter(a => !drawn.has(a.key));
    return `<section class="card q47-tl" aria-labelledby="q47-h-tl"><div class="card-h"><h2 id="q47-h-tl">Today from now</h2><span class="muted">Every time is an estimate</span></div>
      <div class="q47-tl-scroll" tabindex="0" role="group" aria-label="Time line, from now. It scrolls sideways when it does not fit.">
        <div class="q47-tl-canvas" data-links style="--w:${W}px;--t0:${(30 - (D.nowMin % 30)) * PX}px;--tick:${30 * PX}px"><div class="q47-axis" aria-hidden="true"><div class="q47-lane-l"></div><div class="q47-lane-t">${ticks}</div></div><div role="list">${h}</div>${linkLayer()}</div>
      </div>
      <p class="q47-legend meta muted"><span><i class="q47-sw is-run"></i>Working now</span><span><i class="q47-sw is-next"></i>Next in line</span><span><i class="q47-sw is-after"></i>Waits for another ticket</span><span><i class="q47-sw is-arrow"></i>Starts after</span></p>
    </section>`
      + (noTime.length ? card('rest', 'In line, time not known yet', noTime.length, noTime.map(x => row(x.key, { place: M.line.indexOf(x) + 1, P }) + kids(x.key).filter(a => !drawn.has(a.key)).map(a => row(a.key, { ind: 1, P }) + nest(a.key, P, 2)).join('')).join(''), 'a helper must finish first') : '')
      + (rest.length ? card('after', 'Waits for another ticket', rest.length, orphanRows(P)) : '')
      + card('timed', 'Later', M.timed.length, M.timed.map(t => row(t.key)).join(''))
      + card('skip', 'Not started by itself', M.skipped.length, M.skipped.map(s => row(s.key)).join(''));
  }

  /* ---------- C: what starts what ---------- */
  function story(P) {
    const out = [];
    Object.keys(P).filter(k => P[k].at != null).sort((a, b) => P[a].at - P[b].at).forEach(k => {
      const f = find(k), h = P[k].helper;
      if (f.kind === 'after') out.push(`In about ${dur(P[k].at)} ${ref(k)} starts: ${ref(f.x.on)} is in Review by then${h ? ` and ${h === f.x.on ? 'its' : 'a'} helper is free` : ''}.`);
      else out.push(`In about ${dur(P[k].at)} ${h ? `the helper of ${ref(h)} is free and takes` : 'a helper takes'} ${ref(k)}, ${f.x.you ? 'which you started' : `place ${P[k].place} in line`}.`);
    });
    M.after.filter(a => P[a.key].at == null).forEach(a => out.push(`${ref(a.key)} starts ${a.when === 'done' ? `after you move ${ref(a.on)} to Done` : `after ${ref(a.on)} is in Review`}: time not known yet.`));
    M.timed.forEach(t => out.push(t.repeat ? `${t.at}: ${ref(t.key)} starts, as ${t.repeat.replace(/^Every/, 'every')}.` : `${t.at}: ${ref(t.key)} starts by itself.`));
    const n = M.line.filter(x => P[x.key].at == null && !P[x.key].off).length;
    if (n) out.push(`${plural(n, 'more ticket in line has', 'more tickets in line have')} no time yet: a helper must finish first.`);
    if (!M.s.auto) out.push('Auto start is off: other To do tickets wait for your Start.');
    return out;
  }
  function viewC() {
    const P = plan(); LINKS = [];
    const CHIP = { running: () => '<span class="chip info">Running now</span>', line: k => `<span class="chip">Place ${P[k].place} in line</span>`, after: () => '<span class="chip outline">Waits</span>' };
    const node = (k, meta) => { const f = find(k); return `<button type="button" class="q47-node is-${f.kind}" data-bar="${k}" data-open="${k}" data-fid="open:${k}"><span class="q47-node-k">${CHIP[f.kind](k)}</span><span class="q47-node-t">${esc(name(k))}<span class="key">${k}</span></span><span class="q47-node-m">${esc(meta)}</span></button>`; };
    const deep = k => kids(k).map(a => { LINKS.push({ from: k, to: a.key }); return node(a.key, afterSays(a, P)) + deep(a.key); }).join('');
    const fr = (k, meta, none) => {
      const br = kids(k); br.forEach(a => LINKS.push({ from: k, to: a.key }));
      return `<div class="q47-fr" role="listitem"><div class="q47-fc">${node(k, meta)}</div><div class="q47-fb">${br.length ? br.map(a => `<div class="q47-br"><div class="q47-fc">${node(a.key, afterSays(a, P))}</div><div class="q47-fc q47-then">${deep(a.key)}</div></div>`).join('') : none ? `<p class="meta muted q47-none">${none}</p>` : ''}</div></div>`;
    };
    const st = story(P), few = ui.story ? st : st.slice(0, 3);
    const o = orphans();
    return `<section class="card pad q47-story" aria-labelledby="q47-h-story"><h2 id="q47-h-story">What happens next</h2>${st.length ? `<ol>${few.map(s => `<li>${s}</li>`).join('')}</ol>${st.length > 3 ? `<button type="button" class="btn ghost sm" data-story data-fid="story" aria-expanded="${ui.story}">${ui.story ? 'Show the first 3' : `Show all ${st.length}`}</button>` : ''}` : '<p class="muted">Nothing is planned to start.</p>'}</section>
      <section class="q47-flow" aria-labelledby="q47-h-flow" data-links><h2 id="q47-h-flow" class="sr-only">What starts what</h2>
        <div class="q47-fr q47-fhead"><div class="q47-fc"><h3>Running now</h3></div><div class="q47-fb" aria-hidden="true"><div class="q47-br"><div class="q47-fc"><span class="eyebrow">Starts after it</span></div><div class="q47-fc"><span class="eyebrow">Then</span></div></div></div></div>
        <div role="list">${M.running.map(r => fr(r.key, runSays(r, true), 'Nothing waits for this one.')).join('')}</div>
        ${M.line.length ? `<div class="q47-fr q47-fhead is-second"><div class="q47-fc"><h3>Next in line</h3><p class="meta muted">Each takes the first helper that gets free, in this order.</p></div></div><div role="list">${M.line.map(x => fr(x.key, `${lineWhy(x)} · ${when(P[x.key])}`)).join('')}</div>` : ''}
        ${linkLayer()}
        <p class="q47-legend meta muted"><span><i class="q47-sw is-arrow"></i>Starts after that ticket</span></p>
      </section>`
      + (o.length ? card('after', 'Waits for another ticket', o.length, orphanRows(P)) : '')
      + card('timed', 'Later at a time', M.timed.length, M.timed.map(t => row(t.key)).join(''))
      + card('skip', 'Not started by itself', M.skipped.length, M.skipped.map(s => row(s.key)).join(''));
  }

  /* ---------- B2: draft B made simpler. One sentence, two settings, four short lists, no ticket numbers,
     one ⋯ menu per row. Everything else is in More settings or in the ticket's side sheet. ---------- */
  const waiting = () => M.line.length + M.after.length + M.timed.length + M.skipped.length;
  const stuck = () => M.running.filter(r => r.signal === 'quiet');
  const asking = () => M.skipped.filter(x => x.why === 'answer');
  function nextList(P) {
    const known = Object.keys(P).filter(k => P[k].at != null).sort((a, b) => P[a].at - P[b].at);
    return known.concat(M.line.filter(x => P[x.key].at == null).map(x => x.key), M.after.filter(a => P[a.key].at == null).map(a => a.key), M.timed.map(t => t.key));
  }
  const plain = k => `<button type="button" class="q47-ref" data-open="${k}" data-fid="ref:${k}">${esc(name(k))}</button>`;
  function headline2() {
    const P = plan(), next = nextList(P).find(k => P[k] && P[k].at != null);
    return `<strong>${plural(M.running.length, 'helper is', 'helpers are')} working, ${plural(nextList(P).length, 'ticket is', 'tickets are')} in line.</strong>${next ? ` Next to start: ${plain(next)}, in about ${dur(P[next].at)}.` : ''}`;
  }
  function settingsB2() {
    const item = (label, ctl) => `<div class="q47-set-item"><span class="q47-set-l">${label}</span>${ctl}</div>`;
    const row = (label, ctl) => `<div class="q47-set-row"><div class="q47-set-t"><strong>${label}</strong></div>${ctl}</div>`;
    return `<div class="q47-setbar-row">${item(SW.auto.label, sw('auto'))}${item(SET.target.label, stepper('target'))}${S3 && M.s.auto && M.running.length > M.s.target ? `<span class="meta muted">${M.running.length} now: behind this week</span>` : ''}<span class="grow"></span><details class="menu menu-layer q47-gear"><summary class="btn ghost sm" data-fid="gear">More settings</summary><div class="menu-pop menu-pop-wide q47-pop" role="dialog" aria-label="More settings"><div class="q47-set-stack">${row(SET.limit.label, stepper('limit'))}${row(SET.share.label, stepper('share'))}${row(SW.prepare.label, sw('prepare'))}<div class="q47-set-foot"><p class="meta muted">${D.budget.used} % of this week used · resets ${D.budget.reset}</p><div class="progress q47-budget" role="progressbar" aria-label="This week’s budget" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${D.budget.used}"><span style="width:${D.budget.used}%"></span></div>${howBtn}</div></div></div></details></div>`;
  }
  const runSays2 = r => (r.left != null ? `about ${dur(r.left)} left` : r.signal === 'quiet' ? r.says.replace(/^Quiet/, 'no progress') : 'just started');
  function nextSays2(k, P) {
    const f = find(k);
    if (f.kind === 'line') return P[k].at != null ? `starts in about ${dur(P[k].at)}` : '';
    if (f.kind === 'after') return `after “${name(f.x.on)}”${P[k].at != null ? ` (about ${dur(P[k].at)})` : ''}`;
    return f.x.repeat ? f.x.repeat.replace(/^E/, 'e').replace(/ (\d\d:\d\d)$/, ' at $1') : f.x.at.replace(/^Today /, 'today at ');
  }
  function menu2(k) {
    const f = find(k), mi = (act, label, arg) => `<button type="button" class="menu-item" data-act="${act}" data-key="${k}"${arg != null ? ` data-arg="${arg}"` : ''}>${label}</button>`;
    let h = mi(f.kind === 'after' ? 'nowait' : 'start', 'Start now');
    if (f.kind === 'line') {
      const i = M.line.indexOf(f.x);
      if (i > 0) h += mi('top', 'Move to top') + mi('move', 'Move up', -1);
      if (i < M.line.length - 1) h += mi('move', 'Move down', 1);
      h += `<p class="eyebrow q47-sep">Priority</p>${['high', 'normal', 'low'].map(p => radio('prio', p, k, p[0].toUpperCase() + p.slice(1), f.x.prio === p)).join('')}`;
    }
    if (f.kind !== 'timed') h += `<button type="button" class="menu-item q47-sep" data-wait="${k}">Change what it waits for</button>`;
    h += mi('off', 'Don’t start by itself');
    return `<details class="menu menu-layer q47-s-more"><summary class="btn ghost icon sm" data-fid="menu:${k}" aria-label="More for ${esc(name(k))}">${ic('more')}</summary><div class="menu-pop" role="menu">${h}</div></details>`;
  }
  const srow = (k, o) => `<div class="list-row q47-s-row" data-rowopen="${k}" role="listitem">${o.n ? `<span class="q47-n" aria-hidden="true">${o.n}</span>` : ''}<div class="q47-s-main"><button type="button" class="q47-tk" data-open="${k}" data-fid="open:${k}"><span class="q47-tt">${esc(name(k))}</span></button><span class="q47-s-sub"><span class="q47-s-st${o.warn ? ' is-warn' : ''}">${esc(o.st || '')}</span>${o.then ? `<span class="q47-s-then">then: ${esc(o.then)}</span>` : ''}</span></div>${o.end || ''}</div>`;
  function scard(id, title, n, rows, warn) {
    return `<section class="card q47-card" aria-labelledby="q47-h-${id}"><div class="card-h">${warn ? '<span class="sdot" style="--c:var(--warning)" aria-hidden="true"></span>' : ''}<h2 id="q47-h-${id}">${title}</h2><span class="count-n">${n}</span></div><div role="list">${rows || '<p class="list-row muted">None</p>'}</div></section>`;
  }
  function viewB2() {
    const P = plan(), need = asking().map(x => srow(x.key, { st: 'orch has a question', end: `<a class="btn primary sm q47-s-answer" href="${QUESTION}" aria-label="Answer: ${esc(name(x.key))}">Answer</a>` }))
      .concat(stuck().map(r => srow(r.key, { st: runSays2(r), end: `<a class="btn outline sm" href="${TICKET}" aria-label="Open ${esc(name(r.key))}">Open</a>` })));
    const next = nextList(P), wont = M.skipped.filter(x => x.why !== 'answer');
    const WONT = { hold: ['paused by you', 'back', 'Resume'], stopped: ['stopped by you', 'back', 'Resume'], backlog: ['in Backlog', 'todo', 'Move to To do'] };
    return (need.length ? scard('need', 'Needs you', need.length, need.join(''), true) : '')
      + scard('run', 'Working now', M.running.length, M.running.map(r => srow(r.key, { st: runSays2(r), warn: r.signal === 'quiet', then: kids(r.key).map(a => name(a.key)).join(', ') })).join(''))
      + scard('next', 'Next in line', next.length, next.map((k, i) => srow(k, { n: i + 1, st: nextSays2(k, P), end: menu2(k) })).join(''))
      + (wont.length ? `<details class="card q47-s-wont" data-wont${ui.wont ? ' open' : ''}><summary data-fid="wont">Won’t start by itself (${wont.length})<span class="chev" aria-hidden="true"></span></summary><div role="list">${wont.map(x => srow(x.key, { st: WONT[x.why][0], end: btn(WONT[x.why][1], x.key, WONT[x.why][2], 'outline', `${WONT[x.why][2]}: ${name(x.key)}`) })).join('')}</div></details>` : '');
  }
  /* ---------- B3: B2's calm base plus the chains. Every running or in-line ticket is the root of its chain; the
     tickets it starts sit under it as a tree (the lines are CSS borders in draft.css). ---------- */
  function headline3() {
    const P = plan(), next = Object.keys(P).filter(k => P[k].at != null).sort((a, b) => P[a].at - P[b].at)[0];
    return `<strong>${plural(M.running.length, 'helper is', 'helpers are')} working, ${plural(M.line.length, 'ticket is', 'tickets are')} in line.</strong>${next ? ` Next to start: ${plain(next)}, in about ${dur(P[next].at)}.` : ''}`;
  }
  function menu3(a) {
    const k = a.key, mi = (act, label) => `<button type="button" class="menu-item" data-act="${act}" data-key="${k}">${label}</button>`;
    return `<details class="menu menu-layer q47-s-more"><summary class="btn ghost icon sm" data-fid="menu:${k}" aria-label="More for ${esc(name(k))}">${ic('more')}</summary><div class="menu-pop" role="menu">${mi('nowait', 'Start now')}<button type="button" class="menu-item" data-wait="${k}">Change what it waits for</button>${mi('unlink', 'Don’t wait (start in line now)')}${mi('off', 'Don’t start by itself')}</div></details>`;
  }
  function tree3(k, P) {
    const c = kids(k); if (!c.length) return '';
    return `<ul class="q47-t" aria-label="Starts after ${esc(name(k))}">${c.map(a => `<li><div class="q47-c-row"><div class="q47-c-main"><button type="button" class="q47-tk" data-open="${a.key}" data-fid="open:${a.key}"><span class="q47-tt">${esc(name(a.key))}</span></button><span class="q47-c-sub"><span class="chip outline">${a.when === 'done' ? 'when Done' : 'when in Review'}</span>${P[a.key].at != null ? `<span class="q47-s-st">starts in about ${dur(P[a.key].at)}</span>` : ''}</span></div>${menu3(a)}</div>${tree3(a.key, P)}</li>`).join('')}</ul>`;
  }
  const chain3 = (k, rowHtml, P, cls) => `<div class="q47-chain${kids(k).length ? ' has-kids' : ''}${cls ? ` ${cls}` : ''}" data-chain="${k}" role="listitem">${rowHtml.replace(' role="listitem"', '')}${tree3(k, P)}</div>`;
  function card3(id, title, n, follow, rows, tail) {
    return `<section class="card q47-card" aria-labelledby="q47-h-${id}"><div class="card-h"><h2 id="q47-h-${id}">${title}</h2><span class="count-n">${n}</span>${follow ? `<span class="muted">+ ${follow} that ${follow === 1 ? 'follows' : 'follow'}</span>` : ''}</div><div role="list">${rows || '<p class="list-row muted">None</p>'}</div>${tail || ''}</section>`;
  }
  function viewB3() {
    const P = plan(), fol = list => list.reduce((n, x) => n + below(x.key).length, 0);
    const need = asking().map(x => srow(x.key, { st: 'orch has a question', end: `<a class="btn primary sm q47-s-answer" href="${QUESTION}" aria-label="Answer: ${esc(name(x.key))}">Answer</a>` }))
      .concat(stuck().map(r => srow(r.key, { st: runSays2(r), end: `<a class="btn outline sm" href="${TICKET}" aria-label="Open ${esc(name(r.key))}">Open</a>` })));
    const wont = M.skipped.filter(x => x.why !== 'answer'), o = orphans(), okeys = new Set(o.map(a => a.key));
    const WONT = { hold: ['paused by you', 'back', 'Resume'], stopped: ['stopped by you', 'back', 'Resume'], backlog: ['in Backlog', 'todo', 'Move to To do'] };
    const timed = M.timed.length ? `<div class="q47-c-group"><h3 class="eyebrow">At a set time</h3><div role="list">${M.timed.map(t => srow(t.key, { st: nextSays2(t.key, P), end: menu2(t.key) })).join('')}</div></div>` : '';
    const oroots = [...new Set(o.filter(a => !okeys.has(a.on)).map(a => a.on))];
    return (need.length ? scard('need', 'Needs you', need.length, need.join(''), true) : '')
      + card3('run', 'Working now', M.running.length, fol(M.running), M.running.map(r => chain3(r.key, srow(r.key, { st: runSays2(r), warn: r.signal === 'quiet' }), P)).join(''))
      + card3('next', 'Next in line', M.line.length, fol(M.line), M.line.map((x, i) => chain3(x.key, srow(x.key, { n: i + 1, st: nextSays2(x.key, P), end: menu2(x.key) }), P, 'is-num')).join(''), timed)
      + (oroots.length ? card3('after', 'Waits for a ticket that is not in line', o.length, 0, oroots.map(k => chain3(k, srow(k, { st: find(k) ? (find(k).kind === 'timed' ? nextSays2(k, P) : WONT[find(k).x.why] ? WONT[find(k).x.why][0] : 'needs you') : '' }), P)).join('')) : '')
      + (wont.length ? `<details class="card q47-s-wont" data-wont${ui.wont ? ' open' : ''}><summary data-fid="wont">Won’t start by itself (${wont.length})<span class="chev" aria-hidden="true"></span></summary><div role="list">${wont.map(x => srow(x.key, { st: WONT[x.why][0], end: btn(WONT[x.why][1], x.key, WONT[x.why][2], 'outline', `${WONT[x.why][2]}: ${name(x.key)}`) })).join('')}</div></details>` : '');
  }
  /* a click or tap on a chain keeps it lit (hover and keyboard focus light it by themselves, in draft.css) */
  function markChain() { document.querySelectorAll('.q47-chain').forEach(c => c.classList.toggle('is-on', !!ui.chain && c.dataset.chain === ui.chain)); }

  /* Change what it waits for: nothing (it waits in line), or one ticket, and whether that one must be in Review or Done */
  function openWait(k) {
    const f = find(k); if (!f) return;
    const a = f.kind === 'after' ? f.x : null, no = new Set([k].concat(below(k)));
    const can = M.running.map(r => r.key).concat(M.line.map(x => x.key)).filter(x => !no.has(x));
    const box = document.createElement('div'); box.className = 'q47-sheet';
    box.innerHTML = `<p class="muted">“${esc(name(k))}” starts by itself after the ticket you pick here.</p><div class="q47-wait" role="group" aria-label="Start after">${a ? radio('unlink', '', k, 'Nothing: it waits in line', false) : radio('noop', '', k, 'Nothing: it waits in line', true)}${can.map(c => radio('wait', c, k, `<span class="q47-tt">${esc(name(c))}</span>`, !!a && a.on === c)).join('')}</div>`
      + (a ? `<p><strong>Start when that ticket</strong></p><div class="segmented" role="group" aria-label="Start when that ticket">${['review', 'done'].map(w => `<button type="button" class="btn" aria-pressed="${a.when === w}" data-act="rewhen" data-arg="${w}" data-key="${k}">${EV[w]}</button>`).join('')}</div>` : '');
    UI.sheet('Change what it waits for', box);
  }

  /* ---------- arrows between two tickets, measured from the page ---------- */
  const linkLayer = () => '<svg class="q47-links" aria-hidden="true" focusable="false"><defs><marker id="q47-ah" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto"><path class="q47-ah" d="M0,0L8,4L0,8z"/></marker></defs><g></g></svg>';
  function drawLinks() {
    const box = document.querySelector('[data-links]'), g = box && box.querySelector('.q47-links g'); if (!g) return;
    const b = box.getBoundingClientRect(), n = v => Math.round(v * 2) / 2;
    g.innerHTML = LINKS.map(l => {
      const p = box.querySelector(`[data-bar="${l.from}"]`), c = box.querySelector(`[data-bar="${l.to}"]`); if (!p || !c) return '';
      const pr = p.getBoundingClientRect(), cr = c.getBoundingClientRect(); if (!pr.width || !cr.width) return '';
      const cy = n(cr.top + cr.height / 2 - b.top), cx = n(cr.left - b.left - 3), py = n(pr.top + pr.height / 2 - b.top);
      let d;
      if (cr.left >= pr.right && Math.abs(py - cy) < 6) d = `M${n(pr.right - b.left)},${cy}H${cx}`;
      else if (draft === 'C' && cr.left >= pr.right + 8) { const sx = n(pr.right - b.left), mx = n((sx + cx) / 2); d = `M${sx},${py}C${mx},${py} ${mx},${cy} ${cx},${cy}`; }
      else { const sx = n((draft === 'C' ? pr.left + 12 : cr.left >= pr.right ? Math.max(pr.left + 6, pr.right - 8) : pr.left + 12) - b.left), sy = n(pr.bottom - b.top); d = `M${sx},${sy}V${cy - 6}Q${sx},${cy} ${sx + 6},${cy}H${cx}`; }
      return `<path class="q47-link" d="${d}" marker-end="url(#q47-ah)"/>`;
    }).join('');
  }

  /* ---------- the page ---------- */
  const draftsBar = () => `<nav class="q47-drafts" aria-label="Drafts"><span>Draft ${draft} of ticket ORCH-4507</span>${[['A', 'a-timeline.html', 'A · Time line'], ['B', 'b-line.html', 'B · The line'], ['B2', 'b2-simple.html', 'B2 · Simpler'], ['B3', 'b3-chains.html', 'B3 · Chains'], ['C', 'c-flow.html', 'C · What starts what']].map(d => `<a href="${d[1]}"${d[0] === draft ? ' aria-current="page"' : ''}>${d[2]}</a>`).join('')}<a href="index.html">All three</a></nav>`;
  function emptyHTML() {
    if (CALM) return `<section class="card page-empty"><h2>Nothing is working and nothing is waiting.</h2><p>${M.s.auto ? 'orch starts the next To do ticket by itself.' : 'orch does not start tickets by itself right now. Turn it on, or press Start on a ticket.'}</p><div class="page-empty-step">${M.s.auto ? '<a class="btn outline" href="../new.html">New ticket</a>' : '<button type="button" class="btn primary" data-act="auto-on" data-fid="auto-on">Start tickets by themselves</button>'}</div></section>`;
    return `<section class="card page-empty"><h2>${M.s.auto ? 'Nothing runs and nothing waits.' : 'Nothing runs and nothing waits. Auto start is off.'}</h2><p>${M.s.auto ? 'Auto start is on: orch starts the next To do ticket by itself.' : 'Turn Auto start on and orch starts To do tickets by itself. Or press Start on a ticket.'}</p><div class="page-empty-step">${M.s.auto ? '<a class="btn outline" href="../new.html">New ticket</a>' : '<button type="button" class="btn primary" data-act="auto-on" data-fid="auto-on">Turn on Auto start</button>'}</div></section>`;
  }
  function skeleton() {
    const lines = n => Array.from({ length: n }, (_, i) => `<div class="list-row"><span class="skeleton line${i % 2 ? ' short' : ''}"></span></div>`).join('');
    const box = n => `<div class="card" aria-hidden="true"><div class="card-h"><span class="skeleton line short"></span></div>${lines(n)}</div>`;
    return `<div class="skeleton-page" aria-busy="true" aria-label="Loading"><span class="skeleton line short"></span>${draft === 'C' ? `<div class="q47-sk-grid">${box(2)}${box(2)}${box(2)}</div>${box(3)}` : box(5) + box(4)}</div>`;
  }
  let body, wasPhone = phone();
  function render() {
    const a = document.activeElement, fid = a && a.dataset ? a.dataset.fid : '', key = fid ? fid.split(':').pop() : '';
    LINKS = [];
    body.innerHTML = isEmpty() ? emptyHTML() : draft === 'A' ? viewA() : draft === 'B' ? viewB() : S2 ? viewB2() : S3 ? viewB3() : viewC();
    markChain();
    document.querySelectorAll('[data-say]').forEach(n => { n.innerHTML = headline(); n.hidden = isEmpty(); });
    syncSettings(); drawLinks();
    if (fid && !document.querySelector('dialog[open]')) {
      const again = document.querySelector(`[data-fid="${fid}"]:not([disabled])`) || (key && document.querySelector(`[data-fid="open:${key}"]`)) || document.querySelector('[data-say]');
      if (again && again !== document.activeElement) { if (!again.hasAttribute('data-fid')) again.tabIndex = -1; again.focus({ preventScroll: true }); }
    }
  }
  function build() {
    if (state === 'loading') { root.innerHTML = draftsBar() + skeleton(); return; }
    if (state === 'error') {
      root.innerHTML = draftsBar() + '<div class="card" id="q47-err"></div>';
      document.getElementById('q47-err').append(UI.state({ kind: 'error', title: 'This page did not load', text: 'Your tickets and helpers are not touched. Load it again.', action: { label: 'Load again', onClick: () => { const u = new URL(location.href); u.searchParams.set('state', 'loaded'); location.href = u.href; } } }));
      return;
    }
    const sayP = '<p class="q47-say" data-say role="status"></p>';
    if (draft === 'A') root.innerHTML = `${draftsBar()}<div class="columns q47-cols"><div class="q47-main">${sayP}<div id="q47-body" class="q47-body"></div></div><aside class="card q47-set" aria-labelledby="q47-h-set"><div class="card-h"><h2 id="q47-h-set">Settings</h2></div><div class="q47-set-stack">${settingsStack()}</div></aside></div>`;
    else if (CALM) root.innerHTML = `${draftsBar()}${sayP}${S3 ? '<p class="meta muted q47-c-legend"><span aria-hidden="true">↳</span> starts by itself when the ticket above is in Review or Done</p>' : ''}<section class="card q47-s-set" aria-label="Settings">${settingsB2()}</section><div id="q47-body" class="q47-body"></div>`;
    else if (draft === 'B') root.innerHTML = `${draftsBar()}<section class="card q47-setbar" aria-label="Settings">${settingsBar()}</section>${sayP}<div id="q47-body" class="q47-body"></div>`;
    else root.innerHTML = `${draftsBar()}<div class="q47-chead">${sayP}<details class="menu q47-gear"><summary class="btn outline sm" data-fid="gear">${ic('settings')}Settings</summary><div class="menu-pop menu-pop-wide q47-pop" role="dialog" aria-label="Settings"><div class="q47-set-stack">${settingsStack()}</div></div></details></div><div id="q47-body" class="q47-body"></div>`;
    body = document.getElementById('q47-body');
    render();
    if (typeof ResizeObserver === 'function') new ResizeObserver(drawLinks).observe(body);
    addEventListener('resize', () => {
      const p = phone(), again = draft === 'A' && !isEmpty() && (p !== wasPhone || (!p && scale() !== PX));
      wasPhone = p; if (again) render(); else drawLinks();
    });
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(drawLinks);
  }

  /* ---------- changes: each one acts at once, says what it did and can be undone ---------- */
  function change(fn) {
    const before = JSON.stringify(M);
    let msg = fn(); if (!msg) return;
    const started = settle();
    if (started.length) msg += ` ${started.map(q).join(' and ')} ${started.length > 1 ? 'start' : 'starts'} now.`;
    render();
    toast(msg, () => { M = JSON.parse(before); render(); });
  }
  const placeOf = k => M.line.findIndex(x => x.key === k) + 1;
  const pull = k => { for (const kind of ['line', 'after', 'skipped']) M[kind] = M[kind].filter(x => x.key !== k); M.timed = M.timed.filter(x => x.key !== k || x.repeat); };
  function startNow(k, lead) {
    const f = find(k), prio = f && f.x.prio || 'normal';
    pull(k);
    if (!full()) { M.running.push({ key: k, signal: 'working', says: 'Just started', left: null }); return `${lead || ''}${q(k)} started.`; }
    M.line.unshift({ key: k, prio, you: true });
    const p = plan()[k];
    return `${lead || ''}${q(k)} is first in line. Every helper is busy: it starts when one is free${p.at != null ? `, in about ${dur(p.at)}` : ''}.`;
  }
  const ACT = {
    start: k => startNow(k),
    nowait(k) { const a = M.after.find(y => y.key === k); return a ? startNow(k, `No longer waits for ${q(a.on)}. `) : ''; },
    move(k, d) {
      const i = M.line.findIndex(x => x.key === k), j = i + Number(d); if (i < 0 || j < 0 || j >= M.line.length) return '';
      const x = M.line[i]; M.line[i] = M.line[j]; M.line[j] = x; x.moved = true;
      return `${q(k)} is now place ${j + 1} in line.`;
    },
    prio(k, p) {
      const x = M.line.find(y => y.key === k); if (!x || x.prio === p) return '';
      x.prio = p; delete x.moved;
      const rank = y => (y.you ? -1 : { high: 0, normal: 1, low: 2 }[y.prio]);
      M.line = M.line.map((y, i) => [y, i]).sort((a, b) => rank(a[0]) - rank(b[0]) || a[1] - b[1]).map(y => y[0]);
      return `${q(k)} is ${p} priority now: place ${placeOf(k)} in line.`;
    },
    out(k) { pull(k); M.skipped.unshift({ key: k, why: 'hold' }); return `${q(k)} is out of the line. You hold it until you let it start.`; },
    unlink(k) {
      const a = M.after.find(y => y.key === k); if (!a) return '';
      pull(k); M.line.push({ key: k, prio: 'normal', base: 'todo' });
      return `${q(k)} no longer waits for ${q(a.on)}. It is in line, place ${placeOf(k)}.`;
    },
    relink(k, on) { const a = M.after.find(y => y.key === k); if (!a || a.on === on) return ''; a.on = on; return `${q(k)} now starts after ${q(on)} ${EV[a.when]}.`; },
    rewhen(k, w) { const a = M.after.find(y => y.key === k); if (!a || a.when === w) return ''; a.when = w; return `${q(k)} now starts when ${q(a.on)} ${EV[w]}.`; },
    back(k) { pull(k); M.line.push({ key: k, prio: 'normal', base: 'todo' }); return `${q(k)} is back in line, place ${placeOf(k)}.`; },
    todo(k) { pull(k); M.line.push({ key: k, prio: 'normal', base: 'todo' }); return `${q(k)} is in To do now: place ${placeOf(k)} in line.`; },
    top(k) {
      const i = M.line.findIndex(x => x.key === k); if (i < 1) return '';
      const x = M.line.splice(i, 1)[0]; x.moved = true; M.line.unshift(x);
      return `${q(k)} is now first in line.`;
    },
    off(k) { M.timed = M.timed.filter(x => x.key !== k); pull(k); M.skipped.unshift({ key: k, why: 'hold' }); return `${q(k)} will not start by itself. You find it under “Won’t start by itself”.`; },
    wait(k, on) {
      const a = M.after.find(y => y.key === k);
      if (a) { if (a.on === on) return ''; a.on = on; } else { M.timed = M.timed.filter(x => x.key !== k); pull(k); M.after.push({ key: k, on, when: 'review' }); }
      return `${q(k)} now starts after ${q(on)}.`;
    },
    'auto-on'() { M.s.auto = true; if (CALM) return SAID.auto(true); return `Auto start is on: orch starts To do tickets by itself, up to ${plural(M.s.target, 'helper', 'helpers')}.`; }
  };
  const SAID = {
    auto: v => (CALM ? (v ? `orch now starts tickets by itself, up to ${plural(M.s.target, 'helper', 'helpers')} at once.` : 'orch no longer starts tickets by itself. Helpers at work go on.') : v ? `Auto start is on: orch starts To do tickets by itself, up to ${plural(M.s.target, 'helper', 'helpers')}.` : 'Auto start is off: a ticket starts only when you press Start. Helpers at work go on.'),
    prepare: v => (v ? `New tickets are made ready when saved: a helper prepares each one first, up to ${D.prepareLimit} a day.` : 'New tickets are no longer made ready when saved: they stay as you wrote them.'),
    target: v => (CALM ? `orch now keeps ${plural(v, 'helper', 'helpers')} at work at once.` : `The usual number is now ${plural(v, 'helper', 'helpers')} at once.`),
    share: v => `orch now aims to use up to ${v} % of this week’s budget by ${D.budget.reset}.`,
    limit: v => (v > 10 ? 'No helper limit: as many helpers as needed may work at once.' : `At most ${plural(v, 'helper works', 'helpers work')} at once.`)
  };

  /* ---------- the small Details click: one ticket, or how orch picks ---------- */
  function openTicket(k) {
    const f = find(k); if (!f) return;
    const P = plan(), box = document.createElement('div'); box.className = 'q47-sheet';
    const MORE = {
      running: () => 'A helper works on it now. When it is in Review, its helper is free for one ticket: the next in line.',
      line: () => (f.x.you ? 'Your own Start goes before the tickets orch starts by itself.' : 'orch picks in this order: your own Start, high priority, work of a run, the nearest due date, the oldest. One ticket for each helper that gets free.'),
      after: () => `${f.x.when === 'done' ? `You move ${name(f.x.on)} to Done after your review. Then this ticket` : `When ${name(f.x.on)} is in Review this ticket`} gets its summary and results and takes the next free helper, ahead of others of its priority.`,
      timed: () => (f.x.repeat ? 'It runs on its own schedule, so Auto start leaves it alone.' : 'It wakes at this time and starts by itself. If every helper is busy then, it waits in line first.'),
      skipped: () => ({ answer: 'A helper asked you something. It goes on when you answer.', hold: 'You took it out. Auto start leaves it alone until you let it start.', stopped: 'You stopped its helper, so orch does not start it again by itself.', backlog: 'Backlog tickets never start by themselves. Move it to To do when it is ready.' }[f.x.why])
    };
    const facts = [];
    if (f.kind === 'line') facts.push(['Place in line', String(P[k].place)], ['Priority', f.x.prio[0].toUpperCase() + f.x.prio.slice(1)]);
    if (f.kind === 'after') facts.push(['Waits for', `${name(f.x.on)} (${f.x.on})`]);
    const prio = f.kind === 'line' ? `<div class="segmented" role="group" aria-label="Priority">${['high', 'normal', 'low'].map(p => `<button type="button" class="btn" aria-pressed="${f.x.prio === p}" data-act="prio" data-arg="${p}" data-key="${k}">${p[0].toUpperCase() + p.slice(1)}</button>`).join('')}</div>` : '';
    const noMenu = acts(k).replace(/<details[\s\S]*<\/details>/, '');
    box.innerHTML = `<p class="key">${k}</p><p><strong>${WHERE[f.kind]}</strong> · ${needsYou(k) ? NEED : esc(says(k, P))}</p><p class="muted">${esc(MORE[f.kind]())}</p>`
      + (facts.length ? `<dl class="q47-facts">${facts.map(x => `<div><dt>${x[0]}</dt><dd>${esc(x[1])}</dd></div>`).join('')}</dl>` : '')
      + prio
      + `<div class="row q47-sheet-acts">${f.kind === 'running' ? '' : noMenu}${f.kind === 'line' ? btn('out', k, 'Take out of line', 'ghost') : f.kind === 'after' ? btn('unlink', k, 'Wait in line instead', 'ghost') : ''}<a class="btn ghost sm" href="${TICKET}">Open ticket</a></div>`;
    UI.sheet(name(k), box);
  }
  function openInfo() {
    const box = document.createElement('div'); box.className = 'q47-sheet';
    box.innerHTML = `<p>Each helper that gets free takes one ticket, the next To do ticket in this order:</p><ol><li>A ticket you started yourself</li><li>High priority first, low priority last</li><li>Work that belongs to a run</li><li>The nearest due date</li><li>The oldest ticket</li></ol>
      <p class="muted">A ticket that waited for another one joins the line when that ticket is ready, ahead of the others of its priority.</p>
      <p class="muted">It never starts a ticket that waits for your answer, that you hold, whose helper you stopped, that has its own schedule or that is in Backlog.</p>
      <p class="muted">How many helpers: your usual number. When the week is behind on its budget and the computer has room, orch goes up to twice that number; when the week is ahead it uses fewer; never more than the helper limit.</p>`;
    UI.sheet('How orch picks the next ticket', box);
  }

  document.addEventListener('click', e => {
    const b = e.target.closest('[data-act],[data-open],[data-step],[data-info],[data-story],[data-wait]');
    if (!b && body && S3 && !e.target.closest('details,a,button,dialog,input')) { const c = e.target.closest('.q47-chain.has-kids'); ui.chain = c && ui.chain !== c.dataset.chain ? c.dataset.chain : null; markChain(); return; }
    if (!b && body) { const r = e.target.closest('[data-rowopen]'); if (r && !e.target.closest('details,a,button')) openTicket(r.dataset.rowopen); }
    if (!b || !body) return;
    if (b.dataset.wait) { const m = b.closest('details.menu'); if (m) m.open = false; openWait(b.dataset.wait); return; }
    if (b.getAttribute('aria-disabled') === 'true' || b.disabled) return;
    const dlg = b.closest('dialog.sheet');
    if (b.dataset.step) {
      const id = b.dataset.step, c = SET[id], v = Math.max(c.min, Math.min(c.max, M.s[id] + Number(b.dataset.d) * c.step));
      if (v !== M.s[id]) change(() => { M.s[id] = v; return SAID[id](v); });
      return;
    }
    if (b.hasAttribute('data-story')) { ui.story = !ui.story; render(); return; }
    if (b.hasAttribute('data-info')) { openInfo(); return; }
    if (b.dataset.open) { openTicket(b.dataset.open); return; }
    const fn = ACT[b.dataset.act]; if (!fn) return;
    const menu = b.closest('details.menu'); if (menu) { menu.open = false; const s = menu.querySelector('summary'); if (s) s.focus({ preventScroll: true }); }
    if (dlg) dlg.close();
    change(() => fn(b.dataset.key, b.dataset.arg));
  });
  document.addEventListener('change', e => {
    const s = e.target.closest('[data-set]'); if (!s || !body) return;
    const id = s.dataset.set, v = s.checked;
    change(() => { M.s[id] = v; return SAID[id](v); });
  });

  document.addEventListener('toggle', e => { if (e.target.matches && e.target.matches('[data-wont]')) ui.wont = e.target.open; }, true);

  /* the Preview pill of the kit has Loaded, Loading, Empty: the drafts add Error */
  function addError() {
    const o = document.querySelector('.shared-preview .preview-options'); if (!o || o.querySelector('[data-preview-state=error]')) return;
    const e = document.createElement('button'); e.dataset.previewState = 'error'; e.textContent = 'Error'; e.setAttribute('aria-pressed', String(state === 'error'));
    o.insertBefore(e, o.querySelector('[data-preview-replay]'));
  }
  build();
  if (document.readyState === 'complete') addError(); else addEventListener('load', addError);
})();
