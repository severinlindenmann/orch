'use strict';
// The own page and own pieces of an add-on made in this workspace (ORCH-4744): the add-on's HTML file in a closed frame
// (/api/own-page/<add-on>/<file>, locked as Chat's small apps are: mcpapps.py). The frame gets the view's `data` and
// orch's colours. It can say four things back, anything else is dropped:
//   ready · shown {n} (it drew what it got) or error · height {px} · act {verb, target}
// An `act` counts only when the current view offers exactly that button (OrchBlocks.viewButtons), and orch asks the
// person before each one, except those the view marks as harmless. It also counts only shortly after the person clicked
// or pressed a key, and not right after a question closed: a page cannot throw questions at anyone. What is wrong is written above an own page by orch,
// from the normal blocks. No `shown` within 5 seconds: the normal blocks are drawn instead.
const OWN_WAIT = 5000, OWN_MIN = 48, OWN_MAX = 4000, OWN_PER_SEC = 30, OWN_SAFE_GAP = 3000, OWN_ASK_GAP = 800;
const ownLive = new Map();     // host element -> its running frame
const ownFailed = new Set();   // `<add-on>/<file>` that did not open; tried again on "Open it again"
const ownKey = (id, file) => id + '/' + file;
// A page that never stops working freezes the whole tab, and the same address would freeze the next one. So a note is
// kept while a page opens; one still there at the next visit means it never got that far: orch draws the blocks.
const OWN_NOTE = 'orch-own-opening';
function ownNote(key, on) {
  try {
    const was = localStorage.getItem(OWN_NOTE) === key;
    if (on) localStorage.setItem(OWN_NOTE, key); else if (was) localStorage.removeItem(OWN_NOTE);
    return was;
  } catch { return false; }
}
const OWN_COLOURS = {text:'--text', muted:'--text-muted', surface:'--surface', border:'--border', brand:'--brand', good:'--success', warn:'--warning', bad:'--danger'};

// One message of a frame, checked: {kind, ...} or null.
function ownCheck(m) {
  if (!m || typeof m !== 'object') return null;
  if (m.orch === 'ready' || m.orch === 'error') return {kind:m.orch};
  if (m.orch === 'shown' && Number.isInteger(m.n)) return {kind:'shown', n:m.n};
  if (m.orch === 'height' && Number.isFinite(m.px)) return {kind:'height', px:Math.min(OWN_MAX, Math.max(OWN_MIN, Math.ceil(m.px)))};
  if (m.orch === 'act' && typeof m.verb === 'string' && typeof m.target === 'string') return {kind:'act', verb:m.verb.slice(0, 64), target:m.target.slice(0, 64)};
  return null;
}
// The button of the view a frame asks for: with two of the same, the one that asks first wins over a harmless one.
function ownButton(all, m) {
  const same = all.filter(x => x.verb === m.verb && x.target === m.target);
  return same.find(x => !x.safe) || same[0] || null;
}
// The question before a press from a frame: the view's own, else orch's.
function ownQuestion(b) {
  if (b.safe) return null;
  return b.confirm || {title:b.label + ': ' + b.title + '?', lines:null};
}

const ownPageOf = id => { const v = addonViews[id]?.view, f = v?.own_page; return !snapshot && f && !ownFailed.has(ownKey(id, f)) ? f : null; };
function ownPageNodes(id) {
  const view = addonViews[id].view, wrong = OrchBlocks.viewWrong(view.blocks), line = h('div', {className:'vb-ownline', 'data-key':'own-line'});
  const more = wrong.words.length - 4, said = wrong.words.slice(0, 4).join(' · ') + (more > 0 ? ' · and ' + more + ' more' : '');
  if (wrong.any) line.append(OrchBlocks.vbState({tone:wrong.tone, label:said || 'All fine'}));
  line.append(h('span', {className:'meta'}, 'Page designed in your workspace. It cannot reach the internet.'));
  return [line, h('div', {className:'vb-own', 'data-own-file':view.own_page, 'data-key':'own-' + view.own_page})];
}
function ownFailedNodes(id) {
  const f = addonViews[id]?.view?.own_page;
  return !snapshot && f && ownFailed.has(ownKey(id, f)) ? [ownFailedCard(id, f, 'The own page did not open. Below is the same add-on, drawn by orch.')] : [];
}
function ownFailedCard(id, file, words) {
  const again = h('button', {type:'button', className:'btn outline sm', 'data-key':'own-again-' + file}, 'Open it again');
  again.dataset.ownAgain = file;
  return h('section', {className:'card vb-fail', role:'status', 'data-key':'own-failed-' + file}, OrchBlocks.vbState({tone:'warn', label:words}), again);
}

// After every draw of an add-on's page: start a frame in each empty place, give the running ones the new data.
function ownFrames(root, id) {
  for (const [host, f] of ownLive) if (!host.isConnected || f.id !== id) f.stop();
  root.querySelectorAll('[data-own-again]').forEach(b => { b.onclick = () => { ownFailed.delete(ownKey(id, b.dataset.ownAgain)); paintAddon(id); }; });
  if (snapshot) return;
  root.querySelectorAll('[data-own-file]').forEach(host => {
    const file = host.dataset.ownFile, live = ownLive.get(host);
    if (live) { live.update(); return; }
    if (ownFailed.has(ownKey(id, file))) { if (!host.childNodes.length) host.append(ownFailedCard(id, file, 'This piece did not open.')); return; }
    if (ownNote(ownKey(id, file), false)) { ownFailed.add(ownKey(id, file)); paintAddon(id); return; }
    host.replaceChildren();
    ownMount(host, id, file);
  });
}
function ownMount(host, id, file) {
  const frame = document.createElement('iframe'), label = addonLabel(addons().find(a => a.name === id));
  frame.setAttribute('sandbox', 'allow-scripts');
  frame.setAttribute('allow', '');
  frame.setAttribute('referrerpolicy', 'no-referrer');
  frame.title = label + ': page designed in your workspace';
  frame.className = 'vb-frame';
  let ready = false, n = 0, sent = '', timer = 0, second = 0, count = 0, safeAt = 0, openAt = 0, loads = 0;
  const leave = () => ownNote(ownKey(id, file), false);
  const end = () => { leave(); window.removeEventListener('pagehide', leave); clearTimeout(timer); window.removeEventListener('message', onMessage); ownLive.delete(host); mounts.delete(host); };
  const fail = () => { end(); ownFailed.add(ownKey(id, file)); host.replaceChildren(); if (shownAddon() === id) paintAddon(id); };
  // the wait counts only while the page is looked at: a hidden tab slows every frame down
  const wait = () => { clearTimeout(timer); timer = setTimeout(() => { if (!host.isConnected) end(); else if (document.visibilityState === 'hidden') wait(); else fail(); }, OWN_WAIT); };
  const update = again => {
    if (!ready || !frame.contentWindow) return;
    const view = addonViews[id]?.view, css = getComputedStyle(document.documentElement);
    if (!view) return;
    const text = JSON.stringify(view.data || {});
    if (text === sent && !again) return;
    sent = text; n += 1;
    frame.contentWindow.postMessage({orch:'data', n, name:label, at:view.generated_at, data:view.data || {},
      colours:Object.fromEntries(Object.entries(OWN_COLOURS).map(([k, v]) => [k, css.getPropertyValue(v).trim()]))}, '*');
    wait();
  };
  function onMessage(ev) {
    if (ev.source !== frame.contentWindow || ev.origin !== 'null') return;
    const now = Date.now();
    if (now - second > 1000) { second = now; count = 0; }
    if (++count > OWN_PER_SEC) return;
    const m = ownCheck(ev.data);
    if (!m) return;
    if (m.kind === 'ready') { ready = true; update(true); }
    else if (m.kind === 'error') fail();
    else if (m.kind === 'shown') { if (m.n === n) { clearTimeout(timer); leave(); } }
    else if (m.kind === 'height') frame.style.height = m.px + 'px';
    else ownAct(m, now);
  }
  function ownAct(m, now) {
    // another action still runs: drop it, else its question would open later, past these checks
    if (shownAddon() !== id || document.visibilityState === 'hidden' || locks.has('addon-act')) return;
    if (document.querySelector('dialog[open]')) { openAt = now; return; }   // one question at a time
    if (navigator.userActivation?.isActive === false) return;
    const b = ownButton(OrchBlocks.viewButtons(addonViews[id]?.view?.blocks), m);
    if (!b) return;
    const ask = ownQuestion(b);
    if (ask && now - openAt < OWN_ASK_GAP) return;
    if (!ask) { if (now - safeAt < OWN_SAFE_GAP) return; safeAt = now; }
    const control = h('button', {type:'button'});
    Object.assign(control.dataset, {verb:b.verb, target:b.target, label:b.label, say:'1'});
    if (ask) {
      control.dataset.confirm = ask.title;
      if (ask.lines) { control.dataset.confirmLines = array(ask.lines).join('\n'); control.dataset.keep = ask.keep || 'Keep it'; }
    }
    // the view may have changed while the question was open: only what the person read is done
    const read = JSON.stringify(b), still = () => JSON.stringify(ownButton(OrchBlocks.viewButtons(addonViews[id]?.view?.blocks), m)) === read;
    addonAct(control, still);
    const d = document.querySelector('dialog[open]');
    if (d) d.addEventListener('close', () => { openAt = Date.now(); }, {once:true});
  }
  // the one load is ours; a second one means the page moved itself somewhere else: it gets nothing more
  frame.addEventListener('load', () => { if (++loads > 1) fail(); });
  window.addEventListener('message', onMessage);
  window.addEventListener('pagehide', leave);
  ownNote(ownKey(id, file), true);
  frame.src = '/api/own-page/' + encodeURIComponent(id) + '/' + encodeURIComponent(file);
  host.append(frame);
  const live = {id, update:() => update(false), stop:end};
  ownLive.set(host, live);
  mounts.set(host, {destroy:end});   // a redraw leaves this place alone (app.js sync)
  wait();
}
if (typeof module !== 'undefined') module.exports = {ownCheck, ownQuestion, ownButton};
