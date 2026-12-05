'use strict';
/* ORCH-3064 draft of the relay admin page "Shared tools". Demo data only: nothing is saved or sent anywhere.
   The first part (down to "The page of this draft") is the same in drafts a, b and c. */
const EMPTY = new URLSearchParams(location.search).has('empty');
const GROUPS = [
  { id: 'work', name: 'Work', ws: ['marketing', 'pilatus', 'sales'] },
  { id: 'private', name: 'Private', ws: ['studio', 'home'] },
];
const WS = { marketing: 'Marketing', pilatus: 'Pilatus', sales: 'Sales', studio: 'Studio', home: 'Home' };
const WS_IDS = Object.keys(WS);
const KINDS = {
  secrets: { one: 'secret', many: 'secrets', title: 'Secrets', label: 'Secret', icon: 'lock', say: 'Private values, such as a password or a key.' },
  connections: { one: 'connection', many: 'connections', title: 'Connections', label: 'Connection', icon: 'link', say: 'Ways for helpers to reach a tool or service.' },
  skills: { one: 'skill', many: 'skills', title: 'Skills', label: 'Skill', icon: 'book', say: 'Instructions helpers can follow.' },
};
const KIND_IDS = Object.keys(KINDS);
const SERVICES = {
  voice: { title: 'Voice typing', icon: 'mic', say: 'Speak instead of typing in the phone app.' },
  meet: { title: 'Meeting transcripts', icon: 'text', say: 'Turns calls recorded with orch Companion into text, in the workspaces you pick.' },
};
const state = {
  items: EMPTY ? [] : [
    { id: 'i1', kind: 'secrets', name: 'GITHUB_TOKEN', line: '•••• 9c1e', changed: '2 Dec', ws: ['marketing', 'pilatus', 'sales', 'studio'] },
    { id: 'i2', kind: 'secrets', name: 'ACME_API_KEY', line: '•••• 7d03', changed: '28 Nov', ws: ['pilatus', 'sales'] },
    { id: 'i3', kind: 'secrets', name: 'SMTP_PASSWORD', line: '•••• b6a8', changed: '14 Nov', ws: [] },
    { id: 'i4', kind: 'connections', name: 'acme-docs', line: 'Runs acme-docs-mcp', changed: '30 Nov', ws: ['marketing', 'pilatus', 'sales'] },
    { id: 'i5', kind: 'connections', name: 'linear', line: 'Runs linear-mcp', changed: '21 Nov', ws: ['pilatus', 'studio'] },
    { id: 'i6', kind: 'skills', name: 'acme-sql', line: 'Version 3', version: 3, changed: '1 Dec', ws: [] },
    { id: 'i7', kind: 'skills', name: 'brand-voice', line: 'Version 1', version: 1, changed: '19 Nov', ws: ['studio', 'home'] },
  ],
  every: EMPTY ? {} : { work: { skills: true } },
  voice: EMPTY ? { on: false } : { on: true, key: '•••• 4f2a', aloud: true, changed: '26 Nov' },
  meet: EMPTY ? { on: false, ws: [] } : { on: true, address: 'http://battlebox.nb.example:8104', key: '•••• c27e', changed: '3 Dec', ws: ['pilatus', 'studio'] },
  n: 7,
};

/* ---------- reading the data ---------- */
const groupOf = w => GROUPS.find(g => g.ws.includes(w));
const everyOn = (g, kind) => !!(state.every[g.id] && state.every[g.id][kind]);
const has = (it, w) => it.ws.includes(w) || everyOn(groupOf(w), it.kind);
const users = it => WS_IDS.filter(w => has(it, w));
const itemsOf = kind => state.items.filter(i => i.kind === kind);
const byId = id => state.items.find(i => i.id === id);
const toolsOf = w => state.items.filter(i => has(i, w));
const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);
function listAnd(names) {
  if (names.length < 2) return names.join('');
  return names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1];
}
/* ["marketing","pilatus","sales","studio"] -> ["Work", "Studio"] */
function usedParts(list) {
  const parts = [];
  for (const g of GROUPS) {
    const inG = g.ws.filter(w => list.includes(w));
    if (inG.length === g.ws.length) parts.push({ text: g.name, group: true, n: inG.length });
    else for (const w of inG) parts.push({ text: WS[w] });
  }
  return parts;
}
function usedWords(list) {
  if (!list.length) return 'No workspace yet';
  if (list.length === WS_IDS.length) return 'All ' + WS_IDS.length + ' workspaces';
  return usedParts(list).map(p => p.group ? p.text + ' (all ' + p.n + ')' : p.text).join(', ');
}
function summaryLine() {
  if (!state.items.length) return 'Tools you add once and give to the workspaces you pick.';
  const counts = KIND_IDS.map(k => plural(itemsOf(k).length, KINDS[k].one, KINDS[k].many)).join(', ');
  const n = WS_IDS.filter(w => toolsOf(w).length).length;
  return counts + ' · shared with ' + plural(n, 'workspace', 'workspaces');
}

/* ---------- building the page ---------- */
function h(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v === null || v === undefined) continue;
    if (k === 'class') n.className = v;
    else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else if (k in n) n[k] = v;
    else n.setAttribute(k, v === true ? '' : v);
  }
  for (const c of kids.flat(Infinity)) if (c !== null && c !== undefined && c !== false) n.append(c);
  return n;
}
function ico(name, size) {
  const t = document.createElement('template');
  t.innerHTML = window.icon(name, size || 16);
  return t.content.firstElementChild;
}
const app = document.getElementById('app');
function put(node, ...kids) { node.replaceChildren(...kids.flat(Infinity).filter(k => k !== null && k !== undefined && k !== false)); }
const show = (...kids) => put(app, ...kids);
let sheetDraw = null;
function rerender() {
  const a = document.activeElement;
  const fk = a && a.dataset ? a.dataset.fk : null;
  const y = window.scrollY;
  draw();
  if (sheetDraw) sheetDraw();
  window.scrollTo(0, y);
  if (fk) {
    const n = document.querySelector('[data-fk="' + fk + '"]');
    if (n) n.focus({ preventScroll: true });
  }
}
let toastTimer;
function toast(text, undo) {
  let host = document.querySelector('.toasts');
  if (!host) host = h('div', { class: 'toasts', role: 'status', 'aria-live': 'polite' });
  const open = [...document.querySelectorAll('dialog[open]')].pop();
  (open || document.body).append(host);
  put(host, h('div', { class: 'toast' },
    h('span', { class: 'good' }, ico('check')),
    h('span', { class: 'grow' }, text),
    undo && h('button', { class: 'btn ghost sm', type: 'button', onclick: () => { undo(); rerender(); toast('Undone'); } }, 'Undo')));
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => put(host), 5000);
}
/* One change: do it, draw again, say what changed, offer Undo. */
function change(text, fn, noUndo) {
  const before = JSON.stringify(state);
  fn();
  rerender();
  toast(text, noUndo ? null : () => Object.assign(state, JSON.parse(before)));
}
function sw(on, label, fn, fk, locked) {
  return h('input', { type: 'checkbox', class: 'switch', role: 'switch', checked: !!on, disabled: !!locked, title: locked || null, 'aria-label': label, 'data-fk': fk, onchange: e => fn(e.target.checked) });
}
function statePill(on) {
  return h('span', { class: on ? 'pill done' : 'pill' }, h('span', { class: on ? 'dot ok' : 'dot', 'aria-hidden': 'true' }), on ? 'On' : 'Off');
}
function dialog(cls, title, ...body) {
  const opener = document.activeElement;
  const sheet = cls.includes('sheet');
  const d = h('dialog', { class: cls, 'aria-label': title },
    h('div', { class: sheet ? 'sheet-h' : 'dialog-head' }, h('h2', {}, title),
      h('button', { class: 'btn ghost icon sm', type: 'button', 'aria-label': 'Close', onclick: () => d.close() }, ico('x'))),
    body);
  d.addEventListener('close', () => {
    if (sheet) sheetDraw = null;
    d.remove();
    const back = opener && opener.dataset && opener.dataset.fk ? document.querySelector('[data-fk="' + opener.dataset.fk + '"]') : opener;
    if (back && back.isConnected) back.focus({ preventScroll: true });
  });
  document.body.append(d);
  d.showModal();
  return d;
}
function confirmRemove(title, text, verb, fn) {
  const d = dialog('dialog', title,
    h('p', { class: 'muted' }, text),
    h('div', { class: 'actions' },
      h('button', { class: 'btn', type: 'button', autofocus: true, onclick: () => d.close() }, 'Keep it'),
      h('button', { class: 'btn danger', type: 'button', onclick: () => { d.close(); fn(); } }, verb)));
}
function field(label, control, hint) {
  return h('label', { class: 'field' }, h('span', {}, label), control, h('span', { class: 'rs-err', role: 'alert', hidden: true }), hint && h('span', { class: 'meta' }, hint));
}
/* A field that must be filled: says so next to the field and keeps the dialog open. */
function need(input, message) {
  const err = input.closest('.field').querySelector('.rs-err');
  const empty = input.type === 'file' ? !input.files.length : !input.value.trim();
  err.hidden = !empty;
  err.textContent = empty ? message : '';
  if (empty) { input.setAttribute('aria-invalid', 'true'); input.addEventListener('input', () => { err.hidden = true; input.removeAttribute('aria-invalid'); }, { once: true }); }
  else input.removeAttribute('aria-invalid');
  return !empty;
}
function allFilled(checks) {
  const bad = checks.filter(([input, message]) => !need(input, message));
  if (bad.length) bad[0][0].focus();
  return !bad.length;
}
const fileName = input => input.files[0].name.replace(/\.(tar\.gz|tgz|gz)$/, '');
function secretInput(placeholder) {
  const input = h('input', { class: 'input', type: 'password', autocomplete: 'off', placeholder: placeholder || '' });
  const show = h('button', { class: 'btn ghost sm', type: 'button', 'aria-pressed': 'false', onclick: () => {
    const hidden = input.type === 'password';
    input.type = hidden ? 'text' : 'password';
    show.textContent = hidden ? 'Hide' : 'Show';
    show.setAttribute('aria-pressed', String(hidden));
  } }, 'Show');
  return { input, node: h('span', { class: 'rs-secret' }, input, show) };
}
/* Tick boxes: a group line ticks its whole group. A group that shares new ones by itself is ticked already. */
function picker(picked, kindNow) {
  const set = new Set(picked || []);
  const node = h('div', { class: 'rs-picker' });
  function fill() {
    put(node, GROUPS.map(g => {
      const auto = kindNow && everyOn(g, kindNow());
      const n = auto ? g.ws.length : g.ws.filter(w => set.has(w)).length;
      const all = h('input', { type: 'checkbox', checked: n === g.ws.length, disabled: !!auto, indeterminate: n > 0 && n < g.ws.length, onchange: e => { for (const w of g.ws) e.target.checked ? set.add(w) : set.delete(w); fill(); } });
      return h('div', { class: 'check-block' },
        h('label', { class: 'row rs-pick' }, all, h('strong', {}, g.name), h('span', { class: 'meta' }, auto ? '(shares new ' + KINDS[kindNow()].many + ' by itself)' : 'whole group')),
        g.ws.map(w => h('label', { class: 'row rs-pick rs-pick-in' }, h('input', { type: 'checkbox', checked: auto || set.has(w), disabled: !!auto, onchange: e => { e.target.checked ? set.add(w) : set.delete(w); fill(); } }), WS[w])));
    }));
  }
  fill();
  return { node, fill, value: () => WS_IDS.filter(w => set.has(w)) };
}
/* Labelled switches for every workspace, by group. */
function wsSwitches(isOn, onFlip, fkBase, lockedFor) {
  return h('div', { class: 'rs-wsgrid' }, GROUPS.map(g => h('div', { class: 'rs-wsgroup' },
    h('span', { class: 'meta' }, g.name),
    h('div', { class: 'rs-wsrow' }, g.ws.map(w => h('label', { class: 'row rs-wsswitch' }, sw(isOn(w), WS[w], on => onFlip(w, on), fkBase + ':' + w, lockedFor && lockedFor(g)), WS[w]))))));
}

/* ---------- changing the data ---------- */
function give(it, w, on) {
  change(on ? WS[w] + ' now gets ' + it.name : WS[w] + ' no longer gets ' + it.name, () => {
    it.ws = on ? [...new Set([...it.ws, w])] : it.ws.filter(x => x !== w);
  });
}
function giveGroup(it, g, on) {
  change(on ? 'Everyone in ' + g.name + ' now gets ' + it.name : 'No one in ' + g.name + ' gets ' + it.name + ' now', () => {
    it.ws = it.ws.filter(x => !g.ws.includes(x));
    if (on) it.ws.push(...g.ws);
  });
}
function setEvery(g, kind, on) {
  const k = KINDS[kind];
  change(on ? g.name + ' now gets every ' + k.one + ', also the ones you add later.' : 'New ' + k.many + ' no longer go to ' + g.name + '. Nothing is taken away.', () => {
    if (!on) for (const it of itemsOf(kind)) it.ws = [...new Set([...it.ws, ...g.ws])];
    (state.every[g.id] = state.every[g.id] || {})[kind] = on;
  });
}
const everyWords = (g, kind) => 'Share new ' + KINDS[kind].many + ' with ' + g.name + ' by itself';
const lockWords = (g, kind) => g.name + ' gets every ' + KINDS[kind].one + ' by itself';
/* short: the group is already named by the column or the heading above */
function everySwitch(g, kind, fkBase, short) {
  return h('label', { class: 'row rs-every' }, sw(everyOn(g, kind), everyWords(g, kind), on => setEvery(g, kind, on), fkBase + ':every:' + kind + ':' + g.id),
    h('span', {}, short ? 'Share new ' + KINDS[kind].many + ' by itself' : everyWords(g, kind)));
}
function addDialog(startKind) {
  let kind = startKind || 'secrets';
  const seg = h('div', { class: 'segmented', role: 'group', 'aria-label': 'What to add' });
  const fields = h('div', { class: 'stack' });
  const go = h('button', { class: 'btn primary', type: 'submit' });
  const pick = picker([], () => kind);
  const say = h('p', { class: 'meta muted' });
  let read = () => null;
  function fill() {
    put(seg, KIND_IDS.map(k => h('button', { class: 'btn', type: 'button', 'aria-pressed': String(k === kind), onclick: () => { kind = k; fill(); } }, KINDS[k].label)));
    go.textContent = 'Add ' + KINDS[kind].one;
    say.textContent = KINDS[kind].say;
    pick.fill();
    if (kind === 'secrets') {
      const name = h('input', { class: 'input', placeholder: 'STRIPE_KEY', autocomplete: 'off' });
      const value = secretInput();
      put(fields, field('Name', name, 'The name helpers use for it, for example STRIPE_KEY.'), field('Value', value.node, 'Copy it from the service that gave you the key. This page then shows only its last four characters.'));
      read = () => allFilled([[name, 'Give the secret a name.'], [value.input, 'Paste the value.']]) && { name: name.value.trim(), line: '•••• ' + value.input.value.trim().slice(-4).padStart(4, '0') };
    } else if (kind === 'connections') {
      const name = h('input', { class: 'input', placeholder: 'acme-docs', autocomplete: 'off' });
      const setup = h('textarea', { class: 'input mono', rows: 4 });
      put(fields, field('Name', name, 'A short name, for example acme-docs.'), field('Setup', setup, 'Paste the setup from the tool’s install page, for example { "command": "acme-docs-mcp" }'));
      read = () => allFilled([[name, 'Give the connection a name.'], [setup, 'Paste the setup.']]) && { name: name.value.trim(), line: 'Runs ' + ((setup.value.match(/"command"\s*:\s*"([^"]+)"/) || [])[1] || name.value.trim()) };
    } else {
      const file = h('input', { class: 'input', type: 'file', accept: '.gz,.tgz' });
      put(fields, field('Skill file', file, 'A .tar.gz of the skill folder. Its name and version come from the file.'));
      read = () => allFilled([[file, 'Choose a skill file.']]) && { name: fileName(file), line: 'Version 1', version: 1 };
    }
  }
  fill();
  const d = dialog('dialog dialog-fit', 'Add a tool',
    h('form', { class: 'dialog-body rs-form', id: 'rs-add', novalidate: true, onsubmit: e => {
      e.preventDefault();
      const got = read();
      if (!got) return;
      const it = Object.assign({ id: 'i' + (++state.n), kind, changed: 'today', ws: pick.value() }, got);
      d.close();
      state.items.push(it); const u = users(it); state.items.pop();
      change('Added ' + it.name + '. ' + (u.length ? 'It goes to ' + usedWords(u).replace(/^All/, 'all') : 'No workspace gets it yet') + '.', () => state.items.push(it), true);
    } },
      seg, say, fields,
      h('fieldset', { class: 'rs-fieldset' }, h('legend', {}, 'Who gets it'), pick.node, h('p', { class: 'meta' }, 'You can change this at any time.'))),
    h('div', { class: 'actions' }, h('button', { class: 'btn', type: 'button', onclick: () => d.close() }, 'Cancel'), go));
  go.setAttribute('form', 'rs-add');
}
function replaceDialog(id) {
  const it = byId(id), k = KINDS[it.kind];
  let control, input, hint, label, apply, missing;
  if (it.kind === 'secrets') {
    const v = secretInput(); control = v.node; input = v.input; label = 'New value'; hint = 'Copy it from the service that gave you the key. Workspaces that have the secret get the new value.'; missing = 'Paste the new value.';
    apply = () => { it.line = '•••• ' + input.value.trim().slice(-4).padStart(4, '0'); };
  } else if (it.kind === 'connections') {
    control = input = h('textarea', { class: 'input mono', rows: 4, value: '{ "command": "' + it.name + '-mcp", "args": [] }' }); label = 'Setup'; hint = 'Paste the setup from the tool’s install page.'; missing = 'Paste the setup.';
    apply = () => {};
  } else {
    control = input = h('input', { class: 'input', type: 'file', accept: '.gz,.tgz' }); label = 'New skill file'; hint = 'A .tar.gz of the skill folder. Now version ' + it.version + '; the new file becomes version ' + (it.version + 1) + '.'; missing = 'Choose a skill file.';
    apply = () => { it.version += 1; it.line = 'Version ' + it.version; };
  }
  const d = dialog('dialog', 'Replace ' + it.name,
    h('form', { class: 'rs-form', novalidate: true, onsubmit: e => { e.preventDefault(); if (!allFilled([[input, missing]])) return; d.close(); change('Replaced ' + it.name, () => { apply(); it.changed = 'today'; }, true); } },
      field(label, control, hint),
      h('div', { class: 'actions' }, h('button', { class: 'btn', type: 'button', onclick: () => d.close() }, 'Cancel'), h('button', { class: 'btn primary', type: 'submit' }, 'Replace ' + k.one))));
}
function removeItem(id, after) {
  const it = byId(id), u = users(it);
  confirmRemove('Remove ' + it.name + '?', u.length ? listAnd(u.map(w => WS[w])) + (u.length === 1 ? ' stops' : ' stop') + ' getting it.' : 'No workspace gets it yet, so nothing changes for them.', 'Remove ' + KINDS[it.kind].one, () => {
    if (after) after();
    change('Removed ' + it.name, () => { state.items = state.items.filter(i => i.id !== id); }, true);
  });
}

/* The side panel of one tool: who gets it, replace, remove. */
function itemSheet(id) {
  const body = h('div', { class: 'stack' });
  const d = dialog('sheet', byId(id).name, body);
  sheetDraw = () => {
    const it = byId(id);
    if (!it) { d.close(); return; }
    const k = KINDS[it.kind];
    put(body, 
      h('p', { class: 'muted' }, k.label + ' · ' + it.line + ' · changed ' + it.changed),
      h('h3', {}, 'Who gets it'),
      GROUPS.map(g => {
        const locked = everyOn(g, it.kind) ? lockWords(g, it.kind) : null;
        const n = g.ws.filter(w => has(it, w)).length;
        return h('div', { class: 'card' },
          h('div', { class: 'card-h' }, h('h2', {}, g.name), h('span', { class: 'meta' }, locked ? 'gets every ' + k.one + ' by itself' : n + ' of ' + g.ws.length), h('span', { class: 'grow' }),
            h('label', { class: 'row meta' }, 'Whole group', sw(n === g.ws.length, 'Give ' + it.name + ' to everyone in ' + g.name, on => giveGroup(it, g, on), 's:g:' + g.id, locked))),
          g.ws.map(w => h('label', { class: 'list-row' }, h('span', { class: 'grow' }, WS[w]), sw(has(it, w), 'Give ' + it.name + ' to ' + WS[w], on => give(it, w, on), 's:w:' + w, locked))));
      }),
      h('div', { class: 'sheet-actions' },
        h('button', { class: 'btn outline', type: 'button', onclick: () => replaceDialog(id) }, 'Replace ' + k.one),
        h('button', { class: 'btn danger', type: 'button', onclick: () => removeItem(id, () => d.close()) }, 'Remove ' + k.one)));
  };
  sheetDraw();
}

/* ---------- services the relay runs ---------- */
function voiceKeyDialog() {
  const v = secretInput();
  const first = !state.voice.on;
  const d = dialog('dialog', first ? 'Turn on voice typing' : 'Replace the speech key',
    h('form', { class: 'rs-form', novalidate: true, onsubmit: e => { e.preventDefault(); if (!allFilled([[v.input, 'Paste the speech key.']])) return; d.close(); change(first ? 'Voice typing is on' : 'Replaced the speech key', () => { state.voice = { on: true, key: '•••• 8a16', aloud: first ? true : state.voice.aloud, changed: 'today' }; }, true); } },
      field('Speech key', v.node, 'From your speech service account. One key for the phone app; this page then shows only its last four characters.'),
      h('div', { class: 'actions' }, h('button', { class: 'btn', type: 'button', onclick: () => d.close() }, 'Cancel'), h('button', { class: 'btn primary', type: 'submit' }, first ? 'Turn on voice typing' : 'Replace key'))));
}
function removeVoice() {
  confirmRemove('Remove the speech key?', 'Voice typing and reading aloud stop working in the phone app.', 'Remove key', () => change('Voice typing is off', () => { state.voice = { on: false }; }, true));
}
function setAloud(on) { change(on ? 'The phone app reads answers aloud' : 'Reading aloud is off', () => { state.voice.aloud = on; }); }
function meetDialog() {
  const first = !state.meet.on;
  const address = h('input', { class: 'input', type: 'url', value: first ? '' : state.meet.address });
  const key = secretInput();
  const pick = picker(state.meet.ws);
  const d = dialog('dialog dialog-fit', first ? 'Set up meeting transcripts' : 'Replace the transcription service',
    h('form', { class: 'dialog-body rs-form', id: 'rs-meet', novalidate: true, onsubmit: e => {
      e.preventDefault();
      if (!allFilled([[address, 'Enter the service address.'], [key.input, 'Paste the key.']])) return;
      d.close();
      change(first ? 'Meeting transcripts are on' : 'Recordings now go to the new service', () => {
        state.meet = { on: true, address: address.value.trim(), key: '•••• 0b94', changed: 'today', ws: first ? pick.value() : state.meet.ws };
      }, true);
    } },
      field('Service address', address, 'The address of your transcription service on your private network, for example http://transcripts.example:8104'),
      field('Key', key.node, 'From the transcription service. Workspaces use it to reach the service.'),
      first && h('fieldset', { class: 'rs-fieldset' }, h('legend', {}, 'Used by'), pick.node)),
    h('div', { class: 'actions' }, h('button', { class: 'btn', type: 'button', onclick: () => d.close() }, 'Cancel'), h('button', { class: 'btn primary', type: 'submit' }, first ? 'Turn on' : 'Replace service')));
  d.querySelector('.actions .primary').setAttribute('form', 'rs-meet');
}
function removeMeet() {
  const u = state.meet.ws.map(w => WS[w]);
  confirmRemove('Remove meeting transcripts?', (u.length ? listAnd(u) + ' can' : 'Workspaces can') + ' no longer turn recordings into text.', 'Remove service', () => change('Meeting transcripts are off', () => { state.meet = { on: false, ws: [] }; }, true));
}
function meetGive(w, on) {
  change(on ? WS[w] + ' now uses meeting transcripts' : WS[w] + ' no longer uses meeting transcripts', () => {
    state.meet.ws = on ? [...new Set([...state.meet.ws, w])] : state.meet.ws.filter(x => x !== w);
  });
}
/* The inside of a service card, also used in a side panel. */
function serviceBody(which, fkBase) {
  const s = SERVICES[which];
  if (which === 'voice') {
    const v = state.voice;
    if (!v.on) return h('div', { class: 'page-empty' }, h('p', {}, s.say + ' It needs one speech key.'), h('button', { class: 'btn outline', type: 'button', 'data-fk': fkBase + ':voice:on', onclick: voiceKeyDialog }, 'Add speech key'));
    return h('div', {},
      h('div', { class: 'setting-row' }, h('div', { class: 'row-label' }, 'Speech key'), h('div', { class: 'row-value' }, h('span', { class: 'mono' }, v.key), h('div', { class: 'meta' }, 'Saved ' + v.changed + ' · for the phone app')),
        h('div', { class: 'row-action' }, h('button', { class: 'btn outline sm', type: 'button', 'data-fk': fkBase + ':voice:replace', onclick: voiceKeyDialog }, 'Replace key'), h('button', { class: 'btn ghost sm', type: 'button', onclick: removeVoice }, 'Remove key'))),
      h('label', { class: 'list-row rs-aloud' }, h('span', { class: 'grow' }, h('span', {}, 'Reading aloud'), h('span', { class: 'meta' }, v.aloud ? 'The phone app reads answers aloud' : 'Answers are not read aloud')),
        sw(v.aloud, 'Reading aloud', setAloud, fkBase + ':voice:aloud')));
  }
  const m = state.meet;
  if (!m.on) return h('div', { class: 'page-empty' }, h('p', {}, s.say + ' It needs the address and key of your transcription service.'), h('button', { class: 'btn outline', type: 'button', 'data-fk': fkBase + ':meet:on', onclick: meetDialog }, 'Set up meeting transcripts'));
  return h('div', {},
    h('div', { class: 'setting-row' }, h('div', { class: 'row-label' }, 'Recordings go to'), h('div', { class: 'row-value' }, h('span', { class: 'mono' }, m.address), h('div', { class: 'meta' }, 'Key ' + m.key + ' · saved ' + m.changed)),
      h('div', { class: 'row-action' }, h('button', { class: 'btn outline sm', type: 'button', 'data-fk': fkBase + ':meet:replace', onclick: meetDialog }, 'Replace service'), h('button', { class: 'btn ghost sm', type: 'button', onclick: removeMeet }, 'Remove service'))),
    h('div', { class: 'setting-row rs-usedby' }, h('div', { class: 'row-label' }, 'Used by'), h('div', { class: 'row-value' }, wsSwitches(w => m.ws.includes(w), meetGive, fkBase + ':meet'))));
}
function serviceCard(which, fkBase) {
  const s = SERVICES[which];
  return h('section', { class: 'card', id: 'svc-' + which, tabIndex: -1, 'aria-label': s.title },
    h('div', { class: 'card-h' }, ico(s.icon), h('h2', {}, s.title), statePill(state[which].on), h('span', { class: 'grow' }), state[which].on && h('span', { class: 'meta rs-say' }, s.say)),
    serviceBody(which, fkBase));
}

function servicesHead(id) {
  return h('div', { class: 'rs-sec' }, h('h2', { id: id || null }, 'Voice typing and meeting transcripts'), h('p', { class: 'muted' }, 'For the phone app, and for orch Companion in the workspaces you pick.'));
}
const EMPTY_SAY = 'Add a secret, connection or skill and choose who gets it.';
function emptyCard() {
  return h('section', { class: 'card page-empty' }, h('h2', {}, 'Nothing shared yet'), h('p', {}, EMPTY_SAY),
    h('div', { class: 'page-empty-step' }, h('button', { class: 'btn primary', type: 'button', 'data-fk': 'add', onclick: () => addDialog() }, ico('plus'), 'Add a tool')));
}

/* ---------- the shell ---------- */
for (const n of document.querySelectorAll('[data-icon]')) n.replaceWith(ico(n.dataset.icon));
const sidebar = document.querySelector('.sidebar'), menuBtn = document.getElementById('menu');
menuBtn.addEventListener('click', () => {
  const open = sidebar.dataset.open !== 'true';
  sidebar.dataset.open = String(open);
  menuBtn.setAttribute('aria-expanded', String(open));
});
for (const a of document.querySelectorAll('.sidebar .nav-item:not([aria-current])')) a.addEventListener('click', e => { e.preventDefault(); toast('Only Shared tools is part of this draft'); });

/* ---------- The page of this draft ---------- */
/* Draft C: workspace first. Pick a workspace, switch what it gets. All tools are managed on their own tab. */
let view = 'ws', cur = 'marketing', picked = false;
function readAddress() { const q = new URLSearchParams(location.search); view = q.get('view') === 'all' ? 'all' : 'ws'; }
function setView(id, focusId) {
  view = id;
  const q = new URLSearchParams(location.search);
  if (id === 'all') q.set('view', 'all'); else q.delete('view');
  q.delete('picked');
  const text = q.toString().replace(/=(&|$)/g, '$1');
  history.pushState({}, '', location.pathname + (text ? '?' + text : ''));
  rerender();
  const n = focusId && document.getElementById(focusId);
  if (n) { n.scrollIntoView({ block: 'center' }); n.focus({ preventScroll: true }); }
}
addEventListener('popstate', () => { readAddress(); rerender(); });
function wsList() {
  return h('nav', { class: 'split-list', 'aria-label': 'Workspaces' }, GROUPS.map(g => [
    h('div', { class: 'card-h' }, ico('users'), h('h2', {}, g.name), h('span', { class: 'meta' }, 'group')),
    g.ws.map(w => h('div', { class: 'list-row c-ws', 'aria-current': w === cur ? 'true' : null },
      h('a', { href: '#', 'data-fk': 'ws:' + w, onclick: e => { e.preventDefault(); cur = w; picked = true; rerender(); const p = document.querySelector('.split-panel'); if (p && matchMedia('(max-width:720px)').matches) { p.focus({ preventScroll: true }); p.scrollIntoView({ block: 'nearest' }); } } },
        WS[w], h('span', { class: 'subline' }, toolsOf(w).length ? plural(toolsOf(w).length, 'tool', 'tools') + (state.meet.on && state.meet.ws.includes(w) ? ' · meeting transcripts' : '') : 'No tools yet')),
      h('span', { class: 'grow' }), ico('chevron-right')))]));
}
function wsPanel(w) {
  const g = groupOf(w), m = state.meet, v = state.voice;
  return h('section', { class: 'split-panel stack', tabIndex: -1, 'aria-label': WS[w] },
    h('button', { class: 'btn ghost sm c-back', type: 'button', onclick: () => { picked = false; rerender(); } }, ico('chevron-left'), 'All workspaces'),
    h('div', { class: 'c-head' }, h('h2', {}, WS[w]), h('p', { class: 'muted' }, 'In the ' + g.name + ' group · gets ' + plural(toolsOf(w).length, 'tool', 'tools') + ' of ' + state.items.length)),
    KIND_IDS.map(kind => {
      const k = KINDS[kind], list = itemsOf(kind), locked = everyOn(g, kind) ? lockWords(g, kind) : null;
      return h('section', { class: 'card', 'aria-label': k.title },
        h('div', { class: 'card-h' }, ico(k.icon), h('h2', {}, k.title), h('span', { class: 'meta' }, list.filter(i => has(i, w)).length + ' of ' + list.length), h('span', { class: 'grow' }),
          h('span', { class: 'meta c-every' }, everySwitch(g, kind, 'c'))),
        list.length ? list.map(it => h('label', { class: 'list-row c-pick' }, h('span', { class: 'grow c-name' }, h('strong', { class: kind === 'secrets' ? 'mono' : '' }, it.name), h('span', { class: 'meta' }, it.line)),
          sw(has(it, w), 'Give ' + it.name + ' to ' + WS[w], on => give(it, w, on), 'c:' + it.id, locked)))
          : h('div', { class: 'list-row' }, h('span', { class: 'grow muted' }, 'No ' + k.many + ' yet.'), h('button', { class: 'btn outline sm', type: 'button', onclick: () => addDialog(kind) }, 'Add ' + k.one)));
    }),
    h('section', { class: 'card', 'aria-label': 'Services' },
      h('div', { class: 'card-h' }, ico('settings'), h('h2', {}, 'Voice typing and meeting transcripts')),
      h(m.on ? 'label' : 'div', { class: m.on ? 'list-row c-pick' : 'list-row' }, h('span', { class: 'grow c-name' }, h('strong', {}, 'Meeting transcripts'), h('span', { class: 'meta' }, m.on ? 'Turns calls ' + WS[w] + ' records with orch Companion into text' : 'Not set up yet')),
        m.on ? sw(m.ws.includes(w), 'Meeting transcripts for ' + WS[w], on => meetGive(w, on), 'c:meet') : h('button', { class: 'btn outline sm', type: 'button', 'data-fk': 'c:meet:on', onclick: meetDialog }, 'Set up')),
      h('div', { class: 'list-row c-voice' }, h('span', { class: 'grow c-name' }, h('strong', {}, 'Voice typing'), h('span', { class: 'meta' }, 'For the phone app, the same for every workspace')), statePill(v.on),
        h('button', { class: 'link-quiet', type: 'button', 'data-fk': 'c:voice', onclick: () => setView('all', 'svc-voice') }, 'Manage voice typing'))));
}
function allTools() {
  return [
    KIND_IDS.map(kind => {
      const k = KINDS[kind], list = itemsOf(kind);
      return h('section', { class: 'card', 'aria-label': k.title },
        h('div', { class: 'card-h' }, ico(k.icon), h('h2', {}, k.title), h('span', { class: 'count' }, String(list.length)), h('span', { class: 'meta rs-say' }, k.say)),
        list.length ? list.map(it => h('div', { class: 'list-row' },
          h('span', { class: 'grow c-name' }, h('strong', { class: kind === 'secrets' ? 'mono' : '' }, it.name), h('span', { class: 'meta' }, it.line + ' · changed ' + it.changed + ' · ' + usedWords(users(it)))),
          h('div', { class: 'row-acts' },
            h('button', { class: 'btn outline sm', type: 'button', 'data-fk': 'l:w:' + it.id, onclick: () => itemSheet(it.id) }, 'Who gets it'),
            h('button', { class: 'btn outline sm', type: 'button', 'data-fk': 'l:r:' + it.id, onclick: () => replaceDialog(it.id) }, 'Replace'),
            h('button', { class: 'btn ghost sm', type: 'button', onclick: () => removeItem(it.id) }, 'Remove'))))
          : h('div', { class: 'list-row' }, h('span', { class: 'grow muted' }, 'No ' + k.many + ' yet.'), h('button', { class: 'btn outline sm', type: 'button', onclick: () => addDialog(kind) }, 'Add ' + k.one)));
    }),
    services()];
}
function services() {
  return [servicesHead(), serviceCard('voice', 'svc'), serviceCard('meet', 'svc')];
}
function draw() {
  const none = !state.items.length;
  const tab = (id, text) => h('button', { class: 'btn', type: 'button', 'aria-pressed': String(view === id), 'data-fk': 'tab:' + id, onclick: () => setView(id) }, text);
  show(
    h('header', { class: 'page-heading' },
      h('div', {}, h('h1', {}, 'Shared tools'), h('p', {}, summaryLine())),
      !none && h('div', { class: 'actions' }, h('button', { class: 'btn primary', type: 'button', 'data-fk': 'add', onclick: () => addDialog() }, ico('plus'), 'Add a tool'))),
    none ? [emptyCard(), services()]
      : [h('div', { class: 'segmented', role: 'group', 'aria-label': 'Show' }, tab('ws', 'By workspace'), tab('all', 'All tools and services')),
        view === 'ws' ? h('div', { class: 'split-view', 'data-picked': picked ? '' : null }, wsList(), wsPanel(cur)) : allTools()]);
}
readAddress();
if (new URLSearchParams(location.search).has('picked')) picked = true;
draw();
