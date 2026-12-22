// An orch command only a person may run, on a run card (ORCH-4903, owner picked A): the helper's own shell is refused,
// so it asks with a run card. On Review the card has Run in terminal and no Run it now or Run once; the click types the
// command into the terminal on the card and nothing runs until the person presses Enter there. Then the setting is
// changed, the card answered itself "I ran it" and what the command printed is a file on the ticket. The live view comes
// from an add-on; the demo has none, so the page's state says it is on (as q-run-in-terminal.cjs).
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const { spawnSync } = require('node:child_process');
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];
const WORDS = ['config', 'set', 'workspace.ios_builds', 'ci'];
const CMD = 'orch ' + WORDS.join(' ');

module.exports = {
  name: 'A person-only orch command on a run card, run in the terminal on Review',
  covers: ['terminal-typing.set', 'card.term'],
  async run({ page, open, act, must, orch, orchAsPerson, shot }) {
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json();
      const into = st.delta ? st.set : st;
      if (!st.unchanged && into && (!st.delta || 'addons' in into)) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
      route.fulfill({ response: res, json: st });
    });
    const value = () => {
      const got = JSON.parse(orchAsPerson('config', 'get', 'workspace.ios_builds', '--json'));
      return typeof got === 'object' && got !== null ? got['workspace.ios_builds'] : got;
    };
    let refused = '';
    try { orch(...WORDS); } catch (e) { refused = String(e.stdout || '') + String(e.stderr || ''); }
    must(/Only a person changes where iOS builds run/.test(refused), 'a helper can run the command itself: ' + refused);
    const tid = idOf(orch('ticket', 'new', 'Build the phone app in CI only'));
    must(tid, 'no ticket was made');
    orch('ask', tid, 'Build the phone app in CI only from now on?', '--run', CMD, '--changes', 'iOS builds run in CI, never here');
    const tmux = (term, ...args) => spawnSync('tmux', ['-L', term.tmux.socket, ...args], { encoding: 'utf8', env: { ...process.env, TMUX: '' } });
    try {
      await open('#review');
      const row = page.getByRole('button', { name: /Build the phone app in CI only from now on/ }).first();
      if (await row.count()) await row.click();
      const card = page.locator('.swipe-card:not([aria-hidden="true"]) .run-card').filter({ hasText: CMD }).first();
      await card.waitFor();
      must(!(await card.getByRole('button', { name: /Run it now|Run once/ }).count()), 'an orch command orch did not check runs by a click alone');
      await shot('ready', card);
      await act('card.term', () => card.getByRole('button', { name: 'Run in terminal' }).click());
      await page.locator('.run-card[data-state="live"], .run-card .run-error').first().waitFor({ timeout: 30000 });
      const said = await page.locator('.run-card .run-error').first().textContent({ timeout: 500 }).catch(() => '');
      must(!said, 'Run in terminal did not open the terminal: ' + said);
      const rows = JSON.parse(orchAsPerson('session', 'list', '--json')).sessions || [];
      const term = rows.find(x => x && x.kind === 'terminal' && x.open && x.tmux);
      must(term, 'the plain terminal is not open');
      const target = '=' + term.tmux.session + ':card-run';
      let screen = '';
      for (let i = 0; i < 30 && !screen.includes('$ ' + CMD); i++) {
        screen = tmux(term, 'capture-pane', '-p', '-t', target).stdout || '';
        if (!screen.includes('$ ' + CMD)) await page.waitForTimeout(500);
      }
      must(screen.includes('$ ' + CMD), 'the command is not waiting in the card\'s window: ' + screen.trim().slice(-300));
      must(value() !== 'ci', 'the command ran without the person pressing Enter');
      await shot('waiting', page.locator('.run-card[data-state="live"]').first());
      tmux(term, 'send-keys', '-t', target, 'Enter');  // the person's Enter
      let q = null;
      for (let i = 0; i < 40 && !(q && q.answer); i++) {
        await page.waitForTimeout(500);
        const t = JSON.parse(orchAsPerson('ticket', 'show', tid, '--json'));
        q = ((t.ticket || t).questions || [])[0];
      }
      must(q && q.answer === 'I ran it', 'the card did not answer itself after Enter: ' + JSON.stringify(q && q.answer));
      must(value() === 'ci', 'the setting is not changed after the command ran');
      const files = JSON.parse(orchAsPerson('ticket', 'artifacts', tid, '--json'));
      const list = Array.isArray(files) ? files : (files.files || files.artifacts || []);
      must(list.some(f => /card-run-q\d+\.txt/.test(f.name || '')), 'what it printed is not kept on the ticket');
      await open('#review');
      await page.locator('.run-card').filter({ hasText: CMD }).first().waitFor({ state: 'detached', timeout: 20000 });
    } finally {
      // leave the workspace as it was: the setting back, the terminal closed, typing off
      try { orchAsPerson('config', 'set', 'workspace.ios_builds', 'here'); } catch (e) { /* never set */ }
      try { orchAsPerson('session', 'end', 'terminal'); } catch (e) { /* not open */ }
      try { orchAsPerson('config', 'set', 'focus.terminal_typing', 'off'); } catch (e) { /* never turned on */ }
    }
  },
};
