// Chat as a list of chats (ORCH-4585, draft E of ORCH-4569): a person starts a new chat, the helper answers (the
// stand-in writes the answer with `orch chat reply`), the person opens the chat (it is read), rates the answer, asks
// for another answer, renames and pins the chat, deletes it and brings it back with Undo. Every change is still
// there after a reload.
module.exports = {
  name: 'Chat: new chat, read, rate, try again, rename, pin, delete with Undo',
  covers: ['chat.seen', 'chat.rate', 'chat.again', 'chat.name', 'chat.pin', 'chat.delete'],
  async run({ page, open, reload, act, must, text, orch, until }) {
    const words = 'When is the autumn newsletter due?';
    await open('#chat');
    await page.locator('.chat-page [data-hc="new"]').first().click();
    await page.locator('.chat-page .chat-start').waitFor();
    await page.locator('.chat-page textarea[data-thread]').fill(words);
    await act('chat.say', () => page.locator('.chat-page [data-key="send"]').click());

    await open('#home');
    orch('chat', 'reply', 'On Tuesday, 22 December.', '--follow', 'Remind me on Monday');
    const state = await until(s => (s.chat?.chats || []).some(c => c.title === words && c.count >= 2 && c.unread), 'the answer in its chat');
    const cid = state.chat.chats.find(c => c.title === words).id;
    await act('chat.seen', () => open('#chat/' + cid));
    const row = page.locator(`.chat-page [data-hc="open"][data-id="${cid}"]`);
    must(!(await row.locator('.chat-hist-dot').count()), 'the chat still shows a new answer after it was opened');
    must((await page.locator('.chat-page .chat-follow').innerText()).includes('Remind me on Monday'), 'the follow-up question is not under the answer');

    const good = page.locator('.chat-page .msg-actions.newest [data-hc="rate"][data-value="good"]');
    await act('chat.rate', () => good.click());
    await reload();
    must((await good.getAttribute('aria-pressed')) === 'true', 'Good is gone after a reload');

    await act('chat.again', () => page.locator('.chat-page .msg-actions.newest [data-hc="again"]').click());

    const menu = async item => {
      await page.locator('.chat-page [data-key="hc-chat-menu"] > summary').click();
      await page.locator(`.chat-page [data-key="hc-menu-${item}"]`).click();
    };
    await menu('rename');
    const name = page.locator('.chat-page [data-key="hc-rename"]');
    await name.fill('Autumn newsletter');
    await act('chat.name', () => name.press('Enter'));
    await act('chat.pin', () => menu('pin'));
    await reload();
    must((await row.innerText()).includes('Autumn newsletter'), 'the new name is gone after a reload');
    must((await row.getAttribute('data-pinned')) === 'true', 'the chat is not pinned after a reload');

    await act('chat.delete', () => menu('delete'));
    must(!(await row.count()), 'the deleted chat is still in the list');
    await act('chat.delete', () => page.getByRole('button', { name: 'Undo' }).click());
    await reload();
    await row.waitFor({ timeout: 15000 }).catch(() => {});   // the first picture after a load can lack it
    must((await row.count()) === 1, 'Undo did not bring the chat back');
    must((await text()).includes('On Tuesday, 22 December.'), 'the answer is gone after Undo');
  },
};
