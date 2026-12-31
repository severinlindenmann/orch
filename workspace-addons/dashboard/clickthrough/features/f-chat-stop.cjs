// Stop in the message box (ORCH-6911): while a helper writes, Stop stands in place of Send in the Chat, in a ticket's
// chat and in a Space; with words typed Send is back beside it. One press ends the helper's work for real (the stand-in helper is a running
// program here), Send is back, and what was typed meanwhile is still in the box. At 1280 and at 390.
module.exports = {
  name: 'Stop in the message box: Chat, ticket chat and Space',
  covers: ['run.interrupt'],
  async run({ page, open, act, must, orch, orchAsPerson, until, shot }) {
    const words = 'And one more thing';
    // box: the framed box; running: what the page's state says about the helper
    const stopHere = async (name, box, running) => {
      const stop = box.locator('[data-composer-stop]'), send = box.locator('[type=submit]'), field = box.getByRole('textbox');
      await stop.waitFor({ timeout: 20000 });
      must(!(await send.isVisible()), name + ': Send stands beside Stop in an empty box');
      await shot(name + '-writing-empty', box, [[1280, 800], [390, 844]]);
      await field.fill(words);
      must(await send.isVisible() && await stop.isVisible(), name + ': typed words have no Send, or no Stop');
      await shot(name + '-writing', box, [[1280, 800], [390, 844]]);
      await act('run.interrupt', () => stop.click());
      await until(s => !running(s), name + ': the helper to end');
      await send.waitFor({ timeout: 20000 });
      must(!(await stop.isVisible()), name + ': Stop stays after the helper ended');
      must((await field.inputValue()) === words, name + ': the typed words are gone: ' + await field.inputValue());
      await shot(name + '-stopped', box, [[1280, 800], [390, 844]]);
      await field.fill('');
    };

    // the Chat with your helper
    await open('#chat');
    await page.locator('.chat-page [data-hc="new"]').first().click();
    await page.locator('.chat-page textarea[data-thread]').fill('Write a long text about our town');
    await act('chat.say', () => page.locator('.chat-page [data-key="send"]').click());
    const gid = (await until(s => s.chat?.ticket, 'the chat')).chat.ticket;
    orchAsPerson('run', 'start', gid);
    await until(s => s.chat?.running, 'the chat helper at work');
    await stopHere('chat', page.locator('.chat-page [data-chat-box="chat"]'), s => s.chat?.running);
    await page.locator('.chat-page .msg-state').filter({ hasText: 'Stopped. Write a message to go on.' }).waitFor({ timeout: 10000 });

    // a ticket's chat on the Chat page
    const tid = (/\[(t_[A-Za-z0-9]+)\]/.exec(orch('ticket', 'new', 'Write the town guide')) || [])[1];
    orchAsPerson('run', 'start', tid);
    await until(s => s.runs?.[tid]?.running, 'the ticket helper at work');
    await open('#chat/' + tid);
    await stopHere('ticket', page.locator('[data-one-chat="' + tid + '"] .composer-pill'), s => s.runs?.[tid]?.running);

    // a Space's chat: the lead helper
    const sp = JSON.parse(orch('space', 'new', 'Town guide', '--goal', 'A guide for visitors', '--json')).space;
    await open('#space/' + sp.id + '/chat');
    await act('space.lead', () => page.getByRole('button', { name: 'Start the lead helper' }).first().click());
    const box = page.locator('.space-chat-area .live-msg').first();
    await box.locator('[data-composer-stop]').waitFor({ timeout: 20000 });
    await box.getByRole('textbox').fill(words);
    await shot('space-writing', box, [[1280, 800], [390, 844]]);
    await act('run.interrupt', () => box.locator('[data-composer-stop]').click());
    await box.locator('[type=submit]').waitFor({ timeout: 20000 });
    await shot('space-stopped', box, [[1280, 800], [390, 844]]);
    must((await box.getByRole('textbox').inputValue()) === words, 'space: the typed words are gone');
  },
};
