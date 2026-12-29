// ORCH-6688: a setting another computer changed waits on Home. Its line says what changes (ticket, setting, old and
// new value), and Allow counts only for exactly that: when it changed meanwhile nothing is written and the page shows
// the new line, which can then be allowed.
const fs = require('node:fs');
const path = require('node:path');
const SIZES = [[1280, 800], [768, 1024], [390, 844]];

module.exports = {
  name: 'Home: Allow of a change from another computer counts only for the value it shows',
  covers: ['page:home', 'addon.act'],
  async run({ page, open, act, must, orch, orchAsPerson, addonOff, workspace, shot }) {
    const id = JSON.parse(orch('ticket', 'new', 'Plan the autumn newsletter', '--json')).id;
    const file = path.join(workspace, '.orch', 'tickets', id + '.json');
    const saved = () => (JSON.parse(fs.readFileSync(file, 'utf8')).ext || {})['pull-requests']?.merge_when_green;
    // what sync keeps when the other computer's copy sets a value of an add-on (approval.filter_ticket)
    const waits = path.join(workspace, '.orch', 'run', 'sync', 'held');
    const arrives = value => {
      fs.mkdirSync(waits, { recursive: true });
      fs.writeFileSync(path.join(waits, id + '-demo.json'),
        JSON.stringify({ ticket: id, addon: 'pull-requests', value, hash: 'demo', since: new Date().toISOString() }));
    };
    orchAsPerson('addon', 'add', 'sync', '--project-only');
    try {
      await open('#home');
      arrives({ merge_when_green: 'off' });
      await page.evaluate(() => fetch('/api/state?fresh=1', { cache: 'no-store' }));
      await open('#home');
      const row = page.locator('[data-need-row="sync:held:' + id + '"]');
      const notes = page.locator('[data-key="needs-notes"]').getByRole('button', { name: 'Show' });
      await row.or(notes).first().waitFor({ timeout: 30000 });
      if (!(await row.count())) await notes.click();
      await row.getByText('another computer changed').waitFor({ timeout: 20000 });
      const said = async () => (await row.locator('p').first().innerText()).trim();
      must(/^Plan the autumn newsletter \(.+\): another computer changed .+: Merge when green from not set to “Off”\. Allow\?$/.test(await said()),
        'the line does not say what changes: ' + await said());
      // the other computer sends a newer value while the page still shows the older one
      arrives({ merge_when_green: 'on' });
      await act('addon.act', () => row.getByRole('button', { name: 'Allow' }).click(), { refused: true });
      await page.getByText('Look at it and choose again').first().waitFor({ timeout: 10000 });
      must(saved() === undefined, 'a click on the older value wrote ' + saved());
      await row.getByText('to “On”').waitFor({ timeout: 20000 });
      await shot('changed', row, SIZES);
      await act('addon.act', () => row.getByRole('button', { name: 'Allow' }).click());
      await row.waitFor({ state: 'detached', timeout: 20000 });
      must(saved() === 'on', 'Allow of the shown value did not write it');
      // the widest line: three settings with values, one that is not shown, the rest by name
      arrives({ merge_when_green: 'off', pr: '#418', checks: 'Passed', merge: 'Ready to merge', failed: ['a'], other: 1 });
      await page.evaluate(() => fetch('/api/state?fresh=1', { cache: 'no-store' }));
      await open('#home');
      await row.or(notes).first().waitFor({ timeout: 30000 });
      if (!(await row.count())) await notes.click();
      await row.getByText('also').waitFor({ timeout: 20000 });
      await shot('many', row, SIZES);
      await act('addon.act', () => row.getByRole('button', { name: 'Ignore' }).click());
      await row.waitFor({ state: 'detached', timeout: 20000 });
      must(saved() === 'on', 'Ignore changed the ticket');
    } finally {
      fs.rmSync(waits, { recursive: true, force: true });
      await addonOff('sync');
    }
  },
};
