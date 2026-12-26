// ORCH-4223 (Spaces 2, draft D2 the owner approved): tickets that live in a Space are hidden on the Tickets List, Board
// and Calendar until the person ticks "Space tickets" in the Show menu; ORCH-4412: one with a question too (it waits in
// its Space's Review). A shown Space ticket has a small Space chip after its title. The tick is kept for the person (after a reload) and is undone the same way.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

module.exports = {
  name: 'Tickets: the Show menu hides Space tickets on List, Board and Calendar, one with a question too',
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
    must(await row(quiet).count() === 0, 'a Space ticket shows before anybody ticked Space tickets');
    must(await row(asks).count() === 0, 'a Space ticket with a question shows before anybody ticked Space tickets');
    must(await row(plain).locator('.space-chip').count() === 0, 'a ticket in no Space has a Space chip');
    const head = (await page.locator('table th').filter({ hasText: /match/ }).first().innerText()).trim();
    must(/^1 ticket matches/.test(head), 'the head does not count the rows that show (1): ' + head);
    const label = page.locator('[data-key="show-menu-label"]');
    must(/^\d+ hidden$/.test((await label.innerText()).trim()), 'the Show menu button does not say how many it hides: ' + await label.innerText());

    // the Show menu: Space tickets unticked, one note; a tick shows them, each with its chip
    await page.locator('[data-key="show-menu-btn"]').click();
    const box = page.locator('[data-key="show-opt-spaces"]');
    await box.waitFor();
    must(!(await box.isChecked()), 'Space tickets is ticked before anybody chose it');
    must(/Their questions wait in their Space\u2019s Review\./.test(await page.locator('[data-key="show-menu"]').innerText()), 'the Show menu has no note about questions');
    await shot('show-menu');
    await box.check();
    await page.waitForFunction(() => /spaces=1/.test(location.hash), null, { timeout: 10000 });
    await row(quiet).waitFor({ timeout: 10000 });
    must(await row(quiet).locator(`[data-key="space-chip-${quiet}"]`).count() === 1, 'a shown Space ticket has no chip');
    const chipEl = row(asks).locator(`[data-key="space-chip-${asks}"]`);
    must(await chipEl.getAttribute('title') === 'In the Space ' + space && /^🔭\s*Walk spaces/.test((await chipEl.innerText()).trim()), 'the Space chip does not name the Space: ' + await chipEl.innerText());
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
    must(await row(asks).count() === 0, 'the question stays in the list without the other Space tickets');
    await search.fill('');

    // the Board and the Calendar leave the same ticket out
    await open('#tickets?layout=board');
    await page.locator(`[data-key="card-${plain}"]`).waitFor({ timeout: 15000 });
    must(await page.locator(`[data-key="card-${quiet}"]`).count() === 0, 'the Board shows a hidden Space ticket');
    must(await page.locator(`[data-key="card-${asks}"]`).count() === 0, 'the Board shows a Space ticket with a question');
    await open(`#tickets?layout=calendar&cal=week&day=${day}`);
    await page.locator(`[data-key="cal-card-${plain}"], [data-key$="${plain}"]`).first().waitFor({ timeout: 15000 });
    must(await page.locator(`[data-key$="${quiet}"]`).count() === 0, 'the Calendar shows a hidden Space ticket');
    must(await page.locator(`[data-key$="${asks}"]`).count() === 0, 'the Calendar shows a Space ticket with a question');
    await shot('calendar');

    // on a phone the same ticks are in the Filter menu (ORCH-4802); it lies on the screen under its button and its tick
    // can be pressed (ORCH-5733)
    for (const width of [390, 600]) {
      await page.setViewportSize({ width, height: 844 });
      await open('#tickets?layout=list');
      const btn = page.locator('[data-key="phone-filter-btn"]');
      await btn.click();
      const tick = page.locator('[data-key="phone-show-opt-spaces"]');
      await tick.waitFor();
      const pop = await page.locator('[data-key="phone-filter"] > .show-pop').boundingBox();
      const b = await btn.boundingBox();
      must(pop.x >= 0 && pop.x + pop.width <= width, `at ${width} px the Filter menu leaves the screen: ${Math.round(pop.x)} to ${Math.round(pop.x + pop.width)} px`);
      must(pop.y >= b.y + b.height - 1 && pop.y <= b.y + b.height + 16, `at ${width} px the Filter menu is not under its button: menu top ${Math.round(pop.y)}, button bottom ${Math.round(b.y + b.height)}`);
      const t = await tick.boundingBox();
      must(t.x >= 0 && t.x + t.width <= width, `at ${width} px the tick Space tickets is off the screen: ${Math.round(t.x)} px`);
      await shot('filter-menu-phone-' + width);
      // it moves with its button when the page is scrolled
      await page.setViewportSize({ width, height: 420 });
      await page.evaluate(() => window.scrollBy(0, 60));
      const moved = await page.evaluate(() => {
        const at = sel => document.querySelector(sel).getBoundingClientRect();
        return { y: window.scrollY, gap: at('[data-key="phone-filter"] > .show-pop').top - at('[data-key="phone-filter-btn"]').bottom };
      });
      must(moved.y > 0, `at ${width} px the page does not scroll, so the menu's place is not checked`);
      must(moved.gap >= -1 && moved.gap <= 16, `at ${width} px the Filter menu stays behind when the page scrolls: ${Math.round(moved.gap)} px from its button`);
      await page.keyboard.press('Escape');
      must(!(await tick.isVisible()), `at ${width} px Escape does not close the Filter menu`);
    }
  },
};
