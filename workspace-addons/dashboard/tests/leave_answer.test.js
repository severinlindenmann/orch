// An answer pressed on Home waits 5 seconds (Undo). Going on to another page inside the dashboard in that time dropped
// it without a word: the question stayed open. It is sent when its card leaves, as when the tab is closed.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const web = path.join(__dirname, '../src/orch_dashboard/web');
const read = name => fs.readFileSync(path.join(web, name), 'utf8');
const State = require('../../../workspace/src/orch_ui/static/question-card-state.js');
const slice = (text, from, to) => { const at = text.indexOf(from); return text.slice(at, text.indexOf(to, at)); };

// the two places of render() where a card leaves the page, run as they are in app.js
const app = read('app.js');
const LEAVE = [
  slice(app, 'for (const [host, mounted] of mounts) { if (main.contains(host))', '\n'),
  slice(app, 'for (const [host, mounted] of mounts) if (!host.isConnected)', '\n'),
];

function page(reply) {
  const sent = [], toasts = [], stored = {};
  const window = {DashHelpers: require(path.join(web, 'helpers.js')), QuestionCardState: State, orch: {toast: (text, tone) => toasts.push([text, tone])}};
  const c = vm.createContext({window, setTimeout, mounts: new Map(), main: {contains: () => true}, addEventListener() {}, document: {addEventListener() {}}});
  vm.runInContext(slice(read('pages/ticket.js'), 'const sends = new WeakMap', 'function mountQuestion(') + '\nthis.sends = sends;', c);
  const storage = {getItem: k => stored[k] ?? null, setItem: (k, v) => { stored[k] = v; }, removeItem: k => { delete stored[k]; }};
  const send = async answer => { sent.push(answer); return reply; };
  const state = State.create({key: 'q1', storage, send});
  const mounted = {state, destroy: () => state.reset()};
  c.mounts.set({isConnected: false}, mounted);
  c.sends.set(mounted, send);
  return {c, state, sent, toasts};
}
const settle = () => new Promise(done => setTimeout(done, 20));

for (const [i, code] of LEAVE.entries()) {
  test('an answer in its Undo time is sent when its card leaves the page (' + (i ? 'redrawn away' : 'another page') + ')', async () => {
    const {c, state, sent, toasts} = page({status: 200});
    state.choose('Subject A');
    vm.runInContext(code, c);
    await settle();
    assert.deepEqual(sent, ['Subject A']);
    assert.equal(c.mounts.size, 0);
    assert.deepEqual(toasts, []);
  });
}

test('an answer taken back with Undo, or never given, is not sent', async () => {
  for (const undo of [true, false]) {
    const {c, state, sent} = page({status: 200});
    if (undo) { state.choose('Subject A'); state.undo(); }
    vm.runInContext(LEAVE[0], c);
    await settle();
    assert.deepEqual(sent, []);
  }
});

test('an answer that did not get through after the card left is said', async () => {
  for (const [reply, want] of [
    [{status: 0, message: 'orch did not answer.'}, [['orch did not answer.', 'error']]],
    [{status: 409, other: {text: 'Subject B', who: 'Marco', via: 'cli'}}, [['Already answered: Subject B · Marco · terminal', 'ok']]],
    [{status: 0, message: 'This question was taken back.', said: true}, []],
  ]) {
    const {c, state, toasts} = page(reply);
    state.choose('Subject A');
    vm.runInContext(LEAVE[0], c);
    await settle();
    assert.deepEqual(toasts, want);
  }
});
