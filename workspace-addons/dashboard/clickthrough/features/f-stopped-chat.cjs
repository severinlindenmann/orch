// A stopped helper keeps its chat (ORCH-3272, owner picked direction A of ORCH-3254). A ticket whose helper ran and
// stopped: its pane shows the chat with "The helper stopped", a command the helper suggested before the stop is greyed
// with no Run in terminal, and the message box stays with "Continue helper". "!echo ..." runs on this computer (the
// first time the box says where it runs and the second Send runs it): its output and exit 0 show in the chat and no
// helper starts. "!sleep 30" is stopped with Stop. Fresh start opens the Start choice and Back to the chat returns.
// Last, a message continues the helper (`run.continue`): the stand-in helper starts on the saved conversation.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

module.exports = {
  name: 'Stopped helper: the chat stays, ! runs here, Send continues',
  covers: ['run.continue', 'run.local', 'run.local.stop'],
  async run({ page, open, act, must, orch, python }) {
    const tid = idOf(orch('ticket', 'new', 'Fix the footer of the menu page'));
    must(tid, 'no ticket was made');
    // the helper ran: a saved conversation of the workspace's tool on this computer, and one chat line it wrote
    // (a suggested command) a minute before it stopped
    python(`
import sys, datetime
from pathlib import Path
from orch import adapters, runs, tickets
root, tid = Path.cwd(), sys.argv[1]
tickets.record_session(root, tid, adapters.chosen(root), "ct-stopped-0001", runs.host())
t = tickets.load(root, tid)
at = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=1)).isoformat(timespec="seconds")
t.setdefault("history", []).append({"at": at, "by": "agent:standin", "chat_message": True,
    "text": "The footer is fixed. Check it with this:\\n\`npm test\`"})
tickets._write(root, t)
`, tid);
    // the live layer shows with the live-session add-on on (as f-session-reopen.cjs: the page's state is told so)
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
    await page.waitForFunction(() => window.LiveLayer && document.getElementById('live-dock'), null, { timeout: 10000 });
    await page.evaluate(id => window.LiveLayer.open(id), tid);
    const pane = page.locator('#live-dock .live-pane').first();
    await pane.locator('[data-key="live-stopped"]').waitFor({ timeout: 15000 });
    must(/The helper stopped/.test(await pane.locator('[data-key="live-stopped"]').innerText()), 'no "The helper stopped" line');
    must(!(await pane.locator('[data-live-start-host]').count()), 'the Start choice replaced the chat');
    const old = pane.locator('[data-key="live-cmd-old"]');
    await old.waitFor({ timeout: 10000 });
    must(/From before the stop/.test(await old.innerText()), 'the old suggested command is not marked as from before the stop');
    must(!(await old.locator('[data-live-run]').count()), 'the old suggested command still offers Run in terminal');
    const field = pane.locator('[data-live-msg-text]');
    const send = pane.locator('[data-key="live-msg-send"]');
    must(/^Continue helper/.test((await send.innerText()).trim()), 'the Send button does not say Continue helper');
    must(/runs on this computer/.test(await pane.locator('[data-key="live-msg"]').innerText()), 'the ! hint is missing');

    // "!" once: the box says where it runs; the second Send runs it
    await field.fill('!echo hello-from-here');
    await send.click();
    await pane.getByText(/Press Send again to run it/).waitFor({ timeout: 5000 });
    await act('run.local', () => send.click());
    const job = pane.locator('[data-live-job]').first();
    await job.locator('.live-job-out').filter({ hasText: 'hello-from-here' }).waitFor({ timeout: 20000 });
    await job.getByText(/^exit 0/).waitFor({ timeout: 20000 });
    must(!(await page.evaluate(id => state.runs?.[id]?.running === true, tid)), 'a ! line started a helper');

    // a long one is stopped with Stop
    await field.fill('!sleep 30');
    await act('run.local', () => send.click());
    const sleeper = pane.locator('[data-live-job][data-state="running"]').first();
    await sleeper.waitFor({ timeout: 15000 });
    await act('run.local.stop', () => sleeper.getByRole('button', { name: 'Stop' }).click());
    await pane.locator('[data-live-job][data-state="stopped"]').first().waitFor({ timeout: 20000 });

    // Fresh start opens the Start choice; Back to the chat returns
    await pane.locator('[data-key="live-fresh"]').click();
    await pane.locator('[data-live-start-host]').waitFor({ timeout: 10000 });
    await pane.getByRole('button', { name: 'Back to the chat' }).click();
    await pane.locator('[data-key="live-stopped"]').waitFor({ timeout: 10000 });

    // Send continues the helper with the earlier conversation and the message
    await pane.locator('[data-live-msg-text]').fill('Now make the footer links bigger');
    await act('run.continue', () => pane.locator('[data-key="live-msg-send"]').click());
    const sent = JSON.parse(orch('run', 'status', tid, '--json'));
    must(JSON.stringify(sent).includes('Now make the footer links bigger'), 'the message did not reach the helper');
  },
};
