// ORCH-5463: an answer on Review that orch refuses must not cost the person the words they typed. A comment over 8 KB
// is refused when the Undo time ends ("A note is at most 8 KB."): the card comes back, and its comment box still holds
// every word, so the person shortens it and sends again. Before, the box came back empty.
module.exports = {
  name: 'A refused answer on Review keeps the typed words',
  covers: ['review.answer', 'page:review'],
  async run({ page, open, reload, act, must, text, shot }) {
    const title = 'Check the summer flyer';
    await open('#home');
    await page.getByRole('button', { name: 'New ticket' }).first().click();
    const dlg = page.locator('.new-ticket-page');
    await dlg.getByPlaceholder(/What should the helper do/).fill(title);
    await act('ticket.new', () => dlg.getByRole('button', { name: 'Create ticket' }).click());
    await page.waitForFunction(() => location.hash.startsWith('#ticket/'), null, { timeout: 15000 });
    await open('#tickets');
    await page.getByText(title).first().click();
    await page.getByRole('button', { name: 'Change title' }).waitFor();
    await page.locator('summary[data-key^="ticket-actions-"]').click();
    await act('ticket.patch', () => page.getByRole('menuitemradio', { name: 'Review', exact: true }).click());
    const tid = decodeURIComponent(/#ticket\/([^/?&]+)/.exec(page.url())[1]);
    await open('#review?card=' + encodeURIComponent('core:review:' + tid));
    await page.locator('.swipe-card', { hasText: title }).first().waitFor();
    await page.getByRole('button', { name: /^Keep working/ }).first().click();
    let sheet = page.locator('.swipe-sheet');
    await sheet.waitFor();
    const short = 'The headline is too long and the price is hard to find.';
    const long = (short + ' Please also check every page of the flyer for the same two things. ').repeat(84);  // about 10 KB
    await sheet.getByLabel('What should change').fill(long);
    // held 6 s for Undo, then sent and refused: too long
    await act('review.answer', () => sheet.getByRole('button', { name: /^Keep working/ }).last().click(), { refused: true });
    await page.getByText(/A note is at most 8 KB\./).first().waitFor({ timeout: 15000 });
    const said = await page.getByText(/A note is at most 8 KB\. Your words are kept\./).count();  // the message is outside the page body
    // the card waits again in the list (the stack went on to the next card meanwhile): open it
    await page.locator('[data-review-row]:visible', { hasText: title }).first().click();
    await page.locator('.swipe-card', { hasText: title }).first().waitFor({ timeout: 15000 });
    await shot('card-back');
    await page.getByRole('button', { name: /^Keep working/ }).first().click();
    sheet = page.locator('.swipe-sheet');
    await sheet.waitFor();
    const field = sheet.getByLabel('What should change');
    const kept = await field.inputValue();
    await shot('box-again');
    must(kept === long.trim() || kept === long, `the comment box came back with ${kept.length} of ${long.length} characters`);
    must(said > 0, 'the message does not say the words are kept');
    // shortened, it goes through and the words are on the ticket
    await field.fill(short);
    await act('review.answer', () => sheet.getByRole('button', { name: /^Keep working/ }).last().click());
    await open('#ticket/' + tid);
    await reload();
    must((await text()).includes(short), 'the shortened words are not on the ticket');
  },
};
