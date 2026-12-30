// Narrow windows: a state word in Settings stays whole (#5780) and the Show menu of Tickets opens inside the window
// (#5544), also beside the Live panel with the page's menu closed, where its button stands alone at the left edge.
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const HELPER = 't_nrw2801a';

// The Live panel on the right of the page. No helper can run here, so the sessions answer is the test's own (as in
// a-review-beside-focus.cjs); the panel and its width are the page's own.
async function openLive(page) {
  await page.route(/\/api\/state(\?.*)?$/, async route => {
    const res = await route.fetch();
    if (res.status() !== 200) return route.fulfill({ response: res });
    const st = await res.json(), into = st.delta ? st.set : st;
    if (!st.unchanged && into) {
      if (!st.delta || 'addons' in into) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
      if (!st.delta || 'settings' in into) into.settings = { ...(into.settings || {}), focus_preview_on: true };
      if (!st.delta || 'sessions' in into) into.sessions = [...(into.sessions || []), { id: HELPER, kind: 'manager', title: 'Manager', open: true }];
    }
    return route.fulfill({ response: res, json: st });
  });
  const helper = { id: HELPER, key: '', title: 'Manager', kind: 'manager', name: null, pinned: true, parent: null, small: [], status: 'idle', word: 'Idle', detail: '',
    waiting_on: [], question: null, tool: 'Helper', model: 'Sonnet', mode: 'live', opened_at: null, open_seconds: 600, idle_seconds: 180, closes_in_seconds: null, last_at: null, lines: [], open: true };
  await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { lines: 8, age_ms: 0, groups: [], now: new Date().toISOString(), sessions: [helper] } }));
  await page.route(/\/api\/sessions\/t_[a-z0-9]+$/, route => route.fulfill({ json: { available: true, sessions: [] } }));
  await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Focus</title><main>Focus</main>' }));
  await page.reload();
  await page.waitForFunction(() => window.LiveLayer && window.LiveSessions?.ready, null, { timeout: 15000 });
  await page.evaluate(id => { window.LiveLayer.open(id); window.LiveLayer.place('right'); }, HELPER);
  await page.locator('#live-dock[data-mode="right"] .live-pane').first().waitFor({ timeout: 15000 });
  await page.locator('#side-toggle').click();  // the person closes the page's menu to its icons
  await page.locator('.shell[data-side=rail]').waitFor({ timeout: 5000 });
}

module.exports = {
  name: 'Narrow windows: Connected stays one word in Settings, the Show menu stays inside the window',
  covers: ['page:settings/addons', 'page:tickets'],
  async run({ page, open, orch, orchAsPerson, addonOff, standins, until, must, reload, shot }) {
    const p = standins.publish, was = page.viewportSize(), problems = [];
    orchAsPerson('addon', 'add', 'publish', '--yes');
    orchAsPerson('publish', 'connect', p.url, '--workspace', p.workspace, '--token', p.token);
    orch('space', 'new', 'Narrow windows', '--icon', '🔭');
    // a ticket with a sub-ticket brings the "Part of" select, so the row of controls is too wide and the Show button
    // stands on a second row, at the left edge
    const cake = JSON.parse(orch('ticket', 'new', 'Narrow windows: order the cake', '--space', 'Narrow windows', '--json')).id;
    orch('ticket', 'new', 'Narrow windows: ask the baker', '--parent', cake);
    try {
      await open('#home');
      await until(s => (s.addons || []).some(a => a.name === 'publish'), 'Publish turned on');
      await reload();
      for (const width of [320, 390, 1280]) {
        await page.setViewportSize({ width, height: 844 });
        await open('#settings/addons/publish');
        const word = page.locator('[data-key="addon-detail-status"]');
        await word.waitFor({ timeout: 20000 });
        const seen = await word.evaluate(e => {
          const r = document.createRange(); r.selectNodeContents(e);
          return { text: e.innerText.trim(), lines: r.getClientRects().length, wide: document.documentElement.scrollWidth - innerWidth };
        });
        if (seen.text !== 'Connected' || seen.lines !== 1) problems.push(`${width} px: "${seen.text}" stands on ${seen.lines} lines`);
        if (seen.wide > 0) problems.push(`${width} px: Settings scrolls sideways by ${seen.wide} px`);
      }
      await shot('publish-connected');

      for (const [width, on] of [[760, false], [900, false], [1280, false], [1280, true]]) {
        await page.setViewportSize({ width, height: 844 });
        await open('#tickets?layout=list');
        if (on) await openLive(page);
        const button = page.locator('[data-key="show-menu-btn"]'), tick = page.locator('[data-key="show-opt-spaces"]');
        await button.click();
        await tick.waitFor();
        const at = `${width} px${on ? ' beside the Live panel' : ''}: the Show menu`;
        const inside = async when => {
          const pop = await page.locator('[data-key="show-menu"] > .show-pop').boundingBox(), b = await button.boundingBox();
          const ok = pop.x >= 0 && pop.x + pop.width <= width;
          if (!ok) problems.push(`${at} leaves the window ${when}: ${Math.round(pop.x)} to ${Math.round(pop.x + pop.width)} px`);
          if (width === 1280 && !on && Math.abs(pop.x + pop.width - b.x - b.width) > 1) problems.push(`${at} does not end at its button's right edge`);
          return ok;
        };
        const seen = await inside('when it opens');
        if (on) await shot('show-menu-beside-live', null, [[1280, 844]]);
        if (seen) {
          // a tick can be pressed and the menu stays open for the next one; the button's words change, so it may move
          await tick.click();
          if (!(await tick.isChecked())) problems.push(`${at} does not keep the tick`);
          await page.waitForTimeout(200);
          if (await inside('after a tick')) await tick.click();
          else await page.evaluate(() => document.querySelector('[data-key="show-opt-spaces"]').click());
        }
        await page.keyboard.press('Escape');
        if (await tick.isVisible()) problems.push(`${at} stays open after Escape`);
      }
    } finally {
      if (await page.locator('.shell[data-side=rail]').count()) await page.locator('#side-toggle').click().catch(() => {});
      await page.unrouteAll({ behavior: 'ignoreErrors' });
      await page.evaluate(() => Object.keys(localStorage).filter(k => k.startsWith('orch.live.')).forEach(k => localStorage.removeItem(k))).catch(() => {});
      await page.setViewportSize(was);
      await addonOff('publish');
    }
    must(!problems.length, problems.join('\n'));
  },
};
