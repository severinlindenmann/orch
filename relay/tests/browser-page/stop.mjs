// Stop and Continue of a working helper in the web app (ORCH-5928), clicked through at 320, 390, 430, 1280 and 1920 on a local test
// relay with a stand-in for the workspace: the Stop names the run the page shows and carries the browser's key; a workspace whose
// computer is off gets it later; after the stop, Continue is a text on the ticket; an older workspace shows no Stop.
// Run it with run.sh next to it (ONLY=stop). Pictures go to OUT.
import { createRequire } from 'module';
const require = createRequire(process.env.PW_DIR + '/');
const { chromium } = require('playwright');
import headless from '../../../e2e/headless.cjs'; // the keychain options (ORCH-615)
import crypto from 'crypto';
import { makePerson, webSignIn } from './signin.mjs';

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
const T = 't_photos1';
const chat = (ws) => 'c_' + sha(ws.id + '/' + T).slice(0, 16);
async function post(ws, m) {
  const r = await fetch(PUB + '/v1/messages', { method: 'POST', headers: wsH(ws), body: JSON.stringify({ schema: 'orch.msg/2', id: rid('m_'), from: ws.id, to: 'person', chat: chat(ws), created_at: nowZ(), ...m }) });
  if (r.status >= 300) throw new Error('send ' + r.status + ' ' + (await r.text()));
}
let rev = 0;
const page_ = (ws, more) => post(ws, { kind: 'state', subtype: 'ticket', ticket: { id: T, key: 'PIL-58', owner: ws.id }, state: { rev: ++rev, at: nowZ(), ticket_view: { title: 'Rename the product photos', status: 'active', running: true, checklist: [{ text: 'List the photos', done: true }, { text: 'Rename them', done: false }], done: 1, total: 2, history_tail: [], attachments: [], ...more } } });
const says = (ws, of, value, more) => post(ws, { kind: 'state', subtype: 'item', ticket: { id: T, key: 'PIL-58', owner: ws.id }, state: { of, value, rev: ++rev, at: nowZ(), where: 'phone', ...more } });
const inbox = async (ws) => { const x = await (await fetch(PUB + '/v1/inbox', { headers: wsH(ws) })).json(); return (x.items || x).map((i) => i.message || i); };
const stops = async (ws) => (await inbox(ws)).filter((m) => m.subtype === 'stop_ticket');

const a = await admin('POST', '/admin/api/workspaces', { name: 'Pilatus', description: 'd', tags: ['x'] });
const ws = { id: a.id || a.workspace.id, token: a.token };
const me = await (await fetch(PUB + '/v1/whoami', { headers: wsH(ws) })).json();
must(me.serves.includes('stop_ticket'), 'the relay says it serves the Stop');
await fetch(PUB + '/v1/me', { method: 'PATCH', headers: wsH(ws), body: JSON.stringify({ msg: { versions: [1, 2], actions: ['message', 'start_ticket', 'stop_ticket'] } }) });
await admin('PUT', `/admin/api/workspaces/${ws.id}/web-app`, { on: true });
const jonas = await makePerson('Jonas', { [ws.id]: 'owner' });

const browser = await headless.launch(chromium, {});
try {
  // an address of its own (like history.mjs): the relay takes 20 sign-in starts per address in 10 minutes, and all
  // scripts of run.sh share one relay
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, extraHTTPHeaders: { 'X-Forwarded-For': '192.0.2.42' } });
  const pg = await ctx.newPage(), errors = [];
  pg.setDefaultTimeout(10000); pg.on('pageerror', (e) => errors.push(String(e)));
  await webSignIn(pg, jonas);
  const row = pg.locator('#b-thread [data-stop-row]'), shown = (s) => pg.locator(`#b-thread [data-stop-row=${s}]`).waitFor();
  const pictures = async (name) => {
    for (const [w, h] of [[320, 700], [390, 844], [430, 932], [1920, 1080], [1280, 800]]) {
      await pg.setViewportSize({ width: w, height: h }); await pg.waitForTimeout(250);
      must(!(await pg.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1)), `${w}: ${name}: no sideways scroll`);
      const b = await row.locator('button').count() ? await row.locator('button').boundingBox() : null;
      if (b) must(b.height >= (w < 720 ? 40 : 32) && b.x + b.width <= w, `${w}: ${name}: the button fits (${Math.round(b.width)}x${Math.round(b.height)})`);
      await pg.screenshot({ path: `${OUT}/stop-${name}-${w}.png` });
    }
  };
  await post(ws, { kind: 'message', subtype: 'note', ticket: { id: T, key: 'PIL-58', owner: ws.id }, summary: 'I start with the list.' }); // a ticket shows once it has a message
  await page_(ws, {});
  await pg.locator('.x-filter [data-tab=tickets]:visible, #tabbar [data-tab=tickets]:visible').first().click();
  await pg.locator(`[data-open-ticket="${ws.id}/${T}"]`).click();
  await pg.locator('#b-thread .x-ticks li').first().waitFor();
  must((await row.count()) === 0, 'an older workspace names no run: no Stop');

  await page_(ws, { run: { id: 'r_first01', since: nowZ(), doing: 'Renames photos' } });
  await shown('working');
  must(/Renames photos · since \d\d:\d\d.* · on Pilatus/.test(await row.innerText()), 'what the helper does, since when and where');
  await pictures('working');
  await row.getByRole('button', { name: 'Stop' }).click();
  const [cmd] = await waitFor(async () => { const l = await stops(ws); return l.length && l; }, 'the Stop reaches the workspace');
  must(cmd.command.run === 'r_first01' && cmd.chat === chat(ws) && !!cmd.envelope, 'it names the run, stands in the ticket\'s chat and carries the browser\'s key');
  await shown('stopping'); await pictures('stopping');
  must((await pg.locator('#b-thread .qcard').count()) === 0, 'a Stop is no card in the chat');
  await says(ws, cmd.id, 'allowed'); await says(ws, cmd.id, 'started'); await says(ws, cmd.id, 'finished');
  await page_(ws, { running: false, light: true });
  await shown('stopped');
  must(/Stopped at \d\d:\d\d[^]*What is done stays done\./.test(await row.innerText()), 'stopped, and what stays');
  must(!/Working/.test(await pg.locator('.b-thread-h:visible').first().innerText()), 'the top of the ticket does not say Working any more');
  await pictures('stopped');
  await row.getByRole('button', { name: 'Continue' }).click();
  await waitFor(async () => (await inbox(ws)).some((m) => ((m.body && m.body.text) || m.summary) === 'Continue'), 'Continue reaches the ticket as a text');
  await row.waitFor({ state: 'detached' });
  must(true, 'after Continue the row is gone');

  // the next run; the computer goes off: the browser hears that the workspace was last seen long ago
  await page_(ws, { run: { id: 'r_second1', since: nowZ(), doing: 'Renames photos' } });
  await shown('working');
  await pg.route('**/v1/phone/workspaces*', async (r) => {
    const x = await r.fetch(), j = await x.json(), old = new Date(Date.now() - 3600e3).toISOString();
    for (const w of j.workspaces || j.items || j) { w.last_seen = old; w.online = false; }
    return r.fulfill({ response: x, json: j });
  });
  await pg.reload();
  await pg.locator(`[data-open-ticket="${ws.id}/${T}"]`).first().click().catch(() => {});
  await shown('working');
  await row.getByRole('button', { name: 'Stop' }).click();
  await shown('waiting');
  must((await row.innerText()).includes('Will stop when the computer is back.'), 'the computer is off: it says when it stops');
  await pictures('computer-off');
  const last = (await waitFor(async () => { const l = await stops(ws); return l.length === 2 && l; }, 'the second Stop waits for the workspace')).pop();
  must(last.command.run === 'r_second1', 'the waiting Stop names the second run');
  await says(ws, last.id, 'refused', { reason: 'You may only read here' });
  await shown('again');
  must((await row.innerText()).includes('You may only read here'), 'a Stop that is not allowed says why');
  await pictures('not-stopped');
  must(!errors.length, 'no page errors: ' + errors.join(' | '));
} catch (e) { must(false, String(e.message || e).split('\n').slice(0, 4).join(' ')); } finally { await browser.close(); }
if (bad) { console.error(bad + ' failed'); process.exit(1); }
console.log('stop: every check passed');
