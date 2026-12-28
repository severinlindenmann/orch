// ORCH-3022 (owner picked draft A): a person writes a ticket whose text holds a token. Save is refused and the refusal
// offers "Keep it as a key and save"; one click keeps the value as a key for this ticket, the text says [key name] and
// the ticket opens with a Keys row. Remove takes the key away from the ticket, Undo keeps it again; after a reload the
// Keys row is still there and the value is nowhere on the page.
const TOKEN = 'Qz7Xp2mK9-vL4zR8sT-Wn5d';  // made up
module.exports = {
  name: 'New ticket: Keep it as a key, and the Keys row',
  covers: ['ticket.key'],
  async run({ page, open, reload, act, must, text }) {
    await open('#new');
    const form = page.locator('.new-ticket-page');
    await form.getByPlaceholder(/What should the helper do/).fill(
      `Test the order hook of the lunch shop.\nSend one test order to https://shop.example.com/hook?token=${TOKEN}`);
    await act('ticket.new', () => form.getByRole('button', { name: 'Create ticket' }).click(), { refused: true });
    const offer = form.locator('.new-ticket-key');
    await offer.waitFor();
    must(/so nothing was saved/.test(await offer.innerText()), 'the refusal says nothing was saved');
    must(/\[key shop-hook\]/.test(await offer.innerText()), 'the offer names the key: ' + await offer.innerText());
    await act('ticket.new', () => offer.getByRole('button', { name: 'Keep it as a key and save' }).click());
    await page.waitForFunction(() => location.hash.startsWith('#ticket/'), null, { timeout: 20000 });
    const mine = page.url().split('#ticket/')[1];
    const keys = page.locator(`[data-key="keys-${mine}"]`);
    await keys.waitFor({ timeout: 20000 });
    must(/shop-hook/.test(await keys.innerText()), 'the Keys row names the key');
    must(!(await text()).includes(TOKEN), 'the value is not on the ticket page');

    await act('ticket.key', () => page.locator(`[data-key="key-remove-shop-hook-${mine}"]`).click());
    await keys.waitFor({ state: 'detached', timeout: 15000 });
    await act('ticket.key', () => page.getByRole('button', { name: 'Undo' }).first().click());
    await keys.waitFor({ timeout: 15000 });

    await reload();
    await page.locator(`[data-key="keys-${mine}"]`).waitFor({ timeout: 20000 });
    must(!(await text()).includes(TOKEN), 'the value is not on the page after a reload');
  },
};
