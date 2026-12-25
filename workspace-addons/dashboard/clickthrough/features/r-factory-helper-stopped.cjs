// Factory: the helper stops before the first draft (ORCH-5051). The stand-in helper works a few seconds and ends without
// a draft; the Factory home card and the order page say that no helper is working on it, and Start helper starts it again.
module.exports = {
  name: 'Factory: a helper that stopped before the first draft is started again from the order',
  covers: ['run.start'],
  async run({ page, open, reload, act, must, shot, orch, orchAsPerson, addonOn, addonOff, until, slowOk }) {
    await addonOn('factory');
    slowOk(/^\/addon\/factory\/api\/(order\/t_[a-z0-9]+(\/draft\/\d+)?|home)$/);
    await open('#home');
    await until(s => (s.addons || []).some(a => a.name === 'factory'), 'Factory on');
    await open('#addon/factory');
    const start = page.locator('[data-key="page-start"]');
    await start.waitFor({ timeout: 60000 });
    await act('addon.start', () => start.click());
    await until(s => (s.services || []).some(x => x.addon === 'factory' && x.running === true), 'Factory running');
    await reload();
    const frame = page.frameLocator('iframe.embed');

    const idea = 'A page with our summer opening hours';
    await frame.locator('textarea').first().fill(idea);
    await frame.getByRole('button', { name: 'Start with this idea' }).click();
    let order = null;
    for (let i = 0; i < 30 && !order; i++) {
      await page.waitForTimeout(1000);
      order = JSON.parse(orchAsPerson('factory', 'list', '--json')).find(o => o.title === idea)?.order;
    }
    must(order, 'no order was made from the idea');
    const running = () => JSON.parse(orch('run', 'status', order, '--json')).running === true;
    // the order is there before its helper starts: "not running" counts as ended only after the start was seen
    for (let i = 0; i < 30 && !running(); i++) await page.waitForTimeout(500);
    must(running(), 'the stand-in helper did not start on the new order');
    for (let i = 0; i < 90 && running(); i++) await page.waitForTimeout(1000);   // it ends by itself, without a draft
    must(!running(), 'the stand-in helper did not end');

    // the home card, then the order page; the open page follows by itself (every 15 seconds)
    const words = 'No helper is working on the first draft. Start your helper to go on.';
    await open('#addon/factory');
    const go = frame.getByRole('button', { name: /^Start helper/ });
    await go.waitFor({ timeout: 60000 });
    must((await frame.locator('body').innerText()).includes(words), 'the Factory home card does not say that no helper works');
    await shot('home-stopped', go);
    // this order's own card: a running order that an earlier click-through of the lane left is listed before it
    await frame.locator(`[data-order="${order}"]`).getByRole('link', { name: /^Open order/ }).click();
    await frame.getByRole('heading', { name: 'Draft', exact: true }).waitFor({ timeout: 60000 });
    must((await frame.locator('body').innerText()).includes(words), 'the order page does not say that no helper works');
    await shot('order-stopped', go);
    await act('run.start', () => go.click());
    must(running(), 'Start helper did not start a helper on the order');
    await frame.getByText('Your helper is working on the draft.').waitFor({ timeout: 40000 });
    must(!(await go.count()), 'Start helper still shows while the helper works');
    await shot('order-started');

    await open('#home');   // leave the Factory tab first (as in r-factory-idea-to-start)
    orchAsPerson('run', 'stop', order);
    orchAsPerson('stop');
    await addonOff('factory');
  },
};
