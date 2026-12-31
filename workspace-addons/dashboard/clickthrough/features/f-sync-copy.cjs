// The encrypted copy in Backup settings against the real server (ORCH-5201): turn Backup on, choose a typed folder,
// Turn on, the recovery code shows once, "I wrote it down", the first copy is made and shown as the last good copy;
// a reload keeps it; Show code gives the same code; Turn off leaves the copy in its folder. Then Backup is off again.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Encrypted copy: choose a folder, write down the code, see the last good copy, turn it off',
  covers: ['addon.set'],
  async run({ page, open, reload, act, must, orchAsPerson, addonOff, home, workspace, shot }) {
    const folder = path.join(home, 'my-copies');
    fs.mkdirSync(folder, { recursive: true });
    const held = path.join(workspace, '.orch', 'chat', 'Preise.xlsx');
    const key = k => page.locator(`[data-key="${k}"]`);
    await open('#settings/addons');
    await page.getByRole('switch', { name: 'Backup on or off' }).click();
    await act('addon.set', () => page.locator('dialog[open]').getByRole('button', { name: 'Turn on' }).click());
    try {
      await open('#settings/addons/sync');
      await act('addon.act', () => key('copy-choose').click());
      await key('copy-place-other').waitFor();
      must(await key('copy-turn-on').isDisabled(), 'Turn on works before a folder is picked');
      await key('copy-place-other-row').click();
      await key('copy-path').fill(path.join(home, 'not-there'));
      await act('addon.act', () => key('copy-turn-on').click(), { refused: true });
      await key('copy-error').filter({ hasText: 'does not exist' }).waitFor();
      await key('copy-path').fill(folder);
      await act('addon.act', () => key('copy-turn-on').click());
      const code = (await key('copy-code-value').textContent()).trim();
      must(/^([A-Z2-7]{4}-){7}[A-Z2-7]{4}$/.test(code), 'the recovery code has not its shape');
      await page.locator('dialog[open]').getByRole('button', { name: 'Later' }).click();
      await key('copy-unwritten').getByRole('button', { name: 'Show code' }).click();
      must((await key('copy-code-value').textContent()).trim() === code, 'Show code gave another code');
      await act('addon.act', () => key('copy-written').click());
      await key('copy-unwritten').waitFor({ state: 'detached' });
      await key('copy-status').filter({ hasText: 'Copied today' }).waitFor({ timeout: 90000 });
      must(fs.readdirSync(folder).some(n => n.startsWith('orch-copy-')), 'no copy in the chosen folder');
      await reload();
      await key('copy-last').filter({ hasText: 'Last good copy' }).waitFor();
      await shot('off-with-copy', key('sync-where-says-off'), [[1280, 900], [390, 844]]);
      must(await key('sync-where-says-off').textContent() === 'Only the encrypted copy is kept.', 'Off says no copy is kept while the encrypted copy is on');
      // ORCH-6912: how to get it back on a new computer, with the whole line to copy
      const back = key('copy-back');
      must((await key('copy-back-line').textContent()).endsWith('orch sync copy restore ' + fs.realpathSync(folder)), 'the line does not name the folder');
      await back.getByRole('button').click();
      await page.getByText('Copied', { exact: true }).first().waitFor();
      await shot('get-it-back', back, [[1280, 900], [1920, 1000], [390, 844]]);
      await key('copy-code-show').click();
      await key('copy-code-value').waitFor();
      await page.locator('dialog[open]').getByRole('button', { name: 'Done' }).click();
      await page.locator('dialog[open]').waitFor({ state: 'detached' });
      must(!(await page.content()).includes(code), 'the code stayed in the page');
      // ORCH-6783: a file that cannot be read waits for the next copy, and the card names it
      fs.mkdirSync(path.dirname(held), { recursive: true });
      fs.writeFileSync(held, 'x', { mode: 0 });
      await act('addon.act', () => key('copy-last').getByRole('button', { name: 'Copy now' }).click());
      await key('copy-last').filter({ hasText: 'Not copied this time: 1 file' }).filter({ hasText: 'Preise.xlsx' }).waitFor({ timeout: 90000 });
      await shot('held-file', key('copy-last'));
      await act('addon.act', () => key('copy-turn-off').click());
      await key('copy-choose').waitFor();
      must(fs.readdirSync(folder).some(n => n.startsWith('orch-copy-')), 'turning off took the copy away');
    } finally {
      fs.rmSync(held, { force: true });
      for (const a of [['sync', 'copy', 'off'], ['sync', 'stop']]) {
        try { orchAsPerson(...a); } catch (_) { /* already off */ }
      }
      await addonOff('sync');
    }
  },
};
