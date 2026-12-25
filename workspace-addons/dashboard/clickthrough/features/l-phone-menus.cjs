// ORCH-5705 (found on a phone, 24 Dec): a menu that hung from the right edge of a button on the LEFT opened half off the
// screen: the ticket's Actions menu ("Move to" stood at x -167), the Review card's More menu and Files › What is
// included (a-files-about-menu.cjs). All three are kit `menu-layer` menus now. Checked by finger positions, not by class: every row of the menu is
// inside the screen and is the thing on top at its own middle, at 390, 360 and 430, with the Actions button in the left
// and in the right column.
const SIZES = [[390, 844], [360, 740], [430, 932]], SHOTS = [[390, 844], [1280, 800]];

/** Runs in the page: the rows of the open menu a finger cannot reach, and where the menu stands. */
const REACH = ([pop, rows]) => {
  const box = document.querySelector(pop), bad = [];
  if (!box || !box.getClientRects().length) return { bad: ['the menu is not shown'] };
  const r = box.getBoundingClientRect(), w = document.documentElement.clientWidth;
  if (r.left < 0 || r.right > w || r.top < 0 || r.bottom > innerHeight) bad.push(`the menu stands at x ${Math.round(r.left)} to ${Math.round(r.right)}, y ${Math.round(r.top)} to ${Math.round(r.bottom)} in ${w}x${innerHeight}`);
  const list = [...box.querySelectorAll(rows)].filter(n => n.getClientRects().length);
  if (!list.length) bad.push('the menu has no rows');
  for (const n of list) {
    n.scrollIntoView({ block: 'nearest' });
    const b = n.getBoundingClientRect(), top = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
    if (b.left < 0 || b.right > w || !(top && n.contains(top) || top && top.contains(n) && box.contains(top))) bad.push('cannot be tapped: ' + n.textContent.trim().slice(0, 40));
  }
  return { bad, rows: list.length, sideways: document.documentElement.scrollWidth - w };
};

module.exports = {
  name: 'Phone: the Actions and More menus open wholly inside the screen',
  covers: ['page:ticket', 'page:review'],
  async run({ page, open, settle, reload, until, must, orch, shot }) {
    const make = (...words) => JSON.parse(orch('ticket', 'new', ...words, '--json'));
    const problems = [];
    const look = async (where, pop, rows) => {
      await page.waitForTimeout(250);
      const r = await page.evaluate(REACH, [pop, rows]);
      for (const b of r.bad) problems.push(`${where}: ${b}`);
      if (r.sideways > 1) problems.push(`${where}: the page scrolls sideways by ${r.sideways} px`);
    };

    // 1. the ticket's Actions menu
    const todo = make('Order the flyers'), review = make('Print the menu cards');
    orch('ticket', 'summary', review.id, 'The cards are printed.');
    orch('ticket', 'status', review.id, 'review');
    const sides = new Set();
    for (const [width, height] of SIZES) {
      await page.setViewportSize({ width, height });
      for (const t of [todo, review]) {
        await open('#ticket/' + t.id); await settle();
        const button = page.locator(`[data-key="ticket-actions-${t.id}"]`);
        await button.waitFor();
        const b = await button.boundingBox(), side = b.x + b.width / 2 < width / 2 ? 'left' : 'right';
        sides.add(side);
        await button.click();
        await look(`${width} Actions, button on the ${side}`, `[data-key="ticket-menu-${t.id}"] > .menu-pop`, '.menu-item');
        if (width === 390) await shot('actions-' + side, null, SHOTS);
        await page.keyboard.press('Escape');
        must(!(await page.locator(`[data-key="ticket-menu-${t.id}"]`).evaluate(d => d.open)), 'Esc did not close the Actions menu');
      }
    }
    if (sides.size !== 2) problems.push('Actions was only seen on the ' + [...sides].join());

    // 2. the Review card's More menu
    const ask = make('Send the spring letter');
    orch('ask', ask.id, 'Send the spring letter to all customers today?', '--option', 'Send today', '--option', 'Wait for Tuesday', '--recommend', 'Wait for Tuesday',
      '--fact', 'The new prices start on 1 March');
    for (const [width, height] of SIZES) {
      await page.setViewportSize({ width, height });
      await open('#review?card=' + encodeURIComponent('core:q:' + ask.id + ':q1'));
      await reload();
      const card = page.locator('.swipe-card:not(.under):not(.under2)', { hasText: 'spring letter' }).first();
      await card.locator('.swipe-more > summary').click({ timeout: 15000 });
      await look(`${width} Review More`, '.swipe-card:not(.under):not(.under2) .swipe-more > :not(summary)', '.menu-item');
      if (width === 390) await shot('review-more', null, SHOTS);
      await page.keyboard.press('Escape');
    }

    // 3. a tap in "Move to" really moves the ticket (last: what it changes is not looked at above)
    if (!problems.length) {
      await open('#ticket/' + todo.id); await settle();
      await page.locator(`[data-key="ticket-actions-${todo.id}"]`).click();
      await page.locator('[data-key="ticket-move-ready"]').click();
      await until(st => (st.tickets || []).some(t => t.id === todo.id && t.status === 'ready'), 'the ticket moved to To do by the tap');
    }

    must(!problems.length, `${problems.length} problems on a phone:\n  ${problems.join('\n  ')}`);
  },
};
