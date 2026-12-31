// What the web app shows after an update, clicked through at 390 and 1280 on a local test relay (ORCH-5602, 5399, 5400,
// 5459, 5462): a light ticket update keeps the tasks and files; a workspace the person got later shows its open question
// in the same session; a text in a group shows once; another person's line is not shown as mine; the click that puts
// something live says so; a text written in a group without a connection waits in the room. The icon count is in
// install.mjs. Run it with run.sh next to it (ONLY=updates). Pictures go to OUT.
import { createRequire } from 'module';
const require = createRequire(process.env.PW_DIR + '/');
const { chromium } = require('playwright');
import headless from '../../../e2e/headless.cjs'; // the keychain options (ORCH-615)
import crypto from 'crypto';
import { makePerson, webSignIn, browserOf } from './signin.mjs';

const PUB = process.env.PUB, ADM = process.env.ADM, TOK = process.env.ADMIN_TOKEN, OUT = process.env.OUT;
// every check runs, so one run names all that is wrong; a step that cannot go on is one failure
let bad = 0;
const must = (c, m) => { if (c) console.log('ok  ' + m); else { bad += 1; console.error('FAIL: ' + m); } };
let PG = null;
const part = async (name, f) => {
  try { await f(); } catch (e) {
    must(false, name + ': ' + String(e.message || e).split('\n')[0]);
    if (PG) { await PG.screenshot({ path: `${OUT}/updates-failed-${name.replace(/\W+/g, '-')}.png` }).catch(() => {}); await PG.context().setOffline(false); await PG.setViewportSize({ width: 1280, height: 800 }); }
  }
};
const admin = async (method, path, body) => {
  const r = await fetch(ADM + path, { method, headers: { 'X-Orch-Admin': TOK, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  if (r.status >= 300) throw new Error(method + ' ' + path + ' ' + r.status + ' ' + (await r.text()));
  return r.status === 204 ? null : r.json();
};
const sha = (s) => crypto.createHash('sha256').update(s).digest('hex');
const rid = (p) => p + Array.from({ length: 16 }, () => 'abcdefghijklmnopqrstuvwxyz0123456789'[Math.floor(Math.random() * 36)]).join('');
const nowZ = () => new Date().toISOString().replace(/\.\d+Z$/, 'Z');
const wsH = (ws) => ({ 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token, 'Content-Type': 'application/json' });
async function post(ws, msg) {
  const m = { id: rid('m_'), from: ws.id, created_at: nowZ(), ...msg };
  const r = await fetch(PUB + '/v1/messages', { method: 'POST', headers: wsH(ws), body: JSON.stringify(m) });
  if (r.status >= 300) throw new Error('send ' + r.status + ' ' + (await r.text()));
  return m;
}
const v1 = (ws, m) => post(ws, { schema: 'orch.msg/1', to: 'phones', ...m });
let seq = 0;
const v2 = (ws, tid, m) => post(ws, { schema: 'orch.msg/2', to: 'person', chat: 'c_' + sha(ws.id + '/' + (tid || 'general')).slice(0, 16), ...(tid ? { ticket: { id: tid, key: 'UP-1', owner: ws.id } } : {}), ...(m.kind === 'state' ? {} : { seq: ++seq }), ...m });
const question = (ws, tid, summary) => v2(ws, tid, { kind: 'request', subtype: 'question', summary, request: { options: [{ id: 'a', label: 'Yes', recommended: true }, { id: 'b', label: 'No' }], respondents: ['human:owner'], question_id: 'q' + (seq + 1) } });
const inboxOf = async (ws) => { const x = await (await fetch(PUB + '/v1/inbox', { headers: wsH(ws) })).json(); return (x.items || x).map((i) => i.message || i); };
const waitFor = async (fn, what, ms = 15000) => { const end = Date.now() + ms; for (;;) { const v = await fn(); if (v) return v; if (Date.now() > end) throw new Error('timed out: ' + what); await new Promise((r) => setTimeout(r, 200)); } };
const webApp = (ws, on) => admin('PUT', `/admin/api/workspaces/${ws.id}/web-app`, { on });
async function workspace(name, on = true) {
  const a = await admin('POST', '/admin/api/workspaces', { name, description: 'd', tags: ['x'] });
  const ws = { id: a.id || a.workspace?.id, token: a.token, name };
  await fetch(PUB + '/v1/whoami', { headers: wsH(ws) }); // online
  await fetch(PUB + '/v1/me', { method: 'PATCH', headers: wsH(ws), body: JSON.stringify({ msg: { versions: [1, 2], actions: ['message'] } }) });
  if (on) await webApp(ws, true);
  return ws;
}
async function pairPhone(person, name) {
  const d = await admin('POST', '/admin/api/phones', { name, kind: 'phone', person: person.id });
  const r = await fetch(PUB + '/v1/phone/pair', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ code: /code=([^&]+)/.exec(d.link)[1], name }) });
  const j = await r.json();
  return { id: j.phone_id, token: j.token };
}
async function devNote(dev, ws, summary) {
  const m = { schema: 'orch.msg/2', id: rid('m_'), from: dev.id, to: ws.id, chat: 'c_' + sha(ws.id + '/general').slice(0, 16), created_at: nowZ(), kind: 'message', subtype: 'note', summary };
  const r = await fetch(PUB + '/v1/phone/messages', { method: 'POST', headers: { 'X-Orch-Phone': dev.id, Authorization: 'Bearer ' + dev.token, 'Content-Type': 'application/json' }, body: JSON.stringify(m) });
  if (r.status >= 300) throw new Error('phone note ' + r.status + ' ' + (await r.text()));
}

const browser = await headless.launch(chromium, {});
try {
  const desk = await workspace('Offer desk');
  const print = await workspace('Print shop', false); // Noa has a right, the web app is switched on later
  const lab = await workspace('Lab notes'); // the web app is on, Noa gets a right later
  const noa = await makePerson('Noa', { [desk.id]: 'owner', [print.id]: 'owner' });
  const ben = await makePerson('Ben', { [desk.id]: 'owner' });
  const noaPhone = await pairPhone(noa, 'Noa phone'), benPhone = await pairPhone(ben, 'Ben phone');

  // an address of its own, as history.mjs: the relay takes 20 sign-in starts per address in ten minutes, and run.sh's earlier parts use them
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, extraHTTPHeaders: { 'X-Forwarded-For': '192.0.2.66' } });
  const page = await ctx.newPage(), errors = [];
  page.setDefaultTimeout(8000);
  PG = page;
  page.on('pageerror', (e) => errors.push(String(e)));
  await webSignIn(page, noa);
  const me = await browserOf(noa);
  const phone = () => page.setViewportSize({ width: 390, height: 844 });
  const wide = () => page.setViewportSize({ width: 1280, height: 800 });
  const tab = (k) => page.locator(`.x-filter [data-tab=${k}]:visible, #tabbar [data-tab=${k}]:visible`).first().click();
  const lineOf = (text) => page.locator('#b-thread .thread-line', { has: page.getByText(text, { exact: true }) });
  // whose line it is, as the page shows it: mine, the name over it, or missing
  const whose = async (text) => { const l = lineOf(text); if (!(await l.count())) return 'missing'; return / mine\b/.test(await l.first().getAttribute('class')) ? 'mine' : l.first().locator('.msg-from').textContent({ timeout: 1000 }).catch(() => 'no name'); };
  // the same check at both widths, with a picture of each
  const both = async (name, check) => {
    for (const [w, set] of [[390, phone], [1280, wide]]) {
      await set(); await page.waitForTimeout(250);
      await check(w);
      must(!(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1)), `${w}: ${name}: no sideways scroll`);
      await page.screenshot({ path: `${OUT}/updates-${name}-${w}.png` });
    }
  };
  const openTicket = async (id) => { await tab('tickets'); await page.locator(`[data-open-ticket="${desk.id}/${id}"]`).click({ timeout: 15000 }); };

  // ---- 1. a light ticket update (ORCH-5602), a ticket of the feed and one of the old format ----
  const fullView = (title) => ({ title, status: 'active', running: false, checklist: [{ text: 'Compare the prices', done: true }, { text: 'Write the offer', done: false }], done: 1, total: 2, history_tail: [], attachments: [{ kind: 'link', title: 'Price list', url: 'https://example.com/prices', at: nowZ() }] });
  const lightView = (title) => ({ light: true, title, status: 'active', running: true });
  const whole = async (w) => must((await page.locator('#b-thread .x-ticks li').count()) === 2 && (await page.locator('#b-thread .result-card').count()) === 1, `${w}: the ticket still has its tasks and its file after a light update`);
  await part('light update, feed', async () => {
    const state = (rev, ticket_view) => v2(desk, 't_feed01', { kind: 'state', subtype: 'ticket', state: { rev, at: nowZ(), ticket_view } });
    await v2(desk, 't_feed01', { kind: 'message', subtype: 'note', summary: 'The offer is on its way.' });
    await state(5, fullView('Offer for Meier'));
    await openTicket('t_feed01');
    await page.locator('#b-thread .x-ticks li').first().waitFor();
    await state(6, lightView('Offer for Meier AG'));
    await page.getByRole('heading', { name: 'Offer for Meier AG', level: 1 }).waitFor();
    await both('light-feed', whole);
  });
  await part('read mark', async () => {
    let tries = 0;
    await page.route('**/v1/feed/messages', (r) => (r.request().postDataJSON().subtype === 'read' && ++tries === 1 ? r.abort() : r.continue()));
    await v2(desk, 't_feed01', { kind: 'message', subtype: 'note', summary: 'The prices are in.' });
    await waitFor(() => tries >= 2, 'the read mark goes out again', 20000);
    must(true, 'a read mark that did not get through goes out again');
    await page.unroute('**/v1/feed/messages');
  });
  await part('light update, old format', async () => {
    const send = (text, title, view) => v1(desk, { type: 'text', ticket: 't_old001', key: 'UP-2', body: { text, update: { kind: 'note', title }, ticket_view: view } });
    await send('Started.', 'Offer for Keller', fullView('Offer for Keller'));
    await openTicket('t_old001');
    await page.locator('#b-thread .x-ticks li').first().waitFor();
    await send('A helper works on it.', 'Offer for Keller AG', lightView('Offer for Keller AG'));
    await page.getByRole('heading', { name: 'Offer for Keller AG', level: 1 }).waitFor();
    await both('light-old', whole);
    await page.reload();
    await openTicket('t_old001');
    await page.getByText('A helper works on it.').first().waitFor();
    await page.waitForTimeout(500);
    await whole('after a reload');
  });

  // ---- 2. a workspace that came later (ORCH-5602): its question is older than the place the browser kept ----
  const later = async (ws, what, give) => {
    const words = 'May ' + ws.name + ' order paper?';
    await question(ws, 't_later1', words);
    await v2(desk, 't_feed01', { kind: 'message', subtype: 'note', summary: 'Newer than ' + ws.name });
    await openTicket('t_feed01');
    await page.getByText('Newer than ' + ws.name).first().waitFor();
    await give();
    await tab('needs');
    await page.locator('#b-list').getByText(words).waitFor({ timeout: 25000 }); // the list is read every 10 s
    must(true, `${what}: its open question shows in the same session`);
    must(/1/.test(await page.locator('[data-needs-count]').textContent()), `${what}: Needs you counts it`);
    await page.locator('#b-list').getByRole('button', { name: 'Yes' }).click();
    await waitFor(async () => (await inboxOf(ws)).some((m) => m.subtype === 'answer'), 'the answer reaches ' + ws.name);
    must(true, `${what}: it can be answered there`);
  };
  await part('a right given later', () => later(lab, 'a right given later', () => admin('PATCH', '/admin/api/people/' + noa.id, { workspaces: { [desk.id]: 'owner', [print.id]: 'owner', [lab.id]: 'owner' } })));
  await part('web app switched on later', () => later(print, 'the web app switched on later', () => webApp(print, true)));

  // ---- 3. another person's line (ORCH-5459) ----
  await part('another person', async () => {
    await devNote(noaPhone, desk, 'Noa wrote this on the phone');
    await new Promise((ok) => setTimeout(ok, 1100)); // times are whole seconds: the newest line is Ben's
    await devNote(benPhone, desk, 'Ben wrote this on the phone');
    await tab('chats');
    await page.locator(`[data-open-chat="${desk.id}"]`).click();
    await lineOf('Ben wrote this on the phone').waitFor();
    must(/Someone else: Ben wrote/.test(await page.locator(`[data-open-chat="${desk.id}"]`).textContent()), "the chat list does not say You for another person's line");
    await both('other-person', async (w) => {
      const a = await whose('Noa wrote this on the phone'), b = await whose('Ben wrote this on the phone');
      must(a === 'mine', `${w}: what I wrote on my phone is mine (${a})`);
      must(b === 'Someone else', `${w}: what another person wrote is not mine (${b})`);
    });
  });

  await part('a typed name', async () => {
    const at = nowZ(), said = (x) => ({ at, who: 'Owner', role: 'person', chat: true, ...x });
    await v1(desk, { type: 'text', ticket: 't_typed1', key: 'UP-4', body: { text: 'Two people wrote on the dashboard.', update: { kind: 'note', title: 'Offer for Anna' }, ticket_view: { ...fullView('Offer for Anna'), history_tail: [said({ name: 'Anna', text: 'Anna typed her name' }), said({ text: 'Written without a name' })] } } });
    await openTicket('t_typed1');
    await lineOf('Anna typed her name').waitFor();
    await both('typed-name', async (w) => {
      const a = await whose('Anna typed her name'), b = await whose('Written without a name');
      must(a === 'Anna · not signed in', `${w}: a line with a typed name carries that name (${a})`);
      must(b === 'mine', `${w}: a line without a name stays mine (${b})`);
    });
  });

  // ---- 4. a group (ORCH-5399, ORCH-5459, ORCH-5462) ----
  let gseq = 0;
  const group = (text, extra = {}) => v1(desk, { type: 'text', ticket: 't_group1', key: 'UP-3', body: { text, group: { id: 'grp_t_group1', host: desk.id, title: 'Plan the launch', seq: ++gseq, members: [{ ws: desk.id, name: 'Offer desk' }, { ws: lab.id, name: 'Lab notes', added_by: 'you', joined_at: nowZ() }] }, ...extra } });
  // the host's copy of a person's text to every device: quiet, with the text it came from (chat_groups.py _publish)
  const copyOf = (id, from, text) => group(text, { by: 'you', via: 'phone', phone: from, origin: { id, from, at: nowZ() }, echo_of: id, update: { kind: 'note', title: 'Plan the launch' } });
  const write = async (text) => { await page.locator('#b-thread [data-composer] [name=text]').fill(text); await page.locator('#b-thread [data-composer] [type=submit]').click(); };
  const sent = (text) => waitFor(async () => (await inboxOf(desk)).find((m) => m.body && m.body.text === text), 'the host gets: ' + text);
  await part('a group text', async () => {
    await group('When do we start?');
    await tab('chats');
    await page.locator('[data-open-group]').click();
    await write('Monday  works for me.');
    const mine = await sent('Monday  works for me.');
    await copyOf(mine.id, me.id, 'Monday works for me.'); // the host cleans the words
    await copyOf(rid('m_'), benPhone.id, 'Ben says Tuesday.');
    await lineOf('Ben says Tuesday.').waitFor().catch(() => { /* named below */ });
    const count = async () => (await page.locator('#b-thread .msg-row .thread-line-text').allTextContents()).filter((t) => /^Monday\s+works for me\.$/.test(t)).length;
    await both('group', async (w) => {
      must((await count()) === 1, `${w}: my group text shows once (${await count()})`);
      const b = await whose('Ben says Tuesday.');
      must(b === 'Someone else', `${w}: another person in the group shows, and not as me (${b})`);
    });
    await openTicket('t_group1');
    await lineOf('Ben says Tuesday.').first().waitFor();
    must((await count()) === 1, `the ticket's own chat shows it once too (${await count()})`);
  });
  await part('offline in a group', async () => {
    await tab('chats');
    await page.locator('[data-open-group]').click();
    await ctx.setOffline(true);
    await write('Written in the train');
    await page.getByText('No connection. Your text waits here').waitFor();
    const waiting = page.locator('#b-thread .msg-row.mine', { hasText: 'Written in the train' });
    await both('group-offline', async (w) => must((await waiting.locator('[data-queued]').count()) === 1, `${w}: a group text written without a connection waits in the room`));
    await ctx.setOffline(false);
    await page.evaluate(() => window.dispatchEvent(new Event('online')));
    await sent('Written in the train');
    await waitFor(async () => !(await page.locator('#b-thread [data-queued]').count()), 'the waiting mark goes');
    must((await waiting.count()) === 1, 'once it went out it stands there once');
  });

  // ---- 5. the click that puts something live (ORCH-5400) ----
  await part('put it live', async () => {
    const card = { kind: 'link', title: 'New price page', then: 'The helper puts the page online.', ok_label: 'Merge', open: 'https://example.com/pull/12', preview: { type: 'table', cols: ['Page', 'State'], rows: [['Prices', 'ready']] } };
    await v1(desk, { type: 'question', ticket: 't_old001', key: 'UP-2', body: { question_id: 'q1', title: 'Offer for Keller AG', text: 'New price page', options: [], recommended: null, digest: sha('card'), card } });
    await openTicket('t_old001');
    const go = page.locator('#b-thread .x-review .btn.primary');
    await go.waitFor();
    await both('put-live', async (w) => must((await go.textContent()) === 'Put it live', `${w}: the button says Put it live (${await go.textContent()})`));
    await go.click();
    await page.locator('#b-thread .x-review .x-chosen').waitFor();
    const said = (await page.locator('#b-thread .x-review .x-chosen').textContent()).trim();
    must(said === 'Put it live', `after the click it says the same (${said})`);
    const ans = await waitFor(async () => (await inboxOf(desk)).find((m) => m.type === 'answer'), 'the answer reaches the workspace');
    must(ans.body.answer === 'Merge' && ans.body.verdict.verdict === 'ok', 'the workspace gets the card\'s own word, as before: ' + ans.body.answer);
  });
  // ---- 6. signed in again: a new browser for the relay, the group text of the earlier one is still mine, once (ORCH-5399) ----
  await part('a group text after a new sign-in', async () => {
    await page.locator('details.b-me summary').click();
    await page.getByRole('button', { name: 'Sign out' }).first().click();
    await page.locator('#signout').getByRole('button', { name: 'Sign out' }).click();
    await page.getByRole('heading', { name: 'You are signed out' }).waitFor();
    await page.waitForTimeout(1500); // the relay counts whole seconds
    await webSignIn(page, noa, { land: false }); // it opens on the list used last, not always Chats
    await page.locator('body[data-state=app]').waitFor({ timeout: 20000 });
    must((await browserOf(noa)).id !== me.id, 'signed in again: a new browser for the relay');
    await tab('chats');
    await page.locator('[data-open-group]').click();
    await lineOf('Ben says Tuesday.').waitFor();
    const mine = page.locator('#b-thread .thread-line-text').filter({ hasText: /^Monday\s+works for me\.$/ });
    await both('group-again', async (w) => {
      must((await mine.count()) === 1, `${w}: the group text of the earlier browser shows once (${await mine.count()})`);
      must((await whose('Monday works for me.')) === 'mine', `${w}: and it is mine`);
      const bare = await page.locator('#b-thread .msg-row').evaluateAll((l) => l.filter((r) => !r.querySelector('.thread-line-text, .msg-files, .msg-pic, a, button')).length);
      must(bare === 0, `${w}: no empty bubble for a ticket that was opened (${bare})`);
    });
  });
  must(!errors.length, 'no page errors: ' + errors.join(' | '));
} finally { await browser.close(); }
if (bad) { console.error(bad + ' failed'); process.exit(1); }
console.log('updates: every check passed');
