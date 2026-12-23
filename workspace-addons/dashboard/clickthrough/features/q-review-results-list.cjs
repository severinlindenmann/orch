// ORCH-4902 (owner picked A, 22 Dec): finished results with nothing to look at are one card on Review, closed with one
// click. Three finished tickets without a picture, one with a picture and one with an open step. Then:
//  1. one card has three rows; the picture and the open step are not in it and keep their own cards
//  2. the list on the left names the ticket on every result row, never the helper's last words
//  3. Look opens one as its own card, the others stay together
//  4. Close all, then Undo: all are back and still in Review, also after a reload
//  5. Close all for real: the three tickets are Done, the other two still wait
const fs = require('node:fs');
const path = require('node:path');
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==', 'base64');

module.exports = {
  name: 'Review: finished results in one list, closed with one click',
  covers: ['page:review', 'review.answer'],
  async run({ page, open, reload, orch, orchAsPerson, python, until, must, shot, workspace }) {
    const made = [];
    try { await walk(); } finally { for (const tid of made) { try { orchAsPerson('ticket', 'status', tid, 'dropped'); } catch (e) { /* closed */ } } }
    async function walk() {
      const finish = (title, evidence, open = false) => {
        const tid = python('import sys; from pathlib import Path; from orch import tickets; print(tickets.create(Path.cwd(), sys.argv[1], "agent:standin")["id"])', title).trim();
        made.push(tid);
        orch('check', 'add', tid, title);
        orch('check', 'done', tid, 'c1', ...evidence);
        if (open) orch('check', 'add', tid, 'Tell the team');
        orch('ticket', 'summary', tid, 'Fixed, tests pass.');
        orchAsPerson('ticket', 'status', tid, 'review');
        return tid;
      };
      const RAN = n => ['--command', 'npm test', '--summary', n + ' checks passed'];
      const TITLES = ['Results walk: the search field keeps its words', 'Results walk: a long title stays on the screen', 'Results walk: a letter with two files keeps both'];
      const three = TITLES.map((t, i) => finish(t, RAN(i + 4)));
      fs.writeFileSync(path.join(workspace, 'results-walk.png'), PNG);
      const pic = finish('Results walk: the new banner', ['--file', 'results-walk.png', '--summary', 'The banner is drawn']);
      const half = finish('Results walk: the lunch list', RAN(2), true);
      const status = tid => python('import sys; from pathlib import Path; from orch import tickets; print(tickets.load(Path.cwd(), sys.argv[1])["status"])', tid).trim();

      await page.setViewportSize({ width: 1280, height: 900 });
      await open('#home');
      await until(s => made.every(id => (s.review?.cards || []).some(c => c.id === 'core:review:' + id)), 'all five results wait for review', 120);
      await open('#review');
      const host = page.locator('[data-key="review-host"]'), side = page.locator('.review-side');
      const all = side.locator('[data-review-more="all"]');
      await side.locator('[data-review-row]').first().waitFor();
      if (await all.count()) await all.click();
      const listRow = side.locator('[data-review-row="core:results"]');
      await listRow.click();
      const row = tid => host.locator('.swipe-results [data-row="core:review:' + tid + '"]');
      await row(three[0]).waitFor();
      for (const tid of three) must(await row(tid).count() === 1, 'a finished result is not in the list: ' + tid);
      must(await row(pic).count() === 0, 'a result with a picture is in the list');
      must(await row(half).count() === 0, 'a result with an open step is in the list');
      must((await row(three[0]).innerText()).includes('4 checks passed'), 'the row does not say what the person got');
      const total = await host.locator('.swipe-results [data-row]').count();
      must((await listRow.innerText()).includes(total + ' results ready to close'), 'the row on the left does not say how many');
      for (const [tid, t] of [[pic, 'the new banner'], [half, 'the lunch list']]) {
        must((await side.locator('[data-review-row="core:review:' + tid + '"]').innerText()).includes(t), 'a result row does not name its ticket: ' + t);
      }
      const badge = Number(await page.locator('.sidebar a[href="#review"] .count').first().innerText());
      must((await side.locator('.review-group-count').first().innerText()).startsWith(badge + ' '), 'the list and the menu badge say another number');
      for (const [w, h] of [[1280, 900], [1920, 1080], [390, 844]]) {
        await page.setViewportSize({ width: w, height: h });
        await row(three[0]).waitFor();
        must(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'the page scrolls sideways at ' + w);
        if (w !== 390) continue;
        // the phone's row and its sheet (ORCH-4905) count tickets too, so they say the menu badge's number
        const bar = page.locator('.review-bar .review-bar-list'), sheet = page.locator('dialog[data-review-sheet]');
        const said = (await bar.innerText()).trim();
        must(new RegExp('\\b' + badge + ' need you$').test(said), 'the row on the phone says "' + said + '", the menu badge ' + badge);
        await bar.click();
        must((await sheet.locator('.review-row', { hasText: total + ' results ready to close' }).count()) === 1, 'the sheet does not list the results as one row');
        must((await sheet.locator('[data-show="deck"]').innerText()).includes(String(badge)), 'Waiting in the sheet says another number');
        if (process.env.CT_SHOTS) await page.screenshot({ path: path.join(process.env.CT_SHOTS, 'results-sheet-390.png') });
        await page.keyboard.press('Escape');
        await sheet.waitFor({ state: 'detached' });
      }
      await page.setViewportSize({ width: 1280, height: 900 });
      await shot('list', host);  // the runner takes it at 1280, 1920 and 390

      const button = re => host.locator('.swipe-act').filter({ hasText: re }).first();
      await button(/Close all/).click();
      await host.locator('.swipe-note').filter({ hasText: 'Closed ' + total + ' tickets' }).waitFor();
      await shot('closed', host);
      await host.locator('.swipe-top button').filter({ hasText: 'Undo' }).click();
      await row(three[0]).waitFor();
      must(await host.locator('.swipe-results [data-row]').count() === total, 'Undo did not bring every row back');
      await page.waitForTimeout(7000);  // past the Undo time: nothing may be saved
      must(three.every(t => status(t) === 'review'), 'Undo closed a ticket');
      await reload();
      if (await all.count()) await all.click();
      await listRow.click();
      await row(three[1]).waitFor();

      await row(three[1]).getByRole('button', { name: /^Look at/ }).click();
      await host.locator('.swipe-card[data-item="core:review:' + three[1] + '"]').waitFor();
      must(await button(/Keep working/).isVisible(), 'the result Look opened cannot be kept working');
      await shot('look', host);
      if (await all.count()) await all.click();
      await listRow.click();
      await row(three[0]).waitFor();
      must(await row(three[1]).count() === 0, 'the result Look opened is still in the list too');

      await reload();  // together again
      if (await all.count()) await all.click();
      await listRow.click();
      await row(three[1]).waitFor();
      await button(/Close all/).click();
      await until(s => three.every(id => !(s.review?.cards || []).some(c => c.id === 'core:review:' + id)), 'the three results are closed', 90);
      must(three.every(t => status(t) === 'done'), 'a ticket of the list is not Done');
      await reload();
      must(status(pic) === 'review' && status(half) === 'review', 'Close all closed a result that was not in the list');
    }
  },
};
