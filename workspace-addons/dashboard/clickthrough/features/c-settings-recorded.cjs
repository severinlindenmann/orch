// ORCH-4795: Insights went into Usage. What orch records is set on Settings › This workspace, What helpers did, whether
// or not Usage is on: a choice is saved and stays after a reload, and one ticket's details are deleted after one look
// at what goes (the ticket stays). A workspace that had only Insights gets one row on Home: Turn on Usage opens the
// window that says what it does, and Not now puts the row away for good. An old Insights link leads to Usage's place in
// Settings while Usage is off.
const fs = require('node:fs');
const path = require('node:path');
module.exports = {
  name: 'What helpers did: keep, share, delete one ticket\'s details; the Home row about Insights',
  covers: ['record.delete', 'addon.dismiss'],
  async run({ page, ids, open, reload, act, must, workspace }) {
    const k = key => page.locator(`[data-key="${key}"]`);
    await open('#settings/general');
    const keep = k('set-pick-insights.keep_days');
    await keep.waitFor();
    const was = await keep.inputValue();
    await act('setting.set', () => keep.selectOption('30'));
    await reload();
    must((await keep.inputValue()) === '30', 'Keep the details did not stay at 30 days after a reload');
    await act('setting.set', () => keep.selectOption(was));
    must(await k('set-switch-insights.share_names').isVisible(), 'Share names too is missing');

    await k('recorded-ticket').selectOption(ids.lunch);
    await k('recorded-delete').click();
    const ask = page.locator('dialog[open]');
    must(/The ticket and the counts stay/.test(await ask.innerText()), 'the question does not say what stays');
    await act('record.delete', () => ask.getByRole('button', { name: 'Delete details' }).click());
    await open('#ticket/' + ids.lunch);
    must(await page.locator('h1').first().isVisible(), 'the ticket went with its details');

    // what `orch update` leaves in a workspace that had only Insights (orch/addonmoved.py)
    const note = path.join(workspace, '.orch', 'addons', 'insights', 'moved.json');
    fs.mkdirSync(path.dirname(note), { recursive: true });
    fs.writeFileSync(note, JSON.stringify({ to: 'usage', since: '2026-12-22T08:00:00Z' }));
    await open('#home');
    const row = page.locator('[data-need-row="core:moved:insights"]');
    // an update restarts the page server; here a settings file change makes it read again
    for (let i = 0; i < 20 && !(await row.count()); i++) {
      const now = new Date(); fs.utimesSync(path.join(workspace, '.orch', 'config.toml'), now, now);
      await page.waitForTimeout(500);
      await reload();
    }
    must(/Insights is now part of Usage/.test(await row.innerText()), 'Home does not say where Insights went');
    await row.getByRole('button', { name: 'Turn on Usage' }).click();
    must(/Usage/.test(await k('addon-job-consent').innerText()), 'Turn on Usage does not say what it does');
    await page.keyboard.press('Escape');
    await page.locator('dialog[open]').waitFor({ state: 'detached' }).catch(() => {});
    await act('addon.dismiss', () => row.getByRole('button', { name: 'Not now' }).click());
    await reload();
    must(!(await row.count()), 'the row came back after Not now');

    await open('#addon/insights');
    must(/Usage/.test(await page.locator('main').innerText()), 'an old Insights link does not lead to Usage');
  },
};
