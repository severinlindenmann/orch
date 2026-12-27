// What a person answered to a result stays in the ticket's chat (ORCH-6358) on a local test relay: a change request as
// their own message, Accept as one quiet line with the time, once, also after a reload. Run it with run.sh
// (ONLY=reviewed). Pictures at 1280, 1920, 390 and 320 go to OUT; SNAP=<folder> writes the mockup page.
import { createRequire } from 'module';
const require = createRequire(process.env.PW_DIR + '/');
const { chromium } = require('playwright');
import headless from '../../../e2e/headless.cjs'; // the keychain options (ORCH-615)
import { makePerson, webSignIn } from './signin.mjs';
import { makeSnap } from './snap.mjs';
const PUB = process.env.PUB, ADM = process.env.ADM, TOK = process.env.ADMIN_TOKEN, OUT = process.env.OUT;
const must = (c, m) => { if (!c) { console.error('FAIL: ' + m); process.exit(1); } else console.log('ok  ' + m); };
async function admin(method, path, body) {
  const r = await fetch(ADM + path, { method, headers: { 'X-Orch-Admin': TOK, 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  return { s: r.status, j: r.status === 204 ? null : await r.json() };
}

(async () => {
  const a = await admin('POST', '/admin/api/workspaces', { name: 'Garden plan', description: 'd', tags: ['x'] });
  const ws = { id: a.j.id || a.j.workspace.id, token: a.j.token }, H = { 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token, 'Content-Type': 'application/json' };
  await fetch(PUB + '/v1/whoami', { headers: H });
  must((await admin('PUT', `/admin/api/workspaces/${ws.id}/web-app`, { on: true })).s === 200, 'web app on');
  const t = { id: 't_beds01', key: 'GAR-1', title: 'Plan the garden beds' };
  let n = 0;
  const send = async (type, min, body) => {
    const m = { schema: 'orch.msg/1', id: `m_reviewed${String(++n).padStart(8, '0')}`, from: ws.id, created_at: new Date(Date.now() - min * 60000).toISOString().replace(/\.\d+Z$/, 'Z'), to: 'phones', type, ticket: t.id, key: t.key, body };
    const r = await fetch(PUB + '/v1/messages', { method: 'POST', headers: H, body: JSON.stringify(m) });
    if (r.status >= 300) throw new Error('send ' + r.status + ' ' + (await r.text()));
  };
  const result = (say, min) => send('text', min, { text: say, update: { kind: 'result', title: t.title }, ticket_view: { title: t.title, status: 'review', running: false, done: 3, total: 3, checklist: [], history_tail: [], attachments: [] } });
  const round = (k) => send('question', 0, { question_id: 'review-' + k, title: t.title, text: 'Is this done?', options: ['accept', 'changes'], review: true, digest: String(k).repeat(64) });

  const browser = await headless.launch(chromium, {});
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 800 }, extraHTTPHeaders: { 'X-Forwarded-For': '192.0.2.64' } })).newPage();
  const errors = []; page.on('pageerror', (e) => errors.push(String(e)));
  const snap = makeSnap(page, { 'reviewed-2-accepted': 'ticket-accepted' });
  const shot = async (name) => {
    for (const [w, h] of [[1920, 1080], [390, 844], [320, 700], [1280, 800]]) {
      await page.setViewportSize({ width: w, height: h }); await page.waitForTimeout(250);
      await page.screenshot({ path: `${OUT}/${name}-${w}.png` });
      must(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `${name} ${w}: nothing sideways`);
    }
    await snap(name);
  };
  await webSignIn(page, await makePerson('Alma', { [ws.id]: 'owner' }));
  await result('The beds are drawn: roses at the wall, herbs by the kitchen.', 4); await round(1);
  await page.reload();
  const thread = page.locator('#b-thread'), open = async () => { await page.locator('.x-filter [data-tab=tickets]').click(); await page.locator('#b-list .short-row', { hasText: t.title }).click(); };
  await open();
  await thread.locator('.x-review [data-comment]').fill('Put the herbs at the wall');
  await thread.getByRole('button', { name: 'Ask for changes' }).click();
  await thread.locator('.x-review [data-verdict=talk]').waitFor({ state: 'detached', timeout: 20000 });
  await page.waitForTimeout(1500); await page.reload(); await open(); await thread.getByText('The beds are drawn').waitFor();
  await page.waitForTimeout(500); await shot('reviewed-1-changes');
  const mine = thread.locator('.msg-row.mine', { hasText: 'Put the herbs at the wall' }), line = thread.locator('.sys-line', { hasText: 'You accepted this' });
  must(await mine.count() === 1, 'after a reload the change request stands there once, as my message');
  await result('Herbs at the wall now, roses by the kitchen.', 0); await round(2);
  const accept = thread.locator('.x-review [data-verdict=ok]');
  await accept.waitFor({ timeout: 20000 }); await accept.click();
  await line.waitFor({ timeout: 20000 });
  must(await thread.locator('.x-review').count() === 0, 'the answered result is no card on top');
  const top = thread.locator('.b-thread-h .badge'); // ORCH-6383: before the workspace has answered
  must((await top.innerText()).trim() === 'Accepted', 'the top of the ticket says Accepted: ' + await top.innerText());
  await page.waitForTimeout(1500); await page.reload(); await open(); await line.waitFor({ timeout: 20000 });
  must(await line.count() === 1 && /You accepted this · \d/.test(await line.innerText()), 'after a reload one line with its time: ' + await line.innerText());
  must(await mine.count() === 1, 'and the change request, still once');
  must((await top.innerText()).trim() === 'Accepted', 'after a reload the top still says Accepted: ' + await top.innerText());
  await shot('reviewed-2-accepted');
  must(!errors.length, 'no page error ' + errors.join(' | '));
  await browser.close();
})().catch((e) => { console.error('FAIL: ' + (e.stack || e)); process.exit(1); });
