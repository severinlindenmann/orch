// ORCH-4412 (owner's pick A and draft D on ORCH-4410): a question of a ticket in a Space waits in that Space's own
// Review, never in the main one. The main Review lists only the questions outside Spaces and points to the Space in its
// "In Spaces" block; the menu shows the Space's own number; Home has one row for the Space. The Space's Review tab has
// its number and the card; the Work tab says "1 question waits for you" and "Asks you" on the row; a #review link to the
// card opens it in the Space's Review; Finish first says the question is still open. The answer is kept after a reload.
module.exports = {
  name: 'Spaces: each Space has its own Review; the main Review keeps its questions out',
  covers: ['page:review', 'page:space', 'page:home', 'review.answer'],
  async run({ page, open, reload, act, must, orch, until, shot }) {
    const stamp = Date.now().toString(36);
    const sid = JSON.parse(orch('space', 'new', 'Walk review: World Trip ' + stamp, '--icon', '🌏', '--json')).space.id;
    const trip = JSON.parse(orch('ticket', 'new', 'Walk review: book the flights ' + stamp, '--space', sid, '--json')).id;
    orch('ask', trip, 'Which flights do I book now?', '--option', 'Only the short one', '--option', 'All three');
    const plain = JSON.parse(orch('ticket', 'new', 'Walk review: tax return ' + stamp, '--json')).id;
    orch('ask', plain, 'Send the tax form now?', '--option', 'Send it', '--option', 'Wait');
    await page.setViewportSize({ width: 1280, height: 900 });
    await open('#review');
    await until(s => ['core:q:' + trip + ':q1', 'core:q:' + plain + ':q1'].every(id => (s.review?.cards || []).some(c => c.id === id))
      && (s.spaces || []).some(x => x.id === sid), 'both questions and the Space');

    // the main Review: the In Spaces block names the Space, the Space's question is in no list or card here
    const inSpace = page.locator(`[data-key="review-in-space-${sid}"]`);
    await inSpace.waitFor({ timeout: 15000 });
    must(/Walk review: World Trip .*1 waiting/s.test(await inSpace.innerText()), 'the In Spaces row does not say 1 waiting: ' + await inSpace.innerText());
    must(!(await page.locator('main').innerText()).includes('Which flights do I book now?'), 'the Space question shows in the main Review');
    const navN = page.locator(`[data-key="nav-space-n-${sid}"]`);
    must((await navN.innerText()).trim() === '1', 'the menu does not show the Space its own number');
    await shot('main-review');

    // the In Spaces row opens the Space's Review: its tab has the number, its card is the question
    await inSpace.click();
    await page.waitForFunction(id => location.hash === '#space/' + id + '/review', sid, { timeout: 10000 });
    await page.getByText('Which flights do I book now?').first().waitFor({ timeout: 15000 });
    must((await page.locator('[data-key="space-review-n"]').innerText()).trim() === '1', 'the Review tab has no number');
    must(await page.locator('[data-key="space-head"] h1').count() === 1, 'the Review tab does not have the head of every tab');
    must(!(await page.locator('main').innerText()).includes('Send the tax form now?'), 'a question outside the Space shows in its Review');
    await shot('space-review');

    // ORCH-5456 (W-039 in a Space): opening the card's ticket beside the deck and closing it keeps the scroll place,
    // and Close takes the panel back the way it came (the page's click listener sees the Space's Review links too)
    await page.setViewportSize({ width: 1280, height: 420 });  // short, so the page has somewhere to scroll
    const tripCard = page.locator('.swipe-card:not(.under):not(.under2)', { hasText: 'Which flights do I book now?' }).first();
    await tripCard.waitFor({ timeout: 15000 });
    await page.evaluate(() => window.scrollTo(0, 120));
    must(await page.evaluate(() => window.scrollY) > 40, 'the Space Review does not scroll at 420 px height');
    // where the page stands at the click itself (the browser may scroll a little to reach the menu before it)
    await page.evaluate(() => document.addEventListener('click', e => { if (e.target.closest?.('a[href]')) window.__clickY = window.scrollY; }, true));
    const place = () => page.evaluate(() => ({ at: window.__clickY, now: window.scrollY }));
    // every motion the page starts (the master's orch.reveal / orch.leave use the Web Animations API)
    await page.evaluate(() => { window.__moves = []; const a = Element.prototype.animate;
      Element.prototype.animate = function (k, o) { window.__moves.push({ cls: String(this.className || ''), to: k[k.length - 1] }); return a.call(this, k, o); }; });
    if (await tripCard.locator('.swipe-more > summary').count()) {
      await tripCard.locator('.swipe-more > summary').click();
      await tripCard.getByRole('menuitem', { name: /^Open ticket/ }).click();
    } else await tripCard.getByRole('link', { name: /^Open ticket/ }).click();
    await page.locator('.review-ticket').waitFor({ timeout: 15000 });
    must(page.url().includes('#space/' + sid + '/review') && page.url().includes('ticket=' + trip), 'the ticket did not open in the Space Review: ' + page.url());
    await page.waitForTimeout(600);  // the shell's own scroll to the top would have landed by now
    const opened = await place();
    must(opened.at > 40 && Math.abs(opened.now - opened.at) <= 2, 'opening the ticket moved the page: ' + JSON.stringify(opened));
    await page.evaluate(() => window.__moves.splice(0));
    await page.locator('.review-ticket').getByRole('link', { name: 'Close ticket' }).click();
    await page.locator('.review-ticket:not([data-leaving])').waitFor({ state: 'detached' });
    await page.waitForTimeout(600);
    const moves = await page.evaluate(() => window.__moves.splice(0));
    must(moves.some(m => /review-ticket/.test(m.cls) && m.to.opacity === 0), 'Close does not take the ticket back the way it came: ' + JSON.stringify(moves));
    const closed = await place();  // ORCH-4802 made the card shorter: at 420 px the page ends sooner
    must(closed.at > 20 && Math.abs(closed.now - closed.at) <= 2, 'closing the ticket moved the page: ' + JSON.stringify(closed));
    await page.setViewportSize({ width: 1280, height: 900 });

    // the Work tab: one line in the head, "Asks you" on the ticket's row, no Needs you list
    await open('#space/' + sid);
    const wait = page.locator('[data-key="space-wait"]');
    await wait.waitFor({ timeout: 15000 });
    must((await wait.innerText()).includes('1 question waits for you'), 'the head does not say a question waits: ' + await wait.innerText());
    must(await page.locator(`[data-key="row-asks-${trip}"]`).count() === 1, 'the ticket row does not say Asks you');
    must(await page.locator('.plan-needs').count() === 0, 'the Work tab still has a Needs you list');

    // Finish with the question open: the dialog says so first; Answer them opens the Review
    await page.locator('[data-key="space-menu"] > summary').click();
    await page.locator('[data-key="space-finish"]').click();
    const dlg = page.locator('dialog[open]');
    await dlg.getByText('1 question still open').waitFor();
    must(await dlg.getByRole('button', { name: 'Finish anyway' }).count() === 1, 'no Finish anyway');
    await shot('finish-question');
    await dlg.getByRole('link', { name: 'Answer them' }).click();
    await page.waitForFunction(id => location.hash === '#space/' + id + '/review', sid, { timeout: 10000 });

    // Home: one row for the Space, not the question itself
    await open('#home');
    const homeRow = page.locator(`[data-key="needs-space-${sid}"]`);
    await homeRow.waitFor({ timeout: 15000 });
    must(/1 waiting in this Space/.test(await homeRow.innerText()), 'Home has no row for the Space');
    must(await page.locator(`[data-key="need-open-core:q:${trip}:q1"], [data-key="need-answer-core:q:${trip}:q1"]`).count() === 0, 'Home lists the Space question itself');

    // a #review link to the Space card opens it in the Space's Review; answering it there is kept
    await open('#review?card=' + encodeURIComponent('core:q:' + trip + ':q1'));
    await page.waitForFunction(id => location.hash.startsWith('#space/' + id + '/review?card='), sid, { timeout: 10000 });
    const top = page.locator('.swipe-card:not(.under):not(.under2)', { hasText: 'Which flights do I book now?' }).first();
    await top.waitFor({ timeout: 15000 });
    await act('review.answer', () => top.getByText('Only the short one').first().click());  // a plain choice answers at once
    await until(s => !(s.review?.cards || []).some(c => c.id === 'core:q:' + trip + ':q1'), 'the answered card leaves');
    await reload();
    await page.locator('[data-key="space-tab-review"]').waitFor({ timeout: 15000 });
    must(await page.locator('[data-key="space-review-n"]').count() === 0, 'the Review tab keeps a number after the answer');
    must(await page.locator(`[data-key="nav-space-n-${sid}"]`).count() === 0, 'the menu keeps the Space number after the answer');
    await shot('space-review-answered');
  },
};
