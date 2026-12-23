/* ORCH-4744 draft D: the free building kit and own designs (the person's answer of 23 Dec: both).
   Kit: one page put together from plain choices; a template is only a starting point. Own design: a page the add-on
   brings itself, in a closed frame (sandbox, no address, no internet); its buttons can only name one of the add-on's
   own commands, and orch asks the question. Links: #kit/<arrange.numbers.machines.jobs.colour.piece>/<state>[/<thing>],
   #own/<plan|poster>/<state>, #home/<rows|dials|numbers>/<state>. Nothing is saved or sent. */
(() => {
  const D = window.D4744, root = document.getElementById('x47');
  if (!D || !root) return;
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const ic = (n, size) => (window.icon ? window.icon(n, size || 16) : '');
  const clone = x => JSON.parse(JSON.stringify(x));
  const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
  const toast = (m, undo) => { if (window.UI && UI.toast) UI.toast(m, undo); };

  /* ---------- the choices of the kit, each with the words a person would say to a helper ---------- */
  const KIT = [
    ['arr', 'Arrange', [['one', 'One column', 'everything in one column'], ['two', 'Two columns', 'two equal columns'], ['side', 'Wide and narrow', 'a wide and a narrow column'], ['pick', 'List and large view', 'a list on the left and the one I pick large on the right']]],
    ['nums', 'On top', [['tiles', 'Number tiles', 'number tiles on top'], ['line', 'One sentence', 'one sentence on top that says how things are'], ['off', 'Nothing', '']]],
    ['things', 'Machines as', [['rows', 'Rows', 'the machines as rows'], ['tiles', 'Tiles', 'the machines as coloured tiles'], ['dials', 'Dials', 'the machines with dials'], ['bars', 'Bars', 'the machines with bars'], ['off', 'Leave out', '']]],
    ['jobs', 'Jobs as', [['table', 'Table', 'the jobs as a table'], ['short', 'Short list', 'the jobs as a short list'], ['chart', 'Chart', 'a chart of the time each machine worked'], ['off', 'Leave out', '']]],
    ['col', 'Colour', [['mint', 'Mint', ''], ['blue', 'Blue', 'in blue'], ['violet', 'Violet', 'in violet']]],
    ['own', 'Own piece', [['off', 'None', ''], ['ink', 'Ink bottles', 'a drawing of the ink bottles']]],
  ];
  const PRESETS = [['Status board', 'side.tiles.tiles.short.mint.off'], ['Device list', 'one.line.rows.off.mint.off'], ['Meter page', 'one.off.dials.chart.blue.off'], ['Table', 'one.tiles.off.table.violet.off'], ['Pick and look', 'pick.line.bars.short.mint.off']];
  const TABS = [['kit', 'Building kit'], ['own', 'Own design'], ['home', 'Card on Home']];
  const OWN = [['plan', 'Office plan'], ['poster', 'Day poster'], ['broken', 'When it does not open']];
  const CARD = [['rows', 'Rows'], ['dials', 'Dials'], ['numbers', 'Numbers']];
  const SCENES = [['loaded', 'Loaded'], ['empty', 'Empty'], ['lost', 'Cannot be reached'], ['long', 'Very long values']];
  const ui = { tab: 'kit', kit: {}, own: 'plan', card: 'rows', scene: 'loaded', sub: '', S: null, at: null, asOf: D.asOf, busy: {} };
  const kitStr = k => KIT.map(o => k[o[0]]).join('.');
  const parseKit = s => { const p = String(s || '').split('.'), d = PRESETS[0][1].split('.'), k = {}; KIT.forEach((o, i) => { k[o[0]] = o[2].some(v => v[0] === p[i]) ? p[i] : d[i]; }); return k; };

  /* ---------- pieces ---------- */
  const DOT = { good: 'ok', info: 'working', warn: 'warn', bad: 'bad', neutral: 'idle' };
  const st = (tone, word, cls) => `<span class="x47-st${cls ? ' ' + cls : ''}" data-tone="${tone}"><span class="dot ${DOT[tone] || 'idle'}" aria-hidden="true"></span><span>${esc(word)}</span></span>`;
  const devIc = (d, size) => `<span class="x47-ic" data-tone="${d.tone}" aria-hidden="true">${ic(d.icon, size || 16)}</span>`;
  const actBtn = d => (!d.act ? '' : ui.busy[d.id] ? '<button type="button" class="btn outline sm" aria-busy="true" disabled><span class="spinner" aria-hidden="true"></span>Trying</button>' : `<button type="button" class="btn outline sm" data-act="${d.id}">${esc(d.act.label)}</button>`);
  const barCls = m => (m.tone === 'warn' ? ' is-near' : m.tone === 'bad' ? ' is-full' : '');
  const bar = m => `<div class="progress x47-prog${barCls(m)}" role="img" aria-label="${esc(m.label)}: ${esc(m.value)}"><span style="--value:${m.pct}%"></span></div>`;
  const ring = (m, d, sm) => `<div class="x47b-ring${sm ? ' is-sm' : ''}${barCls(m)}" style="--p:${m.pct}" role="img" aria-label="${esc(m.label)}: ${esc(m.value)}"><span>${m.pct}%</span></div>`;
  const fine = d => d.tone === 'good' || d.tone === 'info';
  const jobsOf = id => ui.S.jobs.filter(j => j.dev === id);
  const running = () => ui.S.jobs.filter(j => j.tag === 'running');
  const needsFirst = ds => ds.filter(d => !fine(d)).concat(ds.filter(fine));
  const lead = d => (d.left ? d.meters.slice().sort((a, b) => a.pct - b.pct)[0] : d.meters[0]);
  const says = d => (d.lost ? `Last answer ${d.seen}` : !d.on ? 'Off' : `${lead(d).label} ${lead(d).pct}%${d.left ? ' left' : ''}`);
  function sum() {
    const ds = ui.S.devices, rest = ds.filter(d => !fine(d)), ok = ds.length - rest.length;
    const tone = rest.some(d => d.tone === 'bad') ? 'bad' : rest.some(d => d.tone === 'warn') ? 'warn' : rest.length ? 'neutral' : 'good';
    return { tone, ok, n: ds.length, rest, head: rest.length ? `${ok} of ${ds.length} are ready` : `All ${ds.length} are ready`,
      sub: rest.length ? rest.map(d => `${d.name}: ${d.word.charAt(0).toLowerCase() + d.word.slice(1)}`).join(' · ') : `${plural(running().length, 'job')} running, room for more.` };
  }
  const card = (title, body, meta) => `<section class="card x47d-card"><header class="card-h"><h2>${esc(title)}</h2>${meta ? `<span class="grow"></span><span class="meta">${esc(meta)}</span>` : ''}</header>${body}</section>`;

  /* ---------- blocks: each can be drawn in several ways ---------- */
  const nums = {
    off: () => '',
    line() { const s = sum(); return `<div class="x47d-line" data-tone="${s.tone}"><h2>${esc(s.head)}</h2><p>${st(s.tone, s.sub)}</p></div>`; },
    tiles() {
      const s = sum(), f = ui.S.jobs.filter(j => j.tag === 'failed').length, d = ui.S.jobs.filter(j => j.tag === 'done').length;
      const t = (l, v, sub) => `<div class="x47b-stat"><span class="x47b-stat-l">${l}</span><strong>${v}</strong><span class="x47b-stat-s">${sub}</span></div>`;
      return `<div class="x47b-stats">${t('Machines ready', `${s.ok} of ${s.n}`, s.rest.length ? st(s.tone, `${plural(s.rest.length, 'machine')} to look at`) : st('good', 'All fine'))}${t('Jobs running', running().length, 'right now')}${t('Jobs done', d, 'since yesterday evening')}${t('Jobs failed', f, f ? st('bad', 'to look at') : 'since yesterday evening')}</div>`;
    },
  };
  const barList = d => `<div class="x47d-bars">${d.meters.map(m => `<div><span>${esc(m.label)}</span>${bar(m)}<span class="x47d-bar-v">${esc(m.value)}</span></div>`).join('')}</div>`;
  const dialList = d => `<div class="x47d-dials">${d.meters.map(m => `<div class="x47b-dial">${ring(m, d)}<strong>${esc(m.label)}</strong><span class="x47b-dial-v">${esc(m.value)}</span></div>`).join('')}</div>`;
  const old = d => (d.lost ? `<p class="x47-old">These are the numbers from ${esc(d.seen)}, its last answer.</p>` : '');
  const measured = (d, draw) => (d.on ? `<div class="${d.lost ? 'is-old' : ''}">${old(d)}${draw(d)}</div>` : '<p class="x47-off">It is off, so there are no numbers.</p>');
  const thingHead = d => `<header class="x47d-th">${devIc(d, 20)}<div><h3>${esc(d.name)}</h3><p>${esc(d.place)}</p></div>${st(d.tone, d.word)}</header>`;
  const withNumbers = draw => () => card('Machines', needsFirst(ui.S.devices).map(d => `<div class="x47d-thing">${thingHead(d)}${measured(d, draw)}<div class="x47d-act">${actBtn(d)}</div></div>`).join(''));
  const things = {
    off: () => '',
    rows: () => card('Machines', needsFirst(ui.S.devices).map(d => `<div class="x47d-row">${devIc(d)}<div class="x47d-row-n"><strong>${esc(d.name)}</strong><span>${esc(d.place)}</span></div><div class="x47d-row-s">${st(d.tone, d.word)}</div><p class="x47d-row-t">${esc(d.note)}</p><div class="x47d-row-a">${actBtn(d)}</div></div>`).join('')),
    tiles: () => `<div class="x47d-tiles">${needsFirst(ui.S.devices).map(d => `<article class="card x47b-tile" data-tone="${d.tone}"><header class="x47b-tile-top">${st(d.tone, d.word)}${devIc(d, 20)}</header><div class="x47b-tile-body"><h3>${esc(d.name)}</h3><p class="x47b-place">${esc(d.place)}</p><p class="x47b-note">${esc(d.note)}</p></div><footer class="x47b-foot"><span class="meta">${esc(says(d))}</span>${actBtn(d)}</footer></article>`).join('')}</div>`,
    dials: withNumbers(dialList),
    bars: withNumbers(barList),
  };
  const shortJobs = js => (js.length ? `<ul class="x47d-jobs">${js.map(j => `<li><strong>${esc(j.name)}</strong><span class="x47d-job-m">${st(j.tone, j.word)}<span class="meta">${esc(j.at)} · ${esc(j.took)}</span></span></li>`).join('')}</ul>` : '<p class="x47-none">No jobs yet.</p>');
  const mins = j => { const m = /(\d+) min/.exec(j.took); return m ? +m[1] : 0; };
  const jobs = {
    off: () => '',
    short: () => card('Last jobs', shortJobs(ui.S.jobs.filter(j => j.tag === 'failed').concat(ui.S.jobs.filter(j => j.tag !== 'failed')).slice(0, 5)), 'failed first'),
    table: () => card('Recent jobs', `<table class="x47-table"><thead><tr><th scope="col">Job</th><th scope="col">Ran on</th><th scope="col">Started</th><th scope="col">Took</th><th scope="col">Result</th></tr></thead><tbody>${ui.S.jobs.map(j => `<tr><td class="x47-t-main">${esc(j.name)}${j.why ? `<span class="x47-t-why">${esc(j.why)}</span>` : ''}</td><td class="x47-t-on">${esc(j.on)}</td><td class="x47-nw">${esc(j.at)}</td><td class="x47-nw">${esc(j.took)}</td><td class="x47-t-res">${st(j.tone, j.word)}</td></tr>`).join('')}</tbody></table>`, plural(ui.S.jobs.length, 'job')),
    chart() {
      const rows = ui.S.devices.map(d => [d.name, jobsOf(d.id).reduce((a, j) => a + mins(j), 0)]), max = Math.max(1, ...rows.map(r => r[1]));
      return card('Time worked', `<div class="x47d-chart">${rows.map(r => `<div><span>${esc(r[0])}</span><i style="--w:${Math.round(100 * r[1] / max)}%" aria-hidden="true"></i><strong>${r[1]} min</strong></div>`).join('')}</div>`, 'since yesterday evening');
    },
  };
  function pickPage(k) {
    const ds = needsFirst(ui.S.devices), d = ds.find(x => x.id === ui.sub) || ds[0], base = `#kit/${kitStr(k)}/${ui.scene}/`;
    const list = ds.map(x => `<a class="x47c-item" href="${base}${x.id}" aria-current="${x === d}">${devIc(x)}<span class="x47c-item-t"><strong>${esc(x.name)}</strong>${st(x.tone, x.word)}</span></a>`).join('');
    const inner = { dials: () => measured(d, dialList), bars: () => measured(d, barList), rows: () => `<dl class="x47c-facts">${d.facts.map(f => `<div><dt>${esc(f[0])}</dt><dd>${esc(f[1])}</dd></div>`).join('')}</dl>`, tiles: () => '', off: () => '' }[k.things]();
    const js = jobsOf(d.id), mine = k.jobs !== 'short' ? '' : `<h3 class="x47d-sub">Its last jobs</h3>${shortJobs(js.slice(0, 4))}`;
    const pane = `<header class="x47c-head">${devIc(d, 24)}<div class="x47c-head-t"><h2>${esc(d.name)}</h2><p>${esc(d.place)}</p>${st(d.tone, d.word, 'x47-pill')}</div></header><p class="x47d-note">${esc(d.note)}</p><div class="x47d-inner is-${k.things}">${inner}</div>${mine}<footer class="x47c-foot"><span class="meta">As of ${esc(ui.asOf)}</span>${actBtn(d)}</footer>`;
    return `<div class="x47c"><nav class="card x47c-list" aria-label="Machines">${list}</nav><section class="card x47c-pane" aria-live="polite">${pane}</section></div>${k.jobs === 'table' || k.jobs === 'chart' ? `<div class="x47d-col">${jobs[k.jobs]()}</div>` : ''}`;
  }
  const piece = k => (k.own === 'off' ? '' : card('Ink', '<div id="x47-own"></div>', 'designed in your workspace'));
  function kitPage(k) {
    const top = nums[k.nums]();
    if (k.arr === 'pick') return top + pickPage(k) + piece(k);
    const parts = [things[k.things](), piece(k) + jobs[k.jobs]()].filter(Boolean).map(p => `<div class="x47d-col">${p}</div>`);
    return top + (parts.length ? `<div class="x47d-cols is-${parts.length > 1 ? k.arr : 'one'}">${parts.join('')}</div>` : '');
  }

  /* ---------- page frame ---------- */
  const heading = empty => `<header class="page-heading"><div><h1>${esc(D.name)}</h1><p class="muted">${esc(D.line)}</p></div>${empty ? '' : `<div class="page-heading-actions row"><span class="updated" role="status">As of ${esc(ui.asOf)}</span><button type="button" class="btn primary sm" data-refresh>${ic('refresh')}Check now</button></div>`}</header>`;
  const emptyPage = () => '<section class="card page-empty"><h2>No machine has reported in yet</h2><p>A spare computer or a printer shows up here once it is switched on and on the private network.</p><div class="page-empty-step"><button type="button" class="btn primary" data-refresh>Check now</button></div></section>';
  function homePage() {
    const ds = needsFirst(ui.S.devices), s = sum();
    const body = !ds.length ? '<div class="card-row muted">No machine has reported in yet.</div>' : {
      rows: () => ds.map(d => `<div class="x47a-hrow">${devIc(d)}<strong>${esc(d.name)}</strong>${st(d.tone, d.word)}<span class="x47a-hfact">${esc(says(d))}</span></div>`).join(''),
      dials: () => `<div class="x47b-home">${ds.map(d => `<div class="x47b-mini">${d.on && !d.lost ? ring(lead(d), d, true) : '<span class="x47b-ring is-sm is-none" aria-hidden="true"><span>–</span></span>'}<span class="x47b-mini-t"><strong>${esc(d.name)}</strong>${st(d.tone, d.word)}<span class="meta">${esc(says(d))}</span></span></div>`).join('')}</div>`,
      numbers: () => `<div class="x47d-hnums"><div><strong>${s.ok} of ${s.n}</strong><span>machines ready</span></div><div><strong>${running().length}</strong><span>jobs running</span></div><div><strong>${ui.S.jobs.filter(j => j.tag === 'failed').length}</strong><span>jobs failed</span></div></div><div class="card-row">${st(s.tone, s.sub)}</div>`,
    }[ui.card]();
    return `<div class="x47-home"><section class="card home-card"><header class="card-h"><h2>${esc(D.name)}</h2><span class="grow"></span><span class="meta">As of ${esc(ui.asOf)}</span><a class="btn ghost sm" href="#kit/${PRESETS[0][1]}/${ui.scene}">Open →</a></header>${body}</section></div>`;
  }

  /* ---------- own design: the closed frame. The page gets the add-on's data; it may send back its height, or the
     name of one command and one machine. orch looks both up in its own list, asks the person, and runs it. ---------- */
  const VERBS = { off: 1, on: 1, test: 1, retry: 1 };
  let frame = null, frameKey = '', timer = 0;
  const post = () => { if (frame && frame.contentWindow) frame.contentWindow.postMessage({ orch: 'data', name: D.name, asOf: ui.asOf, busy: Object.keys(ui.busy), devices: ui.S.devices, jobs: ui.S.jobs }, '*'); };
  window.addEventListener('message', e => {
    if (!frame || e.source !== frame.contentWindow || !e.data || typeof e.data !== 'object') return;
    const m = e.data;
    if (m.orch === 'ready') { clearTimeout(timer); post(); }
    if (m.orch === 'height' && Number.isFinite(m.px)) frame.style.height = Math.min(2400, Math.max(160, Math.ceil(m.px))) + 'px';
    if (m.orch === 'act') { const d = ui.S.devices.find(x => x.id === m.target); if (d && d.act && VERBS[m.verb] && d.act.verb === m.verb) press(d, true); }
  });
  function ownPage() {
    const key = ui.own;
    if (key === 'broken') {
      frame = null; clearTimeout(timer);
      root.querySelector('.x47d-body').innerHTML = `<section class="card x47d-fail" role="status">${st('warn', 'The own page did not open. Below is the same add-on, drawn by orch.')}<a class="btn outline sm" href="#own/plan/${ui.scene}">Open it again</a></section>` + (ui.S.devices.length ? kitPage(parseKit(PRESETS[1][1])) : emptyPage());
      return;
    }
    if (frame && frameKey === key && document.getElementById('x47-own')) { ownLine(); post(); return; }
    root.querySelector('.x47d-body').innerHTML = '<div class="x47d-ownline"></div><div id="x47-own"></div>';
    ownLine(); mount(key, OWN.find(o => o[0] === key)[1]);
  }
  /* orch's own words above an own page: a page cannot hide what is wrong */
  function ownLine() {
    const bad = sum(), f = ui.S.jobs.filter(j => j.tag === 'failed').length, line = [bad.rest.length ? bad.sub : '', f ? `${plural(f, 'job')} failed` : ''].filter(Boolean).join(' · ');
    root.querySelector('.x47d-ownline').innerHTML = `${ui.S.devices.length ? st(bad.rest.length ? bad.tone : f ? 'bad' : 'good', line || 'All fine') : ''}<span class="meta">Page designed in your workspace. It cannot reach the internet.</span>`;
  }
  function mount(key, name) {
    frame = document.createElement('iframe');
    frame.setAttribute('sandbox', 'allow-scripts'); frame.setAttribute('allow', ''); frame.setAttribute('referrerpolicy', 'no-referrer');
    frame.title = `${D.name}: ${name}`; frame.className = 'x47d-frame'; frame.src = `own-${key}.html`; frameKey = key;
    document.getElementById('x47-own').append(frame);
  }

  /* ---------- draft chrome ---------- */
  const seg = (label, list, cur, href) => `<div class="x47d-set"><span class="x47-bar-l">${label}</span><span class="x47-seg">${list.map(v => `<a href="${href(v[0])}"${v[0] === cur ? ' aria-current="true"' : ''}>${v[1]}</a>`).join('')}</span></div>`;
  const wish = k => { const w = KIT.slice(0, 4).concat([KIT[5]]).map(o => o[2].find(v => v[0] === k[o[0]])[2]).concat(KIT[4][2].find(v => v[0] === k.col)[2]).filter(Boolean); return `Make me a page with ${w.length > 1 ? w.slice(0, -1).join(', ') + ' and ' + w[w.length - 1] : w[0]}.`; };
  function chrome() {
    const k = ui.kit, ks = kitStr(k), tabs = TABS.map(t => `<a role="tab" aria-selected="${t[0] === ui.tab}" href="#${t[0]}/${{ kit: ks, own: ui.own, home: ui.card }[t[0]]}/${ui.scene}">${t[1]}</a>`).join('');
    const scene = seg('State', SCENES, ui.scene, s => `#${ui.tab}/${{ kit: ks, own: ui.own, home: ui.card }[ui.tab]}/${s}`);
    const set = ui.tab === 'kit'
      ? `${seg('Start from', PRESETS.map(p => [p[1], p[0]]), ks, v => `#kit/${v}/${ui.scene}`)}<div class="x47d-kit">${KIT.map(o => seg(o[1], o[2].filter(v => !(k.arr === 'pick' && o[0] === 'things' && v[0] === 'off')), k[o[0]], v => `#kit/${kitStr(Object.assign({}, k, { [o[0]]: v }))}/${ui.scene}`)).join('')}</div>${scene}<p class="x47d-wish"><span class="x47-bar-l">You would say</span><q>${esc(wish(k))}</q></p>`
      : ui.tab === 'own' ? seg('Example', OWN, ui.own, v => `#own/${v}/${ui.scene}`) + scene
        : seg('Card as', CARD, ui.card, v => `#home/${v}/${ui.scene}`) + scene;
    return `<nav class="x47-bar" aria-label="Drafts"><strong>Draft ORCH-4744</strong><a href="index.html">Overview</a><a href="a.html">A</a><a href="b.html">B</a><a href="c.html">C</a><a href="d.html" aria-current="page">D · Free kit and own design</a><span class="grow"></span><span>Preview: nothing is saved or sent.</span></nav>
      <div class="tabs x47d-tabs" role="tablist" aria-label="Parts of the draft">${tabs}</div><div class="x47-bar x47d-panel" role="group" aria-label="Try it">${set}</div>`;
  }
  function paint() {
    const empty = !ui.S.devices.length;
    let shell = root.querySelector('.x47d-body');
    if (!shell) { root.innerHTML = '<div class="x47d-chrome"></div><div class="x47-page x47d"><div class="x47d-head"></div><div class="x47d-body"></div></div>'; shell = root.querySelector('.x47d-body'); }
    root.querySelector('.x47d-chrome').innerHTML = chrome();
    root.querySelector('.x47d').dataset.accent = ui.tab === 'kit' ? ui.kit.col : 'mint';
    root.querySelector('.x47d-head').innerHTML = ui.tab === 'home' ? '' : heading(empty && (ui.tab === 'kit' || ui.own === 'broken'));
    if (ui.tab === 'own') ownPage(); else { frame = null; clearTimeout(timer); shell.innerHTML = ui.tab === 'home' ? homePage() : empty ? emptyPage() : kitPage(ui.kit); if (document.getElementById('x47-own')) mount('ink', 'Ink bottles'); }
    const crumb = document.getElementById('current-section');
    if (crumb) crumb.textContent = ui.tab === 'home' ? 'Home' : D.name;
  }
  function route() {
    const p = location.hash.replace(/^#/, '').split('/');
    ui.tab = TABS.some(t => t[0] === p[0]) ? p[0] : 'kit';
    if (ui.tab === 'kit' || !ui.kit.arr) ui.kit = parseKit(ui.tab === 'kit' ? p[1] : '');
    if (ui.kit.arr === 'pick' && ui.kit.things === 'off') ui.kit.things = 'bars';
    if (ui.tab === 'own') ui.own = OWN.some(o => o[0] === p[1]) ? p[1] : 'plan';
    if (ui.tab === 'home') ui.card = CARD.some(o => o[0] === p[1]) ? p[1] : 'rows';
    ui.scene = D.scenes[p[2]] ? p[2] : 'loaded'; ui.sub = p[3] || '';
    if (ui.scene !== ui.at) { ui.S = clone(D.scenes[ui.scene]); ui.at = ui.scene; ui.busy = {}; ui.asOf = D.asOf; }
    paint();
  }

  /* ---------- commands: the same question and the same result, from the kit or from an own page ---------- */
  let dlg = null;
  function press(d, own) {
    const a = own && !d.act.ask && d.act.verb !== 'retry' ? { ask: `${d.act.label.replace(/ on$/, '')} ${d.name}${/ on$/.test(d.act.label) ? ' on' : ''}?`, lines: 'It then takes jobs again.', yes: d.act.label, no: 'Not now' } : d.act;
    if (!a.ask) return run(d);
    if (dlg && dlg.open) return;
    if (!dlg) { dlg = document.createElement('dialog'); dlg.className = 'dialog'; dlg.setAttribute('aria-labelledby', 'x47-ask-t'); document.body.append(dlg); }
    dlg.innerHTML = `<h2 id="x47-ask-t">${esc(a.ask)}</h2><p class="muted">${esc(a.lines)}</p><form method="dialog" class="actions x47-ask-acts"><button class="btn outline" value="no" autofocus>${esc(a.no)}</button><button class="btn" value="yes">${esc(a.yes)}</button></form>`;
    dlg.onclose = () => { if (dlg.returnValue === 'yes') run(d); };
    dlg.returnValue = ''; dlg.showModal();
  }
  function run(d) {
    const a = d.act;
    if (a.verb === 'off') {
      const before = clone(ui.S);
      ui.S.jobs.forEach(j => { if (j.dev === d.id && j.tag === 'running') Object.assign(j, { tag: 'waiting', tone: 'neutral', word: 'Waiting', took: 'starts again on a free machine' }); });
      Object.assign(d, { tone: 'neutral', word: 'Off', on: false, lost: false, note: 'Turned off just now. Heavy jobs go to the other machine until it is on again.', act: { label: 'Turn on', did: `${d.name} is starting`, verb: 'on' } });
      paint(); toast(a.did, () => { ui.S = before; paint(); });
    } else if (a.verb === 'on') {
      Object.assign(d, clone(D.scenes[ui.scene].devices.find(x => x.id === d.id)), { note: 'Just turned on. It takes jobs again.' });
      paint(); toast(a.did);
    } else if (a.verb === 'test') {
      ui.S.jobs.unshift({ id: 'jt' + Date.now(), name: 'Print a test page', on: d.name, dev: d.id, at: 'Just now', took: 'a few seconds so far', tone: 'info', word: 'Running', tag: 'running' });
      paint(); toast(a.did);
    } else if (a.verb === 'retry') {
      ui.busy[d.id] = true; paint();
      setTimeout(() => { delete ui.busy[d.id]; ui.asOf = 'just now'; paint(); toast(a.did); }, 1200);
    }
  }
  root.addEventListener('click', e => {
    if (e.target.closest('[data-refresh]')) { ui.asOf = 'just now'; paint(); toast(ui.S.devices.length ? 'Checked every machine just now' : 'Still no machine has reported in'); return; }
    const b = e.target.closest('[data-act]'), d = b && ui.S.devices.find(x => x.id === b.dataset.act);
    if (d) press(d);
  });
  window.addEventListener('hashchange', route);
  route();
})();
