const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');
const WS = 'ws_abcdefghij';
function context(more = {}) {
  const h = (tag, attrs = {}, ...children) => ({tag, attrs, children:children.flat(Infinity).filter(c => c != null),
    style:{}, classList:{add(){}}, append(...nodes){this.children.push(...nodes);}, prepend(...nodes){this.children.unshift(...nodes);},
    addEventListener(){}, querySelector(){return null;}, get textContent(){return JSON.stringify(this.children);}});
  const events = {};
  const c = vm.createContext({iconEl:() => null, crypto:require('node:crypto').webcrypto, setTimeout:() => 1, clearTimeout(){}, h, fragment:(...children) => h('fragment', {}, ...children),
    array:v => Array.isArray(v) ? v : [], clean:v => String(v || ''), state:{}, snapshot:false,
    CSS:{supports:() => false}, time:() => '', date:() => '', ticketOf:() => null,
    location:{hash:'#chat/' + WS}, history:{replaceState(){}}, route:() => ({kind:'chat'}), render(){},
    MutationObserver:class {observe(){}}, document:{documentElement:{}, querySelector:() => null},
    window:{addEventListener:(name, fn) => events[name] = fn, orch:{open(){}, close:async () => {}, toast(){}}},
    fetch:async url => ({ok:true, json:async () => url.endsWith('contacts') ? [{ws:WS,name:'Home',can:{chat:true,files:true}}] : {ws:WS,messages:[]}}),
    dialog:() => ({d:h('dialog'), actions:h('div')}), ...more});
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/chat.js'), 'utf8'), c);
  vm.runInContext(`chatDm.contacts = [{ws:'${WS}',name:'Home',can:{chat:true,files:true}}]; chatUi.open = '${WS}';`, c);
  return c;
}
test('DM renders safe text, delivery states, read-only permissions and workspace rows', () => {
  const c = context();
  vm.runInContext(`chatDm.threads.set('${WS}', {messages:[{id:'1',by:'you',text:'<script>hello</script>',state:'sending'},
    {id:'3',by:'you',text:'failed',state:'failed'}, {id:'4',by:'${WS}',text:'reply'}, {id:'2',by:'you',text:'ok',state:'delivered'}]});`, c);
  let view = JSON.stringify(c.chatDmThread());
  // one plain line under your own message when it says something: sending, not sent (Try again), delivered (the last)
  assert.match(view, /Sending…/); assert.match(view, /Delivered/); assert.doesNotMatch(view, /helper answers/); assert.match(view, /Not sent\. Check the connection\./);
  assert.match(view, /<script>hello<\/script>/); assert.match(view, /Try again/);
  assert.match(JSON.stringify(c.chatList()), /row-ws_/);
  vm.runInContext('chatDm.contacts[0].can.chat = false', c);
  assert.doesNotMatch(JSON.stringify(c.chatDmThread()), /textarea/);
});
test('ORCH-6586: a text another person of this workspace wrote says their name, your own says You', () => {
  const c = context({state:{me:'human:pw.p_bbbbbbbbbbbb', login:'lume', people:{}}});
  c.window.DashHelpers = require('../src/orch_dashboard/web/helpers.js');
  c.window.DashHelpers.setPersonNames({'pw.p_aaaaaaaaaaaa':'Anna', 'pw.p_bbbbbbbbbbbb':'Lea'});
  try {
    const who = m => c.chatDmWho(m, 'Printshop');
    assert.deepEqual({...who({by:'you', who:'human:pw.p_aaaaaaaaaaaa'})}, {mine:true, name:'Anna', helper:false});
    assert.equal(who({by:'you', who:'human:pw.p_bbbbbbbbbbbb'}).name, 'You');
    c.state.me = 'Lea';  // a browser signed in as a person: the page knows the name, not the id (people.js)
    assert.equal(who({by:'you', who:'human:pw.p_bbbbbbbbbbbb'}).name, 'You');
    assert.equal(who({by:'you', who:'human:lume'}).name, 'Lume', 'the owner of the computer is not Lea');
    assert.equal(who({by:'you'}).name, 'You', 'an older text does not say who');
    vm.runInContext(`chatDm.threads.set('${WS}', {messages:[{id:'1',by:'you',who:'human:pw.p_aaaaaaaaaaaa',at:'2026-12-28T14:03:00Z',text:'We need 200 flyers',state:'delivered'},
      {id:'2',by:'you',who:'human:pw.p_bbbbbbbbbbbb',at:'2026-12-28T14:04:00Z',text:'On thick paper',state:'delivered'}]});`, c);
    vm.runInContext(`chatDm.threads.get('${WS}').messages.reverse()`, c);
    assert.match(JSON.stringify(c.chatDmRow(vm.runInContext('chatDm.contacts[0]', c))), /Anna: We need/, 'the list says the same name');
    vm.runInContext(`chatDm.threads.get('${WS}').messages.reverse()`, c);
    const view = JSON.stringify(c.chatDmThread());
    assert.ok(view.indexOf('"Anna"') < view.indexOf('We need 200 flyers') && view.indexOf('"You"') > view.indexOf('We need 200 flyers'), 'two heads, not one group');
  } finally { c.window.DashHelpers.setPersonNames({}); }
});
test('send is optimistic and preserves drafts across thread switches', async () => {
  const c = context(); let finish;
  c.window.orchAct = op => op === 'chat.sync_ws' ? Promise.resolve({ok:true}) : new Promise(resolve => {finish = resolve;});
  vm.runInContext(`chatUi.drafts['${WS}'] = 'hello';`, c);
  const sending = c.chatSend();
  assert.match(JSON.stringify(c.chatDmThread()), /hello/);
  assert.match(JSON.stringify(c.chatDmThread()), /Sending…/);
  vm.runInContext(`chatUi.open = 'ws_0123456789'; chatUi.drafts[chatUi.open] = 'another draft';`, c);
  finish({ok:true,state:{chat_dm_result:{id:'m_accepted',by:'you',text:'hello',state:'delivered'}}});
  await sending;
  assert.equal(vm.runInContext('chatUi.drafts[chatUi.open]', c), 'another draft');
  assert.equal(vm.runInContext(`chatDmMessages('${WS}')[0].state`, c), 'delivered');
});
test('failed send offers retry, deep links select the workspace', async () => {
  const c = context();
  c.window.orchAct = async () => ({ok:false});
  await c.chatDmSend('hello');
  assert.equal(vm.runInContext(`chatDmMessages('${WS}')[0].state`, c), 'failed');
  vm.runInContext("chatUi.open = 'chat'", c);
  c.chatDmRoute();
  assert.equal(vm.runInContext('chatUi.open', c), WS);
});

test('DM refresh reads contacts and only the open thread (the server imports first), and throttles state events', async () => {
  const c = context(), calls = [], timers = [];
  let now = 10000;
  c.Date = {now:() => now};
  c.setTimeout = (fn, delay) => {timers.push({fn, delay}); return timers.length;};
  c.clearTimeout = () => {};
  c.window.orchAct = async op => {calls.push(op); return {ok:true};};
  c.fetch = async url => {
    calls.push(url);
    return {ok:true, json:async () => url.endsWith('contacts') ?
      [{ws:WS,name:'Home'}, {ws:'ws_0123456789',name:'Other'}] : {ws:WS,messages:[]}};
  };
  await c.chatDmLoad();
  assert.deepEqual(calls, ['/api/chat/contacts', '/api/chat/thread/' + WS]);
  for (let i = 0; i < 20; i++) c.chatDmRoute();
  assert.equal(calls.length, 2);
  assert.equal(timers.length, 1);
  assert.equal(timers[0].delay, 2000);
  now += 2000;
  timers[0].fn();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls.length, 4);
});

test('retry sends the persisted failed id to the server', async () => {
  const c = context();
  let sent;
  vm.runInContext(`chatDm.threads.set('${WS}', {messages:[{id:'m_abcdefghijklmnop',by:'you',text:'again',state:'failed'}]}); chatDm.lastFetch = Date.now();`, c);
  c.window.orchAct = async (op, args) => {
    if (op === 'chat.sync_ws') return {ok:true};
    sent = {op, ...args};
    return {ok:true,state:{chat_dm_result:{id:'m_0123456789abcdef',by:'you',text:'again',state:'sending'}}};
  };
  await c.chatDmSend('again', 'm_abcdefghijklmnop');
  assert.equal(sent.op, 'chat.send_ws');
  assert.equal(sent.retry, 'm_abcdefghijklmnop');
  assert.equal(vm.runInContext(`chatDmMessages('${WS}').some(m => m.id === 'm_abcdefghijklmnop')`, c), false);
});

for (const stored of [false, true]) test(`lost response reconciles, stored=${stored}`, async () => {
  const c = context(); let sent;
  c.window.orchAct = async (op, args) => {
    if (op === 'chat.sync_ws') return {ok:true};
    sent = args;
    assert.equal(vm.runInContext(`chatDmMessages('${WS}')[0].id`, c), args.client_id);
    throw new Error('lost response');
  };
  c.fetch = async url => ({ok:true,json:async () => url.endsWith('contacts') ?
    [{ws:WS,name:'Home',can:{chat:true}}] : {messages:stored ? [{id:sent.client_id,text:'keep me',state:'delivered'}] : []}});
  await c.chatDmSend('keep me');
  assert.match(sent.client_id, /^m_[a-z0-9]{16}$/);
  if (stored) assert.equal(vm.runInContext(`chatDm.pending.get('${WS}').length`, c), 0);
  assert.equal(vm.runInContext(`chatDmMessages('${WS}').length`, c), 1);
  assert.equal(vm.runInContext(`chatDmMessages('${WS}')[0].state`, c), stored ? 'delivered' : 'failed');
  assert.equal(vm.runInContext(`chatDmMessages('${WS}')[0].text`, c), 'keep me');
  if (!stored) {
    const id = sent.client_id;
    await c.chatDmSend('keep me', id);
    assert.equal(sent.client_id, id);
    assert.equal(sent.retry, undefined);
  }
});
test('refused action retains text after clearing draft', async () => {
  const c = context();
  c.window.orchAct = async () => ({ok:false});
  vm.runInContext(`chatUi.drafts['${WS}'] = 'keep me'`, c);
  await c.chatSend();
  assert.equal(vm.runInContext(`chatUi.drafts['${WS}']`, c), '');
  assert.equal(vm.runInContext(`chatDmMessages('${WS}')[0].text`, c), 'keep me');
  assert.equal(vm.runInContext(`chatDmMessages('${WS}')[0].state`, c), 'failed');
});
test('contacts with stored count appear before opening a thread', () => {
  const c = context();
  vm.runInContext("chatUi.open = 'chat'; chatDm.contacts[0].count = 3", c);
  assert.match(JSON.stringify(c.chatList()), /row-ws_/);
});

test('Chat list route imports unopened conversations and sorts newest first', async () => {
  const c = context(), calls = [];
  c.location.hash = '#chat';
  vm.runInContext("chatUi.open = 'chat'", c);
  c.window.orchAct = async op => { calls.push(op); return {ok:true}; };
  c.fetch = async url => { calls.push(url); return {ok:true,json:async () => [
    {ws:WS,name:'Older',count:1,last_at:'2026-11-08T10:00:00Z'},
    {ws:'ws_0123456789',name:'Newer',count:2,last_at:'2026-11-09T10:00:00Z'}]}; };
  c.chatDmRoute();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(calls, ['/api/chat/contacts']);
  const rows = c.chatList().children.filter(n => n.attrs?.['data-chat-action'] === 'select-dm');
  assert.deepEqual(Array.from(rows, n => n.attrs['data-id']), ['ws_0123456789', WS]);
});
test('a received text shows the sender time (shown_at) when there is one, else the arrival time', () => {
  const c = context();
  c.time = value => '[' + value + ']';
  vm.runInContext(`chatDm.threads.set('${WS}', {messages:[{id:'1',by:'${WS}',text:'a',at:'2026-11-09T12:00:00Z',shown_at:'2026-11-09T11:59:00Z'},
    {id:'2',by:'${WS}',text:'b',at:'2026-11-09T12:11:00Z'}, {id:'3',by:'you',text:'c',at:'2026-11-09T12:02:00Z',state:'delivered'}]});`, c);
  const view = JSON.stringify(c.chatDmThread());
  assert.match(view, /\[2026-11-09T11:59:00Z\]/);
  assert.match(view, /\[2026-11-09T12:11:00Z\]/);
});

test('workspace chat header: the name once, then one description line with tags; delivery line says who answers', () => {
  const c = context();
  vm.runInContext(`chatDm.contacts[0] = {ws:'${WS}',name:'Shop',can:{chat:true},description:'Online orders and opening hours.',tags:['orders','website']};
    chatDm.threads.set('${WS}', {messages:[{id:'2',by:'you',text:'hi',state:'delivered'}]});`, c);
  const view = JSON.stringify(c.chatDmThread());
  const texts = n => typeof n === 'string' ? [n] : (n && n.children ? n.children.flatMap(texts) : []);
  const head = texts(c.chatDmThread().children[0]).join('|');
  assert.equal((head.match(/Shop/g) || []).length, 1, 'the name appears once in the header');
  assert.doesNotMatch(view, /Workspace · Shop/);
  assert.doesNotMatch(view, /You \(.*\) · Shop/);
  assert.match(view, /Online orders and opening hours\./);
  assert.match(view, /orders/); assert.match(view, /website/);
  assert.match(view, /Delivered/); assert.doesNotMatch(view, /helper answers/);
});
test('workspace chat header without a description shows no empty line', () => {
  const c = context();
  vm.runInContext(`chatDm.contacts[0] = {ws:'${WS}',name:'Shop',can:{chat:true}}; chatDm.threads.set('${WS}', {messages:[]});`, c);
  assert.doesNotMatch(JSON.stringify(c.chatDmThread()), /chat-desc/);
});

// Issue 865: Home opened Pilatus' thread while a contacts load was running; the peer's texts (by = a workspace id) must show.
test('receiver: a thread opened while a load runs still renders the peer messages at once', async () => {
  const PEER = 'ws_w9pcj20gdf', c = context(), calls = [];
  vm.runInContext("chatDm.contacts = []; chatUi.open = 'chat';", c);
  let release;
  c.fetch = async url => {
    calls.push(url);
    if (url.endsWith('contacts')) { await new Promise(resolve => { release = resolve; }); return {ok:true, json:async () => [{ws:PEER,name:'Pilatus',can:{chat:true},count:2}]}; }
    return {ok:true, json:async () => ({ws:PEER, messages:[
      {id:'m_peer000000000001', by:PEER, text:'Hi Home, can you bring 2 extra chairs?', state:'delivered', at:'2026-11-15T18:21:24Z'},
      {id:'m_peer000000000002', by:PEER, text:'Second text', state:'delivered', at:'2026-11-15T18:22:24Z'}]})};
  };
  const first = c.chatDmLoad();                       // the Chat page load: nothing open yet
  vm.runInContext(`chatUi.open = '${PEER}'`, c);      // the person clicks the row while it runs
  c.chatDmLoad();                                     // returns at once (a load is running)
  release();
  await first;
  await new Promise(resolve => setImmediate(resolve));
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(calls, ['/api/chat/contacts', '/api/chat/thread/' + PEER]);
  const view = JSON.stringify(c.chatDmThread());
  assert.match(view, /bring 2 extra chairs/); assert.match(view, /Second text/);
  assert.doesNotMatch(view, /chat-out/);              // both are the peer's, shown as received
});

test('an accepted send shows Delivered at once and refreshes in the background', async () => {
  const c = context(); let reloaded = 0, finishReload;
  c.fetch = async url => { if (url.endsWith('contacts')) { reloaded++; await new Promise(resolve => { finishReload = resolve; }); }
    return {ok:true, json:async () => url.endsWith('contacts') ? [{ws:WS,name:'Home',can:{chat:true}}] : {ws:WS,messages:[]}}; };
  c.window.orchAct = async () => ({ok:true, state:{chat_dm_result:{id:'m_accepted0000000a', by:'you', text:'hello', state:'delivered'}}});
  await c.chatDmSend('hello');                        // resolves although the background refresh has not finished
  assert.equal(reloaded, 1);
  assert.equal(vm.runInContext(`chatUi.sending.has('${WS}')`, c), false);
  assert.match(JSON.stringify(c.chatDmThread()), /Delivered/);
  finishReload();
});

test('ORCH-6537: words sent while another text is still going out come back to the box, they are never dropped', async () => {
  const c = context(); let finish; const sent = [];
  c.window.orchAct = (op, a) => op === 'chat.send_ws' ? (sent.push(a.text), new Promise(resolve => { finish = resolve; })) : Promise.resolve({ok:true});
  const retry = c.chatDmSend('the first one');          // Try again on a text that did not go out: the box does not know
  const r = await c.chatBoxSend(WS, {text:'the second one', files:[]});
  assert.equal(r.ok, false, 'the box puts the words back');
  assert.match(r.text, /Still sending the last message\. Send this one in a moment\./);
  assert.deepEqual(sent, ['the first one']);
  finish({ok:true, state:{chat_dm_result:{id:'m_accepted0000000a', by:'you', text:'the first one', state:'delivered'}}});
  await retry;
  const second = c.chatBoxSend(WS, {text:'the second one', files:[]});
  finish({ok:true, state:{chat_dm_result:{id:'m_accepted0000000b', by:'you', text:'the second one', state:'delivered'}}});
  assert.equal((await second).ok, true);
  assert.deepEqual(sent, ['the first one', 'the second one']);
});
test('ORCH-6537: words to a workspace that takes no texts any more come back to the box', async () => {
  const c = context(); c.window.orchAct = async () => assert.fail('nothing goes out');
  vm.runInContext('chatDm.contacts[0].can.chat = false', c);
  assert.equal((await c.chatBoxSend(WS, {text:'are you there', files:[]})).ok, false);
});

// Issue 865 (c): Contacts -> Send a message opens the conversation with the name, never an empty "Workspace" pane.
test('opening a workspace before the contacts load shows its name and a loading line', () => {
  const c = context();
  vm.runInContext(`chatDm.contacts = []; chatDm.loaded = false; chatUi.open = '${WS}'; chatDmHint('${WS}', 'Pilatus');`, c);
  let view = JSON.stringify(c.chatDmThread());
  assert.match(view, /Pilatus/); assert.match(view, /Loading…/); assert.doesNotMatch(view, /"Workspace"/);
  vm.runInContext("chatDm.loaded = true", c);
  assert.match(JSON.stringify(c.chatDmThread()), /cannot write to this workspace/);
  vm.runInContext(`chatDm.contacts = [{ws:'${WS}',name:'Pilatus',can:{chat:true}}]`, c);
  assert.doesNotMatch(JSON.stringify(c.chatDmThread()), /cannot write to this workspace|Loading…/);
});

// ORCH-3018: one list newest first, like a messenger; ORCH-3954 (owner, 11 Dec): the workspace chats are pinned on
// top under your helper, above the rule, the loading line in their place while the contacts load; no headings.
test('chat list: workspace chats pinned on top, the rest newest first', () => {
  const c = context();
  vm.runInContext(`chatUi.open = 'chat'; chatDm.contacts = []; chatDm.loaded = false;
    state.groups = {hosted:[{id:'g_old', title:'Old group', members:[{ws:'ws_a', name:'A', joined_at:'2026-11-10T09:00:00Z'}], tasks:[]},
      {id:'g_new', title:'New group', members:[{ws:'ws_a', name:'A', joined_at:'2026-11-14T09:00:00Z'}], tasks:[]}], joined:[]};`, c);
  const text = () => JSON.stringify(c.chatList());
  let view = text();
  assert.match(view, /Loading…/);
  assert.doesNotMatch(view, /"Workspaces"|"Groups"/);
  assert.ok(view.indexOf('New group') < view.indexOf('Old group'), 'newest group first');
  vm.runInContext("chatDm.loaded = true; chatDm.contacts = [{ws:'" + WS + "',name:'Pilatus',count:2,last_at:'2026-11-12T09:00:00Z'}]", c);
  view = text();
  assert.doesNotMatch(view, /Loading…/);
  assert.ok(view.indexOf('Pilatus') < view.indexOf('chat-list-rule') && view.indexOf('chat-list-rule') < view.indexOf('New group'),
    'the workspace chat is pinned above the rule, though a group is newer');
  assert.ok(view.indexOf('New group') < view.indexOf('Old group'), 'the groups stay newest first');
  vm.runInContext("chatDm.loaded = false; chatDm.contacts = []; chatDm.error = true", c);
  assert.match(text(), /Could not load · Try again/);
});

test('a raw workspace id as who answered reads as the contact name, never the id', () => {
  const c = context();
  assert.equal(c.chatDmName('agent:' + WS), 'Home');
  assert.equal(c.chatDmName('agent:ws_zzzzzzzzzz'), 'Another workspace');
  assert.equal(c.chatDmName('agent:codex'), '');
});

test('the helper rows show an initial in a circle, no stray glyph', () => {
  const c = context();
  const row = JSON.stringify(c.chatListRow(null));
  assert.doesNotMatch(row, /✧|chat-helper-mark/);
  assert.match(row, /avatar chat-avatar/);
});

// ---- 28 Nov owner decisions: O-18 (unread), O-19 (long helper messages), O-26 (workspace conversations in Chat) ----
const LONG = '## Weekly numbers\n\n' + Array.from({length:12}, (_, i) => '- line ' + i + ' with enough words to be a real sentence').join('\n');
test('O-18: a workspace row and the menu number count only what they wrote; the open conversation counts nothing', () => {
  const c = context();
  vm.runInContext("chatUi.open = 'chat'; route = () => ({kind:'chat'}); Object.assign(chatDm.contacts[0], {count:5, unread:2, last_at:'2026-11-28T10:00:00Z'})", c);
  assert.match(JSON.stringify(c.chatList()), /"aria-label":"2 unread"/);
  assert.equal(c.chatBadge().children[0], 2);
  vm.runInContext(`chatUi.open = '${WS}'`, c);
  assert.equal(c.chatBadge(), null);
  // your own helper's and your own lines are not a number: groups hosted here carry unread 0 and add nothing
  vm.runInContext("chatUi.open = 'chat'; chatDm.contacts[0].unread = 0", c);
  assert.equal(c.chatBadge(), null);
});
test('O-18: opening a workspace conversation marks it read once, by the person\'s own op', async () => {
  const c = context(), sent = [];
  c.window.orchAct = async (op, args) => { sent.push([op, args]); return {ok:true}; };
  vm.runInContext("Object.assign(chatDm.contacts[0], {unread:3, last_at:'2026-11-28T10:00:00Z'})", c);
  await vm.runInContext(`chatDmMarkRead('${WS}')`, c);
  await vm.runInContext(`chatDmMarkRead('${WS}')`, c);
  assert.deepEqual(JSON.parse(JSON.stringify(sent)), [['chat.read', {workspace:WS}]]);
  vm.runInContext("chatUi.open = 'chat'", c);
  assert.equal(vm.runInContext('chatDmUnread(chatDm.contacts[0])', c), 0);   // hidden until the contacts say so
  vm.runInContext("Object.assign(chatDm.contacts[0], {unread:1, last_at:'2026-11-28T11:00:00Z'})", c);
  assert.equal(vm.runInContext('chatDmUnread(chatDm.contacts[0])', c), 1);   // a newer message counts again
});
test('ORCH-5654: a refused chat.read is not a read: the count shows again and the next look tries once more', async () => {
  for (const answer of [async () => ({ok:false, status:409, text:'Not now.'}), async () => { throw new Error('no answer'); }]) {
    const c = context(), sent = [];
    let renders = 0, reply = answer;
    c.render = () => { renders += 1; };
    c.window.orchAct = async (op, args) => { sent.push(op); return reply(); };
    vm.runInContext("chatUi.open = 'chat'; Object.assign(chatDm.contacts[0], {unread:3, last_at:'2026-11-28T10:00:00Z'})", c);
    await vm.runInContext(`chatDmMarkRead('${WS}')`, c);
    assert.equal(vm.runInContext('chatDmUnread(chatDm.contacts[0])', c), 3, 'the number is back');
    assert.equal(renders, 1, 'and the menu is painted with it');
    reply = async () => ({ok:true});
    await vm.runInContext(`chatDmMarkRead('${WS}')`, c);
    assert.deepEqual(sent, ['chat.read', 'chat.read'], 'a new try is not blocked');
    assert.equal(vm.runInContext('chatDmUnread(chatDm.contacts[0])', c), 0);
  }
});
test('ORCH-5654: a failed look at the contacts does not end the looks for the menu number; an empty list does', async () => {
  const c = context(), looks = [];
  let now = 1000000, answer = async () => { throw new Error('restarting'); };
  c.Date = {now:() => now};
  c.route = () => ({kind:'home'});
  c.document.hidden = false;
  c.fetch = async url => { looks.push(url); return answer(); };
  const settle = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };
  vm.runInContext("chatUi.open = 'chat'", c);
  assert.equal(c.chatBadge(), null); await settle();
  assert.equal(looks.length, 1);
  assert.equal(vm.runInContext('chatDm.quiet', c), false, 'no answer: the looks go on');
  assert.equal(c.chatBadge(), null); await settle();
  assert.equal(looks.length, 1, 'never more than one look a minute');
  now += 60000; answer = async () => ({ok:false, status:503});
  c.chatBadge(); await settle();
  assert.equal(looks.length, 2); assert.equal(vm.runInContext('chatDm.quiet', c), false, 'a refused look neither');
  now += 60000; answer = async () => ({ok:true, json:async () => [{ws:WS, name:'Home', unread:2, last_at:'2026-11-28T10:00:00Z'}]});
  c.chatBadge(); await settle();
  assert.equal(looks.length, 3);
  assert.equal(c.chatBadge().children[0], 2, 'the message that came after the failed look is counted');
  now += 60000; answer = async () => ({ok:true, json:async () => []});
  c.chatBadge(); await settle();
  assert.equal(vm.runInContext('chatDm.quiet', c), true, 'nothing connected: the looks end until Chat is opened');
  now += 60000; c.chatBadge(); await settle();
  assert.equal(looks.length, 4);
});
test('Draft A (ORCH-2538): a long helper message shows its own short line, about 12 lines and one Details row', () => {
  const c = context();
  const own = JSON.stringify(vm.runInContext(`chatBody(${JSON.stringify(LONG)}, {helper:true, summary:'Numbers are in; two are off.', key:'message-1'})`, c));
  assert.match(own, /"msg-summary"[^\]]*Numbers are in; two are off\./); assert.match(own, /"data-chat-short":"summary"/);
  assert.match(own, /"msg-fold"|msg-fold"/); assert.match(own, /"msg-fold-more"/); assert.match(own, /Show the whole message/); assert.doesNotMatch(own, /Details/); assert.match(own, /1 min read/);  // E2E r12 #23: no "Details" toggle
  assert.match(own, /line 11/);                                    // the message itself is there, cut by the fold
  assert.doesNotMatch(own, /Open message|Excerpt/);
  const plain = JSON.stringify(vm.runInContext(`chatBody(${JSON.stringify(LONG)}, {helper:true, key:'message-2'})`, c));
  assert.match(plain, /"data-chat-short":"message"/); assert.doesNotMatch(plain, /msg-summary/);   // no short line: none is made
  // Details opens it in place; a second click folds it again
  vm.runInContext("chatUi.folds.add('message-2')", c);
  const opened = JSON.stringify(vm.runInContext(`chatBody(${JSON.stringify(LONG)}, {helper:true, key:'message-2'})`, c));
  assert.match(opened, /msg-fold open/); assert.match(opened, /Show less/); assert.match(opened, /"aria-expanded":"true"/);
  // a person's message stays as written, however long; a short helper message too (a short line never replaces it)
  const person = JSON.stringify(vm.runInContext(`chatBody(${JSON.stringify(LONG)}, {helper:false})`, c));
  assert.match(person, /line 11/); assert.doesNotMatch(person, /Show the whole message|msg-fold/);
  const brief = JSON.stringify(vm.runInContext("chatBody('Done.', {helper:true, summary:'ignored'})", c));
  assert.match(brief, /Done\./); assert.doesNotMatch(brief, /Show the whole message|ignored/);
  assert.equal(vm.runInContext("chatExcerpt('word '.repeat(100)).length <= 161", c), true);
});
test('O-19: Open message shows the original text, when, and its delivery; a picture link is only its words', () => {
  const c = context();
  let made = null;
  c.dialog = title => (made = {title, d:{children:[], append(...n) { this.children.push(...n); }, setAttribute() {}}, actions:{firstChild:{textContent:'Cancel'}}});
  c.window.FileViewer = {renderMd:(src, f) => ({md:src, f})};
  assert.equal(vm.runInContext(`chatOpenMessage({text:${JSON.stringify(LONG + '\n![chart](http://x/y.png)')}, who:'Sales', when:'today 10:02', status:{label:'Delivered'}, cut:true})`, c), true);
  const shown = JSON.stringify(made.d.children);
  assert.equal(made.title, 'Message from Sales'); assert.equal(made.actions.firstChild.textContent, 'Close');
  assert.match(shown, /line 11 with enough words/); assert.match(shown, /today 10:02 · Delivered/);
  assert.match(shown, /Only the start of this message was kept/); assert.doesNotMatch(shown, /y\.png/); assert.match(shown, /chart/);
  assert.match(shown, /"dialog-body"/);
});
test('O-26: the workspace conversation shows helper texts short, files, tasks and their delivery state', () => {
  const c = context();
  vm.runInContext(`chatDm.threads.set('${WS}', {messages:[
    {id:'m1', at:'2026-11-28T09:00:00Z', by:'${WS}', text:${JSON.stringify(LONG)}, note:'Picked up · ORCH-12'},
    {id:'m2', at:'2026-11-28T09:10:00Z', by:'helper', text:${JSON.stringify(LONG)}, state:'delivered', status:{label:'Passed on to ORCH-7', tone:'good'}},
    {id:'m3', at:'2026-11-28T09:20:00Z', by:'${WS}', file:{name:'march.csv', size:'2.0 KB'}},
    {id:'m4', at:'2026-11-28T09:30:00Z', by:'workspace', task:{title:'Check the numbers', from:'ORCH-7'}, state:'delivered', status:{label:'Waiting for Home', tone:'warn'}},
    {id:'m5', at:'2026-11-28T09:40:00Z', by:'you', text:${JSON.stringify(LONG)}, state:'delivered', status:{label:'No answer for 3 days', tone:'warn'}},
    {id:'m6', at:'2026-11-28T09:50:00Z', by:'${WS}', text:'Thanks', note:'Not picked up yet'}]});`, c);
  const view = JSON.stringify(c.chatDmThread());
  const shorts = (n, out = []) => { if (n && n.attrs && n.attrs['data-chat-short']) out.push(n); (n && n.children || []).forEach(k => shorts(k, out)); return out; };
  assert.equal(shorts(c.chatDmThread()).length, 2);              // their long text and our helper's: short entries
  assert.match(view, /Your helper/); assert.match(view, /Passed on to ORCH-7/);
  assert.match(view, /march\.csv · 2\.0 KB/);
  assert.match(view, /Task you handed over · from ticket ORCH-7/); assert.match(view, /Waiting for Home/);
  assert.match(view, /line 11 with enough words/);                // what the person typed stays as written
  assert.match(view, /No answer for 3 days/); assert.match(view, /Not picked up yet/);
  assert.doesNotMatch(view, /Picked up · ORCH-12/);               // an old "picked up" is in the opened message, not on every line
  assert.match(JSON.stringify(c.chatList()), /Thanks/);
});
// ORCH-5122: what the relay refused is in the conversation as not sent, with the reason, never as Sent or Waiting
test('ORCH-5122: a text and a task the relay refused say Not sent with the reason', () => {
  const c = context();
  const why = 'Home is not in your list yet: your admin chooses who you can write to on the relay admin page. After that, run: orch relay refresh';
  vm.runInContext(`chatDm.threads.set('${WS}', {messages:[
    {id:'m1', at:'2026-11-28T09:00:00Z', by:'helper', text:'First hello', state:'delivered', status:{label:'Sent', tone:'good'}},
    {id:'m2', at:'2026-11-28T09:10:00Z', by:'helper', text:'Are you still there?', state:'delivered', status:{label:${JSON.stringify('Not sent: ' + why)}, tone:'warn'}},
    {id:'m3', at:'2026-11-28T09:20:00Z', by:'workspace', task:{title:'Draw the logo', from:'ORCH-7', note:${JSON.stringify(why)}}, state:'delivered', status:{label:'Not sent', tone:'warn'}},
    {id:'m4', at:'2026-11-28T09:30:00Z', by:'${WS}', text:'Hello again'}]});`, c);
  const find = (n, ok, out = []) => { if (n && n.attrs && ok(n)) out.push(n); (n && n.children || []).forEach(k => find(k, ok, out)); return out; };
  const states = find(c.chatDmThread(), n => /chat-delivery/.test(n.attrs.className || '')).map(n => JSON.stringify(n));
  assert.equal(states.length, 1);                                  // the text that went out and is not the last one says nothing
  assert.match(states[0], /saved/); assert.match(states[0], /"grow"/);  // the sentence wraps beside its dot
  assert.match(states[0], /Not sent: Home is not in your list yet/);
  const view = JSON.stringify(c.chatDmThread());
  assert.match(view, /Task you handed over · from ticket ORCH-7/); assert.match(view, /badge needs[^}]*}[^\]]*Not sent/);
  assert.doesNotMatch(view, /Waiting for/);
});
test('ORCH-6537: a text orch stopped says why, it does not send the person to the connection', () => {
  const c = context(), why = 'The message has a GitHub token in its text at column 12, so nothing was sent. Remove it and send again.';
  vm.runInContext(`chatDm.threads.set('${WS}', {messages:[{id:'m1', at:'2026-12-28T09:00:00Z', by:'you', text:'the key', state:'failed', error:${JSON.stringify(why)}}]});`, c);
  let view = JSON.stringify(c.chatDmThread());
  assert.match(view, /Not sent: The message has a GitHub token in its text/); assert.doesNotMatch(view, /Check the connection/); assert.match(view, /Try again/);
  vm.runInContext(`chatDm.threads.get('${WS}').messages[0].error = ''`, c);
  view = JSON.stringify(c.chatDmThread());
  assert.match(view, /Not sent\. Check the connection\./);  // nobody knows why: as before
});
// ORCH-3471 (owner, 16 Dec): a text from another workspace that orch sorted gets the same line with Move as a phone text
test('ORCH-3471: a sorted text from a workspace shows where it went with Move, in place of Picked up; ours never', () => {
  const c = context();
  const sorted = {id:'m_kkkkkkkkkkkkkkkk', where:{kind:'ticket', id:'t_q4', key:'KPU-4', title:'Kurze Frage zum Quartalsbericht'}, why:'a new request', best_guess:false, read_by:[], moved:0, by_you:false, options:[]};
  vm.runInContext(`chatDm.threads.set('${WS}', {messages:[
    {id:'m_kkkkkkkkkkkkkkkk', at:'2026-12-08T12:34:00Z', by:'${WS}', text:'Kurze Frage zum Quartalsbericht Q4', note:'Picked up · KPU-4', sorted:${JSON.stringify(sorted)}},
    {id:'m_oooooooooooooooo', at:'2026-12-08T12:40:00Z', by:'you', text:'Ja, bitte', state:'delivered', sorted:${JSON.stringify({...sorted, id:'m_oooooooooooooooo'})}}]});`, c);
  const thread = c.chatDmThread(), view = JSON.stringify(thread);
  assert.match(view, /→ Added to /); assert.match(view, /KPU-4/); assert.match(view, /a new request/);
  assert.doesNotMatch(view, /Picked up · KPU-4/);                 // the line says it better
  const moves = [];
  const walk = n => { if (n && n.attrs && n.attrs['data-chat-action'] === 'move-pick') moves.push(n.attrs['data-id']); (n && n.children || []).forEach(walk); };
  walk(thread);
  assert.deepEqual(moves, ['m_kkkkkkkkkkkkkkkk']);                // Move only on theirs, never on what we sent
  assert.equal(vm.runInContext("chatSortedOf('m_kkkkkkkkkkkkkkkk')?.where?.key", c), 'KPU-4');  // Move finds it in the thread
  // only 'Picked up' gives way to the line; any other note stays
  vm.runInContext(`chatDm.threads.get('${WS}').messages[0].note = 'Could not start a helper'`, c);
  assert.match(JSON.stringify(c.chatDmThread()), /Could not start a helper/);
});
test('ORCH-2458: a long text their PERSON wrote stays as written; their helper\'s (or one that does not say) is folded', () => {
  const c = context();
  vm.runInContext(`chatDm.threads.set('${WS}', {messages:[
    {id:'m1', at:'2026-11-28T09:00:00Z', by:'${WS}', wrote:'person', text:${JSON.stringify(LONG)}},
    {id:'m2', at:'2026-11-28T09:10:00Z', by:'${WS}', wrote:'helper', text:${JSON.stringify(LONG)}},
    {id:'m3', at:'2026-11-28T09:20:00Z', by:'${WS}', text:${JSON.stringify(LONG)}}]});`, c);
  const shorts = (n, out = []) => { if (n && n.attrs && n.attrs['data-chat-short']) out.push(n); (n && n.children || []).forEach(k => shorts(k, out)); return out; };
  assert.equal(shorts(c.chatDmThread()).length, 2);              // the person's own long text is not a short entry
  assert.equal(vm.runInContext(`chatDmWho({by:'${WS}', wrote:'person'}, 'Home').helper`, c), false);
  assert.equal(vm.runInContext(`chatDmWho({by:'${WS}', wrote:'helper'}, 'Home').helper`, c), true);
  assert.equal(vm.runInContext(`chatDmWho({by:'${WS}'}, 'Home').helper`, c), true);
  assert.equal(vm.runInContext(`chatDmWho({by:'${WS}', wrote:'person'}, 'Home').mine`, c), false);
});
test('ORCH-2458: the whole message opens in the master\'s reading dialog (wider than 480 px)', () => {
  const c = context();
  let cls = '';
  c.dialog = (title, klass) => { cls = klass; return {d:{append() {}, setAttribute() {}}, actions:{firstChild:{textContent:'Cancel'}}}; };
  assert.equal(vm.runInContext(`chatOpenMessage({text:'Hello', who:'Sales'})`, c), true);
  assert.equal(cls, 'dialog dialog-fit dialog-read');
});
test('W-055: a Relay log link opens the message in place; an unknown one falls back to the conversation', async () => {
  const c = context();
  let made = null;
  c.dialog = title => (made = {title, d:{children:[], append(...n) { this.children.push(...n); }, setAttribute() {}}, actions:{firstChild:{textContent:'Cancel'}}});
  c.fetch = async url => ({ok:true, json:async () => ({ws:WS, name:'Home', messages:[{id:'m_aaaaaaaaaaaaaaaa', at:'2026-11-28T09:00:00Z', by:'you', relay_id:'m_rrrrrrrrrrrrrrrr', text:LONG}]})});
  assert.equal(await vm.runInContext(`chatDmPeekMessage('${WS}', 'm_rrrrrrrrrrrrrrrr')`, c), true);   // by its relay id too
  assert.equal(made.title, 'Message from You'); assert.match(JSON.stringify(made.d.children), /line 11 with enough words/);
  assert.equal(await vm.runInContext(`chatDmPeekMessage('${WS}', 'm_zzzzzzzzzzzzzzzz')`, c), false);
  assert.equal(vm.runInContext("CHAT_DM_LINK.test('#chat/ws_abcdefghij/m_aaaaaaaaaaaaaaaa') && !CHAT_DM_LINK.test('#chat/ws_abcdefghij')", c), true);
});
test('W-045: in an empty chat "Show earlier messages" sits in the welcome block, not above the day line', () => {
  const c = context();
  vm.runInContext("chatUi.open = 'chat'; state = {chat:{messages:[], day:'2026-11-28'}}; chatDays = {status:'ready', rows:[{day:'2026-11-27'}]};", c);
  const log = c.chatThread(null).children.find(n => n.attrs && n.attrs.className === 'chat-log');
  const kinds = log.children.map(n => n.attrs?.['data-key'] || n.attrs?.className);
  assert.deepEqual(kinds.slice(0, 2), ['day-today', 'day-line-note']);          // nothing floats above "Today"
  const welcome = JSON.stringify(log.children.find(n => n.attrs?.['data-key'] === 'welcome'));
  assert.match(welcome, /"data-key":"welcome-earlier"/); assert.match(welcome, /Show earlier messages/);
  // with messages today it stays the first line of the conversation, as before
  vm.runInContext("state.chat.messages = [{id:'1', by:'you', at:'2026-11-28T09:00:00Z', text:'hello'}]", c);
  const full = c.chatThread(null).children.find(n => n.attrs && n.attrs.className === 'chat-log');
  assert.match(JSON.stringify(full.children[0]), /Show earlier messages/);
});
test('ORCH-3017: our message shows Read, then Answered with a link to the reply; the reply names what it answers', () => {
  const c = context();
  vm.runInContext(`chatDm.threads.set('${WS}', {messages:[
    {id:'m_local0000000001a', relay_id:'m_ours000000000001', by:'you', text:'Can you check the numbers?', state:'delivered', status:{label:'Answered', tone:'good'}, answer:'m_them000000000001'},
    {id:'m_ours000000000002', by:'helper', text:'And the invoice?', status:{label:'Read', tone:'good'}},
    {id:'m_them000000000001', by:'${WS}', text:'All fine', reply_to:'m_ours000000000001'},
    {id:'m_them000000000002', by:'${WS}', text:'Unrelated', reply_to:'m_nobody000000001'}]});`, c);
  const view = JSON.stringify(c.chatDmThread());
  assert.match(view, /"Read"/);
  assert.match(view, /"Answered"/);
  assert.match(view, new RegExp(`#chat/${WS}/m_them000000000001`));  // See the answer
  assert.match(view, /See the answer/);
  assert.match(view, new RegExp(`#chat/${WS}/m_ours000000000001`));  // the reply links back to our message
  assert.match(view, /Answers your message: Can you check the numbers\?/);
  assert.match(view, /message-m_them000000000001-answers/);
  assert.doesNotMatch(view, /message-m_them000000000002-answers/);  // a reply to something unknown says nothing
});

test('ORCH-5123: a removed workspace keeps its conversation and says why nobody writes there', () => {
  const c = context();
  vm.runInContext(`chatDm.contacts = [{ws:'${WS}',name:'Home',can:{chat:false},gone:true,count:2}];
    chatDm.threads.set('${WS}', {messages:[{id:'1',by:'${WS}',text:'the red bike is ready'},{id:'2',by:'you',text:'lost',state:'failed'}]});`, c);
  const view = JSON.stringify(c.chatDmThread());
  assert.match(view, /the red bike is ready/);
  assert.match(view, /Nobody can write here now, because this workspace is no longer in your list/);
  assert.match(view, /Not sent\./);
  assert.doesNotMatch(view, /textarea|Try again|Check the connection|not in your contacts/);
  assert.match(JSON.stringify(c.chatList()), /row-ws_/);
});
test('ORCH-5123: a text waiting for the relay says Not sent yet, not Sending', () => {
  const c = context();
  vm.runInContext(`chatDm.threads.set('${WS}', {messages:[{id:'1',by:'you',text:'hi',state:'sending',status:{label:'Not sent yet',tone:'warn'}}]});`, c);
  const view = JSON.stringify(c.chatDmThread());
  assert.match(view, /Not sent yet/);
  assert.doesNotMatch(view, /Sending/);
});

// ORCH-5724: on a phone Back inside a conversation changed the address to #chat and the screen kept the conversation.
test('ORCH-5724: Back from an open conversation to #chat shows the list of chats; going there on purpose does not', () => {
  const c = context();
  vm.runInContext('chatUi.listOpen = false', c);
  c.location.hash = '#chat';
  c.chatBackToList({oldURL:'http://x/#chat/' + WS});
  assert.equal(vm.runInContext('chatUi.listOpen', c), true, 'Back shows the list');
  // a conversation opened again from its address is on screen again
  c.location.hash = '#chat/m_abcdefghij0000';
  c.chatBackToList({oldURL:'http://x/#chat'});
  assert.equal(vm.runInContext('chatUi.listOpen', c), false);
  // New chat and "your helper's chat" go to #chat on purpose: the conversation stays on screen
  c.chatGoTop();
  assert.equal(c.location.hash, '#chat');
  c.chatBackToList({oldURL:'http://x/#chat/m_abcdefghij0000'});
  assert.equal(vm.runInContext('chatUi.listOpen', c), false);
  // from another page nothing changes
  c.location.hash = '#chat';
  c.chatBackToList({oldURL:'http://x/#home'});
  assert.equal(vm.runInContext('chatUi.listOpen', c), false);
});
test('ORCH-5724: a half-written text to another workspace is still there after a reload, and gone once sent', () => {
  const kept = {};
  const storage = {getItem:k => kept[k] ?? null, setItem:(k, v) => { kept[k] = String(v); }};
  const first = context({localStorage:storage});
  vm.runInContext(`chatUi.drafts['${WS}'] = 'Can you send the list by'; chatUi.drafts.chat = 'for my helper';`, first);
  const again = context({localStorage:storage});  // the page loads again
  assert.equal(vm.runInContext(`chatUi.drafts['${WS}']`, again), 'Can you send the list by');
  assert.equal(vm.runInContext('chatUi.drafts.chat', again) || '', '', 'a helper chat keeps its own text per chat (helperchats.js)');
  vm.runInContext(`chatUi.drafts['${WS}'] = '';`, again);
  assert.equal(vm.runInContext(`chatUi.drafts['${WS}']`, context({localStorage:storage})) || '', '');
});
// ORCH-5724 with ORCH-5124: a line a person typed in another workspace makes no ticket and no card here, so the Chat
// number (menu, and the dot on the phone's More) is all that shows it on Home and every other page.
function onHome(answers) {
  const looks = [], drawn = [];
  const c = context({route:() => ({kind:'home'}), render:() => drawn.push(1), document:{documentElement:{}, querySelector:() => null, hidden:false},
    fetch:async url => {
      looks.push(url);
      const a = answers.length > 1 ? answers.shift() : answers[0];
      if (a === 'lost') throw new Error('offline');
      return a === 'off' ? {ok:false} : {ok:true, json:async () => a};
    }});
  vm.runInContext("chatUi.open = 'chat'", c);
  const settle = async () => { for (let i = 0; i < 10; i++) await new Promise(r => setImmediate(r)); };
  return {c, looks, drawn, settle};
}
const kitchen = (unread, at) => [{ws:WS, name:'Kitchen', can:{chat:true}, count:unread, unread, last_at:at}];
test('ORCH-5724: a line from another workspace shows at Chat on Home at once, not with the next minute', async () => {
  const {c, looks, drawn, settle} = onHome([kitchen(0, ''), kitchen(1, '2026-12-24T10:00:00Z')]);
  c.state.dm_mark = 'one';
  assert.equal(c.chatBadge(), null); await settle();
  c.chatBadge(); await settle();
  assert.equal(looks.length, 1, 'the same mark within the minute: no second look');
  c.state.dm_mark = 'two';                       // the line came
  c.chatBadge(); await settle();
  assert.equal(looks.length, 2);
  assert.equal(drawn.length, 1, 'the page is drawn again');
  assert.equal(c.chatBadge().attrs['aria-label'], '1 unread');
});
test('ORCH-5724: a line in the conversation you just left counts on the next page', async () => {
  const {c, settle} = onHome([kitchen(1, '2026-12-24T10:00:00Z')]);
  vm.runInContext(`chatUi.open = '${WS}'`, c);   // you wrote to them, then went Home
  c.state.dm_mark = 'one'; c.chatBadge(); await settle();
  assert.equal(c.chatBadge().children[0], 1);
  c.route = () => ({kind:'chat'});               // back in it: it is on screen, no number
  assert.equal(c.chatBadge(), null);
});
test('ORCH-5724: no contacts yet, a lost connection or a look under way never lose a line', async () => {
  for (const first of [[], 'off', 'lost']) {
    const {c, settle} = onHome([first, kitchen(1, '2026-12-24T10:00:00Z')]);
    c.state.dm_mark = 'one'; c.chatBadge(); await settle();
    c.state.dm_mark = 'two'; c.chatBadge(); await settle();
    assert.equal(c.chatBadge()?.children[0], 1, 'after ' + JSON.stringify(first));
  }
  const {c, looks, settle} = onHome([kitchen(0, ''), kitchen(1, '2026-12-24T10:00:00Z')]);
  c.state.dm_mark = 'one'; c.chatBadge();
  c.state.dm_mark = 'two';                       // while the first look runs, and nothing draws the page again
  await settle();
  assert.equal(looks.length, 2);
  assert.equal(c.chatBadge().children[0], 1);
});
test('ORCH-5723: a Chat number that shows is looked at again every 5 s, so a read on another page takes it away here', async () => {
  const c = context(), looks = [], timers = [];
  let now = 1000000, renders = 0, unread = 1;
  c.Date = {now:() => now, parse:Date.parse};
  c.route = () => ({kind:'home'});
  c.document.hidden = false;
  c.render = () => { renders += 1; };
  c.setTimeout = (fn, ms) => { timers.push({fn, ms}); return timers.length; };
  c.fetch = async url => { looks.push(url); return {ok:true, json:async () => [{ws:WS, name:'Home', unread, last_at:'2026-11-28T10:00:00Z'}]}; };
  const settle = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };
  vm.runInContext("chatUi.open = 'chat'; Object.assign(chatDm.contacts[0], {unread:1, last_at:'2026-11-28T10:00:00Z'})", c);
  assert.equal(c.chatBadge().children[0], 1); await settle();   // the menu is drawn: the look of the minute, and the watch
  assert.equal(looks.length, 1);
  assert.deepEqual(timers.map(t => t.ms), [5000], 'one timer while the number shows');
  c.chatBadge(); c.chatBadge(); await settle();
  assert.equal(timers.length, 1, 'drawing the menu again starts no second timer');
  unread = 0;                                                    // the conversation was read on another page
  now += 5000; timers[0].fn(); await settle();
  assert.equal(looks.length, 2, 'the watch looks although the last look was under a minute ago');
  assert.equal(renders, 1, 'the menu is drawn again');
  assert.equal(c.chatBadge(), null, 'and the number is gone');
  assert.equal(timers.length, 2, 'the timer set before the answer came is still to run');
  now += 5000; timers[1].fn(); await settle();
  assert.equal(looks.length, 2, 'no number: it looks no more');
  assert.equal(timers.length, 2, 'and the watch has ended');
  c.chatBadge(); await settle();
  assert.equal(looks.length, 2, 'the look is the one a minute again');
});
test('ORCH-5723: no number, no watch', async () => {
  const c = context(), timers = [];
  c.route = () => ({kind:'home'});
  c.document.hidden = false;
  c.setTimeout = (fn, ms) => { timers.push(ms); return 1; };
  vm.runInContext("chatUi.open = 'chat'", c);
  assert.equal(c.chatBadge(), null);
  for (let i = 0; i < 20; i++) await Promise.resolve();
  assert.deepEqual(timers.filter(ms => ms === 5000), []);
});
test('ORCH-6583: a file of a group chat is a link that saves it for a member on another computer', () => {
  const c = context();
  c.state = {groups:{joined:[{id:'grp_t_abc123', host:'ws_host000001', title:'Launch', members:[{ws:'ws_host000001', name:'Alpha'}],
    log:[{id:'m_zrs13i91ge7jenen', at:'2026-12-28T09:00:00Z', shown:'Alpha (person)', text:'roof.png', file:{name:'roof.png', title:'The roof'}}]}]}};
  const g = vm.runInContext('chatGroups()[0]', c), m = g.messages[0];
  assert.deepEqual({...m.share}, {kind:'file', title:'The roof', name:'roof.png'});
  const link = c.chatDmFile({id:m.id, file:{name:m.share.name}});
  assert.equal(link.attrs.href, '/api/chat/file/m_zrs13i91ge7jenen');
  assert.match(fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/chat.js'), 'utf8'), /m\.share\?\.name \? chatDmFile/);
});
test('ORCH-5126: a file the other workspace sent is a link that saves it; a file sent from here stays a label', () => {
  const c = context();
  vm.runInContext(`chatDm.threads.set('${WS}', {messages:[
    {id:'m_zrs13i91ge7jenen', at:'2026-12-24T12:52:09Z', by:'${WS}', file:{name:'result.md', size:'47 B'}},
    {id:'m_psl44w1dcuvp44wp', at:'2026-12-24T12:53:09Z', by:'you', file:{name:'brief.pdf', size:'2.0 KB'}, state:'delivered'}]});`, c);
  const chips = (n, out = []) => { if (n && n.attrs && n.attrs.className === 'chat-file-chip') out.push(n); (n && n.children || []).forEach(k => chips(k, out)); return out; };
  const [theirs, ours] = chips(c.chatDmThread());
  assert.equal(theirs.tag, 'a');
  assert.equal(theirs.attrs.href, '/api/chat/file/m_zrs13i91ge7jenen');
  assert.equal(theirs.attrs.download, 'result.md');
  assert.match(JSON.stringify(theirs.children), /result\.md · 47 B/);
  assert.equal(ours.tag, 'span');
  assert.equal(ours.attrs.href, undefined);
  // a shared copy of the page has no file to fetch: the chip is a label there
  c.snapshot = true;
  assert.equal(chips(c.chatDmThread())[0].tag, 'span');
});

test('full test: while the relay is away the box is free once orch keeps the text, not after all the tries', async () => {
  const c = context(); let finish, kept = false, looks = 0; const sent = [];
  c.setTimeout = (fn, ms) => { if (ms === 1000 && looks++ < 100) setImmediate(fn); return 1; };  // only the look in the thread
  c.fetch = async url => ({ok:true, json:async () => url.endsWith('contacts') ? [{ws:WS,name:'Home',can:{chat:true}}] : {ws:WS,messages:kept ? [{id:sent[0].client_id, by:'you', text:'the first one', state:'queued'}] : []}});
  c.window.orchAct = (op, a) => op === 'chat.send_ws' ? (sent.push(a), new Promise(resolve => { finish = resolve; })) : Promise.resolve({ok:true});
  const going = c.chatDmSend('the first one');
  for (let i = 0; i < 5; i++) await new Promise(setImmediate);
  assert.equal(vm.runInContext(`chatUi.sending.has('${WS}')`, c), true, 'not kept yet: the box waits');
  kept = true;
  await going;                                          // resolves although the relay has not answered
  assert.equal(vm.runInContext(`chatUi.sending.has('${WS}')`, c), false);
  const first = finish;
  const second = c.chatDmSend('the second one');
  first({ok:true, state:{chat_dm_result:{id:sent[0].client_id, by:'you', text:'the first one', state:'delivered'}}});
  for (let i = 0; i < 5; i++) await new Promise(setImmediate);
  assert.deepEqual(sent.map(a => a.text), ['the first one', 'the second one'], 'each text goes out once');
  assert.equal(vm.runInContext(`chatUi.sending.has('${WS}')`, c), true, 'the first one ending does not free the box of the second');
  finish({ok:true, state:{chat_dm_result:{id:sent[1].client_id, by:'you', text:'the second one', state:'delivered'}}});
  await second;
  assert.equal(vm.runInContext(`chatUi.sending.has('${WS}')`, c), false);
});

test('ORCH-6737: sending to a workspace does not keep the pressed Send button busy', async () => {
  const c = context(), asked = [];
  c.window.orchAct = async (op, args, opts) => { if (op === 'chat.send_ws') asked.push(opts?.press); return {ok:false}; };
  await c.chatDmSend('one');
  assert.deepEqual(asked, [false]);
});
