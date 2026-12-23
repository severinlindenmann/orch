/* data: workspaces, tickets, questions and texts read over /v1/phone/*. */
  // ---- data ----
  const D = { ws: [], tickets: [], questions: [], messages: [], thread: [], places: null, sig: '', loaded: false };
  const V = { id: null, shown: null, filter: 'all', answered: {}, answeredQ: {}, answerIds: {}, staged: null, sending: false, sendId: null, gen: 0, hideN: 0 };

  // without a connection nothing is known to be online: the kept copy shows when each was last seen (ORCH-4144)
  function reachable(w) { return !P.offline && !!(w && w.last_seen && Date.now() - Date.parse(w.last_seen) <= FRESH_MS); }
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

  async function loadAll() {
    const [ws, up, qs, ms] = await Promise.all([
      api('GET', '/v1/phone/workspaces'),
      api('GET', '/v1/phone/updates?limit=100'),
      api('GET', '/v1/phone/questions'),
      api('GET', '/v1/phone/messages?limit=200'),
    ]);
    // ORCH-4249: Your workspaces (every right, not only the web app's); an old browser link has none
    const before = V.hideN;
    const places = DEV && DEV.web ? await api('GET', '/app/places').then((r) => (Array.isArray(r && r.items) ? r.items : null), (x) => (x instanceof Cut ? null : D.places)) : null;
    if (before === V.hideN || !D.places) D.places = places; // a Hide or Show ran meanwhile: this list may be from before it
    D.ws = (Array.isArray(ws) ? ws : ws.items || []).map((w, i) => ({ ...w, c: COLORS[i % COLORS.length] }));
    D.tickets = (up.items || []).map((u) => ({
      id: u.workspace + '/' + u.ticket, ws: u.workspace, ticket: u.ticket, key: u.key || '',
      title: (u.ticket_view && u.ticket_view.title) || u.title || u.key || 'Ticket', view: u.ticket_view || null, at: u.at, last: u.text || '',
    }));
    D.questions = Array.isArray(qs) ? qs : qs.items || [];
    D.messages = Array.isArray(ms) ? ms : ms.items || [];
    D.sig = JSON.stringify([up, qs, ms]);
    D.loaded = true;
    mergeV2Tickets();
  }
  async function loadThread() {
    const t = tById(V.id), gen = V.gen;
    if (!t) { D.thread = []; return; }
    const r = await api('GET', '/v1/phone/updates?workspace=' + encodeURIComponent(t.ws) + '&ticket=' + encodeURIComponent(t.ticket) + '&limit=100');
    // Another conversation was opened while this one loaded: drop the answer, never show it under the wrong title.
    if (gen === V.gen) D.thread = r.items || [];
  }

