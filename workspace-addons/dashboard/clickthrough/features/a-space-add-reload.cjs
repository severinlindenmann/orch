// Full test ft05 (ORCH-6731): ten tasks typed quickly into a Space on a slow line (every answer 0.6 s later), then a
// reload at once. The page says how many still wait, the browser asks before the page goes, and after the reload every
// task is on the plan once, in the order they were typed.
module.exports = {
  name: 'Spaces: tasks typed quickly survive a reload on a slow line',
  covers: ['space.todo'],
  async run({ page, open, must, orch, shot }) {
    const sid = JSON.parse(orch('space', 'new', 'Slow line ' + Date.now().toString(36), '--json')).space.id;
    await open('#space/' + sid);
    const box = page.locator('[data-sp-add-in]');
    await box.waitFor({ timeout: 15000 });
    await page.route('**/api/act', async route => { await new Promise(r => setTimeout(r, 600)); await route.continue().catch(() => { /* the page went */ }); });
    const words = [...Array(10)].map((_, i) => 'Quick task ' + (i + 1));
    for (const w of words) { await box.fill(w); await box.press('Enter'); }
    await page.locator('[data-key="space-add-waits"]').getByText(/Saving \d+ tasks…/).waitFor({ timeout: 5000 });
    await shot('space-add-waits');
    const asked = [];
    const say = d => { asked.push(d.type()); d.accept().catch(() => { /* gone */ }); };
    page.on('dialog', say);
    await page.reload();
    page.off('dialog', say);
    must(asked.includes('beforeunload'), 'the page went without asking while tasks waited');
    await page.waitForFunction(() => document.querySelectorAll('.plan-row').length >= 10 && !document.querySelector('[data-key="space-add-waits"]'), null, { timeout: 45000 });
    await page.waitForTimeout(1500);  // a second copy would come now
    // saved, not only drawn: read once more from the server
    await page.unroute('**/api/act');
    await page.reload();
    await page.locator('.plan-row').nth(9).waitFor({ timeout: 15000 });
    const order = await page.evaluate(() => [...document.querySelectorAll('.plan-row')].map(r => /Quick task \d+/.exec(r.innerText)?.[0]));
    must(order.join() === words.join(), 'the plan does not hold each task once, in order: ' + order.join());
  },
};
