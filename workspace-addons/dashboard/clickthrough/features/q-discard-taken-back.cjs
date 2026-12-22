// A question its helper took back while the card was still on screen (ORCH-4616): Discard said "This question was
// taken back" in red and the card stayed with its buttons. Now the click reads the workspace again and the card goes.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

module.exports = {
  name: 'Discard on a question taken back meanwhile removes the card',
  covers: ['question.discard'],
  async run({ page, open, reload, act, must, orch }) {
    const tid = idOf(orch('ticket', 'new', 'Order the new chairs'));
    must(tid, 'no ticket was made');
    orch('ask', tid, 'Start the order now?', '--option', 'Now', '--option', 'Later');

    await open('#ticket/' + tid);
    const card = page.locator('[data-question]').first();
    await card.waitFor();
    // the page reads nothing by itself meanwhile, so its card is the one from before the take-back
    await page.evaluate(() => { window.__quiet = window.orchQuiet; window.orchQuiet = () => true; });
    orch('ask', tid, 'Not needed for this click-through.', '--take-back', 'q1');
    await page.waitForTimeout(3000);  // the server's own state catches up; the page's does not
    await act('question.discard', () => card.getByRole('button', { name: /Discard this question/ }).click(), { refused: true });
    await page.waitForFunction(() => !document.querySelector('[data-question]'), null, { timeout: 15000 }).catch(() => {});
    must(!(await page.locator('[data-question]').count()), 'the card of the taken-back question is still there after Discard');
    must(!(await page.locator('.qstatus.error').count()), 'a red error stays where the card was');
    await page.evaluate(() => { window.orchQuiet = window.__quiet; });
    await reload();
    must(!(await page.locator('[data-question]').count()), 'the taken-back question is open again after a reload');
  },
};
