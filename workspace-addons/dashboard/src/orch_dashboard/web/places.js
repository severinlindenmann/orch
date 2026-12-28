'use strict';
// Saved places (ORCH-1273, owner picked option A on ORCH-1036): the person's own list of dashboards, relay and publish
// pages, kept in this browser (localStorage of this address). Pure logic, no page markup: switcher.js draws it.
// - Each place has its own id and a time of last change; a removed place is kept as a removed mark for 90 days so it
//   does not come back from another dashboard's list.
// - The same workspace under two addresses is one row (joined by its workspace id); the address that last worked wins,
//   but an https address is never replaced by its http copy.
// - Local addresses (127.0.0.1, localhost) stay in this browser: they are never put into a link, because on another
//   device they mean that device.
// - Places that arrive in a link are never added by themselves: they come back as "new" for the keep question, and
//   only places the person kept are passed on. A link can never change the address of a place already saved.
// - Checks on everything that arrives: only http/https addresses, no sign-in data in the address, names up to 40
//   characters, colours from the badge palette, at most 50 places.
(() => {
  const KEY = 'orch.places.v1';
  const MAX = 50, NAME_MAX = 40, URL_MAX = 300, LINK_MAX = 8000;
  const KEEP_REMOVED = 90 * 24 * 3600 * 1000, SKEW = 5 * 60 * 1000;
  const KINDS = ['workspace', 'relay', 'publish'];
  const COLORS = ['teal', 'green', 'lime', 'amber', 'orange', 'red', 'pink', 'violet', 'indigo', 'blue', 'cyan', 'slate'];
  const ID = /^[a-z0-9]{8,32}$/, WSID = /^[A-Za-z0-9_-]{4,64}$/, ICON = /^[a-z0-9-]{1,32}$/;

  const num = v => (Number.isFinite(v) && v >= 0 ? Math.floor(v) : 0);
  const cleanName = s => String(s == null ? '' : s).replace(/[\u0000-\u001f\u007f-\u009f​-‏‪-‮⁦-⁩]/g, '').replace(/\s+/g, ' ').trim().slice(0, NAME_MAX);

  // An address the person pasted or that arrived in a link: { ok: true, url } with the address in one form
  // (scheme, host, port, path; no query, no #part), or { ok: false, why } in plain words.
  function address(raw) {
    let s = String(raw == null ? '' : raw).trim();
    if (!s) return {ok: false, why: 'Paste the address of the page.'};
    if (s.length > URL_MAX) return {ok: false, why: 'This address is too long.'};
    if (!/^[a-z][a-z0-9+.-]*:/i.test(s)) s = (/^(127\.|localhost\b|\[::1\])/i.test(s) ? 'http://' : 'https://') + s;
    let u;
    try { u = new URL(s); } catch (_) { return {ok: false, why: 'This is not a web address.'}; }
    if (u.protocol !== 'https:' && u.protocol !== 'http:') return {ok: false, why: 'Only web addresses (https:// or http://) can be saved.'};
    if (u.username || u.password) return {ok: false, why: 'Remove the name and password from the address.'};
    if (!u.hostname || u.hostname.includes('%')) return {ok: false, why: 'This is not a web address.'};  // Chrome writes a space as %20
    const path = u.pathname.replace(/\/+$/, '');
    return {ok: true, url: u.protocol + '//' + u.host + path};
  }
  const hostOf = url => { try { return new URL(url).hostname.toLowerCase(); } catch (_) { return ''; } };
  function isLocal(url) {
    const h = hostOf(url);
    return h === 'localhost' || h.endsWith('.localhost') || /^127\.\d+\.\d+\.\d+$/.test(h) || h === '[::1]' || h === '::1';
  }
  const isSecure = url => /^https:/i.test(url) || isLocal(url);

  // One place in its checked form, or null when something does not fit. A removed mark keeps only id, url and times.
  function check(p) {
    if (!p || typeof p !== 'object' || !ID.test(String(p.id || ''))) return null;
    const a = address(p.url);
    if (!a.ok) return null;
    const out = {id: p.id, url: a.url, changed: num(p.changed)};
    if (num(p.removed)) { out.removed = num(p.removed); return out; }
    out.kind = KINDS.includes(p.kind) ? p.kind : 'workspace';
    out.name = cleanName(p.name) || hostOf(a.url);
    if (COLORS.includes(p.color)) out.color = p.color;
    if (typeof p.icon === 'string' && ICON.test(p.icon)) out.icon = p.icon;
    if (typeof p.wsid === 'string' && WSID.test(p.wsid)) out.wsid = p.wsid;
    if (num(p.opened)) out.opened = num(p.opened);
    if (p.visited === true) out.visited = true;
    return out;
  }
  const live = list => list.filter(p => !p.removed);

  function newId(rand) {
    const c = typeof crypto !== 'undefined' && crypto.getRandomValues ? crypto : null;
    const r = typeof rand === 'function' ? rand : c ? () => c.getRandomValues(new Uint32Array(1))[0] / 4294967296 : Math.random;
    let s = '';
    while (s.length < 12) s += Math.floor(r() * 36).toString(36);
    return s.slice(0, 12);
  }

  // Tidy a list: checked places only, removed marks older than 90 days dropped, one row per id (latest change wins,
  // a removed mark wins on a tie), one row per workspace id and per address, at most 50 live places.
  function tidy(list, now) {
    const byId = new Map();
    for (const raw of Array.isArray(list) ? list : []) {
      const p = check(raw);
      if (!p) continue;
      if (p.removed && now - p.removed > KEEP_REMOVED) continue;
      const old = byId.get(p.id);
      if (!old || p.changed > old.changed || (p.changed === old.changed && p.removed && !old.removed)) byId.set(p.id, p);
    }
    const out = [...byId.values()];
    // Same place = same workspace id or same address. The best row is taken first (https, then the one that last
    // worked, then the newest change) and claims its keys; a later row with a claimed key is dropped. A dropped row
    // never claims anything, so it cannot push out a third, different place.
    const rank = (a, b) => (Number(isSecure(b.url)) - Number(isSecure(a.url))) || ((b.opened || 0) - (a.opened || 0)) || (b.changed - a.changed) || a.id.localeCompare(b.id);
    const claimed = new Set();
    for (const p of live(out).sort(rank)) {
      const keys = [p.wsid && 'w:' + p.wsid, 'u:' + p.url].filter(Boolean);
      if (keys.some(k => claimed.has(k))) { p.dupe = true; continue; }
      keys.forEach(k => claimed.add(k));
    }
    const result = out.filter(p => !p.dupe);
    let count = 0;
    return result.sort((a, b) => b.changed - a.changed).filter(p => p.removed || ++count <= MAX)
      .sort((a, b) => (Number(!!a.removed) - Number(!!b.removed)) || (a.removed ? a.id.localeCompare(b.id) : a.name.localeCompare(b.name)));
  }

  // Add a place the person typed: { ok, list, place } or { ok: false, why }.
  function add(list, input, now, rand) {
    const a = address(input && input.url);
    if (!a.ok) return a;
    const cur = tidy(list, now);
    const same = live(cur).find(p => p.url === a.url);
    if (same) return {ok: false, why: 'This place is already saved as "' + same.name + '".', place: same};
    if (live(cur).length >= MAX) return {ok: false, why: 'You can keep up to ' + MAX + ' places. Remove one first.'};
    const place = check({id: newId(rand), url: a.url, kind: input.kind, name: input.name, changed: now});
    return {ok: true, list: tidy(cur.concat(place), now), place};
  }
  function change(list, id, fields, now) {
    return tidy(tidy(list, now).map(p => (p.id === id && !p.removed ? Object.assign({}, p, fields, {changed: now}) : p)), now);
  }
  const rename = (list, id, name, now) => change(list, id, {name: cleanName(name)}, now);
  const remove = (list, id, now) => tidy(tidy(list, now).map(p => (p.id === id ? {id: p.id, url: p.url, changed: now, removed: now} : p)), now);
  // Undo of a remove: the place comes back as a new change.
  const restore = (list, place, now) => tidy(tidy(list, now).filter(p => p.id !== place.id).concat(Object.assign({}, place, {changed: now, removed: 0})), now);

  // What this page says about itself (its own workspace id, name, colour, icon) updates the saved row of this address
  // or of this workspace: this is the only way a place's name and colour change apart from the person renaming it.
  function describe(list, url, self, now) {
    const a = address(url);
    if (!a.ok || !self) return tidy(list, now);
    const wsid = typeof self.wsid === 'string' && WSID.test(self.wsid) ? self.wsid : null;
    return tidy(tidy(list, now).map(p => {
      if (p.removed || (p.url !== a.url && !(wsid && p.wsid === wsid))) return p;
      const q = Object.assign({}, p, {opened: now, visited: true, changed: now});
      if (wsid) q.wsid = wsid;
      if (p.url !== a.url && (isSecure(a.url) || !isSecure(p.url))) q.url = a.url;  // the address that last worked
      const name = cleanName(self.name);
      if (name) q.name = name;
      if (COLORS.includes(self.color)) q.color = self.color;
      if (typeof self.icon === 'string' && ICON.test(self.icon)) q.icon = self.icon; else delete q.icon;
      return q;
    }), now);
  }

  // ---- the list inside a link (the part after #, which never reaches a server)
  const b64 = s => (typeof btoa === 'function' ? btoa(unescape(encodeURIComponent(s))) : Buffer.from(s, 'utf8').toString('base64')).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  const unb64 = s => { const t = s.replace(/-/g, '+').replace(/_/g, '/'); return typeof atob === 'function' ? decodeURIComponent(escape(atob(t))) : Buffer.from(t, 'base64').toString('utf8'); };

  // The places to pass on: kept, not local, plus removed marks so a removal reaches the other dashboards.
  function pack(list, now) {
    const out = tidy(list, now).filter(p => !isLocal(p.url)).map(p => (p.removed
      ? {id: p.id, url: p.url, changed: p.changed, removed: p.removed}
      : {id: p.id, url: p.url, kind: p.kind, name: p.name, color: p.color, icon: p.icon, wsid: p.wsid, changed: p.changed}));
    // It must fit a link the other side reads (LINK_MAX): removed marks go first, then the places changed longest ago.
    out.sort((a, b) => (Number(!!a.removed) - Number(!!b.removed)) || (b.changed - a.changed));
    let text = out.length ? b64(JSON.stringify(out)) : '';
    while (text.length > LINK_MAX && out.length) { out.pop(); text = out.length ? b64(JSON.stringify(out)) : ''; }
    return text;
  }
  // Read a list from a link: checked places only, never more than 50, nothing local. [] when it does not fit.
  function unpack(text, now) {
    if (typeof text !== 'string' || !text || text.length > LINK_MAX || !/^[A-Za-z0-9_-]+$/.test(text)) return [];
    let data;
    try { data = JSON.parse(unb64(text)); } catch (_) { return []; }
    if (!Array.isArray(data)) return [];
    // A time from the future would let a crafted entry win every later change: no time after now (plus 5 minutes of clock skew).
    const cap = v => (v ? Math.min(v, now + SKEW) : v);
    return data.slice(0, MAX * 2).map(check).filter(p => p && !isLocal(p.url) && (!p.removed || now - p.removed <= KEEP_REMOVED))
      .map(p => Object.assign(p, {changed: cap(p.changed)}, p.removed ? {removed: cap(p.removed)} : {}));
  }
  // Split what arrived: removed marks newer than our copy apply at once (removing works everywhere); updates of a place
  // we keep may change its name and colour but never its address; anything new waits for the keep question.
  // A removal or a new name needs the place's own random id, which only travels in links this person's dashboards made.
  function arrive(list, incoming, now) {
    const cur = tidy(list, now), byId = new Map(cur.map(p => [p.id, p]));
    const fresh = [];
    let next = cur;
    for (const p of incoming) {
      const old = byId.get(p.id);
      if (!old) {
        const known = q => q.id === p.id || q.url === p.url || (p.wsid && q.wsid === p.wsid);
        if (!p.removed && !live(cur).some(known) && !fresh.some(known)) fresh.push(p);
        continue;
      }
      if (p.changed <= old.changed) continue;
      if (p.removed) next = next.map(q => (q.id === p.id ? {id: q.id, url: q.url, changed: p.changed, removed: p.removed} : q));
      else if (!old.removed && p.url === old.url) next = next.map(q => (q.id === p.id ? Object.assign({}, q, {name: p.name, color: p.color, icon: p.icon, changed: p.changed}) : q));
    }
    return {list: tidy(next, now), fresh: fresh.slice(0, MAX)};
  }
  // Keep places from a link: never more than 50 in all, so a kept place never pushes out one already saved.
  // Returns the list; places beyond the limit are left out (count them with live()).
  function keep(list, places, now) {
    const cur = tidy(list, now), room = Math.max(0, MAX - live(cur).length);
    return tidy(cur.concat(places.slice(0, room).map(p => Object.assign({}, p, {changed: Math.max(p.changed, now)}))), now);
  }

  // Take the list out of the address bar (#…&places=… or #places=…) so it does not stay in history or copied links.
  // Returns { hash, packed }: the hash without it and the packed list ('' when none).
  function takeFromHash(hash) {
    const h = String(hash || '');
    const re = /([#&?])places=([^&]*)/g;
    let packed = '', found = false;
    const rest = h.replace(re, (all, lead, value) => {
      found = true;
      if (!packed && /^[A-Za-z0-9_-]+$/.test(value)) packed = value;
      return lead === '#' ? '#' : lead === '?' ? '?' : '';
    });
    if (!found) return {hash: h, packed: ''};
    const clean = rest.replace(/^#&/, '#').replace(/\?&/, '?').replace(/[?&]+$/, '');
    return {hash: clean === '#' ? '' : clean, packed};
  }
  // The address to open a place with: a dashboard place gets the kept list after #; relay and publish never do.
  // An http address that is not local never gets it either: anyone on that network could change the page and read it.
  function openUrl(place, list, now) {
    if (place.kind !== 'workspace' || !isSecure(place.url)) return place.url;
    const packed = pack(list, now);
    return packed ? place.url + '/#home&places=' + packed : place.url;
  }
  // Share my places: '' from an http address that is not local (the page there could be changed to read the list).
  const shareUrl = (here, list, now) => {
    if (!isSecure(here)) return '';
    const packed = pack(list, now);
    return packed ? here.replace(/\/+$/, '') + '/#home&places=' + packed : '';
  };

  // ---- one list from three sources (ORCH-4249)
  // The same address in one form for joining: scheme, host (lower case) and port, no path or trailing slash; every
  // loopback name (127.x, localhost, [::1]) is one host. null when it is not a web address.
  function norm(raw) {
    const a = address(raw);
    if (!a.ok) return null;
    const u = new URL(a.url);
    return u.protocol + '//' + (isLocal(a.url) ? 'localhost' : u.hostname) + (u.port ? ':' + u.port : '');
  }
  const SHORT = s => (typeof s === 'string' ? s : '');
  // Merge the relay's workspaces (`relay`: rows of /api/places or null), the workspaces of this computer (`local`:
  // state.look.workspaces) and the Saved places (`saved`: live places) into ONE list, each workspace once. Rows join on
  // the relay's workspace id, a saved place's workspace id, or the normalised address; the current workspace is the
  // relay's `current`, this computer's `here` and the saved row of `hereUrl`/`hereWsid`. Two rows that share nothing
  // both stay. opts: {computer, pageLocal (this page is open at 127.0.0.1/localhost), hereUrl, hereWsid, hereNeeds}.
  // Each row: {name, icon, color, here, needs, sources: {relay, computer, saved}, webUrl (https), localUrl, plainUrl
  // (http, not local), saved (the saved place), href (where a click goes, or null), reason (why not), line,
  // hidden (ORCH-4525: under "Hidden (N)"; never the current one), hide (what a Hide or Show changes: {relay: id} on
  // the relay, {local: key} in this browser for a workspace only this computer knows, or null: an older relay, or
  // only a saved place), shownAgain (the current one is hidden everywhere else: it offers Show)}.
  // opts.hiddenHere: the keys hidden in this browser. Once the relay lists a workspace, the relay decides.
  function merge(relay, local, saved, opts) {
    const o = opts || {}, computer = SHORT(o.computer) || 'this computer';
    const rows = [];
    // A loopback address means this computer for its own list but the browser's computer for a saved place: they
    // are the same machine only when this page is open at 127.0.0.1 too, so only then do they join on it.
    const urlKey = u => { const k = u && norm(u); return k && (o.pageLocal || !isLocal(u)) ? 'u:' + k : null; };
    const keysOf = {
      relay: r => [r.id && 'r:' + r.id, urlKey(r.dashboard_url), r.current && 'here'],
      computer: w => [w.here && 'here', urlKey(w.url)],
      saved: p => [p.wsid && 'w:' + p.wsid, urlKey(p.url), ((o.hereWsid && p.wsid === o.hereWsid) || (o.hereUrl && norm(p.url) === norm(o.hereUrl))) && 'here'],
    };
    function add(kind, item) {
      const keys = keysOf[kind](item).filter(Boolean);
      // never two items of one source in one row (two relay workspaces behind one address stay two rows)
      const hits = rows.filter(r => !r.parts[kind] && keys.some(k => r.keys.has(k)));
      let row = hits[0];
      if (!row) { row = {keys: new Set(), parts: {}, sources: {relay: false, computer: false, saved: false}}; rows.push(row); }
      for (const extra of hits.slice(1).filter(x => !Object.keys(x.parts).some(k => row.parts[k]))) {  // one item that ties two rows together: they were one workspace
        extra.keys.forEach(k => row.keys.add(k));
        Object.assign(row.parts, extra.parts);
        for (const k of Object.keys(row.sources)) row.sources[k] = row.sources[k] || extra.sources[k];
        rows.splice(rows.indexOf(extra), 1);
      }
      keys.forEach(k => row.keys.add(k));
      row.parts[kind] = item;
      row.sources[kind] = true;
    }
    (Array.isArray(relay) ? relay : []).forEach(r => add('relay', r));
    (Array.isArray(local) ? local : []).forEach(w => add('computer', w));
    (Array.isArray(saved) ? saved : []).forEach(p => add('saved', p));
    // The relay does not know this computer's local address and this computer does not know the relay's id, so a
    // workspace of this computer that the relay lists too would show twice. Last resort, only when it is certain
    // enough: a relay-only row and a computer-only row with the same name, that name once on each side.
    const nameOf = r => cleanName((r.parts.relay || r.parts.computer || {}).name).toLowerCase();
    const relayOnly = rows.filter(r => r.parts.relay && !r.parts.computer), computerOnly = rows.filter(r => r.parts.computer && !r.parts.relay);
    const once = (list, name) => list.filter(r => nameOf(r) === name).length === 1;
    for (const a of relayOnly) {
      const name = nameOf(a), b = name && once(relayOnly, name) && computerOnly.find(r => nameOf(r) === name);
      if (!b || !once(computerOnly, name) || a.keys.has('here') !== b.keys.has('here')) continue;  // never makes a row current by name
      b.keys.forEach(k => a.keys.add(k));
      Object.assign(a.parts, b.parts);
      a.sources.computer = a.sources.computer || b.sources.computer;
      a.sources.saved = a.sources.saved || b.sources.saved;
      rows.splice(rows.indexOf(b), 1);
    }
    const hereNeeds = Number.isInteger(o.hereNeeds) ? o.hereNeeds : null;
    const out = rows.map(row => {
      const r = row.parts.relay, w = row.parts.computer, p = row.parts.saved;
      const here = !!((r && r.current) || (w && w.here) || row.keys.has('here'));
      const name = cleanName((r && r.name) || (w && w.name) || (p && p.name)) || 'Workspace';
      const urls = [r && r.dashboard_url, p && p.url].filter(Boolean).filter(u => !isLocal(u));
      const webUrl = urls.find(u => /^https:/i.test(u)) || null, plainUrl = urls.find(u => /^http:/i.test(u)) || null;
      const onComputer = (w && w.url) || null, inBrowser = p && isLocal(p.url) ? p.url : null;  // this computer's, or this browser's own
      const localUrl = onComputer || inBrowser || null;
      const needs = here ? hereNeeds : (w && Number.isInteger(w.needs) ? w.needs : null);
      const offline = !!(r && r.online === false);
      let href = null, reason = null;
      if (!here) {
        if (webUrl && !offline) href = webUrl;
        else if (onComputer && o.pageLocal) href = onComputer;
        else if (inBrowser && !(onComputer && !o.pageLocal)) href = inBrowser;  // a saved 127.0.0.1 place means this browser's own computer
        else if (plainUrl && !offline) href = plainUrl;
        else if (offline) reason = 'Offline';
        else if (onComputer) reason = 'On ' + computer;
        else if (w && !w.url) reason = 'Not running';
        else if (r) reason = 'Address not set';
      }
      const localKey = !r && w ? 'l:' + (SHORT(w.folder) || SHORT(w.name)).toLowerCase() : null;
      const hide = r ? (typeof r.hidden === 'boolean' && r.id ? {relay: r.id} : null) : localKey ? {local: localKey} : null;
      const marked = r ? r.hidden === true : !!(localKey && Array.isArray(o.hiddenHere) && o.hiddenHere.includes(localKey));
      const lineParts = [];
      if (here) lineParts.push('Current');
      else if (reason) lineParts.push(reason);
      else if (!r && !w && p) lineParts.push(isLocal(p.url) ? 'Only in this browser' : p.opened ? {ago: p.opened} : 'Sign in once');
      return {
        key: row.keys.has('here') ? 'here' : [...row.keys][0] || name,
        name, icon: (r && r.icon) || (w && w.icon) || (p && p.icon) || null, color: (r && r.color) || (w && w.color) || (p && p.color) || null,
        here, needs, offline, hide, hidden: marked && !here, shownAgain: marked && here, webUrl, localUrl, plainUrl, href, reason, lineParts, sources: row.sources,
        insecure: !!(!webUrl && plainUrl && !isLocal(plainUrl)),
        saved: p || null, relayRow: r || null, local: w || null, folder: w && typeof w.folder === 'string' ? w.folder : null,
      };
    });
    return out.sort((a, b) => (Number(b.here) - Number(a.here)) || a.name.localeCompare(b.name) || String(a.key).localeCompare(String(b.key)));
  }

  // ---- this browser's storage (it can be missing or refuse: then the list is just empty)
  function load(store, now) {
    try { return tidy(JSON.parse((store || localStorage).getItem(KEY) || '[]'), now); } catch (_) { return []; }
  }
  function save(store, list, now) {
    try { (store || localStorage).setItem(KEY, JSON.stringify(tidy(list, now))); return true; } catch (_) { return false; }
  }

  // The workspaces only this computer knows that the person hid (ORCH-4525): kept in this browser, the relay has no
  // entry for them.
  const HIDDEN_KEY = 'orch.places.hidden';
  function hiddenHere(store) {
    try {
      const v = JSON.parse((store || localStorage).getItem(HIDDEN_KEY) || '[]');
      return Array.isArray(v) ? v.filter(k => typeof k === 'string' && k.length <= 300).slice(0, 200) : [];
    } catch (_) { return []; }
  }
  function hideHere(store, key, hidden) {
    const list = hiddenHere(store).filter(k => k !== key);
    try { (store || localStorage).setItem(HIDDEN_KEY, JSON.stringify((hidden ? [key] : []).concat(list).slice(0, 200))); return true; } catch (_) { return false; }
  }

  // ---- arrival: the list is taken out of the address bar at once (before the router reads it) and kept for this
  // tab (sessionStorage), so it survives the sign-in step; the keep question reads it after sign-in.
  const INCOMING = 'orch.places.incoming';
  function stash(win, now) {
    const loc = win.location, got = takeFromHash(loc.hash);
    if (got.hash === String(loc.hash || '')) return false;
    try { win.history.replaceState(null, '', loc.pathname + loc.search + got.hash); } catch (_) { /* the list just stays */ }
    try {
      const store = win.sessionStorage, before = unpack(store.getItem(INCOMING) || '', now);
      const byId = new Map();
      for (const p of before.concat(unpack(got.packed, now))) byId.set(p.id, p);  // the same link twice is one list
      const all = [...byId.values()];
      if (!got.packed) return false;
      store.setItem(INCOMING, all.length ? b64(JSON.stringify(all.slice(-MAX))) : '');
    } catch (_) { return false; }
    return true;
  }
  // What arrived in this tab and is not handled yet ([] when nothing); clear() after the keep question.
  const incoming = (store, now) => { try { return unpack((store || sessionStorage).getItem(INCOMING) || '', now); } catch (_) { return []; } };
  const clearIncoming = store => { try { (store || sessionStorage).removeItem(INCOMING); } catch (_) { /* nothing kept */ } };

  const api = {hiddenHere, hideHere, KEY, INCOMING, MAX, NAME_MAX, KINDS, COLORS, address, isLocal, isSecure, check, tidy, live, add, rename, remove,
    restore, describe, norm, merge, pack, unpack, arrive, keep, takeFromHash, openUrl, shareUrl, load, save, newId, stash, incoming, clearIncoming};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (typeof window !== 'undefined' && window.location) {
    window.OrchPlaces = api;
    // This listener is added before the app's (places.js loads before app.js): a pasted share link in an open tab is
    // cleaned before the router sees it.
    const take = () => { if (stash(window, Date.now())) window.dispatchEvent(new Event('orch:places-arrived')); };
    take();
    window.addEventListener('hashchange', take);
  }
})();
