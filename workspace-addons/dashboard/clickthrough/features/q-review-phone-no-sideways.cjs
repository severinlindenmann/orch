// ORCH-5702: at phone width nothing on Review pushes the page sideways. Two things did: a choice whose options are
// pages (their 16:10 preview frame made the option row wider than the card), and on Answered the chip of a long answer
// (it never wrapped). A helper asks both; the person looks at the choice, picks the long answer and opens Answered,
// all at 390 px: every option row and the answer chip end inside their card, and the whole answer can be read.
const fs = require('node:fs');
const path = require('node:path');

const LONG = 'Boat house by the lake, with a terrace and a view of the mountains, but no kitchen and only until ten';
const PAGE = (name, colour) => `<!doctype html><html><body style="background:${colour};font:24px sans-serif"><h1>${name}</h1></body></html>`;

module.exports = {
  name: 'Review at phone width: page options and a long answer stay inside the page',
  covers: ['page:review', 'review.answer'],
  async run({ page, open, act, must, shot, orch, python, until, workspace }) {
    const ticket = title => python('import sys; from pathlib import Path; from orch import tickets; print(tickets.create(Path.cwd(), sys.argv[1], "agent:standin")["id"])', title).trim();
    for (const [f, n, c] of [['sideways-a.html', 'Poster A', '#dde'], ['sideways-b.html', 'Poster B', '#edd'], ['sideways-c.html', 'Poster C', '#ded']]) {
      fs.writeFileSync(path.join(workspace, f), PAGE(n, c));
    }
    const choice = ticket('No sideways: shop window poster');
    orch('ask', choice, 'Which poster goes in the window?', '--choose', 'Shop window poster', '--option', 'A=Calm blue:sideways-a.html',
      '--option', 'B=Loud red:sideways-b.html', '--option', 'C=Green:sideways-c.html', '--then', 'I print the one you pick');
    const hall = ticket('No sideways: the hall for the party');
    orch('ask', hall, 'Which hall do we book for the party?', '--option', 'Town hall', '--option', LONG);
    const id = (tid) => `core:q:${tid}:q1`, was = page.viewportSize(), host = page.locator('[data-key="review-host"]');
    const card = host.locator('article.swipe-card:not(.under):not(.under2)');
    const fits = () => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
    const right = l => l.evaluate(e => e.getBoundingClientRect().right);
    await open('#home');
    await until(s => [choice, hall].every(t => (s.review?.cards || []).some(c => c.id === id(t))), 'the two cards');
    try {
      await page.setViewportSize({ width: 390, height: 844 });

      // 1. the choice between three pages
      await open('#home');
      await open('#review?card=' + encodeURIComponent(id(choice)));
      await card.locator('.opt-thumb[data-type=page]').first().waitFor();
      await shot('page-options', card, [[390, 844]]);
      const edge = await right(card);
      for (const row of await card.locator('.swipe-opt').all()) {
        must(await right(row) <= edge, `an option row ends at ${Math.round(await right(row))} px, the card at ${Math.round(edge)} px`);
      }
      const thumb = await card.locator('.opt-thumb[data-type=page]').first().boundingBox();
      must(thumb.width >= 120 && thumb.x + thumb.width <= edge, `the page preview is ${Math.round(thumb.width)} px wide and ends at ${Math.round(thumb.x + thumb.width)} px`);
      must(await fits(), 'the page scrolls sideways on a choice between pages');

      // 2. the long answer, then Answered
      await open('#home');
      await open('#review?card=' + encodeURIComponent(id(hall)));
      await card.locator('.swipe-opt').filter({ hasText: 'Boat house' }).click();
      await act('review.answer', () => host.locator('.swipe-act.ok').filter({ hasText: 'Use this answer' }).click());
      await open('#home');
      await open('#review');
      await page.locator('.review-bar .review-bar-list').click();  // the phone's row opens the sheet with the tabs
      await page.locator('dialog[data-review-sheet] button[data-show="answered"]').click();
      await page.locator('#answered:not([hidden])').waitFor();
      const row = page.locator('#answered .decision', { hasText: 'Which hall do we book' }).first();
      await row.waitFor();
      const chip = row.locator('.decision-verdict');
      await shot('long-answer', row, [[390, 844]]);
      must((await chip.innerText()).includes(LONG), 'Answered does not show the whole answer: ' + await chip.innerText());
// both at one moment: the page may still slide in, and two reads one after the other then disagree
      const [chipEnd, rowEnd] = await row.evaluate(e => [e.querySelector('.decision-verdict'), e].map(x => x.getBoundingClientRect().right));
      must(chipEnd <= rowEnd, `the answer chip ends at ${Math.round(chipEnd)} px, its card at ${Math.round(rowEnd)} px`);
      must(await fits(), 'the page scrolls sideways on Answered with a long answer');
      const short = page.locator('#answered .decision-verdict').filter({ hasText: /^Use B$|^Looks good$|^Close it$/ }).first();
      if (await short.count()) must((await short.boundingBox()).height <= 26, 'a short answer chip takes more than one line');
    } finally { await page.setViewportSize(was); }
  },
};
