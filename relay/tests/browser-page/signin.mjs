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
