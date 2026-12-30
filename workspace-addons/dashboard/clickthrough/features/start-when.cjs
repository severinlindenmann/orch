// ORCH-4061 (owner picked variant C of draft ORCH-4055): New ticket, "＋ Start after a ticket" beside Add files, pick
// the other ticket and "is in Review", "Save and wait": the new ticket waits on it (no Prepare). Its page says after
// which ticket it starts with Start now and Remove the wait; the other ticket says what starts next. Remove the wait
// moves it to To do. A dropped other ticket asks Start anyway / Drop it too. SW_SHOTS=<folder> also takes the pictures for the review at 1280, 1920 and 390.
const path = require('node:path');

module.exports = {
  name: 'New ticket: start after another ticket, the waiting card and Remove the wait',
  // ORCH-5105: the demo has no add-on on that starts waiting tickets, so the page says how to start it; with
  // automation on it says that it starts by itself (the last part).
  covers: ['ticket.new', 'ticket.patch', 'page:new'],
  async run({ page, open, reload, act, must, text, orch }) {
    const shots = process.env.SW_SHOTS || '';
    const shoot = async name => {
      if (!shots) return;
      for (const [w, h] of [[1280, 900], [1920, 1080], [390, 844]]) {
        await page.setViewportSize({ width: w, height: h });
        await page.waitForTimeout(250);
        await page.screenshot({ path: path.join(shots, `${name}-${w}.png`), fullPage: w === 390 });
      }
      await page.setViewportSize({ width: 1280, height: 900 });
    };
    const other = JSON.parse(orch('ticket', 'new', 'Pricing page for the spring sale', '--json'));
    orch('ticket', 'status', other.id, 'active');
    const otherKey = other.key || other.id;
    await open('#new');
    await reload();  // the page lists the ticket just made
    const form = page.locator('.new-ticket-page');
    await form.getByPlaceholder(/What should the helper do/).fill('Write the sale newsletter with the new prices');
    await form.locator('.new-ticket-fold > summary').click();  // ORCH-6421: under More
    const toggle = form.getByRole('button', { name: 'Start after a ticket' });
    await shoot('new-before');
    await toggle.click();
    const block = form.locator('.start-when');
    await block.waitFor();
    must((await block.textContent()).includes(`${otherKey} · Pricing page for the spring sale`), 'the picker does not offer the open ticket');
    // pick it (the kit's select hides the native one; the demo has newer seeded tickets)
    await block.locator('select').first().evaluate((s, id) => { s.value = id; s.dispatchEvent(new Event('change')); }, other.id);
    must((await block.textContent()).includes(`When ${otherKey} is in Review, open this ticket and press Start now`), 'the block does not say what happens');
    must(await form.getByRole('button', { name: 'Create ticket' }).isVisible(), 'the button is not Create ticket');
    must((await form.locator('.new-ticket-what').textContent()).includes('It waits for the other ticket.'), 'the line does not say that it waits');
    await shoot('new-start-after');
    await act('ticket.new', () => form.getByRole('button', { name: 'Create ticket' }).click());
    await page.waitForFunction(() => location.hash.startsWith('#ticket/'), null, { timeout: 30000 });
    const all = JSON.parse(orch('ticket', 'list', '--all', '--json'));
    const made = all.find(x => x.title === 'Write the sale newsletter with the new prices' || /sale newsletter/.test(x.title || ''));
    must(made, 'no ticket was made');
    const full = JSON.parse(orch('ticket', 'show', made.id, '--json'));
    must(full.status === 'waiting' && full.waiting_on?.kind === 'ticket' && full.waiting_on?.on === 'review',
      'the new ticket does not wait on the other ticket: ' + JSON.stringify([full.status, full.waiting_on]));
    must(!full.prepare || full.prepare.state !== 'preparing', 'a waiting ticket was prepared');
    await reload();
    const card = page.locator('.wait-card').first();
    await card.waitFor();
    must((await card.textContent()).includes(`This ticket waits until ${otherKey} · Pricing page for the spring sale is in Review. Then press Start now.`), 'the waiting card does not say after which ticket it starts');
    must((await text()).includes(`Waits until ${otherKey} is in Review`), 'the status line does not say when it starts');
    await shoot('ticket-waiting');
    // ORCH-5104: a third ticket after this one: this one only waits, so its line says Waiting, never Needs you
    const third = JSON.parse(orch('ticket', 'new', 'Print the sale flyer', '--start-when', made.id, '--json'));
    await open('#ticket/' + third.id);
    await reload();
    const chain = page.locator('.wait-card').first();
    await chain.waitFor();
    must((await chain.textContent()).includes(`${made.key || made.id} is Waiting now.`), 'the chain card does not say the other ticket is Waiting: ' + await chain.textContent());
    await shoot('ticket-chain');
    orch('ticket', 'status', third.id, 'dropped');
    await open('#ticket/' + other.id);
    const next = page.locator('.wait-card.next');
    await next.waitFor();
    must((await next.textContent()).includes('waits until this is in Review'), 'the other ticket does not say what starts next');
    await shoot('ticket-other');
    await open('#ticket/' + made.id);
    await page.locator('.wait-card').first().waitFor();
    orch('ticket', 'status', other.id, 'review');
    await reload();
    await page.locator('.wait-card').filter({ hasText: 'This ticket can start now.' }).waitFor({ timeout: 30000 });
    must(JSON.parse(orch('needs', '--json')).some(r => r.ticket === made.id && /can start now/.test(r.text)), 'orch needs does not list it');
    await shoot('ticket-ready');
    // the other ticket is not ready again: else automation rightly starts this one and the card is gone
    orch('ticket', 'status', other.id, 'ready');
    orch('addon', 'add', 'automation', '--yes');
    try {
      await reload();
      await page.locator('.wait-card').filter({ hasText: 'starts by itself when' }).waitFor({ timeout: 30000 });
      await shoot('ticket-automation-on');
    } finally { orch('addon', 'remove', 'automation'); }
    await reload();
    await page.locator('.wait-card').filter({ hasText: 'This ticket waits until' }).waitFor({ timeout: 30000 });
    await act('ticket.patch', () => page.getByRole('button', { name: 'Remove the wait' }).click());
    await reload();
    const after = JSON.parse(orch('ticket', 'show', made.id, '--json'));
    must(after.status === 'ready' && !after.waiting_on, 'Remove the wait did not move it to To do: ' + JSON.stringify([after.status, after.waiting_on]));
    must(!(await page.locator('.wait-card').count()), 'the waiting card is still shown after Remove the wait');
    // the other ticket is dropped: the watcher's one question (Start anyway / Drop it too) shows on the waiting ticket
    const first = JSON.parse(orch('ticket', 'new', 'Photos for the new chairs', '--json'));
    const waits = JSON.parse(orch('ticket', 'new', 'Catalogue page with the chair photos', '--start-when', first.id, '--json'));
    orch('ticket', 'status', first.id, 'dropped');
    orch('run', 'tend');
    await open('#ticket/' + waits.id);
    await page.getByRole('button', { name: 'Start anyway' }).waitFor({ timeout: 15000 });
    await page.locator('main').getByText('was dropped').first().waitFor({ timeout: 15000 });   // the waiting ticket says why it asks
    must(await page.getByRole('button', { name: 'Drop it too' }).isVisible(), 'Drop it too is not offered');
    must(!(await page.locator('.wait-card').count()), 'the waiting card shows beside the question');
    await shoot('ticket-dropped');
  },
};
