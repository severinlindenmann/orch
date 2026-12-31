'use strict';
// ORCH-818: the permission row of a session without a ticket (pages/live-perm.js). The model is plain data.
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const P = require(path.join(__dirname, '../src/orch_dashboard/web/pages/live-perm.js'));
const claude = (extra = {}) => ({
  current: 'auto', label: 'Auto', full_warned: false, running: null, running_label: null,
  choices: [{mode: 'ask', label: 'Default', allowed: true}, {mode: 'edits', label: 'Accept edits', allowed: true},
    {mode: 'auto', label: 'Auto', allowed: true}, {mode: 'full', label: 'Bypass permissions', allowed: false}],
  ...extra,
});

test('nothing picked: the kind starts in its remembered mode', () => {
  const r = P.livePermRow({manager: claude()}, 'manager', '');
  assert.equal(r.cur, 'auto');
  assert.equal(r.label, 'Auto');
  assert.deepEqual(r.choices.map(c => c.allowed), [true, true, true, false]);
  assert.equal(r.warn, '');
  assert.deepEqual(P.livePermArgs('manager', ''), {kind: 'manager'});
});

test('a mode the workspace does not allow is never picked', () => {
  const r = P.livePermRow({manager: claude()}, 'manager', 'full');
  assert.equal(r.cur, 'auto');
});

test('bypass permissions warns once, until it was started once', () => {
  const allowed = claude({choices: claude().choices.map(c => ({...c, allowed: true}))});
  const r = P.livePermRow({manager: allowed}, 'manager', 'full');
  assert.equal(r.cur, 'full');
  assert.equal(r.label, 'Bypass permissions');
  assert.equal(r.warn, P.LIVE_PERM_WARN);
  assert.equal(P.livePermRow({manager: {...allowed, full_warned: true}}, 'manager', 'full').warn, '');
  assert.deepEqual(P.livePermArgs('manager', 'full'), {kind: 'manager', permissions: 'full'});
});

test('the pane line says the running mode in words', () => {
  const r = P.livePermRow({chat: claude({running: 'edits', running_label: 'Accept edits'})}, 'chat', '');
  assert.equal(P.livePermPaneText(r), 'Permissions: Accept edits');
  assert.equal(P.livePermPaneText(P.livePermRow({chat: claude()}, 'chat', '')), '');
});

test('the plain terminal, an unknown kind or an older orch: no row', () => {
  assert.equal(P.livePermRow({terminal: claude()}, 'terminal', ''), null);
  assert.equal(P.livePermRow(null, 'manager', ''), null);
  assert.equal(P.livePermRow({manager: {current: 'auto'}}, 'manager', ''), null);
  assert.deepEqual(P.livePermArgs('terminal', 'full'), {kind: 'terminal'});
});

// ORCH-5536: several empty helpers. The pane of number 2 shows and changes its own mode, never that of number 1.
test('ORCH-5536: a new mode on Empty helper 2 names it by its id; number 1 and the New menu send the kind', () => {
  assert.deepEqual(P.livePermArgs('empty', 'edits', {id: 't_emp222', number: 2}), {kind: 'empty', session: 't_emp222', permissions: 'edits'});
  assert.deepEqual(P.livePermArgs('empty', 'edits', {id: 't_emp111', number: 1}), {kind: 'empty', permissions: 'edits'});
  assert.deepEqual(P.livePermArgs('empty', 'edits'), {kind: 'empty', permissions: 'edits'});
  assert.deepEqual(P.livePermArgs('manager', 'auto', {id: 't_man111', number: 2}), {kind: 'manager', permissions: 'auto'});
});

test('ORCH-5536: each pane shows its own running mode', () => {
  const modes = {empty: claude({running: 'auto', running_label: 'Auto',
    sessions: {t_emp111: {running: 'auto', running_label: 'Auto'}, t_emp222: {running: 'ask', running_label: 'Default'}}})};
  const one = P.livePermRow(modes, 'empty', '', 't_emp111'), two = P.livePermRow(modes, 'empty', '', 't_emp222');
  assert.deepEqual([one.running, P.livePermPaneText(one)], ['auto', 'Permissions: Auto']);
  assert.deepEqual([two.running, P.livePermPaneText(two)], ['ask', 'Permissions: Default']);
  assert.equal(P.livePermRow(modes, 'empty', '', 't_emp333').running, null, 'one that is not on shows no mode');
  assert.equal(P.livePermRow(modes, 'empty', '').running, 'auto', 'the New menu: the first one');
  // an older server without sessions: the kind's mode as before
  assert.equal(P.livePermRow({chat: claude({running: 'edits', running_label: 'Accept edits'})}, 'chat', '', 't_chat01').running, 'edits');
});

test('ORCH-5536: the page asks for the row and the action with the pane\'s session', () => {
  const src = require('node:fs').readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/live-perm.js'), 'utf8');
  assert.match(src, /r = rowOf\(kind, id\)/);
  assert.match(src, /act\('session\.new', livePermArgs\(kind, mode, sess\)\)/);
  assert.equal((src.match(/rowOf\(sess\.kind, sess\.id\)/g) || []).length, 2);
});
