// ORCH-7035: a ticket that stays open for good is never finished work. A helper's finish leaves it where it was; when a
// person moves it to Review all the same, its card and its page say why Close it is off, and a press closes nothing.
module.exports = {
  name: 'Review: a ticket that stays open for good is never closed as finished work',
  covers: ['page:review'],
  async run({ page, open, orch, orchAsPerson, python, until, must, shot }) {
    const id = python('from pathlib import Path; from orch import tickets; r = Path.cwd(); t = tickets.create(r, "Kitchen round: every day", "agent:standin")["id"]; tickets.set_kept_open(r, t, True, "human:demo"); print(t)').trim();
    const status = () => JSON.parse(orch('ticket', 'show', id, '--json')).status;
    try {
      orch('check', 'add', id, 'Look at the fridge');
      orch('check', 'done', id, 'c1', '--note', 'Milk is low', '--summary', 'Milk is low.');
      orch('ticket', 'summary', id, 'The kitchen round ran today. Milk is low.');
      orch('ticket', 'status', id, 'done');
      must(status() === 'open', 'a helper finished it and it is not where it was (Backlog): ' + status());

      await open('#ticket/' + id);
      await shot('back-where-it-was', page.getByText('Kitchen round: every day').first());

      orchAsPerson('ticket', 'status', id, 'review');
      await open('#home');
      await until(s => (s.review?.cards || []).some(c => c.id === 'core:review:' + id), 'the result shows in Review', 120);
      const why = 'This ticket stays open for good';
      for (const [width, height] of [[1280, 800], [1920, 1080], [390, 844]]) {
        await page.setViewportSize({ width, height });
        await open('#review?card=' + encodeURIComponent('core:review:' + id));
        const line = page.getByText(why).first();
        await line.waitFor({ timeout: 15000 });
        // off in its look too, not only in its answer: the kit's disabled colours, its tick as well
        const off = await page.getByRole('button', { name: /^Close it/ }).first().evaluate(b => {
          const probe = document.createElement('i');
          probe.style.cssText = 'color:var(--disabled-text);background:var(--disabled-bg)';
          b.parentElement.append(probe);
          const want = getComputedStyle(probe), got = getComputedStyle(b), ring = b.querySelector('.ring');
          const same = got.color === want.color && got.backgroundColor === want.backgroundColor && (!ring || getComputedStyle(ring).color === want.color);
          probe.remove();
          return same;
        });
        must(off, 'Close it does not look off on the card at ' + width);
        await shot('card-' + width, line);
      }
      const close = page.getByRole('button', { name: /^Close it/ }).first();
      if (await close.count()) {
        must(await close.getAttribute('aria-disabled') === 'true', 'Close it is not off on the card');
        await close.click({ force: true });
      }
      must(status() === 'review', 'a press on Close it closed it');

      // its chat shows the same card (ORCH-7008): the same reason, Later, and no Done
      await page.setViewportSize({ width: 1280, height: 800 });
      await open('#chat/' + id);
      const inChat = page.locator('.one-chat .chat-result');
      await inChat.getByText(why).waitFor({ timeout: 15000 });
      must(await inChat.locator('[data-key="chat-result-later-' + id + '"]').count() === 1, 'the card in the chat has no Later');
      must(!(await inChat.locator('[data-key="chat-result-done-' + id + '"]').count()), 'the card in the chat offers Done on a ticket that stays open for good');
      await shot('chat', inChat);

      await page.setViewportSize({ width: 1280, height: 800 });
      await open('#ticket/' + id);
      await page.locator('[data-key="ticket-review-permanent"]').first().waitFor({ timeout: 15000 });
      must(await page.getByRole('button', { name: /^Close it/ }).first().isDisabled(), 'Close it is not off on the ticket page');
    } finally {
      try { orchAsPerson('ticket', 'status', id, 'dropped'); } catch (e) { /* closed */ }
    }
  },
};
