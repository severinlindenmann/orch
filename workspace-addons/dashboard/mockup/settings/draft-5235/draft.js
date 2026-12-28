/* Draft for ORCH-5235: computers in a customer's network. Not built. Sample data only.
   ?v=a (same page as the spare computers) or ?v=b (a page of its own); &show=ok, empty or problem.
   Draws into the real mockup page settings-spare.html, with parts of the master kit only. */
(async () => {
  const q = new URLSearchParams(location.search), v = q.get('v') === 'b' ? 'b' : 'a', state = ['ok', 'empty', 'problem'].includes(q.get('show')) ? q.get('show') : 'ok';
  const chip = (tone, text) => `<span class="chip ${tone}">${text}</span>`;
  const row = (label, value, action = '') => `<div class="setting-row"><div class="row-label">${label}</div><div class="row-value">${value}</div>${action ? `<div class="row-action">${action}</div>` : ''}</div>`;
  const btn = (text, kind = 'outline') => `<button type="button" class="btn ${kind} sm">${text}</button>`;
  const banner = (tone, title, text, action = '') => `<div class="banner ${tone}"><div class="grow"><b>${title}</b> ${text}</div>${action}</div>`;
  const run = (time, ticket, command, tone, result, why = '') => `<div class="card-row"><div class="grow"><p class="mono">${command}</p><p class="meta">${time} · ${ticket}${why && ' · ' + why}</p></div>${chip(tone, result)}</div>`;
  const customer = (name, tone, word, since, note, rows, runs) => `<section class="card" aria-label="${name}"><div class="card-h"><h2>${name}</h2>${chip(tone, word)}<span class="meta">${since}</span></div>${note ? `<div class="card-row">${note}</div>` : ''}${rows.join('')}${runs ? `<div class="card-h"><h3>Last commands</h3><span class="grow"></span><span class="meta">Every command is on its ticket</span></div>${runs.join('')}` : ''}</section>`;
  const addresses = 'db.intern:5432, wiki.intern:443';

  const muster = customer('Muster AG', 'success', 'On', 'answered 20 s ago', '', [
    row('Allowed for', 'ORCH-210 Check the stock export<p class="meta">Allowed by Severin. Ends when the ticket is done, on 4 January at the latest.</p>', btn('End now')),
    row('Customer’s ok', 'Until 1 December 2027<p class="meta">From Petra Keller, 2 December 2026</p>', btn('Open file', 'ghost')),
    row('May reach', `<span class="mono">${addresses}</span><p class="meta">Named in the ok. The customer keeps the final list on their computer.</p>`),
    row('Computer', 'werk-pc-2<p class="meta">Petra Keller looks after it</p>', btn('Remove', 'ghost'))
  ], [
    run('Today 10:42', 'ORCH-210', 'psql -h db.intern -c "select count(*) from stock"', 'success', 'Done'),
    run('Today 10:40', 'ORCH-210', 'curl https://shop.intern/', 'warning', 'Refused', 'not on the customer’s list')
  ]);
  const nord = customer('Nordhaus GmbH', 'outline', 'Switched off', 'by the customer, since 22 December', '', [
    row('Allowed for', '<span class="muted">No ticket. When a helper needs it, the ticket asks you.</span>'),
    row('Customer’s ok', 'Until 30 June 2027<p class="meta">From Jan Peters, 1 July 2026</p>', btn('Open file', 'ghost')),
    row('May reach', '<span class="mono">files.nord.lan:445</span>'),
    row('Computer', 'nh-buero-7<p class="meta">Jan Peters looks after it</p>', btn('Remove', 'ghost'))
  ]);
  const musterEnded = customer('Muster AG', 'danger', 'Ok ended', 'on 27 December',
    banner('error', 'Nothing runs there any more.', 'The customer’s ok ended yesterday. Ask Petra Keller for a new one, then add it here.', btn('Add the new ok')), [
      row('Allowed for', '<span class="muted">No ticket. ORCH-210 ended with the ok.</span>'),
      row('Customer’s ok', 'Ended 27 December 2026<p class="meta">From Petra Keller, 28 December 2025</p>', btn('Open file', 'ghost')),
      row('Computer', 'werk-pc-2<p class="meta">Petra Keller looks after it</p>', btn('Remove', 'ghost'))]);
  const nordSilent = customer('Nordhaus GmbH', 'warning', 'On, but not answering', 'since today 09:12',
    banner('attn', 'Commands can’t run there now.', 'Ask Jan Peters whether the computer is on and has internet.', btn('Check again')), [
      row('Allowed for', 'ORCH-233 Find the missing invoices<p class="meta">Allowed by Severin. Ends when the ticket is done, on 2 January at the latest.</p>', btn('End now')),
      row('Customer’s ok', 'Until 30 June 2027<p class="meta">From Jan Peters, 1 July 2026</p>', btn('Open file', 'ghost')),
      row('Computer', 'nh-buero-7<p class="meta">Jan Peters looks after it</p>', btn('Remove', 'ghost'))],
    [run('Today 09:14', 'ORCH-233', 'ls /archive/2026', 'warning', 'No answer', 'it may have run')]);
  const none = `<section class="card empty"><h3>No customer computer yet</h3><p>A helper can then use a tool that only answers inside a customer’s network. The customer’s written ok comes first.</p><div class="actions">${btn('Open the text for the customer')}${btn('Add customer computer', v === 'b' ? 'primary' : 'outline')}</div></section>`;
  const cards = state === 'empty' ? none : state === 'problem' ? musterEnded + nordSilent : muster + nord;
  const say = 'Helpers run single commands there, only for a ticket you allowed. These computers never take build work.';
  const add = state === 'empty' ? '' : btn('Add customer computer', v === 'b' ? 'primary' : 'outline');

  const base = new URL('../settings-spare.html', location.href);
  let page = await (await fetch(base)).text();
  page = page.replace('<head>', `<head><base href="${base.href}">`);
  const doc = new DOMParser().parseFromString(page, 'text/html');
  const panel = doc.getElementById('settings-panel-computers'), rail = doc.querySelector('[data-key="settings-tab-computers"]'), head = doc.querySelector('.set-page-h');
  if (v === 'a') {
    // One page for every computer that is not this one: the name loses "Spare".
    doc.title = 'Computers · orch'; head.textContent = 'Computers'; panel.setAttribute('aria-label', 'Computers');
    rail.querySelector('.set-rail-n').textContent = 'Computers';
    rail.querySelector('.set-rail-s').textContent = 'Your spare computers, and those in a customer’s network.';
    panel.querySelector('.set-sub').textContent = 'Your spare computers';
    panel.insertAdjacentHTML('beforeend', `<div class="stack" id="customer-computers"><div class="row between"><h3 class="set-sub">In a customer’s network</h3>${add}</div><p class="meta">${say}</p>${cards}</div>`);
  } else {
    doc.title = 'Customer networks · orch'; head.textContent = 'Customer networks'; panel.setAttribute('aria-label', 'Customer networks');
    const own = rail.cloneNode(true); rail.removeAttribute('aria-current'); own.dataset.key = 'settings-tab-customers';
    own.querySelector('.set-rail-n').textContent = 'Customer networks';
    own.querySelector('.set-rail-s').textContent = 'Computers at a customer that helpers may use for one ticket.';
    rail.after(own);
    panel.innerHTML = `<div class="stack"><div class="row between"><h3 class="set-sub">Customers</h3>${add}</div><p class="meta">${say}</p>${cards}</div>`;
  }
  document.open(); document.write('<!doctype html>' + doc.documentElement.outerHTML); document.close();
})();
