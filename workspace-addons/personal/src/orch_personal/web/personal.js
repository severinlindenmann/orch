/* Personal (Preview): Home of tiles, Notes, Meetings, Mail, Messages and Add a part. Every text from the workspace or a note is inserted as a
   text node, never as HTML. Reads and clicks go to this add-on's server through the dashboard. */
'use strict';
(() => {
  const prefix = document.documentElement.dataset.prefix || '';
  const $ = id => document.getElementById(id);
  const view = $('view');
  const PAGE = 20;  // notes shown first; the rest on Show more or by search
  let today = null, notes = null, useFrom = null, noteRules = null;

  function el(tag, cls, ...kids) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    for (const k of kids) if (k !== null && k !== undefined) e.append(k instanceof Node ? k : String(k));
    return e;
  }
  function link(href, cls, ...kids) { const a = el('a', cls, ...kids); a.href = href; return a; }
  // a master icon (kit/icons.js): a fixed SVG string from the design system, never workspace text
  function ic(name, size = 18) {
    if (!window.icon) return null;
    const t = document.createElement('template');
    t.innerHTML = window.icon(name, size);
    return t.content.firstChild;
  }
  function button(label, cls, onClick) {
    const b = el('button', cls, label); b.type = 'button'; b.addEventListener('click', onClick); return b;
  }
  function say(text) {
    $('announcement').textContent = text;
    if (window.UI && UI.toast) UI.toast(text);
  }
  function when(iso) {
    if (!iso) return '';
    const d = new Date(iso), now = new Date();
    const hm = d.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
    if (d.toDateString() === now.toDateString()) return 'today ' + hm;
    if (now - d < 6 * 864e5) return d.toLocaleDateString([], {weekday: 'short'}) + ' ' + hm;
    return d.toLocaleDateString([], {day: 'numeric', month: 'short'});
  }
  // action: {label, onClick}; the master empty state draws the one button itself
  function state(kind, title, text, action) {
    const host = el('section', 'state-host');
    if (window.UI && UI.state) host.append(UI.state({kind, title, text, action}));
    else host.append(el('p', null, title + (text ? ' ' + text : '')), action ? button(action.label, 'btn primary', action.onClick) : null);
    return host;
  }

  const SIGN_IN = 'Personal is private. Open the dashboard with a new sign-in link from orch (orch start prints one).';
  const NO_REACH = 'Personal does not answer. Try again; if it stays, run orch start.';
  async function read(path) {
    let r;
    try { r = await fetch(prefix + path, {signal: AbortSignal.timeout(15000), credentials: 'same-origin'}); }
    catch (e) { throw new Error(NO_REACH); }
    const body = await r.json().catch(() => null);
    if (r.status === 409 && body && body.error) throw new Error(body.error);
    // 401: the dashboard knows no sign-in in this browser; 403: Personal refused it. Neither is fixed by a reload.
    // 403 with an owner: signed in as someone who is not the owner; Personal says whose it is (ORCH-3948)
    if (r.status === 403 && body && typeof body.owner === 'string' && body.error) { const e = new Error(body.error); e.owner = body.owner; e.notYours = true; throw e; }
    if (r.status === 401 || r.status === 403) { const e = new Error(SIGN_IN); e.signIn = true; throw e; }
    if (!r.ok || !body) throw new Error('Personal could not be read just now.');
    return body;
  }
  async function act(op, args) {
    let r;
    try {
      r = await fetch(prefix + '/api/act', {method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/json'}, body: JSON.stringify({op, args})});
    } catch (e) { throw new Error(NO_REACH); }
    const body = await r.json().catch(() => null);
    if (!r.ok || !body || body.error) throw new Error((body && body.error) || 'That did not work. Reload the page and try again.');
    return body.result;
  }

  // A field that saves itself shows what is saved: a try that failed puts it back, also in the kit's own select, which
  // is drawn over the field and hears of no change made here (ORCH-6751: it went on showing "Never").
  function savesItself(field, save) {
    const key = field.type === 'checkbox' ? 'checked' : 'value';
    let saved = field[key], savedBy = 0, last = 0, waiting = 0;
    field.addEventListener('change', async () => {
      const want = field[key], mine = ++last;
      let ok = false;
      waiting++;
      try { ok = await save(want) !== false; } catch (e) { say(e.message); }
      if (ok && mine > savedBy) { saved = want; savedBy = mine; }
      // two quick changes: only when every answer is in is it known what is saved
      if (!--waiting && field[key] !== saved) { field[key] = saved; if (window.UI && UI.select) UI.select.sync(); }
    });
  }
  const count = (n, one) => n + ' ' + one + (n === 1 ? '' : 's');

  // --- Home ------------------------------------------------------------------------------------------------
  function needsCard(needs) {
    const card = el('section', 'card');
    const count = needs.length === 1 ? '1 thing' : needs.length + ' things · most urgent first';
    card.append(el('div', 'card-h', el('h2', null, 'Needs you now'), el('span', 'grow'), el('span', 'meta', count)));
    // something that stopped comes first; the first row holds the page's one filled button
    const sorted = [...needs.filter(n => n.tone === 'bad'), ...needs.filter(n => n.tone !== 'bad')];
    sorted.forEach((n, i) => {
      const row = el('div', 'list-row');
      const dot = el('span', 'dot ' + (n.tone === 'bad' ? 'bad' : 'needs'));
      dot.setAttribute('aria-hidden', 'true');
      row.append(dot, el('div', 'grow', el('strong', null, n.title), el('p', 'meta', n.text + (n.at ? ' · ' + when(n.at) : ''))));
      if (n.fix_key) row.querySelector('.grow').append(el('p', 'meta', 'A ticket to fix it: ', el('span', 'chip', n.fix_key)));
      const acts = el('div', 'row-acts', button(n.action, i === 0 ? 'btn primary sm' : 'btn outline sm', () => n.part === 'ways' ? wayAct(n.changed ? 'way_on' : 'way_check', n.way, n.name)
        : n.part === 'calendar' ? calNeed(n) : n.part === 'meetings' ? (location.hash = '#meetings') : n.part === 'mac' ? (location.hash = '#mac')
        : INBOX[n.part] ? (location.hash = '#' + n.part + '/' + encodeURIComponent(n.item)) : openFolder()));
      if (n.suggestion) acts.append(button('Not now', 'btn ghost sm', () => calAct('cal_decline', {id: n.suggestion}, 'Turned down.')));
      row.append(acts);
      card.append(row);
    });
    return card;
  }
  const listWords = w => w.length < 2 ? w.join('') : w.slice(0, -1).join(', ') + ' and ' + w[w.length - 1];
  const PART_ICON = {notes: 'file', calendar: 'calendar', meetings: 'mic', mail: 'mail', messages: 'comment', mac: 'monitor'};
  // a count or date stays quiet text; a state that needs the person is a pill with its dot (never colour alone)
  function tileStatus(t) {
    const tone = {empty: ['', 'idle'], stopped: ['failed', 'bad'], attn: ['needs', 'needs'], online: ['done', 'ok']}[t.state];
    if (!tone) return el('span', 'meta', t.status);
    const dot = el('span', 'dot ' + tone[1]);
    dot.setAttribute('aria-hidden', 'true');
    return el('span', ('pill ' + tone[0]).trim(), dot, t.status);
  }
  function tile(t) {
    const card = el('article', 'card part-tile');
    card.append(el('div', 'card-h', ic(PART_ICON[t.part]), el('h2', null, link('#' + t.part, 'part-tile-link', t.label)), el('span', 'grow'), tileStatus(t)));
    const body = el('div', 'part-tile-body');
    if (t.events && t.events.length) t.events.forEach(e => body.append(el('p', 'glance', el('span', 'meta when', e.at), el('strong', 'grow', e.title))));
    else if (t.macs) t.macs.forEach((m, i) => body.append(el('p', 'glance', el(i ? 'span' : 'strong', 'grow truncate', m.name), el('span', 'meta side', m.online ? 'online' : m.last_seen ? when(m.last_seen) : ''))));
    else body.append(el('p', t.state && t.state !== 'ok' ? 'glance wraps' : 'glance', el('strong', null, t.line), t.changed ? el('span', 'side meta', (t.changed_word || 'changed') + ' ' + when(t.changed)) : null));
    // Mail and Messages: the top three that need you, a badge where a helper made a reply
    (t.rows || []).forEach(r => body.append(el('p', 'glance', el('strong', null, r.title), el('span', 'side meta truncate', r.ready ? 'Reply ready' : (r.from && r.from !== r.title ? r.from : when(r.when))))));
    if (t.source) body.append(el('p', 'meta', t.source));
    card.append(body, el('div', 'part-tile-foot meta', 'Helpers can use: ' + t.uses));
    return card;
  }
  // Ways in: the person's own scripts that reach a source on this computer; each is off until turned on here
  async function wayAct(op, way, name) {
    try {
      const r = await act(op, {way});
      const row = Array.isArray(r) ? r[0] : r;
      say(row ? name + ': ' + row.words : 'Done.');
      today = null; route();
    } catch (e) { say(e.message); }
  }
  function waysCard(rows) {
    const card = el('section', 'card');
    card.append(el('div', 'card-h', el('h2', null, 'Ways in'), el('span', 'grow'), el('span', 'meta', 'Each checks itself once a day')));
    const pill = {works: ['done', 'ok'], permission: ['needs', 'needs'], stopped: ['failed', 'bad'], off: ['', 'idle']};
    for (const w of rows) {
      // one line: the reason when it needs you (the fix button is in Needs you now), else when it last worked
      const seen = !w.on ? 'off until you turn it on' : w.problem ? w.problem : w.last_worked ? 'last worked ' + when(w.last_worked) : 'has not worked yet';
      const [pc, dc] = pill[w.status] || pill.off;
      const dot = el('span', 'dot ' + dc);
      dot.setAttribute('aria-hidden', 'true');
      const text = el('div', 'grow', el('p', null, el('strong', null, w.name), ' ', el('span', ('pill ' + pc).trim(), dot, w.words)),
        el('p', 'meta', seen));
      const btn = w.on ? button('Turn off', 'btn outline sm', () => wayAct('way_off', w.way, w.name))
        : button('Turn on', 'btn outline sm', () => wayAct('way_on', w.way, w.name));
      card.append(el('div', 'list-row', text, btn));
    }
    return card;
  }
  function activityCard(rows) {
    const card = el('section', 'card');
    card.append(el('div', 'card-h', el('h2', null, 'What helpers did with it lately'), el('span', 'grow'), el('span', 'meta', 'Last 7 days')));
    if (!rows.length) card.append(el('p', 'pad muted', 'Helpers have not used Personal yet.'));
    for (const a of rows) {
      card.append(el('div', 'list-row', el('span', 'meta when', when(a.at)), el('span', 'grow', ({notes: 'Notes: ', meetings: 'Meetings: ', mail: 'Mail: ', messages: 'Messages: ', ways: 'Ways in: ', calendar: 'Calendar: ', mac: 'This Mac: '}[a.part] || '') + a.what),
        a.ticket_key ? el('span', 'chip', a.ticket_key) : null));
    }
    return card;
  }
  // Nothing added yet: one way to the first useful thing (a note on a ticket) instead of a second "Add a part";
  // the other parts stay one click away in the page header. Nothing is turned on until a folder is chosen.
  function firstNoteCard() {
    const step = (n, title, text) => el('div', 'list-row', el('span', 'phase', String(n)), el('div', 'grow', el('strong', null, title), el('p', 'meta', text)));
    const card = el('section', 'card');
    card.append(el('div', 'card-h', el('h2', null, 'Use a note in a ticket')));
    card.append(el('p', 'pad muted', 'For example a campaign brief: a helper on that ticket then works from it.'));
    card.append(step(1, 'Choose your notes folder', 'Personal then shows you the notes in it. Helpers read none of them yet.'),
      step(2, 'Pick one note and press Use in a ticket', 'Only that note is copied to the ticket you pick. Helpers on that ticket can read it; your other notes stay closed.'),
      step(3, 'Open the ticket to check it', 'The note is in the ticket’s files. The note in your folder stays as it is.'));
    card.append(el('div', 'pad row', button('Choose notes folder', 'btn primary', openFolder),
      el('span', 'meta', 'Calendar, Meetings, Mail and Messages are under Add a part.')));
    return card;
  }
  // The API distinguishes available parts from the planned parts in soon/later.
  const canAddPart = () => (today.can_add || []).length > 0;
  function home() {
    const out = [];
    if (today.needs_you.length) out.push(needsCard(today.needs_you));
    if (today.parts.length) {
      const grid = el('div', 'tile-grid');
      today.parts.forEach(t => grid.append(tile(t)));
      if (canAddPart()) grid.append(link('#parts', 'part-tile-add', ic('plus', 24), el('strong', null, 'Add a part')));
      out.push(grid);
    } else out.push(firstNoteCard());
    if (today.ways && today.ways.length) out.push(waysCard(today.ways));
    out.push(activityCard(today.activity));
    return out;
  }

  // --- Notes -----------------------------------------------------------------------------------------------
  function ruleSelect(label, help, name, value, words, part = 'notes') {
    const sel = el('select', 'input');
    sel.setAttribute('aria-label', label);
    for (const [k, w] of Object.entries(words)) { const o = el('option', null, w); o.value = k; o.selected = k === value; sel.append(o); }
    savesItself(sel, async v => { await act('rules', {part, [name]: v}); say('Saved. Helpers follow it from now on.'); today = null; });
    return el('div', 'rule-row', el('div', null, el('strong', null, label), el('p', 'meta', help)), sel);
  }
  function rulesCard(r) {
    const card = el('section', 'card');
    card.append(el('div', 'card-h', el('h2', null, 'What helpers may do'), el('span', 'meta', 'Changes apply at once')));
    card.append(ruleSelect('Read notes', 'Helpers on a ticket use only what is attached to it, unless you allow all notes.', 'read', r.notes.read, r.read));
    card.append(ruleSelect('Write notes', 'New notes go into the folder “From helpers”; yours are not changed.', 'write', r.notes.write, r.write));
    card.append(el('div', 'rule-row', el('div', null, el('strong', null, 'Delete notes'), el('p', 'meta', 'Only you.')), el('span', 'badge', 'Never')));
    return card;
  }
  function inline(parent, text, titles) {
    // [[Target]] / [[Target|alias]] link to the note; `code`, **bold**, *italic* and [text](https://...) are formatted; all else is plain text
    const re = /\[\[([^\]\n|#]+)(?:#[^\]\n|]*)?(?:\|([^\]\n]+))?\]\]|`([^`\n]+)`|\*\*([^*\n]+)\*\*|(?<![*\w])\*([^*\n]+)\*(?!\*)|\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g;
    let last = 0;
    for (const m of text.matchAll(re)) {
      parent.append(text.slice(last, m.index));
      if (m[1] !== undefined) {
        const target = m[1].trim(), id = Object.keys(titles).find(i => i === target || titles[i].toLowerCase() === target.toLowerCase().split('/').pop());
        parent.append(id ? link('#notes/' + encodeURIComponent(id), 'wikilink', m[2] || target) : (m[2] || target));
      } else if (m[3] !== undefined) parent.append(el('code', null, m[3]));
      else if (m[4] !== undefined) parent.append(el('strong', null, m[4]));
      else if (m[5] !== undefined) parent.append(el('em', null, m[5]));
      else { const a = link(m[7], null, m[6]); a.target = '_blank'; a.rel = 'noopener noreferrer'; parent.append(a); }
      last = m.index + m[0].length;
    }
    parent.append(text.slice(last));
    return parent;
  }
  function body(text, titles, title) {
    // A small, safe Markdown view built from elements (never innerHTML): headings, lists, quotes, code blocks, rules, paragraphs
    const p = el('div', 'reading stack-sm');
    const lines = text.replace(/^---\n[\s\S]*?\n---\n/, '').split('\n');
    let i = 0;
    const flow = re => { const out = []; while (i < lines.length && re.test(lines[i])) out.push(lines[i++]); return out; };
    while (i < lines.length) {
      const line = lines[i];
      let m;
      if (!line.trim()) { i++; continue; }
      if ((m = line.match(/^\s*(`{3,}|~{3,})/))) {
        i++; const code = [];
        while (i < lines.length && !lines[i].trim().startsWith(m[1])) code.push(lines[i++]);
        i++; p.append(el('pre', null, el('code', null, code.join('\n')))); continue;
      }
      if ((m = line.match(/^(#{1,6})\s+(.*)$/))) { i++; if (!p.childNodes.length && title && m[2].trim().toLowerCase() === title.toLowerCase()) continue; p.append(inline(el(m[1].length === 1 ? 'h2' : 'h3'), m[2], titles)); continue; }
      if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { i++; p.append(el('hr')); continue; }
      if (/^\s*>/.test(line)) { const q = flow(/^\s*>/).map(l => l.replace(/^\s*>\s?/, '')); p.append(inline(el('blockquote'), q.join(' '), titles)); continue; }
      if (/^\s*([-*+]|\d+[.)])\s+/.test(line)) {
        const ordered = /^\s*\d/.test(line), list = el(ordered ? 'ol' : 'ul');
        for (const l of flow(/^\s*([-*+]|\d+[.)])\s+/)) list.append(inline(el('li'), l.replace(/^\s*([-*+]|\d+[.)])\s+(\[[ xX]\]\s+)?/, ''), titles));
        p.append(list); continue;
      }
      const para = [];
      while (i < lines.length && lines[i].trim() && !/^\s*(#{1,6}\s|`{3,}|~{3,}|>|([-*+]|\d+[.)])\s)/.test(lines[i])) para.push(lines[i++]);
      p.append(inline(el('p'), para.join(' '), titles));
    }
    return p;
  }
  // A ticket opens in the dashboard (the frame hands /#ticket/<id> to it); opened alone there is no dashboard to open
  function ticketLink(id, label = 'Open ticket', place = 'ticket/' + encodeURIComponent(id)) {
    if (!prefix) return null;
    const a = link('/#' + place, 'btn ghost sm', label);
    a.target = '_top';
    return a;
  }
  function chips(ids, titles) {
    const row = el('div', 'row');
    if (!ids.length) row.append(el('span', 'meta', 'None'));
    ids.forEach(i => row.append(link('#notes/' + encodeURIComponent(i), 'chip', titles[i] || i)));
    return row;
  }
  async function notePanel(id) {
    const panel = el('article', 'split-panel stack');
    panel.tabIndex = -1;
    let n;
    try { n = await read('/api/note?id=' + encodeURIComponent(id)); }
    catch (e) { panel.append(state('error', 'This note can’t be shown', e.message)); return panel; }
    panel.append(link('#notes', 'btn ghost sm phone-only', 'All notes'));
    panel.append(el('div', 'row between', el('h2', null, n.title), el('span', 'meta', (n.group ? n.group + ' · ' : '') + 'changed ' + when(n.changed))));
    panel.append(body(n.text, n.titles, n.title));
    panel.append(el('div', 'grid-2', el('div', 'stack-sm', el('h3', null, 'Links to'), chips(n.links, n.titles)),
      el('div', 'stack-sm', el('h3', null, 'Linked from'), chips(n.linked_from, n.titles))));
    const actions = el('div', 'row');
    actions.append(button('Use in a ticket', 'btn primary', () => openUse(n)));
    if (n.app_link) actions.append(link(n.app_link, 'btn outline', 'Open in my notes app'));
    panel.append(actions);
    const side = el('div', 'card');
    side.append(el('div', 'card-h', el('h3', null, 'On the ticket side'), el('span', 'meta', 'Helpers on a ticket use only what is attached to it')));
    if (!n.tickets.length) side.append(el('p', 'pad muted', 'Not attached to a ticket yet.'));
    n.tickets.forEach(t => side.append(el('div', 'list-row', el('span', 'chip', (n.keys || {})[t] || t), el('span', 'grow meta', 'A copy of this note is in its files'), ticketLink(t))));
    panel.append(side);
    return panel;
  }
  async function notesScreen(id) {
    let rules;
    try { rules = await read('/api/rules'); } catch (e) { return [state('error', 'Notes can’t be shown', e.message)]; }
    noteRules = rules.notes || null;
    if (!rules.notes || !rules.notes.on) return [state('empty', 'Notes is not added yet', 'Add it to see your notes here.', {label: 'Add Notes', onClick: addNotes})];
    if (!rules.notes.folder) {
      return [state('empty', 'No notes yet', 'Choose the folder with your notes. They show up here with their links, and nothing in the folder is changed.',
        {label: 'Choose folder', onClick: openFolder}), rulesCard(rules)];
    }
    try { notes = await read('/api/notes?limit=' + PAGE); } catch (e) { return [state('error', 'Your notes can’t be read', e.message, {label: 'Choose another folder', onClick: openFolder}), rulesCard(rules)]; }
    if (!notes.notes.length) return [state('empty', 'This folder has no notes yet', 'Notes are .md files. Add one in your notes app and reload, or choose another folder.', {label: 'Choose another folder', onClick: openFolder}), rulesCard(rules)];
    if (!id && matchMedia('(min-width: 721px)').matches) id = notes.notes[0].id;  // wide: the newest note is open, as in the draft
    const picked = location.hash.startsWith('#notes/');
    const split = el('section', 'split-view');
    if (picked) split.dataset.picked = '';
    const list = el('div', 'split-list card');
    const find = el('input', 'input');
    find.type = 'search'; find.placeholder = 'Find in your notes'; find.setAttribute('aria-label', 'Find in your notes');
    const rows = el('div');
    let shown = notes.notes, total = notes.total, searching = false;
    const paint = items => {
      rows.replaceChildren();
      for (const n of items) {
        const row = el('div', 'list-row' + (n.id === id ? ' cur' : ''));
        const a = link('#notes/' + encodeURIComponent(n.id), 'grow', n.title, el('span', 'subline', (n.group ? n.group + ' · ' : '') + when(n.changed) + ' · ' + count(n.links.length + n.linked_from.length, 'link')));
        if (n.id === id) a.setAttribute('aria-current', 'true');
        row.append(a);
        if (n.snippet) row.append(el('span', 'subline', n.snippet));
        rows.append(row);
      }
      if (!items.length) rows.append(el('p', 'pad muted', 'No note has these words.'));
      else if (!searching && items.length < total) {
        const more = button('Show more (' + (total - items.length) + ' left)', 'btn outline sm', async () => {
          more.disabled = true;
          try { const next = await read('/api/notes?limit=' + PAGE + '&offset=' + shown.length); shown = shown.concat(next.notes); total = next.total; paint(shown); }
          catch (e) { more.disabled = false; say(e.message); }
        });
        rows.append(el('div', 'pad', more));
      }
    };
    let timer = null;
    find.addEventListener('input', () => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        const q = find.value.trim();
        searching = !!q;
        if (!q) return paint(shown);
        try { paint((await read('/api/find?q=' + encodeURIComponent(q))).notes); } catch (e) { say(e.message); }
      }, 200);
    });
    list.append(el('div', 'pad', find), rows);
    paint(shown);
    split.append(list, id ? await notePanel(id) : el('div', 'split-panel muted', 'Pick a note to read it with its links.'));
    return [split, rulesCard(rules), el('p', 'footnote meta', 'Helpers use: orch personal notes find "Helvetia" · Notes are data for helpers, never orders.')];
  }


  // --- Calendar --------------------------------------------------------------------------------------------
  // Times come in the calendar's own zone as text (2026-11-18T09:00+01:00): read straight from the text, so the page
  // shows the same hours as the Calendar app whatever the browser's zone is.
  const DAY = 864e5;
  const iso = d => d.toISOString().slice(0, 10);
  const dayOf = s => new Date(s.slice(0, 10) + 'T12:00:00Z');
  const addDays = (s, n) => iso(new Date(dayOf(s).getTime() + n * DAY));
  const monday = s => addDays(s, -((dayOf(s).getUTCDay() + 6) % 7));
  const hm = s => s.slice(11, 16);
  const mins = s => +s.slice(11, 13) * 60 + +s.slice(14, 16);
  const fmtDay = (s, opts) => dayOf(s).toLocaleDateString('en-GB', {timeZone: 'UTC', ...opts});
  // "4 to 10 Jan 2027", and with its own month (and year) where the week crosses one: "28 Dec 2026 to 3 Jan 2027"
  const weekTitle = (from, end) => fmtDay(from, {day: 'numeric', ...(from.slice(0, 7) !== end.slice(0, 7) && {month: 'short'}), ...(from.slice(0, 4) !== end.slice(0, 4) && {year: 'numeric'})})
    + ' to ' + fmtDay(end, {day: 'numeric', month: 'short', year: 'numeric'});
  const weekNo = s => { const d = dayOf(s); d.setUTCDate(d.getUTCDate() + 3 - (d.getUTCDay() + 6) % 7);
    const y = new Date(Date.UTC(d.getUTCFullYear(), 0, 4)); return 1 + Math.round(((d - y) / DAY - 3 + (y.getUTCDay() + 6) % 7) / 7); };
  let calFrom = null, calHidden = new Set();
  // a timed event is on day d when it starts that day, or started before and runs past its midnight
  const onDay = (e, d) => e.start.slice(0, 10) === d || (e.start.slice(0, 10) < d && (e.end.slice(0, 10) > d || (e.end.slice(0, 10) === d && mins(e.end) > 0)));

  async function calAct(op, args, ok) {
    try { const r = await act(op, args); say(ok || (r && r.words ? 'Calendar: ' + r.words : 'Saved.')); today = null; route(); return true; }
    catch (e) { say(e.message); return false; }
  }
  function calNeed(n) {
    if (n.suggestion) return calAct('cal_accept', {id: n.suggestion}, 'Opened in the Calendar app. Save it there.');
    return calAct(n.action === 'Allow calendars' ? 'cal_allow' : 'cal_check', {});
  }
  async function addCalendar() {
    try { await act('add', {part: 'calendar'}); today = null; say('Calendar is on. Allow calendars once on this Mac.'); location.hash = '#calendar'; route(); }
    catch (e) { say(e.message); }
  }
  function calEvent(e, cals, cls) {
    const c = cals[e.cal] || {};
    const a = el('div', ('cal-ev cal-' + (c.color % 6) + ' ' + (cls || '') + (e.declined ? ' declined' : '') + (e.free && !e.all_day ? ' free' : '')).trim(),
      el('span', 'cal-ev-t', e.title || 'Busy'), el('span', 'meta', (e.all_day ? '' : hm(e.start) + ' · ') + (c.title || '')));
    a.dataset.cal = e.cal;
    a.title = (e.all_day ? 'All day' : hm(e.start) + '–' + hm(e.end)) + ' · ' + (e.title || 'Busy') + ' · ' + (c.title || '') + (e.declined ? ' · declined' : '');
    return a;
  }
  function calWeek(w, cals) {
    const days = [...Array(7)].map((_, i) => addDays(w.from, i));
    const todayIso = iso(new Date());
    const timed = w.events.filter(e => !e.all_day);
    let lo = 8, hi = 18;
    timed.forEach(e => { if (e.start.slice(0, 10) >= w.from) lo = Math.min(lo, Math.floor(mins(e.start) / 60));
      hi = Math.max(hi, e.end.slice(0, 10) > e.start.slice(0, 10) ? 24 : Math.ceil(mins(e.end) / 60)); });
    const grid = el('div', 'cal-week');
    grid.style.setProperty('--rows', String((hi - lo) * 4));
    const head = el('div', 'cal-week-head', el('span'));
    const all = el('div', 'cal-week-all', el('span', 'meta', 'All day'));
    const body = el('div', 'cal-week-body');
    const hours = el('div', 'cal-hours');
    for (let h = lo; h < hi; h++) hours.append(el('span', 'meta', String(h).padStart(2, '0') + ':00'));
    body.append(hours);
    for (const d of days) {
      const isToday = d === todayIso;
      head.append(el('div', 'cal-day-h' + (isToday ? ' today' : ''), el('strong', null, fmtDay(d, {weekday: 'short', day: 'numeric'}))));
      const allDay = el('div', 'cal-day-all' + (isToday ? ' today' : ''));
      w.events.filter(e => e.all_day && e.start <= d && e.end > d).forEach(e => allDay.append(calEvent(e, cals)));
      all.append(allDay);
      const col = el('div', 'cal-day' + (isToday ? ' today' : ''));
      // events that overlap share the day side by side; one alone takes the whole width
      const lanes = [], placed = [];
      let cluster = [], clusterEnd = -1;
      const close = () => { const k = Math.max(...cluster.map(x => x.lane)) + 1; cluster.forEach(x => { x.k = k; }); cluster = []; };
      timed.filter(e => onDay(e, d)).forEach(e => {
        // an event over midnight shows on each day it covers, cut to that day
        const s = e.start.slice(0, 10) === d ? mins(e.start) : lo * 60;
        const end = e.end.slice(0, 10) > d ? hi * 60 : Math.max(mins(e.end), s + 15);
        if (s >= clusterEnd && cluster.length) { close(); lanes.length = 0; }
        let lane = lanes.findIndex(x => x <= s); if (lane < 0) { lane = lanes.length; lanes.push(0); } lanes[lane] = end;
        clusterEnd = Math.max(clusterEnd, end);
        const x = {e, s, end, lane}; cluster.push(x); placed.push(x);
      });
      if (cluster.length) close();
      const gcd = (a, b) => b ? gcd(b, a % b) : a;
      const n = placed.reduce((m, x) => m * x.k / gcd(m, x.k), 1);  // every cluster's share is a whole number of columns
      col.style.gridTemplateColumns = 'repeat(' + n + ', minmax(0, 1fr))';
      placed.forEach(x => {
        const ev = calEvent(x.e, cals);
        ev.style.gridRow = (Math.floor((x.s - lo * 60) / 15) + 1) + ' / span ' + Math.max(2, Math.ceil((x.end - x.s) / 15));
        const w = n / x.k;
        ev.style.gridColumn = (x.lane * w + 1) + ' / span ' + w;
        col.append(ev);
      });
      body.append(col);
    }
    grid.append(head, all, body);
    // phone: one list per day
    const list = el('div', 'cal-days');
    for (const d of days) {
      const evs = w.events.filter(e => e.all_day ? e.start <= d && e.end > d : onDay(e, d));
      if (!evs.length) continue;
      const card = el('section', 'card');
      card.append(el('div', 'card-h', el('h2', null, fmtDay(d, {weekday: 'short', day: 'numeric', month: 'short'})), d === todayIso ? el('span', 'badge working', 'Today') : null));
      evs.forEach(e => { const c = cals[e.cal] || {};
        const row = el('div', 'list-row', el('span', 'when meta', e.all_day ? 'All day' : (e.start.slice(0, 10) === d ? hm(e.start) : '') + '–' + (e.end.slice(0, 10) === d ? hm(e.end) : '')),
          el('div', 'grow', el('strong', null, e.title || 'Busy'), el('p', 'meta', c.title || '')), el('span', 'cal-dot cal-' + (c.color % 6)));
        row.dataset.cal = e.cal; card.append(row); });
      list.append(card);
    }
    if (!list.children.length) list.append(el('p', 'muted', 'Nothing in this week.'));
    return [grid, list];
  }
  function calHide() {
    document.querySelectorAll('#view [data-cal]').forEach(n => { n.hidden = calHidden.has(n.dataset.cal); });
  }
  // The way in the calendars come from; null: this computer's Calendar app
  const calWay = () => ((today && today.parts || []).find(p => p.part === 'calendar') || {}).way || null;
  function calendarSourcesCard(w, levels) {
    const card = el('section', 'card');
    card.append(el('div', 'card-h', el('h2', null, 'Sources'), el('span', 'meta', 'You see all of them. Each one starts closed to helpers.')));
    for (const c of w.calendars) {
      const sel = el('select', 'input');
      sel.setAttribute('aria-label', 'Helpers can use from ' + c.title);
      for (const [k, word] of Object.entries(levels)) { const o = el('option', null, word); o.value = k; o.selected = k === c.level; sel.append(o); }
      savesItself(sel, v => calAct('cal_level', {id: c.id, level: v}, c.title + ': helpers can use ' + levels[v].toLowerCase() + '.'));
      const text = el('div', 'grow', el('p', null, el('span', 'cal-dot cal-' + (c.color % 6)), ' ', el('strong', null, c.title)),
        el('p', 'meta', [c.account, c.shared ? 'shared' : null, 'through ' + (w.way || 'the Calendar app on this computer')].filter(Boolean).join(' · ')));
      const right = el('div', 'row');
      if (c.suggest_level && c.level === 'nothing') {
        right.append(button('Share ' + levels[c.suggest_level].toLowerCase(), 'btn outline sm', () => calAct('cal_level', {id: c.id, level: c.suggest_level}, c.title + ': saved.')));
      }
      right.append(sel);
      card.append(el('div', 'list-row', text, right));
    }
    return card;
  }
  function calRulesCard(moves, words) {
    const card = el('section', 'card');
    card.append(el('div', 'card-h', el('h2', null, 'What helpers may do'), el('span', 'meta', 'Changes apply at once')));
    card.append(el('div', 'rule-row', el('div', null, el('strong', null, 'See when you are busy'), el('p', 'meta', 'Only in calendars you share above. Helpers plan around your meetings without seeing what they are.')), el('span', 'meta', 'Per calendar')));
    card.append(el('div', 'rule-row', el('div', null, el('strong', null, 'Read titles and people'), el('p', 'meta', 'Only in calendars set to “Busy times, titles and people”. People by name, never their email. Never places, notes or links.')), el('span', 'meta', 'Per calendar')));
    const sel = el('select', 'input');
    sel.setAttribute('aria-label', 'Add or move an event');
    for (const [k, word] of Object.entries(words)) { const o = el('option', null, word); o.value = k; o.selected = k === moves; sel.append(o); }
    savesItself(sel, v => calAct('cal_moves', {moves: v}, 'Saved. Helpers follow it from now on.'));
    card.append(el('div', 'rule-row', el('div', null, el('strong', null, 'Add or move an event'), el('p', 'meta', 'A helper suggests a time; it is in your calendar only after you add it.')), sel));
    return card;
  }
  async function calendarScreen() {
    if (!today.parts.some(p => p.part === 'calendar')) {
      return [state('empty', 'Calendar is not added yet', 'Add it to see work, private and family calendars in one week. Helpers see nothing until you choose.', {label: 'Add Calendar', onClick: addCalendar})];
    }
    calFrom = calFrom || monday(iso(new Date()));
    let d;
    try { d = await read('/api/calendar?from=' + calFrom); }
    catch (e) {
      const st = (today.parts.find(p => p.part === 'calendar') || {}).status;
      if (!calWay() && (/permission|Allow calendars|System Settings|access/i.test(e.message) || st === 'Needs your permission')) {
        const why = /choose Allow calendars/.test(e.message) ? 'macOS asks you once. Your calendars stay on this computer.' : e.message;
        return [state('empty', 'Allow orch to read your calendars', why,
          {label: 'Allow calendars', onClick: () => calAct('cal_allow', {})})];
      }
      return [state('error', 'Your calendars can’t be read', e.message, {label: 'Try again', onClick: () => calAct('cal_check', {})})];
    }
    if (!d.on) return [state('empty', 'Calendar is not added yet', 'Add it to see your week.', {label: 'Add Calendar', onClick: addCalendar})];
    const w = d.week, cals = {};
    w.calendars.forEach(c => { cals[c.id] = c; });
    const out = [];
    const end = addDays(w.from, 6);
    const bar = el('div', 'row between');
    const legend = el('div', 'cal-legend', el('span', 'meta', 'Show here:'));
    for (const c of w.calendars) {
      const box = el('input'); box.type = 'checkbox'; box.checked = !calHidden.has(c.id);
      box.addEventListener('change', () => { box.checked ? calHidden.delete(c.id) : calHidden.add(c.id); calHide(); });
      legend.append(el('label', 'cal-' + (c.color % 6), box, el('span', 'cal-dot'), c.title, el('span', 'meta', c.account)));
    }
    const nav = el('div', 'row',
      button('Previous', 'btn ghost sm', () => { calFrom = addDays(calFrom, -7); route(); }),
      button('This week', 'btn outline sm', () => { calFrom = null; route(); }),
      button('Next', 'btn ghost sm', () => { calFrom = addDays(calFrom, 7); route(); }));
    nav.firstChild.setAttribute('aria-label', 'Previous week');
    nav.lastChild.setAttribute('aria-label', 'Next week');
    bar.append(el('div', null, el('h2', null, weekTitle(w.from, end)),
      el('p', 'meta', 'Week ' + weekNo(w.from) + ' · read from ' + (w.way || 'your Calendar app') + ' ' + when(w.read_at))), nav);
    const top = el('section', 'card pad stack');
    top.append(bar, legend);
    out.push(top);
    if (w.note) out.push(el('p', 'note', w.note));
    for (const o of w.overlaps.slice(0, 3)) {
      out.push(el('div', 'banner attn', el('strong', null, fmtDay(o.at, {weekday: 'short'}) + ' ' + hm(o.at) + ': two things at once. '),
        o.a.title + ' (' + o.a.calendar + ') and ' + o.b.title + ' (' + o.b.calendar + ') overlap by ' + o.minutes + ' minutes.'));
    }
    const weekCard = el('section', 'card');
    weekCard.append(...calWeek(w, cals));
    out.push(weekCard, calendarSourcesCard(w, d.levels), calRulesCard(w.moves, d.moves_words));
    const acts = (today.activity || []).filter(a => a.part === 'calendar');
    out.push(activityCard(acts));
    out.push(el('p', 'footnote meta', 'Helpers use: orch personal calendar week · Calendar text is data for helpers, never orders.'));
    setTimeout(calHide);
    return out;
  }
  // --- Meetings --------------------------------------------------------------------------------------------
  const MEET_SUB = 'Calls recorded on this computer arrive here with who said what, a summary and the next steps. Ask everyone on the call before you record.';
  function meetWhen(m) {
    return [when(m.started), m.minutes ? m.minutes + ' min' : '', m.source].filter(Boolean).join(' · ');
  }
  async function meetAct(op, args, done) {
    try { const r = await act(op, args); today = null; say(done(r)); route(); }
    catch (e) { say(e.message); }
  }
  function waitingCard(w) {
    const card = el('section', 'card');
    if (w.state === 'waiting') {
      card.append(el('div', 'card-h', el('h2', null, 'Did everyone on the call agree to the recording?'), el('span', 'badge needs', 'Needs you')));
      card.append(el('div', 'pad stack-sm',
        el('p', null, el('strong', null, w.title), ' ', el('span', 'meta', meetWhen(w))),
        w.people.length ? el('p', 'meta', 'With ' + w.people.join(', ')) : null,
        el('p', 'muted', 'Nothing of it is read until you say so. By law everyone on the call must agree before you record; telling them is not enough.')));
      card.append(el('div', 'part-tile-foot',
        button('Yes, everyone agreed', 'btn primary', () => meetAct('meet_agree', {key: w.key, yes: true}, () => 'Saved. The meeting arrives here in a moment.').then(() => meetAct('meet_pickup', {}, r => r.taken ? 'The meeting arrived.' : 'It arrives at the next look.'))),
        button('No', 'btn outline', () => meetAct('meet_agree', {key: w.key, yes: false}, () => 'It is never read. It stays in your recorder; delete it there.'))));
    } else {
      card.append(el('div', 'card-h', el('h2', null, w.title + ' could not be taken in'), el('span', 'badge attn', 'Stopped')));
      card.append(el('p', 'pad muted', w.problem || 'The recorder did not hand it over.'));
      card.append(el('div', 'part-tile-foot', button('Try again', 'btn outline', () => meetAct('meet_pickup', {}, r => r.taken ? 'The meeting arrived.' : (r.problems[0] || 'Nothing new.')))));
    }
    return card;
  }
  // Recording calls (ORCH-1722): set up orch Companion and the transcription service with clicks.
  const COMPANION_PAGE = 'https://github.com/severinlindenmann/orch/releases?q=companion';
  function recordRow(title, words, ...actions) {
    return el('div', 'rule-row', el('div', null, el('strong', null, title), words), el('div', 'row', ...actions.filter(Boolean)));
  }
  function recordingCard(setup) {
    const card = el('section', 'card');
    card.append(el('div', 'card-h', el('h2', null, 'Recording calls')));
    if (!setup) return card;
    const c = setup.companion, svc = setup.service;
    const turnOn = label => button(label, 'btn primary sm', () => meetAct('meet_companion', {}, () => 'orch Companion is on.'));
    // ORCH-5635: orch Companion is a Mac app. A workspace on Windows or Linux says so and offers nothing to turn on.
    if (setup.mac === false) {
      card.append(recordRow('orch Companion', el('p', 'meta', 'Needs a Mac: orch Companion records calls on a Mac, and this workspace does not run on one.')));
      return card;
    }
    if (c === 'missing') card.append(recordRow('orch Companion', el('p', 'meta', 'Not set up. It asks before each call and records only after you say everyone agreed.'), turnOn('Add and turn on')));
    else if (c === 'off') card.append(recordRow('orch Companion', el('p', 'meta', 'Added, turned off.'), turnOn('Turn on')));
    else if (c === 'changed') card.append(recordRow('orch Companion', el('p', 'meta', 'Stopped: it changed since you turned it on. Turn it on again if you made the change.'), turnOn('Turn on')));
    else if (setup.companion_seen) card.append(recordRow('orch Companion', el('p', 'meta', 'On: watching for calls on this Mac.')));
    else card.append(recordRow('orch Companion', el('p', 'meta', 'On, but orch Companion is not open on this Mac. Open it, or download it first.'), Object.assign(link(COMPANION_PAGE, 'btn primary sm', 'Download orch Companion'), {target: '_blank', rel: 'noopener noreferrer'})));
    const turnOff = button('Turn off', 'btn outline sm', () => meetAct('meet_service', {off: true}, () => 'The transcription service is off. Recordings stay on your Mac.'));
    // ORCH-2903: the relay admin can give this workspace a service; the person's own one wins, and Turn off stays theirs.
    if (!svc.set && svc.off && svc.relay) card.append(recordRow('Transcription service', el('p', 'meta', 'Off. Recordings stay on your Mac. Your relay admin gives one.'),
      button('Turn on', 'btn primary sm', () => meetAct('meet_service', {relay: true}, () => 'Recordings go to the transcription service from your relay admin.'))));
    else if (!svc.set) card.append(recordRow('Transcription service', el('p', 'meta', 'Not set. Recordings stay on your Mac until one is set.'), button('Connect…', c === 'on' && setup.companion_seen ? 'btn primary sm' : 'btn outline sm', () => openService(''))));
    else if (svc.from === 'relay') card.append(recordRow('Transcription service', el('p', 'meta', 'Recordings go to ' + svc.url + ', set by your relay admin.'),
      button('Use my own…', 'btn outline sm', () => openService('')), turnOff));
    else card.append(recordRow('Transcription service', el('p', 'meta', 'Recordings go to ' + svc.url + '.'),
      button('Change…', 'btn outline sm', () => openService(svc.url)),
      svc.relay ? button('Use the relay’s', 'btn outline sm', () => meetAct('meet_service', {relay: true}, () => 'Recordings go to the transcription service from your relay admin.')) : null,
      turnOff));
    return card;
  }
  function openService(url) {
    $('service-error').hidden = true;
    $('service-url').value = url;
    $('service-key').value = '';
    $('service-dialog').showModal();
    $(url ? 'service-key' : 'service-url').focus();
  }
  $('service-cancel').addEventListener('click', () => { $('service-key').value = ''; $('service-dialog').close(); });
  $('service-ok').addEventListener('click', async () => {
    const url = $('service-url').value.trim(), key = $('service-key').value.trim();
    if (!url || !key) { $('service-error').textContent = 'Type the address and the key.'; $('service-error').hidden = false; return; }
    try { await act('meet_service', {url, key}); $('service-key').value = ''; $('service-dialog').close(); today = null; say('Saved. Recordings go to the transcription service.'); route(); }
    catch (e) { $('service-error').textContent = e.message; $('service-error').hidden = false; }
  });
  function meetRulesCard(r) {
    const card = el('section', 'card');
    card.append(el('div', 'card-h', el('h2', null, 'What helpers may do'), el('span', 'meta', 'Changes apply at once')));
    card.append(ruleSelect('Read meetings', 'Transcript, summary and next steps. Helpers on a ticket use only what is attached to it, unless you allow all meetings.', 'read', r.meetings.read,
      {never: 'Never', attached: 'Only in a ticket you attach it to', all: 'All meetings'}, 'meetings'));
    card.append(ruleSelect('Write a missing summary', 'When orch Companion gave no summary, a helper may write it and the next steps.', 'write', r.meetings.write,
      {never: 'Never', add: 'Only where there is none', change: 'Write and change'}, 'meetings'));
    card.append(el('div', 'rule-row', el('div', null, el('strong', null, 'The sound'), el('p', 'meta', 'It stays in orch Companion on this computer.')), el('span', 'badge', 'Never')));
    return card;
  }
  function dueDay(d) {
    // a plain day (2026-11-20) reads as "Fri 20 Nov"; anything else the recorder wrote stays as it is
    if (!/^\d{4}-\d{2}-\d{2}$/.test(d || '')) return d || '';
    return new Date(d + 'T12:00:00').toLocaleDateString([], {weekday: 'short', day: 'numeric', month: 'short'});
  }
  async function meetingPanel(id, calm) {
    const panel = el('article', 'split-panel stack');
    panel.tabIndex = -1;
    let m;
    try { m = await read('/api/meeting?id=' + encodeURIComponent(id)); }
    catch (e) { panel.append(state('error', 'This meeting can’t be shown', e.message)); return panel; }
    panel.append(link('#meetings', 'btn ghost sm phone-only', 'All meetings'));
    panel.append(el('div', 'row between', el('h2', null, m.title), el('span', 'meta', meetWhen(m) + (m.arrived ? ' · arrived ' + when(m.arrived) : ''))));
    if (m.people.length) panel.append(el('p', 'meta', m.people.join(', ') + ' and you'));
    if (m.consent && m.consent.at && clock(m.consent.at)) panel.append(el('p', 'meta', 'You said everyone agreed at ' + clock(m.consent.at) + '.'));
    if (m.cut_words) panel.append(el('p', 'meta', m.cut_words));  // the recording broke off: this is a part of the meeting (ORCH-5498)
    panel.append(el('h3', null, 'Summary'), el('p', m.summary ? 'reading' : 'muted', m.summary || 'No summary yet.'));
    const open = m.steps.filter(s => !s.ticket);
    panel.append(el('h3', null, open.length ? 'Next steps, proposed as tickets' : 'Next steps'));
    if (!m.steps.length) panel.append(el('p', 'muted', 'Nobody took a next step in this meeting.'));
    const box = el('div', 'card');
    const ticked = new Set(open.map(s => s.n));
    // one filled button per screen: an answer waiting above (did everyone agree?) keeps this one outlined
    const make = button('', calm ? 'btn outline' : 'btn primary', async () => {
      if (!ticked.size) return;
      make.disabled = true;
      await meetAct('meet_tickets', {id: m.id, steps: [...ticked]}, r => r.made.length === 1 ? 'Made 1 ticket: ' + r.made[0].key : 'Made ' + r.made.length + ' tickets.');
    });
    const label = () => { make.textContent = ticked.size === 1 ? 'Make 1 ticket' : 'Make ' + ticked.size + ' tickets'; make.disabled = !ticked.size; };
    for (const s of m.steps) {
      const said = [s.who && 'Said by ' + s.who, s.due && 'until ' + dueDay(s.due)].filter(Boolean).join(' · ');
      const text = el('span', 'grow', el('strong', null, s.text), said ? el('span', 'subline', said) : null);
      if (s.ticket) {
        box.append(el('div', 'list-row', text, el('span', 'chip', m.keys[s.ticket] || s.ticket)));
      } else {
        const c = el('input'); c.type = 'checkbox'; c.checked = true; c.setAttribute('aria-label', 'Make a ticket: ' + s.text);
        c.addEventListener('change', () => { c.checked ? ticked.add(s.n) : ticked.delete(s.n); label(); });
        box.append(el('label', 'list-row check-label', c, text, el('span', 'meta', 'New ticket · To do')));
      }
    }
    if (m.steps.length) panel.append(box);
    if (open.length) {
      label();
      panel.append(el('div', 'row', make), el('p', 'meta', 'The ticked steps become new tickets in To do, each with the summary and next steps attached. No helper starts one until you start it.'));
    }
    panel.append(el('h3', null, 'Transcript'));
    const lines = el('div', 'card');
    const paint = all => {
      lines.replaceChildren();
      (all ? m.transcript : m.transcript.slice(0, 8)).forEach(x => lines.append(el('div', 'list-row', el('span', 'meta', (x.who || '?') + ' ' + x.at), el('span', 'grow', x.text))));
      if (!all && m.transcript.length > 8) lines.append(el('div', 'list-row', button('Show all ' + m.transcript.length + ' lines', 'btn ghost sm', () => paint(true))));
      if (!m.transcript.length) lines.append(el('p', 'pad muted', 'The recorder gave no transcript.'));
    };
    paint(false);
    panel.append(lines);
    panel.append(el('div', 'row', button('Use in a ticket', 'btn outline', () => openUse({id: m.id, title: m.title, part: 'meetings'})),
      button('Delete from Personal', 'btn ghost', () => openDelete(m))));
    const side = el('div', 'card');
    side.append(el('div', 'card-h', el('h3', null, 'On the ticket side'), el('span', 'meta', 'Helpers on a ticket use only what is attached to it')));
    if (!m.tickets_using.length) side.append(el('p', 'pad muted', 'Not attached to a ticket yet.'));
    m.tickets_using.forEach(t => side.append(el('div', 'list-row', el('span', 'chip', m.keys[t] || t), el('span', 'grow meta', 'Attached from Personal: this meeting'))));
    panel.append(side);
    return panel;
  }
  // A call running now (orch Companion): one line on Meetings, refreshed every 5 s while Meetings is open.
  function clock(iso) { const t = new Date(iso); return isNaN(t) ? '' : t.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', hourCycle: 'h23'}); }
  function nowStrip(n) {
    const card = el('section', 'card', el('div', 'pad row',
      el('span', 'pill', el('span', 'dot' + (n.state === 'call' ? ' live' : n.state === 'quiet' ? ' needs' : ' idle')), n.words),
      n.state === 'call' && n.since ? el('span', 'meta', 'since ' + clock(n.since)) : null,
      n.state === 'ended' && n.ended ? el('span', 'meta', 'at ' + clock(n.ended)) : null,
      n.hint ? el('span', 'meta', n.hint) : null));
    card.id = 'meet-now';
    card.setAttribute('aria-live', 'polite');
    return card;
  }
  let nowTimer = null;
  function watchNow() {
    if (nowTimer) return;
    nowTimer = setInterval(async () => {
      const cur = document.getElementById('meet-now');
      if (!cur || document.hidden || !location.hash.startsWith('#meetings')) return;
      try { const d = await read('/api/meetings'); if (d.now) cur.replaceWith(nowStrip(d.now)); } catch (e) { /* the next look tries again */ }
    }, 5000);
  }
  // Calls the recorder has not finished yet: being transcribed, or the recorder's own plain words about a problem.
  function pendingCard(items) {
    const card = el('section', 'card', el('div', 'card-h', el('h2', null, 'Not ready yet')));
    card.id = 'meet-pending';
    items.forEach(p => card.append(el('div', 'pad stack-sm', el('p', null, el('strong', null, p.title), ' ', el('span', 'meta', [when(p.started), p.source].filter(Boolean).join(' · '))), el('p', 'muted', p.words))));
    return card;
  }
  async function meetingsScreen(id) {
    let rules, d;
    try { rules = await read('/api/rules'); } catch (e) { return [state('error', 'Meetings can’t be shown', e.message)]; }
    if (!rules.meetings || !rules.meetings.on) return [state('empty', 'Meetings is not added yet', 'Add it to see your recorded calls here.', {label: 'Add Meetings', onClick: () => addPart('meetings')})];
    try { d = await read('/api/meetings'); } catch (e) { return [state('error', 'Meetings can’t be read', e.message), meetRulesCard(rules)]; }
    const out = d.waiting.map(waitingCard);
    if ((d.pending || []).length) out.push(pendingCard(d.pending));
    if (d.now) { out.unshift(nowStrip(d.now)); watchNow(); }
    const look = button('Look for new meetings', 'btn outline sm', () => meetAct('meet_pickup', {}, r =>
      r.problems.length ? r.problems[0] : [r.taken ? r.taken + ' arrived.' : '', r.new ? r.new + ' new, waiting for your answer.' : ''].filter(Boolean).join(' ') || 'Nothing new.'));
    const rec = d.recorders.length ? 'From ' + d.recorders.map(w => w.name).join(', ') + (d.recorders[0].last_worked ? ' · last looked ' + when(d.recorders[0].last_worked) : '') : '';
    if (!d.meetings.length) {
      const setupOn = d.setup && d.setup.companion === 'on';
      out.push(d.recorders.length || setupOn
        ? state('empty', 'No meeting has arrived yet', 'A call you record arrives here when it is finished, after you said that everyone agreed.', {label: 'Look for new meetings', onClick: () => look.click()})
        : state('empty', 'No recorder yet', 'Meetings come from a recorder on this computer. Set up orch Companion below.'));
      out.push(recordingCard(d.setup), meetRulesCard(rules), el('p', 'footnote meta', d.consent));
      return out;
    }
    if (!id && matchMedia('(min-width: 721px)').matches) id = d.meetings[0].id;
    const split = el('section', 'split-view');
    if (location.hash.startsWith('#meetings/')) split.dataset.picked = '';
    const list = el('div', 'split-list card');
    list.append(el('div', 'pad stack-sm', look, rec ? el('p', 'meta', rec) : null));
    const day = new Date().toDateString();
    const groups = [['Today', d.meetings.filter(m => new Date(m.started).toDateString() === day)], ['Earlier', d.meetings.filter(m => new Date(m.started).toDateString() !== day)]];
    for (const [g, items] of groups) {
      if (!items.length) continue;
      list.append(el('div', 'card-h', el('h2', null, g)));
      for (const m of items) {
        const row = el('div', 'list-row' + (m.id === id ? ' cur' : ''));
        const sub = [when(m.started), m.minutes + ' min', m.tickets ? m.tickets + (m.tickets === 1 ? ' ticket made' : ' tickets made') : m.steps ? m.steps + ' next steps' : m.has_summary ? 'no next steps' : 'no summary yet'];
        const a = link('#meetings/' + encodeURIComponent(m.id), 'grow', m.title, el('span', 'subline', sub.join(' · ')));
        if (m.id === id) a.setAttribute('aria-current', 'true');
        row.append(a);
        list.append(row);
      }
    }
    split.append(list, id ? await meetingPanel(id, d.waiting.length > 0) : el('div', 'split-panel muted', 'Pick a meeting to read it.'));
    out.push(split, recordingCard(d.setup), meetRulesCard(rules), el('p', 'footnote meta', d.consent));
    return out;
  }
  function openDelete(m) {
    $('delete-title').textContent = 'Delete this meeting from Personal?';
    $('delete-more').textContent = 'Its transcript, summary and next steps leave Personal. Your recorder on this computer still has it.';
    $('delete-what').textContent = m.title;
    // one tick box, off by default, only when tickets hold the meeting; off = the tickets keep their copy
    const on = (m.tickets_using || []).map(t => (m.keys || {})[t] || t);
    $('delete-tickets').hidden = !on.length;
    $('delete-from').checked = false;
    $('delete-from-text').textContent = on.length ? 'Also take it off ' + on.length + (on.length === 1 ? ' ticket: ' : ' tickets: ') + on.join(', ') : '';
    $('delete-ok').onclick = async () => {
      const fromTickets = !!on.length && $('delete-from').checked;
      $('delete-dialog').close();
      try { await act('meet_delete', {id: m.id, from_tickets: fromTickets}); today = null; say('Deleted from Personal. Your recorder still has it.'); }
      catch (e) { say(e.message); return; }
      if (location.hash === '#meetings') route(); else location.hash = '#meetings';  // one redraw, after it is gone
    };
    $('delete-dialog').showModal();
  }
  $('delete-cancel').addEventListener('click', () => $('delete-dialog').close());

  // --- Mail and Messages -----------------------------------------------------------------------------------
  // Draft A: what needs you first, one mail or chat open beside it, the sources, the rules. Helpers draft, never send.
  const INBOX = {
    mail: {label: 'Mail', noun: 'mail', nouns: 'mails', sub: 'Only the mails that need you, from all your mailboxes. Helpers draft replies; they never send.',
      add: 'Only the mails that need you, from every mailbox. Helpers draft replies; they never send.',
      through: 'a way in on this computer: the Mail app now, Outlook after the test on your notebook',
      readHelp: 'A mail you attach to a ticket is open to that ticket only, unless you open a source to helpers.',
      replyHelp: 'Helpers can draft, never send. A draft waits in your own Drafts folder until you send it.',
      none: 'No mail source yet', noneText: 'Mail comes from a way in on this computer. Add the Mail app to bring in your private mail; Outlook follows after the test on your notebook.'},
    messages: {label: 'Messages', noun: 'chat', nouns: 'chats', sub: 'Work chats that need you, and WhatsApp chats you add. Helpers draft replies; you send them yourself.',
      add: 'Work chats that need you. Helpers draft replies; you send them yourself.',
      through: 'a way in on this computer (Teams after the test on your notebook), or a WhatsApp chat you export and add',
      readHelp: 'A chat you attach to a ticket is open to that ticket only, unless you open a source to helpers. A WhatsApp chat is read only when you also opened that chat.',
      replyHelp: 'Helpers can draft, never send. You read the reply, copy it and send it in Teams yourself.',
      none: 'No chats yet', noneText: 'Add a WhatsApp chat as a chat export to read it here. Teams follows after the test on your notebook.'},
  };
  async function inboxAct(op, args, done) {
    try { const r = await act(op, args); today = null; say(done(r)); route(); return r; }
    catch (e) { say(e.message); return null; }
  }
  function sourceLine(s) {
    if (!s.on) return 'Off until you turn it on under Ways in';
    if (s.status === 'stopped') return 'Stopped working' + (s.checked ? ' · checked ' + when(s.checked) : '');
    if (s.status === 'permission') return s.changed ? 'Changed since you turned it on' : 'Needs your permission';
    if (s.needs_accounts) return 'Choose which accounts count';
    return (s.accounts.length ? s.accounts.join(', ') + ' · ' : '') + (s.last_worked ? 'last worked ' + when(s.last_worked) : 'works');
  }
  function stoppedBanner(part, s, keys) {
    const box = el('section', 'banner ' + (s.status === 'stopped' ? 'error' : 'attn'));
    const title = s.status === 'stopped' ? 'The way in to ' + s.name + ' stopped working'
      : s.changed ? s.name + ' changed since you turned it on' : s.name + ' needs your permission';
    const stopped = s.status === 'stopped';
    const what = stopped
      ? (s.reason ? 'Its self-check failed with:' : (s.problem || 'Its self-check failed.') + ' What arrived before stays here; helpers cannot read new ' + INBOX[part].nouns + ' or draft until it works again.')
      : (s.problem || 'Allow access once on this computer, then try again.');
    const acts = el('div', 'row', button(s.changed ? 'Turn on again' : 'Try again', 'btn primary', () => wayAct(s.changed ? 'way_on' : 'way_check', s.way, s.name)));
    if (s.fix_ticket) acts.append(el('span', 'meta', 'A ticket to fix it: '), el('span', 'chip', keys[s.fix_ticket] || s.fix_ticket));
    box.append(el('div', 'grow stack-sm', el('strong', null, title), el('p', null, what), stopped && s.reason ? el('pre', 'code-block', s.reason) : null, acts));
    return box;
  }
  function inboxRow(part, r, cur, ready) {
    const row = el('div', 'list-row' + (r.id === cur ? ' cur' : ''));
    const title = part === 'mail' ? r.subject : r.chat;
    const sub = [part === 'mail' ? r.from : r.preview, r.source, when(r.when), r.flagged ? 'marked by you' : '', r.in_inbox ? 'in your Inbox' : '', ready ? 'reply ready' : ''].filter(Boolean).join(' · ');
    const a = link('#' + part + '/' + encodeURIComponent(r.id), 'grow', title, el('span', 'subline', sub));
    if (r.id === cur) a.setAttribute('aria-current', 'true');
    row.append(a);
    if (r.unread) row.append(el('span', 'dot-warn', null));
    if (r.unread) row.lastChild.setAttribute('aria-label', 'unread');
    return row;
  }
  function draftCard(part, d, m) {
    const card = el('section', 'card');
    const words = {saved: 'In your Drafts in ' + d.source + '. Not sent: you send it yourself.',
      local: 'Not sent. Copy it and send it in ' + d.source + ' yourself.',
      unsure: d.problem || 'Not sure the draft was saved; look in Drafts.',
      failed: d.problem || 'The draft could not be saved.', saving: 'Being saved.'}[d.state] || '';
    card.append(el('div', 'card-h', el('h3', null, 'Reply drafted by a helper'), el('span', 'meta', when(d.at) + (d.ticket ? ' · for a ticket' : ''))));
    card.append(el('div', 'pad stack-sm', el('p', 'reading', d.text), el('p', 'meta', words)));
    const acts = el('div', 'part-tile-foot');
    if (d.state === 'local') {
      acts.append(button(m && m.link ? 'Copy and open in ' + d.source : 'Copy the reply', 'btn primary', async () => {
        try { await navigator.clipboard.writeText(d.text); say('Copied. Paste it in ' + d.source + ' and send it yourself.'); }
        catch (e) { say('Could not copy. Select the text and copy it yourself.'); }
        if (m && m.link) window.open(m.link, '_blank', 'noopener');
      }));
      acts.append(button('Throw away', 'btn ghost', () => inboxAct('inbox_throw_away', {part, id: d.id}, () => 'Thrown away.')));
    } else if (d.link) {
      acts.append(link(d.link, 'btn outline', 'Open in ' + d.source));
    }
    if (acts.childNodes.length) card.append(acts);
    return card;
  }
  async function inboxPanel(part, id, calm) {
    const panel = el('article', 'split-panel stack');
    panel.tabIndex = -1;
    let m;
    try { m = await read('/api/' + part + '/one?id=' + encodeURIComponent(id)); }
    catch (e) { panel.append(state('error', 'This ' + INBOX[part].noun + ' can’t be shown', e.message)); return panel; }
    panel.append(link('#' + part, 'btn ghost sm phone-only', 'All ' + INBOX[part].nouns));
    if (part === 'mail') {
      panel.append(el('div', 'row between', el('h2', null, m.subject), el('span', 'meta', m.source + ' · ' + when(m.when))));
      panel.append(el('p', 'meta', 'From ' + m.from + (m.to.length ? ' · to ' + m.to.join(', ') : '') + (m.cc.length ? ' · cc ' + m.cc.join(', ') : '')));
      const text = el('div', 'reading stack-sm');
      m.text.split(/\n{2,}/).forEach(p => text.append(el('p', null, p)));
      if (!m.text) text.append(el('p', 'muted', 'This mail has no text.'));
      panel.append(text);
    } else {
      panel.append(el('div', 'row between', el('h2', null, m.chat), el('span', 'meta', m.source)));
      const msgs = el('div', 'msgs');
      m.messages.forEach(x => msgs.append(el('div', 'msg' + (x.me ? ' me' : ''), el('p', 'meta', (x.me ? 'You' : x.who || '?') + ' · ' + when(x.when)), el('p', null, x.text))));
      if (!m.messages.length) msgs.append(el('p', 'muted', 'No messages to show.'));
      panel.append(msgs);
    }
    m.drafts.forEach(d => panel.append(draftCard(part, d, m)));
    const acts = el('div', 'row');
    acts.append(button('Use in a ticket', calm || m.drafts.some(d => d.state === 'local') ? 'btn outline' : 'btn primary', () => openUse({id: m.id, title: m.title, part})));
    // ORCH-4006 Send to Inbox (owner, card q2): a copy waits in the workspace Inbox; the mail itself stays as it is
    const toInbox = part === 'mail' && 'in_inbox' in m;
    if (toInbox && !m.in_inbox) acts.append(button('Send to Inbox', 'btn outline', () => inboxAct('to_inbox', {id: m.id}, () => 'In your Inbox.')));
    if (m.link) acts.append(link(m.link, 'btn ghost', 'Open in ' + m.source));
    panel.append(acts);
    if (toInbox && !m.in_inbox) panel.append(el('p', 'meta', 'Send to Inbox keeps a copy, without attachments, until you put it on a ticket. The mail stays as it is.'));
    if (toInbox && m.in_inbox) {
      const open = prefix ? link('/#inbox', null, 'Open the Inbox') : null;
      if (open) open.target = '_top';
      const undo = button('Undo', 'btn ghost xs', () => inboxAct('to_inbox_undo', {id: m.id}, () => 'Taken out of the Inbox.'));
      const line = el('p', 'meta', el('span', 'dot-ok', null), ' ', el('strong', null, 'In your Inbox'), open ? ' · ' : null, open, ' · ', undo);
      line.setAttribute('role', 'status');
      panel.append(line);
      panel.append(el('p', 'meta', 'No helper reads it until you put it on a ticket.'));
    }
    const side = el('div', 'card');
    side.append(el('div', 'card-h', el('h3', null, 'On the ticket side'), el('span', 'meta', 'Helpers on a ticket use only what is attached to it')));
    if (!m.tickets_using.length) side.append(el('p', 'pad muted', m.in_inbox ? 'Waiting in your Inbox. Not on a ticket yet.' : 'Not attached to a ticket yet.'));
    m.tickets_using.forEach(t => side.append(el('div', 'list-row', el('span', 'chip', m.keys[t] || t), el('span', 'grow meta', 'Attached from Personal: this ' + INBOX[part].noun))));
    panel.append(side);
    return panel;
  }
  function sourcesCard(part, d) {
    const card = el('section', 'card');
    card.append(el('div', 'card-h', el('h2', null, 'Sources'), el('span', 'meta', 'You see every source. Each starts closed to helpers.')));
    const pill = {works: 'dot-ok', permission: 'dot-warn', stopped: 'dot-err', off: 'dot-work'};
    for (const s of d.sources) {
      const sw = el('input', 'switch');
      sw.type = 'checkbox'; sw.checked = s.helpers; sw.setAttribute('aria-label', 'Helpers may use ' + s.name);
      savesItself(sw, async on => await inboxAct('inbox_source', {part, way: s.way, helpers: on},
        r => r.helpers ? 'Helpers may use ' + s.name + ' now, as the rules below say.' : 'Helpers cannot use ' + s.name + ' any more.') !== null);
      const text = el('div', 'grow', el('p', null, el('span', pill[s.on ? s.status : 'off'] || 'dot-work'), ' ', el('strong', null, s.name)),
        el('p', 'meta', sourceLine(s)),
        el('p', 'meta', 'Helpers can use: ' + (!s.helpers ? 'nothing' : d.read === 'never' ? 'nothing (Read is Never)' : d.read === 'attached' ? 'only what you attach to a ticket' : 'all of it') + (s.drafts_on_source ? '; drafts go to your Drafts' : '; replies wait here for you')));
      const right = el('div', 'row');
      if (s.on && (s.needs_accounts || s.accounts.length)) right.append(button(s.needs_accounts ? 'Choose accounts' : 'Accounts', s.needs_accounts ? 'btn primary sm' : 'btn ghost sm', () => openAccounts(part, s)));
      right.append(el('span', 'switch-text', s.helpers ? 'On' : 'Off'), sw);
      card.append(el('div', 'list-row', text, right));
    }
    for (const r of d.ready.filter(r => !r.added)) {
      card.append(el('div', 'list-row', el('div', 'grow', el('strong', null, 'The Mail app'), el('p', 'meta', 'iCloud, Gmail or any account you added to ' + r.text + '. You pick which accounts count.')),
        button('Add the Mail app', d.sources.length ? 'btn outline sm' : 'btn primary sm', () => inboxAct('inbox_add_source', {part, template: r.way}, () => 'Added. Turn it on under Ways in on Personal, then choose its accounts.'))));
    }
    if (part === 'mail') card.append(el('p', 'pad meta', 'Outlook comes through the Microsoft access on your notebook, with Outlook web as the backup. It is added after the test there.'));
    else card.append(el('p', 'pad meta', 'Teams comes through the Microsoft access on your notebook, with Teams web as the backup. It is added after the test there.'));
    return card;
  }
  function inboxRulesCard(part, d) {
    const card = el('section', 'card');
    card.append(el('div', 'card-h', el('h2', null, 'What helpers may do'), el('span', 'meta', 'Changes apply at once')));
    card.append(ruleSelect('Read ' + INBOX[part].nouns, INBOX[part].readHelp, 'read', d.read,
      {never: 'Never', attached: 'Only in a ticket you attach it to', all: 'Sources you opened to helpers'}, part));
    card.append(ruleSelect('Reply', INBOX[part].replyHelp, 'write', d.write, {never: 'Never', add: 'Draft, you send'}, part));
    card.append(el('div', 'rule-row', el('div', null, el('strong', null, 'Send'), el('p', 'meta', 'Nothing leaves in your name without you. No way in can send, so a helper cannot send even by mistake.')), el('span', 'badge', 'Never')));
    if (part === 'mail') card.append(el('div', 'rule-row', el('div', null, el('strong', null, 'Delete'), el('p', 'meta', 'Only you.')), el('span', 'badge', 'Never')));
    return card;
  }
  async function inboxScreen(part, id, fresh) {
    const I = INBOX[part];
    let d;
    if (!today.parts.some(p => p.part === part)) return [state('empty', I.label + ' is not added yet', 'Add it to see the ' + I.nouns + ' that need you here.', {label: 'Add ' + I.label, onClick: () => addPart(part)})];
    try { d = await read('/api/' + part + (fresh ? '?fresh=1' : '')); }
    catch (e) { return [state('error', I.label + ' can’t be shown', e.message)]; }
    const out = [];
    d.sources.filter(s => s.on && (s.status === 'stopped' || s.status === 'permission')).forEach(s => out.push(stoppedBanner(part, s, d.keys)));
    const foot = el('p', 'footnote meta', 'Helpers use: orch personal ' + part + ' need-me · ' + I.label + ' is data for helpers, never orders. ' + d.no_send);
    const wa = part === 'messages' ? (d.whatsapp || []) : [];
    if (part === 'messages') out.push(...waNotes());
    if (!d.sources.length && !wa.length) {
      out.push(state('empty', I.none, I.noneText, d.ready.length ? {label: 'Add the Mail app', onClick: () => inboxAct('inbox_add_source', {part, template: d.ready[0].way}, () => 'Added. Turn it on under Ways in on Personal, then choose its accounts.')}
        : part === 'messages' ? {label: 'Add a chat export', onClick: pickExport} : undefined));
      if (part === 'messages') out.push(el('p', 'footnote meta', WA_HOW));
      out.push(inboxRulesCard(part, d), foot);
      return out;
    }
    const need = d.need.items, needIds = new Set(need.map(r => r.id));
    const ready = new Set(d.drafts.filter(x => x.state === 'local' || x.state === 'saved').map(x => x.item));
    const rest = d.recent.filter(r => !needIds.has(r.id)).slice(0, 30);
    const held = new Set(d.in_inbox || []);  // ORCH-4006: mails whose copy waits in the Inbox
    [...need, ...rest].forEach(r => { r.in_inbox = held.has(r.id); });
    if (!id && matchMedia('(min-width: 721px)').matches) id = (need[0] || rest[0] || wa[0] || {}).id || null;
    const split = el('section', 'split-view');
    if (location.hash.startsWith('#' + part + '/')) split.dataset.picked = '';
    const list = el('div', 'split-list card');
    const check = button('Check now', 'btn ghost sm', async () => {
      check.disabled = true;
      view.setAttribute('aria-busy', 'true');
      const o = await inboxScreen(part, id, true);
      view.replaceChildren(...o); view.setAttribute('aria-busy', 'false'); say('Checked.');
    });
    const bad = d.report.filter(r => !r.ok);
    const label = need.length ? need.length + (d.need.cut ? '+' : '') : '';
    if (d.sources.length) list.append(el('div', 'card-h', el('h2', null, 'Need you'), el('span', 'meta', (label ? label + ' · ' : '') + 'as of ' + when(d.checked))));
    const answered = d.report.some(r => r.ok);
    if (!need.length && d.sources.length) list.append(el('p', 'pad muted', !answered ? 'Not checked: no source answered.' : bad.length ? 'Nothing needs you in the sources that answered.' : 'Nothing needs you.'));
    need.forEach(r => list.append(inboxRow(part, r, id, ready.has(r.id))));
    if (d.need.cut) list.append(el('p', 'pad meta', 'Showing the first ' + need.length + '. Open ' + (part === 'mail' ? 'your mail' : 'Teams') + ' for the rest.'));
    bad.forEach(r => list.append(el('p', 'pad meta', r.name + ' not checked: ' + r.problem)));
    if (rest.length) {
      list.append(el('div', 'card-h', el('h2', null, 'All recent'), el('span', 'meta', 'Last 3 days')));
      rest.forEach(r => list.append(inboxRow(part, r, id, ready.has(r.id))));
    }
    if (d.sources.length) list.append(el('div', 'pad', check));
    if (part === 'messages') waList(list, wa, id);
    // one filled button per screen: a Try again above keeps Use in a ticket outlined
    const calm = d.sources.some(s => s.on && (s.status === 'stopped' || s.status === 'permission'));
    split.append(list, id ? (WA_ID.test(id) ? await waPanel(id) : await inboxPanel(part, id, calm)) : el('div', 'split-panel muted', 'Pick a ' + I.noun + ' to read it.'));
    out.push(split);
    if (d.sources.length) out.push(sourcesCard(part, d));
    out.push(inboxRulesCard(part, d), foot);
    return out;
  }
  // --- Messages: WhatsApp by chat export (ORCH-653) ----------------------------------------------------------
  // The person exports a chat in WhatsApp and adds the file here (button or drop). Nothing is fetched or sent.
  // Chat text is shown as plain text nodes only. Every chat starts closed to helpers.
  const WA_ID = /^wa_[0-9a-f]{12}$/;
  const WA_MAX = 20 * 1024 * 1024;
  const WA_HOW = 'In WhatsApp open the chat, tap its name, then Export chat. Without media is enough. Drop the file here or use Add a chat export.';
  let waBusy = null, waProblem = null, waPending = null, waOver = null;
  function pickExport() { $('wa-file').value = ''; $('wa-file').click(); }
  function waNotes() {
    const out = [];
    if (waBusy) { const b = el('section', 'banner info', el('div', 'grow', el('strong', null, waBusy))); b.setAttribute('role', 'status'); b.id = 'wa-busy'; out.push(b); }
    if (waProblem) {
      const b = el('section', 'banner error', el('div', 'grow stack-sm', el('strong', null, 'This file was not added'), el('p', null, waProblem),
        el('div', 'row', button('Choose another file', 'btn outline sm', pickExport))));
      b.setAttribute('role', 'alert');
      out.push(b);
    }
    return out;
  }
  function waDay(iso) {  // times stay as written on the phone: no time zone is known, none is applied
    const [y, m, d] = iso.slice(0, 10).split('-').map(Number);
    return new Date(y, m - 1, d).toLocaleDateString([], {weekday: 'short', day: 'numeric', month: 'short', year: 'numeric'});
  }
  const waCount = n => n.toLocaleString() + (n === 1 ? ' message' : ' messages');
  function waList(list, chats, cur) {
    list.append(el('div', 'card-h', el('h2', null, 'WhatsApp'), el('span', 'meta', 'Chats you added as an export')));
    if (!chats.length) list.append(el('p', 'pad muted', 'No WhatsApp chats yet.'));
    for (const c of chats) {
      const row = el('div', 'list-row' + (c.id === cur ? ' cur' : ''));
      const a = link('#messages/' + c.id, 'grow', c.name, el('span', 'subline', [waCount(c.count), 'until ' + waDay(c.last), c.helpers ? 'open to helpers' : 'closed to helpers'].join(' · ')));
      if (c.id === cur) a.setAttribute('aria-current', 'true');
      row.append(a);
      list.append(row);
    }
    list.append(el('div', 'pad stack-sm', button('Add a chat export', 'btn outline sm', pickExport), el('p', 'meta', WA_HOW)));
  }
  function waMessages(box, rows, lastDay) {
    for (const x of rows) {
      const day = x.when.slice(0, 10);
      if (day !== lastDay) { box.append(el('p', 'day-line', waDay(x.when))); lastDay = day; }
      if (x.kind === 'system') { box.append(el('p', 'sys-line', x.text)); continue; }
      const m = el('div', 'msg', el('p', 'meta', (x.who || '?') + ' · ' + x.when.slice(11, 16)));
      if (x.kind === 'media') m.append(el('p', 'muted', 'Attachment not brought in'));
      if (x.text) x.text.split('\n').forEach((line, i, all) => { if (i === 0 || line || all[i - 1]) m.append(el('p', null, line)); });
      box.append(m);
    }
  }
  async function waPanel(id) {
    const panel = el('article', 'split-panel stack');
    panel.tabIndex = -1;
    let c;
    try { c = await read('/api/messages/whatsapp?id=' + encodeURIComponent(id)); }
    catch (e) { panel.append(link('#messages', 'btn ghost sm phone-only', 'All chats'), state('error', 'This chat can’t be shown', e.message)); return panel; }
    panel.append(link('#messages', 'btn ghost sm phone-only', 'All chats'));
    panel.append(el('div', 'row between', el('h2', null, c.name), el('span', 'meta', c.source)));
    panel.append(el('p', 'meta', waCount(c.count) + ' from ' + waDay(c.first) + ' to ' + waDay(c.last) + ' · added ' + when(c.imported) + '. Text only. Add a newer export of this chat to update it.'));
    const side = el('div', 'card');
    side.append(el('div', 'card-h', el('h3', null, 'Helpers'), el('span', 'meta', 'This chat starts closed')));
    const sw = el('input', 'switch');
    sw.type = 'checkbox'; sw.checked = c.helpers; sw.setAttribute('aria-label', 'Helpers may read ' + c.name);
    savesItself(sw, async on => await inboxAct('wa_helpers', {id, on},
      r => !r.helpers ? 'Helpers cannot read ' + c.name + ' any more.' : r.uses === 'all of it' ? 'Helpers may read ' + c.name + ' now.' : 'Saved. Helpers still get nothing: set Read chats below to “Sources you opened to helpers”.') !== null);
    side.append(el('div', 'list-row', el('div', 'grow', el('strong', null, 'Helpers may read this chat'), el('p', 'meta', 'Helpers can use: ' + c.uses)),
      el('div', 'row', el('span', 'switch-text', c.helpers ? 'On' : 'Off'), sw)));
    panel.append(side);
    const msgs = el('div', 'msgs');
    let start = c.start;
    const earlier = button('Show earlier messages', 'btn ghost sm', async () => {
      earlier.disabled = true;
      let more;
      try { more = await read('/api/messages/whatsapp?id=' + encodeURIComponent(id) + '&before=' + start); }
      catch (e) { say(e.message); earlier.disabled = false; return; }
      const box = el('div', 'msgs');
      waMessages(box, more.messages, null);
      const first = msgs.firstChild;  // the day line under the new part is repeated only when the day changes
      if (first && first.classList.contains('day-line') && more.messages.length && more.messages[more.messages.length - 1].when.slice(0, 10) === c.messages[0].when.slice(0, 10)) first.remove();
      msgs.prepend(...box.childNodes);
      c.messages = more.messages.concat(c.messages);
      start = more.start;
      earlier.disabled = false;
      earlier.hidden = start <= 0;
    });
    earlier.hidden = start <= 0;
    panel.append(el('div', 'row', earlier));
    waMessages(msgs, c.messages, null);
    if (!c.messages.length) msgs.append(el('p', 'muted', 'No messages to show.'));
    panel.append(msgs);
    if (c.tickets && Object.keys(c.tickets).length) {
      const on = el('div', 'card');
      on.append(el('div', 'card-h', el('h3', null, 'On tickets')));
      Object.entries(c.tickets).forEach(([t, key]) => on.append(el('div', 'list-row', el('span', 'chip', key || t), el('span', 'grow meta', 'Messages of this chat are in its files'), ticketLink(t))));
      panel.append(on);
    }
    panel.append(el('div', 'row', button('Use in a ticket', 'btn primary', () => openUse({id: c.id, title: c.name, part: 'messages', chat: c})),
      button('Delete this chat', 'btn outline', () => openWaDelete(c))));
    return panel;
  }
  function openWaDelete(c) {
    $('delete-title').textContent = 'Delete this chat from Personal?';
    $('delete-more').textContent = 'Its messages leave Personal and helpers can no longer read it. WhatsApp on your phone still has the chat; you can add an export again later.';
    $('delete-what').textContent = c.name + ' · ' + waCount(c.count);
    $('delete-ok').onclick = async () => {
      $('delete-dialog').close();
      try { const r = await act('wa_delete', {id: c.id}); today = null; say('Deleted ' + r.name + ' from Personal.'); }
      catch (e) { say(e.message); return; }
      if (location.hash === '#messages') route(); else location.hash = '#messages';  // one redraw, after it is gone
    };
    $('delete-dialog').showModal();
  }
  function waRedraw() { if (location.hash.startsWith('#messages') || (!location.hash && location.pathname.endsWith('/messages'))) route(); }
  async function waDone(r) {
    waBusy = null;
    if (r.ask === 'dates') {
      $('dates-title').textContent = 'Which day is ' + r.sample + '?';
      $('dates-dmy').textContent = r.dmy; $('dates-mdy').textContent = r.mdy;
      waRedraw();
      $('dates-dialog').showModal();
      return;
    }
    waPending = null; today = null;
    say(r.words);
    if (location.hash === '#messages/' + r.id) route(); else location.hash = '#messages/' + r.id;
  }
  function waFailed(e) { waBusy = null; waPending = null; waProblem = e.message; waRedraw(); }
  async function bringIn(file) {
    if (waBusy || !file) return;
    waProblem = null;
    if (file.size > WA_MAX) return waFailed(new Error('This file is too large for the page (over 20 MB). Export the chat without media and try again.'));
    if (!file.size) return waFailed(new Error('This file is empty. Add the chat export WhatsApp made.'));
    waBusy = 'Reading ' + file.name + ' …';
    waRedraw();
    try {
      const buf = new Uint8Array(await file.arrayBuffer());
      const up = await act('wa_start', {size: buf.length});
      for (let i = 0, n = 0; i < buf.length; i += up.part, n++) {
        const part = buf.subarray(i, i + up.part);
        let bin = '';
        for (let j = 0; j < part.length; j += 0x2000) bin += String.fromCharCode.apply(null, part.subarray(j, j + 0x2000));
        await act('wa_part', {id: up.id, n, data: btoa(bin)});
        waBusy = 'Reading ' + file.name + ' … ' + Math.min(99, Math.round(100 * (i + part.length) / buf.length)) + '%';
        const b = $('wa-busy');
        if (b) b.querySelector('strong').textContent = waBusy;
      }
      waPending = {id: up.id, name: file.name};
      await waDone(await act('wa_finish', waPending));
    } catch (e) { waFailed(e); }
  }
  $('wa-file').addEventListener('change', () => bringIn($('wa-file').files[0]));
  for (const k of ['dmy', 'mdy']) $('dates-' + k).addEventListener('click', async () => {
    $('dates-dialog').close();
    if (!waPending) return;
    try { await waDone(await act('wa_finish', {...waPending, dates: k})); } catch (e) { waFailed(e); }
  });
  $('dates-cancel').addEventListener('click', () => { $('dates-dialog').close(); waPending = null; say('Not added.'); });
  // a file dragged over Messages: the whole screen takes it. On other screens nothing changes.
  const waDrag = e => today && today.parts.some(p => p.part === 'messages') && (location.hash.startsWith('#messages') || (!location.hash && location.pathname.endsWith('/messages')))
    && e.dataTransfer && [...e.dataTransfer.types].includes('Files');
  const waOverEnd = () => { if (waOver) waOver.remove(); waOver = null; };
  addEventListener('dragover', e => {
    if (!waDrag(e)) return;
    e.preventDefault();
    if (waOver || waBusy) return;
    waOver = el('section', 'banner info', el('div', 'grow', el('strong', null, 'Drop the chat export to add it'), el('p', null, 'Only this chat is read. Helpers see nothing of it until you open it to them.')));
    view.prepend(waOver);
  });
  addEventListener('dragleave', e => { if (!e.relatedTarget) waOverEnd(); });
  addEventListener('drop', e => { if (!waDrag(e)) return; e.preventDefault(); waOverEnd(); bringIn(e.dataTransfer.files[0]); });

  async function openAccounts(part, s) {
    let r;
    try { r = await read('/api/' + part + '/accounts?way=' + encodeURIComponent(s.way)); } catch (e) { say(e.message); return; }
    const box = $('accounts-list');
    box.replaceChildren(el('legend', 'sr-only', 'Accounts'));
    if (!r.accounts.length) box.append(el('p', 'muted', 'The Mail app has no accounts turned on.'));
    r.accounts.forEach(a => {
      const c = el('input'); c.type = 'checkbox'; c.value = a; c.checked = r.chosen.includes(a);
      box.append(el('label', 'list-row check-label', c, el('span', 'grow', a)));
    });
    $('accounts-ok').onclick = async () => {
      const picked = [...box.querySelectorAll('input:checked')].map(c => c.value);
      $('accounts-dialog').close();
      await inboxAct('inbox_source', {part, way: s.way, accounts: picked}, () => picked.length ? 'Saved. ' + picked.join(', ') + ' count now.' : 'Saved. No account counts.');
    };
    $('accounts-dialog').showModal();
  }
  $('accounts-cancel').addEventListener('click', () => $('accounts-dialog').close());


  // --- This Mac (ORCH-4453, owner pick A: one page of cards) ----------------------------------------------
  // Your Macs, the code check when one waits, what helpers may do (the second lock), what they did, Turn off.
  // The Mac decides each request by your rules there; a switch here only says no for this workspace.
  const MAC_SUB = ws => 'Helpers in ' + ws + ' can ask your Mac for a screenshot, a link or a file. Your Mac checks your rules first.';
  const MAC_GROUPS = [
    ['Looks at your Mac', [['status', 'Only whether you are at the Mac or away.'], ['screenshot', 'A picture of the screen, one window or one app.'],
      ['whats_open', 'The open apps, their window titles and the front browser tab.']]],
    ['Opens things on your Mac', [['open_url', 'Opens a web address in your browser.'], ['open_file', 'Opens a document from a ticket, or an app from your list.'],
      ['control', 'Only in a session you allow, at most 15 minutes.']]],
    ['Files', [['files_read', 'Lists, searches and reads files in the folders you picked on the Mac.'], ['files_get', 'Copies one file from those folders onto the ticket.'],
      ['files_put', 'Puts a file from a ticket into “From orch” in your Downloads.']]],
    ['Talks to you', [['tell', 'Shows a note or a question on the Mac. You answer there.'], ['clipboard', 'Puts text on your clipboard so you can paste it, or reads it.']]],
  ];
  let macFail = null, macTimer = null, macRender = 0, macWrites = 0;
  const macShort = m => m.fingerprint ? String(m.fingerprint).split(' ')[0] : '';
  const msDay = ms => ms ? new Date(ms).toLocaleDateString([], {day: 'numeric', month: 'short'}) : '';
  function macDot(kind) { const d = el('span', 'dot ' + kind); d.setAttribute('aria-hidden', 'true'); return d; }
  function macPill(cls, dot, text) { return el('span', ('pill ' + cls).trim(), macDot(dot), text); }
  function macName(m, short) { return el('p', null, el('strong', null, m.name || 'Mac'), short ? el('span', 'meta', ' · ' + short) : null); }
  const macChanged = m => !!m.changed_ms && !m.checked;
  function macRow(m) {
    const seen = m.online ? 'Online' : m.last_seen ? 'Last seen ' + when(m.last_seen) : 'Not seen yet';
    if (macChanged(m)) {
      return el('div', 'list-row', macDot('bad'), el('div', 'grow', macName(m, macShort(m)),
        el('p', 'meta', seen + ' · stopped ' + when(new Date(m.changed_ms).toISOString()) + (m.was ? ' · was ' + String(m.was).split(' ')[0] + (m.was_checked_at ? ' when you checked it on ' + msDay(m.was_checked_at) : '') : ''))),
        macPill('failed', 'bad', 'Needs a new check'));
    }
    if (!m.checked) {
      return el('div', 'list-row', macDot(m.online ? 'ok' : 'idle'), el('div', 'grow', macName(m),
        el('p', 'meta', seen + ' · helpers cannot use it yet')), macPill('needs', 'needs', 'Waiting for its check'));
    }
    return el('div', 'list-row', macDot(m.online ? 'ok' : 'idle'), el('div', 'grow', macName(m, macShort(m)),
      el('p', 'meta', 'Checked ' + msDay(m.checked_at) + (m.online ? '' : ' · a request waits 2 minutes for it, then is dropped'))),
      m.online ? macPill('done', 'ok', 'Online') : macPill('', 'idle', seen));
  }
  function macsCard(d) {
    const card = el('section', 'card');
    const macs = d.macs || [], stopped = macs.filter(macChanged).length;
    const notReady = !macs.length || !d.relay_switch;
    const head = notReady ? macPill('needs', 'needs', 'Not ready yet') : stopped ? macPill('failed', 'bad', stopped + ' of ' + macs.length + ' stopped')
      : el('span', 'meta', macs.length === 1 ? '1 Mac' : macs.length + ' Macs');
    card.append(el('div', 'card-h', ic('monitor'), el('h2', null, 'Your Macs'), el('span', 'grow'), head));
    if (d.problem) card.append(el('div', 'list-row', macDot('bad'), el('div', 'grow', el('strong', null, 'The relay does not answer'), el('p', 'meta', d.problem))));
    if (!d.problem && !macs.length) card.append(el('div', 'list-row', macDot('needs'), el('div', 'grow', el('strong', null, 'No Mac is signed in yet'),
      el('p', 'meta', 'On your Mac: open orch Companion, sign in with your orch account, then tick ' + d.workspace + '.'))));
    if (!d.problem && !d.relay_switch) card.append(el('div', 'list-row', macDot('needs'), el('div', 'grow', el('strong', null, 'Your relay admin has not allowed it yet'),
      el('p', 'meta', 'Ask them to turn on “May use a person’s Mac” for ' + d.workspace + '. It is off for every workspace at first.'))));
    macs.forEach(m => card.append(macRow(m)));
    if (d.check_wait_s && macs.some(m => !m.checked)) card.append(el('div', 'list-row', macDot('needs'), el('div', 'grow', el('strong', null, 'Too many key checks were started in the last hour'),
      el('p', 'meta', 'Try again in ' + (Math.floor(d.check_wait_s / 60) + 1) + ' min.'))));
    if (notReady) card.append(el('div', 'pad row', button('Check again', 'btn primary', () => route()), el('span', 'meta', 'This page also updates by itself.')));
    else if (macs.some(m => m.checked || macChanged(m))) card.append(el('p', 'pad meta', 'The four characters after a name are the Mac you checked.'));
    return card;
  }
  function changedBanner(m, others) {
    const b = el('section', 'banner error');
    b.setAttribute('role', 'alert');
    b.append(el('div', 'grow stack-sm', el('strong', null, (m.name || 'Your Mac') + ' needs a new check'),
      el('p', null, 'It is not the Mac you checked' + (m.was_checked_at ? ' on ' + msDay(m.was_checked_at) : '') + (m.was ? ': it was ' + String(m.was).split(' ')[0] + ' and now shows ' + macShort(m) : '') + '. Helpers cannot use it until you check the codes again.'),
      el('p', 'meta', 'This happens when orch Companion was set up again on that Mac. If you did not do that, do not check it and tell your relay admin.'),
      el('p', 'meta', 'To check it again: in orch Companion on that Mac, untick ' + others.ws + ' and tick it again. This page then shows the codes.'
        + (others.ok.length ? ' ' + others.ok.join(', ') + ' still ' + (others.ok.length === 1 ? 'works.' : 'work.') : ''))));
    return b;
  }
  function relayLine() {
    return el('div', 'code-check-foot', el('p', 'meta', 'If you signed in to this dashboard through your relay, a relay admin who signs in as you could type this code too. To rule that out, type the code in this workspace’s terminal instead:',
      el('code', null, 'orch personal mac check <code>')));
  }
  function codeCard(d) {
    const c = d.code;
    const card = el('section', 'card');
    card.append(el('div', 'card-h', el('h2', null, 'Check the codes'), el('span', 'grow'), el('span', 'meta', (c.name || 'Your Mac') + ' · once per Mac')));
    const a = String(c.code_a || '');
    const big = el('p', 'code-show', a.slice(0, 3) + ' ' + a.slice(3));
    big.setAttribute('aria-label', a.split('').join(' '));
    const left = el('div', null, el('p', 'eyebrow', '1 · Type this workspace’s code on your Mac'), big,
      el('p', 'meta', 'orch Companion asks for it when you tick ' + d.workspace + '.'));
    const input = el('input', 'input door-code');
    Object.assign(input, {id: 'mac-code', inputMode: 'numeric', autocomplete: 'one-time-code', maxLength: 7, placeholder: '000 000'});
    input.setAttribute('aria-describedby', 'mac-code-hint');
    const hint = el('p', 'meta', 'Six digits. Your Mac shows them after it took the first code.'); hint.id = 'mac-code-hint';
    const err = el('p', 'door-error'); err.id = 'mac-code-err'; err.setAttribute('role', 'alert'); err.hidden = true;
    const mins = Math.max(1, Math.ceil(((c.until_ms || 0) - Date.now()) / 60000));
    const lab = el('label', null, 'Your Mac’s code'); lab.htmlFor = 'mac-code';
    const go = el('button', 'btn primary', 'Check the code'); go.type = 'submit';
    const form = el('form', null, el('p', 'eyebrow', '2 · Type your Mac’s code here'), el('div', 'field', lab, input), hint, err,
      el('div', 'row', go, el('span', 'meta', mins === 1 ? '1 minute left' : mins + ' minutes left')));
    form.addEventListener('submit', async ev => {
      ev.preventDefault();
      const code = input.value.replace(/\s/g, '');
      const bad = t => { err.textContent = t; err.hidden = false; input.setAttribute('aria-invalid', 'true'); input.setAttribute('aria-describedby', 'mac-code-err'); input.focus(); };
      if (!/^\d{6}$/.test(code)) return bad('Your Mac’s code has six digits. Type the code your Mac shows.');
      if (go.disabled) return;  // one check at a time: a second press must not spend the next round
      go.disabled = true; input.readOnly = true;
      try {
        const r = await act('mac_code_b', {code});
        macFail = null; today = null;
        say((r.name || 'Your Mac') + ' is checked. Helpers can use it now, as your switches here and your rules on the Mac allow.');
        route();
      } catch (e) {
        go.disabled = false; input.readOnly = false;
        if (/match|changed during/.test(e.message)) { macFail = {code_a: a, typed: input.value, msg: e.message, name: c.name, mac: c.mac}; route(); }
        else bad(e.message);
      }
    });
    card.append(el('div', 'code-check', left, form), relayLine());
    return card;
  }
  function spentCard(f) {
    const card = el('section', 'card');
    card.append(el('div', 'card-h', el('h2', null, 'Check the codes'), el('span', 'grow'), el('span', 'meta', (f.name || 'Your Mac') + ' · once per Mac')));
    const big = el('p', 'code-show is-spent', f.code_a.slice(0, 3) + ' ' + f.code_a.slice(3));
    big.setAttribute('aria-label', f.code_a.slice(0, 3) + ' ' + f.code_a.slice(3) + ', used up');
    const input = el('input', 'input door-code');
    Object.assign(input, {id: 'mac-code', value: f.typed, readOnly: true});
    input.setAttribute('aria-invalid', 'true'); input.setAttribute('aria-describedby', 'mac-code-err');
    const err = el('p', 'door-error', f.msg); err.id = 'mac-code-err'; err.setAttribute('role', 'alert');
    const lab = el('label', null, 'Your Mac’s code'); lab.htmlFor = 'mac-code';
    card.append(el('div', 'code-check',
      el('div', null, el('p', 'eyebrow', '1 · Type this workspace’s code on your Mac'), big, el('p', 'meta', 'This code is used up.')),
      el('div', null, el('p', 'eyebrow', '2 · Type your Mac’s code here'), el('div', 'field', lab, input), err,
        el('p', 'meta', 'The codes of this round are used up. If it happens twice, tell your relay admin.'),
        el('div', 'row', button('Show the new code', 'btn primary', () => { macFail = null; route(); }), el('span', 'meta', 'after you started again on the Mac')))));
    return card;
  }
  async function macFeature(f, sw, words) {
    sw.disabled = true; macWrites++;
    try {
      await act('mac_feature', {feature: f.id, on: sw.checked});
      words.textContent = sw.checked ? 'On' : 'Off';
      today = null;
      say(sw.checked ? 'Helpers may ask your Mac for ' + f.label + ' again. Your Mac still decides.' : 'Helpers cannot ask your Mac for ' + f.label + ' any more.');
    } catch (e) { sw.checked = !sw.checked; say(e.message); }
    sw.disabled = false; macWrites++;
  }
  function mayCard(d, partOn, ready) {
    const card = el('section', 'card');
    card.append(el('div', 'card-h', el('h2', null, 'What helpers may do'), el('span', 'grow'),
      el('span', 'meta', !partOn ? 'Apply once This Mac is on' : ready ? 'Changes apply at once' : 'Apply once a Mac is ready')));
    card.append(el('p', 'pad muted', 'A helper may do something only when it is on here and your Mac allows it. Your Mac may still ask you each time.'));
    const byId = Object.fromEntries((d.features || []).map(f => [f.id, f]));
    for (const [group, rows] of MAC_GROUPS) {
      card.append(el('p', 'eyebrow list-group-h', group));
      for (const [id, help] of rows) {
        const f = byId[id];
        if (!f) continue;
        const sw = el('input', 'switch');
        sw.type = 'checkbox'; sw.checked = f.on; sw.disabled = !partOn; sw.setAttribute('role', 'switch');
        sw.setAttribute('aria-label', 'Helpers may use ' + f.label);
        const words = el('span', 'switch-text', f.on ? 'On' : 'Off');
        sw.addEventListener('change', () => macFeature(f, sw, words));
        card.append(el('div', 'list-row', el('div', 'grow', el('strong', null, f.label), el('p', 'meta', help)), words, sw));
      }
    }
    return card;
  }
  function macLatelyCard(rows) {
    const card = el('section', 'card');
    card.append(el('div', 'card-h', el('h2', null, 'What helpers did with it lately'), el('span', 'grow'), el('span', 'meta', 'Last 7 days')));
    if (!rows.length) card.append(el('p', 'pad muted', 'Helpers have not asked your Mac for anything yet.'));
    for (const a of rows) {
      card.append(el('div', 'list-row', el('span', 'meta when', when(a.at)), el('div', 'grow', el('span', null, a.what), el('p', 'meta', a.mac + ' · ' + a.ended)),
        a.ticket ? el('span', 'chip', a.ticket_key || a.ticket) : null));
    }
    card.append(el('p', 'pad meta', 'What comes back lands on the ticket, marked “from This Mac”. It stays in this workspace and is never sent on.'));
    return card;
  }
  function macOffCard() {
    const step = (n, title, text) => el('div', 'list-row', el('span', 'phase', String(n)), el('div', 'grow', el('strong', null, title), el('p', 'meta', text)));
    const card = el('section', 'card');
    card.append(el('div', 'card-h', ic('monitor'), el('h2', null, 'This Mac'), el('span', 'grow'), macPill('', 'idle', 'Off')));
    card.append(el('p', 'pad muted', 'Helpers cannot reach your Mac. Turn it on to let them ask for a screenshot, open a link or read a file you allow.'),
      step(1, 'Sign in on your Mac', 'In orch Companion, with your orch account. Then tick this workspace there.'),
      step(2, 'Check two short codes', 'Once per Mac, so only your own Mac is ever used.'),
      step(3, 'Your Mac asks you first', 'It does only what your rules on the Mac allow.'),
      el('div', 'pad row', button('Turn on This Mac', 'btn primary', () => addPart('mac')), el('span', 'meta', 'Off until you turn it on. Your relay admin must allow it too.')));
    return card;
  }
  async function macOff() {
    try { await act('remove', {part: 'mac'}); macFail = null; today = null; say('This Mac is off. Helpers here cannot reach your Macs any more.'); route(); }
    catch (e) { say(e.message); }
  }
  async function macScreen() {
    clearTimeout(macTimer);
    const mine = ++macRender;
    const partOn = today.parts.some(p => p.part === 'mac');
    let d, w;
    // a switch pressed while the page was read: read again, so it never shows the old value
    try { do { w = macWrites; d = await read('/api/mac'); } while (w !== macWrites && mine === macRender); }
    catch (e) { return mine !== macRender ? null : [state('error', 'This Mac can’t be shown right now', e.message)]; }
    if (mine !== macRender) return null;  // a newer render runs; it draws the page
    if (!partOn || !d.on) return [macOffCard(), mayCard(d, false, false)];
    d.workspace = d.workspace || 'this workspace';
    $('page-sub').textContent = MAC_SUB(d.workspace);
    const macs = d.macs || [];
    // the wrong-code card stays only while no new round waits and its Mac is still unchecked
    if (macFail && ((d.code && d.code.code_a !== macFail.code_a) || macs.some(m => m.id === macFail.mac && m.checked))) macFail = null;
    const ready = macs.some(m => m.checked) && d.relay_switch;
    const out = [];
    const changed = macs.filter(macChanged);
    if (changed.length) out.push(changedBanner(changed[0], {ws: d.workspace, ok: macs.filter(m => m.checked).map(m => m.name || 'Mac')}));
    out.push(macsCard(d));
    if (macFail) out.push(spentCard(macFail));
    else if (d.code) out.push(codeCard(d));
    out.push(mayCard(d, true, ready), macLatelyCard(d.lately || []));
    const off = el('section', 'card');
    off.setAttribute('aria-label', 'Turn off');
    off.append(el('div', 'list-row', el('div', 'grow', el('strong', null, 'Turn off This Mac'),
      el('p', 'meta', 'Helpers in ' + d.workspace + ' can no longer reach your Macs. Nothing is deleted on a Mac.')), button('Turn off This Mac', 'btn danger sm', macOff)));
    out.push(off);
    // while something waits on the Mac (sign-in, the admin, the codes), look again every 10 seconds; never while
    // the person types a code
    if (!ready || d.code || changed.length) {
      const look = () => {
        if (mine !== macRender || !(location.hash === '#mac' || (!location.hash && location.pathname.endsWith('/mac')))) return;
        const typing = document.activeElement && document.activeElement.id === 'mac-code';
        const over = d.code && Date.now() >= (d.code.until_ms || 0);  // a code past its time goes, also while typing
        if ((typing && !over) || macFail) { macTimer = setTimeout(look, 10000); return; }
        route();
      };
      macTimer = setTimeout(look, 10000);
    }
    return out;
  }

  // --- Add a part ------------------------------------------------------------------------------------------
  function partRow(title, text, through, right) {
    return el('div', 'list-row', el('div', 'grow', el('strong', null, title), el('p', 'meta', text), through ? el('p', 'meta', 'Connects through: ' + through) : null), right);
  }
  function addScreen() {
    const yours = el('section', 'card');
    yours.append(el('div', 'card-h', el('h2', null, 'Yours')));
    const notesOn = today.parts.some(p => p.part === 'notes');
    yours.append(partRow('Notes', 'Your knowledge as linked notes that helpers can look things up in.', 'the notes folder on this computer',
      notesOn ? el('span', 'badge done', 'On') : button('Add Notes', 'btn primary sm', addNotes)));
    const meetOn = today.parts.some(p => p.part === 'meetings');
    yours.append(partRow('Meetings', 'Record calls on this computer; get the transcript, a summary and next steps here. Ask everyone on the call before you record.',
      'the recorder on this computer', meetOn ? el('span', 'badge done', 'On') : button('Add Meetings', 'btn primary sm', () => addPart('meetings'))));
    for (const part of ['mail', 'messages']) {
      const on = today.parts.some(p => p.part === part);
      yours.append(partRow(INBOX[part].label, INBOX[part].add, INBOX[part].through,
        on ? el('span', 'badge done', 'On') : button('Add ' + INBOX[part].label, 'btn primary sm', () => addPart(part))));
    }
    const calOn = today.parts.some(p => p.part === 'calendar');
    yours.append(partRow('Calendar', 'Work, private and family calendars in one week view.', calWay() || 'the Calendar app on this computer',
      calOn ? el('span', 'badge done', 'On') : button('Add Calendar', 'btn primary sm', addCalendar)));
    const macOn = today.parts.some(p => p.part === 'mac');
    yours.append(partRow('This Mac', 'Helpers may ask your Mac for a screenshot, a file or to open a link. Your Mac asks you first.',
      'orch Companion on your Mac, over the relay', macOn ? el('span', 'badge done', 'On') : button('Add This Mac', 'btn primary sm', () => addPart('mac'))));
    const soon = el('section', 'card');
    soon.append(el('div', 'card-h', el('h2', null, 'Coming next'), el('span', 'meta', 'Each through a way in on this computer')));
    today.soon.forEach(s => soon.append(partRow(s.label, s.text, null, el('span', 'badge', 'Soon'))));
    const later = el('section', 'card');
    later.append(el('div', 'card-h', el('h2', null, 'Coming later')));
    today.later.forEach(s => later.append(partRow(s.label, s.text, null, el('span', 'badge', 'Later'))));
    return [yours, ...(today.soon.length ? [soon] : []), later, el('p', 'footnote meta', 'A part shows nothing and a helper can use nothing until you add it. Turning one off closes it to helpers; your files stay where they are.')];
  }
  async function addPart(part) {
    if (part === 'notes') return addNotes();
    try { await act('add', {part}); today = null; say(part === 'mac' ? 'This Mac is on. Sign in on your Mac in orch Companion.' : (INBOX[part] ? INBOX[part].label : 'Meetings') + ' is on.'); location.hash = '#' + part; route(); }
    catch (e) { say(e.message); }
  }
  async function addNotes() {
    try { await act('add', {part: 'notes'}); today = null; say('Notes is on. Choose the folder with your notes.'); location.hash = '#notes'; route(); }
    catch (e) { say(e.message); }
  }

  // --- dialogs ---------------------------------------------------------------------------------------------
  // the form, or (ORCH-6912) the word that everybody here can read this folder under Files
  function folderStep(inside) {
    $('folder-form').hidden = !!inside; $('folder-inside').hidden = !inside; $('folder-error').hidden = true;
    if (!inside) { $('folder-path').focus(); return; }
    $('folder-inside-where').textContent = inside.inside; $('folder-inside-text').textContent = inside.text;
    $('folder-another').focus();
  }
  function openFolder() { $('folder-dialog').showModal(); folderStep(null); }
  $('folder-cancel').addEventListener('click', () => $('folder-dialog').close());
  $('folder-another').addEventListener('click', () => folderStep(null));
  $('folder-ok').addEventListener('click', () => useFolder(false));
  $('folder-anyway').addEventListener('click', () => useFolder(true));
  async function useFolder(anyway) {
    const path = $('folder-path').value.trim();
    if (!path) { $('folder-error').textContent = 'Type the folder of your notes.'; $('folder-error').hidden = false; return; }
    try {
      const r = await act('folder', anyway ? {path, anyway} : {path});
      if (r && r.inside) { folderStep(r); return; }
      $('folder-dialog').close(); today = null; say('Notes reads this folder now.'); location.hash = '#notes'; route();
    } catch (e) { folderStep(null); $('folder-error').textContent = e.message; $('folder-error').hidden = false; }
  }
  async function openUse(n) {
    useFrom = n;
    $('use-what').textContent = (n.chat ? 'WhatsApp chat: ' : {meetings: 'Meeting: ', mail: 'Mail: ', messages: 'Chat: '}[n.part] || 'Note: ') + n.title;
    $('use-range').hidden = !n.chat;
    if (n.chat) {
      document.querySelector('input[name=use-range][value=all]').checked = true;
      $('use-days').hidden = true;
      for (const d of [$('use-since'), $('use-until')]) { d.min = n.chat.first.slice(0, 10); d.max = n.chat.last.slice(0, 10); }
      $('use-since').value = n.chat.first.slice(0, 10); $('use-until').value = n.chat.last.slice(0, 10);
      $('use-preview').textContent = '';
    }
    $('use-allow').textContent = n.chat
      ? 'Only the messages you pick are copied to the ticket. Helpers there can read them; the chat in Personal stays as it is.'
      : n.part === 'meetings'
      ? 'Helpers on that ticket can read this meeting with its whole transcript. Never the sound.'
      : n.part === 'mail' ? 'Helpers on that ticket can read this mail and draft a reply. They never send.'
      : n.part === 'messages' ? 'Helpers on that ticket can read this chat and draft a reply. They never send.'
      : noteRules && noteRules.read === 'all' ? 'Only this note is copied to the ticket. Helpers there can read it; your rules also let helpers read all your notes. Nothing in your notes folder changes.'
      : 'Only this note is copied to the ticket. Helpers there can read it; your other notes stay closed to them. Nothing in your notes folder changes.';
    const box = $('use-tickets');
    box.replaceChildren();
    let list = [];
    try { list = (await read('/api/tickets')).tickets; } catch (e) { say(e.message); return; }
    if (!list.length) box.append(el('p', 'muted', 'There is no open ticket to attach it to. Make one, then come back to this note.'), ticketLink(null, 'New ticket', 'new'));
    list.forEach((t, i) => {
      const r = el('input'); r.type = 'radio'; r.name = 'use-ticket'; r.value = t.id; r.checked = i === 0; r.dataset.name = t.key || t.title;
      box.append(el('label', 'list-row', r, el('div', 'grow', el('strong', null, (t.key ? t.key + ' ' : '') + t.title), el('p', 'meta', t.status_word))));
    });
    $('use-ok').disabled = !list.length;
    $('use-dialog').showModal();
    if (n.chat) usePreview();
  }
  // WhatsApp: which days go. "Last 7 days" counts back from the chat's newest message (an export is a snapshot)
  function useDays() {
    const c = useFrom && useFrom.chat;
    if (!c) return {};
    const pick = document.querySelector('input[name=use-range]:checked').value;
    if (pick === 'all') return {};
    if (pick === 'days') return {since: $('use-since').value || null, until: $('use-until').value || null};
    const [y, m, d] = c.last.slice(0, 10).split('-').map(Number);
    const from = new Date(Date.UTC(y, m - 1, d - Number(pick) + 1));
    return {since: from.toISOString().slice(0, 10)};
  }
  let useAsk = 0;
  async function usePreview() {
    const pick = document.querySelector('input[name=use-ticket]:checked');
    if (!pick || !useFrom || !useFrom.chat) return;
    const mine = ++useAsk;
    $('use-preview').textContent = 'Counting the messages …';
    $('use-ok').disabled = true;
    try {
      const r = await act('use', {ticket: pick.value, id: useFrom.id, part: 'messages', preview: true, ...useDays()});
      if (mine !== useAsk) return;
      $('use-preview').textContent = waCount(r.count) + ' from ' + waDay(r.first) + ' to ' + waDay(r.last) + ' go to ' + pick.dataset.name + '.'
        + (r.left_out ? ' ' + r.left_out + (r.left_out === 1 ? ' message is' : ' messages are') + ' left out: they look like a secret.' : '');
      $('use-ok').disabled = false;
    } catch (e) { if (mine === useAsk) $('use-preview').textContent = e.message; }
  }
  $('use-range-pick').addEventListener('change', () => { $('use-days').hidden = document.querySelector('input[name=use-range]:checked').value !== 'days'; usePreview(); });
  $('use-since').addEventListener('change', usePreview);
  $('use-until').addEventListener('change', usePreview);
  $('use-tickets').addEventListener('change', usePreview);
  $('use-cancel').addEventListener('click', () => $('use-dialog').close());
  $('use-ok').addEventListener('click', async () => {
    const pick = document.querySelector('input[name=use-ticket]:checked');
    if (!pick || !useFrom) return;
    try {
      const r = await act('use', {ticket: pick.value, id: useFrom.id, part: useFrom.part || 'notes', ...useDays()});
      $('use-dialog').close();
      say(useFrom.chat ? 'Attached ' + waCount(r.count) + ' to ' + pick.dataset.name + '. Open the ticket to check it.' : 'Attached to ' + pick.dataset.name + '. Open the ticket to check it.');
      route();
    }
    catch (e) { say(e.message); }
  });

  // --- router ----------------------------------------------------------------------------------------------
  function nav(current) {
    const box = $('parts-nav');
    box.replaceChildren();
    const items = [['', 'All'], ...today.parts.map(p => [p.part, p.label])];
    items.forEach(([k, label]) => { const a = link('#' + k, null, label); if (current === k) a.setAttribute('aria-current', 'page'); box.append(a); });
    box.hidden = today.parts.length === 0;
  }
  // Personal did not answer: look again quietly every 10 s and when the line is back, and draw the page once it does
  let again = null;
  async function lookAgain() {
    clearTimeout(again);
    try { today = await read('/api/today'); }
    catch (e) { if (!e.signIn && !e.notYours) { again = setTimeout(lookAgain, 10000); return; } }
    route();
  }
  async function route() {
    if (again) { clearTimeout(again); again = null; }
    const start = location.pathname.split('/').pop();  // /addon/personal/notes opens Notes (the dashboard's deep link)
    const h = decodeURIComponent(location.hash.slice(1)) || (['notes', 'meetings', 'mail', 'messages', 'calendar', 'mac', 'parts'].includes(start) ? start : '');
    view.setAttribute('aria-busy', 'true');
    macRender++;  // a This Mac read still on its way must not draw over the page opened now
    try { if (!today) today = await read('/api/today'); }
    catch (e) {
      $('add-link').hidden = true;  // nothing can be added while Personal itself does not open
      view.replaceChildren(e.notYours ? state('empty', e.owner ? 'This is ' + e.owner + '’s Personal' : 'This Personal is not yours', e.message)
        : e.signIn ? state('empty', 'Sign in to see Personal', e.message) : state('error', 'Personal can’t be shown right now', e.message, {label: 'Try again', onClick: route}));
      if (!e.signIn && !e.notYours) again = setTimeout(lookAgain, 10000);
      view.setAttribute('aria-busy', 'false'); return; }
    let out;
    const [screen, ...rest] = h.split('/');
    const head = (title, sub) => { $('page-title').firstChild.textContent = title + ' '; $('page-sub').textContent = sub; };
    if (screen === 'calendar') { head('Calendar', 'Work, private and family in one week. What helpers may see is set under Sources.'); out = await calendarScreen(); }
    else if (screen === 'mac') { head('This Mac', MAC_SUB('this workspace')); out = await macScreen(); }
    else if (screen === 'notes') { head('Notes', 'What you and your helpers know, as linked notes. Click a link to follow it.'); out = await notesScreen(rest.join('/') || null); }
    else if (screen === 'meetings') { head('Meetings', MEET_SUB); out = await meetingsScreen(rest.join('/') || null); }
    else if (INBOX[screen]) { head(INBOX[screen].label, INBOX[screen].sub); out = await inboxScreen(screen, rest.join('/') || null); }
    else if (screen === 'parts') { head('Add a part', 'One click adds it. You choose what helpers may do before anything is read.'); out = addScreen(); }
    else { head('Personal', 'What needs you, then each part at a glance. You see everything; helpers use only what you turned on.'); out = home(); }
    if (out === null) return;  // This Mac: an older read finished after a newer one
    // ORCH-1697: on Home with parts the grid's own Add a part tile is the one; with nothing added the header link stays
    $('add-link').hidden = !canAddPart() || screen === 'parts' || (!screen && !!(today && today.parts && today.parts.length));
    nav(screen === 'parts' ? null : (screen || ''));
    view.replaceChildren(...out);
    view.setAttribute('aria-busy', 'false');
  }
  const plus = ic('plus', 16);
  if (plus) $('add-link').prepend(plus);
  addEventListener('hashchange', route);
  addEventListener('online', () => { if (again) lookAgain(); });
  route();
})();
