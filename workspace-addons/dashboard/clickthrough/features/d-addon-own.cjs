// Settings > Add-ons > Made here (ORCH-4321, draft B of ORCH-3575): a helper made an add-on in the workspace folder
// (.orch/own-addons/printer, the e2e fixture a helper's run produced). The person sees "Ink watch is ready to turn
// on", presses Look at it, reads the card (made in this workspace, what it adds, what it may touch) and presses
// Turn on. After a reload the row is on and its Home card is there. It is turned off, uninstalled and its folder
// removed at the end (as the person) so the next click-through starts from the same place.
const fs = require('fs');
const path = require('path');

module.exports = {
  name: 'Add-ons: turn on one made in this workspace',
  covers: ['addon.link'],
  async run({ page, open, reload, act, must, orch, orchAsPerson, workspace, until }) {
    const fix = path.join(__dirname, '..', '..', '..', '..', 'e2e', 'fixtures', 'own-printer');
    const folder = path.join(workspace, '.orch', 'own-addons', 'printer');
    const printer = path.join(workspace, 'fake-printer');
    const key = k => page.locator(`[data-key="${k}"]`);
    try {
      orch('addon', 'new', 'printer', '--title', 'Ink watch');  // the helper's first step (the maker skill)
      for (const f of ['main.py', 'orch-addon.toml', path.join('skill', 'SKILL.md'), path.join('skill', 'AGENTS-block.md')]) {
        fs.copyFileSync(path.join(fix, f), path.join(folder, f));
      }
      fs.mkdirSync(printer, { recursive: true });
      fs.copyFileSync(path.join(fix, 'printer.json'), path.join(printer, 'printer.json'));
      await open('#settings');
      const banner = key('own-banner-printer');
      await banner.waitFor({ timeout: 30000 });
      must(/Ink watch is ready to turn on/.test(await banner.innerText()), 'no ready banner');
      await act('addon.link', () => key('own-banner-open-printer').click());
      await key('own-on-printer').waitFor({ timeout: 30000 });
      const words = await page.locator('#settings-row-body-printer').innerText();
      must(/Made in this workspace/.test(words) && /What it may touch/.test(words) && /fake-printer\/printer\.json/.test(words),
        'the card does not say where it was made and what it may touch:\n' + words.slice(0, 400));
      must(await key('own-open-printer').count() === 0, 'two Turn on buttons while the card is open');
      await act('addon.link', () => key('own-on-printer').click());
      await until(s => (s.addons || []).some(a => a.name === 'printer'), 'Ink watch on after Turn on');
      await reload();
      const row = key('settings-row-printer');
      await row.waitFor({ timeout: 20000 });
      must((await key('settings-switch-printer').getAttribute('aria-checked')) === 'true', 'the row is not on after a reload');
      must(await key('own-banner-printer').count() === 0, 'the ready banner stayed after Turn on');
      await open('#home');
      await page.locator('[data-addon-card="printer#0"]').waitFor({ timeout: 30000 });
    } finally {
      try { orchAsPerson('addon', 'remove', 'printer'); } catch { /* not on */ }
      try { orchAsPerson('addon', 'uninstall', 'printer'); } catch { /* not installed */ }
      fs.rmSync(folder, { recursive: true, force: true });
      fs.rmSync(printer, { recursive: true, force: true });
    }
  },
};
