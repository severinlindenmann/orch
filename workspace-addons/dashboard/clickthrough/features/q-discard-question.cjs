// Discard an open question (ORCH-3069): the work was done another way, so the person closes the helper's question
// in one click without answering it. The card goes, the ticket no longer waits, and after a reload the question
// shows as discarded.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

module.exports = {
  name: 'Discard an open question',
  covers: ['question.discard'],
  async run({ page, open, reload, act, must, text, orch }) {
    const tid = idOf(orch('ticket', 'new', 'Book the team lunch'));
    must(tid, 'no ticket was made');
    orch('ask', tid, 'Which day for the lunch?', '--option', 'Thursday', '--option', 'Friday');

    await open('#ticket/' + tid);
    const card = page.locator('[data-question]').first();
    await card.waitFor();
    await act('question.discard', () => card.getByRole('button', { name: /Discard this question/ }).click());
    await reload();
    must(!(await page.locator('[data-question]').count()), 'the question is still open after Discard and a reload');
    must(/Discarded by the person/.test(await text()), 'the ticket does not say the question was discarded');
  },
};
