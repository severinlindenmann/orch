'use strict';
// Mockup of the workspace switcher (ORCH-1273): the page runs the product switcher (switcher.js, places.js) and hands
// it demo data the way the dashboard does (an orch:state event). ?state= picks what shows: menu (default), keep
// (places arrived in a link), empty (a fresh browser), add, share, relay (signed in through the relay, ORCH-4249: one
// merged list with the find field, source marks, offline and "Address not set" rows; opened from another address than 127.0.0.1 this
// computer's rows show "On <computer>" and are not links). Nothing leaves this page.
(() => {
  const state = new URLSearchParams(location.search).get('state') || 'menu';
  const relayStates = ['relay', 'hide', 'hidden', 'hidden-open'];  // ORCH-4525: the Hide item, Hidden (N) closed and open
  const P = window.OrchPlaces, t = Date.now(), day = 864e5;
  const demo = [
    {id: 'notebook0001', url: 'http://127.0.0.1:64381', kind: 'workspace', name: 'Notebook', color: 'blue', changed: t, opened: t - day},
    {id: 'fernscout001', url: 'https://fs.office.example.ch', kind: 'workspace', name: 'Fernscout', color: 'teal', changed: t, opened: t - 3 * day},
    {id: 'kunden000001', url: 'http://10.20.0.14:8790', kind: 'workspace', name: 'Kunden-Support', color: 'amber', changed: t},
    {id: 'relay0000001', url: 'https://relay.example.ch/admin', kind: 'relay', name: 'Relay', changed: t, opened: t - day},
    {id: 'publish00001', url: 'https://publish.example.ch/admin', kind: 'publish', name: 'Publish', changed: t, opened: t - 14 * day},
  ];
  try { localStorage.removeItem('orch.places.hidden'); localStorage.removeItem(P.KEY); sessionStorage.removeItem(P.INCOMING); } catch (_) { /* a preview without storage */ }
  if (state !== 'empty') P.save(null, P.tidy(state.startsWith('hid') ? demo.slice(1, 2) : demo, t), t);
  if (state === 'keep') {
    try {
      sessionStorage.setItem(P.INCOMING, P.pack([
        {id: 'pilatus00001', url: 'https://pilatus.example.ch', kind: 'workspace', name: 'Pilatus', color: 'orange', changed: t},
        {id: 'lab000000001', url: 'https://lab.internal.example.ch', kind: 'workspace', name: 'Lab', color: 'violet', changed: t}], t));
    } catch (_) { /* a preview without storage */ }
  }
  if (relayStates.includes(state)) {
    const away = state !== 'relay' && state !== 'hide';
    const R = (id, name, extra) => Object.assign({id, name, icon: null, color: null, current: false, hidden: false, dashboard_url: null, online: true, last_seen: null, web_app: false}, extra);
    const relay = [
      R('ws_home', 'Orch development', {current: true, color: 'teal', dashboard_url: 'https://dev.example.ch'}),
      R('ws_fern', 'Fernscout', {color: 'cyan', dashboard_url: 'https://fs.office.example.ch'}),
      R('ws_mgmt', 'Management', {color: 'amber', dashboard_url: 'https://mgmt.example.ch'}),
      R('ws_demo', 'Demo dashboard', {hidden: away, color: 'teal', dashboard_url: 'https://demo.example.ch'}),
      R('ws_pers', 'Personal', {hidden: away, color: 'violet', online: false, dashboard_url: 'https://me.example.ch'}),
      R('ws_pub', 'Publish site', {hidden: away, color: 'green'}),
    ];
    const realFetch = window.fetch.bind(window);
    window.fetch = (url, opts) => (String(url) === '/api/places/hidden' ? Promise.resolve(new Response('{}', {status: 200})) : String(url).startsWith('/api/places')
      ? Promise.resolve(new Response(JSON.stringify({relay, relay_name: 'relay.example.ch', relay_url: 'https://relay.example.ch', computer: 'mac-studio'}), {status: 200}))
      : realFetch(url, opts));
  }
  window.dispatchEvent(new CustomEvent('orch:state', {detail: {workspace: 'Orch development', look: {
    icon: null, color: 'teal', place_id: 'ws_' + 'a1b2c3d4e5f6a7b8c9d0e1f2',
    workspaces: [
      {name: 'Orch development', here: true, needs: 2, url: 'http://127.0.0.1:8786/'},
      {name: 'Marketing', needs: 0, url: null},
      ...(relayStates.includes(state) ? [{name: 'Fernscout', needs: 7, url: 'http://127.0.0.1:8787/'}, {name: 'Lab', needs: null, url: 'http://127.0.0.1:8788/'}] : []),
    ]}}}));
  // links in the menu stay on this page
  document.addEventListener('click', e => {
    const a = e.target.closest && e.target.closest('.sw-menu a');
    if (a) { e.preventDefault(); e.stopImmediatePropagation(); window.UI && UI.toast('Opens ' + a.getAttribute('href')); }
  }, true);
  // on a phone the switcher sits in the side menu (More): show it open, as after a tap on More
  if (matchMedia('(max-width:720px)').matches) document.querySelector('.sidebar')?.setAttribute('data-open', 'true');
  const open = () => document.querySelector('.workspace.ws-switch').click();
  open();
  if (state === 'hide') setTimeout(() => { const b = document.querySelector('[data-more="r:ws_pers"]'); b?.scrollIntoView({block: 'center'}); b?.click(); }, 300);
  if (state === 'hidden-open') setTimeout(() => { document.querySelector('[data-testid=ws-hidden]')?.click(); document.querySelector('[data-testid=ws-show]')?.scrollIntoView({block: 'center'}); }, 300);
  if (state === 'hidden') setTimeout(() => document.querySelector('[data-testid=ws-hidden]')?.scrollIntoView({block: 'center'}), 300);
  if (state === 'add') document.querySelector('[data-testid=ws-add]')?.click();
  if (state === 'share') document.querySelector('[data-testid=ws-share]')?.click();

  const bar = document.createElement('div');
  bar.className = 'preview-controls';
  bar.setAttribute('aria-label', 'Preview controls');
  const label = document.createElement('span');
  label.textContent = 'Preview controls';
  bar.append(label);
  for (const [key, text] of [['menu', 'Menu'], ['keep', 'From a link'], ['add', 'Add place'], ['share', 'Share'], ['empty', 'Empty'], ['relay', 'Relay sign-in'], ['hide', 'Hide'], ['hidden', 'Hidden'], ['hidden-open', 'Hidden, open']]) {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = text;
    if (key === state) b.setAttribute('aria-pressed', 'true');
    b.onclick = () => { location.search = '?state=' + key; };
    bar.append(b);
  }
  if (!new URLSearchParams(location.search).has('nobar')) document.body.append(bar);  // nobar: for pictures
})();
