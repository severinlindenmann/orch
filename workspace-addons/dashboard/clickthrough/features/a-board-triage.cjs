// A person puts a tile one place lower in the Backlog row of the board (ORCH-576: status rows), and starts a triage of the Backlog:
// after a reload the order is kept; Triage now moves a finished ticket to Review by rule and Undo puts it back (ORCH-4983);
// Start triage (a helper, one fold below) opens the new Triage ticket, which is still there after a reload.
module.exports = {
  name: 'Tickets: reorder a board card, triage by rule and undo, start triage',
  covers: ['ticket.order', 'triage.run', 'triage.undo', 'triage.start', 'page:tickets'],
  async run({ page, open, reload, act, must, text, orch, shot }) {
    await open('#tickets');
    await page.getByRole('button', { name: 'Board', exact: true }).click();
    const firstCard = () => page.locator('.status-row[data-status=open] summary[aria-label$="to another column"]').first();
    const before = await firstCard().getAttribute('aria-label');
    await firstCard().click();
    await act('ticket.order', () => page.locator('.status-row[data-status=open] details[open]').getByRole('menuitem', { name: 'Move down' }).click());
    await reload();
    await page.getByRole('button', { name: 'Board', exact: true }).click();
    must(await firstCard().getAttribute('aria-label') !== before, 'the card is back in its old place after a reload');

    await open('#tickets');
    // a ticket whose only step is done but that is still in To do: the rule moves it to Review
    const made = JSON.parse(orch('ticket', 'new', 'Order the name badges', '--json')).id;
    orch('check', 'add', made, 'Order them'); orch('check', 'done', made, 'c1', '--note', 'Ordered 30');
    orch('ticket', 'status', made, 'ready');
    const status = () => JSON.parse(orch('ticket', 'show', made, '--json')).status;
    await reload();
    const menu = page.locator('summary', { hasText: 'Triage' }).first();
    // ORCH-4959: on a phone the whole menu is inside the screen
    const size = page.viewportSize(), pop = page.locator('[data-key=triage] > .menu-pop');
    for (const width of [390, 320]) {
      await page.setViewportSize({ width, height: 844 });
      await menu.click();
      await page.locator('[data-key=triage-row-steps_done]').waitFor();
      await page.waitForTimeout(400);
      const box = await pop.boundingBox();
      must(box && box.x >= 0 && box.x + box.width <= width, 'the Triage menu is not inside the screen at ' + width + ': ' + JSON.stringify(box));
      if (width === 390) await shot('triage');
      await menu.click();
    }
    await page.setViewportSize(size);
    await menu.click();
    await page.locator('[data-key=triage-row-steps_done]').waitFor();
    await act('triage.run', () => page.locator('[data-key=triage-run]').click());
    must(status() === 'review', 'Triage now did not move the finished ticket to Review');
    await act('triage.undo', () => page.locator('[data-key=triage-undo]').click());
    must(status() === 'ready', 'Undo did not put the ticket back in To do');
    await page.locator('[data-key=triage-helper] > summary').click();
    await page.locator('[data-key=triage-lane-needs-you]').uncheck();
    await act('triage.start', () => page.locator('[data-key=triage-start]').click());
    // ORCH-1096: the new Triage ticket opens at once (its helper starts there), not after the helper has started
    await page.waitForFunction(() => location.hash.startsWith('#ticket/'), null, { timeout: 10000 }).catch(() => {});
    must((await page.evaluate(() => location.hash)).startsWith('#ticket/'), 'Start triage did not open the new Triage ticket');
    await open('#tickets');
    must(/Triage \d+ \w+/.test(await text()), 'no Triage ticket on the board after a reload');
  },
};
