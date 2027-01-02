// ORCH-6421: the set-up view after Create ticket: what it says, when it starts, and what never starts by itself.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticketsetup.js'), 'utf8');

const ticket = (choices = {}, more = {}) => ({id:'t_abc123', key:'ORCH-1', title:'Summer party', status:'open', note:'Find three places', checklist:[{id:'c1', text:'Find places'}, {id:'c2', text:'Ask everyone'}],
  choices:{state:'set', at:'2026-12-27T10:00:00Z', on:[], maybe:[], assumed:[], open:[], ...choices}, ...more});
const poll = () => ({id:'publish.answers', name:'Collect answers', how:'Everyone picks a Friday', tell:'x', by:'orch', task:'c2', yes:'Shared only after your yes. Anyone who has the link can open it.'});
function setup({t = ticket(), logins = '', noTool = false, start = {ok:true}, stored = null} = {}) {
  const calls = [], drawn = {n:0};
  const node = (tag, props = {}, ...kids) => ({tag, props:{...props}, kids:kids.flat(9).filter(k => k != null), style:{setProperty() {}}, addEventListener() {}});
  const c = {Date, Math, Map, Set, JSON, Object, Array, String, array:v => Array.isArray(v) ? v : [], clean:x => String(x), snapshot:null, state:{runs:{}, logins:{}, addons:[]},
    h:node, fragment:(...k) => node('#', {}, ...k), iconEl:n => node('svg', {icon:n}), locks:new Set(), saving:new Map(), taskEdit:{tid:null},
    ticketButton:(label, cls, click, attrs = {}) => { const b = node('button', {className:cls, ...attrs}, label); b.click = () => click({detail:1}); b.press = e => click(e); return b; },
    questions:x => (x.questions || []).filter(q => q.answer == null), ticketOf:() => t, addons:() => [], changeError:r => r.text,
    ticketNoHelperTool:() => noTool, inlineField:(x, f) => node('span', {field:f}, x[f]), taskEditStart() {}, taskEditBox:() => node('input'),
    act:async (op, args) => { calls.push({op, args}); return op === 'run.start' ? start : {ok:true}; }, render:() => { drawn.n++; }, location:{hash:'#ticket/t_abc123'},
    sessionStorage:{getItem:() => stored, setItem(k, v) { c.kept = v; }}, document:{activeElement:null, addEventListener(k, f) { c.key = f; }, querySelector:() => null},
    window:{DashHelpers:{helperStartReason:() => logins, keyTag:() => 'ORCH-1'}, UI:{statusIcon:() => node('svg'), examplePicture:(s, o) => node('figure', {s, o})}, orch:{toast() {}}}, setInterval:() => 1, clearInterval() {}};
  vm.createContext(c); vm.runInContext(source, c);
  const s = vm.runInContext('setups', c);
  return {c, t, calls, drawn, setups:s, begin:() => { c.setupBegin(t.id); return s.get(t.id); }, phase:() => c.setupPhase(t, s.get(t.id)), page:() => c.setupPage(t)};
}
const all = n => typeof n === 'object' && n ? [n, ...n.kids.flatMap(all)] : [];
const words = n => typeof n === 'object' && n ? n.kids.map(words).join(' ') : String(n);
const buttons = n => all(n).filter(x => x.tag === 'button').map(words);
// the clock with a made-up time: `ms` milliseconds in steps of 200
let clockNow = 1e12;
function run(s, ms) {
  const bar = {dataset:{phase:''}}, line = {textContent:''}, host = {dataset:{setup:s.t.id}, querySelector:q => q === '.setup-bar' ? bar : q === '[data-setup-line]' ? line : null};
  s.c.document.querySelector = q => q === '[data-setup]' ? host : null;
  for (let i = 0; i <= ms; i += 200, clockNow += 200) { const st = s.setups.get(s.t.id); if (!st) break; bar.dataset.phase = s.phase().phase; s.c.setupStep(clockNow); }
  return line.textContent;
}

test('no countdown: the computer starts it; the page asks for the start only when none came (ORCH-7021)', async () => {
  const s = setup(); s.begin();
  assert.equal(s.phase().line, 'All set. Your helper starts now.');
  run(s, 10000); assert.deepEqual(s.calls, []);
  run(s, 3000); await new Promise(r => setTimeout(r, 0));
  assert.deepEqual(s.calls.map(x => x.op), ['run.start']);
  assert.equal(s.setups.size, 0, 'after the start it is the normal ticket page');
});
test('a start that waits in line says so, and the page asks for no second one (ORCH-7021)', () => {
  const s = setup(); s.begin(); s.c.state.start_line = {waiting:[s.t.id]};
  assert.deepEqual([s.phase().phase, s.phase().line], ['line', 'In line']);
  run(s, 30000); assert.deepEqual(s.calls, []);
  const b = buttons(s.page()); assert.ok(b.includes('Full page') && !b.includes('Wait'));
  s.c.state.start_line = null; assert.equal(s.phase().phase, 'ready');
});
test('Wait and Escape hold it; nothing starts by itself any more', () => {
  for (const how of ['wait', 'key']) {
    const s = setup(); s.begin();
    if (how === 'wait') all(s.page()).find(n => n.tag === 'button' && words(n) === 'Wait').click();
    else { s.c.document.querySelector = q => q === '[data-setup]' ? {dataset:{setup:s.t.id}} : null; s.c.key({key:'Escape'}); }
    assert.equal(s.phase().phase, 'waiting');
    run(s, 30000);
    assert.deepEqual(s.calls.map(x => [x.op, x.args.hold]), [['ticket.choices', 'person']], 'the computer hears it once (ORCH-7021)');
  }
});
test('a wait the computer did not hear is said and told again (ORCH-7021)', async () => {
  const s = setup(), st = s.begin(), said = [];
  let ok = false;
  s.c.window.orch.toast = x => said.push(x);
  s.c.act = async (op, args) => { s.calls.push({op, args}); return ok ? {ok:true} : {ok:false, text:'No connection'}; };
  s.c.setupWait(s.t); await new Promise(r => setTimeout(r, 0));
  assert.deepEqual(said, ['Not saved yet: No connection']);
  run(s, 400); assert.equal(s.calls.length, 1, 'not again at once');
  ok = true; st.toldAt -= 4000; run(s, 400); await new Promise(r => setTimeout(r, 0));
  assert.equal(st.told, 'person'); assert.equal(s.calls.length, 2);
});
test('an open change is told to the computer, and its end too (ORCH-7021)', async () => {
  const s = setup(), st = s.begin(), step = async () => { run(s, 400); await new Promise(r => setTimeout(r, 0)); };
  st.more = true; await step(); await step();
  st.more = false; await step(); await step();
  assert.deepEqual(s.calls.map(x => x.args.hold), ['edit', 'off']);
  st.more = true; await step(); st.toldAt -= 31000; await step();
  assert.deepEqual(s.calls.map(x => x.args.hold), ['edit', 'off', 'edit', 'edit'], 'a living page says it again');
});
test('a start that did not get through is no Wait: the computer still starts it (ORCH-7021)', async () => {
  const s = setup({start:{ok:false, text:'No connection'}}); s.begin();
  run(s, 13000); await new Promise(r => setTimeout(r, 0)); run(s, 5000);
  assert.equal(s.phase().phase, 'held'); assert.match(s.phase().why, /No connection/);
  assert.deepEqual(s.calls.map(x => x.op), ['run.start']);
});
test('an unclear wish or an edit by the person: it waits and says why', () => {
  for (const [choices, line] of [[{state:'off', why:'You changed it first.'}, /Not started/], [{unclear:true}, /Not started/]]) {
    const s = setup({t:ticket(choices)}); s.begin();
    assert.equal(s.phase().phase, 'held'); assert.match(s.phase().line, line);
    run(s, 30000); assert.deepEqual(s.calls, []);
    assert.ok(buttons(s.page()).includes('Start now'), 'the person can start it all the same');
  }
});
test('no plan came back: it says so and starts all the same; Wait holds it (ORCH-7021)', async () => {
  const s = setup({t:ticket({state:'rules', why:'x'})}); s.begin();
  assert.equal(s.phase().phase, 'ready'); assert.equal(s.phase().line, 'No plan came back. Your helper starts now.');
  assert.match(s.phase().why, /plans it from your words/);
  run(s, 13000); await new Promise(r => setTimeout(r, 0));
  assert.deepEqual(s.calls.map(x => x.op), ['run.start'], 'the computer did not start it: the page asks');
  const w = setup({t:ticket({state:'rules'})}); w.begin(); w.c.setupWait(w.t); run(w, 30000);
  assert.ok(!w.calls.some(x => x.op === 'run.start'));
});
test('orch still writing: after 40 seconds it says that no plan came, and starts', () => {
  const s = setup({t:ticket({state:'writing'})}), st = s.begin();
  assert.equal(s.phase().phase, 'writing');
  st.made = Date.now() - 41000;
  assert.match(s.phase().line, /No plan came back/);
});
test('signed out or no helper: it says so and offers the way out, never a Start that cannot work', () => {
  for (const o of [{logins:'Your helper is signed out.'}, {noTool:true}]) {
    const s = setup(o); s.begin();
    assert.equal(s.phase().phase, 'held');
    assert.ok(!buttons(s.page()).includes('Start now'));
    assert.ok(all(s.page()).some(n => n.tag === 'a' && n.props.href === '#settings/helper'));
  }
});
test('while something is open or typed it does not start, and the wait for a start begins again', () => {
  const s = setup(), st = s.begin();
  run(s, 6000); assert.ok(st.gone > 5000);
  s.c.taskEdit.tid = s.t.id; assert.equal(s.phase().phase, 'resting');
  run(s, 1000); assert.equal(st.gone, 0);
  s.c.taskEdit.tid = null; st.more = true; assert.equal(s.phase().phase, 'resting');
  st.more = false; s.c.locks.add('inline-title-' + s.t.id); assert.equal(s.phase().phase, 'resting');
});
test('a computer that slept does not start it on waking up', () => {
  const s = setup(), st = s.begin();
  run(s, 1000); s.c.document.querySelector = () => ({dataset:{setup:s.t.id}, querySelector:() => ({dataset:{phase:'ready'}})});
  s.c.setupStep(clockNow + 3600e3);
  assert.deepEqual(s.calls, []); assert.ok(st.gone < 5000);
});
test('after a reload it goes on, or waits when Wait was pressed; only the tab that made the ticket shows this view', () => {
  assert.equal(setup({stored:'["t_abc123"]'}).phase().phase, 'ready');
  assert.equal(setup({t:ticket({wait:'person'}), stored:'["t_abc123"]'}).phase().phase, 'waiting');
  assert.equal(setup({t:ticket({wait:'edit'}), stored:'["t_abc123"]'}).phase().phase, 'ready');
  assert.equal(setup().c.setupShown(ticket()), false);
  const s = setup(); s.begin();
  assert.equal(s.c.setupShown(s.t), true);
  for (const more of [{status:'active'}, {status:'dropped'}, {sessions:[{}]}, {questions:[{id:'q1', answer:null}]}, {choices:undefined}]) assert.equal(s.c.setupShown({...s.t, ...more}), false);
});
test('a choice stands under its task with what waits for the yes; × takes it out, Undo brings it back', () => {
  const s = setup({t:ticket({on:[poll()]})}); s.begin();
  assert.match(s.phase().why, /Nothing goes out before your yes/);
  const task = all(s.page()).find(n => n.props?.['data-key'] === 'setup-task-c2');
  assert.match(words(task), /Everyone picks a Friday Shared only after your yes\./);
  all(task).find(n => n.props?.['data-key'] === 'pick-out-publish.answers').click();
  assert.deepEqual({...s.calls[0].args}, {ticket:s.t.id, id:'publish.answers', out:true});
  s.t.choices.on[0].off = true;
  const back = all(s.page()).find(n => n.props?.['data-key'] === 'pick-back-publish.answers');
  assert.equal(words(back), 'Undo');
  assert.doesNotMatch(s.phase().why, /yes/);
});
test('also possible leaves out what is chosen already; guesses fold; the picture is drawn from its labels', () => {
  const s = setup({t:ticket({on:[poll()], maybe:[{id:'publish.answers', name:'Collect answers', how:''}, {id:'way.table', name:'Compare in a table', how:''}], assumed:['It is in June'], open:['The budget'], picture:{title:'Party', rows:['Place 1']}})}); const st = s.begin();
  const also = all(s.page()).find(n => n.props?.['data-key'] === 'setup-also');
  assert.deepEqual(buttons(also), ['Compare in a table']);
  assert.match(words(s.page()), /Assumed: {1,2}It is in June/); assert.doesNotMatch(words(s.page()), /The budget/);
  st.all = true; assert.match(words(s.page()), /Not known: {1,2}The budget/);
  assert.equal(all(s.page()).find(n => n.tag === 'figure').props.o.link, true);
});
test('a start that is refused stays on the page with its reason', async () => {
  const s = setup({start:{ok:false, text:'All helper places are taken.'}}); s.begin();
  await s.c.setupStart(s.t);
  assert.equal(s.phase().phase, 'held'); assert.equal(s.phase().why, 'All helper places are taken.');
});
test('on the normal ticket page: Skip this while the helper works, no card when nothing was chosen or it is done', () => {
  const s = setup({t:ticket({on:[poll()]}, {status:'active'})});
  assert.ok(buttons(s.c.ticketChosen(s.t)).includes('Skip this'));
  const shut = s.c.ticketChosen(ticket({state:'off', held:[{id:'publish.answers', name:'A page where people answer', holds:['file']}]}, {status:'active'}));
  assert.match(words(shut), /A page where people answer Your helper leaves this out until you add it\./);
  assert.ok(buttons(shut).includes('Add'), 'the person can always open it');
  assert.equal(s.c.ticketChosen(ticket()), null);
  assert.equal(s.c.ticketChosen(ticket({on:[poll()]}, {status:'done'})), null);
});

test('a guess is changed with one press; what the person writes is sent as theirs', async () => {
  const s = setup({t:ticket({assumed:['40 people come', 'It is in June'], open:['Who pays for drinks']})}), st = s.begin();
  assert.match(words(s.page()), /Assumed:\s+40 people come/);
  all(s.page()).find(n => n.props?.['aria-label'] === 'Change: 40 people come').click();
  assert.equal(s.phase().phase, 'resting', 'the countdown rests while it is changed');
  const save = () => all(s.page()).find(n => n.tag === 'button' && words(n) === 'Save');
  assert.ok(save());
  st.guess.value = ' About 45 people ';
  save().click(); await new Promise(r => setTimeout(r, 0));
  assert.deepEqual(JSON.parse(JSON.stringify(s.calls)), [{op:'ticket.choices', args:{ticket:'t_abc123', was:'40 people come', to:'About 45 people'}}]);
  assert.equal(st.guess, null); assert.equal(s.phase().phase, 'ready');
});
test('a blank opens empty; empty or unchanged saves nothing', async () => {
  const s = setup({t:ticket({assumed:['40 people come'], open:['Who pays for drinks']})}), st = s.begin();
  st.all = true;
  all(s.page()).find(n => n.props?.['aria-label'] === 'Fill in: Who pays for drinks').click();
  assert.equal(st.guess.value, '');
  s.c.guessSave(s.t, st); assert.equal(st.guess, null);
  s.c.guessStart(s.t, st, '40 people come', false); s.c.guessSave(s.t, st);
  await new Promise(r => setTimeout(r, 0)); assert.deepEqual(s.calls, []);
});
test('what the person said stands first and says what it is about', () => {
  const s = setup({t:ticket({said:[{text:'The company', was:'Who pays for drinks', about:'open'}], assumed:['It is in June']})}); s.begin();
  assert.match(words(s.page()), /You said:\s+Who pays for drinks:\s+The company/);
});
test('the example picture opens and closes', () => {
  const s = setup({t:ticket({picture:{title:'Party', rows:['Place 1']}})}), st = s.begin();
  all(s.page()).find(n => words(n) === 'Show it bigger' && n.tag === 'button').click();
  assert.equal(st.big, true); assert.ok(buttons(s.page()).includes('Show it smaller'));
  assert.equal(s.phase().phase, 'ready', 'looking at it does not hold the start');
});
