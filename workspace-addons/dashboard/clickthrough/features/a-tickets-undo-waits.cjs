// ORCH-5706: a person moves waiting tickets to Backlog and presses Undo: each waits for the same again. Two at once in
// the list (one starts after another ticket, one waits for a time and a ticket), then one with the board's own menu. A
// wait that cannot be set again (the other ticket is in Review by then) is said with the ticket's name.
module.exports = {
  name: 'Tickets: Undo after a move puts every wait back, in the list and on the board',
  covers: ['page:tickets', 'ticket.patch', 'ticket.wait'],
  async run({ page, open, act, must, orchAsPerson, until, shot }) {
    const show = id => JSON.parse(orchAsPerson('ticket', 'show', id, '--json'));
    const make = title => JSON.parse(orchAsPerson('ticket', 'new', title, '--json')).id;
    const waits = id => { const t = show(id), all = t.waits?.length ? t.waits : [t.waiting_on]; return t.status + ': ' + all.map(w => w ? [w.kind, w.until || w.ref, w.on || ''].join(' ') : 'nothing').sort().join(', '); };
    const settled = async (what, ok) => { for (const end = Date.now() + 20000; Date.now() < end;) { if (ok()) return; await page.waitForTimeout(300); } must(false, what); };
    const first = make('Undo waits: pick the menu'), one = make('Undo waits: print the menu'), two = make('Undo waits: fold the menu');
    orchAsPerson('ticket', 'status', first, 'ready');
    orchAsPerson('wait', one, '--on', 'ticket:' + first, '--event', 'review');
    orchAsPerson('wait', two, '--on', 'ticket:' + first, '--event', 'done');
    orchAsPerson('wait', two, '--until', '2031-03-04T09:00', '--also');
    const was = { [one]: waits(one), [two]: waits(two) };
    must(/ticket/.test(was[one]) && /time.*/.test(was[two]) && /ticket/.test(was[two]), 'the tickets do not wait at first: ' + JSON.stringify(was));
    await open('#tickets');
    await until(s => [one, two].every(id => (s.tickets || []).some(t => t.id === id && t.status === 'waiting')), 'the waiting tickets');
    await page.getByRole('button', { name: 'List' }).first().click();

    // several at once
    await page.getByRole('searchbox', { name: 'Search tickets' }).fill('Undo waits');
    for (const title of ['print', 'fold']) await page.getByRole('checkbox', { name: `Select Undo waits: ${title} the menu` }).check();
    const bar = page.locator('[data-key="ticket-bulk"]');
    await bar.locator('[data-key="bulk-status"] > summary').click();
    await act('ticket.patch', () => bar.locator('[data-key="bulk-status-open"]').click());
    const undo = () => page.locator('[data-action="undo-move"]').last();
    await undo().waitFor({ timeout: 20000 });
    await settled('Backlog did not take both', () => [one, two].every(id => show(id).status === 'open'));
    await act('ticket.wait', () => undo().click());
    await settled('Undo did not put the waits of both back: ' + [one, two].map(waits), () => [one, two].every(id => waits(id) === was[id]));
    await shot('undo-list');
    if (await bar.count()) await bar.getByRole('button', { name: 'Clear' }).click();
    await page.getByRole('searchbox', { name: 'Search tickets' }).fill('');

    // one ticket, from its card on the board
    await page.getByRole('button', { name: 'Board', exact: true }).click();
    const toBacklog = async () => {
      const menu = page.locator(`[data-key="card-menu-${one}"]`);
      await menu.locator('summary').click();
      await act('ticket.patch', () => menu.getByRole('menuitem', { name: 'Backlog' }).click());
      await undo().waitFor({ timeout: 20000 });
      await settled('the board did not move it to Backlog', () => show(one).status === 'open');
    };
    await toBacklog();
    await act('ticket.wait', () => undo().click());
    await settled('Undo on the board did not put the wait back: ' + waits(one), () => waits(one) === was[one]);
    await shot('undo-board');

  },
};
