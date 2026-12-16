// ORCH-3732: while the helper tool is not signed in, Live's starts that need it are off with the one sentence and
// Sign in; the plain terminal stays on. Since ORCH-3738 the wall's one Start menu is the bar's New menu
// (pages/livebar.js newMenu), so both places are checked there; the wall shows the sentence under its Start.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const PAGES = path.join(__dirname, '../src/orch_dashboard/web/pages');
const LIVE = fs.readFileSync(path.join(PAGES, 'live.js'), 'utf8');
const BAR = fs.readFileSync(path.join(PAGES, 'livebar.js'), 'utf8');
const WALL = fs.readFileSync(path.join(PAGES, 'livewall.js'), 'utf8');

test('ORCH-3732: the New/Start menu greys every row but the terminal while signed out, and a start does nothing', () => {
  assert.match(BAR, /const liveNeedsHelper = kind => kind !== 'terminal';/);
  assert.match(BAR, /disabled:!!bar\.busy \|\| !!\(off && n\.kind !== 'terminal' && !extra\.open\)/, 'a row is a real disabled button');
  assert.match(BAR, /if \(!open && liveNeedsHelper\(kind\) && liveSignedOut\(\)\) return;/, 'startNew refuses too');
  assert.match(BAR, /H\.helperStartReason\(state\?\.logins, tool\)/, 'the sentence of the Runs on tool (helpers.js)');
});

test('ORCH-3732: the bar menu shows the sentence; the wall shows it once, under its Start, not again in the menu', () => {
  const menu = BAR.slice(BAR.indexOf('function newMenu(where)'), BAR.indexOf('function newButton('));
  assert.match(menu, /where === 'wall' \? null : signInLine\('lbar-sign-in'\)/);
  assert.match(BAR, /signIn: \(\) => signInLine\('wall-sign-in'\)/);
  assert.match(WALL, /typeof liveSignIn === 'function' \? liveSignIn\(\) : null/);
});

test('ORCH-3732: liveSignIn() is the bar\'s notice, or nothing', () => {
  const c = {window:{}, document:{addEventListener() {}}, addEventListener() {}};
  vm.createContext(c);
  try { vm.runInContext(LIVE, c); } catch (_) { /* page code that needs the full dashboard is not used here */ }
  assert.equal(vm.runInContext('liveSignIn()', c), null, 'no bar yet: nothing');
  const notice = {tag:'div', text:'Codex is not signed in yet. Helpers start no new work until you sign in.'};
  c.window.LiveNew = {signIn:() => notice};
  assert.equal(vm.runInContext('liveSignIn()', c), notice);
  c.window.LiveNew = {signIn:() => null};
  assert.equal(vm.runInContext('liveSignIn()', c), null, 'signed in: nothing');
});
