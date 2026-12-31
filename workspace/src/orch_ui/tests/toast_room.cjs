#!/usr/bin/env node
// ORCH-2485: an error toast stays until dismissed (master UI.toast), so it must never hide a control for good. While it
// shows, the page makes room for it (UI.toastPlace: body[data-toast-room], --toast-room; interaction.css): at the bottom
// the page scrolls its last control (Properties' + Add) clear above the toast; at the top (the toast's place beside the
// Focus layer) the page starts under it. A toast that goes away by itself takes no room, and Dismiss gives it back.
// In headless Chromium on fixtures/toast_room.html (real master scripts and styles), at 1440 (Focus bar only, and Focus
// open on the right at 40 %) and at phone width (390). CI: job page-smoke, after the dialog close test.
//
//   node workspace/src/orch_ui/tests/toast_room.cjs        (PW_DIR=<node_modules with playwright> optional,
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

// The page's controls whose middle lies under the toast (a click there lands on the toast, not on the control).
const covered = page => page.evaluate(() => {
  const t = document.querySelector('#ui-toasts .ui-toast');
  if (!t) return null;
  const r = t.getBoundingClientRect();
  return [...document.querySelectorAll('#main :is(a,button)')].filter(b => {
    const q = b.getBoundingClientRect(), x = q.left + q.width / 2, y = q.top + q.height / 2;
    return q.width && x > r.left && x < r.right && y > r.top && y < r.bottom;
  }).map(b => b.id);
});
const room = page => page.evaluate(() => ({ at: document.body.dataset.toastRoom || null, px: document.body.style.getPropertyValue('--toast-room') }));
const scrollTo = (page, y) => page.evaluate(async y => { window.scrollTo(0, y); await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))); }, y);
const clickable = (page, id) => page.evaluate(id => {
  const b = document.getElementById(id), q = b.getBoundingClientRect();
  return b.contains(document.elementFromPoint(q.left + q.width / 2, q.top + q.height / 2));
}, id);

let browser, server, base;
test.before(async () => {
  server = serve(); await new Promise(r => server.listen(0, '127.0.0.1', r));
  base = `http://127.0.0.1:${server.address().port}/tests/fixtures/toast_room.html`;
  browser = await headless.launch(playwright().chromium, { headless: true });
});
test.after(async () => { await browser?.close(); server?.close(); });

const SIZES = [
  { name: '1440, Focus bar', width: 1440, height: 900, layer: 'bar', at: 'bottom' },
  { name: '1440, Focus open on the right (40 %)', width: 1440, height: 900, layer: 'right', at: 'top' },
  { name: '390, phone', width: 390, height: 844, layer: 'bar', at: 'bottom' },
];

for (const s of SIZES) {
  const fresh = async t => {
    const ctx = await browser.newContext({ viewport: { width: s.width, height: s.height }, reducedMotion: 'reduce', colorScheme: 'dark', isMobile: s.width < 500, hasTouch: s.width < 500 });
    t.after(() => ctx.close());
    const page = await ctx.newPage(); const errors = [];
    page.on('pageerror', e => errors.push(String(e)));
    t.after(() => assert.deepEqual(errors, [], 'no page errors'));
    await page.goto(base);
    await page.evaluate(([layer, w]) => {
      // the shell keeps the Live bar's room once (--live-pad, ORCH-2480): no data-live-bar, whose page padding doubled it
      document.body.dataset.liveLayer = layer;
      document.body.style.setProperty('--live-pad', document.getElementById('live-bar').offsetHeight + 'px');
      document.body.style.setProperty('--live-padr', layer === 'right' ? Math.round(w * 0.4) + 'px' : '0px');
    }, [s.layer, s.width]);
    return page;
  };
  const shot = async (page, what) => {
    if (!process.env.SHOTS_DIR) return;
    fs.mkdirSync(process.env.SHOTS_DIR, { recursive: true });
    await page.screenshot({ path: path.join(process.env.SHOTS_DIR, `toast-room-${s.width}-${s.layer}-${what}.png`) });
  };

  test(`${s.name}: an error toast that stays hides no control of the page`, { timeout: 30000 }, async t => {
    const page = await fresh(t);
    await page.evaluate(() => window.UI.toast('Could not save the property. Try again.', null, 'error'));
    // the page scrolls every control clear of the toast: a toast at the bottom hides nothing at the end of the page
    // (Properties' + Add sits there), a toast at the top hides nothing at its top
    await scrollTo(page, s.at === 'bottom' ? 1e6 : 0);
    await shot(page, s.at === 'bottom' ? 'end' : 'top');
    assert.deepEqual(await covered(page), [], `at the ${s.at === 'bottom' ? 'end' : 'top'} of the page no control lies under the toast`);
    if (s.at === 'bottom') assert.ok(await clickable(page, 'add'), "Properties' + Add takes the click");
    const r = await room(page);
    assert.equal(r.at, s.at, `the page makes room for the toast at the ${s.at}`);
    assert.match(r.px, /^\d+px$/);
    // Dismiss gives the room back
    await page.click('#ui-toasts .ui-toast-x', { timeout: 5000 });
    await page.waitForFunction(() => !document.querySelector('.ui-toast'), null, { timeout: 5000 });
    assert.deepEqual(await room(page), { at: null, px: '' }, 'Dismiss gives the room back');
  });

  test(`${s.name}: a toast that goes away by itself takes no room`, { timeout: 30000 }, async t => {
    const page = await fresh(t);
    const before = await page.evaluate(() => [document.scrollingElement.scrollHeight, document.getElementById('main').getBoundingClientRect().top]);
    await page.evaluate(() => window.UI.toast('Saved'));
    assert.deepEqual(await room(page), { at: null, px: '' });
    assert.deepEqual(await page.evaluate(() => [document.scrollingElement.scrollHeight, document.getElementById('main').getBoundingClientRect().top]), before, 'the page does not move');
  });
}
