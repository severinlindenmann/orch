// Run in terminal (ORCH-3197, draft A of ORCH-3600): a helper asks the person to run a command orch did not check.
// On the ticket page the card shows the terminal box with the command; the person clicks Run in terminal: typing into
// the plain terminal turns on (their own click), the card's own window opens in the plain terminal with the command
// waiting for Enter, and the card shows that terminal inside itself. The person presses Enter there (here: a key sent
// to that window, as the person would type it): the command runs, the card answers itself "I ran it" and keeps what
// it printed on the ticket. The live view comes from an add-on; the demo has none, so the page's state says it is on.
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const { spawnSync } = require('node:child_process');
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];
const CMD = 'echo orch-3600-ran';

module.exports = {
  name: 'Run in terminal on a card with a command orch did not check',
  covers: ['terminal-typing.set', 'card.term'],
  async run({ page, open, reload, act, must, seen, orch, orchAsPerson }) {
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
    orch('ask', tid, 'Send the corrected days?', '--run', CMD, '--changes', 'Sends the days once', '--undo', 'Nothing to undo');
    const tmux = (term, ...args) => spawnSync('tmux', ['-L', term.tmux.socket, ...args], { encoding: 'utf8', env: { ...process.env, TMUX: '' } });
    try {
      await open('#ticket/' + tid);
      const card = page.locator('.run-card').filter({ hasText: CMD }).first();
      await card.waitFor();
      const before = await card.innerText();
      must(!(await card.getByRole('button', { name: /Run it now/ }).count()), 'a command orch did not check has Run it now');
      must(/Own terminal/.test(before), 'the card has no terminal box');
      must(/Changes[\s\S]*Sends the days once/.test(before) && /Undo[\s\S]*Nothing to undo/.test(before), 'the card does not show Changes and Undo');
      must(/orch did not check this command/.test(before), 'the card does not say orch did not check it');
      await act('card.term', () => card.getByRole('button', { name: 'Run in terminal' }).click());
      await page.locator('.run-card[data-state="live"], .run-card .run-error').first().waitFor({ timeout: 30000 });
      const said = await page.locator('.run-card .run-error').first().textContent({ timeout: 500 }).catch(() => '');
      must(!said, 'Run in terminal did not open the terminal: ' + said);
      must(/Press Enter in the terminal to run it/.test(await page.locator('.run-card[data-state="live"]').first().innerText()), 'the card does not say where the command is');
      const on = JSON.parse(orchAsPerson('config', 'get', 'focus.terminal_typing', '--json'));
      const v = typeof on === 'object' && on !== null ? on['focus.terminal_typing'] : on;
      must(v === true || v === 'on', 'typing into the plain terminal is not on after the click');
      // the card's window waits with the command shown, not run
      const rows = JSON.parse(orchAsPerson('session', 'list', '--json')).sessions || [];
      const term = rows.find(x => x && x.kind === 'terminal' && x.command && x.open && x.tmux);
      must(term, 'the card has no terminal of its own');
      const target = '=' + term.tmux.session + ':card-run';
      let screen = '';
      for (let i = 0; i < 30 && !screen.includes('$ ' + CMD); i++) {
        screen = tmux(term, 'capture-pane', '-p', '-t', target).stdout || '';
        if (!screen.includes('$ ' + CMD)) await page.waitForTimeout(500);
      }
      must(screen.includes('$ ' + CMD), 'the command is not waiting in the card\'s window: ' + screen.trim().slice(-300));
      must(!screen.split('\n').some(l => l.trim() === 'orch-3600-ran'), 'the command ran without the person pressing Enter');
      tmux(term, 'send-keys', '-t', target, 'Enter');  // the person's Enter
      await reload();
      must(/I ran it/.test(await seen([/I ran it/])), '"I ran it" is not on the ticket after Enter and a reload');
      const files = JSON.parse(orchAsPerson('ticket', 'artifacts', tid, '--json'));
      const list = Array.isArray(files) ? files : (files.files || files.artifacts || []);
      must(list.some(f => /card-run-q\d+\.txt/.test(f.name || '')), 'what it printed is not kept on the ticket');
      must(!(JSON.parse(orchAsPerson('session', 'list', '--json')).sessions || []).some(x => x && x.command && x.open), 'the card\'s terminal stayed open after its command ended');
    } finally {
      // leave the workspace as it was: the terminal closed, typing off
      try { orchAsPerson('config', 'set', 'focus.terminal_typing', 'off'); } catch (e) { /* never turned on */ }
    }
  },
};
