/* ORCH-4146 Settings drafts. One renderer, three ideas: body[data-draft=A|B|C].
   A = catalogue first, B = goals first, C = freedom first. Screens are addressed by the hash (#f/sync, #job/backup, #tab/addons)
   so every screen has its own link. Nothing is saved or sent: switches only move in this page. */
(() => {
  const D = window.S4146, draft = document.body.dataset.draft, root = document.getElementById('s46');
  if (!D || !root) return;
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const v = {}; for (const k in D.S) v[k] = Array.isArray(D.S[k].v) ? D.S[k].v.slice() : D.S[k].v;
  const ad = {}; D.A.forEach(a => { ad[a.id] = a.state; });
  const area = id => D.A.find(a => a.id === id);
  const addons = D.A.filter(a => a.kind === 'addon');
  const isOn = id => ad[id] === 'on' || ad[id] === 'helpers';
  const PERSON = ['skills', 'usage', 'focus', 'insights'];
  const toast = (m, undo) => { if (window.UI && UI.toast) UI.toast(m, undo); };
  const crumb = t => { const c = document.getElementById('current-section'); if (c) c.textContent = t; };
  const NEW = '<span class="chip info">New</span>';
  const WHO = { you: 'Only you', lower: 'Helpers may only make it stricter', helper: 'Helpers may change it', propose: 'Helpers may only propose' };
  const ui = { filter: 'all', q: '', allf: 'all', prev: null, done: {}, snap: {}, open: {}, just: {} };
  const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;

  /* ---------- shared pieces ---------- */
  const count = () => ({ total: addons.length, on: addons.filter(a => isOn(a.id)).length, off: addons.filter(a => ad[a.id] === 'off').length, none: addons.filter(a => ad[a.id] === 'none').length });
  const countLine = () => { const c = count(); return `${c.total} add-ons: ${c.on} on · ${c.off} off · ${c.none} not added`; };
  const addonHref = id => draft === 'A' || draft === 'M' ? `#f/${id}` : draft === 'B' ? '#addons' : '#tab/addons';
  function pill(a) {
    const st = ad[a.id];
    if (st === 'on') return '<span class="chip success">On</span>';
    if (st === 'helpers') return '<span class="chip success">On · helpers use it</span>';
    if (st === 'none') return '<span class="chip outline">Not added</span>';
    return '<span class="chip">Off</span>';
  }
  const tags = a => (a.kind === 'new' ? NEW : '') + (a.tag ? `<span class="chip outline">${esc(a.tag)}</span>` : '');
  function addonCtl(a) {
    if (ad[a.id] === 'none') return `<button type="button" class="btn outline sm" data-add="${a.id}">Add</button>`;
    return `<label class="row"><span class="meta toggle-word">${isOn(a.id) ? 'On' : 'Off'}</span><input type="checkbox" class="switch" aria-label="${esc(a.name)}" data-addon="${a.id}" ${isOn(a.id) ? 'checked' : ''}></label>`;
  }
  /* the control of one setting; off = its add-on is off, so only what may be chosen beforehand (pre) stays open */
  function ctl(id, off) {
    const s = D.S[id], val = v[id], blocked = (s.needs && !isOn(s.needs)) || (off && !s.pre), dis = blocked ? ' disabled' : '';
    const o = { ctl: '', under: '', value: '', blocked: s.needs && !isOn(s.needs) };
    if (s.c === 'sw') o.ctl = `<label class="row"><span class="meta toggle-word">${val ? 'On' : 'Off'}</span><input type="checkbox" class="switch" aria-label="${esc(s.n)}" data-set="${id}"${val ? ' checked' : ''}${dis}></label>`;
    else if (s.c === 'pick') {
      o.under = `<div class="segmented" role="group" aria-label="${esc(s.n)}">${s.o.map(x => `<button type="button" class="btn" aria-pressed="${x === val}" data-set="${id}" data-val="${esc(x)}"${dis}>${esc(x)}</button>`).join('')}</div>${s.od ? `<p class="meta">${esc(s.od[s.o.indexOf(val)] || '')}</p>` : ''}`;
      if (s.btn) o.ctl = `<button type="button" class="btn outline sm" data-act="${id}">${esc(s.btn)}</button>`;
    } else if (s.c === 'num') o.ctl = `<select class="input s46-sel" aria-label="${esc(s.n)}" data-set="${id}"${dis}>${s.o.map(x => `<option${x === val ? ' selected' : ''}>${esc(x)}</option>`).join('')}</select>`;
    else if (s.c === 'text') { o.value = val; o.ctl = `<button type="button" class="btn outline sm" data-edit="${id}"${dis}>${esc(s.btn || 'Edit')}</button>`; }
    else if (s.c === 'act') { o.value = s.v2 || ''; o.ctl = `<button type="button" class="btn outline sm" data-act="${id}"${dis}>${esc(s.v)}</button>`; }
    else if (s.c === 'link') { o.value = s.v2 || ''; o.ctl = `<button type="button" class="btn ghost sm" data-act="${id}">${esc(s.v)} →</button>`; }
    else if (s.c === 'list') { o.under = val.length ? `<div class="row s46-items">${val.map(i => `<span class="chip">${esc(i)}</span>`).join('')}</div>` : `<p class="meta">${esc(s.empty || 'None yet.')}</p>`; o.ctl = `<button type="button" class="btn outline sm" data-edit="${id}"${dis}>${esc(s.btn || 'Edit')}</button>`; }
    else o.value = val;
    return o;
  }
  /* one setting row. A button or a link is not a setting, so it carries no "who may change" label. */
  function row(id, opt) {
    opt = opt || {};
    const s = D.S[id], c = ctl(id, opt.off), isBtn = s.c === 'act' || s.c === 'link' || s.c === 'info';
    const who = !isBtn && WHO[s.who] ? `<span class="meta s46-who">${WHO[s.who]}</span>` : '';
    return `<div class="setting-row s46-row${c.blocked ? ' is-blocked' : ''}" data-row="${id}" data-who="${s.who}" data-f="${s.f || ''}" data-text="${esc((s.n + ' ' + s.d).toLowerCase())}">
      <div class="row-value"><div class="s46-rh"><strong>${esc(s.n)}</strong>${c.value ? `<span class="s46-val">${esc(c.value)}</span>` : ''}${(s.f || '').includes('N') ? NEW : ''}${who}</div>
      ${s.d ? `<p class="meta">${esc(s.d)}</p>` : ''}${c.under}${c.blocked ? `<p class="meta s46-need">Turn on ${esc(area(s.needs).name)} to use this.</p>` : ''}${opt.also ? `<p class="meta">Also in ${opt.also}</p>` : ''}</div>
      <div class="row-action">${c.ctl}</div></div>`;
  }
  const rows = (ids, opt) => ids.map(id => row(id, opt)).join('');
  function areaCard(a, o) {
    o = o || {};
    const ids = a.set.filter(id => !(o.skip || []).includes(id));
    if (!ids.length && o.skip) return '';
    const body = ids.length ? rows(ids) : `<div class="setting-row s46-row"><div class="row-value"><p class="meta">${esc(a.note || 'Nothing to set here: on or off is all there is.')}</p></div></div>`;
    return `<section class="card" data-area="${a.id}"><header class="card-h row between"><h3>${esc(o.title || a.name)} ${tags(a)}</h3>${a.kind === 'addon' ? pill(a) : ''}</header>${o.intro ? `<div class="setting-row s46-row"><div class="row-value"><p class="meta">${esc(a.line)}</p></div></div>` : ''}${body}</section>`;
  }
  const firstUse = a => `<strong>First use:</strong> ${esc(a.first[1])} <button type="button" class="btn outline xs" data-first="${a.id}">${esc(a.first[0])} →</button>`;
  /* one add-on as a row with its switch (B's add-on list, C's Add-ons tab) */
  function addonRow(a) {
    const n = a.set.length, open = ui.open[a.id];
    return `<div class="s46-feat${isOn(a.id) ? '' : ' is-off'}" data-addon-row="${a.id}"><div class="setting-row s46-row"><div class="row-value"><div class="s46-rh"><strong>${esc(a.name)}</strong>${tags(a)}${pill(a)}${a.turnOn === 'you' ? '<span class="meta s46-who">Only you turn this on</span>' : ''}</div><p class="meta">${esc(a.line)}</p><p class="meta"><strong>Needs:</strong> ${esc(a.needs)}</p>
      ${isOn(a.id) && ui.just[a.id] ? `<p class="s46-first">${firstUse(a)}</p>` : ''}
      ${n ? `<button type="button" class="btn ghost xs s46-more" aria-expanded="${!!open}" data-open="${a.id}">${open ? 'Hide' : 'Show'} its ${plural(n, 'setting')}</button>` : ''}</div><div class="row-action">${addonCtl(a)}</div></div>${open ? `<div class="s46-sub">${rows(a.set, { off: !isOn(a.id) })}</div>` : ''}</div>`;
  }
  /* Can do now / Cannot do: on the first screen of every draft. "Until you turn it on" comes from the add-on states. */
  function canCannot() {
    const on = addons.filter(a => isOn(a.id)), not = addons.filter(a => !isOn(a.id));
    return `<section class="card s46-cc" id="cannot" aria-label="What ${D.ws} can and cannot do"><div><h3>Can do now</h3><ul>${D.canCore.map(t => `<li>${esc(t)}</li>`).join('')}${on.map(a => `<li>${esc(a.can)} <a class="meta" href="${addonHref(a.id)}">${esc(a.name)}</a></li>`).join('')}</ul></div>
      <div><h3>Cannot do</h3><p class="meta s46-cc-h">Until you turn it on</p><ul>${not.map(a => `<li>${esc(a.until)} <a class="meta" href="${addonHref(a.id)}">${esc(a.name)}${ad[a.id] === 'none' ? ', not added' : ' is off'}</a></li>`).join('') || '<li>Nothing: every add-on is on.</li>'}</ul>
      <p class="meta s46-cc-h">Never here</p><ul>${D.never.map(t => `<li>${esc(t)}</li>`).join('')}</ul></div></section>`;
  }
  /* Where everything went: worked out from where each setting is placed, so no setting can be dropped unseen. */
  function places() {
    const p = {}, add = (id, where) => { (p[id] = p[id] || []).includes(where) || p[id].push(where); };
    if (draft === 'M') D.inRows.concat(D.rulesMore).forEach(id => add(id, 'Your helper › What helpers may do'));
    if (draft === 'A' || draft === 'M') D.groupsA.forEach(g => g[2].concat(g[3]).forEach(aid => area(aid).set.forEach(id => add(id, `${g[0]} › ${area(aid).name}`))));
    else if (draft === 'B') {
      D.jobs.forEach(j => jobIds(j).forEach(id => add(id, `“${j.title}”`)));
      D.basicsB.forEach(aid => area(aid).set.forEach(id => add(id, `This workspace › ${area(aid).name}`)));
      D.A.forEach(a => a.set.forEach(id => { if (!p[id]) add(id, `All settings › ${a.name}`); }));
    } else {
      D.inRows.forEach(id => add(id, 'What helpers may do › the lines at the top'));
      D.tabsC.forEach(t => t[2].forEach(aid => area(aid).set.forEach(id => { if (!p[id]) add(id, `${t[1]} › ${area(aid).name}`); })));
      addons.forEach(a => a.set.forEach(id => add(id, `Add-ons › ${a.name}`)));
    }
    return p;
  }
  const EXTRA = {
    A: { ad: 'Settings home: one card per add-on; on, off and Remove on each add-on’s page', g4: 'Gone: the home page shows these states on the cards' },
    B: { ad: 'Each job turns on what it needs; “See all” lists every add-on with its switch', g4: 'Gone: the job list shows what is set up' },
    C: { ad: 'Add-ons tab: one row per add-on with its switch and its settings', g4: 'Gone: the Add-ons tab shows these states' }
  };
  function reviewDetails() {
    const p = places(), by = {};
    Object.values(D.S).forEach(s => { (by[s.t] = by[s.t] || []); (p[s.id] || ['(missing)']).forEach(w => by[s.t].includes(w) || by[s.t].push(w)); });
    const line = k => { const l = (by[k] || []).slice(); if (EXTRA[draft][k]) l.unshift(EXTRA[draft][k]); return l; };
    const cli = Object.values(D.S).filter(s => (s.f || '').includes('C')).map(s => `${s.n}${s.key ? ` (${s.key})` : ''}`);
    return `<details class="card s46-review" id="map"><summary>For the review: where today’s settings went</summary>
      <div class="s46-gt s46-gt-2" role="table"><div class="s46-gt-h" role="row"><span role="columnheader">Today</span><span role="columnheader">In this draft</span></div>
      ${Object.keys(D.today).map(k => `<div class="s46-gt-r" role="row"><span role="cell" data-l="Today"><strong>${esc(D.today[k])}</strong></span><span role="cell" data-l="In this draft">${line(k).map(esc).join('<br>')}</span></div>`).join('')}</div>
      <div class="s46-review-n"><p class="meta"><strong>Terminal only today, on the page in this draft (${cli.length}):</strong> ${cli.map(esc).join(' · ')}</p><p class="meta"><strong>Left out:</strong> ${esc(D.leftOut)}</p></div></details>`;
  }
  function dlg(title, body, ok, fn) {
    let d = document.getElementById('s46-dlg');
    if (!d) { d = document.createElement('dialog'); d.id = 's46-dlg'; d.className = 'dialog'; d.setAttribute('aria-labelledby', 's46-dlg-t'); document.body.append(d); }
    d.innerHTML = `<h2 id="s46-dlg-t">${esc(title)}</h2><div class="s46-dlg-b">${body}</div><div class="actions s46-dlg-a"><button type="button" class="btn outline" data-x>${ok ? 'Cancel' : 'Close'}</button>${ok ? `<button type="button" class="btn primary" data-ok autofocus>${esc(ok)}</button>` : ''}</div>`;
    d.querySelector('[data-x]').onclick = () => d.close();
    const b = d.querySelector('[data-ok]'); if (b) b.onclick = () => { d.close(); fn && fn(d); };
    d.showModal();
  }
  const onState = id => PERSON.includes(id) ? 'on' : 'helpers';
  function setAddon(id, on) {
    const before = ad[id], a = area(id);
    ad[id] = on ? onState(id) : 'off'; ui.just[id] = on;
    render();
    toast(`${a.name} is ${on ? 'on' : 'off'} in this preview.`, () => { ad[id] = before; ui.just[id] = false; render(); });
  }

  /* ---------- A: catalogue first ---------- */
  function cardA(a) {
    const st = ad[a.id];
    return `<a class="card s46-card${isOn(a.id) ? '' : ' is-off'}" href="#f/${a.id}" data-state="${st}">
      <span class="s46-card-h"><strong>${esc(a.name)}</strong>${tags(a)}<span class="grow"></span>${pill(a)}</span>
      <span class="s46-card-l">${esc(a.line)}</span>${a.turnOn === 'you' ? '<span class="meta s46-card-f">Only you turn this on</span>' : ''}</a>`;
  }
  function homeA() {
    crumb('What this workspace can do');
    const c = count();
    const F = { all: () => true, on: a => isOn(a.id), off: a => ad[a.id] === 'off', none: a => ad[a.id] === 'none', helper: a => a.turnOn !== 'you' };
    const L = { all: 'All add-ons', on: 'On', off: 'Off', none: 'Not added', helper: 'Helpers can turn on' };
    const pills = Object.keys(F).map(k => `<button type="button" class="chip${ui.filter === k ? ' active' : ''}" aria-pressed="${ui.filter === k}" data-filter="${k}">${L[k]} <span class="s46-n">${addons.filter(F[k]).length}</span></button>`).join('');
    const groups = D.groupsA.map(g => {
      const list = g[2].map(area).filter(F[ui.filter]), links = ui.filter === 'all' ? g[3].map(area) : [];
      if (!list.length && !links.length) return '';
      return `<section class="s46-group"><div class="s46-gh"><h2>${esc(g[0])}</h2><span class="meta">${esc(g[1])}</span></div>${list.length ? `<div class="s46-cards">${list.map(cardA).join('')}</div>` : ''}
        ${links.length ? `<div class="card s46-links">${links.map(a => `<a class="s46-link" href="#f/${a.id}"><strong>${esc(a.name)}</strong>${tags(a)}<span class="meta">${esc(a.id === 'about' ? 'Test version · you have the newest' : a.id === 'people' ? (v.pe_on ? 'On' : 'Only you work here') : a.line)}</span><span class="s46-chev" aria-hidden="true">›</span></a>`).join('')}</div>` : ''}</section>`;
    }).join('');
    return `<header class="page-heading"><div><h1>Settings</h1><p class="muted">What ${D.ws} can do: ${c.total} add-ons, ${c.on} on.</p></div></header>
      ${canCannot()}
      <div class="s46-tools"><div class="row" role="group" aria-label="Show">${pills}</div><p class="meta s46-explain">${esc(D.explain)}</p></div>
      ${groups}${reviewDetails()}`;
  }
  function pageA(id) {
    const a = area(id), st = ad[id], isAd = a.kind === 'addon', off = isAd && !isOn(id);
    const g = D.groupsA.find(x => x[2].concat(x[3]).includes(id));
    crumb(a.name);
    let act = '';
    if (st === 'off') act = `<button type="button" class="btn primary" data-addon-on="${id}">Turn on</button>`;
    else if (st === 'none') act = `<button type="button" class="btn primary" data-add="${id}">Add ${esc(a.name)}</button>`;
    const can = (a.touch || []).map(t => `<li>${esc(t)}</li>`).join(''), cant = (a.not || []).map(t => `<li>${esc(t)}</li>`).join('');
    const facts = isAd ? `<section class="card"><div class="s46-facts"><div><h3>What it can touch</h3><ul>${can}</ul></div>${cant ? `<div><h3>What it cannot do</h3><ul>${cant}</ul></div>` : ''}<div><h3>Before you turn it on</h3><ul><li><strong>Needs:</strong> ${esc(a.needs)}</li><li>${a.turnOn === 'you' ? 'Only you turn this on.' : 'A helper may turn this on when it needs it.'}</li></ul></div></div></section>` : '';
    const first = isAd && isOn(id) && ui.just[id] ? `<div class="banner success"><div class="grow"><strong>${esc(a.name)} is on.</strong><p>${id === 'sync' ? `The copy goes to: ${esc(v.sync_where)}. ` : ''}${firstUse(a)}</p></div></div>` : '';
    const pre = off && a.set.some(x => D.S[x].pre);
    const settings = `<section class="card"><header class="card-h row between"><h3>Settings</h3>${off && a.set.length ? `<span class="meta">${pre ? 'Choose where the copy goes, then turn it on. The rest opens once it is on.' : `${st === 'none' ? 'Add it' : 'Turn it on'} to change these.`}</span>` : ''}</header>${a.set.length ? rows(a.set, { off }) : `<div class="setting-row s46-row"><div class="row-value"><p class="meta">${esc(a.note || 'Nothing to set here: on or off is all there is.')}</p></div></div>`}</section>`;
    const end = isAd && isOn(id) ? `<section class="card"><div class="setting-row s46-row"><div class="row-value"><strong>Turn off ${esc(a.name)}</strong><p class="meta">It stays added and keeps its settings. Turn it on again any time.</p></div><div class="row-action"><button type="button" class="btn outline sm" data-addon-off="${id}">Turn off</button></div></div><div class="setting-row s46-row"><div class="row-value"><strong>Remove ${esc(a.name)}</strong><p class="meta">${a.fixed ? `${esc(a.name)} is part of orch. You can turn it off, but not remove it.` : 'Your tickets stay as they are. You can add it again any time.'}</p></div><div class="row-action">${a.fixed ? '' : `<button type="button" class="btn outline sm" data-remove="${id}">Remove</button>`}</div></div></section>` : '';
    return `<nav class="breadcrumb" aria-label="You are here"><a href="#home">Settings</a><span aria-hidden="true">›</span><a href="#home">${esc(g[0])}</a><span aria-hidden="true">›</span><span aria-current="page">${esc(a.name)}</span></nav>
      <header class="page-heading"><div><h1>${esc(a.name)} ${isAd ? pill(a) : ''} ${tags(a)}</h1><p class="muted">${esc(a.line)}</p></div>${act ? `<div class="page-heading-actions">${act}</div>` : ''}</header>
      ${first}${facts}${settings}${end}`;
  }

  /* ---------- B: goals first ---------- */
  function jobIds(j) { return [...new Set(j.steps.map(s => s[1]).filter(id => D.S[id]).concat(j.tune))]; }
  /* todo = "Set this up" will change it · done = it is already so · the other kinds are never changed for the person */
  function stepState(s) {
    const [kind, ref, , target] = s;
    if (kind === 'addon') return isOn(ref) ? 'done' : 'todo';
    if (kind === 'set') return v[ref] === target ? 'done' : 'todo';
    return kind;
  }
  function jobState(j) {
    const auto = j.steps.filter(s => s[0] === 'addon' || s[0] === 'set'), done = auto.filter(s => stepState(s) === 'done').length;
    return done === auto.length ? 'done' : done ? 'part' : 'todo';
  }
  const JOBCHIP = { done: '<span class="chip success">Set up</span>', part: '<span class="chip warning">Partly set up</span>', todo: '<span class="chip">Not set up</span>' };
  const jobMeta = j => { const you = j.steps.filter(s => s[0] === 'you').length; return `${plural(j.steps.length, 'step')}${you ? `, ${you} only you can do` : ''}`; };
  function changeLine(s) {
    const [kind, ref, , target] = s;
    if (kind === 'addon') { const a = area(ref); return `${a.name} is ${ad[ref] === 'none' ? 'added and turned on' : 'turned on'}. Needs: ${a.needs}`; }
    return typeof target === 'boolean' ? `“${D.S[ref].n}” is turned ${target ? 'on' : 'off'}.` : `“${D.S[ref].n}” changes from ${v[ref]} to ${target}.`;
  }
  function homeB() {
    crumb('What do you want to do?');
    const list = D.jobs.map(j => `<a class="s46-job" href="#job/${j.id}"><span class="s46-job-t"><strong>${esc(j.title)}</strong><span class="meta">${esc(j.line)}</span></span>
        <span class="s46-job-s">${JOBCHIP[jobState(j)]}<span class="meta">${jobMeta(j)}</span></span><span class="s46-chev" aria-hidden="true">›</span></a>`).join('');
    return `<header class="page-heading"><div><h1>Settings</h1><p class="muted">What do you want to do? Pick one; you see what changes before anything is turned on.</p></div></header>
      <section class="card s46-line"><p><strong>Add-ons:</strong> ${countLine().replace(/^\d+ add-ons: /, '')} <a href="#addons">See all ${addons.length}</a></p><p class="meta">${esc(D.explain)}</p></section>
      <div class="s46-split"><section class="card s46-jobs">${list}</section>${canCannot()}</div>
      <div class="s46-two"><a class="card s46-side" href="#basics"><strong>This workspace</strong><span class="meta">Name, icon, folder. ${D.ws} · PIL</span></a>
      <a class="card s46-side" href="#all"><strong>All settings</strong><span class="meta">Every setting in one list, with search. For when you know what you look for.</span></a></div>
      ${reviewDetails()}`;
  }
  function jobB(id) {
    const j = D.jobs.find(x => x.id === id), st = jobState(j);
    crumb(j.title);
    const todo = j.steps.filter(s => stepState(s) === 'todo');
    const steps = j.steps.map((s, i) => {
      const [kind, ref, words, target] = s, ss = stepState(s), s0 = D.S[ref], a = kind === 'addon' ? area(ref) : null;
      let right = '', under = '', hint = '';
      if (a) { right = ss === 'done' ? `<span class="chip success">On already</span>` : `<span class="chip info">${ad[ref] === 'none' ? 'Adds it and turns it on' : 'Turns it on'}</span>`; hint = `Needs: ${a.needs}${a.turnOn === 'you' ? ' Only you turn this on.' : ''}`; }
      else if (kind === 'set') { right = ss === 'done' ? `<span class="chip success">${typeof target === 'boolean' ? 'On already' : 'Already ' + esc(target)}</span>` : `<span class="chip info">${typeof target === 'boolean' ? 'Turns it on' : `Changes: ${esc(v[ref])} → ${esc(target)}`}</span>`; hint = s0.n; }
      else if (kind === 'pick') { const c = ctl(ref); right = c.ctl; under = c.under; hint = 'You choose. It is saved at once and nothing is chosen for you.'; }
      else if (kind === 'opt') { right = ctl(ref).ctl; hint = 'Your choice. “Set this up” does not touch it.'; }
      else if (kind === 'you') right = `<span class="chip outline">Only you</span><button type="button" class="btn outline sm" data-act="${ref}">${esc(s0.v)}${s0.c === 'link' ? ' →' : ''}</button>`;
      else { right = `<span class="chip outline">No change</span>`; hint = s0.c === 'list' ? v[ref].join(' · ') : s0.d; }
      return `<li class="s46-step" data-st="${ss}"><span class="step-n" aria-hidden="true">${ss === 'done' ? '✓' : i + 1}</span><div class="s46-step-t"><strong>${esc(words)}</strong>${s0 && (s0.f || '').includes('N') ? ' ' + NEW : ''}${hint ? `<span class="meta">${esc(hint)}</span>` : ''}${under}</div><span class="s46-step-r">${right}</span></li>`;
    }).join('');
    const d = ui.done[id];
    const banner = d ? `<div class="banner success"><div class="grow"><strong>Done. ${plural(d.n, 'thing')} changed.</strong>${d.first.map(x => `<p>${firstUse(area(x))}</p>`).join('')}${j.steps.some(s => s[0] === 'you') ? '<p>The steps marked “Only you” are still yours.</p>' : ''}</div><button type="button" class="btn outline sm" data-undo-job="${id}">Undo</button></div>` : '';
    const changes = todo.map(changeLine).concat(todo.length ? j.notes : []);
    const go = todo.length ? `<button type="button" class="btn primary" data-do-job="${id}">Set this up</button><span class="meta">One click. Exactly the ${plural(todo.length, 'change')} listed here; undo any time.</span>` : `<span class="chip success">Set up</span><span class="meta">Nothing left for “Set this up”. What you choose in the steps saves at once.</span>`;
    const other = sid => { const o = D.jobs.filter(x => x !== j && jobIds(x).includes(sid)).map(x => `“${esc(x.title)}”`); return o.length ? o.join(' and ') : ''; };
    const inStep = j.steps.filter(s => s[0] === 'pick' || s[0] === 'opt').map(s => s[1]), shown = jobIds(j).filter(sid => !inStep.includes(sid));
    const also = j.also ? `<p class="meta">Also useful: <a href="#job/${j.also}">${esc(D.jobs.find(x => x.id === j.also).title)}</a></p>` : '';
    return `<nav class="breadcrumb" aria-label="You are here"><a href="#home">Settings</a><span aria-hidden="true">›</span><span aria-current="page">${esc(j.title)}</span></nav>
      <header class="page-heading"><div><h1>${esc(j.title)} ${JOBCHIP[st]}</h1><p class="muted">${esc(j.line)}</p></div></header>
      ${banner}
      <section class="card"><header class="card-h"><h3>The steps</h3><span class="meta">${jobMeta(j)}</span></header><ol class="s46-steps">${steps}</ol></section>
      <section class="card s46-change"><header class="card-h"><h3>What changes</h3></header>${changes.length ? `<ul>${changes.map(c => `<li>${esc(c)}</li>`).join('')}</ul>` : '<p class="meta s46-nochange">Nothing is turned on or changed for you on this page.</p>'}<div class="row s46-go">${go}</div></section>
      ${also}
      ${shown.length ? `<section class="card"><header class="card-h"><h3>More settings of this job</h3><span class="meta">Each one saves at once.</span></header>${shown.map(sid => row(sid, { also: other(sid) })).join('')}</section>` : ''}`;
  }
  function allB(mode) {
    const isAd = mode === 'addons';
    crumb(isAd ? 'Add-ons' : 'All settings');
    const seg = `<div class="segmented" role="group" aria-label="Show"><a class="btn" href="#addons" aria-current="${isAd}">Add-ons ${addons.length}</a><a class="btn" href="#all" aria-current="${!isAd}">Settings ${Object.keys(D.S).length}</a></div>`;
    const head = `<nav class="breadcrumb" aria-label="You are here"><a href="#home">Settings</a><span aria-hidden="true">›</span><span aria-current="page">${isAd ? 'Add-ons' : 'All settings'}</span></nav>
      <header class="page-heading"><div><h1>${isAd ? 'Add-ons' : 'All settings'}</h1><p class="muted">${isAd ? countLine() + '.' : `Every setting of ${D.ws}, in one list.`}</p></div></header>`;
    if (isAd) return `${head}<div class="s46-tools">${seg}<p class="meta s46-explain">${esc(D.explain)}</p></div>
      <div class="banner info"><div class="grow"><strong>A helper may turn on an add-on it needs.</strong><p>Usage is the exception: only you turn it on.</p></div></div><section class="card">${addons.map(addonRow).join('')}</section>`;
    const L = { all: 'Everything', new: 'New', helper: 'Helpers may change' };
    const pills = Object.keys(L).map(k => `<button type="button" class="chip${ui.allf === k ? ' active' : ''}" aria-pressed="${ui.allf === k}" data-allf="${k}">${L[k]}</button>`).join('');
    return `${head}<div class="s46-tools">${seg}<label class="s46-search"><span class="sr-only">Find a setting</span><input type="search" class="input" placeholder="Find a setting" value="${esc(ui.q)}" data-q></label><div class="row" role="group" aria-label="Show">${pills}</div></div>
      <p class="meta" id="s46-none" hidden>Nothing fits. Try another word.</p>
      ${D.A.filter(a => a.set.length).map(a => areaCard(a)).join('')}`;
  }
  function filterAll() {
    const q = ui.q.trim().toLowerCase(), f = ui.allf; let any = false;
    root.querySelectorAll('[data-area]').forEach(c => {
      let shown = 0; const an = area(c.dataset.area).name.toLowerCase();
      c.querySelectorAll('[data-row]').forEach(r => {
        const ok = (!q || r.dataset.text.includes(q) || an.includes(q)) && (f === 'all' || (f === 'new' && r.dataset.f.includes('N')) || (f === 'helper' && ['helper', 'lower', 'propose'].includes(r.dataset.who)));
        r.hidden = !ok; if (ok) shown++;
      });
      c.hidden = !shown; if (shown) any = true;
    });
    const none = document.getElementById('s46-none'); if (none) none.hidden = any;
  }
  function basicsB() {
    crumb('This workspace');
    return `<nav class="breadcrumb" aria-label="You are here"><a href="#home">Settings</a><span aria-hidden="true">›</span><span aria-current="page">This workspace</span></nav>
      <header class="page-heading"><div><h1>This workspace</h1><p class="muted">Name, icon and folder of ${D.ws}.</p></div></header>${D.basicsB.map(x => areaCard(area(x))).join('')}`;
  }

  /* ---------- C: freedom first ---------- */
  const LABEL = { never: 'Never', ask: 'Asks first', alone: 'Alone' }, ORDER = ['never', 'ask', 'alone'];
  const cur = {}; D.rows.forEach(r => { if (r.id) cur[r.id] = r.cur; });
  function fromValues() {
    if (draft === 'M') { cur.files = cur.cmd = v.maydo === 'Asks first' ? 'ask' : 'alone'; cur.risky = v.maydo === 'Never asks' ? 'alone' : 'ask'; }
    cur.finish = v.finish ? 'alone' : 'ask';
    cur.accept = !v.autorev ? 'never' : v.revmode ? 'ask' : 'alone';
    cur.answers = v.away ? 'alone' : 'never';
    cur.deploy = v.relmerge ? 'alone' : 'ask';
    cur.more = v.auto_max === '0' ? 'never' : 'alone';
  }
  function toValues(id) {
    const c = cur[id];
    if (id === 'finish') v.finish = c === 'alone';
    if (id === 'accept') { v.autorev = c !== 'never'; v.revmode = c === 'ask'; }
    if (id === 'answers') v.away = c === 'alone';
    if (id === 'deploy') v.relmerge = c === 'alone';
    if (id === 'more') v.auto_max = c === 'never' ? '0' : v.auto_max === '0' ? '2' : v.auto_max;
    if (draft === 'M' && ['files', 'cmd'].includes(id)) v.maydo = c === 'ask' ? 'Asks first' : v.maydo === 'Asks first' ? 'Asks for risky things' : v.maydo;
    else if (draft === 'M' && id === 'risky') v.maydo = c === 'alone' ? 'Never asks' : v.maydo === 'Never asks' ? 'Asks for risky things' : v.maydo;
    else if (['files', 'cmd', 'risky'].includes(id)) v.maydo = cur.risky === 'alone' ? 'Never asks' : cur.files === 'ask' && cur.cmd === 'ask' ? 'Asks first' : 'Asks for risky things';
  }
  const realRows = () => D.rows.filter(r => r.id);
  const would = i => realRows().filter(r => cur[r.id] !== r.p[i]);
  function rulesC() {
    const pv = ui.prev, w = pv === null ? [] : would(pv), same = D.presets.findIndex((x, i) => !would(i).length);
    const body = D.rows.map(r => {
      if (r.g) return `<div class="s46-mg"><h4>${esc(r.g)}</h4>${r.note ? `<p class="meta">${esc(r.note)} ${r.noteNew ? NEW : ''}</p>` : ''}</div>`;
      const off = r.needs && !isOn(r.needs), c = cur[r.id], to = pv !== null && r.p[pv] !== c ? r.p[pv] : null;
      const opts = ORDER.filter(k => (r.ch || []).includes(k) || (r.nw || []).includes(k));
      const control = r.lock ? `<span class="chip outline">${LABEL[r.lock]}${draft === 'M' ? '' : ' · fixed'}</span>`
        : off ? `<button type="button" class="btn outline sm" data-addon-on="${r.needs}">Turn on ${esc(area(r.needs).name)} to use</button>`
        : `<div class="segmented" role="group" aria-label="${esc(r.n)}">${opts.map(k => `<button type="button" class="btn${to === k ? ' s46-to' : ''}" aria-pressed="${c === k}" data-cell="${r.id}" data-val="${k}">${LABEL[k]}${(r.nw || []).includes(k) ? ' <span class="chip info">New</span>' : ''}</button>`).join('')}</div>`;
      return `<div class="s46-frow${off ? ' is-off' : ''}${to ? ' is-prev' : ''}"><div class="s46-fname"><div class="s46-rh"><strong>${esc(r.n)}</strong>${r.sub ? `<span class="meta">${esc(r.sub)}</span>` : ''}</div>
        <p class="meta">${off ? `${esc(area(r.needs).name)} is off, so helpers cannot do this.` : esc(r.say[c] || '')}</p>${to ? `<p class="s46-would">${esc(D.presets[pv][0])} would set: ${LABEL[to]}${off ? ' (once it is on)' : ''}</p>` : ''}</div><div class="s46-fctl">${control}</div></div>`;
    }).join('');
    const bar = pv === null ? '' : `<div class="banner info"><div class="grow"><strong>${esc(D.presets[pv][0])} would change ${plural(w.length, 'line')}.</strong><p>${esc(D.presets[pv][1])} ${w.length ? 'The lines are marked below. Nothing is changed yet.' : 'Your rules are already like this.'}</p></div>${w.length ? `<button type="button" class="btn primary sm" data-preset-apply>Apply ${esc(D.presets[pv][0])}</button>` : ''}<button type="button" class="btn outline sm" data-preset-cancel>Cancel</button></div>`;
    return `<section class="card s46-pre"><div class="s46-sum"><h3>Your rules now</h3><span class="meta">${same >= 0 ? `The same as ${esc(D.presets[same][0])}.` : `How ${D.ws} is set today.`}</span><span class="grow"></span><span class="meta">Try a set of rules:</span>${D.presets.map((x, i) => `<button type="button" class="btn outline sm" aria-pressed="${pv === i}" data-preset="${i}" title="${esc(x[1])}">${esc(x[0])}</button>`).join('')}</div>${bar}</section>
      <section class="card s46-rules">${body}</section>`;
  }
  function pageC(tab) {
    const t = D.tabsC.find(x => x[0] === tab) || D.tabsC[0];
    crumb(t[1]);
    fromValues();
    const c = count();
    const tabs = D.tabsC.map(x => `<button type="button" role="tab" id="tab-${x[0]}" data-go="tab/${x[0]}" aria-selected="${x === t}" tabindex="${x === t ? 0 : -1}">${esc(x[1])}</button>`).join('');
    let body;
    if (t[0] === 'freedom') body = `<div class="row between"><h2>What may a helper do alone?</h2></div>${canCannot()}${rulesC()}
      ${t[2].map(aid => areaCard(area(aid), { skip: D.inRows, title: aid === 'freedom' ? 'More about asking' : 'More about finished work' })).join('')}${reviewDetails()}`;
    else if (t[0] === 'addons') {
      const rule = cur.features === 'alone' ? 'A helper may turn on an add-on it needs.' : cur.features === 'ask' ? 'A helper asks you before it turns an add-on on.' : 'Only you turn add-ons on.';
      body = `<div class="row between"><h2>Add-ons</h2><span class="meta">${countLine().replace(/^\d+ add-ons: /, '')}</span></div><p class="meta s46-explain">${esc(D.explain)}</p>
        <div class="banner info"><div class="grow"><strong>${rule}</strong><p>Usage is the exception: only you turn it on. Change the rule under <a href="#tab/freedom">What helpers may do</a>, line “Turn on add-ons”.</p></div></div>
        <section class="card">${addons.map(addonRow).join('')}</section>`;
    } else body = `<div class="row between"><h2>${esc(t[1])}</h2></div>${t[2].map(aid => areaCard(area(aid), { intro: true })).join('')}`;
    return `<header class="page-heading"><div><h1>Settings</h1><p class="muted">What your helpers may do in ${D.ws} without asking you. ${c.total} add-ons, ${c.on} on.</p></div></header>
      <div class="settings-layout"><div class="settings-tabs" role="tablist" aria-label="Settings sections">${tabs}</div><div class="panel-stack" role="tabpanel" aria-labelledby="tab-${t[0]}">${body}</div></div>`;
  }

  /* ---------- M: A's first screen + B's jobs as shortcuts + C's rules as one page (ORCH-4149) ---------- */
  function jobsM() {
    return `<section class="s46-jobs-m" aria-label="Shortcuts">${D.jobsM.map(j => {
      const done = j.addon ? isOn(j.addon) : j.done(v);
      return `<a class="card s46-jobm" href="${j.href}"><strong>${esc(j.title)}</strong><span class="meta">${esc(j.line)}</span><span class="s46-jobm-s">${done ? '<span class="chip success">On</span>' : '<span class="s46-jobm-go">Set this up →</span>'}</span></a>`;
    }).join('')}</section>`;
  }
  function homeM() {
    crumb('Settings');
    const c = count();
    const F = { all: () => true, on: a => isOn(a.id), off: a => ad[a.id] === 'off', none: a => ad[a.id] === 'none' };
    const L = { all: 'All add-ons', on: 'On', off: 'Off', none: 'Not added' };
    if (!F[ui.filter]) ui.filter = 'all';
    const pills = Object.keys(F).map(k => `<button type="button" class="chip${ui.filter === k ? ' active' : ''}" aria-pressed="${ui.filter === k}" data-filter="${k}">${L[k]} <span class="s46-n">${addons.filter(F[k]).length}</span></button>`).join('');
    const groups = D.groupsA.map(g => {
      const list = g[2].map(area).filter(F[ui.filter]), links = ui.filter === 'all' ? g[3].map(area) : [];
      if (!list.length && !links.length) return '';
      return `<section class="s46-group"><div class="s46-gh"><h2>${esc(g[0])}</h2><span class="meta">${esc(g[1])}</span></div>${list.length ? `<div class="s46-cards">${list.map(cardA).join('')}</div>` : ''}
        ${links.length ? `<div class="card s46-links">${links.map(a => `<a class="s46-link" href="${a.id === 'rules' ? '#rules' : '#f/' + a.id}"><strong>${esc(a.name)}</strong><span class="meta">${esc(a.id === 'about' ? 'Test version · you have the newest' : a.id === 'people' ? (v.pe_on ? 'On' : 'Only you work here') : a.id === 'rules' ? v.maydo : a.line)}</span><span class="s46-chev" aria-hidden="true">›</span></a>`).join('')}</div>` : ''}</section>`;
    }).join('');
    return `<header class="page-heading"><div><h1>Settings</h1><p class="muted">What ${D.ws} can do: ${c.total} add-ons, ${c.on} on.</p></div></header>
      ${jobsM()}${canCannot()}
      <div class="s46-tools"><div class="row" role="group" aria-label="Show">${pills}</div><p class="meta s46-explain">${esc(D.explain)}</p></div>
      ${groups}`;
  }
  function rulesM() {
    crumb('What helpers may do');
    fromValues();
    const more = { id: 'rules-more', name: 'More about asking and finished work', set: D.rulesMore, kind: 'core' };
    return `<nav class="breadcrumb" aria-label="You are here"><a href="#home">Settings</a><span aria-hidden="true">›</span><a href="#home">Your helper</a><span aria-hidden="true">›</span><span aria-current="page">What helpers may do</span></nav>
      <header class="page-heading"><div><h1>What helpers may do</h1><p class="muted">What your helpers may do in ${D.ws} without asking you.</p></div></header>
      ${rulesC()}${areaCard(more, { title: 'More about finished work' })}`;
  }

  /* ---------- routing and events ---------- */
  function render() {
    const h = location.hash.replace(/^#/, ''), [kind, id] = h.split('/');
    let html;
    if (draft === 'M') html = kind === 'rules' ? rulesM() : kind === 'f' && area(id) ? pageA(id) : homeM();
    else if (draft === 'A') html = kind === 'f' && area(id) ? pageA(id) : homeA();
    else if (draft === 'B') html = kind === 'job' && D.jobs.find(j => j.id === id) ? jobB(id) : kind === 'all' || kind === 'addons' ? allB(kind) : kind === 'basics' ? basicsB() : homeB();
    else html = pageC(kind === 'tab' ? id : 'freedom');
    root.innerHTML = html;
    if (draft === 'B' && kind === 'all') filterAll();
  }
  window.addEventListener('hashchange', () => { render(); if (!['#cannot', '#map'].includes(location.hash)) window.scrollTo(0, 0); });

  root.addEventListener('click', e => {
    const go = e.target.closest('[data-go]'); if (go) { location.hash = go.dataset.go; return; }
    const t = e.target.closest('[data-filter],[data-allf],[data-set][data-val],[data-cell],[data-act],[data-first],[data-edit],[data-add],[data-addon-on],[data-addon-off],[data-remove],[data-do-job],[data-undo-job],[data-preset],[data-preset-apply],[data-preset-cancel],[data-open]');
    if (!t) return;
    const d = t.dataset;
    if (d.filter) { ui.filter = d.filter; render(); }
    else if (d.allf) { ui.allf = d.allf; root.querySelectorAll('[data-allf]').forEach(b => { b.classList.toggle('active', b === t); b.setAttribute('aria-pressed', b === t); }); filterAll(); }
    else if (d.set && d.val !== undefined) { v[d.set] = d.val; render(); }
    else if (d.cell) { cur[d.cell] = d.val; toValues(d.cell); render(); }
    else if (d.act) { e.preventDefault(); const s = D.S[d.act]; dlg(s.n, `<p class="muted">${esc(s.d || s.n)}</p><p class="meta">This is a preview: “${esc(s.v)}” does nothing here.</p>`); }
    else if (d.first) { const a = area(d.first); dlg(a.first[0], `<p class="muted">${esc(a.first[1])}</p><p class="meta">This is a preview: the real button opens that page.</p>`); }
    else if (d.edit) {
      const s = D.S[d.edit], list = s.c === 'list';
      dlg(s.n, `<p class="muted">${esc(s.d)}</p>${list ? `<label class="field">One per line<textarea class="input" rows="${Math.max(3, v[s.id].length + 1)}">${esc(v[s.id].join('\n'))}</textarea></label>` : `<label class="field">${esc(s.n)}<input class="input" value="${esc(v[s.id])}"></label>`}`, 'Save', dd => { const f = dd.querySelector('.input'); v[s.id] = list ? f.value.split('\n').map(x => x.trim()).filter(Boolean) : f.value; render(); toast('Saved in this preview.'); });
    }
    else if (d.add) { const a = area(d.add); dlg(`Add ${a.name}?`, `<p class="muted">${esc(a.line)}</p><p><strong>Needs:</strong> ${esc(a.needs)}</p><p class="meta">It is added and turned on, and shows in the sidebar. Remove it again any time; your tickets stay.</p>`, `Add ${a.name}`, () => setAddon(a.id, true)); }
    else if (d.addonOn) setAddon(d.addonOn, true);
    else if (d.addonOff) setAddon(d.addonOff, false);
    else if (d.remove) { const a = area(d.remove); dlg(`Remove ${a.name}?`, `<p class="muted">${esc(a.name)} leaves the sidebar. Your tickets stay as they are. You can add it again any time.</p>`, `Remove ${a.name}`, () => { ad[a.id] = 'none'; ui.just[a.id] = false; render(); toast(`${a.name} removed in this preview.`); }); }
    else if (d.doJob) {
      const j = D.jobs.find(x => x.id === d.doJob), todo = j.steps.filter(s => stepState(s) === 'todo'), first = [];
      ui.snap[j.id] = { v: Object.assign({}, v), ad: Object.assign({}, ad) };
      todo.forEach(s => { if (s[0] === 'addon') { ad[s[1]] = onState(s[1]); first.push(s[1]); } else v[s[1]] = s[3]; });
      ui.done[j.id] = { n: todo.length, first }; render(); toast(`Set up in this preview. ${plural(todo.length, 'thing')} changed.`);
    }
    else if (d.undoJob) { const sn = ui.snap[d.undoJob]; Object.assign(v, sn.v); Object.assign(ad, sn.ad); delete ui.done[d.undoJob]; render(); toast('Put back.'); }
    else if (d.preset !== undefined) { ui.prev = ui.prev === +d.preset ? null : +d.preset; render(); }
    else if (d.presetCancel !== undefined) { ui.prev = null; render(); }
    else if (d.presetApply !== undefined) {
      const i = ui.prev, snap = Object.assign({}, cur), sv = Object.assign({}, v);
      realRows().forEach(r => { cur[r.id] = r.p[i]; toValues(r.id); }); ui.prev = null; render();
      toast(`${D.presets[i][0]} applied in this preview.`, () => { Object.assign(cur, snap); Object.assign(v, sv); render(); });
    }
    else if (d.open) { ui.open[d.open] = !ui.open[d.open]; render(); }
  });
  root.addEventListener('change', e => {
    const t = e.target, d = t.dataset;
    if (d.addon) setAddon(d.addon, t.checked);
    else if (d.set && t.matches('.switch')) { v[d.set] = t.checked; render(); }
    else if (d.set) { v[d.set] = t.value; render(); }
  });
  root.addEventListener('input', e => { if (e.target.dataset.q !== undefined) { ui.q = e.target.value; filterAll(); } });

  /* self-check for the builder: every setting has one group and a place in this draft, and the counts agree */
  const inArea = {}; D.A.forEach(a => a.set.forEach(id => { inArea[id] = (inArea[id] || 0) + 1; }));
  const pl = places();
  window.S46_CHECK = { noArea: Object.keys(D.S).filter(id => inArea[id] !== 1), noPlace: Object.keys(D.S).filter(id => !pl[id]), unknown: D.A.flatMap(a => a.set).filter(id => !D.S[id]), count: countLine() };

  render();
})();
