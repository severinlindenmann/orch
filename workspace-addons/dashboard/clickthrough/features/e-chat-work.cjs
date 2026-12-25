// Chat, draft E part two (ORCH-4588): in a new chat the person types "@", picks a ticket from the one list (its chip
// says what it does) and sends; the sent message shows the chip and what it did. "#" picks someone else's ticket: the
// box asks once, then the tinted line and the header chip say the chat works on it. The model menu picks Best; after
// a reload the chat still works on the ticket on Best. Leave sets the chat free again.
module.exports = {
  name: 'Chat: @ mention, work on a ticket, model per chat',
  covers: ['chat.on', 'chat.model'],
  async run({ page, ids, open, reload, act, must, text, orch, until }) {
    orch('ticket', 'edit', ids.table, '--owner', 'Anna');
    // the stand-in helper tool takes no model (the menu is hidden then): the page is shown a tool that does
    const dress = j => { if (j?.chat) j.chat.models = true; if (j?.set?.chat) j.set.chat.models = true; return j; };
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      route.fulfill({ response: res, json: dress(await res.json()) });
    });
    await open('#chat');
    await page.locator('.chat-page [data-hc="new"]').first().click();
    await page.locator('.chat-page .chat-start').waitFor();
    const box = page.locator('.chat-page textarea[data-thread]');
    await box.fill('Is @');
    await box.press('End');
    await box.type('lunch');
    const pick = page.locator('.chat-page [data-key="cw-pick"]');
    // the list of the bare "@" (the two newest tickets) shows first; the one for "lunch" takes its place
    await pick.locator('[role=option]', { hasText: 'Plan the team lunch' }).waitFor({ timeout: 15000 })
      .catch(async e => { throw new Error('the @ list does not show the lunch ticket: ' + e.message.split('\n')[0] + '\n' + (await pick.allInnerTexts()).join('\n')); });
    await box.press('Enter');
    must((await page.locator('.chat-page [data-key="cw-ment"]').innerText()).includes('The helper gets the context of'), 'the pick does not say what it does');
    await box.press('End');
    await box.type(' on time?');
    await act('chat.say', () => page.locator('.chat-page [data-key="send"]').click());
    const state = await until(s => (s.chat?.chats || []).some(c => String(c.title).startsWith('Is @')), 'the new chat');
    const cid = state.chat.chats.find(c => String(c.title).startsWith('Is @')).id;
    await open('#chat/' + cid);
    const told = page.locator('.chat-page .chat-told').first();
    await told.waitFor();
    must((await told.innerText()).includes('The helper got the context of'), 'the sent message does not say what the mention did');
    must(await page.locator('.chat-page .msg-bubble .chat-mchip').count() === 1, 'the sent message shows no chip for the mention');

    await box.fill('#table');
    await pick.locator('[role=option][aria-selected=true]', { hasText: 'Book a table for Friday' }).waitFor();
    await box.press('Enter');
    const ask = page.locator('.chat-page [data-key="cw-ask-own"]');
    must((await ask.innerText()).includes('This is Anna\u2019s ticket. Work on it anyway?'), 'someone else\u2019s ticket was not asked about');
    await act('chat.on', () => ask.getByRole('button', { name: 'Work on it' }).click());
    const bar = page.locator('.chat-page [data-key="cw-onbar"]');
    await bar.getByText('Anna\u2019s ticket').waitFor();

    await page.locator('.chat-page [data-key="cw-model"] > summary').click();
    await act('chat.model', () => page.locator('.chat-page [data-key="cw-model"] [data-model="best"]').click());
    await reload();
    must((await bar.innerText()).includes('Working on'), 'the chat no longer works on the ticket after a reload');
    await page.locator('.chat-page [data-key="cw-on-chip"]').waitFor({ timeout: 15000 }).catch(() => {});   // the first picture after a load can lack it
    must(await page.locator('.chat-page [data-key="cw-on-chip"]').count() === 1, 'the header has no chip of the ticket');
    must((await page.locator('.chat-page [data-key="cw-model"] > summary').innerText()).includes('Best'), 'the model is not Best after a reload');
    must((await text()).includes('Now working on'), 'the chat has no line that it works on the ticket');

    await act('chat.on', () => bar.getByRole('button', { name: 'Leave' }).click());
    await reload();
    must(await bar.isHidden(), 'the chat still works on the ticket after Leave');
    must((await text()).includes('Back to a free chat'), 'the chat has no line that it left the ticket');
  },
};
