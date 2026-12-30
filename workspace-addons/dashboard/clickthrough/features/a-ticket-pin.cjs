// ORCH-6227 (owner picked D4): pin a ticket to follow it.
// - New ticket has "Pin this ticket", off; ticking it never changes "I review the result" under it.
// - The ticket's Pin button pins and unpins (with Undo), also after a reload.
// - Home's Pinned card shows what a helper did since the person last looked; a ticket with a row in Needs you is not
//   said twice; a closed ticket stays until Got it.
// - Tickets > Pinned lists every pinned ticket, also a closed one with what changed and why; a row opens its story.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

module.exports = {
  name: 'Pin a ticket: New ticket, the ticket, Home and Tickets › Pinned, also after it is closed',
  covers: ['ticket.seen', 'ticket.edit', 'ticket.new', 'page:home', 'page:tickets'],
  async run({ page, open, reload, act, must, orch, orchAsPerson, until, shot }) {
    await page.setViewportSize({ width: 1280, height: 900 });
    const by = key => page.locator(`[data-key="${key}"]`);
    // nothing pinned yet: no card on Home, the tab says how a ticket gets in
    await open('#home');
    must(await by('pinned-card').count() === 0, 'Home shows a Pinned card with nothing pinned');
    await open('#tickets?shelf=pinned');
    await by('pinned-empty').waitFor();

    // New ticket: Pin on, the review choice stays as it was
    await open('#home');
    await page.getByRole('button', { name: 'New ticket' }).first().click();
    const form = page.locator('form').filter({ has: page.getByPlaceholder(/What should the helper do/) });
    await form.getByPlaceholder(/What should the helper do/).fill('Pin walk: plan the summer party');
    await form.locator('.new-ticket-fold > summary').click();  // ORCH-6421: under More
    const pin = form.locator('input[name=pinned]'), review = form.locator('input[name=human_review]');
    must(!await pin.isChecked(), 'Pin this ticket is on before anyone chose it');
    const was = await review.isChecked();
    await pin.check();
    await shot?.('new');
    must(await review.isChecked() === was, 'the pin changed who reviews the result');
    await act('ticket.new', () => form.getByRole('button', { name: 'Create ticket' }).click());
    let party;
    await until(s => { const t = (s.tickets || []).find(x => x.title.startsWith('Pin walk: plan')); party = t?.id; return t?.pinned === true; }, 'the new ticket is pinned');

    // the ticket's own button: unpin, Undo, and it is still pinned after a reload
    await open('#ticket/' + party);
    const button = by('ticket-pin-' + party);
    must(await button.getAttribute('aria-pressed') === 'true', 'the ticket does not say Pinned');
    await shot?.('ticket');
    await button.click();
    must(await button.getAttribute('aria-pressed') === 'false', 'Pinned did not turn into Pin at once');
    await page.locator('[data-action="undo-pin"]').click();  // the message goes after a few seconds: press it at once
    await until(s => { const t = (s.tickets || []).find(x => x.id === party); return t?.pinned === true && (t.history || []).some(e => e.text === 'Unpinned'); }, 'Undo pinned it again');
    await reload();
    must(await button.getAttribute('aria-pressed') === 'true', 'Undo did not pin it again');

    // a helper works on it: Home says what is new, and nothing about a quiet one
    const quiet = idOf(orchAsPerson('ticket', 'new', 'Pin walk: buy new chairs', '--pinned'));
    const asks = idOf(orchAsPerson('ticket', 'new', 'Pin walk: pick the music', '--pinned'));
    await open('#home');
    await page.waitForTimeout(1100);  // the times on a ticket are whole seconds: what comes now is after the last look
    orch('check', 'add', party, 'Write the guest list');
    orch('check', 'done', party, 'c1', '--note', 'Twenty names', '--summary', 'The guest list is written');
    orch('ask', asks, 'Jazz or pop?', '--option', 'Jazz', '--option', 'Pop');
    await until(s => (s.tickets || []).find(t => t.id === asks)?.questions?.length && (s.tickets || []).find(t => t.id === party)?.checklist?.[0]?.done, 'what the helper did');
    await reload();
    await by('pinned-row-' + party).waitFor();
    must(await by('pinned-quiet').textContent().then(x => x.includes('buy new chairs')), 'the quiet pinned ticket is not in the quiet line');
    const twice = await page.locator('[data-key="needs-card"]').textContent().then(x => x.includes('Pin walk: pick the music'));
    must(twice === (await by('pinned-row-' + asks).count() === 0), 'a ticket that needs you is said twice, or nowhere');
    await shot?.('home');

    // the tab: the row says New; opening it is looking at it, and its story says what happened
    await by('pinned-all').click();
    await by('pinned-line-' + party).waitFor();
    must((await by('pinned-line-' + party).textContent()).includes('New'), 'the row does not say New');
    await act('ticket.seen', () => by('pinned-line-' + party).click());
    await by('pinned-story-' + party).getByText('What happened').waitFor();
    must(await by('pinned-story-' + party).getByText(/You last looked/).count() === 1, 'the story does not say where the person last looked');
    await shot?.('story');
    await reload();
    must(!(await by('pinned-line-' + party).textContent()).includes('New'), 'it still says New after it was looked at');

    // five buttons on a running ticket stay one row on a desktop
    await open('#ticket/' + party);
    const bar = page.locator('[data-key="ticket-actions"]');
    await bar.waitFor();
    must(await bar.evaluate(b => { while (b.children.length < 5) b.append(b.children[1].cloneNode(true)); return new Set([...b.children].map(c => Math.round(c.getBoundingClientRect().top))).size === 1; }), 'five buttons of a ticket do not fit in one row');
    await reload();

    // closed: Home leads with it until Got it; the tab keeps it with what changed and why
    await open('#tickets');  // elsewhere: what a helper finishes while the person looks at the ticket is seen, not new
    await page.waitForTimeout(1100);
    orch('check', 'add', party, 'Pick the date');
    orch('check', 'done', party, 'c2', '--note', 'Friday 12 June', '--summary', 'The date is set');  // the news: the person's own close is none
    orch('ticket', 'outcome', party, '--changed', 'The party has a date and a guest list.', '--why', 'Nobody knew who comes.');
    orch('ticket', 'summary', party, 'All planned');
    orchAsPerson('ticket', 'status', party, 'active');
    orchAsPerson('ticket', 'status', party, 'review');
    orchAsPerson('ticket', 'status', party, 'done');
    await until(s => (s.tickets || []).find(t => t.id === party)?.status === 'done', 'the closed ticket');
    await open('#home');
    must(await page.locator('[data-key^="pinned-row-"]').first().getAttribute('data-key') === 'pinned-row-' + party, 'the finished ticket is not first');
    must((await by('pinned-row-' + party).textContent()).includes('The party has a date and a guest list.'), 'Home does not say what came out');
    await act('ticket.seen', () => by('pinned-got-' + party).click());
    await by('pinned-row-' + party).waitFor({ state: 'detached' });
    await reload();
    must(await by('pinned-row-' + party).count() === 0, 'it is back on Home after Got it');
    await open('#tickets?shelf=pinned');
    await by('pinned-line-' + party).click();
    await by('pinned-story-' + party).getByText('Nobody knew who comes.').waitFor();
    await shot?.('closed');

    // no sideways scroll on a phone; unpin with the row's pin
    await page.setViewportSize({ width: 390, height: 844 });
    must(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'the tab scrolls sideways at 390');
    await act('ticket.edit', () => by('pinned-off-' + quiet).click());
    await by('pinned-item-' + quiet).waitFor({ state: 'detached' });
    await reload();
    must(await by('pinned-item-' + quiet).count() === 0, 'it is still pinned after Unpin');
  },
};
