// Your workspaces (ORCH-4249, draft B of ORCH-4247) on a local test relay with real data: /login leads to the web
// app's home, which lists every workspace the person has a right on (also where the web app is off) as tiles of
// even height: what needs them (counted from the questions the web app shows), Open dashboard in a new tab, pins,
// Offline and Address not set with the reason, and a plain link to a dashboard on its own computer. At 1280, 1920
// and 390 with the UX checks a program can see. Run it with run.sh (ONLY=places). Pictures go to OUT.
import { createRequire } from 'module';
const require = createRequire(process.env.PW_DIR + '/');
const { chromium } = require('playwright');
import headless from '../../../e2e/headless.cjs'; // the keychain options (ORCH-615)
import { makePerson, nextCode, PASSWORD } from './signin.mjs';
import { makeSnap } from './snap.mjs';
const PUB = process.env.PUB, TOK = process.env.ADMIN_TOKEN, ADM = process.env.ADM, OUT = process.env.OUT;
const log = (...a) => console.log(...a);
const must = (c, m) => { if (!c) { console.error('FAIL: ' + m); process.exit(1); } else log('ok  ' + m); };
async function admin(method, path, body) {
  const r = await fetch(ADM + path, { method, headers: { 'X-Orch-Admin': TOK, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  return { s: r.status, j: r.status === 204 ? null : await r.json().catch(() => null) };
}
const rid = (p, n = 16) => p + Array.from({ length: n }, () => 'abcdefghijklmnopqrstuvwxyz0123456789'[Math.floor(Math.random() * 36)]).join('');
const wsH = (ws, extra = {}) => ({ 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token, ...extra });
async function wsCall(ws, method, path, body, extra) {
  const r = await fetch(PUB + path, { method, headers: { ...wsH(ws, extra), 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  if (r.status >= 300) throw new Error(path + ' ' + r.status + ' ' + (await r.text()));
  return r.status === 204 ? null : r.json();
}
async function newWs(name, { webApp = false, dashboard = null, heard = true, port = null } = {}) {
  const a = await admin('POST', '/admin/api/workspaces', { name, description: 'd', tags: ['x'] });
  const ws = { id: a.j.id || a.j.workspace?.id, token: a.j.token, name };
  if (heard) await wsCall(ws, 'GET', '/v1/whoami', null, port ? { 'X-Orch-Local-Port': String(port) } : {});
  if (webApp) must((await admin('PUT', `/admin/api/workspaces/${ws.id}/web-app`, { on: true })).s === 200, name + ': web app on');
  if (dashboard) must((await admin('PUT', `/admin/api/workspaces/${ws.id}/dashboard`, { url: dashboard })).s === 200, name + ': dashboard address');
  return ws;
}
const question = (ws, n) => wsCall(ws, 'POST', '/v1/messages', { schema: 'orch.msg/1', id: rid('m_'), from: ws.id, created_at: new Date().toISOString().replace(/\.\d+Z$/, 'Z'), to: 'phones', type: 'question', ticket: 't_' + rid('', 6), key: 'ORCH-' + (100 + n), body: { question_id: 'q1', text: 'Question ' + n + '?', options: ['Yes', 'No'], recommended: 'Yes' } });

const browser = await headless.launch(chromium, {});
const errors = [];
try {
  // ---- the data: six workspaces like the draft ----
  const fern = await newWs('Fernscout', { webApp: true, dashboard: 'https://fernscout.example.org' });
  const orch = await newWs('ORCH Development', { webApp: true, dashboard: 'https://orch.example.org', port: 64381 });
  const mgmt = await newWs('Management', { webApp: true, dashboard: 'https://mgmt.example.org' });
  const demo = await newWs('Demo dashboard', { dashboard: 'https://demo.example.org' });
  const personal = await newWs('Personal', { dashboard: 'https://personal.example.org', heard: false });
  const site = await newWs('Publish site');
  const other = await newWs('Not hers', { dashboard: 'https://other.example.org' });
  await wsCall(fern, 'PUT', '/v1/me/pins', { items: [{ kind: 'app', title: 'Bookings', url: 'https://apps.example.org/a/bookings' }, { kind: 'app', title: 'Price check', url: 'https://apps.example.org/a/prices' }] });
  await wsCall(orch, 'PUT', '/v1/me/pins', { items: [{ kind: 'app', title: 'Review', url: 'https://apps.example.org/a/review' }, { kind: 'app', title: 'Merge queue and checks', url: 'https://apps.example.org/a/queue' }, { kind: 'app', title: 'Usage', url: 'https://apps.example.org/a/usage' }] });
  await wsCall(mgmt, 'PUT', '/v1/me/pins', { items: [{ kind: 'app', title: 'Servers', url: 'https://apps.example.org/a/servers' }] });
  const rights = Object.fromEntries([fern, orch, mgmt, demo, personal, site].map((w) => [w.id, 'owner']));
  const anna = await makePerson('Sev Lind', rights); // a name of its own: run.sh's earlier parts added others

  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await ctx.newPage();
  page.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) errors.push(m.text()); });
  page.on('pageerror', (e) => errors.push(String(e)));
  const uxOf = (pg) => pg.evaluate(() => {
    const seen = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && !el.closest('[hidden], dialog:not([open])'); };
    const all = (q) => [...document.querySelectorAll(q)].filter(seen);
    const small = all('button, a[href], input:not([type=hidden]):not(.sr-only), select, textarea, summary').filter((el) => { const r = (el.matches('input[type=checkbox], input[type=radio]') && el.closest('label') || el).getBoundingClientRect(); return (r.width < 24 || r.height < 24) && !el.closest('p a'); }).map((el) => (el.getAttribute('aria-label') || el.textContent || el.className).trim().slice(0, 30));
    // tiles of one row have the same height
    const rows = {}; all('.x-start-grid > .x-start').forEach((c) => { const r = c.getBoundingClientRect(); (rows[Math.round(r.top)] ||= []).push(Math.round(r.height)); });
    const uneven = Object.values(rows).filter((hs) => Math.max(...hs) - Math.min(...hs) > 1).length;
    return { sideways: document.documentElement.scrollWidth > innerWidth + 1, primaries: all('.btn.primary').map((b) => b.textContent.trim()), small, h1: all('h1').length, uneven };
  });
  // SNAP=<folder>: Your workspaces is the Start screen of the mockup (snap.mjs)
  const snap = makeSnap(page, { 'workspaces-1280': 'start', 'hidden-1280': 'start-hidden' });
  const shot = async (name) => {
    await page.waitForTimeout(300);
    await snap(name);
    await page.screenshot({ path: `${OUT}/${name}.png`, fullPage: true });
    const u = await uxOf(page);
    must(!u.sideways && u.primaries.length <= 1 && !u.small.length && u.h1 === 1 && !u.uneven, `UX ${name}: no sideways scroll, ${u.primaries.length} filled button, small targets: ${u.small.join(' | ') || 'none'}, h1 ${u.h1}, uneven rows ${u.uneven}`);
  };

  // ---- /login: sign in, land on Your workspaces ----
  await page.goto(PUB + '/login');
  must(page.url() === PUB + '/app', '/login leads to the web app (the #start mark is taken out of the address)');
  await page.getByRole('heading', { name: 'Sign in' }).waitFor();
  await shot('login-1280');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.waitForURL(/\/signin\/sf_/);
  await page.getByLabel('Name').fill(anna.name);
  await page.getByLabel('Password').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.getByLabel('Code from your authenticator app').fill(nextCode(anna));
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.waitForURL(PUB + '/app');
  await page.getByRole('heading', { name: 'Your workspaces' }).waitFor({ timeout: 20000 });
  must(true, 'after the sign-in the home is Your workspaces');

  // questions arrive: 7 for Fernscout, 3 for ORCH Development
  for (let i = 0; i < 7; i++) await question(fern, i);
  for (let i = 7; i < 10; i++) await question(orch, i);
  await page.reload();
  await page.getByRole('heading', { name: 'Your workspaces' }).waitFor({ timeout: 20000 });
  await page.getByText('10 things need you in 2 workspaces.').waitFor({ timeout: 20000 });
  const names = await page.locator('.x-start-grid > .x-start').evaluateAll((cs) => cs.map((c) => c.getAttribute('aria-label')));
  must(JSON.stringify(names) === JSON.stringify(['Demo dashboard', 'Fernscout', 'Management', 'ORCH Development', 'Personal', 'Publish site']), 'every right, by name, also where the web app is off; never another\'s: ' + names.join(', '));
  const card = (n) => page.locator(`.x-start[aria-label="${n}"]`);
  must(await card('Fernscout').getByText('7 need you').isVisible(), 'Fernscout: 7 need you');
  must(await card('Management').getByText('Nothing waiting').isVisible(), 'Management: Nothing waiting');
  must(await card('Personal').getByText('Offline').isVisible() && await card('Personal').getByText('Not heard from yet').isVisible(), 'Personal: Offline, with the reason');
  must(await card('Publish site').getByText('Address not set').isVisible() && await card('Publish site').getByText('Your relay admin can set it').isVisible(), 'Publish site: Address not set, who can set it');
  must(!(await card('Personal').locator('a').count()) && !(await card('Publish site').locator('a').count()), 'offline and address-less tiles have no link');
  const open = card('Fernscout').getByRole('link', { name: 'Open dashboard' });
  must((await open.getAttribute('href')) === 'https://fernscout.example.org' && (await open.getAttribute('target')) === '_blank' && /noopener/.test(await open.getAttribute('rel')), 'Open dashboard opens its address in a new tab, alone');
  must((await card('ORCH Development').getByRole('link', { name: 'Open on its own computer' }).getAttribute('href')) === 'http://127.0.0.1:64381/', 'the dashboard on its own computer: a plain link to 127.0.0.1');
  must(!(await card('Fernscout').getByRole('link', { name: 'Open on its own computer' }).count()), 'no local link without a port');
  must((await card('ORCH Development').locator('a.x-tile').count()) === 3, 'pins as tiles');
  await shot('workspaces-1280');
  await page.setViewportSize({ width: 1920, height: 1080 });
  await shot('workspaces-1920');
  await page.setViewportSize({ width: 390, height: 844 });
  await shot('workspaces-390');

  // ---- Hide and Show (ORCH-4525) ----
  await page.setViewportSize({ width: 1280, height: 800 });
  const fold = page.locator('[data-places-hidden]');
  const cards = () => page.locator('.x-start-grid > .x-start').evaluateAll((cs) => cs.map((c) => c.getAttribute('aria-label')).join(', '));
  must(!(await fold.count()), 'nothing hidden: no Hidden');
  const hide = async (n) => { await card(n).locator('summary').click(); await shot('hide-menu-' + n.split(' ')[0].toLowerCase()); await card(n).getByRole('button', { name: 'Hide' }).click(); };
  await card('Personal').locator('summary').click();
  await page.keyboard.press('Escape');
  must(!(await page.locator('[data-place-menu][open]').count()), 'Escape closes the menu');
  await card('Personal').locator('summary').click();
  await question(orch, 10); // something new arrives: the list is drawn again, the menu stays open
  await page.getByText('11 things need you in 2 workspaces.').waitFor({ timeout: 20000 });
  must(await card('Personal').getByRole('button', { name: 'Hide' }).isVisible(), 'the menu stays open when something new arrives');
  await page.getByRole('heading', { name: 'Your workspaces' }).click();
  must(!(await page.locator('[data-place-menu][open]').count()), 'a click elsewhere closes the menu');
  await hide('Publish site');
  await fold.getByText('Hidden (1)').waitFor();
  await page.getByText('Publish site is hidden. You find it under Hidden.').waitFor();
  await hide('Fernscout');
  await fold.getByText('Hidden (2)').waitFor();
  await page.getByText('Fernscout is hidden. You find it under Hidden.').waitFor();
  must((await cards()) === 'Demo dashboard, Management, ORCH Development, Personal', 'the hidden ones left the tiles');
  must(await page.getByText('11 things need you in 2 workspaces.').isVisible(), 'what waits in a hidden workspace still counts');
  await page.reload();
  await fold.getByText('Hidden (2)').waitFor({ timeout: 20000 });
  must((await cards()) === 'Demo dashboard, Management, ORCH Development, Personal', 'still hidden after a reload: the relay keeps it');
  must(!(await fold.getByText('Fernscout').isVisible()), 'Hidden starts closed');
  await fold.locator('summary').click();
  must(await fold.getByText('7 need you').isVisible() && (await fold.getByRole('link', { name: 'Open dashboard of Fernscout' }).getAttribute('href')) === 'https://fernscout.example.org', 'a hidden workspace says what waits and still opens');
  await page.locator('.toast').waitFor({ state: 'detached' });
  await shot('hidden-1280');
  await page.setViewportSize({ width: 1920, height: 1080 });
  await shot('hidden-1920');
  await page.setViewportSize({ width: 390, height: 844 });
  await shot('hidden-390');
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.route('**/app/places/hidden', (r) => r.fulfill({ status: 500, json: { error: 'x' } }), { times: 1 });
  await fold.getByRole('button', { name: 'Show Fernscout' }).click();
  await page.getByText('The change was not saved. Try again.').waitFor();
  must(await fold.getByText('Hidden (2)').isVisible(), 'a Show the relay did not take goes back');
  await fold.getByRole('button', { name: 'Show Fernscout' }).click();
  await fold.getByText('Hidden (1)').waitFor();
  await fold.getByRole('button', { name: 'Show Publish site' }).click();
  await fold.waitFor({ state: 'detached' });
  must(await card('Fernscout').isVisible() && await card('Publish site').isVisible(), 'Show brings them back');
  must(!errors.length, 'no errors on the page: ' + errors.join(' | '));
  log('places: every check passed');
} catch (e) {
  console.error('FAIL: ' + (e && e.stack || e));
  if (errors.length) console.error('page errors: ' + errors.join(' | '));
  process.exitCode = 1;
} finally {
  await browser.close();
}
