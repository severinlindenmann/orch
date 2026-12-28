// The list of tickets names the step or says that the computer is not reachable; the ticket says it in its head and above the
// message box, with a title of two lines and no row for Add while nobody else takes part; Settings holds the workspaces behind
// one line (ORCH-6362). At 320, 390, 1280 and 1920 on a local test relay.
// Run it with run.sh next to it (ONLY=tickets). Pictures go to OUT.
import { createRequire } from 'module';
const require = createRequire(process.env.PW_DIR + '/');
const { chromium } = require('playwright');
import headless from '../../../e2e/headless.cjs'; // the keychain options (ORCH-615)
import crypto from 'crypto';
import { makePerson, webSignIn } from './signin.mjs';
import { makeSnap } from './snap.mjs';

const PUB = process.env.PUB, ADM = process.env.ADM, TOK = process.env.ADMIN_TOKEN, OUT = process.env.OUT;
let bad = 0;
const must = (c, m) => { if (c) console.log('ok  ' + m); else { bad += 1; console.error('FAIL: ' + m); } };
const sha = (s) => crypto.createHash('sha256').update(s).digest('hex');
const rid = (p) => p + Array.from({ length: 16 }, () => 'abcdefghijklmnopqrstuvwxyz0123456789'[Math.floor(Math.random() * 36)]).join('');
const nowZ = () => new Date().toISOString().replace(/\.\d+Z$/, 'Z');
const admin = async (method, path, body) => {
  const r = await fetch(ADM + path, { method, headers: { 'X-Orch-Admin': TOK, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  if (r.status >= 300) throw new Error(method + ' ' + path + ' ' + r.status + ' ' + (await r.text()));
  return r.status === 204 ? null : r.json();
};
const wsH = (ws) => ({ 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token, 'Content-Type': 'application/json' });
const waitFor = async (fn, what, ms = 15000) => { const end = Date.now() + ms; for (;;) { const v = await fn(); if (v) return v; if (Date.now() > end) throw new Error('timed out: ' + what); await new Promise((r) => setTimeout(r, 200)); } };
const LONG = 'Newsletter to the dealers about the new opening hours in spring and the price list that goes with it';
const T = { works: 't_works01', review: 't_review1' };
let rev = 0;
async function post(ws, t, m) {
  const r = await fetch(PUB + '/v1/messages', { method: 'POST', headers: wsH(ws), body: JSON.stringify({ schema: 'orch.msg/2', id: rid('m_'), from: ws.id, to: 'person', chat: 'c_' + sha(ws.id + '/' + t).slice(0, 16), created_at: nowZ(), ticket: { id: t, key: 'PIL-60', owner: ws.id }, ...m }) });
  if (r.status >= 300) throw new Error('send ' + r.status + ' ' + (await r.text()));
}
async function ticket(ws, t, view) {
  await post(ws, t, { kind: 'message', subtype: 'note', summary: 'I start with the list.' }); // a ticket shows once it has a message
  await post(ws, t, { kind: 'state', subtype: 'ticket', state: { rev: ++rev, at: nowZ(), ticket_view: { checklist: [], history_tail: [], attachments: [], ...view } } });
}
async function newWs(name) {
  const a = await admin('POST', '/admin/api/workspaces', { name, description: 'd', tags: ['x'] });
  const ws = { id: a.id || a.workspace.id, token: a.token, name };
  await fetch(PUB + '/v1/whoami', { headers: wsH(ws) });
  await fetch(PUB + '/v1/me', { method: 'PATCH', headers: wsH(ws), body: JSON.stringify({ msg: { versions: [1, 2], actions: ['message'] } }) });
  await admin('PUT', `/admin/api/workspaces/${ws.id}/web-app`, { on: true });
  return ws;
}
const pil = await newWs('Pilatus'), home = await newWs('Home');
const jonas = await makePerson('Jette', { [pil.id]: 'owner', [home.id]: 'owner' });
const steps = [['Open it', true], ['Read the export file', false], ['Write', false], ['Send', false]].map(([text, done]) => ({ text, done }));

const browser = await headless.launch(chromium, {});
let pg;
try {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, extraHTTPHeaders: { 'X-Forwarded-For': '192.0.2.62' } });
  const errors = []; pg = await ctx.newPage();
  pg.setDefaultTimeout(10000); pg.on('pageerror', (e) => errors.push(String(e)));
  // Home was last there three hours ago
  await pg.route('**/v1/phone/workspaces*', async (r) => {
    const x = await r.fetch(), j = await x.json();
    for (const w of j.workspaces || j.items || j) if (w.id === home.id) { w.last_seen = new Date(Date.now() - 3 * 3600e3).toISOString(); w.online = false; }
    return r.fulfill({ response: x, json: j });
  });
  const snap = makeSnap(pg, { 'not-reachable': 'ticket-not-reachable' });
  await webSignIn(pg, jonas);
  // a new browser gets what is sent from its sign-in on
  for (const ws of [pil, home]) {
    await ticket(ws, T.works, { title: LONG, status: 'active', running: true, run: { id: 'r_first01', since: nowZ(), doing: 'Reads the file' }, checklist: steps, done: 1, total: 4 });
    await ticket(ws, T.review, { title: 'Invoice check', status: 'review', running: false, done: 0, total: 0 });
  }
  const pictures = async (name) => {
    for (const [w, h] of [[320, 700], [390, 844], [1920, 1080], [1280, 800]]) {
      await pg.setViewportSize({ width: w, height: h }); await pg.waitForTimeout(250);
      must(!(await pg.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1)), `${w}: ${name}: no sideways scroll`);
      await pg.screenshot({ path: `${OUT}/tickets-${name}-${w}.png` });
    }
    await snap(name);
  };
  const list = () => pg.locator('.x-filter [data-tab=tickets]:visible, #tabbar [data-tab=tickets]:visible').first().click();
  const row = (ws, t) => pg.locator(`[data-open-ticket="${ws.id}/${t}"]`).first();
  await list();
  await row(home, T.works).waitFor();
  const words = async (ws, t) => (await row(ws, t).innerText()).replace(/\s+/g, ' ');
  // The last state sent: once it is there all the others are. A row without its state counts as working (ORCH-6517).
  await waitFor(async () => (await words(home, T.review)).includes('ready for your look'), 'every ticket shows its state');
  await waitFor(async () => (await words(home, T.works)).includes('Computer not reachable'), 'the row of a computer that is off says so');
  must((await words(pil, T.works)).includes('step 2 of 4: Read the export file'), 'a working ticket names its step: ' + await words(pil, T.works));
  must(!/step 2/.test(await words(home, T.works)), 'the computer is off: no step');
  must(!(await words(home, T.review)).includes('not reachable'), 'another ticket of that computer stays as it is');
  await pictures('list');

  await row(home, T.works).click();
  const head = pg.locator('#b-thread .b-thread-h').first(), note = pg.locator('#b-thread .b-compose').first();
  await head.getByText('Computer not reachable').waitFor();
  must(/Not reachable since .*\d\d:\d\d( [AP]M)?\. It reads your text when it is back\./.test(await note.innerText()), 'above the message box: since when, and when the text is read');
  must((await head.innerText()).includes('Computer not reachable · PIL-60 · Home') && !/Working/.test(await head.innerText()), 'the head says it instead of Working');
  must((await pg.locator('#b-thread .x-ticks').getByText('working on it').count()) === 0, 'and no step is worked on');
  must(!/is working/.test(await pg.locator('#b-thread [data-stop-row]').innerText()), 'the row with Stop does not say that it works');
  await pictures('not-reachable');
  for (const [w, h] of [[390, 844], [1280, 800]]) {
    await pg.setViewportSize({ width: w, height: h }); await pg.waitForTimeout(200);
    const t = await head.locator('h1').evaluate((e) => ({ lines: Math.round(e.getBoundingClientRect().height / parseFloat(getComputedStyle(e).lineHeight)), text: e.textContent }));
    must(t.text === LONG && t.lines <= 2 && (w > 720 || t.lines === 2), `${w}: the title takes up to two lines (${t.lines})`);
  }
  must((await pg.locator('[data-team]').count()) === 0, 'nobody else takes part: no row for Add');

  await pg.setViewportSize({ width: 1280, height: 800 });
  await list(); await row(pil, T.works).click();
  await waitFor(async () => !(await head.innerText()).includes('not reachable'), 'a computer that is there: no word about it');
  must(!/Not reachable/.test(await note.innerText()), 'and none above the message box');

  await pg.locator('.b-me summary').click();
  await pg.getByRole('button', { name: 'Settings' }).click();
  const fold = pg.locator('[data-fold=settings-ws]');
  await fold.waitFor();
  must(/2 workspaces/.test(await fold.innerText()) && !(await pg.locator(`[data-mute="${pil.id}"]`).isVisible()), 'Settings: the workspaces behind one line');
  await pictures('settings');
  await fold.locator('summary').click();
  await pg.locator(`[data-mute="${pil.id}"]`).selectOption('1h');
  await pg.getByText('Muted.').waitFor();
  await waitFor(async () => /1 muted/.test(await fold.innerText()), 'the line says that one is muted');
  must(await pg.locator(`[data-mute="${home.id}"]`).isVisible(), 'the list stays open after a choice');
  await pictures('settings-open');
  must(!errors.length, 'no page errors: ' + errors.join(' | '));
} catch (e) { await pg?.screenshot({ path: `${OUT}/tickets-failed.png` }).catch(() => {}); must(false, String(e.message || e).split('\n').slice(0, 4).join(' ')); } finally { await browser.close(); }
if (bad) { console.error(bad + ' failed'); process.exit(1); }
console.log('tickets: every check passed');
