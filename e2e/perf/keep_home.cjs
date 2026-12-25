// A page open on Home until this program is ended (ORCH-5741): e2e/perf/own_load.py measures orch's processes meanwhile.
// usage: PW_DIR=<folder with node_modules/playwright> node e2e/perf/keep_home.cjs <sign-in link>
// Prints "open" once Home is signed in. It ends when its input closes, so it never outlives the program that started it.
'use strict';
const path = require('node:path');
const { chromium } = require(path.join(process.env.PW_DIR, 'playwright'));
const headless = require('../headless.cjs');

(async () => {
  const browser = await headless.launch(chromium, {});
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  await page.goto(process.argv[2]);
  await page.waitForFunction(() => !location.hash.includes('launch='), null, { timeout: 120000 });
  console.log('open');
  process.stdin.resume();
  process.stdin.on('end', () => browser.close().finally(() => process.exit(0)));
})().catch(e => { console.error(String(e.message || e)); process.exit(1); });
