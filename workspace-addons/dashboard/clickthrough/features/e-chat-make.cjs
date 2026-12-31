// A chat becomes a ticket (ORCH-4585, draft E of ORCH-4569): the person opens the chat's menu, "Make it a ticket,
// space or epic", the card shows what the helper filled in; Only make it makes the ticket (the chip is on the chat
// after a reload), Undo takes it back, then the same chat becomes a space.
module.exports = {
  name: 'Chat: make a chat a ticket, undo it, make it a space',
  covers: ['chat.card', 'chat.make', 'chat.unmake'],
  async run({ page, open, reload, act, must, orch, orchAsPerson, until }) {
    const words = 'The contact form on the pricing page shows an error';
    await open('#chat');
    await page.locator('.chat-page [data-hc="new"]').first().click();
    await page.locator('.chat-page textarea[data-thread]').fill(words);
    await act('chat.say', () => page.locator('.chat-page [data-key="send"]').click());
    orch('chat', 'reply', 'The form sends to an old address. Shall I fix it?', '--ref', 'proposal:Fix the contact form',
      '--about', 'The form sends to an address that no longer exists.', '--done-when', 'A test message arrives.',
      '--step', 'Change the address', '--step', 'Send a test message');
    const state = await until(s => (s.chat?.chats || []).some(c => c.title === words && c.count >= 2), 'the answer in its chat');
    const cid = state.chat.chats.find(c => c.title === words).id;
    await open('#chat/' + cid);

    const menu = async item => {
      await page.locator('.chat-page [data-key="hc-chat-menu"] > summary').click();
      await page.locator(`.chat-page [data-key="hc-menu-${item}"]`).click();
    };
    // ORCH-4785: both menus were as narrow as their button, one letter per line
    for (const key of ['hc-chat-menu', 'hc-plus']) {
      const box = page.locator(`.chat-page [data-key="${key}"]`);
      await box.locator('> summary').click();
      const tall = await box.locator('.menu-item').evaluateAll(all => all.filter(i => i.getBoundingClientRect().height > 50).map(i => i.innerText));
      must(!tall.length, `${key}: the options wrap: ${tall.join(' | ')}`);
      const at = await box.locator('.menu-pop').boundingBox(), wide = page.viewportSize().width;
      must(at.width >= 150 && at.x >= 0 && at.x + at.width <= wide, `${key}: the menu does not fit: ${JSON.stringify(at)}`);
      await box.locator('> summary').click();
    }
    await act('chat.card', () => menu('make'));
    const card = page.locator('.chat-page .chat-make');
    await card.getByText('Fix the contact form').waitFor();
    must((await card.innerText()).includes('A test message arrives.'), 'the card does not show Done when from the helper');

    await act('chat.make', () => card.locator('[data-key="hc-card-make"]').click());
    await card.locator('[data-hc="card-undo"]').waitFor();
    await reload();
    const row = page.locator(`.chat-page [data-hc="open"][data-id="${cid}"]`);
    must(/[A-Z]+-\d+/.test(await row.innerText()), 'the chat has no ticket chip after a reload');

    await page.locator('.chat-page [data-key="hc-chat-menu"] > summary').click();
    must(!(await page.locator('.chat-page [data-key="hc-menu-make"]').count()), 'a made chat still offers to make it again');
    await page.keyboard.press('Escape');
    orchAsPerson('chat', 'unmake', cid);
    await until(s => !(s.chat?.chats || []).find(c => c.id === cid)?.made, 'the chat without its ticket');
    await reload();
    must(!/[A-Z]+-\d+/.test(await row.innerText()), 'the chip stays after the ticket was taken back');

    await act('chat.card', () => menu('make'));
    await card.locator('[data-key="hc-card-bigger"] > summary').click();
    await card.locator('[data-hc="card-kind"][data-kind="space"]').click();
    await act('chat.make', () => card.locator('[data-key="hc-card-make"]').click());
    await act('chat.unmake', () => card.locator('[data-hc="card-undo"]').click());
    await reload();
    must(!/[A-Z]+-\d+/.test(await row.innerText()), 'Undo left the space on the chat');
  },
};
