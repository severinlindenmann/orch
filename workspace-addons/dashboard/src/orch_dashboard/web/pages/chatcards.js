'use strict';
// The cards you decide on or look at, inside a ticket's chat (ORCH-7038, draft H of ORCH-7008): Question, Choice, Ideas,
// Before and after, Changed words (you decide) and Pictures, Document, Numbers (you look). The finished result is
// pages/chatresult.js. A card is one row of the conversation, at the time it was asked:
//   - it is the Review page's own card (state.review.cards, UI.review.mapCard), and its answer is Review's own answer
//     (reviewApi: hold, the Undo time, answer), so an answer in one place shows in the other and a second or an
//     out-of-date one is refused
//   - the newest card stands open, older ones are a line with their question that opens in place
//   - an answered card is one line with Change (you decided) or Open again (you looked)
//   - what only you can press, and where a helper is stuck, is drawn and pressed by pages/chatacts.js (ORCH-7039)
const CHAT_DECIDE = {question:'Question', choice:'Choice', ideas:'Ideas', before_after:'Before and after', changed_words:'Changed words'};
const CHAT_LOOK = {pictures:'Pictures', document:'Document', numbers:'Numbers'};
const CHAT_CARD_KINDS = {...CHAT_DECIDE, ...CHAT_LOOK};
const CHAT_SORT = {Keep:'keep', Later:'later', No:'no'};

// Only questions, never an act: a command, a merge, a link that puts something live, a result to check.
function chatCardOk(raw) {
  const card = raw?.card || {};
  return !!CHAT_CARD_KINDS[raw?.card_kind?.kind] && raw.key !== 'review' && !['run', 'link', 'check', 'stuck'].includes(card.kind);
}
const chatCardText = pv => {
  if (!pv || typeof pv !== 'object') return '';
  const list = x => (Array.isArray(x) ? x : []).filter(t => typeof t === 'string' && t.trim());
  return [pv.heading, ...list(pv.paras), ...list(pv.steps), ...list((pv.rows || []).map(r => Array.isArray(r) ? r.join(' · ') : r?.title))].filter(Boolean).join('\n');
};
// The old and the new words, line by line; lines that stayed are left out.
function chatCardChanges(pv) {
  if (Array.isArray(pv?.diff)) {
    const out = [];
    for (const l of pv.diff) {
      const last = out[out.length - 1];
      if (l?.op === '-') out.push({from:String(l.text || ''), to:''});
      else if (l?.op === '+') { if (last && last.from && !last.to) last.to = String(l.text || ''); else out.push({from:'', to:String(l.text || '')}); }
    }
    return out;
  }
  // a document's heading here is its file name: never one of the changed words
  const lines = side => chatCardText({...side, heading:''}).split('\n').filter(Boolean), a = lines(pv?.before), b = lines(pv?.after);
  const from = a.filter(x => !b.includes(x)), to = b.filter(x => !a.includes(x));
  return Array.from({length:Math.max(from.length, to.length)}, (_, i) => ({from:from[i] || '', to:to[i] || ''}));
}
// What the kit's card shows (UI.chatCard) from a mapped Review card; no clicks yet.
function chatCardView(it, when = '') {
  const pv = it?.preview || {}, kind = it?.cardKind || 'question', look = !!CHAT_LOOK[kind], shot = (p, label) => p && (p.type === 'img' || p.type === 'page') && p.src ? {label, src:p.src, page:p.type === 'page'} : null;
  const head = typeof pv.headline === 'string' ? pv.headline : '', v = {kind, family:look ? 'look' : 'decide', label:CHAT_CARD_KINDS[kind] || 'Question', holds:it.holds || '', when, title:it.title || it.text || 'Question', text:it.why || head, facts:it.facts || [],
    then:String(it.then || ''), thenWord:'Then', rows:it.joint ? it.jointRows : []};
  const files = (it.files || []).filter(f => f.src).map(f => ({label:f.label, src:f.src, page:f.type === 'page', type:f.type}));
  if (kind === 'ideas') return {...v, ideas:it.ideas || [], ideaWords:it.ideaWords};
  if (pv.type === 'options') {
    // the order the helper asked in: a card that opens again never moves its answers
    const order = (it.raw?.card?.preview?.options || []).map(o => o?.id), at = o => { const n = order.indexOf(o.id); return n < 0 ? order.length : n; };
    const list = [...(pv.options || [])].sort((a, b) => at(a) - at(b));
    v.answers = list.map(o => { const p = shot(o.preview, o.title || o.id); return {id:o.id, label:o.title || o.id, button:o.id !== o.title ? 'Use ' + o.id : 'Use this', note:o.text || '', suggested:!!o.suggested, ...(p ? {src:p.src, page:p.page} : {})}; });
    v.why = list.find(o => o.suggested && o.why)?.why || ''; if (v.why) v.why = 'Suggested because: ' + v.why;
    // without a picture each, what an answer means is read above the buttons
    if (!v.answers.every(a => a.src) && v.answers.some(a => a.note)) v.rows = [...v.rows, ...v.answers.filter(a => a.note).map(a => ({name:a.label, text:a.note}))];
    v.shots = [shot(pv.before, 'Today'), shot(pv.file, it.title)].filter(Boolean);
    return v;
  }
  const words = {okWord:it.okLabel, noWord:it.noLabel, suggest:it.raw?.recommended === 'no' ? 'no' : it.raw?.recommended === 'ok' ? 'ok' : ''};
  if (kind === 'before_after') return {...v, ...words, pairNote:pv.note || '', pair:[['Before', pv.before], ['After', pv.after]].map(([label, p]) => shot(p, label) || {label, text:chatCardText(p)})};
  if (kind === 'changed_words') return {...v, ...words, changes:chatCardChanges(pv)};
  if (!look) return v;  // a plain question without answers to pick: written
  v.okWord = it.okLabel || 'Looks good'; v.thenWord = v.okWord;
  if (kind === 'numbers') return {...v, all:pv, ...(pv.chart ? {chart:pv.chart} : pv.type === 'table' ? {table:{cols:pv.cols || [], rows:pv.rows || []}} : {})};
  const first = shot(pv, pv.alt || pv.title || it.title);
  if (kind === 'pictures') return {...v, shots:[first, ...files].filter(Boolean)};
  const body = chatCardText({...pv, heading:''}), n = body.split(/\s+/).filter(Boolean).length;
  return {...v, shots:files, ...(body ? {doc:{heading:pv.heading || '', lines:body.split('\n').map(l => l.replace(/^#{1,6}\s+|\*\*/g, '')).filter((l, i) => i || l !== it.title), size:n + (n === 1 ? ' word' : ' words'), preview:pv}} : {})};
}
// An answered question as Review's card again, for Change and Open again. null: this one is not changed here.
function chatCardAgain(e) {
  if (!e || e.change !== true || !e.digest || !e.card_kind) return null;
  const options = Array.isArray(e.options) ? e.options : [];
  const card = e.card?.kind ? e.card : {kind:options.length ? 'choice' : 'draft', title:e.text, ...(options.length ? {preview:{type:'options', options:options.map(o => ({id:o, title:o}))}} : {})};
  const raw = {id:e.id, key:e.key, ticket:e.ticket, ticket_key:e.ticket_key, ticket_title:e.ticket_title, text:e.text, card, card_kind:e.card_kind, digest:e.digest, since:e.at,
    ...(Array.isArray(e.ideas) ? {ideas:e.ideas} : {}), ...(Array.isArray(e.idea_words) ? {idea_words:e.idea_words} : {}), ...(e.recommended ? {recommended:e.recommended} : {})};
  return chatCardOk(raw) ? raw : null;
}
const chatCardNth = id => Number(/:q(\d+)$/.exec(String(id))?.[1] || 0);  // asked in the same second: the later one
// (also while the newest is being answered: the next one opens only when that answer is in, never under the Undo)
// Which cards stand open: the newest that is not put off, and the ones the person opened. cards: [{id, digest, at}]
function chatCardStates(cards, later, shown) {
  const newest = cards.filter(c => later.get(c.id) !== c.digest && !(c.it?.raw?.done && !shown.has(c.id))).sort((a, b) => (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0) || chatCardNth(b.id) - chatCardNth(a.id))[0];
  return new Map(cards.map(c => [c.id, later.get(c.id) === c.digest ? 'later' : c === newest || shown.has(c.id) ? '' : 'line']));
}
// {1: 'Keep', 3: 'No'} as the answer's note: Keep / Later / No by number, or each line's own word.
function chatCardSorted(sorted, words) {
  const all = Object.entries(sorted || {});
  if (words) return {picks:Object.fromEntries(all)};
  const ideas = {keep:[], no:[], later:[]};
  for (const [n, w] of all) if (CHAT_SORT[w]) ideas[CHAT_SORT[w]].push(Number(n));
  return {ideas};
}
if (typeof module === 'object' && module.exports) module.exports = {chatCardOk, chatCardChanges, chatCardView, chatCardAgain, chatCardStates, chatCardSorted};

// --- the page ---
const chatCardLater = new Map();    // card id -> the digest put off here
const chatCardShown = new Set();    // older cards opened in place
const chatCardBack = new Set();     // answered cards open again (Change, Open again)
const chatCardSaving = new Map();   // card id -> what was answered, while Undo still works or it is being saved
const chatCardUndo = new Map();     // card id -> takes the answer back while its Undo time runs (chatsaid.js)
const chatCardSort = new Map();     // card id -> {digest, open, by: {n: word}}
const chatCardLeaving = new Set();  // cards being discarded
const chatCardTail = new Map();     // ticket id -> the card id that stands further up than the last message

// The chat of this box shows the cards: not beside Review's or the ticket page's own card, not behind the terminal.
function chatCardsHere(box, id) {
  if (snapshot || typeof reviewApi !== 'function' || !window.UI?.chatCard || !window.UI.review?.mapCard || !ticketOf(id)) return false;
  const one = box.closest?.('[data-one-chat]'), dock = box.closest?.('#live-dock');
  if (one?.dataset.place === 'review' || (!one && !dock)) return false;
  if (dock && (liveAskOnPage(id) || (typeof liveViewOf === 'function' && liveViewOf(id) === 'term'))) return false;
  return true;
}
function chatCardItems(id) {
  const acts = typeof chatActKind === 'function', raws = [...array(state?.review?.cards).filter(c => c?.ticket === id && (chatCardOk(c) || (acts && chatActKind(c)))), ...(acts ? chatActStuck(id) : [])], api = reviewApi();
  return window.UI.review.joinItems(raws.map(c => window.UI.review.mapCard(c, api, now()))).map(it => ({it, id:it.id, digest:it.digest, at:it.raw.since}));
}
const chatCardParts = it => it.joint || [it];
// The questions of this ticket that stand as cards in this chat: the box above the message field leaves them out.
function chatCardAsks(box, id) {
  if (!chatCardsHere(box, id)) return new Set();
  return new Set(chatCardItems(id).flatMap(c => chatCardParts(c.it)).map(x => x.raw.key));
}
function chatCardsIn(rows, box, id) {
  if (!chatCardsHere(box, id)) return rows;
  const cards = chatCardItems(id), states = chatCardStates(cards, chatCardLater, chatCardShown);
  const answered = new Map(reviewAnswered().filter(e => e?.ticket === id).map(e => [e.key, e]));
  let out = rows.map(r => {
    const e = r.q && (r.w === 'd' || r.w === 'y') ? answered.get(r.q) : null, done = typeof chatActAgain === 'function' ? chatActAgain(e) : null, raw = done ? done.raw : chatCardAgain(e);
    // a long answer in your own words stays your message, whole (ORCH-4701); how ideas were sorted is one line
    if (!raw || (r.w === 'y' && e.decision?.action === 'send_back')) return r;
    const saving = chatCardSaving.get(raw.id);
    return {...chatCardRow(r.at, window.UI.review.mapCard(raw, reviewApi(), now()), saving ? 'saving' : chatCardBack.has(raw.id) ? '' : 'done', saving || (e?.decision?.ran?.undone ? 'You ran it, then took it back' : chatCardSaid(r, e)), true), undo:done?.undo || ''};
  });
  cards.sort((a, b) => chatCardNth(a.id) - chatCardNth(b.id));
  for (const c of cards) {
    // a way on was taken already (Remind, Start fresh): one line says so, the card comes back with Another way
    const took = c.it.raw.done && !chatCardShown.has(c.id) ? c.it.raw.done : null;
    const row = chatCardRow(c.at, c.it, chatCardSaving.has(c.id) ? 'saving' : took ? 'done' : states.get(c.id), chatCardSaving.get(c.id) || (took ? took.word + ' ' + time(new Date(took.at).toISOString()) : ''), false);
    out = c.it.raw.key === 'stuck' ? [...out, row] : chatResultPlace(out, row);  // stuck is how it stands now: always last
  }
  const open = out.filter(r => r.w === 'k' && !r.again && !['saving', 'later', 'done'].includes(r.phase)).pop();
  // the panel stands beside a page that has its own filled button (Home's first question): its cards are outlined
  if (box.closest?.('#live-dock')) for (const r of out) if (r.w === 'k') r.quiet = true;
  if (open && out.slice(out.indexOf(open) + 1).some(r => r.w !== 'k')) chatCardTail.set(id, open.it.id); else chatCardTail.delete(id);
  return out;
}
// "You answered: Day ferry"; a card's answer in the words of Review: "You answered: 3 kept, 1 no, 8 for later", "Looks good"
function chatCardSaid(r, e) {
  const text = r.lead || r.text, by = (Array.isArray(e.ideas) || e.card?.kind) && e.decision?.action !== 'send_back' && window.UI.review.verdictWord ? window.UI.review.verdictWord(e) : '';
  return by ? text.replace(/(answered(?: for you)?: )[^]*$/i, (_, lead) => lead + by) : text;
}
function chatCardRow(at, it, phase, said, again) {
  const sort = chatCardSort.get(it.id);
  return {w:'k', at, text:it.title, it, phase, said, again, sig:[it.id, it.digest, phase, said, again ? 1 : 0, it.holds, sort ? JSON.stringify(sort) : '', typeof chatActSig === 'function' && chatActKind(it.raw) ? chatActSig(it) : ''].join('\u0003')};
}
const chatCardSlot = it => { const m = /^core:q:([^:]+):(q\d+)$/.exec(String(chatCardParts(it)[0].id)); return m ? m[1] + '/' + m[2] : it.id; };
function chatCardNode(r, tid) {
  if (typeof chatActNode === 'function' && chatActKind(r.it.raw)) return chatActNode(r, tid);
  const it = r.it, id = it.id, view = chatCardView(it, r.at ? time(r.at) : ''), look = view.family === 'look', slot = chatCardSlot(it);
  // the newest open card keeps the names its controls always had (live-layer.js liveAskItem)
  const first = !r.phase && !r.again && !chatCardShown.has(id);
  const keyOf = k => first && k !== 'card' ? 'live-ask-' + k : 'asked-card-' + k + '-' + id;
  const redraw = focus => chatCardRefill(tid, focus && ((first ? 'live-ask-' + focus : 'asked-card-' + focus + '-' + id)));
  const go = (answer, said) => chatCardSend(tid, it, {...answer, change:r.again}, said);
  const held = chatCardSort.get(id), sort = held?.digest === it.digest ? held : {digest:it.digest, open:false, by:{}};
  const word = text => { const x = String(text || '').trim(); if (x) go({verdict:'talk', note:{text:x}}, x); };
  const o = {...view, id, keyOf, state:r.phase, did:r.said, open:r.again ? null : needAddress(chatCardParts(it)[0].id),
    onShow:() => { chatCardLater.delete(id); chatCardShown.add(id); chatCardRefill(tid, 'asked-card-card-' + id); },
    onLater:r.again || (!look && !it.ideas?.length) ? null : () => { chatCardLater.set(id, it.digest); chatCardShown.delete(id); chatCardRefill(tid, 'asked-card-show-' + id); },
    onAnswer:picked => go({verdict:'ok', picked}, view.answers.find(a => a.id === picked)?.label || picked),
    onWrite:word, draft:liveAskDrafts.get(slot) || '', onDraft:v => liveAskDrafts.set(slot, v), writing:liveAskOpen.has(slot), onWriting:() => liveAskOpen.add(slot),
    onSorting:() => { chatCardSort.set(id, {...sort, open:true}); redraw('idea-1-0'); }, sorting:sort.open, sorted:sort.by,
    onSort:(n, w) => { const by = {...sort.by}; if (by[n] === w) delete by[n]; else by[n] = w; chatCardSort.set(id, {...sort, by});
      redraw('idea-' + n + '-' + ((it.ideaWords?.[n - 1] || Object.keys(CHAT_SORT)).indexOf(w))); },
    onSave:() => { const note = chatCardSorted(sort.by, it.ideaWords); go({verdict:'ok', note}, note.picks ? window.UI.picksWord(note.picks, it.ideas.length) : window.UI.ideasWord(note.ideas, it.ideas.length)); },
    onBack:r.again ? () => { chatCardBack.delete(id); chatCardRefill(tid, 'asked-card-again-' + id); } : null,
    quiet:!first || !!r.quiet, again:{label:look ? 'Open again' : 'Change', onClick:() => { chatCardBack.add(id); chatCardRefill(tid, 'asked-card-card-' + id); }}};
  if (view.okWord && !view.answers) o.onOk = () => go({verdict:'ok'}, view.okWord);
  if (view.noWord && !view.answers && !look) o.onNo = () => go({verdict:'no'}, view.noWord);
  if (!r.again && !it.joint && reviewApi().canDiscard(it)) o.onDiscard = () => chatCardDiscard(tid, it);
  const node = window.UI.chatCard(o);
  node.tabIndex = -1;
  return node;
}
// The chats of this ticket again; the keyboard goes to the control with this name, or stays in the chat.
function chatCardRefill(tid, key = '') {
  const from = document.activeElement?.closest?.('[data-live-chat]'), sel = document.getSelection?.();
  // a double click on a button selects words, and the chat is not drawn again over a selection: this press must show
  if (sel && !sel.isCollapsed && sel.anchorNode?.parentElement?.closest('.asked-card')) sel.removeAllRanges();
  if (typeof liveLayerFill === 'function') liveLayerFill(); else oneChatRefill(tid);
  if (!from?.isConnected || (from.contains(document.activeElement) && document.activeElement !== from)) return;
  ([...from.querySelectorAll('[data-key]')].find(n => n.dataset.key === key && !n.disabled) || from).focus({preventScroll:true});
}
// true: saved. One answer, Review's own way: shown at once with Undo, then sent; a card of several questions sends it to each.
async function chatCardSend(tid, it, answer, said) {
  const parts = chatCardParts(it), slots = parts.map(chatCardSlot), api = reviewApi();
  if (chatCardSaving.has(it.id) || slots.some(s => liveAskPending.has(s))) return false;
  const change = answer.change === true;
  chatCardSaving.set(it.id, change ? 'You changed it: ' + said : 'You answered: ' + said);
  let toast = null, over = false;
  const undone = await new Promise(done => {
    const finish = back => { clearTimeout(timer); if (over) return; over = true; chatCardUndo.delete(it.id); slots.forEach(s => liveAskPending.delete(s)); done(back); };
    const timer = setTimeout(() => finish(false), LIVE_ASK_UNDO_MS);
    chatCardUndo.set(it.id, () => { toast?.endAction?.(); finish(true); });
    slots.forEach(s => liveAskPending.set(s, () => finish(false)));  // leaving the page sends it at once
    if (!change) parts.forEach(p => api.hold(p, answer.verdict));
    // a page error while drawing never leaves the card on "You answered" with nothing sent
    try { chatCardRefill(tid); toast = window.orch?.toast?.((change ? 'Changed: ' : 'Answered: ') + said, 'ok', () => finish(true), {name:said}); } catch (e) { console.error(e); }
  });
  const back = () => { chatCardSaving.delete(it.id); };
  if (undone) { back(); if (!change) parts.forEach(p => api.release(p)); chatCardRefill(tid, 'asked-card-card-' + it.id); return false; }
  toast?.endAction?.();  // sent: a late Undo would do nothing
  let bad = null;
  for (const p of parts) {
    const r = await Promise.resolve(api.answer({id:p.id, digest:p.digest, verdict:answer.verdict, picked:answer.picked, note:answer.note, change})).catch(() => ({ok:false}));
    if (r.ok) { liveAskDrafts.delete(chatCardSlot(p)); continue; }
    bad = bad || r;
    if (!change) { if (r.error?.code === 'decided') api.settled(p); else api.release(p); }
  }
  if (!bad) { chatCardBack.delete(it.id); chatCardSort.delete(it.id); chatCardShown.delete(it.id); if (typeof chatActTicks === 'object') chatActTicks.delete(it.id); }
  await Promise.resolve(refresh()).catch(() => {});  // the line stays until the page knows the answer: never a second one
  back();
  if (bad) window.orch?.toast?.(clean(bad.error?.message || 'Not saved. Try again.'), 'error');
  chatCardRefill(tid);
  return !bad;
}
async function chatCardDiscard(tid, it) {
  if (chatCardLeaving.has(it.id) || chatCardSaving.has(it.id)) return;
  chatCardLeaving.add(it.id);
  const r = await Promise.resolve(reviewApi().discard({id:it.id, digest:it.digest})).catch(() => ({ok:false}));
  chatCardLeaving.delete(it.id);
  if (r.ok) window.orch?.toast?.('Discarded · the helper is told', 'ok');
  else window.orch?.toast?.(clean(r.error?.message || 'Could not discard this question.'), 'error');
  chatCardRefill(tid);
}
// Above the message box, when the talk went on below an open card: one line that leads back to it.
function chatCardPointer(tid) {
  const id = chatCardTail.get(tid);
  if (!id) return null;
  const b = h('button', {type:'button', className:'btn ghost sm', 'data-key':'asked-card-up'}, 'Show');
  b.addEventListener('click', () => {
    const log = b.closest('[data-one-chat], .live-pane')?.querySelector('[data-live-chat]'), card = log && [...log.querySelectorAll('.asked-card')].find(n => n.dataset.key === 'asked-card-card-' + id);
    card?.scrollIntoView({block:'center'}); card?.focus({preventScroll:true});
  });
  return h('div', {className:'chat-result-acts', 'data-key':'asked-card-pointer'}, h('span', {}, 'Something waits for you further up.'), b);
}
