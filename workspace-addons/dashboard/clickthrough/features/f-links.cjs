// Publish with a stand-in sharing server (server.py, on 127.0.0.1): the person turns Publish on and
// connects it here, shares a small file from the Publish page, reloads and sees it in the list, extends it by a
// week, pins it (it stays in Pinned after a reload), finds it with the search, unpins it, then stops sharing it
// (confirms) and sees it gone after a reload. Extend and Stop sharing are in the row's "…" menu (ORCH-3484).
// Nothing leaves this computer.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Publish: share a file, extend, pin and find it, stop sharing',
  covers: ['link.share', 'link.extend', 'link.stop', 'link.pin', 'link.unpin'],
  async run({ page, open, reload, act, must, text, orch, standins, home, until, addonOff }) {
    const p = standins.publish;
    orch('addon', 'add', 'publish', '--yes');
    orch('publish', 'connect', p.url, '--workspace', p.workspace, '--token', p.token);
    await open('#home');
    await until(s => (s.addons || []).some(a => a.name === 'publish'), 'Publish turned on and connected');
    await open('#addon/publish');
    await page.getByRole('button', { name: 'Share a file' }).waitFor({ timeout: 30000 })
      .catch(async () => { throw new Error('no Share a file button:\n' + (await text()).slice(0, 400)); });
    // the page draws its list again once the links are loaded, and a click that lands during that redraw is lost
    // (no window) or a window opens late and twice: press Share a file until a window takes the file (#1756), and
    // use the newest window (the top one)
    const dlg = page.locator('dialog.share-dialog[open]').last();
    const file = path.join(home, 'lunch-menu.txt');
    fs.writeFileSync(file, 'Soup, bread, apple cake\n');
    let picked = false;
    for (let i = 0; i < 4 && !picked; i++) {
      if (!(await page.locator('dialog.share-dialog[open]').count())) {
        await page.getByRole('button', { name: 'Share a file' }).click();
        await dlg.waitFor({ timeout: 5000 }).catch(() => {});
      }
      picked = await dlg.locator('input[type=file]').setInputFiles(file, { timeout: 5000 }).then(() => true, () => false);
    }
    must(picked, 'Share a file opens no window that takes a file:\n' + (await text()).slice(0, 400));
    await act('link.share', () => dlg.getByRole('button', { name: 'Create link' }).click());
    // the window shows the new link once the list has it; when the list is slower than that the window closes and
    // says "Link created. Copy it from the list." Both are the page's answer; the reload below checks the list
    await dlg.getByText('Your link is ready').or(page.getByText('Link created. Copy it from the list.')).first()
      .waitFor({ timeout: 45000 });
    if (await page.locator('dialog.share-dialog[open]').count()) await page.keyboard.press('Escape');
    await reload();
    await page.getByText('lunch-menu.txt').first().waitFor({ timeout: 30000 }).catch(() => {});
    must((await text()).includes('lunch-menu.txt'), 'the shared file is not in the list after a reload:\n' + (await text()).slice(0, 600));

    const more = () => page.getByRole('button', { name: 'More for lunch-menu.txt', exact: true }).first();
    const menu = page.locator('dialog.row-menu[open]');
    await more().click();
    await act('link.extend', () => menu.getByRole('button', { name: 'Extend' }).click());
    await page.getByText('Link extended.').first().waitFor({ timeout: 10000 });

    await act('link.pin', () => page.getByRole('button', { name: 'Pin lunch-menu.txt', exact: true }).first().click());
    await page.getByText('Pinned. It stays on top.').first().waitFor({ timeout: 10000 });
    await reload();
    await page.getByRole('button', { name: 'Unpin lunch-menu.txt', exact: true }).first().waitFor({ timeout: 30000 });
    must(await page.locator('.blk-menu', { hasText: 'Pinned' }).first().locator('.mrow-title', { hasText: 'lunch-menu.txt' }).count(),
      'the pinned file is not in Pinned after a reload:\n' + (await text()).slice(0, 600));
    await page.getByPlaceholder('Find by name, note or ticket').fill('lunch');
    await page.locator('.blk-menu', { hasText: 'Found' }).first().locator('.mrow-title', { hasText: 'lunch-menu.txt' }).waitFor({ timeout: 10000 });
    await page.getByPlaceholder('Find by name, note or ticket').fill('');
    await act('link.unpin', () => page.getByRole('button', { name: 'Unpin lunch-menu.txt', exact: true }).first().click());
    await page.getByText('Unpinned.').first().waitFor({ timeout: 10000 });
    await page.getByRole('button', { name: 'Pin lunch-menu.txt', exact: true }).first().waitFor({ timeout: 15000 });

    await more().click();
    await menu.getByRole('button', { name: 'Stop sharing' }).click();
    // the menu fades out (the kit's close) while the confirm window opens: press the confirm window's button
    await act('link.stop', () => page.locator('dialog[open]:not(.row-menu)').getByRole('button', { name: 'Stop sharing' }).click());
    await reload();
    await page.getByRole('button', { name: 'Share a file' }).waitFor({ timeout: 30000 });
    must(!(await text()).includes('lunch-menu.txt'), 'the file is still shared after Stop sharing and a reload');
    await addonOff('publish');   // off again, as the next click-through expects
  },
};
