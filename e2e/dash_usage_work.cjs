// ORCH-4795: the Work part of Usage (before: the Insights page). The real Usage page on the e2e sample workspace
// (e2e/focus_insights/usage_server.py) in headless Chromium; the test fails single reads in the browser. Covers:
// Accounts opens first and asks nothing of Work (ORCH-4438), the tab is in the address and moves by keyboard, one
// failed card keeps its last numbers and the other cards (ORCH-1860), Try again works, a first read that takes long is
// asked again, a workspace with no work yet, and nothing wider than the page at 1280, 390 and 320.
// usage: node --test e2e/dash_usage_work.cjs
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { start, playwright } = require('./focus_insights_shots.cjs');
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)

const CARDS = ['people', 'used', 'week'];
let srv, browser;
test.before(async () => {
  srv = await start('workspace-addons/usage', 'e2e/focus_insights/usage_server.py', 'usage-work');
  browser = await headless.launch(playwright().chromium);
});
test.after(async () => { if (browser) await browser.close(); if (srv) srv.stop(); });

// A page whose Work reads can be answered one by one: rules[card] = undefined (the server) or fn(route).
async function open(hash = '#work', rules = {}, width = 1280) {
  const page = await browser.newPage({ viewport: { width, height: 800 } });
  page.asked = []; page.errors = [];
  page.on('pageerror', e => page.errors.push(e.message));
  await page.route('**/api/work/*', route => {
    const card = new URL(route.request().url()).pathname.split('/').pop();
    page.asked.push(card);
    return rules[card] ? rules[card](route) : route.continue();
  });
  // a read still in a route rule when the page closes would end in an error after its test (ORCH-1124)
  page.done = async () => { assert.deepEqual(page.errors, []); await page.unrouteAll({ behavior: 'ignoreErrors' }); await page.close(); };
  await page.goto(srv.base + '/' + hash);
  return page;
}
const fail = route => route.fulfill({ status: 500, body: 'no' });
// each card has its own read, so all three are waited for
const loaded = page => Promise.all(['#people tr.is-total', '#week .list-row', '#used tr[data-name]']
  .map(s => page.waitForSelector(s, { timeout: 20000 })));
const again = page => page.evaluate(() => { location.hash = 'accounts'; }).then(() => page.waitForSelector('#p-work', { state: 'hidden' })).then(() => page.evaluate(() => { location.hash = 'work'; }));

test('Accounts opens first and nothing of Work is read before Work is opened', async () => {
  const page = await open('');
  await page.waitForSelector('#t-accounts[aria-selected=true]');
  await page.waitForTimeout(500);
  assert.deepEqual(page.asked, []);
  assert.equal(await page.isVisible('#p-work'), false);
  await page.focus('#t-accounts');
  await page.keyboard.press('ArrowRight');
  await loaded(page);
  assert.deepEqual([...page.asked].sort(), CARDS);
  assert.equal(new URL(page.url()).hash, '#work', 'the tab is in the address');
  assert.equal(await page.evaluate(() => document.activeElement.id), 't-work');
  assert.equal(await page.isVisible('#p-accounts'), false);
  assert.equal(await page.isVisible('#accounts-actions'), false, 'the account buttons are not on Work');
  await page.done();
});

test('the three cards: by person, the last 7 days with what is blocked, and what was used', async () => {
  const page = await open();
  await loaded(page);
  assert.match(await page.innerText('#people'), /By person[\s\S]*pilatus[\s\S]*Everyone/i);
  assert.match(await page.innerText('#week'), /Blocked now\s*1[\s\S]*Order the stage lights[\s\S]*Question waits/);
  await page.click('#used [data-pick=keys]');
  assert.match(await page.innerText('#used'), /old-slack-token/);
  assert.equal(await page.evaluate(() => document.activeElement.dataset.pick), 'keys', 'the focus stays on the choice');
  await page.done();
});

test('one failed read keeps its last numbers and the other cards; Try again works', async () => {
  const rules = {};
  const page = await open('#work', rules);
  await loaded(page);
  const before = await page.innerText('#week');
  rules.used = fail;
  await again(page);
  await page.waitForSelector('#used .banner');
  assert.match(await page.innerText('#used .banner'), /Usage did not answer\. These are the last ones it read\./);
  assert.ok(await page.locator('#used tr[data-name]').count() > 0, 'the last numbers stay');
  assert.equal(await page.innerText('#week'), before);
  assert.equal(await page.locator('#people .banner, #week .banner').count(), 0);
  delete rules.used;
  await page.click('#used .banner button');
  await page.waitForSelector('#used .banner', { state: 'detached' });
  await page.done();
});

test('a first read that fails is an error, never an empty list or a zero', async () => {
  const page = await open('#work', { used: fail });
  await page.waitForSelector('#used .banner');
  assert.doesNotMatch(await page.innerText('#used'), /None used|\b0\b/);
  await page.waitForSelector('#week .list-row');
  await page.done();
});

test('a first read that takes long is asked for again by itself', async () => {
  let n = 0;
  const page = await open('#work', { used: route => (n++ ? route.continue() : route.fulfill({ json: { busy: true } })) });
  await loaded(page);
  assert.equal(n, 2);
  await page.done();
});

test('no work yet: one sentence instead of three empty cards', async () => {
  const json = body => route => route.fulfill({ json: body });
  const page = await open('#work', {
    people: json({ people: [], everyone: { name: 'Everyone', finished: 0, open: 0, time: '–', cost: '–' }, tickets: [] }),
    week: json({ empty: true, text: 'Nothing was finished in the last 7 days and nothing is blocked.' }),
    used: json({ first_day: true, skills: [], connections: [], keys: [], connections_known: true }),
  });
  await page.waitForSelector('#work-empty:not([hidden])');
  for (const c of CARDS) await page.waitForSelector('#' + c, { state: 'hidden' });
  assert.equal(await page.innerText('#work-empty'), 'Your helpers’ work shows here after the first one has run.');
  await page.done();
});

for (const width of [1280, 390, 320]) test(`nothing is wider than the page at ${width}`, async () => {
  const page = await open('#work', {}, width);
  await loaded(page);
  const wide = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  assert.ok(wide <= 0, `${wide} px too wide`);
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/usage-work-${width}.png`, fullPage: true });
  await page.done();
});
