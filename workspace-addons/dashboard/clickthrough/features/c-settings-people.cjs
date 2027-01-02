// Settings > People (ORCH-1161, ORCH-6954): a workspace has one person, its owner. Nobody can be added here, and the
// page says who adds people (the relay's admin). Its menu in the sidebar changes the one name.
module.exports = {
  name: 'Settings People: only the owner, nobody to add',
  covers: ['page:settings/people'],
  async run({ page, open, must, shot }) {
    const box = () => page.locator('#settings-panel-people');
    await open('#settings');
    await page.locator('[data-key="settings-tab-people"]').click();  // its own page (owner, 21 Nov), a tab (ORCH-4149 q4)
    must(page.url().endsWith('#settings/people'), 'the People page has no address of its own');
    await open('#settings/people');
    await box().locator('[data-key="settings-people-owner"]').waitFor({ timeout: 15000 });
    const text = await box().innerText();
    must(text.includes('Owner') && text.includes('Only you work here.'), 'People does not say that only the owner works here: ' + text.slice(0, 300));
    must(await box().getByRole('button', { name: /^(Turn on|Add person|Remove|Rename)/ }).count() === 0, 'People still offers to add or change people');
    await shot('people-owner');
  },
};
