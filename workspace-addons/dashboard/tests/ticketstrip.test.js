'use strict';
// Owner feedback 14 Nov (sweep d-ticket-states, f-ticket-check): one header strip in every state, one word for the
// review state, "What the helper did", compact Done properties.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.js'), 'utf8');
const startSource = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/start.js'), 'utf8');  // the one Start button (ORCH-475)
const helpers = require('../src/orch_dashboard/web/helpers.js');
const kit = {}; vm.runInContext(fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/date.js'), 'utf8'), vm.createContext({window:kit}));
const h = (tag, attrs = {}, ...children) => { const n = {tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false)}; n.append = (...c) => n.children.push(...c); n.dataset = {}; n.setAttribute = () => {}; n.addEventListener = () => {}; n.classList = {add(){}, remove(){}}; return n; };
const nodes = n => n && typeof n === 'object' ? [n, ...(n.children || []).flatMap(nodes)] : [];
const text = n => !n ? '' : typeof n === 'string' ? n : (n.children || []).map(text).join('');
function ctx(extra = {}) {
  const c = {window:{DashHelpers:helpers, orch:{}, UI:{...kit.UI, ...require('./kit_state.js'), statusIcon:name => h('svg', {className:'st ' + name})}}, document:{addEventListener(){}}, addEventListener(){}, h, locks:new Set(),
    array:v => Array.isArray(v) ? v : [], iconEl:n => n, clean:v => String(v ?? ''), name:v => String(v || '').replace(/^(human|agent):/, ''),
    el:(tag, cls, t) => h(tag, {className:cls}, t), fragment:(...children) => h('fragment', {}, children),
    card:(key, title, suffix, children) => h('section', {'data-key':key}, title, suffix, children), emptyRow:t => h('p', {}, t),
    questions:t => (t.questions || []).filter(q => q.answer == null), capitalise:v => v, date:v => String(v || ''), dueText:t => String(t.due || ''), time:v => kit.UI.stamp(v), ticketTabs:new Map(), addons:() => [], tickets:() => [], ticketsAndDropped:extra.tickets || (() => []), ticketOf:() => null,
    statusChip:() => h('span', {}, 'x'), chip:t => h('span', {}, t), href:id => '#ticket/' + id, MOVE_CHOICES:[], moveTicket(){}, button:label => h('button', {}, label), loadArtifacts(){}, ticketArtifactPreview:() => null, agentBar:() => null,
    surface:v => v, inlineField:(t, f) => h('span', {}, String(t[f] ?? '')), ticketHistoryPanel:() => null, artifactsPanel:() => null, ticketParts:() => null, taskRows:() => null, addTaskRow:() => null, 
    linksCard:() => null, fieldSections:() => null, selectTicketTab(){}, ticketLinks:() => null, addonRows:() => null, mountQuestion(){}, state:{runs:{}}, snapshot:false, repeatsAddon:() => null, act:async () => ({ok:true}),
    fetch:() => new Promise(() => {}), ...extra};
  vm.createContext(c); vm.runInContext(source, c); vm.runInContext(startSource, c); return c;
}
const base = {id:'t_one', title:'Update the opening hours', owner:'human:Anna', created_at:'2026-11-02T08:15:00Z', updated_at:'2026-11-14T10:32:00Z', questions:[]};
const STATES = [
  ['todo', {status:'open'}, {}, /Not started/],
  ['working', {status:'active', sessions:[{id:'s'}]}, {runs:{t_one:{running:true}}}, /Working/],
  ['needs', {status:'waiting', questions:[{id:'q1', text:'Which opening time on Saturday?'}]}, {}, /^(?!.*Which opening time).*Waiting for your answer/],
  ['check', {status:'review'}, {}, /The helper is finished\. Your turn: look at the result\./],
  ['done', {status:'done', done_at:'2026-11-14T11:05:00Z', history:[{at:'2026-11-14T11:05:00Z', by:'human:Severin', text:'Status review -> done'}], checklist:[{id:'c1', text:'Read the page', done:true}, {id:'c2', text:'Changed 3 lines', done:true}, {id:'c3', text:'Skipped bit', wont_do:true}]}, {}, /Done .*checked by Severin/],
];
for (const [pill, patch, run, sentence] of STATES) {
  test('header strip, state ' + pill + ': one pill, one sentence, no stepper', () => {
    const c = ctx({state:{runs:run.runs || {}}});
    const tree = c.detail({...base, ...patch});
    const strip = nodes(tree).find(n => /(^| )strip( |$)/.test(n.attrs.className || ''));
    assert.ok(strip, 'a header strip');
    assert.equal(nodes(strip).filter(n => /(^| )pill( |$)/.test(n.attrs.className || '')).length, 1);
    assert.ok(nodes(strip).some(n => new RegExp('(^| )pill (.* )?' + pill + '( |$)').test(n.attrs.className || '')), 'pill ' + pill);
    assert.match(text(strip), sentence);
    // as in the mockup: unboxed, the number and the state in one line above the title (not a pill column beside it)
    assert.match(strip.attrs.className, /(^| )strip-plain( |$)/);
    const line = nodes(strip).find(n => /(^| )strip-kicker( |$)/.test(n.attrs.className || ''));
    assert.ok(nodes(line).some(n => /(^| )pill( |$)/.test(n.attrs.className || '')), 'the pill sits in the line above the title');
    assert.equal(nodes(strip).find(n => n.tag === 'h1').attrs.className.split(' ')[0], 't-title');
    const all = JSON.stringify(tree);
    assert.doesNotMatch(all, /stepper|Ticket progress/);
    assert.doesNotMatch(all, /Your helper (is|asks|finished|paused)/, 'the actor is just "Helper"');
    assert.ok(nodes(strip).filter(n => n.tag === 'button' && /(^| )primary( |$)/.test(n.attrs.className || '')).length <= 1, 'one main action');
  });
}
test('ORCH-2140 W4: one Result card, result first, Close it + Keep working under it; none in the strip, no Start', () => {
  const c = ctx();
  const tree = c.detail({...base, status:'review', summary:'Hours now read 08:00-18:00.', checklist:[{id:'c1', text:'Read the page', done:true}]});
  const strip = nodes(tree).find(n => /(^| )strip( |$)/.test(n.attrs.className || ''));
  const labels = nodes(strip).filter(n => n.tag === 'button').map(text);
  assert.ok(!labels.includes('Close it') && !labels.includes('Keep working'), 'the verdict is not repeated in the header');
  assert.ok(!nodes(strip).some(n => n.attrs?.['data-key'] === 'ticket-start'), 'Send back is the way on, not a second start');
  assert.doesNotMatch(JSON.stringify(tree), /Ask for changes|Your review/);
  const cards = nodes(tree).filter(n => /review-card/.test(n.attrs.className || ''));
  assert.equal(cards.length, 1);
  const result = cards[0], inside = nodes(result);
  assert.match(text(result), /Result/);
  assert.match(text(result), /In short/);
  assert.match(text(result), /1 of 1 task done.*Open tasks/, 'O-12: one tasks line, the list is on the Tasks tab');
  const order = key => inside.findIndex(n => key(n));
  const short = order(n => typeof n.children?.[0] === 'string' && /In short/.test(n.children.join(''))), did = order(n => n.attrs?.['data-key'] === 'overview-tasks-t_one');
  const buttons = inside.filter(n => n.tag === 'button' && /^(Close it|Keep working)$/.test(text(n)));
  assert.deepEqual(buttons.map(text), ['Close it', 'Keep working']);
  assert.ok(short >= 0 && short < did && did < inside.indexOf(buttons[0]), 'result first, buttons last');
  assert.ok(!nodes(tree).some(n => /helper-did/.test(n.attrs?.className || '')), 'no second "What the helper did" card');
});
test('Start, Answer, Stop and Reopen are the main actions of their states', () => {
  const c = ctx({state:{runs:{t_one:{running:true}}}});
  const label = (patch, st) => { const cc = st ? ctx({state:st}) : ctx(); const strip = nodes(cc.detail({...base, ...patch})).find(n => /(^| )strip( |$)/.test(n.attrs.className || '')); return nodes(strip).filter(n => n.tag === 'button').map(text); };
  assert.ok(label({status:'open'}).includes('Start helper'));
  assert.ok(!label({status:'waiting', questions:[{id:'q', text:'?'}]}).includes('Answer'), 'ORCH-2140 W3: answered in its card only');
  assert.ok(label({status:'done'}).includes('Reopen'));
  assert.ok(c.detail);
});
test('Done: the tasks are one line on the Overview; Properties are compact', () => {
  const c = ctx();
  const done = STATES[4][1];
  const tree = c.detail({...base, ...done, done_when:'The website shows the new hours.'});
  // O-07 / O-12 (owner, 28 Nov): no "What the helper did" card; the tasks are one line, the list is on the Tasks tab
  assert.ok(!nodes(tree).some(n => /helper-did/.test(n.attrs.className || '')));
  const did = nodes(tree).find(n => n.attrs?.['data-key'] === 'overview-tasks-t_one');
  assert.match(text(did), /^2 of 2 tasks done1 won't doOpen tasks$/);
  assert.doesNotMatch(text(nodes(tree).find(n => n.attrs?.id === 'ticket-panel-overview')), /Read the page|Skipped bit/);
  const props = nodes(tree).find(n => n.tag === 'aside' && /properties/.test(n.attrs.className || ''));
  assert.doesNotMatch(text(props), /What happens next|Updated/);
  // ORCH-581: created and finished are one quiet line at the foot of the rail
  const stamp = nodes(tree).find(n => /^ticket-stamp-/.test(n.attrs?.['data-key'] || ''));
  assert.match(text(stamp), /finished/);
  assert.doesNotMatch(text(stamp), /updated/);
});

test('G2: a quiet ticket shows one line, "Quiet since" replaces "Updated"', () => {
  const c = ctx({state:{runs:{}}, now:() => new Date('2026-11-14T18:00:00Z')});
  const tree = c.detail({...base, status:'active', quiet_since:'2026-11-14T10:32:00Z'});
  const sentence = nodes(tree).find(n => n.attrs?.['data-key'] === 'ticket-sentence');
  assert.match(text(sentence), /^Quiet since .+\.$/);
  assert.doesNotMatch(text(sentence), /Updated/);
});

test('ORCH-415/3735: In progress with no helper says so in the pill and the line; the start is the filled next step with its cost; one start button (ORCH-1466)', () => {
  const c = ctx({state:{runs:{}}});
  const tree = c.detail({...base, status:'active', model:{name:'opus', by:'orch'}, estimate:{minutes:30, cost:1.2}});
  const all = nodes(tree), sentence = all.find(n => n.attrs?.['data-key'] === 'ticket-sentence');
  assert.equal(text(sentence), 'No helper is working on it right now.');
  assert.match(text(all.find(n => /^status-/.test(n.attrs?.['data-key'] || ''))), /In progress/);
  const go = nodes(all.find(n => n.attrs?.['data-key'] === 'ticket-start')).find(n => n.attrs?.['data-start'] === 'main');
  assert.match(go.attrs.className, /\bprimary\b/);
  // the cheaper model is picked in the Start choice behind the caret, never a second start button beside it
  assert.ok(!all.find(n => n.attrs?.['data-key'] === 'ticket-start-cheaper'));
  const again = nodes(c.detail({...base, status:'active', sessions:[{id:'s1'}], model:{name:'opus', by:'orch'}}));
  assert.ok(!again.some(n => n.tag === 'button' && /on Sonnet/.test(text(n))), 'no Continue on Sonnet');
  assert.equal(text(all.find(n => n.attrs?.['data-key'] === 'ticket-start-cost')), 'On Opus · estimate about $1.20');
  assert.equal(all.filter(n => n.tag === 'button' && /\bprimary\b/.test(n.attrs?.className || '')).length, 1, 'one filled button');
});

test('ORCH-415: a helper that may be stuck never reads "No helper"; no plain start beside Start anyway', () => {
  const c = ctx({state:{runs:{t_one:{running:false, state:'maybe-stale', claim:{agent:'claude'}}}}});
  const all = nodes(c.detail({...base, status:'active', model:{name:'opus', by:'orch'}}));
  assert.doesNotMatch(text(all.find(n => n.attrs?.['data-key'] === 'ticket-sentence')), /No helper/);
  assert.ok(!all.find(n => n.attrs?.['data-key'] === 'ticket-start'), 'no plain Continue while it may be stuck');
});

test('ORCH-3735: a Done ticket offers Reopen, no start, no cost line or cheaper choice; Sonnet has no cheaper choice', () => {
  const c = ctx({state:{runs:{}}});
  const done = nodes(c.detail({...base, status:'done', model:{name:'opus', by:'orch'}}));
  assert.ok(done.find(n => n.attrs?.['data-key'] === 'ticket-reopen'));
  assert.ok(!done.find(n => n.attrs?.['data-key'] === 'ticket-start'));
  assert.ok(!done.find(n => n.attrs?.['data-key'] === 'ticket-start-cheaper'));
  assert.ok(!done.find(n => n.attrs?.['data-key'] === 'ticket-start-cost'));
  const sonnet = nodes(c.detail({...base, status:'active', model:{name:'sonnet', by:'orch'}}));
  assert.ok(sonnet.find(n => n.attrs?.['data-key'] === 'ticket-start-cost'));
  assert.ok(!sonnet.find(n => n.attrs?.['data-key'] === 'ticket-start-cheaper'));
});

test('ORCH-415/2155: the cost is a line under the title, named by the start button for screen readers', () => {
  const c = ctx({state:{runs:{}}});
  const all = nodes(c.detail({...base, status:'active', model:{name:'opus', by:'orch'}}));
  const cost = all.find(n => n.attrs?.['data-key'] === 'ticket-start-cost');
  assert.equal(cost.attrs.id, 'start-cost-t_one');
  const text_ = all.find(n => /ticket-strip-text/.test(n.attrs?.className || ''));
  assert.ok(nodes(text_).includes(cost), 'under the title, not in the bar');
  assert.match(source, /querySelector\?\.\('\[data-start="main"\]'\)\?\.setAttribute\('aria-describedby', 'start-cost-' \+ t\.id\)/);
});

test('ORCH-2140 W3: Needs you shows the question once (in its card); the strip says since when it waits', () => {
  const c = ctx({state:{runs:{t_one:{claim:{agent:'manager', label:'Manager'}}}}});
  const tree = c.detail({...base, status:'waiting', questions:[{id:'q1', text:'Build the new card look?', asked_at:'2026-11-14T10:00:00Z'}], checklist:[{id:'c1', text:'Draw the card'}]});
  const strip = nodes(tree).find(n => /(^| )strip( |$)/.test(n.attrs.className || ''));
  assert.match(text(strip), /Waiting for your answer/);
  assert.doesNotMatch(text(strip), /Build the new card look|asks:/);
  const after = nodes(tree).find(n => n.attrs?.['data-key'] === 'after-answer-t_one');
  assert.match(text(after), /One click answers, and you can undo it\. A helper picks your answer up on its next run and goes on with “Draw the card”\./);
});
test('ORCH-6913: a question another workspace asks promises no undo and no helper: the answer goes out', () => {
  const tree = ctx({state:{runs:{}}}).detail({...base, status:'waiting', questions:[{id:'q1', kind:'relay:question', text:'What would you change? Kitchen asks. Your answer goes to Kitchen.', asked_at:'2026-11-14T10:00:00Z'}]});
  assert.ok(!nodes(tree).some(n => n.attrs?.['data-key'] === 'after-answer-t_one'));
  assert.match(text(tree), /Your answer goes to Kitchen/);
});
// ORCH-235 (bug hunt 17 Nov): one word per state, a move by a person never says a helper ran, an epic offers Done.
const stripOf = (c, t) => nodes(c.detail({...base, ...t})).find(n => /(^| )strip( |$)/.test(n.attrs.className || ''));
test('a wait for a date reads Waiting with its date and reason, never Needs you', () => {
  const c = ctx();
  const strip = stripOf(c, {status:'waiting', waiting_on:{kind:'time', until:'2030-01-07T08:00:00Z', ref:'The price list'}});
  assert.ok(nodes(strip).some(n => /(^| )pill (.* )?todo( |$)/.test(n.attrs.className || '')));
  assert.match(text(strip), /Waiting/);
  assert.match(text(strip), /Waits until .*2030.* · The price list\./);
  assert.doesNotMatch(text(strip), /Needs you/);
  const none = stripOf(c, {status:'waiting', waiting_on:null});
  assert.match(text(none), /Waiting, with no date or reason given\./);
  const asks = stripOf(c, {status:'waiting', waiting_on:{kind:'question', ref:'q1'}, questions:[{id:'q1', text:'Which day?'}]});
  assert.match(text(asks), /Needs you/);
});
test('a ticket a person moved to Review says who moved it, not that a helper finished', () => {
  const c = ctx();
  const byHand = stripOf(c, {status:'review', history:[{at:'2026-11-17T12:59:00Z', by:'human:Anna', text:'Patched status (status ready -> review)'}]});
  assert.match(text(byHand), /Moved to Review by Anna/);
  assert.doesNotMatch(text(byHand), /helper is finished/);
  const byHelper = stripOf(c, {status:'review', history:[{at:'2026-11-17T12:59:00Z', by:'agent:claude', text:'Status active -> review'}]});
  assert.match(text(byHelper), /The helper is finished/);
});
test('a ticket the Reviewer left for the person says the same plain reason as Home (ORCH-1835)', () => {
  const row = {id:'core:unsure:t_one', kind:'reviewer:unsure', ticket:'t_one', since:'2026-11-24T03:46:10Z',
    short:'Release pull request #2746 waits for your merge into main.', text:'X. Look at the result: Close it if it is right, or press Keep working.'};
  const c = ctx({needsList:() => [row, {kind:'reviewer:unsure', ticket:'t_other', short:'Not this one.'}]});
  const said = text(stripOf(c, {status:'review'}));
  assert.match(said, /The helper is finished\. Your turn: look at the result\. Release pull request #2746 waits for your merge into main\./);
  assert.doesNotMatch(said, /Not this one|Look at the result/);
  assert.doesNotMatch(text(stripOf(ctx({needsList:() => []}), {status:'review'})), /Release/);
});
test('an epic whose sub-tickets are all done offers Mark Done; with one open it does not', () => {
  const kids = s => [{id:'t_k1', parent:'t_one', status:'done', title:'A'}, {id:'t_k2', parent:'t_one', status:s, title:'B'}];
  let moved = null;
  const c = ctx({tickets:() => kids('done'), moveTicket:(id, status) => { moved = [id, status]; }});
  const strip = stripOf(c, {status:'ready', epic:true, sessions:[{id:'s'}]});
  assert.match(text(strip), /All 2 sub-tickets are done/);
  const mark = nodes(strip).find(n => n.tag === 'button' && text(n) === 'Mark Done');
  assert.ok(mark, 'a Mark Done button'); mark.onclick();
  assert.deepEqual(moved, ['t_one', 'done']);
  const open = stripOf(ctx({tickets:() => kids('active')}), {status:'ready', epic:true, sessions:[{id:'s'}]});
  assert.ok(!nodes(open).some(n => n.tag === 'button' && text(n) === 'Mark Done'));
});
test('Reopen puts a Done ticket back in To do, not Working', () => {
  let moved = null;
  const c = ctx({moveTicket:(id, status) => { moved = status; }});
  nodes(stripOf(c, {status:'done'})).find(n => n.tag === 'button' && text(n) === 'Reopen').onclick();
  assert.equal(moved, 'ready');
});
test('ORCH-2155: Actions > Move to offers every place, Waiting and Superseded ask more (…), the lane it is in is ticked', () => {
  const c = ctx({MOVE_CHOICES:helpers.MOVE_CHOICES});
  const all = nodes(c.detail({...base, status:'ready'}));
  const menu = all.find(n => n.attrs['data-key'] === 'ticket-menu-t_one');
  const moves = nodes(menu).filter(n => /^ticket-move-/.test(n.attrs['data-key'] || ''));
  assert.deepEqual(moves.map(n => n.attrs['data-key']), ['open', 'ready', 'active', 'blocked', 'review', 'done', 'dropped', 'superseded'].map(l => 'ticket-move-' + l));
  assert.deepEqual(moves.filter(n => n.attrs['aria-checked'] === 'true').map(n => n.attrs['data-key']), ['ticket-move-ready']);
  assert.ok(moves.every(n => n.attrs.role === 'menuitemradio'));
  // O-11 (28 Nov): the current state says so and is ticked; the two that ask more say what they ask, in place of "…"
  assert.deepEqual(moves.map(text), ['Backlog', 'To do · Current statecheck', 'Working', 'Waiting · Asks when and why', 'Review', 'Done', "Won't do", 'Superseded · Asks which ticket replaces it']);
  // the state word above the title opens the same list (a second way in)
  const pill = all.find(n => n.attrs['data-key'] === 'ticket-pill-menu-t_one');
  assert.equal(pill.tag, 'details');
  assert.equal(nodes(pill).filter(n => /^pill-move-/.test(n.attrs['data-key'] || '')).length, 8);
});
test('ORCH-2155: This ticket holds Copy link, Make a copy, Add a sub-ticket, Repeat… and (small screens) Properties', () => {
  const c = ctx({MOVE_CHOICES:helpers.MOVE_CHOICES, repeatsAddon:() => ({name:'automation'})});
  const menu = nodes(c.detail({...base, status:'done'})).find(n => n.attrs['data-key'] === 'ticket-menu-t_one');
  assert.ok(menu, 'a Done ticket keeps its Actions');
  const group = nodes(menu).find(n => n.attrs['aria-label'] === 'This ticket');
  const items = nodes(group).filter(n => n.attrs.role === 'menuitem');
  assert.deepEqual(items.map(n => n.attrs['data-key']), ['ticket-copy-link', 'ticket-make-copy', 'ticket-add-sub', 'ticket-repeat', 'props-open-t_one']);
  assert.deepEqual(items.map(text), ['linkCopy link', 'copyMake a copy', 'plusAdd a sub-ticket', 'refreshRepeat…', 'cardsProperties']);
  assert.match(items[4].attrs.className, /narrow-only/);
  assert.equal(text(nodes(menu).find(n => n.tag === 'summary')), 'Actionschevron-down');
});
test('ORCH-2155: Make a copy writes a new ticket with the same words and open tasks, then opens it', async () => {
  const sent = [];
  const src = {...base, status:'review', note:'Saturday too', done_when:'The site shows it', due:'2026-11-30', checklist:[{id:'c1', text:'Read the page', done:true}, {id:'c2', text:'Change the hours'}]};
  const c = ctx({act:async (op, args) => { sent.push([op, args]); return op === 'ticket.new' ? {ok:true, state:{created:{id:'t_new'}}} : {ok:true}; }, ticketOf:() => src, changeError:() => 'x'});
  c.location = {hash:'', href:'http://x/'};
  c.window.orch.toast = () => {};
  await c.ticketMakeCopy(src);
  assert.deepEqual(JSON.parse(JSON.stringify(sent)), [['ticket.new', {title:'Update the opening hours (copy)', note:'Saturday too', done_when:'The site shows it', owner:'human:Anna', due:'2026-11-30'}],
    ['check.add', {ticket:'t_new', text:'Read the page'}], ['check.add', {ticket:'t_new', text:'Change the hours'}]]);
  assert.equal(c.location.hash, '#ticket/t_new');
});
test('waitWords: a date with a reason, another ticket, the outside, nothing', () => {
  const w = (waiting_on, all) => helpers.waitWords({waiting_on}, all || [], v => 'at ' + v);
  assert.equal(w({kind:'time', until:'X', ref:'The price list'}), 'Waits until at X · The price list');
  assert.equal(w({kind:'time', until:'X'}), 'Waits until at X');
  assert.equal(w({kind:'ticket', ref:'t_abc123'}, [{id:'t_abc123', key:'DM-4'}]), 'Waits for DM-4');
  assert.equal(w({kind:'external', ref:'the supplier'}), 'Waits: the supplier');
  assert.equal(w(null), '');
  // ORCH-2523: a passed time reads as due now
  assert.equal(w({kind:'time', until:'2020-01-01T09:00:00Z'}), 'Due now, set for at 2020-01-01T09:00:00Z');
  assert.equal(w({kind:'time', until:'2999-01-01T09:00:00Z'}), 'Waits until at 2999-01-01T09:00:00Z');
  // ORCH-3774: no helper started because it is signed out: the core's one line, never "could not start"
  const signin = 'Waits for the sign-in: Codex is not signed in yet';
  assert.equal(w({kind:'external', ref:signin, signin:true}), signin);
  assert.equal(helpers.startFailure({status:'waiting', waiting_on:{kind:'external', ref:signin, signin:true}}, null, {}), null);
  // ORCH-4159 (e2e r12 #6): the helper that ran and stopped, as its person wrote it; never the chosen one, never capitalised
  const own = {agents:[{name:'r12fake', label:'r12fake', chosen:true}, {name:'r12crash', label:'r12crash'}]};
  const crashed = {status:'waiting', waiting_on:{kind:'external', ref:'The agent stopped before it got going: exit code 3', start:true, agent:'r12crash'}};
  assert.equal(helpers.startFailure(crashed, null, own).text, 'r12crash could not start: it stopped right away');
  assert.equal(helpers.startFailure({...crashed, waiting_on:{...crashed.waiting_on, agent:undefined}}, null, own).text, 'r12fake could not start: it stopped right away');
  assert.equal(helpers.agentLabel({}, {agent:'codex'}), 'Codex');
});
test('ORCH-255/475/3735: a start (Continue, or Start helper with no earlier session) is on the ticket page in every open state but Review while no helper runs', () => {
  const label = (patch, st) => { const cc = st ? ctx({state:st}) : ctx(); const strip = nodes(cc.detail({...base, ...patch})).find(n => /(^| )strip( |$)/.test(n.attrs.className || '')); return nodes(strip).filter(n => n.tag === 'button').map(text); };
  // ORCH-483 (owner): with no earlier session there is nothing to continue, so the one Start button says Start helper
  assert.ok(label({status:'waiting', questions:[{id:'q', text:'?'}]}).includes('Start helper'), 'Needs you');
  // ORCH-2140 W4 (owner accepted draft A): in Review the way on is Send back under the Result card, not a start
  assert.ok(!label({status:'review', sessions:[{id:'s'}]}).includes('Continue'), 'Review');
  for (const status of ['done', 'dropped']) {
    const closed = label({status, sessions:[{id:'s'}]});
    assert.ok(closed.includes('Reopen') && !closed.includes('Continue') && !closed.includes('Start helper'), status + ': Reopen, no start (ORCH-3735)');
  }
  assert.ok(label({status:'waiting', sessions:[{id:'s'}], waiting_on:{kind:'time', until:'2030-01-07T08:00:00Z'}}).includes('Continue'), 'Waiting on a time (ORCH-435)');
  assert.ok(label({status:'waiting', sessions:[{id:'s'}], waiting_on:null}).includes('Continue'), 'Waiting on nothing (ORCH-435)');
  assert.ok(label({status:'active', sessions:[{id:'s'}]}).includes('Continue'), 'active, helper not running');
  const todo = label({status:'open'});
  assert.ok(todo.includes('Start helper') && !todo.includes('Continue'), 'To do keeps Start helper only');
  assert.ok(!label({status:'active', sessions:[{id:'s'}]}, {runs:{t_one:{running:true}}}).includes('Continue'), 'no Continue while a helper runs');
});
test('ORCH-255: a passed wake time on Home has a Continue button, not a command', () => {
  assert.deepEqual(helpers.needAction({kind:'overdue-wait', ticket:'t_one', tone:'warn'}), {label:'Continue', kind:'run'});
  assert.equal(helpers.needAction({kind:'overdue-wait'}).label, 'Open');
});
// ORCH-742 (look B): Prepare on a saved ticket: the sentence, the Prepared word, What I found folded, Could not open.
const sentenceOf = tree => nodes(tree).find(n => n.attrs['data-key'] === 'ticket-sentence');
test('Prepare: Preparing line with Start still there, not the live Working header', () => {
  const c = ctx({state:{runs:{t_one:{running:true, alive:true, claim:{mode:'live', prepare:true}}}}});
  const tree = c.detail({...base, status:'open', sessions:[{id:'s'}], prepare:{state:'preparing', at:'2026-11-19T09:40:00Z'}});
  const s = sentenceOf(tree);
  assert.equal(text(s), 'Preparing: reading the links and filling in the ticket.');
  assert.ok(nodes(s).some(n => n.attrs.className === 'spinner'));
  assert.ok(!nodes(nodes(tree).find(n => /(^| )strip( |$)/.test(n.attrs.className || ""))).some(n => n.attrs['data-key'] === 'ticket-kicker'), 'no Working header while it prepares');
  assert.ok(nodes(tree).some(n => n.attrs['data-key'] === 'ticket-start'), 'Start stays');
});
test('Prepare: Prepared mark, Not prepared yet, In line; none of it once the ticket left Backlog', () => {
  const c = ctx();
  const prepared = sentenceOf(c.detail({...base, status:'open', sessions:[{id:'s'}], prepare:{state:'prepared', at:'2026-11-19T09:41:00Z'}}));
  assert.match(text(prepared), /^☰ Prepared .+\. Press Continue to begin\.$/, 'the sentence names the button: Continue after an earlier session (ORCH-1696)');
  assert.equal(nodes(prepared).find(n => n.attrs['data-key'] === 'prepared-mark').attrs.title, 'Described by the helper, not checked');
  assert.equal(text(sentenceOf(c.detail({...base, status:'open', prepare:{state:'not_prepared', at:'x'}}))), 'Not prepared yet. Start still works.');
  assert.equal(text(sentenceOf(c.detail({...base, status:'open', prepare:{state:'waiting', at:'x'}}))), 'In line to be prepared. Start still works.');
  assert.doesNotMatch(text(sentenceOf(c.detail({...base, status:'review', prepare:{state:'prepared', at:'x'}}))), /Prepared/);
  assert.match(text(sentenceOf(c.detail({...base, status:'open', prepare:{state:'odd'}}))), /^Your helper begins when you press Start helper\.$/);  // 'Not started' is the word above the title (ORCH-2149)
});
test('Prepare waiting for the helper sign-in (ORCH-3774): one plain line, no Start still works, no spinner', () => {
  const c = ctx();
  const why = 'Waits for the sign-in: Codex is not signed in yet';
  const s = sentenceOf(c.detail({...base, status:'open', prepare:{state:'waiting', at:'x', signin:true, why}}));
  assert.equal(text(s), why + '.');
  assert.ok(!nodes(s).some(n => n.attrs.className === 'spinner'));
  assert.equal(text(sentenceOf(c.detail({...base, status:'open', prepare:{state:'waiting', at:'x', why}}))), 'In line to be prepared. Start still works.', 'only the sign-in flag changes the line');
});
test('ORCH-4886: the sign-in is said once: under the greyed Start with its Sign in, not in the line under the title too', () => {
  const codex = {name:'codex', label:'Codex', kind:'login', state:'renew', worked:false, helper:'codex', chosen:true, renew:true};
  const c = ctx({state:{runs:{}, logins:{items:[codex]}, settings:{agents:[{name:'codex', label:'Codex', found:true, chosen:true}]}}, signInAction:(item, key) => h('button', {'data-key':key}, 'Sign in')});
  const why = 'Waits for the sign-in: Codex is not signed in yet';
  for (const patch of [{status:'open', prepare:{state:'waiting', at:'x', signin:true, why}},
    {status:'waiting', sessions:[{id:'s'}], waiting_on:{kind:'external', ref:why, signin:true}}]) {
    const tree = c.detail({...base, ...patch}), strip = text(nodes(tree).find(n => /(^| )strip( |$)/.test(n.attrs.className || '')));
    assert.equal(sentenceOf(tree), undefined, patch.status);
    assert.equal(strip.match(/not signed in yet/g).length, 1, strip);
    assert.match(strip, /Your helper is not signed in yet\. Helpers start no new work until you sign in\.Sign in/);
  }
  assert.ok(sentenceOf(c.detail({...base, status:'waiting', waiting_on:{kind:'external', ref:'the supplier'}})), 'another wait keeps its line');
});
test('ORCH-4992: while Start is greyed (helper not signed in) no line under the title says to press it', () => {
  const codex = {name:'codex', label:'Codex', kind:'login', state:'renew', worked:false, helper:'codex', chosen:true, renew:true};
  const line = (state, patch) => text(sentenceOf(ctx({state}).detail({...base, ...patch})));
  const out = {runs:{}, logins:{items:[codex]}}, ok = {runs:{}, logins:{items:[{...codex, state:'works'}]}};
  const done = [{id:'c1', text:'Read the page', done:true}, {id:'c2', text:'Change it'}], sent = [{id:'c1', text:'Use the new logo', origin:'change_request'}];
  for (const [patch, off, on] of [
    [{status:'open'}, 'No helper has worked on it yet.', 'Your helper begins when you press Start helper.'],
    [{status:'ready'}, 'Not started. No helper has worked on it yet.', 'Not started. Your helper begins when you press Start helper.'],
    [{status:'ready', checklist:done}, 'No helper is working on it right now.', 'No helper is working on it right now. Press Start helper to go on.'],
    [{status:'ready', sessions:[{id:'s'}], checklist:sent}, 'Sent back. Your helper makes a new version when it starts.', 'Sent back. Your helper makes a new version when it starts; press Continue to begin now.'],
    [{status:'open', prepare:{state:'not_prepared', at:'x'}}, 'Not prepared yet.', 'Not prepared yet. Start still works.'],
    [{status:'open', prepare:{state:'waiting', at:'x'}}, 'In line to be prepared.', 'In line to be prepared. Start still works.'],
  ]) {
    assert.equal(line(out, patch), off);
    assert.equal(line(ok, patch), on);
  }
  assert.match(line(out, {status:'open', prepare:{state:'prepared', at:'2026-11-19T09:41:00Z'}}), /^☰ Prepared [^.]+\.$/);
});
test('What I found: folded line with counts, sources with web links only, Could not open in sight with one action', () => {
  const c = ctx();
  const found = {sources:[{name:'MKT-214 Spring newsletter', link:'https://acme.example/browse/MKT-214', opened:true, lines:'One mail with the garden range.'},
    {name:'Old notes', link:'javascript:alert(1)', opened:true, lines:'Same list.'},
    {name:'Email from Anna', opened:false, why:'No mail connection is set up.'}], facts:['For 1,400 shop customers'], at:'2026-11-19T09:41:00Z'};
  c.tcHash = id => '#chat/' + id;
  const tree = c.detail({...base, status:'open', description:'Spring newsletter', found});
  const fold = nodes(tree).find(n => n.attrs['data-key'] === 'found');
  assert.equal(fold.tag, 'details');
  assert.equal(fold.attrs.open, undefined, 'folded at first');
  const summary = text(fold.children[0]);
  assert.match(summary, /What I found2 sources read! 1 could not be opened/);
  const links = nodes(fold).filter(n => n.tag === 'a').map(n => n.attrs.href);
  assert.deepEqual(links, ['https://acme.example/browse/MKT-214']);
  const closed = nodes(tree).find(n => n.attrs['data-key'] === 'found-closed');
  assert.match(text(closed), /Email from Anna.*Attach it.*No mail connection/);
  assert.equal(nodes(closed).find(n => text(n) === 'Attach it' && n.tag === 'a').attrs.href, '#chat/t_one', 'O-07: files are added in the ticket chat, the Overview has no write box');
  assert.ok(!nodes(fold).some(n => n.attrs['data-key'] === 'found-closed'), 'Could not open is outside the fold');
  assert.equal(nodes(c.detail({...base, status:'open', found:{sources:[], facts:[]}})).find(n => n.attrs['data-key'] === 'found'), undefined);
});

test('one start button (ORCH-1466), owner draft A (ORCH-2155): Open in Live first in the bar, then the start, Ticket chat, Actions', () => {
  const focus = t => h('button', {'data-key':'live-session-btn'}, 'Start in Focus');
  const chat = () => h('a', {'data-key':'ticket-open-chat'}, 'Ticket chat');
  const all = nodes(ctx({state:{runs:{}}, liveFocusButton:focus, liveLayerName:() => 'Live', ticketChatButton:chat}).detail({...base, status:'active', model:{name:'opus', by:'orch'}}));
  const bar = all.find(n => n.attrs?.['data-key'] === 'ticket-actions');
  assert.match(bar.attrs.className, /\bbtn-bar\b/, 'the master bar: one grid');
  assert.ok(!nodes(bar).some(n => n.attrs?.['data-key'] === 'live-session-btn'), 'no Start in Focus beside the start');
  assert.equal(nodes(bar).filter(n => n.attrs?.['data-start'] === 'main').length, 1, 'one start button');
  const cells = bar.children.map(n => n.attrs['data-key']);
  assert.deepEqual(cells, ['ticket-open-layer', 'ticket-start', 'ticket-open-chat', 'ticket-menu-t_one']);
  assert.equal(text(bar.children[0]), 'targetOpen in Live');
  // ORCH-3735 (UX audit 10 Dec): the start is the next step, so it is the one filled button and Open in Live is outlined
  assert.match(bar.children[0].attrs.className, /\boutline\b/, 'Open in Live is outlined next to a start');
  assert.match(nodes(bar).find(n => n.attrs?.['data-start'] === 'main').attrs.className, /\bprimary\b/, 'the start is the one filled button');
  const off = nodes(ctx({state:{runs:{}}}).detail({...base, status:'active'}));
  assert.ok(!off.find(n => n.attrs?.['data-key'] === 'ticket-open-layer'), 'no Live button while the live layer is off');
  assert.ok(!off.some(n => n.attrs?.['aria-label'] === 'More ticket actions'), 'no "⋯" anywhere');
});

// ORCH-1696: the sentence names the Start button it means, and one status word per state (as the tickets list says)
test('Sent back and paused: the sentence says the button\'s word, the pill says Changes asked / Paused', () => {
  const c = ctx();
  const stripOf = patch => nodes(c.detail({...base, ...patch})).find(n => /(^| )strip( |$)/.test(n.attrs.className || ''));
  const pillOf = strip => text(nodes(strip).find(n => /^status-/.test(n.attrs?.['data-key'] || ''))).replace(/chevron-down$/, '');  // the pill opens the Move list
  const back = stripOf({status:'ready', sessions:[{id:'s'}], checklist:[{id:'c1', text:'Use the new logo', origin:'change_request'}]});
  assert.match(text(nodes(back).find(n => n.attrs?.['data-key'] === 'ticket-sentence')), /press Continue to begin now\.$/);
  assert.ok(nodes(back).some(n => n.tag === 'button' && text(n) === 'Continue'));
  assert.equal(pillOf(back), 'Changes asked');
  const paused = stripOf({status:'ready', sessions:[{id:'s'}]});
  assert.equal(pillOf(paused), 'Paused');
  const fresh = stripOf({status:'open'});
  // ORCH-2149: a just-saved ticket says "Not started" above the title (not the lane name), so the line does not say it again
  assert.equal(text(nodes(fresh).find(n => n.attrs?.['data-key'] === 'ticket-sentence')), 'Your helper begins when you press Start helper.');
  assert.equal(pillOf(fresh), 'Not started');
});
test('W-031 (B): Properties has every label above its value; a long Done when shows whole, no More and no Show more', () => {
  const seen = [];
  const c = ctx();
  c.window.UI.moreText = (t, o) => { seen.push(t); return h('div', {className:'more-text clamped'}, o.node, h('button', {}, 'Show more')); };
  const long = Array.from({length:20}, (_, i) => 'Line ' + (i + 1)).join('\n');
  const tree = nodes(c.detail({...base, status:'open', done_when:long, due:'2026-12-01', priority:'high', kind:{name:'bug'}, model:{name:'opus', by:'human:Anna'}, release:true, summary:long}));
  const props = tree.find(n => n.tag === 'aside' && /properties/.test(n.attrs.className || ''));
  const rows = nodes(props).filter(n => n.tag === 'div' && n.children.some(k => k.tag === 'dt')).map(n => [text(n.children.find(k => k.tag === 'dt')), n.attrs.className || '']);
  assert.deepEqual(rows, [['Release', ''], ['I review the result', ''], ['Owner', 'rail-long'], ['Due', 'rail-long'], ['Done when', 'rail-long'], ['Priority', 'rail-long'], ['Helper strength', 'rail-long'], ['Kind', 'rail-long']],
    'label above value on every row; a switch keeps its label beside it');
  const row = tree.find(n => n.attrs?.['data-key'] === 'prop-done-when-t_one');
  assert.match(text(row), /Line 20/, 'the whole text');
  assert.deepEqual(seen, [], 'nothing is cut to three lines, in Properties or in the summary');
  assert.ok(!nodes(props).some(n => n.tag === 'details' && !/props-add/.test(n.attrs.className || '')), 'the only menu is + Add');
  assert.doesNotMatch(text(props), /Show more|More$/);
});

// ORCH-1850: "Is anyone doing this now, and where did they stop?" A marked task is a handover, not a process.
const lunch = {...base, status:'active', checklist:[
  {id:'c1', text:'Ask the team who comes', done:true, evidence:[{type:'note', text:'Answers collected', at:'2026-11-14T10:00:00Z'}], summary:'Twelve people come.'},
  {id:'c2', text:'Find three places near the office', done:true, evidence:[{type:'note', text:'Linde, Rössli, Seegarten', at:'2026-11-14T10:20:00Z'}], summary:'Three places with a table on Friday.'},
  {id:'c3', text:'Book the table', state:'doing', by:'human:Anna', at:'2026-11-14T10:38:00Z'}]};
const results = {resultsHost:() => h('div', {'data-key':'results-host'}), ticketHostsOpenGroup:() => false};
const handoverCtx = st => { const c = ctx({...results, state:{settings:{agents:[{name:'claude', label:'Claude', chosen:true}, {name:'codex', label:'Codex'}]}, runs:{}, ...st}}); c.window.UI.result = {}; return c; };
const keyed = (all, k) => all.find(n => n.attrs?.['data-key'] === k);
const order = (all, ...keys) => keys.map(k => all.findIndex(n => n.attrs?.['data-key'] === k));

test('helper bar without a run appears on active tickets, never Review or Done', () => {
  for (const status of ['active', 'review', 'done']) {
    const all = nodes(handoverCtx({}).detail({...lunch, status}));
    assert.equal(Boolean(keyed(all, 'agent-bar')), status === 'active', status);
  }
});

test('ORCH-2149: a just-saved ticket says Not started above the title, not the lane name Backlog; the words are not said twice', () => {
  const saved = nodes(handoverCtx({}).detail({...lunch, status:'open', sessions:[], checklist:[]}));
  const pill = saved.find(n => /^status-open-/.test(n.attrs?.['data-key'] || ''));
  assert.match(text(pill), /Not started/); assert.doesNotMatch(text(pill), /Backlog/);
  assert.equal(text(keyed(saved, 'ticket-sentence')), 'Your helper begins when you press Start helper.');
  const todo = nodes(handoverCtx({}).detail({...lunch, status:'ready', sessions:[], checklist:[]}));
  assert.match(text(todo.find(n => /^status-ready-/.test(n.attrs?.['data-key'] || ''))), /To do/, 'a ticket in To do keeps its word');
  assert.equal(text(keyed(todo, 'ticket-sentence')), 'Not started. Your helper begins when you press Start helper.');
});

test('ORCH-1850: active task and no run: the bar names the last marked step and who marked it, never a helper that is not running', () => {
  const all = nodes(handoverCtx({}).detail(lunch));
  assert.equal(text(keyed(all, 'ticket-sentence')), 'No helper is working on it right now.');
  assert.equal(text(keyed(all, 'handover-step')), 'Last marked step · Book the table');
  assert.match(text(keyed(all, 'handover-source')), /^Marked by Anna · .+ · No helper run on record$/);
  assert.doesNotMatch(text(keyed(all, 'agent-bar')), /Claude/, 'the chosen helper is not named as if it ran');
  assert.ok(keyed(all, 'handover-activity'), 'the supporting event is one click away');
  // O-07 / O-12 (owner, 28 Nov): the tasks are one line that names the task in progress; the list is on the Tasks tab
  const progress = keyed(all, 'overview-tasks-t_one');
  assert.equal(text(keyed(nodes(progress), 'overview-task-now')), 'In progress: Book the table');
  assert.doesNotMatch(text(progress), /Working|helper is on/);
  assert.ok(!keyed(all, 'progress') && !keyed(all, 'results-widgets'));
  const [bar, prog] = order(all, 'agent-bar', 'overview-tasks-t_one');
  assert.ok(bar < prog, 'bar, then the tasks line');
});

test('ORCH-1850: a live run is the only "Working"; the step it is on says the helper works on it', () => {
  const c = handoverCtx({runs:{t_one:{running:true, claim:{agent:'codex'}, helper:{state:'working'}}}});
  const all = nodes(c.detail({...lunch, sessions:[{agent:'codex', id:'s1', last_used:'2026-11-14T10:40:00Z'}]}));
  assert.ok(!keyed(all, 'agent-bar') && !keyed(all, 'handover-step'), 'the header holds a running helper');
  assert.match(text(keyed(all, 'ticket-kicker')), /Working/);
  assert.equal(text(keyed(all, 'overview-task-now')), 'The helper is on: Book the table');
});

test('ORCH-1850: a paused or ended run says what the record says, by the helper that really ran', () => {
  const dead = nodes(handoverCtx({runs:{t_one:{running:false, state:'dead', claim:{agent:'codex'}}}}).detail(lunch));
  assert.match(text(keyed(dead, 'handover-source')), /Codex: the last run ended without finishing$/);
  assert.doesNotMatch(text(keyed(dead, 'overview-tasks-t_one')), /Working|helper is on/);
  const earlier = nodes(handoverCtx({}).detail({...lunch, sessions:[{agent:'codex', id:'s1', last_used:'2026-11-14T10:40:00Z'}]}));
  assert.match(text(keyed(earlier, 'handover-source')), /Codex last worked .+ ago$/);
  const paused = nodes(handoverCtx({}).detail({...lunch, status:'ready', sessions:[{agent:'codex', id:'s1', last_used:'2026-11-14T10:40:00Z'}]}));
  assert.match(text(keyed(paused, 'ticket-sentence')), /^Paused/);
  assert.doesNotMatch(text(keyed(paused, 'overview-tasks-t_one')), /Working|helper is on/);
  assert.equal(text(keyed(paused, 'handover-step')), 'Last marked step · Book the table');
  assert.match(text(keyed(paused, 'handover-source')), /Codex last worked/);
  // a mark under the computer's login reads as the person its earlier lines were stamped with, as Activity says
  const c = handoverCtx({});
  c.window.DashHelpers.setPersonNames({pr_aaaaaaaaaa:'Anna'});
  const login = {...lunch, history:[{by:'human:lume', at:'2026-11-14T10:20:00Z', text:'Check c2 done', person:'pr_aaaaaaaaaa'}],
    checklist:lunch.checklist.map(x => x.id === 'c3' ? {...x, by:'human:lume'} : x)};
  assert.match(text(keyed(nodes(c.detail(login)), 'handover-source')), /^Marked by Anna · /);
  c.window.DashHelpers.setPersonNames(null);
  // a mark with no source on record says so
  const unknown = nodes(handoverCtx({}).detail({...lunch, checklist:lunch.checklist.map(c => c.id === 'c3' ? {id:'c3', text:'Book the table', state:'doing'} : c)}));
  assert.match(text(keyed(unknown, 'handover-source')), /^Marked by an unknown source · No helper run on record$/);
});

test('ORCH-1850: Done with a real result keeps Results on top and no handover bar', () => {
  const done = {...lunch, status:'done', done_at:'2026-11-14T11:05:00Z', checklist:lunch.checklist.map(c => ({...c, state:undefined, done:true}))};
  const all = nodes(handoverCtx({}).detail(done));
  assert.ok(!keyed(all, 'progress') && !keyed(all, 'agent-bar'));
  assert.match(text(keyed(all, 'ticket-sentence')), /^Done/);
  assert.match(text(keyed(all, 'overview-tasks-t_one')), /3 of 3 tasks done/);
});

test('Results: a completion note counts as a result, so no "Nothing yet" under it', () => {
  const seen = [];
  const c = ctx({resultsHost:(id, o) => { seen.push(o.empty); return h('div', {}); }, ticketHostsOpenGroup:() => false});
  c.window.UI.result = () => null;
  const done = c.detail({...STATES[4][1], ...base, status:'done', done_at:'2026-11-14T11:05:00Z', checklist:[{id:'c1', text:'Collect', done:true, at:'2026-11-14T11:00:00Z', evidence:[{type:'note', ref:'Sales up 8%.'}]}]});
  const card = nodes(done).find(n => n.attrs?.['data-key'] === 'results');
  assert.ok(nodes(card).some(n => n.attrs?.['data-key'] === 'completion-note'));
  assert.equal(seen.length, 0, 'O-07: the Overview lists result files as rows, not as widgets');
  assert.match(text(card), /Result1 note/);
  assert.doesNotMatch(text(card), /Nothing yet/);
});

test('ORCH-2140 W2: a saved ticket with no helper tool set up shows Two ways to start instead of a Start that cannot work', () => {
  const StartChoiceState = require('../../../workspace/src/orch_ui/static/start-choice-state.js');
  const page = agents => { const c = ctx({state:{runs:{}, settings:{agents}}}); c.window.StartChoiceState = StartChoiceState; c.window.UI.commandCopy = (cmd, o) => h('div', {className:'cmd-copy', 'data-key':o.dataKey}, cmd); return nodes(c.detail({...base, status:'open', key:'ORCH-7'})); };
  const none = page([]);
  const card = none.find(n => /two-ways/.test(n.attrs?.className || ''));
  assert.ok(card, 'the two ways card');
  assert.match(text(card), /Nobody works on this ticket yet\. Two ways to start:/);
  assert.equal(none.find(n => n.attrs?.['data-key'] === 'two-ways-setup').attrs.href, '#settings/helper');
  assert.equal(text(none.find(n => n.attrs?.['data-key'] === 'two-ways-line')), 'Work on orch ticket ORCH-7');
  assert.ok(!none.some(n => n.attrs?.['data-key'] === 'ticket-start'), 'no Start that cannot work');
  const tool = page([{name:'claude', label:'Claude', chosen:true}]);
  assert.ok(!tool.some(n => /two-ways/.test(n.attrs?.className || '')));
  assert.ok(tool.some(n => n.attrs?.['data-key'] === 'ticket-start'));
});

test('ORCH-5110: a settings file that cannot be read is named with its fix, never "No helper is set up yet"', () => {
  const StartChoiceState = require('../../../workspace/src/orch_ui/static/start-choice-state.js');
  const file_problem = {file:'.orch/config.toml', line:1, text:'The settings file .orch/config.toml cannot be read: line 1 is not valid.', fix:'Correct line 1, or remove the line you added last.'};
  const installed = [{name:'claude', label:'Claude', found:true, status:'ready'}];  // a tool can be there: still no start
  for (const t of [{status:'open'}, {status:'open', agents:installed}, {status:'active', checklist:[{id:'c1', text:'Book', done:true, at:'2026-11-14T11:00:00Z'}]}]) {
    const c = ctx({state:{runs:{}, settings:{agents:t.agents || [], file_problem}}}); c.window.StartChoiceState = StartChoiceState;
    const all = nodes(c.detail({...base, key:'ORCH-7', ...t}));
    const card = all.find(n => n.attrs?.['data-key'] === 'settings-file-problem');
    assert.match(text(card), /config\.toml cannot be read: line 1 is not valid\..*Correct line 1/);
    assert.ok(!all.some(n => /No helper is set up yet|Set up a helper/.test(text(n))), t.status);
    assert.ok(!all.some(n => n.attrs?.['data-key'] === 'ticket-start'), 'no Start that would be refused');
  }
  const done = ctx({state:{runs:{}, settings:{agents:[], file_problem}}}); done.window.StartChoiceState = StartChoiceState;
  assert.ok(!nodes(done.detail({...base, key:'ORCH-7', status:'done'})).some(n => n.attrs?.['data-key'] === 'settings-file-problem'));
});

// ORCH-2388: with no helper tool the page drew a greyed Start squeezed beside its reason (a question open, or work
// under way) and said "press Start helper" where no Start was. Now: no Start in any state, one way out, true words.
test('ORCH-2388: no helper tool: never a Start that cannot work; Set up a helper where the Two ways card is not shown; the line names no button', () => {
  const StartChoiceState = require('../../../workspace/src/orch_ui/static/start-choice-state.js');
  const page = (t, agents = []) => { const c = ctx({state:{runs:{}, settings:{agents}}}); c.window.StartChoiceState = StartChoiceState; c.window.UI.commandCopy = (cmd, o) => h('div', {className:'cmd-copy', 'data-key':o.dataKey}, cmd); return nodes(c.detail({...base, key:'ORCH-7', ...t})); };
  const keyed = (all, key) => all.find(n => n.attrs?.['data-key'] === key);
  const fresh = page({status:'open'});
  assert.equal(text(keyed(fresh, 'ticket-sentence')), 'No helper is set up yet.');
  assert.ok(!keyed(fresh, 'ticket-start') && !keyed(fresh, 'ticket-start-cost'));
  assert.ok(!keyed(fresh, 'ticket-setup-helper'), 'the Two ways card already holds Set up a helper');
  for (const t of [{status:'waiting', questions:[{id:'q', text:'Which day?', options:['Tue', 'Thu']}]}, {status:'active', checklist:[{id:'c1', text:'Book', done:true, at:'2026-11-14T11:00:00Z'}]}]) {
    const all = page(t);
    assert.ok(!keyed(all, 'ticket-start') && !keyed(all, 'ticket-start-cost'), t.status + ': no Start, no cost line');
    assert.ok(!all.some(n => /two-ways/.test(n.attrs?.className || '')), t.status);
    const setup = keyed(all, 'ticket-setup-helper');
    assert.equal(setup.attrs.href, '#settings/helper'); assert.equal(text(setup), 'Set up a helper');
    assert.equal(setup.attrs.className, 'btn outline sm', 'a cell of the bar like the others, not filled');
    assert.doesNotMatch(text(keyed(all, 'ticket-actions')), /Start helper|on this computer/);
  }
  const tool = page({status:'waiting', questions:[{id:'q', text:'Which day?'}]}, [{name:'claude', label:'Claude', chosen:true}]);
  assert.ok(keyed(tool, 'ticket-start') && !keyed(tool, 'ticket-setup-helper'));
  assert.equal(StartChoiceState.why('main', {tools:StartChoiceState.tools([])}), 'No helper tool is set up yet.');  // R4.1a: no "on this computer"
});

// ORCH-3735 (UX audit 10 Dec, finding 4): the state line follows the tasks; a closed ticket offers Reopen only; the one
// filled button is the next step.
test('ORCH-3735: a ticket with a task done or in progress never says Not started', () => {
  const done = {id:'c1', text:'Ask the team who comes', done:true}, doing = {id:'c2', text:'Book the table', state:'doing'}, todo = {id:'c3', text:'Send the address'};
  for (const status of ['open', 'ready']) {
    for (const checklist of [[done, doing, todo], [doing, todo]]) {
      const all = nodes(ctx({state:{runs:{}}}).detail({...base, status, sessions:[], checklist}));
      const line = text(keyed(all, 'ticket-sentence')), pill = text(all.find(n => /^status-/.test(n.attrs?.['data-key'] || '')));
      assert.doesNotMatch(line + ' ' + pill, /Not started/, status + ': ' + line + ' / ' + pill);
      assert.equal(line, 'No helper is working on it right now. Press Start helper to go on.');
    }
  }
  // no helper tool set up: the line says so, not a start to press (ORCH-2388)
  const none = ctx({state:{runs:{}, settings:{agents:[]}}}); none.window.StartChoiceState = {tools:() => ({tools:[]})};
  assert.equal(text(keyed(nodes(none.detail({...base, status:'ready', sessions:[], checklist:[done, todo]})), 'ticket-sentence')), 'No helper is set up yet.');
  // no task begun: a just-saved ticket still says Not started (ORCH-2149)
  const fresh = nodes(ctx({state:{runs:{}}}).detail({...base, status:'ready', sessions:[], checklist:[todo]}));
  assert.equal(text(keyed(fresh, 'ticket-sentence')), 'Not started. Your helper begins when you press Start helper.');
});

test('ORCH-6585: a helper that stopped halfway is named, with Continue helper, never Not started', () => {
  const todo = {id:'c1', text:'Ask the printer'}, runs = [{id:'r_abc123', agent:'claude', started:'2026-11-14T10:00:00Z', ended:'2026-11-14T10:01:00Z', minutes:1}];
  const page = (patch, c = ctx({state:{runs:{}}})) => { const all = nodes(c.detail({...base, status:'ready', sessions:[], checklist:[todo], runs, ...patch})); return {
    line:text(keyed(all, 'ticket-sentence')), cost:text(keyed(all, 'ticket-start-cost')), start:text(keyed(all, 'ticket-start')), pill:text(all.find(n => /^status-/.test(n.attrs?.['data-key'] || '')))}; };
  for (const patch of [{}, {status:'open'}, {checklist:[]}, {checklist:[{id:'c0', text:'Read it', done:true}, todo]}, {runs:[{id:'r_abc123', agent:'claude', started:'2026-11-14T10:00:00Z'}]}]) {
    const p = page(patch);
    assert.equal(p.line, 'The helper stopped before it was finished.');
    assert.equal(p.cost, 'Press Continue helper to go on. This uses paid helper time');
    assert.match(p.start, /Continue helper/);
    assert.doesNotMatch(p.pill, /Not started/);
  }
  // nothing ran, every task is done, or the run only prepared the ticket: as before
  for (const patch of [{runs:[]}, {runs, prepare:{state:'prepared', at:'2026-11-14T10:01:00Z', run:'r_abc123'}}, {checklist:[{...todo, done:true}]}]) {
    const p = page(patch);
    assert.doesNotMatch(p.line, /stopped/);
    assert.match(p.start, /Start helper/);
    assert.equal(p.cost, 'A start uses paid helper time');
  }
  assert.doesNotMatch(page({}, ctx({state:{runs:{t_one:{running:true}}}})).line, /stopped/);
});

test('ORCH-6585: a replaced ticket names the ticket that replaces it, with a link; one that is not here is read once', () => {
  const old = {...base, status:'dropped', superseded_by:'t_new', history:[{at:'2026-11-14T11:05:00Z', by:'human:Anna', text:'Status open -> dropped'}]};
  const read = [], fullMissing = new Set(), here = {t_new:{id:'t_new', key:'STU-174', title:'New price list'}};
  const line = (t, more) => { const all = nodes(ctx({state:{runs:{}}, fullMissing, loadFullTicket:id => read.push(id), ticketOf:() => undefined, ...more}).detail(t)); return {text:text(keyed(all, 'ticket-sentence')), link:keyed(all, 'ticket-replaced-by')}; };
  const known = line(old, {ticketOf:id => here[id]});
  assert.match(known.text, /^Replaced by STU-174 New price list · \S/);
  assert.equal(known.link.attrs.href, '#ticket/t_new'); assert.equal(text(known.link), 'STU-174 New price list');
  assert.deepEqual(read, []);
  const away = line(old);
  assert.match(away.text, /^Replaced by another ticket/); assert.equal(away.link.attrs.href, '#ticket/t_new'); assert.deepEqual(read, ['t_new']);
  fullMissing.add('t_new'); line(old); assert.equal(read.length, 1, 'never asked again and again');
  assert.doesNotMatch(line({...old, superseded_by:null}).text, /Replaced/);
});

test("ORCH-3735: Won't do and Done tickets show Reopen, never Start helper or the paid-time line", () => {
  for (const status of ['dropped', 'done']) {
    for (const sessions of [[], [{id:'s'}]]) {
      const all = nodes(ctx({state:{runs:{}}}).detail({...base, status, sessions, model:{name:'opus', by:'orch'}}));
      assert.ok(keyed(all, 'ticket-reopen'), status + ': Reopen');
      assert.ok(!keyed(all, 'ticket-start'), status + ': no start');
      assert.ok(!keyed(all, 'ticket-start-cost'), status + ': no cost line');
      assert.doesNotMatch(text(all[0]), /Start helper|paid helper time/, status);
    }
  }
});

test('ORCH-3735: the one filled button is the next step: the start while it can start, none while it cannot', () => {
  const live = {liveFocusButton:() => h('button', {}, 'Open'), liveLayerName:() => 'Live'};
  const filled = all => all.filter(n => (n.tag === 'button' || n.tag === 'a') && /(^| )primary( |$)/.test(n.attrs?.className || '')).map(n => n.attrs['data-start'] === 'main' ? 'start' : n.attrs['data-key']);
  const c = ctx({state:{runs:{}}, ...live}); c.window.LiveLayer = {open(){}};
  assert.deepEqual(filled(nodes(c.detail({...base, status:'ready', sessions:[]}))), ['start']);
  // a question open: the answer is the next step (its card), not a start
  assert.ok(!filled(nodes(c.detail({...base, status:'waiting', questions:[{id:'q', text:'Which day?'}]}))).includes('start'));
  // the helper cannot start (signed out): no filled start that cannot be pressed
  const out = ctx({state:{runs:{}, logins:{claude:{signed_in:false}}}, ...live}); out.window.LiveLayer = {open(){}};
  out.window.DashHelpers = {...helpers, helperStartReason:() => 'Claude is not signed in yet.'};
  assert.ok(!filled(nodes(out.detail({...base, status:'ready', sessions:[]}))).includes('start'));
});

test('ORCH-4802: Open in Live is never the filled button while no helper runs; no cost line under a start that cannot be pressed', () => {
  const live = {liveFocusButton:() => h('button', {}, 'Open'), liveLayerName:() => 'Live'};
  const view = (c, t) => { c.window.LiveLayer = {open(){}}; const all = nodes(c.detail({...base, ...t}));
    return {open:all.find(n => n.attrs?.['data-key'] === 'ticket-open-layer'), cost:all.find(n => n.attrs?.['data-key'] === 'ticket-start-cost')}; };
  for (const t of [{status:'waiting', questions:[{id:'q', text:'Which day?'}]}, {status:'ready', sessions:[]}, {status:'active'}]) {
    const got = view(ctx({state:{runs:{}}, ...live}), t);
    assert.match(got.open.attrs.className, /\boutline\b/, t.status);
  }
  assert.ok(!view(ctx({state:{runs:{}}, ...live}), {status:'waiting', questions:[{id:'q', text:'Which day?'}]}).cost, 'a question first: no paid-time line');
  const out = ctx({state:{runs:{}}, ...live});
  out.window.DashHelpers = {...helpers, helperStartReason:() => 'Claude is not signed in yet.'};
  const got = view(out, {status:'ready', sessions:[]});
  assert.ok(!got.cost, 'a start that cannot be pressed shows no cost');
  assert.match(got.open.attrs.className, /\boutline\b/);
});

test('ORCH-4802: What was asked and Done when keep the reading width on a wide screen', () => {
  const tree = ctx().detail({...base, status:'review', note:'Please do this.', description:'A long ask. '.repeat(40), done_when:'The site shows the new hours.'});
  const has = (key, cls) => new RegExp('(^| )' + cls + '( |$)').test(key.attrs.className || '');
  const all = nodes(tree);
  assert.ok(has(all.find(n => n.attrs?.['data-key'] === 'ticket-note'), 'reading'));
  assert.ok(has(all.find(n => n.attrs?.['data-key'] === 'description'), 'reading'));
  assert.ok(has(all.find(n => /(^| )review-check( |$)/.test(n.attrs?.className || '')), 'reading'));
});

test('ORCH-4802: in Review the drop place is under the result, not above it, and the two buttons are pinned', () => {
  const c = ctx({window:{DashHelpers:helpers, orch:{}, UI:{...kit.UI, ...require('./kit_state.js'), composer:() => null, statusIcon:name => h('svg', {className:'st ' + name})}}, mounts:new Map()});
  const tree = c.detail({...base, status:'review', summary:'Done.'});
  const strip = nodes(tree).find(n => /(^| )strip( |$)/.test(n.attrs.className || '')), all = nodes(tree);
  assert.ok(!nodes(strip).some(n => n.attrs?.['data-ticket-drop']), 'no drop place above the result');
  assert.equal(all.filter(n => n.attrs?.['data-ticket-drop']).length, 1, 'still one drop place on the page');
  assert.ok(all.findIndex(n => /review-card/.test(n.attrs?.className || '')) < all.findIndex(n => n.attrs?.['data-ticket-drop']));
  const actions = all.find(n => n.attrs?.['data-key'] === 'review-actions-t_one');
  assert.match(actions.attrs.className, /\bcard-pinned-actions\b/);
  const open = nodes(c.detail({...base, status:'ready'})).find(n => /(^| )strip( |$)/.test(n.attrs?.className || ''));
  assert.ok(nodes(open).some(n => n.attrs?.['data-ticket-drop']), 'every other state keeps it under the buttons');
});
