/* ORCH-3440 drafts: the relay admin page at scale (100 workspaces, 10,000 people, 300 phones).
   Static: draft.html#<id> draws one draft with generated data; nothing is sent anywhere. Uses the relay's own
   stylesheet (tokens + relay/web/style.css) and the master widgets (data-table, list-tools, segmented, stat tiles). */
'use strict';
const $ = s => document.querySelector(s);
function el(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') n.className = v; else if (k === 'html') n.innerHTML = v; else n.setAttribute(k, v === true ? '' : v);
  }
  for (const c of kids.flat(Infinity)) if (c !== null && c !== undefined && c !== false) n.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return n;
}
const ic = (k, s = 16) => el('span', { class: 'ic', 'aria-hidden': 'true', html: window.icon ? window.icon(k, s) : '' });
const fmt = n => n.toLocaleString('en-US');

// ---------- data (same shape and names as the harness scenario s7) ----------
const TEAMS = ['Sales', 'Marketing', 'Finance', 'Engineering', 'Support', 'Operations', 'Legal and HR', 'Research'];
const JOBS = ['Offers DACH', 'Key accounts', 'Newsletter', 'Website', 'Monthly close', 'Payroll', 'Mobile app', 'Backend', 'Tickets EU', 'Onboarding', 'Contracts', 'Lab notes', 'Events', 'Invoices', 'Data team', 'Partners', 'Pricing', 'Social media', 'Recruiting', 'Reports'];
const FIRST = ['Anna', 'Ben', 'Clara', 'David', 'Elena', 'Felix', 'Greta', 'Hannah', 'Ivan', 'Julia', 'Karl', 'Lena', 'Marco', 'Nina', 'Oscar', 'Paula', 'Quentin', 'Rosa', 'Simon', 'Tina', 'Urs', 'Vera', 'Walter', 'Yara', 'Zoe', 'Luca', 'Mia', 'Noah', 'Sofia', 'Leon', 'Emma', 'Jonas', 'Lea', 'Finn', 'Laura', 'Elias', 'Sara', 'Nico', 'Lara', 'Tim', 'Jana', 'Matteo', 'Alina', 'Samuel', 'Nora', 'Fabio', 'Livia', 'Andrin', 'Selina', 'Reto'];
const LAST = ['Meier', 'Müller', 'Schmid', 'Keller', 'Weber', 'Huber', 'Schneider', 'Steiner', 'Fischer', 'Gerber', 'Brunner', 'Baumann', 'Frei', 'Zimmermann', 'Moser', 'Widmer', 'Wyss', 'Graf', 'Roth', 'Suter', 'Bachmann', 'Kaufmann', 'Bühler', 'Lüthi', 'Marti', 'Hofmann', 'Lehmann', 'Studer', 'Kunz', 'Bosshard', 'Odermatt', 'Arnold', 'Wenger', 'Hess', 'Kälin', 'Bieri', 'Egli', 'Ammann', 'Imhof', 'Vogel', 'Ziegler', 'Rüegg', 'Sutter', 'Thalmann', 'Ott', 'Hauser', 'Frey', 'Koch', 'Fuchs', 'Berger'];
const WS = Array.from({ length: 100 }, (_, i) => {
  const team = TEAMS[Math.min(Math.floor(i / 12), 7)];
  const off = i % 4 === 0 ? (i * 7) % 90 + 1 : 0, never = i >= 97;
  return {
    i, name: `${team} · ${JOBS[i % 20]} ${Math.floor(i / 20) + 1}`, group: team,
    state: never ? 'never' : off ? 'offline' : 'online', seen: never ? '' : off ? (off < 24 ? off + ' h ago' : Math.round(off / 24) + ' d ago') : 'now',
    version: i % 9 === 0 ? '0.1.8' : '0.2.0', outdated: i % 9 === 0, dash: i % 3 !== 0,
    waiting: (i % 5 === 1 || i % 6 === 3) ? (i * 13) % 40 + 1 : 0, phones: (i * 7) % 11, people: 100 + (i * 37) % 180,
  };
}).sort((a, b) => a.name.localeCompare(b.name));
const wsByI = Object.fromEntries(WS.map(w => [w.i, w]));
const PEOPLE = Array.from({ length: 10000 }, (_, k) => {
  const name = `${FIRST[k % 50]} ${LAST[Math.floor(k / 50) % 50]}${k >= 2500 ? ' ' + (Math.floor(k / 2500) + 1) : ''}`;
  return { name, email: name.toLowerCase().replace(/ /g, '.').replace(/ü/g, 'ue').replace(/ä/g, 'ae').replace(/ö/g, 'oe') + '@example.com',
    setUp: k % 3 !== 0, ws: Array.from({ length: k % 3 + 1 }, (_, j) => wsByI[(k * 7 + j * 29) % 100]), owner: k % 3 === 0, phones: k % 5 === 0 ? 1 : 0 };
}).sort((a, b) => a.name.localeCompare(b.name));
const KINDS = ['iPhone', 'iPad', 'Browser', 'iPhone', 'Work phone'];
const PHONES = Array.from({ length: 300 }, (_, k) => {
  const person = k % 5 ? PEOPLE[(k * 31) % PEOPLE.length] : null;
  const ws = [...new Set(Array.from({ length: k % 4 + 1 }, (_, j) => (k * 3 + j * 17) % 100))].map(i => wsByI[i]);
  const state = k % 2 === 0 ? 'online' : k % 3 === 0 ? 'seen' : 'unpaired';
  return { name: `${(person ? person.name.split(' ')[0] : FIRST[k % 50])}'s ${KINDS[k % 5]}`, kind: KINDS[k % 5] === 'Browser' ? 'Browser' : 'Phone', person, ws, state,
    seen: state === 'online' ? 'Online' : state === 'seen' ? 'Last seen ' + (k % 6 + 2) + ' d ago' : 'Not set up yet', outdated: k % 23 === 0 };
}).sort((a, b) => a.name.localeCompare(b.name));
const PAIRS = [];
for (let i = 0; i < 100; i++) for (const d of [1, 7, 31, 50]) if (d !== 31 || i % 3 === 0) if (d !== 50 || i % 5 === 0)
  PAIRS.push({ from: wsByI[i], to: wsByI[(i + d) % 100], m: d !== 7 || i % 5 !== 0, t: i % 4 === 0 || d === 50, s: d === 7 && i % 11 === 0 });

// ---------- shell (copied from portal.html: sidebar, topbar, page) ----------
const NAV = [['overview', 'Overview', 'home'], ['workspaces', 'Workspaces', 'folder', 'new'], ['messages', 'Messages', 'message'], ['problems', 'Report a problem', 'file'], null,
  ['groups', 'Groups', 'group'], ['rules', 'Who can do what', 'swap'], ['phones', 'Phones and browsers', 'phone'], ['people', 'People', 'user'], ['config', 'Shared tools', 'tools'], null,
  ['webhooks', 'Webhooks', 'webhook'], ['subscribers', 'Subscribers', 'antenna'], ['signatures', 'Signatures', 'lock']];
function shell(active, title, action, ...content) {
  const nav = el('nav', { class: 'side-nav', id: 'nav', 'aria-label': 'Admin' });
  for (const n of NAV) {
    if (!n) { nav.append(el('hr', { 'aria-hidden': 'true' })); continue; }
    nav.append(el('a', { href: '#', class: 'nav-item', 'aria-current': n[0] === active ? 'page' : null }, ic(n[2]), n[1], n[3] && n[0] !== active ? el('span', { class: 'chip active', title: 'Planned in ORCH-3439' }, 'New') : null));
  }
  const brand = el('a', { href: '#', class: 'brand', html: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" aria-label="orch"><circle cx="32" cy="32" r="20" fill="none" stroke="var(--text)" stroke-width="6"/><circle cx="32" cy="32" r="6" fill="var(--brand)"/><circle cx="47" cy="17" r="7" fill="var(--brand)" stroke="var(--sidebar)" stroke-width="3"/></svg>orch <em>relay</em>' });
  const side = el('aside', { class: 'sidebar' }, brand, el('button', { type: 'button', class: 'btn mobile-menu', 'aria-expanded': 'false' }, 'Menu'), nav,
    el('footer', { class: 'side-foot meta' }, ic('lock'), ' Private network only', el('br'), 'Admin · ', el('button', { type: 'button', class: 'btn ghost sm' }, 'Sign out')));
  const top = el('header', { class: 'topbar' }, el('span', { id: 'crumb' }, title), el('span', { class: 'updated muted' }, 'Updated just now'), action || null);
  document.body.className = 'has-shell';
  document.body.replaceChildren(el('div', { class: 'shell' }, side, el('div', {}, top, el('main', { id: 'app', class: 'page' }, ...content))));
}
const h1 = (t, extra) => el('header', { class: 'page-heading row' }, el('h1', { class: 'grow' }, t), extra || null);
const btn = (t, cls = '') => el('button', { type: 'button', class: 'btn sm ' + cls }, t);
const seg = (label, items, on = 0) => el('div', { class: 'segmented', role: 'group', 'aria-label': label }, items.map((t, i) => el('button', { type: 'button', class: 'btn', 'aria-pressed': String(i === on) }, t)));
const search = (ph, value = '') => el('input', { class: 'input', type: 'search', placeholder: ph, 'aria-label': ph, value: value || null });
const select = (label, opts) => el('select', { class: 'input', 'aria-label': label }, opts.map(o => el('option', {}, o)));
const tools = (...kids) => el('div', { class: 'list-tools' }, ...kids);
const badge = (t, cls = '') => el('span', { class: 'chip ' + cls }, t);
const dot = s => el('span', { class: s === 'online' ? 'good' : s === 'never' || s === 'unpaired' ? 'muted' : 'warn', 'aria-hidden': 'true' }, '●');
const stateWord = w => w.state === 'online' ? 'Online' : w.state === 'never' ? 'Not connected yet' : 'Last seen ' + w.seen;
function table(caption, cols, rows) {
  return el('div', { class: 'table-wrap' }, el('table', { class: 'blk-table data-table compact' }, el('caption', { class: 'sr-only' }, caption),
    el('thead', {}, el('tr', {}, cols.map(c => el('th', { scope: 'col', class: c.cls || null }, c.t)))),
    el('tbody', {}, rows.map(r => el('tr', { tabindex: '0' }, r.map((c, i) => el('td', { class: cols[i].cls || null, 'data-label': i ? cols[i].t : null }, c)))))));
}
const pager = (from, to, total, what) => el('div', { class: 'row card-row' }, el('span', { class: 'meta grow' }, `${fmt(from)}–${fmt(to)} of ${fmt(total)} ${what}`), btn('Previous', 'ghost'), el('span', { class: 'meta' }, `Page ${Math.ceil(to / (to - from + 1))} of ${fmt(Math.ceil(total / (to - from + 1)))}`), btn('Next', 'outline'));
const showMore = (shown, total, what, step = 50) => el('div', { class: 'row card-row' }, el('span', { class: 'meta grow' }, `Showing ${fmt(shown)} of ${fmt(total)} ${what}`), btn(`Show ${step} more`, 'outline'));
const card = (title, meta, ...body) => el('section', { class: 'card' }, el('div', { class: 'card-h' }, el('h2', {}, title), meta ? el('span', { class: 'meta muted' }, meta) : null), ...body);
const rowLine = (title, sub, right) => el('div', { class: 'card-row' }, el('div', { class: 'grow' }, el('h3', { class: 'truncate' }, title), sub ? el('div', { class: 'sub meta muted truncate' }, sub) : null), right || null);
function sheet(title, ...content) {
  const d = el('dialog', { class: 'sheet', open: true, 'aria-label': title }, el('div', { class: 'row' }, el('h2', { class: 'grow' }, title), btn('Close', 'ghost')), el('div', { class: 'stack' }, ...content));
  d.removeAttribute('open'); setTimeout(() => d.isConnected && d.showModal(), 0); return d;
}
const field = (label, input, hint) => el('label', { class: 'field' }, el('span', {}, label), input, hint ? el('small', { class: 'meta muted' }, hint) : null);
const wsList = ws => ws.map(w => w.name).join(', ');

// ---------- drafts ----------
const D = {};

// Overview
D['overview-a'] = () => shell('overview', 'Overview', el('a', { class: 'btn primary sm', href: '#' }, 'Add workspace'),
  h1('Overview'),
  el('div', { class: 'stat-row four' },
    [['Workspaces', '100', '72 online · 3 not connected yet'], ['Phones and browsers', '300', '150 online · 100 not set up'], ['People', '10,000', '6,667 set up'], ['Messages waiting', '402', 'for 34 workspaces']]
      .map(([l, v, d]) => el('a', { class: 'stat-tile', href: '#' }, el('span', { class: 'stat-label' }, l), el('span', { class: 'stat-value' }, v), el('span', { class: 'stat-delta' }, d)))),
  card('Needs you', '5',
    rowLine('3 workspaces want to change how they are described', 'Finance · Invoices 2, Operations · Lab notes 4, Sales · Mobile app 1', btn('Review', 'outline')),
    rowLine('12 new problem reports', 'Newest: “The ticket list stayed empty after the update”', btn('Open', 'ghost')),
    rowLine('12 workspaces need an orch update for the phones', 'Sales · Offers DACH 1 and 11 more', btn('Show', 'ghost')),
    rowLine('33 workspaces have no dashboard address', 'People cannot sign in to them through the relay', btn('Show', 'ghost')),
    rowLine('59 messages wait for 25 offline workspaces', 'Most: Legal and HR · Pricing 4 (31), Engineering · Pricing 2 (30)', btn('Show', 'ghost'))),
  el('div', { class: 'columns' },
    card('Busiest connections', 'this week', ...[['Sales · Offers DACH 1', 'Marketing · Newsletter 1', '1,204'], ['Finance · Monthly close 1', 'Finance · Payroll 1', '880'], ['Engineering · Backend 3', 'Engineering · Mobile app 3', '612'], ['Support · Tickets EU 3', 'Sales · Key accounts 1', '540'], ['Research · Lab notes 5', 'Research · Reports 5', '301']]
      .map(([a, b, n]) => rowLine(a + ' → ' + b, n + ' messages')), el('div', { class: 'card-row' }, el('a', { href: '#', class: 'quiet-link' }, 'All 396 connections in Who can do what →'))),
    card('Recent activity', '', ...['Question for you: may I send offer 12 to the customer?', 'The invoice for March is attached.', 'Can you check the draft before Friday?', 'Here are the numbers for the weekly report.']
      .map((t, i) => rowLine(t, ['Sales · Offers DACH 1 → Your phones', 'Finance · Invoices 2 → Finance · Payroll 1', 'Marketing · Website 2 → Sales · Pricing 1', 'Support · Reports 3 → Operations · Events 4'][i] + ' · ' + (i * 3 + 2) + ' min ago')),
      el('div', { class: 'card-row' }, el('a', { href: '#', class: 'quiet-link' }, 'All messages →')))));

D['overview-b'] = () => {
  const G = TEAMS;
  const cnt = (a, b) => PAIRS.filter(p => p.from.group === G[a] && p.to.group === G[b]).length;
  const t = el('table', { class: 'net-matrix' }, el('caption', { class: 'sr-only' }, 'Connections between groups'),
    el('thead', {}, el('tr', {}, el('th', { scope: 'col' }, 'From ↓ · To →'), G.map(g => el('th', { scope: 'col' }, g)))),
    el('tbody', {}, G.map((g, a) => el('tr', {}, el('th', { scope: 'row' }, g + ' · 12'), G.map((_, b) => { const n = cnt(a, b); return el('td', { class: n ? 'on' : null }, n ? el('button', { type: 'button', class: 'btn ghost xs' }, String(n)) : '·'); })))));
  shell('overview', 'Overview', el('a', { class: 'btn primary sm', href: '#' }, 'Add workspace'),
    h1('Overview'),
    el('div', { class: 'banner attn' }, el('strong', { class: 'grow' }, '5 things need you'), el('span', { class: 'meta' }, '3 changes need your OK · 12 new problem reports · 402 messages waiting · 12 need an update · 33 without dashboard address'), btn('Show', 'outline')),
    card('Your network', '100 workspaces in 8 groups · 72 online · 300 phones · 25 subscribers',
      el('div', { class: 'pad stack' }, el('p', { class: 'meta muted' }, 'Rows send, columns receive. Each cell counts the connections between two groups. Choose a cell to see them.'),
        el('div', { class: 'net-matrix-wrap' }, t))),
    card('Connections from Sales to Marketing', '9', ...PAIRS.filter(p => p.from.group === 'Sales' && p.to.group === 'Marketing').slice(0, 5)
      .map(p => rowLine(p.from.name + ' → ' + p.to.name, [p.m && 'Messages and files', p.t && 'Give tasks', p.s && 'Start work'].filter(Boolean).join(' · '))), showMore(5, 9, 'connections', 4)));
};

// Workspaces tab (ORCH-3439, planned)
const wsRows = list => list.map(w => [el('span', { class: 'row' }, dot(w.state), el('strong', { class: 'truncate' }, w.name)), w.group, stateWord(w), w.outdated ? badge('Needs update', 'attn') : w.version,
  w.dash ? 'Set' : badge('Not set', 'warning'), w.waiting ? String(w.waiting) : '–']);
const WS_COLS = [{ t: 'Workspace', cls: 'title-cell' }, { t: 'Group' }, { t: 'Status' }, { t: 'orch' }, { t: 'Dashboard address' }, { t: 'Waiting', cls: 'numeric' }];
D['workspaces-a'] = () => shell('workspaces', 'Workspaces', el('a', { class: 'btn primary sm', href: '#' }, 'Add workspace'),
  h1('Workspaces', el('span', { class: 'meta muted' }, '100 · 72 online')),
  el('section', { class: 'card' },
    el('div', { class: 'pad' }, tools(seg('Show', ['All 100', 'Offline 28', 'No dashboard address 33', 'Needs update 12']), el('div', { class: 'row' }, select('Group', ['All groups', ...TEAMS]), search('Find a workspace')))),
    table('Workspaces', WS_COLS, wsRows(WS.slice(0, 15))), pager(1, 15, 100, 'workspaces')));

D['workspaces-b'] = () => shell('workspaces', 'Workspaces', el('a', { class: 'btn primary sm', href: '#' }, 'Add workspace'),
  h1('Workspaces', el('span', { class: 'meta muted' }, '100 in 8 groups')),
  tools(seg('Show', ['All', 'Needs a look 41']), search('Find a workspace')),
  ...TEAMS.slice(0, 3).map((g, gi) => {
    const list = WS.filter(w => w.group === g);
    const open = gi === 0;
    return el('section', { class: 'card' }, el('div', { class: 'card-h' }, el('button', { type: 'button', class: 'btn ghost sm', 'aria-expanded': String(open) }, open ? '▾' : '▸'), el('h2', {}, g),
      el('span', { class: 'meta muted grow' }, `${list.length} workspaces · ${list.filter(w => w.state === 'online').length} online`), list.some(w => !w.dash) ? badge(list.filter(w => !w.dash).length + ' without dashboard address', 'warning') : null),
      open ? el('div', {}, ...list.slice(0, 6).map(w => rowLine(el('span', { class: 'row' }, dot(w.state), w.name), [stateWord(w), 'orch ' + w.version, w.dash ? 'Dashboard address set' : 'No dashboard address', w.waiting ? w.waiting + ' waiting' : ''].filter(Boolean).join(' · '), btn('Open', 'ghost'))), showMore(6, 12, 'in Sales', 6)) : null);
  }),
  el('p', { class: 'meta muted' }, '5 more groups below (Engineering, Support, Operations, Legal and HR, Research), folded.'));

// People
const PEOPLE_COLS = [{ t: 'Name', cls: 'title-cell' }, { t: 'E-mail' }, { t: 'Can open' }, { t: 'Sign-in' }];
const pRow = p => [el('strong', { class: 'truncate' }, p.name), el('span', { class: 'truncate' }, p.email), p.ws.length === 1 ? p.ws[0].name : p.ws.length + ' workspaces', p.setUp ? 'Set up' : badge('Waiting for setup', 'attn')];
D['people-a'] = () => shell('people', 'People', el('a', { class: 'btn primary sm', href: '#' }, 'Add person'),
  h1('People', el('span', { class: 'meta muted' }, '10,000 · 6,667 set up')),
  el('section', { class: 'card' },
    el('div', { class: 'pad' }, tools(seg('Show', ['All', 'Set up', 'Waiting for setup 3,333']), el('div', { class: 'row' }, select('Workspace', ['Any workspace', ...WS.slice(0, 5).map(w => w.name)]), search('Find by name or e-mail')))),
    table('People', PEOPLE_COLS, PEOPLE.slice(0, 15).map(pRow)), pager(1, 15, 10000, 'people')));

D['people-b'] = () => {
  const q = 'anna m';
  const hits = PEOPLE.filter(p => p.name.toLowerCase().startsWith('anna m'));
  shell('people', 'People', el('a', { class: 'btn primary sm', href: '#' }, 'Add person'),
    h1('People', el('span', { class: 'meta muted' }, '10,000')),
    el('section', { class: 'card' },
      el('div', { class: 'pad stack' }, search('Find by name, e-mail or workspace', q), el('div', { class: 'row' }, ['Waiting for setup', 'Owners', 'No phone', 'Sales', 'Finance'].map(t => el('button', { type: 'button', class: 'chip outline' }, '+ ' + t))),
        el('p', { class: 'meta muted' }, `${fmt(hits.length)} people match “${q}”`)),
      ...hits.slice(0, 8).map(p => rowLine(p.name, p.email + ' · ' + (p.setUp ? 'Set up' : 'Waiting for setup') + ' · Can open ' + wsList(p.ws), btn('Open', 'ghost'))),
      showMore(8, hits.length, 'matches', 25)));
};

// Access picker (people "Can open", phones "Can reach")
const PERSON = PEOPLE[1234];
D['access-a'] = () => { D['people-a'](); document.body.append(sheet(PERSON.name,
  el('p', { class: 'meta muted' }, PERSON.email + ' · ' + (PERSON.setUp ? 'Set up' : 'Waiting for setup')),
  el('h3', {}, 'Can open · 3'),
  ...[[WS[4], 'Owner'], [WS[20], 'Member'], [WS[51], 'Member']].map(([w, r]) => el('div', { class: 'row' }, el('span', { class: 'grow truncate' }, w.name), seg('Access for ' + w.name, ['Member', 'Owner'], r === 'Owner' ? 1 : 0), el('button', { type: 'button', class: 'btn ghost icon sm', 'aria-label': 'Remove ' + w.name }, '×'))),
  field('Add a workspace', search('Type a workspace name', 'fin')),
  el('div', { class: 'card' }, ...WS.filter(w => w.name.startsWith('Finance')).slice(0, 5).map(w => el('div', { class: 'card-row' }, el('span', { class: 'grow truncate' }, w.name), btn('Add', 'ghost'))), el('div', { class: 'card-row meta muted' }, '7 more match')),
  el('div', { class: 'row' }, btn('Save access', 'primary'), btn('New setup link', 'ghost'), btn('Remove person', 'ghost danger')))); };

D['access-b'] = () => { D['people-a'](); document.body.append(sheet(PERSON.name,
  el('p', { class: 'meta muted' }, PERSON.email + ' · ' + (PERSON.setUp ? 'Set up' : 'Waiting for setup')),
  el('h3', {}, 'Can open'), search('Find a workspace'),
  ...TEAMS.slice(0, 4).map((g, gi) => el('section', { class: 'card' }, el('div', { class: 'card-h' }, el('input', { type: 'checkbox', class: 'check', 'aria-label': 'All of ' + g }), el('strong', { class: 'grow' }, g), el('span', { class: 'meta muted' }, gi === 3 ? '1 of 12' : gi === 1 ? '2 of 12' : '0 of 12'), el('span', { 'aria-hidden': 'true' }, gi === 1 ? '▾' : '▸')),
    gi === 1 ? el('div', {}, ...WS.filter(w => w.group === g).slice(0, 4).map((w, k) => el('label', { class: 'card-row' }, el('input', { type: 'checkbox', class: 'check', checked: k < 2 }), el('span', { class: 'grow truncate' }, w.name), k < 2 ? seg('Access', ['Member', 'Owner'], k ? 0 : 1) : null)), el('div', { class: 'card-row meta muted' }, '8 more in Marketing')) : null)),
  el('p', { class: 'meta muted' }, '4 more groups, folded.'),
  el('div', { class: 'row' }, btn('Save access', 'primary'), btn('New setup link', 'ghost')))); };

// Phones and browsers
const PH_COLS = [{ t: 'Name', cls: 'title-cell' }, { t: 'Belongs to' }, { t: 'Can reach' }, { t: 'Status' }];
const phRow = p => [el('span', { class: 'row' }, dot(p.state), el('strong', { class: 'truncate' }, p.name), el('span', { class: 'meta muted' }, p.kind)), p.person ? p.person.name : el('span', { class: 'muted' }, 'Nobody yet'),
  p.ws.length === 1 ? p.ws[0].name : p.ws.length + ' workspaces', p.outdated ? badge('Needs update', 'attn') : p.seen];
D['phones-a'] = () => shell('phones', 'Phones and browsers', el('a', { class: 'btn primary sm', href: '#' }, 'New code or link'),
  h1('Phones and browsers', el('span', { class: 'meta muted' }, '300 · 150 online')),
  el('section', { class: 'card' },
    el('div', { class: 'pad' }, tools(seg('Show', ['All', 'Online 150', 'Not set up 100', 'Seen long ago 50', 'Needs update 14']), el('div', { class: 'row' }, select('Kind', ['Phones and browsers', 'Phones', 'Browsers']), search('Find by name or person')))),
    table('Phones and browsers', PH_COLS, PHONES.slice(0, 15).map(phRow)), pager(1, 15, 300, 'phones and browsers')));

D['phones-b'] = () => {
  const byPerson = new Map();
  for (const p of PHONES) { const k = p.person ? p.person.name : ''; if (!byPerson.has(k)) byPerson.set(k, []); byPerson.get(k).push(p); }
  const people = [...byPerson.entries()].filter(([k]) => k).slice(0, 6);
  shell('phones', 'Phones and browsers', el('a', { class: 'btn primary sm', href: '#' }, 'New code or link'),
    h1('Phones and browsers', el('span', { class: 'meta muted' }, '300 for 240 people')),
    tools(seg('Show', ['All', 'Needs a look 64']), search('Find by name or person')),
    card('Nobody yet', '60 phones and browsers have no person', ...byPerson.get('').slice(0, 3).map(p => rowLine(el('span', { class: 'row' }, dot(p.state), p.name), p.kind + ' · ' + p.seen + ' · Can reach ' + wsList(p.ws), btn('Choose person', 'outline'))), showMore(3, 60, 'without a person', 25)),
    card('By person', '240 people', ...people.map(([name, list]) => rowLine(name, list.map(p => p.name + ' (' + p.seen.toLowerCase() + ')').join(' · '), btn('Open', 'ghost'))), showMore(6, 240, 'people', 25)));
};

// Who can do what
const sw = (on, t) => el('button', { type: 'button', class: 'switch', role: 'switch', 'aria-checked': String(!!on), 'aria-label': t });
const mark = (on, t, label) => el('span', { class: 'row' }, sw(on, label || t), t ? el('span', { class: 'meta' }, t) : null);
D['rules-a'] = () => shell('rules', 'Who can do what', el('a', { class: 'btn primary sm', href: '#' }, 'Add connection'),
  h1('Who can do what', el('span', { class: 'meta muted' }, '396 connections between 100 workspaces')),
  el('section', { class: 'card' },
    el('div', { class: 'pad' }, tools(seg('Show', ['All 396', 'Give tasks 120', 'Start work 9', 'One way only 140']), el('div', { class: 'row' }, select('Workspace', ['All workspaces', ...WS.slice(0, 5).map(w => w.name)]), search('Find a workspace')))),
    table('Connections', [{ t: 'From' }, { t: 'To' }, { t: 'Messages and files', cls: 'cell-toggle' }, { t: 'Give tasks', cls: 'cell-toggle' }, { t: 'Start work', cls: 'cell-toggle' }],
      PAIRS.slice(0, 15).map(p => [el('strong', {}, p.from.name), '→ ' + p.to.name, sw(p.m, 'Messages and files'), sw(p.t, 'Give tasks'), sw(p.s, 'Start work')])), pager(1, 15, 396, 'connections')));

D['rules-b'] = () => {
  const sel = WS[13];
  const out = PAIRS.filter(p => p.from === sel), inn = PAIRS.filter(p => p.to === sel);
  shell('rules', 'Who can do what', el('a', { class: 'btn primary sm', href: '#' }, 'Add connection'),
    h1('Who can do what'),
    el('div', { class: 'columns', 'data-draft': 'flip' },
      el('section', { class: 'card' }, el('div', { class: 'card-h' }, el('h2', { class: 'grow' }, sel.name), el('span', { class: 'meta muted' }, `sends to ${out.length} · receives from ${inn.length}`)),
        el('div', { class: 'card-h' }, el('strong', {}, 'Sends to')), ...out.map(p => el('div', { class: 'card-row' }, el('span', { class: 'grow truncate' }, p.to.name), mark(p.m, 'Messages'), mark(p.t, 'Tasks'), mark(p.s, 'Start'))),
        el('div', { class: 'card-h' }, el('strong', {}, 'Receives from')), ...inn.map(p => el('div', { class: 'card-row' }, el('span', { class: 'grow truncate' }, p.from.name), mark(p.m, 'Messages'), mark(p.t, 'Tasks'), mark(p.s, 'Start'))),
        el('div', { class: 'card-row' }, btn('Connect to another workspace', 'outline'))),
      el('section', { class: 'card' }, el('div', { class: 'pad' }, search('Find a workspace')), ...WS.slice(8, 22).map(w => el('div', { class: 'card-row' }, el('a', { href: '#', class: 'title grow truncate' + (w === sel ? ' teal' : ''), 'aria-current': w === sel ? 'true' : null }, w.name), el('span', { class: 'meta muted' }, String(PAIRS.filter(p => p.from === w || p.to === w).length)))), showMore(14, 100, 'workspaces', 25))));
};

// Groups
D['groups-a'] = () => shell('groups', 'Groups', el('a', { class: 'btn primary sm', href: '#' }, 'New group'),
  h1('Groups', el('span', { class: 'meta muted' }, '8 groups · 100 workspaces')),
  el('section', { class: 'card' }, table('Groups', [{ t: 'Group', cls: 'title-cell' }, { t: 'Workspaces', cls: 'numeric' }, { t: 'May message each other' }, { t: 'Members get' }],
    TEAMS.map((g, k) => [el('strong', {}, g), '12', k % 2 ? 'No' : 'Yes', 'All skills, secrets and connections']).concat([[el('span', { class: 'muted' }, 'No group'), '4', '–', '–']]))),
  el('p', { class: 'meta muted' }, 'A click on a group opens its panel: members with search, Move to… for the ticked ones, and the Members get switches.'));

D['groups-b'] = () => {
  const list = WS.filter(w => w.group === 'Finance');
  shell('groups', 'Groups', el('a', { class: 'btn primary sm', href: '#' }, 'New group'),
    h1('Groups'),
    el('div', { class: 'columns', 'data-draft': 'flip' },
      el('section', { class: 'card' }, el('div', { class: 'card-h' }, el('h2', { class: 'grow' }, 'Finance'), el('span', { class: 'meta muted' }, '12 workspaces'), btn('⋯', 'ghost icon')),
        el('div', { class: 'pad stack' }, el('span', { class: 'row' }, sw(true, 'Workspaces in this group may message each other'), 'Workspaces in this group may message each other'),
          el('p', { class: 'meta muted' }, 'Members get: all skills, all secrets, all connections · Now: 2 secrets, 1 connection'),
          tools(search('Find in Finance'), el('div', { class: 'row' }, el('span', { class: 'meta' }, '2 ticked'), select('Move to', ['Move to…', ...TEAMS.filter(t => t !== 'Finance'), 'No group']), btn('Move', 'outline')))),
        ...list.slice(0, 8).map((w, k) => el('label', { class: 'card-row' }, el('input', { type: 'checkbox', class: 'check', checked: k === 1 || k === 4 }), el('span', { class: 'grow truncate' }, w.name), el('span', { class: 'meta muted' }, stateWord(w)))), showMore(8, 12, 'members', 4)),
      el('section', { class: 'card' }, el('div', { class: 'card-h' }, el('h2', {}, 'Groups')), ...[...TEAMS, 'No group'].map(g => el('div', { class: 'card-row' }, el('a', { href: '#', class: 'title grow' + (g === 'Finance' ? ' teal' : '') }, g), el('span', { class: 'meta muted' }, g === 'No group' ? '4' : '12'))))));
};

// Smaller lists (Subscribers, Signatures, Problems)
D['lists-a'] = () => shell('subscribers', 'Subscribers', el('a', { class: 'btn primary sm', href: '#' }, 'Add subscriber'),
  h1('Subscribers', el('span', { class: 'meta muted' }, '25')),
  el('section', { class: 'card' }, el('div', { class: 'pad' }, tools(seg('Show', ['All', 'Not used yet 25', 'Push failing 0']), search('Find a subscriber or workspace'))),
    table('Subscribers', [{ t: 'Name', cls: 'title-cell' }, { t: 'Can see' }, { t: 'Receives' }, { t: 'Last used' }],
      Array.from({ length: 12 }, (_, k) => k + 1).map(k => [el('strong', {}, ['Alert bot', 'BI export', 'Dashboard wall', 'Slack bridge', 'Status board'][k % 5] + ' ' + k), (k % 3 + 1) === 1 ? WS[k * 4].name : (k % 3 + 1) + ' workspaces', 'Questions, results', 'Not used yet'])),
    showMore(12, 25, 'subscribers', 13)));

D['lists-b'] = () => shell('subscribers', 'Subscribers', el('a', { class: 'btn primary sm', href: '#' }, 'Add subscriber'),
  h1('Subscribers'),
  tools(el('span', { class: 'meta muted' }, 'Your subscribers · 25'), search('Find a subscriber or workspace')),
  card('Your subscribers', '25, sorted by name', ...Array.from({ length: 5 }, (_, k) => k + 1).map(k => el('div', { class: 'card-row' }, ic('antenna', 20), el('div', { class: 'grow stack' }, el('h3', {}, 'Alert bot ' + k, ' ', badge('Read-only')), el('div', { class: 'row' }, el('span', { class: 'meta muted' }, 'Can see'), badge(WS[k * 4].name)), el('span', { class: 'meta muted' }, 'Receives questions and results · Not used yet')), btn('Activity', 'ghost'), btn('⋯', 'ghost icon')))),
  showMore(5, 25, 'subscribers', 10));

const DRAFTS = Object.keys(D);
function draw() {
  const id = location.hash.slice(1) || 'index';
  if (D[id]) { D[id](); document.title = 'Draft ' + id; return; }
  document.body.replaceChildren(el('main', { class: 'page' }, el('h1', {}, 'ORCH-3440 relay at scale: drafts'), el('ul', {}, DRAFTS.map(d => el('li', {}, el('a', { href: '#' + d }, d))))));
}
addEventListener('hashchange', draw);
draw();
