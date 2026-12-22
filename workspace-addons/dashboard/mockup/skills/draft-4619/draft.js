// ORCH-4619 drafts. ?draft=A one window everywhere | B the Skills page's side panel | C steps inside the card.
// &step=wait|wrong|account|unknown|done opens a step at once (pictures); without it the page is clickable.
(() => {
  'use strict';
  const q = new URLSearchParams(location.search), draft = q.get('draft') || 'A';
  const page = document.documentElement.dataset.prefix ? 'skills' : document.querySelector('.home-page') ? 'home' : document.querySelector('.ticket-page') ? 'ticket' : 'chat';
  const KEY = page === 'chat' ? 'PIL-3' : 'ORCH-12';
  const el = (t, p = {}, ...k) => { const n = document.createElement(t); for (const [a, v] of Object.entries(p)) { if (v == null || v === false) continue; if (a === 'text') n.textContent = v; else if (a.startsWith('on')) n.addEventListener(a.slice(2), v); else n.setAttribute(a, v === true ? '' : v); } n.append(...k.filter(Boolean)); return n; };
  const btn = (text, look, onclick) => el('button', {type: 'button', class: 'btn sm ' + look, text, onclick});
  let step = '';

  // The same steps in every draft; only the place differs. close(): leave; finished(): signed in.
  function steps(name, waits, close, finished) {
    const box = el('div', {class: 'd-steps'});
    const show = (...k) => { box.replaceChildren(...k.filter(Boolean)); box.querySelector('[aria-invalid],[data-main]:not([data-quiet])')?.focus({preventScroll: true}); };
    const foot = (...b) => el('div', {class: 'actions'}, ...b);
    const main = (t, f) => { const b = btn(t, 'primary', f); b.dataset.main = ''; return b; };
    function wait(wrong) {
      const i = el('input', {class: 'input', autocomplete: 'off', spellcheck: 'false', placeholder: 'http://127.0.0.1…', 'aria-invalid': wrong ? 'true' : null});
      if (wrong) i.value = 'https://login.migros.example/done';
      const go = () => (/^http:\/\/127\.0\.0\.1.*code=/.test(i.value.trim()) ? account(false) : wait(true));
      i.addEventListener('keydown', e => { if (e.key === 'Enter') go(); });
      show(el('p', {class: 'muted', text: `Sign in on the ${name} page that just opened, then come back here.`}),
        el('p', {class: 'meta', role: 'status'}, el('span', {class: 'spinner', 'aria-hidden': 'true'}), ' Waiting for you to sign in…'),
        el('label', {class: 'field'}, 'Does the last page show an error? That is normal. Copy its address and paste it here.', i),
        wrong && el('p', {class: 'meta bad', role: 'alert', text: 'That is the address of another page. Copy the one from the page with the error, all of it.'}),
        el('p', {class: 'meta d-phone', text: 'Some phones do not let you copy that address. Then sign in on a computer.'}),
        foot(btn('Cancel', 'ghost', close), btn('Open the page again', 'ghost', () => {}), (() => { const b = main('Finish sign-in', go); b.dataset.quiet = ''; return b; })()));
    }
    function account(unknown) {
      show(el('p', {class: 'muted', text: (unknown ? 'Did you just sign in yourself? ' : 'Is this the right account? ') + `Helpers in ${page === 'chat' ? 'Pilatus' : 'Demo'} will use it.`}),
        el('div', {class: 'd-acct'}, el('span', {class: 'avatar', 'aria-hidden': 'true', text: name[0]}), el('div', {class: 'grow'},
          el('strong', {text: unknown ? 'Account not shown' : 'severin@example.ch'}),
          el('p', {class: 'meta', text: unknown ? `${name} does not say which account signed in. Sign-in started by you at 11:26.` : name}))),
        foot(btn('Cancel', 'ghost', close), btn('Use another account', 'ghost', () => wait(false)), unknown ? btn('Yes, use it', 'outline', done) : main('Use this account', done)));
    }
    function done() {
      show(el('div', {class: 'banner success', role: 'status'}, el('p', {class: 'grow', text: `Signed in to ${name}.` + (waits ? ` The helper goes on with ${KEY}.` : ' Helpers use it from now on.')})),
        foot(main('Done', finished)));
    }
    ({wrong: () => wait(true), account: () => account(false), unknown: () => account(true), done}[step] || (() => wait(false)))();
    return box;
  }
  function windowFor(name, waits, look, after, extra) {
    const d = el('dialog', {class: look, 'aria-label': 'Sign in to ' + name});
    const shut = () => d.close();
    const inner = [el('h2', {tabindex: '-1', text: 'Sign in to ' + name}), extra, steps(name, waits, shut, () => { shut(); after?.(); })];
    d.append(...(look === 'sheet' ? [el('div', {class: 'sheet-h'}, inner[0]), el('div', {class: 'stack'}, ...inner.slice(1).filter(Boolean))] : [el('div', {class: 'stack'}, ...inner.filter(Boolean))]));
    d.addEventListener('close', () => d.remove(), {once: true});
    document.body.append(d); d.showModal(); setTimeout(() => (d.querySelector('.d-steps [aria-invalid],.d-steps [data-main]:not([data-quiet])') || d.querySelector('h2')).focus(), 60);
  }
  function start(host, name, waits, after) {
    if (draft === 'A') return windowFor(name, waits, 'dialog ui-bottom-close', after);
    if (draft === 'B') {
      if (page !== 'skills') { location.href = new URL('../skills/draft-4619/skills.html?draft=B&tab=services&step=wait&from=' + page, document.baseURI); return; }
      const from = q.get('from');
      return windowFor(name, waits, 'sheet', after, from ? el('p', {}, el('a', {class: 'btn ghost sm', href: `draft-4619/${from}.html?draft=B`, text: from === 'home' ? '← Back to Home' : from === 'chat' ? '← Back to the chat' : '← Back to ' + KEY})) : null);
    }
    host.querySelector('.d-inline')?.remove();
    const wrap = el('div', {class: 'd-inline'});
    const stop = () => { wrap.remove(); host.querySelector('[data-again]')?.removeAttribute('hidden'); };
    host.querySelector('[data-again]')?.setAttribute('hidden', '');
    wrap.append(steps(name, waits, stop, () => { stop(); after?.(); })); host.append(wrap);
  }
  const again = (host, name, after) => { const b = btn('Sign in again', 'outline', e => { e.stopPropagation(); step = ''; start(host(), name, true, after); }); b.dataset.again = ''; return b; };

  function home() {
    const card = document.querySelector('#needs-you'), row = el('div', {class: 'card-row home-need need-acts', style: 'flex-wrap:wrap'},
      el('div', {class: 'grow'}, el('p', {}, el('strong', {text: 'Migros Online needs you to sign in again.'})),
        el('p', {class: 'meta'}, 'A helper waits until 11:31: ', el('a', {href: 'draft-4619/ticket.html', text: 'ORCH-12 Order the food for the team lunch'}))));
    row.append(el('div', {class: 'acts'}, again(() => row, 'Migros Online', () => row.remove())));
    card.querySelector('.card-h').after(row); card.querySelector('.card-h .meta').textContent = '6'; return row;
  }
  function notice(tail) {
    const b = el('div', {class: 'banner attn', role: 'status'}, el('div', {class: 'grow'}, el('strong', {text: 'Migros Online needs you to sign in again.'}), el('p', {text: tail})));
    b.append(again(() => b, 'Migros Online', () => b.remove())); return b;
  }
  function ticket() { const b = notice(q.get('late') ? 'The helper went on without it at 11:31. Sign in, and it can use Migros Online again.' : 'The helper waits until 11:31. After that it goes on without Migros Online.'); document.querySelector('.ticket-heading').after(b); b.style.margin = '16px 0'; return b; }
  function chat() {
    document.querySelector('.chat-ask-own')?.remove();
    const b = notice('Your answer goes on as soon as you sign in. The helper waits until 11:31.');
    const a = document.querySelector('.chat-answer .thread-line-text'); a.replaceChildren(el('p', {text: 'I am checking the food order in Migros Online.'}), b); b.style.marginTop = '12px'; return b;
  }
  function skills() {
    const fix = () => {
      const intro = document.querySelector('#loaded > p.meta'); if (intro && !intro.dataset.d) { intro.dataset.d = '1'; intro.textContent = 'Services (MCP servers) your helpers can use. Sign in once here and every helper uses it.'; }
      for (const b of document.querySelectorAll('#list button[aria-label^="Show how to fix"]')) {
        const n = b.getAttribute('aria-label').replace('Show how to fix ', ''), waits = n === 'Migros Online', tr = b.closest('tr');
        const host = () => { if (draft !== 'C') return tr; document.querySelector('[data-open]')?.remove(); const td = el('td', {colspan: '9'}), r = el('tr', {'data-open': ''}, td); tr.after(r); return td; };
        b.replaceWith(btn(waits ? 'Sign in again' : 'Sign in', 'outline', e => { e.stopPropagation(); step = ''; start(host(), n, waits, () => { document.querySelector('[data-open]')?.remove(); }); }));
      }
    };
    new MutationObserver(fix).observe(document.getElementById('loaded'), {childList: true, subtree: true}); fix();
  }
  addEventListener('load', () => {
    const host = {home, ticket, chat, skills}[page](); const s = q.get('step');
    if (!s) return;
    setTimeout(() => { step = s; const b = page === 'skills' ? [...document.querySelectorAll('#list button')].find(x => x.textContent === 'Sign in again') : host.querySelector('[data-again]');
      const keep = step; if (page === 'skills') { const tr = b.closest('tr'); let h = tr; if (draft === 'C') { h = el('td', {colspan: '9'}); tr.after(el('tr', {'data-open': ''}, h)); } step = keep; start(h, 'Migros Online', true); } else start(host, 'Migros Online', true, () => host.remove()); }, 400);
  });
})();
