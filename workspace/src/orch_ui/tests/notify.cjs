#!/usr/bin/env node
// ORCH-6881: the notifications (UI.notify, components.js) with every length and place that went wrong before: a long
// pasted answer, a log, several at once, a message box that grows under them, a dialog, the keyboard, the phone.
// In headless Chromium on fixtures/toast_room.html (real master scripts and styles), at 1280, 1920 and 390.
// CI: job page-smoke, after toast_room.cjs.
//
//   node workspace/src/orch_ui/tests/notify.cjs        (PW_DIR and SHOTS_DIR as in toast_room.cjs)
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
  base = `http://127.0.0.1:${server.address().port}/tests/fixtures/toast_room.html`;
  browser = await headless.launch(playwright().chromium, { headless: true });
});
test.after(async () => { await browser?.close(); server?.close(); });

const LONG = 'Please move the delivery to Tuesday and tell the kitchen that the vegetarian boxes go first. '.repeat(40).trim();
const LOG = 'The build stopped at step 3 of 5.\n\n$ npm run build\n  Error: Cannot find module "./menu"\n' + '  at load (node:internal/modules/cjs/loader:1143:15)\n'.repeat(60);

// Everything that must be true of the pile at any moment; returns the problems.
const problems = page => page.evaluate(() => {
  const out = [], host = document.getElementById('ui-toasts'), h = host.getBoundingClientRect(), vh = innerHeight, vw = document.documentElement.clientWidth;
  if (!host.querySelector('.ui-toast')) return ['nothing shows'];
  if (h.top < 0 || h.bottom > vh + 1 || h.left < 0 || h.right > vw + 1) out.push('the pile leaves the screen');
  if (h.height > vh * .4 + 2) out.push(`the pile is ${Math.round(h.height)} px high, over 40% of the screen`);
  if (host.scrollWidth > host.clientWidth + 1) out.push('the pile scrolls sideways');
  if (!host.hasAttribute('data-in-dialog')) for (const el of document.querySelectorAll('[data-toast-clear]')) { const r = el.getBoundingClientRect(); if (r.width && h.bottom > r.top && h.top < r.bottom && h.right > r.left && h.left < r.right) out.push('it covers ' + (el.id || el.className)); }
  for (const b of host.querySelectorAll('.ui-toast')) {
    const box = b.getBoundingClientRect(), x = b.querySelector('.ui-toast-x').getBoundingClientRect(), t = b.querySelector('.ui-toast-title');
    if (t.getClientRects()[0].height > 41 && !b.hasAttribute('data-open')) out.push('a first line over two lines');
    if (x.right > box.right || x.left < t.getBoundingClientRect().right - 1) out.push('the x lies on the words');
    for (const n of b.querySelectorAll('.ui-toast-acts button')) { const r = n.getBoundingClientRect(), w = b.querySelector('.ui-toast-text').getBoundingClientRect(); if (r.right > box.right + 1 || r.left < box.left) out.push('a button leaves the box'); if (r.top < w.bottom - 1 && r.left < w.right - 1) out.push('a button lies on the words'); }
  }
  return out;
});

const SIZES = [[1280, 800], [1920, 1080], [390, 844]];
for (const [width, height] of SIZES) {
  const fresh = async (t, reducedMotion = 'reduce') => {
    const ctx = await browser.newContext({ viewport: { width, height }, reducedMotion, colorScheme: 'dark', isMobile: width < 500, hasTouch: width < 500 });
    t.after(() => ctx.close());
    const page = await ctx.newPage(), errors = [];
    page.setDefaultTimeout(4000);
    page.on('pageerror', e => errors.push(String(e)));
    t.after(() => assert.deepEqual(errors, [], 'no page errors'));
    await page.goto(base);
    return page;
  };
  const say = (page, ...a) => page.evaluate(a => { window.UI.toast(a[0], a[1] ? () => { window.undone = (window.undone || 0) + 1; } : null, a[2], a[3]); }, a);
  const look = async (page, what) => {
    await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
    await page.evaluate(() => Promise.all(document.getAnimations().filter(a => Number.isFinite(a.effect.getComputedTiming().endTime)).map(a => a.finished.catch(() => 0))));
    if (process.env.SHOTS_DIR) { fs.mkdirSync(process.env.SHOTS_DIR, { recursive: true }); await page.screenshot({ path: path.join(process.env.SHOTS_DIR, `notify-${width}-${what}.png`) }); }
    assert.deepEqual(await problems(page), [], what);
  };
  const T = { timeout: 30000 };

  test(`${width}: a long pasted answer stays small, opens inside itself and copies whole`, T, async t => {
    const page = await fresh(t);
    await say(page, 'Answered: ' + LONG, true, 'ok', { name: LONG });
    await look(page, 'long-answer');
    const text = await page.locator('.ui-toast-title').innerText();
    assert.match(text, /^Answered: Please move .* … .*go first\.$/, 'the start and the end of the words show');
    await page.evaluate(() => { window.UI.copyText = async x => { window.copied = x; return true; }; });
    await page.getByRole('button', { name: 'Copy' }).click();
    assert.equal(await page.evaluate(() => window.copied), 'Answered: ' + LONG);
    await page.getByRole('button', { name: 'Show more' }).click();
    await look(page, 'long-answer-open');
    assert.deepEqual([await page.locator('.ui-toast-title').innerText(), await page.locator('.ui-toast-detail').first().innerText()], ['Answered:', LONG]);
    assert.ok(await page.getByRole('button', { name: 'Undo' }).evaluate(b => { const r = b.getBoundingClientRect(); return b.contains(document.elementFromPoint(r.left + 9, r.top + 9)); }), 'its buttons stay in view');
    await page.getByRole('button', { name: 'Undo' }).click();
    assert.equal(await page.evaluate(() => window.undone), 1);
  });

  test(`${width}: a log waits behind Show more, the useful sentence shows`, T, async t => {
    const page = await fresh(t);
    await page.evaluate(d => { window.UI.notify({ kind: 'error', title: 'The preview did not start', detail: d, actions: [{ label: 'Try again', run() {} }] }); }, LOG);
    await look(page, 'log');
    assert.equal(await page.locator('.ui-toast-detail:visible').innerText(), 'The build stopped at step 3 of 5.');
    await page.getByRole('button', { name: 'Show more' }).click();
    await look(page, 'log-open');
    assert.ok(await page.locator('.ui-toast-log').isVisible());
    await say(page, 'word'.repeat(200));   // no spaces, no kind, old call
    await look(page, 'one-word');
  });

  test(`${width}: several at once: three show, an error is never pushed out, Clear all keeps it`, T, async t => {
    const page = await fresh(t);
    await say(page, 'Could not save the ticket. Try again.', false, 'error');
    for (const x of ['Moved to Done', 'Copied', 'Link copied', 'Ticket created', 'Unpinned']) await say(page, x, x === 'Moved to Done', 'ok');
    await look(page, 'several');
    assert.equal(await page.locator('.ui-toast').count(), 3);
    assert.equal(await page.locator('.ui-toast.error').count(), 1);
    await page.getByRole('button', { name: 'Show 3 more' }).click();
    await look(page, 'several-open');
    assert.equal(await page.locator('.ui-toast').count(), 6);
    await page.getByRole('button', { name: 'Clear all' }).click();
    await page.waitForFunction(() => document.querySelectorAll('.ui-toast').length === 1);
    assert.equal(await page.locator('.ui-toast.error').count(), 1, 'an error nobody has read stays');
  });

  test(`${width}: the same message counts, one with Undo never merges, a job keeps its one box`, T, async t => {
    const page = await fresh(t);
    for (let i = 0; i < 3; i++) await say(page, 'Copied', false, 'ok');
    assert.equal(await page.locator('.ui-toast').count(), 1);
    assert.equal(await page.locator('.ui-toast .badge').innerText(), '3 times');
    await say(page, 'Moved to Done', true, 'ok'); await say(page, 'Moved to Done', true, 'ok');
    assert.equal(await page.locator('.ui-toast').count(), 3);
    const job = o => page.evaluate(o => { window.UI.notify({ key: 'up', ...o }); }, o);
    await job({ kind: 'working', title: 'Uploading 3 files', progress: .4 });
    await look(page, 'job');
    assert.equal(await page.getByRole('progressbar').getAttribute('aria-valuenow'), '40');
    await job({ kind: 'done', title: '3 files uploaded' });
    assert.equal(await page.locator('.ui-toast', { hasText: 'upload' }).count(), 1);
    assert.equal(await page.getByRole('progressbar').count(), 0);
    // closed by hand: the next step of the job does not bring it back, its end does
    await job({ kind: 'working', title: 'Uploading again' });
    await page.locator('.ui-toast', { hasText: 'Uploading again' }).locator('.ui-toast-x').click();
    await page.waitForFunction(() => ![...document.querySelectorAll('.ui-toast')].some(n => /again/.test(n.textContent)));
    await page.mouse.move(5, 5); await page.waitForTimeout(500);   // off the pile: under the pointer new ones wait
    await job({ kind: 'working', title: 'Uploading again', progress: .5 });
    assert.equal(await page.locator('.ui-toast', { hasText: 'again' }).count(), 0);
    await job({ kind: 'error', title: 'The upload stopped' });
    assert.equal(await page.locator('.ui-toast.error').count(), 1);
  });

  test(`${width}: it stands above the message box and moves up while the box grows; the newest chat answer stays readable`, T, async t => {
    const page = await fresh(t);
    await page.evaluate(() => {
      document.getElementById('live-bar').remove();
      const box = document.createElement('div'); box.id = 'box'; box.dataset.toastClear = 'box'; box.className = 'card';
      box.style.cssText = 'position:fixed;left:16px;right:16px;bottom:16px;height:100px'; document.body.append(box);
      const log = document.createElement('div'); log.className = 'chat-log'; log.style.cssText = 'position:fixed;top:60px;left:16px;right:16px;bottom:132px;overflow:auto';
      for (let i = 0; i < 40; i++) { const p = document.createElement('p'); p.textContent = 'Message ' + i; log.append(p); } document.body.append(log); log.scrollTop = log.scrollHeight;
    });
    await say(page, 'Could not send your answer. Try again.', false, 'error');
    await look(page, 'chat');
    const clear = () => page.evaluate(() => document.querySelector('.chat-log p:last-child').getBoundingClientRect().bottom <= document.getElementById('ui-toasts').getBoundingClientRect().top + 1);
    assert.ok(await clear(), 'the newest answer is not covered');
    for (const h of [260, 420]) {
      await page.evaluate(h => { document.getElementById('box').style.height = h + 'px'; }, h);
      await page.waitForFunction(() => document.getElementById('ui-toasts').getBoundingClientRect().bottom <= document.getElementById('box').getBoundingClientRect().top);
      await look(page, 'chat-box-' + h);
    }
    await page.locator('.ui-toast-x').click();
    await page.waitForFunction(() => !document.querySelector('.ui-toast') && getComputedStyle(document.querySelector('.chat-log')).paddingBottom === '0px');
  });

  test(`${width}: in a dialog it stands above the buttons, and moves to the page when the dialog closes`, T, async t => {
    const page = await fresh(t);
    await page.evaluate(() => { const d = document.createElement('dialog'); d.id = 'd'; d.className = 'dialog'; d.innerHTML = '<h2>Rename</h2><p>A name</p><div class="actions"><button class="btn ghost">Cancel</button><button class="btn" id="save">Save</button></div>'; document.body.append(d); d.showModal(); });
    await say(page, 'Could not save: ' + LONG, false, 'error', { name: LONG });
    await look(page, 'dialog');
    assert.ok(await page.evaluate(() => { const n = document.getElementById('ui-toasts').getBoundingClientRect(), s = document.getElementById('save').getBoundingClientRect(); return n.bottom <= s.top + 1 && document.elementFromPoint(s.left + s.width / 2, s.top + s.height / 2).id === 'save'; }), 'Save stays free');
    await page.locator('.ui-toast-x').focus(); await page.keyboard.press('Escape');
    await page.waitForFunction(() => !document.querySelector('.ui-toast'));
    assert.equal(await page.evaluate(() => document.getElementById('d').open), true, 'Escape closes the message, not the dialog');
    await say(page, 'Could not save. Try again.', false, 'error');
    await page.evaluate(() => document.getElementById('d').close());
    await page.waitForFunction(() => document.getElementById('ui-toasts').parentElement === document.body);
    await look(page, 'dialog-closed');
  });

  test(`${width}: it never takes the focus; closing by keyboard hands it on and back`, T, async t => {
    const page = await fresh(t);
    await page.focus('#top-1');
    await say(page, 'First error', false, 'error'); await say(page, 'Second error', false, 'error');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'top-1');
    await page.locator('.ui-toast', { hasText: 'First' }).locator('.ui-toast-x').focus(); await page.keyboard.press('Enter');
    await page.waitForFunction(() => document.querySelectorAll('.ui-toast').length === 1);
    assert.ok(await page.evaluate(() => document.activeElement.closest('.ui-toast')?.textContent.includes('Second')));
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => !document.querySelector('.ui-toast'));
    assert.equal(await page.evaluate(() => document.activeElement.id), 'top-1');
  });
}

// ORCH-6881, found by the review of the first build.
const desk = async t => {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, reducedMotion: 'no-preference' }); t.after(() => ctx.close());
  const page = await ctx.newPage(); page.setDefaultTimeout(4000);
  await page.addInitScript(() => {   // what a screen reader is told
    window.told = []; const make = Element.prototype.attachShadow;
    Element.prototype.attachShadow = function (o) { const root = make.call(this, o); new MutationObserver(l => { for (const m of l) for (const n of m.addedNodes) if (n.tagName === 'P') window.told.push(m.target.getAttribute('aria-live') + ' ' + n.textContent); }).observe(root, { childList: true, subtree: true }); return root; };
  });
  await page.goto(base); return page;
};
const box = (page, text) => page.locator('.ui-toast', { hasText: text });

test('two failures with a button stay two, and a double click acts once', { timeout: 30000 }, async t => {
  const page = await desk(t);
  await page.evaluate(() => { window.ran = []; for (const n of ['a', 'b']) { const f = () => window.ran.push(n); f.label = 'Send again'; UI.toast('Could not send your answer.', f, 'error'); } });
  assert.equal(await page.locator('.ui-toast').count(), 2);
  await page.getByRole('button', { name: 'Send again' }).first().dblclick();
  await page.waitForFunction(() => document.querySelectorAll('.ui-toast').length === 1);
  assert.deepEqual(await page.evaluate(() => window.ran), ['a']);
});

// ORCH-6962: a press that ends beside its button is no click to the browser, so x did nothing when the pile moved meanwhile
test('the pile stands still while one of its buttons is pressed, so x always closes', { timeout: 30000 }, async t => {
  const grow = () => { const n = document.createElement('div'); n.dataset.toastClear = 'box'; n.style.cssText = 'position:fixed;left:0;right:0;bottom:0;height:150px'; document.body.append(n); window.UI.toastPlace(); };
  const meanwhile = {
    'the message box under it grows': grow,
    'the message below goes away': () => { [...document.querySelectorAll('.ui-toast')].pop().remove(); },
    'a new one comes': () => { window.UI.toast('Newer', null, 'error'); },
  };
  for (const [what, happens] of Object.entries(meanwhile)) {
    const page = await desk(t);
    await page.evaluate(() => { UI.toast('Mine', null, 'error'); UI.toast('Below', null, 'error'); });
    await page.focus('#top-1');   // the press takes the focus from here
    await page.waitForTimeout(300);
    const at = await box(page, 'Mine').locator('.ui-toast-x').boundingBox();
    await page.mouse.move(at.x + at.width / 2, at.y + at.height / 2); await page.mouse.down();
    await page.evaluate(happens); await page.waitForTimeout(300);
    await page.mouse.up();
    await box(page, 'Mine').waitFor({ state: 'detached' }).catch(() => assert.fail('x did nothing when ' + what));
    await look2(page, what);
  }
  // pressed while it still slides to its place; let go beside the button: not closed, and the pile goes on
  const page = await desk(t);
  await page.evaluate(() => { UI.toast('Mine', null, 'error'); });
  await page.waitForTimeout(300);
  await page.evaluate(() => { document.documentElement.style.setProperty('--dur-settle', '3000ms'); UI.toast('Below', null, 'error'); });
  const at = await box(page, 'Mine').locator('.ui-toast-x').boundingBox();
  await page.mouse.move(at.x + at.width / 2, at.y + at.height / 2); await page.mouse.down(); await page.waitForTimeout(600);
  assert.ok(await page.evaluate(([x, y]) => !!document.elementFromPoint(x, y)?.closest('.ui-toast-x'), [at.x + at.width / 2, at.y + at.height / 2]), 'the x stays under the pointer');
  await page.evaluate(grow);
  await page.mouse.move(20, 20); await page.mouse.up();
  await look2(page, 'let go beside it');
  assert.equal(await page.locator('.ui-toast').count(), 2);
});
const look2 = (page, what) => page.waitForFunction(() => {   // after the press the pile stands where it belongs, above the message box
  const n = document.querySelector('[data-toast-clear=box]'), h = document.getElementById('ui-toasts').getBoundingClientRect();
  return !n || h.bottom <= n.getBoundingClientRect().top;
}).catch(() => assert.fail('the pile did not move on after: ' + what));

test('Show more keeps its message although newer ones wait; the waiting ones say so, also at the top', { timeout: 30000 }, async t => {
  for (const top of [false, true]) {
    const page = await desk(t);
    if (top) await page.evaluate(() => { document.body.dataset.liveLayer = 'right'; });
    await page.evaluate(l => { UI.toast('First ' + l, null, 'error', { name: l }); }, LONG);
    await box(page, 'First').hover();
    await page.evaluate(() => { for (const x of ['Two', 'Three', 'Four', 'Five']) UI.toast(x, null, 'error'); });
    assert.equal(await page.locator('.ui-toast').count(), 1, 'new ones wait while one is read');
    await page.getByRole('button', { name: 'Show 4 more' }).waitFor();
    await box(page, 'First').getByRole('button', { name: 'Show more' }).click();
    assert.equal(await box(page, 'First').getByRole('button', { name: 'Show less' }).count(), 1);
  }
});

test('a message moved away under the pointer, or left by keyboard, lets the others go on', { timeout: 30000 }, async t => {
  const page = await desk(t);
  await page.evaluate(() => { const d = document.createElement('dialog'); d.className = 'dialog'; d.innerHTML = '<h2>A</h2>'; document.body.append(d); d.showModal(); UI.toast('In the dialog', null, 'error'); });
  await box(page, 'In the dialog').hover();
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => document.getElementById('ui-toasts').parentElement === document.body);
  await page.evaluate(() => UI.toast('Next', null, 'error')); await box(page, 'Next').waitFor();
  await box(page, 'Next').locator('.ui-toast-x').focus(); await page.keyboard.press('Shift+Tab'); await page.keyboard.press('Tab');
  await page.evaluate(() => UI.toast('Later', null, 'error'));
  assert.equal(await box(page, 'Later').count(), 0);
  await page.focus('#top-1'); await box(page, 'Later').waitFor();
});

test('a screen reader hears each message once, a job at its start and its end', { timeout: 30000 }, async t => {
  const page = await desk(t);
  await page.evaluate(() => { UI.toast('Saved', null, 'ok'); UI.toast('It broke', null, 'error'); for (const n of [1, 2, 3]) UI.notify({ key: 'j', kind: 'working', title: 'Uploading ' + n + ' of 3' }); });
  await page.waitForTimeout(200);
  await box(page, 'Saved').locator('.ui-toast-x').click();
  await page.evaluate(() => { UI.notify({ key: 'j', kind: 'done', title: 'Uploaded' }); });
  await page.waitForTimeout(400);
  assert.deepEqual((await page.evaluate(() => window.told)).sort(), ['assertive Error: It broke', 'polite Done: Saved', 'polite Done: Uploaded', 'polite Working: Uploading 1 of 3']);
});

test('time: a done message leaves by itself, one with Undo later, a warning stays; reading one stops the clock', { timeout: 30000 }, async t => {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } }); t.after(() => ctx.close());
  const page = await ctx.newPage(); await page.clock.install(); await page.goto(base);
  await page.evaluate(() => { UI.toast('Saved', null, 'ok'); UI.toast('Moved to Done', () => {}, 'ok'); UI.toast('Low disk', null, 'warn'); });
  const texts = () => page.locator('.ui-toast-title').allInnerTexts();
  await page.clock.runFor(5000); assert.equal((await texts()).length, 3);
  await page.locator('.ui-toast', { hasText: 'Saved' }).hover(); await page.clock.runFor(20000);
  assert.equal((await texts()).length, 3, 'nothing leaves while one is read');
  const left = n => page.waitForFunction(n => document.querySelectorAll('.ui-toast').length === n, n, { timeout: 4000 });   // the fade runs in real time
  await page.mouse.move(10, 10); await page.clock.runFor(2500); await left(2);
  assert.deepEqual(await texts(), ['Moved to Done', 'Low disk']);
  await page.clock.runFor(5000); await left(1); assert.deepEqual(await texts(), ['Low disk']);
  await page.clock.runFor(60000); assert.deepEqual(await texts(), ['Low disk']);
});
