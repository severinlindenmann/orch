// A conversation block on an add-on page (RP5, ORCH-2169): the person picks the thread with the stand-in workspace
// "Kitchen" (server.py), writes in its box and presses Send. Since the owner's walk of 28 Nov (O-26) the relay's own
// conversations are in Chat and its page has no thread any more, so the Relay page's view gets one conversation block
// here (the contract's `conversations`, as an add-on may send it). The click sends the real message.send; after a
// reload the message is in Chat's conversation with Kitchen.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Relay: write in a workspace thread on the Relay page',
  covers: ['message.send'],
  async run({ page, open, reload, act, text, orchAsPerson, workspace, standins, until }) {
    const r = standins.relay, ws = 'ws_kitchen001', words = 'Thread test: are you open on Saturday?';
    orchAsPerson('addon', 'add', 'relay', '--yes');   // always: an earlier click-through may have turned it off
    if (!fs.existsSync(path.join(workspace, '.orch', 'secrets', 'relay.json'))) {
      orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    }
    orchAsPerson('relay', 'refresh');
    await open('#home');
    await until(s => (s.addons || []).some(a => a.dashboard?.panel === 'phone'), 'the relay turned on');

    const view = '**/api/addon/relay';
    // This is a fixed contract fixture, not a live view: fetch it once before intercepting.
    // Fetching inside each handler races navigation/unroute and can abort the entire runner.
    const res = await page.request.get(new URL('/api/addon/relay', page.url()).href);
    const body = await res.json();
    if (!res.ok() || !Array.isArray(body?.view?.blocks)) throw new Error('Relay view fixture did not load');
    body.view.blocks.push({ type: 'conversations', title: 'Workspaces', items: [{ id: ws, name: 'Kitchen', messages: [] }] });
    await page.route(view, route => route.fulfill({ response: res, json: body }));
    await open('#addon/relay?chat=' + ws);
    const box = page.locator(`input[data-conv-input="${ws}"]`);
    await box.waitFor({ timeout: 30000 }).catch(async () => { throw new Error('no thread with Kitchen on the page:\n' + (await text()).slice(0, 800)); });
    await box.fill(words);
    await act('message.send', () => page.locator(`button[data-conv-send="${ws}"]`).click());
    await page.unrouteAll({ behavior: 'wait' });
    await open('#chat/' + ws);
    await reload();
    await page.locator('.chat-page').getByText(words).first().waitFor({ timeout: 20000 })
      .catch(async () => { throw new Error('the message is not in Chat with Kitchen after a reload:\n' + (await text()).slice(0, 800)); });
    // the relay stays on (as in l-phone)
  },
};
