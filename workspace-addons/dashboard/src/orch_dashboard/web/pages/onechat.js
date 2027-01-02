'use strict';
// One chat everywhere (ORCH-4701, the owner picked draft C): a ticket has ONE conversation, and every place that shows
// it draws it with the same engine (pages/livechat.js): the Live panel, a Space's panes, the Chat page and Review's
// panel. This file is the place's part for the Chat page and Review: a host (oneChat) that the page mounts once after
// drawing (mountOneChat, app.js) and that holds the conversation, what waits for you and the one message box.
//   - what is typed is one draft per ticket, in every place (liveMsgDraft, livegroups.js)
//   - Send here writes a chat line on the ticket (tcSay, ticketchat.js), which people in a shared chat see. The Live
//     panel and a Space send to the helper only (run.send): that message stays on this computer.
//   - on Review the card asks the question: the chat only says where to answer, so it is asked once on the page
const ONE_CHAT_MAX = 2000;       // characters of one chat line (chat.say, group.say)
const oneChatAsks = t => (Array.isArray(t?.questions) ? t.questions : []).filter(q => q && q.answer == null && !q.taken_back);
// Someone wrote in the ticket's chat already (a person, a helper, the phone).
const oneChatSpoken = t => (Array.isArray(t?.history) ? t.history : []).some(e => e && (e.chat_message === true || e.in_chat === true));
const oneChatClosed = t => ['done', 'dropped'].includes(t?.status);
// What the box says it does: everyone in a shared chat reads it, else the ticket's helper.
// Others read this chat: the box says so, and only words go out.
const oneChatShared = t => { const g = t ? tcGroupOf(t) : null; return !!g && tcShared(g) && !g.closed; };
function oneChatWords(shared, next = false, closed = false) {
  if (next && !shared) return {label:'Tell it something for the next run', hint:'It reads this when the next run starts', send:'Send to next run'};
  if (closed && !shared) return {label:'Write about this ticket', hint:'This ticket is closed. A question or a change starts the work again.'};
  return shared ? {label:'Message everyone in this chat', hint:'Everyone in this chat sees this'} : {label:'Message your helper about this ticket', hint:'Enter to send'};
}

if (typeof module === 'object' && module.exports) {
  module.exports = {oneChatAsks, oneChatSpoken, oneChatClosed, oneChatWords};
}
// --- the page ---
let oneChatWant = '';  // the ticket whose box gets the cursor once it is on the page (Ask about this)

// The host of a ticket's chat in a page; its content is made by mountOneChat and stays across redraws.
function oneChat(t, place) {
  return h('div', {className:'live-pb one-chat', 'data-one-chat':t.id, 'data-place':place, 'data-live-body':t.id, 'data-live-view':'chat', 'data-key':'one-chat-' + place + '-' + t.id});
}
const oneChatHosts = id => [...document.querySelectorAll('[data-one-chat]')].filter(x => !id || x.dataset.oneChat === id);
// The conversation and what waits, drawn again in place (after a send, an answer in its Undo window).
function oneChatRefill(id = '') {
  for (const host of oneChatHosts(id)) mounts.get(host)?.fill?.();
}
// The words typed for a ticket are one draft: every other open box of it shows them too.
function oneDraft(id, value, from = null) {
  if (value) liveMsgDraft.set(id, value); else liveMsgDraft.delete(id);
  for (const f of document.querySelectorAll('[data-live-msg-text]')) if (f !== from && f.dataset.liveMsgText === id && f !== document.activeElement && f.value !== value) f.value = value;
}
// The cursor in the ticket's box, with words to start from when nothing is typed yet.
function oneChatAsk(id, words = '') {
  if (words && !String(liveMsgDraft.get(id) || '').trim()) oneDraft(id, words);
  const field = document.querySelector('[data-one-chat="' + CSS.escape(id) + '"] [data-live-msg-text]');
  if (!field) { oneChatWant = id; return; }
  field.value = liveMsgDraft.get(id) || '';  // also when the cursor is in it already
  field.focus(); field.setSelectionRange?.(field.value.length, field.value.length);
}
// Every message is read first (chatsaid.js): an answer, talk, or the work starts again.
const oneChatSend = (id, message) => chatSaidSend(id, message, () => oneChatPlain(id, message));
async function oneChatPlain(id, message) {
  const t = ticketOf(id), text = String(message?.text || '').trim(), files = Array.isArray(message?.files) ? message.files : [];
  if (!t) return {ok:false, text:'Not sent. Open the ticket and try again.'};
  const shared = oneChatShared(t), note = liveChatNote(id, text || files.map(f => f.name).join(', '), {pending:true});
  oneChatRefill(id);
  const next = !shared && !files.length && !!window.liveNextRun?.(id);
  const slow = setTimeout(() => oneChatRefill(id), LIVE_SEND_SLOW + 100);  // a slow connection says so on the line
  let r;
  try { r = next ? await window.liveNextRunSend(id, text) : await tcSay(t, text, files); } finally { clearTimeout(slow); liveChatDrop(id, note); }
  if (next && !r.ok) r = {ok:false, text:r.text || 'Not saved. Try again.'};
  if (r.ok && !shared && !next) liveChatNote(id, r.said || text, {done:true});  // Sent, until the ticket lists the line
  oneChatRefill(id);
  return r;
}
// Under the box: what the Chat page's own box has in its bottom line, for this ticket's helper (ORCH-4701): its model,
// its terminal, and from a small place the way to the same chat on the Chat page, where its files and links stand.
function oneChatMore(id, place) {
  const sess = liveLayerPage() ? liveLayerSession(id) : null, model = sess && window.liveModelChoices?.(sess);
  return h('div', {className:'row one-chat-more', 'data-key':'one-more'},
    // in the panel: the way to the Start choice (livestopped.js), as Fresh start in a stopped helper's chat
    place === 'panel' && !oneChatClosed(ticketOf(id)) ? h('button', {type:'button', className:'btn ghost xs', 'data-live-fresh':id, 'data-key':'one-start'}, 'Start a helper') : null,
    model ? h('details', {className:'menu menu-up', 'data-key':'one-model'}, h('summary', {className:'btn ghost xs'}, 'Model'), h('div', {className:'menu-pop'}, model)) : null,
    sess?.running ? h('button', {type:'button', className:'btn ghost xs', 'data-one-term':id, 'data-key':'one-term'}, 'Open terminal') : null,
    place !== 'chat' ? h('a', {className:'btn ghost xs', href:tcHash(id), 'data-key':'one-open'}, 'Files and links') : null);
}
function oneChatMake(host) {
  const id = host.dataset.oneChat, place = host.dataset.place;
  const label = (() => { const t = ticketOf(id); return t?.key || clean(t?.title || '') || 'this ticket'; })();
  const log = h('div', {className:'live-chat', 'data-live-chat':id, role:'log', 'aria-live':'polite', 'aria-label':'Messages and ticket events of ' + label, tabindex:'0', 'data-key':'one-log-' + place});
  const ask = h('div', {className:'live-ask', 'data-live-ask':id, role:'group', 'aria-label':'Question for you', hidden:true});
  const signin = h('div', {className:'stack', 'data-key':'one-signin', hidden:true});
  // a toast (Done with its Undo, Sent) stands above the box, never over it; the panel clears itself as a whole
  const foot = h('div', {className:'one-chat-foot', 'data-key':'one-foot', 'data-toast-clear':place === 'panel' ? null : 'box'});
  host.replaceChildren(log, ask, signin, foot);
  let box = null, kind = '';
  const drop = () => { box?.voice?.destroy(); box?.composer.destroy?.(); box = null; };
  const build = (shared, next, closed) => {
    const words = oneChatWords(shared, next, closed), root = h('div', {className:'composer-pill', id:'one-chat-' + place + '-' + id, 'data-key':'one-box'});
    foot.replaceChildren(root);
    const kit = typeof FEEDBACK_BOX === 'object' ? FEEDBACK_BOX : {};
    // into a shared chat go words only (files go through the ticket page)
    let composer = null;
    composer = window.UI.composer(root, {...kit, voice:false, layout:'row', attach:!shared && !next, interrupt:false, enterSends:true, sendLabel:words.send || 'Send', hint:words.hint,
      label:words.label, placeholder:words.label, maxLength:ONE_CHAT_MAX, attachLabel:'Attach', emptyError:shared || next ? 'Write something first.' : 'Write something or add a file.',
      dropLabel:'Drop to add to your message', dropTarget:shared || next ? undefined : host, sendingText:'', optimistic:true,
      sendStyle:'outline',  // the page keeps one filled button: the question's first choice, or Review's card
      draft:liveMsgDraft.get(id) || '', onDraft:v => oneDraft(id, v, composer?.field || null), sendAttrs:{'data-key':'one-send'}, fieldAttrs:{'data-live-msg-text':id},
      onStop:shared || next ? null : () => window.boxStop(id),  // others read a shared chat: its button stays Send
      onSend:message => oneChatSend(id, message)});
    box = {composer, voice:typeof window.voiceBox === 'function' ? window.voiceBox(root) : null};
    if (!shared) foot.append(oneChatMore(id, place));
    const names = shared ? tcOthers(tcGroupOf(ticketOf(id))).map(m => '@' + clean(m.name)).filter(n => n.length > 1) : [];
    if (names.length) foot.append(h('p', {className:'meta', 'data-key':'one-names'}, 'Type ' + names.join(' or ') + ' to ask that workspace\'s helper.'));
  };
  const fill = () => {
    if (!host.isConnected) return;
    const t = ticketOf(id);
    liveChatFill(log);
    if (place !== 'review') liveAskFill(ask, id);
    else {  // the card beside the chat asks it
      const n = oneChatAsks(t).length;
      ask.hidden = !n;
      if (n && !ask.firstChild) ask.append(h('p', {className:'live-ask-why', 'data-key':'one-answer-on-card'}, 'A question waits. Answer it on the card.'));
    }
  };
  // A service wants you to sign in again (ORCH-4619): above the box on the Chat page. The ticket's page has its own notice.
  const signinFill = t => {
    const now = place === 'chat' && t && typeof serverSigninNotices === 'function' ? serverSigninNotices(t, {chat:true}) : [];
    signin.hidden = !now.length;
    if (now.map(x => x.outerHTML).join('') !== signin.innerHTML) signin.replaceChildren(...now);
  };
  const stops = () => box?.composer?.writing?.(!!window.boxWriting?.(id));  // Stop in place of Send while the helper writes
  const update = () => {
    const t = ticketOf(id), shared = oneChatShared(t);
    signinFill(t);
    const names = shared ? tcOthers(tcGroupOf(t)).map(m => m.ws).join(' ') : '';
    const want = snapshot ? 'copy' : !t ? 'gone' : shared ? 'shared ' + names : oneChatClosed(t) ? 'closed' : window.liveNextRun?.(id) ? 'next' : 'own';
    if (want !== kind) {
      kind = want; drop();
      if (want === 'copy') foot.replaceChildren(h('p', {className:'chat-readonly'}, 'This is a shared copy.'));
      else if (want === 'gone') foot.replaceChildren(h('p', {className:'meta', 'data-key':'one-gone'}, 'This ticket is no longer here.'));
      else build(shared, want === 'next', want === 'closed');
    }
    // a helper started or stopped, the model changed: the line under the box again (not while its menu is open)
    const more = foot.querySelector('[data-key="one-more"]');
    if (more && !more.querySelector('details[open]') && !more.contains(document.activeElement)) { const now = oneChatMore(id, place); if (now.innerHTML !== more.innerHTML) more.replaceWith(now); }
    box?.voice?.refresh();
    stops();
    fill();
    if (box && oneChatWant === id) { oneChatWant = ''; const f = box.composer.field; f.focus(); f.setSelectionRange?.(f.value.length, f.value.length); }
  };
  return {oneChat:true, update, fill, stops, destroy:drop};
}
// After the page is drawn: each host once; a mounted one is only brought up to date.
function mountOneChat(main) {
  main.querySelectorAll('[data-one-chat]').forEach(host => {
    if (!mounts.has(host)) mounts.set(host, oneChatMake(host));
    mounts.get(host).update();
  });
}
if (typeof document === 'object') document.addEventListener?.('click', e => {
  const b = e.target.closest?.('[data-one-term]');
  if (!b) return;
  liveViewSet(b.dataset.oneTerm, 'term');
  window.LiveLayer?.open(b.dataset.oneTerm);
});
if (typeof window === 'object') window.addEventListener?.('orch:live-sessions', () => { for (const host of oneChatHosts()) mounts.get(host)?.stops?.(); });
if (typeof window === 'object') { window.oneChatRefill = oneChatRefill; window.oneDraft = oneDraft; }
