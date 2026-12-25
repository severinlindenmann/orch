// Reviewer mode (owner, 25 Nov 2026): Settings > What helpers may do, line "Accept finished work for you" = Asks first
// turns the Reviewer on in propose (`workflow.reviewer_mode propose`, layout M, ORCH-4149). It stays after a reload and
// shows on the Review card as "Nothing closes by itself"; turned off there, the workspace is back on accept.
module.exports = {
  name: 'Review: Nothing closes by itself switch',
  covers: ['reviewer_mode.set'],
  async run({ page, open, reload, act, must, orchAsPerson }) {
    const mode = () => orchAsPerson('config', 'get', 'workflow.reviewer_mode').trim().split(/\s+/).pop();
    const ask = page.locator('[data-key="rule-accept-ask"]');
    await open('#settings/rules');
    await ask.waitFor();
    must((await ask.getAttribute('aria-pressed')) === 'false', 'Asks first is chosen before anyone chose it');
    // Asks first sends two steps (propose mode, then the Reviewer on): wait for both before the reload
    await act('auto_reviewer.set', () => act('reviewer_mode.set', () => ask.click()));
    await reload();
    // a reloaded page draws its last copy first: wait for the new state instead of reading once (ORCH-4802)
    const shows = (selector, why) => page.locator(selector).waitFor({ timeout: 15000 })
      .catch(e => must(false, why + ' (' + e.message.split('\n')[0] + ')'));
    await shows('[data-key="rule-accept-ask"][aria-pressed="true"]', 'Asks first did not stay after a reload');
    must(mode() === 'propose', `the workspace is not on propose: ${mode()}`);

    await open('#review');
    await page.locator('[data-key="review-auto-btn"]').click();  // ORCH-4564: the switches open from the small button
    const sw = page.locator('[data-key="review-switch-propose"]');
    await shows('[data-key="review-switch-propose"][aria-checked="true"]', 'the Review card does not show Nothing closes by itself on');
    await act('reviewer_mode.set', () => sw.click());
    await act('auto_reviewer.set', () => page.locator('[data-key="review-switch-auto"]').click());
    await reload();
    await shows('[data-key="review-auto-btn"]:has-text("Auto Review: Off")', 'the Auto Review button does not say Off with every switch off');
    must(mode() === 'accept', `the workspace is not back on accept: ${mode()}`);
  },
};
