/* Draft ORCH-3254: demo data and simulation shared by a.html, b.html and c.html.
   The scene is the owner's real case (Personal, PER-29). Nothing is fetched; the deploy script is simulated.
   body[data-draft] picks the layout: a = conversation first, b = chat + results side, c = your turn card. */
(() => {
  'use strict';
  const draft = document.body.dataset.draft;
  const params = new URLSearchParams(location.search);
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  function h(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === 'className') e.className = v;
      else if (k === 'html') e.innerHTML = v;
      else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
      else e.setAttribute(k, v === true ? '' : v);
    }
    for (const k of kids.flat()) if (k != null && k !== false) e.append(k.nodeType ? k : document.createTextNode(String(k)));
    return e;
  }
  const ic = (name, size = 16) => { const s = h('span', {className: 'd-ic', 'aria-hidden': 'true'}); s.innerHTML = window.icon ? window.icon(name, size) : ''; return s; };
  const toast = m => (window.UI?.toast ? UI.toast(m) : null);
  async function copy(text, word) {
    try { await navigator.clipboard.writeText(text); } catch { /* a static preview may refuse the clipboard */ }
    toast((word || 'Copied') + ': ' + text);
  }
  const clock = () => { const d = new Date(2026, 11, 6, 9, 41 + ran); return d.toTimeString().slice(0, 5); };
  let ran = 0;

  // ---------- the scene ----------
  function sitePic(w, hgt, phone) {
    const s = phone
      ? `<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 ${w} ${hgt}'><rect width='100%' height='100%' fill='#f4efe6'/><rect width='100%' height='70' fill='#1f4e5f'/><text x='20' y='44' font-family='Arial' font-size='24' fill='#fff' font-weight='700'>travel</text><rect x='330' y='24' width='40' height='4' fill='#fff'/><rect x='330' y='34' width='40' height='4' fill='#fff'/><rect x='330' y='44' width='40' height='4' fill='#fff'/><rect y='70' width='100%' height='300' fill='#9fc6d3'/><polygon points='0,370 120,200 220,300 300,180 390,290 390,370' fill='#4f7f6a'/><circle cx='310' cy='130' r='34' fill='#f6d27a'/><text x='20' y='420' font-family='Arial' font-size='28' fill='#1f2a30' font-weight='700'>Summer 2027</text><text x='20' y='452' font-family='Arial' font-size='16' fill='#56636b'>Lisbon · Porto · Madeira</text>${[0, 1, 2].map(i => `<rect x='20' y='${490 + i * 110}' width='350' height='94' rx='10' fill='#fff'/><rect x='32' y='${502 + i * 110}' width='70' height='70' rx='8' fill='#cfe1e6'/><rect x='116' y='${514 + i * 110}' width='180' height='12' fill='#1f2a30'/><rect x='116' y='${538 + i * 110}' width='120' height='10' fill='#9aa5ab'/>`).join('')}</svg>`
      : `<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 ${w} ${hgt}'><rect width='100%' height='100%' fill='#f4efe6'/><rect width='100%' height='72' fill='#1f4e5f'/><text x='48' y='46' font-family='Arial' font-size='26' fill='#fff' font-weight='700'>travel.severin.io</text>${['Trips', 'Map', 'Notes', 'Photos'].map((t, i) => `<text x='${860 + i * 100}' y='44' font-family='Arial' font-size='18' fill='#d8e6ea'>${t}</text>`).join('')}<rect y='72' width='100%' height='380' fill='#9fc6d3'/><polygon points='0,452 260,210 470,380 700,180 980,400 1180,240 1280,330 1280,452' fill='#4f7f6a'/><circle cx='1040' cy='150' r='50' fill='#f6d27a'/><text x='48' y='540' font-family='Arial' font-size='40' fill='#1f2a30' font-weight='700'>Summer 2027 · Portugal</text><text x='48' y='580' font-family='Arial' font-size='20' fill='#56636b'>Lisbon · Porto · Madeira · 21 days</text>${[0, 1, 2].map(i => `<rect x='${48 + i * 400}' y='620' width='376' height='150' rx='12' fill='#fff'/><rect x='${64 + i * 400}' y='636' width='118' height='118' rx='10' fill='#cfe1e6'/><rect x='${200 + i * 400}' y='652' width='190' height='16' fill='#1f2a30'/><rect x='${200 + i * 400}' y='684' width='130' height='12' fill='#9aa5ab'/>`).join('')}</svg>`;
    return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(s);
  }
  const SKILL = `# travel-deploy (draft)

status: draft

## When to use
After a pull request into main of the travel site is merged.

## Steps
1. Run \`sh tools/deploy-travel.sh\` from the workspace folder.
2. Check https://travel.severin.io/ answers and serves the new app.js.
3. Say in the ticket which version is live.

## Do not
- Deploy a branch that is not main.
- Skip the health check.`;
  const TILE = 'Use after a pull request is merged on travel.\n\nRuns tools/deploy-travel.sh and checks the live page.';
  const S = {
    ws: 'Personal', key: 'PER-29', title: 'travel.severin.io updates itself from main',
    pr: {type: 'pr', name: '#32 Deploy rules', title: 'Deploy rules', status: 'merged', href: 'https://github.com/severinlindenmann/travel/pull/32', meta: 'severinlindenmann/travel · merged 5 Dec',
      checks: [{name: 'build', state: 'pass'}, {name: 'tests', state: 'pass'}, {name: 'links', state: 'pass'}]},
    publish: {type: 'link', name: 'Preview of the site', href: 'https://publish.severin.io/p/8f3k2d', meta: 'publish.severin.io/p/8f3k…', short: 'Preview link'},
    live: {type: 'link', name: 'travel.severin.io', href: 'https://travel.severin.io/', meta: 'Live page · health ok · app.js?v=4084694a', short: 'Live page'},
    pics: [
      {type: 'picture', name: 'travel-live-1280.png', src: sitePic(1280, 800, false), meta: 'Live page at 1280 wide'},
      {type: 'picture', name: 'travel-live-390.png', src: sitePic(390, 844, true), meta: 'Live page on a phone'}
    ],
    file: {type: 'md', name: 'travel-deploy-skill-draft-2026-12-05.md', text: SKILL, meta: 'Skill draft · in the ticket'},
    activity: [
      {ic: 'terminal', t: 'Ran', c: 'gh pr merge 32 --squash', out: '✓ Squashed and merged pull request #32 (Deploy rules)'},
      {ic: 'pencil', t: 'Edited', c: 'tools/deploy-travel.sh', out: '+ added --dry-run\n+ health check after upload (3 tries)'},
      {ic: 'pencil', t: 'Wrote', c: 'travel-deploy-skill-draft-2026-12-05.md', out: 'new file, 18 lines (a skill draft for the next helper)'},
      {ic: 'terminal', t: 'Ran', c: 'orch publish site/ --ticket PER-29', out: 'shared: https://publish.severin.io/p/8f3k… (private link)'},
      {ic: 'terminal', t: 'Ran', c: 'curl -s https://travel.severin.io/health', out: '{"ok":true,"app":"app.js?v=4084694a"}'},
      {ic: 'image', t: 'Took a picture', c: 'travel-live-1280.png', out: 'the live page at 1280 wide'},
      {ic: 'image', t: 'Took a picture', c: 'travel-live-390.png', out: 'the live page at 390 wide (phone)'}
    ],
    events: [
      {t: 'Pull request #32 linked to the ticket', at: '09:24'},
      {t: 'File added to the ticket: travel-deploy-skill-draft-2026-12-05.md', at: '09:24'},
      {t: '2 pictures added to the ticket', at: '09:25'},
      {t: 'Ticket summary updated', at: '09:25'}
    ]
  };
  const REQ = [
    {id: 'deploy', short: 'Run deploy', title: 'First deploy', cmd: 'sh tools/deploy-travel.sh', file: 'tools/deploy-travel.sh',
      why: 'Puts the current main live on travel.severin.io. The helper looks at the live page afterwards.', dry: true},
    {id: 'nightly', short: 'Set up nightly check', title: 'Nightly check at 03:00',
      cmd: "orch automation script add deploy-travel -- sh tools/deploy-travel.sh\norch automation repeat PER-29 'daily 03:00' --script deploy-travel",
      file: 'tools/deploy-travel.sh', why: 'Every night at 03:00 it deploys merges nobody deployed, such as one clicked on GitHub.'},
    {id: 'skill', short: 'Turn on the skill', title: 'Turn on the deploy skill', helper: true,
      cmd: 'cp .orch/tickets/t_37kqkn/artifacts/travel-deploy-skill-draft-2026-12-05.md .agents/skills/travel-deploy/SKILL.md',
      why: 'Copies the skill draft into the skills folder, so the helper who merges a pull request deploys right away.'}
  ];
  const OUT = {
    deploy: ok => ['$ sh tools/deploy-travel.sh', 'building the travel site from main (a1c9e2f)…', 'built in 1.8 s', 'uploading 23 files…', '  8 of 23', '  16 of 23', '  23 of 23 uploaded', 'checking https://travel.severin.io/ …',
      ...(ok ? [{c: 'd-good', t: 'live: https://travel.severin.io/ serves app.js?v=4084694a, health ok'}] : [{c: 'd-bad', t: 'health check failed: 502'}, 'the old version stays live'])],
    dry: () => ['$ sh tools/deploy-travel.sh --dry-run', 'building the travel site from main (a1c9e2f)…', 'built in 1.8 s', 'would upload 23 files (nothing published)', {c: 'd-good', t: 'dry run ok'}],
    nightly: () => ["$ orch automation script add deploy-travel -- sh tools/deploy-travel.sh", 'script deploy-travel added for PER-29', "$ orch automation repeat PER-29 'daily 03:00' --script deploy-travel", {c: 'd-good', t: 'repeat set: every day at 03:00, first run tomorrow 03:00'}]
  };
  const st = Object.fromEntries(REQ.map(r => [r.id, {state: 'waiting', allowed: false}]));
  const allowedList = [{name: 'check-links', cmd: 'sh tools/check-links.sh', last: '2 Dec, 18:10'}];
  let fail = params.get('fail') === '1';
  const listeners = [];
  const changed = (r, how) => listeners.forEach(f => f(r, how));

  // ---------- pieces every draft uses ----------
  function msg(w, who, at, ...body) {
    return h('div', {className: 'live-chat-msg', 'data-w': w}, h('span', {className: 'meta'}, who + ' · ' + at), h('div', {className: 'd-text'}, ...body));
  }
  function ev(text, at, extra) {
    return h('p', {className: 'live-ev meta' + (extra?.cls ? ' ' + extra.cls : '')}, h('span', {className: 'd-ev-ic', 'aria-hidden': 'true'}, extra?.mark || '✓'), h('span', {}, text + (at ? ' · ' + at : '')), extra?.after || null);
  }
  function activity(open) {
    const d = h('details', {className: 'd-act', open: !!open},
      h('summary', {}, h('strong', {}, 'Did 7 things'), h('span', {className: 'meta'}, 'ran 3 commands · edited 2 files · took 2 pictures · all ok')),
      h('ul', {}, S.activity.map(a => h('li', {}, h('details', {}, h('summary', {}, h('span', {className: 'd-ok', 'aria-label': 'ok'}, '✓'), ic(a.ic, 14), h('span', {}, a.t + ' '), h('code', {}, a.c)), h('pre', {}, a.out))))));
    return d;
  }
  function linkRow(item) {
    const a = window.UI?.result ? UI.result(item, {size: 'sm'}) : h('a', {className: 'result-link', href: item.href, target: '_blank', rel: 'noopener'}, item.name);
    return h('div', {className: 'd-linkrow'}, a, h('button', {type: 'button', className: 'btn ghost sm', onclick: () => copy(item.href, 'Link copied'), 'aria-label': 'Copy ' + item.name}, ic('copy', 14), 'Copy'));
  }
  function card(item, list, i) {
    if (!window.UI?.result) return h('button', {type: 'button', className: 'file-chip', onclick: () => openBig(list || [item], i || 0)}, item.name);
    return UI.result(item, {size: 'sm', list, index: i, onOpen: () => openBig(list || [item], i || 0)});
  }
  function openBig(list, i) {
    if (window.UI?.resultOverlay) { try { UI.resultOverlay(list, i); return; } catch { /* fall through to the simple overlay */ } }
    const it = list[i], d = h('dialog', {className: 'dialog dialog-read'}, h('h2', {}, it.name), it.src ? h('img', {src: it.src, alt: it.name, style: 'max-width:100%'}) : h('pre', {}, it.text || ''), h('div', {className: 'actions'}, h('button', {type: 'button', className: 'btn', onclick: () => d.close()}, 'Close')));
    document.body.append(d); d.showModal(); d.addEventListener('close', () => d.remove());
  }
  function results(o = {}) {
    const all = [S.pics[0], S.pics[1], S.file];
    return h('div', {className: 'd-results' + (o.compact ? ' compact' : ''), role: 'group', 'aria-label': 'Results'},
      h('div', {className: 'result-grid'}, card(S.pr), card(S.pics[0], all, 0), card(S.pics[1], all, 1), card({...S.file, text: TILE}, all, 2)),
      h('div', {className: 'd-links'}, linkRow(S.publish), linkRow(S.live)));
  }

  // a request card: Run once (default) / Always allow here / Not now; the job runs in place
  function request(r, o = {}) {
    const box = h('section', {className: 'd-req', id: (o.idp || 'req-') + r.id, 'data-req': r.id, 'data-state': st[r.id].state, 'aria-label': r.title});
    const draw = () => {
      const s = st[r.id];
      box.dataset.state = s.state;
      box.replaceChildren();
      const head = h('div', {className: 'd-req-h'}, o.n ? h('span', {className: 'd-req-n', 'aria-hidden': 'true'}, s.state === 'done' ? '✓' : String(o.n)) : null, h('h4', {}, r.title),
        s.allowed ? h('span', {className: 'chip active d-allowed'}, ic('check', 12), 'Always allowed here') : null,
        s.allowed ? h('button', {type: 'button', className: 'btn ghost xs', onclick: () => showManage()}, 'Manage') : null,
        h('span', {className: 'grow'}),
        r.dry && s.state === 'waiting' ? h('button', {type: 'button', className: 'btn ghost sm', onclick: () => run(r, {dry: true})}, 'Try without publishing') : null,
        s.state === 'done' ? h('span', {className: 'pill done'}, 'Done') : s.state === 'skipped' ? h('span', {className: 'meta'}, 'Not now') : s.state === 'failed' ? h('span', {className: 'pill failed'}, 'Did not work') : null);
      box.append(head);
      if (s.state === 'skipped') { box.append(h('div', {className: 'd-acts'}, h('span', {className: 'meta'}, 'Left for later. It stays in the ticket.'), h('button', {type: 'button', className: 'btn ghost sm', onclick: () => set(r, 'waiting')}, 'Show again'))); return; }
      const body = h('div', {className: 'd-req-body', style: 'display:grid;gap:var(--s2)'});
      const why = h('p', {}, r.why);
      if (!(o.fold && s.state !== 'running')) body.append(why);
      const cmdBox = h('div', {className: 'live-cmd'}, h('code', {}, r.cmd), h('button', {type: 'button', className: 'btn ghost sm', 'aria-label': 'Copy the command', onclick: () => copy(r.cmd, 'Command copied')}, ic('copy', 14), h('span', {className: 'd-hide-narrow'}, 'Copy')));
      body.append(o.fold && s.state !== 'running' ? h('details', {className: 'd-cmd'}, h('summary', {}, 'Show command'), why, cmdBox) : cmdBox);
      const acts = h('div', {className: 'd-acts'});
      if (s.state === 'waiting' || s.state === 'tried') {
        if (r.helper) acts.append(h('button', {type: 'button', className: 'btn primary', 'data-act': 'helper', onclick: () => helperDoes(r)}, 'Do it for me'), h('button', {type: 'button', className: 'btn ghost', onclick: () => set(r, 'skipped')}, 'Not now'));
        else {
          acts.append(h('button', {type: 'button', className: 'btn primary', 'data-act': 'run', onclick: () => run(r)}, ic('play', 14), s.allowed ? 'Run' : 'Run once'));
          if (!s.allowed) acts.append(h('button', {type: 'button', className: 'btn outline', 'data-act': 'allow', title: 'Helpers may then run it any time here', onclick: () => allowSheet(r)}, 'Always allow here'));
          if (o.helperToo) acts.append(h('button', {type: 'button', className: 'btn outline', onclick: () => run(r, {byHelper: true})}, 'Do it for me'));
          acts.append(h('button', {type: 'button', className: 'btn ghost', onclick: () => set(r, 'skipped')}, 'Not now'));
        }
      } else if (s.state === 'failed' || s.state === 'stopped') {
        acts.append(h('button', {type: 'button', className: 'btn primary', onclick: () => run(r)}, 'Run again'), h('button', {type: 'button', className: 'btn outline', onclick: () => askHelper(r)}, 'Ask the helper to look'));
      }
      if (acts.childElementCount) body.append(acts);
      if (!r.helper && !s.allowed && (s.state === 'waiting' || s.state === 'tried') && !o.fold) body.append(h('p', {className: 'meta d-hint'}, 'Always allow here: helpers may then run it any time here.'));
      if (s.job) body.append(s.job);
      box.append(body);
    };
    box.redraw = draw;
    draw();
    return box;
  }
  function set(r, state) { st[r.id].state = state; redrawReq(r); changed(r, state); }
  function redrawReq(r) { $$(`[data-req="${r.id}"]`).forEach(b => b.redraw?.()); }

  function jobBox(r, lines, o) {
    const pre = h('pre', {className: 'live-lines', role: 'log', 'aria-live': 'polite', 'aria-label': 'Output of ' + r.title});
    const pill = h('span', {className: 'pill working'}, h('span', {className: 'spinner', 'aria-hidden': 'true', style: 'width:12px;height:12px'}), 'Running');
    const time = h('span', {className: 'meta'}, '0 s');
    const stop = h('button', {type: 'button', className: 'btn outline sm', 'data-act': 'stop'}, ic('stop', 14), 'Stop');
    const term = h('button', {type: 'button', className: 'btn ghost sm', onclick: () => showView('term')}, 'Open full terminal');
    const cp = h('button', {type: 'button', className: 'btn ghost sm', 'aria-label': 'Copy the output', onclick: () => copy(pre.textContent, 'Output copied')}, ic('copy', 14));
    const el = h('div', {className: 'd-job', 'data-state': 'running'}, h('div', {className: 'd-job-h'}, pill, h('span', {className: 'meta d-hide-narrow'}, o.dry ? 'trying, nothing is published' : o.byHelper ? 'the helper runs it' : 'on this computer'), time, h('span', {className: 'grow'}), stop, cp), pre, h('div', {className: 'd-job-f'}, term));
    return {el, pre, pill, time, stop, term};
  }
  function run(r, o = {}) {
    const s = st[r.id], ok = !(fail && r.id === 'deploy' && !o.dry);
    const lines = o.dry ? OUT.dry() : r.id === 'deploy' ? OUT.deploy(ok) : OUT.nightly();
    const j = jobBox(r, lines, o);
    s.job = j.el; s.state = 'running'; redrawReq(r); changed(r, 'running');
    let i = 0, t0 = Date.now();
    termLines.push('', ...lines.map(l => typeof l === 'string' ? l : l.t));
    const step = () => {
      if (i < lines.length) {
        const l = lines[i++];
        j.pre.append(typeof l === 'string' ? l + '\n' : h('span', {className: l.c}, l.t + '\n'));
        j.pre.scrollTop = j.pre.scrollHeight;
        j.time.textContent = Math.round((Date.now() - t0) / 1000) + ' s';
        s.timer = setTimeout(step, Math.max(250, 4000 / lines.length));
        return;
      }
      end(ok ? 0 : 1);
    };
    const end = code => {
      clearTimeout(s.timer);
      j.stop.remove();
      const good = code === 0;
      j.pre.append(h('span', {className: good ? 'd-good' : 'd-bad'}, (code === 130 ? 'stopped by you' : 'exit ' + code) + '\n'));
      j.pre.scrollTop = j.pre.scrollHeight;
      j.pill.className = 'pill ' + (good ? 'done' : 'failed');
      j.pill.textContent = code === 130 ? 'Stopped' : good ? 'Worked · ' + Math.max(1, Math.round((Date.now() - t0) / 1000)) + ' s' : 'Did not work';
      j.el.dataset.state = code === 130 ? 'stopped' : good ? 'done' : 'failed';
      ran++; s.at = clock();
      if (o.dry) { s.state = 'tried'; redrawReq(r); changed(r, 'tried'); requestAnimationFrame(() => { j.pre.scrollTop = j.pre.scrollHeight; }); return; }
      s.state = code === 130 ? 'stopped' : good ? 'done' : 'failed';
      redrawReq(r);
      changed(r, s.state);
      layout.after?.(r, s.state, o);
      requestAnimationFrame(() => { j.pre.scrollTop = j.pre.scrollHeight; });
    };
    j.stop.onclick = () => end(130);
    s.timer = setTimeout(step, 150);
  }
  function helperDoes(r) {
    const s = st[r.id];
    s.job = h('p', {className: 'meta', role: 'status'}, h('span', {className: 'spinner', 'aria-hidden': 'true', style: 'width:12px;height:12px;vertical-align:-2px'}), ' The helper copies the file…');
    s.state = 'running'; redrawReq(r); changed(r, 'running');
    setTimeout(() => { ran++; s.at = clock(); s.job = h('p', {className: 'meta'}, '✓ Copied to .agents/skills/travel-deploy/SKILL.md, status set to active.'); s.state = 'done'; redrawReq(r); changed(r, 'done'); layout.after?.(r, 'done', {byHelper: true}); }, 1600);
  }
  function askHelper(r) {
    layout.say?.(msg('h', 'Helper', clock(), h('p', {}, 'I am reading the server log of the last deploy. I will say here what I find.')));
    toast('The helper looks at it');
  }

  // Always allow here: shows exactly what gets allowed
  function allowSheet(r) {
    const d = h('dialog', {className: 'dialog d-sheet', 'aria-labelledby': 'allow-t'},
      h('h2', {id: 'allow-t'}, 'Always allow this here?'),
      h('p', {className: 'meta'}, 'Helpers in this workspace may then run it without asking you. You can take it back at any time.'),
      h('code', {}, r.cmd),
      h('dl', {}, h('dt', {}, 'Where'), h('dd', {}, S.ws + ' (this workspace folder only)'),
        h('dt', {}, 'Script file'), h('dd', {}, r.file + ' is checked each time it runs'),
        h('dt', {}, 'If it changes'), h('dd', {}, 'Ask again if the script changes'),
        h('dt', {}, 'Exactly'), h('dd', {}, 'Only this command, with nothing added')),
      r.id === 'nightly' ? h('p', {className: 'meta'}, 'The 03:00 run keeps its own allow, which this does not give.') : null,
      h('div', {className: 'actions'}, h('button', {type: 'button', className: 'btn ghost', 'data-close': ''}, 'Cancel'), h('button', {type: 'button', className: 'btn primary', 'data-allow': ''}, 'Allow')));
    document.body.append(d);
    d.querySelector('[data-close]').onclick = () => d.close();
    d.querySelector('[data-allow]').onclick = () => {
      st[r.id].allowed = true;
      allowedList.unshift({name: r.id === 'deploy' ? 'deploy-travel' : 'nightly check', cmd: r.cmd, last: 'not used yet'});
      d.close(); redrawReq(r); changed(r, 'allowed'); toast('Always allowed here: ' + r.title);
    };
    d.addEventListener('close', () => d.remove());
    d.showModal();
  }

  // ---------- the pane: header, views (chat, terminal, Always allowed list) ----------
  let termLines = ['❯ what steps', '', '  Ran 1 shell command', '', '● The steps are in the ticket history. Steps 1, 2 and 3 are run from', '  the workspace folder. Step 4 is already done.', '', '  1. First deploy. Run sh tools/deploy-travel.sh …'];
  const views = {};
  function showView(v) {
    for (const [k, el] of Object.entries(views)) el.hidden = k !== v;
    $$('.live-view [data-v]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.v === v)));
    if (v === 'term') views.term.querySelector('pre').textContent = termLines.join('\n') + '\n❯ ';
  }
  function showManage() { drawManage(); showView('manage'); }
  function drawManage() {
    const el = views.manage;
    el.replaceChildren(h('div', {className: 'd-scroll'}, h('div', {className: 'd-manage'},
      h('div', {}, h('button', {type: 'button', className: 'btn ghost sm', onclick: () => showView('chat')}, ic('chevron-left', 14), 'Back to the chat')),
      h('h2', {}, 'Always allowed here'),
      h('p', {className: 'meta'}, 'Helpers in ' + S.ws + ' run these without asking you. Each one is checked before it runs; a changed script asks again.'),
      allowedList.length ? h('div', {className: 'table-wrap'}, h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Name'), h('th', {}, 'Command'), h('th', {}, 'Last used'), h('th', {}, h('span', {className: 'sr-only'}, 'Remove')))),
        h('tbody', {}, allowedList.map((a, i) => h('tr', {}, h('td', {}, h('strong', {}, a.name)), h('td', {}, h('code', {}, a.cmd)), h('td', {className: 'meta'}, a.last),
          h('td', {}, h('button', {type: 'button', className: 'btn outline sm', onclick: () => {
            allowedList.splice(i, 1);
            const r = REQ.find(x => x.cmd === a.cmd); if (r) { st[r.id].allowed = false; redrawReq(r); changed(r, 'removed'); }
            drawManage(); toast('Removed: ' + a.name);
          }}, 'Remove'))))))) : h('p', {className: 'empty'}, 'Nothing is always allowed here. Helpers ask each time.'))));
  }
  function header() {
    const b = (v, w) => h('button', {type: 'button', className: 'btn sm', 'data-v': v, 'aria-pressed': String(v === 'chat'), onclick: () => showView(v)}, w);
    return h('header', {className: 'live-ph', 'data-compact': ''},
      h('button', {type: 'button', className: 'live-stat', title: 'About this helper'}, h('span', {className: 'pill'}, ic('pause', 12), 'On hold')),
      h('span', {className: 'key d-hide-narrow'}, S.key),
      h('span', {className: 'live-pt', title: S.title}, S.title),
      h('span', {className: 'segmented live-view', role: 'group', 'aria-label': 'View'}, b('chat', 'Chat'), b('term', 'Terminal')),
      h('span', {className: 'live-ctl'},
        h('button', {type: 'button', className: 'btn ghost icon sm d-hide-narrow', 'aria-label': 'Always allowed here', title: 'Always allowed here', onclick: showManage}, ic('shield', 16)),
        h('button', {type: 'button', className: 'btn ghost icon sm d-hide-narrow', 'aria-label': 'Leave full screen'}, ic('full-exit', 16)),
        h('button', {type: 'button', className: 'btn ghost icon sm', 'aria-label': 'Close'}, ic('x', 16))));
  }
  function composer() {
    const ta = h('textarea', {className: 'input', rows: '1', placeholder: 'Message the helper', 'aria-label': 'Message the helper'});
    const f = h('form', {className: 'd-compose'}, ta, h('button', {type: 'submit', className: 'btn primary', 'aria-label': 'Send'}, ic('send', 16), h('span', {className: 'd-hide-narrow'}, 'Send')));
    f.onsubmit = e => {
      e.preventDefault(); const t = ta.value.trim(); if (!t) return;
      layout.say?.(msg('y', 'You', clock(), h('p', {}, t))); ta.value = '';
      setTimeout(() => layout.say?.(msg('h', 'Helper', clock(), h('p', {}, 'Got it. (In this preview the helper only answers this.)'))), 600);
    };
    return f;
  }
  function frame(body) {
    views.chat = body;
    views.term = h('div', {className: 'd-body', hidden: true}, h('pre', {className: 'live-lines d-term', 'aria-label': 'Terminal'}));
    views.manage = h('div', {className: 'd-body', hidden: true});
    const pane = h('section', {className: 'live-pane', 'aria-label': S.key + ' ' + S.title}, header(), views.chat, views.term, views.manage);
    return h('div', {className: 'd-frame'}, h('div', {className: 'live-panel', 'data-n': '1'}, pane));
  }
  function topBar(name, line) {
    const tog = h('label', {className: 'chip outline', style: 'cursor:pointer;gap:var(--s1);display:inline-flex;align-items:center;min-height:32px'}, h('input', {type: 'checkbox', id: 'fail-toggle', checked: fail}), 'Deploy fails');
    tog.querySelector('input').onchange = e => { fail = e.target.checked; };
    const links = ['a', 'b', 'c'].map(x => x === draft ? h('strong', {}, x.toUpperCase()) : h('a', {href: x + '.html'}, x.toUpperCase()));
    return h('div', {className: 'banner slim info d-top', 'data-draft-bar': ''}, h('div', {className: 'grow'}, h('strong', {}, 'Draft ' + draft.toUpperCase() + ': ' + name), ' ', h('span', {className: 'meta d-hide-narrow'}, 'ORCH-3254 · ' + line)),
      h('span', {className: 'd-toggles'}, tog, h('a', {className: 'btn ghost sm', href: location.pathname.split('/').pop()}, 'Start over'), h('span', {className: 'meta'}, links[0], ' · ', links[1], ' · ', links[2], ' · ', h('a', {href: 'index.html'}, 'All three'))));
  }
  function jump(id) {
    const el = document.getElementById(id); if (!el) return;
    el.scrollIntoView({block: 'center', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
    el.classList.add('flash'); setTimeout(() => el.classList.remove('flash'), 1400);
    el.querySelector('[data-act]')?.focus({preventScroll: true});
  }
  const open = () => REQ.filter(r => ['waiting', 'tried', 'failed', 'stopped'].includes(st[r.id].state));
  const ranLine = (r, state, o) => ev((o.byHelper ? 'Ran by the helper after your yes: ' : 'Ran by you: ') + r.cmd.split('\n')[0] + (r.id === 'nightly' ? ' (+1)' : '') + ' → ' + (state === 'done' ? 'worked' : state === 'stopped' ? 'stopped' : 'did not work'), st[r.id].at, {cls: 'd-ran' + (state === 'done' ? '' : ' bad'), mark: state === 'done' ? '▸' : '!'});
  function reply(r, state) {
    if (r.id === 'deploy' && state === 'done') return msg('h', 'Helper', st[r.id].at, h('p', {}, 'The first deploy worked. travel.severin.io serves app.js?v=4084694a and the health check is ok. I looked at the live page; it shows the new version.'), h('p', {}, 'Left for you: the nightly check and the skill.'));
    if (r.id === 'deploy' && state === 'failed') return msg('h', 'Helper', st[r.id].at, h('p', {}, 'The upload went through, but the site answered 502 afterwards. The old version is still live, nothing is broken for visitors.'), h('p', {}, 'Do you want me to read the server log and find out why?'));
    if (r.id === 'deploy') return msg('h', 'Helper', st[r.id].at, h('p', {}, 'You stopped the deploy before the upload ended. The old version is still live.'));
    if (r.id === 'nightly' && state === 'done') return msg('h', 'Helper', st[r.id].at, h('p', {}, 'The nightly check is set: every day at 03:00. The first run is tomorrow; its result lands here.'));
    if (r.id === 'skill') return msg('h', 'Helper', st[r.id].at, h('p', {}, 'The deploy skill is on. The next helper who merges a pull request on the travel site deploys right away.'));
    return null;
  }

  // the sticky line above the message box: A shows every step as a chip, C shows only the next one
  function waitsLine(next) {
    const waits = h('div', {className: 'd-waits', role: 'status'});
    const draw = () => {
      const left = open();
      const chip = (r, label) => h('button', {type: 'button', className: 'chip-btn', title: 'Jump to this step', 'aria-label': 'Go to: ' + r.short, onclick: () => jump('req-' + r.id)}, label);
      waits.replaceChildren(...(left.length ? [h('span', {className: 'd-dia', 'aria-hidden': 'true'}, '◆'), h('strong', {}, left.length + (left.length === 1 ? ' thing' : ' things') + ' for you'),
        ...(next ? [chip(left[0], 'Next: ' + left[0].short + ' ↓')] : left.map(r => chip(r, 'Go to: ' + r.short + ' ↓')))]
        : [h('span', {className: 'meta'}, '✓ Nothing waits on you')]));
    };
    listeners.push(draw); draw();
    return waits;
  }
  // a compact strip of the result links, shown by the helper itself
  function strip(extra) {
    const all = [S.pics[0], S.pics[1], S.file];
    const a = (item, label, icon) => h('a', {className: 'chip-btn', href: item.href, target: '_blank', rel: 'noopener'}, ic(icon, 14), label);
    const pic = (i, label) => h('button', {type: 'button', className: 'chip-btn', onclick: () => openBig(all, i)}, ic('image', 14), label);
    return h('div', {className: 'd-strip', role: 'group', 'aria-label': 'Results'}, a(S.pr, '#32 merged', 'link'), a(S.publish, 'Preview', 'link'), a(S.live, 'Live page', 'link'), pic(0, 'Picture 1280'), pic(1, 'Picture 390'), ...(extra || []));
  }

  // ---------- the three layouts ----------
  const layout = {};
  const tail = [];  // nodes the layout appends to the chat after the scene
  function scene(o) {
    // the conversation up to now, as every draft tells it
    return [
      ev('Helper started on ' + S.key, '09:02', {mark: '•'}),
      msg('y', 'You', '09:12', h('p', {}, 'go on with the deploy rules and check the live page')),
      ...(o.activity ? [activity(false)] : []),
      msg('h', 'Helper', '09:25', ...o.answer1),
      ...(o.results ? [results()] : []),
      ...(o.events ? S.events.map(e => ev(e.t, e.at)) : [])
    ];
  }

  if (draft === 'a') {
    const log = h('div', {className: 'd-col', role: 'log', 'aria-label': 'Chat with the helper'});
    const scroll = h('div', {className: 'd-scroll'}, log);
    log.append(...scene({activity: true, results: true, events: true, answer1: [h('p', {}, 'Pull request #32 is merged, the preview is shared and the live page answers. Three things are left that only you can start.')]}),
      msg('y', 'You', '09:27', h('p', {}, 'what steps')),
      msg('h', 'Helper', '09:28', h('p', {}, 'Here they are. Merging #32 is already done.')),
      ...REQ.map(r => request(r)));
    const waits = waitsLine(false);
    layout.say = node => { log.append(node); node.scrollIntoView({block: 'nearest'}); };
    // the answer follows the step where Run was pressed, so the result sits next to its card
    layout.after = (r, state, o) => {
      const cardEl = document.getElementById('req-' + r.id); let at = cardEl;
      while (at.nextElementSibling && at.nextElementSibling.dataset.after === r.id) at = at.nextElementSibling;
      const line = ranLine(r, state, o), m = reply(r, state); line.dataset.after = r.id; if (m) m.dataset.after = r.id;
      at.after(line); if (m) line.after(m);
      setTimeout(() => (m || line).scrollIntoView({block: 'nearest', behavior: 'smooth'}), 50);
    };
    document.body.append(topBar('Conversation first', 'Everything in the chat, where it happened.'),
      frame(h('div', {className: 'd-body'}, scroll, h('div', {className: 'd-foot'}, waits, composer()))));
    setTimeout(() => { const a = $('.d-act', log); scroll.scrollTop = a ? scroll.scrollTop + a.getBoundingClientRect().top - scroll.getBoundingClientRect().top - 8 : scroll.scrollHeight; }, 0);
  }

  if (draft === 'b') {
    const log = h('div', {className: 'd-col', role: 'log', 'aria-label': 'Chat with the helper'});
    const chatScroll = h('div', {className: 'd-scroll'}, log);
    const toSide = () => { split.dataset.tab = 'side'; tabs.querySelectorAll('.btn').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.t === 'side'))); };
    log.append(...scene({events: true, answer1: [h('p', {}, 'Pull request #32 is merged, the preview is shared and the live page answers.'), strip()]}),
      msg('y', 'You', '09:27', h('p', {}, 'what steps')),
      msg('h', 'Helper', '09:28', h('p', {}, 'Three steps wait for you under For you. Merging #32 is already done.'), h('p', {}, h('button', {type: 'button', className: 'btn outline sm d-show-side', onclick: () => { toSide(); jump('req-deploy'); }}, 'Show the 3 steps'))));
    const count = h('span', {className: 'd-count', 'aria-label': '3 for you'}, '3');
    const fy = h('section', {'aria-labelledby': 'fy-h'}, h('h3', {id: 'fy-h'}, 'For you', count), ...REQ.map(r => request(r, {fold: r.id !== 'deploy'})));
    const side = h('aside', {className: 'd-side', 'aria-label': 'For you, results and what ran'}, fy,
      h('section', {'aria-labelledby': 'rs-h'}, h('h3', {id: 'rs-h'}, 'Results'), results({compact: true})),
      h('section', {'aria-labelledby': 'wr-h'}, h('h3', {id: 'wr-h'}, 'What ran'), activity(false)));
    const tb = (t, w) => h('button', {type: 'button', className: 'btn sm', 'data-t': t, 'aria-pressed': String(t === 'chat'), onclick: e => { split.dataset.tab = t; tabs.querySelectorAll('.btn').forEach(b => b.setAttribute('aria-pressed', String(b === e.currentTarget))); }}, ...w);
    const sideCount = h('span', {className: 'd-count'}, '3');
    const tabs = h('div', {className: 'd-tabs'}, h('span', {className: 'segmented', role: 'group', 'aria-label': 'Show'}, tb('chat', ['Chat']), tb('side', ['For you · Results ', sideCount])));
    const split = h('div', {className: 'd-split', 'data-tab': 'chat'}, h('div', {className: 'd-chatcol'}, chatScroll, h('div', {className: 'd-foot'}, composer())), side);
    const drawCount = () => { const n = open().length; count.textContent = sideCount.textContent = String(n); count.hidden = sideCount.hidden = !n; };
    listeners.push(drawCount); drawCount();
    layout.say = node => { log.append(node); node.scrollIntoView({block: 'nearest'}); };
    layout.after = (r, state, o) => { log.append(ranLine(r, state, o)); const m = reply(r, state); if (m) log.append(m); chatScroll.scrollTop = chatScroll.scrollHeight; };
    if (params.get('tab') === 'side') toSide();
    document.body.append(topBar('Chat + results side', 'Chat with a results column.'),
      frame(h('div', {className: 'd-body'}, tabs, split)));
    setTimeout(() => { chatScroll.scrollTop = chatScroll.scrollHeight; }, 0);
  }

  if (draft === 'c') {
    const log = h('div', {className: 'd-col', role: 'log', 'aria-label': 'Chat with the helper'});
    const scroll = h('div', {className: 'd-scroll'}, log);
    const longText = h('div', {className: 'd-text'}, h('p', {}, 'I merged #32 (Deploy rules) after its three checks were green. tools/deploy-travel.sh now has --dry-run and checks the site three times after the upload.'),
      h('p', {}, 'I shared a preview of the site and looked at the live page at 1280 and 390 wide. The skill draft tells the next helper to deploy after every merge into main.'),
      h('p', {}, 'The first real deploy is yours to start, because it changes the live site. The nightly check needs your allow because it runs when nobody watches.'));
    const turn = h('article', {className: 'd-turn', 'aria-labelledby': 'turn-h'},
      h('header', {}, h('h3', {id: 'turn-h'}, 'Your turn'), h('span', {className: 'meta'}, 'Helper · 09:25 · ' + S.key)),
      h('p', {style: 'margin:0'}, 'Pull request #32 is merged and the live page answers. Three steps are left for you.'),
      h('section', {'aria-label': 'For you'}, h('h4', {}, 'For you'), h('ol', {className: 'd-steps'}, ...REQ.map((r, i) => h('li', {}, request(r, {n: i + 1, helperToo: true, fold: r.id !== 'deploy'}))))),
      h('section', {'aria-label': 'Done'}, h('h4', {}, ic('check', 14), 'Done'), strip([h('button', {type: 'button', className: 'chip-btn', onclick: () => openBig([S.pics[0], S.pics[1], S.file], 2)}, ic('note', 14), 'Skill draft')])),
      activity(false),
      h('details', {className: 'd-details'}, h('summary', {}, 'Details: what the helper wrote'), longText));
    log.append(ev('Helper started on ' + S.key, '09:02', {mark: '•'}),
      msg('y', 'You', '09:12', h('p', {}, 'go on with the deploy rules and check the live page')),
      ev('Ticket: pull request #32 linked · 1 file and 2 pictures added · summary updated', '09:25'),
      turn);
    layout.say = node => { log.append(node); node.scrollIntoView({block: 'nearest'}); };
    layout.after = (r, state, o) => {
      log.append(ranLine(r, state, o));
      const left = open();
      const good = state === 'done';
      const small = h('article', {className: 'd-turn small', 'aria-label': 'Your turn'},
        h('header', {}, h('h3', {}, good ? 'Done' : 'Your turn'), h('span', {className: 'meta'}, 'Helper · ' + st[r.id].at)),
        h('p', {style: 'margin:0'}, (reply(r, state)?.querySelector('.d-text p')?.textContent) || ''),
        r.id === 'deploy' && good ? linkRow(S.live) : null,
        r.id === 'deploy' && state === 'failed' ? h('div', {className: 'd-acts'}, h('button', {type: 'button', className: 'btn primary', onclick: () => askHelper(r)}, 'Yes, read the log'), h('button', {type: 'button', className: 'btn outline', onclick: () => run(r)}, 'Run again')) : null,
        left.length ? h('div', {className: 'd-acts'}, h('span', {className: 'meta'}, 'For you: ' + left.length + ' left'), ...left.map(x => h('button', {type: 'button', className: 'chip-btn', onclick: () => jump('req-' + x.id)}, x.short))) : h('p', {className: 'meta', style: 'margin:0'}, '✓ Nothing left for you.'));
      log.append(small);
      setTimeout(() => small.scrollIntoView({block: 'nearest', behavior: 'smooth'}), 50);
    };
    document.body.append(topBar('Your turn card', 'One card per helper answer.'),
      frame(h('div', {className: 'd-body'}, scroll, h('div', {className: 'd-foot'}, waitsLine(true), composer()))));
  }

  const top = $('[data-draft-bar]');
  const fit = () => document.body.style.setProperty('--d-top-h', top.offsetHeight + 'px');
  fit(); addEventListener('resize', fit);
  window.D3254 = {run: id => run(REQ.find(r => r.id === id)), st, showManage, showView};
})();
