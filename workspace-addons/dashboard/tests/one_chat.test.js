'use strict';
// ORCH-4701 (the owner picked draft C): one chat everywhere. The Chat page and Review draw a ticket's conversation with
// the Live engine and one message box (pages/onechat.js); the old threads of their own are gone.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const web = path.join(__dirname, '../src/orch_dashboard/web');
const read = f => fs.readFileSync(path.join(web, f), 'utf8');
const one = require(path.join(web, 'pages/onechat.js'));
const H = require(path.join(web, 'helpers.js'));

test('a question that was answered or taken back does not wait; done and dropped are closed', () => {
  const t = {questions:[{id:'q1', answer:null}, {id:'q2', answer:'Yes'}, {id:'q3', answer:null, taken_back:{at:'2026-12-22T09:00:00Z'}}, null]};
  assert.deepEqual(one.oneChatAsks(t).map(q => q.id), ['q1']);
  assert.deepEqual(one.oneChatAsks(null), []);
  assert.deepEqual(['done', 'dropped', 'review', 'active'].map(status => one.oneChatClosed({status})), [true, true, false, false]);
});

test('the box says who reads it: everyone in a shared chat, else your helper', () => {
  assert.equal(one.oneChatWords(true).hint, 'Everyone in this chat sees this');
  assert.match(one.oneChatWords(false).label, /your helper/);
});

test('only the relay\'s own author that came in by phone is your phone', () => {
  assert.equal(H.fromPhone({by:'agent:relay from ph_iphone0001', via:'phone'}), true);
  for (const e of [{by:'agent:claude', via:'phone'}, {by:'agent:Phone', via:'relay'}, {by:'agent:relay from ph_iphone0001', via:'cli'},
    {by:'agent:relay from ws_kitchen001', via:'phone'}, {by:'human:ph_iphone0001', via:'cli'}, {}, null]) assert.equal(H.fromPhone(e), false, JSON.stringify(e));
});

// the page's part, on a small page of its own
function page(o = {}) {
  class El {
    constructor(tag, attrs = {}, kids = []) {
      this.tag = tag; this.attrs = attrs || {}; this.kids = []; this.dataset = {}; this.isConnected = true; this.hidden = !!this.attrs.hidden;
      for (const [k, v] of Object.entries(this.attrs)) if (k.startsWith('data-')) this.dataset[k.slice(5).replace(/-(.)/g, (_, c) => c.toUpperCase())] = v;
      this.append(...kids);
    }
    append(...k) { this.kids.push(...k.flat(9).filter(x => x != null)); }
    replaceChildren(...k) { this.kids = []; this.append(...k); }
    get firstChild() { return this.kids[0] || null; }
    get text() { return this.kids.map(k => typeof k === 'object' ? k.text : String(k)).join(''); }
    all() { return [this, ...this.kids.filter(k => typeof k === 'object').flatMap(k => k.all())]; }
    querySelector() { return null; }
    querySelectorAll(sel) { const k = sel.match(/data-([a-z-]+)/)[1].replace(/-(.)/g, (_, c) => c.toUpperCase()); return this.all().filter(x => x.dataset[k] !== undefined); }
  }
  const calls = {said:[], filled:[], asked:[], notes:[], boxes:[]}, root = new El('main'), ticket = {id:'t_abcdef', key:'DT-1', status:'active', questions:[], ...o.ticket};
  const c = vm.createContext({snapshot:false, mounts:new Map(), liveMsgDraft:new Map(), LIVE_SEND_SLOW:6000, clean:v => String(v || ''), setTimeout:() => 0, clearTimeout() {}, CSS:{escape:x => x},
    h:(tag, attrs, ...k) => new El(tag, attrs, k), ticketOf:id => id === ticket.id ? ticket : null, tcGroupOf:() => o.group || null, tcShared:g => !!g, tcOthers:g => g?.members || [],
    liveChatFill:b => calls.filled.push(b.dataset.liveChat), liveAskFill:(b, id) => calls.asked.push(id),
    liveChatNote:(id, text, x) => { const n = {id, text, ...x}; calls.notes.push(n); return n; }, liveChatDrop:(id, n) => { n.dropped = true; },
    tcSay:async (t, text, files) => { calls.said.push([t.id, text, files.length]); return o.fail ? {ok:false, text:'Not sent.'} : {ok:true, text:'', said:text}; },
    chatSaidSend:(id, message, plain) => plain(),  // chat_said.test.js
    liveLayerPage:() => null, tcHash:id => '#chat/' + id, document:{activeElement:null, querySelectorAll:s => root.querySelectorAll(s), querySelector:() => null},
    serverSigninNotices:o.signins || (() => []),
    window:{UI:{composer:(r, opt) => { const box = {opt, field:{value:opt.draft, focus() { box.focused = true; }, setSelectionRange() {}}, destroy() { box.gone = true; }}; calls.boxes.push(box); return box; }}}});
  vm.runInContext(read('pages/onechat.js'), c);
  root.append(c.oneChat(ticket, o.place || 'chat'));
  c.mountOneChat(root);
  return {c, calls, root, ticket};
}

test('a host is made once and only brought up to date after that, so what is typed stays', () => {
  const {c, calls, root} = page();
  c.mountOneChat(root); c.mountOneChat(root);
  assert.equal(calls.boxes.length, 1);
  assert.equal(calls.filled.length, 3);
  assert.deepEqual(calls.asked, ['t_abcdef', 't_abcdef', 't_abcdef'], 'the open question is pinned over the box');
});

test('on Review the card asks the question: the chat only says where to answer', () => {
  const {calls, root} = page({place:'review', ticket:{questions:[{id:'q1', text:'Blue?', answer:null}]}});
  assert.deepEqual(calls.asked, []);
  assert.match(root.text, /A question waits\. Answer it on the card\./);
});

test('a message goes out as a chat line and shows at once; a failed one leaves no line behind', async () => {
  const good = page();
  assert.equal((await good.calls.boxes[0].opt.onSend({text:' hello ', files:[]})).ok, true);
  assert.deepEqual(good.calls.said, [['t_abcdef', 'hello', 0]]);
  assert.deepEqual(good.calls.notes.map(n => [n.text, !!n.pending, !!n.done, !!n.dropped]), [['hello', true, false, true], ['hello', false, true, false]]);
  const bad = page({fail:true});
  assert.equal((await bad.calls.boxes[0].opt.onSend({text:'hello', files:[]})).ok, false);
  assert.ok(bad.calls.notes.every(n => n.dropped), 'the words go back to the box, not into the chat');
});

test('a shared chat takes words only and names whom to ask; a closed ticket can be written in and says what that does', () => {
  const shared = page({group:{members:[{ws:'ws_1', name:'Kitchen'}]}});
  assert.equal(shared.calls.boxes[0].opt.attach, false);
  assert.match(shared.root.text, /@Kitchen/);
  const closed = page({ticket:{status:'done'}});
  assert.match(closed.calls.boxes[0].opt.hint, /closed\. A question or a change starts the work again/);
});

test('a chat others left is the helper\'s again, in what the box says and in what a send does', async () => {
  const {calls} = page({group:{closed:true, members:[{ws:'ws_1', name:'Kitchen'}]}});
  assert.equal(calls.boxes[0].opt.attach, true);
  await calls.boxes[0].opt.onSend({text:'hello', files:[]});
  assert.ok(calls.notes.some(n => n.done), 'it shows as Sent, as in the helper\'s own chat');
});

test('a ticket that closes while its chat is open keeps the words in a box that says what writing does now', () => {
  const {c, calls, root, ticket} = page();
  c.liveMsgDraft.set('t_abcdef', 'half a sentence');
  ticket.status = 'done'; c.mountOneChat(root);
  assert.equal(calls.boxes[0].gone, true);
  assert.equal(calls.boxes[1].opt.draft, 'half a sentence');
  ticket.status = 'active'; c.mountOneChat(root);
  assert.doesNotMatch(calls.boxes[2].opt.hint, /closed/);
});

test('there is one drawing of a ticket\'s conversation: the old threads are gone', () => {
  const chat = read('pages/ticketchat.js'), review = read('pages/review.js');
  for (const old of ['function tcLine(', 'function tcLineShell(', 'function tcAnswer(', 'function tcQuestion(']) assert.ok(!chat.includes(old), old);
  assert.match(chat, /oneChat\(t, 'chat'\)/);
  assert.match(review, /oneChat\(t, 'review'\)/);
  assert.ok(!review.includes('UI.composer(host, {voice:false, layout:\'box\', attach:false'), 'Review has no message box of its own');
});

test('the page scripts share one global scope: no name is declared twice (the browser would drop the whole second file)', () => {
  const files = [...read('index.html').matchAll(/<script src="((?:pages\/)?[a-z0-9-]+\.js)"/g)].map(m => m[1]).filter(f => fs.existsSync(path.join(web, f)));
  assert.ok(files.includes('pages/live-layer.js') && files.includes('pages/onechat.js') && files.length > 40, 'the scripts of index.html: ' + files.length);
  assert.doesNotThrow(() => new vm.Script(files.map(read).join('\n;\n')));
});

test('a repeating ticket: the box says the words wait for the next run; a shared chat keeps its own words', () => {
  const {oneChatWords, oneChatSpoken} = require(path.join(web, 'pages/onechat.js'));
  assert.equal(oneChatWords(false, true).send, 'Send to next run');
  assert.equal(oneChatWords(true, true).send, undefined);
  assert.deepEqual([oneChatSpoken({history:[{chat_message:true}]}), oneChatSpoken({history:[{text:'made'}]}), oneChatSpoken(null)], [true, false, false]);
});

test('no page script hands h() an event handler: h() writes attributes, and the page policy blocks an inline handler', () => {
  const fs = require('node:fs'), path = require('node:path'), dir = path.join(__dirname, '../src/orch_dashboard/web/pages');
  const bad = [];
  for (const f of fs.readdirSync(dir).filter(x => x.endsWith('.js')))
    fs.readFileSync(path.join(dir, f), 'utf8').split('\n').forEach((l, i) => { if (/\bh\('[a-z]+', \{[^}]*\bon(click|input|change|submit|keydown|toggle|focus|blur):/.test(l)) bad.push(f + ':' + (i + 1)); });
  assert.deepEqual(bad, []);
});

test('a service that wants a new sign-in says so above the box on the Chat page only, and goes when it is done', () => {
  let waits = true;
  const signins = (t, x) => waits ? [{attrs:{}, dataset:{}, kids:[], all:() => [], text:`${t.key} ${x.chat ? 'chat' : 'page'}: Docs needs you to sign in again.`}] : [];
  const {c, root} = page({signins});
  const host = root.kids[0], at = key => host.kids.findIndex(k => k.dataset.key === key), row = host.kids[at('one-signin')];
  assert.equal(row.hidden, false);
  assert.equal(row.text, 'DT-1 chat: Docs needs you to sign in again.');
  assert.equal(at('one-signin') + 1, at('one-foot'));
  waits = false; c.mountOneChat(root);
  assert.equal(row.hidden, true);
  assert.equal(row.text, '');
  waits = true;
  assert.doesNotMatch(page({signins, place:'review'}).root.text, /sign in again/);
});
