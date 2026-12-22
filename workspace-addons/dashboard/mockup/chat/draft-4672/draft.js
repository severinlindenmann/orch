'use strict';
// ORCH-4672 draft: draws the answer with the app for drafts A, B, C and D (the mix after the picture critique), and the services list for the Skills draft.
// ?state=ask|again|ready|loading|larger|no|blocked|failed|busy  ?look=light  ?bar=0 (pictures). Nothing is saved.
(() => {
  const body = document.body, kind = body.dataset.draft, q = new URLSearchParams(location.search);
  const STATES = [['ask', 'First time'], ['again', 'New address'], ['loading', 'Loading'], ['ready', 'App shown'], ['larger', 'Open larger'], ['no', 'Not now'], ['blocked', 'Blocked'], ['failed', 'Failed'], ['busy', 'Stopped']];
  let state = q.get('state') || 'ask', light = q.get('look') === 'light', timer = 0;
  if (light) body.classList.add('light');
  const ic = (n, s = 16) => icon(n, s), NAME = 'Open deals', SRV = 'CRM';

  // ------------------------------------------------ a sample app, in the same locked frame the product uses
  const appPage = () => `<!doctype html><meta name="viewport" content="width=device-width"><style>
    :root{color-scheme:${light ? 'light' : 'dark'};--t:${light ? '#1b2430' : '#e8edf4'};--m:${light ? '#566273' : '#a9b4c2'};--l:${light ? '#d8dee6' : '#38424f'};--s:${light ? '#e9f0fb' : '#22324a'};--a:${light ? '#2563c9' : '#6ea3f5'}}
    *{box-sizing:border-box}body{margin:0;padding:16px;font:14px/20px system-ui;color:var(--t)}.k{display:flex;gap:24px;margin-bottom:12px}.k b{display:block;font-size:20px;line-height:26px}.k span{color:var(--m);font-size:12px}
    button{display:grid;grid-template-columns:88px 1fr 64px;gap:12px;align-items:center;width:100%;padding:6px 8px;border:0;border-radius:6px;background:none;color:inherit;font:inherit;text-align:left;cursor:pointer}button:hover,button[aria-pressed=true]{background:var(--s)}
    i{display:block;height:12px;border-radius:3px;background:var(--a)}em{font-style:normal;text-align:right}ul{margin:8px 0 0;padding:8px 8px 0;border-top:1px solid var(--l);list-style:none}li{display:flex;justify-content:space-between;padding:3px 0}li span{color:var(--m)}</style>
    <div class="k"><div><b>€ 184,000</b><span>14 open deals</span></div><div><b>€ 61,000</b><span>likely this month</span></div></div><div id="r"></div><ul id="d"></ul><script>
    const S=[['First talk',38,[['Alder Bakery','€ 12,000'],['Rivo Sports','€ 9,500']]],['Offer sent',85,[['Nordlicht Hotels','€ 42,000'],['Pine & Co','€ 18,000']]],['Agreed',61,[['Seeblick Clinic','€ 36,000'],['Hofer Print','€ 25,000']]]];
    const go=n=>{r.innerHTML=S.map((s,i)=>'<button aria-pressed="'+(i===n)+'" onclick="go('+i+')"><span>'+s[0]+'</span><i style="width:'+s[1]/85*100+'%"></i><em>€ '+s[1]+'k</em></button>').join('');d.innerHTML=S[n][2].map(x=>'<li>'+x[0]+'<span>'+x[1]+'</span></li>').join('')};go(1)<\/script>`;
  const frame = () => `<iframe class="app-frame" sandbox="allow-scripts" title="${NAME}, an app from ${SRV}" srcdoc="${appPage().replace(/&/g, '&amp;').replace(/"/g, '&quot;')}"></iframe>`;
  const loading = '<div class="app-load" role="status"><p class="meta">Loading the app…</p><span class="skeleton"></span><span class="skeleton"></span></div>';

  // ------------------------------------------------ words
  const ADDR = ['cdn.crm.example.com', 'maps.example.com'];
  const list = again => `<ul class="app-addr">${ADDR.map((a, i) => `<li>${ic('globe', 14)}<span>${a}</span>${again && i ? '<span class="chip warning">New</span>' : ''}</li>`).join('')}</ul>`;
  const head = again => again ? `${SRV}’s app wants a new address` : `Show an app from ${SRV}?`;
  const REACH = `“${NAME}” sees the data of this answer and can send it to:`;
  const SAFE = 'It cannot see your other chats, tickets, files or sign-ins. It asks you before it opens a link or changes something.';
  const btn = (go, text, cls = 'outline sm') => `<button type="button" class="btn ${cls}" data-go="${go}">${text}</button>`;
  const three = btn('load', 'Show once') + btn('load', 'Always for this server') + btn('no', 'Not now', 'ghost sm');
  const QUIET = {
    no: ['chart', `App from ${SRV} not shown.`, 'ask', 'Show it'],
    blocked: ['shield', `orch blocked the app from ${SRV}. It is not safe to show.`],
    failed: ['refresh', `App from ${SRV} did not load.`, 'load', 'Reload'],
    busy: ['stop', `App from ${SRV} stopped. It was too busy.`, 'load', 'Reload'],
  };
  const quiet = s => { const [i, t, go, b] = QUIET[s]; return `<p class="app-quiet" role="status">${ic(i)}<span>${t}</span>${go ? btn(go, b, 'ghost sm') : ''}</p>`; };
  const title = `<div class="app-title"><strong>${NAME}</strong><span class="meta">App from ${SRV}</span></div>`;
  const tool = (go, i, label) => `<button type="button" class="btn ghost icon sm" data-go="${go}" aria-label="${label}" title="${label}">${ic(i)}</button>`;

  const ALLOW = {
    a: again => `<article class="report-card app-allow app-allow-a" aria-label="${head(again)}"><div class="report-card-h"><strong>${head(again)}</strong></div><p>${REACH}</p>${list(again)}<p class="meta">${SAFE}</p><div class="app-btns">${three}</div></article>`,
    b: again => `<section class="app-allow app-allow-b" aria-label="${head(again)}">${ic('chart', 24)}<strong>${head(again)}</strong><p>${REACH.replace(':', '')} <b>${ADDR[0]}</b> and <b>${ADDR[1]}</b>${again ? ' (new)' : ''}.</p><p class="meta">${SAFE}</p><div class="app-btns">${three}</div></section>`,
    c: again => `<article class="report-card app-allow app-allow-c" aria-label="${head(again)}"><div class="report-card-h"><strong>${head(again)}</strong></div><p>${REACH}</p>${list(again)}<p class="meta">${SAFE}</p><div class="app-pick"><button type="button" data-go="load"><strong>Show once</strong><span class="meta">Asks again next time</span></button><button type="button" data-go="load"><strong>Always for this server</strong><span class="meta">Asks again only for a new address</span></button><button type="button" data-go="no"><strong>Not now</strong><span class="meta">The written answer stays</span></button></div></article>`,
  };
  ALLOW.d = ALLOW.c;
  const titleD = `<div class="app-title"><strong>App from ${SRV}</strong><span class="meta truncate">${NAME}</span></div>`;
  const CARD = {
    d: inner => `<article class="report-card app-a" aria-label="App from ${SRV}: ${NAME}"><header>${ic('chart')}${titleD}${btn('load', 'Reload', 'ghost sm')}${state === 'larger' ? btn('ready', 'Close', 'ghost sm') : btn('larger', 'Open larger', 'ghost sm')}</header>${inner}</article>`,
    a: inner => `<article class="report-card app-a" aria-label="${NAME}, app from ${SRV}"><header>${ic('chart')}${title}${tool('load', 'refresh', 'Reload')}${tool('larger', 'expand', 'Open larger')}</header>${inner}</article>`,
    b: inner => `<section class="app-b" aria-label="${NAME}, app from ${SRV}"><strong>${NAME}</strong>${inner}<div class="app-b-foot"><span class="meta">App from ${SRV}</span>${btn('load', 'Reload', 'ghost sm')}${btn('larger', 'Open larger', 'ghost sm')}</div></section>`,
    c: () => `<article class="app-c" aria-label="${NAME}, app from ${SRV}">${ic('chart')}${title}${btn(state === 'larger' ? 'ready' : 'larger', state === 'larger' ? 'Close' : 'Open')}</article>`,
  };

  function drawChat() {
    const c = kind === 'c' || kind === 'd', asks = state === 'ask' || state === 'again';
    const inner = state === 'loading' ? loading : state === 'larger' ? `<p class="app-load meta">${c ? 'Open beside the chat.' : 'Open in the larger view.'}</p>` : frame();
    const part = asks ? ALLOW[kind](state === 'again') : QUIET[state] ? quiet(state) : CARD[kind](inner);
    document.querySelector('[data-draft-answer]').innerHTML = `<article class="chat-answer chat-message" tabindex="-1"><div class="thread-line-text chat-message-text"><article class="fv-md"><p>You have 14 open deals worth € 184,000. Most of it is in offers you already sent (€ 85,000). About € 61,000 will likely close this month; Nordlicht Hotels is the biggest one still open.</p></article></div>${part}<div class="msg-actions newest" role="group" aria-label="Answer"><button type="button" class="btn ghost sm">${ic('copy')}<span>Copy</span></button><button type="button" class="btn ghost sm">${ic('refresh')}<span>Try again</span></button><button type="button" class="btn ghost sm"><span>Good</span></button><button type="button" class="btn ghost sm"><span>Not good</span></button></div></article>`;
    document.querySelectorAll('.app-side, .app-large').forEach(e => e.remove());
    const page = document.querySelector('.chat-page');
    page.classList.toggle('with-app', c && state === 'larger');
    if (state === 'larger') {
      const bar = `<header>${ic('chart')}${kind === 'd' ? titleD + btn('larger', 'Reload', 'ghost sm') : title + tool('larger', 'refresh', 'Reload')}${tool('ready', 'x', 'Close').replace('<button', '<button autofocus')}</header>`;
      if (c) page.insertAdjacentHTML('beforeend', `<aside class="app-side" aria-label="${NAME}">${bar}${frame()}</aside>`);
      else {
        body.insertAdjacentHTML('beforeend', `<dialog class="dialog app-large" aria-label="${NAME}">${bar}${frame()}</dialog>`);
        const d = document.querySelector('.app-large'); d.showModal(); d.addEventListener('close', () => { if (state === 'larger') go('ready'); });
      }
    }
    const log = document.querySelector('.chat-log'); log.scrollTop = log.scrollHeight;
  }

  // ------------------------------------------------ Skills page: Connected services
  const SERVICES = [
    {name: 'CRM', line: 'Signed in once with orch, for every helper tool', from: 'Shared by your admin', on: true, apps: true, addr: ADDR},
    {name: 'Playwright browser', line: 'No sign-in needed', from: 'This workspace', on: true, apps: null},
    {name: 'Team calendar', line: 'Signed in once with orch, for every helper tool', from: 'This workspace', on: true, apps: false, addr: []},
    {name: 'Context7', line: 'Off here', from: 'On your computer', on: false, apps: null},
  ];
  function drawSkills() {
    const says = s => s.apps == null ? '<span class="meta">No apps<span class="app-word"> in Chat</span></span>' : `<label class="app-sw"><input type="checkbox" role="switch" class="switch" data-app="${s.name}" ${s.apps ? 'checked' : ''} aria-label="Show apps from ${s.name} in Chat"><span class="meta"><span class="app-word">Apps in Chat: </span>${s.apps ? 'Without asking' : 'Asks first'}</span></label>`;
    document.querySelector('[data-draft-skills]').innerHTML = `<div class="tabs" role="tablist" aria-label="What helpers get">${[['Skills', 6], ['Instructions', 4], ['Connected services', 4], ['Logins', 3], ['Bin', 1]].map(([t, n]) => `<button role="tab" type="button" aria-selected="${t === 'Connected services'}">${t} <span class="meta">${n}</span></button>`).join('')}</div><p class="meta">Some services can show a small app in a Chat answer. On: it shows without asking, until it wants a new address. Off: Chat asks you first.</p><div class="table-wrap"><table class="data-table switch-table"><caption class="sr-only">Connected services</caption><thead><tr><th scope="col"><span class="sr-only">On</span></th><th scope="col">Name</th><th scope="col">From</th><th scope="col">Apps in Chat</th></tr></thead><tbody>${SERVICES.map(s => `<tr><td><input type="checkbox" role="switch" class="switch" ${s.on ? 'checked' : ''} aria-label="Turn ${s.on ? 'off' : 'on'} ${s.name}"></td><td><strong>${s.name}</strong><div class="meta">${s.line}</div>${s.apps ? `<div class="meta">Its app can reach ${s.addr.join(' and ')}</div>` : ''}</td><td class="nowrap">${s.from}</td><td class="app-cell">${says(s)}</td></tr>`).join('')}</tbody></table></div>`;
    document.querySelectorAll('[data-app]').forEach(i => i.addEventListener('change', () => { SERVICES.find(s => s.name === i.dataset.app).apps = i.checked; drawSkills(); document.querySelector(`[data-app="${i.dataset.app}"]`).focus(); }));
  }

  // ------------------------------------------------ switcher
  function link(d) { const u = new URLSearchParams(); if (d !== 'skills' && kind !== 'skills') u.set('state', state); if (light) u.set('look', 'light'); return `${d}.html?${u}`; }
  function bar() {
    document.querySelector('.d-bar')?.remove();
    if (q.get('bar') === '0') return;
    body.insertAdjacentHTML('beforeend', `<nav class="d-bar" aria-label="Drafts">${[['a', 'A'], ['b', 'B'], ['c', 'C'], ['d', 'D'], ['skills', 'Skills page']].map(([d, t]) => `<a href="${link(d)}" ${d === kind ? 'aria-current="page"' : ''}>${t}</a>`).join('')}${kind === 'skills' ? '' : `<select aria-label="State">${STATES.map(([v, t]) => `<option value="${v}" ${v === state ? 'selected' : ''}>${t}</option>`).join('')}</select>`}<a href="#" data-look>${light ? 'Dark' : 'Light'}</a></nav>`);
    document.querySelector('.d-bar select')?.addEventListener('change', e => go(e.target.value));
    document.querySelector('[data-look]').addEventListener('click', e => { e.preventDefault(); light = !light; body.classList.toggle('light', light); draw(); });
  }
  function draw() { kind === 'skills' ? drawSkills() : drawChat(); bar(); }
  function go(s) {
    clearTimeout(timer);
    if (s === 'load') { state = kind === 'c' ? 'ready' : 'loading'; if (kind !== 'c') timer = setTimeout(() => go('ready'), 900); }
    else state = s;
    draw();
  }
  document.addEventListener('click', e => { const b = e.target.closest('[data-go]'); if (b) go(b.dataset.go); });
  draw();
})();
