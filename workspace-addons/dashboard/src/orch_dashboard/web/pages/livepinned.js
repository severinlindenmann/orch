'use strict';
// ORCH-3274 (owner picked the mix of ORCH-3254 q3): every open ask of a ticket (a question, a run card, a sign-in, a
// card that needs the ticket page) sits in one stack right above the message box, newest on top, at most LIVE_PIN_MAX
// shown ("and 2 more" opens the rest). One click answers it. Answered, it leaves the stack and shrinks to one line in
// the chat at its time ("You ran it once · exit 0 · 09:36", "You answered: Build as planned · 09:40").
// A run card with a command orch did not check gets Run once (kit UI.runCard, op card.once): its output shows in the
// chat as a command row; after exit 0 that row offers "Allow without asking next time…" (op run.allow, a separate
// confirm with orch's words). Settings, Allowed without asking lists them with Remove (pages/settings.js).

// --- the model (plain data, tested in tests/live_pinned.test.js) ---
const LIVE_PIN_MAX = 3;
const LIVE_PIN_TEXT = 90;  // characters of the question on its shrink line
const LIVE_ALLOW_WORDS = 'Runs without asking; it has your account’s rights. For a script, orch checks that file’s content only, not what it calls.';
function livePinCut(s, n = LIVE_PIN_TEXT) {
  const t = String(s ?? '').replace(/\s+/g, ' ').trim();
  return t.length > n ? t.slice(0, n - 1).trimEnd() + '…' : t;
}
// ORCH-5315: a merge card (`orch ask --merge`) is answered by its own Merge click only; a typed yes is refused.
function mergeAsk(q) {
  return !!(q && q.card && q.card.kind === 'link' && q.card.ok_label === 'Merge' && q.action && typeof q.action.merge === 'string');
}
// The open asks of a ticket, newest first: {id, digest, text, options, plain, suggest, because, run, merge, at, q}.
function livePinItems(t) {
  const qs = (Array.isArray(t?.questions) ? t.questions : []).filter(q => q && typeof q === 'object' && q.answer == null && typeof q.id === 'string');
  return qs.map((q, n) => {
    const options = Array.isArray(q.options) ? q.options.filter(o => typeof o === 'string' && o.trim()).slice(0, 6) : [];
    const because = typeof q.because === 'string' ? q.because.trim() : '';
    const suggest = because && options.includes(q.recommended) ? q.recommended : '';
    const run = !!(q.card && q.card.kind === 'run' && q.card.run);
    const merge = mergeAsk(q);
    return {id:q.id, digest:q.digest, text:String(q.text || ''), options, plain:q.kind == null && !run && !merge, suggest, because:suggest ? because : '', run, merge, at:String(q.asked_at || ''), n, q};
  }).sort((a, b) => (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0) || b.n - a.n);
}
// What the stack shows: the first LIVE_PIN_MAX, or all when opened; `more` is how many wait behind "and N more".
// On the phone (390) the stack is one card high (max 1), "and 2 more" opens it.
function livePinShown(items, open, max = LIVE_PIN_MAX) {
  const list = Array.isArray(items) ? items : [];
  return open ? {shown:list, more:0} : {shown:list.slice(0, max), more:Math.max(0, list.length - max)};
}
// The one line an answered ask leaves in the chat (w 'd'), or null for a question that was never shown as an ask.
function livePinDone(q, me = '') {
  if (!q || typeof q !== 'object' || q.answer == null) return null;
  const at = q.answered_at || q.at;
  if (!Number.isFinite(Date.parse(at || ''))) return null;
  const who = String(q.answered_by || ''), person = /^human:/.test(who);
  const name = person && who !== me ? (who.slice(6).charAt(0).toUpperCase() + who.slice(7)) : '';
  const ran = q.decision && typeof q.decision === 'object' && q.decision.ran && typeof q.decision.ran === 'object' ? q.decision.ran : null;
  const run = !!(q.card && q.card.kind === 'run');
  let said;
  if (ran) said = ran.said === true ? 'said it ran' : (ran.once ? 'ran it once' : 'ran it') + (Number.isInteger(ran.exit) ? ' · exit ' + ran.exit : '');
  else if (run) said = 'answered: ' + livePinCut(q.answer, 40);
  else said = 'answered: ' + livePinCut(q.answer, 60);
  const lead = !person ? 'Answered for you: ' + livePinCut(q.answer, 60) : (name || 'You') + ' ' + said;
  const where = person && q.via === 'phone' ? ' · on ' + (String(q.device || '').trim() || 'the phone') : q.via === 'relay' ? ' · in another workspace' : '';
  return {w:'d', at, q:q.id, text:lead + where, ask:livePinCut(q.text), who:person ? name : ''};
}
// What a command row says it is: a "!" line, a Run once of a card, or a command a helper ran without asking.
function liveJobLead(job) {
  if (job?.kind === 'once') return 'You ran it once';
  if (job?.kind === 'allowed') return 'Ran without asking' + (job.allowedOn ? ' · allowed by you on ' + job.allowedOn : '');
  return 'You ran on this computer';
}
// The allow part of a finished Run once row: {offer:true} | {on:true} | {why:'…'} | null (nothing to say).
function liveJobAllow(job) {
  const a = job?.allow;
  if (job?.kind !== 'once' || !a || typeof a !== 'object') return null;
  if (a.ok === true) return {offer:true};
  if (a.on === true) return {on:true};
  return a.why ? {why:String(a.why)} : null;
}

if (typeof module === 'object' && module.exports) {
  module.exports = {mergeAsk, LIVE_PIN_MAX, LIVE_ALLOW_WORDS, livePinItems, livePinShown, livePinDone, liveJobLead, liveJobAllow, livePinCut};
} else {
  // --- the page ---
  window.livePinItems = livePinItems;
  window.livePinShown = livePinShown;
  window.livePinDone = livePinDone;
  window.liveJobLead = liveJobLead;
  window.liveJobAllow = liveJobAllow;
  window.LIVE_ALLOW_WORDS = LIVE_ALLOW_WORDS;
  window.LIVE_PIN_MAX = LIVE_PIN_MAX;
  const open = new Set();  // tickets whose stack shows every ask
  window.livePinOpen = id => open.has(id);
  window.livePinToggle = (id, on) => { if (on) open.add(id); else open.delete(id); };
  // "Allow without asking next time…": a separate confirm (the kit's sheet) with orch's own words, then op run.allow.
  function allowAsk(cmd) {
    return new Promise(done => {
      if (typeof window.UI?.sheet !== 'function') { done(false); return; }
      let yes = false;
      const body = h('div', {className:'stack', 'data-key':'live-allow-sheet'},
        h('p', {}, 'From now on a helper runs this here without asking you:'),
        h('pre', {className:'code-block', tabindex:'0', 'aria-label':'The command'}, cmd),
        h('p', {className:'meta'}, LIVE_ALLOW_WORDS),
        h('p', {className:'meta'}, 'An edited script asks again. You can remove it in Settings, What helpers may do, Allowed without asking.'));
      const cancel = h('button', {type:'button', className:'btn outline sm', 'data-key':'live-allow-cancel'}, 'Cancel');
      const ok = h('button', {type:'button', className:'btn primary sm', 'data-key':'live-allow-ok'}, 'Allow without asking');
      body.append(h('div', {className:'row'}, cancel, ok));
      const d = window.UI.sheet('Allow without asking next time?', body);
      cancel.addEventListener('click', () => d.close());
      ok.addEventListener('click', () => { yes = true; d.close(); });
      d.addEventListener('close', () => done(yes), {once:true});
      cancel.focus();
    });
  }
  async function allowJob(tid, job, cmd, btn) {
    if (!(await allowAsk(cmd))) return;
    if (btn) btn.disabled = true;
    const r = await act('run.allow', {ticket:tid, job, shown:cmd}, {quiet:true});
    if (r.ok) window.orch?.toast?.('Allowed without asking. Helpers run it from now on; an edited script asks again.', 'ok');
    else { if (btn) btn.disabled = false; window.orch?.toast?.(r.text || 'It was not added. Try again.', 'error'); }
    if (typeof window.liveJobsLoad === 'function') window.liveJobsLoad(tid, true);
  }
  document.addEventListener('click', e => {
    const b = e.target.closest?.('[data-live-job-allow]');
    if (!b || b.disabled) return;
    allowJob(b.dataset.ticket, b.dataset.liveJobAllow, b.dataset.cmd || '', b);
  });
}
