// Full test 04 (ORCH-6732), Review and ticket page, each step as the walk found it: a picture named with an umlaut
// shows on a card; a chosen answer stays when another card arrives; a press of half a second on an answer counts;
// a question answered in two windows at once says whose answer counts; a replaced ticket's history says Superseded;
// with the people list on, another person's browser does not take the computer's history lines for its own.
// Review is walked at 1280 and 390 wide.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Review and ticket page: the six faults of full test 04',
  covers: ['page:review', 'ticket.patch'],
  async run({ page, open, reload, act, must, orch, orchAsPerson, python, until, workspace }) {
    const make = title => python('import sys; from pathlib import Path; from orch import tickets; '
      + 'print(tickets.create(Path.cwd(), sys.argv[1], "agent:standin")["id"])', title).trim();
    const waiting = (tid, what) => until(st => (st.review?.cards || []).some(c => c.ticket === tid), what);
    const card = () => page.locator('.swipe-card[data-item]').first();
    const pictureWidth = () => page.waitForFunction(() => {
      const img = [...document.querySelectorAll('.swipe-card img')].find(i => i.getAttribute('src')?.includes('/api/file'));
      return !!img && img.complete && img.naturalWidth > 0;
    }, null, { timeout: 15000 }).then(() => true, () => false);

    await open('#home');
    // 1: a draft picture called Büro.png
    const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGP8z8DAwMDAxAADjAwMABMGAQPgR5ZDAAAAAElFTkSuQmCC', 'base64');
    fs.writeFileSync(path.join(workspace, 'Büro.png'), png);
    const pic = make('Office picture');
    orch('ask', pic, 'Good like this?', '--draft', 'Picture', '--file', 'Büro.png', '--then', 'go on');
    await waiting(pic, 'the picture card');

    const sizes = [[1280, 800], [390, 844]];
    for (const [i, [width, height]] of sizes.entries()) {
      await page.setViewportSize({ width, height });
      await open('#review?card=' + encodeURIComponent(`core:q:${pic}:q1`));
      await card().waitFor();
      must(await pictureWidth(), `the picture Büro.png does not show on the card (${width} wide)`);

      // 3: a press of half a second on an answer chooses it
      const t = make('Colour ' + width);
      orch('ask', t, 'Which colour?', '--choose', 'Colour', '--option', 'A=Red', '--option', 'B=Blue', '--why', 'The poster needs one.', '--then', 'go on');
      await waiting(t, 'the colour card');
      await open('#home');
      await open('#review?card=' + encodeURIComponent(`core:q:${t}:q1`));
      const red = page.locator('.swipe-card .swipe-opt[data-opt="A"]').first();
      await red.waitFor();
      await page.waitForTimeout(500);  // the card's own entrance: a press while it moves does not count
      await red.hover();
      await page.mouse.down();
      await page.waitForTimeout(600);
      await page.mouse.up();
      await page.waitForTimeout(300);
      must(await red.getAttribute('aria-pressed') === 'true', `a press of 0.6 s on an answer did nothing (${width} wide)`);

      // 2: another card arrives: the chosen answer stays chosen
      if (await red.getAttribute('aria-pressed') !== 'true') await red.click();
      const other = make('Later question ' + width);
      orch('ask', other, `Arrived later ${i}?`, '--option', 'Yes', '--option', 'No');
      await waiting(other, 'the later card');
      // the deck reads the list again by itself: wait until it names the new card, else nothing was tested
      await page.waitForFunction(title => document.body.textContent.includes(title), `Arrived later ${i}?`, { timeout: 20000 });
      await page.waitForTimeout(6000);
      must(await red.getAttribute('aria-pressed') === 'true', `the chosen answer was unchosen when another card arrived (${width} wide)`);
    }

    // 5: answered in another window at the same moment: the cached copy does not hold that answer yet
    for (const [width, height] of sizes) {
      await page.setViewportSize({ width, height });
      const t = make('Twice ' + width);
      orch('ask', t, 'Which colour?', '--option', 'Red', '--option', 'Blue');
      await waiting(t, 'the two-window question');
      await open('#home');
      await open('#ticket/' + t);
      const q = page.locator('[data-question]').first();
      await q.getByText('Red').first().waitFor();
      const stale = await (await page.request.get(new URL('/api/state?fresh=1', page.url()).href)).json();
      // as in the walk: the page has not polled yet, and the server's cached copy (what an ordinary read gets) still
      // shows the question open. Polls say "nothing new" until the refused click; the first plain read gets that copy.
      let refused = false, cached = true;
      page.on('response', r => { if (r.url().endsWith('/api/act')) refused = true; });
      await page.route('**/api/state**', route => {
        const url = route.request().url();
        if (url.includes('have=')) return refused ? route.continue() : route.fulfill({ json: { unchanged: true, rev: stale.rev } });
        if (url.endsWith('/api/state') && cached) { cached = false; return route.fulfill({ json: stale }); }
        return route.continue();
      });
      orchAsPerson('answer', t, 'q1', 'Blue');
      await page.evaluate(() => { window.ct_said = ''; new MutationObserver(() => { const m = /[^\n]*already answered[^\n]*/i.exec(document.body.innerText); if (m) window.ct_said = m[0]; }).observe(document.body, { subtree: true, childList: true, characterData: true }); });
      await q.getByText('Red').first().click();
      await act('answer', async () => {
        const send = q.getByRole('button', { name: /^(Send|Answer|Confirm|Use)/ });
        if (await send.count()) await send.first().click();
      }, { refused: true });
      const said = await (await page.waitForFunction(() => window.ct_said, null, { timeout: 15000 })).jsonValue();
      must(/Already answered: Blue/.test(said) && !/\bq1\b/.test(said), `the second window says "${said}" (${width} wide)`);
      await page.unroute('**/api/state**');
    }

    // 6: a ticket set to Superseded: Latest says so
    await page.setViewportSize({ width: 1280, height: 800 });
    const old = make('Old poster'), fresh = make('New poster');
    await until(st => [old, fresh].every(id => (st.tickets || []).some(t => t.id === id)), 'both posters');
    await open('#ticket/' + old);
    await page.locator('summary[data-key^="ticket-actions-"]').click();
    await page.locator('[data-key="ticket-move-superseded"]').click();
    const dlg = page.locator('dialog[open]');
    await dlg.locator('select').selectOption(fresh, { force: true });
    await act('ticket.patch', () => dlg.getByRole('button', { name: 'Move to Superseded' }).click());
    await open('#ticket/' + old + '?tab=activity');
    await page.getByText(/moved it to Superseded/).locator('visible=true').first().waitFor({ timeout: 15000 });
    for (const [width, height] of sizes) {
      await page.setViewportSize({ width, height });
      await page.getByText(/moved it to Superseded/).locator('visible=true').first().waitFor({ timeout: 15000 });
      must(!/moved it to Won.t do/.test(await page.locator('main').innerText()), `the history of the replaced ticket says Won't do (${width} wide)`);
    }

    // 4: the owner is known, another person's browser: who made a ticket is still the person at the computer
    orchAsPerson('ticket', 'new', 'Made at the computer');
    python('from pathlib import Path; from orch import people, whoami; root = Path.cwd(); whoami.choose(root, "Anna", add=True); '
      + 'people._relay_phones = lambda r: [{"id": "ph_ctlost0001", "name": "Old phone"}]; people.cut(root, "ph_ctlost0001")');
    const made = python('from pathlib import Path; from orch import tickets; '
      + 'print([t["id"] for t in (tickets.load(Path.cwd(), p.stem) for p in Path(".orch/tickets").glob("t_*.json")) if t["title"] == "Made at the computer"][0])').trim();
    await until(st => st.machine_person === 'Anna' || (st.tickets || []).some(t => t.id === made), 'the people list');
    await reload();
    for (const [width, height] of sizes) {
      await page.setViewportSize({ width, height });
      await open('#ticket/' + made + '?tab=activity');
      await page.evaluate(() => { window.orchBrowserPerson = 'Lea'; window.dispatchEvent(new CustomEvent('orch:person', { detail: 'Lea' })); });
      await page.waitForTimeout(1000);
      const said = await page.locator('main').innerText();
      must(!/Lea\s*·?\s*Ticket created/.test(said) && !/Lea created/.test(said), `the history names whoever looks as the maker (${width} wide)`);
      must(/Anna\s*·?\s*Ticket created/.test(said), `the history does not name the person at the computer (${width} wide): ${said.match(/.*Ticket created/)?.[0]}`);
      await page.evaluate(() => { window.orchBrowserPerson = null; });
    }
    await page.setViewportSize({ width: 1280, height: 800 });
    await open('#review');
  },
};
