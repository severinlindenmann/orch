// ORCH-5516. // Settings with the keyboard: a switch or a choice pressed with Space keeps the keyboard after it saved, so the next
// Tab goes on from there and not from the top of the page. Going on with Tab while it saves is left alone.
module.exports = {
  name: 'Settings by keyboard: a pressed switch or choice keeps the focus after it saved',
  covers: ['page:settings/notify', 'page:settings/rules', 'page:settings/problems'],
  async run({ page, open, must, shot }) {
    const problems = [], key = () => page.evaluate(() => document.activeElement?.dataset?.key || document.activeElement?.tagName);
    const how = el => el.evaluate(e => e.getAttribute('aria-checked') || e.getAttribute('aria-pressed'));
    const press = async (hash, name, sel) => {
      await open(hash);
      await page.locator(sel).first().waitFor({ timeout: 30000 });
      await page.locator(sel).first().focus();
      const before = await key(), el = page.locator(`[data-key="${before}"]`), was = await how(el);
      await page.keyboard.press('Space');
      await page.waitForTimeout(2500);  // saved, and drawn again
      if (await how(el) === was) problems.push(`${name}: the press changed nothing`);
      const after = await key();
      if (after !== before) problems.push(`${name}: the keyboard was on ${before}, after the press on ${after}`);
    };
    for (const [hash, name, sel] of [
      ['#settings/notify', 'Budget nearly used', '[data-key="set-switch-notify.budget"]'],
      ['#settings/problems', 'Problem log', '[data-action="diag-set"]'],
      ['#settings/rules', 'Asks first', '[data-action="settings-rule"][aria-pressed=false]:not([disabled])'],
    ]) {
      await press(hash, name, sel);
    }
    await shot('after-press');
    must(!problems.length, 'the keyboard place is lost:\n' + problems.join('\n'));
  },
};
