// Tickets list: pick several (ORCH-2034). A person ticks two rows, the bar says "2 selected", Status > To do moves
// both, Priority > High sets both, Clear takes the bar away; after a reload both tickets still show what was set.
// ORCH-5117: the same by keyboard with 40 more tickets in the list: from a ticked row the bar is at most 3 Tab presses
// away, Escape clears the ticks and the keyboard is back on the row.
const STATE = /\/api\/state(\?.*)?$/;
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

module.exports = {
  name: 'Tickets list: pick several, set status and priority',
  covers: ['page:tickets', 'ticket.patch', 'ticket.edit'],
  async run({ page, open, reload, act, must, orch, until, shot }) {
    const a = idOf(orch('ticket', 'new', 'Order the bulk napkins'));
    const b = idOf(orch('ticket', 'new', 'Order the bulk plates'));
    must(a && b, 'the seed tickets were not made');
    await open('#tickets');
    await until(s => [a, b].every(id => JSON.stringify(s.tickets || []).includes(id)), 'the new tickets');
    await open('#tickets');
    await page.getByRole('button', { name: 'List' }).first().click();  // an earlier click-through may have left the Board on

    await page.getByRole('checkbox', { name: 'Select Order the bulk napkins' }).check();
    await page.getByRole('checkbox', { name: 'Select Order the bulk plates' }).check();
    const bar = page.locator('[data-key="ticket-bulk"]');
    await bar.waitFor();
    must((await bar.innerText()).includes('2 selected'), 'the bar does not say 2 selected: ' + await bar.innerText());

    // Status: one click moves both; the bar stays for the next change
    await bar.locator('[data-key="bulk-status"] > summary').click();
    await act('ticket.patch', () => bar.locator('[data-key="bulk-status-ready"]').click());
    await page.waitForFunction(() => !document.querySelector('[data-key="ticket-bulk"][aria-busy]'), null, { timeout: 30000 });

    // Priority: same path as the ticket page (ticket.edit)
    await bar.locator('[data-key="bulk-priority"] > summary').click();
    await act('ticket.edit', () => bar.locator('[data-key="bulk-priority-high"]').click());
    await page.waitForFunction(() => !document.querySelector('[data-key="ticket-bulk"][aria-busy]'), null, { timeout: 30000 });

    await bar.getByRole('button', { name: 'Clear' }).click();
    must(!(await bar.count()), 'Clear does not take the bar away');

    await reload();
    for (const id of [a, b]) {
      const t = JSON.parse(orch('ticket', 'show', id, '--json'));
      must(t.status === 'ready', `${t.title} is ${t.status}, not To do`);
      must(t.priority === 'high', `${t.title} has priority ${t.priority}, not High`);
    }

    // Keyboard, with 40 more tickets in the page's own copy of the state (none is written to the workspace); over three
    // statuses, because a group draws its first 20 rows only. Always the whole state, never only what changed.
    await page.route(STATE, async route => {
      const res = await route.fetch({ url: route.request().url().split('?')[0] });
      if (res.status() !== 200) return route.fulfill({ response: res });
      const s = await res.json(), one = (s.tickets || []).find(t => t.id === a);
      if (one) s.tickets.push(...Array.from({ length: 40 }, (_, i) => ({ ...one, id: 't_bulkpad' + i, key: 'PAD-' + (i + 1), title: 'Bulk filler ' + (i + 1), status: ['ready', 'open', 'active'][i % 3] })));
      return route.fulfill({ response: res, json: s });
    });
    await reload();
    await page.waitForFunction(() => document.querySelectorAll('tr.ticket-row').length >= 40, null, { timeout: 10000 });
    const box = page.getByRole('checkbox', { name: 'Select Order the bulk napkins' });
    const inBar = () => page.evaluate(() => !!document.activeElement.closest('[data-key="ticket-bulk"]'));
    const onRow = () => box.evaluate(n => n === document.activeElement);
    await box.focus();
    await page.keyboard.press('Space');
    await bar.waitFor();
    let tabs = 0;
    while (!(await inBar()) && tabs < 3) {
      await page.keyboard.press('Tab'); tabs++;
      if ((await page.evaluate(() => document.activeElement.textContent)) === 'Change 1 ticket') { await shot('row-go', null, [[1280, 800]]); await page.keyboard.press('Enter'); }
    }
    must(await inBar(), 'the bar is more than 3 Tab presses away from the ticked row');

    // Escape in an open menu closes only the menu; the next one clears the ticks and goes back to the row
    await page.keyboard.press('Enter');
    must(await page.locator('[data-key="bulk-status"][open]').count(), 'Enter did not open Status');
    await page.keyboard.press('Escape');
    must(await bar.count(), 'Escape in the open menu cleared the ticks too');
    await page.keyboard.press('Escape');
    must(!(await bar.count()) && !(await box.isChecked()), 'Escape does not clear the ticks');
    must(await onRow(), 'after Escape the keyboard is not back on the row');

    // Escape on the row itself, and Clear by keyboard
    await page.keyboard.press('Space');
    await bar.waitFor();
    await page.keyboard.press('Escape');
    must(!(await bar.count()) && await onRow(), 'Escape on the ticked row does not clear it, or loses the keyboard');
    await page.keyboard.press('Space');
    await bar.getByRole('button', { name: 'Clear' }).focus();
    await page.keyboard.press('Enter');
    must(!(await bar.count()) && await onRow(), 'after Clear the keyboard is not back on the row');

    // a search says how many tickets it found
    await page.getByRole('searchbox', { name: 'Search tickets' }).fill('Bulk filler');
    await page.waitForFunction(() => /^\d+ tickets match “Bulk filler”$/.test(document.querySelector('[data-key="ticket-search-said"][role="status"]')?.textContent || ''), null, { timeout: 10000 });
    await page.getByRole('searchbox', { name: 'Search tickets' }).fill('');
    await page.unroute(STATE);
    await reload();
  },
};
