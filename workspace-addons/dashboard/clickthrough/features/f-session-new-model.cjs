// Runs on in the live bar's New menu (ORCH-710, ORCH-1660, draft D feature 12): the menu says the tool and model a new
// helper runs on, the usual ones preselected, and the helpers working; the person picks Haiku and starts it. The click is real: the server
// runs this checkout's `orch session new empty --model haiku` in the demo workspace (a stand-in helper). orch then
// lists the Empty helper on Haiku and its pane opens, found by the session and not by its title (the model line of a running pane: tests/live_model.test.js;
// the stand-in helper ends by itself within seconds, so it is not waited for here). The session is closed again at the end.
// The demo's stand-in tools take no model: first the menu says so; then the page's state marks them as taking one
// (as orch says for a tool it passes the model to), so the picker shows.
// The Live page's New in its heading (ORCH-3972, draft A) holds the same rows, with the cost and without the terminal
// while typing is off; Runs on is one chip at its foot that shows the tools and models in the menu's place.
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
      await page.waitForTimeout(400);  // after the menu's open animation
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
    // ORCH-3972 (draft A): the foot says what helpers run on, in one chip; a tool without models names only itself
    const chip = menu.locator('[data-key="lbar-runs-chip"]');
    must(!(await chip.innerText()).includes(' · '), 'a tool without models names a model');
    must(/helpers? working/.test(await menu.innerText()), 'the New menu does not show the helpers working');
    must((await menu.innerText()).includes('Chat with a helper'), 'the New menu has no Chat with a helper');
    must(!(await menu.locator('[data-lbar-kind="chat"]').count()), 'the chat and the helper with no task are still two choices');
    models = true;
    await reload();
    await page.locator('#live-bar [data-lbar-new]').click();
    await menu.waitFor();
    must((await menu.innerText()).includes('Helpers run on'), 'the New menu does not say what a new helper runs on');
    must(/ · Sonnet/.test(await chip.innerText()), 'the chip does not name the usual model');
    await shoot('empty-menu');
    await chip.click();
    const haiku = menu.locator('[data-lbar-runs$="|haiku"]');
    await haiku.waitFor();
    must(await menu.locator('[role="menuitemradio"][aria-checked="true"]').count() === 1, 'the usual model is not marked');
    await shoot('empty-runs-on');
    await haiku.click();
    await chip.waitFor();
    must(/ · Haiku/.test(await chip.innerText()), 'the chip does not say the model picked');
    await act('session.new', () => menu.locator('[data-lbar-kind="empty"]').click());
    const listed = JSON.parse(orch('session', 'list', '--json'));
    const empty = listed.sessions.find(s => s.kind === 'empty' && s.model === 'haiku');
    must(empty, 'orch does not list the Empty helper on Haiku');
    // By the session, not by its title: the stand-in helper may already have ended (the pane then says so).
    await page.locator(`#live-dock .live-pane[data-session="${empty.id}"]`).waitFor({ timeout: 20000 });
    await shoot('empty-pane');
    // The Live page: New is the one filled button in its heading and opens the same menu, with the cost (ORCH-3972)
    await open('#addon/focus');
    const start = page.locator('main [data-key="wall-new-host"] [data-lbar-new="wall"]');
    await start.waitFor();
    must(!(await page.locator('main [data-key="wall-start-menu"]').count()), 'the menu shows before New is pressed');
    await start.click();
    const wmenu = page.locator('main [data-key="wall-start-menu"]');
    await wmenu.waitFor();
    must((await wmenu.innerText()).includes('Helpers run on'), 'the New menu does not say what a new session runs on');
    must(/uses paid helper time/i.test(await wmenu.innerText()), 'the New menu does not say a start costs helper time');
    must(!(await wmenu.locator('[data-lbar-kind="terminal"]').count()), 'the New menu offers a terminal while typing into it is off');
    await shoot('wall-start');
    orch('session', 'close', 'empty');
  },
};
