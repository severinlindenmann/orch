'use strict';
// ORCH-7015: two run cards, each with a terminal of its own, on Review. The first command never ends: the person presses
// Enter, the card says Running with Stop; Stop ends it and the card says Stopped; It worked anyway answers it in the
// person's words and the card stays until Next card. The second card's command waited in its own terminal all the time.
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const { spawnSync } = require('node:child_process');
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

module.exports = {
  name: 'Two run cards, two terminals: Stop, and It worked anyway',
  covers: ['card.stop', 'card.said'],
  async run({ page, open, act, must, orch, orchAsPerson, shot }) {
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json();
      const into = st.delta ? st.set : st;
      if (!st.unchanged && into && (!st.delta || 'addons' in into)) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
      route.fulfill({ response: res, json: st });
    });
    const make = (title, cmd) => {
      const tid = idOf(orch('ticket', 'new', title));
      must(tid, 'no ticket was made');
      orch('ask', tid, title + '?', '--run', cmd, '--changes', title);
      return tid;
    };
    const first = make('Watch the oven', 'sleep 900'), second = make('Count the plates', 'echo orch-7015-second');
    const terms = () => (JSON.parse(orchAsPerson('session', 'list', '--json')).sessions || []).filter(x => x && x.command && x.open && x.tmux);
    const tmux = (term, ...args) => spawnSync('tmux', ['-L', term.tmux.socket, ...args], { encoding: 'utf8', env: { ...process.env, TMUX: '' } });
    const screen = term => tmux(term, 'capture-pane', '-p', '-t', '=' + term.tmux.session + ':').stdout || '';
    const front = '.swipe-card:not([aria-hidden="true"]) .run-card';
    const go = async (tid, cmd) => {
      await open('#review?card=' + encodeURIComponent('core:q:' + tid + ':q1'));
      const card = page.locator(front).filter({ hasText: cmd }).first();
      await card.waitFor();
      return card;
    };
    const waits = async cmd => {
      for (let i = 0; i < 40; i++) {
        const t = terms().find(x => screen(x).includes('$ ' + cmd));
        if (t) return t;
        await page.waitForTimeout(500);
      }
      throw new Error('no terminal shows ' + cmd);
    };
    try {
      await (await go(second, 'orch-7015-second')).getByRole('button', { name: 'Run in terminal' }).click();
      const two = await waits('echo orch-7015-second');
      const card = await go(first, 'sleep 900');
      await card.getByRole('button', { name: 'Run in terminal' }).click();
      const one = await waits('sleep 900');
      must(one.tmux.session !== two.tmux.session, 'two cards share one terminal');
      // the terminal on the card is ready for the person: typing is on and its size is set
      await page.locator(front + ' [data-typing="on"]').first().waitFor({ timeout: 30000 });
      await page.waitForTimeout(1000);
      tmux(one, 'send-keys', '-t', '=' + one.tmux.session + ':', 'Enter');  // the person's Enter in the first terminal
      await card.getByRole('button', { name: 'Stop', exact: true }).waitFor({ timeout: 30000 });  // followed by itself, no reload
      await shot('running', card);
      must(!/^orch-7015-second$/m.test(screen(two)), 'Enter in one terminal ran the command of the other card');
      await act('card.stop', () => card.getByRole('button', { name: 'Stop', exact: true }).click());
      await card.getByRole('button', { name: 'It worked anyway' }).waitFor({ timeout: 30000 });
      must(/Stopped/.test(await card.innerText()), 'the card does not say Stopped');
      await shot('stopped', card);
      await act('card.said', () => card.getByRole('button', { name: 'It worked anyway' }).click());
      const next = card.getByRole('button', { name: 'Next card' });
      await next.waitFor({ timeout: 30000 });
      await page.waitForTimeout(6000);  // two polls: the card stays on screen
      must(await next.isVisible(), 'the answered card left before Next card');
      await shot('worked', card);
      await next.click();
      await page.locator(front).filter({ hasText: 'sleep 900' }).first().waitFor({ state: 'hidden', timeout: 10000 });
      const q = JSON.parse(orchAsPerson('ticket', 'show', first, '--json')).questions[0];
      must(q.answer && q.decision.ran.said === true, 'the answer is not kept as the word of the person');
      must(terms().length === 1, 'the terminal of the stopped command is still open');
      // the second card is answered on its own: its waiting terminal closes by itself
      orchAsPerson('answer', second, 'q1', '--discard');
      for (let i = 0; i < 30 && terms().length; i++) await page.waitForTimeout(500);
      must(!terms().length, 'the waiting terminal of an answered card stayed open');
    } finally {
      for (const t of terms()) tmux(t, 'kill-session', '-t', '=' + t.tmux.session);
      try { orchAsPerson('config', 'set', 'focus.terminal_typing', 'off'); } catch (e) { /* never turned on */ }
    }
  },
};
