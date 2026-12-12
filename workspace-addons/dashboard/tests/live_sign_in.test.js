// ORCH-3732: while the helper tool is not signed in, Live's starts that need it are off (a real disabled property, as
// the dashboard's h() sets it) with the one sentence and Sign in; the plain terminal stays on.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const SRC = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/live.js'), 'utf8');
const KINDS = [{kind:'empty', say:'Start a helper'}, {kind:'chat', say:'Start a chat'}, {kind:'terminal', say:'Open a terminal'}, {kind:'manager', say:'Start the manager'}];
function context(off) {
  // h() as app.js: className, hidden and disabled are properties, the rest attributes
  const h = (tag, attrs = {}, ...kids) => { const n = {tag, attrs:{}, kids:kids.flat().filter(x => x != null)};
    for (const [k, v] of Object.entries(attrs || {})) { if (v == null) continue; if (['className', 'hidden', 'disabled'].includes(k)) n[k] = v; else n.attrs[k] = v; }
    return n; };
  const c = {h, fragment:(...k) => ({tag:'#frag', kids:k}), iconEl:() => null, liveSessions:() => [], liveBarNewOpen:() => null, state:{logins:{}},
    signInNotice:(logins, key, tool) => ({tag:'div', attrs:{}, tool, kids:['Codex is not signed in yet. Helpers start no new work until you sign in.', 'Sign in']}),
    window:{addEventListener() {}}, document:{addEventListener() {}}, addEventListener() {}};
  vm.createContext(c);
  try { vm.runInContext(SRC, c); } catch (_) { /* page code that needs the full dashboard is not used here */ }
  c.window.LiveNew = {kinds:KINDS, signedOut:() => off, tool:() => 'codex'};  // the bar's LiveNew (pages/livebar.js)
  return c;
}
const buttons = n => n.tag === '#frag' ? n.kids[0].kids : n.kids;

test('ORCH-3732: signed out, Start a helper, a chat and the manager are off; Open a terminal stays on; the notice follows', () => {
  const c = context('Codex is not signed in yet. Helpers start no new work until you sign in.');
  const out = vm.runInContext('liveNewButtons()', c);
  assert.equal(out.tag, '#frag');
  assert.deepEqual(buttons(out).map(b => [b.attrs['data-live-new'], b.disabled === true]),
    [['empty', true], ['chat', true], ['terminal', false], ['manager', true]]);
  assert.equal(out.kids[1].id, 'live-sign-in');
  assert.equal(out.kids[1].tool, 'codex', 'the notice names the tool of the Runs on row, the one the starts use');
});
test('ORCH-3732: signed in, every start is on and no notice', () => {
  const c = context('');
  const out = vm.runInContext('liveNewButtons()', c);
  assert.notEqual(out.tag, '#frag');
  assert.ok(buttons(out).every(b => b.disabled === false));
});
