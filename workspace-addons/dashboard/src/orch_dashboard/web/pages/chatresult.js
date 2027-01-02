'use strict';
// The review card inside a ticket's chat (ORCH-7008, the step all three chat drafts share): a finished ticket that waits
// for the person shows its result as one row of its conversation, at the time it came: a small picture, what you got,
// Later and Done. Written below it, in the chat's own box, the words go to the helper as always.
//   - the card is the Review page's own (state.review.cards, UI.review.mapCard) and Done is its own answer (review.js
//     reviewApi: hold, answer, release), with the same Undo time as a question answered in the chat
//   - finished, it is one line with Open again
//   - Later is the Review page's Later: the card still waits; here it folds to one line until Show
//   - a page that shows the result beside the chat (Review, the ticket's page) keeps it there: never twice on one page
const chatResultId = id => 'core:review:' + id;

// What the kit's card shows (UI.chatResult), from a Review card: raw = the row of `orch review list`, it = mapCard(raw).
// The card's own words that name Review's button ("Keep working") stay on Review.
function chatResultView(raw, it, when = '') {
  const card = raw?.card || {}, steps = Array.isArray(it?.preview?.steps) ? it.preview.steps : [];
  const got = it?.parts?.length ? it.parts.map(p => ({text:p.asked, note:p.got, state:p.state}))
    : steps.map(s => /^(?:(Done|Open|Won't do): )?([\s\S]*?)(?: — ([\s\S]*))?$/.exec(String(s)))
      .filter(m => m && m[2] && m[1] !== "Won't do").map(m => ({text:m[2], note:m[3] || '', state:m[1] === 'Open' ? 'missing' : 'ok'}));
  const then = String(it?.then || '');
  return {
    label:'Result' + (when ? ' · ' + when : ''),
    title:(card.ask ? '' : it?.title) || it?.ticketTitle || 'Result',
    text:it?.why || '',
    got,
    // the pictures first: the first one is the card's own small picture
    shots:[...(it?.files || [])].sort((a, b) => (b.type === 'img') - (a.type === 'img')),
    left:it?.left && it.left.tone !== 'ok' && !it.blocked ? {tone:it.left.tone, title:it.left.title, text:got.some(g => g.state === 'missing') ? '' : it.left.text} : null,  // the line above names what is missing
    // said only when Done does more than finish the ticket
    then:then && then !== 'The ticket is done. Nothing else starts.' ? then : '',
    // why Done is off (review.py accept_blocked): an open question, its card stands in this chat;
    // or a ticket that stays open for good, in Review's own words (ORCH-7035)
    blocked:/^(?:A question|\d+ questions) on this ticket /.test(it?.blocked || '') ? 'A question still waits for your answer in this chat. After that you can press Done.' : it?.blocked || '',
    done:it?.okLabel || 'Done',
  };
}
// The rows with the card's row in its place by time (after what was said at the same moment).
function chatResultPlace(rows, row) {
  const at = Date.parse(row.at);
  if (!Number.isFinite(at)) return [...rows, row];
  let n = rows.length;
  while (n > 0 && Date.parse(rows[n - 1].at) > at) n--;
  return [...rows.slice(0, n), row, ...rows.slice(n)];
}
// When the result came: the ticket's last move to Review (a card's own `since` is the ticket's last change, so a message
// written below the card would push it down under that message).
function chatResultAt(t, since = '') {
  const came = (Array.isArray(t?.history) ? t.history : []).filter(e => e && /finished the work and sent it to |^(?:Status|Patched [^\n]*\(status) \w+ -> review\b/i.test(String(e.text || '')) && Number.isFinite(Date.parse(e.at)));
  return came.length ? came[came.length - 1].at : since;
}
// Sent back to work: the card in the state is the one from before for a moment.
const chatResultGone = t => ['active', 'ready', 'open'].includes(t?.status);
if (typeof module === 'object' && module.exports) module.exports = {chatResultView, chatResultPlace, chatResultAt, chatResultGone};

// --- the page ---
const chatResultLater = new Map();   // ticket id -> the digest put off here (another result of the ticket shows again)
const chatResultBack = new Map();    // ticket id -> takes Done back while its Undo time runs (chatsaid.js)
const chatResultSaving = new Set();  // ticket ids whose Done waits for its Undo or is being saved

// The page beside this chat shows the result already: Review's card, or the ticket's own page (not on a phone: the
// panel covers the page).
function chatResultBeside(box, id) {
  if (box.closest?.('[data-one-chat]')?.dataset.place === 'review') return true;
  if (!box.closest?.('#live-dock') || (typeof liveLayerPhone === 'function' && liveLayerPhone())) return false;
  const r = route(), ticket = r.kind === 'ticket' && ticketOf(r.id)?.id === id;
  return ticket || ((r.kind === 'review' || (r.kind === 'space' && r.tab === 'review')) && typeof reviewListCur === 'string' && reviewListCur === chatResultId(id));
}
// Finished from here or from Review: the line that says so carries Open again (ORCH-7038), which puts the ticket back in Review.
function chatResultOver(rows, box, id) {
  const t = ticketOf(id), n = snapshot || t?.status !== 'done' || !window.UI?.chatResult || chatResultSaving.has(id) || chatResultBeside(box, id) ? -1 : rows.map(r => r.w === 'e' && /^Moved to Done by /.test(r.text)).lastIndexOf(true);
  return n < 0 ? rows : rows.map((r, i) => i === n ? {w:'c', at:r.at, text:r.text, phase:'done', title:clean(t.title || ''), sig:'done'} : r);
}
function chatResultIn(rows, box, id) {
  const raw = snapshot || typeof reviewCardOf !== 'function' ? null : reviewCardOf(chatResultId(id));
  if (!raw || raw.card?.kind !== 'check' || !window.UI?.chatResult || !window.UI.review?.mapCard || chatResultBeside(box, id)) return chatResultOver(rows, box, id);
  const t = ticketOf(id);
  if (!chatResultSaving.has(id) && chatResultGone(t)) return rows;
  const phase = chatResultSaving.has(id) ? 'saving' : chatResultLater.get(id) === raw.digest ? 'later' : '';
  const at = chatResultAt(t, raw.since || t?.updated_at || '');
  // drawn again when the result or what was pressed changed
  return chatResultPlace(rows, {w:'c', at, text:String(raw.card.title || ''), raw, phase, sig:[raw.digest, phase, raw.card.blocked || '', JSON.stringify(raw.card.left || '')].join('\u0003')});
}
function chatResultCard(r, id) {
  if (r.phase === 'done') return window.UI.chatResult({id, state:'done', title:r.title, when:r.at ? time(r.at) : '', onAgain:() => moveTicket(id, 'review')});
  const raw = r.raw, view = chatResultView(raw, window.UI.review.mapCard(raw, reviewApi(), now()), r.at ? time(r.at) : '');
  return window.UI.chatResult({...view, id, state:r.phase, open:needAddress(raw.id),
    onLater:() => { chatResultLater.set(id, raw.digest); chatResultRefill(id, 'show'); },
    onShow:() => { chatResultLater.delete(id); chatResultRefill(id, 'later'); },
    onDone:() => chatResultDone(id, raw, view.title)});
}
// Every open chat of this ticket again; the keyboard goes to the card's next button, or stays in the chat.
function chatResultRefill(id, focus = '') {
  const from = document.activeElement?.closest?.('[data-live-chat]');
  oneChatRefill(id);
  if (typeof liveLayerFill === 'function') liveLayerFill();
  if (!from || from.contains(document.activeElement)) return;
  (focus && from.querySelector('[data-key="chat-result-' + focus + '-' + id + '"]') || from).focus({preventScroll:true});
}
// true: saved. Done: the Review page's answer "ok" after the Undo time. Meanwhile the ticket shows Done everywhere, as on Review.
async function chatResultDone(id, raw, title) {
  const slot = id + '/review', it = {id:raw.id, digest:raw.digest}, api = reviewApi();
  if (chatResultSaving.has(id) || liveAskPending.has(slot)) return false;
  chatResultSaving.add(id);
  const log = document.activeElement?.closest?.('[data-live-chat]');
  let toast = null, over = false;
  const undone = await new Promise(done => {
    const finish = back => { clearTimeout(timer); if (over) return; over = true; chatResultBack.delete(id); liveAskPending.delete(slot); done(back); };
    const timer = setTimeout(() => finish(false), LIVE_ASK_UNDO_MS);
    chatResultBack.set(id, () => { toast?.endAction?.(); finish(true); });
    liveAskPending.set(slot, () => finish(false));  // leaving the page sends it at once
    api.hold(it, 'ok');
    chatResultRefill(id);
    toast = window.orch?.toast?.('Done · ' + title, 'ok', () => finish(true), {name:title});
  });
  if (undone) { chatResultSaving.delete(id); api.release(it); chatResultRefill(id, 'done');
    // Undo was pressed in the toast, outside the chat: the keyboard goes back to Done
    if (log?.isConnected) (log.querySelector('[data-key="chat-result-done-' + id + '"]') || log).focus({preventScroll:true});
    return false;
  }
  toast?.endAction?.();  // sent: a late Undo would do nothing
  const r = await Promise.resolve(api.answer({id:raw.id, digest:raw.digest, verdict:'ok'})).catch(() => ({ok:false}));
  if (r.ok) await Promise.resolve(refresh()).catch(() => {});  // the card stays "Done" until the page knows it: never a second Done
  chatResultSaving.delete(id);
  if (!r.ok) {
    if (r.error?.code === 'decided') api.settled(it); else api.release(it);
    window.orch?.toast?.(clean(r.error?.message || 'Not saved. Try again.'), 'error');
  }
  chatResultRefill(id);
  if (!r.ok) refresh();
  return !!r.ok;
}
