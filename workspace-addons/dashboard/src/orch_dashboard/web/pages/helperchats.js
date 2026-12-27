'use strict';
// The helper's chats (ORCH-4585, the owner's pick: draft E of ORCH-4569). The one Chat with your helper is a list of
// chats like a chat app's: Pinned, Today, Yesterday, Earlier (state.chat.chats, `orch chat chats`), each opens on its
// own address (#chat/<id>). A chat has a menu (Make it a ticket, space or epic · Rename · Pin · Copy link · Keyboard
// · Delete chat with Undo), every answer has Copy, Try again (versions "1 of 2"), Good / Not good and up to three
// follow-up questions, the box has a + menu ("/" opens it), a message written while the helper works waits above
// the box with Edit and Remove, and each chat keeps its own half-written text. Built on chat.js through its hooks;
// workspace chats, groups and ticket chats stay in the list under their own heading.
const HC_KEYS = [['Ctrl or Cmd + K', 'Search your chats'], ['Ctrl or Cmd + Shift + O', 'New chat'], ['/', 'In an empty box: what you can do'],
  ['Up', 'In an empty box: your last message back'], ['Enter', 'Send'], ['Shift + Enter', 'New line'], ['Esc', 'Close a menu or the card']];
const HC_STARTERS = [['Things that wait', 'What is waiting on me?'], ['From your tickets', 'What is due this week?'],
  ['Your helpers', 'Sum up what my helpers did yesterday'], ['Bigger work', 'Help me plan something bigger']];
const hcUi = {conv:null, one:new Map(), card:null, ver:Object.create(null), renaming:false, rated:Object.create(null), seen:new Map(), sent:new Set(), cards:0};
const hcStore = (() => { try { return window.localStorage || null; } catch { return null; } })();
const hcRead = (key, fallback) => { try { return JSON.parse(hcStore?.getItem(key) || 'null') ?? fallback; } catch { return fallback; } };
const hcWrite = (key, value) => { try { hcStore?.setItem(key, JSON.stringify(value)); } catch { /* private window: kept for this page only */ } };
// A half-written text per chat and the messages that wait their turn (this browser only; they go out by themselves).
const hcDrafts = hcRead('orch.chat.drafts', {}), hcQueue = hcRead('orch.chat.queue', []);
const hcSaveDrafts = () => hcWrite('orch.chat.drafts', hcDrafts), hcSaveQueue = () => hcWrite('orch.chat.queue', hcQueue);

const hcRows = () => chatObjects(state?.chat?.chats).filter(c => typeof c.id === 'string');
const hcHashId = () => { const m = /^#chat\/(m_[a-z0-9]{10,64})$/.exec(typeof location === 'object' ? location.hash : ''); return m ? m[1] : null; };
// The chat that is open: one from its address, a new one, or the newest.
function hcSelected() {
  const fromHash = hcHashId();
  if (fromHash) return fromHash;
  if (hcUi.conv === 'new') return 'new';
  return hcRows()[0]?.id || 'new';
}
const hcOn = () => !!state?.chat && Array.isArray(state.chat.chats) && chatUi.open === 'chat';
const hcRow = id => hcRows().find(c => c.id === id) || null;
const hcDraftKey = () => hcSelected();

// ---------------------------------------------------------------- the messages of the open chat
function hcMessages(cid) {
  const today = chatObjects(state?.chat?.messages).filter(m => m.chat === cid);
  const one = hcUi.one.get(cid), older = one?.status === 'ready' ? chatObjects(one.data?.messages) : [];
  const seen = new Set(older.map(m => m.id));
  return [...older, ...today.filter(m => !seen.has(m.id))];
}
// An older chat (its first message is not today's) is read once from /api/chat/one/<id>, and again when it has more or
// a connection card in it changed (Delete, Undo, a refused Show): the texts stay on the page while it is read again.
chatKeyChanged = () => { hcUi.cards += 1; };
async function hcLoad(cid) {
  if (!/^m_[a-z0-9]{10,64}$/.test(cid)) return;
  const row = hcRow(cid), one = hcUi.one.get(cid);
  if (chatObjects(state?.chat?.messages).some(m => m.id === cid)) return;  // it started today: today's texts hold it
  if (one && (one.status === 'loading' || one.again || (one.status === 'ready' && one.cards === hcUi.cards && hcMessages(cid).length >= (row?.count || 0)))) return;
  if (one?.status === 'error' && Date.now() - one.at < 15000) return;
  const cards = hcUi.cards, keep = one?.status === 'ready' && one.cards !== cards ? one : null;
  hcUi.one.set(cid, keep ? {...keep, again:true} : {status:'loading', at:Date.now()});
  try {
    const res = await fetch('/api/chat/one/' + cid, {cache:'no-store'});
    if (!res.ok) throw new Error('chat');
    const data = await res.json();
    if (!data || !Array.isArray(data.messages)) throw new Error('chat');
    hcUi.one.set(cid, {status:'ready', data, cards, at:Date.now()});
  } catch { hcUi.one.set(cid, keep ? {...keep, cards} : {status:'error', at:Date.now()}); }
  render();
}
// Try again keeps both answers: a second try (again_of) is a version of the first, shown "1 of 2" with arrows.
function hcVersions(list) {
  const groups = new Map(), out = [];
  for (const m of list) {
    const base = m.again_of && list.some(x => x.id === m.again_of) ? m.again_of : null;
    if (base) { groups.get(base)?.push(m); continue; }
    if (!m.by || m.by === 'you') { out.push(m); continue; }
    groups.set(m.id, [m]); out.push(m);
  }
  return out.map(m => {
    const all = groups.get(m.id);
    if (!all || all.length < 2) return m;
    const i = Math.min(all.length - 1, Math.max(0, hcUi.ver[m.id] ?? all.length - 1));
    return {...all[i], versions:{base:m.id, at:i, of:all.length}};
  });
}

// ---------------------------------------------------------------- the list
function hcDay(at) {
  const today = state?.chat?.day || new Date().toISOString().slice(0, 10);
  const day = typeof chatLocalDay === 'function' && at ? chatLocalDay(new Date(at)) : String(at || '').slice(0, 10);
  if (day >= today) return 'Today';
  const y = new Date(today + 'T12:00:00'); y.setDate(y.getDate() - 1);
  return day === y.toISOString().slice(0, 10) ? 'Yesterday' : 'Earlier';
}
function hcChip(made) {
  if (!made) return null;
  const icon = made.kind === 'space' ? 'space' : 'ticket';
  return h('span', {className:'chip outline chat-hist-chip'}, iconEl(icon), clean(made.key || ''));
}
function hcListRow(c, open) {
  const busy = open && state?.chat?.running, draft = c.id !== open && String(hcDrafts[c.id] || '').trim();
  return h('a', {className:'chat-hist', href:'#chat/' + c.id, 'data-hc':'open', 'data-id':c.id, 'data-key':'hc-row-' + c.id, 'data-pinned':c.pinned ? 'true' : null,
    'aria-current':c.id === open ? 'true' : null, title:c.title},
    c.pinned ? h('span', {className:'chat-hist-mark', 'aria-label':'Pinned'}, iconEl('pin')) : null,
    c.unread && c.id !== open ? h('span', {className:'chat-hist-dot', role:'img', 'aria-label':'New answer'}) : null,
    busy ? h('span', {className:'chat-hist-dot working', role:'img', 'aria-label':'Your helper is working'}) : null,
    chatText('span', 'truncate grow', c.title), draft ? chatText('span', 'meta chat-hist-draft', 'Draft') : null, hcChip(c.made));
}
function hcList(below = false) {
  const open = hcSelected(), q = String(chatUi.search || '').trim().toLowerCase();
  const rows = hcRows().filter(c => !q || String(c.title).toLowerCase().includes(q));
  const pinned = rows.filter(c => c.pinned), rest = rows.filter(c => !c.pinned), parts = [];
  if (pinned.length) parts.push(h('h2', {className:'chat-hist-day', 'data-key':'hc-day-pinned'}, 'Pinned'), ...pinned.map(c => hcListRow(c, open)));
  let last = '';
  for (const c of rest) {
    const day = hcDay(c.last_at);
    if (day !== last) { parts.push(h('h2', {className:'chat-hist-day', 'data-key':'hc-day-' + day}, day)); last = day; }
    parts.push(hcListRow(c, open));
  }
  if (!hcRows().length) { if (!below) parts.push(chatText('p', 'meta chat-hist-none', 'No chats yet. Your chats show up here, the newest on top.')); }
  else if (!rows.length) parts.push(h('p', {className:'meta chat-hist-none', role:'status'}, 'No chats found for “' + clean(chatUi.search) + '”. ',
    h('button', {type:'button', className:'btn ghost sm', 'data-hc':'search-clear'}, 'Show all chats')));
  return h('nav', {className:'chat-hist-list', 'aria-label':'Your chats', 'data-key':'hc-list'}, parts);
}
const hcListWithoutChats = chatList;
chatList = function () {
  const aside = hcListWithoutChats();
  if (!state?.chat || !Array.isArray(state.chat.chats) || !aside?.querySelector) return aside;
  const helper = aside.querySelector('[data-key="row-chat"]');
  // "No chats yet" only when nothing is listed below either (or still loading there)
  const below = [...aside.querySelectorAll('.chat-list-row')].some(r => r !== helper) || !!aside.querySelector('[data-key="dm-pending"]');
  helper?.replaceWith(hcList(below));
  // New chat starts a chat with your helper; workspaces and groups keep their own way in (the list below)
  const add = aside.querySelector('[data-key="new-chat"]');
  if (add) { add.removeAttribute('data-chat-action'); add.setAttribute('data-hc', 'new'); }
  const rule = aside.querySelector('.chat-list-rule'), more = [...aside.querySelectorAll('.chat-list-row')].filter(r => !r.hidden);
  if (rule) rule.replaceWith(more.length ? h('h2', {className:'chat-hist-day', 'data-key':'hc-day-others'}, 'Workspaces and tickets') : '');
  aside.querySelector('.chat-list-title + *')?.setAttribute?.('data-hc-keys', '');
  return aside;
};

// ---------------------------------------------------------------- the header and the chat's menu
function hcMenu(cid, row) {
  const item = (icon, label, action, extra = {}) => h('button', {type:'button', className:'menu-item' + (extra.danger ? ' danger' : ''), role:'menuitem', 'data-hc':action, 'data-key':'hc-menu-' + action}, iconEl(icon), h('span', {}, label));
  const real = cid !== 'new' && !!row;
  return h('details', {className:'menu', 'data-key':'hc-chat-menu'},
    h('summary', {className:'btn ghost icon sm', 'aria-label':'More for this chat'}, iconEl('more')),
    h('div', {className:'menu-pop', role:'menu'},
      real && !row.made ? item('plus', 'Make it a ticket, space or epic', 'make') : null,
      real ? item('pencil', 'Rename', 'rename') : null,
      real ? item('pin', row.pinned ? 'Unpin' : 'Pin', 'pin') : null,
      real ? item('link', 'Copy link', 'link') : null,
      item('keyboard', 'Keyboard', 'keys'),
      hcNext.never || chatConversation().some(m => hcNextRow(m)) ? item('spark', hcNext.never ? 'Show next steps again' : 'Never show next steps', 'next-never') : null,
      real ? item('x', 'Delete chat', 'delete', {danger:true}) : null));
}
const hcHeaderWithoutChats = chatHeader;
chatHeader = function (g) {
  if (g || !hcOn()) return hcHeaderWithoutChats(g);
  const cid = hcSelected(), row = hcRow(cid), title = cid === 'new' ? 'New chat' : row?.title || hcUi.one.get(cid)?.data?.title || 'Chat';
  const titleEl = hcUi.renaming && row
    ? h('input', {className:'input chat-rename', 'data-key':'hc-rename', 'aria-label':'Name of this chat', value:row.title, maxLength:80})
    : h('h2', {className:'truncate', 'data-key':'chat-title', tabindex:'-1'}, clean(title));
  const made = row?.made;
  // the frame of the helper chat's header (chat.css), with the chat's name in place of "Your helper"
  return h('header', {className:'chat-thread-head', 'data-key':'thread-head'},
    h('div', {className:'chat-head-top'}, chatButton('‹ Chat', 'back', {className:'chat-button chat-back'}),
      chatHelperPic(),
      h('div', {className:'chat-head-text chat-head-row'}, titleEl,
        made ? h('a', {className:'chip outline', href:chatLink(made.id), 'data-key':'hc-made-chip'}, iconEl(made.kind === 'space' ? 'space' : 'ticket'), clean(made.key)) : null),
      hcMenu(cid, row)));
};

// ---------------------------------------------------------------- the start of a new chat
const hcWelcomeWithoutChats = chatWelcome;
chatWelcome = function (earlier) {
  if (!hcOn() || (typeof ticketNoHelperTool === 'function' && ticketNoHelperTool())) return hcWelcomeWithoutChats(earlier);
  const me = clean(document.querySelector?.('[data-testid="person-switch"] .nav-label:not(.pick)')?.textContent || '');  // the name the sidebar shows
  const need = chatCount(state?.needs?.length ?? (Array.isArray(state?.needs) ? state.needs.length : 0));
  return h('section', {className:'chat-start', 'data-key':'hc-start'},
    h('h2', {className:'chat-start-title'}, 'What can your helper do for you' + (me ? ', ' + me : '') + '?'),
    chatText('p', 'meta', 'Ask a question or hand over work. A quick question stays a chat.'),
    h('div', {className:'chat-starters'}, HC_STARTERS.map(([kind, text], i) => h('button', {type:'button', className:'chat-starter', 'data-chat-action':'prompt', 'data-prompt':text, 'data-key':'hc-starter-' + i},
      chatText('span', 'meta', i === 0 && need ? need + (need === 1 ? ' thing waits' : ' things wait') + ' for you' : kind), chatText('span', '', text)))));
};

// ---------------------------------------------------------------- under an answer
function hcTool(icon, label, action, extra = {}) {
  return h('button', {type:'button', className:'btn ghost sm', 'data-hc':action, ...extra}, icon ? iconEl(icon) : null, h('span', {}, label));
}
chatAnswerTools = (m, ctx) => {
  if (!hcOn() || !m?.id || m.by === 'you' || m.sorted) return null;
  const conv = chatConversation(), newest = conv.filter(x => x.by !== 'you').at(-1)?.id === m.id;
  const fb = hcUi.rated[m.id] ?? m.feedback ?? null, v = m.versions;
  const follow = newest ? array(m.follow).filter(x => typeof x === 'string' && x.trim()).slice(0, 3) : [];
  return fragment(
    h('div', {className:'msg-actions' + (newest ? ' newest' : ''), 'data-key':'hc-tools-' + m.id, role:'group', 'aria-label':'Answer'},
      v ? h('span', {className:'msg-versions', 'data-key':'hc-versions-' + m.id},
        h('button', {type:'button', className:'btn ghost icon sm', 'data-hc':'ver', 'data-base':v.base, 'data-to':String(v.at - 1), disabled:v.at === 0, 'aria-label':'Earlier answer'}, iconEl('chevron-left')),
        chatText('span', 'meta', (v.at + 1) + ' of ' + v.of),
        h('button', {type:'button', className:'btn ghost icon sm', 'data-hc':'ver', 'data-base':v.base, 'data-to':String(v.at + 1), disabled:v.at === v.of - 1, 'aria-label':'Later answer'}, iconEl('chevron-right'))) : null,
      hcTool('copy', 'Copy', 'copy', {'data-id':m.id}),
      newest ? hcTool('refresh', 'Try again', 'again', {'data-id':m.id}) : null,
      hcTool(null, 'Good', 'rate', {'data-id':m.id, 'data-value':'good', 'aria-pressed':String(fb === 'good')}),
      hcTool(null, 'Not good', 'rate', {'data-id':m.id, 'data-value':'bad', 'aria-pressed':String(fb === 'bad')}),
      fb ? chatText('span', 'meta', 'Thanks, noted') : null),
    follow.length ? h('div', {className:'chat-follow', 'data-key':'hc-follow-' + m.id}, follow.map((q, i) =>
      h('button', {type:'button', className:'chip outline', 'data-hc':'ask', 'data-text':q, 'data-key':'hc-follow-' + i}, clean(q)))) : null);
};

// ---------------------------------------------------------------- what is next (ORCH-6356, the owner's pick: draft E): under
// the newest ticket card, once the ticket is Done, at most two quiet next steps. A click only writes the ask into the
// box. x hides them for this ticket, "Never show next steps" in the chat's menu for good (this browser only).
const HC_NEXT = 'orch.chat.next';
const hcNext = Object.assign({never:false, hidden:[]}, hcRead(HC_NEXT, {}));
function hcNextSteps() {
  const on = name => array(state?.addons).some(a => a?.name === name && a.active !== false);  // R1.1: nothing about a part that is off
  const page = ['Make it a page', key => 'Turn the result of ' + key + ' into one page with pictures.'];
  if (!on('publish')) return [page, ['Make it a table', key => 'Show the result of ' + key + ' as a table with the options side by side.']];
  return [['Share by link', key => 'Give me a private link to the result of ' + key + ' that I can send. Only people with the link should see it.'],
    on('relay') ? ['Collect answers', key => 'Make a page about the result of ' + key + ' where people can answer. Give me a private link for it and bring the answers back to the ticket.'] : page];
}
// The tickets of an answer: its ticket cards, and a proposal that was made into a ticket.
const hcTicketRefs = m => chatObjects(m.refs).map(r => r.kind === 'proposal' ? r.made : r.kind === 'ticket' ? r : null).filter(r => r?.id);
function hcNextRow(m) {
  if (hcNext.never || !m?.id) return null;
  const ref = hcTicketRefs(m).at(-1), ticket = ref && ticketOf(ref.id);
  if (ticket?.status !== 'done' || array(hcNext.hidden).includes(ticket.id)) return null;
  const newest = chatConversation().filter(x => x.by !== 'you' && hcTicketRefs(x).length).at(-1);
  if (newest?.id !== m.id) return null;
  const key = clean(ref.key || ticket.key);
  return h('div', {className:'chat-next', role:'group', 'aria-label':'What you could do next', 'data-key':'hc-next-' + m.id},
    chatText('span', 'meta', 'Next:'),
    hcNextSteps().map(([label, ask], i) => h('button', {type:'button', className:'btn ghost sm', 'data-hc':'next', 'data-id':m.id, 'data-text':ask(key), 'data-key':'hc-next-' + i}, label)),
    h('button', {type:'button', className:'btn ghost icon sm', 'data-hc':'next-hide', 'data-id':ticket.id, 'data-key':'hc-next-hide', 'aria-label':'Hide next steps for this ticket', title:'Hide for this ticket'}, iconEl('x')),
    h('span', {className:'meta chat-next-said', role:'status', 'data-key':'hc-next-said'}, hcUi.nextSaid?.id === m.id && hcUi.box?.composer?.field?.value.includes(hcUi.nextSaid.text) ? 'Added to your message. Nothing happens until you press Send.' : ''));
}

// ---------------------------------------------------------------- a message (draft E): yours a bubble on the right,
// the helper's answer plain text in the reading column with its tools under it. The parts are chat.js's own.
const hcMessageWithoutChats = chatMessage;
chatMessage = function (m, previous, g, index, readOnly, lastMine, after = null) {
  if (g || !hcOn() || m?.group_event) return hcMessageWithoutChats(m, previous, g, index, readOnly, lastMine, after);
  const key = 'message-' + (m.id || index);
  if (m.by === 'you') return h('article', {className:'thread-line msg-row mine chat-message chat-out', 'data-key':key, 'data-message-id':m.id, tabindex:'-1'},
    h('div', {className:'chat-mine'},
      h('div', {className:'msg-bubble'}, m.text ? chatBody(m.text, {helper:false, key}) : null, chatFileCards(m.files, key),
        chatText('span', 'msg-time', [chatWhen(m.at, true), m.via === 'phone' ? 'from your phone' : ''].filter(Boolean).join(' · '))),
      chatRefs(m.refs, key, m.id, readOnly), m.sorted ? chatSorted(m, snapshot) : null,
      m.share ? chatText('span', 'chat-file-chip', m.share.title || m.share.kind) : null, after));
  return h('article', {className:'chat-answer chat-message', 'data-key':key, 'data-message-id':m.id, tabindex:'-1'},
    m.text ? chatBody(m.text, {helper:true, summary:m.summary, who:CHAT_HELPER, when:chatWhen(m.at, true), key}) : null,
    chatRefs(m.refs, key, m.id, readOnly), chatFileCards(m.files, key),
    m.sorted ? chatSorted(m, snapshot) : null, m.share ? chatText('span', 'chat-file-chip', m.share.title || m.share.kind) : null,
    readOnly || snapshot ? null : hcNextRow(m), readOnly ? null : chatAnswerTools(m, {key, index}), after);
};
// Your last message and no answer, nobody working on it: one line with Try again (the helper is asked again).
chatStalled = last => !hcOn() || !last?.id ? null : h('div', {className:'chat-stalled', role:'status', 'data-key':'hc-stalled'},
  h('span', {className:'dot bad', 'aria-hidden':'true'}), chatText('span', 'grow', 'The helper did not answer.'),
  h('button', {type:'button', className:'btn outline sm', 'data-hc':'again', 'data-id':last.id}, iconEl('refresh'), 'Try again'));

// ---------------------------------------------------------------- the card: a chat becomes a ticket, a space or an epic
function hcCard() {
  const c = hcUi.card, cid = hcSelected();
  if (!c || c.chat !== cid) return null;
  if (c.status === 'loading') return h('article', {className:'chat-make', 'data-key':'hc-card', 'aria-busy':'true'}, chatSkeleton());
  if (c.status === 'made') {
    const m = c.made || {};
    const what = m.kind === 'space' ? 'Space' : m.kind === 'epic' ? 'Epic' : 'Ticket';
    return h('article', {className:'chat-make', 'data-key':'hc-card-made', tabindex:'-1'},
      h('p', {}, h('strong', {}, what + ' ' + clean(m.key) + ' made. '), c.started ? 'Its helper starts now. The chat goes on in the ticket.' : 'Start it when you like.'),
      h('div', {className:'row'},
        h('a', {className:'btn outline sm', href:chatLink(m.id), 'data-key':'hc-card-open'}, 'Open ' + what.toLowerCase()),
        c.started ? null : h('button', {type:'button', className:'btn outline sm', 'data-hc':'card-start', 'data-key':'hc-card-start'}, 'Start'),
        h('button', {type:'button', className:'btn ghost sm', 'data-hc':'card-undo', 'data-key':'hc-card-undo'}, 'Undo')));
  }
  const d = c.data || {}, kind = c.kind || 'ticket', busy = c.status === 'making';
  const word = kind === 'space' ? 'space' : kind === 'epic' ? 'epic' : 'ticket', an = kind === 'epic' ? 'an ' : 'a ';
  const fact = (label, value) => value ? h('div', {className:'chat-make-fact'}, chatText('span', 'meta', label), value) : null;
  return h('article', {className:'chat-make', 'data-key':'hc-card', role:'group', 'aria-label':'Make it ' + an + word},
    h('p', {className:'chat-make-intro'}, iconEl(kind === 'space' ? 'space' : 'ticket'), h('strong', {}, d.from_helper ? 'This sounds like work for ' + an + word + '.' : 'Make this chat ' + an + word + '.')),
    chatText('p', 'meta', 'Filled in from this chat:'),
    chatText('h3', 'chat-make-title', d.title),
    fact('About', clean(d.about)), fact('Done when', clean(d.done_when)),
    fact('Files', array(d.files).length ? h('span', {className:'row'}, array(d.files).map(f => chatText('span', 'chip outline', f))) : null),
    array(d.steps).length ? h('details', {className:'chat-make-steps', open:true}, h('summary', {}, (kind === 'epic' ? 'The tickets inside (' : 'The helper will (') + d.steps.length + (d.steps.length === 1 ? ' step)' : ' steps)')),
      h('ul', {}, d.steps.map(s => chatText('li', '', s)))) : null,
    c.error ? h('p', {className:'error', role:'alert'}, clean(c.error)) : null,
    // starting a helper costs its time: never the easiest click (owner rule); the line says what Start does
    chatText('p', 'meta', 'Only make it puts it in your tickets. And start lets your helper work on it now.'),
    h('div', {className:'row chat-make-actions'},
      h('button', {type:'button', className:'btn primary sm', 'data-hc':'card-make', disabled:busy, 'data-key':'hc-card-make'}, busy ? 'Making…' : 'Only make it'),
      h('button', {type:'button', className:'btn outline sm', 'data-hc':'card-make', 'data-start':'1', disabled:busy, 'data-key':'hc-card-make-start'}, 'Make ' + word + ' and start'),
      h('details', {className:'menu menu-up', 'data-key':'hc-card-bigger'}, h('summary', {className:'btn outline sm'}, 'Make it bigger', iconEl('chevron-down')),
        h('div', {className:'menu-pop', role:'menu'},
          h('button', {type:'button', className:'menu-item', role:'menuitemradio', 'aria-checked':String(kind === 'ticket'), 'data-hc':'card-kind', 'data-kind':'ticket'}, h('span', {className:'grow'}, 'One ticket'), chatText('span', 'meta', 'one piece of work')),
          h('button', {type:'button', className:'menu-item', role:'menuitemradio', 'aria-checked':String(kind === 'space'), 'data-hc':'card-kind', 'data-kind':'space'}, h('span', {className:'grow'}, 'A space'), chatText('span', 'meta', 'a bigger topic with its own tickets')),
          h('button', {type:'button', className:'menu-item', role:'menuitemradio', 'aria-checked':String(kind === 'epic'), 'data-hc':'card-kind', 'data-kind':'epic'}, h('span', {className:'grow'}, 'An epic'), chatText('span', 'meta', 'one ticket with a ticket per step')))),
      h('button', {type:'button', className:'btn ghost sm', 'data-hc':'card-close', 'data-key':'hc-card-keep'}, 'Keep chatting')));
}
chatThreadEnd = () => hcOn() ? hcCard() : null;
async function hcCardOpen(kind = 'ticket') {
  const cid = hcSelected();
  if (cid === 'new' || snapshot) return;
  hcUi.card = {chat:cid, status:'loading', kind}; render();
  const r = await window.orchAct('chat.card', {chat:cid});
  if (hcUi.card?.chat !== cid) return;
  if (!r?.ok || !r.state?.chat_card) { hcUi.card = null; window.orch.toast('Could not fill in the card. Try again.', 'error'); render(); return; }
  hcUi.card = {chat:cid, status:'ready', kind, data:r.state.chat_card};
  render();
  document.querySelector('[data-key="hc-card"]')?.scrollIntoView?.({block:'nearest'});
}
async function hcCardMake(start) {
  const c = hcUi.card;
  if (!c || c.status !== 'ready') return;
  c.status = 'making'; c.error = ''; render();
  const args = {chat:c.chat, kind:c.kind || 'ticket', title:c.data.title || undefined};
  if (args.kind === 'epic' && array(c.data.steps).length) args.steps = c.data.steps;
  const r = await window.orchAct('chat.make', args);
  const made = r?.ok ? r.state?.chat_made : null;
  if (!made?.id) { c.status = 'ready'; c.error = 'Could not make it. Try again.'; render(); return; }
  hcUi.card = {...c, status:'made', made, started:false};
  if (start) {
    const s = await window.orchAct('run.start', {ticket:made.id}, {quiet:true});
    hcUi.card.started = !!s?.ok || !!s?.queued;
  }
  render();
  document.querySelector('[data-key="hc-card-undo"]')?.focus?.();
}
async function hcCardUndo() {
  const c = hcUi.card;
  if (!c?.made) return;
  const r = await window.orchAct('chat.unmake', {chat:c.chat});
  if (!r?.ok) { window.orch.toast('Could not undo: ' + (window.DashHelpers?.answerText ? clean(r?.text || '') : 'the helper has started.'), 'error'); return; }
  hcUi.card = {chat:c.chat, status:'ready', kind:c.kind, data:c.data};
  window.orch.toast('Undone. Nothing was made.', 'ok');
  render();
}

// ---------------------------------------------------------------- the box: + menu, waiting messages, drafts
chatBoxLead = id => {
  if (id !== 'chat' || !hcOn()) return null;
  const item = (icon, label, action) => h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-hc':action, 'data-key':'hc-plus-' + action}, iconEl(icon), h('span', {}, label));
  return h('details', {className:'menu menu-up', 'data-key':'hc-plus'},
    h('summary', {className:'btn ghost icon sm', 'aria-label':'Add or do more', title:'Add or do more ( / )'}, iconEl('plus')),
    h('div', {className:'menu-pop', role:'menu'},
      item('clip', 'Add files', 'files'),
      item('ticket', 'Make it a ticket, space or epic', 'make'),
      item('plus', 'New chat', 'new'),
      item('keyboard', 'Keyboard', 'keys')));
};
chatBoxMounted = (id, composer, host) => {
  if (id !== 'chat' || !composer?.field) return;
  const field = composer.field;
  hcUi.box = {composer, host};
  field.value = hcDrafts[hcDraftKey()] ?? field.value;
  hcBoxFor = hcDraftKey();
  field.addEventListener('input', () => {
    if (field.value === '/') { field.value = ''; hcOpenPlus(); }
    hcDrafts[hcDraftKey()] = field.value; hcSaveDrafts();
    if (hcUi.nextSaid && !field.value.includes(hcUi.nextSaid.text)) { hcUi.nextSaid = null; render(); }  // taken out again
  });
  field.addEventListener('keydown', event => {
    if (event.key === 'ArrowUp' && !field.value) {
      const mine = chatConversation().filter(m => m.by === 'you').at(-1);
      if (mine?.text) { event.preventDefault(); field.value = mine.text; field.dispatchEvent(new Event('input', {bubbles:true})); }
    }
  });
};
function hcOpenPlus() {
  const menu = document.querySelector('[data-key="hc-plus"]');
  if (!menu) return;
  menu.open = true;
  menu.querySelector('.menu-item')?.focus();
}
// One chat's half-written text goes with it; the next chat's comes back into the box.
let hcBoxFor = null;
function hcSwapDraft() {
  const key = hcDraftKey(), field = hcUi.box?.composer?.field;
  if (!field || hcBoxFor === key) return;
  // each chat's words are saved under its own chat as they are typed (the input handler): nothing is copied here
  field.value = hcDrafts[key] || '';
  chatUi.drafts.chat = field.value;
  field.dispatchEvent(new Event('input', {bubbles:true}));
  hcBoxFor = key; hcSaveDrafts();
}
// A message written while the helper works (or with no connection) waits above the box and goes out by itself.
chatAboveBox = () => {
  if (!hcOn()) return null;
  const cid = hcSelected(), mine = hcQueue.filter(q => q.chat === cid);
  const offline = typeof navigator === 'object' && navigator.onLine === false;
  const note = offline ? h('div', {className:'banner attn', role:'status', 'data-key':'hc-offline'}, iconEl('cloud'), h('p', {className:'grow'}, 'You are offline. Your message goes out by itself when you are back.')) : null;
  if (!mine.length) return note;
  const no = mine.find(q => q.refused);  // the reason of the first one that was refused
  const refused = no ? h('div', {className:'banner error', role:'status', 'data-key':'hc-refused'}, h('p', {className:'grow'}, 'Not sent: ' + clean(no.refused).replace(/[.\s]*$/, '.') + ' Edit it and send it again.')) : null;
  const why = q => q.refused ? 'Not sent' : offline ? 'Not sent yet' : 'Sends when the helper is free';
  return h('div', {className:'chat-waiting', 'data-key':'hc-waiting', role:'status'}, note, refused, mine.map(q =>
    h('div', {className:'chat-waiting-row', 'data-key':'hc-wait-' + q.id},
      iconEl('clock'), h('span', {className:'grow truncate'}, clean(q.text)), chatText('span', 'meta', why(q)),
      h('button', {type:'button', className:'btn ghost sm', 'data-hc':'wait-edit', 'data-id':q.id}, 'Edit'),
      h('button', {type:'button', className:'btn ghost sm', 'data-hc':'wait-remove', 'data-id':q.id}, 'Remove'))));
};
// The @ picks in these words, and picks put back into the box on Edit (chatwork.js).
let hcPicks = text => [], hcPutPicks = picks => {};
// One message in the line: its picks wait with it, so it goes out exactly as it would have at once.
function hcWait(chat, text) {
  const mentions = hcPicks(text);
  hcQueue.push({id:hcNewId(), chat, text, ...(mentions.length ? {mentions} : {}), at:new Date().toISOString()}); hcSaveQueue();
}
const hcBusy = () => !!state?.chat?.running || (typeof navigator === 'object' && navigator.onLine === false);
const hcNewId = () => 'm_' + Array.from({length:16}, () => 'abcdefghijklmnopqrstuvwxyz0123456789'[Math.floor(Math.random() * 36)]).join('');
chatSayArgs = args => {
  if (!hcOn()) return args;
  const cid = hcSelected();
  const out = {...args, id:args.id || hcNewId()};
  // a chat that is gone (deleted here or elsewhere) is not written to: the words start a new chat. A chat this page
  // just started may not be in the list yet: its first message is one this page sent.
  const known = cid !== 'new' && (!!hcRow(cid) || hcUi.sent.has(cid) || chatObjects(state?.chat?.messages).some(m => m.chat === cid));
  if (!known) out.new = true; else { delete out.new; out.chat = cid; }
  hcUi.lastNew = !!out.new;
  hcUi.sent.add(out.id);
  return out;
};
const hcSendWithoutChats = chatSend;
chatSend = async function () {
  if (!hcOn() || chatGroup()) return hcSendWithoutChats();
  const text = String(chatUi.drafts.chat || '').trim(), files = array(chatUi.outFiles);
  if (text && !files.length && hcBusy() && hcSelected() !== 'new') {
    hcWait(hcSelected(), text);
    chatUi.drafts.chat = ''; hcDrafts[hcDraftKey()] = ''; hcSaveDrafts(); render();
    return {ok:true, text:''};
  }
  const key = hcDraftKey();  // the chat it is sent in: the person may open another one while it goes out
  const failed = chatUi.failed.length;
  const r = await hcSendWithoutChats();
  const unsent = chatUi.failed.length > failed;  // it stands in the chat with Try again: no new chat to open
  if (r?.ok !== false) { hcDrafts[key] = ''; hcSaveDrafts(); if (unsent) hcUi.lastNew = false; else hcAfterNew(); }
  return r;
};
// A new chat gets its place in the list from its first message: open it there.
function hcAfterNew() {
  const gone = !hcRow(hcSelected());  // the page showed a chat that is gone: the core started a new one
  if (!hcUi.lastNew && !gone) return;
  hcUi.lastNew = false;
  hcUi.conv = 'pending';
  setTimeout(() => { if (hcUi.conv === 'pending') { hcUi.conv = null; render(); } }, 15000);
}
const HC_RETRY_MS = 15000;  // a message the server could not take now: the next try (ORCH-5239)
async function hcFlush() {
  const q = hcQueue.find(x => !x.refused);
  if (hcBusy() || !q || hcUi.flushing || Date.now() < (hcUi.retryAt || 0)) return;
  hcUi.flushing = true;
  try {
    const picks = array(q.mentions).map(m => ({kind:m.kind, id:m.id}));
    const r = await window.orchAct('chat.say', {text:q.text, chat:q.chat, id:q.id, ...(picks.length ? {mentions:picks} : {})});
    const i = hcQueue.indexOf(q);  // it may have been removed meanwhile
    if (r?.ok) { if (i >= 0) hcQueue.splice(i, 1); }
    else if ([400, 403, 422].includes(r?.status)) q.refused = String(r.text || 'orch did not take it').slice(0, 300);  // for good: it stays with its reason, the next one goes
    else { hcUi.retryAt = Date.now() + HC_RETRY_MS; setTimeout(render, HC_RETRY_MS); }  // every drawing asks: without a pause it is sent without end
    hcSaveQueue();
  } finally { hcUi.flushing = false; render(); }
}

// ---------------------------------------------------------------- the open chat follows its address
const hcConversationWithoutChats = chatConversation;
chatConversation = function () {
  if (!hcOn()) return hcConversationWithoutChats();
  const cid = hcSelected();
  if (cid === 'new') return [];
  return hcVersions(hcMessages(cid));
};
chatHelperChats = () => hcOn();
const hcPageWithoutChats = chatPage;
chatPage = function () {
  if (hcHashId() && chatUi.open !== 'chat' && !chatGroup()) chatUi.open = 'chat';
  if (hcUi.conv === 'pending') {
    const mine = hcRows().find(c => hcUi.sent.size && chatObjects(state?.chat?.messages).some(m => hcUi.sent.has(m.id) && m.chat === c.id));
    if (mine) { hcUi.conv = null; if (typeof history === 'object') history.replaceState(null, '', '#chat/' + mine.id); }
  }
  const out = hcPageWithoutChats();
  if (hcOn()) {
    // one reading column on wide screens (components.css): the page's own section, wherever chatPage put it
    const sec = out?.classList?.contains?.('chat-page') ? out : out?.querySelector?.('.chat-page');
    sec?.classList?.add?.('chat-hc');
    const cid = hcSelected();
    if (cid !== 'new') hcLoad(cid);
    hcMarkSeen(cid);
    queueMicrotask?.(() => { hcSwapDraft(); hcFlush(); });
  }
  return out;
};
function hcMarkSeen(cid) {
  const row = hcRow(cid);
  if (!row?.unread || snapshot || hcUi.seen.get(cid) === row.last_at) return;
  hcUi.seen.set(cid, row.last_at);
  window.orchAct?.('chat.seen', {chat:cid}, {quiet:true});
}
// An answer while you are elsewhere (ORCH-5724): the dot shows on every page, at Chat in the menu, on the phone's More
// and in the tab's title (app.js asks chatBadge and chatTitleMark on each draw), and goes when the chat is opened.
// The chat on screen is being read; one just marked as seen is not new again while the mark is on its way.
chatNewAnswer = function () {
  if (!Array.isArray(state?.chat?.chats)) return false;
  const onChat = typeof route === 'function' && route().kind === 'chat';
  const open = onChat && (hcHashId() || hcOn()) ? hcSelected() : null;
  return hcRows().some(c => c.unread && c.id !== open && hcUi.seen.get(c.id) !== c.last_at);
};
const hcBadgeWithoutAnswers = chatBadge;
chatBadge = function () {
  const count = hcBadgeWithoutAnswers();
  if (!chatNewAnswer()) return count;
  const dot = h('span', {className:'chat-hist-dot', role:'img', 'aria-label':'New answer'});
  return count ? h('span', {className:'nav-marks', 'aria-label':count.textContent + ' unread, New answer'}, dot, count) : dot;
};

// ---------------------------------------------------------------- what the person does
function hcSelect(cid) {
  hcUi.card = null; hcUi.renaming = false;
  chatUi.open = 'chat'; chatUi.listOpen = false;
  if (cid === 'new') { hcUi.conv = 'new'; if (location.hash !== '#chat') chatGoTop(); else render(); }
  else { hcUi.conv = cid; location.hash = '#chat/' + cid; }
  setTimeout(() => document.querySelector('.chat-page [data-thread="chat"]')?.focus?.(), 0);
}
async function hcRename(value) {
  const cid = hcSelected(), row = hcRow(cid);
  hcUi.renaming = false;
  if (!row || value === row.title) { render(); return; }
  const ok = await chatOperation('chat.name', {chat:cid, title:value}, 'Could not rename the chat.');
  if (ok) window.orch.toast('Renamed.', 'ok');
  render();
}
async function hcDelete(cid) {
  const row = hcRow(cid);
  if (!row) return;
  if (!(await chatOperation('chat.delete', {chat:cid}, 'Could not delete the chat.'))) return;
  if (hcSelected() === cid) { hcUi.conv = 'new'; chatGoTop(); }
  window.orch.toast('Chat deleted.', 'ok', async () => {
    if (await chatOperation('chat.delete', {chat:cid, undo:true}, 'Could not bring the chat back.')) { hcUi.conv = cid; location.hash = '#chat/' + cid; }
  });
  render();
}
function hcKeysDialog() {
  if (typeof dialog !== 'function') return;
  const {d, actions} = dialog('Keyboard', 'dialog dialog-fit');
  d.setAttribute('data-key', 'hc-keys');
  if (actions.firstChild) actions.firstChild.textContent = 'Close';
  d.append(h('dl', {className:'key-list'}, HC_KEYS.map(([k, what]) => fragment(h('dt', {}, h('kbd', {}, k)), chatText('dd', '', what)))), actions);
  window.orch.open(d);
}
function hcCloseMenus(except) {
  document.querySelectorAll('.chat-page details.menu[open]').forEach(m => { if (m !== except) m.open = false; });
}
async function hcClick(event) {
  const b = event.target.closest?.('[data-hc]');
  if (!b || b.disabled || !b.closest('.chat-page')) return;
  const a = b.dataset.hc, id = b.dataset.id;
  if (a === 'open') { event.preventDefault(); hcSelect(id); return; }
  hcCloseMenus();
  if (a === 'new') return hcSelect('new');
  if (a === 'search-clear') { chatUi.search = ''; render(); return; }
  if (a === 'make') return hcCardOpen();
  if (a === 'rename') { hcUi.renaming = true; render(); setTimeout(() => { const f = document.querySelector('[data-key="hc-rename"]'); f?.focus(); f?.select?.(); }, 0); return; }
  if (a === 'pin') { const row = hcRow(hcSelected()); if (row && await chatOperation('chat.pin', {chat:row.id, on:!row.pinned}, 'Could not pin the chat.')) window.orch.toast(row.pinned ? 'Unpinned.' : 'Pinned.', 'ok'); render(); return; }
  if (a === 'link') { window.UI?.copy ? window.UI.copy(location.origin + location.pathname + '#chat/' + hcSelected()) : null; return; }
  if (a === 'keys') return hcKeysDialog();
  if (a === 'delete') return hcDelete(hcSelected());
  if (a === 'files') { document.querySelector('.chat-page [data-attach]')?.click(); return; }
  if (a === 'copy') {
    const m = chatConversation().find(x => x.id === id);
    const ok = m && window.UI?.copyText ? await window.UI.copyText(m.text || '') : false;
    const label = b.querySelector('span');
    if (label) { label.textContent = ok ? 'Copied' : 'Could not copy'; setTimeout(() => { if (label.isConnected) label.textContent = 'Copy'; }, 1500); }
    return;
  }
  if (a === 'again') { if (await chatOperation('chat.again', {id}, 'Could not ask again.')) window.orch.toast('Asked your helper to try again. Both answers stay.', 'ok'); render(); return; }
  if (a === 'rate') {
    const value = b.getAttribute('aria-pressed') === 'true' ? 'none' : b.dataset.value;
    hcUi.rated[id] = value === 'none' ? null : value; render();
    if (!(await chatOperation('chat.rate', {id, value}, 'Could not save that.'))) { delete hcUi.rated[id]; render(); }
    return;
  }
  if (a === 'ver') { hcUi.ver[b.dataset.base] = Number(b.dataset.to) || 0; render(); return; }
  if (a === 'ask') {  // a follow-up question goes out on its own: what is typed in the box stays there
    const text = b.dataset.text || '', cid = hcSelected();
    if (!text) return;
    if (hcBusy()) { hcWait(cid, text); render(); return; }
    await chatOperation('chat.say', chatSayArgs({text}), 'Not sent. Try again.');
    return;
  }
  if (a === 'next') {
    const f = hcUi.box?.composer?.field, text = b.dataset.text || '';
    // "Run a command" uses the same box: back to the chat first, a sentence never lands on the command line
    document.querySelector('.chat-page [data-clw="cmd-off"]')?.click();
    if (!f || !text || document.querySelector('.chat-page .composer-command')) return;
    if (!f.value.includes(text)) f.value = f.value.trim() ? f.value.trimEnd() + '\n\n' + text : text;
    hcUi.nextSaid = {id, text};
    f.dispatchEvent(new Event('input', {bubbles:true})); f.focus(); render();
    return;
  }
  if (a === 'next-hide') { hcNext.hidden = [...array(hcNext.hidden).filter(x => x !== id), id].slice(-200); hcWrite(HC_NEXT, hcNext); render(); document.querySelector('.chat-page [data-key="chat-title"]')?.focus?.(); return; }
  if (a === 'next-never') {
    hcNext.never = !hcNext.never;
    if (!hcNext.never) hcNext.hidden = [];
    hcWrite(HC_NEXT, hcNext); render();
    window.orch.toast(hcNext.never ? 'Next steps are off. The chat’s menu turns them on again.' : 'Next steps show again when a ticket is done.', 'ok');
    return;
  }
  if (a === 'card-close') { hcUi.card = null; render(); return; }
  if (a === 'card-kind') { if (hcUi.card) hcUi.card.kind = b.dataset.kind; render(); return; }
  if (a === 'card-make') return hcCardMake(b.dataset.start === '1');
  if (a === 'card-undo') return hcCardUndo();
  if (a === 'card-start') { const m = hcUi.card?.made; if (m && (await window.orchAct('run.start', {ticket:m.id}))?.ok) { hcUi.card.started = true; render(); } return; }
  if (a === 'wait-remove' || a === 'wait-edit') {
    const i = hcQueue.findIndex(q => q.id === id);
    if (i < 0) return;
    const [q] = hcQueue.splice(i, 1); hcSaveQueue();
    if (a === 'wait-edit') { const f = hcUi.box?.composer?.field; if (f) { hcPutPicks(array(q.mentions)); f.value = f.value.trim() ? q.text + '\n\n' + f.value : q.text; f.dispatchEvent(new Event('input', {bubbles:true})); f.focus(); } }
    render();
  }
}
function hcKey(event) {
  if (!hcOn() || typeof document !== 'object' || !document.querySelector('.chat-page')) return;
  const mod = event.ctrlKey || event.metaKey;
  if (mod && !event.shiftKey && event.key.toLowerCase() === 'k') { event.preventDefault(); document.querySelector('.chat-page .chat-list input[type=search]')?.focus(); return; }
  if (mod && event.shiftKey && event.key.toLowerCase() === 'o') { event.preventDefault(); hcSelect('new'); return; }
  if (event.target?.matches?.('[data-key="hc-rename"]')) {
    if (event.key === 'Enter') { event.preventDefault(); hcRename(String(event.target.value || '').trim()); }
    if (event.key === 'Escape') { event.preventDefault(); hcUi.renaming = false; render(); }
    return;
  }
  if (event.key === 'Escape') {
    if (document.querySelector('.chat-page details.menu[open]')) { hcCloseMenus(); return; }
    if (hcUi.card) { hcUi.card = null; render(); }
  }
}
if (typeof document === 'object' && document.addEventListener) {
  document.addEventListener('click', hcClick);
  document.addEventListener('keydown', hcKey);
  document.addEventListener('focusout', event => { if (event.target?.matches?.('[data-key="hc-rename"]') && hcUi.renaming) hcRename(String(event.target.value || '').trim()); });
  window.addEventListener?.('online', () => { render(); });
  window.addEventListener?.('offline', () => { render(); });
}
