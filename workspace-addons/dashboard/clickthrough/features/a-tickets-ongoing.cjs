// ORCH-2581 (owner picked draft B, 30 Nov): the Tickets page has two places, Work and Ongoing. A person marks a ticket
// Keep open from its ⋯ menu, finds it under Ongoing after a reload (with "Kept open"), next to a ticket that repeats by
// itself, then takes the mark off again and the ticket is back in Work.
module.exports = {
  name: 'Tickets: Keep open puts a ticket under Ongoing, beside the repeating ones',
  covers: ['page:tickets', 'ticket.edit'],
  async run({ page, open, reload, act, must, text, orchAsPerson, addonOn, addonOff, shot }) {
    const id = (...w) => { const out = orchAsPerson(...w, '--json'); try { return JSON.parse(out).id; } catch (e) { return (out.match(/t_[a-z0-9]+/) || [])[0]; } };
    const kept = id('ticket', 'new', 'Role: Dashboard tester');
    const repeat = id('ticket', 'new', 'Role: Morning check');
    await addonOn('automation');  // a harmless script repeat, once a month, so no planned run lands in the test
    orchAsPerson('automation', 'script', 'add', 'morning-check', '--', 'echo', 'checked');
    orchAsPerson('automation', 'repeat', repeat, 'monthly 1 03:00', '--script', 'morning-check');
    const row = sel => page.locator(`[data-key="tree-${sel}"]:visible, [data-key="short-${sel}"]:visible`).first();
    // the list draws itself again while it fills in, which can close the ⋯ menu before its item is clicked: open it
    // again, as a person would, until Keep open takes the click (as a-ticket-properties does)
    const keep = async (tid, what) => {
      const item = page.locator(`[data-key="keep-open-${tid}"]:visible`).first();
      for (let i = 0; i < 5; i++) {
        if (!(await item.isVisible())) await row(tid).locator('details:not([open]) > summary.move-button').first().click({ timeout: 5000 }).catch(() => {});
        if (await item.click({ timeout: 3000 }).then(() => true, () => false)) return;
      }
      throw new Error(`${what} did not take the click:\n` + (await text()).slice(0, 600));
    };

    await open('#tickets?layout=list');
    // the Ongoing tab shows once the tickets are read (the Queue tab is there from the start)
    await page.locator('[data-key="shelf-ongoing"]').waitFor({ timeout: 15000 });
    await row(kept).waitFor({ timeout: 15000 }).catch(() => {});   // the first picture after a load can lack it
    must(await row(repeat).count() === 0, 'the repeating ticket is still among the work');
    must(await row(kept).count() === 1, 'the new ticket is not in Work');
    await act('ticket.edit', () => keep(kept, 'Keep open'));
    await page.getByText('Moved to Ongoing').first().waitFor({ timeout: 10000 });

    await reload();
    must(await row(kept).count() === 0, 'after a reload the kept ticket is still in Work');
    await page.locator('[data-key="shelf-ongoing"]').click();
    await row(kept).waitFor({ timeout: 15000 });
    const ongoing = await page.locator('#content').innerText();
    must(/Repeating/.test(ongoing) && /Kept open/.test(ongoing), 'Ongoing does not show the Repeating and Kept open groups');
    must(await row(repeat).count() === 1, 'the repeating ticket is not under Ongoing');
    await shot('ongoing-list', row(kept));
    await page.getByRole('button', { name: 'Board', exact: true }).click();
    await page.locator('[data-key="col-kept"]').waitFor({ timeout: 15000 });
    await shot('ongoing-board');
    await page.getByRole('button', { name: 'List', exact: true }).click();

    await act('ticket.edit', () => keep(kept, 'Stop keeping open'));
    await page.getByText('Moved to Work').first().waitFor({ timeout: 10000 });
    await reload();
    must(await row(kept).count() === 0, 'after Stop keeping open the ticket is still under Ongoing');
    await page.locator('[data-key="shelf-work"]').click();
    await row(kept).waitFor({ timeout: 15000 });
    await shot('work-list');
    orchAsPerson('automation', 'repeat', repeat, '--off');
    await addonOff('automation');
  },
};
