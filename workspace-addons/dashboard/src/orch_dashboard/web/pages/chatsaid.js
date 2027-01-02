'use strict';
// What happens with a message you write in a ticket's chat (ORCH-7040, draft H of ORCH-7008), said in one line under it.
// pages/chatwords.js reads the words, this file acts on them, for every message box of a ticket's chat:
//   - an answer: the newest open card gets it, the same way as its button (chatCardSend, chatResultDone: Review's answer
//     and its Undo time)
//   - a question or a change below a finished result, also in a closed ticket: the work starts again (chat.say with work),
//     with Stop, and with Undo until the helper made something. A closed ticket goes on in a new copy (orch.again)
//   - anything else there is talk: saved in the chat, nobody starts; one button starts the work after all
//   - on a ticket in work the words go to its helper as always, and an open card stays open
// What only a button may do (Put it live, Run it) is never done by words: the line says so.
// Not read: a chat others read, a ticket that repeats by itself (its box says "Send to next run"), "!" commands.
const CHAT_SAID_START_MS = 120e3;  // a helper that is not there after this did not start
const CHAT_SAID_WORDS = {review:'in Review', done:'Done', dropped:'Won\u2019t do'};
const chatSaidFinished = t => ['review', 'done', 'dropped'].includes(t?.status);
// Undo takes the start back as long as the helper made nothing (the same rule as orch.again.why_not).
function chatSaidCanUndo(t) {
  const a = t?.again, n = x => (Array.isArray(x) ? x : []);
  return !!a?.id && !!CHAT_SAID_WORDS[a.from] && !chatSaidFinished(t) && n(t.checklist).filter(c => c?.done).length <= (a.done || 0)
    && n(t.refs).length <= (a.refs || 0) && n(t.questions).length <= (a.asked || 0);
}
// Where a start stands. o: {running, waiting (in line for a free helper), age (ms since it was asked), failed}
const chatSaidStage = o => o.running ? 'work' : o.waiting ? 'line' : !o.failed && o.age < CHAT_SAID_START_MS ? 'start' : 'stopped';
// The line for a start: {text, busy, stop, undo (what it goes back to), restart}
function chatSaidStart(stage, from) {
  const undo = CHAT_SAID_WORDS[from] || '';
  return {start:{text:'The work starts again\u2026', busy:true, undo}, work:{text:'Your helper works on it.', busy:true, stop:true, undo},
    line:{text:'The work starts again when a helper is free.', undo}, stopped:{text:'The helper stopped. Your message is kept.', restart:true, undo}}[stage];
}
// What the words mean here, with what is open in the chat. w: {on, opts, finished, closed}
function chatSaidMeans(text, w, read) {
  if (/^\s*!/.test(text) && w.on) return {do:'talk'};  // a command for this computer, never words to read
  const r = w.files ? {do:'start'} : read(text, {on:w.on, opts:w.opts});
  if (!w.finished || r.do !== 'talk' || ['result', 'closed', 'act', 'needs'].includes(w.on)) return r;
  // a card is open and it is no answer to it: below a finished result it can still be a question or a change
  return read(text, {on:w.closed ? 'closed' : 'result'}).do === 'start' ? {do:'start'} : r;
}
if (typeof module === 'object' && module.exports) module.exports = {chatSaidCanUndo, chatSaidStage, chatSaidStart, chatSaidMeans, chatSaidFinished};

// --- the page ---
const chatSaidNow = new Map();    // ticket id -> {kind: answer | talk | sent, text, undo, id, busy}: the line for the newest message
const chatSaidWait = new Map();   // ticket id -> the start that is on its way: Undo waits for it
const chatSaidFailed = new Map(); // ticket id -> the message whose start failed
const chatSaidBusy = new Set();   // ticket ids whose button was pressed

// What the newest words in this ticket's chat can be about. null: they are not read.
function chatSaidWhere(id) {
  const t = ticketOf(id);
  if (snapshot || !t || oneChatShared(t) || window.liveNextRun?.(id)) return null;
  const finished = chatSaidFinished(t), closed = oneChatClosed(t), base = {t, finished, closed, on:'', opts:[]};
  const cards = window.UI?.chatCard && window.UI.review?.mapCard ? chatCardItems(id) : [], states = chatCardStates(cards, chatCardLater, new Set());
  const card = cards.find(c => !states.get(c.id) && !chatCardSaving.has(c.id)) || null;  // the newest that waits
  if (card) {
    const act = chatActKind(card.it.raw), kind = card.it.cardKind;
    if (act) return {...base, on:['live', 'run'].includes(act) ? 'act' : 'needs'};
    const view = chatCardView(card.it), one = !card.it.joint;
    if (one && view.answers?.length) return {...base, it:card.it, on:'decide', opts:view.answers.map(a => ({id:a.id, name:a.label, suggested:a.suggested}))};
    if (one && view.okWord && !card.it.ideas?.length) return {...base, it:card.it, okWord:view.okWord, on:'look'};
    return {...base, on:kind ? 'needs' : ''};
  }
  if (closed) return {...base, on:'closed'};
  if (!finished) return base;
  const raw = chatResultSaving.has(id) || typeof reviewCardOf !== 'function' ? null : reviewCardOf(chatResultId(id));
  return {...base, on:'result', raw:raw?.card?.kind === 'check' ? raw : null};
}
function chatSaidSet(id, line) {
  if (line) chatSaidNow.set(id, line); else chatSaidNow.delete(id);
  chatSaidRefill(id);
}
function chatSaidRefill(id) {
  const from = document.activeElement?.closest?.('[data-live-chat]');
  oneChatRefill(id);
  if (typeof liveLayerFill === 'function') liveLayerFill();
  // a button of the line that went away: the keyboard stays in the chat
  if (from?.isConnected && !from.contains(document.activeElement)) from.focus({preventScroll:true});
}
// The one way out of every box of a ticket's chat. plain(): how this box sends words to the ticket's helper.
async function chatSaidSend(id, message, plain) {
  if (chatResultSaving.has(id)) return {ok:false, text:'Done is being saved. Press Undo first, or send this in a moment.'};
  const w = chatSaidWhere(id), text = String(message?.text || '').trim(), files = Array.isArray(message?.files) ? message.files : [];
  if (!w || (!text && !files.length)) return plain();
  const r = chatSaidMeans(text, {...w, files:files.length > 0}, chatWordsRead);
  if (r.do === 'pick' || (r.do === 'ok' && w.on === 'look')) return chatSaidAnswer(id, text, w, r);
  if (r.do === 'ok' && w.raw) {
    const view = chatResultView(w.raw, window.UI.review.mapCard(w.raw, reviewApi(), now()));
    // Done that starts something else, or that waits for an answer first, is only its button's
    if (!view.then && !view.blocked) return chatSaidAnswer(id, text, w, r, view);
  }
  if (w.finished) return chatSaidOn(id, text, files, r.do === 'start', r.do === 'ok' ? 'Saved in the chat. To finish it, press Done on the card.' : w.on === 'act' ? 'Nothing starts. Only the button on the card does it.' : '');
  chatSaidNow.delete(id);
  const sent = await plain();
  if (sent?.ok) chatSaidSet(id, {kind:'sent', text:w.on === 'act' ? 'Sent to your helper. Only the button on the card does it.' : w.it ? 'Sent to your helper. The card stays open.' : ''});
  return sent;
}
// The words are the answer: they stand in the chat, the card says what was answered, and both have one Undo.
function chatSaidAnswer(id, text, w, r, view = null) {
  const note = liveChatNote(id, text, {done:true}), word = view ? view.done : r.id ? w.opts.find(o => o.id === r.id).name : w.okWord;
  const line = {kind:'answer', text:(view ? 'That finished the ticket: ' : 'That was your answer: ') + clean(word) + '.' + (r.more ? ' Your helper gets the rest too.' : ''), undo:() => (view ? chatResultBack.get(id) : chatCardUndo.get(w.it.id))?.()};
  chatSaidNow.set(id, line);
  const answer = !r.id ? {verdict:'ok'} : r.more ? {verdict:'talk', picked:r.id, note:{text}} : {verdict:'ok', picked:r.id};
  const going = view ? chatResultDone(id, w.raw, view.title) : chatCardSend(id, w.it, answer, clean(word));
  Promise.resolve(going).then(ok => {
    if (ok) { delete line.undo; return chatSaidRefill(id); }
    // taken back, or not saved (its own notice says why): the words go back into the box
    liveChatDrop(id, note);
    if (chatSaidNow.get(id) === line) chatSaidNow.delete(id);
    if (!String(liveMsgDraft.get(id) || '').trim()) oneDraft(id, text);
    chatSaidRefill(id);
  });
  return {ok:true, text:''};
}
// Below a finished result or in a closed ticket: work = it starts again, else one line in the chat and nothing else.
async function chatSaidOn(id, typed, files, work, why) {
  const note = liveChatNote(id, typed || files.map(f => f.name).join(', '), {pending:true});
  chatSaidSet(id, null);
  let text = typed, r = null;
  try {
    if (files.length) {
      const kept = await ticketAttachFiles(id, files);
      if (!kept.ok) return kept;
      text = ticketTalkText(typed, kept.names);
    }
    r = await act('chat.say', {ticket:id, text, [work ? 'work' : 'talk']:true}, {quiet:true}).catch(() => null);
  } finally { liveChatDrop(id, note); if (!r?.ok) chatSaidRefill(id); }
  if (!r?.ok) return {ok:false, dropFiles:files.length > 0, text:r?.text || 'Not sent. Check the connection and try again.'};
  liveChatNote(id, text, {done:true});
  if (r.state?.again_result) chatSaidGo(id, r);
  else if (r.state?.talk_result) chatSaidSet(id, {kind:'talk', id:r.state.talk_result.id, text:why || 'Nothing starts. Your message is saved in the chat.'});
  else { chatSaidNow.set(id, {kind:'sent', text:''}); chatSaidGo(id, r); }  // somebody opened it meanwhile: a normal message
  return {ok:true, text:''};
}
// The ticket is open again: its helper starts (the one starter, ORCH-475), unless one was there and got the words.
function chatSaidGo(id, r) {
  const s = r.state?.send_result;
  chatSaidFailed.delete(id);
  if (!s || (s.state === 'none' && !s.delivered)) chatSaidStarting(id);
  chatSaidRefill(id);
}
function chatSaidStarting(id) {
  const starter = window.UI?.startStarter, going = starter ? starter.start(id, [['run.start', {ticket:id}]], startSend) : act('run.start', {ticket:id});
  const wait = Promise.resolve(going).catch(() => null).then(s => {
    if (chatSaidWait.get(id) === wait) chatSaidWait.delete(id);
    if (!s?.ok && !s?.again && !s?.queued) { chatSaidFailed.set(id, true); window.orch?.toast?.(s?.text || 'No helper started. Your message is kept.', 'error'); }
    chatSaidRefill(id);
  });
  chatSaidWait.set(id, wait);
}
async function chatSaidPress(id, what, op) {
  if (chatSaidBusy.has(id)) return;
  chatSaidBusy.add(id);
  chatSaidRefill(id);
  try { await op(); } finally { chatSaidBusy.delete(id); chatSaidRefill(id); }
}
const chatSaidStop = id => chatSaidPress(id, 'stop', async () => {
  const r = await act('run.stop', {ticket:id}, {quiet:true});
  if (r.ok) chatSaidFailed.set(id, true); else window.orch?.toast?.(r.text || 'The helper did not stop. Try again.', 'error');
});
const chatSaidUndo = (id, a) => chatSaidPress(id, 'undo', async () => {
  await chatSaidWait.get(id);  // a start on its way would come after the Undo
  const r = await act('chat.unstart', {ticket:id, id:a.id}, {quiet:true});
  if (!r.ok) return window.orch?.toast?.(r.text || 'Not taken back. Try again.', 'error');
  const back = r.state?.unstart_result || {};
  chatSaidFailed.delete(id);
  chatSaidNow.set(id, {kind:'talk', id:a.id, text:'Taken back. The ticket is ' + (CHAT_SAID_WORDS[back.status] || 'as it was') + ' again and nothing runs.'});
});
const chatSaidWork = (id, mid) => chatSaidPress(id, 'work', async () => {
  const r = await act('chat.start', {ticket:id, id:mid}, {quiet:true});
  if (!r.ok) return window.orch?.toast?.(r.text || 'The work did not start. Try again.', 'error');
  chatSaidNow.delete(id);
  chatSaidGo(id, r);
});
// The line of this ticket now: {text, busy, acts: [{key, label, onClick}]} or null.
function chatSaidLine(id, t, rowId) {
  const a = t.again, page = chatSaidNow.get(id), act = (key, label, onClick, say) => ({key, label, onClick, say, off:chatSaidBusy.has(id)});
  const run = state?.runs?.[id], where = at => chatSaidStage({running:run?.running === true, waiting:array(state?.start_line?.waiting).includes(id), failed:chatSaidFailed.has(id), age:chatSaidWait.has(id) ? 0 : Date.now() - (Date.parse(at) || 0)});
  if (!page && chatSaidCanUndo(t) && (!rowId || rowId === a.id)) {
    const s = chatSaidStart(where(a.at), a.from);
    return {text:s.text, busy:s.busy, acts:[s.restart ? act('again', 'Start the work again', () => { chatSaidFailed.delete(id); chatSaidStarting(id); chatSaidRefill(id); }) : null, s.stop ? act('stop', 'Stop', () => chatSaidStop(id), 'Stop the helper. The ticket stays open.') : null,
      act('undo', 'Undo, back to ' + s.undo.replace(/^in /, ''), () => chatSaidUndo(id, a), 'The helper stops and the ticket is ' + s.undo + ' again. Your message stays in the chat.')].filter(Boolean)};
  }
  if (!page) return null;
  if (page.kind === 'answer') return {text:page.text, acts:page.undo ? [act('undo', 'Undo', page.undo, 'The card waits for your answer again')] : []};
  if (page.kind === 'talk') return chatSaidFinished(t) ? {text:page.text, acts:page.id ? [act('work', 'Start the work again', () => chatSaidWork(id, page.id))] : []} : null;
  if (page.text) return {text:page.text, acts:[]};
  return run?.running ? {text:'Your helper works on it.', busy:true, acts:[act('stop', 'Stop', () => chatSaidStop(id), 'Stop the helper. The ticket stays open.')]} : null;
}
// One row under the newest message you wrote, until the helper answers below it.
function chatSaidIn(rows, box, id) {
  const t = ticketOf(id);
  if (snapshot || !t || !window.UI?.chatSaid) return rows;
  const at = rows.map(r => r.w === 'y' && !r.q).lastIndexOf(true), mine = rows[at];
  if (!mine || mine.pending || (!chatSaidNow.has(id) && rows.slice(at + 1).some(r => r.w === 'h' && !r.step))) return rows;
  const line = chatSaidLine(id, t, mine.id || '');
  if (!line) return rows;
  return [...rows.slice(0, at + 1), {w:'u', at:mine.at, text:line.text, line, sig:JSON.stringify([line.busy, line.acts.map(a => [a.label, a.off])])}, ...rows.slice(at + 1)];
}
const chatSaidRow = (r, id) => window.UI.chatSaid({...r.line, id});
