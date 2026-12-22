// Review > Auto Reviewer (ORCH-425): turn "Check finished work" on in Settings (layout M: What helpers may do, line
// Accept finished work for you = Alone; ORCH-4564: on Review the switches open from the small "Auto Review: On" button), let the Reviewer's pass accept a
// finished data ticket without Human review needed, then press Undo on "What the Reviewer did": the ticket is back in
// Review after a reload. "Away for the night" is flipped on and off again; both switches end where they started.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Review: Auto Reviewer switches and Undo of a verdict',
  covers: ['auto_reviewer.set', 'away.set', 'review.undo'],
  async run({ page, open, reload, act, must, orchAsPerson, workspace }) {
    const sw = key => page.locator(`[data-key="review-switch-${key}"]`);
    const checked = async key => (await sw(key).getAttribute('aria-checked')) === 'true';
    const menu = async () => {  // ORCH-4564: the switches sit behind the small Auto Review button at the top
      if (!(await page.locator('[data-key="review-auto"]').evaluate(d => d.open))) await page.locator('[data-key="review-auto-btn"]').click();
    };

    // a finished data ticket in Review, Human review needed off
    const tid = JSON.parse(orchAsPerson('ticket', 'new', 'Export the lunch figures', '--json')).id;
    orchAsPerson('ticket', 'tidy', tid, 'Export the lunch figures', '--description', 'For the team',
      '--done-when', 'the lunch figures are exported');
    orchAsPerson('check', 'add', tid, 'Export the figures', '--covers', 'the lunch figures are exported');
    fs.writeFileSync(path.join(workspace, 'lunch.csv'), 'day,people\nMon,12\nTue,9\n');
    orchAsPerson('check', 'done', tid, 'c1', '--file', 'lunch.csv', '--summary', 'Two days exported.');
    orchAsPerson('ticket', 'edit', tid, '--human-review', 'no');
    orchAsPerson('ticket', 'status', tid, 'review');

    await open('#settings/rules');
    const never = page.locator('[data-key="rule-accept-never"]');
    const autoWas = (await never.getAttribute('aria-pressed')) !== 'true';
    if (!autoWas) {
      await act('auto_reviewer.set', () => page.locator('[data-key="rule-accept-alone"]').click());
    }
    await open('#review');
    must(await checked('auto'), 'Check finished work turned on in Settings is not on in the Review card');
    orchAsPerson('review', 'tend');
    await reload();
    // W-036 (28 Nov): what the Reviewer did is the first block of Answered; the list's line "… · Look" leads there
    const answered = async () => { await page.locator('[data-review-nav] button[data-show="answered"]').click(); };
    await page.locator('[data-review-look]').first().click();
    const row = page.locator(`[data-key^="review-accepted-${tid}"]`).first();
    await row.waitFor();
    must((await row.innerText()).includes('Auto Reviewer · Accepted'), 'the accept is not marked as the Auto Reviewer\'s');
    await act('review.undo', () => row.getByRole('button', { name: 'Undo' }).click());
    await reload();
    const shown = JSON.parse(orchAsPerson('ticket', 'show', tid, '--json'));
    must(shown.status === 'review', 'the ticket is not back in Review after Undo');
    await answered();
    must((await page.locator(`[data-key^="review-accepted-${tid}"]`).first().innerText()).includes('Undone'),
      'the row does not say Undone after a reload');

    const awayWas = await checked('away');
    await menu();
    await act('away.set', () => sw('away').click());
    await reload();
    must((await checked('away')) === !awayWas, 'Away for the night did not stay flipped after a reload');
    await menu();
    await act('away.set', () => sw('away').click());
    await reload();
    must((await checked('away')) === awayWas, 'Away for the night did not go back');

    if (!autoWas) {
      await menu();
      await act('auto_reviewer.set', () => sw('auto').click());
      await reload();
      if (!awayWas) must((await page.locator('[data-key="review-auto-btn"]').innerText()).includes('Auto Review: Off'), 'the button does not say Off with both switches off');
      await open('#settings/rules');
      must((await never.getAttribute('aria-pressed')) === 'true', 'Check finished work did not go back off');
    }
  },
};
