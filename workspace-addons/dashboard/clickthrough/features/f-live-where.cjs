// The fixed line of a ticket's live chat (ORCH-5080, the owner's pick A), in the real page: under the header of the
// ticket's pane it says the step and its task, what the helper waits on and the ticket's newest link, with no click
// and no scroll. The link opens in a new tab; a pull request is never that link. The line follows the ticket (the
// next task done: the next step), is back after a reload, and fits a phone without sideways scroll.
// No helper can run here: the page's state is told the live-session add-on is on and the sessions answer is the
// test's own (as in a-columns-above-bars.cjs); the ticket, its tasks and its link are real files.
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const LINK = 'https://publish.example.ch/p/summer-menu';
const TASKS = ['Collect the dishes from the kitchen', 'Lay out the menu page', 'Send it to the printer'];

module.exports = {
  name: 'Live chat: one fixed line with the step, what it waits on and the newest link',
  covers: ['page:home'],
  async run({ page, open, orch, orchAsPerson, python, until, must, shot }) {
    const tid = python('import sys; from pathlib import Path; from orch import tickets; print(tickets.create(Path.cwd(), sys.argv[1], "agent:standin")["id"])',
      'Summer menu for the lunch site').trim();
    for (const c of TASKS) orch('check', 'add', tid, c);
    orch('check', 'done', tid, 'c1', '--url', LINK, '--summary', 'Summer menu draft');
    const sess = { id: tid, key: '', title: 'Summer menu for the lunch site', kind: null, name: null, pinned: true, parent: null, small: [],
      status: 'working', word: 'Working', detail: '', waiting_on: [{ kind: 'checks', what: 'the checks' }], question: null, tool: 'Helper',
      model: 'Sonnet', mode: 'live', opened_at: null, open_seconds: 600, idle_seconds: null, closes_in_seconds: null, last_at: null, lines: [],
      open: true, running: true };
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const r = await route.fetch();
      if (r.status() !== 200) return route.fulfill({ response: r });
      const st = await r.json(), into = st.delta ? st.set : st;
      if (!st.unchanged && into) {
        if (!st.delta || 'addons' in into) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
        if (!st.delta || 'settings' in into) into.settings = { ...(into.settings || {}), focus_preview_on: true };
      }
      route.fulfill({ response: r, json: st });
    });
    await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { lines: 8, age_ms: 0, groups: [], now: new Date().toISOString(), sessions: [sess] } }));
    await page.route(/\/api\/sessions\/t_[a-z0-9]+$/, route => route.fulfill({ json: { available: true, sessions: [] } }));
    await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Focus</title><main>Focus</main>' }));
    await page.addInitScript(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });

    const line = page.locator(`#live-dock [data-live-where="${tid}"]`);
    const words = async () => (await line.innerText()).replace(/\s+/g, ' ').trim();
    // The pane is there at once; its step comes with the page's copy of the ticket, which a slow computer brings later
    const show = async step => {
      await page.waitForFunction(() => window.LiveLayer && window.LiveSessions?.ready, null, { timeout: 15000 });
      await page.evaluate(id => window.LiveLayer.open(id), tid);
      await line.waitFor({ state: 'visible', timeout: 20000 });
      await page.waitForFunction(([id, words]) => (document.querySelector(`#live-dock [data-live-where="${id}"]`)?.innerText || '').includes(words),
        [tid, step], { timeout: 30000 }).catch(async () => { throw new Error(`the line does not say "${step}" within 30 s: ` + await words()); });
    };
    try {
      await open('#home');
      await show('Step 2 of 3');

      // the step with its task, what it waits on, the newest link: all three in the one line, with no click
      let said = await words();
      must(said.includes('Step 2 of 3') && said.includes(TASKS[1]), 'the line does not say the step and its task: ' + said);
      must(said.includes('Waiting for the checks'), 'the line does not say what the helper waits on: ' + said);
      must(said.includes('Newest link'), 'the line does not name the newest link: ' + said);
      const a = line.locator('a');
      must((await a.count()) === 1 && (await a.getAttribute('href')) === LINK, 'the newest link does not open the ticket\'s link');
      must((await a.getAttribute('target')) === '_blank' && /noopener/.test(await a.getAttribute('rel') || ''), 'the link does not open safely in a new tab');

      // its place: under the pane's header and above the chat, at every size; on a phone nothing runs out sideways
      const placed = () => page.evaluate(id => {
        const el = document.querySelector(`#live-dock [data-live-where="${id}"]`), r = el.getBoundingClientRect();
        const pane = el.parentElement, kids = [...pane.children].filter(k => k.getClientRects().length), i = kids.indexOf(el);
        return { first: i, above: i > 0 ? kids[i - 1].getBoundingClientRect().bottom : null, below: kids[i + 1] ? kids[i + 1].getBoundingClientRect().top : null,
          top: r.top, bottom: r.bottom, left: r.left, right: r.right, wide: innerWidth, over: el.scrollWidth - el.clientWidth,
          side: document.scrollingElement.scrollWidth - innerWidth };
      }, tid);
      const was = page.viewportSize();
      for (const [w, h] of [[1280, 800], [1920, 1080], [390, 844]]) {
        await page.setViewportSize({ width: w, height: h });
        await page.waitForTimeout(400);
        const p = await placed();
        must(p.first >= 1 && p.above != null && p.top >= p.above - 1, `at ${w} the line is not under the pane's header`);
        must(p.below == null || p.below >= p.bottom - 1, `at ${w} the line lies over what comes below it`);
        must(p.left >= -1 && p.right <= p.wide + 1 && p.over <= 1 && p.side <= 1, `at ${w} the line runs out sideways (${JSON.stringify(p)})`);
      }
      await page.setViewportSize(was);
      await page.waitForTimeout(200);
      await shot?.('live-where', line);

      // the next task done: the line follows by itself
      orch('check', 'done', tid, 'c2', '--note', 'Menu page laid out.');
      await until(s => ((s.tickets || []).find(t => t.id === tid)?.checklist || []).filter(c => c.done).length === 2, 'the second task done');
      await page.waitForFunction(id => /Step 3 of 3/.test(document.querySelector(`#live-dock [data-live-where="${id}"]`)?.innerText || ''), tid, { timeout: 30000 });
      said = await words();
      must(said.includes(TASKS[2]), 'the line does not name the next task: ' + said);

      // after a reload it is there again
      await page.reload();
      await show('Step 3 of 3');
      said = await words();
      must(said.includes('Step 3 of 3') && said.includes('Waiting for the checks') && (await line.locator('a').getAttribute('href')) === LINK, 'the line is not back after a reload: ' + said);
    } finally {
      await page.goto('about:blank').catch(() => {});
      try { orchAsPerson('ticket', 'status', tid, 'dropped'); } catch (e) { /* already closed */ }
    }
  },
};
