// A connection the helper made (ORCH-4590, draft E screen 12 of ORCH-4569): the helper keeps the password in the
// key store and answers with its card. The page never holds the password until Show (it comes and goes again),
// Delete asks first and has Undo, and a connection that ended says so with "Make a new one".
const PW = 'not-a-real-password-4590';
module.exports = {
  name: 'Chat: a connection card with Show, Copy, Delete and Undo',
  covers: ['chat.key.delete'],
  async run({ page, open, reload, act, must, orch, python, until }) {
    const words = 'I need to see the screen of the test machine';
    await open('#chat');
    await page.locator('.chat-page [data-hc="new"]').first().click();
    await page.locator('.chat-page textarea[data-thread]').fill(words);
    await act('chat.say', () => page.locator('.chat-page [data-key="send"]').click());
    const id = python(
      'import sys; from pathlib import Path; from orch import chatkeys; ' +
      'print(chatkeys.keep(Path("."), "Remote screen for the test machine", sys.argv[1], "screen", ' +
      '["Address=vnc://test-machine.example:5901", "User=demo-user"], until="23:59")["id"])', PW).trim();
    orch('chat', 'reply', 'Done. Open the address in your remote-screen program and sign in with the user and the password below.',
      '--ref', 'connection:' + id);
    const state = await until(s => (s.chat?.chats || []).some(c => c.title === words && c.count >= 2), 'the answer in its chat');
    must(!JSON.stringify(state).includes(PW), 'the password is in the page state');
    const cid = state.chat.chats.find(c => c.title === words).id;
    await open('#chat/' + cid);

    const card = page.locator('.chat-page .conn-card').first();
    await card.waitFor();
    must((await card.innerText()).includes('demo-user'), 'the card does not show the user');
    must(!(await page.content()).includes(PW), 'the password is on the page before Show');
    await card.locator('[data-chat-key="show"]').click();
    await card.locator('.conn-shown, .conn-say:not(:empty)').first().waitFor();
    must((await card.innerText()).includes(PW), 'Show did not show the password: ' + (await card.innerText()));
    await card.locator('[data-chat-key="show"]').click();
    await card.locator('.conn-shown').waitFor({ state: 'detached' });
    must(!(await page.content()).includes(PW), 'Hide left the password on the page');

    await card.locator('[data-chat-key="delete"]').click();
    await act('chat.key.delete', () => card.locator('[data-chat-key="delete-yes"]').click());
    await reload();
    const again = page.locator('.chat-page .conn-card').first();
    must((await again.getAttribute('data-state')) === 'deleted', 'the card does not say Deleted after a reload');
    await act('chat.key.delete', () => again.locator('[data-chat-key="undo"]').click());
    await reload();
    must((await page.locator('.chat-page .conn-card').first().getAttribute('data-state')) === 'ready', 'Undo did not put it back');

    orch('chat', 'kept', id, 'end');
    await until(s => (s.chat?.messages || []).some(m => (m.refs || []).some(r => r.id === id && r.state === 'ended')), 'the card ended');
    await reload();
    const ended = page.locator('.chat-page .conn-card').first();
    must((await ended.getAttribute('data-state')) === 'ended', 'an ended connection does not say Ended');
    must(await ended.locator('[data-chat-key="new"]').count() === 1, 'an ended connection has no Make a new one');
  },
};
