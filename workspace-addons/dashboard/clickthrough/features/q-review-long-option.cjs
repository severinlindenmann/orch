// ORCH-4892 (owner picked B): a helper may write a whole paragraph as an option. Review shows it whole in its row, but
// the answer button and the Picked line never repeat it: "Use this answer", one line at 1280 and at 390. The saved
// answer is still the whole text, and a short option is still named on the button.
const LONG = 'Pay the deposit of 200 francs now from the team budget, so the restaurant holds the table for Friday at 12:15, '
  + 'and settle the rest on the day with the company card';
const SHORT = 'Cancel the booking';
const EDGE = 'MEMO: WARM WOMBAT MAMMA!';  // 24 wide letters: the longest option the button still names

module.exports = {
  name: 'Review: a long option is picked with a one-line "Use this answer" button',
  covers: ['page:review', 'review.answer'],
  async run({ page, open, act, must, shot, orch, python, until }) {
    const tid = python('import sys; from pathlib import Path; from orch import tickets; print(tickets.create(Path.cwd(), sys.argv[1], "agent:standin")["id"])', 'Long option: the team lunch').trim();
    orch('ask', tid, 'Who pays the deposit for the table?', '--option', 'Ask finance first', '--option', LONG, '--option', SHORT, '--option', EDGE, '--recommend', 'Ask finance first');
    const id = `core:q:${tid}:q1`, was = page.viewportSize(), host = page.locator('[data-key="review-host"]');
    const card = host.locator('article.swipe-card:not(.under):not(.under2)'), ok = host.locator('.swipe-act.ok');
    const row = t => card.locator('.swipe-opt').filter({ hasText: t });
    await open('#home');
    await until(s => (s.review?.cards || []).some(c => c.id === id), 'the card with the long option');
    try {
      for (const [width, height] of [[1280, 800], [390, 844]]) {
        await page.setViewportSize({ width, height });
        await open('#home');
        await open('#review?card=' + encodeURIComponent(id));
        await row(SHORT).click();
        await ok.filter({ hasText: 'Use ' + SHORT }).waitFor();
        const one = (await ok.boundingBox()).height;
        const lines = () => ok.evaluate(b => { const r = document.createRange(); r.selectNodeContents(b.querySelector('.act-word')); return new Set([...r.getClientRects()].map(x => Math.round(x.top))).size; });
        await row(EDGE).click();
        await ok.filter({ hasText: 'Use ' + EDGE }).waitFor();
        must(await lines() === 1, `${width}: an option of 24 wide letters does not fit on one line of the button`);
        await row(LONG).click();
        await ok.filter({ hasText: 'Use this answer' }).waitFor();
        must((await row(LONG).innerText()).includes(LONG), `${width}: the option is not shown whole in its row`);
        must(!(await ok.innerText()).includes('deposit'), `${width}: the button repeats the option`);
        must(await row(LONG).getAttribute('aria-pressed') === 'true', `${width}: the row is not marked as picked`);
        const n = await lines(), high = (await ok.boundingBox()).height;
        must(n === 1 && Math.abs(high - one) < 1, `${width}: the button takes ${n} lines, ${high} px high (a short option: ${one} px)`);
        const said = await host.locator('.sr-only[aria-live]').first().textContent();
        must(said === 'Picked this answer', `${width}: the Picked line says ${said}`);
        if (width === 1280) await shot('picked', ok);
      }
      await act('review.answer', () => ok.click());
    } finally { await page.setViewportSize(was); }
    const saved = JSON.parse(python('import sys, json; from pathlib import Path; from orch import tickets\n'
      + 'print(json.dumps(tickets.load(Path.cwd(), sys.argv[1])["questions"][0]))', tid));
    must(JSON.stringify(saved).includes(LONG) && saved.answer && saved.answer.includes(LONG), 'the saved answer is not the whole option: ' + saved.answer);
  },
};
