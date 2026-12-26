// Relay: what a workspace may do here, as the signed-in person (ORCH-4462). Kitchen may give tasks but is asked
// each time: Always allow on its card gives the Always, the card says Take back, and Take back ends it. The
// stand-in relay's Kitchen may not give tasks (other click-throughs count on that), so only the card's state is
// set to "asked each time" on the way to the page; the two clicks and what they store are the real ones.
module.exports = {
  name: 'Relay: Always allow and Take back on a workspace card',
  covers: ['contact.give_always', 'contact.take_back'],
  async run({ page, open, reload, act, must, python, workspace, standins, orchAsPerson, until, shot }) {
    const fs = require('node:fs');
    const path = require('node:path');
    const r = standins.relay;
    orchAsPerson('addon', 'add', 'relay', '--yes');
    if (!fs.existsSync(path.join(workspace, '.orch', 'secrets', 'relay.json'))) {
      orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    }
    await open('#home');
    await until(s => (s.addons || []).some(a => a.dashboard?.panel === 'phone'), 'the relay turned on');

    const view = '**/api/addon/relay';
    await page.route(view, async route => {
      const res = await route.fetch();
      const body = await res.json().catch(() => null);
      const mark = node => {
        if (Array.isArray(node)) node.forEach(mark);
        else if (node && typeof node === 'object') {
          if (node.id === 'ws_kitchen001' && node.they) node.they.tasks = node.always?.tasks ? 'always' : 'ask';
          Object.values(node).forEach(mark);
        }
      };
      mark(body);
      await route.fulfill({ response: res, json: body });
    });
    const live = () => JSON.parse(python('import json, sys; from pathlib import Path; from orch import grants\n' +
      'print(json.dumps([g["action"] for g in grants.listing(Path(sys.argv[1]), "ws_kitchen001")]))', workspace));
    try {
      await open('#addon/relay');
      const card = page.locator('.wsc-card').filter({ hasText: 'Kitchen' }).first();
      const give = card.getByRole('button', { name: 'Always allow: Give tasks by Kitchen' });
      await give.waitFor({ timeout: 30000 });
      await shot('relay-always-before', card);
      await act('contact.give_always', () => give.click());
      must(live().join() === 'make_ticket', 'Always allow did not store the Always: ' + live());
      await reload();
      const back = card.getByRole('button', { name: 'Take back: Give tasks by Kitchen' });
      await back.waitFor({ timeout: 30000 });
      await shot('relay-always-given', card);
      await act('contact.take_back', () => back.click());
      must(!live().length, 'the Always is still live after Take back: ' + live());
      await reload();
      await give.waitFor({ timeout: 30000 });
    } finally {
      await page.unroute(view);
    }
  },
};
