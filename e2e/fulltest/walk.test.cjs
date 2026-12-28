// The walk helper finds every planted fault and stays silent on what only looks like one, in both browser engines.
//   node --test e2e/fulltest/walk.test.cjs     (an engine that is not installed here is skipped by name)
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const headless = require('../headless.cjs');
const { look, bring } = require('./look.cjs');
const { args, pagesOf, ownerOf, playwright } = require('./walk.cjs');

const ALL = JSON.parse(fs.readFileSync(path.join(__dirname, 'parts.json'), 'utf8'));
const PLANTED = { sideways: /scrolls \d+ px sideways/, 'cut off': /planted words that go on/, overlap: /planted over" lies over "planted under/,
  unreachable: /Planted covered/, 'program word': /Planted total: undefined/ };

for (const engine of ['chromium', 'webkit']) {
  test(`${engine}: every planted fault is found, nothing else is`, async t => {
    const pw = playwright();
    if (!fs.existsSync(pw[engine].executablePath()) && engine === 'webkit') return t.skip('WebKit is not installed here');
    const browser = await headless.launch(pw[engine]);
    try {
      const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
      await page.addInitScript(`window.ftBring = ${bring}`);
      const seen = async file => { await page.goto('file://' + path.join(__dirname, 'fixtures', file)); return page.evaluate(look, {}); };
      const bad = (await seen('bad.html')).problems;
      for (const [kind, words] of Object.entries(PLANTED)) assert.ok(bad.some(p => p.kind === kind && words.test(p.text)), `${kind} not found in ${JSON.stringify(bad)}`);
      assert.ok(bad.some(p => p.kind === 'cut off' && /planted low box/.test(p.text)), 'words cut in height not found');
      assert.ok(bad.some(p => p.kind === 'unreachable' && /Planted outside/.test(p.text)), 'a button outside the window not found');
      assert.ok(bad.some(p => p.kind === 'unreachable' && /Planted in a closed box/.test(p.text)), 'a button in a box that nobody can scroll not found');
      assert.deepEqual((await seen('good.html')).problems, []);
    } finally { await browser.close(); }
  });
}

test('parts that share an address share one page; a problem goes to the part that owns the place', () => {
  const o = args(['--design', '--area', 'A11', '--out', '/tmp/x']);
  const { groups, byHand } = pagesOf(o, ALL);
  assert.deepEqual(groups.map(g => g.open).sort(), ['design:gallery.html', 'design:updating.html']);
  assert.deepEqual(byHand, []);
  const parts = groups.find(g => g.open === 'design:gallery.html').parts;
  assert.equal(ownerOf(parts, ['UI-MENUS']), 'UI-MENUS');
  assert.equal(ownerOf(parts, []), 'UI-GALLERY');
  assert.throws(() => pagesOf(args(['--design', '--part', 'NO-SUCH', '--out', '/tmp/x']), ALL), /there is no part/);
});

test('another address for a part replaces its own', () => {
  const { groups } = pagesOf(args(['--design', '--page', 'DASH-HOME=lea:#home', '--out', '/tmp/x']), ALL);
  assert.deepEqual(groups.map(g => [g.open, g.parts.map(p => p.id)]), [['lea:#home', ['DASH-HOME']]]);
});
