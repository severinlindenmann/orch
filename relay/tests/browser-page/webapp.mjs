// The web app's sign-in and Web app switch (ORCH-4140), clicked through like a person on a local test relay: run it
// with run.sh next to it. A person with a relay account signs in at /app and sees only the workspaces with the Web
// app on and a right; the admin's switch, the workspace's own off, a fresh code for Always, sign-out by the person
// and by the admin. Pictures of each screen at 1280, 1920 and 390 go to OUT.
import { createRequire } from 'module';
const require = createRequire(process.env.PW_DIR + '/');
const { chromium } = require('playwright');
import headless from '../../../e2e/headless.cjs'; // the keychain options (ORCH-615)
import { makePerson, webSignIn, browserOf, nextCode } from './signin.mjs';

const PUB = process.env.PUB, ADM = process.env.ADM, TOK = process.env.ADMIN_TOKEN, OUT = process.env.OUT;
const log = (...a) => console.log(...a);
const must = (c, m) => { if (!c) { console.error('FAIL: ' + m); process.exit(1); } else log('ok  ' + m); };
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
const wsCall = async (ws, method, path, body) => (await fetch(PUB + path, { method, headers: wsH(ws), body: body ? JSON.stringify(body) : undefined })).json();
const inboxOf = async (ws) => { const x = await wsCall(ws, 'GET', '/v1/inbox'); return (x.items || x).map((i) => i.message || i); };
async function workspace(name) {
  const a = await admin('POST', '/admin/api/workspaces', { name, description: 'd', tags: ['x'] });
  const ws = { id: a.j.id || a.j.workspace?.id, token: a.j.token, name };
  await wsCall(ws, 'GET', '/v1/whoami'); // online
  return ws;
}
const view = (title) => ({ title, status: 'active', running: true, checklist: [{ text: 'Step 1', done: false }], done: 0, total: 1, history_tail: [], attachments: [] });
async function shots(page, name) {
  for (const [w, h] of [[1280, 800], [1920, 1080], [390, 844]]) {
    await page.setViewportSize({ width: w, height: h });
    await page.waitForTimeout(150);
    await page.screenshot({ path: `${OUT}/${name}-${w}.png` });
  }
  await page.setViewportSize({ width: 1280, height: 800 });
}

const tickets = async (pg) => { await pg.locator('body[data-state=app]').waitFor(); await pg.locator('.x-filter [data-tab=tickets]').click(); };
(async () => {
  const sales = await workspace('Sales desk');
  const lab = await workspace('Lab notes');
  const hidden = await workspace('Board room'); // Web app on, but Anna has no right on it
  const anna = await makePerson('Anna', { [sales.id]: 'member', [lab.id]: 'member' });
  must((await admin('PUT', `/admin/api/workspaces/${sales.id}/web-app`, { on: true })).s === 200, 'admin turned the web app on for Sales desk');
  must((await admin('PUT', `/admin/api/workspaces/${hidden.id}/web-app`, { on: true })).s === 200, 'and for Board room');

  const browser = await headless.launch(chromium, {});
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36' });
  const page = await ctx.newPage();
  // the page's 10 s timer can be held (window.__noPoll) to see what the live stream alone brings (ORCH-4939)
  await page.addInitScript(() => { const every = window.setInterval.bind(window); window.setInterval = (f, ms, ...a) => every(ms === 10000 ? () => { if (!window.__noPoll) f(); } : f, ms, ...a); });
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  // an old invitation link says browser links are over and offers the sign-in
  await page.goto(PUB + '/app#code=pc_abcdefabcdefabcdef');
  await page.getByRole('heading', { name: 'Browser links are no longer used' }).waitFor();
  must(!page.url().includes('code='), 'an old invitation link: the code left the address bar, the page says links are over');
  await page.goto(PUB + '/app');
  await page.getByRole('heading', { name: 'Sign in' }).waitFor();
  await shots(page, 'webapp-signin');
  await webSignIn(page, anna);
  must(true, 'Anna signed in at /app with her name, password and authenticator code');
  const cookies = await ctx.cookies();
  const sc = cookies.find((c) => c.name === '__Host-orch_app');
  must(sc && sc.httpOnly && sc.secure && sc.sameSite === 'Strict' && sc.path === '/', 'the session is an HttpOnly, Secure, SameSite=Strict __Host- cookie');
  must(!(await page.evaluate(() => JSON.stringify(localStorage))).includes('token'), 'no token in localStorage');
  // what the workspaces send from now on (her first browser: it sees what comes after she signed in)
  await wsSend(sales, { to: 'phones', type: 'text', ticket: 't_aaaaaa', key: 'S-1', body: { text: 'Quote for Meier AG is ready.', update: { kind: 'note', title: 'Quote Meier AG' }, ticket_view: view('Quote Meier AG') } });
  await wsSend(lab, { to: 'phones', type: 'text', ticket: 't_bbbbbb', key: 'L-1', body: { text: 'Lab text', update: { kind: 'note', title: 'Lab plan' }, ticket_view: view('Lab plan') } });
  await wsSend(hidden, { to: 'phones', type: 'text', ticket: 't_cccccc', key: 'B-1', body: { text: 'Board text', update: { kind: 'note', title: 'Board plan' }, ticket_view: view('Board plan') } });
  await tickets(page);
  await page.getByText('Quote Meier AG').first().waitFor({ timeout: 20000 });
  must((await page.getByText('Lab plan').count()) === 0 && (await page.getByText('Board plan').count()) === 0, 'she sees Sales desk only (Lab notes: switch off; Board room: no right)');
  await shots(page, 'webapp-list');
  const dev = await browserOf(anna);
  must(dev && dev.name === 'Chrome on Windows', 'the admin sees her browser on People: ' + JSON.stringify(dev));

  // she writes to Sales desk: the write carries her browser's key proof and arrives from her browser
  await page.getByText('Quote Meier AG').first().click();
  await page.getByLabel('Write about this ticket').fill('Please send it today.');
  await page.getByRole('button', { name: 'Send' }).click();
  await page.locator('.msg-row.mine .thread-line-text', { hasText: 'Please send it today.' }).first().waitFor();
  let got; // the line shows at once, the relay has it a moment later
  for (let i = 0; i < 40 && !got; i++) { got = (await inboxOf(sales)).find((m) => m.type === 'text' && m.body?.text === 'Please send it today.'); if (!got) await page.waitForTimeout(100); }
  must(got && got.from === dev.id, 'Sales desk got her text from her browser');

  // ORCH-4939 at phone width: the box's hint is readable in full, a text on its way has one mark (the clock)
  await page.setViewportSize({ width: 390, height: 844 });
  // asked again until it fits: the page draws itself again when the width changes, and a box just replaced has no width
  const hintFits = () => page.waitForFunction(() => {
    const el = document.querySelector('[data-composer] [name=text]');
    if (!el) return false;
    const cs = getComputedStyle(el), g = document.createElement('canvas').getContext('2d');
    g.font = cs.font;
    return g.measureText(el.placeholder).width <= el.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  }, null, { timeout: 5000 }).then(() => true, () => false);
  must(await hintFits(), 'the hint of the ticket box is readable in full at 390');
  await page.screenshot({ path: `${OUT}/webapp-ticket-box-390.png` });
  await page.setViewportSize({ width: 1280, height: 800 });
  // a helper's text and question in the old format show within 2 seconds while the page says Live
  await page.locator('#b-conn[data-conn=live]').waitFor();
  await page.evaluate(() => { window.__noPoll = true; }); // only the live stream may bring them, never the 10 s timer
  const within2s = async (what, send, ...locs) => {
    const from = Date.now();
    await send();
    const ok = (await Promise.all(locs.map((l) => l.first().waitFor({ timeout: 2000 }).then(() => true, () => false)))).every(Boolean);
    must(ok && (await page.locator('#b-conn').getAttribute('data-conn')) === 'live', `${what} within 2 s while Live (${Date.now() - from} ms)`);
  };
  await page.locator('.x-filter [data-tab=chats]').click();
  await within2s('an old-format text shows in the Chats list', () => wsSend(sales, { to: 'phones', type: 'text', body: { text: 'The printer is back.' } }), page.locator('#b-list').getByText('The printer is back.'));
  await page.locator('#b-list').getByText('Sales desk').first().click();
  const chat = page.getByRole('log', { name: 'Chat with Sales desk' });
  await chat.waitFor();
  await within2s('an old-format text shows in the open chat', () => wsSend(sales, { to: 'phones', type: 'text', body: { text: 'Toner is here too.' } }), chat.getByText('Toner is here too.'));
  await within2s('an old-format question shows in the open chat and in the Chats list', () => wsSend(sales, { to: 'phones', type: 'question', ticket: 't_dddddd', key: 'S-2', body: { question_id: 'q0', text: 'Order more paper?', options: ['Order', 'Wait'], recommended: 'Order' } }), chat.getByText('Order more paper?'), page.locator('#b-list').getByText('Order more paper?'));
  // her own text waits with the clock and no dot until the relay has it, then it is Sent, never "Waiting" (ORCH-5784)
  let let_go; const held = new Promise((ok) => { let_go = ok; });
  await page.route('**/v1/phone/send', async (r) => { await held; await r.continue().catch(() => {}); });
  await page.getByLabel('Write a message').fill('Thank you.');
  await page.getByRole('button', { name: 'Send' }).click();
  const waits = chat.locator('.msg-state.x-wait').first();
  await waits.waitFor();
  must((await waits.locator('svg').count()) === 1 && (await waits.evaluate((el) => getComputedStyle(el, '::before').display)) === 'none', 'Waiting to send shows one mark');
  await page.setViewportSize({ width: 390, height: 844 });
  must(await hintFits(), 'the hint of the chat box is readable in full at 390');
  await page.waitForTimeout(150);
  await page.screenshot({ path: `${OUT}/webapp-waiting-390.png` });
  let_go();
  await chat.locator('.msg-state.saved', { hasText: 'Sent' }).first().waitFor();
  must((await chat.locator('.msg-state.x-wait').count()) === 0, 'a text the relay has says Sent, not Waiting to send');
  await page.screenshot({ path: `${OUT}/webapp-sent-390.png` });
  await page.unroute('**/v1/phone/send');
  // General chat (ORCH-6216): the text stays in this chat (no new ticket); "Got it" and "working" are marks, not lines
  must((await chat.page().locator('#b-thread h1').textContent()) === 'General chat', 'the chat is called General chat');
  const mine = (await inboxOf(sales)).find((m) => m.body && m.body.text === 'Thank you.');
  must(mine && mine.body.general === true && !mine.ticket, 'a text there is a General text');
  for (const kind of ['ack', 'working']) await wsSend(sales, { to: 'phones', type: 'text', reply_to: mine.id, body: { text: 'mark ' + kind, general: true, update: { kind } } });
  await chat.locator('.msg-state', { hasText: 'Read' }).first().waitFor({ timeout: 20000 });
  must((await chat.getByText(/mark (ack|working)/).count()) === 0, 'a helper read it: the text says Read, and the marks are no lines');
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.evaluate(() => { window.__noPoll = false; });
  await tickets(page);
  await page.getByText('Quote Meier AG').first().click();

  // a plain answer needs no code; Always asks for a fresh one first
  await wsSend(sales, { to: 'phones', type: 'question', ticket: 't_aaaaaa', key: 'S-1', body: { question_id: 'q1', text: 'Add the 5% discount?', options: ['Yes', 'No'], recommended: 'Yes' } });
  await page.getByRole('button', { name: 'Yes' }).first().waitFor({ timeout: 20000 });
  await page.getByRole('button', { name: 'Yes' }).first().click();
  await page.getByText('Answered from this browser').first().waitFor();
  must(true, 'a plain answer went without a code');
  // the sign-in's code is no longer fresh after 10 minutes: age it on the relay side through a new sign-in is too slow,
  // so ask for the code right away with a permission question (Always)
  await wsSend(sales, { to: 'phones', type: 'question', ticket: 't_aaaaaa', key: 'S-1', body: { question_id: 'q2', text: 'May the helper send mails for this ticket?', options: ['Allow once', 'Always', 'No'], recommended: 'Allow once' } });
  await page.getByRole('button', { name: 'Always' }).first().waitFor({ timeout: 20000 });
  // the relay asks for a fresh code (as it does 10 minutes after the sign-in): the app asks her, then sends again
  let asked = false;
  await page.route('**/v1/phone/answer', (r) => { if (asked) return r.continue(); asked = true; return r.fulfill({ status: 403, contentType: 'application/json', body: '{"error":"step_up_needed","message":"This needs a fresh code from your authenticator app. Type it, then try again."}' }); });
  await page.getByRole('button', { name: 'Always' }).first().click();
  await page.getByRole('heading', { name: 'Type a fresh code' }).waitFor();
  await shots(page, 'webapp-stepup');
  await page.locator('#stepup').getByLabel('Code').fill('000000');
  await page.locator('#stepup').getByRole('button', { name: 'Confirm' }).click();
  await page.locator('#stepup [data-stepup-error]').waitFor({ state: 'visible' });
  must(true, 'a wrong code is refused in the dialog');
  await page.locator('#stepup').getByLabel('Code').fill(nextCode(anna));
  await page.locator('#stepup').getByRole('button', { name: 'Confirm' }).click();
  await page.getByText('Answered from this browser').nth(1).waitFor();
  const always = (await inboxOf(sales)).find((m) => m.type === 'answer' && m.body?.answer === 'Always');
  must(always && always.from === dev.id, 'Always went out after the fresh code, from her browser');
  await page.unroute('**/v1/phone/answer');

  // the workspace turns the web app off for itself: Sales desk leaves the list
  await wsCall(sales, 'PUT', '/v1/me/web-app', { off: true });
  await page.reload();
  await tickets(page);
  await page.waitForTimeout(1500);
  must((await page.getByText('Quote Meier AG').count()) === 0, 'Sales desk turned it off for itself: gone from her list');
  await wsCall(sales, 'PUT', '/v1/me/web-app', { off: false });
  // the admin turns it on for Lab notes: it shows
  await admin('PUT', `/admin/api/workspaces/${lab.id}/web-app`, { on: true });
  await page.reload();
  await tickets(page);
  await page.getByText('Lab plan').first().waitFor({ timeout: 20000 });
  must((await page.getByText('Quote Meier AG').count()) > 0, 'Lab notes on by the admin and Sales desk back: both listed');

  // the admin page: the Web app row on the workspace, her browser on People
  const actx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  await actx.addInitScript((t) => { try { sessionStorage.setItem('orch_admin', t); } catch {} }, TOK);
  const ap = await actx.newPage();
  await ap.goto(ADM + '/admin#workspaces?open=' + lab.id);
  const sw = ap.getByRole('switch', { name: 'Web app' });
  await sw.waitFor({ timeout: 15000 }).catch(async (e) => { await ap.screenshot({ path: OUT + '/debug-admin.png', fullPage: true }); log(await ap.evaluate(() => document.body.innerText.slice(0, 1500))); throw e; });
  must(await sw.isChecked(), 'the workspace panel shows the Web app switch on');
  await shots(ap, 'admin-workspace-webapp');
  await sw.click();
  await ap.getByText('Web app off for Lab notes').waitFor();
  must((await admin('GET', '/admin/api/workspaces')).j.items.find((w) => w.id === lab.id).web_app.on === false, 'the admin turned it off with the switch');
  await page.reload();
  await tickets(page);
  await page.waitForTimeout(1500);
  must((await page.getByText('Lab plan').count()) === 0, 'Lab notes gone from her list at once');
  await ap.goto(ADM + '/admin#people');
  await ap.getByRole('button', { name: 'Sign out this browser' }).first().waitFor({ timeout: 15000 });
  await shots(ap, 'admin-people-browsers');
  await ap.goto(ADM + '/admin#phones');
  await ap.getByText('Chrome on Windows').first().waitFor({ timeout: 15000 });
  must(true, 'her browser is listed on Phones and browsers');
  await ap.goto(ADM + '/admin#phones');
  await ap.locator('#top-add').click();
  await ap.getByText('A browser needs no code').waitFor();
  must((await ap.getByText('A browser (link)').count()) === 0, 'New phone code (was New code or link) has no browser link any more');

  // the admin signs her browser out on People: the app says so at its next call
  await ap.goto(ADM + '/admin#people');
  await ap.getByRole('button', { name: 'Sign out this browser' }).first().click();
  await ap.getByRole('button', { name: 'Sign out browser' }).click();
  await ap.getByText('Chrome on Windows signed out').waitFor();
  await page.reload();
  await page.getByRole('heading', { name: 'Sign in' }).waitFor({ timeout: 20000 });
  must(true, 'signed out by the admin: the app shows the sign-in again');

  // she signs in again on a shared computer, then signs out herself
  const ctx2 = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const p2 = await ctx2.newPage();
  await webSignIn(p2, anna, { shared: true });
  const sc2 = (await ctx2.cookies()).find((c) => c.name === '__Host-orch_app');
  must(sc2 && sc2.expires === -1, 'a shared computer gets a cookie that ends with the browser');
  await p2.locator('details.b-me summary').click();
  await p2.getByRole('button', { name: 'Sign out' }).first().click();
  await p2.locator('#signout').getByRole('button', { name: 'Sign out' }).click();
  await p2.getByRole('heading', { name: 'You are signed out' }).waitFor();
  must((await p2.locator('#b-list').innerHTML()) === '' && (await p2.locator('#b-thread').innerHTML()) === '', 'signed out: nothing of hers is left in the page');
  must((await browserOf(anna, { timeout: 0 })) === undefined, 'signed out herself: no browser of hers left on the relay');

  // a refused sign-in says why (ORCH-5287): a sign-in that does not fit keeps the page's own words, and with her
  // Phones and browsers off the page shows the relay's sentence, not "Sign-in did not work"
  // from an address of its own (like history.mjs): the relay takes 20 sign-in starts per address in 10 minutes, and
  // all scripts of run.sh share one relay
  const ctx3 = await browser.newContext({ viewport: { width: 1280, height: 800 }, extraHTTPHeaders: { 'X-Forwarded-For': '192.0.2.41' } });
  const p3 = await ctx3.newPage();
  p3.on('pageerror', (e) => errors.push(String(e)));
  const refused = p3.locator('[data-signin-error]');
  await p3.route('**/app/signin/finish', (r) => r.continue({ postData: JSON.stringify({ ...r.request().postDataJSON(), code_verifier: 'x'.repeat(43) }) }));
  await webSignIn(p3, anna, { land: false });
  await refused.waitFor({ timeout: 20000 });
  must((await refused.innerText()) === 'Sign-in did not work. Press Sign in again.', 'a sign-in that does not fit: the page asks her to sign in again');
  await p3.unroute('**/app/signin/finish');
  await webSignIn(p3, anna);
  must((await admin('PATCH', '/admin/api/people/' + anna.id, { devices: false })).s === 200, 'the admin turned her Phones and browsers off');
  // the open page notices it by itself, and loaded again it still says why (ORCH-5839)
  await p3.getByRole('heading', { name: 'This browser was signed out' }).waitFor({ timeout: 20000 });
  await p3.reload();
  await p3.getByRole('heading', { name: 'This browser was signed out' }).waitFor({ timeout: 20000 });
  must(true, 'signed out while the page is open: it says so, also after a reload');
  await webSignIn(p3, anna, { land: false });
  await refused.waitFor({ timeout: 20000 });
  const why = await refused.innerText();
  must(why === 'Phones and browsers are off for you. Ask your relay admin.', 'her sign-in is refused with the reason and what to do: ' + why);
  await shots(p3, 'webapp-devices-off');
  must((await admin('PATCH', '/admin/api/people/' + anna.id, { devices: true })).s === 200, 'her switch is on again');
  await ctx3.close();
  const h = await admin('GET', '/admin/api/history');
  const kinds = new Set(h.j.items.map((i) => i.kind));
  must(['web_app', 'web_app_workspace', 'web_signin', 'web_key', 'web_signout'].every((k) => kinds.has(k)), 'the relay history has the switch, the workspace off, sign-ins, the key and sign-outs');
  must(errors.length === 0, 'no script errors on the page: ' + errors.join(' | '));
  await browser.close();
  log('all web app checks passed');
})().catch((e) => { console.error('FAIL: ' + (e && e.stack || e)); process.exit(1); });
