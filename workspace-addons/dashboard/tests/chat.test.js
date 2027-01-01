const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
function context() {
  const h = (tag, attrs, ...children) => ({tag, attrs, style:{}, children:children.flat(Infinity).filter(c => c != null),
    append(...nodes){this.children.push(...nodes);}, prepend(...nodes){this.children.unshift(...nodes);},
    addEventListener(){}, get textContent(){return this.children.map(c => typeof c === 'object' ? c.textContent : c).join('');}});
  const c = vm.createContext({h, heading:(title, sub = '') => h('header', {className:'page-heading'}, h('div', {}, h('h1', {}, title), sub ? h('p', {className:'muted'}, sub) : null)), fragment:(...children) => h('fragment', {}, children),
    array:v => Array.isArray(v) ? v : [], clean:v => String(v || ''), snapshot:false,
    state:{workspace:'Fish', chat:{messages:[]}}, ticketOf:() => null, time:() => '', date:v => v,
    MutationObserver:class {observe(){}}, document:{documentElement:{}}, CSS:{supports:() => false},
    iconEl:() => null, window:{addEventListener(){}}, location:{hash:''}, render(){}, setTimeout:() => 0});
  vm.runInContext(fs.readFileSync(require('node:path').join(__dirname, '../src/orch_dashboard/web/pages/chat.js'), 'utf8'), c);
  return c;
}
test('proposal offers a person Make ticket, then the same ticket card as every other ticket', () => {
  const c = context();
  const card = c.chatRefs([{kind:'proposal', title:'Fish'}], 'message-m_abcdefghij', 'm_abcdefghij')[0];
  assert.equal(card.tag, 'button');
  assert.equal(card.attrs['data-id'], 'm_abcdefghij');
  assert.match(JSON.stringify(card), /Make ticket: Fish/);
  c.window.DashHelpers = {statusWord:s => ({open:'Not started'}[s] || s)};
  c.ticketOf = id => id === 't_fish' ? {id:'t_fish', key:'FS-1', status:'open', title:'Fish', questions:[]} : null;
  const made = c.chatRefs([{kind:'proposal', title:'Fish', made:{id:'t_fish', key:'FS-1'}}], 'x')[0];
  const ticket = c.chatRefs([{kind:'ticket', id:'t_fish', key:'FS-1', title:'Fish'}], 'x')[0];
  assert.equal(made.tag, 'article'); assert.equal(made.attrs.className, ticket.attrs.className);
  assert.equal(nodes(made, n => n.tag === 'a')[0].attrs.href, '#ticket/t_fish');
  assert.equal(nodes(made, n => /chat-status/.test(n.attrs?.className || ''))[0].textContent, 'Not started');
  assert.equal(nodes(made, n => n.tag === 'details').length, 0, 'no Details toggle: the key is shown');
  assert.match(made.textContent, /FS-1/);
  c.snapshot = true;
  assert.equal(c.chatRefs([{kind:'proposal',title:'Fish'}], 'x')[0].attrs.disabled, true);
});
// ORCH-5393: docs/wording.md says Link, never Reference: a link card without a title says Link.
test('a link card without a title says Link', () => {
  const c = context(); c.URL = URL;
  const card = c.chatRefs([{kind:'reference', url:'https://example.org/a'}], 'x')[0];
  assert.equal(card.tag, 'a');
  assert.match(card.textContent, /^Link/);
  assert.doesNotMatch(card.textContent, /Reference/);
});
// ORCH-1812: Make ticket only makes a Backlog ticket; its card has the one Start (pages/start.js) until a helper ran.
test('a made ticket card offers Start helper until a helper ran', () => {
  const c = context(), real = require('../src/orch_dashboard/web/helpers.js');
  c.window.DashHelpers = {statusWord:s => s, agentLine:real.agentLine};
  c.startHost = (t, key) => c.h('span', {className:'start-host', 'data-start-host':t.id, 'data-key':key});
  let fish = {id:'t_fish', key:'FS-1', status:'open', title:'Fish', questions:[]};
  c.ticketOf = id => id === 't_fish' ? fish : null;
  const made = () => c.chatRefs([{kind:'proposal', title:'Fish', made:{id:'t_fish', key:'FS-1'}}], 'x')[0];
  const hosts = card => nodes(card, n => n.attrs?.['data-start-host'] === 't_fish');
  assert.equal(hosts(made()).length, 1);
  assert.equal(hosts(made())[0].attrs['data-key'], 'x-ref-0-start');
  c.state.runs = {t_fish:{running:true, state:'alive', claim:{}}};
  assert.equal(hosts(made()).length, 0);
  c.state.runs = {};
  fish = {...fish, sessions:[{id:'s1', last_used:new Date().toISOString()}]};
  assert.equal(hosts(made()).length, 0);
  fish = {...fish, sessions:[], status:'done'};
  assert.equal(hosts(made()).length, 0);
  fish = {...fish, status:'open'};
  assert.equal(hosts(c.chatRefs([{kind:'ticket', id:'t_fish', key:'FS-1', title:'Fish'}], 'x')[0]).length, 0);
  assert.equal(hosts(c.chatRefs([{kind:'proposal', title:'Fish', made:{id:'t_fish', key:'FS-1'}}], 'x', null, true)[0]).length, 0);
});
// Owner feedback 14 Nov, fb25: "Ask the helper" opened an empty chat; the history only showed after a reload.
test('Open helper shows the existing helper conversation with its history right away', () => {
  const c = context();
  c.state.chat.messages = [{id:'old', text:'Old'}, {id:'new', text:'Fish', convo_start:true}];
  c.chatOpenAgent();
  assert.equal(c.location.hash, '#chat');
  assert.deepEqual(Array.from(c.chatConversation(), m => m.id), ['old', 'new']);
  assert.doesNotMatch(JSON.stringify(c.chatHeader(null)), /New conversation/);
});
// fb16: "Your helper is working…" for ever when no helper started
test('the line under your message: writing, saved while the helper is not running, not answered yet', () => {
  const c = context();
  const at = new Date(Date.now() - 5 * 60000).toISOString();
  c.state.chat.messages = [{id:'m1', by:'you', text:'hi', at}];
  c.state.services = [{addon:'automation', running:false}];
  let thread = JSON.stringify(c.chatThread(null));
  assert.doesNotMatch(thread, /is writing/);
  assert.match(thread, /Saved\. Your helper reads it when it starts\./);
  assert.match(JSON.stringify(c.chatHeader(null)), /Not running.*"data-action":"start".*Start helper/, 'Start helper sits under the name, outlined');
  c.state.services = [];
  thread = JSON.stringify(c.chatThread(null));
  assert.doesNotMatch(thread, /is writing|"data-action":"start"/);
  assert.match(thread, /has not answered yet/);
  c.state.chat.messages = [{id:'m1', by:'you', text:'hi', at:new Date(Date.now() - 10000).toISOString()}];
  assert.match(JSON.stringify(c.chatThread(null)), /Your helper is writing…/);
  c.state.chat.messages = [{id:'m1', by:'you', text:'hi', at}]; c.state.chat.running = true;
  assert.match(JSON.stringify(c.chatThread(null)), /Your helper is writing…/);
});
test('ORCH-6911: a stopped answer says so and is not called writing; the box shows Stop only while your message is answered', () => {
  const c = context(), at = new Date(Date.now() - 10000).toISOString();
  Object.assign(c.state.chat, {ticket:'t_chat01', running:true, messages:[{id:'m1', by:'you', text:'hi', at}]});
  assert.equal(vm.runInContext("chatWriting('chat')", c), true);
  assert.equal(vm.runInContext("chatWriting('ws_other')", c), false);
  Object.assign(c.state.chat, {running:false, stopped_at:new Date(Date.now() - 2000).toISOString()});
  assert.equal(vm.runInContext("chatWriting('chat')", c), false);
  assert.match(JSON.stringify(c.chatThread(null)), /Stopped\. Write a message to go on\./);
  assert.doesNotMatch(JSON.stringify(c.chatThread(null)), /is writing/);
  c.state.chat.messages.push({id:'m2', by:'you', text:'and now', at:new Date().toISOString()});
  assert.match(JSON.stringify(c.chatThread(null)), /Your helper is writing…/, 'a newer message is on its way');
  Object.assign(c.state.chat, {running:true, messages:[{id:'m1', by:'you', text:'hi', at}, {id:'m3', by:'helper', text:'hello', at}]});
  assert.equal(vm.runInContext("chatWriting('chat')", c), false, 'the answer is there');
});
test('moved conversation renders its banner and header ticket link', () => {
  const c = context();
  c.state.chat.messages = [{id:'m', by:'you', text:'Fish', moved_to:{id:'t_fish',key:'FS-1',title:'Fish'}}];
  const thread = JSON.stringify(c.chatThread(null, null));
  assert.match(thread, /This conversation now belongs to ticket/);
  assert.match(thread, /Open ticket/);
  assert.match(JSON.stringify(c.chatHeader(null)), /FS-1/);
});
test('New chat picker offers your helper, workspaces and your phone; Your phone shows the phone messages', async () => {
  const c = context();
  c.state.chat = {day:'2026-11-11', activity:{}, messages:[{id:'p1', by:'you', via:'phone', text:'From the phone'}, {id:'d1', by:'you', via:'dashboard', text:'At the desk'}]};
  const picker = JSON.stringify(c.chatNewChatRows());
  assert.match(picker, /Your helper/); assert.match(picker, /Your phone/);
  vm.runInContext("chatNewChatPick('phone')", c);
  assert.equal(vm.runInContext('chatUi.filter', c), 'phone');
  assert.match(JSON.stringify(c.chatHeader(null)), /Your phone/);
  vm.runInContext("chatNewChatPick('helper')", c);
  assert.equal(vm.runInContext('chatUi.filter', c), 'all');
});

test('General phone text is rendered before the helper answer', () => {
  const c = context();
  c.state = JSON.parse(fs.readFileSync(require('node:path').join(__dirname, 'fixtures/general-chat.json'), 'utf8'));
  c.state.workspace = 'General';
  const thread = JSON.stringify(c.chatThread(null, null));
  assert.ok(thread.indexOf('What is still open this week?') >= 0);
  assert.ok(thread.indexOf('What is still open this week?') < thread.indexOf('Two tasks remain.'));
  assert.doesNotMatch(thread, /orch relay send|waiting for you\. Answer it/);
});

function nodes(node, predicate) {
  return !node || typeof node !== 'object' ? [] : [
    ...(predicate(node) ? [node] : []), ...node.children.flatMap(child => nodes(child, predicate)),
  ];
}

for (const mode of ['Today', 'agent conversation', 'History day']) {
  test(`real Pilatus day renders every phone bubble before its reply in ${mode}`, async () => {
    const c = context();
    const day = JSON.parse(fs.readFileSync(require('node:path').join(__dirname, 'fixtures/chat-day-pilatus-2026-11-11.json'), 'utf8'));
    c.state = {workspace:'pilatus', chat:day};
    if (mode === 'agent conversation') vm.runInContext('chatUi.agentConversation = true', c);
    if (mode === 'History day') {  // yesterday, scrolled up into the same conversation
      c.fetch = async url => {
        assert.equal(url, '/api/chat/day/' + day.day);
        return {ok:true, json:async () => day};
      };
      c.state = {workspace:'pilatus', chat:{day:'2026-11-12', messages:[]}};
      vm.runInContext('chatDays = {status:"ready", rows:[{day:"' + day.day + '", count:2}]}; chatUi.past = ["' + day.day + '"]', c);
      await c.chatLoad(day.day);
    }
    const page = c.chatPage();
    const logs = nodes(page, n => n.attrs?.role === 'log' && n.attrs['aria-label'] === 'Chat messages');
    assert.equal(logs.length, 1);
    const bubbles = nodes(logs[0], n => n.attrs?.className?.split(' ').includes('chat-message'));
    const ids = bubbles.map(n => n.attrs['data-message-id']);
    const phone = bubbles.find(n => n.attrs['data-message-id'] === 'm_74jdus1swo0w0dsc');
    assert.ok(phone, 'phone message is an ordinary Chat bubble');
    assert.match(phone.attrs.className, /chat-out/);
    assert.ok(nodes(phone, n => /chat-message-text/.test(n.attrs?.className || ''))
      .some(n => n.textContent === 'What is still open this week? [1203]'));
    assert.equal(ids.indexOf('m_kudgohd14g8qumf5'), ids.indexOf('m_74jdus1swo0w0dsc') + 1);
    const expected = mode === 'agent conversation' ? day.messages.slice(-2) : day.messages;
    assert.deepEqual(ids, expected.map(m => m.id));
  });
}

test('header reads Your helper once a message exists, and Send works while the helper is working', () => {
  const c = context();
  vm.runInContext('chatUi.agentConversation = true', c);
  c.state.chat.messages = [{id:'m1', by:'you', text:'hi', at:new Date(Date.now() - 10000).toISOString()}];
  assert.doesNotMatch(JSON.stringify(c.chatHeader(null)), /New conversation/);
  assert.match(JSON.stringify(c.chatHeader(null)), /Your helper/);
  c.state.chat.messages = [];
  assert.match(JSON.stringify(c.chatHeader(null)), /New conversation with your helper/);
  c.state.chat.messages = [{id:'m1', by:'you', text:'hi', at:new Date(Date.now() - 10000).toISOString()}];
  c.state.chat.running = true;
  vm.runInContext("chatUi.agentConversation = false; chatUi.drafts.chat = 'one more thing'", c);
  const thread = c.chatThread(null);
  assert.match(JSON.stringify(thread), /is writing/);
  const send = nodes(thread, n => n.attrs?.['data-key'] === 'send')[0];
  assert.equal(send.attrs.disabled, false);
});

test('orch.say from the shown add-on frame fills the draft; a URL does not; a typed draft is kept', () => {
  const c = context(), frameWin = {};
  c.location = {hash:'#addon/factory', origin:'http://x'};
  c.route = () => ({kind:'page', id:'factory'});
  c.state.addons = [{name:'factory', shipped:true}];
  c.document.querySelector = () => ({contentWindow:frameWin});
  const msg = (text, extra = {}) => ({data:{type:'orch.say', text}, origin:'http://x', source:frameWin, ...extra});
  assert.equal(c.chatSayRequest(msg('Factory: a page\nwith hours\u0007')).text, 'Factory: a page with hours');
  assert.equal(c.chatSayRequest(msg('x'.repeat(900))).text.length, 500);
  assert.equal(c.chatSayRequest(msg('hi', {origin:'http://evil'})), null);
  assert.equal(c.chatSayRequest(msg('hi', {source:{}})), null);
});

// ORCH-2065: Factory's Change in Chat only opens Chat. An empty composer gets the suggestion; a draft you typed stays
// and the suggestion is not added; nothing is ever sent.
test('Change in Chat from Factory opens Chat, keeps a typed draft and never sends', () => {
  const c = context(), frameWin = {}, sent = [];
  c.location = {hash:'#addon/factory', origin:'http://x'};
  c.route = () => ({kind:'page', id:'factory'});
  c.state.addons = [{name:'factory', shipped:true}];
  c.document.querySelector = () => ({contentWindow:frameWin});
  c.fetch = (...a) => { sent.push(a); return Promise.resolve({ok:true, json:async () => ({})}); };
  const ask = 'Factory: I would like Autopilot to answer routine pauses. What would it cover?';
  const msg = {data:{type:'orch.say', text:ask}, origin:'http://x', source:frameWin};
  c.chatSayOpen(msg);
  assert.equal(vm.runInContext('chatUi.drafts.chat', c), ask);
  assert.equal(c.location.hash, '#chat');
  vm.runInContext("chatUi.drafts.chat = 'Milk, eggs, bread'", c);
  c.location.hash = '#addon/factory';
  c.chatSayOpen(msg);
  assert.equal(vm.runInContext('chatUi.drafts.chat', c), 'Milk, eggs, bread');
  assert.equal(c.location.hash, '#chat');
  c.location.hash = '#addon/factory';
  c.chatSayOpen({...msg, origin:'http://evil'});
  assert.equal(c.location.hash, '#addon/factory', 'a foreign message opens nothing');
  assert.deepEqual(sent, []);
});

// ORCH-2171, lane chat-messenger option A: the list, the status line, files, message states, earlier days, empty chat.
test('the list: Chat with New chat, your helper pinned on top with its dot, then groups and finished groups', () => {
  const c = context();
  c.state.chat.messages = [{id:'m1', by:'helper', text:'Draft for the invitation: Thursday 3 December', at:new Date().toISOString()}];
  c.state.groups = {hosted:[], joined:[{id:'g1', title:'Launch', members:[{ws:'ws_a', name:'Sales'}], log:[{id:'x', text:'hi', at:'2026-11-01T10:00:00Z'}]},
    {id:'g2', title:'Old', closed:true, members:[], log:[]}]};
  const list = c.chatList(), text = list.textContent;
  assert.match(text, /^ChatNew chat/);
  const rows = nodes(list, n => /chat-list-row/.test(n.attrs?.className || ''));
  assert.equal(rows[0].attrs['data-id'], 'chat', 'your helper is the first row');
  assert.match(rows[0].attrs.className, /chat-pinned/);
  assert.equal(nodes(rows[0], n => /presence-dot ready/.test(n.attrs?.className || '')).length, 1);
  assert.match(rows[0].textContent, /Draft for the invitation/);
  assert.ok(text.indexOf('Groups') < text.indexOf('Finished groups'));
  assert.doesNotMatch(text, /This workspace|Other workspaces|Earlier/);
});
// ORCH-6634
test('a group another workspace leads shows our own lines as You', () => {
  const c = context();
  const g = c.chatJoinedGroup({id:'g1', host:'ws_a', title:'Launch', members:[{ws:'ws_a', name:'Sales', host:true}, {ws:'ws_me', name:'Studio'}], log:[
    {id:'x', seq:1, by:'ws_a', shown:'Sales helper', text:'How many lamps?', at:'2026-11-01T10:00:00Z'},
    {id:'y', seq:2, by:'ws_me', shown:'You', you:true, text:'Three', at:'2026-11-01T10:01:00Z'},
    {id:'z', seq:3, by:'ws_a', shown:'Sales helper', you:'yes', text:'Thanks', at:'2026-11-01T10:02:00Z'}]});
  assert.deepEqual(g.messages.map(m => [m.by, m.name]).join('|'), 'ws,Sales helper|you,You|ws,Sales helper');
  const row = c.chatMessage(g.messages[1], g.messages[0], g, 1, true, 1);
  assert.match(row.attrs.className, /chat-out/);
  assert.match(row.textContent, /You.*Three/);
});
test('two members of a group who write right after each other each stand under their own name (ORCH-6914)', () => {
  const c = context();
  const at = s => '2026-11-01T10:00:' + s + 'Z';
  c.state.groups = {hosted:[], joined:[{id:'g1', title:'Market day', members:[{ws:'ws_a', name:'Studio'}, {ws:'ws_b', name:'Müller print'}],
    log:[{id:'x1', shown:'Studio', text:'Who brings lamps?', at:at('01')}, {id:'x2', shown:'Müller print', text:'We do', at:at('02')}, {id:'x3', shown:'Müller print', text:'Four', at:at('03')}]}]};
  const heads = nodes(c.chatThread(vm.runInContext('chatGroups()[0]', c)), n => n.attrs?.className === 'thread-line-head').map(n => n.textContent);
  assert.equal(heads.length, 2);
  assert.match(heads[1], /^Müller print/);
});
test('the status line under Your helper: ready, working on a ticket, not running with Start helper, stopped with a fix', () => {
  const c = context();
  const line = () => nodes(c.chatHeader(null), n => n.attrs?.['data-key'] === 'helper-status')[0];
  assert.equal(line().textContent, 'Ready to answer');
  c.tickets = () => [{id:'t_a', key:'PIL-1', title:'Plan the team lunch on Friday', status:'active'}];
  c.window.DashHelpers = {helperRows:(ts) => ts.map(t => ({ticket:t, state:'working', finished:false}))};
  assert.equal(line().textContent, 'Working on Plan the team lunch on Friday');
  c.state.services = [{running:false}];
  assert.match(line().textContent, /^Not running/);
  assert.equal(nodes(line(), n => n.attrs?.['data-action'] === 'start')[0].attrs.className, 'btn outline sm', 'starting is never the filled button');
  c.window.DashHelpers.helperStartReason = () => 'The Claude sign-in stopped working.';
  assert.match(line().textContent, /^Stopped · The Claude sign-in stopped working/);
  assert.doesNotMatch(line().textContent, /See what to fix/, 'ORCH-3732: the action is once, in the banner by the message box');
  // ORCH-3402: a helper never signed in here stopped nothing; ORCH-3732: the banner by the message box says the one
  // sentence of every page with its Sign in, the header only the state
  c.window.DashHelpers = {...require('../src/orch_dashboard/web/helpers.js'), helperRows:() => []};
  c.state.services = [];
  c.state.logins = {items:[{name:'codex', label:'Codex', kind:'login', state:'renew', worked:false, helper:'codex', chosen:true, sign_in:'codex login'}]};
  assert.match(line().textContent, /^Not signed in yet$/);
  assert.equal(require('node:vm').runInContext('chatHelperBlocked()', c), 'Your helper is not signed in yet. Helpers start no new work until you sign in.');
});
test('files on a message are small cards that open the file from the Chat ticket', () => {
  const c = context();
  c.state.chat = {ticket:'t_chat01', messages:[{id:'m1', by:'you', text:'', files:[{name:'agenda q4.docx', size:18432}], at:new Date().toISOString()}]};
  const card = nodes(c.chatThread(null), n => n.attrs?.className === 'file-card')[0];
  assert.equal(card.attrs.href, '/api/file?t=t_chat01&k=artifacts&n=agenda%20q4.docx');
  assert.match(card.textContent, /agenda q4\.docx18 KB/);
  assert.match(c.chatListRow(null).textContent, /You: agenda q4\.docx/);
});
test('a message that did not go out stays with "Not sent" and Try again; the next send goes on', async () => {
  const c = context();
  c.window.orchAct = async () => ({ok:false});
  c.document.querySelector = () => null;
  vm.runInContext("chatUi.drafts.chat = 'Send it to the team'", c);
  const r = await c.chatSend();
  assert.deepEqual(JSON.parse(JSON.stringify(r)), {ok:true, text:''}, 'the box is free again');
  const thread = c.chatThread(null), text = JSON.stringify(thread);
  assert.match(text, /Send it to the team/);
  assert.match(text, /Not sent\. Check the connection\./);
  const retry = nodes(thread, n => n.attrs?.['data-chat-action'] === 'retry-say')[0];
  assert.ok(retry);
  let said = null;
  c.window.orchAct = async (op, args) => { said = [op, args]; return {ok:true}; };
  await c.chatClick({target:{closest:() => ({dataset:{chatAction:'retry-say', id:retry.attrs['data-id']}})}});
  assert.equal(said[0], 'chat.say'); assert.equal(said[1].text, 'Send it to the team');
  assert.doesNotMatch(JSON.stringify(c.chatThread(null)), /Not sent/);
});
test('files go onto the Chat ticket first, then the message names them', async () => {
  const c = context();
  c.state.chat.ticket = 't_chat01';
  const calls = [];
  c.ticketAttachFiles = async (tid, files) => { calls.push(['attach', tid, files.length]); return {ok:true, names:['agenda.docx']}; };
  c.window.orchAct = async (op, args) => { calls.push([op, args]); return {ok:true}; };
  c.document.querySelector = () => null;
  vm.runInContext("chatUi.drafts.chat = 'See attached'; chatUi.outFiles = [{name:'agenda.docx', url:'data:x;base64,AA=='}]", c);
  await c.chatSend();
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [['attach', 't_chat01', 1], ['chat.say', {text:'See attached', files:['agenda.docx']}]]);
});
test('earlier days come back by scrolling up: one button on top, the day under its own line, Today says the fresh start once', async () => {
  const c = context();
  c.state.chat = {day:'2026-11-25', messages:[{id:'m2', by:'you', text:'today', at:new Date().toISOString()}]};
  vm.runInContext('chatDays = {status:"ready", rows:[{day:"2026-11-24", count:1}, {day:"2026-11-20", count:1}]}', c);
  let text = JSON.stringify(c.chatThread(null));
  assert.match(text, /Show earlier messages/);
  assert.match(text, /Your helper starts each day without yesterday’s conversation\./);
  c.document.querySelector = () => null;
  c.fetch = async url => ({ok:true, json:async () => ({day:url.slice(-10), messages:[{id:'m1', by:'helper', text:'from ' + url.slice(-10), at:'2026-11-24T10:00:00Z'}]})});
  await c.chatOlder();
  text = JSON.stringify(c.chatThread(null));
  assert.match(text, /from 2026-11-24/);
  assert.ok(text.indexOf('from 2026-11-24') < text.indexOf('"Today"'));
  assert.match(text, /Show earlier messages/, 'one more day to go');
  await c.chatOlder();
  assert.doesNotMatch(JSON.stringify(c.chatThread(null)), /Show earlier messages/);
});
test('an empty chat is a first message from your helper with three starters, under the Today line', () => {
  const c = context();
  const thread = c.chatThread(null), welcome = nodes(thread, n => n.attrs?.['data-key'] === 'welcome')[0];
  assert.match(welcome.attrs.className, /thread-line/);
  assert.match(welcome.textContent, /Talk it through with your helper/);
  assert.equal(nodes(welcome, n => n.attrs?.['data-chat-action'] === 'prompt').length, 3);
  assert.doesNotMatch(JSON.stringify(thread), /04:00/);
});
test('ORCH-2149: with no helper set up the empty chat offers to set one up, not three starters for a helper that is not there', () => {
  const c = context();
  c.ticketNoHelperTool = () => true;
  const thread = c.chatThread(null), all = JSON.stringify(thread);
  const welcome = nodes(thread, n => n.attrs?.['data-key'] === 'welcome-no-helper')[0];
  assert.match(welcome.textContent, /No helper is set up yet/);
  assert.doesNotMatch(all, /Talk it through with your helper/);
  assert.equal(nodes(thread, n => n.attrs?.['data-chat-action'] === 'prompt').length, 0);
  const link = nodes(welcome, n => n.attrs?.['data-key'] === 'chat-setup-helper')[0];
  assert.equal(link.attrs.href, '#settings/helper'); assert.equal(link.textContent, 'Set up a helper');
  assert.deepEqual({...c.chatPresence()}, {state:'off', text:'Not set up yet'}, 'the header does not say Ready to answer');
  c.ticketNoHelperTool = () => false;
  assert.match(JSON.stringify(c.chatThread(null)), /Talk it through with your helper/, 'a helper is set up: the starters');
});
test('messages are rows: name and time once, the next one by the same writer within five minutes joins it', () => {
  const c = context(), at = n => new Date(Date.now() - n * 60000).toISOString();
  c.state.chat.messages = [{id:'a', by:'helper', text:'one', at:at(20)}, {id:'b', by:'helper', text:'two', at:at(19)}, {id:'c', by:'helper', text:'three', at:at(5)}];
  const rows = nodes(c.chatThread(null), n => /chat-message/.test(n.attrs?.className || '') && n.tag === 'article');
  assert.deepEqual(rows.map(r => /\bcont\b/.test(r.attrs.className)), [false, true, false]);
  assert.match(rows[0].attrs.className, /thread-line/);
});

test('a conversation opened by link scrolls only its list, once per selection', () => {
  const c = context();
  let selected = {getBoundingClientRect:() => ({top:550, bottom:600})};
  const list = {clientHeight:400, scrollTop:0, querySelector:() => selected,
    getBoundingClientRect:() => ({top:100, bottom:500})};
  list.clientHeight = 0;
  c.chatFollowSelection(list);
  assert.equal(list.scrollTop, 0, 'a hidden phone list waits until it is opened');
  list.clientHeight = 400;
  c.chatFollowSelection(list);
  assert.equal(list.scrollTop, 100);
  list.scrollTop = 20;
  c.chatFollowSelection(list);
  assert.equal(list.scrollTop, 20, 'polling preserves manual scrolling');
  selected = {getBoundingClientRect:() => ({top:50, bottom:90})};
  c.chatFollowSelection(list);
  assert.equal(list.scrollTop, -30);
});

test('excerpts use the shared Markdown reader and preserve spaces between blocks', () => {
  const c = context();
  // Exercise the master's renderer with the same small DOM used by the review tests.
  class Node {
    constructor(tag) { this.tag = tag; this.children = []; this.className = ''; }
    append(...items) { this.children.push(...items); }
    set textContent(text) { this.children = [text]; }
    get textContent() { return this.children.map(n => typeof n === 'string' ? n : n.textContent).join(''); }
    querySelectorAll(tags) { return this.children.flatMap(n => typeof n === 'string' ? [] : [...(tags.split(',').includes(n.tag) ? [n] : []), ...n.querySelectorAll(tags)]); }
    setAttribute() {}
  }
  c.document.createElement = tag => new Node(tag);
  c.document.createDocumentFragment = () => new Node("fragment");
  vm.runInContext(fs.readFileSync(require('node:path').join(__dirname, '../../../workspace/src/orch_ui/static/fileviewer.js'), 'utf8'), c);
  assert.equal(c.chatExcerpt('**Ready** for *review*.\n\n- First\n- Second'), 'Ready for review. First Second');
});
// ORCH-3060 (owner pick: draft A): a quiet line under each sorted item with Move; one card for an unsure item.
test('a sorted item shows where it went and why, best guess only for a guess, and Move', () => {
  const c = context();
  const m = {id:'m_a', by:'you', via:'phone', at:'2026-12-08T10:00:00Z', text:'book the Linde',
    sorted:{id:'m_a', where:{kind:'ticket', id:'t_lunch', key:'PIL-7', title:'Team lunch at the Linde'}, why:'the file mentions the Linde', best_guess:true, read_by:[{kind:'ticket', id:'t_lunch', key:'PIL-7'}], moved:0, by_you:false}};
  const line = c.chatSorted(m, false);
  assert.match(line.textContent, /→ Added to Team lunch at the Linde · PIL-7 · the file mentions the Linde best guess · its helper has read it/);
  assert.equal(nodes(line, n => n.tag === 'a')[0].attrs.href, '#ticket/t_lunch');
  const move = nodes(line, n => n.attrs?.['data-chat-action'] === 'move-pick')[0];
  assert.equal(move.attrs['data-id'], 'm_a');
  const plain = c.chatSorted({...m, sorted:{...m.sorted, best_guess:false, why:'you named it', read_by:[]}}, false);
  assert.doesNotMatch(plain.textContent, /best guess|read it/);
  assert.equal(nodes(c.chatSorted(m, true), n => n.attrs?.['data-chat-action'] === 'move-pick').length, 0, 'a shared copy has no Move');
});
test('ORCH-5528: a refused Move says why in orch\'s own words; no words gives the plain line', async () => {
  const c = context(), said = [];
  c.window.orch = {toast:(...a) => said.push(a)};
  c.window.orchAct = async () => ({ok:false, status:409, text:'TC-1 is closed. Open it again first, or pick another ticket: orch ticket list'});
  await c.chatMove('m_a', 't_lunch', 'Team lunch');
  c.window.orchAct = async () => ({ok:false});
  await c.chatMove('m_a', 't_lunch', 'Team lunch');
  c.window.orchAct = async () => { throw new Error('gone'); };
  await c.chatMove('m_a', 't_lunch', 'Team lunch');
  assert.deepEqual(said.map(a => [a[0], a[1]]), [
    ['TC-1 is closed. Open it again first, or pick another ticket: orch ticket list', 'error'],
    ['Could not move it. Try again.', 'error'], ['Could not move it. Try again.', 'error']]);
});
test('an unsure item gets one card with up to three tickets, New ticket and Keep in Chat, and the needs-you chip', () => {
  const c = context();
  const opts = [1, 2, 3, 4].map(n => ({kind:'ticket', id:'t_' + n, key:'PIL-' + n, title:'Ticket ' + n}));
  const m = {id:'m_b', by:'you', via:'phone', at:'2026-12-08T10:00:00Z', text:'budget',
    sorted:{id:'m_b', where:{kind:'chat'}, why:'orch is not sure', best_guess:true, unsure:{options:opts, guess_why:'mentions the budget'}, read_by:[]}};
  const card = c.chatSorted(m, false);
  assert.match(card.textContent, /Where does this go\?/);
  const moves = nodes(card, n => n.attrs?.['data-chat-action'] === 'move');
  assert.deepEqual(moves.map(b => b.attrs['data-to']), ['t_1', 't_2', 't_3', 'new', 'chat']);
  assert.equal(moves.filter(b => /primary/.test(b.attrs.className)).length, 0, 'not sure: no answer is filled');
  // ORCH-3471: the ticket key in each button keeps to one line at 390 (the kit's .key does not wrap)
  const keys = nodes(card, n => /\bkey\b/.test(n.attrs?.className || ''));
  assert.deepEqual(keys.map(k => k.textContent), ['· PIL-1', '· PIL-2', '· PIL-3']);
  c.state.chat.messages = [m, {id:'m_c', by:'you', text:'hi'}];
  assert.equal(c.chatNeedsYou(c.state.chat.messages), 1);
  const box = c.chatComposer(null);
  const chip = nodes(box, n => n.attrs?.['data-chat-action'] === 'jump-unsure');
  assert.equal(chip.length, 1); assert.match(chip[0].textContent, /1 needs you/);
});
// ORCH-3929: a sent message shows in the thread at once, dimmed, with "Sending"
test('a message just sent is a pending row with its text and a Sending state', () => {
  const c = context();
  const row = c.chatPendingRow({id:'out-1', text:'hello there', files:[], at:'2026-12-11T10:00:00Z'});
  assert.match(row.textContent, /hello there/);
  assert.match(row.textContent, /Sending/);
});
test('a sent message row says Sent until the thread lists the same words, then goes', () => {
  const c = context(), ui = vm.runInContext('chatUi', c);
  ui.outgoing.set('chat', {id:'out-2', text:'hi', files:[], at:'2026-12-11T10:00:00Z', sent:true});
  assert.match(c.chatOutgoing('chat', [])[0].textContent, /Sent/);
  assert.equal(c.chatOutgoing('chat', [{by:'you', text:'hi', at:'2026-12-11T10:00:01Z'}]), null);
  assert.equal(ui.outgoing.has('chat'), false);
});
// ORCH-3707: Send kept the box open; what was typed during the send is never wiped, and another chat's box is left alone.
test('words typed while a message is being sent stay in the box', async () => {
  const c = context();
  let release;
  c.window.orchAct = () => new Promise(r => { release = r; });
  const box = {value:'a', style:{height:'40px'}, getAttribute:k => (k === 'data-thread' ? 'chat' : null)};
  const other = {value:'a', style:{}, getAttribute:k => (k === 'data-thread' ? 'g_other' : null)};
  c.document.querySelector = () => null;
  c.document.querySelectorAll = () => [other, box];
  vm.runInContext("chatUi.drafts.chat = 'a'", c);
  const sending = c.chatSend();
  vm.runInContext("chatUi.drafts.chat = 'a b'", c); box.value = 'a b';  // typed before the answer
  release({ok:true});
  await sending;
  assert.equal(vm.runInContext('chatUi.drafts.chat', c), 'a b');
  assert.equal(box.value, 'a b');
  // unchanged during the send: this thread's box is cleared, never another one
  vm.runInContext("chatUi.drafts.chat = 'next'", c); box.value = 'next';
  const again = c.chatSend(); release({ok:true}); await again;
  assert.equal(vm.runInContext('chatUi.drafts.chat', c), '');
  assert.equal(box.value, ''); assert.equal(other.value, 'a');
});
// ORCH-4590: a connection or key card. The value is never in the card until Show; Copy never puts it on the page.
test('a connection card hides its password until Show, Copy never shows it, Delete asks first', async () => {
  const c = context();
  c.URL = URL; c.CSS = {supports:() => false, escape:v => v}; c.chatFocus = () => {};
  const ref = {kind:'connection', id:'ck_0123456789abcdef', card:'screen', title:'Remote screen', state:'ready', label:'Password',
    rows:[['Address', 'vnc://test-machine.example:5901'], ['User', 'demo-user']]};
  const card = () => c.chatRefs([ref], 'm')[0];
  const by = (n, what) => nodes(n, x => x.attrs?.['data-chat-key'] === what)[0];
  const press = n => c.chatKeyClick({dataset:{id:n.attrs['data-id'], chatKey:n.attrs['data-chat-key'], title:n.attrs['data-title'], value:n.attrs['data-value']}});
  assert.equal(card().attrs['data-state'], 'ready');
  assert.match(card().textContent, /demo-user/); assert.match(card().textContent, /••••/);
  assert.doesNotMatch(card().textContent, /not-a-real-password/);
  assert.equal(nodes(card(), n => n.tag === 'a' && /^vnc:/.test(n.attrs?.href || '')).length, 1, 'Open on the address');
  const asked = [];
  c.fetch = async (path, init) => { asked.push([path, JSON.parse(init.body)]); return {ok:true, json:async () => ({value:'not-a-real-password'})}; };
  let copied = null;
  c.UI = {copyText:async v => { copied = v; return true; }};
  c.window.DashHelpers = {answerText:(s, t) => t};
  c.setInterval = () => 1; c.clearInterval = () => {};
  await press(by(card(), 'copy'));
  assert.equal(copied, 'not-a-real-password');
  assert.doesNotMatch(card().textContent, /not-a-real-password/, 'Copy does not show it');
  await press(by(card(), 'show'));
  assert.deepEqual(asked.map(a => a[1].how), ['copy', 'show']); assert.equal(asked[0][0], '/api/chat/key');
  assert.match(card().textContent, /not-a-real-password/); assert.match(card().textContent, /Hide/);
  await press(by(card(), 'show'));
  assert.doesNotMatch(card().textContent, /not-a-real-password/, 'Hide drops it at once');
  c.document.querySelector = () => null;
  await press(by(card(), 'delete'));
  assert.ok(by(card(), 'delete-yes') && by(card(), 'delete-no'), 'it asks first');
  let op = null;
  c.window.orchAct = async (o, a) => { op = [o, a]; return {ok:true}; };
  await press(by(card(), 'delete-yes'));
  assert.deepEqual(JSON.parse(JSON.stringify(op)), ['chat.key.delete', {id:'ck_0123456789abcdef'}]);
  const gone = c.chatRefs([{...ref, state:'deleted', undo_until:Date.now() / 1000 + 50}], 'm')[0];
  assert.ok(by(gone, 'undo')); assert.equal(nodes(gone, n => n.tag === 'dl').length, 0);
  const ended = c.chatRefs([{...ref, state:'ended'}], 'm')[0];
  assert.match(ended.textContent, /Ended/); assert.match(ended.textContent, /No longer valid/);
  assert.ok(by(ended, 'new')); assert.equal(by(ended, 'show'), undefined);
});

test('ORCH-5159: a ticket that only waits says Waiting in Chat, on its card and in the New chat list', () => {
  const c = context();
  const fish = {id:'t_fish', key:'FS-1', status:'waiting', title:'Fish', questions:[]};
  c.window.DashHelpers = {statusWord:s => s === 'waiting' ? 'Needs you' : s};
  c.ticketOf = () => fish;
  c.statusWord = t => t.status === 'waiting' && !t.questions.length ? 'Waiting' : 'Needs you';  // app.js: the ticket's own chip
  const card = c.chatRefs([{kind:'ticket', id:'t_fish', key:'FS-1', title:'Fish'}], 'x')[0];
  assert.match(card.textContent, /Waiting/);
  assert.doesNotMatch(card.textContent, /Needs you/);
  assert.equal(vm.runInContext('chatStatusWord', c)(fish), 'Waiting');
  assert.equal(vm.runInContext('chatStatusWord', c)(null), '');
  const src = fs.readFileSync(require('node:path').join(__dirname,'../src/orch_dashboard/web/pages/chat.js'), 'utf8');
  assert.equal(src.split('DashHelpers.statusWord(').length - 1, 1, 'every place in Chat asks chatStatusWord');
});

// ORCH-6913: a group that asks this workspace has a box to answer it, sent as the answer to that very question
test('a joined group with an open question: no "read here" line, one box "Your answer to Studio", sent with the digest', async () => {
  const c = context();
  const g = {id:'grp_t_view01', host:'ws_studio', title:'Your view: Online booking page · Build', members:[{ws:'ws_studio', name:'Studio', host:true}, {ws:'ws_me', name:'Printshop'}],
    log:[{id:'m1', at:'2026-11-01T09:45:00Z', shown:'Studio', text:'What would you change before this ships?'}],
    asks:{ticket:'t_ask001', question:'q1', digest:'d1', text:'What would you change before this ships?'}};
  c.state.groups = {hosted:[], joined:[g]};
  vm.runInContext("chatUi.open = 'grp_t_view01'", c);
  const thread = () => c.chatThread(vm.runInContext('chatGroup()', c));
  assert.doesNotMatch(thread().textContent, /You can read here/);
  assert.equal(nodes(thread(), n => n.attrs?.['aria-label'] === 'Your answer to Studio').length, 1);
  const sent = []; c.window.orchAct = async (op, args) => { sent.push([op, {...args}]); return {ok:true}; };
  vm.runInContext("chatUi.drafts['grp_t_view01'] = 'A bigger date field'", c);
  await c.chatSend();
  assert.deepEqual(sent, [['answer', {ticket:'t_ask001', question:'q1', answer:'A bigger date field', digest:'d1'}]]);
  g.asks = null; g.log.push({id:'m2', at:'2026-11-01T09:50:00Z', shown:'Printshop', you:true, text:'A bigger date field'});
  assert.match(thread().textContent, /You can read here\. Write in Studio\./, 'nothing is asked any more');
  assert.match(thread().textContent, /You.*A bigger date field/);
});
