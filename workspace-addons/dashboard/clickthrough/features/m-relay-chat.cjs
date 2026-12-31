// Messages and group chats with the stand-in relay (server.py; the workspace "Kitchen" may receive text and files):
// - Relay: the person presses "Send a message" for Kitchen, writes in the chat with Kitchen and sends it; it is
//   delivered and still there after a reload.
// - A group chat on a ticket (made here as a helper would): the person writes to the group, finds it again as the
//   ticket's chat, and shares a ticket file with the group from the ticket page; it then stands in the own chat too.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Relay: message a workspace, write to a group, share a file',
  covers: ['chat.send_ws', 'group.say', 'group.share', 'page:chat'],
  async run({ page, open, reload, act, must, text, orch, orchAsPerson, python, workspace, standins, until, addonOff, shot }) {
    const r = standins.relay;
    // on every time: an earlier click-through on this lane may have turned the relay off and kept its connection
    // (e-ticket-chat-workspaces ends with addonOff('relay'); 23 Nov probe: 'never showed the relay turned on')
    orchAsPerson('addon', 'add', 'relay', '--yes');
    if (!fs.existsSync(path.join(workspace, '.orch', 'secrets', 'relay.json'))) {
      orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    }
    await open('#home');
    await until(s => (s.addons || []).some(a => a.dashboard?.panel === 'phone'), 'the relay turned on');

    // a message to Kitchen, started from Relay: its contact card's Open in Chat (ORCH-4229, draft B)
    await open('#addon/relay');
    const send = page.locator('.wsc-card').filter({ hasText: 'Kitchen' }).getByRole('link', { name: 'Open in Chat' }).first();
    await send.waitFor({ timeout: 30000 }).catch(async () => { throw new Error('no Open in Chat on the Kitchen card on Relay:\n' + (await text()).slice(0, 500)); });
    // the contact cards stand on the page itself: a card around them put their heading on its edge
    must(await page.locator('.blk-wsc').count() === 1 && await page.locator('.blk-wsc.card').count() === 0, 'the workspace cards sit in one more card');
    await send.click();
    const box = page.getByRole('textbox', { name: 'Message Kitchen' });
    await box.waitFor({ timeout: 20000 });
    await box.fill('Can you cook for twelve on Friday?');
    // the Send of this chat's own message box: a second Send button (left by an earlier click-through on the same
    // server; seen in two CI runs) can be on the page too (ORCH-1629)
    await act('chat.send_ws', () => page.locator('.chat-composer-area').filter({ has: box }).getByRole('button', { name: 'Send' }).click());
    // O-26 (28 Nov): the line says what orch knows: Sent once the relay took it (Delivered needs the other side's receipt)
    await page.locator('.chat-delivery').filter({ hasText: /^(Sent|Delivered)$/ }).first().waitFor({ timeout: 20000 }).catch(async () => { throw new Error('the message was not sent:\n' + (await text()).slice(0, 500)); });
    await reload();
    await page.locator('text=Can you cook for twelve on Friday? >> visible=true').first().waitFor({ timeout: 20000 })
      .catch(() => { throw new Error('the message to Kitchen is gone after a reload'); });
    // ORCH-5724: a half-written text in a workspace conversation is still there after a reload
    await box.waitFor({ timeout: 20000 });
    await box.fill('And could you bring');
    await reload();
    await box.waitFor({ timeout: 20000 });
    must((await box.inputValue()) === 'And could you bring', 'the half-written text to Kitchen is gone after a reload');
    await box.fill('');

    // a group chat on a ticket, with Kitchen in it
    const tid = JSON.parse(orch('ticket', 'new', 'Plan the summer party', '--json')).id;
    orchAsPerson('relay', 'group', 'add', tid, 'ws_kitchen001');
    python('import sys; from pathlib import Path; from orch import tickets\n' +   // a ticket file, as orch ticket attach makes it
      'tickets.attach(Path(sys.argv[1]), sys.argv[2], "guest-list.txt", b"Anna\\nBen\\nChiara\\n", "agent:standin")', workspace, tid);
    const inGroup = s => (s.groups?.hosted || []).find(g => g.ticket === tid);
    const members = s => (inGroup(s)?.members || []).filter(m => !m.left_at).map(m => m.ws);
    await until(s => members(s).includes('ws_kitchen001'), 'the group with Kitchen');
    // phone width (390): the page opens on a chat, and "‹ Chat" shows the list; wide: the list is always there
    const list = async () => {
      const back = page.getByRole('button', { name: '‹ Chat' }).first();
      if (await back.isVisible().catch(() => false)) await back.click();
    };
    await open('#chat');
    await list();
    await page.locator('[data-chat-action="select"]').filter({ hasText: 'Plan the summer party' }).first().click();
    const draft = page.locator('.chat-page textarea[data-thread]');
    await draft.waitFor({ timeout: 20000 });
    await draft.fill('Kitchen, can you bring the dessert?');
    await act('group.say', () => draft.press('Enter'));
    // once it has a chat line the group is the ticket's chat (one row under Ticket chats, team chat step 2); adding
    // and removing a member there is e-ticket-chat-workspaces.cjs
    await until(s => (s.ticket_chats || []).some(x => x.id === tid), 'the group as a ticket chat');
    await reload();
    await list();
    await page.locator(`.chat-list-row[data-id="${tid}"]`).first().click();
    // the visible one: at 390 the list (whose row repeats the last line) is hidden behind the open chat
    await page.locator('text=Kitchen, can you bring the dessert? >> visible=true').first().waitFor({ timeout: 20000 })
      .catch(() => { throw new Error('the group message is gone after a reload'); });

    await open('#ticket/' + tid);
    const share = page.getByRole('button', { name: 'Share with group' }).first();
    await share.waitFor({ timeout: 20000 }).catch(async () => { throw new Error('no Share with group button on the ticket:\n' + (await text()).slice(0, 600)); });
    await shot('share-with-group', share);
    await act('group.share', () => share.click());
    await page.getByText('Shared with the group.').first().waitFor({ timeout: 20000 });
    // ORCH-6929: the person who shares it sees it in their own chat, once, also after a reload and a second click
    const own = page.locator('.chat-page .live-chat-msg[data-w="y"] a.msg-file').filter({ hasText: 'guest-list.txt' });
    const once = async when => {
      await own.first().waitFor({ timeout: 20000 }).catch(async () => { throw new Error('the shared file is not in the own chat ' + when + ':\n' + (await text()).slice(0, 600)); });
      must(await own.count() === 1, 'the shared file stands ' + await own.count() + ' times in the own chat ' + when);
    };
    await open('#chat/' + tid);
    await once('after sharing');
    await shot('own-chat-with-the-file', own.first());
    const got = await page.request.get(new URL(await own.first().getAttribute('href'), page.url()).href);
    must(got.ok() && (await got.text()) === 'Anna\nBen\nChiara\n', 'the file in the own chat does not download');
    await reload();
    await once('after a reload');
    await open('#ticket/' + tid);
    await act('group.share', () => page.getByRole('button', { name: 'Share with group' }).first().click());
    await open('#chat/' + tid);
    await once('after a second share');
    await addonOff('relay');   // off again
  },
};
