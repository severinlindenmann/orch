// ORCH-4312: Keep it as a key beyond a short New ticket text. (1) A long text (kept as note.md) that holds a token is
// refused with the offer; one click keeps the key and the ticket opens. (2) An epic whose part 2 holds a token is
// refused before anything is made; the offer sits under that part; one click makes the epic with the key. (3) The
// title of that ticket edited on the ticket page with a token in it: the box keeps the offer; one click saves it with
// [key name] and the Keys row shows the key. The value is never on the page. Its own web addresses, so its key
// names never take the ones a-ticket-keep-key expects on the shared demo server.
const TOKEN = 'Qz7Xp2mK9-vL4zR8sT-Wn5d';  // made up
const LONG = Array.from({ length: 40 }, (_, i) => `Order ${1201 + i} came in and was shipped the same day without a problem.`).join('\n')
  + `\nThe new hook is https://orders.example.com/hook?token=${TOKEN}\nPlease test it with one order.`;
module.exports = {
  name: 'Keep it as a key: long text, epic part and ticket edit',
  covers: ['ticket.edit'],
  async run({ page, open, act, must, text, shot }) {
    // (1) a long text
    await open('#new');
    let form = page.locator('.new-ticket-page');
    await form.getByPlaceholder(/What should the helper do/).fill(LONG);
    await act('ticket.new', () => form.getByRole('button', { name: 'Create ticket' }).click(), { refused: true });
    let offer = form.locator('.new-ticket-key');
    await offer.waitFor();
    must(/in its pasted text on line 41/.test(await offer.innerText()), 'the refusal names the pasted text: ' + await offer.innerText());
    must(/\[key orders-hook\]/.test(await offer.innerText()), 'the offer names the key');
    await shot('long-text-offer', offer);
    await act('ticket.new', () => offer.getByRole('button', { name: 'Keep it as a key and save' }).click());
    await page.waitForFunction(() => location.hash.startsWith('#ticket/'), null, { timeout: 20000 });
    const first = page.url().split('#ticket/')[1];
    await page.locator(`[data-key="keys-${first}"]`).waitFor({ timeout: 20000 });
    must(!(await text()).includes(TOKEN), 'the value is not on the ticket page');

    // (2) a part of an epic
    await open('#new');
    form = page.locator('.new-ticket-page');
    await form.getByPlaceholder(/What should the helper do/).fill('Shop webhook checks');
    await form.locator('.new-ticket-fold > summary').click();  // ORCH-6421: under More
    await form.getByRole('button', { name: '＋ Split into parts' }).click();
    await form.getByRole('button', { name: '＋ Add another part' }).click();
    const parts = form.locator('.new-ticket-step');
    await parts.nth(0).locator('textarea').fill('Check the order list loads in under a second');
    await parts.nth(1).locator('textarea').fill(`Send one test order to https://stock.example.com/hook?token=${TOKEN}`);
    await act('ticket.new', () => form.getByRole('button', { name: 'Create ticket' }).click(), { refused: true });
    offer = parts.nth(1).locator('.new-ticket-key');
    await offer.waitFor();
    must(/^Part 2: /.test(await offer.innerText()), 'the offer names the part: ' + await offer.innerText());
    must(/\[key stock-hook\]/.test(await offer.innerText()), 'the offer names the key for this part');
    await shot('epic-part-offer', offer);
    await act('ticket.new', () => offer.getByRole('button', { name: 'Keep it as a key and save' }).click());
    await page.waitForFunction(() => location.hash.startsWith('#ticket/'), null, { timeout: 20000 });
    const epic = page.url().split('#ticket/')[1];
    must(!(await text()).includes(TOKEN), 'the value is not on the epic page');

    // (3) the ticket's title, edited on the ticket page
    await page.locator(`[data-action="inline"][data-field="title"][data-ticket="${epic}"]`).first().click();
    const box = page.locator('input.inline-input');
    await box.fill(`Shop admin https://shop.example.com/admin?token=${TOKEN}`);
    await act('ticket.edit', () => box.press('Enter'), { refused: true });
    offer = page.locator('.ticket-key-offer');
    await offer.waitFor();
    must(/\[key shop-admin\]/.test(await offer.innerText()), 'the offer names the key: ' + await offer.innerText());
    await shot('ticket-edit-offer', offer);
    await act('ticket.edit', () => offer.getByRole('button', { name: 'Keep it as a key and save' }).click());
    await page.locator(`[data-key="keys-${epic}"]`).waitFor({ timeout: 20000 });
    must(/shop-admin/.test(await page.locator(`[data-key="keys-${epic}"]`).innerText()), 'the Keys row names the key');
    must(/\[key shop-admin\]/.test(await text()), 'the title says [key shop-admin]');
    must(!(await text()).includes(TOKEN), 'the value is not on the page');
    await shot('ticket-edit-kept', page.locator(`[data-key="keys-${epic}"]`));
  },
};
