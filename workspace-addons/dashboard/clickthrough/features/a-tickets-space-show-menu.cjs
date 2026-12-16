// ORCH-4223 (Spaces 2, draft D2 the owner approved): tickets that live in a Space are hidden on the Tickets List, Board
// and Calendar until the person ticks "Space tickets" in the Show menu. A Space ticket with a question always shows,
// with a small Space chip after its title. The tick is kept for the person (after a reload) and is undone the same way.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

module.exports = {
  name: 'Tickets: the Show menu hides Space tickets on List, Board and Calendar; a question always shows',
  covers: ['page:tickets'],
  async run({ page, open, reload, must, orch, until, shot }) {
    const space = 'Walk spaces: Fernscout Mini ' + Date.now().toString(36);
    orch('space', 'new', space, '--icon', '🔭', '--goal', 'Ship the bird camera');
    const day = new Date(Date.now() + 2 * 86400000).toISOString().slice(0, 10);
    const quiet = idOf(orch('ticket', 'new', 'Walk spaces: camera uploads a picture', '--space', space, '--due', day));
    const asks = idOf(orch('ticket', 'new', 'Walk spaces: which payment provider', '--space', space, '--due', day));
    orch('ask', asks, 'Stripe or Twint?', '--option', 'Stripe', '--option', 'Twint');
    const plain = idOf(orch('ticket', 'new', 'Walk spaces: order the cake', '--due', day));
    await page.setViewportSize({ width: 1440, height: 900 });
    await open('#tickets?layout=list');
    await until(s => [quiet, asks, plain].every(id => (s.tickets || []).some(t => t.id === id)) && (s.spaces || []).some(x => x.name === space), 'the seeded Space and tickets');
    await reload();
    const row = id => page.locator(`table tr[data-key="tree-${id}"]`);
    const search = page.getByRole('searchbox', { name: 'Search tickets' });
    await search.fill('Walk spaces');  // only this walk's rows: a busy shared server holds many tickets
    await row(plain).waitFor({ timeout: 15000 });
    await row(asks).waitFor({ timeout: 15000 });
    must(await row(quiet).count() === 0, 'a Space ticket shows before anybody ticked Space tickets');
    must(await row(asks).locator(`[data-key="space-chip-${asks}"]`).count() === 1, 'the Space ticket with a question has no Space chip');
    const chipEl = row(asks).locator(`[data-key="space-chip-${asks}"]`);
    must(await chipEl.getAttribute('title') === 'In the Space ' + space && /^🔭\s*Walk spaces/.test((await chipEl.innerText()).trim()), 'the Space chip does not name the Space: ' + await chipEl.innerText());
    must(await row(plain).locator('.space-chip').count() === 0, 'a ticket in no Space has a Space chip');
    const head = (await page.locator('table th').filter({ hasText: /match/ }).first().innerText()).trim();
    must(/^2 tickets match/.test(head), 'the head does not count the rows that show (2): ' + head);
    const label = page.locator('[data-key="show-menu-label"]');
    must(/^\d+ hidden$/.test((await label.innerText()).trim()), 'the Show menu button does not say how many it hides: ' + await label.innerText());

    // the Show menu: Space tickets unticked, one note; a tick shows them, each with its chip
    await page.locator('[data-key="show-menu-btn"]').click();
    const box = page.locator('[data-key="show-opt-spaces"]');
    await box.waitFor();
    must(!(await box.isChecked()), 'Space tickets is ticked before anybody chose it');
    must(/A Space ticket that needs you always shows\./.test(await page.locator('[data-key="show-menu"]').innerText()), 'the Show menu has no note about questions');
    await shot('show-menu');
    await box.check();
    await page.waitForFunction(() => /spaces=1/.test(location.hash), null, { timeout: 10000 });
    await row(quiet).waitFor({ timeout: 10000 });
    must(await row(quiet).locator(`[data-key="space-chip-${quiet}"]`).count() === 1, 'a shown Space ticket has no chip');
    await page.keyboard.press('Escape');
    await shot('space-tickets-shown');

    // kept for the person: the plain address opens as it was left
    await open('#tickets?layout=list');
    await reload();
    await search.fill('Walk spaces');
    await row(quiet).waitFor({ timeout: 15000 });
    // and the same tick hides them again
    await page.locator('[data-key="show-menu-btn"]').click();
    await page.locator('[data-key="show-opt-spaces"]').uncheck();
    await row(quiet).waitFor({ state: 'detached', timeout: 10000 });
    must(await row(asks).count() === 1, 'the question left the list with the other Space tickets');
    await search.fill('');

    // the Board and the Calendar leave the same ticket out
    await open('#tickets?layout=board');
    await page.locator(`[data-key="card-${asks}"]`).waitFor({ timeout: 15000 });
    must(await page.locator(`[data-key="card-${quiet}"]`).count() === 0, 'the Board shows a hidden Space ticket');
    must(await page.locator(`[data-key="card-${asks}"] .space-chip`).count() === 1, 'a Board card has no Space chip');
    await open(`#tickets?layout=calendar&cal=week&day=${day}`);
    await page.locator(`[data-key="cal-card-${plain}"], [data-key$="${plain}"]`).first().waitFor({ timeout: 15000 });
    must(await page.locator(`[data-key$="${quiet}"]`).count() === 0, 'the Calendar shows a hidden Space ticket');
    must(await page.locator(`[data-key$="${asks}"]`).count() >= 1, 'the Calendar hides a Space ticket with a question');
    await shot('calendar');
  },
};
