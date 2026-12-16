'use strict';
// ORCH-817: Stop and End session for every session of the live page (pages/live-end.js): what each does for a
// ticket's helper and the four sessions without a ticket, the one question before End, the idle note.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const web = path.join(__dirname, '../src/orch_dashboard/web');
const source = fs.readFileSync(path.join(web, 'pages/live-end.js'), 'utf8');
const {liveEndModel, liveEndWords, liveEndIdleText, liveQuietWord, liveEndLogin, liveFailText, LIVE_END_IDLE_STOP} = require(path.join(web, 'pages/live-end.js'));
const plain = x => JSON.parse(JSON.stringify(x));

test('a ticket helper: Stop is run.interrupt, End is run.stop, Start again is run.start', () => {
  const m = liveEndModel({id:'t_abc123', kind:'', status:'working', lines:[]});
  assert.equal(m.on, true); assert.equal(m.stop, true); assert.equal(m.busy, true); assert.equal(m.hung, false);
  assert.deepEqual(plain(m.stopOp), ['run.interrupt', {ticket:'t_abc123'}]);
  assert.deepEqual(plain(m.endOp), ['run.stop', {ticket:'t_abc123'}]);
  assert.deepEqual(plain(m.startOp), ['run.start', {ticket:'t_abc123'}]);
});

for (const kind of ['manager', 'empty', 'chat']) {
  test(`the ${kind} session: Stop is run.interrupt on its hidden ticket, End is session.end ${kind}`, () => {
    const m = liveEndModel({id:'t_hid123', kind, status:'needs-you', lines:[]});
    assert.equal(m.on && m.stop && m.busy, true);
    assert.deepEqual(plain(m.stopOp), ['run.interrupt', {ticket:'t_hid123'}]);
    assert.deepEqual(plain(m.endOp), ['session.end', {kind}]);
    assert.deepEqual(plain(m.startOp), ['session.new', {kind}]);
  });
}

test('the plain terminal: no Stop (no step), End is session.end terminal while it is open', () => {
  const m = liveEndModel({id:'t_ter123', kind:'terminal', status:'idle', lines:[]});
  assert.equal(m.on, true); assert.equal(m.stop, false); assert.equal(m.hung, false);
  assert.deepEqual(plain(m.endOp), ['session.end', {kind:'terminal'}]);
  assert.equal(liveEndModel({id:'t_ter123', kind:'terminal', status:'closed'}).on, false);
});

test('an ended or never started session has neither; an idle helper has End and Start again, Stop greyed', () => {
  assert.equal(liveEndModel({id:'t_abc123', status:'closed'}).on, false);
  assert.equal(liveEndModel({id:'t_abc123', status:'in-line'}).on, false);
  assert.equal(liveEndModel(null).on, false);
  const idle = liveEndModel({id:'t_abc123', kind:'manager', status:'idle', lines:['⏺ done']});
  assert.equal(idle.on && idle.stop && idle.hung, true); assert.equal(idle.busy, false);
});

test('a helper whose login changed counts as hung even while it says working', () => {
  assert.equal(liveEndLogin(['  ⎿ API Error: 401 · Please run /login']), true);
  assert.equal(liveEndLogin(['Invalid API key · Fix external API key']), true);
  assert.equal(liveEndLogin(['⏺ Bash(pytest)', '  ⎿ 12 passed']), false);
  const m = liveEndModel({id:'t_abc123', kind:'chat', status:'working', lines:['Please run /login']});
  assert.equal(m.hung && m.login, true); assert.equal(m.busy, false);
});

test('the one question before End, in plain words; the terminal keeps nothing', () => {
  assert.deepEqual(liveEndWords('Manager', 'manager'), {ask:'End Manager?', why:'It stops now. Its conversation is kept: continue it later, or reopen it from History.', done:'Manager ended. Its conversation is in History.'});
  assert.deepEqual(liveEndWords('', 'terminal'), {ask:'End the plain terminal?', why:'The terminal closes. Its output is not kept.', done:'Plain terminal closed.'});
  assert.equal(liveEndWords('', '').ask, 'End this session?');
});

test('ORCH-2201: a quiet session has no notice; only a helper that looks stuck (or lost its login) gets the slim line', () => {
  const quiet = liveEndModel({id:'t_abc123', kind:'', status:'idle', word:'Idle', lines:[]});
  assert.equal(quiet.hung, true); assert.equal(quiet.stuck, false);  // Restart stays reachable, but no line shows
  assert.equal(liveEndModel({id:'t_abc123', kind:'', status:'working', word:'Blocked', lines:[]}).stuck, true);
  assert.equal(liveEndModel({id:'t_man', kind:'manager', status:'idle', word:'Idle', lines:[]}).stuck, false);
  assert.equal(liveEndModel({id:'t_abc123', kind:'', status:'working', word:'Working', lines:['Please run /login']}).stuck, true);
  assert.deepEqual(liveEndIdleText({login:false}), {head:'Looks blocked', tail:''});
  assert.match(liveEndIdleText({login:true}).head, /login changed/);
  assert.match(source, /box\.hidden = !m\.stuck/);
  assert.match(source, /'data-live-end':'restart'[^\n]*'Restart'\)/);
  assert.doesNotMatch(source, /Type a message below to give it work\. If it hangs/);
});

test('ORCH-2201: the pill says Quiet with the time', () => {
  assert.equal(liveQuietWord(null), 'Quiet'); assert.equal(liveQuietWord(30), 'Quiet');
  assert.equal(liveQuietWord(1200), 'Quiet 20 min'); assert.equal(liveQuietWord(7200), 'Quiet 2 h'); assert.equal(liveQuietWord(2 * 86400 + 5), 'Quiet 2 d');
});

test('End asks once; Start again ends then starts; a closed terminal pane goes away', () => {
  assert.match(source, /'data-live-end':'yes'[^\n]*'End session'\)/);
  assert.match(source, /'data-live-end':'no'[^\n]*'Keep it'\)/);
  assert.match(source, /what === 'restart' \|\| what === 'start'\) \{\n[^\n]*\n\s+const r = what === 'start' \? \{ok:true\} : await liveEndRun\(id, m\.endOp\), r2 = r\.ok \? await liveEndRun\(id, m\.startOp\) : r;/);
  assert.match(source, /m\.kind === 'terminal' && typeof liveLayerDo === 'function'\) liveLayerDo\(\{type:'close', key:id\}\)/);
});

test('a choice in a narrow pane\'s More closes More first; the pane header follows a login change', () => {
  assert.match(source, /b\.closest\('#live-dock'\)[\s\S]{0,160}const menu = liveLayerModel\(\)\.menu;\n\s+if \(menu\) liveLayerDo\(\{type:'menu', menu\}\);/);
  const layer = fs.readFileSync(path.join(web, 'pages/live-layer.js'), 'utf8');
  assert.match(layer, /\(m => \[m\.busy, m\.hung\]\)\(liveEndModel\(x\.live\)\)/);
});

test('the pane, the wall and the bar all use it, and the page loads it before the layer', () => {
  const index = fs.readFileSync(path.join(web, 'index.html'), 'utf8');
  const at = index.indexOf('pages/live-end.js');
  assert.ok(at > 0 && at < index.indexOf('pages/live-layer.js'));
  assert.match(fs.readFileSync(path.join(web, '../server.py'), 'utf8'), /live-end\|/);
  assert.match(fs.readFileSync(path.join(web, 'pages/livewall.js'), 'utf8'), /window\.liveEndMore\(s\.id, 'tile', liveWallLabel\(s\)\)/);
  const bar = fs.readFileSync(path.join(web, 'pages/livebar.js'), 'utf8');
  assert.match(bar, /window\.liveEndMore\(o\.id, 'bar', label\(o\)\)/);
  assert.match(bar, /addEventListener\('contextmenu'[\s\S]{0,200}window\.liveEndShow\('bar:' \+ c\.dataset\.lbarOpen\)/);
});

// ORCH-1362 (UX checklist D5, E3, L4): Stop is never greyed, and an error says what to do with one button that does it.
test('Stop is greyed only while its own request runs; pressed with nothing running it says so and what to do', () => {
  assert.doesNotMatch(source, /disabled:!m\.busy/);
  assert.match(source, /if \(what === 'stop' && !m\.busy\) toast\(LIVE_END_IDLE_STOP, 'ok'\)/);
  assert.match(LIVE_END_IDLE_STOP, /^Nothing is running right now.*Type a message below/);
});
test('an error toast says what went wrong and what to do; Try again does the same once more', () => {
  // the button names what to do (Try again), so the words only say what went wrong: the button is not named twice
  assert.equal(liveFailText('', 'Could not end the session.'), 'Could not end the session.');
  assert.equal(liveFailText('refused: the helper is busy', 'x'), 'refused: the helper is busy.');
  assert.equal(liveFailText('It did not start. Try again.', 'x'), 'It did not start. Try again.');
  assert.doesNotMatch(source, /Press ' \+ label|to do it again/, 'no "Press Try again to do it again"');
  for (const words of ['Could not stop the step.', 'Could not end the session.', 'Could not start it again.']) assert.match(source, new RegExp("window\\.liveFail\\([^;]*'" + words.replace('.', '\\.') + "'"), words);
  assert.match(source, /again\(r\.ok \? 'start' : 'restart'\)/, 'Start again that ended but did not start only starts on Try again');
});
test('every Focus page error goes through liveFail with a button, not a bare error toast', () => {
  for (const f of ['live-layer.js', 'live-model.js', 'live-perm.js', 'live-history.js', 'livebar.js', 'livesessions.js']) {
    const src = fs.readFileSync(path.join(web, 'pages', f), 'utf8');
    const bare = src.split('\n').filter(l => /toast\?\.\([^;]*'error'\)/.test(l) && !l.includes('window.liveFail'));
    assert.deepEqual(bare, [], f + ' has a bare error toast');
    // W-047 (28 Nov): the bar keeps a failed start in its pane (or under the row) with Try again; it shows no toast
    assert.match(src, f === 'livebar.js' ? /liveFailText\(r\.text, 'It did not start\.'\)/ : /window\.liveFail/, f);
  }
});

test('ORCH-3976: Plain terminal 2 and Empty helper 3 end and start only themselves, named by their id', () => {
  const t2 = liveEndModel({id:'t_ter222', kind:'terminal', number:2, status:'idle', lines:[]});
  assert.deepEqual(plain(t2.endOp), ['session.end', {kind:'terminal', session:'t_ter222'}]);
  const e3 = liveEndModel({id:'t_emp333', kind:'empty', number:3, status:'idle', lines:[]});
  assert.deepEqual(plain(e3.endOp), ['session.end', {kind:'empty', session:'t_emp333'}]);
  assert.deepEqual(plain(e3.startOp), ['session.new', {kind:'empty', session:'t_emp333'}]);
  const one = liveEndModel({id:'t_ter111', kind:'terminal', number:1, status:'idle', lines:[]});
  assert.deepEqual(plain(one.endOp), ['session.end', {kind:'terminal'}]);
});

// ORCH-3972 (owner on ORCH-3976 q1): a chat with a helper or a terminal is linked to a ticket by a click in its pane.
test('ORCH-3972: Link to a ticket: only an open empty helper or terminal, open tickets only, words per kind', () => {
  const E = require('../src/orch_dashboard/web/pages/live-end.js');
  assert.equal(E.liveBindable({id:'t_a', kind:'empty', status:'idle'}), true);
  assert.equal(E.liveBindable({id:'t_a', kind:'terminal', status:'idle'}), true);
  assert.equal(E.liveBindable({id:'t_a', kind:'terminal', status:'closed'}), false, 'an ended one is not linked');
  assert.equal(E.liveBindable({id:'t_a', kind:'manager', status:'idle'}), false, 'the Manager has no ticket');
  assert.equal(E.liveBindable({id:'t_a', kind:'', status:'working'}), false, 'a ticket\'s helper has its ticket');
  const list = E.liveBindChoices([{id:'t_a', key:'ORCH-1', title:'A', status:'open'}, {id:'t_b', status:'done'}, {id:'t_c', status:'dropped'},
    {id:'t_d', status:'open', session:'empty'}, {id:'t_e', status:'review', key:'ORCH-5', title:'E'}, null]);
  assert.deepEqual(list, [{id:'t_a', key:'ORCH-1', title:'A'}, {id:'t_e', key:'ORCH-5', title:'E'}], 'open tickets, never a session\'s own hidden one');
  assert.equal(E.liveBindChoices(Array.from({length:300}, (_, i) => ({id:'t_' + i, status:'open'}))).length, E.LIVE_BIND_MAX);
  assert.match(E.liveBindWhy('terminal'), /terminal shows on that ticket/);
  assert.match(E.liveBindWhy('empty'), /helper tracks its work/);
  const src = require('fs').readFileSync(require('path').join(__dirname, '../src/orch_dashboard/web/pages/live-end.js'), 'utf8');
  assert.match(src, /\['session\.bind', \{session:id, ticket\}\] : \['session\.unbind', \{session:id\}\]/, 'the dashboard actions of ORCH-3976');
  const layer = require('fs').readFileSync(require('path').join(__dirname, '../src/orch_dashboard/web/pages/live-layer.js'), 'utf8');
  assert.match(layer, /sess && typeof window\.liveBindButton === 'function' \? window\.liveBindButton\(key, label\) : null,\n\s*\.\.\.\(sess \? liveEndHere/, 'the button sits in the pane header');
});
