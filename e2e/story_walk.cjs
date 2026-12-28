// The clicks of the story run (e2e/scenarios_story.py, MSG-STORY): one person's sitting at one dashboard page.
//
//   node story_walk.cjs <stage> <cfg.json>
//   cfg = {out, tokcmd, tag, width, ws: {A: {base, id, dir, name}, B: {...}}, title?, ticket?, question?}
//
// Stages: create (A: New ticket, Start now), request (B: Work on it), merge (A: Put it live), close (A: Close it,
// Done after a reload, Chat), after (B: Chat, Tickets). Each one signs in the way a person does (a one-time
// sign-in link), clicks by roles and visible words, takes pictures (<out>/<tag>-<n>-<stage>-<label>.png) and prints
// ONE JSON line: {ok, faults: [...], vars: {...}}. A console error, a refused action and, on the phone width, a
// page wider than the screen are faults too. It never throws: a step that fails is a fault and the next one is tried.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const { execFileSync } = require('node:child_process');
const headless = require('./headless.cjs');
const PW = process.env.PW_DIR || path.join(os.homedir(), 'orch-dev', 'e2e', 'dashboard', 'node_modules');
const { chromium } = require(path.join(PW, 'playwright'));

const [stage, cfgFile] = process.argv.slice(2);
const cfg = JSON.parse(fs.readFileSync(cfgFile, 'utf8'));
const PHONE = cfg.width < 600;
const VIEW = { width: cfg.width, height: PHONE ? 844 : 800 };
const ORDER = ['create', 'request', 'merge', 'close', 'after'];
const faults = [];
const vars = {};
let shots = 0;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const short = e => String(e && e.message || e).split('\n').slice(0, 3).join(' | ').slice(0, 400);
const fault = text => faults.push(text);

async function step(what, fn) {
  try { await fn(); return true; } catch (e) { fault(`${what}: ${short(e)}`); return false; }
}

// A fresh one-time sign-in link, written the way `orch login` does it (lib.dashboard_signin).
async function signIn(browser, key) {
  const w = cfg.ws[key];
  const token = execFileSync(cfg.tokcmd[0], [...cfg.tokcmd.slice(1), w.dir], { encoding: 'utf8' }).trim();
  const ctx = await browser.newContext(PHONE ? { viewport: VIEW, isMobile: true, hasTouch: true } : { viewport: VIEW });
  const page = await ctx.newPage();
  page.on('console', m => { if (m.type() === 'error') fault(`console error in ${w.name} at ${hashOf(page)}: ${m.text().slice(0, 240)}`); });
  // with the place in the code (the first line of the stack that names a file), so the fault says what to fix
  page.on('pageerror', e => fault(`page error in ${w.name} at ${hashOf(page)}: ${String(e).slice(0, 240)}${where(e)}`));
  page.on('requestfinished', async r => {
    try {
      if (!r.url().endsWith('/api/act')) return;
      const res = await r.response();
      if (res && res.status() >= 400) fault(`${w.name}: the page's action ${r.headers()['x-orch-op'] || ''} was refused (${res.status()}): ${(await res.text()).slice(0, 200)}`);
    } catch (_) { /* the page is gone */ }
  });
  await page.goto(w.base + '/#launch=' + token);
  await page.waitForFunction(() => !location.hash.startsWith('#launch') && !!document.querySelector('a[href="#home"]'), null, { timeout: 30000 });
  await sleep(1000);
  return { page, ctx, w };
}
const where = e => { const m = /\(?(?:https?:\/\/[^/\s]+)?\/([^\s()]+:\d+):\d+\)?/.exec(String(e && e.stack || '')); return m ? ` (${m[1]})` : ''; };
const hashOf = page => { try { return new URL(page.url()).hash || '#'; } catch (_) { return '?'; } };

async function go(page, hash, wait = 1500) {
  await page.evaluate(h => { location.hash = h; }, hash);
  await sleep(wait);
}
// What the server holds, read the way the page reads it.
const state = page => page.evaluate(async () => (await fetch('/api/state', { cache: 'no-store' })).json());
const mainText = page => page.evaluate(() => (document.querySelector('main') || document.body).innerText || '');
async function seen(page, words, what, secs = 25) {
  const end = Date.now() + secs * 1000;
  let text = '';
  while (Date.now() < end) {
    text = await mainText(page).catch(() => '');
    if (words.every(w => (w instanceof RegExp ? w.test(text) : text.includes(w)))) return text;
    await sleep(500);
  }
  throw new Error(`${what}: the page does not show ${words.map(String).join(' + ')}. It shows: ${text.replace(/\s+/g, ' ').slice(0, 300)}`);
}
async function shot(page, label) {
  shots += 1;
  const n = String(ORDER.indexOf(stage) + 1) + String(shots).padStart(2, '0');
  await sleep(400);
  await page.screenshot({ path: path.join(cfg.out, `${cfg.tag}-${n}-${stage}-${label}.png`) }).catch(e => fault(`picture ${label}: ${short(e)}`));
  if (PHONE) {
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth).catch(() => 0);
    if (wide > 2) fault(`${label}: the page at ${hashOf(page)} is ${wide} px wider than the 390 screen (sideways scroll)`);
  }
}
// A Review card's answer: one click for Close it / Put it live, pick then "Use <answer>" for a question's options.
async function answer(page, name) {
  const host = page.locator('[data-key="review-host"]');
  const b = host.getByRole('button', { name }).filter({ visible: true }).first();
  await b.waitFor({ timeout: 25000 });
  await b.click();
  const use = host.getByRole('button', { name: /^\s*Use / }).filter({ visible: true }).first();
  if (await use.waitFor({ timeout: 2500 }).then(() => true, () => false)) await use.click();
}

const STAGES = {
  // A: New ticket, the request in one sentence, Create ticket; the ticket opens on its set-up view, Start now starts the helper
  async create(browser) {
    const { page } = await signIn(browser, 'A');
    await go(page, '#home');
    await shot(page, 'A-home');
    await step('New ticket button', async () => {
      await page.getByRole('button', { name: /New ticket/ }).or(page.getByRole('link', { name: /New ticket/ })).filter({ visible: true }).first().click({ timeout: 10000 });
      await page.waitForFunction(() => location.hash === '#new', null, { timeout: 10000 });
    });
    const form = page.locator('.new-ticket-page');
    await step('write the request', () => form.getByPlaceholder(/What should the helper do/).fill(cfg.title, { timeout: 10000 }));
    await shot(page, 'A-new-ticket');
    const started = await step('Start now', async () => {
      await form.getByRole('button', { name: /^\s*Create ticket/ }).click({ timeout: 10000 });
      await page.waitForFunction(() => location.hash.startsWith('#ticket/'), null, { timeout: 30000 });
      await page.locator('[data-key="setup-start"]').click({ timeout: 40000 });
      await page.locator('[data-setup]').waitFor({ state: 'detached', timeout: 30000 });
    });
    if (started) {
      const st = await state(page).catch(() => ({}));
      const mine = (st.tickets || []).find(t => String(t.title || '').startsWith(cfg.title));
      vars.ticket = mine ? mine.id : decodeURIComponent(hashOf(page).slice('#ticket/'.length)).split(/[?&]/)[0];
      await step('the new ticket page', () => seen(page, [cfg.title], 'after Start now'));
    }
    await shot(page, 'A-ticket-started');
    await sleep(6000);
    await shot(page, 'A-ticket-6s-later');
  },

  // B: the question of A's helper is a new request with one card; the person says Work on it
  async request(browser) {
    const { page } = await signIn(browser, 'B');
    await go(page, '#home', 2500);
    await shot(page, 'B-home-new-request');
    await go(page, '#review', 2500);
    const found = await step('B Review', () => seen(page, [cfg.ws.A.name, cfg.question.slice(0, 30)], 'the new request card'));
    await shot(page, 'B-review-card');
    if (found) await step('Do it', () => answer(page, /^\s*Do it/));
    await sleep(1500);
    await shot(page, 'B-review-answered');
    await sleep(8000);  // the answer is saved once its Undo moment has passed
    await go(page, '#chat/' + cfg.ws.A.id, 3000);
    await step('B Chat with A', () => seen(page, [cfg.question.slice(0, 30)], 'the question in the Chat with ' + cfg.ws.A.name));
    await shot(page, 'B-chat-with-A');
  },

  // A: the ticket shows B's answer; Review has the Merge card; Put it live
  async merge(browser) {
    const { page } = await signIn(browser, 'A');
    await go(page, '#ticket/' + cfg.ticket, 3000);
    await step('A ticket page', () => seen(page, [cfg.title], 'the ticket'));
    await shot(page, 'A-ticket-with-answer');
    await go(page, '#chat/' + cfg.ws.B.id, 3000);
    await step('A Chat with B', () => seen(page, [cfg.question.slice(0, 30), 'Answer from ' + cfg.ws.B.name], 'question and answer in the Chat with ' + cfg.ws.B.name));
    await shot(page, 'A-chat-with-B');
    await go(page, '#home', 2500);
    await shot(page, 'A-home-merge-waits');
    await go(page, '#review', 2500);
    const found = await step('A Review', () => seen(page, ['Plant cover change'], 'the Merge card'));
    await shot(page, 'A-review-merge-card');
    if (found) await step('Put it live', () => answer(page, /^\s*Put it live/));
    await sleep(1500);
    await shot(page, 'A-review-after-merge-click');
    await sleep(8000);
    await go(page, '#ticket/' + cfg.ticket, 3000);
    await shot(page, 'A-ticket-after-merge');
  },

  // A: the finished ticket's card on Review, Close it; Done on the page, after a reload; the list
  async close(browser) {
    const { page } = await signIn(browser, 'A');
    await go(page, '#home', 2500);
    await shot(page, 'A-home-check-waits');
    await go(page, '#review?card=' + encodeURIComponent('core:review:' + cfg.ticket), 3000);
    const found = await seen(page, [cfg.title], 'the Check card').then(() => true, () => false);
    await shot(page, 'A-review-check-card');
    if (found) {
      await step('Close it', () => answer(page, /^\s*Close it/));
      await sleep(800);
      await go(page, '#ticket/' + cfg.ticket, 3000);  // leaving Review saves the answer at once
    } else {
      // no card: say it, then close the ticket on its own page so the rest of the story still runs
      fault('the Check card is not on Review right after the merge: ' + (await mainText(page)).replace(/\s+/g, ' ').slice(0, 200));
      await go(page, '#ticket/' + cfg.ticket, 3000);
      await step('Close it on the ticket page', async () => {
        await page.getByRole('button', { name: 'Close it', exact: true }).filter({ visible: true }).first().click({ timeout: 15000 });
        await sleep(8000);  // its Undo moment
      });
    }
    await step('Done on the ticket page', () => seen(page, [cfg.title, 'Done'], 'after Close it'));
    await step('Done after a reload', async () => {
      await sleep(7000);
      await page.reload();
      await seen(page, [cfg.title, 'Done'], 'after a reload');
      const st = await state(page);
      const mine = (st.tickets || []).find(t => t.id === cfg.ticket);
      if (!mine || mine.status !== 'done') throw new Error('the page state says ' + (mine ? mine.status : 'no such ticket'));
    });
    await shot(page, 'A-ticket-done');
    await go(page, '#tickets', 2500);
    await shot(page, 'A-tickets');
    await go(page, '#home', 2500);
    await shot(page, 'A-home-end');
  },

  // B at the end: its Chat with A holds the question and its helper's answer; nothing waits
  async after(browser) {
    const { page } = await signIn(browser, 'B');
    await go(page, '#chat/' + cfg.ws.A.id, 3000);
    await step('B Chat with A', () => seen(page, [cfg.question.slice(0, 30), 'Answer from ' + cfg.ws.B.name], 'question and answer in the Chat with ' + cfg.ws.A.name));
    await shot(page, 'B-chat-with-A-end');
    await go(page, '#tickets', 2500);
    await shot(page, 'B-tickets-end');
    await go(page, '#home', 2500);
    await shot(page, 'B-home-end');
  },
};

(async () => {
  let browser;
  try {
    browser = await headless.launch(chromium, { headless: true });
    await STAGES[stage](browser);
  } catch (e) {
    fault(`${stage}: ${short(e)}`);
  } finally {
    if (browser) await browser.close().catch(() => {});
  }
  console.log(JSON.stringify({ ok: faults.length === 0, faults: [...new Set(faults)], vars }));
})();
