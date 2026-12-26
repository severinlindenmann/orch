const kitState = require('./kit_state.js');
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(require('node:path').join(__dirname, '../src/orch_dashboard/web/pages/ticket.js'), 'utf8');
const startSource = fs.readFileSync(require('node:path').join(__dirname, '../src/orch_dashboard/web/pages/start.js'), 'utf8');  // the one Start button (ORCH-475)
const helpers = require('../src/orch_dashboard/web/helpers.js');
function context(extra = {}) {
  const ctx = {array:v => Array.isArray(v) ? v : [], h:(tag, attrs, ...children) => ({tag, attrs, children}), iconEl:name => name, window:{UI:{...kitState}, DashHelpers:helpers, orch:{toast(){}}}, snapshot:false, changeError:r => r.text, actRetry:(op, args) => ctx.act(op, args()), ...extra};
  vm.createContext(ctx);
  vm.runInContext(source.slice(source.indexOf('// These three icons'), source.indexOf('// Ticket page:')), ctx);
  vm.runInContext(source.slice(source.indexOf('// Ticket-only controls'), source.indexOf('function detail(t)')), ctx);
  return ctx;
}
test('history defaults hide technical steps and combine actor filters', () => {
  const c = context();
  const history = [{by:'human:Pat', text:'Created'}, {by:'agent:Claude', text:'Drafted the plan'}, {by:'agent:Claude', kind:'claimed', text:'Claimed'}, {by:'system', text:'Status open -> active'}, {by:'human:Pat', text:'Edited title'}, {by:'system', text:'Status review -> done'}];
  assert.equal(c.ticketHistoryEntries({history}).length, 4);
  assert.equal(c.ticketHistoryEntries({history}, 'People').length, 2);
  assert.equal(c.ticketHistoryEntries({history}, 'Helper').length, 1);
  assert.equal(c.ticketHistoryEntries({history}, 'Helper', true).length, 2);
  assert.equal(c.ticketHistoryWho({by:'agent:Claude'}), 'Helper', 'a person reads "Helper", never "Agent"');
  for (const kind of ['answer', 'review-verdict', 'created', 'done']) assert.equal(c.ticketHistoryIsTechnical({kind}), false);
  for (const kind of ['released', 'run', 'session', 'evidence-added']) assert.equal(c.ticketHistoryIsTechnical({kind}), true);
});
test('warmth and phone are feature detected', () => {
  const c = context();
  assert.equal(c.ticketWarmth({}, {}, {}), null);
  assert.equal(c.ticketWarmth({}, {}, {seconds_left:'60'}), null);
  assert.match(JSON.stringify(c.ticketWarmth({}, {}, {seconds_left:3120})), /52 min/);
  assert.match(JSON.stringify(c.ticketWarmth({warmth:{seconds_left:-3}}, {}, {})), /0 min/);
  assert.equal(c.ticketPhone({}), null);
  assert.match(JSON.stringify(c.ticketPhone({sent_to_phone:true})), /Also sent to your phone/);
  assert.match(JSON.stringify(c.ticketPhone({delivered:true})), /Delivered to your phone/);
});
test('empty change notes send nothing; one call sends the note and the status', async () => {
  const calls = [], c = context({act:async (op, args) => { calls.push([op, args]); return {ok:true}; }, ticketOf:() => ({revision:3})});
  assert.equal(await c.ticketSendChanges({id:'t_one'}, '  '), false);
  assert.equal(calls.length, 0);
  assert.equal(await c.ticketSendChanges({id:'t_one'}, 'Fix the date'), true);
  assert.equal(JSON.stringify(calls), JSON.stringify([['ticket.changes', {ticket:'t_one', text:'Fix the date'}]])); // no separate patch to Working
});
test('classic script loads before state and snapshot detail stays read-only inside its wrapper', () => {
  const h = (tag, attrs = {}, ...children) => ({tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false)});
  const ctx = {window:{UI:{...kitState}, DashHelpers:helpers}, document:{addEventListener(){}}, addEventListener(){}, h,
    array:v => Array.isArray(v) ? v : [], iconEl:n => n, clean:v => String(v ?? ''), name:v => String(v || '').replace(/^(human|agent):/, ''),
    el:(tag, cls, text) => h(tag, {className:cls}, text), fragment:(...children) => h('fragment', {}, children),
    card:(key, title, suffix, children) => h('section', {'data-key':key}, title, suffix, children), emptyRow:text => h('p', {}, text),
    questions:t => (t.questions || []).filter(q => q.answer == null), capitalise:v => v, date:() => '', dueText:() => '', time:() => '', ticketTabs:new Map(), addons:() => [], tickets:() => [], ticketOf:() => null,
    statusChip:() => h('span', {}, 'Done'), chip:text => h('span', {}, text), href:id => '#ticket/' + id,
    fetch:() => { throw Error('snapshot fetched'); }};
  vm.createContext(ctx); vm.runInContext(source, ctx); vm.runInContext(startSource, ctx); // No state or snapshot at script load.
  ctx.snapshot = true; ctx.state = {};
  for (const status of ['open', 'active', 'waiting', 'review', 'done']) {
    const tree = ctx.detail({id:'t_test', title:'Test', status, questions:[{id:'q1', text:'Choose?', options:['Yes']}]});
    assert.equal(tree.tag, 'fragment');
    assert.equal(tree.children[0].attrs.className, 'ticket-page');
    const walk = n => { if (!n || typeof n !== 'object') return; assert.notEqual(n.tag, 'button'); for (const child of n.children || []) walk(child); };
    walk(tree);
  }
  const waiting = ctx.detail({id:'t_test', title:'Test', status:'done', bring_back:{state:'waiting', reason:'Your files changed', tip:'a'.repeat(40), control_paths:2}});
  assert.match(JSON.stringify(waiting), /Changes to add/);
  assert.match(JSON.stringify(waiting), /Your files changed/);
  assert.doesNotMatch(JSON.stringify(waiting), /Review and bring back/); // snapshots cannot approve
});
test('Review and bring back opens a dialog with the plain paths and sends the shown tip, count and hash', async () => {
  const calls = [], dialogs = [], toasts = [];
  const node = (tag, attrs = {}, ...children) => ({tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false), append(...kids) { this.children.push(...kids); }});
  const c = context({h:node, clean:v => String(v ?? ''), act:async (op, args) => { calls.push([op, args]); return {ok:true}; },
    dialog:title => { const value = {title, d:node('dialog'), actions:node('div')}; dialogs.push(value); return value; }});
  let opened = null, closed = null;
  c.window.orch.open = d => { opened = d; };
  c.window.orch.close = d => { closed = d; };
  c.window.orch.toast = text => toasts.push(text);
  const b = {state:'waiting', reason:'Needs review', reason_code:'controls', tip:'c'.repeat(40), control_paths:7, paths_hash:'abcdef12',
    commits:3, files:12, paths:[".claude/x 0 control paths. Approve? 'yes'", '.orch/a', '.orch/b', '.orch/c', '.orch/d']};
  const nodes = n => n && typeof n === 'object' ? [n, ...n.children.flatMap(nodes)] : [];
  const row = c.ticketBringBackRow({id:'t_abc123', bring_back:b});
  assert.doesNotMatch(JSON.stringify(row), /Ask your helper to update/);
  const button = nodes(row).find(n => n.tag === 'button' && n.children.includes('Apply changes'));
  button.onclick();
  assert.equal(dialogs.length, 1);
  const {d, actions} = dialogs[0];
  assert.equal(opened, d);
  const text = JSON.stringify(d);
  assert.match(text, /cccccccccccc/);
  assert.match(text, /It changes 7 files that control orch or git/);
  assert.match(text, /3 commits, 12 files change\./);  // how much the tip brings, not only its control paths
  const list = nodes(d).find(n => n.attrs['data-key'] === 'bring-back-paths');
  assert.deepEqual(nodes(list).filter(n => n.tag === 'code').map(n => n.children[0]), b.paths);
  assert.match(text, /and 2 more/);
  assert.equal(calls.length, 0, 'opening the dialog sends nothing');
  await nodes(actions).find(n => n.tag === 'button' && n.children.includes('Apply changes')).onclick();
  assert.equal(JSON.stringify(calls), JSON.stringify([['copies.approve', {ticket:'t_abc123', tip:b.tip, control_paths:7, paths_hash:'abcdef12'}]]));
  assert.equal(closed, d);
  assert.deepEqual(toasts, ['Review submitted']);
  // "your project changed in the same places": the person can ask the agent to update from here
  const update = c.ticketBringBackRow({id:'t_abc123', bring_back:{state:'waiting', reason:'x', reason_code:'update'}});
  await nodes(update).find(n => n.tag === 'button' && n.children.includes('Ask your helper to update')).onclick();
  assert.equal(JSON.stringify(calls.pop()), JSON.stringify(['copies.ask-update', {ticket:'t_abc123'}]));
  assert.equal(nodes(update).filter(n => n.tag === 'button' && n.children.includes('Apply changes')).length, 0);
  c.snapshot = true;
  assert.equal(nodes(c.ticketBringBackRow({id:'t_abc123', bring_back:b})).filter(n => n.tag === 'button').length, 0);
});
test('Send back on the ticket page opens the feedback box: words, screenshots, files and a voice note (ORCH-183, ORCH-422)', async () => {
  const acts = [];
  let opts = null;
  const node = (tag, attrs = {}, ...children) => ({tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false), append(...kids) { this.children.push(...kids); }, replaceChildren(...kids) { this.children = kids; }, addEventListener() {}, focus() {}, click() { this.onclick?.(); }});
  const composer = (box, o) => { opts = o; return {field:{focus() {}}, destroy() {}}; };
  const c = context({h:node, clean:v => String(v ?? ''), locks:new Set(), render() {}, moveTicket:() => Promise.resolve(), ticketOf:() => ({revision:1}),
    act:async (op, args) => { acts.push([op, args]); return op === 'ticket.attach' ? {ok:true, state:{attached:{saved:['shot (2).png', 'voice-note-0931.webm'], failed:[]}}} : {ok:true}; }});
  c.window.UI.composer = composer;
  const nodes = n => n && typeof n === 'object' ? [n, ...(n.children || []).flatMap(nodes)] : [];
  const editor = c.ticketChangesEditor({id:'t_abc123', status:'review'});
  nodes(editor).find(n => n.tag === 'button' && n.children.includes('Keep working')).onclick();
  assert.ok(opts, 'the shared feedback box opens');
  assert.equal(opts.sendLabel, 'Keep working');
  assert.equal(opts.voice, true, 'a Record button');
  assert.equal(opts.accept, '*', 'any type (ORCH-3941)');
  for (const kind of ['png', 'webm', 'm4a', 'ogg', 'md', 'html', 'zip']) assert.ok(!opts.refuse.includes(kind), kind);
  for (const kind of ['exe', 'docm', 'doc']) assert.ok(opts.refuse.includes(kind), kind);
  assert.equal(opts.maxBytes, 25 * 1024 * 1024, 'the same limit as every ticket file');
  assert.ok(nodes(editor).some(n => n.tag === 'p' && n.children.includes('What should change?')));
  // words only: one ticket.changes, nothing attached
  const plain = v => JSON.parse(JSON.stringify(v));
  assert.deepEqual(plain(await opts.onSend({text:'Use the new logo', files:[]})), {ok:true, text:''});
  assert.deepEqual(plain(acts), [['ticket.changes', {ticket:'t_abc123', text:'Use the new logo'}]]);
  // a screenshot and a voice note without words: on the ticket first, then sent back naming orch's own file names
  acts.length = 0;
  await opts.onSend({text:'', files:[{name:'shot.png', url:'data:image/png;base64,iVBO'}, {name:'voice-note-0931.webm', url:'data:audio/webm;base64,GkXf'}]});
  assert.equal(acts[0][0], 'ticket.attach');
  assert.deepEqual(plain(acts[0][1].files), [{name:'shot.png', data:'iVBO'}, {name:'voice-note-0931.webm', data:'GkXf'}]);
  assert.equal(acts[0][1].feedback, undefined, 'the ticket page keeps files where they always were (only Review answers use the feedback folder)');
  assert.equal(acts[1][0], 'ticket.changes');
  assert.match(acts[1][1].text, /I added 2 files to this ticket: shot \(2\)\.png, voice-note-0931\.webm\./);
  assert.match(acts[1][1].text, /voice note came without written words/);
  // a voice note with its words: no "without words" line
  acts.length = 0;
  await opts.onSend({text:'Voice note: make the button bigger', files:[{name:'voice-note-0931.webm', url:'data:audio/webm;base64,GkXf'}]});
  assert.doesNotMatch(acts[1][1].text, /without written words/);
  assert.match(acts[1][1].text, /^Voice note: make the button bigger/);
});
test('A refused file keeps the box open and nothing is sent back (ORCH-422)', async () => {
  const acts = [];
  let opts = null;
  const node = (tag, attrs = {}, ...children) => ({tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false), append(...kids) { this.children.push(...kids); }, replaceChildren(...kids) { this.children = kids; }, addEventListener() {}, focus() {}, click() { this.onclick?.(); }});
  const c = context({h:node, clean:v => String(v ?? ''), locks:new Set(), render() {}, moveTicket:() => Promise.resolve(), ticketOf:() => ({revision:1}),
    act:async (op, args) => { acts.push(op); return {ok:false, status:400, text:'x.pdf: only text files, pictures and voice recordings can be added.'}; }});
  c.window.UI.composer = (box, o) => { opts = o; return {field:{focus() {}}, destroy() {}}; };
  const nodes = n => n && typeof n === 'object' ? [n, ...(n.children || []).flatMap(nodes)] : [];
  const editor = c.ticketChangesEditor({id:'t_abc123', status:'review'});
  nodes(editor).find(n => n.tag === 'button' && n.children.includes('Keep working')).onclick();
  const r = await opts.onSend({text:'see file', files:[{name:'x.pdf', url:'data:application/pdf;base64,JVBE'}]});
  assert.equal(r.ok, false);
  assert.deepEqual(acts, ['ticket.attach'], 'not sent back when the files did not land');
});
test('Accept shows the reviewed tip and sends the full tip with the Done (B13g)', () => {
  const moves = [];
  const node = (tag, attrs = {}, ...children) => ({tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false), append(...kids) { this.children.push(...kids); }});
  const c = context({h:node, clean:v => String(v ?? ''), locks:new Set(), moveTicket:(...a) => { moves.push(a); return Promise.resolve(); }});
  const nodes = n => n && typeof n === 'object' ? [n, ...n.children.flatMap(nodes)] : [];
  const tip = '0123456789abcdef'.repeat(2) + '01234567';
  const editor = c.ticketChangesEditor({id:'t_abc123', status:'review', review_tip:tip});
  const text = JSON.stringify(editor);
  assert.match(text, /0123456789ab/);  // the short tip the person looks at
  assert.doesNotMatch(text, new RegExp(tip));
  nodes(editor).find(n => n.tag === 'button' && n.children.includes('Close it')).onclick();
  assert.equal(JSON.stringify(moves), JSON.stringify([['t_abc123', 'done', false, {review_tip:tip}]]));
  // No recorded tip, or something that is no tip: no line, and the Done carries nothing.
  for (const bad of [undefined, 'HEAD', 'A'.repeat(40), 'a'.repeat(39), '<b>' + 'a'.repeat(40)]) {
    moves.length = 0;
    const plain = c.ticketChangesEditor({id:'t_abc123', status:'review', review_tip:bad});
    assert.equal(nodes(plain).filter(n => n.attrs?.['data-key'] === 'ticket-review-tip').length, 0);
    nodes(plain).find(n => n.tag === 'button' && n.children.includes('Close it')).onclick();
    assert.equal(JSON.stringify(moves), JSON.stringify([['t_abc123', 'done', false, {}]]));
  }
});
test('a failed change request shows a plain error; snapshot never submits notes', async () => {
  const calls = [], c = context({act:async op => { calls.push(op); return {ok:false, text:'Failed'}; }});
  assert.equal(await c.ticketSendChanges({id:'t_test'}, 'Fix this'), false);
  assert.deepEqual(calls, ['ticket.changes']);
  c.snapshot = true;
  assert.equal(await c.ticketSendChanges({id:'t_test'}, 'Fix this'), false);
  assert.deepEqual(calls, ['ticket.changes']);
});

test('the review buttons show whenever the status is Review, an open question first', () => {
  const h = (tag, attrs = {}, ...children) => { const n = {tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false)}; n.append = (...c) => n.children.push(...c); n.dataset = {}; n.setAttribute = () => {}; n.addEventListener = () => {}; n.classList = {add(){}, remove(){}}; return n; };
  const ctx = {window:{UI:{...kitState}, DashHelpers:helpers, orch:{}}, document:{addEventListener(){}}, addEventListener(){}, h, locks:new Set(),
    array:v => Array.isArray(v) ? v : [], iconEl:n => n, clean:v => String(v ?? ''), name:v => String(v || '').replace(/^(human|agent):/, ''),
    el:(tag, cls, text) => h(tag, {className:cls}, text), fragment:(...children) => h('fragment', {}, children),
    card:(key, title, suffix, children) => h('section', {'data-key':key}, title, suffix, children), emptyRow:text => h('p', {}, text),
    questions:t => (t.questions || []).filter(q => q.answer == null), capitalise:v => v, date:() => '', dueText:() => '', time:() => '', ticketTabs:new Map(), addons:() => [], tickets:() => [], ticketOf:() => null,
    statusChip:() => h('span', {}, 'Ready for review'), chip:text => h('span', {}, text), href:id => '#ticket/' + id, MOVE_CHOICES:[], moveTicket(){}, button:label => h('button', {}, label), locksX:0, loadArtifacts(){}, ticketArtifactPreview:() => null, agentBar:() => null,
    surface:v => v, inlineField:() => null, ticketHistoryPanel:() => null, artifactsPanel:() => null, ticketParts:() => null, taskRows:() => null, addTaskRow:() => null, artifactCount:() => 0,
    linksCard:() => null, fieldSections:() => null, selectTicketTab(){}, ticketLinks:() => null, addonRows:() => null, ticketDoneLine:() => null, mountQuestion(){}, state:{runs:{}}, snapshot:false,
    repeatsAddon:() => null, fetch:() => new Promise(() => {})};
  vm.createContext(ctx); vm.runInContext(source, ctx); vm.runInContext(startSource, ctx);
  const text = JSON.stringify(ctx.detail({id:'t_test', title:'Test', status:'review', questions:[{id:'q1', text:'Which colour?', options:[]}]}));
  assert.match(text, /Close it/);
  assert.match(text, /Keep working/);
  assert.match(JSON.stringify(ctx.detail({id:'t_test', title:'Test', status:'review', questions:[]})), /Close it/);
  ctx.state.settings = {agents:[{name:'claude', label:'Claude', chosen:true}]};
  vm.runInContext("artifactData.set('t_test', {at:Date.now(), data:{files:[{name:'next-steps.html', size:24576, mtime:'2026-11-09T07:30:00Z'}]}})", ctx);
  const nodes = n => n && typeof n === 'object' ? [n, ...n.children.flatMap(nodes)] : [];
  const all = nodes(ctx.detail({id:'t_test', title:'Test', status:'review', questions:[]}));
  const review = all.find(n => /review-card/.test(n.attrs.className || ''));
  const reviewText = JSON.stringify(review);
  assert.match(reviewText, /Result/);
  assert.match(reviewText, /next-steps\.html/);
  assert.match(reviewText, /Close it/, 'ORCH-2140 W4: the verdict buttons sit under the result, in the one Result card');
  assert.doesNotMatch(JSON.stringify(all), /Technical details|Show technical/);
  // ORCH-1874: the step's copy is the result, but the file in the project was rewritten since: say so, with the current file
  vm.runInContext("artifactData.set('t_test', {at:Date.now(), data:{files:[]}})", ctx);
  const proof = changed => ({id:'t_test', title:'Test', status:'review', questions:[], checklist:[{id:'c1', text:'Write it', done:true,
    evidence:[{type:'file', ref:'.orch/tickets/t_test/evidence/welcome.md', source:'welcome.md', size:9, changed}]}]});
  const card = t => JSON.stringify(nodes(ctx.detail(t)).find(n => /review-card/.test(n.attrs.className || '')));
  assert.match(card(proof(true)), /welcome\.md/);
  assert.match(card(proof(true)), /Changed since this step\..*See the current file/);
  assert.doesNotMatch(card(proof(undefined)), /Changed since this step/);
});
test('Repeat (not Copy ticket) shows in the ticket menu only when the repeats add-on is on', () => {
  const h = (tag, attrs = {}, ...children) => { const n = {tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false)}; n.append = (...c) => n.children.push(...c); n.dataset = {}; n.setAttribute = () => {}; n.addEventListener = () => {}; n.classList = {add(){}, remove(){}}; return n; };
  const ctx = {window:{UI:{...kitState}, DashHelpers:helpers, orch:{}}, document:{addEventListener(){}}, addEventListener(){}, h, locks:new Set(),
    array:v => Array.isArray(v) ? v : [], iconEl:n => n, clean:v => String(v ?? ''), name:v => String(v || '').replace(/^(human|agent):/, ''),
    el:(tag, cls, text) => h(tag, {className:cls}, text), fragment:(...children) => h('fragment', {}, children),
    card:(key, title, suffix, children) => h('section', {'data-key':key}, title, suffix, children), emptyRow:text => h('p', {}, text),
    questions:t => (t.questions || []).filter(q => q.answer == null), capitalise:v => v, date:() => '', dueText:() => '', time:() => '', ticketTabs:new Map(), addons:() => [], tickets:() => [], ticketOf:() => null,
    statusChip:() => h('span', {}, 'Ready for review'), chip:text => h('span', {}, text), href:id => '#ticket/' + id, MOVE_CHOICES:[], moveTicket(){}, button:label => h('button', {}, label), locksX:0, loadArtifacts(){}, ticketArtifactPreview:() => null, agentBar:() => null,
    surface:v => v, inlineField:() => null, ticketHistoryPanel:() => null, artifactsPanel:() => null, ticketParts:() => null, taskRows:() => null, addTaskRow:() => null, artifactCount:() => 0,
    linksCard:() => null, fieldSections:() => null, selectTicketTab(){}, ticketLinks:() => null, addonRows:() => null, ticketDoneLine:() => null, mountQuestion(){}, state:{runs:{}}, snapshot:false,
    repeatsAddon:() => null, fetch:() => new Promise(() => {})};
  vm.createContext(ctx); vm.runInContext(source, ctx); vm.runInContext(startSource, ctx);
  const t = {id:'t_test', title:'Test', status:'open', questions:[]};
  assert.doesNotMatch(JSON.stringify(ctx.detail(t)), /Copy ticket|Repeat…/);
  ctx.repeatsAddon = () => 'automation';
  const on = JSON.stringify(ctx.detail(t));
  assert.doesNotMatch(on, /Copy ticket/);
  assert.match(on, /Repeat…/);
});

test('parts resolve parent fields, case-insensitive keys and legacy arrays once', () => {
  const p = {id:'t_parent', key:'PLAN-1', children:{total:2, closed:1, open:1}};
  const a = {id:'t_a', parent:p.id}, b = {id:'t_b', parent:'plan-1'};
  assert.deepEqual(helpers.childrenOf([p,a,b], p), [a,b]);
  assert.equal(helpers.parentOf([p,a,b], b), p);
  p.children = [a.id, b.id, p.id];
  assert.deepEqual(helpers.childrenOf([p,a,b,a], p), [a,b]);
  assert.equal(helpers.parentOf([p,{id:'t_a'}], {id:'t_a'}), p);
});
test('agent label uses adapter settings for missing and old claims', () => {
  const settings = {agents:[{name:'claude',label:'Claude',chosen:true}]};
  for (const claim of [undefined, {}, {agent:'claude'}, {label:'claude'}]) assert.equal(helpers.agentLabel(settings, claim), 'Claude');
  assert.equal(helpers.agentLabel(settings, {label:'Custom'}), 'Custom');
  assert.equal(helpers.agentLabel({agents:[{name:'custom',label:'Studio'}]}), 'Studio');
  assert.equal(helpers.agentLabel({}, {}), 'Helper');
  assert.equal(helpers.agentLabel(settings, {agent:'codex'}), 'Codex');
});
test('task outcomes and result cards use plain text without sizes', () => {
  const ev = {type:'file',ref:'seating-plan.md',text:'seating-plan.md · 109 B',by:'agent:claude'};
  assert.equal(helpers.outcome({done:true,evidence:[]}), 'Completed.');
  assert.equal(helpers.outcome({done:true,evidence:[ev]}), 'Seating plan');
  const c = context({clean:String, ticketActor:() => 'Claude', ticketPreviewTile:() => 'preview', ticketButton:l => l, previewFile(){}, snapshot:false, state:{}});
  vm.runInContext(source.slice(source.indexOf('const KIND_WORD'), source.indexOf('function artifactsPanel')), c);
  const card = c.ticketResultCard({id:'t_test'}, ev);
  const text = JSON.stringify(card);
  assert.match(text, /ticket-result/);
  assert.doesNotMatch(text, /109|Helper says|Completed/);
});

test('next question stays above every tab and is shown once, with no second Answer in the header (ORCH-2140 W3)', () => {
  const h = (tag, attrs = {}, ...kids) => ({tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false)});
  const t = {id:'t_parent', title:'Plan', status:'waiting', questions:[{id:'q1',text:'First?'},{id:'q2',text:'Second?'}]};
  const ctx = {repeatsAddon:() => null, window:{UI:{...kitState}, DashHelpers:helpers}, document:{addEventListener(){}}, addEventListener(){}, h,
    array:v => Array.isArray(v) ? v : [], iconEl:n => n, clean:v => String(v ?? ''), name:v => v || '',
    el:(tag, cls, text) => h(tag,{className:cls},text), fragment:(...kids) => h('fragment',{},kids),
    card:(key,title,suffix,kids) => h('section',{'data-key':key},title,suffix,kids), emptyRow:text => h('p',{},text),
    questions:t => t.questions || [], capitalise:v => v, date:() => '', dueText:() => '', time:() => '', ticketTabs:new Map(), addons:() => [], tickets:() => [t], ticketOf:() => t,
    statusChip:() => h('span',{},'Waiting'), chip:text => h('span',{},text), href:id => '#ticket/'+id, MOVE_CHOICES:[]};
  vm.createContext(ctx); vm.runInContext(source,ctx); vm.runInContext(startSource, ctx);
  ctx.snapshot=false; ctx.state={settings:{agents:[{name:'claude',label:'Claude',chosen:true}]}};
  vm.runInContext("loadArtifacts = () => {}; inlineField = (t,f) => t[f]; addTaskRow = () => null; agentBar = () => null;",ctx);
  const nodes = n => typeof n === 'object' && n ? [n,...n.children.flatMap(nodes)] : [];
  for (const tab of ['overview','tasks','questions','artifacts','history']) {
    ctx.ticketTabs.set(t.id,tab);
    const all = nodes(ctx.detail(t));
    assert.equal(all.filter(n => n.attrs.className === 'card next-step next-question').length,1);
    assert.equal(all.filter(n => n.attrs['data-question'] === 'q1').length,1);
    assert.equal(all.filter(n => n.attrs['data-key'] === 'parts').length,0, 'no Steps card without steps');
    assert.ok(!all.some(n => n.children.includes('No parent ticket')));
    assert.ok(all.some(n => n.attrs.id === 'ticket-tab-tasks'), 'Tasks tab');
    assert.ok(!all.some(n => n.tag === 'button' && n.children.includes('Answer')), 'answered in its card only');
  }
});

test('result preview tiles keep HTML static and bound text excerpts', async () => {
  const h = (tag, attrs = {}, ...children) => ({tag, attrs, children, append(...kids){this.children.push(...kids);}});
  const ctx = {h, window:{UI:{...kitState}, DashHelpers:helpers}, snapshot:false, route:() => ({kind:'home'}), render(){}, URL, TextDecoder, fetch:async () => new Response('line\n'.repeat(1000),{headers:{'Content-Type':'text/plain'}})};
  vm.createContext(ctx);
  vm.runInContext(source.slice(source.indexOf('const PREVIEW_EXT'),source.indexOf('function loadArtifacts')),ctx);
  vm.runInContext(source.slice(source.indexOf('const ticketPreviewText'),source.indexOf('function ticketResultCard')),ctx);
  const html = ctx.ticketPreviewTile({id:'t_test'},{name:'plan.html'});
  assert.doesNotMatch(JSON.stringify(html), /iframe|<html|src/);
  const text = ctx.ticketPreviewTile({id:'t_test'},{name:'plan.txt'});
  await new Promise(resolve => setTimeout(resolve,20));
  const pre = text.children.find(n => n.tag === 'pre');
  assert.ok(pre);
  assert.ok(pre.children[0].length <= 2048);
  assert.ok(pre.children[0].split('\n').length <= 8);
});

test('a listed file the server cannot find says it is missing in its preview tile', async () => {
  const h = (tag, attrs = {}, ...children) => ({tag, attrs, children, append(...kids){this.children.push(...kids);}});
  const ctx = {h, window:{UI:{...kitState}, DashHelpers:helpers}, snapshot:false, route:() => ({kind:'home'}), render(){}, URL, TextDecoder, fetch:async () => new Response('not found',{status:404})};
  vm.createContext(ctx);
  vm.runInContext(source.slice(source.indexOf('const PREVIEW_EXT'),source.indexOf('function loadArtifacts')),ctx);
  vm.runInContext(source.slice(source.indexOf('const ticketPreviewText'),source.indexOf('function ticketResultCard')),ctx);
  const tile = ctx.ticketPreviewTile({id:'t_test'},{name:'orders-5000.csv'},'evidence');
  await new Promise(resolve => setTimeout(resolve,20));
  assert.match(JSON.stringify(tile), /This file is missing/);
});

test('task proof chips: only plain evidence files and http(s) links get a chip, and the summary is the task line', () => {
  const h = (tag, attrs = {}, ...kids) => ({tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false)});
  const opened = [];
  const button = (text, cls, click) => ({tag:'button', text, cls, click});
  const c = context({h, button, snapshot:false, safeHref:u => u, array:v => Array.isArray(v) ? v : [], clean:String, previewFile:(...a) => opened.push(a), proofLabel:ev => ev.ref});
  vm.runInContext(source.slice(source.indexOf('const KIND_WORD'), source.indexOf('function ticketResultCard')), c);
  vm.runInContext(source.slice(source.indexOf('// A small chip per proof'), source.indexOf('function taskRows')), c);
  vm.runInContext('globalThis.evidenceFile = evidenceFile', c);
  const t = {id:'t_a'}, base = '.orch/tickets/t_a/evidence/';
  const hostile = ['../../t_b/artifacts/x.md', 'a/../../b', '/etc/passwd', 'a\\b.txt', 'a\0b', 'C:x.txt', 'a//b', './a.txt'];
  for (const name of hostile) assert.equal(c.evidenceFile(t, {type:'file', ref:base + name}), null, name);
  assert.equal(JSON.stringify(c.evidenceFile(t, {type:'file', ref:base + 'ok/plan.md', at:'x'})), JSON.stringify({name:'ok/plan.md', mtime:'x'}));
  assert.equal(JSON.stringify(c.evidenceFile(t, {type:'file', ref:base + 'ok/plan.md', at:'x', size:42})), JSON.stringify({name:'ok/plan.md', mtime:'x', size:42}));
  assert.equal(c.evidenceFile(t, {type:'file', ref:'.orch/tickets/t_b/evidence/x.md'}), null);
  const row = ev => JSON.stringify(c.taskProofChips(t, {evidence:[ev]}));
  assert.equal(row({type:'url', ref:'javascript:alert(1)'}), 'null');
  assert.equal(row({type:'url', ref:'data:text/html,x'}), 'null');
  assert.match(row({type:'url', ref:'HTTPS://example.com/x'}), /example\.com/);
  assert.equal(row({type:'file', ref:base + '../x'}), 'null');
  // a proof file chip is a real button: clicking it opens the file's preview (it was a dead onclick attribute)
  const chip = c.taskProofChips(t, {evidence:[{type:'file', ref:base + 'ok/plan.md', title:'Plan'}]}).children[0];
  assert.equal(typeof chip.click, 'function');
  assert.equal(chip.title, 'Open');
  chip.click();
  assert.deepEqual(opened, [['t_a', 'evidence', 'ok/plan.md']]);
  // the summary of the proof is the task line, even when a later proof has none
  const task = {done:true, evidence:[{type:'file', ref:base + 'a.md', summary:'Connected as Dev Team.'}, {type:'file', ref:base + 'b.png'}]};
  assert.equal(helpers.outcome(task), 'Connected as Dev Team.');
});

test('agent bar shows the hold reason as plain text and hides it when absent', () => {
  const c = context({state:{runs:{t1:{running:true, state:'alive', hold:"Waiting: clear the text in the agent's window.", claim:{agent:'claude', mode:'live'}}}, settings:null}, liveLinkFor:() => null, ticketWarmth:() => null, name:v => v, clean:v => String(v ?? '')});
  vm.runInContext(source.slice(source.indexOf('function agentBar(t)'), source.indexOf('const surface =')), c);
  const bar = JSON.stringify(c.agentBar({id:'t1', checklist:[{state:'doing', text:'Writing the plan'}]}));
  assert.match(bar, /Waiting: clear the text in the agent's window\./);
  assert.doesNotMatch(bar, /Writing the plan/);
  c.state.runs.t1.hold = undefined;
  const bare = JSON.stringify(c.agentBar({id:'t1', checklist:[{state:'doing', text:'Writing the plan'}]}));
  assert.match(bare, /Writing the plan/);
  assert.doesNotMatch(bare, /Waiting:/);
});

test('ORCH-2725: a task edit field takes the keyboard as it is drawn; a late timer never selects what was typed', () => {
  const t = {id:'t_test', checklist:[{id:'c1', text:'Order the tents', done:false}]};
  const timers = [], did = [];
  const box = {focus(){ did.push('focus'); }, select(){ did.push('select'); }};
  const document = {activeElement:null, drawn:true, querySelector(q){ return this.drawn && q === '[data-key="task-edit-t_test-c1"]' ? box : null; }, querySelectorAll:() => [], addEventListener(){}};
  const c = context({h:() => ({}), clean:String, state:{runs:{}}, locks:new Set(), ticketOf:() => t, render(){}, setTimeout:fn => { timers.push(fn); return 0; }, document});
  vm.runInContext(source.slice(source.indexOf('// A change request (origin'), source.indexOf('// "+ Add task"')), c);
  c.taskEditStart('t_test', 'c1', 'text');
  assert.deepEqual([did, timers.length], [['focus', 'select'], 0], 'selected in the step that draws it: no timer that can land after the first key');
  // the page that draws the field a moment later: the timer hands it the keyboard, unless the person is in it already
  did.length = 0; document.drawn = false;
  c.taskEditStart('t_test', 'c1', 'text');
  assert.deepEqual([did, timers.length], [[], 1]);
  document.drawn = true; document.activeElement = box;  // the person clicked into it and typed meanwhile
  timers.pop()();
  assert.deepEqual(did, [], 'what the person typed is not selected (their next key would replace it)');
  document.drawn = false; c.taskEditStart('t_test', 'c1', 'text');
  document.drawn = true; document.activeElement = null;
  timers.pop()();
  assert.deepEqual(did, ['focus', 'select']);
});

test('O-12 improved: a task is edited in place; what was typed survives render() until Enter, Esc or a click elsewhere', async () => {
  const calls = [], errors = [];
  const h = (tag, attrs = {}, ...kids) => ({tag, attrs, hidden:!!attrs.hidden, children:kids.flat(Infinity).filter(x => x != null && x !== false), listeners:{}, setAttribute(k,v){this.attrs[k]=v;}, addEventListener(type, fn){this.listeners[type] = fn;}, focus(){}, select(){}, contains(){return false;}});
  const t = {id:'t_test', checklist:[{id:'c1', text:'Try this', done:false}, {id:'c2', text:'Then that', done:false}]};
  const locks = new Set();
  let reply = {ok:true};
  const c = context({h, clean:String, ticketActor:() => '', taskProofChips:() => null, state:{runs:{}}, locks, ticketOf:() => t, render(){}, setTimeout:() => 0,
    document:{querySelector:() => null, querySelectorAll:() => [], addEventListener(){}}, act:async (op, args) => { calls.push([op, args]); return reply; }});
  c.window.orch.toast = (text, kind) => { if (kind === 'error') errors.push(text); };
  vm.runInContext(source.slice(source.indexOf('// A change request (origin'), source.indexOf('// "+ Add task"')), c);
  const nodes = n => n && typeof n === 'object' ? [n, ...n.children.flatMap(nodes)] : [];
  const draw = () => { const all = c.taskRows(t).flatMap(nodes); return {all, title:all.find(n => n.attrs['data-key'] === 'task-title-c1'), input:all.find(n => n.tag === 'input'), row:all.find(n => n.attrs['data-key'] === 'task-c1'), grip:all.find(n => n.attrs.className === 'menu-grip')}; };
  let ui = draw();
  assert.equal(ui.title.tag, 'button');
  assert.equal(ui.grip.attrs.draggable, 'true');
  assert.equal(ui.row.attrs.draggable, undefined, 'the words of a row can be marked');
  ui.title.onclick();
  ui = draw();
  assert.equal(ui.input.attrs['data-key'], 'task-edit-t_test-c1');
  assert.equal(ui.input.value, 'Try this');
  assert.equal(ui.grip.attrs.draggable, null, 'a row being edited is not dragged');
  ui.input.value = 'Try that'; ui.input.listeners.input(); ui.input.listeners.focusin();
  assert.ok(locks.has('task-edit-t_test-c1'), 'the field is not redrawn while it is used');
  ui = draw();  // the background refresh
  assert.equal(ui.input.value, 'Try that');
  // a save that fails keeps the field and what was typed
  reply = {ok:false, text:'Could not save'};
  ui.input.listeners.keydown({key:'Enter', preventDefault(){}});
  await new Promise(r => setImmediate(r));
  assert.deepEqual(errors, ['Could not save']);
  assert.equal(draw().input.value, 'Try that');
  // Enter saves
  reply = {ok:true};
  draw().input.listeners.keydown({key:'Enter', preventDefault(){}});
  await new Promise(r => setImmediate(r));
  assert.equal(JSON.stringify(calls.pop()), JSON.stringify(['check.edit', {ticket:'t_test', check:'c1', text:'Try that', was:'Try this'}]));
  assert.equal(draw().input, undefined);
  assert.ok(!locks.has('task-edit-t_test-c1'));
  calls.length = 0;
  // Esc goes back without saving
  draw().title.onclick(); ui = draw(); ui.input.value = 'Nope'; ui.input.listeners.input();
  ui.input.listeners.keydown({key:'Escape', preventDefault(){}, stopPropagation(){}});
  assert.equal(draw().input, undefined);
  assert.equal(calls.length, 0);
  // a click elsewhere saves what was typed
  draw().title.onclick(); ui = draw(); ui.input.value = 'Try it twice'; ui.input.listeners.input();
  ui.input.listeners.blur();
  await new Promise(r => setImmediate(r));
  assert.equal(calls.pop()[1].text, 'Try it twice');
  // a task removed while it was edited leaves no lock behind
  draw().title.onclick(); ui = draw(); ui.input.listeners.focusin();
  t.checklist = [{id:'c2', text:'Then that', done:false}];
  c.taskRows(t);
  assert.ok(!locks.has('task-edit-t_test-c1'));
});

test("O-12 improved: the quiet … holds Edit, Move up / down, Won't do (its reason asked in place) or Open again, and Remove", async () => {
  const calls = [];
  const h = (tag, attrs = {}, ...kids) => ({tag, attrs, hidden:!!attrs.hidden, children:kids.flat(Infinity).filter(x => x != null && x !== false), listeners:{}, setAttribute(k,v){this.attrs[k]=v;}, addEventListener(type, fn){this.listeners[type] = fn;}, focus(){}, select(){}, contains(){return false;}});
  const t = {id:'t_test', checklist:[{id:'c1', text:'First', done:true}, {id:'c2', text:'Second', done:false}, {id:'c3', text:'Skip this', wont_do:true, state:'doing', reason:'No longer needed'}]};
  const c = context({h, clean:String, ticketActor:() => '', taskProofChips:() => null, state:{runs:{}, tickets:[]}, fullTickets:new Map(), locks:new Set(), ticketOf:() => t, render(){}, setTimeout:() => 0,
    document:{querySelector:() => null, querySelectorAll:() => [], addEventListener(){}}, oneLine:(v, n) => String(v ?? '').slice(0, n), act:async (op, args) => { calls.push([op, args]); return {ok:true}; }});
  vm.runInContext(source.slice(source.indexOf('async function toggleTask'), source.indexOf('function localUrl')), c);
  vm.runInContext(source.slice(source.indexOf('// A change request (origin'), source.indexOf('// "+ Add task"')), c);
  const nodes = n => n && typeof n === 'object' ? [n, ...n.children.flatMap(nodes)] : [];
  const items = cid => c.taskRows(t).flatMap(nodes).filter(n => n.attrs.role === 'menuitem' && n.attrs['data-key'].endsWith(cid));
  const word = n => n.children.join('');
  assert.deepEqual(items('c2').map(word), ['Edit', 'Move up', 'Move down', "Won't do…", 'Remove'], 'a task in the middle');
  assert.deepEqual(items('c3').map(word), ['Edit', 'Move up', 'Open again', 'Remove'], 'the last one, left out');
  // Move up: the one above moves after this one
  await items('c2').find(n => word(n) === 'Move up').onclick({});
  assert.equal(JSON.stringify(calls.pop()), JSON.stringify(['check.move', {ticket:'t_test', check:'c1', after:'c2'}]));
  await items('c2').find(n => word(n) === 'Move down').onclick({});
  assert.equal(JSON.stringify(calls.pop()), JSON.stringify(['check.move', {ticket:'t_test', check:'c2', after:'c3'}]));
  // Won't do asks its reason in the row: Enter marks it
  items('c2').find(n => word(n) === "Won't do…").onclick({});
  const box = c.taskRows(t).flatMap(nodes).find(n => n.tag === 'input');
  assert.match(box.attrs.placeholder, /Why not\? \(optional\)/);
  assert.equal(box.attrs.maxlength, '200');
  box.value = 'Changed plans'; box.listeners.input();
  box.listeners.keydown({key:'Enter', preventDefault(){}});
  await new Promise(r => setImmediate(r));
  assert.equal(JSON.stringify(calls.pop()), JSON.stringify(['check.wont_do', {ticket:'t_test', check:'c2', reason:'Changed plans'}]));
  // ORCH-3942: a phone often has no Enter; the field's own Won't do button marks it, and its press keeps the keyboard
  items('c2').find(n => word(n) === "Won't do…").onclick({});
  const row = c.taskRows(t).flatMap(nodes), wont = row.find(n => n.tag === 'button' && n.attrs['data-key'] === 'task-edit-t_test-c2-wont');
  assert.ok(wont && wont.attrs.className === 'btn outline sm' && word(wont) === "Won't do");
  let kept = false; wont.listeners.mousedown({preventDefault(){ kept = true; }});
  assert.ok(kept, 'pressing the button does not take the keyboard from the field first');
  row.find(n => n.tag === 'input').listeners.blur({relatedTarget:{dataset:{key:'task-edit-t_test-c2-wont'}}});  // stays open
  await wont.onclick();
  assert.equal(JSON.stringify(calls.pop()), JSON.stringify(['check.wont_do', {ticket:'t_test', check:'c2', reason:''}]));
  // a left-out task: its reason shows plainly, Open again and the tick bring it back
  const all = c.taskRows(t).flatMap(nodes);
  assert.ok(all.some(n => n.tag === 'li' && n.attrs.className === 'task-row skipped'));
  assert.ok(all.some(n => /task-snippet/.test(n.attrs.className || '') && n.children.includes("Won't do: No longer needed")), 'the reason shows plainly, no disclosure');
  assert.doesNotMatch(JSON.stringify(all), /ticket-spinner|Not started yet|Working on this task/);
  await items('c3').find(n => word(n) === 'Open again').onclick({});
  assert.equal(JSON.stringify(calls.pop()), JSON.stringify(['check.reopen', {ticket:'t_test', check:'c3'}]));
  await all.find(n => n.attrs['data-key'] === 'task-check-c3').onclick();
  assert.equal(JSON.stringify(calls.pop()), JSON.stringify(['check.reopen', {ticket:'t_test', check:'c3'}]));
  await items('c2').find(n => word(n) === 'Remove').onclick({});
  assert.equal(JSON.stringify(calls.pop()), JSON.stringify(['check.remove', {ticket:'t_test', check:'c2'}]));
  // a drop at the top: one move per task above, nearest first, each after the dragged one
  t.checklist = [{id:'a'}, {id:'b'}, {id:'c'}, {id:'d'}];
  await c.taskPlaceBefore('t_test', 'c', 'a');
  assert.deepEqual(calls.splice(0).map(x => x[1].check + '>' + x[1].after), ['b>c', 'a>c']);
  await c.taskPlaceBefore('t_test', 'a', 'd');  // before d: after c
  assert.deepEqual(calls.splice(0).map(x => x[1].check + '>' + x[1].after), ['a>c']);
  await c.taskPlaceBefore('t_test', 'b', null);  // to the end
  assert.deepEqual(calls.splice(0).map(x => x[1].check + '>' + x[1].after), ['b>d']);
  // a read-only copy: no buttons, no menu, nothing to drag
  c.snapshot = true;
  const ro = c.taskRows(t).flatMap(nodes);
  assert.ok(!ro.some(n => n.tag === 'button' || n.tag === 'details' || n.attrs.draggable));
});


test('no "also changing this folder" line on the ticket page (ORCH-3046)', () => {
  assert.doesNotMatch(source, /sharedFolderLine|shared_folder|also changing this folder/);
});
test('a ticket with a copy shows the quiet "Works in a separate copy" line (the ticket has no local path)', () => {
  const h = (tag, attrs = {}, ...kids) => ({tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false)});
  const c = context({h, clean:v => String(v ?? '')});
  vm.runInContext(source.slice(source.indexOf('function copyLine(t)'), source.indexOf('const surface =')), c);
  const on = JSON.stringify(c.copyLine({work:{folders:[{branch:'orch/t_x', base:'abc', sub:'', host:'m'}]}}));
  assert.match(on, /Works in a separate copy of your project/);
  assert.match(on, /orch\/t_x/);
  assert.equal(c.copyLine({work:{folders:[]}}), null);
  assert.equal(c.copyLine({}), null);
});
test('plan-first waiting card answers and edits only unstarted steps', async () => {
  const h = (tag, attrs = {}, ...kids) => ({tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false)});
  const t = {id:'t_parent', title:'Plan', status:'waiting', questions:[{id:'q1',text:'First?'},{id:'q2',text:'Second?'}]};
  let scrolled = false, focused = false;
  const calls = [];
  const ctx = {locks:new Set(), render(){}, refresh(){}, act:async (op,args) => { calls.push([op,args]); return {ok:true}; }, repeatsAddon:() => null, window:{UI:{...kitState}, DashHelpers:helpers, orch:{toast(){}}}, document:{addEventListener(){}}, addEventListener(){}, h,
    array:v => Array.isArray(v) ? v : [], iconEl:n => n, clean:v => String(v ?? ''), name:v => v || '',
    el:(tag, cls, text) => h(tag,{className:cls},text), fragment:(...kids) => h('fragment',{},kids),
    card:(key,title,suffix,kids) => h('section',{'data-key':key},title,suffix,kids), emptyRow:text => h('p',{},text),
    questions:t => t.questions || [], capitalise:v => v, date:() => '', dueText:() => '', time:() => '', ticketTabs:new Map(), addons:() => [], tickets:() => [t], ticketOf:() => t,
    statusChip:() => h('span',{},'Waiting'), chip:text => h('span',{},text), href:id => '#ticket/'+id, MOVE_CHOICES:[],
    main:{querySelector:() => ({scrollIntoView(){scrolled=true;},classList:{add(){},remove(){}},querySelector:() => ({focus(){focused=true;}})})}};
  vm.createContext(ctx); vm.runInContext(source,ctx); vm.runInContext(startSource, ctx);
  ctx.snapshot=false; ctx.state={settings:{agents:[{name:'claude',label:'Claude',chosen:true}]}};
  vm.runInContext("loadArtifacts = () => {}; inlineField = (t,f) => t[f]; addTaskRow = () => null; agentBar = () => null;",ctx);
  const nodes = n => typeof n === 'object' && n ? [n,...n.children.flatMap(nodes)] : [];

  t.plan_first = true; t.questions[0].text = 'Plan ready: review these steps';
  const children = [
    {id:'a', parent:t.id, title:'First', status:'open', revision:1, done_when:'It works'},
    {id:'b', parent:t.id, title:'Second', status:'ready', revision:2},
    {id:'c', parent:t.id, title:'Running', status:'active'},
    {id:'d', parent:t.id, title:'Checked', status:'open', checklist:[{done:true}]},
    {id:'e', parent:t.id, title:'Finished', status:'done'},
    {id:'f', parent:t.id, title:'Removed', status:'dropped'}
  ];
  ctx.tickets = () => [t, ...children];
  const buttons = tree => nodes(tree).filter(n => n.tag === 'button');
  const find = (tree, label) => buttons(tree).find(n => n.children.includes(label));
  let tree = ctx.detail(t);
  assert.match(JSON.stringify(tree), /Waiting for you · work hasn't started/);
  assert.match(JSON.stringify(tree), /Done when It works/);
  const json = JSON.stringify(tree);
  assert.equal((json.match(/work hasn't started/g) || []).length, 1);  // the waiting state shows once
  assert.equal((json.match(/Needs you/g) || []).length, 1, 'the status word, once');
  assert.equal((json.match(/"First"/g) || []).length, 1);  // each step once
  assert.equal(nodes(tree).filter(n => n.tag === 'button' && n.children.includes('Answer')).length, 0);
  t.note = 'Build it';
  t.plan = {goal:'customers pay online', not_included:'refunds · subscriptions'};
  const withGoal = JSON.stringify(ctx.detail(t));
  assert.match(withGoal, /Goal: /); assert.match(withGoal, /customers pay online/); assert.match(withGoal, /Not included: /); assert.match(withGoal, /refunds · subscriptions/);
  assert.doesNotMatch(JSON.stringify(ctx.detail({...t, plan:undefined})), /Goal: /);
  delete t.note; delete t.plan;
  assert.ok(find(tree, 'Start work')); assert.ok(find(tree, 'Change sub-tickets'));
  assert.equal(find(tree, 'Rename'), undefined);
  find(tree, 'Change sub-tickets').onclick();
  tree = ctx.detail(t);
  assert.equal(buttons(tree).filter(n => n.children.includes('Rename')).length, 2);
  assert.equal(buttons(tree).filter(n => n.children.includes('Remove')).length, 2);
  assert.ok(find(tree, '+ Add a sub-ticket')); assert.ok(find(tree, 'Done editing'));
  await find(tree, 'Remove').onclick();
  assert.equal(JSON.stringify(calls.pop()), JSON.stringify(['ticket.patch', {ticket:'a', data:{status:'dropped'}, if_revision:1}]));
  find(tree, 'Done editing').onclick();
  assert.equal(find(ctx.detail(t), 'Rename'), undefined);
  await find(tree, 'Start work').onclick();
  assert.equal(JSON.stringify(calls.pop()), JSON.stringify(['answer', {ticket:t.id, question:'q1', digest:undefined, answer:'Start work'}]));
  for (const [plan, text, status] of [[false,'Plan ready','waiting'], [true,'Other question','waiting'], [true,'Plan ready','done']]) {
    t.plan_first = plan; t.questions[0].text = text; t.status = status;
    tree = ctx.detail(t);
    assert.equal(find(tree, 'Start work'), undefined);
    assert.equal(find(tree, 'Change sub-tickets'), undefined);
  }
});

test('plan step dialogs rename with a revision and add under the parent', async () => {
  const calls = [], dialogs = [];
  const node = (tag, attrs = {}, ...children) => ({tag, attrs, children, value:attrs.value || '',
    append(...kids) { this.children.push(...kids); }, focus() {}});
  const c = context({h:node, act:async (op,args) => { calls.push([op,args]); return {ok:true}; }, tickets:() => [],
    dialog:() => { const value = {d:node('dialog'), actions:node('div')}; dialogs.push(value); return value; }});
  c.window.orch.open = () => {};
  c.window.orch.close = () => {};
  c.ticketRenameStep({id:'child', title:'Before', revision:7});
  let {d, actions} = dialogs.pop();
  d.children[0].value = 'After';
  await actions.children[0].onclick();
  assert.equal(JSON.stringify(calls.pop()), JSON.stringify(['ticket.edit', {ticket:'child', title:'After', if_revision:7}]));
  c.ticketAddStep({id:'parent'});
  ({d, actions} = dialogs.pop());
  d.children[0].children[0].value = 'New step';
  await actions.children[0].onclick();
  assert.equal(JSON.stringify(calls.pop()), JSON.stringify(['ticket.new', {title:'New step', parent:'parent'}]));
});

test('ORCH-156: Add a ticket can move in a ticket that already exists; never itself, a ticket above it, a closed one or one already in it', async () => {
  const calls = [], dialogs = [];
  const node = (tag, attrs = {}, ...children) => ({tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false), value:attrs.value || '', hidden:false,
    append(...kids) { this.children.push(...kids); }, focus() {}});
  const top = {id:'t_top', key:'WS-1', title:'Release', status:'open'};
  const epic = {id:'t_epic', key:'WS-2', title:'Ticket flow', status:'open', epic:true, parent:'t_top'};
  const lanes = {id:'t_lanes', key:'WS-3', title:'Board lanes', status:'active', revision:5};
  const done = {id:'t_done', key:'WS-4', title:'Old', status:'done'};
  const kid = {id:'t_kid', key:'WS-5', title:'Already in', status:'open', parent:'t_epic'};
  const c = context({h:node, clean:v => String(v ?? ''), tickets:() => [top, epic, lanes, done, kid], ticketOf:id => [top, epic, lanes, done, kid].find(x => x.id === id), act:async (op, args) => { calls.push([op, args]); return {ok:true}; },
    dialog:() => { const value = {d:node('dialog'), actions:node('div')}; dialogs.push(value); return value; }});
  c.window.orch.open = () => {}; c.window.orch.close = () => {};
  c.ticketAddStep(epic);
  const {d, actions} = dialogs.pop(), [input, pick] = d.children[0].children;
  assert.equal(pick.tag, 'select');
  assert.deepEqual(pick.children.slice(1).map(o => o.attrs.value), ['t_lanes']);
  assert.equal(pick.children[1].children.join(''), 'WS-3 Board lanes');
  pick.value = 't_lanes'; pick.onchange();
  assert.equal(input.hidden, true);
  await actions.children[0].onclick();
  assert.equal(JSON.stringify(calls.pop()), JSON.stringify(['ticket.edit', {ticket:'t_lanes', parent:'t_epic', if_revision:5}]));
});
test('a parent lists its steps in creation order, whatever order the ticket list arrives in (every width)', () => {
  const parent = {id:'t_p', key:'WS-1', title:'Plan'};
  const mk = (id, key, title, status) => ({id, key, title, status, parent:'t_p', created_at:'2026-11-09T10:00:00Z'});
  const zebra = mk('t_z', 'WS-2', 'Zebra', 'done'), alpha = mk('t_a', 'WS-3', 'Alpha', 'active'), middle = mk('t_m', 'WS-4', 'Middle', 'open');
  const titles = list => helpers.childrenOf(list, parent).map(c => c.title).join(',');
  // the ticket list is sorted differently at different widths (by title, by status): the steps must not follow it
  for (const list of [[parent, alpha, zebra, middle], [parent, zebra, middle, alpha], [middle, alpha, parent, zebra]]) {
    assert.equal(titles(list), 'Zebra,Alpha,Middle');
  }
  const c = context({card:(key, title, suffix, kids) => ({kids}), emptyRow:x => x, statusChip:() => null, href:id => '#' + id, clean:v => String(v)});
  const shown = list => JSON.stringify(c.ticketParts(parent, helpers.childrenOf(list, parent)));
  const order = json => ['Zebra', 'Alpha', 'Middle'].map(w => json.indexOf(w));
  assert.deepEqual(order(shown([parent, alpha, zebra, middle])), order(shown([parent, middle, zebra, alpha])));
  const ordered = order(shown([parent, alpha, zebra, middle]));
  assert.ok(ordered[0] < ordered[1] && ordered[1] < ordered[2]);
});
test('ORCH-14: an epic lists its tickets under Parts, with Add a ticket', () => {
  const epic = {id:'t_e', key:'WS-9', title:'Dashboard fixes', epic:true};
  const kid = {id:'t_k', key:'WS-10', title:'Fix the header', status:'open', parent:'t_e', created_at:'2026-11-16T09:00:00Z'};
  const c = context({card:(key, title, suffix, kids) => ({title, kids}), emptyRow:x => x, statusChip:() => null, href:id => '#' + id, clean:v => String(v)});
  const shown = JSON.stringify(c.ticketParts(epic, [kid]));
  assert.match(shown, /Parts/); assert.match(shown, /\+ Add a ticket/); assert.doesNotMatch(shown, /"Sub-tickets"|Add a sub-ticket/);
  const plain = JSON.stringify(c.ticketParts({...epic, epic:undefined}, [kid]));
  assert.match(plain, /"Sub-tickets"/); assert.match(plain, /\+ Add a sub-ticket/);
});
test('the Accept button is keyed by the shown tip, so a refresh never keeps a stale handler (B13g)', () => {
  const node = (tag, attrs = {}, ...children) => ({tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false), append(...kids) { this.children.push(...kids); }});
  const c = context({h:node, clean:v => String(v ?? ''), locks:new Set(), moveTicket:() => Promise.resolve()});
  const nodes = n => n && typeof n === 'object' ? [n, ...n.children.flatMap(nodes)] : [];
  const key = tip => nodes(c.ticketChangesEditor({id:'t_abc123', status:'review', review_tip:tip})).find(n => n.tag === 'button' && n.children.includes('Close it')).attrs['data-key'];
  assert.notEqual(key(undefined), key('a'.repeat(40)));
  assert.notEqual(key('a'.repeat(40)), key('b'.repeat(40)));
});

test('a file is listed once per list, and Overview chips skip the file already in the review card', () => {
  const h = (tag, attrs = {}, ...kids) => ({tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false), append(...more){this.children.push(...more);},
    setAttribute(k, v){this.attrs[k] = v;}, addEventListener(){}, focus(){}, contains(){return false;}});
  const shot = {type:'file', ref:'.orch/tickets/t_dup/evidence/shot.pdf', title:'Shot', at:'2026-11-01T10:00:00Z'};
  const t = {id:'t_dup', title:'Dup', status:'review', checklist:[{id:'a', text:'One', done:true, evidence:[shot, {...shot}]}, {id:'b', text:'Two', done:true, evidence:[{...shot}]}]};
  const ctx = {repeatsAddon:() => null, window:{UI:{...kitState}, DashHelpers:helpers, orch:{toast(){}}}, document:{addEventListener(){}}, addEventListener(){}, h,
    array:v => Array.isArray(v) ? v : [], iconEl:n => n, clean:v => String(v ?? ''), name:v => v || '', route:() => ({kind:'ticket'}), render(){},
    el:(tag, cls, text) => h(tag,{className:cls},text), fragment:(...kids) => h('fragment',{},kids), button:(label, cls) => h('button',{className:cls},label),
    card:(key,title,suffix,kids) => h('section',{'data-key':key},title,suffix,kids), emptyRow:text => h('p',{},text),
    questions:() => [], capitalise:v => v, date:() => '', dueText:() => '', time:() => '', ticketTabs:new Map(), addons:() => [], tickets:() => [t], ticketOf:() => t,
    statusChip:() => h('span',{},'Review'), chip:text => h('span',{},text), href:id => '#ticket/'+id, MOVE_CHOICES:[], locks:new Set()};
  vm.createContext(ctx); vm.runInContext(source,ctx); vm.runInContext(startSource, ctx);
  ctx.snapshot=false; ctx.state={settings:{agents:[]}};
  vm.runInContext("loadArtifacts = () => {}; inlineField = (t,f) => t[f]; addTaskRow = () => null; agentBar = () => null;" +
    "artifactData.set('t_dup', {at:Date.now(), data:{files:[{name:'report.pdf', size:10}, {name:'report.pdf', size:10}, {name:'notes.pdf', size:5}]}});", ctx);
  const nodes = n => typeof n === 'object' && n ? [n,...n.children.flatMap(nodes)] : [];
  const tree = nodes(ctx.detail(t));
  assert.ok(!tree.some(n => n.attrs.className === 'ticket-file-chips'), 'no chip row: the Files tab lists files');
  assert.deepEqual(tree.filter(n => n.attrs.className === 'task-proofs row').map(n => n.children.length), [1, 1], 'one chip per file per task, one Tasks list');
  const filesTab = tree.find(n => n.attrs.id === 'ticket-panel-files');
  assert.equal(nodes(filesTab).filter(n => n.attrs.className === 'files-row').length, 3, 'report.pdf, notes.pdf and shot.pdf once each');
  assert.ok(tree.some(n => n.attrs.id === 'ticket-tab-files' && JSON.stringify(n).includes('"3"')));
});

test('a file that is both an artifact and a proof shows once in the Files tab and counts once', () => {
  const h = (tag, attrs = {}, ...kids) => ({tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false), append(...more){this.children.push(...more);}});
  const shot = {type:'file', ref:'.orch/tickets/t_both/evidence/shot.pdf', title:'Shot', at:'2026-11-01T10:00:00Z'};
  const t = {id:'t_both', title:'Both', status:'doing', checklist:[{id:'a', text:'One', done:true, evidence:[shot]}]};
  const ctx = {repeatsAddon:() => null, window:{UI:{...kitState}, DashHelpers:helpers, orch:{toast(){}}}, document:{addEventListener(){}}, addEventListener(){}, h, array:v => Array.isArray(v) ? v : []};
  vm.createContext(ctx); vm.runInContext(source, ctx); vm.runInContext(startSource, ctx);
  ctx.snapshot = false;
  vm.runInContext("artifactData.set('t_both', {at:Date.now(), data:{files:[{name:'shot.pdf', size:10}]}});", ctx);
  ctx.tt = t;
  assert.deepEqual(Array.from(vm.runInContext('[artifactEntries(tt).length, artifactCount(tt)]', ctx)), [1, 1]);
});
test('Results of a Done ticket shows the completion note, newest first, and nothing for other states', () => {
  const c = context({clean:v => String(v ?? ''), time:v => String(v).slice(11, 16), resultFiles:() => [], headerProof:() => null});
  const note = (at, summary, ref) => ({done:true, evidence:[{type:'note', at, summary, ref}]});
  const t = {id:'t_x', status:'done', checklist:[note('2026-11-13T12:26:00Z', 'The typo is fixed.', 'Page now says 9:00 - 13:00'), note('2026-11-13T12:20:00Z', 'Older note', 'x'), {done:true, evidence:[{type:'file', ref:'a.md'}]}]};
  const notes = c.completionNotes(t);
  assert.equal(notes[0].head, 'The typo is fixed.');
  assert.equal(notes[0].body, 'Page now says 9:00 - 13:00');
  const json = JSON.stringify(c.overviewResult(t));
  assert.match(json, /Completion note · 12:26/);
  assert.match(json, /2 notes/);
  assert.equal(c.completionNotes({...t, status:'review'}).length, 0);
  assert.equal(c.overviewResult({id:'t_x', status:'done', checklist:[]}), null);
});
test('the Changes to add card offers Review changes and Keep as is; a kept copy collapses to one quiet line', () => {
  const c = context({render:() => {}, clean:v => String(v ?? '')});
  const t = {id:'t_k1', bring_back:{state:'waiting', reason:'Needs review', tip:'d'.repeat(40)}};
  const nodes = n => n && typeof n === 'object' ? [n, ...(n.children || []).flatMap(nodes)] : [];
  const labels = r => nodes(r).filter(n => n.tag === 'button').map(n => n.children.join(''));
  assert.deepEqual(labels(c.ticketBringBackRow(t)), ['Apply changes', 'Review changes', 'Keep as is']);
  nodes(c.ticketBringBackRow(t)).find(n => n.tag === 'button' && n.children.includes('Keep as is')).onclick();
  const kept = c.ticketBringBackRow(t);
  assert.match(JSON.stringify(kept), /Changes kept in a copy/);
  assert.deepEqual(labels(kept), ['Apply changes']);
  // ORCH-1809: a copy with nothing in it is one quiet line, no Apply changes that could only be refused
  const empty = c.ticketBringBackRow({id:'t_k2', bring_back:{state:'waiting', empty:true, reason:'The copy has no changes to add. Nothing to apply.'}});
  assert.deepEqual(labels(empty), []);
  assert.match(JSON.stringify(empty), /no changes to add/);
  assert.doesNotMatch(JSON.stringify(empty), /Needs you/);
});
test('Watch live opens Focus on this ticket: the live-session add-on, drawn here, with no server of its own (ORCH-816)', () => {
  const rows = [{name:'factory', page:{path:'/'}}, {name:'focus', page:{path:'/', live_session:true}}];
  const c = context({addons:() => rows, state:{services:[{addon:'factory', running:true}]}, addonLabel:a => a.name, pageHash:(name, path) => '#addon/' + name + '/' + path});
  vm.runInContext(source.slice(source.indexOf('function liveLinkFor'), source.indexOf('function liveSessionStrip')), c);
  assert.equal(c.liveLinkFor({id:'t-42', ext:{focus:{page:'old/page'}}}).url, '#addon/focus/t/t-42', 'an old ext page is never used');
  assert.equal(c.liveLinkFor({ext:{}}).url, '#addon/focus//');
  rows.pop();
  assert.equal(c.liveLinkFor({id:'t-42'}), null, 'Focus is off: no Watch live');
});

test('Live session card: one Watch live on the page (the helper bar has it), the commands sit behind one small Copy command', () => {
  const rows = [{name:'focus', page:{path:'/', live_session:true}}];
  const c = context({addons:() => rows, state:{runs:{t1:{running:true, claim:{mode:'live'}}}, services:[{addon:'focus', running:true}]}, snapshot:false, button:() => ({tag:'button', attrs:{}, dataset:{}, children:[], append(...k) { this.children.push(...k); }}), addonLabel:a => a.name, pageHash:(name, path) => '#addon/' + name + '/' + path});
  vm.runInContext(source.slice(source.indexOf('function liveLinkFor'), source.indexOf('function agentBar(t)')), c);
  // report r-1116-1748: a working ticket showed Watch live twice (helper bar and this card), two filled buttons
  const working = JSON.stringify(c.liveSessionStrip({id:'t1', key:'DEMO-1', status:'active'}));
  assert.doesNotMatch(working, /Watch live/, 'the helper bar already shows Watch live');
  assert.match(working, /Copy command/);
  assert.doesNotMatch(working, /"Copy"/);
  // the bar shows no Watch live (ticket already in Review): the card keeps it, so it is never lost
  const review = JSON.stringify(c.liveSessionStrip({id:'t1', key:'DEMO-1', status:'review'}));
  assert.match(review, /live-open[\s\S]*Watch live/);
  assert.match(review, /#addon\/focus\/t\/t1/);
});
test('Looks good says when part of Done when has no task; nothing when all is covered', () => {
  const node = (tag, attrs = {}, ...children) => ({tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false), append(...kids) { this.children.push(...kids); }});
  const c = context({h:node, clean:v => String(v ?? ''), locks:new Set(), moveTicket:() => Promise.resolve()});
  const say = n => !n ? '' : typeof n === 'string' ? n : n.children.map(say).join('');
  assert.match(say(c.ticketChangesEditor({id:'t_abc123', status:'review', proof:{uncovered:['a', 'b']}})), /2 parts of “Done when” have no task/);
  assert.match(say(c.ticketChangesEditor({id:'t_abc123', status:'review', proof:{uncovered:['a']}})), /1 part of “Done when” has no task/);
  assert.doesNotMatch(say(c.ticketChangesEditor({id:'t_abc123', status:'review', proof:{uncovered:[]}})), /Done when/);
});
test('the ticket keeps saying that the plan was asked for first (ORCH-248)', () => {
  const c = context();
  const say = n => !n ? '' : typeof n === 'string' ? n : n.children.map(say).join('');
  assert.equal(c.ticketPlanFirstLine({id:'t_1', status:'active'}, false), null);
  assert.equal(c.ticketPlanFirstLine({id:'t_1', status:'active', plan_first:true}, true), null, 'the plan card already says it');
  assert.equal(c.ticketPlanFirstLine({id:'t_1', status:'done', plan_first:true}, false), null);
  assert.match(say(c.ticketPlanFirstLine({id:'t_1', status:'active', plan_first:true, questions:[]}, false)), /asked to see the plan first.*waits for your OK/);
  assert.match(say(c.ticketPlanFirstLine({id:'t_1', status:'active', plan_first:true, questions:[{text:'Plan ready: steps', answer:'Yes'}]}, false)), /You said yes to it/);
});
test('a sent-back ticket says it was sent back, not "Not started" (ORCH-460)', () => {
  const start = source.indexOf('function ticketPaused'), end = source.indexOf('\nconst taskTitle', start);
  const ctx = {questions:() => [], time:x => x, clean:x => x, array:v => Array.isArray(v) ? v : [], window:{UI:{ticketState:() => ({pill:'todo', word:'To do'})}, DashHelpers:helpers}};
  vm.createContext(ctx); vm.runInContext(source.slice(start, end), ctx);
  const asked = {status:'ready', checklist:[{id:'c1', text:'Add shipping', origin:'change_request', done:false}], history:[]};
  assert.match(ctx.ticketStripModel(asked, null, true).sentence, /^Sent back\./);
  assert.match(ctx.ticketStripModel({...asked, checklist:[]}, null, true).sentence, /^Not started\./);
});

test('ORCH-4802: the warnings are handed out of the pinned bar, and the bar has an edge', () => {
  assert.match(source, /ticketChangesEditor\(t, notes\)/);
  assert.match(fs.readFileSync(require('node:path').join(__dirname, '../../../workspace/src/orch_ui/static/components.css'), 'utf8'), /\.card-pinned-actions\{[^}]*box-shadow:0 -1px 0/);
});

test("ORCH-5663: a task with a link keeps its strike-through (won't do) and its spinner (helper on it); the Edit task button has neither", () => {
  const h = (tag, attrs = {}, ...kids) => ({tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false)});
  const t = {id:'t_test', status:'active', checklist:[
    {id:'c1', text:'Read https://example.org/a first', wont_do:true, reason:'No longer needed'},
    {id:'c2', text:'Check https://example.org/b', state:'doing'},
    {id:'c3', text:'No address here', wont_do:true},
    {id:'c4', text:'Plain and running', state:'doing'}]};
  const c = context({h, clean:String, ticketActor:() => '', taskProofChips:() => null, state:{runs:{t_test:{running:true}}, settings:null}, locks:new Set(), ticketOf:() => t, render(){}, setTimeout:() => 0,
    document:{querySelector:() => null, querySelectorAll:() => [], addEventListener(){}}});
  c.window.FileViewer = {linkText:words => h('frag', {}, words)};
  vm.runInContext(source.slice(source.indexOf('// A change request (origin'), source.indexOf('// "+ Add task"')), c);
  const nodes = n => n && typeof n === 'object' ? [n, ...n.children.flatMap(nodes)] : [];
  const text = n => typeof n === 'string' ? n : n.children.map(text).join('');
  const spins = n => nodes(n).filter(x => x.attrs.className === 'ticket-spinner').length;
  const row = cid => { const all = nodes(c.taskRows(t).find(li => li.attrs['data-key'] === 'task-' + cid)); return {words:all.find(n => n.tag === 'p' && /^task-title/.test(n.attrs.className)), btn:all.find(n => n.attrs['data-key'] === 'task-title-' + cid)}; };
  const wont = row('c1');
  assert.equal(wont.words.attrs.className, 'task-title task-wont', 'the words with the link are struck through');
  assert.equal(text(wont.words), 'Read https://example.org/a first');
  assert.equal(wont.btn.attrs.className, 'task-title task-title-btn', 'the button is not');
  assert.equal(text(wont.btn), 'Edit task');
  const running = row('c2');
  assert.equal(spins(running.words), 1, 'the helper is on it: the spinner stays before the words');
  assert.equal(running.words.attrs.className, 'task-title');
  assert.equal(text(running.btn), 'Edit task');
  assert.equal(spins(running.btn), 0);
  // a task without an address is as before: the title itself is the button
  assert.equal(row('c3').words, undefined);
  assert.equal(row('c3').btn.attrs.className, 'task-title task-title-btn task-wont');
  assert.equal(text(row('c4').btn), 'Plain and running');
  assert.equal(spins(row('c4').btn), 1);
});
test('a started ticket that waits on another one says it waits in line, not when the other is in Review (ORCH-5430)', () => {
  const start = source.indexOf('function ticketStripModel'), end = source.indexOf('\nconst taskTitle', start);
  const ctx = {questions:() => [], tickets:() => [], ticketsAndDropped:() => [], time:x => x, localStamp:x => x, clean:x => x, array:v => Array.isArray(v) ? v : [], state:{start_line:null},
    window:{UI:{ticketState:() => ({pill:'waiting', word:'Waiting'})}, DashHelpers:helpers}};
  vm.createContext(ctx); vm.runInContext(source.slice(start, end), ctx);
  const t = {id:'t_b', status:'waiting', waiting_on:{kind:'ticket', ref:'ORCH-3', on:'review'}}, say = x => ctx.ticketStripModel(x, null, false).sentence;
  assert.equal(say(t), 'Starts when ORCH-3 is in Review.');
  ctx.state.start_line = {waiting:['t_other'], why:null};
  assert.equal(say(t), 'Starts when ORCH-3 is in Review.');
  ctx.state.start_line = {waiting:['t_other', 't_b'], why:null};
  assert.equal(say(t), 'Waits in line for a free helper place.');
  assert.doesNotMatch(say({...t, waiting_on:{kind:'external', ref:'sign-in', start:true}}), /Waits in line/, 'a start held for its own reason keeps that reason');
});
