#!/usr/bin/env node
// ORCH-2462: the relay and publish admin portals draw the workspace look picker ("Icon and colour") with the master
// parts: the category chips, "Letter only", the icon tiles and the colour dots are styled by the master look picker
// rules (.lk-chip, .lk-tile, .lk-sw), never grey browser-default buttons. Headless Chromium on the portal's own
// sheets (master tokens.css + the portal sheet + look.css) and its look bundle, the way the portal serves them.
// CI: job page-smoke (e2e/focus_insights_smoke.cjs).
//
//   node e2e/look_picker_chips.cjs        (PW_DIR=<node_modules with playwright> optional)
//   node e2e/look_picker_chips.cjs --shots <dir>   also writes a screenshot per portal and width
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const headless = require('./headless.cjs');

function playwright() {
  if (process.env.PW_DIR) return require(path.join(process.env.PW_DIR, 'playwright'));
  try { return require('playwright'); } catch (e) { /* fall through */ }
  return require(path.join(execFileSync('npm', ['root', '-g'], { encoding: 'utf8' }).trim(), 'playwright'));
}

const ROOT = path.resolve(__dirname, '..');
const read = rel => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const shotsAt = process.argv.indexOf('--shots');
const SHOTS = shotsAt > 0 ? process.argv[shotsAt + 1] : null;
const PORTALS = {
  relay: ['relay/web/style.css', 'relay/web/look.css', 'relay/web/look-bundle.js'],
  publish: ['publish/web/admin.css', 'publish/web/look.css', 'publish/web/look-bundle.js'],
};

let browser;
test.before(async () => { browser = await headless.launch(playwright().chromium, { headless: true }); });
test.after(async () => { if (browser) await browser.close(); });

for (const [portal, [sheet, look, bundle]] of Object.entries(PORTALS)) {
  test(`${portal}: Icon and colour chips, tiles and colours use the master look`, { timeout: 30000 }, async () => {
    for (const width of SHOTS ? [1280, 390] : [1280]) {
      const page = await browser.newPage({ viewport: { width, height: 900 }, colorScheme: 'dark' });
      await page.setContent('<!doctype html><html><head><meta name="color-scheme" content="dark"></head>'
        + '<body><main class="page"><div class="card pad" id="host" style="max-width:560px"></div></main></body></html>');
      for (const css of [read('workspace/src/orch_ui/static/tokens.css'), read(sheet), read(look)]) await page.addStyleTag({ content: css });
      await page.addScriptTag({ content: read(bundle) });
      await page.evaluate(() => {
        const row = window.OrchLookAdmin.row({ id: 'w1', name: 'Finance', icon: 'wallet', color: null }, async () => {});
        document.getElementById('host').append(row);
      });
      const looks = await page.evaluate(() => {
        const st = el => { const s = getComputedStyle(el); return { text: el.textContent || el.getAttribute('aria-label'), radius: s.borderTopLeftRadius, bg: s.backgroundColor, bgImage: s.backgroundImage, cls: el.className, appearance: s.appearance }; };
        const p = document.querySelector('.look-picker');
        return {
          chips: [...p.querySelectorAll('.lk-chips button, .lk-pv-row button')].map(st),
          tiles: [...p.querySelectorAll('[role=option]')].slice(0, 5).map(st),
          colours: [...p.querySelectorAll('.lk-swatches button')].map(st),
          bare: [...p.querySelectorAll('button')].filter(b => !b.className).map(b => b.textContent || b.getAttribute('aria-label')),
        };
      });
      assert.deepEqual(looks.bare, [], 'every picker button carries a master class');
      const grey = ['rgb(239, 239, 239)', 'rgb(240, 240, 240)', 'rgb(107, 107, 107)', 'buttonface'];
      const names = looks.chips.map(c => c.text);
      for (const want of ['All', 'Work', 'Home & family', 'Letter only']) assert.ok(names.includes(want), `chip ${want}`);
      for (const c of looks.chips) {
        assert.equal(c.cls, 'lk-chip', c.text);
        assert.equal(c.radius, '999px', `${c.text}: a round master chip`);
        assert.ok(!grey.includes(c.bg), `${c.text}: not the grey browser button (${c.bg})`);
      }
      for (const t of looks.tiles) assert.equal(t.bg, 'rgba(0, 0, 0, 0)', `${t.text}: the master tile is see-through`);
      assert.equal(looks.colours.length, 13, 'Automatic plus 12 colours');
      for (const c of looks.colours) {
        assert.equal(c.radius, '50%', `${c.text}: a round colour dot`);
        assert.ok(c.bgImage !== 'none' || !grey.includes(c.bg) && c.bg !== 'rgba(0, 0, 0, 0)', `${c.text}: shows its colour`);
      }
      if (SHOTS) {
        fs.mkdirSync(SHOTS, { recursive: true });
        await page.locator('#host').screenshot({ path: path.join(SHOTS, `${portal}-look-${width}.png`) });
      }
      await page.close();
    }
  });
}
