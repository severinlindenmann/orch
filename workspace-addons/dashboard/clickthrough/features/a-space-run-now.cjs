// Run now (ORCH-4502, the owner picked draft D on 18 Dec 2026): on a Space's Work tab a row gets "+ Run now"; a click
// only adds it to the Run now box (no request, kept in the browser over a reload). "Add all in Now" adds the rest of
// Now. A row can be set to "Run after..." another one of the box; the x takes one out; Start sends space.run with the
// right items. The rows then say what they wait for ("Waits for ..." / "Waits for a free helper") with an x that sends
// space.unrun, and the box lists them under "Waiting".
// The helpers it starts are stopped at the end, also when it fails: they would fill the helper places of the click-throughs
// that run after it on the same server.
function stopHelpers(sid, orch, orchAsPerson) {
  for (const x of JSON.parse(orch('space', 'show', sid, '--json')).rows.filter(r => String(r.id).startsWith('t_'))) {
    try { orchAsPerson('run', 'stop', x.id); } catch (_) { /* no helper runs on it */ }
  }
}

module.exports = {
  name: 'Spaces: Run now box (add, run after, x, Start, waiting rows)',
  covers: ['page:space', 'space.run', 'space.unrun'],
  async run(t) {
    const sid = JSON.parse(t.orch('space', 'new', 'Run now ' + Date.now().toString(36), '--json')).space.id;
    try { await runNow(t, sid); } finally { stopHelpers(sid, t.orch, t.orchAsPerson); }
  },
};

async function runNow({ page, open, reload, act, must, orch, shot }, sid) {
  const stamp = Date.now().toString(36);
  const names = ['Book the bus', 'Order the food', 'Print the forms', 'Call the school', 'Pack the tents'].map(n => n + ' ' + stamp);
  const ids = {};
  for (const n of names) ids[n] = JSON.parse(orch('space', 'todo', sid, n, '--stage', 'now', '--json')).todo.id;
  const [bus, food, forms, school, tents] = names;
  const row = n => page.locator(`[data-key="row-${ids[n]}"]`);
  const boxRow = n => page.locator(`[data-key="run-now-row-${ids[n]}"]`);
  await page.setViewportSize({ width: 1280, height: 900 });
  await open('#space/' + sid);
  await row(bus).waitFor({ timeout: 15000 });
  must(await page.locator('[data-key="run-now"]').count() === 0, 'the Run now box shows while it holds nothing');

  // a click only adds the row to the box: no request, the row says In Run now and loses its tick box
  const sent = [];
  page.on('request', r => { if (r.url().includes('/api/act')) sent.push(r.postData() || ''); });
  await page.locator(`[data-key="row-run-add-${ids[bus]}"]`).click();
  await page.locator(`[data-key="row-run-add-${ids[food]}"]`).click();
  must(sent.length === 0, 'adding to the box sent a request');
  must(/In Run now/.test(await row(bus).innerText()), 'the row does not say In Run now');
  must(await row(bus).locator('input[type=checkbox]').isHidden(), 'the tick box of a row in the box is shown');
  must((await page.locator('[data-key="run-now-count"]').innerText()).trim() === '2 tasks', 'the box does not count 2 tasks');

  // Add all in Now adds the rest
  await page.locator('[data-key="run-add-all-now"]').click();
  must((await page.locator('[data-key="run-now-count"]').innerText()).trim() === '5 tasks', 'Add all in Now did not add the rest');
  must(await page.locator('[data-key="run-add-all-now"]').count() === 0, 'Add all in Now stays when everything is in the box');

  // the box is kept in the browser over a reload
  await reload();
  await page.locator('[data-key="run-now"]').waitFor({ timeout: 15000 });
  must((await page.locator('[data-key="run-now-count"]').innerText()).trim() === '5 tasks', 'the box was not kept over a reload');

  // x takes one out (its row is back with + Run now); Clear is not used here
  await page.locator(`[data-key="run-out-${ids[tents]}"]`).click();
  must(await boxRow(tents).count() === 0, 'x did not take it out');
  must(await page.locator(`[data-key="row-run-add-${ids[tents]}"]`).count() === 1, 'the row has no + Run now after the x');

  // Run after: the forms wait for the bus; the menu does not offer a row that waits for this one
  await page.locator(`[data-key="run-now-when-${ids[forms]}"] > summary`).click();
  await page.locator(`[data-key="run-after-${ids[forms]}-${ids[bus]}"]`).click();
  must(/starts after Book the bus/.test(await boxRow(forms).innerText()), 'the row does not say it starts after the bus: ' + await boxRow(forms).innerText());
  await page.locator(`[data-key="run-now-when-${ids[bus]}"] > summary`).click();
  must(await page.locator(`[data-key="run-after-${ids[bus]}-${ids[forms]}"]`).count() === 0, 'the bus can be set to run after what runs after it');
  await page.keyboard.press('Escape');
  await page.locator(`[data-key="run-now-when-${ids[bus]}"] > summary`).click();
  must(await page.locator(`[data-key="run-after-${ids[bus]}-none"]`).innerText().then(t => /At the same time/.test(t)), 'no At the same time');
  await page.locator(`[data-key="run-after-${ids[bus]}-none"]`).click();

  // taking out the one another waits for says so: the forms would start right away; then put it back
  await page.locator(`[data-key="run-out-${ids[bus]}"]`).click();
  await page.locator('.ui-toast', { hasText: 'no longer waits for' }).waitFor({ timeout: 5000 });
  must(/starts right away/.test(await boxRow(forms).innerText()), 'the forms row does not start right away after the bus left');
  await page.locator(`[data-key="row-run-add-${ids[bus]}"]`).click();
  await page.locator(`[data-key="run-now-when-${ids[forms]}"] > summary`).click();
  await page.locator(`[data-key="run-after-${ids[forms]}-${ids[bus]}"]`).click();
  must(/starts after Book the bus/.test(await boxRow(forms).innerText()), 'the forms row does not wait for the bus again');

  // the model menu
  await page.locator('[data-key="run-now-model"] > summary').click();
  await page.locator('[data-key="run-model-sonnet"]').click();
  must(/Model: Sonnet/.test(await page.locator('[data-key="run-now-model"]').innerText()), 'the model menu does not say Sonnet');
  await shot('run-now-box', page.locator('[data-key="run-now"]'));

  // Start: bus, food and school start (the space runs 3 helpers at once), the forms wait for the bus
  const start = page.locator('[data-key="run-now-go"]');
  must(/Start 3 now, 1 later/.test(await start.innerText()), 'Start does not say what happens: ' + await start.innerText());
  const sentOp = [];
  page.on('request', r => { if (r.url().includes('/api/act')) { try { sentOp.push(JSON.parse(r.postData() || '{}')); } catch (_) { /* not json */ } } });
  await act('space.run', () => start.click());
  const body = sentOp.find(x => x.op === 'space.run');
  must(body && body.args.space === sid && body.args.model === 'sonnet', 'space.run did not carry the space and the model: ' + JSON.stringify(body));
  must(body.args.items.length === 4, 'space.run did not carry the 4 items');
  must(body.args.items.some(i => i.item === ids[forms] && i.after === ids[bus]), 'space.run did not carry forms after bus');
  await page.locator('.ui-toast', { hasText: 'started' }).waitFor({ timeout: 15000 });
  await reload();

  // the rows now say what they wait for; both are listed in the box under Waiting; the box holds nothing to start
  const formsRow = page.locator('li.plan-row', { hasText: forms });
  await formsRow.getByText(/Waits for Book the bus/).waitFor({ timeout: 15000 });
  must(await page.locator('[data-key="run-now-waiting"]').count() === 1, 'the box does not list what waits');
  must(await page.locator('[data-key="run-now-go"]').count() === 0, 'the box still offers Start with nothing in it');
  await shot('run-now-started', page.locator('[data-key="run-now"]'));
  await shot('run-now-rows', formsRow);

  // three helpers work: one more to-do put in Run now waits for a free helper, said on its row and in the box
  const extra = 'Water the plants ' + stamp;
  ids[extra] = JSON.parse(orch('space', 'todo', sid, extra, '--stage', 'now', '--json')).todo.id;
  await reload();
  await page.locator(`[data-key="row-run-add-${ids[extra]}"]`).click();
  const startOne = page.locator('[data-key="run-now-go"]');
  must(/Start 1 later/.test(await startOne.innerText()), 'Start does not say it waits: ' + await startOne.innerText());
  await act('space.run', () => startOne.click());
  await page.locator('.ui-toast', { hasText: 'No helper is free yet' }).waitFor({ timeout: 15000 });
  await reload();
  await page.locator('li.plan-row', { hasText: extra }).getByText(/Waits for a free helper/).waitFor({ timeout: 15000 });
  must(await page.locator('[data-key="run-now-waiting"] li').count() === 2, 'the box does not list both waiting rows');
  await shot('run-now-waiting', page.locator('[data-key="run-now"]'));

  // x on a waiting row: it is not started (space.unrun); the toast says so; after a reload nothing waits for it
  await act('space.unrun', () => page.locator('li.plan-row', { hasText: extra }).locator('[data-key^="row-unrun-"]').click());
  await page.locator('.ui-toast', { hasText: 'Taken out of Run now' }).waitFor({ timeout: 15000 });
  await reload();
  must(await page.locator('li.plan-row', { hasText: extra }).locator('[data-key^="row-unrun-"]').count() === 0, 'the row still waits after its x');
  must(await page.locator('[data-key="run-now-waiting"] li').count() === 1, 'the box still lists the row after its x');

  // the forms wait for a day too (ORCH-6495): x takes out only the wait for the bus, so the toast does not say it is not started
  const formsId = JSON.parse(orch('space', 'show', sid, '--json')).rows.find(r => String(r.title || '').includes(forms)).id;
  orch('wait', formsId, '--until', '2099-01-01T09:00', '--also');
  await reload();
  await page.locator('.ui-toast').waitFor({ state: 'detached', timeout: 15000 });
  await act('space.unrun', () => page.locator('li.plan-row', { hasText: forms }).locator('[data-key^="row-unrun-"]').click());
  const said = page.locator('.ui-toast', { hasText: 'Taken out of Run now' });
  await said.waitFor({ timeout: 15000 });
  must(!/not started/.test(await said.innerText()), 'the toast says it is not started, but it still waits for a day');
}
