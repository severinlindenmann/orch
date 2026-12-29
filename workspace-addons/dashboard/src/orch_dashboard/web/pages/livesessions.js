'use strict';
// Live sessions (ORCH-359): the one list of sessions the live page reads (the bar, the panes, later the wall), from
// GET /api/sessions (sessions.py: built from the state the page already polls, plus one read of the live screens).
// Polled while the page is shown, in step with what it shows (livePace); nothing else asks for it.
// window.LiveSessions: list (in the API's order), get(id or key), ready (true after the first answer), refresh(),
// pins, name(id), pin(id, on), rename(id, name): pins and own names kept by orch for the workspace (ORCH-361).
// Every answer fires 'orch:live-sessions' on window; the bar and the layer repaint on it.
//
// The words below are shared by every place that shows a session, so the wall says it the same way (draft D).
const LIVE_SESSIONS_EVERY = 3000;  // ms between two reads while the page shows what a helper does right now
const LIVE_SESSIONS_REST = 15000;  // ms between two reads otherwise (ORCH-5741)
const LIVE_SESSIONS_LINES = 8;
const LIVE_STATUS_BAR = {'needs-you':'wait', working:'run', 'in-line':'queue', idle:'idle'};  // the bar's codes; closed is in the bar only when it asks (`needs`, liveBarRows)
// ms until the next read. The wall and an opened session show a helper's last lines, so they follow it while one works
// or the list still changes, then go slower step by step. Every other page shows only names and states (the bar): a new
// state of orch reads the list at once (orch:state below), so the timer is only the safety net there.
function livePace(shows, moves, last) {
  if (!shows) return LIVE_SESSIONS_REST;
  return moves ? LIVE_SESSIONS_EVERY : Math.min(Math.max(last || 0, LIVE_SESSIONS_EVERY) * 2, LIVE_SESSIONS_REST);
}

// "25 min", "1 h 5 min", "2 h"
function liveDur(seconds) {
  const m = Math.max(0, Math.floor((Number(seconds) || 0) / 60));
  if (m < 60) return m + ' min';
  return Math.floor(m / 60) + ' h' + (m % 60 ? ' ' + (m % 60) + ' min' : '');
}
// What the session does now, in one plain sentence: the open question, else the core's detail, else what it waits on,
// else the step it works on (ORCH-463: a helper that said nothing showed only 'Working').
function liveNow(s) {
  if (!s) return '';
  if (s.status === 'needs-you') return s.question || s.detail || 'Needs you.';
  if (s.status === 'in-line') return 'Waits in line for a free helper place.';
  // ORCH-1687: a ticket that waits for the person without a session (a result, a question, a start that failed)
  if (s.status === 'closed' && s.needs === true) return s.word === 'Review' ? 'A result to review.' : s.word === 'Could not start' ? 'The helper could not start.'
    : s.word === 'Needs you' ? 'Waits for your answer.' : 'Work stopped. Open the ticket to see where.';  // ORCH-6592: no question is open, as Review says it
  // ORCH-3406: a ticket no helper session was ever on is not started, never "closed"
  if (s.status === 'closed' && s.started === false) return 'Not started yet.';
  if (s.status === 'closed') return 'No session right now.';
  const w = Array.isArray(s.waiting_on) ? s.waiting_on.filter(x => x && x.what && x.kind !== 'person') : [];
  if (s.detail) return s.detail;
  if (w.length) {  // a time wait already says "until 18:00": "Waiting until 18:00", never "Waiting for until 18:00"
    const text = w.map(x => x.what).join(', ');
    return /^until /.test(text) ? 'Waiting ' + text : 'Waiting for ' + text;
  }
  if (typeof s.step === 'string' && s.step) return 'Working on: ' + s.step;
  // ORCH-1663: never the status word again ("Working / Working", "Open / Open"): one plain sentence of what is true
  if (s.kind === 'terminal') return 'A shell in the workspace folder.';  // never "this computer" (R4.1a, ORCH-2503)
  if (s.status === 'idle') return 'Waits for your next message.';
  // a word of its own ("Waiting", "Blocked") is on the status already: no second line for it
  return s.status === 'working' && ['', 'Working'].includes(String(s.word || '')) ? 'No step started yet.' : '';
}
// How long it stays, in plain words (ORCH-1684: no "stays warm", no "the conversation is kept")
function liveWarm(s) {
  if (!s) return '';
  if (s.status === 'idle') return Number.isFinite(s.closes_in_seconds) ? 'closes in ' + liveDur(s.closes_in_seconds) + ' if left idle' : 'idle';
  if (s.status === 'closed') return s.needs === true || s.started === false ? '' : 'closed, you can continue it later';
  if (s.status === 'in-line') return 'starts when a place is free';
  return s.status === 'needs-you' ? 'stays open while it waits for you' : 'stays open while it works';
}
// The meta line of a tile: open time, how long it stays. No tool or model name on the wall (ORCH-3743, R7.5: "helper"
// at level 1); the opened session shows its model.
function liveMeta(s) {
  return [Number.isFinite(s?.open_seconds) ? 'open ' + liveDur(s.open_seconds) : '', liveWarm(s)].filter(Boolean);
}
// The name a session shows (tile, pane, chip, list): the person's own name, else its title (ORCH-361).
function liveName(s) {
  const own = typeof s?.name === 'string' ? s.name.trim() : '';
  return own || String(s?.title || '');
}
// The pinned session ids: what orch keeps for the workspace ("pinned" of the API; a session without a ticket is
// pinned until it is unpinned), with a click that is still being saved on top.
function livePinIds(sessions, pending) {
  const wait = pending && typeof pending === 'object' ? pending : {};
  return (Array.isArray(sessions) ? sessions : []).filter(x => x && x.id && (typeof wait[x.id]?.pinned === 'boolean' ? wait[x.id].pinned : x.pinned === true)).map(x => String(x.id));
}
// The bar's rows from the sessions: {id, key, title, name, s: wait|run|queue|idle, word, pin, kind}; closed sessions
// are left out. title is the name shown (own name, else the title); name is the own name or ''. kind is '' for a
// ticket's session, else empty | chat | terminal | manager (a session without a ticket, ORCH-364).
// With groups (ORCH-345) an epic or a run order is ONE row: id = the session a click opens, n = its helpers (the
// same count as its wall tile), members = every session of it (a chip is current when one of them is open).
function liveBarRows(sessions, pins, groups) {
  const pinned = new Set(Array.isArray(pins) ? pins.map(String) : livePinIds(sessions)), out = [];
  let list = Array.isArray(sessions) ? sessions : [];
  if (Array.isArray(groups) && groups.length) {
    const fold = typeof liveGroupFold === 'function' ? liveGroupFold : require('./livegroups.js').liveGroupFold;
    list = fold(list, groups);
  }
  for (const x of list) {
    // ORCH-1358: an idle or closed session whose ticket waits for the person (`needs`) is a Needs you chip, as on the wall
    const s = x && (x.needs === true && (x.status === 'idle' || x.status === 'closed') ? 'wait' : LIVE_STATUS_BAR[x.status]);
    if (!s || !x.id) continue;
    const row = {id:String(x.opens || x.id), key:typeof x.key === 'string' ? x.key : '', title:liveName(x), name:typeof x.name === 'string' ? x.name.trim() : '', s,
      word:s === 'wait' ? 'Needs you' : s === 'queue' ? 'In line' : String(x.word || ''), pin:pinned.has(String(x.id)) || (!!x.opens && pinned.has(String(x.opens))),
      kind:typeof x.kind === 'string' ? x.kind : ''};
    if (x.group) {
      row.group = x.id;
      row.members = x.group.members.map(m => m.id);
      row.n = x.group.members.filter(m => ['needs-you', 'working', 'idle'].includes(m.status)).length;
      row.line = x.detail || '';
    }
    out.push(row);
  }
  const rank = {wait:0, run:1, queue:2, idle:3};
  out.sort((a, b) => rank[a.s] - rank[b.s] || (b.pin ? 1 : 0) - (a.pin ? 1 : 0));
  return out;
}

if (typeof module === 'object' && module.exports) {
  module.exports = {liveDur, liveNow, liveWarm, liveMeta, liveBarRows, liveName, livePinIds, livePace, LIVE_STATUS_BAR};
} else {
  (() => {
    const store = {list:[], groups:[], ready:false, sig:'', timer:0, pace:0, shown:false, moved_on:false, busy:false, again:false, pending:{}, moved:false};
    // A pin or a name the person just chose shows at once; a read that comes back before orch kept it keeps the choice.
    const mark = list => list.map(x => store.pending[x.id] ? {...x, ...store.pending[x.id]} : x);
    const told = (key, extra) => {
      store.list = mark(store.list);
      store.sig = JSON.stringify(store.list);
      window.dispatchEvent(new CustomEvent('orch:live-sessions', {detail:{sessions:store.list}}));
      if (extra) window.dispatchEvent(new CustomEvent('orch:live-pins', {detail:{key, ...extra}}));
    };
    // Pins and names are kept by orch for the workspace (POST /api/act session.pin / session.name, sessionprefs.py),
    // so every browser and every reload shows them (issue 1351). A refused or failed save goes back and says why.
    async function save(op, id, change, quiet = false) {
      const was = store.list.find(x => x.id === id);
      if (!was || typeof window.orchAct !== 'function') return false;
      const before = {pinned:was.pinned, name:was.name ?? null};
      store.pending[id] = {...store.pending[id], ...change};
      told(id, 'pinned' in change ? {pinned:change.pinned} : null);
      const r = await window.orchAct(op, {session:id, ...change});
      const rest = {...store.pending[id]};
      for (const k of Object.keys(change)) if (rest[k] === change[k]) delete rest[k];
      if (Object.keys(rest).length) store.pending[id] = rest; else delete store.pending[id];
      if (!r?.ok) {
        store.list = store.list.map(x => x.id === id ? {...x, ...Object.fromEntries(Object.keys(change).map(k => [k, before[k]]))} : x);
        told(id, 'pinned' in change ? {pinned:before.pinned} : null);
        if (!quiet) (window.liveFail || ((t, f) => window.orch?.toast?.(t || f, 'error')))(r?.text, 'pinned' in change ? (change.pinned ? 'Could not pin it.' : 'Could not unpin it.') : 'Could not rename it.', () => save(op, id, change));
        return false;
      }
      read();
      return true;
    }
    // Pins kept in this browser before orch kept them (the bar's old key): moved into orch once, then forgotten.
    function moveOldPins() {
      if (store.moved) return;
      store.moved = true;
      let old = [];
      try { old = JSON.parse(localStorage.getItem('orch.live.pins') || '[]'); } catch { return; }
      if (!Array.isArray(old) || !old.length || typeof window.orchAct !== 'function') return;
      const here = old.filter(id => store.list.some(x => x.id === id && !x.pinned));
      Promise.all(here.map(id => save('session.pin', id, {pinned:true}, true))).then(done => {
        if (done.every(Boolean)) try { localStorage.removeItem('orch.live.pins'); } catch { /* private window */ }
      });
    }
    const on = () => typeof liveFocusOn === 'function' && liveFocusOn();
    async function read() {
      if (!on() || document.visibilityState === 'hidden') return;
      if (store.busy) { store.again = true; return; }  // never two at once: asked once more when this one is back
      if (window.orchQuiet?.()) return;  // an add-on change restarts the server: the next tick asks it (ORCH-1034)
      store.busy = true;
      try {
        // The page keeps the list's tag and sends it back itself: the browser's own cache never did (ORCH-1620:
        // an idle Home tab got the full ~33 KB list every 3 s, 660 KB a minute). 304 = unchanged: nothing to do.
        const r = await fetch('api/sessions?lines=' + LIVE_SESSIONS_LINES, {
          // X-Orch-Poll (E2E r12 #27): during `orch update` the old server answers this repeating read with 200 and
          // X-Orch-Updated instead of a 503 the browser logs as an error; the page reloads as the state read does
          cache:'no-store', credentials:'same-origin', headers: {'X-Orch-Poll':'1', ...(store.etag ? {'If-None-Match': store.etag} : {})},
        });
        if (r.headers?.get?.('X-Orch-Updated') === '1') { location.reload(); return; }
        if (r.status === 304) return;
        const body = r.ok ? await r.json() : null;
        store.etag = (r.ok && body && r.headers?.get?.('ETag')) || '';
        const list = Array.isArray(body?.sessions) ? body.sessions.filter(x => x && typeof x.id === 'string') : null;
        if (list) {
          const groups = Array.isArray(body.groups) ? body.groups.filter(g => g && typeof g.id === 'string' && Array.isArray(g.members)) : [];
          const marked = mark(list), sig = JSON.stringify([marked, groups]), first = !store.ready;
          store.list = marked; store.groups = groups; store.ready = true; store.windows = body.windows === true;
          if (first) setTimeout(moveOldPins, 0);
          const was = store.failed;
          store.failed = false;
          if (sig !== store.sig || first || was) { store.moved_on = true; store.sig = sig; window.dispatchEvent(new CustomEvent('orch:live-sessions', {detail:{sessions:list}})); }
        } else fail();
      } catch { fail(); /* offline or the server restarts: the next read tries again */ }
      finally {
        store.busy = false;
        if (store.again) { store.again = false; setTimeout(read, 0); }
      }
    }
    // A read that failed: the wall says so instead of loading for ever (the next tick tries again by itself)
    function fail() {
      if (store.failed) return;
      store.failed = true;
      window.dispatchEvent(new CustomEvent('orch:live-sessions', {detail:{sessions:store.list}}));
    }
    const shows = () => !!document.querySelector('main [data-key="wall-body"], #live-dock .live-pane');
    // The next read is planned when this one is back: a slow server is never asked faster than it answers.
    async function tick() {
      clearTimeout(store.timer);
      const mine = store.timer = setTimeout(tick, 60000);  // while it is open; replaced below
      store.moved_on = false;
      await read();
      if (store.timer !== mine) return;  // another tick took over meanwhile
      clearTimeout(mine);
      store.shown = shows();
      store.pace = livePace(store.shown, store.moved_on || store.list.some(x => x.status === 'working'), store.pace);
      store.timer = setTimeout(tick, store.pace);
    }
    document.addEventListener('visibilitychange', () => { if (document.visibilityState !== 'hidden') read(); });
    // ORCH-1664 (technical finding 6): a new state (a start or a stop made elsewhere, told by the event stream) reads
    // the list at once instead of on the next tick. Only on a new revision, so an idle page asks no more than before.
    let seenRev = '';
    window.addEventListener('orch:state', e => {
      const rev = String(e.detail?.rev || '');
      if (!rev || rev === seenRev) return;
      seenRev = rev;
      if (store.timer) tick();
    });
    window.LiveSessions = {
      get list() { return store.list; },
      get groups() { return store.groups; },  // epics and run orders with sessions (ORCH-345, pages/livegroups.js)
      get ready() { return store.ready; },
      get failed() { return store.failed === true; },  // the last read did not answer (the wall's error state)
      get windows() { return store.windows === true; },  // no live screen backend there: one-step helpers show their log (ORCH-1797)
      get(ref) { return store.list.find(x => x.id === ref || (x.key && String(x.key).toLowerCase() === String(ref || '').toLowerCase())) || null; },
      refresh: read,
      // the pinned session ids and the name a session shows (pin and rename, ORCH-361)
      get pins() { return livePinIds(store.list, store.pending); },
      name(ref) { const x = this.get(ref); return x ? liveName(x) : ''; },
      pin(id, on) { const x = this.get(id); return x ? save('session.pin', x.id, {pinned:typeof on === 'boolean' ? on : !livePinIds([x], store.pending).length}) : Promise.resolve(false); },
      rename(id, name) { const x = this.get(id); return x ? save('session.name', x.id, {name:String(name || '').trim() || null}) : Promise.resolve(false); },
      // app.js calls it after every render: starts the poll the first time the live page is on, and asks at once when
      // the page begins to show a helper's lines
      sync() { if (on() && (!store.timer || (shows() && !store.shown))) { store.shown = shows(); store.pace = 0; tick(); } },
    };
  })();
}
