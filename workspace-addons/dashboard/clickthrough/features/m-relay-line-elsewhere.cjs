// ORCH-5724 with ORCH-5124: a line a person typed in another workspace is a chat line here, with no ticket and no card.
// The person had the conversation with the stand-in workspace "Kitchen" (server.py) open and went to Home, which stays
// as it is; the line comes. Home says so without a click: the number at Chat in the menu, at 390 the dot on More. Both
// go when the conversation is opened.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Relay: a line from another workspace shows on Home and on the phone\'s More',
  covers: ['page:chat'],
  async run({ page, open, must, orchAsPerson, python, workspace, standins, until, addonOff, shot }) {
    const r = standins.relay, ws = 'ws_kitchen001', words = 'Lunch is ready at twelve. Shall we bring plates?';
    orchAsPerson('addon', 'add', 'relay', '--yes');   // always: an earlier click-through may have turned it off
    if (!fs.existsSync(path.join(workspace, '.orch', 'secrets', 'relay.json'))) {
      orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    }
    orchAsPerson('relay', 'refresh');
    await open('#home');
    const before = await until(s => (s.addons || []).some(a => a.dashboard?.panel === 'phone'), 'the relay turned on');

    // in the conversation, then to Home by the menu: the same page stays open from here on
    await open('#chat/' + ws);
    await page.getByRole('textbox', { name: 'Message Kitchen' }).waitFor({ timeout: 30000 });
    await page.locator('#side-nav a.nav-item[href="#home"]').click();
    await page.waitForFunction(() => location.hash === '#home', null, { timeout: 10000 });
    await page.waitForTimeout(5000);   // Home settles: its own looks at the state are done

    // the line comes as the workspace's own relay pull saves it: the message file, then its conversation
    python('import sys; from pathlib import Path; from orch import chat, net, relay, tickets\n' +
      'root = Path(sys.argv[1]); mid = relay.new_id()\n' +
      'm = {"id": mid, "v": 1, "from": sys.argv[2], "type": "text", "created_at": tickets.now(), "body": {"text": sys.argv[3], "via": "dashboard"}}\n' +
      'net.write_json(root / ".orch" / "inbox" / (mid + ".json"), m); chat.dm_import_on_pull(root, [m])', workspace, ws, words);

    const count = page.locator('#side-nav a.nav-item[href="#chat"] .count');
    const shown = await count.waitFor({ timeout: 20000 }).then(() => true, () => false);
    await shot('line-on-home', null, [[1280, 800], [390, 844]]);
    must(shown, 'no number at Chat in the menu on Home 20 s after the line came');
    must((await count.innerText()).trim() === '1', 'the number at Chat is not 1');
    const now = await until(s => s, 'the state');
    must((now.tickets || []).length === (before.tickets || []).length, 'the line made a ticket');

    await page.setViewportSize({ width: 390, height: 844 });
    try {
      const more = page.locator('#tabbar [data-tab="more"]');
      await more.locator('.dot').waitFor({ timeout: 15000 }).catch(() => { throw new Error('no dot on More at 390 while a line waits'); });
      must((await more.getAttribute('aria-label')) === 'More, Chat: 1 unread', 'More does not say what waits behind it');
      await open('#chat/' + ws);
      await page.locator('.chat-log').getByText(words).first().waitFor({ timeout: 20000 });
      await open('#home');
      await page.waitForFunction(() => !document.querySelector('#tabbar [data-tab="more"] .dot') && !document.querySelector('#side-nav a.nav-item[href="#chat"] .count'), null, { timeout: 15000 })
        .catch(() => { throw new Error('the dot or the number stays after the conversation was opened'); });
    } finally { await page.setViewportSize({ width: 1280, height: 900 }); }
    await addonOff('relay');   // off again
  },
};
