// ORCH-4383 (owner picked look A): the sandbox stopped the helper at a folder and an address. Both stand on one card at
// the top of the ticket. A folder that is not there offers Check again; Allow for this ticket on the address moves it to
// "Allowed for this ticket", also after a reload; Take back ends it. The helper itself cannot allow anything.
module.exports = {
  name: 'Ticket: Allow for this ticket, Take back',
  covers: ['answer', 'answer.take_back'],
  async run({ page, open, reload, act, must, orch, orchAsPerson }) {
    const id = JSON.parse(orchAsPerson('ticket', 'new', 'Add photos of the new shop', '--json')).id;
    orchAsPerson('config', 'set', 'sandbox.network', 'list');
    orchAsPerson('config', 'set', 'sandbox.mode', 'on');
    try {
      orch('ask', id, 'Two photos of the new shop for the first page.', '--folder', '~/No such folder/Shop photos');
      orch('ask', id, 'The shop keeps its cover pictures there.', '--address', 'photos.example.com');
      let refused = false;
      try { orch('answer', id, 'q2', 'Allow for this ticket', '--via', 'dashboard', '--by', 'human:anna'); } catch (_) { refused = true; }
      must(refused, 'a helper cannot answer it, whatever name it gives');

      await open('#ticket/' + id);
      const card = page.locator(`section[data-key="sandbox-ask-${id}"]`);
      await card.waitFor({ timeout: 20000 });
      must(/May your helper use these for this ticket\?/.test(await card.innerText()), 'one card asks for both');
      const folder = card.locator('[data-key="sandbox-q1"]'), address = card.locator('[data-key="sandbox-q2"]');
      must(/can’t find this folder/.test(await folder.innerText()), 'the folder that is not there says so');
      await folder.getByRole('button', { name: 'Check again' }).click();
      must(await folder.getByRole('button', { name: 'Allow for this ticket' }).count() === 0, 'a missing folder cannot be allowed');
      await act('answer', () => folder.getByRole('button', { name: 'Don’t allow' }).click());
      await folder.waitFor({ state: 'detached', timeout: 15000 });

      await act('answer', () => address.getByRole('button', { name: 'Allow for this ticket' }).click());
      const held = page.locator(`[data-key="sandbox-allowed-${id}"]`);
      await held.waitFor({ timeout: 15000 });
      await card.waitFor({ state: 'detached', timeout: 15000 });
      await reload();
      await held.waitFor({ timeout: 20000 });
      must(/photos\.example\.com/.test(await held.innerText()), 'what is allowed stands after a reload');
      await act('answer.take_back', () => held.getByRole('button', { name: 'Take back' }).click());
      await held.waitFor({ state: 'detached', timeout: 15000 });
      await reload();
      await page.locator(`[data-key="ticket-page-${id}"]`).waitFor({ timeout: 20000 });
      must(await held.count() === 0, 'taken back stays taken back');
    } finally {
      orchAsPerson('config', 'set', 'sandbox.mode', 'off');
      orchAsPerson('config', 'set', 'sandbox.network', 'open');
    }
  },
};
