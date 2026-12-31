#!/usr/bin/env node
// ORCH-3527: the page's More below pill (master UI.moreBelow page mode, ORCH-3495) never lies on a button or link. It
// hid a Review card's Comment button at 1440x900. Now it moves up above the control it would cover (lower half of the
// window only) or stays away. In headless Chromium on fixtures/more_below_page.html (real master scripts and styles):
// a Review card's action row is moved, 4 px at a time, through the place at the foot of the window where the pill sits,
// at 1280, 1440, 1920 and 390; at no place does any part of the pill lie on a control, and no click on the row lands on
// the pill. With nothing under it the pill still shows. CI: job page-smoke, after the toast room test.
//
//   node workspace/src/orch_ui/tests/more_below_page.cjs   (PW_DIR=<node_modules with playwright> optional,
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

const frames = page => page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
// The pill's box while it shows (null when it is left out).
const pill = page => page.evaluate(() => {
  const p = document.querySelector('.more-below.more-page');
  if (!p || p.hidden || !p.getClientRects().length) return null;
  const r = p.getBoundingClientRect();
  return { top: r.top, bottom: r.bottom, left: r.left, right: r.right };
});
// Every control of the page that any part of the shown pill lies on.
const covered = page => page.evaluate(() => {
  const p = document.querySelector('.more-below.more-page');
  if (!p || p.hidden || !p.getClientRects().length) return [];
  const r = p.getBoundingClientRect();
  return [...document.querySelectorAll('#main :is(a,button)')].filter(b => {
    const q = b.getBoundingClientRect();
    return Math.min(q.right, r.right) - Math.max(q.left, r.left) >= 1 && Math.min(q.bottom, r.bottom) - Math.max(q.top, r.top) >= 1;
  }).map(b => b.id);
});
// A click on the middle of the control does not land on the pill (at phone width the row wraps and its last button may
// sit under the Live bar, which is not this test's matter).
const clickable = (page, id) => page.evaluate(id => {
  const b = document.getElementById(id), q = b.getBoundingClientRect();
  const top = document.elementFromPoint(q.left + q.width / 2, q.top + q.height / 2);
  return !top?.closest('.more-below');
}, id);
// Moves the action row so its middle is `dy` px below the middle of `at` (a box in the window).
const placeRow = (page, at, dy) => page.evaluate(([at, dy]) => {
  const s = document.getElementById('spacer'), a = document.getElementById('actions').getBoundingClientRect();
  const want = (at.top + at.bottom) / 2 + dy, now = (a.top + a.bottom) / 2;
  s.style.height = Math.max(0, s.offsetHeight + want - now) + 'px';
}, [at, dy]);

// Controls and lines of words of the page nearer than 6 px to the shown pill.
const tooNear = page => page.evaluate(() => {
  const r = document.querySelector('.more-below.more-page').getBoundingClientRect(), out = [];
  const near = q => q.width && Math.min(q.right, r.right + 6) > Math.max(q.left, r.left - 6) && Math.min(q.bottom, r.bottom + 6) > Math.max(q.top, r.top - 6);
  for (const b of document.querySelectorAll('#main :is(a,button,.segmented,.cmp-pane)')) if (near(b.getBoundingClientRect())) out.push(b.className);
  const w = document.createTreeWalker(document.getElementById('main'), NodeFilter.SHOW_TEXT), range = document.createRange();
  while (w.nextNode()) if (w.currentNode.data.trim()) { range.selectNodeContents(w.currentNode); if ([...range.getClientRects()].some(near)) out.push(w.currentNode.data.trim()); }
  return out;
});
// The markup of widgets.js buildCompare and the dashboard's liveWallTile (a pinned plain terminal).
const CASES = {
  'a before-and-after card': '<div class="swipe-compare" data-view="both" style="position:relative;display:flex;height:124px"><div class="cmp-pane before"><span class="cmp-tag">Before</span></div><div class="cmp-pane after"><span class="cmp-tag">After</span></div><div class="segmented swipe-cmp-ctl" role="group" aria-label="Before and after"><button type="button" class="btn sm">Before</button><button type="button" class="btn sm">After</button><button type="button" class="btn sm" aria-pressed="true">Both</button></div></div>',
  'a Live tile': '<article class="wall-tile" data-s="idle"><button type="button" class="wall-open"><span class="wall-th">Open</span><span class="wall-tt">Plain terminal</span><span class="wall-now">A shell in the workspace folder.</span></button><span class="wall-meta meta"><span>idle</span></span><span class="wall-foot"><span class="grow"></span><span class="wall-acts"><button type="button" class="btn icon sm" aria-label="Unpin">P</button><button type="button" class="btn icon sm" aria-label="More">M</button></span></span></article>',
};

let browser, server, base;
test.before(async () => {
  server = serve(); await new Promise(r => server.listen(0, '127.0.0.1', r));
  base = `http://127.0.0.1:${server.address().port}/tests/fixtures/more_below_page.html`;
  browser = await headless.launch(playwright().chromium, { headless: true });
});
test.after(async () => { await browser?.close(); server?.close(); });

const SIZES = [
  { width: 1280, height: 900 }, { width: 1280, height: 800 }, { width: 1440, height: 900 },
  { width: 1920, height: 1080 }, { width: 390, height: 844 },
];

for (const s of SIZES) {
  const name = `${s.width}x${s.height}`;
  const fresh = async t => {
    const ctx = await browser.newContext({ viewport: { width: s.width, height: s.height }, reducedMotion: 'reduce', colorScheme: 'dark', isMobile: s.width < 500, hasTouch: s.width < 500 });
    t.after(() => ctx.close());
    const page = await ctx.newPage(); const errors = [];
    page.on('pageerror', e => errors.push(String(e)));
    t.after(() => assert.deepEqual(errors, [], 'no page errors'));
    await page.goto(base);
    await page.evaluate(() => document.body.style.setProperty('--live-pad', document.getElementById('live-bar').offsetHeight + 'px'));
    await frames(page);
    return page;
  };
  const shot = async (page, what) => {
    if (!process.env.SHOTS_DIR) return;
    fs.mkdirSync(process.env.SHOTS_DIR, { recursive: true });
    await page.screenshot({ path: path.join(process.env.SHOTS_DIR, `more-below-page-${name}-${what}.png`) });
  };

  test(`${name}: with no control under it the pill shows`, { timeout: 30000 }, async t => {
    const page = await fresh(t);
    // the action row high up in the window: the place at the foot is free
    await page.evaluate(() => { document.getElementById('spacer').style.height = '0px'; });
    await frames(page);
    const at = await pill(page);
    assert.ok(at, 'the pill shows while the page sits at its top and goes on below');
    assert.ok(at.top > s.height / 2, 'it sits in the lower half of the window');
    assert.deepEqual(await covered(page), []);
    await shot(page, 'free');
  });

  test(`${name}: the pill never lies on a Review card's action row`, { timeout: 60000 }, async t => {
    const page = await fresh(t);
    await page.evaluate(() => { document.getElementById('spacer').style.height = '0px'; });
    await frames(page);
    const home = await pill(page);
    assert.ok(home, 'the pill shows first');
    let shown = 0;
    for (let dy = -64; dy <= 48; dy += 4) {
      await placeRow(page, home, dy);
      await frames(page);
      if (await pill(page)) shown++;
      assert.deepEqual(await covered(page), [], `action row ${dy} px from the pill's place: no control under the pill`);
      if (dy === 0) {
        await shot(page, 'on-actions');
        // the row sits where the pill was (the reported case): the pill moves up above it, still in the lower half
        const now = await pill(page), row = await page.evaluate(() => document.getElementById('actions').getBoundingClientRect().top);
        assert.ok(now, 'the pill still shows, moved up');
        assert.ok(now.bottom <= row, 'the pill sits above the action row');
        assert.ok(now.top > s.height / 2, 'it stays in the lower half of the window');
        for (const id of ['later', 'comment', 'none', 'pick']) assert.ok(await clickable(page, id), `a click on ${id} does not land on the pill`);
      }
    }
    assert.ok(shown > 0, 'the pill is not simply left out everywhere');
    // the row moves away again: the pill goes back to its place at the foot
    await page.evaluate(() => { document.getElementById('spacer').style.height = '0px'; });
    await frames(page);
    assert.deepEqual(await pill(page), home, 'the pill is back at its place');
  });

  // ORCH-4885: at 390 px the pill lay flush on the Before / After / Both switch of a before-and-after card and on a Live
  // tile's words. It keeps room around it (MB_ROOM in components.js), or stays away.
  for (const [what, html] of Object.entries(CASES)) test(`${name}: the pill keeps clear of ${what}`, { timeout: 60000 }, async t => {
    const page = await fresh(t);
    await page.evaluate(() => { document.getElementById('spacer').style.height = '0px'; });
    await frames(page);
    const home = await pill(page);
    assert.ok(home, 'the pill shows first');
    await page.evaluate(html => {
      const a = document.getElementById('actions');
      a.previousElementSibling.remove(); a.className = ''; a.innerHTML = html;
    }, html);
    let shown = 0;
    for (let dy = -160; dy <= 160; dy += 5) {
      await placeRow(page, home, dy);
      await frames(page);
      if (!await pill(page)) continue;
      shown++;
      const near = await tooNear(page);
      if (near.length) await shot(page, 'near');
      assert.deepEqual(near, [], `${what} ${dy} px from the pill's place: nothing under or against the pill`);
    }
    await placeRow(page, home, 0);
    await frames(page);
    await shot(page, what.replace(/\W+/g, '-'));
    assert.ok(shown > 0, 'the pill is not simply left out everywhere');
  });

  test(`${name}: a page that takes focus as a whole does not keep the pill away`, { timeout: 30000 }, async t => {
    const page = await fresh(t);
    // a scroll region with tabindex is a place, not a control under the pill
    await page.evaluate(() => { document.getElementById('main').tabIndex = 0; document.getElementById('spacer').style.height = '0px'; });
    await frames(page);
    assert.ok(await pill(page), 'the pill shows');
  });
}
