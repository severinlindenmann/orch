// Tickets list: the "…" menu of a row low on the screen opens wholly in view, above the phone's bottom bar, so its last
// item can be tapped (it ran under the bar, and no scroll brought it out). Measured at 1280 and at phone width; a pick
// from the menu still works.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

/** the open row menu, as a person sees it (run in the page): every item is scrolled to and must be the top element there */
const LOOK = () => {
  const pop = [...document.querySelectorAll('details.status-menu[open] > .menu-pop')].find(n => n.getClientRects().length);
  if (!pop) return { open: false };
  const r = pop.getBoundingClientRect(), hidden = [];
  for (const item of pop.querySelectorAll(':scope > .menu-item')) {
    item.scrollIntoView({ block: 'nearest' });
    const b = item.getBoundingClientRect(), top = document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2);
    if (!top || !item.contains(top)) hidden.push(item.textContent.trim());
  }
  pop.scrollTop = 0;
  return { open: true, top: Math.round(r.top), bottom: Math.round(r.bottom), h: innerHeight, hidden };
};

module.exports = {
  name: 'Tickets list: the menu of a low row is wholly in view, also on a phone',
  covers: ['page:tickets', 'ticket.patch'],
  async run({ page, open, act, must, orch, until }) {
    const ids = ['Low row one', 'Low row two', 'Low row three'].map(t => idOf(orch('ticket', 'new', t)));
    await open('#tickets');
    await until(s => ids.every(id => JSON.stringify(s.tickets || []).includes(id)), 'the new tickets');
    const row = page.locator('summary[aria-label="Actions for Low row one"]:visible');
    for (const [width, height] of [[1280, 800], [390, 844]]) {
      await page.setViewportSize({ width, height });
      await open('#tickets?view=backlog');
      await row.waitFor();
      await row.evaluate(n => scrollBy(0, n.getBoundingClientRect().bottom - innerHeight + 90));  // low, just above the bottom bar
      await row.click();
      await page.waitForTimeout(300);
      const look = await page.evaluate(LOOK);
      must(look.open && look.top >= 0 && look.bottom <= look.h && !look.hidden.length, `the menu is not wholly in view at ${width}: ${JSON.stringify(look)}`);
    }
    const menu = page.locator('details.status-menu[open] > .menu-pop');
    await act('ticket.patch', () => menu.getByRole('menuitemradio', { name: 'To do', exact: true }).click());
    must(JSON.parse(orch('ticket', 'show', ids[0], '--json')).status === 'ready', 'the pick from the menu did not move the ticket to To do');
    await page.setViewportSize({ width: 1280, height: 900 });
  },
};
