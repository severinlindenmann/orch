// New ticket from Home: the New ticket page (#new, ORCH-1037), write what needs doing, "Create
// ticket" (ORCH-6421: the one button), then the new ticket's page; reload, the ticket is in the list.
module.exports = {
  name: 'New ticket: write it, press Create ticket, find it in the list',
  covers: ['ticket.new', 'page:home', 'page:new', 'page:tickets'],
  async run({ page, open, reload, act, must, text }) {
    await open('#home');
    await page.getByRole('button', { name: 'New ticket' }).first().click();
    await page.waitForFunction(() => location.hash === '#new');
    await reload();  // the address alone opens the page too
    const form = page.locator('.new-ticket-page');
    await form.getByPlaceholder(/What should the helper do/).fill('Order the cake for Friday');
    // the one button sits under the request in its column, in the first screen, with the line that says what happens next
    const box = await form.getByPlaceholder(/What should the helper do/).boundingBox();
    const save = await form.getByRole('button', { name: 'Create ticket' }).boundingBox();
    const under = save.y >= box.y + box.height && save.x < box.x + box.width;
    must(save.y + save.height <= page.viewportSize().height && under, 'Create ticket is not under the request in the first screen');
    must(await form.getByRole('button', { name: 'Start now' }).count() === 0, 'a second button to choose from is back');
    must((await text()).includes('orch sets it up and starts it.'), 'the page does not say what happens next');
    await act('ticket.new', () => form.getByRole('button', { name: 'Create ticket' }).click());
    await page.waitForFunction(() => location.hash.startsWith('#ticket/'), null, { timeout: 15000 });
    must((await text()).includes('Order the cake for Friday'), 'the new ticket page did not open after saving');
    await open('#tickets');
    await reload();
    must((await text()).includes('Order the cake for Friday'), 'the new ticket is not in the list after a reload');
  },
};
