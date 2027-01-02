// Sign-in helpers for the relay web app click-throughs (ORCH-4140): a person the admin adds, set up through the
// relay's setup API (password + authenticator), and the browser's sign-in at /app through the relay's own pages.
import crypto from 'crypto';

const PUB = process.env.PUB, ADM = process.env.ADM, TOK = process.env.ADMIN_TOKEN;
export const PASSWORD = 'correct horse battery staple';

async function admin(method, path, body) {
  const r = await fetch(ADM + path, { method, headers: { 'X-Orch-Admin': TOK, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  return { s: r.status, j: r.status === 204 ? null : await r.json() };
}

function b32dec(s) {
  const A = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  let buf = 0, bits = 0; const out = [];
  for (const ch of s.replace(/ /g, '')) { buf = (buf << 5) | A.indexOf(ch); bits += 5; if (bits >= 8) { out.push((buf >>> (bits - 8)) & 255); bits -= 8; } }
  return Buffer.from(out);
}

export function totp(secret, step) {
  const msg = Buffer.alloc(8); msg.writeBigUInt64BE(BigInt(step));
  const h = crypto.createHmac('sha1', secret).update(msg).digest();
  const o = h[h.length - 1] & 15;
  const n = ((h[o] & 127) << 24) | (h[o + 1] << 16) | (h[o + 2] << 8) | h[o + 3];
  return String(n % 1e6).padStart(6, '0');
}

/// A person with rights on the workspaces (`{ws_id: 'member' | 'owner'}`), set up and ready to sign in.
export async function makePerson(name, rights) {
  const a = await admin('POST', '/admin/api/people', { name, workspaces: rights });
  if (a.s !== 201) throw new Error('add person ' + a.s + ' ' + JSON.stringify(a.j));
  const token = a.j.setup_url.split('#')[1];
  const h = { 'Content-Type': 'application/json', Origin: PUB };
  const st = await (await fetch(PUB + '/signin/setup/start', { method: 'POST', headers: h, body: JSON.stringify({ token }) })).json();
  const secret = b32dec(st.key);
  const step = Math.floor(Date.now() / 1000 / 30) - 1;
  const r = await fetch(PUB + '/signin/setup/finish', { method: 'POST', headers: h, body: JSON.stringify({ token, password: PASSWORD, code: totp(secret, step) }) });
  if (r.status !== 200) throw new Error('setup ' + r.status + ' ' + (await r.text()));
  const j = await r.json();
  return { id: a.j.id, name, secret, recovery: [...j.recovery_codes], used: step };
}

/// A code the relay takes now: the authenticator's code of a step not used yet, else a recovery code.
export function nextCode(p) {
  const step = Math.floor(Date.now() / 1000 / 30);
  if (step > p.used) { p.used = step; return totp(p.secret, step); }
  return p.recovery.shift();
}

/// A phone signs in as the app does (ORCH-6954): the relay's own pages, back with a one-time code, the token.
/// Each from an address of its own: the relay takes 10 sign-in starts an hour from one.
let phones = 0;
export async function phoneSignIn(p, name, publicKey) {
  const b64u = (b) => Buffer.from(b).toString('base64url'), from = { 'X-Forwarded-For': '198.51.100.' + (++phones) };
  const verifier = b64u(crypto.randomBytes(32)), state = b64u(crypto.randomBytes(16));
  const post = (path, type, body, h = {}) => fetch(PUB + path, { method: 'POST', redirect: 'manual', headers: { 'Content-Type': type, ...from, ...h }, body });
  const json = (path, body) => post(path, 'application/json', JSON.stringify(body));
  const form = (path, f, h) => post(path, 'application/x-www-form-urlencoded', new URLSearchParams(f).toString(), { Origin: PUB, ...h });
  const st = await json('/v1/phone/signin', { code_challenge: b64u(crypto.createHash('sha256').update(verifier).digest()), code_challenge_method: 'S256', state, name });
  if (st.status !== 201) throw new Error('phone sign-in ' + st.status + ' ' + (await st.text()));
  const page = new URL((await st.json()).url).pathname;
  const pw = await form(page + '/password', { name: p.name, password: PASSWORD });
  const cookie = pw.headers.getSetCookie().find((c) => c.startsWith('orch_signin_f')).split(';')[0];
  const done = await form(page + '/code', { code: nextCode(p) }, { Cookie: cookie });
  const back = new URL(done.headers.get('location') || 'orch://none');
  if (back.searchParams.get('state') !== state) throw new Error('phone code page ' + done.status);
  const r = await json('/v1/phone/signin/token', { code: back.searchParams.get('code'), code_verifier: verifier, ...(publicKey ? { public_key: publicKey } : {}) });
  if (r.status !== 201) throw new Error('phone token ' + r.status + ' ' + (await r.text()));
  const j = await r.json();
  return { id: j.phone_id, token: j.token };
}

/// The browser signs in at /app with the person's account (name, password, code) and lands in the app (land: false
/// returns once the relay sent it back to /app, before the list is there).
export async function webSignIn(page, p, { shared = false, land = true } = {}) {
  await page.goto(PUB + '/app');
  await page.getByRole('heading', { name: 'Sign in' }).waitFor();
  if (shared) await page.getByLabel('This is a shared computer').check();
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.waitForURL(/\/signin\/sf_/);
  await page.getByLabel('Name').fill(p.name);
  await page.getByLabel('Password').fill(PASSWORD);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.getByLabel('Code from your authenticator app').fill(nextCode(p));
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.waitForURL(PUB + '/app');
  if (land) await page.getByRole('heading', { name: 'Chats' }).waitFor({ timeout: 20000 });
  return page;
}

/// The web device the person signed in with last (its id, from the admin's People page).
/// The page makes the device a moment after it lands on /app (its own token exchange), so a sign-in with
/// land:false can ask before it exists: wait for it (ORCH-4433, release 92 run 50102205084).
/// timeout 0 looks once and may give undefined (the checks that a sign-out left no browser).
export async function browserOf(p, { timeout = 15000 } = {}) {
  const until = Date.now() + timeout;
  for (;;) {
    const r = await admin('GET', '/admin/api/people/' + p.id);
    const b = (r.j.browsers || [])[0];
    if (b || timeout === 0) return b;
    if (Date.now() > until) throw new Error('no signed-in browser for ' + p.name + ' after ' + timeout + ' ms');
    await new Promise((res) => setTimeout(res, 200));
  }
}
