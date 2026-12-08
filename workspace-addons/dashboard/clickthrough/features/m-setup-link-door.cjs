// A setup link (`orch login --setup`, ORCH-3035) opens the setup steps in a fresh browser, every time (ORCH-3307).
// A browser that never signed in got 401 on the page's first data calls; session.js then asked login.js for the
// login, which first asks the server which door to show (/signin/door). Meanwhile the setup link is checked
// (/signin/link) and the setup steps open. Since ORCH-3438 a browser that is not signed in gets the sign-in page alone
// (no dashboard, so no data call at all): the login is asked here by hand, as a refused call would. The 6 Dec validation run behind an https proxy saw the token door open
// over the setup steps when the setup steps opened while the login was still waiting for its door answer.
// The page's first data calls keep their real speed here (a delay on them hid the bug in that run). Only the two
// sign-in answers are held back (the setup link's until the refused calls asked for the login), so each order is
// tried for sure: nothing held back; the setup steps open while the login waits for its door answer (the bug); the
// login's door answer comes before the setup link's answer. At the end the shared signed-in browser reloads: a setup
// link made for the first person signs out no browser that is signed in already.
const wait = ms => new Promise(done => setTimeout(done, ms));
const within = (promise, ms) => Promise.race([promise, wait(ms)]);

module.exports = {
  name: 'A setup link opens the setup steps, not the sign-in card',
  covers: ['session:me'],
  async run({ page, base, open, reload, python, workspace, must }) {
    // what `orch login --setup` runs: a one-use link for the first person (nobody is set up in the demo); it stays
    // good until someone finishes the setup, which this click-through never does
    const link = python('import sys\nfrom pathlib import Path\nfrom orch import signin\nprint(signin.setup_link(Path(sys.argv[1])))',
      workspace).trim();
    must(/^[A-Za-z0-9_-]{32,64}$/.test(link), 'no setup link was made');
    const browser = page.context().browser();
    for (const order of ['as it comes', 'setup opens while the login waits', 'login answer first']) {
      // a fresh browser: no cookie, no page key (the shared signed-in page of the other click-throughs stays as it is)
      const ctx = await browser.newContext();
      try {
        const p = await ctx.newPage();
        const crashed = [], reads = [];
        let refusedAt = 0, linkAt = 0;  // when the first refused data call came back; when the setup link was answered
        p.on('pageerror', e => crashed.push(String(e.message)));
        p.on('response', r => {
          const at = new URL(r.url()).pathname;
          if (at.startsWith('/api/')) { reads.push(r.status()); if (r.status() === 401 && !refusedAt) refusedAt = Date.now(); }
          if (at === '/signin/link') linkAt = Date.now();
        });
        const setupShown = () => p.locator('[data-testid="setup-door"]').waitFor({ timeout: 8000 }).catch(() => {});
        let doorAsked, doorAnswered;
        const asked = new Promise(done => { doorAsked = done; });
        const answered = new Promise(done => { doorAnswered = done; });
        if (order !== 'as it comes') {
          await p.route(u => new URL(u).pathname === '/signin/link', async route => {
            // the setup link's answer waits until the login asked for its door (and, in the last order, got it); with
            // the fix the login does not ask while a setup link is checked, so it goes on after a short while
            await within(order === 'login answer first' ? answered : asked, 2000);
            await route.continue();
          });
          await p.route(u => new URL(u).pathname === '/signin/door', async route => {
            doorAsked();
            if (order === 'setup opens while the login waits') await setupShown();
            await route.continue();
          });
          p.on('requestfinished', r => { if (new URL(r.url()).pathname === '/signin/door') doorAnswered(); });
        }
        await p.goto(new URL('/#setup=' + link, base).href);
        // what a refused call does (session.js asks login.js for the login), while the setup link is still checked
        if (order !== 'as it comes') { await p.evaluate(() => window.orchLogin.showLogin()); refusedAt = Date.now(); }
        await p.locator('[data-testid="setup-door"], [data-testid="login-door"]').first().waitFor({ timeout: 15000 });
        await p.waitForTimeout(1500);  // every call came back and the page answered it
        must(!reads.length, `${order}: the sign-in page read data: ${reads.join(', ')}`);  // ORCH-3438
        if (order !== 'as it comes') must(refusedAt && refusedAt < linkAt, `${order}: the setup link was answered before the login was asked, so the race was not tried`);
        must(!(await p.locator('[data-testid="login-door"]').count()), `${order}: the sign-in card opened over the setup steps`);
        const door = p.locator('[data-testid="setup-door"]');
        must(await door.count() === 1, `${order}: the setup steps are not shown`);
        must(await door.locator('input[name=name]').count() === 1 && await door.locator('input[name=password]').count() === 1,
          `${order}: the setup steps do not ask for a name and a password`);
        must(!/[#&]setup=/.test(p.url()), `${order}: the setup link stays in the address bar`);
        must(!crashed.length, `${order}: the page failed: ${crashed.join('; ')}`);
      } finally {
        await ctx.close();
      }
    }
    // making a setup link logs no one out: the shared browser, logged in already, reloads with no door
    await open('#home');
    const me = page.waitForResponse(r => new URL(r.url()).pathname === '/session/me', { timeout: 15000 });
    await reload();
    must((await me).ok(), 'a browser already signed in is not signed in any more after a setup link was made');
    await page.waitForTimeout(500);
    must(!(await page.locator('[data-testid="login-door"], [data-testid="setup-door"], [data-testid="password-door"]').count()),
      'a browser already signed in shows a door after a setup link was made');
  },
};
