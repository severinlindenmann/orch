'use strict';
// Owner feedback 14 Nov (sweep d-home-answer, fb23): an answered question leaves at once with a toast "Answered · Undo"
// (the answer is sent after the Undo window), the badge counts down, and "What changed" replaces the Notes page.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const read = f => fs.readFileSync(path.join(WEB, f), 'utf8');
const helpers = require(path.join(WEB, 'helpers.js'));
const kit = {}; vm.runInContext(fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/date.js'), 'utf8'), vm.createContext({window:kit}));
const h = (tag, attrs = {}, ...children) => { const n = {tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false), dataset:{}, classList:{add(){}, remove(){}}}; n.append = (...c) => n.children.push(...c); n.setAttribute = (k, v) => { n.attrs[k] = v; }; n.addEventListener = () => {}; return n; };
const nodes = n => n && typeof n === 'object' ? [n, ...(n.children || []).flatMap(nodes)] : [];
const text = n => !n ? '' : typeof n === 'string' ? n : (n.children || []).map(text).join('');
function ctx(extra = {}) {
  const toasts = [], acts = [];
  const c = {h, window:{DashHelpers:helpers, UI:kit.UI, orch:{toast:(...a) => toasts.push(a)}}, document:{addEventListener(){}, getElementById:() => null}, addEventListener(){}, array:v => Array.isArray(v) ? v : [], iconEl:n => n, clean:String,
    name:v => String(v || '').replace(/^(human|agent):/, ''), capitalise:v => v, snapshot:false, locks:new Set(), localStorage:{getItem:() => null, setItem(){}}, state:{settings:{}, runs:{}, services:[]}, setTimeout, clearTimeout,
    el:(tag, cls, t) => h(tag, {className:cls}, t), fragment:(...k) => h('fragment', {}, k), card:(key, title, suffix, kids) => h('section', {'data-key':key, className:'card'}, title, suffix, kids), emptyRow:t => h('p', {}, t),
    button:(label, cls, fn) => { const b = h('button', {className:'btn ' + cls}, label); b.onclick = fn; return b; }, heading:(t, s) => h('header', {}, t, s), href:id => '#ticket/' + id, render(){}, time:v => kit.UI.stamp(v), parse:v => new Date(v), now:() => new Date('2026-11-14T12:00:00Z'), today:() => '2026-11-14',
    act:async (op, args) => { acts.push([op, args]); return {ok:true}; },
    startDirect:async args => { acts.push(['run.start', args]); return {ok:true}; },  // pages/start.js is not loaded here: a start outside the Start button
    ...extra};
  c.toasts = toasts; c.acts = acts;
  vm.createContext(c); vm.runInContext(read('pages/ticket.js'), c); vm.runInContext(read('pages/home.js'), c);
  vm.runInContext(read('pages/tickets.js').match(/function isStuck\(t\) \{[\s\S]*?\n\}/)[0], c); return c;
}
const done = (id, title, at, note, by = 'agent:claude') => ({id, title, status:'done', done_at:at, history:[{at, by, text:'Status review -> done'}],
  checklist:[{id:'c1', text:'Do it', done:true, evidence:[{type:'note', summary:note, text:'', at}]}]});
test('the Notes page is gone: old note links land on Home', () => {
  const app = read('app.js');
  assert.doesNotMatch(app, /notesPage|notePage/);
  assert.ok(!fs.existsSync(path.join(WEB, 'pages/notes.js')));
  assert.doesNotMatch(read('index.html'), /notes\.(js|css)/);
});

test('"What changed" shows at most about 3 plain lines per ticket, never commit ids, file or test names (ORCH-407)', () => {
  const c = ctx({tickets:() => [], ticketOf:() => null});
  // the summaries of report r-1118-0544 as the owner saw them
  const s384 = "Merged on green CI: 28 of 28 click-throughs, 84 of 84 features, in their own CI job; dashboard tests 706 pass. Merged by the owner's Merge click (workflow file change), merge commit 11e55282. Local: full click-through run 28/28, node dashboard tests 706/706, dashboard pytest (touched files) 171 passed.";
  const s399 = 'The report holds no contacts line (0 matches in timeline.jsonl); its window shows only CLI commands. Cause, already worked out in issue 1408: data._run_orch passes the server environment through unchanged. Relay on or off makes no difference. Fix: run the person-only reads with orch.adapters.human_environ. Check that would have caught it: a dashboard test (added in PR 1410, test_chat_data.py -k person_chat).';
  const s390 = 'Merged into develop on green CI; the clock check now runs on every pull request touching workspace or add-ons. Merged 2026-11-18 04:02 UTC as c1fdc5e9 by the owner\'s Merge click (q2; workflow file change). Last CI run 44232803104 green incl. both clock jobs. Local: factory suite 296 passed, sync test_act passed (isolated home).';
  for (const s of [s384, s399, s390]) {
    const out = c.plainChanged(s);
    assert.ok(out.length <= 201, out);
    assert.doesNotMatch(out, /11e55282|c1fdc5e9|\.jsonl|\.py|_run_orch|human_environ|-k /, out);
    assert.ok(out.length > 0);
  }
  assert.match(c.plainChanged(s390), /^Merged into develop on green CI; the clock check now runs on every pull request/);
  assert.equal(c.plainChanged(s399), 'Relay on or off makes no difference.');
  assert.equal(c.plainChanged('Ordered 500 cups.'), 'Ordered 500 cups.');
  assert.match(c.plainChanged('Fixed data._run_orch in server.py ' + 'and more words '.repeat(30)), /…$/);  // nothing plain: the first sentence, cut short
  assert.equal(c.plainChanged(''), '');
});
test('wait words read right: "1 day" not "1 days", the top bar has no "ago", a time wait is "Waiting until" (ORCH-1465)', () => {
  const now = Date.parse('2026-11-22T06:00:00Z');
  assert.equal(helpers.ago('2026-11-21T06:00:00Z', now), '1 day ago');
  assert.equal(helpers.ago('2026-11-19T06:00:00Z', now), '3 days ago');
});

// ---- Home after the owner's walk of 28 Nov (O-01 D, CX-01, W-017, W-054 A) ----
const key = (page, k) => nodes(page).find(n => n.attrs?.['data-key'] === k);
const keys = (page, re) => nodes(page).filter(n => re.test(n.attrs?.['data-key'] || ''));
const helperList = (rows, o) => h('section', {'data-key':o.dataKey}, rows.map(r => h('div', {'data-key':r.dataKey, 'data-state':r.state}, r.title, '|', r.word, '|', r.meta, '|',
  (r.actions || []).map(a => { const b = h('button', {'data-key':a.key}, a.label); b.onclick = a.run; return b; }))));
function homeCtx(tickets, rows, state = {}, extra = {}) {
  const c = ctx({needsList:() => rows, tickets:() => tickets, ticketOf:id => tickets.find(t => t.id === id), titleTag:() => null, sorted:v => v, shown:t => t, questions:t => t.questions || [],
    addons:() => [], startHost:() => null, newButton:() => h('button', {className:'btn primary sm', 'data-action':'new'}, 'New ticket'), location:{hash:''},
    state:{settings:{}, runs:{}, services:[], ...state}, ...extra});
  c.window.UI = {...kit.UI, helperList, helperMeta:() => 'the core’s own line'};
  return c;
}
const at = '2026-11-14T09:00:00Z';
const ask = (n, t) => ({id:'core:q:' + t + ':q1', source:'core', kind:'question', ticket:t, since:at, title:'Question ' + n, text:'Which colour for ' + n + '?', tone:'needs-you', answer:{question:'q1', digest:'d', options:['Blue', 'Green'], recommended:null}});
const core = (kind, t, said, more = {}) => ({id:'core:' + kind.split(':')[1] + ':' + t, source:'core', kind, ticket:t, since:at, title:'T ' + t, text:said, tone:'bad', ...more});
const BUSY = () => {
  const tickets = [
    {id:'t1', key:'PIL-1', title:'Newsletter', status:'waiting', questions:[{id:'q1', text:'Which colour for 1?'}]},
    {id:'t2', key:'PIL-2', title:'Survey', status:'waiting', questions:[{id:'q1', text:'Which colour for 2?'}]},
    ...['r1', 'r2', 'r3'].map((id, i) => ({id, key:'PIL-1' + i, title:'Result ' + id, status:'review'})),
    {id:'t3', key:'PIL-3', title:'Book the room', status:'active'}, {id:'t4', key:'PIL-4', title:'Price list', status:'review'},
    {id:'t5', key:'PIL-5', title:'Tidy the shared folder', status:'active'}, {id:'t6', key:'PIL-6', title:'Landing page', status:'review'},
    {id:'t7', key:'PIL-7', title:'Translate the flyer', status:'waiting', waiting_on:{start:true, ref:'the tool is not installed'}},
    {id:'o1', key:'PIL-8', title:'Plan the trip', status:'ready', checklist:[]},
  ];
  const rows = [ask(1, 't1'), ask(2, 't2'),
    core('helper:permission', 't3', 'The helper waits for your OK on its screen.'),
    core('helper:unmerged', 't4', 'The pull request passed its checks but is still open.', {pull:{url:'https://github.com/acme/shop/pull/131', head:'a'.repeat(40)}}),
    core('helper:idle', 't5', 'The helper has been idle for 25 minutes with open tasks.'),
    core('reviewer:unsure', 't6', 'Too big for a small fix. Look at the result: Close it if it is right, or press Keep working.'),
    {id:'services:failing-web', source:'services', kind:'services:failing', ticket:null, since:at, title:'Shop preview', tone:'bad',
      text:'Shop preview keeps stopping. It is needed for: PIL-3.', actions:[{label:'Restart', verb:'restart', target:'web'}]}];
  const counts = {needs_you:{stopped:4, queue:['x1', 'x2'], items:[{ticket:'t1', question:'q1'}, {ticket:'t2', question:'q1'}, {ticket:'r1'}, {ticket:'r2'}, {ticket:'r3'},
    {ticket:'t3', stopped:true}, {ticket:'t4', stopped:true}, {ticket:'t5', stopped:true}, {ticket:'t6', stopped:true}]}, in_progress:['t3', 't5'], not_started:['o1']};
  const logins = {items:[{name:'codex', label:'Codex', kind:'login', state:'renew', helper:'codex', chosen:true, stops:[], sign_in:'codex login'},
    {name:'claude', label:'Claude', kind:'login', state:'renew', helper:'claude', chosen:false, stops:[], sign_in:'claude login'}]};
  return {tickets, rows, state:{counts, logins, start_line:{why:'the usage limit is reached', waiting:['o1']}}};
};
// Home A (ORCH-3902, owner picked A on ORCH-3699): the review cards of the questions and results, as `orch review list` gives them
const cards = (...list) => ({cards:list});
const qcard = (t, oneTap) => ({id:'core:q:' + t + ':q1', ticket:t, key:'q1', digest:'d', one_tap:oneTap, options:['Blue', 'Green']});
const rcard = (t, more = {}) => ({id:'core:review:' + t, ticket:t, key:'review', kind:'check', digest:'cd-' + t, card:{kind:'check', title:'Result ' + t, ok_label:'Close it', ...more}});
test('Home A: blocked work first, one line and one action each; Needs you lists the core items, three at most, then All N in Review', () => {
  const {tickets, rows, state} = BUSY();
  state.review = cards(qcard('t1', true), qcard('t2', false), rcard('r1'), rcard('r2'), rcard('r3'));
  tickets[0].questions[0].options = ['Blue', 'Green']; tickets[1].questions[0].options = ['Blue', 'Green'];
  const c = homeCtx(tickets, rows, state, {reviewPausedLine:() => h('div', {'data-key':'review-paused', className:'banner attn'}, 'Automation is paused. Nothing starts by itself.')});
  const page = c.home(), blocked = key(page, 'blocked');
  assert.match(text(blocked), /^Blocked now6/);
  const kinds = nodes(blocked).filter(n => n.attrs?.['data-blocked']).map(n => n.attrs['data-blocked']);
  assert.deepEqual(kinds, ['login', 'addon', 'start', 'stopped', 'stopped', 'stopped'], 'a tool that stopped, a service work needs, a helper that cannot start, then the work that stopped');
  // each row: one line and exactly one action
  const actions = n => nodes(n).filter(x => x.tag === 'button' || (x.tag === 'a' && /\bbtn\b/.test(x.attrs.className || ''))).map(text);
  assert.deepEqual(nodes(blocked).filter(n => n.attrs?.['data-blocked']).map(actions), [['Sign in'], ['Restart'], ['Try again'], ['Open'], ['Merge #131'], ['Remind']]);
  assert.match(text(key(page, 'need-core:permission:t3')), /waits for your OK on its screen\.PIL-3 ?Book the room/);
  assert.match(text(key(page, 'start-failed-t7')), /could not start: .*PIL-7 ?Translate the flyer/);
  assert.match(text(key(page, 'need-services:failing-web')), /Shop preview keeps stopping\. It is needed for: PIL-3\./, 'W-054 A: a failing service that work depends on is said on Home, with Restart');
  // Needs you: the core's items that are not a blocked row, in its order, three rows, the rest behind one link
  const needs = key(page, 'needs-card');
  assert.equal(text(key(needs, 'needs-count')), '6');
  assert.deepEqual(keys(needs, /^need-core:/).map(n => n.attrs['data-key']), ['need-core:q:t1:q1', 'need-core:q:t2:q1', 'need-core:review:r1']);
  // a plain question (the core's one_tap, two choices) answers in its row: the master compact card mounts on this host
  const host = key(needs, 'need-answer-core:q:t1:q1');
  assert.deepEqual([host.attrs['data-question'], host.attrs['data-ticket'], host.attrs['data-compact'], host.attrs['data-fill']], ['q1', 't1', '1', '1'], 'nothing filled in Blocked now: the first row fills its suggested answer');
  assert.match(text(key(needs, 'need-core:q:t1:q1')), /Which colour for 1\?PIL-1 ?Newsletter/);
  // one that is not one tap opens first, on its Review card
  assert.equal(key(needs, 'need-open-core:q:t2:q1').attrs.href, '#review?card=' + encodeURIComponent('core:q:t2:q1'));
  assert.equal(text(key(needs, 'need-open-core:q:t2:q1')), 'Open to decide');
  // a result closes in its row through the Review path, Comment opens its card
  assert.equal(key(needs, 'need-close-core:review:r1').attrs['data-result'], 'core:review:r1');
  assert.equal(key(needs, 'need-comment-core:review:r1').attrs.href, '#review?card=' + encodeURIComponent('core:review:r1') + '&comment=1', 'Comment opens the card with the comment box open');
  assert.equal(text(key(page, 'review-all')), 'All 6 in Review →');
  assert.equal(key(page, 'review-all').attrs.href, '#review');
  // a filled Renew in Blocked now is the one filled button: no Needs you row fills its suggested answer
  const renew = homeCtx(tickets, rows, state, {renewButton:() => h('button', {className:'btn primary sm'}, 'Renew')}).home();
  assert.equal(key(renew, 'need-answer-core:q:t1:q1').attrs['data-fill'], null);
  // THE number (the Review badge) is the rows of Blocked now that it counts plus the Needs you rows and their rest
  const sum = nodes(page).reduce((n, x) => n + (Number(x.attrs?.['data-counts']) || 0), 0);
  assert.equal(c.needsToday().count, 10); assert.equal(sum, 10);
  assert.match(text(key(page, 'heading')) || text(page), /10 things need you/, 'the heading says the day and the number');
  // an intentional pause and a full start line are calm notices above, never rows of Blocked now; the merge queue is a quiet line
  assert.ok(key(page, 'review-paused') && key(page, 'start-line'));
  assert.ok(!nodes(blocked).some(n => ['review-paused', 'start-line', 'needs-queue'].includes(n.attrs?.['data-key'])));
  assert.match(text(key(page, 'needs-queue')), /^2 wait to be merged$/);
  const order = ['blocked', 'needs-card', 'needs-notes-card'].map(k => nodes(page).findIndex(n => n.attrs?.['data-key'] === k));
  assert.deepEqual(order, order.slice().sort((a, b) => a - b)); assert.ok(order.every(i => i > -1));
  assert.ok(!key(page, 'tiles') && !key(page, 'review-line') && !key(page, 'finished-today'), 'the number row, the Review line and Finished are gone');
});
test('ORCH-4802: an open question stands before finished results, so the three rows never hide what holds up work', () => {
  const list = [{id:'t1', key:'PIL-1', title:'Newsletter', status:'waiting', questions:[{id:'q1', text:'Which colour for 1?', options:['Blue', 'Green']}]},
    ...['r1', 'r2', 'r3'].map(id => ({id, key:'PIL-' + id, title:'Result ' + id, status:'review'}))];
  const c = homeCtx(list, [ask(1, 't1')], {review:cards(qcard('t1', true), rcard('r1'), rcard('r2'), rcard('r3')),
    counts:{needs_you:{stopped:0, queue:[], items:[{ticket:'r1'}, {ticket:'r2'}, {ticket:'r3'}, {ticket:'t1', question:'q1'}]}, in_progress:[], not_started:[]}});
  const needs = key(c.home(), 'needs-card');
  assert.deepEqual(keys(needs, /^need-core:/).map(n => n.attrs['data-key']), ['need-core:q:t1:q1', 'need-core:review:r1', 'need-core:review:r2']);
});
test('ORCH-4802: "New helpers wait" says why, what happens next and has Open Monitor', () => {
  const c = homeCtx([{id:'o1', title:'Plan the trip', status:'ready'}], [], {}, {age:() => '5 min ago'});
  const row = c.noteRow({id:'monitor:hold-1', source:'monitor', kind:'monitor:hold', ticket:null, tone:'bad', since:at,
    title:'New helpers wait: this computer is busy', text:'They start by themselves when it calms down.'});
  assert.equal(text(row), 'New helpers wait: this computer is busyThey start by themselves when it calms down.Open Monitor');
  assert.equal(key(row, 'need-monitor:hold-1-open').attrs.href, '#addon/monitor');
});
test('ORCH-4890: up to three short answers answer on Home; four, long ones or a question that is not one tap open first', () => {
  const row = (options, oneTap = true) => {
    const page = homeCtx([{id:'t1', key:'PIL-1', title:'Hotel', status:'waiting', questions:[{id:'q1', text:'Which hotel?', options}]}], [], {review:cards({...qcard('t1', oneTap), options}),
      counts:{needs_you:{stopped:0, queue:[], items:[{ticket:'t1', question:'q1'}]}, in_progress:[], not_started:[]}}).home();
    return key(page, 'need-answer-core:q:t1:q1') ? 'here' : text(key(page, 'need-open-core:q:t1:q1'));
  };
  assert.equal(row(['Hotel Seeblick', 'Hotel Bahnhof', 'Decide in January']), 'here');
  assert.equal(row(['Blue', 'Green']), 'here');
  assert.equal(row(['x'.repeat(30), 'y'.repeat(30)]), 'here', '60 letters together still fit');
  assert.equal(row(['x'.repeat(31), 'y'.repeat(30)]), 'Open to decide', 'long answers open first');
  assert.equal(row(['A', 'B', 'C', 'D']), 'Open to decide', 'four answers open first');
  assert.equal(row(['Hotel Seeblick', 'Hotel Bahnhof', 'Decide in January'], false), 'Open to decide', 'a card, money, sending or deleting opens first');
});
test('Home A: with nothing blocked there is no Blocked card; the first row fills its suggested answer; nothing waiting says so', () => {
  const {tickets, rows} = BUSY();
  const calm = rows.filter(r => r.kind === 'question'), list = tickets.filter(t => !['t7'].includes(t.id));
  list[0].questions[0] = {...list[0].questions[0], options:['Blue', 'Green'], recommended:'Blue'};
  list[1].questions[0] = {...list[1].questions[0], options:['Blue', 'Green']};
  const c = homeCtx(list, calm, {review:cards(qcard('t1', true), qcard('t2', true), rcard('r1')), people:{me:'Anna'},
    counts:{needs_you:{stopped:0, queue:[], items:[{ticket:'t1', question:'q1'}, {ticket:'t2', question:'q1'}, {ticket:'r1'}]}, in_progress:[], not_started:[]}});
  const page = c.home();
  assert.ok(!key(page, 'blocked'), 'a calm Home has no Blocked card');
  assert.equal(key(page, 'need-answer-core:q:t1:q1').attrs['data-fill'], '1', 'the first row fills its suggested answer');
  assert.equal(key(page, 'need-answer-core:q:t2:q1').attrs['data-fill'], null, 'one filled button per page');
  assert.ok(!key(page, 'review-all'), 'three rows or fewer: no All link');
  assert.match(text(page), /^Good afternoon, AnnaSaturday 14 November · 3 things need you/);
  const quiet = homeCtx([{id:'o1', title:'Plan the trip', status:'ready'}], [], {counts:{needs_you:{stopped:0, queue:[], items:[]}, in_progress:[], not_started:['o1']}}), p2 = quiet.home();
  assert.match(text(p2), /^Good afternoonSaturday 14 November(?! ·)/);
  assert.equal(text(key(p2, 'needs-card')), 'Needs you0Nothing needs you now.');
  assert.ok(!key(p2, 'blocked'));
  // a result whose card cannot be closed yet (a question still open on it) opens on Review
  const one = homeCtx([{id:'r1', key:'PIL-1', title:'Result', status:'review'}], [], {review:cards(rcard('r1', {blocked:'A question on this ticket still waits for your answer.', need:'A question on this ticket still waits for your answer'})),
    counts:{needs_you:{stopped:0, queue:[], items:[{ticket:'r1'}]}}}).home();
  assert.match(text(key(one, 'need-core:review:r1')), /^checkResultPIL-1 ?A question on this ticket still waits for your answerOpen to decide$/);
  // ORCH-4802: two results never read the same: the ticket is the title, the second line says what waits and what came out
  const said = homeCtx([done('r3', 'Order new chairs', at, 'Twelve chairs ordered, they arrive on Friday.')].map(t => ({...t, key:'PIL-3', status:'review'})), [], {review:cards(rcard('r3')),
    counts:{needs_you:{stopped:0, queue:[], items:[{ticket:'r3'}]}}}).home();
  assert.match(text(key(said, 'need-core:review:r3')), /^checkOrder new chairsPIL-3 ?Result ready: Twelve chairs ordered, they arrive on Friday\./);
  // a result the Reviewer left for the person (the core's stopped: reviewer:unsure item) is a result row with Close it
  const unsure = homeCtx([{id:'r2', key:'PIL-2', title:'Paint the room', status:'review'}], [], {review:cards(rcard('r2', {ask:'Look at the result: Close it if it is right, or press Keep working.'})),
    counts:{needs_you:{stopped:1, queue:[], items:[{ticket:'r2', question:null, stopped:'reviewer:unsure', row:'core:unsure:r2'}]}}}).home();
  assert.match(text(key(unsure, 'need-core:review:r2')), /^checkPaint the roomPIL-2 ?Result readyComment$/, 'never the card\'s words about Review\'s buttons');
  assert.equal(key(unsure, 'need-close-core:review:r2').attrs['data-result'], 'core:review:r2');
  // ORCH-5634: a result the card itself would keep working on (suggest 'no': a step left, no picture of the result, a part
  // without proof) never offers a one-tap Close it: the row says what is left and opens Review to decide
  const leftRow = more => { const p = homeCtx([{id:'r3', key:'PIL-3', title:'Paint the room', status:'review'}], [], {review:cards(rcard('r3', more)), counts:{needs_you:{stopped:0, queue:[], items:[{ticket:'r3'}]}}}).home();
    return {row:key(p, 'need-core:review:r3'), close:key(p, 'need-close-core:review:r3'), open:key(p, 'need-open-core:review:r3')}; };
  for (const [more, says] of [
    [{suggest:'no', left:{tone:'warn', title:'1 step is left', text:'Keep working finishes it.'}}, '1 step is left'],
    [{suggest:'no', left:{tone:'bad', title:'No picture of the result', text:'Look at the work itself before you close it.'}}, 'No picture of the result'],
    [{suggest:'wait', left:{tone:'warn', title:'Pull request #12 is not merged yet', text:'Press Later and wait for the merge.'}}, 'Pull request #12 is not merged yet'],
    [{suggest:'no', need:'A part you asked for may be missing', left:{tone:'warn', title:'1 part has no proof'}}, 'A part you asked for may be missing']]) {
    const r = leftRow(more);
    assert.ok(!r.close, says + ' no one-tap Close it');
    // ORCH-4802: the ticket is the title, what is left is the line under it
    assert.match(text(r.row), new RegExp('^checkPaint the roomPIL-3 ?' + says + 'Open to decide$'));
    assert.equal(r.open.attrs.href, '#review?card=' + encodeURIComponent('core:review:r3'));
    assert.equal(nodes(r.row).find(n => n.attrs?.['data-tone']).attrs['data-tone'], 'attn');
  }
  // nothing left (suggest 'ok'): still one tap
  const clear = leftRow({suggest:'ok', left:{tone:'ok', title:'All steps are done'}});
  assert.equal(clear.close.attrs['data-result'], 'core:review:r3'); assert.ok(!clear.open);
  assert.match(text(clear.row), /^checkPaint the roomPIL-3 ?Result readyComment$/);
  // a read-only copy answers nothing: Open goes to the ticket
  const copy = homeCtx(list, calm, {review:cards(qcard('t1', true)), counts:{needs_you:{stopped:0, queue:[], items:[{ticket:'t1', question:'q1'}]}}}, {snapshot:true}).home();
  assert.equal(key(copy, 'need-open-core:q:t1:q1').attrs.href, '#ticket/t1');
  assert.ok(!key(copy, 'need-answer-core:q:t1:q1'));
});
test('ORCH-3401: a stopped login is ONE blocked thing: the card number and "N blocked" are the core count, a blocked ticket is a line', () => {
  // the walk of 7 Dec: "Blocked now 1" (the Codex login) over "0 blocked"; Insights and orch counts said 0 too
  const login = {name:'codex', label:'Codex', kind:'login', state:'renew', helper:'codex', chosen:true, stops:[], sign_in:'codex login'};
  const blocked = {count:1, items:[{kind:'login', name:'codex', text:'The Codex login stopped working.'}], tickets:[]};
  const base = {needs_you:{stopped:0, queue:[], items:[]}, in_progress:['o1'], not_started:[]};
  const c = homeCtx([{id:'o1', title:'Plan the trip', status:'active'}], [], {logins:{items:[login]}, counts:{...base, blocked}});
  const page = c.home();
  assert.match(text(key(page, 'blocked')), /^Blocked now1Your helper's sign-in stopped working\./);
  assert.equal(text(key(page, 'blocked-count')), '1');
  // the login and a blocked ticket with no row of its own: 2 in both places, the ticket as one line with Show
  const two = {count:2, items:[...blocked.items, {kind:'ticket', ticket:'o1', why:'quiet'}], tickets:['o1']};
  const p2 = homeCtx([{id:'o1', title:'Plan the trip', status:'active', stuck:'quiet'}], [], {logins:{items:[login]}, counts:{...base, blocked:two}}).home();
  assert.equal(text(key(p2, 'blocked-count')), '2');
  assert.match(text(key(p2, 'blocked-tickets')), /^1 ticket is blocked\.Show$/);
  // only a blocked ticket: the calm card names it, the number agrees
  const p3 = homeCtx([{id:'o1', title:'Plan the trip', status:'active', stuck:'quiet'}], [], {counts:{...base, blocked:{count:1, items:[two.items[1]], tickets:['o1']}}}).home();
  assert.match(text(key(p3, 'blocked')), /^Blocked now11 ticket is blocked\.Show$/);
});
test('O-01 D: the blocked rows act: Merge merges that pull request, Remind sends the fixed words, Try again starts the helper', async () => {
  const {tickets, rows, state} = BUSY(), c = homeCtx(tickets, rows, state), page = c.home();
  const btn = (row, label) => nodes(key(page, row)).find(n => n.tag === 'button' && text(n) === label);
  await btn('need-core:unmerged:t4', 'Merge #131').onclick();
  assert.equal(JSON.stringify(c.acts.at(-1)), JSON.stringify(['pull.merge', {ticket:'t4', url:'https://github.com/acme/shop/pull/131', head:'a'.repeat(40)}]));
  await btn('need-core:idle:t5', 'Remind').onclick();
  assert.equal(c.acts.at(-2)[0], 'run.send'); assert.equal(c.acts.at(-1)[0], 'run.start');
  await btn('start-failed-t7', 'Try again').onclick();
  assert.equal(JSON.stringify(c.acts.at(-1)), JSON.stringify(['run.start', {ticket:'t7'}]));
  assert.match(btn('need-core:unmerged:t4', 'Merge #131').attrs.className, /outline/, 'a merge is never the filled button of the overview');
  // a read-only copy offers no change, only the way to the ticket
  const copy = homeCtx(tickets, rows, state, {snapshot:true}).home();
  assert.ok(!nodes(key(copy, 'blocked')).some(n => n.tag === 'button'));
  assert.ok(nodes(key(copy, 'need-core:permission:t3')).some(n => n.tag === 'a' && text(n) === 'Open'));
});
test('Home A: one row says how many tickets were done today and the last one, to the done list', () => {
  const when = i => new Date(Date.parse('2026-11-14T11:00:00Z') - i * 26 * 3600000).toISOString();  // spread over several days
  const many = Array.from({length:4}, (_, i) => ({...done('d' + i, 'Done ' + i, when(i), 'Result ' + i + '.'), key:'PIL-' + (10 + i)}));
  const draw = list => homeCtx(list, []).home();
  const page = draw([{id:'w', title:'Plan', status:'active'}, ...many, {id:'kp2', key:'KP-2', title:'Draft the start page', status:'done', done_at:'2026-11-14T11:40:00Z', checklist:[]}]);
  const row = key(page, 'done-today');
  assert.equal(row.attrs.href, '#tickets?view=done-today');
  assert.match(text(row), /^check2 tickets done todayLast: Draft the start page, /);
  assert.ok(!key(page, 'finished-today') && !key(page, 'what-changed'), 'no Finished card, no second list');
  const old = draw([{id:'w', title:'Plan', status:'active'}, many[2]]);
  assert.match(text(key(old, 'done-today')), /^checkNo ticket done today yetLast: Done 2, /);
  assert.equal(key(old, 'done-today').attrs.href, '#tickets?view=done-week');
  assert.ok(!key(draw([{id:'w', title:'Plan', status:'active'}]), 'done-today'), 'nothing done yet: no row');
});
test('CX-01: the Helpers row and the number of helpers working come from one reading of the run', () => {
  const row = (state, more = {}) => ({ticket:{id:'x'}, state, word:helpers.HELPER_WORDS[state], detail:'', finished:false, idle:null, ...more});
  // work that goes on: the core's state as it is
  assert.deepEqual(helpers.helperShown(row('working')), {state:'working', word:'Working', meta:null, act:null});
  assert.equal(helpers.helperShown(row('idle')).act, 'remind'); assert.equal(helpers.helperShown(row('stuck')).act, 'remind');
  // finished and nothing running: Finished with Open ticket, never Stuck with Stop
  for (const r of [row('stuck', {finished:true, idle:27, detail:'Nothing running for 27 min'}), row('idle', {finished:true, idle:3, detail:'Nothing running for 3 min'}), row('idle', {finished:true})]) {
    const s = helpers.helperShown(r);
    assert.deepEqual([s.state, s.word, s.act], ['finished', 'Finished', 'open']); assert.match(s.meta, /^Nothing running/);
  }
  // a process that still runs says so and keeps Stop
  for (const st of ['working', 'starting', 'waiting']) assert.deepEqual(helpers.helperShown(row(st, {finished:true})), {state:st, word:helpers.HELPER_WORDS[st], meta:'Ticket finished; helper still running', act:'stop'});
  // unknown says so
  assert.deepEqual(helpers.helperShown(row('stuck', {finished:true, detail:'No update for a while'})), {state:'unknown', word:'Not known', meta:'Ticket finished; orch cannot tell if a helper still runs', act:'stop'});
  // a helper that needs the person stays that, finished or not
  assert.equal(helpers.helperShown(row('you', {finished:true})).state, 'you');
  assert.equal(helpers.helpersWorking([row('working'), row('starting'), row('working', {finished:true}), row('stuck', {finished:true, idle:27}), row('idle'), row('you')]), 3);

  // Home A: Working now lists the helpers at work with their step; a finished ticket's run is not one (Live keeps it)
  const tickets = [{id:'fin', key:'ORCH-2154', title:'Workspace shows new_key', status:'done', done_at:'2026-11-14T11:00:00Z', checklist:[]},
    {id:'w', key:'ORCH-9', title:'Write the November newsletter', status:'active', checklist:[{id:'c1', text:'Plan', done:true}, {id:'c2', text:'Write the five sections', state:'doing'}, {id:'c3', text:'Send'}]}];
  const runs = {fin:{running:true, idle_seconds:27 * 60, helper:{state:'stuck', detail:'Nothing running for 27 min'}}, w:{running:true, age_seconds:600, helper:{state:'working'}}};
  const opened = [];
  const c = homeCtx(tickets, [], {runs, counts:{tickets:{w:{step:{n:2, of:3}}}}}), page = c.home();
  c.window.LiveLayer = {open:(id, pin) => opened.push([id, pin])};
  const card = key(page, 'working-card');
  assert.deepEqual(keys(card, /^working-(?!card|all|step)/).map(n => n.attrs['data-key']), ['working-w']);
  assert.equal(text(key(card, 'working-step-w')), 'ORCH-9 Step 2 of 3 · Write the five sections', 'the step, no minutes');
  key(card, 'watch-w').onclick();
  assert.deepEqual(opened, [['w', true]], 'Watch opens the helper in the Live layer');
  assert.ok(!key(homeCtx(tickets, [], {}).home(), 'working-card'), 'no helper at work: no card');
});
test('ORCH-4898: day one is Start here, three steps with one filled button; a sign-in notice is one line, one button, only for the chosen helper tool, no terminal', () => {
  const login = (name, chosen, more = {}) => ({name, label:name[0].toUpperCase() + name.slice(1), kind:'login', state:'renew', helper:name, chosen, stops:[], sign_in:name + ' login', ...more});
  // the walk's picture: the workspace runs Claude, the Codex login stopped
  const other = homeCtx([], [], {logins:{items:[login('codex', false), {...login('claude', true), state:'works'}]}}).home();
  assert.match(text(other), /^Good /);
  assert.ok(!key(other, 'blocked'), 'a tool this workspace does not use says nothing');
  assert.match(text(key(other, 'start-here')), /^Start here2 of 3 done.*Your helper is ready.*Done3Write your first ticketOne sentence is enough\.New ticket$/);
  const firsts = nodes(other).filter(n => /\bprimary\b/.test(n.attrs?.className || ''));
  assert.deepEqual(firsts.map(text), ['New ticket'], 'one filled button');
  assert.ok(!key(other, 'needs-card') && !key(other, 'working-card') && !key(other, 'done-today') && !key(other, 'all-tickets'), 'nothing else on day one');
  // the chosen tool is signed out: its sign-in is step 2 with the one filled button, never also a row of Blocked now
  const signIn = (item, k, look) => h('button', {className:'btn ' + look + ' sm', 'data-key':k}, 'Sign in');
  const blockedOf = (...names) => ({blocked:{count:names.length, items:names.map(name => ({kind:'login', name}))}});
  const filled = page => nodes(page).filter(n => /\bprimary\b/.test(n.attrs?.className || '')).map(text);
  const never = {...login('codex', true), worked:false};
  const own = homeCtx([], [], {logins:{items:[never]}, counts:blockedOf('codex')}, {signInAction:signIn}).home(), row = key(own, 'start-here-2');
  assert.equal(text(row), '2Sign in your helperHelpers start no new work until you sign in.Sign in');
  assert.equal(text(key(own, 'start-here-count')), '1 of 3 done');
  assert.ok(key(own, 'login-stopped-codex'), 'the #sign-in link finds the button');
  assert.ok(!key(own, 'blocked'));
  assert.deepEqual(filled(own), ['Sign in']);
  assert.doesNotMatch(text(own), /terminal|this computer|codex login|\brun\b/i);
  // another tool that stopped stays in Blocked now, and the number is its rows
  const wiki = {name:'wiki', label:'Company wiki', kind:'connection', state:'unreachable', stops:[]};
  const both = homeCtx([], [], {logins:{items:[never, wiki]}, counts:blockedOf('codex', 'wiki')}, {signInAction:signIn}).home();
  assert.equal(text(key(both, 'blocked-count')), '1');
  assert.ok(!text(key(both, 'blocked')).includes('Your helper'));
  // no check yet: never a wrong Done; no helper on this computer: the way to set one up
  const early = homeCtx([], [], {logins:null}).home();
  assert.match(text(key(early, 'start-here-2')), /orch is checking the sign-in\.$/);
  assert.deepEqual(filled(early), ['New ticket']);
  const none = homeCtx([], [], {logins:{items:[]}, settings:{agents:[{name:'claude', found:false}]}}).home();
  assert.equal(key(none, 'start-here-helper').attrs.href, '#settings/helper');
  // the first ticket, whatever its state, ends it; a read-only copy never shows it
  for (const status of ['open', 'active', 'done']) assert.ok(!key(homeCtx([{id:'t', title:'T', status}], [], {logins:{items:[never]}}, {signInAction:signIn}).home(), 'start-here'), status);
  const dropped = homeCtx([], [], {tickets:[{id:'t', title:'T', status:'dropped'}], logins:{items:[never]}}, {signInAction:signIn}).home();
  assert.ok(!key(dropped, 'start-here') && key(dropped, 'empty') && key(dropped, 'blocked'), 'a dropped first ticket does not bring it back');
  assert.ok(!key(homeCtx([], [], {}, {snapshot:true, newButton:() => null}).home(), 'start-here'));
  // a login orch can renew itself offers that (the renew step's own button); a connection that is not a helper tool still shows
  const renew = homeCtx([{id:'t', title:'T', status:'active'}], [], {logins:{items:[login('codex', true, {renew:true}), {name:'wiki', label:'Company wiki', kind:'connection', state:'unreachable', stops:[{id:'t', title:'T'}]}]}},
    {renewButton:item => item.renew ? h('button', {className:'btn primary sm'}, 'Renew') : null}).home();
  assert.match(text(key(renew, 'login-stopped-codex')), /Renew$/);
  assert.equal(text(key(renew, 'login-stopped-wiki')), 'The Company wiki connection cannot be reached.Helpers stopped on 1 ticket.Try again');
  assert.doesNotMatch(read('pages/home.js').slice(read('pages/home.js').indexOf('function loginStoppedRow'), read('pages/home.js').indexOf('// Tickets waiting in line')), /needHow|loginHow|commandCopy/);
});
test('ORCH-2626: one word Blocked; the empty card agrees with the blocked number', () => {
  const page = homeCtx([{id:'w', title:'Plan', status:'active', stuck:'quiet'}, {id:'v', title:'Other', status:'active'}], []).home();
  assert.equal(text(key(page, 'blocked')), 'Blocked now11 ticket is blocked.Show');
  assert.equal(key(page, 'blocked-show').attrs.href, '#tickets?view=stuck');
  assert.doesNotMatch(text(page), /\bstuck\b/i);
});
test('W-054 A: Home names a service only through the add-on’s own row (work depends on it); a background service that stopped starts with one click', () => {
  const tickets = [{id:'w', title:'Plan', status:'active'}];
  const none = homeCtx(tickets, []).home();
  assert.ok(!key(none, 'blocked'), 'no row from the add-on: Home says nothing about services');
  const svc = homeCtx(tickets, [], {services:[{addon:'sync', running:false}, {addon:'mail', running:false, idle:true}]}, {addons:() => [{name:'sync', dashboard:{label:'sync'}}]}).home();
  assert.equal(text(key(svc, 'background')), 'Sync has stopped.Its work waits. Your tickets and everything else still work.Start Sync');
  assert.equal(key(svc, 'background').attrs['data-blocked'], 'service');
});
test('ORCH-5407: a background add-on that does not run is one row of Blocked now, never a second bare row at the foot', () => {
  const down = {id:'core:down:sync', source:'core', kind:'addon:not-running', ticket:null, since:at, title:'Sync', text:'Sync is not running (last seen never)', tone:'bad'};
  const page = homeCtx([{id:'w', title:'Plan', status:'active'}], [down], {services:[{addon:'sync', running:false, last_seen:null}]}, {addons:() => [{name:'sync', dashboard:{label:'Sync'}}]}).home();
  assert.match(text(key(page, 'background')), /^Sync is not started yet\./);
  assert.ok(!key(page, 'need-core:down:sync'), 'no second row that only says "Sync"');
  assert.ok(!key(page, 'needs-notes-card'), 'no empty-looking card for it');
});

test('Home: a computer that does not answer has its own line with since when and Open Monitor, never "nothing to do" (ORCH-4922)', () => {
  const silent = {id:'monitor:no-answer-battlepad', source:'monitor', kind:'monitor:no-answer', ticket:null, title:'battlepad does not answer', text:'battlepad does not answer', tone:'warn', since:new Date().toISOString(), own_line:true};
  const short = {id:'monitor:abc', source:'monitor', kind:'monitor:alert', ticket:null, title:'Memory short on another computer', text:'relay: 95%', tone:'warn', since:'2026-11-14T10:00:00Z'};
  const list = [{id:'o1', title:'Plan the trip', status:'ready'}], monitor = {name:'monitor', dashboard:{label:'Monitor'}, page:{path:'/', label:'Open Monitor'}};
  const quiet = {counts:{needs_you:{stopped:0, queue:[], items:[]}, in_progress:[], not_started:['o1']}};
  const extra = {addons:() => [monitor], addonLabel:a => a.dashboard.label};
  const c = homeCtx(list, [silent, short], quiet, extra), page = c.home(), row = key(page, 'need-monitor:no-answer-battlepad');
  assert.match(text(row), /^battlepad does not answerMonitor · since \d\d:\d\dOpen Monitor$/);
  assert.equal(key(page, 'need-monitor:no-answer-battlepad-open').attrs.href, '#addon/monitor');
  assert.match(text(key(page, 'needs-notes')), /^1 monitor note, nothing to do/, 'only the other note is folded');
  assert.equal(c.needsToday().count, 0, 'not counted');
  assert.ok(!key(page, 'blocked'), 'not in Blocked now: work goes on');
  const alone = homeCtx(list, [silent], quiet, extra).home();
  assert.ok(!key(alone, 'needs-notes')); assert.doesNotMatch(text(alone), /nothing to do/);
  assert.ok(!key(homeCtx(list, [], quiet, extra).home(), 'needs-notes-card'), 'it answers again: the line is gone');
});
test('ORCH-4920: a standing line and a standing merge queue are rows of Blocked now, counted in the heading', async () => {
  const tickets = [{id:'t1', key:'PIL-1', title:'Name badges', status:'ready'}];
  const row = {id:'pull-requests:standstill:a.b:main', source:'pull-requests', kind:'pull-requests:standstill', ticket:null, since:at, tone:'bad',
    title:'The merge queue has merged nothing for 3 h 10 min.', text:'57 pull requests wait · the longest for 19 h', actions:[{label:'Open Pull requests', page:true}]};
  const stands = {next:'t1', title:'No helper has started for 1 h 40 min.', text:'9 tickets wait in line · 2 of 6 places are free'};
  // the core counted before the line stood: the row that shows now still counts
  const counts = {needs_you:{items:[], queue:['x1', 'x2'], queue_since:'2026-11-13T17:00:00Z'}, blocked:{count:1, items:[{kind:'addon', row:row.id}]}};
  const c = homeCtx(tickets, [row], {counts, start_line:{waiting:['t1'], why:'other helpers are just starting', stands}}, {changeUnavailable:() => false});
  const page = c.home(), blocked = key(page, 'blocked');
  assert.equal(text(key(blocked, 'blocked-count')), '2');
  assert.match(text(page), / · 2 blocked/);
  assert.match(text(key(blocked, 'line-stands')), /^No helper has started for 1 h 40 min\.9 tickets wait in line · 2 of 6 places are freeStart the next one$/);
  await key(blocked, 'line-stands').children.flatMap(nodes).find(n => n.tag === 'button').onclick();
  assert.deepEqual(JSON.parse(JSON.stringify(c.acts)), [['run.start', {ticket:'t1'}]]);
  // while it starts the button says so and takes no second click
  c.locks.add('line-stands');
  const waits = nodes(key(c.home(), 'line-stands')).find(n => n.tag === 'button');
  assert.equal(text(waits), 'Starting…');
  assert.equal(waits.disabled, true);
  c.locks.delete('line-stands');
  const queue = key(blocked, 'need-' + row.id);
  assert.match(text(queue), /^The merge queue has merged nothing for 3 h 10 min\.57 pull requests wait/);
  assert.equal(nodes(queue).find(n => n.tag === 'a').attrs.href, '#addon/pull-requests');
  assert.equal(text(key(page, 'needs-queue')), '2 wait to be merged · longest 19 h');
  // the next ticket is not in the page's list: the row still says it, without a button
  const unknown = homeCtx([], [], {counts, start_line:{waiting:['t9'], why:'other helpers are just starting', stands:{...stands, next:'t9'}}});
  assert.match(text(key(unknown.home(), 'line-stands')), /^No helper has started for 1 h 40 min\.9 tickets wait in line · 2 of 6 places are free$/);
  // a normal day: no row, no number, although the core still counts the line it saw a moment ago
  const calm = homeCtx(tickets, [], {counts:{needs_you:{items:[]}, blocked:{count:1, items:[{kind:'line'}]}}, start_line:{waiting:['t1'], why:null, stands:null}});
  assert.equal(key(calm.home(), 'line-stands'), undefined);
  assert.doesNotMatch(text(calm.home()), /blocked/i);
});

// ORCH-6972: the backup's question about one missing ticket was folded away as "1 backup note, nothing to do", since
// one of its two choices is OK.
test('ORCH-6972: the question about a missing ticket file stands in Needs you with both choices', () => {
  const missing = ticket => ({id:'sync:deleted:t9', source:'sync', kind:'sync:deleted', ticket, since:at, title:'Backup needs you', tone:'needs-you',
    text:'A ticket file is missing: Plan the trip. Restored it.', answer:{question:'q1', options:['Leave deleted', 'OK']},
    actions:[{label:'Leave deleted', verb:'leave-deleted', target:'t9'}, {label:'OK', verb:'restored', target:'t9'}]});
  assert.equal(helpers.isNotice(missing(null)), false);
  assert.equal(helpers.isNotice({source:'relay', actions:[{label:'OK', verb:'done'}]}), true, 'an OK alone is still a note');
  const list = [{id:'o1', title:'Plan the trip', status:'ready'}], quiet = {counts:{needs_you:{stopped:0, queue:[], items:[]}, in_progress:[], not_started:['o1']}};
  for (const ticket of [null, 'o1']) {  // a ticket in Backlog comes without its id
    const page = homeCtx(list, [missing(ticket)], quiet).home(), box = key(page, 'needs-card');
    assert.ok(key(box, 'need-sync:deleted:t9'), 'in the Needs you card');
    assert.deepEqual(nodes(box).map(n => n.dataset?.key).filter(Boolean), ['need-sync:deleted:t9-act-Leave deleted', 'need-sync:deleted:t9-act-OK']);
    assert.equal(text(key(box, 'needs-count')), '1');
    assert.ok(!key(box, 'needs-none'));
    assert.ok(!key(page, 'needs-notes'), 'not folded');
    assert.equal(nodes(page).filter(n => n.attrs?.['data-key'] === 'need-sync:deleted:t9').length, 1, 'once');
  }
});
