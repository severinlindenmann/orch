// The one way a click-through signs in with a dashboard sign-in link (ORCH-4056).
//
// A fresh browser is not signed in, so the server sends the sign-in page alone (signin.html, ORCH-3438). Its
// session.js hands the one-time token over, keeps the page secret and then RELOADS to get the dashboard. The old wait
// ("no launch= in the address and something in localStorage") was true before that reload: the next page.goto() to a
// '#...' address of the same page is only a hash change, and the reload already on its way then landed on '/' and
// threw that address away (nightly 13 Dec: V2-F4 never saw its session pane, USG-1 never saw the Usage frame).
// So wait until the dashboard itself is the page: the secret is kept, the address holds no token and the document is
// not the sign-in page. Errors while the reload swaps the document are part of the wait.
//
//   const { signIn } = require('./signin.cjs');
//   await signIn(page, launchUrl);           // then page.goto(base + '/#...') as usual

'use strict';

async function signIn(page, launch, timeout = 15000) {
  await page.goto(launch);
  const end = Date.now() + timeout;
  let last = null;
  while (Date.now() < end) {
    last = await page.evaluate(() => ({
      token: location.hash.includes('launch='),
      secret: !!localStorage.getItem('orch_page_secret'),
      signinOnly: document.documentElement.hasAttribute('data-signin-only'),
      ready: document.readyState === 'complete',
    })).catch(e => ({ swapping: String(e && e.message || e).slice(0, 120) }));
    if (last && !last.token && last.secret && !last.signinOnly && last.ready) return;
    await new Promise(r => setTimeout(r, 200));
  }
  throw new Error('the sign-in link did not end on the signed-in dashboard: ' + JSON.stringify(last));
}

module.exports = { signIn };
