// ORCH-4500 (owner picked F for the place and C's line, 18 Dec): with an open space the New ticket page has a Space card under More
// (Automatic, No space, the spaces). Automatic puts a ticket in the one space it clearly fits; its page then says
// "Added to the space X." once under the title, with Undo, which takes it out of the space. A space picked by hand
// goes in without the line; No space stays out.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

module.exports = {
  name: 'New ticket: the Space card, Automatic puts it in the fitting space, Undo takes it out',
  covers: ['page:new'],
  async run({ page, open, must, orch, until, shot }) {
    const stamp = Date.now().toString(36);
    const name = 'Walk aviary ' + stamp;
    const sid = JSON.parse(orch('space', 'new', name, '--icon', '🐦', '--goal', 'Zebrafinch aviary repairs ' + stamp, '--json')).space.id;
    idOf(orch('ticket', 'new', 'Walk aviary: order zebrafinch seed ' + stamp, '--space', name));
    await page.setViewportSize({ width: 1280, height: 900 });
    await open('#tickets');
    await until(s => (s.spaces || []).some(x => x.name === name), 'the seeded space');
    await open('#new');
    const form = page.locator('.new-ticket-page');
    const card = form.locator('.new-ticket-space');
    // ORCH-6543: one card, also with a space: the two-column layout of the old form cut it apart (no edge under the text, none above the button)
    const cut = await form.evaluate(f => { const a = f.querySelector('.new-ticket-main').getBoundingClientRect(), b = f.querySelector('.new-ticket-go').getBoundingClientRect(); return Math.abs(a.bottom - b.top) > 1 || Math.abs(a.left - b.left) > 1; });
    must(!cut, 'Create ticket does not stand in the card right under the text');
    const more = async () => { await form.locator('.new-ticket-fold > summary').click(); await card.waitFor({ timeout: 15000 }); };  // ORCH-6421: under More
    await more();
    const pick = card.locator('select[name="space"]');
    must(await pick.inputValue() === 'auto', 'the Space card does not start on Automatic');
    must(/orch adds it when one space clearly fits\./.test(await card.innerText()), 'the Space card has no hint for Automatic');
    const under = await form.evaluate(f => f.querySelector('.new-ticket-space').getBoundingClientRect().top >= f.querySelector('.new-ticket-text').getBoundingClientRect().bottom);
    must(under, 'the Space card is not under the text');
    await shot('space-card');

    // ORCH-6148: opened from a space's page it still starts on Automatic, never on that space
    await open('#space/' + sid);
    await page.locator('.space-head').waitFor({ timeout: 15000 });
    await page.locator('#new-ticket').click();
    await more();
    await shot('space-card-from-space');
    must(await pick.inputValue() === 'auto', 'opened from a space, the Space card preselects that space');

    // Automatic: the text clearly fits the seeded space
    await form.getByPlaceholder(/What should the helper do/).fill('Repair the zebrafinch aviary door ' + stamp);
    await form.getByRole('button', { name: 'Create ticket' }).click();
    const line = page.locator('[data-key="space-added"]');
    await line.waitFor({ timeout: 20000 });
    must((await line.innerText()).includes('Added to the space ' + name + '.'), 'the ticket does not say which space it went in: ' + await line.innerText());
    const tid = (/#t\/(t_[a-z0-9]+)/.exec(page.url()) || /(t_[a-z0-9]{6,16})/.exec(page.url()) || [])[1];
    must(tid, 'Save did not open the new ticket: ' + page.url());
    await until(s => (s.tickets || []).some(t => t.id === tid && t.space), 'the new ticket in its space');
    await shot('space-added');

    // Undo takes it out of the space and says so
    await line.getByRole('button', { name: 'Undo' }).click();
    await until(s => (s.tickets || []).some(t => t.id === tid && !t.space), 'the ticket out of the space');
    await page.waitForFunction(() => /Taken out of the space\./.test(document.querySelector('[data-key="space-added"]')?.textContent || ''), null, { timeout: 10000 });
    await shot('space-undone');

    // No space: the ticket stays out and the page shows no line
    await open('#new');
    await more();
    await form.locator('.new-ticket-space select[name="space"]').selectOption('');
    await form.getByPlaceholder(/What should the helper do/).fill('Fix the zebrafinch aviary lock ' + stamp);
    await form.getByRole('button', { name: 'Create ticket' }).click();
    await page.waitForFunction(() => /t_[a-z0-9]{6,16}/.test(location.hash), null, { timeout: 20000 });
    const other = (/(t_[a-z0-9]{6,16})/.exec(page.url()) || [])[1];
    await until(s => (s.tickets || []).some(t => t.id === other), 'the second ticket');
    await until(s => (s.tickets || []).some(t => t.id === other && !t.space), 'the No space ticket out of every space');
    must(await page.locator('[data-key="space-added"]').count() === 0, 'a ticket saved with No space says it was added to a space');

    // the phone: the card sits under the text, under More
    await page.setViewportSize({ width: 390, height: 844 });
    await open('#new');
    await more();
    const phone = await form.evaluate(f => {
      const sp = f.querySelector('.new-ticket-space').getBoundingClientRect();
      return sp.top >= f.querySelector('.new-ticket-text').getBoundingClientRect().bottom && sp.left >= 0 && sp.right <= innerWidth;
    });
    must(phone, 'on the phone the Space card is not under the text, inside the screen');
    await shot('space-card-phone');
  },
};
