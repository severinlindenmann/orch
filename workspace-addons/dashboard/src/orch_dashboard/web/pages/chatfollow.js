'use strict';
// The chat comes along (ORCH-4701, the owner picked draft C): the Live panel at the right shows the chat of what the
// page shows (a ticket, the card on Review, a Space's lead helper). It changes its chat only when the page shows
// something else, and never while a chat is pinned, has words not sent yet, or stands beside others: then one line says
// what the page shows, with one button to go there. The Chat page shows the same chat large, so nothing follows there.
const CHAT_FOLLOW_WIDE = 1280;  // from this window width the panel opens by itself, once, until the person places it
const CHAT_FILTERS = [['all', 'All'], ['working', 'Working'], ['tickets', 'Tickets'], ['spaces', 'Spaces']];

// The chat a page belongs to ('' = none). x: {kind, id} of the route, card and side (Review: the card on screen, the
// ticket open beside it, which has its own Chat tab), lead (the Space's lead helper), tab.
function chatFollowWant(x) {
  const id = x?.kind === 'ticket' ? x.id : x?.kind === 'review' && !x.side ? x.card : x?.kind === 'space' && x.tab !== 'chat' ? x.tab === 'review' ? (x.side ? '' : x.card) : x.lead : '';
  return /^[A-Za-z0-9_-]{1,64}$/.test(String(id || '')) ? String(id) : '';
}
// One look at the page: {go: the chat to change to, look: the chat the line names, open: the panel opens by itself}.
// was: what the page showed at the last look; mode, last, panes, cur: the panel (live-layer.js); held: pinned or typed;
// talk: there is a conversation to show (a panel with only the Start choice never opens by itself).
function chatFollowStep({want, was, cur, panes, mode, last, held, fresh, wide, phone, talk = true}) {
  const self = !!fresh && !!wide && talk;
  const out = {go:'', look:'', open:false};
  if (!want || phone) return out;
  const alone = (panes || []).length < 2 && (fresh || mode === 'right' || (['bar', 'side'].includes(mode) && last === 'right'));
  if (!alone) return out;
  if (cur === want) { out.open = self; if (self) out.go = want; return out; }
  if (cur && (held || was === want)) { out.look = want; return out; }  // was === want: the person chose another chat here
  out.go = want; out.open = self;
  return out;
}
// The list's filter: rows {id, state, space}. Working: a helper works on it or waits for you.
function chatFilterRow(row, filter) {
  if (filter === 'working') return ['working', 'you'].includes(row?.state);
  if (filter === 'spaces') return !!row?.space;
  if (filter === 'tickets') return /^t_/.test(String(row?.id || '')) && !row?.space;
  return true;
}
if (typeof module === 'object' && module.exports) module.exports = {CHAT_FILTERS, chatFollowWant, chatFollowStep, chatFilterRow};

// --- the page ---
let chatFollowWas = '', chatFollowLook = '', chatFollowHeld = false;
function chatFollowPage() {
  const r = route(), review = r.kind === 'review' || (r.kind === 'space' && r.tab === 'review');
  const card = review && typeof reviewListCur === 'string' ? /^core:(?:q|review):(t_[a-z0-9]{6,16})(?::|$)/.exec(reviewListCur)?.[1] || '' : '';
  const lead = r.kind === 'space' && typeof spUi === 'object' ? spUi.data.get(r.id)?.lead?.ticket?.id || '' : '';
  const id = chatFollowWant({kind:r.kind, tab:r.tab, id:r.id, card, side:review && typeof reviewTicketId === 'function' ? reviewTicketId() : '', lead});
  const sess = id && liveLayerSession(id);  // an address may name the ticket by its key
  return sess ? sess.id : '';
}
// A helper is on it or was, or someone wrote in its chat.
function chatFollowTalk(id) {
  const sess = id && liveLayerSession(id);
  return !!sess && (sess.running || !!sess.kind || !!window.liveStoppedPane?.(sess, false) || oneChatSpoken(ticketOf(sess.id)));
}
function chatFollow() {
  if (snapshot || !liveLayerPage()) return;
  const s = liveLayerModel(), want = chatFollowPage(), pinned = liveLayerPins().includes(s.cur);
  const held = !!s.cur && (pinned || !!String(liveMsgDraft.get(s.cur) || '').trim() || !!window.liveMsgFiles?.(s.cur));
  // let go (unpinned, or the words were sent): the chat follows the page again
  const was = chatFollowHeld && !held ? '' : chatFollowWas;
  const step = chatFollowStep({want, was, cur:s.cur, panes:s.panes, mode:s.mode, last:s.last, held, fresh:!!s.fresh, wide:window.innerWidth >= CHAT_FOLLOW_WIDE, phone:liveLayerPhone(), talk:chatFollowTalk(want)});
  chatFollowWas = want; chatFollowHeld = held; chatFollowLook = step.look;
  if (step.go) liveLayerDo({type:'follow', key:step.go, open:step.open});
}
// A chat stands once on a page: where the page shows the same conversation itself (the Chat page, Review's Chat tab, a
// Space's Chat tab) the panel is put away, and it is back on the next page. Opened by the person there, it stays.
let chatOpenedAt = '';
const chatFollowOpened = () => { chatOpenedAt = location.hash; };
function chatFollowAside(s, where) {
  if (snapshot || ['bar', 'side'].includes(where) || s.panes.length !== 1 || chatOpenedAt === location.hash || liveViewOf(s.cur) === 'term') return false;
  return !!document.querySelector('main [data-live-body="' + CSS.escape(s.cur) + '"]');
}
// What of it the panel draws: only the line of a lone chat at the right (chatFollowBar). Anywhere else (several chats, at the
// bottom, a phone) nothing follows, so a page change must not draw the panel again.
const chatFollowSig = (s, where) => s.panes.length === 1 && where === 'right' && !liveLayerPhone() ? chatFollowLook + '|' + chatFollowWas : '';
// The line under the panel's head: what the chat does (follows, pinned), the other chats and Pin; or what the page shows.
function chatFollowBar(key, menu) {
  if (liveLayerPhone() || !chatFollowWas) return null;
  const pinned = liveLayerPins().includes(key), look = chatFollowLook ? liveLayerSession(chatFollowLook) : null;
  return h('div', {className:'chat-along', 'data-key':'chat-follow'},
    h('span', {className:'meta chat-along-say', role:'status'}, look ? 'You are looking at ' + (look.key || look.title) : pinned ? 'Pinned' : 'Follows this page'),
    look ? h('button', {type:'button', className:'btn outline sm', 'data-chat-follow':'go', 'data-id':look.id, 'data-key':'chat-follow-go'}, 'Go to its chat') : null,
    h('button', {type:'button', className:'btn ghost sm', 'data-live':'menu', 'data-menu':'chats:' + key, 'aria-expanded':String(menu), 'aria-haspopup':'true', 'data-key':'chat-follow-list'}, 'Other chats'),
    h('button', {type:'button', className:'btn ghost sm', 'data-live':'pin', 'data-session':key, 'aria-pressed':String(pinned), 'data-key':'chat-follow-pin',
      title:pinned ? 'Let the chat follow the page again' : 'Keep this chat while you change pages'}, pinned ? 'Unpin' : 'Pin'),
    menu ? chatFollowList(key) : null);
}
// All, Working, Tickets, Spaces: the same filter here and on the Chat page.
let chatFilterAt = 'all';
function chatFilterBar() {
  return h('div', {className:'segmented chat-filter', role:'group', 'aria-label':'Show', 'data-key':'chat-filter'}, CHAT_FILTERS.map(([id, label]) =>
    h('button', {type:'button', className:'btn sm', 'data-chat-filter':id, 'aria-pressed':String(chatFilterAt === id), 'data-key':'chat-filter-' + id}, label)));
}
function chatFilterFacts(id) {
  const t = ticketOf(id), run = state?.runs?.[id], open = (t?.questions || []).some(q => q && q.answer == null && !q.taken_back);
  return {id, space:t && typeof spaceOf === 'function' ? !!spaceOf(t) : false, state:open ? 'you' : run?.running ? 'working' : ''};
}
// On the Chat page: under the search. Your free chats with the helper belong to no ticket: they show under All.
if (typeof chatList === 'function') {
  const listWithoutFilter = chatList;
  chatList = function () {
    const aside = listWithoutFilter(), search = aside.querySelector?.('.chat-search, [data-key="chat-search"]');
    if (snapshot || !search || !tcRows().length) return aside;
    search.after(chatFilterBar());
    if (chatFilterAt !== 'all') {
      let left = 0;
      const own = aside.querySelector('[data-key="hc-list"]');  // the free chats with your helper (helperchats.js)
      if (own) own.hidden = true;
      for (const row of aside.querySelectorAll('.chat-list-row')) {
        const id = row.dataset.id || '';
        if (!chatFilterRow(chatFilterFacts(id), chatFilterAt)) row.hidden = true; else if (!row.hidden) left++;
      }
      if (!left) aside.append(h('p', {className:'meta', 'data-key':'chat-filter-none'}, 'No chats here.'));
    }
    return aside;
  };
}
function chatFollowRows() {
  const ids = [...new Set([...liveLayerLive(), ...tcRows().filter(r => !tcFinished(r)).map(r => r.id)])];
  return ids.map(id => ({...chatFilterFacts(id), sess:liveLayerSession(id)})).filter(r => r.sess && r.sess.kind !== 'terminal');
}
function chatFollowList(key) {
  const rows = chatFollowRows().filter(r => r.id !== key && chatFilterRow(r, chatFilterAt));
  return h('div', {className:'live-pop chat-along-pop', role:'group', 'aria-label':'Other chats', 'data-key':'chat-follow-menu'}, chatFilterBar(),
    rows.length ? rows.map(r => h('button', {type:'button', className:'live-opt', 'data-chat-follow':'pick', 'data-id':r.id, 'data-key':'chat-pick-' + r.id},
      h('span', {className:'live-opt-t'}, h('span', {}, r.sess.title), h('span', {className:'meta'}, r.sess.key, r.state ? ' · ' : null, r.state === 'you' ? h('span', {className:'chat-waits'}, 'Waiting for your answer') : r.state === 'working' ? 'Working' : null))))
      : h('p', {className:'meta'}, 'No chats here.'));
}
// The phone's Chat button in the top bar: the chat of what the page shows, over the whole screen; else the Chat page.
function chatFollowPhone() {
  const want = liveLayerPage() ? chatFollowPage() : '';
  if (!want) return false;
  window.LiveLayer.open(want);
  liveLayerDo({type:'place', mode:'full'});
  return true;
}
if (typeof document === 'object') document.addEventListener('click', e => {
  const f = e.target.closest?.('[data-chat-filter]');
  if (f) {
    chatFilterAt = f.dataset.chatFilter;
    // the list is drawn again: live-layer.js would take the button that is gone for a click outside the menu
    if (f.closest('#live-dock')) { e.stopImmediatePropagation(); liveLayerPainted = ''; liveLayerPaint(); } else render();
    document.querySelector('[data-key="chat-filter-' + chatFilterAt + '"]')?.focus({preventScroll:true});
    return;
  }
  // the ticket page's Ticket chat: the panel beside the page where there is room for it, else the Chat page (the link)
  const link = e.target.closest?.('[data-key="ticket-open-chat"], [data-key="conversation-chat"]');
  if (link && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey && window.innerWidth >= CHAT_FOLLOW_WIDE && liveLayerPage()) {
    const id = chatFollowPage();
    if (!id || !(chatFollowTalk(id) || liveLayerModel().cur === id)) return;
    e.preventDefault();
    window.LiveLayer.open(id);
    requestAnimationFrame(() => document.querySelector('#live-dock [data-live-msg-text="' + CSS.escape(id) + '"]')?.focus());
    return;
  }
  const b = e.target.closest?.('#live-dock [data-chat-follow]');
  if (!b) return;
  const id = b.dataset.id;
  chatFollowWas = chatFollowPage();
  chatFollowHeld = false;  // the person picked it: leaving a chat with unsent words is not letting it go
  liveLayerDo({type:'open', key:id}, liveSel(id, 'live-close'));
  chatFollow(); liveLayerPaint();
});
