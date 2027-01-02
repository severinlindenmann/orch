// The helper's answer while it is written (ORCH-7021, relay-api.md "Live words") on a local test relay: a person
// writes in the General chat, the workspace sends line after line, the page shows them at once as the helper's
// bubble with "Writing…", and the answer itself takes their place. Another person of the same workspace sees
// nothing of it. Run it with run.sh (ONLY=words). Pictures at 1280, 1920, 390 and 320 go to OUT; SNAP=<folder> writes the
// mockup page.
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
const pause = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  const a = await admin('POST', '/admin/api/workspaces', { name: 'Garden plan', description: 'd', tags: ['x'] });
  const ws = { id: a.j.id || a.j.workspace.id, token: a.j.token }, H = { 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token, 'Content-Type': 'application/json' };
  await fetch(PUB + '/v1/whoami', { headers: H });
  must((await admin('PUT', `/admin/api/workspaces/${ws.id}/web-app`, { on: true })).s === 200, 'web app on');
  let n = 0;
  const send = async (path, to, asked, text, live) => {
    const m = { schema: 'orch.msg/1', id: `m_words${String(++n).padStart(11, '0')}`, from: ws.id, created_at: new Date().toISOString().replace(/\.\d+Z$/, 'Z'), to, type: 'text', reply_to: asked, body: { text, general: true, ...(live ? { live: { n, ...live } } : {}) } };
    const r = await fetch(PUB + path, { method: 'POST', headers: H, body: JSON.stringify(m) });
    if (r.status >= 300) throw new Error(path + ' ' + r.status + ' ' + (await r.text()));
  };
  const browser = await headless.launch(chromium, {});
  const errors = [];
  const open = async (name, ip) => {
    const page = await (await browser.newContext({ viewport: { width: 1280, height: 800 }, extraHTTPHeaders: { 'X-Forwarded-For': ip } })).newPage();
    page.on('pageerror', (e) => errors.push(String(e)));
    await webSignIn(page, await makePerson(name, { [ws.id]: 'owner' }));
    await page.locator('.x-filter [data-tab=chats]').click();
    await page.locator(`#b-list [data-open-chat="${ws.id}"]`).click();
    await page.locator('#b-conn[data-conn=live]').waitFor({ state: 'attached', timeout: 20000 });
    return page;
  };
  const page = await open('Alma', '192.0.2.71'), other = await open('Bruno', '192.0.2.72');
  const snap = makeSnap(page, { 'words-1-writing': 'chat-writing' });
  const shot = async (name) => {
    for (const [w, h] of [[1920, 1080], [390, 844], [320, 700], [1280, 800]]) {
      await page.setViewportSize({ width: w, height: h }); await page.waitForTimeout(150);
      await page.screenshot({ path: `${OUT}/${name}-${w}.png` });
      must(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `${name} ${w}: nothing sideways`);
    }
    await snap(name);
  };
  const thread = page.locator('#b-thread'), box = thread.locator('[data-composer] [name=text]');
  const ask = async (q) => {
    await box.fill(q); await box.press('Enter');
    for (let i = 0; i < 100; i++) {
      const got = (await (await fetch(PUB + '/v1/inbox?wait=1', { headers: H })).json()).items.map((x) => x.message || x).find((m) => m.type === 'text' && m.body.text === q);
      if (got) { await fetch(PUB + '/v1/inbox/ack', { method: 'POST', headers: H, body: JSON.stringify({ ids: [got.id] }) }); return got; }
    }
    throw new Error('the text did not arrive');
  };
  const q = await ask('What should I plant first?'), live = thread.locator('[data-writing]');
  await page.locator('.toast').waitFor({ state: 'detached', timeout: 15000 }); await shot('words-0-asked');
  const lines = ['Plant the roses first.', 'They need the longest to take root.', 'Then the herbs by the kitchen, and the beans in May.'];
  await box.fill('My next thought');
  const took = [];
  for (let i = 1; i <= lines.length; i++) {
    const t = Date.now();
    await send('/v1/live-words', q.from, q.id, lines.slice(0, i).join('\n'), {});
    await live.getByText(lines[i - 1]).waitFor({ timeout: 5000 });
    took.push(Date.now() - t); await pause(200);
  }
  console.log('ms from the line to the page: ' + took.join(', '));
  must(Math.max(...took) < 1500, 'each line is on the page at once');
  must(await live.count() === 1 && /Writing…/.test(await live.innerText()), 'one bubble, and it says that it is still written');
  must(await box.inputValue() === 'My next thought', 'what the person types stays');
  must(await other.getByText(lines[0]).count() === 0, 'another person of the workspace reads nothing of it');
  await box.fill(''); await shot('words-1-writing');
  await page.reload();
  await page.locator('.x-filter [data-tab=chats]').click();
  await page.locator(`#b-list [data-open-chat="${ws.id}"]`).click();
  await page.locator('#b-thread [data-writing]').getByText(lines[2]).waitFor({ timeout: 20000 });
  must(true, 'after a reload the words stand there again');
  // the answer itself, then the end
  await send('/v1/messages', q.from, q.id, lines.join('\n'));
  await send('/v1/live-words', q.from, q.id, '-', { end: true });
  await live.waitFor({ state: 'detached', timeout: 20000 });
  must(await thread.getByText(lines[0]).count() === 1, 'the answer stands there once');
  await shot('words-2-answer');
  // words with no answer (they were not for this phone after all) go away by themselves
  const q2 = await ask('And then?');
  await send('/v1/live-words', q2.from, q2.id, 'Let me look.', {});
  await live.getByText('Let me look.').waitFor({ timeout: 5000 });
  await send('/v1/live-words', q2.from, q2.id, '-', { end: true });
  await live.waitFor({ state: 'detached', timeout: 8000 });
  must(true, 'words with no answer go');
  must(!errors.length, 'no page error ' + errors.join(' | '));
  await browser.close();
})().catch((e) => { console.error('FAIL: ' + (e.stack || e)); process.exit(1); });
