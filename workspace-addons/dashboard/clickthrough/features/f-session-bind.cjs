// ORCH-3972 (Severin picked draft A of ORCH-3975; ORCH-3976 q1: the Link button comes with it): the Live page's New lists
// the open terminal ("Plain terminal · Open · go to it") and opens another one with New terminal (`orch session new
// terminal --another`, real, in the demo workspace). In the new terminal's pane, Link to a ticket picks an open
// ticket and links it (`orch session bind`); after a reload the button shows the ticket's key, and Unlink ends it
// (`orch session unbind`). Both terminals are ended at the end.
// BIND_SHOTS=<folder> keeps pictures of the menu and the Link menu at 1280, 1920 and 390 (for the UX checklist).
const path = require('node:path');
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };

module.exports = {
  name: 'Live New: open terminals, another terminal, and Link a terminal to a ticket',
  covers: ['session.new', 'session.bind', 'session.unbind'],
  async run({ page, open, reload, act, must, orch }) {
    const shots = process.env.BIND_SHOTS || '';
    const shoot = async name => {
      if (!shots) return;
      await page.waitForTimeout(400);  // after the menu's open animation
      await page.screenshot({ path: path.join(shots, name + '-1280.png') });
      await page.setViewportSize({ width: 1920, height: 1080 });
      await page.waitForTimeout(300);
      await page.screenshot({ path: path.join(shots, name + '-1920.png') });
      await page.setViewportSize({ width: 390, height: 844 });
      await page.waitForTimeout(300);
      await page.screenshot({ path: path.join(shots, name + '-390.png') });
      await page.setViewportSize({ width: 1280, height: 900 });
      await page.waitForTimeout(300);
    };
    // the terminal rows show only where the owner lets people type into the plain terminal
    const dress = st => {
      const into = st && (st.delta ? st.set : st);
      if (!st || st.unchanged || !into || typeof into !== 'object') return st;
      if (!st.delta || 'addons' in into) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
      if (!st.delta || 'settings' in into) into.settings = { ...(into.settings || {}), terminal_typing_on: true };
      return st;
    };
    for (const re of [/\/api\/state(\?.*)?$/, /\/api\/act$/]) {
      await page.route(re, async route => {
        const res = await route.fetch();
        if (res.status() !== 200) return route.fulfill({ response: res });
        route.fulfill({ response: res, json: dress(await res.json()) });
      });
    }
    await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Focus</title><main>Focus</main>' }));
    const terms = () => JSON.parse(orch('session', 'list', '--json')).sessions.filter(s => s.kind === 'terminal' && s.open);
    orch('session', 'new', 'terminal');
    const first = terms()[0];
    must(first, 'the first plain terminal did not open');
    try {
      await open('#addon/focus');
      await page.waitForFunction(() => window.LiveLayer && window.LiveSessions?.ready, null, { timeout: 15000 });
      const start = page.locator('main [data-key="wall-new-host"] [data-lbar-new="wall"]');
      await start.waitFor();
      await start.click();
      const menu = page.locator('main [data-key="wall-start-menu"]');
      await menu.waitFor();
      const go = menu.locator(`[data-lbar-go="${first.id}"]`);
      await go.waitFor({ timeout: 10000 });
      must(/Plain terminal/.test(await go.innerText()) && /go to it/.test(await go.innerText()), 'the open terminal is not a row of its own');
      must((await menu.innerText()).includes('No helper time'), 'the Terminals group does not say its cost');
      await shoot('bind-menu');
      await act('session.new', () => menu.locator('[data-lbar-kind="terminal"]').click());
      const open2 = terms();
      must(open2.length === 2, 'New terminal did not open a second terminal next to the first');
      const second = open2.find(s => s.id !== first.id);
      const pane = page.locator(`#live-dock .live-pane[data-session="${second.id}"]`);
      await pane.waitFor({ timeout: 20000 });
      // Link to a ticket: the open tickets, then Link
      const link = pane.locator('[data-key="live-bind"]');
      await link.waitFor({ timeout: 15000 });
      await link.click();
      const pick = pane.locator('[data-key="live-bind-pick"]');
      await pick.waitFor();
      const value = await pick.locator('option').nth(1).getAttribute('value');
      must(value, 'Link to a ticket lists no open ticket');
      await pick.selectOption(value);
      await shoot('bind-pick');
      await act('session.bind', () => pane.locator('[data-key="live-bind-go"]').click());
      const bound = terms().find(s => s.id === second.id);
      must(bound && bound.bound && bound.bound.id === value, 'orch does not list the terminal as linked to the ticket');
      await reload();
      await page.waitForFunction(() => window.LiveLayer && window.LiveSessions?.ready, null, { timeout: 15000 });
      await page.evaluate(id => window.LiveLayer.open(id), second.id);
      const again = page.locator(`#live-dock .live-pane[data-session="${second.id}"] [data-key="live-bind"]`);
      await again.waitFor({ timeout: 15000 });
      if (bound.bound.key) {
        await page.waitForFunction(([sel, key]) => document.querySelector(sel)?.textContent.includes(key),
          [`#live-dock .live-pane[data-session="${second.id}"] [data-key="live-bind"]`, bound.bound.key], { timeout: 15000 });
      }
      await again.click();
      await act('session.unbind', () => page.locator(`#live-dock .live-pane[data-session="${second.id}"] [data-key="live-bind-off"]`).click());
      must(!terms().find(s => s.id === second.id)?.bound, 'Unlink left the terminal linked');
    } finally {
      for (const s of terms()) orch('session', 'end', s.id);
    }
  },
};
