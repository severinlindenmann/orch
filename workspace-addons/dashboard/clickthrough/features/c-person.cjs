// "You" in the sidebar: type your name, change it, reload, it is still you. Nobody else can be added (ORCH-6954).
module.exports = {
  name: 'Sidebar: type and change your name',
  covers: ['person.set'],
  async run({ page, open, reload, act, must }) {
    await open('#home');
    const you = () => page.locator('[data-testid="person-switch"]');
    const call = async name => {
      await you().click();
      await page.locator('[data-testid="person-add"]').click();
      await page.locator('[data-testid="person-name"]').fill(name);
      await act('person.set', () => page.locator('[data-testid="person-add-save"]').click());
      await page.waitForFunction(n => (document.querySelector('[data-testid="person-switch"]')?.innerText || '').includes(n), name);
    };
    await call('Ben');
    await call('Anna');
    await reload();
    must(/Anna/.test(await you().innerText()), 'after a reload the sidebar does not say You: Anna');
    await you().click();
    const menu = await page.locator('.person-menu').innerText();
    must(/Change your name/.test(menu) && !/Ben|Add person/.test(menu), 'the menu offers another person: ' + menu);
  },
};
