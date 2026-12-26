// Settings layout M (ORCH-4149) with tabs like draft C (owner, q4): Settings opens on the Add-ons tab, the one add-on
// list of the Marketplace (ORCH-4319, draft B): a card per tier, the filter and the find box narrow it, a row opens in
// place; no Can do now / Cannot do; a tab opens its page. What helpers may do: a line changed there is
// saved (reloaded, then put back), a set of rules is only shown until Apply. Working copies and Report a problem
// have their own pages.
module.exports = {
  name: 'Settings home: the add-on list, What helpers may do, own pages',
  covers: ['page:settings/rules', 'page:settings/copies', 'page:settings/problems', 'auto_reviewer.set', 'reviewer_mode.set', 'away.set'],
  async run({ page, open, reload, act, must, settle, shot }) {
    const key = k => page.locator(`[data-key="${k}"]`);
    const pressed = async k => (await key(k).getAttribute('aria-pressed')) === 'true';
    // after a reload the page draws its last copy first, then the newer state: wait for the choice to show
    const shows = async (k, want = true) => {
      for (const end = Date.now() + 15000; ;) {
        const v = await key(k).getAttribute('aria-pressed', { timeout: 2000 }).catch(() => null);
        if (v !== null && (v === 'true') === want) return true;
        if (Date.now() > end) return false;
        await page.waitForTimeout(250);
      }
    };

    await open('#settings');
    await key('settings-home').waitFor();
    must(!(await key('settings-cando').count()), 'the home still shows Can do now / Cannot do');
    must((await key('settings-tab-home').getAttribute('aria-current')) === 'page', 'Settings does not open on the Add-ons tab');
    // ORCH-4319 (Marketplace, draft B): one list, a card per tier, every row says where it comes from
    must(await key('settings-tier-built-in').isVisible(), 'no Built in group');
    const rows = page.locator('#settings-panel-home .mkt-row[data-key^="settings-row-"]:visible');  // not Get more's row
    const all = await rows.count();
    must(all > 0, 'the list shows no add-on');
    must(!(await page.locator('[data-tier-group="built-in"] .mkt-src').count()), 'a built-in row repeats the heading over it');
    must(await key('settings-get-more').isVisible(), 'no Get more card (Add from a link, ORCH-4320)');
    await shot('list');
    // On shows only the add-ons that are on; All brings every row back
    await key('settings-filter-on').click();
    must((await rows.count()) < all, 'the On filter did not narrow the list');
    await key('settings-filter-all').click();
    must((await rows.count()) === all, 'All did not bring every row back');
    // the find box hides rows while typing; nothing found says so
    await key('settings-find').fill('lessons');
    must((await rows.count()) >= 1 && (await rows.count()) < all, 'the find box did not narrow the list');
    await key('settings-find').fill('zzz nothing like it');
    must(await key('settings-none').isVisible(), 'no line says nothing matches');
    await shot('none-found');
    await key('settings-find').fill('');
    must((await rows.count()) === all, 'clearing the find box did not bring every row back');
    // a row opens in place: why and its settings; a built-in one offers no Remove
    await key('settings-row-open-lessons').click();
    await key('settings-why-lessons').waitFor();
    must(!(await key('settings-remove-lessons').count()), 'a built-in add-on offers Remove');
    await shot('row-open', key('settings-row-lessons'));
    await key('settings-row-open-lessons').click();
    must(!(await key('settings-why-lessons').count()), 'a second click did not close the row');

    // phone width, by keyboard (ORCH-5118): the row of tabs scrolls sideways and cuts what is outside it, so the whole
    // focus ring of every link lies inside the row
    const size = page.viewportSize();
    await page.setViewportSize({ width: 360, height: 740 });
    const links = page.locator('.set-rail a');
    await links.first().focus();
    await page.keyboard.press('Tab');  // by key from here on: a click came before, and the ring is only for the keyboard
    await page.keyboard.press('Shift+Tab');
    for (let i = 0, count = await links.count(); i < count; i++) {
      if (i) await page.keyboard.press('Tab');
      const cut = await links.nth(i).evaluate(a => {
        if (a !== document.activeElement || !a.matches(':focus-visible')) return 'has no focus mark';
        const cs = getComputedStyle(a), out = parseFloat(cs.outlineWidth) + parseFloat(cs.outlineOffset);
        if (cs.outlineStyle === 'none' || !parseFloat(cs.outlineWidth)) return 'has no ring';
        const r = a.getBoundingClientRect(), n = a.parentElement.getBoundingClientRect();
        return r.top - out < n.top - .5 || r.bottom + out > n.bottom + .5 || r.left - out < n.left - .5 || r.right + out > n.right + .5 ? 'has a cut ring' : '';
      });
      must(!cut, 'at 360 px tab ' + (i + 1) + ' of Settings ' + cut);
      if (i === 1) await shot('tabs-focus-360');
    }
    await page.setViewportSize(size);

    // a tab opens its page and marks itself; the Add-ons tab leads back to the home
    await key('settings-tab-rules').click();
    await settle();
    await key('rules-table').waitFor();
    must(page.url().endsWith('#settings/rules'), 'the rules tab did not open #settings/rules');
    must((await key('settings-tab-rules').getAttribute('aria-current')) === 'page', 'the rules tab is not marked');
    await key('settings-tab-home').click();
    await settle();
    await key('settings-home').waitFor();
    // the old address of the add-on list shows the same list, under the Add-ons tab
    await open('#settings/addons');
    await key('settings-home').waitFor();
    must((await key('settings-tab-home').getAttribute('aria-current')) === 'page', 'the add-on list is not under the Add-ons tab');

    // What helpers may do: Accept finished work for you = Asks first turns the Reviewer on in propose mode
    await open('#settings/rules');
    must(await pressed('rule-accept-never'), 'Accept finished work does not start on Never');
    await act('reviewer_mode.set', () => act('auto_reviewer.set', () => key('rule-accept-ask').click()));
    await reload();
    must(await shows('rule-accept-ask'), 'Asks first did not stay after a reload');
    await act('auto_reviewer.set', () => key('rule-accept-never').click());
    await reload();
    must(await shows('rule-accept-never'), 'Never did not come back');
    // Answer open questions for you: Alone, then Never again
    await act('away.set', () => key('rule-answers-alone').click());
    await reload();
    must(await shows('rule-answers-alone'), 'Answer open questions did not stay on Alone');
    await act('away.set', () => key('rule-answers-never').click());
    await reload();
    must(await shows('rule-answers-never'), 'Answer open questions did not go back to Never');
    // a set of rules is only shown: the lines it would change are marked, Cancel leaves everything as it was
    await key('rules-preset-2').click();
    await key('rules-preview').waitFor();
    must((await page.locator('.may-row.is-prev').count()) > 0, 'Hands-off marks no line');
    await key('rules-preset-cancel').click();
    must(!(await key('rules-preview').count()), 'Cancel did not close the preview');

    // their own pages
    await open('#settings/copies');
    // a folder with no saved earlier versions gets one sentence and nothing to press (ORCH-4899), else the choices
    if (await key('settings-copies-none').count()) must(!(await key('settings-copies').locator('button, select, input').count()), 'Working copies offers a control that does nothing here');
    else must(await key('settings-copies-max').count(), 'Working copies has no page');
    await open('#settings/problems');
    must(await key('settings-diag').isVisible(), 'Report a problem has no page');
  },
};
