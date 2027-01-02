'use strict';
// ORCH-4980: a person signed in under their own name who is not the owner works on tickets; running commands and changing
// helpers, add-ons, relay, publish, updates or settings is the owner's. The server refuses it (actions.everyone_may); this
// file only greys the controls that would be refused, from the server's own list (/session/me: `may`). For the owner
// there is no list and nothing here runs.

// --- the model (tested in tests/owner_only.test.js) ---
// May this person do the op? `may` is null for the owner. Same answer as actions.everyone_may.
function ownerMay(may, op, args = {}) {
  if (!may) return true;
  if (op === 'addon.act') return may.acts.some(([addon, verb]) => addon === args.addon && verb === args.verb);
  if (op.startsWith('session.') && args.kind === 'terminal') return false;
  return may.ops.includes(op);
}
// Controls outside Settings that do an owner's action: [selector, op]. An add-on's own buttons name their verb instead.
const OWNER_CONTROLS = [
  ['[data-action="start"]', 'addon.start'],
  ['[data-action="queue-switch"], [data-action="queue-step"], [data-action="switch-here"]', 'setting.set'],
  ['[data-key="review-paused-on"]', 'pause.resume'],
  ['[data-key^="key-remove-"]', 'ticket.key'],
  ['[data-key="bring-back"] button', 'copies.approve'],
  ['[data-key^="sandbox-"] button', 'answer.take_back'],  // allowing changes what a helper reaches (ORCH-4383)
  ['[data-wh-off]', 'webhook.off'],
  ['[data-renew], [data-replace], [data-approve]', 'logins.renew'],
  ['[data-sync-allow]', 'addon.allow'],
  ['[data-addon-edit]', 'schedule'],  // the Edit window of a repeat: its Save is refused
  ['[data-action="update-check-back"]', 'update.start'],
  ['[data-action="update-check-ok"], [data-action="auto-update-note-ok"]', 'update.note.dismiss'],
  ['[data-key="live-ok-allow"], [data-key="live-ok-deny"]', 'term.confirm'],
  ['.run-row :is([data-act="run"], [data-act="type"], [data-act="once"], [data-act="term"], [data-act="stop"], [data-act="worked"], [data-act="not-worked"])', 'card.run'],
  ['[data-live-here-run], [data-live-run], [data-live-job-allow]', 'chat.term'],
  ['[data-key^="review-switch-"]', 'reviewer.set'],
  ['[data-key^="addons-on-"], [data-action="addon-catalog"]', 'addon.set'],
  ['[data-key^="need-core:moved:"] button', 'addon.dismiss'],
  ['[data-chat-key="show"], [data-chat-key="copy"], [data-chat-key^="delete"], [data-chat-key="undo"]', 'chat.key.show'],
  ['[data-key^="role-setting-"] button, [data-key^="role-setting-"] select, [data-key^="role-setting-"] input', 'schedule'],
  ['[data-browse-act="open"], [data-browse-act="add"], [data-browse-act="confirm"], [data-browse-act="remove"], [data-browse-act="lock"], [data-browse-act="all"]', 'browse.take'],
  ['[data-native]:not([data-native$="-copy"], [data-native$="-open"], [data-native="link-text"])', 'link.share'],
];
// What stays open in Settings: finding, opening and closing, copying, this person's own sign-in, reporting a problem.
const OWNER_SETTINGS_OPEN = 'input[type="search"], [aria-expanded], [data-action="settings-filter"], [data-copy], [data-copy-text], [data-native], #settings-panel-signin *, [data-action^="report"], [data-key^="report"]';
const OWNER_SETTINGS = '.settings-content';
const OWNER_FIELDS = 'button, input, select, textarea';

// --- the page ---
const ownerOnly = {may:null, seen:null, known:false};  // known: who is signed in was read
function ownerGrey(el) {
  if (!el.disabled) { el.disabled = true; el.title = ownerOnly.may.why; }
}
// ORCH-6586: a grey control says nothing on a phone, where no mouse shows its title. These stand alone in their row: a
// button makes room for one short sentence, a switch keeps showing on or off and gets the sentence behind it.
const OWNER_SAYS = [
  ['[data-action="start"]', 'Ask the owner to start it.'],
  ['[data-verb="start-queue"]', 'Ask the owner to start it again.'],  // ORCH-6915: the stopped merge queue
  ['[data-action="switch-here"], [data-key="review-paused-on"]', 'Ask the owner to turn it on.'],
  ['[data-action="queue-switch"], [data-key^="review-switch-"]', 'Only the owner can change this.'],
];
function ownerSay(el, words) {
  if (!el.disabled || el.closest(OWNER_SETTINGS) || el.closest('[role="menu"]')) return;
  if (!el.matches('.switch')) el.hidden = true;
  if (el.nextElementSibling?.dataset.ownerSays !== undefined) return;
  const p = document.createElement('span');
  p.className = 'meta'; p.dataset.ownerSays = ''; p.textContent = words;
  el.after(p);
}
function ownerPaint() {
  if (!ownerOnly.may) return;
  const shown = typeof shownAddon === 'function' && typeof route === 'function' ? shownAddon() : null;  // route(): app.js, the last script (ORCH-5653)
  for (const [sel, op] of OWNER_CONTROLS) if (!ownerMay(ownerOnly.may, op)) document.querySelectorAll(sel).forEach(ownerGrey);
  document.querySelectorAll('[data-addon-act], [data-addon-prompt]').forEach(el => {
    if (!ownerMay(ownerOnly.may, 'addon.act', {addon:shown, verb:el.dataset.verb})) ownerGrey(el);
  });
  for (const [sel, words] of OWNER_SAYS) document.querySelectorAll(sel).forEach(el => ownerSay(el, words));
  document.querySelectorAll(OWNER_SETTINGS).forEach(box => {
    box.querySelectorAll(OWNER_FIELDS).forEach(el => { if (!el.matches(OWNER_SETTINGS_OPEN)) ownerGrey(el); });
  });
}
// login.js calls this when it knows who is signed in. Pages redraw often, and a redraw takes `disabled` away again: every
// change is looked at once per frame.
function ownerOnlySet(may) {
  ownerOnly.may = may && Array.isArray(may.ops) && Array.isArray(may.acts) ? {ops:may.ops, acts:may.acts, why:String(may.why || '')} : null;
  ownerOnly.known = true;
  ownerOnly.seen?.disconnect();
  ownerOnly.seen = null;
  if (!ownerOnly.may) return;
  let due = false;
  ownerOnly.seen = new MutationObserver(() => {
    if (due) return;
    due = true;
    requestAnimationFrame(() => { due = false; ownerPaint(); });
  });
  ownerOnly.seen.observe(document.body, {childList:true, subtree:true, attributes:true, attributeFilter:['disabled']});
  ownerPaint();
  // the rows drawn before this was known: sentences for buttons (renewAsk), and the add-on pages that are open
  if (typeof state !== 'undefined' && state && typeof render === 'function') render();
  if (typeof embedFrames === 'function') embedFrames().forEach(f => postWindowWide(f.contentWindow));
}
// The line on top of Settings and Add-ons for a person who is not the owner (null for the owner).
function ownerAddonsNote() {
  if (!ownerOnly.may) return null;
  return pageNotice({tone:'info', what:'Only the owner can turn on add-ons.', still:'Ask the owner to turn one on.', dataKey:'addons-owner-only'});
}
function ownerSettingsNote() {
  if (!ownerOnly.may) return null;
  return pageNotice({tone:'info', what:'Only the owner can change these settings.', still:'You can look at them and change your own sign-in. Ask the owner for a change.', dataKey:'settings-owner-only'});
}
// ORCH-6915: the page of repeats has only the owner's buttons, so one line on top says why they are grey (as Usage and Monitor)
function ownerRepeatsNote() {
  if (!ownerOnly.may) return null;
  return h('div', {className:'banner slim', role:'status', 'data-key':'repeats-owner-only'}, h('p', {}, 'Only the owner can change this page. Ask the owner.'));
}
if (typeof module === 'object' && module.exports) module.exports = {ownerMay, OWNER_CONTROLS, OWNER_SETTINGS_OPEN};
