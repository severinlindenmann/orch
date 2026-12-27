// The helper's chats on the Chat page (ORCH-4585, draft E of ORCH-4569): the list, the open chat, the answer tools,
// the card and what Send hands on. Loads chat.js and helperchats.js in a context with a tiny node tree.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const PAGES = path.join(__dirname, '../src/orch_dashboard/web/pages');
function context(chat = {}, hash = '', more = []) {
  const h = (tag, attrs, ...children) => ({tag, attrs:attrs || {}, style:{}, children:children.flat(Infinity).filter(c => c != null && c !== ''),
    append(...nodes){this.children.push(...nodes);}, prepend(...nodes){this.children.unshift(...nodes);},
    addEventListener(){}, get textContent(){return this.children.map(c => typeof c === 'object' ? c.textContent : c).join('');}});
  const c = vm.createContext({h, fragment:(...children) => h('fragment', {}, children),
    array:v => Array.isArray(v) ? v : [], clean:v => String(v ?? ''), snapshot:false,
    state:{workspace:'Fish', chat:{day:'2026-12-20', messages:[], chats:[], ...chat}}, ticketOf:() => null, time:() => '', date:v => v,
    MutationObserver:class {observe(){}}, document:{documentElement:{}}, CSS:{supports:() => false},
    iconEl:name => h('i', {'data-icon':name}), window:{addEventListener(){}}, location:{hash, origin:'', pathname:'/'}, render(){}, setTimeout:() => 0,
    queueMicrotask:() => {}, navigator:{onLine:true}});
  for (const f of ['chat.js', 'helperchats.js', ...more]) vm.runInContext(fs.readFileSync(path.join(PAGES, f), 'utf8'), c);
  // the page's let and const names live in the script scope, not on the context: read them through getters
  const names = ['chatUi', 'hcUi', 'hcQueue', 'chatAnswerTools', 'chatSayArgs', 'chatThreadEnd', 'chatAboveBox', 'chatHelperChats', 'hcRow', 'chatSend', 'hcFlush', 'hcClick', ...(more.length ? ['cwUi'] : [])];  const live = vm.runInContext('({' + names.map(n => `get ${n}(){return ${n}}`).join(',') + '})', c);
  const out = Object.create(c);
  for (const n of names) Object.defineProperty(out, n, {get:() => live[n]});
  for (const n of ['state', 'location']) Object.defineProperty(out, n, {get:() => c[n], set:v => { c[n] = v; }});
  return out;
}
const nodes = (n, pick, out = []) => { if (n && typeof n === 'object') { if (pick(n)) out.push(n); (n.children || []).forEach(x => nodes(x, pick, out)); } return out; };
const CHATS = [
  {id:'m_pin0000000000000a', title:'Price list for the partners', pinned:true, last_at:'2026-12-17T10:00:00Z', count:2},
  {id:'m_news000000000000a', title:'When is the newsletter due?', last_at:'2026-12-20T10:42:00Z', count:4, unread:true},
  {id:'m_form000000000000a', title:'Contact form on the pricing page', last_at:'2026-12-20T09:00:00Z', count:3, made:{kind:'ticket', id:'t_abcdef', key:'ORCH-612'}},
  {id:'m_surv000000000000a', title:'Supplier survey', last_at:'2026-12-19T15:00:00Z', count:2},
  {id:'m_idea000000000000a', title:'Ideas for the team day', last_at:'2026-12-10T15:00:00Z', count:2},
];

test('the list groups chats as Pinned, Today, Yesterday and Earlier, with the ticket chip and the unread dot', () => {
  const c = context({chats:CHATS}, '#chat/m_form000000000000a');
  c.chatUi.open = 'chat';
  const list = c.hcList();
  const heads = nodes(list, n => n.tag === 'h2').map(n => n.textContent);
  assert.deepEqual(heads, ['Pinned', 'Today', 'Yesterday', 'Earlier']);
  const rows = nodes(list, n => n.attrs?.['data-hc'] === 'open');
  assert.deepEqual(rows.map(r => r.attrs['data-id']), CHATS.map(x => x.id).filter(id => id !== 'm_pin0000000000000a').reduce((a, id) => a, ['m_pin0000000000000a', 'm_news000000000000a', 'm_form000000000000a', 'm_surv000000000000a', 'm_idea000000000000a']));
  const form = rows.find(r => r.attrs['data-id'] === 'm_form000000000000a');
  assert.equal(form.attrs['aria-current'], 'true');
  assert.match(form.textContent, /ORCH-612/);
  const news = rows.find(r => r.attrs['data-id'] === 'm_news000000000000a');
  assert.equal(nodes(news, n => n.attrs?.['aria-label'] === 'New answer').length, 1);
  assert.equal(rows[0].attrs.href, '#chat/m_pin0000000000000a');
});

test('search filters by name and says so when nothing is found', () => {
  const c = context({chats:CHATS});
  c.chatUi.open = 'chat'; c.chatUi.search = 'survey';
  assert.deepEqual(nodes(c.hcList(), n => n.attrs?.['data-hc'] === 'open').map(r => r.attrs['data-id']), ['m_surv000000000000a']);
  c.chatUi.search = 'zebra';
  const none = c.hcList();
  assert.match(none.textContent, /No chats found for “zebra”/);
  assert.equal(nodes(none, n => n.attrs?.['data-hc'] === 'search-clear').length, 1);
});

test('the open chat follows its address; without one it is the newest, and New chat is empty', () => {
  const msgs = [{id:'m_news000000000000a', by:'you', text:'When?', chat:'m_news000000000000a'}, {id:'m_x00000000000000b', by:'helper', text:'Tuesday', chat:'m_news000000000000a'},
    {id:'m_form000000000000a', by:'you', text:'Form', chat:'m_form000000000000a'}];
  const c = context({chats:[CHATS[1], CHATS[2]], messages:msgs});
  c.chatUi.open = 'chat';
  const ids = () => JSON.stringify(c.chatConversation().map(m => m.id));
  assert.equal(ids(), JSON.stringify(['m_news000000000000a', 'm_x00000000000000b']));
  c.location.hash = '#chat/m_form000000000000a';
  assert.equal(ids(), JSON.stringify(['m_form000000000000a']));
  c.location.hash = '#chat'; c.hcUi.conv = 'new';
  assert.equal(ids(), '[]');
  assert.equal(c.chatHelperChats(), true);
});

test('Try again keeps both answers: the newest shows "2 of 2" and the arrows go back', () => {
  const c = context();
  const list = [{id:'m_q', by:'you', text:'Tue or Thu?'}, {id:'m_a1', by:'helper', text:'Tuesday'}, {id:'m_a2', by:'helper', text:'Thursday', again_of:'m_a1'}];
  let shown = c.hcVersions(list);
  assert.equal(shown.length, 2);
  assert.equal(shown[1].text, 'Thursday');
  assert.deepEqual({...shown[1].versions}, {base:'m_a1', at:1, of:2});
  c.hcUi.ver.m_a1 = 0;
  shown = c.hcVersions(list);
  assert.equal(shown[1].text, 'Tuesday');
});

test('the newest answer has Copy, Try again, Good, Not good and its follow-up questions; an older one no Try again', () => {
  const msgs = [{id:'m_news000000000000a', by:'you', text:'When?', chat:'m_news000000000000a'},
    {id:'m_a00000000000000a', by:'helper', text:'Tuesday', chat:'m_news000000000000a'},
    {id:'m_q00000000000000b', by:'you', text:'Who checks?', chat:'m_news000000000000a'},
    {id:'m_a00000000000000b', by:'helper', text:'You do.', chat:'m_news000000000000a', follow:['Who writes the opening text?', 'Remind me on Monday'], feedback:'good'}];
  const c = context({chats:[CHATS[1]], messages:msgs});
  c.chatUi.open = 'chat';
  const newest = c.chatAnswerTools(msgs[3], {}), older = c.chatAnswerTools(msgs[1], {});
  const words = n => nodes(n, x => x.attrs?.['data-hc']).map(x => x.attrs['data-hc'] + (x.attrs['data-value'] ? ':' + x.attrs['data-value'] : ''));
  assert.deepEqual(words(newest), ['copy', 'again', 'rate:good', 'rate:bad', 'ask', 'ask']);
  assert.deepEqual(words(older), ['copy', 'rate:good', 'rate:bad']);
  assert.equal(nodes(newest, n => n.attrs?.['data-value'] === 'good')[0].attrs['aria-pressed'], 'true');
  assert.match(newest.textContent, /Thanks, noted/);
  assert.equal(c.chatAnswerTools(msgs[2], {}), null, 'nothing under your own message');
});

test('Send names the open chat, a new chat says new, and every send carries its own id', () => {
  const c = context({chats:[CHATS[1]]}, '#chat/m_news000000000000a');
  c.chatUi.open = 'chat';
  const a = c.chatSayArgs({text:'hi', new:true});
  assert.equal(a.chat, 'm_news000000000000a'); assert.equal(a.new, undefined);
  assert.match(a.id, /^m_[a-z0-9]{16}$/);
  c.location.hash = '#chat/m_gone000000000000a';
  const gone = c.chatSayArgs({text:'hi'});
  assert.equal(gone.new, true, 'a deleted chat starts a new one'); assert.equal(gone.chat, undefined);
  c.location.hash = '#chat/' + a.id;
  assert.equal(c.chatSayArgs({text:'more'}).chat, a.id, 'a chat this page just started is written to');
  c.location.hash = '#chat'; c.hcUi.conv = 'new';
  const b = c.chatSayArgs({text:'hi'});
  assert.equal(b.new, true); assert.equal(b.chat, undefined);
});

test('the card shows what the helper filled in and offers the three ways, then the made line with Undo', () => {
  const c = context({chats:[CHATS[2]]}, '#chat/m_form000000000000a');
  c.chatUi.open = 'chat';
  c.hcUi.card = {chat:'m_form000000000000a', status:'ready', kind:'ticket', data:{title:'Fix the contact form', about:'The form sends to an old address.', done_when:'A test message arrives.', files:['error.png'], steps:['Change the address', 'Send a test'], from_helper:true}};
  const card = c.chatThreadEnd();
  assert.match(card.textContent, /This sounds like work for a ticket\./);
  assert.match(card.textContent, /The helper will \(2 steps\)/);
  const acts = nodes(card, n => n.attrs?.['data-hc']).map(n => n.attrs['data-hc'] + (n.attrs['data-kind'] ? ':' + n.attrs['data-kind'] : ''));
  assert.deepEqual(acts, ['card-make', 'card-make', 'card-kind:ticket', 'card-kind:space', 'card-kind:epic', 'card-close']);
  assert.match(card.textContent, /Make ticket and start/);
  c.hcUi.card.kind = 'epic';
  assert.match(c.chatThreadEnd().textContent, /This sounds like work for an epic\..*The tickets inside \(2 steps\).*Only make it.*Make epic and start/s);
  c.hcUi.card = {chat:'m_form000000000000a', status:'made', made:{kind:'ticket', id:'t_abcdef', key:'ORCH-612'}, started:true};
  const made = c.chatThreadEnd();
  assert.match(made.textContent, /Ticket ORCH-612 made\. Its helper starts now\. The chat goes on in the ticket\./);
  assert.deepEqual(nodes(made, n => n.attrs?.['data-hc']).map(n => n.attrs['data-hc']), ['card-undo']);
  c.location.hash = '#chat/m_news000000000000a';
  assert.equal(c.chatThreadEnd(), null, 'the card belongs to its own chat');
});

test('the chat menu: a made chat offers no second ticket, a new chat only the keyboard', () => {
  const c = context({chats:CHATS}, '#chat/m_form000000000000a');
  c.chatUi.open = 'chat';
  const items = cid => nodes(c.hcMenu(cid, c.hcRow(cid)), n => n.attrs?.role === 'menuitem').map(n => n.attrs['data-hc']);
  assert.deepEqual(items('m_form000000000000a'), ['rename', 'pin', 'link', 'keys', 'delete']);
  assert.deepEqual(items('m_news000000000000a'), ['make', 'rename', 'pin', 'link', 'keys', 'delete']);
  assert.deepEqual(items('new'), ['keys']);
  assert.match(c.hcMenu('m_pin0000000000000a', c.hcRow('m_pin0000000000000a')).textContent, /Unpin/);
});

test('a message written while the helper works waits above the box with Edit and Remove', () => {
  const c = context({chats:[CHATS[1]], running:true}, '#chat/m_news000000000000a');
  c.chatUi.open = 'chat';
  c.hcQueue.push({id:'m_w00000000000000a', chat:'m_news000000000000a', text:'And the second part?'});
  const box = c.chatAboveBox();
  assert.match(box.textContent, /And the second part\?.*Sends when the helper is free/s);
  assert.deepEqual(nodes(box, n => n.attrs?.['data-hc']).map(n => n.attrs['data-hc']), ['wait-edit', 'wait-remove']);
  c.location.hash = '#chat';
  c.hcUi.conv = 'new';
  assert.equal(c.chatAboveBox(), null, 'only in its own chat');
});

test('without the list of chats (an older core) the page is as before', () => {
  const c = context();
  delete c.state.chat.chats;
  c.chatUi.open = 'chat';
  assert.equal(c.chatHelperChats(), false);
  assert.equal(c.chatAnswerTools({id:'m_a', by:'helper', text:'x'}, {}), null);
  assert.deepEqual(c.chatSayArgs({text:'x', new:true}), {text:'x', new:true});
});

// ORCH-4839: a message that waited goes out exactly as one sent at once
const ANNA = {kind:'person', id:'pr_anna000001', label:'Anna', can_tell:true, does:'Anna gets told'};
function working(answers = []) {
  const c = context({chats:[CHATS[1]]}, '#chat/m_news000000000000a', ['chatwork.js']);
  const sent = [];
  c.window.orchAct = async (op, args) => { sent.push(JSON.parse(JSON.stringify(args))); return answers.shift() || {ok:true, status:200}; };
  c.chatUi.open = 'chat';
  const write = async (text, picks = []) => { c.cwUi.mentions = [...picks]; c.chatUi.drafts.chat = text; await c.chatSend(); };
  return {c, sent, write};
}

test('a message written while the helper works keeps its @ picks, as one sent at once', async () => {
  const {c, sent, write} = working();
  await write('Tell @Anna it is done', [ANNA]);
  c.state.chat.running = true;
  await write('Tell @Anna it is done', [ANNA, {kind:'ticket', id:'t_abcdef', label:'ORCH-612'}]);
  c.cwUi.mentions = [];  // the box is empty again
  assert.equal(sent.length, 1, 'it waits');
  await c.hcFlush();
  assert.equal(sent.length, 1, 'still waits while the helper works');
  c.state.chat.running = false;
  await c.hcFlush();
  assert.deepEqual(sent[0].mentions, [{kind:'person', id:'pr_anna000001'}]);
  assert.deepEqual(sent[1].mentions, sent[0].mentions);
  assert.equal(sent[1].text, sent[0].text); assert.equal(sent[1].chat, sent[0].chat);
  assert.equal(c.hcQueue.length, 0);
});

for (const status of [400, 403, 422]) test('a waiting message refused with ' + status + ' stays with its reason and the next one goes', async () => {
  const {c, sent, write} = working([{ok:false, status, text:'That is not something to mention.'}]);
  c.state.chat.running = true;
  await write('First'); await write('Second');
  c.state.chat.running = false;
  await c.hcFlush(); await c.hcFlush(); await c.hcFlush();
  assert.deepEqual(sent.map(a => a.text), ['First', 'Second'], 'the refused one is not sent again');
  assert.equal(c.hcQueue.map(q => q.text).join(), 'First', 'its words are not lost');
  const box = c.chatAboveBox();
  assert.match(box.textContent, /Not sent: That is not something to mention\. Edit it and send it again\./);
  assert.deepEqual(nodes(box, n => n.attrs?.['data-hc']).map(n => n.attrs['data-hc']), ['wait-edit', 'wait-remove']);
});

test('no answer (offline, a restart) keeps the message first in line', async () => {
  const {c, sent, write} = working([{ok:false, status:0, text:''}]);
  c.state.chat.running = true;
  await write('First'); await write('Second');
  c.state.chat.running = false;
  await c.hcFlush(); c.hcUi.retryAt = 0; await c.hcFlush();  // after the pause (ORCH-5239)
  assert.deepEqual(sent.map(a => a.text), ['First', 'First']);
  assert.equal(sent[0].id, sent[1].id);
});

test('Edit on a waiting message puts its @ picks back too', async () => {
  const {c, write} = working();
  c.state.chat.running = true;
  await write('Tell @Anna', [ANNA]);
  c.cwUi.mentions = [];
  const field = {value:'', dispatchEvent(){}, focus(){}};
  c.hcUi.box = {composer:{field}};
  c.document.querySelectorAll = () => []; Object.getPrototypeOf(c).Event = class {};
  const b = {dataset:{hc:'wait-edit', id:c.hcQueue[0].id}, closest:() => b, getAttribute:() => null};
  await c.hcClick({target:b, preventDefault(){}, stopPropagation(){}});
  assert.equal(field.value, 'Tell @Anna');
  assert.equal(c.cwUi.mentions.map(m => m.id).join(), 'pr_anna000001');
  assert.equal(c.hcQueue.length, 0);
});

test('Edit on a waiting message keeps the words already in the box', async () => {
  const {c, write} = working();
  c.state.chat.running = true;
  await write('Tell @Anna', [ANNA]);
  c.cwUi.mentions = [{kind:'ticket', id:'t_abcdef', label:'ORCH-612'}];
  const field = {value:'Half written @ORCH-612', dispatchEvent(){}, focus(){}};
  c.hcUi.box = {composer:{field}};
  c.document.querySelectorAll = () => []; Object.getPrototypeOf(c).Event = class {};
  const b = {dataset:{hc:'wait-edit', id:c.hcQueue[0].id}, closest:() => b, getAttribute:() => null};
  await c.hcClick({target:b, preventDefault(){}, stopPropagation(){}});
  assert.equal(field.value, 'Tell @Anna\n\nHalf written @ORCH-612');
  assert.equal(c.cwUi.mentions.map(m => m.id).join(), 't_abcdef,pr_anna000001');
});

// ORCH-4845: a chat that did not start today is read once from /api/chat/one; its connection card works like today's
test('a live card in yesterday\'s chat has Show, Copy and Delete, and the chat is read again after Delete', async () => {
  const cid = CHATS[3].id, c = context({chats:[CHATS[3]]}, '#chat/' + cid);
  c.chatUi.open = 'chat';
  let ref = {kind:'connection', id:'ck_0123456789abcdef', card:'login', title:'Test login', label:'Password', rows:[], state:'ready'}, reads = 0, fail = false;
  const base = Object.getPrototypeOf(c);
  base.fetch = async url => {
    assert.equal(url, '/api/chat/one/' + cid); reads += 1;
    return {ok:!fail, json:async () => ({messages:[{id:cid, by:'you', text:'A login', chat:cid}, {id:'m_x00000000000000b', by:'helper', text:'Here', chat:cid, refs:[ref]}]})};
  };
  const card = () => nodes(c.chatRefs(c.hcMessages(cid)[1].refs, 'm')[0], () => true);
  const has = what => card().some(n => n.attrs?.['data-chat-key'] === what);
  await c.hcLoad(cid);
  assert.ok(has('show') && has('copy') && has('delete'));
  await c.hcLoad(cid);
  assert.equal(reads, 1, 'nothing changed: not read again');
  c.window.orchAct = async () => ({ok:true});
  ref = {...ref, state:'deleted', undo_until:Date.now() / 1000 + 50};
  await c.chatKeyClick({dataset:{id:ref.id, chatKey:'delete-yes'}});
  const again = c.hcLoad(cid);
  assert.equal(c.hcMessages(cid).length, 2, 'the texts stay on the page meanwhile');
  await again;
  assert.equal(reads, 2); assert.ok(has('undo') && !has('show'));
  fail = true;
  await c.chatKeyClick({dataset:{id:ref.id, chatKey:'undo'}});
  await c.hcLoad(cid); await c.hcLoad(cid);
  assert.equal(reads, 3, 'a failed read is not repeated on every draw');
  assert.equal(c.hcMessages(cid).length, 2);
});

test('ORCH-5123: No chats yet only when nothing is listed below', () => {
  const c = context();
  assert.match(c.hcList().textContent, /No chats yet/);
  assert.doesNotMatch(c.hcList(true).textContent, /No chats yet/);
});

// ORCH-5724: the dots for a helper's answer were made only while the Chat page was on screen.
function away(c, kind, hash) {
  Object.getPrototypeOf(c).route = () => ({kind});
  c.location = {hash, origin:'', pathname:'/'};
}
test('ORCH-5724: an unread answer shows on every page: the dot at Chat in the menu and in the tab title', () => {
  const c = context({chats:CHATS}, '#home');
  away(c, 'home', '#home');
  assert.equal(c.chatNewAnswer(), true);
  assert.equal(c.chatTitleMark(), '● ');
  const mark = c.chatBadge();
  assert.equal(mark.attrs.className, 'chat-hist-dot');
  assert.equal(mark.attrs['aria-label'], 'New answer');
  away(c, 'tickets', '#tickets');
  assert.equal(c.chatBadge().attrs['aria-label'], 'New answer');
  // with nothing unread there is no dot
  c.state = {...c.state, chat:{...c.state.chat, chats:CHATS.map(x => ({...x, unread:false}))}};
  assert.equal(c.chatNewAnswer(), false);
  assert.equal(c.chatTitleMark(), '');
  assert.equal(c.chatBadge(), null);
});
test('ORCH-5724: the dots go when the chat is opened, and another chat keeps them', () => {
  const c = context({chats:CHATS}, '#chat/m_news000000000000a');
  away(c, 'chat', '#chat/m_news000000000000a');
  c.chatUi.open = 'chat';
  assert.equal(c.chatNewAnswer(), false, 'the open chat is being read');
  assert.equal(c.chatBadge(), null);
  away(c, 'chat', '#chat/m_surv000000000000a');
  assert.equal(c.chatNewAnswer(), true, 'another chat is open: the answer is still new');
  // the newest chat is the unread one: away from Chat it is not "the open one"
  away(c, 'home', '#home');
  assert.equal(c.chatNewAnswer(), true);
});
test('ORCH-5724: a number from other workspaces and a new answer show together, both said', () => {
  const c = context({chats:CHATS}, '#home');
  away(c, 'home', '#home');
  vm.runInContext("chatDm.contacts = [{ws:'ws_abcdefghij', name:'Kitchen', unread:2, last_at:'2026-12-20T10:00:00Z'}]", Object.getPrototypeOf(c));
  const mark = c.chatBadge();
  assert.equal(mark.attrs['aria-label'], '2 unread, New answer');
  assert.equal(nodes(mark, n => n.attrs?.className === 'chat-hist-dot').length, 1);
  assert.equal(nodes(mark, n => n.attrs?.className === 'count')[0].textContent, '2');
});

test('ORCH-5239: a message that failed shows only in the chat it was written in, and Try again sends it there', async () => {
  const [A, B] = ['m_news000000000000a', 'm_form000000000000a'], sent = [];
  const c = context({chats:CHATS}, '#chat/' + A);
  let ok = false;
  c.chatUi.open = 'chat';
  c.window.orchAct = async (op, args) => { sent.push(args.chat); return {ok}; };
  c.chatUi.drafts.chat = 'Only for the newsletter';
  await c.chatSend();
  assert.match(c.chatThread(null).textContent, /Only for the newsletter/);
  const retry = {target:{closest:() => ({dataset:{chatAction:'retry-say', id:c.chatUi.failed[0].id}})}};
  c.location = {hash:'#chat/' + B, origin:'', pathname:'/'};
  assert.doesNotMatch(c.chatThread(null).textContent, /Only for the newsletter/);
  ok = true;
  await c.chatClick(retry);
  assert.deepEqual(sent, [A], 'nothing goes into the other chat');
  c.location = {hash:'#chat/' + A, origin:'', pathname:'/'};
  await c.chatClick(retry);
  assert.deepEqual(sent, [A, A]);
  assert.equal(c.chatUi.failed.length, 0);
});

test('ORCH-5239: a waiting message the server could not take is tried again after a pause, not at once', async () => {
  for (const status of [401, 409, 500, 0]) {
    const {c, sent, write} = working([{ok:false, status, text:'boom'}]);
    c.state.chat.running = true;
    await write('First');
    c.state.chat.running = false;
    for (let i = 0; i < 5; i++) await c.hcFlush();  // every drawing of the page asks
    assert.equal(sent.length, 1, status + ': once, then a pause');
    assert.equal(c.hcQueue.length, 1, 'its words are not lost');
    c.hcUi.retryAt = 0;  // the pause is over
    await c.hcFlush();
    assert.equal(sent.length, 2);
  }
});

test('ORCH-5239: a first message that failed stays on the New chat page', async () => {
  const c = context({chats:CHATS});
  c.chatUi.open = 'chat'; c.hcUi.conv = 'new';
  c.window.orchAct = async () => ({ok:false});
  c.chatUi.drafts.chat = 'A new question';
  await c.chatSend();
  assert.equal(c.hcUi.conv, 'new', 'no other chat is opened over it');
  assert.match(c.chatThread(null).textContent, /A new question/);
});

// the message box as chatwork.js gets it: what is typed and pressed goes through the box's own listeners
function pickBox() {
  const c = context({chats:CHATS}, '#chat/' + CHATS[1].id, ['chatwork.js']), page = Object.getPrototypeOf(c), answers = {};
  const node = (tag = 'div', attrs = {}, kids = []) => ({tag, attrs, children:kids, dataset:{}, classList:{add() {}}, on:{}, value:'', placeholder:'',
    addEventListener(k, f) { (this.on[k] ||= []).push(f); }, dispatchEvent(e) { (this.on[e.type] || []).forEach(f => f(e)); },
    append(...n) { this.children.push(...n); }, prepend(...n) { this.children.unshift(...n); }, replaceChildren(...n) { this.children = n; },
    setAttribute() {}, removeAttribute() {}, querySelector() { return null; }, focus() {}, setSelectionRange(a) { this.selectionStart = a; }, isConnected:true});
  page.h = (tag, attrs, ...kids) => node(tag, attrs || {}, kids.flat(9).filter(k => k != null));
  page.Event = class { constructor(type) { this.type = type; } };
  Object.assign(page.document, {querySelectorAll:() => [], querySelector:() => null, activeElement:null});
  page.fetch = url => new Promise(done => { answers[new URL(url, 'http://x').searchParams.get('q')] = (...labels) =>
    done({ok:true, json:async () => ({groups:[{name:'Tickets', items:labels.map(label => ({kind:'ticket', id:label, label}))}]})}); });
  const field = node('textarea'), form = node('form'), host = node();
  host.querySelector = () => form;
  c.chatUi.open = 'chat';
  vm.runInContext('chatBoxMounted', page)('chat', {field}, host);
  return {field, answers, rest:() => new Promise(done => setImmediate(done)),
    type(text) { field.value = text; field.selectionStart = text.length; field.dispatchEvent({type:'input'}); },
    press(key) { let kept = false; host.dispatchEvent({type:'keydown', key, target:field, preventDefault() { kept = true; }, stopPropagation() {}}); return kept; }};
}

test('ORCH-4875: Enter waits for the list of what is typed now, and never picks from the one before', async () => {
  const b = pickBox();
  b.type('@l'); b.answers.l('ORCH-1'); await b.rest();
  b.type('@lunch');
  assert.equal(b.press('Enter'), true, 'the message is not sent');
  assert.equal(b.field.value, '@lunch', 'nothing of the older list is picked');
  b.answers.lunch('ORCH-2'); await b.rest();
  assert.equal(b.field.value, '@ORCH-2 ');
  // typing on takes the waiting Enter back; the next Enter picks as always
  b.type('@x'); b.press('Enter'); b.type('@xy');
  b.answers.x('ORCH-3'); b.answers.xy('ORCH-4', 'ORCH-5'); await b.rest();
  assert.equal(b.field.value, '@xy');
  b.press('ArrowDown'); b.press('Enter');
  assert.equal(b.field.value, '@ORCH-5 ');
  // no match: the first Enter only shows that nothing was found, the next one is the box's own (it sends)
  b.type('@noon'); assert.equal(b.press('Enter'), true);
  b.answers.noon(); await b.rest();
  assert.equal(b.field.value, '@noon');
  assert.equal(b.press('Enter'), false);
});

// ORCH-6356: next steps under the newest ticket card, once the ticket is Done
function nextCtx({status = 'done', addons = [{name:'publish'}, {name:'relay'}], messages} = {}) {
  const ref = {kind:'ticket', id:'t_venue1', key:'PIL-14', title:'Compare three venues'};
  const c = context({chats:[{id:'m_venue00000000000a', title:'Venues', last_at:'2026-12-20T10:00:00Z', count:2}],
    messages:messages || [{id:'m_venue00000000000a', chat:'m_venue00000000000a', by:'you', text:'Compare venues', at:'2026-12-20T09:00:00Z'},
      {id:'m_venue00000000000b', chat:'m_venue00000000000a', by:'helper', text:'Ready.', at:'2026-12-20T10:00:00Z', refs:[ref]}]}, '#chat/m_venue00000000000a');
  c.chatUi.open = 'chat'; c.state.addons = addons;
  vm.runInContext(`ticketOf = id => id === 't_venue1' ? {id, key:'PIL-14', status:${JSON.stringify(status)}} : null; toast = []; window.orch = {toast:t => toast.push(t)};
    clickNext = data => hcClick({preventDefault(){}, target:{closest:() => ({dataset:data, closest:() => ({}), getAttribute:() => null})}});
    box = {value:'', dispatchEvent(){}, focus(){}}; Event = class {}; document.querySelectorAll = () => []; command = false; document.querySelector = q => command && /cmd-off|composer-command/.test(q) ? {click(){}} : null; hcUi.box = {composer:{field:box}};`, Object.getPrototypeOf(c));
  return c;
}
const nextRow = (c, id = 'm_venue00000000000b') => c.hcNextRow(c.state.chat.messages.find(m => m.id === id));
const labels = row => nodes(row, n => n.attrs?.['data-hc'] === 'next').map(n => n.textContent);

test('ORCH-6356: two next steps show only once the ticket is Done, and only for parts that are on', () => {
  assert.equal(nextRow(nextCtx({status:'review'})), null);
  assert.deepEqual(labels(nextRow(nextCtx())), ['Share by link', 'Collect answers']);
  assert.deepEqual(labels(nextRow(nextCtx({addons:[{name:'publish'}]}))), ['Share by link', 'Make it a page']);
  assert.deepEqual(labels(nextRow(nextCtx({addons:[{name:'relay'}]}))), ['Make it a page', 'Make it a table']);
  assert.equal(nextRow(nextCtx(), 'm_venue00000000000a'), null, 'never under your own message');
});

test('ORCH-6356: a click only writes the ask into the box, once, and keeps what is typed', async () => {
  const c = nextCtx(), step = nodes(nextRow(c), n => n.attrs?.['data-hc'] === 'next')[0].attrs;
  c.box.value = 'Thanks!';
  const data = {hc:'next', id:step['data-id'], text:step['data-text']};
  await c.clickNext(data); await c.clickNext(data);
  assert.equal(c.box.value, 'Thanks!\n\nGive me a private link to the result of PIL-14 that I can send. Only people with the link should see it.');
  assert.match(nextRow(c).textContent, /Nothing happens until you press Send/);
  c.box.value = '';
  assert.doesNotMatch(nextRow(c).textContent, /Nothing happens/, 'sent or taken out: the line goes');
  vm.runInContext('command = true', Object.getPrototypeOf(c));
  await c.clickNext(data);
  assert.equal(c.box.value, '', 'never onto a command line');
});

test('ORCH-6356: x hides them for this ticket, the menu turns them off and on again', async () => {
  const c = nextCtx();
  await c.clickNext({hc:'next-hide', id:'t_venue1'});
  assert.equal(nextRow(c), null);
  await c.clickNext({hc:'next-never'}); await c.clickNext({hc:'next-never'});
  assert.deepEqual(labels(nextRow(c)), ['Share by link', 'Collect answers']);
  await c.clickNext({hc:'next-never'});
  assert.equal(nextRow(c), null);
  assert.match(nodes(c.hcMenu('m_venue00000000000a', {}), n => n.attrs?.['data-hc'] === 'next-never')[0].textContent, /Show next steps again/);
});

test('ORCH-6356: a proposal that was made into a ticket gets them too', () => {
  const made = {kind:'proposal', title:'Compare three venues', made:{id:'t_venue1', key:'PIL-14'}};
  const c = nextCtx({messages:[{id:'m_venue00000000000a', chat:'m_venue00000000000a', by:'you', text:'Compare', at:'2026-12-20T09:00:00Z'},
    {id:'m_venue00000000000b', chat:'m_venue00000000000a', by:'helper', text:'Shall I?', at:'2026-12-20T10:00:00Z', refs:[made]}]});
  assert.equal(labels(nextRow(c)).length, 2);
});
