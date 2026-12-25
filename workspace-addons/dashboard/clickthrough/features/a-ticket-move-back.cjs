// ORCH-5708: on an open ticket page a person moves a ticket away and back with Actions > Move to, with no reload:
// To do > Backlog > To do > Working > To do. The item of the state the page first drew kept a handler that did
// nothing, so the way back was dead until a reload. The pill beside the ticket key has the same list.
module.exports = {
  name: 'Ticket page: Move to takes a ticket back to the state the page opened with',
  covers: ['page:ticket', 'ticket.patch'],
  async run({ page, open, act, must, orchAsPerson }) {
    const made = JSON.parse(orchAsPerson('ticket', 'new', 'Move back: order the flowers', '--json'));
    orchAsPerson('ticket', 'status', made.id, 'ready');
    const status = () => JSON.parse(orchAsPerson('ticket', 'show', made.id, '--json')).status;
    await open('#ticket/' + made.id);
    const move = async (summary, key, to) => {
      const item = page.locator(`[data-key="${key}"]`);
      for (let i = 0; i < 3 && !(await item.isVisible()); i++) { await page.locator(summary).click(); await page.waitForTimeout(200); }
      await act('ticket.patch', () => item.click());
      must(status() === to, `after Move to it is ${status()}, not ${to}`);
    };
    const actions = 'summary[data-key^="ticket-actions-"]';
    await move(actions, 'ticket-move-open', 'open');
    await move(actions, 'ticket-move-ready', 'ready');    // the state the page opened with
    await move(actions, 'ticket-move-active', 'active');
    await move(actions, 'ticket-move-ready', 'ready');
    // the pill beside the key: the same list, the same way back
    const pill = '.ticket-pill-menu > summary';
    await move(pill, 'pill-move-open', 'open');
    await move(pill, 'pill-move-ready', 'ready');
  },
};
