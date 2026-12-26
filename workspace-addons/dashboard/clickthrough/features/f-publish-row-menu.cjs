// ORCH-5074: the Publish page stays open while its list changes, and every row's "…" still opens that row's own panel.
// Five files are shared from the command line; the person stops the second one, then a helper shares one more and the
// page refreshes by itself. After each change "…" on every row, and at phone width a tap on every row, opens a panel
// with that row's name, and its Copy link is for that row's file. Uses the stand-in sharing server (server.py).
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Publish: after a link is stopped or added, every row opens its own panel',
  covers: ['link.stop'],
  async run({ page, open, act, must, text, orch, standins, workspace, until, addonOff }) {
    const p = standins.publish, was = page.viewportSize(), ids = new Map();
    const share = name => {
      fs.writeFileSync(path.join(workspace, name), `This is ${name}\n`);
      orch('publish', 'file', name);
    };
    const rows = page.locator('.mrow');
    const row = name => rows.filter({ has: page.getByText(name, { exact: true }) });
    const menu = page.locator('dialog.row-menu[open]');
    // long lists are folded: open every fold, as a person does
    const unfold = async () => {
      const all = page.getByRole('button', { name: /^Show all \d+$/ });
      while (await all.count()) await all.first().click();
    };
    const close = async () => { await page.keyboard.press('Escape'); await menu.waitFor({ state: 'detached', timeout: 5000 }); };
    // every row, by its name on screen: the panel's heading and its Copy link are that row's
    const check = async (when, names) => {
      await unfold();
      const wrong = [];
      for (const [width, how] of [[1280, '"…"'], [390, 'a tap']]) {
        await page.setViewportSize({ width, height: 844 });
        for (const name of names) {
          const r = row(name);
          await r.waitFor({ timeout: 10000 });
          if (width === 390) await r.locator('.mrow-title').click();
          else await r.locator('.mrow-more').click();
          await menu.waitFor({ timeout: 5000 });
          const head = await menu.locator('.row-menu-h strong').textContent();
          const id = await menu.getByRole('button', { name: 'Copy link', exact: true }).getAttribute('data-link-id');
          if (!ids.has(name)) ids.set(name, id);   // the first check, on a list that has not changed yet
          if (head !== name || id !== ids.get(name)) wrong.push(`${how} on "${name}" opens "${head}" (${id})`);
          await close();
        }
      }
      await page.setViewportSize(was);
      must(!wrong.length, `${when}:\n${wrong.join('\n')}`);
      must(new Set(names.map(n => ids.get(n))).size === names.length, `${when}: two rows have one link`);
    };

    orch('addon', 'add', 'publish', '--yes');
    orch('publish', 'connect', p.url, '--workspace', p.workspace, '--token', p.token);
    const files = ['row-one.txt', 'row-two.txt', 'row-three.txt', 'row-four.txt', 'row-five.txt'];
    files.forEach(share);
    try {
      await open('#home');
      await until(s => (s.addons || []).some(a => a.name === 'publish'), 'Publish turned on and connected');
      await open('#addon/publish');
      await page.locator('.blk-menu').first().waitFor({ timeout: 30000 });
      await unfold();
      await row('row-one.txt').waitFor({ timeout: 30000 })
        .catch(async () => { throw new Error('the shared files are not in the list:\n' + (await text()).slice(0, 600)); });
      await check('before any change', files);

      // the person stops the second link of the list
      const second = (await rows.locator('.mrow-title').allTextContents()).filter(n => files.includes(n))[1];
      await row(second).locator('.mrow-more').click();
      await menu.getByRole('button', { name: 'Stop sharing' }).click();
      await act('link.stop', () => page.locator('dialog[open]:not(.row-menu)').getByRole('button', { name: 'Stop sharing' }).click());
      await row(second).waitFor({ state: 'detached', timeout: 30000 });
      const left = files.filter(n => n !== second);
      await check(`after Stop sharing on ${second}`, left);

      // a helper shares one more; nobody touches the page, it refreshes by itself (every 15 seconds)
      share('row-six.txt');
      await row('row-six.txt').waitFor({ timeout: 45000 });
      await check('after a new link from the command line', [...left, 'row-six.txt']);
    } finally {
      await page.setViewportSize(was);
    }
    await addonOff('publish');   // off again, as the next click-through expects
  },
};
