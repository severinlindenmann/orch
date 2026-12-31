// ORCH-4506 (owner picked draft A "Glide"): every tab of a Space has the same head. A switch keeps the head and the tabs
// where they are, slides the line to the new tab and moves the page along the tab order; a fast second switch leaves no
// second page behind; far down the page the new tab starts at its top; arrow keys work; the plan's rows glide after a
// click and stay still on a refresh; reduced motion does everything at once.
module.exports = {
  name: 'Spaces: one head on every tab, the tabs glide',
  covers: ['page:space', 'space.done'],
  async run({ page, open, act, must, orch, shot }) {
    const sid = JSON.parse(orch('space', 'new', 'Walk tabs: World Trip ' + Date.now().toString(36), '--icon', '🌏', '--json')).space.id;
    for (let i = 1; i <= 14; i++) orch('space', 'todo', sid, 'Pack bag number ' + i, '--stage', i < 8 ? 'now' : 'next');
    await page.setViewportSize({ width: 1280, height: 900 });
    await open('#space/' + sid);
    await page.locator('.plan-row').nth(13).waitFor({ timeout: 15000 });
    const at = '#space/' + sid;
    // every motion the page starts, and where the head and the tabs are in every frame of a switch
    await page.evaluate(() => { window.__moves = []; const a = Element.prototype.animate;
      Element.prototype.animate = function (k, o) { window.__moves.push({ cls: String(this.className || ''), pseudo: o?.pseudoElement || '' }); return a.call(this, k, o); }; });
    const go = (tab, frames = 24) => page.evaluate(async ([tab, frames]) => {
      const spots = [], look = () => ['.space-head', '.space-tabs'].map(s => { const n = document.querySelector(s); return n ? Math.round(n.getBoundingClientRect().top) : null; }).join();
      window.__moves.length = 0; spots.push(look());
      const head = document.querySelector('.space-head');
      document.querySelector(`[data-key="space-tab-${tab}"]`).click();
      for (let i = 0; i < frames; i++) { await new Promise(requestAnimationFrame); spots.push(look()); }
      return { cls: document.querySelector('main').className, spots: [...new Set(spots)], same: head === document.querySelector('.space-head'), moves: window.__moves.slice(), wide: document.documentElement.scrollWidth - innerWidth };
    }, [tab, frames]);
    for (const tab of ['review', 'files', 'links', 'work']) {
      const r = await go(tab);
      must(r.spots.length === 1 && r.same, 'the head or the tabs moved on the way to ' + tab + ': ' + JSON.stringify(r));
      must(r.moves.some(m => m.pseudo === '::after') && r.moves.some(m => /tab-picture/.test(m.cls)), 'nothing glides on the way to ' + tab + ': ' + JSON.stringify(r.moves));
      must(r.wide <= 0, 'the page scrolls sideways on the way to ' + tab);
      must(await page.locator('.space-head h1').count() === 1 && await page.locator('[data-key="space-progress"]').count() === 1, 'the head is not whole on ' + tab);
      await page.waitForTimeout(350);
      must(await page.locator('.tab-picture').count() === 0 && await page.locator('main[data-gliding]').count() === 0, 'the old page stays on ' + tab);
      await shot('tab-' + tab);
    }
    // there and back before the first glide ends
    await go('files', 2); await go('work', 2);
    await page.waitForTimeout(400);
    must(await page.locator('.tab-picture').count() === 0 && await page.locator('.plan-row').first().isVisible()
      && await page.locator('[data-key="space-work"]').evaluate(n => getComputedStyle(n).opacity) === '1', 'a fast switch back leaves the page empty');

    // far down: the new page starts at its top, right under the tabs
    await page.setViewportSize({ width: 1280, height: 500 });
    await page.evaluate(() => scrollTo(0, 600));
    await page.waitForTimeout(100);
    const down = await go('files');
    must(down.spots.length <= 2, 'the tabs jump on a switch from far down: ' + JSON.stringify(down.spots));
    const gap = await page.evaluate(() => document.querySelector('[data-key="space-files"]').getBoundingClientRect().top - document.querySelector('.space-tabs').getBoundingClientRect().bottom);
    must(gap > 8 && gap < 40, 'the new page does not start under the tabs: ' + gap);
    await page.setViewportSize({ width: 1280, height: 900 });

    // arrow keys: the next tab opens and keeps the keyboard
    await page.locator('[data-key="space-tab-files"]').focus();
    await page.keyboard.press('ArrowLeft');
    await page.waitForFunction(h => location.hash === h + '/review', at);
    must(await page.evaluate(() => document.activeElement?.dataset.key) === 'space-tab-review', 'the keyboard leaves the tabs');
    // Add a task from Review goes to the Work tab's add line
    await page.locator('[data-key="space-add-task"]').click();
    await page.waitForFunction(h => location.hash === h && document.activeElement?.id === 'sp-add-in', at);

    // a tick: the rows below glide up, the ticked one leaves; then a redraw moves nothing
    await page.waitForTimeout(300);
    await page.evaluate(() => { window.__moves.length = 0; });
    await act('space.done', () => page.locator('.plan-row input[type=checkbox]').first().click());
    await page.waitForFunction(() => window.__moves.filter(m => /plan-row/.test(m.cls)).length > 3, null, { timeout: 10000 });
    await page.waitForTimeout(400);
    must(await page.locator('[data-leaving]').count() === 0, 'the ticked row stays behind');
    await shot('ticked');

    await page.setViewportSize({ width: 390, height: 844 });
    for (const tab of ['review', 'files', 'work']) {
      const r = await go(tab);
      must(r.spots.length === 1 && r.wide <= 0, 'phone: the head moved or the page scrolls sideways on ' + tab + ': ' + JSON.stringify([r.spots, r.wide]));
      await page.waitForTimeout(350);
      await shot('phone-' + tab);
    }
    await page.emulateMedia({ reducedMotion: 'reduce' });
    must((await go('files')).moves.length === 0, 'reduced motion still moves');
    await page.emulateMedia({ reducedMotion: null });
  },
};
