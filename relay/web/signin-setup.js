'use strict';
// Setup of a person's sign-in on the relay (contracts/relay-signin.md). The setup token stays after `#` in the
// link: a browser never sends that part to a server, so it stays out of logs. It leaves only in the POST bodies.
(() => {
  // ORCH-3731: the token is also kept for this tab, so a reload or back/forward still finds it (the server takes the
  // link for 24 hours); it is dropped when the setup is finished or the relay says the link is gone.
  const KEEP = 'orch.relay.setup';
  const MARK = KEEP + '.mark';
  const keep = t => { try { if (t) sessionStorage.setItem(KEEP, t); else { sessionStorage.removeItem(KEEP); sessionStorage.removeItem(MARK) } } catch { /* private window */ } };
  // ORCH-5154: a random mark of this tab. The relay shows the same authenticator key again only to who sends it, so
  // a reload keeps the scanned entry good and somebody else who opens the link never sees that key.
  const mark = () => {
    let m = '';
    try { m = sessionStorage.getItem(MARK) || '' } catch { /* private window */ }
    if (!m) {
      m = Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('');
      try { sessionStorage.setItem(MARK, m) } catch { /* private window */ }
    }
    return m;
  };
  let token = location.hash.slice(1);
  if (token) { keep(token); history.replaceState(null, '', location.pathname) }
  else { try { token = sessionStorage.getItem(KEEP) || '' } catch { token = '' } }
  const $ = s => document.querySelector(s);
  const steps = [...document.querySelectorAll('[data-step]')];
  const show = name => { for (const s of steps) s.hidden = s.dataset.step !== name; const f = $('[data-step="' + name + '"] input'); if (f) f.focus() };
  const say = (form, text) => { const e = form.querySelector('[data-error]'); e.textContent = text || ''; e.hidden = !text; const i = form.querySelector('input'); if (text) { i.setAttribute('aria-invalid', 'true'); i.focus() } else i.removeAttribute('aria-invalid') };
  async function call(path, body) {
    let r;
    try { r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), credentials: 'same-origin' }) }
    catch { throw Object.assign(Error('The relay could not be reached. Check your connection and try again.'), { status: 0 }) }
    const v = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(Error(v.message || 'Something went wrong. Try again.'), { status: r.status });
    return v;
  }
  const gone = () => show('bad');
  // linking an outside account: a POST from this page (another site cannot start it), then off to the provider
  async function link(id, b) {
    const e = $('[data-link-error]');
    b.disabled = true; e.hidden = true;
    try { const v = await call('/signin/setup/with/' + encodeURIComponent(id), {}); location.assign(v.url) }
    catch (err) { e.textContent = err.message; e.hidden = false; b.disabled = false }
  }
  let password = '', codes = [];
  if (!token) { gone(); return }
  call('/signin/setup/start', { token, mark: mark() }).then(v => {
    document.querySelectorAll('[data-name]').forEach(n => { n.textContent = v.name });
    $('[data-qr]').src = v.qr;
    $('[data-key]').textContent = v.key.replace(/(.{4})/g, '$1 ').trim();
    $('[data-signin-with]').textContent = 'Sign in with ' + v.relay;
    show('password');
  // only "gone" (410) ends the link; a wait, a refusal or trouble on the relay shows its own line and a reload tries again
  }).catch(e => { if (e.status === 410) keep(''); else $('#su-bad').textContent = e.message; gone() });
  $('[data-step="password"]').addEventListener('submit', e => {
    e.preventDefault();
    const f = e.currentTarget, pw = f.elements.password.value;
    if ([...pw].length < 12) { say(f, 'Use at least 12 characters for your password.'); return }
    say(f, ''); password = pw; show('app');
  });
  $('[data-step="app"]').addEventListener('submit', async e => {
    e.preventDefault();
    const f = e.currentTarget, b = f.querySelector('button');
    const code = f.elements.code.value.replace(/[\s-]/g, '');
    if (!/^\d{6}$/.test(code)) { say(f, 'Type the 6 digits your app shows.'); return }
    b.disabled = true;
    try {
      const v = await call('/signin/setup/finish', { token, password, code });
      password = ''; codes = v.recovery_codes || []; keep('');
      $('[data-codes]').replaceChildren(...codes.map(c => { const li = document.createElement('li'); li.textContent = c; return li }));
      const box = $('[data-providers]');
      for (const p of v.providers || []) { const a = document.createElement('button'); a.type = 'button'; a.className = 'btn outline'; a.textContent = 'Also sign in with ' + p.name; a.addEventListener('click', () => link(p.id, a)); box.append(a) }
      box.hidden = !(v.providers || []).length;
      show('codes');
    } catch (err) { if (err.status === 410) { keep(''); gone() } else say(f, err.message) }
    finally { b.disabled = false }
  });
  $('[data-copy]').addEventListener('click', async e => {
    const b = e.currentTarget; // gone from the event after the wait
    try { await navigator.clipboard.writeText(codes.join('\n')); b.textContent = 'Copied' } catch { b.textContent = 'Select the codes and copy them' }
  });
  $('[data-saved]').addEventListener('click', () => show('done'));
})();
