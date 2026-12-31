// Publish apps (ORCH-2465), with the stand-in sharing server: an app published here shows on the Publish page with
// its state and who can open it. In its Settings the person opens it up (no private link), saves, and sees that
// after a reload; turns the link back on, makes a new private link (confirms), restarts it, stops it, and deletes
// it (confirms) and sees it gone after a reload. Nothing leaves this computer.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Publish: an app on the page, its settings, restart, stop, delete',
  covers: ['app.set', 'app.restart', 'app.stop', 'app.delete', 'app.pin', 'app.unpin'],
  async run({ page, open, reload, act, must, text, orch, standins, home, workspace, until, viewHas, addonOff }) {
    const p = standins.publish;
    orch('addon', 'add', 'publish', '--yes');
    orch('publish', 'connect', p.url, '--workspace', p.workspace, '--token', p.token);
    // In the workspace: the test home is under ~/.orch-test, a hidden folder, and publish refuses those.
    const folder = path.join(workspace, 'lunch-poll');
    orch('publish', 'new', 'static', folder);
    orch('publish', 'app', folder);
    await open('#home');
    await until(s => (s.addons || []).some(a => a.name === 'publish'), 'Publish turned on and connected');
    await viewHas('publish', 'lunch-poll');  // not the view kept from the click-through before
    await open('#addon/publish');
    // Settings is in the row's "…" menu (ORCH-3484): open the menu, then its Settings
    const more = () => page.getByRole('button', { name: 'More for lunch-poll', exact: true }).first();
    const settings = () => page.locator('dialog.row-menu[open] [data-native="app-settings"][data-app-name="lunch-poll"]');
    await more().waitFor({ timeout: 30000 })
      .catch(async () => { throw new Error('no app row with Settings:\n' + (await text()).slice(0, 600)); });
    must((await text()).includes('Anyone with the link'), 'the app row does not say who can open it');
    const win = page.locator('dialog.app-settings[open]').last();
    // pin the app: the pushpin on its row; after a reload it stands in Pinned with the pin pressed, then unpin it
    const pinBtn = () => page.locator('.mrow-pin[data-app-name="lunch-poll"]').first();
    await act('app.pin', () => pinBtn().click());
    await page.getByText(/^Pinned .+\. It stays on top\.$/).first().waitFor({ timeout: 10000 });
    await reload();
    await page.locator('.mrow-pin[data-app-name="lunch-poll"][aria-pressed="true"]').waitFor({ timeout: 30000 });
    must(await page.locator('.blk-menu', { hasText: 'Pinned' }).first().locator('.mrow-title', { hasText: 'lunch-poll' }).count(),
      'the pinned app is not in Pinned after a reload');
    await act('app.unpin', () => pinBtn().click());
    await page.getByText(/^Unpinned .+\.$/).first().waitFor({ timeout: 10000 });
    await page.locator('.mrow-pin[data-app-name="lunch-poll"][aria-pressed="false"]').waitFor({ timeout: 15000 });
    const openSettings = async () => {
      // the last window closes after its change is shown: wait for it, then press until the new one is there
      // (the list may be drawn again once the links load)
      await win.waitFor({ state: 'hidden', timeout: 15000 }).catch(() => {});
      for (let i = 0; i < 4 && !(await win.count()); i++) {
        await more().click();
        await settings().click({ timeout: 5000 }).catch(() => {});
        await win.waitFor({ timeout: 5000 }).catch(() => {});
      }
      must(await win.count(), 'Settings opens no window');
    };

    await openSettings();
    await win.locator('select[data-key="app-auth"]').selectOption('0');
    await act('app.set', () => win.getByRole('button', { name: 'Save changes' }).click());
    await reload();
    await more().waitFor({ timeout: 30000 });
    await page.getByText('Anyone', { exact: true }).first().waitFor({ timeout: 15000 }).catch(() => {});
    must((await text()).includes('Anyone') && !(await text()).includes('Anyone with the link'),
      'the app still needs its private link after Save and a reload:\n' + (await text()).slice(0, 600));

    await openSettings();
    await win.locator('select[data-key="app-auth"]').selectOption('1');
    await act('app.set', () => win.getByRole('button', { name: 'Save changes' }).click());
    await reload();
    await more().waitFor({ timeout: 30000 });
    await openSettings();
    await win.getByRole('button', { name: 'New private link' }).click();
    await act('app.set', () => page.locator('dialog[open]').getByRole('button', { name: 'Make new link' }).click());
    // one message at a time: "The new link is copied." may take the place of "New link made." before it is seen
    await page.getByText(/New link made\.|The new link is copied\./).first().waitFor({ timeout: 10000 });

    await openSettings();
    await act('app.restart', () => win.getByRole('button', { name: 'Restart', exact: true }).click());
    await page.getByText('lunch-poll restarted.').first().waitFor({ timeout: 10000 });
    await openSettings();
    await act('app.stop', () => win.getByRole('button', { name: 'Stop', exact: true }).click());
    // the message is said in the Settings window and stays when that window closes (ORCH-2679: it used to leave with
    // the window, so on a quick page it was gone before it was seen)
    await page.getByText('lunch-poll stopped.').first().waitFor({ timeout: 10000 });
    await reload();
    await more().waitFor({ timeout: 30000 });
    must((await text()).includes('Stopped'), 'the app is not shown as stopped after a reload');

    await openSettings();
    await win.getByRole('button', { name: 'Delete', exact: true }).click();
    await act('app.delete', () => page.locator('dialog[open]').getByRole('button', { name: 'Delete app' }).click());
    await reload();
    await page.getByRole('button', { name: 'Share a file' }).waitFor({ timeout: 30000 });
    must(!(await more().count()), 'the app is still listed after Delete and a reload');
    fs.rmSync(folder, { recursive: true, force: true });   // the workspace as it was
    await addonOff('publish');   // off again, as the next click-through expects
  },
};
