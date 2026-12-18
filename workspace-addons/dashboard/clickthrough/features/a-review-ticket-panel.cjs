// ORCH-1804 (draft): "Open ticket" on a Review card shows that ticket beside the deck; Review stays where it is
// (the same card, its words box untouched), Close hides the panel again and a reload keeps it open or closed.
// W-039 improved 28 Nov (owner: "add some animation when open something"): the panel slides into the list's place
// and fades in (240 ms), Close takes it back the same way while the list fades back; with reduced motion nothing moves.
module.exports = {
  name: 'Review: Open ticket shows the card\'s ticket beside the deck',
  covers: ['page:review'],
  async run({page, open, orch, python, until, must, shot}) {
    const tid = python('from pathlib import Path; from orch import tickets; print(tickets.create(Path.cwd(), "Plan the spring menu", "agent:standin")["id"])').trim();
    orch('check', 'add', tid, 'Write the menu');
    orch('check', 'done', tid, 'c1', '--note', 'Menu written in menu.md.');
    orch('ticket', 'summary', tid, 'Six dishes with spring vegetables, two of them vegan.');
    orch('ticket', 'status', tid, 'done');
    await open('#home');
    await until(s => (s.review?.cards || []).some(c => c.id === 'core:review:' + tid), 'menu ready for review');
    await open('#review?card=' + encodeURIComponent('core:review:' + tid));
    const card = page.locator('.swipe-card:not(.under):not(.under2)', {hasText:'Six dishes with spring vegetables'}).first();
    await card.waitFor(); // wait for the page to select the linked card after its own state catches up
    const host = await page.locator('[data-review-host]').elementHandle();
    // every motion the page starts (the master's orch.reveal / orch.leave use the Web Animations API)
    const record = () => page.evaluate(() => { window.__moves = []; if (window.__movesOn) return; window.__movesOn = true; const a = Element.prototype.animate;
      Element.prototype.animate = function (k, o) { window.__moves.push({key:this.dataset?.key || '', cls:String(this.className || ''), from:k[0], to:k[k.length - 1], ms:o?.duration}); return a.call(this, k, o); }; });
    const moves = () => page.evaluate(() => window.__moves.splice(0));
    await record();
    // the focused review (on by default since ORCH-2408) folds Open ticket into the card's More menu
    const openTicket = async c => {
      if (await c.locator('.swipe-more > summary').count()) {
        await c.locator('.swipe-more > summary').click();
        await c.getByRole('menuitem', {name:/^Open ticket/}).click();
      } else await c.getByRole('link', {name:/^Open ticket/}).click();
    };
    await openTicket(card);
    const panel = page.locator('.review-ticket');
    await panel.waitFor();
    must(page.url().includes('ticket=' + tid), 'the address names the ticket: ' + page.url());
    await panel.getByText('Six dishes with spring vegetables').first().waitFor();  // the ticket page's own handover
    must(await host.evaluate(n => n.isConnected), 'the deck was not drawn again');
    must(await card.isVisible(), 'the card stays on screen beside the ticket');
    must(!(await page.locator('.review-side').isVisible()), 'the ticket takes the place of All cards');
    must(await page.locator('h1:not([aria-level="2"])').count() === 1, 'one level-1 heading: the ticket title reads as level 2');
    await shot('open');
    const opened = (await moves()).filter(m => m.key === 'review-ticket');
    must(opened.length === 1 && opened[0].from.opacity === 0 && /translate\(-16px/.test(opened[0].from.transform) && opened[0].to.transform === 'none' && opened[0].ms === 240,
      'the ticket does not slide into the list\'s place: ' + JSON.stringify(opened));
    await page.locator('.review-ticket').getByRole('link', {name:'Close ticket'}).click();
    await page.locator('.review-ticket:not([data-leaving])').waitFor({state:'detached'});
    const closed = await moves();
    must(closed.some(m => /review-ticket/.test(m.cls) && m.to.opacity === 0 && /translate\(-16px/.test(m.to.transform)), 'Close does not take the ticket back the way it came: ' + JSON.stringify(closed));
    must(closed.some(m => m.key === 'review-side' && m.from.opacity === 0), 'the list does not fade back: ' + JSON.stringify(closed));
    await page.waitForFunction(() => !document.querySelector('[data-leaving]'));
    // reduced motion: the same open and close, nothing moves
    await page.emulateMedia({reducedMotion:'reduce'});
    await openTicket(page.locator('.swipe-card:not(.under):not(.under2)', {hasText:'Six dishes with spring vegetables'}).first());
    await page.locator('.review-ticket').waitFor();
    must((await moves()).length === 0, 'something moved with reduced motion');
    await page.emulateMedia({reducedMotion:null});
    await page.reload();
    await page.locator('.review-ticket').waitFor();
    await page.locator('.review-ticket').getByRole('link', {name:'Close ticket'}).click();
    await page.locator('.review-ticket').waitFor({state:'detached'});
    must(await page.locator('.review-side').isVisible(), 'All cards is back');
    must(await page.locator('.swipe-card:not(.under):not(.under2)', {hasText:'Six dishes with spring vegetables'}).first().isVisible(), 'the same card');
  },
};
