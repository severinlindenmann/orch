// ORCH-5724 (F3 walk, 24 Dec): you ask your helper in Chat and go to another page; the helper answers. Every page
// says so: the dot at Chat in the menu and "●" in the tab title; on a phone, where Chat sits behind More, a dot on
// More. All three go when the chat is opened. And on a phone Back from an open conversation shows the list of chats
// (before: the address changed to #chat and the screen kept the conversation).
module.exports = {
  name: 'Chat: a helper\'s answer shows on every page and on the phone\'s More; Back shows the list',
  covers: ['page:chat'],
  async run({ page, open, act, must, orch, until, shot }) {
    const words = 'What is still open this week?';
    await open('#chat');
    await page.locator('.chat-page [data-hc="new"]').first().click();
    await page.locator('.chat-page .chat-start').waitFor();
    await page.locator('.chat-page textarea[data-thread]').fill(words);
    await act('chat.say', () => page.locator('.chat-page [data-key="send"]').click());

    await open('#home');
    orch('chat', 'reply', 'Two tickets: the price list and the newsletter.');
    const state = await until(s => (s.chat?.chats || []).some(c => c.title === words && c.unread), 'the answer in its chat');
    const cid = state.chat.chats.find(c => c.title === words).id;
    const menuDot = page.locator('#side-nav a.nav-item[href="#chat"] .chat-hist-dot');
    const titled = on => page.waitForFunction(want => document.title.startsWith('● ') === want, on, { timeout: 15000 });
    for (const where of ['#home', '#tickets']) {
      await open(where);
      await menuDot.waitFor({ timeout: 15000 }).catch(() => { throw new Error('no New answer dot at Chat in the menu on ' + where); });
      await titled(true).catch(() => { throw new Error('no dot in the tab title on ' + where); });
      must((await page.locator('#side-nav a.nav-item[href="#chat"]').getAttribute('aria-label')) === 'Chat, New answer', 'the menu entry does not say New answer on ' + where);
    }
    await open('#home');
    await shot('answer-on-home', null, [[1280, 800], [390, 844]]);

    // the phone: Chat is behind More, and More carries the dot
    await page.setViewportSize({ width: 390, height: 844 });
    try {
      const more = page.locator('#tabbar [data-tab="more"]');
      await more.locator('.dot').waitFor({ timeout: 15000 }).catch(() => { throw new Error('no dot on More at 390 while Chat has a new answer'); });
      must((await more.getAttribute('aria-label')) === 'More, Chat: New answer', 'More does not say what waits behind it');
      // More > Chat opens the newest chat: it is read, and every sign goes
      await more.click();
      await act('chat.seen', () => page.locator('#side-nav a.nav-item[href="#chat"]').click());
      await titled(false).catch(() => { throw new Error('the dot stays in the tab title after the chat was opened'); });
      await page.waitForFunction(() => !document.querySelector('#tabbar [data-tab="more"] .dot') && !document.querySelector('#side-nav a.nav-item[href="#chat"] .chat-hist-dot'), null, { timeout: 15000 })
        .catch(() => { throw new Error('the dot stays on More or at Chat after the chat was opened'); });

      // Back from an open conversation: "‹ Chat" shows the list, a tap opens the chat on its own address, Back shows the list
      const list = page.locator('.chat-page .chat-list'), talk = page.locator('.chat-page .chat-main');
      await page.getByRole('button', { name: '‹ Chat' }).first().click();
      await page.locator(`.chat-page [data-hc="open"][data-id="${cid}"]`).click();
      await page.waitForFunction(id => location.hash === '#chat/' + id, cid, { timeout: 10000 });
      await talk.waitFor({ state: 'visible', timeout: 10000 }).catch(() => { throw new Error('the tapped chat is not on screen'); });
      must(!(await list.isVisible()), 'the list stays on screen beside the tapped chat');
      await shot('conversation', null, [[390, 844]]);
      await page.goBack();
      await page.waitForFunction(() => location.hash === '#chat', null, { timeout: 10000 });
      await list.waitFor({ state: 'visible', timeout: 10000 }).catch(() => { throw new Error('Back from the conversation did not show the list of chats'); });
      must(!(await talk.isVisible()), 'Back left the conversation on screen');
      await shot('after-back', null, [[390, 844]]);
      // forward opens it again; Back from the list leaves Chat
      await page.goForward();
      await talk.waitFor({ state: 'visible', timeout: 10000 }).catch(() => { throw new Error('Forward did not open the conversation again'); });
      await page.goBack();
      await page.goBack();
      await page.waitForFunction(() => location.hash === '#home', null, { timeout: 10000 }).catch(() => { throw new Error('Back from the list did not leave Chat'); });
    } finally { await page.setViewportSize({ width: 1280, height: 900 }); }
  },
};
