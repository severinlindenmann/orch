const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const web = path.join(__dirname, '../src/orch_dashboard/web/');
const handoff = fs.readFileSync(web + 'update.js', 'utf8');  // the update banner poll (the hand-off card is gone)
const fn = handoff.slice(handoff.indexOf('function whenShown'), handoff.indexOf('\n', handoff.indexOf('function whenShown')));

test('a hidden tab does not poll, a shown one does', () => {
  const document = {visibilityState: 'hidden'};
  const c = vm.createContext({document, calls: 0});
  vm.runInContext(fn + '\nthis.tick = whenShown(function () { calls++; });', c);
  c.tick(); c.tick();
  assert.equal(c.calls, 0);
  document.visibilityState = 'visible';
  c.tick();
  assert.equal(c.calls, 1);
});

test('every page poller goes through the visibility guard and a shown tab refreshes once', () => {
  assert.match(handoff, /setInterval\(whenShown\(function \(\) \{ if \(updateDue\(\)\) updateStatus\(\); \}\), 4000\)/);
  assert.match(handoff, /addEventListener\("visibilitychange"/);
  const app = fs.readFileSync(web + 'app.js', 'utf8');
  assert.match(app, /setInterval\(whenShown\(refresh\), 3000\)/);
  assert.match(app, /setInterval\(whenShown\(refresh\), up \? 20000 : 3000\)/);
  // ORCH-5935: shown again (or its window picked again) it says the person came back, through the same guard
  assert.match(app, /const comeBack = whenShown\(\(\) => \{[^}]*window\.orchCameBack = true;/);
  assert.match(app, /document\.addEventListener\('visibilitychange', comeBack\)/);
});

test('the add-on page asks nothing in a hidden tab, nor beside its last ask', () => {
  const settings = fs.readFileSync(web + 'pages/settings.js', 'utf8');
  const timer = settings.match(/addonTimer = (setInterval\(.*\bloadAddon\(id\).*, 15000\);)/);
  assert.ok(timer, 'the add-on page has its own timer');
  const document = {visibilityState: 'hidden'};
  const addonBusy = new Set();
  const asked = [];
  let tick;
  vm.runInNewContext(timer[1], {document, addonBusy, id: 'relay', loadAddon: id => asked.push(id), setInterval: fn => { tick = fn; }});
  tick(); tick();
  assert.deepEqual(asked, [], 'hidden: nothing');
  document.visibilityState = 'visible';
  addonBusy.add('relay');
  tick();
  assert.deepEqual(asked, [], 'last ask still open: nothing');
  addonBusy.clear();
  tick();
  assert.deepEqual(asked, ['relay'], 'shown and free: one ask');
});

test('the first click after a minute counts as coming back, once, and the session lists are asked again (ORCH-6800)', () => {
  const app = fs.readFileSync(web + 'app.js', 'utf8');
  const block = app.slice(app.indexOf('let lastHere = Date.now();'), app.indexOf("document.addEventListener('visibilitychange', comeBack)"));
  assert.ok(block.length > 100, 'the block is there');
  let now = 1000, refreshed = 0, old = 0;
  const on = {}, window = {};
  const document = {addEventListener: (type, fn) => { on[type] = fn; }};
  const drawAgain = new Function('Date', 'window', 'document', 'whenShown', 'refresh', 'startSessionsOld', 'let oldChanged = false;' + block + 'return () => oldChanged;')(
    {now: () => now}, window, document, fn => fn, () => { refreshed++; }, () => { old++; });
  now += 30000; on.click();
  now += 50000; on.keydown();
  assert.deepEqual([refreshed, old, drawAgain()], [0, 0, false], 'somebody who works on the page costs nothing more');
  now += 61000; on.click(); on.click();
  assert.deepEqual([refreshed, old, drawAgain(), window.orchCameBack], [1, 1, true, true]);
});
