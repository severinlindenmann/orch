/* data: workspaces, tickets, questions and texts read over /v1/phone/*. */
  // ---- data ----
  const D = { ws: [], tickets: [], questions: [], messages: [], thread: [], places: null, sig: '', loaded: false };
  const V = { id: null, shown: null, filter: 'all', answered: {}, answeredQ: {}, answerIds: {}, sending: false, gen: 0, hideN: 0 };

  // without a connection nothing is known to be online: the kept copy shows when each was last seen (ORCH-4144)
  function reachable(w) { return !P.offline && !!(w && w.last_seen && relayNow() - Date.parse(w.last_seen) <= FRESH_MS); }
  // Known to be away (ORCH-6362): without a connection of its own this page knows nothing about the computer.
  const awayNow = (w) => !P.offline && !!w && !reachable(w);
  function wsById(id) { return D.ws.find((w) => w.id === id); }
  function tById(id) { return D.tickets.find((t) => t.id === id); }
  // Questions with no ticket in the list (a ticket proposal, or a ticket older than the newest 100) go to the
  // workspace's own conversation, so every open question can be answered.
  function looseQs(wsId) { return D.questions.filter((q) => q.message.from === wsId && !D.tickets.some((t) => t.ws === wsId && t.ticket === q.message.ticket)); }
  function qOpen(t) { return D.questions.filter((q) => q.message.from === t.ws && q.message.ticket === t.ticket && !V.answered[q.message.id]); }
  // A ticket's place: R.ticketStatus (rules.js, the same cases as the phone). Open = questions and cards that wait.
  function status(t) { return R.ticketStatus(t.view, qOpen(t).length + v2Open(t.ws, t.ticket).length); }
  // A review question on the ticket waits (a card, or the "Is this done?" review question).
  const isReviewQ = (q) => { const b = (q.message.body || {}); const qb = b.question || b; return !!(qb.card || qb.review); };
  function when(iso) {
    if (!iso) return '';
    const d = new Date(iso), now = new Date();
    const hm = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    if (d.toDateString() === now.toDateString()) return hm;
    const y = new Date(now); y.setDate(now.getDate() - 1);
    if (d.toDateString() === y.toDateString()) return 'Yesterday';
    if (now - d < 6 * 864e5) return d.toLocaleDateString([], { weekday: 'short' });
    return d.toLocaleDateString([], { day: 'numeric', month: 'short' });
  }

  // Is this device one of the signed-in person's (this browser, their phone, another browser)? The feed also carries what
  // other people's devices wrote to the same workspace (ORCH-5459). DEV.own comes from /app/me; a `ph_` sender in
  // D.messages is always the person's own (relay-api.md "What a browser reads").
  const ownIds = () => new Set([DEV && DEV.id, ...((DEV && DEV.own) || []), ...D.messages.map((it) => it.message && it.message.from).filter(isDev)]);
  const isMine = (id) => !!DEV && (id === DEV.id || ownIds().has(id));
  const SOMEONE = 'Someone else';

  async function loadAll() {
    const [ws, up, qs, ms] = await Promise.all([
      api('GET', '/v1/phone/workspaces'),
      api('GET', '/v1/phone/updates?limit=100'),
      api('GET', '/v1/phone/questions'),
      api('GET', '/v1/phone/messages?limit=100'),
    ]);
    const wsIds = (l) => l.map((w) => w.id).sort().join(), had = wsIds(D.ws);
    // ORCH-4249: Your workspaces (every right, not only the web app's); an old browser link has none
    const before = V.hideN;
    const places = DEV && DEV.web ? await api('GET', '/app/places').then((r) => (Array.isArray(r && r.items) ? r.items : null), (x) => (x instanceof Cut ? null : D.places)) : null;
    if (before === V.hideN || !D.places) D.places = places; // a Hide or Show ran meanwhile: this list may be from before it
    D.ws = (Array.isArray(ws) ? ws : ws.items || []).map((w, i) => ({ ...w, c: COLORS[i % COLORS.length] }));
    const known = new Map(D.tickets.map((t) => [t.id, t.view])); // a light update keeps the tasks and files (ORCH-5602)
    D.tickets = (up.items || []).map((u) => ({
      id: u.workspace + '/' + u.ticket, ws: u.workspace, ticket: u.ticket, key: u.key || '',
      title: (u.ticket_view && u.ticket_view.title) || u.title || u.key || 'Ticket', view: R.ticketView(known.get(u.workspace + '/' + u.ticket), u.ticket_view), at: u.at, last: u.text || '',
    }));
    D.questions = Array.isArray(qs) ? qs : qs.items || [];
    takeTexts(Array.isArray(ms) ? ms : ms.items || [], ms.next, D.loaded && had === wsIds(D.ws));
    D.sig = JSON.stringify([up, qs, ms]);
    D.loaded = true;
    mergeV2Tickets();
    feedWiden();
  }
  // The texts, newest first, over all chats. The relay gives 100 at a time (ORCH-5844): older ones that were read stay
  // under the newest page as long as the two still meet; Older.next is the place after the oldest one here.
  const Older = { next: null, busy: false };
  function takeTexts(page, next, keep) {
    const last = page.length ? page[page.length - 1].message.id : null;
    const i = keep && next ? D.messages.findIndex((x) => x.message.id === last) : -1;
    if (i < 0) Older.next = next || null;
    D.messages = i < 0 ? page : page.concat(D.messages.slice(i + 1));
  }
  // The person reads up to the start of an open chat: older texts, until this chat has more lines or there are none.
  async function loadOlder() {
    if (Older.busy || !Older.next || !DEV) return;
    const t = V.kind === 'ticket' ? tById(V.id) : null, ws = t ? t.ws : V.id, gen = V.gen, dev = DEV;
    const here = (m) => (isDev(m.from) ? m.to === ws : !t && m.from === ws) && (m.ticket || null) === (t ? t.ticket : null) && !(m.body && m.body.group);
    Older.busy = true; render();
    try {
      for (let i = 0, more = false; i < 10 && !more && Older.next; i++) {
        const at = Older.next, r = await api('GET', '/v1/phone/messages?limit=100&after=' + encodeURIComponent(at));
        if (DEV !== dev) return;
        if (at !== Older.next) break; // the list started over meanwhile
        D.messages = D.messages.concat(r.items || []); Older.next = r.next || null;
        more = gen !== V.gen || (r.items || []).some((x) => here(x.message));
      }
    } catch (e) {
      if (e instanceof Cut) return cut();
      toast('Earlier messages could not be loaded. Try again.', true);
    } finally {
      Older.busy = false;
      // what the person was reading stays where it is: the new lines go above it
      const el = $('#b-thread .b-scroll'), fromEnd = el ? el.scrollHeight - el.scrollTop : 0;
      if (DEV === dev) render();
      const now = $('#b-thread .b-scroll'); if (el && now && gen === V.gen) now.scrollTop = now.scrollHeight - fromEnd;
    }
  }
  const olderRow = () => (Older.next ? `<p class="meta x-note"><button type="button" class="btn ghost sm" data-older${Older.busy ? ' disabled aria-busy="true"' : ''}>${Older.busy ? 'Loading earlier messages…' : 'Earlier messages'}</button></p>` : '');
  // Scrolling up to that row loads them too. A scroll the page itself makes (a redraw) is a new pane or stands lower.
  document.addEventListener('scroll', (e) => {
    const el = e.target, was = el._top; if (!el.matches || !el.matches('#b-thread .b-scroll')) return;
    el._top = el.scrollTop;
    const row = was > el.scrollTop && el.querySelector('[data-older]');
    if (row && row.getBoundingClientRect().bottom > el.getBoundingClientRect().top - 200) loadOlder();
  }, true);
  async function loadThread() {
    const t = tById(V.id), gen = V.gen;
    if (!t) { D.thread = []; return; }
    const r = await api('GET', '/v1/phone/updates?workspace=' + encodeURIComponent(t.ws) + '&ticket=' + encodeURIComponent(t.ticket) + '&limit=100');
    // Another conversation was opened while this one loaded: drop the answer, never show it under the wrong title.
    if (gen !== V.gen) return;
    D.thread = r.items || [];
    // the list gives only the newest update: a light one lies over the last full page in the ticket's own updates
    const now = tById(V.id), views = D.thread.filter((u) => u.ticket_view).map((u) => u.ticket_view), full = views.find((v) => !v.light);
    if (now && !now.v2 && full) now.view = R.ticketView(full, views[0]);
  }

