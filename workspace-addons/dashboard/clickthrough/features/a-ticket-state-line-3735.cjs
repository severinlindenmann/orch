// Ticket page state line and buttons follow the real state (UX audit 10 Dec, finding 4, ORCH-3735): a ticket in To do
// with a task done never says Not started; a Won't do ticket shows Reopen, no Start helper and no paid-time line, and
// its Reopen puts it back in To do; the one filled button is the next step (the start), not Open in Live.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

module.exports = {
  name: "Ticket page: the state line follows the tasks; a Won't do ticket offers Reopen only",
  covers: ['ticket.patch'],
  async run({ page, open, act, must, orch, orchAsPerson, shot }) {
    // a ticket with two of three tasks done and the third marked in progress, back in To do with no helper on it
    const lunch = idOf(orch('ticket', 'new', 'Plan the team lunch on Friday'));
    for (const step of ['Ask the team who comes', 'Find three places near the office', 'Book the table']) orch('check', 'add', lunch, step);
    orch('check', 'done', lunch, 'c1', '--summary', 'Twelve people come, one vegetarian.', '--note', 'asked in the team chat');
    orch('check', 'done', lunch, 'c2', '--summary', 'Three places within five minutes.', '--note', 'looked at the map');
    orch('check', 'start', lunch, 'c3');
    orchAsPerson('ticket', 'status', lunch, 'ready');

    await page.setViewportSize({ width: 1280, height: 800 });
    await open('#ticket/' + lunch);
    const strip = page.locator('[data-key="ticket-strip-' + lunch + '"]');
    await strip.waitFor();
    const line = page.locator('[data-key="ticket-sentence"]');
    await line.filter({ hasText: 'No helper is working on it right now.' }).waitFor();
    const head = await strip.innerText();
    must(!/Not started/.test(head), 'a ticket with done tasks says Not started: ' + head);
    // the one filled button in the bar is the next step: the start, not Open in Live
    // the Start split button's caret (a summary) is filled with it: one button
    const filled = await strip.locator('.ticket-bar .btn.primary:not(summary)').allInnerTexts();
    must(filled.length <= 1, 'more than one filled button in the bar: ' + filled.join(', '));
    must(!filled.some(x => /Open in/.test(x)), 'Open in Live is filled next to a start');
    await shot('todo-with-done-tasks', strip);

    // Won't do: Reopen only, no start, no cost line
    const nope = idOf(orch('ticket', 'new', 'Order new chairs for the meeting room'));
    orchAsPerson('ticket', 'status', nope, 'dropped');
    await open('#ticket/' + nope);
    const closed = page.locator('[data-key="ticket-strip-' + nope + '"]');
    await closed.locator('[data-key="ticket-reopen"]').waitFor();
    const words = await closed.innerText();
    must(!/Start helper|paid helper time/.test(words), "a Won't do ticket still offers a start or its cost: " + words);
    must(!(await closed.locator('[data-key="ticket-start"], [data-key="ticket-start-cost"]').count()), "a Won't do ticket has a start button or a cost line");
    await shot('wont-do', closed);
    await act('ticket.patch', () => closed.locator('[data-key="ticket-reopen"]').click());
    await closed.locator('[data-key="status-ready-todo"]').waitFor();
  },
};
