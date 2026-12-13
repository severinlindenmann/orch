// Home A (ORCH-3902; was ORCH-1849 / O-01 D's Finished card): what was done today is one row, "N tickets done today ·
// Last: <title>, <time>", on the phone and on the desktop; it opens the Tickets list of today's done tickets.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

module.exports = {
  name: 'Home: one row says the tickets done today and the last one',
  covers: ['page:home'],
  async run({ page, open, reload, must, orch, orchAsPerson, shot }) {
    const id = idOf(orch('ticket', 'new', 'Monthly sales report for November'));
    orch('check', 'add', id, 'Collect the numbers');
    orch('check', 'done', id, 'c1', '--summary', 'Sales up 5% on October.', '--note', 'From the shop export.');
    orchAsPerson('ticket', 'status', id, 'done');  // a person closes it (a helper's done goes to Review)
    const row = page.locator('[data-key="done-today"]');
    for (const [width, height] of [[390, 844], [1440, 800]]) {
      await page.setViewportSize({ width, height });
      await open('#home');
      await reload();
      await page.waitForFunction(() => /Last: Monthly sales report for November/.test(document.querySelector('[data-key="done-today"]')?.innerText || ''), null, { timeout: 15000 });
      const said = await row.innerText();
      must(/\d+ tickets? done today/.test(said), `at ${width} the row does not say how many were done today: ` + said);
      must(!/Sales up 5% on October/.test(await page.locator('main').innerText()), `at ${width} Home repeats a finished result (the ticket page has it)`);
      const box = await row.boundingBox();
      must(box && box.x + box.width <= width + 1, `at ${width} the done row runs past the right edge`);
      await shot('done-today-' + width, row);
    }
    await row.click();
    await page.waitForFunction(() => location.hash.startsWith('#tickets?view=done-today'), null, { timeout: 10000 });
    await page.setViewportSize({ width: 1280, height: 900 });
  },
};
