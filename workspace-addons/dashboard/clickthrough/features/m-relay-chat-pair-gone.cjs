// ORCH-5123, with the stand-in relay (workspace "Kitchen"): a text written while the relay cannot be reached says
// "Not sent yet"; after the admin takes the pair away the conversation is still listed and readable, with one sentence
// that says why nobody writes there, and "No chats yet" does not stand above it.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Relay: a conversation stays when its pair is taken away',
  covers: ['chat.send_ws', 'page:chat'],
  async run({ page, open, reload, act, orchAsPerson, workspace, standins, until, addonOff, shot, text }) {
    const r = standins.relay;
    const conn = path.join(workspace, '.orch', 'secrets', 'relay.json');
    orchAsPerson('addon', 'add', 'relay', '--yes');
    if (!fs.existsSync(conn)) orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    const list = path.join(workspace, '.agents', 'skills', 'orch-relay', 'workspaces.json');
    const fail = what => async () => { throw new Error(what + ':\n' + (await text()).slice(0, 700)); };
    await open('#home');
    await until(s => (s.addons || []).some(a => a.dashboard?.panel === 'phone'), 'the relay turned on');
    await open('#chat/ws_kitchen001');
    const box = page.getByRole('textbox', { name: 'Message Kitchen' });
    await box.waitFor({ timeout: 30000 });

    const connection = fs.readFileSync(conn, 'utf8');
    try {   // the relay cannot be reached: nothing listens on port 9
      fs.writeFileSync(conn, JSON.stringify({ ...JSON.parse(connection), url: 'http://127.0.0.1:9' }));
      await box.fill('Is the soup ready?');
      await act('chat.send_ws', () => page.locator('.chat-composer-area').filter({ has: box }).getByRole('button', { name: 'Send' }).click());
      await page.locator('.chat-delivery').filter({ hasText: 'Not sent yet' }).first().waitFor({ timeout: 30000 }).catch(fail('no "Not sent yet"'));
      await shot('relay-off');
    } finally { fs.writeFileSync(conn, connection); }

    const listed = fs.readFileSync(list, 'utf8');
    try {   // the admin took the pair away: the list no longer has Kitchen
      fs.writeFileSync(list, JSON.stringify({ ...JSON.parse(listed), workspaces: [] }));
      await reload();
      await page.locator('text=Is the soup ready? >> visible=true').first().waitFor({ timeout: 30000 }).catch(fail('the conversation is gone'));
      await page.getByText('Nobody can write here now').first().waitFor({ timeout: 20000 }).catch(fail('no word why nobody can write'));
      if (await box.count()) throw new Error('a message box for a workspace that is no longer listed');
      if (await page.getByText('No chats yet').filter({ visible: true }).count()) await fail('"No chats yet" above the listed chats')();
      await shot('pair-gone');
    } finally { fs.writeFileSync(list, listed); }
    orchAsPerson('relay', 'inbox');   // the waiting text goes out
    await addonOff('relay');
  },
};
