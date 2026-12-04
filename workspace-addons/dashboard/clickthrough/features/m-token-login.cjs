// Log in with a token (ORCH-1035): the person makes a token in their terminal, a browser that is not signed in gets
// the login screen, pastes it, picks a profile ("Who is using orch?"), acts as that profile, stays logged in after a
// reload, and logs out from the "You:" menu. On the demo's own address (127.0.0.1) the page itself loads without a
// sign-in, so the click-through opens the login screen the way a refused click does (window.orchLogin.showLogin).
// a page call that a navigation still going on can destroy: wait for that page to load and try again
async function settled(page, call, tries = 5) {
  for (let i = 1; ; i++) {
    try { return await call(); } catch (e) {
      if (i >= tries || !/Execution context was destroyed|navigat/i.test(String(e && e.message))) throw e;
      await page.waitForLoadState('load').catch(() => {});
    }
  }
}

module.exports = {
  name: 'Log in with a token and pick a profile',
  covers: ['session:login', 'session:me', 'session:profile', 'session:logout'],
  async run({ page, open, reload, python, workspace, must, signedOut }) {
    // what `orch dashboard token new|list|revoke` runs (the demo runs the dashboard from source, not as an add-on command)
    const tokens = (what, arg = '') => JSON.parse(python(
      'import json, sys\nfrom pathlib import Path\nfrom orch import dashlogin\nroot = Path(sys.argv[1])\nwhat = sys.argv[2]\n' +
      'if what == "new":\n    t, e = dashlogin.new_token(root, "click-through")\n    print(json.dumps({"token": t, **e}))\n' +
      'elif what == "list":\n    print(json.dumps(dashlogin.list_tokens(root)))\n' +
      'else:\n    print(json.dumps(dashlogin.revoke_token(root, sys.argv[3])))\n', workspace, what, arg));
    const made = tokens('new');
    must(/^odt_/.test(made.token) && made.state === 'active', 'no working token was made');
    // a browser that never signed in: no cookie, no page key
    await open('#home');
    // the click-throughs share one signed-in browser: keep its sign-in and put it back at the end
    const ctx = page.context(), cookies = await ctx.cookies();
    const secret = await page.evaluate(() => localStorage.getItem('orch_page_secret'));
    // put the shared sign-in back even when a step below fails: without it every later click-through is refused (403)
    try {
      await ctx.clearCookies();
      signedOut(true);  // every read is refused until the token login (ORCH-481): those 401s are no error
      await page.evaluate(() => { localStorage.removeItem('orch_page_secret'); sessionStorage.removeItem('orch_page_secret'); });
      await reload();
      await page.evaluate(() => window.orchLogin.showLogin());
      await page.locator('[data-testid="login-door"]').waitFor();
      const doorText = await page.locator('[data-testid="login-door"]').innerText();
      must(/Log in with your token/.test(doorText), 'the login screen does not ask for the token');
      // ORCH-1851: someone without a token reads whom to ask and what for, and the command comes last
      must(/Ask the person who sent you this address/.test(doorText) && /sign-in link or a token/.test(doorText), 'the login screen does not say whom to ask');
      must(doorText.indexOf('orch dashboard open --print') > doorText.indexOf('Ask the person'), 'the command comes before the human route');
      // a wrong token: the error says what to do, the field keeps working
      await page.locator('#door-token').fill('odt_wrong');
      await page.locator('[data-testid="login-door"] button[type=submit]').click();
      await page.locator('#door-token-err:not([hidden])').waitFor();
      must(/Ask the person who gave it to you/.test(await page.locator('#door-token-err').innerText()), 'a wrong token gives no next step');
      await page.locator('#door-token').fill(made.token);
      await Promise.all([page.waitForNavigation(), page.locator('[data-testid="login-door"] button[type=submit]').click()]);
      signedOut(false);
      // first time: the profile picker; add a profile (the demo list may be empty)
      await page.locator('[data-testid="profile-picker"]').waitFor();
      const add = page.locator('[data-testid="profile-picker"] .profile.add');
      if (await add.count()) await add.click();
      await page.locator('[data-testid="profile-picker"] input[name=name]').fill('Clara');
      await page.locator('[data-testid="profile-picker"] .profiles-add button[type=submit]').click();
      await page.locator('[data-testid="profile-picker"]').waitFor({ state: 'detached' });
      await page.locator('[data-testid="person-switch"]', { hasText: 'Clara' }).waitFor({ timeout: 20000 });
      await reload();
      must(!(await page.locator('[data-testid="login-door"]').count()), 'after a reload the browser is not logged in any more');
      // the page draws from its state first and learns this browser's profile from /session/me a moment later
      // (login.js setPerson, then app.js asBrowserPerson): read the name once it came, not the first picture
      // (ORCH-2729: CI read the computer's person in that moment, twice on 1 Dec)
      const clara = await page.locator('[data-testid="person-switch"]', { hasText: 'Clara' }).waitFor({ timeout: 15000 }).then(() => true, () => false);
      must(clara, 'after a reload the profile is not Clara');
      const listed = tokens('list');
      must(listed.some(t => t.id === made.id && t.state === 'active'), 'the token list does not show the token');
      // log out from the You menu
      await page.locator('[data-testid="person-switch"]').click();
      // Log out posts /session/logout and then reloads the page; on a busy machine an earlier navigation event can end
      // waitForNavigation before that reload, which then destroys a page.evaluate made too early (develop 22 Nov).
      // Wait for the reloaded page itself: no Log out item (the token is gone), and read /session/me in a way that
      // survives a navigation still going on.
      signedOut(true);
      await Promise.all([
        page.waitForResponse(r => r.url().endsWith('/session/logout'), { timeout: 20000 }),
        page.locator('[data-testid="logout"]').click(),
      ]);
      await page.waitForFunction(() => document.readyState === 'complete' && !document.querySelector('[data-testid="logout"]')
        && !(window.orchLogin && window.orchLogin.token()), null, { timeout: 20000 });
      // asked outside the page: with every read behind the sign-in (ORCH-481) a logged-out browser gets 401 here
      const res = await ctx.request.get(new URL('/session/me', page.url()).href, { headers: { 'Cache-Control': 'no-store' } });
      const me = await res.json().catch(() => ({}));
      must(res.status() === 401 || (res.ok() && me.login && me.login !== 'token'), 'after Log out the browser still has its token login');
    } finally {
      try { tokens('revoke', made.id); } catch (_) { /* revoked or never used */ }
      await ctx.clearCookies();
      await ctx.addCookies(cookies);
      await settled(page, () => page.evaluate(v => localStorage.setItem('orch_page_secret', v || ''), secret));
      signedOut(false);
    }
  },
};
