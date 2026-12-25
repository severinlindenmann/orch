// ORCH-4729: Settings > Your helper shows the last setup check (`orch doctor workspace`): one row per part that is on,
// with a next step where something is to do. Parts that are off have no row and no word. To look at only.
const fs = require('node:fs'), path = require('node:path');

module.exports = {
  name: 'Settings Your helper: Setup check',
  covers: ['page:settings/agent'],
  async run({ page, open, reload, must, orchAsPerson, until, workspace }) {
    const k = key => page.locator(`[data-key="${key}"]`);
    // A click-through before this one on the same server may have left the relay or publish on (a-middle-width):
    // turn them off, so this one does not depend on who ran before it (ORCH-5879).
    const on = () => JSON.parse(fs.readFileSync(path.join(workspace, '.orch', 'addons.json'), 'utf8')).active || {};
    for (const name of ['relay', 'publish']) {
      let listed = false;
      try { listed = name in on(); } catch (e) { /* no add-on was ever turned on here */ }
      if (listed) orchAsPerson('addon', 'remove', name);
    }
    orchAsPerson('doctor', 'workspace');  // a person's check is kept for the page; a helper's is only printed
    await open('#settings/helper');
    for (let i = 0; i < 20 && !(await k('settings-setup-check').isVisible()); i++) {
      await page.waitForTimeout(500);
      await reload();
    }
    // the page's server may still hold the check of before: wait until it has one without those parts
    await until(s => s.settings?.setup_check?.rows.some(r => r.id === 'helper')
      && !s.settings.setup_check.rows.some(r => ['relay', 'publish', 'phones'].includes(r.id)), 'a setup check without relay and publish');
    await reload();
    const card = k('settings-setup-check');
    await card.waitFor({ timeout: 30000 });
    await k('settings-setup-first-run').waitFor();
    const text = await card.innerText();
    must(/Setup check/.test(text) && /Helper tool/.test(text), 'the card does not name the helper tool');
    must(!/relay|publish|phone/i.test(text), 'the card names a part that is off');
    must((await card.getByRole('button').count()) === 0, 'the card has a button: it is to look at only');
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    must(wide <= 0, 'the page scrolls sideways');
    if (process.env.SHOTS) await card.screenshot({ path: path.join(process.env.SHOTS, 'setup-check.png') });
  },
};
