// Chats page, Ticket chats (team chat step 1, ORCH-1168): a ticket of its own gets a helper's line and a question
// (written with orch as the stand-in helper). The person opens Chats, sees the ticket under Ticket chats with its
// open question (no number: only what another workspace wrote is unread, O-18 of 28 Nov), opens the chat, writes to the helper, answers the question in the chat and sees
// the answer in the chat with where it was given. At phone width the list comes first, then the chat with a
// back button. The ticket page's Ticket chat leads to the same chat. Everything survives a reload.
module.exports = {
  name: 'Chats page: ticket chats, answer a question, chat info',
  covers: ['page:chat', 'chat.say', 'review.answer'],
  async run({ page, open, reload, act, must, text, orch, until, shot }) {
    await open('#chat');
    const tid = JSON.parse(orch('ticket', 'new', 'Launch the trail shoe', '--json')).id;
    orch('ticket', 'tidy', tid, 'Launch the trail shoe', '--description', 'New trail shoe in shops on 3 March.', '--done-when', 'Shoe in shops, campaign live');
    orch('chat', 'reply', 'The poster draft is ready. One choice before the print:', '--ticket', tid);
    orch('ask', tid, 'Which colour leads the campaign?', '--option', 'Glacier blue', '--option', 'Moss', '--recommend', 'Glacier blue');
    await until(s => (s.ticket_chats || []).some(r => r.id === tid && r.open_questions >= 1 && r.unread === 0), 'the ticket chat with its open question and nothing unread');

    // the list: the ticket under Ticket chats; its question says Needs you, and this workspace's own helper lines are
    // no unread number (O-18: the number is what another workspace wrote; e-ticket-chat-workspaces has that)
    await reload();
    const row = page.locator(`.chat-list-row[data-id="${tid}"]`);
    await row.waitFor();
    // ORCH-3018: one list newest first, ticket chats mixed with the others: no Tickets heading
    must(!(await page.locator('[data-key="ticket-chats-heading"]').count()), 'the list still has a Tickets heading');
    // approved draft A (ORCH-2538): the row says the key and where it stands, as on the phone
    must(/Waiting for your answer/.test(await row.innerText()), 'the row does not say Waiting for your answer for its open question');
    must(!(await row.locator('.count').count()), "the row counts this workspace's own helper lines as unread");

    // open it: the helper's line, the question card, the ticket beside the chat
    await row.click();
    must(/#chat\/t_/.test(await page.evaluate(() => location.hash)), 'the address is not the ticket chat');
    const main = await text();
    must(main.includes('The poster draft is ready.'), "the helper's line is not in the chat");
    must(main.includes('Which colour leads the campaign?'), 'the question is not in the chat');
    const panel = page.locator('[data-key="ticket-chat-panel"]');
    // draft A (ORCH-2538): Chat info beside the chat, the ticket on top with where it stands
    must(/Chat info/.test(await panel.innerText()) && /Launch the trail shoe/.test(await panel.innerText()), 'the panel is not the chat info of this ticket');
    must(/Waiting for your answer/.test(await panel.innerText()), 'chat info does not say the ticket waits for an answer');
    await shot('open-chat', page.locator('.chat-page'));

    // write to the helper: a chat line on the ticket, still there after a reload
    await page.locator('.one-chat [data-live-msg-text]').fill('Please keep the logo small');
    await act('chat.say', () => page.locator('.one-chat [data-key="one-send"]').click());
    await reload();
    must((await text()).includes('Please keep the logo small'), 'the message is gone after a reload');
    must(!(await row.locator('.count').count()), 'the opened chat still shows unread after a reload');

    // answer the question in the chat: it shows under Decided
    const q = page.locator('.one-chat .asked-card:not([data-state])').first();
    await act('review.answer', () => q.getByRole('button', { name: /Glacier blue/ }).first().click(), { timeout: 20000 });  // one tap answers (after its Undo window)
    await reload();
    must(!(await page.locator('.one-chat .asked-card:not([data-state=done])').count()), 'the question is still open after a reload');
    const answered = chat => chat.locator('.asked-card[data-state=done]').first();
    const line = answered(page.locator('.one-chat'));
    await line.waitFor({ timeout: 20000 });
    must(/Glacier blue/.test(await line.innerText()) && /Which colour leads the campaign\?/.test(await line.innerText()), 'the answer is not in the chat with its question after a reload');
    await shot('decided', line);

    // phone width: the list first, then the chat with a back button
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByRole('button', { name: '‹ Chat' }).first().click();
    must(await row.isVisible(), 'at 390 the back button does not show the list');
    must(!(await panel.isVisible()), 'at 390 the ticket panel stays over the list');
    await row.click();  // nothing new now: no read mark is written
    must(await page.locator('[data-key="ticket-chat-' + tid + '"]').isVisible(), 'at 390 the chat does not open from the list');
    await page.setViewportSize({ width: 1280, height: 800 });

    // the ticket page's Ticket chat leads to the same chat
    await open('#ticket/' + tid);
    await page.getByRole('link', { name: 'Ticket chat' }).first().click();
    await page.waitForFunction(id => location.hash === '#chat/' + id, tid);
    await page.locator('[data-key="ticket-chat-' + tid + '"]').waitFor();
    must((await text()).includes('Please keep the logo small'), 'Ticket chat on the ticket page does not open its chat');
  },
};
