// ORCH-4697: the Manager page (draft A) and its short report on Home, on a fake page: what each state shows, what
// each click sends, and that a ticket's words are only ever text.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/manager.js'), 'utf8');

const LEVELS = {off:'Off', tell:'Tells me', ask:'Asks first', alone:'Alone'};
const view = (more = {}) => ({on:true, state:'running', since:'2026-12-22T06:00:00Z', looked_at:'2026-12-22T09:25:00Z', next_at:'2026-12-22T10:25:00Z', chat:null, needs:[], done:0, did:[],
  tasks:[{id:'questions', title:'Questions that wait', does:'Lists them.', when:'Every hour', may:'tell', levels:['off', 'tell'], last:{at:'2026-12-22T09:25:00Z', ok:true, count:1, found:['A-1 waits']}, cost:0},
    {id:'low', title:'Ready work runs low', does:'Picks the next ones.', when:'Every hour', may:'ask', levels:Object.keys(LEVELS), last:null, cost:0.42}],
  levels:LEVELS, always:[{id:'money', words:'Spend more than the limit', on:true}, {id:'del', words:'Delete real data', on:false}],
  cost:{limit:6, used:1.03, by_task:{low:0.42}, runs:2, blind:false, state:'ok'}, ...more});
const NEED = {ticket:'t_abc123', key:'A-7', question:'q_1', digest:'d'.repeat(64), text:'Move “Price list”?', why:'Only 1 ticket is ready.', facts:[], options:['Move it', 'Not now'], task:'low'};

function page(data, {settings = {manager_on:true}, live = true, answer = {ok:true}} = {}) {
  const sent = [], toasts = [], on = {}, at = {kind:'manager'};
  const h = (tag, attrs = {}, ...kids) => ({tag, attrs:attrs || {}, kids:kids.flat(Infinity).filter(k => k != null && k !== false)});
  const c = vm.createContext({console, Date, Math, Number, String, Promise, h, fragment:(...k) => h('fragment', {}, k), clean:v => v, snapshot:false, state:{settings},
    href:id => '#ticket/' + id, heading:(t, sub, o = {}) => { assert.ok(!Array.isArray(o.actions), 'heading() takes one node: a list is printed as text'); return h('header', {}, h('h1', {}, t), h('p', {}, sub), o.actions); }, skeletonFor:() => h('div', {className:'skeleton'}),
    route:() => at, location:{hash:'#manager'}, render() {}, liveAddon:() => live ? {name:'focus'} : null, setInterval:() => 1, clearInterval() {},
    fetch:async () => ({ok:true, json:async () => data}), act:async (op, args) => { sent.push([op, args]); return answer; },
    window:{orch:{toast:(t, k) => toasts.push([t, k])}, UI:{clock:v => v.slice(11, 16), stamp:v => 'today ' + v.slice(11, 16), pageNotice:o => h('div', {className:'notice', 'data-key':o.dataKey}, o.what, ' ', o.still, o.action), pageEmpty:o => h('section', {'data-key':o.dataKey}, o.title)}},
    document:{hidden:false, getElementById:() => null, addEventListener:(k, f) => { on[k] = f; }}});
  vm.runInContext(src + '\n;globalThis.api = {mgUi, managerPage, managerReport, mgClick, managerLoad};', c);
  c.api.mgUi.data = data; c.api.mgUi.at = Date.now();
  return {...c.api, sent, toasts, on, c, at};
}
const all = (n, f) => !n || typeof n !== 'object' ? [] : [...(f(n) ? [n] : []), ...n.kids.flatMap(k => all(k, f))];
const text = n => typeof n === 'object' ? n.kids.map(text).join('') : String(n);
const key = (n, k) => all(n, x => x.attrs['data-key'] === k)[0];

test('on: the last and the next look, the three numbers, the tasks with only the levels they have', () => {
  const p = page(view()).managerPage();
  assert.match(text(p), /Looked at 09:25, next at 10:25\./);
  assert.match(text(key(p, 'mgr-n-used')), /\$1\.03 of \$6\.00/);
  assert.equal(key(p, 'mgr-may-questions-alone'), undefined);
  assert.equal(key(p, 'mgr-may-low-ask').attrs['aria-pressed'], 'true');
  assert.match(text(key(p, 'mgr-tasks')), /0 of 2 run alone\./);
  assert.equal(key(p, 'mgr-needs'), undefined, 'no empty Needs you card');
  assert.equal(key(p, 'mgr-always-money').checked, true);
  assert.equal(key(p, 'mgr-always-del').checked, false);
});

test('a role with its own pass: its switch, when it ran, no Look now, no cost, and Set all to leaves it', () => {
  const role = {id:'helpers', title:'Helper watcher', does:'Reminds helpers.', when:'Every 5 minutes', may:'alone', levels:['off', 'alone'], last:null, cost:0, role:true, ran:'2026-12-22T09:20:00Z', note:'On in Settings: Start tickets by themselves.'};
  const x = page(view({tasks:[...view().tasks.map(t => ({...t, may:'tell'})), role]}));
  x.mgUi.open.add('helpers');
  const p = x.managerPage(), row = key(p, 'mgr-task-helpers');
  assert.match(text(row), /Every 5 minutes · Last ran at 09:20/);
  assert.match(text(key(p, 'mgr-note-helpers')), /Start tickets by themselves/);
  assert.equal(key(p, 'mgr-may-helpers-tell'), undefined);
  assert.equal(key(p, 'mgr-look-helpers'), undefined, 'the Manager never looks at it');
  assert.equal(key(p, 'mgr-all-tell').attrs['aria-pressed'], 'true', 'the role does not count for Set all to');
  x.at.tab = 'cost';
  assert.doesNotMatch(text(key(x.managerPage(), 'mgr-by-task')), /Helper watcher/, 'its cost is not counted here');
  assert.match(text(key(page(view({tasks:[{...role, ran:null}]})).managerPage(), 'mgr-task-helpers')), /Not run yet/);
});

test('the release keeper is a row to read: nothing to set, not counted', () => {
  const keeper = {id:'release-keeper', title:'Release keeper', does:'Releases.', when:'By its own repeat, cards on A-3', may:'alone', levels:[], last:null, cost:0, role:true, ran:'2026-12-22T09:00:00Z', note:'New releases are on hold: walk first'};
  const p = page(view({tasks:[...view().tasks, keeper]})).managerPage(), row = key(p, 'mgr-task-release-keeper');
  assert.equal(all(row, n => n.attrs['data-mgr'] === 'may').length, 0);
  assert.match(text(row), /By its own repeat, cards on A-3 · Last ran at 09:00/); assert.match(text(row), /on hold: walk first/); assert.match(text(row), /Not set here/);
  assert.match(text(key(p, 'mgr-tasks')), /0 of 2 run alone\./);
});

test('what needs you: its words, one filled button, the answer goes the way of every question', async () => {
  const x = page(view({needs:[NEED, {...NEED, question:'q_2'}]})), p = x.managerPage();
  assert.equal(all(p, n => /btn sm primary/.test(n.attrs.className || '')).length, 1);
  assert.equal(all(p, n => 'data-question' in n.attrs).length, 0, 'the question card draws itself into every [data-question]');
  await x.mgClick({dataset:key(p, 'mgr-answer-q_1-1').attrs && {mgr:'answer', mgrQ:'q_1', answer:'Not now'}});
  assert.deepEqual(JSON.parse(JSON.stringify(x.sent)), [['answer', {ticket:'t_abc123', question:'q_1', digest:NEED.digest, answer:'Not now'}]]);
});

test('each click sends its one op', async () => {
  const x = page(view());
  await x.mgClick({dataset:{mgr:'on'}});
  await x.mgClick({dataset:{mgr:'may', task:'all', level:'ask'}});
  await x.mgClick({dataset:{mgr:'look', task:'low'}});
  await x.mgClick({dataset:{mgr:'undo', id:'m_1a2b3c4d'}});
  x.on.change({target:{closest:s => s === '[data-mgr-always]' ? {dataset:{mgrAlways:'del'}, checked:true} : null}});
  x.on.change({target:{closest:s => s === '[data-mgr-limit]' ? {value:'4'} : null}});
  await new Promise(r => setTimeout(r, 5));
  assert.deepEqual(JSON.parse(JSON.stringify(x.sent)), [['manager.on', {on:false}], ['manager.may', {task:'all', level:'ask'}], ['manager.check', {task:'low'}],
    ['manager.undo', {id:'m_1a2b3c4d'}], ['manager.always', {line:'del', on:true}], ['manager.limit', {dollars:4}]]);
});

test('a click that did not work says why and leaves nothing busy', async () => {
  const x = page(view(), {answer:{ok:false, text:'Only the owner changes this.'}});
  await x.mgClick({dataset:{mgr:'may', task:'low', level:'alone'}});
  assert.deepEqual(x.toasts, [['Only the owner changes this.', 'error']]);
  assert.equal(x.mgUi.busy.size, 0);
  let reads = 0; x.c.fetch = async () => { reads++; return {ok:true, json:async () => view()}; };
  x.on.change({target:{closest:s => s === '[data-mgr-always]' ? {dataset:{mgrAlways:'del'}, checked:true} : null}});
  assert.equal(x.mgUi.data.always[1].on, true, 'shown at once');
  await new Promise(r => setTimeout(r, 5));
  assert.equal(reads, 1); assert.equal(x.mgUi.data.always[1].on, false, 'a refused change goes back');
});

test('off, stopped, paused, no limit and the reached limit each say so with the way on', () => {
  const shown = more => page(view(more)).managerPage();
  assert.match(text(key(shown({on:false, state:'off'}), 'mgr-off')), /is off\. It looks at nothing and costs nothing/);
  const stopped = shown({state:'stopped', fix:'start'});
  assert.match(text(stopped), /stopped at 06:00/);
  assert.equal(key(stopped, 'mgr-start').attrs['data-action'], 'start');
  assert.equal(key(shown({state:'stopped', fix:'low'}), 'mgr-look-again').attrs['data-task'], 'low');
  assert.ok(key(shown({state:'paused'}), 'mgr-resume'));
  assert.match(text(key(shown({cost:{...view().cost, limit:0, state:'off'}}), 'mgr-no-ai')), /no AI yet/);
  assert.match(text(key(shown({cost:{...view().cost, used:6, state:'full'}}), 'mgr-full')), /limit for today is reached/);
});

test('what it did: the reason, Undo once, what it would do and the limit', () => {
  const x = page(view({did:[{id:'m_1', at:'2026-12-22T09:00:00Z', how:'yes', text:'Moved to To do', why:'Next.', ticket:'t_abc123', key:'A-7', title:'<b>x</b>', undo:true, undone:false},
    {id:'m_2', at:'2026-12-22T08:00:00Z', how:'told', text:'Make a new ticket: tidy up', why:'Old.', undo:false, undone:true}, {id:'', at:'2026-12-22T07:00:00Z', how:'limit', limit:6, stopped:['A-9']}]}));
  x.at.tab = 'did';
  const p = x.managerPage(), t = text(p);
  assert.match(t, /Moved to To do/); assert.match(t, /You said yes\. Next\./); assert.match(t, /<b>x<\/b>/);
  assert.match(t, /Would do: Make a new ticket/); assert.match(t, /limit of \$6 a day was reached/); assert.match(t, /Stopped: A-9/);
  assert.equal(all(p, n => n.attrs['data-mgr'] === 'undo').length, 1);
});

test('cost: the limit picker holds the set limit too, and each task has its number', () => {
  const x = page(view({cost:{...view().cost, limit:7, by_task:{low:0.42, chat:0.61}, blind:true}}));
  x.at.tab = 'cost';
  const p = x.managerPage(), sel = key(p, 'mgr-limit');
  assert.equal(sel.value, '7');
  assert.deepEqual(sel.kids.map(o => o.attrs.value), ['0', '1', '2', '4', '6', '7', '10', '20']);
  assert.match(text(p), /Talking to it\$0\.61/); assert.match(text(p), /cannot be read with this AI tool/);
});

test('loading and a failed read; Talk to it only where the Live page is on', () => {
  const x = page(null);
  assert.ok(key(x.managerPage(), 'mgr-loading'));
  x.mgUi.failed = true;
  assert.ok(key(x.managerPage(), 'mgr-retry'));
  assert.ok(key(page(view()).managerPage(), 'mgr-talk'));
  assert.equal(key(page(view(), {live:false}).managerPage(), 'mgr-talk'), undefined);
});

test('a helper tool that cannot be reached: Talk to it is off and says why, unless its session is open already (ORCH-6547)', () => {
  const at = (why, sessions = []) => {
    const x = page(view());
    x.c.state.sessions = sessions;
    x.c.liveBarNewOpen = (rows, kind) => rows.find(r => r.kind === kind) || null;
    x.c.window.LiveNew = {signedOut:() => why, signInFor:k => ({tag:'div', attrs:{'data-key':k}, kids:[why]})};
    return x.managerPage();
  };
  const off = at('Your helper cannot be reached.');
  assert.equal(key(off, 'mgr-talk').attrs.disabled, true);
  assert.equal(text(key(off, 'mgr-sign-in')), 'Your helper cannot be reached.');
  for (const on of [at(''), at('Your helper cannot be reached.', [{kind:'manager', id:'s_1'}])]) {
    assert.equal(key(on, 'mgr-talk').attrs.disabled, false);
    assert.equal(key(on, 'mgr-sign-in'), undefined);
  }
});

test('Home: a short report that links to the page, only while the Manager is on', () => {
  const p = page(view({done:3, needs:[NEED]})).managerReport();
  assert.equal(text(key(p, 'manager-words')), 'Did 3 things in the last day. 1 question waits for you. $1.03 of $6.00 used today.');
  assert.equal(key(p, 'manager-open').attrs.href, '#manager');
  assert.equal(page(view(), {settings:{manager_on:false}}).managerReport(), null);
  assert.match(text(page(view({state:'stopped'})).managerReport()), /It stopped at 06:00/);
});

test('each tab has its own address, so a link and Back work', async () => {
  const x = page(view());
  for (const [tab, hash] of [['cost', '#manager/cost'], ['did', '#manager/did'], ['tasks', '#manager']]) {
    await x.mgClick({dataset:{mgr:'tab', tab}});
    assert.equal(x.c.location.hash, hash);
  }
  const app = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/app.js'), 'utf8');
  const at = new RegExp(/const managerAt = \/(.+)\/\.exec\(hash\)/.exec(app)[1]);
  assert.equal(at.exec('#manager/cost')[1], 'cost'); assert.equal(at.exec('#manager')[1], undefined); assert.equal(at.exec('#manager/x'), null);
});

test('the report on Home says nothing about questions when it has none: Home may still need the person for others', () => {
  assert.equal(text(key(page(view({done:1})).managerReport(), 'manager-words')), 'Did 1 thing in the last day. $1.03 of $6.00 used today.');
});

test('a sentence becomes a form, and only Add task adds it', async () => {
  const form = {what:'Every Friday, tell me what is open', when:'week:4:08:00', may:'tell', model:'auto', choices:[{id:'week:4:08:00', words:'Every Friday at 08:00'}]};
  const x = page(view());
  assert.ok(key(x.managerPage(), 'mgr-say'));
  x.mgUi.form = {...form};
  const p = x.managerPage();
  assert.match(key(p, 'mgr-add-yes').attrs.className, /primary/);
  const asks = page(view({needs:[NEED]}));
  asks.mgUi.form = {...form};
  assert.doesNotMatch(key(asks.managerPage(), 'mgr-add-yes').attrs.className, /primary/, 'one filled button on the page');
  assert.equal(key(p, 'mgr-form-when').value, 'week:4:08:00');
  assert.equal(key(p, 'mgr-form-may').value, 'tell');
  assert.deepEqual(x.sent, []);
  await x.mgClick({dataset:{mgr:'add'}});
  assert.deepEqual(JSON.parse(JSON.stringify(x.sent)), [['manager.add', {what:form.what, when:form.when, may:'tell', model:'auto'}]]);
});

const PROPOSAL = {kind:'software', why:'This folder holds code.', sets:[{id:'software', name:'Software', tasks:[{title:'<b>One</b>', when_words:'Every day at 08:00', may:'tell'}, {title:'Two', when_words:'Every day at 08:00', may:'ask'}]}]};

test('a new workspace gets a proposal it can change: untick, another level, or no thanks', async () => {
  const x = page(view({proposal:PROPOSAL}));
  assert.match(text(key(x.managerPage(), 'mgr-proposal')), /<b>One<\/b>/, 'words are text');
  x.mgUi.pick.off.add('software0');
  x.mgUi.pick.may.software1 = 'off';
  assert.match(text(key(x.managerPage(), 'mgr-setup-yes')), /Add 1 task/);
  await x.mgClick({dataset:{mgr:'setup'}});
  await x.mgClick({dataset:{mgr:'no-setup'}});
  assert.deepEqual(JSON.parse(JSON.stringify(x.sent)), [['manager.setup', {kind:'software', picks:[{n:2, may:'off'}]}], ['manager.setup', {kind:'none', picks:[]}]]);
  assert.equal(key(page(view()).managerPage(), 'mgr-proposal'), undefined);
});

test('the offer to act alone: take it or keep asking, and take it back later', async () => {
  const offer = state => view({tasks:[{...view().tasks[1], earned:[{action:'ready', words:'Move this ticket', yes:5, state}]}]});
  const x = page(offer('offer'));
  assert.match(text(key(x.managerPage(), 'mgr-earn-low-ready')), /You said yes 5 times in a row: Move this ticket/);
  await x.mgClick({dataset:{mgr:'earn', task:'low', actionId:'ready', on:'yes'}});
  assert.deepEqual(JSON.parse(JSON.stringify(x.sent)), [['manager.alone', {task:'low', action:'ready', on:true}]]);
  assert.match(text(key(page(offer('alone')).managerPage(), 'mgr-earn-low-ready')), /Does this alone/);
});
