'use strict';
// Chat, draft E part two (ORCH-4588, the owner's pick of ORCH-4569). On top of the helper's chats (pages/helperchats.js):
// - "@" in the box opens one list of tickets, spaces, workspaces, people and helpers (`orch chat pick`); the pick stays
//   in the words as @name, a chip above the field says what it does, and the sent message shows the chips and what
//   they did ("Anna was told", "The helper got the context of ORCH-12");
// - "#", the + menu and the chat's menu: Work on a ticket. Someone else's ticket asks once first; a tinted line in the
//   box says what the chat works on (Leave), its chip stands in the header, the chat has a line when it starts and ends;
// - the model of a chat (Auto, Fast, Best; Haiku, Sonnet, Opus under More), and "Auto chose: fast" under an answer;
// - the Memory meter: how full the helper's memory is, fast replies, what the chat cost, a warning near full with
//   Start a fresh chat. Nothing here makes a number up: no meter without the helper's own file.
const CW_MODELS = [['auto', 'Auto', 'orch picks for each message'], ['fast', 'Fast', 'Quick answers and small tasks', 'Low cost'], ['best', 'Best', 'For hard work; takes longer', 'Higher cost']];
const CW_NAMED = [['haiku', 'Haiku', 'The quickest, costs least'], ['sonnet', 'Sonnet', 'Good for most work'], ['opus', 'Opus', 'The strongest, costs most']];
const CW_ICON = {ticket:'ticket', space:'space', workspace:'box', person:'user', helper:'spark'};
const cwUi = {pick:null, seq:0, mentions:[], pending:{}, ask:null, more:false, els:null};
const cwStore = (() => { try { return window.localStorage || null; } catch { return null; } })();
const cwAsked = (() => { try { return JSON.parse(cwStore?.getItem('orch.chat.asked') || '{}') || {}; } catch { return {}; } })();
const cwSaveAsked = () => { try { cwStore?.setItem('orch.chat.asked', JSON.stringify(cwAsked)); } catch { /* this page only */ } };

// ---------------------------------------------------------------- plain data (tested in tests/chatwork.test.js)
// What a pick does, before sending.
function cwDoes(it) {
  if (it.kind === 'person') return it.label + (it.can_tell ? ' gets told' : it.relay ? ' has no phone to tell' : ' is not told');  // no relay here: no word about phones
  if (it.kind === 'helper') return it.label + ' is asked too';
  return 'The helper gets the context of ' + it.label;
}
// What a mention did, after sending (the result core kept on the message).
function cwDid(m) {
  const n = m.label || '';
  return {told:n + ' was told', no_phone:n + ' has no phone to tell', no_relay:n + ' was not told', not_told:n + ' could not be told', asked:n + ' was asked too',
    not_asked:n + ' could not be asked'}[m.result] || 'The helper got the context of ' + n;
}
// The words before the caret: an open "@" or "#" pick ({kind:'at'|'work', q, at}) or null.
function cwTrigger(before) {
  let m = /(^|\s)@([^\s@]{0,24})$/.exec(before);
  if (m) return {kind:'at', q:m[2], at:before.length - m[2].length - 1};
  m = /(^|\s)#([^\s#]{0,24})$/.exec(before);
  return m ? {kind:'work', q:m[2], at:before.length - m[2].length - 1} : null;
}
// The tinted line in the box: "Working on ORCH-12 · Anna's ticket · Review".
function cwOnText(on) {
  if (!on) return '';
  if (on.gone) return on.label + ' is gone. Leave it to go on in a free chat.';
  if (on.kind === 'space') return 'Working on ' + on.label + ' · Space';
  return 'Working on ' + on.label + ' · ' + (on.owner ? on.owner + '\u2019s ticket' : 'Your ticket') + (on.state ? ' · ' + on.state : '');
}
// The meter's words: the level line, the fast replies line and the sentence under it.
function cwMeterWords(meter) {
  const pct = meter.pct, level = meter.level === 'full' ? 'Almost full' : meter.level === 'soon' ? 'A new chat soon' : 'Room for a lot more';
  let fast = '', said = '';
  if (meter.fast && Number.isFinite(meter.fast.left_s)) {
    const min = Math.max(1, Math.round(meter.fast.left_s / 60));
    fast = 'Fast replies for ' + min + ' more min';
    said = 'The helper still has this chat at hand, so answers come quicker and cost less.';
  } else if (meter.fast && Number.isFinite(meter.fast.ago_s)) {
    const min = Math.max(1, Math.round(meter.fast.ago_s / 60));
    fast = 'Fast replies ran out ' + (min >= 120 ? Math.round(min / 60) + ' h' : min + ' min') + ' ago';
    said = 'The helper has to read this chat again, so the next answer takes a little longer and costs a bit more.';
  }
  return {pct, level, fast, said, cold:!!meter.fast && !Number.isFinite(meter.fast.left_s)};
}
// Money at list price: "$0.42", "less than $0.01".
function cwMoney(usd) {
  if (!Number.isFinite(usd)) return '';
  return usd > 0 && usd < 0.01 ? 'less than $0.01' : '$' + usd.toFixed(2);
}
const cwTokens = n => Number.isFinite(n) ? n.toLocaleString('en-US') + ' tokens' : '';
// "Auto chose: fast" from the model that really answered.
function cwChose(model) {
  if (!model) return '';
  return model === 'opus' || model === 'fable' ? 'best' : 'fast';
}
const cwLabel = name => (CW_NAMED.find(x => x[0] === name) || [])[1] || '';
// The text with each @name of a sent mention cut out as its own piece: ['Tell ', {m}, ' about it'].
function cwSplit(text, mentions) {
  let parts = [String(text || '')];
  [...mentions].sort((a, b) => String(b.label).length - String(a.label).length).forEach(m => {
    const tag = '@' + m.label;
    parts = parts.flatMap(p => typeof p !== 'string' ? [p] : p.split(tag).flatMap((s, i) => i ? [m, s] : [s]));
  });
  return parts.filter(p => p !== '');
}

// The picks that are still in the words. "@Anna" is not "@Ann" and "@ORCH-12" is not "@ORCH-1": a longer pick is
// taken out first, and a digit right after the name makes it another one.
function cwPicked(text, picks) {
  return picks.filter(m => {
    const longer = picks.map(p => p.label).filter(l => l !== m.label && l.startsWith(m.label)).sort((a, b) => b.length - a.length);
    const rest = longer.reduce((t, l) => t.split('@' + l).join(' '), String(text || ''));
    return rest.split('@' + m.label).slice(1).some(after => !/^\d/.test(after));
  });
}

if (typeof module === 'object' && module.exports) {
  module.exports = {cwPicked, cwDoes, cwDid, cwTrigger, cwOnText, cwMeterWords, cwMoney, cwChose, cwSplit, CW_MODELS, CW_NAMED};
} else {
// ---------------------------------------------------------------- the open chat's own state
const cwChat = () => (typeof hcSelected === 'function' ? hcSelected() : 'new');
const cwRow = () => { const cid = cwChat(); return cid === 'new' ? null : (typeof hcRow === 'function' ? hcRow(cid) : null); };
const cwOn = () => cwChat() === 'new' ? cwUi.pending.on || null : cwRow()?.on || null;
const cwModel = () => cwChat() === 'new' ? cwUi.pending.model || 'auto' : cwRow()?.model || 'auto';
const cwLive = () => typeof hcOn === 'function' && hcOn();
const cwField = () => cwUi.els?.field || null;

// ---------------------------------------------------------------- the box: two buttons in its bottom line, the
// tinted line and the picks above the field, the list above the box
const cwLeadWithoutWork = chatBoxLead;
chatBoxLead = id => {
  const base = cwLeadWithoutWork(id);
  if (id !== 'chat' || !cwLive()) return base;
  const work = h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-cw':'work', 'data-key':'hc-plus-work'}, iconEl('ticket'), h('span', {}, 'Work on a ticket'));
  base?.querySelector?.('[data-key="hc-plus-make"]')?.after(work);
  const model = h('span', {className:'chat-slot', 'data-key':'cw-model-slot'}), meter = h('span', {className:'chat-slot', 'data-key':'cw-meter-slot'});
  cwUi.slots = {model, meter};
  return [base, model, meter];
};
const cwMountedWithoutWork = chatBoxMounted;
chatBoxMounted = (id, composer, host) => {
  cwMountedWithoutWork(id, composer, host);
  if (id !== 'chat' || !composer?.field || !cwLive()) return;
  const field = composer.field, form = host.querySelector('form');
  const onbar = h('div', {className:'chat-onbar', role:'status', 'data-key':'cw-onbar', hidden:true});
  const ment = h('div', {className:'chat-ment', role:'status', 'data-key':'cw-ment', hidden:true});
  const pick = h('div', {className:'menu-pop chat-pick', id:'cw-pick', hidden:true, 'data-key':'cw-pick'});
  form?.prepend(onbar, ment);
  host.append(pick);
  cwUi.els = {host, field, onbar, ment, pick, label:field.placeholder};
  field.addEventListener('input', cwInput);
  host.addEventListener('keydown', cwKeys, true);  // before the box sends on Enter
  pick.addEventListener('mousedown', e => { if (!e.target.closest('input')) e.preventDefault(); });  // the field keeps the focus
  cwSync();
};
// After every drawing of the page: the box shows the open chat's line, picks, model and meter.
function cwSync() {
  const els = cwUi.els;
  if (!els?.host?.isConnected || !cwLive()) return;
  const on = cwOn();
  els.onbar.hidden = !on;
  const said = on ? cwOnText(on) : '';
  if (on && els.onbar.dataset.said !== said) {  // drawn again only when it changed: a focused Leave keeps its focus
    els.onbar.dataset.said = said;
    els.onbar.replaceChildren(iconEl(CW_ICON[on.kind] || 'ticket'), h('span', {className:'grow truncate'}, cwOnText(on)),
      h('button', {type:'button', className:'btn ghost sm', 'data-cw':'leave', title:'Back to a free chat'}, 'Leave'));
  }
  els.field.placeholder = on && !on.gone ? 'Tell the helper what to do on ' + on.label : els.label;
  cwDrawMentions();
  if (cwUi.slots) {
    cwFill(cwUi.slots.model, state?.chat?.models ? cwModelMenu() : null);
    cwFill(cwUi.slots.meter, state?.chat?.meter ? cwMeter(state.chat.meter) : null);
  }
}

// A button's menu drawn again keeps open (and its Details open) when it was, and the focus inside it.
function cwFill(slot, next) {
  const was = slot.firstElementChild, open = !!was?.open, inner = !!was?.querySelector('details[open]');
  const focus = was?.contains(document.activeElement) ? document.activeElement.dataset?.model || document.activeElement.dataset?.cw || 'summary' : '';
  if (!next) { slot.replaceChildren(); return; }
  if (open) next.open = true;
  if (inner) next.querySelector('.menu-pop details')?.setAttribute('open', '');
  slot.replaceChildren(next);
  if (focus) (next.querySelector(`[data-model="${focus}"]`) || next.querySelector(`[data-cw="${focus}"]`) || next.querySelector('summary'))?.focus({preventScroll:true});
}

// ---------------------------------------------------------------- "@" and "#": one list above the box
function cwInput() {
  const field = cwField();
  if (!field) return;
  cwDrawMentions();
  const before = field.value.slice(0, field.selectionStart ?? field.value.length);
  const t = cwTrigger(before);
  if (t) cwOpen(t.kind, {q:t.q, at:t.at});
  else if (cwUi.pick && !cwUi.pick.search) cwClose();
}
function cwOpen(kind, o = {}) {
  const fresh = !cwUi.pick || cwUi.pick.kind !== kind;
  const was = fresh ? null : cwUi.pick, q = o.q || '';
  // got: the words the items are the answer to (ORCH-4875)
  cwUi.pick = {kind, q, got:was ? was.got : null, at:o.at ?? -1, search:!!o.search, from:o.from || cwUi.pick?.from || null, idx:was && was.q === q ? was.idx : 0, items:cwUi.pick && !fresh ? cwUi.pick.items : [], groups:cwUi.pick && !fresh ? cwUi.pick.groups : null};
  document.querySelectorAll('.chat-page details.menu[open]').forEach(d => { d.open = false; });
  cwDraw();
  cwFetch();
}
async function cwFetch() {
  const p = cwUi.pick, seq = ++cwUi.seq;
  if (!p) return;
  const q = p.q;
  p.enter = false;  // typing on takes a waiting Enter back
  let d = null;
  try {
    const res = await fetch('/api/chat/pick?for=' + p.kind + '&q=' + encodeURIComponent(q), {cache:'no-store'});
    d = res.ok ? await res.json() : null;
  } catch { d = null; }
  if (seq !== cwUi.seq || cwUi.pick !== p) return;  // a newer search took its place
  p.groups = d && Array.isArray(d.groups) ? d.groups : [];
  p.failed = !d;
  p.items = p.groups.flatMap(g => array(g.items).map(it => ({...it, group:g.name})));
  p.idx = Math.min(p.idx, Math.max(0, p.items.length - 1));
  p.got = q;
  if (p.enter && p.items.length) { cwChoose(p.items[p.idx]); return; }
  p.enter = false;
  cwDraw();
}
function cwDraw() {
  const p = cwUi.pick, el = cwUi.els?.pick, field = cwField();
  if (!el || !p) return;
  const at = p.kind === 'at', list = h('div', {className:'chat-pick-l', role:'listbox',
    'aria-label':at ? 'Mention a ticket, a space, a workspace, a person or a helper' : 'Work on a ticket'});
  let group = null;
  p.items.forEach((it, i) => {
    if (it.group !== group) { group = it.group; list.append(h('p', {className:'eyebrow', role:'presentation'}, it.group)); }
    list.append(h('button', {type:'button', className:'menu-item chat-opt', id:'cw-opt-' + i, tabIndex:-1, role:'option', 'aria-selected':String(i === p.idx), 'data-cw-opt':String(i)},
      iconEl(CW_ICON[it.kind] || 'ticket'), h('span', {className:'chat-opt-t'}, chatText('span', 'truncate', it.label), chatText('span', 'meta truncate', it.sub)),
      it.state ? h('span', {className:'chip ' + (it.status === 'review' || it.status === 'waiting' ? 'attn' : it.status === 'active' ? 'info' : 'outline')}, it.state) : null));
  });
  if (!p.groups) list.append(chatText('p', 'meta chat-pick-none', 'Looking…'));
  else if (p.failed) list.append(chatText('p', 'meta chat-pick-none', 'Could not load the list. Type again to try once more.'));
  else if (!p.items.length) list.append(chatText('p', 'meta chat-pick-none', p.q ? 'Nothing found for “' + p.q + '”.' : at ? 'Nothing to mention yet.' : 'No open tickets or spaces.'));
  const kids = [];
  if (p.search) {
    let inp = el.querySelector('input');
    if (!inp) {
      inp = h('input', {type:'search', className:'input chat-pick-q', placeholder:'Search tickets and spaces', 'aria-label':'Search tickets and spaces', 'aria-controls':'cw-pick'});
      inp.addEventListener('input', () => { p.q = inp.value.trim(); p.idx = 0; cwFetch(); });
      inp.addEventListener('keydown', cwKeys);
    }
    kids.push(inp);
  }
  kids.push(list);
  kids.push(chatText('p', 'meta chat-pick-f', at ? (p.q ? '' : 'Type to find more. ') + 'A person gets told; a ticket, a space or a workspace gives the helper its context.'
    : 'The chat then works on it: the helper has its steps and what was done so far.'));
  el.replaceChildren(...kids);
  el.dataset.kind = p.kind; el.hidden = false;
  const on = list.querySelector('[aria-selected=true]');
  const owner = p.search ? el.querySelector('input') : field;
  if (p.search && document.activeElement !== owner) owner?.focus({preventScroll:true});
  if (field && !p.search) field.setAttribute('aria-controls', 'cw-pick');
  if (on) owner?.setAttribute('aria-activedescendant', on.id); else owner?.removeAttribute('aria-activedescendant');
  on?.scrollIntoView?.({block:'nearest'});
}
function cwClose(back) {
  const p = cwUi.pick, el = cwUi.els?.pick, field = cwField();
  cwUi.pick = null; cwUi.seq++;
  if (el) { el.hidden = true; el.replaceChildren(); }
  field?.removeAttribute('aria-activedescendant'); field?.removeAttribute('aria-controls');
  if (back) (p?.search && p.from?.isConnected ? p.from : field)?.focus({preventScroll:true});
}
function cwKeys(e) {
  const p = cwUi.pick;
  if (cwUi.ask && e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); cwAskOff(true); return; }
  if (!p || (e.target === cwField() && p.search)) return;
  const n = p.items.length;
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); e.stopPropagation(); if (n) { p.idx = (p.idx + (e.key === 'ArrowDown' ? 1 : n - 1)) % n; cwDraw(); } }
  else if (e.key === 'Enter' || e.key === 'Tab') {
    // the list still shows the answer to an earlier letter: the pick is made when the one for these words is here
    if (p.got !== p.q) { e.preventDefault(); e.stopPropagation(); p.enter = true; return; }
    if (!n) { cwClose(); return; }  // nothing to pick: Enter sends, Tab moves on
    e.preventDefault(); e.stopPropagation(); cwChoose(p.items[p.idx]);
  } else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); cwClose(true); }
}
function cwChoose(it) {
  const p = cwUi.pick, field = cwField();
  if (!p || !it || !field) return;
  const v = field.value, c = field.selectionStart ?? v.length;
  if (p.kind === 'at') {
    const word = '@' + it.label + ' ';
    cwClose();
    field.value = v.slice(0, p.at) + word + v.slice(c); field.setSelectionRange(p.at + word.length, p.at + word.length);
    if (!cwUi.mentions.some(m => m.kind === it.kind && m.id === it.id)) cwUi.mentions.push(it);
    field.dispatchEvent(new Event('input', {bubbles:true})); field.focus({preventScroll:true});
    return;
  }
  if (!p.search && p.at >= 0) { field.value = v.slice(0, p.at) + v.slice(c); field.dispatchEvent(new Event('input', {bubbles:true})); }
  cwClose(); field.focus({preventScroll:true});
  if (it.owner && !cwAsked[it.id + ':' + it.owner]) cwAskOwner(it); else cwBind(it, !!it.owner);
}
// The picks of the message being written: a chip each above the field, with what it does.
function cwDrawMentions() {
  const els = cwUi.els, field = cwField();
  if (!els || !field) return;
  cwUi.mentions = cwPicked(field.value, cwUi.mentions);
  els.ment.hidden = !cwUi.mentions.length;
  els.ment.replaceChildren(...cwUi.mentions.map(m => h('span', {className:'chat-ment-i'}, cwChip(m), chatText('span', 'meta', m.does || cwDoes(m)))));
}
const cwChip = m => h('span', {className:'chip outline chat-mchip'}, iconEl(CW_ICON[m.kind] || 'ticket'), h('span', {className:'sr-only'}, '@'), clean(m.label));

// ---------------------------------------------------------------- someone else's ticket: asked once
function cwAskOwner(it) {
  cwAskOff();
  const yes = h('button', {type:'button', className:'btn primary sm', 'data-cw':'ask-yes'}, 'Work on it');
  const no = h('button', {type:'button', className:'btn ghost sm', 'data-cw':'ask-no'}, 'Not now');
  const el = h('div', {className:'menu-pop chat-pick chat-ask-own', role:'alertdialog', 'aria-label':'This is ' + it.owner + '\u2019s ticket', 'data-key':'cw-ask-own'},
    h('strong', {}, 'This is ' + clean(it.owner) + '\u2019s ticket. Work on it anyway?'),
    chatText('p', 'meta', it.label + ' · ' + it.sub + '. ' + it.owner + ' sees what you and the helper do on it.'),
    h('div', {className:'row'}, yes, no));
  cwUi.ask = {it, el};
  cwUi.els?.host.append(el);
  yes.focus({preventScroll:true});
}
function cwAskOff(back) {
  cwUi.ask?.el.remove(); cwUi.ask = null;
  if (back) cwField()?.focus({preventScroll:true});
}
async function cwBind(it, anyway) {
  const cid = cwChat();
  const on = {kind:it.kind, id:it.id, label:it.label, title:it.sub, owner:it.owner || '', state:it.state || '', anyway};
  if (cid === 'new') { cwUi.pending.on = on; cwSync(); return; }
  const ok = await chatOperation('chat.on', {chat:cid, kind:it.kind, id:it.id, anyway}, 'Could not work on ' + it.label + '.');
  if (ok) render();
}
async function cwLeave() {
  const cid = cwChat();
  if (cid === 'new') { delete cwUi.pending.on; cwSync(); return; }
  if (await chatOperation('chat.on', {chat:cid, leave:true}, 'Could not leave the ticket.')) render();
  cwField()?.focus({preventScroll:true});
}

// ---------------------------------------------------------------- the model of this chat
function cwModelMenu() {
  const now = cwModel(), named = CW_NAMED.some(x => x[0] === now), more = cwUi.more || named;
  const word = ([...CW_MODELS, ...CW_NAMED].find(x => x[0] === now) || CW_MODELS[0])[1];
  const item = ([id, name, line, cost]) => h('button', {type:'button', className:'menu-item', role:'menuitemradio', 'aria-checked':String(id === now), 'data-cw':'model', 'data-model':id},
    h('span', {className:'grow'}, h('span', {}, name), chatText('span', 'meta', line)), cost ? chatText('span', 'meta chat-model-cost', cost) : null, iconEl('check'));
  return h('details', {className:'menu menu-up chat-up chat-model', 'data-key':'cw-model'},
    h('summary', {className:'btn ghost sm', 'aria-label':'Model for this chat: ' + word}, h('span', {}, word), iconEl('chevron-up')),
    h('div', {className:'menu-pop', role:'menu'}, h('p', {className:'eyebrow'}, 'Model for this chat'), CW_MODELS.map(item),
      h('button', {type:'button', className:'menu-item chat-model-more', 'aria-expanded':String(more), 'data-cw':'model-more'}, h('span', {className:'grow'}, 'More'), iconEl(more ? 'chevron-up' : 'chevron-down')),
      more ? CW_NAMED.map(item) : null));
}
async function cwSetModel(id) {
  const cid = cwChat();
  if (cid === 'new') { cwUi.pending.model = id; cwSync(); return; }
  if (await chatOperation('chat.model', {chat:cid, model:id}, 'Could not change the model.')) render();
}

// ---------------------------------------------------------------- what this chat used
// A CSS value set through the style object: the page's rules refuse a style attribute.
const cwVar = (el, name, value) => { el.style?.setProperty?.(name, value); return el; };
function cwMeter(meter) {
  const w = cwMeterWords(meter), full = meter.level === 'full';
  const row = (a, b) => h('div', {className:'chat-stat-row'}, chatText('span', 'meta truncate', a), chatText('span', '', b));
  const cost = cwRow()?.cost, answers = chatConversation().filter(m => m.by !== 'you' && m.use);
  const last = answers.at(-1)?.use;
  const each = answers.map(a => {
    const q = chatConversation().filter(m => m.by === 'you' && String(m.at || '') <= String(a.at || '')).at(-1);
    return row(String(q?.text || 'Answer').split('\n')[0].slice(0, 60), [cwTokens(a.use.tokens), cwMoney(a.use.usd)].filter(Boolean).join(' · '));
  });
  const pop = h('div', {className:'menu-pop', role:'group', 'aria-label':'What this chat used'},
    full ? h('div', {className:'chat-meter-warn', role:'alert'}, iconEl('bell'), h('span', {className:'grow'}, h('strong', {}, 'Memory almost full: start a fresh chat'),
      chatText('span', 'meta', 'The helper begins to forget the start of this chat. A fresh chat can read this one.'))) : null,
    full && cwChat() !== 'new' ? h('button', {type:'button', className:'btn outline sm', 'data-cw':'fresh', 'data-key':'cw-fresh'}, 'Start a fresh chat') : null,
    h('div', {className:'progress-labeled'}, h('span', {className:'progress-text'}, h('span', {}, 'Memory ' + w.pct + '% full'), h('span', {}, w.level)),
      h('div', {className:'progress', role:'img', 'aria-label':'Memory ' + w.pct + '% full'}, cwVar(h('span', {}), '--value', w.pct + '%'))),
    w.fast ? h('p', {className:'chat-warm' + (w.cold ? ' cold' : '')}, iconEl(w.cold ? 'clock' : 'bolt'), h('span', {}, w.fast)) : null,
    w.said ? chatText('p', 'meta', w.said) : null,
    Number.isFinite(cost?.usd) ? row('Cost so far', cwMoney(cost.usd)) : null,
    h('details', {}, h('summary', {}, 'Details'),
      last ? row('This answer', cwTokens(last.tokens)) : null,
      cost ? row('This chat', cwTokens(cost.tokens)) : null,
      each,
      chatText('p', 'meta', 'All your chats share the helper\u2019s memory. Costs are at list price; on a subscription they count toward its limit.')));
  return h('details', {className:'menu menu-up chat-up chat-meter' + (full ? ' full' : ''), 'data-key':'cw-meter'},
    h('summary', {className:'btn ghost sm', 'aria-label':'Memory ' + w.pct + '% full' + (full ? ', almost full' : '') + '. What this chat used'},
      cwVar(h('span', {className:'chat-ring', 'aria-hidden':'true'}), '--f', String(w.pct / 100)), h('span', {}, h('span', {className:'chat-meter-w'}, 'Memory '), w.pct + '%')),
    pop);
}

// ---------------------------------------------------------------- what goes out with the message
hcPicks = text => cwPicked(text, cwUi.mentions).slice(0, 8);
hcPutPicks = picks => picks.forEach(p => { if (!cwUi.mentions.some(m => m.kind === p.kind && m.id === p.id)) cwUi.mentions.push(p); });
const cwSayWithoutWork = chatSayArgs;
chatSayArgs = args => {
  const out = cwSayWithoutWork(args);
  if (!cwLive()) return out;
  const picked = hcPicks(out.text);
  if (picked.length) out.mentions = picked.map(m => ({kind:m.kind, id:m.id}));
  if (out.new) {
    const p = cwUi.pending;
    if (p.on) out.on = {kind:p.on.kind, id:p.on.id, anyway:!!p.on.anyway};
    if (p.model && p.model !== 'auto') out.model = p.model;
    if (p.fresh) out.fresh = p.fresh;
  }
  return out;
};
// The picks and a new chat's choices are kept until the message really went out: a refused or failed send (Retry)
// goes out again with them.
const cwSendWithoutWork = chatSay;
chatSay = async (text, files) => {
  const ok = await cwSendWithoutWork(text, files);
  if (ok && cwLive()) { cwUi.mentions = []; cwUi.pending = {}; cwSync(); }
  return ok;
};

// ---------------------------------------------------------------- the chat: the header chip, the sent picks, the
// lines when the chat starts and stops working on a ticket, "Auto chose" under an answer
const cwHeaderWithoutWork = chatHeader;
chatHeader = function (g) {
  const head = cwHeaderWithoutWork(g);
  if (g || !cwLive() || !head?.querySelector) return head;
  const on = cwOn(), row = head.querySelector('.chat-head-row');
  if (on && row && !on.gone) row.append(h('a', {className:'chip outline chat-on-chip', href:on.kind === 'space' ? '#space/' + encodeURIComponent(on.id) : chatLink(on.id), 'data-key':'cw-on-chip', title:clean(on.title || '')}, iconEl(CW_ICON[on.kind] || 'ticket'), clean(on.label)));
  const pop = head.querySelector('[data-key="hc-chat-menu"] .menu-pop');
  if (pop) pop.prepend(h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-cw':'work', 'data-key':'hc-menu-work'}, iconEl('ticket'), h('span', {}, on ? 'Work on another ticket' : 'Work on a ticket')));
  return head;
};
// Each line of the chat's work (bound, left) after the message it came after.
function cwLines() {
  const log = array(cwRow()?.on_log), conv = chatConversation(), at = new Map();
  for (const x of log) {
    const after = conv.filter(m => String(m.at || '') <= String(x.at)).at(-1)?.id || '';
    at.set(after, [...(at.get(after) || []), x]);
  }
  return at;
}
const cwLine = x => h('p', {className:'chat-now', role:'status', 'data-key':'cw-now-' + x.at}, iconEl(x.kind === 'space' ? 'space' : 'ticket'),
  chatText('span', '', x.off ? 'Back to a free chat. ' + x.label + ' keeps what was done.' : 'Now working on ' + x.label + (x.title ? ' · ' + x.title : '') + '. The helper has its steps and what was done so far.'));
const cwMessageWithoutWork = chatMessage;
chatMessage = function (m, previous, g, index, readOnly, lastMine, after = null) {
  const el = cwMessageWithoutWork(m, previous, g, index, readOnly, lastMine, after);
  if (g || !cwLive() || !el?.querySelector) return el;
  const sent = array(m.mentions);
  if (m.by === 'you' && sent.length) {
    const bubble = el.querySelector('.msg-bubble');
    if (bubble) {
      const walker = document.createTreeWalker(bubble, NodeFilter.SHOW_TEXT), nodes = [];
      while (walker.nextNode()) if (sent.some(s => walker.currentNode.data.includes('@' + s.label))) nodes.push(walker.currentNode);
      nodes.forEach(n => n.replaceWith(...cwSplit(n.data, sent).map(p => typeof p === 'string' ? p : cwChip(p))));
      bubble.after(chatText('p', 'meta chat-told', [...new Set(sent.map(cwDid))].join(' · ')));
    }
  }
  if (m.by !== 'you' && cwModel() === 'auto' && m.use?.model) {
    const tools = el.querySelector('.msg-actions'), how = cwChose(m.use.model);
    if (tools && how) tools.append(h('span', {className:'meta chat-picked', title:'The model was ' + (cwLabel(m.use.model) || m.use.model)}, 'Auto chose: ' + how));
  }
  const lines = cwUi.lineMap?.get(m.id);
  return lines ? fragment(el, ...lines.map(cwLine)) : el;
};
const cwThreadEndWithoutWork = chatThreadEnd;
chatThreadEnd = g => {
  const end = cwThreadEndWithoutWork(g);
  const early = cwLive() ? cwUi.lineMap?.get('') : null;  // a line before any message (a chat bound before it began)
  return early ? fragment(...early.map(cwLine), end) : end;
};
const cwPageWithoutWork = chatPage;
chatPage = function () {
  cwUi.lineMap = cwLive() ? cwLines() : null;
  const out = cwPageWithoutWork();
  if (cwLive()) queueMicrotask?.(cwSync);
  if (cwUi.lastChat !== cwChat()) { cwUi.lastChat = cwChat(); cwUi.mentions = []; cwAskOff(); cwClose(); if (cwChat() !== 'new') cwUi.pending = {}; }
  return out;
};

// ---------------------------------------------------------------- clicks
async function cwClick(event) {
  const opt = event.target.closest?.('[data-cw-opt]');
  if (opt && cwUi.pick) { cwChoose(cwUi.pick.items[Number(opt.dataset.cwOpt)]); return; }
  const b = event.target.closest?.('[data-cw]');
  if (!b) {
    if (cwUi.pick && !event.target.closest?.('.chat-pick, .composer-field')) cwClose();
    if (cwUi.ask && !event.target.closest?.('.chat-ask-own')) cwAskOff();
    return;
  }
  if (!b.closest('.chat-page')) return;
  const a = b.dataset.cw;
  if (a === 'work') {
    event.stopPropagation();
    document.querySelectorAll('.chat-page details.menu[open]').forEach(d => { d.open = false; });
    cwField()?.focus({preventScroll:true});
    cwOpen('work', {search:true, from:b.closest('details')?.querySelector('summary') || null});
    return;
  }
  if (a === 'leave') return cwLeave();
  if (a === 'ask-yes') { const it = cwUi.ask?.it; cwAskOff(true); if (it) { cwAsked[it.id + ':' + it.owner] = 1; cwSaveAsked(); cwBind(it, true); } return; }
  if (a === 'ask-no') { cwAskOff(true); return; }
  if (a === 'model-more') {  // the menu is drawn again with or without the named models, and stays open
    cwUi.more = !cwUi.more; cwSync();
    const d = document.querySelector('.chat-page [data-key="cw-model"]');
    if (d) { d.open = true; d.querySelector('[data-cw="model-more"]')?.focus({preventScroll:true}); }
    return;
  }
  if (a === 'model') { b.closest('details')?.removeAttribute('open'); return cwSetModel(b.dataset.model); }
  if (a === 'fresh') {
    const from = cwChat();
    b.closest('details')?.removeAttribute('open');
    if (typeof hcSelect === 'function') hcSelect('new');
    cwUi.pending = {fresh:from};
    window.orch?.toast?.('A fresh chat: your next message starts the helper fresh. It can read the chat you came from.', 'ok');
  }
}
if (typeof document === 'object' && document.addEventListener) document.addEventListener('click', cwClick);
}
