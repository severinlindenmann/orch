// Review by what really waits (ORCH-5059, owner picked A on 23 Dec): the list stands under Work waits, Look at the
// result and Can wait, each row under Work waits says what it holds, and a wide page shows three numbers over the cards
// with the names of what waits. A phone keeps the one sentence alone. An answer changes the numbers, also after a reload.
module.exports = {
  name: 'Review: three groups by what waits and three numbers on top; a phone keeps the sentence',
  covers: ['page:review'],
  async run({page, open, reload, orch, orchAsPerson, python, until, must, shot}) {
    const made = [];
    const make = title => {
      const tid = python('import sys; from pathlib import Path; from orch import tickets; print(tickets.create(Path.cwd(), sys.argv[1], "agent:standin")["id"])', title).trim();
      made.push(tid);
      return tid;
    };
    const size = page.viewportSize();
    try { await walk(); } finally {
      await page.setViewportSize(size);
      for (const tid of made) { try { orchAsPerson('ticket', 'status', tid, 'dropped'); } catch (e) { /* already closed */ } }
    }
    async function walk() {
      const busy = make('Menu for the summer party');
      orch('check', 'add', busy, 'Print the menu');
      orch('ask', busy, 'Which paper should the menu be printed on?', '--option', 'Cream', '--option', 'White', '--recommend', 'Cream');
      const idle = make('Ideas for next spring');
      orch('ask', idle, 'Should the spring menu have a soup?', '--option', 'Yes', '--option', 'No', '--recommend', 'Yes');
      const done = make('Shopping list for Friday');
      orch('check', 'add', done, 'Write the list');
      orch('check', 'done', done, 'c1', '--note', 'The list is written.');
      orch('ticket', 'summary', done, 'The list has twelve things to buy.');
      orch('ticket', 'status', done, 'done');
      const ids = ['core:q:' + busy + ':q1', 'core:q:' + idle + ':q1', 'core:review:' + done];
      await open('#home');
      await until(s => ids.every(id => (s.review?.cards || []).some(c => c.id === id && c.waits)), 'the three cards say what waits', 120);
      await open('#review');
      const side = page.locator('.review-side');
      await side.locator('[data-review-waits]').first().waitFor();
      const heads = await side.locator('[data-review-waits]').evaluateAll(ns => ns.map(n => n.dataset.reviewWaits));
      const order = ['work', 'result', 'can_wait'];
      must(JSON.stringify(heads) === JSON.stringify(order.filter(g => heads.includes(g))), 'the headings are out of order: ' + heads);
      const tiles = page.locator('[data-review-tile]');
      must(await tiles.count() === 3, 'three numbers on top, not ' + await tiles.count());
      const tile = async g => ({n: Number(await page.locator('[data-review-tile="' + g + '"] .stat-value').innerText()),
        line: await page.locator('[data-review-tile="' + g + '"] .stat-delta').innerText()});
      const work = await tile('work'), wait = await tile('can_wait'), result = await tile('result');
      must(work.n >= 1 && wait.n >= 1 && result.n >= 1, 'every group has a card: ' + JSON.stringify([work, result, wait]));
      must(/open tasks on|releases|pull request|waiting tickets|stopped work/i.test(work.line), 'the line under Work waits names what waits: ' + work.line);
      const sentence = await page.locator('main [data-key="heading"] p').first().innerText();
      must(sentence.includes(work.n + (work.n === 1 ? ' answer gets' : ' answers get') + ' work moving again.'), 'the sentence and the number differ: ' + sentence + ' / ' + work.n);
      const badge = Number(await page.locator('.sidebar a[href="#review"] .count').first().innerText());
      must(work.n + wait.n + result.n === badge, 'the three numbers do not add up to the menu number ' + badge);
      const all = side.getByRole('button', {name:/^All/});
      if (await all.count()) await all.first().click();
      // a ticket alone in the list has its own row; under Work waits the row names what it holds
      const workRow = side.locator('[data-review-waits="work"] [data-review-row]', {hasText:'Which paper'});
      must(await workRow.locator('[data-review-holds]').innerText() === 'holds a task', 'the row does not say what it holds');
      must(await side.locator('[data-review-waits="can_wait"] [data-review-row]', {hasText:'soup'}).count() === 1, 'the idle question is not under Can wait');
      await shot('three-groups');

      // an answer moves the numbers, and a reload keeps them
      orchAsPerson('answer', busy, 'q1', 'Cream');
      await until(s => !(s.review?.cards || []).some(c => c.id === ids[0]), 'the answered card left');
      await reload();
      await open('#review');
      await page.locator('[data-review-tile="work"]').first().waitFor();
      must((await tile('work')).n === work.n - 1, 'Work waits did not go down by one');

      // a phone: the sentence alone, no numbers
      await page.setViewportSize({width:390, height:844});
      await open('#review');
      await page.locator('.review-bar .review-bar-list').click();
      const sheet = page.locator('dialog[data-review-sheet]');
      await sheet.waitFor();
      must(await page.locator('[data-review-tile]:visible').count() === 0, 'numbers on a phone');
      must(/(work moving again|needs? you)/.test(await sheet.innerText()), 'the sentence is missing on a phone');
      await shot('phone-list');
      await page.keyboard.press('Escape');
    }
  }
};
