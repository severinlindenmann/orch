// ORCH-5705: a ticket with two waits (`orch wait --also`, ORCH-4656) said only the time on its page and in the Tickets
// list. Both are named now, as `orch ticket show` does: any one of them starts it.
const SHOTS = [[390, 844], [1280, 800]];

module.exports = {
  name: 'A ticket with two waits names both, on its page and in the Tickets list',
  covers: ['page:ticket', 'page:tickets'],
  async run({ page, open, reload, must, orch, shot }) {
    const make = (...words) => JSON.parse(orch('ticket', 'new', ...words, '--json'));
    const problems = [];
    await page.setViewportSize({ width: 390, height: 844 });
    const first = make('Price list of the supplier'), both = make('Newsletter with the prices');
    orch('wait', both.id, '--on', 'ticket:' + first.id, '--event', 'done');
    orch('wait', both.id, '--until', '2031-05-01T08:00', '--also');
    const key = first.key || first.id;
    await open('#ticket/' + both.id); await reload();
    const names = words => /1 May 2031/.test(words) && words.includes(`${key} is Done`);
    const strip = await page.locator('.ticket-strip').innerText();
    if (!names(strip)) problems.push('the ticket page names only one wait: ' + strip.replace(/\s+/g, ' ').slice(0, 200));
    await shot('two-waits-ticket', null, SHOTS);
    await open('#tickets'); await reload();
    // ORCH-4985: a waiting ticket stands under what it waits for first, folded: open that line
    const fold = page.locator('main .short-part[aria-expanded=false]', { hasText: 'time' }).first();
    await fold.click({ timeout: 10000 });
    const line = page.locator('main .short-fact:visible', { hasText: '1 May 2031' }).first();
    await line.waitFor({ timeout: 10000 });
    const said = await line.innerText();
    if (await line.evaluate(n => n.scrollWidth > n.clientWidth + 1)) problems.push('the Tickets list cuts the line off');
    if (!names(said)) problems.push('the Tickets list names only one wait: ' + said);
    await shot('two-waits-list', null, SHOTS);
    await open('#ticket/' + first.id);
    const next = await page.locator('.wait-card.next').innerText({ timeout: 10000 }).catch(() => 'no line');
    if (!next.includes('Newsletter with the prices')) problems.push('the other ticket does not say what starts after it: ' + next);
    must(!problems.length, `${problems.length} problems with two waits:\n  ${problems.join('\n  ')}`);
  },
};
