// An app's own variables from the dashboard (ORCH-2590), with the stand-in sharing server: in the app's Settings the
// person adds a password (typed into a hidden field), sees its name and never its value, also not after a reload;
// replaces it under the same name; removes it (confirms) and sees it gone after a reload. Nothing leaves this computer.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Publish: an app\'s passwords and keys, added, replaced and removed in its settings',
  covers: ['app.env.set', 'app.env.unset'],
  async run({ page, open, reload, act, must, text, orch, standins, home, workspace, until, viewHas, addonOff }) {
    const p = standins.publish;
    orch('addon', 'add', 'publish', '--yes');
    orch('publish', 'connect', p.url, '--workspace', p.workspace, '--token', p.token);
    // In the workspace: the test home is under ~/.orch-test, a hidden folder, and publish refuses those.
    const folder = path.join(workspace, 'key-poll');
    orch('publish', 'new', 'static', folder);
    orch('publish', 'app', folder);
    await open('#home');
    await until(s => (s.addons || []).some(a => a.name === 'publish'), 'Publish turned on and connected');
    await viewHas('publish', 'key-poll');  // not the view kept from the click-through before
    await open('#addon/publish');
    // Settings is in the row's "…" menu (ORCH-3484): open the menu, then its Settings
    const more = () => page.getByRole('button', { name: 'More for key-poll', exact: true }).first();
    const settings = () => page.locator('dialog.row-menu[open] [data-native="app-settings"][data-app-name="key-poll"]');
    const win = page.locator('dialog.app-settings[open]').last();
    const openSettings = async () => {
      await win.waitFor({ state: 'hidden', timeout: 15000 }).catch(() => {});
      await more().waitFor({ timeout: 30000 });
      for (let i = 0; i < 4 && !(await win.count()); i++) {
        await more().click();
        await settings().click({ timeout: 5000 }).catch(() => {});
        await win.waitFor({ timeout: 5000 }).catch(() => {});
      }
      must(await win.count(), 'Settings opens no window');
    };
    const SECRET = 'sk-clickthrough-' + 'Zq8VALUE';
    const shows = async () => (await win.innerText()) + (await page.content());

    await openSettings();
    await win.getByText('No variables yet.').waitFor({ timeout: 15000 });
    await win.locator('[data-key="app-var-name"]').fill('MAIL_PASSWORD');
    const value = win.locator('[data-key="app-var-value"]');
    must((await value.getAttribute('type')) === 'password', 'the value field shows what is typed');
    await value.fill(SECRET);
    await act('app.env.set', () => win.getByRole('button', { name: 'Add', exact: true }).click());
    await win.locator('[data-var="MAIL_PASSWORD"]').waitFor({ timeout: 15000 });
    must((await value.inputValue()) === '', 'the value stays in its field after Save');
    must(!(await shows()).includes(SECRET), 'the saved value is on the page');

    await reload();
    await openSettings();
    await win.locator('[data-var="MAIL_PASSWORD"]').waitFor({ timeout: 15000 });
    must(!(await shows()).includes(SECRET), 'the saved value is on the page after a reload');

    // Replace: the name goes into the field, a new value is typed, the button says Replace
    await win.getByRole('button', { name: 'Replace MAIL_PASSWORD' }).click();
    must((await win.locator('[data-key="app-var-name"]').inputValue()) === 'MAIL_PASSWORD', 'Replace does not fill the name');
    await value.fill(SECRET + '-2');
    await act('app.env.set', () => win.getByRole('button', { name: 'Replace', exact: true }).click());
    await page.getByText('Saved MAIL_PASSWORD.').first().waitFor({ timeout: 15000 });
    must((await win.locator('[data-var]').count()) === 1, 'Replace made a second variable');

    await win.getByRole('button', { name: 'Remove MAIL_PASSWORD' }).click();
    await act('app.env.unset', () => page.locator('dialog[open]').getByRole('button', { name: 'Remove', exact: true }).click());
    await page.getByText('Removed MAIL_PASSWORD.').first().waitFor({ timeout: 15000 });
    await reload();
    await openSettings();
    await win.getByText('No variables yet.').waitFor({ timeout: 15000 });
    must(!(await text()).includes('MAIL_PASSWORD'), 'the variable is still listed after Remove and a reload');

    await win.getByRole('button', { name: 'Cancel' }).click();
    await win.waitFor({ state: 'hidden', timeout: 15000 }).catch(() => {});
    orch('publish', 'delete', 'key-poll');
    fs.rmSync(folder, { recursive: true, force: true });   // the workspace as it was
    await addonOff('publish');   // off again, as the next click-through expects
  },
};
