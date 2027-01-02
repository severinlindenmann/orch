  // ---- the one feed (message-standard.md §12, ORCH-2832) ----
  // /v1/feed, then the live stream /v1/feed/live (resumed with Last-Event-ID). Request and command cards, every
  // state of them as the relay keeps it, read marks. Nothing lives only in this tab: a card's label comes from the
  // state items in the feed. It runs next to the old /v1/phone/* view until the cut-over (ORCH-2836).
  const F = { epoch: 0, rows: [], ids: new Set(), cursor: null, states: new Map(), marks: new Map(), tview: new Map(), words: new Map(), wordsT: new Map(), acted: new Set(), conn: 'off', retryAt: 0, tries: 0, ctl: null, timer: null, dog: null, gen: 0, busy: {}, pend: {}, sentMark: {}, marking: {}, moreOpen: null, reach: null, widening: false, readAll: { marks: {}, news: {} } };
  const RANK = { open: 0, read: 1, answered: 2, allowed: 2, refused: 2, expired: 2, taken_back: 2, started: 3, finished: 4, failed: 4 };
  const SETTLED = new Set(['answered', 'allowed', 'refused', 'expired', 'taken_back']);
  const isWs = (a) => /^ws_/.test(a || ''), isDev = (a) => /^ph_/.test(a || '');
  // The workspace an item belongs to: the other side of a device write, a command's target, else its sender.
  const wsOfItem = (m) => (isDev(m.from) || m.kind === 'command' ? m.to : m.from);
  // a ticket another workspace owns (a command's sender's own ticket) never shows under this item's workspace
  const tidOf = (m) => (m.ticket && m.ticket.id && (!m.ticket.owner || m.ticket.owner === wsOfItem(m)) ? m.ticket.id : null);

  // `again`: an item of a second read from the start (feedWiden), which does not move the kept place back
  function feedTake(it, again) {
    const m = it && it.message;
    if (!m || typeof m !== 'object' || m.schema !== 'orch.msg/2' || typeof m.id !== 'string') return;
    if (it.cursor && !again) F.cursor = it.cursor;
    if (F.ids.has(m.id)) return;
    F.ids.add(m.id);
    m.workspace_name = it.workspace_name;
    if (typeof it.from_name === 'string' && it.from_name) m.from_name = it.from_name; // who sent it (ORCH-2854)
    const s = m.state || {};
    if (m.kind === 'state' && m.subtype === 'item' && s.of) {
      if (!F.states.has(s.of)) F.states.set(s.of, []);
      F.states.get(s.of).push(m);
      // The workspace did not take what was just pressed here: the card comes back as a new one, so the reason is said (ORCH-6617)
      if (!m.relay && F.acted.delete(s.of) && s.reason && (s.value === 'expired' || s.value === 'refused')) toast(s.reason, true);
      return;
    }
    if (m.kind === 'state' && m.subtype === 'read' && m.chat && Number.isInteger(s.read_up_to)) {
      // one mark per reader (§12.6): a workspace's dashboard, or a device's person; the highest wins
      const who = isWs(m.from) ? m.from + '/' + s.reader : String(s.reader || '');
      const where = isWs(m.from) ? 'workspace' : (m.via && m.via.by) || 'phone';
      if (!F.marks.has(m.chat)) F.marks.set(m.chat, new Map());
      const per = F.marks.get(m.chat), old = per.get(who);
      if (!old || s.read_up_to > old.upto) per.set(who, { upto: s.read_up_to, where, mine: s.reader === 'human:' + (DEV && DEV.id), at: s.at });
      return;
    }
    if (m.kind === 'state' && m.subtype === 'ticket' && tidOf(m) && s.ticket_view) {
      // the newest full page and the newest light one, in any order of arrival (ORCH-5602)
      const k = wsOfItem(m) + '/' + tidOf(m), t = F.tview.get(k) || {}, slot = s.ticket_view.light === true ? 'light' : 'full', rev = s.rev || 0;
      if (t[slot] && rev < t[slot].rev) return;
      t[slot] = { rev, listAt: s.ticket_view.files_total !== undefined ? s.at || m.created_at : (t[slot] || {}).listAt, view: slot === 'full' && t.full ? R.keepFiles(t.full.view, s.ticket_view) : s.ticket_view };
      if (s.ticket_view.run && rev >= (t.ranRev || 0)) { t.ran = s.ticket_view.run.id; t.ranRev = rev; } // a Stop of an earlier run is over (ORCH-5928)
      t.view = t.full ? (t.light && t.light.rev > t.full.rev ? R.ticketView(t.full.view, t.light.view) : t.full.view) : t.light.view;
      const at = s.at || m.created_at;
      if (!(Date.parse(t.at) > Date.parse(at))) t.at = at; // when the workspace last said how the ticket stands
      F.tview.set(k, t);
      return;
    }
    if (m.kind === 'state') return; // grants are the workspace's; not shown here
    F.rows.push(m);
  }

  // §12.4: events in rev order, the owner's after the relay's at the same rev. The relay only moves a value forward
  // and never over a settled one; the owner moves forward, confirms or overrides a settled value, never back.
  // `ignored` = events that changed nothing; `gap` = a rev is missing (as on the phone: the owner's next state fills it).
  function itemState(id) {
    const evs = (F.states.get(id) || []).slice().sort((a, b) => (a.state.rev || 0) - (b.state.rev || 0) || (a.relay ? 0 : 1) - (b.relay ? 0 : 1));
    const revs = [...new Set(evs.map((m) => m.state.rev || 0))].filter((n) => n > 0);
    const gap = revs.length > 0 && revs[revs.length - 1] - revs[0] + 1 !== revs.length;
    let cur = { value: 'open', rev: 0, relay: false }, ignored = 0;
    for (const m of evs) {
      const s = m.state, v = s.value;
      if (!(v in RANK)) continue;
      if (m.relay) { if (RANK[cur.value] >= 2 || RANK[v] <= RANK[cur.value]) { ignored += 1; continue; } }
      else if (RANK[v] < RANK[cur.value] || (RANK[v] === RANK[cur.value] && !SETTLED.has(v) && v !== cur.value)) { ignored += 1; continue; }
      // orch confirms an answer as "orch": who gave it stays the person the relay named
      const by = s.by === 'orch' && cur.by && v === cur.value && s.where === cur.where ? cur.by : s.by;
      cur = { value: v, rev: s.rev || cur.rev, where: s.where, by, at: s.at, reason: s.reason, relay: !!m.relay };
    }
    return { ...cur, ignored, gap };
  }
  const PLACE = { workspace: 'in the workspace', phone: 'on the phone', browser: 'in the browser', other_workspace: 'in another workspace', orch: 'by orch' };
  function stateLabel(st) {
    const place = st.by && DEV && st.by === 'human:' + DEV.id ? 'from this browser' : PLACE[st.where] || '';
    const w = { answered: 'Answered ' + place, allowed: 'Allowed ' + place, refused: 'Not allowed ' + place, expired: 'No longer needed', taken_back: 'No longer needed', started: 'Started', finished: 'Finished', failed: 'Failed' }[st.value] || '';
    return w.trim() + (st.relay ? ' · sent' : ''); // "sent" until the owner confirms (§12.4)
  }
  const isStop = (m) => m.kind === 'command' && m.subtype === 'stop_ticket';
  const isCard = (m) => m.kind === 'request' || m.kind === 'command';
  function mayAct(m) {
    if (isStop(m)) return false; // a Stop shows on the ticket's own row, never as a card (ORCH-5928)
    if (m.kind === 'command') return true; // a command to a workspace on this browser's list: its person decides (D4)
    const who = (m.request && m.request.respondents) || [];
    return who.includes('human:owner') || who.includes('human:' + DEV.id);
  }
  const cardOpen = (m) => RANK[itemState(m.id).value] < 2 && mayAct(m) && !(m[m.kind] && m[m.kind].expires_at && Date.parse(m[m.kind].expires_at) <= relayNow());
  // The items of one conversation: a ticket of a workspace, or the workspace's own chat (no ticket).
  const v2Of = (ws, tid) => F.rows.filter((m) => wsOfItem(m) === ws && tidOf(m) === (tid || null) && !isStop(m));
  // The newest Stop on a ticket, from any device of the person, with how it went.
  function lastStop(ws, tid) {
    const m = F.rows.filter((x) => isStop(x) && wsOfItem(x) === ws && tidOf(x) === tid).sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at)).pop();
    if (!m) return null;
    const st = itemState(m.id);
    return { run: m.command.run, ran: (F.tview.get(ws + '/' + tid) || {}).ran, state: st.value, at: st.at, reason: st.reason, sent: m.created_at, age: (Date.now() - Date.parse(m.created_at)) / 1000 };
  }
  const v2Open = (ws, tid) => v2Of(ws, tid).filter((m) => isCard(m) && cardOpen(m));
  // §12.6 view rule: "read" for the person = the highest mark of any of the person's devices and dashboard.
  function personMark(chat) { let n = 0; for (const x of (F.marks.get(chat) || new Map()).values()) n = Math.max(n, x.upto); return n; }
  // While the feed is still read from the start the read marks are not all in yet: no count until they are.
  // The same for a workspace that came later, until its items are read (feedWiden).
  // Read all (more.js) counts here at once; the person's other devices hear of it when its Undo is over.
  const readUpTo = (chat) => Math.max(personMark(chat), (F.readAll.marks[chat] || {}).upto || 0);
  const newsLeft = (ws, tid) => { const n = (newsOf(ws, tid) || {}).unseen || 0; return n > ((F.readAll.news[ws + '/' + tid] || {}).unseen || 0) ? n : 0; };
  const unreadOf = (ws, tid) => (F.filling && !F.kept) || (F.reach && !F.reach.has(ws)) ? 0 : Math.max(newsLeft(ws, tid), v2Of(ws, tid).filter((m) => !isDev(m.from) && Number.isInteger(m.seq) && m.chat && m.seq > readUpTo(m.chat)).length);
  // Tickets that so far reach this browser only as orch.msg/2 items join the list next to the old ones.
  function mergeV2Tickets() {
    for (const m of F.rows) {
      const tid = tidOf(m), ws = wsOfItem(m);
      if (!tid || !wsById(ws)) continue;
      const id = ws + '/' + tid, tv = F.tview.get(id), view = tv ? tv.view : null;
      let t = tById(id);
      if (!t) { t = { id, ws, ticket: tid, key: m.ticket.key || '', title: (view && view.title) || m.ticket.key || 'Ticket', view, at: m.created_at, last: m.summary || '', v2: true }; D.tickets.push(t); }
      else if (t.v2) { if (view) { t.view = view; t.title = view.title || t.title; } if (!isDev(m.from) && m.summary && Date.parse(m.created_at) >= Date.parse(t.at || 0)) { t.at = m.created_at; t.last = isCard(m) && RANK[itemState(m.id).value] >= 2 ? stateLabel(itemState(m.id)) : m.summary; } }
    }
    // a ticket the old list brought also takes a newer snapshot from the feed (ORCH-6737: a stopped helper)
    for (const t of D.tickets) {
      const tv = F.tview.get(t.id);
      if (!t.v2 && tv && Date.parse(tv.at) >= Date.parse(t.at || 0)) t.view = R.ticketView(t.view, tv.view);
    }
    D.tickets.sort((a, b) => Date.parse(b.at || 0) - Date.parse(a.at || 0));
  }

  // ---- the live connection (relay-api.md /v1/feed/live) ----
  // fetch, not EventSource: the device signs in with headers. One stream per tab; a dropped stream comes back with
  // Last-Event-ID after 1, 2, 4 … at most 30 s (60 s when the relay says too many streams); 70 s without a byte
  // (the relay pings every 25 s) counts as dropped. A 401 is the sign-out page, never a retry.
  const CONN = { live: 'Live', connecting: 'Connecting…', retry: 'Offline', busy: 'Open in too many tabs' };
  function connRender() {
    const el = $('#b-conn'); if (!el) return;
    const c = F.conn === 'off' ? 'connecting' : F.conn, secs = Math.max(0, Math.ceil((F.retryAt - Date.now()) / 1000));
    const tip = c === 'live' ? 'New items show here at once.' : c === 'connecting' ? 'Connecting to the relay.' : c === 'busy' ? 'Close this page in another tab; trying again in ' + secs + ' s.' : 'No connection to the relay; trying again in ' + secs + ' s.';
    el.dataset.conn = c;
    el.innerHTML = `<span class="dot ${c === 'live' ? 'ok' : c === 'connecting' ? 'working' : 'bad'}" aria-hidden="true"></span><span class="x-conn-word">${esc(CONN[c])}</span>${c === 'retry' || c === 'busy' ? '<button type="button" class="btn ghost xs" data-conn-retry>Try now</button>' : ''}`;
    el.title = tip; el.setAttribute('aria-label', CONN[c] + '. ' + tip);
  }
  function setConn(c, wait) { F.conn = c; F.retryAt = wait ? Date.now() + wait : 0; connRender(); }
  let drawSoon = null;
  // A press (mouse button or finger down) is a click only when it ends on the element it began on: a new item that drew
  // the page in between swallowed it (issue 5907). The drawing waits for the end of the press, at most PRESS_MOST; the
  // click of a finger comes a moment after its pointerup. main.js listens.
  const PRESS_MOST = 2000;
  let press = 0;
  const pressStart = () => { press = Date.now(); };
  const pressEnd = () => { const p = press; setTimeout(() => { if (press === p) press = 0; }, 50); };
  const redraw = () => { if (!drawSoon) drawSoon = setTimeout(() => { drawSoon = null; if (press && Date.now() - press < PRESS_MOST) return redraw(); if (DEV && D.loaded && document.body.dataset.state === 'app') { mergeV2Tickets(); render(); } }, 60); };
  // One catch-up at a time: a second caller waits for the one already running. Each page is drawn as it comes
  // (ORCH-3341: a feed of 11 585 items took 40 s to read, and the list stayed empty that long).
  function feedCatchUp() {
    if (F.catching) return F.catching;
    const epoch = F.epoch;
    const p = (F.catching = (async () => {
      for (let i = 0; i < 500; i++) { // read behind the list, so no small cap; the live stream sends whatever is left
        const r = await api('GET', '/v1/feed?limit=200' + (F.cursor ? '&after=' + encodeURIComponent(F.cursor) : ''));
        if (epoch !== F.epoch) return; // signed out or started again meanwhile
        for (const it of r.items || []) feedTake(it);
        if (r.next) F.cursor = r.next;
        feedSaveSoon(); redraw();
        if (!r.more) break;
      }
    })().finally(() => { if (F.catching === p) F.catching = null; }));
    return p;
  }
  // F.reach = the workspaces whose items this browser has read from the start (ORCH-5602). One that came later (a new
  // right, or its web app was switched on) has items older than the kept place: the feed is read once more from the
  // start, items already here are skipped. Called after each load of the list; a read that failed runs again then.
  async function feedWiden() {
    const now = D.ws.map((w) => w.id);
    if (!F.reach || now.every((id) => F.reach.has(id))) {
      if (!F.reach || F.reach.size !== now.length) { F.reach = new Set(now); feedSaveSoon(); }
      return;
    }
    if (F.widening) return;
    const epoch = F.epoch;
    F.widening = true;
    try {
      for (let after = ''; ;) {
        const r = await api('GET', '/v1/feed?limit=200' + (after ? '&after=' + encodeURIComponent(after) : ''));
        if (epoch !== F.epoch) return; // signed out or started again meanwhile
        for (const it of r.items || []) feedTake(it, true);
        redraw();
        if (!r.more || !r.next || r.next === after) break;
        after = r.next;
      }
      F.reach = new Set(now); feedSaveSoon(); redraw();
    } catch (e) { if (e instanceof Cut && epoch === F.epoch) cut(); } finally { if (epoch === F.epoch) F.widening = false; }
  }
  // ---- the feed kept in this browser (ORCH-3341) ----
  // What this browser read of its feed, and where it stopped, waits in IndexedDB under the device id: the next open
  // draws it at once and asks the relay only for what came after. Signing out (or a cut) deletes it.
  const FEEDDB = 'orch.relay.feed', FEED_V = 2; // 2 (ORCH-5602): with `reach`; an older copy is read again once
  const feedDb = (mode, fn) => dbStore(FEEDDB, mode, fn);
  async function feedLoad(id) {
    try {
      const s = await feedDb('readonly', (st) => st.get(id));
      return s && s.v === FEED_V && typeof s.cursor === 'string' && Array.isArray(s.rows) && s.ids instanceof Set ? s : null;
    } catch (_) { return null; }
  }
  // kept = the whole feed was read once; a place saved halfway through still shows the loading state
  function feedRestore(s) { Object.assign(F, { rows: s.rows, ids: s.ids, cursor: s.cursor, states: s.states, marks: s.marks, tview: s.tview, kept: s.done === true, reach: s.reach || new Set() }); }
  function feedSave() {
    clearTimeout(F.saveT); F.saveT = null;
    if (!DEV || !F.cursor) return;
    if (DEV.web) { if (SHARED) return; } else { const kept = loadDev(); if (!kept || kept.id !== DEV.id) return; } // signed out in another tab: write nothing back
    const id = DEV.id, snap = { v: FEED_V, done: !F.filling || F.kept, cursor: F.cursor, rows: F.rows, ids: F.ids, states: F.states, marks: F.marks, tview: F.tview, reach: F.reach };
    feedDb('readwrite', (st) => st.put(snap, id)).catch(() => { /* private window or full: read again next time */ });
  }
  function feedSaveSoon() { if (!F.saveT) F.saveT = setTimeout(feedSave, 3000); }
  const feedForget = () => feedDb('readwrite', (st) => { st.clear(); }).catch(() => {});
  function feedStop() { F.gen += 1; if (F.ctl) F.ctl.abort(); F.ctl = null; clearTimeout(F.timer); clearTimeout(F.dog); F.conn = 'off'; }
  function feedReset() { feedStop(); clearTimeout(F.saveT); Object.assign(F, { rows: [], ids: new Set(), cursor: null, states: new Map(), marks: new Map(), tview: new Map(), words: new Map(), tries: 0, busy: {}, pend: {}, sentMark: {}, marking: {}, filling: false, kept: false, reach: null, widening: false, catching: null, saveT: null, epoch: F.epoch + 1 }); }
  // Read the rest of the feed behind the drawn list, then go live. A kept place the relay no longer knows starts
  // over from the beginning.
  async function feedFill(dev) {
    F.filling = true; redraw();
    let epoch = F.epoch;
    try {
      try { await feedCatchUp(); }
      catch (e) {
        if (!(e instanceof Cut) && e.status === 422 && F.cursor && epoch === F.epoch) { feedReset(); F.filling = true; epoch = F.epoch; feedForget(); await feedCatchUp(); }
        else throw e;
      }
    } catch (e) { if (e instanceof Cut) { if (epoch === F.epoch) cut(); return; } /* the live stream sends what is left */ }
    if (DEV !== dev || epoch !== F.epoch) return; // signed out or started again meanwhile: that run goes on
    F.filling = false; feedSave(); redraw();
    feedLive();
  }
  function feedAgain(gen, busy) {
    if (gen !== F.gen || !DEV) return;
    F.tries += 1;
    const wait = busy ? 60000 : Math.min(30000, 1000 * 2 ** Math.min(F.tries - 1, 5)) + Math.floor(Math.random() * 500);
    setConn(busy ? 'busy' : 'retry', wait);
    clearTimeout(F.timer); F.timer = setTimeout(() => feedLive(), wait);
    clearInterval(feedAgain.tick); feedAgain.tick = setInterval(() => { if (F.conn === 'retry' || F.conn === 'busy') connRender(); else clearInterval(feedAgain.tick); }, 1000);
  }
  async function feedLive() {
    if (!DEV) return;
    feedStop();
    const gen = F.gen, ctl = (F.ctl = new AbortController());
    setConn('connecting');
    let r;
    try {
      const h = DEV.web ? webHeaders({ Accept: 'text/event-stream' }) : { 'X-Orch-Phone': DEV.id, Authorization: 'Bearer ' + DEV.token, Accept: 'text/event-stream' };
      if (F.cursor) h['Last-Event-ID'] = F.cursor;
      r = await fetch('/v1/feed/live', { headers: h, signal: ctl.signal, credentials: DEV.web ? 'same-origin' : 'omit', cache: 'no-store', referrerPolicy: 'no-referrer' });
    } catch (_) { return feedAgain(gen, false); }
    if (gen !== F.gen) return;
    if (r.status === 401) return cut();
    if (!r.ok || !r.body) return feedAgain(gen, r.status === 429);
    setConn('live'); F.tries = 0;
    refreshSoon(); // what came in the old format before the stream was open
    const pet = () => { clearTimeout(F.dog); F.dog = setTimeout(() => ctl.abort(), 70000); };
    pet();
    const rd = r.body.pipeThrough(new TextDecoderStream()).getReader();
    let buf = '', ev = {};
    try {
      for (;;) {
        const { value, done } = await rd.read();
        if (done || gen !== F.gen) break; // stopped here meanwhile: nothing more goes into the feed
        pet();
        buf += value;
        let i;
        while ((i = buf.indexOf('\n')) >= 0) {
          let line = buf.slice(0, i); buf = buf.slice(i + 1);
          if (line.endsWith('\r')) line = line.slice(0, -1);
          if (line === '') {
            if (ev.event === 'words') { try { wordsTake(JSON.parse(ev.data)); } catch (_) { /* not words: skipped */ } }
            else if (ev.event === 'changed') refreshSoon(); // something in the old format (ORCH-4939): read over /v1/phone/*
            else if (ev.data != null && (!ev.event || ev.event === 'msg')) { try { feedTake(JSON.parse(ev.data)); } catch (_) { /* not one item: skipped */ } redraw(); }
            if (ev.id) { F.cursor = ev.id; feedSaveSoon(); }
            ev = {}; continue;
          }
          if (line.startsWith(':')) continue; // the relay's ping
          const c = line.indexOf(':'), f = c < 0 ? line : line.slice(0, c);
          let v = c < 0 ? '' : line.slice(c + 1); if (v.startsWith(' ')) v = v.slice(1);
          if (f === 'data') ev.data = ev.data == null ? v : ev.data + '\n' + v; else if (f === 'id') ev.id = v; else if (f === 'event') ev.event = v;
        }
      }
    } catch (_) { /* dropped, or stopped here */ }
    clearTimeout(F.dog);
    if (gen === F.gen) feedAgain(gen, false);
  }

  // ---- what a helper writes right now as the answer to this device's text (ORCH-7021, relay-api.md "Live words"):
  // only here in memory, until the answer itself stands in the chat ----
  function wordsTake(d) {
    if (!d || typeof d.workspace !== 'string' || typeof d.text !== 'string') return; // the list of workspaces may still be on its way
    R.wordsPut(F.words, d, Date.now());
    clearTimeout(F.wordsT.get(d.workspace)); // one timer per workspace: the end of one never keeps another's on the page
    F.wordsT.set(d.workspace, setTimeout(redraw, (d.text ? R.WORDS_KEPT : R.WORDS_GAP) + 50));
    redraw();
  }

  // ---- writes of this browser on the new cards: signed, to the item's workspace ----
  const rid = (p, n) => p + Array.from(crypto.getRandomValues(new Uint8Array(n)), (b) => 'abcdefghijklmnopqrstuvwxyz0123456789'[b % 36]).join('');
  const nowZ = () => new Date(relayNow()).toISOString().replace(/\.\d+Z$/, 'Z');
  const v2msg = (to, chat, kind, subtype, extra) => ({ schema: 'orch.msg/2', id: rid('m_', 16), from: DEV.id, to, chat, created_at: nowZ(), kind, subtype, ...extra });
  const findRow = (id) => F.rows.find((m) => m.id === id);
  async function v2Settle(m, key, build) {
    if (F.busy[m.id]) return;
    if (!DKEY) return toast(NOKEY, true);
    // A retry of the same choice is the same message (id, client_id, words): the relay answers it with the first result.
    const pk = m.id + '|' + key, msg = (F.pend[pk] = F.pend[pk] || build());
    F.busy[m.id] = true; render();
    try {
      await api('POST', '/v1/feed/messages', await signedBody(msg));
      delete F.pend[pk];
      F.acted.add(m.id);
      walked(wsOfItem(m), tidOf(m));
    } catch (x) {
      if (x instanceof Cut) return cut();
      if (x.status === 409 && x.body && x.body.settled) { delete F.pend[pk]; const s = x.body.settled; toast((m.kind === 'command' ? 'Already decided: ' : 'Already answered: ') + stateLabel({ value: s.value, where: s.where }) + '.', true); }
      else if (x.status && x.status < 500 && x.status !== 429) { delete F.pend[pk]; toast(x.message, true); }
      else toast(x.status ? x.message : 'The relay could not be reached. Press again to retry.', true);
    } finally { delete F.busy[m.id]; }
    if (F.conn !== 'live' && !F.filling) { try { await feedCatchUp(); } catch (_) { /* the next refresh tries again */ } }
    redraw();
  }
  // Ask for changes on a review round: without the person's words the workspace has nothing to do (ORCH-5666), so they
  // go along in answer.text. Other words are another answer, the same words again are the same message.
  const asksWords = (m, o) => m.subtype === 'review' && o.label === 'changes';
  // The same card can show twice (the Needs you list beside its ticket): the words are read from the card that was pressed.
  const wordsBox = (id, el) => { const sel = `[data-comment="${CSS.escape(id)}"]`, card = el && el.closest('.qcard, [data-qcard]'); return (card && card.querySelector(sel)) || document.querySelector(sel); };
  function answer(m, optId, el) {
    const o = ((m.request && m.request.options) || []).find((x) => x.id === optId); if (!o) return;
    let words = '';
    if (asksWords(m, o)) {
      const box = wordsBox(m.id, el);
      words = box ? box.value.trim() : '';
      if (!words) { if (box) { box.focus(); box.setAttribute('aria-invalid', 'true'); } return toast('Write what should change, then press Ask for changes.', true); }
    }
    return v2Settle(m, words ? optId + ':' + words : optId, () => v2msg(wsOfItem(m), m.chat, 'message', 'answer', { reply_to: m.id, summary: o.label, answer: { option: o.id, label: o.label, ...(words ? { text: words } : {}), client_id: cid() } }));
  }
  function decide(m, choice, scope) {
    const c = m.command || {};
    return v2Settle(m, choice + ':' + (scope || ''), () => {
      const d = { choice, params_sha256: c.params_sha256, client_id: cid() };
      if (choice === 'always') {
        const sc = scope === 'ticket' ? { of: 'ticket', ticket: c.ticket.id } : scope === 'workspace' ? { of: 'workspace' } : { of: 'chat', chat: m.chat };
        d.grant = { id: rid('g_', 14), sender: m.from, receiver: c.target, action: m.subtype, scope: sc, created_at: nowZ(), created_by: 'human:' + DEV.id };
      }
      const words = { allow_once: 'Allowed once', always: 'Always allowed', no: 'Not allowed' }[choice];
      return v2msg(wsOfItem(m), m.chat, 'message', 'decision', { reply_to: m.id, summary: words, decision: d });
    });
  }
  // Stop the helper on this ticket (§5.7): names exactly the run the page shows.
  async function stopRun(t) {
    const run = t.view && t.view.run, k = 'stop|' + t.id;
    if (!run || F.busy[k]) return;
    if (!DKEY) return toast(NOKEY, true);
    F.busy[k] = true; render();
    try {
      const pk = k + '|' + run.id;
      let msg = F.pend[pk]; // a retry is the same message
      if (!msg) {
        const chat = 'c_' + (await sha256hex(enc(t.ws + '/' + t.ticket))).slice(0, 16);
        const c = { run: run.id, target: t.ws, task: '', ticket: { id: t.ticket, owner: t.ws }, title: 'Stop the helper' };
        // canonical JSON: every key in order
        const p = { chat, run: c.run, subtype: 'stop_ticket', target: c.target, task: c.task, ticket: c.ticket, title: c.title };
        c.params_sha256 = await sha256hex(enc(JSON.stringify(p)));
        msg = F.pend[pk] = v2msg(t.ws, chat, 'command', 'stop_ticket', { summary: c.title, ticket: { id: t.ticket, ...(t.key ? { key: t.key } : {}), owner: t.ws }, command: c });
      }
      await api('POST', '/v1/feed/messages', await signedBody(msg));
      delete F.pend[pk];
      feedTake({ message: { ...msg, via: { by: 'browser' } } });
    } catch (x) {
      if (x instanceof Cut) return cut();
      if (x.status && x.status < 500 && x.status !== 429) delete F.pend[k + '|' + run.id];
      toast(x.status ? x.message : 'The relay could not be reached. Press Stop again.', true);
    } finally { delete F.busy[k]; }
    redraw();
  }
  // ---- news of a ticket (ORCH-5921, relay-api.md What rings): a ticket the person wrote in or started rings until it
  // is done and seen, or 7 days after their last line. The relay keeps the list, this page shows and ends it. ----
  const newsOf = (ws, tid) => (tid && V.settings && Array.isArray(V.settings.ticket_news) ? V.settings.ticket_news.find((n) => n.workspace === ws && n.ticket === tid) : null) || null;
  // the row under the ticket's title: only while the news are on; after the tap it stays until the ticket is left
  function newsRow(t) {
    const on = !!newsOf(t.ws, t.ticket);
    if (!on && V.newsOff !== t.id) return '';
    return `<div class="x-team" data-news><span class="x-team-ic" aria-hidden="true">${ic('bell', 16)}</span><span class="grow meta" id="news-line">${on ? 'Until it is done and you have seen it, or 7 days after your last line.' : 'This ticket no longer rings. Questions and results to check still do.'}</span><button type="button" class="btn outline sm" data-news-set="${on ? 'off' : 'on'}" aria-describedby="news-line">${on ? 'News on' : 'News off'}</button></div>`;
  }
  async function newsPatch(t, body) {
    const r = await api('PATCH', '/v1/phone/tickets/' + encodeURIComponent(t.ws) + '/' + encodeURIComponent(t.ticket), body);
    if (V.settings) V.settings.ticket_news = r.ticket_news;
  }
  async function newsSet(on) {
    const t = tById(V.id); if (!t || V.newsBusy) return;
    V.newsBusy = true;
    try { await newsPatch(t, { news: on }); V.newsOff = on ? null : t.id; } catch (x) { if (x instanceof Cut) return cut(); toast('News of this ticket did not change. Try again.', true); } finally { V.newsBusy = false; }
    render();
  }
  // the open ticket is on screen: read here is read on every device of the person; without a connection the next draw tells it
  function newsSeen() {
    if (document.hidden || document.body.dataset.state !== 'app' || V.kind !== 'ticket' || V.newsBusy) return;
    if (matchMedia('(max-width:720px)').matches && document.body.dataset.pane !== 'thread') return;
    const t = tById(V.id), n = t && newsOf(t.ws, t.ticket); if (!n || !n.unseen) return;
    V.newsBusy = true;
    newsPatch(t, { seen: true }).then(() => { V.newsBusy = false; redraw(); }, (x) => { V.newsBusy = false; if (x instanceof Cut) cut(); });
  }
  // the list again with every read of the page: an own line turned a ticket on, or it got something new
  async function newsLoad() {
    if (!V.settings || !Array.isArray(V.settings.ticket_news) || V.newsBusy) return;
    let s; try { s = await api('GET', '/v1/phone/settings'); } catch (x) { if (x instanceof Cut) cut(); return; }
    if (V.newsBusy || !V.settings || !Array.isArray(s.ticket_news) || JSON.stringify(s.ticket_news) === JSON.stringify(V.settings.ticket_news)) return;
    V.settings.ticket_news = s.ticket_news; redraw();
  }

  // One signed read mark, and taken in here once the relay has it.
  async function sendMark(ws, chat, upto) {
    const msg = v2msg(ws, chat, 'state', 'read', { state: { reader: 'human:' + DEV.id, read_up_to: upto, at: nowZ() } });
    await api('POST', '/v1/feed/messages', await signedBody(msg));
    feedTake({ message: { ...msg, via: { by: 'browser' } } });
  }
  // This browser's own read mark (§12.6): sent when an open conversation shows a line no device of this person and
  // no dashboard has read yet. Once per chat and line; a refusal is not retried until a newer line comes, a send that
  // did not get through (no connection, the relay busy) goes out again with the next draw.
  function sendReadMarks() {
    if (F.filling || !DKEY || document.hidden || document.body.dataset.state !== 'app') return;
    if (matchMedia('(max-width:720px)').matches && document.body.dataset.pane !== 'thread') return;
    const t = tById(V.id), ws = t ? t.ws : wsById(V.id) ? V.id : null; if (!ws) return;
    const top = new Map();
    for (const m of v2Of(ws, t ? t.ticket : null)) if (m.chat && Number.isInteger(m.seq) && !isDev(m.from)) top.set(m.chat, Math.max(top.get(m.chat) || 0, m.seq));
    for (const [chat, upto] of top) {
      if (upto <= personMark(chat) || upto <= (F.sentMark[chat] || 0) || F.marking[chat]) continue;
      F.marking[chat] = true; F.sentMark[chat] = upto;
      sendMark(ws, chat, upto).then(() => redraw())
        .catch((x) => { if (x instanceof Cut) return cut(); if ((!x.status || x.status >= 500 || x.status === 429) && F.sentMark[chat] === upto) delete F.sentMark[chat]; }).finally(() => { delete F.marking[chat]; });
    }
  }

