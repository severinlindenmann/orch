// ORCH-4520 (owner approved draft B3 on ORCH-4507): the Tickets page's Queue tab. A ticket in To do shows under Next in
// line with the ticket that starts after it as a tree under it ("when in Review"); a click on the chain lights it; the
// person raises Helpers working at once and turns Prepare new tickets when I save off under More settings (both stay after a
// reload, both are put back); sets a priority and takes the wait off from the row menus (Don't wait: the ticket joins
// the line on its own). Pictures at 1280, 1920 and 390 with --out.
module.exports = {
  name: 'Tickets: the Queue tab shows the line and its chains, changes start settings and waits',
  covers: ['page:tickets', 'setting.set', 'prepare.set', 'ticket.edit', 'ticket.wait', 'ticket.patch'],
  async run({ page, open, reload, act, must, orchAsPerson, python, shot }) {
    const id = (...w) => { const out = orchAsPerson(...w, '--json'); try { return JSON.parse(out).id; } catch (e) { return (out.match(/t_[a-z0-9]+/) || [])[0]; } };
    const k = key => page.locator(`[data-key="${key}"]`);
    // Next in line shows its first 8 rows and At a set time its first 3. Tickets that earlier click-throughs of the lane
    // left there stand before a new one, so its row can be behind "Show N more": press that, as a person does
    // (24 Dec, group 6495: the ticket was the 9th in line and never came into view).
    const shown = async (row, secs = 15) => {
      for (const end = Date.now() + secs * 1000; Date.now() < end;) {
        if (await row.isVisible()) return row;
        for (const list of ['line', 'timed']) if (await k('queue-rest-' + list).isVisible()) await k('queue-rest-' + list).click({ timeout: 2000 }).catch(() => {});   // drawn again meanwhile: look again
        await page.waitForTimeout(200);
      }
      await row.waitFor({ timeout: 1000 });
      return row;
    };
    const first = id('ticket', 'new', 'Queue: write the welcome text');
    const after = id('ticket', 'new', 'Queue: check the welcome text');
    orchAsPerson('ticket', 'status', first, 'ready');
    orchAsPerson('wait', after, '--on', 'ticket:' + first, '--event', 'review');

    await open('#tickets?shelf=queue');
    await k('queue-page').waitFor({ timeout: 15000 });
    must((await k('shelf-queue').getAttribute('aria-current')) === 'page', 'the Queue tab is not marked');
    await shown(k('queue-chain-' + first));
    const chain = k('queue-chain-' + first);
    must(/Queue: check the welcome text/.test(await chain.innerText()), 'the waiting ticket is not under the one it starts after');
    must(/when in Review/.test(await chain.innerText()), 'the chain does not say when it starts');
    must(/helpers? (is|are) working, \d+ tickets? (is|are) in line/.test(await k('queue-say').innerText()), 'the sentence on top is missing');
    // a click beside the names lights the chain and dims the rest
    await chain.locator('.chain-tree').click({ position: { x: 4, y: 4 } });
    must(/is-on/.test(await chain.getAttribute('class')), 'a click on the chain did not light it');
    await shot('queue', chain);

    // Helpers working at once: one click up, stays after a reload, back down
    const auto = async () => Number(await k('queue-v-auto').innerText());
    const was = await auto();
    await act('setting.set', () => k('queue-step-auto1').click());
    await page.getByText(/orch now starts no more helpers by itself while/).first().waitFor({ timeout: 10000 });
    await reload();
    await k('queue-v-auto').waitFor({ timeout: 15000 });
    must(await auto() === was + 1, 'Helpers working at once did not stay one higher after a reload');
    await act('setting.set', () => k('queue-step-auto-1').click());
    await reload();
    await k('queue-v-auto').waitFor({ timeout: 15000 });
    must(await auto() === was, 'Helpers working at once did not go back');

    // More settings: Prepare new tickets when I save off, stays off, back on
    await k('queue-more-btn').click();
    const prep = k('queue-switch-prepare');
    must((await prep.getAttribute('aria-checked')) === 'true', 'Prepare new tickets when I save is not on at first');
    await act('prepare.set', () => prep.click());
    await reload();
    await k('queue-more-btn').click();
    await prep.waitFor({ timeout: 15000 });
    must((await prep.getAttribute('aria-checked')) === 'false', 'Prepare new tickets when I save did not stay off');
    await shot('queue-more', k('queue-more'));
    await act('prepare.set', () => prep.click());
    await page.keyboard.press('Escape');

    // the row menu: High priority on the first ticket
    const menu = async tid => { await (await shown(k('queue-menu-btn-' + tid))).click(); return k('queue-menu-' + tid); };
    let m = await menu(first);
    await act('ticket.edit', () => m.getByRole('menuitemradio', { name: 'High' }).click());
    await reload();
    m = await menu(first);
    must((await m.getByRole('menuitemradio', { name: 'High' }).getAttribute('aria-checked')) === 'true', 'High priority did not stay after a reload');
    await page.keyboard.press('Escape');
    await page.mouse.click(5, 5);

    // Don't wait: the second ticket leaves the chain and joins the line by itself
    m = await menu(after);
    await act('ticket.wait', () => m.getByRole('menuitem', { name: 'Don’t wait' }).click());
    await reload();
    await shown(k('queue-chain-' + after));
    must(!/Queue: check the welcome text/.test(await k('queue-chain-' + first).innerText()), 'after Don’t wait the ticket still hangs under the first one');

    // ORCH-4959, ORCH-5291: the ticket another one waits for (by its id) has its key and title when it is in Backlog, no
    // id anywhere on the tab at a desk or a phone width, and a chain at a set time shows once
    const parked = id('ticket', 'new', 'Queue: pick the greeting'), then = id('ticket', 'new', 'Queue: print the greeting');
    const later = id('ticket', 'new', 'Queue: open the shop'), last = id('ticket', 'new', 'Queue: greet the first guest');
    orchAsPerson('wait', then, '--on', 'ticket:' + parked, '--event', 'review');
    orchAsPerson('wait', later, '--until', '2031-03-04T09:00');
    orchAsPerson('wait', last, '--on', 'ticket:' + later, '--event', 'review');
    await reload();
    await k('queue-chain-' + parked).waitFor({ timeout: 15000 });
    await shown(k('queue-chain-' + later));
    const key = JSON.parse(orchAsPerson('ticket', 'show', parked, '--json')).key;
    const chainText = await k('queue-chain-' + parked).innerText();
    must(chainText.includes(key + ' Queue: pick the greeting') && /Queue: print the greeting/.test(chainText), 'the followed ticket in Backlog has no key and title: ' + chainText);
    const size = page.viewportSize();
    for (const width of [1280, 390]) {
      await page.setViewportSize({ width, height: 900 });
      // what is read and what a pointer or a screen reader is told
      const said = await page.locator('.queue-page').evaluate(el => [el.innerText, ...[...el.querySelectorAll('[title],[aria-label]')].map(n => n.title + ' ' + (n.getAttribute('aria-label') || ''))].join('\n'));
      must(!/\bt_[a-z0-9]+\b/.test(said), 'the Queue tab shows an internal id at ' + width + ': ' + said.match(/.*\bt_[a-z0-9]+\b.*/)?.[0]);
      must(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'the Queue tab scrolls sideways at ' + width);
    }
    await page.setViewportSize(size);
    await shot('queue-followed', k('queue-card-wait'));
    const named = await page.locator('.queue-body .queue-t').allInnerTexts();
    must(!named.some(n => /^t_/.test(n)), 'the Queue tab shows an internal id: ' + named);
    must(named.filter(n => n === 'Queue: greet the first guest').length === 1 && named.filter(n => n === 'Queue: open the shop').length === 1, 'the chain at a set time is not listed once: ' + named);
    // ORCH-4982: that chain cannot start: it says why and one click moves the ticket in Backlog to To do
    must(/is in Backlog · 1 ticket waits for it and cannot start/.test(await k('queue-chain-' + parked).innerText()), 'the chain does not say why it cannot start');
    await act('ticket.patch', () => k('queue-todo-' + parked).click());
    await reload();
    await shown(k('queue-card-next').locator(`[data-key="queue-chain-${parked}"]`));
    must(JSON.parse(orchAsPerson('ticket', 'show', parked, '--json')).status === 'ready', 'Move to To do did not move it');
    // a wait for something outside has its line on the Waiting card, open with Show
    const shop = id('ticket', 'new', 'Queue: order the paper');
    orchAsPerson('wait', shop, '--on', 'external:the shop calls back');
    await reload();
    await k('queue-show-other').click();
    await k('queue-row-' + shop).waitFor({ timeout: 10000 });
    must((await k('queue-show-other').getAttribute('aria-expanded')) === 'true', 'Show did not open the reason');
    // long lists are short: 8 rows, then the rest with one click
    const many = (code, ...rest) => python('import sys, json; from pathlib import Path; from orch import tickets as c; r = Path.cwd(); a = sys.argv[1:]\ndef put(i, s): c.patch(r, i, c.load(r, i)["revision"], json.dumps({"status": s}), "human:Test")\n' + code, ...rest);
    const extra = many('for n in range(9):\n    i = c.create(r, f"Queue: page {n + 1}", by="human:Test")["id"]; put(i, "ready"); print(i)').trim().split(/\s+/);
    await reload();
    await k('queue-rest-line').waitFor({ timeout: 15000 });
    must(await k('queue-card-next').locator('.queue-n').count() === 8, 'Next in line does not show 8 rows first');
    await k('queue-rest-line').click();
    must(await k('queue-card-next').locator('.queue-n').count() > 8, 'Show more did not show the rest');
    await shot('queue-waiting', k('queue-card-wait'));
    many('for i in a: put(i, "open")', then, later, last, parked, shop, ...extra);  // one process, not one each
    // ORCH-4846: Don't start by itself, then Undo, on a ticket that waits for a time and for another ticket: both are back
    const timed = id('ticket', 'new', 'Queue: send the welcome text');
    orchAsPerson('wait', timed, '--on', 'ticket:' + first, '--event', 'done');
    orchAsPerson('wait', timed, '--until', '2031-03-04T09:00', '--also');
    const waits = () => { const t = JSON.parse(orchAsPerson('ticket', 'show', timed, '--json')); return {status:t.status, on:t.waiting_on, all:(t.waits || []).map(w => [w.kind, w.until || w.ref, w.on || ''].join(' ')).sort()}; };
    const before = waits();
    must(before.status === 'waiting' && before.on.kind === 'time' && before.all.length === 2, 'the ticket does not wait for both at first: ' + JSON.stringify(before));
    await reload();
    await shown(k('queue-row-' + timed));
    m = await menu(timed);
    await act('ticket.patch', () => m.getByRole('menuitem', { name: 'Don’t start by itself' }).click());
    const undo = page.getByRole('button', { name: 'Undo' }).last();
    await undo.waitFor({ timeout: 10000 });
    must(waits().status === 'open', 'Don’t start by itself did not move it to Backlog');
    await act('ticket.wait', () => undo.click());
    must(JSON.stringify(waits()) === JSON.stringify(before), 'Undo did not put both waits back: ' + JSON.stringify(waits()));
    await reload();
    await shown(k('queue-row-' + timed));
    await shot('queue-undo', k('queue-timed'));
    orchAsPerson('ticket', 'status', timed, 'open');
    orchAsPerson('ticket', 'status', first, 'open');
    orchAsPerson('ticket', 'status', after, 'open');
  },
};
