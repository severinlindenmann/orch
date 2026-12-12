// A session without a ticket from the live bar's New menu (ORCH-364, draft D). The bar shows with the Focus add-on;
// the demo has none, so the page's state says it is on (nothing else is changed). The
// click is real: the server runs this checkout's `orch session new terminal` in the demo workspace. The plain terminal
// is the kind that starts no process (a placeholder until the terminal stage), so no helper runs. After a reload the
// session is still listed by orch and shown in the bar's Helpers menu.
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };

module.exports = {
  name: 'New menu: start a plain terminal without a ticket',
  covers: ['session.new'],
  async run({ page, open, reload, act, must, orch }) {
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json();
      // a full state, or a changes-only answer (ORCH-517) whose changed keys are in st.set; an unchanged answer
      // keeps the page's own copy, which already holds the stand-ins
      const into = st.delta ? st.set : st;
      if (!st.unchanged && into) {
        if (!st.delta || 'addons' in into) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
        // the plain terminal is offered only where the owner lets people type into it (ORCH-3738)
        if (!st.delta || 'settings' in into) into.settings = { ...(into.settings || {}), terminal_typing_on: true };
      }
      route.fulfill({ response: res, json: st });
    });
    // W-047: hold the request until the slow state has been observed; a fixed delay races
    // the browser on busy runners. Release it in finally, including on a failed assertion.
    let held = false, releaseStart;
    const startHeld = new Promise(resolve => { releaseStart = resolve; });
    await page.route(/\/api\/act$/, async route => {
      if (route.request().headers()['x-orch-op'] === 'session.new' && !held) { held = true; await startHeld; }
      route.continue();
    });
    await open('#home');
    await page.locator('#live-bar [data-lbar-new]').click();
    await page.locator('#live-bar [data-key="lbar-new-menu"]').waitFor();
    const starting = page.locator('#live-dock .live-pane[data-starting] .pane-starting');
    let box0 = null;
    await act('session.new', async () => {
      try {
        await page.locator('#live-bar [data-lbar-kind="terminal"]').click();
        // at once: the pane is open in its place, says Starting, New spins, the menu is closed
        await starting.waitFor({ timeout: 1000 });
        must((await starting.textContent()).includes('Starting Plain terminal'), 'the starting pane does not say what starts');
        must(await page.locator('#live-bar [data-key="lbar-new"][aria-busy="true"] [data-key="lbar-new-spinner"]').count(), 'New does not spin while the start runs');
        must(!(await page.locator('#live-bar [data-key="lbar-new-menu"]').count()), 'the New menu stays open over the starting pane');
        // a second click on New starts nothing while one runs
        await page.locator('#live-bar [data-lbar-new]').click();
        must(!(await page.locator('#live-bar [data-key="lbar-new-menu"]').count()), 'New opened its menu again while a start runs');
        await page.locator('#live-dock .pane-starting[data-state="slow"]').waitFor({ timeout: 10000 });
        must((await starting.textContent()).includes('Still starting'), 'a slow start does not say it still works');
        box0 = await page.locator('#live-dock .live-pane[data-starting]').boundingBox();  // after its slide-in: where it rests
      } finally { releaseStart(); }
    });
    await page.locator('#live-dock .live-pane:not([data-starting]) .live-pt', { hasText: 'Plain terminal' }).first().waitFor({ timeout: 20000 });
    must(!(await starting.count()), 'the starting pane stays after the session is there');
    // no jump: the session's pane has the place and size the starting pane had
    const box1 = await page.locator('#live-dock .live-pane:not([data-starting])').first().boundingBox();
    must(box0 && box1 && ['x', 'y', 'width', 'height'].every(k => Math.abs(box0[k] - box1[k]) <= 2), 'the pane moved or changed size when the terminal came: ' + JSON.stringify([box0, box1]));
    must(!(await page.locator('#live-bar [data-key="lbar-new"][aria-busy="true"]').count()), 'New still spins after the start');
    // a plain terminal's header is the >_ icon, its title and the workspace folder: no status pill, no Open ticket
    must(await page.locator('#live-dock .live-pane .live-pfolder').count(), 'the plain terminal does not show its workspace folder');
    must(!(await page.locator('#live-dock .live-pane [data-key="live-status"]').count()), 'a plain terminal has a status pill');
    must(!(await page.locator('#live-dock [data-key="live-open-ticket"]').count()), 'a session without a ticket offers Open ticket');

    const listed = JSON.parse(orch('session', 'list', '--json'));
    must(listed.sessions.some(s => s.kind === 'terminal' && s.open), 'orch does not list the plain terminal as open');
    await reload();
    // the bar's Helpers menu lists it (ORCH-2198: the bar row has no chips)
    await page.locator('#live-bar [data-lbar-list="helpers"]').click();
    await page.locator('#live-bar [data-key="lbar-pop"]', { hasText: 'Plain terminal' }).first().waitFor({ timeout: 20000 });
  },
};
