/* ORCH-4520: the Queue tab of the Tickets page, as the product draws it (pages/queue.js; owner approved draft B3 on
   ORCH-4507). Made-up data from queue-data.js; every switch, number and menu item only moves this page and says what
   it did in a toast with Undo. ?state=loaded|loading|empty|error|stopped|here|byhand picks the page state (Preview pill).
   ORCH-4982 (owner picked A on ORCH-4962): every open ticket has one place, long lists are short.
   Kit: .queue-*, .chain*, .num-step (widgets.css). */
(() => {
  const D = window.QMOCK, root = document.getElementById('queue');
  if (!D || !root) return;
  const state = new URLSearchParams(location.search).get('state') || 'loaded';
  document.documentElement.dataset.state = state;
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const ic = (n, s) => (typeof window.icon === 'function' ? window.icon(n, s || 16) : '');
  const toast = (m, undo) => { if (window.UI && UI.toast) UI.toast(m, undo); };
  const name = k => D.tickets[k] || k, q = k => `“${name(k)}”`;
  const TICKET = '../ticket/ticket-working.html', QUESTION = '../ticket/ticket-question.html';
  let M = JSON.parse(JSON.stringify({ s: D.settings, running: D.running, line: D.line, after: D.after, timed: D.timed, skipped: D.skipped, built: D.built, waits: D.waits }));
  if (state === 'empty') { M.running = []; M.line = []; M.after = []; M.timed = []; M.skipped = []; M.built = []; M.waits = []; M.s.auto = false; }
  const byHand = state === 'byhand';  // #6484: no add-on here starts a waiting ticket: no word promises a start
  let here = state === 'here';  // ORCH-5821: the switch came turned on with the files, nobody turned it on here
  let idle = state === 'stopped';  // ORCH-5761: the switch is on, but Automation does not run here
  const ui = { chain: null, open: {} };

  const limit = () => (M.s.limit > 20 ? Infinity : M.s.limit);
  const aim = () => Math.min(limit(), M.s.target);
  const full = () => M.running.length >= limit();
  const plan = () => D.schedule(M, limit(), aim());
  const dur = m => (m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ''}`);
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  const kids = k => M.after.filter(a => a.on === k);
  const below = k => kids(k).reduce((all, a) => all.concat(a.key, below(a.key)), []);
  const find = key => { for (const kind of ['running', 'line', 'after', 'timed', 'skipped', 'built', 'waits']) { const x = M[kind].find(y => y.key === key); if (x) return { kind, x }; } return null; };
  const isEmpty = () => !(M.running.length + M.line.length + M.after.length + M.timed.length + M.skipped.length + M.built.length + M.waits.length);
  function settle() {  // a ticket that may start right now starts
    const P = plan(), started = [];
    ['line', 'after'].forEach(kind => { M[kind] = M[kind].filter(x => { if (P[x.key].at !== 0) return true; M.running.push({ key: x.key, signal: 'working', left: null }); started.push(x.key); return false; }); });
    return started;
  }

  /* ---------- parts ---------- */
  const link = (k, t = name(k)) => `<a class="queue-t" href="${TICKET}" title="${esc(t)}">${esc(t)}</a>`;
  const row = (k, o) => `<div class="queue-row">${o.n ? `<span class="queue-n" aria-label="Place ${o.n} in line">${o.n}</span>` : ''}<div class="queue-main">${link(k, o.keyed ? `${k} ${name(k)}` : name(k))}<span class="queue-st${o.warn ? ' is-warn' : ''}">${esc(o.st || '')}</span></div>${o.end || ''}</div>`;
  const runSays = r => (r.signal === 'quiet' ? r.says.replace(/^Quiet/, 'no progress') : r.left != null ? `about ${dur(r.left)} left` : 'working');
  const lineSays = (x, P) => { const when = lineWhen(x, P); return x.trouble ? x.trouble + (when ? ` · ${when}` : '') : when; };
  const lineWhen = (x, P) => (idle ? 'waits until Automation runs' : here ? 'waits until you turn it on here' : P[x.key].off ? 'waits while Start tickets by themselves is off' : P[x.key].at != null ? `starts in about ${dur(P[x.key].at)}` : '');
  const timedSays = t => (t.repeat ? t.repeat.replace(/^E/, 'e').replace(/ (\d\d:\d\d)$/, ' at $1') : `starts by itself ${t.at.replace(/^Today /, 'today ')}`);
  const mi = (act, k, label, cls) => `<button type="button" class="menu-item${cls ? ` ${cls}` : ''}" role="menuitem" data-act="${act}" data-key="${k}">${label}</button>`;
  const radio = (k, p, on) => `<button type="button" class="menu-item" role="menuitemradio" aria-checked="${on}" data-act="prio" data-arg="${p}" data-key="${k}">${p[0].toUpperCase() + p.slice(1)}<span class="grow"></span>${on ? ic('check') : ''}</button>`;
  function menu(k, kind) {
    const f = find(k); let h = '';
    if (kind === 'line') h = (full() ? mi('first', k, 'Put first in line') : mi('start', k, 'Start now')) + `<p class="eyebrow queue-sep">Priority</p>${['high', 'normal', 'low'].map(p => radio(k, p, f.x.prio === p)).join('')}<button type="button" class="menu-item queue-sep" data-wait="${k}">Change what it waits for</button>`;
    else if (kind === 'after') h = mi('nowait-start', k, 'Start without waiting') + `<button type="button" class="menu-item" data-wait="${k}">Change what it waits for</button>` + mi('nowait', k, 'Don’t wait');
    else if (kind === 'timed') h = mi('start', k, 'Start now');
    h += mi('off', k, 'Don’t start by itself');
    return `<details class="menu menu-layer queue-menu"><summary class="btn ghost icon sm" aria-label="More for ${esc(name(k))}">${ic('more')}</summary><div class="menu-pop" role="menu">${h}</div></details>`;
  }
  function tree(k, P) {
    const c = kids(k); if (!c.length) return '';
    return `<ul class="chain-tree" aria-label="${byHand ? 'Waits for' : 'Starts after'} ${esc(name(k))}">${c.map(a => `<li><div class="chain-row"><div class="chain-main">${link(a.key)}<span class="chain-sub"><span class="chip outline">${a.when === 'done' ? 'when Done' : 'when in Review'}</span>${!byHand && P[a.key].at != null ? `<span class="queue-st">starts in about ${dur(P[a.key].at)}</span>` : ''}</span></div>${menu(a.key, 'after')}</div>${tree(a.key, P)}</li>`).join('')}</ul>`;
  }
  const chain = (k, html, P, num) => `<div class="chain${kids(k).length ? ' has-kids' : ''}${num ? ' is-num' : ''}${ui.chain === k ? ' is-on' : ''}" data-chain="${k}" role="listitem">${html}${tree(k, P)}</div>`;
  function card(id, title, n, follow, rows, tail, warn) {
    return `<section class="card queue-card" aria-labelledby="queue-h-${id}"><div class="card-h">${warn ? '<span class="sdot" style="--c:var(--warning)" aria-hidden="true"></span>' : ''}<h2 id="queue-h-${id}">${title}</h2><span class="count-n">${n}</span>${follow ? `<span class="muted">+ ${follow} that ${follow === 1 ? 'follows' : 'follow'}</span>` : ''}</div><div role="list">${rows || '<p class="queue-row muted">None</p>'}</div>${tail || ''}</section>`;
  }

  /* ---------- settings ---------- */
  const SET = { target: [1, 20, 1], share: [50, 100, 5], limit: [2, 21, 1] };
  const step = (id, label, words, less, more) => { const v = M.s[id], [lo, hi] = SET[id];
    return `<span class="num-step" role="group" aria-label="${label}"><button type="button" class="btn outline icon sm" data-step="${id}" data-d="-1" aria-label="${less}" aria-disabled="${v <= lo}">${ic('minus')}</button><output class="num-step-v">${words}</output><button type="button" class="btn outline icon sm" data-step="${id}" data-d="1" aria-label="${more}" aria-disabled="${v >= hi}">${ic('plus')}</button></span>`; };
  const sw = (id, label) => `<button type="button" class="switch" role="switch" aria-label="${label}" aria-checked="${!!M.s[id]}" data-set="${id}"></button>`;
  function settings() {
    const item = (l, c) => `<div class="queue-set-item"><span class="queue-set-l">${l}</span>${c}</div>`, prow = (l, c) => `<div class="queue-pop-row"><strong>${l}</strong>${c}</div>`;
    return `<section class="card queue-set" aria-label="Settings"><div class="queue-set-row">${item('Start tickets by themselves', sw('auto', 'Start tickets by themselves'))}${item('Helpers working at once', step('target', 'Helpers working at once', M.s.target, 'Fewer helpers at once', 'More helpers at once'))}<span class="grow"></span><details class="menu menu-layer queue-more"${ui.more ? ' open' : ''} data-more><summary class="btn ghost sm">More settings</summary><div class="menu-pop menu-pop-wide queue-pop" role="dialog" aria-label="More settings">${prow('Never more than', step('limit', 'Never more than', M.s.limit > 20 ? 'No limit' : M.s.limit, 'Lower the helper limit', 'Raise the helper limit'))}${prow('Use of the weekly budget', step('share', 'Use of the weekly budget', `up to ${M.s.share} %`, 'Use less of the weekly budget', 'Use more of the weekly budget'))}${prow('Prepare new tickets when I save', sw('prepare', 'Prepare new tickets when I save'))}<div class="queue-pop-foot"><p class="meta muted">${D.budget.used} % of this week used · resets ${D.budget.reset}</p><div class="progress queue-budget" role="progressbar" aria-label="This week’s budget" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${D.budget.used}"><span style="width:${D.budget.used}%"></span></div><button type="button" class="btn ghost sm" data-info>How orch picks the next ticket</button></div></div></details></div></section>`;
  }

  /* ---------- the page ---------- */
  const WAITS = [['computer', 'The computer is busy', 'they start by themselves when it has room'], ['ticket', 'For another ticket'], ['tickets', 'For its sub-tickets'], ['pr', 'For a pull request'], ['review', 'For a review'], ['other', 'For something else']];
  const fol = list => list.reduce((n, x) => n + below(x.key).length, 0);
  /* a ticket that others wait for but that is not in line stands with them on the Waiting card (ORCH-4959) */
  const heads = () => M.skipped.filter(x => x.why !== 'answer' && kids(x.key).length);
  const groups = () => WAITS.map(([id, label, note]) => { const rows = id === 'ticket' ? heads() : M.waits.filter(x => x.reason === id); return { id, label, note, rows, n: (id === 'ticket' ? 0 : rows.length) + fol(rows) }; }).filter(g => g.n);
  function first(id, list, n, draw) {  // the first rows of a long list, then one button for the rest
    const all = ui.open[id] || list.length <= n;
    return (all ? list : list.slice(0, n)).map(draw).join('') + (all ? '' : `</div><div class="queue-rest"><button type="button" class="btn ghost sm" data-rest="${id}">Show ${list.length - n} more</button>`);
  }
  const fold = (id, title, note, html) => `<details class="card queue-wont" data-fold="${id}"${ui.open[id] ? ' open' : ''}><summary>${title}${note ? `<span class="queue-st">${note}</span>` : ''}<span class="chev" aria-hidden="true"></span></summary>${html}</details>`;
  function body() {
    const P = plan();
    const asking = M.skipped.filter(x => x.why === 'answer'), stuck = M.running.filter(r => r.signal === 'quiet');
    const need = asking.map(x => chain(x.key, row(x.key, { st: 'orch has a question', end: `<a class="btn primary sm" href="${QUESTION}" aria-label="Answer: ${esc(name(x.key))}">Answer</a>` }), P))
      .concat(stuck.map(r => row(r.key, { st: runSays(r), warn: true, end: `<a class="btn outline sm" href="${TICKET}" aria-label="Open ${esc(name(r.key))}">Open</a>` })));
    const WONT = { hold: ['paused by you', 'back', 'Resume'], stopped: ['stopped by you', 'back', 'Resume'], backlog: ['in Backlog', 'todo', 'Move to To do'] };
    const wontRow = x => row(x.key, { st: WONT[x.why][0], end: `<button type="button" class="btn outline sm" data-act="${WONT[x.why][1]}" data-key="${x.key}">${WONT[x.why][2]}</button>` });
    const stuckRow = x => { const n = below(x.key).length; return row(x.key, { keyed: true, st: `${x.why === 'backlog' ? 'is in Backlog' : WONT[x.why][0]} · ${n === 1 ? '1 ticket waits' : `${n} tickets wait`} for it and cannot start`, warn: true, end: `<button type="button" class="btn outline sm" data-act="${WONT[x.why][1]}" data-key="${x.key}">${WONT[x.why][2]}</button>` }); };
    const hs = heads(), wont = M.skipped.filter(x => x.why !== 'answer' && !hs.includes(x)), gs = groups();
    const reason = g => {
      const id = `wait-${g.id}`, on = !!ui.open[id], chains = g.id === 'ticket', sub = html => `<div class="queue-sub" role="list">${html}</div>`;
      const says = plural(g.n, 'ticket', 'tickets') + (chains ? ` in ${plural(g.rows.length, 'chain', 'chains')}` : g.note ? ` · ${g.note}` : '');
      return `<div class="chain" role="listitem"><div class="queue-row"><div class="queue-main"><span class="queue-t">${g.label}</span><span class="queue-st">${says}</span></div>${chains ? '' : `<button type="button" class="btn outline sm" data-show="${id}" aria-expanded="${on}" aria-label="${on ? 'Hide' : 'Show'}: ${g.label}">${on ? 'Hide' : 'Show'}</button>`}</div>${chains ? sub(g.rows.map(x => chain(x.key, stuckRow(x), P)).join('')) : on ? sub(g.rows.map(x => chain(x.key, row(x.key, { st: x.says }), P)).join('')) : ''}</div>`;
    };
    const timed = M.timed.length ? `<div class="queue-group"><h3 class="eyebrow">At a set time</h3><div role="list">${first('timed', M.timed, 3, t => chain(t.key, row(t.key, { st: timedSays(t), end: t.repeat ? '' : menu(t.key, 'timed') }), P))}</div></div>` : '';
    return `<div class="queue-body">${need.length ? card('need', 'Needs you', need.length, 0, need.join(''), '', true) : ''}`
      + card('run', 'Working now', M.running.length, fol(M.running), M.running.map(r => chain(r.key, row(r.key, { st: runSays(r), warn: r.signal === 'quiet' }), P)).join(''))
      + (M.built.length ? fold('built', `Built, waits for the merge (${M.built.length})`, 'nothing to do: the merge queue takes them', `<div role="list">${M.built.map(x => chain(x.key, row(x.key, {}), P)).join('')}</div>`) : '')
      + card('next', 'Next in line', M.line.length, fol(M.line), first('line', M.line, 8, x => chain(x.key, row(x.key, { n: M.line.indexOf(x) + 1, st: lineSays(x, P), warn: !!x.trouble, end: menu(x.key, 'line') }), P, true)), timed)
      + (gs.length ? card('wait', 'Waiting', gs.reduce((n, g) => n + g.n, 0), 0, gs.map(reason).join('')) : '')
      + (wont.length ? fold('wont', `Won’t start by itself (${wont.length})`, '', `<div role="list">${wont.map(x => wontRow(x)).join('')}</div>`) : '')
      + '</div>';
  }
  function headline() {
    const P = plan(), next = Object.keys(P).filter(k => P[k].at != null).sort((a, b) => P[a].at - P[b].at)[0];
    const gs = groups(), waiting = gs.reduce((n, g) => n + g.n, 0), busy = (gs.find(g => g.id === 'computer') || { n: 0 }).n;
    const follow = fol([...M.running, ...M.built, ...M.line, ...M.timed, ...M.skipped.filter(x => x.why === 'answer')]);
    const rest = [M.built.length && `${plural(M.built.length, 'is built and waits', 'are built and wait')} for the merge.`,
      waiting && `${plural(waiting, 'waits', 'wait')}${busy ? `, ${busy} of them for the computer` : ''}.`,
      M.timed.length && `${plural(M.timed.length, 'starts', 'start')} at a set time.`,
      follow && `${follow} more ${follow === 1 ? 'follows' : 'follow'} one of these.`].filter(Boolean).join(' ');
    return `<strong>${plural(M.running.length, 'helper is', 'helpers are')} working, ${plural(M.line.length, 'ticket is', 'tickets are')} in line.</strong> ${rest}${next ? ` Next to start: <a href="${TICKET}">${esc(name(next))}</a>, in about ${dur(Math.max(1, P[next].at))}.` : ''}`;
  }
  function render() {
    if (state === 'loading') { root.innerHTML = `<div class="skeleton-page" aria-busy="true" aria-label="Loading"><span class="skeleton line short"></span>${[5, 4].map(n => `<div class="card" aria-hidden="true"><div class="card-h"><span class="skeleton line short"></span></div>${Array.from({ length: n }, (_, i) => `<div class="list-row"><span class="skeleton line${i % 2 ? ' short' : ''}"></span></div>`).join('')}</div>`).join('')}</div>`; return; }
    if (state === 'error') { root.innerHTML = '<div class="card" id="queue-err"></div>'; document.getElementById('queue-err').append(UI.state({ kind: 'error', title: 'The queue did not load', text: 'Your tickets and helpers are not touched. Load it again.', action: { label: 'Load again', onClick: () => { location.search = '?state=loaded'; } } })); return; }
    const empty = isEmpty();
    root.innerHTML = (empty ? '' : `<p class="queue-say" role="status">${headline()}</p>`)
      + (M.after.length ? '<p class="meta muted queue-legend"><span aria-hidden="true">↳</span> ' + (byHand ? 'waits until the ticket above is in Review or Done. Nothing starts it by itself here.' : 'starts by itself when the ticket above is in Review or Done') + '</p>' : '')
      + settings()
      + (idle ? '<div class="banner page-notice attn" role="status"><p class="grow"><strong>Nothing starts by itself until Automation runs.</strong> It is stopped here.</p><button type="button" class="btn primary sm" data-act="auto-start">Start Automation</button></div>' : '')
      + (here ? '<div class="banner page-notice attn" role="status"><p class="grow"><strong>Nothing starts by itself on this computer until you turn it on here.</strong> It came turned on with this workspace.</p><button type="button" class="btn outline sm" data-act="here-on">Turn on here</button></div>' : '')
      + (empty ? `<section class="card page-empty"><h2>Nothing is working and nothing is waiting.</h2><p>${M.s.auto ? 'orch starts the next To do ticket by itself.' : 'orch does not start tickets by itself right now. Turn it on, or press Start on a ticket.'}</p><div class="page-empty-step">${M.s.auto ? '<a class="btn outline" href="new.html">New ticket</a>' : '<button type="button" class="btn primary" data-act="auto-on">Start tickets by themselves</button>'}</div></section>` : body());
    const sup = document.getElementById('queue-count'); if (sup) { sup.textContent = M.line.length || ''; sup.hidden = !M.line.length; }
  }

  /* ---------- changes: each acts at once, says what it did and can be undone ---------- */
  function change(fn) {
    const before = JSON.stringify(M); let msg = fn(); if (!msg) return;
    const started = settle(); if (started.length) msg += ` ${started.map(q).join(' and ')} ${started.length > 1 ? 'start' : 'starts'} now.`;
    render(); toast(msg, () => { M = JSON.parse(before); render(); });
  }
  const pull = k => { for (const kind of ['line', 'after', 'skipped']) M[kind] = M[kind].filter(x => x.key !== k); M.timed = M.timed.filter(x => x.key !== k || x.repeat); };
  const toLine = k => { pull(k); M.line.push({ key: k, prio: 'normal' }); };
  const ACT = {
    start(k) { pull(k); if (!full()) { M.running.push({ key: k, signal: 'working', left: null }); return `${q(k)} started.`; } M.line.unshift({ key: k, prio: 'high', you: true }); return `${q(k)} is first in line. Every helper is busy: it starts when one is free.`; },
    first(k) { const x = M.line.find(y => y.key === k); if (!x) return ''; M.line = [x].concat(M.line.filter(y => y !== x)); x.prio = 'high'; return `${q(k)} is first in line: it starts when a helper is free.`; },
    prio(k, p) { const x = M.line.find(y => y.key === k); if (!x || x.prio === p) return ''; x.prio = p; const r = y => ({ high: 0, normal: 1, low: 2 }[y.prio]); M.line = M.line.map((y, i) => [y, i]).sort((a, b) => r(a[0]) - r(b[0]) || a[1] - b[1]).map(y => y[0]); return `${q(k)} is ${p} priority now.`; },
    nowait(k) { toLine(k); return `${q(k)} no longer waits. It is in To do and starts in line.`; },
    'nowait-start'(k) { pull(k); M.running.push({ key: k, signal: 'working', left: null }); return `${q(k)} no longer waits and starts now.`; },
    off(k) { M.timed = M.timed.filter(x => x.key !== k); pull(k); M.skipped.unshift({ key: k, why: 'backlog' }); return `${q(k)} will not start by itself. It is in Backlog now.`; },
    back(k) { toLine(k); return `${q(k)} started.`; },
    todo(k) { toLine(k); return `${q(k)} is in To do now.`; },
    wait(k, on) { const a = M.after.find(y => y.key === k); if (a) { if (a.on === on) return ''; a.on = on; } else { pull(k); M.after.push({ key: k, on, when: 'review' }); } return `${q(k)} now starts after ${q(on)}.`; },
    rewhen(k, w) { const a = M.after.find(y => y.key === k); if (!a || a.when === w) return ''; a.when = w; return `${q(k)} now starts when the other ticket ${w === 'done' ? 'is Done' : 'is in Review'}.`; },
    'here-on'() { here = false; return 'Turned on here.'; },
    'auto-start'() { idle = false; return 'Automation runs. orch now starts tickets by itself.'; },
    'auto-on'() { M.s.auto = true; return `orch now starts tickets by itself, up to ${plural(M.s.target, 'helper', 'helpers')} at once.`; }
  };
  const SAID = {
    auto: v => (v ? `orch now starts tickets by itself, up to ${plural(M.s.target, 'helper', 'helpers')} at once.` : 'orch no longer starts tickets by itself. Helpers at work go on.'),
    prepare: v => (v ? 'New tickets are prepared right away when you save them.' : 'New tickets stay as you wrote them until you press Start.'),
    target: v => `orch now starts no more helpers by itself while ${plural(v, 'helper works', 'helpers work')}.`,
    share: v => `orch now aims to use up to ${v} % of this week’s budget.`,
    limit: v => (v > 20 ? 'No helper limit: as many helpers as needed may work at once.' : `Never more than ${plural(v, 'helper', 'helpers')} at once.`)
  };
  function openWait(k) {
    const a = M.after.find(y => y.key === k) || null, no = new Set([k].concat(below(k)));
    const can = M.running.map(r => r.key).concat(M.line.map(x => x.key)).filter(x => !no.has(x));
    const pick = (label, on, attrs) => `<button type="button" class="menu-item" role="menuitemradio" aria-checked="${on}" ${attrs}>${label}<span class="grow"></span>${on ? ic('check') : ''}</button>`;
    const box = document.createElement('div'); box.className = 'queue-sheet';
    box.innerHTML = `<p class="muted">${esc(q(k))} ${byHand ? 'waits for the ticket you pick here. Nothing starts it by itself here.' : 'starts by itself after the ticket you pick here.'}</p><div class="queue-wait" role="group" aria-label="${byHand ? 'Wait for' : 'Start after'}">${pick('Nothing: it waits in line', !a, `data-act="nowait" data-key="${k}"`)}${can.map(c => pick(esc(name(c)), !!a && a.on === c, `data-act="wait" data-arg="${c}" data-key="${k}"`)).join('')}</div>`
      + (a ? `<p><strong>${byHand ? 'Wait until that ticket' : 'Start when that ticket'}</strong></p><div class="segmented" role="group" aria-label="${byHand ? 'Wait until that ticket' : 'Start when that ticket'}">${[['review', 'is in Review'], ['done', 'is Done']].map(([w, l]) => `<button type="button" class="btn" aria-pressed="${a.when === w}" data-act="rewhen" data-arg="${w}" data-key="${k}">${l}</button>`).join('')}</div>` : '');
    UI.sheet('Change what it waits for', box);
  }
  function openInfo() {
    const box = document.createElement('div'); box.className = 'queue-sheet';
    box.innerHTML = '<p>Each helper that gets free takes one ticket, the next To do ticket in this order:</p><ol><li>A ticket you started yourself</li><li>High priority first, low priority last</li><li>Work that belongs to a run</li><li>The nearest due date</li><li>The oldest ticket</li></ol><p class="muted">A ticket that waits for another one ' + (byHand ? 'waits until that ticket is in Review or Done. Nothing starts it by itself here.' : 'starts by itself when that ticket is in Review or Done.') + '</p><p class="muted">It never starts a ticket that waits for your answer, that a person holds, whose helper you stopped, that has its own schedule or that is in Backlog.</p><p class="muted">How many helpers: Helpers working at once, fewer while the week’s budget goes too fast, and never more than the helper limit. Your own Start always goes, up to the helper limit.</p>';
    UI.sheet('How orch picks the next ticket', box);
  }

  document.addEventListener('click', e => {
    const b = e.target.closest('[data-act],[data-step],[data-set],[data-info],[data-wait],[data-rest],[data-show]');
    if (!b) { const c = e.target.closest('.chain.has-kids'); if (c && !e.target.closest('a,button,details')) { ui.chain = ui.chain === c.dataset.chain ? null : c.dataset.chain; render(); } return; }
    if (b.getAttribute('aria-disabled') === 'true') return;
    const m = b.closest('details.menu'); if (m && !b.dataset.step && !b.dataset.set) m.open = false;
    const dlg = b.closest('dialog'); if (dlg && b.dataset.act) dlg.close();
    ui.more = !!document.querySelector('[data-more][open]');
    if (b.dataset.wait) { openWait(b.dataset.wait); return; }
    if (b.dataset.rest) { ui.open[b.dataset.rest] = true; render(); return; }
    if (b.dataset.show) { ui.open[b.dataset.show] = !ui.open[b.dataset.show]; render(); root.querySelector(`[data-show="${b.dataset.show}"]`).focus(); return; }
    if (b.hasAttribute('data-info')) { openInfo(); return; }
    if (b.dataset.set) { const id = b.dataset.set; change(() => { M.s[id] = !M.s[id]; return SAID[id](M.s[id]); }); return; }
    if (b.dataset.step) { const id = b.dataset.step, [lo, hi, st] = SET[id], v = Math.max(lo, Math.min(hi, M.s[id] + Number(b.dataset.d) * st)); if (v !== M.s[id]) change(() => { M.s[id] = v; return SAID[id](v); }); return; }
    const fn = ACT[b.dataset.act]; if (fn) change(() => fn(b.dataset.key, b.dataset.arg));
  });
  document.addEventListener('toggle', e => { if (e.target.matches && e.target.matches('[data-fold]')) ui.open[e.target.dataset.fold] = e.target.open; }, true);
  render();
})();
