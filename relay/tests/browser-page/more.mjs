// The web app's step 4 (ORCH-4143) on a local test relay with real data: read aloud with the browser's media controls
// (a fake voice service on this computer, never Deepgram), groups (the room, an answer, mute), team chat (who is in
// a ticket chat, Add, @ a member), the Start tab (pins, the dashboard in a new tab), the viewer with comment pins (a
// picture, a page in the sandboxed frame, a published file decrypted in the frame from a fake publish server) and the
// location after a click. Every part at 1280 and 390, with the UX checks a program can see. Run it with run.sh
// (ONLY=more). Pictures go to OUT.
import { createRequire } from 'module';
const require = createRequire(process.env.PW_DIR + '/');
const { chromium } = require('playwright');
import headless from '../../../e2e/headless.cjs'; // the keychain options (ORCH-615)
import crypto from 'crypto';
import http from 'http';
import { makePerson, webSignIn } from './signin.mjs';
import { makeSnap } from './snap.mjs';
const PUB = process.env.PUB, ADM = process.env.ADM, TOK = process.env.ADMIN_TOKEN, OUT = process.env.OUT;
const log = (...a) => console.log(...a);
const must = (c, m) => { if (!c) { console.error('FAIL: ' + m); process.exit(1); } else log('ok  ' + m); };
async function admin(method, path, body) {
  const r = await fetch(ADM + path, { method, headers: { 'X-Orch-Admin': TOK, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  return { s: r.status, j: r.status === 204 ? null : await r.json().catch(() => null) };
}
const rid = (p, n = 16) => p + Array.from({ length: n }, () => 'abcdefghijklmnopqrstuvwxyz0123456789'[Math.floor(Math.random() * 36)]).join('');
const ago = (min) => new Date(Date.now() - min * 60000).toISOString().replace(/\.\d+Z$/, 'Z');
const wsH = (ws) => ({ 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token });
async function wsSend(ws, msg, at) {
  const m = { schema: 'orch.msg/1', id: rid('m_'), from: ws.id, created_at: at || ago(0), ...msg };
  const r = await fetch(PUB + '/v1/messages', { method: 'POST', headers: { ...wsH(ws), 'Content-Type': 'application/json' }, body: JSON.stringify(m) });
  if (r.status >= 300) throw new Error('send ' + r.status + ' ' + (await r.text()));
  return m.id;
}
async function wsCall(ws, method, path, body) {
  const r = await fetch(PUB + path, { method, headers: { ...wsH(ws), 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  return r.status === 204 ? null : r.json();
}
async function wsBlob(ws, bytes) {
  const r = await fetch(PUB + '/v1/blobs', { method: 'POST', headers: { ...wsH(ws), 'Content-Type': 'application/octet-stream' }, body: bytes });
  return r.json();
}
const inbox = async (ws) => { const x = await wsCall(ws, 'GET', '/v1/inbox'); return (x.items || x).map((i) => i.message || i); };
async function waitFor(f, what, ms = 8000) {
  const end = Date.now() + ms;
  for (;;) { const v = await f(); if (v) return v; if (Date.now() > end) throw new Error('timed out: ' + what); await new Promise((r) => setTimeout(r, 200)); }
}
async function newWs(name) {
  const a = await admin('POST', '/admin/api/workspaces', { name, description: 'd', tags: ['x'] });
  const ws = { id: a.j.id || a.j.workspace?.id, token: a.j.token, name };
  await wsCall(ws, 'GET', '/v1/whoami'); // marks it online
  must((await admin('PUT', `/admin/api/workspaces/${ws.id}/web-app`, { on: true })).s === 200, name + ': web app on');
  return ws;
}

// ---- a fake voice service: POST /v1/speak answers half a minute of silent MP3 (MPEG-1 layer III frames) ----
function silentMp3() {
  const frame = Buffer.alloc(417); frame.writeUInt32BE(0xfffb9064, 0); // 128 kbit/s, 44.1 kHz, no padding
  return Buffer.concat(Array.from({ length: 1200 }, () => frame)); // about 30 s: long enough for the pictures
}
const spoken = [];
const voice = http.createServer((req, res) => {
  let b = ''; req.on('data', (c) => { b += c; });
  req.on('end', () => { spoken.push({ url: req.url, auth: req.headers.authorization, body: b }); res.writeHead(200, { 'Content-Type': 'audio/mpeg' }); res.end(silentMp3()); });
});
await new Promise((r) => voice.listen(Number(process.env.SPEECH_PORT), '127.0.0.1', r));

// ---- a fake publish server: GET /f/<id>/blob answers an OPF2 file (contracts/crypto.md "Blob format v2"), here one piece ----
function opf2(name, type, bytes, key) {
  const gcm = (k, iv, aad, data) => { const c = crypto.createCipheriv('aes-256-gcm', k, iv); c.setAAD(aad); return Buffer.concat([c.update(data), c.final(), c.getAuthTag()]); };
  const head = Buffer.from(JSON.stringify({ name, type, size: bytes.length })), magic = Buffer.from('OPF2');
  const inner = crypto.randomBytes(32), iv = crypto.randomBytes(12), n = Buffer.alloc(4), one = Buffer.alloc(12); n.writeUInt32BE(head.length + 16); one[11] = 1;
  const front = Buffer.concat([magic, iv, gcm(key, iv, magic, inner), n]), start = Buffer.concat([front, gcm(inner, Buffer.alloc(12), front, head)]);
  return Buffer.concat([start, gcm(inner, one, crypto.createHash('sha256').update(start).digest(), bytes)]);
}
const pubKey = crypto.randomBytes(32), pubK = pubKey.toString('base64url');
const report = '<!doctype html><html><head><style>body{font:16px system-ui;margin:24px;color:#111;background:#fff}h1{color:#0b6}</style></head><body><h1>Price report</h1><p>Three laptops for the office.</p><table><tr><td>ThinkPad T14</td><td>CHF 1,249.00</td></tr><tr><td>MacBook Air 13</td><td>CHF 1,099.00</td></tr></table><script>document.title="ran"</script></body></html>';
const pubBlob = opf2('report.html', 'text/html', Buffer.from(report), pubKey);
const pubHits = [];
const publish = http.createServer((req, res) => {
  pubHits.push({ url: req.url, origin: req.headers.origin, cookie: req.headers.cookie });
  if (req.url === '/f/report1/blob') { res.writeHead(200, { 'Content-Type': 'application/octet-stream', 'Access-Control-Allow-Origin': '*' }); return res.end(pubBlob); }
  res.writeHead(404); res.end();
});
await new Promise((r) => publish.listen(0, '127.0.0.1', r));
const PUBLISH = 'http://127.0.0.1:' + publish.address().port;

const errors = [];
let browser;
try {
  // ---- the data: two workspaces that may talk with each other, a dashboard, pins, the voice key ----
  const dev = await newWs('orch development');
  const office = await newWs('Altyca office');
  must((await admin('PUT', '/admin/api/rules', { rules: [{ from: dev.id, to: office.id, text: true }, { from: office.id, to: dev.id, text: true }] })).s === 200, 'the two workspaces may text each other');
  must((await admin('PUT', `/admin/api/workspaces/${dev.id}/dashboard`, { url: 'https://dash.example.org' })).s === 200, 'dashboard address set');
  must((await admin('PUT', '/admin/api/voice', { deepgram_key: 'dg_test_key_0000000000' })).s === 200, 'voice key set (the fake answers)');
  await wsCall(dev, 'PUT', '/v1/me/pins', { items: [{ kind: 'app', title: 'Price board', url: 'https://apps.example.org/a/prices' }, { kind: 'file', title: 'Price report', url: `${PUBLISH}/f/report1#k=${pubK}` }] });
  const max = await makePerson('Mara Keller', { [dev.id]: 'owner', [office.id]: 'member' });

  browser = await headless.launch(chromium, {});
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, geolocation: { latitude: 47.3769, longitude: 8.5417 }, permissions: ['geolocation'] });
  const page = await ctx.newPage();
  page.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) errors.push(m.text()); });
  page.on('pageerror', (e) => errors.push(String(e)));
  const uxOf = (pg) => pg.evaluate(() => {
    const seen = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && !el.closest('[hidden], dialog:not([open])'); };
    const all = (q) => [...document.querySelectorAll(q)].filter(seen);
    const small = all('button, a[href], input:not([type=hidden]):not(.sr-only), select, textarea, summary').filter((el) => { const r = (el.matches('input[type=checkbox], input[type=radio]') && el.closest('label') || el).getBoundingClientRect(); return (r.width < 24 || r.height < 24) && !el.closest('.x-log a, p a'); }).map((el) => (el.getAttribute('aria-label') || el.textContent || el.className).trim().slice(0, 30) + ' ' + Math.round(el.getBoundingClientRect().width) + 'x' + Math.round(el.getBoundingClientRect().height));
    return { sideways: document.documentElement.scrollWidth > innerWidth + 1, primaries: all('.btn.primary').map((b) => b.textContent.trim()), small, h1: all('h1').length };
  });
  // SNAP=<folder>: the step 4 screens for the mockup too (snap.mjs)
  const snap = makeSnap(page, { 'read-aloud-1280': 'read-aloud', 'group-1280': 'group', 'team-add-1280': 'team', 'viewer-picture-1280': 'viewer', 'start-1280': 'start' }, { [PUBLISH]: 'https://publish.example.org' });
  const shot = async (name) => {
    await page.waitForTimeout(300);
    await snap(name);
    await page.screenshot({ path: `${OUT}/${name}.png` });
    const u = await uxOf(page);
    must(!u.sideways && u.primaries.length <= 1 && !u.small.length && u.h1 === 1, `UX ${name}: no sideways scroll, ${u.primaries.length} filled button (${u.primaries.join(', ')}), small targets: ${u.small.join(' | ') || 'none'}, h1 ${u.h1}`);
  };
  // the main screens at 1920 too (UX checklist)
  const BIG = ['read-aloud-1280', 'group-1280', 'team-mention-1280', 'viewer-page-1280', 'start-1280'];
  const shotAll = async (name) => {
    await shot(name);
    if (!BIG.includes(name)) return;
    await page.setViewportSize({ width: 1920, height: 1080 });
    await shot(name.replace('-1280', '-1920'));
    await page.setViewportSize({ width: 1280, height: 800 });
  };
  const narrow = () => page.setViewportSize({ width: 390, height: 844 });
  const wide = () => page.setViewportSize({ width: 1280, height: 800 });

  await page.goto(PUB + '/app');
  await webSignIn(page, max);

  // texts come after the sign-in (a device sees what came after its sign-in)
  const png = await (async () => { const pg = await ctx.newPage(); await pg.setContent('<body style="margin:0;background:#1e2a3a"><div style="width:640px;height:400px;display:grid;place-items:center;font:600 48px system-ui;color:#fff;background:linear-gradient(135deg,#0b6,#246)">Price list</div></body>'); const b = await pg.screenshot({ clip: { x: 0, y: 0, width: 640, height: 400 } }); await pg.close(); return b; })();
  const bImg = await wsBlob(dev, png);
  const pageHtml = Buffer.from('<!doctype html><html><head><style>body{font:16px system-ui;margin:24px;background:#fff;color:#111}h1{color:#246}</style></head><body><h1>Prices for the office</h1><p id="intro">We compared three laptops.</p><p>The cheapest is the MacBook Air 13.</p><button onclick="alert(1)">Buy</button></body></html>');
  const bHtml = await wsBlob(dev, pageHtml);
  const view = { title: 'Price check for the new laptops', status: 'review', running: false, agent: 'Claude', done: 2, total: 2,
    checklist: [{ text: 'Compare three laptops', done: true }, { text: 'Write the price list', done: true }], history_tail: [],
    attachments: [
      { kind: 'image', id: 'a_00000000c0de', rev: bImg.sha256, title: 'Price list picture', blob_id: bImg.blob_id, name: 'prices.png', size: bImg.size, at: ago(10) },
      { kind: 'file', id: 'a_00000000beef', rev: bHtml.sha256, title: 'Price page', blob_id: bHtml.blob_id, name: 'prices.html', size: bHtml.size, at: ago(9) },
      { kind: 'html', id: 'a_00000000cafe', rev: 'pub1', title: 'Published price report', url: `${PUBLISH}/f/report1#k=${pubK}`, at: ago(8) },
    ] };
  await wsSend(dev, { to: 'phones', type: 'text', ticket: 't_price1', key: 'ORCH-4200', body: { text: 'The price list is ready.', update: { kind: 'result', title: view.title }, ticket_view: view } }, ago(8));
  await wsSend(dev, { to: 'phones', type: 'text', body: { text: 'Good morning. The prices are ready: the cheapest laptop costs 1,099 francs.', speak: { lang: 'en' } } }, ago(5));
  // a group: orch development's ticket with Altyca office in it
  const members = [{ ws: dev.id, name: 'orch development' }, { ws: office.id, name: 'Altyca office', added_by: 'you', joined_at: ago(30) }];
  const g = (seq, body, at) => wsSend(dev, { to: 'phones', type: 'text', ticket: 't_launch1', key: 'ORCH-4201', body: { group: { id: 'grp_t_launch1', host: dev.id, title: 'Plan the autumn launch', members, seq }, ...body } }, at);
  await g(1, { text: 'Group started', group_event: { kind: 'created' } }, ago(30));
  await g(2, { text: 'Altyca office joined', group_event: { kind: 'member_added', ws: office.id, name: 'Altyca office', from_seq: 2 } }, ago(29));
  await g(3, { text: 'We can send the flyers on Monday.', by: office.id }, ago(20));
  await g(4, { text: 'Thanks. I will plan the texts for that day.' }, ago(15));
  await wsSend(dev, { to: 'phones', type: 'text', ticket: 't_launch1', key: 'ORCH-4201', body: { text: 'Working on the launch plan.', update: { kind: 'working', title: 'Plan the autumn launch' }, ticket_view: { title: 'Plan the autumn launch', status: 'active', running: true, done: 1, total: 3, checklist: [{ text: 'Ask the office for the dates', done: true }, { text: 'Write the texts', done: false }, { text: 'Send the flyers', done: false }], history_tail: [], attachments: [] } } }, ago(14));
  await page.reload();
  await page.locator('.b-row.x-chat').first().waitFor();

  // ---- read aloud ----
  await page.locator('[data-open-chat="' + dev.id + '"]').click();
  const read = page.getByRole('button', { name: 'Read aloud' }).last();
  await read.waitFor();
  await read.click();
  await page.locator('#b-player:not([hidden])').waitFor();
  await waitFor(() => page.evaluate(() => /Reading aloud|Paused/.test(document.querySelector('#b-player').textContent)), 'the player plays');
  must(spoken.length === 1 && spoken[0].auth === 'Token dg_test_key_0000000000' && /cheapest laptop/.test(spoken[0].body), 'the relay asked the voice service for the text');
  const ms = await page.evaluate(() => navigator.mediaSession && navigator.mediaSession.metadata && { title: navigator.mediaSession.metadata.title, artist: navigator.mediaSession.metadata.artist });
  must(ms && /prices are ready/.test(ms.title) && ms.artist === 'orch development', 'the media controls name the text and the workspace: ' + JSON.stringify(ms));
  await shotAll('read-aloud-1280');
  await narrow(); await shot('read-aloud-390'); await wide();
  await page.getByRole('button', { name: 'Stop reading' }).click();
  must(await page.locator('#b-player').isHidden(), 'Stop closes the player');
  // the limit: a month already used up says so plainly
  const st = await page.evaluate(async () => (await fetch('/v1/phone/settings', { headers: { 'X-Orch-App': '1' }, credentials: 'same-origin' })).json());
  must(typeof st.tts_used_usd_month === 'number' && st.tts_used_usd_month > 0, 'settings show what reading aloud used this month');

  // ---- location after a click ----
  await page.getByRole('button', { name: 'Share my location' }).click();
  const locMsg = await waitFor(async () => (await inbox(dev)).find((m) => m.body && m.body.location), 'the location reaches the workspace');
  must(locMsg.body.location.lat_e6 === 47376900 && locMsg.body.location.lon_e6 === 8541700 && !!locMsg.envelope, 'location sent once, in millionths, with the browser key proof');
  await page.locator('.x-loc').last().waitFor();
  must((await page.locator('.x-loc').last().getAttribute('href')).startsWith('https://www.openstreetmap.org/?mlat=47.376900'), 'the sent location shows as a map link');
  await shot('location-1280');
  await narrow(); await shot('location-390'); await wide();

  // ---- groups ----
  await page.getByRole('button', { name: /Chats/ }).first().click().catch(() => {});
  const grow = page.locator('[data-open-group]');
  await grow.first().waitFor();
  must((await grow.count()) === 1 && /Plan the autumn launch/.test(await grow.first().textContent()), 'the group is listed under Groups');
  await grow.first().click();
  await page.getByRole('heading', { name: 'Plan the autumn launch', level: 1 }).waitFor();
  const room = await page.locator('#b-thread .x-log').textContent();
  must(/orch development started this group/.test(room) && /orch development added Altyca office to this group/.test(room), 'the room shows what happened in words');
  must(/Altyca office/.test(await page.locator('#b-thread .msg-from').first().textContent()), 'a member\'s text is named after the member');
  must(/orch development and Altyca office/.test(await page.locator('[data-group-members]').textContent()), 'the head names the members');
  await page.locator('#b-thread [data-composer] [name=text]').fill('Monday works for me.');
  await page.locator('#b-thread [data-composer] [type=submit]').click();
  const gAns = await waitFor(async () => (await inbox(dev)).find((m) => m.body && m.body.text === 'Monday works for me.'), 'the group answer reaches the host');
  must(gAns.ticket === 't_launch1' && !!gAns.reply_to && !!gAns.envelope, 'the answer goes to the host\'s ticket, names its text and carries the key proof');
  await page.locator('[data-group-mute]').selectOption('1h');
  await waitFor(() => page.evaluate(async () => { const s = await (await fetch('/v1/phone/settings', { headers: { 'X-Orch-App': '1' }, credentials: 'same-origin' })).json(); return (s.group_mutes || []).some((x) => x.id === 'grp_t_launch1'); }), 'the group is muted on the relay');
  log('ok  muting a group reaches the relay');
  await shotAll('group-1280');
  await narrow();
  // waits: right after the resize the page may not be laid out for the phone yet
  must(await waitFor(() => page.locator('.b-thread-h h1').evaluate((h) => h.clientWidth > 0 && h.scrollWidth <= h.clientWidth), "at 390 the group's title is cut (ORCH-5006)"), "at 390 the group's title is read in full beside the mute choice (ORCH-5006)");
  await shot('group-390'); await wide();

  // ---- team chat: Add and @ ----
  await page.locator('.x-filter [data-tab=tickets]').click();
  await page.locator('[data-open-ticket$="/t_price1"]').click();
  await page.locator('#b-thread [data-team-open]').waitFor();
  must((await page.locator('[data-team]').count()) === 0, 'nobody else takes part: no row, only the button in the head (ORCH-6362)');
  await page.locator('#b-thread [data-team-open]').click();
  await page.locator('#team[open]').waitFor();
  await shot('team-add-1280');
  await page.locator('[data-team-add="' + office.id + '"]').click();
  const add = await waitFor(async () => (await inbox(dev)).find((m) => m.body && m.body.team && m.body.team.add), 'the Add reaches the ticket\'s workspace');
  must(add.body.team.add === office.id && add.body.text === 'Add Altyca office to this chat' && add.ticket === 't_price1', 'Add asks the ticket\'s workspace in words and with the choice');
  await page.locator('.x-filter [data-tab=tickets]').click();
  await page.locator('[data-open-ticket$="/t_launch1"]').click();
  await page.locator('[data-team]').waitFor();
  const box = page.locator('#b-thread [data-composer] [name=text]');
  await box.pressSequentially('@Al');
  await page.locator('[data-mention-list]:not([hidden]) [data-mention]').first().waitFor();
  await shotAll('team-mention-1280');
  await page.locator('[data-mention="' + office.id + '"]').click();
  await box.pressSequentially('please check the dates.');
  must((await box.inputValue()) === '@Altyca office please check the dates.', 'the picked name stands in the text');
  await page.locator('#b-thread [data-composer] [type=submit]').click();
  const at = await waitFor(async () => (await inbox(dev)).find((m) => m.body && m.body.team && m.body.team.mentions), 'the @ reaches the ticket\'s workspace');
  must(JSON.stringify(at.body.team.mentions) === JSON.stringify([office.id]) && !!at.envelope, '@ sends the member picked, with the browser key proof');
  await narrow();
  await page.locator('[data-team]').waitFor();
  await shot('team-390');
  await wide();

  // ---- the viewer: a picture with a pin ----
  await page.locator('.x-filter [data-tab=tickets]').click();
  await page.locator('[data-open-ticket$="/t_price1"]').click();
  await page.locator('[data-view="0"]').click();
  await page.locator('.x-view-pic').waitFor();
  await page.waitForFunction(() => { const i = document.querySelector('.x-view-pic'); return i && i.complete && i.naturalWidth > 0; });
  await page.getByRole('button', { name: 'Add a comment' }).click();
  const pic = await page.locator('.x-view-pic').boundingBox();
  await page.mouse.click(pic.x + pic.width * 0.25, pic.y + pic.height * 0.5);
  await page.locator('[data-pin-text="1"]').fill('Make the logo bigger');
  await page.locator('[data-pin-save="1"]').click();
  await shot('viewer-picture-1280');
  await narrow(); await shot('viewer-picture-390'); await wide();
  await page.getByRole('button', { name: /Send comments \(1\)/ }).click();
  const fb = await waitFor(async () => (await inbox(dev)).find((m) => m.body && m.body.feedback && m.body.feedback.artifact_id === 'a_00000000c0de'), 'the picture comments reach the ticket');
  const p1 = fb.body.feedback.pins[0];
  must(fb.body.feedback.verdict === 'changes' && fb.body.feedback.artifact_rev === bImg.sha256 && p1.anchor.type === 'image' && Math.abs(p1.anchor.x_e6 - 250000) < 20000 && Math.abs(p1.anchor.y_e6 - 500000) < 20000 && p1.text === 'Make the logo bigger' && !!fb.envelope, 'a picture pin goes out as feedback with its spot and the key proof');

  // ---- the viewer: a page in the sandboxed frame, with a pin ----
  await page.locator('[data-open-ticket$="/t_price1"]').click().catch(() => {});
  await page.locator('[data-view="1"]').click();
  const frame = page.frameLocator('[data-frame]');
  await frame.getByRole('heading', { name: 'Prices for the office' }).waitFor();
  const fr = page.frames().find((f) => f.url().endsWith('/app/frame'));
  must(await fr.evaluate(() => !document.querySelector('script:not([src="/app/frame.js"])') && !document.querySelector('[onclick]')), 'the page\'s scripts and click handlers are gone in the frame');
  must(await fr.evaluate(() => { try { return typeof localStorage === 'undefined' || !localStorage; } catch (_) { return true; } }), 'the frame has no storage of the app (origin of its own)');
  const cookieSeen = await fr.evaluate(() => { try { return document.cookie; } catch (_) { return 'blocked'; } });
  must(cookieSeen === '' || cookieSeen === 'blocked', 'the frame sees no cookie');
  await page.getByRole('button', { name: 'Add a comment' }).click();
  await frame.locator('#intro').click();
  await page.locator('[data-pin-text="1"]').fill('Say which one we take');
  await page.locator('[data-pin-save="1"]').click();
  await shotAll('viewer-page-1280');
  await narrow(); await shot('viewer-page-390'); await wide();
  await page.getByRole('button', { name: /Send comments \(1\)/ }).click();
  const fb2 = await waitFor(async () => (await inbox(dev)).find((m) => m.body && m.body.feedback && m.body.feedback.artifact_id === 'a_00000000beef'), 'the page comments reach the ticket');
  const a2 = fb2.body.feedback.pins[0].anchor;
  must(a2.type === 'html' && a2.selector === '#intro' && /compared three laptops/.test(a2.quote) && a2.viewport_w > 0, 'a page pin names the element and its words: ' + JSON.stringify(a2));

  // ---- files that are still on the computer: a tap on a name fetches that one file (ORCH-5924, ORCH-5925) ----
  const rowsAt = ago(3), onPc = (name, why = 'local') => ({ name, why, at: rowsAt });
  const names = ['start-page-390.png', 'offer.pdf', 'walk.mp4', 'prices.xlsx'];
  const fileView = (attachments, away) => ({ title: 'New start page for the shop', status: 'active', running: true, checklist: [{ text: 'Draw it', done: false }], done: 0, total: 1, history_tail: [], attachments, away, files_total: attachments.length + away.length });
  // a workspace sends the page as one text to `phones` (an older relay) or as the ticket's state to `person` (§12)
  let state = false;
  const sendPage = (attachments, away) => {
    const ticket_view = fileView(attachments, away);
    if (!state) return wsSend(dev, { to: 'phones', type: 'text', ticket: 't_files1', key: 'ORCH-4202', body: { text: 'Ticket on your workspace', update: { kind: 'note', title: 'New start page for the shop' }, ticket_view } });
    return wsSend(dev, { schema: 'orch.msg/2', to: 'person', chat: 'c_' + crypto.createHash('sha256').update(dev.id + '/t_files1').digest('hex').slice(0, 16), ticket: { id: 't_files1', key: 'ORCH-4202', owner: dev.id }, kind: 'state', subtype: 'ticket', state: { ticket_view, rev: Date.now(), at: ago(0) } });
  };
  const loads = async (name) => (await inbox(dev)).filter((m) => m.body && m.body.load && m.ticket === 't_files1' && (name ? (m.body.load_file || {}).name === name : !m.body.load_file));
  await sendPage([], [...names.map((n) => onPc(n)), onPc('keys.txt', 'secret')]);
  await page.locator('.x-filter [data-tab=tickets]').click();
  await page.locator('[data-open-ticket$="/t_files1"]').click();
  const asked = await waitFor(async () => (await loads())[0], 'opening a ticket asks its computer for the page');
  must(JSON.stringify(Object.keys(asked.body).sort()) === '["client_id","load"]' && !!asked.envelope, 'the ask carries nothing else and the browser key proof');
  const rowOf = (n) => page.locator('[data-fetch]', { hasText: n });
  await rowOf('offer.pdf').waitFor();
  must(await rowOf('keys.txt').isDisabled() && /password or key/.test(await rowOf('keys.txt').textContent()), 'a file that may hold a password says why it stays');
  await shot('files-1280');
  await narrow(); await shot('files-390'); await page.setViewportSize({ width: 430, height: 932 }); await shot('files-430'); await wide();
  const here = [];
  // one tap: the ask names that one file, the page that answers brings it
  const tap = async (n, bytes, kind = 'file') => {
    await rowOf(n).click();
    const m = await waitFor(async () => (await loads(n))[0], `the tap on ${n} reaches the computer`);
    must(m.body.load_file.at === rowsAt && !!m.envelope, `${n}: the ask names the row, with the browser key proof`);
    must(/Fetching/.test(await rowOf(n).textContent()), `${n}: the row says it is on its way`);
    const b = await wsBlob(dev, bytes);
    here.unshift({ kind, id: 'a_' + crypto.randomBytes(6).toString('hex'), rev: b.sha256, title: n, blob_id: b.blob_id, name: n, size: b.size, at: rowsAt });
    await sendPage(here, [...names.filter((x) => !here.some((h) => h.name === x)).map((x) => onPc(x)), onPc('keys.txt', 'secret')]);
  };
  await tap('start-page-390.png', png, 'image');
  await page.waitForFunction(() => { const i = document.querySelector('.x-view-pic'); return i && i.complete && i.naturalWidth > 0; });
  must((await page.locator('#b-thread h1').textContent()) === 'start-page-390.png', 'the picture opens by itself');
  // wide: the list beside it leads back to the ticket (the Close button is for the phone width, used after the video)
  await page.locator('[data-open-ticket$="/t_files1"]').click();
  await rowOf('walk.mp4').waitFor();
  must((await page.locator('#b-thread .msg-row').count()) === 0, 'an ask and its answer are no messages in the chat');
  await wsCall(dev, 'PATCH', '/v1/me', { msg: { versions: [1, 2], actions: ['message'] } });
  state = true;
  await tap('walk.mp4', Buffer.from('00000018667479706d703432000000006d7034326d703431', 'hex'));
  await page.locator('video.x-view-pic[controls]').waitFor();
  must((await page.locator('video.x-view-pic').getAttribute('src')).startsWith('blob:'), 'the video opens in the page with a player');
  await shot('files-video-1280');
  await narrow(); await shot('files-video-390'); await page.locator('[data-view-close]').click(); await wide();
  await rowOf('offer.pdf').waitFor();
  await tap('offer.pdf', Buffer.from('%PDF-1.4\n%%EOF\n'));
  const pdfCard = page.locator('.result-card', { hasText: 'offer.pdf' });
  await pdfCard.waitFor();
  const [pdfTab] = await Promise.all([ctx.waitForEvent('page'), pdfCard.click()]);
  await pdfTab.close();
  await tap('prices.xlsx', Buffer.from('504b0506' + '00'.repeat(18), 'hex'));
  const sheet = page.locator('.result-card', { hasText: 'prices.xlsx' });
  await sheet.waitFor();
  const [dl] = await Promise.all([page.waitForEvent('download'), sheet.click()]);
  must(dl.suggestedFilename() === 'prices.xlsx', 'a spreadsheet is handed over as a file');
  // an ordinary page of a result keeps what was fetched and the names
  await wsSend(dev, { to: 'phones', type: 'text', ticket: 't_files1', key: 'ORCH-4202', body: { text: 'Half done.', update: { kind: 'result', title: 'New start page for the shop' }, ticket_view: { ...fileView([], []), files_total: undefined, away: undefined } } });
  await page.locator('#b-thread .msg-row', { hasText: 'Half done.' }).first().waitFor();
  must((await page.locator('.result-card').count()) === 4 && (await rowOf('keys.txt').count()) === 1, 'the fetched files stay on the ticket');
  await shot('files-after-1280');
  await narrow(); await shot('files-after-390'); await wide();

  // ---- Start: pins and the dashboard, a published file decrypted in the frame ----
  await page.locator('.x-filter [data-tab=start]').click();
  await page.locator('.x-start').first().waitFor();
  const dash = page.locator('[data-dashboard]');
  must((await dash.getAttribute('href')) === 'https://dash.example.org' && (await dash.getAttribute('target')) === '_blank' && /noopener/.test(await dash.getAttribute('rel')), 'the dashboard opens in a new tab, alone');
  const app = page.locator('a.x-tile', { hasText: 'Price board' });
  must((await app.getAttribute('target')) === '_blank' && (await app.getAttribute('href')) === 'https://apps.example.org/a/prices', 'a pinned app opens in a new tab');
  await shotAll('start-1280');
  await narrow();
  if (await page.locator('#b-thread [data-back]').isVisible()) await page.locator('#b-thread [data-back]').click();
  await page.locator('#tabbar [data-tab=start]').click();
  await page.locator('.x-start').first().waitFor();
  await shot('start-390');
  await wide();
  await page.locator('[data-view-pub]', { hasText: 'Price report' }).click();
  await frame.getByRole('heading', { name: 'Price report' }).waitFor();
  const fr2 = page.frames().find((f) => f.url().endsWith('/app/frame'));
  must(await fr2.evaluate(() => document.title !== 'ran'), 'the published page\'s own script did not run');
  must(pubHits.length >= 1 && !pubHits.some((h) => h.cookie), 'the frame fetched the published file with no cookie');
  await shot('published-1280');
  await narrow(); await shot('published-390'); await wide();

  must(!errors.length, 'no errors on the page: ' + errors.join(' | '));
  log('more: every check passed');
} catch (e) {
  console.error('FAIL: ' + (e && e.stack || e));
  if (errors.length) console.error('page errors: ' + errors.join(' | '));
  // what the page showed when it failed
  for (const pg of browser ? browser.contexts().flatMap((x) => x.pages()) : []) {
    await pg.screenshot({ path: OUT + '/failed.png' }).catch(() => {});
    console.error('page said: ' + (await pg.locator('#b-thread').innerText({ timeout: 2000 }).catch(() => '')).replace(/\s+/g, ' ').slice(0, 900));
  }
  process.exitCode = 1;
} finally {
  if (browser) await browser.close();
  voice.close(); publish.close();
}
