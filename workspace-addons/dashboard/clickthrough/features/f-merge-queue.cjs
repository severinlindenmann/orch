// ORCH-5019: the Merge queue card on the Pull requests add-on's Settings page: one click each for how many pull
// requests go in one group and how a group is checked, saved in .orch/config.toml and still there after a reload.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Settings: the merge queue card saves group size and check',
  covers: ['addon.act'],
  async run({ page, act, open, reload, must, workspace, addonOn, addonOff, until }) {
    const config = () => fs.readFileSync(path.join(workspace, '.orch', 'config.toml'), 'utf8');
    const size = page.locator('[data-key="queue-size"]');
    const local = page.getByRole('button', { name: 'On this computer' });
    await open('#home');
    try {
      addonOn('pull-requests');
      await until(s => s.settings?.merge_queue_choices, 'the merge queue settings');
      await open('#settings/addons/pull-requests');
      await local.waitFor({ timeout: 30000 });
      await act('addon.act', () => size.selectOption('8'));
      await act('addon.act', () => local.click());
      must(/max_group = 8/.test(config()) && /group_check = "local"/.test(config()), 'the clicks were not saved: ' + config());
      await until(s => s.settings?.merge_queue_choices?.group_check === 'local', 'the saved check in the state');
      await reload();
      await local.waitFor({ timeout: 30000 });
      must((await size.inputValue()) === '8', 'the size is not 8 after a reload');
      must((await local.getAttribute('aria-pressed')) === 'true', 'the check is not marked after a reload');
    } finally {
      await addonOff('pull-requests');
    }
  },
};
