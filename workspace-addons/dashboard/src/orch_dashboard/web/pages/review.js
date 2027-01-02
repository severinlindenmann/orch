'use strict';
// Review (#review): everything that waits for a decision, one card at a time (the kit's UI.reviewPage), with the
// waiting list beside it on a wide screen and after it on a narrow one. The cards and the decisions come with the
// state (state.review, from `orch review list`); an answer is a plain click (op review.answer).
// Owner's walk of 28 Nov: the card comes first and the list shows five rows at a time (W-036, O-04, O-05), there is no
// Compare (O-06), what the Reviewer did is on Answered (W-036), a card shows its evidence and what a paid click costs
// (W-040, CX-02), and the heading says the menu badge's number (W-003).
const REVIEW_ID = /^core:(?:q:(t_[a-z0-9]{6,16}):(q[0-9]{1,4})|review:(t_[a-z0-9]{6,16}))$/;
// ORCH-524: a Test results card's file as the ticket lists it (its time and size, when known here), so its link names
// its version and the browser keeps the picture; unknown: a plain link that asks again by content hash.
function reviewFileStamp(tid, kind, name) {
  const t = array(state?.tickets).find(x => x?.id === tid);
  if (!t || !window.FileViewer?.stampOf || typeof evidenceFile !== 'function' || typeof allArtifactFiles !== 'function') return '';
  const files = kind === 'evidence' ? array(t.checklist).flatMap(task => array(task.evidence).map(ev => evidenceFile(t, ev)).filter(Boolean)) : allArtifactFiles(t);
  const stamp = window.FileViewer.stampOf(files.find(file => file.name === name));
  return stamp ? '&v=' + encodeURIComponent(stamp) : '';
}
// ORCH-4412 (owner's pick A and draft D on ORCH-4410): the page shows one scope of cards: '' = the main Review (the cards
// of tickets in no Space), a space id = that Space's Review tab (#space/<id>/review). reviewPage sets it at each draw.
let reviewScope = '';
const reviewMine = c => (typeof itemSpace === 'function' ? itemSpace(c) : '') === reviewScope;
const reviewOnPage = () => { const r = typeof route === 'function' ? route() : null; return !!r && (r.kind === 'review' || (r.kind === 'space' && r.tab === 'review')); };
const reviewOwnCards = () => array(state?.review?.cards).filter(reviewMine);
const reviewNeeds = () => needsToday(reviewScope);
// the number this scope's heading says: the main Review's is the menu badge (needsYouTotal), a Space's its tab number
const reviewTotal = () => !reviewScope ? (typeof needsYouTotal === 'function' ? needsYouTotal() || 0 : 0) : typeof needsToday === 'function' ? reviewNeeds().count || 0 : 0;
// ORCH-5059: what really waits. The core says it per card (`waits` {group, holds}: an open step on the asking ticket,
// another ticket that waits on it, or orch's own hold); a card without it (work that stopped, an older core) falls back
// to its kind: a result is a result, a new request can wait, everything else holds up work as before.
const REVIEW_WAITS = {work:'Work waits', result:'Look at the result', can_wait:'Can wait'};
const REVIEW_WAITS_ORDER = Object.keys(REVIEW_WAITS);
function reviewWaitsOf(c) {
  const w = c?.waits;
  if (w && REVIEW_WAITS[w.group]) return {group:w.group, holds:typeof w.holds === 'string' ? w.holds.slice(0, 60) : ''};
  const lane = (window.UI?.review?.laneOf || (x => x?.card_kind?.lane))(c);
  if (lane === 'look' || lane === 'proposed') return {group:'result', holds:''};
  if (c?.new_request) return {group:'can_wait', holds:''};
  return {group:'work', holds:c?.card_kind?.kind === 'stuck' || c?.card?.kind === 'stuck' || c?.kind === 'stuck' ? 'work stopped' : ''};
}
const reviewWaitsRank = c => REVIEW_WAITS_ORDER.indexOf(reviewWaitsOf(c).group);
const reviewWaitsKnown = cards => cards.some(c => c?.waits && REVIEW_WAITS[c.waits.group]);
// what the page lists without a card (a helper that could not start or waits on its screen, work that stopped, a
// question or result with no card) is in the badge's number too: a result is a result, the rest holds up work
function reviewExtraWaits() {
  return reviewExtraRows().map(r => ({waits:{group:r.what === 'result' ? 'result' : 'work', holds:r.what === 'result' ? '' : 'work stopped'}, ticket_key:r.t?.key || ''}));
}
// Every card and row that still waits: one answered a moment ago (its Undo still runs) left the badge and the list, so the
// sentence and the three tiles leave it out too (ORCH-5716).
function reviewStillWaiting() {
  const gone = new Set(array(reviewDeck?.items).filter(it => reviewDeck.answers?.[it.id]).flatMap(it => [it, ...array(it.joint), ...array(it.rows)]).map(x => x?.id));
  return [...reviewCards().filter(c => !gone.has(c.id)), ...reviewExtraWaits()];
}
// {work, result, can_wait}: how many cards of each
function reviewWaitsCount(cards) {
  const n = {work:0, result:0, can_wait:0};
  cards.forEach(c => { n[reviewWaitsOf(c).group] += 1; });
  return n;
}
// the deck and the list go by what waits: Work waits, then results, then what can wait (each in the core's order)
function reviewCards() {
  let all = [...reviewStuckCards(), ...reviewOwnCards().map(reviewPlainCard), ...reviewDraftCards().filter(reviewMine)];
  // the page's own cards (work that stopped, a draft) get the same fact once the core says it, so every list that reads
  // it (also the kit's "All cards" on a phone) has one set of headings
  if (reviewWaitsKnown(all)) all = all.map(c => { if (c?.waits && REVIEW_WAITS[c.waits.group]) return c; const w = reviewWaitsOf(c); return {...c, waits:{...w, name:REVIEW_WAITS[w.group]}}; });
  return all.map((c, i) => [reviewWaitsRank(c), i, c]).sort((a, b) => a[0] - b[0] || a[1] - b[1]).map(x => x[2]);
}
// ORCH-1108 (owner's pick on ORCH-1102): work that stopped (Home's rows: a pull request left open, an idle helper, checks
// that keep failing, a helper waiting for an OK on its screen, a ticket the Reviewer was not sure about) is a card here
// too, first in line as on Home, so THE number and the Waiting cards are the same count. The same rows as needsToday()
// stuck; a ticket the Reviewer was not sure about that waits in Check is its Check card (counted once, as on Home).
// Its buttons are Home's (helperRow): Merge and Remind, or Remind and Start fresh, or none; Open goes to the ticket.
const STUCK_CARD = /^stuck:(.{1,200})$/;
function reviewStuckRows() {
  if (!state || typeof needsToday !== 'function') return [];
  return reviewNeeds().stuck.map(g => g.row).filter(row => !(row.kind === 'reviewer:unsure' && ticketOf(row.ticket)?.status === 'review'));
}
// W-040, CX-02: what a click that starts paid helper work costs, in the card's own words: the ticket's estimate when
// the helper gave one, else the plain truth. Never an invented number.
function reviewCostWords(t) {
  const est = t && typeof t.estimate === 'object' && t.estimate ? t.estimate : {}, D = window.DashHelpers || {}, parts = [];
  if (Number.isInteger(est.minutes) && est.minutes > 0 && D.durationWords) parts.push(D.durationWords(est.minutes * 60));
  if (typeof est.cost === 'number' && est.cost >= 0.005 && D.moneyWords) parts.push(D.moneyWords(est.cost));
  return parts.length ? "this ticket's estimate: about " + parts.join(' · ') : 'cost not known';
}
const REVIEW_SEND_BACK = 'Sends your changes for a helper to work on';
function reviewSendBackWords(t) { return REVIEW_SEND_BACK + ' · ' + reviewCostWords(t) + '.'; }
// W-040: one evidence line on a pull request card: which pull request, its check and merge state, how fresh that is.
function reviewPullNumber(url) { const m = /\/pull\/([0-9]{1,9})(?:[/?#]|$)/.exec(String(url || '')); return m ? ' #' + m[1] : ''; }
function reviewStuckEvidence(row) {
  if (row.kind !== 'helper:unmerged') return '';
  const pull = row.pull || {}, at = typeof pull.checked_at === 'string' && pull.checked_at ? pull.checked_at : '';
  return ['Pull request' + reviewPullNumber(pull.url), 'checks passed, not merged', row.since ? 'passed ' + time(row.since) : '', at ? 'looked at ' + time(at) : ''].filter(Boolean).join(' · ');
}
function reviewStuckLinks(row) {
  const url = String(row.pull?.url || '');
  return row.kind === 'helper:unmerged' && /^https:\/\//.test(url) ? [{label:'Open pull request' + reviewPullNumber(url), url}] : [];
}
function reviewStuckAnswers(row) {
  if (row.kind === 'helper:permission' || row.kind === 'reviewer:unsure') return [];  // the answer is on the ticket page: Open
  if (row.kind === 'helper:unmerged') return [{label:'Merge', picked:'merge'}, {label:state.runs?.[row.ticket]?.running === true ? 'Remind' : 'Start helper', picked:'nudge'}];
  // ORCH-5709: the helper is gone, so there is nobody to remind: Continue starts one where the last left off
  if (row.kind === 'helper:gone') return [{label:'Continue', picked:'start'}, {label:'Start fresh', picked:'fresh'}];
  return [{label:'Remind', picked:'nudge'}, {label:'Start fresh', picked:'fresh'}];
}
// A button pressed on a stuck card does not end the stopped work (Home keeps its row too): the card comes back in
// Waiting with what was done and when, so the number and the cards stay the same count. Kept per page.
const reviewStuckDone = new Map();  // card id -> {word, at, stop}: stop = the stop it was pressed on (a later stop starts clean)
const reviewStuckBusy = new Set();  // card ids whose button is running now: a second press waits for nothing and does nothing
const STUCK_WORDS = {merge:'Merged', nudge:'Message sent', start:'Helper started', fresh:'Helper started fresh'};
const reviewStuckStop = row => [row.kind, row.since || '', row.pull?.head || ''].join('@');
function reviewStuckDoneOf(row) {
  const done = reviewStuckDone.get('stuck:' + row.id);
  return done && done.stop === reviewStuckStop(row) ? done : null;
}
function reviewStuckDigest(row) {
  const done = reviewStuckDoneOf(row);
  return reviewStuckStop(row) + '@' + (done ? done.at : '');
}
function reviewStuckCards() {
  if (snapshot) return [];
  return reviewStuckRows().map(row => {
    const t = ticketOf(row.ticket), id = 'stuck:' + row.id, done = reviewStuckDoneOf(row);
    const title = clean(t?.title || row.title || ''), about = reviewStuckAbout(t), step = reviewStuckStep(t);
    // the card reads: what happened (text), the evidence (why), what the buttons do and cost (hint), the buttons (W-042)
    const why = [reviewStuckEvidence(row), done ? done.word + ' ' + time(new Date(done.at).toISOString()) + '.' : '', step].filter(Boolean).join(' · ');
    const links = reviewStuckLinks(row);
    return {id, ticket:row.ticket, ticket_key:typeof t?.key === 'string' && t.key ? t.key : row.ticket, ticket_title:title,
      key:'stuck', cause:String(row.kind || ''), since:row.since, digest:reviewStuckDigest(row), href:'#ticket/' + encodeURIComponent(row.ticket),
      text:clean(row.text), ...(done ? {done} : {}), ...(about ? {about} : {}), ...(links.length ? {links} : {}),
      card:{kind:'stuck', title:title || clean(row.text), hint:reviewStuckHint(row), ...(why ? {why} : {})}, answers:reviewStuckAnswers(row)};
  });
}
// The context the owner asked for (ORCH-1108 q1, "not enough context what it is about"): the ticket's name as the card's
// title, what was asked in one line (About), the step it stopped on, and what each button does.
function reviewStuckAbout(t) {
  const first = String(t?.description || '').split(/\n/).map(s => s.trim()).find(Boolean) || '';
  const line = clean(first);
  return line.length > 160 ? line.slice(0, 157).replace(/\s+\S*$/, '') + '…' : line;
}
function reviewStuckStep(t) {
  const tasks = array(t?.checklist).filter(task => !task.wont_do);
  if (!tasks.length) return '';
  const done = tasks.filter(task => task.done).length, open = tasks.find(task => !task.done);
  return (open ? 'Stopped at: ' + clean(open.text || open.title || '') + ' · ' : '') + done + ' of ' + tasks.length + (tasks.length === 1 ? ' task done.' : ' tasks done.');
}
function reviewStuckHint(row) {
  if (row.kind === 'helper:permission') return 'Open the ticket to see what the helper asks and answer it there.';
  if (row.kind === 'reviewer:unsure') return 'Open the ticket to review the result yourself.';
  // W-040: a button that starts paid helper work says what it costs (the estimate, or that it is not known)
  const cost = reviewCostWords(typeof ticketOf === 'function' ? ticketOf(row.ticket) : null), running = state.runs?.[row.ticket]?.running === true;
  if (row.kind === 'helper:unmerged') return 'Merge puts the pull request in. ' + (running ? 'Remind asks the helper' : 'Start helper starts paid helper work (' + cost + ') that asks it') + ' to merge or say why it stays open.';
  if (row.kind === 'helper:gone') return 'Continue starts a helper that goes on where the last one left off (' + cost + '). Start fresh starts a new helper from the ticket alone.';
  return 'Remind asks the helper to go on with the next step. Start fresh stops it and starts a new helper on this ticket (' + cost + ').';
}
async function reviewStuckAnswer(id, digest, picked) {
  const m = STUCK_CARD.exec(String(id || '')), row = m && reviewStuckRows().find(r => r.id === m[1]);
  if (!row) return {ok:false, error:{code:'decided', message:'This is not blocked any more.'}};
  // the card as it was shown: a newer commit or a newer stop is a new card, never merged or nudged unseen
  if (digest !== reviewStuckDigest(row)) return {ok:false, error:{code:'changed', message:'This card changed.'}};
  if (reviewStuckBusy.has(id)) return {ok:false, error:{code:'busy', message:'That button is already running.'}};
  reviewStuckBusy.add(id);
  try { return await reviewStuckRun(id, row, picked); } finally { reviewStuckBusy.delete(id); }
}
async function reviewStuckRun(id, row, picked) {
  const pull = row.pull || {}, running = state.runs?.[row.ticket]?.running === true;
  const done = () => reviewStuckDone.set(id, {word:STUCK_WORDS[picked === 'nudge' && !running ? 'start' : picked], at:Date.now(), stop:reviewStuckStop(row)});
  // the start Take over sent (another session held the ticket, ORCH-5518): the card says it like any other start
  const took = res => { if (res.ok) { done(); render(); } else window.orch.toast(changeError(res), 'error'); };
  const r = !reviewStuckAnswers(row).some(a => a.picked === picked) ? null  // only a button this card shows
    : picked === 'merge' && row.kind === 'helper:unmerged' ? await act('pull.merge', {ticket:row.ticket, url:pull.url, head:pull.head})
    : picked === 'nudge' && reviewStuckAnswers(row).length ? await nudgeHelper(row.ticket, row.kind === 'helper:unmerged' ? MERGE_ASK : NUDGE, took)
    : picked === 'start' && row.kind === 'helper:gone' ? await startDirect({ticket:row.ticket}, took)
    : picked === 'fresh' && row.kind !== 'helper:unmerged' && reviewStuckAnswers(row).length ? await restartFresh(row.ticket, took)
    : null;
  if (!r) return {ok:false, error:{code:'refused', message:'That button is not on this card.'}};
  if (!r.ok) return {ok:false, error:{code:'error', message:String(r.text || 'It did not work. Try again.').slice(0, 300)}};
  done();
  return {ok:true};
}
const REVIEW_DRAFT_ID = /^factory:draft:(t_[a-z0-9]{6,16}):v[0-9]{1,6}$/;
// A Factory draft ready for Plan the run (ORCH-479) is a card too, with the Factory page's verbs: Read draft (the link),
// Plan the run (the approve button) and Ask for changes (the "no" button: the Comment sheet, your words go to the agent).
function reviewDraftCards() {
  const rows = typeof needsList === 'function' ? window.DashHelpers.factoryDrafts(needsList()) : [];
  return rows.filter(r => REVIEW_DRAFT_ID.test(r.id)).map(r => {
    const t = ticketOf(r.ticket), link = location.origin + location.pathname + (typeof factoryOrderHref === 'function' ? factoryOrderHref(r.ticket, 'draft') : '#ticket/' + r.ticket);
    return {id:r.id, ticket:r.ticket, key:'review', ticket_key:t && typeof t.key === 'string' ? t.key : r.ticket, ticket_title:t ? clean(t.title) : clean(r.title),
      since:r.since, digest:'', group:'Factory', text:'Read the draft, then plan the run or ask for changes.',
      links:[{label:'Read draft', url:link}],
      card:{kind:'draft', title:clean(r.title), ok_label:'Plan the run', no_label:'Ask for changes', no_words:true,
        then:'Your helper plans the whole run; the proposal comes here for your Start.'}};
  });
}
// A Factory proposal reads like Home's card (ORCH-183): its title as the question, the goal and the time in two short
// lines, not the whole frozen proposal (that stays on the ticket). Any other card is left as it is.
// W-040 / CX-02: a result to review shows its pull request (state and Open) and says that Keep working is paid helper work.
function reviewCheckCard(c) {
  if (c?.card?.kind !== 'check' || typeof c.ticket !== 'string') return c;
  const t = typeof ticketOf === 'function' ? ticketOf(c.ticket) : null, have = new Set(array(c.links).map(l => l && l.url));
  const pulls = array(t?.refs).filter(r => r && typeof r.url === 'string' && /^https:\/\/github\.com\/[^/]+\/[^/]+\/pull\/[0-9]+/.test(r.url) && !have.has(r.url))
    .map(r => ({label:('Pull request' + reviewPullNumber(r.url) + (r.status ? ' · ' + clean(r.status) : '')).slice(0, 60), url:r.url}));
  const links = [...array(c.links), ...pulls].slice(0, 5);
  const card = c.card.hint || c.card.blocked ? c.card : {...c.card, hint:'Keep working: ' + reviewCostWords(t) + '.'};
  return {...c, card, ...(links.length ? {links} : {})};
}
function reviewPlainCard(c) {
  const p = c && typeof c.text === 'string' ? window.DashHelpers?.factoryStart?.(c.text) : null;
  if (!p) return reviewCheckCard(c);
  // Home's own buttons (owner 17 Nov, choice B): Not now, Change it, Start, none filled; each answers with Factory's word.
  const answers = (window.DashHelpers.factoryStartOptions?.(c.options) || []).map(o => ({label:o.label, picked:o.answer}));
  const card = {...(c.card || {}), title:"Start '" + p.title + "'?"};
  if (answers.length) delete card.preview;  // the buttons are the answers: no second list of them on the card
  // Read proposal: the same verb and place as on the Factory page and Home (ORCH-479)
  const links = typeof c.ticket === 'string' && typeof factoryOrderHref === 'function' && /^t_[a-z0-9]{6,16}$/.test(c.ticket)
    ? [{label:'Read proposal', url:location.origin + location.pathname + factoryOrderHref(c.ticket, 'proposal')}, ...array(c.links)].slice(0, 5) : c.links;
  return {...c, text:p.goal + (p.meta ? '\n' + p.meta : ''), card, ...(links ? {links} : {}), ...(answers.length ? {answers} : {})};
}
function reviewAnswered() { return array(state?.review?.answered).filter(reviewMine); }  // ORCH-4412: this scope's answers
// ORCH-4161 (e2e r12 #15): "You're up to date" only after a good read. The deck gets null (the kit keeps what it
// shows: the loading state, or the cards it has) while the card list is not read yet or could not be read (a busy
// computer times it out: state.review.failed), and for a short while when the badge says things wait but no card
// came yet (the next state brings them). After REVIEW_TRUST_MS the cards are believed, so a count no card stands for
// never keeps the page loading.
const REVIEW_TRUST_MS = 15000;
let reviewOddSince = 0, reviewMain = null;  // reviewMain: the page the deck is mounted in (mountReview)
// A list that keeps failing past that time is said as an error (the kit's Can't reach state), never as up to date.
// ORCH-3780: no ticket at all, finished ones counted too (ticket_counts covers every ticket, state.tickets only the live ones)
function reviewNoTickets() {
  const total = state?.ticket_counts?.total;
  return typeof total === 'number' ? total === 0 : Array.isArray(state?.tickets) && !state.tickets.length;
}

// A snapshot carries no card list: it is never waited for.
function reviewStackReady(cards, total, now) {
  if (snapshot) return true;
  const failed = !state || !state.review || state.review.failed === true;
  if (!failed && (cards.length || !(total > 0))) { reviewOddSince = 0; return true; }
  if (!reviewOddSince) reviewOddSince = now;
  if (now - reviewOddSince < REVIEW_TRUST_MS) return false;
  if (failed) throw Object.assign(new Error('The Review list could not be read.'), {code:'error'});
  return true;
}
function reviewStack() {
  const cards = reviewCards(), total = reviewTotal();
  // the subtitle follows the badge on every look of the deck too, not only when the deck changes
  const sub = reviewMain?.isConnected ? reviewMain.querySelector('[data-key="heading"] p.muted') : null;
  if (sub && sub.textContent !== reviewSubtitle()) sub.textContent = reviewSubtitle();
  return reviewStackReady(cards, total, Date.now()) ? cards : null;
}
// The cards of the stack: work that stopped, every open question (an add-on's own too, e.g. Factory's Start?) and every result to check.
function reviewCount() { return reviewCards().length; }
// W-003 (owner, 28 Nov: menu badge 31, subtitle 27 in one picture): the subtitle reads THE needs-you number
// (needsYouTotal: open questions, results to review and work that stopped), the very number of the Review menu badge,
// the top bar, Home and the live bar (ORCH-63, ORCH-705). It no longer follows the deck's own count.
let reviewWaiting = null;  // the cards waiting in the deck now (null before it is drawn): the list's "N waiting"
function reviewShown() { return (reviewWaiting != null ? reviewWaiting : reviewCount()) + reviewExtraRows().length; }
function reviewSubtitle() {
  const n = typeof needsYouTotal === 'function' || reviewScope ? reviewTotal() : reviewShown(), shown = reviewShown();
  if (!n && !shown) return 'Nothing waits for you.';
  // A card put off on Home ("Later today") is not in the one number, but it is still a card here: the page names
  // that part instead of saying "Nothing waits" above cards (ORCH-420), and never another number than the badge
  if (!n) return 'Nothing new needs you. ' + shown + (shown === 1 ? ' card you put off is still here.' : ' cards you put off are still here.');
  // ORCH-5059: "7 answers get work moving again. 2 results to look at. The other 13 can wait.": counted from what really
  // waits, the numbers of the three tiles (ORCH-5716: a result was called something that can wait). Without that
  // fact on any card the sentence of ORCH-2316 stays.
  const cards = reviewCards();
  if (reviewWaitsKnown(cards)) {
    const {work, result, can_wait:rest} = reviewWaitsCount(reviewStillWaiting());
    if (!work) return n + (n === 1 ? ' thing needs you.' : ' things need you.') + ' Nothing holds up work.';
    return work + (work === 1 ? ' answer gets' : ' answers get') + ' work moving again.' + (result ? ' ' + result + (result === 1 ? ' result' : ' results') + ' to look at.' : '') + (rest === 1 ? ' One other can wait.' : rest ? ' The other ' + rest + ' can wait.' : '');
  }
  // ORCH-2316 (R2 A, draft r2-a): "10 things need you. 2 hold up work now." (the second sentence only when any does)
  const laneOf = window.UI?.review?.laneOf || (c => c?.card_kind?.lane), held = reviewCards().filter(c => laneOf(c) === 'holds_up' && !c.new_request).length;  // E2E r12 #21: a new request holds up nothing yet
  return n + (n === 1 ? ' thing needs you.' : ' things need you.') + (held ? ' ' + held + (held === 1 ? ' holds up work now.' : ' hold up work now.') : '');
}
// The words the "All cards" list shows for an answered card (the same as the deck's own summary).
function reviewWord(answer) {
  const it = answer.item || {}, note = answer.note || {};
  const own = Array.isArray(it.answers) && it.answers.find(x => x.picked === note.picked);
  if (answer.verdict === 'ok' && own) return own.label;
  if (answer.verdict === 'ok' && note.picks && window.UI?.picksWord) return window.UI.picksWord(note.picks, (it.ideas || []).length);  // ORCH-4983
  if (answer.verdict === 'ok' && note.ideas && window.UI?.ideasWord) return window.UI.ideasWord(note.ideas, (it.ideas || []).length);  // ORCH-2186
  if (answer.verdict === 'ok') {
    if (note.picked) return 'Use ' + note.picked;
    const word = it.okLabel || (it.kind === 'check' ? 'Done' : 'Looks good');
    return window.UI?.review?.liveWord ? window.UI.review.liveWord(word, it.cardKind === 'put_live') : word;  // ORCH-4896
  }
  if (answer.verdict === 'no') return it.preview?.type === 'options' ? 'None' : it.kind === 'check' ? 'Keep working' : "Don't do";
  return it.kind === 'check' ? 'Keep working' : 'Sent back';
}
// ORCH-548: Looks good on a Check card waits 6 s for Undo, then its save takes seconds more (3 s in the middle,
// 18 s at worst on a busy workspace). Meanwhile the ticket shows Done on every page, with one line that it is being
// saved (ticket.js); Undo or a refusal reads the whole state again, so the page shows what really is.
const acceptSaving = new Map();  // ticket id -> when Looks good was given
function acceptTicketOf(it) {
  const m = REVIEW_ID.exec(String(it?.id || ''));
  return m && m[3] ? m[3] : null;  // only a Check card (core:review:<ticket>) moves a ticket to Done
}
// W-003 (owner, 28 Nov: "one count everywhere, updated together"): a card answered here leaves the deck at once, but
// its answer is saved a few seconds later (the Undo time), so the menu badge and the heading still counted it. The
// answered card's item is taken out of the state's one count (counts.needs_you.items, what needsToday() adds up) while
// its answer waits or is being saved; Undo or a refusal puts it back. Work that stopped and a Factory draft are not
// answers: they stay counted. ORCH-5656: a result the Reviewer left for the person is its Check card (the core sends
// only that item for the ticket, stopped: reviewer:unsure, counts.py), so its answer takes it out like any result.
const reviewHeld = new Set();  // review card ids answered here whose answer is not in the server's state yet
// ORCH-6431: cards that are decided for sure (the answer was saved, or refused because they were answered elsewhere). A
// state read before that can still come (two answers cross, a slow page build): it never brings such a card back. After
// REVIEW_SETTLED_MS every older copy is gone and the server's word counts again (a question can be opened anew). A card
// with another content (a result sent back that is finished again) is a new one at once.
const REVIEW_SETTLED_MS = 30000;
const reviewSettled = new Map();  // review card id -> {at, digest}
function reviewSettledNow(next) {
  for (const [id, was] of reviewSettled) {
    const anew = was.digest && array(next?.review?.cards).some(c => c?.id === id && c.digest && c.digest !== was.digest);
    if (anew || Date.now() - was.at > REVIEW_SETTLED_MS) reviewSettled.delete(id);
  }
  return reviewSettled;
}
const reviewOut = id => reviewHeld.has(id) || reviewSettled.has(id);
function reviewHeldItem(i) {
  if (!i || typeof i.ticket !== 'string') return false;
  if (i.question) return reviewOut('core:q:' + i.ticket + ':' + i.question);
  return !window.DashHelpers.workStopped(i) && !i.start && reviewOut('core:review:' + i.ticket);
}
function reviewHeldOverlay(next) {
  const items = next?.counts?.needs_you?.items, settled = reviewSettledNow(next);
  // the cards of a held answer stay in the list (Undo brings them back); a settled one leaves it, and Home's rows
  if (settled.size) {
    const left = c => !settled.has(c?.id);
    if (array(next?.review?.cards).some(c => !left(c))) next = {...next, review:{...next.review, cards:next.review.cards.filter(left)}};
    if (array(next?.needs).some(n => !left(n))) next = {...next, needs:next.needs.filter(left)};
  }
  if (!(reviewHeld.size || settled.size) || !Array.isArray(items) || !items.some(reviewHeldItem)) return next;
  return {...next, counts:{...next.counts, needs_you:{...next.counts.needs_you, items:items.filter(i => !reviewHeldItem(i))}}};
}
function reviewHold(it) {
  const id = String(it?.id || '');
  if (snapshot || !REVIEW_ID.test(id) || reviewHeld.has(id)) return;
  reviewHeld.add(id);
  if (state) { state = reviewHeldOverlay(state); render(); }
}
function reviewSettle(it) {
  const id = String(it?.id || '');
  if (snapshot || !REVIEW_ID.test(id)) return;
  reviewSettled.set(id, {at:Date.now(), digest:String(it.digest || '')});
  reviewHeld.delete(id);
  if (state) { state = reviewHeldOverlay(state); render(); }
}
// back: Undo or a refusal (the server's state says how it is); saved: the answer's own state already left it out
function reviewUnhold(it, back) {
  if (!reviewHeld.delete(String(it?.id || '')) || !back) return;
  if (state) state = {...state, rev:''};  // the count comes back with the server's whole state, taken even when nothing changed there
  wantFull = true;
  refresh();
}
// Called by accept() in app.js on every new state: a ticket whose Looks good is still being saved stays Done.
function acceptOverlay(next) {
  next = reviewHeldOverlay(next);
  if (!Array.isArray(next?.tickets) || !next.tickets.some(t => t && (acceptSaving.has(t.id) || t.accept_saving))) return next;
  return {...next, tickets:next.tickets.map(t => {
    if (!t) return t;
    if (acceptSaving.has(t.id)) return t.status === 'review' ? {...t, status:'done', accept_saving:true, accept_was:'review'} : t;
    if (!t.accept_saving) return t;
    const {accept_saving, ...rest} = t;  // accept_was stays until the server's state replaces the ticket
    return rest;
  })};
}
function acceptHold(it, verdict) {
  const tid = acceptTicketOf(it);
  if (!tid || verdict !== 'ok' || snapshot) return;
  acceptSaving.set(tid, Date.now());
  if (state) state = acceptOverlay(state);
  render();
}
function acceptRelease(it, saved) {
  const tid = acceptTicketOf(it);
  if (!tid || !acceptSaving.delete(tid)) return;
  if (saved) { if (state) state = acceptOverlay(state); render(); return; }  // the answer's own state already says Done
  // Undo or a refusal: back to Check at once, then the server's whole state (its revision is cleared, so the page
  // takes it even when nothing changed on the server: the Done was only the page's own)
  if (state) state = {...acceptOverlay(state), rev:''};
  if (state) state.tickets = state.tickets.map(t => t && t.id === tid && t.status === 'done' && !t.accept_saving && t.accept_was ? {...t, status:t.accept_was} : t);
  render();
  wantFull = true;
  refresh();
}

// One Run it now click (op card.run) for any page: {ok, exit, output, error?} to show on the card. 403 = not signed in.
async function runCardClick({ticket, key, digest, confirmed}) {
  const args = {ticket, key, digest};
  if (confirmed) args.confirmed = true;
  const r = await act('card.run', args);
  if (r.ok) {
    const res = r.state?.run_result || {ok:false, error:'orch did not say how it went. Look at the ticket before you try again.'};
    if (res.ok && res.in_terminal) {  // a sign-in (ORCH-865): it started in the plain terminal; the card answers itself later
      runCardTerminal(res.terminal, ticket);  // the card itself says what to do: no toast
      return res;
    }
    if (res.ok && window.orch?.toast) window.orch.toast('Ran it. The card is answered.', 'ok');  // Home drops the card at once
    return res;
  }
  if (r.status === 403) return {ok:false, error:String(r.text || 'Sign in to do this.').slice(0, 300)};
  return {ok:false, error:String(r.text || 'Could not run it. Try again.').slice(0, 300)};
}
// Opens the plain terminal's session in the live layer (a sign-in card's terminal, ORCH-865); the sessions list is read
// again first, so a terminal that was just started is there.
async function runCardTerminal(id, ticket = '') {
  if (typeof id !== 'string' || !/^t_[a-z0-9]{6,16}$/.test(id)) return;
  // ORCH-2185: on Review with the side panel, Run it shows the terminal in the panel's helper tab beside the card
  if (reviewPanelRun(id, ticket)) return runCardWantTypingIn(id);
  try { await window.LiveSessions?.refresh?.(); } catch (e) { /* the layer still opens it */ }
  if (typeof window.LiveLayer?.open !== 'function') return;
  window.LiveLayer.open(id);
  // a phone: the sign-in takes the whole screen; Leave full screen (and Esc) goes back to the ticket
  if (typeof liveLayerPhone === 'function' && liveLayerPhone()) window.LiveLayer.place('full');
  return runCardWantTypingIn(id);
}
// the person turned typing on with the card's switch before the terminal was there: typing in its pane once it shows
async function runCardWantTypingIn(id) {
  if (!runCardWantTyping || !window.LiveTerm) return;
  runCardWantTyping = false;
  for (let i = 0; i < 25 && !window.LiveTerm.has(id); i++) await new Promise(r => setTimeout(r, 200));
  window.LiveTerm.want(id);
}
let runCardWantTyping = false;  // the card's typing switch was clicked while no terminal was open yet
// Run in terminal on a card orch cannot run itself (ORCH-3197: a command it did not check, or a sign-in with no login
// check): the workspace's plain terminal opens in the page's live layer with the command typed (pages/livechat.js
// liveRunPlain), so the person sees it run and answers what it asks, from any browser they are signed in on. Typing
// into the plain terminal is a setting (off by default): this click of the person turns it on first, as a sign-in
// card's switch does; when the person may not (not the owner) the card shows the server's one sentence.
// Only where the page has the live view (its add-on is on): without it the card keeps Copy and its own words.
const runCardTypeInOk = () => !snapshot && typeof liveRunPlain === 'function' && typeof liveLayerPage === 'function' && !!liveLayerPage()
  && (typeof liveFocusOn !== 'function' || liveFocusOn());
async function runCardTypeIn(cmd) {
  if (!runCardTypeInOk()) return {ok:false, error:'The terminal is not ready. Reload the page and try again.'};
  if (state?.settings?.terminal_typing_on !== true) {
    const r = await act('terminal-typing.set', {on:true}, {quiet:true});
    if (!r.ok) return {ok:false, error:String(r.text || 'Typing did not turn on.').slice(0, 300)};
    if (state?.settings) state.settings.terminal_typing_on = true;
  }
  const r = await liveRunPlain(cmd);
  if (!r.ok) return {ok:false, error:String(r.text).slice(0, 300)};
  // a phone: the terminal takes the whole screen; Leave full screen (and Esc) goes back to the card
  if (typeof liveLayerPhone === 'function' && liveLayerPhone()) window.LiveLayer?.place?.('full');
  return {ok:true, terminal:r.id};
}
// Run in terminal on a card with a command orch did not check (ORCH-3600, owner picked draft A on ORCH-3255): the
// person's click (op card.term) has the core open the card's own window in the plain terminal, the command waiting for
// Enter there; the card mounts that terminal inside itself (LiveTerm.mount, the same one stream per session) and asks
// for typing in it. Typing into the plain terminal is the owner's setting: this click turns it on first, as Run in
// terminal did before (ORCH-3197); a person who may not gets the server's one sentence. Only where the page has the
// live view and the core says this computer can (run_terminal).
const runCardTermOk = q => !snapshot && q?.run_here === true && !!window.LiveTerm?.mount;
// ORCH-7015: Stop (Cancel before Enter) on the card, and how a command went in the person's own words. Each {ok, error?}.
async function runCardStop({ticket, key}) {
  const r = await act('card.stop', {ticket, key}, {quiet:true});
  return r.ok ? {ok:true} : {ok:false, error:String(r.text || 'It did not stop. Press Ctrl+C in the terminal.').slice(0, 300)};
}
async function runCardSaid({ticket, key, digest, worked}) {
  const r = await act('card.said', {ticket, key, digest, worked:worked === true}, {quiet:true});
  return r.ok ? {ok:true} : {ok:false, error:String(r.text || 'Could not save your answer. Try again.').slice(0, 300)};
}
// How an answered run card ran: {at, exit, output, said?}, or null when it was answered another way. A read that failed throws
// (asked again at the next poll).
async function runCardRan(ticket, key) {
  const r = await fetch('/api/ticket/' + encodeURIComponent(ticket), {cache:'no-store'});
  if (!r.ok) throw new Error('not read');
  const body = await r.json(), q = array((body?.ticket || body)?.questions).find(x => x?.id === key);
  if (!q) return null;
  if (q.answer == null) throw new Error('not answered yet');
  const ran = q.decision?.ran;
  return ran && typeof ran === 'object' ? ran : null;
}
// Home, the ticket page and the live layer drop an answered card: a command that ran there says so once.
const runCardsGoing = new Map();  // 'ticket key' -> {ticket, key} of a card seen with its command in a terminal
window.addEventListener?.('orch:state', () => {
  for (const [k, x] of runCardsGoing) {
    const t = ticketOf(x.ticket), q = array(t?.questions).find(y => y?.id === x.key);
    if (!t) continue;
    if (q && q.answer == null) continue;
    runCardsGoing.delete(k);
    const ran = q?.decision?.ran;
    if (ran && !ran.said && !document.querySelector('.swipe-run')) window.orch?.toast?.('It worked. The card is answered.', 'ok');
  }
});
async function runCardTermRun({ticket, key, digest}) {
  if (state?.settings?.terminal_typing_on !== true) {
    const t = await act('terminal-typing.set', {on:true}, {quiet:true});
    if (!t.ok) return {ok:false, error:String(t.text || 'Typing did not turn on.').slice(0, 300)};
    if (state?.settings) state.settings.terminal_typing_on = true;
  }
  const r = await act('card.term', {ticket, key, digest}, {quiet:true});
  if (!r.ok) return {ok:false, error:String(r.text || 'The terminal did not open. Copy the command instead.').slice(0, 300)};
  const res = r.state?.run_result || {};
  if (!res.ok || !res.terminal) return {ok:false, error:String(res.error || 'The terminal did not open. Copy the command instead.').slice(0, 300)};
  try { await window.LiveSessions?.refresh?.(); } catch (e) { /* the card mounts it anyway */ }
  runCardWantTyping = true;
  return {ok:true, terminal:res.terminal};
}
// The live terminal inside the card; typing in it at once after the person's own click (runCardWantTyping). The page's
// redraw leaves a mounted host alone (mounts, app.js): it keeps the terminal while the card around it is redrawn.
function runCardMount(host, id) {
  if (!window.LiveTerm?.mount) return false;
  const ok = window.LiveTerm.mount(host, id, 'the terminal', true);
  if (ok && typeof mounts === 'object') {
    for (const [h, m] of mounts) if (m?.runTerm && !h.isConnected) mounts.delete(h);
    mounts.set(host, {runTerm:true, update() {}, destroy() {}});
  }
  if (ok) runCardWantTypingIn(id);
  return ok;
}
// The card's own terminal while its command is in one (ORCH-7015).
const runCardTermId = q => q?.run_login?.terminal || '';
// "Turn on typing to sign in here" on a sign-in card (ORCH-865): the person's own click turns on typing in the plain
// terminal (the setting first when it is off, then typing in its pane); nothing turns it on by itself.
function runCardTyping(q, card) {
  const settingOn = () => state?.settings?.terminal_typing_on === true;
  return {
    on: () => {
      const id = runCardTermId(q);
      return settingOn() && (!id || !window.LiveTerm?.has(id) || window.LiveTerm.typing(id));
    },
    set: async () => {
      if (!settingOn()) {
        const r = await act('terminal-typing.set', {on:true});
        if (!r.ok) return {ok:false, error:String(r.text || 'Typing did not turn on.').slice(0, 300)};
        if (state?.settings) state.settings.terminal_typing_on = true;
      }
      const id = runCardTermId(q);
      if (id && window.LiveTerm?.has(id)) window.LiveTerm.want(id);
      else runCardWantTyping = true;  // the next sign-in this page opens takes typing at once
      return {ok:true};
    },
    watch: (fn, el) => {  // a card no longer on the page stops listening at the next change
      const node = () => el || card.node;
      const h = () => { const n = node(); if (n && !n.isConnected) window.removeEventListener('orch:term-typing', h); else fn(); };
      window.addEventListener('orch:term-typing', h);
    },
  };
}
// Where Run in terminal typed a card's command: {ticket + question: terminal id}. The page draws its cards anew on
// every new state; the card starts as typed again while that terminal is open (ORCH-3225: it fell back to Run in
// terminal a moment after the click).
const runCardTypedIn = new Map();
function runCardTypedAt(k) {
  const id = runCardTypedIn.get(k);
  if (!id) return undefined;
  if (typeof liveTermsOpen === 'function' && !liveTermsOpen().some(x => x.id === id)) { runCardTypedIn.delete(k); return undefined; }
  return id;
}
// The Run it now card of a question on Home and the ticket page (outlined button; Review has the filled one). The other
// answer goes through the same answer as Review's (op review.answer, verdict no).
// ORCH-3274: a command orch did not check gets Run once (op card.once): the job's output shows in the ticket's chat (the
// live layer opens it on Home and the ticket page); the card closes by itself when it ends with exit 0.
// ORCH-3863: Run once and Run in terminal's own window (ops card.once, card.term) run only from the sign-in link's
// session (ORCH-3279); the plain terminal's typing switch is the owner's at that session too. A browser signed in
// another way (password, relay, an old token) does not get those buttons: the card says how to get the sign-in link
// instead of a refusal after the click. Before the sign-in answer is here the server decides (as liveBangRefused).
const RUN_CARD_LINK_ONLY = 'Run once works only in the dashboard opened with the sign-in link. At the computer orch runs on, run orch login in your own terminal or click Open dashboard in the orch menu, then answer this card there.';
const RUN_CARD_LINK_ONLY_BOTH = 'Run once and Run in terminal work only in the dashboard opened with the sign-in link. At the computer orch runs on, run orch login in your own terminal or click Open dashboard in the orch menu, then answer this card there.';
// ORCH-4903: an orch command has no Run once (it never runs by a click alone), so its line does not name it.
const RUN_CARD_LINK_ONLY_ORCH = RUN_CARD_LINK_ONLY.replace('Run once', 'Run in terminal');
function runCardRefused(command, typeOk) {
  if (/^orch(\s|$)/.test(String(command || ''))) return typeOk ? undefined : RUN_CARD_LINK_ONLY_ORCH;
  return typeOk ? RUN_CARD_LINK_ONLY : RUN_CARD_LINK_ONLY_BOTH;
}
function runCardLinkOnly(login = window.orchLogin) {
  const kind = typeof login?.kind === 'function' ? login.kind() : undefined;
  const owner = typeof login?.owner === 'function' && login.owner();  // ORCH-4350: the owner's own sign-in may
  return typeof kind === 'string' && kind !== 'link' && !owner;
}
// Run in terminal types into the plain terminal: any signed-in browser may while its typing is on; only the sign-in
// link turns it on (terminal-typing.set).
const runCardTypeAllowed = () => !runCardLinkOnly() || state?.settings?.terminal_typing_on === true;
const runCardOnce = new Map();  // ticket + card -> when Run once started here (the card says so until the jobs list knows)
function runCardNode(ticketId, q, o = {}) {
  if (!window.UI?.runCard || !q?.card || q.card.kind !== 'run' || !q.card.run) return null;
  const card = q.card, key = String(q.id || ''), held = {node:null}, typedKey = ticketId + ' ' + key;
  const onceAt = runCardOnce.get(typedKey) || 0, started = !!o.started || Date.now() - onceAt < 4000;
  const linkOnly = !snapshot && runCardLinkOnly(), typeOk = runCardTypeInOk() && runCardTypeAllowed();
  if (q.run_login) runCardsGoing.set(typedKey, {ticket:ticketId, key});
  held.node = window.UI.runCard(card, {
    typing: q.run_terminal === true ? runCardTyping(q, held) : undefined,
    primary: false, last: q.run_last && typeof q.run_last === 'object' ? q.run_last : undefined,
    terminal: q.run_terminal === true, underway: q.run_login && typeof q.run_login === 'object' ? q.run_login : undefined,
    left: q.run_left && typeof q.run_left === 'object' ? q.run_left : undefined,
    stop: snapshot || linkOnly ? undefined : () => runCardStop({ticket:ticketId, key}),
    said: snapshot || linkOnly ? undefined : ({worked}) => runCardSaid({ticket:ticketId, key, digest:q.digest, worked}),
    show: runCardTerminal,
    typeIn: typeOk ? async cmd => {
      const r = await runCardTypeIn(cmd);
      if (r?.ok && r.terminal) runCardTypedIn.set(typedKey, r.terminal);
      return r;
    } : undefined,
    typed: typeOk ? runCardTypedAt(typedKey) : undefined,
    run: ({confirmed}) => runCardClick({ticket:ticketId, key, digest:q.digest, confirmed}),
    termRun: runCardTermOk(q) && !linkOnly ? () => runCardTermRun({ticket:ticketId, key, digest:q.digest}) : undefined,
    mount: runCardTermOk(q) && !linkOnly ? runCardMount : undefined,
    ticket: (typeof ticketOf === 'function' && ticketOf(ticketId)?.key) || undefined,
    refused: linkOnly && q.card.run.class === 'copy' ? runCardRefused(q.card.run.command, typeOk) : undefined,
    once: snapshot || linkOnly ? undefined : async () => {
      const r = await act('card.once', {ticket:ticketId, key, digest:q.digest, confirmed:true}, {quiet:true});
      if (!r.ok) return {ok:false, error:String(r.text || 'It did not start. Try again.').slice(0, 300)};
      runCardOnce.set(typedKey, Date.now());
      window.liveJobsLoad?.(ticketId, true);
      // the output shows in the chat: off the live layer (Home, the ticket page) its pane opens
      if (!document.querySelector('#live-dock [data-live-chat="' + ticketId + '"]') && typeof window.LiveLayer?.open === 'function') window.LiveLayer.open(ticketId);
      return {ok:true, id:r.state?.local_result?.id || ''};
    },
    started: started ? 'once' : undefined,
    no: async () => {
      const r = await act('review.answer', {ticket:ticketId, key, verdict:'no', digest:q.digest});
      if (r.ok) return {ok:true};
      return {ok:false, error:String(r.text || 'Could not save your answer.').slice(0, 300)};
    }
  });
  // the same card in a redraw keeps its node (app.js sync), another card or another kind of card never takes it over
  if (held.node?.dataset) held.node.dataset.key = ['run-card', ticketId, key, String(q.digest || '').slice(0, 12), held.node.runKind || ''].join('-');
  return held.node;
}
// One answer to a Review card (op review.answer, a stuck card's own button, a Factory draft's words): the deck's answer and
// Home's Done (ORCH-3902) send it here, so there is one path.
function reviewIsRequest(id) {
  const m = REVIEW_ID.exec(String(id || ''));
  const q = m && array(ticketOf(m[1])?.questions).find(x => x.id === m[2]);
  return !!q && !!requestInfo(q);
}
// the sentence of a refused answer: the core's own, plain or in the Review page's JSON
function reviewRefusal(text) {
  try { const m = JSON.parse(text)?.error?.message; if (typeof m === 'string' && m) return m.slice(0, 300); } catch (_) { /* plain words */ }
  return String(text || 'This was answered already.').slice(0, 300);
}
async function reviewSendAnswer({id, digest, verdict, picked, note, change}) {
  if (STUCK_CARD.test(String(id || ''))) return snapshot ? {ok:false, error:{code:'refused', message:'Nothing can be changed here.'}} : reviewStuckAnswer(id, digest, picked);
  const draft = REVIEW_DRAFT_ID.exec(String(id || ''));
  if (draft) {  // Plan the run, or Ask for changes with your words: sent to the agent on the order, as on the Factory page
    const words = window.DashHelpers.FACTORY_DRAFT_WORDS, text = String(note?.text || '').trim();
    if (verdict !== 'ok' && !text) return {ok:false, error:{code:'refused', message:'Write what should change first.'}};
    const r = await sendAndStart(draft[1], verdict === 'ok' ? words.plan : words.change(text));
    return r.ok ? {ok:true} : {ok:false, error:{code:'error', message:r.error || "That didn't work. Nothing was sent."}};
  }
  const m = REVIEW_ID.exec(String(id || ''));
  if (!m) return {ok:false, error:{code:'not_found', message:'That card is not here any more.'}};
  const args = {ticket:m[1] || m[3], key:m[2] || 'review', verdict, digest};
  if (picked) args.picked = picked;
  if (note) args.note = note;
  if (change === true) args.change = true;  // ORCH-7038: Change on an answered card
  const r = await act('review.answer', args);
  if (r.ok) { reviewSettle({id, digest}); acceptRelease({id}, true); return {ok:true}; }
  if (r.status === 403) return {ok:false, error:{code:'needs_person', message:r.text}};
  if (r.decided) return {ok:false, error:{code:'decided', message:reviewRefusal(r.text)}};
  try {
    const body = JSON.parse(r.text);
    if (body?.error?.code) return {ok:false, error:body.error};
  } catch (_) { /* a plain refusal below */ }
  return {ok:false, error:{code:r.status === 400 ? 'refused' : 'error', message:String(r.text || 'Could not save your answer.').slice(0, 300)}};
}
// ORCH-3902: a result to check on Home closes with the card's own OK word (Done) in the master question card's compact
// row: the same 5 s Undo, then the one Review path above. While it is saved the ticket shows Done everywhere (ORCH-548).
function mountHomeResult(host) {
  const c = typeof reviewCardOf === 'function' ? reviewCardOf(host.dataset.result) : null;
  if (!c || !window.QuestionCard?.mount || typeof c.ticket !== 'string') return;
  const it = {id:c.id}, word = clean(c.card?.ok_label || 'Looks good'), title = clean(ticketOf(c.ticket)?.title || '');
  const mounted = window.QuestionCard.mount(host, {ticket:c.ticket, id:'review', title:clean(c.card?.title || title), text:'', options:[{text:word, suggested:true}]}, {
    compact:true, fill:host.dataset.fill === '1',
    send: async () => {
      locks.add(host.dataset.key);
      acceptHold(it, 'ok');
      const r = await reviewSendAnswer({id:c.id, digest:c.digest, verdict:'ok'});
      if (!r.ok) {
        locks.delete(host.dataset.key); acceptRelease(it, false);
        const message = clean(r.error?.message || 'Not saved. Try again.');
        window.orch.toast(message, 'error');  // stays when the row is mounted again from a changed result
        return {status:0, message};
      }
      setTimeout(async () => {
        window.orch.toast(word + ' · ' + title, 'ok');
        const row = host.closest('[data-need-row]');
        if (row?.isConnected) await window.orch.resolve(row);
        locks.delete(host.dataset.key);
        if (mounts.has(host)) { mounts.get(host).destroy(); mounts.delete(host); }
        render();
        refresh();
      }, 0);
      return {status:200, via:'dashboard'};
    }});
  // A redraw leaves this host alone: when the result changed while Home is open the row is mounted again from the new card
  // (label, title and digest together). An answer already on its way (Undo, sending) keeps the card the person clicked on.
  mounted.stale = card => !!card && card.digest !== c.digest && !['pending', 'sending', 'sent'].includes(mounted.state.getState().phase);
  mounts.set(host, mounted);
}
async function reviewTermRun({id, digest}) {
  const m = REVIEW_ID.exec(String(id || ''));
  if (!m || !m[1]) return {ok:false, error:'That card is not here any more.'};
  return runCardTermRun({ticket:m[1], key:m[2], digest});
}
const reviewRunOp = fn => async ({id, ...rest}) => {
  const m = REVIEW_ID.exec(String(id || ''));
  return m && m[2] ? fn({...rest, ticket:m[1], key:m[2]}) : {ok:false, error:'That card is not here any more.'};
};
// What the page's api needs, from the dashboard: state in, one signed click out, files through /api/file.
function reviewApi() {
  return {
    get workspace() { return clean(state?.workspace || ''); },
    stack: async () => reviewStack(),
    answered: async () => reviewAnswered(),
    fileUrl: (c, ref) => {
      if (typeof c?.ticket !== 'string') return '';
      const m = /^reviewed\/([0-9a-f]{12})\/([^/]+)$/.exec(String(ref || ''));
      if (m) return '/api/file?t=' + encodeURIComponent(c.ticket) + '&k=reviewed&n=' + encodeURIComponent(m[1] + '/' + m[2]);
      // a Test results card's own files (ORCH-183): a picture or PDF through /api/file, a web page in its sandboxed /view frame
      const f = /^(evidence|artifacts)\/((?:[^/\\]+\/){0,3}[^/\\]+)$/.exec(String(ref || ''));
      if (!f || f[2].split('/').some(p => p === '..' || p === '.' || p.startsWith('.'))) return '';
      return /\.html?$/i.test(f[2])
        ? '/view/' + encodeURIComponent(c.ticket) + '/' + f[1] + '/' + f[2].split('/').map(encodeURIComponent).join('/')
        : '/api/file?t=' + encodeURIComponent(c.ticket) + '&k=' + f[1] + '&n=' + encodeURIComponent(f[2]) + reviewFileStamp(c.ticket, f[1], f[2]);
    },
    // The Comment sheet's box (ORCH-422): screenshots, files and voice notes land on the ticket before the answer or note.
    get box() { return snapshot || typeof FEEDBACK_BOX === 'undefined' ? null : FEEDBACK_BOX; },
    attach: async ({ticket, files}) => {
      if (snapshot || typeof ticket !== 'string') return {ok:false, error:{code:'refused', message:'Files cannot be added here. Add them on the ticket page.'}};
      const r = await ticketAttachFiles(ticket, files, true);  // the feedback folder: the card being answered stays the same
      return r.ok ? r : {ok:false, error:{code:'error', message:String(r.text || 'The files could not be added.').slice(0, 300)}};
    },
    // "Add note" on the Comment sheet: the words (and files) go to the ticket's helper (queued if none is running); no verdict, the card stays.
    note: async ({ticket, text, files}) => {
      const list = array(files);
      if (snapshot || typeof ticket !== 'string' || (!String(text || '').trim() && !list.length)) return {ok:false, error:{code:'refused', message:'Write your note first.'}};
      const kept = await ticketAttachFiles(ticket, list);
      if (!kept.ok) return {ok:false, error:{code:'error', message:String(kept.text || 'The files could not be added.').slice(0, 300)}};
      const r = await act('run.send', {ticket, text:ticketTalkText(text, kept.names)});
      return r.ok ? {ok:true} : {ok:false, error:{code:'error', message:String(r.text || 'Could not save the note.').slice(0, 300)}};
    },
    // Run it now (ORCH-848): the click runs the card's command; the answer carries what it printed (run_result).
    run: async ({id, digest, confirmed}) => {
      const m = REVIEW_ID.exec(String(id || ''));
      if (!m || !m[1]) return {ok:false, error:'That card is not here any more.'};
      return runCardClick({ticket:m[1], key:m[2], digest, confirmed});
    },
    showTerminal: id => runCardTerminal(id),
    // Run in terminal (ORCH-3600): the card's own window, the command waiting for Enter; the card mounts the terminal
    // ORCH-3863: decided when the deck asks (the sign-in answer can come after the page mounted)
    get termRun() { return snapshot || runCardLinkOnly() ? undefined : reviewTermRun; },
    get runStop() { return snapshot || runCardLinkOnly() ? undefined : reviewRunOp(runCardStop); },
    get runSaid() { return snapshot || runCardLinkOnly() ? undefined : reviewRunOp(runCardSaid); },
    ranOf: async ({id}) => { const m = REVIEW_ID.exec(String(id || '')); return m && m[2] ? runCardRan(m[1], m[2]) : null; },
    mountTerminal: snapshot ? undefined : (host, id) => runCardMount(host, id),
    get typeIn() { return runCardTypeInOk() && runCardTypeAllowed() ? cmd => runCardTypeIn(cmd) : undefined; },
    typing: row => runCardTyping(row, {node:null}),
    hold: (it, verdict) => { reviewHold(it); acceptHold(it, verdict); },
    release: it => { reviewUnhold(it, true); acceptRelease(it, false); },
    settled: it => { reviewSettle(it); acceptRelease(it, false); },
    // ORCH-3443 (owner, 8 Dec): Discard on a question card closes a question that no longer matters (superseded, old)
    // through the one Discard of ORCH-3069; no helper starts for it. Not on a ticket's Review card or a page's own card.
    // ORCH-6261: on a request from another workspace Decline is the way to say no, not Discard
    canDiscard: it => !snapshot && !!REVIEW_ID.exec(String(it?.id || ''))?.[2] && !reviewIsRequest(it.id),
    discard: async ({id, digest}) => {
      const m = REVIEW_ID.exec(String(id || ''));
      if (!m || !m[2]) return {ok:false, error:{code:'not_found', message:'That card is not here any more.'}};
      const r = await act('question.discard', {ticket:m[1], question:m[2], digest});  // ORCH-5522: the question as the card showed it
      if (r.ok) { reviewSettle({id, digest}); acceptRelease({id}, true); return {ok:true}; }
      if (r.decided) return {ok:false, error:{code:'decided', message:reviewRefusal(r.text)}};
      if (r.status === 403) return {ok:false, error:{code:'needs_person', message:r.text}};
      return {ok:false, error:{code:r.status === 400 ? 'refused' : 'error', message:String(r.text || 'Could not discard this question.').slice(0, 300)}};
    },
    answer: reviewSendAnswer
  };
}
// ---- The waiting list (owner's walk of 28 Nov) ----
// O-05 D: five compact rows and the count, with "Next five" and "All"; cards that wait for the same cause fold into
// one row with Open (it shows its cards), never a button that answers several at once: every decision stays its own.
// The one exception (ORCH-5197, owner picked A on ORCH-5059, 23 Dec): one ticket's same-worded questions are one card
// with a row each and one answer for all (the kit's joinItems, orch/jointcards.py says which); here it is one row.
// O-06 D: no Compare button and no ticks; a card that holds a before and an after still shows both on the card.
// O-04 D / W-036: the page draws the list (not the kit's deck.drawList): beside the card on a wide screen, after the
// card in the same page scroll on a narrow one, and under it one line that leads to what the Reviewer did.
const REVIEW_PAGE = 5;
let reviewListFrom = 0;              // the first row the list shows (a multiple of five): "Next five" moves on, never grows the list
let reviewListAll = false;           // "All": every row
let reviewListCur = '';              // the card that was on screen at the last draw (the list follows a new one)
const reviewListOpen = new Set();    // the causes whose cards are listed
let reviewListShut = '';             // the cause closed by hand while the card on screen is in it (until another card comes)
let reviewListHeld = false;          // the row of the card on screen was among the rows shown at the last draw
let reviewDeck = null;               // the deck on screen (the list is drawn from it)
const STUCK_CAUSE = {'helper:unmerged':'Pull request not merged', 'helper:idle':'Helper stopped working', 'helper:gone':'Work stopped', 'helper:failing':'Checks keep failing',
  'helper:permission':'Helper waits for your OK', 'reviewer:unsure':'Waits for your check'};
// ORCH-3597: a result card the Reviewer left or marked ready leads with its words, the same on every such card; its
// row names the ticket instead (the key stays beside it), so two ready tickets are two rows, never one folded group.
// ORCH-4902: every finished result's row does ("Fixed, tests pass." six times told nothing apart); the one card that
// closes several results says how many
function reviewRowTitle(it) {
  const t = clean(it?.ticketTitle || '');
  if (it?.kind === 'results') return clean(it.listTitle || it.title);
  return (it?.reviewerAsk || it?.kind === 'check') && t ? t : clean(it?.title || '');
}
// how many waiting things a card of the deck stands for (the list of results: its tickets, a
// joint card: its questions), so the list's "N waiting"
// and the heading stay the menu badge's number
const reviewWeigh = it => window.UI?.review?.weigh ? window.UI.review.weigh(it) : 1;
// what a card waits for, when other cards can wait for the same: a kind of stopped work, else the card's own words
function reviewCauseOf(it) {
  const cause = it?.raw?.cause;
  if (typeof cause === 'string' && STUCK_CAUSE[cause]) return {key:'cause:' + cause, label:STUCK_CAUSE[cause]};
  // the same words on cards of one kind (a release recorded three times); a card without words of its own is never folded
  const title = reviewRowTitle(it).replace(/\s+/g, ' ').trim();
  return title && title !== 'Review' ? {key:'title:' + String(it.kind || '') + ':' + title.toLowerCase(), label:title} : null;
}
// ORCH-5058: the set a helper named (orch ask --group NAME); two or more waiting cards of it are one row under that name
function reviewSetOf(it) {
  const name = clean(it?.group || '').replace(/\s+/g, ' ').trim();
  return name ? {key:'set:' + name.toLowerCase(), label:name} : null;
}
// {total, rows, all, from, more, back}: the waiting cards in the deck's order, five rows at a time; two or more cards
// with one cause are one group row. The five shown are the ones that hold the card on screen when it changes.
function reviewListModel(deck, follow = false) {
  const items = array(deck?.items), answers = deck?.answers || {}, cur = deck?.index;
  const waiting = items.map((it, i) => ({it, i, now:i === cur, cause:it?.joint ? null : reviewCauseOf(it), waits:reviewWaitsOf(it?.raw)})).filter(x => x.it && !answers[x.it.id]);
  // ORCH-5058: a named set comes first; its cards under one heading are counted alone, so a card with no second one
  // of its set there is listed as if it had none. A joint card stays a row of its own.
  const heading = reviewWaitsKnown(waiting.map(x => x.it.raw)) ? x => x.waits.group + '|' : () => '';
  const sets = new Map();
  waiting.forEach(x => { const s = x.it.joint ? null : reviewSetOf(x.it); if (s) sets.set(heading(x) + s.key, (sets.get(heading(x) + s.key) || []).concat({x, s})); });
  sets.forEach(list => { if (list.length > 1) list.forEach(({x, s}) => { x.cause = s; x.inSet = true; }); });
  // ORCH-5059: the cards of one ticket are one row with Open, named by the ticket (by their words when all say the
  // same); every card keeps its own answer. Its joint card is a row of its own. Cards of different tickets still fold by their cause.
  const byTicket = new Map();
  waiting.forEach(x => { const t = x.it.ticketId; if (t && !x.it.joint && !x.inSet) byTicket.set(t, [...(byTicket.get(t) || []), x]); });
  byTicket.forEach((xs, t) => {
    if (xs.length < 2) return;
    const same = xs.every(x => x.cause && x.cause.key === xs[0].cause?.key);
    const fold = {key:'ticket:' + t, label:same ? xs[0].cause.label : clean(xs[0].it.ticketTitle || xs[0].it.ticket || '')};
    if (fold.label) xs.forEach(x => { x.cause = fold; });
  });
  // a row never crosses the headings: the same words or ticket under two of them are two rows, so the counts agree
  if (reviewWaitsKnown(waiting.map(x => x.it.raw))) waiting.forEach(x => { if (x.cause) x.cause = {key:x.waits.group + '|' + x.cause.key, label:x.cause.label}; });
  const count = new Map();
  waiting.forEach(x => { if (x.cause) count.set(x.cause.key, (count.get(x.cause.key) || 0) + 1); });
  const rows = [], groups = new Map();
  for (const x of waiting) {
    if (!x.cause || count.get(x.cause.key) < 2) { rows.push(x); continue; }
    let g = groups.get(x.cause.key);
    if (!g) { g = {group:x.cause.key, label:x.cause.label, rows:[], now:false, open:reviewListOpen.has(x.cause.key), waits:x.waits}; groups.set(x.cause.key, g); rows.push(g); }
    g.rows.push(x); g.now = g.now || x.now;
  }
  // ORCH-6431: the marked row is the card on screen, never the name of the group it is folded in: that group is open
  const nowId = String(items[cur]?.id || '');
  if (follow && nowId !== reviewListCur) reviewListShut = '';
  rows.forEach(r => { if (r.group && r.now && r.group !== reviewListShut) r.open = true; });
  const at = rows.findIndex(r => r.now), id = at >= 0 ? String((rows[at].group ? rows[at].rows.find(x => x.now) : rows[at]).it.id) : '';
  if (follow) {  // a new card on screen: the five rows that hold it
    // ... or that row left the five shown because rows above it are gone
    if (id && (id !== reviewListCur || reviewListHeld && (at < reviewListFrom || at >= reviewListFrom + REVIEW_PAGE)) && !reviewListAll) reviewListFrom = Math.floor(at / REVIEW_PAGE) * REVIEW_PAGE;
    // the chat beside the page comes along with the card (chatfollow.js, ORCH-4701): the deck draws it after the page
    if (id !== reviewListCur && typeof liveDockSync === 'function' && typeof requestAnimationFrame === 'function') requestAnimationFrame(liveDockSync);
    reviewListCur = id;
  }
  if (reviewListFrom >= rows.length) reviewListFrom = Math.max(0, Math.floor((rows.length - 1) / REVIEW_PAGE) * REVIEW_PAGE);
  if (rows.length <= REVIEW_PAGE) reviewListAll = false;
  const from = reviewListAll ? 0 : reviewListFrom, page = reviewListAll ? rows : rows.slice(from, from + REVIEW_PAGE);
  // the headings: only when the core said what waits, and how many cards each group holds in the whole list
  const heads = reviewWaitsKnown(waiting.map(x => x.it.raw)) ? reviewWaitsCount(rows.flatMap(r => (r.group ? r.rows : [r]).flatMap(x => Array(reviewWeigh(x.it)).fill({waits:r.waits})))) : null;
  return {heads, total:waiting.reduce((n, x) => n + reviewWeigh(x.it), 0), rows:page, all:rows.length, from, more:!reviewListAll && from + REVIEW_PAGE < rows.length, back:reviewListAll ? rows.length > REVIEW_PAGE : from > 0};
}
function reviewListJump(id) {
  const i = array(reviewDeck?.items).findIndex(it => it.id === id);
  if (i < 0 || typeof reviewDeck.jump !== 'function') return;
  if (reviewViewNow() === 'answered') reviewShow('deck');  // a row always shows its card, also from Answered
  reviewDeck.jump(i);
}
function reviewListRow(x, sub) {
  const name = reviewRowTitle(x.it), tip = name === clean(x.it.title) ? name : name + ': ' + clean(x.it.title);
  const b = h('button', {type:'button', className:'btn ghost review-queue-row' + (x.now ? ' is-now' : ''), title:tip, 'aria-current':x.now ? 'true' : null, 'data-review-row':x.it.id},
    h('span', {className:'review-queue-title'}, (x.it.joint && !(' ' + name).includes(' ' + x.it.joint.length + ' ') ? x.it.joint.length + ' · ' : '') + name), x.waits?.group === 'work' && x.waits.holds ? h('span', {className:'meta', 'data-review-holds':''}, x.waits.holds) : x.it.ticket ? h('span', {className:'meta'}, clean(x.it.ticket)) : null);
  b.onclick = () => reviewListJump(x.it.id);
  return h('div', {className:'review-queue-item' + (sub ? ' sub' : ''), role:'listitem'}, b);
}
function reviewListGroup(g) {
  const b = h('button', {type:'button', className:'btn ghost review-queue-row' + (g.now && !g.open ? ' is-now' : ''), 'aria-expanded':g.open ? 'true' : 'false', title:g.label, 'data-review-group':g.group},
    h('span', {className:'review-queue-title'}, g.rows.length + ' · ' + g.label), h('span', {className:'meta'}, g.open ? 'Close' : 'Open'));
  b.onclick = () => { if (g.open) { reviewListOpen.delete(g.group); if (g.now) reviewListShut = g.group; } else { reviewListOpen.add(g.group); reviewListShut = ''; } reviewDrawList(); };
  return [h('div', {className:'review-queue-item', role:'listitem'}, b), ...(g.open ? g.rows.map(x => reviewListRow(x, true)) : [])];
}
// ORCH-5059: the rows under three headings by what waits (Work waits, Look at the result, Can wait), each with the
// number of its cards in the whole list; without that fact from the core one plain list, as before.
function reviewListSections(m) {
  const draw = rows => rows.flatMap(r => r.group ? reviewListGroup(r) : [reviewListRow(r)]);
  if (!m.heads) return [h('div', {className:'review-group', role:'list', 'aria-label':'Waiting'}, draw(m.rows))];
  return REVIEW_WAITS_ORDER.map(g => [g, m.rows.filter(r => r.waits.group === g)]).filter(x => x[1].length).map(([g, rows]) =>
    h('div', {className:'review-group has-head', 'data-review-waits':g},
      h('h3', {className:'review-group-head'}, h('span', {className:'review-group-name'}, REVIEW_WAITS[g]), h('span', {className:'review-group-count'}, m.heads[g] + (m.heads[g] === 1 ? ' card' : ' cards'))),
      h('div', {className:'review-group', role:'list', 'aria-label':REVIEW_WAITS[g]}, draw(rows))));
}
// ORCH-5059: three numbers over the cards on a wide page (a phone keeps the one sentence): what holds up work, the
// results to look at, what can wait. Shown from two cards on, when the core said what waits.
function reviewWaitsTiles() {
  const cards = reviewCards();
  if (cards.length < 2 || !reviewWaitsKnown(cards)) return null;
  const all = reviewStillWaiting(), n = reviewWaitsCount(all);
  const line = g => window.UI?.review?.waitsLine?.(g, all.filter(c => reviewWaitsOf(c).group === g).map(c => ({holds:reviewWaitsOf(c).holds, key:clean(c.ticket_key || '')}))) || '';
  const tile = (g, label) => h('div', {className:'stat-tile', 'data-review-tile':g}, h('span', {className:'stat-label'}, label), h('span', {className:'stat-value'}, String(n[g])), h('span', {className:'stat-delta'}, line(g)));
  return h('div', {className:'stat-row', 'data-key':'review-waits', role:'group', 'aria-label':'What waits'},
    tile('work', 'Work waits'),
    tile('result', 'Results to look at'),
    tile('can_wait', 'Can wait'));
}
// The Reviewer's line under the list (W-036): what it did today in one line; Look opens Answered, where each entry
// has its reason and Undo.
function reviewReviewerText() {
  const all = reviewAccepted().filter(a => !a.earlier && a.undone !== true && !reviewUndone.has(reviewRowKey(a)));
  if (!all.length) return '';
  const rows = all.filter(a => !a.itself), own = all.length - rows.length;
  const acc = rows.filter(a => !a.answer && !a.back).length, back = rows.filter(a => a.back).length, ans = rows.filter(a => a.answer).length;
  const parts = [acc ? 'accepted ' + acc : '', back ? 'sent back ' + back : '', ans ? 'answered ' + ans : ''].filter(Boolean);
  return [parts.length ? 'The Reviewer ' + parts.join(', ') + ' for you today.' : '', own ? 'orch did ' + own + (own === 1 ? ' thing' : ' things') + ' by itself.' : ''].filter(Boolean).join(' ');
}
function reviewReviewerLine() {
  const text = reviewReviewerText();
  if (!text) return null;
  const look = h('button', {type:'button', className:'btn ghost sm', 'data-review-look':''}, 'Look');
  look.onclick = () => reviewShow('answered');
  return h('div', {className:'card-row', 'data-review-reviewer':''}, h('p', {className:'meta grow'}, text), look);
}
function reviewListNodes(deck, follow = false) {
  const m = reviewListModel(deck, follow), queue = reviewQueueLine(), reviewer = reviewScope ? null : reviewReviewerLine();
  reviewListHeld = m.rows.some(r => r.now);
  // one card alone needs no list; the lines under it still show
  if (m.total < 2 && !queue && !reviewer) return [];
  const step = (word, key, go) => { const b = h('button', {type:'button', className:'btn ' + (key === 'next' ? 'outline' : 'ghost') + ' sm', 'data-review-more':key}, word); b.onclick = () => { go(); reviewDrawList(); }; return b; };
  // under the rows, as plain card rows: the steps through the list, the merge line, the Reviewer's line
  const steps = [m.more ? step('Next five', 'next', () => { reviewListFrom = m.from + REVIEW_PAGE; }) : null,
    m.back ? step('First five', 'five', () => { reviewListFrom = 0; reviewListAll = false; }) : null,
    !reviewListAll && m.all > REVIEW_PAGE ? step('All ' + m.total, 'all', () => { reviewListAll = true; }) : null].filter(Boolean);
  const where = !reviewListAll && m.all > REVIEW_PAGE ? h('span', {className:'meta', 'data-review-where':''}, 'Rows ' + (m.from + 1) + ' to ' + (m.from + m.rows.length) + ' of ' + m.all) : null;
  return [
    h('div', {className:'review-list-head'}, h('h2', {className:'review-list-title'}, 'Needs you'), m.total ? h('span', {className:'review-group-count'}, m.total + ' waiting') : null),
    m.total > 1 ? h('div', {className:'review-list-groups'}, reviewListSections(m)) : null,
    steps.length ? h('div', {className:'card-row'}, steps, where) : null, queue ? h('div', {className:'card-row'}, queue) : null, reviewer].filter(Boolean);
}
// What the lines under the list say now. They come with the page's own data, which can arrive after the cards: the
// paint draws the list again when they changed (ORCH-4904: the line stayed away while the same cards waited).
const reviewListLines = () => (reviewScope ? '' : array(state?.counts?.needs_you?.queue).length + '|' + reviewReviewerText());
// draws the list into its place on the page (the aside beside the card, or the card after it); an empty list hides it
function reviewDrawSide(queue, deck, follow = true) {
  if (!queue) return;
  reviewDeck = deck || null;
  const kids = reviewListNodes(reviewDeck, follow), ae = typeof document === 'object' ? document.activeElement : null;
  if (queue.dataset) queue.dataset.reviewLines = reviewListLines();
  if (queue.dataset) queue.dataset.reviewTotal = String(reviewListModel(reviewDeck).total);  // every waiting card, also those behind Next five or in a group
  const held = ae && queue.contains?.(ae) ? ae.dataset?.reviewRow || ae.dataset?.reviewGroup || ae.dataset?.reviewMore || '' : '';
  if (typeof queue.replaceChildren === 'function') queue.replaceChildren(...kids); else queue.children = kids;
  const box = queue.closest?.('[data-review-next]');
  if (box) box.hidden = !kids.length;
  // the keyboard stays on the row or button it was on (a redraw makes new ones)
  if (held && queue.querySelectorAll) [...queue.querySelectorAll('button')].find(b => [b.dataset.reviewRow, b.dataset.reviewGroup, b.dataset.reviewMore].includes(held))?.focus({preventScroll:true});
}
function reviewDrawList() {
  const queue = typeof document === 'object' && document.querySelector ? document.querySelector('[data-review-queue]') : null;
  reviewDrawSide(queue, reviewDeck, false);  // a click in the list itself: the rows stay where the person put them
}
// O-04 D: under 721 px, or beside the right panel when the page area is tight, the list comes after the card in the
// page's own scroll (the shell marks those with data-live-narrow / data-live-stack); wider, it stands beside the card.
function reviewNarrow() {
  if (typeof document !== 'object' || !document.body) return false;
  const d = document.body.dataset || {};
  return d.liveNarrow != null || d.liveStack != null || (typeof matchMedia === 'function' && matchMedia('(max-width:720px)').matches);
}
// ORCH-5059: the three numbers stand down while the Live panel takes the bottom of the window (--live-pad, over a quarter
// of its height): they would push the card's answers under it. The sentence stays.
function reviewTilesRoom() {
  if (typeof document !== 'object' || !document.body?.style?.getPropertyValue) return true;
  return !((parseFloat(document.body.style.getPropertyValue('--live-pad')) || 0) > window.innerHeight / 4);
}
// Waiting or Answered (the kit's two views): what the page draws around them follows the view on screen
let reviewView = 'deck';
function reviewViewNow() {
  const a = typeof document === 'object' && document.getElementById ? document.getElementById('answered') : null;
  return a && a.hidden === false ? 'answered' : 'deck';
}
function reviewShow(view) {
  const page = typeof mounts === 'undefined' || typeof document !== 'object' ? null : mounts.get(document.querySelector('[data-review-host]'))?.page;
  page?.show?.(view);
  reviewView = view;
  render();
}
// "What the Reviewer did" (ORCH-77, renamed ORCH-1835): what the Reviewer, the Auto Reviewer and Away mode did today; each
// row says Accepted, Sent back or Answered, and one tap sends an accepted ticket back with a short note.
// A phone width keeps this card (the "All cards" aside hides there), so it sits under the deck.
const reviewSentBack = new Set();
function reviewAccepted() { return array(state?.review?.accepted).filter(a => a && typeof a.ticket === 'string'); }
async function reviewSendBack(a, note) {
  const text = String(note || '').trim();
  if (snapshot || !text) return false;
  const r = await act('ticket.changes', {ticket:a.ticket, text});
  window.orch.toast(r.ok ? 'Changes sent' : String(r.text || 'Could not send it back. Try again.').slice(0, 200), r.ok ? 'ok' : 'error');
  if (r.ok) reviewSentBack.add(a.ticket);
  return r.ok;
}
// Undo (ORCH-425): each thing the Reviewer, the Auto Reviewer or Away mode did comes back to you in one click.
const reviewUndone = new Set();
// one row per history event: the ticket plus the event's time (an accept, a send-back and a second accept differ)
function reviewRowKey(a) { return 'review-accepted-' + a.ticket + (a.question ? '-' + a.question : a.back ? '-back' : '') + (a.at ? '-' + String(a.at).replace(/[^0-9]/g, '') : ''); }
function reviewRowWord(a) {
  const who = a.auto ? (a.answer ? 'Away mode' : 'Auto Reviewer') : 'Reviewer';
  return who + ' · ' + (a.answer ? 'Answered' : a.back ? 'Sent back to the helper' : 'Accepted');
}
async function reviewUndo(a) {
  if (snapshot || !a.undo) return false;
  const args = {ticket:a.ticket};
  if (a.undo === 'answer' && a.question) args.question = a.question;
  const r = await act('review.undo', args);
  window.orch.toast(r.ok ? 'Undone: it waits for you again' : String(r.text || 'Could not undo it. Try again.').slice(0, 200), r.ok ? 'ok' : 'error');
  if (r.ok) { reviewUndone.add(reviewRowKey(a)); render(); }
  return r.ok;
}
function reviewAcceptedRow(a) {
  const key = reviewRowKey(a);
  const host = h('div', {'data-key':key});
  const undone = a.undone === true || reviewUndone.has(key);
  const sent = !undone && (a.sent_back === true || reviewSentBack.has(a.ticket));
  const accept = !a.answer && !a.back, earlier = a.earlier === true;
  const open = !accept || sent || earlier || undone || snapshot ? null : h('button', {type:'button', className:'btn outline sm', 'data-key':key + '-send'}, 'Keep working');
  const undo = !a.undo || undone || snapshot ? null : h('button', {type:'button', className:'btn ghost sm', 'data-key':key + '-undo'}, 'Undo');
  // The reason takes the full card width under the title; Send back and Undo sit on their own line below it
  // (the side column is narrow at 1280).
  const head = h('div', {className:'card-row'},
    h('div', {className:'grow'},
      h('a', {href:'#ticket/' + encodeURIComponent(a.ticket)}, clean([a.key, a.title].filter(Boolean).join(' · '))),
      h('p', {className:'meta'}, reviewRowWord(a)),
      a.why ? h('p', {className:'meta'}, clean(a.why)) : null,
      earlier ? h('p', {className:'meta'}, 'Earlier verdict: a newer one counts') : undone ? h('p', {className:'meta'}, 'Undone') : sent ? h('p', {className:'meta'}, 'Sent back') : open || undo ? h('div', {className:'row'}, open, undo) : null));
  host.append(head);
  if (undo) undo.onclick = () => reviewUndo(a);
  if (open) open.onclick = () => {
    locks.add(key);
    // The feedback box (ORCH-422): words, a pasted screenshot, a file or a voice note.
    const box = h('div', {id:key + '-box'});
    let comp = null, busy = false;
    const close = () => { if (busy) return; comp?.destroy?.(); locks.delete(key); host.replaceChildren(head); open.focus(); };
    const cancel = h('button', {type:'button', className:'btn ghost sm'}, 'Cancel');
    cancel.onclick = close;
    // CX-02: Keep working asks for paid helper work; the box says so, with the estimate when one is known
    host.replaceChildren(head, h('p', {className:'meta', 'data-key':key + '-cost'}, reviewSendBackWords(typeof ticketOf === 'function' ? ticketOf(a.ticket) : null)), box, h('div', {className:'row'}, cancel));
    if (!window.UI?.composer || typeof FEEDBACK_BOX === 'undefined') return;
    comp = window.UI.composer(box, {...FEEDBACK_BOX, label:'What should change?', placeholder:'What should change?', sendLabel:'Keep working', interrupt:false, hint:'', draftKey:'back:' + a.ticket,
      emptyError:'Write what should change, or add a file or a voice note.', dropTarget:host, dropLabel:'Drop to keep working with this', sendingText:'Sending…',
      onSend:async message => {
        busy = true;
        try {
          const kept = await ticketAttachFiles(a.ticket, message.files);
          if (!kept.ok) return kept;
          const ok = await reviewSendBack(a, ticketTalkText(message.text, kept.names));
          if (ok) { busy = false; locks.delete(key); render(); return {ok:true, text:''}; }
          return {ok:false, dropFiles:kept.names.length > 0, text:'It was not sent back. Try again.'};
        } finally { busy = false; }
      }});
    box.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); close(); } });
    comp.field.focus();
  };
  return host;
}
// W-036 / O-04: the first block of the Answered view (no longer a column under the list): every entry with its reason,
// Send back and Undo. What the Reviewer may accept is unchanged.
function reviewAcceptedCard() {
  const rows = reviewAccepted().filter(a => !a.itself);
  if (!rows.length) return null;
  return card('review-accepted', 'What the Reviewer did', '', rows.map(reviewAcceptedRow));
}
// ORCH-4904 (owner's pick B, 22 Dec): what orch did itself instead of asking a question that always gets the same answer:
// one line each (a release that waits for a security fix, a Usage rule as you said it) with its details and the one way
// back (Release anyway, Undo). A click is the person's answer; the part of orch that did it acts on it.
const reviewChosen = new Map();
async function reviewTakeBack(a, button) {
  if (snapshot || !a.undo || button.disabled) return false;
  button.disabled = true;
  const r = await act('review.undo', {ticket:a.ticket, question:a.question});
  window.orch.toast(r.ok ? clean(a.undo_label) + ': saved' : String(r.text || 'Could not save it. Try again.').slice(0, 200), r.ok ? 'ok' : 'error');
  if (r.ok) { reviewSettled.delete(a.question ? 'core:q:' + a.ticket + ':' + a.question : 'core:review:' + a.ticket); reviewChosen.set(reviewRowKey(a), a.undo_label); reviewUndone.add(reviewRowKey(a)); render(); } else button.disabled = false;
  return r.ok;
}
function reviewItselfRow(a) {
  const key = reviewRowKey(a), line = clean(a.why || ''), cut = line.indexOf(': ');
  const chosen = a.chosen || reviewChosen.get(key);
  const note = chosen ? 'You chose: ' + clean(chosen) : a.over ? 'Settled: ' + clean(a.over) : '';
  const back = !a.undo || chosen || snapshot ? null : h('button', {type:'button', className:'btn ghost sm', 'data-key':key + '-undo'}, clean(a.undo_label));
  if (back) back.onclick = () => reviewTakeBack(a, back);
  return h('div', {className:'card-row', 'data-key':key},
    h('div', {className:'grow'},
      h('p', {}, cut > 0 ? h('strong', {}, line.slice(0, cut + 1)) : null, cut > 0 ? line.slice(cut + 1) : line),
      ...array(a.facts).map(f => h('p', {className:'meta'}, clean(f))),
      h('p', {className:'meta'}, h('a', {href:'#ticket/' + encodeURIComponent(a.ticket)}, clean(a.key || 'Ticket')), note ? ' · ' + note : null)), back);
}
function reviewItselfCard() {
  const rows = reviewAccepted().filter(a => a.itself);
  return rows.length ? card('review-itself', 'Done by itself', '', rows.map(reviewItselfRow)) : null;
}
// W-043: questions that closed by themselves today because their cause is gone (a helper or orch itself took its
// own question back, with the reason): Answered says so in one line each.
function reviewClosedRows() {
  const day = v => { const d = new Date(v); return Number.isNaN(d.getTime()) ? '' : d.getFullYear() + '-' + d.getMonth() + '-' + d.getDate(); };
  const today = day(typeof now === 'function' ? now() : new Date());
  return array(state?.tickets).flatMap(t => array(t?.questions).filter(q => q && q.taken_back && typeof q.taken_back === 'object' && day(q.taken_back.at) === today).map(q => ({t, q})))
    .sort((a, b) => String(b.q.taken_back.at).localeCompare(String(a.q.taken_back.at)));
}
function reviewClosedCard() {
  const rows = reviewClosedRows();
  if (!rows.length) return null;
  return card('review-closed', 'Closed without you', '', rows.map(({t, q}) => h('div', {className:'card-row', 'data-key':'review-closed-' + t.id + '-' + q.id},
    h('div', {className:'grow'}, h('a', {href:'#ticket/' + encodeURIComponent(t.id)}, clean([t.key, t.title].filter(Boolean).join(' · '))),
      h('p', {className:'meta'}, clean(q.text || '')),
      h('p', {className:'meta'}, 'Closed by itself · ' + clean(q.taken_back.reason || 'its cause is gone'))))));
}
// W-043: a paused workspace (orch pause) is one line on top (never a card per ticket), with the click that turns it on again.
let reviewResuming = false;
async function reviewResume() {
  if (snapshot || reviewResuming) return null;
  reviewResuming = true; render();
  const r = await act('pause.resume', {});
  reviewResuming = false;
  window.orch.toast(r.ok ? 'Automation is on again' : String(r.text || 'Could not turn it on. Try again.').slice(0, 200), r.ok ? 'ok' : 'error');
  if (r.ok && state) state.paused = null;
  render();
  return r;
}
// ORCH-6431: a page that misses changes for a while (a slow page build, the last copy after a restart) says since when.
function reviewOldLine() {
  const at = snapshot || typeof stateOldAt === 'undefined' ? 0 : stateOldAt;
  return at ? h('p', {className:'meta', role:'status', 'data-key':'review-old'}, 'This page is from ' + time(new Date(at).toISOString()) + '. Newer changes are being loaded. Your answers are saved as usual.') : null;
}
function reviewPausedLine() {
  const p = state?.paused;
  if (!p || typeof p !== 'object' || snapshot) return null;
  const n = array(state.tickets).filter(t => t && t.status === 'ready').length, why = clean(p.reason || '').replace(/[.\s]+$/, '');
  const on = h('button', {type:'button', className:'btn outline sm', 'data-key':'review-paused-on', disabled:reviewResuming}, 'Turn on');
  on.onclick = reviewResume;
  return h('div', {className:'banner attn', role:'status', 'data-key':'review-paused'},
    h('p', {className:'grow'}, h('strong', {}, 'Automation is paused' + (why ? ': ' + why : '') + '.'),
      ' Nothing starts by itself.' + (n ? ' ' + n + (n === 1 ? ' ticket waits' : ' tickets wait') + ' for a helper.' : '')), on);
}
// The Auto Reviewer and Away (ORCH-425): two switches, each saves at once (only a person turns them on;
// `orch config set workflow.auto_reviewer` / `workflow.away`). Tickets with Human review needed are left alone.
// ORCH-1798 (owner, 24 Nov): both are off by default and turned on in Settings; the Review page shows the card only
// while one is on (so it can be turned off there too). Plain words that fit any workspace; the fixed list of what
// always waits (autoreview.AWAY_STAYS) stays fixed (R4.4).
const reviewSwitchBusy = new Set();
const REVIEW_SWITCHES = {
  auto:{op:'auto_reviewer.set', field:'auto_reviewer_on', action:'auto-reviewer-set', title:'Check finished work',
    meta:'When a ticket is finished, a helper checks the work against its Done when and accepts it or sends it back with the reason. Tickets with “I review the result” on wait for you.'},
  away:{op:'away.set', field:'away_on', action:'away-set', title:'Away for the night',
    meta:'Also answers open questions with the suggested answer. Anything about money, wording, sending or sharing with others, deleting, or logins and keys always waits for you.'},
  // Reviewer mode (owner, 25 Nov 2026): off = the Reviewer accepts complete work and sends open work back (each with Undo)
  propose:{op:'reviewer_mode.set', field:'reviewer_propose_on', action:'reviewer-mode-set', title:'Nothing closes by itself',
    meta:'The Reviewer only proposes: finished work it checked waits under Checked by the Reviewer, and you accept or send it back with one click.'}
};
const REVIEW_AUTO_NOTE = 'Each verdict shows in the ticket\u2019s history, and you can undo it on Review under Answered.';
function reviewSwitchRow(key, where = 'review') {
  const sw = REVIEW_SWITCHES[key], on = state?.settings?.[sw.field] === true;
  return h('div', {className:'card-row', 'data-key':where + '-auto-' + key},
    h('div', {className:'grow'}, h('h3', {}, sw.title), h('p', {className:'meta'}, sw.meta)),
    h('span', {className:'switch-text', 'aria-hidden':'true'}, on ? 'On' : 'Off'),
    h('button', {type:'button', className:'switch', role:'switch', 'aria-label':sw.title, 'aria-checked':on, 'data-key':where + '-switch-' + key, 'data-action':sw.action, disabled:snapshot || reviewSwitchBusy.has(key)}));
}
// One set of rows for both places (R4.3): the Review card and Settings > General.
function reviewAutoRows(where = 'review') {
  const s = state?.settings, idle = !!s && (s.auto_reviewer_on === true || s.away_on === true) && typeof switchIdle === 'function'
    ? switchIdle(s, s.passes_run, ['workflow.auto_reviewer', 'workflow.away'], 'Nothing is checked by itself', where + '-auto-idle', 'outline') : null;
  return [idle ? h('div', {className:'card-row', 'data-key':where + '-auto-idle-row'}, h('div', {className:'grow'}, idle)) : null, reviewSwitchRow('auto', where), reviewSwitchRow('away', where), reviewSwitchRow('propose', where),
    h('div', {className:'card-row', 'data-key':where + '-auto-note'}, h('p', {className:'meta'}, REVIEW_AUTO_NOTE))];
}
function reviewAutoOn() {
  const s = state?.settings;
  return !!s && (s.auto_reviewer_on === true || s.away_on === true || s.reviewer_propose_on === true);
}
// ORCH-4564 (owner, 19 Dec): the big card took a whole column; the Review page shows one small button at the top
// right instead, "Auto Review: On" or "Off", always (so it can be turned on here too). A click opens the same rows.
function reviewAutoMenu() {
  if (snapshot || !state?.settings) return null;
  const on = reviewAutoOn(), word = on ? 'On' : 'Off';
  // stays open while its switches save (each save draws the page again): read from the page as it is now, so it is
  // closed again when the person comes back to Review; data-keep-open: a switch click does not close it
  const open = typeof document === 'object' && document.querySelector?.('details[data-key="review-auto"]')?.open === true;
  return h('details', {className:'menu state-menu', 'data-key':'review-auto', open:open ? '' : null},
    h('summary', {className:'btn outline', 'aria-label':'Auto Review: ' + word + '. Change it', 'data-on':on ? 'true' : null, 'data-key':'review-auto-btn'},
      h('span', {className:'dot' + (on ? ' ok' : ''), 'aria-hidden':'true'}), 'Auto Review: ' + word, h('span', {className:'chev', 'aria-hidden':'true'})),
    h('div', {className:'menu-pop', role:'group', 'aria-label':'Auto Review', 'data-keep-open':'', 'data-key':'review-auto-pop'}, ...reviewAutoRows('review')));
}
async function reviewSwitch(key) {
  const sw = REVIEW_SWITCHES[key];
  if (!sw || snapshot || reviewSwitchBusy.has(key)) return null;
  reviewSwitchBusy.add(key); render();
  const r = await act(sw.op, {on:state?.settings?.[sw.field] !== true});
  reviewSwitchBusy.delete(key);
  if (!r.ok) window.orch.toast(String(r.text || 'Could not save it.').slice(0, 200), 'error');
  render();
  if (typeof document === 'object') document.querySelector?.('[data-key="review-switch-' + key + '"]')?.focus();  // the keyboard stays on the switch
  return r;
}
// ORCH-1616 (owner's look stop: the badge said 4 above a page that listed 3): the Review page lists everything the
// needs-you number counts. The cards show most of it; what has no card of its own (a helper that waits for an OK on
// its screen, ORCH-1358; a question or a result orch has no card for yet) is listed above the cards, so the badge,
// the heading and what the page shows are the same count.
function reviewExtraRows() {
  if (!state || typeof needsToday !== 'function') return [];
  let n;
  try { n = reviewNeeds(); } catch (e) { return []; }
  const carded = new Set(reviewCards().map(c => c && (c.ticket || c.ticketId)).filter(Boolean));
  const out = [], seen = new Set(), add = (t, what, text) => {
    if (!t || carded.has(t.id) || seen.has(what + ':' + t.id)) return;
    seen.add(what + ':' + t.id); out.push({t, what, text});
  };
  // ORCH-1643: plain words (the helper asks in its session, there is nothing more to say about where)
  array(n.screenRows).forEach(r => add(r.ticket, 'screen', 'Waits for your answer.'));
  // ORCH-1687: a helper that could not start is in the number (Home's Try again row), so it is listed here too
  array(n.failed).forEach(([t, sf]) => add(t, 'failed', clean(sf?.text || '')));
  // orch's own count lists questions (with their id) and results (without one); an older core: Home's rows and results
  for (const it of array(n.askedItems)) {
    const t = ticketOf(it.ticket), q = it.question ? array(t?.questions).find(x => x && x.id === it.question && x.answer == null) : null;
    if (!it.question && it.start) continue;  // listed above as a helper that could not start (n.failed)
    // work that stopped is Home's row (#2385), never "A result to check"; its stuck card is the card (carded above). The core
    // can count a stop Home has no row for (ORCH-2339): that one is listed here, so the badge and the heading still add up
    if (window.DashHelpers.workStopped(it)) { add(t, 'stopped', 'Work stopped. Open the ticket to see where.'); continue; }
    if (!it.question && n.fromCore) add(t, 'result', 'A result to review.');
    else add(t, 'question', q ? clean(q.text) : 'Waits for your answer.');
  }
  if (!n.fromCore) array(n.review).filter(t => !n.unsure?.has?.(t.id)).forEach(t => add(t, 'result', 'A result to review.'));
  return out;
}
// ORCH-1643: a question with two or three choices (a helper's on its screen too, when its ticket carries it) is answered in its row with one click: the same question card as the
// live pane (liveAskFill, pages/live-layer.js), mounted after the paint (mountReview). Anything else keeps one line.
function reviewOneClick(r) {
  // a helper that waits on its screen whose ticket carries the open question with its choices: the same card
  if (!['question', 'screen'].includes(r.what) || typeof liveAskFill !== 'function' || typeof liveAskModel !== 'function' || snapshot) return false;
  const q = liveAskModel(r.t);
  return !!q && q.plain && q.options.length >= 2 && q.options.length <= 3;
}
// W-038: a group on screen (Quick look, Short decision, Take your time) shows only its cards; what has no card of its
// own belongs to Waiting (all) and stays out of the group
let reviewGroup = '';
function reviewGroupFollow(page) {
  const g = page?.group || '';
  if (g === reviewGroup) return false;
  reviewGroup = g;
  if (reviewExtraRows().length) setTimeout(render, 0);
  return true;
}
function reviewExtraCard() {
  const rows = reviewGroup ? [] : reviewExtraRows();
  if (!rows.length) return null;
  const live = typeof window.LiveLayer?.open === 'function' && typeof liveFocusOn === 'function' && liveFocusOn();
  const act = r => r.what === 'screen' && live
    ? h('button', {type:'button', className:'btn outline sm', 'data-review-screen':r.t.id, 'data-key':'review-extra-open-' + r.t.id}, 'Answer')
    : h('a', {className:'btn outline sm', href:'#ticket/' + encodeURIComponent(r.t.id), 'data-key':'review-extra-open-' + r.t.id}, r.what === 'result' ? 'Review' : r.what === 'failed' ? 'Open' : 'Answer');
  return card('review-extra', 'Also waiting for you', '',
    rows.map(r => reviewOneClick(r)
      ? h('div', {className:'card-row', 'data-key':'review-extra-' + r.t.id, 'data-what':r.what},
        h('div', {className:'grow'}, h('strong', {}, window.DashHelpers.keyTag(r.t, h), clean(r.t.title)),
          h('div', {className:'live-ask', 'data-review-ask':r.t.id, 'data-key':'review-ask-' + r.t.id})))
      : h('div', {className:'card-row', 'data-key':'review-extra-' + r.t.id, 'data-what':r.what},
        h('div', {className:'grow'}, h('strong', {}, window.DashHelpers.keyTag(r.t, h), clean(r.t.title)),
          h('p', {className:'meta'}, r.text)), act(r))));
}
// ORCH-1804 (draft for the owner's pick): "Open ticket" on a card shows its ticket beside the deck (#review?ticket=<id>),
// so Review stays where it is. The panel is the ticket page itself (detail(), pages/ticket.js), on the left in place of
// All cards; Close or Back hides it, "Open full page" goes to #ticket/<id>. While it is open it follows the card on screen.
const REVIEW_TICKET = /^t_[a-z0-9]{6,16}$/;
// the parts of the Review address after '?', as written (card=..., ticket=...)
function reviewQuery() {
  const full = typeof location === 'undefined' ? '' : String(location.hash || ''), at = full.indexOf('?');
  return at < 0 ? [] : full.slice(at + 1).split('&').filter(Boolean);
}
function reviewTicketId() {
  const part = reviewQuery().find(p => p.startsWith('ticket=')), id = part ? part.slice(7) : '';
  return REVIEW_TICKET.test(id) ? id : '';
}
// the Review address with this ticket beside the deck ('' = closed); the card the page opened on (?card=) stays.
// ORCH-2185: tab (chat | helper, the Ticket tab is the plain address) and term (a plain terminal Run it started)
function reviewTicketHref(id, tab = '', term = '') {
  const rest = reviewQuery().filter(p => !/^(ticket|tab|term)=/.test(p));
  if (REVIEW_TICKET.test(String(id || ''))) {
    rest.push('ticket=' + id);
    if (REVIEW_TABS.includes(tab) && tab !== 'ticket') rest.push('tab=' + tab);
    if (tab === 'helper' && REVIEW_TICKET.test(String(term || ''))) rest.push('term=' + term);
  }
  return (reviewScope ? '#space/' + reviewScope + '/review' : '#review') + (rest.length ? '?' + rest.join('&') : '');
}
// ORCH-3005 (docs/wording.md: one Later on a Review card, the choices under it are times only): a ticket's own question
// card gets times under Later (Tomorrow, Next Monday, In a week, When I bring it back, Pick a day); each parks its
// ticket (ORCH-2431, the old "Not now"), so the card leaves Review with it. Pick a day asks for the day first (keep: the
// card stays until then). A result to check or a stuck ticket keeps the plain Later (back of the list).
function reviewLaterDays(it) {
  const id = String(it?.id || ''), t = it?.ticketId ? ticketOf(it.ticketId) : null;
  if (!t || !(it.joint || id.startsWith('core:q:')) || typeof parkUntil !== 'function' || typeof waitChoices !== 'function') return null;
  const park = at => () => parkUntil(ticketOf(t.id), at);
  return [...waitChoices().map(([label, at]) => ({label, onPick:park(at)})), {label:'When I bring it back', onPick:park(null)},
    ...(typeof askNotNow === 'function' ? [{label:'Pick a day', keep:true, onPick:() => askNotNow(ticketOf(t.id))}] : [])];
}
// ---- ORCH-2185 (Focused review D, behind workflow.decision_first): the panel beside the card has three tabs ----
// Ticket (the ticket page, as before), Chat (the ticket's chat with its message box; "Ask about this" in the card's
// More opens it with "About: <the decision>" in the box) and "What the helper does" (the helper's live screen,
// watching until "Let me type"; "Terminal" when the plain terminal's typing setting is on). It follows the card on
// screen and keeps its tab. Run it on a sign-in card shows the plain terminal there. A phone keeps the live layer.
const REVIEW_TABS = ['ticket', 'chat', 'helper'];
const reviewPanelTabsOn = () => !snapshot && state?.settings?.decision_first_on === true;
const reviewQueryPart = k => { const p = reviewQuery().find(x => x.startsWith(k + '=')); return p ? p.slice(k.length + 1) : ''; };
function reviewPanelTab() {
  const tab = reviewQueryPart('tab');
  return reviewPanelTabsOn() && REVIEW_TABS.includes(tab) ? tab : 'ticket';
}
const reviewPanelTerm = () => { const id = reviewQueryPart('term'); return REVIEW_TICKET.test(id) ? id : ''; };
const reviewHelperWord = () => state?.settings?.terminal_typing_on === true ? 'Terminal' : 'What the helper does';
// a helper with a live screen works on this ticket now (a one-step helper has none)
const reviewHelperLive = t => { const run = t ? state?.runs?.[t.id] : null; return !!(run?.running && run.claim?.mode !== 'oneshot'); };
let reviewCurrentTicket = '';        // the ticket of the card on screen (Run it opens its panel)
function reviewTabsNav(id, tab) {
  return h('nav', {className:'segmented review-ticket-tabs', 'aria-label':'Show', 'data-key':'review-ticket-tabs'},
    [['ticket', 'Ticket'], ['chat', 'Chat'], ['helper', reviewHelperWord()]].map(([k, word]) =>
      h('a', {className:'btn sm', href:reviewTicketHref(id, k, k === 'helper' && tab === 'helper' ? reviewPanelTerm() : ''), 'aria-current':k === tab ? 'true' : null, 'data-key':'review-tab-' + k}, word)));
}
// Chat: the ticket's one conversation (pages/onechat.js); a question is answered on the card, the chat says so.
function reviewPanelChat(t) {
  return typeof oneChat === 'function' ? oneChat(t, 'review') : h('p', {className:'meta'}, 'The chat is not here.');
}
// What the helper does: the helper's live screen (or the plain terminal Run it started), mounted after the paint.
function reviewPanelHelper(t) {
  const term = reviewPanelTerm();
  if (term) return h('div', {className:'review-panel-term', 'data-review-term':term, 'data-review-plain':'yes', 'data-key':'review-term-' + term});
  if (reviewHelperLive(t)) return h('div', {className:'review-panel-term', 'data-review-term':t.id, 'data-key':'review-term-' + t.id});
  return h('div', {className:'empty-state', 'data-key':'review-helper-none'},
    h('strong', {}, 'No helper works on this now'),
    h('p', {}, 'What it did is on the Ticket tab. Write in Chat and a helper starts and reads it.'),
    h('a', {className:'btn outline sm', href:reviewTicketHref(t.id, 'chat'), 'data-key':'review-helper-chat'}, 'Open Chat'));
}
// "Ask about this" and "Watch the helper" in a decision-first card's More menu (UI.swipeDeck o.moreItems)
function reviewMoreItems(it) {
  const id = String(it?.ticketId || '');
  if (!reviewPanelTabsOn() || !REVIEW_TICKET.test(id)) return [];
  const out = [{label:'Ask about this', icon:'comment', key:'review-ask-' + id, href:reviewTicketHref(id, 'chat'), onClick:() => reviewAsk(it)}];
  if (reviewHelperLive(ticketOf(id))) out.push({label:'Watch the helper', icon:'code', key:'review-watch-' + id, href:reviewTicketHref(id, 'helper')});
  return out;
}
// ORCH-6882: one click from a card to its ticket's live view, full screen on the chat (before: Open ticket, Open in
// Live, Full screen). The same pane the ticket page opens; a stopped helper shows its kept chat.
function reviewLiveButton(it) {
  const id = String(it?.ticketId || '');
  if (!REVIEW_TICKET.test(id) || !liveFocusOn() || !liveLayerPage()) return null;
  return {label:'Open in ' + liveLayerName(), onClick:() => {
    const from = window.LiveLayer.mode;  // leaving full screen goes back to this
    liveViewSet(id, 'chat');
    window.LiveLayer.open(id, true);
    window.LiveLayer.place('full', from);
  }};
}
// Ask about this: the panel's message box starts with "About: <the decision>" (never over words already typed)
function reviewAsk(it) {
  const id = it.ticketId, q = clean(it.text || it.title || '').replace(/\s+/g, ' ').trim();
  const words = 'About: ' + (q.length > 160 ? q.slice(0, 159) + '…' : q) + '\n';
  if (typeof oneChatAsk === 'function') oneChatAsk(id, words);
}
// Run it on Review with the panel: the terminal shows in the panel's helper tab beside the card (true), not on a phone
function reviewPanelRun(term, ticket) {
  const id = REVIEW_TICKET.test(String(ticket || '')) ? ticket : reviewCurrentTicket;
  if (!reviewPanelTabsOn() || !REVIEW_TICKET.test(String(id || '')) || typeof route !== 'function' || !reviewOnPage()) return false;
  if (typeof liveLayerPhone === 'function' && liveLayerPhone()) return false;
  location.hash = reviewTicketHref(id, 'helper', term);
  return true;
}
// After the paint: the panel's terminal (once per host; the paint leaves a mounted host alone)
function mountReviewPanel(main) {
  main.querySelectorAll('[data-review-term]').forEach(host => {
    if (mounts.has(host)) return;
    const id = host.dataset.reviewTerm, plain = host.dataset.reviewPlain === 'yes';
    mounts.set(host, {destroy() {}});
    const shown = window.LiveTerm?.mount ? window.LiveTerm.mount(host, id, plain ? 'Plain terminal' : 'the helper', plain) : false;
    if (!shown) host.append(h('p', {className:'meta', 'data-key':'review-term-elsewhere'}, window.LiveTerm?.mount ? 'This screen is open in the live view. Close it there to watch it here.' : 'The live screen is not here.'));
  });
}
function reviewTicketPanel(id) {
  if (!id || snapshot || typeof detail !== 'function') return null;
  const t = ticketOf(id), body = t ? detail(t) : typeof missingTicket === 'function' ? missingTicket(id) : null;
  // one h1 on the page (Review's): the ticket's own title reads as a heading inside the panel
  body?.querySelectorAll?.('h1').forEach(n => n.setAttribute('aria-level', '2'));
  const tabs = reviewPanelTabsOn() && t, tab = tabs ? reviewPanelTab() : 'ticket';
  const shown = tab === 'chat' ? reviewPanelChat(t) : tab === 'helper' ? reviewPanelHelper(t) : body;
  return h('aside', {className:'card review-ticket', 'data-key':'review-ticket', 'aria-label':'Ticket', 'data-tab':tabs ? tab : null},
    h('div', {className:'review-ticket-h'}, tabs ? reviewTabsNav(id, tab) : h('h2', {}, 'Ticket'),
      // with the tabs a small icon (the row is full); on Chat it opens the whole chat
      tabs ? h('a', {className:'btn ghost icon sm', href:(tab === 'chat' ? '#chat/' : '#ticket/') + encodeURIComponent(id), 'aria-label':'Open full page', title:'Open full page', 'data-key':'review-ticket-full'}, iconEl('external'))
        : h('a', {className:'btn ghost sm', href:'#ticket/' + encodeURIComponent(id), 'data-key':'review-ticket-full'}, 'Open full page'),
      h('a', {className:'btn ghost icon sm', href:reviewTicketHref(''), 'aria-label':'Close ticket', title:'Close', 'data-key':'review-ticket-close'}, iconEl('x'))),
    h('div', {className:'review-ticket-b', 'data-key':'review-ticket-' + id + (tab === 'ticket' ? '' : '-' + tab)}, shown));
}
// the panel follows the card on screen: a new card (answered, Later, a click in All cards) shows its own ticket
function reviewTicketFollow(deck) {
  const open = reviewTicketId(), it = deck && !deck.picking ? array(deck.items)[deck.index] : null;
  if (it && !deck.answers?.[it.id] && REVIEW_TICKET.test(String(it.ticketId || ''))) reviewCurrentTicket = it.ticketId;
  if (!open || !it || deck.answers?.[it.id] || !REVIEW_TICKET.test(String(it.ticketId || '')) || it.ticketId === open) return false;
  history.replaceState(history.state, '', reviewTicketHref(it.ticketId, reviewPanelTab()));  // the same tab (ORCH-2185)
  setTimeout(render, 0);
  return true;
}
const reviewPhone = () => !snapshot && typeof matchMedia === 'function' && matchMedia('(max-width:720px)').matches;
let reviewDrawnPhone = false;
let reviewDrawnRoom = true;
let reviewDrawnNarrow = null;  // how the page was last drawn (the layout watcher below draws again only on a change)
// ORCH-4412, draft D: the main Review's "In Spaces" block, one row per Space that waits ("World Trip 2027 · 3 waiting ›"),
// under the Needs you list (wide) or right under the card's answers (narrow); a row opens that Space's Review.
function reviewInSpaces() {
  const list = reviewScope || snapshot || typeof spacesWaiting !== 'function' ? [] : spacesWaiting();
  if (!list.length) return null;
  return h('section', {className:'card in-spaces', 'aria-label':'In Spaces', 'data-key':'review-in-spaces'},
    h('header', {className:'card-h'}, h('h2', {}, 'In Spaces')),
    list.map(({space:sp, n}) => h('a', {className:'card-row in-spaces-row', href:'#space/' + sp.id + '/review', 'aria-label':clean(sp.name) + ', ' + n + ' waiting. Open its Review', 'data-key':'review-in-space-' + sp.id},
      h('span', {className:'grow'}, h('span', {className:'nav-sub-ic', 'aria-hidden':'true'}, sp.icon || '•'), ' ' + clean(sp.name)),
      h('span', {className:'meta in-spaces-go'}, n + ' waiting', iconEl('chevron-right')))));
}
function reviewPage(scope = '') {
  const phone = reviewDrawnPhone = reviewPhone();
  if (reviewScope !== scope) { reviewScope = scope; reviewOddSince = 0; }
  const open = snapshot ? '' : reviewTicketId(), narrow = reviewDrawnNarrow = reviewNarrow(), answered = (reviewView = reviewViewNow()) === 'answered';
  const room = reviewDrawnRoom = reviewTilesRoom();  // always noted: the layout watcher compares with it
  // the page's own list: an aside beside the card (wide), or a card after it in the same scroll (narrow). The kit's
  // deck.drawList with its Compare button is not used any more (O-06).
  const queue = () => h('div', {className:'review-queue', 'data-review-queue':''});
  const side = narrow ? null : h('aside', {className:'card review-side', 'data-key':'review-side', 'data-review-side':'', 'aria-label':'Needs you'}, queue());
  const next = narrow ? h('section', {className:'card', 'data-key':'review-next', 'data-review-next':'', 'data-review-side':'', 'aria-label':'Needs you', hidden:true}, queue()) : null;
  // Same order in every layout (W-036): the card with its buttons, the list, the Reviewer's line. What has no card of
  // its own is listed after the card (W-039: never pushed in above the decision); the Reviewer's history and what
  // closed by itself are the first blocks of Answered (O-04).
  // With no card at all there is no decision to keep on top: what waits is listed first and the empty deck's "No other
  // cards" comes after it (else that filler pushed the waiting questions out of reach over a bottom panel).
  // each scope has its own deck: a host of another scope is a new mount (the old one is destroyed with its node)
  const spaces = answered ? null : reviewInSpaces(), own = scope ? '-' + scope : '';
  const main = h('div', {className:'review-main stack', 'data-key':'review-main'},
    h('div', {'data-review-nav':'', 'data-key':'review-nav' + own}),
    answered ? reviewItselfCard() : null, answered ? reviewAcceptedCard() : null, answered ? reviewClosedCard() : null,
    !answered && reviewExtraFirst() ? reviewExtraCard() : null,
    h('div', {'data-review-host':'', 'data-key':'review-host' + own}),
    narrow ? spaces : null,
    !answered && !reviewExtraFirst() ? reviewExtraCard() : null, answered ? null : next);
  const rail = h('div', {className:'stack review-rail', 'data-key':'review-rail'}, side, narrow ? null : spaces);
  return fragment(
    // ORCH-4905 (owner picked A, 22 Dec): on a phone the card comes first; the title, the tabs and Auto Review stand in
    // the sheet the row above the card opens (the kit's UI.reviewBar). The heading stays for screen readers.
    scope ? null : phone ? h('h1', {className:'sr-only', 'data-key':'heading-phone'}, 'Review') : heading('Review', reviewSubtitle(), {actions:reviewAutoMenu()}),
    scope ? null : reviewPausedLine(),
    reviewOldLine(),
    scope || narrow || answered || !room ? null : reviewWaitsTiles(),
    // The card comes before the list in the page in every layout, so Tab reaches the decision first (W-036). Wide: the
    // master still stands the list on the left; an open ticket takes the list's place (ORCH-1804). Narrow: one column.
    h('div', {className:'review-layout' + (open ? ' with-ticket' : ''), 'data-key':'review-layout', 'data-narrow':narrow ? 'yes' : null},
      open ? reviewTicketPanel(open) : null, main, rail));
}
// What has no card is listed first only while the page has no card at all (see reviewPage); with a card it comes after it.
const reviewExtraFirst = () => !reviewOwnCards().length;
// FX-04: results whose pull request is on its way in (in the merge queue, or its checks only just passed) have no card
// here: one quiet line under the list.
function reviewQueueLine() {
  const n = reviewScope ? 0 : array(state?.counts?.needs_you?.queue).length;
  return n ? h('p', {className:'meta grow', 'data-key':'review-queue-line'}, window.DashHelpers.mergeWaitWords(n, state.counts.needs_you.queue_since, now().getTime())) : null;
}
function reviewSetWaiting(main, deck) {
  reviewWaiting = deck ? array(deck.items).reduce((n, it) => n + (deck.answers?.[it.id] ? 0 : reviewWeigh(it)), 0) : null;
  const sub = main.querySelector('[data-key="heading"] p.muted');
  if (sub && sub.textContent !== reviewSubtitle()) sub.textContent = reviewSubtitle();
}
// ORCH-4802: the card group on screen (or Answered) stands in the address, so Back and a reload come back to it
function reviewKeepGroup(name) {
  if (typeof route !== 'function' || !reviewOnPage()) return;
  const rest = reviewQuery().filter(p => !p.startsWith('group='));
  if (name) rest.push('group=' + name);
  history.replaceState(history.state, '', (reviewScope ? '#space/' + reviewScope + '/review' : '#review') + (rest.length ? '?' + rest.join('&') : ''));
}
// Mount the kit page once per host (render() calls this after every reconcile; the mounted host is left alone).
function mountReview(main) {
  if (reviewMain !== main) reviewOddSince = 0;  // a new visit starts its wait afresh
  reviewMain = main;
  // the list's place and the place of the Waiting / Answered switch are filled once and left alone by the paint
  main.querySelectorAll('[data-review-side],[data-review-nav]').forEach(s => { if (!mounts.has(s)) mounts.set(s, {destroy() {}}); });
  // a list place the paint just made (the window crossed a width, the right panel opened) is drawn from the deck on screen
  main.querySelectorAll('[data-review-queue]').forEach(q => {
    if (!q.childNodes?.length && reviewDeck) reviewDrawSide(q, reviewDeck);
    else if (q.dataset?.reviewLines != null && q.dataset.reviewLines !== reviewListLines()) reviewDrawSide(q, reviewDeck, false);
  });
  reviewKeepPlace(main);
  // the one-click question rows: the paint leaves a mounted host alone; its card redraws only when the question changes
  main.querySelectorAll('[data-review-ask]').forEach(box => {
    if (!mounts.has(box)) mounts.set(box, {destroy() {}});
    if (typeof liveAskFill === 'function') liveAskFill(box, box.dataset.reviewAsk);
  });
  main.querySelectorAll('[data-review-host]').forEach(host => {
    if (mounts.has(host) || !window.UI?.reviewPage) return;
    const queue = () => main.querySelector('[data-review-queue]');  // looked up at each change: a narrow page has another place
    const nav = main.querySelector('[data-review-nav]') || undefined;
    const want = /[?&]card=([^&]+)/.exec(typeof location === 'undefined' ? '' : location.hash || '');  // the ticket page's "Look and answer" opens this card
    let startId = null;
    try { startId = want ? decodeURIComponent(want[1]) : null; } catch (_) { /* a cut-off address: no card to open */ }
    // ORCH-4802: Home's Comment (&comment=1) opens the card with the comment box open. It waits until that card is on
    // screen (the deck can draw late) and then leaves the address, so a reload or Back does not open the box again
    let comment = startId && /[?&]comment=1/.test(location.hash) ? startId : null;
    const openComment = deck => {
      if (!comment || deck?.items[deck.index]?.id !== comment) return;
      comment = null;
      history.replaceState(history.state, '', String(location.hash).replace('&comment=1', ''));
      deck.openComment();
    };
    // with helpers waiting on their screen (listed above the deck) the empty deck does not say "Nothing waits for you"
    // ORCH-1643: never "No cards to check" beside things that wait: the list above says it all
    // ORCH-3780: a workspace with no tickets yet has nothing answered either: the step is New ticket, not See answers
    const empty = () => reviewExtraRows().length ? {title:'No other cards', text:'What waits for you is listed ' + (reviewExtraFirst() ? 'above.' : 'below.')}
      : !snapshot && reviewNoTickets() ? {step:{label:'New ticket', href:'#new'}} : null;
    // nav: the switch stands above the Reviewer's blocks of Answered; compare:false: no Compare in the kit's own lists (O-06)
    const page = window.UI.reviewPage(host, reviewApi(), {poll:3000, nav, phoneBar:!snapshot, barText:() => reviewScope ? '' : reviewSubtitle(), barMenu:() => reviewScope ? null : reviewAutoMenu(), compare:false, empty, extra:() => reviewExtraRows().length, startId, group:(reviewQuery().find(p => p.startsWith('group=')) || '').slice(6), onGroup:reviewKeepGroup, onChange:deck => { reviewDrawSide(queue(), deck); reviewSetWaiting(main, deck); reviewTicketFollow(deck); reviewGroupFollow(mounts.get(host)?.page); openComment(deck); }, ticketHref:id => '#ticket/' + encodeURIComponent(id), ticketPanel:snapshot ? undefined : id => reviewTicketHref(id), laterDays:snapshot ? undefined : reviewLaterDays, decisionFirst:() => state?.settings?.decision_first_on === true, moreItems:snapshot ? undefined : reviewMoreItems, liveButton:snapshot ? undefined : reviewLiveButton});
    mounts.set(host, {destroy() { reviewWaiting = null; reviewDeck = null; reviewListFrom = 0; reviewListAll = false; reviewListCur = ''; reviewListShut = ''; reviewListHeld = false; reviewListOpen.clear(); reviewPanelWas = null; reviewMotionWas = null; reviewPanelGoing = null; reviewMainFrom = null; reviewGroup = ''; page.destroy(); }, page});
  });
  main.querySelectorAll('[data-review-host]').forEach(host => mounts.get(host)?.page?.syncBar?.());  // the phone's row and its sheet follow each paint (a switch saved)
  mountReviewPanel(main);
}
// W-039: opening or closing the ticket beside the card keeps the page where it is (the shell scrolls a changed address
// to the top), the keyboard goes to the panel's Close and back to the card, and Esc closes the panel.
let reviewKeepY = null, reviewPanelWas = null;  // null: the page was just opened (a link straight to a ticket moves no keyboard place)
function reviewKeepPlace(main) {
  const open = snapshot ? '' : reviewTicketId();
  if (reviewKeepY != null && typeof window !== 'undefined' && typeof window.scrollTo === 'function') {
    const keep = reviewKeepY; reviewKeepY = null;
    // only the paint that follows the click at once (a click that changed nothing must not pull a later paint back)
    if (Date.now() - keep.at < 1500) reviewPutBack(keep.y);
  }
  reviewMotion(main, open);
  if (open !== reviewPanelWas) {
    // the keyboard moves only when the panel opens or closes; a panel that follows the next card leaves it on the deck
    const to = reviewPanelWas == null ? '' : open && !reviewPanelWas ? '[data-key="review-ticket-close"]' : !open && reviewPanelWas ? '[data-review-host] .swipe-more summary' : '';
    reviewPanelWas = open;
    if (to) setTimeout(() => (main.querySelector(to) || main.querySelector('#deck'))?.focus({preventScroll:true}), 0);
  }
}
// ORCH-3354: puts the page back at y after the shell's own scroll at the end of this paint. On a slow machine the
// shell's scroll can land after the first try, and a ticket panel that is still short cuts the scroll off until its
// content arrives, so it tries again for about a second; it stops as soon as the person scrolls, taps or types.
const REVIEW_PUT_BACK_MS = [0, 50, 150, 300, 600, 1000];
function reviewPutBack(y) {
  let theirs = false;
  const stop = () => { theirs = true; };
  const ways = ['wheel', 'touchstart', 'pointerdown', 'keydown'];
  const listen = typeof window.addEventListener === 'function';
  if (listen) ways.forEach(w => window.addEventListener(w, stop, {passive:true, capture:true}));
  REVIEW_PUT_BACK_MS.forEach((ms, i) => setTimeout(() => {
    if (!theirs && Math.abs((window.scrollY || 0) - y) > 1) window.scrollTo(0, y);
    if (listen && i === REVIEW_PUT_BACK_MS.length - 1) ways.forEach(w => window.removeEventListener(w, stop, {capture:true}));
  }, ms));
}
// W-039 improved 28 Nov (owner: "add some animation when open something"): what a person opens on Review comes in
// with the master's motion and nothing else moves. The ticket slides in from the list's side into the list's place
// (on one column from below) and slides back out the same way on Close or Esc while the list fades back; a new ticket
// beside the card, a panel tab (Ticket / Chat / What the helper does) and the blocks of Answered fade in a few px.
// Only after a click or a key (never on the page's first paint, a refresh or a poll); still with reduced motion.
let reviewPanelGoing = null, reviewMotionWas = null;  // {node, rect, x, y}: the panel a Close or Esc is taking away
// The card beside it (improved again 28 Nov): the ticket is wider than the list, so the card's column moves when the
// ticket opens or closes. It glides from where it stood to where it stands now (the master's flip, slide only) and
// never jumps. Where it stood is measured at the click or key, in page coordinates (the shell scrolls while it paints).
let reviewMainFrom = null;  // {left, top, width, height, at}
function reviewMainTake() {
  const m = typeof document === 'object' && document.querySelector ? document.querySelector('[data-key="review-main"]') : null;
  const r = m?.getBoundingClientRect?.();
  reviewMainFrom = r?.width ? {left:r.left, top:r.top + (window.scrollY || 0), width:r.width, height:r.height, at:Date.now()} : null;
}
function reviewPanelWay() { return reviewNarrow() ? {x:0, y:8} : {x:-16, y:0}; }
function reviewPanelTake() {
  const p = typeof document === 'object' && document.querySelector ? document.querySelector('[data-key="review-ticket"]') : null;
  const r = p?.getBoundingClientRect?.();
  reviewPanelGoing = p && r?.width ? {node:p.cloneNode(true), rect:r, at:Date.now(), ...reviewPanelWay()} : null;
}
function reviewMotion(main, open) {
  const was = reviewMotionWas, now = {open, tab:open ? reviewPanelTab() : '', view:reviewView};
  reviewMotionWas = now;
  const o = window.orch;
  if (!was || !o?.reveal) return false;
  const panel = main.querySelector('[data-key="review-ticket"]'), side = main.querySelector('[data-key="review-side"]');
  const from = reviewMainFrom; reviewMainFrom = null;
  if (!!open !== !!was.open && from && Date.now() - from.at < 1500 && o.flip && !reviewNarrow())
    o.flip(main.querySelector('[data-key="review-main"]'), {left:from.left, top:from.top - (window.scrollY || 0), width:from.width, height:from.height}, {scale:false});
  if (open && !was.open && panel) o.reveal(panel, {panel:true, ...reviewPanelWay()});
  else if (open && panel && (open !== was.open || now.tab !== was.tab)) o.reveal(panel.querySelector('.review-ticket-b') || panel, {y:4});
  if (!open && was.open) {
    const g = reviewPanelGoing; reviewPanelGoing = null;
    if (g && Date.now() - g.at < 1500 && o.leave) o.leave(g.node, g.rect, main.querySelector('.review-layout') || document.body, {x:g.x, y:g.y});
    if (side) o.reveal(side, {y:0});
  }
  if (now.view !== was.view) main.querySelectorAll('[data-key="review-itself"],[data-key="review-accepted"],[data-key="review-closed"]').forEach(n => o.reveal(n, {y:4}));
  return true;
}
function reviewCloseTicket() {
  if (typeof location === 'undefined' || !reviewTicketId()) return false;
  reviewPanelTake(); reviewMainTake();
  reviewKeepY = {y:typeof window !== 'undefined' ? window.scrollY || 0 : 0, at:Date.now()};
  location.hash = reviewTicketHref('');
  return true;
}
if (typeof document !== 'undefined' && document.addEventListener) {
  // a click that opens, closes or changes the ticket beside the card: remember where the page stands
  document.addEventListener('click', e => {
    // ORCH-5456: in a Space's Review the same links start with #space/<id>/review (reviewTicketHref)
    const a = e.target.closest?.('a[href^="#review"],a[href^="#space/"][href*="/review"]');
    if (a && typeof route === 'function' && reviewOnPage() && (/[?&]ticket=/.test(a.getAttribute('href')) || reviewTicketId())) { reviewKeepY = {y:window.scrollY || 0, at:Date.now()}; reviewMainTake(); }
    if (a && a.closest('[data-key="review-ticket-close"]')) reviewPanelTake();  // W-039: it leaves the way it came
    // ORCH-4905: the phone's sheet stands outside the page area whose clicks the shell reads, so its switches save here
    const sw = e.target.closest?.('[data-review-sheet] [data-key^="review-switch-"]');
    if (sw && !sw.disabled) reviewSwitch(sw.dataset.key.slice('review-switch-'.length));
    // Waiting / Answered (also the empty page's "See answers"): the page's own blocks follow the view on screen
    if (e.target.closest?.('[data-review-nav],[data-review-host],[data-review-sheet]')) setTimeout(() => { if (reviewViewNow() !== reviewView && typeof route === 'function' && reviewOnPage()) render(); }, 0);
  }, true);
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || e.defaultPrevented || typeof route !== 'function' || !reviewOnPage() || !reviewTicketId()) return;
    // Esc first closes what is open on top (a dialog, a menu, a sheet of the card) and leaves a text field alone
    if (window.LiveLayer?.mode === 'full' || document.querySelector('dialog[open]') || e.target.closest?.('textarea,input,select,[contenteditable],details[open],[role="menu"],[role="listbox"],.swipe-viewer,.swipe-sheet')) return;
    if (reviewCloseTicket()) e.preventDefault();
  });
}
// The list changes its place when the page area crosses a width or the right panel opens beside it. The shell writes
// its marks again at every paint (pages/live-layer.js liveLayerPad), and a watcher sees every write: the page is drawn
// again only when the layout really differs from the one on screen, so a paint can never start the next paint.
function reviewLayoutChanged() {
  if (typeof route !== 'function' || typeof render !== 'function' || !reviewOnPage() || reviewDrawnNarrow == null) return false;
  if (reviewNarrow() === reviewDrawnNarrow && reviewPhone() === reviewDrawnPhone && reviewTilesRoom() === reviewDrawnRoom) return false;
  render();
  return true;
}
if (typeof window !== 'undefined' && typeof document !== 'undefined' && document.body) {
  if (typeof matchMedia === 'function') matchMedia('(max-width:720px)').addEventListener?.('change', reviewLayoutChanged);
  if (typeof MutationObserver === 'function') new MutationObserver(reviewLayoutChanged).observe(document.body, {attributes:true, attributeFilter:['data-live-narrow', 'data-live-stack', 'style']});
}
// Answer on a helper that asks on its screen: its session opens in the live layer over the Review page
if (typeof document !== 'undefined' && document.addEventListener) {
  document.addEventListener('click', e => {
    const b = e.target.closest?.('[data-review-screen]');
    if (b && typeof window.LiveLayer?.open === 'function') window.LiveLayer.open(b.dataset.reviewScreen);
  });
}
// A new state (a card arrived, one was answered elsewhere): the open page reads it at once, not at its next tick.
if (typeof window !== 'undefined' && window.addEventListener) {
  window.addEventListener('orch:state', () => {
    if (typeof mounts === 'undefined') return;
    for (const m of mounts.values()) m.page?.tick?.();
  });
}
