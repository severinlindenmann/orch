// Reading empties Needs you, and the Tickets filter stays (ORCH-6352, ORCH-6353) on a local test relay with real data
// from three workspaces: opening a ticket keeps its question on the list, Mark as read and Read all take it off without
// an answer, Undo brings it back, a new question comes by itself, "N read, still open" shows the rest; a hidden workspace
// has no ticket on Tickets, the last filter is there after a reload, and an empty list names its filter. Run it with
// run.sh (ONLY=read). Pictures at 1280, 1920, 390 and 320 go to OUT; SNAP=<folder> writes the mockup pages.
import { createRequire } from 'module';
const require = createRequire(process.env.PW_DIR + '/');
const { chromium } = require('playwright');
import headless from '../../../e2e/headless.cjs'; // the keychain options (ORCH-615)
import { makePerson, webSignIn } from './signin.mjs';
import { makeSnap } from './snap.mjs';
const PUB = process.env.PUB, ADM = process.env.ADM, TOK = process.env.ADMIN_TOKEN, OUT = process.env.OUT;
const must = (c, m) => { if (!c) { console.error('FAIL: ' + m); process.exit(1); } else console.log('ok  ' + m); };
const rid = (p) => p + Array.from({ length: 16 }, () => 'abcdefghijklmnopqrstuvwxyz0123456789'[Math.floor(Math.random() * 36)]).join('');
const ago = (min) => new Date(Date.now() - min * 60000).toISOString().replace(/\.\d+Z$/, 'Z');
async function admin(method, path, body) {
  const r = await fetch(ADM + path, { method, headers: { 'X-Orch-Admin': TOK, 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  return { s: r.status, j: r.status === 204 ? null : await r.json() };
}
const wsH = (ws) => ({ 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token, 'Content-Type': 'application/json' });
async function newWs(name) {
  const a = await admin('POST', '/admin/api/workspaces', { name, description: 'd', tags: ['x'] });
  const ws = { id: a.j.id || a.j.workspace.id, token: a.j.token, name };
  await fetch(PUB + '/v1/whoami', { headers: wsH(ws) });
  must((await admin('PUT', `/admin/api/workspaces/${ws.id}/web-app`, { on: true })).s === 200, name + ': web app on');
  return ws;
}
async function send(ws, type, t, body, min) {
  const m = { schema: 'orch.msg/1', id: rid('m_'), from: ws.id, created_at: ago(min), to: 'phones', type, ticket: t.id, key: t.key, body };
  const r = await fetch(PUB + '/v1/messages', { method: 'POST', headers: wsH(ws), body: JSON.stringify(m) });
  if (r.status >= 300) throw new Error('send ' + r.status + ' ' + (await r.text()));
}
const ticket = (ws, t, min) => send(ws, 'text', t, { text: t.say, update: { kind: t.status === 'done' ? 'result' : 'note', title: t.title }, ticket_view: { title: t.title, status: t.status || 'active', running: t.status !== 'done', done: 1, total: 3, checklist: [], history_tail: [], attachments: [] } }, min);
const question = (ws, t, text, options, min, n = 1) => send(ws, 'question', t, { question_id: 'q' + n, title: t.title, text, options, recommended: options[0] }, min);

(async () => {
  const garden = await newWs('Garden plan'), office = await newWs('Pilatus office'), home = await newWs('Home');
  const anna = await makePerson('Rita', { [garden.id]: 'owner', [office.id]: 'member', [home.id]: 'member' });
  const browser = await headless.launch(chromium, {});
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, extraHTTPHeaders: { 'X-Forwarded-For': '192.0.2.63' } });
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  const snap = makeSnap(page, { 'read-1-before': 'needs-mark', 'read-3-after': 'needs-read', 'filter-1-all': 'tickets', 'filter-3-empty': 'tickets-filtered' });
  // every state at four widths, with the UX checks a program can see
  const shot = async (name) => {
    for (const [w, h] of [[1920, 1080], [390, 844], [320, 700], [1280, 800]]) {
      await page.setViewportSize({ width: w, height: h });
      const back = page.locator('#b-thread [data-back]'); // a phone shows one pane: the list, not the open chat
      if (w < 700 && await back.isVisible()) await back.click();
      must(await page.locator('#b-list').isVisible(), `${name} ${w}: the list is on screen`);
      await page.waitForTimeout(250);
      await page.screenshot({ path: `${OUT}/${name}-${w}.png` });
      const u = await page.evaluate(() => {
        const seen = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden' && !el.closest('[hidden], dialog:not([open])'); };
        const all = (q) => [...document.querySelectorAll(q)].filter(seen);
        return { sideways: document.documentElement.scrollWidth > innerWidth + 1, primaries: all('.btn.primary').length, small: all('button, summary').filter((el) => { const r = el.getBoundingClientRect(); return r.width < 24 || r.height < 24; }).map((el) => el.textContent.trim()), h1: all('h1').length,
          cut: all('#b-list button, #b-list summary').filter((el) => { const r = el.getBoundingClientRect(); return r.left < -1 || r.right > innerWidth + 1; }).map((el) => el.textContent.trim()) };
      });
      must(!u.sideways && u.primaries <= 1 && !u.small.length && u.h1 === 1 && !u.cut.length, `UX ${name} ${w}: ${JSON.stringify(u)}`);
    }
    await snap(name);
  };
  await webSignIn(page, anna);
  const beds = { id: 't_beds01', key: 'GAR-1', title: 'Plan the garden beds', say: 'The beds are drawn.' };
  const hedge = { id: 't_hedge01', key: 'GAR-2', title: 'Order the hedge', say: 'Two offers are in.' };
  const lamp = { id: 't_lamp01', key: 'PIL-1', title: 'New lamps for the office', say: 'I compared four lamps.' };
  const bill = { id: 't_bill01', key: 'HOM-1', title: 'Heating bill', say: 'The bill is paid.', status: 'done' };
  await ticket(garden, beds, 30); await question(garden, beds, 'Which beds first?', ['Roses', 'Herbs'], 28);
  await ticket(garden, hedge, 26); await question(garden, hedge, 'Which offer?', ['CHF 840.00', 'CHF 910.00'], 24);
  await ticket(office, lamp, 22); await question(office, lamp, 'Which lamp?', ['Oak', 'Steel'], 20);
  await ticket(home, bill, 60);
  await page.reload();
  const count = page.locator('#tabbar [data-needs-count]'), cards = page.locator('#b-list .x-needs > .x-needs-v2').filter({ has: page.locator('[data-mark-read]') });
  const row = (name) => page.locator('#b-list .short-row', { hasText: name });
  const tab = async (t) => { await page.locator(`.x-filter [data-tab=${t}]`).click(); };
  const waits = (n) => page.waitForFunction((k) => (document.querySelector('[data-needs-count]') || {}).textContent === k, String(n), { timeout: 20000 });
  await waits(3);

  // ---- ORCH-6352 ----
  await tab('needs');
  must(await cards.count() === 3, 'Needs you: three entries, each with Mark as read');
  await tab('tickets'); await row('Plan the garden beds').click();
  await page.locator('#b-thread', { hasText: 'Which beds first?' }).waitFor();
  await tab('needs');
  must(await cards.count() === 3, 'opening a ticket takes no question off the list');
  await shot('read-1-before');
  await cards.filter({ hasText: 'Which beds first?' }).locator('[data-mark-read]').click();
  await waits(2);
  must(await cards.count() === 2 && await page.locator('[data-needs-read] > summary').innerText().then((t) => t.includes('1 read, still open')), 'Mark as read: off the list and the number, "1 read, still open"');
  await page.locator('.toast', { hasText: 'Nothing was answered' }).getByRole('button', { name: 'Undo' }).click();
  await waits(3);
  must(await page.locator('[data-needs-read]').count() === 0, 'Undo brings it back');
  await tab('chats');
  const menu = page.locator(`[data-place-menu="${garden.id}"]`);
  await menu.locator('summary').click(); await menu.locator('[data-read-all]').click();
  await waits(1);
  must(!(await page.locator('.x-chat', { hasText: 'Garden plan' }).innerText()).includes('Needs you'), 'Read all: the workspace row says Needs you no more');
  await tab('needs');
  must(await cards.count() === 1, 'Read all took both entries of the workspace off');
  await page.locator('[data-needs-read] > summary').click();
  must(await page.locator('[data-needs-read] .qcard').count() === 2, 'the line shows both, still open');
  await shot('read-3-after');
  await tab('tickets'); await row('Plan the garden beds').click();
  await page.locator('#b-thread', { hasText: 'Which beds first?' }).waitFor();
  must(await page.locator('#b-thread', { hasText: 'Which beds first?' }).getByRole('button', { name: /Roses/ }).count() > 0, 'in the ticket the question stands with its buttons');
  await page.reload(); await waits(1);
  must(true, 'still read after a reload');
  const p2 = await ctx.newPage(); await p2.goto(PUB + '/app');
  await p2.locator('.x-filter [data-tab=needs]').click(); await p2.locator('[data-needs-read]').waitFor({ timeout: 20000 });
  await p2.locator('[data-mark-read]').first().click();
  await page.waitForFunction(() => document.querySelector('[data-needs-count]').hidden, null, { timeout: 5000 });
  await p2.locator('.toast').getByRole('button', { name: 'Undo' }).click(); await waits(1); await p2.close();
  must(true, 'a second tab of this browser follows at once');
  await question(garden, beds, 'And which soil?', ['Clay', 'Sand'], 0, 2);
  await waits(2);
  must(true, 'a new question comes by itself');

  // ---- ORCH-6353 ----
  await tab('tickets'); await row('Heating bill').waitFor();
  await shot('filter-1-all');
  await page.locator('[data-ticket-show=active]').click();
  must(await row('Heating bill').count() === 0 && await row('New lamps').count() === 1, 'Active leaves out what is done');
  const pick = page.locator('[data-place-menu=tickets]');
  await pick.locator('summary').click(); await pick.locator(`[data-ticket-ws="${home.id}"]`).waitFor();
  await shot('filter-2-menu');
  await pick.locator(`[data-ticket-ws="${home.id}"]`).click(); await page.keyboard.press('Escape');
  await page.reload(); await page.locator('[data-ticket-show-all]').waitFor({ timeout: 20000 });
  must((await page.locator('#b-list .empty-state').innerText()).includes('The filter Active · Home hides 4 tickets.'), 'the filter is there after a reload, and the empty list names it');
  await shot('filter-3-empty');
  await page.locator('[data-ticket-show-all]').click(); await row('Heating bill').waitFor();
  must(await page.locator('#b-list .short-row').count() === 4, 'one click back to all');
  await tab('chats');
  const om = page.locator(`[data-place-menu="${office.id}"]`);
  await om.locator('summary').click(); await om.locator('[data-hide-here]').click();
  await tab('tickets');
  must(await row('New lamps').count() === 0 && await page.locator('#b-list .short-row').count() === 3, 'a workspace hidden here has no ticket on Tickets');
  await shot('filter-4-hidden');
  must(!errors.length, 'no page error ' + errors.join(' | '));
  await browser.close();
})().catch((e) => { console.error('FAIL: ' + (e.stack || e)); process.exit(1); });
