// Renew from the warning (ORCH-46). Every warning row and the list of what helpers need call renewButton(item, opts)
// for their button slot: a Renew button when orch can start the tool's own sign-in (item.renew), a Replace button when
// the check names a key (item.key), else null (the row keeps its own Check again).
// The window: orch starts the sign-in and shows its link; a code the page shows is pasted once and goes straight to the
// tool; a new key is typed hidden and goes to orch's key store. Nothing here is kept, logged or shown again.
// Words: docs/wording.md (Renew, Replace, Needs renewing). Mockup: proposals/login-warning (3a-3e).
'use strict';

const RENEW_POLL_MS = 1500;
const RENEW_AGAIN = 'That code was not taken. Copy the whole code from the sign-in page and paste it again.';
const RENEW_DIALOG = 'dialog ui-bottom-close';  // one way out: the window's own Cancel or Done (Esc and a click outside still close it)

// One call to the server, without the page's busy state or a full re-render (it is polled while the sign-in runs).
async function renewCall(op, args) {
  try {
    const body = JSON.stringify({op, args});
    const res = await fetch('/api/act', {method:'POST', headers:{'Content-Type':'application/json', 'X-Orch-Op':op}, body});
    if (res.status !== 200) return {ok:false, text:window.DashHelpers.answerText(res.status, await res.text())};
    const next = await res.json();
    const answer = next.renew_result || {state:'failed'};
    if (['done', 'works', 'soon'].includes(answer.state) && typeof accept === 'function') accept(next);  // the warning goes
    return {ok:true, answer};
  } catch (err) {
    return {ok:false, text:'Could not reach orch. Try again.'};
  }
}

function renewWhen(iso) {
  return iso && window.UI?.stamp ? window.UI.stamp(iso, {time:false}) : '';
}

function renewDoneText(item, answer) {
  const until = renewWhen(answer.ends_at);
  const what = item.key ? `${item.label} replaced.` : window.DashHelpers?.needNever?.(item) ? `Signed in to ${item.label}.` : `${item.label} login renewed.`;
  const went = (answer.went_on || []).length;
  return what + (until ? ` Good until ${until}.` : '') + (went ? ` Helpers go on with ${went === 1 ? '1 ticket' : went + ' tickets'}.` : '');
}

function renewDone(body, actions, item, answer, d) {
  body.replaceChildren(h('div', {className:'banner success', role:'status'}, h('p', {className:'grow'}, renewDoneText(item, answer))));
  const done = button('Done', 'primary', () => window.orch.close(d));
  actions.replaceChildren(done);
  done.focus();
}

function renewFailed(body, actions, text, retry, cancel) {
  body.replaceChildren(h('div', {className:'banner error', role:'alert'}, h('p', {className:'grow'}, text)));
  const again = button('Try again', 'primary', retry);
  actions.replaceChildren(cancel, again);
  again.focus();
}

// A tool login: orch starts the tool's own sign-in, the person opens its page and signs in there.
function renewLogin(item) {
  const {d, actions} = dialog(window.DashHelpers?.needNever?.(item) ? `Sign in to ${item.label}` : `Renew the ${item.label} login`, RENEW_DIALOG);
  const body = h('div', {className:'stack'});
  d.append(body, actions);
  let timer = null, opened = false, ended = false, checking = false, took = false, link = '';
  const stop = () => { clearTimeout(timer); timer = null; };
  d.addEventListener('close', () => {
    stop();
    if (!ended) renewCall('logins.cancel', {name:item.name});  // the tool's sign-in ends with the window
  });
  const cancel = actions.firstChild;

  const showWaiting = () => {
    body.replaceChildren(
      h('p', {className:'meta', role:'status'}, h('span', {className:'spinner', 'aria-hidden':'true'}), ' Starting the sign-in…'),
    );
    actions.replaceChildren(cancel);
  };
  const showLink = link => {
    if (body.dataset.link === link) return;
    body.dataset.link = link;
    const open = h('a', {className:'btn primary', href:link, target:'_blank', rel:'noopener noreferrer'}, 'Open the sign-in page');
    open.addEventListener('click', () => { opened = true; showCode(link); });
    // a copied link is opened somewhere else (another browser or device): the code it shows is pasted here too
    const copy = button('Copy link', 'ghost', () => { if (window.UI?.copy) window.UI.copy(link); opened = true; showCode(link); });
    body.replaceChildren(
      h('p', {className:'muted'}, `orch started the ${item.label} sign-in. Open the link and sign in with your account. orch never sees or keeps your password.`),
    );
    actions.replaceChildren(cancel, copy, open);
    open.focus();
  };
  const showCode = (link, problem) => {
    checking = false;
    const input = h('input', {className:'input', id:'renew-code-' + item.name, autocomplete:'off', spellcheck:'false', autocapitalize:'off'});
    const error = h('p', {className:'meta bad', role:'alert', hidden:!problem}, problem || '');
    const go = button('Continue', 'primary', async () => {
      if (!input.value.trim()) { error.textContent = 'Paste the code from the sign-in page first.'; error.hidden = false; input.focus(); return; }
      go.disabled = true;
      const r = await renewCall('logins.code', {name:item.name, value:input.value});
      input.value = '';
      go.disabled = false;
      if (!r.ok) { error.textContent = r.text; error.hidden = false; return; }
      error.hidden = true;
      checking = true; took = false;
      body.replaceChildren(h('p', {className:'meta', role:'status'}, h('span', {className:'spinner', 'aria-hidden':'true'}), ' Checking the login…'));
      actions.replaceChildren(cancel);
    });
    const again = h('a', {className:'btn ghost', href:link, target:'_blank', rel:'noopener noreferrer'}, 'Open the page again');
    body.replaceChildren(
      h('p', {className:'muted', role:'status'}, 'Waiting for you to sign in…'),
      h('label', {className:'field', for:input.id}, 'Does the page show a code? Paste it here.', input),
      error,
    );
    input.addEventListener('keydown', e => { if (e.key === 'Enter') go.click(); });
    actions.replaceChildren(cancel, again, go);
    input.focus();
  };

  const tick = async () => {
    timer = null;
    const r = await renewCall('logins.status', {name:item.name});
    if (!d.open) return;
    const a = r.ok ? r.answer : {state:'failed'};
    if (a.state === 'done') { ended = true; renewDone(body, actions, item, a, d); return; }
    if (a.state === 'failed' || a.state === 'stopped' || a.state === 'none') {
      ended = true;
      renewFailed(body, actions, 'The sign-in did not finish. Nothing was changed.', begin, cancel);
      return;
    }
    if (a.link) link = a.link;
    if (a.state === 'checking') took = true;  // the tool has the new code (an older 'again' no longer counts)
    if (a.state === 'link' && a.link && !opened) showLink(a.link);
    else if (a.state === 'link' && a.again && checking && took) showCode(link, RENEW_AGAIN);  // the tool wants the code once more
    timer = setTimeout(tick, RENEW_POLL_MS);
  };
  async function begin() {
    ended = false; opened = false; delete body.dataset.link;
    showWaiting();
    const r = await renewCall('logins.renew', {name:item.name});
    if (!d.open) return;
    if (!r.ok) { ended = true; renewFailed(body, actions, r.text, begin, cancel); return; }
    if (r.answer.state === 'link' && r.answer.link) showLink(r.answer.link);
    stop();
    timer = setTimeout(tick, RENEW_POLL_MS);
  }
  d.showModal();
  begin();
}

// A key: typed hidden, saved in orch's key store on this computer, checked again. Never shown again.
function renewKey(item) {
  const {d, actions} = dialog(`Replace the ${item.label}`, RENEW_DIALOG);
  const input = h('input', {className:'input', id:'renew-key-' + item.name, type:'password', autocomplete:'off', spellcheck:'false'});
  const error = h('p', {className:'meta bad', role:'alert', hidden:true});
  const body = h('div', {className:'stack'},
    h('label', {className:'field', for:input.id}, 'New key (hidden while you type)', input),
    h('p', {className:'meta'}, 'Kept on this computer. Never shown again.'),
    error,
  );
  const save = button('Save key', 'primary', async () => {
    if (!input.value) { error.textContent = 'Paste the new key first.'; error.hidden = false; input.focus(); return; }
    save.disabled = true;
    const r = await renewCall('logins.replace', {name:item.name, value:input.value});
    input.value = '';
    save.disabled = false;
    if (!r.ok) { error.textContent = r.text; error.hidden = false; input.focus(); return; }
    if (['works', 'soon'].includes(r.answer.state)) { renewDone(body, actions, item, r.answer, d); return; }
    error.textContent = 'The new key is saved, but the check still fails. Look at the key and try again.';
    error.hidden = false;
    input.focus();
  });
  input.addEventListener('keydown', e => { if (e.key === 'Enter') save.click(); });
  actions.append(save);
  d.append(body, actions);
  d.showModal();
  input.focus();
}

// A workspace check file that waits for the person (#1549): what it runs, in full, then one Allow click. The click
// sends the content hash the person saw (`orch checks approve <name> --hash <h>`, the CLI's own path); a file that
// changed since is refused and the window says so.
function approveCheck(item) {
  const name = String(item.label || item.name);
  const {d, actions} = dialog(`Allow the ${name} check?`, RENEW_DIALOG);
  const cmd = window.UI?.commandCopy ? window.UI.commandCopy(item.runs, {lead:'orch runs this to see whether it works:', dataKey:'approve-runs-' + item.name})
    : h('p', {className:'meta'}, 'orch runs this to see whether it works: ' + item.runs);
  const body = h('div', {className:'stack'},
    h('p', {className:'muted'}, item.approve === 'changed' ? 'This check changed since you last allowed it.' : 'This check is new in this workspace.'),
    cmd,
    h('p', {className:'meta'}, 'From now on orch runs it by itself every so often. If the check file changes, it waits for you again.'));
  const go = button('Allow', 'primary', async () => {
    go.disabled = true;
    const r = await approveCall(item);
    if (!d.open) return;
    if (!r.ok) {
      // the file changed since the page read it (or orch refused): nothing was allowed; the row is read again so
      // the next Allow shows what the file says now
      const changed = /changed since|content you looked at/i.test(r.text);
      body.replaceChildren(h('div', {className:'banner error', role:'alert'}, h('p', {className:'grow'},
        changed ? 'The check changed after this page showed it. Nothing was allowed. Open Allow again to see what it runs now.' : r.text)));
      const close = button('Close', 'primary', () => window.orch.close(d));
      actions.replaceChildren(close);
      close.focus();
      if (changed) approveCall(null);
      return;
    }
    body.replaceChildren(h('div', {className:'banner success', role:'status'}, h('p', {className:'grow'}, `Allowed. orch checks ${name} from now on.`)));
    const done = button('Done', 'primary', () => window.orch.close(d));
    actions.replaceChildren(done);
    done.focus();
  });
  go.dataset.key = 'approve-yes-' + item.name;
  actions.append(go);
  d.append(body, actions);
  d.showModal();
  go.focus();
}

async function approveCall(item) {
  try {
    // no item: read every check again (logins.check), so the rows show the files as they are now
    const op = item ? 'checks.approve' : 'logins.check', body = JSON.stringify({op, args:item ? {name:item.name, hash:item.hash} : {}});
    const res = await fetch('/api/act', {method:'POST', headers:{'Content-Type':'application/json', 'X-Orch-Op':op}, body});
    if (res.status !== 200) return {ok:false, text:(await res.text()) || 'That did not work.'};
    const next = await res.json();
    if (typeof accept === 'function') accept(next);  // the row goes, or shows the check's first result
    return {ok:true};
  } catch (err) {
    return {ok:false, text:'Could not reach orch. Try again.'};
  }
}

// ORCH-6586: a person who may not renew gets one short sentence in the button's place: who can do it. null for the owner.
function renewAsk(item, key) {
  if (!item || !window.orchLogin?.may || window.orchLogin.may('logins.renew')) return null;
  const what = window.DashHelpers?.needApprove?.(item) ? 'allow this check' : item.key ? 'replace the key' : window.DashHelpers?.needNever?.(item) ? 'sign in' : 'sign in again';
  return h('p', {className:'meta', 'data-key':key ? key + '-ask' : null, 'data-ask-owner':''}, 'Ask the owner to ' + what + '.');
}

// The button for one row (state.logins.items): Allow for a check file that waits for the person. opts.quiet: the row works (a ghost button); opts.key: a stable key.
function renewButton(item, opts = {}) {
  if (!item || typeof item.name !== 'string' || typeof snapshot !== 'undefined' && snapshot) return null;
  const ask = opts.quiet || !(item.key || item.renew || window.DashHelpers?.needApprove?.(item)) ? null : renewAsk(item, opts.key);
  if (ask) return ask;
  if (window.DashHelpers?.needApprove?.(item)) {
    const ok = button('Allow', (opts.quiet ? 'ghost' : 'primary') + ' sm', () => approveCheck(item));
    ok.dataset.approve = item.name;
    if (opts.key) ok.dataset.key = opts.key;
    ok.setAttribute('aria-label', `Allow the ${item.label} check`);
    return ok;
  }
  const kind = item.key ? 'replace' : item.renew ? 'renew' : null;
  if (!kind) return null;
  const first = kind === 'renew' && !!window.DashHelpers?.needNever?.(item);  // never signed in here (ORCH-3402)
  const label = kind === 'replace' ? 'Replace' : first ? 'Sign in' : 'Renew';
  const b = button(label, (opts.quiet ? 'ghost' : opts.look || 'primary') + ' sm', () => (kind === 'replace' ? renewKey : renewLogin)(item));
  b.dataset[kind] = item.name;
  if (opts.key) b.dataset.key = opts.key;
  b.setAttribute('aria-label', kind === 'replace' ? `Replace the ${item.label}` : first ? `Sign in to ${item.label}` : `Renew the ${item.label} login`);
  return b;
}

// ORCH-3732: the one Sign in action next to the one sentence (DashHelpers.helperStartReason) wherever a helper tool is
// not signed in: Home, Chat, ticket, New ticket, Live. It opens orch's own sign-in window (renewLogin) where orch can
// start the tool's sign-in; for a tool it cannot start, the tool's row in Settings > Helper. Outlined: never the
// page's one filled button. Usage (a framed add-on page) links to #sign-in, which opens the same window here.
function signInAction(item, key, look = 'outline') {  // look: Home's Start here card fills it while it is the next step (ORCH-4898)
  if (!item || typeof snapshot !== 'undefined' && snapshot) return null;
  const own = renewButton(item, {key, look}) || renewAsk(item, key);
  if (own) return own;
  // its own key (<key>-sign-in, as before): a row and its link never share one (s-home-blocked-first)
  const a = h('a', {className:'btn ' + look + ' sm', href:'#settings/helper', 'data-key':key ? key + '-sign-in' : null}, item.state === 'renew' ? 'Sign in' : 'See what to fix');
  return a;
}
// The sentence and its action as one row (a banner of the kit): Chat, ticket, New ticket and Live draw it the same way.
function signInNotice(logins, key, helper = '') {
  const H = window.DashHelpers, item = H?.helperSignedOut?.(logins, helper);
  const text = item ? H.helperStartReason(logins, helper) : '';
  if (!text) return null;
  return h('div', {className:'banner error', role:'status', 'data-key':key, 'data-sign-in':item.name},
    h('p', {className:'grow'}, text), signInAction(item, key + '-action'));
}
// #sign-in (Usage's Sign in, a link in a message): Home, with the keyboard on the Sign in of the chosen helper tool's
// row in Blocked now. It never starts a sign-in by itself: only the person's press on Sign in does (outside review).
let signInWanted = false;
function signInRoute() {
  if (location.hash === '#sign-in') { signInWanted = true; history.replaceState(null, '', '#home'); if (typeof render === 'function') render(); }
  if (!signInWanted || typeof state === 'undefined' || !state?.logins) return;
  signInWanted = false;
  const item = window.DashHelpers?.helperSignedOut?.(state.logins);
  if (!item) return;
  setTimeout(() => {  // after the page change has drawn Home (app.js)
    const b = typeof document === 'object' ? document.querySelector(':is(button, a):is([data-key="login-stopped-' + CSS.escape(item.name) + '"], [data-key="login-stopped-' + CSS.escape(item.name) + '-sign-in"])') : null;
    if (b) { b.focus(); b.scrollIntoView?.({block:'center'}); } else location.hash = '#settings/helper';
  }, 0);
}
if (typeof window !== 'undefined' && window.addEventListener) {
  window.addEventListener('hashchange', signInRoute);
  window.addEventListener('orch:state', signInRoute);
  window.addEventListener('DOMContentLoaded', signInRoute);
}
