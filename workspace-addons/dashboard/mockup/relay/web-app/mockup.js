/* The web app mockup (ORCH-4141): snapshots of the running page (relay/tests/browser-page/screens.mjs with SNAP=this
   folder, more.mjs for step 4: read aloud, a group, team chat, the viewer, Start, and install.mjs for step 3: notify, the
   notifications row, and offline, a text that waits for the connection; ORCH-4144). Only the way between the screens is wired here: tabs, rows and the top bar open the matching snapshot. */
(function () {
  'use strict';
  const page = { chats: 'index.html', tickets: 'tickets.html', needs: 'needs.html', settings: 'settings.html', new: 'new.html', start: 'start.html' };
  document.addEventListener('click', (e) => {
    // ORCH-6215: Hide in this browser, and Show, lead to the list with the quiet line and back
    const h = e.target.closest('[data-hide-here], [data-show-here]');
    if (h) { location.href = h.dataset.hideHere !== undefined ? 'hidden.html' : 'index.html'; return; }
    // ORCH-6352, ORCH-6353: Mark as read and Read all lead to the list with the quiet line; the filter to the empty list and back
    const r = e.target.closest('[data-mark-read], [data-read-all]'), f = e.target.closest('[data-ticket-show], [data-ticket-ws], [data-ticket-show-all]');
    if (r) { location.href = 'needs-read.html'; return; }
    if (f) { location.href = f.dataset.ticketShow === 'all' || f.dataset.ticketWs === '' || f.hasAttribute('data-ticket-show-all') ? 'tickets.html' : 'tickets-filtered.html'; return; }
    // ORCH-6358: an answered result leaves a line in the ticket's chat
    // ORCH-6361: with another one waiting, the bar to it stands above the message box; the x closes it, Next opens it
    if (e.target.closest('[data-verdict="ok"], [data-verdict="talk"]')) { location.href = 'ticket-next.html'; return; }
    if (e.target.closest('[data-next-close]')) { location.href = 'ticket-accepted.html'; return; }
    const t = e.target.closest('[data-tab], [data-go], [data-open-ticket], [data-open-chat], [data-signin], [data-open-group], [data-view], [data-team-open]');
    if (!t) return;
    e.preventDefault();
    let to = '';
    if (t.dataset.tab) to = page[t.dataset.tab];
    else if (t.dataset.go) to = page[t.dataset.go] || 'index.html';
    // ORCH-6362: a ticket whose computer is off says so
    // ORCH-6737: a ticket whose helper stopped says Paused
    else if (t.hasAttribute('data-open-ticket')) to = /Computer not reachable/.test(t.textContent) ? 'ticket-not-reachable.html' : /the helper stopped/.test(t.textContent) ? 'ticket-paused.html' : 'ticket.html';
    else if (t.hasAttribute('data-open-chat')) to = 'index.html';
    else if (t.hasAttribute('data-signin')) to = 'index.html';
    else if (t.hasAttribute('data-open-group')) to = 'group.html';
    else if (t.hasAttribute('data-view')) to = 'viewer.html';
    else if (t.hasAttribute('data-team-open')) to = 'team.html';
    if (to) location.href = to;
  });
})();
