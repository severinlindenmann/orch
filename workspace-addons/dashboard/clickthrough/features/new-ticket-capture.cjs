// ORCH-1852 capture first, with the one button of ORCH-6421: on #new the text box has the focus; under the request sits
// Create ticket with one line saying what happens next (what it costs stands beside Start now on the set-up view). Text left on the page comes back; a refused
// save keeps it, and pressing Create ticket again makes exactly one ticket. No plan comes back here (the stand-in helper
// gives none), so the ticket keeps the person's words; Wait keeps it in Backlog (without a plan it starts all the same, new-ticket-setup.cjs).
module.exports = {
  name: 'New ticket: write one sentence, create it, Wait keeps it in Backlog',
  covers: ['ticket.new', 'page:new'],
  async run({ page, open, reload, act, must, text, shot, seen }) {
    const wish = 'Spring campaign: one email to the newsletter list';
    await open('#new');
    const form = page.locator('.new-ticket-page');
    const box = form.getByPlaceholder(/What should the helper do/);
    must(await box.evaluate(el => el === document.activeElement), 'the text box does not have the focus on New ticket');
    const save = form.getByRole('button', { name: 'Create ticket' });
    must(/primary/.test(await save.getAttribute('class')), 'Create ticket is not the filled button');
    must(await form.getByRole('button', { name: /^(Save ticket|Start now)$/ }).count() === 0, 'there is a second button to choose from');
    const words = (await form.locator('.new-ticket-what').allInnerTexts()).join(' ');
    must(/orch sets it up and starts it\./.test(words), 'the line under the button does not say what happens next: ' + words);
    const order = await form.evaluate(f => {
      const r = s => f.querySelector(s).getBoundingClientRect();
      return [r('.new-ticket-text').bottom, r('.new-ticket-buttons [type=submit]').top, r('.new-ticket-buttons [type=submit]').bottom, innerHeight];
    });
    must(order[1] >= order[0] && order[2] <= order[3], 'Create ticket is not under the request in the first screen');
    await shot('new-ticket', save);

    // Text left on the page comes back on the next New ticket.
    await box.fill(wish);
    await open('#tickets');
    await open('#new');
    must((await box.inputValue()) === wish, 'the unsent text did not come back');
    must(await form.getByText('Your unsent text from before is back.').isVisible(), 'the page does not say the text came back');

    // Keyboard: Tab from the text box reaches Create ticket; picture of the focus on the main action.
    await box.focus();
    for (let i = 0; i < 12 && !(await save.evaluate(el => el === document.activeElement)); i++) await page.keyboard.press('Tab');
    must(await save.evaluate(el => el === document.activeElement), 'Create ticket cannot be reached with Tab');
    await shot('focus-save', save);

    // The first save is refused: the reason shows, the text stays, nothing was made.
    let refuse = true;
    await page.route(/\/api\/act$/, route => {
      if (refuse && route.request().headers()['x-orch-op'] === 'ticket.new') {
        refuse = false;
        return route.fulfill({ status: 409, contentType: 'text/plain', body: 'The folder is busy. Press Create ticket again.' });
      }
      return route.fallback();
    });
    await act('ticket.new', () => save.click(), { refused: true });
    await seen(['The folder is busy. Press Create ticket again.']);
    must((await box.inputValue()) === wish, 'the text was lost after a refused save');
    await shot('save-refused', save);

    // Again, with the keyboard (Cmd or Ctrl + Enter): one ticket, still in Backlog.
    await box.focus();
    await act('ticket.new', () => page.keyboard.press(process.platform === 'darwin' ? 'Meta+Enter' : 'Control+Enter'));
    await page.unroute(/\/api\/act$/);
    await page.waitForFunction(() => location.hash.startsWith('#ticket/'), null, { timeout: 15000 });
    const id = await page.evaluate(() => location.hash.slice('#ticket/'.length));
    const st = await page.evaluate(async () => (await fetch('/api/state', { cache: 'no-store' })).json());
    const made = (st.tickets || []).filter(t => t.title === wish);
    must(made.length === 1, `pressing it again made ${made.length} tickets, not one`);
    must(made[0].id === id && made[0].status === 'open' && !made[0].started, 'Create ticket started the helper or left Backlog');
    await act('ticket.choices', () => page.locator('[data-key="setup-wait"]').click());
    await reload();
    must((await text()).includes(wish), 'the saved ticket is not shown after a reload');
    must(await page.locator('.setup-bar[data-phase="waiting"]').count() === 1, 'the ticket does not wait after Wait and a reload');
  },
};
