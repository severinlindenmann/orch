// Parking a question (ORCH-2431). Since ORCH-3005 the Review card's one Later holds the times that park it ("When I
// bring it back" here); the question leaves Review, Home's Needs you and the number; Home lists the ticket under Parked
// with the reason; Bring back returns the question to Needs you (Home A, ORCH-3902). All of it survives a reload.
module.exports = {
  name: 'Later on Review parks a question, Home lists it, Bring back returns it',
  covers: ['page:home', 'page:review', 'ticket.patch'],
  async run({ page, open, reload, act, must, orch, orchAsPerson, until }) {
    // every other open question is answered or taken back first, so ours is Home's first card with its buttons
    for (const t of JSON.parse(orch('ticket', 'list', '--json'))) {
      for (const q of t.questions || []) {
        if (q.answer != null) continue;
        try { orchAsPerson('answer', t.id, q.id, q.recommended || (q.options || [])[0] || 'OK'); }
        catch (_) { try { orch('ask', t.id, 'Not needed for this click-through.', '--take-back', q.id); } catch (_e) { /* a card stays */ } }
      }
    }
    const tid = JSON.parse(orch('ticket', 'new', 'Not now walk: try the notebook kit', '--json')).id;
    orch('ask', tid, 'Did the notebook kit work on your notebook?', '--option', 'It worked', '--option', 'Something did not work');
    const asks = s => (s.needs || []).some(n => n.ticket === tid);
    const parked = s => (s.parked || []).some(r => r.ticket === tid);
    await open('#home');
    await until(asks, 'the question in the page state');
    const rowSel = `[data-key="needs-card"] [data-need-row="core:q:${tid}:q1"]`;
    const saysOne = () => page.waitForFunction(sel => /Did the notebook kit work on your notebook\?/.test(document.querySelector(sel)?.innerText || ''), rowSel, { timeout: 15000 }).then(() => true, () => false);
    must(await saysOne(), 'Home\'s Needs you has no row for the question: ' + await page.locator('[data-key="needs-card"]').innerText());
    await open('#review?card=' + encodeURIComponent('core:q:' + tid + ':q1'));
    const card = page.locator('[data-key="review-host"] article.swipe-card:not(.under):not(.under2)').first();
    await card.getByText('Did the notebook kit work on your notebook?').waitFor({ timeout: 15000 });
    // ORCH-3005: one Later on the card; its times park the ticket (no second "Not now" button on Review)
    const host = page.locator('[data-key="review-host"]');
    must(!(await host.getByRole('button', { name: 'Not now', exact: true }).count()), 'Review still shows a Not now button beside Later');
    await host.locator('.swipe-later-pick:not([hidden]) > summary').click();
    await act('ticket.patch', () => host.locator('.swipe-later-pick').getByRole('menuitem', { name: 'When I bring it back' }).click());
    await until(s => !asks(s) && parked(s), 'the question off the needs list and the ticket in the parked list');
    await open('#home');
    await reload();
    must(!(await page.locator(rowSel).count()), 'the parked question is still a row of Home\'s Needs you');
    const line = page.locator('[data-key="needs-parked"]');
    must(/parked/.test(await line.innerText()), 'Home has no parked line');
    await line.getByRole('button', { name: 'Show' }).click();
    const item = page.locator('[data-key="parked-' + tid + '"]');
    must(/Until you bring it back/.test(await item.innerText()), 'the parked row does not say why it is parked');
    must(/1 question kept/.test(await item.innerText()), 'the parked row does not say its question is kept');
    await open('#review');
    must(!(await page.getByText('Did the notebook kit work on your notebook?').count()), 'the parked question is a card on Review');

    await open('#home');  // the parked list is still open (Show was pressed above)
    await page.locator('[data-key="parked-back-' + tid + '"]').waitFor();
    await act('ticket.patch', () => page.locator('[data-key="parked-back-' + tid + '"]').click());
    await until(s => asks(s) && !parked(s), 'the question back in the needs list');
    await reload();
    must(await saysOne(), 'the question is not back in Home\'s Needs you after Bring back and a reload');
    orchAsPerson('answer', tid, 'q1', 'It worked');  // leave nothing open for the click-throughs after this one
  },
};
