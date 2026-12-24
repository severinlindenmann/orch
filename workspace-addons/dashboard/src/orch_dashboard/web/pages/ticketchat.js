'use strict';
// Ticket chats on the Chats page (team chat step 1, ORCH-1168; draft picked in ORCH-1098). Every ticket with chat
// lines or an open question is a row under "Ticket chats" (state.ticket_chats, `orch chat list`, newest first, with
// this dashboard's unread count). Opening one shows the ticket's chat lines (its history lines with in_chat), its
// questions as cards to answer in place, a box to write to its helper, and the ticket beside the chat: what was
// asked, Done when, its sub-tickets or tasks, and Decided (the answered questions). One thread per ticket, keyed by
// the ticket id; no second store. Built on chat.js the same way the workspace chats are (wrapping its functions).
const tcId = id => typeof id === 'string' && /^t_[a-z0-9]{6,16}$/.test(id);
const tcRows = () => chatObjects(state?.ticket_chats).filter(r => tcId(r.id));
// Opened on this page: {ticket id: its newest line then}. Its unread count stays hidden until the next full build has
// the read mark, and only while nothing newer came in (a newer line counts again).
const tcReadNow = new Map();
function tcUnread(r) {
  if (chatUi.open === r.id) return 0;
  const seen = tcReadNow.get(r.id);
  if (seen !== undefined && (!chatCount(r.unread) || r.last_at !== seen)) tcReadNow.delete(r.id);
  return tcReadNow.has(r.id) ? 0 : chatCount(r.unread);
}
const tcOpen = () => tcId(chatUi.open) ? ticketOf(chatUi.open) : null;
// The address of a ticket's chat (the ticket page's Open chat links here).
const tcHash = id => '#chat/' + encodeURIComponent(String(id || ''));

// Today's time as "14:19", an older one as its day, with a time inside a thread (the list stays one short word).
const tcToday = at => at && chatLocalDay(new Date(at)) === chatLocalDay(new Date(state?.now || Date.now()));
const tcWhen = (at, inThread = false) => !at ? '' : tcToday(at) && window.UI?.clock ? window.UI.clock(at) : inThread ? time(at) : date(at);
function tcRowStatus(r) {
  const t = ticketOf(r.id);
  return t ? statusWord(shown(t)) : clean(r.status || '');
}
function tcRow(r) {
  // the writer's own short line when the last message has one (as on the phone's list), else its first line
  const unread = tcUnread(r), last = clean(r.last?.summary || '') || chatPreview(tcPlain(r.last?.text));
  return h('button', {type:'button', className:'chat-list-row', 'data-chat-action':'select-ticket', 'data-id':r.id, 'data-key':'row-' + r.id,
    'aria-current':chatUi.open === r.id ? 'true' : null},
    h('span', {className:'chat-row-text'}, chatText('strong', '', r.title || r.key),
      // approved draft A (ORCH-2538): the key and where it stands, then the last message, as on the phone
      h('small', {className:'chat-row-preview'}, r.key ? r.key + ' · ' : '',
        chatText('span', r.open_questions ? 'chat-needs-you' : '', r.open_questions ? 'Waiting for your answer' : tcRowStatus(r))),
      last ? chatText('small', 'chat-row-preview', last) : null),
    h('span', {className:'chat-row-time'}, tcWhen(r.last_at), unread ? h('span', {className:'count', 'aria-label':unread + ' unread'}, unread) : null));
}
// The list (ORCH-3018): the ticket chats join chat.js's one list, mixed with the other chats by their last message.
// A Done or Won't do ticket's chat leaves the list by itself (ORCH-3444): it still opens from its ticket (Open chat),
// stays in the list while it is the open chat, and comes back while a search is typed.
const tcFinished = r => ['done', 'dropped'].includes(ticketOf(r.id)?.status || r.status);
const tcListed = r => !tcFinished(r) || chatUi.open === r.id || !!chatUi.search.trim();
const tcMoreWithoutTickets = chatMoreRows;
// ORCH-5723: the open chat always has its row. The list (`orch chat list`) holds no row for a ticket with no chat line
// and no open question: one opened from its ticket before anything was written, or whose only question was just
// answered in this chat. Its row is then made from the ticket and leaves again when another chat is opened.
function tcOpenRow() {
  const t = tcOpen();
  if (!t || tcRows().some(r => r.id === t.id)) return [];
  return [{id:t.id, key:t.key, title:t.title, status:t.status, last_at:t.updated_at || t.created_at || '', last:null, unread:0, open_questions:0}];
}
chatMoreRows = () => [...tcMoreWithoutTickets(), ...[...tcRows(), ...tcOpenRow()].filter(tcListed).map(r => ({at:Date.parse(r.last_at) || 0, row:tcRow(r)}))];
// An open ticket chat is the current row, not your helper (chat.js marks the helper when no workspace or group is open).
const tcListWithoutTickets = chatList;
chatList = function () {
  const aside = tcListWithoutTickets();
  if (tcId(chatUi.open)) aside.querySelectorAll('.chat-list-row.chat-pinned[aria-current]').forEach(row => row.removeAttribute('aria-current'));
  return aside;
};
const tcRichWithoutTickets = chatRich;
chatRich = () => tcRichWithoutTickets() || tcRows().length > 0 || tcId(chatUi.open);
const tcBadgeWithoutTickets = chatBadge;
chatBadge = function () {
  const own = tcBadgeWithoutTickets(), count = (own ? Number(own.textContent) || 0 : 0) + tcRows().filter(r => !tcFinished(r)).reduce((n, r) => n + tcUnread(r), 0);
  return count ? h('span', {className:'count', 'aria-label':count + ' unread'}, count) : null;
};

// One thread: chat lines and questions in time order. A question still open is a card to answer here; an answered
// one is the helper's line with the question, then the answer as a line of whoever answered (also under Decided).
function tcItems(t) {
  const lines = array(t.history).filter(e => e && e.in_chat === true && typeof e.text === 'string' && e.text.trim())
    .map((e, i) => ({kind:'line', at:e.at, key:e.id || 'h-' + i + '-' + (e.at || ''), e}));
  // a plain question, and the owner cards of another workspace's request or task (ORCH-2575 router; owner 30 Nov)
  const asks = array(t.questions).filter(q => q && typeof q.text === 'string' && (q.kind == null || ['plain', 'relay:request', 'relay:allow', 'relay:webhook-hold'].includes(q.kind)));
  const asked = asks.map(q => ({kind:'question', at:q.asked_at || t.updated_at, key:'q-' + q.id, q, e:{by:'helper', at:q.asked_at}}));
  const answers = asks.filter(q => q.answer != null && !q.taken_back)
    .map(q => ({kind:'answer', at:q.answered_at || q.asked_at || t.updated_at, key:'a-' + q.id, q, e:{by:q.answered_by, at:q.answered_at}}));
  // a question that no longer matters (taken back, the ticket moved on): one plain line, never an open card. A take-back
  // also writes "Taken back: <reason>" as the answer (ORCH-4616: that answer hid this line and kept the card)
  const gone = asks.filter(q => q.taken_back && typeof q.taken_back === 'object')
    .map(q => ({kind:'event', at:q.taken_back.at || q.asked_at || t.updated_at, key:'gone-' + q.id,
      text:'No longer needed: ' + clean(q.text) + (q.taken_back.reason ? ' · ' + clean(q.taken_back.reason) : '')}));
  return [...lines, ...asked.filter(x => !x.q.taken_back), ...answers, ...gone, ...tcMemberEvents(t)].sort((a, b) => (Date.parse(a.at) || 0) - (Date.parse(b.at) || 0));
}
// Who wrote a line: the person ("You", or the name typed on the dashboard, marked not signed in), else the helper.
// With other workspaces in the chat (team chat step 2) each line also names its workspace: a member's helper writes
// as "agent:<member name>" (chat_groups.py), every other helper line is this workspace's own helper.
function tcWho(e, g = null) {
  const person = /^human:/.test(String(e.by || '')), own = tcShared(g) ? chatWorkspace() : '';
  if (person) return {mine:true, name:'You', typed:clean(e.by_name || ''), ws:own};
  const label = name(e.by);
  if (/^(relay|phone|ph_)/.test(label)) return {mine:false, name:'Your phone', typed:'', ws:''};
  const member = g ? chatObjects(g.members).find(m => !m.host && clean(m.name) === label) : null;
  if (member) return {mine:false, name:tcHelperName(member.name), typed:'', ws:clean(member.name), member, helper:true};
  return {mine:false, name:own ? tcHelperName(own) : CHAT_HELPER, typed:'', ws:own, helper:true};
}
// One line of the thread (the master's .thread-line): avatar, name (with its workspace when other workspaces are in
// the chat) and time, then the text. A line within five minutes of one by the same writer drops its name row.
const TC_GROUP_MS = 5 * 60 * 1000;
function tcLineShell(item, previous, g, ...body) {
  const e = item.e, who = tcWho(e, g), prev = previous && previous.e ? tcWho(previous.e, g) : null;
  const near = previous && Math.abs((Date.parse(item.at) || 0) - (Date.parse(previous.at) || 0)) < TC_GROUP_MS;
  const grouped = prev && near && prev.mine === who.mine && prev.name === who.name && prev.typed === who.typed && previous.kind !== 'question' && previous.kind !== 'event' && item.kind !== 'answer';
  const label = who.mine ? (who.typed ? who.typed + ' (not signed in)' : 'You') : who.name;
  // draft A: a bubble; your own on the right without a name (a typed name still shows), others with their name
  const named = !grouped && (!who.mine || who.typed);
  return h('article', {className:'thread-line msg-row' + (who.mine ? ' mine' : '') + (grouped ? ' cont' : ''), 'data-key':'message-' + item.key, 'data-message-id':e.id || null, tabindex:'-1'},
    chatAvatar(who.mine ? (who.typed || 'You') : who.member || (who.name === CHAT_HELPER ? 'Helper' : who.name), !!who.helper),
    h('div', {className:'msg-bubble' + (item.kind === 'question' && body.some(b => b?.attrs?.['data-question'] || b?.dataset?.question) ? ' is-card' : '')},
      named ? h('div', {className:'thread-line-head msg-from', 'data-key':'who-' + item.key}, label, who.ws ? chatText('span', 'chat-ws-label meta', who.ws) : null) : null,
      ...body,
      chatText('span', 'msg-time', [e.via === 'phone' ? 'from your phone' : '', tcWhen(e.at, true)].filter(Boolean).join(' · '))));
}
function tcLine(item, previous, g = null, t = null) {
  // O-19 (owner, 28 Nov; chat.js chatBody): a helper's long line is a short entry with Open message, a person's stays as written
  const who = tcWho(item.e, g), media = t ? tcMedia(t, item.e, who) : null, text = media ? media.text : tcPlain(item.e.text);
  return tcLineShell(item, previous, g,
    text.trim() ? chatBody(text, {helper:!!who.helper, summary:item.e.summary, who:who.name, when:tcWhen(item.e.at, true), key:'message-' + item.key}) : null,
    media?.items.length ? window.UI.msgMedia(media.items, {scope:true}) : null);
}
// ---- Pictures and files in a message (ORCH-3603; the owner picked draft A on ORCH-3413): what the phone sent, what
// you added here and the ticket files the helper names show in the bubble through the kit's UI.msgMedia; a picture
// opens large among all pictures of the chat (one click handler below). Only files in this ticket's own folders.
const TC_PICTURE = /\.(png|jpe?g|gif|webp)$/i;
const tcFileLists = new Map();  // ticket id -> {stamp, data:{files, phone} | null, retry}: names and sizes, read once per change
function tcFileList(t) {
  const stamp = String(t.updated_at || '') + '|' + array(t.history).length, had = tcFileLists.get(t.id);
  // a read that failed is tried again after a while, never on every repaint
  if (!had || had.stamp !== stamp || (had.retry && Date.now() > had.retry)) {
    const entry = {stamp, data:had?.data || null, retry:0};
    tcFileLists.set(t.id, entry);
    if (tcFileLists.size > 50) tcFileLists.delete(tcFileLists.keys().next().value);
    if (typeof fetch === 'function') fetch('/api/artifacts/' + encodeURIComponent(t.id), {cache:'no-store', credentials:'same-origin'})
      .then(r => r.ok ? r.json() : null).catch(() => null).then(d => {
        if (tcFileLists.get(t.id) !== entry) return;
        if (!d) { entry.retry = Date.now() + 30000; return; }
        const same = JSON.stringify(entry.data) === JSON.stringify(d);
        entry.data = d;
        if (!same) render();
      });
  }
  return had?.data || null;
}
const tcSafeName = n => typeof n === 'string' && n.length > 0 && n.length <= 240 && !n.includes('/') && !n.includes('\\') && n !== '.' && n !== '..';
// The files of one folder the list knows (files: what a phone sent; artifacts: added here), or null when orch could not
// list them (then nothing counts as gone).
const tcKnown = (list, kind) => !list || (kind === 'artifacts' && list.available === false) ? null : array(kind === 'files' ? list.phone : list.files).filter(f => f && typeof f.name === 'string');
// One file of the ticket as UI.msgMedia shows it.
function tcMediaItem(t, kind, name, list) {
  const known = tcKnown(list, kind), row = known?.find(f => f.name === name);
  const gone = !!known && !row, picture = TC_PICTURE.test(name) && !gone;  // a file no longer there is its name only
  return {name, picture, src:picture ? fileUrl(t.id, kind, name, false, row?.mtime ? row : null) : '', href:gone ? '' : fileUrl(t.id, kind, name, true), size:row?.size};
}
// The names in "a.png, b, c.pdf": the known names first (a name may hold ", "), else split at ", ".
function tcNames(joined, known) {
  const names = [], byLength = array(known).map(f => f.name).sort((x, y) => y.length - x.length);
  let rest = joined;
  while (rest) {
    const hit = byLength.find(n => rest === n || rest.startsWith(n + ', '));
    const name = hit || rest.split(', ')[0];
    names.push(name);
    rest = rest.slice(name.length + 2);
  }
  return names;
}
// The words of a phone part that is not a file (helpers.js phoneParts), as one plain line under the person's words.
function tcPhoneWords(x) {
  if (x.type === 'voice') return x.transcript ? '“' + x.transcript + '”' : 'Voice message (nothing could be understood)';
  if (x.type === 'location') return 'Location' + (x.label ? ': ' + x.label : '') + ' ' + x.url;
  if (x.type === 'feedback') return (x.approve ? '👍 Looks good on ' : 'Changes wanted on ') + x.title;
  if (x.type === 'pin') return x.n + '. ' + (x.where ? x.where + (x.said ? ': ' : '') : '') + x.said;
  return x.text || '';
}
const TC_ADDED = /(^|\n\n)I added (?:a file|\d+ files) to this ticket: ([^\n]+?)\.( The voice note came without written words\.)? Read (?:it|them) (?:first|and carry on)\.$/;
// {text, items} for one chat line, or null when it names no file: the text without the file lines it replaces.
// The ticket's file list is read only for a line that may name a file.
function tcMedia(t, e, who) {
  if (snapshot || !window.UI?.msgMedia || !/^t_[a-z0-9]{6,16}$/.test(String(t?.id))) return null;
  const text = tcPlain(e.text), folder = '.orch/tickets/' + t.id + '/';
  if (who.name === 'Your phone' || e.via === 'phone') {  // From <phone>: words, then Photo: / File: lines (relay _describe)
    const p = window.DashHelpers.phoneParts(text, t.id);
    if (!p || !p.parts.some(x => x.type === 'photo' || x.type === 'file' || x.type === 'sound')) return null;
    const list = tcFileList(t);
    const items = p.parts.filter(x => ['photo', 'file', 'sound'].includes(x.type) && tcSafeName(x.name)).map(x => tcMediaItem(t, 'files', x.name, list));
    const words = [p.text, ...p.parts.filter(x => !['photo', 'file', 'sound'].includes(x.type)).map(tcPhoneWords)].filter(Boolean);
    return {text:words.join('\n'), items};
  }
  if (who.mine) {  // the dashboard's own line naming the files it added (ticket.js ticketTalkText)
    const m = TC_ADDED.exec(text);
    if (!m) return null;
    const list = tcFileList(t), names = tcNames(m[2], tcKnown(list, 'artifacts'));
    if (!names.every(tcSafeName)) return null;
    return {text:text.slice(0, m.index).trim() + (m[3] ? '\n' + m[3].trim() : ''), items:names.map(n => tcMediaItem(t, 'artifacts', n, list))};
  }
  // the helper names a file of this ticket: the words stay, each file it names is shown under them once it is known
  // to be there (names are matched whole against the list, so a name with a space or in bold counts too)
  if (!text.includes(folder)) return null;
  const list = tcFileList(t), found = [];
  for (const kind of ['files', 'artifacts']) {
    for (const f of tcKnown(list, kind) || []) {
      const at = text.indexOf(folder + kind + '/' + f.name);
      const tail = text.slice(at + folder.length + kind.length + 1 + f.name.length).slice(0, 2);  // "plan" is not "plan.pdf"
      if (at >= 0 && tcSafeName(f.name) && !/^[\w-]|^\.\w/.test(tail)) found.push({at, kind, name:f.name});
    }
  }
  found.sort((a, b) => a.at - b.at);
  // draft A: the words name the file plainly; the row under them opens it
  const said = found.reduce((s, x) => s.split(folder + x.kind + '/' + x.name).join(x.name), text);
  return found.length ? {text:said, items:found.map(x => tcMediaItem(t, x.kind, x.name, list))} : null;
}
// Every picture and file shown in the chat's messages, in order, for Chat info's Media and Files (draft A).
function tcChatMedia(t) {
  const g = tcGroupOf(t), seen = new Set(), out = [];
  for (const item of tcItems(t)) {
    if (item.kind !== 'line') continue;
    for (const x of tcMedia(t, item.e, tcWho(item.e, g))?.items || []) {
      const key = x.href || x.src || 'name:' + x.name;
      if (!seen.has(key)) { seen.add(key); out.push(x); }
    }
  }
  return out;
}
// A picture in a chat opens large among every picture of that chat, in order (kit UI.msgMediaOpen).
if (typeof document === 'object') document.addEventListener?.('click', event => {
  const b = event.target?.closest?.('.msg-pic');
  const scope = b?.closest?.('.chat-log, .review-panel-log, [data-key="ticket-chat-shared"]');
  if (!scope || !window.UI?.msgMediaOpen) return;
  event.preventDefault();
  window.UI.msgMediaOpen(b, scope);
});
function tcQuestion(t, item, previous, g = null) {
  const q = item.q;
  if (q.answer != null || snapshot) return tcLineShell(item, previous, g, chatText('div', 'thread-line-text', q.text));
  // the kit's question card, mounted by the page after drawing (app.js mounts every [data-question] host); a
  // device's answer the relay settled before this workspace checked it says so (message-standard.md §12.4)
  return tcLineShell(item, previous, g, h('div', {'data-key':'question-' + q.id, 'data-question':q.id, 'data-ticket':t.id}),
    q.settled_label ? chatText('p', 'meta', String(q.settled_label)) : null);
}
// Where a question was answered (message-standard.md §6.2): the same words on the phone and here.
function tcAnsweredWhere(q) {
  const via = String(q?.via || '');
  return via === 'phone' ? 'Answered on ' + (q.device ? clean(q.device) : 'the phone') : via === 'relay' ? 'Answered in another workspace' : 'Answered in the workspace';
}
function tcAnswer(item, previous, g = null) {
  const q = item.q;
  return tcLineShell(item, previous, g, chatText('div', 'thread-line-text', q.answer),
    chatText('p', 'meta', tcAnsweredWhere(q) + ' · ' + clean(q.text)));
}
function tcHeader(t) {
  const g = tcGroupOf(t), others = tcOthers(g).length;
  const who = !others ? 'You and your helper' : others === 1 ? 'You and one other workspace' : 'You and ' + others + ' other workspaces';
  const waiting = tcStatusWord(t) === 'Waiting for your answer';
  // draft A: one line of title, the key and who is in it under it, where it stands on the right; small icon buttons
  return h('header', {className:'chat-thread-head', 'data-key':'thread-head'},
    h('div', {className:'chat-head-top'}, chatButton('‹ Chats', 'back', {className:'chat-button chat-back'}),
      h('span', {className:'avatar chat-avatar chat-ticket-pic', 'aria-hidden':'true'}, iconEl('ticket')),
      h('div', {className:'chat-head-text'}, h('h2', {'data-key':'chat-title', tabindex:'-1', title:clean(t.title)}, clean(t.title)),
        chatText('p', 'chat-head-meta', [t.key || '', who].filter(Boolean).join(' · '))),
      chatText('span', 'status-word' + (waiting ? ' warn' : ''), tcStatusWord(t)),
      tcCanAdd(t) ? h('button', {type:'button', className:'btn ghost icon sm', 'data-chat-action':'ticket-add', 'data-key':'ticket-chat-add', 'aria-label':'Add a workspace to this chat', title:'Add a workspace to this chat', 'aria-haspopup':'dialog'}, iconEl('plus')) : null,
      h('a', {className:'btn ghost icon sm', href:href(t.id), 'data-key':'ticket-chat-open-ticket', 'aria-label':'Open the ticket', title:'Open the ticket'}, iconEl('external'))));
}
function tcComposer(t) {
  if (snapshot) return chatText('p', 'chat-readonly', 'This is a shared copy.');
  if (['done', 'dropped'].includes(t.status)) return chatText('div', 'chat-archive-banner', 'This ticket is closed · you can read, not reply');
  const shared = tcShared(tcGroupOf(t));
  // the one message box (option A); into a group no files (they go through the ticket page)
  const names = shared ? tcOthers(tcGroupOf(t)).map(m => '@' + clean(m.name)).filter(n => n.length > 1) : [];
  return h('div', {className:'chat-composer-area', 'data-key':'composer-' + t.id},
    typeof serverSigninNotices === 'function' ? serverSigninNotices(t, {chat:true}) : null,
    // draft A: one row (Attach, the words, Send), not a tall box
    chatBox(t.id, {label:shared ? 'Message everyone in this chat' : 'Message your helper about this ticket', attach:!shared, max:2000, layout:'row'}),
    names.length ? chatText('p', 'meta', 'Type ' + names.join(' or ') + ' to ask that workspace\'s helper.') : null);
}
function tcThread(t) {
  const items = tcItems(t), g = tcGroupOf(t);
  return h('div', {className:'chat-main', 'data-key':'ticket-chat-' + t.id}, tcHeader(t),
    h('div', {className:'chat-log', 'data-key':'log-' + t.id, role:'log', 'aria-live':'polite', 'aria-label':'Ticket chat'},
      items.length ? items.map((item, i) => fragment(item.at && (!items[i - 1]?.at || chatDayWord(items[i - 1].at) !== chatDayWord(item.at)) ? chatDayLine(chatDayWord(item.at), item.key) : null, item.kind === 'line' ? tcLine(item, items[i - 1], g, t) : item.kind === 'answer' ? tcAnswer(item, items[i - 1], g) : item.kind === 'event' ? chatText('div', 'chat-system sys-line', item.text) : tcQuestion(t, item, items[i - 1], g)))
        : chatText('p', 'chat-empty', 'No messages yet. Write to your helper below.')),
    typeof browsePeekHost === 'function' ? browsePeekHost(t.id, 'chat') : null,  // the helper's browser, small and live (ORCH-1494)
    tcComposer(t));
}

// Chat info (approved draft A, ORCH-2538; message-standard.md §9): the chat's title and state, its media, files and
// links, who is in it, who may do what here (each Always with Take back), money always asks, the one private-link
// sentence; then the ticket's Done when, tasks and decisions lower down.
const TC_MEDIA = new Set(['picture', 'video', 'audio']);
function tcSharedItems(t) {
  const items = typeof resultsItems === 'function' ? resultsItems(t, null).filter(it => it.type !== 'text') : [];
  return {media:items.filter(it => TC_MEDIA.has(it.type)), files:items.filter(it => !TC_MEDIA.has(it.type) && it.type !== 'link' && it.type !== 'pr'),
    links:items.filter(it => it.type === 'link' || it.type === 'pr')};
}
function tcSharedBlock(t) {
  const groups = tcSharedItems(t), chat = tcChatMedia(t);
  const pics = chat.filter(x => x.picture && x.src), files = chat.filter(x => !(x.picture && x.src) && x.href);
  const total = groups.media.length + groups.files.length + groups.links.length + pics.length + files.length;
  const tab = ['media', 'files', 'links'].includes(chatUi.infoTab) ? chatUi.infoTab : 'media';
  const words = {media:['Media', 'No media in this chat yet.'], files:['Files', 'No files in this chat yet.'], links:['Links', 'No links in this chat yet.']};
  const list = groups[tab], fromChat = tab === 'media' && pics.length ? window.UI.msgMedia(pics, {scope:true, grid:true})
    : tab === 'files' && files.length ? window.UI.msgMedia(files, {scope:true}) : null;
  if (fromChat) fromChat.dataset.key = 'shared-chat-' + tab;
  return h('section', {'data-key':'ticket-chat-shared'}, h('h3', {className:'info-label'}, 'Media, links and files · ' + total),
    h('div', {className:'segmented info-tabs', role:'group', 'aria-label':'Media, links and files'}, ['media', 'files', 'links'].map(k =>
      h('button', {type:'button', className:'btn sm', 'aria-pressed':String(k === tab), 'data-chat-action':'info-tab', 'data-tab':k, 'data-key':'info-tab-' + k}, words[k][0]))),
    list.length ? h('div', {className:'info-card'}, list.slice(0, 12).map(it => h(it.plain ? 'div' : 'a', {className:'info-row', href:it.plain ? null : it.href || it.download || href(t.id),
      target:/^https?:/i.test(it.href || '') ? '_blank' : null, rel:/^https?:/i.test(it.href || '') ? 'noopener noreferrer' : null, 'data-key':'shared-' + it.key},
      h('span', {className:'info-tile', 'aria-hidden':'true'}, iconEl(it.type === 'link' || it.type === 'pr' ? 'link' : it.type === 'picture' ? 'image' : 'file')),
      h('span', {className:'grow'}, clean(it.title || it.name), it.meta ? chatText('span', 'meta', it.meta) : null))))
      : fromChat ? null : chatText('p', 'meta', words[tab][1]), fromChat);
}
// Who may do what here: per other workspace in the chat, what it may do without asking. An Always shows who gave it
// and when, with Take back (a signed-in person's own click); everything else asks first. Money never has an Always.
function tcMembersWs(t) {
  const g = tcGroupOf(t), seen = new Map();
  tcOthers(g).forEach(m => seen.set(m.ws, {ws:m.ws, name:clean(m.name)}));
  const from = t?.ext?.relay?.from;
  if (typeof from === 'string' && /^ws_[a-z0-9]{10}$/.test(from) && !seen.has(from)) {
    const c = chatDm.contacts.find(x => x?.ws === from);
    seen.set(from, {ws:from, name:clean(c?.name) || 'A workspace'});
  }
  return [...seen.values()];
}
// update_orch (ORCH-3016, ORCH-3020): this workspace's own rule for update requests; it is on the same Always list
const TC_ACTION_WORDS = {open_chat:'open a chat', make_ticket:'open new requests', start_ticket:'start tickets', update_orch:'have orch updated'};
// who gave an Always and when; with several givers each Always gets its own line, named by what it allows
function tcGivenLines(always) {
  const line = (a, lead) => [lead, a.created_by ? 'given by ' + name(a.created_by) : '', a.created_at ? date(a.created_at) : ''].filter(Boolean).join(' · ');
  if (new Set(always.map(a => String(a.created_by || ''))).size < 2) return always.length ? [line(always[0], 'Always')] : [];
  return always.map(a => line(a, 'Always, ' + TC_ACTION_WORDS[a.action]));
}
function tcRights(t) {
  const rows = tcMembersWs(t).map(m => {
    const contact = chatDm.contacts.find(c => c?.ws === m.ws), always = chatObjects(contact?.always).filter(a => TC_ACTION_WORDS[a.action]);
    // the Always list (ORCH-2536): each live Always of this workspace, in the list's own words
    const given = always[0], words = always.length ? 'may ' + [...new Set(always.map(a => TC_ACTION_WORDS[a.action]))].join(' and ') + ' here without asking you' : 'asks you before it starts something here';
    return h('div', {className:'info-row', 'data-key':'right-' + m.ws}, chatAvatar(m, true),
      h('span', {className:'grow'}, h('strong', {}, m.name), ' ' + words,
        ...tcGivenLines(always).map(text => chatText('span', 'meta', text)),
        // under the line, so the sentence keeps its width (draft A)
        given && !snapshot ? h('button', {type:'button', className:'btn outline sm', 'data-chat-action':'take-back', 'data-ws':m.ws, 'data-key':'take-back-' + m.ws,
          'aria-label':'Take back: ' + m.name + ' asks you again'}, 'Take back') : null));
  });
  // no money row (owner 11 Dec, ORCH-3999): the section shows only when a member has a rule to show
  if (!rows.length) return null;
  return h('section', {'data-key':'ticket-chat-rights'}, h('h3', {className:'info-label'}, 'Who may do what here'),
    h('div', {className:'info-card'}, ...rows));
}
async function tcTakeBack(ws) {
  const contact = chatDm.contacts.find(c => c?.ws === ws), n = clean(contact?.name) || 'this workspace';
  // every live Always of this workspace goes: one click, the person's own (each one through the Always list)
  let ok = false;
  for (const g of chatObjects(contact?.always).filter(x => /^g_[a-z0-9]{16}$/.test(String(x.id || '')))) {
    ok = (await chatOperation('contact.take_back', {grant:g.id}, 'Could not take it back.')) || ok;
  }
  if (ok) { window.orch.toast('Taken back. ' + n + ' asks you again before it starts something here.', 'ok'); chatDmLoad(true); }
  render();
}
// The whole of a long message on the right of a wide chat (Details), in place of the chat info until Close.
function tcReader() {
  const m = chatUi.reader ? chatShort.get(chatUi.reader) : null;
  if (!m) return null;
  const text = String(m.text ?? '').replace(/!\[([^\]]*)\]\([^)\s]+\)/g, '$1');  // a picture link is its words: nothing is fetched
  return h('aside', {className:'pane-side msg-reader', 'aria-label':'Details', 'data-key':'ticket-chat-reader'},
    h('div', {className:'msg-reader-head'}, h('h3', {tabindex:'-1', 'data-key':'reader-title'}, 'Details'),
      chatButton('Close', 'reader-close', {className:'btn outline sm', 'data-key':'reader-close'})),
    chatText('p', 'meta', [m.who, m.when, chatReadTime(text)].map(x => clean(x || '')).filter(Boolean).join(' · ')),
    m.summary ? h('div', {className:'msg-summary'}, m.summary) : null,
    h('div', {className:'msg-reader-body chat-message-text', role:'document', 'data-key':'reader-body'},
      window.FileViewer?.renderMd ? window.FileViewer.renderMd(text, {name:'message.md', tid:'', kind:''}) : chatText('div', 'preserve-lines', text)));
}
function tcStatusWord(t) {
  const asks = array(t.questions).some(q => q && q.answer == null && !q.taken_back);
  return asks ? 'Waiting for your answer' : statusWord(shown(t));
}
function tcPanel(t, hidden = false) {
  if (!hidden && chatUi.reader && chatShort.has(chatUi.reader)) return tcReader();
  const waiting = tcStatusWord(t) === 'Waiting for your answer';
  // draft A: the chat on top, centred; then media, who is in it, who may do what, money; the one private-link line
  return h('aside', {className:'pane-side', 'aria-label':'Chat info', 'data-key':'ticket-chat-panel', hidden},
    h('p', {className:'eyebrow'}, 'Chat info'),
    h('div', {className:'info-hero'}, h('span', {className:'avatar chat-ticket-pic', 'aria-hidden':'true'}, iconEl('ticket')),
      h('h3', {}, h('a', {href:href(t.id), 'data-key':'ticket-chat-panel-title'}, clean(t.title))),
      chatText('p', '', [t.key, chatWorkspace()].filter(Boolean).join(' · ')),
      chatText('p', 'status-word' + (waiting ? ' warn' : ''), tcStatusWord(t))),
    tcSharedBlock(t), tcInfo(t), tcRights(t),
    h('p', {className:'info-foot'}, iconEl('lock'), h('span', {}, 'Only people in this chat can open what is shared here.')));
}

const tcPageWithoutTickets = chatPage;
chatPage = function () {
  const t = tcOpen();
  if (!t) return tcPageWithoutTickets();
  // the master's panes: the list, the chat and the ticket in one frame (stacked under 900 px; the open list hides the
  // ticket, and the frame drops its column)
  const page = h('section', {className:'chat-page chat-frame chat-with-side' + (chatUi.listOpen ? ' chat-list-open' : ' chat-thread-open'), 'data-key':'chat-page'},
    chatList(), tcThread(t), tcPanel(t, chatUi.listOpen));
  page.addEventListener('click', chatClick); page.addEventListener('input', chatInput); page.addEventListener('keydown', chatKeydown);
  // only the chat box: a question card's own answer form submits by itself
  page.addEventListener('submit', e => { if (e.target.matches('.chat-compose')) { e.preventDefault(); chatSend(); } });
  page.addEventListener('scroll', chatOnScroll, true);
  return fragment(page);
};

async function tcMarkRead(id) {
  if (snapshot || !tcId(id)) return;
  const row = tcRows().find(r => r.id === id);
  // no row (ORCH-5723): the ticket has no chat line and no open question, so nothing is unread and nothing is written.
  // It used to write every time: the answer is a new state, the open chat marks on every state, about 5 writes a second
  if (!row || !chatCount(row.unread) || tcReadNow.get(id) === row.last_at) return;  // nothing new, or sent: no write
  tcReadNow.set(id, row.last_at);
  try { await act('chat.read', {ticket:id}, {quiet:true}); } catch { /* the count comes back on the next build */ }
}
function tcSelect(id) {
  if (!tcId(id)) return;
  chatUi.agentConversation = false; chatUi.newConversation = false;
  chatUi.open = id; chatUi.day = null; chatUi.listOpen = false; chatUi.sheet = null; chatUi.menu = false; chatUi.reader = null;
  history.replaceState(null, '', tcHash(id));
  render(); chatFocus('[data-key="chat-title"]');
  tcMarkRead(id); tcContacts();
}
const tcClickWithoutTickets = chatClick;
chatClick = async function (event) {
  const control = event.target.closest('[data-chat-action]');
  if (control && !control.disabled && control.dataset.chatAction === 'select-ticket') return tcSelect(control.dataset.id);
  if (control && !control.disabled && control.dataset.chatAction === 'ticket-add' && tcOpen()) return tcAddDialog(tcOpen());
  if (control && control.dataset.chatAction === 'info-tab') { chatUi.infoTab = control.dataset.tab; return render(); }
  if (control && control.dataset.chatAction === 'reader-close') { chatUi.reader = null; return render(); }
  if (control && !control.disabled && control.dataset.chatAction === 'take-back') { control.disabled = true; return tcTakeBack(control.dataset.ws); }
  if (control && !control.disabled && ['select', 'select-dm', 'history'].includes(control.dataset.chatAction) && tcId(chatUi.open)) history.replaceState(null, '', '#chat');
  return tcClickWithoutTickets(event);
};

// Send: a chat line on the ticket, handed to its helper (orch chat say --ticket). Nothing works on the ticket: the
// one starter starts a helper that reads it first, as Add to this ticket does (pages/ticket.js ticketTalkSend).
const tcSendWithoutTickets = chatSend;
chatSend = async function () {
  const t = tcOpen();
  if (!t) return tcSendWithoutTickets();
  const id = t.id, typed = (chatUi.drafts[id] || '').trim(), files = array(chatUi.outFiles);
  if (snapshot || (!typed && !files.length) || chatUi.sending.has(id) || ['done', 'dropped'].includes(t.status)) return {ok:false, text:''};
  const original = chatUi.drafts[id];
  chatUi.sending.add(id); render();
  const r = await tcSay(t, typed, files);
  chatUi.sending.delete(id);
  if (r.ok && chatUi.drafts[id] === original) chatUi.drafts[id] = '';
  render(); return r;
};
// The one send of a ticket chat line ({ok, text}), for the Chats page and Review's side panel (ORCH-2185): into a
// shared chat everyone gets it (orch relay group say --dashboard, a line on the ticket too, no files); else files go
// onto the ticket first (ticket.attach), the words name them, and a helper starts when none was there to read it.
// @ in a shared chat (chat-groups v2 §6, message-standard.md §5.9): "@Kitchen" (or "@Kitchen helper") asks that
// workspace's helper; the names are matched against the chat's members only, each once.
// A name counts only as a whole name ("@Ann" never picks "Anna"); the longest name is tried first and its words are
// taken out, so "@Anna Bank" is not also "@Anna".
function tcMentions(t, typed) {
  let text = String(typed || '').toLowerCase();
  const out = [], esc = v => v.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const members = tcOthers(tcGroupOf(t)).map(m => ({ws:m.ws, n:clean(m.name).toLowerCase()})).filter(m => m.n).sort((a, b) => b.n.length - a.n.length);
  for (const m of members) {
    const rx = new RegExp('@' + esc(m.n) + '(?![\\p{L}\\p{N}_-])', 'gu');
    if (rx.test(text)) { if (!out.includes(m.ws)) out.push(m.ws); text = text.replace(rx, ' '); }
  }
  return out;
}
async function tcSay(t, typed, files = []) {
  const id = t.id;
  if (tcShared(tcGroupOf(t)) && !tcGroupOf(t).closed) {
    const to = tcMentions(t, typed);
    const ok = await chatOperation('group.say', {ticket:id, text:typed, ...(to.length ? {to} : {})}, 'Could not send your message.');
    return ok ? {ok:true, text:''} : {ok:false, text:'Not sent. Try again.'};
  }
  let text = typed;
  if (files.length && typeof ticketAttachFiles === 'function') {
    const kept = await ticketAttachFiles(id, files);
    if (!kept.ok) return {ok:false, text:kept.text};
    text = ticketTalkText(typed, kept.names);
  }
  let said = null;
  try { said = await act('chat.say', {ticket:id, text}); } catch { said = null; }
  if (!said?.ok) return {ok:false, text:'Not sent. Check the connection and try again.'};
  const r = said.state?.send_result;
  if (r && r.state === 'none' && !r.delivered) {
    // the line is saved: the box is free at once and the helper starts after it (ORCH-3531: it waited for the start)
    const starter = window.UI?.startStarter;
    const going = starter ? starter.start(id, [['run.start', {ticket:id}]]) : act('run.start', {ticket:id});
    Promise.resolve(going).catch(() => null).then(started => {
      const ok = started?.ok || started?.again || started?.queued;
      window.orch.toast(ok ? 'Sent. A helper starts and reads it first.' : 'Saved in the chat. Start the helper to go on.', ok ? 'ok' : 'info');
    });
  }
  return {ok:true, text:''};
}

// #chat/<ticket id> opens that ticket's chat (the ticket page's Open chat, a shared link).
function tcRoute() {
  if (typeof route !== 'function') return;  // app.js not run yet: DOMContentLoaded calls this again (ORCH-3519)
  const id = decodeURIComponent(location.hash.slice(6));
  if (!location.hash.startsWith('#chat/') || !tcId(id)) return;
  if (chatUi.open !== id) { chatUi.open = id; chatUi.listOpen = false; chatUi.day = null; chatUi.sheet = null; if (route().kind === 'chat') { render(); tcMarkRead(id); tcContacts(); } }
}
window.addEventListener('hashchange', tcRoute);
window.addEventListener('orch:state', tcRoute);
// New lines that arrive while a ticket chat stays open are read: they do not come back as unread on leaving it.
window.addEventListener('orch:state', () => {
  if (tcId(chatUi.open) && typeof route === 'function' && route().kind === 'chat' && document.visibilityState === 'visible') tcMarkRead(chatUi.open);
});
window.addEventListener('DOMContentLoaded', tcRoute);

// The ticket page's Ticket chat (third in the bar under the title, ORCH-2155).
function ticketChatButton(t) {
  if (snapshot || !t || !tcId(t.id) || !(state?.chat || state?.general || Array.isArray(state?.ticket_chats))) return null;
  return h('a', {className:'btn outline sm', href:tcHash(t.id), 'data-key':'ticket-open-chat'}, iconEl('chat'), 'Ticket chat');  // ORCH-2155: "Ticket chat", Chat in the top bar is the workspace chat
}

// ---- Other workspaces in a ticket chat (team chat step 2, ORCH-1174; draft picked in ORCH-1098) ----
// The ticket's group (chat_groups.py, held by this workspace: grp_<ticket id>) is the same chat: its members are in
// the header, a member's helper writes into it, + Add puts in another connected workspace (orch relay group add) and
// "In this chat" beside it shows who added whom and removes a workspace (orch relay group remove). Only the ticket's
// workspace changes members; a group this workspace was invited to stays under Groups.
// a closed group still names who wrote what; it only takes no new members
const tcGroupOf = t => (t ? chatObjects(state?.groups?.hosted).find(g => g.ticket === t.id) : null) || null;
const tcActive = g => chatObjects(g?.members).filter(m => !m.left_at);
const tcOthers = g => tcActive(g).filter(m => !m.host);
const tcShared = g => tcOthers(g).length > 0;
const tcHelperName = ws => clean(ws) + ' helper';
// A group line on the ticket starts with "Group: " (chat_groups.py); the chat shows the words only.
const tcPlain = text => String(text ?? '').replace(/^Group: /, '');
// One ticket chat, one row: a hosted group of a ticket that has a ticket chat is not listed again under Groups, unless
// it gave a workspace a task (its task cards and Ask / Task actions live in the group view only, for now).
const tcGroupsWithTickets = chatGroups;
chatGroups = () => {
  const rows = new Set(tcRows().map(r => r.id)), tasked = new Set(chatObjects(state?.groups?.hosted).filter(g => chatObjects(g.tasks).length).map(g => g.id));
  return tcGroupsWithTickets().filter(g => g.readOnly || tasked.has(g.id) || !rows.has(g.ticket));
};

// Who may still be added: the group's own list once it exists, else the connected workspaces chat.js read
// (orch chat contacts); the relay is off or nothing is connected: no + Add at all. Both lists hold only the
// workspaces the admin lets text this one both ways (ORCH-2846: the others are not offered, there is no invite).
const tcTalks = c => c?.can?.chat && c?.both_ways === true;
function tcAddable(t) {
  const g = tcGroupOf(t), held = new Set(tcActive(g).map(m => m.ws));
  const list = g ? chatObjects(g.connectable) : chatDm.contacts.filter(tcTalks).map(c => ({ws:c.ws, name:c.name, look:c.look}));
  return list.filter(c => chatDmId(c.ws) && !held.has(c.ws));
}
const tcCanAdd = t => !snapshot && !!t && !['done', 'dropped'].includes(t.status) && !tcGroupOf(t)?.closed && (!!tcGroupOf(t) || chatDm.contacts.some(tcTalks));
function tcContacts() { if (!snapshot && !chatDm.loaded && !chatDm.loading) chatDmLoad(true); }

// Who changed the members (contract v2 added_by / removed_by): "you", or this workspace (its helper).
function tcByWord(by, g) {
  if (by === 'you') return 'you';
  if (by && g && by === g.host) return 'your helper';
  return '';
}
function tcMemberEvents(t) {
  const g = tcGroupOf(t);
  if (!g) return [];
  const out = [];
  chatObjects(g.members).filter(m => !m.host).forEach(m => {
    const n = clean(m.name) || 'A workspace', by = tcByWord(m.added_by, g);
    if (m.joined_at) out.push({kind:'event', at:m.joined_at, key:'joined-' + m.ws,
      text:(by ? capitalise(by) + ' added ' + n : n + ' joined') + '. They see this ticket and the whole chat.'});
    if (m.left_at) {
      const gone = tcByWord(m.removed_by, g);
      out.push({kind:'event', at:m.left_at, key:'left-' + m.ws, text:m.reason === 'left' ? n + ' left this chat.'
        : (gone ? capitalise(gone) + ' removed ' + n : n + ' was removed') + '. What it already got stays with it.'});
    }
  });
  return out;
}

// Older orch: a member that reported no chat groups version 2 gets no @ routing (chat-groups.md v2). Only said once
// any member reported a version, so a group from before version 2 is not all marked.
function tcOlder(g, m) {
  const told = chatObjects(g.members).some(x => !x.host && Number.isInteger(x.chat_groups));
  return told && !m.host && !(Number(m.chat_groups) >= 2);
}
// Who is in the chat (draft A's list): Add on top (only the ticket's workspace adds), you, your helper ("started
// here"), every other workspace with who added it and Remove; the ones that left under it in one line.
function tcInfo(t) {
  const g = tcGroupOf(t), own = chatWorkspace(), closed = snapshot || !!g?.closed || ['done', 'dropped'].includes(t.status);
  const others = tcOthers(g), past = chatObjects(g?.members).filter(m => !m.host && m.left_at);
  const row = (key, avatar, title, meta, ...extra) => h('div', {className:'info-row', 'data-key':key}, avatar,
    h('span', {className:'grow'}, title, meta ? chatText('span', 'meta', meta) : null), ...extra);
  return h('section', {'data-key':'ticket-chat-info'}, h('h3', {className:'info-label', tabindex:'-1'}, (2 + others.length) + ' in this chat'),
    h('div', {className:'info-card'},
      tcCanAdd(t) ? h('button', {type:'button', className:'info-row add', 'data-chat-action':'ticket-add', 'data-key':'info-add', 'aria-haspopup':'dialog'},
        h('span', {className:'info-tile', 'aria-hidden':'true'}, iconEl('plus')), h('span', {className:'grow'}, 'Add a workspace')) : null,
      row('info-you', chatAvatar('You'), 'You', 'Person · that is you'),
      row('info-helper', chatAvatar(own, true), tcHelperName(own), own + ' · started here'),
      others.map(m => {
        const by = tcByWord(m.added_by, g);
        return row('info-' + m.ws, chatAvatar(m, true), tcHelperName(m.name),
          [clean(m.name), (by ? 'added by ' + by : 'joined') + (m.joined_at ? ' ' + date(m.joined_at) : ''), tcOlder(g, m) ? 'older orch' : ''].filter(Boolean).join(' · '),
          closed ? null : h('button', {type:'button', className:'btn outline sm', 'data-key':'remove-' + m.ws, 'aria-label':'Remove ' + clean(m.name) + ' from this chat'}, 'Remove'));
      })),
    past.length ? h('p', {className:'meta', 'data-key':'info-past'}, 'Earlier: ' + past.map(m => clean(m.name) + ' ' + (m.reason === 'left' ? 'left' : 'removed') + (m.left_at ? ' ' + date(m.left_at) : '')).join(' · ')) : null);
}
// Remove asks once (no typed word): what it already got stays with it.
function tcRemove(t, ws) {
  const g = tcGroupOf(t), m = tcOthers(g).find(x => x.ws === ws);
  if (!m || snapshot) return;
  const n = clean(m.name) || 'this workspace';
  const {d, actions} = dialog('Remove ' + n + ' from this chat?');
  d.setAttribute('data-key', 'ticket-chat-remove-dialog');
  actions.append(button('Remove', 'danger', async () => {
    window.orch.close(d);
    if (await chatOperation('group.remove', {ticket:t.id, workspace:ws}, 'Could not remove ' + n + '.')) window.orch.toast(n + ' was removed from this chat.', 'ok');
    render();
  }));
  d.append(h('div', {className:'stack'}, h('p', {}, n + ' stops getting new messages from this chat. What it already got stays with it.')), actions);
  d.showModal();
}
document.addEventListener('click', event => {
  const b = event.target.closest?.('[data-key="ticket-chat-info"] button[data-key^="remove-"]');
  const t = b && tcOpen();
  if (t && !b.disabled) tcRemove(t, b.dataset.key.slice(7));
});

// + Add: the Workspaces list (adding people comes in a later step). One line says what they see before Add.
function tcAddDialog(t) {
  if (!tcCanAdd(t)) return;
  const {d, actions} = dialog('Add to this chat');
  d.setAttribute('data-key', 'ticket-chat-add-dialog');
  const picks = new Set(), list = tcAddable(t);
  const add = button('Add', 'primary', async () => {
    if (!picks.size) return;
    add.disabled = true;
    const names = [], chosen = list.filter(c => picks.has(c.ws));
    for (const c of chosen) {
      if (await chatOperation('group.add', {ticket:t.id, workspace:c.ws}, 'Could not add ' + (clean(c.name) || 'the workspace') + '.')) names.push(clean(c.name));
    }
    window.orch.close(d);
    if (names.length) window.orch.toast('Added ' + names.join(' and ') + '. Its helper joins the chat.', 'ok');
    render();
  });
  add.disabled = true; add.setAttribute('data-key', 'ticket-chat-add-confirm');
  const label = () => { add.textContent = picks.size > 1 ? 'Add ' + picks.size : 'Add'; add.disabled = !picks.size; };
  const rows = list.map(c => {
    const box = h('input', {type:'checkbox', value:c.ws, 'data-key':'add-' + c.ws});
    box.addEventListener('change', () => { if (box.checked) picks.add(c.ws); else picks.delete(c.ws); label(); });
    return h('label', {className:'check-label', 'data-key':'add-row-' + c.ws}, box, chatAvatar(c, true),
      h('span', {className:'grow'}, clean(c.name) || 'Workspace', h('span', {className:'meta'}, ' · its helper joins')));
  });
  actions.append(add);
  d.append(h('div', {className:'stack'},
    h('p', {'data-key':'ticket-chat-share-notice'}, 'They see this ticket and the earlier messages in this chat, including places, voice notes and file names.'),
    h('p', {className:'eyebrow'}, 'Workspaces'),
    rows.length ? h('div', {className:'stack', role:'group', 'aria-label':'Workspaces'}, rows)
      : h('p', {className:'meta', 'data-key':'ticket-chat-add-none'}, 'No other workspace can be added. Only workspaces the admin lets talk with this one show here.'),
    h('p', {className:'meta'}, 'You can remove a workspace later; what it already got stays with it.')), actions);
  d.showModal();
  d.querySelector('input[type=checkbox]')?.focus();
}
