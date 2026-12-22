// Spaces (ORCH-4224, Spaces 3, the owner's draft D2): the person makes a space from the Spaces list and lands on its
// page; adds two tasks with the add line; ticks one done; moves the other to Later with its stage chip; opens it in
// place and writes its note; renames the space; writes the space notes on the Files tab; deletes the to-do; finishes
// the space and opens it again from the list. Every change is still there after a reload.
module.exports = {
  name: 'Spaces: new space, add, tick, stage, note, rename, notes, delete, finish and open again',
  covers: ['page:spaces', 'page:space', 'space.new', 'space.todo', 'space.done', 'space.move', 'space.edit', 'space.notes',
    'space.remove', 'space.finish', 'space.reopen'],
  async run({ page, open, reload, act, must, seen }) {
    await open('#spaces');
    await page.getByRole('button', { name: 'New space' }).first().click();
    const dlg = page.locator('dialog[open]');
    await dlg.getByPlaceholder('Summer camp 2027').fill('Summer camp 2027');
    await dlg.getByPlaceholder('What should be true when this is done?').fill('Forty children, two weeks in July');
    await act('space.new', () => dlg.getByRole('button', { name: 'Make the space' }).click());
    await page.waitForFunction(() => /^#space\/s_[a-z0-9]+$/.test(location.hash));
    const where = await page.evaluate(() => location.hash);
    await seen(['Forty children, two weeks in July']);

    // two tasks from the add line (Enter adds)
    const add = page.getByPlaceholder(/Add a task and press Enter/);
    await add.fill('Book the bus');
    await act('space.todo', () => add.press('Enter'));
    await seen(['Book the bus']);
    await add.fill('Ask the parents for the forms');
    await act('space.todo', () => add.press('Enter'));
    await seen(['Ask the parents for the forms']);

    // tick one done: it goes to the Done group
    await act('space.done', () => page.getByRole('checkbox', { name: /Book the bus/ }).check());
    await reload();
    const done = page.locator('details.plan-done');
    await done.locator(':scope > summary').click();
    must((await done.innerText()).includes('Book the bus'), 'the ticked to-do is not in the Done group after a reload');

    // the stage chip moves the other one to Later
    const row = page.locator('li.plan-row', { hasText: 'Ask the parents for the forms' });
    await row.locator('.stage-chip > summary').click();
    await act('space.move', () => row.getByRole('menuitem', { name: 'Later' }).click());
    await reload();
    const later = page.locator('section.plan-stage', { has: page.locator('h3', { hasText: 'Later' }) });
    must((await later.innerText()).includes('Ask the parents for the forms'), 'the to-do is not under Later after a reload');

    // open it in place and write its note (saved when the box is left)
    await page.getByRole('button', { name: 'Ask the parents for the forms', exact: true }).click();
    const note = page.locator('textarea[data-sp-note]');
    await note.fill('Forms are on the school website.');
    await act('space.todo', () => note.evaluate(n => n.blur()));
    await reload();
    await page.getByRole('button', { name: 'Ask the parents for the forms', exact: true }).click();
    must(await page.locator('textarea[data-sp-note]').inputValue() === 'Forms are on the school website.', 'the note is gone after a reload');

    // rename the space from its ⋯ menu
    await page.getByLabel('More for this space').click();
    await page.getByRole('menuitem', { name: 'Change name, goal or end' }).click();
    const edit = page.locator('dialog[open]');
    await edit.getByLabel('Name').fill('Summer camp July 2027');
    await act('space.edit', () => edit.getByRole('button', { name: 'Save' }).click());
    await seen(['Summer camp July 2027']);

    // the space notes on the Files tab
    await page.getByRole('tab', { name: /Files/ }).click();
    await page.waitForFunction(() => location.hash.endsWith('/files'));
    await page.locator('.space-notes-fold > summary').click();  // ORCH-4511: the notes fold to one line
    const notes = page.locator('textarea[data-sp-notes]');
    await notes.fill('Two children need gluten-free food.');
    await act('space.notes', () => notes.evaluate(n => n.blur()));
    await reload();
    must((await page.locator('.space-notes-fold > summary').innerText()).includes('Two children need gluten-free food.'), 'the folded notes do not show the new words');
    must(await page.locator('textarea[data-sp-notes]').inputValue() === 'Two children need gluten-free food.', 'the space notes are gone after a reload');

    // delete the to-do from its ⋯ menu
    await open(where);
    await page.getByLabel('More for Ask the parents for the forms').click();
    await act('space.remove', () => page.getByRole('menuitem', { name: /Delete the to-do/ }).click());
    await reload();
    must(!(await page.locator('.plan-stage').allInnerTexts()).join(' ').includes('Ask the parents for the forms'), 'the deleted to-do is still in the plan');

    // finish the space, then open it again from the list
    await page.getByLabel('More for this space').click();
    await page.getByRole('menuitem', { name: 'Finish space' }).click();
    await act('space.finish', () => page.locator('dialog[open]').getByRole('button', { name: 'Finish space' }).click());
    await open('#spaces');
    await reload();
    const fin = page.locator('.space-fin-row', { hasText: 'Summer camp July 2027' });
    await fin.waitFor();
    await act('space.reopen', () => fin.getByRole('button', { name: 'Open again' }).click());
    await reload();
    must(await page.locator('.space-card', { hasText: 'Summer camp July 2027' }).count() === 1, 'the space opened again is not back on the list');
  },
};
