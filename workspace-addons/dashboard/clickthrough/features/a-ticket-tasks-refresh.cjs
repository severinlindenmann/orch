// ORCH-2557: a new state that arrives while a task's edit field or its "…" menu is open (a helper changed the
// ticket, or the build after a click lands late) must not redraw the list under it. The person types into a task,
// a helper adds a task meanwhile, and the person types on in the same field, which keeps its text and the keyboard;
// Enter saves. The "…" menu of a task stays open, in the same place, while a helper's change comes in.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

module.exports = {
  name: 'Ticket page: an open task edit field or "…" menu survives a state refresh',
  covers: ['check.edit'],
  async run({ page, open, settle, act, must, orch }) {
    const tid = idOf(orch('ticket', 'new', 'Plan the summer fair'));
    for (const c of ['Book the square', 'Order the tents', 'Find helpers']) orch('check', 'add', tid, c);
    await page.setViewportSize({ width: 1440, height: 900 });
    await open('#ticket/' + tid + '?tab=tasks'); await settle();
    await page.locator('#ticket-panel-tasks ol.tasks-list').waitFor();
    const row = name => page.locator('#ticket-panel-tasks .task-row', { hasText: name }).first();
    const order = () => page.locator('#ticket-panel-tasks .task-row .task-title').allInnerTexts().then(a => a.map(s => s.trim()));
    // the page has drawn a state that holds this many tasks of the ticket
    const field = () => page.evaluate(() => {  // the edit field as it is now (null when it closed): no waiting for one
      const el = document.querySelector('#ticket-panel-tasks input.task-edit');
      return el && { same: el.ct2557 === 'mine', value: el.value, focused: document.activeElement === el };
    });
    const tasksShown = n => page.waitForFunction(([id, k]) => {
      /* eslint-disable no-undef */
      const t = typeof ticketOf === 'function' ? ticketOf(id) : null;
      return !!t && Array.isArray(t.checklist) && t.checklist.length === k;
      /* eslint-enable no-undef */
    }, [tid, n], { timeout: 20000 });
    const rendersAfter = async () => { await page.waitForTimeout(600); };  // a render or two follows the state

    // 1. type into a task, a helper adds a task meanwhile, type on
    await row('Order the tents').locator('.task-title-btn').click();
    const box = page.locator('#ticket-panel-tasks input.task-edit');
    await box.fill('Order the big tents');
    await box.evaluate(n => { n.ct2557 = 'mine'; });  // a property, not an attribute: only a redraw of THIS element loses it
    orch('check', 'add', tid, 'Print the flyers');
    await tasksShown(4); await rendersAfter();
    const kept = await page.evaluate(() => {
      const el = document.querySelector('#ticket-panel-tasks input.task-edit');
      return { same: el?.ct2557 === 'mine', connected: !!el?.isConnected, value: el?.value, focused: document.activeElement === el };
    });
    must(kept.same && kept.connected, 'the edit field was redrawn when the helper added a task: ' + JSON.stringify(kept));
    must(kept.value === 'Order the big tents', 'the typed text was lost in the refresh: ' + JSON.stringify(kept));
    must(kept.focused, 'the edit field lost the keyboard in the refresh');
    // ORCH-2989: fill() can leave the value selected on the Mac runner. Append deliberately;
    // keep keyboard.type() so a lost focus still fails instead of a locator restoring it.
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('End');
    await page.keyboard.type(' and chairs');
    // a second change while typing: the helper marks another task done
    orch('check', 'done', tid, 'c1', '--note', 'Square booked.');
    await page.waitForFunction(id => {
      /* eslint-disable no-undef */
      const t = ticketOf(id); return !!t && t.checklist.some(c => c.id === 'c1' && c.done);
      /* eslint-enable no-undef */
    }, tid, { timeout: 20000 });
    await rendersAfter();
    const second = await field();
    must(second?.same && second.focused && second.value === 'Order the big tents and chairs', 'the edit field did not keep its text and the keyboard through a second refresh: ' + JSON.stringify(second));
    // the rest of the list did follow the new state
    must((await order()).includes('Print the flyers'), 'the task the helper added is not shown: ' + (await order()).join(' | '));
    must(await row('Book the square').locator('.task-check.on').count() === 1, 'the task the helper marked done is not shown as done');
    // a third change: the helper removes the task above, so the rows below it move up (the page moved the edited row
    // in the document then, which took the keyboard out of the field and saved it half-typed)
    orch('check', 'remove', tid, 'c1');
    await tasksShown(3); await rendersAfter();
    const third = await field();
    must(third?.same && third.focused, 'the edit field closed, lost the keyboard or was redrawn when a task above it was removed: ' + JSON.stringify(third));
    await page.keyboard.type(' for 200');
    must((await field())?.value === 'Order the big tents and chairs for 200', 'typing after the refresh did not go into the field');
    await act('check.edit', () => box.press('Enter'));
    for (let i = 0; i < 40 && !(await order()).includes('Order the big tents and chairs for 200'); i++) await page.waitForTimeout(250);
    must((await order()).includes('Order the big tents and chairs for 200'), 'the edit typed through the refreshes was not saved: ' + (await order()).join(' | '));

    // 2. the "…" menu stays open while a helper's change comes in
    await settle(); await page.waitForTimeout(400);
    const menu = row('Find helpers').locator('details.task-menu');
    await menu.locator('summary').click();
    const pop = menu.locator('.menu-pop');
    await page.waitForFunction(() => !!document.querySelector('#ticket-panel-tasks details.task-menu[open] .menu-pop:popover-open'), null, { timeout: 5000 }).catch(() => {});
    await menu.evaluate(n => { n.ct2557 = 'menu'; });
    orch('check', 'add', tid, 'Hang the bunting');
    await tasksShown(4); await rendersAfter();
    must(await page.evaluate(() => [...document.querySelectorAll('#ticket-panel-tasks details.task-menu')].some(n => n.ct2557 === 'menu' && n.open)), 'the "…" menu closed when the helper added a task');
    orch('check', 'remove', tid, 'c2');  // the task above it: its row moves up
    await tasksShown(3); await rendersAfter();
    const still = await page.evaluate(() => {
      const d = [...document.querySelectorAll('#ticket-panel-tasks details.task-menu')].find(n => n.ct2557 === 'menu');
      const p = d?.querySelector('.menu-pop');
      return { same: !!d?.isConnected, open: !!d?.open, top: !!p && (!p.hasAttribute('popover') || p.matches(':popover-open')) };
    });
    must(still.same && still.open && still.top, 'the "…" menu closed or was redrawn when a task above it was removed: ' + JSON.stringify(still));
    const at = await Promise.all([menu.locator('summary').boundingBox(), pop.boundingBox()]);
    must(at[0] && at[1] && (Math.abs(at[1].y - (at[0].y + at[0].height)) < 24 || Math.abs(at[1].y + at[1].height - at[0].y) < 24),  // below or above its button
      'the open menu is no longer at its button: ' + JSON.stringify(at));
    must((await order()).includes('Hang the bunting') && !(await order()).includes('Order the big tents and chairs for 200'), 'the list did not follow the helper\'s changes while the menu was open: ' + (await order()).join(' | '));
    await page.keyboard.press('Escape');
  },
};
