// Review page: a ticket in Check is answered "Done" (it becomes Done). Then the open question on a ticket
// ("Which restaurant?") is answered on the ticket page. Both survive a reload.
// Last, long options are picked on Review (ORCH-4882).
module.exports = {
  name: 'Review page and answering a question',
  covers: ['page:review', 'review.answer', 'answer', 'ticket.patch'],
  async run({ page, ids, open, reload, act, must, text, orch, python, until }) {
    // a ticket of our own in Check, so the seeded ones stay as they are
    await open('#home');
    await page.getByRole('button', { name: 'New ticket' }).first().click();
    const dlg = page.locator('.new-ticket-page');  // the New ticket page (ORCH-1037)
    await dlg.getByPlaceholder(/What should the helper do/).fill('Review walk: choose the song');
    await act('ticket.new', () => dlg.getByRole('button', { name: 'Create ticket' }).click());
    await page.waitForFunction(() => location.hash.startsWith('#ticket/'), null, { timeout: 15000 });  // the saving moment, then the new ticket
    await open('#tickets');
    await page.getByRole('link', { name: /Review walk: choose the song/ }).first().click();
    await page.waitForFunction(() => /^#ticket\//.test(location.hash));
    const hash = await page.evaluate(() => location.hash);
    await page.locator('summary[data-key^="ticket-actions-"]').click();
    await act('ticket.patch', () => page.getByRole('menuitemradio', { name: 'Review', exact: true }).click());

    await open('#review');
    // the question card comes first; Later on it opens its times (ORCH-3005): Later today puts it at the back
    await page.locator('.swipe-later-pick:not([hidden]) > summary').click();
    await page.getByRole('menuitem', { name: 'Later today' }).click();
    // then our own Check card, by its address: on a server other click-throughs used before, their cards wait in
    // Review too, so "the next card" was one of theirs and this timed out on every first try (ORCH-2674)
    const tid = (/^#ticket\/([^/?]+)/.exec(hash) || [])[1];
    await open('#review?card=' + encodeURIComponent('core:review:' + tid));
    await page.getByText('Review walk: choose the song').first().waitFor();
    await page.getByRole('button', { name: /^(Suggested )?Done/ }).waitFor();
    // ORCH-4241: no generic "ready for your check" line any more; the parts (or "Everything you asked for ...") say it
    must(!(await page.getByText('The helper says this is ready for your check.').count()), 'the card still shows the generic line');
    await act('review.answer', () => page.getByRole('button', { name: /^(Suggested )?Done/ }).click());
    await open(hash);
    must(/Done/.test(await page.locator('main').innerText()), 'the ticket is not Done after "Done" and a reload');
    await reload();
    must(/Done/.test(await page.locator('main').innerText()), 'the ticket is not Done after a reload');

    // the seeded open question, answered on its ticket
    await open('#ticket/' + ids.lunch);
    const q = page.locator('[data-question]').first();
    await q.getByText('Seehaus').first().click();
    await act('answer', async () => {
      const send = q.getByRole('button', { name: /^(Send|Answer|Confirm|Use)/ });
      if (await send.count()) await send.first().click();
    });
    await reload();
    must(!(await page.locator('[data-question]').count()), 'the question is still open after a reload');
    must((await text()).includes('Seehaus'), 'the answer "Seehaus" is not on the ticket after a reload');

    // ORCH-4882: a plain option is picked by its whole text, however long, also one that starts with "-"
    const long = 'Pay the deposit by bank transfer this week from the project account, because the restaurant holds the big room only until Friday, '
      + 'and book the rest of the amount on the same cost centre as last year so that finance sees one line for the evening';
    must(long.length > 200, 'the long option is not long');
    for (const option of [long, '-10 % when we pay today']) {
      const t = python('import sys; from pathlib import Path; from orch import tickets; print(tickets.create(Path.cwd(), "Deposit walk", "agent:standin")["id"])').trim();
      orch('ask', t, 'How do we pay the deposit?', '--option=' + option, '--option', 'Ask finance first');
      const id = `core:q:${t}:q1`;
      await until(st => (st.review?.cards || []).some(c => c.ticket === t), 'the deposit card');
      await open('#home');
      await open('#review?card=' + encodeURIComponent(id));
      const card = page.locator('[data-key="review-host"]');
      await card.locator('button').filter({ hasText: option.slice(0, 40) }).first().click();
      await act('review.answer', () => card.getByRole('button', { name: /^Use / }).first().click());
      const saved = python('import sys; from pathlib import Path; from orch import tickets; print(tickets.load(Path.cwd(), sys.argv[1])["questions"][0]["answer"])', t).trim();
      must(saved === option, 'the answer saved is not the option picked: ' + saved.slice(0, 80));
    }
    await open('#review');
  },
};
