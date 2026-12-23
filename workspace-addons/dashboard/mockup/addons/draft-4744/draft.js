/* ORCH-4744 drafts: how an add-on made in a workspace could look. One renderer, three ideas: body[data-draft=A|B|C].
   A = one calm sheet (a sentence first, then aligned rows), B = tiles and dials (a grid, a dial is the hero),
   C = pick and look (a short list at the left, the chosen thing large at the right).
   Every screen has its own link: #<template>/<state>[/<filter or picked thing>]. Everything is drawn from the plain
   data in data.js (text, numbers, tones), as an add-on would send it. Nothing is saved or sent. */
(() => {
  const D = window.D4744, draft = document.body.dataset.draft, root = document.getElementById('x47');
  if (!D || !root) return;
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const ic = (n, size) => (window.icon ? window.icon(n, size || 16) : '');
  const clone = x => JSON.parse(JSON.stringify(x));
  const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
  const lower = s => s.charAt(0).toLowerCase() + s.slice(1);
  const toast = (m, undo) => { if (window.UI && UI.toast) UI.toast(m, undo); };

  const VIEWS = [['board', 'Status board'], ['devices', 'Device list'], ['meters', 'Meter page'], ['table', 'Table'], ['home', 'Card on Home']];
  const SCENES = [['loaded', 'Loaded'], ['empty', 'Empty'], ['lost', 'Cannot be reached'], ['long', 'Very long values']];
  const NAMES = { A: 'A · One calm sheet', B: 'B · Tiles and dials', C: 'C · Pick and look', D: 'D · Free kit and own design' };
  const ui = { view: 'board', scene: 'loaded', sub: '', S: null, at: null, asOf: D.asOf, busy: {} };

  /* ---------- pieces every draft uses ---------- */
  const DOT = { good: 'ok', info: 'working', warn: 'warn', bad: 'bad', neutral: 'idle' };
  /* a tone never comes alone: the dot and its word */
  const st = (tone, word, cls) => `<span class="x47-st${cls ? ' ' + cls : ''}" data-tone="${tone}"><span class="dot ${DOT[tone] || 'idle'}" aria-hidden="true"></span><span>${esc(word)}</span></span>`;
  const devIc = (d, size) => `<span class="x47-ic" data-tone="${d.tone}" aria-hidden="true">${ic(d.icon, size || 16)}</span>`;
  function actBtn(d, cls) {
    if (!d.act) return '';
    if (ui.busy[d.id]) return `<button type="button" class="${cls || 'btn outline sm'}" aria-busy="true" disabled><span class="spinner" aria-hidden="true"></span>Trying</button>`;
    return `<button type="button" class="${cls || 'btn outline sm'}" data-act="${d.id}">${esc(d.act.label)}</button>`;
  }
  const barCls = m => (m.tone === 'warn' ? ' is-near' : m.tone === 'bad' ? ' is-full' : '');
  const bar = (m, cls) => `<div class="progress x47-prog${barCls(m)}${cls ? ' ' + cls : ''}" role="img" aria-label="${esc(m.label)}: ${esc(m.value)}"><span style="--value:${m.pct}%"></span></div>`;
  const fine = d => d.tone === 'good' || d.tone === 'info';
  const jobsOf = id => ui.S.jobs.filter(j => j.dev === id);
  const running = () => ui.S.jobs.filter(j => j.tag === 'running');
  /* the one short fact of a thing, for small places */
  function brief(d) {
    if (d.lost) return `Last answer ${d.seen}`;
    if (!d.on) return 'Off';
    if (d.kind === 'printer') { const low = d.meters.slice().sort((a, b) => a.pct - b.pct)[0]; return `${low.label} ${low.short}`; }
    return `${d.meters[0].short} load · ${plural(jobsOf(d.id).filter(j => j.tag === 'running').length, 'job')}`;
  }
  const mainMeter = d => (d.kind === 'printer' ? d.meters.slice().sort((a, b) => a.pct - b.pct)[0] : d.meters[0]);
  /* what the main number of a thing means, in words: never a bare percentage */
  const says = d => { const m = mainMeter(d); return `${m.label} ${m.pct}%${d.left ? ' left' : ''}`; };
  /* the page in one sentence */
  function sum() {
    const ds = ui.S.devices, n = ds.length, ok = ds.filter(fine).length, rest = ds.filter(d => !fine(d));
    const tone = rest.some(d => d.tone === 'bad') ? 'bad' : rest.some(d => d.tone === 'warn') ? 'warn' : rest.length ? 'neutral' : 'good';
    const r = running().length;
    return {
      tone, ok, n, rest,
      label: { good: 'All fine', warn: 'Needs a look', bad: 'Something is wrong', neutral: 'Partly off' }[tone],
      head: ok === n ? `All ${n} are ready` : `${ok} of ${n} are ready`,
      sub: rest.length ? rest.map(d => `${d.name}: ${lower(d.word)}`).join(' · ') : `${plural(r, 'job')} running, room for more.`,
    };
  }
  function jobSum() {
    const j = ui.S.jobs, r = running().length, f = j.filter(x => x.tag === 'failed').length, d = j.filter(x => x.tag === 'done').length;
    return { tone: f ? 'warn' : 'good', label: f ? 'One to look at' : 'All fine', head: `${plural(r, 'job')} running now`, sub: `${d} done and ${f} failed since yesterday evening.`, r, f, d };
  }
  const needsFirst = ds => ds.filter(d => !fine(d)).concat(ds.filter(fine));
  const go = (view, sub) => `#${view}/${ui.scene}${sub ? '/' + sub : ''}`;

  /* the table: job names wrap, a failed job says why under its name, the result is a dot and a word */
  function table(rows, none) {
    if (!rows.length) return `<p class="x47-none">${esc(none || 'No jobs here.')}</p>`;
    return `<table class="x47-table"><thead><tr><th scope="col">Job</th><th scope="col">Ran on</th><th scope="col">Started</th><th scope="col">Took</th><th scope="col">Result</th></tr></thead><tbody>${rows.map(j => `
      <tr data-tone="${j.tone}"><td class="x47-t-main">${esc(j.name)}${j.why ? `<span class="x47-t-why">${esc(j.why)}</span>` : ''}</td>
      <td class="x47-t-on">${esc(j.on)}</td><td class="x47-nw">${esc(j.at)}</td><td class="x47-nw">${esc(j.took)}</td><td class="x47-t-res">${st(j.tone, j.word)}</td></tr>`).join('')}</tbody></table>`;
  }
  const FILTERS = [['all', 'All'], ['running', 'Running'], ['done', 'Done'], ['failed', 'Failed']];
  const byTag = tag => (tag === 'all' || !tag ? ui.S.jobs : ui.S.jobs.filter(j => j.tag === tag));
  const noneFor = tag => ({ running: 'Nothing is running now.', done: 'No finished jobs yet.', failed: 'No job failed. Good.' }[tag] || 'No jobs yet.');
  function meters(d, draw) {
    if (!d.on) return '<p class="x47-off">It is off, so there are no numbers. Turn it on to see them.</p>';
    return (d.lost ? `<p class="x47-old">These are the numbers from ${esc(d.seen)}, its last answer.</p>` : '') + draw(d.meters);
  }
  const heading = (empty) => `<header class="page-heading"><div><h1>${esc(D.name)}</h1><p class="muted">${esc(D.line)}</p></div>${empty ? '' : `<div class="page-heading-actions row"><span class="updated" role="status">As of ${esc(ui.asOf)}</span><button type="button" class="btn primary sm" data-refresh>${ic('refresh')}Check now</button></div>`}</header>`;
  const emptyPage = () => `<section class="card page-empty"><h2>No machine has reported in yet</h2><p>A spare computer or a printer shows up here once it is switched on and on the private network.</p><div class="page-empty-step"><button type="button" class="btn primary" data-refresh>Check now</button></div></section>`;
  /* the card as it sits on Home, at the width of Home's main column */
  const homeCard = (body, foot) => `<div class="x47-home"><p class="meta">Home, main column</p><section class="card home-card"><header class="card-h"><h2>${esc(D.name)}</h2><span class="grow"></span><span class="meta">As of ${esc(ui.asOf)}</span><a class="btn ghost sm" href="${go('board')}">Open →</a></header>${ui.S.devices.length ? body : '<div class="card-row muted">No machine has reported in yet.</div>'}</section>${foot || ''}</div>`;

  /* ================= A: one calm sheet ================= */
  const A = {
    say(s) { return `<div class="x47a-say" data-tone="${s.tone}">${st(s.tone, s.label)}<h2>${esc(s.head)}</h2><p>${esc(s.sub)}</p></div>`; },
    row(d, middle) {
      return `<div class="x47a-row" data-tone="${d.tone}">${devIc(d)}<div class="x47a-name"><strong>${esc(d.name)}</strong><span>${esc(d.place)}</span></div><div class="x47a-state">${st(d.tone, d.word)}</div><div class="x47a-mid">${middle}</div><div class="x47a-act">${actBtn(d)}</div></div>`;
    },
    group(title, ds, middle) { return ds.length ? `<h3 class="x47a-gh">${esc(title)}<span class="meta">${ds.length}</span></h3>${ds.map(d => A.row(d, middle(d))).join('')}` : ''; },
    board() {
      const ds = ui.S.devices, note = d => `<p>${esc(d.note)}</p>`;
      return `<section class="card x47a-sheet" aria-label="Machines by state">${A.say(sum())}${A.group('Needs a look', ds.filter(d => !fine(d)), note)}${A.group('Fine', ds.filter(fine), note)}</section>`;
    },
    devices() {
      const facts = d => `<dl class="x47a-facts">${d.facts.map(f => `<div><dt>${esc(f[0])}</dt><dd>${esc(f[1])}</dd></div>`).join('')}</dl>`;
      return `<section class="card x47a-sheet" aria-label="Machines">${A.say(sum())}<div class="x47a-row is-head" aria-hidden="true"><span></span><span>Name</span><span>State</span><span>What it has</span><span></span></div>${ui.S.devices.map(d => A.row(d, facts(d))).join('')}</section>`;
    },
    meters() {
      const lines = ms => `<div class="x47a-meters">${ms.map(m => `<div class="x47a-meter"><span class="x47a-m-l">${esc(m.label)}</span>${bar(m)}<span class="x47a-m-v">${esc(m.value)}</span>${st(m.tone, m.word, 'x47a-m-w')}</div>`).join('')}</div>`;
      return `<section class="card x47a-sheet" aria-label="Meters">${A.say(sum())}${ui.S.devices.map(d => `<div class="x47a-dev${d.lost ? ' is-old' : ''}">${A.row(d, `<p>${esc(d.note)}</p>`)}<div class="x47a-under">${meters(d, lines)}</div></div>`).join('')}</section>`;
    },
    table() {
      const tag = ui.sub || 'all';
      const tabs = `<div class="tabs" role="tablist" aria-label="Show jobs">${FILTERS.map(f => `<a role="tab" href="${go('table', f[0] === 'all' ? '' : f[0])}" aria-selected="${tag === f[0]}">${f[1]}<sup>${byTag(f[0]).length}</sup></a>`).join('')}</div>`;
      return `<section class="card x47a-sheet" aria-label="Recent jobs">${A.say(jobSum())}<div class="x47a-tabs">${tabs}</div>${table(byTag(tag), noneFor(tag))}</section>`;
    },
    home() {
      const s = sum();
      return homeCard(`<div class="x47a-hsay">${st(s.tone, s.head)}</div>${needsFirst(ui.S.devices).map(d => `<div class="x47a-hrow">${devIc(d)}<strong>${esc(d.name)}</strong>${st(d.tone, d.word)}<span class="x47a-hfact">${esc(brief(d))}</span></div>`).join('')}`);
    },
  };

  /* ================= B: tiles and dials ================= */
  const B = {
    stats(items) { return `<div class="x47b-stats">${items.map(i => `<${i.href ? `a href="${i.href}" aria-current="${!!i.on}"` : 'div'} class="x47b-stat${i.text ? ' is-text' : ''}" data-tone="${i.tone || ''}"><span class="x47b-stat-l">${esc(i.label)}</span><strong>${esc(i.value)}</strong><span class="x47b-stat-s">${i.sub || ''}</span></${i.href ? 'a' : 'div'}>`).join('')}</div>`; },
    top() {
      const s = sum(), ds = ui.S.devices, r = running(), first = s.rest[0];
      const where = [...new Set(r.map(j => j.on))];
      return B.stats([
        { label: 'Ready', value: `${s.ok} of ${s.n}`, tone: s.tone, sub: st(s.tone, s.label) },
        { label: 'Jobs running', value: r.length, sub: r.length ? `on ${esc(where.length === 1 ? where[0] : plural(where.length, 'machine'))}` : 'Nothing right now' },
        first ? { label: 'Needs a look', value: first.word, text: true, tone: first.tone, sub: esc(first.name) } : { label: 'Needs a look', value: 'Nothing', text: true, sub: 'Every machine is fine' },
        { label: 'Machines on', value: `${ds.filter(d => d.on && !d.lost).length} of ${s.n}`, sub: `As of ${esc(ui.asOf)}` },
      ]);
    },
    line(d) {
      if (d.lost || !d.on) return brief(d);
      if (d.kind === 'printer') return 'Lowest ink: ' + mainMeter(d).label.toLowerCase();
      return plural(jobsOf(d.id).filter(j => j.tag === 'running').length, 'job') + ' running';
    },
    foot(d) { return `<footer class="x47b-foot"><span class="meta">${esc(B.line(d))}</span>${actBtn(d)}</footer>`; },
    board() {
      return B.top() + `<div class="x47b-grid">${needsFirst(ui.S.devices).map(d => { const n = jobsOf(d.id).filter(j => j.tag === 'running').length; return `<article class="card x47b-tile" data-tone="${d.tone}"><header class="x47b-tile-top">${st(d.tone, d.word)}${devIc(d, 20)}</header><div class="x47b-tile-body"><h3>${esc(d.name)}</h3><p class="x47b-place">${esc(d.place)}</p><p class="x47b-note">${esc(d.note)}</p></div>${B.foot(d)}</article>`; }).join('')}</div>`;
    },
    devices() {
      return `<div class="x47b-grid is-two">${ui.S.devices.map(d => `<article class="card x47b-dev" data-tone="${d.tone}"><header class="x47b-dev-h">${devIc(d, 20)}<div class="x47b-dev-t"><h3>${esc(d.name)}</h3><p class="x47b-place">${esc(d.place)}</p>${st(d.tone, d.word, 'x47-pill')}</div></header><p class="x47b-note x47b-dev-note">${esc(d.note)}</p><dl class="x47b-facts">${d.facts.map(f => `<div><dt>${esc(f[0])}</dt><dd>${esc(f[1])}</dd></div>`).join('')}</dl>${B.foot(d)}</article>`).join('')}</div>`;
    },
    meters() {
      const dials = d => ms => `<div class="x47b-dials" data-n="${ms.length}">${ms.map(m => `<div class="x47b-dial"><div class="x47b-ring${barCls(m)}${d.left ? ' is-left' : ''}" style="--p:${m.pct}" role="img" aria-label="${esc(m.label)}: ${esc(m.value)}"><span>${esc(m.pct)}%</span></div><strong>${esc(m.label)}</strong><span class="x47b-dial-v">${esc(m.value)}</span>${m.tone === 'good' || m.tone === 'neutral' ? '' : st(m.tone, m.word)}</div>`).join('')}</div>`;
      return `<div class="x47b-grid is-meters">${ui.S.devices.map(d => `<article class="card x47b-dev${d.lost ? ' is-old' : ''}" data-tone="${d.tone}"><header class="x47b-dev-h">${devIc(d, 20)}<div class="x47b-dev-t"><h3>${esc(d.name)}</h3><p class="x47b-place">${esc(d.place)}</p>${st(d.tone, d.word, 'x47-pill')}</div></header><p class="x47b-note x47b-dev-note">${esc(d.note)}</p><div class="x47b-dev-b">${meters(d, dials(d))}</div>${B.foot(d)}</article>`).join('')}</div>`;
    },
    table() {
      const tag = ui.sub || 'all', tone = { running: 'info', done: 'good', failed: 'bad' };
      const tiles = B.stats(FILTERS.map(f => ({ label: f[1], value: byTag(f[0]).length, href: go('table', f[0] === 'all' ? '' : f[0]), on: tag === f[0], tone: tone[f[0]], sub: f[0] === 'all' ? 'since yesterday evening' : st(tone[f[0]], f[0] === 'running' ? 'right now' : f[0] === 'done' ? 'went well' : 'to look at') })));
      return tiles + `<section class="card x47b-tablecard" aria-label="Recent jobs"><header class="card-h"><h2>${tag === 'all' ? 'Recent jobs' : esc(FILTERS.find(f => f[0] === tag)[1]) + ' jobs'}</h2><span class="grow"></span><span class="meta">${byTag(tag).length}</span></header>${table(byTag(tag), noneFor(tag))}</section>`;
    },
    home() {
      return homeCard(`<div class="x47b-home">${needsFirst(ui.S.devices).map(d => { const m = mainMeter(d); return `<a class="x47b-mini" href="${go('meters')}" data-tone="${d.tone}">${d.on && !d.lost ? `<span class="x47b-ring is-sm${barCls(m)}${d.left ? ' is-left' : ''}" style="--p:${m.pct}" aria-hidden="true"><span>${m.pct}%</span></span>` : `<span class="x47b-ring is-sm is-none" aria-hidden="true"><span>–</span></span>`}<span class="x47b-mini-t"><strong>${esc(d.name)}</strong>${st(d.tone, d.word)}<span class="meta">${esc(!d.on || d.lost ? B.line(d) : says(d))}</span></span></a>`; }).join('')}</div>`);
    },
  };

  /* ================= C: pick and look ================= */
  const C = {
    pick() { const ds = ui.S.devices; return ds.find(d => d.id === ui.sub) || needsFirst(ds)[0]; },
    item(d, cur, extra) { return `<a class="x47c-item" href="${go(ui.view, d.id)}" aria-current="${cur ? 'true' : 'false'}">${devIc(d)}<span class="x47c-item-t"><strong>${esc(d.name)}</strong>${st(d.tone, d.word)}${extra || ''}</span></a>`; },
    frame(list, pane, label) { return `<div class="x47c"><nav class="card x47c-list" aria-label="${esc(label)}">${list}</nav><section class="card x47c-pane" aria-live="polite">${pane}</section></div>`; },
    head(d, chip) { return `<header class="x47c-head">${devIc(d, 24)}<div class="x47c-head-t"><h2>${esc(d.name)}</h2><p>${esc(d.place)}</p>${chip ? st(d.tone, d.word, 'x47-pill') : ''}</div></header>`; },
    listHead() { const s = sum(); return `<div class="x47c-sum">${st(s.tone, s.head)}</div>`; },
    foot(d) { return `<footer class="x47c-foot"><span class="meta">${d.lost ? esc(brief(d)) : 'As of ' + esc(ui.asOf)}</span>${actBtn(d)}</footer>`; },
    board() {
      const d = C.pick(), js = jobsOf(d.id), run = js.filter(j => j.tag === 'running'), show = (run.length ? run : js).slice(0, 3);
      const pane = C.head(d) + `<div class="x47c-state" data-tone="${d.tone}">${st(d.tone, d.word)}<p>${esc(d.note)}</p></div>
        <h3 class="x47c-h">${run.length ? 'Running now' : 'Last jobs'}</h3>${show.length ? `<ul class="x47c-jobs">${show.map(j => `<li><span class="x47c-job-n">${esc(j.name)}</span><span class="meta">${esc(j.at)} · ${esc(j.took)}</span>${st(j.tone, j.word)}</li>`).join('')}</ul>` : '<p class="x47-none">No jobs yet.</p>'}` + C.foot(d);
      return C.frame(C.listHead() + needsFirst(ui.S.devices).map(x => C.item(x, x.id === d.id)).join(''), pane, 'Machines');
    },
    devices() {
      const d = C.pick();
      const pane = C.head(d, true) + `<dl class="x47c-facts">${d.facts.map(f => `<div><dt>${esc(f[0])}</dt><dd>${esc(f[1])}</dd></div>`).join('')}<div><dt>Right now</dt><dd>${esc(d.note)}</dd></div></dl>` + C.foot(d);
      return C.frame(C.listHead() + ui.S.devices.map(x => C.item(x, x.id === d.id, `<span class="meta">${esc(x.place)}</span>`)).join(''), pane, 'Machines');
    },
    meters() {
      const d = C.pick();
      const big = ms => `<div class="x47c-meters" data-n="${ms.length}">${ms.map(m => `<div class="x47c-meter"><span class="x47c-m-l">${esc(m.label)}</span><strong>${esc(m.short)}</strong>${bar(m, 'is-thick')}<span class="x47c-m-v">${esc(m.say || m.value)}</span>${st(m.tone, m.word)}</div>`).join('')}</div>`;
      const mini = x => (x.on && !x.lost ? bar(mainMeter(x), 'is-mini') + `<span class="meta">${esc(says(x))}</span>` : '');
      const pane = C.head(d, true) + `<div class="x47c-body${d.lost ? ' is-old' : ''}">${meters(d, big)}</div>` + C.foot(d);
      return C.frame(C.listHead() + ui.S.devices.map(x => C.item(x, x.id === d.id, mini(x))).join(''), pane, 'Machines');
    },
    table() {
      const ds = ui.S.devices, d = ds.find(x => x.id === ui.sub), rows = d ? jobsOf(d.id) : ui.S.jobs;
      const all = `<a class="x47c-item" href="${go('table')}" aria-current="${d ? 'false' : 'true'}"><span class="x47-ic" aria-hidden="true">${ic('list')}</span><span class="x47c-item-t"><strong>All machines</strong><span class="meta">${plural(ui.S.jobs.length, 'job')}</span></span></a>`;
      const list = all + ds.map(x => C.item(x, d && x.id === d.id, `<span class="meta">${plural(jobsOf(x.id).length, 'job')}</span>`)).join('');
      const pane = `<header class="x47c-head is-plain"><div class="x47c-head-t"><h2>Recent jobs</h2><p>${d ? 'On ' + esc(d.name) : 'On every machine'} · ${plural(rows.length, 'job')}</p></div></header>${table(rows, 'No jobs ran here yet.')}`;
      return C.frame(list, pane, 'Show jobs of');
    },
    home() {
      const s = sum(), ds = needsFirst(ui.S.devices), d = ds[0] || {}, rest = ds.slice(1);
      return homeCard(`<div class="x47c-home"><div class="x47c-count" data-tone="${s.tone}"><strong>${s.ok} of ${s.n}</strong><span>ready</span></div><div class="x47c-focus">${devIc(d, 20)}<div class="x47c-focus-t"><strong>${esc(d.name)}</strong>${st(d.tone, d.word)}<p>${esc(d.note)}</p></div>${actBtn(d)}</div></div><div class="x47c-rest">${rest.map(x => `<a href="${go('board', x.id)}">${st(x.tone, x.name)}<span class="meta">${esc(x.word)} · ${esc(brief(x))}</span></a>`).join('')}</div>`);
    },
  };

  /* ---------- draft chrome: which draft, which template, which state ---------- */
  function chrome() {
    const drafts = Object.keys(NAMES).map(k => `<a href="${k.toLowerCase()}.html${location.hash}"${k === draft ? ' aria-current="page"' : ''}>${NAMES[k]}</a>`).join('');
    const seg = (label, list, cur, href) => `<span class="x47-bar-l">${label}</span><span class="x47-seg">${list.map(v => `<a href="${href(v[0])}"${v[0] === cur ? ' aria-current="true"' : ''}>${v[1]}</a>`).join('')}</span>`;
    return `<nav class="x47-bar" aria-label="Drafts"><strong>Draft ORCH-4744</strong><a href="index.html">Overview</a>${drafts}<span class="grow"></span><span>Preview: nothing is saved or sent.</span></nav>
      <nav class="x47-bar" aria-label="Template and state">${seg('Template', VIEWS, ui.view, v => `#${v}/${ui.scene}`)}<span class="x47-bar-gap"></span>${seg('State', SCENES, ui.scene, s => `#${ui.view}/${s}`)}</nav>`;
  }

  function paint() {
    const set = { A, B, C }[draft], empty = !ui.S.devices.length;
    const body = ui.view === 'home' ? set.home() : heading(empty) + (empty ? emptyPage() : set[ui.view]());
    root.innerHTML = chrome() + `<div class="x47-page is-${ui.view}">${body}</div>`;
    const crumb = document.getElementById('current-section');
    if (crumb) crumb.textContent = ui.view === 'home' ? 'Home' : D.name;
  }
  function route() {
    const p = location.hash.replace(/^#/, '').split('/');
    const view = VIEWS.some(v => v[0] === p[0]) ? p[0] : 'board', scene = D.scenes[p[1]] ? p[1] : 'loaded';
    if (scene !== ui.at) { ui.S = clone(D.scenes[scene]); ui.at = scene; ui.busy = {}; }
    ui.view = view; ui.scene = scene; ui.sub = p[2] || '';
    paint();
  }

  /* ---------- the buttons: a command asks first (Yes or No, nothing to type), then shows what it did ---------- */
  let dlg = null;
  function ask(a, yes) {
    if (!dlg) { dlg = document.createElement('dialog'); dlg.className = 'dialog'; dlg.setAttribute('aria-labelledby', 'x47-ask-t'); document.body.append(dlg); }
    dlg.innerHTML = `<h2 id="x47-ask-t">${esc(a.ask)}</h2><p class="muted">${esc(a.lines)}</p><form method="dialog" class="actions x47-ask-acts"><button class="btn outline" value="no" autofocus>${esc(a.no)}</button><button class="btn" value="yes">${esc(a.yes)}</button></form>`;
    dlg.onclose = () => { if (dlg.returnValue === 'yes') yes(); };
    dlg.returnValue = ''; dlg.showModal();
  }
  function run(d) {
    const a = d.act, before = clone(ui.S), back = () => { ui.S = before; paint(); };
    if (a.verb === 'off') {
      ui.S.jobs.forEach(j => { if (j.dev === d.id && j.tag === 'running') { j.tag = 'waiting'; j.tone = 'neutral'; j.word = 'Waiting'; j.took = 'starts again on a free machine'; } });
      Object.assign(d, { tone: 'neutral', word: 'Off', on: false, lost: false, note: 'Turned off just now. Heavy jobs go to the other machine until it is on again.', act: { label: 'Turn on', did: `${d.name} is starting`, verb: 'on' } });
      paint(); toast(a.did, back);
    } else if (a.verb === 'on') {
      const was = D.scenes[ui.scene].devices.find(x => x.id === d.id);
      Object.assign(d, clone(was), d.lost ? {} : { note: 'Just turned on. It takes jobs again.' });
      paint(); toast(a.did);
    } else if (a.verb === 'test') {
      ui.S.jobs.unshift({ id: 'jt' + Date.now(), name: 'Print a test page', on: d.name, dev: d.id, at: 'Just now', took: 'a few seconds so far', tone: 'info', word: 'Running', tag: 'running' });
      d.note = 'A test page is printing now. ' + d.note;
      paint(); toast(a.did);
    } else if (a.verb === 'retry') {
      ui.busy[d.id] = true; paint();
      setTimeout(() => { delete ui.busy[d.id]; ui.asOf = 'just now'; paint(); toast(a.did); }, 1200);
    }
  }
  root.addEventListener('click', e => {
    const b = e.target.closest('[data-act]'), r = e.target.closest('[data-refresh]');
    if (r) { ui.asOf = 'just now'; paint(); toast(ui.S.devices.length ? 'Checked every machine just now' : 'Still no machine has reported in'); return; }
    if (!b) return;
    e.preventDefault();
    const d = ui.S.devices.find(x => x.id === b.dataset.act);
    if (!d) return;
    if (d.act.ask) ask(d.act, () => run(d)); else run(d);
  });
  window.addEventListener('hashchange', route);
  route();
})();
