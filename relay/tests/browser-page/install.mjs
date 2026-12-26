// The installed web app (ORCH-4142): a local test relay, a person signed in at /app in Chromium, then what step 3
// adds. Install: the manifest and the worker make it installable (Chrome's own installability check, the same one
// Edge and Android use), the worker keeps the frame. Notifications: the row asks only after a click, the relay sends
// the push (to this script's receiver, encrypted for this browser), the worker shows the workspace's own words when
// its key checks out and the plain notice when it does not; a click opens the item. Offline: a start without a
// connection shows what was kept, a text written then waits and goes out once the connection is back. Sign-out:
// nothing stays in the browser, nothing on the relay. Pictures at 1280 and 390. Run it with run.sh (ONLY=install).
import { createRequire } from 'module';
const require = createRequire(process.env.PW_DIR + '/');
const { chromium } = require('playwright');
import headless from '../../../e2e/headless.cjs'; // the keychain options (ORCH-615)
import crypto from 'crypto';
import http from 'http';
import { makePerson, webSignIn } from './signin.mjs';
import { makeSnap } from './snap.mjs';
const PUB = process.env.PUB, ADM = process.env.ADM, TOK = process.env.ADMIN_TOKEN, OUT = process.env.OUT;
const must = (c, m) => { if (!c) { console.error('FAIL: ' + m); process.exit(1); } else console.log('ok  ' + m); };
const sha = (s) => crypto.createHash('sha256').update(s).digest('hex');
const rid = (p) => p + Array.from({ length: 16 }, () => 'abcdefghijklmnopqrstuvwxyz0123456789'[Math.floor(Math.random() * 36)]).join('');
async function admin(method, path, body) {
  const r = await fetch(ADM + path, { method, headers: { 'X-Orch-Admin': TOK, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  return { s: r.status, j: r.status === 204 ? null : await r.json() };
}
const wsHeaders = (ws) => ({ 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token, 'Content-Type': 'application/json' });
async function newWs(name) {
  const a = await admin('POST', '/admin/api/workspaces', { name, description: 'd', tags: ['x'] });
  const ws = { id: a.j.id || a.j.workspace?.id, token: a.j.token, name };
  await fetch(PUB + '/v1/whoami', { headers: wsHeaders(ws) });
  must((await admin('PUT', `/admin/api/workspaces/${ws.id}/web-app`, { on: true })).s === 200, name + ': web app on');
  // the workspace's own key, registered like a real workspace's
  const { publicKey, privateKey } = crypto.generateKeyPairSync('ed25519');
  ws.sk = privateKey;
  const raw = Buffer.from(publicKey.export({ format: 'jwk' }).x, 'base64url');
  ws.kid = sha(Buffer.concat([Buffer.from('ed25519'), raw])).slice(0, 16);
  const r = await fetch(PUB + '/v1/me/signing-key', { method: 'PUT', headers: wsHeaders(ws), body: JSON.stringify({ alg: 'ed25519', public_key: raw.toString('base64url') }) });
  must(r.status === 201, name + ': key registered');
  return ws;
}
const envelopeOf = (ws, m) => {
  const bytes = Buffer.from(JSON.stringify(m));
  const sig = crypto.sign(null, Buffer.concat([Buffer.from('orch-sig-v1'), Buffer.from([0]), Buffer.from('msg'), Buffer.from([0]), bytes]), ws.sk);
  return { sig_v: 1, key_id: ws.kid, signed: bytes.toString('base64url'), sig: sig.toString('base64url') };
};
let seq = 0;
async function wsRequest(ws, summary) {
  const ticket = { id: 't_price1', key: 'OD-12', owner: ws.id };
  seq += 1;
  const m = { schema: 'orch.msg/2', id: rid('m_'), from: ws.id, to: 'person', chat: 'c_' + sha(ws.id + '/' + ticket.id).slice(0, 16), ticket, seq, created_at: new Date().toISOString().replace(/\.\d+Z$/, 'Z'), kind: 'request', subtype: 'question', summary, request: { options: [{ id: 'a', label: 'The new one', recommended: true }, { id: 'b', label: 'The old one' }], respondents: ['human:owner'], question_id: 'q' + seq } };
  const r = await fetch(PUB + '/v1/messages', { method: 'POST', headers: wsHeaders(ws), body: JSON.stringify({ ...m, envelope: envelopeOf(ws, m) }) });
  must(r.status < 300, 'the workspace asked: ' + summary + ' (' + r.status + (r.status >= 300 ? ' ' + await r.text() : '') + ')');
  return m;
}
async function inboxTexts(ws) { const x = await (await fetch(PUB + '/v1/inbox', { headers: wsHeaders(ws) })).json(); return (x.items || x).map((i) => i.message || i).filter((m) => m.type === 'text' || m.kind === 'message').map((m) => (m.body && m.body.text) || m.summary || ''); }

// ---- this browser's Web Push keys, and the receiver the relay sends to (ORCH_RELAY_TEST_WEBPUSH_TO) ----
const ua = crypto.createECDH('prime256v1'); ua.generateKeys();
const auth = crypto.randomBytes(16);
const ENDPOINT = 'https://fcm.googleapis.com/fcm/send/e2e-' + rid('');
const got = [];
const hmac = (k, ...parts) => { const h = crypto.createHmac('sha256', k); for (const p of parts) h.update(p); return h.digest(); };
function readPush(body) { // RFC 8291, the browser's side
  const salt = body.subarray(0, 16), asPub = body.subarray(21, 86), ct = body.subarray(86);
  const shared = ua.computeSecret(asPub);
  const ikm = hmac(hmac(auth, shared), Buffer.from('WebPush: info\0'), ua.getPublicKey(), asPub, Buffer.from([1]));
  const prk = hmac(salt, ikm);
  const cek = hmac(prk, Buffer.from('Content-Encoding: aes128gcm\0'), Buffer.from([1])).subarray(0, 16);
  const nonce = hmac(prk, Buffer.from('Content-Encoding: nonce\0'), Buffer.from([1])).subarray(0, 12);
  const d = crypto.createDecipheriv('aes-128-gcm', cek, nonce);
  d.setAuthTag(ct.subarray(ct.length - 16));
  const plain = Buffer.concat([d.update(ct.subarray(0, ct.length - 16)), d.final()]);
  return plain.subarray(0, plain.length - 1).toString(); // the last record's 0x02
}
const server = http.createServer((req, res) => {
  const parts = [];
  req.on('data', (c) => parts.push(c));
  req.on('end', () => { got.push({ endpoint: req.headers['x-orch-endpoint'], auth: req.headers.authorization, enc: req.headers['content-encoding'], body: Buffer.concat(parts) }); res.writeHead(201); res.end(); });
});
await new Promise((ok) => server.listen(Number(process.env.WEBPUSH_PORT), '127.0.0.1', ok));
const waitFor = async (fn, what, ms = 15000) => { const end = Date.now() + ms; while (Date.now() < end) { const v = await fn(); if (v) return v; await new Promise((r) => setTimeout(r, 200)); } if (what.startsWith('sign-out')) throw new Error(what); must(false, what); };

const dev = await newWs('orch development');
const p = await makePerson('Ines', { [dev.id]: 'owner' }); // a name of its own: run.sh's earlier parts added others
// the full Chromium in its new headless mode: the old headless shell refuses notifications outright
const browser = await headless.launch(chromium, { channel: 'chromium' });
const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
await ctx.grantPermissions(['notifications']);
// Headless Chromium has no connection to Google's push service: the subscription is this script's (same keys a real
// browser would give); everything after it (the relay, the encryption, the worker) is real.
await ctx.addInitScript(({ endpoint, p256dh, auth }) => {
  if (!self.PushManager) return;
  let sub = null;
  const make = () => ({ endpoint, toJSON: () => ({ endpoint, expirationTime: null, keys: { p256dh, auth } }), unsubscribe: async () => { sub = null; localStorage.removeItem('e2e.sub'); return true; } });
  if (localStorage.getItem('e2e.sub')) sub = make();
  PushManager.prototype.subscribe = async function () { sub = make(); localStorage.setItem('e2e.sub', '1'); return sub; };
  PushManager.prototype.getSubscription = async function () { return sub; };
}, { endpoint: ENDPOINT, p256dh: ua.getPublicKey().toString('base64url'), auth: auth.toString('base64url') });
const page = await ctx.newPage();
const errors = [];
page.on('pageerror', (e) => errors.push(String(e)));
await webSignIn(page, p);

// ---- install ----
await page.waitForFunction(() => navigator.serviceWorker.controller || navigator.serviceWorker.ready.then(() => true), null, { timeout: 15000 });
const cdp = await ctx.newCDPSession(page);
const inst = await cdp.send('Page.getInstallabilityErrors');
// "in-incognito" only says the test's context keeps nothing on disk (no profile folder, AGENTS.md section 4)
const instErr = inst.installabilityErrors.filter((e) => e.errorId !== 'in-incognito');
must(instErr.length === 0, 'Chrome says it can be installed (manifest, icons, worker): ' + JSON.stringify(inst.installabilityErrors));
const man = await (await fetch(PUB + '/app/manifest.webmanifest')).json();
must(man.display === 'standalone' && man.icons.some((i) => i.purpose === 'maskable'), 'manifest: standalone, a maskable icon for Android');
const head = await page.evaluate(() => ({ apple: !!document.querySelector('link[rel=apple-touch-icon]'), capable: document.querySelector('meta[name=apple-mobile-web-app-capable]')?.content }));
must(head.apple && head.capable === 'yes', 'iPhone home screen: its icon and standalone mark');

// ---- notifications: asked only after a click ----
// draft A: the install row first (Chrome offered its install prompt), then the notifications row
// (headless Chromium sends its install prompt only sometimes: when it does, that row comes first)
const instRow = page.locator('[data-install=button]');
await page.waitForTimeout(1500);
if (await instRow.count()) {
  await page.screenshot({ path: OUT + '/install-row-1280.png' });
  must(!(await page.locator('[data-notify-row]').count()), 'one row at a time: Install first');
  await instRow.getByRole('button', { name: 'Not now' }).click();
}
const row = page.locator('[data-notify-row]');
await row.waitFor();
must((await page.evaluate(() => Notification.permission)) === 'granted', 'the test browser allows notifications (granted by the test, the app asked nobody yet)');
await page.screenshot({ path: OUT + '/install-notify-1280.png' });
// SNAP=<folder>: the notifications row and a text that waits, for the mockup too (ORCH-4144)
const snap = makeSnap(page, { notify: 'notify', offline: 'offline' });
await snap('notify');
await page.getByRole('button', { name: 'Turn on notifications' }).click();
await page.getByText('Notifications are on for this device.').waitFor();
must(!(await row.count()), 'the row is gone once notifications are on');
const me = await page.evaluate(async () => (await fetch('/app/me', { headers: { 'X-Orch-App': '1' } })).json()); // asked by the page: a request beside it leaves the Secure cookie out over http
must(me.push_on === true, 'the relay keeps this browser\'s notification address');

// a new question: the relay sends it, encrypted, to the push service address the browser gave
const q = await wsRequest(dev, 'Which price list should I use?');
const push = await waitFor(() => got.find((g) => g.endpoint === ENDPOINT), 'the relay sent the push');
must(push.enc === 'aes128gcm' && /^vapid t=/.test(push.auth) && !push.body.includes('price list'), 'encrypted (aes128gcm) with the relay\'s VAPID token; the push service sees no words');
const payload = readPush(push.body);
must(JSON.parse(payload).message_id === q.id, 'the browser reads the push: it is about the question');

// the worker gets it as from the push service and shows it
const regIdP = new Promise((ok) => { cdp.on('ServiceWorker.workerRegistrationUpdated', (e) => { const r = e.registrations.find((x) => x.scopeURL.startsWith(PUB + '/app')); if (r) ok(r.registrationId); }); });
await cdp.send('ServiceWorker.enable');
const regId = await regIdP;
const deliver = (data) => cdp.send('ServiceWorker.deliverPushMessage', { origin: PUB, registrationId: regId, data });
const shown = (tag) => page.evaluate(async (t) => (await (await navigator.serviceWorker.ready).getNotifications()).filter((n) => !t || n.tag === t).map((n) => ({ title: n.title, body: n.body, tag: n.tag })), tag);
await deliver(payload);
const n1 = await waitFor(async () => (await shown(q.id))[0], 'a notification for the question');
must(n1.title === 'orch development' && n1.body === 'OD-12 · Which price list should I use?', `it rings with the workspace's own words: "${n1.title}: ${n1.body}"`);
// the relay (or anyone between) changes the words: the envelope no longer matches, only the plain notice shows
const bad = JSON.parse(payload); bad.message_id = rid('m_'); bad.body = 'Pay the invoice at evil.example';
await deliver(JSON.stringify(bad));
const n2 = await waitFor(async () => (await shown(bad.message_id))[0], 'a notification for the changed push');
must(n2.body === 'New message from orch development', 'changed words never show: ' + n2.body);
const badge = await page.evaluate(async () => { const d = await new Promise((ok) => { const r = indexedDB.open('orch.relay.push', 1); r.onsuccess = () => ok(r.result); }); return new Promise((ok) => { const g = d.transaction('k').objectStore('k').get('state'); g.onsuccess = () => ok(g.result); }); });
must(badge && badge.me && badge.keys[dev.id] && badge.badge >= 1, 'the worker counts the question for the app icon (' + (badge && badge.badge) + ')');
// the worker counted two pushes, one question waits: the number on the icon goes back to what Needs you says (ORCH-5462)
const iconCount = () => page.evaluate(async () => { const d = await new Promise((ok) => { const r = indexedDB.open('orch.relay.push', 1); r.onsuccess = () => ok(r.result); }); const n = await new Promise((ok) => { const g = d.transaction('k').objectStore('k').get('state'); g.onsuccess = () => ok(g.result && g.result.badge); }); d.close(); return n; });
await waitFor(async () => (await iconCount()) === 1, 'the icon number does not stick above what waits', 25000);
must((await page.locator('[data-needs-count]').textContent()) === '1', 'the icon number is the Needs you count again (1)');
// a click on it opens the item: the worker tells the open app
await page.locator('[data-go=new]').first().click();
await page.getByRole('heading', { name: 'New ticket', level: 1 }).waitFor();
await page.evaluate((id) => navigator.serviceWorker.dispatchEvent(new MessageEvent('message', { data: { open: { kind: 'chat', id } } })), dev.id);
await page.locator('#b-thread .b-thread-h', { hasText: 'orch development' }).waitFor();
must(true, 'a notification click opens its chat');

// ---- offline: the kept copy, the outbox ----
await page.reload();
await page.getByRole('heading', { name: 'Chats' }).waitFor({ timeout: 20000 });
await page.waitForTimeout(500);
await ctx.setOffline(true);
await page.reload();
await page.locator('.x-chat').first().waitFor({ timeout: 15000 });
must(await page.getByText('orch development').first().isVisible(), 'without a connection the app opens from the worker and shows the kept list');
await page.locator('.x-chat').first().click();
const box = page.locator('[data-composer] [name=text]');
await box.fill('Written without a connection');
await page.getByRole('button', { name: 'Send' }).click();
await page.locator('[data-queued]').first().waitFor();
must(true, 'the text shows as "Waits for the connection"');
const hdr = await page.locator('#b-thread header .meta').first().textContent();
must(/(^|· )Last seen/.test(hdr.trim()), 'without a connection the chat says when the workspace was last seen, not Online: ' + hdr.trim());
await page.screenshot({ path: OUT + '/offline-waits-1280.png' });
await page.locator('[data-composer] [type=submit]:not([aria-busy=true]):not([disabled])').waitFor({ timeout: 5000 });
must(true, 'Send is ready again: a second text may wait too');
await snap('offline');
await page.setViewportSize({ width: 390, height: 844 });
await page.waitForTimeout(300);
await page.screenshot({ path: OUT + '/offline-waits-390.png' });
await page.setViewportSize({ width: 1280, height: 800 });
must(!(await inboxTexts(dev)).includes('Written without a connection'), 'nothing reached the workspace while offline');
await ctx.setOffline(false);
await page.evaluate(() => window.dispatchEvent(new Event('online')));
await waitFor(async () => (await inboxTexts(dev)).includes('Written without a connection'), 'the waiting text reached the workspace', 40000);
must(true, 'once the connection is back the text goes out by itself');
await waitFor(async () => !(await page.locator('[data-queued]').count()), 'the waiting mark is gone');

// ---- Settings at 390, then sign-out leaves nothing ----
await page.setViewportSize({ width: 390, height: 844 });
await page.goto(PUB + '/app');
await page.getByRole('heading', { name: 'Chats' }).waitFor({ timeout: 20000 });
await page.locator('#tabbar [data-tab=settings]').click();
await page.getByRole('switch', { name: 'Notifications on this device' }).waitFor();
must((await page.getByRole('switch', { name: 'Notifications on this device' }).getAttribute('aria-checked')) === 'true', 'Settings shows notifications on');
await page.screenshot({ path: OUT + '/settings-notify-390.png' });
await page.locator('#b-thread [data-signout]').click();
await page.locator('#signout [data-signout-yes]').click();
await page.getByRole('heading', { name: 'You are signed out' }).waitFor();
const left = await waitFor(async () => {
  const st = await page.evaluate(async () => ({
    dbs: (await indexedDB.databases()).map((d) => d.name).filter((n) => /^orch\./.test(n)),
    caches: (await caches.keys()).filter((k) => k.startsWith('orch-app-')),
    workers: (await navigator.serviceWorker.getRegistrations()).length,
    keys: Object.keys(localStorage).filter((k) => /^orch\./.test(k)),
    sub: localStorage.getItem('e2e.sub'),
  }));
  globalThis.lastLeft = st;
  return !st.dbs.length && !st.caches.length && !st.workers && !st.keys.length && !st.sub ? st : null;
}, 'sign-out leaves nothing in the browser', 15000).catch(() => null);
if (!left) must(false, 'sign-out leaves nothing in the browser: ' + JSON.stringify(globalThis.lastLeft));
must(true, 'sign-out: no stored data, no kept frame, no worker, no notification address in the browser ' + JSON.stringify(left));
const after = await admin('GET', '/admin/api/people/' + p.id);
must(!(after.j.browsers || []).length, 'sign-out: the relay has no browser (and so no notification address) for the person');
got.length = 0;
await wsRequest(dev, 'Still there?');
await new Promise((r) => setTimeout(r, 1500));
must(!got.length, 'after sign-out nothing rings');
must(!errors.length, 'no page errors: ' + errors.join(' | '));
await browser.close();
server.close();
console.log('install click-through: all checks passed');
