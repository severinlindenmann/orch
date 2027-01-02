'use strict';
// ORCH-7038: what you decide on or look at stands as a card in its ticket's chat (pages/chatcards.js): what each kind
// shows, which one is open, and that an answer is Review's own, once, with Undo; Change says so to orch.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const web = path.join(__dirname, '../src/orch_dashboard/web');
const file = path.join(web, 'pages/chatcards.js');
const C = require(file);
const T = m => '2027-01-02T10:' + String(m).padStart(2, '0') + ':00Z';
const plain = x => JSON.parse(JSON.stringify(x));
const ID = 'core:q:t_abcdef:q1';

test('only questions become cards: never a command, a merge, a link that goes live, a result', () => {
  const ok = (kind, card = 'draft', key = 'q1') => C.chatCardOk({key, card:{kind:card}, card_kind:{kind}});
  for (const k of ['question', 'choice', 'ideas', 'before_after', 'changed_words', 'pictures', 'document', 'numbers']) assert.ok(ok(k), k);
  for (const k of ['put_live', 'run_it', 'try_yourself', 'stuck', 'result', 'test_results']) assert.ok(!ok(k), k);
  assert.ok(!ok('question', 'run') && !ok('pictures', 'check') && !ok('document', 'link') && !ok('pictures', 'draft', 'review') && !C.chatCardOk({}));
});

test('a question keeps the order the helper asked in and says why one is suggested', () => {
  const it = {cardKind:'question', title:'Which ferry?', holds:'Work waits', facts:['Night €148'], preview:{type:'options', options:[{id:'Day', title:'Day', suggested:true, why:'Cheaper.'}, {id:'Night', title:'Night'}]},
    raw:{card:{preview:{options:[{id:'Night'}, {id:'Day'}]}}}};
  const v = C.chatCardView(it, '10:20');
  assert.deepEqual([v.family, v.label, v.holds, v.when, v.why], ['decide', 'Question', 'Work waits', '10:20', 'Suggested because: Cheaper.']);
  assert.deepEqual(v.answers.map(a => [a.id, a.suggested]), [['Night', false], ['Day', true]]);
  const plainQ = C.chatCardView({cardKind:'question', title:'What is the name?', okLabel:'Looks good', preview:{type:'doc'}, raw:{}});
  assert.ok(!plainQ.answers && !plainQ.okWord, 'a question without answers is written, never approved');
});

test('each kind shows its thing small', () => {
  const view = (cardKind, preview, more = {}) => C.chatCardView({cardKind, title:'X', preview, raw:{}, ...more});
  const choice = view('choice', {type:'options', options:[{id:'A', title:'Calm', preview:{type:'img', src:'/a'}}, {id:'B', title:'Busy', preview:{type:'page', src:'/b'}}]});
  assert.deepEqual(choice.answers.map(a => [a.button, a.src, !!a.page]), [['Use A', '/a', false], ['Use B', '/b', true]]);
  const pair = view('before_after', {type:'compare', note:'The price stands first', before:{type:'img', src:'/1'}, after:{type:'img', src:'/2'}}, {okLabel:'Use it', noLabel:'Keep the old one'});
  assert.deepEqual([pair.pair.map(p => p.label + p.src), pair.pairNote, pair.okWord, pair.noWord], [['Before/1', 'After/2'], 'The price stands first', 'Use it', 'Keep the old one']);
  const words = view('changed_words', {type:'compare', before:{paras:['Hello', 'Close it']}, after:{paras:['Hello', 'Done']}});
  assert.deepEqual(words.changes, [{from:'Close it', to:'Done'}], 'a line that stayed is not a change');
  assert.deepEqual(C.chatCardChanges({diff:[{op:'-', text:'a'}, {op:'+', text:'b'}, {op:'+', text:'c'}]}), [{from:'a', to:'b'}, {from:'', to:'c'}]);
  assert.deepEqual(C.chatCardChanges({before:{heading:'old.md', paras:['Hi', 'a']}, after:{heading:'new.md', paras:['Hi', 'b']}}), [{from:'a', to:'b'}], 'file names are not changed words');
  const doc = view('document', {type:'doc', heading:'Plan', paras:['# One two', 'three']}, {okLabel:'Looks good', then:'I build it'});
  assert.deepEqual([doc.family, doc.doc.lines, doc.doc.size, doc.okWord, doc.thenWord, doc.then], ['look', ['One two', 'three'], '4 words', 'Looks good', 'Looks good', 'I build it'], 'the button says what the helper waits for');
  assert.deepEqual(view('pictures', {type:'img', src:'/p', alt:'The page'}).shots, [{label:'The page', src:'/p', page:false}]);
  assert.deepEqual(view('numbers', {type:'table', cols:['a'], rows:[['1']]}).table, {cols:['a'], rows:[['1']]});
  assert.equal(view('numbers', {type:'doc', chart:{bars:[{label:'a', value:1}]}}).chart.bars.length, 1);
});

test('the newest card stands open, older ones are a line until opened, a put off one waits; a new version shows again', () => {
  const cards = [{id:'a', digest:'1', at:T(1)}, {id:'b', digest:'1', at:T(5)}, {id:'c', digest:'1', at:T(3)}], s = (later, shown) => Object.fromEntries(C.chatCardStates(cards, new Map(later), new Set(shown)));
  assert.deepEqual(s([], []), {a:'line', b:'', c:'line'});
  assert.deepEqual(s([], ['a']), {a:'', b:'', c:'line'});
  assert.deepEqual(s([['b', '1']], []), {a:'line', b:'later', c:''});
  assert.deepEqual(s([['b', 'old']], []), {a:'line', b:'', c:'line'});
  const twins = C.chatCardStates([{id:ID, digest:'1', at:T(1)}, {id:'core:q:t_abcdef:q10', digest:'1', at:T(1)}], new Map(), new Set());
  assert.deepEqual([...twins.values()], ['line', ''], 'asked in the same second: the later one');
});

test('sorted ideas are sent by number, lines with their own answers in their own words', () => {
  assert.deepEqual(C.chatCardSorted({1:'Keep', 3:'No', 4:'Later'}), {ideas:{keep:[1], no:[3], later:[4]}});
  assert.deepEqual(C.chatCardSorted({2:'Drop'}, [['Keep it', 'Drop'], ['Keep it', 'Drop']]), {picks:{2:'Drop'}});
});

test('an answered question opens again as it was asked, only when orch says it can be changed', () => {
  const e = {id:ID, key:'q1', ticket:'t_abcdef', text:'Which?', card:{}, options:['A', 'B'], card_kind:{kind:'question'}, digest:'d', change:true, decision:{}};
  assert.deepEqual(C.chatCardAgain(e).card.preview.options.map(o => o.id), ['A', 'B']);
  for (const no of [{change:undefined}, {digest:undefined}, {card_kind:{kind:'run_it'}}]) assert.equal(C.chatCardAgain({...e, ...no}), null);
});

function page(o = {}) {
  const calls = {api:[], toasts:[], timers:[], order:[]}, raw = {id:ID, key:'q1', ticket:'t_abcdef', digest:'d1', since:T(5), card:{kind:'choice', title:'Which ferry?'}, card_kind:{kind:'question'}};
  const more = (o.cards || []).map(c => ({...raw, ...c}));
  const item = c => ({id:c.id, digest:c.digest, title:c.card.title, cardKind:c.card_kind.kind, raw:c, preview:{type:'options', options:[{id:'Day', title:'Day'}, {id:'Night', title:'Night'}]}});
  const api = {hold:(it, v) => calls.api.push('hold ' + it.id.slice(-2) + ' ' + v), release:it => calls.api.push('release ' + it.id.slice(-2)), settled:it => calls.api.push('settled ' + it.id.slice(-2)), canDiscard:() => true,
    answer:async a => { calls.api.push(a); return o.answer || {ok:true}; }};
  const ticket = {id:'t_abcdef', questions:[{id:'q9', options:['A', 'B'], answer:'A'}]};
  const c = vm.createContext({snapshot:!!o.snapshot, clean:String, array:x => Array.isArray(x) ? x : [], now:() => new Date(), time:x => x, needAddress:id => '#' + id, LIVE_ASK_UNDO_MS:5200, liveAskPending:new Map(), liveAskDrafts:new Map(), liveAskOpen:new Set(),
    setTimeout:fn => calls.timers.push(fn), clearTimeout() {}, document:{activeElement:null}, oneChatRefill() {}, refresh() {}, ticketOf:id => id === ticket.id ? ticket : null, liveAskOnPage:() => !!o.onPage, liveViewOf:() => o.view || 'chat',
    chatResultPlace:require(path.join(web, 'pages/chatresult.js')).chatResultPlace, reviewApi:() => api, reviewAnswered:() => o.answered || [], state:{review:{cards:[raw, ...more]}},
    window:{UI:{chatCard:x => x, review:{mapCard:item, joinItems:o.join || (x => x)}}, orch:{toast:(text, kind, undo) => { calls.toasts.push({text, kind, undo}); return {endAction() {}}; }}}});
  vm.runInContext(fs.readFileSync(file, 'utf8'), c);
  const box = place => ({closest:s => s === '[data-one-chat]' ? (place === 'dock' ? null : {dataset:{place}}) : s === '#live-dock' && place === 'dock' ? {} : null});
  return {c, calls, raw, box, rows:(place = 'chat', rows = [{w:'h', at:T(1)}]) => c.chatCardsIn(rows, box(place), 't_abcdef')};
}

test('a question is asked once: as a card in the chat, else above the box', () => {
  const asks = (o, place) => { const p = page(o); return [p.rows(place).filter(r => r.w === 'k').length, p.c.chatCardAsks(p.box(place), 't_abcdef').size]; };
  assert.deepEqual(asks({}, 'chat'), [1, 1]);
  assert.deepEqual(asks({}, 'dock'), [1, 1]);
  assert.deepEqual(asks({}, 'review'), [0, 0], "beside Review's own card");
  assert.deepEqual(asks({onPage:true}, 'dock'), [0, 0], "beside the ticket page's card");
  assert.deepEqual(asks({view:'term'}, 'dock'), [0, 0], 'the terminal hides the chat');
  assert.deepEqual(asks({snapshot:true}, 'chat'), [0, 0]);
});

test('one filled button per screen: on the ticket page the newest card has it, in the panel beside a page none has', () => {
  const p = page(), quiet = place => p.c.chatCardNode(p.rows(place)[1], 't_abcdef').quiet;
  assert.deepEqual([quiet('chat'), quiet('dock')], [false, true]);
});

test('when the talk goes on below an open card, the box points back to it', () => {
  const p = page();
  p.rows('chat', [{w:'h', at:T(1)}]);
  assert.equal(vm.runInContext('chatCardTail.size', p.c), 0);
  p.rows('chat', [{w:'h', at:T(1)}, {w:'y', at:T(9)}]);
  assert.equal(vm.runInContext("chatCardTail.get('t_abcdef')", p.c), ID);
});

test('an answer waits for its Undo, is Review\'s own with the digest shown, and goes once', async () => {
  const p = page(), node = p.c.chatCardNode(p.rows()[1], 't_abcdef');
  node.onAnswer('Day'); node.onAnswer('Night');
  assert.deepEqual([p.rows()[1].phase, p.rows()[1].said, plain(p.calls.api)], ['saving', 'You answered: Day', ['hold q1 ok']]);
  p.calls.timers[0]();
  await new Promise(setImmediate);
  assert.deepEqual(plain(p.calls.api).slice(1), [{id:ID, digest:'d1', verdict:'ok', picked:'Day', change:false}]);
  const u = page(), n = u.c.chatCardNode(u.rows()[1], 't_abcdef');
  n.onAnswer('Day'); u.calls.toasts[0].undo();
  await new Promise(setImmediate);
  assert.deepEqual([plain(u.calls.api), u.rows()[1].phase], [['hold q1 ok', 'release q1'], '']);
});

test('while the newest card waits for its Undo no older one opens under the click', () => {
  const p = page({cards:[{id:'core:q:t_abcdef:q0', key:'q0', since:T(2)}]}), phases = () => p.rows().filter(r => r.w === 'k').map(r => r.phase);
  assert.deepEqual(phases(), ['line', '']);
  p.c.chatCardNode(p.rows().at(-1), 't_abcdef').onAnswer('Day');
  assert.deepEqual(phases(), ['line', 'saving']);
});

test('own words are words, never a yes', async () => {
  const p = page(); p.c.chatCardNode(p.rows()[1], 't_abcdef').onWrite('  the cheaper one '); p.c.chatCardNode(p.rows()[1], 't_abcdef').onWrite('  ');
  p.calls.timers[0](); await new Promise(setImmediate);
  assert.deepEqual(plain(p.calls.api[1]), {id:ID, digest:'d1', verdict:'talk', note:{text:'the cheaper one'}, change:false});
});

test('a second or out-of-date answer is refused and said', async () => {
  for (const [code, end] of [['decided', 'settled q1'], ['changed', 'release q1']]) {
    const p = page({answer:{ok:false, error:{code, message:'Answered on the phone.'}}}); p.c.chatCardNode(p.rows()[1], 't_abcdef').onAnswer('Day');
    p.calls.timers[0](); await new Promise(setImmediate);
    assert.deepEqual([p.calls.api.at(-1), p.calls.toasts.at(-1).text], [end, 'Answered on the phone.']);
  }
});

test('one card for several questions answers each of them', async () => {
  const two = {id:'core:q:t_abcdef:q2', key:'q2', digest:'d2'}, p = page({cards:[two], join:xs => [{...xs[0], id:'joint:x', digest:'j', joint:xs, jointRows:xs.map(() => ({name:'n'}))}]});
  assert.equal(p.c.chatCardAsks(p.box('chat'), 't_abcdef').size, 2);
  p.c.chatCardNode(p.rows()[1], 't_abcdef').onAnswer('Day');
  p.calls.timers[0](); await new Promise(setImmediate);
  assert.deepEqual(plain(p.calls.api).filter(x => x.id).map(x => [x.id.slice(-2), x.digest, x.picked]), [['q1', 'd1', 'Day'], ['q2', 'd2', 'Day']]);
});

test('an answered card is one line; Change opens it in place and says it is a change', async () => {
  const e = {id:'core:q:t_abcdef:q9', key:'q9', ticket:'t_abcdef', text:'Which?', card:{}, card_kind:{kind:'question'}, digest:'d9', change:true, options:['A', 'B'], decision:{action:'use', picked:'A'}, at:T(2)};
  const p = page({answered:[e]}), rows = () => p.rows('chat', [{w:'d', q:'q9', at:T(2), text:'You answered: A'}]);
  const line = p.c.chatCardNode(rows()[0], 't_abcdef');
  assert.deepEqual([line.state, line.did, line.again.label], ['done', 'You answered: A', 'Change']);
  line.again.onClick();
  const open = p.c.chatCardNode(rows()[0], 't_abcdef');
  assert.equal(open.state, ''); assert.ok(open.onBack && !open.onDiscard && !open.open);
  open.onAnswer('Night'); p.calls.timers[0](); await new Promise(setImmediate);
  assert.deepEqual(plain(p.calls.api), [{id:e.id, digest:'d9', verdict:'ok', picked:'Night', change:true}]);
  assert.equal(page().rows('chat', [{w:'d', q:'q9', at:T(2), text:'x'}])[0].w, 'd', 'without its card the plain line stays');
});
