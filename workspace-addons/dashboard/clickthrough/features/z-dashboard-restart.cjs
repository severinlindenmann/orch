// Settings > About & updates > Dashboard: the person presses Restart dashboard (ORCH-3781). The server answers the
// click and starts `orch dashboard restart` in the background; the page says it is restarting and the button waits.
// This walk's server is a test server (clickthrough/server.py), not the workspace's background dashboard, so it
// stays up: the restart starts the workspace's own dashboard next to it, which the walk's clean-up (orch stop) ends.
// A second press while it restarts is refused in plain words. The page is reloaded at the end so its wait ends.
module.exports = {
  name: 'Settings About: Restart dashboard',
  covers: ['dashboard.restart'],
  async run({ page, open, reload, act, must }) {
    await open('#settings/about');
    const restart = page.locator('[data-key="dashboard-restart"]');
    await restart.waitFor({ timeout: 30000 });
    must((await restart.innerText()).trim() === 'Restart dashboard', 'the button does not say Restart dashboard');
    must(await page.locator('[data-key="dashboard-started"]').count() === 1, 'the card does not say since when the dashboard runs');
    await act('dashboard.restart', () => restart.click());
    const busy = page.locator('[data-key="dashboard-restarting"]');
    await busy.waitFor({ timeout: 10000 });
    must(await restart.isDisabled(), 'the button can be pressed again while the dashboard restarts');
    const second = await act('dashboard.restart', () => page.evaluate(() => fetch('/api/act', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ op: 'dashboard.restart', args: {} }) })), { refused: true });
    must(second.status === 409, 'a second restart was not refused: ' + JSON.stringify(second));
    await reload();
  },
};
