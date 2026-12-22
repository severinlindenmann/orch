// Sign in to a service (MCP server) for the helpers (ORCH-4619): one small window over the page the person is on. The
// owner picked draft A: the same window from Skills, Chat, a ticket and Home, like the helper's own sign-in (renew.js).
//
// serverSignin({name, label, ticket}, {done}): name = the server, label = what the person calls it, ticket = the key of
// the ticket whose helper waits for it. orch starts the sign-in and opens the service's page; the browser comes back to
// orch by itself, or, from another computer, its last page shows an error and the person pastes that page's address.
// Then the window says whose account it is, and only "Use this account" keeps it (workspace/src/orch/mcpweb.py).
// The pasted address holds a one-time code: it is sent once and never kept, logged or shown again.

const SIGNIN_POLL_MS = 1500;
const SIGNIN_ASLEEP = 'The sign-in did not finish. Nothing was changed.';

async function signinCall(op, args) {
  try {
    const body = JSON.stringify({op, args});
    const res = await fetch('/api/act', {method:'POST', headers:{'Content-Type':'application/json', 'X-Orch-Op':op}, body});
    if (res.status !== 200) return {ok:false, text:window.DashHelpers.answerText(res.status, await res.text())};
    const next = await res.json();
    const answer = next.signin_result || {state:'failed'};
    if (answer.state === 'done' && typeof accept === 'function') accept(next);  // what waited for it goes
    return {ok:true, answer};
  } catch (_) {
    return {ok:false, text:'Could not reach orch. Try again.'};
  }
}
function serverSignin(item, {done} = {}) {
  const name = item.name, label = item.label || name;
  const {d, actions} = dialog(`Sign in to ${label}`, RENEW_DIALOG);
  const body = h('div', {className:'stack'});
  d.append(body, actions);
  const cancel = actions.firstChild;
  let id = '', link = '', direct = false, step = '', began = '', timer = null, ended = false, turn = 0;
  const where = () => clean(state.settings?.ws_name || state.workspace || 'this workspace');
  const stop = () => { clearTimeout(timer); timer = null; };
  d.addEventListener('close', () => {
    stop();
    if (!ended && id) signinCall('mcp.signin.cancel', {name, id});  // nothing is kept
  });
  const working = text => {
    step = 'working';
    body.replaceChildren(h('p', {className:'meta', role:'status'}, h('span', {className:'spinner', 'aria-hidden':'true'}), ' ' + text));
    actions.replaceChildren(cancel);
  };
  const failed = text => {
    step = 'failed'; ended = true; stop();
    renewFailed(body, actions, text || SIGNIN_ASLEEP, () => begin(false));
    actions.prepend(cancel);
  };
  const opener = (text, look) => h('a', {className:'btn ' + look, href:link, target:'_blank', rel:'noopener noreferrer'}, text);

  // the browser let orch open the page (or the person did): wait for them, with the box for the other computer
  const showWait = () => {
    step = 'link';
    if (direct) {  // the browser comes back to an https address of orch: this window goes on by itself
      body.replaceChildren(
        h('p', {className:'muted'}, `Sign in on the ${label} page that just opened, then come back here.`),
        h('p', {className:'meta', role:'status'}, h('span', {className:'spinner', 'aria-hidden':'true'}), ' Waiting for you to sign in…'),
      );
      actions.replaceChildren(cancel, opener('Open the page again', 'ghost'));
      return;
    }
    const input = h('input', {className:'input', id:'server-signin-address', autocomplete:'off', spellcheck:'false', autocapitalize:'off', placeholder:'http://127.0.0.1…'});
    const error = h('p', {className:'meta bad', role:'alert', id:'server-signin-error', hidden:true});
    const wrong = text => { error.textContent = text; error.hidden = false; input.setAttribute('aria-invalid', 'true'); input.setAttribute('aria-describedby', error.id); input.focus(); };
    const go = button('Finish sign-in', 'primary', async () => {
      const value = input.value.trim();
      if (!value) return wrong('Sign in on the other page first. If it ends with an error, paste its address here.');
      go.disabled = true;
      const r = await signinCall('mcp.signin.paste', {name, id, value});
      go.disabled = false;
      if (!d.open || step !== 'link') return;  // the browser came back by itself meanwhile
      if (!r.ok) return wrong(r.text);
      input.value = '';
      show(r.answer);
    });
    input.addEventListener('keydown', e => { if (e.key === 'Enter') go.click(); });
    body.replaceChildren(
      h('p', {className:'muted'}, `Sign in on the ${label} page that just opened, then come back here.`),
      h('p', {className:'meta', role:'status'}, h('span', {className:'spinner', 'aria-hidden':'true'}), ' Waiting for you to sign in…'),
      h('label', {className:'field', for:input.id}, 'Does the last page show an error? That is normal. Copy its address and paste it here.', input),
      error,
      h('p', {className:'meta phone-only'}, 'Some phones do not let you copy that address. Then sign in on a computer.'),
    );
    actions.replaceChildren(cancel, opener('Open the page again', 'ghost'), go);
  };
  // the browser did not let orch open a page by itself: one press does
  const showOpen = () => {
    step = 'link';
    const open = opener('Open the sign-in page', 'primary');
    open.addEventListener('click', () => setTimeout(showWait, 0));
    body.replaceChildren(h('p', {className:'muted'}, `Sign in on the ${label} page, then come back here. orch never sees your password.`));
    actions.replaceChildren(cancel, open);
    open.focus();
  };
  const showAccount = account => {
    step = 'confirm';
    const use = button(account ? 'Use this account' : 'Yes, use it', account ? 'primary' : 'outline', async () => {
      use.disabled = other.disabled = true;
      const r = await signinCall('mcp.signin.keep', {name, id});
      if (!d.open) return;
      if (!r.ok || r.answer.state !== 'done') return failed(r.text || r.answer?.error);
      showDone();
    });
    const other = button('Use another account', 'ghost', () => begin(true));
    body.replaceChildren(
      h('p', {className:'muted', role:'status'}, (account ? 'Is this the right account?' : 'Did you just sign in yourself?') + ` Helpers in ${where()} will use it.`),
      h('div', {className:'account-box'}, h('span', {className:'avatar', 'aria-hidden':'true'}, label.slice(0, 1).toUpperCase()), h('div', {className:'grow'},
        h('strong', {}, account || 'Account not shown'),
        h('p', {className:'meta'}, account ? label : `${label} does not say which account signed in. Sign-in started by you at ${began}.`))),
    );
    actions.replaceChildren(cancel, other, use);
    use.focus();
  };
  const showDone = () => {
    step = 'done'; ended = true; stop();
    body.replaceChildren(h('div', {className:'banner success', role:'status'}, h('p', {className:'grow'},
      `Signed in to ${label}. ` + (item.ticket ? `The helper goes on with ${item.ticket}.` : 'Helpers use it from now on.'))));
    const ok = button('Done', 'primary', () => window.orch.close(d));
    actions.replaceChildren(ok);
    ok.focus();
    done?.();
  };
  // what orch says about the sign-in now; the same step is never drawn twice (a typed address stays)
  const show = a => {
    if (id && a.id && a.id !== id) return failed('This sign-in was replaced by a newer one.');
    if (a.state === 'failed' || a.state === 'stopped' || a.state === 'none') return failed(a.error);
    if (a.state === 'done') return showDone();  // another window of the person said yes
    if (a.state === 'confirm') { stop(); if (step !== 'confirm') showAccount(a.account); return; }
    if (a.state === 'checking' && step !== 'checking') { working('Checking the sign-in…'); step = 'checking'; }
    if (a.state === 'link' && a.link && step !== 'link') {
      const first = !link;
      link = a.link; direct = a.direct === true;
      const w = first ? window.open('', '_blank') : null;  // null: the browser wants a press for it
      if (w) { w.opener = null; w.location.replace(link); }
      if (w || !first) showWait(); else showOpen();
    }
    stop();
    timer = setTimeout(tick, SIGNIN_POLL_MS);
  };
  const tick = async () => {
    const mine = turn, r = await signinCall('mcp.signin.status', {name});
    if (!d.open || ended || mine !== turn || step === 'confirm') return;
    if (r.ok) show(r.answer); else timer = setTimeout(tick, SIGNIN_POLL_MS);  // one lost answer ends nothing
  };
  async function begin(another) {
    const mine = ++turn;
    stop();
    ended = false; id = ''; link = ''; direct = false;
    began = window.UI?.clock ? window.UI.clock(new Date().toISOString()) : '';
    working('Starting the sign-in…');
    const r = await signinCall('mcp.signin.start', {name, at:location.origin, ...(another ? {another:true} : {})});
    if (mine !== turn) return;
    if (!d.open) { if (r.ok && r.answer.id) signinCall('mcp.signin.cancel', {name, id:r.answer.id}); return; }
    if (!r.ok) return failed(r.text);
    id = r.answer.id || '';
    show(r.answer);
  }
  d.showModal();
  begin(false);
  return d;
}
