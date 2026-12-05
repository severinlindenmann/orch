#!/usr/bin/env node
// ORCH-3092: the split card head (master .card-h-split: a title with one line under it, then controls) keeps its
// title readable at every width. Beside the Focus panel the Insights page is 617 px wide; the weekly switch, its
// "Needs the Automation add-on" note and the button then took the whole line and the title block shrank to nothing,
// so "Health check" broke letter by letter. The title block now keeps a least width: the controls go to the next
// line and the title wraps by words only.
// In headless Chromium on fixtures/card_head_split.html (real master styles), at 320, 390, 617, 1280 and 1920.
// CI: job page-smoke, after the toast room test.
//
//   node workspace/src/orch_ui/tests/card_head_split.cjs   (PW_DIR=<node_modules with playwright> optional,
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

// What is wrong with every split card head of the page: a word of its title or of the line under it drawn on more
// than one line, a part that leaves the card, or a page that scrolls sideways.
const MEASURE = () => {
  const problems = [];
  const doc = document.documentElement;
  if (doc.scrollWidth > doc.clientWidth + 1) problems.push(`the page scrolls sideways by ${doc.scrollWidth - doc.clientWidth} px`);
  for (const card of document.querySelectorAll('.card:has(>.card-h-split)')) {
    const head = card.querySelector('.card-h-split'), box = head.getBoundingClientRect();
    for (const el of head.querySelectorAll('.grow>h2,.grow>p')) {
      const node = el.firstChild, text = node.textContent;
      for (const m of text.matchAll(/\S+/g)) {
        const range = document.createRange();
        range.setStart(node, m.index); range.setEnd(node, m.index + m[0].length);
        const lines = new Set([...range.getClientRects()].map(r => Math.round(r.top)));
        if (lines.size > 1) problems.push(`#${card.id}: "${m[0]}" of "${text}" is broken over ${lines.size} lines`);
      }
    }
    for (const part of head.children) {
      const r = part.getBoundingClientRect();
      if (r.left < box.left - 1 || r.right > box.right + 1) problems.push(`#${card.id}: ${part.tagName.toLowerCase()}.${part.className} leaves the card head`);
    }
  }
  return problems;
};

let browser, server, base;
test.before(async () => {
  server = serve(); await new Promise(r => server.listen(0, '127.0.0.1', r));
  base = `http://127.0.0.1:${server.address().port}/tests/fixtures/card_head_split.html`;
  browser = await headless.launch(playwright().chromium, { headless: true });
});
test.after(async () => { await browser?.close(); server?.close(); });

for (const [width, height] of [[320, 700], [390, 844], [617, 900], [1280, 800], [1920, 1080]]) {
  test(`${width}: the split card head breaks no word of its title`, { timeout: 30000 }, async t => {
    const ctx = await browser.newContext({ viewport: { width, height }, reducedMotion: 'reduce', colorScheme: 'dark' });
    t.after(() => ctx.close());
    const page = await ctx.newPage(); const errors = [];
    page.on('pageerror', e => errors.push(String(e)));
    await page.goto(base);
    await page.evaluate(() => document.fonts.ready);
    if (process.env.SHOTS_DIR) {
      fs.mkdirSync(process.env.SHOTS_DIR, { recursive: true });
      await page.screenshot({ path: path.join(process.env.SHOTS_DIR, `card-head-split-${width}.png`), fullPage: true });
    }
    assert.deepEqual(await page.evaluate(MEASURE), []);
    assert.deepEqual(errors, [], 'no page errors');
    // wide enough for all of it: the title, the switch and the button share one line (the head stays one row)
    if (width >= 1280) {
      const tops = await page.evaluate(() => [...document.querySelectorAll('#weekly-on .card-h-split>*')].map(el => { const r = el.getBoundingClientRect(); return Math.round(r.top + r.height / 2); }));
      assert.ok(Math.max(...tops) - Math.min(...tops) <= 1, `one row at ${width}: ${tops}`);
    }
  });
}
