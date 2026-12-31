// Earlier chats and tickets after a new sign-in (ORCH-4940), like a person on a local test relay; run it with run.sh
// (ONLY=history). Vera writes and reads, signs out and signs in again in the same browser and in another one: the same
// chat lines and tickets. Urs has a right on the same workspace: never Vera's own lines. Zoe has no right on it: nothing.
// Pictures before and after at 1280, 1920 and 390 go to OUT.
import { createRequire } from 'module';
const require = createRequire(process.env.PW_DIR + '/');
const { chromium } = require('playwright');
import headless from '../../../e2e/headless.cjs'; // the keychain options (ORCH-615)
import { makePerson, webSignIn, browserOf } from './signin.mjs';

const PUB = process.env.PUB, ADM = process.env.ADM, TOK = process.env.ADMIN_TOKEN, OUT = process.env.OUT;
const must = (c, m) => { if (!c) { console.error('FAIL: ' + m); process.exit(1); } else console.log('ok  ' + m); };
async function admin(method, path, body) {
  const r = await fetch(ADM + path, { method, headers: { 'X-Orch-Admin': TOK, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  if (r.status >= 300) throw new Error(`${method} ${path} ${r.status} ${await r.text()}`);
  return r.status === 204 ? null : r.json();
}
const rid = (p) => p + Array.from({ length: 16 }, () => 'abcdefghijklmnopqrstuvwxyz0123456789'[Math.floor(Math.random() * 36)]).join('');
const wsH = (ws) => ({ 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token, 'Content-Type': 'application/json' });
async function wsSend(ws, msg) {
  const m = { schema: 'orch.msg/1', id: rid('m_'), from: ws.id, created_at: new Date().toISOString().replace(/\.\d+Z$/, 'Z'), ...msg };
  const r = await fetch(PUB + '/v1/messages', { method: 'POST', headers: wsH(ws), body: JSON.stringify(m) });
  if (r.status >= 300) throw new Error('send ' + r.status + ' ' + (await r.text()));
}
// the workspace takes what it got, as orch does: only then does a person's text say Sent
async function takeInbox(ws) {
  const x = await (await fetch(PUB + '/v1/inbox', { headers: wsH(ws) })).json();
  const ids = (x.items || x).map((i) => (i.message || i).id);
  if (ids.length) await fetch(PUB + '/v1/inbox/ack', { method: 'POST', headers: wsH(ws), body: JSON.stringify({ ids }) });
}
async function workspace(name) {
  const a = await admin('POST', '/admin/api/workspaces', { name, description: 'd', tags: ['x'] });
  const ws = { id: a.id, token: a.token, name };
  await fetch(PUB + '/v1/whoami', { headers: wsH(ws) }); // online
  await admin('PUT', `/admin/api/workspaces/${ws.id}/web-app`, { on: true });
  return ws;
}
const view = (title) => ({ title, status: 'active', running: true, checklist: [{ text: 'Step 1', done: false }], done: 0, total: 1, history_tail: [], attachments: [] });
async function shots(page, name) {
  for (const [w, h] of [[1920, 1080], [390, 844], [1280, 800]]) {
    await page.setViewportSize({ width: w, height: h });
    await page.waitForTimeout(150);
    await page.screenshot({ path: `${OUT}/history-${name}-${w}.png` });
  }
}
const clean = (l) => l.map((s) => s.replace(/\s+/g, ' ').trim());
const tab = (page, k) => page.locator(`.x-filter [data-tab=${k}]`).click();
/// What the page shows: the ticket list, and the lines of the Print desk chat and of the ticket's chat.
async function shown(page, name) {
  await page.locator('body[data-state=app]').waitFor();
  await tab(page, 'tickets');
  await page.locator('#b-list').getByText('Quote Meier AG').first().waitFor({ timeout: 10000 });
  const tickets = clean(await page.locator('#b-list [data-open-ticket]').allInnerTexts());
  await page.locator('#b-list').getByText('Quote Meier AG').first().click();
  await page.locator('#b-thread .msg-row.mine').first().waitFor({ timeout: 10000 });
  await page.locator('#b-thread .msg-row', { hasText: 'Quote for Meier AG is ready.' }).waitFor({ timeout: 10000 });
  const ticketChat = clean(await page.locator('#b-thread .msg-row').allInnerTexts());
  await tab(page, 'chats');
  await page.locator('.x-chat', { hasText: 'Print desk' }).first().click();
  await page.locator('#b-thread').getByText('Good morning, the week plan is in.').waitFor({ timeout: 10000 });
  await page.locator('#b-thread .msg-row.mine', { hasText: 'I read it on the train' }).waitFor({ timeout: 10000 });
  const chat = clean(await page.locator('#b-thread .msg-row').allInnerTexts());
  await shots(page, name);
  return { tickets, ticketChat, chat };
}
// the words count, not the gaps: innerText puts a space between two columns or not, depending on the moment
const same = (a, b) => JSON.stringify(a).replace(/\s+/g, '') === JSON.stringify(b).replace(/\s+/g, '');
async function signOut(page) {
  await page.locator('details.b-me summary').click();
  await page.getByRole('button', { name: 'Sign out' }).first().click();
  await page.locator('#signout').getByRole('button', { name: 'Sign out' }).click();
  await page.getByRole('heading', { name: 'You are signed out' }).waitFor();
}
async function write(page, text) {
  await page.locator('[data-composer] [name=text]').fill(text);
  await page.locator('[data-composer]').getByRole('button', { name: 'Send' }).click();
  await page.locator('#b-thread .msg-row.mine', { hasText: text }).first().waitFor();
}

(async () => {
  const sales = await workspace('Print desk');
  const board = await workspace('Cellar room');
  const vera = await makePerson('Vera', { [sales.id]: 'member' }); // names of their own: run.sh's earlier parts added others
  const urs = await makePerson('Urs', { [sales.id]: 'member' });
  const zoe = await makePerson('Zoe', { [board.id]: 'member' });
  const browser = await headless.launch(chromium, {});
  const errors = [];
  const open = async () => {
    // an address of its own: the relay takes 20 sign-in starts per address in ten minutes, and run.sh's earlier parts use them
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, extraHTTPHeaders: { 'X-Forwarded-For': '192.0.2.40' } });
    const page = await ctx.newPage();
    page.on('pageerror', (e) => errors.push(String(e)));
    return page;
  };
  const page = await open();
  await webSignIn(page, vera);
  const first = await browserOf(vera);
  await wsSend(sales, { to: 'phones', type: 'text', body: { text: 'Good morning, the week plan is in.' } });
  await wsSend(sales, { to: 'phones', type: 'text', ticket: 't_aaaaaa', key: 'S-1', body: { text: 'Quote for Meier AG is ready.', update: { kind: 'note', title: 'Quote Meier AG' }, ticket_view: view('Quote Meier AG') } });
  await tab(page, 'tickets');
  await page.locator('#b-list').getByText('Quote Meier AG').first().click({ timeout: 20000 });
  await write(page, 'Please send the quote today.');
  await tab(page, 'chats');
  await page.locator('.x-chat', { hasText: 'Print desk' }).first().click();
  await write(page, 'Thanks, I read it on the train.');
  await takeInbox(sales);
  await page.reload();
  const before = await shown(page, 'before');
  console.log('before: ' + JSON.stringify(before));
  must(before.chat.length === 2 && before.ticketChat.length === 2 && before.tickets.length === 1, 'before: two lines in the chat, two on the ticket, one ticket');

  await signOut(page);
  must((await page.locator('#b-list').innerHTML()) === '', 'signed out: nothing is left in the page');
  // the relay counts whole seconds: the next sign-in is clearly later than every text
  await page.waitForTimeout(1500);
  await webSignIn(page, vera);
  must((await browserOf(vera)).id !== first.id, 'signed in again: a new browser for the relay');
  const after = await shown(page, 'after');
  must(same(after, before), 'the same chat lines and tickets as before the sign-out: ' + JSON.stringify(after));

  const other = await open();
  await webSignIn(other, vera);
  must(same(await shown(other, 'other-browser'), before), 'and in another browser of hers');

  const pb = await open();
  await webSignIn(pb, urs);
  await pb.locator('.x-chat', { hasText: 'Print desk' }).first().click();
  await pb.waitForTimeout(2000);
  must((await pb.getByText('I read it on the train').count()) === 0 && (await pb.getByText('Please send the quote today').count()) === 0, 'Urs, a right on Print desk too: none of Vera\'s own lines');
  const pc = await open();
  await webSignIn(pc, zoe);
  await tab(pc, 'tickets');
  await pc.waitForTimeout(2000);
  const all = await pc.locator('body').innerText();
  must(!/Print desk|Meier|week plan|on the train/.test(all), 'Zoe, no right on Print desk: nothing of it');
  await shots(pc, 'no-right');

  // the admin takes Vera's right away: gone at her next look
  await admin('PATCH', '/admin/api/people/' + vera.id, { workspaces: {} });
  await page.reload();
  await page.locator('body[data-state=app]').waitFor();
  await page.waitForTimeout(2000);
  must(!/Print desk|Meier|week plan|on the train/.test(await page.locator('body').innerText()), 'Vera without the right: nothing of it any more');
  must(errors.length === 0, 'no script errors on the page: ' + errors.join(' | '));
  await browser.close();
  console.log('all history checks passed');
})().catch((e) => { console.error('FAIL: ' + (e && e.stack || e)); process.exit(1); });
