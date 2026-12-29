// One ticket's same-worded questions are one card on Review (ORCH-5197, owner picked A on ORCH-5059, 23 Dec): a row
// each, one answer for all, or one opened to answer it alone. The ticket's other questions stand together as one row,
// a question of another ticket never joins, and the menu number, the list and the headings count the same.
module.exports = {
  name: 'Review: same-worded questions of one ticket are one card, answered together or one alone',
  covers: ['review.answer', 'page:review'],
  async run({page, open, reload, orch, orchAsPerson, python, until, must, shot}) {
    const make = title => python('import sys; from pathlib import Path; from orch import tickets; print(tickets.create(Path.cwd(), sys.argv[1], "agent:standin")["id"])', title).trim();
    const size = page.viewportSize(), tid = make('Website releases'), other = make('Shop releases');
    try { await walk(); } finally {
      await page.setViewportSize(size);
      for (const t of [tid, other]) { try { orchAsPerson('ticket', 'status', t, 'dropped'); } catch (e) { /* already closed */ } }
    }
    async function walk() {
      const ask = (t, n, fact) => orch('ask', t, 'The check of pull request #' + n + ' found a problem. Keep it waiting?', '--option', 'Keep it waiting', '--option', 'Let it in', '--recommend', 'Keep it waiting', '--fact', fact);
      orch('check', 'add', tid, 'Publish the website');
      ask(tid, 31, 'An old price shows for a minute'); ask(tid, 34, 'A long name breaks the voucher'); ask(tid, 36, 'The list is not sorted'); ask(tid, 38, 'The mail goes out twice');
      orch('ask', tid, 'Which day fits the new website?', '--option', 'Monday', '--option', 'Friday', '--recommend', 'Monday');
      orch('ask', tid, 'Should guests hear about the new website?', '--option', 'Yes', '--option', 'No', '--recommend', 'No');
      ask(other, 77, 'Another shop');
      const id = n => 'core:q:' + tid + ':q' + n;
      const answers = () => JSON.parse(python('import json,sys; from pathlib import Path; from orch import tickets; print(json.dumps({q["id"]: q.get("answer") for q in tickets.load(Path.cwd(), sys.argv[1])["questions"]}))', tid));
      await open('#home');
      await until(s => [1, 2, 3, 4, 5, 6].every(n => (s.review?.cards || []).some(c => c.id === id(n))) && (s.review.cards.find(c => c.id === id(1)) || {}).joint, 'the questions are on Review', 120);
      await open('#review?card=' + encodeURIComponent(id(2)));
      const card = page.locator('.swipe-card:not([aria-hidden])').first(), rows = card.locator('.swipe-joint-row');
      await rows.first().waitFor();
      must(await rows.count() === 4, 'four rows, not ' + await rows.count());
      must((await card.locator('.swipe-decide').innerText()).includes('The check of 4 pull requests found a problem.'), 'the card names all four');
      must((await rows.nth(1).innerText()).includes('Pull request #34') && (await rows.nth(1).innerText()).includes('voucher'), 'a row says what it is about');
      must((await page.locator('.swipe-bar-then').innerText()).includes('One answer for all 4'), 'the bar says what one answer does');
      // the numbers agree, and the ticket's other cards are one row
      const side = page.locator('.review-side'), badge = async () => Number(await page.locator('.sidebar a[href="#review"] .count').first().innerText());
      const total = await badge();
      must((await side.locator('.review-list-head').innerText()).includes(total + ' waiting'), 'the list and the menu number differ');
      must(Number(await page.locator('button[data-show="deck"] .meta').first().innerText()) === total, 'the Waiting tab and the menu number differ');
      const all = side.getByRole('button', {name:/^All/});
      if (await all.count()) await all.first().click();
      must(await side.locator('[data-review-group]', {hasText:'2 · Website releases'}).count() === 1, 'the other two cards are not one row');
      must(await side.locator('[data-review-row]', {hasText:'pull request #77'}).count() === 1, 'a question of another ticket joined');
      await shot('joint', null, [[1280, 800], [1920, 1080], [390, 844], [320, 700]]);
      for (const [w, h] of [[1920, 1080], [390, 844], [320, 700]]) {
        await page.setViewportSize({width:w, height:h}); await page.waitForTimeout(400);
        must(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'the page scrolls sideways at ' + w);
      }
      await page.setViewportSize(size);

      // one alone
      await rows.nth(1).locator('.swipe-alone').click();
      await card.getByRole('button', {name:'Answer all 4 together'}).waitFor();
      must((await card.locator('.swipe-decide').innerText()).includes('pull request #34'), 'the row opened another question');
      await shot('alone');
      await card.getByRole('button', {name:'Answer all 4 together'}).click();
      await rows.first().waitFor();
      must(await rows.count() === 4, 'back to all four');
      await rows.nth(1).locator('.swipe-alone').click();
      await card.locator('.swipe-together').waitFor();
      await card.locator('.swipe-opt', {hasText:'Let it in'}).first().click();
      const use = page.locator('.swipe-act.ok');
      if (await use.isVisible()) await use.click();
      await until(s => !(s.review?.cards || []).some(c => c.id === id(2)), 'the one answer is saved', 60);
      must(JSON.stringify(answers()) === JSON.stringify({q1:null, q2:'Let it in', q3:null, q4:null, q5:null, q6:null}), 'only that one is answered: ' + JSON.stringify(answers()));

      // Undo takes all of them back, then one answer for the three that are left
      await reload();
      await open('#review?card=' + encodeURIComponent(id(1)));
      await rows.first().waitFor();
      must(await rows.count() === 3, 'three are left');
      const opt = card.locator('.swipe-opt', {hasText:'Keep it waiting'}).first();  // Undo keeps the pick: a second tap would take it off
      const pick = async () => { if (await opt.getAttribute('aria-pressed') !== 'true') await opt.click(); await page.locator('.swipe-act.ok').click(); };
      const before = await badge();
      await pick();
      await page.getByRole('button', {name:'Undo'}).first().click();
      await rows.first().waitFor();
      must(answers().q1 === null, 'Undo saved nothing');
      await pick();
      await until(s => ![1, 3, 4].some(n => (s.review?.cards || []).some(c => c.id === id(n))), 'one answer for all is saved', 60);
      const got = answers();
      must(['q1', 'q3', 'q4'].every(q => got[q] === 'Keep it waiting') && got.q2 === 'Let it in' && got.q5 === null && got.q6 === null, 'one answer per question: ' + JSON.stringify(got));
      await reload();
      await open('#review');
      await page.locator('.review-list-head').first().waitFor();
      must(await badge() === before - 3, 'the menu number went down by three');
    }
  }
};
