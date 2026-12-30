'use strict';
// @ in a ticket's chat (ORCH-4701): typing @ and a few letters in any message box of a ticket (the Chat page, Review,
// the chat at the side, a Space) lists tickets and Spaces; in a shared chat only its workspaces. Picking one puts
// plain words into the message (a ticket's key and title, a Space's name, "@Kitchen"), which every helper can read;
// nothing else is sent. The free helper chats keep their own list (chatwork.js), which also brings context along.
const CHAT_AT_MAX = 8;
// The @word the cursor stands in: {from, q}, or null. "mail@home" is no @word.
function chatAtWord(text, caret) {
  const m = /(^|[\s(])@([^\s@]{0,40})$/.exec(String(text || '').slice(0, caret));
  return m ? {from:caret - m[2].length - 1, q:m[2].toLowerCase()} : null;
}
// What the list offers for q. x: {tickets:[{id, key, title, status}], spaces:[{id, name}], members:[name]}, own: this ticket.
function chatAtItems(q, x, own = '') {
  const hit = (...words) => !q || words.some(w => String(w || '').toLowerCase().includes(q));
  const open = (x.tickets || []).filter(t => t && t.key && t.id !== own && hit(t.key, t.title));
  const done = t => ['done', 'dropped'].includes(t.status) ? 1 : 0;
  return [...(x.members || []).filter(n => hit(n)).map(n => ({kind:'Workspace', label:n, put:'@' + n})),
    ...(x.spaces || []).filter(s => s && !s.finished && s.name && hit(s.name)).slice(0, 3).map(s => ({kind:'Space', label:s.name, put:'the Space \u201c' + s.name + '\u201d'})),
    ...open.map((t, n) => [t, n]).sort((a, b) => done(a[0]) - done(b[0]) || a[1] - b[1]).map(([t]) => ({kind:'Ticket', label:t.title, key:t.key, put:t.key + ' (' + String(t.title || '').slice(0, 80) + ')'}))].slice(0, CHAT_AT_MAX);
}
// The text with the picked words in place of the @word, and where the cursor goes.
function chatAtPut(text, word, caret, put) {
  const head = text.slice(0, word.from) + put + ' ', rest = text.slice(caret).replace(/^ /, '');
  return {text:head + rest, caret:head.length};
}
if (typeof module === 'object' && module.exports) module.exports = {chatAtWord, chatAtItems, chatAtPut};

// --- the page ---
if (typeof document === 'object' && document.addEventListener) {
  let at = null;  // {field, box, items, idx}
  const close = () => { at?.box.remove(); at?.field.removeAttribute('aria-activedescendant'); at?.field.removeAttribute('aria-controls'); at = null; };
  const draw = () => {
    at.box.replaceChildren(h('div', {className:'chat-pick-l', role:'listbox', id:'chat-at-list', 'aria-label':'What you can name'}, at.items.map((it, n) =>
      h('button', {type:'button', className:'menu-item chat-opt', role:'option', id:'chat-at-' + n, tabindex:'-1', 'aria-selected':String(n === at.idx), 'data-chat-at':String(n)},
        h('span', {className:'chat-opt-t'}, h('strong', {className:'truncate'}, it.label), it.key ? h('span', {className:'meta key'}, it.key) : null), h('span', {className:'chip'}, it.kind)))));
    at.field.setAttribute('aria-controls', 'chat-at-list'); at.field.setAttribute('aria-activedescendant', 'chat-at-' + at.idx);
    at.box.querySelector('[aria-selected=true]')?.scrollIntoView?.({block:'nearest'});
  };
  const look = field => {
    const word = chatAtWord(field.value, field.selectionStart), id = field.dataset.liveMsgText, form = field.closest('form') || field.parentElement;
    const t = word ? ticketOf(id) : null, g = t ? tcGroupOf(t) : null;
    const shared = tcShared(g);  // other workspaces read it: this workspace's ticket titles and Spaces are not offered
    const items = word ? chatAtItems(word.q, {tickets:shared ? [] : array(state?.tickets), spaces:shared ? [] : array(state?.spaces), members:shared ? tcOthers(g).map(m => clean(m.name)).filter(Boolean) : []}, id) : [];
    if (!items.length) return close();
    if (at?.field !== field) { close(); at = {field, box:h('div', {className:'menu-pop chat-pick', 'data-key':'chat-at'}), items, idx:0}; form.classList.add('chat-at-host'); form.append(at.box); }
    at.items = items; at.idx = Math.min(at.idx, items.length - 1); draw();
  };
  const choose = n => {
    const {field, items} = at, word = chatAtWord(field.value, field.selectionStart);
    if (word) {
      const next = chatAtPut(field.value, word, field.selectionStart, items[n].put);
      field.value = next.text; field.setSelectionRange(next.caret, next.caret);
    }
    close(); field.focus({preventScroll:true}); field.dispatchEvent(new Event('input', {bubbles:true}));
  };
  document.addEventListener('input', e => { if (e.target.matches?.('textarea[data-live-msg-text]')) look(e.target); });
  document.addEventListener('keydown', e => {  // before the box sends on Enter
    if (at && !at.box.isConnected) close();  // the page was drawn again
    if (!at || e.target !== at.field || e.isComposing) return;
    const n = at.items.length;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') at.idx = (at.idx + (e.key === 'ArrowDown' ? 1 : n - 1)) % n;
    else if (e.key !== 'Enter' && e.key !== 'Tab' && e.key !== 'Escape') return;
    e.preventDefault(); e.stopPropagation();
    if (e.key === 'Escape') close(); else if (e.key === 'Enter' || e.key === 'Tab') choose(at.idx); else draw();
  }, true);
  document.addEventListener('mousedown', e => {
    if (!at) return;
    const b = e.target.closest?.('[data-chat-at]');
    if (b && at.box.contains(b)) { e.preventDefault(); choose(Number(b.dataset.chatAt)); } else if (!at.box.contains(e.target)) close();
  });
  document.addEventListener('focusout', e => { if (at && e.target === at.field) setTimeout(() => { if (at && document.activeElement !== at.field) close(); }, 100); });
}
