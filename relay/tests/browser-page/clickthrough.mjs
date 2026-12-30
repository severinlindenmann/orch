// The relay browser page's click-through (ORCH-1197, #2495): run it with run.sh next to it, which starts a relay.
import { createRequire } from 'module';
const require = createRequire(process.env.PW_DIR + '/');
const { chromium } = require('playwright');
import headless from '../../../e2e/headless.cjs'; // the keychain options (ORCH-615)
import crypto from 'crypto';
import { makePerson, webSignIn, browserOf } from './signin.mjs'; // browsers sign in with a relay account (ORCH-4140)
const PUB = process.env.PUB, ADM = process.env.ADM, TOK = process.env.ADMIN_TOKEN, OUT = process.env.OUT;
const log = (...a) => console.log(...a);
// ORCH-4141 (draft A): tickets are listed under the Tickets tab, each workspace's own chat under Chats.
const TAB = (pg, k) => pg.locator(`.x-filter [data-tab=${k}]:visible, #tabbar [data-tab=${k}]:visible`).first().click();
async function openT(pg, text) { await TAB(pg, 'tickets'); const r = pg.locator('.short-row', { hasText: text }).first(); await r.waitFor({ timeout: 20000 }); await r.click(); await pg.locator('.b-thread-h h1').first().waitFor(); }
async function openW(pg, wsId) { await TAB(pg, 'chats'); const r = pg.locator(`.x-chat[data-open-chat="${wsId}"]`); await r.waitFor({ timeout: 20000 }); await r.click(); }
const must = (c, m) => { if (!c) { console.error('FAIL: ' + m); process.exit(1); } else log('ok  ' + m); };
async function admin(method, path, body) {
  const r = await fetch(ADM + path, { method, headers: { 'X-Orch-Admin': TOK, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  return { s: r.status, j: r.status === 204 ? null : await r.json() };
}
const rid = (p) => p + Array.from({ length: 16 }, () => 'abcdefghijklmnopqrstuvwxyz0123456789'[Math.floor(Math.random() * 36)]).join('');
async function wsSend(ws, msg) {
  const m = { schema: 'orch.msg/1', id: rid('m_'), from: ws.id, created_at: new Date().toISOString().replace(/\.\d+Z$/, 'Z'), ...msg };
  const r = await fetch(PUB + '/v1/messages', { method: 'POST', headers: { 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token, 'Content-Type': 'application/json' }, body: JSON.stringify(m) });
  if (r.status >= 300) throw new Error('send ' + r.status + ' ' + (await r.text()));
  return m.id;
}
async function wsCall(ws, method, path) {
  const r = await fetch(PUB + path, { method, headers: { 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token } });
  return r.json();
}
// ---- the one feed (ORCH-2832, message-standard.md §12): a workspace sends orch.msg/2, a scripted phone signs ----
const nowZ = () => new Date().toISOString().replace(/\.\d+Z$/, 'Z');
const sha = (s) => crypto.createHash('sha256').update(s).digest('hex');
const chatOf = (ws, t) => 'c_' + sha(ws + '/' + t).slice(0, 16);
function canon(v) {
  if (Array.isArray(v)) return '[' + v.map(canon).join(',') + ']';
  if (v && typeof v === 'object') return '{' + Object.keys(v).sort().map((k) => JSON.stringify(k) + ':' + canon(v[k])).join(',') + '}';
  return JSON.stringify(v);
}
async function wsV2(ws, m) {
  const full = { schema: 'orch.msg/2', id: rid('m_'), from: ws.id, created_at: nowZ(), ...m };
  const r = await fetch(PUB + '/v1/messages', { method: 'POST', headers: { 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token, 'Content-Type': 'application/json' }, body: JSON.stringify(full) });
  if (r.status >= 300) throw new Error('v2 send ' + r.status + ' ' + (await r.text()));
  return full;
}
async function pairPhone(wsIds, name) {
  // ORCH-4504: a phone belongs to a person and reaches what the person may
  const who = await admin('POST', '/admin/api/people', { name: name + ' person', workspaces: Object.fromEntries(wsIds.map((w) => [w, 'owner'])) });
  const d = await admin('POST', '/admin/api/phones', { name, kind: 'phone', person: who.j.id });
  const code = /code=([^&]+)/.exec(d.j.link)[1];
  const { publicKey, privateKey } = crypto.generateKeyPairSync('ed25519');
  const raw = Buffer.from(publicKey.export({ format: 'jwk' }).x, 'base64url');
  const r = await fetch(PUB + '/v1/phone/pair', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ code, name, public_key: raw.toString('base64url') }) });
  const j = await r.json();
  return { id: j.phone_id, token: j.token, sk: privateKey, kid: sha(Buffer.concat([Buffer.from('ed25519'), raw])).slice(0, 16) };
}
const devHeaders = (dev) => ({ 'X-Orch-Phone': dev.id, Authorization: 'Bearer ' + dev.token, 'Content-Type': 'application/json' });
async function devSend(dev, m) {
  const bytes = Buffer.from(JSON.stringify(m));
  const sig = crypto.sign(null, Buffer.concat([Buffer.from('orch-sig-v1'), Buffer.from([0]), Buffer.from('msg'), Buffer.from([0]), bytes]), dev.sk);
  const r = await fetch(PUB + '/v1/feed/messages', { method: 'POST', headers: devHeaders(dev), body: JSON.stringify({ ...m, envelope: { sig_v: 1, key_id: dev.kid, signed: bytes.toString('base64url'), sig: sig.toString('base64url') } }) });
  return { s: r.status, j: await r.json() };
}
async function devFeed(dev) { return (await (await fetch(PUB + '/v1/feed?limit=200', { headers: devHeaders(dev) })).json()).items.map((i) => i.message); }
async function inboxOf(ws) { const x = await wsCall(ws, 'GET', '/v1/inbox'); return (x.items || x).map((i) => i.message || i); }
// The page shows a text of its own before the relay has it (the outbox, ORCH-5839), so one read of the inbox can come too
// early (ORCH-6712): wait for the text, with a limit. Undefined when it never came.
async function inboxText(ws, text, ms = 20000) {
  for (const end = Date.now() + ms; ;) {
    const m = (await inboxOf(ws)).find((x) => x.type === 'text' && x.body.text === text);
    if (m || Date.now() > end) return m;
    await new Promise((ok) => setTimeout(ok, 200));
  }
}
const view = (title, status, done, total) => ({ title, status, running: status === 'active', checklist: Array.from({ length: total }, (_, i) => ({ text: 'Step ' + (i + 1), done: i < done })), done, total, history_tail: [], attachments: [] });

// B2 (ORCH-3776): one filled button per relay admin page, counting the top bar, at 1280 and 390, empty and with data.
// A filled button is any visible control painted in the brand colour (the .btn.primary look). Pages that only show
// what happened (no main action of their own) have none.
const NO_MAIN_ACTION = ['messages', 'problems', 'webhooks', 'signatures'];
async function oneFilledPerPage(browser, stage) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  await ctx.addInitScript((t) => { try { sessionStorage.setItem('orch_admin', t); } catch {} }, TOK);
  const p = await ctx.newPage();
  await p.goto(ADM + '/admin#overview');
  await p.locator('#nav a').first().waitFor({ timeout: 15000 });
  const pages = await p.$$eval('#nav a', (as) => as.map((a) => [a.hash.slice(1), a.textContent.trim()]));
  const bad = [];
  for (const [w, h] of [[1280, 800], [390, 844]]) {
    await p.setViewportSize({ width: w, height: h });
    for (const [k, title] of pages) {
      await p.goto(ADM + '/admin#' + k);
      await p.waitForFunction((t) => document.querySelector('#crumb').textContent === t && !pageLoading && document.querySelector('#app h1'), title, { timeout: 15000 });
      await p.waitForTimeout(250);
      const filled = await p.evaluate(() => {
        const probe = document.createElement('button'); probe.className = 'btn primary'; document.body.append(probe);
        const brand = getComputedStyle(probe).backgroundColor; probe.remove();
        return [...document.querySelectorAll('button,a,input[type=submit]')].filter((b) => {
          if (b.closest('dialog:not([open])') || !b.checkVisibility()) return false;
          const r = b.getBoundingClientRect();
          return r.width > 0 && r.right > 0 && r.bottom > 0 && getComputedStyle(b).backgroundColor === brand;
        }).map((b) => b.textContent.trim());
      });
      if (filled.length !== (NO_MAIN_ACTION.includes(k) ? 0 : 1)) bad.push(`${k}@${w}: ${filled.length} [${filled.join(', ')}]`);
      if (OUT) await p.screenshot({ path: `${OUT}/admin-${stage}-${k}-${w}.png` });
    }
  }
  await ctx.close();
  must(bad.length === 0, `relay admin (${stage}): one filled button on each of ${pages.length} pages at 1280 and 390 (none on the ${NO_MAIN_ACTION.length} without a main action)` + (bad.length ? ': ' + bad.join(' | ') : ''));
}

(async () => {
  { const b0 = await headless.launch(chromium, {}); await oneFilledPerPage(b0, 'empty'); await b0.close(); }
  const a = await admin('POST', '/admin/api/workspaces', { name: "Severin's workspace", description: 'd', tags: ['x'] });
  must(a.s === 201, 'workspace made');
  const ws = { id: a.j.id || a.j.workspace?.id, token: a.j.token };
  await wsCall(ws, 'GET', '/v1/whoami'); // marks it online
  const max = await makePerson('Max', { [ws.id]: 'member' });
  must((await admin('PUT', `/admin/api/workspaces/${ws.id}/web-app`, { on: true })).s === 200, 'Max has a relay account and the web app is on for the workspace');

  const browser = await headless.launch(chromium, {});
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await ctx.newPage();
  globalThis.PG = page;
  const errors = [];
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
  page.on('pageerror', (e) => errors.push(String(e)));


  await page.goto(PUB + '/app');
  await page.getByRole('heading', { name: 'Sign in' }).waitFor();
  must(!(await page.content()).includes("Severin's workspace"), 'sign-in screen names no workspace');
  await page.screenshot({ path: OUT + '/signin-1280.png' });
  await webSignIn(page, max);
  const d = { j: { phone_id: (await browserOf(max)).id } };
  const devName = (await browserOf(max)).name;
  must(true, 'signed in with the relay account');
  await page.screenshot({ path: OUT + '/empty-1280.png' });
  await wsSend(ws, { to: 'phones', type: 'text', ticket: 't_aaaaaa', key: 'ORCH-41', body: { text: 'I read your notes and wrote a first draft with three parts.', update: { kind: 'note', title: 'Spring newsletter' }, ticket_view: view('Spring newsletter', 'active', 2, 4) } });
  await wsSend(ws, { to: 'phones', type: 'text', ticket: 't_bbbbbb', key: 'ORCH-38', body: { text: 'Applying the new prices to 42 lines.', update: { kind: 'working', title: 'Price list 2027' }, ticket_view: view('Price list 2027', 'active', 1, 3) } });
  await wsSend(ws, { to: 'phones', type: 'question', ticket: 't_aaaaaa', key: 'ORCH-41', body: { question_id: 'q1', text: 'Which subject line?', options: ['Spring is here: three new things to try', 'Your April update'], recommended: 'Spring is here: three new things to try' } });

  await TAB(page, 'tickets');
  await page.locator('.short-row', { hasText: 'Spring newsletter' }).first().waitFor({ timeout: 20000 });
  must(true, 'tickets listed (shown by the 10 s refresh)');
  await openT(page, 'Spring newsletter');
  await page.getByRole('button', { name: /Spring is here/ }).waitFor();
  await page.screenshot({ path: OUT + '/app-1280.png' });
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.screenshot({ path: OUT + '/app-1920.png' });
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.getByRole('button', { name: /Spring is here/ }).click();
  await page.getByText('Answered from this browser').waitFor();
  must(true, 'question answered from the browser');
  await page.getByPlaceholder(/^Write /).fill('Please keep it short.');
  await page.getByRole('button', { name: 'Send' }).click();
  await page.getByText('Please keep it short.').waitFor();
  must(true, 'text sent on the ticket');
  // The workspace receives both, from the browser's own id, named by the admin label.
  const txt = await inboxText(ws, 'Please keep it short.');
  const ans = (await inboxOf(ws)).find((m) => m.type === 'answer');
  must(ans && ans.from === d.j.phone_id && ans.body.answered_by === 'human:' + devName, 'workspace got the answer from the browser id, answered_by human:' + devName);
  must(txt && txt.from === d.j.phone_id && txt.ticket === 't_aaaaaa', 'workspace got the text from the browser id on the ticket');
  // ORCH-3623: with the relay's "signed only" switch on, a text still goes out, carrying the browser's envelope.
  must((await admin('PUT', '/admin/api/signing-keys/settings', { require_signed: true })).s === 200, 'signed only turned on');
  await page.getByPlaceholder(/^Write /).fill('Sent while signed only is on');
  await page.getByRole('button', { name: 'Send' }).click();
  await page.locator('.msg-row.mine .thread-line-text', { hasText: 'Sent while signed only is on' }).first().waitFor();
  const sinbox = await inboxText(ws, 'Sent while signed only is on');
  must(sinbox && sinbox.from === d.j.phone_id && sinbox.envelope && sinbox.envelope.key_id, 'a text from the browser passes signed only, with its envelope');
  // A browser without a key that the relay refuses says what to do instead of the relay's code.
  await page.route('**/v1/phone/send', (r) => r.fulfill({ status: 422, contentType: 'application/json', body: '{"error":"missing_signature","message":"The message signature was refused (missing_signature)."}' }));
  await page.getByPlaceholder(/^Write /).fill('Refused text');
  await page.getByRole('button', { name: 'Send' }).click();
  await page.getByText('This browser cannot send here.', { exact: false }).waitFor();
  must(true, 'a refused unsigned text says how to send');
  await page.unroute('**/v1/phone/send');
  await page.getByPlaceholder(/^Write /).fill('');
  must((await admin('PUT', '/admin/api/signing-keys/settings', { require_signed: false })).s === 200, 'signed only turned off again');
  const ref = await wsCall(ws, 'GET', '/v1/refresh');
  const me = ((ref.workspaces && ref.workspaces.phones) || []).find((p) => p.id === d.j.phone_id);
  must(me && me.kind === 'browser' && me.name === devName, 'refresh lists it as kind browser ' + JSON.stringify(ref).slice(0, 300));
  // Hostile text from a workspace stays text: title, key-like text, question and options.
  const evil = '<img src=x onerror="window.__pwned=1"><script>window.__pwned=1</script>';
  await wsSend(ws, { to: 'phones', type: 'text', ticket: 't_cccccc', key: 'ORCH-50', body: { text: 'Body ' + evil, update: { kind: 'note', title: 'Evil title' }, ticket_view: view('T ' + evil, 'active', 0, 1) } });
  await wsSend(ws, { to: 'phones', type: 'question', ticket: 't_cccccc', key: 'ORCH-50', body: { question_id: 'q1', text: 'Q ' + evil, options: ['A ' + evil, 'B'], recommended: 'B' } });
  // A question with no ticket in the list (proposal-like) must still be answerable from the workspace conversation.
  await wsSend(ws, { to: 'phones', type: 'question', ticket: 't_zzzzzz', key: 'ORCH-9', body: { question_id: 'q1', text: 'Old ticket question?', options: ['Yes', 'No'], recommended: 'Yes' } });
  await page.reload();
  await openT(page, 'T <img');
  await page.locator('.msg-row .thread-line-text', { hasText: 'Body <img' }).waitFor();
  await page.getByRole('button', { name: /A <img/ }).waitFor();
  must(!(await page.evaluate(() => window.__pwned)) && (await page.locator('.b-thread img, .b-list img').count()) === 0, 'hostile workspace text shown as text, nothing ran');
  // Draft stays with its conversation.
  await page.getByPlaceholder(/^Write /).fill('secret draft for ORCH-50');
  await openW(page, ws.id);
  await page.getByRole('button', { name: 'Old ticket question?' }).count(); // render
  must((await page.locator('[data-composer] [name=text]').inputValue()) === '', 'draft did not follow into another conversation');
  // the card's heading: the chat list's preview can hold the same words by now
  await page.getByRole('heading', { name: 'Old ticket question?' }).waitFor();
  must(true, 'question without a listed ticket shown in the workspace conversation');
  // Opening a long chat from another chat starts at its newest message; a redraw of the same chat keeps the scroll (ORCH-3424).
  for (let i = 1; i <= 30; i++) await wsSend(ws, { to: 'phones', type: 'text', ticket: 't_dddddd', key: 'ORCH-60', body: { text: 'Long chat line ' + i + ': ' + 'a note with enough words to take up a line or two in the thread. '.repeat(3), update: { kind: 'note', title: 'Long chat' }, ticket_view: view('Long chat', 'active', 1, 2) } });
  await TAB(page, 'tickets');
  await page.locator('.short-row', { hasText: 'Long chat' }).first().waitFor({ timeout: 20000 });
  await openT(page, 'Spring newsletter');
  await page.locator('.b-thread-h h1', { hasText: 'Spring newsletter' }).waitFor();
  await openT(page, 'Long chat');
  await page.locator('.b-thread .msg-row .thread-line-text', { hasText: 'Long chat line 30:' }).waitFor();
  const atEnd = () => page.locator('.b-scroll').evaluate((e) => ({ top: Math.round(e.scrollTop), max: e.scrollHeight - e.clientHeight }));
  const sw = await atEnd();
  must(sw.max > 500 && sw.top === 0, 'a ticket opens at its top: its cards and steps first (top ' + sw.top + ' of ' + sw.max + ')');
  await page.locator('.b-scroll').evaluate((e) => { e.scrollTop = 100; });
  await wsSend(ws, { to: 'phones', type: 'text', ticket: 't_eeeeee', key: 'ORCH-61', body: { text: 'Another chat moved.', update: { kind: 'note', title: 'Redraw marker' }, ticket_view: view('Redraw marker', 'active', 0, 1) } });
  await page.locator('.short-row', { hasText: 'Redraw marker' }).first().waitFor({ timeout: 20000 });
  const rd = await atEnd();
  must((await page.locator('.b-thread-h h1').innerText()) === 'Long chat' && Math.abs(rd.top - 100) <= 2, 'a redraw of the same chat keeps the scroll (top ' + rd.top + ')');
  // A right on a second workspace with the web app on adds it to the signed-in browser.
  const b2 = await admin('POST', '/admin/api/workspaces', { name: 'Marketing', description: 'd', tags: ['x'] });
  const ws2 = { id: b2.j.id || b2.j.workspace?.id, token: b2.j.token };
  await wsCall(ws2, 'GET', '/v1/whoami');
  await admin('PUT', `/admin/api/workspaces/${ws2.id}/web-app`, { on: true });
  must((await admin('PATCH', '/admin/api/people/' + max.id, { workspaces: { [ws.id]: 'member', [ws2.id]: 'member' } })).s === 200, 'Max got a right on Marketing');
  await wsSend(ws2, { to: 'phones', type: 'text', ticket: 't_mmmmmm', key: 'M-1', body: { text: 'Hello from Marketing', update: { kind: 'note', title: 'Campaign' }, ticket_view: view('Campaign', 'active', 0, 1) } });
  await page.reload();
  await TAB(page, 'chats');
  await page.locator('.x-chat', { hasText: 'Marketing' }).waitFor({ timeout: 20000 });
  must(true, 'a right on Marketing with the web app on added it to the signed-in browser');
  // A late thread answer never shows under another title (outside review 2).
  await page.locator('.x-chat', { hasText: "Severin's workspace" }).waitFor();
  await page.route(/\/v1\/phone\/updates\?workspace=.*ticket=t_aaaaaa/, async (r) => { await new Promise((ok) => setTimeout(ok, 1500)); await r.continue().catch(() => {}); });
  await openT(page, 'Spring newsletter');
  await TAB(page, 'tickets');
  await page.locator('.short-row', { hasText: 'Price list 2027' }).first().click();
  await page.waitForTimeout(2500);
  must((await page.locator('.b-thread-h h1').innerText()) === 'Price list 2027' && (await page.locator('.b-thread .msg-row .thread-line-text', { hasText: 'I read your notes' }).count()) === 0, 'a late answer for another ticket is dropped, not shown under Price list 2027');
  await page.unroute(/\/v1\/phone\/updates\?workspace=.*ticket=t_aaaaaa/);
  // A send whose answer is lost is sent again with the same id: the workspace gets it once (outside review 7).
  let lost = true, tries = 0;
  await page.route('**/v1/phone/send', async (r) => { tries += 1; if (!lost) return r.continue(); lost = false; await r.fetch(); await r.fulfill({ status: 503, contentType: 'application/json', body: '{"error":"The relay is busy. Try again."}' }); });
  await page.getByPlaceholder(/^Write /).fill('Only once please');
  await page.getByRole('button', { name: 'Send' }).click();
  // it waits until the page reads the relay's list, which has the text already and shows it as Sent
  await page.locator('.msg-row.mine', { hasText: 'Only once please' }).waitFor();
  must((await page.locator('[data-composer] [name=text]').inputValue()) === '', 'a send that failed stands in the chat, the box is free (ORCH-5839)');
  await page.locator('.msg-row.mine', { hasText: 'Only once please' }).locator('.msg-state.saved', { hasText: 'Sent' }).waitFor({ timeout: 20000 });
  must((await page.locator('.msg-row.mine .thread-line-text', { hasText: 'Only once please' }).count()) === 1, 'the relay has it, its answer was lost: it shows once');
  for (let i = 0; i < 100 && tries < 2; i += 1) await page.waitForTimeout(200);
  must(tries === 2, 'it goes out again by itself');
  await page.waitForTimeout(500);
  must((await page.locator('.msg-row.mine .thread-line-text', { hasText: 'Only once please' }).count()) === 1, 'and still shows once');
  await page.unroute('**/v1/phone/send');
  const inbox2 = await wsCall(ws, 'GET', '/v1/inbox');
  const once = (inbox2.items || inbox2).map((x) => x.message || x).filter((m) => m.type === 'text' && m.body.text === 'Only once please');
  must(once.length === 1, 'the retried send reached the workspace once (' + once.length + ')');
  // Sign-out that fails stays signed in and says so (outside review 3).
  await page.route('**/app/signout', (r) => r.fulfill({ status: 500, contentType: 'application/json', body: '{"error":"x"}' }));
  await page.locator('.b-me > summary').click();
  await page.locator('[data-signout]').click();
  await page.locator('[data-signout-yes]').click();
  await page.getByText('Sign-out did not work').waitFor();
  must(await page.locator('#b-list').isVisible(), 'a failed sign-out keeps the browser signed in');
  await page.unroute('**/app/signout');
  // While a message sends, the box is free for the next one: nothing typed meanwhile is lost or sent with it.
  await page.route('**/v1/phone/send', async (r) => { await new Promise((ok) => setTimeout(ok, 1500)); await r.continue().catch(() => {}); });
  await page.getByPlaceholder(/^Write /).fill('Slow to send');
  await page.getByRole('button', { name: 'Send' }).click();
  await page.waitForTimeout(300);
  await page.getByPlaceholder(/^Write /).fill('The next thought');
  must(await page.locator('.msg-row.mine', { hasText: 'Slow to send' }).locator('[data-queued]', { hasText: 'Waiting to send' }).count() === 1, 'the text on its way stands in the chat');
  await page.locator('.msg-row.mine', { hasText: 'Slow to send' }).locator('.msg-state.saved', { hasText: 'Sent' }).waitFor({ timeout: 20000 });
  must((await page.locator('[data-composer] [name=text]').inputValue()) === 'The next thought', 'words typed while it sends stay in the box');
  await page.getByPlaceholder(/^Write /).fill('');
  await page.unroute('**/v1/phone/send');
  // ---- the one feed (ORCH-2832): its own browser, its own key, a workspace that speaks orch.msg/2 ----
  const c3 = await admin('POST', '/admin/api/workspaces', { name: 'Orch Dev', description: 'd', tags: ['x'] });
  const ws3 = { id: c3.j.id || c3.j.workspace?.id, token: c3.j.token };
  const c4 = await admin('POST', '/admin/api/workspaces', { name: 'Management', description: 'd', tags: ['x'] });
  const mgmt = { id: c4.j.id || c4.j.workspace?.id, token: c4.j.token };
  for (const w of [ws3, mgmt]) await wsCall(w, 'GET', '/v1/whoami');
  await fetch(PUB + '/v1/me', { method: 'PATCH', headers: { 'X-Orch-Workspace': ws3.id, Authorization: 'Bearer ' + ws3.token, 'Content-Type': 'application/json' }, body: JSON.stringify({ msg: { versions: [1, 2], actions: ['make_ticket', 'start_ticket'] } }) });
  must((await admin('PUT', '/admin/api/rules', { rules: [{ from: mgmt.id, to: ws3.id, text: true, files: false, delegate: true, start: true }, { from: ws3.id, to: mgmt.id, text: true, files: false, delegate: false, start: false }] })).s === 200, 'Management may start tickets in Orch Dev');
  const kim = await makePerson('Kim', { [ws3.id]: 'member' });
  await admin('PUT', `/admin/api/workspaces/${ws3.id}/web-app`, { on: true });
  const dv = { j: {} };
  const tB = { id: 't_bbbbbb', key: 'ORCH-77', owner: ws3.id }, chatB = chatOf(ws3.id, tB.id);
  let seqB = 0;
  // The first live stream hands one item and ends, the second is refused: the page says Offline and offers Try now;
  // the stream it opens next resumes after the item it already has (Last-Event-ID).
  const lives = [];
  let firstNote = null;
  const pctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const pv = await pctx.newPage();
  globalThis.PG = pv;
  pv.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
  pv.on('pageerror', (e) => errors.push(String(e)));
  await pv.route('**/v1/feed/live', async (r) => {
    const h = r.request().headers();
    lives.push(h['last-event-id'] || '');
    if (lives.length === 1) {
      firstNote = await wsV2(ws3, { to: 'person', chat: chatB, ticket: tB, seq: ++seqB, kind: 'message', subtype: 'note', summary: 'I set up the second server.' });
      const f = await pv.evaluate(async () => (await fetch('/v1/feed', { headers: { 'X-Orch-App': '1' } })).json());
      const body = f.items.map((i) => `id: ${i.cursor}\nevent: msg\ndata: ${JSON.stringify(i)}\n\n`).join('');
      return r.fulfill({ status: 200, contentType: 'text/event-stream', body });
    }
    if (lives.length === 2) return r.fulfill({ status: 503, contentType: 'application/json', body: '{"error":"busy","message":"The relay is busy."}' });
    return r.continue();
  });
  await webSignIn(pv, kim, { land: false });
  dv.j.phone_id = (await browserOf(kim)).id;
  await pv.locator('#b-conn[data-conn=retry]').waitFor();
  must(await pv.locator('#b-conn').getByText('Offline').isVisible() && await pv.getByRole('button', { name: 'Try now' }).isVisible(), 'a dropped live connection shows Offline with Try now');
  await openT(pv, 'ORCH-77');
  await pv.locator('.msg-row .thread-line-text', { hasText: 'I set up the second server.' }).waitFor();
  must(true, 'an orch.msg/2 note that came over the stream shows in its ticket');
  await pv.getByRole('button', { name: 'Try now' }).click();
  await pv.locator('#b-conn[data-conn=live]').waitFor();
  must(lives.length >= 3 && lives[0] === '' && lives[2] !== '', 'the stream came back with Last-Event-ID ' + lives[2]);
  // ORCH-3183: a note in the workspace's own chat (no ticket, as `orch relay send <device>` sends it) shows its line in
  // the list, as the phone's list does, without opening the chat
  await wsV2(ws3, { to: 'person', chat: chatOf(ws3.id, 'general'), kind: 'message', subtype: 'note', summary: 'The backup finished.' });
  await TAB(pv, 'chats');
  await pv.locator('.x-chat[data-open-chat="' + ws3.id + '"]', { hasText: 'The backup finished.' }).waitFor();
  await openT(pv, 'ORCH-77');
  must(true, 'a note in the workspace chat shows its line in the list');
  // live: the ticket's title (a state ticket) and a request card arrive without a reload
  await wsV2(ws3, { to: 'person', chat: chatB, ticket: tB, kind: 'state', subtype: 'ticket', state: { ticket_view: view('Second server test', 'active', 1, 3), rev: 1, at: nowZ() } });
  const rq1 = await wsV2(ws3, { to: 'person', chat: chatB, ticket: tB, seq: ++seqB, kind: 'request', subtype: 'question', summary: 'Plan ready. Start work?', details: 'Switch over on Friday, 07:00.\nRoll back if a check fails.', request: { options: [{ id: 'start', label: 'Start work', recommended: true }, { id: 'change', label: 'Change the plan' }], respondents: ['human:owner'], question_id: 'q1' } });
  const card1 = pv.locator(`.qcard[data-item="${rq1.id}"]`);
  await card1.waitFor({ timeout: 8000 });
  await pv.locator('.b-thread-h h1', { hasText: 'Second server test' }).waitFor();
  must(true, 'request card and ticket title arrived over the live stream');
  await card1.getByText('Details').click();
  must(await card1.getByText('Roll back if a check fails.').isVisible(), 'Details fold opens');
  await pv.evaluate(() => { document.querySelector('.qcard details[data-fold]').dataset.before = '1'; });
  await wsV2(ws3, { to: 'person', chat: chatB, ticket: tB, kind: 'state', subtype: 'ticket', state: { ticket_view: view('Second server test', 'active', 1, 3), rev: 2, at: nowZ() } });
  await pv.waitForFunction(() => { const d = document.querySelector('.qcard details[data-fold]'); return d && !d.dataset.before; }); // drawn again
  must(await card1.getByText('Roll back if a check fails.').isVisible(), 'and stays open when the page is drawn again');
  // a new item that comes while the mouse button is down must not swallow the click (issue 5907)
  const summary = await card1.getByText('Details').boundingBox();
  await pv.mouse.move(summary.x + 5, summary.y + 5);
  await pv.evaluate(() => { document.querySelector('.qcard details[data-fold]').dataset.before = '1'; });
  await pv.mouse.down();
  await wsV2(ws3, { to: 'person', chat: chatB, ticket: tB, kind: 'state', subtype: 'ticket', state: { ticket_view: view('Second server test', 'active', 1, 3), rev: 3, at: nowZ() } });
  await pv.waitForTimeout(800);
  must(await pv.evaluate(() => !!document.querySelector('.qcard details[data-fold]').dataset.before), 'nothing is drawn while the button is down');
  await pv.mouse.up();
  await pv.waitForFunction(() => { const d = document.querySelector('.qcard details[data-fold]'); return d && !d.dataset.before; }); // the new item is drawn now
  must(!(await card1.getByText('Roll back if a check fails.').isVisible()), 'a click closes Details also when a new item came during the press');
  await card1.getByText('Details').click();
  must(await card1.getByText('Roll back if a check fails.').isVisible(), 'and the next one opens it again');
  await pv.screenshot({ path: OUT + '/feed-request-1280.png' });
  await card1.getByRole('button', { name: /Start work/ }).click();
  await card1.locator('[data-settled=answered]').waitFor();
  must((await card1.locator('[data-settled]').innerText()) === 'Answered from this browser · sent', 'settled by the relay at once: "sent"');
  must((await card1.getByRole('button', { name: /Start work/ }).count()) === 0 && (await card1.locator('[data-chosen]').innerText()).trim() === 'Start work', 'the buttons go after the answer; the answer picked shows');
  const in3 = await inboxOf(ws3);
  const sAns = in3.find((m) => m.schema === 'orch.msg/2' && m.subtype === 'answer' && m.reply_to === rq1.id);
  must(sAns && sAns.from === dv.j.phone_id && sAns.envelope && sAns.envelope.sig && sAns.via.by === 'browser' && sAns.answer.option === 'start', 'the workspace got the answer signed by the browser key: ' + JSON.stringify(sAns && sAns.envelope).slice(0, 80));
  must(in3.some((m) => m.kind === 'state' && m.relay && m.state.of === rq1.id && m.state.where === 'browser'), 'the workspace got the relay state (where: browser)');
  // the owner confirms with a higher rev, by "orch" as onesend.owner_state sends it: "sent" goes, who and what stay
  await wsV2(ws3, { to: 'person', chat: chatB, ticket: tB, reply_to: rq1.id, kind: 'state', subtype: 'item', state: { of: rq1.id, value: 'answered', where: 'browser', by: 'orch', rev: 2, at: nowZ() } });
  await card1.locator('[data-settled]', { hasText: /^Answered from this browser$/ }).waitFor();
  must((await card1.locator('[data-chosen]').innerText()).trim() === 'Start work', 'the owner confirmed: label without "sent", the answer picked still shows');
  // a scripted phone with its own key answers the next request: the browser shows where
  const ph = await pairPhone([ws3.id], 'Kim phone');
  const rq2 = await wsV2(ws3, { to: 'person', chat: chatB, ticket: tB, seq: ++seqB, kind: 'request', subtype: 'question', summary: 'Send the report to the team?', request: { options: [{ id: 'yes', label: 'Yes' }, { id: 'no', label: 'Not yet' }], respondents: ['human:owner'], question_id: 'q2' } });
  const card2 = pv.locator(`.qcard[data-item="${rq2.id}"]`);
  await card2.getByRole('button', { name: 'Yes' }).waitFor();
  const pa = await devSend(ph, { schema: 'orch.msg/2', id: rid('m_'), from: ph.id, to: ws3.id, chat: chatB, created_at: nowZ(), kind: 'message', subtype: 'answer', reply_to: rq2.id, summary: 'Yes', answer: { option: 'yes', label: 'Yes', client_id: crypto.randomUUID() } });
  must(pa.s === 201, 'the phone answered ' + JSON.stringify(pa.j));
  await card2.locator('[data-settled]', { hasText: 'Answered on the phone · sent' }).waitFor();
  await card2.locator('[data-chosen]', { hasText: 'Yes' }).waitFor();
  must((await card2.getByRole('button', { name: 'Yes' }).count()) === 0, 'answered on the phone: shown in the browser with the phone\'s answer, buttons gone');
  // ORCH-5816: a finished ticket's question names its ticket and result, says Accept / Ask for changes, opens the ticket
  const rv = await wsV2(ws3, { to: 'person', chat: chatB, ticket: tB, seq: ++seqB, kind: 'request', subtype: 'review', summary: 'Is this done? Second server test', summary_source: 'orch', details: 'The second server took over in 40 seconds.', request: { options: [{ id: 'accept', label: 'accept' }, { id: 'changes', label: 'changes' }], respondents: ['human:owner'] }, body: { question_id: 'review-1', review: true } });
  const card3 = pv.locator(`#b-thread .qcard[data-item="${rv.id}"]`);
  await card3.getByRole('button', { name: 'Accept', exact: true }).waitFor();
  must((await card3.getByRole('button', { name: 'Open ticket' }).count()) === 0, 'in the ticket itself the card has no Open ticket');
  await TAB(pv, 'needs');
  await openW(pv, ws3.id);
  await TAB(pv, 'needs');
  const inNeeds = pv.locator(`.x-needs .qcard[data-item="${rv.id}"]`);
  await inNeeds.waitFor();
  must((await inNeeds.locator('.qoption').allInnerTexts()).join('|') === 'Accept|Ask for changes', 'the buttons say Accept and Ask for changes');
  must(await inNeeds.getByText('Is this done? Second server test').isVisible() && await inNeeds.getByText('The second server took over in 40 seconds.').isVisible(), 'the card names the ticket and its result, without a fold');
  for (const w of [1920, 1280, 390]) {
    await pv.setViewportSize({ width: w, height: w === 390 ? 844 : 900 });
    if (w === 390 && await pv.locator('#b-thread [data-back]').isVisible()) { await pv.locator('#b-thread [data-back]').click(); await TAB(pv, 'needs'); }
    await inNeeds.waitFor();
    await pv.screenshot({ path: OUT + `/review-question-${w}.png` });
  }
  must(await pv.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'no sideways scroll at 390');
  await inNeeds.getByRole('button', { name: 'Open ticket' }).click();
  await pv.locator('.b-thread-h h1', { hasText: 'Second server test' }).waitFor();
  must(true, 'Open ticket opens the ticket');
  await pv.setViewportSize({ width: 1280, height: 800 });
  await card3.getByRole('button', { name: 'Accept', exact: true }).click();
  const said3 = pv.locator('#b-thread .sys-line', { hasText: 'You accepted this' });
  await said3.waitFor();
  must(await said3.count() === 1 && await card3.locator('[data-chosen], [data-settled]').count() === 0, 'Accept is one line of the chat, and the card does not repeat it (ORCH-6358)');
  must((await inboxOf(ws3)).some((m) => m.subtype === 'answer' && m.reply_to === rv.id && m.answer.option === 'accept'), 'the workspace still gets the wire word accept');
  // ORCH-5666: Ask for changes asks for the words first, then sends them beside the choice
  const rv2 = await wsV2(ws3, { to: 'person', chat: chatB, ticket: tB, seq: ++seqB, kind: 'request', subtype: 'review', summary: 'Is this done? Third server test', request: { options: [{ id: 'accept', label: 'accept' }, { id: 'changes', label: 'changes' }], respondents: ['human:owner'] }, body: { question_id: 'review-2', review: true } });
  const card4 = pv.locator(`#b-thread .qcard[data-item="${rv2.id}"]`);
  await card4.getByRole('button', { name: 'Ask for changes' }).click();
  await pv.locator('.toasts', { hasText: 'Write what should change' }).waitFor();
  must(!(await inboxOf(ws3)).some((m) => m.reply_to === rv2.id), 'Ask for changes without words sends nothing');
  await card4.locator('textarea').fill('Use the new price.');
  await card4.getByRole('button', { name: 'Ask for changes' }).click();
  const said4 = pv.locator('#b-thread .msg-row.mine', { hasText: 'Use the new price.' });
  await said4.waitFor();
  must(await said4.count() === 1 && await card4.locator('[data-chosen], [data-settled]').count() === 0, 'the changes asked for are my message, once (ORCH-6358)');
  must((await inboxOf(ws3)).some((m) => m.subtype === 'answer' && m.reply_to === rv2.id && m.answer.option === 'changes' && m.answer.text === 'Use the new price.'), 'the workspace gets the words with the choice');
  // read marks: the browser sent its own (seen in the phone's feed); the dashboard's mark shows here
  let bm = [];
  for (let i = 0; i < 25 && !bm.some((m) => m.state.read_up_to === seqB); i++) {
    await pv.waitForTimeout(200);
    bm = (await devFeed(ph)).filter((m) => m.kind === 'state' && m.subtype === 'read' && m.chat === chatB && m.state.reader === 'human:' + dv.j.phone_id);
  }
  must(bm.some((m) => m.state.read_up_to === seqB && m.via.by === 'browser'), 'the browser sent its own read mark up to the last line: ' + JSON.stringify(bm.map((m) => m.state.read_up_to)));
  await wsV2(ws3, { to: 'person', chat: chatB, kind: 'state', subtype: 'read', state: { reader: 'human:workspace', read_up_to: 2, at: nowZ() } });
  await pv.locator('[data-read-mark]', { hasText: 'Read in the workspace' }).waitFor();
  must(true, 'the dashboard read mark shows as "Read in the workspace"');
  // a command from another workspace: Allow once / No / More… with the scope spelled out
  const cmd = (title, task) => { const m = { to: ws3.id, chat: chatOf(mgmt.id, 't_cmdcmd'), kind: 'command', subtype: 'start_ticket', summary: 'Management asks to start: ' + title, command: { target: ws3.id, title, task, limits: { money: false } } }; m.command.params_sha256 = sha(canon({ subtype: m.subtype, target: ws3.id, chat: m.chat, title, task, limits: m.command.limits })); return m; };
  const k1 = await wsV2(mgmt, cmd('Test the second server', 'Run the switch-over test on Friday.'));
  await openW(pv, ws3.id);
  const kc = pv.locator(`.qcard[data-item="${k1.id}"]`);
  await kc.getByRole('button', { name: 'Allow once' }).waitFor();
  must(await kc.getByText('Run the switch-over test on Friday.').isVisible() && !(await kc.getByText('Spending money always asks you.').count()), 'command card shows the full task and no money line');
  await kc.locator('.x-more > summary').click();
  await kc.locator('.x-more-pop .btn').first().waitFor();
  const scopes = await kc.locator('.x-more-pop .btn').allInnerTexts();
  must(scopes.length === 2 && /in this chat$/.test(scopes[0]) && /anywhere in Orch Dev$/.test(scopes[1]), 'More… names each Always scope: ' + scopes.join(' | '));
  // Management is not on this browser's list: the relay's from_name still names who asks (ORCH-2854)
  must((await kc.locator('.qmeta').innerText()).includes('Management wants to start a ticket here') && scopes[0] === 'Always let Management start tickets in this chat', 'the command card names the sender workspace');
  await pv.screenshot({ path: OUT + '/feed-command-1280.png' });
  await pv.setViewportSize({ width: 1920, height: 1080 });
  await pv.screenshot({ path: OUT + '/feed-command-1920.png' });
  await pv.setViewportSize({ width: 390, height: 844 });
  await pv.screenshot({ path: OUT + '/feed-command-390.png' });
  await pv.setViewportSize({ width: 1280, height: 800 });
  await kc.locator('.x-more-pop .btn').first().click();
  await kc.locator('[data-settled=allowed]').waitFor();
  must((await kc.locator('[data-settled]').innerText()) === 'Allowed from this browser · sent', 'Always in this chat: allowed by the relay at once');
  await kc.locator('[data-chosen]', { hasText: 'Always, in this chat' }).waitFor();
  const dec = (await inboxOf(ws3)).find((m) => m.subtype === 'decision' && m.reply_to === k1.id);
  must(dec && dec.decision.choice === 'always' && dec.decision.grant.scope.of === 'chat' && dec.decision.grant.scope.chat === k1.chat && dec.envelope && dec.envelope.sig, 'the workspace got the signed Always with the chat scope');
  must((await inboxOf(mgmt)).some((m) => m.kind === 'state' && m.relay && m.state.of === k1.id && m.state.value === 'allowed'), 'the sender of the command got the relay state');
  const k2 = await wsV2(mgmt, cmd('Delete the old server', 'Remove the old machine.'));
  const kc2 = pv.locator(`.qcard[data-item="${k2.id}"]`);
  await kc2.getByRole('button', { name: 'No' }).click();
  await kc2.locator('[data-settled]', { hasText: 'Not allowed from this browser · sent' }).waitFor();
  must(true, 'No: not allowed, sent');
  // nothing only in this tab: a reload shows the same labels from the relay
  await pv.reload();
  await openW(pv, ws3.id);
  await pv.locator(`.qcard[data-item="${k2.id}"] [data-settled=refused]`).waitFor();
  await openT(pv, 'Second server test');
  await pv.locator(`.qcard[data-item="${rq2.id}"] [data-settled]`, { hasText: 'Answered on the phone' }).waitFor();
  must(true, 'after a reload every label comes back from the relay');
  await pv.setViewportSize({ width: 390, height: 844 });
  await pv.screenshot({ path: OUT + '/feed-thread-390.png' });
  await pv.locator('[data-back]').click();
  await pv.screenshot({ path: OUT + '/feed-list-390.png' });
  must(await pv.locator('#b-conn').getByText('Live').isVisible(), 'the connection state is in words at phone width too');
  await TAB(pv, 'tickets');
  must(await pv.locator('.short-group[aria-label=Working] .short-row', { hasText: 'Second server test' }).isVisible(), 'the answered ticket moved from Needs you to Working in the list');
  await pv.setViewportSize({ width: 1280, height: 800 });
  // a tie (ORCH-5371): the relay took this browser's Yes, the computer's answer stands: the card names that one only
  await openT(pv, 'Second server test');
  const rq3 = await wsV2(ws3, { to: 'person', chat: chatB, ticket: tB, seq: ++seqB, kind: 'request', subtype: 'question', summary: 'Which colour?', request: { options: [{ id: 'red', label: 'Red' }, { id: 'blue', label: 'Blue' }], respondents: ['human:owner'], question_id: 'q3' } });
  const tieCard = pv.locator(`.qcard[data-item="${rq3.id}"]`);
  await tieCard.getByRole('button', { name: 'Red' }).click();
  await tieCard.locator('[data-chosen]', { hasText: 'Red' }).waitFor();
  await wsV2(ws3, { to: 'person', chat: chatB, ticket: tB, reply_to: rq3.id, kind: 'state', subtype: 'item', state: { of: rq3.id, value: 'answered', where: 'workspace', by: 'orch', rev: 2, at: nowZ(), reason: 'The answer that counts: Blue' } });
  await tieCard.getByText('The answer that counts: Blue').waitFor();
  must((await tieCard.locator('[data-settled]').innerText()) === 'Answered in the workspace' && (await tieCard.locator('[data-chosen]').count()) === 0, 'a tie: the card names the answer that counts, no longer this browser\'s own');
  await tieCard.scrollIntoViewIfNeeded(); // answered, it stands at its place in the ticket chat, no longer at the top
  await pv.screenshot({ path: OUT + '/tie-1280.png' });
  // sign out: the stream closes, the key is gone
  await pv.locator('.b-me > summary').click();
  await pv.locator('[data-signout]').click();
  await pv.locator('[data-signout-yes]').click();
  await pv.getByRole('heading', { name: 'You are signed out' }).waitFor();
  must((await pv.evaluate(() => new Promise((ok) => { const r = indexedDB.open('orch.relay.keys', 1); r.onupgradeneeded = () => r.result.createObjectStore('k'); r.onsuccess = () => { const q = r.result.transaction('k').objectStore('k').count(); q.onsuccess = () => ok(q.result); }; r.onerror = () => ok(-1); }))) === 0, 'sign-out removed the key (since ORCH-4142 the whole store is deleted)');
  must((await pv.evaluate(() => new Promise((ok) => { const r = indexedDB.open('orch.relay.feed', 1); r.onupgradeneeded = () => r.result.createObjectStore('k'); r.onsuccess = () => { const q = r.result.transaction('k').objectStore('k').count(); q.onsuccess = () => ok(q.result); }; r.onerror = () => ok(-1); }))) === 0, 'sign-out removed the feed kept in this browser');
  await pctx.close();

  // ---- a long feed (ORCH-3341): 12 000 items, mostly read marks of other devices, each page slow as on the real
  // relay. The list shows within 2 s with a loading state before it, the feed is read behind it, and the next open
  // asks only for what came after the place this browser kept.
  const lou = await makePerson('Lou', { [ws3.id]: 'member' });
  const LONG = 12000, PAGE = 200, chatL = chatOf(ws3.id, 'general');
  const longItem = (n) => ({ cursor: 'L' + n, workspace_name: 'Orch Dev', message: n === LONG ? { schema: 'orch.msg/2', id: 'm_long_last', from: ws3.id, to: 'person', chat: chatL, created_at: nowZ(), kind: 'message', subtype: 'note', summary: 'The last item of the long feed.' } : { schema: 'orch.msg/2', id: 'm_long_' + n, from: 'ph_other' + (n % 7), to: ws3.id, chat: chatL, created_at: nowZ(), kind: 'state', subtype: 'read', via: { by: 'phone' }, state: { reader: 'human:ph_other' + (n % 7), read_up_to: 0, at: nowZ() } } });
  const feedAsks = [];
  const lctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const pl = await lctx.newPage();
  globalThis.PG = pl;
  pl.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
  pl.on('pageerror', (e) => errors.push(String(e)));
  await pl.route(/\/v1\/feed\?/, async (r) => {
    const after = new URL(r.request().url()).searchParams.get('after');
    feedAsks.push(after || '');
    const from = after ? Number(after.slice(1)) : 0;
    const items = []; for (let n = from + 1; n <= Math.min(LONG, from + PAGE); n++) items.push(longItem(n));
    await new Promise((ok) => setTimeout(ok, 500));
    await r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items, next: items.length ? items[items.length - 1].cursor : after, more: from + PAGE < LONG }) }).catch(() => {});
  });
  await pl.route('**/v1/feed/live', (r) => new Promise(() => {})); // a stream that stays open and sends nothing
  await webSignIn(pl, lou, { land: false });
  const t0 = Date.now();
  await pl.locator('#b-list [aria-busy=true], #b-list .b-row').first().waitFor();
  await pl.locator('#b-list .b-row').first().waitFor({ timeout: 2000 });
  const firstMs = Date.now() - t0;
  must(firstMs <= 2000, 'a 12 000 item feed: the list shows ' + firstMs + ' ms after the sign-in came back (at most 2 s)');
  must(await pl.locator('[data-feed-loading]').isVisible(), 'while the rest of the feed is read the list says Loading messages');
  await pl.screenshot({ path: OUT + '/long-feed-loading-1280.png' });
  // a reload halfway: the place saved so far is used, and the list still says it is loading (it is not complete)
  await pl.waitForTimeout(4500);
  const before = feedAsks.length;
  feedAsks.length = 0;
  await pl.reload();
  await pl.locator('#b-list .b-row').first().waitFor({ timeout: 2000 });
  must(await pl.locator('[data-feed-loading]').isVisible(), 'a reload halfway through still says Loading messages');
  await pl.locator('.x-chat[data-open-chat="' + ws3.id + '"]', { hasText: 'The last item of the long feed.' }).waitFor({ timeout: 60000 });
  await pl.locator('[data-feed-loading]').waitFor({ state: 'detached' });
  must(before >= 2 && feedAsks[0] !== '' && feedAsks.length < LONG / PAGE, 'after the reload the feed went on from the saved place ' + feedAsks[0] + ' (' + before + ' + ' + feedAsks.length + ' pages), up to its last item');
  await pl.waitForTimeout(3500); // the kept place is written a moment after the last page
  feedAsks.length = 0;
  const t1 = Date.now();
  await pl.reload();
  await pl.locator('.x-chat[data-open-chat="' + ws3.id + '"]', { hasText: 'The last item of the long feed.' }).waitFor({ timeout: 2000 });
  const againMs = Date.now() - t1;
  must(againMs <= 2000, 'the next open shows the list and the last line from the kept feed in ' + againMs + ' ms');
  await pl.waitForTimeout(800);
  must(feedAsks.length === 1 && feedAsks[0] === 'L' + LONG, 'the next open asks only for what came after the kept place: ' + feedAsks.join(','));
  await pl.screenshot({ path: OUT + '/long-feed-again-1280.png' });
  // until the workspaces are there the list shows its loading state, at every width
  let holdWs = true;
  await pl.route('**/v1/phone/workspaces', async (r) => { while (holdWs) await new Promise((ok) => setTimeout(ok, 50)); await r.continue().catch(() => {}); });
  for (const [w, h] of [[1280, 800], [1920, 1080], [390, 844]]) {
    await pl.setViewportSize({ width: w, height: h });
    holdWs = true;
    await pl.reload();
    await pl.locator('#b-list [aria-busy=true] .skeleton').first().waitFor();
    await pl.screenshot({ path: OUT + '/long-feed-skeleton-' + w + '.png' });
    holdWs = false;
    await pl.locator('#b-list .b-row').first().waitFor();
  }
  must(true, 'before the list is there it shows a loading state (1280, 1920, 390)');
  await pl.unroute('**/v1/phone/workspaces');
  await lctx.close();
  globalThis.PG = page;
  // phone width
  const p2 = await (await browser.newContext({ viewport: { width: 390, height: 844 }, storageState: await ctx.storageState() })).newPage();
  await p2.goto(PUB + '/app');
  await TAB(p2, 'tickets');
  await p2.locator('.short-row', { hasText: 'Spring newsletter' }).first().waitFor();
  await p2.screenshot({ path: OUT + '/list-390.png' });
  await openT(p2, 'Spring newsletter');
  await p2.locator('.msg-row .thread-line-text', { hasText: 'I read your notes' }).waitFor();
  await p2.screenshot({ path: OUT + '/thread-390.png' });
  // Cut by the admin: the next start shows the signed-out page. The page leaves the app first: an open page's own
  // poll or live stream can see the cut before a reload, end the session itself and the reload then starts as a
  // plain sign-in (the red ci run 50262228430).
  await page.goto('about:blank');
  must((await admin('POST', '/admin/api/browsers/' + d.j.phone_id + '/signout')).s === 204, 'admin signed the browser out');
  await page.goto(PUB + '/app');
  await page.getByRole('heading', { name: 'This browser was signed out' }).waitFor();
  must(true, 'cut browser shows signed out');
  await page.screenshot({ path: OUT + '/cut-1280.png' });
  const real = errors.filter((e) => !/Failed to load resource: the server responded with a status of (401|410|422|500|503)/.test(e)); must(real.length === 0, 'no script or content-rule errors (expected 401/410 of the cut and used steps and the faked 422/500/503 aside): ' + real.join(' | '));
  await oneFilledPerPage(browser, 'data');
  await browser.close();
})().catch(async (e) => { console.error('FAIL', e); if (globalThis.PG) { await globalThis.PG.screenshot({ path: OUT + '/fail.png' }); console.error('TEXT', (await globalThis.PG.locator('.toasts').innerText().catch(() => ''))); } process.exit(1); });
