// One Start (ORCH-475/486): every Start, Continue, Resume and Send-and-start button on the dashboard is the kit's Start
// button (UI.startButton, kit/start-choice.js): one click starts the usual way, the caret opens the Start choice
// (continue, fresh start with tool and model, an earlier session; helper places in use), it says Starting… until the
// helper runs, a double click starts one run, and a greyed choice says why.
// A page puts startHost(t, key, opts) where the button goes; after each render startMount(main) builds the button once
// per host (mounts skip reconcile) and feeds it the newest state. Earlier sessions come from GET /api/sessions/many (several tickets in one read).

const startOpts = new Map();  // host key -> {label, continueLabel, style, align, fresh, caretOnly, before, running}
const startSess = new Map();  // ticket id -> {at, data}
// The page's act() without its own "Could not start" notice: the kit says what went wrong (or nothing, for a double click).
const startSend = (op, args) => act(op, args, {quiet:true});
// ORCH-5518: a start that is not the Start button (a Queue menu entry, Home's Remind, a fresh restart). One notice per
// click (quiet: the caller says how it went), and a start refused because another session holds the ticket offers
// Take over with the Start button's words and confirm (ORCH-3412) instead of the server's terminal command: that
// answer comes back with told:true (its notice is on screen) and the kit's words as its text. report(result) is told
// how the start Take over sent went.
async function startDirect(args, report) {
  const r = await startSend('run.start', args);
  const S = window.StartChoiceState;
  if (r.ok || !r.held || !S) return r;
  const text = S.heldText(r.text, r.held);
  const confirm = () => {
    const yes = () => { startSend('run.start', {...args, take_over:true}).then(again => report?.(again)); };
    yes.label = 'Take over';
    queueMicrotask(() => window.orch.toast(S.TAKE_OVER_CONFIRM, 'error', yes));  // the first notice clears itself after its button
  };
  confirm.label = 'Take over';
  window.orch.toast(text, 'error', confirm);
  return {...r, text, told:true};
}
// A ticket that never ran has no earlier sessions: no read for it (ORCH-3673: the Tickets list asked one per row).
const NO_SESSIONS = Object.freeze({available:true, sessions:[]});
function startSessions(id, ran = true) {
  if (!ran) return NO_SESSIONS;
  const hit = startSess.get(id);
  if (hit && Date.now() - hit.at < 15000) return hit.data;
  startSess.set(id, {at:Date.now(), data:hit?.data || null});
  if (!startAsk.size) Promise.resolve().then(startAskAll);
  startAsk.add(id);
  return hit?.data || null;
}
// ORCH-4273: the buttons of one draw ask together, in reads of up to 10 tickets (GET /api/sessions/many): one read per
// row (about 26 on a Tickets list open) queued behind the browser's six connections and held the list's reopen. Reads
// of 10 keep a first open filling in row by row while the server reads lists it has not kept.
const ASK_PER_READ = 10;
const startAsk = new Set();
const UNREAD = Object.freeze({available:false});
function startAskAll() {
  const ids = [...startAsk];
  startAsk.clear();
  for (let i = 0; i < ids.length; i += ASK_PER_READ) {
    const part = ids.slice(i, i + ASK_PER_READ);
    fetch('/api/sessions/many?ids=' + part.map(encodeURIComponent).join(',')).then(r => r.ok ? r.json() : {}).catch(() => ({})).then(got => {
      const lists = got && typeof got.lists === 'object' && got.lists ? got.lists : {};
      part.forEach(id => { startSess.set(id, {at:Date.now(), data:lists[id] || UNREAD}); startRefresh(id); });
    });
  }
}
// opts.whenSeen: a list that can be long draws every row at once (Home's Blocked now: about 110 at 10,000 tickets, 11
// reads before the first picture was done, ORCH-5709). Its buttons ask for their earlier sessions once they are on screen:
// until then the word on the button is the same, only its closed menu does not hold the list yet.
const startSeen = new WeakSet();  // hosts that were on screen
let startEye = null;
function startWatch(host) {
  startEye ||= new IntersectionObserver(entries => entries.forEach(e => {
    if (!e.isIntersecting) return;
    startEye.unobserve(e.target);
    startSeen.add(e.target);
    startFeed(e.target);
  }));
  startEye.observe(host);
}
const startUnseen = (host, o) => !!o.whenSeen && typeof IntersectionObserver === 'function' && !startSeen.has(host);
// What the button needs from the page state, read fresh on every render. unseen: do not ask for its earlier sessions yet.
function startFacts(t, o = {}, unseen = false) {
  const run = state?.runs?.[t.id];
  return {name:window.DashHelpers.ticketKey(t) || clean(t.title), sessions:unseen ? startSess.get(t.id)?.data || null : startSessions(t.id, array(t.sessions).length > 0 || state?.runs?.[t.id]?.running === true), runs:state?.runs || {}, settings:state?.settings || {},
    unavailable:Object.fromEntries(window.DashHelpers.needItems(state?.logins).filter(i => i.helper).map(i => [i.helper, window.DashHelpers.helperStartReason(state?.logins, i.helper)])),
    line:state?.start_line || {}, agents:state?.settings?.agents || [], model:t.model || null, hasSessions:array(t.sessions).length > 0,
    holdReason:array(t.questions).some(q => q && q.answer == null && q.kind == null && String(q.text || '').trim()) ? 'Answer the question first.' : '',
    running:o.running !== undefined ? o.running : run?.running === true, fix:startSignIn(t)};
}
// ORCH-3732: under a start greyed because the helper tool is not signed in, the one Sign in action (pages/renew.js)
// key: its own per place, as the ticket page and the Live panel can show it at the same time (ORCH-4886)
function startSignIn(t, key = 'start-sign-in-') {
  return reason => {
    const H = window.DashHelpers, item = H.needItems(state?.logins).find(i => i.helper && H.helperStartReason(state?.logins, i.helper) === reason);
    return item && typeof signInAction === 'function' ? signInAction(item, key + t.id) : null;
  };
}
// The place of a Start button: a host the page draws like any other node.
// opts: label ('Start helper'), continueLabel ('Continue'), style ('outline'), align, fresh, caretOnly, before(ops), running,
// whenSeen (a row of a long list: its earlier sessions are read once it is on screen).
// Until the kit fills it (right after this render) it holds the main button with its word, so the first paint does not jump.
function startHost(t, key, opts = {}) {
  if (snapshot || !t) return null;
  startOpts.set(key, opts);
  // just pressed (ORCH-250): Starting… until the helper runs, never back to Start helper for a moment
  const reason = window.DashHelpers.helperStartReason(state?.logins);
  const busy = !!window.UI?.startStarter?.starting(t.id) || (typeof justStarted === 'function' && justStarted(t.id));
  const fix = reason && !busy ? startSignIn(t)(reason) : null;
  const word = busy ? 'Starting…' : opts.fresh ? opts.label || 'Start fresh' : array(t.sessions).length ? opts.continueLabel || 'Continue' : opts.label || 'Start helper';
  return h('span', {className:'start-host', 'data-key':key, 'data-start-host':t.id},
    h('span', {className:'start-split'}, h('button', {type:'button', className:'btn ' + (opts.style || 'outline') + ' sm', 'data-start':'main', disabled:!!(busy || reason), 'aria-busy':busy ? 'true' : null}, word)), reason ? h('span', {className:'start-why'}, reason) : null,
    fix ? h('span', {className:'start-fix'}, fix) : null);
}
function startBuild(host) {
  const t = ticketOf(host.dataset.startHost), o = startOpts.get(host.dataset.key) || {};
  if (!t) return null;
  // opts.started: what the page does after a start went through (the ticket page opens the session, ORCH-1663)
  const send = async (op, args) => { const r = await startSend(op, args); if (r?.ok && op === 'run.start' && typeof o.started === 'function') o.started(t); return r; };
  const btn = window.UI.startButton(host, {ticket:t.id, send, toast:(text, kind, again) => window.orch.toast(text, kind || 'ok', again), ...o, ...startFacts(t, o, startUnseen(host, o))});
  if (startUnseen(host, o)) startWatch(host);
  return {btn, destroy() { startEye?.unobserve(host); }};
}
// The newest state for a button that is built.
function startFeed(host) {
  const m = mounts.get(host), t = ticketOf(host.dataset.startHost), o = startOpts.get(host.dataset.key) || {};
  if (t && m?.btn) m.btn.update({...o, ...startFacts(t, o, startUnseen(host, o))});
}
function startMount(root) {
  if (!root || !window.UI?.startButton) return;
  // A helper the page sees running ends Starting… for its ticket, also for a button that is not on this page any more
  // (a notice, the composer), so no "did not show up" line comes late.
  const st = window.UI.startStarter;
  if (st) Object.entries(state?.runs || {}).forEach(([id, r]) => { if (r?.running === true) st.seen(id, true); });
  root.querySelectorAll('[data-start-host]').forEach(host => {
    let m = mounts.get(host);
    if (!m) { m = startBuild(host); if (m) mounts.set(host, m); return; }
    startFeed(host);
  });
}
// Earlier sessions arrived: the buttons of that ticket redraw (Continue or Start, the list in the choice).
function startRefresh(id) {
  for (const [host, m] of mounts) {
    if (!m.btn || host.dataset.startHost !== id || !host.isConnected) continue;
    startFeed(host);
  }
  window.liveStartMount?.();  // the live page's pane shows the same list
}
// A Start button outside the page's main area (a notice): built at once, not kept across renders.
function startButtonIn(host, t, opts = {}) {
  if (snapshot || !t || !window.UI?.startButton) return null;
  return window.UI.startButton(host, {ticket:t.id, send:startSend, toast:(text, kind, again) => window.orch.toast(text, kind || 'ok', again), ...opts, ...startFacts(t, opts)});
}
if (typeof module !== 'undefined') module.exports = {startHost, startMount, startFacts, startDirect};
