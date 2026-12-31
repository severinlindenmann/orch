// ORCH-5356: on the Tickets list the "…" menu of a low row opened downwards past the window; on a phone its last item
// ("Keep open") lay under the bottom bar and could not be pressed. The row menu now opens in the top layer (kit
// details.menu-layer, as the Queue rows, the task rows and + Add do): above its button when there is no room below.
// Measured here at 390x844, 390x664 and 1280x720 with a row as low in the window as the page lets it go: the open menu
// is wholly in the window, every item is on top at its middle without moving the page, "Other ways to start" inside it
// still opens wholly in view, and a press on the last item ("Keep open") lands.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

/** the open row menu, as a person sees it (run in the page) */
const LOOK = key => {
  const d = document.querySelector(`details[data-key="${key}"]`), pop = d && d.querySelector(':scope > .menu-pop');
  if (!d || !pop || !d.open) return { open: false };
  const y0 = window.scrollY, r = pop.getBoundingClientRect();
  const items = [...pop.querySelectorAll('a[href],button,summary')].filter(n => !n.closest('.start-pop') && n.getClientRects().length);
  const covered = [];
  for (const n of items) {
    n.scrollIntoView({ block: 'nearest' });  // a list taller than its room scrolls inside the menu, never the page
    const b = n.getBoundingClientRect(), hit = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
    if (!hit || !n.contains(hit)) covered.push((n.innerText || n.getAttribute('aria-label') || n.tagName).trim() + ' at y ' + Math.round(b.top) + '-' + Math.round(b.bottom));
  }
  const last = items[items.length - 1], lb = last.getBoundingClientRect();
  return { open: true, layer: pop.matches(':popover-open'), top: Math.round(r.top), bottom: Math.round(r.bottom), left: Math.round(r.left), right: Math.round(r.right),
    w: innerWidth, h: innerHeight, items: items.length, covered, moved: Math.round(window.scrollY - y0),
    last: { word: (last.innerText || '').trim(), x: lb.left + lb.width / 2, y: lb.top + lb.height / 2 },
    sideways: document.documentElement.scrollWidth - document.documentElement.clientWidth };
};
/** the Start choice opened from inside the row menu (run in the page) */
const START = key => {
  const d = document.querySelector(`details[data-key="${key}"]`), pop = d && d.querySelector('.start-pop');
  const inner = pop && pop.closest('details');
  if (!pop || !inner) return { there: false };
  const r = pop.getBoundingClientRect();
  const pts = [[r.left + 8, r.top + 8], [r.right - 8, r.top + 8], [r.left + 8, r.bottom - 8], [r.right - 8, r.bottom - 8], [(r.left + r.right) / 2, (r.top + r.bottom) / 2]];
  return { there: true, outer: d.open, open: inner.open, top: Math.round(r.top), bottom: Math.round(r.bottom), left: Math.round(r.left), right: Math.round(r.right),
    w: innerWidth, h: innerHeight, buttons: [...pop.querySelectorAll('button')].filter(b => b.getClientRects().length).length,
    covered: pts.filter(([x, y]) => !pop.contains(document.elementFromPoint(x, y))).length };
};

module.exports = {
  name: 'Tickets list: the "…" menu of a low row opens wholly in view and every item can be pressed (phone and computer)',
  covers: ['page:tickets'],
  async run({ page, open, reload, settle, must, until, orchAsPerson }) {
    const ids = [];
    for (let i = 1; i <= 16; i++) ids.push(idOf(orchAsPerson('ticket', 'new', 'Low row menu: order the chairs, part ' + i)));
    must(ids.every(Boolean), 'the tickets for the list were not made');
    await page.setViewportSize({ width: 390, height: 844 });
    await open('#tickets?layout=list');
    await until(s => ids.every(id => (s.tickets || []).some(t => t.id === id)), 'the seeded tickets');
    await reload();

    const problems = [];
    const used = new Set();
    /** the seeded row that sits lowest in the list and still has its menu, moved as low in the window as the page goes */
    const lowRow = async () => {
      for (const end = Date.now() + 15000; ;) {
        const key = await page.evaluate(([mine, taken]) => {
          const all = [...document.querySelectorAll('details.status-menu[data-key^="status-menu-"]')]
            .filter(d => d.getClientRects().length && mine.some(id => d.dataset.key.endsWith('-' + id)) && !taken.includes(d.dataset.key));
          const d = all[all.length - 1];
          if (!d) return null;
          const s = d.querySelector('summary');
          s.scrollIntoView({ block: 'end' });
          // just above the foot of the window (and above a bar fixed there), where the menu has the least room below
          for (let i = 0; i < 12; i++) {
            const b = s.getBoundingClientRect(), hit = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
            if (hit && s.contains(hit) && b.bottom < innerHeight - 8) break;
            window.scrollBy(0, 24);
          }
          return d.dataset.key;
        }, [ids, [...used]]);
        if (key) { used.add(key); return key; }
        must(Date.now() < end, 'no seeded row with a "…" menu is in the list');
        for (const m of await page.locator('[data-more]').all()) await m.scrollIntoViewIfNeeded().catch(() => {});
        await page.waitForTimeout(250);
      }
    };
    const closeAll = () => page.evaluate(() => document.querySelectorAll('details.menu[open]').forEach(d => { d.open = false; }));
    const check = async (w, h) => {
      const at = `${w}x${h}: `;
      await page.setViewportSize({ width: w, height: h });
      await open('#tickets?layout=list'); await settle(); await page.waitForTimeout(300);
      const key = await lowRow();
      const summary = page.locator(`details[data-key="${key}"] > summary`);
      const sy = await summary.evaluate(s => Math.round(s.getBoundingClientRect().bottom));
      await summary.click();
      await page.waitForTimeout(300);
      const m = await page.evaluate(LOOK, key);
      if (!m.open) { problems.push(at + 'the menu did not open'); return null; }
      if (process.env.ROW_MENU_SHOTS) await page.screenshot({ path: `${process.env.ROW_MENU_SHOTS}/row-menu-${w}x${h}.png` });
      if (m.items < 4) problems.push(at + `the menu has only ${m.items} items`);
      if (m.top < 0 || m.left < 0 || m.right > m.w || m.bottom > m.h) problems.push(at + `the menu of a row at y ${sy} reaches out of the window ${JSON.stringify({ top: m.top, bottom: m.bottom, left: m.left, right: m.right, h: m.h, w: m.w })}`);
      if (m.covered.length) problems.push(at + `${m.covered.length} of ${m.items} items cannot be pressed (something lies over them): ${m.covered.join('; ')}`);
      if (m.moved) problems.push(at + `the page had to move by ${m.moved} px to reach an item`);
      if (m.sideways > 1) problems.push(at + `the window scrolls sideways by ${m.sideways} px`);
      return { key, m, at };
    };

    // a phone, tall and short: the last item takes a real press
    const tall = await check(390, 844);
    if (tall && !problems.length) {
      must(/^Keep open$/.test(tall.m.last.word), 'the last item of the menu is not "Keep open": ' + tall.m.last.word);
      const now = await page.evaluate(LOOK, tall.key);
      await page.mouse.click(now.last.x, now.last.y);
      await page.getByText('Moved to Ongoing').first().waitFor({ timeout: 10000 }).catch(() => problems.push(tall.at + 'a press on the last item (Keep open) did nothing'));
    }
    await closeAll();
    await check(390, 664);
    await closeAll();
    // a computer: the same, and "Other ways to start" inside the menu still opens, wholly in view
    for (const [w, h] of [[1280, 720], [390, 844]]) {
      const c = await check(w, h);
      if (c) {
        const caret = page.locator(`details[data-key="${c.key}"] summary[aria-label="Other ways to start"]`);
        if (!(await caret.count())) problems.push(c.at + 'the menu has no "Other ways to start"');
        else {
          await caret.scrollIntoViewIfNeeded();
          await caret.click({ timeout: 5000 }).catch(() => problems.push(c.at + '"Other ways to start" could not be pressed'));
          await page.waitForTimeout(400);
          const s = await page.evaluate(START, c.key);
          if (process.env.ROW_MENU_SHOTS) await page.screenshot({ path: `${process.env.ROW_MENU_SHOTS}/row-menu-start-${w}x${h}.png` });
          if (!s.there || !s.open) problems.push(c.at + '"Other ways to start" did not open ' + JSON.stringify(s));
          else {
            if (!s.outer) problems.push(c.at + 'the row menu closed when "Other ways to start" opened');
            if (!s.buttons) problems.push(c.at + 'the Start choice shows no button');
            if (s.top < 0 || s.left < 0 || s.right > s.w || s.bottom > s.h) problems.push(c.at + `the Start choice reaches out of the window ${JSON.stringify(s)}`);
            if (s.covered) problems.push(c.at + `something lies over the Start choice at ${s.covered} of 5 points ${JSON.stringify(s)}`);
          }
        }
      }
      await closeAll();
    }
    if (process.env.ROW_MENU_REPORT) require('node:fs').writeFileSync(process.env.ROW_MENU_REPORT, problems.join('\n') + '\n');  // the run output keeps only the first lines
    must(!problems.length, `${problems.length} problems with the row menu:\n  ${problems.join('\n  ')}`);
  },
};
