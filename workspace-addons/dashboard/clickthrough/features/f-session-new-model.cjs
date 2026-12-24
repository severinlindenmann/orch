// Runs on in the live bar's New menu (ORCH-710, ORCH-1660, draft D feature 12): the menu says the tool and model a new
// helper runs on, the usual ones preselected, and the helpers working; the person picks Haiku and starts it. The click is real: the server
// runs this checkout's `orch session new empty --model haiku` in the demo workspace (a stand-in helper). orch then
// lists the Empty helper on Haiku and its pane opens, found by the session and not by its title (the model line of a running pane: tests/live_model.test.js;
// the stand-in helper ends by itself within seconds, so it is not waited for here). The session is closed again at the end.
// The demo's stand-in tools take no model: first the menu says so; then the page's state marks them as taking one
// (as orch says for a tool it passes the model to), so the picker shows.
// The Focus wall's Start menu (ORCH-3738) holds the same rows, with the cost and without the terminal while typing is off.
// EMPTY_SHOTS=<folder> keeps pictures of the open menu and the pane at 1280 and 390 (for the UX checklist).
const path = require('node:path');
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };

module.exports = {
  name: 'New menu: Runs on shows the tool and model and the Empty helper starts on the one picked',
  covers: ['session.new'],
  async run({ page, open, reload, act, must, orch }) {
    let models = false;
    const shots = process.env.EMPTY_SHOTS || '';
    const shoot = async name => {
      if (!shots) return;
      await page.screenshot({ path: path.join(shots, name + '-1280.png') });
      await page.setViewportSize({ width: 390, height: 844 });
      await page.waitForTimeout(300);
      await page.screenshot({ path: path.join(shots, name + '-390.png') });
      await page.setViewportSize({ width: 1280, height: 900 });
      await page.waitForTimeout(300);
    };
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json();
      const into = st.delta ? st.set : st;
      if (!st.unchanged && into) {
        if (!st.delta || 'addons' in into) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
        if (!st.delta || 'settings' in into) {
          const s = into.settings || {};
          into.settings = { ...s,
            ...(models && Array.isArray(s.agents) ? { agents: s.agents.map(a => ({ ...a, models: true })) } : {}) };
        }
      }
      route.fulfill({ response: res, json: st });
    });
    await open('#home');
    await page.locator('#live-bar [data-lbar-new]').click();
    const menu = page.locator('#live-bar [data-key="lbar-new-menu"]');
    await menu.waitFor();
    must((await menu.innerText()).includes('This tool uses its own model.'), 'a tool without models does not say so');
    must(/helpers? working/.test(await menu.innerText()), 'the New menu does not show the helpers working');
    models = true;
    await reload();
    await page.locator('#live-bar [data-lbar-new]').click();
    await menu.waitFor();
    must((await menu.innerText()).includes('Runs on'), 'the New menu does not say what a new helper runs on');
    const usual = await menu.locator('[data-lnew-pick="model"]').inputValue();
    must(/\(usual\)/.test(await menu.locator('[data-lnew-pick="model"] option:checked').innerText()), 'the usual model is not preselected');
    await shoot('empty-menu');
    must(usual !== 'haiku', 'the demo would start on Haiku anyway');
    await menu.locator('[data-lnew-pick="model"]').selectOption('haiku');
    await act('session.new', () => menu.locator('[data-lbar-kind="empty"]').click());
    const listed = JSON.parse(orch('session', 'list', '--json'));
    const empty = listed.sessions.find(s => s.kind === 'empty' && s.model === 'haiku');
    must(empty, 'orch does not list the Empty helper on Haiku');
    // By the session, not by its title: the stand-in helper may already have ended (the pane then says so).
    await page.locator(`#live-dock .live-pane[data-session="${empty.id}"]`).waitFor({ timeout: 20000 });
    await shoot('empty-pane');
    // The Focus wall: what needs you first, then one Start menu with the same Runs on row and the cost (ORCH-3738).
    await open('#addon/focus');
    const start = page.locator('.wall-sum [data-key="wall-start"] [data-lbar-new="wall"]');
    await start.waitFor();
    must(!(await page.locator('.wall-sum [data-key="lbar-runs"]').count()), 'Runs on shows on the wall before the Start menu is opened');
    await start.click();
    const wmenu = page.locator('.wall-sum [data-key="wall-start-menu"]');
    await wmenu.waitFor();
    must((await wmenu.innerText()).includes('Runs on'), 'the Start menu does not say what a new session runs on');
    // Only a row that starts something new names the cost: one of an open or ended helper (this Empty one, a Manager
    // that an earlier click-through of the lane left) says so instead.
    const fresh = (await wmenu.locator('[data-lbar-kind]').allInnerTexts()).filter(t => !/Already open|Open: goes on|Ended: start it again|Starting…/.test(t));
    must(fresh.every(t => /uses paid helper time/.test(t)), 'the Start menu does not say a start costs helper time: ' + fresh.join(' / '));
    must(await wmenu.locator('[data-lnew-pick="model"]').count() === 1, 'the Start menu has no model picker');
    must(!(await wmenu.locator('[data-lbar-kind="terminal"]').count()), 'the Start menu offers a terminal while typing into it is off');
    await shoot('wall-start');
    orch('session', 'close', 'empty');
  },
};
