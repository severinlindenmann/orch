// Login 4 (ORCH-3034): the old ways in are gone and nobody signed in is locked out by surprise.
// 1. An old /go/ bookmark opens the sign-in card with a note that it no longer works; the card says whom to ask for a
//    sign-in link and names no token (the command for the person who runs the workspace comes last).
// 2. A browser that logged in with a token before the update (its record written as an older orch left it) still
//    acts as the profile it picked, cannot pick another one, and logs out from the "You:" menu.
// 3. ORCH-3438: signed out, no part of the dashboard shows, not even for a moment: the server sends the sign-in page
//    alone, and a sign-in that ends while the dashboard is open hides it (nothing behind can be seen, clicked or tabbed);
//    a signed-in browser that comes from another site still lands in the dashboard.
// a page call that a navigation still going on can destroy: wait for that page to load and try again
async function settled(page, call, tries = 5) {
  for (let i = 1; ; i++) {
    try { return await call(); } catch (e) {
      if (i >= tries || !/Execution context was destroyed|navigat/i.test(String(e && e.message))) throw e;
      await page.waitForLoadState('load').catch(() => {});
    }
  }
}

// the key-folder records of an older orch: a token (hash only) and its browser session with the profile "Clara"
const LEGACY = [
  'import hashlib, json, secrets, sys, time',
  'from pathlib import Path',
  'from orch import dashlogin, home',
  'from orch import whoami as people',
  'root = Path(sys.argv[1]); d = home.key_dir(root); now = int(time.time())',
  'sha = lambda v: hashlib.sha256(v.encode()).hexdigest()',
  'if "Clara" not in people.load(root)["people"]: people.add(root, "Clara")',
  'tid = secrets.token_hex(4); sid = secrets.token_hex(8)',
  'cookie = sid + "." + secrets.token_urlsafe(32); page = secrets.token_urlsafe(32)',
  'tf, sf = d / "dashboard-tokens.json", d / "dashboard-sessions.json"',
  'tokens = json.loads(tf.read_text())["tokens"] if tf.exists() else []',
  'tokens.append({"id": tid, "label": "", "sha256": sha("odt_" + tid), "created": now, "expires": now + 86400, "revoked": False})',
  'home._write_private(tf, json.dumps({"tokens": tokens}))',
  'rows = json.loads(sf.read_text())["sessions"] if sf.exists() else []',
  'rows.append({"sid": sid, "door": "token", "cookie_sha256": sha(cookie), "page_sha256": sha(page), "token": tid, "created": now, "last_used": now, "expires": now + 86400, "device": "Chrome on Linux", "person": "Clara"})',
  'home._write_private(sf, json.dumps({"sessions": rows}))',
  'print(json.dumps({"name": dashlogin.cookie_name(root), "cookie": cookie, "page": page}))',
].join('\n');

module.exports = {
  name: 'Sign-in card, an old bookmark and an old token browser',
  covers: ['session:me', 'session:logout'],
  async run({ page, open, reload, python, workspace, must, signedOut, shot }) {
    await open('#home');
    const base = new URL(page.url()).origin;
    // the click-throughs share one signed-in browser: keep its sign-in and put it back at the end
    const ctx = page.context(), cookies = await ctx.cookies();
    const secret = await page.evaluate(() => localStorage.getItem('orch_page_secret'));
    // 3c. signed in, arriving from another site (the way back from the relay, a link elsewhere): the SameSite=Strict
    //     cookie stays off that page request, so the sign-in page comes first and reloads itself into the dashboard
    await page.goto('data:text/html,' + encodeURIComponent(`<a id="go" href="${base}/#tickets">open</a>`));
    await page.click('#go');
    await page.locator('#side-nav a').first().waitFor({ timeout: 20000 });
    must(!(await page.locator('.door').count()), 'a signed-in browser from another site is asked to sign in');
    // 4a. signed in, a broken sign-in link changes nothing (ORCH-4883)
    await page.goto('about:blank');
    await page.goto(`${base}/#launch=abc`);
    await page.locator('#side-nav a').first().waitFor({ timeout: 20000 });
    must(!(await page.locator('.door').count()), 'a signed-in browser loses its dashboard over a broken sign-in link');
    try {
      await ctx.clearCookies();
      signedOut(true); // every read is refused until a sign-in (ORCH-481): those 401s are no error
      await page.evaluate(() => { localStorage.removeItem('orch_page_secret'); sessionStorage.removeItem('orch_page_secret'); });
      // 3a. the sign-in ended while the dashboard was open: the sign-in covers it, the dashboard behind is hidden and inert
      await page.evaluate(() => window.orchLogin.showLogin());
      await page.locator('[data-testid="login-door"]').waitFor({ timeout: 20000 });
      const behind = await page.evaluate(() => { const s = document.querySelector('body > .shell'); return s && { shown: getComputedStyle(s).display !== 'none', inert: s.hasAttribute('inert') }; });
      must(behind && !behind.shown && behind.inert, `the dashboard stays usable behind the sign-in: ${JSON.stringify(behind)}`);
      // 3b. a fresh signed-out load: the page the server sends has no menu, page or button of the dashboard
      const sent = await (await ctx.request.get(`${base}/`, { headers: { Accept: 'text/html' } })).text();
      must(/data-signin-only/.test(sent) && !/id="side-nav"|class="shell"|New ticket|app\.js/.test(sent), 'a signed-out browser gets the dashboard page');
      await page.goto(`${base}/index.html#tickets`);  // another path: a fresh load, not only a new hash
      await page.locator('[data-testid="login-door"]').waitFor({ timeout: 20000 });
      must(!(await page.locator('.shell, #side-nav, .topbar').count()), 'the dashboard is in the signed-out page');
      must(!(await page.locator('#signin-wait').count()), 'the sign-in page still says Loading under the sign-in');
      // 4. a sign-in link whose code is cut off, too long or has other characters (ORCH-4883): the sign-in says so
      for (const code of ['abc', 'a'.repeat(70), 'abc.def%20ghi']) {
        await page.goto('about:blank');  // a fresh load, not only a new hash
        await page.goto(`${base}/#launch=${code}`);
        await page.locator('[data-testid="login-door"]', { hasText: 'This sign-in link did not work.' }).waitFor({ timeout: 20000 });
        must(!/launch=/.test(page.url()), `the broken code stays in the address bar: ${page.url()}`);
        await shot(`cut-off-link-${code.length}`);
      }
      // 1. an old bookmark
      await page.goto(`${base}/go/${'b'.repeat(43)}`);
      const door = page.locator('[data-testid="login-door"]');
      // the card can open a moment before its note and is then replaced by the one with the note
      await door.locator('.door-notice').waitFor({ timeout: 20000 }).catch(() => {});
      const text = await door.innerText();
      must(/This sign-in bookmark no longer works/.test(text), 'an old bookmark gives no note');
      must(/Ask that person/.test(text) && /sign-in link/.test(text), 'the sign-in card does not say whom to ask');
      must(!/token/i.test(text) && !(await door.locator('input').count()), 'the sign-in card still asks for a token');
      must(/run orch login\b/.test(text) && text.indexOf('Is this your own workspace?') < text.indexOf('Did someone send you this address?'), 'the sign-in card does not tell the owner first to run orch login');
      must(!/signin=bookmark|\/go\//.test(page.url()), `the old address stays in the address bar: ${page.url()}`);
      // 2. a browser that logged in with a token before the update
      const old = JSON.parse(python(LEGACY, workspace));
      await ctx.addCookies([{ name: old.name, value: old.cookie, url: base }]);
      await page.evaluate(v => localStorage.setItem('orch_page_secret', v), old.page);
      signedOut(false);
      await reload();  // a fresh page load: login.js asks /session/me with the old browser's cookie and page key
      await page.locator('[data-testid="person-switch"]', { hasText: 'Clara' }).waitFor({ timeout: 20000 });
      must(!(await page.locator('[data-testid="login-door"], [data-testid="profile-picker"]').count()), 'an old token browser is asked to sign in or pick again');
      // no other profile from this browser: the server says why
      const r = await ctx.request.post(`${base}/session/profile`, { data: { name: 'Severin' }, headers: { Origin: base, 'X-Orch-Page': old.page } });
      must(r.status() === 410 && /You act as the person you signed in as/.test(await r.text()), `a profile could still be picked: ${r.status()}`);
      // Log out from the You menu
      await page.locator('[data-testid="person-switch"]').click();
      signedOut(true);
      await Promise.all([
        page.waitForResponse(x => x.url().endsWith('/session/logout'), { timeout: 20000 }),
        page.locator('[data-testid="logout"]').click(),
      ]);
      await page.waitForFunction(() => document.readyState === 'complete' && !document.querySelector('[data-testid="logout"]')
        && !(window.orchLogin && window.orchLogin.token()), null, { timeout: 20000 });
      const res = await ctx.request.get(`${base}/session/me`, { headers: { 'Cache-Control': 'no-store' } });
      const me = await res.json().catch(() => ({}));
      must(res.status() === 401 || (res.ok() && me.login !== 'token'), 'after Log out the browser still has its token login');
    } finally {
      await ctx.clearCookies();
      await ctx.addCookies(cookies);
      await settled(page, () => page.evaluate(v => localStorage.setItem('orch_page_secret', v || ''), secret));
      signedOut(false);
      await reload();
    }
  },
};
