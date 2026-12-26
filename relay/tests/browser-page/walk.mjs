// The web app's release walk (ORCH-4144, plan step 5 of ORCH-4137): three people use it like a person would, on a
// local test relay, each on another kind of device. Lena on an Android phone (Chrome's Pixel 7: touch, 412 wide),
// Tom on a desktop (Chrome on Windows, 1920 and 1280), Lena again on a shared computer. What does not work is written
// down as a finding and the walk goes on; findings.json and a picture per step go to OUT. Exit 1 = findings.
// Run it with run.sh (ONLY=walk).
import { createRequire } from 'module';
import fs from 'fs';
const require = createRequire(process.env.PW_DIR + '/');
const { chromium, devices } = require('playwright');
import headless from '../../../e2e/headless.cjs'; // the keychain options (ORCH-615)
import { makePerson, webSignIn, browserOf } from './signin.mjs';

const PUB = process.env.PUB, ADM = process.env.ADM, TOK = process.env.ADMIN_TOKEN, OUT = process.env.OUT;
const findings = [];
let who = '';
const check = (c, m) => { if (c) console.log('ok  ' + who + ': ' + m); else { console.error('FINDING ' + who + ': ' + m); findings.push({ who, what: m }); } return !!c; };
let cur = null; // the page of the person walking now: a step that stops leaves its picture
async function step(name, fn) {
  try { await fn(); } catch (e) {
    check(false, name + ' stopped: ' + String(e && e.message || e).split('\n')[0]);
    if (cur) await cur.screenshot({ path: `${OUT}/walk-stopped-${name.replace(/\W+/g, '-')}.png` }).catch(() => {});
  }
}
async function admin(method, path, body) {
  const r = await fetch(ADM + path, { method, headers: { 'X-Orch-Admin': TOK, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  return { s: r.status, j: r.status === 204 ? null : await r.json() };
}
const rid = (p) => p + Array.from({ length: 16 }, () => 'abcdefghijklmnopqrstuvwxyz0123456789'[Math.floor(Math.random() * 36)]).join('');
const wsH = (ws) => ({ 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token, 'Content-Type': 'application/json' });
async function wsSend(ws, msg) {
  const m = { schema: 'orch.msg/1', id: rid('m_'), from: ws.id, created_at: new Date().toISOString().replace(/\.\d+Z$/, 'Z'), ...msg };
  const r = await fetch(PUB + '/v1/messages', { method: 'POST', headers: wsH(ws), body: JSON.stringify(m) });
  if (r.status >= 300) throw new Error('send ' + r.status + ' ' + (await r.text()));
}
// the workspace reads its inbox and takes what it read, as orch does: only then does the person's text say Sent
async function inboxOf(ws) {
  const x = await (await fetch(PUB + '/v1/inbox', { headers: wsH(ws) })).json();
  const ms = (x.items || x).map((i) => i.message || i);
  ws.seen = [...(ws.seen || []), ...ms.filter((m) => !(ws.seen || []).some((s) => s.id === m.id))];
  if (ms.length) await fetch(PUB + '/v1/inbox/ack', { method: 'POST', headers: wsH(ws), body: JSON.stringify({ ids: ms.map((m) => m.id) }) });
  return ws.seen;
}
async function workspace(name) {
  const a = await admin('POST', '/admin/api/workspaces', { name, description: 'd', tags: ['x'] });
  const ws = { id: a.j.id || a.j.workspace?.id, token: a.j.token, name };
  await fetch(PUB + '/v1/whoami', { headers: wsH(ws) }); // online
  return ws;
}
const view = (title) => ({ title, status: 'active', running: true, checklist: [{ text: 'Order the plants', done: true }, { text: 'Write the price list', done: false }], done: 1, total: 2, history_tail: [], attachments: [] });
const waitFor = async (fn, ms = 15000) => { const end = Date.now() + ms; while (Date.now() < end) { const v = await fn(); if (v) return v; await new Promise((r) => setTimeout(r, 250)); } return null; };
const fits = (page) => page.evaluate(() => document.scrollingElement.scrollWidth <= innerWidth + 1);
const shot = (page, name) => page.screenshot({ path: `${OUT}/walk-${name}.png` });

const garden = await workspace('Garden shop');
const accounts = await workspace('Accounts');
must200(await admin('PUT', `/admin/api/workspaces/${garden.id}/web-app`, { on: true }));
function must200(r) { if (r.s >= 300) throw new Error('admin ' + r.s); }
const lena = await makePerson('Lena', { [garden.id]: 'member', [accounts.id]: 'member' });
const tom = await makePerson('Tom', { [garden.id]: 'owner' });
const browser = await headless.launch(chromium, {});
const errors = [];

// ---- Lena on an Android phone ----
who = 'Android phone';
const phone = await browser.newContext({ ...devices['Pixel 7'] });
const pp = await phone.newPage();
cur = pp;
pp.on('pageerror', (e) => errors.push(who + ': ' + e));
await step('sign-in', async () => {
  await pp.goto(PUB + '/app');
  await pp.getByRole('heading', { name: 'Sign in' }).waitFor();
  check(await fits(pp), 'the sign-in fits the phone (no sideways scroll)');
  await shot(pp, 'android-signin');
  await webSignIn(pp, lena);
  check(true, 'signed in with name, password and authenticator code by touch');
  const dev = await browserOf(lena);
  check(dev && /Android/.test(dev.name), 'the admin sees her phone browser by a plain name: ' + (dev && dev.name));
});
await step('only her workspaces', async () => {
  await wsSend(garden, { to: 'phones', type: 'text', ticket: 't_garden', key: 'GS-4', body: { text: 'The spring price list is half done.', update: { kind: 'note', title: 'Spring price list' }, ticket_view: view('Spring price list') } });
  await wsSend(accounts, { to: 'phones', type: 'text', ticket: 't_accounts', key: 'AC-1', body: { text: 'Invoices checked.', update: { kind: 'note', title: 'Invoices' }, ticket_view: view('Invoices') } });
  await pp.locator('.x-chat', { hasText: 'Garden shop' }).first().waitFor({ timeout: 20000 });
  check((await pp.locator('.x-chat', { hasText: 'Accounts' }).count()) === 0, 'Accounts (Web app off) does not show');
  check(await pp.locator('#tabbar').isVisible(), 'the bottom bar shows on the phone');
  check(await fits(pp), 'Chats fits the phone');
  await shot(pp, 'android-chats');
});
await step('answer from Needs you', async () => {
  await wsSend(garden, { to: 'phones', type: 'question', ticket: 't_garden', key: 'GS-4', body: { question_id: 'q1', text: 'Put roses on the price list?', options: ['Yes', 'No'], recommended: 'Yes' } });
  const badge = await waitFor(async () => (await pp.locator('#tabbar [data-tab=needs]').innerText()).includes('1'));
  check(badge, 'Needs you shows 1 on the bottom bar');
  await pp.locator('#tabbar [data-tab=needs]').tap();
  await pp.getByText('Put roses on the price list?').first().waitFor();
  check(await fits(pp), 'Needs you fits the phone');
  await shot(pp, 'android-needs');
  await pp.getByRole('button', { name: 'Yes' }).first().tap();
  const ans = await waitFor(async () => (await inboxOf(garden)).find((m) => m.type === 'answer'));
  check(ans && ans.body && /Yes/.test(JSON.stringify(ans.body)), 'Garden shop got her answer Yes');
});
await step('write and read', async () => {
  await pp.locator('#tabbar [data-tab=chats]').tap();
  await pp.locator('.x-chat', { hasText: 'Garden shop' }).first().tap();
  const box = pp.locator('[data-composer] [name=text]');
  await box.tap();
  await box.fill('Add tulips too, please.');
  await pp.getByRole('button', { name: 'Send' }).tap();
  const got = await waitFor(async () => (await inboxOf(garden)).find((m) => m.type === 'text' && m.body?.text === 'Add tulips too, please.'));
  check(got, 'Garden shop got her text');
  await wsSend(garden, { to: 'phones', type: 'text', body: { text: 'Tulips are on the list now.' } });
  check(await waitFor(async () => (await pp.getByText('Tulips are on the list now.').count()) > 0, 20000), 'the helper\'s reply shows without reloading');
  check(await fits(pp), 'the chat fits the phone');
  const mine = pp.locator('.msg-row.mine', { hasText: 'Add tulips too, please.' }).first();
  const settled = await waitFor(async () => /Delivered/.test(await mine.innerText()), 10000);
  check(settled, 'her text says Delivered once the workspace took it: ' + (await mine.innerText()).replace(/\s+/g, ' '));
  await shot(pp, 'android-chat');
  await pp.locator('[data-back]').first().tap();
  check(await pp.locator('#tabbar').isVisible(), 'Back returns to the list with the bottom bar');
});
await step('admin turns a workspace on and off', async () => {
  must200(await admin('PUT', `/admin/api/workspaces/${accounts.id}/web-app`, { on: true }));
  await wsSend(accounts, { to: 'phones', type: 'text', ticket: 't_accounts', key: 'AC-1', body: { text: 'Two invoices are late.', update: { kind: 'note', title: 'Invoices' }, ticket_view: view('Invoices') } });
  await pp.reload();
  check(await waitFor(async () => (await pp.locator('.x-chat', { hasText: 'Accounts' }).count()) > 0, 20000), 'Accounts shows once the admin turned Web app on');
  must200(await admin('PUT', `/admin/api/workspaces/${accounts.id}/web-app`, { on: false }));
  await pp.reload();
  await pp.locator('.x-chat', { hasText: 'Garden shop' }).first().waitFor({ timeout: 20000 });
  check((await pp.locator('.x-chat', { hasText: 'Accounts' }).count()) === 0, 'Accounts is gone once the admin turned it off');
});
await step('settings and sign-out', async () => {
  await pp.locator('#tabbar [data-tab=settings]').tap();
  await pp.getByRole('heading', { name: 'Settings' }).waitFor();
  check(await fits(pp), 'Settings fits the phone');
  await shot(pp, 'android-settings');
  await pp.locator('#b-thread [data-signout]').tap();
  await pp.locator('#signout [data-signout-yes]').tap();
  await pp.getByRole('heading', { name: 'You are signed out' }).waitFor();
  check((await browserOf(lena, { timeout: 0 })) === undefined, 'signed out: the relay has no browser of hers left');
});
await phone.close();

// ---- Tom on a desktop ----
who = 'Desktop';
const desk = await browser.newContext({ viewport: { width: 1920, height: 1080 }, userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36' });
const dp = await desk.newPage();
cur = dp;
dp.on('pageerror', (e) => errors.push(who + ': ' + e));
await step('sign-in and list', async () => {
  await webSignIn(dp, tom);
  await wsSend(garden, { to: 'phones', type: 'text', ticket: 't_garden', key: 'GS-4', body: { text: 'Price list ready for a look.', update: { kind: 'note', title: 'Spring price list' }, ticket_view: view('Spring price list') } });
  await dp.locator('.x-chat', { hasText: 'Garden shop' }).first().waitFor({ timeout: 20000 });
  check(await dp.locator('.b-list').isVisible() && await dp.locator('.b-thread').isVisible(), 'list and chat side by side at 1920');
  await shot(dp, 'desktop-1920');
});
await step('a ticket with its steps', async () => {
  await dp.locator('.x-filter [data-tab=tickets]').click();
  await dp.getByText('Spring price list').first().click();
  await dp.getByText('Write the price list').first().waitFor();
  check(true, 'the ticket shows its steps');
  await dp.setViewportSize({ width: 1280, height: 800 });
  check(await fits(dp), 'the ticket fits at 1280');
  await shot(dp, 'desktop-ticket-1280');
});
await step('Always right after the sign-in', async () => {
  await wsSend(garden, { to: 'phones', type: 'question', ticket: 't_garden', key: 'GS-4', body: { question_id: 'q2', text: 'May the helper post the price list on the website?', options: ['Allow once', 'Always', 'No'], recommended: 'Allow once' } });
  await dp.getByRole('button', { name: 'Always' }).first().waitFor({ timeout: 20000 });
  await dp.getByRole('button', { name: 'Always' }).first().click();
  // the sign-in's own code is fresh for 10 minutes: no second code needed now
  const ans = await waitFor(async () => (await inboxOf(garden)).find((m) => m.type === 'answer' && /Always/.test(JSON.stringify(m.body))));
  check(ans, 'Always went through with the fresh sign-in code, no second code asked');
  check((await dp.getByRole('heading', { name: 'Type a fresh code' }).count()) === 0, 'no code dialog within 10 minutes of the sign-in');
});
await step('the admin ends the desktop session', async () => {
  const dev = await browserOf(tom);
  must200(await admin('POST', `/admin/api/browsers/${dev.id}/signout`));
  await dp.reload();
  check(await waitFor(async () => (await dp.getByRole('heading', { name: 'Sign in' }).count()) > 0, 20000), 'after the admin\'s sign-out the desktop shows the sign-in');
});
await desk.close();

// ---- Lena on a shared computer ----
who = 'Shared computer';
const shared = await browser.newContext({ viewport: { width: 1280, height: 800 } });
const sp = await shared.newPage();
cur = sp;
sp.on('pageerror', (e) => errors.push(who + ': ' + e));
await step('sign-in as shared', async () => {
  await webSignIn(sp, lena, { shared: true });
  const sc = (await shared.cookies()).find((c) => c.name === '__Host-orch_app');
  check(sc && sc.expires === -1, 'the session ends with the browser');
  await wsSend(garden, { to: 'phones', type: 'text', ticket: 't_garden', key: 'GS-4', body: { text: 'Roses and tulips are on the list.', update: { kind: 'note', title: 'Spring price list' }, ticket_view: view('Spring price list') } });
  await sp.locator('.x-chat', { hasText: 'Garden shop' }).first().waitFor({ timeout: 20000 });
  check((await sp.locator('#me-line').textContent()).includes('shared computer'), 'the menu says shared computer');
  await sp.locator('.x-chat', { hasText: 'Garden shop' }).first().click();
  await sp.locator('[data-composer] [name=text]').fill('Looks good, thanks.');
  await sp.getByRole('button', { name: 'Send' }).click();
  check(await waitFor(async () => (await inboxOf(garden)).find((m) => m.type === 'text' && m.body?.text === 'Looks good, thanks.')), 'Garden shop got her text');
  await shot(sp, 'shared-chat');
});
await step('nothing kept', async () => {
  await sp.waitForTimeout(1500);
  const kept = await sp.evaluate(async () => ({
    dbs: (await indexedDB.databases()).map((d) => d.name).filter(Boolean),
    caches: await caches.keys(),
    local: Object.keys(localStorage).filter((k) => /orch/.test(k)),
  }));
  check(kept.caches.length === 0, 'no cached app files on the shared computer: ' + JSON.stringify(kept.caches));
  check(kept.local.length === 0, 'nothing of orch in this browser\'s local storage: ' + JSON.stringify(kept.local));
  // the browser key and the push store live in memory only; an empty store opened by the page counts as nothing
  const withData = await sp.evaluate(async (names) => {
    const out = [];
    for (const n of names) {
      const db = await new Promise((ok) => { const r = indexedDB.open(n); r.onsuccess = () => ok(r.result); r.onerror = () => ok(null); });
      if (!db) continue;
      for (const s of db.objectStoreNames) { const c = await new Promise((ok) => { const g = db.transaction(s).objectStore(s).count(); g.onsuccess = () => ok(g.result); g.onerror = () => ok(0); }); if (c) out.push(n + '/' + s + ':' + c); }
      db.close();
    }
    return out;
  }, kept.dbs);
  check(withData.length === 0, 'no stored messages, files or key on the shared computer: ' + JSON.stringify(withData));
  await sp.locator('details.b-me summary').click();
  await sp.getByRole('button', { name: 'Sign out' }).first().click();
  await sp.locator('#signout').getByRole('button', { name: 'Sign out' }).click();
  await sp.getByRole('heading', { name: 'You are signed out' }).waitFor();
  await sp.goBack().catch(() => {});
  await sp.waitForLoadState();
  await sp.waitForTimeout(1000);
  check((await sp.getByText('Looks good, thanks.').count()) === 0, 'Back after sign-out shows none of her texts');
  await sp.goto(PUB + '/app');
  check(await waitFor(async () => (await sp.getByRole('heading', { name: 'Sign in' }).count()) > 0, 15000), 'opening the app again asks for the sign-in');
});
await shared.close();
await browser.close();

who = 'All';
check(errors.length === 0, 'no script errors on any page: ' + errors.join(' | '));
fs.writeFileSync(`${OUT}/findings.json`, JSON.stringify({ walk: 'web app', findings }, null, 1) + '\n');
console.log(findings.length ? `walk: ${findings.length} finding(s), see findings.json` : 'walk: no findings');
process.exit(findings.length ? 1 : 0);
