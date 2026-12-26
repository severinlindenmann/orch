'use strict';
// The live page (draft D, ORCH-261; the only one since ORCH-816): the addresses of the add-on whose page has live sessions
// show this page: the wall of every session (pages/livewall.js), with the bar and the layer under every page. In
// a shared copy only its name and one line (it has no live sessions). The dashboard names no add-on: the page is found by its live_session capability.
function liveFocusOn() {
  // app.js (snapshot) is the last script: the tab shown again while the page still loads is no error (ORCH-5736)
  return typeof snapshot !== 'undefined' && !snapshot;
}
function livePageOf(id) {
  return addons().find(a => a.name === id && a.page?.live_session === true) || null;
}
// Sessions without a ticket (ORCH-364): one Start menu under the wall's counts (ORCH-3738, UX audit 10 Dec: what needs
// the person comes first, a start is a secondary choice that says its cost). It is the bar's New menu
// (pages/livebar.js window.LiveNew), opened under this button; the open ones show on the wall, pinned until unpinned (ORCH-361).
const liveWin = () => (typeof window === 'object' ? window : {});
function liveStartMenu() {
  return typeof liveWin().LiveNew?.startMenu === 'function' ? liveWin().LiveNew.startMenu() : null;
}
// ORCH-3732: the helper tool of the Runs on row is not signed in: the one sentence and Sign in under the Start menu
// (its helper, chat and manager rows are off; the terminal stays on). null when it can start.
function liveSignIn() {
  return typeof liveWin().LiveNew?.signIn === 'function' ? liveWin().LiveNew.signIn() : null;
}
function liveNextPage(r) {
  const a = livePageOf(r.id), label = addonLabel(a);
  // One top (D1) with its one sentence and the add-on's Settings button (D6).
  const top = () => heading(label, a?.dashboard?.subtitle || '', {settings:typeof addonSettingsHref === 'function' ? addonSettingsHref(a?.name) : null});
  if (!liveFocusOn()) return fragment(top(), h('p', {className:'meta', 'data-key':'live-next-copy'}, 'Live sessions are not in a shared copy. Open the dashboard of this workspace to see them.'));
  window.LiveSessions?.sync();
  return fragment(top(),
    h('section', {'data-key':'live-next', 'data-path':r.path || '', 'aria-label':'Sessions'}, liveWall()));
}
// One ticket's address (#addon/<page>/t/<ticket>, as Home, a ticket page or an old link names it): the page
// underneath and that ticket's session opened in the layer with the keyboard in it (ORCH-465). Once per address: closed again, it stays closed until the address changes.
function liveAddressTicket(r) {
  const m = r && r.kind === 'live' ? /^t\/([A-Za-z0-9_-]{1,64})$/.exec(r.path || '') : null;
  return m ? m[1] : null;
}
// ORCH-5728: a ticket made a moment ago reaches the page with its next read, so an unknown one is looked for on every
// paint while its address stands, and only after LIVE_ADDRESS_WAIT ms the page says there is none, once (ORCH-677).
const LIVE_ADDRESS_WAIT = 5000;
let liveAddressOpened = '', liveAddressMissed = null;
function liveOpenFromAddress(r, layer = liveWin().LiveLayer, known = typeof liveLayerSession === 'function' ? liveLayerSession : null, say = text => { const go = () => { location.hash = '#tickets'; }; go.label = 'Open Tickets'; liveWin().orch?.toast?.(text, 'error', go); }, later = (fn, ms) => setTimeout(fn, ms)) {
  const id = liveAddressTicket(r);
  if (!id) { liveAddressOpened = ''; liveAddressMissed = null; return false; }
  if (liveAddressOpened === r.hash || typeof layer?.open !== 'function') return false;
  if (!known?.(id)) {
    if (liveAddressMissed?.hash !== r.hash && typeof state === 'object' && Array.isArray(state?.tickets) && state.tickets.length) {  // the tickets are loaded
      const miss = liveAddressMissed = {hash:r.hash};
      later(() => { if (liveAddressMissed === miss && !known?.(id)) say('There is no ticket with this address. Find it on the Tickets page.'); }, LIVE_ADDRESS_WAIT);
    }
    return false;
  }
  liveAddressOpened = r.hash; liveAddressMissed = null;
  layer.open(id, true);
  return true;
}
if (typeof document === 'object') document.addEventListener('click', e => {
  const o = e.target.closest?.('[data-live-open]');
  if (o && typeof window.LiveLayer?.open === 'function' && !e.metaKey && !e.ctrlKey && !e.shiftKey && e.button === 0) {
    e.preventDefault(); window.LiveLayer.open(o.dataset.liveOpen);
  }
});
