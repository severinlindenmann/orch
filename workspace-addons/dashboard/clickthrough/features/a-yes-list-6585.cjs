// ORCH-6585, the owner's yes on the list of 1 Jan, on the real page: a helper that stopped halfway says so (Continue
// helper); after a reload New ticket names the file to add again; a deleted lesson, a removed Usage account and an answer on
// the ticket page can be undone; a replaced ticket leads to its replacement; Pulse says about a helper what Live says.
// (The filter Waiting: a-tickets-places.cjs.) The idle helpers are written into the page's own state: no helper runs here.
module.exports = {
  name: 'Stopped halfway, files to add again, Undo in three places, Replaced by, an idle helper on Pulse',
  covers: ['page:pulse', 'answer', 'addon.act'],
  async run({ page, open, reload, act, must, until, orch, orchAsPerson, python, addonOn, addonOff, slowOk, shot }) {
    const made = [], on = [], SIZES = [[1280, 800], [390, 844]], look = (name, el = null) => shot(name, el, SIZES);
    const make = (title, ...tasks) => { const t = JSON.parse(orch('ticket', 'new', title, '--json')); made.push(t.id); for (const x of tasks) orch('check', 'add', t.id, x); return t; };
    const bar = page.locator('.ticket-strip'), answerOf = id => JSON.parse(orch('ticket', 'show', id, '--json')).questions[0].answer;
    try {
      // 1. a helper worked on it, stopped, and kept no conversation
      const menu = make('Order the menus', 'Ask the printer', 'Send the order');
      python('import sys; from pathlib import Path; from orch import tickets_sessions as s, tickets; r = Path.cwd(); '
        + 's.run_started(r, sys.argv[1], "r_yes6585a", "standin"); s.run_ended(r, sys.argv[1], "r_yes6585a")', menu.id);
      await open('#ticket/' + menu.id);
      await bar.getByText('The helper stopped before it was finished.').waitFor({ timeout: 20000 });
      must(await bar.getByRole('button', { name: 'Continue helper' }).count() === 1, 'no Continue helper: ' + await bar.innerText());
      await look('stopped');

      // 2. a replaced ticket leads to the one that replaces it
      const now = make('New price list'), old = make('Old price list');
      orchAsPerson('ticket', 'status', old.id, 'dropped', '--superseded-by', now.key);
      await open('#ticket/' + old.id);
      const link = page.locator('[data-key="ticket-replaced-by"]');
      await link.waitFor({ timeout: 20000 });
      must(/^Replaced by \S+ New price list · /.test(await page.locator('[data-key="ticket-sentence"]').innerText()), 'the line says: ' + await bar.innerText());
      await look('replaced');
      await link.click();
      await page.waitForFunction(id => location.hash === '#ticket/' + id, now.id);

      // 3. an answer on the ticket page waits 5 seconds: Undo takes it back, nothing was sent
      const ask = make('Paint the door', 'Buy the paint');
      orch('ask', ask.id, 'Red or blue?', '--option', 'Red', '--option', 'Blue', '--recommend', 'Red');
      await open('#ticket/' + ask.id);
      const card = page.locator('.ticket-page [data-question]').first();
      await card.locator('button', { hasText: 'Blue' }).first().click();
      const undo = card.getByRole('button', { name: /^Undo/ });
      await undo.waitFor({ timeout: 3000 });
      await shot('answer-undo', null, [[1280, 800]]);
      await undo.click();
      await page.waitForTimeout(5600);
      must(answerOf(ask.id) == null, 'an answer taken back with Undo was sent');
      await act('answer', () => card.locator('button', { hasText: 'Red' }).first().click());
      must(answerOf(ask.id) === 'Red', 'the answer is not on the ticket');

      // 4. New ticket after a reload: the file is named until it is added again
      await open('#new');
      const form = page.locator('.new-ticket-page'), file = { name: 'window.txt', mimeType: 'text/plain', buffer: Buffer.from('open at 8') };
      await form.getByPlaceholder(/What should the helper do/).fill('Write the note for the window');
      await form.locator('input[type=file]').first().setInputFiles(file);
      await form.getByText('window.txt').first().waitFor();
      await reload();
      const line = form.locator('.new-ticket-draft');
      await line.waitFor({ timeout: 15000 });
      must(/^Your text is back\. Please add this file again: window\.txt\s+Discard$/.test((await line.innerText()).replace(/\s+/g, ' ').trim()), 'the line says: ' + await line.innerText());
      await look('file-again');
      await form.locator('input[type=file]').first().setInputFiles(file);
      await page.waitForFunction(() => !/window\.txt/.test(document.querySelector('.new-ticket-draft')?.textContent || ''));
      await line.getByRole('button', { name: 'Discard' }).click();
      await form.getByRole('button', { name: /window\.txt/ }).first().click().catch(() => {});

      // 5. Pulse: two helpers that sit still, their last line a moment ago
      const two = [make('Print the flyers', 'Ask the printer'), make('Order the napkins', 'Count the guests')].map(t => t.id);
      await addonOn('focus'); on.push('focus');  // Pulse sits under Live, which shows while Focus is on
      await until(s => (s.addons || []).some(a => a.name === 'focus') && two.every(id => (s.tickets || []).some(t => t.id === id)), 'Live and the two tickets');
      await open('#pulse');
      // set, drawn and read in one go: the page's next look at the server takes the made-up helpers away again (and brings
      // back the scripted one that the answer above started)
      const helpers = (ids, how) => page.evaluate(([ids, st, first]) => {
        state.runs = Object.fromEntries(ids.map(i => [i, { running: true, helper: { state: st } }])); render();
        const said = key => (document.querySelector(`[data-key="${key}"]`)?.innerText || '').replace(/\s+/g, ' ');
        return { all: said('pulse-all'), row: said('pulse-row-' + first) };
      }, [ids, how, two[0]]);
      await page.locator('[data-key="pulse-mon"]').waitFor({ timeout: 20000 });
      await page.waitForFunction(() => typeof pulseUi === 'object' && /napkins/.test(JSON.stringify(pulseUi.list)), null, { timeout: 20000 });
      const idle = await helpers(two, 'idle');
      must(/Nobody is working, 2 are idle/.test(idle.all), 'All helpers says: ' + idle.all);
      must(/Idle/.test(idle.row) && !/Working|Quiet/.test(idle.row), 'the row says: ' + idle.row);
      for (const size of SIZES) { await helpers(two, 'idle'); await shot('pulse-idle', page.locator('[data-key="pulse-all"]'), [size]); }
      const mixed = await helpers(two.slice(0, 1), 'working');
      must(/1 helper working/.test(mixed.all) && /Working/.test(mixed.row), 'one works again: ' + JSON.stringify(mixed));

      // 6. a deleted lesson comes back with Undo
      const WORDS = 'Water the plants on Fridays';
      await addonOn('lessons'); on.push('lessons');
      orchAsPerson('lessons', 'add', WORDS);
      await until(s => (s.addons || []).some(a => a.name === 'lessons'), 'Lessons');
      await open('#addon/lessons');
      const lesson = page.locator('main').getByText(WORDS), toast = page.locator('.ui-toast', { hasText: 'Lesson deleted' });
      await lesson.first().waitFor({ timeout: 20000 });
      if (!(await page.getByRole('button', { name: 'Delete' }).count())) await lesson.first().click();
      await act('addon.act', () => page.getByRole('button', { name: 'Delete' }).first().click());
      await toast.waitFor({ timeout: 15000 });
      must(await lesson.count() === 0, 'the message says deleted while the lesson is still listed');
      await shot('lesson-deleted', null, [[1280, 800]]);
      await act('addon.act', () => toast.getByRole('button', { name: 'Undo' }).click());
      await reload();
      await lesson.first().waitFor({ timeout: 20000 }).catch(() => { throw new Error('Undo did not bring the lesson back'); });

      // 7. a removed Usage account comes back with Undo
      await addonOn('usage'); on.push('usage');
      slowOk(/\/addon\/usage\//);
      orchAsPerson('usage', 'add', 'Team key', '--provider', 'openai', '--name', 'TEAM_CREDIT');
      await open('#addon/usage');
      const frame = page.frameLocator('iframe.embed'), start = page.getByRole('button', { name: 'Start Usage' });
      await start.or(page.locator('iframe.embed')).first().waitFor({ timeout: 30000 });
      if (await start.count()) await start.click();
      await frame.getByText('Team key').first().waitFor({ timeout: 40000 });
      const edit = frame.locator('#edit');
      for (let i = 0; i < 60 && !(await edit.isEnabled().catch(() => false)); i++) await page.waitForTimeout(500);
      await edit.click();
      const more = frame.getByRole('button', { name: 'Remove Team key' });
      await more.waitFor({ state: 'attached', timeout: 15000 });
      if (!(await more.isVisible())) await frame.locator('details', { has: more }).last().locator('summary').first().click();
      await more.click();
      const gone = frame.locator('.ui-toast', { hasText: 'Team key removed' });
      await gone.waitFor({ timeout: 15000 });
      const low = await gone.boundingBox(), dock = await page.locator('.live-dock').boundingBox();
      must(!dock || low.y + low.height <= dock.y, 'the message with Undo lies behind the Live bar');
      await shot('account-removed', null, [[1280, 800]]);
      await gone.getByRole('button', { name: 'Undo' }).click();
      await frame.getByRole('button', { name: 'Remove Team key' }).waitFor({ state: 'attached', timeout: 15000 });
      must(/Team key/.test(orch('usage', 'list')), 'Undo did not bring the account back');
    } finally {
      for (const id of made) try { orchAsPerson('ticket', 'status', id, 'dropped'); } catch { /* closed already */ }
      for (const n of on) await addonOff(n).catch(() => {});
    }
  },
};
