// Settings layout M (ORCH-4149) with tabs like draft C (owner, q4): Settings opens on the Add-ons tab with the
// shortcuts and the add-on cards, and no Can do now / Cannot do; the filter narrows the cards; a tab opens its page. What helpers may do: a line changed there is
// saved (reloaded, then put back), a set of rules is only shown until Apply. Working copies and Report a problem
// have their own pages.
module.exports = {
  name: 'Settings home: add-on cards, What helpers may do, own pages',
  covers: ['page:settings/rules', 'page:settings/copies', 'page:settings/problems', 'auto_reviewer.set', 'reviewer_mode.set', 'away.set'],
  async run({ page, open, reload, act, must, settle }) {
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
    must(await key('settings-jobs').isVisible(), 'the home has no shortcuts');
    const cards = page.locator('.set-card');
    const all = await cards.count();
    must(all > 0, 'the home shows no add-on cards');
    // Off shows only the add-ons that are off; All brings every card back
    await key('settings-filter-off').click();
    const offCards = await cards.count();
    must(offCards < all, 'the Off filter did not narrow the cards');
    await key('settings-filter-all').click();
    must((await cards.count()) === all, 'All did not bring every card back');

    // a tab opens its page and marks itself; the Add-ons tab leads back to the home
    await key('settings-tab-rules').click();
    await settle();
    await key('rules-table').waitFor();
    must(page.url().endsWith('#settings/rules'), 'the rules tab did not open #settings/rules');
    must((await key('settings-tab-rules').getAttribute('aria-current')) === 'page', 'the rules tab is not marked');
    await key('settings-tab-home').click();
    await settle();
    await key('settings-home').waitFor();
    // the list of every add-on with its switch belongs to the Add-ons tab
    await key('settings-addon-switches').click();
    await settle();
    await key('settings-addon-list').waitFor();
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
    must(await key('settings-copies-max').count(), 'Working copies has no page');
    await open('#settings/problems');
    must(await key('settings-diag').isVisible(), 'Report a problem has no page');
  },
};
