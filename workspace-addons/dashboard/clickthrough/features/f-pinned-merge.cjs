// A merge question in the side panel (ORCH-5315): it gets no text field (a typed yes is refused), only the way to its
// card, with a helper's earlier talk ("Look and answer" above the message box) and without one ("Why it waits", Open).
// The card on Review then merges with its Put it live button (the stand-in gh).
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

module.exports = {
  name: 'Pinned merge question: no text field, Look and answer opens its card',
  covers: ['review.answer'],
  async run({ page, open, act, must, orch, python, shot, until }) {
    const tid = idOf(orch('ticket', 'new', 'Put the new lunch menu live'));
    must(tid, 'no ticket was made');
    orch('ask', tid, 'Merge the lunch menu change?', '--link', 'Lunch menu change', '--open', 'https://github.com/standin/lunch/pull/7', '--merge', '--then', 'It goes live');
    const live = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
      description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
      dashboard: { label: 'Focus', icon: 'target', order: 20 } };
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json();
      const into = st.delta ? st.set : st;
      if (!st.unchanged && into && (!st.delta || 'addons' in into)) into.addons = [...(into.addons || []).filter(a => a.name !== live.name), live];
      route.fulfill({ response: res, json: st });
    });
    await page.addInitScript(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });

    await open('#home');
    await until(s => ((s.tickets || []).find(t => t.id === tid)?.questions || []).length === 1, 'the merge ask');
    const openPane = async () => {
      await page.waitForFunction(() => window.LiveLayer && document.getElementById('live-dock'), null, { timeout: 10000 });
      await page.evaluate(id => window.LiveLayer.open(id), tid);
    };
    // no helper has run on the ticket yet: the box says why it waits, without a field
    await openPane();
    const why = page.locator('#live-dock [data-key="start-why"]');
    await why.filter({ hasText: 'Merge the lunch menu change?' }).waitFor({ timeout: 15000 });
    must(await why.locator('input, textarea').count() === 0, 'the why box still has a text field');
    must((await why.locator('[data-key="start-why-open"]').getAttribute('href') || '').startsWith('#review?card='), 'Open does not lead to the card');
    await shot('merge-why', page.locator('#live-dock .live-pane').first());

    // the helper ran and stopped: the question is pinned above the message box, without a field
    python(`
import sys
from pathlib import Path
from orch import adapters, runs, tickets
root, tid = Path.cwd(), sys.argv[1]
tickets.record_session(root, tid, adapters.chosen(root), "ct-merge-0001", runs.host())
`, tid);
    await open('#home');
    await page.reload();
    await openPane();
    const ask = page.locator('#live-dock [data-live-ask] .live-pin').first();
    await ask.filter({ hasText: 'Merge the lunch menu change?' }).waitFor({ timeout: 15000 });
    must(await ask.locator('input, textarea').count() === 0, 'a merge question still has a text field');
    const look = ask.getByRole('link', { name: 'Look and answer' });
    must(await look.count() === 1, 'no Look and answer on the merge question');
    await shot('merge-ask', page.locator('#live-dock .live-pane').first());
    await look.click();
    await page.evaluate(() => window.LiveLayer.place('bar'));
    const merge = page.getByRole('button', { name: 'Put it live' }).first();
    await merge.waitFor({ timeout: 15000 });
    await shot('merge-card');
    await act('review.answer', () => merge.click());
    await until(s => ((s.tickets || []).find(t => t.id === tid)?.questions || []).every(q => q.answer != null), 'the merge answered');
  },
};
