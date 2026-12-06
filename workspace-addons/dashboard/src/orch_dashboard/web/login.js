'use strict';
// The login screen with a token and the profile picker (ORCH-1035). A browser that is not signed in (behind the
// gateway, on another computer) sees "Welcome, log in with your token" instead of an empty page. Someone without a
// token is told whom to ask (the person who sent the address) and what for (a private sign-in link or a token); the
// commands that make them (`orch login --status`, `orch dashboard token new`) come last, for that person
// (ORCH-1851). A sign-in link that no longer works opens this screen too, with a notice. After the login it picks a profile ("Who is using orch?"):
// that profile is who this browser acts as (kept on the server for this browser's session), and can be switched
// from the "You:" menu. A sign-in link (`#launch=`) keeps working as before. Builders: UI.doorLogin, UI.profilePicker.
// ORCH-3035 (Login 2): once someone here signs in with a password (GET /signin/door), a browser that is not signed in
// sees the password door instead (name + password, then the authenticator code or a recovery code; the token login
// stays one click away). A setup or invite link (`#setup=`) opens the setup steps (UI.doorSetup). After a sign-in
// with a recovery code the page asks for a new authenticator at once.
// ORCH-3033 (Login 3): when the owner pinned the door through the relay (GET /signin/door: relay {name}), the screen
// shows only "Sign in with <relay>" (UI.doorRelay); a relay that cannot be reached is said in one line, never a silent
// fallback to the password door. Back from the relay the server leaves this page's key in a short cookie
// (orch_relay_page): session.js (the first script) moves it into this page's storage and drops the cookie.
(() => {
  const KEY = 'orch_page_secret';
  let me = null, door = null, kind = null;
  let settingUp = false;  // a setup link is being checked: its steps open next (ORCH-3307)
  window.orchBrowserPerson = null;

  const post = (path, body) => fetch(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body || {})});
  const textOf = async r => { try { return (await r.text()).trim(); } catch (_) { return ''; } };

  function close() { if (door) door.remove(); door = null; kind = null; }
  function setPerson(p) {
    window.orchBrowserPerson = p || null;
    window.dispatchEvent(new CustomEvent('orch:person', {detail: window.orchBrowserPerson}));
  }

  const COMMANDS = [
    {command: 'orch login --status', text: 'says how people sign in here (a sign-in link comes from Settings > Sign-in).'},
    {command: 'orch dashboard token new', text: 'makes a token (works for 30 days).'},
  ];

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
    door = node; kind = k; door.dataset.testid = k === 'login' ? 'login-door' : k + '-door';
    document.body.append(door);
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
      onToken: () => showLogin(notice, true),
    }), 'password');
    return true;
  }

  // the door through the relay (ORCH-3033): one button; the browser goes to the relay and comes back signed in
  function showRelay(relay, notice) {
    if (!window.UI?.doorRelay) return false;
    mount(UI.doorRelay({
      name: relay.name || '',
      notice: typeof notice === 'string' ? notice : null,
      onStart: async () => { const a = await answer('/signin/relay/start', {}); if (a.why) return a.why; location.assign(a.data.url); return null; },
      onToken: () => showLogin(notice, true),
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

  // notice: a line above the login (a sign-in link that no longer works, from session.js); tokenDoor: skip the
  // password door ("Log in with a token instead")
  // ORCH-3307: asked again after the wait for /signin/door, because the setup steps (or another door) can open in that
  // wait; the token door then opened over the setup steps of a fresh setup link
  const asking = () => settingUp || kind === 'password' || kind === 'setup' || kind === 'account';
  async function showLogin(notice, tokenDoor) {
    if (!tokenDoor && asking()) return;  // already asking
    if (!tokenDoor) {
      let on = null;
      try { const r = await fetch('/signin/door', {cache: 'no-store'}); on = r.ok ? await r.json() : null; } catch (_) { /* the token door */ }
      if (asking()) return;  // a door opened while this waited
      if (on?.relay && showRelay(on.relay, notice)) return;  // pinned by the owner: no other door is offered
      if (on?.password === true && showPassword(notice)) return;
    }
    if (kind === 'login' || !window.UI?.doorLogin) return;
    close();
    Array.prototype.forEach.call(document.querySelectorAll('dialog[open]'), d => { try { d.close(); } catch (_) { /* gone */ } });
    document.getElementById('orch-signin')?.remove();
    door = UI.doorLogin({
      commands: COMMANDS, notice: typeof notice === 'string' ? notice : null,
      onLogin: async token => {
        const r = await post('/session', {login: token});
        if (!r.ok) return (await textOf(r)) || 'That did not work. Try again.';
        const j = await r.json();
        try { localStorage.setItem(KEY, j.secret || ''); sessionStorage.removeItem(KEY); } catch (_) { return 'This browser keeps no data for this page, so it cannot stay logged in.'; }
        location.reload();
        return null;
      },
    });
    door.dataset.testid = 'login-door';
    kind = 'login';
    document.body.append(door);
  }

  async function pick(name, add) {
    const r = await post('/session/profile', {name, add: !!add});
    if (!r.ok) return (await textOf(r)) || 'That did not work. Try again.';
    const j = await r.json();
    me = {...(me || {}), person: j.person, people: j.people, needs_profile: false};
    setPerson(j.person);
    close();
    return null;
  }

  function showPicker() {
    if (kind === 'picker' || !window.UI?.profilePicker || me?.login !== 'token') return;
    close();
    door = UI.profilePicker({people: me.people || [], current: me.person, onPick: n => pick(n, false), onAdd: n => pick(n, true), onLogout: logout});
    door.dataset.testid = 'profile-picker';
    if (me.person) door.addEventListener('keydown', e => { if (e.key === 'Escape') close(); });  // switching: Esc keeps the profile
    kind = 'picker';
    document.body.append(door);
  }

  async function logout() {
    try { await post('/session/logout', {}); } catch (_) { /* gone anyway */ }
    try { localStorage.removeItem(KEY); sessionStorage.removeItem(KEY); } catch (_) { /* none */ }
    location.reload();
  }

  async function load() {
    let r;
    try { r = await fetch('/session/me', {cache: 'no-store'}); } catch (_) { return; }  // offline: the page says so
    if (r.status === 401) { await showLogin(); return; }
    if (!r.ok) return;
    if (kind === 'login') close();  // a refused sign-in link in a browser that is still logged in: nothing to do
    me = await r.json();
    if (me.own_name) { setPerson(me.person); return; }  // ORCH-3035, ORCH-3033: signed in as themselves (password or relay)
    if (me.login !== 'token') return;  // a sign-in link, or this computer's own page: as before
    if (me.needs_profile) showPicker();
    else setPerson(me.person);
  }

  window.orchLogin = {
    // the token login is there (orch installed next to the dashboard) unless the server said otherwise
    available: () => me?.token_login !== false,
    token: () => me?.login === 'token',
    password: () => me?.login === 'password',  // ORCH-3035: signed in with password and code
    ownName: () => !!me?.own_name,  // ORCH-3035, ORCH-3033: signed in as themselves (password and code, or the relay)
    // signed in for reading only (the cookie without this page's own part); false until the answer is here
    viewOnly: () => !!me && !me.login,
    showLogin, showPicker, logout,
    pick: (name, add) => pick(name, add),
  };
  if (/[#&]launch=/.test(location.hash || '')) return;  // session.js hands the sign-in link over and reloads
  const setup = /[#&]setup=([A-Za-z0-9_-]{32,64})/.exec(location.hash || '');
  if (setup) {  // the link leaves the address bar (and the history) at once
    try { history.replaceState(null, '', location.pathname + location.search); } catch (_) { /* old browser */ }
    showSetup(setup[1]);
    return;
  }
  load();
})();
