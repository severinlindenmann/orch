// All add-ons (ORCH-3903, owner picked A on ORCH-3699): with no add-on on, the menu's Add-ons part is one row, Turn on
// add-ons, to the page. The page lists the add-ons that are on (a tile to its page, "· in menu") and those to turn on;
// the find box filters as the person types; Turn on of Lessons asks first, and after a reload Lessons is on, a tile to
// its page, and the menu ends with All add-ons… under More / after its list. Both add-ons are off again at the end
// (the next click-through on the same server expects them off).
module.exports = {
  name: 'All add-ons: reached from the menu, find box, Turn on from the page',
  covers: ['page:addons'],
  async run({ page, open, reload, act, must, addonOn, addonOff, until, shot }) {
    await open('#home');
    const before = await until(s => Array.isArray(s.settings?.addons), 'the add-on list');
    const wasOn = new Set(before.settings.addons.filter(a => a.active).map(a => a.name));
    const menuPages = before.addons.filter(a => a.dashboard && a.dashboard.panel !== 'phone' && a.page?.live_session !== true);
    if (!menuPages.length) {
      // nothing on: one row in the menu leads to the page
      const row = page.locator('[data-key="nav-row-turn-on-addons"] a');
      await row.waitFor({ timeout: 20000 });
      await row.click();
      await page.locator('[data-key="addons-page"]').waitFor({ timeout: 20000 });
      must(await page.locator('[data-key="addons-on"]').count() === 0, 'an "On" list while no add-on is on');
    }

    addonOn('automation');
    await until(s => (s.settings?.addons || []).some(a => a.name === 'automation' && a.active) && (s.addons || []).some(a => a.name === 'automation'), 'Automation on');
    await open('#addons');
    const pageBox = page.locator('[data-key="addons-page"]');
    await pageBox.waitFor({ timeout: 20000 });
    must(await page.locator('#crumb').innerText() === 'Add-ons', 'the top bar does not say Add-ons');
    const auto = page.locator('a[data-key="addons-tile-automation"]');
    must(await auto.count() === 1, 'Automation is not a tile to its page');
    must(await auto.getAttribute('href') === '#addon/automation', 'the Automation tile leads elsewhere: ' + await auto.getAttribute('href'));
    must(/in menu/.test(await auto.innerText()), 'Automation is in the menu but its tile does not say so');
    const lessonsOn = page.locator('[data-key="addons-on-lessons"]');
    must(await lessonsOn.count() === 1, 'Lessons (off) has no Turn on');
    await shot('all-addons');

    // the find box: "less" leaves Lessons, hides Automation and the On group
    await page.locator('[data-key="addons-find"]').fill('less');
    must(await auto.isHidden(), 'Automation still shows for "less"');
    must(await page.locator('[data-key="addons-on"]').isHidden(), 'the On group still shows with nothing in it');
    must(await page.locator('[data-key="addons-tile-lessons"]').isVisible(), 'Lessons is hidden for "less"');
    await page.locator('[data-key="addons-find"]').fill('nothing like this');
    must(await page.locator('[data-key="addons-none"]').isVisible(), 'no "No add-on matches" line');
    await page.locator('[data-key="addons-find"]').fill('');

    // Turn on, from the page: the same question as in Settings, then Lessons is on after a reload
    await lessonsOn.click();
    const dlg = page.locator('dialog[open]');
    await act('addon.set', () => dlg.getByRole('button', { name: 'Turn on' }).click());
    await until(s => (s.addons || []).some(a => a.name === 'lessons'), 'Lessons on');
    await reload();
    await pageBox.waitFor({ timeout: 20000 });
    await page.locator('a[data-key="addons-tile-lessons"]').waitFor({ timeout: 20000 });

    // the menu: All add-ons… is its last add-on row (under More when there is a More), the current page here
    const more = page.locator('[data-key="nav-more"]');
    if (await more.count() && await more.getAttribute('aria-expanded') !== 'true') await more.click();
    const allRow = page.locator('[data-key="nav-row-all-addons"] a');
    await allRow.waitFor({ timeout: 20000 });
    must(await allRow.getAttribute('aria-current') === 'page', 'All add-ons… is not marked as the open page');
    const last = await page.locator('[data-key="nav-addons"] .nav-row').last().getAttribute('data-key');
    must(last === 'nav-row-all-addons', 'All add-ons… is not the last add-on row: ' + last);
    await page.locator('a[data-key="addons-tile-lessons"]').click();
    await page.waitForFunction(() => location.hash === '#addon/lessons', null, { timeout: 20000 });

    for (const name of ['automation', 'lessons']) if (!wasOn.has(name)) addonOff(name);
    await until(s => !(s.addons || []).some(a => (a.name === 'lessons' && !wasOn.has('lessons')) || (a.name === 'automation' && !wasOn.has('automation'))), 'the add-ons off again');
  },
};
