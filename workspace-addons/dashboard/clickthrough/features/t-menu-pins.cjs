// The menu's add-ons and its open/close button (ORCH-1184, tidied by owner D2 A, ORCH-2283; O-34), like a person: no
// menu row edits the list ("Change this list" is gone) and Settings has no Menu section. The list is changed in place:
// a row's own "…" moves it up or down (from the keyboard too) and hides it under "More (n)", "Show in menu" brings it
// back, and dragging a row puts it in its place; the menu follows at once and a reload keeps it. The button beside the
// orch name closes the menu to its icons, a reload keeps it closed, the button opens it again.
module.exports = {
  name: 'Menu: order and hide add-on pages in place, More and Fewer, close and open the menu',
  covers: ['page:home'],
  async run({ page, base, open, reload, settle, must, addonOn, addonOff, until }) {
    await open('#home');
    await addonOn('factory');   // the demo starts with no add-on in the menu
    await addonOn('automation');
    await until(st => ['factory', 'automation'].every(n => (st.addons || []).some(a => a.name === n)), 'factory and automation on');
    await reload();
    const names = sel => page.locator(sel).evaluateAll(list => list.map(a => a.getAttribute('href').slice(7)));
    const inList = () => names('#side-addons nav[aria-label="Add-ons"] a[href^="#addon/"]');
    const underMore = () => names('#side-addons nav[aria-label="More add-ons"] a[href^="#addon/"]');
    const more = () => page.locator('#side-addons .nav-more');
    await page.locator('#side-addons nav[aria-label="Add-ons"] a[href="#addon/factory"]').waitFor({ timeout: 20000 }).catch(() => { throw new Error('Factory is not in the menu list'); });
    must(!(await page.locator('#side-menu').innerText()).includes('Change this list'), 'the menu still has the Change this list row');
    must(await page.locator('#side-addons :is(.nav-change,[data-pin])').count() === 0, 'the menu still carries the old edit controls');

    // no other way to edit the menu: nothing beside Add-ons, no Menu section in Settings, no #settings/menu
    must(await page.locator('#side-addons .nav-head a, #side-addons .nav-head button').count() === 0, 'something beside Add-ons still edits the menu');
    await open('#settings');
    must(await page.locator('[data-key="settings-menu"], #settings-menu').count() === 0, 'Settings still shows a Menu section');
    await open('#home');
    const pick = async (name, word) => {
      await page.locator('#side-addons [data-key="nav-row-' + name + '"]').hover();
      await page.locator('[data-key="nav-row-more-' + name + '"]').click();
      await page.locator('[data-key="nav-row-menu-' + name + '"] .menu-item', { hasText: word }).click();
    };
    const top = (await inList())[0], next = (await inList())[1];
    must(top && next, 'two add-on pages are needed in the menu');
    await pick(next, 'Move up');
    must((await inList())[0] === next, 'Move up in the menu did not move the row');
    must(await page.evaluate(() => document.activeElement?.dataset.key || '') === 'nav-row-more-' + next, 'the keyboard did not stay on the moved row');
    await reload();
    must((await inList())[0] === next, 'the order is gone after a reload');
    await pick(next, 'Move down');
    must((await inList())[0] === top, 'Move down in the menu did not move the row');
    // the keyboard alone: Tab reaches a row's "…", Enter opens it, the first item moves the row
    await page.locator('#side-addons a[href="#addon/' + top + '"]').focus();
    await page.keyboard.press('Tab');
    must(await page.evaluate(() => document.activeElement?.dataset.key || '') === 'nav-row-more-' + top, 'Tab did not reach the row\'s …');
    await page.keyboard.press('Enter');
    await page.locator('[data-key="nav-down-' + top + '"]').focus();
    await page.keyboard.press('Enter');
    must((await inList())[1] === top, 'Move down from the keyboard did not move the row');
    // dragging: the first row onto the lower half of the second puts the old order back
    const rowBox = await page.locator('#side-addons [data-menu-row="' + top + '"]').boundingBox();
    await page.locator('#side-addons [data-menu-row="' + next + '"]').dragTo(page.locator('#side-addons [data-menu-row="' + top + '"]'), { targetPosition: { x: 40, y: rowBox.height - 4 } });
    must((await inList()).slice(0, 2).join() === [top, next].join(), 'dragging a row did not change the order');
    await pick('factory', 'Hide from menu');
    must(!(await inList()).includes('factory') && (await underMore()).includes('factory'), 'Hide from menu did not put Factory under More, in sight');
    must(await more().getAttribute('aria-expanded') === 'true' && await more().innerText() === 'Fewer', 'More did not stay unfolded to Fewer');
    await reload();
    must(!(await inList()).includes('factory'), 'Factory came back after a reload');
    if (!(await underMore()).includes('factory')) await more().click();
    must(/^(More \(\d+\)|Fewer)$/.test(await more().getAttribute('aria-label')), 'no More (n) once an add-on waits under it');
    must((await underMore()).includes('factory'), 'Factory is not under More');
    await pick('factory', 'Show in menu');
    must((await inList()).includes('factory'), 'Show in menu did not bring Factory back');

    const toggle = page.locator('#side-toggle');
    await toggle.click();
    must(await page.locator('.shell').getAttribute('data-side') === 'rail', 'Close menu did not close the menu');
    must(await toggle.getAttribute('aria-label') === 'Open menu', 'the closed menu button does not say Open menu');
    must(!(await page.locator('#side-nav .nav-label').first().isVisible()), 'the closed menu still shows its words');
    must(!(await page.locator('#side-addons .nav-row-more').first().isVisible()), 'the closed menu still shows a row\'s …');
    await reload();
    must(await page.locator('.shell').getAttribute('data-side') === 'rail', 'the menu opened again after a reload');
    await page.locator('#side-toggle').click();
    must(await page.locator('.shell').getAttribute('data-side') === null, 'Open menu did not open the menu');
    must(await page.locator('#side-nav .nav-label').first().isVisible(), 'the opened menu shows no words');
    await addonOff('factory');   // off again for the next click-through
    await addonOff('automation');
  },
};
