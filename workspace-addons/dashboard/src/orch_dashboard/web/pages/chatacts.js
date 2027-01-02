'use strict';
// What only the person can do, and where a helper is stuck, inside a ticket's chat (ORCH-7039, draft H of ORCH-7008).
// A row of the conversation like the cards of pages/chatcards.js, which places, folds and counts them:
//   - Put it live (a merge, a link that goes live) and Run it: a surface of its own, the act in the button, then one plain
//     step. The act goes at once, once, through Review's own way (reviewApi: answer, run), so there is no Undo toast.
//     Words never press it: nothing written in the chat reaches these functions.
//   - Undo after Run it only where orch can take it back: a setting, by its own click (op card.undo), and it says what it does
//   - Blocked: what stopped and 2 or 3 ways on. Try it yourself: a short list to tick, or a command with its terminal
const CHAT_ACT_MS = 600;  // the real step takes no press this soon after the first one: a double click never reaches it
const CHAT_ACT_LABEL = {live:'Put it live', run:'Run it', try:'Try it yourself', hands:'Try it yourself', blocked:'Blocked'};
const CHAT_ACT_FAMILY = {live:'only', run:'only', try:'needs', hands:'needs', blocked:'needs'};

// live | run | try | hands (a command with its own terminal) | blocked; '' when it is no such card.
function chatActKind(raw) {
  const card = raw?.card || {}, kind = raw?.card_kind?.kind;
  if (card.kind === 'stuck') return raw.cause === 'helper:unmerged' ? 'live' : ['helper:idle', 'helper:gone', 'helper:failing'].includes(raw.cause) ? 'blocked' : '';
  if (!/^q\d+$/.test(String(raw?.key || ''))) return '';
  if (card.kind === 'link') return 'live';
  if (card.kind === 'run') return !card.run ? '' : ['orch', 'other'].includes(card.run.class) ? 'run' : 'hands';
  if (kind === 'try_yourself') return 'try';
  return kind === 'stuck' ? 'blocked' : '';
}
const chatActMerges = raw => raw?.card?.ok_label === 'Merge' || raw?.cause === 'helper:unmerged';
// What the card says about the act before it is pressed: {label, icon, now, step, facts, status, rows, links}.
function chatActView(kind, it, word = x => x) {
  const raw = it.raw || {}, card = raw.card || {}, pv = it.preview || {}, facts = [];
  const links = [...(it.links || []), ...(it.open ? [{label:chatActMerges(raw) ? 'Open pull request' : 'Open it', url:it.open}] : [])].filter((l, i, all) => l.url && all.findIndex(x => x.url === l.url) === i);
  if (kind === 'live') {
    const merges = chatActMerges(raw), label = merges ? 'Put it live' : word(it.okLabel || 'Looks good');
    if (it.then) facts.push({name:'Then', text:it.then});
    facts.push({name:'Undo', text:'Not possible here once you press it.'});
    const list = (Array.isArray(pv.rows) ? pv.rows : []).map(r => r?.title).filter(Boolean);
    return {label, icon:'globe', now:label + ' now', facts, links, rows:list, rowsName:list.length && pv.heading ? pv.heading : '', status:pv.status || null,
      notes:(Array.isArray(pv.paras) ? pv.paras : []).filter(x => typeof x === 'string' && x !== it.open),
      step:merges ? 'This is the real step: it is merged on GitHub with your own login, and orch cannot take it back.' : 'This is the real step: your helper goes ahead right after your yes, and orch cannot take it back.'};
  }
  const run = card.run || {}, undo = raw.run_undo || '', quiet = run.op?.verb === 'logins.status';
  if (run.changes) facts.push({name:'What it changes', text:run.changes});
  if (run.class === 'other') facts.push({name:'The command', command:run.command});
  if (!quiet) facts.push(undo ? {name:'Undo', text:'Possible afterwards: ' + undo} : run.undo ? {name:'Undo', text:'Not with a click. This puts it back:', command:run.undo} : {name:'Undo', text:'Not possible.'});
  return {label:'Run it', icon:'play', now:'Run it now', facts, links, step:'This is the real step: it runs on this computer right away.' + (undo ? ' You can undo it afterwards.' : quiet || run.undo ? '' : ' It cannot be undone.')};
}
// The steps that went well and what went wrong, as the words the helper gets.
function chatActWrong(steps, ticked, words) {
  const text = String(words || '').trim(), well = steps.map((_, i) => i).filter(i => ticked.has(i)).map(i => i + 1);
  return !text ? '' : well.length ? 'It does not work. ' + (well.length === 1 ? 'Step ' : 'Steps ') + well.join(', ') + ' of ' + steps.length + ' went well. Then: ' + text : 'It does not work: ' + text;
}
if (typeof module === 'object' && module.exports) module.exports = {CHAT_ACT_MS, CHAT_ACT_LABEL, CHAT_ACT_FAMILY, chatActKind, chatActView, chatActWrong};

// --- the page ---
const chatActArmed = new Map();   // card id -> {digest, at}: the first button was pressed, the real step shows
const chatActBusy = new Map();    // card id -> what is happening now: a second press does nothing
const chatActError = new Map();   // card id -> {digest, text}: why it did not work
const chatActTicks = new Map();   // card id -> {digest, set, asking}: ticks are this page's own, sent only with "It does not work"
const chatActRuns = new Map();    // card id -> the run card with its terminal: kept over redraws
const chatActArmOf = it => { const a = chatActArmed.get(it.id); return a && a.digest === it.digest ? a : null; };
const chatActTicksOf = it => { const t = chatActTicks.get(it.id); return t && t.digest === it.digest ? t : {digest:it.digest, set:new Set(), asking:false}; };
const chatActQuestion = it => array((typeof liveAskTicket === 'function' ? liveAskTicket(it.raw.ticket) : ticketOf(it.raw.ticket))?.questions).find(q => q?.id === it.raw.key);

// Blocked and the pull request nobody merged are the Review page's own cards (review.js reviewStuckCards).
function chatActStuck(id) {
  return typeof reviewStuckCards === 'function' ? reviewStuckCards().filter(c => c.ticket === id && chatActKind(c)) : [];
}
// The chat in this box says why the helper is blocked: the line above the message box does not say it again.
function chatActSaysBlocked(box, id) { return chatCardsHere(box, id) && chatActStuck(id).length > 0; }
function chatActSig(it) {
  const t = chatActTicks.get(it.id), raw = it.raw || {}, q = chatActKind(raw) === 'hands' ? chatActQuestion(it) : null;
  return [chatActArmOf(it) ? 1 : 0, chatActBusy.get(it.id) || '', chatActError.get(it.id)?.text || '', t ? [...t.set].join('.') + (t.asking ? '?' : '') : '', JSON.stringify(raw.run_last || null), raw.done?.at || '',
    q ? JSON.stringify([q.run_login, q.run_last, q.run_left]) + (chatActStarted(raw.ticket, q.id) ? 1 : 0) : ''].join('\u0004');
}
const chatActStarted = (tid, qid) => typeof window.liveJobsFor === 'function' && window.liveJobsFor(tid).some(r => r.job.card === qid && r.job.state === 'running');

// The real act: at once, once, and never again while it runs. send() -> {ok, error}
async function chatActGo(tid, it, saying, send, focus) {
  const arm = chatActArmOf(it);
  if (!arm || Date.now() - arm.at < CHAT_ACT_MS || chatActBusy.has(it.id)) return false;
  chatActBusy.set(it.id, saying); chatActError.delete(it.id);
  chatCardRefill(tid, 'asked-card-card-' + it.id);
  const r = await Promise.resolve().then(send).catch(() => ({ok:false, error:'orch did not answer. Look at the ticket before you press it again.'}));
  chatActArmed.delete(it.id);
  if (!r?.ok) {
    const code = r?.error?.code, text = clean(r?.error?.message || (typeof r?.error === 'string' && r.error) || 'It did not work. Try again.');
    chatActError.set(it.id, {digest:it.digest, text});
    window.orch?.toast?.(text, 'error');
    if (code === 'decided') reviewApi().settled(it);
  }
  await Promise.resolve(refresh()).catch(() => {});  // busy until the page knows the answer
  chatActBusy.delete(it.id);
  chatCardRefill(tid, focus || 'asked-card-card-' + it.id);
  return !!r?.ok;
}
function chatActArm(tid, it, on) {
  if (chatActBusy.has(it.id)) return;
  if (on) chatActArmed.set(it.id, {digest:it.digest, at:Date.now()}); else chatActArmed.delete(it.id);
  chatActError.delete(it.id);
  const focusOn = 'asked-card-' + (on ? 'not-yet' : 'act') + '-' + it.id, log = document.activeElement?.closest?.('[data-live-chat]');
  chatActHold(tid, 'asked-card-act-' + it.id, () => chatCardRefill(tid, focusOn));
  [...(log?.querySelectorAll('[data-key]') || [])].find(n => n.dataset.key === focusOn)?.focus({preventScroll:true});  // the keyboard is on the way out, never on the act
}
// The step opens above its button, and that button keeps its place on the screen: a second click meets the same button.
function chatActHold(tid, key, redraw) {
  const find = () => [...document.querySelectorAll('[data-live-chat] .asked-card [data-key]')].find(n => n.dataset.key === key), was = find()?.getBoundingClientRect().top;
  redraw();
  const now = find(), log = now?.closest('[data-live-chat]');
  if (log && was !== undefined) log.scrollTop += now.getBoundingClientRect().top - was;
}
function chatActNode(r, tid) {
  const it = r.it, raw = it.raw, id = it.id, kind = chatActKind(raw), api = reviewApi(), arm = chatActArmOf(it), stuck = raw.key === 'stuck';
  const go = (answer, said) => chatCardSend(tid, it, {...answer, change:r.again}, said), failed = chatActError.get(id);
  const redraw = key => chatCardRefill(tid, 'asked-card-' + key + '-' + id);
  const o = {id, kind, family:CHAT_ACT_FAMILY[kind], label:CHAT_ACT_LABEL[kind], holds:[kind === 'live' || kind === 'run' ? 'only you can' : kind === 'blocked' ? '' : 'needs your hands', it.holds].filter(Boolean).join(' · '), when:r.at ? time(r.at) : '', title:it.title, text:it.why || '',
    state:r.phase, did:r.said, busy:chatActBusy.get(id) || '', error:failed?.digest === it.digest ? failed.text : '', open:r.again || stuck ? null : needAddress(id),
    onShow:() => { chatCardLater.delete(id); chatCardShown.add(id); redraw('card'); },
    onLater:r.again ? null : () => { chatCardLater.set(id, it.digest); chatCardShown.delete(id); chatActArmed.delete(id); redraw('show'); }};
  if (r.phase === 'done' && r.undo) return window.UI.chatAct({...o, act:{label:'Undo', say:'Undo: ' + it.title}, armed:!!arm, onArm:() => chatActArm(tid, it, true), onDisarm:() => chatActArm(tid, it, false),
    step:'This is the real step: ' + r.undo + '.', now:'Undo now', onNow:() => chatActGo(tid, it, 'Taking it back…', () => chatActUndo(it))});
  if (r.phase === 'done' && stuck) return window.UI.chatAct({...o, again:{label:'Another way', onClick:() => { chatCardShown.add(id); redraw('card'); }}});
  if (r.phase === 'done' && kind === 'try' && raw.change === true) return window.UI.chatAct({...o, again:{label:'Change', onClick:() => { chatCardBack.add(id); redraw('card'); }}});
  if (r.phase) return window.UI.chatAct(o);

  if (kind === 'live' || kind === 'run') {
    const v = chatActView(kind, it, w => window.UI.review.liveWord(w, true)), last = raw.run_last;
    Object.assign(o, v, {act:{label:v.label, icon:v.icon}, armed:!!arm, onArm:() => chatActArm(tid, it, true), onDisarm:() => chatActArm(tid, it, false)});
    if (kind === 'run') {
      if (last && !o.error) o.error = last.error || 'It did not work.';
      if (last) { o.output = last.output || ''; o.act.label = 'Run it again'; }
      o.onNow = () => chatActGo(tid, it, 'Running…', () => api.run({id, digest:it.digest, confirmed:raw.card.run.class === 'other'}));
      o.noWord = it.noLabel || 'Leave it off for now'; o.onNo = () => go({verdict:'no'}, o.noWord);
    } else if (stuck) {
      Object.assign(o, {text:raw.text, notes:[it.why].filter(Boolean), then:it.hint});
      o.onNow = () => chatActGo(tid, it, 'Putting it live…', () => api.answer({id, digest:it.digest, verdict:'ok', picked:'merge'}));
      const other = (raw.answers || []).find(a => a.picked !== 'merge');
      if (other) { o.noWord = other.label; o.onNo = () => go({verdict:'ok', picked:other.picked}, other.label); }
    } else {
      o.onNow = () => chatActGo(tid, it, 'Putting it live…', () => api.answer({id, digest:it.digest, verdict:'ok'}));
      o.noWord = it.noLabel || 'Don’t do it'; o.onNo = () => go({verdict:'no'}, o.noWord);
    }
  } else if (kind === 'blocked') {
    const ways = stuck ? (raw.answers || []).map(a => ({id:a.picked, label:a.label})) : chatCardView(it).answers || [];
    Object.assign(o, {text:stuck ? raw.text : it.why || '', notes:stuck ? [it.why].filter(Boolean) : it.facts || [], then:stuck ? it.hint : it.then || '',
      ways:ways.map(a => ({label:a.label, suggested:!!a.suggested, onClick:() => go({verdict:'ok', picked:a.id}, a.label)})), onSay:e => chatActSay(e)});
  } else if (kind === 'try') {
    const steps = (it.preview?.steps || []).filter(x => typeof x === 'string'), mine = chatActTicksOf(it), slot = chatCardSlot(it);
    const keep = next => chatActTicks.set(id, {...chatActTicksOf(it), ...next});
    Object.assign(o, {steps, ticked:mine.set, asking:mine.asking, okWord:'It works', noWord:'It does not work', draft:liveAskDrafts.get(slot) || '', onDraft:v => liveAskDrafts.set(slot, v),
      onTick:(i, on) => { const set = new Set(chatActTicksOf(it).set); if (on) set.add(i); else set.delete(i); keep({set}); redraw('tick-' + i); },
      onOk:() => go({verdict:'ok'}, 'It works'), onNo:() => { keep({asking:true}); redraw('text'); },
      onWrite:words => { const text = chatActWrong(steps, chatActTicksOf(it).set, words); if (text) go({verdict:'talk', note:{text}}, 'It does not work'); },
      onBack:r.again ? () => { chatCardBack.delete(id); redraw('again'); } : null});
  } else {
    o.text = it.why || ''; o.node = chatActRun(tid, it);
  }
  const node = window.UI.chatAct(o);
  node.tabIndex = -1;
  return node;
}
// "Say what to try": the keyboard goes to the message box; what is written there goes to the helper as always.
function chatActSay(button) {
  const box = button?.closest?.('[data-one-chat], .live-pane')?.querySelector('[data-live-msg-text]');
  box?.focus();
}
// The card of a command orch did not check, or a sign-in, with its live terminal: one node, whatever is drawn around it.
function chatActRun(tid, it) {
  const q = chatActQuestion(it), made = q && typeof runCardNode === 'function' ? runCardNode(tid, q, {started:chatActStarted(tid, q.id)}) : null, kept = chatActRuns.get(it.id);
  if (!made) return null;
  if (!kept || !window.UI.runTake?.(kept.runSwap || kept, made)) { chatActRuns.set(it.id, made); return made; }
  const node = kept.runSwap || kept, at = document.activeElement;
  if (node.contains?.(at)) requestAnimationFrame(() => { if (at.isConnected && document.activeElement !== at) at.focus({preventScroll:true}); });  // a moved node loses the keyboard
  chatActRuns.set(it.id, node);
  return node;
}
async function chatActUndo(it) {
  const r = await act('card.undo', {ticket:it.raw.ticket, key:it.raw.key, digest:it.digest}, {quiet:true});
  return r.ok ? {ok:true} : {ok:false, error:{message:String(r.text || 'It was not taken back. Try again.').slice(0, 300)}};
}
// An answered act as its one line: {raw, undo} with the words of Undo when orch can take it back; null: a plain line.
function chatActAgain(e) {
  const kind = e?.card_kind?.kind, raw = e && {id:e.id, key:e.key, ticket:e.ticket, ticket_key:e.ticket_key, ticket_title:e.ticket_title, text:e.text, card:e.card || {}, card_kind:e.card_kind, digest:e.digest, since:e.at, change:e.change === true};
  if (!raw || !e.digest || !chatActKind(raw) || e.decision?.action === 'send_back') return null;
  return kind === 'stuck' ? null : {raw, undo:typeof e.undo === 'string' ? e.undo : ''};
}
