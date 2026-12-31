// Needs you as one walk (ORCH-6361) on a local test relay: the picture of a result on its card, why an answer is
// suggested, the bar that leads to the next one, and what an empty list shows. Run it with run.sh (ONLY=needswalk).
// Pictures at 1280, 1920, 390 and 320 go to OUT; SNAP=<folder> writes the mockup pages.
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

const REASON = 'The old files carry a time of day; DATE would lose it.';

(async () => {
  const a = await admin('POST', '/admin/api/workspaces', { name: 'Data team', description: 'd', tags: ['x'] });
  const ws = { id: a.j.id || a.j.workspace.id, token: a.j.token }, H = { 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token };
  await fetch(PUB + '/v1/whoami', { headers: H });
  must((await admin('PUT', `/admin/api/workspaces/${ws.id}/web-app`, { on: true })).s === 200, 'web app on');
  const T = {
    chart: { id: 't_chart1', key: 'DAT-1', title: 'Chart of the sales per region' },
    type: { id: 't_types1', key: 'DAT-2', title: 'Read the old export files' },
    work: { id: 't_works1', key: 'DAT-3', title: 'Compare the two price lists' },
    done: { id: 't_dones1', key: 'DAT-4', title: 'Names of the regions in one list' },
  };
  let n = 0;
  const send = async (t, type, sec, body) => {
    const m = { schema: 'orch.msg/1', id: `m_needwalk${String(++n).padStart(8, '0')}`, from: ws.id, created_at: new Date(Date.now() - sec * 1000).toISOString().replace(/\.\d+Z$/, 'Z'), to: 'phones', type, ticket: t.id, key: t.key, body };
    const r = await fetch(PUB + '/v1/messages', { method: 'POST', headers: { ...H, 'Content-Type': 'application/json' }, body: JSON.stringify(m) });
    if (r.status >= 300) throw new Error('send ' + r.status + ' ' + (await r.text()));
  };
  const step = (text, done) => ({ text, done });
  const view = (t, status, more) => ({ title: t.title, status, running: status === 'active', done: 0, total: 0, checklist: [], history_tail: [], attachments: [], ...more });

  const browser = await headless.launch(chromium, {});
  // the page's clock stands near noon, so what was finished minutes ago is "today" also when this runs over midnight
  const east = 12 - new Date().getUTCHours(), timezoneId = east ? `Etc/GMT${east > 0 ? '-' : '+'}${Math.abs(east)}` : 'Etc/UTC';
  const page = await (await browser.newContext({ timezoneId, viewport: { width: 1280, height: 800 }, extraHTTPHeaders: { 'X-Forwarded-For': '192.0.2.65' } })).newPage();
  const errors = []; page.on('pageerror', (e) => errors.push(String(e)));
  // the result: a small chart, drawn here
  await page.setContent('<svg xmlns="http://www.w3.org/2000/svg" width="640" height="400"><rect width="640" height="400" fill="white"/><rect x="80" y="160" width="100" height="200" fill="teal"/><rect x="270" y="80" width="100" height="280" fill="teal"/><rect x="460" y="220" width="100" height="140" fill="teal"/></svg>');
  const png = await page.locator('svg').screenshot();
  const up = await (await fetch(PUB + '/v1/blobs', { method: 'POST', headers: { ...H, 'Content-Type': 'application/octet-stream' }, body: png })).json();
  const pic = { kind: 'image', id: 'a_000000000001', rev: up.sha256, title: 'Sales per region', blob_id: up.blob_id, name: 'chart.png', size: png.length, at: new Date(Date.now() - 60000).toISOString().replace(/\.\d+Z$/, 'Z') };

  const snap = makeSnap(page, { 'needswalk-1-needs': 'needs-result', 'needswalk-2-next': 'ticket-next', 'needswalk-3-nothing': 'needs-nothing' });
  const shot = async (name) => {
    for (const [w, h] of [[1920, 1080], [390, 844], [320, 700], [1280, 800]]) {
      await page.setViewportSize({ width: w, height: h }); await page.waitForTimeout(250);
      await page.screenshot({ path: `${OUT}/${name}-${w}.png` });
      must(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `${name} ${w}: nothing sideways`);
    }
    await snap(name);
  };
  await webSignIn(page, await makePerson('Nele', { [ws.id]: 'owner' }));
  await send(T.done, 'text', 300, { text: 'The list is ready.', update: { kind: 'result', title: T.done.title }, ticket_view: view(T.done, 'done', { done: 1, total: 1, checklist: [step('Write the list', true)] }) });
  await send(T.work, 'text', 240, { text: 'Comparing now.', update: { kind: 'working', title: T.work.title }, ticket_view: view(T.work, 'active', { done: 1, total: 3, checklist: [step('Read both lists', true), step('Mark what changed', false), step('Write the summary', false)] }) });
  await send(T.type, 'text', 200, { text: 'Reading the files.', update: { kind: 'working', title: T.type.title }, ticket_view: view(T.type, 'active', {}) });
  await send(T.type, 'question', 120, { question_id: 'q1', title: T.type.title, text: 'Which type should the column "created" get?', options: ['TIMESTAMP', 'DATE'], recommended: 'TIMESTAMP', because: REASON });
  await send(T.chart, 'question', 30, { question_id: 'review-1', title: T.chart.title, text: 'Is this done?', options: ['accept', 'changes'], review: true, digest: '1'.repeat(64) });
  await send(T.chart, 'text', 20, { text: 'The chart is drawn.', update: { kind: 'result', title: T.chart.title }, ticket_view: view(T.chart, 'review', { done: 1, total: 1, checklist: [step('Draw it', true)], attachments: [pic], away: [], files_total: 1 }) });
  await page.reload();

  const list = page.locator('#b-list'), thread = page.locator('#b-thread'), bar = page.locator('[data-next-bar]');
  await page.locator('.x-filter [data-tab=needs]').click();
  await list.locator('[data-one-result] img').waitFor({ timeout: 20000 });
  must(await list.locator('[data-one-result]').count() === 1, 'the picture of the result stands on its card');
  must((await list.locator('[data-because]').allInnerTexts()).join() === 'Suggested: TIMESTAMP. ' + REASON, 'and why TIMESTAMP is suggested, once');
  await shot('needswalk-1-needs');
  await list.locator('[data-one-result] [data-view]').click();
  await page.locator('.x-view-pic').waitFor({ timeout: 20000 });
  must(true, 'a click on the picture opens it in full');
  await page.reload(); await page.locator('.x-filter [data-tab=tickets]').click();
  await list.locator('.short-row', { hasText: T.chart.title }).click();
  await thread.locator('.x-review [data-verdict=ok]').waitFor({ timeout: 20000 });
  must(await bar.count() === 0, 'no bar before an answer');
  await thread.locator('.x-review [data-verdict=ok]').click();
  await bar.waitFor({ timeout: 20000 });
  must(/1 more needs you/.test(await bar.innerText()) && (await bar.innerText()).includes(T.type.title), 'after Accept the bar names the next one: ' + (await bar.innerText()).replace(/\n+/g, ' | '));
  must(await thread.locator('.sys-line', { hasText: 'You accepted this' }).count() === 1, 'and the chat keeps one line');
  await shot('needswalk-2-next');
  await bar.getByRole('button', { name: 'Next' }).click();
  await thread.locator('[data-because]').waitFor({ timeout: 20000 });
  must(await bar.count() === 0, 'Next opens it, the bar is gone');
  // the x closes the bar for good
  await send(T.work, 'question', 0, { question_id: 'q2', title: T.work.title, text: 'Leave out the old prices?', options: ['Yes', 'No'], recommended: 'Yes' });
  await list.locator('.short-row', { hasText: T.work.title }).locator('.badge', { hasText: 'Needs you' }).waitFor({ timeout: 20000 });
  await thread.getByRole('button', { name: 'TIMESTAMP' }).click();
  await bar.waitFor({ timeout: 20000 });
  await bar.getByRole('button', { name: 'Close' }).click();
  await page.waitForTimeout(1500);
  must(await bar.count() === 0, 'the x closes it');
  await list.locator('.short-row', { hasText: T.work.title }).click();
  await thread.getByText('Leave out the old prices?').first().waitFor({ timeout: 20000 });
  must(await thread.locator('[data-because]').count() === 0, 'a suggestion without a reason has no line');
  await thread.getByRole('button', { name: 'Yes' }).click();
  await page.locator('.x-filter [data-tab=needs]').click();
  await list.getByText('Nothing waits for you').waitFor({ timeout: 20000 });
  must(await bar.count() === 0, 'nothing is left: no bar');
  const idle = (await list.locator('[data-idle]').allInnerTexts()).join('\n');
  must(/Working now/.test(idle) && idle.includes('Data team · Working · step 2 of 3: Mark what changed'), 'an empty list says what is worked on: ' + idle.replace(/\n+/g, ' | '));
  must(/Finished today/.test(idle) && idle.includes(T.done.title), 'and what was finished today');
  await shot('needswalk-3-nothing');
  await list.locator('[data-idle] .short-row', { hasText: T.done.title }).click();
  await thread.getByText('The list is ready.').first().waitFor({ timeout: 20000 });
  must(!errors.length, 'no page error ' + errors.join(' | '));
  await browser.close();
})().catch((e) => { console.error('FAIL: ' + (e.stack || e)); process.exit(1); });
