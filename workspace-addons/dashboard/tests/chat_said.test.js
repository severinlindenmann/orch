'use strict';
// ORCH-7040: the message you write in a ticket's chat and the line under it (pages/chatsaid.js).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const pages = path.join(__dirname, '../src/orch_dashboard/web/pages');
const S = require(path.join(pages, 'chatsaid.js')), {chatWordsRead} = require(path.join(pages, 'chatwords.js'));
const M = 'm_abcdefgh12345678', plain = x => JSON.parse(JSON.stringify(x));
const flush = async () => { for (let i = 0; i < 6; i++) await new Promise(setImmediate); };

test('Undo only while the helper made nothing, as in orch.again', () => {
  const t = {status:'active', again:{id:M, from:'done', done:1, refs:1, asked:0}, checklist:[{done:true}, {}], refs:[{}], questions:[]};
  assert.equal(S.chatSaidCanUndo(t), true);
  for (const no of [{status:'review'}, {checklist:[{done:true}, {done:true}]}, {refs:[{}, {}]}, {questions:[{}]}, {again:null}]) assert.equal(S.chatSaidCanUndo({...t, ...no}), false);
});
test('where a start stands comes from what is really there', () => {
  assert.deepEqual([{running:true}, {waiting:true}, {age:10}, {age:10, failed:true}, {age:1e9}].map(S.chatSaidStage), ['work', 'line', 'start', 'stopped', 'stopped']);
  assert.equal(S.chatSaidStart('work', 'done').stop, true);
  assert.ok(!S.chatSaidStart('start', 'done').stop, 'no Stop for a helper that is not there');
});
test('an open card first, then the finished result under it', () => {
  const w = {on:'decide', opts:[{id:'a', name:'Blue', suggested:true}, {id:'b', name:'Red'}], finished:true};
  const m = (text, x = {}) => S.chatSaidMeans(text, {...w, ...x}, chatWordsRead).do;
  assert.deepEqual([m('red'), m('make the map bigger'), m('thanks'), m('looks good')], ['pick', 'start', 'talk', 'talk']);
  assert.equal(m('make the map bigger', {finished:false}), 'talk', 'on a ticket in work the words just go to the helper');
  for (const on of ['act', 'needs']) assert.equal(m('put it live, please', {on, opts:[]}), 'talk', 'a button only, also on a finished ticket');
  assert.equal(m('!red'), 'talk', 'a command for this computer');
  assert.equal(m('thanks', {files:true}), 'start', 'a file is work');
});

function page(o = {}) {
  const calls = {acts:[], notes:[], started:0, plain:0, done:[], answers:[], draft:'', toasts:[]}, t = {id:'t_abcdef', status:'done', checklist:[], refs:[], questions:[], ...o.ticket};
  const st = {runs:{}, start_line:null};
  const c = vm.createContext({console, Date, CSS:{escape:x => x}, snapshot:!!o.snapshot, state:st, clean:String, now:() => new Date(), array:x => Array.isArray(x) ? x : [], ticketOf:id => id === t.id ? t : null,
    chatWordsRead, oneChatShared:() => !!o.shared, oneChatClosed:x => ['done', 'dropped'].includes(x.status), oneChatRefill() {}, document:{activeElement:null},
    chatCardItems:() => o.card ? [o.card] : [], chatCardStates:cs => new Map(cs.map(x => [x.id, ''])), chatCardLater:new Map(), chatCardSaving:new Map(), chatCardUndo:new Map([['q', () => calls.toasts.push('undo')]]), chatCardView:() => o.view || {},
    chatActKind:raw => raw.act || '', chatCardSend:(id, it, answer) => { calls.answers.push(answer); return Promise.resolve(o.saved !== false); },
    chatResultSaving:new Set(o.saving ? [t.id] : []), chatResultBack:new Map(), chatResultId:id => id, reviewCardOf:() => o.raw || null, chatResultView:() => ({done:'Done', title:'X', then:o.then || '', blocked:''}), chatResultDone:() => { calls.done.push(1); return Promise.resolve(true); }, reviewApi:() => ({}),
    liveChatNote:(id, text, x) => { const n = {text, ...x}; calls.notes.push(n); return n; }, liveChatDrop:(id, n) => { n.dropped = true; }, liveMsgDraft:new Map(), oneDraft:(id, v) => { calls.draft = v; },
    ticketAttachFiles:async (id, f) => ({ok:true, names:f.map(x => x.name)}), ticketTalkText:(x, n) => x + ' + ' + n.join(), startSend:null,
    act:async (op, args) => { calls.acts.push([op, plain(args)]); if (o.fail) return {ok:false, text:'No.'};
      if (args.work || op === 'chat.start') { t.status = 'ready'; t.again = {id:M, from:'done', at:new Date().toISOString(), done:0, refs:0, asked:0}; return {ok:true, state:{again_result:{id:M, from:'done'}, send_result:{state:'none', delivered:0}}}; }
      if (op === 'chat.unstart') { t.status = 'done'; delete t.again; return {ok:true, state:{unstart_result:{status:'done', read:!!o.read}}}; }
      return {ok:true, state:args.talk ? {talk_result:{id:M}} : {}}; },
    window:{UI:{chatCard:1, chatSaid:x => x, review:{mapCard:x => x}, startStarter:{start:async (id, ops) => { calls.started++; calls.ops = plain(ops); return o.start || {ok:true}; }}}, liveNextRun:() => !!o.repeats, orch:{toast:x => calls.toasts.push(x)}}});
  vm.runInContext(fs.readFileSync(path.join(pages, 'chatsaid.js'), 'utf8'), c);
  const send = (text, files = []) => c.chatSaidSend(t.id, {text, files}, async () => { calls.plain++; return {ok:true}; });
  const line = (rows = [{w:'y', id:M, at:'x'}]) => c.chatSaidIn(rows, null, t.id).find(r => r.w === 'u')?.line;
  const press = async key => { line().acts.find(a => a.key === key).onClick(); await flush(); };
  return {c, t, st, calls, send, line, press};
}

test('a change in a closed ticket starts the work once, and Undo takes back exactly that', async () => {
  const p = page();
  assert.equal((await p.send('Add a hotel near the port')).ok, true); await flush();
  assert.deepEqual(p.calls.acts, [['chat.say', {ticket:'t_abcdef', text:'Add a hotel near the port', work:true}]]);
  assert.equal(p.calls.started, 1); assert.equal(p.calls.plain, 0);
  assert.match(p.line().text, /starts again/);
  p.st.runs.t_abcdef = {running:true};
  assert.deepEqual(plain(p.line().acts.map(a => a.label)), ['Stop', 'Undo, back to Done']);
  await p.press('undo');
  assert.deepEqual(p.calls.acts.at(-1), ['chat.unstart', {ticket:'t_abcdef', id:M}]);
  assert.match(p.line().text, /^Taken back\. The ticket is Done again and nothing runs\.$/);
});
test('thanks starts nothing; one button starts the same message', async () => {
  const p = page();
  await p.send('Thanks, lovely'); await flush();
  assert.deepEqual(p.calls.acts[0][1], {ticket:'t_abcdef', text:'Thanks, lovely', talk:true});
  assert.equal(p.calls.started, 0);
  assert.match(p.line().text, /Nothing starts/);
  await p.press('work');
  assert.deepEqual(p.calls.acts.at(-1), ['chat.start', {ticket:'t_abcdef', id:M}]);
  assert.equal(p.calls.started, 1);
});
test('"looks good" below a result is Done, never when Done starts something else', async () => {
  const raw = {card:{kind:'check'}}, ok = page({ticket:{status:'review'}, raw}), more = page({ticket:{status:'review'}, raw, then:'It goes live.'});
  await ok.send('Looks good, thanks'); await more.send('Looks good, thanks'); await flush();
  assert.equal(ok.calls.done.length, 1); assert.equal(ok.calls.acts.length, 0);
  assert.equal(more.calls.done.length, 0);
  assert.match(more.line().text, /press Done on the card/);
});
test('an answer goes to the card; taken back, the words are in the box again', async () => {
  const card = {id:'q', it:{id:'q', raw:{}, cardKind:'choice'}}, view = {answers:[{id:'A', label:'Blue', suggested:true}, {id:'B', label:'Red'}]};
  const p = page({ticket:{status:'waiting'}, card, view});
  await p.send('Red'); await flush();
  assert.deepEqual(plain(p.calls.answers), [{verdict:'ok', picked:'B'}]);
  assert.match(p.line().text, /^That was your answer: Red\.$/); assert.equal(p.calls.plain, 0);
  await p.send('Red, but with a bigger font');
  assert.deepEqual(plain(p.calls.answers[1]), {verdict:'talk', picked:'B', note:{text:'Red, but with a bigger font'}});
  const back = page({ticket:{status:'waiting'}, card, view, saved:false});
  await back.send('Red'); await flush();
  assert.equal(back.calls.draft, 'Red'); assert.ok(back.calls.notes[0].dropped); assert.equal(back.line(), undefined);
  await p.send('Hmm, what is the difference?');
  assert.equal(p.calls.plain, 1); assert.match(p.line().text, /The card stays open/);
});
test('words never do what only a button may do', async () => {
  for (const act of ['live', 'run', 'hands', 'try', 'blocked']) {
    const p = page({ticket:{status:'waiting'}, card:{id:'q', it:{id:'q', raw:{act}}}});
    await p.send('yes, do it'); await flush();
    assert.deepEqual([p.calls.plain, p.calls.answers.length, p.calls.done.length, p.calls.acts.length], [1, 0, 0, 0], act);
  }
});
test('a shared chat and a repeating ticket send as they always did; a failed send keeps the words', async () => {
  for (const o of [{shared:true}, {repeats:true}, {snapshot:true}]) { const p = page(o); await p.send('Add a hotel'); assert.deepEqual([p.calls.plain, p.calls.acts.length], [1, 0]); }
  const bad = page({fail:true}), r = await bad.send('Add a hotel');
  assert.equal(r.ok, false); assert.ok(bad.calls.notes.every(n => n.dropped)); assert.equal(bad.calls.started, 0);
  assert.equal((await page({saving:true}).send('And June')).ok, false);
});
test('no helper came: the line says so and offers to try again; it is never read as working', async () => {
  const p = page({start:{ok:false, text:'Sign in first.'}});
  await p.send('Add a hotel'); await flush();
  assert.match(p.line().text, /stopped/); assert.deepEqual(plain(p.line().acts.map(a => a.key)), ['again', 'undo']);
  await p.press('again');
  assert.equal(p.calls.started, 2);
});
test('only under the newest message, and gone once the helper answered', () => {
  const p = page({ticket:{status:'active', again:{id:M, from:'done', done:0, refs:0, asked:0, at:new Date().toISOString()}}});
  assert.ok(p.line());
  assert.equal(p.line([{w:'y', id:M}, {w:'y', id:'m_other'}]), undefined);
  assert.equal(p.line([{w:'y', id:M}, {w:'h', text:'Here it is'}]), undefined);
  assert.equal(p.line([{w:'y', id:M, pending:true}]), undefined);
});
