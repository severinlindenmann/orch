// Settings > Add-ons > Get more > Add from a link (ORCH-4320, draft B of ORCH-3575): a person pastes the git link
// of an outside add-on (a repo made from marketplace/template, a bare repo in the throw-away home), presses Read it,
// reads the card (not checked by orch, what it adds, what it may touch) and presses Add. After a reload the add-on's
// row is under "From your sources" and says where it comes from; Look for an update finds none. It is removed and
// uninstalled again at the end (as the person) so the next click-through starts from the same place.
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');

module.exports = {
  name: 'Add-ons: add one from a git link',
  covers: ['addon.link'],
  async run({ page, open, reload, act, must, git, orchAsPerson, home, until }) {
    const src = path.join(home, 'outside-printer');
    fs.rmSync(src, { recursive: true, force: true });
    fs.cpSync(path.join(__dirname, '..', '..', '..', '..', 'marketplace', 'template'), src, { recursive: true });
    git(src, 'init', '-q', '-b', 'main');
    git(src, 'add', '-A');
    git(src, 'commit', '-qm', 'template');
    const bare = path.join(home, 'outside-printer.git');
    fs.rmSync(bare, { recursive: true, force: true });
    git(src, 'clone', '-q', '--bare', src, bare);
    const link = pathToFileURL(bare).href;
    const key = k => page.locator(`[data-key="${k}"]`);
    try {
      await open('#settings');
      await key('link-open').click();
      await key('link-input').fill(link);
      await act('addon.link', () => key('link-read').click());
      const card = key('link-card-printer');
      await card.waitFor({ timeout: 120000 });
      const words = await card.innerText();
      must(/not checked by orch/.test(words) && /What it may touch/.test(words) && /lpstat/.test(words),
        'the card does not say it is not checked and what it may touch:\n' + words.slice(0, 400));
      await act('addon.link', () => key('link-add').click());
      await until(s => (s.addons || []).some(a => a.name === 'printer'), 'Printer on after Add');
      await reload();
      const row = key('settings-row-printer');
      await row.waitFor({ timeout: 20000 });
      must(/not checked by orch/.test(await row.innerText()), 'the row does not say where it comes from');
      const head = key('settings-row-open-printer');
      if ((await head.getAttribute('aria-expanded')) !== 'true') await head.click();
      await act('addon.link', () => key('link-look-printer').click());
      must(await key('link-update-printer').count() === 0, 'an update was offered with nothing new');
    } finally {
      try { orchAsPerson('addon', 'remove', 'printer'); } catch { /* not added */ }
      try { orchAsPerson('addon', 'uninstall', 'printer'); } catch { /* not installed */ }
      fs.rmSync(src, { recursive: true, force: true });
      fs.rmSync(bare, { recursive: true, force: true });
    }
  },
};
