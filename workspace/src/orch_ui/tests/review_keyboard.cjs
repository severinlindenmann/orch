#!/usr/bin/env node
// ORCH-5119: the Review deck by keyboard alone, in headless Chromium on fixtures/review_keyboard.html (real master
// scripts and styles):
//   - every answer button shows the focus ring, picked or not;
//   - after an answer by button, focus is on the deck, so U brings the card back;
//   - no focused control lies fully under the pinned answer bar (WCAG 2.4.11), at 640x400 (200 % zoom of 1280x800),
//     360x640 and 1280x800, with the Focus bar kept by the page or by its layer, tabbing forward and back.
// CI: job page-smoke, after the More below test.
//
//   node workspace/src/orch_ui/tests/review_keyboard.cjs   (PW_DIR=<node_modules with playwright> optional,
//                                                           SHOTS_DIR=<folder> keeps the pictures)
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const headless = require(path.join(__dirname, '..', '..', '..', '..', 'e2e', 'headless.cjs'));

function playwright() {
  if (process.env.PW_DIR) return require(path.join(process.env.PW_DIR, 'playwright'));
  try { return require('playwright'); } catch (e) { /* fall through */ }
  return require(path.join(execFileSync('npm', ['root', '-g'], { encoding: 'utf8' }).trim(), 'playwright'));
}

const ROOT = path.resolve(__dirname, '..');
const TYPES = { '.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml' };
function serve() {
  return http.createServer((req, res) => {
    const url = new URL(req.url, 'http://x');
    const file = path.resolve(ROOT, decodeURIComponent(url.pathname).replace(/^\/+/, ''));
    if (!file.startsWith(ROOT + path.sep) || !fs.existsSync(file)) { res.writeHead(404); return res.end(); }
    res.writeHead(200, { 'content-type': TYPES[path.extname(file)] || 'application/octet-stream' });
    res.end(fs.readFileSync(file));
  });
}

let browser, server, base;
test.before(async () => {
  server = serve(); await new Promise(r => server.listen(0, '127.0.0.1', r));
  base = `http://127.0.0.1:${server.address().port}/tests/fixtures/review_keyboard.html`;
  browser = await headless.launch(playwright().chromium, { headless: true });
});
test.after(async () => { await browser?.close(); server?.close(); });

async function open(t, { width = 1280, height = 800, start = 0, layer = false } = {}) {
  const ctx = await browser.newContext({ viewport: { width, height }, reducedMotion: 'reduce', colorScheme: 'dark' });
  t.after(() => ctx.close());
  const page = await ctx.newPage(); const errors = [];
  page.on('pageerror', e => errors.push(String(e)));
  t.after(() => assert.deepEqual(errors, [], 'no page errors'));
  await page.goto(`${base}?start=${start}`);
  await page.evaluate(layer => {
    if (!layer) { document.body.dataset.liveBar = ''; return; }
    document.body.dataset.liveLayer = 'bar';
    document.body.style.setProperty('--live-pad', document.getElementById('live-bar').offsetHeight + 'px');
  }, layer);
  return page;
}
const frames = page => page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
const shot = async (page, name) => {
  if (!process.env.SHOTS_DIR) return;
  fs.mkdirSync(process.env.SHOTS_DIR, { recursive: true });
  await page.screenshot({ path: path.join(process.env.SHOTS_DIR, `review-keyboard-${name}.png`) });
};
const tabTo = async (page, sel) => {
  for (let i = 0; i < 60; i++) {
    await page.keyboard.press('Tab');
    if (await page.evaluate(s => document.activeElement.matches(s), sel)) return frames(page);
  }
  assert.fail(`Tab never reached ${sel}`);
};
const focused = page => page.evaluate(() => { const a = document.activeElement; return a.id || a.className || a.tagName; });

test('an answer button shows the focus ring, also once it is picked', { timeout: 30000 }, async t => {
  // the ring is the brand colour, 4 px out (--focus-ring); the picked mark of a row is not it
  const ring = page => page.evaluate(() => { const probe = document.createElement('i'); probe.style.boxShadow = 'var(--focus-ring)'; document.body.append(probe);
    const want = getComputedStyle(probe).boxShadow; probe.remove(); return [getComputedStyle(document.activeElement).boxShadow, want]; });
  const one = await open(t);
  await tabTo(one, '.swipe-opt'); await one.waitForTimeout(250);
  await shot(one, 'ring');
  assert.equal(...await ring(one), 'one-tap answer');
  const two = await open(t, { start: 1 });
  await tabTo(two, '.swipe-opt'); await two.keyboard.press('Enter'); await two.waitForTimeout(250);
  assert.equal(await two.evaluate(() => document.activeElement.getAttribute('aria-pressed')), 'true');
  assert.equal(...await ring(two), 'picked option');
});

for (const [name, start, sel, said] of [
  ['the answer itself', 0, '.swipe-opt', 'one:ok'],
  ['Looks good', 2, '.swipe-act.ok', 'three:ok'],
  ["Don't do", 2, '.swipe-act.no', 'three:no'],
  ['Discard', 2, '.swipe-discard', 'three:discard'],
  ['the last card', 3, '.swipe-act.ok', 'four:ok'],
]) test(`after Enter on a button (${name}) focus is on the deck and U undoes`, { timeout: 30000 }, async t => {
  const page = await open(t, { start });
  const was = await page.evaluate(() => window.deck.index);
  await tabTo(page, sel); await page.keyboard.press('Enter');
  await page.waitForFunction(() => window.decided.length === 1); await frames(page);
  assert.deepEqual(await page.evaluate(() => window.decided), [said]);
  assert.equal(await focused(page), 'deck');
  await page.keyboard.press('u');
  assert.equal(await page.evaluate(() => window.deck.index), was, 'U brings the card back');
  assert.deepEqual(await page.evaluate(() => Object.keys(window.deck.answers)), []);
});

test('Later by its button keeps the keys alive too', { timeout: 30000 }, async t => {
  const page = await open(t);
  await tabTo(page, '.swipe-later'); await page.keyboard.press('Enter');
  await page.waitForFunction(() => window.deck.index !== 0); await frames(page);
  assert.equal(await focused(page), 'deck');
  await page.keyboard.press('u');
  assert.equal(await page.evaluate(() => window.deck.index), 0);
});

// The focused control, when no point of it can be seen: every probe lies under something else or outside the window.
const hidden = page => page.evaluate(() => {
  const e = document.activeElement; if (!e || e === document.body || e.id === 'deck') return null;
  const r = e.getBoundingClientRect(); let seen = 0;
  for (let i = 0; i < 5; i++) for (let j = 0; j < 5; j++) {
    const top = document.elementFromPoint(r.left + 1 + (r.width - 2) * i / 4, r.top + 1 + (r.height - 2) * j / 4);
    if (top && e.contains(top)) seen++;
  }
  return seen ? null : `${e.className || e.tagName} "${(e.getAttribute('aria-label') || e.textContent).trim().slice(0, 40)}" at ${Math.round(r.top)}-${Math.round(r.bottom)}`;
});
for (const [width, height] of [[640, 400], [360, 640], [1280, 800]]) for (const layer of [false, true])
  test(`${width}x${height}, Focus bar ${layer ? 'in its layer' : 'on the page'}: no focused control is hidden`, { timeout: 90000 }, async t => {
    for (const start of [0, 1, 2]) {
      const page = await open(t, { width, height, start, layer }); const bad = new Set(); let inDeck = 0;
      for (const key of ['Tab', 'Shift+Tab']) for (let i = 0; i < 40; i++) {
        await page.keyboard.press(key); await frames(page);
        if (await page.evaluate(() => document.activeElement === document.body)) break;
        if (await page.evaluate(() => !!document.activeElement.closest('.swipe-stage'))) inDeck++;
        const h = await hidden(page);
        if (h) { if (!bad.size) await shot(page, `hidden-${width}-${layer ? 'layer' : 'page'}-${start}`); bad.add(`${key}: ${h}`); }
      }
      assert.ok(inDeck > 2, 'Tab walked the card');
      assert.deepEqual([...bad], [], `card ${start + 1}`);
      if (!layer && start === 0) { await page.evaluate(() => document.activeElement.blur()); await tabTo(page, '.opt-row:nth-child(2)>.swipe-opt'); await shot(page, `second-answer-${width}`); }
      await page.close();
    }
  });
