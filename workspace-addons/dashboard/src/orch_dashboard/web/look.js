'use strict';
// Workspace look: the badge (icon or letter on a colour), the Settings > General picker (categories + recent),
// the Workspace profile card (name, one description, tags, icon and colour, relay state), the "shared pages" switch and the favicon.
// Data: state.look from the server (orch look show / status / profile); the 100 icons and 12 colours in look-icons.js.
// Everything is built with createElement and textContent: a workspace name is never put into markup.
(() => {
  const D = window.OrchLookData;
  if (!D) return;
  const COLORS = D.colors, BYID = Object.fromEntries(COLORS.map(c => [c.id, c]));
  const RECENT_KEY = 'orch.look.recent';
  // A profile Save writes name, description and tags one after the other: what is being saved is kept here until
  // the last write is done, so a reload in between brings it back instead of losing the rest (#1402)
  const PENDING_KEY = 'orch.look.profile-pending', PENDING_FOR = 120000;
  const SVGNS = 'http://www.w3.org/2000/svg';
  const EXTRA = {finance: ['wallet', 'savings', 'cash', 'bank', 'receipt', 'growth', 'calculator'], bills: ['receipt'], taxes: ['bank', 'legal'], budget: ['savings', 'calculator']};

  let look = null, name = 'Workspace', owner = null;
  let open = false, more = false, short = [], draft = {icon: null, color: null}, cat = null, light = false;
  let editing = false, pd = {name: '', description: '', tags: [], tag: '', icon: null}, ws = {name: '', description: '', tags: []}, busy = false, saving = false, status = '', statusTone = 'ok';

  const clean = v => String(v == null ? '' : v).normalize('NFC').trim();
  function hash(text) {
    let h = 5381;
    for (const b of new TextEncoder().encode(clean(text))) h = (Math.imul(h, 33) + b) >>> 0;
    return h;
  }
  const defaultColor = text => COLORS[hash(text) % COLORS.length].id;
  function letter(text) {
    const c = Array.from(clean(text)).find(ch => /[\p{L}\p{N}]/u.test(ch));
    if (!c) return '?';
    const u = c.toUpperCase();
    return Array.from(u).length === 1 ? u : c;
  }
  const resolve = (l, text) => ({icon: l && D.icons[l.icon] ? l.icon : null, color: l && BYID[l.color] ? l.color : defaultColor(text)});

  function n(tag, attrs = {}, ...kids) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === 'className') node.className = v;
      else if (k === 'disabled' || k === 'hidden') node[k] = !!v;
      else node.setAttribute(k, v === true ? '' : String(v));
    }
    node.append(...kids.flat().filter(x => x != null && x !== false));
    return node;
  }

  const parsed = {};
  function svgIcon(id, px) {
    const i = D.icons[id];
    if (!i) return null;
    if (!parsed[id]) {
      const doc = new DOMParser().parseFromString(`<svg xmlns="${SVGNS}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${i.b}</svg>`, 'image/svg+xml');
      parsed[id] = doc.documentElement;
    }
    const s = document.importNode(parsed[id], true);
    s.setAttribute('width', px); s.setAttribute('height', px);
    return s;
  }

  // A badge: tinted rounded square with the icon, or the first letter of the name, in the colour.
  function badge(l, text, size = 32, opts = {}) {
    const r = resolve(l, text);
    const node = n('span', {className: 'wsb s' + size + (opts.light ? ' light' : ''), 'data-c': r.color, role: 'img', 'aria-label': clean(text)});
    if (r.icon) node.append(svgIcon(r.icon, Math.round(size * (size <= 20 ? 0.75 : 0.52))));
    else node.append(n('b', {}, letter(text)));
    return node;
  }

  // ---- favicon: the same badge as a small SVG
  const mix = (hex, pct) => {
    const c = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16)), bg = [0x15, 0x18, 0x1d];
    return '#' + c.map((v, i) => Math.round(v * pct + bg[i] * (1 - pct)).toString(16).padStart(2, '0')).join('');
  };
  const xml = t => t.replace(/[&<>"']/g, ch => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[ch]));
  function faviconHref(l, text) {
    const r = resolve(l, text), tone = BYID[r.color].dark;
    const glyph = r.icon
      ? `<g transform="translate(5 5) scale(.917)" fill="none" stroke="${tone}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">${D.icons[r.icon].b}</g>`
      : `<text x="16" y="23" text-anchor="middle" font-family="system-ui,sans-serif" font-weight="700" font-size="20" fill="${tone}">${xml(letter(text))}</text>`;
    const svg = `<svg xmlns="${SVGNS}" viewBox="0 0 32 32"><rect width="32" height="32" rx="8" fill="${mix(tone, 0.18)}"/>${glyph}</svg>`;
    return 'data:image/svg+xml,' + encodeURIComponent(svg);
  }
  function paintFavicon() {
    const link = document.querySelector('link[rel="icon"]');
    if (look && link) {
      link.setAttribute('href', faviconHref(look, name));
      document.title = clean(name) + ' · orch';
    }
  }

  // ---- recent icons (kept in this browser)
  const recent = () => { try { const v = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]'); return Array.isArray(v) ? v.filter(i => D.icons[i]).slice(0, 8) : []; } catch (_) { return []; } };
  const remember = id => { if (!id) return; try { localStorage.setItem(RECENT_KEY, JSON.stringify([id, ...recent().filter(i => i !== id)].slice(0, 8))); } catch (_) { /* no storage */ } };

  function suggested() {
    const words = (clean(name) + ' ' + clean(look && look.description)).toLowerCase().match(/[a-z]{3,}/g) || [];
    const out = new Set();
    words.forEach(w => (EXTRA[w] || []).forEach(i => D.icons[i] && out.add(i)));
    Object.entries(D.icons).forEach(([id, i]) => { if (words.some(w => (i.l + ' ' + i.k).toLowerCase().split(' ').includes(w))) out.add(id); });
    return [...out].slice(0, 7);
  }

  const lookText = l => {
    const r = resolve(l, name), set = l && BYID[l.color];
    return (r.icon ? D.icons[r.icon].l : 'First letter') + ' · ' + (set ? set.label : 'Automatic colour');
  };

  function tab(key, label) {
    return n('button', {type: 'button', role: 'tab', className: 'lk-chip', 'data-lk': 'cat', 'data-v': key, 'data-key': 'lk-cat-' + key, 'aria-pressed': String(cat === key)}, label);
  }
  function tile(id) {
    const label = id ? D.icons[id].l : 'First letter';
    return n('button', {type: 'button', className: 'lk-tile', 'data-lk': 'icon', 'data-v': id || '', 'data-key': 'lk-icon-' + (id || 'none'), title: label, 'aria-pressed': String((draft.icon || null) === id)},
      id ? svgIcon(id, 20) : n('b', {}, letter(name)), n('span', {}, label));
  }

  // The first 12 icons: the current choice, recent ones, suggested ones, then the rest in order.
  // Taken once when the picker opens so tiles never move under the pointer.
  function firstIcons() {
    return [...new Set([draft.icon, look.icon, ...recent(), ...suggested(), ...Object.keys(D.icons)].filter(i => i && D.icons[i]))].slice(0, 12);
  }

  function picker() {
    const rec = recent();
    if (!cat || (cat === 'recent' && !rec.length)) cat = rec.length ? 'recent' : 'suggested';
    const cats = [...(rec.length ? [['recent', 'Recent']] : []), ['suggested', 'Suggested'], ...D.categories.map(c => [c.id, c.label])];
    const ids = cat === 'recent' ? rec : cat === 'suggested' ? suggested() : Object.keys(D.icons).filter(i => D.icons[i].c === cat);
    const tone = draft.color || defaultColor(name);
    const swatches = [n('button', {type: 'button', className: 'lk-sw auto', 'data-lk': 'color', 'data-v': '', 'data-key': 'lk-color-auto', title: 'Automatic', 'aria-label': 'Automatic colour', 'aria-pressed': String(!draft.color)})]
      .concat(COLORS.map(c => n('button', {type: 'button', className: 'lk-sw', 'data-c': c.id, 'data-lk': 'color', 'data-v': c.id, 'data-key': 'lk-color-' + c.id, title: c.label, 'aria-label': c.label, 'aria-pressed': String(draft.color === c.id)})));
    const changed = (draft.icon || null) !== (look.icon || null) || (draft.color || null) !== (look.color || null);
    const prev = (size, label) => n('div', {className: 'lk-pv-row'}, badge(draft, name, size, {light}), n('div', {}, n('b', {}, clean(name)), n('div', {className: 'meta'}, label)));
    const icons = more
      ? [n('div', {className: 'lk-chips', role: 'tablist', 'aria-label': 'Icon groups'}, cats.map(([k, l]) => tab(k, l))),
        n('div', {className: 'lk-grid', 'data-key': 'lk-grid'}, cat === 'suggested' || cat === 'recent' ? tile(null) : null, ids.map(tile))]
      : [n('div', {className: 'lk-grid', 'data-key': 'lk-grid'}, tile(null), short.map(tile))];
    return n('div', {className: 'lk-picker', 'data-key': 'lk-picker', 'data-c': tone},
      n('div', {},
        n('p', {className: 'meta'}, 'Icon'),
        icons,
        n('button', {type: 'button', className: 'btn ghost sm', 'data-lk': 'more', 'data-key': 'lk-more', 'aria-expanded': String(more)}, more ? 'Fewer icons' : 'More icons'),
        n('p', {className: 'meta lk-colour-label'}, 'Colour · ', n('b', {}, draft.color ? BYID[draft.color].label : 'Automatic')),
        n('div', {className: 'lk-swatches', role: 'group', 'aria-label': 'Colour'}, swatches)),
      n('div', {className: 'lk-preview' + (light ? ' light' : ''), 'aria-live': 'polite'},
        n('div', {className: 'lk-pv-head'}, n('p', {className: 'eyebrow grow'}, 'How it looks'),
          n('button', {type: 'button', className: 'btn ghost sm', 'data-lk': 'light', 'data-key': 'lk-light'}, light ? 'Dark' : 'Light')),
        prev(32, 'In the dashboard, on your phone and on shared pages')),
      n('div', {className: 'lk-foot'},
        n('span', {className: 'meta grow'}, 'Shown in the dashboard, on your phone and on shared pages.'),
        n('button', {type: 'button', className: 'btn ghost sm', 'data-lk': 'cancel', 'data-key': 'lk-cancel'}, 'Cancel'),
        n('button', {type: 'button', className: 'btn primary sm', 'data-lk': 'save', 'data-key': 'lk-save', disabled: !changed || busy}, 'Save')));
  }

  // ---- Workspace profile card: name, one description, tags, icon and colour, and (relay on) its state there.
  const TAGMAX = 4;
  const tagClean = t => clean(t).toLowerCase().replace(/[\s_]+/g, '-').replace(/[^a-z0-9-]/g, '').replace(/^-+|-+$/g, '').slice(0, 24);
  const shownDescription = () => ws.description || (look && look.description) || '';
  const shownTags = () => (ws.tags && ws.tags.length ? ws.tags : (look && look.tags) || []);  // the workspace's own first, then the relay's
  function addTag() {
    const t = tagClean(pd.tag);
    pd.tag = '';
    if (t && !pd.tags.includes(t) && pd.tags.length < TAGMAX) pd.tags = [...pd.tags, t];
  }
  function profileRow(label, view, edit, key) {
    return n('div', {className: 'card-row name-row', 'data-key': 'pf-' + key + '-row'}, n('span', {className: 'set-label'}, label), editing && edit ? n('div', {className: 'grow set-ctl lk-desc-edit'}, edit) : n('div', {className: 'grow set-ctl'}, view));
  }
  function chips(tags, removable) {
    return n('div', {className: 'lk-tags', 'data-key': 'pf-tags'}, tags.map(t => n('span', {className: 'chip'}, t, removable ? n('button', {type: 'button', className: 'lk-tag-x', 'data-lk': 'tag-del', 'data-v': t, 'aria-label': 'Remove ' + t}, '×') : null)));
  }
  function relayRow() {
    const svc = look.service;
    if (!svc) return null;
    const where = svc === 'publish' ? 'publish' : 'relay';
    const pend = look.waiting;
    return n('div', {className: 'card-row', 'data-key': 'pf-relay-row'}, n('span', {className: 'set-label'}, 'On the ' + (where === 'relay' ? 'phone link' : where)),
      n('div', {className: 'grow'},
        look.relay_name ? n('p', {className: 'set-ctl', 'data-testid': 'profile-relay-name'}, 'Name on ' + (where === 'relay' ? 'phone link' : where) + ': ' + look.relay_name + ' — set by the ' + (where === 'relay' ? 'phone link' : where) + ' owner') : null,
        n('p', {className: 'meta lk-pending', 'data-testid': 'profile-relay-state'}, pend ? 'Waiting for ' + (where === 'relay' ? 'phone link' : where) + ' approval' : 'Live on ' + (where === 'relay' ? 'phone link' : where)),
        pend && look.pending != null ? n('p', {className: 'meta'}, look.pending ? 'Proposed: “' + look.pending + '”' : 'Proposed: remove the description') : null,
        pend && look.pending_tags ? n('p', {className: 'meta'}, look.pending_tags.length ? 'Proposed tags: ' + look.pending_tags.join(', ') : 'Proposed: remove all tags') : null));
  }
  function profileCard() {
    if (!look) return null;
    const svc = look.service;
    const tagsNow = shownTags();
    const foot = editing ? n('div', {className: 'card-row'}, n('div', {className: 'grow'}), n('button', {type: 'button', className: 'btn ghost sm', 'data-lk': 'pf-cancel', 'data-key': 'pf-cancel'}, 'Cancel'),
      n('button', {type: 'button', className: 'btn primary sm', 'data-lk': 'pf-save', 'data-key': 'pf-save', disabled: busy}, svc ? 'Save and send' : 'Save')) : null;
    // Suggest: orch works out name, description, tags and an icon from the folder; they land in the edit fields
    // and nothing is saved until Save.
    return n('div', {className: 'stack', 'data-key': 'settings-profile', 'data-testid': 'settings-profile'},
      n('div', {className: 'row'}, n('h2', {className: 'set-sub grow'}, 'Workspace profile'),
        n('button', {type: 'button', className: 'btn ghost sm', 'data-lk': 'pf-suggest', 'data-key': 'pf-suggest', 'data-testid': 'profile-suggest', disabled: busy,
          title: 'Fill in name, description, tags and icon from what this workspace is about. Nothing is saved until you press Save.'}, 'Suggest')),
      n('div', {className: 'card'},
        profileRow('Name', n('div', {className: 'row'}, n('p', {className: 'grow', 'data-key': 'pf-name-value'}, ws.name || name),
          n('button', {type: 'button', className: 'btn sm', 'data-lk': 'pf-edit', 'data-key': 'pf-edit'}, 'Edit')),
        [n('input', {className: 'input', type: 'text', maxlength: 60, 'data-key': 'pf-name', 'data-lk-input': 'name', 'aria-label': 'Name', value: pd.name, placeholder: name}),
          n('p', {className: 'meta'}, 'The name shown for this workspace, up to 60 characters. Your folder keeps its own name.')], 'name'),
        profileRow('Description', n('p', {className: shownDescription() ? '' : 'meta', 'data-key': 'pf-description-value'}, shownDescription() || 'Not set'),
          [n('input', {className: 'input', type: 'text', maxlength: 280, 'data-key': 'pf-description', 'data-lk-input': 'description', 'aria-label': 'Description', value: pd.description, placeholder: 'For example: our website and newsletter'}),
            n('p', {className: 'meta'}, 'One short line about what this workspace is for. Up to 280 characters.' + (svc ? ' It is sent to the ' + (svc === 'publish' ? 'publish' : 'phone link') + ' too, for your phone and shared pages.' : ''))], 'description'),
        profileRow('Tags', tagsNow.length ? chips(tagsNow, false) : n('p', {className: 'meta'}, 'None'),
          [chips(pd.tags, true), pd.tags.length < TAGMAX ? n('div', {className: 'row'}, n('input', {className: 'input', type: 'text', maxlength: 24, 'data-key': 'pf-tag', 'data-lk-input': 'tag', 'aria-label': 'New tag', value: pd.tag, placeholder: 'tag'}),
            n('button', {type: 'button', className: 'btn sm', 'data-lk': 'tag-add', 'data-key': 'pf-tag-add'}, 'Add')) : null,
            n('p', {className: 'meta'}, (svc ? 'Up to four short words, so others find this workspace.' : 'Up to four short words about this workspace.') + ' Each up to 24 characters: letters, digits and hyphens, shown in lowercase.')], 'tags'),
        foot,
        editing && pd.icon ? n('div', {className: 'card-row', 'data-key': 'lk-look-row'}, n('span', {className: 'set-label'}, 'Icon and colour'),
          n('div', {className: 'grow lk-current'}, badge({icon: pd.icon, color: look.color}, name, 32), n('span', {className: 'meta', 'data-testid': 'look-summary'}, 'Suggested: ' + D.icons[pd.icon].l + ' · saved with the rest')),
          n('button', {type: 'button', className: 'btn ghost sm', 'data-lk': 'pf-icon-keep', 'data-key': 'pf-icon-keep'}, 'Keep current'))
        : n('div', {className: 'card-row', 'data-key': 'lk-look-row'}, n('span', {className: 'set-label'}, 'Icon and colour'),
          n('div', {className: 'grow lk-current'}, badge(open ? draft : look, name, 32), n('span', {className: 'meta', 'data-testid': 'look-summary'}, lookText(open ? draft : look))),
          open ? null : n('button', {type: 'button', className: 'btn sm', 'data-lk': 'open', 'data-key': 'lk-open', 'data-testid': 'look-change'}, 'Change')),
        open ? picker() : null,
        relayRow()),
      status ? n('p', {className: 'meta lk-status ' + statusTone, role: 'status', 'data-key': 'lk-status'}, status) : null,
      !open && !(look.icon || look.color) && look.set_by == null ? n('p', {className: 'meta'}, 'Nobody has picked an icon yet. A helper can pick one for you, or press Change.') : null);
  }

  const pending = {
    get() { try { const v = JSON.parse(window.sessionStorage.getItem(PENDING_KEY) || 'null'); return v && Date.now() - v.at < PENDING_FOR && Array.isArray(v.tags) ? v : null; } catch (_) { return null; } },
    keep(v) { try { window.sessionStorage.setItem(PENDING_KEY, JSON.stringify({...v, at: Date.now()})); } catch (_) { /* no storage */ } },
    drop() { try { window.sessionStorage.removeItem(PENDING_KEY); } catch (_) { /* no storage */ } },
  };
  // After a reload: a Save that did not finish opens the card again with what the person typed (nothing is sent by itself)
  function resumePending() {
    const p = pending.get();
    if (!p) return;
    if (clean(p.name) === ws.name && clean(p.description) === ws.description && p.tags.join(',') === ws.tags.join(',')) { pending.drop(); return; }
    editing = true;
    pd = {name: clean(p.name), description: clean(p.description), tags: p.tags.map(tagClean).filter(Boolean).slice(0, TAGMAX), tag: '', icon: null};
    status = 'Your last Save did not finish. Press Save to keep these changes.'; statusTone = 'bad';
  }

  async function saveProfile() {
    if (saving) return;  // Enter in a field and the Save button must not send everything twice
    saving = true;
    try { await saveProfileNow(); } finally { saving = false; }
  }
  async function saveProfileNow() {
    const svc = look.service, sent = [];
    const name2 = clean(pd.name), desc2 = clean(pd.description);
    pending.keep({name: name2, description: desc2, tags: [...pd.tags]});
    if (name2 !== clean(ws.name) && (name2 || ws.name)) {
      const r = await run('workspace.set', {field: 'name', text: name2});
      if (!r || !r.ok) return;
      ws.name = name2;
    }
    const descChanged = desc2 !== clean(look.pending != null ? look.pending : look.description);
    if (desc2 !== clean(ws.description)) {
      const r = await run('workspace.set', {field: 'description', text: desc2});
      if (!r || !r.ok) return;
      ws.description = desc2;
    }
    if (pd.tags.join(',') !== (ws.tags || []).join(',')) {
      const r = await run('workspace.set', {field: 'tags', text: pd.tags.join(',')});
      if (!r || !r.ok) return;
      ws.tags = [...pd.tags];
    }
    if (svc) {
      const body = {service: svc};
      if (descChanged) body.description = desc2;
      if (pd.tags.join(',') !== (look.tags || []).join(',')) body.tags = pd.tags;
      if (body.description != null || body.tags) {
        const r = await run('look.profile', body);
        if (!r || !r.ok) return;
        if (body.description != null) look.pending = desc2;
        if (body.tags) look.pending_tags = body.tags;
        look.waiting = true;
        sent.push(svc === 'publish' ? 'publish' : 'relay');
      }
    }
    if (pd.icon && pd.icon !== look.icon) {  // the suggested icon, kept by the person: saved like a Change > Save
      const r = await run('look.set', {icon: pd.icon, color: look.color || null});
      if (!r || !r.ok) return;
      remember(pd.icon); Object.assign(look, {icon: pd.icon, set_by: 'human'}); paintFavicon();
      window.dispatchEvent(new CustomEvent('orch:look-saved'));
    }
    editing = false;
    pending.drop();
    status = sent.length ? 'Saved. Sent to the ' + sent[0] + ' for approval; it goes live when the owner approves.' : 'Saved.';
    statusTone = 'ok';
    repaint();
  }

  // Who owns this workspace: the person chosen in "You: ..." (switch person). Shown here only; it is not sent to other workspaces.
  function ownerRow() {
    return n('div', {className: 'card-row', 'data-key': 'lk-owner-row'}, n('span', {className: 'set-label'}, 'Owner'),
      n('div', {className: 'grow'},
        n('p', {className: 'set-ctl', 'data-testid': 'look-owner'}, owner || 'Not set'),
        n('p', {className: 'meta'}, owner ? 'Taken from “You” in the sidebar. Only you see it here; it is not sent to other workspaces.' : 'Pick your name in the sidebar. Only you see it here; it is not sent to other workspaces.')));
  }

  let sectionTitle = null;
  function section() {
    if (!look) return null;
    const on = look.shared_pages !== false;
    return n('div', {className: 'stack', 'data-key': 'settings-look', 'data-testid': 'settings-look'},
      // the sharing add-on's own menu name (RP8 B: one word for it everywhere); the page code never names an add-on
      // On the sharing add-on's own Settings page (W-059) the page already names the add-on: the heading says what the
      // rows are about (`sectionTitle`, kept for the repaint after a click).
      n('h2', {className: 'set-sub'}, sectionTitle || ((typeof addons === 'function' && typeof addonLabel === 'function' && addons().some(a => a.dashboard?.panel === 'links')) ? addonLabel(addons().find(a => a.dashboard?.panel === 'links')) : 'Shared pages')),
      n('div', {className: 'card'},
        ownerRow(),
        // Like every other switch row: the words left, the switch right, one row at any width.
        n('div', {className: 'card-row lk-shared-row', 'data-key': 'lk-shared-row'},
          n('div', {className: 'grow'}, n('h3', {}, 'Shared pages: show workspace name and icon'),
            n('p', {className: 'meta'}, 'On files you share with a link. Turn off to show nothing.')),
          n('span', {className: 'switch-text', 'aria-hidden': 'true'}, on ? 'On' : 'Off'),
          n('button', {type: 'button', className: 'switch', role: 'switch', 'aria-checked': String(on), 'aria-label': 'Show workspace name and icon on shared pages', 'data-lk': 'shared', 'data-key': 'lk-shared', 'data-testid': 'look-shared-pages', disabled: busy})),
        typeof look.link_previews === 'boolean' ? n('div', {className: 'card-row lk-shared-row', 'data-key': 'lk-previews-row'},
          n('div', {className: 'grow'}, n('h3', {}, 'Show a preview in chats'),
            n('p', {className: 'meta'}, 'Anyone with the link, and some chat apps, can see the preview picture and title. The file itself stays encrypted.')),
          n('span', {className: 'switch-text', 'aria-hidden': 'true'}, look.link_previews ? 'On' : 'Off'),
          n('button', {type: 'button', className: 'switch', role: 'switch', 'aria-checked': String(look.link_previews), 'aria-label': 'Show a preview in chats', 'data-lk': 'previews', 'data-key': 'lk-previews', 'data-testid': 'look-link-previews', disabled: busy})) : null),
      null);
  }

  function repaint() {
    for (const [sel, make] of [['settings-look', section], ['settings-profile', profileCard]]) {
      const host = document.querySelector('[data-key="' + sel + '"]');
      if (!host) continue;
      const a = document.activeElement, key = a && a.dataset ? a.dataset.key : null;
      const keep = host.contains(a) && a.matches('input') ? [a.selectionStart, a.selectionEnd] : null;
      const next = make();
      host.replaceChildren(...(next ? [...next.childNodes] : []));
      if (key) {
        const again = [...host.querySelectorAll('[data-key]')].find(x => x.dataset.key === key);
        if (again && !again.disabled) { again.focus({preventScroll: true}); if (keep && again.setSelectionRange) again.setSelectionRange(...keep); }
      }
    }
    window.dispatchEvent(new CustomEvent('orch:look-painted'));
  }

  async function run(op, args) {
    if (busy || typeof window.orchAct !== 'function') return null;
    busy = true; repaint();
    const r = await window.orchAct(op, args);
    busy = false;
    if (!r.ok) { status = r.text || 'That did not work. Try again.'; statusTone = 'bad'; window.orch?.toast(status, 'error'); }
    repaint();
    return r;
  }

  document.addEventListener('input', e => {
    const k = e.target.dataset && e.target.dataset.lkInput;
    if (k) pd[k] = e.target.value;
  });
  document.addEventListener('keydown', e => {
    const k = e.target.dataset && e.target.dataset.lkInput;
    if (!k) return;
    if (e.key === 'Escape' && editing) { editing = false; repaint(); }
    if (e.key === 'Enter') { e.preventDefault(); if (k === 'tag') { addTag(); repaint(); document.querySelector('[data-key="pf-tag"]')?.focus(); } else document.querySelector('[data-lk="pf-save"]')?.click(); }
  });
  document.addEventListener('click', async e => {
    const t = e.target.closest('[data-lk]');
    if (!t || !look || t.disabled) return;
    const v = t.dataset.v;
    switch (t.dataset.lk) {
      case 'open': open = true; more = false; draft = {icon: look.icon || null, color: look.color || null}; short = firstIcons(); cat = null; status = ''; repaint(); break;
      case 'cancel': open = false; repaint(); break;
      case 'icon': draft.icon = v || null; if (draft.icon && !short.includes(draft.icon)) short = [draft.icon, ...short].slice(0, 12); repaint(); break;
      case 'color': draft.color = v || null; repaint(); break;
      case 'cat': cat = v; repaint(); break;
      case 'more': more = !more; repaint(); break;
      case 'light': light = !light; repaint(); break;
      case 'save': {
        const r = await run('look.set', {icon: draft.icon, color: draft.color});
        if (r && r.ok) { remember(draft.icon); Object.assign(look, {icon: draft.icon, color: draft.color, set_by: 'human'}); open = false; status = 'Saved. Your phone and shared pages show it at their next refresh.'; statusTone = 'ok'; paintFavicon(); repaint(); window.dispatchEvent(new CustomEvent('orch:look-saved')); }
        break;
      }
      case 'pf-suggest': {
        const r = await run('workspace.propose', {});
        const p = r && r.ok && r.state && r.state.proposal;
        if (!p) { if (r && r.ok) { status = 'No suggestion this time. Press Edit to fill it in yourself.'; statusTone = 'bad'; repaint(); } break; }
        const tags = (Array.isArray(p.tags) ? p.tags : []).map(tagClean).filter(Boolean).slice(0, TAGMAX);
        editing = true; open = false;
        pd = {name: clean(p.name) || ws.name, description: clean(p.description) || shownDescription(), tags: tags.length ? tags : [...shownTags()], tag: '',
          icon: p.icon && D.icons[p.icon] && p.icon !== look.icon && look.set_by !== 'human' ? p.icon : null};
        status = 'Here is a suggestion. Change what you like, then press ' + (look.service ? 'Save and send' : 'Save') + '. Nothing is saved until then.'; statusTone = 'ok';
        repaint(); document.querySelector('[data-key="pf-name"]')?.focus();
        break;
      }
      case 'pf-icon-keep': pd.icon = null; repaint(); break;
      case 'pf-edit': editing = true; pd = {name: ws.name, description: shownDescription(), tags: [...shownTags()], tag: '', icon: null}; status = ''; repaint(); document.querySelector('[data-key="pf-name"]')?.focus(); break;
      case 'pf-cancel': editing = false; pd.icon = null; status = ''; pending.drop(); repaint(); break;
      case 'tag-add': addTag(); repaint(); document.querySelector('[data-key="pf-tag"]')?.focus(); break;
      case 'tag-del': pd.tags = pd.tags.filter(x => x !== v); repaint(); break;
      case 'pf-save': await saveProfile(); break;
      case 'shared': {
        const want = look.shared_pages === false;
        const r = await run('look.shared', {on: want});
        if (r && r.ok) { look.shared_pages = want; status = want ? 'Shared pages show the workspace name and icon.' : 'Shared pages no longer show the workspace name and icon.'; statusTone = 'ok'; repaint(); }
        break;
      }
      case 'previews': {
        const want = look.link_previews === false;
        const r = await run('look.previews', {on: want});
        if (r && r.ok) { look.link_previews = want; repaint(); }
        break;
      }
    }
  });

  window.addEventListener('orch:state', e => {
    look = e.detail && e.detail.look ? e.detail.look : null;
    // E2E r12 #20: the workspace's own name (Settings > Workspace) like the header, the folder only without one
    name = clean(e.detail && e.detail.settings && e.detail.settings.ws_name) || clean(e.detail && e.detail.workspace) || 'Workspace';
    const fill = !editing;
    if (fill) ws = {name: clean(e.detail && e.detail.settings && e.detail.settings.ws_name), description: clean(e.detail && e.detail.settings && e.detail.settings.ws_description), tags: (Array.isArray(e.detail && e.detail.settings && e.detail.settings.ws_tags) ? e.detail.settings.ws_tags : []).filter(t => typeof t === 'string').map(tagClean).filter(Boolean).slice(0, TAGMAX)};
    if (fill && !saving && e.detail && e.detail.settings) resumePending();
    owner = clean(e.detail && e.detail.people && e.detail.people.me) || null;
    if (look) {
      if (!open) draft = {icon: look.icon || null, color: look.color || null};
      paintFavicon();
    }
    if (look && !e.detail.__lookKeep) repaint();
  });

  window.OrchLook = {
    badge, resolve, defaultColor, letter, faviconHref,
    current: () => look, name: () => name,
    settingsSection: title => { sectionTitle = typeof title === 'string' && title ? title : null; return section(); }, profileCard: () => profileCard(),
  };
})();
