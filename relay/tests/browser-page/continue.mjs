// One-click continue (ORCH-4249) on a local test relay: after a web-app sign-in with a code, a dashboard's relay
// sign-in shows "Continue as <name>" with the workspace and its address; one click hands back a code to the
// dashboard address (an example address: seen here, never fetched); "Use another account" shows the normal form; Settings has
// "Sign out on every browser", which ends it. At 1280 and 390. Run it with run.sh (ONLY=continue). Pictures go to OUT.
import { createRequire } from 'module';
const require = createRequire(process.env.PW_DIR + '/');
const { chromium } = require('playwright');
import headless from '../../../e2e/headless.cjs'; // the keychain options (ORCH-615)
import crypto from 'crypto';
import { makePerson, webSignIn } from './signin.mjs';
import { makeSnap } from './snap.mjs';
const PUB = process.env.PUB, TOK = process.env.ADMIN_TOKEN, ADM = process.env.ADM, OUT = process.env.OUT;
const log = (...a) => console.log(...a);
const must = (c, m) => { if (!c) { console.error('FAIL: ' + m); process.exit(1); } else log('ok  ' + m); };
async function admin(method, path, body) {
  const r = await fetch(ADM + path, { method, headers: { 'X-Orch-Admin': TOK, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  return { s: r.status, j: r.status === 204 ? null : await r.json().catch(() => null) };
}
const b64u = (b) => b.toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const DASH = 'https://studio.example.org';
async function flowUrl(ws) {
  const verifier = b64u(crypto.randomBytes(32));
  const body = { state: b64u(crypto.randomBytes(16)), nonce: b64u(crypto.randomBytes(16)), code_challenge: b64u(crypto.createHash('sha256').update(verifier).digest()), code_challenge_method: 'S256', return_to: DASH + '/signin/relay/back' };
  const r = await fetch(PUB + '/v1/signin/flows', { method: 'POST', headers: { 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token, 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json();
  if (r.status !== 201) throw new Error('flow ' + r.status + ' ' + JSON.stringify(j));
  return j.url;
}

const browser = await headless.launch(chromium, {});
const errors = [];
try {
  const a = await admin('POST', '/admin/api/workspaces', { name: 'ORCH Development', description: 'd', tags: ['x'] });
  const ws = { id: a.j.id || a.j.workspace?.id, token: a.j.token };
  must((await admin('PUT', `/admin/api/workspaces/${ws.id}/web-app`, { on: true })).s === 200, 'web app on');
  must((await admin('PUT', `/admin/api/workspaces/${ws.id}/dashboard`, { url: DASH })).s === 200, 'dashboard address set');
  const p = await makePerson('Cora Lind', { [ws.id]: 'owner' }); // a name of its own: run.sh's earlier parts added others
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await ctx.newPage();
  page.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) errors.push(m.text()); });
  page.on('pageerror', (e) => errors.push(String(e)));
  const back = [];
  // a redirect is not caught by route(): watch the request instead (the address does not exist, nothing is fetched)
  ctx.on('request', (r) => { if (r.url().startsWith(DASH + '/')) back.push(r.url()); });
  await webSignIn(page, p);

  // the dashboard sends the browser to the relay: Continue as Cora
  await page.goto(await flowUrl(ws));
  await page.getByRole('button', { name: 'Continue as Cora Lind' }).waitFor();
  await page.waitForTimeout(600); // the door card fades in
  must(await page.getByText('ORCH Development').isVisible() && await page.getByText('studio.example.org').isVisible(), 'the workspace and its address are shown large');
  await makeSnap(page, { c: 'continue' })('c'); // SNAP=<folder>: the mockup's Continue screen
  await page.screenshot({ path: `${OUT}/continue-1280.png` });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${OUT}/continue-390.png` });
  await page.setViewportSize({ width: 1280, height: 800 });
  // Use another account: the normal form
  await page.getByRole('link', { name: 'Use another account' }).click();
  await page.getByLabel('Password').waitFor();
  must(true, 'Use another account shows the name and password form');
  // one click: back to the dashboard with a code
  await page.goto(await flowUrl(ws));
  await page.getByRole('button', { name: 'Continue as Cora Lind' }).click();
  for (let i = 0; i < 50 && !back.length; i++) await page.waitForTimeout(100);
  await page.waitForURL(/^chrome-error:|studio\.example\.org/).catch(() => {});
  await page.waitForTimeout(300);
  must(back.length === 1 && /\/signin\/relay\/back\?code=sc_[^&]+&state=/.test(back[0]), 'one click hands the dashboard a code: ' + back[0].replace(/code=[^&]+/, 'code=…'));

  // Settings: Sign out on every browser ends it
  await page.goto(PUB + '/app');
  await page.getByRole('heading', { name: 'Chats' }).waitFor({ timeout: 20000 });
  await page.locator('.b-me summary').click();
  // the page draws Settings once more when they have loaded: a click before that hits a button that is gone (ORCH-5859)
  const loaded = page.waitForResponse((r) => r.url().endsWith('/v1/phone/settings') && r.request().method() === 'GET');
  await page.getByRole('button', { name: 'Settings' }).click();
  await loaded;
  await page.locator('.switch[data-set="mute_all"]:not([disabled])').waitFor();
  await page.getByRole('button', { name: 'Sign out all browsers' }).waitFor();
  // in one step: a redraw between finding the button and scrolling to it takes it off the page (ORCH-5006)
  await page.evaluate(() => [...document.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Sign out all browsers').scrollIntoView({ block: 'nearest' }));
  await page.screenshot({ path: `${OUT}/settings-signout-all-1280.png` });
  await page.getByRole('button', { name: 'Sign out all browsers' }).click();
  await page.getByRole('heading', { name: 'Sign out on every browser?' }).waitFor();
  await page.locator('[data-signout-yes]').click();
  await page.getByRole('heading', { name: 'You are signed out' }).waitFor();
  await page.goto(await flowUrl(ws));
  await page.getByLabel('Password').waitFor();
  must(!(await page.getByRole('button', { name: /Continue as/ }).count()), 'after Sign out on every browser: no Continue, the normal form');
  must(!errors.length, 'no errors on the page: ' + errors.join(' | '));
  log('continue: every check passed');
} catch (e) {
  console.error('FAIL: ' + (e && e.stack || e));
  if (errors.length) console.error('page errors: ' + errors.join(' | '));
  process.exitCode = 1;
} finally {
  await browser.close();
}
