// Step 24 of the Focus click-through asks that a change is there at once with reduced motion. "At once" must not depend
// on how busy the computer is (ORCH-6540): the merge queue's own check runs three browsers beside other work.
//   PW_DIR="$(npm root -g)" node --test e2e/dash_at_once.cjs
'use strict';
const { test, before, after } = require('node:test');
const assert = require('node:assert');
const headless = require('./headless.cjs');
const { playwright } = require('./focus_insights_shots.cjs');
const { atOnceWatch, atOnce } = require('./focus_d/steps.cjs');

let browser, page;
before(async () => {
  browser = await headless.launch(playwright().chromium);
  page = await browser.newPage();
  await page.setContent('<button id="busy">busy</button><button id="late">late</button>');
  await page.evaluate(() => {
    const show = id => { const el = document.createElement('p'); el.id = id; el.textContent = id; document.body.append(el); };
    const block = ms => { const end = performance.now() + ms; while (performance.now() < end) { /* a busy computer */ } };
    // the change is made by the click itself; the computer needs 700 ms to come to it
    document.getElementById('busy').onclick = () => setTimeout(() => { block(700); show('busy-done'); }, 0);
    // the change waits for a timer, as it would for the end of a move
    document.getElementById('late').onclick = () => setTimeout(() => show('late-done'), 700);
  });
  await atOnceWatch(page);
});
after(async () => { if (browser) await browser.close(); });

test('a change on a busy computer is at once', async () => {
  const took = await atOnce(page, '#busy-done', () => page.click('#busy'));
  assert.ok(took >= 1 && took <= 5, `${took} pictures`);
});

test('a change that waits for a timer is late', async () => {
  await assert.rejects(atOnce(page, '#late-done', () => page.click('#late')), /not at once/);
});
