// Settings > People and Working copies (layout M, ORCH-4149): a person turns "Tell teammates about orch" on and off, picks how helpers get their own
// copies (when, how many, what runs in a new copy), cleans up copies, and each choice is still there after a reload.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Settings: share with the team and separate copies',
  covers: ['page:settings/people', 'page:settings/copies', 'share.set', 'copies.set', 'copies.clean'],
  async run({ page, open, reload, act, must, git, workspace, until }) {
    await open('#settings/people');
    const share = () => page.locator('[data-key="settings-switch-share"]');
    must((await share().getAttribute('aria-checked')) === 'false', 'sharing should start off');
    await share().click();
    await act('share.set', () => page.locator('[data-key="settings-review-ok"]').click());
    await reload();
    must((await share().getAttribute('aria-checked')) === 'true', 'sharing is not on after a reload');
    await share().click();
    await act('share.set', () => page.locator('[data-key="settings-review-ok"]').click());
    await reload();
    must((await share().getAttribute('aria-checked')) === 'false', 'sharing is not off after a reload');

    // the choices show only in a folder with saved earlier versions (ORCH-4899): make it a git project with a commit.
    // The server looks again after at most 60 s.
    if (!fs.existsSync(path.join(workspace, '.git'))) git(workspace, 'init', '-q');
    let hasCommit = true;
    try { git(workspace, 'rev-parse', '--verify', '-q', 'HEAD'); } catch (_) { hasCommit = false; }
    if (!hasCommit) {
      fs.writeFileSync(path.join(workspace, 'menu.txt'), 'Soup\n');
      git(workspace, 'add', 'menu.txt');
      git(workspace, 'commit', '-q', '-m', 'Start');
    }
    await open('#settings/copies');
    await until(s => s.settings?.copies_possible === true, 'a folder where copies are possible', 90);
    await reload();
    await act('copies.set', () => page.locator('[data-key="settings-copies-always"]').click());
    await act('copies.set', () => page.locator('[data-key="settings-copies-max"]').selectOption('5'));
    await page.locator('[data-key="settings-copy-setup-edit"]').click();
    await page.locator('[data-key="settings-copy-setup"]').fill('true');
    await act('copies.set', () => page.locator('[data-key="settings-copy-setup-save"]').click());
    await reload();
    must((await page.locator('[data-key="settings-copies-always"]').getAttribute('aria-checked')) === 'true', 'the copies mode is not kept');
    must((await page.locator('[data-key="settings-copies-max"]').inputValue()) === '5', 'the copies number is not kept');
    must((await page.locator('.copies-setup-view').innerText()).includes('true'), 'the command for a new copy is not kept');

    await page.locator('[data-key="settings-copies-clean"]').click();
    await act('copies.clean', () => page.locator('[data-key="settings-review-ok"]').click());
    await reload();
    must((await page.locator('[data-key="settings-copies-disk"]').innerText()).includes('Copies on this computer'), 'the copies card is gone');
  },
};
