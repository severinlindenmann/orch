#!/usr/bin/env node
// The faults the full test found in the shared components (ORCH-6513, area A11, F1 to F17), each measured on the master
// gallery: words and buttons stay inside their card, lists scroll to their end, dates do not touch, and a closed dialog
// gives the keyboard back to the button that opened it, also where a click gives a button no focus (Safari).
// Runs in Chromium, and in WebKit (Safari's engine) where Playwright has it. CI: job page-smoke, after the split card head.
//
//   node workspace/src/orch_ui/tests/gallery_fits.cjs   (PW_DIR=<node_modules with playwright> optional)
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const headless = require(path.join(__dirname, '..', '..', '..', '..', 'e2e', 'headless.cjs'));
const { serve } = require('./ux_checks.cjs');

function playwright() {
  if (process.env.PW_DIR) return require(path.join(process.env.PW_DIR, 'playwright'));
  try { return require('playwright'); } catch (e) { /* fall through */ }
  return require(path.join(execFileSync('npm', ['root', '-g'], { encoding: 'utf8' }).trim(), 'playwright'));
}

// In the page: what is wrong, by the number of the fault. Every check also says so when its sample is gone.
const MEASURE = () => {
  const bad = {}, seen = el => el.getClientRects().length > 0 && el.checkVisibility({ visibilityProperty: true });
  const box = el => el.getBoundingClientRect(), words = el => el.textContent.trim().replace(/\s+/g, ' ').slice(0, 40);
  const textBox = el => { const r = document.createRange(); r.selectNodeContents(el); return r.getBoundingClientRect(); };
  const all = (n, sel) => { const l = [...document.querySelectorAll(sel)].filter(seen); bad[n] = bad[n] || []; if (!l.length) bad[n].push(`no ${sel} in the gallery`); return l; };
  // a part whose right or left end lies outside the box that cuts it (its padding counts as inside)
  const inside = (n, sel, frame) => { for (const el of all(n, sel)) { const a = box(el), b = box(el.closest(frame)); if (a.right > b.right + 1 || a.left < b.left - 1) bad[n].push(`"${words(el)}" leaves ${frame} by ${Math.round(Math.max(a.right - b.right, b.left - a.left))} px`); } };
  inside('F1', '.wsc-right-l', '.wsc-rights');
  inside('F1', '.wsc-rights .btn', '.wsc-rights');
  inside('F2', '.compact-actions .btn', '.card');
  for (const c of all('F3', '#g-long-title td.title-cell')) for (const el of c.querySelectorAll('.truncate')) if (box(el).right > box(c).right + 1) bad.F3.push(`"${words(el)}" runs over the next column by ${Math.round(box(el).right - box(c).right)} px`);
  for (const m of all('F4', '.drop-tile-media.is-text')) if (box(m.firstElementChild).bottom > box(m).bottom + 1) bad.F4.push(`the text is cut by ${Math.round(box(m.firstElementChild).bottom - box(m).bottom)} px`);
  for (const p of all('F6', '.chart-plot')) {
    const l = [...p.querySelectorAll('.chart-label')].filter(seen).map(el => ({ t: el.textContent, r: textBox(el) }));
    if (l.length < 2) bad.F6.push('no two dates under a chart');
    for (let i = 1; i < l.length; i++) if (l[i].r.left < l[i - 1].r.right + 2) bad.F6.push(`"${l[i - 1].t}" and "${l[i].t}" touch`);
  }
  for (const el of all('F7', '.speed-pop dd .meta')) if (textBox(el).right > box(el.closest('.speed-pop')).right) bad.F7.push(`"${words(el)}" leaves the panel`);
  for (const l of all('F8', '.files-pair .files-list')) {
    l.scrollTop = l.scrollHeight;
    const last = box(l.lastElementChild).bottom, end = box(l.closest('.files')).bottom;
    if (last > end + 1) bad.F8.push(`the last file ends ${Math.round(last - end)} px under the list and cannot be reached`);
  }
  inside('F9', '.queue-set .num-step', '.card');
  inside('F9', '.files-jump .chip', '.files');
  inside('F9', '.activity-facts,.activity-line,.activity-step', '.card');
  inside('F10', '.trust-ask>p,.trust-ask .fingerprint,.trust-own .fingerprint', '.card');
  // the age of the picture shows after 10 quiet seconds: say it now, that is the fullest bar
  for (const a of document.querySelectorAll('.bview-age')) if (!a.textContent) a.textContent = 'Last change 21 s ago';
  inside('F11', '.bview-bar .btn', '.bview');
  inside('F12', '.term-say,.term-tools .btn', '.term-bar');
  if (scrollY > 5) bad.F13 = [`the page opened ${Math.round(scrollY)} px down`]; else bad.F13 = [];
  for (const r of all('F14', '.gtree[data-mode=strip] .gtree-row')) if (r.scrollWidth > r.clientWidth + 1) bad.F14.push(`"${words(r)}" is ${r.scrollWidth - r.clientWidth} px wider than its box`);
  for (const p of all('F15', '#chat-work .chat-pick')) if (box(p).top < box(p.parentElement).top) bad.F15.push('the @ list stands above its sample');
  for (const s of all('F16', '.ui-native-select')) if (box(s).width > 2 || box(s).height > 2) bad.F16.push(`the hidden list under "${s.getAttribute('aria-label') || s.name}" is ${Math.round(box(s).width)} x ${Math.round(box(s).height)} px`);
  for (const t of all('F17', '.result[data-size=sm] .result-prtitle')) if (box(t).bottom > box(t.closest('.result-body')).bottom + 1) bad.F17.push(`"${words(t)}" is cut by ${Math.round(box(t).bottom - box(t.closest('.result-body')).bottom)} px`);
  inside('F18', '#g-narrow-tile .wall-acts :is(a,.btn)', '.wall-tile');   // a pinned tile beside an open pane (ORCH-6559)
  // panes under 900 px stand one below the other (ORCH-6733)
  for (const p of all('F19', '.panes')) if (innerWidth < 900) { const k = [...p.children].filter(seen); for (let i = 1; i < k.length; i++) if (box(k[i]).top < box(k[i - 1]).bottom - 1) bad.F19.push(`part ${i + 1} lies ${Math.round(box(k[i - 1]).bottom - box(k[i]).top)} px over part ${i}`); for (const c of k) if (c.scrollHeight > c.clientHeight + 1) bad.F19.push(`"${words(c)}" is cut`); }
  return bad;
};

const pw = playwright();
const ENGINES = ['chromium', 'webkit'].filter(n => n === 'chromium' || fs.existsSync(pw[n].executablePath()));
let server, base;
const browsers = {};
test.before(async () => {
  server = await serve(path.resolve(__dirname, '../static'));
  base = `http://127.0.0.1:${server.address().port}/gallery.html`;
  for (const n of ENGINES) browsers[n] = await headless.launch(pw[n], { headless: true });
});
test.after(async () => { for (const b of Object.values(browsers)) await b.close(); server?.close(); });

// three pages at a time: the gallery is long, one after the other took over a minute
test.describe('gallery', { concurrency: 3 }, () => { for (const engine of ENGINES) for (const [width, height] of [[320, 700], [390, 844], [1280, 800], [1920, 1080]]) {
  test(`${engine} ${width}: nothing in the gallery is cut off or out of reach`, { timeout: 120000 }, async t => {
    const ctx = await browsers[engine].newContext({ viewport: { width, height }, reducedMotion: 'reduce', colorScheme: 'dark' });
    t.after(() => ctx.close());
    const page = await ctx.newPage();
    page.setDefaultTimeout(100000);   // a long page: a busy computer needs more than the usual 30 s
    await page.goto(base, { waitUntil: 'domcontentloaded', timeout: 100000 });
    await page.evaluate(() => document.fonts.ready);
    await page.waitForSelector('#term-off .term-say');
    const bad = await page.evaluate(MEASURE);
    assert.equal(Object.entries(bad).filter(([, l]) => l.length).map(([n, l]) => `\n  ${n}: ${[...new Set(l)].join('; ')}`).join(''), '');
  });
}
for (const engine of ENGINES) {
  test(`${engine}: a closed dialog gives the keyboard back to a button that got no focus from the click (F5)`, { timeout: 120000 }, async t => {
    const page = await browsers[engine].newPage({ viewport: { width: 1280, height: 800 }, reducedMotion: 'reduce' });
    t.after(() => page.close());
    page.setDefaultTimeout(100000);
    await page.goto(base, { waitUntil: 'domcontentloaded', timeout: 100000 });
    // Safari's way, in every engine: a mouse press gives a button no focus
    await page.evaluate(() => document.addEventListener('mousedown', e => { if (e.target.closest('button')) { e.preventDefault(); document.activeElement?.blur?.(); } }, true));
    await page.getByRole('button', { name: 'Open dialog', exact: true }).first().click();
    await page.waitForSelector('dialog[open]');
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => !document.querySelector('dialog[open]'));
    assert.equal(await page.evaluate(() => document.activeElement.textContent.trim()), 'Open dialog');
  });
  // ORCH-6733: the keyboard comes back after an open list closes by scrolling and after Copy with the clipboard refused;
  // an open menu's sample (data-open="true") names no window.
  test(`${engine}: the keyboard is not lost by scrolling under an open list or by Copy; an open menu sample gives no error`, { timeout: 120000 }, async t => {
    const page = await browsers[engine].newPage({ viewport: { width: 1280, height: 800 }, reducedMotion: 'reduce' }), errors = [];
    t.after(() => page.close());
    page.setDefaultTimeout(100000);
    page.on('pageerror', e => errors.push(String(e)));
    await page.goto(base, { waitUntil: 'domcontentloaded', timeout: 100000 });
    const list = page.locator('.ui-select-trigger:visible').first();
    await list.scrollIntoViewIfNeeded();
    await list.focus();
    await page.keyboard.press('Enter');
    await page.waitForSelector('.ui-option:visible');
    const y = await page.evaluate(() => scrollY);
    await page.mouse.move(5, 400);
    await page.mouse.wheel(0, 300);
    await page.waitForFunction(() => !document.querySelector('.ui-select-trigger[aria-expanded=true]'));
    assert.equal(await list.evaluate(b => b === document.activeElement), true, 'after scrolling the keyboard is not on the list');
    await page.waitForFunction(was => scrollY > was, y);
    const got = await page.evaluate(async () => {
      Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: () => Promise.reject(new Error('refused')) } });
      const b = document.createElement('button'); b.textContent = 'Copy path'; document.body.append(b); b.focus();
      await UI.copyText('/a/b');
      return document.activeElement === b;
    });
    assert.equal(got, true, 'after Copy the keyboard is not on the button');
    await page.evaluate(() => document.querySelectorAll('[data-open="true"]').forEach(el => el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }))));
    await page.waitForTimeout(50);
    // WebKit reports the closed frame of the app sample as an error of the page: not ours
    assert.deepEqual(errors.filter(e => !/sandboxed/.test(e)), []);
  });
} });
