/* The web app mockup (ORCH-4141): snapshots of the running page (relay/tests/browser-page/screens.mjs with SNAP=this
   folder). Only the way between the screens is wired here: tabs, rows and the top bar open the matching snapshot. */
(function () {
  'use strict';
  const page = { chats: 'index.html', tickets: 'ticket.html', needs: 'needs.html', settings: 'settings.html', new: 'new.html' };
  document.addEventListener('click', (e) => {
    const t = e.target.closest('[data-tab], [data-go], [data-open-ticket], [data-open-chat], [data-signin]');
    if (!t) return;
    e.preventDefault();
    let to = '';
    if (t.dataset.tab) to = page[t.dataset.tab];
    else if (t.dataset.go) to = page[t.dataset.go] || 'index.html';
    else if (t.hasAttribute('data-open-ticket')) to = 'ticket.html';
    else if (t.hasAttribute('data-open-chat')) to = 'index.html';
    else if (t.hasAttribute('data-signin')) to = 'index.html';
    if (to) location.href = to;
  });
})();
