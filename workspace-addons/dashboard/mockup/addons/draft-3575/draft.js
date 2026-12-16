/* ORCH-3575 Marketplace drafts. One renderer, three ideas: body[data-draft=A|B|C].
   A = a catalogue of tiles with a side panel, B = one plain list inside Settings with rows that open in place,
   C = goal first ("What do you want orch to do?") with where it comes from as the strong element.
   Every screen has its own link (the hash): #browse, #a/<id>, #link, #link/reading, #link/card, #link/added, #update,
   #update/done, #own, #own/ticket, #own/ready, #own/on, #where. Nothing is saved or sent: switches only move in this page. */
(() => {
  const D = window.M3575, draft = document.body.dataset.draft, root = document.getElementById('m75');
  if (!D || !root || !'ABC'.includes(draft)) return;
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const ic = (n, cls) => `<svg class="ic${cls ? ' ' + cls : ''}" viewBox="0 0 24 24" aria-hidden="true">${D.icons[n] || D.icons.page}</svg>`;
  const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
  const all = D.addons.slice(), st = {};
  all.forEach(a => { st[a.id] = a.state; });
  const ui = { filter: 'all', q: '', upd: 'available', ownText: D.own.example, linkText: D.link.examples[0], read: {}, auto: false };
  const get = id => all.find(a => a.id === id);
  const toast = (m, undo) => { if (window.UI && UI.toast) UI.toast(m, undo); };
  const crumb = t => { const c = document.getElementById('current-section'); if (c) c.textContent = t; };
  const route = () => { const h = (location.hash.slice(1) || 'browse').split('/'); return { r: h[0], p: h[1] || '' }; };
  const go = h => { if (location.hash === h) render(); else location.hash = h; };
  const isOn = a => st[a.id] === 'on';
  const hasUpdate = a => a.id === D.update.id && ui.upd !== 'updated';
  const version = a => a.id === D.update.id && ui.upd === 'updated' ? D.update.to : a.version;

  /* ---------- where it comes from ---------- */
  const srcLong = a => a.tier === 'builtin' ? 'Built in' : a.tier === 'orch' ? 'From orch' : a.tier === 'own' ? 'Made in this workspace' : `From ${a.source}, not checked by orch`;
  const srcShort = a => a.tier === 'builtin' ? 'Built in' : a.tier === 'orch' ? 'From orch' : a.tier === 'own' ? 'Made here' : `From ${a.source}`;
  const TONE = { builtin: 'outline', orch: 'success', source: 'warning', own: 'info' };
  const srcChip = a => `<span class="chip ${TONE[a.tier]}">${esc(srcShort(a))}</span>`;
  function srcWhy(a) {
    if (a.tier === 'builtin') return 'Part of orch. It updates with orch. You can turn it off, but not remove it.';
    if (a.tier === 'orch') return 'Made and checked by orch: it matches orch’s official list.';
    if (a.tier === 'own') return `A helper wrote it in this workspace on ${a.ticket}. It lives in the workspace folder, so your team gets it too. Every computer gives its own yes.`;
    return `github.com/${a.source}/orch-addons · version ${version(a)}. orch read it without running it and keeps this exact version. Nobody at orch looked at it.`;
  }
  const trust = a => `<div class="m75-trust" data-tier="${a.tier}">${ic('shield')}<div><strong>${esc(srcLong(a))}</strong><p class="meta">${esc(srcWhy(a))}</p></div></div>`;
  const honest = a => a.tier === 'source' || a.tier === 'own' ? '<p class="meta m75-honest">An add-on is a program that runs as you on this computer. orch reads it before it runs and keeps this exact version, but it cannot fence it in.</p>' : '';
  const tags = a => (a.tag ? `<span class="chip outline">${esc(a.tag)}</span>` : '') + (hasUpdate(a) && st[a.id] !== 'none' ? '<span class="chip warning">Update</span>' : '');

  /* ---------- what it adds, what it may touch ---------- */
  function addsRows(a) {
    const x = a.adds, r = [];
    if (x.home) r.push(['home', 'A card on Home', x.home]);
    if (x.panel) r.push(['panel', 'A panel on tickets', x.panel]);
    if (x.flow) r.push(['flow', 'Steps for tickets', `Inside Working: ${x.flow.join(', then ')}`]);
    if (x.page) r.push(['page', 'A page in the menu', x.page]);
    if (x.commands) r.push(['cmd', plural(x.commands.length, 'command') + ' for you and helpers', x.commands.join(' · ')]);
    if (x.skill) r.push(['skill', 'A skill for helpers', x.skill]);
    return r;
  }
  const PERM = [['net', 'Internet addresses it talks to'], ['keys', 'Keys it asks for'], ['programs', 'Programs it runs'], ['reads', 'Folders it reads']];
  function permRows(a, withNew) {
    const up = withNew && a.id === D.update.id ? D.update.newPerms : {};
    return PERM.map(([k, label]) => {
      const now = (a.perms[k] || []).map(t => ({ t })), add = (up[k] || []).map(t => ({ t, isNew: true }));
      return now.length + add.length ? { k, label, items: now.concat(add) } : null;
    }).filter(Boolean);
  }
  const fact = (icon, title, body) => `<li>${ic(icon)}<span><strong>${esc(title)}</strong>${body}</span></li>`;
  const adds = a => `<ul class="m75-facts">${addsRows(a).map(r => fact(r[0], r[1], `<span class="meta">${esc(r[2])}</span>`)).join('')}</ul>`;
  function perms(a, withNew) {
    const rows = permRows(a, withNew);
    if (!rows.length) return '<p class="meta">Nothing outside orch: no internet address, no key, no other program.</p>';
    return `<ul class="m75-facts">${rows.map(r => fact(r.k, r.label, `<span class="m75-chips">${r.items.map(i => `<span class="chip ${i.isNew ? 'warning' : 'outline'}">${i.isNew ? 'New · ' : ''}${esc(i.t)}</span>`).join('')}</span>`)).join('')}</ul>`;
  }

  /* ---------- on, off, add ---------- */
  function ctl(a) {
    const s = st[a.id];
    if (s === 'ready') return `<button type="button" class="btn primary sm" data-on="${a.id}">Turn on</button>`;
    if (s === 'none') return a.tier === 'orch' ? `<button type="button" class="btn outline sm" data-add="${a.id}">Add</button>` : `<a class="btn outline sm" href="#a/${a.id}">Add</a>`;
    return `<label class="row m75-sw"><span class="meta toggle-word">${s === 'on' ? 'On' : 'Off'}</span><input type="checkbox" class="switch" aria-label="${esc(a.name)} on or off" data-sw="${a.id}"${s === 'on' ? ' checked' : ''}></label>`;
  }
  function readNote(a) {
    if (ui.read[a.id] === 'reading') return '<div class="banner slim" role="status"><span class="spinner" aria-hidden="true"></span><p class="grow">A helper reads the code and compares it with this card. About 2 minutes.</p></div>';
    if (ui.read[a.id] === 'done') return '<div class="banner slim success" role="status"><p class="grow"><strong>A helper read it.</strong> It does what this card says and nothing more. The report is on ORCH-30.</p></div>';
    return '';
  }
  /* the buttons of the add card; flow = where Add leads next */
  function actions(a, flow) {
    const s = st[a.id];
    if (s === 'none') {
      const read = a.tier === 'source' && !ui.read[a.id] ? `<button type="button" class="btn outline" data-read="${a.id}">Let a helper read it first</button>` : '';
      return `<button type="button" class="btn primary" data-add="${a.id}"${flow ? ` data-next="${flow}"` : ''}>Add</button>${read}`;
    }
    if (s === 'ready') return `<button type="button" class="btn primary" data-on="${a.id}">Turn on</button><a class="btn outline" href="#browse">Not now</a>`;
    const rm = a.tier === 'builtin' ? '' : `<button type="button" class="btn ghost" data-remove="${a.id}">Remove</button>`;
    return `${ctl(a)}<span class="grow"></span>${rm}`;
  }

  /* ---------- update with a new permission ---------- */
  function updateBlock(a) {
    if (a.id !== D.update.id || st[a.id] === 'none') return '';
    const u = D.update;
    if (ui.upd === 'updated') return `<div class="banner success m75-upd" role="status"><div class="grow"><strong>${esc(a.name)} is on version ${u.to} now</strong><p>Version ${u.from} is still on this computer.</p></div><button type="button" class="btn outline sm" data-upd="back">Go back to ${u.from}</button></div>`;
    return `<section class="banner attn m75-upd" aria-label="Update available"><div class="grow">
      <strong>Update available: version ${u.from} → ${u.to}</strong>${ui.upd === 'back' ? `<p>You went back to ${u.from}. The update waits until you want it.</p>` : ''}
      <ul class="m75-ul">${u.changes.map(c => `<li>${esc(c)}</li>`).join('')}</ul>
      <div class="m75-new"><span class="chip warning">New</span><span><strong>It wants to talk to ${esc(u.newPerms.net[0])}</strong><span class="meta">${esc(u.newWhy)} It did not ask for this before.</span></span></div>
      <p class="meta">Nothing updates by itself. Version ${u.from} stays on this computer, so going back is one click.</p>
      <div class="actions m75-actions"><button type="button" class="btn primary" data-upd="do">Update</button><button type="button" class="btn outline" data-upd="later">Not now</button></div>
    </div></section>`;
  }

  /* ---------- what an add-on shows on Home and on a ticket (Printer) ---------- */
  function homeCard(title, from) {
    const P = D.printer;
    return `<section class="card m75-home" aria-label="${esc(title)} card on Home"><header class="card-h"><h2>${esc(title)}</h2><span class="grow"></span><span class="meta">${esc(from)}</span></header>
      <div class="card-row"><span class="dot ok" aria-hidden="true"></span><div class="grow"><p><strong>${esc(P.state)}</strong> · ${esc(P.model)}</p><p class="meta">${esc(P.waiting)}</p></div></div>
      <div class="m75-ink">${P.ink.map(([n, v]) => `<div class="mon-meter"><div class="progress-text"><strong>${n}</strong><span>${v}%</span></div><div class="progress${v < 20 ? ' is-near' : ''}" role="progressbar" aria-label="${n} ink" aria-valuenow="${v}" aria-valuemin="0" aria-valuemax="100" data-value="${v}"><span></span></div></div>`).join('')}</div>
      <p class="eyebrow m75-sub">Last 5 printed</p>
      ${P.jobs.map(j => `<div class="card-row m75-job"><div class="grow"><p class="truncate">${esc(j[0])}</p><p class="meta truncate">${esc(j[1])} · ${esc(j[2])}</p></div><time>${esc(j[3])}</time></div>`).join('')}
    </section>`;
  }
  function ticketPanel() {
    const T = D.printer.ticket;
    return `<div class="m75-ticket"><p class="meta"><span class="key">${T.key}</span> · <span class="pill working">Working</span></p><h3>${esc(T.title)}</h3>
      <div class="m75-steps" aria-label="Steps inside Working"><span class="meta">Steps from Printer:</span><span class="chip active">Printing</span><span class="chip outline">Posted</span></div>
      <section class="card" aria-label="Printer panel on the ticket"><header class="card-h"><h2>Printed for this ticket</h2><span class="grow"></span><span class="meta">Printer</span></header>
      ${T.printed.map(p => `<div class="card-row"><div class="grow"><p>${esc(p[0])}</p><p class="meta">${esc(p[1])}</p></div></div>`).join('')}
      <div class="card-row"><span class="grow meta">Printer is ready.</span><button type="button" class="btn outline sm" data-toast="Printing flyer-fr-v3.pdf again">Print again</button></div></section></div>`;
  }
  const where = () => `<div class="m75-where"><figure class="m75-frame"><figcaption class="eyebrow">On Home</figcaption>${homeCard('Printer', 'Printer · from acme')}</figure><figure class="m75-frame"><figcaption class="eyebrow">On a ticket</figcaption>${ticketPanel()}</figure></div>`;
  const whereIntro = '<p class="muted m75-read">An add-on can put a card on Home, a panel on tickets and steps inside Working. orch draws them itself, so they look like the rest of the page. This is what Printer adds.</p>';

  /* ---------- the add card (the same facts in every draft) ---------- */
  function card(a, flow) {
    return `${trust(a)}<h3 class="m75-h">What it adds</h3>${adds(a)}<h3 class="m75-h">What it may touch</h3>${perms(a)}${honest(a)}${readNote(a)}<div class="actions m75-actions">${actions(a, flow)}</div>`;
  }

  /* ---------- flow: add from a link ---------- */
  const LSTEPS = ['Paste the link', 'orch reads it', 'You decide'];
  const stepper = (list, at) => `<ol class="stepper m75-stepper" aria-label="Steps">${list.map((s, i) => `<li${i === at ? ' aria-current="step"' : ''}><span class="phase${i < at ? ' done' : i === at ? ' current' : ''}">${i < at ? '✓' : i + 1}</span>${s}</li>`).join('')}</ol>`;
  function linkBody(step) {
    const F = D.link.found;
    if (step === 'reading') return `<ol class="run-steps" role="status"><li class="run-step is-done"><span class="run-ic is-done" aria-hidden="true">✓</span><span>Fetched ${esc(F.where)} with your own git sign-in</span></li><li class="run-step is-now"><span class="run-ic" aria-hidden="true"><span class="spinner"></span></span><span>Reading what it says it does<span class="meta run-sub">Nothing from it is run.</span></span></li><li class="run-step"><span class="run-ic is-todo" aria-hidden="true"></span><span>Showing you the card</span></li></ol>`;
    if (step === 'card') {
      const a = get('rooms');
      return `<p class="muted">Found 2 add-ons in <strong>${esc(F.title)}</strong> (${esc(F.where)}).</p>
        <div class="card m75-found"><div class="card-row"><span class="m75-ic">${ic('printer')}</span><div class="grow"><p><strong>Printer</strong></p><p class="meta">You already have it.</p></div><span class="chip success">On</span></div></div>
        <div class="card pad m75-addcard"><div class="m75-top"><span class="m75-ic">${ic(a.id)}</span><div class="grow"><h3>${esc(a.name)}</h3><p class="meta">${esc(a.line)}</p></div></div>${card(a, '#link/added')}</div>`;
    }
    if (step === 'added') return `<div class="banner success" role="status"><div class="grow"><strong>Room booking is added and on</strong><p>${esc(F.title)} stays in your sources, so its other add-ons show in the list.</p></div></div>
      <ul class="done-list"><li>${ic('home')}<span>Home has a new card: Rooms today</span></li><li>${ic('panel')}<span>Tickets can show the room booked for them</span></li><li>${ic('cmd')}<span>You and helpers have 3 new commands</span></li></ul>
      <div class="actions m75-actions"><a class="btn primary" href="#browse">Done</a><a class="btn outline" href="#where">See what an add-on adds</a></div>`;
    return `<label class="field">Git link<input class="input" type="url" data-link value="${esc(ui.linkText)}" placeholder="https://github.com/…"></label>
      <p class="meta">GitHub or your company’s git. orch fetches it with your own git sign-in, so private places work and orch never holds a password.</p>
      <div class="m75-chips"><span class="meta">Try:</span>${D.link.examples.map(e => `<button type="button" class="btn ghost sm" data-fill="${esc(e)}">${esc(e.replace('https://', ''))}</button>`).join('')}</div>
      <div class="actions m75-actions"><button type="button" class="btn primary" data-link-read>Read it</button></div>`;
  }
  const linkAt = step => step === 'reading' ? 1 : step === 'card' || step === 'added' ? 2 : 0;

  /* ---------- flow: make your own ---------- */
  function ownBody(step) {
    const O = D.own, M = D.made;
    if (step === 'ticket') return `<div class="banner success slim" role="status"><p class="grow"><strong>Ticket made:</strong> ${O.ticket.key} ${esc(O.ticket.title)}</p><button type="button" class="btn outline sm" data-toast="Opens ${O.ticket.key}">Open the ticket</button></div>
      <ol class="run-steps">${O.steps.map((s, i) => `<li class="run-step${i < 2 ? ' is-done' : i === 2 ? ' is-now' : ''}"><span class="run-ic${i < 2 ? ' is-done' : i > 2 ? ' is-todo' : ''}" aria-hidden="true">${i < 2 ? '✓' : i === 2 ? '<span class="spinner"></span>' : ''}</span><span>${esc(s)}</span></li>`).join('')}</ol>
      <p class="meta">You do not have to wait here. When the helper is done, a card shows up on Home and in Review.</p>
      <div class="actions m75-actions"><a class="btn outline" href="#own/ready">Preview: show the card when it is ready</a></div>`;
    if (step === 'ready') return `<div class="card pad m75-addcard"><div class="m75-top"><span class="m75-ic">${ic(M.id)}</span><div class="grow"><h3>${esc(M.name)} <span class="chip info">Ready to turn on</span></h3><p class="meta">${esc(M.line)}</p></div></div>
      <p class="meta">The helper tried every command on ${O.ticket.key}: all 3 answered.</p>${card(M)}</div>`;
    if (step === 'on') return `<div class="banner success" role="status"><div class="grow"><strong>${esc(M.name)} is on</strong><p>Its card is on Home now. Your team gets it with the workspace; every computer gives its own yes.</p></div><a class="btn outline sm" href="#browse">Done</a></div>
      <figure class="m75-frame"><figcaption class="eyebrow">On Home</figcaption>${homeCard(M.name, 'Ink watch · made here')}</figure>`;
    return `<label class="field">What should it do?<textarea class="input" rows="4" data-own>${esc(ui.ownText)}</textarea></label>
      <p class="meta">A helper builds it in this workspace on a ticket, from a skill or a tool you already have. You turn it on when it is ready.</p>
      <div class="actions m75-actions"><button type="button" class="btn primary" data-own-make>Make it</button></div>`;
  }

  /* ---------- lists ---------- */
  const match = a => { const q = ui.q.trim().toLowerCase(); return !q || (a.name + ' ' + a.line + ' ' + srcShort(a) + ' ' + ((D.goals.find(g => g.id === a.goal) || {}).words || '')).toLowerCase().includes(q); };
  const shown = () => all.filter(a => (ui.filter === 'all' || a.tier === ui.filter || (ui.filter === 'on' && st[a.id] === 'on') || (ui.filter === 'none' && st[a.id] === 'none')) && match(a));
  const countLine = () => `${all.length} add-ons · ${all.filter(isOn).length} on${ui.upd !== 'updated' ? ' · 1 update' : ''}`;
  const find = ph => `<label class="m75-find"><span class="sr-only">Find an add-on</span><input class="input" type="search" data-q value="${esc(ui.q)}" placeholder="${esc(ph)}"></label>`;
  const seg = opts => `<div class="segmented m75-seg" role="group" aria-label="Show">${opts.map(([id, label]) => `<button type="button" class="btn" aria-pressed="${ui.filter === id}" data-filter="${id}">${esc(label)}</button>`).join('')}</div>`;
  const notices = () => {
    const p = get(D.update.id), m = get(D.made.id);
    return (ui.upd === 'available' && st[p.id] !== 'none' ? `<div class="banner attn slim" role="status"><p class="grow"><strong>Printer has an update.</strong> It asks for one new thing.</p><a class="btn outline sm" href="#update">See the update</a></div>` : '') +
      (m && st[m.id] === 'ready' ? `<div class="banner info slim" role="status"><p class="grow"><strong>${esc(m.name)} is ready to turn on.</strong> A helper made it here.</p><a class="btn outline sm" href="#own/ready">Look at it</a></div>` : '');
  };
  const none = () => `<section class="card page-empty"><h2>No add-on does “${esc(ui.q)}” yet</h2><p>A helper can make it for this workspace, or you add one from a link.</p><div class="row m75-wrap"><button type="button" class="btn primary" data-own-from-q>Make it</button><a class="btn outline" href="#link">Add from a link</a></div></section>`;

  /* ================= A: catalogue of tiles, side panel ================= */
  function tileA(a) {
    return `<div class="addon-tile m75-tile${st[a.id] === 'none' ? ' is-off' : ''}"><span class="addon-tile-ic">${ic(a.id)}</span>
      <div class="addon-tile-text"><a class="m75-tile-a" href="#a/${a.id}"><strong>${esc(a.name)}</strong></a><span class="meta">${esc(a.line)}</span></div>
      <div class="m75-tile-f">${srcChip(a)}${tags(a)}<span class="grow"></span>${ctl(a)}</div></div>`;
  }
  function browseA() {
    const list = shown();
    const groups = D.tiers.map(t => { const g = list.filter(a => a.tier === t.id); return g.length ? `<section class="addon-group" aria-label="${esc(t.name)}"><div class="m75-gh"><h2>${esc(t.name)}</h2><span class="meta">${esc(t.line)}</span></div><div class="addon-tiles">${g.map(tileA).join('')}</div></section>` : ''; }).join('');
    return `<header class="page-heading"><div><h1>Marketplace</h1><p>${countLine()}</p></div><div class="page-heading-actions"><a class="btn outline sm" href="#link">${ic('link')}Add from a link</a><a class="btn outline sm" href="#own">${ic('make')}Make your own</a></div></header>
      ${notices()}
      <div class="m75-tools">${find('Find an add-on')}${seg([['all', 'All'], ['builtin', 'Built in'], ['orch', 'From orch'], ['source', 'Your sources'], ['own', 'Made here']])}</div>
      ${groups || none()}
      <a class="card m75-teaser" href="#where"><span class="addon-tile-ic">${ic('eye')}</span><span class="grow"><strong>What can an add-on add?</strong><span class="meta">See the card Printer puts on Home and its panel on a ticket.</span></span></a>`;
  }
  function sheetA(a) {
    return `<dialog class="sheet m75-sheet" aria-label="${esc(a.name)}"><div class="sheet-h"><div class="m75-top"><span class="m75-ic">${ic(a.id)}</span><h2>${esc(a.name)}</h2>${tags(a)}</div></div>
      <p class="muted">${esc(a.line)}</p>${a.why ? `<p class="meta">${esc(a.why)}</p>` : ''}
      ${updateBlock(a)}${trust(a)}<h3 class="m75-h">What it adds</h3>${adds(a)}<h3 class="m75-h">What it may touch</h3>${perms(a)}${honest(a)}${readNote(a)}
      ${a.id === 'printer' ? '<p><a href="#where">See its card on Home and its panel on a ticket →</a></p>' : ''}
      <div class="sheet-actions">${actions(a)}</div></dialog>`;
  }
  const dialogA = (title, body, steps) => `<dialog class="dialog dialog-read m75-dialog" aria-label="${esc(title)}"><div class="sheet-h"><h2>${esc(title)}</h2></div>${steps || ''}${body}</dialog>`;
  function renderA(r, p) {
    crumb('Marketplace');
    if (r === 'where') return `<a class="page-back" href="#browse">${ic('back')}<span>Back to Marketplace</span></a><header class="page-heading"><div><h1>What an add-on adds</h1></div></header>${whereIntro}${where()}`;
    let over = '';
    if (r === 'a' && get(p)) over = sheetA(get(p));
    if (r === 'update') over = sheetA(get(D.update.id));
    if (r === 'link') over = dialogA(p === 'added' ? 'Added' : 'Add from a link', linkBody(p), p === 'added' ? '' : stepper(LSTEPS, linkAt(p)));
    if (r === 'own') over = dialogA(p === 'ready' ? 'Ready to turn on' : p === 'on' ? 'Turned on' : 'Make your own', ownBody(p));
    return browseA() + over;
  }

  /* ================= B: one plain list inside Settings ================= */
  const RAIL = ['Add-ons', 'What helpers may do', 'Limits', 'Safety rules', 'Your helper', 'Working copies', 'People', 'Relay', 'Sign-in', 'This workspace', 'About & updates'];
  function rowB(a, open) {
    const body = open ? `<div class="m75-row-b" id="open-row">${updateBlock(a)}<div class="m75-two"><div><h3 class="m75-h">What it adds</h3>${adds(a)}</div><div><h3 class="m75-h">What it may touch</h3>${perms(a)}${trust(a)}</div></div>${honest(a)}${readNote(a)}
      ${st[a.id] === 'none' || st[a.id] === 'ready' ? `<div class="actions m75-actions">${actions(a)}</div>` : a.tier === 'builtin' ? '' : `<div class="actions m75-actions"><button type="button" class="btn ghost sm" data-remove="${a.id}">Remove ${esc(a.name)}</button></div>`}
      ${a.id === 'printer' && st[a.id] !== 'none' ? `<h3 class="m75-h" id="where">Where it shows up</h3>${where()}` : ''}</div>` : '';
    return `<div class="m75-row${open ? ' is-open' : ''}" data-row="${a.id}"><div class="m75-row-h"><a class="m75-row-a" href="${open ? '#browse' : '#a/' + a.id}" aria-expanded="${open}"><span class="chev" aria-hidden="true"></span><span class="grow"><span class="m75-row-n"><strong>${esc(a.name)}</strong>${tags(a)}</span><span class="meta">${esc(a.line)}</span></span></a>${ctl(a)}</div>${body}</div>`;
  }
  function moreB(id, icon, title, line, open, body) {
    return `<div class="m75-row${open ? ' is-open' : ''}" data-row="${id}"><div class="m75-row-h"><a class="m75-row-a" href="${open ? '#browse' : '#' + id}" aria-expanded="${open}"><span class="chev" aria-hidden="true"></span><span class="grow"><span class="m75-row-n">${ic(icon)}<strong>${title}</strong></span><span class="meta">${line}</span></span></a></div>${open ? `<div class="m75-row-b" id="open-row">${body}</div>` : ''}</div>`;
  }
  function renderB(r, p) {
    crumb('Add-ons');
    const openId = r === 'a' ? p : r === 'update' || r === 'where' ? D.update.id : r === 'own' && (p === 'ready' || p === 'on') ? '' : '';
    const list = shown();
    const groups = D.tiers.map(t => {
      const g = list.filter(a => a.tier === t.id);
      const src = t.id === 'source' ? ' <span class="meta">Acme office add-ons · github.com/acme/orch-addons · not checked by orch</span>' : `<span class="meta">${esc(t.line)}</span>`;
      return g.length ? `<section class="card" aria-label="${esc(t.name)}"><header class="card-h m75-ch"><h3>${esc(t.name)}</h3>${src}</header>${g.map(a => rowB(a, a.id === openId)).join('')}</section>` : '';
    }).join('');
    const more = `<section class="card" aria-label="Get more"><header class="card-h m75-ch"><h3>Get more</h3><span class="meta">From a place you trust, or made for this workspace.</span></header>
      ${moreB('link', 'link', 'Add from a link', 'Paste a git link from GitHub or your company’s git.', r === 'link', (p === 'added' ? '' : stepper(LSTEPS, linkAt(p))) + linkBody(p))}
      ${moreB('own', 'make', 'Make your own', 'Say what it should do. A helper builds it here.', r === 'own', ownBody(p))}</section>`;
    return `<div class="settings stack settings-wide" data-page="addons"><header class="page-heading"><div><h1>Settings</h1><p>What Pilatus can do: ${countLine()}.</p></div></header>
      <div class="settings-layout set-layout"><nav class="tabs settings-nav set-rail" aria-label="Settings">${RAIL.map((t, i) => `<a href="#browse"${i ? '' : ' aria-current="page"'}>${esc(t)}</a>`).join('')}</nav>
      <div class="settings-content"><h2 class="set-page-h">Add-ons</h2>${notices()}
      <div class="m75-tools">${find('Find an add-on')}${seg([['all', 'All'], ['on', 'On'], ['none', 'Not added']])}</div>
      ${groups || none()}${more}</div></div></div>`;
  }

  /* ================= C: goal first, where it comes from as the strong element ================= */
  const KEY = [['builtin', 'Part of orch'], ['orch', 'From orch, checked'], ['source', 'From acme, not checked by orch'], ['own', 'Made in this workspace']];
  function rowC(a) {
    return `<div class="m75-g" data-tier="${a.tier}"><span class="m75-ic">${ic(a.id)}</span><a class="m75-g-a grow" href="#a/${a.id}"><span class="m75-row-n"><strong>${esc(a.name)}</strong>${tags(a)}</span><span class="meta">${esc(a.line)}</span><span class="m75-from">${ic('shield')}${esc(srcLong(a))}</span></a>${ctl(a)}</div>`;
  }
  function browseC() {
    const list = shown();
    const goals = D.goals.map(g => { const l = list.filter(a => a.goal === g.id); return l.length ? `<section class="card m75-goal" aria-label="${esc(g.name)}"><header class="card-h"><h2>${esc(g.name)}</h2><span class="grow"></span><span class="meta">${l.filter(isOn).length} of ${l.length} on</span></header>${l.map(rowC).join('')}</section>` : ''; }).join('');
    return `<header class="m75-hero"><h1>What do you want orch to do?</h1>
      <label class="m75-find m75-ask"><span class="sr-only">What do you want orch to do?</span><input class="input" type="search" data-q value="${esc(ui.q)}" placeholder="For example: print a file, back up my tickets, answer from my phone"></label>
      <div class="m75-key" role="group" aria-label="Where add-ons come from"><button type="button" class="btn ghost sm" aria-pressed="${ui.filter === 'all'}" data-filter="all">Everything</button>${KEY.map(([t, l]) => `<button type="button" class="btn ghost sm m75-key-b" data-tier="${t}" aria-pressed="${ui.filter === t}" data-filter="${t}"><span class="m75-bar" aria-hidden="true"></span>${l}</button>`).join('')}</div></header>
      ${notices()}
      ${goals ? `<div class="m75-goals">${goals}</div>` : none()}
      <div class="m75-ways"><a class="card m75-teaser" href="#own">${ic('make')}<span class="grow"><strong>Nothing fits? Make your own</strong><span class="meta">Say what it should do. A helper builds it here.</span></span></a>
      <a class="card m75-teaser" href="#link">${ic('link')}<span class="grow"><strong>I have a link</strong><span class="meta">Add from GitHub or your company’s git.</span></span></a>
      <a class="card m75-teaser" href="#where">${ic('eye')}<span class="grow"><strong>What can an add-on add?</strong><span class="meta">A card on Home, a panel on tickets.</span></span></a></div>`;
  }
  /* how far orch vouches for it: three plain checks */
  function vouch(a) {
    const rows = [['orch read it before it runs', true], ['Kept at one exact version', true], ['Checked by orch', a.tier === 'builtin' || a.tier === 'orch'], ['Runs apart from orch’s own parts', a.tier === 'source']];
    if (a.tier === 'own') rows[3] = ['Written here by your helper', true];
    if (a.tier === 'builtin' || a.tier === 'orch') rows.pop();
    return `<div class="m75-band" data-tier="${a.tier}"><div class="m75-band-h">${ic('shield')}<div><strong>${esc(srcLong(a))}</strong><p>${esc(srcWhy(a))}</p></div></div><ul class="m75-vouch">${rows.map(([t, ok]) => `<li class="${ok ? 'is-yes' : 'is-no'}"><span aria-hidden="true">${ok ? '✓' : '✕'}</span>${esc(t)}${ok ? '' : ': no'}</li>`).join('')}</ul></div>`;
  }
  function compareC(a) {
    const u = D.update;
    if (ui.upd === 'updated') return updateBlock(a);
    const col = (title, sub, withNew) => `<div class="card pad"><p class="eyebrow">${title}</p><h3>${sub}</h3>${perms(a, withNew)}</div>`;
    return `<section class="m75-cmp" aria-label="Update available"><div class="banner attn"><div class="grow"><strong>Update available: version ${u.from} → ${u.to}</strong>${ui.upd === 'back' ? `<p>You went back to ${u.from}. The update waits until you want it.</p>` : ''}<ul class="m75-ul">${u.changes.map(c => `<li>${esc(c)}</li>`).join('')}</ul></div></div>
      <div class="m75-two">${col('Now', `Version ${u.from} may touch`, false)}${col('After the update', `Version ${u.to} may touch`, true)}</div>
      <div class="m75-new"><span class="chip warning">New</span><span><strong>It wants to talk to ${esc(u.newPerms.net[0])}</strong><span class="meta">${esc(u.newWhy)} It did not ask for this before.</span></span></div>
      <p class="meta">Nothing updates by itself. Version ${u.from} stays on this computer, so going back is one click.</p>
      <div class="actions m75-actions"><button type="button" class="btn primary" data-upd="do">Update</button><button type="button" class="btn outline" data-upd="later">Not now</button></div></section>`;
  }
  function detailC(a, upd) {
    const showUpd = a.id === D.update.id && st[a.id] !== 'none';
    return `<a class="page-back" href="#browse">${ic('back')}<span>Back</span></a>
      <header class="page-heading"><div class="m75-top"><span class="m75-ic m75-ic-lg">${ic(a.id)}</span><div><h1>${esc(a.name)} ${tags(a)}</h1><p>${esc(a.line)}</p></div></div></header>
      ${vouch(a)}${showUpd ? (upd ? compareC(a) : (ui.upd === 'updated' ? updateBlock(a) : notices())) : ''}
      <div class="m75-two m75-detail"><section class="card pad"><h2 class="m75-h">What you get</h2>${adds(a)}${a.why ? `<p class="meta">${esc(a.why)}</p>` : ''}</section>
      <section class="card pad"><h2 class="m75-h">What it may touch</h2>${perms(a)}${honest(a)}${readNote(a)}<div class="actions m75-actions">${actions(a)}</div></section></div>
      ${a.id === 'printer' ? `<h2 class="m75-h">Where it shows up</h2>${where()}` : ''}`;
  }
  const flowC = (title, lead, steps, body) => `<a class="page-back" href="#browse">${ic('back')}<span>Back</span></a><div class="m75-flow"><header class="page-heading"><div><h1>${title}</h1>${lead ? `<p>${lead}</p>` : ''}</div></header>${steps || ''}${body}</div>`;
  function renderC(r, p) {
    crumb('Marketplace');
    if (r === 'a' && get(p)) return detailC(get(p));
    if (r === 'update') return detailC(get(D.update.id), true);
    if (r === 'where') return `<a class="page-back" href="#browse">${ic('back')}<span>Back</span></a><header class="page-heading"><div><h1>What an add-on adds</h1></div></header>${whereIntro}${where()}`;
    if (r === 'link') return flowC(p === 'added' ? 'Added' : 'Add from a link', p ? '' : 'From GitHub or your company’s git. You see what it does before anything runs.', p === 'added' ? '' : stepper(LSTEPS, linkAt(p)), linkBody(p));
    if (r === 'own') return flowC(p === 'ready' ? 'Ready to turn on' : p === 'on' ? 'Turned on' : 'Make your own', p ? '' : 'Nothing fits what you want? Say it in your own words.', '', ownBody(p));
    return browseC();
  }

  /* ---------- draw ---------- */
  function sync(r, p) {
    if (r === 'link' && p === 'added') st.rooms = 'on';
    if (r === 'update' && p === 'done') ui.upd = 'updated';
    if (r === 'own' && (p === 'ready' || p === 'on')) { if (!get(D.made.id)) { all.push(D.made); st[D.made.id] = 'ready'; } if (p === 'on') st[D.made.id] = 'on'; }
  }
  function render() {
    const { r, p } = route();
    sync(r, p);
    root.innerHTML = draft === 'A' ? renderA(r, p) : draft === 'B' ? renderB(r, p) : renderC(r, p);
    root.querySelectorAll('.progress[data-value]').forEach(b => b.style.setProperty('--value', b.dataset.value + '%'));
    const d = root.querySelector('dialog');
    if (d) { d.showModal(); d.addEventListener('close', () => { if (d.isConnected) go('#browse'); }); d.addEventListener('click', e => { if (e.target === d) d.close(); }); }
    const open = document.getElementById(r === 'where' && draft === 'B' ? 'where' : 'open-row');
    if (open && draft === 'B' && r !== 'browse') open.scrollIntoView({ block: r === 'where' ? 'start' : 'nearest' });
    else if (!d) window.scrollTo(0, 0);
  }
  const keep = fn => { const y = window.scrollY, sh = root.querySelector('dialog'), sy = sh ? sh.scrollTop : 0; fn(); const n = root.querySelector('dialog'); if (n) n.scrollTop = sy; window.scrollTo(0, y); };

  root.addEventListener('click', e => {
    const b = e.target.closest('button, a.btn');
    if (!b) return;
    const d = b.dataset;
    if ('close' in d) return go('#browse');
    if (d.toast) return toast(d.toast);
    if (d.filter) { ui.filter = d.filter; return keep(render); }
    if (d.fill) { ui.linkText = d.fill; return keep(render); }
    if ('linkRead' in d) { ui.auto = true; go('#link/reading'); return setTimeout(() => { if (ui.auto && route().p === 'reading') go('#link/card'); }, 1600); }
    if ('ownMake' in d) return go('#own/ticket');
    if ('ownFromQ' in d) { ui.ownText = `Make me an add-on that can: ${ui.q.trim()}.`; ui.q = ''; return go('#own'); }
    if (d.read) { ui.read[d.read] = 'reading'; keep(render); return setTimeout(() => { ui.read[d.read] = 'done'; keep(render); }, 1800); }
    if (d.upd) {
      const u = D.update;
      if (d.upd === 'do') { ui.upd = 'updated'; toast(`Printer updated to ${u.to}`); return keep(render); }
      if (d.upd === 'back') { ui.upd = 'back'; toast(`Printer is back on ${u.from}`); return keep(render); }
      return go('#browse');
    }
    if (d.add) {
      const a = get(d.add); st[a.id] = 'on';
      if (d.next) return go(d.next);
      toast(`${a.name} is added and on`, () => { st[a.id] = 'none'; keep(render); });
      return keep(render);
    }
    if (d.on) { const a = get(d.on); st[a.id] = 'on'; if (a.id === D.made.id) return go('#own/on'); toast(`${a.name} is on`); return keep(render); }
    if (d.remove) { const a = get(d.remove), was = st[a.id]; st[a.id] = 'none'; toast(`${a.name} removed`, () => { st[a.id] = was; keep(render); }); return go('#browse'); }
  });
  root.addEventListener('change', e => {
    const s = e.target.closest('input[data-sw]');
    if (!s) return;
    const a = get(s.dataset.sw); st[a.id] = s.checked ? 'on' : 'off';
    toast(`${a.name} is ${s.checked ? 'on' : 'off'}`);
    keep(render);
  });
  root.addEventListener('input', e => {
    const t = e.target;
    if (t.matches('[data-own]')) ui.ownText = t.value;
    else if (t.matches('[data-link]')) ui.linkText = t.value;
    else if (t.matches('[data-q]')) { ui.q = t.value; const at = t.selectionStart; keep(render); const n = root.querySelector('[data-q]'); if (n) { n.focus(); try { n.setSelectionRange(at, at); } catch (_) { /* search inputs may refuse */ } } }
  });
  window.addEventListener('hashchange', render);
  render();
})();
