// Full test ft05 (ORCH-6731), Live, a helper that ran and stopped and whose conversation is not on this computer: after
// a reload its pane is still its chat with the command it ran, a lone "!" asks for the command, and Fresh start takes
// the words in the box to the new helper. Then four panes at 1280: every message box can be read and used.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

module.exports = {
  name: 'Live: a stopped helper after a reload, Fresh start with the words in the box, four panes at 1280',
  covers: ['run.send', 'run.start'],
  async run({ page, open, act, must, orch, python, shot }) {
    const ids = ['Order the new chairs', 'Write the menu for March', 'Call the printer back', 'Check the opening hours'].map(t => idOf(orch('ticket', 'new', t)));
    must(ids.every(Boolean), 'a ticket was not made');
    python(`
import sys
from pathlib import Path
from orch import tickets
root = Path.cwd()
for tid in sys.argv[1:]:
    t = tickets.load(root, tid)
    t["runs"] = [{"id": "r_ft05" + tid[-4:], "agent": "standin", "by": "human:me", "started": tickets.now()}]
    tickets.write(root, t)
`, ...ids);
    const live = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
      description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
      dashboard: { label: 'Focus', icon: 'target', order: 20 } };
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json(), into = st.delta ? st.set : st;
      if (!st.unchanged && into && (!st.delta || 'addons' in into)) into.addons = [...(into.addons || []).filter(a => a.name !== live.name), live];
      route.fulfill({ response: res, json: st });
    });
    await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Focus</title><main>Focus</main>' }));
    await page.setViewportSize({ width: 1280, height: 800 });
    const show = async () => {
      await open('#home');
      await page.waitForFunction(() => window.LiveLayer && document.getElementById('live-dock'), null, { timeout: 10000 });
      await page.evaluate(id => window.LiveLayer.open(id), ids[0]);
    };
    await show();
    const pane = page.locator('#live-dock .live-pane').first(), field = () => pane.locator('[data-live-msg-text]'), send = () => pane.locator('[data-key="live-msg-send"]');
    await field().waitFor({ timeout: 15000 });

    // a lone "!" is no message
    await field().fill('!');
    await send().click();
    await pane.getByText('Type a command after !').waitFor({ timeout: 5000 });
    // a command, then a reload: the chat and its output are still there
    await field().fill('!echo still-here');
    await send().click();
    await pane.getByText(/Press Send again to run it/).waitFor({ timeout: 5000 });
    await act('run.local', () => send().click());
    await pane.locator('.live-job-out').filter({ hasText: 'still-here' }).waitFor({ timeout: 20000 });
    await page.reload();
    await show();
    await pane.locator('.live-job-out').filter({ hasText: 'still-here' }).waitFor({ timeout: 20000 });
    must(!(await pane.locator('[data-live-start-host]').count()), 'after a reload the Start choice replaced the chat');
    await shot('live-stopped-after-reload');

    // four panes at 1280, on the right as people keep them: the box is wide enough, nothing is cut
    await page.evaluate(() => window.LiveLayer.place('bottom'));
    for (const id of ids.slice(1)) await page.evaluate(i => window.LiveLayer.beside(i), id);
    await page.waitForFunction(() => document.querySelectorAll('#live-dock .live-pane [data-live-msg-text]').length >= 3, null, { timeout: 15000 });
    await page.waitForTimeout(500);
    // the dock takes half the window, as in the picture of the fault: the panes are about 200 px wide
    await page.evaluate(() => { document.querySelector('#live-dock .live-panel').style.width = '820px'; });
    await page.waitForTimeout(300);
    const bad = await page.evaluate(() => [...document.querySelectorAll('#live-dock .live-pane')].flatMap((p, i) => {
      const b = p.getBoundingClientRect(), t = p.querySelector('[data-live-msg-text]')?.getBoundingClientRect(), out = [];
      if (t && t.width < b.width * 0.7) out.push(`pane ${i + 1} (${Math.round(b.width)} px): the message box is ${Math.round(t.width)} px wide`);
      for (const e of p.querySelectorAll('[data-key="live-msg-send"], .live-stat .pill, .live-ctl > *')) { const r = e.getBoundingClientRect(); if (r.width && (r.right > b.right + 1 || e.scrollWidth > e.clientWidth + 1)) out.push(`pane ${i + 1}: "${e.textContent.trim() || e.getAttribute('aria-label')}" is cut`); }
      return out;
    }));
    await shot('live-four-panes');
    must(!bad.length, bad.join('; '));

    // Fresh start takes the words in the box with it
    const first = page.locator('#live-dock .live-pane').first();
    const tid = await first.locator('[data-live-msg-text]').getAttribute('data-live-msg-text');
    await first.locator('[data-live-msg-text]').fill('Start with the red chairs');
    await first.locator('[data-key="live-fresh"]').click();
    await first.locator('[data-key="start-fresh"] button[data-start]').waitFor({ timeout: 10000 });
    await act('run.send', () => first.locator('[data-key="start-fresh"] button[data-start]').click());
    await page.waitForFunction(id => !liveMsgDraft.get(id), tid, { timeout: 10000 });
    const said = orch('run', 'status', tid, '--json') + orch('ticket', 'show', tid, '--json');
    must(said.includes('Start with the red chairs'), 'the new helper does not get the words');
  },
};
