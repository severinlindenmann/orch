// Review on a phone: the card comes first (ORCH-4905, owner picked A on 22 Dec). At 390 x 844 one row stands above the
// card ("Review · 2 of 13 need you" and the arrows); the card starts in the top quarter, also right after an answer,
// and a question with two short answers shows both and its buttons without scrolling. The row opens a sheet with the
// tabs, Auto Review and the list: each at most two taps away, also from Answered. 1280 and 1920 keep the title, the
// tabs and the Auto Review button, and have no such row.
const path = require('node:path');
const SHOTS = process.env.CT_SHOTS || '';  // a folder: pictures at the width on screen (the runner's own shot() resizes the window, which closes the phone's sheet)
const CARD = '.swipe-card:not(.under):not(.under2)';

module.exports = {
  name: 'Review on a phone: the card first, tabs and Auto Review in the list',
  covers: ['page:review', 'away.set'],
  async run({ page, open, reload, act, must, orch, orchAsPerson, until }) {
    const tid = JSON.parse(orchAsPerson('ticket', 'new', 'Release the shop page', '--json')).id;
    orch('ask', tid, 'The check of the shop page found a problem. Releases wait until it is fixed. Release anyway?',
      '--option', 'Keep waiting for the fix', '--option', 'Release anyway', '--recommend', 'Keep waiting for the fix');
    orch('ask', tid, 'Which day suits the second release?', '--option', 'Tuesday', '--option', 'Thursday');
    const shot = async name => { if (SHOTS) await page.screenshot({ path: path.join(SHOTS, name + '.png') }); };
    const cardId = q => 'core:q:' + tid + ':' + q;
    const size = page.viewportSize();
    await page.setViewportSize({ width: 390, height: 844 });
    await open('#review');
    await until(s => (s.review?.cards || []).filter(c => c.id.startsWith(cardId(''))).length === 2, 'both questions');
    const bar = page.locator('.review-bar'), list = bar.locator('.review-bar-list'), sheet = page.locator('dialog[data-review-sheet]');
    const card = page.locator(CARD).first();
    // the row opens the list; a row of the list shows its card and closes the sheet
    const pick = async words => {
      await list.click();
      await sheet.locator('.review-row', { hasText: words }).click();
      await sheet.waitFor({ state: 'detached' });
      await page.locator(CARD, { hasText: words }).first().waitFor();
      await page.waitForTimeout(400);
    };
    const top = async () => Math.round((await card.boundingBox()).y);

    await pick('Release anyway?');
    must(await page.evaluate(() => window.scrollY) === 0, 'the page scrolled');
    must(await top() <= 211, `the card starts at ${await top()} px, not in the top quarter of 844`);
    must(/^Review\s*\d+ of \d+ need you$/.test((await list.innerText()).trim()), 'the row says ' + await list.innerText());
    const floor = await page.evaluate(() => document.querySelector('.tabbar').getBoundingClientRect().top);
    // an answer counts as seen when a tap in its middle really hits it (nothing lies over it)
    const seen = loc => loc.evaluate((n, floor) => { const r = n.getBoundingClientRect(), hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return r.top >= 0 && r.bottom <= floor && !!hit && (n.contains(hit) || hit.contains(n)); }, floor);
    for (const words of ['Keep waiting for the fix', 'Release anyway']) must(await seen(card.locator('.swipe-opt', { hasText: words }).first()), 'not on the first screen: ' + words);
    const acts = page.locator('.swipe-actions button:visible');
    must(await acts.count() >= 2, 'no buttons under the card');
    for (const b of await acts.all()) must(await seen(b), 'a button is not on the first screen: ' + await b.innerText());
    must(await page.locator('main h1').count() === 1, 'not one heading for screen readers');
    await shot('question-390');

    // the arrows
    const at = await list.innerText();
    await bar.getByRole('button', { name: /card$/ }).locator('visible=true').and(page.locator(':enabled')).first().click();
    must(await list.innerText() !== at, 'the arrow did not change the card');

    // an answer: the next card stands where the last one stood, Undo in the row brings it back
    await pick('Which day suits');
    const before = await top();
    await card.locator('.swipe-opt', { hasText: 'Tuesday' }).first().click();
    const use = page.locator('.swipe-actions .swipe-act.ok:visible');
    const undo = bar.getByRole('button', { name: 'Undo' });
    if (!(await undo.isVisible())) await use.click();
    await undo.waitFor();
    await page.waitForTimeout(400);
    if (await card.count()) must(Math.abs(await top() - before) <= 2, `the card moved from ${before} to ${await top()} after an answer`);
    await shot('after-answer-390');
    await undo.click();
    await page.locator(CARD, { hasText: 'Which day suits' }).first().waitFor();

    // tap 1 opens the sheet, tap 2 a tab
    await list.click();
    await sheet.locator('button[data-show="answered"]').waitFor();
    must(/(things? needs? you|work moving again)/.test(await sheet.innerText()), 'the sheet does not say how many wait');
    must((await sheet.locator('.segmented').boundingBox()).width <= 358, 'the tabs are wider than the phone');
    await page.waitForTimeout(300);
    await shot('list-390');
    await sheet.locator('button[data-show="answered"]').click();
    await sheet.waitFor({ state: 'detached' });
    await page.locator('#answered:not([hidden])').waitFor();
    must(/Answered/.test(await list.innerText()), 'the row does not say Answered');
    await shot('answered-390');
    await list.click();
    await sheet.locator('button[data-show="deck"]').click();
    await sheet.waitFor({ state: 'detached' });
    await page.locator('#deck:not([hidden])').waitFor();

    // tap 2 opens Auto Review; its switch saves and the sheet shows it
    const away = sheet.locator('[data-key="review-switch-away"]');
    const flip = async () => {
      await list.click();
      await sheet.locator('[data-key="review-auto-btn"]').click();
      const was = await away.getAttribute('aria-checked');
      await page.waitForTimeout(300);
      if (was !== 'true') await shot('auto-review-390');
      await act('away.set', () => away.click());
      await page.waitForFunction(w => document.querySelector('dialog[data-review-sheet] [data-key="review-switch-away"]')?.getAttribute('aria-checked') !== w, was);
      // the switches stay open and in place: through a refresh of the page, and under a tap on Close (one tap closes)
      must(await sheet.locator('[data-key="review-auto"]').evaluate(d => d.open), 'the switches closed by themselves');
      await sheet.getByRole('button', { name: 'Close', exact: true }).click();
      await sheet.waitFor({ state: 'detached' });
    };
    await flip(); await reload(); await flip();

    for (const width of [320, 390]) {
      await page.setViewportSize({ width, height: 844 });
      must(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth) <= 1, `${width}: the page scrolls sideways`);
    }
    // the sheet open while the window grows: the tabs are back on the page
    await list.click();
    for (const [width, height] of [[1280, 800], [1920, 1080]]) {
      await page.setViewportSize({ width, height });
      await page.locator('main [data-key="heading"] h1').waitFor();
      await page.locator('[data-review-nav] button[data-show="answered"]').waitFor();
      must(await page.locator('main [data-key="review-auto-btn"]').isVisible(), `${width}: no Auto Review button`);
      must(!(await bar.isVisible()), `${width}: the phone's row shows`);
      await page.waitForTimeout(300);
      await shot('desk-' + width);
    }
    orchAsPerson('ticket', 'status', tid, 'dropped');
    await page.setViewportSize(size);
  },
};
