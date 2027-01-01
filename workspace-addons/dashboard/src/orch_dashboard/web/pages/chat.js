'use strict';
// Classic-script page: rendering is side-effect free; events own requests and UI state.
// The thread is open by default (on a narrow screen "‹ Chat" goes back to the list).
// A half-written text stays in this browser across a reload, for every conversation written here (ORCH-5724: a
// workspace conversation lost it). Every write to chatUi.drafts[id] is kept, an emptied one (sent) is dropped; the
// helper's chats keep theirs per chat (pages/helperchats.js), so 'chat' is left out.
const CHAT_DRAFTS = 'orch.chat.thread-drafts';
function chatDraftsKept() {
  let store = null, kept = null;
  try { store = typeof localStorage === 'object' ? localStorage : null; kept = JSON.parse(store?.getItem(CHAT_DRAFTS) || 'null'); } catch { kept = null; }
  const drafts = Object.create(null);
  for (const [id, text] of Object.entries(kept && typeof kept === 'object' ? kept : {})) if (typeof text === 'string' && text) drafts[id] = text;
  return new Proxy(drafts, {set(all, id, text) {
    all[id] = text;
    if (id === 'chat') return true;
    const keep = Object.entries(all).filter(([k, v]) => k !== 'chat' && typeof v === 'string' && v.trim()).slice(-50);
    try { store?.setItem(CHAT_DRAFTS, JSON.stringify(Object.fromEntries(keep))); } catch { /* a private window: kept for this page only */ }
    return true;
  }});
}
let chatUi = {open:'chat', agentConversation:false, newConversation:false, day:null, listOpen:false, sheet:null, filter:'all', search:'', historySearch:'', menu:false,
  drafts:chatDraftsKept(), folds:new Set(), reader:null, sending:new Set(), outgoing:new Map(), pending:new Map(), files:new Set(), historyFocus:null, past:[], failed:[], outFiles:[]};
let chatDays = {status:'idle', rows:[]}, chatArchive = new Map();
const chatObjects = value => array(value).filter(v => v && typeof v === 'object');
// Groups come from state.groups = {hosted:[...], joined:[...]} (the group list). A hosted group's talk is the
// host ticket's history, its tasks are task cards; a joined group shows the log this workspace stored. Only the host can write.
const chatGroupMembers = (rows, tasks) => chatObjects(rows).filter(m => !m.left_at).map(m => ({...m, task:chatObjects(tasks).find(t => t.ws === m.ws && t.key)}));
// Groups carry no start or end time: started = the first join or message, finished = the last thing that happened.
const chatTimes = values => values.filter(v => Number.isFinite(Date.parse(v))).sort((a, b) => Date.parse(a) - Date.parse(b));
function chatHostedGroup(g) {
  const ticket = ticketOf(g.ticket), members = chatGroupMembers(g.members, g.tasks), host = members.find(m => m.host);
  const nameOf = ws => clean(members.find(m => m.ws === ws)?.name);
  const talk = array(ticket?.history).filter(e => e && typeof e.text === 'string' && e.in_chat === true).map((e, i) => {
    const mine = String(e.by || '').startsWith('human:'), who = name(e.by);
    return {id:'h-' + i + '-' + (e.at || ''), at:e.at, by:mine ? 'you' : who, name:mine ? 'You' : /helper$/.test(who) ? who : who + ' helper', text:e.text,
      file:/^Group file: /.test(e.text) ? {ticket, entry:e, group:g} : null};
  });
  const tasks = chatObjects(g.tasks).filter(t => t.delegate).map(t => ({id:'task-' + t.delegate, text:'', by:host?.ws || 'host', name:clean(host?.name) + ' helper', task:{...t, name:nameOf(t.ws) || 'Workspace'}}));
  const messages = [...talk, ...tasks], last = talk[talk.length - 1], times = chatTimes([...chatObjects(g.members).map(m => m.joined_at), ...talk.map(m => m.at)]);
  // A group whose ticket is done or dropped is finished too, even before the group itself is closed.
  return {id:g.id, ticket:g.ticket, host:host?.ws, title:g.title || ticket?.title, key:typeof ticket?.key === 'string' ? ticket.key : '', closed:g.closed,
    done:!!g.closed || ['done', 'dropped'].includes(ticket?.status),
    members, messages, last:last?.text || '', last_at:last?.at, unread:0, connectable:array(g.connectable),
    started:times[0], finished:chatTimes([...times, ticket?.updated_at]).at(-1)};
}
function chatJoinedGroup(g) {
  const members = chatGroupMembers(g.members), nameOf = ws => clean(members.find(m => m.ws === ws)?.name);
  const messages = chatObjects(g.log).map(x => ({id:x.id, at:x.at, by:x.you === true ? 'you' : 'ws', name:clean(x.shown), text:x.text || '',
    group_event:x.event ? {...x.event, name:x.event.name || nameOf(x.event.ws)} : null, task:x.task ? {...x.task, name:nameOf(x.task.ws) || 'Workspace'} : null,
    share:x.file ? {kind:'file', title:x.file.title || x.file.name, name:x.file.name} : null}));
  const last = messages.filter(m => m.text).pop(), card = g.card, times = chatTimes([...chatObjects(g.members).map(m => m.joined_at), ...messages.map(m => m.at)]);
  return {id:g.id, host:g.host, title:g.title, key:'', closed:g.closed || g.left, done:g.closed || g.left, readOnly:true, asks:g.asks?.ticket && !g.closed && !g.left ? g.asks : null, members, messages, last:last?.text || '', last_at:last?.at, unread:0,
    shared_ticket:card && typeof card === 'object' ? card : null, started:times[0], finished:times.at(-1)};
}
// let: the Chats page's ticket chats (pages/ticketchat.js) show a ticket's own group inside its ticket chat.
let chatGroups = () => [...chatObjects(state?.groups?.hosted).map(chatHostedGroup), ...chatObjects(state?.groups?.joined).map(chatJoinedGroup)];
const chatGroup = () => chatGroups().find(g => g.id === chatUi.open);
// One rule for both places: a finished group is only under Earlier → Finished groups, a live one only under Groups.
const chatFinished = g => !!(g.done || g.closed);
// The name people see: look name when the switcher has one, else the workspace name with a capital.
const chatWorkspace = () => { const n = clean(state?.look?.workspaces?.find(w => w.here)?.name || state?.workspace) || 'Workspace'; return n.charAt(0).toUpperCase() + n.slice(1); };
const chatHost = g => clean(chatObjects(g.members).find(m => m.ws === g.host)?.name || g.host_name) || chatWorkspace();
const chatCount = n => Math.max(0, Number(n) || 0);
const chatText = (tag, cls, text) => h(tag, {className:cls}, clean(text));
// A one-line preview (sidebar, Earlier): the first line that says something, without its bullet. A lead-in such as
// "Still open this week:" is skipped, so a preview never ends on a colon.
function chatPreview(text) {
  const lines = String(text ?? '').split(/\r?\n/).map(line => line.replace(/^\s*(?:[-*•·–]|\d+[.)])\s+/, '').trim()).filter(Boolean);
  return (lines.find(line => !/:$/.test(line)) || lines[0] || '').replace(/\s*:$/, '');
}
// Draft A (owner approved 29 Nov, ORCH-2538; message-standard.md §4.4, supersedes O-19's "Open message"): a helper's
// long message shows the helper's own short line first when it gave one (orch chat reply --summary), then about 12
// lines of the message itself and one Details row; Details shows all of it in place, or in the right pane of a wide
// ticket chat. No program and no model shortens a message, and the original is never changed; a message a person
// wrote stays as written.
const CHAT_LONG = 280, CHAT_LONG_LINES = 4, CHAT_EXCERPT = 160;
const chatIsLong = text => { const s = String(text ?? ''); return s.length > CHAT_LONG || s.split(/\r?\n/).filter(l => l.trim()).length > CHAT_LONG_LINES; };
function chatExcerpt(text) {
  const source = String(text ?? '').replace(/!\[([^\]]*)\]\([^)\s]+\)/g, '$1');
  const rendered = window.FileViewer?.renderMd?.(source, {name:'message.md', tid:'', kind:''});
  rendered?.querySelectorAll('p,li,th,td,h2,h3,h4,h5,blockquote,pre').forEach(n => n.append(' '));
  const plain = rendered ? rendered.textContent : source;
  const one = plain.replace(/^\s*#{1,6}\s+/gm, '').replace(/\s+/g, ' ').trim();
  if (one.length <= CHAT_EXCERPT) return one;
  const cut = one.slice(0, CHAT_EXCERPT), at = cut.lastIndexOf(' ');
  return (at > CHAT_EXCERPT / 2 ? cut.slice(0, at) : cut).replace(/[\s,;:.]+$/, '') + '…';
}
const chatShort = new Map();   // message key -> the message its "Show the whole message" row shows (E2E r12 #23: no "Details")
// About how long a message reads (the draft's "1 min read"): 200 words a minute, at least one.
const chatReadTime = text => Math.max(1, Math.round(String(text ?? '').split(/\s+/).filter(Boolean).length / 200)) + ' min read';
// Details: in the right pane when the open ticket chat has one wide enough (chatUi.reader), else in place.
if (typeof document === 'object') document.addEventListener?.('click', event => {
  const b = event.target?.closest?.('[data-chat-open]');
  const key = b?.dataset.chatOpen;
  if (!key || !chatShort.has(key)) return;
  const wide = typeof tcOpen === 'function' && !!tcOpen() && !!window.matchMedia?.('(min-width: 1280px)').matches;
  if (wide) chatUi.reader = chatUi.reader === key ? null : key;
  else if (chatUi.folds.has(key)) chatUi.folds.delete(key);
  else chatUi.folds.add(key);
  render();
});
// o: {helper, summary, who, when, key, cut, status, note, detail}. helper false (a person wrote it): as written.
function chatBody(text, o = {}) {
  const full = String(text ?? '');
  const words = value => o.helper && window.FileViewer?.renderMd ? window.FileViewer.renderMd(value) : window.FileViewer?.linkText ? window.FileViewer.linkText(value) : clean(value);
  if (!o.helper || !chatIsLong(full)) return h('div', {className:'thread-line-text chat-message-text'}, words(full));
  const short = clean(o.summary || '').trim(), key = o.key || 'message';
  // The page is repainted in place, so the row only names its message; the click is handled once for the whole
  // document and reads the newest text from chatShort.
  if (chatShort.size > 400) chatShort.clear();
  chatShort.set(key, {...o, text:full});
  const open = chatUi.folds.has(key), inPane = chatUi.reader === key;
  return h('div', {className:'stack-sm', 'data-key':key + '-short', 'data-chat-short':short ? 'summary' : 'message'},
    short ? h('div', {className:'msg-summary'}, short) : null,
    h('div', {className:'thread-line-text chat-message-text msg-fold' + (open ? ' open' : ''), 'data-key':key + '-fold'}, words(full)),
    h('button', {type:'button', className:'msg-fold-more', 'data-key':key + '-open', 'data-chat-open':key, 'aria-expanded':String(open || inPane)},
      h('span', {}, open ? 'Show less' : inPane ? 'Shown on the right' : 'Show the whole message'), chatText('span', 'meta', chatReadTime(full))));
}
// The whole message, as it was written: the master's Markdown view in a dialog that scrolls inside. Close or Esc
// goes back to where you were (the conversation, or the Relay page's list).
function chatOpenMessage(m) {
  if (typeof dialog !== 'function') return false;
  const who = clean(m.who || CHAT_HELPER);
  const {d, actions} = dialog('Message from ' + (who === CHAT_HELPER ? 'your helper' : who), 'dialog dialog-fit dialog-read');  // the master's reading width (ORCH-2458)
  d.setAttribute?.('data-key', 'chat-message-dialog');
  if (actions.firstChild) actions.firstChild.textContent = 'Close';
  const text = String(m.text ?? '').replace(/!\[([^\]]*)\]\([^)\s]+\)/g, '$1');  // a picture link is its words: nothing is fetched
  const md = window.FileViewer?.renderMd;
  const body = h('div', {className:'dialog-body', tabindex:'0', role:'document', 'aria-label':'The whole message', 'data-key':'chat-message-body'},
    md ? md(text, {name:'message.md', tid:'', kind:''}) : chatText('pre', 'preserve-lines', text));
  const facts = [m.when, m.status?.label, m.note].map(x => clean(x || '')).filter(Boolean).join(' · ');
  const parts = [facts ? chatText('p', 'meta', facts) : null,
    m.cut ? chatText('p', 'meta', 'Only the start of this message was kept. Newer messages are kept in full.') : null, body,
    chatObjects(m.detail).length ? chatText('p', 'meta', chatObjects(m.detail).map(x => clean(x.label) + ': ' + clean(x.value)).join(' · ')) : null, actions];
  d.append(...parts.filter(Boolean));
  window.orch.open(d);
  return true;
}
const chatLink = id => '#ticket/' + encodeURIComponent(String(id || ''));
function chatHttp(value) { try { const url = new URL(value); return /^https?:$/.test(url.protocol) ? url.href : null; } catch { return null; } }
// O-18 (owner, 28 Nov): the number is what OTHER workspaces wrote and you have not opened yet. Nothing that started
// in this workspace counts (your own lines, your helper's, a question: that one waits in Review).
// A helper's answer nobody opened yet shows as a dot, not a number, on every page (ORCH-5724): at Chat in the menu,
// on the phone's More and in the tab title. pages/helperchats.js knows the helper's chats and fills this in.
function chatNewAnswer() { return false; }
function chatTitleMark() { return chatNewAnswer() ? '● ' : ''; }
function chatBadge() {
  const count = chatGroups().reduce((sum, g) => sum + chatCount(g.unread), 0) + (typeof chatDmUnreadAll === 'function' ? chatDmUnreadAll() : 0);
  return count ? h('span', {className:'count', 'aria-label':count + ' unread'}, count) : null;
}
function chatButton(text, action, attrs = {}) {
  return h('button', {type:'button', className:'chat-button', 'data-chat-action':action, 'data-key':action, ...attrs}, clean(text));
}
function chatAvatar(member, helper = false) {
  const label = clean(member?.name || member || 'Workspace');
  const palette = ['var(--brand)', 'var(--warning)', 'var(--info)', 'var(--chart-4)'];
  const hash = [...label].reduce((n, c) => n + c.charCodeAt(0), 0);
  const initials = member?.look?.letter ? clean(member.look.letter).slice(0, 1) : label.split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0]).join('').toUpperCase();
  // your own helper is a sparkle (option A pictures); another workspace's helper keeps its letters and look
  if (label === 'Helper') return h('span', {className:'avatar chat-avatar chat-helper-pic', 'aria-hidden':'true'}, iconEl('comment'));
  const badge = h('span', {className:'avatar chat-avatar', 'aria-hidden':'true'}, initials, helper ? h('span', {className:'avatar-spark'}, '✦') : null);
  const color = member?.look?.color;
  badge.style.color = palette[hash % palette.length];
  badge.style.backgroundColor = 'color-mix(in srgb, ' + palette[hash % palette.length] + ' 14%, transparent)';
  if (typeof color === 'string' && CSS.supports('color', color)) { badge.style.backgroundColor = color; badge.style.color = 'var(--text)'; }
  return badge;
}
// One search box at a time: the list's while chatting, Earlier's own while Earlier is open.
function chatSearch(history = false) {
  return h('input', {type:'search', className:'chat-search', 'data-key':history ? 'history-search' : 'chat-search',
    'data-chat-input':history ? 'historySearch' : 'search', 'aria-label':history ? 'Search earlier chats' : 'Search chats',
    placeholder:history ? 'Search earlier chats' : 'Search chats', value:history ? chatUi.historySearch : chatUi.search});
}
// The thread title and the Chat row carry the workspace name; body text and labels call the AI "your helper".
const CHAT_HELPER = 'Your helper';
const chatLocalDay = d => [d.getFullYear(), String(d.getMonth() + 1).padStart(2, '0'), String(d.getDate()).padStart(2, '0')].join('-');
const chatToday = () => state?.chat?.day || chatLocalDay(new Date(state?.now || Date.now()));
// A time today reads "09:11" (as in ticket chats); an older one reads as its day, with its time inside a thread.
const chatWhen = (at, withTime = false) => !at ? '' : chatLocalDay(new Date(at)) === chatLocalDay(new Date(state?.now || Date.now())) && window.UI?.clock ? window.UI.clock(at) : withTime ? time(at) : date(at);
const chatHelpers = g => { const n = chatObjects(g.members).length; return n + (n === 1 ? ' helper' : ' helpers'); };
function chatListRow(g) {
  const id = g?.id || 'chat', messages = chatObjects(state?.chat?.messages), last = messages[messages.length - 1];
  const preview = g ? chatPreview(g.last) : last ? (last.by === 'you' ? 'You: ' : '') + (chatPreview(last.text) || chatFilesWord(last.files)) : 'No messages yet.';
  return h('button', {type:'button', className:'chat-list-row' + (g ? '' : ' chat-pinned'), 'data-key':'row-' + id, 'data-chat-action':'select', 'data-id':id,
    'aria-current':(chatUi.open === id || (id === 'chat' && !chatGroup() && !chatDmId(chatUi.open))) ? 'true' : null},
    g ? h('span', {className:'chat-stack'}, chatObjects(g.members).slice(0, 3).map(m => chatAvatar(m))) : chatHelperPic(),
    h('span', {className:'chat-row-text'}, chatText('strong', '', g ? g.title : CHAT_HELPER),
      g ? chatText('small', 'chat-row-meta', [chatHelpers(g), g.started ? 'started ' + chatWhen(g.started) : ''].filter(Boolean).join(' · ')) : null,
      !g && state?.chat?.needs_you ? chatText('small', 'chat-row-preview chat-needs-you', state.chat.needs_you + ' needs you · Where does this go?') : chatText('small', 'chat-row-preview', preview)),
    h('span', {className:'chat-row-time'}, chatWhen(g ? g.last_at : last?.at), g && chatCount(g.unread) ? h('span', {className:'count', 'aria-label':chatCount(g.unread) + ' unread'}, chatCount(g.unread)) : null));
}
// With other workspaces or groups: one list grouped as the draft — This workspace (your helper), Other workspaces (direct chats), Groups.
function chatDmRow(c) {
  const last = chatDmMessages(c.ws).at(-1), unread = chatDmUnread(c);
  const said = chatPreview(last?.text) || clean(last?.file?.name || last?.task?.title || '');
  return h('button', {type:'button', className:'chat-list-row', 'data-chat-action':'select-dm', 'data-id':c.ws, 'data-key':'row-' + c.ws,
    'aria-current':chatUi.open === c.ws ? 'true' : null}, chatAvatar(c),
    h('span', {className:'chat-row-text'}, chatText('strong', '', c.name), chatText('small', 'chat-row-preview', (last?.by === 'you' ? chatDmWho(last).name + ': ' : '') + said)),
    h('span', {className:'chat-row-time'}, chatWhen(last?.shown_at || last?.at || c.last_at), unread ? h('span', {className:'count', 'aria-label':unread + ' unread'}, unread) : null));
}
const chatGroupTime = g => Date.parse(g.last_at || g.finished || g.started) || 0;
// While the workspace chats load (or fail): a loading line under the list; they join it by time once loaded.
function chatDmPending() {
  if (snapshot || chatDm.loaded) return null;
  return h('div', {className:'chat-dm-pending', 'data-key':'dm-pending'},
    chatDm.error ? chatButton('Could not load · Try again', 'retry-dm') : chatSkeleton());
}
// The master loading shape (rows) where the dashboard's skeleton exists; the plain line when this file runs alone.
const chatSkeleton = () => typeof skeletonFor === 'function' ? skeletonFor('section') : chatText('p', 'chat-muted', 'Loading…');
// The master empty state (UI.state) with its one next step; a plain line when the kit is not loaded.
const chatEmpty = (title, text) => typeof stateNote === 'function' ? stateNote(title, text) : chatText('p', 'chat-muted', title);
// The list (option A of lane chat-messenger): "Chats" with New chat, search, your helper pinned on top with its status
// dot, the chats with other workspaces pinned under it (ORCH-3954, newest first), then every other chat in one list
// newest first (ORCH-3018), then Finished groups; each row with two preview lines.
function chatList() {
  // Newest group first, so an old group never sits above a fresh one.
  const byTime = (a, b) => chatGroupTime(b) - chatGroupTime(a), query = chatUi.search.toLowerCase();
  const groups = chatGroups().filter(g => !chatFinished(g)).sort(byTime), finished = chatGroups().filter(chatFinished).sort(byTime);
  const dms = chatDm.contacts.filter(c => c.count > 0 || chatCount(c.unread) || chatDmMessages(c.ws).length || chatUi.open === c.ws)
    .sort((a, b) => (Date.parse(b.last_at) || 0) - (Date.parse(a.last_at) || 0));
  // Your helper and the workspace chats stay pinned on top (ORCH-3954: other workspaces never get lost between
  // ticket chats); then one list, newest first, like a messenger (ORCH-3018): groups and (pages/ticketchat.js)
  // ticket chats mixed by their last message; finished groups stay apart at the end.
  const pinned = dms.map(chatDmRow);
  const live = [...groups.map(g => ({at:chatGroupTime(g), row:chatListRow(g)})),
    ...chatMoreRows()].map((x, n) => [x, n]).sort((a, b) => (b[0].at - a[0].at) || (a[1] - b[1])).map(([x]) => x.row);
  const helperRow = chatListRow(null), doneRows = finished.map(chatListRow);
  const rows = [helperRow, ...pinned, ...live, ...doneRows];
  rows.forEach(row => { row.hidden = !row.textContent.toLowerCase().includes(query); });
  const heading = (text, list) => list.length && list.some(row => !row.hidden) ? h('h2', {}, text) : null;
  return h('aside', {className:'chat-list', 'aria-label':'Chat', 'data-key':'chat-list'},
    h('div', {className:'chat-list-head'}, h('h1', {className:'chat-list-title', 'data-key':'chat-list-title'}, 'Chat'),
      snapshot ? null : h('button', {type:'button', className:'btn outline sm', 'data-chat-action':'contacts', 'data-key':'new-chat'}, iconEl('plus'), 'New chat')),
    chatSearch(), helperRow, pinned, dms.length ? null : chatDmPending(), h('hr', {className:'chat-list-rule'}),
    live, heading('Finished groups', doneRows), doneRows,
    rows.every(row => row.hidden) ? chatText('p', 'chat-muted', 'No chats match.') : null);
}
// More rows for the one list, each {at: time in ms, row}: pages/ticketchat.js adds the ticket chats.
let chatMoreRows = () => [];
// The helper's chats (ORCH-4585, pages/helperchats.js): the hooks it fills. Without that file the page is as before.
let chatHelperChats = () => false;       // true: the helper thread is one chat of the list (no day lines, no past days)
// the open one of them: a message that failed stays with the chat it was written in (ORCH-5239)
const chatOpenOne = () => chatHelperChats() && typeof hcSelected === 'function' ? hcSelected() : 'chat';
let chatAnswerTools = (m, ctx) => null;  // under a helper answer: Copy, Try again, Good / Not good, follow-up questions
let chatThreadEnd = g => null;           // at the end of the helper thread: the card that makes a ticket, space or epic
let chatAboveBox = g => null;            // above the helper's box: messages waiting their turn
let chatSayArgs = args => args;          // what chat.say gets (the chat it goes to)
let chatBoxLead = id => null;            // first in the box's bottom line (the + menu)
let chatBoxMounted = (id, composer, host) => {};
let chatStalled = m => null;             // the helper did not answer your last message: the line with Try again
// The grouped list shows only when there is something besides the helper chat (a live group or a workspace chat); an open
// group or workspace chat (a deep link) always keeps it, so nothing becomes unreachable.
// let: pages/ticketchat.js adds the ticket chats
let chatRich = () => true;
function chatOpenAgent() {
  if (snapshot) return;
  chatUi.agentConversation = false; chatUi.newConversation = false; // the existing helper conversation, with its history
  chatUi.open = 'chat'; chatUi.day = null; chatUi.listOpen = false; chatUi.sheet = null; chatUi.filter = 'all';
  chatGoTop(); render();
}
function chatConversation() {
  const messages = chatObjects(state?.chat?.messages);
  if (chatUi.newConversation) return [];
  if (!chatUi.agentConversation) return messages;
  const start = messages.findLastIndex(m => m.convo_start);
  return messages.slice(Math.max(0, start));
}
function chatMovedBanner(moved) {
  return h('div', {className:'chat-archive-banner'}, 'This conversation now belongs to ticket ', clean(moved.key), ' · ',
    h('a', {href:chatLink(moved.id)}, 'Open ticket'));
}
// "New chat" picks who to talk to: your helper, a workspace or your phone (no checkbox in the page any more).
function chatNewChatPick(who) {
  if (who === 'phone') { chatOpenAgent(); chatUi.filter = 'phone'; }
  else { chatOpenAgent(); chatUi.filter = 'all'; }
  render();
}
function chatNewChatRows(onPick) {
  return [['helper', 'Your helper'], ['phone', 'Your phone']].map(([who, label]) => {
    const row = h('button', {type:'button', className:'chat-contact', 'data-key':'pick-' + who}, chatText('strong', '', label));
    row.addEventListener('click', () => { chatNewChatPick(who); if (onPick) onPick(); });
    return row;
  });
}
// What your helper is doing (option A): one line under its name, the same dot on its picture in the list. Starting a
// helper stays a small outlined button, never the filled one.
function chatPresence() {
  const blocked = chatHelperBlocked();
  // ORCH-3402: nothing stopped. ORCH-3732: the action is once, in the banner above the message box (signInNotice)
  if (blocked && chatHelperNever()) return {state:'stopped', text:'Not signed in yet'};
  if (blocked) return {state:'stopped', text:'Stopped · ' + blocked.replace(/\.$/, '')};
  // ORCH-2149 (2): no helper tool set up is not "Ready to answer"; the way on is the button in the conversation
  if (typeof ticketNoHelperTool === 'function' && ticketNoHelperTool()) return {state:'off', text:typeof settingsFileProblem === 'function' && settingsFileProblem() ? 'Settings file cannot be read' : 'Not set up yet'};
  if (array(state?.services).some(x => x && x.running === false)) return {state:'off', text:'Not running', action:'start'};
  let rows = [];
  try { rows = array(window.DashHelpers?.helperRows?.(tickets(), state?.runs)).filter(r => r.state === 'working' && !r.finished); } catch { rows = []; }
  if (state?.chat?.running) return {state:'working', text:'Writing an answer'};
  if (rows.length === 1) return {state:'working', text:'Working on ' + chatPlainTitle(rows[0].ticket?.title, rows[0].ticket?.key)};
  if (rows.length) return {state:'working', text:'Working on ' + rows.length + ' tickets'};
  return {state:'ready', text:'Ready to answer'};
}
function chatHelperPic() {
  const p = chatPresence();
  return h('span', {className:'presence', 'data-key':'helper-pic'}, chatAvatar('Helper', true), h('span', {className:'presence-dot' + (p.state === 'off' ? '' : ' ' + p.state), 'aria-hidden':'true'}));
}
function chatPresenceLine() {
  const p = chatPresence();
  return h('p', {className:'chat-head-meta', 'data-key':'helper-status'}, clean(p.text),
    p.action === 'start' && !snapshot ? h('button', {type:'button', className:'btn outline sm', 'data-action':'start', 'data-key':'helper-start'}, 'Start helper') : null);
}
function chatHeader(g) {
  const agent = !g && chatUi.agentConversation, moved = !g ? chatConversation().at(-1)?.moved_to : null;
  const title = g?.title || (!g && chatUi.filter === 'phone' ? 'Your phone' : (agent && !chatConversation().length ? 'New conversation with your helper' : CHAT_HELPER));
  const helper = !g, others = g ? chatObjects(g.members).filter(m => m.ws !== 'you').length : 0;
  return h('header', {className:'chat-thread-head', 'data-key':'thread-head'},
    h('div', {className:'chat-head-top'}, chatButton('‹ Chat', 'back', {className:'chat-button chat-back'}),
      helper ? chatHelperPic() : null,
      h('div', {className:'chat-head-text'}, h('h2', {'data-key':'chat-title', tabindex:'-1'}, clean(title)),
        g ? chatText('p', 'chat-head-meta', 'Group · ' + others + (others === 1 ? ' workspace' : ' workspaces')) : chatPresenceLine()),
      g ? chatButton('Members', 'members', {id:'chat-members-button'}) : null,
      g && ticketOf(g.ticket) ? h('a', {className:'btn outline sm', href:chatLink(g.ticket)}, 'Open the ticket') : null),
    agent ? chatText('p', 'chat-muted', 'Talk it through first. When you are ready, the helper can make the ticket.') : null,
    moved ? h('a', {className:'chat-ticket-link', href:chatLink(moved.id)}, 'Ticket ', h('span', {className:'chat-member-chip'}, clean(moved.key)), ' · ', clean(chatPlainTitle(moved.title, moved.key))) : null,
    g ? h('div', {className:'chat-member-chips'}, chatObjects(g.members).map(m =>
      h('span', {className:'chat-member-chip' + (m.running === false ? ' chat-stopped' : '')}, chatAvatar(m), clean(m.name), m.running === false ? ' · not running' : ''))) : null);
}
// "From my phone": what you sent from your phone and the answers to it.
function chatPhoneOnly(messages) {
  const sent = new Set(messages.filter(m => m.via === 'phone').map(m => m.id));
  return messages.filter(m => m.via === 'phone' || sent.has(m.reply_to));
}
function chatRefs(refs, prefix, mid, readOnly = false) {
  return chatObjects(refs).map((ref, i) => {
    const key = prefix + '-ref-' + i;
    // A made proposal is a ticket like any other: the same card, with its status and actions.
    if (ref.kind === 'proposal' && ref.made?.id) return chatTicketCard({kind:'ticket', id:ref.made.id, key:ref.made.key, title:ref.title}, key, readOnly, true);
    if (ref.kind === 'proposal') return ref.made ? null : chatButton('Make ticket: ' + clean(ref.title).slice(0, 80), 'make-ticket', {className:'btn outline', 'data-key':key, 'data-id':mid, disabled:snapshot || readOnly || chatUi.pending.has(mid)});
    if (ref.kind === 'ticket' && ref.id) return chatTicketCard(ref, key, readOnly);
    if (ref.kind === 'reference' && chatHttp(ref.url)) return h('a', {className:'chat-card', 'data-key':key, href:chatHttp(ref.url), target:'_blank', rel:'noopener noreferrer'}, chatText('strong', '', ref.title || 'Link'), chatText('small', '', new URL(ref.url).hostname));
    if (ref.kind === 'connection' && ref.id) return chatKeyCard(ref, key, readOnly);
    if (ref.kind === 'file') return h('div', {'data-key':key, className:'chat-file-ref'}, chatButton(clean(ref.title || 'File') + ' · ' + clean(String(ref.path || '').split('/').pop()), 'file', {className:'file-card', 'data-id':key, 'aria-expanded':String(chatUi.files.has(key)), 'aria-controls':key + '-path'}), h('small', {className:'chat-file-path', id:key + '-path', hidden:!chatUi.files.has(key)}, clean(ref.path)));
    return null;
  });
}
// ORCH-4590 (draft E screen 12): a connection or key a helper made. The chat holds only the card; the hidden value
// comes from the key store for the signed-in owner on Show (30 s, then gone from the page) or Copy (never shown).
const CHAT_KEY_SECS = 30, CHAT_KEY_STORE = 'key store';  // the owner's word (ORCH-4590 q1)
const chatKeys = {shown:new Map(), confirm:new Set(), say:new Map(), busy:new Set(), tick:null};
let chatKeyChanged = () => {};  // a card is not as the page has it: a chat that was read once is read again (helperchats.js)
function chatKeyOpenable(value) { try { const u = new URL(value); return /^(https?|vnc|rdp|ssh):$/.test(u.protocol) ? u.href : null; } catch { return null; } }
function chatKeyWhen(secs) {
  const at = new Date(Number(secs) * 1000), today = new Date().toDateString() === at.toDateString();
  const hm = at.toLocaleTimeString('en-GB', {hour:'2-digit', minute:'2-digit'});
  return today ? 'today at ' + hm : at.toLocaleDateString('en-GB', {weekday:'long', day:'numeric', month:'long'}) + ' at ' + hm;
}
function chatKeyCard(ref, key, readOnly) {
  const id = String(ref.id), over = ref.state === 'ready' && ref.until && Number(ref.until) * 1000 <= Date.now();
  const st = over ? 'ended' : ['ready', 'ended', 'deleted'].includes(ref.state) ? ref.state : 'gone';
  if (over) { chatKeys.shown.delete(id); if (!ref.ended_at) ref = {...ref, ended_at:ref.until}; }
  else if (st === 'ready' && ref.until && !chatKeys.ends?.has(id)) {  // the card turns to Ended on its own at its time
    (chatKeys.ends ||= new Set()).add(id);
    const wait = Number(ref.until) * 1000 - Date.now();
    if (wait < 2 ** 31 - 1) setTimeout(() => { chatKeys.ends.delete(id); render(); }, wait + 500);
  }
  const label = clean(ref.label || 'Password'), lower = label.toLowerCase(), shown = chatKeys.shown.get(id);
  const can = !readOnly && !snapshot, undo = st === 'deleted' && Number(ref.undo_until) * 1000 > Date.now();
  const btn = (text, action, extra = {}) => h('button', {type:'button', className:'btn ghost xs', 'data-chat-key':action, 'data-id':id, disabled:chatKeys.busy.has(id), ...extra}, text);
  const rows = (array(ref.rows).filter(r => Array.isArray(r) && r.length === 2).map(([name, value]) => {
    const open = st === 'ready' && can ? chatKeyOpenable(value) : null;
    return h('div', {className:'conn-row'}, chatText('dt', '', name), chatText('dd', 'mono', value),
      h('span', {className:'conn-b'}, open ? h('a', {className:'btn ghost xs', href:open, 'data-chat-key':'open', 'data-id':id, rel:'noopener noreferrer'}, 'Open') : null,
        st === 'ready' && can ? btn('Copy', 'copy-row', {'data-value':value, 'aria-label':'Copy ' + clean(name)}) : null));
  }));
  const secret = h('div', {className:'conn-row conn-secret'}, chatText('dt', '', label),
    st === 'ready' ? h('dd', {className:'mono' + (shown ? ' conn-shown' : ''), 'aria-label':shown ? null : 'Hidden'}, shown ? shown.value : '••••••••••••')
      : chatText('dd', '', 'No longer valid'),
    shown ? h('span', {className:'meta conn-left', 'aria-live':'off'}, h('span', {'data-key-secs':id}, Math.max(0, Math.ceil((shown.until - Date.now()) / 1000)) + ' s'), h('span', {className:'progress', 'aria-hidden':'true'}, h('span', {'data-key-bar':id}))) : null,
    h('span', {className:'conn-b'}, st === 'ready' && can ? [btn(shown ? 'Hide' : 'Show', 'show', {'aria-pressed':String(!!shown), 'aria-label':(shown ? 'Hide the ' : 'Show the ') + lower + ' for 30 seconds'}), btn('Copy', 'copy', {'aria-label':'Copy the ' + lower})] : null));
  const used = ref.used_by ? h('div', {className:'conn-row'}, chatText('dt', '', 'Used by'), chatText('dd', '', ref.used_by), h('span', {className:'conn-b'})) : null;
  const chip = {ready:['success', 'Ready'], ended:['outline', 'Ended'], deleted:['outline', 'Deleted'], gone:['outline', 'Not here']}[st];
  const pic = ref.card === 'screen' ? 'monitor' : 'lock';
  const note = st === 'ready' ? [iconEl('lock'), chatText('span', '', 'Kept in your workspace’s ' + CHAT_KEY_STORE + ', not in the chat text.' + (ref.until ? ' Works until ' + chatKeyWhen(ref.until) + '.' : ''))]
    : st === 'ended' ? [iconEl('clock'), chatText('span', '', 'This connection ended' + (ref.ended_at ? ' ' + chatKeyWhen(ref.ended_at) : '') + '. Its ' + lower + ' no longer works and is gone from the ' + CHAT_KEY_STORE + '.')]
    : st === 'deleted' ? [iconEl('lock'), chatText('span', '', 'Deleted from the ' + CHAT_KEY_STORE + '.')]
    : [iconEl('lock'), chatText('span', '', 'The ' + lower + ' is kept on the computer where it was made.')];
  const asking = chatKeys.confirm.has(id) && st === 'ready';
  const foot = !can ? null : st === 'ready' ? asking
    ? h('div', {className:'conn-f conn-ask', role:'group', 'aria-label':'Delete the ' + lower + '?'}, chatText('span', '', 'Delete the ' + lower + ' from the ' + CHAT_KEY_STORE + '?'),
      h('button', {type:'button', className:'btn danger sm', 'data-chat-key':'delete-yes', 'data-id':id, disabled:chatKeys.busy.has(id)}, 'Delete'),
      h('button', {type:'button', className:'btn ghost sm', 'data-chat-key':'delete-no', 'data-id':id}, 'Keep it'))
    : h('div', {className:'conn-f'}, h('button', {type:'button', className:'btn ghost sm', 'data-chat-key':'delete', 'data-id':id}, 'Delete from ' + CHAT_KEY_STORE))
    : undo ? h('div', {className:'conn-f'}, h('button', {type:'button', className:'btn outline sm', 'data-chat-key':'undo', 'data-id':id, disabled:chatKeys.busy.has(id)}, 'Undo'))
    : st === 'ended' ? h('div', {className:'conn-f'}, h('button', {type:'button', className:'btn outline sm', 'data-chat-key':'new', 'data-id':id, 'data-title':clean(ref.title)}, 'Make a new one'))
    : null;
  const say = chatKeys.say.get(id);
  return h('article', {className:'report-card conn-card', 'data-key':key, 'data-state':st, 'aria-label':clean(ref.title)},
    h('div', {className:'report-card-h'}, iconEl(pic), chatText('strong', '', ref.title), h('span', {className:'chip ' + chip[0]}, chip[1])),
    st === 'deleted' ? null : h('dl', {className:'conn-rows'}, rows, secret, used),
    h('p', {className:'meta conn-safe'}, note), foot,
    h('p', {className:'meta conn-say', role:'status'}, say || ''));
}
function chatKeySay(id, text) {
  chatKeys.say.set(id, text); render();
  setTimeout(() => { if (chatKeys.say.get(id) === text) { chatKeys.say.delete(id); render(); } }, 6000);
}
// The countdown runs on the page's own clock: one timer for every shown value; the value leaves the page at 0.
function chatKeyTick() {
  const now = Date.now();
  for (const [id, s] of chatKeys.shown) {
    const left = Math.max(0, s.until - now);
    if (!left) { chatKeys.shown.delete(id); render(); continue; }
    document.querySelectorAll('[data-key-secs="' + CSS.escape(id) + '"]').forEach(n => { n.textContent = Math.ceil(left / 1000) + ' s'; });
    document.querySelectorAll('[data-key-bar="' + CSS.escape(id) + '"]').forEach(n => n.style.setProperty('--f', String(left / (CHAT_KEY_SECS * 1000))));
  }
  if (!chatKeys.shown.size) { clearInterval(chatKeys.tick); chatKeys.tick = null; }
}
async function chatKeyValue(id, how) {
  try {
    const r = await fetch('/api/chat/key', {method:'POST', cache:'no-store', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id, how})});
    if (!r.ok) return {ok:false, text:window.DashHelpers.answerText(r.status, await r.text()).slice(0, 200)};
    const j = await r.json();
    return typeof j?.value === 'string' ? {ok:true, value:j.value} : {ok:false, text:'That did not work. Try again.'};
  } catch { return {ok:false, text:'The dashboard did not answer. Try again.'}; }
}
async function chatKeyClick(control) {
  const id = control.dataset.id, what = control.dataset.chatKey;
  if (!id || snapshot) return;
  if (what === 'open') { chatKeySay(id, 'If nothing opens, copy the address into your remote-screen program.'); return; }
  if (what === 'copy-row') { chatKeySay(id, await UI.copyText(control.dataset.value || '') ? 'Copied.' : 'Could not copy. Select the text and copy it.'); return; }
  if (what === 'show' && chatKeys.shown.has(id)) { chatKeys.shown.delete(id); render(); return chatFocus('[data-chat-key="show"][data-id="' + CSS.escape(id) + '"]'); }
  if (what === 'delete') { chatKeys.confirm.add(id); render(); return chatFocus('[data-chat-key="delete-no"][data-id="' + CSS.escape(id) + '"]'); }
  if (what === 'delete-no') { chatKeys.confirm.delete(id); render(); return chatFocus('[data-chat-key="delete"][data-id="' + CSS.escape(id) + '"]'); }
  if (what === 'new') {
    chatUi.drafts.chat = 'Please make a new one: ' + (control.dataset.title || 'the connection that ended') + '.'; render();
    const field = document.querySelector('.chat-page .chat-draft, .chat-page [data-thread="chat"]');
    if (field) { field.value = chatUi.drafts.chat; field.dispatchEvent(new Event('input', {bubbles:true})); field.focus(); }
    return;
  }
  if (chatKeys.busy.has(id)) return;
  chatKeys.busy.add(id); render();
  try {
    if (what === 'show' || what === 'copy') {
      const got = await chatKeyValue(id, what);
      if (!got.ok) { chatKeyChanged(); chatKeySay(id, got.text); return; }
      if (what === 'copy') { chatKeySay(id, await UI.copyText(got.value) ? 'Copied. It is not shown.' : 'Could not copy. Use Show and copy it by hand.'); return; }
      chatKeys.shown.set(id, {value:got.value, until:Date.now() + CHAT_KEY_SECS * 1000});
      if (!chatKeys.tick) chatKeys.tick = setInterval(chatKeyTick, 250);
      return;
    }
    if (what === 'delete-yes' || what === 'undo') {
      chatKeys.confirm.delete(id); chatKeys.shown.delete(id);
      if (await chatOperation('chat.key.delete', what === 'undo' ? {id, undo:true} : {id}, what === 'undo' ? 'Could not put it back.' : 'Could not delete it.')) {
        chatKeyChanged();
        if (what === 'delete-yes') setTimeout(render, 61000);  // Undo leaves once the value is gone for good
        chatKeySay(id, what === 'undo' ? 'Put back in the ' + CHAT_KEY_STORE + '.' : 'Deleted. Undo for one minute.');
      }
    }
  } finally { chatKeys.busy.delete(id); render(); }
}
// A shown value leaves the page with the page (no copy in the back/forward cache).
window.addEventListener?.('pagehide', () => { chatKeys.shown.clear(); });
// One listener for every card on any chat page (the helper chats and the old Chat page route their own clicks).
document.addEventListener?.('click', event => {
  const control = event.target.closest?.('[data-chat-key]');
  if (control && !control.disabled && control.closest('.chat-page, .chat-log, .chat-thread')) chatKeyClick(control);
});
// Ticket cards (option A): the ticket picture, its key and Open on top, the plain title (with when it is due), then
// one line with a dot: what the ticket is doing, how many steps are done. No Details toggle: the facts are shown.
const CHAT_CODE = '\\b(?=[0-9A-F-]*\\d)[0-9A-F]{4,}-[0-9A-F]{6,}\\b';
const CHAT_DAY = /,?\s+(?:on\s+)?(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,?\s+\d{1,2}\s+[A-Z][a-z]{2,}\.?$/;
// Machine ids leave the shown title too (Details keeps the full one): a tag such as "[0911]", and a lowercase
// generated name such as "mwbzgkii" or "mwbvn2j7" (five consonants up front, or letters with a digit inside).
const CHAT_TAG = /\s*\[[A-Za-z0-9_-]{1,16}\]/g;
const CHAT_ID = /\s*\b(?=[a-z0-9]{6,16}\b)(?:[bcdfghjklmnpqrstvwxz]{5}[a-z0-9]*|(?=(?:\d*[a-z]){4})[a-z]+\d[a-z0-9]*[a-z])\b/g;
function chatPlainTitle(title, key = '', due = false) {
  let text = clean(title).split(/(?<=[.!?])\s+(?=[A-Z])/)[0];
  if (key) text = text.split(key).join('');
  text = text.replace(CHAT_TAG, '').replace(CHAT_ID, '');
  text = text.replace(new RegExp('\\s*\\([^()]*' + CHAT_CODE + '[^()]*\\)', 'g'), '')
    .replace(new RegExp('\\s*[–—-]\\s+[^,–—()]*?' + CHAT_CODE, 'g'), '').replace(new RegExp('\\s*' + CHAT_CODE, 'g'), '');
  if (due) text = text.replace(CHAT_DAY, '');
  return text.replace(/^[\s,;:·–—-]+|[\s,;:·–—.-]+$/g, '') || clean(title);
}
function chatDue(due, status = '') {
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(String(due || ''))) return window.DashHelpers.dueWords(due, status, new Date(state?.now || Date.now()));
  if (!/^\d{4}-\d{2}-\d{2}$/.test(String(due || ''))) return '';
  const shift = n => { const d = new Date(state?.now || Date.now()); d.setDate(d.getDate() + n); return chatLocalDay(d); };
  return due === shift(0) ? 'today' : due === shift(1) ? 'tomorrow' : due === shift(-1) ? 'yesterday' : date(due);
}
// A ticket's word, the same as on its own chip: one that only waits is Waiting, not Needs you (app.js, ORCH-5159).
const chatStatusWord = t => !t?.status ? '' : typeof statusWord === 'function' ? statusWord(t) : window.DashHelpers?.statusWord ? window.DashHelpers.statusWord(t.status) : '';
function chatTicketCard(ref, key, readOnly, made = false) {
  const ticket = ticketOf(ref.id), due = chatDue(ticket?.due, ticket?.status), title = chatPlainTitle(ref.title || ticket?.title, ref.key || ticket?.key, !!due);
  const open = chatObjects(ticket?.questions).filter(q => q.answer == null), q = open[0];
  // A person's OK is the one status that gets the accent colour.
  const word = open.length ? 'Needs your OK' : chatStatusWord(ticket);
  const steps = array(ticket?.checklist), done = steps.filter(c => window.DashHelpers.resolved ? window.DashHelpers.resolved(c) : c?.done).length;
  const fact = open.length ? clean(q?.text) : steps.length ? done + ' of ' + steps.length + (steps.length === 1 ? ' step' : ' steps') + ' done' : '';
  const pending = q ? chatUi.pending.has('answer-' + ticket.id + '-' + q.id) : false;
  // Only actions the ticket already offers: a plain question's options (one tap, like Home), else Answer on
  // the ticket; a ticket to check gets Close it / Keep working. Nothing in a day you can only read.
  const actions = readOnly || snapshot || !ticket ? null : q ? q.kind == null && array(q.options).length
    ? array(q.options).slice(0, 4).map((option, i) => chatButton(option, 'answer', {'data-key':key + '-answer-' + i, 'data-ticket':ticket.id, 'data-q':q.id, 'data-digest':q.digest, 'data-answer':option, disabled:pending}))
    : h('a', {className:'chat-button', href:chatLink(ticket.id)}, 'Answer')
    : ticket.status === 'review' && typeof reviewActions === 'function' ? reviewActions(ticket) : null;
  // ORCH-1812: Make ticket only makes it; until a helper ran, the made card has the dashboard's one Start (pages/start.js).
  const start = made && !actions && ticket && !readOnly && !snapshot && typeof startHost === 'function'
    && !['review', 'done', 'dropped', 'superseded'].includes(ticket.status)
    && window.DashHelpers.agentLine?.(ticket, state?.runs?.[ticket.id], Date.now(), null, state?.settings)?.state === 'new'
    ? startHost(ticket, key + '-start') : null;
  const tone = open.length ? ' chat-needs-ok' : ticket?.status === 'active' ? ' chat-working' : ticket?.status === 'done' ? ' chat-done' : '';
  return h('article', {className:'chat-card chat-ticket', 'data-key':key},
    h('div', {className:'chat-ticket-top'}, iconEl('ticket'), chatText('span', 'chat-ticket-key', ref.key || ticket?.key || ''),
      h('a', {className:'chat-ticket-open', href:chatLink(ref.id), 'aria-label':'Open ' + clean(title)}, 'Open ›')),
    h('a', {className:'chat-ticket-title', href:chatLink(ref.id)}, chatText('strong', '', [title, due].filter(Boolean).join(' · '))),
    word ? h('p', {className:'chat-ticket-state' + tone}, chatText('span', 'chat-status' + (open.length ? ' chat-needs-ok' : ''), word), fact ? ' · ' + fact : '') : null,
    actions || start ? h('div', {className:'chat-actions'}, actions || start) : null);
}
function chatTask(task, g, readOnly) {
  const member = chatObjects(g.members).find(m => m.ws === task.ws) || {name:task.name};
  const who = clean(task.name || member.name) || 'Workspace';
  const labels = {waiting_start:'Waiting for ' + who + ' to start', waiting_approval:'Waiting for your OK', queued:'Queued', working:'Working', 'done':'Done', failed:'Failed', denied:'Said no'};
  return h('div', {className:'chat-card chat-task'}, chatText('strong', '', 'Task for ' + who),
    h('div', {className:'chat-task-title'}, chatAvatar(member), chatText('strong', '', [task.key, task.title].filter(Boolean).join(' · '))),
    h('span', {className:'chat-status ' + (task.status === 'working' ? 'chat-working' : '')}, clean(labels[task.status] || task.status || 'Queued'), task.status === 'done' && task.result?.text ? ' · ' + clean(task.result.text) : ''),
    chatText('small', '', [task.at ? 'Started ' + time(task.at) : '', who + ' helper'].filter(Boolean).join(' · ')),
    chatObjects(task.result?.files).map(file => chatText('span', 'chat-file-chip', file.title)),
    h('div', {className:'chat-actions'}, task.can_open && chatHttp(task.url) ? h('a', {className:'chat-button', href:chatHttp(task.url), target:'_blank', rel:'noopener noreferrer'}, 'Open ', clean(task.key), ' ›') : null,
      null));
}
const chatTaskWord = status => ({waiting_start:'waiting to start', waiting_approval:'waiting for your OK', queued:'queued', working:'working', done:'done', failed:'failed', denied:'said no'}[status] || '');
function chatApproval(m, g, index, readOnly) {
  const ev = m.group_event, member = m.member || ev.member || ev, ws = member.ws || ev.ws || m.task?.ws;
  const delegate = member.delegate || ev.delegate || m.task?.delegate || m.delegate;
  const resolved = chatObjects(g.messages).slice(index + 1).some(next => ['approved', 'denied'].includes(next.group_event?.kind) && (next.group_event.ws || next.member?.ws) === ws && (next.group_event.delegate || next.member?.delegate || next.delegate) === delegate);
  if (resolved) return null;
  const who = clean(member.name || ev.name || m.task?.name) || 'Workspace';
  const key = 'approval-' + g.id + '-' + (m.id || index);
  const pending = chatUi.pending.get(key) === JSON.stringify(m);
  return h('article', {className:'chat-card chat-approval', 'data-key':key}, chatText('strong', '', who + ': let ' + chatHost(g) + ' give tasks?'),
    chatText('small', '', 'Answer on your phone or in ' + who));
}
function chatEvent(ev, g) {
  const who = clean(ev.name) || 'Workspace';
  const words = {created:'Group started from ticket ' + clean(g.key) + ' · ' + clean(g.title), member_added:chatHost(g) + ' helper added ' + who + ' to this group', member_left:who + ' left the group', approved:'You allowed ' + who + ' ' + clean(ev.mode || 'once') + ' · ' + who + ' joined', denied:'You said no to ' + who, closed:'This group is finished. You find it under Earlier.'};
  return clean(ev.text || words[ev.kind] || '');
}
// The files a person added to a Chat message (ORCH-2171): small cards that open the file from the Chat ticket.
const chatFileSize = n => !Number.isFinite(n) || n <= 0 ? '' : n < 1048576 ? Math.max(1, Math.round(n / 1024)) + ' KB' : (n / 1048576).toFixed(1) + ' MB';
const chatFilesWord = files => { const n = chatObjects(files).length; return !n ? '' : n === 1 ? clean(files[0].name) : n + ' files'; };
function chatFileCards(files, key) {
  const list = chatObjects(files).filter(f => typeof f.name === 'string' && f.name), gid = state?.chat?.ticket;
  if (!list.length) return null;
  return h('div', {className:'file-cards', 'data-key':key + '-files'}, list.map((f, i) => {
    const body = [iconEl(/\.(png|jpe?g|gif|webp|heic)$/i.test(f.name) ? 'image' : 'file'), clean(f.name), chatText('span', 'meta', chatFileSize(f.size))];
    return gid ? h('a', {className:'file-card', 'data-key':key + '-file-' + i, target:'_blank', rel:'noopener',
      href:'/api/file?t=' + encodeURIComponent(gid) + '&k=artifacts&n=' + encodeURIComponent(f.name)}, ...body) : h('span', {className:'file-card'}, ...body);
  }));
}
// One plain line under your own message when it says something (accepted with lane chat-messenger): the answer is on
// its way, it did not go out (Try again), or it waits because your helper is not running.
function chatState(kind, text, retry) {
  return h('p', {className:'msg-state' + (kind ? ' ' + kind : ''), role:'status', 'data-key':'msg-state'}, clean(text),
    retry ? chatButton('Try again', 'retry-say', {className:'btn outline sm', 'data-id':retry}) : null);
}
const CHAT_GROUP_MS = 5 * 60 * 1000;
// Your message the moment you press Send (ORCH-3929): it lands in the thread dimmed with moving dots, and the real
// row takes its place when the server has it.
function chatPendingRow(o) {
  const row = chatMessage({id:o.id, by:'you', at:o.at, text:o.text, files:array(o.files).map(x => ({name:x.name, size:x.size}))}, null, null, 0, true, 0,
    o.sent ? h('p', {className:'msg-state sent', role:'status', 'data-key':'msg-state'}, 'Sent')
      : h('p', {className:'msg-state', role:'status', 'data-key':'msg-state'}, h('span', {className:'msg-dots', 'aria-hidden':'true'}, h('i'), h('i'), h('i')), 'Sending'));
  if (!o.sent) row.classList?.add('msg-pending');
  return row;
}
// The row of the message on its way, until the thread lists it (same words, by you, not older than the Send)
function chatOutgoing(id, messages) {
  const o = chatUi.outgoing.get(id);
  if (!o) return null;
  const since = (Date.parse(o.at) || 0) - 5000;  // a little room for the server's clock
  if (messages.some(m => m?.by === 'you' && String(m.text || '').trim() === o.text && (Date.parse(m.at) || since) >= since)) { chatUi.outgoing.delete(id); return null; }
  return [chatPendingRow(o)];
}
function chatMessage(m, previous, g, index, readOnly, lastMine, after = null) {
  const key = 'message-' + (m.id || index), mine = m.by === 'you';
  if (g && m.group_event) return m.group_event.kind === 'approval_needed' ? chatApproval(m, g, index, readOnly) : chatText('div', 'chat-system', chatEvent(m.group_event, g));
  const member = g ? chatObjects(g.members).find(item => item.ws === m.by) || {name:m.name} : {name:'Helper'};
  const sender = mine ? 'You' : clean(g ? m.name || (member.name ? member.name + ' helper' : 'Helper') : CHAT_HELPER);
  // Rows (option A): picture, name and time once; the next message by the same writer within five minutes joins it.
  const near = previous && Math.abs((Date.parse(m.at) || 0) - (Date.parse(previous.at) || 0)) < CHAT_GROUP_MS;
  const grouped = previous && !previous.group_event && previous.by === m.by && (!g || previous.name === m.name) && near;
  // ORCH-6929: a shared file in a group with tasks is drawn as in the ticket chat (pages/ticketchat.js)
  const media = m.file && typeof tcMedia === 'function' ? tcMedia(m.file.ticket, m.file.entry, tcWho(m.file.entry, m.file.group)) : null, text = media ? media.text : m.text;
  const delivered = mine && index === lastMine && g?.delivered?.text ? chatState('', g.delivered.text) : null;
  return h('article', {className:'thread-line chat-message' + (mine ? ' chat-out' : '') + (grouped ? ' cont chat-grouped' : ''), 'data-key':key, 'data-message-id':m.id, tabindex:'-1'},
    mine ? chatAvatar('You') : chatAvatar(member, true),
    h('div', {className:'thread-line-body'},
      grouped ? null : h('div', {className:'thread-line-head'}, sender, g && member.ws && !mine ? chatText('span', 'chat-ws-label', member.name + ' workspace') : null,
        chatText('span', 'meta' + (m.via === 'phone' ? ' chat-from-phone' : ''), [chatWhen(m.at, true), m.via === 'phone' ? 'from your phone' : '', m.to_everyone ? 'to everyone' : ''].filter(Boolean).join(' · '))),
      m.question_to ? chatText('small', 'chat-question', 'Question to ' + clean(m.question_to)) : null,
      text ? chatBody(text, {helper:!mine, summary:m.summary, who:sender, when:chatWhen(m.at, true), key}) : null, chatRefs(m.refs, key, m.id, readOnly),
      media?.items.length ? window.UI.msgMedia(media.items, {scope:true}) : null,
      chatFileCards(m.files, key),
      !g && !mine && !readOnly ? chatAnswerTools(m, {key, index}) : null,
      !g && m.sorted ? chatSorted(m, snapshot) : null,
      g && m.task ? chatTask(m.task, g, readOnly) : null,
      g && m.added_to ? h('a', {className:'chat-card', href:chatLink(g.ticket)}, 'Added to ', clean(m.added_to.key), ' › ', clean(m.added_to.label)) : null,
      m.share?.name ? chatDmFile({id:m.id, file:{name:m.share.name}}) : m.share ? chatText('span', 'chat-file-chip', m.share.title || m.share.kind) : null,
      delivered, after));
}
// ORCH-3060 (owner pick: draft A): under each thing that came in, one quiet line says where it went and why, with
// Move; an item orch is not sure about gets one "Where does this go?" card in its place (2-3 tickets, New ticket,
// Keep in Chat). The line and the card come from `orch chat status` (m.sorted); Move is op chat.move.
function chatPlace(w) { return w?.kind === 'ticket' ? (chatPlainTitle(w.title, w.key) || w.key || 'a ticket') : 'Chat'; }
function chatSortedRead(s) {
  const r = chatObjects(s.read_by);
  if (!r.length) return '';
  return r[0].kind === 'chat' ? 'your helper has read it' : r[0].id === s.where?.id ? 'its helper has read it' : 'the helper on ' + clean(r[0].key || 'another ticket') + ' has read it';
}
function chatSorted(m, readOnly) {
  const s = m.sorted, busy = chatUi.pending.has('move-' + s.id), key = 'sorted-' + s.id;
  if (s.unsure) {
    const opts = chatObjects(s.unsure.options).slice(0, 3);
    const pick = (o, i) => h('button', {type:'button', className:'btn sm ' + (i === 0 && s.why !== 'orch is not sure' ? 'primary' : 'outline'), 'data-chat-action':'move', 'data-id':s.id, 'data-to':o.id, 'data-label':chatPlace(o), 'data-key':key + '-' + o.id, disabled:readOnly || busy},
      chatPlainTitle(o.title, o.key) || o.key, o.key ? chatText('span', 'meta key', '· ' + o.key) : null);  // ORCH-3471: the key never wraps at 390
    return h('article', {className:'chat-card chat-unsure', 'data-key':key, 'data-unsure':s.id, tabindex:'-1'},
      h('div', {className:'chat-ticket-top'}, chatText('strong', '', 'Where does this go?')),
      chatText('p', 'meta', [s.why === 'orch is not sure' ? 'orch is not sure' : 'Best guess first', clean(s.unsure.guess_why)].filter(Boolean).join(' · ')),
      h('div', {className:'chat-actions'}, opts.map(pick),
        h('button', {type:'button', className:'btn outline sm', 'data-chat-action':'move', 'data-id':s.id, 'data-to':'new', 'data-key':key + '-new', disabled:readOnly || busy}, 'New ticket'),
        h('button', {type:'button', className:'btn ghost sm', 'data-chat-action':'move', 'data-id':s.id, 'data-to':'chat', 'data-key':key + '-chat', disabled:readOnly || busy}, 'Keep in Chat'),
        // ORCH-4002: everything that waits for a place is sorted on the Inbox page too
        readOnly || !state?.inbox ? null : h('a', {className:'btn ghost sm', href:'#inbox', 'data-key':key + '-inbox'}, 'Open the Inbox')));
  }
  const w = s.where || {}, read = chatSortedRead(s);
  const where = w.kind === 'ticket' ? h('a', {href:chatLink(w.id)}, chatPlace(w)) : 'Chat';
  return h('p', {className:'meta chat-sorted', 'data-key':key},
    w.kind === 'ticket' ? '→ Added to ' : '→ ', where,
    w.kind === 'ticket' && w.key ? ' · ' + w.key : '',
    s.why && !(w.kind === 'chat' && /chat/i.test(s.why)) ? ' · ' + clean(s.why) : w.kind === 'chat' ? ' · ' + clean(s.why || '') : '',
    s.best_guess ? ' ' : '', s.best_guess ? h('span', {className:'chip info', title:'orch was not fully sure. Check it, or Move it.'}, 'best guess') : null,
    read ? ' · ' + read : '',
    readOnly ? null : ' ', readOnly ? null : h('button', {type:'button', className:'btn ghost sm', 'data-chat-action':'move-pick', 'data-id':s.id, 'data-key':key + '-move', disabled:busy, 'aria-label':'Move ' + clean(m.text || 'this').slice(0, 40)}, 'Move'));
}
// the item's sorted line wherever it is shown: today's Chat or an earlier day opened above it
function chatSortedOf(id) {
  const days = [...(typeof chatArchive !== 'undefined' ? chatArchive.values() : [])].flatMap(d => chatObjects(d?.data?.messages));
  const dms = [...(typeof chatDm !== 'undefined' ? chatDm.threads.values() : [])].flatMap(t => chatObjects(t?.messages));  // ORCH-3471
  return [...chatObjects(state?.chat?.messages), ...days, ...dms].find(x => x.sorted?.id === id)?.sorted || null;
}
function chatNeedsYou(messages) { return chatObjects(messages).filter(m => m.sorted?.unsure).length; }
// to: a ticket id, 'chat' or 'new'; label: the words for the toast; Undo moves it back to where it was before.
async function chatMove(id, to, label) {
  if (snapshot || chatUi.pending.has('move-' + id)) return;
  const before = chatSortedOf(id)?.where || {kind:'chat'};
  chatUi.pending.set('move-' + id, true); render();
  let r = null;
  try { r = await window.orchAct('chat.move', {id, to}); } catch { r = null; }
  chatUi.pending.delete('move-' + id);
  if (!r?.ok) { window.orch.toast(clean(r?.text || '') || 'Could not move it. Try again.', 'error'); render(); return; }
  const said = to === 'chat' ? 'Kept in Chat' : to === 'new' ? 'Made a new ticket' : 'Moved to ' + (label || 'the ticket');
  const back = before.kind === 'ticket' ? before.id : 'chat', backLabel = chatPlace(before);
  window.orch.toast(said, 'ok', back !== to ? () => chatMove(id, back, backLabel) : undefined);
  // an earlier day is read once: read the day of this item again so its line follows
  for (const [day, d] of [...chatArchive]) if (chatObjects(d?.data?.messages).some(x => x.sorted?.id === id)) { chatArchive.delete(day); chatLoad(day); }
  if (chatDmId(chatUi.open)) chatDmLoad(true);  // a workspace thread: read it again so the line follows (ORCH-3471)
  render();
}
function chatMovePick(id) {
  const s = chatSortedOf(id);
  if (!s) return;
  const {d, actions} = dialog('Move to', 'dialog sheet-phone');
  d.classList.add('chat-page', 'chat-contacts');
  const search = h('input', {type:'search', className:'input', 'data-key':'move-search', placeholder:'Search tickets', autocomplete:'off'});
  const body = h('div', {className:'chat-contact-list stack', 'data-key':'move-list'});
  const read = chatSortedRead(s);
  let query = '';
  const go = async (to, label) => { await window.orch.close(d); chatMove(id, to, label); };
  const row = (label, sub, to, k) => {
    const b = h('button', {type:'button', className:'chat-contact', 'data-key':'move-' + k}, chatText('strong', '', label), sub ? chatText('small', 'chat-muted', sub) : null);
    b.addEventListener('click', () => go(to, label)); return b;
  };
  const paint = () => {
    const found = chatPickTickets(query), here = s.where?.id;
    // no words typed: orch's own best tickets for this item first, then the newest work
    const best = query ? [] : chatObjects(s.options).filter(o => o.id !== here);
    const rest = found.rows.filter(t => t.id !== here && !best.some(o => o.id === t.id)).map(t => ({id:t.id, key:t.key, title:t.title}));
    const picks = [...best, ...rest].slice(0, query ? 6 : 3).map(t => row(chatPlainTitle(t.title, t.key) || t.key, t.key, t.id, t.id));
    const rows = [];
    if (picks.length) rows.push(h('div', {role:'group', 'aria-label':query ? 'Tickets' : 'Suggested'}, h('p', {className:'eyebrow'}, query ? 'Tickets' : 'Suggested'), picks));
    else if (query) rows.push(chatText('p', 'chat-muted', 'Nothing matches. Try another word.'));
    rows.push(row('New ticket', 'Make a ticket from it', 'new', 'new'));
    if (s.where?.kind === 'ticket') rows.push(row('Keep in Chat', 'Take it off ' + (s.where.key || 'the ticket'), 'chat', 'chat'));
    body.replaceChildren(...rows);
  };
  search.addEventListener('input', () => { query = String(search.value || '').trim().toLowerCase(); paint(); });
  paint();
  d.append(...[read ? chatText('p', 'meta', read.charAt(0).toUpperCase() + read.slice(1) + '. Moving it tells that helper to ignore it.') : null,
    h('label', {className:'field', 'data-key':'move-where'}, 'Where should it go?', search), body, actions].filter(Boolean));
  window.orch.open(d);
}
const CHAT_PROMPTS = [['Plan something', 'Help me plan my week'], ['Compare options', 'Help me compare two options'], ['Check a result', 'What is still open this week?']];
// Empty chat in the new frame: the three starters, drawn as a first message from your helper.
function chatWelcome(earlier = null) {
  // ORCH-2149 (2): with no helper tool set up nobody answers here; the way on is to set one up (the words of the
  // ticket page's Two ways card), never three starters for a helper that is not there
  const bad = typeof settingsFileProblem === 'function' && settingsFileProblem();  // ORCH-5110
  if (bad) return h('article', {className:'thread-line chat-welcome', 'data-key':'welcome-settings-file'}, chatAvatar('Helper', true),
    h('div', {className:'thread-line-body'}, h('div', {className:'thread-line-head'}, 'orch cannot read its settings file'), chatText('p', 'chat-muted', bad.text + ' ' + bad.fix)));
  if (typeof ticketNoHelperTool === 'function' && ticketNoHelperTool()) return h('article', {className:'thread-line chat-welcome', 'data-key':'welcome-no-helper'}, chatAvatar('Helper', true),
    h('div', {className:'thread-line-body'}, h('div', {className:'thread-line-head'}, 'No helper is set up yet'),
      chatText('p', 'chat-muted', 'Set it up once. After that you can talk things through here.'),
      h('div', {className:'row'}, h('a', {className:'btn primary sm', href:'#settings/helper', 'data-key':'chat-setup-helper'}, 'Set up a helper'))));
  return h('article', {className:'thread-line chat-welcome', 'data-key':'welcome'}, chatAvatar('Helper', true),
    h('div', {className:'thread-line-body'}, h('div', {className:'thread-line-head'}, 'Talk it through with your helper'),
      chatText('p', 'chat-muted', 'Nothing written today. Start with one of these or write your own.'),
      h('div', {className:'chat-prompts'}, CHAT_PROMPTS.map(([kind, text]) => h('button', {type:'button', className:'chat-prompt', 'data-chat-action':'prompt', 'data-prompt':text, 'data-key':'prompt-' + kind},
        chatText('span', '', kind), clean(text)))),
      // W-045: in an empty chat the way to earlier days sits here, under the starters, not alone in the middle
      earlier ? h('div', {className:'row', 'data-key':'welcome-earlier'}, earlier) : null));
}
const CHAT_STALL_MS = 60000;
// A group member's helper on its way (contract words, the same on the phone): its picture and one plain line.
function chatThinking(who, plain = false) {
  const label = plain || / helper$/.test(who) ? who : who + ' helper';
  return h('div', {className:'thread-line chat-message', 'data-key':'thinking-' + who}, chatAvatar(who, true),
    h('div', {className:'thread-line-body'}, h('p', {className:'msg-state'}, h('span', {className:'chat-dots', 'aria-hidden':'true'}, h('i'), h('i'), h('i')), clean(label) + ' is working…')));
}
function chatSharedTicket(g) {
  const ticket = g.shared_ticket;
  if (!ticket) return null;
  return h('details', {className:'chat-shared-ticket', 'data-key':'shared-ticket'}, h('summary', {}, chatText('small', '', 'From ' + chatHost(g) + ' · ' + clean(ticket.key)), chatText('strong', '', ticket.title), chatText('span', 'chat-status', ticket.status)),
    chatText('p', '', ticket.summary), ticket.question?.text ? chatText('p', '', ticket.question.text) : null,
    h('ul', {}, chatObjects(ticket.checklist).slice(0, 6).map(item => h('li', {}, h('span', {'aria-hidden':'true'}, item.wont_do ? '– ' : window.DashHelpers.resolved(item) ? '☑ ' : '☐ '), h('span', {className:'chat-sr'}, item.wont_do ? "Won't do: " : window.DashHelpers.resolved(item) ? 'done: ' : 'open: '), clean(item.text)))));
}
// Day lines: "Today", "Yesterday" or the date, whenever the day changes between two messages.
function chatDayWord(at) {
  const day = chatLocalDay(new Date(at)), now = new Date(state?.now || Date.now()), y = new Date(now); y.setDate(y.getDate() - 1);
  return day === chatLocalDay(now) ? 'Today' : day === chatLocalDay(y) ? 'Yesterday' : date(at);
}
const chatDayLine = (word, key) => h('div', {className:'day-line', 'data-key':'day-' + key}, h('span', {}, clean(word)));
// Earlier days (option A): one conversation. Scrolling up (or the button at the top) brings yesterday back under its
// own day line, read only; the Today line says once that your helper starts each day fresh.
const chatPastDays = () => chatDays.status !== 'ready' ? [] : chatObjects(chatDays.rows).map(d => d.day).filter(d => /^\d{4}-\d{2}-\d{2}$/.test(d || '') && d !== chatToday());
// W-045: `inWelcome` = today is empty and no earlier day is open yet: the button is drawn inside the welcome block.
function chatPast(inWelcome = false) {
  if (chatDays.status === 'idle' && !snapshot) setTimeout(() => { if (chatDays.status === 'idle') chatLoad(); }, 0);
  const days = chatPastDays(), shown = chatUi.past.filter(d => days.includes(d)), more = days.length > shown.length;
  const busy = shown.some(d => chatArchive.get(d)?.status === 'loading'), failed = shown.find(d => chatArchive.get(d)?.status === 'error');
  const top = failed ? h('div', {className:'chat-history-status', role:'status'}, 'Could not load earlier messages.', chatButton('Try again', 'retry-day', {'data-day':failed}))
    : busy ? chatHistoryStatus('loading') : more ? chatButton('Show earlier messages', 'older', {className:'btn ghost sm' + (inWelcome ? '' : ' chat-older')}) : null;
  if (inWelcome) return top;
  return fragment(top, [...shown].reverse().map(day => {
    const archive = chatArchive.get(day), messages = archive?.status === 'ready' ? chatObjects(archive.data.messages) : [];
    return fragment(chatDayLine(chatDayLabel(day), day), messages.map((m, i) => chatMessage(m, messages[i - 1], null, i, true, -1)));
  }));
}
function chatThread(g) {
  const all = chatObjects(g ? g.messages : chatConversation());
  const phoneOnly = !g && chatUi.filter === 'phone', messages = phoneOnly ? chatPhoneOnly(all) : all;
  const readOnly = snapshot || !!(g?.done || g?.closed || g?.readOnly), last = messages[messages.length - 1];
  const lastMine = messages.reduce((found, m, i) => m.by === 'you' ? i : found, -1);
  const since = Date.now() - Date.parse(last?.at);
  const halted = !g && chatStopped(last);
  const waiting = !g && !halted && !state?.chat?.running && last?.by === 'you' && since >= 0 && since < 600000;
  const stopped = !g && array(state?.services).some(x => x && x.running === false);
  const stalled = !readOnly && waiting && since >= CHAT_STALL_MS; // no helper picked the message up: never "writing" for ever
  const writing = !g && !readOnly && !stopped && !stalled && (state?.chat?.running || waiting) && last?.by === 'you';
  const thinking = readOnly || !g ? [] : array(g.thinking).filter(n => typeof n === 'string');
  // what happened to your last message, said once under it
  const said = g || lastMine !== messages.length - 1 || readOnly ? null : halted ? chatState('stopped', 'Stopped. Write a message to go on.') : writing ? chatState('', 'Your helper is writing…')
    : stopped && waiting ? chatState('saved', 'Saved. Your helper reads it when it starts.')
    : stalled ? chatStalled(last) || chatState('saved', 'Your helper has not answered yet. It may be busy or still starting.') : null;
  const failed = g || readOnly ? [] : chatUi.failed.filter(f => f.chat === chatOpenOne());
  const pastDays = !g && !phoneOnly && !chatHelperChats() ? chatPastDays() : [];
  const logKey = 'log-' + (g?.id || chatOpenOne() || 'chat');  // each chat its own box: it opens at its newest line
  // W-045: nothing today and no earlier day open: "Show earlier messages" belongs to the welcome block
  const welcome = !g && !phoneOnly && !readOnly && !messages.length && !failed.length && !!state?.chat;
  const earlierInWelcome = welcome && !chatUi.past.some(d => pastDays.includes(d));
  const rows = [];
  messages.forEach((m, i) => {
    const prev = messages[i - 1], word = g && m.at ? chatDayWord(m.at) : '';
    if (g && word && (!prev?.at || chatDayWord(prev.at) !== word)) rows.push(chatDayLine(word, (m.id || i)));
    if (m.moved_to && m.moved_to.id !== prev?.moved_to?.id) rows.push(chatMovedBanner(m.moved_to));
    rows.push(chatMessage(m, prev, g, i, readOnly, lastMine, i === lastMine ? said : null));
  });
  return fragment(g ? chatSharedTicket(g) : null,
    g?.done || g?.closed ? chatText('div', 'chat-archive-banner', 'Finished · you can read, not reply') : g?.readOnly && !g.asks ? chatText('div', 'chat-archive-banner', 'You can read here. Write in ' + chatHost(g) + '.') : null,
    h('div', {className:'chat-log', 'data-key':logKey, role:'log', 'aria-live':'polite', 'aria-label':g ? 'Group messages' : 'Chat messages'},
      !g && !phoneOnly && !earlierInWelcome && !chatHelperChats() ? chatPast() : null,
      g || chatHelperChats() ? null : chatDayLine('Today', 'today'),
      !g && pastDays.length ? chatText('p', 'day-line-note', 'Your helper starts each day without yesterday’s conversation.') : null,
      !g && state && !state.chat ? chatHistoryStatus('loading') :
      messages.length || failed.length ? rows : !g && !phoneOnly && !readOnly ? chatWelcome(earlierInWelcome ? chatPast(true) : null) : chatText('p', 'chat-empty', phoneOnly ? 'Nothing from your phone today.' : readOnly ? 'No messages.' : 'No messages yet. Say hello below.'),
      failed.map(f => chatMessage({id:f.id, by:'you', at:f.at, text:f.text, files:f.files.map(x => ({name:x.name, size:x.size}))}, null, null, 0, true, 0,
        chatState('failed', 'Not sent. Check the connection.', f.id))),
      chatOutgoing(g?.id || 'chat', all),
      thinking.map(w => chatThinking(w)), g ? null : chatThreadEnd(g)),
    readOnly ? snapshot ? chatText('p', 'chat-readonly', 'This is a shared copy.') : g?.asks ? chatAnswerBox(g) : null : chatComposer(g));
}
// ORCH-6913: the group asks this workspace: one line to answer it, nothing else to write in a group of somebody else.
// The question stands in the thread; its words come again only when it is not the last thing said there.
function chatAnswerBox(g) {
  const last = chatObjects(g.messages).filter(m => m.text).pop();
  return h('div', {className:'chat-composer-area', 'data-key':'answer-' + g.asks.question},
    clean(last?.text) === clean(g.asks.text) ? null : chatText('p', 'chat-context', g.asks.text),
    g.asks.note ? h('p', {className:'chat-context', role:'status'}, clean(g.asks.note)) : null,
    chatBox(g.id, {label:'Your answer to ' + chatHost(g), attach:false, max:2000, layout:'row'}));
}
// ORCH-6911: you stopped the answer to this message (state.chat.stopped_at); nothing works on it any more.
const chatStopped = last => last?.by === 'you' && !state?.chat?.running && Date.parse(state?.chat?.stopped_at || '') >= Date.parse(last.at);
// The box of this chat shows Stop in place of Send: the helper writes the answer to your last message now.
let chatWriting = id => id === 'chat' && !snapshot && !!state?.chat?.running && !!state.chat.ticket && chatConversation().at(-1)?.by === 'you';
const chatHelperBlocked = () => window.DashHelpers?.helperStartReason?.(state?.logins) || '';
const chatHelperNever = () => (window.DashHelpers?.needItems?.(state?.logins) || []).some(i => i.helper && i.chosen && window.DashHelpers.needNever?.(i));
// The message box (option A): the master's composer in its box layout, the same in every chat. Built once per chat
// after the page is drawn (mountChatBoxes, a mount: polling never replaces it, so typing is not interrupted).
function chatComposer(g) {
  const id = g?.id || 'chat', blocked = !g ? chatHelperBlocked() : '';
  // ORCH-3732: the one sentence and the one Sign in action of every page (pages/renew.js)
  const notice = blocked && typeof signInNotice === 'function' ? signInNotice(state?.logins, 'chat-sign-in') : null;
  if (notice) notice.id = 'chat-helper-unavailable';
  const banner = notice || (blocked ? h('div', {className:'banner error', role:'status', id:'chat-helper-unavailable'}, h('p', {className:'grow'}, blocked)) : null);
  const menu = g ? fragment(chatUi.menu ? h('div', {className:'chat-menu', id:'chat-compose-menu', role:'menu'}, [['Ask a workspace','ask'], ['Give a workspace a task','task'], ['Add a workspace','add']].map(([label, action]) => chatButton(label, action, {role:'menuitem'}))) : null,
    h('div', {className:'chat-box-tools'}, chatButton('+ Add to conversation', 'menu', {className:'btn ghost sm', 'aria-haspopup':'menu', 'aria-expanded':String(chatUi.menu), 'aria-controls':'chat-compose-menu'}))) : null;
  // ORCH-3060: an unsure item never scrolls away: one chip above the box jumps to its card
  const needs = g ? 0 : chatNeedsYou(chatConversation());
  const chip = needs ? h('button', {type:'button', className:'chip attn', 'data-chat-action':'jump-unsure', 'data-key':'needs-you'}, needs + ' needs you ↓') : null;
  return h('div', {className:'chat-composer-area', 'data-toast-clear':banner ? 'box' : null, 'data-key':'composer-' + id}, chip, menu, banner,
    typeof serverSigninNotices === 'function' ? serverSigninNotices(g || {id:state?.general?.id}, {chat:true}) : null, g ? null : chatAboveBox(g),
    chatBox(id, {label:g ? 'Message the group' : 'Message your helper', attach:!g, max:g ? 2000 : 20000, blocked:!!blocked}),
    g ? chatText('p', 'chat-context', "Everyone in this group sees what you write here. Members see the group's messages from when they joined and the files shared before that, not the rest of the " + chatHost(g) + ' ticket.') : null);
}
// The box host: the composer fills it after drawing. Without the kit (a shared copy, tests) a plain form does the same.
function chatBox(id, o) {
  if (window.UI?.composer && typeof mounts === 'object') return h('div', {className:'chat-box-host' + (o.layout === 'row' ? ' composer-pill' : ''), 'data-chat-box':id, 'data-key':'chat-box-' + id + (o.blocked ? '-blocked' : ''),
    'data-toast-clear':'box', 'data-label':o.label, 'data-attach':o.attach ? 'yes' : 'no', 'data-max':String(o.max || 2000), 'data-blocked':o.blocked ? 'yes' : 'no', 'data-layout':o.layout || null});
  const draft = chatUi.drafts[id] || '', sending = chatUi.sending.has(id);
  return h('form', {className:'chat-compose', 'data-key':'form-' + id},
    h('textarea', {rows:1, maxLength:o.max || 2000, className:'chat-draft', 'data-key':'draft-' + id, 'data-chat-input':'draft', 'data-thread':id, 'aria-label':o.label, placeholder:o.label}, draft),
    h('button', {type:'submit', className:'chat-button chat-primary', 'data-key':'send', disabled:sending || o.blocked || !draft.trim(), 'aria-describedby':o.blocked ? 'chat-helper-unavailable' : null, 'data-state':sending ? 'sending' : draft.trim() ? 'ready' : 'empty'}, sending ? h('span', {className:'spinner', 'aria-hidden':'true'}) : iconEl('send'), sending ? 'Sending' : 'Send'));
}
function mountChatBoxes(main) {
  for (const [host, m] of mounts) if (m?.chatBox && !host.isConnected) { m.destroy(); mounts.delete(host); }
  main.querySelectorAll('[data-chat-box]').forEach(host => {
    if (mounts.has(host)) { mounts.get(host).update?.(); return; }  // the relay may have come or gone: the microphone follows
    const id = host.dataset.chatBox, attach = host.dataset.attach === 'yes', box = typeof FEEDBACK_BOX === 'object' ? FEEDBACK_BOX : {};
    host.id = 'chat-box-' + String(id).replace(/[^A-Za-z0-9_-]/g, '_');
    const composer = window.UI.composer(host, {...box, voice:false, layout:host.dataset.layout === 'row' ? 'row' : 'box', attach, interrupt:false, enterSends:true, sendLabel:'Send', hint:'Enter to send',
      label:host.dataset.label, placeholder:host.dataset.label, maxLength:Number(host.dataset.max) || 2000, attachLabel:'Attach',
      emptyError:attach ? 'Write something or add a file.' : 'Write something first.', dropLabel:'Drop to add to your message', sendingText:'', optimistic:true,
      draftKey:id === 'chat' ? '' : 'chat:' + id, draft:chatUi.drafts[id] || '', onDraft:v => { chatUi.drafts[id] = v; }, sendAttrs:{'data-key':'send'}, fieldAttrs:{'data-thread':id},
      onStop:id === 'chat' ? () => window.boxStop(state?.chat?.ticket) : null,
      lead:chatBoxLead(id), onSend:message => chatBoxSend(id, message)});
    chatBoxMounted(id, composer, host);
    if (host.dataset.blocked === 'yes') host.querySelector('[type=submit]')?.setAttribute('disabled', '');
    // ORCH-4587: speak instead of typing (livevoice.js); the words land in this box to check before Send
    const voice = host.dataset.blocked !== 'yes' && typeof window.voiceBox === 'function' ? window.voiceBox(host) : null;
    composer.writing?.(chatWriting(id));
    mounts.set(host, {chatBox:true, update() { voice?.refresh(); composer.writing?.(chatWriting(id)); }, destroy() { voice?.destroy(); composer.destroy?.(); }});
  });
}
// The box hands its words and files to the one send of the open chat (helper, ticket, workspace or group).
async function chatBoxSend(id, message) {
  chatUi.drafts[id] = message.text; chatUi.outFiles = array(message.files);
  let r;
  try { r = await chatSend(); } finally { chatUi.outFiles = []; }
  return r && r.ok === false ? {ok:false, text:r.text || 'Not sent. Try again.'} : {ok:true, text:''};
}
function chatDayLabel(day) {
  const today = new Date((state?.chat?.day || new Date().toISOString().slice(0, 10)) + 'T12:00:00');
  today.setDate(today.getDate() - 1);
  return date(day) === date(today.toISOString()) ? 'Yesterday' : date(day);
}
function chatHistoryStatus(status, retry) {
  return h('div', {className:'chat-history-status', role:'status'}, status === 'error' ? fragment('Could not load earlier messages.', chatButton('Try again', retry)) : typeof skeletonFor === 'function' ? skeletonFor('section') : 'Loading…');
}
function chatSheet(g, readOnly) {
  const host = chatHost(g), adding = chatUi.sheet === 'add';
  const members = chatObjects(g.members), connectable = chatObjects(g.connectable);
  return h('aside', {className:'chat-sheet', role:'dialog', 'aria-modal':'true', 'aria-label':'Group members', 'data-key':'sheet-' + g.id},
    h('header', {}, h('h2', {}, adding ? 'Add a workspace' : 'Members'), chatButton('Close', 'close-sheet')),
    adding ? connectable.length ? connectable.map(m => h('div', {className:'chat-member-row', 'data-key':m.ws}, chatAvatar(m), chatText('strong', '', m.name),
      !readOnly ? chatButton('Add to group', 'add-member', {'data-ws':m.ws, 'aria-label':'Add ' + clean(m.name) + ' to group', disabled:members.some(member => member.ws === m.ws)}) : null)) : chatText('p', 'chat-muted', 'No other connected workspace.') : fragment(
      h('div', {className:'chat-member-row'}, chatAvatar('You'), h('strong', {}, 'You'), h('p', {}, 'owner')),
      !members.some(m => m.ws === g.host) ? h('div', {className:'chat-member-row'}, chatAvatar(host), chatText('strong', '', host), chatText('p', '', 'started the group from ' + clean(g.key))) : null,
      members.map(m => h('div', {className:'chat-member-row', 'data-key':m.ws}, chatAvatar(m), chatText('strong', '', m.name),
        chatText('p', '', m.ws === g.host ? 'started the group from ' + clean(g.key) : ['joined ' + time(m.joined_at), m.task ? 'task ' + clean(m.task.key) + ' ' + chatTaskWord(m.task.status) : ''].filter(Boolean).join(' · ')),
        chatText('p', 'chat-muted', 'Sees the group from ' + (time(m.joined_at) || 'when it joined')), m.running === false ? chatText('p', 'chat-muted', 'not running') : null,
        !readOnly && m.ws !== g.host && m.ws !== 'you' ? chatButton('Remove from group', 'remove', {'data-ws':m.ws, 'aria-label':'Remove ' + clean(m.name) + ' from group'}) : null)),
      !readOnly ? chatButton('Add a workspace', 'add') : null),
    chatText('footer', 'chat-muted', 'Only workspaces connected to ' + host + ' can be added. A removed workspace keeps what it already received.'));
}
// The frame (option A): the list beside the open conversation, full height, no page title; the message box stays at
// the bottom. On a phone the list and the conversation are two screens ("‹ Chat" goes back).
function chatPage() {
  const g = chatGroup();
  const page = h('section', {className:'chat-page chat-frame' + (chatUi.listOpen ? ' chat-list-open' : ' chat-thread-open'), 'data-key':'chat-page'}, chatList(),
    h('div', {className:'chat-main', 'data-key':'chat-main'}, chatHeader(g), chatThread(g),
      g && chatUi.sheet ? chatSheet(g, snapshot || g.done || g.closed || g.readOnly) : null));
  page.addEventListener('click', chatClick);
  page.addEventListener('input', chatInput);
  page.addEventListener('submit', event => { if (event.target.matches('.chat-compose')) { event.preventDefault(); chatSend(); } });
  page.addEventListener('keydown', chatKeydown);
  page.addEventListener('scroll', chatOnScroll, true);
  return fragment(page);
}
function chatOnScroll(event) {
  const log = event.target;
  if (!log.matches?.('.chat-log')) return;
  if (log.scrollTop < 40 && !chatGroup() && !chatDmId(chatUi.open) && !tcIdOpen()) chatOlder();
}
const tcIdOpen = () => /^t_[a-z0-9]{6,16}$/.test(String(chatUi.open || ''));
// The next earlier day, added on top without moving what you are reading.
async function chatOlder() {
  const next = chatPastDays().find(d => !chatUi.past.includes(d));
  if (!next || chatUi.past.some(d => chatArchive.get(d)?.status === 'loading')) return;
  const log = document.querySelector('.chat-page .chat-log'), from = log ? log.scrollHeight - log.scrollTop : 0;
  chatUi.past.push(next);
  await chatLoad(next);
  if (log && log.isConnected) log.scrollTop = log.scrollHeight - from;
}
function chatFocus(selector) { document.querySelector('.chat-page ' + selector)?.focus(); }
function chatSelect(id) {
  chatUi.agentConversation = false; chatUi.newConversation = false;
  chatUi.open = id; chatUi.day = null; chatUi.listOpen = false; chatUi.sheet = null; chatUi.menu = false;
  render(); chatFocus('[data-key="chat-title"]');
}
// #chat/<group id> opens that group once (Answer on Home, a shared link); picking another chat after it stays picked.
let chatGroupAt = '';
function chatGroupRoute(event) {
  if (typeof route !== 'function') return;  // app.js not run yet: DOMContentLoaded calls this again (ORCH-3519)
  const id = (/^#chat\/(grp_t_[a-z0-9]{6,16})$/.exec(String(location.hash || '')) || [])[1] || '';
  if (event?.type === 'hashchange' || !id) chatGroupAt = '';
  if (!id || snapshot || chatGroupAt === id || !chatGroups().some(g => g.id === id)) return;
  chatGroupAt = id; chatUi.open = id; chatUi.listOpen = false; chatUi.day = null; chatUi.sheet = null;
  if (route().kind === 'chat') render();
}
for (const name of ['hashchange', 'orch:state', 'DOMContentLoaded']) window.addEventListener(name, chatGroupRoute);
async function chatLoad(day) {
  const cache = day ? chatArchive.get(day) : chatDays;
  if (cache?.status === 'loading' || cache?.status === 'ready') return;
  if (day && !/^\d{4}-\d{2}-\d{2}$/.test(day)) return;
  const entry = {status:'loading', rows:[]};
  if (day) chatArchive.set(day, entry); else chatDays = entry;
  render();
  try {
    const result = await fetch(day ? '/api/chat/day/' + day : '/api/chat/days');
    if (!result.ok) throw new Error('History');
    const data = await result.json();
    if (day ? !data || !Array.isArray(data.messages) : !Array.isArray(data)) throw new Error('History');
    entry.status = 'ready'; if (day) entry.data = data; else entry.rows = data;
  } catch { entry.status = 'error'; }
  render();
}
// `out` (optional): gets the server's reason as `out.why`, for a caller that shows it under its own box.
async function chatOperation(op, args, failure, out) {
  let why = '';
  try {
    const result = await window.orchAct(op, args);
    if (result?.ok) return true;
    // the server's own reason: a plain sentence (act() already replaced anything else), or JSON {error}
    const text = String(result?.text || '');
    try { why = String(JSON.parse(text || '{}').error || ''); } catch { why = text === 'That did not work. Try again.' ? '' : text; }
  } catch { /* Keep drafts and controls available after failure. */ }
  if (out && why) out.why = why;
  const base = failure || 'Could not update the group.';
  const said = why && why.length <= 160 ? base.replace(/\.$/, '') + ': ' + why.replace(/[.\s]*$/, '.') : base;
  // R8.4: the server's reason may say what to do; else the toast ends with the one next step there is
  window.orch.toast(/\b(try|run|orch [a-z]|ask|open|turn|start|pick|add|reload|send again|remove it|take it out)\b/i.test(why) ? said : said + ' Try again.', 'error'); return false;
}
// Send: the words (and, in the helper chat, the files) of the open chat. A message that did not go out stays in the
// conversation with "Not sent" and Try again; the box is free for the next one.
async function chatSend() {
  const g = chatGroup(), id = g?.id || 'chat';
  if (snapshot || g?.done || g?.closed || chatUi.sending.has(id) || (!g && chatHelperBlocked())) return {ok:false, text:''};
  const raw = chatUi.drafts[id], text = String(raw || '').trim(), files = g ? [] : array(chatUi.outFiles);
  if (!text && !files.length) return {ok:false, text:''};
  const chat = chatOpenOne();  // before it goes out: another chat may be open when the answer comes
  chatUi.sending.add(id); chatUi.outgoing.set(id, {id:'out-' + Date.now().toString(36), text, files, at:new Date().toISOString()}); render();
  const ok = g?.asks ? await chatOperation('answer', {ticket:g.asks.ticket, question:g.asks.question, answer:text, digest:g.asks.digest}, 'Could not send your answer.')
    : g ? await chatOperation('group.say', {ticket:g.ticket, text}, 'Could not send to the group.') : await chatSay(text, files);
  chatUi.sending.delete(id);
  // sent: the row stays (Sent) until the thread lists the message itself, at most 15 s; not sent: it goes
  const out = chatUi.outgoing.get(id);
  if (ok && out) { out.sent = true; setTimeout(() => { if (chatUi.outgoing.get(id) === out) { chatUi.outgoing.delete(id); render(); } }, 15000); }
  else chatUi.outgoing.delete(id);
  if (!g && !ok) chatUi.failed.push({id:'f' + Date.now().toString(36), chat, text, files, at:new Date().toISOString()});
  if (ok || !g) {
    if (ok && !g) chatUi.newConversation = false;
    // ORCH-3707/3929: the box empties at Send (composer). Words typed meanwhile stay; only this thread's box is cleared
    // (the person may have opened another chat meanwhile).
    if (String(chatUi.drafts[id] || '').trim() === text) {
      chatUi.drafts[id] = '';
      const field = Array.from(document.querySelectorAll?.('.chat-page .chat-draft, .chat-page [data-thread]') || [])
        .find(f => f.getAttribute?.('data-thread') === id);
      if (field && String(field.value || '').trim() === text) { field.value = ''; field.style.height = ''; }
    }
  }
  render();
  return ok || !g ? {ok:true, text:''} : {ok:false, text:'Not sent. Try again.'};
}
// The helper chat's own send: the files go onto the Chat ticket first (ticket.attach, as on the ticket page), then the
// words name them (chat.say files). Any failure is "Not sent" (no toast: the line under the message says it).
async function chatSay(text, files) {
  // the chat is the one shown when Send was pressed (ORCH-4585): read before the files go up
  const args = chatSayArgs({text, ...(chatUi.newConversation || chatConversation().at(-1)?.moved_to ? {new:true} : {})});
  try {
    if (files.length) {
      const gid = state?.chat?.ticket;
      if (!gid || typeof ticketAttachFiles !== 'function') return false;
      const kept = await ticketAttachFiles(gid, files);
      if (!kept.ok) return false;
      args.files = kept.names;
    }
    const r = await window.orchAct('chat.say', args);
    return !!r?.ok;
  } catch { return false; }
}
function chatInput(event) {
  const field = event.target, kind = field.dataset.chatInput;
  if (!kind) return;
  if (kind === 'draft') {
    chatUi.drafts[field.dataset.thread] = field.value;
    field.style.height = 'auto'; field.style.height = Math.min(124, field.scrollHeight) + 'px';
    field.closest('form').querySelector('[type="submit"]').disabled = !field.value.trim() || chatUi.sending.has(field.dataset.thread) || (field.dataset.thread === 'chat' && !!chatHelperBlocked());
  } else { chatUi[kind] = field.value; render(); }
}
async function chatClick(event) {
  const control = event.target.closest('[data-chat-action]');
  if (!control || control.disabled) return;
  const action = control.dataset.chatAction, g = chatGroup();
  if (action === 'select') return chatSelect(control.dataset.id);
  if (action === 'back') { chatUi.listOpen = true; render(); return chatFocus('[data-key="chat-search"]'); }
  if (action === 'older') return chatOlder();
  if (action === 'retry-day') { chatArchive.delete(control.dataset.day); return chatLoad(control.dataset.day); }
  if (action === 'retry-say') {
    const f = chatUi.failed.find(x => x.id === control.dataset.id);
    if (!f || f.chat !== chatOpenOne() || chatUi.sending.has('chat')) return;
    chatUi.failed = chatUi.failed.filter(x => x !== f);
    chatUi.drafts.chat = f.text; chatUi.outFiles = f.files;
    try { await chatSend(); } finally { chatUi.outFiles = []; }
    return;
  }
  if (action === 'prompt') {
    chatUi.drafts.chat = control.dataset.prompt || ''; render();
    const field = document.querySelector('.chat-page .chat-draft, .chat-page [data-thread="chat"]');
    if (field) { field.value = chatUi.drafts.chat; field.dispatchEvent(new Event('input', {bubbles:true})); field.focus(); } return;
  }
  if (action === 'filter') { chatUi.filter = control.dataset.id === 'phone' ? 'phone' : 'all'; return render(); }
  if (action === 'answer') {
    // The same answer a question card sends (op "answer"); the buttons wait while it is on its way.
    const {ticket, q, digest, answer} = control.dataset, id = 'answer-' + ticket + '-' + q;
    if (snapshot || chatUi.pending.has(id)) return;
    chatUi.pending.set(id, true); render();
    if (await chatOperation('answer', {ticket, question:q, digest, answer}, 'Could not send your answer.')) window.orch.toast('Answered: ' + clean(answer), 'ok', undefined, {name:clean(answer)});
    chatUi.pending.delete(id); render(); return;
  }
  if (action === 'move') return chatMove(control.dataset.id, control.dataset.to, control.dataset.label);
  if (action === 'move-pick') return chatMovePick(control.dataset.id);
  if (action === 'jump-unsure') {
    const card = document.querySelector('.chat-page [data-unsure]');
    if (card) { card.scrollIntoView({block:'center', behavior:matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'}); card.focus({preventScroll:true}); }
    return;
  }
  if (action === 'file') { const id = control.dataset.id; chatUi.files.has(id) ? chatUi.files.delete(id) : chatUi.files.add(id); return render(); }
  if (action === 'make-ticket') {
    if (snapshot || chatUi.open === 'history' || chatUi.pending.has(control.dataset.id)) return;
    const id = control.dataset.id; chatUi.pending.set(id, true); render();
    await chatOperation('chat.make_ticket', {id}, 'Could not make the ticket.');
    chatUi.pending.delete(id); render(); return;
  }
  if (!g) return;
  if (action === 'members' || action === 'add') { if (action === 'add' && (snapshot || g.done || g.closed)) return; chatUi.sheet = action === 'add' ? 'add' : 'members'; chatUi.menu = false; render(); return chatFocus('[data-chat-action="close-sheet"]'); }
  if (action === 'close-sheet') { chatUi.sheet = null; render(); return chatFocus('#chat-members-button'); }
  if (snapshot || g.done || g.closed) return;
  if (action === 'menu') { chatUi.menu = !chatUi.menu; render(); return chatFocus(chatUi.menu ? '[role="menuitem"]' : '[data-chat-action="menu"]'); }
  if (action === 'ask' || action === 'task') {
    const who = clean(chatObjects(g.members).find(m => m.ws !== g.host && m.ws !== 'you')?.name) || 'Workspace';
    chatUi.drafts[g.id] = action === 'ask' ? who + ', ' : 'Task for ' + who + ': '; chatUi.menu = false; render();
    const field = document.querySelector('.chat-page .chat-draft, .chat-page [data-thread="' + CSS.escape(g.id) + '"]'); if (field) { field.value = chatUi.drafts[g.id]; field.dispatchEvent(new Event('input', {bubbles:true})); field.focus(); } return;
  }
  const ops = {remove:'group.remove', 'add-member':'group.add'};
  if (ops[action]) { control.disabled = true; await chatOperation(ops[action], {ticket:g.ticket, workspace:control.dataset.ws}); control.disabled = false; render(); }
}
function chatKeydown(event) {
  if (event.target.matches('.chat-draft') && event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) { event.preventDefault(); chatSend(); }
  if (event.key === 'Escape' && (chatUi.sheet || chatUi.menu)) {
    const sheet = chatUi.sheet; chatUi.sheet = null; chatUi.menu = false; render(); chatFocus(sheet ? '#chat-members-button' : '[data-chat-action="menu"]');
  }
  const menu = event.target.closest('[role="menu"]'), sheet = event.target.closest('.chat-sheet');
  if (menu && ['ArrowDown', 'ArrowUp'].includes(event.key)) {
    const items = [...menu.querySelectorAll('button')], i = items.indexOf(document.activeElement);
    event.preventDefault(); items[(i + (event.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length].focus();
  }
  if (sheet && event.key === 'Tab') {
    const items = [...sheet.querySelectorAll('button:not(:disabled),a[href]')], first = items[0], last = items[items.length - 1];
    if (event.shiftKey && event.target === first) { event.preventDefault(); last?.focus(); }
    else if (!event.shiftKey && event.target === last) { event.preventDefault(); first?.focus(); }
  }
}
// Observe committed DOM, not speculative render trees. The log stays at its newest line (the kit's UI.stayAtEnd,
// ORCH-6874). The welcome block is read from its top (on a phone it is taller than the log): never scroll it to the bottom.
function chatFollowLog(log) {
  window.UI?.stayAtEnd?.(log, {end:() => log.querySelector('.chat-welcome') ? null : log.scrollHeight - log.clientHeight});
}
// Follow a newly selected conversation only once; polling must preserve manual list scrolling.
let chatSelectedRow = null;
function chatFollowSelection(list) {
  const row = list?.querySelector('[aria-current="true"]');
  if (row === chatSelectedRow) return;
  if (!row) { chatSelectedRow = null; return; }
  if (!list.clientHeight) return;
  chatSelectedRow = row;
  const bounds = list.getBoundingClientRect(), selected = row.getBoundingClientRect();
  if (selected.top < bounds.top) list.scrollTop += selected.top - bounds.top;
  else if (selected.bottom > bounds.bottom) list.scrollTop += selected.bottom - bounds.bottom;
}
new MutationObserver(() => {
  chatFollowSelection(document.querySelector('.chat-page .chat-list'));
  const field = document.querySelector('.chat-page .chat-draft');
  if (field) { field.style.height = 'auto'; field.style.height = Math.min(124, Math.max(44, field.scrollHeight)) + 'px'; }
  const log = document.querySelector('.chat-page .chat-log');
  if (!log || !log.clientHeight) return;
  chatFollowLog(log);
}).observe(document.documentElement, {childList:true, subtree:true, characterData:true, attributes:true, attributeFilter:['class', 'aria-current']});

// Workspace DMs are a separate layer, so group/Chat changes can merge independently.
const chatDm = {contacts:[], threads:new Map(), pending:new Map(), loading:false, loaded:false, picker:null, error:false, lastFetch:-Infinity, timer:null,
  lastPeek:-Infinity, peeking:false, quiet:false, want:null, watch:null};
// How often an open workspace thread looks for new texts (relay delivery is ~1 s; R8.3 wants the screen within 2 s).
const CHAT_DM_POLL = 2000;
const CHAT_DM_KEPT = 1000;  // how often a text still going out is looked up in the kept thread
const chatDmId = id => typeof id === 'string' && /^ws_[a-z0-9]{10}$/.test(id);
const chatDmContact = ws => chatDm.contacts.find(c => c.ws === ws);
// "Send a message" on Relay already knows the name: the thread opens with it, before the contacts have loaded.
const chatDmNames = new Map();
const chatDmHint = (ws, name) => { if (chatDmId(ws) && typeof name === 'string' && name.trim()) chatDmNames.set(ws, name.trim().slice(0, 80)); };
// A contact's name for a raw workspace id ("agent:ws_..." as who answered): known contacts first, read once if none is
// loaded yet (the next render shows the name), else the plain "Another workspace" - never the id.
let chatDmNamesAsked = false;
function chatDmName(id) {
  const ws = String(id ?? '').replace(/^(agent|human):/, '');
  if (!chatDmId(ws)) return '';
  const c = chatDmContact(ws);
  if (c?.name) return clean(c.name);
  if (!chatDm.loaded && !chatDmNamesAsked && !snapshot) {
    chatDmNamesAsked = true;
    fetch('/api/chat/contacts').then(r => r.ok ? r.json() : null).then(list => {
      if (!Array.isArray(list) || chatDm.loaded) return;
      chatDm.contacts = chatObjects(list).filter(x => chatDmId(x.ws)); chatDm.loaded = true; render();
    }).catch(() => {});
  }
  return 'Another workspace';
}
function chatDmMessages(ws) {
  const saved = chatObjects(chatDm.threads.get(ws)?.messages), ids = new Set(saved.map(m => m.id));
  return [...saved, ...array(chatDm.pending.get(ws)).filter(m => !ids.has(m.id))];
}
// O-18: a workspace conversation's number is what THEY wrote since you last opened it (orch chat contacts `unread`).
// Opened here: {workspace: its newest time then}; hidden until the next read of the contacts has the mark.
const chatDmReadNow = new Map();
function chatDmUnread(c) {
  // on screen only while the Chat page is: a line that comes after you left for another page counts (ORCH-5724)
  if (!c || (chatUi.open === c.ws && (typeof route !== 'function' || route().kind === 'chat'))) return 0;
  const seen = chatDmReadNow.get(c.ws);
  if (seen !== undefined && (!chatCount(c.unread) || c.last_at !== seen)) chatDmReadNow.delete(c.ws);
  return chatDmReadNow.has(c.ws) ? 0 : chatCount(c.unread);
}
const chatDmCount = () => chatDm.contacts.reduce((n, c) => n + chatDmUnread(c), 0);
const chatDmUnreadAll = () => { chatDmPeek(); const n = chatDmCount(); chatDmWatch(n); return n; };
// ORCH-5723: a number that shows is looked at again every 5 s, so a conversation read on another open page or device
// loses its number here too, without a click (it stayed for good on a page that had nothing else to draw). One timer,
// only while a number shows: with none left it ends by itself and the look is the one a minute below again.
const CHAT_DM_WATCH = 5000;
function chatDmWatch(n) {
  if (!n || chatDm.watch || snapshot || typeof setTimeout !== 'function') return;
  chatDm.watch = setTimeout(() => { chatDm.watch = null; if (chatDmCount()) { chatDmPeek(true); chatDmWatch(1); } }, CHAT_DM_WATCH);
}
async function chatDmMarkRead(ws) {
  const c = chatDmContact(ws);
  if (snapshot || !c || !chatCount(c.unread) || chatDmReadNow.get(ws) === c.last_at) return;  // nothing new, or sent: no write
  chatDmReadNow.set(ws, c.last_at);
  // ORCH-5654: a refused or lost chat.read is not a read: the mark is taken back, so the count shows again and the
  // next look at the conversation tries once more (a mark a newer message has replaced meanwhile stays)
  let r = null;
  try { r = await (typeof act === 'function' ? act : window.orchAct)('chat.read', {workspace:ws}, {quiet:true}); } catch { /* no answer: not read */ }
  if (r?.ok || chatDmReadNow.get(ws) !== c.last_at) return;
  chatDmReadNow.delete(ws);
  if (chatUi.open !== ws && typeof render === 'function') render();  // while it is open it shows no number anyway
}
// The menu's Chat number away from the Chat page: one quiet look at the contacts, at most once a minute, never while
// a look runs, the tab is hidden or nothing is connected (an empty answer ends the looks until Chat is opened; a look
// that failed does not, ORCH-5654: the next one is a minute later).
// ORCH-5724: a line from another workspace makes no ticket and no card (ORCH-5124), so nothing else says it came: the
// state's dm_mark changes with it, and a new mark is looked at once, whatever the minute or an empty answer say.
const CHAT_DM_PEEK = 60000;
function chatDmPeek(now = false) {
  const mark = state?.dm_mark || '', news = !!mark && mark !== chatDm.mark;
  if (snapshot || chatDm.peeking || (chatDm.quiet && !news) || typeof fetch !== 'function' || (typeof document === 'object' && document.hidden)) return;
  if (typeof route === 'function' && route().kind === 'chat') return;  // the Chat page reads the contacts itself
  if (!now && !news && Date.now() - chatDm.lastPeek < CHAT_DM_PEEK) return;
  chatDm.lastPeek = Date.now(); chatDm.peeking = true; chatDm.mark = mark;
  const before = chatDm.contacts.reduce((n, c) => n + chatDmUnread(c), 0);
  fetch('/api/chat/contacts').then(r => r.ok ? r.json() : null).then(list => {
    if (!Array.isArray(list)) return;
    chatDm.contacts = chatObjects(list).filter(c => chatDmId(c.ws)); chatDm.loaded = true;
    chatDm.quiet = !chatDm.contacts.length;
    if (chatDm.contacts.reduce((n, c) => n + chatDmUnread(c), 0) !== before) render();
  }).catch(() => { /* not reachable now: the next look asks again */ }).finally(() => {
    chatDm.peeking = false;
    if ((state?.dm_mark || '') !== mark) chatDmPeek();  // another line came while this look ran
  });
}
async function chatDmLoad(force = false) {
  if (snapshot || typeof route !== 'function' || route().kind !== 'chat' || document.hidden) return;  // a hidden tab does not poll
  if (chatDm.loading) return;  // a thread opened meanwhile is picked up when this load ends (see finally)
  const delay = force || (!chatDm.loaded && !chatDm.contacts.length) ? 0 : CHAT_DM_POLL - (Date.now() - chatDm.lastFetch);
  if (delay > 0) {
    if (!chatDm.timer) chatDm.timer = setTimeout(() => { chatDm.timer = null; chatDmLoad(); }, delay);
    return;
  }
  if (chatDm.timer) { clearTimeout(chatDm.timer); chatDm.timer = null; }
  chatDm.lastFetch = Date.now();
  chatDm.loading = true;
  let fetched = null;
  try {
    // The server imports new messages itself before it answers (no separate slow sync step in front of the read).
    const response = await fetch('/api/chat/contacts');
    if (!response.ok) throw new Error('Contacts');
    const contacts = await response.json();
    if (!Array.isArray(contacts)) throw new Error('Contacts');
    chatDm.contacts = chatObjects(contacts).filter(c => chatDmId(c.ws));
    chatDm.loaded = true; chatDm.quiet = false;
    const ws = chatUi.open;  // read now: the person may have opened another thread while the contacts loaded
    if (chatDmId(ws) && chatDmContact(ws)) {
      const response = await fetch('/api/chat/thread/' + ws);
      if (!response.ok) throw new Error('Thread');
      const thread = await response.json();
      if (!Array.isArray(thread?.messages)) throw new Error('Thread');
      chatDm.threads.set(ws, thread); fetched = ws;
      chatDmMarkRead(ws); chatDmWanted();
      const stored = new Set(thread.messages.map(m => m.id));
      chatDm.pending.set(ws, array(chatDm.pending.get(ws)).filter(m => !stored.has(m.id)));
    }
    chatDm.error = false;
  } catch { chatDm.error = true; }
  finally {
    chatDm.loading = false;
    if (chatDm.picker) chatDm.picker();
    if (route().kind === 'chat') {
      render();
      // The person opened another thread while this load ran: read that one now, not on the next 5 s tick.
      if (!chatDm.error && chatDmId(chatUi.open) && chatUi.open !== fetched && chatDmContact(chatUi.open)) chatDmLoad(true);
      else if (chatDmId(chatUi.open) && !chatDm.timer) chatDm.timer = setTimeout(() => { chatDm.timer = null; chatDmLoad(); }, CHAT_DM_POLL);
    }
  }
}
// Factory's idea box hands text to the helper chat by postMessage (same origin, from the shown shipped add-on frame only,
// never from a URL). The text lands in the draft; you press Send. A draft you already typed is kept.
function chatSayRequest(e) {
  const data = e && e.data;
  if (!data || typeof data !== 'object' || data.type !== 'orch.say' || typeof data.text !== 'string') return null;
  const chan = e.origin === 'null' && !!e.data?.chan && e.data.chan === globalThis.orchFrameChan?.();  // sandboxed frame: its code
  if ((e.origin !== location.origin && !chan) || snapshot) return null;
  const r = route();
  if (r.kind !== 'page' || !state?.addons?.find?.(a => a.name === r.id)?.shipped) return null;
  const frame = document.querySelector('iframe.embed[data-key="embed"]');
  if (!frame || !frame.contentWindow || e.source !== frame.contentWindow) return null;
  const text = data.text.replace(/[\u0000-\u001f\u007f]+/g, ' ').trim().slice(0, 500);
  return text ? {text} : null;
}
// Opens Chat only: never sends. A draft already in the composer wins over the suggestion (Factory's Pauses row, ORCH-2065).
function chatSayOpen(e) {
  const req = chatSayRequest(e); if (!req) return;
  if (!(chatUi.drafts.chat || '').trim()) chatUi.drafts.chat = req.text;
  chatUi.open = 'chat'; chatUi.listOpen = false; chatUi.filter = 'all';
  chatGoTop();
}
window.addEventListener('message', chatSayOpen);
// #chat/<workspace>/<message> (a row of the Relay page's log, W-055) opens that conversation and the message in full.
const CHAT_DM_LINK = /^#chat\/(ws_[a-z0-9]{10})\/(m_[a-z0-9]{16})$/;
function chatDmRoute() {
  // route() comes from app.js, the last script: a hash change while the page still loads waits for DOMContentLoaded,
  // which runs this again once every script is in (ORCH-3519).
  if (typeof route !== 'function') return;
  const link = CHAT_DM_LINK.exec(String(location.hash || ''));
  if (link && !snapshot) { chatDm.want = {ws:link[1], mid:link[2]}; history.replaceState(null, '', '#chat/' + link[1]); }
  const ws = link ? link[1] : location.hash.slice(6);
  if (chatDmId(ws)) { chatUi.open = ws; chatUi.listOpen = false; chatUi.day = null; }
  if (route().kind === 'chat') { render(); chatDmLoad(!!link); }
}
// One message of a workspace conversation as the dialog shows it (the same facts as its line in the thread).
function chatDmOpen(ws, m) {
  const c = chatDmContact(ws), who = chatDmWho(m, c?.name || chatDmNames.get(ws) || 'Workspace'), at = m.shown_at || m.at;
  return chatOpenMessage({text:m.text, who:who.name, when:at ? time(at) : '', cut:m.cut, status:who.mine ? m.status : null, note:m.note, detail:m.detail});
}
function chatDmWanted() {
  const want = chatDm.want;
  if (!want || !chatDm.threads.has(want.ws)) return;
  chatDm.want = null;
  const m = chatObjects(chatDm.threads.get(want.ws).messages).find(x => (x.id === want.mid || x.relay_id === want.mid) && typeof x.text === 'string');
  if (m) chatDmOpen(want.ws, m); else window.orch.toast('That message is no longer kept here. The conversation is open.', 'info');
}
// On the Relay page a click on a log row opens the message right there (W-055): read the conversation, show all of
// it, Close is back at the list. Anything that fails falls back to the link itself (the conversation in Chat).
async function chatDmPeekMessage(ws, mid) {
  try {
    const r = await fetch('/api/chat/thread/' + ws);
    if (!r.ok) return false;
    const thread = await r.json();
    const m = chatObjects(thread?.messages).find(x => (x.id === mid || x.relay_id === mid) && typeof x.text === 'string');
    if (!m) return false;
    if (!chatDmContact(ws) && typeof thread.name === 'string') chatDmHint(ws, thread.name);
    return chatDmOpen(ws, m);
  } catch { return false; }
}
if (typeof document === 'object') document.addEventListener?.('click', async event => {
  const a = event.target?.closest?.('a[href^="#chat/ws_"]');
  const link = a ? CHAT_DM_LINK.exec(a.getAttribute('href') || '') : null;
  if (!link || snapshot || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  if (typeof route === 'function' && route().kind === 'chat') return;
  event.preventDefault();
  if (!(await chatDmPeekMessage(link[1], link[2]))) location.hash = a.getAttribute('href');
});
document.addEventListener?.('visibilitychange', () => { if (!document.hidden && chatDmId(chatUi.open)) chatDmLoad(); });
// On a phone the list and the conversation are two screens. Back from a conversation's address (#chat/<id>) to #chat
// shows the list, as "‹ Chat" does (ORCH-5724: the address changed and the screen kept the conversation). A step to
// #chat made on purpose (New chat, your helper's chat: chatGoTop) keeps the conversation on screen. On a wide screen
// both are always there, so nothing changes.
function chatGoTop() { if (location.hash !== '#chat') { chatUi.onPurpose = true; location.hash = '#chat'; } }
function chatBackToList(event) {
  const onPurpose = chatUi.onPurpose, from = String(event?.oldURL || ''), at = from.indexOf('#');
  chatUi.onPurpose = false;
  if (/^#chat\/./.test(location.hash)) chatUi.listOpen = false;
  else if (location.hash === '#chat' && !onPurpose && at >= 0 && /^#chat\/./.test(from.slice(at))) chatUi.listOpen = true;
}
window.addEventListener('hashchange', chatBackToList);
window.addEventListener('hashchange', chatDmRoute);
window.addEventListener('orch:state', chatDmRoute);
window.addEventListener('DOMContentLoaded', chatDmRoute);

// O-17 (owner, 28 Nov): "New chat" asks one thing, who with: your helper, a ticket, or a workspace (only when the relay
// has connected one). Picking opens that conversation with the message box ready. Nothing is made before the first
// message: a ticket's chat is the ticket itself, a workspace conversation starts with what you send.
const CHAT_PICK_TICKETS = 6;
const chatFocusBox = () => setTimeout(() => { if (typeof document === 'object') document.querySelector('.chat-page .chat-composer-area textarea, .chat-page .chat-draft')?.focus(); }, 0);
function chatPickTickets(query) {
  if (typeof tickets !== 'function') return {rows:[], more:0};
  const open = tickets().filter(t => t && typeof t.id === 'string' && /^t_[a-z0-9]{6,16}$/.test(t.id) && !t.hidden && !['done', 'dropped', 'superseded'].includes(t.status))
    .filter(t => !query || (clean(t.title) + ' ' + clean(t.key)).toLowerCase().includes(query))
    .sort((a, b) => (Date.parse(b.updated_at) || 0) - (Date.parse(a.updated_at) || 0));
  return {rows:open.slice(0, CHAT_PICK_TICKETS), more:Math.max(0, open.length - CHAT_PICK_TICKETS)};
}
function chatDmContacts() {
  const {d, actions} = dialog('New chat', 'dialog');
  d.classList.add('chat-page', 'chat-contacts');
  // the master's field: the question is its visible label
  const search = h('input', {type:'search', className:'input', 'data-key':'new-chat-search', placeholder:'Search tickets and workspaces', autocomplete:'off'});
  const body = h('div', {className:'chat-contact-list stack', 'data-key':'new-chat-list'});
  let query = '';
  const done = async fn => { chatDm.picker = null; await window.orch.close(d); fn(); chatFocusBox(); };
  // one group: its small label, then its rows (each row keeps its own line)
  const group = (label, key, rows) => h('div', {'data-key':'new-chat-' + key, role:'group', 'aria-label':label}, h('p', {className:'eyebrow'}, label), rows);
  const paint = () => {
    const rows = [], match = text => !query || clean(text).toLowerCase().includes(query);
    // your helper (and what came from your phone today, when something did)
    const phone = chatObjects(state?.chat?.messages).some(m => m.via === 'phone');
    chatNewChatRows(() => done(() => {})).forEach((row, i) => { if ((i === 0 || phone) && match(i === 0 ? 'Your helper' : 'Your phone')) rows.push(row); });
    const found = chatPickTickets(query);
    if (found.rows.length) {
      const picks = [];
      for (const t of found.rows) {
        const row = h('button', {type:'button', className:'chat-contact', 'data-key':'pick-' + t.id}, chatText('strong', '', chatPlainTitle(t.title, t.key) || t.key),
          chatText('small', 'chat-muted', [t.key, chatStatusWord(t)].filter(Boolean).join(' · ')));
        row.addEventListener('click', () => done(() => { if (typeof tcSelect === 'function') tcSelect(t.id); else location.hash = '#chat/' + encodeURIComponent(t.id); }));
        picks.push(row);
      }
      rows.push(group('A ticket', 'tickets', picks));
      if (found.more) rows.push(chatText('p', 'chat-muted', found.more + (found.more === 1 ? ' more ticket' : ' more tickets') + '. Search to find one.'));
    }
    const contacts = (chatDm.loaded ? chatDm.contacts : []).filter(c => !c.gone && match(c.name)), places = [];
    for (const c of contacts) {
      const can = c.can || {}, allowed = can.chat || can.tasks || can.files;
      const row = h('button', {type:'button', className:'chat-contact', 'data-key':'pick-' + c.ws, disabled:!allowed}, chatText('strong', '', c.name),
        h('span', {className:'chat-member-chips'},
          can.chat ? chatText('small', 'chat-member-chip', can.files ? 'Can read and send messages and files' : 'Can read and send messages') : null,
          can.files && !can.chat ? chatText('small', 'chat-member-chip', 'Files') : null,
          can.tasks ? chatText('small', 'chat-member-chip', 'Give tasks') : null,
          !allowed ? chatText('small', 'chat-member-chip', 'No access') : null));
      row.addEventListener('click', () => done(() => chatDmSelect(c.ws)));
      places.push(row);
    }
    if (places.length) rows.push(group('A workspace', 'workspaces', places));
    if (!chatDm.loaded) {
      if (chatDm.error && !chatDm.loading) {
        const retry = h('button', {type:'button', className:'chat-button'}, 'Try again');
        retry.addEventListener('click', () => { chatDm.error = false; paint(); chatDmLoad(true); });
        rows.push(chatText('p', 'chat-muted', 'Could not load the workspaces.'), retry);
      } else rows.push(chatSkeleton());
    }
    if (query && !found.rows.length && !places.length && !rows.length) rows.push(chatText('p', 'chat-muted', 'Nothing matches. Try another word.'));
    body.replaceChildren(...rows);
  };
  search.addEventListener('input', () => { query = String(search.value || '').trim().toLowerCase(); paint(); });
  chatDm.picker = paint; paint();
  d.addEventListener('close', () => { if (chatDm.picker === paint) chatDm.picker = null; });
  d.append(h('label', {className:'field', 'data-key':'new-chat-who'}, 'Who do you want to talk to?', search), body, actions); window.orch.open(d);
}
function chatDmSelect(ws) {
  if (!chatDmId(ws)) return;
  chatUi.open = ws; chatUi.listOpen = false; chatUi.sheet = null;
  location.hash = '#chat/' + ws; render(); chatDmLoad();
  chatFocus('[data-key="chat-title"]'); chatDmMarkRead(ws);
}
// Who wrote a line of a workspace conversation (O-26): you, the other workspace, this workspace's helper, or this
// workspace when an older line of the sent log does not say who. ORCH-6586: a text another person of this workspace
// wrote says their name.
function chatDmWho(m, title) {
  const H = window.DashHelpers, wrote = m.by === 'you' && typeof m.who === 'string' && H?.historyWho && !snapshot ? clean(H.historyWho(m.who, state?.me, state)) : '';
  if (m.by === 'you' || m.by === 'person') return {mine:true, name:wrote && wrote !== clean(state?.me) ? wrote : 'You', helper:false};  // signed in under an own name: me is that name
  if (m.by === 'helper') return {mine:true, name:CHAT_HELPER, helper:true};
  if (m.by === 'workspace') return {mine:true, name:chatWorkspace(), helper:true};
  // ORCH-2458: their text says who wrote it (wrote: person | helper); a person's long text stays as written.
  // An older sender says nothing: then it is folded like a helper's, as before.
  return {mine:false, name:clean(title), helper:m.wrote !== 'person'};
}
// One line of the conversation: words (a long helper text as a short entry, O-19), a file, or a handed-over task, and
// under it what orch knows: not sent, sending, where it went, or that it waits.
// ORCH-3017: Answered links to their reply; their reply says which of your messages it answers.
const chatDmMid = id => /^m_[a-z0-9]{16}$/.test(String(id || '')) ? id : '';
function chatDmAnswerLink(ws, m) {
  const id = chatDmMid(m.answer);
  return id ? h('a', {className:'chat-answer-link', href:'#chat/' + ws + '/' + id, 'data-key':'message-' + m.id + '-answer'}, 'See the answer') : null;
}
function chatDmAnswers(ws, m, byId) {
  const id = chatDmMid(m.reply_to), ours = id ? byId?.get(id) : null;
  if (!ours || !['you', 'person', 'helper', 'workspace'].includes(ours.by)) return null;
  const words = chatPreview(ours.text || ours.file?.name || ours.task?.title || '');
  return h('p', {className:'msg-state chat-answers', 'data-key':'message-' + m.id + '-answers'},
    h('a', {href:'#chat/' + ws + '/' + (ours.relay_id || ours.id)}, 'Answers your message' + (words ? ': ' + clean(words.length > 60 ? words.slice(0, 59) + '…' : words) : '')));
}
// ORCH-5126: a file the other workspace sent is a link that saves it with one click. It was a plain span that looked
// like a link and did nothing, and the page named no other way to the file. Always a download (data from outside).
// A file sent from here stays a label: it is the person's own file, in their own folder.
function chatDmFile(m, mine) {
  const label = clean(m.file.name) + (m.file.size ? ' · ' + clean(m.file.size) : '');
  if (mine || snapshot || !/^m_[a-z0-9]{10,64}$/.test(String(m.id || ''))) return chatText('span', 'chat-file-chip', label);
  return h('a', {className:'chat-file-chip', href:'/api/chat/file/' + m.id, download:String(m.file.name || 'file'), 'data-key':'message-' + m.id + '-file',
    'aria-label':'Save the file ' + clean(m.file.name)}, label);
}
function chatDmLine(m, prev, c, title, last, byId) {
  const who = chatDmWho(m, title), before = prev ? chatDmWho(prev, title) : null, at = m.shown_at || m.at, key = 'message-' + m.id;
  const grouped = before && before.name === who.name && Math.abs((Date.parse(at) || 0) - (Date.parse(prev.shown_at || prev.at) || 0)) < CHAT_GROUP_MS;
  const typed = m.by === 'you', status = m.status && typeof m.status.label === 'string' ? m.status : null, warn = status?.tone === 'warn';
  // ORCH-5122: a warning under a message can be a sentence ("Not sent: <why>"): it wraps beside its dot, not under it.
  const state = typed && m.state === 'failed' ? h('p', {className:'msg-state failed chat-delivery'}, c?.gone ? 'Not sent.' : m.error ? 'Not sent: ' + clean(m.error) : 'Not sent. Check the connection.', c?.gone ? null : chatButton('Try again', 'retry-send', {className:'btn outline sm', 'data-id':m.id}))
    : typed && m.state !== 'delivered' && !(warn && status.label === 'Not sent yet') ? h('p', {className:'msg-state chat-delivery'}, 'Sending…')
    : who.mine && status && !m.task && (warn || last || !['Sent', 'Delivered'].includes(status.label)) ? h('p', {className:'msg-state chat-delivery' + (warn ? ' saved' : '')}, warn ? h('span', {className:'grow'}, clean(status.label)) : clean(status.label),
      status.label === 'Answered' ? fragment(' · ', chatDmAnswerLink(chatUi.open, m)) : null)
    : typed && last ? h('p', {className:'msg-state chat-delivery'}, 'Delivered') : null;
  // ORCH-3471: a text from the other workspace that orch sorted shows the Sorted for you line with Move in place of 'Picked up'
  const sorted = !who.mine && m.sorted ? chatSorted(m, snapshot) : null;
  const note = !who.mine && m.note && !(sorted && /^Picked up/.test(m.note)) && (last || !/^Picked up/.test(m.note)) ? chatText('p', 'msg-state', m.note) : null;
  const task = m.task ? h('div', {className:'banner', 'data-key':key + '-task'}, h('div', {className:'grow'}, h('div', {className:'stack-sm'},
      chatText('span', 'eyebrow', who.mine ? 'Task you handed over' + (m.task.from ? ' · from ticket ' + clean(m.task.from) : '') : 'Task from ' + clean(title)),
      chatText('strong', '', m.task.title), m.task.note ? chatText('p', '', m.task.note) : null)),
    status && (warn || status.label !== 'Sent') ? chatText('span', warn ? 'badge needs' : 'badge', status.label) : null) : null;
  return h('article', {className:'thread-line chat-message' + (who.mine ? ' chat-out' : '') + (grouped ? ' cont' : ''), 'data-key':key},
    who.mine ? chatAvatar(who.helper ? 'Helper' : who.name, who.helper) : chatAvatar(c || title),
    h('div', {className:'thread-line-body'}, grouped ? null : h('div', {className:'thread-line-head'}, who.name, chatText('span', 'meta', at ? time(at) : '')),
      typeof m.text === 'string' && m.text ? chatBody(m.text, {helper:who.helper, who:who.name, when:at ? time(at) : '', key, cut:m.cut, status:who.mine ? status : null, note:m.note, detail:m.detail}) : null,
      m.file ? chatDmFile(m, who.mine) : null,
      task, state, note, sorted, who.mine ? null : chatDmAnswers(chatUi.open, m, byId)));
}
// One id map per render (a line looks up the message a reply answers); both our own id and the relay's id find it.
let chatDmIndex = {list:null, map:null};
function chatDmById(list) {
  if (chatDmIndex.list === list) return chatDmIndex.map;
  const map = new Map();
  for (const x of list) { if (x?.id) map.set(x.id, x); if (x?.relay_id) map.set(x.relay_id, x); }
  chatDmIndex = {list, map};
  return map;
}
function chatDmThread() {
  const ws = chatUi.open, c = chatDmContact(ws), title = c?.name || chatDmNames.get(ws) || 'Workspace', messages = chatDmMessages(ws);
  return h('div', {className:'chat-main', 'data-key':'dm-' + ws},
    h('header', {className:'chat-thread-head'}, h('div', {className:'chat-head-top'}, chatButton('‹ Chat', 'back', {className:'chat-button chat-back'}), chatAvatar(c || title),
      // The name once; under it ONE line about the workspace (its description, then small tags). No repeated name.
      h('div', {className:'chat-head-text'}, h('h2', {'data-key':'chat-title', tabindex:'-1'}, clean(title)),
        c?.description ? chatText('p', 'chat-muted chat-head-meta chat-desc', clean(c.description)) : null,
        array(c?.tags).length ? h('p', {className:'chat-member-chips chat-tags'}, array(c.tags).slice(0, 6).map(t => chatText('small', 'chat-member-chip', clean(t)))) : null))),
    chatDm.error ? chatButton('Could not load messages · Try again', 'retry-dm') : null,
    h('div', {className:'chat-log', 'data-key':'log-' + ws, role:'log', 'aria-live':'polite'}, !c && !messages.length && !chatDm.error ?
      (chatDm.loaded ? chatEmpty('You cannot write to this workspace', 'Go back to your chats and pick one from the list.') : chatSkeleton()) : null,
      c && !messages.length && !chatDm.error && chatDm.threads.has(ws) ? chatText('p', 'chat-empty', c.can?.chat ? 'No messages yet. Write the first one below.' : 'No messages yet.') : null,
      messages.map((m, i, all) => chatDmLine(m, messages[i - 1], c, title, i === messages.length - 1, chatDmById(all)))),
    !snapshot && c?.can?.chat ? h('div', {className:'chat-composer-area', 'data-key':'composer-' + ws}, chatBox(ws, {label:'Message ' + title, attach:false, max:2000})) : null,
    // ORCH-5123: the pair was taken away: the conversation stays, one sentence says why nobody writes here
    c?.gone ? h('div', {className:'chat-composer-area', 'data-key':'gone-' + ws}, chatText('p', 'chat-muted', 'Nobody can write here now, because this workspace is no longer in your list: your admin chooses who you can write to.')) : null);
}
const chatPageWithoutDm = chatPage;
chatPage = function () {
  if (!chatDmId(chatUi.open)) return chatPageWithoutDm();
  const page = h('section', {className:'chat-page chat-frame' + (chatUi.listOpen ? ' chat-list-open' : ' chat-thread-open'), 'data-key':'chat-page'}, chatList(), chatDmThread());
  page.addEventListener('click', chatClick); page.addEventListener('input', chatInput); page.addEventListener('keydown', chatKeydown);
  page.addEventListener('submit', e => { e.preventDefault(); chatSend(); });
  return fragment(page);
};
const chatClickWithoutDm = chatClick;
chatClick = async function (event) {
  const control = event.target.closest('[data-chat-action]');
  if (!control || control.disabled) return;
  const action = control.dataset.chatAction;
  if (action === 'contacts') { chatDmContacts(); return chatDmLoad(true); }
  if (action === 'select-dm') return chatDmSelect(control.dataset.id);
  if (action === 'retry-dm') { chatDm.error = false; return chatDmLoad(true); }
  if (action === 'retry-send') {
    const message = chatDmMessages(chatUi.open).find(m => m.id === control.dataset.id);
    if (message?.state === 'failed') return chatDmSend(message.text, message.id);
    return;
  }
  if (action === 'select' || action === 'history') {
    // Update the hash without a second selection event that could discard the chosen group.
    history.replaceState(null, '', '#chat');
  }
  return chatClickWithoutDm(event);
};
const chatSendWithoutDm = chatSend;
chatSend = async function () {
  if (!chatDmId(chatUi.open)) return chatSendWithoutDm();
  const text = (chatUi.drafts[chatUi.open] || '').trim();
  // ORCH-6537: the box emptied at Send. A text that is not taken (another one is still going out: Try again, or a chat
  // you left and came back to) goes back into it; it was dropped and the box said nothing.
  if (chatUi.sending.has(chatUi.open)) return {ok:false, text:'Still sending the last message. Send this one in a moment.'};
  if (text && await chatDmSend(text) === false) return {ok:false, text:''};
  return {ok:true, text:''};
};
function chatDmClientId() {
  const alphabet = 'abcdefghijklmnopqrstuvwxyz0123456789';
  let id = 'm_';
  while (id.length < 18) {
    for (const byte of crypto.getRandomValues(new Uint8Array(24))) {
      if (byte < 252 && id.length < 18) id += alphabet[byte % 36];
    }
  }
  return id;
}
// orch keeps a text on this computer before it goes out; while the relay is away the tries go on for seconds. Resolves once
// the thread lists the text: from then on nothing can get lost and the box is free for the next one.
async function chatDmKept(ws, id, over) {
  for (;;) {
    await new Promise(done => setTimeout(done, CHAT_DM_KEPT));
    if (over()) return;
    try {
      const r = await fetch('/api/chat/thread/' + ws);
      if (r.ok && chatObjects((await r.json()).messages).some(m => m.id === id)) return;
    } catch { /* asked again */ }
  }
}
async function chatDmSend(text, retryId) {
  const ws = chatUi.open;
  if (snapshot || !chatDmContact(ws)?.can?.chat || chatUi.sending.has(ws) || !text || text.length > 2000) return false;
  const pending = chatDm.pending.get(ws) || [];
  const stored = chatObjects(chatDm.threads.get(ws)?.messages).find(m => m.id === retryId);
  const previous = !stored && pending.find(m => m.id === retryId);
  const entry = previous || {id:chatDmClientId(), by:'you', text, state:'sending', ...(stored ? {retry:retryId} : {})};
  entry.state = 'sending';
  if (!previous) pending.push(entry);
  chatDm.pending.set(ws, pending);
  if (stored) {
    const saved = chatDm.threads.get(ws);
    saved.messages = saved.messages.filter(m => m.id !== retryId);
  }
  if (!retryId) {
    chatUi.drafts[ws] = '';
    const field = document.querySelector('.chat-page .chat-draft');
    if (field) { field.value = ''; field.style.height = ''; }
  }
  chatUi.sending.add(ws); render();
  let over = false, held = true;
  const free = () => { if (held) { held = false; chatUi.sending.delete(ws); render(); } };  // once: a next text holds the box itself
  const going = chatDmGoing(ws, entry, text, () => { over = true; free(); });
  await Promise.race([going, chatDmKept(ws, entry.id, () => over)]);
  free();
}
async function chatDmGoing(ws, entry, text, ended) {
  let accepted = false;
  try {
    // press:false (ORCH-6737): the line under the text says Sending / Not sent yet, so Send is not kept busy meanwhile
    const result = await window.orchAct('chat.send_ws', {workspace:ws, text, client_id:entry.id, ...(entry.retry ? {retry:entry.retry} : {})}, {press:false});
    const saved = result?.state?.chat_dm_result;
    if (result?.ok && saved?.id) { Object.assign(entry, saved); accepted = true; }
  } catch { /* Reconcile a possibly stored send before reporting failure. */ }
  finally {
    // Accepted: show "Delivered" now and refresh in the background. Unknown: read the thread first (it may be stored).
    if (!accepted) { await chatDmLoad(true); entry.state = 'failed'; }
    ended(); render();
    if (accepted) chatDmLoad(true);
  }
}

