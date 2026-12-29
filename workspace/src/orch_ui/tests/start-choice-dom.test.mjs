// ORCH-485: UI.startButton (static/start-choice.js) on a tiny DOM: one click starts the usual way, the caret opens the
// Start choice, the button says Starting… until the helper runs, a double click sends one start, greyed choices say why.
import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {readFileSync} from 'node:fs';
const require = createRequire(import.meta.url);

class N {
  constructor(tag) { Object.assign(this, {tag, children: [], parent: null, attrs: {}, dataset: {}, className: '', own: '', hidden: false, disabled: false, open: false, id: '', title: '', listeners: {}}); }
  set textContent(v) { this.own = String(v); this.children = []; }
  get textContent() { return this.own + this.children.map(c => c.textContent).join(''); }
  get firstChild() { return this.children[0] || null; }
  get isConnected() { let n = this; while (n.parent) n = n.parent; return n.tag === '#root'; }
  adopt(c) { if (!(c instanceof N)) c = Object.assign(new N('#text'), {own: String(c)}); c.parent?.children.splice(c.parent.children.indexOf(c), 1); c.parent = this; return c; }
  append(...c) { c.forEach(x => this.children.push(this.adopt(x))); }
  replaceChildren(...c) { this.children.forEach(x => { x.parent = null; }); this.children = []; this.own = ''; this.append(...c); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  removeAttribute(k) { delete this.attrs[k]; if (k === 'disabled') this.disabled = false; }
  getAttribute(k) { return this.attrs[k] ?? null; }
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  dispatch(t) { const e = {defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }}; (this.listeners[t] || []).forEach(f => f(e)); return e; }
  click() { if (this.disabled) return; const e = this.dispatch('click'); if (this.tag === 'summary' && !e.defaultPrevented && this.parent?.tag === 'details') { this.parent.open = !this.parent.open; this.parent.dispatch('toggle'); } }
  contains(n) { for (; n; n = n.parent) if (n === this) return true; return false; }
  focus() { doc.activeElement = this; }
  querySelector() { return null; }
  all(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach(c => c.all(pred, out)); return out; }
  find(pred) { return this.all(pred)[0] || null; }
}
const doc = {activeElement: null, createElement: tag => new N(tag), createTextNode: t => Object.assign(new N('#text'), {own: String(t)})};
Object.defineProperty(N.prototype, 'disabledAttr', {get() { return this.disabled; }});
// setAttribute('disabled', '') in the widget goes through attr(); mirror it on the property like a browser does
const setA = N.prototype.setAttribute;
N.prototype.setAttribute = function (k, v) { setA.call(this, k, v); if (k === 'disabled') this.disabled = true; };

// Pick a value in one of the Start choice's small selects, as select.js does: set the value, send change.
function pick(m, what, v) { const s = m.q(n => n.dataset.startPick === what); s.value = v; s.dispatch('change'); }
const tick = () => new Promise(r => setImmediate(r));
function mount(o = {}) {
  globalThis.document = doc;
  globalThis.window = {};
  for (const f of ['../static/start-choice-state.js', '../static/start-choice.js']) delete require.cache[require.resolve(f)];
  window.StartChoiceState = require('../static/start-choice-state.js');
  require('../static/start-choice.js');
  const root = new N('#root'), host = new N('div');
  root.append(host);
  if (o.inLayer) host.closest = sel => sel === '.menu-layer' ? root : null;  // the host sits in a top-layer menu
  const sent = [], toasts = [];
  let reply = {ok: true};
  const send = async (op, args) => { sent.push([op, args]); return typeof reply === 'function' ? reply(op, args) : reply; };
  const btn = window.UI.startButton(host, Object.assign({ticket: 't_1', name: 'ORCH-12', send, toast: (t, k, again) => toasts.push(again ? [t, k, again] : [t, k]),
    agents: [{name: 'claude', label: 'Claude Code', models: true, chosen: true}, {name: 'codex', label: 'Codex', models: false}],
    sessions: {sessions: []}, runs: {}, settings: {live_max: 6}, line: {waiting: []}}, o));
  const q = pred => host.find(pred);
  const main = () => q(n => n.dataset.start === 'main');
  return {host, btn, sent, toasts, q, main, setReply: r => { reply = r; }, ui: window.UI};
}

test('with no earlier session the main button says Start helper and one click starts on the usual tool', async () => {
  const m = mount();
  assert.equal(m.main().textContent, 'Start helper');
  m.main().click();
  await tick();
  assert.deepEqual(m.sent, [['run.start', {ticket: 't_1'}]]);
  assert.match(m.toasts[0][0], /starts on ORCH-12/);
});

test('with an earlier session here the main button says Continue', () => {
  const m = mount({sessions: {sessions: [{id: 's1', title: 'Draft', reopenable: true, turns: 4, last_used: '2026-11-17T10:00:00Z'}]}});
  assert.equal(m.main().textContent, 'Continue');
});

test('ORCH-667: after a stop the kept conversation (in use, not reopenable) gives Continue', () => {
  const m = mount({sessions: {available: true, sessions: [{id: 's1', title: 'Ship it', current: true, reopenable: false, readable: true, turns: 3, last_used: '2026-11-18T20:30:00Z'}]}});
  assert.equal(m.main().textContent, 'Continue');
});

test('Starting… until the helper runs; a double click and a second button for the same ticket send one start', async () => {
  const m = mount();
  const other = new N('div');
  m.host.parent.append(other);
  const second = m.ui.startButton(other, {ticket: 't_1', name: 'ORCH-12', send: async (op, args) => { m.sent.push([op, args]); return {ok: true}; }, sessions: {sessions: []}, agents: []});
  m.main().click();
  m.main().click(); // the button is already disabled: the second click does nothing
  other.find(n => n.dataset.start === 'main').click();
  await tick();
  assert.equal(m.sent.length, 1);
  const b = m.main();
  assert.equal(b.disabled, true);
  assert.equal(b.getAttribute('aria-busy'), 'true');
  assert.match(b.textContent, /Starting…/);
  assert.equal(m.q(n => n.tag === 'summary').getAttribute('aria-disabled'), 'true', 'the caret is greyed too');
  assert.ok(m.q(n => n.getAttribute('role') === 'status' && /Starting the helper on ORCH-12/.test(n.textContent)));
  assert.match(other.find(n => n.dataset.start === 'main').textContent, /Starting…/, 'the other button shows the same state');
  m.btn.update({running: true});
  assert.equal(m.main().disabled, true, 'a helper works now: the main button is greyed');
  assert.doesNotMatch(m.main().textContent, /Starting/);
  second.update({running: true});
});

test('a busy refusal to a second start is quiet; a real refusal shows its words and ends Starting', async () => {
  const m = mount();
  m.setReply({ok: false, text: 'An agent is already working on this ticket (started by lume today 11:02).'});
  m.main().click();
  await tick();
  assert.deepEqual(m.toasts, []);
  m.setReply({ok: false, text: 'That is not a tool name.'});
  m.main().click();
  await tick();
  // ORCH-1362: the refusal says what to do and carries Try again, which sends the same start once more
  assert.equal(m.toasts.length, 1);
  assert.deepEqual(m.toasts[0].slice(0, 2), ['That is not a tool name.', 'error']);
  assert.equal(m.toasts[0][2].label, 'Try again');
  assert.equal(m.main().disabled, false);
  const before = m.sent.length;
  m.toasts[0][2]();
  await tick();
  assert.equal(m.sent.length, before + 1, 'Try again sent the start again');
  assert.deepEqual(m.sent.at(-1), m.sent.at(-2));
});

// ORCH-3412 (owner report r-1207-2011): Try again after "another session holds the ticket" was refused the same way
const HELD = 'No helper started: Claude works on this ticket in its own session (last write 19:46, 85 min ago). Tell that session, or start a helper anyway: orch run start ALTY-62 --take-over.';
test('a start refused because another session holds the ticket offers Take over with a one-line confirm', async () => {
  const m = mount();
  m.setReply({ok: false, text: HELD, held: {by: 'agent:claude', at: 0, quiet_minutes: 85, quiet: true}});
  m.main().click();
  await tick();
  assert.equal(m.toasts.length, 1);
  const [text, kind, act] = m.toasts[0];
  assert.equal(kind, 'error');
  assert.equal(act.label, 'Take over', 'not Try again: that is refused the same way');
  assert.match(text, /last write 19:46, 85 min ago/);
  assert.match(text, /85 min ago\)\. It may be closed or left open\. Take over to start a helper here\.$/);
  assert.doesNotMatch(text, /orch run start|--take-over/, 'no command line for the person');
  const before = m.sent.length;
  act();  // first click: the confirm, nothing sent yet
  await tick();
  assert.equal(m.sent.length, before);
  const [ask, , yes] = m.toasts.at(-1);
  assert.equal(ask, 'Take over? A helper starts here; the other session keeps running until you close it.');
  assert.equal(yes.label, 'Take over');
  m.setReply({ok: true});
  yes();
  await tick();
  assert.deepEqual(m.sent.at(-1), ['run.start', {ticket: 't_1', take_over: true}]);
  assert.match(m.toasts.at(-1)[0], /starts on ORCH-12/);
});

test('a session that wrote a moment ago is not called quiet; a fresh start keeps fresh when taken over', async () => {
  const m = mount({fresh: true, label: 'Start fresh'});
  m.setReply({ok: false, text: HELD.replace('85 min ago', '3 min ago'), held: {by: 'agent:claude', at: 0, quiet_minutes: 3, quiet: false}});
  m.main().click();
  await tick();
  assert.match(m.toasts[0][0], /Take over to start a helper here instead\.$/);
  m.toasts[0][2]();
  await tick();
  m.toasts.at(-1)[2]();
  await tick();
  assert.deepEqual(m.sent.at(-1), ['run.start', {ticket: 't_1', fresh: true, take_over: true}]);
});

test('a start after the holding session ended says so in front of the started notice', async () => {
  const m = mount();
  const st = {holder_ended: 'The earlier session of agent:claude on this ticket has ended (last write 19:46, 85 min ago).'};
  m.setReply({ok: true, state: st});
  m.main().click();
  await tick();
  assert.equal(m.toasts[0][0], 'The earlier session of agent:claude on this ticket has ended (last write 19:46, 85 min ago). The helper starts on ORCH-12.');
  assert.equal('holder_ended' in st, false, 'said once: the key leaves the page state');
});

test('a held refusal whose words lack the usual tail still never shows the command line', () => {
  const S = require('../static/start-choice-state.js');
  const t = S.heldText('No helper started: Claude works on this ticket in its own session (last write 19:46, 3 min ago). Start one anyway: orch run start X-1 --take-over.', {quiet: false});
  assert.doesNotMatch(t, /orch run start/);
});

test('the caret opens the Start choice: fresh start with tool and model, sends the picked tool and model', async () => {
  const m = mount({model: {name: 'opus', by: 'orch'}, runs: {t_9: {running: true}}});
  m.q(n => n.tag === 'summary').click();
  assert.ok(m.q(n => n.className === 'live-start-h' && n.textContent === 'Start a helper'));
  assert.ok(m.q(n => n.textContent === '1 of 6 places in use' && n.className.includes('live-places')));
  assert.equal(m.q(n => n.dataset.start === 'continue'), null, 'no Continue without an earlier session');
  pick(m, 'model', 'sonnet');
  m.q(n => n.dataset.start === 'fresh').click();
  await tick();
  assert.deepEqual(m.sent, [['ticket.model', {ticket: 't_1', model: 'sonnet'}], ['run.start', {ticket: 't_1', fresh: true}]]);
});

test('a tool without models says so instead of the model picker', () => {
  const m = mount();
  m.q(n => n.tag === 'summary').click();
  assert.equal(m.q(n => n.dataset.startPick === 'tool').dataset.prefix, 'Tool', 'the tool picker says Tool on its face (owner, ORCH-488)');
  pick(m, 'tool', 'codex');
  assert.equal(m.q(n => n.dataset.startPick === 'model'), null);
  assert.ok(m.q(n => n.textContent === 'This tool uses its own model.'));
});

test('earlier sessions: the newest shows, the rest fold out behind Show more', () => {
  const s = i => ({id: 's' + i, title: 'T' + i, reopenable: true, turns: 2, last_used: '2026-11-1' + (8 - i) + 'T10:00:00Z'});
  const m = mount({sessions: {sessions: [s(1), s(2), s(3)]}});
  m.btn.open();
  const rows = m.host.all(n => n.className === 'live-hist-row');
  assert.deepEqual(rows.map(r => r.hidden), [false, true, true]);
  const tog = m.q(n => 'startMore' in n.dataset);
  assert.equal(tog.textContent, 'Show 2 more');
  tog.click();
  assert.deepEqual(rows.map(r => r.hidden), [false, false, false]);
  assert.equal(tog.textContent, 'Show less');
  assert.equal(tog.getAttribute('aria-expanded'), 'true');
});

test('no earlier sessions: no Earlier sessions part', () => {
  const m = mount();
  m.btn.open();
  assert.equal(m.q(n => n.dataset.key === 'start-earlier'), null);
});

test('a greyed Reopen says why, tied to the button', () => {
  const m = mount({sessions: {sessions: [
    {id: 's1', title: 'Draft', reopenable: true, turns: 4, last_used: '2026-11-17T10:00:00Z'},
    {id: 's2', title: 'Photos', reopenable: false, label: 'Codex', last_used: '2026-11-16T09:00:00Z'}]}});
  m.q(n => n.tag === 'summary').click();
  const off = m.q(n => n.dataset.start === 'reopen' && n.dataset.id === 's2');
  assert.equal(off.disabled, true);
  const why = m.q(n => n.id === off.getAttribute('aria-describedby'));
  assert.equal(why.textContent, 'On another computer, so it cannot be reopened here.');
  assert.equal(m.q(n => n.dataset.start === 'reopen' && n.dataset.id === 's1').disabled, false);
  assert.ok(m.q(n => n.dataset.start === 'continue'), 'Continue is offered');
});

test('no helper tool on this computer: the main button and Fresh start are greyed and say why', () => {
  const m = mount({agents: []});
  assert.equal(m.main().disabled, true);
  const line = m.q(n => n.id === m.main().getAttribute('aria-describedby'));
  assert.equal(line.textContent, 'No helper tool is set up yet.');
  assert.equal(line.hidden, false);
  m.btn.open();
  const fresh = m.q(n => n.dataset.start === 'fresh');
  assert.equal(fresh.disabled, true);
  assert.equal(m.q(n => n.id === fresh.getAttribute('aria-describedby')).textContent, 'No helper tool is set up yet.');
});

test('Send and start: the page sends its message first, and nothing starts when it stops', async () => {
  let stop = false;
  const m = mount({label: 'Send and start helper', before: async () => stop ? null : [['run.send', {ticket: 't_1', text: 'hi'}]]});
  assert.equal(m.main().textContent, 'Send and start helper');
  stop = true;
  m.main().click();
  await tick();
  assert.deepEqual(m.sent, []);
  stop = false;
  m.main().click();
  await tick();
  assert.deepEqual(m.sent.map(s => s[0]), ['run.send', 'run.start']);
});

test('fresh: the main button is a fresh start on the usual tool and model, with the page word', async () => {
  const m = mount({fresh: true, label: 'Start fresh', sessions: {sessions: [{id: 's1', title: 'D', reopenable: true, last_used: '2026-11-17T10:00:00Z'}]}});
  assert.equal(m.main().textContent, 'Start fresh');
  m.main().click();
  await tick();
  assert.deepEqual(m.sent, [['run.start', {ticket: 't_1', fresh: true}]]);
});

test('caretOnly: only the caret; before gets the start the person picked', async () => {
  let got = null;
  const m = mount({caretOnly: true, before: async ops => { got = ops; return [['run.send', {ticket: 't_1', text: 'hi'}]]; }});
  assert.equal(m.main(), null);
  m.btn.open();
  m.q(n => n.dataset.start === 'fresh').click();
  await tick();
  assert.deepEqual(got, [['run.start', {ticket: 't_1', fresh: true}]]);
  assert.deepEqual(m.sent.map(s => s[0]), ['run.send', 'run.start']);
  assert.equal(m.btn.starting(), true);
});

test('while the earlier sessions load, Continue shows only for a ticket that ran before', () => {
  const never = mount({sessions: null, hasSessions: false});
  never.btn.open();
  assert.equal(never.q(n => n.dataset.start === 'continue'), null);
  assert.equal(never.q(n => n.dataset.key === 'start-earlier'), null, 'no Loading line for a ticket that never ran');
  const ran = mount({sessions: null, hasSessions: true});
  ran.btn.open();
  assert.ok(ran.q(n => n.dataset.start === 'continue'));
});

test('start() is the main click from elsewhere; start("fresh") starts fresh; neither runs twice', async () => {
  const m = mount();
  m.btn.start();
  m.btn.start('fresh');
  await tick();
  assert.deepEqual(m.sent, [['run.start', {ticket: 't_1'}]]);
});

test('a refresh right after the caret opened the choice keeps it open (its toggle event comes later)', () => {
  const m = mount({sessions: null});
  const menu = m.q(n => n.tag === 'details');
  menu.open = true; /* the browser opened it; the toggle event has not fired yet */
  m.btn.update({sessions: {sessions: []}});
  const now = m.q(n => n.tag === 'details');
  assert.notEqual(now, menu, 'the refresh drew the button again');
  assert.equal(now.open, true, 'the refresh closed the Start choice');
  assert.ok(m.q(n => n.textContent === 'Fresh start'), 'the open choice shows its rows');
});

test('the Start choice is a group, not a menu: its buttons stay buttons however the page draws it (ORCH-555)', () => {
  // components.js turns the buttons of a role-less .menu-pop into menuitems, but only when the pop already holds them
  // on its first pass: a redraw with the choice open made Fresh start a menuitem, and the click-through missed it.
  const m = mount();
  const pop = m.q(n => n.className.includes('start-pop'));
  assert.equal(pop.getAttribute('role'), 'group');
  assert.equal(pop.getAttribute('aria-label'), 'Start choice');
  m.q(n => n.tag === 'summary').click();
  assert.equal(m.q(n => n.dataset.start === 'fresh').getAttribute('role'), null, 'Fresh start keeps the button role');
});

// ORCH-2201 (owner, ORCH-2188 K a): the inline Start choice of a ticket that waits says why first, then Continue and a small Fresh start link.
const SESS = {sessions: [{id: 's1', title: 'Draft', reopenable: true, turns: 4, last_used: '2026-11-17T10:00:00Z'}]};
const ASK = {question: {id: 'q1', text: 'Run the gold steps on INT now?', options: []}, review: null, href: '#ticket/t_1'};
test('Why it waits comes first with the question and an answer field; Continue is the main button, Fresh start is a small link', async () => {
  const answers = [];
  const m = mount({inline: true, sessions: SESS, why: {...ASK, answer: async a => { answers.push(a); return {ok: true}; }}});
  assert.ok(m.q(n => n.dataset.key === 'start-why'), 'the why box is drawn');
  assert.match(m.q(n => n.dataset.key === 'start-why').textContent, /Why it waits.*The helper asked: Run the gold steps on INT now\?/);
  assert.equal(m.q(n => n.textContent === 'Start a helper'), null, 'no title above it');
  assert.equal(m.q(n => n.dataset.start === 'continue').className, 'btn primary');
  assert.equal(m.q(n => n.dataset.start === 'fresh'), null, 'Fresh start waits behind its link');
  const input = m.q(n => n.dataset.key === 'start-why-text');
  input.value = 'Tonight';
  m.q(n => n.dataset.key === 'start-why-send').click();
  await tick();
  assert.deepEqual(answers, ['Tonight']);
  m.q(n => n.dataset.key === 'start-fresh-link').click();
  assert.ok(m.q(n => n.dataset.start === 'fresh'), 'the link opens the fresh start with tool and model');
});
test('a waiting review shows Open instead of an answer field; a ticket that waits on nothing keeps the plain choice', () => {
  const m = mount({inline: true, sessions: SESS, why: {question: null, review: {text: 'Waits for your review'}, href: '#ticket/t_1'}});
  const open = m.q(n => n.dataset.key === 'start-why-open');
  assert.equal(open.getAttribute('href'), '#ticket/t_1');
  assert.equal(m.q(n => n.dataset.key === 'start-why-text'), null);
  const plain = mount({inline: true, sessions: SESS});
  assert.equal(plain.q(n => n.dataset.key === 'start-why'), null);
  assert.ok(plain.q(n => n.textContent === 'Start a helper'));
});

test('ORCH-2295: a ticket that waits in line can be taken out of it with one click (the stop path)', async () => {
  const m = mount({line: {waiting: ['t_0', 't_1']}});
  assert.equal(m.main().disabled, true, 'a second start is greyed while it waits');
  m.q(n => n.tag === 'summary').click();
  assert.ok(m.q(n => n.tag === 'p' && n.textContent === 'ORCH-12 is number 2 of 2 in line. It starts by itself when a place is free.'));
  const leave = m.q(n => n.dataset.start === 'leave');
  assert.equal(leave.textContent, 'Take out of the line');
  leave.click();
  await tick();
  assert.deepEqual(m.sent, [['run.stop', {ticket: 't_1'}]]);
  assert.deepEqual(m.toasts, [['ORCH-12 no longer waits in line.', 'ok']]);
  const r = mount({line: {waiting: ['t_1']}});
  r.setReply({ok: false, text: 'The workspace is busy. Try again.'});
  r.q(n => n.tag === 'summary').click();
  r.q(n => n.dataset.start === 'leave').click();
  await tick();
  assert.deepEqual(r.toasts, [['The workspace is busy. Try again.', 'error']]);
  assert.equal(r.q(n => n.dataset.start === 'leave').disabled, false, 'it can be pressed again');
});

// ORCH-3732: a start greyed because the helper tool is not signed in shows the page's one way out (o.fix) under the
// reason; a start that can go shows none.
test('ORCH-3732: o.fix puts the page\'s Sign in under a greyed start, and nothing when it can start', () => {
  const said = [];
  const fix = reason => { said.push(reason); const b = new N('button'); b.textContent = 'Sign in'; return b; };
  const reason = 'Claude Code is not signed in yet. Helpers start no new work until you sign in.';
  const m = mount({unavailable: {claude: reason}, fix});
  assert.equal(m.main().disabled, true);
  const slot = m.q(n => n.className === 'start-fix');
  assert.equal(slot.hidden, false);
  assert.equal(slot.children[0].textContent, 'Sign in');
  assert.deepEqual(said, [reason]);
  const ok = mount({fix});
  assert.equal(ok.main().disabled, false);
  assert.equal(ok.q(n => n.className === 'start-fix').hidden, true);
});

// ORCH-4885: Usage's "why" label (.start-row .start-why) put its colon behind every greyed Start's reason ("first.:").
test('no style adds words behind the reason line of a greyed Start', () => {
  for (const f of ['widgets.css', 'components.css']) {
    const css = readFileSync(new URL('../static/' + f, import.meta.url), 'utf8');
    for (const [sel] of css.matchAll(/[^{},]*\.start-why::?(?:after|before)/g)) assert.match(sel.trim(), /^\.start-row /, f + ': ' + sel.trim());
  }
});

// ORCH-4886: the Live panel shows the choice itself (inline), with no main button: Sign in follows the reason there, once.
test('ORCH-4886: the inline choice shows the Sign in under its greyed start, once, also when the ticket waits for the person', () => {
  const reason = 'Your helper is not signed in yet. Helpers start no new work until you sign in.';
  const fix = r => { if (r !== reason) return null; const b = new N('button'); b.textContent = 'Sign in'; return b; };
  const fixes = m => m.host.all(n => n.className === 'start-fix' && !n.hidden && n.children.length);
  const both = {claude: reason, codex: reason};
  const fresh = mount({inline: true, unavailable: both, fix});
  const row = fresh.q(n => n.dataset.key === 'start-fresh'), kids = row.children[0].children;
  assert.equal(fresh.q(n => n.dataset.start === 'fresh').disabled, true);
  assert.equal(kids.at(-2).textContent, reason);
  assert.equal(kids.at(-1).className, 'start-fix', 'right after the reason');
  assert.equal(fixes(fresh).length, 1);
  const sessions = {sessions: [{id: 's1', title: 'Draft', reopenable: true, agent: 'claude', turns: 4, last_used: '2026-11-17T10:00:00Z'}]};
  const cont = mount({inline: true, unavailable: both, fix, sessions});
  assert.equal(cont.q(n => n.dataset.start === 'continue').disabled, true);
  assert.equal(fixes(cont).length, 1, 'Continue and Fresh start share the one Sign in');
  const waits = mount({inline: true, unavailable: both, fix, sessions, why: {review: {text: 'Waits for your review'}, href: '#x'}});
  assert.equal(fixes(waits).length, 1);
  cont.btn.update({unavailable: {}});
  assert.equal(fixes(cont).length, 0, 'signed in: it goes');
  assert.equal(cont.q(n => n.dataset.start === 'continue').disabled, false);
  assert.equal(fixes(mount({inline: true, holdReason: 'Answer the question first.', fix})).length, 0, 'no way out for another reason');
});

// e2e r12 #5: a ticket that waits for an answer starts nothing; the button is greyed and says why, so no toast lies.
test('holdReason greys Start with the reason and a click starts nothing', async () => {
  const m = mount({holdReason: 'Answer the question first.'});
  assert.equal(m.main().disabled, true);
  assert.ok(m.q(n => n.className === 'start-why' && n.textContent === 'Answer the question first.'));
  const ok = mount({});
  assert.equal(ok.main().disabled, false);
});

// ORCH-5356: in a row's "…" menu (kit menu-layer) the Start choice opens in the top layer too, so that menu does not cut it.
test('inside a top-layer menu the Start choice is a top-layer menu too; elsewhere it is a plain menu', () => {
  assert.equal(mount().q(n => n.tag === 'details').className, 'menu');
  assert.equal(mount({inLayer: true}).q(n => n.tag === 'details').className, 'menu menu-layer');
});

// ORCH-5752: the starter lives as long as the page. A button it still tells keeps its whole removed table in memory:
// 12,000 nodes for every visit of the Tickets list, until the tab was closed.
const okSend = async () => ({ok: true});
const press = async (m, ticket) => { await m.ui.startStarter.start(ticket, [['run.start', {ticket}]], okSend); await tick(); };
function hundred() {
  const m = mount(), page = new N('div'), list = [];
  m.host.parent.append(page);
  for (let i = 0; i < 100; i++) {
    const host = new N('span');
    page.append(host);
    list.push(m.ui.startButton(host, {ticket: 't_row' + i, send: async () => ({ok: true})}));
  }
  assert.equal(m.ui.startStarter.listeners(), 102, 'the page\'s own notices, one button and the 100');
  return {m, page, list};
}
test('ORCH-5752: 100 removed Start buttons are all given back at the next start of another ticket', async () => {
  const {m, page} = hundred();
  page.replaceChildren();
  m.host.replaceChildren();
  await press(m, 't_other');
  assert.equal(m.ui.startStarter.listeners(), 1, 'only the page\'s own notices are left');
});
test('ORCH-5752: destroy gives a button back at once, without any start', () => {
  const {m, page, list} = hundred();
  page.replaceChildren();
  list.forEach(b => b.destroy());
  assert.equal(m.ui.startStarter.listeners(), 2);
});
test('ORCH-5752: a button still on the page, and one built before its notice shows, keep hearing starts', async () => {
  const m = mount(), later = new N('span');
  m.ui.startButton(later, {ticket: 't_late', send: async () => ({ok: true})});
  await press(m, 't_other');
  m.host.parent.append(later);
  m.ui.startStarter.start('t_late', [['run.start', {ticket: 't_late'}]], okSend);
  assert.ok(later.find(n => n.textContent === 'Starting…'), 'the notice says Starting…');
  m.main().click();
  assert.ok(m.q(n => n.textContent === 'Starting…'));
});

test('ORCH-5752: a start goes through the send of the button that was pressed; the starter keeps no button\'s send', async () => {
  const m = mount(), mine = [], host = new N('div');
  m.host.parent.append(host);
  m.ui.startButton(host, {ticket: 't_2', send: async (op, args) => { mine.push([op, args]); return {ok: true}; }, agents: [{name: 'claude', label: 'Claude Code', chosen: true}], sessions: {sessions: []}});
  host.find(n => n.dataset.start === 'main').click();
  await tick();
  assert.deepEqual(mine, [['run.start', {ticket: 't_2'}]]);
  assert.deepEqual(m.sent, [], 'not through the first button of the page');
});
