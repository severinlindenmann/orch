// The web app's screens (ORCH-4141, draft A "Messenger"): a local test relay with real data from two workspaces,
// a person signed in with a relay account, every screen at 1280 and 390 (and 1920 for the main ones), and what each
// screen does: answer in place in Needs you, write your own answer, a review card with pictures and a comment, a
// ticket's steps and results, New ticket, Settings (mute, shared computer) and the install row per browser.
// Run it with run.sh next to it (ONLY=screens). Pictures go to OUT.
import { createRequire } from 'module';
const require = createRequire(process.env.PW_DIR + '/');
const { chromium } = require('playwright');
import headless from '../../../e2e/headless.cjs'; // the keychain options (ORCH-615)
import crypto from 'crypto';
import fs from 'fs';
import { makePerson, webSignIn } from './signin.mjs';
import { makeSnap } from './snap.mjs';
const PUB = process.env.PUB, ADM = process.env.ADM, TOK = process.env.ADMIN_TOKEN, OUT = process.env.OUT;
const log = (...a) => console.log(...a);
const must = (c, m) => { if (!c) { console.error('FAIL: ' + m); process.exit(1); } else log('ok  ' + m); };
async function admin(method, path, body) {
  const r = await fetch(ADM + path, { method, headers: { 'X-Orch-Admin': TOK, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  return { s: r.status, j: r.status === 204 ? null : await r.json() };
}
const rid = (p) => p + Array.from({ length: 16 }, () => 'abcdefghijklmnopqrstuvwxyz0123456789'[Math.floor(Math.random() * 36)]).join('');
const ago = (min) => new Date(Date.now() - min * 60000).toISOString().replace(/\.\d+Z$/, 'Z');
async function wsSend(ws, msg, at) {
  const m = { schema: 'orch.msg/1', id: rid('m_'), from: ws.id, created_at: at || ago(0), ...msg };
  const r = await fetch(PUB + '/v1/messages', { method: 'POST', headers: { 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token, 'Content-Type': 'application/json' }, body: JSON.stringify(m) });
  if (r.status >= 300) throw new Error('send ' + r.status + ' ' + (await r.text()));
  return m.id;
}
async function wsV2(ws, m, at) {
  const full = { schema: 'orch.msg/2', id: rid('m_'), from: ws.id, created_at: at || ago(0), ...m };
  const r = await fetch(PUB + '/v1/messages', { method: 'POST', headers: { 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token, 'Content-Type': 'application/json' }, body: JSON.stringify(full) });
  if (r.status >= 300) throw new Error('v2 send ' + r.status + ' ' + (await r.text()));
  return full;
}
async function wsCall(ws, method, path) { return (await fetch(PUB + path, { method, headers: { 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token } })).json(); }
async function wsBlob(ws, bytes) {
  const r = await fetch(PUB + '/v1/blobs', { method: 'POST', headers: { 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token, 'Content-Type': 'application/octet-stream' }, body: bytes });
  return r.json();
}
async function inboxOf(ws) { const x = await wsCall(ws, 'GET', '/v1/inbox'); return (x.items || x).map((i) => i.message || i); }
async function newWs(name) {
  const a = await admin('POST', '/admin/api/workspaces', { name, description: 'd', tags: ['x'] });
  const ws = { id: a.j.id || a.j.workspace?.id, token: a.j.token, name };
  await wsCall(ws, 'GET', '/v1/whoami'); // marks it online
  must((await admin('PUT', `/admin/api/workspaces/${ws.id}/web-app`, { on: true })).s === 200, name + ': web app on');
  return ws;
}
const step = (text, done) => ({ text, done });

// Pictures for the results and the review card: real PNGs (the draft's own shots when they are there, else a tiny one).
const DRAFTS = process.env.DRAFT_SHOTS || '';
function png(name) {
  const p = DRAFTS && DRAFTS + '/' + name;
  if (p && fs.existsSync(p)) return fs.readFileSync(p);
  return Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==', 'base64');
}

(async () => {
  const dev = await newWs('orch development');
  const office = await newWs('Altyca office');
  const max = await makePerson('Severin', { [dev.id]: 'owner', [office.id]: 'member' });

  const browser = await headless.launch(chromium, {});
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await ctx.newPage();
  const errors = [];
  page.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) errors.push(m.text()); });
  page.on('pageerror', (e) => errors.push(String(e)));
  // UX checklist, the parts a program can see (B2, H5, H7, I1): no sideways scroll, at most one filled button, every
  // target at least 24 px, one visible h1
  const uxOf = (pg) => pg.evaluate(() => {
    const seen = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && !el.closest('[hidden], dialog:not([open])'); };
    const all = (q) => [...document.querySelectorAll(q)].filter(seen);
    const small = all('button, a[href], input:not([type=hidden]):not(.sr-only), select, textarea, summary').filter((el) => { const r = (el.matches('input[type=checkbox], input[type=radio]') && el.closest('label') || el).getBoundingClientRect(); return (r.width < 24 || r.height < 24) && !el.closest('.x-log a, p a'); }).map((el) => (el.getAttribute('aria-label') || el.textContent || el.className).trim().slice(0, 30) + ' ' + Math.round(el.getBoundingClientRect().width) + 'x' + Math.round(el.getBoundingClientRect().height));
    return { sideways: document.documentElement.scrollWidth > innerWidth + 1, primaries: all('.btn.primary').map((b) => b.textContent.trim()), small, h1: all('h1').length };
  });
  const uxCheck = async (pg, name) => {
    const u = await uxOf(pg);
    must(!u.sideways && u.primaries.length <= 1 && !u.small.length && u.h1 === 1, `UX ${name}: no sideways scroll, ${u.primaries.length} filled button (${u.primaries.join(', ')}), small targets: ${u.small.join(' | ') || 'none'}, h1 ${u.h1}`);
  };
  const shot = async (name, full) => { await page.waitForTimeout(250); await page.screenshot({ path: `${OUT}/${name}.png`, fullPage: !!full }); if (!full) { await snap(name); await uxCheck(page, name); } };
  // SNAP=<folder>: also keep the page's HTML of the main screens for the mockup (snap.mjs)
  const snap = makeSnap(page, { 'signin-1280': 'signin', 'home-chat-1280': 'index', 'ticket-1280': 'ticket', 'needs-1280': 'needs', 'new-1280': 'new', 'settings-1280': 'settings', 'not-accepted-1280': 'not-accepted', 'paused-list-1280': 'tickets-paused', 'paused-ticket-1280': 'ticket-paused' });

  // ---- sign in: the shared-computer choice is on the sign-in screen ----
  await page.goto(PUB + '/app');
  await page.getByRole('heading', { name: 'Sign in to orch' }).waitFor();
  must(await page.getByLabel('This is a shared computer').isVisible(), 'sign-in offers This is a shared computer');
  await shot('signin-1280');
  await page.setViewportSize({ width: 390, height: 844 }); await shot('signin-390'); await page.setViewportSize({ width: 1280, height: 800 });
  await webSignIn(page, max);
  // the phones sign in now too: a device sees the texts that came after it signed in (relay updates rule)
  const iphone = await browser.newContext({ viewport: { width: 390, height: 844 }, userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1', isMobile: true, hasTouch: true });
  const p2 = await iphone.newPage();
  p2.on('pageerror', (e) => errors.push(String(e)));
  await webSignIn(p2, max);
  const android = await browser.newContext({ viewport: { width: 390, height: 844 }, userAgent: 'Mozilla/5.0 (Linux; Android 15; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36', isMobile: true, hasTouch: true });
  const p3 = await android.newPage();
  await webSignIn(p3, max);
  // ---- real data: tickets with steps, results and chat; questions; a review card with three pictures ----
  const shotA = png('home-390.png'), shotB = png('thread-390.png'), shotC = png('ticket-390.png');
  const [bA, bB, bC] = [await wsBlob(dev, shotA), await wsBlob(dev, shotB), await wsBlob(dev, shotC)];
  const viewDraft = { title: 'Web app draft', status: 'review', running: false, agent: 'Claude', done: 3, total: 4,
    checklist: [step('Compare the phone app and the browser app', true), step('Write the proposal', true), step('Build three drafts to pick from', true), step('Build the draft you pick', false)],
    history_tail: [{ at: ago(200), who: 'Severin', role: 'person', text: 'Make the web app feel like the phone app, please.', chat: true, id: 'm_hist000000000001' }, { at: ago(90), who: 'Claude', role: 'agent', text: 'The three drafts are ready. Draft A is the closest to the phone app.', chat: true, id: 'm_hist000000000002' }],
    attachments: [{ kind: 'image', id: 'a_000000000001', rev: bA.sha256, title: 'Draft A on a phone', blob_id: bA.blob_id, name: 'draft-a.png', size: bA.size, at: ago(95) }, { kind: 'pr', id: 'a_000000000002', rev: '1', title: 'Web app proposal', url: 'https://github.com/severinlindenmann/orch/pull/5107', label: 'GitHub · Pull request', at: ago(94) }] };
  await wsSend(dev, { to: 'phones', type: 'text', ticket: 't_draft1', key: 'ORCH-4137', body: { text: 'The three drafts are ready to look at.', update: { kind: 'result', title: 'Web app draft' }, ticket_view: viewDraft } }, ago(90));
  await wsSend(dev, { to: 'phones', type: 'question', ticket: 't_draft1', key: 'ORCH-4137', body: { question_id: 'q1', title: 'Web app draft', text: 'Three drafts of the web app', options: [], recommended: null, digest: 'a'.repeat(64),
    card: { kind: 'choice', title: 'Three drafts of the web app', why: 'Three ways the web app can look in a browser.', then: 'The helper builds the one you pick.', ok_label: 'Use this one', preview: { type: 'options', options: [{ id: 'A', title: 'A · Messenger', text: 'Chats first, like the phone app', preview: { type: 'img', src: { file: 0 }, alt: 'Draft A' } }, { id: 'B', title: 'B · Needs you first', preview: { type: 'img', src: { file: 1 }, alt: 'Draft B' } }, { id: 'C', title: 'C · Workspace rooms', preview: { type: 'img', src: { file: 2 }, alt: 'Draft C' } }] } },
    card_files: [{ blob_id: bA.blob_id, name: 'draft-a.png', size: bA.size, sha256: bA.sha256, mime: 'image/png' }, { blob_id: bB.blob_id, name: 'draft-b.png', size: bB.size, sha256: bB.sha256, mime: 'image/png' }, { blob_id: bC.blob_id, name: 'draft-c.png', size: bC.size, sha256: bC.sha256, mime: 'image/png' }] } }, ago(88));
  const viewLaptops = { title: 'Price check for the new laptops', status: 'active', running: true, done: 1, total: 3, checklist: [step('Find three offers', true), step('Compare the prices with the school discount', false), step('Send the list as a PDF', false)], history_tail: [], attachments: [] };
  await wsSend(dev, { to: 'phones', type: 'text', ticket: 't_laptop', key: 'ORCH-4120', body: { text: 'I compared the three laptops for the office: ThinkPad T14 CHF 1,249.00, MacBook Air 13 CHF 1,099.00, Dell Latitude 5450 CHF 1,180.00.', update: { kind: 'note', title: 'Price check for the new laptops' }, ticket_view: viewLaptops } }, ago(20));
  await wsSend(dev, { to: 'phones', type: 'question', ticket: 't_laptop', key: 'ORCH-4120', body: { question_id: 'q1', title: 'Price check for the new laptops', text: 'Which price list should I use?', options: ['October list', 'November list'], recommended: 'October list' } }, ago(8));
  await wsSend(dev, { to: 'phones', type: 'question', ticket: 't_laptop', key: 'ORCH-4120', body: { question_id: 'q2', title: 'Price check for the new laptops', text: 'Order the docking stations too?', options: ['Yes', 'No'], recommended: 'Yes' } }, ago(6));
  // the workspace's own chat (no ticket) on the one feed
  await fetch(PUB + '/v1/me', { method: 'PATCH', headers: { 'X-Orch-Workspace': dev.id, Authorization: 'Bearer ' + dev.token, 'Content-Type': 'application/json' }, body: JSON.stringify({ msg: { versions: [1, 2] } }) });
  const general = 'c_' + crypto.createHash('sha256').update(dev.id + '/general').digest('hex').slice(0, 16);
  await wsV2(dev, { to: 'person', chat: general, kind: 'message', subtype: 'note', summary: 'Good morning. Two things wait for you today.' }, ago(30));
  const viewInvoice = { title: 'Monthly invoice run', status: 'active', running: true, done: 3, total: 5, checklist: [step('Read the hours', true), step('Make the invoices', true), step('Check the totals', true), step('Send them', false), step('File the copies', false)], history_tail: [], attachments: [] };
  await wsSend(office, { to: 'phones', type: 'text', ticket: 't_invoice', key: 'ALT-88', body: { text: 'Checked the totals of 14 invoices.', update: { kind: 'working', title: 'Monthly invoice run' }, ticket_view: viewInvoice } }, ago(40));
  const viewDone = { title: 'Heating service offer', status: 'done', running: false, done: 2, total: 2, checklist: [step('Ask for an offer', true), step('Send it to you', true)], history_tail: [], attachments: [] };
  await wsSend(office, { to: 'phones', type: 'text', ticket: 't_heater', key: 'ALT-80', body: { text: 'The offer for the heating service is in, CHF 1,240.00.', update: { kind: 'result', title: 'Heating service offer' }, ticket_view: viewDone } }, ago(60 * 26));

  await page.reload();
  await page.locator('.x-chat', { hasText: 'orch development' }).waitFor({ timeout: 20000 });
  await page.locator('.x-chat', { hasText: 'Needs you 3' }).waitFor({ timeout: 20000 });
  must(true, 'Chats: one row per workspace, orch development shows Needs you 3');
  await page.locator('#b-thread .b-thread-h', { hasText: 'orch development' }).waitFor();
  await page.getByRole('button', { name: 'Which price list should I use?' }).count();
  await page.locator('#b-thread .qcard', { hasText: 'Which price list should I use?' }).waitFor();
  must(true, 'the chat shows the ticket questions as cards');
  must(await page.locator('#b-thread .x-own').first().isVisible(), '"Write your own" is a button next to the choices');
  await shot('home-chat-1280');
  await page.setViewportSize({ width: 1920, height: 1080 }); await shot('home-chat-1920'); await page.setViewportSize({ width: 1280, height: 800 });

  // ---- the phone ----
  await p2.reload();
  const s2 = async (name, full) => {
    await p2.waitForTimeout(250); await p2.screenshot({ path: `${OUT}/${name}.png`, fullPage: !!full });
    if (full) return;
    await uxCheck(p2, name);
    // the same screen at 320 (reflow, H9): nothing runs out sideways
    await p2.setViewportSize({ width: 320, height: 700 }); await p2.waitForTimeout(150);
    must(!(await uxOf(p2)).sideways, `UX ${name} at 320: no sideways scroll`);
    await p2.setViewportSize({ width: 390, height: 844 });
  };
  await p2.locator('.x-chat', { hasText: 'orch development' }).waitFor({ timeout: 20000 });
  must(await p2.locator('#tabbar').isVisible(), 'phone: the bottom bar Chats, Tickets, Needs you, Settings');
  must(await p2.locator('.x-install', { hasText: 'Tap Share, then Add to Home Screen' }).isVisible(), 'install row on iPhone Safari: the Share line, no Install button');
  must(await p2.locator('.x-install [data-install-go]').count() === 0, 'install row on iPhone Safari: no Install button');
  await s2('home-390');
  await p2.locator('.x-chat', { hasText: 'orch development' }).click();
  await p2.locator('#b-thread .b-thread-h', { hasText: 'orch development' }).waitFor();
  must(!(await p2.locator('#tabbar').isVisible()), 'phone: an open chat takes the whole screen');
  await s2('chat-390'); await s2('chat-390-full', true);
  await p2.getByRole('button', { name: 'Back to chats' }).click();
  await p2.locator('#tabbar [data-tab=tickets]').click();
  await p2.locator('.short-row', { hasText: 'Web app draft' }).waitFor();
  await s2('tickets-390');
  await p2.locator('.short-row', { hasText: 'Web app draft' }).click();
  await p2.locator('#b-thread .x-ticks').waitFor();
  await s2('ticket-390'); await s2('ticket-390-full', true);
  await p2.getByRole('button', { name: 'Back to tickets' }).click();
  await p2.locator('#tabbar [data-tab=needs]').click();
  await p2.locator('#b-list h1', { hasText: 'Needs you' }).waitFor();
  await s2('needs-390');
  await p2.locator('#tabbar [data-tab=settings]').click();
  await p2.locator('#b-thread h1', { hasText: 'Settings' }).waitFor();
  must(await p2.locator('#tabbar').isVisible(), 'phone: Settings keeps the bottom bar');
  await s2('settings-390'); await s2('settings-390-full', true);
  await p2.locator('#tabbar [data-tab=chats]').click();
  await p2.getByRole('button', { name: 'New ticket' }).click();
  await p2.locator('#b-thread h1', { hasText: 'New ticket' }).waitFor();
  await s2('new-390'); await s2('new-390-full', true);
  // ---- Tickets ----
  await page.locator('.x-filter [data-tab=tickets]').click();
  await page.locator('.short-group', { hasText: 'Needs you' }).waitFor();
  const groups = await page.locator('.short-group .x-group-h strong').allTextContents();
  must(groups.join(',') === 'Needs you,Working,Done', 'Tickets: groups Needs you, Working, Done (' + groups.join(',') + ')');
  await page.locator('.short-row', { hasText: 'Web app draft' }).click();
  await page.locator('#b-thread .x-review').waitFor();
  await page.locator('#b-thread .x-review img.x-pic').first().waitFor({ timeout: 10000 });
  must((await page.locator('#b-thread .x-review img.x-pic').count()) === 3, 'ticket: the review card shows its three pictures');
  must(await page.locator('#b-thread .x-ticks li').count() === 4, 'ticket: four steps');
  must(await page.locator('#b-thread .result-card').count() === 2, 'ticket: two results');
  must(await page.locator('#b-thread .x-log', { hasText: 'Make the web app feel like the phone app' }).count() === 1, 'ticket: the ticket chat');
  await shot('ticket-1280'); await shot('ticket-1280-full', true);
  await page.setViewportSize({ width: 1920, height: 1080 }); await shot('ticket-1920'); await page.setViewportSize({ width: 1280, height: 800 });
  // ORCH-5921: opening a ticket does not turn its news on, an own line does, one tap ends it, on every device
  must(await page.locator('[data-news]').count() === 0, 'news: opening a ticket does not turn them on');
  await page.locator('#b-thread [data-composer] [name=text]').fill('How far are you?');
  await page.locator('#b-thread [data-composer] button[type=submit]').click();
  await page.locator('[data-news] button', { hasText: 'News on' }).waitFor({ timeout: 15000 });
  must(await page.locator('[data-news]', { hasText: 'Until it is done and you have seen it, or 7 days after your last line.' }).count() === 1, 'news: an own line turns them on, and the row says until when');
  await shot('ticket-news-1280');
  await page.setViewportSize({ width: 1920, height: 1080 }); await shot('ticket-news-1920'); await page.setViewportSize({ width: 1280, height: 800 });
  await page.locator('[data-news] button').focus(); await shot('ticket-news-focus-1280');
  await p2.reload(); await p2.locator('#tabbar [data-tab=tickets]').click();
  await p2.locator('.short-row', { hasText: 'Web app draft' }).click();
  await p2.locator('[data-news] button', { hasText: 'News on' }).waitFor({ timeout: 15000 });
  await s2('ticket-news-390');
  await page.locator('[data-news] button').click();
  await page.locator('[data-news] button', { hasText: 'News off' }).waitFor();
  await shot('ticket-news-off-1280');
  await page.locator('[data-news] button').click();
  await page.locator('[data-news] button', { hasText: 'News on' }).waitFor();
  await page.locator('[data-news] button').click();
  await page.locator('[data-news] button', { hasText: 'News off' }).waitFor();
  await page.locator('.x-filter [data-tab=chats]').click(); await page.locator('.x-chat', { hasText: 'orch development' }).click();
  await page.locator('.x-filter [data-tab=tickets]').click(); await page.locator('.short-row', { hasText: 'Web app draft' }).click();
  await page.locator('#b-thread .x-review').waitFor();
  must(await page.locator('[data-news]').count() === 0, 'news: off stays off, the row is gone once the ticket was left');
  // a comment is needed for Ask for changes; Use this one needs a pick
  await page.locator('#b-thread .x-review').getByRole('button', { name: 'Use this one' }).click();
  await page.getByText('Pick one first.').waitFor();
  await page.locator('#b-thread .x-draft', { hasText: 'A · Messenger' }).click();
  await page.locator('#b-thread [data-comment]').fill('Keep the bottom bar as on the phone.');
  await page.locator('#b-thread .x-review').getByRole('button', { name: 'Use this one' }).click();
  await page.locator('#b-thread .x-review[data-phase=sent]').waitFor();
  const ans = (await inboxOf(dev)).find((m) => m.type === 'answer' && m.body.verdict);
  must(ans && ans.body.verdict.verdict === 'ok' && ans.body.verdict.picked === 'A' && ans.body.verdict.note.words.text === 'Keep the bottom bar as on the phone.', 'review card: verdict ok, picked A, the comment went with it');

  // ---- Needs you: answer in place, and write your own ----
  await page.locator('.x-filter [data-tab=needs]').click();
  await page.locator('#b-list .qcard', { hasText: 'Which price list should I use?' }).waitFor();
  await shot('needs-1280');
  const pane = await page.locator('#b-thread h1').textContent();
  await page.locator('#b-list .qcard', { hasText: 'Which price list' }).getByRole('button', { name: /October list/ }).click();
  await page.getByText('Answer sent.').waitFor();
  must((await page.locator('#b-thread h1').textContent()) === pane, 'Needs you answers in place: the open pane did not change');
  await page.locator('#b-list .qcard', { hasText: 'Order the docking stations' }).getByRole('button', { name: 'Write your own' }).click();
  await page.locator('#b-list textarea[name=text]').fill('Only for the two ThinkPads.');
  await page.locator('#b-list').getByRole('button', { name: 'Send answer' }).click();
  // The "Answer sent." of the answer before stays on screen for 5 s, so it is no proof that this answer went
  // out: the inbox was read before the answer arrived in 2 merge queue groups on 22 Dec (ORCH-4837). Wait for
  // the answer itself.
  let own;
  for (const end = Date.now() + 10000; !own && Date.now() < end; own || await new Promise((r) => setTimeout(r, 200))) {
    own = (await inboxOf(dev)).find((m) => m.type === 'answer' && m.body.answer === 'Only for the two ThinkPads.');
  }
  must(!!own, 'Write your own: the typed answer reached the workspace');
  await page.locator('#b-list .empty-state', { hasText: 'Nothing waits for you' }).waitFor({ timeout: 20000 });
  must(true, 'Needs you is empty once everything is answered');

  // ---- New ticket ----
  await page.getByRole('button', { name: 'New ticket' }).first().click();
  await page.locator('#b-thread h1', { hasText: 'New ticket' }).waitFor();
  await page.locator('#new-text').fill('Check the prices of three monitors for the office.');
  await shot('new-1280');
  await page.locator('[data-new] .pick-row', { hasText: 'Altyca office' }).click();
  await page.locator('[data-new] .segmented label', { hasText: 'The helper finishes by itself' }).click();
  await page.getByRole('button', { name: 'Start ticket' }).click();
  await page.getByText('Sent to Altyca office.').waitFor();
  const topic = (await inboxOf(office)).find((m) => m.type === 'text' && m.body.text === 'Check the prices of three monitors for the office.');
  must(topic && !topic.ticket && topic.body.human_review === false, 'New ticket: sent to the picked workspace, no ticket, the helper finishes by itself');
  await page.locator('#b-thread .b-thread-h', { hasText: 'Altyca office' }).waitFor();

  // ---- a text the workspace does not accept says so, with the reason; a stopped helper shows as Paused (ORCH-6737) ----
  await wsSend(office, { to: 'phones', type: 'text', reply_to: topic.id, body: { general: true, text: 'The workspace did not accept it: Chrome on Mac is not tied to a person yet; the owner ties it in Settings, People.' } });
  await page.locator('#b-thread [data-refused]', { hasText: 'Not accepted' }).waitFor({ timeout: 20000 });
  must(true, 'Not accepted: the bubble says so and the reason stands under it');
  await shot('not-accepted-1280');
  await page.setViewportSize({ width: 390, height: 844 }); await shot('not-accepted-390');
  await page.setViewportSize({ width: 1920, height: 1080 }); await shot('not-accepted-1920');
  await page.setViewportSize({ width: 1280, height: 800 });
  await wsSend(office, { to: 'phones', type: 'text', ticket: 't_flyer1', key: 'ALT-90', body: { text: 'Status: ready', update: { kind: 'note', title: 'Flyer for the fair' }, ticket_view: { title: 'Flyer for the fair', status: 'ready', started: true, running: false, done: 1, total: 3, checklist: [step('Collect the texts', true), step('Lay out the flyer', false), step('Send it to the printer', false)], history_tail: [], attachments: [] } } });
  await page.locator('.x-filter [data-tab=tickets]').click(); // the news arrives on the open page
  await page.locator('.short-row', { hasText: 'Flyer for the fair' }).locator('.short-fact', { hasText: 'the helper stopped' }).waitFor({ timeout: 20000 });
  must(true, 'Tickets: a stopped helper is Paused, not Working');
  await shot('paused-list-1280');
  await page.locator('.short-row', { hasText: 'Flyer for the fair' }).click();
  await page.locator('#b-thread .b-thread-h .badge', { hasText: 'Paused' }).waitFor();
  await shot('paused-ticket-1280');
  await page.setViewportSize({ width: 390, height: 844 }); await shot('paused-ticket-390');
  await page.setViewportSize({ width: 1920, height: 1080 }); await shot('paused-ticket-1920');
  await page.setViewportSize({ width: 1280, height: 800 });

  // ---- the account menu closes with Escape and with a click beside it (ORCH-6737) ----
  const menuOpen = () => page.locator('.b-me').evaluate((d) => d.open);
  await page.locator('.b-me summary').click();
  await page.keyboard.press('Escape');
  must(!(await menuOpen()), 'Account menu: Escape closes it');
  await page.locator('.b-me summary').click();
  await page.locator('#b-thread h1').click();
  must(!(await menuOpen()), 'Account menu: a click beside it closes it');

  // ---- Settings: mute, the shared computer ----
  await page.locator('.b-me summary').click();
  await page.getByRole('button', { name: 'Settings' }).click();
  await page.locator('#b-thread h1', { hasText: 'Settings' }).waitFor();
  await page.locator('[data-set=speak]').waitFor();
  await shot('settings-1280'); await shot('settings-1280-full', true);
  await page.locator('[data-fold=settings-ws] summary').click();   // the workspaces stand behind one line (ORCH-6362)
  await page.locator(`[data-mute="${office.id}"]`).selectOption('1h');
  await page.getByText('Muted.').waitFor();
  const shared = page.getByRole('switch', { name: 'This is a shared computer' });
  must((await shared.getAttribute('aria-checked')) === 'false', 'Settings: not a shared computer yet');
  await shared.click();
  await page.getByText('Nothing is kept on this computer now.', { exact: false }).waitFor();
  const me = await page.evaluate(async () => (await fetch('/app/me', { headers: { 'X-Orch-App': '1' } })).json()); // asked by the page: a request beside it leaves the Secure cookie out over http
  must(me.shared === true, 'Settings: This is a shared computer is on at the relay too');
  const kept = await page.evaluate(() => localStorage.getItem('orch.app.web'));
  must(kept === null, 'shared computer: this browser no longer marks itself as kept');
  await page.getByRole('switch', { name: 'This is a shared computer' }).click();
  await page.getByText('keeps your messages again', { exact: false }).waitFor();

  // ---- the install row per browser ----
  await page.locator('.x-filter [data-tab=chats]').click();
  must(await page.locator('.x-install').count() === 0, 'install row: none on a desktop browser that offered no install prompt');
  await page.evaluate(() => { const e = new Event('beforeinstallprompt'); e.prompt = async () => {}; e.userChoice = Promise.resolve({ outcome: 'accepted' }); window.dispatchEvent(e); });
  await page.locator('.x-install [data-install-go]').waitFor();
  must(await page.locator('.x-install', { hasText: 'Share' }).count() === 0, 'install row: an Install button where the browser offers it, no Share line');
  await shot('install-1280');

  // an Android phone: the Install button once Chrome offers it, never the Share line
  await p3.reload();
  await p3.locator('.x-chat').first().waitFor({ timeout: 20000 });
  must(await p3.locator('.x-install').count() === 0, 'Android: no row before Chrome offers install');
  await p3.evaluate(() => { const e = new Event('beforeinstallprompt'); e.prompt = async () => {}; e.userChoice = Promise.resolve({ outcome: 'accepted' }); window.dispatchEvent(e); });
  await p3.locator('.x-install [data-install-go]').waitFor();
  must(await p3.locator('.x-install', { hasText: 'Share' }).count() === 0, 'Android: the Install button, no Share line');
  await p3.screenshot({ path: `${OUT}/install-android-390.png` });

  // ---- empty: a person whose workspaces have the web app off ----
  const quiet = await newWs('Quiet workspace');
  must((await admin('PUT', `/admin/api/workspaces/${quiet.id}/web-app`, { on: false })).s === 200, 'Quiet workspace: web app off');
  const anna = await makePerson('Nora', { [quiet.id]: 'member' });
  const p4 = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage();
  await webSignIn(p4, anna);
  await p4.getByText('No workspace is open for the web app yet').first().waitFor({ timeout: 20000 });
  must(await p4.locator('#tabbar [data-needs-count]').isHidden(), 'empty: no Needs you number');
  await p4.screenshot({ path: `${OUT}/empty-1280.png` });
  await p4.setViewportSize({ width: 390, height: 844 }); await p4.screenshot({ path: `${OUT}/empty-390.png` });

  // ---- empty: a new person without a workspace reads why, the same on every tab (ORCH-6781) ----
  const p5 = await (await browser.newContext({ viewport: { width: 1280, height: 800 } })).newPage();
  await webSignIn(p5, await makePerson('Lea', {}));
  await p5.locator('.empty-state').first().waitFor({ timeout: 20000 });
  await p5.screenshot({ path: `${OUT}/no-workspace-1280.png` });
  await p5.setViewportSize({ width: 390, height: 844 }); await p5.screenshot({ path: `${OUT}/no-workspace-390.png` });
  await p5.setViewportSize({ width: 1280, height: 800 });
  for (const tab of ['chats', 'tickets', 'needs', 'start']) {
    await p5.locator(`.x-filter [data-tab=${tab}]`).click();
    must(await p5.locator('.empty-state', { hasText: 'No workspace yet' }).count() === 1, `no workspace: ${tab} says the relay admin gives one`);
  }

  must(errors.length === 0, 'no script errors' + (errors.length ? ': ' + errors.join(' | ') : ''));
  await browser.close();
  log('screens: all checks passed');
})().catch((e) => { console.error('FAIL: ' + (e && e.stack || e)); process.exit(1); });
