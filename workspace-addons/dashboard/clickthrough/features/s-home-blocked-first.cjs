// Home A (ORCH-3902, owner picked A on ORCH-3699; was O-01 D): blocked work first, each one line with one action; then
// Needs you: a plain question answers in its row (5 s Undo, the ticket page's send), a result to check offers Close it
// and Comment (its Review card); one row says the tickets done today. Checked at 1440, 1920, 390 and 320 (no page
// scrolls sideways, nothing runs past the right edge).
module.exports = {
  name: 'Home: blocked work first, Needs you answers in its row, done today',
  covers: ['page:home', 'answer'],
  async run({ page, open, reload, must, orch, orchAsPerson, python, workspace, until, shot }) {
    // every other open question is answered or taken back first, so Needs you shows what this walk makes
    for (const t of JSON.parse(orch('ticket', 'list', '--json'))) {
      for (const q of t.questions || []) {
        if (q.answer != null) continue;
        try { orchAsPerson('answer', t.id, q.id, q.recommended || (q.options || [])[0] || 'OK'); }
        catch (_) { try { orch('ask', t.id, 'Not needed for this click-through.', '--take-back', q.id); } catch (_e) { /* a card stays */ } }
      }
    }
    const asked = JSON.parse(orch('ticket', 'new', 'Blocked walk: pick the banner colour', '--json')).id;
    orch('ask', asked, 'Which colour should the summer banner have?', '--option', 'Sea blue', '--option', 'Sun yellow', '--recommend', 'Sea blue');
    const left = JSON.parse(orchAsPerson('ticket', 'new', 'Blocked walk: paint the meeting room', '--json')).id;
    orchAsPerson('ticket', 'status', left, 'review');
    // what the Reviewer's pass keeps when it leaves a ticket for the person (orch/reviewer.py remember_left)
    python('import json, sys; from pathlib import Path; from orch import runs\n' +
      'p = runs.run_dir(Path(sys.argv[1])) / "reviewer.json"; p.parent.mkdir(parents=True, exist_ok=True)\n' +
      'd = json.loads(p.read_text()) if p.exists() else {}\n' +
      'd[sys.argv[2]] = {"left": "too big for a small fix (25 files, 4070 lines; small is 10 and 300)."}\n' +
      'p.write_text(json.dumps(d))', workspace, left);
    const done = JSON.parse(orchAsPerson('ticket', 'new', 'Blocked walk: order new chairs for the meeting room after the paint has dried and the old ones are gone', '--json')).id;
    orch('check', 'add', done, 'Order them');
    orch('check', 'done', done, 'c1', '--summary', 'Twelve chairs ordered, they arrive on Friday.', '--note', 'From the supplier.');
    orchAsPerson('ticket', 'status', done, 'done');
    // a tool that stopped working: the one kind of blocked row a click-through can make without a helper
    orchAsPerson('logins', 'add', 'portal', '--command', 'false', '--label', 'Team portal', '--how', 'Log in to the team portal in your browser.');
    orchAsPerson('logins');

    await open('#home');
    await until(s => (s.logins?.items || []).some(i => i.name === 'portal') && (s.needs || []).some(n => n.ticket === asked), 'the stopped tool and the question in the page state');
    await reload();
    const blocked = page.locator('[data-key="blocked"]');
    const row = blocked.locator('[data-key="login-stopped-portal"]');
    await row.waitFor({ timeout: 15000 });
    const said = await row.innerText();
    must(/Team portal .*(stopped working|cannot be reached|is not signed in yet)/.test(said), 'the blocked row does not say what stopped: ' + said);
    must(!/terminal|this computer/i.test(said), 'the blocked row sends the person to a terminal: ' + said);
    must(await row.locator('button, a.btn').count() === 1, 'a blocked row has more or less than one action: ' + said);
    must(/^Blocked now/.test(await blocked.innerText()), 'the first card is not Blocked now');
    // ORCH-3401: one Blocked count: the card's number and `orch counts` say the same
    const cardN = (await blocked.locator('[data-key="blocked-count"]').innerText()).trim();
    const cliN = (/Blocked: (\d+)/.exec(orch('counts')) || [])[1];
    must(cardN === cliN && Number(cliN) >= 1, `the Blocked counts differ: card ${cardN}, orch counts ${cliN}`);

    // Needs you: the plain question answers in its row, the Reviewer's ticket is a result with Close it and Comment
    const needs = page.locator('[data-key="needs-card"]');
    const qrow = needs.locator(`[data-need-row="core:q:${asked}:q1"]`);
    await qrow.waitFor({ timeout: 15000 });
    must(/Which colour should the summer banner have\?/.test(await qrow.innerText()), 'the question row does not say the question: ' + await qrow.innerText());
    must(await qrow.getByRole('button', { name: 'Sea blue' }).count() === 1 && await qrow.getByRole('button', { name: 'Sun yellow' }).count() === 1, 'a plain question does not answer in its row');
    const rrow = needs.locator(`[data-need-row="core:review:${left}"]`);
    await rrow.waitFor({ timeout: 15000 });
    must(await rrow.getByRole('link', { name: 'Comment' }).count() === 1, 'the result row has no Comment: ' + await rrow.innerText());
    must(/paint the meeting room/.test(await rrow.locator('.short-title').innerText()) && /Result ready/.test(await rrow.locator('.short-fact').innerText()), 'the result row is not headed by its ticket: ' + await rrow.innerText());
    must(await page.locator('main .btn.primary').count() <= 1, 'more than one filled button on Home');

    const doneRow = page.locator('[data-key="done-today"]');
    await doneRow.waitFor();
    must(/\d+ tickets? done today/.test(await doneRow.innerText()) && /Last: Blocked walk: order new chairs/.test(await doneRow.innerText()), 'the done row does not say today and the last one: ' + await doneRow.innerText());
    must(await page.locator('[data-key="tiles"], [data-key="review-line"], [data-key="finished-today"]').count() === 0, 'Home still has the number row, the Review line or Finished');

    const order = await page.evaluate(() => ['blocked', 'needs-card', 'done-today'].map(k => document.querySelector(`main [data-key="${k}"]`).getBoundingClientRect().top));
    must(order.every((y, i) => !i || y > order[i - 1]), 'the order is not Blocked now, Needs you, done today: ' + order.join(', '));

    for (const [width, height] of [[1440, 900], [1920, 1080], [390, 844], [320, 700]]) {
      await page.setViewportSize({ width, height });
      await open('#home');
      await qrow.waitFor();
      const fit = await page.evaluate(() => {
        const vw = window.innerWidth, m = document.querySelector('main');
        const over = [...m.querySelectorAll('h1, h2, h3, p, a, button, span')].filter(e => { const r = e.getBoundingClientRect(); return r.width && r.right > vw + 1 && !e.parentElement.closest('.truncate'); })
          .map(e => e.tagName + ' "' + (e.innerText || '').trim().slice(0, 40) + '"');
        return { over, page: document.documentElement.scrollWidth - vw };
      });
      must(!fit.over.length, `at ${width} something on Home runs past the right edge: ` + fit.over.slice(0, 5).join(', '));
      must(fit.page <= 1, `at ${width} Home is ${fit.page} px wider than the window`);
    }
    await page.setViewportSize({ width: 1280, height: 900 });
    await open('#home');
    await qrow.waitFor();
    await shot('home');

    // Comment opens the result's card on Review with the comment box open and focused (ORCH-4802)
    await rrow.getByRole('link', { name: 'Comment' }).click();
    await page.waitForFunction(() => location.hash.startsWith('#review'), null, { timeout: 10000 });
    await page.locator('.swipe-sheet textarea').waitFor({ timeout: 15000 });
    await page.waitForFunction(() => !!document.activeElement?.closest('.swipe-sheet') && document.activeElement.tagName === 'TEXTAREA', null, { timeout: 5000 });

    // one click answers the question in its row: Undo for 5 s, then the ticket page's send
    await open('#home');
    await qrow.getByRole('button', { name: 'Sea blue' }).click();
    await qrow.getByRole('button', { name: /^Undo/ }).waitFor({ timeout: 5000 });
    await until(s => (s.tickets || []).some(t => t.id === asked && (t.questions || []).some(q => q.id === 'q1' && q.answer != null)), 'the answer on the ticket after the Undo time');
    must(/Sea blue/.test(orch('ticket', 'show', asked)), 'the ticket does not hold the answer');

    // the blocked row's one action leads to the place that fixes it
    await open('#home');
    await row.locator('button, a.btn').click();
    if (/Sign in/.test(said)) await page.waitForFunction(() => location.hash.startsWith('#settings'), null, { timeout: 10000 });

    orchAsPerson('logins', 'remove', 'portal');   // leave the workspace as it was for the next click-through
    orchAsPerson('logins');
    orchAsPerson('ticket', 'status', left, 'done');
  },
};
