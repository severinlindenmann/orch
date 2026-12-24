// Tickets list (ORCH-5362): in a row's "…" menu the small arrow beside Start helper ("Other ways to start") opens the
// Start choice. It closed the whole menu instead (components.js closed the menu the arrow sits in). Measured at 1280 and
// at phone width: the choice is wholly in view with nothing over its Fresh start, the row's menu stays open, a press
// outside closes both; Fresh start from the choice starts the helper.
// MENU_START_SHOTS=<folder> keeps a picture of the open choice at each width.
const path = require('node:path');
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

/** the open row menu and the Start choice in it, as a person sees them (run in the page) */
const LOOK = () => {
  // checkVisibility, not getClientRects: the empty choice in another row's menu that was never opened is not painted (a
  // closed <details>), but now and then it still reports a box and counted as an open choice
  const shown = n => !!n && n.checkVisibility();
  const menu = [...document.querySelectorAll('details.status-menu[open]')].find(d => shown(d.querySelector(':scope > .menu-pop')));
  const pop = [...document.querySelectorAll('details.status-menu .start-pop')].find(shown);
  const out = { menu: !!menu, choice: !!pop, w: innerWidth, h: innerHeight };
  if (!pop) return out;
  const r = pop.getBoundingClientRect(), b = pop.querySelector('[data-start="fresh"]'), q = b?.getBoundingClientRect();
  const top = q ? document.elementFromPoint(q.x + q.width / 2, q.y + q.height / 2) : null;
  return { ...out, box: [r.left, r.top, r.right, r.bottom].map(Math.round), fresh: !!b && !!top && b.contains(top) };
};

module.exports = {
  name: 'Tickets list: Other ways to start in a row menu opens the Start choice, also on a phone',
  covers: ['page:tickets', 'run.start'],
  async run({ page, open, act, must, orch, until }) {
    const id = idOf(orch('ticket', 'new', 'Start me from the row menu'));
    must(id, 'no new ticket');
    await open('#tickets');
    await until(s => JSON.stringify(s.tickets || []).includes(id), 'the new ticket');
    const row = page.locator('summary[aria-label="Actions for Start me from the row menu"]:visible');
    const arrow = page.locator('details.status-menu[open] summary[aria-label="Other ways to start"]:visible');
    const choice = page.locator('details.status-menu[open] .start-pop:visible');
    const openChoice = async () => {
      await row.click();
      await arrow.click();
      await choice.getByText('Fresh start', { exact: true }).waitFor({ timeout: 5000 });
      await page.waitForTimeout(300);
    };
    for (const [width, height] of [[1280, 800], [390, 844]]) {
      await page.setViewportSize({ width, height });
      await open('#tickets?view=backlog');
      await row.waitFor();
      await openChoice();
      const look = await page.evaluate(LOOK);
      const [l, t, r, b] = look.box || [];
      must(look.menu && look.choice, `the Start choice did not open in the row's menu at ${width}: ${JSON.stringify(look)}`);
      must(l >= 0 && t >= 0 && r <= look.w && b <= look.h && look.fresh, `the Start choice is not wholly in view at ${width}: ${JSON.stringify(look)}`);
      if (process.env.MENU_START_SHOTS) await page.screenshot({ path: path.join(process.env.MENU_START_SHOTS, `row-menu-start-${width}.png`) });
      // a press outside closes both
      await page.mouse.click(Math.round(width / 2), 4);
      await page.waitForTimeout(300);
      const after = await page.evaluate(LOOK);
      must(!after.menu && !after.choice, `a press outside left a menu open at ${width}: ${JSON.stringify(after)}`);
    }
    // one of the choices starts the helper (still at phone width)
    await openChoice();
    const fresh = [];
    page.on('request', q => { if (q.url().endsWith('/api/act') && q.headers()['x-orch-op'] === 'run.start') fresh.push(JSON.parse(q.postData() || '{}').args || {}); });
    await act('run.start', () => choice.locator('[data-start="fresh"][aria-label^="Fresh start on"]').click({ timeout: 20000 }));
    must(fresh.length === 1 && fresh[0].fresh === true && fresh[0].ticket === id, 'Fresh start from the row menu did not start the ticket fresh: ' + JSON.stringify(fresh));
    await page.setViewportSize({ width: 1280, height: 900 });
    // tidy up: stop the stand-in when it still runs
    await open('#ticket/' + id);
    const stop = page.getByRole('button', { name: 'Stop', exact: true });
    await stop.waitFor({ timeout: 15000 }).catch(() => {});
    if (await stop.isVisible()) await stop.click({ timeout: 5000 }).catch(() => {});
  },
};
