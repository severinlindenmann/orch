'use strict';
// The sign-in screen of a browser that is not signed in (behind a gateway, on another device): it never shows an
// empty page (a workspace that does not answer: one sentence and Try again, ORCH-5519). Which screen comes from
// GET /signin/door:
// - the relay door (ORCH-3033), when the owner pinned it: only "Sign in with <relay>" (UI.doorRelay); a relay that
//   cannot be reached is said in one line, never a silent fallback to another door. Back from the relay, the way
//   back's own page (relay-back.js) finishes the sign-in with the verifier the start kept in this tab's
//   sessionStorage and keeps this page's key (POST /signin/relay/finish, ORCH-3724, ORCH-3867).
// - the password door (ORCH-3035), once someone here signs in with a password: name + password, then the
//   authenticator code or a recovery code (UI.doorPassword). After a sign-in with a recovery code the page asks for a
//   new authenticator at once. A setup or invite link (`#setup=`) opens the setup steps (UI.doorSetup).
// - otherwise the sign-in card (UI.doorLogin): the owner first (run `orch login`), then whom a guest asks for a
//   sign-in link (ORCH-4897).
// A sign-in link (`#launch=`) keeps working as before. Login tokens, the profile choice after a token and the
// /go/ bookmark are retired (ORCH-3034, Login 4): an old bookmark lands here with a note (`#signin=bookmark`).
(() => {
  const KEY = 'orch_page_secret';
  let me = null, door = null, kind = null;
  let starting = false;  // the first /session/me of this page is on its way
  let settingUp = false;  // a setup link is being checked: its steps open next (ORCH-3307)
  let said = null;  // the sentence of the problem screen that is up (ORCH-5519)
  let again = 0, tries = 0;  // the sign-in page's next try by itself, and how many it made
  let leaving = false;  // the sign-in page is reloading for the dashboard
  window.orchBrowserPerson = null;

  const post = (path, body) => fetch(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body || {})});
  const textOf = async r => { try { return (await r.text()).trim(); } catch (_) { return ''; } };

  // ORCH-3438: while a sign-in is up, nothing of the dashboard behind it can be seen, clicked or reached by Tab
  // (a sign-in that ended while the page was open); signin.html has no dashboard at all
  const behind = () => document.querySelectorAll('body > .shell, body > .skip-link');
  function cover(on) {
    behind().forEach(n => { n.hidden = on; if (on) n.setAttribute('inert', ''); else n.removeAttribute('inert'); });
  }
  function close() { if (door) door.remove(); door = null; kind = null; said = null; cover(false); }
  function setPerson(p) {
    window.orchBrowserPerson = p || null;
    window.dispatchEvent(new CustomEvent('orch:person', {detail: window.orchBrowserPerson}));
  }

  const BOOKMARK = 'This sign-in bookmark no longer works. Ask the person who runs this workspace for a sign-in link, then bookmark the dashboard itself.';

  const keep = secret => { try { localStorage.setItem(KEY, secret || ''); sessionStorage.removeItem(KEY); return true; } catch (_) { return false; } };
  const NO_STORE = 'This browser keeps no data for this page, so it cannot stay signed in.';
  const answer = async (path, body) => {
    let r;
    try { r = await post(path, body); } catch (_) { return {why: 'This page cannot reach the workspace. Check the connection, then try again.'}; }
    if (!r.ok) return {why: (await textOf(r)) || 'That did not work. Try again.'};
    try { return {data: await r.json()}; } catch (_) { return {why: 'That did not work. Try again.'}; }
  };
  function mount(node, k) {
    close();
    Array.prototype.forEach.call(document.querySelectorAll('dialog[open]'), d => { try { d.close(); } catch (_) { /* gone */ } });
    document.getElementById('orch-signin')?.remove();
    document.getElementById('signin-wait')?.remove();  // the sign-in page's "Loading…" (signin.html)
    door = node; kind = k; door.dataset.testid = k === 'login' ? 'login-door' : k + '-door';
    document.body.append(door);
    cover(true);
  }

  // the password door (ORCH-3035): name + password, then the code or a recovery code
  function showPassword(notice) {
    if (!window.UI?.doorPassword) return false;
    let half = null;
    const second = async body => {
      const a = await answer('/signin/code', {half, ...body});
      if (a.why) return a.why;
      if (!keep(a.data.secret)) return NO_STORE;
      if (a.data.recovered) { showNewAuthenticator(a.data.recovery_left); return null; }
      location.reload();
      return null;
    };
    mount(UI.doorPassword({
      notice: typeof notice === 'string' ? notice : null,
      onPassword: async (name, password) => { const a = await answer('/signin/password', {name, password}); if (a.why) return a.why; half = a.data.half; return null; },
      onCode: code => second({code}),
      onRecovery: recovery => second({recovery}),
    }), 'password');
    return true;
  }

  // the door through the relay (ORCH-3033): one button; the browser goes to the relay and comes back signed in
  // ORCH-3724: a random verifier kept in this tab's own storage (per origin, never a cookie); the start carries its
  // sha256, and the way back's page needs the verifier to finish. sessionStorage, not localStorage: per tab, so two
  // tabs starting a sign-in at once each keep their own (ORCH-3867).
  async function relayCheck() {
    try {
      const v = btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32))))
        .replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
      const d = new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(v)));
      sessionStorage.setItem('orch_relay_verifier', v);
      try { localStorage.removeItem('orch_relay_verifier'); } catch (e) { /* the slot of before ORCH-3867 */ }
      return Array.from(d, x => x.toString(16).padStart(2, '0')).join('');
    } catch (e) { return ''; }  // no secure context or no storage: no relay sign-in in this browser
  }

  function showRelay(relay, notice) {
    if (!window.UI?.doorRelay) return false;
    mount(UI.doorRelay({
      name: relay.name || '',
      notice: typeof notice === 'string' ? notice : null,
      onStart: async () => {
        const check = await relayCheck();
        if (!check) return 'This browser cannot sign in here. Open the https address of this dashboard.';
        const a = await answer('/signin/relay/start', {check}); if (a.why) return a.why; location.assign(a.data.url); return null;
      },
    }), 'account');
    return true;
  }

  // right after a sign-in with a recovery code: a new authenticator (the old one is lost), new recovery codes
  async function showNewAuthenticator() {
    const a = await answer('/signin/authenticator', {});
    if (a.why) { location.reload(); return; }
    mount(UI.doorSetup({
      title: 'Set up your authenticator again',
      text: 'You signed in with a recovery code. Connect your authenticator app now, so you are not locked out next time.',
      app: a.data,
      onCode: async code => { const f = await answer('/signin/authenticator/finish', {code}); return f.why || f.data; },
      onDone: () => location.reload(),
    }), 'setup');
  }

  // a setup or invite link (`#setup=`): the setup steps, then signed in
  async function showSetup(link) {
    if (!window.UI?.doorSetup) return;
    settingUp = true;  // the page's first refused calls ask for the login meanwhile: they must not open it (ORCH-3307)
    let info;
    try { info = await answer('/signin/link', {link}); } finally { settingUp = false; }
    if (info.why) { showLogin(info.why); return; }
    mount(UI.doorSetup({
      title: info.data.kind === 'reset' ? 'Set up your sign-in again' : 'Welcome',
      name: info.data.name || '',
      nameFixed: info.data.kind === 'invite' || info.data.kind === 'reset',  // the server keeps the inviter's name
      onAccount: async (name, password) => { const a = await answer('/signin/setup', {link, name, password}); return a.why || a.data; },
      onCode: async code => {
        const a = await answer('/signin/setup/finish', {link, code});
        if (a.why) return a.why;
        if (!keep(a.data.secret)) return NO_STORE;
        return a.data;
      },
      onDone: () => location.reload(),
    }), 'setup');
  }

  // notice: a line above the sign-in (a sign-in link that no longer works, from session.js; a retired bookmark)
  // ORCH-3307: asked again after the wait for /signin/door, because the setup steps (or another door) can open in that
  // wait; the sign-in card then opened over the setup steps of a fresh setup link
  const asking = () => settingUp || kind === 'password' || kind === 'setup' || kind === 'account';
  async function showLogin(said) {
    if (asking()) return;  // already asking
    let on = null;
    try { const r = await fetch('/signin/door', {cache: 'no-store'}); on = r.ok ? await r.json() : null; } catch (_) { /* the sign-in card */ }
    if (asking()) return;  // a door opened while this waited
    // whoever asks first shows the line about a sign-in link that did not work (session.js, ORCH-4883)
    const notice = typeof said === 'string' ? said : window.orchLinkNote;
    window.orchLinkNote = null;
    if (on?.relay && showRelay(on.relay, notice)) return;  // pinned by the owner: no other door is offered
    if (on?.password === true && showPassword(notice)) return;
    if ((kind === 'login' && !notice) || !window.UI?.doorLogin) return;  // a note (an old bookmark) is never lost
    mount(UI.doorLogin({notice: typeof notice === 'string' ? notice : null}), 'login');
  }

  // ORCH-5519: the sign-in page (signin.html) has nothing on it but what this script lays there. When the workspace
  // does not answer, or the dashboard does not come, it says so in one sentence with a Try again (UI.doorProblem),
  // never an empty page. The same sentence is not laid twice (a try by itself must not take the focus again).
  const NO_ANSWER = 'This page cannot reach the workspace right now. It keeps trying by itself.';
  const NOT_OPEN = 'You are signed in, but the dashboard did not open. Try again.';
  const signInPage = () => document.documentElement.hasAttribute('data-signin-only');
  function showProblem(text, onRetry) {
    if (!window.UI?.doorProblem || (kind === 'problem' && said === text)) return;
    mount(UI.doorProblem({text, onRetry}), 'problem');
    said = text;
  }

  async function logout() {
    try { await post('/session/logout', {}); } catch (_) { /* gone anyway */ }
    try { localStorage.removeItem(KEY); sessionStorage.removeItem(KEY); } catch (_) { /* none */ }
    location.reload();
  }

  // ORCH-3438: the sign-in page (signin.html) came although this browser is signed in. The cookie is SameSite=Strict,
  // so a browser that arrives from another site (the way back from the relay, a link on another site) sends it with
  // the page's own calls but not with the page itself. A reload from this page sends it: the dashboard comes. Once
  // per minute at most without the dashboard in between, so a cookie the page request never carries cannot reload
  // without end. Then, or when the browser keeps no data to count with, the page says so with a Try again (ORCH-5519).
  const AGAIN = 'orch_signin_reload';  // when the sign-in page last reloaded itself (cleared once the dashboard is here)
  function onSignInPage() {
    if (leaving) return;  // two checks at once both said signed in
    let last = 0;
    try { last = Number(sessionStorage.getItem(AGAIN)) || 0; sessionStorage.setItem(AGAIN, String(Date.now())); } catch (_) { last = Infinity; }
    if (!(Date.now() - last > 60000)) { showProblem(NOT_OPEN, () => location.reload()); return; }
    leaving = true;
    if (document.readyState === 'complete') location.reload();  // a reload while the page still loads can be dropped
    else window.addEventListener('load', () => location.reload(), {once: true});
  }

  async function load(notice) {
    let r;
    starting = true;
    const drop = () => { if (again) { clearTimeout(again); again = 0; } };
    drop();  // this try takes the place of the one that waits
    // on the sign-in page a check that never comes back is no answer too: given up after 10 s
    const signal = signInPage() ? window.AbortSignal?.timeout?.(10000) : undefined;
    try { r = await fetch('/session/me', {cache: 'no-store', signal}); } catch (_) { r = null; } finally { starting = false; }
    if (r?.ok || r?.status === 401) { drop(); tries = 0; }  // answered: no wait another try may have left goes on
    if (r?.status === 401) { await showLogin(notice); return; }
    if (!r?.ok) {  // offline or a server error: a dashboard page says so itself (app.js). A broken link's line opens
      // the sign-in only on the sign-in page: a dashboard page may belong to a signed-in browser (ORCH-4883)
      if (!signInPage()) return;
      if (window.orchLinkNote) { await showLogin(); return; }
      // ORCH-5519: nothing else on the sign-in page says it. One sentence with a Try again, and the page asks again
      // by itself: after 2 s, then twice as long each time, half a minute at most (a restart for an update is short)
      if (kind && kind !== 'problem') return;  // a sign-in is up: it stays
      showProblem(NO_ANSWER, () => load(notice));
      drop();  // two tries at once (the button and the wait) leave one wait
      again = setTimeout(() => load(notice), Math.min(30000, 2000 * 2 ** tries++));
      return;
    }
    const said = notice || window.orchLinkNote;
    window.orchLinkNote = null;  // signed in: a sign-in link that did not work changes nothing
    if (signInPage()) { onSignInPage(); return; }
    try { sessionStorage.removeItem(AGAIN); } catch (_) { /* no storage */ }
    if (kind === 'login') close();  // a refused sign-in link in a browser that is still logged in: nothing to do
    me = await r.json();
    window.ownerOnlySet?.(me.may);  // ORCH-4980: what only the owner may do is greyed (pages/owneronly.js)
    if (me.own_name) { setPerson(me.person); return; }  // ORCH-3035, ORCH-3033: signed in as themselves (password or relay)
    if (me.login === 'token') setPerson(me.person);  // a retired token's last session: the profile it picked (ORCH-3034)
    else if (said && !me.login) showLogin(said);  // an old bookmark or a bad link in a browser that only reads
  }

  window.orchLogin = {
    // the sign-in screen is there (orch installed next to the dashboard) unless the server said otherwise
    available: () => me?.sign_in_page !== false,
    token: () => me?.login === 'token',  // a retired token's last session (ORCH-3034), until it runs out
    password: () => me?.login === 'password',  // ORCH-3035: signed in with password and code
    // how this browser is signed in: 'link' (the sign-in link), 'password', 'relay', 'token', null (reading only);
    // undefined until the answer is here (ORCH-3410)
    kind: () => (me ? (me.login || null) : undefined),
    // ORCH-4350: the workspace's owner on their own password or relay sign-in (runs "!" lines and command cards)
    owner: () => !!me?.owner,
    // ORCH-4980: may this person do the op? The owner: always (pages/owneronly.js)
    may: (op, args) => typeof window.ownerMay !== 'function' || window.ownerMay(me?.may, op, args),
    ownName: () => !!me?.own_name,  // ORCH-3035, ORCH-3033: signed in as themselves (password and code, or the relay)
    // signed in for reading only (the cookie without this page's own part); false until the answer is here
    viewOnly: () => !!me && !me.login,
    // a sign-in link did not work (window.orchLinkNote): the sign-in opens with that line, unless this browser is
    // signed in. While the page's first check runs, that check does it.
    linkFailed: () => { if (!starting) load(); },
    showLogin, logout,
  };
  const setup = /[#&]setup=([A-Za-z0-9_-]{32,64})/.exec(location.hash || '');
  if (setup) {  // the link leaves the address bar (and the history) at once
    try { history.replaceState(null, '', location.pathname + location.search); } catch (_) { /* old browser */ }
    showSetup(setup[1]);
    return;
  }
  const bookmark = /[#&]signin=bookmark\b/.test(location.hash || '');
  if (bookmark) {  // a retired bookmark (ORCH-3034): say so once, and keep the address clean
    try { history.replaceState(null, '', location.pathname + location.search); } catch (_) { /* old browser */ }
  }
  load(bookmark ? BOOKMARK : undefined);
})();
