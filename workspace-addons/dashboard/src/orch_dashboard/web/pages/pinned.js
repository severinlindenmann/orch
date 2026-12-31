'use strict';
// ORCH-6227 (owner picked D4, 26 Dec): the tickets the person follows. A pin is a field of the ticket (`pinned`); it
// changes nothing about how the ticket runs or who accepts its result. Home shows what is new on them (pinnedHome), the
// Pinned tab of Tickets holds all of them, also the closed ones, until they are unpinned (pinnedPage); a click on a row
// opens the ticket's story. `pin_seen` is when the person last looked at it (ticketpins.py): "New" is what helpers did
// after that. Not the pins of the live page (livepinned.js, sessions).
const PINNED_HOME = 5, PINNED_QUIET = 3, PINNED_EVENTS = 8, PINNED_LINKS = 6;
const pinnedOpen = new Map();   // the open rows: ticket id -> when it had been looked at before (the story's line)
const pinnedLooked = new Map(); // looked at in this browser, until the server's own time says so too
// functions, not consts: earlier pages ask for them with typeof, and a const would start one more bundle (server.py)
function pinnedList() { return array(state?.tickets).filter(t => t && t.pinned === true); }
const pinnedClosed = t => ['done', 'dropped'].includes(t.status);
const pinnedSeenAt = t => Math.max(timeOf(t.pin_seen) ?? 0, pinnedLooked.get(t.id) ?? 0);
function pinnedIcon() { return h('span', {className:'pin-mark', title:'Pinned'}, iconEl('pinned'), h('span', {className:'sr-only'}, 'Pinned')); }

// What happened on the ticket, newest first, in the words of its Conversation. `mine`: the person did it, so it is no news.
// A helper's line leaves out who wrote it: on a ticket a person follows it is always the helper.
function pinnedWords(t, x) {
  const v = x.view, e = x.entry;
  return x.kind === 'event' && !isPerson(e) && e.chat_message !== true && v && !v.sentence && v.line ? capitalise(clean(v.line)) : convLine(t, x);
}
function pinnedEvents(t) {
  return conversationList(t).filter(x => x.kind !== 'asked' && x.at != null && !/^(Pinned|Unpinned)$/.test(String(x.entry?.text || '')))
    .map(x => ({at:x.at, text:pinnedWords(t, x), mine:x.kind === 'answer' || x.kind === 'attached' || (!!x.entry && isPerson(x.entry))}))
    .filter(e => e.text).reverse();
}
const pinnedNews = (t, events = pinnedEvents(t)) => events.filter(e => !e.mine && e.at > pinnedSeenAt(t));
function pinnedState(t) {
  const H = window.DashHelpers, lane = H.laneOf(t, shown(t).status, questions(t).length > 0);
  const word = H.LANES.find(([id]) => id === lane)?.[1] || 'Backlog';
  return {lane, word, tone:({waiting:'attn', review:'attn', active:'info', done:'ok'})[lane] || '', dot:({waiting:'needs', review:'needs', active:'working', done:'ok'})[lane] || 'idle',
    icon:({waiting:'comment', review:'comment', active:'play', blocked:'clock', done:'check', dropped:'x', superseded:'x'})[lane] || 'clock'};
}
const pinnedClosedAt = t => t.status === 'done' ? window.DashHelpers.doneAt(t) : ticketMovedBy(t, 'dropped')?.at || t.updated_at || '';
const pinnedDay = at => { const d = at ? ticketHistoryDay(at) : ''; return ['Today', 'Yesterday'].includes(d) ? d.toLowerCase() : d; };
const pinnedClosedWord = t => [pinnedState(t).word, pinnedDay(pinnedClosedAt(t))].filter(Boolean).join(' ');
// What came out of a closed ticket in one sentence: what changed, else its last summary.
function pinnedResult(t) {
  const said = outcomeOf(t).changed || clean(t.summary || '');
  return said || (t.status === 'done' ? 'Done. No result was written down.' : 'Closed without a result.');
}
// What an open ticket does now, or what it waits for.
function pinnedNow(t) {
  const H = window.DashHelpers, {lane} = pinnedState(t), q = questions(t)[0];
  if (q) return 'Waits for your answer: ' + cutLine(H.questionWords(q.text), 140);
  if (lane === 'waiting') return 'The helper needs you.';
  if (lane === 'review') return 'The result is ready for you to check.';
  if (lane === 'active') {
    const step = H.stepOf(state?.counts, t), task = step ? array(t.checklist).filter(Boolean)[step.n - 1] : null;
    return task?.text ? 'Working on: ' + cutLine(taskTitle(task), 140) : 'A helper works on it.';
  }
  if (lane === 'blocked') return H.waitWords(t, tickets(), localStamp, state?.starts_waits) || 'It waits.';
  return H.changesAsked(t) ? 'Changes asked, not started yet.' : ticketIsPaused(t) ? 'Paused.' : ticketHelperStopped(t) ? 'The helper stopped before it was finished.' : 'Not started yet.';
}
const pinnedSteps = t => { const p = window.DashHelpers.progressOf(state?.counts, t); return p.total ? p : null; };
const pinnedStepsWords = p => p.finished + ' of ' + p.total + ' done';

// ---- pin, unpin and what was seen ----
const pinnedBusy = new Set();
function pinTicket(id, on, undoing = false) {
  const t = ticketOf(id);
  if (!t || snapshot || pinnedBusy.has(id) || changeUnavailable() || (t.pinned === true) === on) return Promise.resolve();
  pinnedBusy.add(id);
  const set = value => { state.tickets = state.tickets.map(x => x.id === id ? {...x, pinned:value || undefined} : x); };
  set(on); render();
  const toast = window.orch.toast(undoing ? (on ? 'Pinned again' : 'Unpinned') : on ? 'Pinned. It stays on Home and in Tickets › Pinned, also after it is closed.' : 'Unpinned “' + cutLine(t.title, 60) + '”', 'ok');
  const run = (async () => {
    let result;
    try { result = await actRetry('ticket.edit', () => ({ticket:id, pinned:on, if_revision:(ticketOf(id) || t).revision}), () => !!ticketOf(id)); }
    catch (err) { result = {ok:false, status:0, text:String(err?.message || err)}; }
    pinnedBusy.delete(id);
    if (!result.ok) { set(!on); toast?.remove?.(); window.orch.toast(changeError(result), 'error'); }
    render();
  })();
  if (!undoing && toast?.querySelector) {
    const undo = h('button', {type:'button', className:'btn ghost sm', 'data-action':'undo-pin'}, 'Undo');
    undo.addEventListener('click', async () => { toast.remove(); await run; pinTicket(id, !on, true); });
    toastAction(toast, undo);
  }
  return run;
}
// The person looked at these tickets: nothing on them is new any more. The time kept is the newest line they were shown,
// so what a helper does meanwhile still counts as new.
function pinnedSee(list) {
  const seen = {};
  if (snapshot) return Promise.resolve(false);
  for (const t of list) {
    const at = pinnedNews(t)[0]?.at;
    if (at == null) continue;
    seen[t.id] = new Date(at).toISOString(); pinnedLooked.set(t.id, at);
  }
  const ids = Object.keys(seen);
  if (!ids.length) return Promise.resolve(false);
  return act('ticket.seen', {...(ids.length === 1 ? {ticket:ids[0]} : {}), seen}).then(r => {
    if (!r.ok) for (const id of ids) pinnedLooked.delete(id);
    return r.ok;
  });
}
const PIN_GOT = 'Take it off Home. It stays in Tickets › Pinned.';
async function pinnedGotIt(t) {
  const was = t.pin_seen || null, ok = pinnedSee([t]);
  render();
  if (!await ok) { window.orch.toast('That was not saved. Try again.', 'error'); render(); return; }
  const toast = window.orch.toast('Off Home. It stays in Tickets › Pinned.', 'ok');
  const undo = h('button', {type:'button', className:'btn ghost sm', 'data-action':'undo-seen'}, 'Undo');
  undo.addEventListener('click', async () => { toast.remove(); pinnedLooked.delete(t.id); await act('ticket.seen', {ticket:t.id, seen:{[t.id]:was}, back:true}); render(); });
  if (toast?.querySelector) toastAction(toast, undo);
}

// ---- the ticket page: Pin / Pinned beside Actions ----
function pinnedButton(t) {
  if (snapshot) return null;
  const on = t.pinned === true;
  const b = h('button', {type:'button', className:'btn outline sm pin-button', 'aria-pressed':String(on), 'data-key':'ticket-pin-' + t.id,
    title:on ? 'Unpin: it leaves Home and Tickets › Pinned' : 'Pin: it stays on Home and in Tickets › Pinned, also after it is closed'}, iconEl('pinned'), on ? 'Pinned' : 'Pin');
  b.onclick = () => pinTicket(t.id, !(ticketOf(t.id) || t).pinned);
  return b;
}
// Opening a pinned ticket is looking at it. Asked by the page after each draw; it sends only when something is new.
function pinnedOpened(t) {
  if (t?.pinned !== true || snapshot || pinnedBusy.has('seen-' + t.id) || (typeof document === 'object' && document.visibilityState === 'hidden')) return;
  const row = pinnedList().find(x => x.id === t.id);
  if (!row || !pinnedNews(row).length) return;
  pinnedBusy.add('seen-' + t.id);
  pinnedSee([row]).finally(() => setTimeout(() => pinnedBusy.delete('seen-' + t.id), 5000));  // a failed save is not asked again at once
}

// ---- Home: what is new on the pinned tickets ----
// `above`: the tickets Home already shows as a row over this card (Needs you, Blocked now); they are not said twice.
// Closed ones nobody looked at come first, then open ones with news, newest first. The quiet ones are one line.
function pinnedHome(above = new Set()) {
  const all = pinnedList();
  if (!all.length) return null;
  const rows = all.filter(t => !above.has(t.id)).map(t => ({t, news:pinnedNews(t)[0] || null, asks:!pinnedClosed(t) && pinnedState(t).tone === 'attn'}));
  const order = r => pinnedClosed(r.t) ? 0 : r.asks ? 1 : 2;
  const fresh = rows.filter(r => r.news || r.asks).sort((a, b) => order(a) - order(b) || (b.news?.at || 0) - (a.news?.at || 0));
  const shownRows = fresh.slice(0, PINNED_HOME), more = fresh.length - shownRows.length;
  const quiet = rows.filter(r => !fresh.includes(r) && !pinnedClosed(r.t));
  const names = quiet.slice(0, PINNED_QUIET).map(r => clean(r.t.title)).join(' · ') + (quiet.length > PINNED_QUIET ? ' and ' + (quiet.length - PINNED_QUIET) + ' more' : '');
  return h('section', {className:'card home-card', 'data-key':'pinned-card', 'aria-labelledby':'pinned-h'},
    h('header', {className:'card-h pin-card-h'}, h('span', {className:'pin-mark', 'aria-hidden':'true'}, iconEl('pinned')), h('h2', {id:'pinned-h'}, 'Pinned'),
      fresh.length ? h('span', {className:'meta'}, 'new since you last looked') : null, h('span', {className:'grow'}),
      h('a', {className:'btn ghost sm', href:'#tickets?shelf=pinned', 'data-key':'pinned-all'}, 'All ' + all.length + ' pinned →')),
    shownRows.length ? shownRows.map(pinnedHomeRow) : h('div', {className:'card-row muted', 'data-key':'pinned-none'}, 'Nothing new on your pinned tickets.'),
    more > 0 ? h('a', {className:'pin-quiet', href:'#tickets?shelf=pinned', 'data-key':'pinned-more'}, more + ' more with news →') : null,
    quiet.length ? h('a', {className:'pin-quiet', href:'#tickets?shelf=pinned', 'data-key':'pinned-quiet'}, h('span', {className:'meta'}, quiet.length + ' quiet, nothing new:'), ' ' + names + ' →') : null);
}
function pinnedHomeRow({t, news, asks}) {
  const s = pinnedState(t), closed = pinnedClosed(t), p = closed ? null : pinnedSteps(t);
  const words = closed ? pinnedResult(t) : asks ? pinnedNow(t) : news.text;
  const got = closed && !snapshot ? h('button', {type:'button', className:'btn ghost sm', title:PIN_GOT, 'aria-label':'Got it. ' + PIN_GOT, 'data-key':'pinned-got-' + t.id}, 'Got it') : null;
  if (got) got.onclick = () => pinnedGotIt(pinnedList().find(x => x.id === t.id) || t);
  return h('div', {className:'short-row short-wrap', 'data-key':'pinned-row-' + t.id},
    h('span', {className:'short-ic', 'data-tone':s.tone || null, 'aria-hidden':'true'}, iconEl(s.icon)),
    h('span', {className:'grow'}, h('a', {className:'short-title', href:ticketOpenHref(t), title:words}, words),
      h('span', {className:'short-fact wrap'}, clean(t.title) + ' · ' + (closed ? pinnedClosedWord(t) : [s.word, p ? pinnedStepsWords(p) : ''].filter(Boolean).join(' · ')))),
    h('span', {className:'short-side'}, news ? h('time', {className:'meta', datetime:new Date(news.at).toISOString()}, localStamp(new Date(news.at).toISOString())) : null, got));
}

// ---- Tickets > Pinned: every pinned ticket, one thin line each; a click opens its story ----
const PINNED_RANK = ['waiting', 'review', 'active', 'blocked', 'ready', 'open'];
function pinnedPage() {
  const all = pinnedList();
  if (!all.length) return window.UI.pageEmpty({title:'Nothing pinned', dataKey:'pinned-empty', step:snapshot || typeof newButton !== 'function' ? null : newButton(),
    text:'Pin a ticket you want to follow closely: when you make it, or with Pin on the ticket itself. It stays in this tab, with what is happening and, once it is closed, what came out of it.'});
  const rank = t => { const i = PINNED_RANK.indexOf(pinnedState(t).lane); return i < 0 ? PINNED_RANK.length : i; };
  const open = all.filter(t => !pinnedClosed(t)).sort((a, b) => rank(a) - rank(b) || (Date.parse(b.updated_at) || 0) - (Date.parse(a.updated_at) || 0));
  const closed = all.filter(pinnedClosed).sort((a, b) => (Date.parse(pinnedClosedAt(b)) || 0) - (Date.parse(pinnedClosedAt(a)) || 0));
  const fresh = snapshot ? [] : all.filter(t => pinnedNews(t).length);
  const seenAll = fresh.length ? h('button', {type:'button', className:'btn ghost sm', 'data-key':'pinned-seen-all'}, 'Mark all as seen') : null;
  if (seenAll) seenAll.onclick = async () => { const ok = pinnedSee(pinnedList()); render(); if (!await ok) window.orch.toast('That was not saved. Try again.', 'error'); render(); };
  return h('section', {className:'card pin-table', 'aria-label':'Pinned tickets', 'data-key':'pinned-table'},
    h('div', {className:'pin-group'}, h('h2', {}, 'Open · ' + open.length), seenAll),
    open.length ? open.map(pinnedRow) : h('div', {className:'card-row muted'}, 'No open ticket is pinned.'),
    closed.length ? [h('div', {className:'pin-group'}, h('h2', {}, 'Closed · ' + closed.length)), closed.map(pinnedRow)] : null);
}
function pinnedRow(t) {
  const s = pinnedState(t), closed = pinnedClosed(t), isOpen = pinnedOpen.has(t.id), events = pinnedEvents(t), news = snapshot ? null : pinnedNews(t, events)[0], p = closed ? null : pinnedSteps(t);
  const said = closed ? pinnedResult(t) : news && s.tone !== 'attn' ? news.text : pinnedNow(t), id = 'pinned-story-' + t.id;
  const unpin = snapshot ? h('span', {className:'pin-mark'}, iconEl('pinned')) : h('button', {type:'button', className:'btn ghost icon sm pin-off', title:'Unpin', 'aria-label':'Unpin ' + clean(t.title), 'data-key':'pinned-off-' + t.id}, iconEl('pinned'));
  if (!snapshot) unpin.onclick = () => pinTicket(t.id, false);
  const line = h('button', {type:'button', className:'pin-line', 'aria-expanded':String(isOpen), 'aria-controls':id, 'data-key':'pinned-line-' + t.id},
    h('span', {className:'pin-title'}, clean(t.title)),
    h('span', {className:'pin-say' + (closed ? ' pin-result' : ''), title:isOpen ? null : said}, isOpen ? null : [news ? [h('b', {className:'pin-new'}, 'New'), ' '] : null, said]),  // an open row says it in its story
    p ? h('span', {className:'pin-steps', role:'img', title:pinnedStepsWords(p), 'aria-label':pinnedStepsWords(p)}, pinnedBar(p), h('span', {className:'meta', 'aria-hidden':'true'}, p.finished + '/' + p.total)) : h('span', {className:'pin-steps'}),
    h('span', {className:'pin-state'}, h('span', {className:'dot ' + s.dot, 'aria-hidden':'true'}), closed ? pinnedClosedWord(t) : s.word),
    h('span', {className:'chev', 'aria-hidden':'true'}));
  line.onclick = () => {
    const row = pinnedList().find(x => x.id === t.id) || t;
    if (pinnedOpen.has(t.id)) pinnedOpen.delete(t.id);
    else { pinnedOpen.set(t.id, pinnedSeenAt(row)); pinnedSee([row]); }  // opening a row is looking at it; its line stays while it is open
    render();
  };
  return h('div', {className:'pin-item', 'data-key':'pinned-item-' + t.id, 'data-open':isOpen ? 'yes' : null},
    h('div', {className:'pin-row'}, unpin, line), h('div', {id, hidden:!isOpen, 'data-key':id}, isOpen ? pinnedStory(t, events, pinnedOpen.get(t.id)) : null));
}
// More than a dozen tasks do not fit as pieces: one plain bar then.
function pinnedBar(p) {
  if (p.total > 12) {
    const bar = h('span', {});
    bar.style?.setProperty?.('--value', Math.round(p.finished / p.total * 100) + '%');
    return h('span', {className:'progress', 'aria-hidden':'true'}, bar);
  }
  return h('span', {className:'progress-steps', 'aria-hidden':'true'}, Array.from({length:p.total}, (_, i) => h('span', {className:i < p.finished ? 'done' : i < p.finished + p.doing ? 'doing' : ''})));
}
// The story of one ticket: what it does now (a closed one: what came out, why and the evidence), its tasks, and what
// happened with the line where the person last looked. `looked` is the time before this row was opened.
function pinnedStory(t, events, looked) {
  const closed = pinnedClosed(t), o = outcomeOf(t), p = pinnedSteps(t), tasks = array(t.checklist).filter(Boolean), doing = window.DashHelpers.stepOf(state?.counts, t)?.n;
  const links = closed ? pinnedLinks(t) : [];
  const fresh = events.filter(e => !e.mine && e.at > (looked || 0)), since = fresh.length ? fresh[fresh.length - 1].at : null;
  const list = events.slice(0, Math.max(PINNED_EVENTS, Math.min(fresh.length, 20))), before = since == null ? list : list.filter(e => e.at < since), after = since == null ? [] : list.filter(e => e.at >= since);
  const event = e => h('li', {className:'pin-event' + (after.includes(e) && !e.mine ? ' is-new' : '')}, h('span', {className:'pin-dot', 'aria-hidden':'true'}),
    h('time', {className:'meta', datetime:new Date(e.at).toISOString()}, localStamp(new Date(e.at).toISOString())), h('p', {}, e.text));
  const events2 = rows => rows.length ? h('ol', {className:'pin-events'}, rows.map(event)) : null;
  const why = (label, value) => value ? [h('dt', {}, label), h('dd', {}, value)] : [];
  return h('div', {className:'pin-story'},
    closed ? [h('h3', {}, 'What came out'), h('dl', {className:'pin-outcome'}, why('What changed', pinnedResult(t)), why('Why', o.why), why('Left out', o.not_included), why('Evidence', links.length ? h('span', {className:'pin-links'}, links) : null))]
      : [h('h3', {}, 'Now'), h('p', {className:'pin-now'}, pinnedNow(t))],
    tasks.length ? [h('h3', {}, 'Tasks ', p ? h('span', {className:'meta'}, pinnedStepsWords(p)) : null),
      h('ol', {className:'pin-tasks'}, tasks.map((c, i) => h('li', {'data-state':c.done || c.wont_do ? (c.wont_do ? 'wont' : 'done') : !closed && t.status === 'active' && doing === i + 1 ? 'doing' : null},
        taskTitle(c), h('span', {className:'sr-only'}, c.wont_do ? ' (won’t do)' : c.done ? ' (done)' : ' (open)'))))] : null,
    list.length ? [h('h3', {}, 'What happened'), events2(after), after.length && looked ? h('p', {className:'pin-looked'}, h('span', {}, 'You last looked ' + localStamp(new Date(looked).toISOString()))) : null, events2(before)] : null,
    h('p', {className:'pin-acts'}, h('a', {className:'btn outline sm', href:ticketOpenHref(t), 'data-key':'pinned-open-' + t.id}, questions(t).length ? 'Open to decide' : t.status === 'review' ? 'Open the result' : 'Open ticket')));
}
// The evidence of a closed ticket as links: pull requests and addresses, then files; the newest of each task.
function pinnedLinks(t) {
  const out = new Map();
  for (const c of array(t.checklist)) for (const ev of array(c?.evidence)) {
    const kind = ev?.type || ev?.kind, ref = String(ev?.ref || '').trim(), file = ev && evidenceFile(t, ev);
    if (file) out.set(ref, {last:true, node:h('a', {href:fileUrl(t.id, 'evidence', file.name), target:'_blank', rel:'noopener'}, titleOf(file))});
    else if (['pr', 'url'].includes(kind) && /^https?:\/\/\S+$/i.test(ref)) {
      const n = /\/pull\/(\d+)(?:[/?#]|$)/.exec(ref)?.[1];
      out.set(ref, {last:false, node:h('a', {href:ref, target:'_blank', rel:'noopener noreferrer'}, clean(ev.title || (n ? 'Pull request #' + n : ref.replace(/^https?:\/\//i, '').slice(0, 60))))});
    }
  }
  const all = [...out.values()].sort((a, b) => a.last - b.last), shownLinks = all.slice(0, PINNED_LINKS).map(x => x.node);
  const line = typeof t.proof?.line === 'string' && t.proof.line ? h('span', {className:'meta'}, t.proof.line) : null;
  if (all.length > PINNED_LINKS) shownLinks.push(h('a', {href:href(t.id)}, 'and ' + (all.length - PINNED_LINKS) + ' more'));
  return [line, ...shownLinks].filter(Boolean);
}
