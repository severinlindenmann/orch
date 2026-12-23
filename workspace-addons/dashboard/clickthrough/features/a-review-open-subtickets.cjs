// ORCH-4615: a ticket with open sub-tickets never closes by a plain "Close it". A helper's finish makes it wait; when
// it is in Review all the same (a person moved it, or a sub-ticket came later), its card says how many are open and
// the closing button says that they stay open. The ticket page says the same. After the click they are still open.
module.exports = {
  name: 'Review: a result with open sub-tickets says how many, and closing says that they stay open',
  covers: ['page:review'],
  async run({ page, open, reload, orch, orchAsPerson, python, until, must, shot }) {
    const made = [];
    const mk = (title, parent) => {
      const id = python('import sys; from pathlib import Path; from orch import tickets; print(tickets.create(Path.cwd(), sys.argv[1], "agent:standin", parent=sys.argv[2] or None)["id"])', title, parent || '').trim();
      made.push(id);
      return id;
    };
    const status = id => JSON.parse(orch('ticket', 'show', id, '--json')).status;
    try {
      const epic = mk('Summer party: plan the day');
      orch('check', 'add', epic, 'Split the plan into sub-tickets');
      orch('check', 'done', epic, 'c1', '--note', 'Three sub-tickets made', '--summary', 'Three sub-tickets made.');
      const kids = ['Book the garden', 'Order the food', 'Send the invitations'].map(t => mk(t, epic));
      orchAsPerson('ticket', 'status', kids[0], 'done');
      orch('ticket', 'summary', epic, 'The plan for the day is split into three sub-tickets.');
      orch('ticket', 'status', epic, 'done');
      must(status(epic) === 'waiting', 'a helper finished it and it did not wait for its sub-tickets');

      orchAsPerson('ticket', 'status', epic, 'review');
      await page.setViewportSize({ width: 1280, height: 800 });
      await open('#home');
      await until(s => (s.review?.cards || []).some(c => c.id === 'core:review:' + epic), 'the result waits for review', 120);
      const card = '#review?card=' + encodeURIComponent('core:review:' + epic);
      await open(card);
      const count = page.getByText('2 of 3 sub-tickets still open').first();
      await count.waitFor({ timeout: 15000 });
      must(await page.getByRole('button', { name: /^Close it/ }).count() === 0, 'the card still offers a plain Close it');
      await shot('card', count);

      await open('#ticket/' + epic);
      const note = page.locator('[data-key="ticket-review-open-kids"]').first();
      await note.waitFor({ timeout: 15000 });
      await shot('ticket', note);

      await open(card);
      await page.getByRole('button', { name: /Close, leave 2 open/ }).first().click();
      await until(s => (s.tickets || []).some(t => t.id === epic && t.status === 'done'), 'the ticket is Done after the clear choice', 60);
      await reload();
      must(status(epic) === 'done', 'the ticket did not close');
      must(kids.slice(1).every(k => !['done', 'dropped'].includes(status(k))), 'an open sub-ticket was closed with it');
    } finally {
      for (const tid of made) { try { orchAsPerson('ticket', 'status', tid, 'dropped'); } catch (e) { /* closed */ } }
    }
  },
};
