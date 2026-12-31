// ORCH-6882 (owner, 31 Dec): from a Review card one click opens its ticket's live view, full screen on the chat
// (before: Open ticket, Open in Live, Full screen). Open ticket still works, with its own Open in Live. No helper can
// run here, so the page's state is told the live-session add-on (as in a-review-beside-focus.cjs).
const LIVE = { name: 'focus', label: 'Live', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Live', live_session: true },
  dashboard: { label: 'Live', icon: 'target', order: 20 } };

module.exports = {
  name: 'Review: one click on a card opens its ticket live, full screen on the chat',
  covers: ['page:review'],
  async run({ page, open, orch, orchAsPerson, python, until, must, shot }) {
    // a ticket a helper ran on before (it kept its conversation) with a result that waits for review
    const tid = python('import sys; from pathlib import Path; from orch import tickets; t = tickets.create(Path.cwd(), sys.argv[1], "agent:standin"); '
      + 'tickets.record_session(Path.cwd(), t["id"], "standin", "s6882ran", "host"); print(t["id"])', 'Winter opening hours').trim();
    try {
      orch('check', 'add', tid, 'Write the new hours');
      orch('check', 'done', tid, 'c1', '--note', 'The hours are written.');
      orch('ticket', 'status', tid, 'done', '--summary', 'The winter hours are on the page.');
      await page.route(/\/api\/state(\?.*)?$/, async route => {
        const res = await route.fetch();
        if (res.status() !== 200) return route.fulfill({ response: res });
        const st = await res.json();
        const into = st.delta ? st.set : st;
        if (!st.unchanged && into && (!st.delta || 'addons' in into)) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
        route.fulfill({ response: res, json: st });
      });
      await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { lines: 8, age_ms: 0, groups: [], now: new Date().toISOString(), sessions: [] } }));
      await page.route(/\/api\/sessions\/t_[a-z0-9]+$/, route => route.fulfill({ json: { available: true, sessions: [] } }));
      await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Live</title><main>Live</main>' }));
      await page.addInitScript(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });

      await open('#home');
      const id = 'core:review:' + tid;
      await until(s => (s.review?.cards || []).some(c => c.id === id), 'the result waits for review', 120);
      await open('#review?card=' + encodeURIComponent(id));
      const card = page.locator('.swipe-card:not(.under):not(.under2)', { hasText: 'Winter opening hours' }).first();
      await card.waitFor();
      const button = card.getByRole('button', { name: 'Open in Live' });
      await shot('card', button);

      // the panel is put away first, so leaving full screen has to put it away again
      const putAway = () => page.evaluate(() => window.LiveLayer.panes.length && window.LiveLayer.place('bar'));
      await putAway();
      await button.click();
      await page.locator('#live-dock[data-mode="full"]').waitFor({ timeout: 10000 });
      await page.locator('#live-dock [data-live-chat="' + tid + '"]').waitFor();
      await page.locator('#live-dock [data-live-msg-text="' + tid + '"]').waitFor();
      must(page.url().includes('#review'), 'the click left Review: ' + page.url());
      await shot('full');
      await page.keyboard.press('Escape');
      await page.locator('#live-dock[data-mode="bar"]').waitFor();
      await card.waitFor();

      // the way through the ticket is unchanged, and with the ticket beside the card Esc leaves full screen first
      await card.locator('.swipe-more > summary, a.swipe-ticket').first().click();
      if (await card.locator('.swipe-more[open]').count()) await card.getByRole('menuitem', { name: 'Open ticket' }).click();
      const panel = page.locator('.review-ticket');
      await panel.locator('.ticket-page').first().waitFor();
      await panel.getByRole('button', { name: /Open in Live/ }).first().waitFor();
      await button.click();
      await page.locator('#live-dock[data-mode="full"]').waitFor({ timeout: 10000 });
      await page.keyboard.press('Escape');
      await page.locator('#live-dock:not([data-mode="full"])').waitFor();
      must(await panel.isVisible(), 'Esc closed the ticket beside the card instead of leaving full screen only');
    } finally {
      await page.unrouteAll({ behavior: 'ignoreErrors' });
      try { orchAsPerson('ticket', 'status', tid, 'dropped'); } catch (e) { /* already closed */ }
    }
  },
};
