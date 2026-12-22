// Open asks pinned above the message box, Run once with its output in the chat, and Allowed without asking (ORCH-3274,
// owner picked the mix of ORCH-3254 q3). A ticket whose helper stopped with four open asks: a run card for a script of
// the workspace (sh tools/hello.sh) and three questions. The stack sits right above the message box, newest on top,
// three shown with "and 1 more". One click on an option answers a question: it leaves the stack and its one line shows
// in the chat. Run once (with orch's confirm) runs the script: "hello" and exit 0 show in the chat, the card is answered
// and shrinks to "You ran it once · exit 0". Its line offers "Allow without asking next time…": the sheet adds it, and the
// stand-in helper's `orch run allowed` then runs it with no card (its run shows in the chat). Settings, What helpers may do lists it;
// Remove takes it off and the helper is refused again.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

module.exports = {
  name: 'Pinned asks: one click answers, Run once shows its output, Allow without asking',
  covers: ['card.once', 'run.allow', 'run.allow.remove'],
  async run({ page, open, act, must, orch, python, shot, until }) {
    const tid = idOf(orch('ticket', 'new', 'Put the picks page on the travel site'));
    must(tid, 'no ticket was made');
    // the helper ran and stopped (a saved conversation), and the workspace has the script it wants run
    python(`
import sys
from pathlib import Path
from orch import adapters, runs, tickets
root, tid = Path.cwd(), sys.argv[1]
tickets.record_session(root, tid, adapters.chosen(root), "ct-pinned-0001", runs.host())
(root / "tools").mkdir(exist_ok=True)
(root / "tools" / "hello.sh").write_text("echo hello\\n")
`, tid);
    orch('ask', tid, 'Which hall should we book?', '--option', 'Town hall', '--option', 'Boat house');
    orch('ask', tid, 'Run the check of the picks page?', '--run', 'sh tools/hello.sh');
    orch('ask', tid, 'Which colour for the header?', '--option', 'Green', '--option', 'Blue');
    orch('ask', tid, 'Send the link to Anna now?', '--option', 'Yes', '--option', 'Later');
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
    await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Focus</title><main>Focus</main>' }));
    await page.addInitScript(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });

    await open('#home');
    // the asks were written outside the page: its state can be one ask behind (the newest missing from the stack)
    await until(s => ((s.tickets || []).find(t => t.id === tid)?.questions || []).length === 4, 'the four asks');
    await page.waitForFunction(() => window.LiveLayer && document.getElementById('live-dock'), null, { timeout: 10000 });
    await page.evaluate(id => window.LiveLayer.open(id), tid);
    const pane = page.locator('#live-dock .live-pane').first();
    const stack = pane.locator('[data-live-ask]');
    await stack.locator('.live-pin').first().filter({ hasText: 'Send the link to Anna now?' }).waitFor({ timeout: 15000 })
      .catch(() => { throw new Error('the newest ask is not on top'); });

    // pinned right above the message box, newest on top, three shown and "and 1 more"
    must(await stack.evaluate(el => el.nextElementSibling?.matches('.live-msg')), 'the asks are not right above the message box');
    must(await stack.locator('.live-pin').count() === 3, 'the stack does not show three asks');
    must((await stack.locator('.live-pin').first().locator('.live-ask-q').innerText()).trim() === 'Send the link to Anna now?', 'the newest ask is not on top');
    const more = stack.locator('[data-key="live-pin-more"]');
    must((await more.innerText()).trim() === 'and 1 more', 'no "and 1 more"');
    await shot('stack', stack);
    await more.click();
    must(await stack.locator('.live-pin').count() === 4, '"and 1 more" does not open the fourth ask');

    // one click answers a question: it leaves the stack and shrinks to one line in the chat
    const hall = stack.locator('.live-pin', { hasText: 'Which hall should we book?' });
    await act('answer', () => hall.getByRole('button', { name: 'Town hall' }).click());
    await stack.locator('.live-pin', { hasText: 'Which hall should we book?' }).waitFor({ state: 'detached', timeout: 20000 });
    await pane.locator('[data-key="live-done"]', { hasText: 'You answered: Town hall' }).waitFor({ timeout: 20000 });

    // Run once: orch's confirm first, then the script runs here; the output and exit 0 show in the chat
    const card = stack.locator('.live-pin', { hasText: 'Run the check of the picks page?' });
    await card.locator('[data-act="once"]').click();
    must(/orch did not check this command/.test(await card.innerText()), 'Run once does not say orch did not check it');
    await act('card.once', () => card.locator('[data-act="once-confirmed"]').click());
    const job = pane.locator('[data-live-job][data-kind="once"]').first();
    await job.locator('.live-job-out').filter({ hasText: 'hello' }).waitFor({ timeout: 20000 });
    await job.getByText(/^exit 0/).waitFor({ timeout: 20000 });
    await stack.locator('.live-pin', { hasText: 'Run the check of the picks page?' }).waitFor({ state: 'detached', timeout: 20000 });
    await pane.locator('[data-key="live-done"]', { hasText: 'You ran it once · exit 0' }).waitFor({ timeout: 20000 });
    must(/You ran it once/.test(await job.innerText()), 'the command row does not say You ran it once');
    await shot('ran-once', job);

    // Allow without asking next time: the sheet with orch's words, then the helper runs it with no card
    await job.locator('[data-key="live-job-allow"]').click();
    const sheet = page.locator('dialog [data-key="live-allow-sheet"]');
    await sheet.waitFor({ timeout: 5000 });
    must(/your account.s rights/.test(await sheet.innerText()), 'the sheet does not say it has your account\'s rights');
    await shot('allow-sheet', sheet);
    await act('run.allow', () => page.locator('dialog [data-key="live-allow-ok"]').click());
    await job.locator('[data-key="live-job-allowed"]').waitFor({ timeout: 20000 });
    const out = orch('run', 'allowed', tid, '--', 'sh', 'tools/hello.sh');
    must(/hello/.test(out) && /Runs without asking/.test(out), 'the helper could not run the allowed script');
    const asked = JSON.parse(orch('ticket', 'show', tid, '--json'));
    const waiting = ((asked.ticket || asked).questions || []).filter(x => x.answer == null).length;
    must(waiting === 2, `the allowed run made a card (${waiting} open asks)`);
    await pane.locator('[data-live-job][data-kind="allowed"]').first().getByText(/Ran without asking/).waitFor({ timeout: 20000 });

    // Settings, Helper: the list, and Remove (the layer down to its bar, so the phone picture shows the page)
    await page.evaluate(() => window.LiveLayer.place('bar'));
    await open('#settings/rules');  // layout M (ORCH-4149): the list sits under What helpers may do
    const row = page.locator('[data-key^="settings-allowed-a_"]').first();
    await row.waitFor({ timeout: 15000 });
    must(/sh tools\/hello\.sh/.test(await row.innerText()), 'Settings does not list the allowed script');
    await shot('settings-list', page.locator('[data-key="settings-allowed"]'));
    await act('run.allow.remove', () => row.getByRole('button', { name: 'Remove' }).click());
    await page.locator('[data-key="settings-allowed-empty"]').waitFor({ timeout: 15000 });
    let refused = false;
    try { orch('run', 'allowed', tid, '--', 'sh', 'tools/hello.sh'); } catch (e) { refused = /not on the list/.test(String(e.stdout || '') + String(e.stderr || '')); }
    must(refused, 'a removed script still runs without asking');
  },
};
