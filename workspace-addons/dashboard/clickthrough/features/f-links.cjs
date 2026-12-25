// Publish with a stand-in sharing server (server.py, on 127.0.0.1): the person turns Publish on and
// connects it here, shares a 20 MB file for 30 days with a note from the Publish page, reloads and sees it in the list, extends it to
// 90 days, pins it (it stays in Pinned after a reload), finds it with the search, unpins it, then stops sharing it
// (confirms) and sees it gone after a reload. Extend and Stop sharing are in the row's "…" menu (ORCH-3484).
// Nothing leaves this computer.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Publish: share a file, extend, pin and find it, stop sharing',
  covers: ['link.upload', 'link.share', 'link.extend', 'link.stop', 'link.pin', 'link.unpin', 'link.unpreview', 'look.previews', 'look.shared', 'look.set', 'look.profile'],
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
    fs.writeFileSync(file, Buffer.alloc(20 * 1024 * 1024, 'Soup, bread, apple cake\n'));  // over the old 3 MB (ORCH-5077)
    let picked = false;
    for (let i = 0; i < 4 && !picked; i++) {
      if (!(await page.locator('dialog.share-dialog[open]').count())) {
        await page.getByRole('button', { name: 'Share a file' }).click();
        await dlg.waitFor({ timeout: 5000 }).catch(() => {});
      }
      picked = await dlg.locator('input[type=file]').setInputFiles(file, { timeout: 5000 }).then(() => true, () => false);
    }
    must(picked, 'Share a file opens no window that takes a file:\n' + (await text()).slice(0, 400));
    const keepIt = async (d, words) => { await d.getByRole('button', { name: /^Keep it/ }).click(); await d.getByRole('option', { name: words, exact: true }).click(); };
    const choices = d => d.locator('select[aria-label="Keep it"] option').allTextContents();
    must((await choices(dlg)).join() === 'For 7 days,For 30 days,For 90 days', 'Keep it offers ' + await choices(dlg));
    await keepIt(dlg, 'For 30 days');
    await dlg.getByLabel('Note').fill('Menu for the whole month');
    await act('link.share', () => dlg.getByRole('button', { name: 'Create link' }).click());
    // the window shows the new link once the list has it; when the list is slower than that the window closes and
    // says "Link created. Copy it from the list." Both are the page's answer; the reload below checks the list
    await dlg.getByText('Your link is ready').or(page.getByText('Link created. Copy it from the list.')).first()
      .waitFor({ timeout: 45000 });
    const list = () => JSON.parse(orch('publish', 'list', '--json')).files.find(f => f.name === 'lunch-menu.txt');
    const daysLeft = () => Math.round((new Date(list().expires_at) - Date.now()) / 86400000);
    must(list().size === 20 * 1024 * 1024 && daysLeft() === 30, 'orch publish list: ' + JSON.stringify({ ...list(), key: undefined }));
    if (await page.locator('dialog.share-dialog[open]').count()) await page.keyboard.press('Escape');
    await reload();
    await page.getByText('lunch-menu.txt').first().waitFor({ timeout: 30000 }).catch(() => {});
    must((await text()).includes('Menu for the whole month'), 'the note is not on the row');
    must((await text()).includes('lunch-menu.txt'), 'the shared file is not in the list after a reload:\n' + (await text()).slice(0, 600));

    const more = () => page.getByRole('button', { name: 'More for lunch-menu.txt', exact: true }).first();
    const menu = page.locator('dialog.row-menu[open]');
    await more().click();
    await menu.getByRole('button', { name: 'Extend' }).click();
    const ext = page.locator('dialog.share-dialog[open]').last();
    await ext.getByRole('button', { name: /^Keep it/ }).waitFor({ timeout: 10000 });
    must((await choices(ext)).join() === 'For 7 days from today,For 30 days from today,For 90 days from today', 'Extend offers ' + await choices(ext));
    await keepIt(ext, 'For 7 days from today');
    await ext.getByRole('button', { name: 'Extend', exact: true }).click();
    await ext.getByText('The link already lasts longer than that. Choose more days.').waitFor({ timeout: 10000 });
    await keepIt(ext, 'For 90 days from today');
    await act('link.extend', () => ext.getByRole('button', { name: 'Extend', exact: true }).click());
    await page.getByText('Link extended.').first().waitFor({ timeout: 10000 });
    must(daysLeft() === 90, 'after Extend the link ends in ' + daysLeft() + ' days');

    // chats show a preview by default (ORCH-4629): the menu takes it away, and it stays away after a reload
    await more().click();
    await act('link.unpreview', () => menu.getByRole('button', { name: 'Remove preview' }).click());
    await page.getByText(/^Preview removed\./).first().waitFor({ timeout: 10000 });
    await reload();
    await more().click();
    await menu.getByRole('button', { name: 'Stop sharing' }).waitFor({ timeout: 10000 });
    must(!(await menu.getByRole('button', { name: 'Remove preview' }).count()), 'the preview is still there after Remove preview and a reload');
    await page.keyboard.press('Escape');

    // Settings: the person turns previews off for the whole workspace, and on again
    await open('#settings/addons/publish');
    const sw = on => page.getByRole('switch', { name: 'Show a preview in chats', checked: on });
    await sw(true).waitFor({ timeout: 30000 });
    await act('look.previews', () => sw(true).click());
    await sw(false).waitFor({ timeout: 15000 });
    await reload();
    await sw(false).waitFor({ timeout: 30000 });
    await act('look.previews', () => sw(false).click());
    await sw(true).waitFor({ timeout: 15000 });
    const shared = on => page.getByRole('switch', { name: 'Show workspace name and icon on shared pages', checked: on });
    await act('look.shared', () => shared(true).click());
    await shared(false).waitFor({ timeout: 15000 });
    await act('look.shared', () => shared(false).click());
    await shared(true).waitFor({ timeout: 15000 });
    // the look a shared page shows: another icon, then a new description that waits for the owner
    await open('#settings/general');
    await page.getByTestId('look-change').click();
    await page.locator('[data-key=lk-color-amber]').click();
    await act('look.set', () => page.locator('[data-key=lk-save]').click());
    await page.locator('[data-key=lk-status]').waitFor({ timeout: 15000 });
    await page.locator('[data-key=pf-edit]').click();
    await page.locator('[data-key=pf-description]').fill('Shares the lunch menu');
    await act('look.profile', () => page.locator('[data-key=pf-save]').click());
    await page.getByText(/^Waiting for the Publish owner’s OK/).waitFor({ timeout: 30000 });
    await open('#addon/publish');
    await more().waitFor({ timeout: 30000 });

    // the pushpin keeps one name; aria-pressed says whether it is pinned
    const pinBtn = pressed => page.getByRole('button', { name: 'Pin lunch-menu.txt', exact: true, pressed }).first();
    await act('link.pin', () => pinBtn(false).click());
    await page.getByText(/^Pinned .+\. It stays on top\.$/).first().waitFor({ timeout: 10000 });
    await reload();
    await pinBtn(true).waitFor({ timeout: 30000 });
    must(await page.locator('.blk-menu', { hasText: 'Pinned' }).first().locator('.mrow-title', { hasText: 'lunch-menu.txt' }).count(),
      'the pinned file is not in Pinned after a reload:\n' + (await text()).slice(0, 600));
    await page.getByPlaceholder('Find by name, note or ticket').fill('lunch');
    await page.locator('.blk-menu', { hasText: 'Found' }).first().locator('.mrow-title', { hasText: 'lunch-menu.txt' }).waitFor({ timeout: 10000 });
    await page.getByPlaceholder('Find by name, note or ticket').fill('');
    await act('link.unpin', () => pinBtn(true).click());
    await page.getByText(/^Unpinned .+\.$/).first().waitFor({ timeout: 10000 });
    await pinBtn(false).waitFor({ timeout: 15000 });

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
