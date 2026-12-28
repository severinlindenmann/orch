// Steps of a ticket: a person adds a step, renames it, moves it, ticks it, marks one "Won't do", reopens it, removes one.
module.exports = {
  name: 'Steps: add, rename, move, tick, won\'t do, reopen, remove',
  covers: ['check.add', 'check.edit', 'check.move', 'check.set', 'check.wont_do', 'check.reopen', 'check.remove'],
  async run({ page, open, reload, act, must, seen }) {
    // a ticket of our own, so other click-throughs keep their seeded steps
    await open('#home');
    await page.getByRole('button', { name: 'New ticket' }).first().click();
    const dlg = page.locator('.new-ticket-page');  // the New ticket page (ORCH-1037)
    await dlg.getByPlaceholder(/What should the helper do/).fill('Steps walk: print the posters');
    await act('ticket.new', () => dlg.getByRole('button', { name: 'Create ticket' }).click());
    await page.waitForFunction(() => location.hash.startsWith('#ticket/'), null, { timeout: 15000 });  // the saving moment, then the new ticket
    await open('#tickets');
    await page.getByRole('link', { name: /Steps walk: print the posters/ }).first().click();
    await page.waitForFunction(() => /^#ticket\//.test(location.hash));
    const hash = await page.evaluate(() => location.hash);
    await open(hash);
    const tasksTab = async () => { await page.getByRole('tab', { name: /^Tasks/ }).click(); };
    await tasksTab();

    const add = async t => {
      // O-12 improved: the one field to add a task is always there, under the list
      await page.getByLabel('Add a task').first().fill(t);
      await act('check.add', () => page.getByLabel('Add a task').first().press('Enter'));
    };
    await add('Choose the paper');
    await add('Send to the printer');
    await add('Pick them up');
    await reload();
    await tasksTab();
    const body = await seen(['Choose the paper', 'Send to the printer', 'Pick them up']);
    must(['Choose the paper', 'Send to the printer', 'Pick them up'].every(s => body.includes(s)), 'added steps are missing after a reload');

    const row = name => page.locator('.tasks-list > .task-row', { hasText: name }).first();  // O-12: the one compact task list
    // O-12 improved: a quiet "…" per row (a menu in the top layer); the title edits in place
    const more = name => row(name).locator('summary[aria-label^="More for "]');
    // a menu can close again while the page fills in after a reload (as in a-ticket-properties): open it until its item shows
    const pick = async (name, item) => {
      const it = row(name).getByRole('menuitem', { name: item });
      for (let i = 0; i < 4 && !(await it.isVisible()); i++) { if (!(await more(name).evaluate(s => s.parentElement.open))) await more(name).click(); await it.waitFor({ timeout: 1500 }).catch(() => {}); }
      return it;
    };

    // rename
    await row('Choose the paper').locator('.task-title-btn').click();
    const box = page.locator('.tasks-list input.task-edit');  // the row's text is in the field now
    await box.fill('Choose the glossy paper');
    await act('check.edit', () => box.press('Enter'));
    await reload();
    await tasksTab();
    must((await seen(['Choose the glossy paper'])).includes('Choose the glossy paper'), 'the new step name is gone after a reload');

    // move "Pick them up" up one place
    const up = await pick('Pick them up', 'Move up');
    await act('check.move', () => up.click());
    await reload();
    await tasksTab();
    const order = (await page.locator('.tasks-list > .task-row .task-title').allInnerTexts()).map(s => s.trim());
    must(order.indexOf('Pick them up') < order.indexOf('Send to the printer') && order.indexOf('Pick them up') >= 0, 'the moved step is not above the other one after a reload: ' + order.join(' | '));

    // tick it
    await act('check.set', () => row('Choose the glossy paper').getByRole('checkbox').click());
    await reload();
    await tasksTab();
    must((await row('Choose the glossy paper').getByRole('checkbox').getAttribute('aria-checked')) === 'true', 'the ticked step is not ticked after a reload');

    // won't do with a reason, then open again
    await (await pick('Send to the printer', "Won't do…")).click();
    const why = page.locator('.tasks-list').getByPlaceholder(/Why not\?/);
    await why.fill('We print at the office');
    await act('check.wont_do', () => why.press('Enter'));
    await reload();
    await tasksTab();
    must((await seen(["Won't do: We print at the office"])).includes("Won't do: We print at the office"), "the Won't do reason is not shown after a reload");
    const again = await pick('Send to the printer', 'Open again');
    await act('check.reopen', () => again.click());
    await reload();
    await tasksTab();
    must(!(await seen(t => !t.includes("Won't do: We print at the office"))).includes("Won't do: We print at the office"), "the step is still Won't do after Open again and a reload");

    // remove
    const gone = await pick('Pick them up', 'Remove');
    await act('check.remove', () => gone.click());
    await reload();
    await tasksTab();
    must(!(await seen(t => !t.includes('Pick them up'))).includes('Pick them up'), 'the removed step is back after a reload');
  },
};
