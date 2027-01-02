'use strict';
// ORCH-6421 (draft R of ORCH-6356): the ticket right after "Create ticket". orch writes title and tasks and chooses
// what fits (orch ticket choices, in the background); this page shows it, counts 10 seconds and starts. The person
// only takes out or adds. The countdown on screen lives in the tab that made the ticket. ORCH-7021: with the tab closed
// or the phone locked the computer starts it (choices.start_away); Wait and an open change are told to the computer
// (setupTell), so it never starts over them. In every other tab it is the normal ticket page with the chosen lines on it.
const SETUP_SECONDS = 10, SETUP_LATE = 40000, SETUP_STORE = 'orch-ticket-setup';
const SETUP_BARE = 'Your helper plans it from your words and asks when something is unclear.';
const setups = new Map();  // ticket id -> {left (ms), waiting, why, starting, more, all, find, made, guess, big}
function setupRemember() {
  try { sessionStorage.setItem(SETUP_STORE, JSON.stringify([...setups.keys()].slice(-5))); } catch (_) { /* no store: a reload shows the normal page */ }
}
try { for (const id of JSON.parse(sessionStorage.getItem(SETUP_STORE) || '[]')) setups.set(String(id), {left:SETUP_SECONDS * 1000, made:Date.now()}); } catch (_) { /* nothing kept */ }
function setupBegin(id) {
  setups.set(id, {left:SETUP_SECONDS * 1000, made:Date.now()});
  setupRemember();
}
function setupLeave(id) { setups.delete(id); setupRemember(); }
const setupChoices = t => t && t.choices && typeof t.choices === 'object' ? t.choices : null;
const setupOn = t => array(setupChoices(t)?.on).filter(c => c && c.id);
// The set-up view is for the ticket this tab made, until its helper starts.
function setupShown(t) {
  if (!setups.has(t.id)) return false;
  if (snapshot || !setupChoices(t) || t.status !== 'open' || array(t.sessions).length || state?.runs?.[t.id]?.running || questions(t).length || t.waiting_on) return false;
  return !(typeof justStarted === 'function' && justStarted(t.id));
}
// Something is open or being typed: the countdown rests, and begins again with 10 seconds.
function setupResting(t, s) {
  if (s.more || s.all || s.guess || saving.has(t.id) || taskEdit.tid === t.id) return true;
  const at = document.activeElement;
  if (at?.closest?.('[data-setup]') && /^(INPUT|TEXTAREA|SELECT)$/.test(at.tagName)) return true;
  return ['title', 'note'].some(f => locks.has('inline-' + f + '-' + t.id));
}
// -> {phase, line, why}. phase: writing | counting | resting | held | waiting | starting
function setupPhase(t, s) {
  const c = setupChoices(t), late = c.state === 'writing' && Date.now() - (s.made || 0) > SETUP_LATE;
  const off = window.DashHelpers.helperStartReason?.(state?.logins) || '';
  if (s.starting) return {phase:'starting', line:'Starting…', why:'Your helper begins with this ticket.'};
  if (s.why) return {phase:'held', line:'Not started', why:s.why};
  if (ticketNoHelperTool()) return {phase:'held', line:'Not started', why:'No helper is set up yet.', stop:true};
  if (off) return {phase:'held', line:'Not started', why:off, stop:true};
  if (c.state === 'writing' && !late) return {phase:'writing', line:'Setting it up…', why:'orch writes the tasks and chooses what fits. You can wait or start now.'};
  if (c.state === 'off') return {phase:'held', line:'Not started', why:clean(c.why || '') || 'It starts when you press Start now.'};
  if (c.unclear) return {phase:'held', line:'Not started', why:'Say a bit more in your words, or press Start now.'};
  if (s.waiting || c.wait === 'person') return {phase:'waiting', line:'Waiting', why:'It starts when you press Start now.'};
  if (setupResting(t, s)) return {phase:'resting', line:'Paused while you change it', why:'Starts ' + SETUP_SECONDS + ' seconds after you are done.'};
  const sec = Math.max(1, Math.ceil(s.left / 1000)), bare = late || c.state === 'rules';  // ORCH-7021: no plan came back: it starts all the same
  return {phase:'counting', line:(bare ? 'No plan came back. Starts in ' : 'All set. Starts in ') + sec + (sec === 1 ? ' second.' : ' seconds.'), why:bare ? SETUP_BARE : setupWho(t, c)};
}
// Who sees something, in one line.
function setupWho(t, c) {
  const on = setupOn(t).filter(x => !x.off);
  if (on.some(x => x.yes)) return 'Nothing goes out before your yes.';
  if (c.why) return clean(c.why);  // only files or a pasted text: the helper plans from them
  const open = array(c.open).length;
  if (open) return open + (open === 1 ? ' thing stays' : ' things stay') + ' open. Your helper asks you later.';
  return 'You can still change everything while it works.';
}
async function setupStart(t) {
  const s = setups.get(t.id);
  if (!s || s.starting) return;
  s.starting = true; s.why = ''; s.more = s.all = false; if (s.guess) guessEnd(t, s, false);
  render();
  const r = await act('run.start', {ticket:t.id});
  if (r.ok) { setupLeave(t.id); render(); return; }
  Object.assign(s, {starting:false, waiting:true, why:clean(r.text || '') || 'The helper did not start. Try again.'});
  render();
}
function setupWait(t) {
  const s = setups.get(t.id);
  if (s) { s.waiting = s.pressed = true; setupTell(t, s, 'person'); render(); }
}
// The computer hears that the ticket waits (person: Wait was pressed, edit: something is open; said again every 30 s,
// for a page that stopped holds nothing) or goes on (off). Not heard: said, and told again after 3 s.
async function setupTell(t, s, hold) {
  const ago = Date.now() - (s.toldAt || 0);
  if (s.telling || ago < (s.deaf ? 3000 : 0) || ((s.told || setupChoices(t)?.wait || 'off') === hold && !(hold === 'edit' && ago > 30000))) return;
  s.telling = true; s.toldAt = Date.now();
  const was = s.told; s.told = hold;
  const r = await act('ticket.choices', {ticket:t.id, hold}, {quiet:true});
  s.telling = false; s.deaf = !r.ok;
  if (r.ok) return;
  s.told = was;
  if (hold === 'person' && !s.untold) { s.untold = true; window.orch.toast('Not saved yet: ' + changeError(r), 'error'); }
}
async function setupDelete(t) {
  const words = String(t.note || t.title || '');
  const r = await act('ticket.patch', {ticket:t.id, data:{status:'dropped'}, if_revision:(ticketOf(t.id) || t).revision});
  if (!r.ok) { window.orch.toast(changeError(r), 'error'); return; }
  setupLeave(t.id);
  ticketDraft = {text:words, pasted:'', done:'', steps:[]};  // New ticket opens with the words, to send again or drop
  window.orch.toast('Ticket deleted', 'ok');
  location.hash = '#new';
}
// ---- what orch chose: one line each, under its task; the same lines on the normal ticket page
const CHOSEN_ICONS = {'way.talk':'chat', 'way.versions':'cards', 'way.table':'table', 'way.second-look':'check', 'way.languages':'globe'};
function chosenIcon(id) {
  const from = String(id).split('.')[0];
  return iconEl(CHOSEN_ICONS[id] || (from === 'skill' ? 'spark' : from === 'way' ? 'check' : addons().find(a => a.name === from)?.dashboard?.icon || 'plus'));
}
const chosenBusy = new Set();
async function chosenSet(t, id, out) {
  const key = t.id + ' ' + id;
  if (chosenBusy.has(key)) return;
  chosenBusy.add(key);
  const r = await act('ticket.choices', {ticket:t.id, id, out});
  chosenBusy.delete(key);
  if (!r.ok) window.orch.toast(changeError(r), 'error');
  render();
}
function chosenLine(t, c) {
  const name = clean(c.name), how = clean(c.how || c.say || c.name), begun = t.status !== 'open';
  const press = c.off ? ticketButton('Undo', 'ghost sm', () => chosenSet(t, c.id, false), {'data-key':'pick-back-' + c.id, 'aria-label':'Undo: use ' + name})
    : begun ? ticketButton('Skip this', 'ghost sm', () => chosenSet(t, c.id, true), {'data-key':'pick-out-' + c.id, 'aria-label':'Skip this: ' + name})
    : ticketButton(iconEl('x'), 'ghost sm icon', () => chosenSet(t, c.id, true), {'data-key':'pick-out-' + c.id, 'aria-label':'Take out: ' + name, title:'Take out'});
  return h('div', {className:'chosen' + (c.off ? ' out' : ''), 'data-key':'pick-' + c.id}, chosenIcon(c.id),
    h('div', {className:'chosen-say'}, h('span', {}, how), c.yes && !c.off ? h('span', {className:'meta'}, clean(c.yes)) : null), press);
}
// Spoken of, not chosen: a helper cannot do it on this ticket until the person adds it.
function chosenShut(t, c) {
  const name = clean(c.name);
  return h('div', {className:'chosen shut', 'data-key':'pick-shut-' + c.id}, chosenIcon(c.id),
    h('div', {className:'chosen-say'}, h('span', {}, name), h('span', {className:'meta'}, 'Your helper leaves this out until you add it.')),
    ticketButton('Add', 'ghost sm', () => chosenSet(t, c.id, false), {'data-key':'pick-add-' + c.id, 'aria-label':'Add: ' + name}));
}
// "More options": everything this workspace can offer, read when it opens.
let chosenAll = null, chosenAsked = false;  // [{id, name, say, yes}] | {error:true} | null while it loads
async function chosenLoad() {
  if (chosenAsked) return;
  chosenAsked = true; chosenAll = null;
  try {
    const res = await fetch('/api/choices', {credentials:'same-origin'});
    chosenAll = res.ok ? await res.json() : {error:true};
  } catch (_) { chosenAll = {error:true}; }
  render();
}
function chosenMore(t, s) {
  const label = s.more ? 'Close options' : '＋ More options';
  const open = ticketButton(label, 'ghost sm', () => { s.more = !s.more; s.find = ''; chosenAsked = false; if (s.more) chosenLoad(); render(); }, {'data-key':'pick-more-' + t.id, 'aria-expanded':String(!!s.more)});
  if (!s.more) return h('div', {'data-key':'pick-more-box'}, open);
  const on = new Set(setupOn(t).filter(c => !c.off).map(c => c.id)), want = String(s.find || '').trim().toLowerCase().split(/\s+/).filter(Boolean);
  const rows = array(Array.isArray(chosenAll) ? chosenAll : []).filter(o => want.every(w => (o.name + ' ' + o.say).toLowerCase().includes(w)));
  const find = h('input', {type:'search', className:'input', placeholder:'Search', 'aria-label':'Search the options', 'data-key':'pick-find-' + t.id});
  find.value = s.find || '';
  find.oninput = () => { s.find = find.value; render(); };
  const body = !chosenAll ? h('p', {className:'meta', role:'status'}, 'Loading the options…')
    : chosenAll.error ? h('p', {className:'meta', role:'alert'}, 'The options could not be read. ', ticketButton('Try again', 'outline sm', () => { chosenAsked = false; chosenLoad(); render(); }, {'data-key':'pick-again'}))
    : rows.length ? h('div', {className:'chosen-opts', role:'group', 'aria-label':'Options'}, rows.map(o => {
      const b = h('button', {type:'button', className:'chosen-opt', 'aria-pressed':String(on.has(o.id)), 'data-key':'pick-opt-' + o.id}, h('span', {className:'opt-ic', 'aria-hidden':'true'}, chosenIcon(o.id)),
        h('span', {className:'opt-words'}, h('strong', {}, clean(o.name)), h('span', {className:'meta'}, clean(o.say)), o.yes ? h('span', {className:'meta'}, clean(o.yes)) : null),
        h('span', {className:'opt-mark', 'aria-hidden':'true'}, iconEl('check')));
      b.onclick = () => chosenSet(t, o.id, on.has(o.id));
      return b;
    })) : h('p', {className:'meta'}, 'Nothing here fits that word. Write it in your words instead: your helper reads them.');
  return h('div', {className:'chosen-more', 'data-key':'pick-more-box'}, h('div', {}, open), find, body);
}
const chosenOpen = new Map();  // ticket id -> {more, find} on the normal ticket page
// The normal ticket page: what was chosen, with Skip this while the helper works. Nothing chosen: no card.
function ticketChosen(t) {
  const on = setupOn(t), have = new Set(on.map(c => c.id)), shut = array(setupChoices(t)?.held).filter(c => c && c.id && !have.has(c.id));
  if (snapshot || !(on.length || shut.length) || ['done', 'dropped', 'review'].includes(t.status)) return null;
  if (!chosenOpen.has(t.id)) chosenOpen.set(t.id, {});
  return h('section', {className:'card stack', 'data-key':'ticket-chosen'}, h('div', {className:'card-h'}, h('h2', {}, 'Chosen for this ticket')),
    h('div', {className:'chosen-list'}, on.map(c => chosenLine(t, c)), shut.map(c => chosenShut(t, c))), chosenMore(t, chosenOpen.get(t.id)));
}
// ---- the page
function setupBar(t, s) {
  const p = setupPhase(t, s), acts = [], key = k => ({'data-key':'setup-' + k});
  const start = ticketButton('Start now', 'primary sm', e => { if (e.detail === 0 && s.made && Date.now() - s.made < 600) return; setupStart(ticketOf(t.id) || t); }, key('start'));
  start.onkeydown = e => { if (e.repeat && (e.key === 'Enter' || e.key === ' ')) e.preventDefault(); };  // the key still held from Create ticket
  if (p.phase !== 'starting' && !p.stop) acts.push(start);
  if (p.stop) acts.push(h('a', {className:'btn primary sm', href:'#settings/helper', ...key('helper')}, 'Set up your helper'));
  if (['writing', 'counting', 'resting'].includes(p.phase) && !s.waiting) acts.push(ticketButton('Wait', 'outline sm', () => setupWait(t), key('wait')));
  if (['held', 'waiting'].includes(p.phase)) acts.push(ticketButton('Full page', 'outline sm', () => { setupLeave(t.id); render(); }, key('full')));
  if (p.phase !== 'starting') acts.push(ticketButton('Delete ticket', 'ghost sm', () => setupDelete(ticketOf(t.id) || t), key('delete')), h('span', {className:'meta'}, 'Uses paid helper time.'));
  const ring = h('span', {className:'setup-ring', 'aria-hidden':'true', 'data-setup-ring':''});
  ring.style?.setProperty?.('--p', String(setupPart(s)));
  const mark = ['writing', 'starting'].includes(p.phase) ? h('span', {className:'spinner', 'aria-hidden':'true'}) : ['counting', 'resting'].includes(p.phase) ? ring : iconEl('pause');
  return h('div', {className:'banner setup-bar', role:'group', 'aria-label':'Start', 'data-phase':p.phase, 'data-key':'setup-bar'},
    h('span', {className:'setup-mark'}, mark),
    h('div', {className:'setup-say'}, h('strong', {className:'setup-line', 'data-setup-line':''}, p.line), h('span', {className:'meta', 'data-key':'setup-why'}, p.why),
      h('span', {className:'sr-only', role:'status', 'data-key':'setup-said'}, p.phase === 'counting' ? (p.why === SETUP_BARE ? 'No plan came back. ' : 'All set. ') + 'It starts in ' + SETUP_SECONDS + ' seconds. Escape makes it wait.' : p.line + ' ' + p.why)),
    h('div', {className:'setup-acts'}, acts));
}
const setupPart = s => Math.round(100 - s.left / (SETUP_SECONDS * 10));
// What orch assumed or does not know: one line, the rest behind "+N more". A press changes it in place; what the person
// writes counts as their words (orch ticket choices --change), and the countdown begins again.
const guessKey = id => 'setup-guess-in-' + id;
function setupGuess(t, s, c) {
  const rows = [...array(c.said).map(x => ['You said: ', x.text, x.about === 'open' ? x.was : '']), ...array(c.assumed).map(x => ['Assumed: ', x]), ...array(c.open).map(x => ['Not known: ', x, '', true])].filter(r => r[1]);
  if (!rows.length) return null;
  if (s.guess && !rows.some(r => r[1] === s.guess.was)) guessEnd(t, s, false);  // that line is gone meanwhile
  const line = ([k, x, about, blank]) => {
    if (s.guess?.was === x) return guessBox(t, s, k, x, blank);
    const b = ticketButton(clean(x), 'ghost xs setup-guess-val' + (blank ? ' blank' : ''), () => guessStart(t, s, x, blank), {'data-key':'setup-guess-' + x, 'aria-label':(blank ? 'Fill in: ' : 'Change: ') + clean(x)});
    return h('p', {'data-key':'setup-guess-row-' + x}, h('strong', {}, k), about ? clean(about) + ': ' : null, b);
  };
  const more = rows.length > 1 ? ticketButton(s.all ? 'Show less' : '+' + (rows.length - 1) + ' more', 'ghost xs', () => { s.all = !s.all; render(); }, {'data-key':'setup-guess-more', 'aria-expanded':String(!!s.all)}) : null;
  const shown = s.all ? rows : rows.filter((r, i) => i === 0 || r[1] === s.guess?.was);
  return h('div', {className:'setup-guess' + (s.all || s.guess ? ' all' : ''), 'data-key':'setup-guess'}, shown.map(line), more ? h('div', {}, more) : null);
}
function guessStart(t, s, was, blank) {
  s.guess = {was, value:blank ? '' : was, busy:false};
  render();
  const box = document.querySelector('[data-key="' + guessKey(t.id) + '"]');
  if (box) { box.focus(); box.select?.(); }
}
function guessEnd(t, s, draw = true) { s.guess = null; locks.delete(guessKey(t.id)); if (draw) render(); }
async function guessSave(t, s) {
  const g = s.guess, to = String(g?.value || '').trim();
  if (!g || g.busy) return;
  if (!to || to === g.was) { guessEnd(t, s); return; }
  g.busy = true; render();
  const r = await act('ticket.choices', {ticket:t.id, was:g.was, to});
  if (!r.ok) { g.busy = false; window.orch.toast(changeError(r), 'error'); render(); return; }
  if (s.guess === g) guessEnd(t, s);
}
function guessBox(t, s, k, was, blank) {
  const g = s.guess, key = guessKey(t.id), label = (blank ? 'Fill in: ' : 'What is right instead of: ') + clean(was);
  const box = h('input', {type:'text', className:'input', maxlength:'200', 'data-key':key, 'aria-label':label, placeholder:blank ? 'Leave it empty: your helper asks you later' : 'What is right'});
  box.value = g.value; box.disabled = g.busy;
  box.addEventListener('input', () => { g.value = box.value; });
  box.addEventListener('focusin', () => locks.add(key));
  box.addEventListener('keydown', e => {
    if (e.key === 'Enter') { e.preventDefault(); guessSave(t, s); }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); guessEnd(t, s); }
  });
  return h('div', {className:'setup-guess-edit', 'data-key':'setup-guess-edit'}, h('strong', {}, k), blank ? h('span', {}, clean(was)) : null, box,
    ticketButton('Save', 'outline sm', () => guessSave(t, s), {'data-key':'setup-guess-save'}), ticketButton('Cancel', 'ghost sm', () => guessEnd(t, s), {'data-key':'setup-guess-cancel'}));
}
function setupTasks(t, c) {
  const list = array(t.checklist), on = setupOn(t);
  if (c.state === 'writing') return h('ol', {className:'setup-tasks', 'aria-hidden':'true', 'data-key':'setup-tasks'}, [1, 2, 3].map(i => h('li', {className:'setup-task', 'data-key':'setup-wait-' + i}, window.UI.statusIcon('todo'), h('div', {className:'skeleton setup-wait'}))));
  const under = id => on.filter(x => x.task === id), ids = new Set(list.map(x => x.id));
  const rows = list.map(task => {
    const words = clean(task.text), edit = taskEdit.tid === t.id && taskEdit.cid === task.id;
    const text = edit ? taskEditBox(t, task) : h('button', {type:'button', className:'task-title task-title-btn', 'aria-label':words + '. Change the text', 'data-key':'task-title-' + task.id}, words);
    if (!edit) text.onclick = () => taskEditStart(t.id, task.id, 'text');
    return h('li', {className:'setup-task', 'data-key':'setup-task-' + task.id}, window.UI.statusIcon('todo'), text, under(task.id).map(x => chosenLine(t, x)));
  });
  const rest = on.filter(x => !ids.has(x.task));
  return [rows.length ? h('ol', {className:'setup-tasks', 'data-key':'setup-tasks'}, rows) : h('p', {className:'meta', 'data-key':'setup-no-tasks'}, 'No tasks yet. Your helper plans them from your words.'),
    rest.length ? h('div', {className:'chosen-list', 'data-key':'setup-rest'}, rest.map(x => chosenLine(t, x))) : null];
}
function setupPage(t) {
  const s = setups.get(t.id), c = setupChoices(t), have = new Set(setupOn(t).map(x => x.id));
  setupTick();
  const also = array(c.maybe).filter(m => m && m.id && !have.has(m.id));
  const link = setupOn(t).some(x => !x.off && /\blink\b/i.test(x.yes || ''));
  const pic = c.picture && window.UI?.examplePicture ? window.UI.examplePicture(c.picture, {link}) : null;
  return fragment(h('div', {className:'ticket-page setup', 'data-setup':t.id, 'data-key':'ticket-setup-' + t.id}, setupBar(t, s),
    h('div', {className:'setup-grid' + (pic ? '' : ' solo'), 'data-key':'setup-grid'},
      h('div', {className:'setup-left'},
        h('div', {className:'setup-head'},
          h('div', {className:'t-meta setup-kicker', 'data-key':'setup-kicker'}, window.DashHelpers.keyTag(t, h), h('span', {className:'chip outline'}, 'Not started')),
          h('h1', {}, inlineField(t, 'title')),
          t.note ? h('div', {className:'setup-words'}, h('span', {className:'meta'}, 'Your words'), inlineField(t, 'note')) : null,
          setupGuess(t, s, c), typeof ticketSpaceLine === 'function' ? ticketSpaceLine(t) : null),
        h('section', {className:'card setup-plan', 'aria-label':'Plan', 'aria-busy':String(c.state === 'writing'), 'data-key':'setup-plan'}, setupTasks(t, c),
          also.length ? h('div', {className:'setup-also', 'data-key':'setup-also'}, 'Also possible:', also.map(m => ticketButton(clean(m.name), 'ghost xs', () => chosenSet(t, m.id, false), {'data-key':'setup-may-' + m.id, title:clean(m.how || '')}))) : null,
          c.state === 'writing' ? null : chosenMore(t, s))),
      pic ? h('section', {className:'setup-see' + (s.big ? ' big' : ''), 'data-key':'setup-see'}, h('h2', {}, 'What you get'), h('div', {className:'setup-pic'}, pic),
        ticketButton(s.big ? 'Show it smaller' : 'Show it bigger', 'ghost sm setup-zoom', () => { s.big = !s.big; render(); }, {'data-key':'setup-zoom', 'aria-expanded':String(!!s.big)})) : null)));
}
// One clock for the page on screen: it moves the words and the ring, and starts the ticket at 0.
let setupClock = null, setupLast = 0;
function setupStep(now = Date.now()) {
  const host = document.querySelector('[data-setup]'), id = host?.dataset.setup, s = id && setups.get(id), t = s && ticketOf(id);
  const gone = Math.max(0, Math.min(1000, now - (setupLast || now)));  // a computer that slept never jumps to the start
  setupLast = now;
  if (!t || !setupShown(t)) { clearInterval(setupClock); setupClock = null; setupLast = 0; return; }
  const p = setupPhase(t, s), bar = host.querySelector('.setup-bar');
  const resting = ['writing', 'counting', 'resting'].includes(p.phase) && setupResting(t, s);
  if (s.pressed) setupTell(t, s, 'person');
  else if (['writing', 'counting', 'resting'].includes(p.phase)) setupTell(t, s, resting ? 'edit' : 'off');
  if (p.phase !== 'counting') s.left = SETUP_SECONDS * 1000;
  else s.left -= gone;
  if (p.phase === 'counting' && s.left <= 0) { setupStart(t); return; }
  if (bar?.dataset.phase !== p.phase) { render(); return; }
  if (p.phase !== 'counting') return;
  const line = host.querySelector('[data-setup-line]');
  if (line && line.textContent !== p.line) line.textContent = p.line;
  host.querySelector('[data-setup-ring]')?.style.setProperty('--p', String(setupPart(s)));
}
function setupTick() {
  if (setupClock || typeof setInterval !== 'function') return;
  setupLast = Date.now();
  setupClock = setInterval(setupStep, 200);
}
// Escape = Wait, while nothing is open that Escape closes
if (typeof document === 'object' && document.addEventListener) document.addEventListener('keydown', e => {
  if (e.key !== 'Escape' || e.defaultPrevented || document.querySelector('dialog[open]')) return;
  const id = document.querySelector('[data-setup]')?.dataset.setup, s = id && setups.get(id), t = s && ticketOf(id);
  if (!t || !setupShown(t)) return;
  if (s.more || s.all || s.guess) { s.more = s.all = false; guessEnd(t, s); return; }
  if (['writing', 'counting'].includes(setupPhase(t, s).phase)) setupWait(t);
});
