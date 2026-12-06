// Run in terminal (ORCH-3197): a helper asks the person to run a command orch did not check (a run card with Copy
// only). On the ticket page the person clicks Run in terminal: typing into the plain terminal turns on (their own
// click), the workspace's plain terminal opens in the page's live layer with the command typed (no Enter), and the
// card says where it is. The live view comes from an add-on; the demo has none, so the page's state says it is on.
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const { spawnSync } = require('node:child_process');
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];
const CMD = 'echo orch-3197-typed';

module.exports = {
  name: 'Run in terminal on a run card orch cannot run',
  covers: ['terminal-typing.set'],
  async run({ page, open, act, must, orch, orchAsPerson }) {
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json();
      const into = st.delta ? st.set : st;
      if (!st.unchanged && into && (!st.delta || 'addons' in into)) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
      route.fulfill({ response: res, json: st });
    });
    const tid = idOf(orch('ticket', 'new', 'Send the corrected days'));
    must(tid, 'no ticket was made');
    orch('ask', tid, 'Send the corrected days?', '--run', CMD);
    try {
      await open('#ticket/' + tid);
      const card = page.locator('.run-card').filter({ hasText: CMD }).first();
      await card.waitFor();
      must(!(await card.getByRole('button', { name: /Run it now/ }).count()), 'a command orch did not check has Run it now');
      must(/Run in terminal types it into a terminal here/.test(await card.innerText()), 'the card does not say what Run in terminal does');
      await act('terminal-typing.set', () => card.getByRole('button', { name: 'Run in terminal' }).click());
      // typed, or the card's own error (said in the failure, ORCH-3225: a first run waited 20 s and told nothing)
      await page.locator('.run-card[data-state="typed"], .run-card .run-error').first().waitFor({ timeout: 30000 });
      const said = await page.locator('.run-card .run-error').first().textContent({ timeout: 500 }).catch(() => '');
      must(!said, 'Run in terminal did not type the command: ' + said);
      must(/Typed into the terminal on this page/.test(await page.locator('.run-card[data-state="typed"]').first().innerText()), 'the card does not say where the command is');
      const pane = page.locator('#live-dock .live-pane').filter({ hasText: 'Plain terminal' }).first();
      await pane.waitFor({ timeout: 20000 });
      // the command is on the terminal's own screen (tmux, as orch lists it), typed and not run: no output line
      const rows = JSON.parse(orchAsPerson('session', 'list', '--json')).sessions || [];
      const term = rows.find(x => x && x.kind === 'terminal' && x.open && x.tmux);
      must(term, 'the plain terminal is not open');
      let screen = '';
      for (let i = 0; i < 20 && !screen.includes(CMD); i++) {
        const r = spawnSync('tmux', ['-L', term.tmux.socket, 'capture-pane', '-p', '-t', '=' + term.tmux.session + ':'], { encoding: 'utf8', env: { ...process.env, TMUX: '' } });
        screen = r.stdout || '';
        if (!screen.includes(CMD)) await page.waitForTimeout(500);
      }
      must(screen.includes(CMD), 'the command is not typed into the terminal: ' + screen.trim().slice(-300));
      must(!screen.split('\n').some(l => l.trim() === 'orch-3197-typed'), 'the command ran without the person pressing Enter');
      const on = JSON.parse(orchAsPerson('config', 'get', 'focus.terminal_typing', '--json'));
      const v = typeof on === 'object' && on !== null ? on['focus.terminal_typing'] : on;
      must(v === true || v === 'on', 'typing into the plain terminal is not on after the click');
    } finally {
      // leave the workspace as it was: the terminal closed, typing off
      try { orchAsPerson('session', 'end', 'terminal'); } catch (e) { /* not open */ }
      try { orchAsPerson('config', 'set', 'focus.terminal_typing', 'off'); } catch (e) { /* never turned on */ }
    }
  },
};
