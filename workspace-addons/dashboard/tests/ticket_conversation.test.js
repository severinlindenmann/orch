// O-07 improved (owner, 28 Nov: "the ticket history like a chat is not there anymore, why"): ORCH-777's chat-like history
// is back as the ticket's Conversation. Its rules (every entry has one owner, nothing twice or missing) are ORCH-777's,
// tested here as they were on the Overview; it reads oldest first (newest at the bottom), on its own tab beside
// Overview.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const helpers = require('../src/orch_dashboard/web/helpers.js');
const source = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.js'), 'utf8');

function context(extra = {}) {
  const ctx = {array:v => Array.isArray(v) ? v : [], h:(tag, attrs, ...children) => ({tag, attrs, children}), iconEl:n => n, clean:s => String(s ?? ''),
    name:v => String(v ?? '').replace(/^(human|agent):/, ''), time:v => String(v).slice(11, 16), window:{UI:{stamp:at => String(at).slice(0, 10)}, DashHelpers:helpers, orch:{toast(){}}},
    snapshot:false, state:{}, render(){}, ...extra};
  vm.createContext(ctx);
  vm.runInContext(source.slice(source.indexOf('// These three icons'), source.indexOf('function detail(t)')), ctx);
  return ctx;
}
const run = (c, code, vars) => { Object.assign(c, vars); return vm.runInContext(code, c); };
const entries = (c, t, files = []) => run(c, 'conversationEntries(t, files)', {t, files});
const kinds = r => [...r.entries.map(x => x.kind + ':' + (x.q?.id || x.entry?.text || x.files?.map(f => (f.file || f).name).join('+')))];
const text = node => node == null ? '' : typeof node !== 'object' ? String(node) : Array.isArray(node) ? node.map(text).join('') : text(node.children);
const find = (node, test) => { if (!node || typeof node !== 'object') return null; if (Array.isArray(node)) { for (const n of node) { const f = find(n, test); if (f) return f; } return null; } return test(node) ? node : find(node.children, test); };

const T0 = '2026-11-17T08:00:00Z';
test('an answered question shows once, as its card; its Asked and Answered lines are dropped', () => {
  const c = context();
  const t = {id:'t_one', created_at:T0, history:[{at:T0, by:'human:pat', text:'Created'}, {at:'2026-11-17T09:00:00Z', by:'agent:claude', text:'Asked q1, sent to phone'},
    {at:'2026-11-17T09:05:00Z', by:'human:pat', via:'phone', text:'Answered q1: B'}],
    questions:[{id:'q1', text:'Which layout?', answer:'B', answered_at:'2026-11-17T09:05:00Z', via:'phone'}]};
  assert.deepEqual(kinds(entries(c, t)), ['answer:q1', 'event:Created']);
});

test('a question that no longer exists keeps its history lines; an open question is on top, not in the history', () => {
  const c = context();
  const t = {id:'t_one', created_at:T0, history:[{at:'2026-11-17T09:00:00Z', by:'human:pat', text:'Answered q7: later'}, {at:'2026-11-17T10:00:00Z', by:'agent:claude', text:'Asked q2, sent to phone'}],
    questions:[{id:'q2', text:'Open one?', answer:null}]};
  assert.deepEqual(kinds(entries(c, t)), ['event:Answered q7: later']);
});

test('a taken-back question is still in the history, at its answer time', () => {
  const c = context();
  const r = entries(c, {id:'t', questions:[{id:'q1', text:'Ship?', answer:'Yes', taken_back:true, answered_at:'2026-11-18T10:00:00Z', asked_at:'2026-11-18T09:00:00Z'}]});
  assert.equal(r.entries[0].kind, 'answer');
  assert.equal(r.entries[0].at, Date.parse('2026-11-18T10:00:00Z'));
});

test('files a person attached: with the request in the first 2 minutes, a message later; the Attached line never also shows', () => {
  const c = context();
  const t = {id:'t_one', created_at:T0, history:[{at:T0, by:'human:pat', text:'Created'}, {at:'2026-11-17T08:01:00Z', by:'human:pat', text:'Attached brief.png'},
    {at:'2026-11-18T08:00:00Z', by:'human:pat', via:'phone', text:'Attached phone.png'}, {at:'2026-11-18T09:00:00Z', by:'human:pat', text:'Attached gone.png'}]};
  const r = entries(c, t, [{name:'brief.png', mtime:T0}, {name:'phone.png', mtime:'2026-11-18T08:00:00Z'}]);
  assert.deepEqual([...r.request.map(f => f.name)], ['brief.png']);
  assert.deepEqual(kinds(r), ['event:Attached gone.png', 'attached:phone.png', 'event:Created'], 'a deleted file keeps its row; the request file is not in the stream');
  assert.equal(r.entries[1].via, 'phone');
});

test('without any creation time every attached file belongs to the request', () => {
  const c = context();
  const r = entries(c, {id:'t', history:[{by:'human:pat', text:'Attached a.png'}]}, [{name:'a.png'}]);
  assert.deepEqual([...r.request.map(f => f.name)], ['a.png']);
  assert.equal(r.entries.length, 0);
});

test('#1812: the request files are the ones the ticket kept, whatever the time; a slow upload is still the request', () => {
  const c = context();
  const t = {id:'t', created_at:T0, request:{note:'Do it', files:['slow.png']}, history:[{at:T0, by:'human:pat', text:'Created'},
    {at:'2026-11-17T08:05:00Z', by:'human:pat', text:'Attached slow.png'}, {at:'2026-11-17T08:01:00Z', by:'human:pat', text:'Attached later.png'}]};
  const r = entries(c, t, [{name:'slow.png'}, {name:'later.png'}]);
  assert.deepEqual([...r.request.map(f => f.name)], ['slow.png']);
  assert.deepEqual(kinds(r), ['attached:later.png', 'event:Created']);
});

test('#1812: a result file sits at the time of its Added file line, so a rewrite never moves it; the line is not shown twice', () => {
  const c = context();
  const t = {id:'t', created_at:T0, history:[{at:T0, by:'human:pat', text:'Created'}, {at:'2026-11-17T09:00:00Z', by:'human:pat', text:'Added file out.md'}]};
  const r = entries(c, t, [{name:'out.md', mtime:'2026-11-19T12:00:00Z'}]);
  assert.deepEqual(kinds(r), ['files:out.md', 'event:Created']);
  assert.equal(r.entries[0].at, Date.parse('2026-11-17T09:00:00Z'));
});

test('evidence files sit in their task line; a result file with the same name is that evidence; other results group by 10 minutes', () => {
  const c = context();
  const ev = name => ({type:'file', ref:'.orch/tickets/t_one/evidence/' + name, at:'2026-11-18T10:00:00Z'});
  const t = {id:'t_one', created_at:T0, checklist:[{id:'c1', text:'Build it', done:true, evidence:[ev('shot.png'), ev('shot.png')]}, {id:'c2', text:'Check it', evidence:[ev('log.txt')]}],
    history:[{at:'2026-11-18T10:00:00Z', by:'agent:claude', text:'Check c1 done'}, {at:'2026-11-18T09:00:00Z', by:'agent:claude', text:'Added check c1'}]};
  const files = [{name:'shot.png', mtime:'2026-11-18T10:00:00Z'}, {name:'a.md', mtime:'2026-11-18T12:00:00Z'}, {name:'b.md', mtime:'2026-11-18T11:55:00Z'},
    {name:'c.md', mtime:'2026-11-18T11:49:00Z'}, {name:'old.md'}];
  const r = entries(c, t, files);
  assert.deepEqual(kinds(r), ['files:a.md+b.md', 'files:c.md', 'files:log.txt', 'event:Check c1 done', 'files:old.md']);
  const line = r.entries.find(x => x.kind === 'event');
  assert.deepEqual([...line.files.map(f => f.file.name)], ['shot.png'], 'one file once, inside "Finished a task"');
  assert.equal(r.entries[2].label, 'Check it', 'evidence of a task without a done line is its own message, named by the task');
  assert.ok(!kinds(r).some(k => k.includes('Added check')), 'a helper adding a task is Activity only');
});

test('story lines: helper noise stays on Activity, a person line no rule knows still shows, status moves to Check and Done show', () => {
  const c = context();
  const t = {id:'t', history:[
    {at:'2026-11-18T10:00:00Z', by:'agent:claude', text:'pull-requests refresh: 2 checks'}, {at:'2026-11-18T10:01:00Z', by:'agent:claude', text:'Set ext.automation'},
    {at:'2026-11-18T10:02:00Z', by:'orch', text:'Model picked: Opus (it mentions draft)'}, {at:'2026-11-18T10:03:00Z', by:'orch', text:'Status open -> active'},
    {at:'2026-11-18T10:04:00Z', by:'human:pat', text:'Claude started'}, {at:'2026-11-18T10:05:00Z', by:'agent:claude', text:'Status active -> review'},
    {at:'2026-11-18T10:06:00Z', by:'human:pat', text:'Edited due (was: 2026-11-20 | now: 2026-11-21)'}]};
  assert.deepEqual(kinds(entries(c, t)), ['event:Edited due (was: 2026-11-20 | now: 2026-11-21)', 'event:Status active -> review', 'event:Claude started']);
});

test('undated entries come last in the order written; a future time sorts on top; same time: answer, file, line', () => {
  const c = context();
  const t = {id:'t', history:[{by:'human:pat', text:'First undated'}, {at:'2026-11-18T10:00:00Z', by:'human:pat', text:'Dated'}, {by:'human:pat', text:'Second undated'},
    {at:'2099-01-01T00:00:00Z', by:'human:pat', text:'Future'}, {at:'2026-11-18T10:00:00Z', by:'human:pat', text:'Attached x.png'}],
    created_at:'2026-11-01T00:00:00Z', questions:[{id:'q1', text:'Q', answer:'A', answered_at:'2026-11-18T10:00:00Z'}]};
  const r = entries(c, t, [{name:'x.png'}]);
  assert.deepEqual(kinds(r), ['event:Future', 'answer:q1', 'attached:x.png', 'event:Dated', 'event:First undated', 'event:Second undated']);
  assert.equal(run(c, 'convDay(x)', {x:r.entries[5]}), 'Earlier');
});


test('review fixes: a person file used as evidence shows once; a Done ticket keeps an unanswered question line; times as numbers', () => {
  const c = context();
  const t = {id:'t_one', status:'done', created_at:T0, history:[{at:'2026-11-18T08:00:00Z', by:'human:pat', text:'Attached plan.png'}, {at:'2026-11-18T09:00:00Z', by:'agent:claude', text:'Check c1 done'},
    {at:'2026-11-18T10:00:00Z', by:'human:pat', text:'Asked q3, by hand'}],
    checklist:[{id:'c1', text:'Use it', evidence:[{type:'file', ref:'.orch/tickets/t_one/evidence/plan.png', at:'2026-11-18T09:00:00Z'}]}], questions:[{id:'q3', text:'Still open?', answer:null}]};
  const r = entries(c, t, [{name:'plan.png', mtime:'2026-11-18T08:00:00Z'}]);
  assert.deepEqual(kinds(r), ['event:Asked q3, by hand', 'event:Check c1 done', 'attached:plan.png']);
  assert.equal(r.entries[1].files.length, 0);
  assert.equal(run(c, 'timeOf(1763460000000)'), 1763460000000);
  assert.equal(run(c, 'timeOf(null)'), null);
});

// #1781 / #1782 / #1783: what the helper said, the runs and the add-on that wrote a line, in plain words
const T1 = '2026-11-19T09:00:00Z', T2 = '2026-11-19T09:52:00Z';
const storyTicket = () => ({id:'t_said', created_at:T0, checklist:[{id:'c1', text:'Write it'}, {id:'c2', text:'Post it'}],
  history:[{at:T0, by:'human:pat', text:'Created'}, {at:'2026-11-19T09:30:00Z', by:'agent:claude', chat_message:true, id:'m_aaaaaaaaaaaaaaaa', text:'The draft is in Files.\nOne open point.'},
    {at:'2026-11-19T09:40:00Z', by:'system', addon:'automation', text:'Summary updated'}, {at:'2026-11-19T09:50:00Z', by:'system', addon:'dashboard', text:'Summary checked'}],
  runs:[{id:'r_aaaa1111', agent:'claude', started:T1, ended:T2, minutes:52, tasks:['c1', 'c2']}, {id:'r_bbbb2222', agent:'claude', started:'2026-11-20T08:00:00Z'},
    {id:'r_cccc3333', agent:'claude', started:T1, ended:T1, minutes:0}]});

test('the Overview shows what the helper said as a message, each run as one line, and the add-on that wrote a line', () => {
  const c = context();
  const t = storyTicket(), r = entries(c, t);
  assert.deepEqual([...r.entries.map(x => x.kind)], ['run', 'run', 'event', 'event', 'event', 'run', 'event']);
  const shown = r.entries.map(x => run(c, 'convEntry(t, x)', {t, x}));
  assert.equal(text(find(shown[0], n => n.tag === 'p')), 'Helper started working', 'a run without an end');
  assert.match(text(shown[1]), /^Helper worked for 52 minutes · finished 2 tasks/);
  const said = shown.find(n => n.attrs['data-key']?.startsWith('history-said-'));
  assert.equal(said.tag, 'article');
  assert.match(text(said), /^Helper.*The draft is in Files\.\nOne open point\./s);
  assert.equal(find(said, n => n.tag === 'p')?.attrs.className, 'preserve-lines');
  const tagged = shown.filter(n => find(n, x => x.attrs?.className === 'tag'));
  assert.deepEqual([...tagged.map(n => text(find(n, x => x.attrs?.className === 'tag')))], ['Automation'], "the dashboard's own lines carry no tag");
  assert.match(text(shown[5]), /^Helper worked for less than a minute/);
});


// ---- The Conversation itself (O-07 improved)
const chatTicket = () => ({id:'t_chat', created_at:T0, note:'Make the spring deck for Friday.', status:'review',
  history:[{at:T0, by:'human:pat', text:'Created'}, {at:'2026-11-17T09:00:00Z', by:'agent:claude', chat_message:true, text:'Working on it.'},
    {at:'2026-11-17T09:10:00Z', by:'human:pat', chat_message:true, text:'Use the new logo please.'}, {at:'2026-11-17T09:20:00Z', by:'agent:claude', text:'Asked q1, by hand'},
    {at:'2026-11-17T09:30:00Z', by:'human:pat', text:'Answered q1: Blue'}],
  questions:[{id:'q1', text:'Which colour?', answer:'Blue', answered_at:'2026-11-17T09:30:00Z'}]});
const ctxWith = () => context({allArtifactFiles:() => [], linkRefs:(t, v) => v, emptyRow:v => v, hasValue:(t, f) => t[f] != null && String(t[f]).trim() !== ''});

test('the conversation reads oldest first: what was asked opens it (for the Created line), newest at the bottom', () => {
  const c = ctxWith(), t = chatTicket();
  const list = run(c, 'conversationList(t)', {t});
  assert.deepEqual([...list.map(x => x.kind + ':' + (x.q?.id || x.entry?.text || x.text))],
    ['asked:Make the spring deck for Friday.', 'event:Working on it.', 'event:Use the new logo please.', 'answer:q1']);
  assert.equal(run(c, 'conversationCount(t)', {t}), 4);
});

test("a person's own message sits on the right (mine); the helper's on the left", () => {
  const c = ctxWith(), t = chatTicket(), list = run(c, 'conversationList(t)', {t});
  const cls = x => run(c, 'x.kind === "asked" ? convAskedEntry(t, x) : convEntry(t, x)', {t, x}).attrs.className;
  assert.equal(cls(list[0]), 'history-msg mine', 'what the person asked');
  assert.equal(cls(list[1]), 'history-msg', 'the helper said');
  assert.equal(cls(list[2]), 'history-msg mine', 'the person said');
});

test('a Conversation tab right beside Overview; the address ?tab=conversation opens it', () => {
  const a = ctxWith(), t = chatTicket();
  assert.deepEqual([...run(a, 'ticketTabList(t)', {t, ticketFileCount:() => 0}).map(x => x[0])].slice(0, 2), ['overview', 'conversation']);
  assert.equal(run(a, 'ticketSelectedTab(t)', {t, tabFromAddress:() => 'conversation', ticketTabs:new Map()}), 'conversation');
});

test("the Overview's Latest is the conversation's last three, newest at the bottom, with Open the conversation", () => {
  const c = ctxWith(), t = chatTicket();
  const node = run(c, 'overviewLatest(t)', {t});
  const lines = node.children[1].map(text);
  assert.equal(lines.length, 3);
  assert.match(lines[0], /^Helper: Working on it\./);
  assert.match(lines[2], /^Helper asked: Which colour\? · answer: Blue/);
  assert.ok(find(node, n => n.attrs?.['data-key'] === 'overview-open-conversation' && n.attrs['data-tab'] === 'conversation'));
});

test('detail(): the Overview ends with Latest; the conversation has its own panel', () => {
  assert.match(source, /overviewLatest\(t\), request\];/);
  assert.match(source, /panel\('conversation', 'Conversation', conversationPane\(t\)\),/);
});

// 28 Nov re-check (O-07 shot): a helper's own command with no tool name is stored as "agent:unknown"; the Conversation
// read "Unknown · Finished a task: …". It names the helper: the ticket's run, else the last named helper, else "Helper".
test('a task step by a helper orch could not name shows the helper, never "Unknown"', () => {
  const t = {id:'t1', checklist:[{id:'c1', text:'Ask the team who comes', done:true}], history:[
    {at:'2026-11-28T10:00:00Z', by:'human:Anna', text:'Created'},
    {at:'2026-11-28T10:01:00Z', by:'agent:demo-helper', text:'Working on it.', chat_message:true},
    {at:'2026-11-28T10:02:00Z', by:'agent:unknown', text:'Check c1 done'}]};
  const line = c => { const x = run(c, 'conversationList(t)', {t}).find(x => x.entry?.text === 'Check c1 done'); return text(run(c, 'convEntry(t, x)', {t, x})); };
  const running = ctxWith(); running.state.runs = {t1:{running:true, claim:{agent:'claude', label:'Claude'}}};
  assert.match(line(running), /^Claude · Finished a task: Ask the team who comes/);
  assert.match(line(ctxWith()), /^demo-helper · Finished a task: Ask the team who comes/);   // no run: the last named helper, as written (ORCH-4159)
  t.history[1].by = 'human:Anna';
  assert.match(line(ctxWith()), /^Helper · Finished a task: Ask the team who comes/);
  assert.equal(run(ctxWith(), 'ticketActor("agent:unknown")'), 'Helper');
  // the Files tab's "Added by" names the helper the same way
  t.history.push({at:'2026-11-28T10:03:00Z', by:'agent:unknown', text:'Added file out.md'}, {at:'2026-11-28T10:04:00Z', by:'agent:demo-helper', text:'Done.', chat_message:true});
  assert.equal(run(ctxWith(), 'fileOrigin(t, f).who', {t, f:{name:'out.md', kind:'artifacts', role:'Result'}}), 'demo-helper');
  assert.equal(run(ctxWith(), 'ticketActor("agent:claude")'), 'Claude');
});

test('chat "Added N files" counts a web page folder as one site, like the Files tab (ORCH-4054)', () => {
  const c = context();
  c.window.FileViewer = {kindOf:n => /\.html$/.test(n) ? 'page' : 'picture'};
  c.ticketFileRow = (t, kind, file) => ({tag:'row', attrs:{}, children:[file.name]});
  const files = ['drafts/index.html', ...Array.from({length:9}, (_, i) => 'drafts/p' + i + '-390.png'), 'notes.md'].map(name => ({kind:'artifacts', file:{name}}));
  const card = run(c, 'convEntry(t, x)', {t:{id:'t'}, x:{kind:'files', at:1, files}});
  assert.match(text(card), /Added 2 files/);  // 11 files: one site + notes.md, as the Files tab lists them
});

// ORCH-5126: a task handed to another workspace and what came back are part of the ticket's conversation.
const PEER_BY = 'agent:relay from ws_97mm7ei8zm';
const handed = (extra = []) => ({id:'t_ho', created_at:T0, history:[{at:T0, by:'human:pat', text:'Created'},
  {at:'2026-11-17T08:01:00Z', by:'agent:claude', via:'relay', text:'Handed to Fernscout'},
  {at:'2026-11-17T08:05:00Z', by:PEER_BY, via:'relay', text:'File from Fernscout: result.md - Result file of: Make the plant list (on this ticket as result.md) (landed here: answer to your message)'},
  {at:'2026-11-17T08:05:01Z', by:'agent:orch', text:'Attached result.md'},
  {at:'2026-11-17T08:05:02Z', by:PEER_BY, via:'relay', text:'Message from Fernscout: Finished: Make the plant list Fernscout finished 1 task. (landed here: answer to your message)'},
  ...extra]});
test('ORCH-5126: the hand-over, the other workspace\'s words and its file are in the conversation, in plain words', () => {
  const c = context();
  const t = handed(), files = [{name:'result.md', mtime:'2026-11-17T08:05:01Z'}];
  const r = entries(c, t, files);
  assert.deepEqual([...r.entries.map(x => x.kind)], ['peer', 'peer', 'event', 'event'], 'newest first: their words, their file, the hand-over, Created');
  const [said, file, hand] = r.entries;
  assert.equal(said.peer.who, 'Fernscout');
  assert.equal(said.peer.words, 'Finished: Make the plant list Fernscout finished 1 task.', 'where it landed is not part of what they said');
  assert.equal(file.peer.file.name, 'result.md');
  assert.equal(file.peer.words, 'Result file of: Make the plant list');
  assert.equal(r.entries.filter(x => x.kind === 'files').length, 0, 'their file is not also a file the helper added');
  const shown = text(run(c, 'convEntry(t, x)', {t, x:file}));
  assert.match(shown, /Fernscout/); assert.match(shown, /result\.md.*Open.*Download/, 'the file row of the Files tab: open or save it here'); assert.doesNotMatch(shown, /landed here|File from/);
  assert.match(text(run(c, 'convEntry(t, x)', {t, x:said})), /FernscoutWorkspace.*Finished: Make the plant list/);
  assert.match(text(run(c, 'convEntry(t, x)', {t, x:hand})), /handed a task to Fernscout/);
  assert.match(run(c, 'convLine(t, x)', {t, x:file}), /^Fernscout sent result\.md: Result file of/);
  assert.match(run(c, 'convLine(t, x)', {t, x:said}), /^Fernscout: Finished: Make the plant list/);
});
test('ORCH-5126: a file kept under another name is found by that name; one that is not on the ticket is named', () => {
  const c = context();
  const t = handed([{at:'2026-11-17T09:00:00Z', by:PEER_BY, via:'relay', text:'File from Fernscout: result.md - Second round (on this ticket as result (2).md) (landed here: answer to your message)'},
    {at:'2026-11-17T10:00:00Z', by:PEER_BY, via:'relay', text:'File from Fernscout: big-old.zip - All of it (the file is not on this ticket: orch relay download m_abc) (landed here: it names this ticket)'}]);
  const r = entries(c, t, [{name:'result.md'}, {name:'result (2).md'}]);
  const [off, second] = r.entries;
  assert.equal(second.peer.file.name, 'result (2).md'); assert.equal(second.peer.words, 'Second round');
  assert.equal(off.peer.file, null); assert.equal(off.peer.name, 'big-old.zip');
  assert.match(text(run(c, 'convEntry(t, x)', {t, x:off})), /Sent a file: big-old\.zip/);
  assert.equal(r.entries.filter(x => x.kind === 'files').length, 0);
});
test('ORCH-5126: a sent name alone never picks a file of the ticket', () => {
  const c = context();
  const t = {id:'t', created_at:T0, history:[{at:T0, by:PEER_BY, via:'relay', text:'File from Fernscout: contract.pdf - see it (landed here: it names this ticket)'}]};
  const [said] = entries(c, t, [{name:'contract.pdf'}]).entries.filter(x => x.kind === 'peer');
  assert.equal(said.peer.file, null, 'our own contract.pdf is not shown as theirs');
});
test('ORCH-5126: only a line core wrote for another workspace reads as its message', () => {
  const c = context();
  const t = {id:'t', created_at:T0, history:[{at:T0, by:'agent:claude', text:'Message from Fernscout: do it'}, {at:T0, by:'agent:claude', text:'Handed to Fernscout'}]};
  assert.deepEqual(kinds(entries(c, t)), [], 'a helper\'s own line with these words is no message from outside, and no hand-over without the relay');
});
