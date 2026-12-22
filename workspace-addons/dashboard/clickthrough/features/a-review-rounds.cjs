// ORCH-2184 (Focused review C) / W-038 improved 28 Nov (owner: "can we still add like Waiting / Answered (what is right
// now) and add something like Quick Look, Short Dec and Take Time as well"): the three attention groups stand as
// filters in the Waiting / Answered row with their counts (a group with 0 has no button). A click shows only that
// group's cards in the card and the list; a card that costs money is in Take your time; Esc or Waiting shows all
// again. Nothing is answered by picking a group. No setting needed (the decision-first switch stays off).
module.exports = {
  name: 'Review: Quick look, Short decision and Take your time filter the cards',
  covers: ['page:review'],
  async run({ page, open, must, orch, orchAsPerson, shot, until }) {
    const tid = JSON.parse(orchAsPerson('ticket', 'new', 'Autumn tidy-up', '--json')).id;
    for (const [i, room] of ['kitchen', 'hall', 'garden', 'cellar', 'attic', 'garage'].entries()) {
      orch('ask', tid, `Move the old boxes from the ${room} to the shed this week?`, '--option', 'Move them',
        '--option', 'Leave them');
      if (i === 0) orch('ask', tid, 'Buy a new shelf for the shed for 80 EUR?', '--option', 'Buy it', '--option', 'Not now');
    }
    await open('#review');
    await until(s => (s.review?.cards || []).filter(c => c.id.startsWith('core:q:' + tid + ':')).length === 7, 'all seven new questions');
    await page.waitForFunction(() => Number(document.querySelector('[data-review-nav] button[data-group="quick"] .meta')?.textContent) >= 6);
    const nav = page.locator('[data-review-nav] .segmented');
    await nav.locator('button[data-group="time"]').waitFor();  // every question of the ticket is in
    const row = await nav.locator('button:visible').allInnerTexts();
    const words = row.map(t => t.replace(/\s+\d+$/, '').trim());
    // Other click-throughs can leave Short decision cards on this shared workspace.
    // Keep the ordered groups, allowing that tab only when it has a positive count.
    const expected = ['Waiting', 'Quick look', ...(words.includes('Short decision') ? ['Short decision'] : []), 'Take your time', 'Answered'];
    must(JSON.stringify(words) === JSON.stringify(expected), `the row is ${JSON.stringify(row)}`);
    for (const button of await nav.locator('button[data-group]:visible').all()) {
      must(Number(await button.locator('.meta').innerText()) > 0, 'an empty group has a button');
    }
    const count = async g => Number((await nav.locator(`button[data-group="${g}"] .meta`).innerText()) || 0);
    must(await count('time') >= 1, 'the card that costs money is not in Take your time');
    must(await count('quick') >= 6, 'the one-tap questions are not in Quick look');
    await shot('groups');
    const before = JSON.parse(orch('review', 'list', '--json')).cards.length;

    await nav.locator('button[data-group="time"]').click();
    await page.waitForFunction(() => document.querySelector('[data-review-nav] button[data-group="time"]')?.getAttribute('aria-pressed') === 'true');
    // Select our shelf question: an earlier test may have left another costly card first.
    if (!(await page.locator('.swipe-card:not(.under):not(.under2)').first().innerText()).includes('Buy a new shelf')) {
      if (await page.locator('.review-side [data-review-more="all"]').count()) await page.locator('.review-side [data-review-more="all"]').click();
      await page.locator('.review-side').getByText('Buy a new shelf for the shed for 80 EUR?', {exact:true}).click();
    }
    await page.locator('.swipe-card:not(.under):not(.under2)', {hasText:'Buy a new shelf'}).first().waitFor();
    const listed = await page.locator('[data-review-queue]').getAttribute('data-review-total');
    must(Number(listed) === await count('time'), `the list does not follow the group: ${listed}`);
    must((await nav.locator('button[data-show="deck"]:not([data-group])').getAttribute('aria-pressed')) === 'false', 'Waiting still reads as picked');
    await shot('take-your-time');
    must(JSON.parse(orch('review', 'list', '--json')).cards.length === before, 'picking a group answered a card');

    // ORCH-4802: the group stands in the address, so another page and Back come back to it
    must((await page.evaluate(() => location.hash)).includes('group=time'), 'the group is not in the address');
    await open('#tickets');
    await page.goBack();
    await page.waitForFunction(() => document.querySelector('[data-review-nav] button[data-group="time"]')?.getAttribute('aria-pressed') === 'true', null, { timeout: 10000 })
      .catch(() => must(false, 'Back did not return to Take your time'));

    await page.locator('#deck').focus();
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => document.querySelector('[data-review-nav] button[data-show="deck"]:not([data-group])')?.getAttribute('aria-pressed') === 'true', null, { timeout: 5000 })
      .catch(() => must(false, 'Esc did not show every card again'));
  },
};
