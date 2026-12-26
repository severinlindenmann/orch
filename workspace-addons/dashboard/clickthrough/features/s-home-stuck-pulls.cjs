// ORCH-6172: every stuck pull request wait that wakes nobody is listed once, on one row of Home's Needs you, with Not now.
const fs = require('fs');
const path = require('path');

module.exports = {
  name: 'Home: the pull requests that will not merge by themselves are one row, and Not now puts it off',
  covers: ['page:home'],
  async run({ page, workspace, open, reload, must, orch, until, shot, addonOn, addonOff }) {
    const made = ['Invite page', 'Price list export', 'Sign-in words', 'Weekly report'].map(t =>
      JSON.parse(orch('ticket', 'new', 'Stuck walk: ' + t, '--json')));
    for (const t of made) orch('ticket', 'status', t.id, 'ready');  // a Backlog ticket asks nothing of the person
    await open('#home');
    await addonOn('pull-requests');
    await until(s => (s.addons || []).some(a => a.name === 'pull-requests'), 'the Pull requests add-on turned on');
    await reload();
    await shot('stuck-pulls-before');
    // what the watcher leaves for a person (stuckwake.run writes it; no watcher runs here)
    const folder = path.join(workspace, '.orch', 'addons', 'pull-requests');
    fs.mkdirSync(folder, { recursive: true });
    const rows = ['draft', 'not queued', 'taken out', 'conflict'].map((state, i) => ({
      ticket: made[i].id, key: made[i].key, pr: 'acme/shop#' + (31 + i), state, since: Date.now() / 1000 - 7200 + i }));
    fs.writeFileSync(path.join(folder, 'shown.json'),
      JSON.stringify({ schema: 'orch.pull-requests-shown/1', at: Date.now() / 1000, rows }));
    const id = 'pull-requests:stuck:waits';
    await until(s => (s.needs || []).some(n => n.id === id), 'the one row in the page state', 100);
    await reload();
    const row = page.locator(`[data-need-row="${id}"]`);
    await row.waitFor({ timeout: 15000 });
    must(await row.count() === 1, 'the stuck pull requests are not one row');
    const said = await row.innerText();
    must(/4 pull requests will not merge by themselves/.test(said), 'the row does not count them: ' + said);
    for (const t of made) must(said.split(t.key + ' ').length === 2, t.key + ' is not listed once: ' + said);
    await shot('stuck-pulls-after');
    await shot('stuck-pulls-row', row);
    await row.getByRole('button', { name: 'Not now' }).click();
    await reload();
    must(await row.count() === 0, 'Not now did not put the row off');
    await addonOff('pull-requests');  // off again for the next click-through
  },
};
