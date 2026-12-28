// The web app on a bad line, as in real life: an answer that never comes back, no connection while writing, a relay that
// is killed, a slow line that breaks a quarter of the calls, a dead line. The rule: nothing lost, nothing twice, the
// person sees the truth. It starts its own relay (RELAY_BIN, from run.sh) behind a small proxy whose behaviour each part
// changes. Run it with run.sh next to it (ONLY=badline). Pictures go to OUT.
import { spawn } from 'child_process';
import { createRequire } from 'module';
import crypto from 'crypto';
import fs from 'fs';
import http from 'http';
import net from 'net';
import os from 'os';
import path from 'path';
import headless from '../../../e2e/headless.cjs'; // the keychain options (ORCH-615)
const require = createRequire(process.env.PW_DIR + '/');
const { chromium } = require('playwright');

const OUT = process.env.OUT;
const must = (c, m) => { if (!c) throw new Error(m); console.log('ok  ' + m); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const until = async (fn, ms = 15000, step = 100) => { for (const end = Date.now() + ms; Date.now() < end; await sleep(step)) if (await fn()) return true; return false; };
const freePort = () => new Promise((ok) => { const s = net.createServer(); s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => ok(port)); }); });

// ---- the line between the browser and the relay ----
// mode: ok | refuse (no connection) | silent (taken, never answered) | lose-answer (the relay did it, the browser never hears)
function badLine(port, target) {
  const line = { mode: 'ok', only: null, delay: 0, breaks: 0, broken: 0, hold: null, streams: new Set() };
  let seed = 7;
  const chance = () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff; }; // the same every run
  const server = http.createServer((q, r) => {
    q.socket.setMaxListeners(0); // one listener per call on a kept-open socket
    const hit = !line.only || q.url.startsWith(line.only);
    const cut = () => { line.broken += 1; q.socket.destroy(); };
    const how = !hit ? 'ok' : line.breaks && chance() < line.breaks ? (chance() < 0.5 ? 'refuse' : 'lose-answer') : line.mode;
    if (how === 'refuse') return cut();
    if (how === 'silent') { q.resume(); return; }
    setTimeout(async () => {
      if (hit) await line.hold; // a held call waits here until the test lets it go
      const up = http.request({ ...target, method: q.method, path: q.url, headers: q.headers }, (a) => {
        if (how === 'lose-answer') { a.resume(); a.on('end', cut); return; }
        r.writeHead(a.statusCode, a.headers); r.flushHeaders();
        if (/event-stream/.test(a.headers['content-type'] || '')) { line.streams.add(q.socket); q.socket.once('close', () => line.streams.delete(q.socket)); }
        a.on('error', () => q.socket.destroy()); a.pipe(r);
      });
      up.on('error', () => q.socket.destroy()); q.socket.once('close', () => up.destroy()); q.pipe(up);
    }, hit ? line.delay : 0);
  });
  line.lose = () => { line.mode = 'refuse'; for (const s of line.streams) s.destroy(); };
  line.close = () => { server.closeAllConnections(); server.close(); };
  return new Promise((ok) => server.listen(port, '127.0.0.1', () => ok(line)));
}

const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'orch-badline-'));
let relay = null, line = null, browser = null, code = 0;
try {
  fs.mkdirSync(dir + '/data'); fs.writeFileSync(dir + '/master.key', crypto.randomBytes(32));
  const [rp, ra, pp] = [await freePort(), await freePort(), await freePort()], TOK = 'ct-' + crypto.randomBytes(16).toString('hex');
  const PUB = `http://127.0.0.1:${pp}`, DIRECT = `http://127.0.0.1:${rp}`, ADM = `http://127.0.0.1:${ra}`;
  const start = async () => {
    const log = fs.openSync(OUT + '/relay-badline.log', 'a');
    relay = spawn(process.env.RELAY_BIN, [], { stdio: ['ignore', log, log], env: { PATH: process.env.PATH, HOME: dir, ORCH_RELAY_DATA_DIR: dir + '/data', ORCH_RELAY_MASTER_KEY_FILE: dir + '/master.key', ORCH_RELAY_LISTEN: `127.0.0.1:${rp}`, ORCH_RELAY_ADMIN_LISTEN: `127.0.0.1:${ra}`, ORCH_RELAY_ADMIN_TOKEN: TOK, ORCH_RELAY_PUBLIC_ORIGIN: PUB } });
    if (!await until(() => fetch(DIRECT + '/health').then((r) => r.ok, () => false))) throw new Error('the relay did not start; log in relay-badline.log');
  };
  const kill = () => new Promise((ok) => { relay.once('exit', ok); relay.kill('SIGKILL'); });
  await start(); line = await badLine(pp, { host: '127.0.0.1', port: rp });
  Object.assign(process.env, { PUB, ADM, ADMIN_TOKEN: TOK }); // signin.mjs reads them when it loads
  const { makePerson, webSignIn } = await import('./signin.mjs');

  // two workspaces that read their mail as a real one does
  const admin = async (method, p, body) => { const r = await fetch(ADM + p, { method, headers: { 'X-Orch-Admin': TOK, 'Content-Type': 'application/json' }, body: JSON.stringify(body) }); return r.json().catch(() => null); };
  const desk = async (name) => {
    const a = await admin('POST', '/admin/api/workspaces', { name, description: 'd', tags: ['x'] }), id = a.id || a.workspace?.id, got = [];
    const call = async (method, p, body) => (await fetch(DIRECT + p, { method, headers: { 'X-Orch-Workspace': id, Authorization: 'Bearer ' + a.token, 'Content-Type': 'application/json' }, body: body && JSON.stringify(body) })).json().catch(() => null);
    await call('GET', '/v1/whoami'); await admin('PUT', `/admin/api/workspaces/${id}/web-app`, { on: true });
    const read = async () => { for (;;) { const r = await call('GET', '/v1/inbox'), items = (r.items || r).map((i) => i.message || i); if (!items.length) return got; got.push(...items.map((m) => (m.body && m.body.text) || '')); await call('POST', '/v1/inbox/ack', { ids: items.map((m) => m.id) }); } };
    const say = async (text) => { const r = await call('POST', '/v1/messages', { schema: 'orch.msg/1', id: 'm_' + crypto.randomBytes(8).toString('hex'), from: id, to: 'phones', type: 'text', created_at: new Date().toISOString().replace(/\.\d+Z$/, 'Z'), body: { text } }); if (!r || r.error) throw new Error('say: ' + JSON.stringify(r)); };
    return { id, read, say };
  };
  const ws = await desk('Offer desk'), other = await desk('Front desk'), mia = await makePerson('Bea', { [ws.id]: 'member', [other.id]: 'member' });

  browser = await headless.launch(chromium, {});
  const page = await (await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })).newPage();
  await webSignIn(page, mia);
  const box = page.locator('[data-composer] [name=text]'), sendBtn = page.locator('[data-composer] [type=submit]');
  const chat = async (w) => { await page.locator('#tabbar [data-tab=chats]').click(); await page.locator(`.x-chat[data-open-chat="${w.id}"]`).click(); await box.waitFor(); };
  const send = async (words) => { await until(() => sendBtn.isEnabled()); await box.fill(words); await sendBtn.click(); };
  const shown = async (tag) => (await page.locator('#b-thread .thread-line-text').allInnerTexts()).filter((x) => x.startsWith(tag));
  const waiting = () => page.locator('[data-queued]').count();
  // every text of `want` is at the workspace once, in order, and shown once; gives what the chat shows, in its order
  const arrived = async (tag, want, how, ms = 30000) => {
    await until(async () => (await ws.read()).filter((x) => x.startsWith(tag)).length >= want.length && !await waiting(), ms, 250);
    await sleep(600); const got = (await ws.read()).filter((x) => x.startsWith(tag));
    must(got.join('|') === want.join('|'), `${how}: at the workspace once and in order (${got.length} of ${want.length})`);
    await until(async () => (await shown(tag)).length === want.length, 8000); const see = await shown(tag);
    must([...see].sort().join('|') === [...want].sort().join('|') && !await waiting(), `${how}: shown once, nothing left waiting`);
    return see;
  };
  await chat(ws);

  // 1. the relay took the text, its answer got lost on the way
  Object.assign(line, { mode: 'lose-answer', only: '/v1/phone/send' });
  await send('Lost: order twelve trays'); await until(() => line.broken > 0); Object.assign(line, { mode: 'ok', only: null });
  await arrived('Lost', ['Lost: order twelve trays'], 'the answer to a send is lost');

  // 2. no connection while three texts are written
  line.lose(); const off = ['Off 1: twelve trays', 'Off 2: no, fourteen', 'Off 3: for Friday'];
  for (const x of off) { await send(x); await until(async () => (await box.inputValue()) === ''); await sleep(300); }
  must((await waiting()) === 3 && (await shown('Off')).join('|') === off.join('|'), 'no connection: three texts wait in the chat, in order');
  await page.screenshot({ path: OUT + '/badline-1-waiting-390.png' });
  line.mode = 'ok'; const see = await arrived('Off', off, 'no connection, then back');
  await page.screenshot({ path: OUT + '/badline-2-back-390.png' });
  must(see.join('|') === off.join('|'), 'texts that went out together show in the order they were written');
  await page.reload(); await page.locator('body[data-state=app]').waitFor(); await chat(ws); await until(async () => (await shown('Off')).length === 3);
  must((await shown('Off')).join('|') === off.join('|'), 'and still so after the page is loaded again');

  // 2b. more than 100 newer texts from everywhere: the person's own older ones come back when they scroll up (ORCH-5844)
  for (let i = 1; i <= 130; i++) await ws.say(`Flood ${i}`);
  await page.reload(); await page.locator('body[data-state=app]').waitFor(); await chat(ws);
  must(await until(async () => (await shown('Flood')).length === 100), 'the chat opens with the newest 100 texts');
  must((await shown('Off')).length === 0 && await page.locator('[data-older]').isVisible(), 'older ones are behind Earlier messages');
  const pane = page.locator('#b-thread .b-scroll'), top = () => pane.evaluate((el) => el.scrollTop);
  must(await until(async () => (await top()) > 1000), 'the chat opens at its end');
  // the answer is held until the pictures are taken: a busy computer cannot miss the loading line (ORCH-6460)
  let release; Object.assign(line, { hold: new Promise((ok) => { release = ok; }), only: '/v1/phone/messages' });
  // up again each time, as a person would: a redraw at the wrong moment can swallow one scroll
  const scrollUp = () => pane.evaluate((el) => new Promise((done) => { el.scrollTop = 200; requestAnimationFrame(() => requestAnimationFrame(() => { el.scrollTop = 0; done(); })); }));
  must(await until(async () => { if ((await page.locator('[data-older]').innerText()) === 'Loading earlier messages…') return true; await scrollUp(); return false; }), 'the row says that it loads');
  for (const [w, h] of [[1920, 1080], [1280, 800], [390, 844]]) { await page.setViewportSize({ width: w, height: h }); await pane.evaluate((el) => { el.scrollTop = 0; }); await page.screenshot({ path: OUT + `/badline-2b-loading-${w}.png` }); }
  release(); Object.assign(line, { hold: null, only: null });
  must(await until(async () => (await shown('Off')).join('|') === off.join('|')), 'scrolling up brings the older ones back, in order');
  const flood = await shown('Flood'); must(flood.length === 130 && flood[0] === 'Flood 1' && flood[129] === 'Flood 130', 'and nothing between is missing or out of order');
  must((await top()) > 300, 'what the person was reading stays in view');
  await page.screenshot({ path: OUT + '/badline-2b-earlier-390.png' });
  await ws.say('Flood 131'); must(await until(async () => (await shown('Flood')).length === 131), 'a new text comes in'); must((await shown('Off')).length === 3, 'and the older ones stay');
  await page.locator('[data-back]').first().click(); await chat(ws);

  // 3. the relay is killed and started again
  await kill(); await send('Kill: call the supplier'); must(await until(async () => (await waiting()) === 1), 'relay killed: the text waits in the chat');
  await start(); await arrived('Kill', ['Kill: call the supplier'], 'relay killed and started again');

  // 4. slow, and a quarter of all calls breaks
  const before = line.broken; Object.assign(line, { delay: 300, breaks: 0.25, only: '/v1/' }); const slow = [];
  // at least five, and on until some calls broke: the box is free at once, so five are written before the line breaks one
  for (let i = 1; i <= 5 || (line.broken - before < 2 && i <= 30); i += 1) { slow.push(`Slow ${i}: number ${i}`); await send(slow.at(-1)); await sleep(300); }
  await until(async () => (await ws.read()).filter((x) => x.startsWith('Slow')).length >= slow.length, 60000, 250); Object.assign(line, { delay: 0, breaks: 0, only: null });
  must(line.broken > before, `slow line: ${line.broken - before} calls broke`); await arrived('Slow', slow, 'slow line that breaks');

  // 5. words typed and not sent stay in the box of their chat: after another chat, after a reload
  await box.fill('Draft: not sent yet'); await page.locator('[data-back]').first().click(); await chat(other);
  must((await box.inputValue()) === '', 'words typed in one chat are not in another');
  await page.locator('[data-back]').first().click(); await chat(ws); must((await box.inputValue()) === 'Draft: not sent yet', 'typed words are in the box again after Back');
  await page.reload(); await page.locator('body[data-state=app]').waitFor(); await chat(ws);
  must((await box.inputValue()) === 'Draft: not sent yet', 'typed words are in the box again after a reload'); await box.fill('');

  // 6. a dead line: the send is taken and never answered
  Object.assign(line, { mode: 'silent', only: '/v1/phone/send' }); await send('Dead: keep these words');
  must(await until(async () => (await waiting()) === 1, 2000), 'a send that hangs shows in the chat at once');
  await page.screenshot({ path: OUT + '/badline-3-dead-390.png' });
  await page.locator('[data-back]').first().click().catch(() => {}); await page.locator(`.x-chat[data-open-chat="${other.id}"]`).click({ timeout: 3000 }).catch(() => {});
  must(await until(async () => (await page.locator('#b-thread .b-thread-h').first().innerText({ timeout: 500 }).catch(() => '')).includes('Front desk'), 2000), 'while a send hangs, another chat still opens');
  await box.fill('and can be written in'); await box.fill(''); await page.locator('[data-back]').first().click(); await chat(ws);
  must(await until(async () => (await page.locator('[data-queued]', { hasText: 'Waits for the connection' }).count()) === 1, 16000), 'after 15 seconds without an answer the text says that it waits');
  await page.screenshot({ path: OUT + '/badline-4-waits-390.png' });
  Object.assign(line, { mode: 'ok', only: null }); await page.reload(); await page.locator('body[data-state=app]').waitFor(); await chat(ws); await sleep(1500);
  const kept = (await box.inputValue()).startsWith('Dead') || (await shown('Dead')).length === 1;
  must(kept, 'a text whose send hung is still there after the page is loaded again');
  await arrived('Dead', ['Dead: keep these words'], 'a send that hung');
  must((await ws.read()).filter((x) => x.startsWith('Dead')).length <= 1, 'a hung send: never twice at the workspace');
} catch (x) { console.error('FAIL: ' + (x && x.message || x)); code = 1; } finally {
  if (browser) await browser.close().catch(() => {});
  if (line) line.close();
  if (relay && relay.exitCode === null) relay.kill('SIGTERM');
  fs.rmSync(dir, { recursive: true, force: true });
}
process.exit(code);
